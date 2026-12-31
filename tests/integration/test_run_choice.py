"""The student's agent, model and effort, from the page's request to the agent's session: all
real but the agent."""

import asyncio
import json
import logging
import sqlite3
import time

import httpx
import pytest
from fastmcp import Client
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import until_jobs_traced
from tests.ids import number
from tests.integration.test_import_http import _imported
from tests.integration.test_runs import _mapped
from tests.runs import RunCore, run_core
from tests.server.bundles import sound_bundle

OPUS = {"id": "opus", "name": "Opus", "efforts": [["low", "Low"], ["high", "High"]]}
SONNET = {"id": "sonnet", "name": "Sonnet", "efforts": [["low", "Low"]]}
LOW, HIGH = {"id": "low", "label": "Low"}, {"id": "high", "label": "High"}


@pytest.fixture
async def served(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, script={"models": [SONNET, OPUS]}) as core:
        yield core


async def _options(rc: RunCore, **params: object) -> dict:
    r = await rc.client.get("/api/runs/agents/claude/options", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _models(found: dict) -> list[str]:
    return [m["id"] for m in found["models"]]


async def test_a_chosen_model_and_effort_reach_the_agent(tmp_path, cached_models):
    script = {"models": [SONNET, OPUS]}
    async with run_core(tmp_path, cached_models, script=script) as rc:
        await rc.course()
        assert await _options(rc) == {
            "efforts": [LOW],
            "models": [
                {"id": "sonnet", "label": "Sonnet", "efforts": [LOW]},
                {"id": "opus", "label": "Opus", "efforts": [LOW, HIGH]},
            ],
        }
        job_id = await rc.start(model="opus", effort="high")
        run = (await rc.finished(job_id))["run"]
        chosen = {"model": "opus", "model_label": "Opus", "effort": "high"}
        assert {k: run[k] for k in chosen} == chosen
        assert rc.seen["config"] == [["model", "opus"], ["effort", "high"], ["mode", "default"]]
    async with run_core(tmp_path, cached_models) as again:
        run = (await again.client.get(f"/api/jobs/{job_id}")).json()["run"]
        assert {k: run[k] for k in chosen} == chosen


@pytest.mark.parametrize(
    "choice",
    [{"model": "gpt"}, {"model": "sonnet", "effort": "high"}, {"agent": "codex"}],
)
async def test_a_choice_off_the_list_is_409_with_its_code(served, choice):
    rc = served
    await rc.course()
    r = await rc.request(**choice)
    assert (r.status_code, r.json()["code"]) == (409, "choice_not_offered")
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    assert [j for j in jobs if j["kind"] == "run"] == []


@pytest.mark.parametrize("body", [{"agent": "Claude"}, {"model": ""}, {"effort": "x" * 101}])
async def test_a_choice_that_is_no_name_is_422(served, body):
    assert (await served.request(**body)).status_code == 422


async def test_a_model_gone_at_the_start_fails_by_name(served):
    rc = served
    await rc.course()
    await _options(rc)
    rc.script(models=[SONNET])
    job = await rc.finished(await rc.start(model="opus"))
    assert job["state"] == "failed"
    assert job["error"] == "Fake Claude no longer offers Opus — choose another"
    assert rc.seen["prompts"] == []
    assert _models(await _options(rc)) == ["sonnet"]


async def test_a_reading_closes_what_a_run_closes(served):
    rc = served
    folder = await rc.course()
    await _options(rc)
    (launch,) = rc.launches
    assert str(rc.home) in launch.deny and str(folder.resolve()) in launch.deny


async def test_two_pickers_cause_one_reading(served):
    rc = served
    await rc.course()
    for path in ("/api/runs/agents", "/api/subjects", "/api/subjects/demo/tree", "/api/jobs"):
        assert (await rc.client.get(path)).status_code == 200
    assert rc.launches == []
    first, second = await asyncio.gather(_options(rc), _options(rc))
    assert first == second and len(rc.launches) == 1


async def test_a_refresh_reads_again(served):
    rc = served
    assert _models(await _options(rc)) == ["sonnet", "opus"]
    rc.script(models=[SONNET, OPUS, {"id": "haiku", "name": "Haiku", "efforts": []}])
    assert _models(await _options(rc)) == ["sonnet", "opus"]
    assert _models(await _options(rc, refresh=True)) == ["sonnet", "opus", "haiku"]


async def test_an_unreadable_list_answers_with_its_cause(served):
    rc = served
    rc.script(models=[{**OPUS, "error": {"code": -32000}}])
    r = await rc.client.get("/api/runs/agents/claude/options")
    assert r.status_code == 503
    assert r.json()["detail"] and "SECRET-AGENT-TEXT" not in r.text
    r = await rc.client.get("/api/runs/agents/codex/options")
    assert (r.status_code, r.json()["code"]) == (409, "choice_not_offered")


@pytest.mark.parametrize("meanwhile", [None, "mapped"])
async def test_an_index_request_is_not_held_by_a_cold_agent(served, meanwhile):
    """Criterion 6: the course is free while the agent service starts."""
    rc = served
    folder = await rc.course()
    rc.bridge.hold = asyncio.Event()
    run = asyncio.create_task(rc.request())
    while not rc.bridge.used:  # the request has reached the cold service
        await asyncio.sleep(0.01)
    await asyncio.wait([run], timeout=5)
    assert not run.done()

    started = time.monotonic()
    r = await rc.client.post("/api/subjects/demo/index", json={"path": str(folder)})
    assert r.status_code == 202, r.text
    assert time.monotonic() - started < 1 and not run.done()
    await rc.finished(r.json()["id"])

    if meanwhile:
        found = await rc.client.get(
            "/api/subjects/demo/search", params={"q": "circular wait deadlock"}
        )
        words = found.json()["hits"][0]["text"].split()
        topic = {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}
        async with Client(f"{rc.url}/mcp") as mcp:
            stored = await mcp.call_tool("submit_tree", {"subject": "demo", "tree": [topic]})
        assert stored.structured_content["accepted"]
    rc.bridge.hold.set()
    answer = await run
    if meanwhile:
        assert (answer.status_code, answer.json()["detail"]) == (
            409,
            "this subject already has a map",
        )
    else:
        assert answer.status_code == 202, answer.text
        await rc.finished(answer.json()["id"])


class _Kept(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def traced(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    yield db
    shutdown_tracing()


async def test_labels_are_in_no_log_trace_or_url(traced, served, caplog):
    rc = served
    caplog.set_level(logging.DEBUG)
    # uvicorn's access log doesn't propagate, and the test server leaves it off.
    access, kept = logging.getLogger("uvicorn.access"), _Kept()
    level = access.level
    access.addHandler(kept)
    access.setLevel(logging.INFO)
    marker = "LABEL-CANARY-47"
    marked = {"id": "opus", "name": marker, "efforts": [["high", marker]]}
    try:
        await rc.course()
        rc.script(models=[marked])
        assert (await _options(rc))["models"][0]["label"] == marker
        await rc.finished(await rc.start(model="opus", effort="high"))
        rc.script(models=[SONNET])
        refused = await rc.finished(await rc.start(model="opus"))
        assert marker in refused["error"]  # it reached the job, the one place it belongs
        await until_jobs_traced(traced, refused["id"])
    finally:
        access.removeHandler(kept)
        access.setLevel(level)
    shutdown_tracing()  # flushes
    with sqlite3.connect(traced) as conn:
        spans = conn.execute("select * from spans").fetchall()
    assert spans and any("/options" in line for line in kept.lines)
    assert marker not in json.dumps([list(map(str, row)) for row in spans])
    assert marker not in caplog.text
    assert not any(marker in line for line in kept.lines)


async def test_the_agent_list_shows_no_install_key(served):
    r: httpx.Response = await served.client.get("/api/runs/agents")
    (claude,) = r.json()["agents"]
    assert claude["available"] and "install" not in claude


async def test_a_run_is_refused_when_an_import_replaces_the_course_as_the_agent_starts(
    served, tmp_path
):
    rc = served
    topic_id, _ = await _mapped(rc)
    rc.bridge.hold = asyncio.Event()
    asked = asyncio.create_task(rc.request("write", topic_id=topic_id))
    async with asyncio.timeout(10):
        while not rc.bridge.used:
            await asyncio.sleep(0.01)
    bundle = sound_bundle(tmp_path, subject="demo")
    assert (await _imported(rc.client, bundle, replace=True))["state"] == "succeeded"
    # The new course holds another topic under the same id.
    (topic,) = (await rc.client.get("/api/subjects/demo/tree")).json()["topics"]
    assert (topic["id"], topic["title"]) == (number(topic_id), "Scheduling")

    rc.bridge.hold.set()
    r = await asked

    assert r.status_code == 409, r.text
    assert "replaced or changed" in r.json()["detail"]
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    assert [j for j in jobs if j["kind"] == "run"] == []
    assert rc.seen == {}, "no agent was given a prompt"
