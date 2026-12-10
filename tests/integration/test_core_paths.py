import shutil
import sqlite3
from pathlib import Path

import httpx
from fastmcp import Client
from groundly_server.app import build_app
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.settings import Settings

from tests.conftest import indexed, running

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
    job = await indexed(client, "demo", path=str(corpus(tmp_path)))
    assert job["linked"] == "corpus" and job["items"][0]["status"] == "indexed"
    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    assert hits[0]["uri"] == "groundly://demo/corpus/Lectures/01-processes.pdf#page=3"


async def test_reindexing_a_subject_reports_its_files_unchanged(core, tmp_path):
    _app, client = core
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "faults.md").write_text("# Faults\n\nA page fault occurs.")
    await indexed(client, "demo", path=str(tmp_path / "notes"))
    job = await indexed(client, "demo")
    assert job["linked"] is None
    assert [(f["source"], f["relative_path"], f["status"]) for f in job["items"]] == [
        ("notes", "faults.md", "unchanged")
    ]


async def test_link_refusals_are_named_and_mapped(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    assert r.status_code == 422 and "link its folder" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 404 and "groundly index demo" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={"path": str(tmp_path / "none")})
    assert r.status_code == 404 and f"no folder at {tmp_path / 'none'}" in r.json()["detail"]
    for overlapping in (tmp_path, tmp_path / "home"):
        r = await client.post("/api/subjects/demo/index", json={"path": str(overlapping)})
        assert r.status_code == 422 and "Groundly's own folder" in r.json()["detail"]
    folder = tmp_path / "notes"
    (folder / "week1").mkdir(parents=True)
    await indexed(client, "demo", path=str(folder))
    r = await client.post("/api/subjects/demo/index", json={"path": str(folder / "week1")})
    assert r.status_code == 422 and "inside source notes" in r.json()["detail"]
    (tmp_path / "home/subjects" / "old").mkdir()
    r = await client.post("/api/subjects/old/index", json={"path": str(folder)})
    assert r.status_code == 409 and "earlier development build" in r.json()["detail"]


async def test_mcp_search_returns_the_same_hits_as_http(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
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
    assert not (tmp_path / "x").exists() and not (tmp_path / "home/subjects" / "demo").exists()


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
    await indexed(client, "demo", path=str(corpus(tmp_path)))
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
        job = await indexed(client, "demo", path=str(course))
    finally:
        locked.chmod(0o600)
    files = {f["relative_path"]: f for f in job["items"]}
    assert job["state"] == "succeeded" and set(files) == {"locked.md", "notes.md"}
    assert files["notes.md"]["status"] == "indexed"
    assert files["locked.md"]["status"] == "failed"
    assert files["locked.md"]["error"].startswith("cannot read:")


async def test_a_subject_db_from_a_newer_groundly_is_named(core, tmp_path):
    _app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
    with sqlite3.connect(tmp_path / "home/subjects" / "demo" / "subject.db") as c:
        c.execute("pragma user_version = 99")
    app2 = build_app(Settings(home=tmp_path / "home", port=8765), httpx.AsyncClient())
    async with (
        running(app2),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
        ) as c2,
    ):
        r = await c2.post("/api/subjects/demo/index", json={"path": str(tmp_path / "none")})
        assert r.status_code == 404  # linking first: nothing opened
        # The job does the work, so a newer subject.db fails the job, naming the cause.
        job = await indexed(c2, "demo")
    assert job["state"] == "failed" and "upgrade Groundly" in job["error"]


def _material(source: str, path: str, pages: int | None) -> Material:
    return Material(source, path, "x", 1, 1, "indexed", True, pages, 1, None, "t")


async def test_one_broken_subject_does_not_hide_the_others(core, tmp_path):
    _app, client = core
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    await indexed(client, "demo", path=str(tmp_path / "a"))
    await indexed(client, "other", path=str(tmp_path / "b"))
    (tmp_path / "home/subjects/other/sources.toml").write_text("[[sources]]\nname = 1\n")
    r = await client.get("/api/subjects")
    body = r.json()
    assert r.status_code == 200
    assert [s["name"] for s in body["subjects"]] == ["demo"]
    assert [b["name"] for b in body["broken"]] == ["other"]
    assert "sources.toml" in body["broken"][0]["error"]


async def test_outline_keeps_the_folder_tree(core, tmp_path):
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    FileRegistry(tmp_path / "home").write_manifest(Manifest("demo", "OS", "t"))
    FileRegistry(tmp_path / "home").write_sources("demo", [Source("corpus", folder)])
    await SqlSubjectStore(tmp_path / "home").save(
        "demo",
        [
            _material("corpus", "Lectures/02-memory.pdf", 2),
            _material("corpus", "Labs/scan-clock.png", 1),
            _material("corpus", "Lectures/01-processes.pdf", 3),
            _material("corpus", "Labs/README.md", None),
        ],
    )
    r = await client.get("/api/subjects/demo/outline")
    body = r.json()
    assert r.status_code == 200 and (body["subject"], body["title"]) == ("demo", "OS")
    (source,) = body["sources"]
    assert (source["name"], source["kind"], source["available"]) == ("corpus", "source", True)
    tree = {
        f["name"]: [(c["name"], c["kind"], c["pages"], c["status"]) for c in f["children"]]
        for f in source["children"]
    }
    assert list(tree) == ["Labs", "Lectures"]
    assert tree == {
        "Labs": [("README.md", "file", None, "indexed"), ("scan-clock.png", "file", 1, "indexed")],
        "Lectures": [
            ("01-processes.pdf", "file", 3, "indexed"),
            ("02-memory.pdf", "file", 2, "indexed"),
        ],
    }
    async with Client(app.state.mcp) as mcp:
        result = await mcp.call_tool("outline", {"subject": "demo"})
    assert result.structured_content == body


async def test_title_is_a_label_never_an_id(core, tmp_path):
    app, client = core
    (tmp_path / "a").mkdir()
    await indexed(client, "demo", path=str(tmp_path / "a"))
    r = await client.post("/api/subjects/demo/title", json={"title": "  OS101  "})
    assert r.status_code == 200 and (r.json()["name"], r.json()["title"]) == ("demo", "OS101")
    r = await client.get("/api/subjects/OS101/search", params={"q": "x"})
    assert r.status_code == 404 and "no subject named OS101" in r.json()["detail"]
    await client.post("/api/subjects/demo/title", json={"title": "Operating Systems"})
    r = await client.get("/api/subjects/Operating Systems/search", params={"q": "x"})
    assert r.status_code == 422 and "use letters, digits" in r.json()["detail"]
    for bad in ("", "   ", "x" * 201):
        r = await client.post("/api/subjects/demo/title", json={"title": bad})
        assert r.status_code == 422, bad
    listed = (await client.get("/api/subjects")).json()["subjects"]
    assert [(s["name"], s["title"]) for s in listed] == [("demo", "Operating Systems")]
    async with Client(app.state.mcp) as mcp:
        result = await mcp.call_tool("list_subjects", {})
    assert result.structured_content == (await client.get("/api/subjects")).json()


async def test_a_removed_subject_can_be_indexed_again(core, tmp_path):
    _app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200 and r.json() == {"subject": "demo"}
    assert not (tmp_path / "home/subjects/demo").exists()
    r = await client.get("/api/subjects/demo/outline")
    assert r.status_code == 404
    job = await indexed(client, "demo", path=str(tmp_path / "corpus"))
    assert job["items"][0]["status"] == "indexed"
    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    assert hits[0]["uri"] == "groundly://demo/corpus/Lectures/01-processes.pdf#page=3"
