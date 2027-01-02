"""The presets an index is built from, and what an index records of the one that built it."""

import hashlib
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

import groundly_rag.__main__ as rag_main
import httpx
import pytest
from groundly_contracts import rag as contracts
from groundly_rag.app import create_app
from groundly_rag.chunking import FixedChunker, SemanticChunker, StructuralChunker
from groundly_rag.embedder import HashEmbedder
from groundly_rag.pipeline import OfflineTokenizer
from groundly_rag.presets import PRESETS, UNRECORDED, BuiltWith, recorded, same
from groundly_rag.reranker import OverlapReranker
from pydantic import ValidationError

from tests.presets import BY_LINE, StubDefault

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
NOTES = "round robin gives a time quantum\na deadlock needs circular wait"
DEFAULT = BuiltWith("structural", 1, {"size": 512, "overlap": 64})
FIXED = BuiltWith("fixed", 1, {"size": 512, "overlap": 64})


def _app(home, **kwargs):
    return create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        **kwargs,
    )


def _client(home, **kwargs) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(_app(home, **kwargs)),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


def _named(index="default", **body):
    return {"subject": "s", "representation": index, **body}


def _note(tmp_path) -> dict:
    # The stub worker reads an `echo` file's own words.
    path = tmp_path / "echo.txt"
    path.write_text(NOTES)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"source": "lec", "path": str(path), "relative_path": "echo.txt", "sha256": sha}


async def _index(client, tmp_path, index="default", operation="op-00001") -> list[dict]:
    body = _named(index, operation=operation, files=[_note(tmp_path)])
    reply = await client.post("/index", json=body)
    assert reply.status_code == 200, reply.text
    *files, done = [json.loads(line) for line in reply.text.splitlines()]
    assert done == {"done": True, "cancelled": False}
    assert [f["status"] for f in files] == ["indexed"], files
    return files


def _folder(home, index="default") -> Path:
    return home / "subjects/s/representations" / index


def _manifest(home) -> dict:
    return json.loads((_folder(home) / "manifest.json").read_text())


def _record(home, **changes) -> None:
    """Rewrite the manifest's settings; None drops the record."""
    manifest = _manifest(home)
    if changes:
        manifest["built_with"]["settings"].update(changes)
    else:
        del manifest["built_with"]
    (_folder(home) / "manifest.json").write_text(json.dumps(manifest))


async def _held(client, index="default") -> list[dict]:
    reply = await client.post("/indexed", json=_named(index))
    assert reply.status_code == 200, reply.text
    return reply.json()["files"]


async def _answers_everywhere(client, home, index="default") -> None:
    note = _note(home.parent)
    at = {"source": "lec", "relative_path": "echo.txt"}
    folder = home / "transfers/export-1"
    folder.mkdir(parents=True)
    search = await client.post("/search", json=_named(index, query="time quantum"))
    assert search.status_code == 200, search.text
    calls = {
        "/search/batch": _named(
            index,
            queries=["quantum"],
            k=1,
            channels=["dense"],
            depth=5,
            fusion="rrf",
            rerank=False,
        ),
        "/page": _named(index, **at),
        "/headings": _named(index, source="lec"),
        "/passages": _named(index, handles=[search.json()["hits"][0]["handle"]]),
        "/citations": _named(index, file={**at, "sha256": note["sha256"]}, citations=[]),
        "/transfer/export": _named(
            index, folder=str(folder), files=[{**at, "sha256": note["sha256"]}]
        ),
    }
    for route, body in calls.items():
        reply = await client.post(route, json=body)
        assert reply.status_code == 200, (route, reply.text)


