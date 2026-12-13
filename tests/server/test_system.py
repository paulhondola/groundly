"""Tests for Core's system module: status, model unloading, and idle worker stop."""

import asyncio
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from groundly_contracts.rag import WorkerHealth
from groundly_contracts.runtime import VERSION
from groundly_server.app import build_app
from groundly_server.infra.supervisor import Supervisor
from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.system import GetStatus, UnloadModels, WorkerState
from groundly_server.modules.system.application import (
    GetStatusHandler,
    StopIdleWorkerHandler,
    UnloadModelsHandler,
)
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import running
from tests.worker import FixedWorker

STUB_PATH = Path(__file__).with_name("stub_service.py")


class _FakeHandle:
    def __init__(self, delay: float, callback: Callable[[], None]) -> None:
        self.delay = delay
        self.callback = callback
        self.is_cancelled = False

    def cancel(self) -> None:
        self.is_cancelled = True

    def cancelled(self) -> bool:
        return self.is_cancelled


class _FakeTimer:
    def __init__(self) -> None:
        self.handles: list[_FakeHandle] = []

    def call_later(self, delay: float, callback: Callable[[], None]) -> _FakeHandle:
        handle = _FakeHandle(delay, callback)
        self.handles.append(handle)
        return handle

    @property
    def active(self) -> list[_FakeHandle]:
        return [h for h in self.handles if not h.is_cancelled]

    def fire_last(self) -> None:
        self.active[-1].callback()


class _FakeWorker:
    def __init__(
        self,
        *,
        health: WorkerHealth | None = None,
        unload_result: bool | Exception = True,
        stop_result: bool = True,
    ) -> None:
        self._health = health
        self._unload_result = unload_result
        self._stop_result = stop_result
        self.unload_calls = 0
        self.stop_calls = 0

    @property
    def state(self) -> WorkerState:
        return WorkerState("running" if self._health is not None else "stopped", None, None)

    async def health(self) -> WorkerHealth | None:
        return self._health

    async def stop_if_idle(self) -> bool:
        self.stop_calls += 1
        return self._stop_result

    async def unload(self) -> bool:
        self.unload_calls += 1
        if isinstance(self._unload_result, Exception):
            raise self._unload_result
        return self._unload_result


class _FakeJobs:
    def __init__(self, running_job: tuple[int, str] | None = None, queued_count: int = 0) -> None:
        self._running = running_job
        self._queued = queued_count

    def running(self) -> tuple[int, str] | None:
        return self._running

    def queued(self) -> int:
        return self._queued


async def test_unload_during_a_job_names_the_job_even_between_rag_calls() -> None:
    worker = _FakeWorker(health=WorkerHealth(working=[], loaded=[]), unload_result=True)
    jobs = _FakeJobs(running_job=(7, "os"))
    handler = UnloadModelsHandler(worker, jobs)

    with pytest.raises(WorkerBusy, match="job 7 is indexing os"):
        await handler.handle(UnloadModels())

    assert worker.unload_calls == 0


async def test_unload_passes_the_supervisors_answer_through() -> None:
    jobs = _FakeJobs(running_job=None)

    assert await UnloadModelsHandler(_FakeWorker(unload_result=True), jobs).handle(UnloadModels())
    assert not await UnloadModelsHandler(_FakeWorker(unload_result=False), jobs).handle(
        UnloadModels()
    )

    with pytest.raises(WorkerBusy, match="a search"):
        await UnloadModelsHandler(_FakeWorker(unload_result=WorkerBusy(["a search"])), jobs).handle(
            UnloadModels()
        )


async def test_status_and_stop_idle_delegate_to_worker_control() -> None:
    ready_worker = _FakeWorker(health=WorkerHealth(working=[], loaded=["bge-m3"]))
    down_worker = _FakeWorker(health=None)

    ready = await GetStatusHandler(ready_worker).handle(GetStatus())
    down = await GetStatusHandler(down_worker).handle(GetStatus())
    assert (ready.version, ready.rag) == (VERSION, "ready")
    assert (down.version, down.rag) == (VERSION, "down")

    await StopIdleWorkerHandler(ready_worker).handle(None)  # type: ignore[arg-type]
    assert ready_worker.stop_calls == 1


