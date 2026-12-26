"""What `traces.db` says about agent calls and about where a call's or a job's time went, on rows
written with the exporter's schema."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest
from groundly_telemetry import TraceReader, TracesUnreadable
from groundly_telemetry.sqlite import _ensure_schema

BASE_NS = 1_700_000_000_000_000_000


def span(
    name,
    start,
    end,
    *,
    id,
    parent=None,
    trace="t",
    service="groundly-server",
    kind="INTERNAL",
    status="UNSET",
    **attributes,
):
    """A row of the table. `start` and `end` are milliseconds, and an attribute without a dot in
    its name is Groundly's own."""
    named = {k if "." in k else f"groundly.{k}": v for k, v in attributes.items()}
    return (
        trace,
        id,
        parent,
        name,
        service,
        kind,
        BASE_NS + start * 1_000_000,
        BASE_NS + end * 1_000_000,
        status,
        json.dumps(named),
        "[]",
    )


def write(db, *rows) -> TraceReader:
    with closing(sqlite3.connect(db)) as conn, conn:
        _ensure_schema(conn)
        conn.executemany("insert into spans values (?,?,?,?,?,?,?,?,?,?,?)", rows)
    return TraceReader(db)


def shape(step) -> tuple:
    return step.name, step.count, [shape(s) for s in step.steps]


def test_the_newest_fifty_calls_and_every_agent(tmp_path):
    older = span("tool outline", 0, 1, id="b", client="b")
    calls = [span("tool search", n, n + 1, id=f"a{n}", client="a") for n in range(1, 61)]
    found = write(tmp_path / "traces.db", older, *calls).activity()

    assert [c.id for c in found.calls] == [f"a{n}" for n in range(60, 10, -1)]
    assert [a.name for a in found.agents] == ["a", "b"]
    newest = found.calls[0]
    assert newest.model_dump() == {
        "id": "a60",
        "started_at": datetime.fromtimestamp((BASE_NS + 60_000_000) / 1e9, UTC).isoformat(),
        "ms": 1.0,
        "agent": "a",
        "tool": "search",
        "subject": None,
        "count": None,
        "rejected": None,
        "error": None,
    }
    assert found.agents[0].last_call == newest.started_at


def test_calls_stand_in_the_order_they_began(tmp_path):
    """A call that began first can end, and so be written, last."""
    rows = [span("tool search", 10, 11, id="quick"), span("tool search", 0, 20, id="slow")]
    found = write(tmp_path / "traces.db", *rows).activity()
    assert [c.id for c in found.calls] == ["quick", "slow"]


def test_at_most_twenty_agents(tmp_path):
    calls = [span("tool search", n, n + 1, id=f"c{n}", client=f"agent {n}") for n in range(25)]
    found = write(tmp_path / "traces.db", *calls).activity()
    assert [a.name for a in found.agents] == [f"agent {n}" for n in range(24, 4, -1)]


def test_calls_without_a_name_are_one_agent_and_an_unknown_tool_has_none(tmp_path):
    rows = [
        span("tool unknown", 0, 1, id="x", outcome="NotFoundError", status="ERROR: ToolError"),
        span("tool search", 2, 3, id="y", subject="os", count=8, rejected=1),
    ]
    found = write(tmp_path / "traces.db", *rows).activity()

    assert [a.name for a in found.agents] == [None]
    searched, failed = found.calls
    assert (searched.subject, searched.count, searched.rejected) == ("os", 8, 1)
    assert (failed.tool, failed.error) == (None, "NotFoundError")


def test_what_is_no_call_is_left_out(tmp_path):
    rows = [
        span("tool search", 0, 1, id="s", client="run", **{"groundly.kind": "run"}),
        span("tool unmatched", 0, 1, id="h", client="http", kind="SERVER"),
        span("job", 0, 1, id="j", client="job", job_id=1),
    ]
    reader = write(tmp_path / "traces.db", *rows)

    found = reader.activity()
    assert (found.calls, found.agents) == ([], [])
    for id in ("s", "h", "j"):
        assert reader.call_times(id) is None


