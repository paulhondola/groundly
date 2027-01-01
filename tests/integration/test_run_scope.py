"""A run's token on the real /mcp route: what it lists, what it may call, and how it dies.

The bridge forwards every call an agent makes, so this is all that stops one outside the run."""

import asyncio
import shutil
import socket
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import McpError, ToolError
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.infra.rag import RAG_PROTOCOL
from groundly_server.infra.supervisor import Supervisor
from groundly_server.modules.grounding.adapters import SqlMapStore
from groundly_server.modules.runs import TOOLS, RunScope, RunTokenRefused
from groundly_server.modules.runs.application import RunTokens
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.application import link_source
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing
from uvicorn import Config, Server

from tests.conftest import indexed
from tests.integration.test_topic_map import PDF
from tests.worker import FixedWorker, no_agents

STUB_SERVICE = Path(__file__).parents[1] / "server" / "stub_service.py"
ALL_TOOLS = {
    "search",
    "list_subjects",
    "outline",
    "get_page",
    "submit_tree",
    "topic",
    "submit_questions",
    "remove_questions",
    "progress",
    "answers_to_review",
    "review_answers",
}
REFUSED = "this run may not do that"
ENDED = "this run has ended"
URI = "groundly://demo/corpus/01-processes.pdf#page=1"


