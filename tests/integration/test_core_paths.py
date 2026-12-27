import json
import re
import shutil
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ResourceError, ToolError
from groundly_mcp import build_relay
from groundly_rag.fusion import METHODS
from groundly_server.app import build_app
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.retrieval import citation_uri
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.settings import Settings
from mcp.shared.exceptions import MCPError

from tests.conftest import indexed, running
from tests.server.test_scan import _snapshot
from tests.worker import FixedWorker, no_agents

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
    assert result.structured_content["hits"] == http_hits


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
    app2 = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(httpx.AsyncClient()), *no_agents()
    )
    async with (
        running(app2),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
        ) as c2,
    ):
        # A request reads the course's index, so a newer subject.db refuses it, naming the
        # cause, before anything is linked or queued.
        for body in ({"path": str(tmp_path / "none")}, {}):
            r = await c2.post("/api/subjects/demo/index", json=body)
            assert r.status_code == 409 and "upgrade Groundly" in r.json()["detail"], r.text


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
    await SqlSubjectStore(SubjectDatabase(tmp_path / "home")).save(
        "demo",
        "default",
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
    assert body.pop("failed") == []
    assert result.structured_content == {
        **body,
        "topics": [],
        "headings": None,
        "omitted": [],
        "not_indexed": [],
        "truncated": False,
    }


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


@pytest.mark.parametrize("command", ["index", "remove"])
async def test_a_removal_cut_before_the_folder_moves_is_ended_by_the_next_command(
    core, tmp_path, monkeypatch, command
):
    _app, client = core
    folder = corpus(tmp_path)
    await indexed(client, "demo", path=str(folder))
    before = _snapshot(folder)

    def cut(self, subject):
        raise RuntimeError("cut")

    with monkeypatch.context() as patch:
        patch.setattr(FileRegistry, "remove", cut)
        with pytest.raises(RuntimeError, match="cut"):
            await client.post("/api/subjects/demo/remove", json={})
    listed = (await client.get("/api/subjects")).json()["subjects"]
    assert [s["name"] for s in listed] == ["demo"]
    if command == "index":
        job = await indexed(client, "demo")
        assert [f["status"] for f in job["items"]] == ["indexed"]
        hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
        assert hits[0]["uri"] == "groundly://demo/corpus/Lectures/01-processes.pdf#page=3"
    else:
        r = await client.post("/api/subjects/demo/remove", json={})
        assert r.status_code == 200, r.text
        assert (await client.get("/api/subjects")).json()["subjects"] == []
        assert not (tmp_path / "home/subjects/demo").exists()
    assert _snapshot(folder) == before


async def test_get_page_round_trips_a_search_uri(core, tmp_path):
    app, client = core
    folder = corpus(tmp_path)
    (folder / "notes.md").write_text("# Notes\n\nPlain unpaginated note.")
    (folder / "Curs ă").mkdir()
    (folder / "Curs ă" / "01 intro.md").write_text("# Curs\n\nSemafoare și mutexuri.")
    (folder / "a#b.md").write_text("# Hash\n\nHash filename content.")
    (folder / "a%20b.md").write_text("# Percent\n\nPercent filename content.")
    await indexed(client, "demo", path=str(folder))

    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    hit = hits[0]

    async with Client(app.state.mcp) as mcp:
        page_res = await mcp.call_tool("get_page", {"uri": hit["uri"]})
        page_chunks = page_res.structured_content["result"]
        assert hit["text"] in [c["text"] for c in page_chunks]
        assert all(c["page"] == hit["page"] for c in page_chunks)

        http_page = await client.get("/api/page", params={"uri": hit["uri"]})
        assert http_page.status_code == 200
        assert http_page.json() == {"uri": hit["uri"], "chunks": page_chunks}

        base_uri = hit["uri"].partition("#")[0]
        next_page = (
            await mcp.call_tool("get_page", {"uri": f"{base_uri}#page={hit['page'] + 1}"})
        ).structured_content["result"]
        assert isinstance(next_page, list)
        past_end = (
            await mcp.call_tool("get_page", {"uri": f"{base_uri}#page=9999"})
        ).structured_content["result"]
        assert past_end == []

        whole = (await mcp.call_tool("get_page", {"uri": base_uri})).structured_content["result"]
        assert [c["page"] for c in whole] == sorted(c["page"] for c in whole)
        assert {c["page"] for c in whole} == {1, 2, 3}

        doc_contents = await mcp.read_resource(base_uri)
        pages = json.loads(doc_contents[0].text)
        assert set(pages) == {"1", "2", "3"}
        # RFC 3986 fragment is ignored by resources, so the cited URI returns the whole document.
        frag_pages = json.loads((await mcp.read_resource(hit["uri"]))[0].text)
        assert set(frag_pages) == {"1", "2", "3"}

        # Unpaginated material keys under "unpaginated"
        notes_contents = await mcp.read_resource("groundly://demo/corpus/notes.md")
        notes_pages = json.loads(notes_contents[0].text)
        assert list(notes_pages) == ["unpaginated"]
        assert "Plain unpaginated note." in notes_pages["unpaginated"][0]["text"]

        # Spaces, non-ASCII, `#`, and literal `%20` in path round-trip without double decoding
        for rel, needle in [
            ("Curs ă/01 intro.md", "Semafoare și mutexuri."),
            ("a#b.md", "Hash filename content."),
            ("a%20b.md", "Percent filename content."),
        ]:
            u = citation_uri("demo", "corpus", rel, None)
            tool_chunks = (await mcp.call_tool("get_page", {"uri": u})).structured_content["result"]
            assert needle in tool_chunks[0]["text"]
            res_pages = json.loads((await mcp.read_resource(u))[0].text)
            assert needle in res_pages["unpaginated"][0]["text"]


async def test_get_page_names_an_unknown_material_and_a_malformed_uri(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "x.md").write_text("other subject")
    await indexed(client, "other", path=str(tmp_path / "other"))

    async with Client(app.state.mcp) as mcp:
        with pytest.raises(ToolError, match="has no material corpus/nope.pdf"):
            await mcp.call_tool("get_page", {"uri": "groundly://demo/corpus/nope.pdf#page=1"})

        with pytest.raises(ToolError, match="has no material corpus/Lectures/01-processes.pdf"):
            await mcp.call_tool(
                "get_page",
                {"uri": "groundly://other/corpus/Lectures/01-processes.pdf#page=1"},
            )

        with pytest.raises(ToolError, match="no subject named missing"):
            await mcp.call_tool(
                "get_page",
                {"uri": "groundly://missing/corpus/Lectures/01-processes.pdf#page=1"},
            )

        for bad in (
            "http://demo/corpus/a.pdf",
            "groundly://demo/corpus/../x.pdf",
            "groundly://demo/corpus/%2e%2e/x.pdf",
            "groundly://demo/corpus/Lectures/01-processes.pdf#page=0",
        ):
            with pytest.raises(ToolError, match="not a groundly citation uri"):
                await mcp.call_tool("get_page", {"uri": bad})

        with pytest.raises(MCPError, match="has no material"):
            await mcp.read_resource("groundly://demo/corpus/nope.pdf")

    with pytest.raises(ResourceError, match="has no material"):
        await app.state.mcp.read_resource("groundly://demo/corpus/nope.pdf")
    with pytest.raises(ResourceError, match="not a groundly citation uri"):
        await app.state.mcp.read_resource("groundly://Bad%20Name/corpus/a.pdf")

    r_missing = await client.get("/api/page", params={"uri": "groundly://demo/corpus/nope.pdf"})
    assert (
        r_missing.status_code == 404
        and "has no material corpus/nope.pdf" in r_missing.json()["detail"]
    )
    for bad in (
        "groundly://demo/corpus/%2e%2e/x.pdf",
        "groundly://demo/corpus/Lectures/01-processes.pdf#page=0",
    ):
        r_bad = await client.get("/api/page", params={"uri": bad})
        assert r_bad.status_code == 422 and "not a groundly citation uri" in r_bad.json()["detail"]


async def test_http_search_explain_stays_off_mcp_search(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))

    plain = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()
    assert plain["explain"] is None

    explained = (
        await client.get("/api/subjects/demo/search", params={"q": QUERY, "explain": "true"})
    ).json()
    assert len(explained["explain"]) == len(explained["hits"]) > 0
    assert explained["explain"][0]["channels"] == {"dense": 1, "sparse": 1, "bm25": 1}
    assert explained["explain"][0]["fused_rank"] == 1
    assert explained["explain"][0]["rerank_score"] is not None

    unreranked = (
        await client.get(
            "/api/subjects/demo/search",
            params={"q": QUERY, "explain": "true", "rerank": "false"},
        )
    ).json()
    assert unreranked["explain"][0]["rerank_score"] is None

    async with Client(app.state.mcp) as mcp:
        tools = {t.name: t.input_schema for t in await mcp.list_tools()}
        assert "rerank" not in tools["search"]["properties"]
        mcp_hits = (
            await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
        ).structured_content["hits"]
    assert mcp_hits == explained["hits"]


