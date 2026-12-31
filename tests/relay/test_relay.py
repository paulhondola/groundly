import shutil
import socket
from pathlib import Path

import httpx2
import jsonschema
import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport, StreamableHttpTransport
from fastmcp.exceptions import ToolError
from groundly_mcp import build_relay
from groundly_mcp.__main__ import loopback_client

from tests.conftest import indexed

QUERY = "circular wait deadlock conditions"
PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
TOOLS = [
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
]


def lectures(tmp_path: Path) -> str:
    """A linked folder holding only the lecture PDF."""
    (tmp_path / "lectures").mkdir()
    shutil.copy(PDF, tmp_path / "lectures")
    return str(tmp_path / "lectures")


async def test_the_relay_returns_the_servers_hits(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=lectures(tmp_path))
    direct = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    async with Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as relay:
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    assert result.structured_content["hits"] == direct


async def test_no_server_means_every_call_names_it():
    calls = [
        ("search", {"subject": "demo", "query": "q"}),
        ("list_subjects", {}),
        ("outline", {"subject": "demo"}),
        ("outline", {"subject": "demo", "path": "corpus"}),
        ("get_page", {"uri": "groundly://demo/corpus/a.pdf"}),
        ("submit_tree", {"subject": "demo", "tree": [{"title": "t", "summary": "s"}]}),
        ("topic", {"subject": "demo", "topic_id": "1-aaaa"}),
        ("submit_questions", {"subject": "demo", "topic_id": "1-aaaa", "questions": []}),
        ("remove_questions", {"subject": "demo", "question_ids": ["1-abcd"]}),
        ("progress", {"subject": "demo"}),
        ("answers_to_review", {"subject": "demo"}),
        (
            "review_answers",
            {
                "subject": "demo",
                "reviews": [{"answer_id": "1-abcd", "correct": True, "comment": "ok"}],
            },
        ),
    ]
    async with Client(build_relay(lambda: None)) as relay:
        for name, arguments in calls:
            with pytest.raises(ToolError, match="isn't running"):
                await relay.call_tool(name, arguments)


async def test_a_server_that_went_away_names_it_too():
    relay = build_relay(lambda: StreamableHttpTransport("http://127.0.0.1:9/mcp/"))
    async with Client(relay) as c:
        with pytest.raises(ToolError, match="isn't running"):
            await c.call_tool("search", {"subject": "demo", "query": "q"})


async def test_a_server_that_is_slow_to_answer_is_not_called_stopped():
    def client(timeout: object = None, **kwargs) -> httpx2.AsyncClient:
        return loopback_client(timeout=httpx2.Timeout(0.2), **kwargs)

    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"http://127.0.0.1:{silent.getsockname()[1]}/mcp"
        relay = build_relay(lambda: StreamableHttpTransport(url, httpx_client_factory=client))
        async with Client(relay) as c:
            with pytest.raises(Exception) as failure:
                await c.call_tool("search", {"subject": "demo", "query": "q"})
    assert "isn't running" not in str(failure.value)


async def test_offline_search_has_the_servers_parameters(core):
    app, _ = core
    async with Client(app.state.mcp) as online, Client(build_relay(lambda: None)) as offline:
        on = {t.name: t.inputSchema for t in await online.list_tools()}
        off = {t.name: t.inputSchema for t in await offline.list_tools()}
    assert on["search"]["properties"].keys() == off["search"]["properties"].keys()


async def test_the_relay_lists_the_servers_tools(core):
    app, _ = core
    async with (
        Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as online,
        Client(build_relay(lambda: None)) as offline,
    ):
        on = {t.name: (t.input_schema, t.annotations) for t in await online.list_tools()}
        off = {t.name: (t.input_schema, t.annotations) for t in await offline.list_tools()}
    assert list(on) == list(off) == TOOLS
    assert on == off


async def test_the_offline_tools_say_to_copy_an_id_whole():
    async with Client(build_relay(lambda: None)) as relay:
        tools = {t.name: " ".join(t.description.split()) for t in await relay.list_tools()}
    for name in set(TOOLS) - {"search", "list_subjects", "get_page"}:
        for phrase in ("whole", "42-k7f3", "isn't running"):
            assert phrase in tools[name], (name, phrase)


async def test_a_server_started_after_the_relay_is_found(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=lectures(tmp_path))
    target = None
    async with Client(build_relay(lambda: target)) as relay:
        with pytest.raises(ToolError, match="isn't running"):
            await relay.call_tool("search", {"subject": "demo", "query": QUERY})
        target = FastMCPTransport(app.state.mcp)
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    assert (
        result.structured_content["hits"][0]["uri"]
        == "groundly://demo/lectures/01-processes.pdf#page=3"
    )


async def test_search_works_for_an_agent_that_listed_the_tools_before_groundly_started(
    core, tmp_path
):
    app, client = core
    await indexed(client, "demo", path=lectures(tmp_path))
    target = None
    async with Client(build_relay(lambda: target)) as relay:
        (search,) = [t for t in await relay.list_tools() if t.name == "search"]
        assert "`waiting`" in search.description and "`failed`" in search.description
        target = FastMCPTransport(app.state.mcp)
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    jsonschema.validate(result.structured_content, search.output_schema)
    assert result.structured_content["hits"]


async def test_a_server_that_went_away_still_lists_the_tools():
    relay = build_relay(lambda: StreamableHttpTransport("http://127.0.0.1:9/mcp/"))
    async with Client(relay) as c:
        assert [t.name for t in await c.list_tools()] == TOOLS


async def test_a_relay_started_before_the_server_still_states_the_norm():
    async with Client(build_relay(lambda: None)) as relay:
        assert "retrieve before you answer" in (relay.instructions or "")


async def test_get_page_works_through_the_relay(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=lectures(tmp_path))
    async with Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as relay:
        hits = (
            await relay.call_tool("search", {"subject": "demo", "query": QUERY})
        ).structured_content["hits"]
        page = (await relay.call_tool("get_page", {"uri": hits[0]["uri"]})).structured_content[
            "result"
        ]
    assert hits[0]["text"] in [c["text"] for c in page]
    assert all(c["page"] == hits[0]["page"] for c in page)
