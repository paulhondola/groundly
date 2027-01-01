"""Tests for Core's on-demand worker Supervisor against stub_service.py."""

import asyncio
import gc
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import psutil
import pytest
from groundly_contracts.rag import WorkerHealth
from groundly_server.infra import supervisor as supervisor_mod
from groundly_server.infra.rag import RAG_PROTOCOL
from groundly_server.infra.supervisor import Supervisor
from groundly_server.infra.workers import (
    RagCrashed,
    RagStartFailed,
    RagUnavailable,
    WorkerBusy,
)
from groundly_server.modules.system import WorkerState

STUB_PATH = Path(__file__).with_name("stub_service.py")


class FakeHandle:
    def __init__(self, delay: float, callback: Callable[[], None]) -> None:
        self.delay = delay
        self.callback = callback
        self.is_cancelled = False

    def cancel(self) -> None:
        self.is_cancelled = True

    def cancelled(self) -> bool:
        return self.is_cancelled


class FakeTimer:
    def __init__(self) -> None:
        self.handles: list[FakeHandle] = []

    def call_later(self, delay: float, callback: Callable[[], None]) -> FakeHandle:
        handle = FakeHandle(delay, callback)
        self.handles.append(handle)
        return handle

    @property
    def delays(self) -> list[float]:
        return [h.delay for h in self.handles]

    @property
    def active(self) -> list[FakeHandle]:
        return [h for h in self.handles if not h.is_cancelled]

    def fire_last(self) -> None:
        self.active[-1].callback()


def pid_of(sup: Supervisor) -> int | None:
    return sup.state.pid


@pytest.fixture
async def make(tmp_path: Path):
    created: list[Supervisor] = []

    def _make(**kw: object) -> Supervisor:
        defaults: dict[str, object] = {
            "protocol": RAG_PROTOCOL,
            "argv": [sys.executable, str(STUB_PATH)],
            "env": {},
            "log_path": tmp_path / "rag.log",
        }
        defaults.update(kw)
        sup = Supervisor(**defaults)  # type: ignore[arg-type]
        created.append(sup)
        return sup

    yield _make
    for sup in created:
        await sup.shutdown()


async def test_concurrent_first_uses_start_one_process(make):
    sup = make()
    assert sup.state == WorkerState("stopped", None, None)

    async def pid() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    pids = await asyncio.gather(*(pid() for _ in range(5)))
    assert len(set(pids)) == 1
    assert sup.state == WorkerState("running", pids[0], None)


async def test_a_failed_start_gives_every_waiter_the_cause_and_the_next_use_tries_again(
    make, monkeypatch, tmp_path
):
    monkeypatch.setenv("STUB_FAIL", "1")
    sup = make()

    async def call() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    results = await asyncio.gather(*(call() for _ in range(3)), return_exceptions=True)
    assert len(results) == 3
    for err in results:
        assert isinstance(err, RagStartFailed)
        assert "exit code 3" in str(err)
        assert str(tmp_path / "rag.log") in str(err)
    assert sup.state == WorkerState("stopped", None, "exit code 3", "failed")
    started_lines = [
        line for line in (tmp_path / "rag.log").read_text().splitlines() if "stub started" in line
    ]
    assert len(started_lines) == 1

    monkeypatch.delenv("STUB_FAIL")
    pid = await call()
    assert isinstance(pid, int)
    assert sup.state == WorkerState("running", pid, None)


async def test_a_timed_out_start_cleans_up_the_child_and_tells_every_waiter(make, tmp_path):
    sup = make(env={"STUB_START_DELAY": "10"}, start_timeout=0.5)

    async def call() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    t1 = asyncio.create_task(call())
    while sup.state.pid is None and not t1.done():
        await asyncio.sleep(0.01)
    assert not t1.done()
    child_pid = sup.state.pid
    assert child_pid is not None
    t2 = asyncio.create_task(call())

    results = await asyncio.gather(t1, t2, return_exceptions=True)
    for err in results:
        assert isinstance(err, RagStartFailed)
        assert str(tmp_path / "rag.log") in str(err)
    assert (sup.state.state, sup.state.ended) == ("stopped", "failed")
    assert not psutil.pid_exists(child_pid)


