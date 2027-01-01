"""What a launch may ask for, and the Seatbelt profile that enforces it. Seatbelt applies the
last rule that matches, so the order of the profile is the policy."""

import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TypeVar

from groundly_contracts.sandbox import LaunchRequest

BASE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL", "TERM")

# The only places writable without an allowance. A terminal's own device under /dev stays
# closed: a write there types into the student's shell.
_DEVICES = (
    '(literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") '
    '(literal "/dev/dtracehelper") (subpath "/dev/fd")'
)
_TEMP = ("/private/tmp", "/private/var/tmp", "/private/var/folders")

# The file and network rules bind only this process, so nothing outside it may act for it:
# no service beyond the ones named, no launch, message, job or preference, and no other
# process to signal or to read the environment of. They close the profile, after all that a
# launch names.
_OTHERS = (
    "(deny mach-lookup)",
    "(allow mach-lookup",
    # The user's name, and the Keychain and certificate checks of a sign-in over TLS.
    '  (global-name "com.apple.system.opendirectoryd.libinfo")',
    '  (global-name "com.apple.SecurityServer")',
    '  (global-name "com.apple.securityd.xpc")',
    '  (global-name "com.apple.trustd.agent")',
    '  (global-name "com.apple.TrustEvaluationAgent"))',
    "(deny mach-register)",
    "(deny lsopen)",
    "(deny appleevent-send)",
    "(deny job-creation)",
    "(deny user-preference*)",
    "(deny signal)",
    "(allow signal (target same-sandbox))",
    # The environment is read through either of these, so both are closed.
    "(deny process-info*)",
    "(allow process-info* (target same-sandbox))",
    '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))',
)


class Refused(ValueError):
    """The launch asks for something no run may have; the message names the path and the rule."""


# A path on a folder that has gone can block for ever. Each check tells `note` the path, as the
# request or the service spells it, before anything looks at it, so the block can be named.
Note = Callable[[str], None]
_Path = TypeVar("_Path", str, Path)

BEHIND = "a link may not lie behind another link"


def _unnoted(path: str) -> None:
    pass


def _noted(path: _Path, note: Note) -> _Path:
    note(str(path))
    return path


def _real(path: str | Path) -> str:
    """The path as Seatbelt will match it: links resolved and, on macOS, each name spelled as
    it is on disk, so that another spelling of a closed folder cannot pass the check."""
    resolved = os.path.realpath(path)
    if sys.platform == "darwin":
        import fcntl

        try:
            fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            return resolved
        try:
            found = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        finally:
            os.close(fd)
        return os.fsdecode(found.split(b"\0", 1)[0])
    return resolved


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _written(path: str) -> str:
    """A written path with its folder resolved and its last name as it stands. A run can leave
    a link wherever it may write, and following it at the next launch would open the target."""
    folder, name = os.path.split(path.rstrip("/"))
    return os.path.join(_real(folder), name)


def check(
    request: LaunchRequest, home: Path, closed: Sequence[Path], note: Note = _unnoted
) -> None:
    if not os.path.isabs(request.argv[0]):
        raise Refused(f"{request.argv[0]}: a program is named by its absolute path")
    for name in request.env:
        if name.startswith("GROUNDLY_"):
            raise Refused(f"{name}: a run gets no Groundly variable")
    for path in (*request.read, *request.write, *request.deny, *request.links.values()):
        if not os.path.isabs(path):
            raise Refused(f"{path}: a path must be absolute")
    user_home = _real(_noted(home, note))
    kept = [_real(_noted(folder, note)) for folder in closed]
    judged = [(path, _real(_noted(path, note))) for path in request.read]
    readable = [real for _, real in judged]
    for path in request.write:
        # A written link is judged by its own name, as the profile writes it: a run can plant
        # one. Anything else by its spelling on disk, so that another case cannot pass.
        linked = os.path.islink(_noted(path, note).rstrip("/"))
        judged.append((path, _written(path) if linked else _real(path)))
    for path, real in judged:
        if _within(user_home, real):
            raise Refused(f"{path}: an allowance may not open the home folder or one holding it")
        if any(_within(real, folder) or _within(folder, real) for folder in kept):
            raise Refused(f"{path}: an allowance may not open Groundly's own folder")
    for name, target in request.links.items():
        if (
            "\0" in name
            or os.path.isabs(name)
            or name != os.path.normpath(name)
            or name == "."
            or ".." in name.split("/")
        ):
            raise Refused(f"{name}: a link's name must lie in the run's folder")
        if name.split("/")[0].casefold() == "mcp.sock":
            raise Refused(f"{name}: this name belongs to the run")
        if any(other != name and _within(name, other) for other in request.links):
            raise Refused(f"{name}: {BEHIND}")
        real = _real(_noted(target, note))
        if not any(_within(real, opened) for opened in readable):
            raise Refused(f"{target}: a link may only lead to what the launch opens")


