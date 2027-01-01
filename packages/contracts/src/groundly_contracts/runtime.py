"""Groundly's home and start.json: a running Core announces its pid, port and version there, and
every client (CLI, relay) finds it through that file. It is trusted only as a small regular file
of this account's that no one else can write, opened without following symlinks, naming a live
pid, and a server at its port that answers /api/status with this exact version (a pid alone may
have been reused after a crash or reboot) — GROUNDLY_HOME may sit in a directory another account
can write into. On Windows, which has neither POSIX owners nor a harmless signal 0 (os.kill
terminates there), the version probe alone decides. Private local state: no course text, never
exported."""

import json
import os
import socket
import stat
import tempfile
import urllib.request
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _version() -> str:
    """One wheel holds every package, so there only `groundly` is installed."""
    try:
        return version("groundly-contracts")
    except PackageNotFoundError:
        return version("groundly")


VERSION = _version()
NOT_RUNNING = "Groundly isn't running — run `groundly start`"
_WINDOWS = os.name == "nt"
_MAX_BYTES = 4096
_MAX_PID = 2**31 - 1


def home() -> Path:
    override = os.environ.get("GROUNDLY_HOME")
    return Path(override) if override else Path.home() / ".groundly"


@dataclass(frozen=True)
class StartInfo:
    pid: int
    port: int
    version: str

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def start_path() -> Path:
    return home() / "start.json"


def _pid_alive(pid: int) -> bool:
    """Core runs as the student, so a pid only another account may signal is a reused pid."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def write_start(port: int) -> None:
    target = start_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".start-")  # mode 0600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({"pid": os.getpid(), "port": port, "version": VERSION}, f)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise


def _text() -> str | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(start_path(), flags)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if not _WINDOWS and (st.st_uid != os.getuid() or st.st_mode & 0o022):
            return None
        raw = f.read(_MAX_BYTES + 1)
    return raw.decode("utf-8", "replace") if len(raw) <= _MAX_BYTES else None


def _load() -> StartInfo | None:
    text = _text()
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    pid, port, ver = data.get("pid"), data.get("port"), data.get("version")
    if type(pid) is not int or type(port) is not int or not isinstance(ver, str):
        return None
    # pid 0 and -1 name a group (os.kill succeeds on them); a huge one overflows.
    if not 1 <= port <= 65535 or not 1 <= pid <= _MAX_PID:
        return None
    return StartInfo(pid, port, ver)


_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy


def _answers_as_this_version(info: StartInfo) -> bool:
    try:
        with _LOOPBACK.open(f"{info.url}/api/status", timeout=2) as r:
            data = json.loads(r.read(_MAX_BYTES))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("version") == VERSION


def read_start() -> StartInfo | None:
    """The live Core of this version the file names, or None."""
    info = _load()
    if info is None or info.version != VERSION:
        return None
    if not _WINDOWS and not _pid_alive(info.pid):
        return None
    return info if _answers_as_this_version(info) else None


def _remove_naming(pid: int) -> None:
    info = _load()
    if info is None or info.pid != pid:
        return
    try:
        start_path().unlink()
    except OSError:
        pass


def remove_start() -> None:
    """Delete the file only while it names this process: a later Core may have replaced it."""
    _remove_naming(os.getpid())


def stopped(info: StartInfo) -> bool:
    """Whether the Core that `info` names has ended. Core holds its port until its process is
    gone, so only a refused connection says so. On Windows the signal ends it outright: it has
    ended once it no longer answers, and its file is deleted here."""
    current = _load()
    if current is not None and current != info:
        return True  # a later Core has started
    if _WINDOWS:
        if read_start() is not None:
            return False
        _remove_naming(info.pid)
        return True
    try:
        socket.create_connection(("127.0.0.1", info.port), timeout=1).close()
    except ConnectionRefusedError:
        return True
    except OSError:  # a timeout too: the port is held
        return False
    return False
