"""Page-run tests against AgentDriver, AcpDriver, Runner, and scripted fake ACP agents.

These tests pin what a run may touch (only Groundly's MCP tools in audit mode, never the
student's settings) and what the page learns from it (steps from neutral RunEvent tool outcomes
and audit events, never model prose). No test calls a real CLI or model.
"""

import asyncio
import dataclasses
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from groundly.web import acp_driver, run_flows, run_providers, runs, shell_path
from groundly.web.driver import (
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    ToolEnd,
    ToolStart,
)
from groundly.web.schemas import RunSelection
from tests.web import fake_acp as fake_acp_helpers
from tests.web.conftest import (
    gone,
    message,
    permission,
    thought,
    tool_call,
    tool_done,
    wait_until_ended,
)


def test_python_dash_m_groundly_runs_the_cli():
    r = subprocess.run(
        [sys.executable, "-m", "groundly", "--help"], check=False, capture_output=True, text=True
    )
    assert r.returncode == 0 and "mcp" in r.stdout


def test_discover_providers_names_why_no_run_can_start(fake_acp, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    providers, reason = run_providers.discover_providers()
    assert reason == "no_host"
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(not p.available and p.reason == "no_host" for p in providers)

    monkeypatch.setattr(sys, "platform", "win32")
    providers, reason = run_providers.discover_providers()
    assert reason == "unsupported_platform"
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(not p.available and p.reason == "unsupported_platform" for p in providers)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", f"{fake_acp.bin_dir}{os.pathsep}/usr/bin")
    fake_acp.configure({"initialize_error": "bad handshake"})
    providers, reason = run_providers.discover_providers()
    assert reason == "incompatible_host"
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(not p.available and p.reason == "incompatible_host" for p in providers)

    fake_acp.configure({})
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(p.available and p.reason is None for p in providers)


def test_launch_records_and_passes_the_selected_model_and_effort(fake_acp):
    runner = runs.Runner()
    claude_sel = RunSelection(provider="claude", model="sonnet", effort="high")
    run = runner.submit("write", "PDSS", 7, lambda: "the prompt", selection=claude_sel)
    assert run["selection"] == claude_sel.model_dump()
    assert wait_until_ended(runner.view)["selection"] == run["selection"]

    agy_sel = RunSelection(provider="agy", model="gemini-3", effort="low")
    agy_run = runner.submit("write", "PDSS", 8, lambda: "agy prompt", selection=agy_sel)
    assert wait_until_ended(runner.view)["selection"] == agy_run["selection"]

    claude_call, agy_call = fake_acp.calls()
    assert ("model", "sonnet") in claude_call["config_options"]
    assert ("effort", "high") in claude_call["config_options"]
    assert ("model", "gemini-3") in agy_call["config_options"]
    assert ("thought_level", "low") in agy_call["config_options"]


def test_launch_rechecks_the_executable_and_selection(fake_acp):
    assert [p.id for p in run_providers.discover_providers()[0]] == ["claude", "codex", "agy"]
    runner = runs.Runner()

    for bad in (
        RunSelection(provider="claude", model="haiku", effort="high"),
        RunSelection(provider="agy", model="gemini-unknown", effort="low"),
        RunSelection(provider="agy", model="gemini-3", effort="ultra"),
    ):
        with pytest.raises(runs.RunError) as error:
            runner.submit("write", "PDSS", 7, lambda: "the prompt", selection=bad)
        assert (error.value.reason, error.value.status) == ("invalid_selection", 400)

    agy_exe = fake_acp.bin_dir / "agy"
    agy_exe.write_text("#!/bin/sh\nprintf 'unrelated executable\\n'\n", encoding="utf-8")
    agy_exe.chmod(0o755)
    with pytest.raises(runs.RunError) as error:
        runner.submit(
            "write", "PDSS", 7, lambda: "the prompt", selection=RunSelection(provider="agy")
        )
    assert (error.value.reason, error.value.status) == ("incompatible_host", 503)

    agy_exe.unlink()
    with pytest.raises(runs.RunError) as error:
        runner.submit(
            "write", "PDSS", 7, lambda: "the prompt", selection=RunSelection(provider="agy")
        )
    assert (error.value.reason, error.value.status) == ("no_host", 503)
    assert fake_acp.calls() == []


def test_discovery_requires_acp_handshake(fake_acp):
    fake_acp.configure({"initialize_error": "not an ACP agent"})
    providers, reason = run_providers.discover_providers()
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(not p.available and p.reason == "incompatible_host" for p in providers)
    assert reason == "incompatible_host"


def test_write_run_is_isolated_and_allows_only_the_write_tools(fake_acp):
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "P", selection=RunSelection(provider="claude"))
    assert wait_until_ended(runner.view)["status"] == "done"

    (call,) = fake_acp.calls()
    assert call["mode"] == "default"
    assert call["meta"]["claudeCode"]["options"] == {
        "settingSources": [],
        "tools": [],
        "strictMcpConfig": True,
        "persistSession": False,
        "permissionMode": "default",
    }
    assert [srv["name"] for srv in call["mcp_servers"]] == ["groundly_page"]
    mcp_srv = call["mcp_servers"][0]
    assert mcp_srv["command"] == sys.executable
    assert mcp_srv["args"][:6] == ["-P", "-m", "groundly", "mcp", "--page-flow", "write"]
    assert "--page-subject" in mcp_srv["args"] and "PDSS" in mcp_srv["args"]
    assert "--page-outcome-file" in mcp_srv["args"]

    skill_text = call["system_prompt"]["content"][0]["text"]
    assert "name: groundly-questions" in skill_text

    allowed = run_flows.flow_tools("write")
    assert "topic" in allowed
    assert not {"remove_questions", "submit_tree", "review_answers"} & allowed


def test_grade_run_allows_only_the_grade_tools(fake_acp):
    runner = runs.Runner()
    runner.submit("grade", "PDSS", None, lambda: "P", selection=RunSelection(provider="claude"))
    assert wait_until_ended(runner.view)["status"] == "done"

    (call,) = fake_acp.calls()
    mcp_srv = call["mcp_servers"][0]
    assert mcp_srv["args"][:6] == ["-P", "-m", "groundly", "mcp", "--page-flow", "grade"]
    skill_text = call["system_prompt"]["content"][0]["text"]
    assert "name: groundly-grade" in skill_text
    assert "topic" not in run_flows.flow_tools("grade")
    assert run_flows.flow_tools("grade") == frozenset({"review_answers", "get_page"})


def test_prompts_carry_only_the_flow_the_subject_and_the_topic_id():
    leaf = runs.build_prompt("write", "apd", 27, big=False)
    big = runs.build_prompt("write", "apd", 3, big=True)
    grade = runs.build_prompt("grade", "apd", None, big=False)
    assert "groundly-questions" in leaf and "groundly-questions" in big
    assert "topic id 27" in leaf and "10 questions" in leaf
    assert "each subtopic of topic id 3" in big and "fewer than 10" in big
    assert "groundly-grade" in grade and "`remaining` is 0" in grade
    for p in (leaf, big, grade):
        assert '"apd"' in p and "verified" in p
        assert p.startswith("This is a page run.")


def test_reading_a_topic_is_a_plain_word_step():
    assert runs.Steps().feed(ToolStart("t1", "topic", {"topic_id": 27})) == [
        ("Reading the topic", False)
    ]


def test_isolation_denies_non_groundly_permission_and_aborts_on_violations(fake_acp):
    fake_acp.script(
        [
            permission("p-ok", "mcp__groundly_page__search", {"subject": "PDSS", "query": "locks"}),
            permission("p-bash", "Bash", {"command": "ls /"}),
            tool_call("t-ok", "mcp__groundly_page__search", {"subject": "PDSS", "query": "locks"}),
            tool_done("t-ok", {"hits": []}),
            message("Stored 0."),
        ]
    )
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed"
    assert run["error"]["reason"] == "isolation_violation"
    assert run["summary"] is None
    assert run["steps"] == ["[audit] Denied Bash"]
    assert run["isolation_result"] == {"status": "violated", "denied": ["Bash"], "unasked": []}
    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in fake_acp.logs()
        if entry.get("event") == "permission_response"
    }
    assert perm_logs["p-ok"] == {"outcome": "selected", "optionId": "allow-1"}
    assert perm_logs["p-bash"] == {"outcome": "selected", "optionId": "deny-1"}

    fake_acp.script(
        [
            tool_call("t-ok", "mcp__groundly_page__search", {"subject": "PDSS", "query": "locks"}),
            tool_done("t-ok", {"hits": []}),
            tool_call("t-bad", "run_command", {"command": "id"}),
            tool_done("t-bad"),
            message("Stored 0."),
        ]
    )
    second = _start(runner)
    run2 = _wait_until(runner.view, lambda r: r["id"] == second["id"] and r["status"] != "running")
    assert run2["status"] == "failed"
    assert run2["error"]["reason"] == "isolation_violation"
    assert run2["steps"] == ["Reading the course", "[audit] Unasked tool: run_command"]
    assert run2["isolation_result"] == {
        "status": "violated",
        "denied": [],
        "unasked": ["run_command"],
    }


