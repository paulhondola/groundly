"""The student's interactive login-shell PATH, so agent CLIs set up only in a shell rc file are found.

Read once per process (a login shell is slow and may print or prompt); `refresh=True` re-reads it.
"""

import os
import re
import shutil
import subprocess
import threading

_MARK = "__GROUNDLY_PATH__"
_PATH_RE = re.compile(f"{_MARK}(.*?){_MARK}", re.DOTALL)

_lock = threading.Lock()
_cache: str | None = None


def login_shell_path(timeout: float = 3.0) -> str:
    """PATH as `$SHELL -ilc` sees it; "" on any failure. Stdin is closed so no rc file can prompt.

    Its own session, so an interactive shell cannot take the terminal's foreground process group.
    """
    shell = os.environ.get("SHELL")
    if not shell:
        return ""
    try:
        done = subprocess.run(
            [shell, "-ilc", f'printf "{_MARK}%s{_MARK}" "$PATH"'],
            check=False,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env={**os.environ, "TERM": "dumb"},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    found = _PATH_RE.search(done.stdout) if done.returncode == 0 else None
    return found.group(1) if found else ""


def agent_path(*, refresh: bool = False) -> str:
    """Process PATH entries first, then the login shell's, duplicates dropped."""
    global _cache
    with _lock:
        if _cache is None or refresh:
            _cache = login_shell_path()
        shell = _cache
    entries = [*os.environ.get("PATH", "").split(os.pathsep), *shell.split(os.pathsep)]
    return os.pathsep.join(dict.fromkeys(e for e in entries if e))


def which(name: str, *, refresh: bool = False) -> str | None:
    return shutil.which(name, path=agent_path(refresh=refresh))