async def test_a_caller_that_gives_up_does_not_cancel_the_start(make):
    timer = FakeTimer()
    sup = make(env={"STUB_START_DELAY": "0.2"}, call_later=timer.call_later)

    async def call() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    first = asyncio.create_task(call())
    second = asyncio.create_task(call())
    while sup.state.state != "starting":
        await asyncio.sleep(0.01)

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first

    pid = await second
    assert sup.state == WorkerState("running", pid, None)
    assert timer.delays == [900]

    # When every waiter cancels mid-start, the idle timer still arms once start finishes.
    timer2 = FakeTimer()
    sup2 = make(env={"STUB_START_DELAY": "0.15"}, call_later=timer2.call_later)

    async def solo_call() -> None:
        async with sup2.use("a search"):
            pass

    solo = asyncio.create_task(solo_call())
    while sup2.state.state != "starting":
        await asyncio.sleep(0.01)
    solo.cancel()
    with pytest.raises(asyncio.CancelledError):
        await solo
    while sup2.state.state != "running":
        await asyncio.sleep(0.01)
    assert timer2.delays == [900]


async def test_a_crash_fails_the_call_by_name_and_the_next_use_starts_again(make):
    sup = make()

    with pytest.raises(RagCrashed, match="exit code 7"):
        async with sup.use("a search") as client:
            await client.get("/die")

    assert sup.state == WorkerState("stopped", None, "exit code 7", "failed")

    async with sup.use("a search") as client:
        pid2 = (await client.get("/pid")).json()

    async def kill_soon(target_pid: int) -> None:
        await asyncio.sleep(0.05)
        os.kill(target_pid, signal.SIGKILL)

    with pytest.raises(RagCrashed, match="SIGKILL"):
        async with sup.use("a search") as client:
            killer = asyncio.create_task(kill_soon(pid2))
            try:
                await client.get("/sleep", params={"s": "10"})
            finally:
                await killer

    assert sup.state == WorkerState("stopped", None, "SIGKILL", "failed")

    async with sup.use("a search") as client:
        pid3 = (await client.get("/pid")).json()
    assert pid3 != pid2


async def test_a_worker_that_only_drops_a_connection_is_not_called_a_crash(make):
    sup = make()

    with pytest.raises(RagUnavailable) as info:
        async with sup.use("a search") as client:
            pid = (await client.get("/pid")).json()
            raise httpx.ReadError("connection reset")

    assert type(info.value) is RagUnavailable
    assert sup.state == WorkerState("running", pid, None)

    with pytest.raises(httpx.ReadTimeout):
        async with sup.use("a search") as client:
            raise httpx.ReadTimeout("slow")

    async with sup.use("a search") as client:
        assert (await client.get("/pid")).json() == pid


async def test_a_timed_out_call_still_running_in_worker_keeps_it_busy_and_alive(make):
    sup = make(idle_seconds=90)

    async with sup.use("a search") as client:
        await client.get("/work", params={"label": "a search"})

    with pytest.raises(httpx.ReadTimeout):
        async with sup.use("a search") as client:
            await client.get("/sleep", params={"s": "5"}, timeout=0.05)

    assert sup.state.state == "running"
    assert await sup.stop_if_idle() is False
    with pytest.raises(WorkerBusy, match="a search"):
        await sup.unload()

    async with sup.use("clear") as client:
        await client.get("/work", params={"label": ""})
    assert await sup.unload() is True


async def test_idle_stops_only_after_the_last_use_and_names_the_time(make):
    timer = FakeTimer()
    sup = make(call_later=timer.call_later)
    idle_calls: list[bool] = []
    idle_done = asyncio.Event()

    async def on_idle() -> None:
        idle_calls.append(await sup.stop_if_idle())
        idle_done.set()

    sup.on_idle = on_idle

    entered = asyncio.Event()
    release = asyncio.Event()

    async def first_use() -> None:
        async with sup.use("indexing os"):
            entered.set()
            await release.wait()

    t1 = asyncio.create_task(first_use())
    await entered.wait()
    async with sup.use("a search"):
        pass

    assert timer.active == []
    assert timer.delays == []

    release.set()
    await t1
    assert timer.delays == [900]
    assert len(timer.active) == 1
    first_handle = timer.active[0]

    # A new use cancels the armed idle timer, and a fresh timer is armed when it ends.
    async with sup.use("a search"):
        assert first_handle.cancelled()
        assert timer.active == []
        assert await sup.stop_if_idle() is False
    assert len(timer.active) == 1
    assert timer.active[0] is not first_handle

    timer.fire_last()
    await asyncio.wait_for(idle_done.wait(), 5)
    assert idle_calls == [True]
    assert sup.state == WorkerState("stopped", None, "idle for 15 minutes", "asleep")

    timer_short = FakeTimer()
    sup_short = make(idle_seconds=90, call_later=timer_short.call_later)
    async with sup_short.use("a search"):
        pass
    assert timer_short.delays == [90]
    assert await sup_short.stop_if_idle() is True
    assert sup_short.state == WorkerState("stopped", None, "idle for 90 seconds", "asleep")


