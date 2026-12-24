"""Whether this computer can sandbox. A trial launch decides, never a version number, and it is
repeated while the answer is no, so that a fix counts without a restart."""

import asyncio
import contextlib
import math
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path

from groundly_contracts.sandbox import LaunchRequest, SandboxSupport, platform_support

from groundly_sandbox import bubblewrap, policy
from groundly_sandbox.apart import apart

APPARMOR_SWITCH = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
APPARMOR_PROFILE = Path("/etc/apparmor.d/bwrap-userns-restrict")
_PROFILE_COMMAND = (
    "sudo apt install apparmor-profiles && "
    f"sudo cp /usr/share/apparmor/extra-profiles/bwrap-userns-restrict {APPARMOR_PROFILE.parent}/"
    f" && sudo apparmor_parser -r {APPARMOR_PROFILE}"
)
_TRIAL_SECONDS = 10.0
_POLL = 0.005


def _no(cause: str, command: str | None = None) -> SandboxSupport:
    return SandboxSupport(supported=False, cause=cause[:200], install_command=command)


def explained(line: str) -> SandboxSupport:
    """The cause, and the command that fixes it, for bubblewrap's first error line."""
    if "loopback: Failed RTM_NEWADDR" in line:
        restricted = False
        with contextlib.suppress(OSError):
            restricted = APPARMOR_SWITCH.read_text().strip() == "1"
        if restricted and not APPARMOR_PROFILE.exists():
            return _no(
                "Ubuntu's security settings block bubblewrap until its own profile is loaded",
                _PROFILE_COMMAND,
            )
        if restricted:
            return _no("a security profile on this computer blocks bubblewrap")
    return _no(f"bubblewrap can't start here: {line}")


async def _run_true(folder: Path) -> str | None:
    """Run `/usr/bin/true` as a launch would be run; the line that says why it could not."""
    request = LaunchRequest(argv=["/usr/bin/true"], env={}, read=[], write=[], deny=[])
    work = folder / "work"
    work.mkdir()
    mounts = await apart(partial(bubblewrap.mounts, request, folder), _TRIAL_SECONDS)
    env = policy.environment(request, work)
    bubble = await bubblewrap.start(mounts, request.argv, folder, env, limit=_TRIAL_SECONDS)
    try:
        bubble.listener.close()  # nothing to reach, so nothing serves it
        bubble.answer()
        # Not `wait()`, which also waits for the pipes.
        while bubble.process.returncode is None:
            await asyncio.sleep(_POLL)
        return None if bubble.process.returncode == 0 else "its test program failed"
    finally:
        await bubble.end()


async def trial() -> SandboxSupport:
    """One launch with the policy of every launch, which opens and reaches nothing extra and
    leaves nothing. Every end but a command that exits with 0 is a no."""
    folder = None
    try:
        made = tempfile.mkdtemp(prefix="groundly-run-", dir="/var/tmp")
        folder = Path(os.path.realpath(made))
        # Half a second over, so that the start's own limit answers first, with bubblewrap's line.
        async with asyncio.timeout(_TRIAL_SECONDS + 0.5):
            line = await _run_true(folder)
    except bubblewrap.Failed as exc:
        line = str(exc)
    except TimeoutError:  # an OSError with nothing to say, so it is answered first
        line = f"it did not finish within {_TRIAL_SECONDS:g} seconds"
    except OSError as exc:
        line = exc.strerror or type(exc).__name__  # never its path
    except Exception as exc:  # noqa: BLE001 - a trial that raised would take `/health` with it
        line = type(exc).__name__
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    return SandboxSupport(supported=True, cause=None) if line is None else explained(line)


class Support:
    """What `/health` and a launch are told: the quick check, then the last trial. A yes is
    kept. A request waits `wait` seconds for a repeated trial and then takes the last answer."""

    def __init__(
        self,
        trial: Callable[[], Awaitable[SandboxSupport]] | None,
        *,
        again: float = 5.0,
        wait: float = 0.3,
    ) -> None:
        self._trial = trial
        self._again = again
        self._wait = wait
        self._passed = False
        self._answer = _no("the sandbox has not been tried yet")  # the last one given
        self._ended = -math.inf  # when the last trial did
        self._trying: asyncio.Task[None] | None = None

    async def begin(self) -> None:
        """Try before the first request, so that its answer already knows."""
        quick = platform_support()
        if not quick.supported:
            self._answer = quick
        elif self._trial:
            await self._start(self._trial)

    async def now(self) -> SandboxSupport:
        quick = platform_support()
        if not quick.supported:
            self._answer = quick
            return quick
        if self._trial is None or self._passed:
            return quick
        due = asyncio.get_running_loop().time() - self._ended >= self._again
        if self._trying is None and due:
            self._start(self._trial)
        if self._trying:
            # `wait` cancels nothing, whether it times out or this request is cancelled.
            await asyncio.wait([self._trying], timeout=self._wait)
        return self._answer

    async def close(self) -> None:
        if trying := self._trying:
            trying.cancel()
            await asyncio.wait([trying])

    def _start(self, trial: Callable[[], Awaitable[SandboxSupport]]) -> asyncio.Task[None]:
        async def run() -> None:
            try:
                self._answer = await trial()
                self._passed = self._answer.supported
            finally:
                self._ended = asyncio.get_running_loop().time()
                self._trying = None

        self._trying = asyncio.create_task(run())
        return self._trying
