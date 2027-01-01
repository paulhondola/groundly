"""On-demand lifecycle supervisor for a private loopback worker process."""

import asyncio
import logging
import os
import secrets
import signal
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Protocol, TypeVar

import httpx
import psutil
from groundly_contracts.api import Ended
from groundly_telemetry import inject_headers, traced

from groundly_server.modules.system import WorkerState

log = logging.getLogger(__name__)

# Graceful wait after SIGTERM before force-killing the process tree.
_STOP_TIMEOUT = 5.0
# Wait after a transport error or premature stdout EOF to observe an exit code.
_CRASH_WAIT = 1.0
# Health probe deadline, kept tight so status and idle checks stay responsive.
_HEALTH_TIMEOUT = 0.5

_StartResult = tuple[subprocess.Popen[bytes], httpx.AsyncClient]
_StartTask = asyncio.Task[_StartResult]


def worker_client(port: int, token: str) -> httpx.AsyncClient:
    """trust_env=False: a proxy from the environment must never see the token, the paths or
    the queries."""
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
    )


class Health(Protocol):
    working: list[str]


class ManagedService(Protocol):
    """A private service as Core's composition root wires it: a `Supervisor`, or a test's
    double."""

    on_idle: Callable[[], Awaitable[None]] | None

    @property
    def state(self) -> WorkerState: ...

    def use(self, work: str) -> AbstractAsyncContextManager[httpx.AsyncClient]: ...

    async def health(self) -> object | None: ...

    async def stop_if_idle(self) -> bool: ...


_Health = TypeVar("_Health", bound=Health)


@dataclass(frozen=True)
class WorkerProtocol(Generic[_Health]):
    """The service supplies its health decoder, token key and public failure vocabulary."""

    name: str
    token_env: str
    parse_health: Callable[[bytes], _Health]
    unavailable: type[RuntimeError]
    crashed: Callable[[str], RuntimeError]
    start_failed: Callable[[str, Path], RuntimeError]
    busy: Callable[[list[str]], RuntimeError]


def _exit_cause(returncode: int) -> str:
    if returncode < 0:
        try:
            return signal.Signals(-returncode).name
        except ValueError:
            return f"signal {-returncode}"
    return f"exit code {returncode}"


def _idle_cause(seconds: int) -> str:
    if seconds > 0 and seconds % 60 == 0:
        minutes = seconds // 60
        unit = "minute" if minutes == 1 else "minutes"
        return f"idle for {minutes} {unit}"
    unit = "second" if seconds == 1 else "seconds"
    return f"idle for {seconds} {unit}"


def _close_stdin(proc: subprocess.Popen[bytes]) -> None:
    if proc.stdin is not None and not proc.stdin.closed:
        try:
            proc.stdin.close()
        except OSError:
            pass


def _close_pipes(proc: subprocess.Popen[bytes]) -> None:
    for stream in (proc.stdin, proc.stdout):
        if stream is not None and not stream.closed:
            try:
                stream.close()
            except OSError:
                pass


async def _terminate_tree(proc: subprocess.Popen[bytes], timeout: float) -> None:
    """List descendants first so reparented children are still killed if SIGTERM fails."""
    descendants: list[psutil.Process] = []
    try:
        descendants = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        descendants = []

    if proc.poll() is None:
        try:
            proc.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.to_thread(proc.wait, timeout)
        except subprocess.TimeoutExpired:
            pass

    survivors: list[psutil.Process] = []
    for child in descendants:
        try:
            if child.is_running():
                child.kill()
                survivors.append(child)
        except psutil.Error:
            pass

    if proc.poll() is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await asyncio.to_thread(proc.wait)

    if survivors:
        await asyncio.to_thread(psutil.wait_procs, survivors, 1.0)


