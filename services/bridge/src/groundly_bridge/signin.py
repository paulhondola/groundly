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
    output, answer = process.stdout, bytearray()

    async def read() -> None:
        while chunk := await output.read(4096):
            answer.extend(chunk[: _MAX_ANSWER - len(answer)])

    reader = asyncio.create_task(read())
    try:
        async with asyncio.timeout(limit):
            await exited(process)
            # What it started may hold the output open, so its end is not waited for long.
            await asyncio.wait([reader], timeout=1)
    except TimeoutError:
        return _UNCHECKED
    finally:
        reader.cancel()
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            await exited(process)
        # Our end of its output, which a process of another group may still hold.
        process._transport.close()  # pyrefly: ignore[missing-attribute]
    return _verdict(bytes(answer))


class Checks:
    """One check at a time for each kind of sign-in, so that a slow one holds up no other kind.
    A started one is never cut short by the run that asked for it: a renewal cut off can sign
    the student out everywhere."""

    def __init__(self, *, answer: float = 20.0, limit: float = 90.0) -> None:
        self._answer = answer  # how long a run waits, its turn included
        self._limit = limit  # how long a `claude` process may run; Codex's sign-in has its own
        self._turns = {SignIn: asyncio.Lock(), CodexSignIn: asyncio.Lock()}
        self._under_way: set[asyncio.Task[str | None]] = set()
        # The last check of each kind that a reading started, and what it checks.
        self._readings: dict[type, tuple[AnySignIn, asyncio.Task[str | None]]] = {}
        self._stopping = False

    async def check(self, sign_in: AnySignIn, *, reading: bool = False) -> None:
        """Raise `NotSignedIn` unless the student's login is one a run may use. Cancelling a
        waiting check keeps it from starting; a started one goes on.

        One run takes a pass from a check that a reading has under way for an equal sign-in."""
        unchecked = CODEX_UNCHECKED if isinstance(sign_in, CodexSignIn) else _UNCHECKED
        turn = self._turns[type(sign_in)]
        try:
            async with asyncio.timeout(self._answer):
                if not reading and await self._passed_for_a_reading(sign_in):
                    return
                await turn.acquire()
                if self._stopping:
                    turn.release()
                    raise NotSignedIn(unchecked)
                task = asyncio.create_task(self._run(sign_in))
                self._under_way.add(task)
                if reading:
                    self._readings[type(sign_in)] = (sign_in, task)
                task.add_done_callback(self._under_way.discard)
                task.add_done_callback(lambda _: turn.release())
                sentence = await asyncio.shield(task)
        except TimeoutError:
            raise NotSignedIn(unchecked) from None
        if sentence:
            raise NotSignedIn(sentence)

    async def _passed_for_a_reading(self, sign_in: AnySignIn) -> bool:
        """Take the check a reading has under way of an equal sign-in, wait for it, and say
        whether it passed. It is taken by one caller only, so two runs never share a check. Any
        other end of it leaves the caller to make its own."""
        checked, task = self._readings.get(type(sign_in), (None, None))
        if task is None or task.done() or checked != sign_in:
            return False
        del self._readings[type(sign_in)]  # no await since the look
        await asyncio.wait([task])  # cancelling the wait leaves the check
        passed = not task.cancelled() and not task.exception() and task.result() is None
        return passed and not self._stopping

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
        if tasks := set(self._under_way):
            await asyncio.wait(tasks, timeout=max(0.0, until - time.monotonic()))
            for task in tasks:
                task.cancel()  # nothing, when it has finished
            await asyncio.gather(*tasks, return_exceptions=True)
