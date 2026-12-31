"""The Linux sandbox: the `bwrap` command line, a start and an end. The root starts empty and
only named paths are mounted, the run has namespaces of its own, the network one included, and
its first process is held by a pidfd, so that ending it ends everything inside."""

import asyncio
import contextlib
import os
import platform
import re
import shutil
import signal
import socket
import sys
from collections.abc import Sequence
from pathlib import Path

from groundly_contracts.sandbox import LaunchRequest

from groundly_sandbox import policy, seccomp

BWRAP = "/usr/bin/bwrap"
_STUB = Path(__file__).with_name("stub.py")  # read, not imported: it is Unix only
OPTIONS: tuple[str, ...] = (
    "--unshare-user",
    "--unshare-pid",
    "--unshare-ipc",
    "--unshare-uts",
    "--unshare-cgroup-try",
    "--unshare-net",
    "--die-with-parent",
    "--cap-drop",
    "ALL",
    "--disable-userns",
)
_ROOTS = ("/bin", "/sbin", "/lib", "/lib64")
_ETC = (
    "/etc/ssl",
    "/etc/pki",
    "/etc/ca-certificates",
    "/etc/passwd",
    "/etc/group",
    "/etc/nsswitch.conf",
    "/etc/localtime",
    "/etc/ld.so.cache",
    "/etc/alternatives",
    "/etc/claude-code",
)
_MB = 1 << 20
_POLL = 0.005


class Failed(RuntimeError):
    """The sandbox did not start; the message is bubblewrap's first error line, or ours."""


def _system() -> list[str]:
    roots = [path for path in _ROOTS if os.path.isdir(path) and not os.path.islink(path)]
    return ["/usr", *roots, *_ETC]


def _python_home() -> str:
    """The install of the Python that runs the stub."""
    return os.path.realpath(sys.base_prefix)


def opened() -> list[str]:
    """What the sandbox opens whatever the launch asks."""
    return [*_system(), _python_home()]


def mounts(
    request: LaunchRequest, folder: Path, note: policy.Note = lambda path: None
) -> list[str]:
    """The sandbox's file system. It looks at the disk, so it runs apart; `note` is told each
    path first."""
    args = ["--ro-bind", "/usr", "/usr"]
    for path in _ROOTS:
        note(path)
        if os.path.islink(path):
            args += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for path in _ETC:
        args += ["--ro-bind-try", path, path]
    # Everything in memory comes before the opened paths, so that it cannot hide one of them.
    args += ["--proc", "/proc", "--dev", "/dev"]
    args += ["--size", str(64 * _MB), "--tmpfs", "/dev/shm", "--remount-ro", "/dev"]
    args += ["--size", str(64 * _MB), "--tmpfs", "/tmp"]
    args += ["--ro-bind", str(folder), str(folder)]
    args += ["--size", str(256 * _MB), "--tmpfs", f"{folder}/work"]

    taken = [*_system(), str(folder)]
    home = _python_home()
    note(home)
    reals = {home}
    for path in request.read:
        note(path)
        real = policy._real(path)
        if policy._within(str(folder.parent), real):
            raise policy.Refused(f"{path}: a run may not open the folders of other runs")
        reals.add(real)
    # Sorted: a folder comes before what lies in it, which then needs no mount of its own.
    for real in sorted(reals):
        if not any(policy._within(real, other) for other in taken):
            args += ["--ro-bind-try", real, real]
            taken.append(real)

    made = set(_ROOTS)
    for path in (request.argv[0], *request.read):
        note(path)
        for link in policy._links(path):
            if link not in made and not any(policy._within(link, other) for other in taken):
                made.add(link)
                args += ["--symlink", os.readlink(link), link]
    for name, target in request.links.items():
        args += ["--symlink", target, f"{folder}/work/{name}"]
    return [*args, "--remount-ro", "/", "--chdir", f"{folder}/work"]


def _available(fd: int) -> bytes:
    try:
        return os.read(fd, 4096)
    except BlockingIOError:
        return b""