def test_acp_handshake_error_fails_the_run(fake_acp):
    run_providers.discover_providers()
    fake_acp.configure({"new_session_error": "session rejected"})
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed"
    assert run["error"]["reason"] == "host_error"
    assert "session rejected" in run["error"]["detail"]
    assert run["steps"] == [] and run["summary"] is None


def test_steps_come_from_tool_names_and_counts_never_model_text():
    s = runs.Steps()
    assert s.feed(DeltaChunk("text", "I will now write <script>")) == []
    assert s.feed(ToolStart("t1", "search", {})) == [("Reading the course", False)]
    assert s.feed(ToolStart("t2", "search", {})) == []  # consecutive repeats collapse
    assert s.feed(ToolStart("t3", "submit_questions", {"questions": [1, 2, 3]})) == [
        ("Submitting 3 questions", False)
    ]
    assert s.feed(
        ToolEnd("t3", "submit_questions", {"accepted": [{}, {}], "rejected": [{}]}, False)
    ) == [("2 stored, 1 rejected", True)]
    assert s.feed(ToolStart("t4", "review_answers", {"reviews": [1, 2]})) == [
        ("Recording 2 verdicts", False)
    ]
    assert s.feed(
        ToolEnd("t4", "review_answers", {"recorded": [7, 8], "awaiting": [], "remaining": 0}, False)
    ) == [("2 verdicts recorded", True)]
    assert s.feed(ToolEnd("t9", "search", None, True)) == [("A tool call failed", False)]
    assert s.feed(AuditViolation("Bash", "denied")) == [("[audit] Denied Bash", False)]


def test_steps_read_a_result_wrapped_as_result():
    s = runs.Steps()
    s.feed(ToolStart("t1", "submit_questions", {"questions": [1]}))
    assert s.feed(
        ToolEnd("t1", "submit_questions", {"result": {"accepted": [{}], "rejected": []}}, False)
    ) == [("1 stored, 0 rejected", True)]


def test_summary_caps_at_max_chars_and_auth_error_maps_to_host_error(fake_acp):
    fake_acp.script([message("x" * 5000)])
    runner = runs.Runner()
    _start(runner)
    done = wait_until_ended(runner.view)
    assert done["status"] == "done"
    assert done["summary"] == "x" * runs.MAX_SUMMARY_CHARS

    fake_acp.script([], auth_error="Please run /login")
    second = runner.submit("write", "PDSS", 8, lambda: "the prompt")
    failed = _wait_until(
        runner.view, lambda r: r["id"] == second["id"] and r["status"] != "running"
    )
    assert failed["status"] == "failed"
    assert failed["error"]["reason"] == "host_error"
    assert "Please run /login" in failed["error"]["detail"]


# --- the Runner: one process, read on a thread, fail closed ---------------------------------


def _start(runner, kind="write"):
    return runner.submit(kind, "PDSS", 7, lambda: "the prompt")


def test_a_run_reads_steps_and_summary_then_ends_done(fake_acp, tmp_path):
    fake_acp.script(
        [
            tool_call("t1", "mcp__groundly_page__search"),
            tool_done("t1", {"hits": []}),
            message("Stored 10."),
        ]
    )
    runner = runs.Runner()
    started = _start(runner)
    assert started["status"] == "running" and started["kind"] == "write"
    run = wait_until_ended(runner.view)
    assert (run["status"], run["steps"], run["summary"], run["error"]) == (
        "done",
        ["Reading the course"],
        "Stored 10.",
        None,
    )
    (call,) = fake_acp.calls()
    assert Path(call["cwd"]).resolve() == (tmp_path / "home" / ".host-run").resolve()
    assert call["prompt"] == "the prompt"


# --- the queue: one working, the rest wait in click order ----------------------------------


