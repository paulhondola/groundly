"""Whether this computer can sandbox: the trial, its causes and when it repeats. The trial is a
fake on every platform; the two marked tests run the real one."""

import asyncio
import errno
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from groundly_contracts.sandbox import SandboxSupport
from groundly_sandbox import bubblewrap, support
from groundly_sandbox.support import Support, explained

from tests.sandbox.linux import nothing_left, run_folders
from tests.sandbox.service import body, sandbox

linux = pytest.mark.skipif(sys.platform != "linux", reason="bubblewrap is Linux only")

YES = SandboxSupport(supported=True, cause=None)
NO = SandboxSupport(supported=False, cause="bubblewrap can't start here: boom")
MISSING = SandboxSupport(
    supported=False,
    cause="agent runs need bubblewrap, which isn't installed",
    install_command="sudo apt install bubblewrap",
)
LOOPBACK = "loopback: Failed RTM_NEWADDR: Operation not permitted"
PROFILE_COMMAND = (
    "sudo apt install apparmor-profiles && "
    "sudo cp /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/ && "
    "sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict"
)


@pytest.fixture
def quick(monkeypatch):
    """The quick check's answer, which a test may change."""
    answer = [YES]
    monkeypatch.setattr(support, "platform_support", lambda: answer[0])
    return answer


class Trial:
    def __init__(self, *answers: SandboxSupport, held: bool = False) -> None:
        self.answers = list(answers)
        self.calls = self.cancelled = 0
        self.go = asyncio.Event()
        if not held:
            self.go.set()

    async def __call__(self) -> SandboxSupport:
        self.calls += 1
        try:
            await self.go.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.mark.parametrize(
    "line, switch, profile, cause, command",
    [
        (
            LOOPBACK,
            "1\n",
            False,
            "Ubuntu's security settings block bubblewrap until its own profile is loaded",
            PROFILE_COMMAND,
        ),
        (LOOPBACK, "1\n", True, "a security profile on this computer blocks bubblewrap", None),
        (LOOPBACK, "0\n", False, f"bubblewrap can't start here: {LOOPBACK}", None),
        (LOOPBACK, None, False, f"bubblewrap can't start here: {LOOPBACK}", None),
        ("boom", "1\n", False, "bubblewrap can't start here: boom", None),
        (
            "it did not start within 10 seconds",
            "1\n",
            False,
            "bubblewrap can't start here: it did not start within 10 seconds",
            None,
        ),
        ("x" * 300, "0\n", False, ("bubblewrap can't start here: " + "x" * 300)[:200], None),
    ],
)
def test_each_line_is_explained(tmp_path, monkeypatch, line, switch, profile, cause, command):
    restrict, loaded = tmp_path / "restrict", tmp_path / "bwrap-userns-restrict"
    if switch:
        restrict.write_text(switch)
    if profile:
        loaded.touch()
    monkeypatch.setattr(support, "APPARMOR_SWITCH", restrict)
    monkeypatch.setattr(support, "APPARMOR_PROFILE", loaded)

    assert explained(line) == SandboxSupport(supported=False, cause=cause, install_command=command)


class FakeBubble:
    """A finished start: the command then exits with `code`."""

    def __init__(self, folder: Path, code: int, done: list[str]) -> None:
        self.folder, self.done = folder, done
        self.process = SimpleNamespace(returncode=code)
        self.listener = SimpleNamespace(close=lambda: done.append("listener closed"))

    def answer(self) -> None:
        self.done.append("answered")

    async def end(self) -> None:
        self.done.append("ended")


def fake_start(monkeypatch, outcome) -> list[str]:
    """`bubblewrap.start` raises `outcome`, or starts a command that exits with it."""
    done: list[str] = []

    async def start(mounts, argv, folder, env, limit=10.0):
        assert argv == ["/usr/bin/true"]
        done.append(str(folder))
        if isinstance(outcome, Exception):
            raise outcome
        return FakeBubble(folder, outcome, done)

    monkeypatch.setattr(bubblewrap, "start", start)
    monkeypatch.setattr(bubblewrap, "mounts", lambda request, folder, note=None: [])
    return done


async def test_a_trial_that_exits_with_0_says_yes_and_leaves_no_folder(monkeypatch):
    done = fake_start(monkeypatch, 0)
    assert await support.trial() == YES
    assert done[1:] == ["listener closed", "answered", "ended"]
    assert not Path(done[0]).exists()


@pytest.mark.parametrize(
    "outcome, line",
    [
        (bubblewrap.Failed("No space left on device"), "No space left on device"),
        (bubblewrap.Failed("it ended without a message"), "it ended without a message"),
        (1, "its test program failed"),
        (TimeoutError(), "it did not finish within 10 seconds"),
        (RuntimeError("/a/path"), "RuntimeError"),
    ],
)
async def test_a_trial_that_fails_is_a_no_with_its_line(monkeypatch, outcome, line):
    done = fake_start(monkeypatch, outcome)
    assert await support.trial() == SandboxSupport(
        supported=False, cause=f"bubblewrap can't start here: {line}"
    )
    assert not Path(done[0]).exists()