def test_the_presets_are_pinned():
    pinned = "a changed preset needs bundles that say which settings built their index first"
    default, fixed, granite, mineru, semantic = PRESETS
    for preset, expected, chunker_type in (
        (default, ("default", "Standard", DEFAULT, True), StructuralChunker),
        (fixed, ("fixed", "Fixed-size", FIXED, True), FixedChunker),
        (
            granite,
            ("granite", "Granite", replace(DEFAULT, engine="granite"), False),
            StructuralChunker,
        ),
        (
            mineru,
            ("mineru", "MinerU", replace(DEFAULT, engine="mineru"), True),
            StructuralChunker,
        ),
    ):
        assert (preset.name, preset.title, preset.built_with, preset.offered) == expected, pinned
        chunker = preset.build(OfflineTokenizer(), HashEmbedder())
        assert type(chunker) is chunker_type, pinned
        assert (chunker._size, chunker._overlap) == (512, 64), pinned

    settings = {"size": 512, "overlap": 0, "minimum": 64, "cutoff_percent": 43}
    assert (semantic.name, semantic.title, semantic.built_with, semantic.offered) == (
        "semantic",
        "Semantic",
        BuiltWith("semantic", 1, settings),
        False,
    ), pinned
    embedder = HashEmbedder()
    chunker = semantic.build(OfflineTokenizer(), embedder)
    assert type(chunker) is SemanticChunker, pinned
    assert (chunker._size, chunker._minimum, chunker._cutoff_percent) == (512, 64, 43), pinned
    assert chunker._embedder is embedder


async def test_a_slides_title_is_its_heading(tmp_path):
    path = tmp_path / "slide.pdf"
    path.write_bytes(b"%PDF-1.4 slide")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    file = {"source": "lec", "path": str(path), "relative_path": "slide.pdf", "sha256": sha}
    fixed = StubDefault(FixedChunker(OfflineTokenizer()))
    async with _client(tmp_path / "home", extra_presets=[fixed]) as c:
        reply = await c.post("/index", json=_named(operation="op-00001", files=[file]))
        assert '"status":"indexed"' in reply.text.replace(" ", ""), reply.text
        headings = await c.post("/headings", json=_named(source="lec"))
        (found,) = headings.json()["files"]
        assert found["headings"] == [{"page": 1, "heading_path": "Deadlocks"}]
        search = await c.post("/search", json=_named(query="circular wait"))
        assert [h["heading_path"] for h in search.json()["hits"]] == ["Deadlocks"]


def test_what_a_manifest_records():
    assert recorded({}) == UNRECORDED == DEFAULT
    assert recorded({"built_with": {"chunker": "lines", "version": 1, "settings": {}}}) == (
        BY_LINE.built_with
    )
    for broken in (None, 1, {}, {"chunker": "lines", "version": "1", "settings": {}}):
        assert recorded({"built_with": broken}) is None
    assert same(UNRECORDED, DEFAULT)
    assert not same(None, DEFAULT)
    assert not same(replace(DEFAULT, version=2), DEFAULT)


def test_the_presets_keep_their_chunkers():
    window = {"size": 512, "overlap": 64}
    assert [(p.name, asdict(p.built_with)) for p in PRESETS] == [
        (
            "default",
            {"chunker": "structural", "version": 1, "settings": window, "engine": "docling"},
        ),
        ("fixed", {"chunker": "fixed", "version": 1, "settings": window, "engine": "docling"}),
        (
            "granite",
            {"chunker": "structural", "version": 1, "settings": window, "engine": "granite"},
        ),
        (
            "mineru",
            {"chunker": "structural", "version": 1, "settings": window, "engine": "mineru"},
        ),
        (
            "semantic",
            {
                "chunker": "semantic",
                "version": 1,
                "settings": {"size": 512, "overlap": 0, "minimum": 64, "cutoff_percent": 43},
                "engine": "docling",
            },
        ),
    ]


async def test_a_record_without_an_engine_means_docling(tmp_path):
    today = {"chunker": "structural", "version": 1, "settings": {"size": 512, "overlap": 64}}
    assert recorded({"built_with": today}) == PRESETS[0].built_with
    assert same(recorded({"built_with": today}), PRESETS[0].built_with)
    assert recorded({"built_with": {**today, "engine": 7}}) is None
    assert not same(recorded({"built_with": {**today, "engine": "other"}}), DEFAULT)

    home = tmp_path / "home"
    async with _client(home) as c:
        await _index(c, tmp_path)
        manifest = _manifest(home) | {"built_with": today}
        (_folder(home) / "manifest.json").write_text(json.dumps(manifest))
        body = _named(operation="op-00002", files=[])
        assert (await c.post("/index", json=body)).status_code == 200
        assert len(await _held(c)) == 1
    assert _manifest(home)["built_with"] == today


