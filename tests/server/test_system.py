"""Tests for Core's system module: status, model unloading, and idle worker stop."""

import asyncio
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from groundly_contracts.api import ServiceStatus
from groundly_contracts.rag import WorkerHealth
from groundly_contracts.runtime import VERSION
from groundly_contracts.sandbox import SandboxHealth, SandboxSupport
from groundly_server.app import build_app
from groundly_server.infra.rag import RAG_PROTOCOL
from groundly_server.infra.supervisor import Supervisor
from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.system import GetStatus, UnloadModels, WorkerState
from groundly_server.modules.system import application as system_application
from groundly_server.modules.system.application import (
    GetStatusHandler,
    StopIdleWorker,
    StopIdleWorkerHandler,
    UnloadModelsHandler,
)
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import running
from tests.worker import FixedWorker, no_agents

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
        worker_state: WorkerState | None = None,
        unload_result: bool | Exception = True,
        stop_result: bool = True,
    ) -> None:
        self._health = health
        self._state = worker_state or WorkerState(
            "running" if health is not None else "stopped",
            222 if health is not None else None,
            None,
        )
        self._unload_result = unload_result
        self._stop_result = stop_result
        self.unload_calls = 0
        self.stop_calls = 0
        self.health_calls = 0
        self.use_calls = 0

    @property
    def state(self) -> WorkerState:
        return self._state

    async def health(self) -> WorkerHealth | None:
        self.health_calls += 1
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
    def __init__(
        self,
        running_job: tuple[int, str] | None = None,
        queued_count: int = 0,
        working: int | None = None,
    ) -> None:
        self._working = working
        self._running = running_job
        self._queued = queued_count

    def running(self) -> tuple[int, str] | None:
        return self._running

    def working(self) -> int:
        return self._working if self._working is not None else int(self._running is not None)

    def queued(self) -> int:
        return self._queued


def _status(worker, jobs, memory, bridge=None, sandbox=None) -> GetStatusHandler:
    return GetStatusHandler(worker, bridge or _FakeWorker(), sandbox or _FakeWorker(), jobs, memory)


class _FakeMemory:
    def __init__(
        self, by_pid: dict[int, int] | None = None, children: dict[int, int] | None = None
    ) -> None:
        self._by_pid = by_pid or {}
        self._children = children or {}

    def memory_mb(self, pid: int) -> int | None:
        return self._by_pid.get(pid)

    def children_mb(self, pid: int) -> int | None:
        return self._children.get(pid)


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