async def test_idle_leaves_a_worker_that_says_it_is_busy_or_says_nothing(make):
    timer = FakeTimer()
    sup = make(idle_seconds=90, call_later=timer.call_later)

    async with sup.use("a search") as client:
        await client.get("/work", params={"label": "a search"})

    pid = pid_of(sup)
    assert pid is not None
    assert len(timer.active) == 1

    assert await sup.stop_if_idle() is False
    assert pid_of(sup) == pid
    assert sup.state == WorkerState("running", pid, None)
    assert len(timer.active) == 1
    assert len(timer.handles) == 2

    async with sup.use("clear") as client:
        await client.get("/work", params={"label": ""})
        await client.get("/mute")

    assert await sup.stop_if_idle() is False
    assert pid_of(sup) == pid
    assert sup.state == WorkerState("running", pid, None)
    assert len(timer.active) == 1
    assert len(timer.handles) == 4


async def test_unload_is_refused_by_name_and_is_a_success_when_stopped(make):
    sup = make()
    assert await sup.unload() is False

    async with sup.use("indexing os") as client:
        with pytest.raises(WorkerBusy, match="indexing os"):
            await sup.unload()
        await client.get("/work", params={"label": "a search"})

    with pytest.raises(WorkerBusy, match="a search"):
        await sup.unload()

    async with sup.use("clear") as client:
        await client.get("/work", params={"label": ""})
        await client.get("/mute")

    with pytest.raises(RagUnavailable, match="groundly stop") as info:
        await sup.unload()
    assert type(info.value) is RagUnavailable

    sup2 = make()
    async with sup2.use("a search"):
        pass
    old_pid = pid_of(sup2)
    assert old_pid is not None
    assert await sup2.unload() is True
    assert sup2.state == WorkerState("stopped", None, "unloaded", "asleep")
    assert not psutil.pid_exists(old_pid)
    assert await sup2.unload() is False


async def test_a_use_that_arrives_during_a_stop_gets_a_new_process(monkeypatch, make):
    monkeypatch.setattr(supervisor_mod, "_STOP_TIMEOUT", 0.25)
    sup = make(env={"STUB_IGNORE_TERM": "1", "STUB_SPAWN_CHILD": "1"})

    async with sup.use("a search") as client:
        pid1 = (await client.get("/pid")).json()

    descendants = psutil.Process(pid1).children(recursive=True)
    assert len(descendants) >= 1
    child_pid = descendants[0].pid

    unload_task = asyncio.create_task(sup.unload())
    while sup.state.state != "stopped":
        await asyncio.sleep(0.01)

    assert not unload_task.done()
    assert psutil.pid_exists(pid1)

    async def next_pid() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    use_task = asyncio.create_task(next_pid())
    await asyncio.sleep(0.02)
    assert not use_task.done()

    assert await unload_task is True
    assert not psutil.pid_exists(pid1)
    assert not psutil.pid_exists(child_pid)

    pid2 = await use_task
    assert pid2 != pid1
    assert sup.state == WorkerState("running", pid2, None)


async def test_a_cancelled_start_keeps_how_the_worker_ended_before(make):
    sup = make(env={"STUB_START_DELAY": "0.2"})
    async with sup.use("a search"):
        pass
    await sup.unload()

    async def call() -> None:
        async with sup.use("a search"):
            pass

    task = asyncio.create_task(call())
    while sup.state.pid is None:
        await asyncio.sleep(0.01)
    assert sup._start_task is not None
    sup._start_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert sup.state == WorkerState("stopped", None, "unloaded", "asleep")


async def test_cores_shutdown_puts_a_running_worker_to_sleep(make):
    sup = make()
    async with sup.use("a search"):
        pass

    await sup.shutdown()

    assert sup.state == WorkerState("stopped", None, "stopped", "asleep")


async def test_health_and_state_never_start_the_worker(make):
    sup = make()
    assert sup.state == WorkerState("stopped", None, None)
    assert await sup.health() is None
    assert sup.state == WorkerState("stopped", None, None)

    async with sup.use("a search"):
        health = await sup.health()
        assert health == WorkerHealth(working=[], loaded=[])

    assert await sup.unload() is True
    assert await sup.health() is None
    assert sup.state == WorkerState("stopped", None, "unloaded", "asleep")


