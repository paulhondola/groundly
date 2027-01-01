"""A run from the page's request to its job: the lane, the bridge, the sandbox service, the fake
agent, its relay and socket, /mcp with the run's token and the gates, all real but the agent."""

import asyncio
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

import httpx
import psutil
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from groundly_bridge.profiles import Unavailable
from groundly_contracts import sandbox as contracts
from groundly_contracts.acp import AgentUsage
from groundly_contracts.sandbox import SandboxSupport
from groundly_sandbox import support as sandbox_support
from groundly_server.infra.bridge import HttpBridge
from groundly_server.infra.workers import BridgeUnavailable, SandboxUnavailable
from groundly_server.modules.jobs import application as jobs_application
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.runs import OptionsUnread, RunScope
from groundly_server.modules.runs.application import RunTokens
from groundly_server.modules.runs.ports import RunSpec
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import indexed, until_jobs_traced
from tests.runs import RunCore, run_core
from tests.worker import FixedService

INSTALL = "npm install -g the-adapter"


@pytest.fixture
async def served(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models) as core:
        yield core


async def _tool(rc: RunCore, tool: str, **arguments) -> dict:
    """A call by an ordinary local host, without a token."""
    async with Client(f"{rc.url}/mcp") as mcp:
        return (await mcp.call_tool(tool, arguments)).structured_content


async def _topic(rc: RunCore, subject: str = "demo") -> dict:
    """A topic the stub reranker accepts: its words are all in one passage."""
    found = await rc.client.get(
        f"/api/subjects/{subject}/search", params={"q": "circular wait deadlock"}
    )
    words = found.json()["hits"][0]["text"].split()
    return {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}


def _submit_tree(topic: dict, subject: str = "demo") -> dict:
    return {"call": "submit_tree", "arguments": {"subject": subject, "tree": [topic]}}


async def _mapped(rc: RunCore) -> tuple[str, dict]:
    """An indexed, mapped course: the topic's id and a question the gate accepts for it."""
    await rc.course()
    stored = await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])
    topic_id = stored["topics"][0]["id"]
    passage = (await _tool(rc, "topic", subject="demo", topic_id=topic_id))["sources"][0]
    question = {
        "kind": "open",
        "stem": " ".join(passage["text"].split()[:12]),
        "reference_answer": "an answer",
        "handles": [passage["handle"]],
    }
    return topic_id, question


def _submit_questions(topic_id: str, question: dict) -> dict:
    arguments = {"subject": "demo", "topic_id": topic_id, "questions": [question]}
    return {"call": "submit_questions", "arguments": arguments}


async def _answered(rc: RunCore) -> str:
    """A written answer awaiting review; its id."""
    topic_id, question = await _mapped(rc)
    await _tool(rc, "submit_questions", subject="demo", topic_id=topic_id, questions=[question])
    return await _answer(rc)


async def _answer(rc: RunCore) -> str:
    """Take the course's test; the id of the written answer that now awaits review."""
    drawn = (await rc.client.get("/api/subjects/demo/test")).json()
    answers = [{"question_id": q["id"], "text": "my answer"} for q in drawn["questions"]]
    body = {
        "token": "attempt-1",
        "bank": drawn["bank"],
        "topic_id": None,
        "answers": answers,
    }
    r = await rc.client.post("/api/subjects/demo/attempts", json=body, headers={"Origin": rc.url})
    assert r.status_code == 200, r.text
    waiting = await _tool(rc, "answers_to_review", subject="demo")
    return waiting["answers"][0]["answer_id"]


def _writes(**counts: int) -> dict:
    return {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0} | counts


async def _until(ready) -> None:
    async with asyncio.timeout(30):
        while not await ready():
            await asyncio.sleep(0.02)


async def _working(rc: RunCore) -> int:
    """Wait for the agent of the newest run to have its prompt; its pid."""

    async def prompted() -> bool:
        return bool(rc.seen.get("prompts"))

    await _until(prompted)
    return rc.seen["pid"]


async def _gone(pid: int) -> None:
    async def gone() -> bool:
        return not psutil.pid_exists(pid)

    await _until(gone)


def _succeeded(job: dict, **counts: int) -> None:
    assert job["state"] == "succeeded", job
    assert job["run"]["gate_writes"] == _writes(**counts), job
    assert job["run"]["isolation"] == "held"


async def test_a_map_run_stores_a_map_through_the_gate(served):
    rc = served
    await rc.course()
    rc.script(_submit_tree(await _topic(rc)))
    _succeeded(await rc.finished(await rc.start("map")), maps=1)
    assert len((await rc.client.get("/api/subjects/demo/tree")).json()["topics"]) == 1
    assert rc.results[0]["accepted"]