async def test_the_list_holds_only_offered_presets(tmp_path):
    hidden = replace(BY_LINE, offered=False)
    async with _client(tmp_path, extra_presets=[hidden]) as c:
        assert (await c.get("/presets", headers={"Authorization": ""})).status_code == 401
        listed = (await c.get("/presets")).json()
    default = {"name": "default", "title": "Standard"}
    fixed = {"name": "fixed", "title": "Fixed-size"}
    mineru = {"name": "mineru", "title": "MinerU"}
    assert listed == {"items": [default, fixed, mineru]}
    async with _client(tmp_path, extra_presets=[hidden], all_presets=True) as c:
        listed = (await c.get("/presets")).json()
    assert listed["items"] == [
        default,
        fixed,
        {"name": "granite", "title": "Granite"},
        mineru,
        {"name": "semantic", "title": "Semantic"},
        {"name": "by-line", "title": "By line"},
    ]


@pytest.mark.parametrize("route", ["/indexed", "/index", "/transfer/build"])
@pytest.mark.parametrize("name", ["by-line", "semantic"])
async def test_an_unoffered_preset_is_refused(tmp_path, route, name):
    home = tmp_path / "home"
    bodies = {
        "/indexed": _named(name),
        "/index": _named(name, operation="op-00001", files=[]),
        "/transfer/build": _named(
            name,
            operation="op-00001",
            home=str(home / "transfers/staged"),
            folder=str(home / "transfers/staged/data"),
            files=[],
            model="m",
            revision="r",
            dimensions=1,
            kind="classic-rag",
        ),
    }
    hidden = replace(BY_LINE, offered=False)
    async with _client(home, extra_presets=[hidden]) as c:
        reply = await c.post(route, json=bodies[route])
        assert (reply.status_code, reply.json()["detail"]) == (
            409,
            f"the preset `{name}` isn't offered — use one of: default, fixed, mineru",
        )
        assert not (home / "subjects").exists()
        assert not (home / "transfers").exists()
        # Nothing stayed reserved: the operation id and the subject are free.
        await _index(c, tmp_path)
        assert (await c.post("/subjects/s/drop")).status_code == 200


async def test_an_index_whose_preset_is_gone_still_answers(tmp_path):
    home = tmp_path / "home"
    async with _client(home, extra_presets=[BY_LINE]) as c:
        await _index(c, tmp_path, "by-line")
    async with _client(home) as c:
        await _answers_everywhere(c, home, "by-line")


async def test_changed_settings_still_answer(tmp_path):
    home = tmp_path / "home"
    async with _client(home) as c:
        await _index(c, tmp_path)
        assert len(await _held(c)) == 1
        _record(home, size=256)
        await _answers_everywhere(c, home)
        assert await _held(c) == []


async def test_the_next_run_rebuilds_from_cached_extractions(tmp_path):
    home = tmp_path / "home"
    async with _client(home) as c:
        await _index(c, tmp_path)
        _record(home, size=256)
        [file] = await _index(c, tmp_path, operation="op-00002")
        assert (file["cache"]["hits"] > 0, file["cache"]["misses"]) == (True, 0)
        assert len(await _held(c)) == 1
    assert _manifest(home)["built_with"] == {
        "chunker": "structural",
        "version": 1,
        "settings": {"size": 512, "overlap": 64},
        "engine": "docling",
    }


async def test_an_index_without_recorded_settings_is_kept(tmp_path):
    home = tmp_path / "home"
    async with _client(home) as c:
        await _index(c, tmp_path)
        _record(home)
        assert len(await _held(c)) == 1
        # A run with nothing to read: what the index held is still there.
        body = _named(operation="op-00002", files=[])
        assert (await c.post("/index", json=body)).status_code == 200
        assert len(await _held(c)) == 1
    assert "built_with" not in _manifest(home)


@pytest.mark.parametrize("cut", ["after the old index is gone", "before the new manifest"])
async def test_a_rebuild_cut_halfway_is_done_again(tmp_path, monkeypatch, cut):
    home = tmp_path / "home"
    unlink, move = Path.unlink, Path.replace

    def cut_unlink(path, *args, **kwargs):
        unlink(path, *args, **kwargs)
        if path.name == "index.db":
            raise OSError("cut")

    def cut_replace(path, target):
        if Path(target).name == "manifest.json":
            raise OSError("cut")
        return move(path, target)

    async with _client(home) as c:
        await _index(c, tmp_path)
        _record(home, size=256)
        with monkeypatch.context() as patch:
            if cut.startswith("after"):
                patch.setattr(Path, "unlink", cut_unlink)
            else:
                patch.setattr(Path, "replace", cut_replace)
            with pytest.raises(OSError, match="cut"):
                await _index(c, tmp_path, operation="op-00002")
        assert await _held(c) == []
        await _index(c, tmp_path, operation="op-00003")
        assert len(await _held(c)) == 1
    assert _manifest(home)["built_with"]["settings"] == {"size": 512, "overlap": 64}


