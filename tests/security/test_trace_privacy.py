import sqlite3

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from groundly_telemetry import setup_tracing, shutdown_tracing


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
