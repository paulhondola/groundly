"""A request names an index: Core takes RAG's offered presets and builds and reads the named one."""

import asyncio
import json
import shutil
import sqlite3
import sys
import zipfile
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from groundly_cli import index_help
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.models.store import ModelStore
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.infra.workers import RagStartFailed, RagUnavailable
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.settings import Settings

from tests.conftest import indexed, running, wait_job
from tests.ids import own_topic
from tests.integration.test_import_http import _export, _hits, _imported, _post, _transfers, _tree
from tests.presets import (
    BY_LINE,
    MARK,
    THROWAWAY,
    THROWAWAY_MODEL,
    THROWAWAY_PRESET,
    write_pdf,
)
from tests.server.bundles import sound_bundle
from tests.worker import FixedWorker, no_agents

# The stub reranker scores 1.0 only when one passage, here one line, holds every word asked for.
LINES = (
    "zebrafish quorum ledger harmonica lantern drifts across the harbour at dusk",
    "a page fault occurs when the missing page is not resident in memory",
)
# The passages of `course()` in each index: by line, or the whole short file in one window.
PASSAGES = {"by-line": ["Notes", *LINES], "fixed": ["\n".join(["Notes", *LINES])]}
BUILT_WITH = {
    "by-line": {"chunker": "lines", "version": 1, "settings": {}, "engine": "docling"},
    "fixed": {
        "chunker": "fixed",
        "version": 1,
        "settings": {"size": 512, "overlap": 64},
        "engine": "docling",
    },
}
both = pytest.mark.parametrize("index", ["by-line", "fixed"])


def _holding(index, line) -> str:
    return next(passage for passage in PASSAGES[index] if line in passage)


class Recorder(HashEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.encoded: list[list[str]] = []

    def encode(self, texts):
        self.encoded.append(list(texts))
        return super().encode(texts)


class GatedRag(httpx.AsyncBaseTransport):
    """The RAG app, with every /index run held until `gate` is set, and failing while `broken`."""

    def __init__(self, app, gate: asyncio.Event) -> None:
        self._inner = httpx.ASGITransport(app)
        self._gate = gate
        self.entered = asyncio.Event()  # an /index request has arrived
        self.broken = False
        self.cancelled = False  # answer as a run that a cancel stopped before its first file

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index":
            self.entered.set()
            await self._gate.wait()
            if self.broken:
                return httpx.Response(500, json={"detail": "the disk gave out"})
            if self.cancelled:
                return httpx.Response(200, content=b'{"done": true, "cancelled": true}\n')
        return await self._inner.handle_async_request(request)


app_transport: list[GatedRag] = []


@pytest.fixture
async def presets_core(tmp_path, cached_models):
    embedder, gate = Recorder(), asyncio.Event()
    gate.set()
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=embedder,
        reranker=OverlapReranker(),
        extra_presets=[BY_LINE],
    )
    transport = GatedRag(rag_app, gate)
    app_transport.append(transport)
    rag_client = httpx.AsyncClient(
        transport=transport,
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    worker = FixedWorker(rag_client)
    app = build_app(Settings(home=tmp_path / "home", port=8765), worker, *no_agents())
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        try:
            yield app, client, embedder, gate, transport.entered
        finally:
            gate.set()


def course(tmp_path, name="notes"):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "notes.md").write_text("# Notes\n\n" + "\n".join(LINES) + "\n")
    return folder


async def nothing_was_made(client, tmp_path) -> None:
    assert not (tmp_path / "home" / "subjects").exists()
    assert (await client.get("/api/jobs")).json()["jobs"] == []


async def test_a_third_chunker_is_built_and_searched_through_core(presets_core, tmp_path):
    _app, client, embedder, _gate, _entered = presets_core
    job = await indexed(client, "demo", path=str(course(tmp_path)), index="by-line")
    assert job["state"] == "succeeded", job
    assert [(i["relative_path"], i["status"]) for i in job["items"]] == [("notes.md", "indexed")]
    assert job["files"] == {"read": 1, "failed": 0}
    found = await client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
    hit = found.json()["hits"][0]
    assert hit["text"] == LINES[1]
    assert ["Notes", *LINES] in embedder.encoded  # the call made while splitting

    # Build the third chunker beside `default` and switch to it.
    other = await indexed(client, "other", path=str(course(tmp_path, "other")))
    assert other["state"] == "succeeded", other
    second = await indexed(client, "other", index="by-line")
    assert second["state"] == "succeeded", second
    switched = await client.post("/api/subjects/other/indexes/by-line/use", json={})
    assert switched.status_code == 200 and switched.json()["active"] is True
    after = await client.get("/api/subjects/other/search", params={"q": "page fault resident"})
    assert after.json()["hits"][0]["text"] == LINES[1]