@pytest.mark.parametrize("state", ["stopped", "starting", "running", "not_answering"])
async def test_status_reports_each_rag_state_without_a_use(
    state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("os.getpid", lambda: 111)
    memory = _FakeMemory(by_pid={111: 124, 222: 1180}, children={222: 812})
    jobs = _FakeJobs(running_job=(7, "os") if state == "running" else None, queued_count=2)

    if state == "stopped":
        worker = _FakeWorker(worker_state=WorkerState("stopped", None, "idle for 15 minutes"))
        expected_health_calls = 0
    elif state == "starting":
        worker = _FakeWorker(worker_state=WorkerState("starting", 222, "SIGKILL"))
        expected_health_calls = 0
    elif state == "running":
        worker = _FakeWorker(
            worker_state=WorkerState("running", 222, None),
            health=WorkerHealth(working=["indexing os"], loaded=["bge-m3"]),
        )
        expected_health_calls = 1
    else:
        worker = _FakeWorker(worker_state=WorkerState("running", 222, None), health=None)
        expected_health_calls = 1

    status = await _status(worker, jobs, memory).handle(GetStatus())

    assert worker.use_calls == 0
    assert worker.health_calls == expected_health_calls
    assert status.version == VERSION
    assert status.core.memory_mb == 124
    assert status.rag.state == state
    assert status.jobs.running == (1 if state == "running" else 0)
    assert status.jobs.queued == 2

    if state == "stopped":
        assert status.rag.cause == "idle for 15 minutes"
        assert (status.rag.memory_mb, status.rag.children_mb, status.rag.models) == (None, None, [])
    elif state == "starting":
        assert status.rag.cause is None
        assert (status.rag.memory_mb, status.rag.children_mb, status.rag.models) == (1180, 812, [])
    elif state == "running":
        assert status.rag.cause is None
        assert status.rag.memory_mb == 1180
        assert status.rag.children_mb == 812
        assert status.rag.models == ["bge-m3"]
    else:
        assert status.rag.cause is None
        assert status.rag.memory_mb == 1180
        assert status.rag.children_mb == 812
        assert status.rag.models == []


async def test_status_handles_mid_probe_crash_and_caps_long_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("os.getpid", lambda: 111)
    memory = _FakeMemory(by_pid={111: 64, 222: 500})

    class _CrashingMidProbeWorker(_FakeWorker):
        async def health(self) -> WorkerHealth | None:
            self.health_calls += 1
            self._state = WorkerState("stopped", None, "x" * 260, "failed")
            return None

    worker = _CrashingMidProbeWorker(worker_state=WorkerState("running", 222, None))
    status = await _status(worker, _FakeJobs(), memory).handle(GetStatus())
    assert (status.rag.state, status.rag.ended) == ("stopped", "failed")
    assert status.rag.cause is not None and len(status.rag.cause) == 200
    assert status.rag.memory_mb is None
    assert status.rag.children_mb is None
    assert status.rag.models == []


async def test_status_fits_every_clients_probe() -> None:
    from groundly_contracts.api import CoreStatus, JobCounts, RagStatus, ServiceStatus, Status
    from pydantic import ValidationError

    worst = Status(
        version=VERSION,
        core=CoreStatus(memory_mb=999_999),
        rag=RagStatus(
            state="not_answering",
            cause="x" * 200,
            memory_mb=999_999,
            children_mb=999_999,
            models=["bge-m3", "bge-reranker-v2-m3"],
            ended="failed",
        ),
        jobs=JobCounts(running=999_999, queued=999_999),
        bridge=(
            service := ServiceStatus(
                state="not_answering",
                cause="x" * 200,
                memory_mb=999_999,
                children_mb=999_999,
                ended="failed",
            )
        ),
        sandbox=service,
    )
    assert len(worst.model_dump_json().encode("utf-8")) < 4096

    with pytest.raises(ValidationError):
        RagStatus(state="stopped", cause="x" * 201, memory_mb=None, children_mb=None, models=[])


async def test_stop_idle_delegates_to_worker_control() -> None:
    worker = _FakeWorker()
    await StopIdleWorkerHandler(worker, _FakeWorker(), _FakeWorker()).handle(StopIdleWorker())
    assert worker.stop_calls == 1


async def test_the_idle_timer_stops_rag_through_the_mediator(tmp_path: Path) -> None:
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    timer = _FakeTimer()
    sup = Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, str(STUB_PATH)],
        env={},
        log_path=tmp_path / "rag.log",
        idle_seconds=900,
        call_later=timer.call_later,
    )
    app = build_app(Settings(home=tmp_path / "home", port=8765), sup, *no_agents())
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
    app = build_app(Settings(home=tmp_path / "home", port=8765), worker, *no_agents())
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

        async def install(self, name: str | None = None) -> ModelList:
            self.calls.append("install" if name is None else f"install {name}")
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
    await InstallModelsHandler(admin).handle(InstallModels("mineru"))
    assert admin.calls == ["models", "install", "uninstall", "install mineru"]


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
        *no_agents(),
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


