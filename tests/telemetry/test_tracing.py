import json
import logging
import sqlite3
import time

import httpx
import pytest
from fastapi import FastAPI
from groundly_telemetry import (
    ATTRIBUTES,
    FASTAPI_TELEMETRY_OFF,
    TracingMiddleware,
    inject_headers,
    prune_spans,
    setup_logging,
    setup_tracing,
    shutdown_tracing,
    traced,
)
from opentelemetry import trace


def _rows(db):
    with sqlite3.connect(db) as c:
        return c.execute(
            "select trace_id, parent_id, name, service, attributes from spans"
        ).fetchall()


async def test_spans_from_two_services_share_one_trace(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    inner = FastAPI(telemetry=FASTAPI_TELEMETRY_OFF)

    @inner.post("/search")
    async def search() -> dict:
        return {}

    inner.add_middleware(TracingMiddleware)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(inner), base_url="http://rag") as c:
        with trace.get_tracer("t").start_as_current_span("Search"):
            await c.post("/search", headers=inject_headers({}))
    shutdown_tracing()
    rows = _rows(db)
    assert {r[2] for r in rows} == {"Search", "POST /search"}
    assert len({r[0] for r in rows}) == 1


async def test_query_string_and_path_never_reach_a_span(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    app = FastAPI(telemetry=FASTAPI_TELEMETRY_OFF)

    @app.get("/api/subjects/{subject}/search")
    async def s(subject: str, q: str) -> dict:
        return {}

    app.add_middleware(TracingMiddleware)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x") as c:
        await c.get("/api/subjects/demo/search", params={"q": "circular wait secret"})
    shutdown_tracing()
    dump = repr(_rows(db))
    assert "GET /api/subjects/{subject}/search" in dump
    assert "circular wait" not in dump and "demo" not in dump


def test_links_are_stored(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    with traced("request") as req:
        req_ctx = req.get_span_context()
    with traced(
        "job",
        links=[req_ctx],
        root=True,
        job_id=7,
        retry_of=None,
        outcome="succeeded",
    ):
        pass
    with pytest.raises(ValueError), traced("boom"):
        raise ValueError("secret failure message")
    shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = {
            r[0]: r
            for r in c.execute(
                "select name, trace_id, parent_id, status, attributes, links from spans"
            ).fetchall()
        }

    req_name, req_trace, _, _, _, req_links = rows["request"]
    job_name, job_trace, job_parent, job_status, job_attrs, job_links = rows["job"]
    assert req_name == "request"
    assert job_name == "job"
    assert job_trace != req_trace
    assert job_parent is None
    assert job_status == "UNSET"
    assert json.loads(req_links) == []
    assert json.loads(job_links) == [f"{req_ctx.trace_id:032x}:{req_ctx.span_id:016x}"]
    assert json.loads(job_attrs) == {"groundly.job_id": 7, "groundly.outcome": "succeeded"}

    _, _, _, boom_status, _, _ = rows["boom"]
    assert boom_status == "ERROR: ValueError"
    assert "secret failure message" not in boom_status


def test_an_attribute_outside_the_list_is_dropped(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    with traced("x", query="SECRET", subject="demo", count=3) as span:
        span.set_attribute("secret.key", "SECRET2")
    shutdown_tracing()

    assert "groundly.subject" in ATTRIBUTES
    assert "groundly.query" not in ATTRIBUTES
    with sqlite3.connect(db) as c:
        rows = c.execute("select attributes from spans").fetchall()
    dump = repr(rows)
    assert "SECRET" not in dump
    assert "groundly.query" not in dump
    assert "secret.key" not in dump
    assert json.loads(rows[0][0]) == {"groundly.count": 3, "groundly.subject": "demo"}


def test_a_traces_db_from_phase_3_gains_the_links_column(tmp_path):
    db = tmp_path / "traces.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "create table spans("
            "trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT, "
            "start_ns INTEGER, end_ns INTEGER, status TEXT, attributes TEXT)"
        )
        c.execute(
            "insert into spans values (?,?,?,?,?,?,?,?,?,?)",
            (
                "0" * 32,
                "1" * 16,
                None,
                "OldSpan",
                "groundly-server",
                "INTERNAL",
                10,
                20,
                "OK",
                "{}",
            ),
        )

    setup_tracing("groundly-server", db)
    with traced("NewSpan"):
        pass
    shutdown_tracing()

    with sqlite3.connect(db) as c:
        cols = {r[1] for r in c.execute("pragma table_info(spans)").fetchall()}
        indexes = [r[1] for r in c.execute("pragma index_list(spans)").fetchall()]
        indexed_cols = {
            col[2] for idx in indexes for col in c.execute(f"pragma index_info({idx})").fetchall()
        }
        names = [r[0] for r in c.execute("select name from spans order by start_ns").fetchall()]

    assert "links" in cols
    assert "start_ns" in indexed_cols
    assert names == ["OldSpan", "NewSpan"]


def test_prune_deletes_only_spans_older_than_seven_days(tmp_path):
    assert prune_spans(tmp_path / "missing.db") == 0
    assert not (tmp_path / "missing.db").exists()

    db = tmp_path / "traces.db"
    now_ns = time.time_ns()
    day_ns = 86_400 * 1_000_000_000
    with sqlite3.connect(db) as c:
        c.execute(
            "create table spans("
            "trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT, "
            "start_ns INTEGER, end_ns INTEGER, status TEXT, attributes TEXT, links TEXT)"
        )
        c.execute(
            "insert into spans values (?,?,?,?,?,?,?,?,?,?,?)",
            (
                "0" * 32,
                "1" * 16,
                None,
                "Old",
                "groundly-server",
                "INTERNAL",
                now_ns - 8 * day_ns,
                now_ns - 8 * day_ns + 100,
                "OK",
                "{}",
                "[]",
            ),
        )
        c.execute(
            "insert into spans values (?,?,?,?,?,?,?,?,?,?,?)",
            (
                "0" * 32,
                "2" * 16,
                None,
                "Fresh",
                "groundly-server",
                "INTERNAL",
                now_ns - 1 * day_ns,
                now_ns - 1 * day_ns + 100,
                "OK",
                "{}",
                "[]",
            ),
        )

    assert prune_spans(db) == 1
    with sqlite3.connect(db) as c:
        remaining = [r[0] for r in c.execute("select name from spans").fetchall()]
    assert remaining == ["Fresh"]


def test_a_log_line_carries_the_current_trace(capfd, tmp_path):
    setup_logging()
    setup_logging()
    setup_tracing("groundly-server", tmp_path / "traces.db")
    log = logging.getLogger("groundly.test")
    log.warning("outside span")
    with traced("logged-op") as span:
        ctx = span.get_span_context()
        log.warning("inside span")
    shutdown_tracing()

    err = capfd.readouterr().err
    lines = err.splitlines()
    outside = [line for line in lines if "outside span" in line]
    inside = [line for line in lines if "inside span" in line]
    assert len(outside) == 1
    assert "trace=- span=-" in outside[0]
    assert len(inside) == 1
    assert f"trace={ctx.trace_id:032x} span={ctx.span_id:016x}" in inside[0]


def test_httpx_request_lines_stay_out_of_a_services_log(capfd):
    setup_logging()
    client = logging.getLogger("httpx")
    client.info('HTTP Request: GET /stdout "200 OK"')
    client.warning("a warning")
    client.error("an error")
    err = capfd.readouterr().err
    assert "HTTP Request" not in err
    assert "a warning" in err and "an error" in err