async def test_a_third_engine_is_built_and_searched_through_core(tmp_path, cached_models):
    repository = Path(__file__).parents[2]
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=[sys.executable, str(repository / "tests/rag/engine_worker.py")],
        extra_presets=[THROWAWAY_PRESET],
        extra_engines=[THROWAWAY],
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
    )
    folder = tmp_path / "slides"
    folder.mkdir()
    write_pdf(folder / "ok.pdf", [MARK])
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        job = await indexed(client, "demo", path=str(folder), index="throwaway")
        assert job["state"] == "succeeded", job
        found = await client.get("/api/subjects/demo/search", params={"q": "throwaway"})
        [hit] = found.json()["hits"]
        assert (hit["text"], hit["uri"].endswith("ok.pdf#page=1")) == ("throwaway alpha", True)

    # Adding an engine changes nothing outside RAG.
    # Only the help of `--index` names an engine.
    named = Path(index_help.__file__)
    for part in ("apps", "packages", "services/bridge", "services/sandbox"):
        for path in (repository / part).rglob("*.py"):
            if path == named:
                continue
            text = path.read_text(encoding="utf-8").casefold()
            assert not any(n in text for n in ("throwaway", "granite", "mineru")), path


@pytest.mark.parametrize("asked", ["nope", "../x", "fixed size", ""])
async def test_an_unoffered_name_is_refused_before_anything_changes(presets_core, tmp_path, asked):
    _app, client, _embedder, _gate, _entered = presets_core
    body = {"path": str(course(tmp_path)), "index": asked}
    r = await client.post("/api/subjects/demo/index", json=body)
    assert r.status_code == 422, r.text
    assert (
        r.json()["detail"]
        == f"there is no index `{asked}` — use one of: default, fixed, mineru, by-line"
    )
    await nothing_was_made(client, tmp_path)


@pytest.mark.parametrize("start_failed", [False, True])
async def test_a_rag_that_cannot_start_refuses_a_named_index(
    presets_core, tmp_path, monkeypatch, start_failed
):
    _app, client, _embedder, _gate, _entered = presets_core
    cause = RagUnavailable()
    if start_failed:
        cause = RagStartFailed("the port is taken", tmp_path / "rag.log")

    def unavailable(self, work):
        raise cause

    monkeypatch.setattr(FixedWorker, "use", unavailable)
    body = {"path": str(course(tmp_path)), "index": "by-line"}
    r = await client.post("/api/subjects/demo/index", json=body)
    assert (r.status_code, r.json()["detail"]) == (503, str(cause))
    await nothing_was_made(client, tmp_path)


async def test_a_leftover_folder_keeps_its_refusal(presets_core, tmp_path):
    _app, client, _embedder, _gate, _entered = presets_core
    folder = str(course(tmp_path))
    assert (await indexed(client, "demo", path=folder))["state"] == "succeeded"
    (tmp_path / "home" / "subjects" / "demo" / "manifest.json").unlink()
    body = {"path": folder, "index": "by-line"}  # its subject.db names another index
    r = await client.post("/api/subjects/demo/index", json=body)
    assert r.status_code == 409, r.text
    assert "by-line" not in r.json()["detail"] and "second" not in r.json()["detail"]


async def test_a_plain_request_starts_no_service(presets_core, tmp_path, monkeypatch):
    _app, client, _embedder, gate, entered = presets_core
    folder = str(course(tmp_path))
    gate.clear()  # an earlier job holds the lane
    await client.post("/api/subjects/first/index", json={"path": folder})
    await asyncio.wait_for(entered.wait(), 60)  # it has made every call it makes before /index
    used, use = [], FixedWorker.use

    def recording(self, work):
        used.append(work)
        return use(self, work)

    monkeypatch.setattr(FixedWorker, "use", recording)
    r = await client.post("/api/subjects/demo/index", json={"path": folder})
    assert r.status_code == 202 and used == []
    named = await client.post("/api/subjects/demo/index", json={"index": "default"})
    assert named.status_code == 202 and used  # naming one does ask RAG
    gate.set()
    await wait_job(client, r.json()["id"])


def _topic(line: str) -> dict:
    words = line.split()
    return {"title": " ".join(words[:3]), "summary": " ".join(words[:10])}


