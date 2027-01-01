"""The sign-in check before a launch, outside the sandbox: `claude auth status`, or Codex's own
server. It is also how an expired login gets renewed.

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
from groundly_bridge.codex import exited, renew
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
            await exited(process)
        # Our end of its output, which a process of another group may still hold.
        process._transport.close()  # pyrefly: ignore[missing-attribute]
    return _verdict(bytes(answer))


class Checks:
    """One check at a time for each kind of sign-in, so that a slow one holds up no other kind.
    A caller with the sign-in that is being checked takes that check's verdict. A started one is never cut short by the run that asked for it: a renewal cut off can sign
    the student out everywhere."""

    def __init__(self, *, answer: float = 20.0, limit: float = 90.0) -> None:
        self._answer = answer  # how long a run waits, its turn included
        self._limit = limit  # how long a `claude` process may run; Codex's sign-in has its own
        # The last check started of each kind, and what it checks.
        self._checking: dict[type, tuple[AnySignIn, asyncio.Task[str | None]]] = {}
        self._stopping = False

    async def check(self, sign_in: AnySignIn) -> None:
        """Raise `NotSignedIn` unless the student's login is one a run may use. Cancelling a
        waiting check keeps it from starting; a started one goes on."""
        unchecked = CODEX_UNCHECKED if isinstance(sign_in, CodexSignIn) else _UNCHECKED
        try:
            async with asyncio.timeout(self._answer):
                sentence = await asyncio.shield(await self._check_of(sign_in, unchecked))
        except TimeoutError:
            raise NotSignedIn(unchecked) from None
        if sentence:
            raise NotSignedIn(sentence)

    async def _check_of(self, sign_in: AnySignIn, unchecked: str) -> asyncio.Task[str | None]:
        """The check under way of an equal sign-in, or a new one once its kind is free."""
        while not self._stopping:
            checked, task = self._checking.get(type(sign_in), (None, None))
            if task is None or task.done():
                task = asyncio.create_task(self._run(sign_in))
                self._checking[type(sign_in)] = (sign_in, task)
                return task
            if checked == sign_in:
                return task
            await asyncio.wait([task])  # cancelling the wait leaves the check
        raise NotSignedIn(unchecked)

    async def _run(self, sign_in: AnySignIn) -> str | None:
        try:
            folder = tempfile.mkdtemp(prefix="groundly-check-")
            try:
                if isinstance(sign_in, CodexSignIn):
                    return await renew(sign_in, folder)
                return await _ask(sign_in, folder, self._limit)
            finally:
                shutil.rmtree(folder, ignore_errors=True)  # a link goes, never its target
        except OSError:
            return CODEX_UNCHECKED if isinstance(sign_in, CodexSignIn) else _UNCHECKED

    def stop(self) -> None:
        """No further check starts. Safe to call from a signal handler."""
        self._stopping = True

    async def close(self, until: float) -> None:
        """Let the checks under way finish until `until`, a `time.monotonic()` moment, then kill
        them."""
        self.stop()
        if tasks := {task for _, task in self._checking.values() if not task.done()}:
            await asyncio.wait(tasks, timeout=max(0.0, until - time.monotonic()))
            for task in tasks:
                task.cancel()  # nothing, when it has finished
            await asyncio.gather(*tasks, return_exceptions=True)