async def test_shutdown_during_a_start_leaves_no_process(make):
    sup = make(env={"STUB_START_DELAY": "10"})

    async def start_use() -> None:
        async with sup.use("a search"):
            pass

    use_task = asyncio.create_task(start_use())
    while sup.state.pid is None:
        await asyncio.sleep(0.01)

    assert sup.state.state == "starting"
    child_pid = sup.state.pid
    assert psutil.pid_exists(child_pid)

    await sup.shutdown()
    assert not psutil.pid_exists(child_pid)
    assert sup.state.state == "stopped"
    assert sup.state.pid is None

    with pytest.raises((asyncio.CancelledError, RagUnavailable)):
        await use_task


async def test_zero_turns_the_idle_timer_off(make):
    timer = FakeTimer()
    sup = make(idle_seconds=0, call_later=timer.call_later)

    async with sup.use("a search") as client:
        await client.get("/work", params={"label": "busy"})

    assert timer.handles == []
    assert await sup.stop_if_idle() is False
    assert timer.handles == []


async def test_each_start_has_its_own_token_and_neither_token_nor_port_is_in_argv(make):
    sup = make()

    async with sup.use("a search") as client1:
        pid1 = (await client1.get("/pid")).json()
        auth1 = client1.headers["authorization"]
        token1 = auth1.removeprefix("Bearer ")
        port1 = client1.base_url.port
        cmdline1 = psutil.Process(pid1).cmdline()

    assert all(token1 not in arg for arg in cmdline1)
    assert all(str(port1) not in arg for arg in cmdline1)

    assert await sup.unload() is True

    async with sup.use("a search") as client2:
        pid2 = (await client2.get("/pid")).json()
        auth2 = client2.headers["authorization"]
        token2 = auth2.removeprefix("Bearer ")
        port2 = client2.base_url.port
        cmdline2 = psutil.Process(pid2).cmdline()
        async with httpx.AsyncClient(
            base_url=client2.base_url,
            headers={"Authorization": auth1},
            trust_env=False,
        ) as stale_client:
            assert (await stale_client.get("/pid")).status_code == 401

    assert token2 != token1
    assert all(token2 not in arg for arg in cmdline2)
    assert all(str(port2) not in arg for arg in cmdline2)


async def test_mid_probe_exit_in_stop_if_idle_and_unload_retires_client(make, monkeypatch):
    timer = FakeTimer()
    sup = make(idle_seconds=90, call_later=timer.call_later)
    async with sup.use("a search"):
        pass
    client1 = sup._client
    proc1 = sup._proc
    assert client1 is not None and proc1 is not None

    async def kill_and_read_state(_client: httpx.AsyncClient) -> WorkerHealth | None:
        os.kill(proc1.pid, signal.SIGKILL)
        await asyncio.to_thread(proc1.wait, 2)
        assert sup.state == WorkerState("stopped", None, "SIGKILL", "failed")
        assert sup._proc is None
        return None

    monkeypatch.setattr(sup, "_probe_health", kill_and_read_state)
    assert await sup.stop_if_idle() is False
    assert sup._client is None
    assert client1.is_closed
    assert timer.active == []

    sup2 = make()
    async with sup2.use("a search"):
        pass
    client2 = sup2._client
    proc2 = sup2._proc
    assert client2 is not None and proc2 is not None

    async def kill_and_read_state_2(_client: httpx.AsyncClient) -> WorkerHealth | None:
        os.kill(proc2.pid, signal.SIGKILL)
        await asyncio.to_thread(proc2.wait, 2)
        assert sup2.state == WorkerState("stopped", None, "SIGKILL", "failed")
        assert sup2._proc is None
        return None

    monkeypatch.setattr(sup2, "_probe_health", kill_and_read_state_2)
    assert await sup2.unload() is False
    assert sup2._client is None
    assert client2.is_closed