async def _call(mcp, name, **args):
    return (await mcp.call_tool(name, {"subject": "demo", **args})).structured_content


@both
async def test_a_course_with_another_index_answers_everywhere(presets_core, tmp_path, index):
    app, client, _embedder, _gate, _entered = presets_core
    job = await indexed(client, "demo", path=str(course(tmp_path)), index=index)
    assert job["state"] == "succeeded", job

    found = await client.get("/api/subjects/demo/search", params={"q": "zebrafish quorum"})
    hit = found.json()["hits"][0]
    assert hit["text"] == _holding(index, LINES[0])
    page = await client.get("/api/page", params={"uri": hit["uri"]})
    assert [c["text"] for c in page.json()["chunks"]] == PASSAGES[index]
    outline = await client.get("/api/subjects/demo/outline")
    assert outline.status_code == 200 and "notes.md" in outline.text

    async with Client(app.state.mcp) as mcp:
        assert (await _call(mcp, "search", query="zebrafish quorum"))["hits"]
        assert await mcp.call_tool("get_page", {"uri": hit["uri"]})
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        read = await _call(mcp, "topic", topic_id=topic_id)
        passage = read["sources"][0]
        assert passage["text"] == _holding(index, LINES[0])
        question = {
            "kind": "open",
            "stem": " ".join(LINES[0].split()[:10]),
            "reference_answer": "at dusk",
            "handles": [passage["handle"]],
        }
        written = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[question])
        assert written["rejected"] == [] and len(written["accepted"]) == 1, written
        (node,) = (await _call(mcp, "outline"))["topics"]
        assert node["question_count"] == 1

    tree = (await client.get("/api/subjects/demo/tree")).json()
    assert [s["state"] for s in tree["topics"][0]["sources"]] == ["current"]
    with sqlite3.connect(tmp_path / "home" / "subjects" / "demo" / "subject.db") as c:
        assert c.execute("SELECT DISTINCT representation FROM evidence").fetchall() == [(index,)]
        assert c.execute("SELECT name, active FROM indexes").fetchall() == [(index, 1)]


async def _listed(client, subject):
    r = await client.get(f"/api/subjects/{subject}/indexes")
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def test_indexes_lists_without_a_service(presets_core, tmp_path, monkeypatch):
    _app, client, _embedder, _gate, _entered = presets_core
    folder = course(tmp_path)
    for name in ("broken.md", "later.md"):
        (folder / name).write_text(f"# {name}\n\nquorum ledger harmonica\n")
    job = await indexed(client, "demo", path=str(folder), index="by-line")
    assert job["state"] == "succeeded", job
    home = tmp_path / "home"
    with sqlite3.connect(home / "subjects" / "demo" / "subject.db") as c:
        of = "material_id IN (SELECT id FROM materials WHERE relative_path = ?)"
        c.execute(f"UPDATE index_outcomes SET status = 'failed' WHERE {of}", ("broken.md",))
        c.execute(f"DELETE FROM index_outcomes WHERE {of}", ("later.md",))
    search = (await client.get("/api/subjects/demo/search", params={"q": "page fault"})).json()

    def refused(self, work):
        raise AssertionError("listing indexes used a service")

    monkeypatch.setattr(FixedWorker, "use", refused)
    (found,) = await _listed(client, "demo")
    assert found == {
        "name": "by-line",
        "title": "By line",
        "active": True,
        "searchable": 1,
        "waiting": 1,
        "failed": 1,
    }
    assert (found["waiting"], found["failed"]) == (search["waiting"], search["failed"])

    registry = FileRegistry(home)
    registry.write_manifest(Manifest("bare", None, "t"))  # listed, without a subject.db
    assert await _listed(client, "bare") == []
    assert not (home / "subjects" / "bare" / "subject.db").exists()
    assert await _listed(client, "nobody") == []
    assert not (home / "subjects" / "nobody").exists()
    (home / "subjects" / "demo" / "manifest.json").unlink()  # not listed, its subject.db stays
    assert await _listed(client, "demo") == []

    r = await client.get("/api/subjects/a%20b/indexes")
    assert r.status_code == 422 and "invalid subject name" in r.json()["detail"], r.text


def _indexes(tmp_path, subject) -> list[tuple]:
    path = tmp_path / "home" / "subjects" / subject / "subject.db"
    if not path.exists():
        return []
    with sqlite3.connect(path) as c:
        return c.execute("SELECT name, active FROM indexes").fetchall()