def test_equal_steps_are_one_row(tmp_path):
    rows = [span("job", 0, 100, id="j", job_id=1)]
    for n in range(3):
        rows.append(span("file", 10 * n, 10 * n + 9, id=f"f{n}", parent="j"))
        rows.append(span("extract", 10 * n, 10 * n + 2, id=f"x{n}", parent=f"f{n}"))
        rows.append(span("embed", 10 * n + 3, 10 * n + 5, id=f"e{n}", parent=f"f{n}"))
    tree = write(tmp_path / "traces.db", *rows).job_times(1)

    assert shape(tree) == ("job", 1, [("file", 3, [("extract", 3, []), ("embed", 3, [])])])
    (file,) = tree.steps
    assert (file.ms, file.service, file.failed) == (27, "groundly-server", 0)
    assert [(s.name, s.ms) for s in file.steps] == [("extract", 6), ("embed", 6)]


@pytest.mark.parametrize(
    ("first", "second", "ms"), [((0, 10), (5, 15), 15), ((0, 5), (10, 15), 10)]
)
def test_overlapping_steps_count_once(tmp_path, first, second, ms):
    rows = [
        span("job", 0, 100, id="j", job_id=1),
        span("file", *first, id="a", parent="j"),
        span("file", *second, id="b", parent="j"),
    ]
    tree = write(tmp_path / "traces.db", *rows).job_times(1)
    assert tree.steps[0].ms == ms


@pytest.mark.parametrize(("start", "end", "ms"), [(5, 90, 15), (30, 40, 0)])
def test_no_step_is_longer_than_the_whole(tmp_path, start, end, ms):
    rows = [
        span("tool search", 0, 20, id="c"),
        span("Search", start, end, id="s", parent="c"),
    ]
    tree = write(tmp_path / "traces.db", *rows).call_times("c")
    assert (tree.ms, tree.steps[0].ms) == (20, ms)


@pytest.mark.parametrize(
    ("status", "attributes", "failed"),
    [
        ("ERROR", {}, 1),
        ("ERROR: ToolError", {}, 1),
        ("UNSET", {"outcome": "failed"}, 1),
        ("UNSET", {"http.response.status_code": 404}, 1),
        ("ERROR: CancelledError", {}, 0),
        ("ERROR: Cancelled", {}, 0),
        ("UNSET", {"outcome": "cancelled"}, 0),
        ("UNSET", {"outcome": "stopped"}, 0),
        ("UNSET", {"outcome": "interrupted"}, 0),
        ("UNSET", {"http.response.status_code": 200}, 0),
    ],
)
def test_what_counts_as_failed(tmp_path, status, attributes, failed):
    rows = [
        span("job", 0, 10, id="j", job_id=1),
        span("step", 0, 1, id="s", parent="j", status=status, **attributes),
    ]
    tree = write(tmp_path / "traces.db", *rows).job_times(1)
    assert (tree.failed, tree.steps[0].failed) == (0, failed)


def test_a_step_without_its_parent_stands_under_the_job(tmp_path):
    rows = [
        span("job", 0, 10, id="j", job_id=1),
        span("file", 1, 2, id="f", parent="never written"),
        span("tool search", 3, 9, id="c", parent="never written either"),
        span("Search", 4, 5, id="s", parent="c"),
    ]
    reader = write(tmp_path / "traces.db", *rows)
    assert [s.name for s in reader.job_times(1).steps] == ["file", "tool search"]
    assert shape(reader.call_times("c")) == ("tool search", 1, [("Search", 1, [])])


def test_the_newest_job_of_that_number_is_the_one(tmp_path):
    rows = [
        span("job", 0, 1, id="old", trace="a", job_id=1),
        span("job", 2, 4, id="new", trace="b", job_id=1),
        span("job", 5, 9, id="other", trace="c", job_id=2),
    ]
    reader = write(tmp_path / "traces.db", *rows)
    assert reader.job_times(1).ms == 2
    assert reader.job_times(3) is None


