# ruff: noqa: F401, F811
"""Agent calls and where time went, as Core's three routes serve them from `traces.db`.

Calls go out as plain JSON-RPC, as in `test_agent_calls`."""

import asyncio
import os
import sqlite3
import sys
import time
from asyncio.subprocess import PIPE
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.infra.rag import rag_supervisor
from groundly_server.modules.jobs import Job
from groundly_server.modules.jobs.ports import JobStore
from groundly_server.modules.system.ports import BridgeControl, SandboxControl
from groundly_server.settings import Settings
from groundly_telemetry import flush_tracing, setup_tracing, shutdown_tracing

from tests.conftest import indexed, wait_job
from tests.integration.test_agent_calls import _ok, _tool_spans, call
from tests.integration.test_file_causes import DAMAGED
from tests.integration.test_import_http import _export, _imported
from tests.integration.test_run_scope import _index, _issue, _serving, served
from tests.runs import run_core
from tests.worker import FixedWorker

UNREADABLE = "traces.db is damaged or in use and can't be read"
NOTHING = {"agents": [], "calls": []}
LOCK = """
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.execute("BEGIN IMMEDIATE")
print("locked", flush=True)
sys.stdin.read()
"""


@pytest.fixture
def traces(tmp_path):
    """Tracing into the home of the test's Core, where the routes read."""
    db = tmp_path / "home" / "traces.db"
    setup_tracing("groundly-server", db)
    yield db
    shutdown_tracing()


async def _activity(client) -> dict:
    r = await client.get("/api/activity")
    assert r.status_code == 200, r.text
    return r.json()


async def _job_trace(client, job_id: int) -> dict | None:
    r = await client.get(f"/api/jobs/{job_id}/trace")
    assert r.status_code == 200, r.text
    return r.json()["trace"]


async def _tree(client, job_id: int) -> dict:
    """A job's span closes a moment after the job is shown as ended."""
    async with asyncio.timeout(10):
        while (found := await _job_trace(client, job_id)) is None:
            await asyncio.sleep(0.1)
    return found


def _steps(step: dict):
    yield step
    for child in step["steps"]:
        yield from _steps(child)


def _names(tree: dict) -> set[str]:
    return {step["name"] for step in _steps(tree)}


async def test_the_newest_calls_and_each_agent_are_listed(served, traces, tmp_path):
    _app, client = served
    await _index(client, tmp_path)
    began = datetime.now(UTC) - timedelta(seconds=1)

    await _ok(client, "list_subjects", {})
    (listed,) = (await _activity(client))["calls"]
    assert listed.keys() == {
        *("id", "started_at", "ms", "agent", "tool"),
        *("subject", "count", "rejected", "error"),
    }
    assert len(listed["id"]) == 16 and int(listed["id"], 16)
    assert began < datetime.fromisoformat(listed["started_at"]) < datetime.now(UTC)
    assert listed["ms"] > 0
    assert (listed["agent"], listed["tool"]) == ("claude-code", "list_subjects")
    assert [listed[k] for k in ("subject", "count", "rejected", "error")] == [None] * 4

    arguments = {"subject": "demo", "query": "circular wait deadlock"}
    hits = (await _ok(client, "search", arguments, agent="codex"))["hits"]
    searched = (await _activity(client))["calls"][0]
    assert searched["tool"] == "search" and searched["subject"] == "demo"
    assert (searched["agent"], searched["count"]) == ("codex", len(hits))

    refused = {"subject": "demo", "question_ids": ["999-abcd"]}
    await call(client, "remove_questions", {**refused, "subject": "nosuch"}, agent="codex")
    found = await _activity(client)
    failed = found["calls"][0]
    assert (failed["tool"], failed["subject"], failed["error"]) == (
        "remove_questions",
        None,
        "SubjectNotFound",
    )
    assert found["agents"] == [
        {"name": "codex", "last_call": failed["started_at"]},
        {"name": "claude-code", "last_call": listed["started_at"]},
    ]