async def _mapped_course(app, client, tmp_path, index="by-line") -> int:
    """`demo`, built with `index`, with one topic and one question; the topic's id."""
    job = await indexed(client, "demo", path=str(course(tmp_path)), index=index)
    assert job["state"] == "succeeded", job
    async with Client(app.state.mcp) as mcp:
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        written = await _call(
            mcp,
            "submit_questions",
            topic_id=topic_id,
            questions=[await _question(mcp, topic_id, LINES[0], 10)],
        )
        assert written["rejected"] == [], written
    return topic_id


async def _question(mcp, topic_id, line, words, subject="demo") -> dict:
    read = await mcp.call_tool("topic", {"subject": subject, "topic_id": topic_id})
    return {
        "kind": "open",
        "stem": " ".join(line.split()[:words]),
        "reference_answer": "at dusk",
        "handles": [read.structured_content["sources"][0]["handle"]],
    }


@both
@pytest.mark.parametrize("replaced", [None, "default"])
async def test_a_course_with_another_index_round_trips(presets_core, tmp_path, replaced, index):
    app, client, _embedder, _gate, _entered = presets_core
    topic_id = await _mapped_course(app, client, tmp_path, index)
    body = {"name": "copy"}
    if replaced:
        old = await indexed(client, "copy", path=str(course(tmp_path, "old")))
        assert old["state"] == "succeeded", old
        assert _indexes(tmp_path, "copy") == [("default", 1)]
        body["replace"] = True

    job = await _imported(client, await _export(client, tmp_path), **body)

    assert job["state"] == "succeeded", job
    assert _indexes(tmp_path, "copy") == [(index, 1)]
    assert await _hits(client, "copy") == await _hits(client, "demo")
    (node,) = (await _tree(client, "copy"))["topics"]
    assert [s["state"] for s in node["sources"]] == ["current"]
    with sqlite3.connect(tmp_path / "home/subjects/copy/subject.db") as c:
        assert c.execute("SELECT DISTINCT representation FROM evidence").fetchall() == [(index,)]
    async with Client(app.state.mcp) as mcp:

        async def call(name, **args):
            return (await mcp.call_tool(name, {"subject": "copy", **args})).structured_content

        topic_id = await own_topic(mcp, "copy")
        written = await call(
            "submit_questions",
            topic_id=topic_id,
            questions=[await _question(mcp, topic_id, LINES[0], 11, "copy")],
        )
        assert written["rejected"] == [] and len(written["accepted"]) == 1, written
        remapped = await call("submit_tree", tree=[{**_topic(LINES[0]), "id": topic_id}])
        assert remapped["accepted"], remapped


@both
async def test_indexing_after_an_import_without_materials_keeps_answering(
    presets_core, tmp_path, index
):
    app, client, _embedder, _gate, _entered = presets_core
    await _mapped_course(app, client, tmp_path, index)
    path = await _export(client, tmp_path, parts="index,map")
    assert (await _imported(client, path, name="copy"))["state"] == "succeeded"
    manifest = tmp_path / "home/subjects/copy/representations" / index / "manifest.json"
    assert json.loads(manifest.read_text())["built_with"] == BUILT_WITH[index]
    before = await _hits(client, "copy")

    job = await indexed(client, "copy")

    assert job["state"] == "succeeded", job
    assert await _hits(client, "copy") == before != []


@pytest.mark.parametrize("order", ["queued", "cancelled", "failed"])
async def test_imports_between_requests_leave_one_index(presets_core, tmp_path, order):
    _app, client, _embedder, gate, entered = presets_core
    await indexed(client, "demo", path=str(course(tmp_path)), index="by-line")
    bundle = await _export(client, tmp_path)
    target = {"path": str(course(tmp_path, "target"))}
    rag = app_transport[-1]

    gate.clear()
    entered.clear()
    if order == "cancelled":  # held behind another subject's job, so it never starts
        held = await client.post("/api/subjects/other/index", json=target)
        await asyncio.wait_for(entered.wait(), 60)
    asked = await client.post("/api/subjects/target/index", json={**target, "index": "default"})
    assert asked.status_code == 202, asked.text
    job_id = asked.json()["id"]
    if order == "cancelled":
        refused = await _post(client, bundle, name="target", replace=True)
        assert refused.status_code == 409, refused.text  # the job is queued
        assert (await client.post(f"/api/jobs/{job_id}/cancel", json={})).status_code < 300
    else:
        await asyncio.wait_for(entered.wait(), 60)
        refused = await _post(client, bundle, name="target", replace=True)
        assert refused.status_code == 409, refused.text  # the job is unfinished
    assert len(_indexes(tmp_path, "target")) <= 1
    rag.broken = order == "failed"
    gate.set()
    ended = await wait_job(client, job_id)
    rag.broken = False
    assert ended["state"] == {"queued": "succeeded"}.get(order, order), ended
    if order == "cancelled":
        await wait_job(client, held.json()["id"])
    assert len(_indexes(tmp_path, "target")) <= 1

    job = await _imported(client, bundle, name="target", replace=True)
    assert job["state"] == "succeeded", job
    assert _indexes(tmp_path, "target") == [("by-line", 1)]

    if order != "queued":
        r = await client.post(f"/api/jobs/{job_id}/retry", json={})
        assert r.status_code == 200, r.text
        await wait_job(client, r.json()["id"])
    r = await client.post("/api/subjects/target/index", json={"index": "default"})
    assert r.status_code == 202, r.text
    assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
    assert sorted(_indexes(tmp_path, "target")) == [("by-line", 1), ("default", 0)]
    assert (await indexed(client, "target"))["state"] == "succeeded"
    assert sorted(_indexes(tmp_path, "target")) == [("by-line", 1), ("default", 0)]


