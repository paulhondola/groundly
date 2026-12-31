import asyncio
import json
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace

import httpx
import pytest
from groundly_bridge import app
from groundly_contracts.acp import Providers
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import FAKE_AGENT, TOKEN, Fake, bridge, end

SLOW = [{"sleep": 30}]


async def providers(b) -> list:
    r = await b.client.get("/providers")
    assert r.status_code == 200, r.text
    return Providers.model_validate_json(r.content).providers


async def test_providers_lists_each_agent_with_its_cause(tmp_path):
    good = Fake(tmp_path / "good", id="good")
    open_ = Fake(tmp_path / "open", id="open", enforces=False)
    async with bridge(good, open_) as b:
        listed = await providers(b)
        r = await b.start(agent="open")
        assert await b.sandboxes() == []
    cause = "this agent's profile does not enforce isolation"
    assert [(p.id, p.available, p.cause) for p in listed] == [
        ("good", True, None),
        ("open", False, cause),
    ]
    assert (r.status_code, r.json()["detail"]) == (503, cause)


async def test_claude_and_codex_are_offered(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    transport = httpx.ASGITransport(app.create_app(token=TOKEN))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://bridge", headers={"Authorization": f"Bearer {TOKEN}"}
    ) as client:
        r = await client.get("/providers")
    listed = Providers.model_validate_json(r.content).providers
    assert [(p.id, p.available) for p in listed] == [("claude", False), ("codex", False)]
    assert all(p.cause for p in listed)


async def test_an_unknown_agent_is_refused(tmp_path):
    async with bridge(Fake(tmp_path)) as b:
        assert (await b.start(agent="nobody")).status_code == 503


async def test_an_agent_that_answered_another_version_is_listed_unavailable(tmp_path):
    async with bridge(Fake(tmp_path, protocol_version=1)) as b:
        assert (await providers(b))[0].available
        await b.run()
        (listed,) = await providers(b)
        r = await b.start(2)
    cause = "the agent speaks ACP v1 — update claude-agent-acp"
    assert (listed.available, listed.cause) == (False, cause)
    assert (r.status_code, r.json()["detail"]) == (503, cause)


async def test_a_refused_adapter_is_offered_again_once_its_version_changes(tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    adapter = package / "agent"
    adapter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_AGENT}" "$@"\n')
    adapter.chmod(0o755)

    def install(version: str) -> None:
        (package / "package.json").write_text(json.dumps({"name": "a", "version": version}))

    install("1.0.0")
    fake = Fake(tmp_path / "fake", argv=(str(adapter),), protocol_version=1)
    async with bridge(fake) as b:
        await b.run()
        assert not (await providers(b))[0].available
        install("1.0.1")
        assert (await providers(b))[0].available
        install("1.0.0")
        assert not (await providers(b))[0].available


async def test_events_wait_and_resume_from_a_sequence(tmp_path):
    async with bridge(Fake(tmp_path, steps=SLOW)) as b:
        await b.start()
        started = await b.until(lambda e: e.type == "started")
        waiting = asyncio.create_task(b.events(after=len(started)))
        await asyncio.sleep(0.2)
        assert not waiting.done()
        await b.client.post("/runs/1/stop")
        (ended,) = await asyncio.wait_for(waiting, 20)
        assert ended.seq == started[-1].seq + 1
        assert await b.events(after=ended.seq) == []
        assert (await b.client.get("/runs/9/events")).status_code == 404
        assert (await b.client.post("/runs/9/stop")).status_code == 404


async def test_a_second_start_of_one_run_is_refused(tmp_path):
    async with bridge(Fake(tmp_path, steps=SLOW)) as b:
        first, second = await asyncio.gather(b.start(), b.start())
        assert sorted([first.status_code, second.status_code]) == [202, 409]
        assert (await b.start()).status_code == 409
    # Leaving the app ends the run and its sandbox.


def resolving(fake: Fake, first: Callable[[], object]) -> None:
    """The fake agent's profile, which does `first` each time the agent is looked for."""
    found = fake.profile.resolve

    def resolve(path: str):
        first()
        return found(path)

    fake.profile = replace(fake.profile, resolve=resolve)


async def test_two_requests_for_one_run_start_it_once(tmp_path):
    fake = Fake(tmp_path, steps=SLOW)
    resolving(fake, lambda: time.sleep(0.2))
    async with bridge(fake) as b:
        first, second = await asyncio.gather(b.start(), b.start())
        assert sorted([first.status_code, second.status_code]) == [202, 409]
        await b.until(lambda e: e.type == "started")
        assert len(b.launched) == 1
        assert len(await b.sandboxes()) == 1


def held(fake: Fake) -> tuple[threading.Event, threading.Event]:
    """Holds every lookup of the agent: set when one has begun, and what releases them."""
    looking, release = threading.Event(), threading.Event()
    resolving(fake, lambda: (looking.set(), release.wait(10)))
    return looking, release


