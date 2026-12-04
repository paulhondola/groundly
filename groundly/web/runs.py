"""A page button starts the student's own Claude Code headless on one flow's packaged skill.

Groundly holds no key and builds no client: the run is the student's `claude` on the student's
login. What the run may touch is fixed here, never by the student's settings: only Groundly's
MCP server, no built-in tools, a per-flow tool allowlist and that flow's skill. The prompt
carries only the flow, the subject name and a topic id; titles, summaries and other layer-3
text reach the run through tools, as data. The page learns what the run did from tool names
and counts, never from model text, except the final summary, which it shows as text.
"""

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from groundly.agents.quiz import MASTERY_WINDOW
from groundly.core.paths import groundly_home
from groundly.web import codex_run
from groundly.web.codex_app import APP_SERVER_ARGS
from groundly.web.codex_run import RunFault
from groundly.web.run_flows import (  # noqa: F401  (re-exported: runs.<name> stays valid)
    _SKILLS,
    _TOOLS,
    GRADE_TOOLS,
    MAP_TOOLS,
    WRITE_TOOLS,
    _skill_path,
    mcp_config,
)
from groundly.web.run_providers import AGENTS, ResolvedProvider, RunError, resolve_provider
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
_DEFAULT_SELECTION = RunSelection(provider="claude")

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


def build_argv(
    claude: str,
    kind: str,
    prompt: str,
    mcp_url: str | None,
    selection: RunSelection | None = None,
    *,
    map_subject: str | None = None,
) -> list[str]:
    """The isolated run: none of the student's settings, no built-in tools, this flow's tools."""
    argv = [
        claude,
        "-p",
        prompt,
        "--strict-mcp-config",
        "--mcp-config",
        json.dumps(mcp_config(mcp_url, map_subject=map_subject)),
        "--setting-sources",
        "",
        "--tools",
        "",
        "--allowedTools",
        ",".join(_TOOLS[kind]),
        "--permission-mode",
        "dontAsk",
        "--append-system-prompt-file",
        _skill_path(kind),
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--no-session-persistence",
    ]
    if selection is not None:
        if selection.model is not None:
            argv.extend(["--model", selection.model])
        if selection.effort is not None:
            argv.extend(["--effort", selection.effort])
    return argv


def check_init(event: dict, *, allowed: tuple[str, ...] | None = None) -> tuple[str, str] | None:
    """None when the run holds only Groundly's tools and a connected Groundly server; else the
    failure reason and what appeared. Checked rather than assumed: another `claude` build may
    honour the isolation flags differently, or report them in another shape."""
    tools, servers = event.get("tools"), event.get("mcp_servers")
    if not (
        isinstance(tools, list)
        and isinstance(servers, list)
        and all(isinstance(s, dict) for s in servers)
    ):
        return "isolation_failed", "the run's init event did not list its tools and MCP servers"
    extra = [
        str(t)
        for t in tools
        if not str(t).startswith("mcp__groundly__") or (allowed is not None and t not in allowed)
    ]
    if extra:
        return "isolation_failed", "the run had tools other than Groundly's: " + ", ".join(extra)
    others = [s.get("name") for s in servers if s.get("name") != "groundly"]
    if others:
        return "isolation_failed", "the run had MCP servers other than Groundly: " + ", ".join(
            map(str, others)
        )
    status = next((s.get("status") for s in servers if s.get("name") == "groundly"), "missing")
    if status != "connected":
        return "groundly_not_connected", f"Groundly's MCP server did not connect (status: {status})"
    return None


def _payload(content) -> dict | None:
    """A tool result's JSON object: a string or text blocks, possibly wrapped as {"result": …}."""
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    return data if isinstance(data, dict) else None