@both
async def test_a_bundle_without_the_index_part_can_be_built_with_a_name(
    presets_core, tmp_path, index
):
    _app, client, _embedder, _gate, _entered = presets_core
    await indexed(client, "demo", path=str(course(tmp_path)), index=index)
    path = await _export(client, tmp_path, parts="materials")
    assert (await _imported(client, path, name="copy"))["state"] == "succeeded"
    assert await _listed(client, "copy") == []

    job = await indexed(client, "copy", index=index)

    assert job["state"] == "succeeded", job
    assert _indexes(tmp_path, "copy") == [(index, 1)]


async def test_an_index_whose_preset_is_no_longer_offered_still_exports(
    presets_core, tmp_path, cached_models
):
    _app, client, _embedder, _gate, _entered = presets_core
    await indexed(client, "demo", path=str(course(tmp_path)), index="by-line")
    without = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    app_transport[-1]._inner = httpx.ASGITransport(without)

    path = await _export(client, tmp_path)

    with zipfile.ZipFile(path) as bundle:
        assert json.loads(bundle.read("bundle.json"))["representation"] == "by-line"


@pytest.mark.parametrize("replaced", [False, True])
async def test_an_import_of_an_unoffered_preset_places_nothing(core, tmp_path, replaced):
    _app, client = core  # its RAG offers `default` only
    subject = tmp_path / "home/subjects/apd"
    before = None
    if replaced:
        assert (await indexed(client, "apd", path=str(course(tmp_path))))["state"] == "succeeded"
        before = {p: p.read_bytes() for p in subject.rglob("*.json*")}
    path = sound_bundle(tmp_path, representation="by-line")

    job = await _imported(client, path, replace=replaced)

    assert job["state"] == "failed", job
    assert job["error"] == "the preset `by-line` isn't offered — use one of: default, fixed, mineru"
    if replaced:
        assert {p: p.read_bytes() for p in subject.rglob("*.json*")} == before
        assert _indexes(tmp_path, "apd") == [("default", 1)]
    else:
        assert not subject.exists()
    assert _transfers(tmp_path) == []


async def test_fixed_then_a_plain_run_builds_only_fixed(presets_core, tmp_path):
    _app, client, _embedder, gate, _entered = presets_core
    folder = str(course(tmp_path))
    gate.clear()
    asked = [
        await client.post("/api/subjects/demo/index", json=body)
        for body in ({"path": folder, "index": "fixed"}, {"path": folder})
    ]
    assert [r.status_code for r in asked] == [202, 202], [r.text for r in asked]
    gate.set()
    for r in asked:
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"

    assert (await indexed(client, "demo"))["state"] == "succeeded"  # "read the folder again"

    assert _indexes(tmp_path, "demo") == [("fixed", 1)]
    built = tmp_path / "home/subjects/demo/representations"
    assert [p.name for p in built.iterdir()] == ["fixed"]