def _eventually(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition never held"
        time.sleep(0.02)


def _working(runner) -> dict:
    """Start a run and wait until it passed ACP handshake, so the fake recorded its launch."""
    started = _start(runner)
    _wait_until(runner.view, lambda r: r["phase"] == "thinking")
    return started


def _prompts(fake_acp) -> list[str]:
    return [c["prompt"] for c in fake_acp.calls()]


def _refused_at_start(reason="nothing_to_write"):
    """A prepare that passes at click and fails its re-check at the front of the queue."""
    seen = []

    def prepare():
        seen.append(1)
        if len(seen) > 1:
            raise runs.RunError(reason, "no longer applies", 409)
        return "never spawned"

    return prepare


def test_a_click_while_working_queues_and_starts_after_the_run_ends(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        first = _working(runner)
        assert first["status"] == "running"
        second = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        assert second["status"] == "queued" and second["id"] == first["id"] + 1
        assert [q["id"] for q in runner.queue_view()] == [second["id"]]
        runner.stop()
        _wait_until(runner.view, lambda r: r["id"] == second["id"] and r["status"] == "running")
        assert runner.queue_view() == []
        _eventually(
            lambda: len(fake_acp.calls()) == 2 and fake_acp.calls()[1]["prompt"] is not None
        )
        assert _prompts(fake_acp) == ["the prompt", "grade prompt"]
        recent = runner.recent_view()
        assert recent[0]["id"] == first["id"] and recent[0]["status"] == "stopped"
        assert recent[0]["steps"] == [] and recent[0]["thought"] == ""
    finally:
        runner.shutdown()


def test_the_queue_drains_in_click_order_through_failure_timeout_and_stop(
    fake_acp, monkeypatch, tmp_path
):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}"], exit_code=3)  # run 1 fails once released
    runner = runs.Runner()
    try:
        one = runner.submit("write", "PDSS", 1, lambda: "p1")
        two = runner.submit("write", "PDSS", 2, lambda: "p2")
        three = runner.submit("write", "PDSS", 3, lambda: "p3")
        _wait_until(runner.view, lambda r: r["phase"] == "thinking")  # run 1 read its script
        fake_acp.script(["SLEEP"])
        monkeypatch.setattr(runs, "RUN_TIMEOUT_S", 1.0)
        gate.write_text("1")
        _wait_until(runner.view, lambda r: r["id"] == two["id"])
        monkeypatch.setattr(runs, "RUN_TIMEOUT_S", 600)  # run 2 keeps its 1 s limit
        _wait_until(runner.view, lambda r: r["id"] == three["id"] and r["status"] == "running")
        _eventually(
            lambda: len(fake_acp.calls()) == 3 and fake_acp.calls()[2]["prompt"] is not None
        )
        runner.stop()
        outcomes = [
            (r["id"], r["status"], r["error"] and r["error"]["reason"])
            for r in runner.recent_view()
        ]
        assert outcomes == [
            (three["id"], "stopped", None),
            (two["id"], "failed", "timeout"),
            (one["id"], "failed", "host_exit"),
        ]
        assert _prompts(fake_acp) == ["p1", "p2", "p3"]
    finally:
        runner.shutdown()


def test_duplicates_are_refused_but_a_retry_after_settling_queues(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        _start(runner)
        with pytest.raises(runs.RunError) as e:
            _start(runner)
        assert (e.value.reason, e.value.status) == ("already_queued", 409)
        assert runner.submit("grade", "PDSS", None, lambda: "g")["status"] == "queued"
        with pytest.raises(runs.RunError) as e:
            runner.submit("grade", "PDSS", None, lambda: "g")
        assert (e.value.reason, e.value.status) == ("already_queued", 409)
        assert runner.submit("write", "PDSS", 8, lambda: "w8")["status"] == "queued"
    finally:
        runner.shutdown()

    fake_acp.script([message("Stored."), "LINGER"])  # settles, then lingers
    lingering = runs.Runner()
    try:
        _start(lingering)
        assert wait_until_ended(lingering.view)["status"] == "done"
        assert _start(lingering)["status"] == "queued"
    finally:
        lingering.shutdown()


def test_the_eleventh_waiting_item_is_refused_queue_full(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        assert runner.submit("write", "PDSS", 100, lambda: "p")["status"] == "running"
        _wait_until(runner.view, lambda r: r["phase"] == "thinking")
        for topic in range(1, runs.QUEUE_MAX + 1):
            assert runner.submit("write", "PDSS", topic, lambda: "p")["status"] == "queued"
        with pytest.raises(runs.RunError) as e:
            runner.submit("write", "PDSS", 11, lambda: "p")
        assert (e.value.reason, e.value.status) == ("queue_full", 409)
        assert len(runner.queue_view()) == runs.QUEUE_MAX
        assert len(fake_acp.calls()) == 1
    finally:
        runner.shutdown()


def test_the_next_item_waits_for_the_last_process_to_exit(fake_acp):
    fake_acp.script([message("Stored."), "LINGER"])  # settles, then lingers
    fake_acp.record_pids()
    runner = runs.Runner()
    try:
        _start(runner)
        agent_pid, _ = fake_acp.pids()
        assert wait_until_ended(runner.view)["status"] == "done"
        second = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        assert second["status"] == "queued"
        time.sleep(0.3)
        assert [q["id"] for q in runner.queue_view()] == [second["id"]]
        assert len(fake_acp.calls()) == 1
        runner.stop()  # ends the lingering process
        assert gone(agent_pid)
        _wait_until(runner.view, lambda r: r["id"] == second["id"])
    finally:
        runner.shutdown()


def test_an_item_that_fails_its_recheck_goes_to_recent_and_the_next_starts(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        _working(runner)
        mapped = runner.submit("map", "PDSS", None, _refused_at_start("map_already_exists"))
        third = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        runner.stop()
        _wait_until(runner.view, lambda r: r["id"] == third["id"] and r["status"] == "running")
        failed = runner.recent_view()[0]
        assert (failed["id"], failed["kind"], failed["status"]) == (mapped["id"], "map", "failed")
        assert failed["error"] == {"reason": "map_already_exists", "detail": "no longer applies"}
        _eventually(
            lambda: len(fake_acp.calls()) == 2 and fake_acp.calls()[1]["prompt"] is not None
        )
        assert _prompts(fake_acp) == ["the prompt", "grade prompt"]
    finally:
        runner.shutdown()


def test_a_queue_of_items_that_all_fail_their_recheck_drains_without_spawning(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        first = _working(runner)
        for topic in (1, 2, 3):
            runner.submit("write", "PDSS", topic, _refused_at_start())
        runner.stop()
        _eventually(lambda: len(runner.recent_view()) == 4)
        assert runner.queue_view() == [] and runner.view()["id"] == first["id"]
        assert [r["status"] for r in runner.recent_view()] == ["failed"] * 3 + ["stopped"]
        assert len(fake_acp.calls()) == 1
    finally:
        runner.shutdown()


def test_a_vanished_agent_fails_the_queued_item_into_recent(fake_acp, monkeypatch):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        first = _working(runner)
        queued = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
        runner.stop()
        _eventually(lambda: len(runner.recent_view()) == 2)
        failed = runner.recent_view()[0]
        assert (failed["id"], failed["status"]) == (queued["id"], "failed")
        assert failed["error"]["reason"] == "no_host"
        assert runner.view()["id"] == first["id"] and len(fake_acp.calls()) == 1
    finally:
        runner.shutdown()


def test_prepare_is_called_at_click_and_again_at_start(fake_acp):
    fake_acp.script(["SLEEP"])
    counts = {"now": 0, "later": 0}

    def counted(key):
        def prepare():
            counts[key] += 1
            return key

        return prepare

    runner = runs.Runner()
    try:
        runner.submit("write", "PDSS", 1, counted("now"))
        _wait_until(runner.view, lambda r: r["phase"] == "thinking")
        queued = runner.submit("write", "PDSS", 2, counted("later"))
        assert counts == {"now": 1, "later": 1}
        runner.stop()
        _wait_until(runner.view, lambda r: r["id"] == queued["id"])
        assert counts == {"now": 1, "later": 2}
    finally:
        runner.shutdown()


def test_remove_takes_a_waiting_item_off_and_nothing_else(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    try:
        first = _working(runner)
        queued = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        assert runner.remove(queued["id"]) is True
        assert runner.remove(queued["id"]) is False
        assert runner.remove(first["id"]) is False and runner.remove(999) is False
        assert runner.queue_view() == []
        runner.stop()
        time.sleep(0.3)
        assert runner.view()["id"] == first["id"] and len(fake_acp.calls()) == 1
    finally:
        runner.shutdown()


def test_an_item_rechecking_at_the_front_can_still_be_removed(fake_acp):
    fake_acp.script(["SLEEP"])
    checking, release = threading.Event(), threading.Event()
    calls = []

    def prepare():
        calls.append(1)
        if len(calls) > 1:
            checking.set()
            release.wait()
        return "grade prompt"

    runner = runs.Runner()
    try:
        _working(runner)
        queued = runner.submit("grade", "PDSS", None, prepare)
        next_up = runner.submit("write", "PDSS", 8, lambda: "next prompt")
        threading.Thread(target=runner.stop, daemon=True).start()
        assert checking.wait(5)
        assert [q["id"] for q in runner.queue_view()] == [queued["id"], next_up["id"]]
        assert runner.queue_view()[0]["status"] == "queued"
        with pytest.raises(runs.RunError) as e:
            runner.submit("grade", "PDSS", None, lambda: "duplicate prompt")
        assert e.value.reason == "already_queued"
        assert runner.remove(queued["id"]) is True
        assert [q["id"] for q in runner.queue_view()] == [next_up["id"]]
        release.set()
        _wait_until(runner.view, lambda r: r["id"] == next_up["id"])
        _eventually(
            lambda: len(fake_acp.calls()) == 2 and fake_acp.calls()[1]["prompt"] is not None
        )
        assert _prompts(fake_acp) == ["the prompt", "next prompt"]
        assert runner.queue_view() == []
    finally:
        release.set()
        runner.shutdown()


def test_advance_holds_its_reservation_through_a_spawn_failure(fake_acp, monkeypatch):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    spawn = runner._spawn_locked
    held = []

    def fail_one(run_id, kind, subject, topic_id, prompt, driver, selection, path_env):
        if topic_id == 8:
            held.append(runner._starting is not None and runner._starting["run"]["id"] == run_id)
            raise runs.RunError("host_start_failed", "test spawn failure", 503)
        return spawn(run_id, kind, subject, topic_id, prompt, driver, selection, path_env)

    monkeypatch.setattr(runner, "_spawn_locked", fail_one)
    try:
        _working(runner)
        rejected = runner.submit("write", "PDSS", 8, lambda: "fails to spawn")
        next_up = runner.submit("write", "PDSS", 9, lambda: "next prompt")
        runner.stop()
        _wait_until(runner.view, lambda run: run["id"] == next_up["id"])
        assert held == [True]
        assert runner.recent_view()[0]["id"] == rejected["id"]
    finally:
        runner.shutdown()


def test_a_check_that_breaks_fails_its_item_with_a_fixed_detail(fake_acp):
    fake_acp.script(["SLEEP"])
    calls = []

    def prepare():
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("/Users/someone/private/store.db is odd")
        return "p"

    runner = runs.Runner()
    try:
        _working(runner)
        queued = runner.submit("grade", "PDSS", None, prepare)
        runner.stop()
        _eventually(lambda: len(runner.recent_view()) == 2)
        failed = runner.recent_view()[0]
        assert failed["id"] == queued["id"]
        assert failed["error"] == {"reason": "start_failed", "detail": "the run could not start"}
    finally:
        runner.shutdown()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_the_next_item_starts_even_if_the_reader_tail_breaks(fake_acp, tmp_path, monkeypatch):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}", message("Done.")])
    real_tail, broke = acp_driver.AcpRunHandle.stderr_tail, []

    def tail_once(self, max_bytes=500):
        if not broke:
            broke.append(1)
            raise RuntimeError("tail broke")
        return real_tail(self, max_bytes)

    runner = runs.Runner()
    try:
        _working(runner)
        queued = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        monkeypatch.setattr(acp_driver.AcpRunHandle, "stderr_tail", tail_once)
        gate.write_text("1")
        _wait_until(runner.view, lambda r: r["id"] == queued["id"])
        assert broke == [1]
    finally:
        runner.shutdown()


def test_concurrent_submits_spawn_one_process(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    barrier = threading.Barrier(8)
    results: list[dict] = []

    def click(topic):
        barrier.wait()
        results.append(runner.submit("write", "PDSS", topic, lambda: "p"))

    threads = [threading.Thread(target=click, args=(t,)) for t in range(1, 9)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(r["status"] for r in results) == ["queued"] * 7 + ["running"]
        assert len({r["id"] for r in results}) == 8
        _eventually(lambda: len(fake_acp.calls()) == 1)
        time.sleep(0.2)
        assert len(fake_acp.calls()) == 1
    finally:
        runner.shutdown()


def test_shutdown_drops_the_queue_and_spawns_nothing_more(fake_acp):
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    _working(runner)
    runner.submit("write", "PDSS", 1, lambda: "p")
    runner.submit("grade", "PDSS", None, lambda: "g")
    runner.shutdown()
    assert runner.queue_view() == []
    time.sleep(0.5)
    assert len(fake_acp.calls()) == 1


def test_a_click_after_shutdown_is_refused_and_spawns_nothing(fake_acp):
    runner = runs.Runner()
    runner.shutdown()
    with pytest.raises(runs.RunError) as e:
        _start(runner)
    assert (e.value.reason, e.value.status) == ("page_closing", 503)
    assert runner.view() is None and runner.queue_view() == []
    time.sleep(0.3)
    assert fake_acp.calls() == []


def test_recent_keeps_the_last_ten_newest_first(fake_acp):
    runner = runs.Runner()
    try:
        runner.submit("write", "PDSS", 1, lambda: "p")
        for topic in range(2, runs.QUEUE_MAX + 2):
            runner.submit("write", "PDSS", topic, lambda: "p")
        _wait_until(
            runner.view, lambda r: r["topic_id"] == runs.QUEUE_MAX + 1 and r["status"] == "done"
        )
        last = runner.submit("write", "PDSS", 99, lambda: "p")
        _wait_until(runner.view, lambda r: r["id"] == last["id"] and r["status"] == "done")
        recent = runner.recent_view()
        assert len(recent) == runs.RECENT_MAX
        assert [r["id"] for r in recent] == list(
            range(last["id"], last["id"] - runs.RECENT_MAX, -1)
        )
    finally:
        runner.shutdown()


def test_first_click_errors_stay_synchronous_and_record_nothing(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    runner = runs.Runner()
    with pytest.raises(runs.RunError) as e:
        _start(runner)
    assert (e.value.reason, e.value.status) == ("no_host", 503)
    assert runner.recent_view() == [] and runner.view() is None and runner.queue_view() == []


def test_exit_without_result_fails_with_code_and_stderr_tail(fake_acp):
    fake_acp.script([tool_call("t1", "mcp__groundly_page__search")], exit_code=3, stderr="boom")
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed"
    assert run["error"] == {
        "reason": "host_exit",
        "detail": "Claude Code exited with code 3: boom",
    }
    assert run["steps"] == ["Reading the course"]


def test_a_login_error_result_is_the_error_shown(fake_acp):
    fake_acp.script([], auth_error="Please run claude auth login")
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed"
    assert run["error"]["reason"] == "host_error"
    assert "Authentication required" in run["error"]["detail"]
    assert "Please run claude auth login" in run["error"]["detail"]


def test_an_unexpected_driver_error_fails_the_run_instead_of_hanging(fake_acp, monkeypatch):
    fake_acp.script(["SLEEP"])

    def broken_events(self):
        yield ReadyEvent()
        raise RuntimeError("corrupt ACP frame")

    monkeypatch.setattr(acp_driver.AcpRunHandle, "events", broken_events)
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed" and run["error"]["reason"] == "host_error"
    assert "corrupt ACP frame" in run["error"]["detail"]


def test_many_tool_calls_cap_steps_and_bad_outcome_rows_are_skipped(fake_acp):
    steps: list[dict] = [
        {"type": "write_outcome", "lines": ["not json", "[1, 2]", "{" * 500]},
    ]
    for i in range(60):
        steps.append(tool_call(f"s{i}", "mcp__groundly_page__search"))
        steps.append(tool_done(f"s{i}", {"hits": []}))
        steps.append(tool_call(f"g{i}", "mcp__groundly_page__get_page"))
        steps.append(tool_done(f"g{i}", {"page": i}))
    steps.append(message("Done."))
    fake_acp.script(steps)
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "done" and run["summary"] == "Done."
    assert len(run["steps"]) == runs.MAX_STEPS


def test_agent_stderr_goes_to_no_file(fake_acp, tmp_path):
    # Debug output is never a Groundly-written file (docs/infrastructure/security.md §5).
    fake_acp.script([], exit_code=3, stderr="boom")
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["error"]["detail"] == "Claude Code exited with code 3: boom"
    assert list((tmp_path / "home" / ".host-run").iterdir()) == []


def test_stop_ends_running_as_stopped(fake_acp):
    fake_acp.script([tool_call("t1", "mcp__groundly_page__search"), "SLEEP"])
    fake_acp.record_pids()
    runner = runs.Runner()
    _start(runner)
    agent_pid, _ = fake_acp.pids()
    stopped = runner.stop()
    assert stopped["status"] == "stopped"
    assert gone(agent_pid)
    assert wait_until_ended(runner.view)["status"] == "stopped"


def test_stop_with_nothing_running_returns_the_last_run(fake_acp):
    runner = runs.Runner()
    assert runner.stop() is None
    _start(runner)
    done = wait_until_ended(runner.view)
    assert runner.stop() == done


def test_timeout_fails_naming_the_timeout(fake_acp, monkeypatch):
    monkeypatch.setattr(runs, "RUN_TIMEOUT_S", 0.5)
    fake_acp.script(["SLEEP"])
    runner = runs.Runner()
    _start(runner)
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed" and run["error"]["reason"] == "timeout"
    assert "limit" in run["error"]["detail"]


def test_shutdown_kills_agent_and_its_children(fake_acp):
    fake_acp.script(["SLEEP"])
    fake_acp.record_pids()
    runner = runs.Runner()
    _start(runner)
    agent_pid, child_pid = fake_acp.pids()
    runner.shutdown()
    assert gone(agent_pid) and gone(child_pid)


def test_children_agent_leaves_behind_are_ended_when_it_exits(fake_acp):
    fake_acp.record_pids()  # the fake starts a child and exits without waiting for it
    runner = runs.Runner()
    _start(runner)
    agent_pid, child_pid = fake_acp.pids()
    assert wait_until_ended(runner.view)["status"] == "done"
    assert gone(agent_pid) and gone(child_pid)


def test_stream_tracker_tracks_partial_deltas_and_ignores_tool_arguments():
    tracker = runs.StreamTracker()
    assert tracker.feed(ReadyEvent()) == [runs.PhaseEvent("thinking", None)]
    assert tracker.feed(DeltaBlockStart("thinking")) == [
        runs.PhaseEvent("thinking", None),
        runs.DeltaEvent("thinking", "", reset=True),
    ]
    tracker.feed(DeltaChunk("thinking", "Checking "))
    tracker.feed(DeltaChunk("thinking", "slides.\nNext line."))
    assert tracker.thought == "Checking slides.\nNext line."
    assert tracker.thought_channel == "thinking"

    # Flips phase immediately on ToolStart and transitions back on ToolEnd
    assert tracker.feed(ToolStart("q1", "submit_questions", {"questions": []})) == [
        runs.PhaseEvent("writing", "Drafting questions")
    ]
    assert tracker.thought == "Checking slides.\nNext line."
    assert tracker.feed(
        ToolEnd("q1", "submit_questions", {"accepted": [{}], "rejected": []}, False)
    ) == [runs.PhaseEvent("thinking", None)]

    # review_answers without reviews is reading; with reviews is writing
    assert tracker.feed(ToolStart("r0", "review_answers", {})) == [
        runs.PhaseEvent("reading", "Reviewing answers")
    ]
    assert tracker.feed(ToolStart("r1", "review_answers", {"reviews": [1]})) == [
        runs.PhaseEvent("writing", "Reviewing answers")
    ]
    tracker.reset_settled()
    assert (tracker.phase, tracker.active_tool, tracker.thought, tracker.thought_channel) == (
        None,
        None,
        "",
        None,
    )


def test_stream_tracker_caps_thought_at_max_stream_chars():
    tracker = runs.StreamTracker()
    tracker.feed(ReadyEvent())
    tracker.feed(DeltaBlockStart("text"))
    tracker.feed(DeltaChunk("text", "a" * (runs.MAX_STREAM_CHARS + 50)))
    assert len(tracker.thought) == runs.MAX_STREAM_CHARS
    assert tracker.thought == "a" * runs.MAX_STREAM_CHARS


def test_steps_refresh_flag_triggers_only_on_nonempty_gate_writes():
    s = runs.Steps()
    assert s.feed(DeltaChunk("text", "10 stored")) == []
    assert s.feed(ToolStart("q0", "submit_questions", {"questions": []})) == [
        ("Submitting 0 questions", False)
    ]
    assert s.feed(ToolEnd("q0", "submit_questions", {"accepted": [], "rejected": [{}]}, False)) == [
        ("0 stored, 1 rejected", False)
    ]
    assert s.feed(ToolStart("q1", "submit_questions", {"questions": [1]})) == [
        ("Submitting 1 questions", False)
    ]
    assert s.feed(ToolEnd("q1", "submit_questions", {"accepted": [{}], "rejected": []}, False)) == [
        ("1 stored, 0 rejected", True)
    ]
    assert s.feed(ToolStart("r0", "review_answers", {})) == [
        ("Reading answers awaiting review", False)
    ]
    assert s.feed(ToolEnd("r0", "review_answers", {"awaiting": [], "remaining": 0}, False)) == []
    assert s.feed(ToolStart("r1", "review_answers", {"reviews": [1]})) == [
        ("Recording 1 verdicts", False)
    ]
    assert s.feed(ToolEnd("r1", "review_answers", {"recorded": [1], "remaining": 0}, False)) == [
        ("1 verdicts recorded", True)
    ]


def test_handshake_failure_before_ready_fails_closed(fake_acp):
    fake_acp.configure({"initialize_error": "protocol mismatch"})
    runner = runs.Runner()
    with pytest.raises(runs.RunError) as exc:
        runner.submit("write", "PDSS", 7, lambda: "the prompt")
    assert exc.value.reason == "incompatible_host"
    assert runner.view() is None

    # Already-discovered binary whose session subsequently rejects new_session fails closed
    fake_acp.configure({})
    run_providers.discover_providers()
    fake_acp.configure({"new_session_error": "session failed", "steps": [message("hello")]})
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    run = wait_until_ended(runner.view)
    assert run["status"] == "failed" and run["error"]["reason"] == "host_error"
    assert run["phase"] is None and run["thought"] == ""


def test_run_tracks_and_clears_phase_and_thought_on_settlement(fake_acp):
    fake_acp.script(
        [
            thought("Thinking..."),
            tool_call("t1", "mcp__groundly_page__search"),
            tool_done("t1", {"hits": []}),
            message("Stored 10."),
        ]
    )
    runner = runs.Runner()
    started = runner.submit("write", "PDSS", 7, lambda: "the prompt")
    assert (started["phase"], started["active_tool"], started["thought"]) == (
        "starting",
        None,
        "",
    )
    done = wait_until_ended(runner.view)
    assert (
        done["status"],
        done["phase"],
        done["active_tool"],
        done["thought"],
        done["thought_channel"],
    ) == ("done", None, None, "", None)


def _wait_until(view, predicate, timeout=10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = view()
        if run and predicate(run):
            return run
        time.sleep(0.02)
    raise AssertionError(f"condition not met within {timeout}s: {view()}")


def test_stop_and_exit_clear_live_phase_and_thought(fake_acp):
    fake_acp.script([thought("Working..."), "SLEEP"])
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        live = _wait_until(
            runner.view,
            lambda r: (
                r["thought"] == "Working..."
                and r["phase"] == "thinking"
                and r["thought_channel"] == "thinking"
            ),
        )
        assert live["active_tool"] is None
        stopped = runner.stop()
    finally:
        runner.shutdown()
    assert stopped is not None
    assert (
        stopped["status"],
        stopped["phase"],
        stopped["active_tool"],
        stopped["thought"],
        stopped["thought_channel"],
    ) == ("stopped", None, None, "", None)

    fake_acp.script([tool_call("q1", "mcp__groundly_page__submit_questions"), "SLEEP"])
    runner_tool = runs.Runner()
    runner_tool.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        live_tool = _wait_until(
            runner_tool.view,
            lambda r: r["phase"] == "writing" and r["active_tool"] == "Drafting questions",
        )
        assert live_tool["status"] == "running"
        stopped_tool = runner_tool.stop()
    finally:
        runner_tool.shutdown()
    assert stopped_tool is not None
    assert (
        stopped_tool["status"],
        stopped_tool["phase"],
        stopped_tool["active_tool"],
        stopped_tool["thought"],
        stopped_tool["thought_channel"],
    ) == ("stopped", None, None, "", None)

    fake_acp.script([message("Partial...")], exit_code=2, stderr="crashed")
    runner2 = runs.Runner()
    runner2.submit("write", "PDSS", 7, lambda: "the prompt")
    ended = wait_until_ended(runner2.view)
    assert (
        ended["status"],
        ended["phase"],
        ended["active_tool"],
        ended["thought"],
        ended["thought_channel"],
    ) == ("failed", None, None, "", None)


async def _await_init(runner: runs.Runner, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = runner.view()
        if snap is not None and snap["phase"] == "thinking":
            return snap
        await asyncio.sleep(0.01)
    raise AssertionError(f"run did not pass handshake within {timeout}s: {runner.view()}")


async def test_runner_subscribe_fans_out_coalesced_deltas_before_phase_and_step(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script(
        [
            f"WAIT:{gate}",
            thought("One "),
            thought("two"),
            tool_call("t1", "mcp__groundly_page__search"),
            tool_done("t1", {"hits": []}),
            message("Done."),
        ]
    )
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q1 = runner.subscribe(loop)
        snap = initial["run"]
        _, q2 = runner.subscribe(loop)
        assert snap is not None and q1 is not None and q2 is not None
        gate.write_text("1")
        events1 = []
        while (item := await asyncio.wait_for(q1.get(), timeout=5.0)) is not None:
            events1.append(item)
        events2 = []
        while (item := await asyncio.wait_for(q2.get(), timeout=5.0)) is not None:
            events2.append(item)
        assert events1 == events2
        names = [name for name, _ in events1]
        assert "delta" in names and "step" in names and names[-1] == "done"
        assert names.index("delta") < names.index("step")
        deltas = [
            data for name, data in events1 if name == "delta" and data["channel"] == "thinking"
        ]
        assert "".join(d["text"] for d in deltas) == "One two"
        assert events1[-1][1]["status"] == "done" and events1[-1][1]["summary"] == "Done."
    finally:
        runner.shutdown()


async def test_subscriber_queue_overflow_emits_snapshot_resync_without_blocking(
    fake_acp, monkeypatch
):
    monkeypatch.setattr(runs, "SUBSCRIBER_QUEUE_MAX", 2)
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        _, q = runner.subscribe(loop)
        assert q is not None
        for i in range(10):
            runner._publish(
                "delta",
                {"id": 1, "channel": "text", "text": str(i), "reset": False},
                snapshot_fallback={"id": 1, "i": i},
            )
        await asyncio.sleep(0.05)
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        assert any(name == "snapshot" for name, _ in items)
        assert len(items) <= 2
    finally:
        runner.shutdown()


async def test_subscriber_queue_overflow_also_resyncs_the_waiting_list(fake_acp, monkeypatch):
    monkeypatch.setattr(runs, "SUBSCRIBER_QUEUE_MAX", 2)
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    try:
        first = _working(runner)
        queued = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        _, q = runner.subscribe(loop)
        assert q is not None
        for i in range(10):
            runner._publish(
                "delta", {"id": first["id"], "channel": "text", "text": str(i), "reset": False}
            )
        await asyncio.sleep(0.05)
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        assert [name for name, _ in items] == ["snapshot", "queue"]
        assert items[0][1]["id"] == first["id"]
        assert items[1][1] == {"queue": [queued], "recent": []}
    finally:
        runner.shutdown()


async def test_an_overflow_resync_after_done_lists_the_settled_run_in_recent(fake_acp, monkeypatch):
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    sent = []
    real_enqueue = runs.Runner._enqueue

    def record(queue, event_name, data, snapshot_fallback=None, queue_fallback=None):
        sent.append((event_name, queue_fallback))
        real_enqueue(queue, event_name, data, snapshot_fallback, queue_fallback)

    monkeypatch.setattr(runs.Runner, "_enqueue", staticmethod(record))
    try:
        first = _working(runner)
        runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        _, q = runner.subscribe(loop)
        assert q is not None
        runner.stop()
        await asyncio.sleep(0.05)
        done = next(fallback for name, fallback in sent if name == "done")
        assert done is not None and done["recent"][0]["id"] == first["id"]
    finally:
        runner.shutdown()


async def test_shutdown_pushes_sentinel_and_wakes_subscribers(fake_acp):
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        _, q = runner.subscribe(loop)
        assert q is not None
        runner.shutdown()
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=2.0)) is not None:
            items.append(item)
        assert items[-1][0] == "done" and items[-1][1]["status"] == "stopped"
    finally:
        runner.shutdown()


async def test_delta_coalescer_flushes_after_40ms_while_process_pauses(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}", thought("One "), thought("two"), "SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q = runner.subscribe(loop)
        snap = initial["run"]
        assert snap is not None and q is not None
        gate.write_text("1")
        deltas = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            item = await asyncio.wait_for(q.get(), timeout=2.0)
            assert item is not None
            name, data = item
            if name == "delta":
                deltas.append(data)
                break
        assert deltas == [
            {"id": snap["id"], "channel": "thinking", "text": "One two", "reset": True}
        ]
        assert runner.view()["status"] == "running"
    finally:
        runner.shutdown()


async def test_channel_switch_and_reset_flush_prior_buffered_deltas(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}", thought("Think"), message("Say")])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        _, q = runner.subscribe(loop)
        assert q is not None
        gate.write_text("1")
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=5.0)) is not None:
            items.append(item)
        deltas = [data for name, data in items if name == "delta"]
        assert [(d["channel"], d["text"], d["reset"]) for d in deltas] == [
            ("thinking", "Think", True),
            ("text", "Say", True),
        ]
        assert items[-1][0] == "done"
    finally:
        runner.shutdown()


async def test_step_refresh_attaches_only_to_gate_result_step(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script(
        [
            f"WAIT:{gate}",
            tool_call("t1", "mcp__groundly_page__search"),
            tool_call("t2", "mcp__groundly_page__submit_questions", {"questions": [1]}),
            tool_done("t1", "boom", is_error=True, status="failed"),
            tool_done("t2", {"accepted": [{}], "rejected": []}),
            message("Stored 1."),
        ]
    )
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q = runner.subscribe(loop)
        snap = initial["run"]
        assert snap is not None and q is not None
        gate.write_text("1")
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=5.0)) is not None:
            items.append(item)
        step_events = [data for name, data in items if name == "step"]
        assert [(e["step"], e["refresh"]) for e in step_events] == [
            ("Reading the course", False),
            ("Submitting 1 questions", False),
            ("A tool call failed", False),
            ("1 stored, 0 rejected", True),
        ]
    finally:
        runner.shutdown()


async def test_subscribe_lifecycle_unsubscribe_and_closed_loop_handling(fake_acp, monkeypatch):
    monkeypatch.setattr(runs, "SUBSCRIBER_QUEUE_MAX", 2)
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    assert runner.subscribe(loop) == ({"run": None, "queue": [], "recent": []}, None)

    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        closed_loop = asyncio.new_event_loop()
        closed_loop.close()
        _, q_closed = runner.subscribe(closed_loop)
        initial, q_live = runner.subscribe(loop)
        snap = initial["run"]
        _, q_unsub = runner.subscribe(loop)
        assert (
            snap is not None and q_closed is not None and q_live is not None and q_unsub is not None
        )

        runner.unsubscribe(loop, q_unsub)
        runner._publish("delta", {"id": snap["id"], "channel": "text", "text": "a", "reset": False})
        runner._publish("delta", {"id": snap["id"], "channel": "text", "text": "b", "reset": False})
        runner._publish("delta", {"id": snap["id"], "channel": "text", "text": "c", "reset": False})
        runner.stop()
        assert q_unsub.empty()
        items = []
        while (item := await asyncio.wait_for(q_live.get(), timeout=2.0)) is not None:
            items.append(item)
        assert items[-1][0] == "done" and items[-1][1]["status"] == "stopped"
        initial, q_after = runner.subscribe(loop)
        settled = initial["run"]
        assert settled is not None and settled["status"] == "stopped" and q_after is None
    finally:
        runner.shutdown()


async def test_stop_race_after_result_emits_single_done_and_sentinel(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}", message("Stored."), "LINGER"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        _, q = runner.subscribe(loop)
        assert q is not None
        gate.write_text("1")
        await asyncio.to_thread(wait_until_ended, runner.view)
        runner.stop()
        runner.shutdown()
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=2.0)) is not None:
            items.append(item)
        done_events = [data for name, data in items if name == "done"]
        assert len(done_events) == 1
        assert done_events[0]["status"] == "done"
        assert done_events[0]["summary"] == "Stored."
    finally:
        runner.shutdown()


async def test_subscribe_mid_coalesce_flushes_pending_delta_without_duplication(
    fake_acp, tmp_path, monkeypatch
):
    gate1 = tmp_path / "gate1"
    gate2 = tmp_path / "gate2"
    gate3 = tmp_path / "gate3"
    fake_acp.script(
        [
            f"WAIT:{gate1}",
            thought("One "),
            f"WAIT:{gate2}",
            thought("two"),
            f"WAIT:{gate3}",
            thought("three"),
            message("Done."),
        ]
    )
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        _, q1 = runner.subscribe(loop)
        assert q1 is not None
        gate1.write_text("1")

        first = await asyncio.wait_for(q1.get(), timeout=2.0)
        assert first is not None and first[0] == "delta" and first[1]["text"] == "One "

        # Hold the next reset=False delta ("two") buffered in _pending_delta while q2 subscribes
        monkeypatch.setattr(runs, "DELTA_COALESCE_S", 5.0)
        gate2.write_text("1")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            view = runner.view()
            if view is not None and view["thought"] == "One two":
                break
            await asyncio.sleep(0.01)
        assert runner.view()["thought"] == "One two"

        initial, q2 = runner.subscribe(loop)
        snap2 = initial["run"]
        assert snap2 is not None and q2 is not None
        assert snap2["thought"] == "One two"

        monkeypatch.setattr(runs, "DELTA_COALESCE_S", 0.04)
        gate3.write_text("1")

        events1 = [first]
        while (item := await asyncio.wait_for(q1.get(), timeout=5.0)) is not None:
            events1.append(item)
        events2 = []
        while (item := await asyncio.wait_for(q2.get(), timeout=5.0)) is not None:
            events2.append(item)

        deltas1 = [
            data for name, data in events1 if name == "delta" and data["channel"] == "thinking"
        ]
        deltas2 = [
            data for name, data in events2 if name == "delta" and data["channel"] == "thinking"
        ]
        assert [d["text"] for d in deltas1] == ["One ", "two", "three"]
        assert [d["text"] for d in deltas2] == ["three"]
        assert deltas2[0]["reset"] is False
    finally:
        runner.shutdown()


async def test_coalesced_deltas_cap_at_max_stream_chars_with_reset(fake_acp, tmp_path, monkeypatch):
    gate = tmp_path / "go"
    fake_acp.script(
        [
            f"WAIT:{gate}",
            thought("prefix"),
            f"WAIT:{tmp_path / 'go2'}",
            thought("x" * 1500),
            thought("y" * 1000),
        ]
    )
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q = runner.subscribe(loop)
        snap = initial["run"]
        assert snap is not None and q is not None
        gate.write_text("1")

        first = await asyncio.wait_for(q.get(), timeout=2.0)
        while first is not None and first[0] != "delta":
            first = await asyncio.wait_for(q.get(), timeout=2.0)
        assert first is not None and first[1]["text"] == "prefix"

        monkeypatch.setattr(runs, "DELTA_COALESCE_S", 5.0)
        (tmp_path / "go2").write_text("1")
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=5.0)) is not None:
            items.append(item)
        deltas = [data for name, data in items if name == "delta"]
        assert len(deltas) == 1
        assert deltas[0]["reset"] is True
        assert len(deltas[0]["text"]) == runs.MAX_STREAM_CHARS
        assert deltas[0]["text"] == ("x" * 1000) + ("y" * 1000)
        assert items[-1][0] == "done" and items[-1][1]["status"] == "done"
    finally:
        runner.shutdown()


async def _frames_until(q, stop) -> list:
    """Frames off a subscriber queue up to and including the first one `stop` accepts."""
    frames = []
    while True:
        frame = await asyncio.wait_for(q.get(), timeout=5.0)
        frames.append(frame)
        if stop(frame):
            return frames


async def test_the_stream_stays_open_across_the_queue_and_announces_changes(fake_acp):
    fake_acp.script(["SLEEP"])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    try:
        first = _start(runner)
        second = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        await _await_init(runner)
        _, q = runner.subscribe(loop)
        assert q is not None
        runner.stop()
        seen = {"snapshot": False, "queue": False}

        def both(frame):
            if frame is None:
                return True
            name, data = frame
            if name == "snapshot" and data["id"] == second["id"] and data["status"] == "running":
                seen["snapshot"] = True
            if name == "queue" and data["queue"] == []:
                seen["queue"] = True
            return all(seen.values())

        frames = await _frames_until(q, both)
        assert None not in frames
        assert any(f[0] == "done" and f[1]["id"] == first["id"] for f in frames)
        runner.stop()
        frames = await _frames_until(q, lambda f: f is None)
        assert frames[-2][0] == "done" and frames[-2][1]["id"] == second["id"]
    finally:
        runner.shutdown()


async def test_subscribe_with_only_a_queue_registers_and_closes_when_it_empties(fake_acp):
    fake_acp.script([message("Stored."), "LINGER"])  # settles, then lingers
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    try:
        _start(runner)
        await asyncio.to_thread(wait_until_ended, runner.view)
        queued = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
        initial, q = runner.subscribe(loop)
        snapshot = initial["run"]
        assert snapshot is not None and snapshot["status"] == "done" and q is not None
        assert initial["queue"] == [queued] and initial["recent"] == runner.recent_view()
        assert runner.remove(queued["id"]) is True
        frames = await _frames_until(q, lambda f: f is None)
        assert frames[0] == ("queue", {"queue": [], "recent": runner.recent_view()})
    finally:
        runner.shutdown()


def test_steps_preserve_repeated_gate_writes_with_refresh():
    s = runs.Steps()
    assert s.feed(ToolStart("s1", "search", {})) == [("Reading the course", False)]
    assert s.feed(ToolStart("s2", "search", {})) == []
    s.feed(ToolStart("q1", "submit_questions", {"questions": [1]}))
    s.feed(ToolStart("q2", "submit_questions", {"questions": [1]}))
    assert s.feed(ToolEnd("q1", "submit_questions", {"accepted": [{}], "rejected": []}, False)) == [
        ("1 stored, 0 rejected", True)
    ]
    assert s.feed(ToolEnd("q2", "submit_questions", {"accepted": [{}], "rejected": []}, False)) == [
        ("1 stored, 0 rejected", True)
    ]


async def test_crashing_run_flushes_buffered_delta_before_done(fake_acp, tmp_path, monkeypatch):
    gate = tmp_path / "go"
    monkeypatch.setattr(runs, "DELTA_COALESCE_S", 5.0)
    fake_acp.script([f"WAIT:{gate}", message("Before crash")], exit_code=2, stderr="boom")
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q = runner.subscribe(loop)
        snap = initial["run"]
        assert snap is not None and q is not None
        gate.write_text("1")
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=5.0)) is not None:
            items.append(item)
        deltas = [data for name, data in items if name == "delta"]
        assert deltas == [
            {"id": snap["id"], "channel": "text", "text": "Before crash", "reset": True}
        ]
        assert items[-1][0] == "done"
        assert items[-1][1]["status"] == "failed"
        assert items[-1][1]["error"] == {
            "reason": "host_exit",
            "detail": "Claude Code exited with code 2: boom",
        }
    finally:
        runner.shutdown()