def _count(value) -> int:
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
    """Turns stream-json events into plain-word steps from tool names and counts only."""

    def __init__(self) -> None:
        self._names: dict[str, str] = {}
        self._last: str | None = None
        self.map_written = False
        self.map_conflict = False

    def _emit(self, step: str | None, out: list[tuple[str, bool]], refresh: bool) -> None:
        if step and (refresh or step != self._last):
            out.append((step, refresh))
            self._last = step

    def _use(self, block: dict) -> str | None:
        name = str(block.get("name", "")).removeprefix("mcp__groundly__")
        self._names[str(block.get("id"))] = name
        tool_input = block.get("input") or {}
        if name == "submit_questions":
            return f"Submitting {_count(tool_input.get('questions'))} questions"
        if name == "review_answers":
            reviews = tool_input.get("reviews")
            if reviews:
                return f"Recording {_count(reviews)} verdicts"
            return "Reading answers awaiting review"
        return _USE_WORDS.get(name)

    def _result(self, block: dict) -> tuple[str | None, bool]:
        if block.get("is_error"):
            return "A tool call failed", False
        name = self._names.get(str(block.get("tool_use_id")))
        data = _payload(block.get("content"))
        if data is None:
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

    def feed_items(self, event: dict) -> list[tuple[str, bool]]:
        """Consume one stream-json event and return ``(step_text, refresh)`` pairs."""
        out: list[tuple[str, bool]] = []
        if event.get("type") not in ("assistant", "user"):
            return out
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                self._emit(self._use(block), out, False)
            elif block.get("type") == "tool_result":
                step, block_refresh = self._result(block)
                self._emit(step, out, block_refresh)
        return out

    def feed(self, event: dict) -> tuple[list[str], bool]:
        items = self.feed_items(event)
        return [step for step, _ in items], any(refresh for _, refresh in items)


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
        self._saw_stream_for_turn = False

    def on_init(self) -> PhaseEvent:
        """Transition from starting to initial thinking after system/init passes."""
        self.phase = "thinking"
        self.active_tool = None
        return PhaseEvent(self.phase, self.active_tool)

    def reset_settled(self) -> None:
        """Clear live streaming state once the run reaches any terminal status."""
        self.phase = None
        self.active_tool = None
        self.thought = ""
        self.thought_channel = None
        self._saw_stream_for_turn = False

    def _append_thought(self, channel: str, text: str) -> DeltaEvent | None:
        if not text:
            return None
        self.thought = (self.thought + text)[-MAX_STREAM_CHARS:]
        self.thought_channel = channel
        return DeltaEvent(channel, text)

    def _feed_stream(self, event: dict) -> list[PhaseEvent | DeltaEvent]:
        inner = event.get("event") or {}
        if not isinstance(inner, dict):
            return []
        etype = inner.get("type")
        if etype == "content_block_start":
            block = inner.get("content_block") or {}
            if not isinstance(block, dict):
                return []
            btype = block.get("type")
            if btype in ("thinking", "text"):
                self._saw_stream_for_turn = True
                self.phase = "thinking"
                self.active_tool = None
                self.thought = ""
                self.thought_channel = btype
                return [PhaseEvent("thinking", None), DeltaEvent(btype, "", reset=True)]
            if btype == "tool_use":
                self._saw_stream_for_turn = True
                name = str(block.get("name", "")).removeprefix("mcp__groundly__")
                self.phase, self.active_tool = _tool_phase(name)
                return [PhaseEvent(self.phase, self.active_tool)]
            return []
        if etype == "content_block_delta":
            delta = inner.get("delta") or {}
            if not isinstance(delta, dict):
                return []
            dtype = delta.get("type")
            if dtype == "thinking_delta":
                self._saw_stream_for_turn = True
                ev = self._append_thought("thinking", str(delta.get("thinking") or ""))
                return [ev] if ev is not None else []
            if dtype == "text_delta":
                self._saw_stream_for_turn = True
                ev = self._append_thought("text", str(delta.get("text") or ""))
                return [ev] if ev is not None else []
            if dtype == "input_json_delta":
                self._saw_stream_for_turn = True
                return []
        return []

    def _feed_assistant(self, event: dict) -> list[PhaseEvent | DeltaEvent]:
        out: list[PhaseEvent | DeltaEvent] = []
        content = (event.get("message") or {}).get("content")
        saw_stream = self._saw_stream_for_turn
        self._saw_stream_for_turn = False
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if not saw_stream and btype in ("thinking", "text"):
                text = block.get(btype)
                if isinstance(text, str) and text:
                    self.phase = "thinking"
                    self.active_tool = None
                    self.thought = text[-MAX_STREAM_CHARS:]
                    self.thought_channel = btype
                    out.append(PhaseEvent("thinking", None))
                    out.append(DeltaEvent(btype, self.thought, reset=True))
            elif btype == "tool_use":
                name = str(block.get("name", "")).removeprefix("mcp__groundly__")
                if saw_stream and name != "review_answers":
                    continue
                tool_input = block.get("input")
                phase, active_tool = _tool_phase(
                    name, tool_input if isinstance(tool_input, dict) else None
                )
                if not saw_stream or (phase, active_tool) != (self.phase, self.active_tool):
                    self.phase, self.active_tool = phase, active_tool
                    out.append(PhaseEvent(phase, active_tool))
        return out

    def _feed_user(self, event: dict) -> list[PhaseEvent | DeltaEvent]:
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                self.phase = "thinking"
                self.active_tool = None
                return [PhaseEvent("thinking", None)]
        return []

    def feed(self, event: dict) -> list[PhaseEvent | DeltaEvent]:
        """Consume one stream-json event and return any PhaseEvent or DeltaEvent updates."""
        etype = event.get("type")
        if etype == "stream_event":
            return self._feed_stream(event)
        if etype == "assistant":
            return self._feed_assistant(event)
        if etype == "user":
            return self._feed_user(event)
        return []