async def test_a_write_run_stores_questions_through_the_gate(served):
    rc = served
    topic_id, question = await _mapped(rc)
    rc.script(_submit_questions(topic_id, question))
    job = await rc.finished(await rc.start("write", topic_id=topic_id))
    _succeeded(job, questions=1)
    # The prompt names the topic as the run's tools take it.
    assert f"topic id {topic_id}:" in rc.seen["prompts"][0]
    topic = await _tool(rc, "topic", subject="demo", topic_id=topic_id)
    assert len(topic["questions"]) == 1


async def test_the_list_shows_what_a_working_run_has_stored(served):
    rc = served
    topic_id, question = await _mapped(rc)
    rc.script(_submit_questions(topic_id, question), {"sleep": 60})
    job_id = await rc.start("write", topic_id=topic_id)

    async def listed() -> dict:
        jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
        return next(j for j in jobs if j["id"] == job_id)

    async def counted() -> bool:
        writes = (await listed())["run"]["gate_writes"]
        return bool(writes and writes["questions"])

    await _until(counted)
    job = await listed()
    assert job["state"] == "running"
    assert job["run"]["gate_writes"] == _writes(questions=1)
    assert job["run"]["isolation"] is None
    detail = (await rc.client.get(f"/api/jobs/{job_id}")).json()
    assert detail["run"]["gate_writes"] == _writes(questions=1)
    await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    assert (await rc.finished(job_id))["run"]["gate_writes"] == _writes(questions=1)


