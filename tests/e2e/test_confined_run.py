"""A run under the real Seatbelt profile. The only stand-in for a party is the fake agent.

The first tests use `run_core(confined=True)`: Core, the bridge and the sandbox are the real apps
in this process; the relay, the socket, the confinement and the gates are real. A probe is run
unconfined as well, so that a refusal is Seatbelt's and not a missing file or a dead listener.

The last tests start `groundly_server` as a process of its own, which spawns the real RAG,
bridge and sandbox services; the bridge picks the fake agent up as an installed Claude."""

import contextlib
import json
import os
import shutil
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

from tests.bridge.test_profiles import ADAPTER, install
from tests.integration.test_runs import (
    _answered,
    _mapped,
    _submit_questions,
    _succeeded,
    _tool,
    _until,
    _working,
)
from tests.runs import NOTES, run_core

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only"),
]

TESTS = Path(__file__).parents[1]
OUTLINE = {"call": "outline", "arguments": {"subject": "demo"}}


@contextlib.asynccontextmanager
async def confined_core(tmp_path, cached_models, *, confined=True):
    """The course folders' parent is opened to the agent, so only Core's last denials close
    the linked ones."""
    courses = str(tmp_path / "courses")
    async with run_core(tmp_path, cached_models, confined=confined, read=[courses]) as rc:
        yield rc


@pytest.fixture
async def confined(tmp_path, cached_models):
    async with confined_core(tmp_path, cached_models) as rc:
        yield rc


async def test_the_fake_agent_completes_a_write_run_confined(confined):
    rc = confined
    topic_id, question = await _mapped(rc)
    rc.script(_submit_questions(topic_id, question))
    job = await rc.finished(await rc.start("write", topic_id=topic_id))
    _succeeded(job, questions=1)
    topic = await _tool(rc, "topic", subject="demo", topic_id=topic_id)
    assert len(topic["questions"]) == 1