async def test_single_chunk_thought_and_text_stream_deltas_to_subscribers(fake_acp, tmp_path):
    gate = tmp_path / "go"
    fake_acp.script([f"WAIT:{gate}", thought("Step one"), message("Final note")])
    loop = asyncio.get_running_loop()
    runner = runs.Runner()
    runner.submit("write", "PDSS", 7, lambda: "the prompt")
    try:
        await _await_init(runner)
        initial, q = runner.subscribe(loop)
        snap = initial["run"]
        assert snap is not None and q is not None
        gate.write_text("1")
        items = []
        while (item := await asyncio.wait_for(q.get(), timeout=5.0)) is not None:
            items.append(item)
        deltas = [data for name, data in items if name == "delta"]
        assert [(d["channel"], d["text"], d["reset"]) for d in deltas] == [
            ("thinking", "Step one", True),
            ("text", "Final note", True),
        ]
        assert items[-1][0] == "done" and items[-1][1]["status"] == "done"
    finally:
        runner.shutdown()


def _shell_only(fake_acp, monkeypatch, reads):
    """The fake agents' dir leaves process PATH; the login shell yields it per `reads`."""
    bin_dir = str(fake_acp.bin_dir)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    seen = []

    def shell(timeout=3.0):
        seen.append(1)
        return reads(len(seen), bin_dir)

    monkeypatch.setattr(shell_path, "login_shell_path", shell)
    return bin_dir, seen


