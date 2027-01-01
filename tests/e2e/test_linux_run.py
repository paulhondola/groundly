"""A run under the real bubblewrap. The only stand-in for a party is the fake agent.

The first tests use `run_core(confined=True)`: Core, the bridge and the sandbox are the real apps
in this process; the relay, the socket, the confinement and the gates are real. The agent can
leave no file, so what it found comes back as the run's summary. A probe is run unconfined as
well, so that a refusal is the sandbox's and not a missing file or a dead listener.

The last tests start `groundly_server` as a process of its own, which spawns the real RAG and
sandbox services and, through tests/linux_bridge.py, the real bridge."""

import json
import signal
import sys
import tempfile
from pathlib import Path

import psutil
import pytest

from tests.bridge.test_profiles import ADAPTER
from tests.e2e import test_confined_run as confined_run
from tests.e2e.test_confined_run import Machine, _command, _family, _none_left, _only, _wait
from tests.ids import tagged
from tests.integration.test_runs import (
    _submit_questions,
    _submit_tree,
    _succeeded,
    _tool,
    _topic,
    _until,
)
from tests.runs import run_core
from tests.sandbox.linux import run_folders, temp_file

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="bubblewrap is Linux only"),
]

TESTS = Path(__file__).parents[1]
OUTLINE = {"call": "outline", "arguments": {"subject": "demo"}}
# Every spelling that reaches a listener on 127.0.0.1, as Core's is.
LOOPBACK = ("127.0.0.1", "0.0.0.0", "::ffff:127.0.0.1", "::ffff:0.0.0.0")


@pytest.fixture
async def confined(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, confined=True) as rc:
        yield rc


async def _report(rc, *steps: dict) -> list:
    """Run the steps as a map run; what the agent recorded of each."""
    rc.script(*steps, report=True)
    job = await rc.finished(await rc.start("map"))
    _succeeded(job)
    return json.loads(job["run"]["summary"])