async def test_unwritable_log_dir_raises_rag_start_failed_and_sets_cause(make, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    sup = make(log_path=blocker / "rag.log")

    with pytest.raises(RagStartFailed) as exc_info:
        async with sup.use("a search"):
            pass

    assert sup.state.state == "stopped"
    assert sup.state.cause is not None
    assert exc_info.value.cause == sup.state.cause
    assert sup.state.ended == "failed"


async def test_transport_error_retires_client_even_when_state_already_reaped_proc(make):
    sup = make()
    with pytest.raises(RagCrashed, match="SIGKILL"):
        async with sup.use("a search") as client:
            pid = (await client.get("/pid")).json()
            proc = sup._proc
            assert proc is not None
            os.kill(pid, signal.SIGKILL)
            await asyncio.to_thread(proc.wait, 2)
            assert sup.state == WorkerState("stopped", None, "SIGKILL", "failed")
            assert sup._proc is None
            raise httpx.ReadError("connection reset")

    assert sup._client is None
    assert client.is_closed


async def test_waiterless_failed_start_retrieves_exception(make):
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, object]] = []
    prev_handler = loop.get_exception_handler()

    def _capture(cur_loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        unhandled.append(context)
        if prev_handler is not None:
            prev_handler(cur_loop, context)

    loop.set_exception_handler(_capture)
    try:
        sup = make(env={"STUB_START_DELAY": "10"}, start_timeout=0.15)

        async def solo() -> None:
            async with sup.use("a search"):
                pass

        task = asyncio.create_task(solo())
        while sup.state.state != "starting":
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        while sup.state.state != "stopped":
            await asyncio.sleep(0.01)
        sup._start_task = None
        gc.collect()
        await asyncio.sleep(0)
        assert unhandled == []
        assert sup.state.cause is not None and "timed out" in sup.state.cause
        assert sup.state.ended == "failed"
    finally:
        loop.set_exception_handler(prev_handler)


async def test_concurrent_use_reports_crash_cause_when_client_retired_during_startup(
    make, monkeypatch
):
    sup = make(env={"STUB_START_DELAY": "0.1"})
    orig_await_start = supervisor_mod._await_start
    second_started = asyncio.Event()
    crashed = asyncio.Event()
    waits = 0

    async def delayed_second_wait(start_task):
        nonlocal waits
        waits += 1
        my_call = waits
        res = await orig_await_start(start_task)
        if my_call == 2:
            second_started.set()
            await crashed.wait()
        return res

    monkeypatch.setattr(supervisor_mod, "_await_start", delayed_second_wait)

    async def crasher() -> None:
        async with sup.use("crasher") as client:
            await second_started.wait()
            await client.get("/die")

    async def waiter() -> None:
        async with sup.use("waiter"):
            pass

    t1 = asyncio.create_task(crasher())
    t2 = asyncio.create_task(waiter())
    with pytest.raises(RagCrashed, match="exit code 7"):
        await t1
    crashed.set()
    with pytest.raises(RagCrashed, match="exit code 7"):
        await t2


async def test_service_supplies_start_and_runtime_health_and_failures(make):
    from dataclasses import replace

    probes = []

    def parse(data: bytes) -> WorkerHealth:
        probes.append(data)
        return WorkerHealth(working=["custom work"], loaded=[])

    protocol = replace(RAG_PROTOCOL, parse_health=parse, busy=lambda work: RuntimeError(work[0]))
    sup = make(protocol=protocol)
    async with sup.use("work"):
        assert len(probes) == 1
    assert (await sup.health()).working == ["custom work"]
    with pytest.raises(RuntimeError, match="^custom work$"):
        await sup.unload()
    assert len(probes) == 3


needs_sigstop = pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="needs SIGSTOP")
# Frozen workers also ignore SIGTERM: macOS ends a suspended process on it, Linux holds it back.


async def _use_in_flight(sup: Supervisor) -> tuple[asyncio.Task[None], int]:
    """A use waiting on a long request, and the PID of the worker that answers it."""
    pids: list[int] = []

    async def use() -> None:
        async with sup.use("a search") as client:
            pids.append((await client.get("/pid")).json())
            await client.get("/sleep", params={"s": "30"}, timeout=None)

    task = asyncio.create_task(use())
    while not pids:
        assert not task.done()
        await asyncio.sleep(0.01)
    return task, pids[0]


@needs_sigstop
async def test_stop_now_ends_a_working_worker_and_says_so(monkeypatch, make):
    monkeypatch.setattr(supervisor_mod, "_STOP_TIMEOUT", 0.25)
    sup = make(env={"STUB_IGNORE_TERM": "1", "STUB_SPAWN_CHILD": "1"})
    use, pid = await _use_in_flight(sup)
    child_pid = psutil.Process(pid).children(recursive=True)[0].pid
    os.kill(pid, signal.SIGSTOP)

    assert await sup.stop_now() is True
    assert not psutil.pid_exists(pid)
    assert not psutil.pid_exists(child_pid)
    with pytest.raises(RagCrashed, match="SIGKILL"):
        await use
    assert sup.state == WorkerState("stopped", None, "did not stop in time", "failed")

    async with sup.use("a search") as client:
        assert (await client.get("/pid")).json() != pid
    assert sup.state.cause is None