async def test_a_grade_run_records_reviews(served):
    rc = served
    answer_id = await _answered(rc)
    review = {"answer_id": answer_id, "correct": True, "comment": "yes"}
    rc.script({"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}})
    _succeeded(await rc.finished(await rc.start("grade")), reviews=1)
    assert (await _tool(rc, "answers_to_review", subject="demo"))["answers"] == []


async def test_each_chore_works_with_the_ids_of_its_prompt(served):
    rc = served
    await rc.course()
    rc.script(_submit_tree(await _topic(rc)))
    _succeeded(await rc.finished(await rc.start("map")), maps=1)
    outline = await _tool(rc, "outline", subject="demo")
    topic_id = outline["topics"][0]["id"]
    passage = (await _tool(rc, "topic", subject="demo", topic_id=topic_id))["sources"][0]
    question = {
        "kind": "open",
        "stem": " ".join(passage["text"].split()[:12]),
        "reference_answer": "an answer",
        "handles": [passage["handle"]],
    }

    named = {"from_prompt": "topic id ([^ :]+)"}
    read = {"call": "topic", "arguments": {"subject": "demo", "topic_id": named}}
    rc.script(read, _submit_questions(named, question))
    _succeeded(await rc.finished(await rc.start("write", topic_id=topic_id)), questions=1)

    review = {"answer_id": await _answer(rc), "correct": True, "comment": "yes"}
    rc.script({"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}})
    _succeeded(await rc.finished(await rc.start("grade")), reviews=1)


@pytest.mark.parametrize(
    ("case", "status", "cause"),
    [
        ("unknown_subject", 404, "no subject named"),
        ("unknown_topic", 404, "topic 999 is not in demo's map"),
        ("no_topic", 422, "write needs a topic"),
        ("unindexed", 409, "index the course first"),
        ("mapped", 409, "this subject already has a map"),
        ("nothing_to_review", 409, "no answers await review"),
        ("duplicate", 409, "job {job} is already doing this"),
        ("stopping", 503, "Groundly is stopping"),
        ("queue_full", 409, "runs are already waiting"),
        ("no_bridge", 503, "the agent bridge isn't answering"),
        ("no_sandbox_service", 503, "the sandbox service isn't answering"),
        ("no_origin", 403, "this route is for the page"),
        ("not_json", 415, ""),
    ],
)
async def test_each_refusal_answers_with_its_status_and_cause(
    served, monkeypatch, case, status, cause
):
    rc = served
    flow, subject, body = "map", "demo", {}
    if case == "unindexed":
        folder = rc.courses / "demo"
        folder.mkdir(parents=True)
        (folder / "broken.pdf").write_bytes(b"not a pdf")
        await rc.client.post("/api/subjects/demo/index", json={"path": str(folder)})
        await _until(lambda: _idle(rc))
    elif case != "unknown_subject":
        await rc.course()
    else:
        subject = "nope"
    if case in ("unknown_topic", "no_topic"):
        flow, body = "write", {"topic_id": 999} if case == "unknown_topic" else {}
    elif case == "mapped":
        await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])
    elif case == "nothing_to_review":
        flow = "grade"
    elif case == "duplicate":
        rc.script({"sleep": 60})
        cause = cause.format(job=await rc.start("map"))
    elif case == "queue_full":
        monkeypatch.setattr(jobs_application, "MAX_WAITING_RUNS", 0)
    elif case == "stopping":
        runner = await rc.app.state.dishka_container.get(JobRunner)
        await runner.shutdown()
    elif case == "no_bridge":
        rc.bridge.broken = BridgeUnavailable()
    elif case == "no_sandbox_service":
        rc.sandbox.broken = SandboxUnavailable()
    before = len((await rc.client.get("/api/jobs")).json()["jobs"])

    url = f"/api/subjects/{subject}/runs"
    if case == "no_origin":
        r = await rc.client.post(url, json={"flow": "map"})
    elif case == "not_json":
        headers = {"Origin": rc.url, "Content-Type": "text/plain"}
        r = await rc.client.post(url, content='{"flow": "map"}', headers=headers)
    else:
        r = await rc.request(flow, subject, **body)

    assert r.status_code == status, r.text
    assert cause in r.json()["detail"]
    assert len((await rc.client.get("/api/jobs")).json()["jobs"]) == before


async def _idle(rc: RunCore) -> bool:
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    return all(j["state"] not in ("queued", "running") for j in jobs)


@pytest.mark.parametrize("why", ["no_sandbox", "no_adapter"])
async def test_no_agent_answers_503_with_the_cause(tmp_path, cached_models, why):
    options = (
        {"no_sandbox": SandboxSupport(supported=False, cause="there is no sandbox here")}
        if why == "no_sandbox"
        else {"missing": Unavailable("the adapter is missing", INSTALL)}
    )
    async with run_core(tmp_path, cached_models, **options) as rc:
        await rc.course()
        r = await rc.request("map")
        listed = (await rc.client.get("/api/runs/agents")).json()["agents"]
    assert r.status_code == 503, r.text
    if why == "no_sandbox":
        assert r.json() == {"detail": "there is no sandbox here"}
        command = None
    else:
        assert r.json() == {"detail": "the adapter is missing", "install_command": INSTALL}
        command = INSTALL
    assert listed == [
        {
            "id": "claude",
            "label": "Fake Claude",
            "available": False,
            "cause": r.json()["detail"],
            "install_command": command,
        }
    ]


def _quick(platform="linux", processor="x86_64", kernel="6.14", distro="ubuntu", bwrap=True):
    """Core's quick check on such a computer."""

    def cause(patch: pytest.MonkeyPatch, _tmp_path: Path) -> SandboxSupport:
        patch.setattr(sys, "platform", platform)
        patch.setattr(contracts, "machine", lambda: processor)
        patch.setattr(contracts, "release", lambda: kernel)
        patch.setattr(contracts, "freedesktop_os_release", lambda: {"ID": distro})
        patch.setattr(contracts, "_BWRAP", "/bin/sh" if bwrap else "/no/bwrap")
        return contracts.platform_support()

    return cause


def _trial(line: str, profile: bool = False):
    """The trial's cause on an Ubuntu that restricts namespaces."""

    def cause(patch: pytest.MonkeyPatch, tmp_path: Path) -> SandboxSupport:
        restrict, loaded = tmp_path / "restrict", tmp_path / "bwrap-userns-restrict"
        restrict.write_text("1\n")
        if profile:
            loaded.touch()
        patch.setattr(sandbox_support, "APPARMOR_SWITCH", restrict)
        patch.setattr(sandbox_support, "APPARMOR_PROFILE", loaded)
        return sandbox_support.explained(line)

    return cause


_LOOPBACK = "loopback: Failed RTM_NEWADDR: Operation not permitted"


@pytest.mark.parametrize(
    "found, cause, command",
    [
        (_quick(bwrap=False), "bubblewrap, which isn't installed", "sudo apt install bubblewrap"),
        (_quick(bwrap=False, distro="fedora"), "bubblewrap, which isn't installed", None),
        (_trial(_LOOPBACK), "until its own profile is loaded", "apt install apparmor-profiles"),
        (_trial(_LOOPBACK, profile=True), "a security profile on this computer blocks", None),
        (_trial("boom"), "bubblewrap can't start here: boom", None),
        (_quick(kernel="5.15.153.1-microsoft-standard-WSL2"), "supported on WSL yet", None),
        (_quick(processor="riscv64"), "need an x86-64 or arm64 processor", None),
        (_quick(platform="win32"), "Groundly has none for Windows yet", None),
    ],
    ids=["no-bwrap", "no-bwrap-fedora", "profile", "blocked", "other", "wsl", "processor", "win"],
)
async def test_each_cause_reaches_the_page_with_its_command(
    tmp_path, cached_models, found, cause, command
):
    # The patches end before Core starts: a patched platform would mislead everything else.
    with pytest.MonkeyPatch.context() as patch:
        support = found(patch, tmp_path)
    assert support.cause and cause in support.cause
    if command is None:
        assert support.install_command is None
    else:
        assert support.install_command and command in support.install_command

    async with run_core(tmp_path, cached_models, no_sandbox=support) as rc:
        await rc.course()
        r = await rc.request("map")
        (listed,) = (await rc.client.get("/api/runs/agents")).json()["agents"]
    assert r.status_code == 503, r.text
    expected = {"detail": support.cause}
    if support.install_command:
        expected["install_command"] = support.install_command
    assert r.json() == expected
    assert (listed["available"], listed["cause"]) == (False, support.cause)
    assert listed["install_command"] == support.install_command


@pytest.mark.parametrize("damage", ["malformed", "no_permission"])
async def test_an_unreadable_sources_file_fails_the_run_and_starts_no_agent(served, damage):
    """Every subject's linked folders must stay closed, so another subject's file counts."""
    rc = served
    if damage == "no_permission" and hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root reads a file without permissions")
    if damage == "no_permission" and sys.platform == "win32":
        pytest.skip("Windows has no mode 000")
    await rc.course("other")
    await rc.course()
    sources = rc.home / "subjects" / "other" / "sources.toml"
    assert sources.is_file()
    if damage == "malformed":
        sources.write_text("[[sources]\n")
    else:
        sources.chmod(0)

    job = await rc.finished(await rc.start("map"))

    assert job["state"] == "failed", job
    assert str(sources) in job["error"]
    assert rc.seen == {}, "no agent was started"
    health = await rc.sandbox._client.get("/health")
    assert health.json()["working"] == []


async def test_a_map_run_whose_subject_got_a_map_while_it_waited_stores_nothing(
    served, monkeypatch
):
    rc = served
    monkeypatch.setattr(jobs_application, "MAX_WORKING_RUNS", 1)
    await rc.course("other")
    await rc.course()
    rc.script({"sleep": 60})
    blocker = await rc.start("map", "other")
    await _working(rc)
    waiting = await rc.start("map")
    await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])
    (rc.agent / "seen.json").unlink()

    await rc.client.post(f"/api/jobs/{blocker}/cancel", json={})
    job = await rc.finished(waiting)

    assert (job["state"], job["error"]) == ("failed", "this subject already has a map")
    assert job["run"]["gate_writes"] == _writes()
    assert rc.seen == {}, "no agent was started for it"


