"""A reading: what the agent offers, read without a token, a tool or a prompt."""

import asyncio
import contextlib
import dataclasses
import json
import os
import sqlite3
import sys
import time

import httpx
import psutil
import pytest
import uvicorn
from groundly_bridge.profiles import claude_profile
from groundly_bridge.signin import SIGNED_OUT
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import FAKE_AGENT, SANDBOX_TOKEN, TOKEN, Fake, bridge

_EFFORTS = [["default", "Default"], ["low", "Low"], ["high", "High"]]
MODELS = [
    {"id": "default", "name": "Default", "efforts": _EFFORTS[:2]},
    {"id": "opus", "name": "Opus", "efforts": _EFFORTS},
    {"id": "haiku", "name": "Haiku"},
]
_LOW = [{"id": "low", "label": "Low"}]
_BOTH = [*_LOW, {"id": "high", "label": "High"}]
_REFUSED = "the agent refused a request"
# An agent that reads nothing and answers nothing; it leaves its process id.
_SILENT = "import os,sys,time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"


def model(id: str, **more) -> dict:
    return {"id": id, "name": id.title(), "efforts": _EFFORTS[1:2], **more}


def ids(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [m["id"] for m in response.json()["models"]]


async def emptied(b) -> None:
    async with asyncio.timeout(5):
        while b.gate.asked.count("DELETE") < b.gate.asked.count("POST") or await b.sandboxes():
            await asyncio.sleep(0.02)


async def arrived(b, launches: int = 1) -> None:
    async with asyncio.timeout(10):
        while b.gate.asked.count("POST") < launches:
            await asyncio.sleep(0.02)


def silent(tmp_path) -> Fake:
    argv = (sys.executable, "-c", _SILENT, str(tmp_path / "pid"))
    return Fake(tmp_path, argv=argv)


async def pid_of(tmp_path) -> int:
    async with asyncio.timeout(10):
        while not (found := tmp_path / "pid").exists() or not found.read_text():
            await asyncio.sleep(0.02)
    return int(found.read_text())


def gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@contextlib.asynccontextmanager
async def served(app):
    """The bridge on a real port: only there does a client that goes away look as it does to
    the service."""
    config = uvicorn.Config(app, port=0, lifespan="off", log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        assert not task.done(), "the server did not start"
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        server.force_exit = True
        await task


@pytest.mark.parametrize("grouped", [False, True], ids=["flat", "grouped"])
async def test_a_reading_lists_each_model_with_its_efforts(tmp_path, grouped):
    async with bridge(Fake(tmp_path, models=MODELS, grouped=grouped)) as b:
        r = await b.options()
        unknown = await b.options("nobody")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "efforts": _LOW,
        "models": [
            {"id": "opus", "label": "Opus", "efforts": _BOTH},
            {"id": "haiku", "label": "Haiku", "efforts": []},
        ],
    }
    assert unknown.status_code == 503
    assert unknown.json() == {"detail": "there is no agent named nobody"}


@pytest.mark.parametrize(
    ("what", "script", "config", "asked"),
    [
        ("options", {"models": MODELS}, [["model", "opus"], ["model", "haiku"]], 0),
        (
            "usage",
            {
                "models": [model("opus", name="Opus 5"), model("sonnet", name="Sonnet")],
                "quota": {"pools": []},
            },
            [],
            1,
        ),
    ],
    ids=["options", "usage"],
)
async def test_a_reading_gets_no_token_no_tool_and_no_prompt(tmp_path, what, script, config, asked):
    fake = Fake(tmp_path, **script)
    options = claude_profile().session_meta
    fake.profile = dataclasses.replace(fake.profile, session_meta=options)
    async with bridge(fake) as b:
        r = await getattr(b, what)()
        assert await b.sandboxes() == []
    assert r.status_code == 200, r.text
    if what == "usage":
        assert r.json() == {"pools": [], "update_command": None}
    seen = fake.seen()
    assert (seen["mcp_servers"], seen["prompts"], seen["system_prompt"]) == ([], [], None)
    assert seen["meta"] == options
    assert (seen["config"], seen.get("quota_asked", 0)) == (config, asked)
    (launch,) = b.launched
    sent = launch.model_dump_json()
    assert SANDBOX_TOKEN not in sent and TOKEN not in sent
    assert b.core.headers == []
    assert gone(seen["pid"])
    assert not os.path.exists(seen["cwd"])


async def test_a_reading_refuses_a_permission_request(tmp_path):
    fake = Fake(tmp_path, models=[model("opus", asks=True)])
    async with bridge(fake) as b:
        assert ids(await b.options()) == ["opus"]
    assert fake.seen()["permissions"] == ["cancelled"]


async def test_a_reading_opens_what_a_run_opens(tmp_path):
    deny = [str(tmp_path / "linked")]
    async with bridge(Fake(tmp_path, models=MODELS)) as b:
        assert (await b.options(deny=deny)).status_code == 200
        await b.run(deny=deny)
    reading, run = b.launched
    assert reading == run


async def test_what_an_agent_writes_is_cut(tmp_path):
    written = "<b>x</b>" + "y" * 10_000
    models = [
        model("tags", name=written),
        model("half", name="\ud800"),
        model("blank", name="   "),
        model("i" * 101),
        model(""),
        *(model(f"m{n}") for n in range(60)),
    ]
    fake = Fake(tmp_path, models=models)
    async with bridge(fake) as b:
        r = await b.options()
    assert ids(r)[:3] == ["tags", "half", "blank"]
    assert len(ids(r)) == 50
    assert [m["label"] for m in r.json()["models"][:3]] == [written[:100], "\ufffd", "blank"]
    assert [value for _, value in fake.seen()["config"]] == ids(r)


async def test_a_model_the_agent_does_not_take_is_left_out(tmp_path):
    models = [
        model("opus"),
        model("unknown", error={"code": -32602}),
        model("barred", error={"code": -32603}),
        model("loose", becomes="opus"),
        model("sonnet"),
    ]
    async with bridge(Fake(tmp_path, models=models)) as b:
        r = await b.options()
    assert ids(r) == ["opus", "sonnet"]


@pytest.mark.parametrize(
    ("models", "cause"),
    [
        ([model("a"), model("b", error={"code": -32000}), model("c")], SIGNED_OUT),
        ([model(n, error={"code": -32603}) for n in "abc"], _REFUSED),
        ([model("a"), model("b", exits=True), model("c")], "the agent stopped unexpectedly"),
    ],
    ids=["signed-out", "all-refused", "exits"],
)
async def test_another_error_ends_the_reading(tmp_path, models, cause):
    async with bridge(Fake(tmp_path, models=models)) as b:
        r = await b.options()
        assert await b.sandboxes() == []
    assert (r.status_code, r.json()) == (502, {"detail": cause})


async def test_an_agent_without_models_gives_an_empty_list(tmp_path):
    async with bridge(Fake(tmp_path)) as b:
        r = await b.options()
    assert (r.status_code, r.json()) == (200, {"efforts": [], "models": []})


async def test_two_readings_of_one_agent_take_turns(tmp_path):
    async with bridge(Fake(tmp_path, models=MODELS)) as b:
        b.gate.open.clear()
        both = asyncio.gather(b.options(), b.options())
        await arrived(b)
        await asyncio.sleep(0.3)
        assert b.gate.asked == ["POST"]
        b.gate.open.set()
        answers = await both
    assert [r.status_code for r in answers] == [200, 200]
    # The first is gone before the second is launched.
    assert b.gate.asked == ["POST", "DELETE", "POST", "DELETE"]


async def test_a_slow_reading_ends_at_its_limit_and_leaves_nothing(tmp_path):
    async with bridge(silent(tmp_path), options_limit=0.5) as b:
        r = await b.options()
        await emptied(b)
    cause = "Fake did not list its models in 0.5 seconds"
    assert (r.status_code, r.json()) == (504, {"detail": cause})


async def test_a_launch_that_outlasts_the_limit_is_deleted(tmp_path):
    async with bridge(Fake(tmp_path, models=MODELS), options_limit=0.5) as b:
        b.gate.open.clear()
        r = await b.options()
        assert r.status_code == 504, r.text
        assert b.gate.asked == ["POST"]
        b.gate.open.set()
        await emptied(b)
    assert b.gate.asked == ["POST", "DELETE"]


async def test_a_reading_whose_client_goes_away_leaves_nothing(tmp_path):
    async with bridge(silent(tmp_path)) as b, served(b.app) as url:
        body = {"sandbox": {"url": "http://sandbox", "token": SANDBOX_TOKEN}, "deny": []}
        headers = {"Authorization": "Bearer b"}
        async with httpx.AsyncClient(base_url=url, headers=headers, trust_env=False) as client:
            asked = asyncio.create_task(client.post("/providers/fake/options", json=body))
            pid = await pid_of(tmp_path)
            asked.cancel()
            await asyncio.gather(asked, return_exceptions=True)
        await emptied(b)
        assert gone(pid)


async def test_a_stop_ends_a_reading(tmp_path):
    async with bridge(silent(tmp_path)) as b:
        asked = asyncio.create_task(b.options())
        pid = await pid_of(tmp_path)
        began = time.monotonic()
        async with b.app.router.lifespan_context(b.app):
            pass
        assert time.monotonic() - began < 5
        assert await b.sandboxes() == []
        assert gone(pid)
        r = await asked
    assert r.status_code == 502, r.text


async def test_a_reading_refuses_an_agent_of_another_version(tmp_path):
    async with bridge(Fake(tmp_path, protocol_version=1)) as b:
        r = await b.options()
        (listed,) = (await b.client.get("/providers")).json()["providers"]
    cause = "the agent speaks ACP v1 — update claude-agent-acp"
    assert (r.status_code, r.json()) == (502, {"detail": cause})
    assert (listed["available"], listed["cause"], listed["install"]) == (False, cause, None)


@pytest.mark.parametrize("how", ["refused", "not-acp"])
async def test_an_error_in_a_reading_keeps_the_agents_words_out(tmp_path, caplog, how):
    models = [model("SECRET-ID", name="SECRET-NAME", error={"code": -32603})]
    if how == "refused":
        fake = Fake(tmp_path, models=models)
    else:
        print_it = "print('SECRET-AGENT-TEXT', flush=True); import time; time.sleep(30)"
        fake = Fake(tmp_path, argv=(sys.executable, "-c", print_it))
    db = tmp_path / "traces.db"
    setup_tracing("groundly-bridge", db)
    try:
        async with bridge(fake) as b:
            r = await b.options()
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        spans = conn.execute("select name, attributes from spans").fetchall()
    assert r.status_code == 502, r.text
    assert "SECRET" not in r.text + caplog.text + json.dumps(spans)


async def test_the_install_key_changes_with_the_version(tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    adapter = package / "agent"
    adapter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_AGENT}" "$@"\n')
    adapter.chmod(0o755)
    fake = Fake(tmp_path / "fake", argv=(str(adapter),))

    async def key(b, version: str) -> str:
        (package / "package.json").write_text(json.dumps({"name": "a", "version": version}))
        (listed,) = (await b.client.get("/providers")).json()["providers"]
        return listed["install"]

    async with bridge(fake) as b:
        first, second = await key(b, "1.0.0"), await key(b, "1.0.1")
        assert await key(b, "1.0.0") == first
    assert first != second
    for found in (first, second):
        assert len(found) == 16 and int(found, 16) >= 0
