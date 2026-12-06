"""Tests for the neutral RunEvent IR, AgentDriver protocol, and driver-agnostic Runner."""

import asyncio
import os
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
from groundly.web.schemas import ModelInfo, ProviderInfo, RunSelection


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

    id = "claude"
    label = "Claude Code"

    def __init__(self, events_fn, *, handle: StubHandle | None = None, launch_err=None) -> None:
        self.handle = handle or StubHandle(events_fn)
        self._launch_err = launch_err
        self.specs: list[RunSpec] = []

    def discover(self, path_env: str) -> ProviderInfo:
        return ProviderInfo(
            id="claude",
            label=self.label,
            models=[ModelInfo(id="sonnet", label="Sonnet", efforts=["low", "medium", "high"])],
            default_model="sonnet",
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
            yield AuditViolation("Bash", "denied")
            yield ToolStart("t1", "submit_questions", {"questions": [{}]})
            yield ToolEnd("t1", "submit_questions", {"accepted": [1], "rejected": []}, False)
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