@asynccontextmanager
async def _serving(home: Path, worker):
    """Core on a real loopback port."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = build_app(Settings(home=home, port=port), worker, *no_agents())
    # Longer than the client keeps an idle connection, as in tests/runs.py.
    server = Server(Config(app, log_level="warning", timeout_keep_alive=60))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        assert not task.done(), "Core did not start"
        await asyncio.sleep(0.01)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            yield app, client
    finally:
        server.should_exit = True
        await task
        sock.close()


@pytest.fixture
async def served(tmp_path, cached_models):
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    async with _serving(tmp_path / "home", FixedWorker(rag_client)) as core:
        yield core


async def _index(client, tmp_path) -> None:
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    await indexed(client, "demo", path=str(folder))


async def _topic(client) -> dict:
    """A topic the stub reranker accepts: its words are all in one passage."""
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    return {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}


async def _tokens(app) -> RunTokens:
    return await app.state.dishka_container.get(RunTokens)


async def _issue(app, flow="map", subject="demo") -> tuple[RunTokens, str]:
    tokens = await _tokens(app)
    return tokens, tokens.issue(RunScope(1, subject, flow))


def _mcp(client: httpx.AsyncClient, token: str | None = None) -> Client:
    headers = {} if token is None else {"Authorization": f"Bearer {token}".rstrip()}
    return Client(StreamableHttpTransport(f"{client.base_url}/mcp", headers=headers))


async def _call(mcp, tool, **arguments):
    return (await mcp.call_tool(tool, arguments)).structured_content


def _violated(tokens: RunTokens, token: str) -> None:
    assert tokens.violated(token).is_set()
    assert tokens.isolation(token) == "outside_scope"
    with pytest.raises(RunTokenRefused):
        tokens.resolve(token)


@pytest.mark.parametrize("flow", sorted(TOOLS))
async def test_with_a_token_mcp_lists_exactly_the_flows_tools(served, flow):
    app, client = served
    _, token = await _issue(app, flow)
    async with _mcp(client, token) as mcp:
        assert sorted(t.name for t in await mcp.list_tools()) == sorted(TOOLS[flow])


async def test_without_a_token_all_eleven_tools_are_listed(served):
    _, client = served
    async with _mcp(client) as mcp:
        assert {t.name for t in await mcp.list_tools()} == ALL_TOOLS


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("outline", {"subject": "other"}),
        ("search", {"subject": "other", "query": "locks"}),
        ("get_page", {"uri": "groundly://other/corpus/a.pdf#page=1"}),
        ("submit_tree", {"subject": "other", "tree": []}),
    ],
)
async def test_a_call_for_another_subject_is_refused_and_revokes_the_token(served, tool, arguments):
    app, client = served
    tokens, token = await _issue(app)
    async with _mcp(client, token) as mcp:
        with pytest.raises(ToolError, match=REFUSED):
            await mcp.call_tool(tool, arguments)
        _violated(tokens, token)
        with pytest.raises(ToolError, match=ENDED):
            await mcp.call_tool("outline", {"subject": "demo"})


@pytest.mark.parametrize(
    ("flow", "tool", "arguments"),
    [
        ("map", "remove_questions", {"subject": "demo", "question_ids": ["1-abcd"]}),
        ("map", "list_subjects", {}),
        ("write", "submit_tree", {"subject": "demo", "tree": []}),
        ("write", "outline", {"subject": "demo"}),
        ("grade", "search", {"subject": "demo", "query": "locks"}),
    ],
)
async def test_a_tool_outside_the_flow_is_refused_and_revokes_the_token(
    served, flow, tool, arguments
):
    app, client = served
    tokens, token = await _issue(app, flow)
    async with _mcp(client, token) as mcp:
        with pytest.raises(ToolError, match=REFUSED):
            await mcp.call_tool(tool, arguments)
    _violated(tokens, token)


async def test_the_resource_is_scoped_like_get_page(served, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    tokens, token = await _issue(app, "grade")
    async with _mcp(client, token) as mcp:
        assert await mcp.read_resource(URI)
        assert not tokens.violated(token).is_set()
        with pytest.raises(McpError, match=REFUSED):
            await mcp.read_resource("groundly://other/corpus/a.pdf")
        _violated(tokens, token)
        with pytest.raises(McpError, match=ENDED):
            await mcp.read_resource(URI)


@pytest.mark.parametrize("flow", sorted(TOOLS))
async def test_resources_show_nothing_outside_the_run(served, tmp_path, flow):
    app, client = served
    await _index(client, tmp_path)
    folder = tmp_path / "zebra-notes"
    folder.mkdir()
    shutil.copy(PDF, folder / "zebra.pdf")
    await indexed(client, "zebra", path=str(folder))
    other = "groundly://zebra/zebra-notes/zebra.pdf#page=1"
    async with _mcp(client) as mcp:  # the control: without a token the page is there to read
        assert await mcp.read_resource(other)
    tokens, token = await _issue(app, flow)
    async with _mcp(client, token) as mcp:
        assert await mcp.read_resource(URI)
        listed = await mcp.list_resources()
        templates = await mcp.list_resource_templates()
        assert templates
        shown = " ".join(x.model_dump_json() for x in [*listed, *templates])
        for name in ("demo", "zebra", "corpus", PDF.name):
            assert name not in shown
        assert not tokens.violated(token).is_set()
        with pytest.raises(McpError, match=REFUSED):
            await mcp.read_resource(other)
    _violated(tokens, token)


@pytest.mark.parametrize("dead", ["revoked", "unknown", "empty"])
async def test_a_revoked_or_unknown_token_is_refused(served, dead):
    app, client = served
    tokens, token = await _issue(app)
    if dead == "revoked":
        tokens.revoke(token)
    else:
        token = "nope" if dead == "unknown" else ""
    async with _mcp(client, token) as mcp:
        with pytest.raises(McpError, match=ENDED):
            await mcp.list_tools()
        for tool in ("outline", "submit_tree"):
            arguments = {"subject": "demo"} | ({"tree": []} if tool == "submit_tree" else {})
            with pytest.raises(ToolError, match=ENDED):
                await mcp.call_tool(tool, arguments)


async def test_a_map_token_on_a_mapped_subject_gets_map_already_exists(served, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    topic = await _topic(client)
    async with _mcp(client) as mcp:
        assert (await _call(mcp, "submit_tree", subject="demo", tree=[topic]))["accepted"]
    tokens, token = await _issue(app)
    async with _mcp(client, token) as mcp:
        result = await _call(mcp, "submit_tree", subject="demo", tree=[topic])
    assert [r["reason"] for r in result["rejections"]] == ["map_already_exists"]
    assert not result["accepted"]
    assert tokens.resolve(token).flow == "map" and not tokens.violated(token).is_set()
    assert tokens.writes(token)["maps"] == 0
    async with _mcp(client) as mcp:  # without a token a tree still replaces the map
        assert (await _call(mcp, "submit_tree", subject="demo", tree=[topic]))["accepted"]


async def test_gate_writes_under_a_token_are_counted(served, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    topic = await _topic(client)
    tokens, token = await _issue(app)
    async with _mcp(client, token) as mcp:
        stored = await _call(mcp, "submit_tree", subject="demo", tree=[topic])
    assert stored["accepted"], stored
    assert tokens.writes(token)["maps"] == 1

    tokens, token = await _issue(app, "write")
    topic_id = stored["topics"][0]["id"]
    async with _mcp(client, token) as mcp:
        read = await _call(mcp, "topic", subject="demo", topic_id=topic_id)
        passage = read["sources"][0]
        question = {
            "kind": "open",
            "stem": " ".join(passage["text"].split()[:12]),
            "reference_answer": "an answer",
            "handles": [passage["handle"]],
        }
        result = await _call(
            mcp,
            "submit_questions",
            subject="demo",
            topic_id=topic_id,
            questions=[question, {**question, "handles": ["0" * 16]}],
        )
    assert len(result["accepted"]) == 1 and len(result["rejected"]) == 1, result
    writes = tokens.writes(token)
    assert (writes["questions"], writes["rejected"]) == (1, 1)


async def _cancel_a_submit(app, client, tmp_path, monkeypatch, target, name, *, after):
    """Cancel a `submit_tree` call, as a stopped agent does, while the gate is held just before
    or just after `target.name`; the token's counts and whether a map was stored."""
    await _index(client, tmp_path)
    topic = await _topic(client)
    held, release = asyncio.Event(), asyncio.Event()
    original = getattr(target, name)

    async def slow(self, *args, **kwargs):
        result = await original(self, *args, **kwargs) if after else None
        held.set()
        await release.wait()
        return result if after else await original(self, *args, **kwargs)

    tokens, token = await _issue(app)
    with monkeypatch.context() as patched:
        patched.setattr(target, name, slow)
        async with _mcp(client, token) as mcp:
            call = asyncio.create_task(_call(mcp, "submit_tree", subject="demo", tree=[topic]))
            async with asyncio.timeout(60):
                await held.wait()
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            await asyncio.sleep(0.5)  # the cancellation reaches Core
            release.set()
            async with asyncio.timeout(60):
                await tokens.settled(token)
    stored = (await client.get("/api/subjects/demo/tree")).json()["topics"]
    return tokens.writes(token)["maps"], len(stored)


