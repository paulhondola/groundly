import sqlite3

import httpx
from fastapi import FastAPI
from groundly_telemetry import (
    FASTAPI_TELEMETRY_OFF,
    TracingMiddleware,
    inject_headers,
    setup_tracing,
    shutdown_tracing,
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