async def test_a_profile_is_chosen_over_http_and_never_by_an_agent(core, tmp_path):
    app, client = core
    url = "/api/subjects/demo/search"
    unknown = {"q": QUERY, "profile": "nope"}
    assert (await client.get(url, params=unknown)).status_code == 404  # no such course
    await indexed(client, "demo", path=str(corpus(tmp_path)))

    r = await client.get(url, params=unknown)
    assert r.status_code == 422
    assert r.json()["detail"] == "unknown profile \u2014 use one of: " + ", ".join(METHODS)
    plain = (await client.get(url, params={"q": QUERY})).json()
    assert plain["settings"]["profile"] == "rrf"

    async with Client(app.state.mcp) as mcp:
        tools = {t.name: t.input_schema for t in await mcp.list_tools()}
        assert "profile" not in tools["search"]["properties"]
        found = (
            await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
        ).structured_content
    assert "settings" not in found
    assert found["hits"] == plain["hits"]


async def test_context_is_never_cited(core, tmp_path):
    app, client = core
    folder = corpus(tmp_path)
    sentences = [
        f"Sentence {i} explains semaphore invariants and mutex ownership clearly."
        for i in range(1, 95)
    ]
    (folder / "long-headings.md").write_text(
        "# Section Alpha\n\n## Subsection Beta\n\n" + " ".join(sentences) + "\n",
        encoding="utf-8",
    )
    await indexed(client, "demo", path=str(folder))

    http_search = await client.get(
        "/api/subjects/demo/search", params={"q": "Sentence 45 semaphore invariants"}
    )
    assert http_search.status_code == 200
    http_hits = http_search.json()["hits"]
    assert http_hits
    md_hits = [h for h in http_hits if h["relative_path"] == "long-headings.md"]
    assert md_hits
    md_hit = md_hits[0]
    assert md_hit["heading_path"] == "Section Alpha > Subsection Beta"
    assert not md_hit["text"].startswith("Section Alpha")

    http_page = await client.get("/api/page", params={"uri": md_hit["uri"]})
    assert http_page.status_code == 200
    http_page_chunks = http_page.json()["chunks"]
    assert md_hit["text"] in [c["text"] for c in http_page_chunks]
    # Long paragraph splits into overlapping chunks and preserves repeated overlap in order.
    assert len(http_page_chunks) >= 2
    overlap_found = any(
        any(
            s in http_page_chunks[i]["text"] and s in http_page_chunks[i + 1]["text"]
            for s in sentences
        )
        for i in range(len(http_page_chunks) - 1)
    )
    assert overlap_found

    async with Client(app.state.mcp) as mcp:
        mcp_hits = (
            await mcp.call_tool(
                "search", {"subject": "demo", "query": "Sentence 45 semaphore invariants"}
            )
        ).structured_content["hits"]
        assert mcp_hits == http_hits
        mcp_page_chunks = (
            await mcp.call_tool("get_page", {"uri": md_hit["uri"]})
        ).structured_content["result"]
        assert md_hit["text"] in [c["text"] for c in mcp_page_chunks]

        pdf_hits = (
            await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
        ).structured_content["hits"]
        assert pdf_hits
        pdf_hit = pdf_hits[0]
        pdf_base_uri = pdf_hit["uri"].partition("#")[0]
        grouped = json.loads((await mcp.read_resource(pdf_base_uri))[0].text)
        assert list(grouped) == sorted(grouped, key=int)
        past_end = (
            await mcp.call_tool("get_page", {"uri": f"{pdf_base_uri}#page=9999"})
        ).structured_content["result"]
        assert past_end == []