@pytest.mark.parametrize(
    ("scanned", "asked", "built"),
    [
        (True, {}, "fixed"),
        (True, {"index": "default"}, "default"),
        (False, {}, "default"),
    ],
)
async def test_a_first_job_cancelled_before_a_file_leaves_the_choice_open(
    presets_core, tmp_path, scanned, asked, built
):
    _app, client, _embedder, gate, entered = presets_core
    folder = str(course(tmp_path))
    rag = app_transport[-1]
    gate.clear()
    if not scanned:  # held behind another subject's job, so it never starts
        held = await client.post("/api/subjects/other/index", json={"path": folder})
        await asyncio.wait_for(entered.wait(), 60)
    first = await client.post("/api/subjects/demo/index", json={"path": folder, "index": "fixed"})
    assert first.status_code == 202, first.text
    job_id = first.json()["id"]
    if scanned:
        await asyncio.wait_for(entered.wait(), 60)  # the scan is recorded before /index
        rag.cancelled = True
    assert (await client.post(f"/api/jobs/{job_id}/cancel", json={})).status_code < 300
    gate.set()
    assert (await wait_job(client, job_id))["state"] == "cancelled"
    rag.cancelled = False
    if not scanned:
        await wait_job(client, held.json()["id"])
    assert _indexes(tmp_path, "demo") == ([("fixed", 0)] if scanned else [])

    job = await indexed(client, "demo", **asked)

    assert job["state"] == "succeeded", job
    assert _indexes(tmp_path, "demo") == [(built, 1)]


async def _cancel_during_the_scan(client, monkeypatch, subject, **body) -> dict:
    """Asks for an index run and cancels it while Core is still planning its scan."""
    rag = app_transport[-1]
    send = rag.handle_async_request
    planning, go = asyncio.Event(), asyncio.Event()

    async def held(request):
        if request.url.path == "/indexed":
            planning.set()
            await go.wait()
        return await send(request)

    with monkeypatch.context() as patched:
        patched.setattr(rag, "handle_async_request", held)
        asked = await client.post(f"/api/subjects/{subject}/index", json=body)
        assert asked.status_code == 202, asked.text
        await asyncio.wait_for(planning.wait(), 60)
        await client.post(f"/api/jobs/{asked.json()['id']}/cancel", json={})
        go.set()
        job = await wait_job(client, asked.json()["id"])
    assert job["state"] == "cancelled", job
    return job


async def test_a_first_job_cancelled_during_its_scan_records_no_index(
    presets_core, tmp_path, monkeypatch
):
    _app, client, *_ = presets_core

    await _cancel_during_the_scan(
        client, monkeypatch, "demo", path=str(course(tmp_path)), index="fixed"
    )

    assert _indexes(tmp_path, "demo") == []
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    assert _indexes(tmp_path, "demo") == [("default", 1)]


async def test_a_cancel_during_the_scan_still_records_it_for_the_courses_index(
    presets_core, tmp_path, monkeypatch
):
    _app, client, *_ = presets_core
    folder = course(tmp_path)
    await indexed(client, "demo", path=str(folder), index="fixed")
    (folder / "more.md").write_text("more\n")

    await _cancel_during_the_scan(client, monkeypatch, "demo")

    listed = (await client.get("/api/subjects/demo/indexes")).json()["items"]
    assert [(i["name"], i["searchable"], i["waiting"]) for i in listed] == [("fixed", 1, 1)]


async def test_a_cancel_during_another_indexs_scan_keeps_the_recorded_one(
    presets_core, tmp_path, monkeypatch
):
    _app, client, _embedder, gate, entered = presets_core
    rag = app_transport[-1]
    gate.clear()
    first = await client.post(
        "/api/subjects/demo/index", json={"path": str(course(tmp_path)), "index": "fixed"}
    )
    await asyncio.wait_for(entered.wait(), 60)  # recorded, and no file read yet
    rag.cancelled = True
    await client.post(f"/api/jobs/{first.json()['id']}/cancel", json={})
    gate.set()
    await wait_job(client, first.json()["id"])
    rag.cancelled = False
    assert _indexes(tmp_path, "demo") == [("fixed", 0)]

    await _cancel_during_the_scan(client, monkeypatch, "demo", index="default")

    assert _indexes(tmp_path, "demo") == [("fixed", 0)]