async def _cleanup_failed_start(
    proc: subprocess.Popen[bytes],
    client: httpx.AsyncClient | None,
    read_task: asyncio.Task[bytes] | None,
    *,
    terminate: bool,
) -> None:
    if client is not None:
        await client.aclose()
    if terminate:
        await _terminate_tree(proc, _STOP_TIMEOUT)
    if read_task is not None:
        await asyncio.wait([read_task], timeout=1.0)
        if read_task.done() and not read_task.cancelled():
            read_task.exception()
    _close_pipes(proc)


def _consume_task_exception(task: asyncio.Task[object]) -> None:
    if not task.cancelled():
        task.exception()


async def _await_start(start_task: _StartTask) -> _StartResult:
    """Wait for a shared start task without cancelling it if this caller cancels."""
    if start_task.done():
        return start_task.result()

    waiter: asyncio.Future[_StartResult] = asyncio.get_running_loop().create_future()

    def _on_done(task: _StartTask) -> None:
        if waiter.done():
            return
        if task.cancelled():
            waiter.cancel()
        elif (exc := task.exception()) is not None:
            waiter.set_exception(exc)
        else:
            waiter.set_result(task.result())

    start_task.add_done_callback(_on_done)
    try:
        return await waiter
    finally:
        start_task.remove_done_callback(_on_done)


class _StartFailure(Exception):
    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


