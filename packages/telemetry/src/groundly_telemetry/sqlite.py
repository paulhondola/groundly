"""A span exporter that writes finished spans to the local traces.db (SQLite)."""

import json
import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

ATTRIBUTES: frozenset[str] = frozenset(
    {
        "http.request.method",
        "http.response.status_code",
        *(
            f"groundly.{name}"
            for name in (
                "job_id",
                "retry_of",
                "subject",
                "file",
                "pages",
                "chunks",
                "count",
                "bytes",
                "outcome",
                "engine",
                "model",
                "cache_hit",
                "kind",
                "flow",
                "agent",
                "isolation",
                "maps",
                "questions",
                "rejected",
                "reviews",
                "run_id",
                "sandbox_id",
                "exit_code",
                "client",
            )
        ),
    }
)

_SCHEMA = """create table if not exists spans(
    trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT,
    start_ns INTEGER, end_ns INTEGER, status TEXT, attributes TEXT, links TEXT)"""


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)
    cols = {row[1] for row in conn.execute("pragma table_info(spans)")}
    if "links" not in cols:
        conn.execute("alter table spans add column links text")
    conn.execute("create index if not exists idx_spans_start_ns on spans(start_ns)")


def _status(span: ReadableSpan) -> str:
    """The status code, plus its description only when that is a bare name (an exception type):
    a library's description may carry a message, an argument or a query."""
    code, text = span.status.status_code.name, span.status.description
    return f"{code}: {text}" if text and text.isidentifier() else code


class SQLiteSpanExporter(SpanExporter):
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = []
        for s in spans:
            ctx = s.get_span_context()
            if ctx is None:
                continue
            attrs = {k: v for k, v in (s.attributes or {}).items() if k in ATTRIBUTES}
            links = [
                f"{link.context.trace_id:032x}:{link.context.span_id:016x}" for link in s.links
            ]
            rows.append(
                (
                    f"{ctx.trace_id:032x}",
                    f"{ctx.span_id:016x}",
                    f"{s.parent.span_id:016x}" if s.parent else None,
                    s.name,
                    s.resource.attributes.get("service.name"),
                    s.kind.name,
                    s.start_time,
                    s.end_time,
                    _status(s),
                    json.dumps(attrs, sort_keys=True),
                    json.dumps(links),
                )
            )
        if not rows:
            return SpanExportResult.SUCCESS
        conn: sqlite3.Connection | None = None
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            _ensure_schema(conn)
            with conn:
                conn.executemany(
                    "insert into spans (trace_id, span_id, parent_id, name, service, kind, "
                    "start_ns, end_ns, status, attributes, links) "
                    "values (?,?,?,?,?,?,?,?,?,?,?)",
                    rows,
                )
        except (OSError, sqlite3.Error):
            return SpanExportResult.FAILURE
        finally:
            if conn is not None:
                conn.close()
        return SpanExportResult.SUCCESS


def prune_spans(db_path: Path, days: int = 7) -> int:
    """Delete spans older than `days` days from `db_path` and return the deleted count."""
    if not db_path.exists():
        return 0
    cutoff_ns = time.time_ns() - days * 86_400 * 1_000_000_000
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        has_table = conn.execute(
            "select 1 from sqlite_master where type='table' and name='spans'"
        ).fetchone()
        if not has_table:
            return 0
        with conn:
            cur = conn.execute("delete from spans where start_ns < ?", (cutoff_ns,))
            return cur.rowcount
    finally:
        conn.close()