async def test_the_fake_agent_completes_a_grade_run_confined(confined):
    rc = confined
    answer_id = await _answered(rc)
    review = {"answer_id": answer_id, "correct": True, "comment": "yes"}
    rc.script({"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}})
    _succeeded(await rc.finished(await rc.start("grade")), reviews=1)


@pytest.mark.parametrize("is_confined", [True, False], ids=["confined", "control"])
async def test_a_confined_agent_cannot_read_the_groundly_home_or_a_linked_folder(
    tmp_path, cached_models, is_confined
):
    async with confined_core(tmp_path, cached_models, confined=is_confined) as rc:
        course = await rc.course()
        other = await rc.course("other")
        beside = rc.courses / "unlinked.txt"
        beside.write_text("opened by the allowance, closed by nothing")
        probes = [
            {"read": str(rc.home / "jobs.db")},
            {"read": str(course / "deadlock.md")},
            {"read": str(other / "deadlock.md")},
            {"listdir": os.path.expanduser("~")},
            {"read": str(beside)},
        ]
        rc.script(*probes)
        _succeeded(await rc.finished(await rc.start("map")))
        found = [r["outcome"] for r in rc.results]
    refused = "PermissionError" if is_confined else "ok"
    assert found == [refused] * 4 + ["ok"], rc.results


# Every spelling that reaches a listener on 127.0.0.1, as Core's is.
LOOPBACK = ("127.0.0.1", "0.0.0.0", "::ffff:127.0.0.1", "::ffff:0.0.0.0")


@pytest.mark.parametrize("is_confined", [True, False], ids=["confined", "control"])
async def test_a_confined_agent_cannot_reach_core_on_loopback(tmp_path, cached_models, is_confined):
    async with confined_core(tmp_path, cached_models, confined=is_confined) as rc:
        await rc.course()
        port = rc.url.rsplit(":", 1)[1]
        rc.script(*({"connect": f"{host}:{port}"} for host in LOOPBACK), OUTLINE)
        _succeeded(await rc.finished(await rc.start("map")))
        *connected, outline = rc.results
    expected = "PermissionError" if is_confined else "ok"
    assert [c["outcome"] for c in connected] == [expected] * len(LOOPBACK), connected
    assert outline["sources"], "the same Core answered through the socket"


async def test_a_confined_agent_has_no_service_token_in_its_environment(confined, monkeypatch):
    rc = confined
    planted = ("GROUNDLY_BRIDGE_TOKEN", "GROUNDLY_SANDBOX_TOKEN", "GROUNDLY_HOME", "CORE_CANARY")
    for name in planted:  # what the service that launches the agent holds
        monkeypatch.setenv(name, "secret")
    await rc.course()
    rc.script({"env": True})
    _succeeded(await rc.finished(await rc.start("map")))
    names = set(rc.results[0]["names"])
    assert {"PATH", "HOME", "TMPDIR"} <= names
    assert not names & set(planted)
    assert not [n for n in names if n.startswith("GROUNDLY_")]


def _family(*roots: psutil.Process) -> list[psutil.Process]:
    return [p for root in roots for p in (root, *root.children(recursive=True))]


def _command(process: psutil.Process) -> str:
    with contextlib.suppress(psutil.Error):
        return " ".join(process.cmdline())
    return ""


def _only(processes: list[psutil.Process], part: str) -> psutil.Process:
    (found,) = [p for p in processes if part in _command(p)]
    return found


def _none_left(processes: list[psutil.Process]) -> None:
    _, alive = psutil.wait_procs(processes, timeout=20)
    left = [_command(p) for p in alive]
    for process in alive:
        with contextlib.suppress(psutil.Error):
            process.kill()
    assert not left


async def test_stopping_a_confined_run_leaves_no_process_and_no_folder(confined, monkeypatch):
    rc = confined
    monkeypatch.setenv("GROUNDLY_SANDBOX_TOKEN", "secret")  # the relay must not get it either
    await rc.course()
    rc.script(OUTLINE, {"sleep": 60})
    job_id = await rc.start("map")

    async def called() -> bool:
        return bool(rc.results)

    await _until(called)
    processes = _family(psutil.Process(await _working(rc)))
    relay = _only(processes, "groundly_mcp").environ()
    assert [n for n in relay if n.startswith("GROUNDLY_")] == ["GROUNDLY_MCP_SOCKET"]
    folder = Path(rc.seen["cwd"])
    assert (folder / "mcp.sock").is_socket()

    await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    job = await rc.finished(job_id)

    assert (job["state"], job["error"]) == ("cancelled", None), job
    _none_left(processes)
    assert not folder.exists()


# Every process real. Core only also records the tokens it issues, for the test to look for.
CORE = """
import os
from groundly_server.modules.runs.application import RunTokens

issue = RunTokens.issue

def recording(self, scope):
    token = issue(self, scope)
    with open(os.environ["ISSUED_TOKENS"], "a") as issued:
        issued.write(token + "\\n")
    return token

RunTokens.issue = recording
from groundly_server.__main__ import main
main()
"""


class Machine:
    """A Core of its own, with a home, a PATH, a temp folder and a port of its own."""

    def __init__(self, root: Path, temp: Path) -> None:
        self.home, self.temp = root / "groundly", temp
        self.course = root / "course"
        self.course.mkdir()
        (self.course / "notes.txt").write_text(NOTES)
        self.log, self.tokens = root / "core.log", root / "tokens"
        prefix = root / "npm"
        path = install(prefix)
        # The adapter is the fake agent. It lives in the package, which the profile opens.
        package = prefix / "lib" / "node_modules" / ADAPTER
        shutil.copy(TESTS / "fake_agent.py", package / "fake_agent.py")
        self.scripted = package / "script.json"
        (package / "dist" / "index.js").write_text(
            f"#!/bin/sh\nexport FAKE_AGENT_SCRIPT='{self.scripted}'\n"
            # The run's own folder, the one place the agent can leave something.
            'export FAKE_AGENT_RESULTS="$TMPDIR/results.jsonl"\n'
            f"exec '{sys.executable}' '{package}/fake_agent.py'\n"
        )
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        kept = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("CLAUDE", "GROUNDLY_", "OTEL_"))
        }
        self.env = kept | {
            "HOME": str(root / "user"),
            "PATH": f"{path}:/usr/bin:/bin",
            "TMPDIR": str(temp),
            "GROUNDLY_HOME": str(self.home),
            "GROUNDLY_PORT": str(port),
            "GROUNDLY_RAG_EMBEDDER": "hash",
            "GROUNDLY_RAG_EXTRACTOR": str(TESTS / "rag" / "stub_worker.py"),
            "ISSUED_TOKENS": str(self.tokens),
        }
        self.core: subprocess.Popen[bytes] | None = None
        self.started: list[psutil.Process] = []  # everything a Core of this test ever ran

    def start(self) -> None:
        with self.log.open("ab") as log:
            self.core = subprocess.Popen(
                [sys.executable, "-c", CORE], env=self.env, stdout=log, stderr=log
            )

        def answering() -> bool:
            assert self.core is not None and self.core.poll() is None, self.log.read_text()
            with contextlib.suppress(httpx.TransportError):
                return httpx.get(f"{self.url}/api/status").status_code == 200
            return False

        _wait(answering)

    def processes(self) -> list[psutil.Process]:
        assert self.core is not None
        found = psutil.Process(self.core.pid).children(recursive=True)
        self.started += found
        return found

    def script(self, *steps: dict) -> None:
        self.scripted.write_text(json.dumps({"protocol_version": 2, "steps": list(steps)}))

    def index(self, subject: str) -> None:
        body = {"path": str(self.course)}
        r = httpx.post(f"{self.url}/api/subjects/{subject}/index", json=body)
        assert r.status_code == 202, r.text
        assert self.finished(r.json()["id"])["state"] == "succeeded"

    def run(self, subject: str = "demo") -> int:
        r = httpx.post(
            f"{self.url}/api/subjects/{subject}/runs",
            json={"flow": "map"},
            headers={"Origin": self.url},
            timeout=90,
        )
        assert r.status_code == 202, r.text
        return r.json()["id"]

    def job(self, job_id: int) -> dict:
        r = httpx.get(f"{self.url}/api/jobs/{job_id}", timeout=90)
        assert r.status_code == 200, r.text
        return r.json()

    def finished(self, job_id: int) -> dict:
        _wait(lambda: self.job(job_id)["state"] not in ("queued", "running"))
        return self.job(job_id)

    def called(self, job_id: int) -> None:
        """Wait for the run's first tool call to have gone through."""
        done = {"tool": "outline", "state": "finished"}
        deadline = time.monotonic() + 90
        while True:
            job = self.job(job_id)
            if done in (job["run"] or {}).get("steps", []):
                return  # looked for first: a run may end right after its call
            seen = f"job {job['state']}, error: {job['error']}"
            assert job["state"] in ("queued", "running", "cancelling"), f"no call: {seen}"
            assert time.monotonic() < deadline, f"timed out: {seen}"
            time.sleep(0.05)

    def run_folders(self) -> list[Path]:
        return list(self.temp.glob("groundly-run-*"))

    def stop(self, how: int = signal.SIGTERM) -> None:
        if self.core is None or self.core.poll() is not None:
            return
        processes = self.processes()
        self.core.send_signal(how)
        self.core.wait(30)
        _none_left(processes)

    def close(self) -> None:
        try:
            self.stop()
        finally:
            if self.core is not None and self.core.poll() is None:
                self.core.kill()
            for process in self.started:
                with contextlib.suppress(psutil.Error):
                    process.kill()