async def test_a_passage_has_one_handle_wherever_it_is_read(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
    hit = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"][0]
    assert re.fullmatch(r"[0-9a-f]{16}", hit["handle"])

    def handles(chunks):
        return [c["handle"] for c in chunks if c["text"] == hit["text"]]

    async with Client(app.state.mcp) as mcp:
        mcp_search = (
            await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
        ).structured_content["hits"]
        mcp_page = (await mcp.call_tool("get_page", {"uri": hit["uri"]})).structured_content[
            "result"
        ]
        resource = json.loads((await mcp.read_resource(hit["uri"]))[0].text)
    http_page = (await client.get("/api/page", params={"uri": hit["uri"]})).json()["chunks"]
    assert handles(http_page) == [hit["handle"]]
    assert handles(mcp_page) == [hit["handle"]]
    assert handles(mcp_search) == [hit["handle"]]
    assert handles([c for page in resource.values() for c in page]) == [hit["handle"]]

    with sqlite3.connect(tmp_path / "home/subjects" / "demo" / "subject.db") as c:
        c.execute("update materials set sha256 = ?", ("0" * 64,))
    again = await client.get("/api/subjects/demo/search", params={"q": QUERY})
    assert again.json()["hits"] == []


async def test_a_refused_page_says_why_on_every_host(core, tmp_path):
    app, client = core
    await indexed(client, "demo", path=str(corpus(tmp_path)))
    uri = "groundly://demo/corpus/Lectures/01-processes.pdf"
    with sqlite3.connect(tmp_path / "home/subjects" / "demo" / "subject.db") as c:
        c.execute("update materials set sha256 = ?", ("0" * 64,))

    refused = await client.get("/api/page", params={"uri": uri})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail.startswith(
        "corpus/Lectures/01-processes.pdf changed since it was indexed"
    ) and detail.endswith("`groundly index demo`")

    async with Client(app.state.mcp) as mcp:
        with pytest.raises(ToolError) as tool:
            await mcp.call_tool("get_page", {"uri": uri})
        with pytest.raises(MCPError) as resource:
            await mcp.read_resource(uri)
    assert str(tool.value) == detail
    assert detail in str(resource.value)


async def test_a_search_counts_the_files_it_left_out(core, tmp_path):
    app, client = core
    folder = corpus(tmp_path)
    for name in ("waits.md", "breaks.md"):
        (folder / name).write_text(f"# {name}\n\nA page fault occurs.")
    await indexed(client, "demo", path=str(folder))
    whole = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()
    assert (whole["waiting"], whole["failed"]) == (0, 0)

    of_path = "material_id in (select id from materials where relative_path = ?)"
    with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as c:
        c.execute(f"delete from index_outcomes where {of_path}", ("waits.md",))
        c.execute(
            f"update index_outcomes set status = 'failed', error = 'broken' where {of_path}",
            ("breaks.md",),
        )

    found = (await client.get("/api/subjects/demo/search", params={"q": "page fault"})).json()
    assert (found["waiting"], found["failed"]) == (1, 1)
    assert {h["relative_path"] for h in found["hits"]} == {"Lectures/01-processes.pdf"}
    async with Client(app.state.mcp) as mcp:
        result = await mcp.call_tool("search", {"subject": "demo", "query": "page fault"})
    assert result.structured_content == {"hits": found["hits"], "waiting": 1, "failed": 1}


async def test_no_contract_or_description_mentions_stale(core):
    app, _client = core
    said = [json.dumps(app.openapi())]
    for transport in (app.state.mcp, build_relay(lambda: None)):
        async with Client(transport) as mcp:
            said += [
                json.dumps([t.name, t.description, t.input_schema, t.output_schema])
                for t in await mcp.list_tools()
            ]
    assert [
        m for text in said for m in re.findall(r".{0,60}\bstale\b.{0,60}", text, re.IGNORECASE)
    ] == []