async def test_the_whole_trial_has_one_limit(monkeypatch):
    async def start(mounts, argv, folder, env, limit=10.0):
        await asyncio.sleep(60)

    monkeypatch.setattr(bubblewrap, "start", start)
    monkeypatch.setattr(bubblewrap, "mounts", lambda request, folder, note=None: [])
    monkeypatch.setattr(support, "_TRIAL_SECONDS", 0.1)
    async with asyncio.timeout(2):
        answer = await support.trial()
    assert answer.cause == "bubblewrap can't start here: it did not finish within 0.1 seconds"


async def test_a_full_temporary_folder_is_named_without_its_path(monkeypatch):
    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", "/var/tmp/groundly-run-x")

    monkeypatch.setattr(tempfile, "mkdtemp", full)
    answer = await support.trial()
    assert answer.cause == "bubblewrap can't start here: No space left on device"


async def test_a_failing_trial_does_not_stop_the_service_from_starting(monkeypatch, quick):
    fake_start(monkeypatch, bubblewrap.Failed("boom"))
    monkeypatch.setattr(sys, "platform", "linux")
    async with sandbox() as client:
        health = (await client.get("/health")).json()
    assert health["support"] == NO.model_dump()


async def test_a_yes_is_not_tried_again(quick):
    trial = Trial(YES)
    found = Support(trial, again=0)
    await found.begin()
    assert [await found.now(), await found.now()] == [YES, YES]
    assert trial.calls == 1


async def test_a_no_is_tried_again_only_after_a_while(quick):
    trial = Trial(NO, YES)
    found = Support(trial, again=0.2)
    await found.begin()
    assert await found.now() == NO
    assert trial.calls == 1
    await asyncio.sleep(0.25)
    assert await found.now() == YES
    assert trial.calls == 2


async def test_two_requests_at_once_start_one_trial(quick):
    trial = Trial(NO, YES)
    found = Support(trial, again=0)
    await found.begin()
    assert await asyncio.gather(found.now(), found.now()) == [YES, YES]
    assert trial.calls == 2


async def test_a_slow_trial_answers_with_the_last_cause(quick):
    trial = Trial(NO, YES)
    found = Support(trial, again=0)
    await found.begin()
    trial.go.clear()
    async with asyncio.timeout(0.4):
        assert await found.now() == NO
    trial.go.set()
    assert await found.now() == YES


async def test_installing_bubblewrap_counts_without_a_restart(quick):
    quick[0] = MISSING
    trial = Trial(YES, held=True)
    found = Support(trial, again=5, wait=0.05)
    await found.begin()
    assert await found.now() == MISSING
    assert trial.calls == 0

    quick[0] = YES
    assert await found.now() == MISSING  # no trial has said yes yet
    trial.go.set()
    assert await found.now() == YES
    assert trial.calls == 1

    quick[0] = MISSING
    assert await found.now() == MISSING  # the quick check is asked each time


async def test_a_cancelled_request_does_not_cancel_the_trial(quick):
    trial = Trial(NO, YES)
    found = Support(trial, again=0)
    await found.begin()
    trial.go.clear()
    asking = asyncio.create_task(found.now())
    await asyncio.sleep(0.05)
    asking.cancel()
    await asyncio.wait([asking])
    trial.go.set()
    assert await found.now() == YES
    assert trial.cancelled == 0


async def test_closing_cancels_the_trial_under_way(quick):
    trial = Trial(NO, YES)
    found = Support(trial, again=0, wait=0.05)
    await found.begin()
    trial.go.clear()
    await found.now()
    async with asyncio.timeout(1):
        await found.close()
    assert trial.cancelled == 1


async def test_without_a_trial_the_quick_check_is_the_answer(quick):
    found = Support(None)
    await found.begin()
    assert await found.now() == YES
    quick[0] = MISSING
    assert await found.now() == MISSING


@pytest.mark.slow
@linux
async def test_the_trial_leaves_nothing():
    before = run_folders()
    assert await support.trial() == YES
    assert run_folders() == before
    nothing_left()


@pytest.mark.slow
@linux
async def test_a_failing_trial_is_the_answer_of_health_and_of_a_launch(tmp_path, monkeypatch):
    broken = tmp_path / "bwrap"
    broken.write_text("#!/bin/sh\necho 'bwrap: boom' >&2\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setattr(bubblewrap, "BWRAP", str(broken))
    before = run_folders()
    async with sandbox() as client:
        assert (await client.get("/health")).json()["support"] == NO.model_dump()
        r = await client.post("/sandboxes", json=body(["/usr/bin/true"]))
    assert (r.status_code, r.json()) == (503, {"detail": NO.cause})
    assert run_folders() == before
