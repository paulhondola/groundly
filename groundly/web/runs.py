"""Page-run orchestration: fixed prompts, tool-derived steps, live stream tracking, and queueing.

Groundly holds no key and builds no client: the page delegates a fixed chore (map, write, or grade)
to a resolved AgentDriver on the student's local CLI. The prompt carries only the flow, subject
name, and optional topic id; course text reaches the run solely through MCP tools. The page learns
what the run did from neutral RunEvent tool outcomes and audit events, never from model prose,
except the final summary shown as text.
"""

import asyncio
import contextlib
import json
import os
import tempfile
import threading
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from groundly.agents.quiz import MASTERY_WINDOW
from groundly.core.paths import groundly_home
from groundly.web import provider_usage, run_providers
from groundly.web.driver import (
    AgentDriver,
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    RunDone,
    RunEvent,
    RunFault,
    RunHandle,
    RunSpec,
    ToolEnd,
    ToolStart,
)
from groundly.web.run_flows import GATE_TOOLS, _skill_path, flow_tools
from groundly.web.run_providers import RunError
from groundly.web.schemas import RunSelection

TARGET_QUESTIONS = MASTERY_WINDOW  # a subtopic is filled to the mastery window
RUN_TIMEOUT_S = 20 * 60
MAX_STEPS = 50
MAX_SUMMARY_CHARS = 2000
MAX_STREAM_CHARS = 2000
DELTA_COALESCE_S = 0.04
SUBSCRIBER_QUEUE_MAX = 256
SSE_KEEPALIVE_S = 15.0
QUEUE_MAX = 10  # waiting items; the one working is not counted
RECENT_MAX = 10
_STDERR_TAIL = 500

RunKind = Literal["write", "grade", "map"]
Resolver = Callable[[RunSelection], tuple[AgentDriver, str]]

_ENDING = (
    " Finish with at most three plain sentences for the student: what was stored or graded,"
    " and what was rejected. Do not tell them to run any command, and do not call any"
    " question, answer key or verdict verified."
)
_PAGE_RUN = "This is a page run. "
_WRITE_LEAF = (
    'Follow the groundly-questions skill for subject "{subject}", topic id {topic_id}:'
    " bring that topic to {target} questions."
)
_WRITE_BIG = (
    'Follow the groundly-questions skill for subject "{subject}": for each subtopic of topic id'
    " {topic_id} that has fewer than {target} questions (see `progress`), bring it to"
    " {target} questions."
)
_GRADE = (
    'Follow the groundly-grade skill for subject "{subject}": review every written answer awaiting'
    " review, calling `review_answers` until `remaining` is 0."
)
_MAP = (
    'Create the first topic map for subject "{subject}" using the packaged groundly-map skill. '
    'Start directly with outline for "{subject}". Skip the interactive connection and '
    "subject checks, indexing, subagents, and remapping. Use only the supplied tools. "
    "If outline shows a map or submit_tree returns map_already_exists, stop."
)


def build_prompt(kind: str, subject: str, topic_id: int | None, big: bool) -> str:
    """The fixed prompt for a flow. `subject` is a validated subject name, `topic_id` an int."""
    if kind == "map":
        template = _MAP
    elif kind == "grade":
        template = _GRADE
    else:
        template = _WRITE_BIG if big else _WRITE_LEAF
    prompt = template.format(subject=subject, topic_id=topic_id, target=TARGET_QUESTIONS)
    return _PAGE_RUN + prompt + _ENDING


def _count(value: object) -> int:
    return len(value) if isinstance(value, list) else 0


_USE_WORDS = {
    "search": "Reading the course",
    "get_page": "Opening a cited page",
    "progress": "Checking question counts",
    "list_subjects": "Checking the subject",
    "topic": "Reading the topic",
    "outline": "Reading the course outline",
    "submit_tree": "Submitting the topic map",
}


class Steps:
    """Turns neutral RunEvents into plain-word steps from tool names, counts, and audit events."""

    def __init__(self) -> None:
        self._names: dict[str, str] = {}
        self._last: str | None = None
        self.map_written = False
        self.map_conflict = False

    def _emit(self, step: str | None, out: list[tuple[str, bool]], refresh: bool) -> None:
        if step and (refresh or step != self._last):
            out.append((step, refresh))
            self._last = step

    def _start_step(self, event: ToolStart) -> str | None:
        name = event.name.removeprefix("mcp__groundly__")
        self._names[event.call_id] = name
        tool_input = event.arguments or {}
        if name == "submit_questions":
            return f"Submitting {_count(tool_input.get('questions'))} questions"
        if name == "review_answers":
            reviews = tool_input.get("reviews")
            if reviews:
                return f"Recording {_count(reviews)} verdicts"
            return "Reading answers awaiting review"
        return _USE_WORDS.get(name)

    def _end_step(self, event: ToolEnd) -> tuple[str | None, bool]:
        if event.is_error:
            return "A tool call failed", False
        name = self._names.get(event.call_id) or event.name.removeprefix("mcp__groundly__")
        data = event.output
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict):
            return None, False
        if name == "submit_questions":
            accepted, rejected = _count(data.get("accepted")), _count(data.get("rejected"))
            return f"{accepted} stored, {rejected} rejected", accepted > 0
        if name == "review_answers" and "recorded" in data:
            recorded = _count(data.get("recorded"))
            return f"{recorded} verdicts recorded", recorded > 0
        if name == "submit_tree":
            if data.get("accepted") is True:
                self.map_written = True
                return "Topic map stored", True
            rejections = data.get("rejections")
            if isinstance(rejections, list) and any(
                isinstance(item, dict) and item.get("reason") == "map_already_exists"
                for item in rejections
            ):
                self.map_conflict = True
                return "A topic map already exists", True
            return "Topic map needs changes", False
        return None, False

    def feed(self, event: RunEvent) -> list[tuple[str, bool]]:
        """Consume one RunEvent and return ``(step_text, refresh)`` pairs."""
        out: list[tuple[str, bool]] = []
        if isinstance(event, ToolStart):
            self._emit(self._start_step(event), out, False)
        elif isinstance(event, ToolEnd):
            step, block_refresh = self._end_step(event)
            self._emit(step, out, block_refresh)
        elif isinstance(event, AuditViolation):
            if event.action == "denied":
                self._emit(f"[audit] Denied {event.tool}", out, False)
            else:
                self._emit(f"[audit] Unasked tool: {event.tool}", out, False)
        return out


