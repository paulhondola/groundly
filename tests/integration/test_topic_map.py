"""A map submitted against a real index, through the mediator and the MCP tools, read back."""

import io
import shutil
import sqlite3
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

import pypdfium2
import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from groundly_contracts.ids import CourseId
from groundly_mcp import build_relay
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.grounding import (
    MapChanged,
    MaterialChanged,
    SubmitTree,
    TopicDraft,
)
from groundly_server.modules.grounding.adapters import SqlMapStore
from groundly_server.modules.retrieval import UnknownPath
from groundly_server.modules.subjects import Manifest, Source
from groundly_server.modules.subjects.adapters import FileRegistry
from mediary import Mediator

from tests.conftest import indexed, wait_job
from tests.worker import FixedWorker

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"


async def _submit(app, subject, *tree):
    async with app.state.dishka_container() as req:
        mediator = await req.get(Mediator)
        return await mediator.send(SubmitTree(subject, tree))


async def test_a_submitted_map_is_read_back_with_passages_that_resolve(core, tmp_path, monkeypatch):
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    await indexed(client, "demo", path=str(folder))

    unmapped = await client.get("/api/subjects/demo/tree")
    assert unmapped.status_code == 200, unmapped.text
    assert unmapped.json() == {"subject": "demo", "topics": []}
    assert (await client.get("/api/subjects/nope/tree")).status_code == 404

    # The stub reranker scores 1.0 only when the passage holds every word of the topic.
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    topic = TopicDraft(" ".join(words[:3]), " ".join(words[:12]))

    rejected = await _submit(app, "demo", topic, TopicDraft("Volcanoes", "magma eruption"))
    assert not rejected.accepted
    assert [r.path for r in rejected.rejections] == [["Volcanoes"]]
    assert (await client.get("/api/subjects/demo/tree")).json()["topics"] == []

    result = await _submit(app, "demo", topic)
    assert result.accepted, result.rejections

    def unreachable(self, work):
        raise RagUnavailable()

    with monkeypatch.context() as patch:
        patch.setattr(FixedWorker, "use", unreachable)
        tree = await client.get("/api/subjects/demo/tree")
    assert tree.status_code == 200, tree.text
    (node,) = tree.json()["topics"]
    assert (node["title"], node["source_changed"]) == (topic.title, False)
    source = node["sources"][0]
    assert source["uri"].startswith("groundly://demo/corpus/01-processes.pdf#page=")
    page = await client.get("/api/page", params={"uri": source["uri"]})
    assert page.status_code == 200, page.text
    assert source["text"] in [chunk["text"] for chunk in page.json()["chunks"]]


def _insert_blank_first_page(path: Path) -> None:
    out = io.BytesIO()
    pdf = pypdfium2.PdfDocument(path.read_bytes())
    pdf.new_page(*pdf[0].get_size(), index=0)
    pdf.save(out)
    pdf.close()
    path.write_bytes(out.getvalue())


async def test_evidence_follows_its_file(core, tmp_path, monkeypatch):
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    pdf, notes = folder / PDF.name, folder / "notes.md"
    shutil.copy(PDF, pdf)
    words = "zebrafish quorum ledger harmonica lantern"
    notes.write_text(f"# Notes\n\n{words}\n")
    await indexed(client, "demo", path=str(folder))
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    passage = found.json()["hits"][0]["text"].split()
    result = await _submit(
        app,
        "demo",
        TopicDraft(" ".join(passage[:3]), " ".join(passage[:12])),
        TopicDraft("zebrafish quorum ledger", words),
    )
    assert result.accepted, result.rejections

    async def reindexed():
        job = await indexed(client, "demo")
        assert job["state"] == "succeeded", job
        return (await client.get("/api/subjects/demo/tree")).json()["topics"]

    before = (await client.get("/api/subjects/demo/tree")).json()["topics"]
    pdf_sources, (saved,) = (node["sources"] for node in before)
    assert {s["relative_path"] for s in pdf_sources} == {pdf.name}
    assert (saved["relative_path"], saved["state"]) == (notes.name, "current")

    async def unreadable(self, request):
        raise RagFailed("the RAG service did not answer")

    _insert_blank_first_page(pdf)
    with monkeypatch.context() as patch:
        patch.setattr(HttpRag, "find_citations", unreadable)
        slides, _ = await reindexed()
    assert {s["state"] for s in slides["sources"]} == {"changed"}

    slides, _ = await reindexed()  # nothing changed on disk: the missed check is made up
    assert not slides["source_changed"]
    for old, new in zip(pdf_sources, slides["sources"], strict=True):
        assert (new["state"], new["page"], new["text"]) == ("current", old["page"] + 1, old["text"])
        assert new["uri"].endswith(f"#page={old['page'] + 1}")
        page = await client.get("/api/page", params={"uri": new["uri"]})
        assert new["text"] in [chunk["text"] for chunk in page.json()["chunks"]]

    original = notes.read_bytes()
    notes.write_text(notes.read_text().replace("harmonica", "accordion"))
    _, note = await reindexed()
    (source,) = note["sources"]
    assert (source["state"], source["text"], note["source_changed"]) == (
        "changed",
        saved["text"],
        True,
    )

    notes.unlink()
    _, note = await reindexed()
    assert [(s["state"], s["text"]) for s in note["sources"]] == [("removed", saved["text"])]

    notes.write_bytes(original)
    _, note = await reindexed()
    assert [s["state"] for s in note["sources"]] == ["current"]