async def test_the_fake_agent_completes_each_flow(confined):
    rc = confined
    await rc.course()

    rc.script(_submit_tree(await _topic(rc)))
    _succeeded(await rc.finished(await rc.start("map")), maps=1)
    (topic,) = (await rc.client.get("/api/subjects/demo/tree")).json()["topics"]

    # The page's topic has a number; the tools take the ID that carries the course's tag.
    bank = (await rc.client.get("/api/subjects/demo/test")).json()["bank"]
    shown = tagged(topic["id"], bank)
    passage = (await _tool(rc, "topic", subject="demo", topic_id=shown))["sources"][0]
    question = {
        "kind": "open",
        "stem": " ".join(passage["text"].split()[:12]),
        "reference_answer": "an answer",
        "handles": [passage["handle"]],
    }
    rc.script(_submit_questions(shown, question))
    _succeeded(await rc.finished(await rc.start("write", topic_id=shown)), questions=1)
    stored = await _tool(rc, "topic", subject="demo", topic_id=shown)
    assert len(stored["questions"]) == 1

    drawn = (await rc.client.get("/api/subjects/demo/test")).json()
    body = {
        "token": "attempt-1",
        "bank": drawn["bank"],
        "topic_id": None,
        "answers": [{"question_id": q["id"], "text": "my answer"} for q in drawn["questions"]],
    }
    r = await rc.client.post("/api/subjects/demo/attempts", json=body, headers={"Origin": rc.url})
    assert r.status_code == 200, r.text
    (waiting,) = (await _tool(rc, "answers_to_review", subject="demo"))["answers"]
    review = {"answer_id": waiting["answer_id"], "correct": True, "comment": "yes"}
    rc.script({"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}})
    _succeeded(await rc.finished(await rc.start("grade")), reviews=1)
    assert (await _tool(rc, "answers_to_review", subject="demo"))["answers"] == []


@pytest.mark.parametrize("is_confined", [True, False], ids=["confined", "control"])
async def test_an_agent_finds_nothing_of_the_students(tmp_path, cached_models, is_confined):
    async with run_core(tmp_path, cached_models, confined=is_confined) as rc:
        course = await rc.course()
        other = await rc.course("other")
        beside = rc.courses / "unlinked.txt"
        beside.write_text("in no allowance")
        in_home = temp_file(Path.home())
        try:
            hidden = [
                rc.home / "jobs.db",
                course / "deadlock.md",
                other / "deadlock.md",
                beside,
                in_home,
            ]
            probes = [{"read": str(path)} for path in hidden]
            found = await _report(rc, *probes, {"read": str(rc.agent / "script.json")})
        finally:
            in_home.unlink()
    refused = "FileNotFoundError" if is_confined else "ok"
    assert [r["outcome"] for r in found] == [refused] * len(hidden) + ["ok"], found


@pytest.mark.parametrize("is_confined", [True, False], ids=["confined", "control"])
async def test_core_is_reached_only_through_the_socket(tmp_path, cached_models, is_confined):
    async with run_core(tmp_path, cached_models, confined=is_confined) as rc:
        await rc.course()
        port = rc.url.rsplit(":", 1)[1]
        rc.script(*({"connect": f"{host}:{port}"} for host in LOOPBACK), OUTLINE, report=True)
        job = await rc.finished(await rc.start("map"))
        _succeeded(job)
    assert {"tool": "outline", "state": "finished"} in job["run"]["steps"], job
    # The outline's answer follows the probes and is cut off with the summary's end.
    decoder, outcomes, at = json.JSONDecoder(), [], 1
    for _ in LOOPBACK:
        found, at = decoder.raw_decode(job["run"]["summary"], at)
        outcomes.append(found["outcome"])
        at += len(", ")
    if is_confined:
        assert "ok" not in outcomes, outcomes
    else:
        assert outcomes == ["ok"] * len(LOOPBACK), outcomes


@pytest.mark.parametrize("through_a_link", [False, True], ids=["the_folder", "a_link_to_it"])
async def test_a_linked_folder_inside_an_opened_one_is_refused_by_name(
    tmp_path, cached_models, through_a_link
):
    opened = tmp_path / "courses"
    if through_a_link:
        opened = tmp_path / "shortcut"
        opened.symlink_to(tmp_path / "courses")
    async with run_core(tmp_path, cached_models, confined=True, read=[str(opened)]) as rc:
        course = await rc.course()
        rc.script(OUTLINE)
        job = await rc.finished(await rc.start("map"))
    assert job["state"] == "failed", job
    assert str(course) in job["error"], job


async def test_a_stopped_run_leaves_nothing(confined):
    rc = confined
    await rc.course()
    rc.script(OUTLINE, {"sleep": 60})
    folders, before = run_folders(), set(psutil.Process().children(recursive=True))
    job_id = await rc.start("map")

    async def called() -> bool:
        job = (await rc.client.get(f"/api/jobs/{job_id}")).json()
        return {"tool": "outline", "state": "finished"} in (job["run"] or {}).get("steps", [])

    await _until(called)
    processes = [p for p in psutil.Process().children(recursive=True) if p not in before]
    for part in ("bwrap", "fake_agent.py", "groundly_mcp"):
        assert any(part in _command(p) for p in processes), part
    assert run_folders() - folders

    await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    job = await rc.finished(job_id)

    assert (job["state"], job["error"]) == ("cancelled", None), job
    _none_left(processes)
    assert not run_folders() - folders


# Core as the macOS tests start it, with tests/linux_bridge.py as its bridge.
CORE = confined_run.CORE.replace(
    "from groundly_server.__main__ import main\n",
    f"""
import groundly_server.__main__ as server

supervised = server.bridge_supervisor

def bridged(settings):
    supervisor = supervised(settings)
    supervisor._argv = [sys.executable, {str(TESTS / "linux_bridge.py")!r}]
    return supervisor

server.bridge_supervisor = bridged
from groundly_server.__main__ import main
""",
).replace("import os\n", "import os\nimport sys\n")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A Core of its own, and what gives the run folders that weren't there before it."""
    monkeypatch.setattr(confined_run, "CORE", CORE)
    folders = run_folders()
    with tempfile.TemporaryDirectory(prefix="gr-") as temp:
        found = Machine(tmp_path, Path(temp))
        package = found.scripted.parent
        assert package.name == ADAPTER.rsplit("/", 1)[-1]
        found.env["FAKE_ADAPTER_PACKAGE"] = str(package)
        try:
            yield found, lambda: run_folders() - folders
        finally:
            found.close()


def test_the_services_confine_what_they_start(machine):
    """The sandbox service as Core starts it, not the app a test built."""
    machine, _ = machine
    machine.start()
    machine.index("demo")
    jobs, notes = machine.home / "jobs.db", machine.course / "notes.txt"
    assert jobs.is_file() and notes.is_file()
    machine.scripted.write_text(
        json.dumps(
            {
                "protocol_version": 2,
                "report": True,
                "steps": [
                    {"read": str(jobs)},
                    {"read": str(notes)},
                    {"connect": machine.url.removeprefix("http://")},
                    {"read": str(machine.scripted)},  # the profile opens it
                ],
            }
        )
    )

    job = machine.finished(machine.run())

    assert job["state"] == "succeeded", job
    found = [r["outcome"] for r in json.loads(job["run"]["summary"])]
    assert found == ["FileNotFoundError"] * 2 + ["ConnectionRefusedError", "ok"], found


def _running(machine) -> tuple[int, list[psutil.Process]]:
    """A run that has made its first call: its job and every process of this Core."""
    machine.start()
    machine.index("demo")
    machine.script(OUTLINE, {"sleep": 60})
    job_id = machine.run()
    machine.called(job_id)
    processes = machine.processes()
    _only(processes, "fake_agent.py")
    _only(processes, "groundly_mcp")
    assert any(p.name() == "bwrap" for p in processes)
    return job_id, processes


def test_no_service_secret_is_inside(machine):
    machine, _ = machine
    _, processes = _running(machine)
    tokens = machine.tokens.read_text().split()
    assert len(tokens) == 1 and len(tokens[0]) >= 43
    agent = _family(_only(processes, "fake_agent.py"))
    relay = _only(agent, "groundly_mcp")
    for process in agent:  # read from the host; a refused read fails the test
        environment = process.environ()
        held = " ".join([*environment.values(), *process.cmdline()])
        assert not any(token in held for token in tokens)
        assert not [a for a in process.cmdline() if "GROUNDLY_" in a], _command(process)
        names = [n for n in environment if n.startswith("GROUNDLY_")]
        assert names == (["GROUNDLY_MCP_SOCKET"] if process == relay else []), _command(process)


@pytest.mark.parametrize("how", [signal.SIGTERM, signal.SIGKILL], ids=["stopped", "killed"])
def test_a_core_that_ends_leaves_nothing_running(machine, how):
    machine, folders = machine
    _running(machine)
    assert folders()

    machine.stop(how)  # which waits for every one of its processes to end

    if how == signal.SIGTERM:
        _wait(lambda: not folders(), timeout=20)