async def test_a_call_opens_its_tree(served, traces, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    await _ok(client, "search", {"subject": "demo", "query": "circular wait deadlock"})
    (search,) = (await _activity(client))["calls"]
    r = await client.get(f"/api/activity/{search['id']}/trace")
    assert r.status_code == 200, r.text
    tree = r.json()["trace"]
    assert (tree["name"], tree["count"], tree["failed"]) == ("tool search", 1, 0)
    assert tree["ms"] == pytest.approx(search["ms"])
    assert "Search" in _names(tree)

    _tokens, token = await _issue(app, "map")
    auth = {"Authorization": f"Bearer {token}"}
    await _ok(client, "outline", {"subject": "demo"}, headers=auth)
    await asyncio.to_thread(flush_tracing)
    (run,) = [r["span_id"] for r, a in _tool_spans(traces) if a.get("groundly.kind") == "run"]
    for unknown in ("0" * 16, "x", run):
        r = await client.get(f"/api/activity/{unknown}/trace")
        assert (r.status_code, r.json()) == (404, {"detail": "that call isn't kept"}), unknown


async def test_a_run_is_in_neither_list(served, traces, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    _tokens, token = await _issue(app, "map")
    auth = {"Authorization": f"Bearer {token}"}
    await _ok(client, "outline", {"subject": "demo"}, headers=auth, agent="run-agent")
    await _ok(client, "list_subjects", {})

    found = await _activity(client)
    assert [c["tool"] for c in found["calls"]] == ["list_subjects"]
    assert [a["name"] for a in found["agents"]] == ["claude-code"]


async def test_a_locked_file_holds_nothing_up(served, traces):
    _app, client = served
    await _ok(client, "list_subjects", {})
    assert (await _activity(client))["calls"]

    holder = await asyncio.create_subprocess_exec(
        sys.executable, "-c", LOCK, str(traces), stdin=PIPE, stdout=PIPE
    )
    assert holder.stdin and holder.stdout
    try:
        assert (await holder.stdout.readline()).strip() == b"locked"
        await _ok(client, "list_subjects", {})  # a span that can't be written meanwhile
        began = time.monotonic()
        reading = asyncio.create_task(client.get("/api/activity"))
        await asyncio.sleep(0.2)
        asked = time.monotonic()
        status = await client.get("/api/status")
        assert status.status_code == 200 and time.monotonic() - asked < 0.5
        assert not reading.done()
        r = await reading
        assert r.status_code == 200 and time.monotonic() - began < 3
        assert r.json()["calls"]
    finally:
        holder.stdin.close()
        await holder.wait()


async def test_a_damaged_file_is_a_named_error(served, tmp_path):
    app, client = served
    store = await app.state.dishka_container.get(JobStore)
    job = await store.add(Job("index", "demo", None, state="succeeded", created_at="t"))
    db = tmp_path / "home" / "traces.db"
    assert await _activity(client) == NOTHING
    assert await _job_trace(client, job.id) is None

    for left in db.parent.glob("traces.db*"):
        left.unlink()
    db.write_bytes(b"this is no database " * 500)
    for route in ("/api/activity", "/api/activity/x/trace", f"/api/jobs/{job.id}/trace"):
        r = await client.get(route)
        assert (r.status_code, r.json()) == (409, {"detail": UNREADABLE}), route
        assert str(tmp_path) not in r.text
    assert (await client.get("/api/jobs")).status_code == 200
    db.unlink()
    assert await _activity(client) == NOTHING


class _Recording(FixedWorker):
    def __init__(self) -> None:
        super().__init__(httpx.AsyncClient())
        self.used: list[str] = []

    def use(self, work: str):
        self.used.append(work)
        return super().use(work)


@pytest.mark.parametrize("real", [True, False], ids=["a supervisor", "a recording worker"])
async def test_reading_starts_no_service(tmp_path, traces, real):
    home = tmp_path / "home"
    worker = rag_supervisor(Settings(home=home)) if real else _Recording()
    async with _serving(home, worker) as (app, client):
        store = await app.state.dishka_container.get(JobStore)
        job = await store.add(Job("index", "demo", None, state="succeeded", created_at="t"))
        await _ok(client, "list_subjects", {})
        (listed,) = (await _activity(client))["calls"]
        assert (await client.get(f"/api/activity/{listed['id']}/trace")).status_code == 200
        assert await _job_trace(client, job.id) is None

        if isinstance(worker, _Recording):
            assert worker.used == []
        else:
            assert worker.state.state == "stopped"
        for port in (BridgeControl, SandboxControl):
            assert (await app.state.dishka_container.get(port)).used == []


async def test_an_index_job_opens_its_tree(served, traces, tmp_path):
    _app, client = served
    folder = tmp_path / "corpus"
    folder.mkdir()
    for name in ("first.txt", "second.txt"):
        (folder / name).write_text(f"The {name} note: a page fault occurs on a missing page.\n")
    for name, (data, _) in DAMAGED.items():
        (folder / name).write_bytes(data)
    locked = folder / "locked.txt"
    locked.write_text("secret")
    locked.chmod(0)
    try:
        job = await indexed(client, "demo", path=str(folder))
    finally:
        locked.chmod(0o600)
    assert len([i for i in job["items"] if i["status"] == "failed"]) == 3, job

    tree = await _tree(client, job["id"])
    assert tree["name"] == "job"
    (files,) = [step for step in _steps(tree) if step["name"] == "file"]
    assert (files["count"], files["failed"]) == (4, 2)  # Core never sends the locked one on


async def test_an_import_opens_its_tree(served, traces, tmp_path):
    _app, client = served
    await _index(client, tmp_path)
    job = await _imported(client, await _export(client, tmp_path), name="copy")
    assert job["state"] == "succeeded", job

    tree = await _tree(client, job["id"])
    assert tree["name"] == "job" and "RunImportJob" in _names(tree)


async def test_a_run_opens_its_tree(tmp_path, traces, cached_models):
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course()
        rc.script({"call": "outline", "arguments": {"subject": "demo"}})
        job = await rc.finished(await rc.start("map"))

        tree = await _tree(rc.client, job["id"])
        assert tree["name"] == "job" and "tool outline" in _names(tree)


@pytest.fixture
async def held(tmp_path, cached_models):
    """Core whose RAG holds `/index` while the gate is closed."""
    gate = asyncio.Event()
    gate.set()

    class Held(httpx.ASGITransport):
        async def handle_async_request(self, request):
            if request.url.path == "/index":
                await gate.wait()
            return await super().handle_async_request(request)

    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=Held(rag_app), base_url="http://rag", headers={"Authorization": "Bearer t"}
    )
    async with _serving(tmp_path / "home", FixedWorker(rag_client)) as (app, client):
        try:
            yield app, client, gate
        finally:
            gate.set()


async def test_a_job_without_a_tree_says_null(held, traces, tmp_path):
    app, client, gate = held

    async def queue(subject: str) -> int:
        folder = tmp_path / subject
        folder.mkdir()
        (folder / "note.txt").write_text("A page fault occurs on a missing page.\n")
        r = await client.post(f"/api/subjects/{subject}/index", json={"path": str(folder)})
        assert r.status_code == 202, r.text
        return r.json()["id"]

    pruned = await queue("first")
    await wait_job(client, pruned)
    await _tree(client, pruned)
    with closing(sqlite3.connect(traces)) as conn, conn:
        conn.execute("delete from spans")

    gate.clear()
    working = await queue("second")
    async with asyncio.timeout(30):
        while (await client.get(f"/api/jobs/{working}")).json()["state"] != "running":
            await asyncio.sleep(0.02)
    waiting = await queue("third")
    r = await client.post(f"/api/jobs/{waiting}/cancel", json={})
    assert r.json()["state"] == "cancelled", r.text
    store = await app.state.dishka_container.get(JobStore)
    crashed = await store.add(
        Job("index", "fourth", None, state="interrupted", created_at="t", started_at="t")
    )

    for job_id in (working, waiting, pruned, crashed.id):
        assert await _job_trace(client, job_id) is None, job_id
    assert (await client.get("/api/jobs/999/trace")).status_code == 404
    gate.set()
    await wait_job(client, working)


async def test_v1s_activity_db_is_left_alone(served, traces, tmp_path):
    app, client = served
    store = await app.state.dishka_container.get(JobStore)
    job = await store.add(Job("index", "demo", None, state="succeeded", created_at="t"))
    old = tmp_path / "home" / "activity.db"
    old.write_bytes(b"what v1 left")
    os.utime(old, ns=(1_000_000_000, 1_000_000_000))

    await _ok(client, "list_subjects", {})
    (listed,) = (await _activity(client))["calls"]
    await client.get(f"/api/activity/{listed['id']}/trace")
    await _job_trace(client, job.id)

    assert (old.read_bytes(), old.stat().st_mtime_ns) == (b"what v1 left", 1_000_000_000)