async def test_cancelling_a_working_run_ends_it_cancelled_and_leaves_no_agent(served):
    rc = served
    await rc.course()
    rc.script({"sleep": 60})
    job_id = await rc.start("map")
    pid = await _working(rc)

    await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    job = await rc.finished(job_id)

    assert (job["state"], job["error"]) == ("cancelled", None), job
    await _gone(pid)


async def test_a_scope_violation_ends_the_run_and_keeps_earlier_writes(served):
    rc = served
    topic_id, question = await _mapped(rc)
    rc.script(
        _submit_questions(topic_id, question),
        {"call": "search", "arguments": {"subject": "other", "query": "locks"}},
        {"sleep": 60},
    )
    job = await rc.finished(await rc.start("write", topic_id=topic_id))

    assert job["state"] == "failed" and job["run"]["isolation"] == "outside_scope", job
    assert job["error"] == "the agent left its sandbox rules"
    assert job["run"]["gate_writes"] == _writes(questions=1)
    topic = await _tool(rc, "topic", subject="demo", topic_id=topic_id)
    assert len(topic["questions"]) == 1


async def test_a_foreign_tool_ends_the_run_as_foreign_tool(served):
    rc = served
    await rc.course()
    rc.script({"tool_update": "Bash"}, {"sleep": 60})
    job = await rc.finished(await rc.start("map"))
    assert job["state"] == "failed" and job["run"]["isolation"] == "foreign_tool", job


@pytest.fixture
async def with_codex(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, codex={}) as core:
        yield core


async def _codex_run(rc: RunCore, flow: str, **body: object) -> dict:
    job = await rc.finished(await rc.start(flow, agent="codex", **body))
    assert job["run"]["agent"] == "codex", job
    return job