def test_discovery_finds_agents_on_the_login_shell_path_only(fake_acp, monkeypatch):
    _shell_only(fake_acp, monkeypatch, lambda n, d: d)
    assert [p.id for p in run_providers.discover_providers()[0]] == ["claude", "codex", "agy"]


def test_discovery_rereads_the_shell_path_when_no_agent_is_found(fake_acp, monkeypatch):
    _, seen = _shell_only(fake_acp, monkeypatch, lambda n, d: "" if n == 1 else d)
    providers, reason = run_providers.discover_providers()
    assert [p.id for p in providers] == ["claude", "codex", "agy"] and reason is None
    assert len(seen) == 2


def test_the_run_gets_the_merged_path(fake_acp, monkeypatch):
    bin_dir, _ = _shell_only(fake_acp, monkeypatch, lambda n, d: d)
    runner = runs.Runner()
    _start(runner)
    wait_until_ended(runner.view)
    (call,) = fake_acp.calls()
    assert bin_dir in call["path"].split(os.pathsep)


def test_unknown_provider_is_unavailable(fake_acp, monkeypatch):
    monkeypatch.setattr(run_providers, "DRIVERS", run_providers.DRIVERS[:1])
    for missing in ("codex", "agy"):
        with pytest.raises(runs.RunError) as error:
            run_providers.resolve_driver(RunSelection(provider=missing))
        assert (error.value.reason, error.value.status) == ("provider_unavailable", 503)