def summary_of(event: dict) -> tuple[str | None, tuple[str, str] | None]:
    """The final `result` event: the summary shown to the student, or the host's error."""
    text = str(event.get("result") or "")[:MAX_SUMMARY_CHARS]
    if event.get("is_error") or event.get("subtype") != "success":
        return None, ("host_error", text or str(event.get("subtype") or "the run failed"))
    return text, None


_MAX_LINE_BYTES = 1_000_000  # a longer line is read in pieces, none of which parses
_STDERR_TAIL = 500


def _claude_events(proc: subprocess.Popen) -> Iterator[dict]:
    """Claude Code's stream-json: one event per stdout line; junk lines are skipped."""
    assert proc.stdout is not None  # opened with PIPE
    for raw in iter(lambda: proc.stdout.readline(_MAX_LINE_BYTES), b""):
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):  # junk, or nesting too deep to parse
            continue
        if isinstance(event, dict):
            yield event


def _limit_words(seconds: float) -> str:
    if seconds >= 60:
        return f"{seconds / 60:g} minute"
    return f"{seconds:g} second"


def _kill(proc: subprocess.Popen) -> None:
    """End the run's whole process group: `claude` and the stdio `groundly mcp` it started,
    which may outlive `claude` itself."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(5)
    except (ProcessLookupError, PermissionError):  # no group left; macOS: only zombies left
        return
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def _clear_live(run: dict) -> None:
    run["phase"] = None
    run["active_tool"] = None
    run["thought"] = ""
    run["thought_channel"] = None


_Subscriber = tuple[
    asyncio.AbstractEventLoop,
    asyncio.Queue[tuple[str, dict | None] | None],
]


def _copy(run: dict) -> dict:
    error = run["error"]
    return {
        **run,
        "selection": dict(run["selection"]),
        "steps": list(run["steps"]),
        "error": error and dict(error),
    }


def _new_run(run_id: int, kind: str, subject: str, topic_id: int | None, selection: dict) -> dict:
    return {
        "id": run_id,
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
        "started_at": datetime.now(UTC).isoformat(timespec="microseconds"),
    }


class Runner:
    """One run working at a time across the page; up to QUEUE_MAX more wait in click order.
    State lives in memory only."""

    def __init__(self, mcp_url: str | None = None) -> None:
        self.mcp_url = mcp_url
        self._lock = threading.Lock()
        self._run: dict | None = None
        self._proc: subprocess.Popen | None = None
        self._next_id = 1
        # Waiting items: {"run": queued snapshot, "prepare": prompt builder, "selection": …}.
        self._queue: deque[dict] = deque()
        # The item taken off the front whose re-check runs outside the lock; it holds the line.
        self._starting: dict | None = None
        self._recent: deque[dict] = deque(maxlen=RECENT_MAX)  # settled snapshots, newest first
        self._closed = False
        self._subscribers: set[_Subscriber] = set()
        self._pending_delta: tuple[str, str, bool] | None = None
        self._delta_timer: threading.Timer | None = None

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

    def _settle_locked(
        self,
        run: dict,
        status: str,
        *,
        error: tuple[str, str] | None = None,
        summary: str | None = None,
    ) -> bool:
        """Atomically settle ``run`` once, flush buffered deltas, record it in recent and emit
        done; the stream ends only if nothing waits."""
        if self._run is not run or run["status"] != "running":
            return False
        self._flush_deltas_locked(run)
        if summary is not None:
            run["summary"] = summary
        run["status"] = status
        run["error"] = error and {"reason": error[0], "detail": error[1]}
        _clear_live(run)
        snapshot = _copy(run)
        # Recorded first, so an overflow resync sent with `done` already lists this run.
        self._recent.appendleft({**snapshot, "steps": []})
        self._publish_locked("done", snapshot, snapshot_fallback=snapshot)
        self._close_stream_if_idle_locked()
        return True

    def submit(
        self,
        kind: str,
        subject: str,
        topic_id: int | None,
        prepare: Callable[[], str],
        *,
        selection: RunSelection = _DEFAULT_SELECTION,
    ) -> dict:
        """Start the run now if nothing works or waits, else queue it. `prepare` runs the
        route's checks and builds the prompt; it runs at click and again when a queued item
        reaches the front, so a doomed click is refused straight away."""
        # Outside the lock: resolving the provider can start a login shell.
        provider = resolve_provider(selection)
        prompt = prepare()
        with self._lock:
            # A click that was still checking when the page shut down must leave no process behind.
            if self._closed:
                raise RunError("page_closing", "the page is shutting down", 503)
            # The process, not the status: after its result event claude may still be exiting.
            if not self._live_locked() and self._starting is None and not self._queue:
                snapshot = self._spawn_locked(
                    self._next_id, kind, subject, topic_id, prompt, provider
                )
                self._next_id += 1
                return snapshot
            key = (kind, subject, topic_id)
            waiting = self._waiting_locked()
            claimed = [item["run"] for item in waiting]
            if self._run is not None and self._run["status"] == "running":
                claimed.append(self._run)
            if any((r["kind"], r["subject"], r["topic_id"]) == key for r in claimed):
                raise RunError("already_queued", "this chore is already working or waiting", 409)
            if len(waiting) >= QUEUE_MAX:
                raise RunError("queue_full", f"{QUEUE_MAX} runs are already waiting", 409)
            run = _new_run(self._next_id, kind, subject, topic_id, provider.selection.model_dump())
            self._next_id += 1
            self._queue.append({"run": run, "prepare": prepare, "selection": provider.selection})
            self._publish_queue_locked()
            return _copy(run)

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
        """Start waiting items in click order once the last process has exited. An item that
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
            prepared: tuple[ResolvedProvider, str] | Exception
            try:
                prepared = resolve_provider(item["selection"]), item["prepare"]()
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
                    provider, prompt = prepared
                    snapshot = self._spawn_locked(
                        run["id"], run["kind"], run["subject"], run["topic_id"], prompt, provider
                    )
                except Exception as exc:  # noqa: BLE001 - a broken item must not stall the queue
                    # Restrict unhandled errors to a fixed detail on paired devices.
                    fault = (
                        exc
                        if isinstance(exc, RunError)
                        else RunError("start_failed", "the run could not start", 500)
                    )
                    error = {"reason": fault.reason, "detail": fault.detail}
                    self._recent.appendleft({**run, "status": "failed", "error": error})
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
        kind: str,
        subject: str,
        topic_id: int | None,
        prompt: str,
        provider: ResolvedProvider,
    ) -> dict:
        """Start the agent process and its reader; the caller holds the lock and has checked
        that nothing is live. A start that fails raises RunError and records nothing."""
        # One fixed cwd: Claude Code makes a folder per working directory under
        # ~/.claude/projects, so a fresh tempdir per run would leave one per click.
        run_dir = groundly_home() / ".host-run"
        run_dir.mkdir(parents=True, exist_ok=True)
        # Anonymous, so claude's stderr is never a file left behind; the reader thread reads
        # back its tail and closes it.
        stderr = tempfile.TemporaryFile()  # noqa: SIM115 - outlives this block
        agent = next(a for a in AGENTS if a.id == provider.id)
        map_subject = subject if kind == "map" else None
        codex = provider.id == "codex"
        if codex:
            argv = [provider.executable, *APP_SERVER_ARGS]
        else:
            argv = build_argv(
                provider.executable,
                kind,
                prompt,
                self.mcp_url,
                provider.selection,
                map_subject=map_subject,
            )
        try:
            proc = subprocess.Popen(
                argv,
                cwd=run_dir,
                env={**os.environ, "PATH": provider.path_env},
                # Codex is driven over stdin; Claude Code reads nothing from it.
                stdin=subprocess.PIPE if codex else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr,
                start_new_session=True,  # its own process group, so Stop reaches children
            )
        except OSError as exc:
            stderr.close()
            raise RunError(
                "host_start_failed", f"Could not start {agent.label}: {exc.strerror}", 503
            ) from exc
        except BaseException:
            stderr.close()
            raise
        run = {
            **_new_run(run_id, kind, subject, topic_id, provider.selection.model_dump()),
            "status": "running",
            "phase": "starting",
        }
        self._cancel_delta_timer_locked()
        self._pending_delta = None
        self._run, self._proc = run, proc
        timer = threading.Timer(
            RUN_TIMEOUT_S,
            self._end,
            (
                proc,
                run,
                "failed",
                ("timeout", f"the run passed the {_limit_words(RUN_TIMEOUT_S)} limit"),
            ),
        )
        timer.daemon = True
        timer.start()
        events = (
            codex_run.events(
                proc, kind, prompt, provider.selection, self.mcp_url, map_subject, str(run_dir)
            )
            if codex
            else _claude_events(proc)
        )
        threading.Thread(
            target=self._read,
            args=(proc, run, stderr, timer, events, agent.executable),
            daemon=True,
        ).start()
        return _copy(run)

    def _end(self, proc, run, status, error=None) -> None:
        """Settle a running run (first settlement wins), then end its process."""
        with self._lock:
            self._settle_locked(run, status, error=error)
        _kill(proc)

    def _read(self, proc, run, stderr, timer, events: Iterator[dict], label: str) -> None:
        steps = Steps()
        tracker = StreamTracker()
        checked = False
        try:
            for event in events:
                with self._lock:
                    if self._run is not run or run["status"] != "running":
                        continue
                try:
                    if not checked:
                        # The init event must come first and list the run's tools; anything else
                        # before it is a run whose isolation cannot be shown.
                        is_init = event.get("type") == "system" and event.get("subtype") == "init"
                        allowed = MAP_TOOLS if run["kind"] == "map" else None
                        fault = check_init(event, allowed=allowed) if is_init else None
                        if is_init and fault is None:
                            checked = True
                            phase_ev = tracker.on_init()
                            with self._lock:
                                if self._run is run and run["status"] == "running":
                                    self._apply_tracker_events_locked(run, [phase_ev])
                            continue
                        if not is_init and event.get("type") not in (
                            "stream_event",
                            "assistant",
                            "user",
                            "result",
                        ):
                            continue  # other system events (e.g. hooks) carry no tool use
                        self._end(
                            proc,
                            run,
                            "failed",
                            fault or ("isolation_failed", "the run did not report its tools first"),
                        )
                        break
                    step_items = steps.feed_items(event)
                    tracker_events = tracker.feed(event)
                    with self._lock:
                        if self._run is run and run["status"] == "running":
                            if event.get("type") == "user":
                                run["map_written"] = steps.map_written
                                self._apply_steps_locked(run, step_items)
                                self._apply_tracker_events_locked(run, tracker_events)
                            else:
                                self._apply_tracker_events_locked(run, tracker_events)
                                self._apply_steps_locked(run, step_items)
                            if event.get("type") == "result":
                                summary, error = summary_of(event)
                                if run["kind"] == "map" and not error and not steps.map_written:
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
                except Exception as e:  # noqa: BLE001 - an event shape it cannot read fails the run, never hangs it
                    reason = "host_error" if checked else "isolation_failed"
                    detail = f"unreadable output from {label} ({type(e).__name__}: {e})"
                    self._end(proc, run, "failed", (reason, detail))
                    break
        except RunFault as fault:
            self._end(proc, run, "failed", (fault.reason, fault.detail))
        except Exception as e:  # noqa: BLE001 - an agent driver's bug fails the run, never hangs it
            detail = f"the {label} run broke ({type(e).__name__}: {e})"
            self._end(proc, run, "failed", ("host_error", detail))
        finally:
            with self._lock:
                if self._run is run:
                    if run["status"] == "running":
                        self._flush_deltas_locked(run)
                    else:
                        self._cancel_delta_timer_locked()
                        self._pending_delta = None
        try:
            proc.stdout.close()
            code = proc.wait()
            if proc.stdin is not None:
                with contextlib.suppress(OSError):
                    proc.stdin.close()
            timer.cancel()
            _kill(proc)  # children claude left behind
            stderr.seek(max(0, stderr.seek(0, os.SEEK_END) - _STDERR_TAIL))
            tail = stderr.read().decode("utf-8", "replace").strip()
            stderr.close()
            with self._lock:
                if self._run is run and run["status"] == "running":
                    detail = f"{label} exited with code {code}" + (f": {tail}" if tail else "")
                    self._settle_locked(run, "failed", error=("host_exit", detail))
        finally:
            self._advance()  # a broken tail never stalls the queue

    def stop(self, expected: tuple[int, str] | None = None) -> dict | None:
        """Stop the matching run, or the current run during shutdown."""
        with self._lock:
            run, proc = self._run, self._proc
            if expected is not None and (run is None or (run["id"], run["started_at"]) != expected):
                return None
            live = self._live_locked()
        if run is not None and proc is not None and live:
            self._end(proc, run, "stopped")
        with self._lock:  # this run, not the next one the queue may have started meanwhile
            return None if run is None else _copy(run)

    def _live_locked(self) -> bool:
        """A run is working or its `claude` has not yet exited."""
        run, proc = self._run, self._proc
        return (
            run is not None
            and proc is not None
            and (run["status"] == "running" or proc.poll() is None)
        )

    def shutdown(self) -> None:
        """The page process is exiting: drop the queue, then leave no `claude` behind."""
        with self._lock:
            self._closed = True
            self._queue.clear()
        self.stop()
        with self._lock:
            if self._subscribers:
                self._publish_locked("", None)
                self._subscribers.clear()