async def test_each_flow_finishes_with_codex(with_codex):
    rc = with_codex
    await rc.course()

    rc.script(_submit_tree(await _topic(rc)), agent="codex")
    job = await _codex_run(rc, "map")
    assert (job["state"], job["run"]["gate_writes"]) == ("succeeded", _writes(maps=1)), job
    (topic,) = (await _tool(rc, "outline", subject="demo"))["topics"]

    passage = (await _tool(rc, "topic", subject="demo", topic_id=topic["id"]))["sources"][0]
    question = {
        "kind": "open",
        "stem": " ".join(passage["text"].split()[:12]),
        "reference_answer": "an answer",
        "handles": [passage["handle"]],
    }
    named = {"from_prompt": "topic id ([^ :]+)"}
    rc.script(_submit_questions(named, question), agent="codex")
    job = await _codex_run(rc, "write", topic_id=topic["id"])
    assert (job["state"], job["run"]["gate_writes"]) == ("succeeded", _writes(questions=1)), job
    stored = await _tool(rc, "topic", subject="demo", topic_id=topic["id"])
    assert len(stored["questions"]) == 1

    review = {"answer_id": await _answer(rc), "correct": True, "comment": "yes"}
    rc.script(
        {"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}},
        agent="codex",
    )
    job = await _codex_run(rc, "grade")
    assert (job["state"], job["run"]["gate_writes"]) == ("succeeded", _writes(reviews=1)), job
    assert (await _tool(rc, "answers_to_review", subject="demo"))["answers"] == []


# What Codex can do outside a run: `None` is an edit, of a file the test names.
FOREIGN = {
    "edit": None,
    "shell": {"shell": "echo hi"},
    "other-server": {"foreign": ["other", "search"]},
    "not-on-the-list": {"foreign": ["groundly", "review_answers"]},
    "unnamed": {"tool_update": None, "status": "completed"},
}


@pytest.mark.parametrize("name", FOREIGN)
async def test_a_foreign_call_of_codex_revokes_its_token(with_codex, tmp_path, monkeypatch, name):
    issued: list[str] = []
    issue = RunTokens.issue

    def recording(self, scope):
        issued.append(issue(self, scope))
        return issued[-1]

    monkeypatch.setattr(RunTokens, "issue", recording)
    rc = with_codex
    await rc.course()
    target = tmp_path / "edited"
    allowed = {"call": "outline", "arguments": {"subject": "demo"}}
    step = FOREIGN[name] or {"edit": str(target)}
    # A call without a name is judged when the turn ends; the others have to end it themselves.
    then = [] if name == "unnamed" else [{"sleep": 60}]
    rc.script(allowed, step, *then, agent="codex")

    job = await _codex_run(rc, "map")

    assert (job["state"], job["run"]["isolation"]) == ("failed", "foreign_tool"), job
    assert not target.exists()
    assert rc.results, "the token was never live"
    (token,) = issued
    headers = {"Authorization": f"Bearer {token}"}
    async with Client(StreamableHttpTransport(f"{rc.url}/mcp", headers=headers)) as mcp:
        with pytest.raises(ToolError, match="this run has ended"):
            await mcp.call_tool("outline", {"subject": "demo"})


async def test_retrying_a_run_answers_409_with_its_sentence(served):
    rc = served
    await rc.course()
    job_id = await rc.start("map")
    await rc.finished(job_id)
    r = await rc.client.post(f"/api/jobs/{job_id}/retry", json={})
    assert r.status_code == 409
    assert r.json()["detail"] == f"job {job_id} is an agent run — start it again from the page"


async def test_the_job_detail_carries_the_steps_and_the_summary(served):
    rc = served
    await rc.course()
    rc.script({"call": "outline", "arguments": {"subject": "demo"}}, summary="Read the course.")
    job_id = await rc.start("map")
    job = await rc.finished(job_id)

    assert job["run"]["summary"] == "Read the course."
    assert job["run"]["steps"] == [
        {"tool": "outline", "state": "started"},
        {"tool": "outline", "state": "finished"},
    ]
    listed = (await rc.client.get("/api/jobs")).json()["jobs"]
    run = next(j for j in listed if j["id"] == job_id)["run"]
    assert "steps" not in run and "summary" not in run


@pytest.mark.parametrize("ending", ["completed", "stopped", "violated"])
async def test_a_write_run_keeps_no_summary_however_it_ends(served, ending):
    """The agent's last message can hold an answer key, shown before any test."""
    rc = served
    topic_id, _ = await _mapped(rc)
    said = {"say": "KEY-CANARY: the answer is B."}
    last = {"completed": [], "stopped": [{"sleep": 60}], "violated": [{"tool_update": "Bash"}]}
    rc.script(said, *last[ending])
    job_id = await rc.start("write", topic_id=topic_id)
    if ending == "stopped":
        await _working(rc)
        await asyncio.sleep(0.5)  # the fake says it at once
        await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    job = await rc.finished(job_id)

    states = {"completed": "succeeded", "stopped": "cancelled", "violated": "failed"}
    assert job["state"] == states[ending], job
    assert job["run"]["summary"] is None
    assert job["run"]["gate_writes"] is not None
    assert "KEY-CANARY" not in json.dumps(job)


async def test_a_grade_run_keeps_its_summary(served):
    rc = served
    await _answered(rc)
    rc.script(summary="Graded one.")
    job = await rc.finished(await rc.start("grade"))
    assert job["run"]["summary"] == "Graded one."


async def test_a_subject_with_a_run_cannot_be_removed(served):
    rc = served
    await rc.course()
    rc.script({"sleep": 60})
    job_id = await rc.start("map")
    await _working(rc)
    r = await rc.client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 409 and str(job_id) in r.json()["detail"], r.text


async def test_the_subject_list_says_which_subjects_are_indexed_and_mapped(served):
    rc = served
    await rc.course()
    await rc.course("other")
    broken = rc.courses / "bad"
    broken.mkdir()
    (broken / "broken.pdf").write_bytes(b"not a pdf")
    await rc.client.post("/api/subjects/bad/index", json={"path": str(broken)})
    await _until(lambda: _idle(rc))
    await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])

    expected = {"bad": (False, False), "demo": (True, True), "other": (True, False)}
    listed = (await rc.client.get("/api/subjects")).json()["subjects"]
    assert {s["name"]: (s["indexed"], s["mapped"]) for s in listed} == expected
    listed = (await _tool(rc, "list_subjects"))["subjects"]
    assert {s["name"]: (s["indexed"], s["mapped"]) for s in listed} == expected