def test_missing_adapter_never_runs_npx_during_discovery_or_submit(fake_acp, tmp_path):
    (fake_acp.bin_dir / "claude-agent-acp").unlink()
    npx_marker = tmp_path / "npx-marker.txt"
    npx_exe = fake_acp.bin_dir / "npx"
    npx_exe.write_text(f'#!/bin/sh\necho ran > "{npx_marker}"\nexit 0\n', encoding="utf-8")
    npx_exe.chmod(0o755)

    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert providers[0].available is False and providers[0].reason == "no_host"
    assert providers[0].install_command == "npm install -g @agentclientprotocol/claude-agent-acp"
    assert all(p.available and p.reason is None for p in providers[1:])
    assert not npx_marker.exists()

    with pytest.raises(runs.RunError) as resolve_err:
        run_providers.resolve_driver(RunSelection(provider="claude"))
    assert (resolve_err.value.reason, resolve_err.value.status) == ("no_host", 503)
    assert "CLI detected (claude)" in resolve_err.value.detail
    assert "claude-agent-acp" in resolve_err.value.detail
    assert (
        resolve_err.value.install_command == "npm install -g @agentclientprotocol/claude-agent-acp"
    )

    runner = runs.Runner()
    with pytest.raises(runs.RunError) as submit_err:
        runner.submit("write", "PDSS", 7, lambda: "P", selection=RunSelection(provider="claude"))
    assert (submit_err.value.reason, submit_err.value.status) == ("no_host", 503)
    assert not npx_marker.exists()


