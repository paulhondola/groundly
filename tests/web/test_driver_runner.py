"""Tests for the neutral RunEvent IR, AgentDriver protocol, and driver-agnostic Runner."""

import asyncio
import json
import os
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from groundly.web import run_flows, run_providers, runs
from groundly.web.driver import (
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    RunDone,
    RunEvent,
    RunFault,
    RunSpec,
    ToolEnd,
    ToolStart,
)
from groundly.web.run_providers import RunError
from groundly.web.runs import MAX_STREAM_CHARS, PhaseEvent, Runner, Steps, StreamTracker
from groundly.web.schemas import ModelInfo, ProviderInfo, RunSelection, RunSnapshot


class StubHandle:
    """In-memory RunHandle for testing Runner without spawning processes."""

    def __init__(
        self,
        events_fn,
        *,
        exit_code: int | None = 0,
        stderr: str = "",
        alive_after_wait: bool = False,
    ) -> None:
        self._events_fn = events_fn
        self._exit_code = exit_code
        self._stderr = stderr
        self._alive_after_wait = alive_after_wait
        self.stopped = False
        self.stop_calls = 0
        self.spec: RunSpec | None = None

    def events(self) -> Iterator[RunEvent]:
        assert self.spec is not None
        return self._events_fn(self.spec, self)

    def stop(self) -> None:
        self.stopped = True
        self.stop_calls += 1

    def alive(self) -> bool:
        return self._alive_after_wait and not self.stopped

    def wait(self) -> int | None:
        return self._exit_code

    def stderr_tail(self, max_bytes: int = 500) -> str:
        return self._stderr[-max_bytes:]


class StubDriver:
    """In-memory AgentDriver yielding scripted RunEvents."""

    def __init__(
        self,
        events_fn,
        *,
        provider_id: str = "claude",
        label: str = "Claude Code",
        available: bool = True,
        reason: str | None = None,
        supports_default_model: bool = True,
        models: list[ModelInfo] | None = None,
        default_model: str | None = "sonnet",
        discover_err: RunError | None = None,
        handle: StubHandle | None = None,
        launch_err=None,
    ) -> None:
        self.id = provider_id
        self.label = label
        self._available = available
        self._reason = reason
        self._supports_default_model = supports_default_model
        self._models = (
            [ModelInfo(id="sonnet", label="Sonnet", efforts=["low", "medium", "high"])]
            if models is None and discover_err is None
            else models
        )
        self._default_model = default_model
        self._discover_err = discover_err
        self.handle = handle or StubHandle(events_fn)
        self._launch_err = launch_err
        self.specs: list[RunSpec] = []

    def discover(self, path_env: str) -> ProviderInfo:
        if self._discover_err is not None:
            raise self._discover_err
        return ProviderInfo(
            id=self.id,
            label=self.label,
            available=self._available,
            reason=self._reason,
            supports_default_model=self._supports_default_model,
            models=self._models,
            default_model=self._default_model,
        )

    def launch(self, spec: RunSpec) -> StubHandle:
        self.specs.append(spec)
        if self._launch_err is not None:
            raise self._launch_err
        self.handle.spec = spec
        return self.handle