@dataclass(frozen=True)
class PhaseEvent:
    """Live activity phase and plain-language tool label emitted by StreamTracker."""

    phase: str | None
    active_tool: str | None


@dataclass(frozen=True)
class DeltaEvent:
    """Live plain-text stream delta (or reset marker) emitted by StreamTracker."""

    channel: str
    text: str
    reset: bool = False


def _tool_phase(name: str, tool_input: dict | None = None) -> tuple[str, str | None]:
    """Map a stripped Groundly tool name (and optional input) to (phase, active_tool)."""
    if name == "submit_questions":
        return "writing", "Drafting questions"
    if name == "submit_tree":
        return "writing", "Submitting the topic map"
    if name == "review_answers":
        reviews = (tool_input or {}).get("reviews")
        return ("writing" if reviews else "reading"), "Reviewing answers"
    return "reading", _USE_WORDS.get(name)


class StreamTracker:
    """Tracks live run phase, active tool, and tail-capped rolling current-turn thought."""

    def __init__(self) -> None:
        self.phase: str | None = "starting"
        self.active_tool: str | None = None
        self.thought: str = ""
        self.thought_channel: str | None = None

    def reset_settled(self) -> None:
        """Clear live streaming state once the run reaches any terminal status."""
        self.phase = None
        self.active_tool = None
        self.thought = ""
        self.thought_channel = None

    def _append_thought(self, channel: str, text: str) -> DeltaEvent | None:
        if not text:
            return None
        self.thought = (self.thought + text)[-MAX_STREAM_CHARS:]
        self.thought_channel = channel
        return DeltaEvent(channel, text)

    def feed(self, event: RunEvent) -> list[PhaseEvent | DeltaEvent]:
        """Consume one RunEvent and return any PhaseEvent or DeltaEvent updates."""
        if isinstance(event, ReadyEvent):
            self.phase = "thinking"
            self.active_tool = None
            return [PhaseEvent(self.phase, self.active_tool)]
        if isinstance(event, DeltaBlockStart):
            self.phase = "thinking"
            self.active_tool = None
            self.thought = ""
            self.thought_channel = event.channel
            return [PhaseEvent("thinking", None), DeltaEvent(event.channel, "", reset=True)]
        if isinstance(event, DeltaChunk):
            ev = self._append_thought(event.channel, event.text)
            return [ev] if ev is not None else []
        if isinstance(event, ToolStart):
            name = event.name.removeprefix("mcp__groundly__")
            phase, active_tool = _tool_phase(name, event.arguments)
            if (phase, active_tool) == (self.phase, self.active_tool):
                return []
            self.phase, self.active_tool = phase, active_tool
            return [PhaseEvent(phase, active_tool)]
        if isinstance(event, ToolEnd):
            self.phase = "thinking"
            self.active_tool = None
            return [PhaseEvent("thinking", None)]
        return []


def _limit_words(seconds: float) -> str:
    if seconds >= 60:
        return f"{seconds / 60:g} minute"
    return f"{seconds:g} second"


def _clear_live(run: dict) -> None:
    run["phase"] = None
    run["active_tool"] = None
    run["thought"] = ""
    run["thought_channel"] = None


_Subscriber = tuple[
    asyncio.AbstractEventLoop,
    asyncio.Queue[tuple[str, dict | None] | None],
]


def _new_isolation_result() -> dict[str, Any]:
    return {"status": "pending", "denied": [], "unasked": []}


