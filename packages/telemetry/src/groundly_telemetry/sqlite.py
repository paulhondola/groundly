"""A span exporter that writes finished spans to the local traces.db (SQLite)."""

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

_SCHEMA = """create table if not exists spans(
    trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT,
    start_ns INTEGER, end_ns INTEGER, status TEXT, attributes TEXT)"""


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
                    json.dumps(dict(s.attributes or {}), sort_keys=True),
                )
            )
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(_SCHEMA)
            with conn:
                conn.executemany("insert into spans values (?,?,?,?,?,?,?,?,?,?)", rows)
        except sqlite3.Error:
            return SpanExportResult.FAILURE
        finally:
            conn.close()
        return SpanExportResult.SUCCESS
