"""The agent's limit from the page's requests to the agent's session: all real but the agent."""

import asyncio
import inspect
import json
import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from groundly_bridge.app import create_app
from groundly_bridge.profiles import Unavailable
from groundly_server.infra import bridge as agent_bridge
from groundly_server.modules.jobs import application as jobs_application
from groundly_server.modules.runs import application as runs_application
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import until_jobs_traced
from tests.runs import RunCore, run_core

RESET = (datetime.now(UTC) + timedelta(days=3)).replace(second=0, microsecond=0)
_LOCAL = RESET.astimezone()
REFUSED = (
    f"Fake Claude's 5-hour limit is reached. "
    f"It resets on {_LOCAL.day} {_LOCAL:%B} at {_LOCAL:%H:%M}."
)
UPDATE = "npm install -g the-adapter"


def _quota(percent: float, state: str = "available") -> dict:
    meter = {"meterId": "m", "usedPercent": percent, "window": "PT5H"}
    meter["resetsAt"] = RESET.isoformat()
    return {"pools": [{"poolId": "plan", "state": state, "meters": [meter]}]}


BELOW, AT_LIMIT = _quota(40), _quota(100, "exhausted")


async def _usage(rc: RunCore) -> dict:
    r = await rc.client.get("/api/runs/agents/claude/usage")
    assert r.status_code == 200, r.text
    return r.json()


async def _runs(rc: RunCore) -> list[dict]:
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    return [j for j in jobs if j["kind"] == "run"]


def test_the_waits_for_the_limit():
    of_bridge = inspect.signature(create_app).parameters
    assert of_bridge["usage_limit"].default == runs_application._LIMIT_WAIT == 10
    # Core outwaits the bridge, which may wait for a reading of the models first.
    longest = of_bridge["options_limit"].default + of_bridge["usage_limit"].default
    assert agent_bridge._USAGE_DEADLINE > longest


async def test_a_click_at_the_limit_is_409_with_the_reset_time(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, script={"quota": AT_LIMIT}) as rc:
        await rc.course()
        r = await rc.request()
        assert (r.status_code, r.json()) == (409, {"detail": REFUSED, "code": "limit_reached"})
        assert await _runs(rc) == []
        (plan,) = (await _usage(rc))["pools"]
        assert plan["meters"][0]["used"] == 100


async def test_a_run_that_starts_at_the_limit_fails(tmp_path, cached_models, monkeypatch):
    monkeypatch.setattr(jobs_application, "MAX_WORKING_RUNS", 1)
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course("other")
        await rc.course()
        rc.script({"sleep": 60}, quota=BELOW)
        blocker = await rc.start("map", "other")
        async with asyncio.timeout(30):
            while not rc.seen.get("prompts"):
                await asyncio.sleep(0.02)
        waiting = await rc.start("map")
        rc.script(quota=AT_LIMIT)
        await rc.client.post(f"/api/jobs/{blocker}/cancel", json={})
        job = await rc.finished(waiting)
        assert (job["state"], job["error"]) == ("failed", REFUSED)
        assert rc.seen["prompts"] == []


async def test_the_limit_is_read_once_a_minute(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, script={"quota": BELOW}) as rc:
        await rc.course()
        first, second = await asyncio.gather(_usage(rc), _usage(rc))
        assert first == second and len(rc.launches) == 1
        await rc.finished(await rc.start())
        assert len(rc.launches) == 2  # the run's own: the click used the held reading


async def test_opening_a_course_reads_no_limit(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, script={"quota": AT_LIMIT}) as rc:
        await rc.course()
        for path in ("/api/runs/agents", "/api/subjects", "/api/subjects/demo/tree", "/api/jobs"):
            assert (await rc.client.get(path)).status_code == 200
        assert rc.launches == []


@pytest.mark.parametrize(
    ("script", "command"),
    [
        ({}, UPDATE),
        ({"quota": {"error": {"code": -32603}}}, None),
        ({"quota": {"pools": []}}, None),
    ],
    ids=["older adapter", "error", "no pools"],
)
async def test_an_unread_limit_starts_the_run(tmp_path, cached_models, script, command):
    async with run_core(tmp_path, cached_models, script=script) as rc:
        await rc.course()
        assert await _usage(rc) == {"pools": [], "update_command": command}
        job = await rc.finished(await rc.start())
        assert job["state"] == "succeeded", job


