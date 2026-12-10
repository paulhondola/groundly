import shutil
import sqlite3
from pathlib import Path

import httpx
from fastmcp import Client
from groundly_server.app import build_app
from groundly_server.settings import Settings

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
QUERY = "circular wait deadlock conditions"


def corpus(tmp_path: Path) -> Path:
    """A course folder named corpus holding Lectures/01-processes.pdf."""
    folder = tmp_path / "corpus"
    (folder / "Lectures").mkdir(parents=True)
    shutil.copy(PDF, folder / "Lectures" / PDF.name)
    return folder


async def test_index_then_search_over_http_cites_the_right_page(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(corpus(tmp_path))})
    body = r.json()
    assert body["linked"] == "corpus" and body["files"][0]["status"] == "indexed"
    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    assert hits[0]["uri"] == "groundly://demo/corpus/Lectures/01-processes.pdf#page=3"


async def test_reindexing_a_subject_reports_its_files_unchanged(core, tmp_path):
    _app, client = core
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "faults.md").write_text("# Faults\n\nA page fault occurs.")
    await client.post("/api/subjects/demo/index", json={"path": str(tmp_path / "notes")})
    r = await client.post("/api/subjects/demo/index", json={})
    body = r.json()
    assert r.status_code == 200 and body["linked"] is None
    assert [(f["source"], f["relative_path"], f["status"]) for f in body["files"]] == [
        ("notes", "faults.md", "unchanged")
    ]


async def test_link_refusals_are_named_and_mapped(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    assert r.status_code == 422 and "link its folder" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 404 and "groundly index demo" in r.json()["detail"]
    folder = tmp_path / "notes"
    (folder / "week1").mkdir(parents=True)
    await client.post("/api/subjects/demo/index", json={"path": str(folder)})
    r = await client.post("/api/subjects/demo/index", json={"path": str(folder / "week1")})
    assert r.status_code == 422 and "inside source notes" in r.json()["detail"]
    (tmp_path / "subjects" / "old").mkdir()
    r = await client.post("/api/subjects/old/index", json={"path": str(folder)})
    assert r.status_code == 409 and "earlier development build" in r.json()["detail"]


async def test_mcp_search_returns_the_same_hits_as_http(core, tmp_path):
    app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(corpus(tmp_path))})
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


async def test_an_out_of_range_k_is_a_named_422_not_a_500(core, tmp_path):
    _app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(corpus(tmp_path))})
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


async def test_a_subject_db_from_a_newer_groundly_is_named(core, tmp_path):
    _app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(corpus(tmp_path))})
    with sqlite3.connect(tmp_path / "subjects" / "demo" / "subject.db") as c:
        c.execute("pragma user_version = 99")
    app2 = build_app(Settings(home=tmp_path, port=8765), httpx.AsyncClient())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
    ) as c2:
        r = await c2.post("/api/subjects/demo/index", json={"path": str(tmp_path / "none")})
        assert r.status_code == 404  # linking first: nothing opened
        r = await c2.post("/api/subjects/demo/index", json={})
    assert r.status_code == 409 and "upgrade Groundly" in r.json()["detail"]