def linux(
    request: LaunchRequest,
    closed: Sequence[Path],
    opened: Sequence[str],
    note: Note = _unnoted,
) -> None:
    """Linux mounts what a launch opens and cannot deny a folder inside it, so no closed folder
    may contain an opened path or lie in one. `opened` is what the service opens by itself."""
    if request.write:
        raise Refused(f"{request.write[0]}: a run on Linux may write to no path of this computer")
    kept = [(folder, _real(_noted(folder, note))) for folder in (*map(str, closed), *request.deny)]
    for path in (*opened, *request.read):
        real = _real(_noted(path, note))
        for folder, kept_real in kept:
            if _within(real, kept_real) or _within(kept_real, real):
                # The folder first: only the first 200 characters reach the student.
                raise Refused(f"{folder} must stay closed to a run, but the run would open {path}")


def closing(request: LaunchRequest, closed: Sequence[Path]) -> LaunchRequest:
    return request.model_copy(update={"deny": [*request.deny, *map(str, closed)]})


def environment(request: LaunchRequest, folder: Path) -> dict[str, str]:
    env = {name: os.environ[name] for name in BASE_ENV if name in os.environ}
    env.update({k: v.replace("{folder}", str(folder)) for k, v in request.env.items()})
    env["TMPDIR"] = str(folder)
    return env


def _quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _subpaths(paths: Iterable[str]) -> str:
    return " ".join(f"(subpath {_quoted(path)})" for path in paths)


def _allowed(paths: Iterable[str], files: set[str]) -> str:
    """A written path that is not a folder also takes the siblings named after it with a dot,
    because a program replaces or locks such a file through them."""
    filters = []
    for path in paths:
        if path in files:
            pattern = "^" + re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) + r"(\.[^/]*)?$"
            filters.append(f"(literal {_quoted(path)}) (regex {_quoted(pattern)})")
        else:
            filters.append(f"(subpath {_quoted(path)})")
    return " ".join(filters)


def _links(path: str) -> Iterator[str]:
    """Every symlink that following `path` passes through, each named by its real parent."""
    at, rest, followed = "/", list(Path(path).parts[1:]), 0
    while rest and followed < 32:
        part = rest.pop(0)
        if part == "..":
            at = os.path.dirname(at)
            continue
        step = os.path.join(at, part)
        if not os.path.islink(step):
            at = step
            continue
        yield step
        followed += 1
        target = Path(os.readlink(step))
        if target.is_absolute():
            at, rest = "/", [*target.parts[1:], *rest]
        else:
            rest = [*target.parts, *rest]


def seatbelt_profile(
    request: LaunchRequest, home: Path, folder: Path, note: Note = _unnoted
) -> str:
    user_home = _real(_noted(home, note))
    read = [_real(_noted(path, note)) for path in request.read]
    write = [_written(_noted(path, note)) for path in request.write]
    deny = [_real(_noted(path, note)) for path in request.deny]
    run = _real(_noted(folder, note))
    files = set()
    for path, real in zip(request.write, write, strict=True):
        note(path)
        if not os.path.isdir(real):
            files.add(real)
    # A link in a closed folder must itself be readable, or nothing can be followed through it.
    links = sorted(
        {
            link
            for path in (request.argv[0], *request.read, *request.write)
            for link in _links(_noted(path, note))
        }
    )
    ancestors = sorted(
        {str(p) for path in (*read, *write, *links, run) for p in Path(path).parents}
    )

    lines = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* {_DEVICES})",
        f"(deny file-read* file-write* {_subpaths([user_home, '/Volumes', '/Users/Shared'])})",
        f"(deny file-read* file-write* {_subpaths(_TEMP)})",
        "(allow file-read-metadata "
        + " ".join(f"(literal {_quoted(path)})" for path in ancestors)
        + ")",
    ]
    # A rule with no filter covers every path, so an empty list writes none.
    if links:
        literals = " ".join(f"(literal {_quoted(link)})" for link in links)
        lines.append(f"(allow file-read* {literals})")
    if read or write:
        lines.append(f"(allow file-read* {_allowed([*read, *write], files)})")
    if write:
        lines.append(f"(allow file-write* {_allowed(write, files)})")
    lines.append(f"(allow file-read* file-write* {_subpaths([run])})")
    if deny:
        lines.append(f"(deny file-read* file-write* {_subpaths(deny)})")
    socket = os.path.join(run, "mcp.sock")
    lines += [
        # A terminal's device reads what the student types in it. /dev/tty, the caller's own,
        # is not matched.
        '(deny file-read* file-write* file-ioctl (regex #"^/dev/tty[a-z][0-9a-f]+$"))',
        # No outbound IPv6: Seatbelt does not see loopback or this computer's own address in
        # their IPv4-mapped spellings. "localhost" covers both over IPv4.
        '(deny network-outbound (remote ip4 "localhost:*") (remote ip6 "*:*"))',
        '(deny network-bind network-inbound (local ip "*:*"))',
        "(deny network-outbound (remote unix-socket))",
        "(allow network-outbound",
        '  (remote unix-socket (path-literal "/private/var/run/mDNSResponder"))',
        f"  (remote unix-socket (path-literal {_quoted(socket)})))",
        # A mount in the run's folder would outlive the run and hold up the folder's removal.
        "(deny file-mount file-mount-update file-unmount)",
        *_OTHERS,
    ]
    return "\n".join(lines) + "\n"