async def test_switch_and_delete_indexes_over_http(presets_core, tmp_path):
    _app, client, *_ = presets_core
    folder = course(tmp_path)
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"

    # Switch to by-line over HTTP.
    switched = await client.post("/api/subjects/demo/indexes/by-line/use", json={})
    assert switched.status_code == 200, switched.text
    assert switched.json() == {
        "name": "by-line",
        "title": "By line",
        "active": True,
        "searchable": 1,
        "waiting": 0,
        "failed": 0,
    }
    before_refusals = (await client.get("/api/subjects/demo/indexes")).json()
    assert [(i["name"], i["active"]) for i in before_refusals["items"]] == [
        ("by-line", True),
        ("default", False),
    ]

    # 404 for unknown course or unknown index.
    for path in (
        "/api/subjects/missing/indexes/default/use",
        "/api/subjects/missing/indexes/default/delete",
        "/api/subjects/demo/indexes/nope/use",
        "/api/subjects/demo/indexes/nope/delete",
    ):
        r = await client.post(path, json={})
        assert r.status_code == 404, (path, r.status_code, r.text)
        assert (await client.get("/api/subjects/demo/indexes")).json() == before_refusals

    # 409 for deleting the active index.
    active_del = await client.post("/api/subjects/demo/indexes/by-line/delete", json={})
    assert active_del.status_code == 409
    assert "By line is active" in active_del.json()["detail"]
    assert (await client.get("/api/subjects/demo/indexes")).json() == before_refusals

    # 409 for switching to an index that RAG cannot search (IndexNotSearchable).
    default_db = tmp_path / "home/subjects/demo/representations/default/index.db"
    saved_bytes = default_db.read_bytes()
    default_db.unlink()
    unsearchable = await client.post("/api/subjects/demo/indexes/default/use", json={})
    assert unsearchable.status_code == 409
    assert "groundly index demo --index default" in unsearchable.json()["detail"]
    assert (await client.get("/api/subjects/demo/indexes")).json() == before_refusals
    default_db.write_bytes(saved_bytes)

    # 409 for switching to an index with nothing searchable (NothingSearchable).
    (folder / "notes.md").write_text("# Notes\n\nEdited so default has nothing searchable.\n")
    assert (await indexed(client, "demo"))["state"] == "succeeded"  # updates active by-line
    after_edit = (await client.get("/api/subjects/demo/indexes")).json()
    nothing = await client.post("/api/subjects/demo/indexes/default/use", json={})
    assert nothing.status_code == 409
    assert "has no file that can be searched" in nothing.json()["detail"]
    assert (await client.get("/api/subjects/demo/indexes")).json() == after_edit

    # Delete default over HTTP.
    deleted = await client.post("/api/subjects/demo/indexes/default/delete", json={})
    assert deleted.status_code == 200, deleted.text
    assert [i["name"] for i in deleted.json()["items"]] == ["by-line"]
    assert not (tmp_path / "home/subjects/demo/representations/default").exists()
    assert (await client.get("/api/subjects/demo/indexes")).json() == deleted.json()


class Removes(httpx.AsyncBaseTransport):
    """The RAG app; while `folder` is set, it is removed as an /index request arrives
    (and replaced with a symlink to `symlink_to`, when set)."""

    def __init__(self, app) -> None:
        self._inner = httpx.ASGITransport(app)
        self.folder: Path | None = None
        self.symlink_to: Path | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index" and self.folder is not None:
            shutil.rmtree(self.folder)
            if self.symlink_to is not None:
                self.folder.symlink_to(self.symlink_to)
        return await self._inner.handle_async_request(request)


NOT_INSTALLED = "Throwaway's model isn't installed — run `groundly models install throwaway`"


@asynccontextmanager
async def optional_model_core(tmp_path, *, offered=True, fetches=()):
    """Core over a RAG whose throwaway engine needs an optional model, installed by hand. Yields
    the app, its client, the engine's causes, the model's folder and the transport."""
    repository = Path(__file__).parents[2]
    models = tmp_path / "models"
    stub = [sys.executable, str(repository / "tests/rag/stub_fetcher.py")]
    store = ModelStore(models, {"throwaway": THROWAWAY_MODEL}, stub)
    folder = models / "throwaway" / THROWAWAY_MODEL.folder
    folder.mkdir(parents=True)
    causes: list[str] = []
    engine = replace(THROWAWAY, model="throwaway", cannot_run=lambda: next(iter(causes), None))
    rag_app = create_rag(
        models=store,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=[sys.executable, str(repository / "tests/rag/engine_worker.py")],
        extra_presets=[replace(THROWAWAY_PRESET, offered=offered)],
        extra_engines=[engine],
        all_presets=not offered,
    )
    transport = Removes(rag_app)
    rag_client = httpx.AsyncClient(
        transport=transport, base_url="http://rag", headers={"Authorization": "Bearer t"}
    )
    app = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield app, client, causes, folder, transport
    calls = (models / "calls").glob("*.json")
    assert [json.loads(call.read_text())["name"] for call in calls] == list(fetches)