@needs_sigstop
async def test_a_use_during_stop_now_waits_for_a_new_process(monkeypatch, make):
    monkeypatch.setattr(supervisor_mod, "_STOP_TIMEOUT", 0.25)
    sup = make(env={"STUB_IGNORE_TERM": "1"})
    async with sup.use("a search") as client:
        pid1 = (await client.get("/pid")).json()
    os.kill(pid1, signal.SIGSTOP)

    stop = asyncio.create_task(sup.stop_now())
    while sup.state.state != "stopped":
        await asyncio.sleep(0.01)
    assert not stop.done()
    assert psutil.pid_exists(pid1)

    async def next_pid() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    use = asyncio.create_task(next_pid())
    await asyncio.sleep(0.02)
    assert not use.done()

    assert await stop is True
    assert not psutil.pid_exists(pid1)
    pid2 = await use
    assert pid2 != pid1
    assert sup.state == WorkerState("running", pid2, None)


@needs_sigstop
async def test_a_stop_goes_on_when_its_caller_is_cancelled(monkeypatch, make):
    monkeypatch.setattr(supervisor_mod, "_STOP_TIMEOUT", 0.25)
    sup = make(env={"STUB_IGNORE_TERM": "1"})
    async with sup.use("a search") as client:
        pid = (await client.get("/pid")).json()
    os.kill(pid, signal.SIGSTOP)

    stop = asyncio.create_task(sup.stop_now())
    while sup.state.state != "stopped":
        await asyncio.sleep(0.01)
    assert psutil.pid_exists(pid)

    stop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stop
    await sup.shutdown()
    assert not psutil.pid_exists(pid)


async def test_stop_now_leaves_a_starting_worker_alone(make):
    sup = make(env={"STUB_START_DELAY": "0.3"})

    async def call() -> int:
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    use = asyncio.create_task(call())
    while sup.state.pid is None:
        await asyncio.sleep(0.01)
    assert sup.state.state == "starting"
    pid = sup.state.pid

    assert await sup.stop_now() is False
    assert await use == pid


async def test_stop_now_without_a_process_does_nothing(make):
    sup = make()
    assert await sup.stop_now() is True
    assert sup.state == WorkerState("stopped", None, None)


async def test_stop_now_spares_a_process_that_took_its_place(make, monkeypatch):
    sup = make()
    async with sup.use("a search"):
        pass
    real = sup._proc
    stopped: list[object] = []

    async def record(proc: object, timeout: float) -> None:
        stopped.append(proc)

    with monkeypatch.context() as patch:
        patch.setattr(supervisor_mod, "_terminate_tree", record)
        try:
            async with sup._lock:
                stop = asyncio.create_task(sup.stop_now())
                await asyncio.sleep(0)  # the call has seen the process
                sup._proc = object()  # type: ignore[assignment]
            assert await stop is True
        finally:
            sup._proc = real
    assert stopped == []


async def test_idle_and_unload_still_refuse_a_working_worker(make):
    sup = make()
    use, pid = await _use_in_flight(sup)
    assert await sup.stop_if_idle() is False
    with pytest.raises(WorkerBusy, match="a search"):
        await sup.unload()
    assert pid_of(sup) == pid
    use.cancel()
    await asyncio.gather(use, return_exceptions=True)

    async with sup.use("a search") as client:
        await client.get("/work", params={"label": "indexing os"})
    assert await sup.stop_if_idle() is False
    with pytest.raises(WorkerBusy, match="indexing os"):
        await sup.unload()
    assert pid_of(sup) == pid


async def test_a_crash_before_stop_now_keeps_its_cause(make):
    sup = make()
    async with sup.use("a search"):
        pass
    proc = sup._proc
    assert proc is not None

    async with sup._lock:
        stop = asyncio.create_task(sup.stop_now())
        await asyncio.sleep(0)  # the call has seen the process
        proc.kill()
        await asyncio.to_thread(proc.wait, 2)
    assert await stop is True
    assert sup.state == WorkerState("stopped", None, "SIGKILL", "failed")