class Supervisor(Generic[_Health]):
    """Manages one private worker child process: lazy shared start, idle stop, unload, and
    crash translation."""

    def __init__(
        self,
        *,
        protocol: WorkerProtocol[_Health],
        argv: list[str],
        env: dict[str, str],
        log_path: Path,
        idle_seconds: int = 900,
        start_timeout: float = 60,
        call_later: Callable[[float, Callable[[], None]], asyncio.TimerHandle] | None = None,
    ) -> None:
        self._protocol = protocol
        self._argv = list(argv)
        self._env = dict(env)
        self._log_path = log_path
        self._idle_seconds = idle_seconds
        self._start_timeout = start_timeout
        self._call_later = call_later
        self.on_idle: Callable[[], Awaitable[None]] | None = None

        self._lock = asyncio.Lock()
        self._uses: dict[int, str] = {}
        self._next_use_id = 1
        self._use_seq = 0
        self._proc: subprocess.Popen[bytes] | None = None
        self._client: httpx.AsyncClient | None = None
        self._client_users: dict[httpx.AsyncClient, int] = {}
        self._start_task: _StartTask | None = None
        self._cause: str | None = None
        self._ended: Ended | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._timer_token: object | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._stop_task: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def state(self) -> WorkerState:
        """Current worker state without locking; notices an unexpected exit."""
        start_task = self._start_task
        proc = self._proc
        if start_task is not None and not start_task.done():
            pid = proc.pid if proc is not None else None
            return WorkerState("starting", pid, self._cause, self._ended)
        if proc is None:
            return WorkerState("stopped", None, self._cause, self._ended)
        rc = proc.poll()
        if rc is None:
            return WorkerState("running", proc.pid, None)
        cause = _exit_cause(rc)
        # Check identity before mutating so an intentional stop is never overwritten.
        if self._proc is proc:
            self._proc = None
            self._record(cause, "failed")
            _close_stdin(proc)
        return WorkerState("stopped", None, cause, "failed")

    @asynccontextmanager
    async def use(self, work: str) -> AsyncIterator[httpx.AsyncClient]:
        """Yield a client for the worker, starting it on demand and translating transport
        failures against the process this call used."""
        async with self._lock:
            if self._closed:
                raise self._protocol.unavailable("Groundly is stopping")
            await self._reap_dead_locked()
            use_id = self._next_use_id
            self._next_use_id += 1
            self._use_seq += 1
            self._uses[use_id] = work
            self._cancel_timer()

            proc: subprocess.Popen[bytes] | None = None
            client: httpx.AsyncClient | None = None
            start_task: _StartTask | None = None

            if self._start_task is not None and not self._start_task.done():
                start_task = self._start_task
            elif self._proc is not None and self._client is not None:
                proc = self._proc
                client = self._client
            else:
                self._start_task = asyncio.create_task(self._start_process())
                self._start_task.add_done_callback(_consume_task_exception)
                start_task = self._start_task

        tracked_client: httpx.AsyncClient | None = None
        try:
            if start_task is not None:
                proc, client = await _await_start(start_task)
            assert proc is not None and client is not None
            if self._closed:
                raise self._protocol.unavailable("Groundly is stopping")
            if client is not self._client:
                if self._cause is not None:
                    raise self._protocol.crashed(self._cause)
                raise self._protocol.unavailable()
            tracked_client = client
            self._client_users[tracked_client] = self._client_users.get(tracked_client, 0) + 1
            try:
                yield client
            except httpx.TimeoutException:
                raise
            except httpx.TransportError as exc:
                raise await self._translate_transport_error(proc) from exc
        finally:
            self._uses.pop(use_id, None)
            if (
                not self._uses
                and self._proc is not None
                and self._start_task is None
                and not self._closed
                and self._proc.poll() is None
            ):
                self._arm_timer_locked()
            if tracked_client is not None:
                remaining = self._client_users.get(tracked_client, 0) - 1
                if remaining <= 0:
                    self._client_users.pop(tracked_client, None)
                    if tracked_client is not self._client:
                        await tracked_client.aclose()
                else:
                    self._client_users[tracked_client] = remaining

    async def health(self) -> _Health | None:
        """Probe /health with a 0.5 s limit without starting the worker or counting as a use."""
        if self._start_task is not None and not self._start_task.done():
            return None
        proc = self._proc
        client = self._client
        if proc is None or client is None or proc.poll() is not None:
            return None
        return await self._probe_health(client)

    async def stop_if_idle(self) -> bool:
        """Stop the worker when idle and no work is reported; re-arm if busy or silent."""
        async with self._lock:
            self._cancel_timer()
            if self._closed or self._uses:
                return False
            if self._start_task is not None and not self._start_task.done():
                return False
            await self._reap_dead_locked()
            if self._proc is None or self._client is None:
                return False

            proc = self._proc
            health = await self._probe_health(self._client)
            if self._proc is None or proc.poll() is not None:
                await self._reap_dead_locked()
                return False
            if health is None or health.working:
                self._arm_timer_locked()
                return False

            await self._stop_locked(_idle_cause(self._idle_seconds))
            return True

    async def unload(self) -> bool:
        """Stop immediately if idle, refusing a busy or unresponsive worker."""
        while True:
            start_task: _StartTask | None = None
            async with self._lock:
                if self._closed:
                    return False
                if self._uses:
                    raise self._protocol.busy(list(dict.fromkeys(self._uses.values())))
                if self._start_task is not None and not self._start_task.done():
                    start_task = self._start_task
                else:
                    await self._reap_dead_locked()
                    if self._proc is None or self._client is None:
                        return False
                    proc = self._proc
                    health = await self._probe_health(self._client)
                    if self._proc is None or proc.poll() is not None:
                        await self._reap_dead_locked()
                        return False
                    if health is None:
                        raise self._protocol.unavailable()
                    if health.working:
                        raise self._protocol.busy(health.working)
                    self._cancel_timer()
                    await self._stop_locked("unloaded")
                    return True
            await asyncio.wait([start_task])
            if not start_task.cancelled():
                start_task.exception()

    async def stop_now(self) -> bool:
        """Stop the worker although it is working. False when it is still starting, which is left
        alone; that is decided before anything is awaited. The stop runs to its end even when the
        caller is cancelled."""
        if self._start_task is not None and not self._start_task.done():
            return False
        task = self._stop_task = asyncio.create_task(self._stop_seen(self._proc))
        task.add_done_callback(_consume_task_exception)
        await asyncio.shield(task)
        return True

    async def _stop_seen(self, seen: subprocess.Popen[bytes] | None) -> None:
        async with self._lock:
            if seen is None or self._proc is not seen or seen.poll() is not None:
                return  # it ended by itself, which keeps its own cause
            self._cancel_timer()
            await self._stop_locked("did not stop in time", ended="failed")

    async def shutdown(self) -> None:
        """Cancel any start in progress and terminate the worker process tree."""
        start_task: _StartTask | None = None
        idle_task: asyncio.Task[None] | None = None
        proc: subprocess.Popen[bytes] | None = None
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cancel_timer()
            if self._idle_task is not None and not self._idle_task.done():
                idle_task = self._idle_task
            if self._start_task is not None and not self._start_task.done():
                start_task = self._start_task
                self._start_task = None
                start_task.cancel()
            await self._reap_dead_locked()
            proc = self._proc
            if proc is not None or self._client is not None:
                await self._stop_locked("stopped", close_stdout=start_task is None)
        if start_task is not None:
            await asyncio.gather(start_task, return_exceptions=True)
            if proc is not None:
                _close_pipes(proc)
        if idle_task is not None:
            idle_task.cancel()
            await asyncio.gather(idle_task, return_exceptions=True)

    def _record(self, cause: str | None, ended: Ended | None) -> None:
        self._cause = cause
        self._ended = ended

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._timer_token = None

    def _arm_timer_locked(self) -> None:
        if self._idle_seconds <= 0 or self._closed or self._timer is not None:
            return
        token = object()
        seq = self._use_seq
        self._timer_token = token

        def _fire() -> None:
            if self._timer_token is not token or self._closed or self._use_seq != seq:
                return
            self._timer = None
            self._timer_token = None
            task = asyncio.create_task(self._run_idle(seq))
            self._idle_task = task
            task.add_done_callback(self._clear_idle_task)

        if self._call_later is not None:
            self._timer = self._call_later(self._idle_seconds, _fire)
        else:
            self._timer = asyncio.get_running_loop().call_later(self._idle_seconds, _fire)

    def _clear_idle_task(self, task: asyncio.Task[None]) -> None:
        if self._idle_task is task:
            self._idle_task = None

    async def _run_idle(self, seq: int) -> None:
        if self._closed or self._use_seq != seq:
            return
        try:
            if self.on_idle is not None:
                await self.on_idle()
            else:
                await self.stop_if_idle()
        except Exception:
            log.exception("idle stop failed")

    async def _probe_health(self, client: httpx.AsyncClient) -> _Health | None:
        try:
            response = await client.get(
                "/health",
                headers=inject_headers({}),
                timeout=_HEALTH_TIMEOUT,
            )
        except (httpx.HTTPError, RuntimeError):
            return None
        if response.status_code != 200:
            return None
        try:
            return self._protocol.parse_health(response.content)
        except ValueError:
            return None

    async def _retire_client_locked(self) -> None:
        if self._client is not None:
            client, self._client = self._client, None
            if self._client_users.get(client, 0) == 0:
                await client.aclose()

    async def _reap_dead_locked(self) -> None:
        proc = self._proc
        if proc is not None and (rc := proc.poll()) is not None:
            self._record(_exit_cause(rc), "failed")
            self._proc = None
            _close_stdin(proc)
        if self._proc is None:
            await self._retire_client_locked()

    async def _stop_locked(
        self, cause: str, *, ended: Ended = "asleep", close_stdout: bool = True
    ) -> None:
        # Clear _proc and record cause synchronously before SIGTERM so lock-free state() never
        # misreports an intentional stop as a SIGTERM crash.
        proc, self._proc = self._proc, None
        self._record(cause, ended)
        await self._retire_client_locked()
        if proc is not None:
            with traced(f"{self._protocol.name} stop"):
                try:
                    await _terminate_tree(proc, _STOP_TIMEOUT)
                finally:
                    if close_stdout:
                        _close_pipes(proc)
                    else:
                        _close_stdin(proc)

    async def _translate_transport_error(self, proc: subprocess.Popen[bytes]) -> RuntimeError:
        rc = proc.poll()
        if rc is None:
            try:
                rc = await asyncio.to_thread(proc.wait, _CRASH_WAIT)
            except subprocess.TimeoutExpired:
                rc = None
        if rc is None:
            return self._protocol.unavailable()

        cause = _exit_cause(rc)
        async with self._lock:
            if self._proc is proc:
                self._proc = None
                self._record(cause, "failed")
                _close_stdin(proc)
            if self._proc is None:
                await self._retire_client_locked()
        return self._protocol.crashed(cause)

    async def _start_process(self) -> _StartResult:
        with traced(f"{self._protocol.name} start"):
            return await self._start_process_traced()

    async def _start_process_traced(self) -> _StartResult:
        current_task = asyncio.current_task()
        token = secrets.token_urlsafe(32)
        spawn_env = {**os.environ, **self._env, self._protocol.token_env: token}

        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._log_path, "ab") as log_file:  # noqa: ASYNC230 - once per worker start
                proc = subprocess.Popen(  # noqa: ASYNC220 - Popen returns immediately
                    self._argv,
                    env=spawn_env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log_file,
                    start_new_session=True,
                )
        except OSError as exc:
            cause = str(exc)
            async with self._lock:
                if self._start_task is current_task and not self._closed:
                    self._proc = None
                    self._start_task = None
                    self._record(cause, "failed")
            raise self._protocol.start_failed(cause, self._log_path) from exc

        # Stored before any await so shutdown() can kill the child and descendants mid-start.
        self._proc = proc
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._start_timeout
        client: httpx.AsyncClient | None = None
        read_task: asyncio.Task[bytes] | None = None

        try:
            assert proc.stdout is not None
            stdout = proc.stdout
            read_task = asyncio.create_task(asyncio.to_thread(stdout.readline))
            done, _ = await asyncio.wait([read_task], timeout=self._start_timeout)
            if not done:
                raise _StartFailure(f"timed out after {self._start_timeout:g} s")

            line = read_task.result()
            read_task = None
            stdout.close()

            if not line:
                rc = proc.poll()
                if rc is None:
                    try:
                        rc = await asyncio.to_thread(proc.wait, _CRASH_WAIT)
                    except subprocess.TimeoutExpired:
                        rc = None
                if rc is not None:
                    raise _StartFailure(_exit_cause(rc))
                raise _StartFailure("exited without reporting a port")

            text = line.decode("utf-8", errors="replace").strip()
            try:
                port = int(text)
            except ValueError as exc:
                raise _StartFailure(f"invalid port {text!r}") from exc
            if not (1 <= port <= 65535):
                raise _StartFailure(f"invalid port {port}")

            client = worker_client(port, token)
            while True:
                if (rc := proc.poll()) is not None:
                    raise _StartFailure(_exit_cause(rc))
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise _StartFailure(f"timed out after {self._start_timeout:g} s")
                try:
                    response = await client.get(
                        "/health",
                        headers=inject_headers({}),
                        timeout=min(1.0, remaining),
                    )
                except httpx.HTTPError:
                    await asyncio.sleep(min(0.05, max(0.0, deadline - loop.time())))
                    continue
                if response.status_code == 401:
                    raise _StartFailure("rejected worker token")
                if response.status_code == 200:
                    try:
                        self._protocol.parse_health(response.content)
                    except ValueError as exc:
                        raise _StartFailure("invalid /health reply") from exc
                    break
                await asyncio.sleep(min(0.05, max(0.0, deadline - loop.time())))

            async with self._lock:
                if self._closed or self._start_task is not current_task:
                    raise asyncio.CancelledError
                self._client = client
                self._record(None, None)
                self._start_task = None
                if not self._uses:
                    self._arm_timer_locked()
                return proc, client

        except _StartFailure as fail:
            await _cleanup_failed_start(proc, client, read_task, terminate=not self._closed)
            async with self._lock:
                if self._start_task is current_task and not self._closed:
                    self._proc = None
                    self._start_task = None
                    self._record(fail.cause, "failed")
            raise self._protocol.start_failed(fail.cause, self._log_path) from fail

        except BaseException:
            await _cleanup_failed_start(proc, client, read_task, terminate=not self._closed)
            if self._start_task is current_task and not self._closed:
                self._proc = None
                self._start_task = None
            raise