class Bubble:
    """One running sandbox. `listener` is the loopback listener inside it, and `answer` lets
    the agent start."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.process: asyncio.subprocess.Process
        self.listener: socket.socket
        self._pidfd: int | None = None  # the namespace's first process
        self._control: socket.socket | None = None
        self._pipes: list[int] = []  # open until the run ends
        self._ending: asyncio.Task[None] | None = None

    def answer(self) -> None:
        assert self._control is not None
        with contextlib.suppress(OSError):
            self._control.send(b"\n")
        self._control.close()

    async def end(self) -> None:
        """Kill the namespace, wait until the kernel says it is empty, and remove the run's
        folder. Every caller waits for the one ending."""
        if self._ending is None:
            self._ending = asyncio.create_task(self._end())
        await asyncio.shield(self._ending)

    async def _end(self) -> None:
        process = getattr(self, "process", None)
        if self._pidfd is not None:
            with contextlib.suppress(ProcessLookupError):
                # pyrefly: ignore[missing-attribute]  # Linux only
                signal.pidfd_send_signal(self._pidfd, signal.SIGKILL)
            loop = asyncio.get_running_loop()
            empty = loop.create_future()
            loop.add_reader(self._pidfd, lambda: empty.done() or empty.set_result(None))
            try:
                await empty
            finally:
                loop.remove_reader(self._pidfd)
        elif process is not None and process.returncode is None:
            # Not yet a namespace to kill. Its group holds bwrap and whatever it has started.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        if process is not None:
            # `wait()` also waits for the pipes, which `follow` is reading.
            while process.returncode is None:
                await asyncio.sleep(_POLL)
            if process.stdin is not None:
                process.stdin.close()
        for fd in (*self._pipes, *([] if self._pidfd is None else [self._pidfd])):
            os.close(fd)
        if self._control is not None:
            self._control.close()
        if (listener := getattr(self, "listener", None)) is not None:
            listener.close()
        await asyncio.to_thread(shutil.rmtree, self.folder, ignore_errors=True)

    def _first_process(self, child: int) -> None:
        """Take the handle on the namespace's first process, unless it has gone already: a
        sandbox that fails to build ends it at once, and bwrap's own line says why."""
        try:
            # pyrefly: ignore[missing-attribute]  # Linux only
            pidfd = os.pidfd_open(child)
        except OSError:
            return
        # By number only this once: the parent says the number still means what bwrap meant.
        try:
            stat = Path(f"/proc/{child}/stat").read_text()
        except OSError:
            stat = ""
        if stat.rsplit(")", 1)[-1].split()[1:2] == [str(self.process.pid)]:
            self._pidfd = pidfd
        else:
            os.close(pidfd)

    async def _arrived(self, status: int, errors: int, limit: float) -> None:
        """Wait for the listener, which the stub sends from inside the finished sandbox."""
        assert self._control is not None
        told, said = b"", b""
        try:
            async with asyncio.timeout(limit):
                while True:
                    ended = self.process.returncode is not None
                    said = (said + _available(errors))[:4096]
                    told += _available(status)
                    if self._pidfd is None and (
                        found := re.search(rb'"child-pid":\s*(\d+)\D', told)
                    ):
                        self._first_process(int(found[1]))
                    if not hasattr(self, "listener"):
                        with contextlib.suppress(BlockingIOError):
                            _, fds, _, _ = socket.recv_fds(self._control, 1, 1)
                            if fds:
                                self.listener = socket.socket(fileno=fds[0])
                    if self._pidfd is not None and hasattr(self, "listener"):
                        return
                    if ended:
                        break
                    await asyncio.sleep(_POLL)
            otherwise = "it ended without a message"
        except TimeoutError:
            otherwise = f"it did not start within {limit:g} seconds"
        lines = said.decode(errors="replace").strip().splitlines()
        raise Failed(lines[0].removeprefix("bwrap: ") if lines else otherwise)

    async def _start(
        self, mounts: list[str], argv: Sequence[str], env: dict[str, str], limit: float
    ) -> None:
        import resource

        if resource.getrlimit(resource.RLIMIT_CORE)[1] == 0:
            raise Failed("core dumps are limited to 0 here, and a run needs a limit of 1")
        inside: list[int] = []  # the child's ends, closed here once it has them
        try:
            status, status_child = os.pipe()
            self._pipes.append(status)
            inside.append(status_child)
            errors, errors_child = os.pipe()
            self._pipes.append(errors)
            inside.append(errors_child)
            os.set_blocking(status, False)
            os.set_blocking(errors, False)
            self._control, theirs = socket.socketpair()
            self._control.setblocking(False)
            control_child = theirs.detach()
            inside.append(control_child)
            # pyrefly: ignore[missing-attribute]  # Linux only
            rules = os.memfd_create("seccomp")
            inside.append(rules)
            os.write(rules, seccomp.program(platform.machine()))
            os.lseek(rules, 0, os.SEEK_SET)
            command = [BWRAP, *OPTIONS, "--json-status-fd", str(status_child)]
            command += [*mounts, "--seccomp", str(rules), "--"]
            command += [os.path.realpath(sys.executable), "-I", "-c"]
            command += [_STUB.read_text(), str(control_child), *argv]
            # On the loop's own thread: `--die-with-parent` follows the thread that forked.
            spawning = asyncio.ensure_future(
                asyncio.create_subprocess_exec(
                    *command,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=errors_child,
                    cwd=self.folder,
                    env=env,
                    start_new_session=True,
                    pass_fds=(status_child, control_child, rules),
                )
            )
            try:
                self.process = await asyncio.shield(spawning)
            except asyncio.CancelledError:
                self.process = await spawning  # so that the ending has something to kill
                raise
        finally:
            for fd in inside:
                os.close(fd)
        await self._arrived(status, errors, limit)


async def start(
    mounts: list[str],
    argv: Sequence[str],
    folder: Path,
    env: dict[str, str],
    limit: float = 10.0,
) -> Bubble:
    """Start `argv` in a sandbox of these mounts, in the run's folder. It returns once the
    listener has arrived, so the confinement then stands. Any other end leaves no process and
    no folder."""
    bubble = Bubble(folder)
    try:
        await bubble._start(mounts, argv, env, limit)
    except OSError as exc:
        await bubble.end()
        # Never its path: this message reaches the student.
        raise Failed(exc.strerror or type(exc).__name__) from exc
    except BaseException:
        await bubble.end()
        raise
    return bubble
