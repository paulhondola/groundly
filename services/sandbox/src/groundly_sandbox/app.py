"""The Sandbox service's HTTP app: start a command confined, relay its stdio and end its process
tree. Reached only over loopback, with the bearer token Core generated at spawn. What the
confined process writes to stderr is thrown away: an agent's text is never stored."""

import asyncio
import codecs
import contextlib
import logging
import os
import shutil
import signal
import sys
import tempfile
import uuid
from collections.abc import Callable, Sequence
from functools import partial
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
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware, traced
from groundly_telemetry.service import BearerToken

from groundly_sandbox import bubblewrap, policy
from groundly_sandbox.apart import apart
from groundly_sandbox.bubblewrap import Bubble
from groundly_sandbox.proxy import Connect, Proxy, Resolve, Unreachable, lookup
from groundly_sandbox.proxy import connect as dial
from groundly_sandbox.support import Support, trial

Confine = Callable[[LaunchRequest, Path], list[str]]

_WAIT = 25.0  # how long one stdout request waits for something new
_TERM_GRACE = 1.0
_DRAIN = 1.0  # after the exit, for what is still in the pipe
# A live reader asks again at once, so this much silence means it is gone.
_UNREAD_LIMIT = 60.0
_PATH_LIMIT = 10.0  # for all the path checks of one launch
_NOT_STARTED = "the sandbox could not start"

_log = logging.getLogger(__name__)


class _PathCheck:
    """One launch's path checks, which run in a thread of their own: the path they are looking
    at, and whether they have come back."""

    def __init__(self) -> None:
        self.path = ""
        self.returned = False

    def note(self, path: str) -> None:
        self.path = path

    def cause(self, limit: float) -> str:
        return (
            f"{self.path}: this folder did not answer within {limit:g} seconds, so no run can start"
        )


def _signal_group(pid: int, sig: int) -> None:
    # EPERM: macOS answers it for a group that holds only zombies.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)


def _kill_inside(folder: Path) -> None:
    """Kill what works in the run's folder. It is private to the run, and this finds a child
    that left the group after the leader, its only link to the tree, had gone."""
    # ponytail: two limits (issue 78). A process that left the group and its parent escapes,
    # still confined by its profile, if it also changed folder or works at a very long path.
    # And the run's folder, removed after this, can stay on disk or be slow to remove: locked,
    # unchangeable or deeply nested folders. The bubblewrap sandbox on Linux doesn't use this
    # function.
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            if Path(process.cwd()).is_relative_to(folder):
                process.kill()


def _make_links(folder: Path, links: dict[str, str]) -> None:
    """Make the run's links. The disk may ignore case, so a name that `check` passed can still
    lie behind another link, and making it would write where that one leads."""
    for name, target in links.items():
        path = folder / name
        refused = policy.Refused(f"{name}: {policy.BEHIND}")
        # Before anything is made: a parent behind a link would be made where the link leads.
        if not Path(os.path.realpath(path.parent)).is_relative_to(folder):
            raise refused
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        except FileExistsError as exc:
            raise refused from exc


