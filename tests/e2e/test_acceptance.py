import json
import os
import sqlite3
import subprocess

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

pytestmark = pytest.mark.slow
LECTURES = "tests/fixtures/corpus/Lectures"
QUERY = "circular wait deadlock conditions"


@pytest.fixture(scope="module")
def started(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    env = {**os.environ, "GROUNDLY_HOME": str(home)}
    env.pop("GROUNDLY_RAG_EMBEDDER", None)  # the real bge-m3, never the hash stub

    def groundly(*argv):
        return subprocess.run(
            ["groundly", *argv], check=False, env=env, capture_output=True, text=True
        )

    started = groundly("start")
    assert started.returncode == 0, started.stderr
    yield home, env, groundly
    groundly("stop")


def test_1_cli_index_then_search_cites_page_3(started):
    _home, _env, groundly = started
    indexed = groundly("index", "demo", LECTURES)
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    out = groundly("search", "demo", QUERY).stdout
    assert out.splitlines()[0].startswith("1. groundly://demo/Lectures/01-processes.pdf#page=3")


async def test_2_the_relay_returns_the_same_first_hit(started):
    _home, env, _groundly = started
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    assert (
        result.structured_content["result"][0]["uri"]
        == "groundly://demo/Lectures/01-processes.pdf#page=3"
    )


def test_4_one_trace_spans_core_and_rag(started):
    home, _env, groundly = started
    groundly("stop")
    groundly("start")  # stopping flushes both processes' span batches
    rows = (
        sqlite3.connect(home / "traces.db")
        .execute("select trace_id, service, name from spans")
        .fetchall()
    )
    by_trace: dict[str, set[tuple[str, str]]] = {}
    for trace_id, service, name in rows:
        by_trace.setdefault(trace_id, set()).add((service, name))
    wanted = {
        ("groundly-server", "GET /api/subjects/{subject}/search"),
        ("groundly-server", "Search"),
        ("groundly-rag", "POST /search"),
    }
    assert any(wanted <= spans for spans in by_trace.values())
    assert "circular wait" not in json.dumps(rows)
