"""What traces.db says about agent calls and about where a call's or a job's time went.

A call is the span of one tool call. A tree joins the equal steps under one step into one row."""

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, TypeVar

from groundly_contracts.api import Activity, AgentCall, AgentSeen, TimeStep

import groundly_telemetry

_NEWEST = 50
_AGENTS = 20
# Ends of a step that was called off, which is not a failure of it.
_CALLED_OFF = ("ERROR: CancelledError", "ERROR: Cancelled")
# The kind keeps out an HTTP request whose method is `tool`, a SERVER span named `tool unmatched`.
_CALLS = "select * from spans where name like 'tool %' and kind = 'INTERNAL'"

T = TypeVar("T")


class TracesUnreadable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("traces.db is damaged or in use and can't be read")


class _Span(NamedTuple):
    trace: str
    id: str
    parent: str | None
    name: str
    service: str
    start: int
    end: int
    status: str
    attributes: dict[str, Any]


def _span(row: sqlite3.Row) -> _Span:
    return _Span(
        row["trace_id"],
        row["span_id"],
        row["parent_id"],
        row["name"],
        row["service"],
        row["start_ns"],
        row["end_ns"],
        row["status"],
        json.loads(row["attributes"]),
    )


def _of_an_agent(span: _Span) -> bool:
    """A run's calls are its job's, and are listed nowhere else."""
    return span.attributes.get("groundly.kind") != "run"


def _time(start_ns: int) -> str:
    return datetime.fromtimestamp(start_ns / 1e9, UTC).isoformat()


def _call(span: _Span) -> AgentCall:
    tool = span.name.removeprefix("tool ")
    return AgentCall(
        id=span.id,
        started_at=_time(span.start),
        ms=(span.end - span.start) / 1e6,
        agent=span.attributes.get("groundly.client"),
        tool=None if tool == "unknown" else tool,
        subject=span.attributes.get("groundly.subject"),
        count=span.attributes.get("groundly.count"),
        rejected=span.attributes.get("groundly.rejected"),
        error=span.attributes.get("groundly.outcome"),
    )


def _activity(conn: sqlite3.Connection) -> Activity:
    # Newest written first. Every kept call is read, because an agent's last one may be old.
    calls = [
        s for row in conn.execute(f"{_CALLS} order by rowid desc") if _of_an_agent(s := _span(row))
    ]
    seen: dict[str | None, int] = {}
    for span in calls:
        name = span.attributes.get("groundly.client")
        seen[name] = max(span.start, seen.get(name, span.start))
    latest = sorted(seen.items(), key=lambda agent: agent[1], reverse=True)[:_AGENTS]
    return Activity(
        agents=[AgentSeen(name=name, last_call=_time(start)) for name, start in latest],
        calls=[_call(s) for s in sorted(calls[:_NEWEST], key=lambda s: s.start, reverse=True)],
    )


def _failed(span: _Span) -> bool:
    errored = span.status.startswith("ERROR") and span.status not in _CALLED_OFF
    status = span.attributes.get("http.response.status_code", 0)
    return errored or span.attributes.get("groundly.outcome") == "failed" or status >= 400


def _covered(spans: list[_Span], start: int, end: int) -> int:
    """How long at least one of `spans`, in the order they began, was running in the interval."""
    total, reached = 0, start
    for span in spans:
        total += max(0, min(span.end, end) - max(span.start, reached))
        reached = max(reached, min(span.end, end))
    return total


def _step(equal: list[_Span], children: dict[str | None, list[_Span]], root: _Span) -> TimeStep:
    """One row for steps of one name and service, and under it the rows of all their children."""
    below: dict[tuple[str, str], list[_Span]] = {}
    # Popped, so that no step is read twice, whatever the parents in the file say.
    found = [child for span in equal for child in children.pop(span.id, [])]
    for child in sorted(found, key=lambda s: s.start):
        below.setdefault((child.name, child.service), []).append(child)
    return TimeStep(
        name=equal[0].name,
        service=equal[0].service,
        count=len(equal),
        failed=sum(map(_failed, equal)),
        ms=_covered(equal, root.start, root.end) / 1e6,
        steps=[_step(group, children, root) for group in below.values()],
    )


def _tree(conn: sqlite3.Connection, root: _Span, *, whole_trace: bool) -> TimeStep:
    """What is below `root`. With `whole_trace`, a step whose parent isn't there stands under it."""
    rows = conn.execute("select * from spans where trace_id = ?", (root.trace,))
    spans = [_span(row) for row in rows]
    ids = {span.id for span in spans}
    children: dict[str | None, list[_Span]] = {}
    for span in spans:
        if span.id == root.id:
            continue
        adopted = whole_trace and span.parent not in ids
        children.setdefault(root.id if adopted else span.parent, []).append(span)
    return _step([root], children, root)


class TraceReader:
    """Reads traces.db and never writes it. Every method blocks."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def _read(self, query: Callable[[sqlite3.Connection], T], empty: T) -> T:
        # What has just ended is still in memory, and is written first.
        groundly_telemetry.flush_tracing()
        try:
            if not self._db_path.exists():
                return empty
            uri = f"{self._db_path.absolute().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
                conn.row_factory = sqlite3.Row
                table = conn.execute("select 1 from sqlite_master where name = 'spans'")
                return query(conn) if table.fetchone() else empty
        # A TypeError is a column that holds no value of its type.
        except (OSError, sqlite3.Error, TypeError, ValueError):
            raise TracesUnreadable() from None

    def activity(self) -> Activity:
        return self._read(_activity, Activity(agents=[], calls=[]))

    def call_times(self, call: str) -> TimeStep | None:
        def query(conn: sqlite3.Connection) -> TimeStep | None:
            row = conn.execute(f"{_CALLS} and span_id = ?", (call,)).fetchone()
            if row is None or not _of_an_agent(root := _span(row)):
                return None
            return _tree(conn, root, whole_trace=False)

        return self._read(query, None)

    def job_times(self, job_id: int) -> TimeStep | None:
        def query(conn: sqlite3.Connection) -> TimeStep | None:
            jobs = conn.execute(
                "select * from spans where name = 'job' and kind = 'INTERNAL' order by rowid desc"
            )
            for row in jobs:
                if (root := _span(row)).attributes.get("groundly.job_id") == job_id:
                    return _tree(conn, root, whole_trace=True)
            return None

        return self._read(query, None)
