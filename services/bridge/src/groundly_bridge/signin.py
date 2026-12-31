"""The sign-in check before a launch: `claude auth status`, outside the sandbox. It is also how
an expired login gets renewed.

The answer holds the student's email address: only two of its fields are read, and nothing of
it is kept, logged or traced."""

import asyncio
import contextlib
import json
import os
import shutil
import signal
import tempfile
import time

from groundly_bridge.codex import UNCHECKED as CODEX_UNCHECKED
from groundly_bridge.profiles import (
    SIGNED_OUT,
    SWITCHES,
    AnySignIn,
    CodexSignIn,
    SignIn,
    short_env,
)

_OTHER_LOGIN = "Agent runs on Linux need a claude.ai sign-in"
_UNCHECKED = "Claude's sign-in could not be checked"
_MAX_ANSWER = 65_536


class NotSignedIn(Exception):
    """No run may start; the message is the sentence for the student."""


def _verdict(answer: bytes) -> str | None:
    """None for a claude.ai login, else the sentence."""
    try:
        data = json.loads(answer)
        logged_in = data["loggedIn"]
        if logged_in is False:
            return SIGNED_OUT
        method = data["authMethod"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return _UNCHECKED
    if logged_in is not True:
        return _UNCHECKED
    return None if method == "claude.ai" else _OTHER_LOGIN


async def _ask(sign_in: SignIn, folder: str, limit: float) -> str | None:
    env = short_env(os.environ.get("PATH", os.defpath)) | SWITCHES
    env |= {
        "TMPDIR": folder,
        "CLAUDE_CONFIG_DIR": folder,
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": sign_in.folder,
    }
    process = await asyncio.create_subprocess_exec(
        sign_in.claude,
        "auth",
        "status",
        cwd=folder,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,  # so that what it started is killed with it
    )
    assert process.stdout
    answer = bytearray()
    try:
        async with asyncio.timeout(limit):
            while chunk := await process.stdout.read(4096):
                answer += chunk[: _MAX_ANSWER - len(answer)]
            await process.wait()
    except TimeoutError:
        return _UNCHECKED
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    return _verdict(bytes(answer))


class Checks:
    """One check at a time. A started one is never cut short by the run that asked for it: a
    renewal cut off can sign the student out everywhere."""

    def __init__(self, *, answer: float = 20.0, limit: float = 90.0) -> None:
        self._answer = answer  # how long a run waits, its turn included
        self._limit = limit  # how long a process may run
        self._turn = asyncio.Lock()
        self._under_way: asyncio.Task[str | None] | None = None
        self._stopping = False

    async def check(self, sign_in: AnySignIn) -> None:
        """Raise `NotSignedIn` unless the student's login is a claude.ai one. Cancelling a
        waiting check keeps it from starting; a started one goes on."""
        try:
            async with asyncio.timeout(self._answer):
                await self._turn.acquire()
                if self._stopping:
                    self._turn.release()
                    raise NotSignedIn(_UNCHECKED)
                self._under_way = asyncio.create_task(self._run(sign_in))
                self._under_way.add_done_callback(lambda _: self._turn.release())
                sentence = await asyncio.shield(self._under_way)
        except TimeoutError:
            raise NotSignedIn(_UNCHECKED) from None
        if sentence:
            raise NotSignedIn(sentence)

    async def _run(self, sign_in: AnySignIn) -> str | None:
        if isinstance(sign_in, CodexSignIn):
            return CODEX_UNCHECKED  # nothing renews it yet, and no run may start unchecked
        try:
            folder = tempfile.mkdtemp(prefix="groundly-check-")
            try:
                return await _ask(sign_in, folder, self._limit)
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            return _UNCHECKED

    def stop(self) -> None:
        """No further check starts. Safe to call from a signal handler."""
        self._stopping = True

    async def close(self, until: float) -> None:
        """Let the check under way finish until `until`, a `time.monotonic()` moment, then kill
        it."""
        self.stop()
        if task := self._under_way:
            await asyncio.wait([task], timeout=max(0.0, until - time.monotonic()))
            task.cancel()  # nothing, when it has finished
            await asyncio.gather(task, return_exceptions=True)