def test_resolve_driver_rejects_explicit_effort_without_supported_model(fake_acp):
    # 1. Model list exists, but currentValue does not match any model (default_model=None).
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "unlisted-default",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        },
                        {
                            "type": "select",
                            "id": "reasoning_effort",
                            "name": "Reasoning Effort",
                            "category": "thought_level",
                            "currentValue": "low",
                            "options": [{"value": "high", "name": "High"}],
                        },
                    ]
                }
            }
        }
    )
    with pytest.raises(runs.RunError) as err_no_default:
        run_providers.resolve_driver(RunSelection(provider="codex", model=None, effort="high"))
    assert (err_no_default.value.reason, err_no_default.value.status) == ("invalid_selection", 400)

    # 2. Empty model catalog with explicit effort.
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "",
                            "options": [],
                        },
                        {
                            "type": "select",
                            "id": "reasoning_effort",
                            "name": "Reasoning Effort",
                            "category": "thought_level",
                            "currentValue": "low",
                            "options": [{"value": "high", "name": "High"}],
                        },
                    ]
                }
            }
        }
    )
    with pytest.raises(runs.RunError) as err_empty_models:
        run_providers.resolve_driver(RunSelection(provider="codex", model=None, effort="high"))
    assert (err_empty_models.value.reason, err_empty_models.value.status) == (
        "invalid_selection",
        400,
    )

    # 3. No model config option at all (models=None) with explicit effort.
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "config_options": [
                        {
                            "type": "select",
                            "id": "reasoning_effort",
                            "name": "Reasoning Effort",
                            "category": "thought_level",
                            "currentValue": "low",
                            "options": [{"value": "high", "name": "High"}],
                        }
                    ]
                }
            }
        }
    )
    with pytest.raises(runs.RunError) as err_no_catalog:
        run_providers.resolve_driver(RunSelection(provider="codex", model=None, effort="high"))
    assert (err_no_catalog.value.reason, err_no_catalog.value.status) == (
        "catalog_unavailable",
        503,
    )

    # 4. Confirmed default model supports no efforts.
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gpt-5",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        }
                    ]
                }
            }
        }
    )
    with pytest.raises(runs.RunError) as err_no_efforts:
        run_providers.resolve_driver(RunSelection(provider="codex", model=None, effort="high"))
    assert (err_no_efforts.value.reason, err_no_efforts.value.status) == (
        "invalid_selection",
        400,
    )


def test_stale_catalog_invalidated_when_adapter_changes_behind_launcher(fake_acp, tmp_path):
    providers, reason = run_providers.discover_providers()
    assert reason is None and [p.id for p in providers] == ["claude", "codex", "agy"]

    # Mutate adapter behind untouched `claude` launcher without updating qualification.
    adapter_real = (fake_acp.bin_dir / "claude-agent-acp").resolve()
    sentinel_marker = tmp_path / "adapter-sentinel.txt"
    adapter_real.write_text(
        f'#!/bin/sh\necho ran > "{sentinel_marker}"\nexit 0\n', encoding="utf-8"
    )

    with pytest.raises(runs.RunError) as err:
        run_providers.resolve_driver(RunSelection(provider="claude", model="sonnet"))
    assert (err.value.reason, err.value.status) == ("incompatible_host", 503)
    assert not sentinel_marker.exists()

    # Now qualify a new v2 adapter behind the same launcher with a different catalog (only "opus").
    shim_body = (fake_acp.bin_dir / "claude").resolve().read_text(encoding="utf-8")
    _link, _real, v2_meta = fake_acp_helpers.install_npm_binary(
        fake_acp.root,
        fake_acp.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=shim_body,
        version="2.0.0",
    )
    cli_real = (fake_acp.bin_dir / "claude").resolve()
    cli_meta = {
        "kind": "bundle",
        "version": "1.0.0",
        "sha256": fake_acp_helpers.sha256_file(cli_real),
        "bundle_id": "dev.groundly.test.claude",
        "entrypoint_relpath": "Contents/MacOS/claude",
    }
    base_claude = fake_acp_helpers.baseline_profiles()[0]
    qualified_v2 = fake_acp_helpers.qualify_profile(
        dataclasses.replace(base_claude, qualifications=()),
        host_cli=cli_meta,
        adapter=v2_meta,
    )
    fake_acp.configure(
        {
            "by_provider": {
                "claude": {
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "opus",
                            "options": [{"value": "opus", "name": "Opus"}],
                        }
                    ]
                }
            }
        }
    )
    v2_drivers = run_providers.build_drivers((qualified_v2,))
    with pytest.raises(runs.RunError) as stale_sel:
        run_providers.resolve_driver(
            RunSelection(provider="claude", model="sonnet"), drivers=v2_drivers
        )
    assert (stale_sel.value.reason, stale_sel.value.status) == ("invalid_selection", 400)
    drv, _ = run_providers.resolve_driver(
        RunSelection(provider="claude", model="opus"), drivers=v2_drivers
    )
    assert drv.id == "claude"


def test_duplicate_driver_ids_rejected_before_probing(fake_acp, monkeypatch):
    dup = run_providers.DRIVERS[0]
    monkeypatch.setattr(run_providers, "DRIVERS", (dup, dup))
    with pytest.raises(ValueError, match="duplicate"):
        run_providers.discover_providers()
    with pytest.raises(ValueError, match="duplicate"):
        run_providers.resolve_driver(RunSelection(provider=dup.id))


