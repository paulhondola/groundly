import sqlite3
from pathlib import Path

import httpx
from fastmcp import Client
from groundly_server.app import build_app
from groundly_server.settings import Settings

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


async def test_mcp_answers_at_exactly_the_documented_url(core):
    _app, client = core
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    }
    r = await client.post(
        "/mcp", json=init, headers={"accept": "application/json, text/event-stream"}
    )
    assert r.status_code == 200 and "Groundly serves local" in r.text


async def test_an_out_of_range_k_is_a_named_422_not_a_500(core):
    _app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    for k in (0, 51):
        r = await client.get("/api/subjects/demo/search", params={"q": QUERY, "k": k})
        assert r.status_code == 422, k


async def test_one_unreadable_file_fails_alone_and_tooling_folders_are_skipped(core, tmp_path):
    _app, client = core
    course = tmp_path / "course"
    (course / "node_modules" / "x").mkdir(parents=True)
    (course / "node_modules" / "x" / "index.js").write_text("module.exports = 1")
    (course / "notes.md").write_text("# Notes\n\nA page fault occurs on a missing page.")
    locked = course / "locked.md"
    locked.write_text("secret")
    locked.chmod(0)
    try:
        r = await client.post("/api/subjects/demo/index", json={"path": str(course)})
    finally:
        locked.chmod(0o600)
    files = {f["relative_path"]: f for f in r.json()["files"]}
    assert r.status_code == 200 and set(files) == {"locked.md", "notes.md"}
    assert files["notes.md"]["status"] == "indexed"
    assert files["locked.md"]["status"] == "failed"
    assert files["locked.md"]["error"].startswith("cannot read:")


async def test_a_second_file_with_a_taken_relative_path_is_refused(core, tmp_path):
    _app, client = core
    for lab in ("lab1", "lab2"):
        (tmp_path / lab).mkdir()
        (tmp_path / lab / "README.md").write_text(f"# {lab}\n\nThe {lab} exercise.")
    first = await client.post(
        "/api/subjects/demo/index", json={"path": str(tmp_path / "lab1" / "README.md")}
    )
    assert first.json()["files"][0]["status"] == "indexed"
    second = (
        await client.post(
            "/api/subjects/demo/index", json={"path": str(tmp_path / "lab2" / "README.md")}
        )
    ).json()["files"][0]
    assert second["status"] == "failed" and "already indexed from" in second["error"]
    hits = (await client.get("/api/subjects/demo/search", params={"q": "lab1 exercise"})).json()
    assert "lab1" in hits["hits"][0]["text"]


async def test_a_subject_db_from_a_newer_groundly_is_named(core, tmp_path):
    _app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    with sqlite3.connect(tmp_path / "subjects" / "demo" / "subject.db") as c:
        c.execute("pragma user_version = 99")
    app2 = build_app(Settings(home=tmp_path, port=8765), httpx.AsyncClient())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
    ) as c2:
        r = await c2.post("/api/subjects/demo/index", json={"path": str(tmp_path / "none")})
        assert r.status_code == 404  # walking first: nothing to send
        (tmp_path / "f.md").write_text("x")
        r = await c2.post("/api/subjects/demo/index", json={"path": str(tmp_path / "f.md")})
    assert r.status_code == 409 and "upgrade Groundly" in r.json()["detail"]
