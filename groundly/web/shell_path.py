"""The student's interactive login-shell PATH, so agent CLIs set up only in a shell rc file are found.

Read once per process (a login shell is slow and may print or prompt); `refresh=True` re-reads it.
"""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading

_MARK = "__GROUNDLY_PATH__"
_PATH_RE = re.compile(f"{_MARK}(.*?){_MARK}", re.DOTALL)

_lock = threading.Lock()
_cache: str | None = None


def login_shell_path(timeout: float = 3.0) -> str:
    """PATH as `$SHELL -ilc` sees it; "" on any failure. Stdin is closed so no rc file can prompt.

    Its own session, so an interactive shell cannot take the terminal's foreground process group,
    and the whole session is killed once the shell ends or times out, so no job an rc file
    started outlives the read. Output goes to a file and only the shell is waited on: such a job
    may hold stdout open after the shell has printed PATH.
    """
    shell = os.environ.get("SHELL")
    if not shell:
        return ""
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(
                [shell, "-ilc", f'printf "{_MARK}%s{_MARK}" "$PATH"'],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "TERM": "dumb"},
            )
        except OSError:
            return ""
        try:
            code = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS: zombies only
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        out.seek(0)
        text = out.read().decode(errors="replace")
    found = _PATH_RE.search(text) if code == 0 else None
    return found.group(1) if found else ""


def agent_path(*, refresh: bool = False) -> str:
    """Process PATH entries first, then the login shell's absolute ones, duplicates dropped."""
    global _cache
    with _lock:
        if _cache is None or refresh:
            _cache = login_shell_path()
        shell = _cache
    # A relative login-shell entry would resolve against the server's cwd: only absolute ones.
    shell_entries = [e for e in shell.split(os.pathsep) if os.path.isabs(e)]
    entries = [*os.environ.get("PATH", "").split(os.pathsep), *shell_entries]
    return os.pathsep.join(dict.fromkeys(e for e in entries if e))


def which(name: str, *, refresh: bool = False) -> str | None:
    return shutil.which(name, path=agent_path(refresh=refresh))