def test_making_a_chunker_never_calls_the_embedder():
    class Uncalled:
        def encode(self, texts):
            raise AssertionError("making a chunker called the embedder")

    for preset in (*PRESETS, BY_LINE):
        preset.build(OfflineTokenizer(), Uncalled())


def test_the_benchmark_variable_adds_the_others(monkeypatch):
    class Built(Exception):
        pass

    def built(**kwargs):
        raise Built(kwargs["all_presets"])

    monkeypatch.setattr(rag_main, "create_app", built)
    for name in ("write_port", "setup_logging", "setup_tracing", "shutdown_tracing"):
        monkeypatch.setattr(rag_main, name, lambda *a: None)
    monkeypatch.setattr(rag_main, "exit_at_eof", lambda _stream: None)
    monkeypatch.setattr(rag_main.signal, "signal", lambda *a: None)
    monkeypatch.setattr(rag_main.os, "dup", lambda _fd: -1)
    monkeypatch.setattr(rag_main.os, "dup2", lambda *a: None)
    # main() sets these; set here so they are restored.
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "HF_DEACTIVATE_ASYNC_LOAD"):
        monkeypatch.setenv(name, "1")
    for value, expected in ((None, False), ("1", True)):
        monkeypatch.setenv("GROUNDLY_RAG_TOKEN", "t")
        if value:
            monkeypatch.setenv("GROUNDLY_RAG_ALL_PRESETS", value)
        else:
            monkeypatch.delenv("GROUNDLY_RAG_ALL_PRESETS", raising=False)
        with pytest.raises(Built) as raised:
            rag_main.main()
        assert raised.value.args == (expected,)


_AT = {"source": "lec", "relative_path": "a.pdf"}
_PIN = {"model": "m", "revision": "r", "dimensions": 1, "kind": "classic-rag"}
REQUESTS_ABOUT_ONE_INDEX = {
    contracts.RagIndexRequest: {"subject": "s", "operation": "op-00001", "files": []},
    contracts.RagSearchRequest: {"subject": "s", "query": "q"},
    contracts.RagBatchSearchRequest: {
        "subject": "s",
        "queries": ["q"],
        "k": 1,
        "channels": ["dense"],
        "depth": 1,
        "fusion": "rrf",
        "rerank": False,
    },
    contracts.RagPageRequest: {"subject": "s", **_AT},
    contracts.RagHeadingsRequest: {"subject": "s", "source": "lec"},
    contracts.RagPassagesRequest: {"subject": "s", "handles": ["0" * 16]},
    contracts.RagIndexedRequest: {"subject": "s"},
    contracts.RagTransferExportRequest: {"subject": "s", "folder": "f", "files": []},
    contracts.RagTransferBuildRequest: {
        "operation": "op-00001",
        "home": "h",
        "subject": "s",
        "folder": "f",
        "files": [],
        **_PIN,
    },
    contracts.RagCitationsRequest: {
        "subject": "s",
        "file": {**_AT, "sha256": "a" * 64},
        "citations": [],
    },
}


@pytest.mark.parametrize("model", REQUESTS_ABOUT_ONE_INDEX)
def test_a_request_about_an_index_names_it(model):
    body = REQUESTS_ABOUT_ONE_INDEX[model]
    with pytest.raises(ValidationError) as raised:
        model(**body)
    assert [(e["type"], e["loc"]) for e in raised.value.errors()] == [
        ("missing", ("representation",))
    ]
    model(**body, representation=contracts.DEFAULT_INDEX)
    for name in ("", "../x", "x" * 65):
        with pytest.raises(ValidationError):
            model(**body, representation=name)


def test_a_cleanup_names_no_index():
    body = {"subject": "s", "current": [], "removed": []}
    contracts.RagCachePruneRequest(**body)
    with pytest.raises(ValidationError):
        contracts.RagCachePruneRequest(**body, representation="default")