def test_two_calls_of_one_trace_have_two_trees(tmp_path):
    rows = [
        span("POST /mcp", 0, 10, id="p1", kind="SERVER"),
        span("tool search", 1, 9, id="c1", parent="p1"),
        span("Search", 2, 3, id="s1", parent="c1"),
        span("POST /mcp", 0, 10, id="p2", kind="SERVER"),
        span("tool outline", 1, 9, id="c2", parent="p2"),
        span("Outline", 2, 3, id="s2", parent="c2"),
    ]
    reader = write(tmp_path / "traces.db", *rows)
    assert shape(reader.call_times("c1")) == ("tool search", 1, [("Search", 1, [])])
    assert shape(reader.call_times("c2")) == ("tool outline", 1, [("Outline", 1, [])])


def test_the_same_name_in_two_services_is_two_rows(tmp_path):
    rows = [
        span("job", 0, 10, id="j", job_id=1),
        span("POST /index", 1, 2, id="a", parent="j", service="groundly-server"),
        span("POST /index", 3, 4, id="b", parent="j", service="groundly-rag"),
    ]
    tree = write(tmp_path / "traces.db", *rows).job_times(1)
    assert [(s.service, s.count) for s in tree.steps] == [
        ("groundly-server", 1),
        ("groundly-rag", 1),
    ]


def test_rows_stand_in_the_order_they_began(tmp_path):
    rows = [
        span("embed", 8, 9, id="e", parent="j"),  # written first, began last
        span("extract", 1, 2, id="x", parent="j"),
        span("store", 4, 5, id="s", parent="j"),
        span("job", 0, 10, id="j", job_id=1),
    ]
    tree = write(tmp_path / "traces.db", *rows).job_times(1)
    assert [s.name for s in tree.steps] == ["extract", "store", "embed"]


def _nothing(reader: TraceReader) -> None:
    found = reader.activity()
    assert (found.calls, found.agents) == ([], [])
    assert reader.call_times("c") is None and reader.job_times(1) is None


def test_no_file_and_no_table_are_empty(tmp_path):
    db = tmp_path / "traces.db"
    _nothing(TraceReader(db))
    assert not db.exists()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("create table other(x)")
    _nothing(TraceReader(db))


def test_a_path_with_url_characters_is_read(tmp_path):
    home = tmp_path / "a ?# home"
    home.mkdir()
    reader = write(home / "traces.db", span("tool search", 0, 1, id="c"))
    assert [c.id for c in reader.activity().calls] == ["c"]


def _garbage(db) -> None:
    db.write_bytes(b"this is no database " * 500)


def _cut_in_half(db) -> None:
    write(db, *(span("tool search", n, n + 1, id=f"c{n}", trace=f"t{n}") for n in range(500)))
    data = db.read_bytes()
    db.write_bytes(data[: len(data) // 2])


def _broken(db, id: str) -> None:
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("update spans set attributes = '{\"groundly.' where span_id = ?", (id,))


def _named(read, tmp_path) -> None:
    with pytest.raises(TracesUnreadable) as raised:
        read()
    assert str(raised.value) == "traces.db is damaged or in use and can't be read"
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert str(tmp_path) not in str(raised.value)


@pytest.mark.parametrize("damage", [_garbage, _cut_in_half])
def test_a_damaged_file_is_named(tmp_path, damage):
    db = tmp_path / "traces.db"
    damage(db)
    reader = TraceReader(db)
    for read in (reader.activity, lambda: reader.call_times("c1"), lambda: reader.job_times(1)):
        _named(read, tmp_path)


def test_broken_json_is_named(tmp_path):
    db = tmp_path / "traces.db"
    reader = write(
        db,
        span("tool search", 0, 9, id="c", trace="call"),
        span("Search", 1, 2, id="s", parent="c", trace="call"),
        span("job", 0, 9, id="j", trace="job", job_id=1),
        span("file", 1, 2, id="f", parent="j", trace="job"),
    )
    _broken(db, "s")
    _broken(db, "f")
    assert [c.id for c in reader.activity().calls] == ["c"]
    _named(lambda: reader.call_times("c"), tmp_path)
    _named(lambda: reader.job_times(1), tmp_path)
    _broken(db, "c")
    _named(reader.activity, tmp_path)