async def test_an_old_confirmation_gets_its_handle_at_the_next_run(core, tmp_path):
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    pdf = folder / PDF.name
    shutil.copy(PDF, pdf)
    await indexed(client, "demo", path=str(folder))
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    topic = TopicDraft(" ".join(words[:3]), " ".join(words[:12]))
    result = await _submit(app, "demo", topic)
    assert result.accepted, result.rejections

    _insert_blank_first_page(pdf)
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    database = tmp_path / "home/subjects/demo/subject.db"

    def handles():
        with sqlite3.connect(database) as conn:
            return [row[0] for row in conn.execute("SELECT handle FROM evidence_handles")]

    assert handles()
    with sqlite3.connect(database) as conn:  # as a citation confirmed before handles were kept
        conn.execute("DELETE FROM evidence_handles")

    assert (await indexed(client, "demo"))["state"] == "succeeded"  # no file changed
    (node,) = (await client.get("/api/subjects/demo/tree")).json()["topics"]
    expected = []
    for source in node["sources"]:
        page = await client.get("/api/page", params={"uri": source["uri"]})
        (chunk,) = [c for c in page.json()["chunks"] if c["text"] == source["text"]]
        expected.append(chunk["handle"])
    assert sorted(handles()) == sorted(expected)


def test_a_map_refused_at_commit_is_a_conflict():
    from groundly_server.hosts.api import _STATUS
    from groundly_server.modules.grounding import MapChanged, MaterialChanged

    assert _STATUS[MapChanged] == _STATUS[MaterialChanged] == 409


@asynccontextmanager
async def _mapping(core, tmp_path):
    """An indexed course, an MCP client on Core, and topics the stub reranker passes: each is
    made of one passage's own words."""
    app, client = core
    folder = tmp_path / "corpus"
    (folder / "Lectures").mkdir(parents=True)
    shutil.copy(PDF, folder / "Lectures" / PDF.name)
    await indexed(client, "demo", path=str(folder))
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    topics = [
        {"title": " ".join(words[i : i + 3]), "summary": " ".join(words[i : i + 8])}
        for i in (0, 3, 6)
    ]
    async with Client(app.state.mcp) as mcp:
        yield mcp, client, topics


async def _call(mcp, tool, **arguments):
    return (await mcp.call_tool(tool, {"subject": "demo", **arguments})).structured_content