def _state(tmp_path) -> tuple:
    """What a refused job must leave as it was: the scans, the map, the questions, the index."""
    subject = tmp_path / "home" / "subjects" / "demo"
    tables = ("materials", "index_outcomes", "indexes", "topics", "questions")
    with sqlite3.connect(subject / "subject.db") as c:
        rows = [c.execute(f"SELECT * FROM {table}").fetchall() for table in tables]
    index = subject / "representations" / "throwaway"
    return rows, {p.name: p.read_bytes() for p in index.iterdir() if p.is_file()}


@pytest.mark.parametrize("platform", ["Throwaway needs another computer", None])
async def test_a_job_is_refused_before_anything_changes(tmp_path, platform):
    async with optional_model_core(tmp_path) as (app, client, causes, model, _transport):
        await _mapped_course(app, client, tmp_path, "throwaway")
        (tmp_path / "notes" / "added.md").write_text("# Added\n\nA file no scan has seen.\n")
        before = _state(tmp_path)
        shutil.rmtree(model)
        causes[:] = [platform] if platform else []

        job = await indexed(client, "demo", index="throwaway")

        assert job["state"] == "failed", job
        assert job["error"] == (platform or NOT_INSTALLED)
        assert _state(tmp_path) == before


async def test_everything_but_a_job_works_without_the_engine(tmp_path):
    async with optional_model_core(tmp_path) as (app, client, causes, model, _transport):
        topic_id = await _mapped_course(app, client, tmp_path, "throwaway")
        shutil.rmtree(model)
        causes.append("Throwaway needs another computer")

        found = await client.get("/api/subjects/demo/search", params={"q": "zebrafish quorum"})
        hit = found.json()["hits"][0]
        assert (await client.get("/api/page", params={"uri": hit["uri"]})).status_code == 200
        async with Client(app.state.mcp) as mcp:
            remapped = await _call(mcp, "submit_tree", tree=[{**_topic(LINES[0]), "id": topic_id}])
            assert remapped["accepted"], remapped
            question = await _question(mcp, topic_id, LINES[0], 11)
            written = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[question])
            assert written["rejected"] == [] and len(written["accepted"]) == 1, written
        assert (await _export(client, tmp_path)).stat().st_size > 0


async def test_a_model_removed_after_the_check_names_the_command(tmp_path):
    async with optional_model_core(tmp_path) as (_app, client, _causes, model, transport):
        transport.folder = model
        job = await indexed(client, "demo", path=str(course(tmp_path)), index="throwaway")
        assert job["state"] == "failed", job
        assert job["error"] == NOT_INSTALLED


async def test_an_unoffered_engines_missing_model_names_no_command(tmp_path):
    async with optional_model_core(tmp_path, offered=False) as (
        _app,
        client,
        _causes,
        model,
        _transport,
    ):
        shutil.rmtree(model)
        job = await indexed(client, "demo", path=str(course(tmp_path)), index="throwaway")
        assert job["error"] == "Throwaway's model isn't installed", job


async def test_a_job_works_after_the_named_install(tmp_path):
    async with optional_model_core(tmp_path, fetches=["throwaway"]) as (
        app,
        client,
        _causes,
        model,
        _transport,
    ):
        await _mapped_course(app, client, tmp_path, "throwaway")
        (tmp_path / "notes" / "added.md").write_text("# Added\n\nA file no scan has seen.\n")
        before = _state(tmp_path)
        shutil.rmtree(model)

        job = await indexed(client, "demo", index="throwaway")
        assert (job["state"], job["error"]) == ("failed", NOT_INSTALLED), job
        assert _state(tmp_path) == before

        installed = await client.post("/api/models/install", json={"name": "throwaway"})
        assert installed.status_code == 200, installed.text
        job = await indexed(client, "demo", index="throwaway")
        assert job["state"] == "succeeded", job


@pytest.mark.parametrize("after_check", [False, True], ids=["on_indexed", "on_index"])
async def test_a_symlinked_model_redacts_its_path(tmp_path, after_check):
    async with optional_model_core(tmp_path) as (_app, client, _causes, model, transport):
        sibling = tmp_path / "sibling"
        sibling.mkdir()
        if after_check:
            transport.folder = model
            transport.symlink_to = sibling
        else:
            shutil.rmtree(model)
            model.symlink_to(sibling)
        job = await indexed(client, "demo", path=str(course(tmp_path)), index="throwaway")
        assert job["state"] == "failed", job
        assert job["error"] == "Throwaway's model couldn't be loaded"
        assert str(tmp_path) not in job["error"]