class _Sandbox:
    def __init__(
        self,
        process: asyncio.subprocess.Process,
        folder: Path,
        bubble: Bubble | None = None,
        proxy: Proxy | None = None,
    ) -> None:
        self.process = process
        self.folder = folder  # the run's, removed when it ends
        self.bubble = bubble  # the Linux sandbox; without one the process tree is ended by hand
        self.proxy = proxy  # its way out, closed once it is empty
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
            if self.bubble:
                try:
                    await self.bubble.end()  # what the agent left behind goes with it
                finally:
                    if self.proxy:
                        await self.proxy.close()
            else:
                _signal_group(self.process.pid, signal.SIGKILL)
            await asyncio.wait([reader], timeout=_DRAIN)
            reader.cancel()
            self.exit_code = self.process.returncode
            span.set_attribute("groundly.exit_code", self.process.returncode)
            self.wake()

    async def kill(self) -> None:
        """End the whole process tree and remove the run's folder."""
        assert self.task is not None
        if self.bubble:
            # No SIGTERM first: a run holds nothing that needs saving.
            await self.bubble.end()
            await asyncio.shield(self.task)
            return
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
    path_limit: float = _PATH_LIMIT,
    resolve: Resolve | None = None,
    connect: Connect | None = None,
) -> FastAPI:
    bubbled = confine is None and sys.platform == "linux"
    # Only the Linux sandbox is tried out; elsewhere the quick check is the answer.
    trying = Support(trial if bubbled else None)
    user_home = home or Path.home()
    sandboxes: dict[str, _Sandbox] = {}
    stopping = False
    hung: list[_PathCheck] = []

    def command(request: LaunchRequest, folder: Path, check: _PathCheck) -> list[str]:
        """Judge the launch and build its command. It runs in a thread that may come back long
        after the launch was refused, so it changes nothing but `check`."""
        try:
            if bubbled:
                # Linux mounts what is opened and can deny nothing inside it.
                opening = [*bubblewrap.opened(), str(folder)]
                policy.linux(request, closed, opening, note=check.note)
            policy.check(request, user_home, closed, note=check.note)
            request = policy.closing(request, closed)
            if bubbled:
                return bubblewrap.mounts(request, folder, note=check.note)
            if confine:
                return confine(request, folder)
            profile = policy.seatbelt_profile(request, user_home, folder, note=check.note)
            return ["/usr/bin/sandbox-exec", "-p", profile, *request.argv]
        finally:
            check.returned = True

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal stopping
        try:
            if not supported:
                await trying.begin()
            yield
        finally:
            stopping = True
            await trying.close()
            ending = [sandboxes.pop(key) for key in list(sandboxes)]
            # One failing cleanup must not cut short the others: the loop closes after this.
            for result in await asyncio.gather(
                *(sandbox.kill() for sandbox in ending), return_exceptions=True
            ):
                if isinstance(result, BaseException):
                    # The type only: the message can hold a path.
                    _log.error("a run's cleanup failed: %s", type(result).__name__)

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

    async def support() -> SandboxSupport:
        return supported or await trying.now()

    def found(sandbox_id: str) -> _Sandbox:
        if (sandbox := sandboxes.get(sandbox_id)) is None:
            raise HTTPException(404, f"no sandbox {sandbox_id}")
        return sandbox

    @app.get("/health")
    async def health() -> SandboxHealth:
        known = await support()
        working = [key for key, sandbox in sandboxes.items() if sandbox.exit_code is None]
        return SandboxHealth(working=working, support=known)

    @app.post("/sandboxes", status_code=201)
    async def launch(request: LaunchRequest) -> Launched:
        known = await support()
        if not known.supported:
            raise HTTPException(503, known.cause)
        hung[:] = [check for check in hung if not check.returned]
        if hung:
            raise HTTPException(503, hung[0].cause(path_limit))
        check = _PathCheck()
        bubble = None
        proxy = None
        try:
            # Resolved at once: the profile, the environment and the answer name one path. The
            # Linux sandbox gives /tmp a folder of its own, so the run's lies elsewhere.
            made = tempfile.mkdtemp(prefix="groundly-run-", dir="/var/tmp" if bubbled else None)
            folder = Path(os.path.realpath(made))
            work = folder / "work" if bubbled else folder
            try:
                if bubbled:
                    work.mkdir()
                try:
                    built = await apart(partial(command, request, folder, check), path_limit)
                except TimeoutError:  # an OSError, so it is answered before those below
                    hung.append(check)
                    raise HTTPException(503, check.cause(path_limit)) from None
                env = policy.environment(request, work)
                if bubbled:
                    proxy = Proxy(request.hosts, resolve=resolve or lookup, connect=connect or dial)
                    await proxy.check()
                    bubble = await bubblewrap.start(built, request.argv, folder, env)
                    await proxy.serve(bubble.listener)
                    bubble.answer()
                    process = bubble.process
                else:
                    _make_links(folder, request.links)
                    process = await asyncio.create_subprocess_exec(
                        *built,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        cwd=folder,
                        env=env,
                        start_new_session=True,
                    )
            except BaseException:
                if bubble and proxy:
                    await bubble.end()
                    await proxy.close()
                shutil.rmtree(folder, ignore_errors=True)
                raise
        except policy.Refused as exc:
            raise HTTPException(422, str(exc)) from exc
        except (OSError, ValueError) as exc:
            if bubbled and isinstance(exc, OSError):
                # Such as a full /var/tmp: the service's own trouble, told without a path.
                raise HTTPException(503, f"{_NOT_STARTED}: {exc.strerror}") from exc
            raise HTTPException(422, f"{request.argv[0]} could not be started: {exc}") from exc
        except Unreachable as exc:
            raise HTTPException(503, str(exc)) from exc
        except bubblewrap.Failed as exc:
            raise HTTPException(503, f"{_NOT_STARTED}: {exc}") from exc
        sandbox = _Sandbox(process, folder, bubble, proxy)
        sandbox_id = uuid.uuid4().hex
        allowances = len(request.read) + len(request.write)
        sandbox.task = asyncio.create_task(sandbox.follow(sandbox_id, allowances))
        if stopping:
            await sandbox.kill()
            raise HTTPException(503, "the sandbox service is stopping")
        sandboxes[sandbox_id] = sandbox
        sandbox.watch = asyncio.create_task(end_unread(sandbox_id, sandbox))
        return Launched(id=sandbox_id, folder=str(work), socket=str(folder / "mcp.sock"))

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