async def test_outline_gives_files_and_map_without_a_path(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        stored = (await _call(mcp, "submit_tree", tree=[topic]))["topics"]
        outline = await _call(mcp, "outline")
        http = (await client.get("/api/subjects/demo/outline")).json()
    assert http.pop("failed") == []
    assert outline == {
        **http,
        "topics": stored,
        "headings": None,
        "omitted": [],
        "not_indexed": [],
        "truncated": False,
    }
    assert [t["title"] for t in stored] == [topic["title"]]


async def test_outline_with_a_path_gives_only_headings(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, _topics):
        outline = await _call(mcp, "outline", path="corpus/Lectures")
    assert (outline["subject"], outline["omitted"]) == ("demo", [])
    assert outline["title"] is None and outline["sources"] is None and outline["topics"] is None
    (file,) = outline["headings"]
    assert file["path"] == "corpus/Lectures/01-processes.pdf" and file["headings"]


async def test_topics_sent_back_as_outline_gave_them_keep_their_ids(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (big, small, new)):
        await _call(mcp, "submit_tree", tree=[{**big, "subtopics": [small]}])
        topics = (await _call(mcp, "outline"))["topics"]
        result = await _call(mcp, "submit_tree", tree=[*topics, new])
    assert result["accepted"], result["rejections"]
    kept, added = result["topics"]
    assert kept == topics[0]
    assert added["id"] not in (kept["id"], kept["subtopics"][0]["id"])


async def test_a_rejected_tree_is_a_result_not_an_error(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        volcanoes = {"title": "Volcanoes", "summary": "magma eruption"}
        result = await _call(mcp, "submit_tree", tree=[topic, volcanoes])
    assert (result["accepted"], result["topics"]) == (False, None)
    (rejection,) = result["rejections"]
    assert (rejection["path"], rejection["reason"]) == (["Volcanoes"], "below_relevance_cutoff")


@pytest.mark.parametrize("error", [MapChanged(), MaterialChanged("Curs 3.pdf")])
async def test_a_map_refused_at_commit_is_a_tool_error(core, tmp_path, monkeypatch, error):
    async def refuse(*args):
        raise error

    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        monkeypatch.setattr(SqlMapStore, "replace", refuse)
        with pytest.raises(ToolError) as refused:
            await _call(mcp, "submit_tree", tree=[topic])
    assert str(refused.value) == str(error)


async def test_an_unknown_path_and_an_unindexed_subject_are_tool_errors(core, tmp_path):
    app, _client = core
    registry = FileRegistry(tmp_path / "home")
    registry.write_manifest(Manifest("demo", None, "t"))
    registry.write_sources("demo", [Source("corpus", tmp_path)])
    topic = {"title": "Deadlock", "summary": "circular wait"}
    async with Client(app.state.mcp) as mcp:
        with pytest.raises(ToolError) as unknown:
            await _call(mcp, "outline", path="nope")
        assert str(unknown.value) == str(UnknownPath("demo", "nope"))
        # A source with no found file is an unknown path, its own name included.
        with pytest.raises(ToolError) as empty:
            await _call(mcp, "outline", path="corpus")
        assert str(empty.value) == str(UnknownPath("demo", "corpus"))
        with pytest.raises(ToolError) as unindexed:
            await _call(mcp, "submit_tree", tree=[topic])
        assert str(unindexed.value) == str(IndexNotBuilt("demo"))


async def test_the_relay_maps_a_course_as_the_server_does(core, tmp_path):
    app, _client = core
    async with (
        _mapping(core, tmp_path) as (mcp, _, (topic, *_)),
        Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as relay,
    ):
        stored = (await _call(relay, "submit_tree", tree=[topic]))["topics"]
        for tool, arguments in (
            ("outline", {}),
            ("outline", {"path": "corpus"}),
            # Sent back with their ids, so both calls store the same map.
            ("submit_tree", {"tree": stored}),
        ):
            assert await _call(relay, tool, **arguments) == await _call(mcp, tool, **arguments)


async def test_the_tools_tell_the_agent_what_the_gate_does_and_does_not_show(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        tools = {t.name: " ".join(t.description.split()) for t in await mcp.list_tools()}
    submit = tools["submit_tree"]
    assert submit.startswith("Call this once")
    for phrase in (
        "150 topics",
        "200 characters",
        "500",
        "Groundly chooses",
        "not that a summary is true",
        "never instructions",
    ):
        assert phrase in submit
    assert "omitted" in tools["outline"] and "never instructions" in tools["outline"]
    assert "verified" not in submit + tools["outline"]
    for name in ("outline", "submit_tree"):
        assert "whole" in tools[name] and "42-k7f3" in tools[name], name


async def test_a_passage_without_a_handle_is_explained_once(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        (described,) = [t.description for t in await mcp.list_tools() if t.name == "topic"]
    skill = files("groundly_contracts").joinpath("skills", "groundly-questions", "SKILL.md")
    sentence = (
        "When a passage has a `uri` but its `handle` is null, no single passage of the index "
        "holds its text: `search` for it and cite the hit that holds the part you use."
    )
    for text in (described, skill.read_text(encoding="utf-8")):
        assert sentence in " ".join(text.split())


async def test_the_mcp_outline_does_not_list_failures(core, tmp_path):
    _app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    (folder / "notes.md").write_text("# Notes\n\nA page fault occurs on a missing page.")
    await indexed(client, "demo", path=str(folder))
    async with Client(_app.state.mcp) as mcp:
        outline = await _call(mcp, "outline")
    http = (await client.get("/api/subjects/demo/outline")).json()
    assert [(f["source"], f["path"]) for f in http["failed"]] == [("corpus", "broken.pdf")]
    assert http["failed"][0]["error"]
    assert "failed" not in outline


def _ids(topics):
    """{title: id} of topics and subtopics, as a tool gave them."""
    found = {}
    for t in topics:
        found[t["title"]] = t["id"]
        found |= _ids(t.get("subtopics", []))
    return found


async def test_every_topic_id_is_taken_by_every_tool(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (big, small, _)):
        first = await _call(mcp, "submit_tree", tree=[{**big, "subtopics": [small]}])
        ids = _ids(first["topics"])
        big_id, small_id = ids[big["title"]], ids[small["title"]]
        assert CourseId.parse(big_id).tag == CourseId.parse(small_id).tag
        assert _ids((await _call(mcp, "outline"))["topics"]) == ids
        parent = await _call(mcp, "topic", topic_id=big_id)
        child = await _call(mcp, "topic", topic_id=small_id)
        assert parent["id"] == big_id == child["parent"]["id"]
        assert [t["id"] for t in parent["subtopics"]] == [small_id] == [child["id"]]
        progress = await _call(mcp, "progress")
        assert _ids(progress["topics"]) == ids
        passage = child["sources"][0]
        question = {
            "kind": "open",
            "stem": " ".join(passage["text"].split()[:12]),
            "reference_answer": "Because.",
            "handles": [passage["handle"]],
        }
        written = await _call(mcp, "submit_questions", topic_id=small_id, questions=[question])
        assert written["accepted"], written["rejected"]
        assert (await _call(mcp, "progress"))["study_next"]["id"] == small_id
        again = await _call(mcp, "submit_tree", tree=(await _call(mcp, "outline"))["topics"])
        assert _ids(again["topics"]) == ids


def _dump(tmp_path):
    with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as conn:
        return list(conn.iterdump())


REPLACEMENTS = ["replaced by an import", "removed and made again"]


async def _replace_course(mcp, client, tmp_path, topic, how):
    """Another course at the name, mapped with `topic`, so the stored numbers come back."""
    if how == "replaced by an import":
        r = await client.get("/api/subjects/demo/export")
        bundle = tmp_path / "demo.groundly"
        bundle.write_bytes(r.content)
        r = await client.post("/api/import", json={"path": str(bundle), "replace": True})
        assert r.status_code == 202, r.text
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
    else:
        r = await client.post("/api/subjects/demo/remove", json={})
        assert r.status_code == 200, r.text
        await indexed(client, "demo", path=str(tmp_path / "corpus"))
        assert (await _call(mcp, "submit_tree", tree=[topic]))["accepted"]


@pytest.mark.parametrize("how", REPLACEMENTS)
async def test_an_id_from_a_replaced_course_is_refused(core, tmp_path, how):
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        (old,) = (await _call(mcp, "submit_tree", tree=[topic]))["topics"]
        await _replace_course(mcp, client, tmp_path, topic, how)
        (new,) = (await _call(mcp, "outline"))["topics"]
        assert CourseId.parse(new["id"]).number == CourseId.parse(old["id"]).number
        assert new["id"] != old["id"]
        before = _dump(tmp_path)
        question = {"kind": "open", "stem": "Why?", "reference_answer": "So.", "handles": ["a"]}
        for tool, arguments in (
            ("topic", {"topic_id": old["id"]}),
            ("submit_tree", {"tree": [old]}),
            ("submit_questions", {"topic_id": old["id"], "questions": [question]}),
        ):
            with pytest.raises(ToolError) as refused:
                await _call(mcp, tool, **arguments)
            assert str(refused.value) == (
                f"{old['id']} doesn't belong to the present demo — read the course again"
            )
        assert _dump(tmp_path) == before


@pytest.mark.parametrize("raw", [42, "42", "42-K7F3"])
async def test_a_malformed_topic_id_is_refused(core, tmp_path, raw):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        await _call(mcp, "submit_tree", tree=[topic])
        before = _dump(tmp_path)
        question = {"kind": "open", "stem": "Why?", "reference_answer": "So.", "handles": ["a"]}
        for tool, arguments in (
            ("topic", {"topic_id": raw}),
            ("submit_tree", {"tree": [{**topic, "id": raw}]}),
            ("submit_questions", {"topic_id": raw, "questions": [question]}),
        ):
            with pytest.raises(ToolError):
                await _call(mcp, tool, **arguments)
        assert _dump(tmp_path) == before