async def test_the_idle_timer_stops_rag_through_the_mediator(tmp_path: Path) -> None:
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    timer = _FakeTimer()
    sup = Supervisor(
        argv=[sys.executable, str(STUB_PATH)],
        env={},
        log_path=tmp_path / "rag.log",
        idle_seconds=900,
        call_later=timer.call_later,
    )
    app = build_app(Settings(home=tmp_path / "home", port=8765), sup)
    try:
        async with running(app):
            async with sup.use("a search") as client:
                r = await client.get("/pid")
                assert r.status_code == 200
            assert sup.state.state == "running"
            assert len(timer.active) == 1

            timer.fire_last()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5.0
            while sup.state.state != "stopped" or sup._idle_task is not None:
                assert loop.time() < deadline, f"worker did not stop: {sup.state}"
                await asyncio.sleep(0.01)

            assert sup.state.state == "stopped"
            assert sup.state.cause == "idle for 15 minutes"
    finally:
        await sup.shutdown()
        shutdown_tracing()

    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "select name, status from spans where name = 'StopIdleWorker'"
        ).fetchall()
    assert len(rows) == 1
    assert "ERROR" not in rows[0][1]


async def test_unload_route_returns_200_when_idle_and_409_when_busy(tmp_path: Path) -> None:
    class _BusyOnceWorker(FixedWorker):
        def __init__(self) -> None:
            super().__init__(httpx.AsyncClient())
            self.busy = False

        async def unload(self) -> bool:
            if self.busy:
                raise WorkerBusy(["a search"])
            return True

    worker = _BusyOnceWorker()
    app = build_app(Settings(home=tmp_path / "home", port=8765), worker)
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        ok = await client.post("/api/models/unload", json={})
        assert ok.status_code == 200 and ok.json() == {"stopped": True}

        worker.busy = True
        busy = await client.post("/api/models/unload", json={})
        assert busy.status_code == 409
        assert "a search" in busy.json()["detail"]


async def test_model_admin_handlers_and_job_busy_refusal() -> None:
    from groundly_contracts.api import ModelInfo, ModelList
    from groundly_server.modules.system import InstallModels, ListModels, UninstallModels
    from groundly_server.modules.system.application import (
        InstallModelsHandler,
        ListModelsHandler,
        UninstallModelsHandler,
    )

    sample = ModelList(
        models=[
            ModelInfo(
                name="bge-m3",
                revision="5617a9f61b02",
                state="installed",
                size=100,
                downloaded=100,
                total=100,
            )
        ],
        disk=100,
    )

    class _FakeModelAdmin:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def models(self) -> ModelList:
            self.calls.append("models")
            return sample

        async def install(self) -> ModelList:
            self.calls.append("install")
            return sample

        async def uninstall(self) -> int:
            self.calls.append("uninstall")
            return 100

    admin = _FakeModelAdmin()
    assert await ListModelsHandler(admin).handle(ListModels()) == sample
    assert await InstallModelsHandler(admin).handle(InstallModels()) == sample

    busy_jobs = _FakeJobs(running_job=(7, "os"))
    with pytest.raises(WorkerBusy, match="job 7 is indexing os"):
        await UninstallModelsHandler(admin, busy_jobs).handle(UninstallModels())
    assert "uninstall" not in admin.calls

    idle_jobs = _FakeJobs(running_job=None)
    assert await UninstallModelsHandler(admin, idle_jobs).handle(UninstallModels()) == 100
    assert admin.calls == ["models", "install", "uninstall"]


async def test_model_routes_delegate_and_return_409_when_busy(tmp_path: Path) -> None:
    app = build_app(
        Settings(home=tmp_path / "home", port=8765),
        FixedWorker(
            httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        json={"freed": 0, "working": ["a search"]}
                        if req.url.path == "/models/uninstall"
                        else {"models": [], "disk": 0},
                    )
                ),
                base_url="http://rag",
            )
        ),
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        listed = await client.get("/api/models")
        assert listed.status_code == 200 and listed.json() == {"models": [], "disk": 0}

        installed = await client.post("/api/models/install", json={})
        assert installed.status_code == 200 and installed.json() == {"models": [], "disk": 0}

        busy = await client.post("/api/models/uninstall", json={})
        assert busy.status_code == 409 and "a search" in busy.json()["detail"]
