import sqlite3

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import indexed, wait_job


async def test_a_failed_mcp_call_leaves_no_query_or_message_in_traces(core, tmp_path):
    app, _client = core
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    async with Client(app.state.mcp) as mcp:
        with pytest.raises(ToolError):
            await mcp.call_tool("search", {"subject": "nosuch", "query": "SECRETQ4"})
        with pytest.raises(ToolError):
            await mcp.call_tool("search", {"subject": "nosuch", "query": ["SECRETQ5"]})
    shutdown_tracing()
    with sqlite3.connect(db) as c:
        dump = repr(c.execute("select * from spans").fetchall())
    assert "SECRETQ" not in dump and "nosuch" not in dump
    assert "mcp.session.id" not in dump


async def test_no_private_string_reaches_a_trace(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    folder = tmp_path / "SECRET_folder"
    folder.mkdir()
    (folder / "SECRET_notes.md").write_text("# SECRET_heading\n\nSECRET_text for retrieval.\n")
    (folder / "SECRET_fail.txt").write_text("")

    setup_tracing("groundly-server", db)
    try:
        job1 = await indexed(client, "course", path=str(folder))
        assert job1["state"] == "succeeded"

        hit_search = await client.get("/api/subjects/course/search", params={"q": "SECRET_text"})
        assert hit_search.status_code == 200 and hit_search.json()["hits"]
        miss_search = await client.get("/api/subjects/course/search", params={"q": "SECRET_query"})
        assert miss_search.status_code == 200

        sources_toml = tmp_path / "home/subjects/course/sources.toml"
        saved_toml = sources_toml.read_text(encoding="utf-8")
        sources_toml.write_text("SECRET_bad_toml = [\n", encoding="utf-8")
        r_fail = await client.post("/api/subjects/course/index", json={})
        assert r_fail.status_code == 202
        failed_job = await wait_job(client, r_fail.json()["id"])
        assert failed_job["state"] == "failed"

        sources_toml.write_text(saved_toml, encoding="utf-8")
        r_retry = await client.post(f"/api/jobs/{failed_job['id']}/retry", json={})
        assert r_retry.status_code == 200
        retried_job = await wait_job(client, r_retry.json()["id"])
        assert retried_job["state"] == "succeeded"
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert len(rows) > 0
    names = {row[3] for row in rows}
    assert {
        "job",
        "RunIndexJob",
        "file",
        "extract",
        "embed",
        "store",
        "encode query",
        "channel dense",
        "channel sparse",
        "channel bm25",
        "fuse",
        "rerank",
        "RetryJob",
    } <= names
    assert "SECRET" not in repr(rows)
