from pathlib import Path

from fastmcp import Client

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
QUERY = "circular wait deadlock conditions"


async def test_index_then_search_over_http_cites_the_right_page(core):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    assert r.json()["files"][0]["status"] == "indexed"
    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    assert hits[0]["uri"] == "groundly://demo/01-processes.pdf#page=3"


async def test_mcp_search_returns_the_same_hits_as_http(core):
    app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    http_hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    async with Client(app.state.mcp) as mcp:
        result = await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
    assert result.structured_content["result"] == http_hits


async def test_unknown_and_malformed_subjects_are_named_and_create_nothing(core, tmp_path):
    _app, client = core
    r = await client.get("/api/subjects/demo/search", params={"q": "x"})
    assert r.status_code == 404 and "groundly index demo" in r.json()["detail"]
    r = await client.post("/api/subjects/..%2Fx/index", json={"path": str(PDF)})
    assert r.status_code in (404, 422)
    assert not (tmp_path / "x").exists() and not (tmp_path / "subjects" / "demo").exists()
