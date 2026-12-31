"""Codex's sign-in renewal, with a stand-in for `codex app-server` that records what it was given.
No test starts the real one."""

# `home` is a fixture of the Codex tests, named again by each test that takes it.
# ruff: noqa: F811

import asyncio
import contextlib
import dataclasses
import json
import logging
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

import psutil
import pytest
from groundly_bridge import codex
from groundly_bridge.profiles import CodexSignIn
from groundly_bridge.signin import Checks, NotSignedIn
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import Fake, bridge, end
from tests.bridge.test_codex import fake, home, install, sign_in_at  # noqa: F401
from tests.bridge.test_signin import StandIn, check_folders, checked, folders_left, service

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")

EMAIL = "canary-student@example.com"


def account(kind: str | None) -> dict:
    found = None if kind is None else {"type": kind, "email": EMAIL}
    return {"id": 2, "result": {"account": found, "requiresOpenaiAuth": True}}


def method(name: str | None) -> dict:
    return {"id": 3, "result": {"authMethod": name, "authToken": None}}


ERROR = {"id": 2, "error": {"code": -32603, "message": f"no network for {EMAIL}"}}
CHATGPT = (account("chatgpt"), method("chatgpt"))


class Server:
    """A `codex app-server` that records its start and the lines it reads, then answers."""

    def __init__(
        self,
        folder: Path,
        *answers: dict,
        raw: str = "",
        early: bool = False,
        sleep: float = 0,
        hang: bool = False,
        work: float = 0,
        linger: float = 0,
        orphan: bool = False,
        touch: dict[str, str] | None = None,
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.record = folder / "record.jsonl"
        self.file = sign_in_at(folder / "students-own", "model = 'x'\n")
        self.settings = folder / "codex.toml"
        self.settings.write_text("")
        out = raw or "".join(json.dumps(a) + "\n" for a in answers or CHATGPT)
        script = folder / "app-server.py"
        script.write_text(f"""
import json, os, signal, subprocess, sys, time

def note(**entry):
    with open({str(self.record)!r}, "a") as record:
        record.write(json.dumps(entry) + "\\n")

child = None
if {hang!r}:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
silent = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ignore = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", ignore], **silent)
orphan = None
if {orphan!r}:  # in a group of its own, so no kill reaches it, and holding the output
    brief = "import time; time.sleep(60)"
    quiet = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    orphan = subprocess.Popen([sys.executable, "-c", brief], **quiet).pid
folder = os.getcwd()
links = {{n: os.readlink(n) if os.path.islink(n) else None for n in os.listdir()}}
note(at="start", pid=os.getpid(), child=child.pid, argv=sys.argv[1:], env=dict(os.environ),
     cwd=folder, links=links, orphan=orphan)
if {early!r}:
    sys.exit(3)
if {hang!r}:
    time.sleep(60)
for _ in range(4):
    note(at="line", line=json.loads(sys.stdin.readline()))
time.sleep({sleep!r})
for path, text in {touch or {}!r}.items():
    open(path, "w").write(text)
print({EMAIL!r}, file=sys.stderr, flush=True)
sys.stdout.write({out!r})
sys.stdout.flush()
time.sleep({work!r})
for line in sys.stdin:
    note(at="line", line=json.loads(line))
time.sleep({linger!r})
note(at="end")
""")
        self.sign_in = CodexSignIn(
            (sys.executable, str(script)), str(self.file), str(self.settings)
        )

    def entries(self, at: str = "start") -> list[dict]:
        if not self.record.exists():
            return []
        lines = self.record.read_text().splitlines()
        return [e for line in lines if (e := json.loads(line))["at"] == at]

    async def until(self, at: str = "start") -> list[dict]:
        async with asyncio.timeout(15):
            while not (found := self.entries(at)):
                await asyncio.sleep(0.02)
        return found


def renewing(found: Fake, server: Server, **change) -> Fake:
    """The same agent, with Codex's renewal before its launch."""
    launch = dataclasses.replace(found.profile.resolve(""), sign_in=server.sign_in, **change)
    found.profile = dataclasses.replace(found.profile, resolve=lambda path: launch)
    return found


def alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def gone(started: dict) -> None:
    """The process and its child, killed or ended, and the check's folder."""
    async with asyncio.timeout(5):
        while alive(started["pid"]) or alive(started["child"]):
            await asyncio.sleep(0.02)
    assert not os.path.exists(started["env"]["TMPDIR"])


async def test_what_the_renewal_gives_the_program(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/canary")
    monkeypatch.setenv("CODEX_CONFIG", "/canary")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-canary")
    server = Server(tmp_path / "codex")
    sign_in = dataclasses.replace(server.sign_in, env={"STAND_IN": "1"})
    await Checks().check(sign_in)
    (given,) = server.entries()
    env, folder = given["env"], given["env"]["TMPDIR"]
    assert given["argv"] == ["app-server"]
    assert Path(folder).name.startswith("groundly-check-")
    assert env["HOME"] == env["CODEX_HOME"] == folder
    assert os.path.realpath(given["cwd"]) == os.path.realpath(folder)
    assert given["links"] == {"auth.json": str(server.file), "config.toml": str(server.settings)}
    assert env["STAND_IN"] == "1"
    allowed = {"HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "PATH", "TMPDIR"}
    allowed |= {"CODEX_HOME", "STAND_IN"}
    assert set(env) - allowed <= {"__CF_USER_TEXT_ENCODING"}  # macOS adds it itself
    assert [e["line"] for e in server.entries("line")] == [
        {
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "groundly-bridge", "version": "2.0.0"}},
        },
        {"method": "initialized"},
        {"id": 2, "method": "account/read", "params": {"refreshToken": False}},
        {
            "id": 3,
            "method": "getAuthStatus",
            "params": {"includeToken": False, "refreshToken": False},
        },
    ]
    assert server.entries("end")  # its input was closed, and it ended by itself
    # Removing the folder removes the links, not what they lead to.
    assert server.file.read_text() == "invented"
    assert server.settings.exists()


ANSWERS = {
    "chatgpt": ({}, None),
    "signed-out": ({"answers": (account(None), method(None))}, codex.SIGNED_OUT),
    "refused": ({"answers": (account(None), method("chatgpt"))}, codex.REFUSED),
    "api-key": ({"answers": (account("apiKey"), method("apikey"))}, codex.OTHER_LOGIN),
    "out-of-reach": ({"answers": (ERROR, method("chatgpt"))}, codex.UNCHECKED),
    "status-error": ({"answers": (account(None), {"id": 3, "error": {}})}, codex.UNCHECKED),
    "no-fields": ({"answers": ({"id": 2, "result": {}}, method(None))}, codex.UNCHECKED),
    "nonsense": ({"raw": "nonsense\n"}, codex.UNCHECKED),
    "not-an-object": ({"raw": "[2]\n"}, codex.UNCHECKED),
    "too-much": ({"raw": ('{"method": "n"}' + " " * 1000 + "\n") * 2100}, codex.UNCHECKED),
    "early-exit": ({"early": True}, codex.UNCHECKED),
}


@pytest.mark.parametrize("name", ANSWERS)
async def test_each_answer_ends_or_starts_the_run(tmp_path, monkeypatch, name):
    script, cause = ANSWERS[name]
    made = check_folders(monkeypatch)
    server = Server(tmp_path / "codex", *script.pop("answers", ()), **script) if script else None
    server = server or Server(tmp_path / "codex")
    async with bridge(renewing(fake(tmp_path / "fake", steps=[]), server)) as b:
        ended = end(await b.run())
        launched = len(b.launched)
    expected = ("completed", None, 1) if cause is None else ("failed", cause, 0)
    assert (ended.outcome, ended.cause, launched) == expected
    assert len(made) == 1 and not os.path.exists(made[0])


async def test_a_missing_file_starts_no_program(tmp_path):
    server = Server(tmp_path / "codex")
    server.file.unlink()
    async with bridge(renewing(fake(tmp_path / "fake", steps=[]), server)) as b:
        ended = end(await b.run())
        assert b.launched == []
    assert (ended.cause, server.entries()) == (codex.SIGNED_OUT, [])


async def test_the_renewal_ends_at_its_limit(tmp_path, monkeypatch):
    assert CodexSignIn((), "", "").limit == 20
    made = check_folders(monkeypatch)
    server = Server(tmp_path / "codex", hang=True)
    sign_in = dataclasses.replace(server.sign_in, limit=0.5)
    asked = time.monotonic()
    with pytest.raises(NotSignedIn) as refused:
        await Checks().check(sign_in)
    assert str(refused.value) == codex.UNCHECKED
    assert time.monotonic() - asked < 5
    (given,) = server.entries()
    await gone(given)
    assert len(made) == 1 and not os.path.exists(made[0])


def orphans_ended(*servers: Server) -> None:
    for server in servers:
        for started in server.entries():
            if started["orphan"]:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(started["orphan"], signal.SIGKILL)


TOO_MUCH = ('{"method": "n"}' + " " * 1000 + "\n") * 4000
STUCK = {
    "too-much-output": {"raw": TOO_MUCH},
    "unreadable-line-and-output-held": {"raw": "nonsense\n", "orphan": True},
}


@pytest.mark.parametrize("name", STUCK)
async def test_a_check_that_gives_up_leaves_the_next_one_free(tmp_path, monkeypatch, name):
    made = check_folders(monkeypatch)
    bad = Server(tmp_path / "bad", **STUCK[name])
    good = Server(tmp_path / "good")
    checks = Checks(answer=8)
    try:
        with pytest.raises(NotSignedIn):
            await checks.check(dataclasses.replace(bad.sign_in, limit=5))
        await checks.check(good.sign_in)
        assert len(made) == 2 and not [folder for folder in made if os.path.exists(folder)]
    finally:
        orphans_ended(bad)


async def test_a_good_answer_counts_while_the_output_is_held_open(tmp_path):
    server = Server(tmp_path / "codex", orphan=True)
    checks = Checks()
    try:
        await Checks().check(Server(tmp_path / "first").sign_in)  # so that the loop has its own
        fds = psutil.Process().num_fds()
        asked = time.monotonic()
        await checks.check(server.sign_in)
        assert time.monotonic() - asked < 3
        async with asyncio.timeout(2):
            while psutil.Process().num_fds() > fds:  # our ends of its pipes are let go
                await asyncio.sleep(0.02)
    finally:
        orphans_ended(server)


# How long each sign-in check takes, in the order they are started. The first takes longer, so
# that a stop which waits only for the last one started would cut it off.
UNDER_WAY = {
    "codex": [("renewed", 3)],
    "claude-first": [("checked", 3), ("renewed", 1)],
    "codex-first": [("renewed", 3), ("checked", 1)],
}


@pytest.mark.parametrize("name", UNDER_WAY)
async def test_a_started_renewal_finishes_when_the_service_stops(tmp_path, name):
    seconds = dict(UNDER_WAY[name])
    claude = StandIn(tmp_path / "claude", sleep=seconds.get("checked", 0))
    server = Server(tmp_path / "codex", sleep=seconds["renewed"])
    renewed = (server.sign_in.argv, server.sign_in.file, server.sign_in.settings)
    async with service(tmp_path, claude, renewed) as (client, request, stop):
        for run_id, (agent, _) in enumerate(UNDER_WAY[name], 1):
            r = await client.post("/runs", json=request(run_id, agent))
            assert r.status_code == 202, r.text
            await (claude if agent == "checked" else server).until()
        code, took = await stop()
    assert (code, took < 5) == (0, True), took
    (given,) = server.entries()
    assert server.entries("end")
    await gone(given)
    if "checked" in seconds:
        assert claude.entries("end")
        assert not folders_left(claude.entries())


@pytest.mark.parametrize("limit", [20, 2], ids=["grace", "limit"])
async def test_a_server_that_lingers_after_a_good_answer_is_ended(tmp_path, limit):
    server = Server(tmp_path / "codex", linger=60)
    asked = time.monotonic()
    await Checks().check(dataclasses.replace(server.sign_in, limit=limit))
    assert time.monotonic() - asked < min(limit, codex._EXIT_GRACE) + 2
    (given,) = server.entries()
    await gone(given)


async def test_a_server_with_work_left_after_answering_may_finish_it(tmp_path):
    server = Server(tmp_path / "codex", work=2)
    await Checks().check(server.sign_in)
    assert server.entries("end")


@pytest.mark.parametrize("how", ["good", "error", "service-stop"])
async def test_nothing_is_left_after_every_outcome(tmp_path, how):
    answers = (ERROR, method("chatgpt")) if how == "error" else ()
    server = Server(tmp_path / "codex", *answers, sleep=1 if how == "service-stop" else 0)
    async with bridge(renewing(fake(tmp_path / "fake", steps=[]), server)) as b:
        await b.start()
        (given,) = await server.until()
        if how != "service-stop":
            await b.ended()
    await gone(given)


async def test_the_email_address_goes_nowhere(tmp_path, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    db = tmp_path / "traces.db"
    fine = Server(tmp_path / "fine")
    other = Server(tmp_path / "other", account("apiKey"), method("apikey"))
    failed = Server(tmp_path / "failed", ERROR, method("chatgpt"))
    fakes = [
        renewing(fake(tmp_path / f"agent-{name}", id=name, steps=[]), server)
        for name, server in (("one", fine), ("two", other), ("three", failed))
    ]
    setup_tracing("groundly-bridge", db)
    try:
        async with bridge(*fakes) as b:
            events = [e for n, f in enumerate(fakes, 1) for e in await b.run(n, f.profile.id)]
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        spans = [
            str(row)
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            for row in conn.execute(f'SELECT * FROM "{table}"')
        ]
    assert spans and fine.entries() and other.entries() and failed.entries()
    printed = capfd.readouterr()  # a child that keeps the service's own stderr writes here
    seen = [e.model_dump_json() for e in events] + spans + [caplog.text, printed.out, printed.err]
    assert not [text for text in seen if EMAIL in text]


async def test_a_reading_renews_first(tmp_path):
    server = Server(tmp_path / "codex", account(None), method(None))
    async with bridge(renewing(fake(tmp_path / "fake"), server)) as b:
        r = await b.options()
        assert b.launched == []
    assert (r.status_code, r.json()) == (503, {"detail": codex.SIGNED_OUT})
    assert len(server.entries()) == 1


ADAPTER_UNTESTED = "Groundly was tested with codex-acp 2.18.0, and another version is installed"
CODEX_UNTESTED = (
    "Groundly was tested with Codex 0.180.0 inside codex-acp, and another version is installed"
)
AGAIN = f" — run `{codex.INSTALL}`"
CHANGES = {
    "adapter": ("", ADAPTER_UNTESTED + AGAIN),
    "codex": ("node_modules/@openai/codex", CODEX_UNTESTED + AGAIN),
    "nothing": (None, None),
}


@pytest.mark.parametrize("what", ["run", "reading"])
@pytest.mark.parametrize("name", CHANGES)
async def test_an_install_that_changes_during_the_renewal_starts_nothing(
    tmp_path, home, name, what
):
    where, cause = CHANGES[name]
    path = install(home / "p")
    sign_in_at(home / ".codex")
    resolved = codex.codex_profile(platform="darwin").resolve(path)
    package = home / "p/lib/node_modules/@agentclientprotocol/codex-acp"
    touch = {} if where is None else {str(package / where / "package.json"): '{"version": "9"}'}
    server = Server(tmp_path / "codex", touch=touch)
    agent = renewing(fake(tmp_path / "fake", steps=[]), server, recheck=resolved.recheck)
    async with bridge(agent) as b:
        if what == "run":
            ended = end(await b.run())
            got = (ended.outcome, ended.cause)
            expected = ("completed", None) if cause is None else ("failed", cause)
        else:
            r = await b.options()
            got = (r.status_code, r.json().get("detail"))
            expected = (200, None) if cause is None else (502, cause)
        assert len(b.launched) == (cause is None)
    assert got == expected


async def test_a_slow_check_of_claude_does_not_hold_up_codex(tmp_path):
    claude = StandIn(tmp_path / "claude", sleep=3)
    server = Server(tmp_path / "codex")
    checks = Checks()
    one = checked(Fake(tmp_path / "one", id="one", steps=[]), claude)
    two = renewing(fake(tmp_path / "two", id="two", steps=[]), server)
    async with bridge(one, two, checks=checks) as b:
        await b.start(1, "one")
        await claude.until("start")
        async with asyncio.timeout(1):
            await checks.check(server.sign_in)
        assert not claude.entries("end")
        await b.start(2, "two")
        assert end(await b.ended(2)).outcome == "completed"
        assert end(await b.ended(1)).outcome == "completed"