@pytest.fixture
def traced(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    yield db
    shutdown_tracing()


def _spans(db) -> list[tuple]:
    shutdown_tracing()  # flushes
    with sqlite3.connect(db) as conn:
        return conn.execute("select * from spans").fetchall()


async def test_the_token_is_in_no_log_trace_or_jobs_row(
    traced, tmp_path, cached_models, monkeypatch, caplog
):
    issued: list[str] = []
    issue = RunTokens.issue

    def recording(self, scope):
        issued.append(issue(self, scope))
        return issued[-1]

    monkeypatch.setattr(RunTokens, "issue", recording)
    caplog.set_level(logging.DEBUG)
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course()
        rc.script(_submit_tree(await _topic(rc)))
        await rc.finished(await rc.start("map"))
        await rc.course("other")
        rc.script({"call": "list_subjects"})  # a refusal, which is logged and traced
        await rc.finished(await rc.start("map", "other"))
    assert len(issued) == 2
    stored = b"".join(p.read_bytes() for p in (tmp_path / "home").glob("jobs.db*"))
    assert stored
    spans = _spans(traced)
    traces = b"".join(p.read_bytes() for p in tmp_path.glob("traces.db*"))
    assert spans
    for token in issued:
        assert token.encode() not in stored and token.encode() not in traces
        assert token not in caplog.text and not any(token in str(row) for row in spans)


async def test_a_finished_runs_span_carries_its_flow_agent_counts_and_isolation(traced, served):
    rc = served
    await rc.course()
    rc.script(_submit_tree(await _topic(rc)))
    job_id = await rc.start("map")
    await rc.finished(job_id)
    await until_jobs_traced(traced, job_id)
    spans = _spans(traced)
    with sqlite3.connect(traced) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("select * from spans where name = 'job'").fetchall()
    assert spans
    found = next(str(dict(r)) for r in rows if '"run"' in str(dict(r)))
    for part in ("flow", "map", "agent", "claude", "outcome", "succeeded", "isolation", "held"):
        assert part in found
    assert "groundly.maps" in found


async def test_no_span_of_a_run_carries_a_prompt_text_or_path(traced, served):
    rc = served
    folder = await rc.course()
    topic = await _topic(rc)
    rc.script(_submit_tree(topic), summary="SUMMARY-CANARY-91")
    job_id = await rc.start("map")
    await rc.finished(job_id)
    await until_jobs_traced(traced, job_id)
    recorded = json.dumps([list(map(str, row)) for row in _spans(traced)])
    prompt = rc.seen["prompts"][0]
    for secret in (
        prompt[:40],
        "SUMMARY-CANARY-91",
        topic["summary"],
        str(folder),
        folder.name + "/",
        rc.seen["cwd"],
    ):
        assert secret not in recorded, secret


async def test_stopping_core_records_a_working_run_interrupted_and_leaves_no_agent(
    tmp_path, cached_models
):
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course()
        rc.script({"sleep": 60})
        job_id = await rc.start("map")
        pid = await _working(rc)
    await _gone(pid)
    with sqlite3.connect(tmp_path / "home" / "jobs.db") as conn:
        row = conn.execute("select state from jobs where id = ?", (job_id,)).fetchone()
    assert row == ("interrupted",)

    (tmp_path / "agent" / "seen.json").unlink()
    async with run_core(tmp_path, cached_models) as again:
        job = (await again.client.get(f"/api/jobs/{job_id}")).json()
        await asyncio.sleep(0.5)
        assert job["state"] == "interrupted" and again.seen == {}


def _spec() -> RunSpec:
    scope = RunScope(1, "demo", "map")
    return RunSpec(scope, "claude", "groundly-map", "prompt", ("outline",), "token", ())


def _bridge_of(handler) -> HttpBridge:
    def service(answer, unavailable):
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(answer),
            base_url="http://svc",
            headers={"Authorization": "Bearer s"},
        )
        return FixedService(client, unavailable)

    sandbox = service(lambda request: httpx.Response(200), SandboxUnavailable)
    return HttpBridge(
        service(handler, BridgeUnavailable),
        sandbox,
        Settings(home=None),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        (httpx.Response(503, json={"detail": "claude is gone"}), "claude is gone"),
        (httpx.Response(409, json={"detail": "run 1 is already here"}), "run 1 is already here"),
        (httpx.Response(500, text="boom"), "the agent bridge refused the run (HTTP 500)"),
        (httpx.ConnectError("refused"), "the agent bridge isn't answering"),
        ("events_fail", "the agent bridge isn't answering"),
        ("events_garbled", "the agent bridge sent a reply Core can't read"),
    ],
)
async def test_a_bridge_that_fails_a_run_ends_it_with_the_cause(answer, cause):
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(request.url.path)
        if request.url.path == "/runs/1/stop":
            return httpx.Response(204)
        if request.url.path == "/runs" and not isinstance(answer, str):
            if isinstance(answer, Exception):
                raise answer
            return answer
        if request.url.path == "/runs":
            return httpx.Response(202)
        if answer == "events_garbled":
            return httpx.Response(200, json={"events": [{"type": "nonsense"}]})
        raise httpx.ConnectError("refused")

    async with _bridge_of(handler).run(_spec()) as run:
        events = [event async for event in run.events()]

    assert [(e.type, e.outcome, e.cause) for e in events] == [("ended", "failed", cause)]
    # A bridge Core can no longer follow is told to stop; it may still be running the agent.
    assert ("/runs/1/stop" in posted) == (
        answer in ("events_fail", "events_garbled") or isinstance(answer, httpx.ConnectError)
    )