@pytest.mark.parametrize("stopped", [True, False], ids=["stopped", "not-stopped"])
async def test_a_stop_while_the_agent_is_looked_for_launches_nothing(tmp_path, stopped):
    fake = Fake(tmp_path, steps=SLOW)
    looking, release = held(fake)
    async with bridge(fake) as b:
        start = asyncio.create_task(b.start())
        assert await asyncio.to_thread(looking.wait, 10)
        stop = await b.client.post("/runs/1/stop") if stopped else None
        release.set()
        r = await start
        if not stopped:  # the control
            assert r.status_code == 202, r.text
            await b.until(lambda e: e.type == "started")
            assert len(b.launched) == 1
            return
        await asyncio.sleep(0.5)  # a run that was started would have launched by now
        assert b.launched == []
        assert (stop.status_code, r.status_code) == (204, 409)
        assert r.json() == {"detail": "run 1 was stopped"}
        assert (await b.client.get("/runs/1/events")).status_code == 404


@pytest.mark.parametrize("how", ["stopped", "failed", "cancelled"])
async def test_a_lookup_that_starts_no_run_leaves_its_id_free(tmp_path, how):
    fake = Fake(tmp_path, steps=SLOW)
    looking, release = threading.Event(), threading.Event()
    broken = [how == "failed"]

    def look() -> None:
        looking.set()
        if broken.pop() if broken else False:
            raise RuntimeError("the lookup failed")
        release.wait(10)

    resolving(fake, look)
    async with bridge(fake) as b:
        start = asyncio.create_task(b.start())
        assert await asyncio.to_thread(looking.wait, 10)
        if how == "stopped":
            await b.client.post("/runs/1/stop")
            release.set()
            await start
        elif how == "cancelled":
            start.cancel()
            with pytest.raises(asyncio.CancelledError):
                await start
            release.set()
        else:
            release.set()
            with pytest.raises(RuntimeError, match="the lookup failed"):
                await start
        assert (await b.client.post("/runs/1/stop")).status_code == 404
        assert (await b.start()).status_code == 202


@pytest.mark.parametrize("method, path", [("GET", "/providers"), ("POST", "/runs")])
async def test_looking_for_an_agent_leaves_the_service_answering(tmp_path, method, path):
    """Finding an agent can start a program, which must not hold up the other runs."""
    fake = Fake(tmp_path)
    release, stuck = threading.Event(), []
    resolving(fake, lambda: release.wait(2) or stuck.append(path))
    async with bridge(fake) as b:
        body = b.request().model_dump() if method == "POST" else None
        looking = asyncio.create_task(b.client.request(method, path, json=body))
        await asyncio.sleep(0.05)
        assert (await b.client.get("/health")).status_code == 200
        release.set()
        assert (await looking).is_success
    assert not stuck


async def test_leaving_the_app_ends_every_run(tmp_path):
    async with bridge(Fake(tmp_path, steps=SLOW, ignore_cancel=True), stop_grace=60) as b:
        await b.start()
        await b.until(lambda e: e.type == "started")
        async with asyncio.timeout(10):
            async with b.app.router.lifespan_context(b.app):
                pass
        assert await b.sandboxes() == []
        assert end(await b.ended()).outcome == "stopped"


async def test_an_ended_run_is_forgotten_after_a_while(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "_KEEP", 0.3)
    async with bridge(Fake(tmp_path)) as b:
        await b.run()
        assert (await b.client.get("/runs/1/events")).status_code == 200
        await asyncio.sleep(0.5)
        assert (await b.client.get("/runs/1/events")).status_code == 404


async def test_a_stop_ends_an_agent_that_never_answers(tmp_path):
    argv = (sys.executable, "-c", "import time; time.sleep(60)")
    async with bridge(Fake(tmp_path, argv=argv)) as b:
        await b.start()
        await asyncio.sleep(0.3)
        await b.client.post("/runs/1/stop")
        async with asyncio.timeout(10):
            assert end(await b.ended()).outcome == "stopped"
        assert await b.sandboxes() == []


async def test_every_route_needs_the_token(tmp_path):
    async with bridge(Fake(tmp_path)) as b:
        for method, path in [
            ("GET", "/health"),
            ("GET", "/providers"),
            ("POST", "/providers/fake/options"),
            ("POST", "/runs"),
            ("GET", "/runs/1/events"),
            ("POST", "/runs/1/stop"),
        ]:
            r = await b.client.request(method, path, headers={"Authorization": "Bearer no"})
            assert (r.status_code, r.json()["detail"]) == (401, "missing or wrong Bridge token")


async def test_health_names_the_working_runs(tmp_path):
    async with bridge(Fake(tmp_path, steps=SLOW)) as b:
        await b.start(7)
        assert (await b.client.get("/health")).json() == {"working": ["7"]}
        await b.client.post("/runs/7/stop")
        await b.ended(7)
        assert (await b.client.get("/health")).json() == {"working": []}


async def test_a_runs_span_is_stored_with_its_run_id_agent_and_outcome_and_no_prompt_text_token_or_path(
    tmp_path,
):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-bridge", db)
    try:
        fake = Fake(tmp_path, summary="SECRET-SUMMARY")
        async with bridge(fake) as b:
            await b.run(prompt="SECRET-PROMPT")
        cwd = fake.seen()["cwd"]
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("select name, attributes from spans").fetchall()
    [attributes] = [json.loads(a) for name, a in rows if name == "run"]
    assert attributes == {
        "groundly.run_id": 1,
        "groundly.agent": "fake",
        "groundly.outcome": "completed",
        "groundly.isolation": "held",
    }
    dump = repr(rows)
    for secret in ("SECRET", TOKEN, cwd, str(tmp_path)):
        assert secret not in dump
