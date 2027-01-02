"""The sign-in check, with a stand-in `claude` that records what it was given and when it ran.
No test starts the real one."""

import asyncio
import contextlib
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psutil
import pytest
from groundly_bridge.profiles import SignIn
from groundly_bridge.signin import Checks, NotSignedIn
from groundly_contracts.acp import Address, BridgeRunRequest
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import Fake, Recorded, bridge, end, failed_turn, launching, span_rows

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")

SIGNED_OUT = (
    "Claude isn't signed in — run `claude` in a terminal, sign in with /login, then try again"
)
REFUSED = (
    "Claude's sign-in was refused — start the run again; if that fails too, run `claude` in a "
    "terminal and sign in with /login"
)
OTHER_LOGIN = "Agent runs on Linux need a claude.ai sign-in"
UNCHECKED = "Claude's sign-in could not be checked"
EMAIL = "canary-student@example.com"
OK = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": EMAIL})


class StandIn(Recorded):
    """A `claude` that appends its start and end to a record, sleeps and answers as told."""

    def __init__(
        self,
        folder: Path,
        answer: str = OK,
        code: int = 0,
        sleep: float = 0,
        orphan: bool = False,
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "claude"
        self.record = folder / "record.jsonl"
        self.path.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys, time

def note(**entry):
    with open({str(self.record)!r}, "a") as record:
        record.write(json.dumps(entry) + "\\n")

orphan = None
if {orphan!r}:  # in a session of its own, so no kill reaches it, and holding the output
    brief = "import time; time.sleep(60)"
    quiet = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    orphan = subprocess.Popen([sys.executable, "-c", brief], **quiet).pid
config = os.environ["CLAUDE_CONFIG_DIR"]
note(at="start", time=time.monotonic(), pid=os.getpid(), argv=sys.argv[1:],
     env=dict(os.environ), cwd=os.getcwd(), listing=os.listdir(config), orphan=orphan)
time.sleep({sleep})
note(at="end", time=time.monotonic())
print({answer!r}, flush=True)
print({EMAIL!r}, file=sys.stderr)
sys.exit({code})
""")
        self.path.chmod(0o755)
        self.sign_in = SignIn(str(self.path), str(folder / "students-own"))


def folders_left(entries: list[dict]) -> list[str]:
    return [e["env"]["TMPDIR"] for e in entries if os.path.exists(e["env"]["TMPDIR"])]


def check_folders(monkeypatch) -> list[str]:
    """Each folder a check makes, a program that never started included."""
    made: list[str] = []
    real = tempfile.mkdtemp

    def recording(*args, **kwargs) -> str:
        path = real(*args, **kwargs)
        if kwargs.get("prefix") == "groundly-check-":
            made.append(path)
        return path

    monkeypatch.setattr(tempfile, "mkdtemp", recording)
    return made


async def test_what_the_check_gives_the_program(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-canary")
    monkeypatch.setenv("HTTPS_PROXY", "http://canary:1")
    monkeypatch.setenv("GROUNDLY_CANARY", "canary")
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    switches = {
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "DISABLE_AUTOUPDATER": "1",
        "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
    }
    claude = StandIn(tmp_path / "claude")
    async with bridge(launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)) as b:
        assert end(await b.run()).outcome == "completed"
    (given,) = claude.entries()
    env, folder = given["env"], given["env"]["TMPDIR"]
    assert given["argv"] == ["auth", "status"]
    assert Path(folder).name.startswith("groundly-check-")
    assert env["CLAUDE_CONFIG_DIR"] == folder
    assert os.path.realpath(given["cwd"]) == os.path.realpath(folder)
    assert given["listing"] == []
    assert env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == claude.sign_in.folder
    assert switches.items() <= env.items()
    assert "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC" not in env
    allowed = {"HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "PATH", "TMPDIR"}
    allowed |= {"CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR", *switches}
    assert set(env) - allowed <= {"__CF_USER_TEXT_ENCODING"}  # macOS adds it itself


@pytest.mark.parametrize(
    ("answer", "code", "cause"),
    [
        (OK, 0, None),
        (json.dumps({"loggedIn": False, "authMethod": "none"}), 1, SIGNED_OUT),
        (json.dumps({"loggedIn": True, "authMethod": "api_key", "email": EMAIL}), 0, OTHER_LOGIN),
        ("nonsense", 0, UNCHECKED),
        (json.dumps({"email": EMAIL}), 0, UNCHECKED),
        (json.dumps({"loggedIn": True}), 0, UNCHECKED),
        (json.dumps({"loggedIn": "yes", "authMethod": "claude.ai"}), 0, UNCHECKED),
        (json.dumps([True]), 0, UNCHECKED),
        (None, 0, UNCHECKED),
        ("slow", 0, UNCHECKED),
    ],
    ids=[
        "claude.ai",
        "signed-out",
        "other-login",
        "nonsense",
        "no-fields",
        "no-method",
        "not-a-boolean",
        "not-an-object",
        "cannot-start",
        "slow",
    ],
)
async def test_each_answer_ends_or_starts_the_run(tmp_path, monkeypatch, answer, code, cause):
    made = check_folders(monkeypatch)
    slow = answer == "slow"
    claude = StandIn(tmp_path / "claude", OK if slow else answer or "", code, 2 if slow else 0)
    if answer is None:
        claude.path.unlink()
    options = {"checks": Checks(answer=0.5)} if slow else {}
    async with bridge(
        launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in), **options
    ) as b:
        ended = end(await b.run())
        launched = len(b.launched)
    expected = ("completed", None, 1) if cause is None else ("failed", cause, 0)
    assert (ended.outcome, ended.cause, launched) == expected
    assert len(made) == 1 and not os.path.exists(made[0])


async def test_a_check_that_gives_up_leaves_the_next_one_free(tmp_path, monkeypatch):
    made = check_folders(monkeypatch)
    bad = StandIn(tmp_path / "bad", sleep=30, orphan=True)
    good = StandIn(tmp_path / "good")
    checks = Checks(answer=8, limit=0.5)
    try:
        await Checks().check(good.sign_in)  # so that the loop has its own descriptors
        fds = psutil.Process().num_fds()
        asked = time.monotonic()
        with pytest.raises(NotSignedIn, match=UNCHECKED):
            await checks.check(bad.sign_in)
        assert time.monotonic() - asked < 5
        checks._limit = 8  # the next one is not about the limit, and may start slowly
        async with asyncio.timeout(2):
            while psutil.Process().num_fds() > fds:  # our end of its output is let go
                await asyncio.sleep(0.02)
        await checks.check(good.sign_in)
        assert len(made) == 3 and not [folder for folder in made if os.path.exists(folder)]
    finally:
        for started in bad.entries():
            with contextlib.suppress(ProcessLookupError):
                os.kill(started["orphan"], signal.SIGKILL)


@pytest.mark.parametrize(
    ("answer", "cause"), [(OK, None), (OK[: len(OK) // 2], UNCHECKED)], ids=["whole", "half"]
)
async def test_an_answer_is_used_once_the_program_has_exited(tmp_path, answer, cause):
    claude = StandIn(tmp_path / "claude", answer, orphan=True)
    checks = Checks(answer=20, limit=15)
    refused = pytest.raises(NotSignedIn, match=cause) if cause else contextlib.nullcontext()
    try:
        asked = time.monotonic()
        with refused:
            await checks.check(claude.sign_in)
        assert time.monotonic() - asked < 10
    finally:
        for started in claude.entries():
            with contextlib.suppress(ProcessLookupError):
                os.kill(started["orphan"], signal.SIGKILL)


@pytest.mark.parametrize("how", ["stop", "killed", "service-stop"])
async def test_the_folder_is_gone_after_every_outcome(tmp_path, monkeypatch, how):
    # A check that is killed may not have run far enough to record itself.
    made = check_folders(monkeypatch)
    pids: list[int] = []
    real = asyncio.create_subprocess_exec

    async def recording(*args, **kwargs):
        process = await real(*args, **kwargs)
        pids.append(process.pid)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)
    claude = StandIn(tmp_path / "claude", sleep=30 if how == "killed" else 1)
    options = {"checks": Checks(limit=0.5)} if how == "killed" else {}
    async with bridge(
        launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in), **options
    ) as b:
        await b.start()
        if how != "killed":
            await claude.until("start")
        if how == "stop":
            await b.client.post("/runs/1/stop")
            await claude.until("end")
            async with asyncio.timeout(10):
                while os.path.exists(made[0]):
                    await asyncio.sleep(0.02)
        elif how == "killed":
            ended = end(await b.ended())
            assert (ended.outcome, ended.cause) == ("failed", UNCHECKED)
            (pid,) = pids
            assert not psutil.pid_exists(pid)
    assert len(made) == 1 and not os.path.exists(made[0])
    assert bool(claude.entries("end")) == (how != "killed")


async def test_the_email_address_goes_nowhere(tmp_path, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    db = tmp_path / "traces.db"
    other = StandIn(
        tmp_path / "other",
        json.dumps({"loggedIn": True, "authMethod": "api_key", "email": EMAIL}),
    )
    fine = StandIn(tmp_path / "fine")
    one = launching(Fake(tmp_path / "one", id="one", steps=[]), sign_in=fine.sign_in)
    two = launching(Fake(tmp_path / "two", id="two", steps=[]), sign_in=other.sign_in)
    setup_tracing("groundly-bridge", db)
    try:
        async with bridge(one, two) as b:
            events = await b.run(1, "one") + await b.run(2, "two")
    finally:
        shutdown_tracing()
    spans = span_rows(db)
    assert spans and fine.entries() and other.entries()
    printed = capfd.readouterr()  # a child that keeps the service's own stderr writes here
    seen = [e.model_dump_json() for e in events] + spans + [caplog.text, printed.out, printed.err]
    assert not [text for text in seen if EMAIL in text]


async def test_two_runs_check_one_after_the_other(tmp_path):
    claude = StandIn(tmp_path / "claude", sleep=0.5)
    async with bridge(launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)) as b:
        await b.start(1)
        await b.start(2)
        outcomes = [end(await b.ended(run)).outcome for run in (1, 2)]
        launched = len(b.launched)
    assert (outcomes, launched) == (["completed", "completed"], 2)
    starts = [e["time"] for e in claude.entries("start")]
    ends = [e["time"] for e in claude.entries("end")]
    assert len(starts) == len(ends) == 2
    assert ends[0] <= starts[1]


async def test_a_run_shares_the_check_of_a_reading(tmp_path):
    # Two checks in turn would outlast the run's own limit.
    claude = StandIn(tmp_path / "claude", sleep=3)
    fake = launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)
    async with bridge(fake, checks=Checks(answer=5)) as b:
        reading = asyncio.create_task(b.usage())
        await claude.until("start")
        ended = end(await b.run())
        assert (await reading).status_code == 200
    assert ended.outcome == "completed", ended.cause
    assert len(claude.entries("start")) == 1


async def test_only_one_run_shares_the_check_of_a_reading(tmp_path):
    claude = StandIn(tmp_path / "claude", sleep=1)
    checks = Checks()
    reading = asyncio.create_task(checks.check(claude.sign_in, reading=True))
    await claude.until("start")
    await asyncio.gather(reading, checks.check(claude.sign_in), checks.check(claude.sign_in))
    starts = [e["time"] for e in claude.entries("start")]
    ends = [e["time"] for e in claude.entries("end")]
    assert len(starts) == len(ends) == 2
    assert ends[0] <= starts[1]


async def test_a_run_after_a_readings_check_makes_its_own(tmp_path):
    folder = tmp_path / "claude"
    claude = StandIn(folder)
    checks = Checks()
    await checks.check(claude.sign_in, reading=True)
    StandIn(folder, answer=json.dumps({"loggedIn": False}))  # the student signs out
    with pytest.raises(NotSignedIn, match="signed in"):
        await checks.check(claude.sign_in)
    assert len(claude.entries("start")) == 2


async def test_a_run_takes_no_pass_of_another_sign_in(tmp_path):
    one = StandIn(tmp_path / "one", sleep=1)
    two = StandIn(tmp_path / "two", answer=json.dumps({"loggedIn": False}))
    checks = Checks()
    reading = asyncio.create_task(checks.check(one.sign_in, reading=True))
    await one.until("start")
    with pytest.raises(NotSignedIn, match="signed in"):
        await checks.check(two.sign_in)
    await reading


async def test_a_run_checks_again_when_a_readings_check_fails(tmp_path):
    folder = tmp_path / "claude"
    claude = StandIn(folder, answer=json.dumps({"loggedIn": False}), sleep=2)
    async with bridge(launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)) as b:
        reading = asyncio.create_task(b.usage())
        await claude.until("start")
        StandIn(folder)  # the same sign-in, which passes from the next check on
        ended = end(await b.run())
        assert (await reading).status_code == 503
    assert ended.outcome == "completed", ended.cause
    assert len(claude.entries("start")) == 2


async def test_a_stop_during_the_check(tmp_path):
    claude = StandIn(tmp_path / "claude", sleep=2)
    async with bridge(launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)) as b:
        await b.start()
        await claude.until("start")
        asked = time.monotonic()
        await b.client.post("/runs/1/stop")
        ended = end(await b.ended())
        assert time.monotonic() - asked < 0.5
        assert (ended.outcome, ended.cause, b.launched) == ("stopped", None, [])
        assert not claude.entries("end")
        await claude.until("end")


async def test_a_waiting_check_of_a_stopped_run_never_starts(tmp_path):
    claude = StandIn(tmp_path / "claude", sleep=1)
    async with bridge(launching(Fake(tmp_path / "fake", steps=[]), sign_in=claude.sign_in)) as b:
        await b.start(1)
        await claude.until("start")
        await b.start(2)
        await asyncio.sleep(0.1)  # so that it waits for its turn
        await b.client.post("/runs/2/stop")
        assert end(await b.ended(2)).outcome == "stopped"
        assert end(await b.ended(1)).outcome == "completed"
        await asyncio.sleep(0.3)
        assert len(b.launched) == 1
    assert len(claude.entries("start")) == 1


_SERVICE = """
import functools, sys
from groundly_bridge import __main__ as entry
from groundly_bridge.app import create_app
from groundly_bridge.profiles import CodexSignIn, Launch, Profile, SignIn

def profile(id, sign_in):
    launch = Launch((sys.executable,), {{}}, (), (), sign_in=sign_in)
    return Profile(id, id, True, {{}}, lambda path: launch)

checked = SignIn({claude!r}, {folder!r})
renewed = {renewed!r}
entry.create_app = functools.partial(
    create_app,
    profiles=[
        profile("checked", checked),
        profile("plain", None),
        profile("renewed", renewed and CodexSignIn(*renewed)),
    ],
)
entry.main()
"""


@contextlib.asynccontextmanager
async def service(
    tmp_path: Path, claude: StandIn, renewed: tuple | None = None, *, hanging_launch: bool = False
):
    """The bridge as its own process, with a sandbox service that is out of reach, or with
    `hanging_launch` reached and silent. Gives its client, a run's request for an agent and a
    stop, which returns the exit code and how long it took."""
    script = tmp_path / "service.py"
    script.write_text(
        _SERVICE.format(claude=claude.sign_in.claude, folder=claude.sign_in.folder, renewed=renewed)
    )
    env = {**os.environ, "GROUNDLY_HOME": str(tmp_path / "home"), "GROUNDLY_BRIDGE_TOKEN": "b"}
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    sandbox_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    if not hanging_launch:
        listener.close()  # that address leads nowhere; no launch gets that far
    process = subprocess.Popen(  # noqa: ASYNC220 - started before anything waits on it
        [sys.executable, str(script)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )

    def request(run_id: int, agent: str) -> dict:
        return BridgeRunRequest(
            run_id=run_id,
            agent=agent,
            skill="groundly-questions",
            prompt="do it",
            tools=[],
            core=Address(url="http://127.0.0.1:1/mcp", token="t"),
            sandbox=Address(url=sandbox_url, token="s"),
            deny=[],
        ).model_dump()

    try:
        assert process.stdin and process.stdout
        port = int(await asyncio.to_thread(process.stdout.readline))
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            headers={"Authorization": "Bearer b"},
            trust_env=False,
            timeout=30,
        ) as client:

            async def stop() -> tuple[int, float]:
                stopped = time.monotonic()
                process.stdin.close()
                code = await asyncio.to_thread(process.wait, 15)
                return code, time.monotonic() - stopped

            yield client, request, stop
    finally:
        listener.close()
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.parametrize(
    ("sleep", "hanging_launch"),
    [(3, False), (30, False), (30, True)],
    ids=["finishes", "killed", "beside-a-hanging-launch"],
)
async def test_the_check_finishes_when_the_service_stops(tmp_path, sleep, hanging_launch):
    claude = StandIn(tmp_path / "claude", sleep=sleep)
    async with service(tmp_path, claude, hanging_launch=hanging_launch) as (client, request, stop):
        if hanging_launch:
            r = await client.post("/runs", json=request(2, "plain"))
            assert r.status_code == 202, r.text
            await asyncio.sleep(0.5)
        r = await client.post("/runs", json=request(1, "checked"))
        assert r.status_code == 202, r.text
        (given,) = await claude.until("start")
        held = asyncio.create_task(client.get("/runs/1/events"))
        await asyncio.sleep(0.2)
        assert not held.done()
        code, took = await stop()
        await asyncio.gather(held, return_exceptions=True)
    # A clean end: the lifeline's own kill at 5 s would end with 1 and leave the folder.
    assert (code, took < 5) == (0, True), took
    assert not folders_left([given])
    assert not psutil.pid_exists(given["pid"])
    assert bool(claude.entries("end")) == (sleep == 3)


@pytest.mark.parametrize(
    "script",
    [
        {"mode_error": {"code": -32000}},
        {"prompt_error": {"code": -32000}},
        {"steps": [failed_turn(-32000), {"sleep": 30}]},
    ],
    ids=["mode", "prompt", "turn"],
)
async def test_a_refused_sign_in_after_a_check(tmp_path, script):
    fake = launching(
        Fake(tmp_path / "fake", **script), sign_in=StandIn(tmp_path / "claude").sign_in
    )
    async with bridge(fake) as b:
        ended = end(await b.run())
    assert (ended.outcome, ended.cause) == ("failed", REFUSED)


async def test_a_reading_checks_the_sign_in_first(tmp_path):
    claude = StandIn(tmp_path / "claude", answer=json.dumps({"loggedIn": False}))
    async with bridge(launching(Fake(tmp_path / "fake"), sign_in=claude.sign_in)) as b:
        r = await b.options()
        assert b.launched == []
    assert (r.status_code, r.json()) == (503, {"detail": SIGNED_OUT})
    assert len(claude.entries()) == 1
