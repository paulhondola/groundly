"""The Sandbox service's HTTP app: start a command confined, relay its stdio and end its process
tree. Reached only over loopback, with the bearer token Core generated at spawn. What the
confined process writes to stderr is thrown away: an agent's text is never stored."""

import asyncio
import codecs
import contextlib
import os
import shutil
import signal
import tempfile
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import psutil
from fastapi import FastAPI, HTTPException, Query
from groundly_contracts.sandbox import (
    Launched,
    LaunchRequest,
    Output,
    SandboxHealth,
    SandboxSupport,
    Stdin,
    platform_support,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware, traced
from groundly_telemetry.service import BearerToken

from groundly_sandbox import policy

Confine = Callable[[LaunchRequest, Path], list[str]]

_WAIT = 25.0  # how long one stdout request waits for something new
_TERM_GRACE = 1.0
_DRAIN = 1.0  # after the exit, for what is still in the pipe
# A live reader asks again at once, so this much silence means it is gone.
_UNREAD_LIMIT = 60.0


def _signal_group(pid: int, sig: int) -> None:
    # EPERM: macOS answers it for a group that holds only zombies.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)


def _kill_inside(folder: Path) -> None:
    """Kill what works in the run's folder. It is private to the run, and this finds a child
    that left the group after the leader, its only link to the tree, had gone."""
    # ponytail: one that also leaves the folder escapes, still confined by its profile.
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            if Path(process.cwd()).is_relative_to(folder):
                process.kill()


class _Sandbox:
    def __init__(self, process: asyncio.subprocess.Process, folder: Path) -> None:
        self.process = process
        self.folder = folder
        self.text = ""  # stdout not yet acknowledged; it starts at offset `start`
        self.start = 0
        self.exit_code: int | None = None
        self.changed = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.watch: asyncio.Task[None] | None = None
        self.readers = 0  # stdout requests being held
        self.read_at = asyncio.get_running_loop().time()  # when the last one ended

    def wake(self) -> None:
        self.changed.set()
        self.changed = asyncio.Event()

    async def _read(self) -> None:
        assert self.process.stdout is not None
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # ponytail: unbounded until the bridge asks; bound it if a run can outpace its reader.
        while chunk := await self.process.stdout.read(65536):
            self.text += decoder.decode(chunk)
            self.wake()
        self.text += decoder.decode(b"", True)

    async def follow(self, sandbox_id: str, allowances: int) -> None:
        with traced("sandbox", sandbox_id=sandbox_id, count=allowances) as span:
            reader = asyncio.create_task(self._read())
            # `wait()` also waits for the pipes, which a grandchild can hold open for ever.
            while self.process.returncode is None:
                await asyncio.sleep(0.05)
            _signal_group(self.process.pid, signal.SIGKILL)
            await asyncio.wait([reader], timeout=_DRAIN)
            reader.cancel()
            self.exit_code = self.process.returncode
            span.set_attribute("groundly.exit_code", self.process.returncode)
            self.wake()

    async def kill(self) -> None:
        """End the whole process tree and remove the run's folder."""
        assert self.task is not None
        try:
            children = psutil.Process(self.process.pid).children(recursive=True)
        except psutil.Error:
            children = []
        # Only while the leader lives: afterwards its group id may belong to someone else.
        if self.process.returncode is None:
            _signal_group(self.process.pid, signal.SIGTERM)
            await asyncio.wait([self.task], timeout=_TERM_GRACE)
            if self.process.returncode is None:
                _signal_group(self.process.pid, signal.SIGKILL)
        for child in children:
            with contextlib.suppress(psutil.Error):
                child.kill()
        await asyncio.shield(self.task)
        if self.process.stdin is not None:
            self.process.stdin.close()
        await asyncio.to_thread(_kill_inside, self.folder)
        await asyncio.to_thread(shutil.rmtree, self.folder, ignore_errors=True)


def create_app(
    *,
    token: str,
    confine: Confine | None = None,
    supported: SandboxSupport | None = None,
    home: Path | None = None,
    closed: Sequence[Path] = (),
    unread_limit: float = _UNREAD_LIMIT,
) -> FastAPI:
    support = supported or platform_support()
    user_home = home or Path.home()
    sandboxes: dict[str, _Sandbox] = {}
    stopping = False

    def seatbelt(request: LaunchRequest, folder: Path) -> list[str]:
        profile = policy.seatbelt_profile(request, user_home, folder)
        return ["/usr/bin/sandbox-exec", "-p", profile, *request.argv]

    wrap = confine or seatbelt

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal stopping
        try:
            yield
        finally:
            stopping = True
            ending = [sandboxes.pop(key) for key in list(sandboxes)]
            await asyncio.gather(*(sandbox.kill() for sandbox in ending))

    app = FastAPI(lifespan=lifespan, telemetry=FASTAPI_TELEMETRY_OFF)

    async def end_unread(sandbox_id: str, sandbox: _Sandbox) -> None:
        """Only the bridge deletes a sandbox. One whose output nobody asks for has lost it,
        and its agent would otherwise run for ever."""
        loop = asyncio.get_running_loop()
        while sandbox_id in sandboxes:
            if not sandbox.readers and loop.time() - sandbox.read_at >= unread_limit:
                await sandbox.kill()
                sandboxes.pop(sandbox_id, None)
                return
            await asyncio.sleep(min(1.0, unread_limit / 4))

    def found(sandbox_id: str) -> _Sandbox:
        if (sandbox := sandboxes.get(sandbox_id)) is None:
            raise HTTPException(404, f"no sandbox {sandbox_id}")
        return sandbox

    @app.get("/health")
    async def health() -> SandboxHealth:
        working = [key for key, sandbox in sandboxes.items() if sandbox.exit_code is None]
        return SandboxHealth(working=working, support=support)

    @app.post("/sandboxes", status_code=201)
    async def launch(request: LaunchRequest) -> Launched:
        if not support.supported:
            raise HTTPException(503, support.cause)
        try:
            policy.check(request, user_home, closed)
            request = policy.closing(request, closed)
            # Resolved at once: the profile, the environment and the answer name one path.
            folder = Path(os.path.realpath(tempfile.mkdtemp(prefix="groundly-run-")))
            try:
                process = await asyncio.create_subprocess_exec(
                    *wrap(request, folder),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    cwd=folder,
                    env=policy.environment(request, folder),
                    start_new_session=True,
                )
            except BaseException:
                shutil.rmtree(folder, ignore_errors=True)
                raise
        except policy.Refused as exc:
            raise HTTPException(422, str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(422, f"{request.argv[0]} could not be started: {exc}") from exc
        sandbox = _Sandbox(process, folder)
        sandbox_id = uuid.uuid4().hex
        allowances = len(request.read) + len(request.write)
        sandbox.task = asyncio.create_task(sandbox.follow(sandbox_id, allowances))
        if stopping:
            await sandbox.kill()
            raise HTTPException(503, "the sandbox service is stopping")
        sandboxes[sandbox_id] = sandbox
        sandbox.watch = asyncio.create_task(end_unread(sandbox_id, sandbox))
        return Launched(id=sandbox_id, folder=str(folder), socket=str(folder / "mcp.sock"))

    @app.post("/sandboxes/{sandbox_id}/stdin", status_code=204)
    async def stdin(sandbox_id: str, body: Stdin) -> None:
        writer = found(sandbox_id).process.stdin
        assert writer is not None
        # A process that has gone says so on its stdout.
        with contextlib.suppress(OSError):
            writer.write(body.data.encode())
            await writer.drain()

    @app.get("/sandboxes/{sandbox_id}/stdout")
    async def stdout(sandbox_id: str, after: int = Query(0, ge=0)) -> Output:
        sandbox = found(sandbox_id)
        sandbox.readers += 1
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_WAIT):
                    while sandbox.exit_code is None and after >= sandbox.start + len(sandbox.text):
                        await sandbox.changed.wait()
        finally:
            sandbox.readers -= 1
            sandbox.read_at = asyncio.get_running_loop().time()
        acknowledged = min(max(after - sandbox.start, 0), len(sandbox.text))
        sandbox.text = sandbox.text[acknowledged:]
        sandbox.start += acknowledged
        return Output(
            next=sandbox.start + len(sandbox.text), data=sandbox.text, exit_code=sandbox.exit_code
        )

    @app.delete("/sandboxes/{sandbox_id}", status_code=204)
    async def delete(sandbox_id: str) -> None:
        # Listed until it has gone, so a shutdown that cuts this request still ends it.
        await found(sandbox_id).kill()
        sandboxes.pop(sandbox_id, None)

    app.add_middleware(BearerToken, token=token, name="Sandbox")
    app.add_middleware(TracingMiddleware)
    return app