def _wait_settled(runner: Runner, timeout: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["status"] != "running":
            return view
        time.sleep(0.01)
    raise AssertionError(f"run did not settle within {timeout}s: {runner.view()}")


def _wait_until(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(f"condition did not become true within {timeout}s")


def test_flow_tools_returns_bare_names_for_each_flow():
    assert run_flows.flow_tools("map") == frozenset(
        {"outline", "get_page", "search", "submit_tree"}
    )
    assert run_flows.flow_tools("write") == frozenset(
        {"list_subjects", "progress", "topic", "search", "get_page", "submit_questions"}
    )
    assert run_flows.flow_tools("grade") == frozenset({"review_answers", "get_page"})


def test_steps_and_tracker_consume_neutral_ir_and_audit_events():
    steps, tracker = Steps(), StreamTracker()
    assert tracker.feed(ReadyEvent()) == [PhaseEvent("thinking", None)]
    evs = tracker.feed(DeltaBlockStart("thinking")) + tracker.feed(
        DeltaChunk("thinking", "pondering")
    )
    assert evs[-1].channel == "thinking" and evs[-1].text == "pondering"
    assert steps.feed(ToolStart("c1", "submit_questions", {"questions": [{}, {}]})) == [
        ("Submitting 2 questions", False)
    ]
    assert steps.feed(
        ToolEnd("c1", "submit_questions", {"accepted": [1], "rejected": [{}]}, False)
    ) == [("1 stored, 1 rejected", True)]
    assert steps.feed(AuditViolation("Bash", "denied")) == [("[audit] Denied Bash", False)]
    assert steps.feed(AuditViolation("run_command", "ran_unasked")) == [
        ("[audit] Unasked tool: run_command", False)
    ]


def test_steps_and_tracker_cover_edge_cases():
    steps, tracker = Steps(), StreamTracker()
    # Consecutive identical read steps collapse; refresh=True writes repeat.
    assert steps.feed(ToolStart("s1", "search", {})) == [("Reading the course", False)]
    assert steps.feed(ToolStart("s2", "search", {})) == []
    assert steps.feed(ToolEnd("s2", "search", None, False)) == []
    assert steps.feed(ToolEnd("s1", "search", {"hits": []}, True)) == [
        ("A tool call failed", False)
    ]
    # Non-empty review_answers verdicts vs read-only review_answers.
    assert tracker.feed(ToolStart("r1", "review_answers", {})) == [
        PhaseEvent("reading", "Reviewing answers")
    ]
    assert steps.feed(ToolStart("r1", "review_answers", {})) == [
        ("Reading answers awaiting review", False)
    ]
    assert (
        steps.feed(ToolEnd("r1", "review_answers", {"awaiting": [], "remaining": 0}, False)) == []
    )
    assert tracker.feed(ToolEnd("r1", "review_answers", None, False)) == [
        PhaseEvent("thinking", None)
    ]
    assert tracker.feed(ToolStart("r2", "review_answers", {"reviews": [1]})) == [
        PhaseEvent("writing", "Reviewing answers")
    ]
    assert steps.feed(ToolStart("r2", "review_answers", {"reviews": [1]})) == [
        ("Recording 1 verdicts", False)
    ]
    assert steps.feed(ToolEnd("r2", "review_answers", {"recorded": [7]}, False)) == [
        ("1 verdicts recorded", True)
    ]
    # submit_tree conflict sets map_conflict + refresh.
    assert steps.feed(ToolStart("m1", "submit_tree", {})) == [("Submitting the topic map", False)]
    assert steps.feed(
        ToolEnd(
            "m1",
            "submit_tree",
            {"accepted": False, "rejections": [{"reason": "map_already_exists"}]},
            False,
        )
    ) == [("A topic map already exists", True)]
    assert steps.map_conflict is True and steps.map_written is False

    # Thought tail capping and channel switch reset.
    tracker.feed(DeltaBlockStart("text"))
    tracker.feed(DeltaChunk("text", "x" * (MAX_STREAM_CHARS + 50)))
    assert tracker.thought == "x" * MAX_STREAM_CHARS
    assert tracker.thought_channel == "text"
    tracker.feed(DeltaBlockStart("thinking"))
    assert tracker.thought == "" and tracker.thought_channel == "thinking"


def test_runner_drives_stub_driver_and_cleans_outcome_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    seen_outcome: list[tuple[Path, int]] = []

    def emit(spec: RunSpec, _handle: StubHandle):
        seen_outcome.append((spec.outcome_file, os.stat(spec.outcome_file).st_mode & 0o777))
        yield ReadyEvent()
        yield ToolStart("1", "submit_tree", {})
        yield ToolEnd("1", "submit_tree", {"accepted": True}, False)
        yield RunDone(summary="Mapped 2 topics.", error=None)

    driver = StubDriver(emit)
    runner = Runner(resolver=lambda _sel: (driver, os.environ.get("PATH", "")))
    runner.submit("map", "os", None, lambda: "prompt", selection=RunSelection(provider="claude"))
    settled = _wait_settled(runner)
    assert settled["status"] == "done"
    assert settled["map_written"] is True and settled["summary"] == "Mapped 2 topics."
    assert not driver.handle.stopped
    assert driver.specs[0].allowed_tools == run_flows.flow_tools("map")
    assert driver.specs[0].skill_path == run_flows._skill_path("map")
    assert seen_outcome[0][1] == 0o600
    _wait_until(lambda: not seen_outcome[0][0].exists())


def test_runner_map_flow_conflict_and_no_map_written(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    def emit_conflict(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("1", "submit_tree", {})
        yield ToolEnd(
            "1",
            "submit_tree",
            {"accepted": False, "rejections": [{"reason": "map_already_exists"}]},
            False,
        )
        yield RunDone(summary="Already mapped.", error=None)

    runner = Runner(resolver=lambda _sel: (StubDriver(emit_conflict), ""))
    runner.submit("map", "os", None, lambda: "prompt")
    conflict = _wait_settled(runner)
    assert conflict["status"] == "failed"
    assert conflict["error"]["reason"] == "map_already_exists"
    assert conflict["summary"] is None

    def emit_empty(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield RunDone(summary="Nothing stored.", error=None)

    runner2 = Runner(resolver=lambda _sel: (StubDriver(emit_empty), ""))
    runner2.submit("map", "os", None, lambda: "prompt")
    empty = _wait_settled(runner2)
    assert empty["status"] == "failed"
    assert empty["error"]["reason"] == "no_map_written"
    assert empty["summary"] is None


def test_runner_stop_timeout_fault_crash_and_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    # 1. Stop stops the handle and cleans outcome_file.
    release = threading.Event()
    started = threading.Event()
    seen_files: list[Path] = []

    def emit_blocked(spec: RunSpec, _handle: StubHandle):
        seen_files.append(spec.outcome_file)
        yield ReadyEvent()
        started.set()
        release.wait(timeout=2.0)

    stop_driver = StubDriver(emit_blocked)
    runner = Runner(resolver=lambda _sel: (stop_driver, ""))
    snap = runner.submit("write", "os", 1, lambda: "prompt")
    assert started.wait(timeout=1.0)
    stopped = runner.stop((snap["id"], snap["started_at"]))
    release.set()
    assert stopped is not None and stopped["status"] == "stopped"
    assert stop_driver.handle.stopped is True
    _wait_until(lambda: not seen_files[0].exists())

    # 2. Timeout settles failed("timeout") and stops the handle.
    monkeypatch.setattr(runs, "RUN_TIMEOUT_S", 0.05)
    t_release = threading.Event()

    def emit_slow(spec: RunSpec, _handle: StubHandle):
        seen_files.append(spec.outcome_file)
        yield ReadyEvent()
        t_release.wait(timeout=2.0)

    timeout_driver = StubDriver(emit_slow)
    runner_t = Runner(resolver=lambda _sel: (timeout_driver, ""))
    runner_t.submit("write", "os", 1, lambda: "prompt")
    timed_out = _wait_settled(runner_t)
    t_release.set()
    assert timed_out["status"] == "failed" and timed_out["error"]["reason"] == "timeout"
    assert timeout_driver.handle.stopped is True
    _wait_until(lambda: not seen_files[1].exists())

    # 3. RunFault settles failed with fault reason/detail and stops the handle.
    def emit_fault(spec: RunSpec, _handle: StubHandle):
        seen_files.append(spec.outcome_file)
        yield ReadyEvent()
        raise RunFault("host_error", "Authentication required")

    fault_driver = StubDriver(emit_fault)
    runner_f = Runner(resolver=lambda _sel: (fault_driver, ""))
    runner_f.submit("grade", "os", None, lambda: "prompt")
    faulted = _wait_settled(runner_f)
    assert faulted["status"] == "failed"
    assert faulted["error"] == {"reason": "host_error", "detail": "Authentication required"}
    assert fault_driver.handle.stopped is True
    _wait_until(lambda: not seen_files[2].exists())

    # 4. Unexpected exit without RunDone reports host_exit + exit code + stderr tail.
    def emit_crash(spec: RunSpec, _handle: StubHandle):
        seen_files.append(spec.outcome_file)
        yield ReadyEvent()

    crash_handle = StubHandle(emit_crash, exit_code=2, stderr="boom")
    crash_driver = StubDriver(emit_crash, handle=crash_handle)
    runner_c = Runner(resolver=lambda _sel: (crash_driver, ""))
    runner_c.submit("grade", "os", None, lambda: "prompt")
    crashed = _wait_settled(runner_c)
    assert crashed["status"] == "failed"
    assert crashed["error"]["reason"] == "host_exit"
    assert "2" in crashed["error"]["detail"] and "boom" in crashed["error"]["detail"]
    _wait_until(lambda: not seen_files[3].exists())

    # 5. Shutdown drops queue and calls handle.stop().
    s_release = threading.Event()
    s_started = threading.Event()

    def emit_for_shutdown(spec: RunSpec, _handle: StubHandle):
        seen_files.append(spec.outcome_file)
        yield ReadyEvent()
        s_started.set()
        s_release.wait(timeout=2.0)

    shut_driver = StubDriver(emit_for_shutdown)
    runner_s = Runner(resolver=lambda _sel: (shut_driver, ""))
    runner_s.submit("write", "os", 1, lambda: "prompt")
    runner_s.submit("grade", "os", None, lambda: "prompt")
    assert s_started.wait(timeout=1.0)
    assert len(runner_s.queue_view()) == 1
    runner_s.shutdown()
    s_release.set()
    assert runner_s.queue_view() == []
    assert shut_driver.handle.stopped is True
    _wait_until(lambda: not seen_files[4].exists())


def test_runner_without_resolver_and_launch_error_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setattr(run_providers, "DRIVERS", ())
    no_resolver = Runner()
    with pytest.raises(RunError) as exc:
        no_resolver.submit("write", "os", 1, lambda: "prompt")
    assert exc.value.reason == "provider_unavailable" and exc.value.status == 503

    driver = StubDriver(
        lambda _s, _h: iter(()),
        launch_err=RunError("host_start_failed", "binary missing", 503),
    )
    runner = Runner(resolver=lambda _sel: (driver, ""))
    with pytest.raises(RunError) as launch_exc:
        runner.submit("write", "os", 1, lambda: "prompt")
    assert launch_exc.value.reason == "host_start_failed"
    assert runner.view() is None
    assert not driver.specs[0].outcome_file.exists()


async def test_runner_queue_advances_and_fans_out_sse_events(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setattr(runs, "DELTA_COALESCE_S", 0.01)
    gate = threading.Event()
    calls = 0

    def emit(spec: RunSpec, _handle: StubHandle):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield ReadyEvent()
            gate.wait(timeout=2.0)
            yield DeltaBlockStart("thinking")
            yield DeltaChunk("thinking", "planning")
            yield ToolStart("t1", "submit_questions", {"questions": [{}]})
            yield ToolEnd("t1", "submit_questions", {"accepted": [1], "rejected": []}, False)
            yield AuditViolation("Bash", "denied")
            yield RunDone(summary="Stored 1 question.", error=None)
        else:
            yield ReadyEvent()
            yield RunDone(summary="Graded all answers.", error=None)

    def make_resolver():
        def resolve(_sel: RunSelection):
            return StubDriver(emit), ""

        return resolve

    runner = Runner(resolver=make_resolver())
    runner.submit("write", "os", 1, lambda: "p1")
    runner.submit("grade", "os", None, lambda: "p2")

    loop = asyncio.get_running_loop()
    state, queue = runner.subscribe(loop)
    assert queue is not None and len(state["queue"]) == 1
    gate.set()

    frames: list[tuple[str, dict | None] | None] = []
    while True:
        item = await asyncio.wait_for(queue.get(), timeout=2.0)
        frames.append(item)
        if item is None:
            break

    event_names = [f[0] for f in frames if f is not None]
    assert "phase" in event_names
    assert "delta" in event_names
    assert "step" in event_names
    assert event_names.count("done") == 2
    assert frames[-1] is None
    steps = [f[1]["step"] for f in frames if f is not None and f[0] == "step" and f[1] is not None]
    assert "[audit] Denied Bash" in steps
    assert "1 stored, 0 rejected" in steps
    assert runner.view()["summary"] == "Graded all answers."


def test_runner_aborts_immediately_on_audit_violation_and_separates_isolation(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    # 1. Denied permission aborts immediately even if driver follows with ToolStart/RunDone.
    def emit_denied(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield AuditViolation("Bash", "denied")
        yield ToolStart("t1", "submit_questions", {"questions": [{}]})
        yield ToolEnd("t1", "submit_questions", {"accepted": [1], "rejected": []}, False)
        yield RunDone(summary="Should be ignored.", error=None)

    denied_driver = StubDriver(emit_denied)
    runner = Runner(resolver=lambda _sel: (denied_driver, ""))
    runner.submit("write", "os", 1, lambda: "p1")
    denied_settled = _wait_settled(runner)
    assert denied_settled["status"] == "failed"
    assert denied_settled["error"]["reason"] == "isolation_violation"
    assert denied_settled["summary"] is None
    assert denied_settled["gate_writes"] == []
    assert denied_driver.handle.stopped is True
    assert denied_settled["isolation_result"] == {
        "status": "violated",
        "denied": ["Bash"],
        "unasked": [],
    }
    assert denied_settled["host_outcome"]["status"] == "aborted"
    assert "1 stored, 0 rejected" not in denied_settled["steps"]

    # 2. Unasked tool aborts immediately and records unasked separately from denied.
    def emit_unasked(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield AuditViolation("run_command", "ran_unasked")
        yield RunDone(summary="Finished anyway.", error=None)

    unasked_driver = StubDriver(emit_unasked)
    runner2 = Runner(resolver=lambda _sel: (unasked_driver, ""))
    runner2.submit("grade", "os", None, lambda: "p2")
    unasked_settled = _wait_settled(runner2)
    assert unasked_settled["status"] == "failed"
    assert unasked_settled["error"]["reason"] == "isolation_violation"
    assert unasked_settled["summary"] is None
    assert unasked_driver.handle.stopped is True
    assert unasked_settled["isolation_result"] == {
        "status": "violated",
        "denied": [],
        "unasked": ["run_command"],
    }


def test_runner_allocates_attempt_id_prelaunch_including_prelaunch_and_dequeue_failures(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    # 1. Pre-launch resolver error keeps view/recent empty yet records attempt_id.
    def fail_resolve(_sel: RunSelection):
        raise RunError("incompatible_host", "not qualified", 503)

    runner = Runner(resolver=fail_resolve)
    with pytest.raises(RunError) as resolve_exc:
        runner.submit("write", "os", 1, lambda: "p")
    assert resolve_exc.value.reason == "incompatible_host"
    assert runner.view() is None and runner.recent_view() == []
    attempts = runner.attempts()
    assert len(attempts) == 1
    assert isinstance(attempts[0]["attempt_id"], str) and attempts[0]["attempt_id"]
    assert attempts[0]["status"] == "failed"
    assert attempts[0]["host_outcome"]["status"] == "not_launched"
    assert attempts[0]["host_outcome"]["reason"] == "incompatible_host"
    assert attempts[0]["gate_writes"] == []

    # 2. Pre-launch prepare failure and launch error each allocate distinct attempt_ids.
    driver_err = StubDriver(
        lambda _s, _h: iter(()),
        launch_err=RunError("host_start_failed", "cannot exec", 503),
    )
    runner_err = Runner(resolver=lambda _sel: (driver_err, ""))
    with pytest.raises(RunError):
        runner_err.submit(
            "write", "os", 1, lambda: (_ for _ in ()).throw(RunError("bad", "x", 400))
        )
    with pytest.raises(RunError):
        runner_err.submit("write", "os", 1, lambda: "p")
    err_attempts = runner_err.attempts()
    assert len(err_attempts) == 2
    assert err_attempts[0]["attempt_id"] != err_attempts[1]["attempt_id"]
    assert err_attempts[0]["host_outcome"]["reason"] == "host_start_failed"
    assert err_attempts[1]["host_outcome"]["reason"] == "bad"

    # 3. Dequeue failure in _advance preserves queued attempt_id, cleans up, and starts next item.
    gate = threading.Event()
    calls = 0

    def resolve_dequeue(sel: RunSelection):
        nonlocal calls
        calls += 1
        # Call 1: item 1 submit; Call 2: item 2 submit; Call 3: item 3 submit;
        # Call 4: item 2 dequeue -> stale/incompatible! Call 5: item 3 dequeue -> ok.
        if calls == 4:
            raise RunError("incompatible_host", "binary swapped while queued", 503)
        if calls == 1:
            return StubDriver(
                lambda _s, _h: (
                    yield from (ReadyEvent(), gate.wait(2.0), RunDone("done1", None))[:0]
                )
            ), ""

        def emit_ok(_s: RunSpec, _h: StubHandle):
            yield ReadyEvent()
            yield RunDone("done3", None)

        return StubDriver(emit_ok), ""

    # Use explicit events generator for call 1 to avoid tuple slice trick.
    def resolve_clean(_sel: RunSelection):
        nonlocal calls
        calls += 1
        if calls == 1:

            def emit_first(_s: RunSpec, _h: StubHandle):
                yield ReadyEvent()
                gate.wait(timeout=2.0)
                yield RunDone("done1", None)

            return StubDriver(emit_first), ""
        if calls == 4:
            raise RunError("incompatible_host", "binary swapped while queued", 503)

        def emit_third(_s: RunSpec, _h: StubHandle):
            yield ReadyEvent()
            yield RunDone("done3", None)

        return StubDriver(emit_third), ""

    calls = 0
    q_runner = Runner(resolver=resolve_clean)
    try:
        first = q_runner.submit("write", "os", 1, lambda: "p1")
        second = q_runner.submit("write", "os", 2, lambda: "p2")
        third = q_runner.submit("grade", "os", None, lambda: "p3")
        assert len({first["attempt_id"], second["attempt_id"], third["attempt_id"]}) == 3
        gate.set()
        _wait_until(
            lambda: (
                (v := q_runner.view()) is not None
                and v["id"] == third["id"]
                and v["status"] == "done"
            )
        )
        recent = q_runner.recent_view()
        second_rec = next(r for r in recent if r["id"] == second["id"])
        assert second_rec["attempt_id"] == second["attempt_id"]
        assert second_rec["status"] == "failed"
        assert second_rec["error"]["reason"] == "incompatible_host"
        assert second_rec["host_outcome"]["status"] == "not_launched"
        assert second_rec["gate_writes"] == []
    finally:
        q_runner.shutdown()


def test_runner_deduplicates_gate_writes_across_outcome_file_and_acp_events(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    # Both outcome_file and ToolEnd report the exact same write for submit_questions,
    # submit_tree, and review_answers: each must be counted and refreshed once.
    def emit_questions(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("q1", "submit_questions", {"questions": [{}]})
        spec.outcome_file.write_text(
            json.dumps(
                {
                    "execution_id": "exec-q1",
                    "tool": "submit_questions",
                    "is_error": False,
                    "result": {"accepted": [{"index": 0, "id": 12}], "rejected": []},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        yield ToolEnd(
            "q1",
            "submit_questions",
            {"accepted": [{"index": 0, "id": 12}], "rejected": []},
            False,
        )
        yield RunDone("Stored 1.", None)

    r1 = Runner(resolver=lambda _sel: (StubDriver(emit_questions), ""))
    r1.submit("write", "os", 1, lambda: "p")
    s1 = _wait_settled(r1)
    assert s1["status"] == "done"
    assert len(s1["gate_writes"]) == 1
    assert s1["gate_writes"][0]["tool"] == "submit_questions"
    assert s1["gate_writes"][0]["execution_id"] == "exec-q1"
    assert s1["gate_writes"][0]["accepted_count"] == 1
    assert s1["steps"].count("1 stored, 0 rejected") == 1

    def emit_map(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("m1", "submit_tree", {})
        spec.outcome_file.write_text(
            json.dumps(
                {
                    "execution_id": "exec-m1",
                    "tool": "submit_tree",
                    "is_error": False,
                    "result": {"accepted": True},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        yield ToolEnd("m1", "submit_tree", {"accepted": True}, False)
        yield RunDone("Mapped.", None)

    r2 = Runner(resolver=lambda _sel: (StubDriver(emit_map), ""))
    r2.submit("map", "os", None, lambda: "p")
    s2 = _wait_settled(r2)
    assert s2["status"] == "done"
    assert s2["map_written"] is True
    assert len(s2["gate_writes"]) == 1
    assert s2["gate_writes"][0]["tool"] == "submit_tree"
    assert s2["steps"].count("Topic map stored") == 1

    def emit_grade(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("g1", "review_answers", {"reviews": [{}]})
        spec.outcome_file.write_text(
            json.dumps(
                {
                    "execution_id": "exec-g1",
                    "tool": "review_answers",
                    "is_error": False,
                    "result": {"recorded": [7, 8]},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        yield ToolEnd(
            "g1",
            "review_answers",
            {"recorded": [7, 8], "awaiting": [], "remaining": 0},
            False,
        )
        yield RunDone("Graded 2.", None)

    r3 = Runner(resolver=lambda _sel: (StubDriver(emit_grade), ""))
    r3.submit("grade", "os", None, lambda: "p")
    s3 = _wait_settled(r3)
    assert s3["status"] == "done"
    assert len(s3["gate_writes"]) == 1
    assert s3["gate_writes"][0]["tool"] == "review_answers"
    assert s3["gate_writes"][0]["recorded_count"] == 2
    assert s3["steps"].count("2 verdicts recorded") == 1


async def test_runner_stop_and_isolation_abort_race_preserve_confirmed_gate_writes(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    # 1. Stop immediately after accepted submit_tree in outcome_file (before ToolEnd/RunDone).
    wrote_map = threading.Event()
    release_map = threading.Event()

    def emit_map_race(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("m1", "submit_tree", {})
        spec.outcome_file.write_text(
            json.dumps(
                {
                    "execution_id": "exec-race-map",
                    "tool": "submit_tree",
                    "is_error": False,
                    "result": {"accepted": True},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        wrote_map.set()
        release_map.wait(timeout=2.0)

    runner = Runner(resolver=lambda _sel: (StubDriver(emit_map_race), ""))
    snap = runner.submit("map", "os", None, lambda: "p")
    loop = asyncio.get_running_loop()
    _, q = runner.subscribe(loop)
    assert q is not None
    assert wrote_map.wait(timeout=1.0)
    stopped = runner.stop((snap["id"], snap["started_at"]))
    release_map.set()
    assert stopped is not None
    assert stopped["status"] == "stopped"
    assert stopped["map_written"] is True
    assert len(stopped["gate_writes"]) == 1
    assert stopped["gate_writes"][0]["execution_id"] == "exec-race-map"
    assert stopped["isolation_result"]["status"] == "clean"
    assert stopped["host_outcome"]["status"] == "stopped"

    frames: list[tuple[str, dict | None] | None] = []
    while (item := await asyncio.wait_for(q.get(), timeout=2.0)) is not None:
        frames.append(item)
    refresh_steps = [
        data for name, data in frames if name == "step" and data is not None and data["refresh"]
    ]
    assert any(s["step"] == "Topic map stored" for s in refresh_steps)
    done_frame = next(data for name, data in frames if name == "done" and data is not None)
    assert done_frame["status"] == "stopped" and done_frame["map_written"] is True

    # 2. Isolation abort right after accepted submit_questions in outcome_file (rawOutput=None).
    def emit_abort_race(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield ToolStart("q1", "submit_questions", {"questions": [{}]})
        spec.outcome_file.write_text(
            json.dumps(
                {
                    "execution_id": "exec-race-q",
                    "tool": "submit_questions",
                    "is_error": False,
                    "result": {"accepted": [{"index": 0, "id": 55}], "rejected": []},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        yield AuditViolation("Bash", "denied")
        yield RunDone("Ignored.", None)

    runner2 = Runner(resolver=lambda _sel: (StubDriver(emit_abort_race), ""))
    runner2.submit("write", "os", 1, lambda: "p")
    aborted = _wait_settled(runner2)
    assert aborted["status"] == "failed"
    assert aborted["error"]["reason"] == "isolation_violation"
    assert len(aborted["gate_writes"]) == 1
    assert aborted["gate_writes"][0]["execution_id"] == "exec-race-q"
    assert aborted["gate_writes"][0]["accepted_count"] == 1
    assert "1 stored, 0 rejected" in aborted["steps"]
    assert aborted["isolation_result"] == {"status": "violated", "denied": ["Bash"], "unasked": []}


def test_runner_queue_cap_10_stale_stop_missing_terminal_and_observer_independence(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setattr(runs, "SUBSCRIBER_QUEUE_MAX", 1)

    release = threading.Event()
    started = threading.Event()

    def emit_blocking(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        started.set()
        release.wait(timeout=2.0)

    def emit_missing_terminal(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        # Returns cleanly (exit_code=0) without yielding RunDone.

    driver_active = StubDriver(emit_blocking)
    runner = Runner(resolver=lambda _sel: (driver_active, ""))
    try:
        active = runner.submit("write", "os", 100, lambda: "p")
        assert started.wait(timeout=1.0)
        # 10 waiting jobs accepted; 11th rejected with queue_full; duplicate rejected.
        waiting = [
            runner.submit("write", "os", t, lambda: "p") for t in range(1, runs.QUEUE_MAX + 1)
        ]
        assert len(runner.queue_view()) == runs.QUEUE_MAX
        with pytest.raises(RunError) as full_exc:
            runner.submit("write", "os", 99, lambda: "p")
        assert (full_exc.value.reason, full_exc.value.status) == ("queue_full", 409)
        with pytest.raises(RunError) as dup_exc:
            runner.submit("write", "os", 1, lambda: "p")
        assert (dup_exc.value.reason, dup_exc.value.status) == ("already_queued", 409)

        # Removal attempts: succeeds once for waiting id, false on repeat / active / unknown.
        assert runner.remove(waiting[-1]["id"]) is True
        assert runner.remove(waiting[-1]["id"]) is False
        assert runner.remove(active["id"]) is False
        assert runner.remove(99999) is False

        # Stale Stop with mismatched id or timestamp does nothing.
        assert runner.stop((active["id"], "1999-01-01T00:00:00+00:00")) is None
        assert runner.stop((active["id"] + 500, active["started_at"])) is None
        assert runner.view()["status"] == "running"
    finally:
        release.set()
        runner.shutdown()

    # Missing terminal event with exit_code=0 settles failed(host_exit) even without observers.
    missing_handle = StubHandle(emit_missing_terminal, exit_code=0)
    missing_driver = StubDriver(emit_missing_terminal, handle=missing_handle)
    runner_m = Runner(resolver=lambda _sel: (missing_driver, ""))
    runner_m.submit("grade", "os", None, lambda: "p")
    settled_m = _wait_settled(runner_m)
    assert settled_m["status"] == "failed"
    assert settled_m["error"]["reason"] == "host_exit"
    assert settled_m["host_outcome"]["reason"] == "host_exit"


def test_fourth_fixture_driver_discovery_queue_and_snapshot_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    gate = threading.Event()

    def emit_active(spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        gate.wait(timeout=2.0)
        yield ToolStart("t1", "submit_tree", {})
        yield ToolEnd("t1", "submit_tree", {"accepted": True}, False)
        yield RunDone("Mapped with first.", None)

    def emit_queued(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield RunDone("Wrote with fourth.", None)

    fourth = StubDriver(
        emit_queued,
        provider_id="fourth-fixture",
        label="Fourth Fixture",
        supports_default_model=False,
        models=[ModelInfo(id="f-model", label="F Model", efforts=["low", "high"])],
        default_model="f-model",
    )
    offline = StubDriver(
        lambda _s, _h: iter(()),
        provider_id="codex",
        label="Codex",
        discover_err=RunError("no_host", "codex missing", 503),
    )
    claude_no_catalog = StubDriver(
        emit_active,
        provider_id="claude",
        label="Claude Code",
        supports_default_model=True,
        models=None,
        default_model=None,
    )
    # Hack: StubDriver defaults models to [sonnet] when models=None; override to test missing catalog.
    claude_no_catalog._models = None

    monkeypatch.setattr(run_providers, "DRIVERS", (fourth, offline, claude_no_catalog))
    monkeypatch.setattr(run_providers.shell_path, "agent_path", lambda refresh=False: "")

    discovered, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in discovered] == ["fourth-fixture", "codex", "claude"]
    assert [(p.available, p.reason, p.supports_default_model) for p in discovered] == [
        (True, None, False),
        (False, "no_host", False),
        (True, None, True),
    ]

    # Explicit supports_default_model=False refuses model=None even when default_model is populated.
    with pytest.raises(RunError) as no_default_err:
        run_providers.resolve_driver(RunSelection(provider="fourth-fixture", model=None))
    assert (no_default_err.value.reason, no_default_err.value.status) == (
        "invalid_selection",
        400,
    )

    # Missing catalog accepts model=None, effort=None when supports_default_model=True, rejects explicit model.
    drv, _ = run_providers.resolve_driver(RunSelection(provider="claude", model=None))
    assert drv.id == "claude"
    with pytest.raises(RunError) as missing_cat_err:
        run_providers.resolve_driver(RunSelection(provider="claude", model="sonnet"))
    assert (missing_cat_err.value.reason, missing_cat_err.value.status) == (
        "catalog_unavailable",
        503,
    )

    runner = Runner()
    try:
        # Omitted selection falls back to first registered driver (fourth-fixture), which requires explicit model;
        # verify explicit fourth-fixture + queued omitted fallback with claude-first registry!
        monkeypatch.setattr(run_providers, "DRIVERS", (claude_no_catalog, fourth, offline))
        active = runner.submit("map", "os", None, lambda: "map")
        queued = runner.submit(
            "write",
            "os",
            1,
            lambda: "write",
            selection=RunSelection(provider="fourth-fixture", model="f-model", effort="high"),
        )
        assert active["selection"]["provider"] == "claude"
        assert queued["selection"]["provider"] == "fourth-fixture"
        assert RunSnapshot.model_validate(active).attempt_id == active["attempt_id"]
        assert RunSnapshot.model_validate(queued).isolation_result.status == "pending"
        gate.set()
        _wait_until(
            lambda: (
                (v := runner.view()) is not None
                and v["id"] == queued["id"]
                and v["status"] != "running"
            )
        )
        settled_second = runner.view()
        assert settled_second is not None
        snap = RunSnapshot.model_validate(settled_second)
        assert snap.attempt_id == queued["attempt_id"]
        assert snap.host_outcome is not None and snap.host_outcome.status == "completed"
        assert snap.isolation_result.status == "clean"
        assert snap.gate_writes == []
        recent_first = runner.recent_view()[1]
        first_snap = RunSnapshot.model_validate(recent_first)
        assert first_snap.attempt_id == active["attempt_id"]
        assert len(first_snap.gate_writes) == 1
        assert first_snap.gate_writes[0].tool == "submit_tree"
    finally:
        gate.set()
        runner.shutdown()


def test_runner_post_spawn_incompatible_host_sets_isolation_result_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))

    def emit_incompatible(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield RunDone(
            summary="ignored summary",
            error=("incompatible_host", "unsupported ACP protocol version"),
        )

    runner = Runner(resolver=lambda _sel: (StubDriver(emit_incompatible), ""))
    runner.submit("grade", "os", None, lambda: "p")
    settled = _wait_settled(runner)
    assert settled["status"] == "failed"
    assert settled["summary"] is None
    assert settled["error"] == {
        "reason": "incompatible_host",
        "detail": "unsupported ACP protocol version",
    }
    assert settled["host_outcome"] == {
        "status": "failed",
        "reason": "incompatible_host",
        "detail": "unsupported ACP protocol version",
    }
    assert settled["isolation_result"] == {"status": "failed", "denied": [], "unasked": []}
    assert RunSnapshot.model_validate(settled).isolation_result.status == "failed"
    attempts = runner.attempts()
    assert len(attempts) == 1
    assert attempts[0]["isolation_result"]["status"] == "failed"


def test_runner_settle_invalidates_usage_and_dequeue_fails_quota_exhausted_without_switching(
    tmp_path, monkeypatch
):
    from groundly.web import provider_usage

    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    gate = threading.Event()
    invalidated: list[str | None] = []
    monkeypatch.setattr(provider_usage, "invalidate", lambda pid=None: invalidated.append(pid))

    def wait_then_done(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        gate.wait(timeout=5.0)
        yield RunDone(summary="First finished.", error=None)

    def fast_done(_spec: RunSpec, _handle: StubHandle):
        yield ReadyEvent()
        yield RunDone(summary="Third finished.", error=None)

    resolve_calls = {"count": 0}

    def resolve(sel: RunSelection):
        resolve_calls["count"] += 1
        if sel.provider == "codex" and resolve_calls["count"] >= 3:
            # Second queued job's provider became exhausted while waiting in queue!
            raise RunError("quota_exhausted", "Codex limit reached — resets at 14:55", 429)
        if sel.provider == "agy":
            return StubDriver(fast_done, provider_id="agy", label="Antigravity"), ""
        return (
            StubDriver(wait_then_done, provider_id=sel.provider, label=sel.provider.title()),
            "",
        )

    runner = Runner(resolver=resolve)
    try:
        runner.submit("write", "PDSS", 1, lambda: "p1", selection=RunSelection(provider="claude"))
        queued_codex = runner.submit(
            "write", "PDSS", 2, lambda: "p2", selection=RunSelection(provider="codex")
        )
        queued_agy = runner.submit(
            "write", "PDSS", 3, lambda: "p3", selection=RunSelection(provider="agy")
        )
        gate.set()
        _wait_until(
            lambda: (
                (v := runner.view()) is not None
                and v["id"] == queued_agy["id"]
                and v["status"] == "done"
            )
        )
        assert "claude" in invalidated
        recent_codex = next(r for r in runner.recent_view() if r["id"] == queued_codex["id"])
        assert recent_codex["selection"]["provider"] == "codex"
        assert recent_codex["error"] == {
            "reason": "quota_exhausted",
            "detail": "Codex limit reached — resets at 14:55",
        }
        assert recent_codex["host_outcome"] == {
            "status": "not_launched",
            "reason": "quota_exhausted",
            "detail": "Codex limit reached — resets at 14:55",
        }
    finally:
        gate.set()
        runner.shutdown()