@pytest.mark.parametrize(
    ("agent", "missing", "status"),
    [("codex", None, 409), ("claude", Unavailable("the adapter is missing", UPDATE), 503)],
    ids=["not offered", "not installed"],
)
async def test_an_agent_that_cannot_run_has_no_usage(
    tmp_path, cached_models, agent, missing, status
):
    async with run_core(tmp_path, cached_models, missing=missing) as rc:
        r = await rc.client.get(f"/api/runs/agents/{agent}/usage")
        assert r.status_code == status, r.text
        assert rc.launches == []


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


CANARIES = ("NAME-CANARY", "canary@example.com", "PLAN-CANARY", "https://canary.example/x")


def _secret(pool_id: str, percent: float, state: str) -> dict:
    name, email, plan, link = CANARIES
    private = {"description": f"{name} {email} {plan}", "url": link}
    private["_meta"] = {"account": email, "plan": plan}
    meter = {"meterId": email, "label": name, "usedPercent": percent, "window": "PT5H"}
    meter |= {"resetsAt": RESET.isoformat()} | private
    return {"poolId": pool_id, "label": plan, "state": state, "meters": [meter]} | private


async def test_nothing_private_is_kept(traced, tmp_path, cached_models, caplog, monkeypatch):
    monkeypatch.setattr(jobs_application, "MAX_WORKING_RUNS", 1)
    caplog.set_level(logging.DEBUG)
    access, kept = logging.getLogger("uvicorn.access"), _Kept()
    level = access.level

    def listen() -> None:
        """Only once a Core is served: starting one sets the logger up anew."""
        access.addHandler(kept)
        access.setLevel(logging.INFO)

    name, email, plan, _link = CANARIES
    said = []
    try:
        async with run_core(_folder(tmp_path, "ran"), cached_models) as rc:
            listen()
            await rc.course("other")
            await rc.course()
            below = {"pools": [_secret("plan", 1, "available")]}
            rc.script({"sleep": 60}, quota=below)
            blocker = await rc.start("map", "other")
            async with asyncio.timeout(30):
                while not rc.seen.get("prompts"):
                    await asyncio.sleep(0.02)
            waiting = await rc.start("map")
            full = {"pools": [_secret("plan", 100, "exhausted")]}
            full["pools"].append(_secret(f"seven_day_{name}", 100, "exhausted"))
            rc.script(quota=full)
            await rc.client.post(f"/api/jobs/{blocker}/cancel", json={})
            ended = await rc.finished(waiting)
            assert (ended["state"], ended["error"]) == ("failed", REFUSED)
            assert rc.seen["quota_asked"] == 1
            await until_jobs_traced(traced, blocker, waiting)
            said.append(json.dumps(await _runs(rc)))
            said.append(_bytes(rc))
        # A new Core holds no reading, so the click reads the full limit and is refused.
        async with run_core(
            _folder(tmp_path, "clicked"), cached_models, script={"quota": full}
        ) as rc:
            listen()
            await rc.course()
            found = await _usage(rc)
            assert [p["label"] for p in found["pools"]] == ["Plan", "Another model"]
            refused = await rc.request()
            assert refused.status_code == 409, refused.text
            failed = {"error": {"code": -32603, "data": {"account": email, "plan": plan}}}
            said += [json.dumps(found), refused.text, _bytes(rc)]
        async with run_core(
            _folder(tmp_path, "failed"), cached_models, script={"quota": failed}
        ) as rc:
            listen()
            await rc.course()
            said.append(json.dumps(await _usage(rc)))
            await rc.finished(await rc.start())
            said.append(_bytes(rc))
    finally:
        access.removeHandler(kept)
        access.setLevel(level)
    shutdown_tracing()  # flushes
    with closing(sqlite3.connect(traced)) as conn:
        spans = conn.execute("select * from spans").fetchall()
    assert spans and any("/usage" in line for line in kept.lines)
    said += [json.dumps([list(map(str, row)) for row in spans]), caplog.text, *kept.lines]
    for canary in (*CANARIES, "SECRET-AGENT-TEXT"):
        assert not any(canary in text for text in said), canary


def _folder(parent: Path, name: str) -> Path:
    found = parent / name
    found.mkdir()
    return found


def _bytes(rc: RunCore) -> str:
    """Every byte of the job database and its write-ahead log."""
    found = [p for p in rc.home.rglob("jobs.db*") if p.is_file()]
    assert any(p.name == "jobs.db" for p in found)
    return "".join(p.read_bytes().decode("latin-1") for p in found)