async def test_a_service_that_cannot_start_ends_the_run_and_keeps_the_logs_path():
    bridge = _bridge_of(lambda request: httpx.Response(202))
    long = f"the agent bridge isn't answering ({'x' * 300}) — see /tmp/logs/bridge.log"
    bridge._bridge.broken = BridgeUnavailable(long)  # type: ignore[attr-defined]
    async with bridge.run(_spec()) as run:
        (event,) = [event async for event in run.events()]
    assert event.cause is not None and len(event.cause) <= 200
    assert event.cause.endswith("/tmp/logs/bridge.log")


@pytest.mark.parametrize(
    ("answer", "error", "cause"),
    [
        (
            httpx.Response(502, json={"detail": "Claude is not signed in"}),
            OptionsUnread,
            "Claude is not signed in",
        ),
        (httpx.Response(503, json={"detail": "x" * 300}), OptionsUnread, "x" * 200),
        (httpx.Response(500, text="boom"), BridgeUnavailable, "isn't answering"),
        (httpx.Response(422, json={"detail": [{"msg": "no"}]}), BridgeUnavailable, "answering"),
        (httpx.Response(200, text="not json"), BridgeUnavailable, "isn't answering"),
        (httpx.ConnectError("refused"), BridgeUnavailable, "isn't answering"),
    ],
)
async def test_a_bridge_that_cannot_read_options(answer, error, cause):
    posted: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    with pytest.raises(error, match=cause) as raised:
        await _bridge_of(handler).options("claude", ("/home/g",))
    assert len(str(raised.value)) <= 200
    (request,) = posted
    assert (request.method, str(request.url)) == ("POST", "http://svc/providers/claude/options")
    assert json.loads(request.content) == {
        "sandbox": {"url": "http://svc", "token": "s"},
        "deny": ["/home/g"],
    }


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(502, json={"detail": "SECRET-AGENT-TEXT"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"pools": [{"label": "SECRET-AGENT-TEXT"}]}),
        httpx.ConnectError("refused"),
    ],
    ids=["another status", "not json", "invalid reply", "no answer"],
)
async def test_a_bridge_that_cannot_read_a_limit(answer, caplog):
    caplog.set_level(logging.DEBUG)
    posted: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert await _bridge_of(handler).usage("claude", ("/home/g",)) == AgentUsage()
    (request,) = posted
    assert (request.method, str(request.url)) == ("POST", "http://svc/providers/claude/usage")
    assert json.loads(request.content)["deny"] == ["/home/g"]
    assert "SECRET-AGENT-TEXT" not in caplog.text