def test_resolve_driver_blocks_exhausted_provider_or_pool_with_429_and_unlocks_after_reset(
    fake_acp,
):
    from datetime import UTC, datetime, timedelta

    from groundly.web import provider_usage

    future_ts = int((datetime.now(UTC) + timedelta(hours=2)).timestamp())
    future_iso = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past_ts = int((datetime.now(UTC) - timedelta(seconds=10)).timestamp())

    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "modes": {
                        "currentModeId": "auto",
                        "availableModes": [
                            {"id": "auto", "name": "Auto"},
                            {"id": "read-only", "name": "Read Only"},
                        ],
                    },
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gpt-5",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        }
                    ],
                    "rate_limits_json": {
                        "ordinaryUsageAllowed": False,
                        "rateLimits": {
                            "primary": {
                                "usedPercent": 100,
                                "windowDurationMins": 300,
                                "resetsAt": future_ts,
                            },
                            "secondary": {
                                "usedPercent": 20,
                                "windowDurationMins": 10080,
                                "resetsAt": future_ts + 86400,
                            },
                        },
                    },
                },
                "agy": {
                    "modes": {
                        "currentModeId": "default",
                        "availableModes": [{"id": "default", "name": "Default"}],
                    },
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gemini-4-neon",
                            "options": [
                                {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                                {"value": "claude-opus-5-5", "name": "Claude Opus 5.5"},
                            ],
                        }
                    ],
                    "usage_json": {
                        "command": {
                            "data": {
                                "groups": [
                                    {
                                        "name": "Gemini Models",
                                        "description": "Models within this group: Gemini 4 Neon",
                                        "buckets": [
                                            {
                                                "window": "5h",
                                                "remaining_fraction": 0.0,
                                                "reset_time": future_iso,
                                            }
                                        ],
                                    },
                                    {
                                        "name": "Claude and GPT models",
                                        "description": "Models within this group: Claude Opus 5.5",
                                        "buckets": [
                                            {
                                                "window": "5h",
                                                "remaining_fraction": 0.8,
                                                "reset_time": future_iso,
                                            }
                                        ],
                                    },
                                ]
                            }
                        }
                    },
                },
            }
        }
    )

    providers, _ = run_providers.discover_providers()
    by_id = {p.id: p for p in providers}
    assert by_id["codex"].available is True
    assert by_id["codex"].usage is not None and by_id["codex"].usage.exhausted is True
    assert by_id["agy"].usage is not None and by_id["agy"].usage.exhausted is False

    # Codex exhausted -> 429 quota_exhausted
    with pytest.raises(runs.RunError) as codex_err:
        run_providers.resolve_driver(RunSelection(provider="codex", model="gpt-5"))
    assert (codex_err.value.reason, codex_err.value.status) == ("quota_exhausted", 429)

    # Agy Gemini pool exhausted -> 429 on Gemini model, allowed on Claude pool model
    with pytest.raises(runs.RunError) as agy_err:
        run_providers.resolve_driver(RunSelection(provider="agy", model="gemini-4-neon"))
    assert (agy_err.value.reason, agy_err.value.status) == ("quota_exhausted", 429)
    drv, _ = run_providers.resolve_driver(RunSelection(provider="agy", model="claude-opus-5-5"))
    assert drv.id == "agy"

    # Past resetsAt forces one fresh probe and unlocks Codex when quota has cleared
    provider_usage.clear_cache()
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "modes": {
                        "currentModeId": "auto",
                        "availableModes": [
                            {"id": "auto", "name": "Auto"},
                            {"id": "read-only", "name": "Read Only"},
                        ],
                    },
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gpt-5",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        }
                    ],
                    "rate_limits_json": {
                        "ordinaryUsageAllowed": False,
                        "rateLimits": {
                            "primary": {
                                "usedPercent": 100,
                                "windowDurationMins": 300,
                                "resetsAt": past_ts,
                            }
                        },
                    },
                }
            }
        }
    )
    run_providers.discover_providers()
    # Update upstream codex response to unlocked before resolve_driver re-probes expired reset
    fake_acp.configure(
        {
            "by_provider": {
                "codex": {
                    "modes": {
                        "currentModeId": "auto",
                        "availableModes": [
                            {"id": "auto", "name": "Auto"},
                            {"id": "read-only", "name": "Read Only"},
                        ],
                    },
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gpt-5",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        }
                    ],
                    "rate_limits_json": {
                        "ordinaryUsageAllowed": True,
                        "rateLimits": {
                            "primary": {
                                "usedPercent": 5,
                                "windowDurationMins": 300,
                                "resetsAt": future_ts,
                            }
                        },
                    },
                }
            }
        }
    )
    drv_unlocked, _ = run_providers.resolve_driver(RunSelection(provider="codex", model="gpt-5"))
    assert drv_unlocked.id == "codex"


def test_claude_rate_limit_rejection_invalidates_cached_usage(tmp_path):
    import asyncio

    from acp import schema

    from groundly.web import acp_driver, provider_usage
    from groundly.web.driver import RunSpec
    from groundly.web.schemas import ProviderUsage, UsagePool, UsageWindow

    provider_usage.clear_cache()
    # Seed cached usage for claude directly
    sample = ProviderUsage(
        pools=[UsagePool(id="default", five_hour=UsageWindow(window="5h", used_percent=10))],
        exhausted=False,
        checked_at="2026-12-08T12:00:00Z",
    )
    provider_usage._USAGE_CACHE["claude"] = provider_usage._CachedUsage(
        cache_key=("k",), usage=sample, expires_at=1e18
    )
    assert provider_usage.cached_usage("claude") is not None

    spec = RunSpec(
        kind="write",
        subject="PDSS",
        topic_id=1,
        prompt="p",
        skill_path="",
        allowed_tools=frozenset({"search"}),
        selection=RunSelection(provider="claude"),
        cwd=tmp_path,
        path_env="",
        mcp_url=None,
        outcome_file=tmp_path / "outcomes.jsonl",
    )
    client = acp_driver._AcpClient(spec, emit=lambda _ev: None)
    update = schema.UsageUpdate(
        session_update="usage_update",
        used=100,
        size=1000,
        field_meta={"_claude/rateLimit": {"status": "rejected", "resetsAt": 1796753122}},
    )
    asyncio.run(client.session_update("s1", update))
    assert provider_usage.cached_usage("claude") is None


def test_resolve_driver_and_queued_runs_skip_sync_probe_on_miss_but_enforce_cached_exhausted(
    fake_acp, monkeypatch: pytest.MonkeyPatch
):
    from datetime import UTC, datetime, timedelta

    from groundly.web import provider_usage

    probe_calls: list[str] = []
    real_probe = provider_usage._probe_verified

    def _spy_probe(profile, verified, path_env):
        probe_calls.append(profile.id)
        return real_probe(profile, verified, path_env)

    monkeypatch.setattr(provider_usage, "_probe_verified", _spy_probe)

    # 1. Cold cache + post-invalidate queued runs do not trigger synchronous usage probes.
    drv, _ = run_providers.resolve_driver(RunSelection(provider="claude"))
    assert drv.id == "claude"
    assert probe_calls == []

    provider_usage.invalidate("claude")
    runner = runs.Runner()
    try:
        r1 = runner.submit("write", "PDSS", 1, lambda: "p1")
        r2 = runner.submit("write", "PDSS", 2, lambda: "p2")
        _wait_until(runner.view, lambda r: r["id"] == r2["id"] and r["status"] == "done")
        assert r1["id"] != r2["id"]
    finally:
        runner.shutdown()
    assert probe_calls == []

    # 2. Cached exhausted Codex still raises 429 quota_exhausted on resolve without re-probing.
    future_ts = int((datetime.now(UTC) + timedelta(hours=2)).timestamp())
    past_ts = int((datetime.now(UTC) - timedelta(minutes=2)).timestamp())

    def _codex_cfg(resets_at_ts: int) -> dict:
        return {
            "by_provider": {
                "codex": {
                    "modes": {
                        "currentModeId": "auto",
                        "availableModes": [{"id": "auto", "name": "Auto"}],
                    },
                    "config_options": [
                        {
                            "type": "select",
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "gpt-5",
                            "options": [{"value": "gpt-5", "name": "GPT 5"}],
                        }
                    ],
                    "rate_limits_json": {
                        "ordinaryUsageAllowed": False,
                        "rateLimits": {
                            "primary": {
                                "usedPercent": 100,
                                "windowDurationMins": 300,
                                "resetsAt": resets_at_ts,
                            }
                        },
                    },
                }
            }
        }

    fake_acp.configure(_codex_cfg(future_ts))
    run_providers.discover_providers()
    probe_before_resolve = len(probe_calls)

    with pytest.raises(runs.RunError) as codex_err:
        run_providers.resolve_driver(RunSelection(provider="codex", model="gpt-5"))
    assert (codex_err.value.reason, codex_err.value.status) == ("quota_exhausted", 429)
    assert len(probe_calls) == probe_before_resolve

    # 3. Exhausted entry with past resets_at forces one fresh probe and stays blocked if exhausted.
    provider_usage.clear_cache()
    fake_acp.configure(_codex_cfg(past_ts))
    run_providers.discover_providers()
    probe_before_expired = len(probe_calls)

    fake_acp.configure(_codex_cfg(future_ts))
    with pytest.raises(runs.RunError) as still_err:
        run_providers.resolve_driver(RunSelection(provider="codex", model="gpt-5"))
    assert (still_err.value.reason, still_err.value.status) == ("quota_exhausted", 429)
    assert probe_calls[probe_before_expired:] == ["codex"]