@pytest.mark.parametrize("status", [422, 409, 502])
async def test_a_named_install_passes_the_name_on_and_keeps_the_refusal(
    tmp_path: Path, status: int
) -> None:
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(status, json={"detail": "the cause"})

    app = build_app(
        Settings(home=tmp_path / "home", port=8765),
        FixedWorker(
            httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://rag")
        ),
        *no_agents(),
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        refused = await client.post("/api/models/install", json={"name": "mineru"})
        assert (refused.status_code, refused.json()) == (status, {"detail": "the cause"})
        empty = await client.post("/api/models/install", json={"name": ""})
        assert empty.status_code == status  # the service answers it, as any name

    assert sent == [
        b'{"purpose":"model","model":"mineru"}',
        b'{"purpose":"model","model":""}',
    ]


@pytest.fixture
def supported_platform(monkeypatch):
    def fake(cause: str | None = None) -> None:
        answer = SandboxSupport(supported=cause is None, cause=cause)
        monkeypatch.setattr(system_application, "platform_support", lambda: answer)

    fake()
    return fake


async def test_status_shows_both_services_and_asking_starts_neither(supported_platform) -> None:
    bridge = _FakeWorker(worker_state=WorkerState("stopped", None, "idle for 5 minutes"))
    sandbox = _FakeWorker(
        health=WorkerHealth(working=[], loaded=[]),
        worker_state=WorkerState("running", 222, None),
    )
    memory = _FakeMemory({222: 40}, {222: 500})
    handler = _status(_FakeWorker(), _FakeJobs(), memory, bridge, sandbox)

    status = await handler.handle(GetStatus())

    assert status.bridge == ServiceStatus(
        state="stopped", cause="idle for 5 minutes", memory_mb=None, children_mb=None
    )
    assert status.sandbox.state == "running" and status.sandbox.cause is None
    assert (status.sandbox.memory_mb, status.sandbox.children_mb) == (40, 500)
    assert bridge.health_calls == 0 and bridge.use_calls == 0 and sandbox.use_calls == 0


async def test_status_names_the_cause_on_a_platform_with_no_sandbox(supported_platform) -> None:
    supported_platform("Groundly has no sandbox here")
    sandbox = _FakeWorker()
    handler = _status(_FakeWorker(), _FakeJobs(), _FakeMemory(), sandbox=sandbox)

    status = await handler.handle(GetStatus())

    assert status.sandbox.state == "stopped"
    assert status.sandbox.cause == "Groundly has no sandbox here"
    assert status.bridge.cause is None
    assert sandbox.use_calls == 0


async def test_status_names_the_trials_cause_while_the_service_runs(supported_platform) -> None:
    support = SandboxSupport(supported=False, cause="bubblewrap can't start here: boom")
    sandbox = _FakeWorker(
        health=SandboxHealth(working=[], support=support),
        worker_state=WorkerState("running", 222, None),
    )
    handler = _status(_FakeWorker(), _FakeJobs(), _FakeMemory(), sandbox=sandbox)

    status = await handler.handle(GetStatus())

    assert (status.sandbox.state, status.sandbox.cause) == ("running", support.cause)
    assert status.sandbox.ended is None
    assert sandbox.use_calls == 0


@pytest.mark.parametrize("name", ["bridge", "sandbox"])
async def test_an_idle_bridge_and_sandbox_are_stopped_by_a_dispatched_command(
    tmp_path: Path, name: str
) -> None:
    services = dict(zip(("bridge", "sandbox"), no_agents(), strict=True))
    rag = _FakeWorker()
    app = build_app(Settings(home=tmp_path / "home", port=8765), rag, **services)
    stopped: list[str] = []
    for label, service in services.items():

        async def stop(label: str = label) -> bool:
            stopped.append(label)
            return True

        service.stop_if_idle = stop  # type: ignore[method-assign]
    async with running(app):
        on_idle = services[name].on_idle
        assert on_idle is not None
        await on_idle()
    assert stopped == [name] and rag.stop_calls == 0
    assert services[name].on_idle is None


async def test_job_counts_cover_both_lanes(supported_platform) -> None:
    jobs = _FakeJobs(running_job=(7, "os"), queued_count=3, working=4)
    status = await _status(_FakeWorker(), jobs, _FakeMemory()).handle(GetStatus())
    assert (status.jobs.running, status.jobs.queued) == (4, 3)


async def test_status_says_how_a_service_ended(supported_platform) -> None:
    rag = _FakeWorker(worker_state=WorkerState("stopped", None, "unloaded", "asleep"))
    bridge = _FakeWorker(worker_state=WorkerState("stopped", None, "SIGKILL", "failed"))
    sandbox = _FakeWorker(worker_state=WorkerState("starting", 222, "SIGKILL", "failed"))
    handler = _status(rag, _FakeJobs(), _FakeMemory(), bridge, sandbox)

    status = await handler.handle(GetStatus())

    assert (status.rag.ended, status.bridge.ended, status.sandbox.ended) == (
        "asleep",
        "failed",
        None,
    )


@pytest.mark.parametrize("ended", ["asleep", "failed", None])
async def test_a_computer_without_a_sandbox_has_no_ending(supported_platform, ended) -> None:
    supported_platform("Groundly has no sandbox here")
    sandbox = _FakeWorker(worker_state=WorkerState("stopped", None, "SIGKILL", ended))
    handler = _status(_FakeWorker(), _FakeJobs(), _FakeMemory(), sandbox=sandbox)

    status = await handler.handle(GetStatus())

    assert status.sandbox.ended is None


async def test_three_silent_services_are_asked_together(supported_platform) -> None:
    class _Silent(_FakeWorker):
        async def health(self) -> WorkerHealth | None:
            await asyncio.Event().wait()
            return None

    def silent() -> _Silent:
        return _Silent(worker_state=WorkerState("running", 222, None))

    handler = _status(silent(), _FakeJobs(), _FakeMemory(), silent(), silent())

    status = await asyncio.wait_for(handler.handle(GetStatus()), timeout=1.5)

    assert [s.state for s in (status.rag, status.bridge, status.sandbox)] == ["not_answering"] * 3