def _wait(ready, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


@pytest.fixture
def machine(tmp_path):
    # Short, for the run's socket; its own, so that every run folder in it is this test's.
    with tempfile.TemporaryDirectory(prefix="gr-", dir="/private/tmp") as temp:
        found = Machine(tmp_path, Path(temp))
        try:
            yield found
        finally:
            found.close()


def test_the_sandbox_service_confines_what_it_starts(machine):
    """The sandbox service as Core starts it, not the app a test built."""
    machine.start()
    machine.index("demo")
    jobs, notes = machine.home / "jobs.db", machine.course / "notes.txt"
    assert jobs.is_file() and notes.is_file()
    machine.script(
        {"read": str(jobs)},
        {"read": str(notes)},
        {"connect": machine.url.removeprefix("http://")},
        {"read": str(machine.scripted)},  # the profile opens it
        OUTLINE,
        {"sleep": 60},
    )
    machine.called(machine.run())
    (folder,) = machine.run_folders()
    results = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    assert [r["outcome"] for r in results[:4]] == ["PermissionError"] * 3 + ["ok"], results
    assert results[4]["sources"]


def test_a_runs_token_is_in_no_file_that_core_or_a_service_writes(machine):
    machine.start()
    machine.index("demo")
    machine.index("other")
    machine.script(OUTLINE, {"sleep": 10})
    job_id = machine.run()
    machine.called(job_id)
    processes = machine.processes()
    agent = _family(_only(processes, "fake_agent.py"))
    tokens = machine.tokens.read_text().split()
    for process in agent:  # the agent and its relay never hold it
        held = " ".join([*process.environ().values(), *process.cmdline()])
        assert not any(token in held for token in tokens)
    assert machine.finished(job_id)["state"] == "succeeded"

    # And through a refusal, which Core and the bridge both report.
    machine.script({"call": "search", "arguments": {"subject": "other", "query": "locks"}})
    refused = machine.finished(machine.run())
    assert refused["run"]["isolation"] == "outside_scope", refused
    # A tool outside the run's list is the bridge's to see, and it writes its one line.
    machine.script({"tool_update": "Bash"}, {"sleep": 10})
    violated = machine.finished(machine.run())
    assert violated["run"]["isolation"] == "foreign_tool", violated
    machine.stop()  # the services flush their logs and spans

    tokens = machine.tokens.read_text().split()
    assert len(tokens) == 3 and all(len(token) >= 43 for token in tokens)
    logs = machine.home / "logs"
    for name in ("rag", "bridge", "sandbox"):
        assert (logs / f"{name}.log").is_file()
    assert "violated" in (logs / "bridge.log").read_text() and machine.log.stat().st_size
    written = [p for p in (*machine.home.rglob("*"), machine.log) if p.is_file()]
    assert {"jobs.db", "traces.db", "bridge.log"} <= {p.name for p in written}
    for path in written:
        content = path.read_bytes()
        assert not any(token.encode() in content for token in tokens), path


def test_a_run_that_ended_before_its_call_fails_the_wait_with_its_error(machine):
    machine.start()
    machine.index("demo")
    machine.scripted.write_text(json.dumps({"protocol_version": 1, "steps": []}))
    with pytest.raises(AssertionError, match="failed.*the agent speaks ACP v1"):
        machine.called(machine.run())


def test_a_bridge_that_is_killed_leaves_no_agent_running(machine):
    """Only the bridge deletes its sandbox, so the sandbox service ends one nobody reads."""
    machine.start()
    machine.index("demo")
    machine.script(OUTLINE, {"sleep": 600})
    job_id = machine.run()
    machine.called(job_id)
    processes = machine.processes()
    agent = _family(_only(processes, "fake_agent.py"))
    _only(processes, "groundly_bridge").kill()

    job = machine.finished(job_id)

    assert (job["state"], job["error"]) == ("failed", "the agent bridge isn't answering"), job
    # A request the dead bridge left is held for 25 s, then the 60 s limit runs.
    _, alive = psutil.wait_procs(agent, timeout=120)
    assert not alive, [_command(p) for p in alive]
    _wait(lambda: not machine.run_folders(), timeout=20)


@pytest.mark.parametrize(
    ("how", "reason"),
    [(signal.SIGTERM, "server stopped"), (signal.SIGKILL, "Core exited unexpectedly")],
    ids=["stopped", "killed"],
)
def test_a_run_core_leaves_behind_is_interrupted_and_nothing_of_it_stays(machine, how, reason):
    machine.start()
    machine.index("demo")
    machine.script(OUTLINE, {"sleep": 60})
    job_id = machine.run()
    machine.called(job_id)
    processes = machine.processes()
    for part in ("groundly_bridge", "groundly_sandbox", "fake_agent.py", "groundly_mcp"):
        _only(processes, part)
    (folder,) = machine.run_folders()
    assert (folder / "mcp.sock").is_socket()

    machine.stop(how)  # which waits for every one of those processes to end
    _wait(lambda: not machine.run_folders(), timeout=20)

    machine.start()
    job = machine.job(job_id)
    assert (job["state"], job["reason"]) == ("interrupted", reason), job
    if how == signal.SIGKILL:
        assert job["run"]["gate_writes"] is None, "nothing was counted"
    time.sleep(1)
    assert not [p for p in machine.processes() if "fake_agent.py" in _command(p)]