def _copy_isolation_result(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return _new_isolation_result()
    return {
        "status": value.get("status", "pending"),
        "denied": list(value.get("denied", ())),
        "unasked": list(value.get("unasked", ())),
    }


def _copy(run: dict) -> dict:
    error = run.get("error")
    host_outcome = run.get("host_outcome")
    out = {
        **run,
        "selection": dict(run["selection"]),
        "steps": list(run["steps"]),
        "error": error and dict(error),
    }
    if "host_outcome" in run:
        out["host_outcome"] = dict(host_outcome) if isinstance(host_outcome, dict) else host_outcome
    if "isolation_result" in run:
        out["isolation_result"] = _copy_isolation_result(run["isolation_result"])
    if "gate_writes" in run:
        out["gate_writes"] = [dict(w) for w in run["gate_writes"]]
    return out


def _new_run(
    run_id: int,
    kind: str,
    subject: str,
    topic_id: int | None,
    selection: dict,
    *,
    attempt_id: str | None = None,
) -> dict:
    return {
        "id": run_id,
        "attempt_id": attempt_id or uuid.uuid4().hex,
        "kind": kind,
        "subject": subject,
        "topic_id": topic_id,
        "selection": selection,
        "map_written": False,
        "status": "queued",
        "phase": None,
        "active_tool": None,
        "thought": "",
        "thought_channel": None,
        "steps": [],
        "summary": None,
        "error": None,
        "host_outcome": None,
        "isolation_result": _new_isolation_result(),
        "gate_writes": [],
        "started_at": datetime.now(UTC).isoformat(timespec="microseconds"),
    }


def _host_outcome_for(status: str, error: tuple[str, str] | None) -> dict[str, Any]:
    if status == "done":
        return {"status": "completed", "reason": None, "detail": None}
    if status == "stopped":
        return {"status": "stopped", "reason": "stopped", "detail": None}
    if error is not None:
        reason, detail = error
        if reason == "timeout":
            return {"status": "timeout", "reason": reason, "detail": detail}
        if reason == "isolation_violation":
            return {"status": "aborted", "reason": reason, "detail": detail}
        return {"status": "failed", "reason": reason, "detail": detail}
    return {"status": status, "reason": None, "detail": None}


def _unwrap_gate_result(data: Any) -> dict[str, Any] | None:
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        return data["result"]
    return data if isinstance(data, dict) else None


def _canonical_gate_payload(
    tool: str, data: dict[str, Any]
) -> tuple[str, dict[str, Any] | None, bool]:
    if tool == "submit_tree":
        if data.get("accepted") is True:
            return "submit_tree:accepted", {"tool": "submit_tree", "accepted": True}, True
        rejections = data.get("rejections")
        conflict = isinstance(rejections, list) and any(
            isinstance(item, dict) and item.get("reason") == "map_already_exists"
            for item in rejections
        )
        key = (
            "submit_tree:map_already_exists"
            if conflict
            else json.dumps(data, sort_keys=True, default=str)
        )
        return key, None, False
    if tool == "submit_questions":
        accepted = data.get("accepted") if isinstance(data.get("accepted"), list) else []
        rejected = data.get("rejected") if isinstance(data.get("rejected"), list) else []
        key = json.dumps({"accepted": accepted, "rejected": rejected}, sort_keys=True, default=str)
        entry = (
            {
                "tool": "submit_questions",
                "accepted_count": len(accepted),
                "rejected_count": len(rejected),
                "accepted": list(accepted),
            }
            if accepted
            else None
        )
        return key, entry, False
    if tool == "review_answers":
        if "recorded" not in data:
            return "review_answers:read", None, False
        recorded = data.get("recorded") if isinstance(data.get("recorded"), list) else []
        key = json.dumps({"recorded": recorded}, sort_keys=True, default=str)
        entry = (
            {
                "tool": "review_answers",
                "recorded_count": len(recorded),
                "recorded": list(recorded),
            }
            if recorded
            else None
        )
        return key, entry, False
    return json.dumps(data, sort_keys=True, default=str), None, False


def _pop_write_match(
    entries: list[tuple[str, str, dict[str, Any]]],
    tool: str,
    key: str,
    *,
    execution_id: str | None = None,
) -> dict[str, Any] | None:
    if execution_id is not None:
        for idx, (_, _, entry) in enumerate(entries):
            if entry.get("execution_id") == execution_id:
                return entries.pop(idx)[2]
    for idx, (e_tool, e_key, _) in enumerate(entries):
        if e_tool == tool and e_key == key:
            return entries.pop(idx)[2]
    return None


def _pop_nonwrite_match(entries: list[tuple[str, str]], tool: str, key: str) -> bool:
    for idx, (e_tool, e_key) in enumerate(entries):
        if e_tool == tool and e_key == key:
            entries.pop(idx)
            return True
    return False


class _RunOutcomeTracker:
    """Reconcile authoritative outcome_file gate writes with ACP ToolEnd events once per write."""

    def __init__(self, outcome_file: Path, steps: Steps) -> None:
        self.outcome_file = outcome_file
        self.steps = steps
        self.offset = 0
        self.line_idx = 0
        self.seen_exec_ids: set[str] = set()
        self.seen_acp_calls: set[str] = set()
        self.gate_writes: list[dict[str, Any]] = []
        self.unmatched_file_writes: list[tuple[str, str, dict[str, Any]]] = []
        self.unmatched_acp_writes: list[tuple[str, str, dict[str, Any]]] = []
        self.unmatched_file_nonwrites: list[tuple[str, str]] = []
        self.unmatched_acp_nonwrites: list[tuple[str, str]] = []

    def sync_run(self, run: dict) -> None:
        run["map_written"] = self.steps.map_written
        run["gate_writes"] = [dict(w) for w in self.gate_writes]

    def drain_outcome_file(self) -> list[tuple[str, bool]]:
        try:
            with self.outcome_file.open("rb") as fh:
                fh.seek(self.offset)
                chunk = fh.read()
        except OSError:
            return []
        last_nl = chunk.rfind(b"\n")
        if last_nl < 0:
            return []
        self.offset += last_nl + 1
        steps_out: list[tuple[str, bool]] = []
        for raw_line in chunk[:last_nl].decode("utf-8", errors="replace").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            self.line_idx += 1
            raw_eid = row.get("execution_id")
            exec_id = raw_eid if isinstance(raw_eid, str) and raw_eid else None
            dedup_key = exec_id or f"line:{self.line_idx}"
            if dedup_key in self.seen_exec_ids:
                continue
            self.seen_exec_ids.add(dedup_key)

            tool = row.get("tool")
            is_error = bool(row.get("is_error", False))
            if is_error or not isinstance(tool, str) or tool not in GATE_TOOLS:
                continue
            data = _unwrap_gate_result(row.get("result"))
            if data is None:
                continue
            key, entry_tpl, is_map = _canonical_gate_payload(tool, data)
            if entry_tpl is not None:
                matched = _pop_write_match(
                    self.unmatched_acp_writes, tool, key, execution_id=exec_id
                )
                if matched is not None:
                    if exec_id is not None and matched.get("execution_id") is None:
                        matched["execution_id"] = exec_id
                    continue
                if is_map and any(w["tool"] == "submit_tree" for w in self.gate_writes):
                    continue
                entry = {"execution_id": exec_id, "call_id": None, **entry_tpl}
                self.gate_writes.append(entry)
                self.unmatched_file_writes.append((tool, key, entry))
                steps_out.extend(self.steps.feed(ToolEnd("", tool, data, False)))
            else:
                if tool == "review_answers" and "recorded" not in data:
                    continue
                if _pop_nonwrite_match(self.unmatched_acp_nonwrites, tool, key):
                    continue
                self.unmatched_file_nonwrites.append((tool, key))
                steps_out.extend(self.steps.feed(ToolEnd("", tool, data, False)))
        return steps_out

    def record_acp_tool_end(self, event: ToolEnd) -> list[tuple[str, bool]]:
        out = self.drain_outcome_file()
        if event.call_id in self.seen_acp_calls:
            return out
        self.seen_acp_calls.add(event.call_id)
        name = self.steps._names.get(event.call_id) or event.name.removeprefix("mcp__groundly__")
        if event.is_error or event.output is None or name not in GATE_TOOLS:
            out.extend(self.steps.feed(event))
            return out
        data = _unwrap_gate_result(event.output)
        if data is None:
            out.extend(self.steps.feed(event))
            return out
        raw_eid = event.output.get("execution_id") if isinstance(event.output, dict) else None
        exec_id = raw_eid if isinstance(raw_eid, str) and raw_eid else None
        key, entry_tpl, is_map = _canonical_gate_payload(name, data)
        if entry_tpl is not None:
            matched = _pop_write_match(self.unmatched_file_writes, name, key, execution_id=exec_id)
            if matched is not None:
                if exec_id is not None and matched.get("execution_id") == exec_id:
                    matched["call_id"] = event.call_id
                return out
            if is_map and any(w["tool"] == "submit_tree" for w in self.gate_writes):
                return out
            entry = {"execution_id": exec_id, "call_id": event.call_id, **entry_tpl}
            self.gate_writes.append(entry)
            self.unmatched_acp_writes.append((name, key, entry))
            out.extend(self.steps.feed(event))
            return out
        if name == "review_answers" and "recorded" not in data:
            out.extend(self.steps.feed(event))
            return out
        if _pop_nonwrite_match(self.unmatched_file_nonwrites, name, key):
            return out
        self.unmatched_acp_nonwrites.append((name, key))
        out.extend(self.steps.feed(event))
        return out


class Runner:
    """One run working at a time across the page; up to QUEUE_MAX more wait in click order.
    State lives in memory only."""

    def __init__(self, mcp_url: str | None = None, resolver: Resolver | None = None) -> None:
        self.mcp_url = mcp_url
        self._resolver = resolver
        self._lock = threading.Lock()
        self._run: dict | None = None
        self._handle: RunHandle | None = None
        self._next_id = 1
        # Waiting items: {"run": queued snapshot, "prepare": prompt builder, "selection": ...}.
        self._queue: deque[dict] = deque()
        # The item taken off the front whose re-check runs outside the lock; it holds the line.
        self._starting: dict | None = None
        self._recent: deque[dict] = deque(maxlen=RECENT_MAX)  # settled snapshots, newest first
        self._attempts: deque[dict] = deque(maxlen=100)  # all attempts incl. pre-launch failures
        self._outcome_trackers: dict[int, _RunOutcomeTracker] = {}
        self._pending_attempt_id: str | None = None
        self._closed = False
        self._subscribers: set[_Subscriber] = set()
        self._pending_delta: tuple[str, str, bool] | None = None
        self._delta_timer: threading.Timer | None = None

    def attempts(self) -> list[dict]:
        """Return recent attempt settlement records (newest first), including pre-launch failures."""
        with self._lock:
            return [_copy(entry) for entry in self._attempts]

    def attempt(self, attempt_id: str) -> dict | None:
        """Look up one attempt record by its allocated attempt_id."""
        with self._lock:
            for entry in self._attempts:
                if entry.get("attempt_id") == attempt_id:
                    return _copy(entry)
            return None

    def _upsert_attempt_locked(self, record: dict) -> None:
        aid = record.get("attempt_id")
        snap = _copy(record)
        for idx, existing in enumerate(self._attempts):
            if existing.get("attempt_id") == aid:
                self._attempts[idx] = snap
                return
        self._attempts.appendleft(snap)

    def _resolve(self, selection: RunSelection) -> tuple[AgentDriver, str]:
        if self._resolver is None:
            return run_providers.resolve_driver(selection)
        return self._resolver(selection)

    def view(self) -> dict | None:
        with self._lock:
            return self._snapshot()

    def queue_view(self) -> list[dict]:
        with self._lock:
            return self._queue_locked()

    def recent_view(self) -> list[dict]:
        with self._lock:
            return [_copy(run) for run in self._recent]

    def state(self) -> dict:
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> dict:
        return {"run": self._snapshot(), **self._queue_state_locked()}

    def _waiting_locked(self) -> list[dict]:
        """Waiting items in order, led by the one re-checking at the front: it still waits."""
        head = self._starting
        front = [head] if head is not None and not head.get("cancelled") else []
        return [*front, *self._queue]

    def _queue_locked(self) -> list[dict]:
        return [_copy(item["run"]) for item in self._waiting_locked()]

    def _snapshot(self) -> dict | None:
        return None if self._run is None else _copy(self._run)

    def _idle_locked(self) -> bool:
        """Nothing is working, starting or waiting: the stream has nothing more to say."""
        running = self._run is not None and self._run["status"] == "running"
        return not running and self._starting is None and not self._queue

    def _close_stream_if_idle_locked(self) -> None:
        if self._idle_locked():
            self._publish_locked("", None)
            self._subscribers.clear()

    def _queue_state_locked(self) -> dict:
        return {"queue": self._queue_locked(), "recent": [_copy(run) for run in self._recent]}

    def _publish_queue_locked(self) -> None:
        self._publish_locked("queue", self._queue_state_locked())

    def subscribe(
        self, loop: asyncio.AbstractEventLoop
    ) -> tuple[dict, asyncio.Queue[tuple[str, dict | None] | None] | None]:
        """Capture the run, queue and recent outcomes at the point of subscription."""
        with self._lock:
            if self._run is not None and self._run["status"] == "running":
                self._flush_deltas_locked(self._run)
            state = self._state_locked()
            if not self._idle_locked():
                queue: asyncio.Queue[tuple[str, dict | None] | None] = asyncio.Queue(
                    maxsize=SUBSCRIBER_QUEUE_MAX
                )
                self._subscribers.add((loop, queue))
                return state, queue
            return state, None

    def unsubscribe(
        self,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[tuple[str, dict | None] | None],
    ) -> None:
        """Detach a subscriber queue from future notifications."""
        with self._lock:
            self._subscribers.discard((loop, queue))

    @staticmethod
    def _drain_queue(
        queue: asyncio.Queue[tuple[str, dict | None] | None],
    ) -> list[tuple[str, dict | None] | None]:
        drained: list[tuple[str, dict | None] | None] = []
        while True:
            try:
                drained.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                return drained

    @staticmethod
    def _enqueue(
        queue: asyncio.Queue[tuple[str, dict | None] | None],
        event_name: str,
        data: dict | None,
        snapshot_fallback: dict | None = None,
        queue_fallback: dict | None = None,
    ) -> None:
        """Put one frame; on overflow, drop the stale frames and resync the run and the queue."""
        item: tuple[str, dict | None] | None = None if data is None else (event_name, data)
        try:
            queue.put_nowait(item)
            return
        except asyncio.QueueFull:
            pass
        drained = Runner._drain_queue(queue)
        if item is None:
            for old in drained:
                if old is not None and old[0] == "done" and queue.qsize() < queue.maxsize - 1:
                    with contextlib.suppress(asyncio.QueueFull):
                        queue.put_nowait(old)
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)
            return
        if event_name == "done":
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(item)
        elif snapshot_fallback is not None:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(("snapshot", snapshot_fallback))
        if queue_fallback is not None:  # a drained `queue` frame is not lost
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(("queue", queue_fallback))

    def _publish_locked(
        self,
        event_name: str,
        data: dict | None,
        *,
        snapshot_fallback: dict | None = None,
    ) -> None:
        if not self._subscribers:
            return
        if snapshot_fallback is None and data is not None and event_name != "done":
            snapshot_fallback = self._snapshot()
        queue_fallback = None if data is None else self._queue_state_locked()
        for loop, queue in list(self._subscribers):
            try:
                loop.call_soon_threadsafe(
                    self._enqueue, queue, event_name, data, snapshot_fallback, queue_fallback
                )
            except RuntimeError:
                self._subscribers.discard((loop, queue))

    def _publish(
        self,
        event_name: str,
        data: dict | None,
        *,
        snapshot_fallback: dict | None = None,
    ) -> None:
        """Schedule an event (or None sentinel when data is None) to all subscribers."""
        with self._lock:
            self._publish_locked(event_name, data, snapshot_fallback=snapshot_fallback)

    def _cancel_delta_timer_locked(self) -> None:
        if self._delta_timer is not None:
            self._delta_timer.cancel()
            self._delta_timer = None

    def _flush_deltas_locked(self, run: dict) -> None:
        self._cancel_delta_timer_locked()
        if self._pending_delta is None:
            return
        channel, text, reset = self._pending_delta
        self._pending_delta = None
        self._publish_locked(
            "delta",
            {"id": run["id"], "channel": channel, "text": text, "reset": reset},
        )

    def _arm_delta_timer_locked(self, run: dict) -> None:
        if self._delta_timer is not None:
            return
        timer: threading.Timer

        def fire() -> None:
            with self._lock:
                if self._delta_timer is not timer:
                    return
                self._delta_timer = None
                if self._run is not run or run["status"] != "running":
                    self._pending_delta = None
                    return
                self._flush_deltas_locked(run)

        timer = threading.Timer(DELTA_COALESCE_S, fire)
        timer.daemon = True
        self._delta_timer = timer
        timer.start()

    def _apply_tracker_events_locked(
        self, run: dict, events: list[PhaseEvent | DeltaEvent]
    ) -> None:
        for ev in events:
            if isinstance(ev, PhaseEvent):
                if (ev.phase, ev.active_tool) == (run["phase"], run["active_tool"]):
                    continue
                self._flush_deltas_locked(run)
                run["phase"] = ev.phase
                run["active_tool"] = ev.active_tool
                self._publish_locked(
                    "phase",
                    {"id": run["id"], "phase": ev.phase, "active_tool": ev.active_tool},
                )
            else:
                if ev.reset or (
                    self._pending_delta is not None and self._pending_delta[0] != ev.channel
                ):
                    self._flush_deltas_locked(run)
                run["thought"] = (
                    ev.text[-MAX_STREAM_CHARS:]
                    if ev.reset
                    else (run["thought"] + ev.text)[-MAX_STREAM_CHARS:]
                )
                run["thought_channel"] = ev.channel
                if self._pending_delta is None:
                    text, reset = ev.text, ev.reset
                else:
                    _, prev_text, prev_reset = self._pending_delta
                    text, reset = prev_text + ev.text, prev_reset
                if len(text) > MAX_STREAM_CHARS:
                    text, reset = text[-MAX_STREAM_CHARS:], True
                self._pending_delta = (ev.channel, text, reset)
                self._arm_delta_timer_locked(run)

    def _apply_steps_locked(self, run: dict, step_items: list[tuple[str, bool]]) -> None:
        if not step_items:
            return
        self._flush_deltas_locked(run)
        for step_text, refresh in step_items:
            run["steps"] = (run["steps"] + [step_text])[-MAX_STEPS:]
            self._publish_locked(
                "step",
                {"id": run["id"], "step": step_text, "refresh": refresh},
            )

    def _sync_outcome_locked(self, run: dict) -> None:
        tracker = self._outcome_trackers.get(id(run))
        if tracker is None:
            return
        step_items = tracker.drain_outcome_file()
        tracker.sync_run(run)
        if step_items:
            self._apply_steps_locked(run, step_items)

    def _settle_locked(
        self,
        run: dict,
        status: str,
        *,
        error: tuple[str, str] | None = None,
        summary: str | None = None,
        host_outcome: dict[str, Any] | None = None,
    ) -> bool:
        """Atomically settle ``run`` once, preserve confirmed writes, record recent and emit
        done; the stream ends only if nothing waits."""
        if self._run is not run or run["status"] != "running":
            return False
        self._sync_outcome_locked(run)
        self._flush_deltas_locked(run)
        if summary is not None:
            run["summary"] = summary
        run["status"] = status
        run["error"] = error and {"reason": error[0], "detail": error[1]}
        if "host_outcome" in run:
            run["host_outcome"] = host_outcome or _host_outcome_for(status, error)
        if isinstance(run.get("isolation_result"), dict) and (
            run["isolation_result"].get("status") == "pending"
        ):
            run["isolation_result"]["status"] = (
                "failed" if error is not None and error[0] == "incompatible_host" else "clean"
            )
        _clear_live(run)
        snapshot = _copy(run)
        # Recorded first, so an overflow resync sent with `done` already lists this run.
        self._recent.appendleft({**snapshot, "steps": []})
        if "attempt_id" in snapshot:
            self._upsert_attempt_locked(snapshot)
        self._publish_locked("done", snapshot, snapshot_fallback=snapshot)
        self._close_stream_if_idle_locked()
        return True

    def submit(
        self,
        kind: RunKind,
        subject: str,
        topic_id: int | None,
        prepare: Callable[[], str],
        *,
        selection: RunSelection | None = None,
    ) -> dict:
        """Start the run now if nothing works or waits, else queue it. `prepare` runs the
        route's checks and builds the prompt; it runs at click and again when a queued item
        reaches the front, so a doomed click is refused straight away."""
        attempt_id = uuid.uuid4().hex
        resolved_selection = (
            selection if selection is not None else run_providers.default_selection()
        )
        selection_dump = (
            resolved_selection.model_dump()
            if resolved_selection is not None
            else {"provider": None, "model": None, "effort": None}
        )
        try:
            if resolved_selection is None:
                raise RunError("provider_unavailable", "no agent provider is available", 503)
            # Outside the lock: resolving the driver can inspect PATH or probe a CLI.
            driver, path_env = self._resolve(resolved_selection)
            prompt = prepare()
            with self._lock:
                # A click still checking when the page shut down must leave no process behind.
                if self._closed:
                    raise RunError("page_closing", "the page is shutting down", 503)
                # Check handle liveness too: after settling, the subprocess may still be exiting.
                if not self._live_locked() and self._starting is None and not self._queue:
                    self._pending_attempt_id = attempt_id
                    try:
                        snapshot = self._spawn_locked(
                            self._next_id,
                            kind,
                            subject,
                            topic_id,
                            prompt,
                            driver,
                            resolved_selection,
                            path_env,
                        )
                    finally:
                        self._pending_attempt_id = None
                    self._next_id += 1
                    return snapshot
                key = (kind, subject, topic_id)
                waiting = self._waiting_locked()
                claimed = [item["run"] for item in waiting]
                if self._run is not None and self._run["status"] == "running":
                    claimed.append(self._run)
                if any((r["kind"], r["subject"], r["topic_id"]) == key for r in claimed):
                    raise RunError(
                        "already_queued", "this chore is already working or waiting", 409
                    )
                if len(waiting) >= QUEUE_MAX:
                    raise RunError("queue_full", f"{QUEUE_MAX} runs are already waiting", 409)
                run = _new_run(
                    self._next_id,
                    kind,
                    subject,
                    topic_id,
                    selection_dump,
                    attempt_id=attempt_id,
                )
                self._next_id += 1
                self._queue.append(
                    {"run": run, "prepare": prepare, "selection": resolved_selection}
                )
                self._upsert_attempt_locked(run)
                self._publish_queue_locked()
                return _copy(run)
        except Exception as exc:
            fault = (
                exc
                if isinstance(exc, RunError)
                else RunError("start_failed", "the run could not start", 500)
            )
            failed_attempt = {
                **_new_run(
                    0,
                    kind,
                    subject,
                    topic_id,
                    selection_dump,
                    attempt_id=attempt_id,
                ),
                "id": None,
                "status": "failed",
                "error": {"reason": fault.reason, "detail": fault.detail},
                "host_outcome": {
                    "status": "not_launched",
                    "reason": fault.reason,
                    "detail": fault.detail,
                },
                "isolation_result": {
                    "status": "failed" if fault.reason == "incompatible_host" else "not_launched",
                    "denied": [],
                    "unasked": [],
                },
            }
            with self._lock:
                self._upsert_attempt_locked(failed_attempt)
            raise

    def remove(self, run_id: int) -> bool:
        """Take a waiting item off the queue; the working run is ended with `stop` instead."""
        with self._lock:
            item = next((i for i in self._waiting_locked() if i["run"]["id"] == run_id), None)
            if item is None:
                return False
            if item is self._starting:
                item["cancelled"] = True
            else:
                self._queue.remove(item)
            self._publish_queue_locked()
            self._close_stream_if_idle_locked()
            return True

    def _advance(self) -> None:
        """Start waiting items in click order once the last handle has exited. An item that
        no longer passes its checks, or whose agent cannot start, settles failed into recent
        without spawning, and the next is tried."""
        while True:
            with self._lock:
                if self._closed or self._starting is not None or self._live_locked():
                    return
                if not self._queue:
                    return
                item = self._starting = self._queue.popleft()
            run = item["run"]
            prepared: tuple[AgentDriver, str, str] | Exception
            try:
                driver, path_env = self._resolve(item["selection"])
                prepared = driver, path_env, item["prepare"]()
            except Exception as exc:  # noqa: BLE001 - handle the failure under the lock
                prepared = exc
            with self._lock:
                if self._closed:
                    self._starting = None
                    return
                if item.get("cancelled"):
                    self._starting = None
                    self._close_stream_if_idle_locked()
                    continue
                # Keep the reservation through spawn or failure, then publish the new state.
                try:
                    if isinstance(prepared, Exception):
                        raise prepared
                    driver, path_env, prompt = prepared
                    snapshot = self._spawn_locked(
                        run["id"],
                        run["kind"],
                        run["subject"],
                        run["topic_id"],
                        prompt,
                        driver,
                        item["selection"],
                        path_env,
                    )
                except Exception as exc:  # noqa: BLE001 - a broken item must not stall the queue
                    # Restrict unhandled errors to a fixed detail on paired devices.
                    fault = (
                        exc
                        if isinstance(exc, RunError)
                        else RunError("start_failed", "the run could not start", 500)
                    )
                    error = {"reason": fault.reason, "detail": fault.detail}
                    failed_run = {
                        **run,
                        "status": "failed",
                        "error": error,
                        "host_outcome": {
                            "status": "not_launched",
                            "reason": fault.reason,
                            "detail": fault.detail,
                        },
                        "isolation_result": {
                            "status": (
                                "failed" if fault.reason == "incompatible_host" else "not_launched"
                            ),
                            "denied": [],
                            "unasked": [],
                        },
                        "gate_writes": [],
                    }
                    self._recent.appendleft(failed_run)
                    self._upsert_attempt_locked(failed_run)
                    self._starting = None
                    self._publish_queue_locked()
                    self._close_stream_if_idle_locked()
                else:
                    self._starting = None
                    self._publish_locked("snapshot", snapshot)
                    self._publish_queue_locked()
                    return

    def _spawn_locked(
        self,
        run_id: int,
        kind: RunKind,
        subject: str,
        topic_id: int | None,
        prompt: str,
        driver: AgentDriver,
        selection: RunSelection,
        path_env: str,
    ) -> dict:
        """Launch the driver handle and reader thread under the lock.

        A start that fails removes the temporary outcome file, raises RunError, and records nothing.
        """
        effective_attempt_id = (
            self._pending_attempt_id
            or (self._starting["run"]["attempt_id"] if self._starting is not None else None)
            or uuid.uuid4().hex
        )
        self._pending_attempt_id = None
        run_dir = groundly_home() / ".host-run"
        run_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=run_dir, prefix="groundly-outcomes-", suffix=".jsonl", delete=False
        ) as fh:
            outcome_file = Path(fh.name)
        os.chmod(outcome_file, 0o600)
        spec = RunSpec(
            kind=kind,
            subject=subject,
            topic_id=topic_id,
            prompt=prompt,
            skill_path=_skill_path(kind),
            allowed_tools=flow_tools(kind),
            selection=selection,
            cwd=run_dir,
            path_env=path_env,
            mcp_url=self.mcp_url,
            outcome_file=outcome_file,
        )
        try:
            handle = driver.launch(spec)
        except OSError as exc:
            with contextlib.suppress(OSError):
                outcome_file.unlink(missing_ok=True)
            raise RunError(
                "host_start_failed", f"Could not start {driver.label}: {exc.strerror}", 503
            ) from exc
        except BaseException:
            with contextlib.suppress(OSError):
                outcome_file.unlink(missing_ok=True)
            raise
        run = {
            **_new_run(
                run_id,
                kind,
                subject,
                topic_id,
                selection.model_dump(),
                attempt_id=effective_attempt_id,
            ),
            "status": "running",
            "phase": "starting",
        }
        steps = Steps()
        tracker = _RunOutcomeTracker(outcome_file, steps)
        self._cancel_delta_timer_locked()
        self._pending_delta = None
        self._run, self._handle = run, handle
        self._outcome_trackers[id(run)] = tracker
        self._upsert_attempt_locked(run)
        timer = threading.Timer(
            RUN_TIMEOUT_S,
            self._end,
            (
                handle,
                run,
                "failed",
                ("timeout", f"the run passed the {_limit_words(RUN_TIMEOUT_S)} limit"),
            ),
        )
        timer.daemon = True
        timer.start()
        try:
            threading.Thread(
                target=self._read,
                args=(handle, run, timer, driver.label, outcome_file, steps, tracker),
                daemon=True,
            ).start()
        except BaseException:
            timer.cancel()
            self._outcome_trackers.pop(id(run), None)
            self._run, self._handle = None, None
            with contextlib.suppress(Exception):
                handle.stop()
            with contextlib.suppress(OSError):
                outcome_file.unlink(missing_ok=True)
            raise
        return _copy(run)

    def _end(
        self,
        handle: RunHandle,
        run: dict,
        status: str,
        error: tuple[str, str] | None = None,
        *,
        host_outcome: dict[str, Any] | None = None,
    ) -> None:
        """Settle a running run (first settlement wins), then stop its handle."""
        with self._lock:
            self._settle_locked(run, status, error=error, host_outcome=host_outcome)
        handle.stop()

    def _read(
        self,
        handle: RunHandle,
        run: dict,
        timer: threading.Timer,
        label: str,
        outcome_file: Path,
        steps: Steps,
        outcome_tracker: _RunOutcomeTracker,
    ) -> None:
        tracker = StreamTracker()
        try:
            for event in handle.events():
                with self._lock:
                    if self._run is not run or run["status"] != "running":
                        continue
                try:
                    if isinstance(event, AuditViolation):
                        step_items = steps.feed(event)
                        detail = (
                            f"Denied non-Groundly tool {event.tool}"
                            if event.action == "denied"
                            else f"Unasked non-Groundly tool {event.tool}"
                        )
                        with self._lock:
                            if self._run is run and run["status"] == "running":
                                iso = run.setdefault("isolation_result", _new_isolation_result())
                                bucket = "denied" if event.action == "denied" else "unasked"
                                iso[bucket].append(event.tool)
                                iso["status"] = "violated"
                                self._apply_steps_locked(run, step_items)
                        self._end(
                            handle,
                            run,
                            "failed",
                            ("isolation_violation", detail),
                            host_outcome={
                                "status": "aborted",
                                "reason": "isolation_violation",
                                "detail": detail,
                            },
                        )
                        break

                    if isinstance(event, RunDone):
                        tracker_events = tracker.feed(event)
                        with self._lock:
                            if self._run is run and run["status"] == "running":
                                pre_steps = outcome_tracker.drain_outcome_file()
                                outcome_tracker.sync_run(run)
                                self._apply_tracker_events_locked(run, tracker_events)
                                self._apply_steps_locked(run, pre_steps)
                                summary = (
                                    event.summary[:MAX_SUMMARY_CHARS]
                                    if event.summary is not None
                                    else None
                                )
                                error = event.error
                                if error is not None:
                                    summary = None
                                elif run["kind"] == "map" and not steps.map_written:
                                    error = (
                                        ("map_already_exists", "This subject already has a map.")
                                        if steps.map_conflict
                                        else (
                                            "no_map_written",
                                            "The agent ended without storing a topic map.",
                                        )
                                    )
                                    summary = None
                                self._settle_locked(
                                    run,
                                    "failed" if error else "done",
                                    error=error,
                                    summary=summary,
                                )
                        with contextlib.suppress(OSError):
                            outcome_file.unlink(missing_ok=True)
                        continue

                    tracker_events = tracker.feed(event)
                    with self._lock:
                        if self._run is run and run["status"] == "running":
                            if isinstance(event, ToolEnd):
                                step_items = outcome_tracker.record_acp_tool_end(event)
                                outcome_tracker.sync_run(run)
                                self._apply_steps_locked(run, step_items)
                                self._apply_tracker_events_locked(run, tracker_events)
                            else:
                                step_items = steps.feed(event)
                                self._apply_tracker_events_locked(run, tracker_events)
                                self._apply_steps_locked(run, step_items)
                except Exception as e:  # noqa: BLE001 - unreadable driver event fails the run
                    detail = f"unreadable output from {label} ({type(e).__name__}: {e})"
                    self._end(handle, run, "failed", ("host_error", detail))
                    break
        except RunFault as fault:
            self._end(handle, run, "failed", (fault.reason, fault.detail))
        except Exception as e:  # noqa: BLE001 - an agent driver's bug fails the run, never hangs it
            detail = f"the {label} run broke ({type(e).__name__}: {e})"
            self._end(handle, run, "failed", ("host_error", detail))
        finally:
            with self._lock:
                if self._run is run:
                    if run["status"] == "running":
                        self._flush_deltas_locked(run)
                    else:
                        self._cancel_delta_timer_locked()
                        self._pending_delta = None
        try:
            code = handle.wait()
            if handle.alive():
                handle.stop()
            tail = handle.stderr_tail(_STDERR_TAIL).strip()
            with self._lock:
                if self._run is run and run["status"] == "running":
                    detail = f"{label} exited with code {code}" + (f": {tail}" if tail else "")
                    self._settle_locked(
                        run,
                        "failed",
                        error=("host_exit", detail),
                        host_outcome={
                            "status": "missing_terminal",
                            "reason": "host_exit",
                            "detail": detail,
                            "exit_code": code,
                        },
                    )
        finally:
            timer.cancel()
            with self._lock:
                self._outcome_trackers.pop(id(run), None)
                if self._handle is handle:
                    self._handle = None
            with contextlib.suppress(OSError):
                outcome_file.unlink(missing_ok=True)
            if isinstance(provider_id := run.get("selection", {}).get("provider"), str):
                provider_usage.invalidate(provider_id)
            self._advance()  # a broken tail never stalls the queue

    def stop(self, expected: tuple[int, str] | None = None) -> dict | None:
        """Stop the matching run, or the current run during shutdown."""
        with self._lock:
            run, handle = self._run, self._handle
            if expected is not None and (run is None or (run["id"], run["started_at"]) != expected):
                return None
            live = self._live_locked()
        if run is not None and handle is not None and live:
            self._end(handle, run, "stopped")
        with self._lock:  # this run, not the next one the queue may have started meanwhile
            return None if run is None else _copy(run)

    def _live_locked(self) -> bool:
        """A run is working or its handle has not yet exited."""
        run, handle = self._run, self._handle
        return (
            run is not None
            and handle is not None
            and (run["status"] == "running" or handle.alive())
        )

    def shutdown(self) -> None:
        """The page process is exiting: drop the queue, then stop any live handle."""
        with self._lock:
            self._closed = True
            self._queue.clear()
        self.stop()
        with self._lock:
            if self._subscribers:
                self._publish_locked("", None)
                self._subscribers.clear()
