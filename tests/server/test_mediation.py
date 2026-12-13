import asyncio
import sqlite3
from dataclasses import dataclass

import httpx
import pytest
from groundly_server.app import build_app
from groundly_server.infra.mediation import build_mediator
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing
from mediary import notification
from mediary.cqrs import Command, command

from tests.conftest import indexed, running
from tests.worker import FixedWorker


@command
@dataclass(frozen=True)
class Explode(Command[int]):
    path: str


async def explode(cmd: Explode) -> int:
    raise FileNotFoundError(f"cannot open {cmd.path}")


@notification
@dataclass(frozen=True)
class Happened:
    n: int


async def bad_subscriber(event: Happened) -> None:
    raise RuntimeError("subscriber broke")


async def test_a_failed_operation_never_puts_its_message_in_a_trace(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    m = build_mediator(lambda m: m.register(Explode, explode))
    with pytest.raises(FileNotFoundError):
        await m.send(Explode("/Users/someone/private/Secret Notes.pdf"))
    shutdown_tracing()
    rows = sqlite3.connect(db).execute("select name, status, attributes from spans").fetchall()
    assert rows and rows[0][0] == "Explode"
    assert "FileNotFoundError" in rows[0][1]
    assert "Secret Notes" not in repr(rows) and "/Users/someone" not in repr(rows)


async def test_a_raising_subscriber_never_fails_the_publisher():
    m = build_mediator(lambda m: m.register(Happened, bad_subscriber))
    await m.publish(Happened(1))


async def test_a_job_runs_inside_a_mediary_dispatch(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "intro.md").write_text("# Intro\n\nSome course text.")
    try:
        job = await indexed(client, "demo", path=str(folder))
    finally:
        shutdown_tracing()
    assert job["state"] == "succeeded"
    with sqlite3.connect(db) as conn:
        rows = conn.execute("select name, status from spans where name = 'RunIndexJob'").fetchall()
    assert len(rows) == 1
    assert "ERROR" not in rows[0][1]


async def test_cancelling_the_worker_cancels_the_dispatch_on_shutdown(tmp_path):
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/indexed":
            return httpx.Response(200, json={"files": []})
        if request.url.path == "/models/install":
            return httpx.Response(200, json={"models": [], "disk": 0})
        if request.url.path == "/index":
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return httpx.Response(404)

    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "intro.md").write_text("# Intro\n")
    rag_client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://rag")
    app = build_app(Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client))
    try:
        async with (
            running(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
            ) as client,
        ):
            r = await client.post("/api/subjects/demo/index", json={"path": str(folder)})
            assert r.status_code == 202
            await asyncio.wait_for(entered.wait(), 2)
        await asyncio.wait_for(cancelled.wait(), 2)
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("select name, status from spans where name = 'RunIndexJob'").fetchall()
    assert rows == [("RunIndexJob", "ERROR: CancelledError")]