async def test_a_call_cancelled_after_its_commit_is_still_counted(served, tmp_path, monkeypatch):
    app, client = served
    found = await _cancel_a_submit(
        app, client, tmp_path, monkeypatch, SqlMapStore, "replace", after=True
    )
    assert found == (1, 1)


async def test_a_call_cancelled_before_its_commit_stores_nothing(served, tmp_path, monkeypatch):
    app, client = served
    found = await _cancel_a_submit(
        app, client, tmp_path, monkeypatch, SqlMapStore, "replace", after=False
    )
    assert found == (0, 0)


async def test_a_search_under_a_token_leaves_the_idle_stop_unscoped(tmp_path):
    """The idle timer is armed while the tool's search is handled; the stop it dispatches later
    must carry no token, or an honest run would end as violated."""
    (tmp_path / "corpus").mkdir()
    link_source(FileRegistry(tmp_path / "home"), "demo", tmp_path / "corpus", None)
    worker = Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, str(STUB_SERVICE)],
        env={},
        log_path=tmp_path / "rag.log",
        idle_seconds=1,
    )
    try:
        async with _serving(tmp_path / "home", worker) as (app, client):
            tokens, token = await _issue(app)
            async with _mcp(client, token) as mcp:
                with pytest.raises(ToolError):  # the stub has no search route
                    await mcp.call_tool("search", {"subject": "demo", "query": "locks"})
            async with asyncio.timeout(20):
                while worker.state.state != "stopped":
                    await asyncio.sleep(0.05)
            assert worker.state.cause == "idle for 1 second"
            assert not tokens.violated(token).is_set()
            assert tokens.resolve(token).flow == "map"
    finally:
        await worker.shutdown()


async def test_the_token_is_in_no_span(served, tmp_path):
    app, client = served
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    try:
        _, token = await _issue(app)
        async with _mcp(client, token) as mcp:
            await mcp.list_tools()
            with pytest.raises(ToolError, match=REFUSED):
                await mcp.call_tool("list_subjects", {})
            with pytest.raises(ToolError, match=ENDED):
                await mcp.call_tool("outline", {"subject": "demo"})
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("select * from spans").fetchall()
    assert any("GetRunScope" in str(row) for row in rows)
    assert not any(token in str(row) for row in rows)