@pytest.mark.parametrize(
    ("service", "error"),
    [("_bridge", BridgeUnavailable), ("_sandbox", SandboxUnavailable)],
)
async def test_a_service_that_cannot_start_leaves_the_limit_unread(service, error):
    bridge = _bridge_of(lambda request: httpx.Response(200, json={"pools": []}))
    getattr(bridge, service).broken = error()
    assert await bridge.usage("claude", ()) == AgentUsage()


FULL = "this topic already has 10 or more usable questions"
ALL_FULL = "every subtopic of this topic already has 10 or more usable questions"


async def _fill(
    rc: RunCore, topic_id: int, count: int, start: int = 0, source: tuple[str, str] = ()
) -> None:
    """Store `count` open questions on a topic, citing the passage of the file `source`, or the
    topic's first."""
    if source:
        found = await _tool(rc, "search", subject="demo", query=source[1])
        passage = next(s for s in found["hits"] if source[0] in s["uri"])
    else:
        passage = (await _tool(rc, "topic", subject="demo", topic_id=topic_id))["sources"][0]
    words = " ".join(passage["text"].split()[:12])
    questions = [
        {
            "kind": "open",
            "stem": f"{words} (case {n})",
            "reference_answer": "an answer",
            "handles": [passage["handle"]],
        }
        for n in range(start, start + count)
    ]
    stored = await _tool(
        rc, "submit_questions", subject="demo", topic_id=topic_id, questions=questions
    )
    assert len(stored["accepted"]) == count, stored


async def _runs(rc: RunCore) -> list[dict]:
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    return [j for j in jobs if j["kind"] == "run"]


async def test_a_write_run_on_a_topic_with_ten_usable_questions_is_refused(served):
    rc = served
    topic_id, _ = await _mapped(rc)
    await _fill(rc, topic_id, 9)
    rc.script({"sleep": 60})
    r = await rc.request("write", topic_id=topic_id)
    assert r.status_code == 202, r.text
    await rc.client.post(f"/api/jobs/{r.json()['id']}/cancel", json={})
    await rc.finished(r.json()["id"])

    await _fill(rc, topic_id, 1, start=9)
    r = await rc.request("write", topic_id=topic_id)
    assert (r.status_code, r.json()["detail"]) == (409, FULL)
    assert len(await _runs(rc)) == 1


async def test_an_outdated_question_does_not_count_toward_the_ten(served):
    rc = served
    folder = await rc.course()
    other = folder / "waiting.md"
    bankers = "The banker's algorithm grants a request only when the state stays safe."
    other.write_text(f"# Banker\n\n{bankers}\n")
    await indexed(rc.client, "demo")
    stored = await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])
    topic_id = stored["topics"][0]["id"]
    await _fill(rc, topic_id, 9)
    await _fill(rc, topic_id, 1, start=9, source=("waiting.md", bankers))
    assert (await rc.request("write", topic_id=topic_id)).status_code == 409

    other.write_text("# Ledger\n\nA ledger records every transfer twice.\n")
    await indexed(rc.client, "demo")
    rc.script()
    r = await rc.request("write", topic_id=topic_id)
    assert r.status_code == 202, r.text


async def test_a_big_topic_is_refused_only_when_every_subtopic_is_full(served):
    rc = served
    await rc.course()
    leaf = await _topic(rc)
    words = leaf["summary"].split()
    subtopics = [leaf | {"title": " ".join(words[n : n + 3])} for n in (3, 6)]
    stored = await _tool(rc, "submit_tree", subject="demo", tree=[leaf | {"subtopics": subtopics}])
    big = stored["topics"][0]
    first, second = (t["id"] for t in big["subtopics"])
    await _fill(rc, first, 10)
    await _fill(rc, second, 9)
    rc.script()
    r = await rc.request("write", topic_id=big["id"])
    assert r.status_code == 202, r.text
    await rc.finished(r.json()["id"])

    await _fill(rc, second, 1, start=9)
    r = await rc.request("write", topic_id=big["id"])
    assert (r.status_code, r.json()["detail"]) == (409, ALL_FULL)
