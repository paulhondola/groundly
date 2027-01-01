import asyncio
import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import sys
import threading
import time
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import groundly_rag.app as rag_app
import groundly_rag.transfer as rag_transfer
import httpx
import pytest
from groundly_contracts.rag import RagTransferExportRequest
from groundly_rag import pins
from groundly_rag.app import create_app
from groundly_rag.embedder import BgeM3, HashEmbedder
from groundly_rag.embedding.embeddings import ModelDownloadError, ModelOutputError
from groundly_rag.extraction import formats
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.extraction_cache import ExtractionCache
from groundly_rag.fusion import METHODS
from groundly_rag.index_store import CLEAN, IndexStore, IndexTooNew
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelFetchError, ModelMissing, ModelStore
from groundly_rag.pipeline import OfflineTokenizer
from groundly_rag.reranker import BgeReranker, OverlapReranker
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import IndexNotBuilt

from tests.presets import BY_LINE, StubDefault
from tests.worker import FixedWorker

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"
STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]


def _sha(path) -> str:
    """The file's revision as Core scans it; any digest for a file that does not exist."""
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "0" * 64


def _body(subject, files, operation="op-00001"):
    files = [{"sha256": _sha(f["path"]), **f} for f in files]
    return {"subject": subject, "representation": "default", "operation": operation, "files": files}


def _lines(response):
    """The NDJSON events of an /index response, outcomes then the done line."""
    assert response.headers["content-type"] == "application/x-ndjson"
    return [json.loads(line) for line in response.text.splitlines()]


def _outcomes(response):
    *files, done = _lines(response)
    assert done == {"done": True, "cancelled": False}
    return files


@pytest.fixture
def rag(tmp_path, cached_models):
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


async def test_every_route_needs_the_token(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag") as c:
        routes = [
            (method, route.path.format(**dict.fromkeys(route.param_convertors, "x")))
            for route in app.routes
            for method in route.methods
        ]
        assert ("POST", "/passages") in routes
        for method, path in routes:
            for headers in ({}, {"Authorization": "Bearer wrong"}):
                r = await c.request(method, path, headers=headers)
                assert r.status_code == 401, path


async def test_index_then_search_returns_the_cited_page(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    r = await rag.post(
        "/index",
        json=_body(
            "demo",
            [{"source": "lec", "path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}],
        ),
    )
    [out] = _outcomes(r)
    assert out | {"error": None} == {
        "source": "lec",
        "relative_path": "Lectures/01-processes.pdf",
        "status": "indexed",
        "pages": 3,
        "chunks": out["chunks"],
        "error": None,
        "sha256": _sha(pdf),
        "cache": {"hits": 0, "misses": 1, "corrupt": 0, "write_failures": 0},
        "cache_warnings": [],
    }
    hits = (
        await rag.post(
            "/search",
            json={
                "subject": "demo",
                "representation": "default",
                "query": "circular wait deadlock conditions",
            },
        )
    ).json()["hits"]
    assert (hits[0]["source"], hits[0]["relative_path"], hits[0]["page"]) == (
        "lec",
        "Lectures/01-processes.pdf",
        3,
    )
    page = (
        await rag.post(
            "/page",
            json={
                "subject": "demo",
                "representation": "default",
                "source": "lec",
                "relative_path": "Lectures/01-processes.pdf",
                "page": 3,
            },
        )
    ).json()["chunks"]
    [same] = [c for c in page if c["text"] == hits[0]["text"]]
    assert hits[0]["handle"] == same["handle"]


async def test_a_failed_file_does_not_stop_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [
            {"source": "x", "path": str(tmp_path / n), "relative_path": n}
            for n in ("crash.pdf", "ok.txt")
        ]
        out = _outcomes(await c.post("/index", json=_body("s", files)))
    assert out[0]["status"] == "failed" and out[0]["error"].startswith("parser failed:")
    assert out[1]["status"] == "indexed"


async def test_search_of_an_unindexed_subject_is_a_named_404(rag):
    r = await rag.post(
        "/search", json={"subject": "nope", "representation": "default", "query": "x"}
    )
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index"


class _FailsOnce(HashEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def encode(self, texts):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("out of memory")
        return super().encode(texts)


async def test_any_error_in_one_file_fails_only_that_file(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "b.txt").write_text("x")
    app = create_app(token="t", home=tmp_path, embedder=_FailsOnce(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [
            {"source": "x", "path": str(tmp_path / n), "relative_path": n}
            for n in ("a.txt", "b.txt")
        ]
        out = _outcomes(await c.post("/index", json=_body("s", files)))
    assert out[0]["status"] == "failed" and "out of memory" in out[0]["error"]
    assert out[1]["status"] == "indexed"


async def test_a_file_that_now_fails_stops_being_citable(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("round robin quantum")
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        body = _body("s", [{"source": "x", "path": str(note), "relative_path": "note.txt"}])
        assert _outcomes(await c.post("/index", json=body))[0]["status"] == "indexed"
        note.write_bytes(b"\x00\x01binary")  # now skipped as binary content
        assert _outcomes(await c.post("/index", json=body))[0]["status"] == "skipped"
        hits = (
            await c.post(
                "/search", json={"subject": "s", "representation": "default", "query": "quantum"}
            )
        ).json()
    assert hits["hits"] == []


async def _index_note(client, subject, home):
    note = home / f"{subject}.txt"
    note.write_text("round robin quantum")
    body = _body(subject, [{"source": "x", "path": str(note), "relative_path": "n"}])
    assert _outcomes(await client.post("/index", json=body))[0]["status"] == "indexed"


async def test_drop_removes_only_that_subjects_representations(tmp_path):
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        for subject in ("os", "ml"):
            await _index_note(c, subject, tmp_path)
        (tmp_path / "subjects/os/subject.db").write_text("keep")
        r = await c.post("/subjects/os/drop")
        assert (r.status_code, r.json()) == (
            200,
            {"subject": "os", "removed": True},
        )
        assert not (tmp_path / "subjects/os/representations").exists()
        assert (tmp_path / "subjects/os/subject.db").read_text() == "keep"
        assert (tmp_path / "subjects/ml/representations").is_dir()
        assert (await c.post("/subjects/os/drop")).json() == {
            "subject": "os",
            "removed": False,
        }
        assert (await c.post("/subjects/..%2Fx/drop")).status_code in (404, 422)
        assert (await c.post("/subjects/bad.name/drop")).status_code == 422


async def test_drop_keeps_representations_when_cache_removal_fails(tmp_path, monkeypatch):
    root = tmp_path / "subjects/os"
    index = root / "representations/default/index.db"
    index.parent.mkdir(parents=True)
    index.write_bytes(b"existing index")
    cache = root / "extraction-cache"
    cache.mkdir()
    attempted: list[Path] = []

    def fail_remove(path):
        attempted.append(path)
        raise PermissionError("cache directory is locked")

    monkeypatch.setattr(rag_app.shutil, "rmtree", fail_remove)
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    async with _client(app) as c:
        response = await c.post("/subjects/os/drop")
        assert response.status_code == 500
        assert response.json()["detail"] == (
            "could not delete extraction cache for os — cache directory is locked"
        )
    assert attempted == [cache]
    assert index.read_bytes() == b"existing index"


async def test_prune_reserves_subject_until_worker_finishes_after_cancellation(
    tmp_path, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(ExtractionCache, "available", True)

    def blocked_prune(self, current, removed):
        entered.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(ExtractionCache, "prune", blocked_prune)
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    prune = {"subject": "os", "current": [], "removed": []}
    async with _client(app) as c:
        request = asyncio.create_task(c.post("/cache/prune", json=prune))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            for path, body in (
                ("/index", _body("os", [])),
                ("/cache/prune", prune),
                ("/cache/clear", {"subjects": ["os"]}),
                ("/subjects/os/drop", None),
            ):
                response = await asyncio.wait_for(c.post(path, json=body), 3)
                assert response.status_code == 409, path
            assert (await c.get("/health")).json()["working"] == ["pruning cache for os"]
            assert (await c.post("/models/uninstall")).json()["working"] == ["pruning cache for os"]
            assert (await asyncio.wait_for(c.post("/subjects/other/drop"), 3)).status_code == 200
        finally:
            release.set()

        for _ in range(100):
            if not (await c.get("/health")).json()["working"]:
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("the RAG worker did not release its prune reservation")
        assert (await c.post("/subjects/os/drop")).status_code == 200


async def test_index_without_extraction_cache_when_platform_lacks_cache_support(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(ExtractionCache, "available", False)
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with _client(app) as c:
        result = await c.post("/index", json=_body("os", _notes(tmp_path, "a.txt")))
        [file] = _outcomes(result)
        assert file["status"] == "indexed"
        assert file["cache"] == dict.fromkeys(("hits", "misses", "corrupt", "write_failures"), 0)
        assert file["cache_warnings"] == []
        assert (
            await c.post("/cache/prune", json={"subject": "os", "current": [], "removed": []})
        ).json() == {"warnings": []}
        assert (await c.post("/cache/list", json={"subjects": ["os"]})).status_code == 503
        assert (await c.post("/cache/clear", json={"subjects": ["os"]})).json() == {
            "cleared": [],
            "failures": {"os": "the extraction cache is unavailable on this platform"},
        }
    assert not (tmp_path / "subjects/os/extraction-cache").exists()


class _Blocks(HashEmbedder):
    """Blocks inside the embedding of the `on`-th file until the test releases it."""

    def __init__(self, on: int = 1) -> None:
        super().__init__()
        self.on = on
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def encode(self, texts):
        self.calls += 1
        if self.calls == self.on:
            self.entered.set()
            self.release.wait(5)
        return super().encode(texts)


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


def _notes(home, *names):
    files = []
    for name in names:
        (home / name).write_text(f"notes on {name}")
        files.append({"source": "x", "path": str(home / name), "relative_path": name})
    return files


async def test_outcomes_stream_one_per_file_then_done(tmp_path):
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with _client(app) as c:
        r = await c.post("/index", json=_body("s", _notes(tmp_path, "a.txt", "b.txt", "c.txt")))
    assert r.status_code == 200
    assert [(e.get("relative_path"), e.get("status")) for e in _lines(r)] == [
        ("a.txt", "indexed"),
        ("b.txt", "indexed"),
        ("c.txt", "indexed"),
        (None, None),
    ]
    assert _lines(r)[-1] == {"done": True, "cancelled": False}


async def test_cancel_after_a_commit_keeps_that_file(tmp_path):
    emb = _Blocks()
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with _client(app) as c:
        body = _body("s", _notes(tmp_path, "a.txt", "b.txt"), operation="op-cancel1")
        task = asyncio.create_task(c.post("/index", json=body))
        await asyncio.to_thread(emb.entered.wait, 5)
        assert (await c.post("/index/op-cancel1/cancel")).json() == {"found": True}
        emb.release.set()
        events = _lines(await task)
        hits = (
            await c.post(
                "/search", json={"subject": "s", "representation": "default", "query": "notes"}
            )
        ).json()["hits"]
        assert (await c.post("/index/op-cancel1/cancel")).json() == {"found": False}
    assert [(e.get("relative_path"), e.get("status")) for e in events[:-1]] == [
        ("a.txt", "indexed")
    ]
    assert events[-1] == {"done": True, "cancelled": True}
    assert {h["relative_path"] for h in hits} == {"a.txt"}


async def test_a_cancel_after_the_last_file_reports_not_cancelled(tmp_path):
    emb = _Blocks()
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with _client(app) as c:
        body = _body("s", _notes(tmp_path, "a.txt"), operation="op-cancel2")
        task = asyncio.create_task(c.post("/index", json=body))
        await asyncio.to_thread(emb.entered.wait, 5)
        assert (await c.post("/index/op-cancel2/cancel")).json() == {"found": True}
        emb.release.set()
        events = _lines(await task)
    assert events[0]["status"] == "indexed"
    assert events[-1] == {"done": True, "cancelled": False}


async def test_cancel_of_an_unknown_operation_is_not_found(rag):
    assert (await rag.post("/index/nothing-here/cancel")).json() == {"found": False}


async def test_a_running_operation_id_cannot_start_twice(tmp_path):
    emb = _Blocks()
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with _client(app) as c:
        body = _body("s", _notes(tmp_path, "a.txt"), operation="op-twice1")
        task = asyncio.create_task(c.post("/index", json=body))
        await asyncio.to_thread(emb.entered.wait, 5)
        again = await c.post("/index", json=_body("t", [], operation="op-twice1"))
        emb.release.set()
        assert (await task).status_code == 200
        later = await c.post("/index", json=_body("t", [], operation="op-twice1"))
    assert (again.status_code, again.json()["detail"]) == (
        409,
        "operation op-twice1 is already running",
    )
    assert _lines(later) == [{"done": True, "cancelled": False}]


async def test_an_operation_id_outside_the_pattern_is_refused(rag):
    r = await rag.post("/index", json=_body("s", [], operation="bad/op"))
    assert r.status_code == 422


async def test_drop_during_a_streaming_index_of_that_subject_is_a_409(tmp_path):
    emb = _Blocks(on=2)  # the first file is committed and streamed; the second is in progress
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with _client(app) as c:
        task = asyncio.create_task(
            c.post("/index", json=_body("os", _notes(tmp_path, "a.txt", "b.txt")))
        )
        await asyncio.to_thread(emb.entered.wait, 5)
        r = await c.post("/subjects/os/drop")
        assert (r.status_code, r.json()["detail"]) == (409, "subject os is being indexed")
        emb.release.set()
        assert len(_outcomes(await task)) == 2
        assert (await c.post("/subjects/os/drop")).status_code == 200


async def test_a_closed_connection_stops_after_the_current_file(tmp_path):
    emb = _Blocks()
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    body = json.dumps(_body("s", _notes(tmp_path, "a.txt", "b.txt"), operation="op-gone01"))
    gone = asyncio.Event()
    requested = False

    async def receive():
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": body.encode(), "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/index",
        "raw_path": b"/index",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", b"Bearer t"), (b"content-type", b"application/json")],
        "server": ("rag", 80),
        "client": ("127.0.0.1", 1),
    }
    call = asyncio.create_task(app(scope, receive, send))
    await asyncio.to_thread(emb.entered.wait, 5)
    gone.set()
    await asyncio.wait_for(call, 5)
    emb.release.set()
    for _ in range(100):  # the worker finishes the current file, then ends
        if not any(t.name == "rag-index" for t in threading.enumerate()):
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("the run is still going after its client left")
    async with _client(app) as c:
        assert (await c.post("/index/op-gone01/cancel")).json() == {"found": False}
        hits = (
            await c.post(
                "/search", json={"subject": "s", "representation": "default", "query": "notes"}
            )
        ).json()["hits"]
        assert (await c.post("/subjects/s/drop")).status_code == 200
    assert {h["relative_path"] for h in hits} == {"a.txt"}


async def test_drop_cannot_remove_the_folder_once_an_index_is_accepted(tmp_path, monkeypatch):
    opening, release = threading.Event(), threading.Event()

    class _SlowOpen(IndexStore):
        def __init__(self, path, **kwargs):
            opening.set()
            release.wait(5)
            super().__init__(path, **kwargs)

    monkeypatch.setattr(rag_app, "IndexStore", _SlowOpen)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with _client(app) as c:
        task = asyncio.create_task(c.post("/index", json=_body("os", _notes(tmp_path, "a.txt"))))
        await asyncio.to_thread(opening.wait, 5)
        r = await c.post("/subjects/os/drop")
        release.set()
        assert (r.status_code, r.json()["detail"]) == (409, "subject os is being indexed")
        assert _outcomes(await task)[0]["status"] == "indexed"
        hits = (
            await c.post(
                "/search", json={"subject": "os", "representation": "default", "query": "notes"}
            )
        ).json()["hits"]
    assert {h["relative_path"] for h in hits} == {"a.txt"}


async def test_an_index_that_cannot_open_releases_the_subject(tmp_path, monkeypatch):
    def too_new(path, **kwargs):
        raise IndexTooNew("index.db was written by a newer Groundly")

    monkeypatch.setattr(rag_app, "IndexStore", too_new)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with _client(app) as c:
        r = await c.post("/index", json=_body("os", [], operation="op-toonew1"))
        assert (r.status_code, r.json()["detail"]) == (
            409,
            "index.db was written by a newer Groundly",
        )
        assert (await c.post("/index/op-toonew1/cancel")).json() == {"found": False}
        assert (await c.post("/subjects/os/drop")).status_code == 200


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
async def test_a_store_that_fails_to_close_still_ends_the_stream(tmp_path, monkeypatch):
    class _BadClose(IndexStore):
        def close(self):
            super().close()
            raise RuntimeError("close failed")

    monkeypatch.setattr(rag_app, "IndexStore", _BadClose)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with _client(app) as c:
        body = _body("os", _notes(tmp_path, "a.txt"), operation="op-close01")
        r = await asyncio.wait_for(c.post("/index", json=body), 10)
        assert _outcomes(r)[0]["status"] == "indexed"
        assert (await c.post("/index/op-close01/cancel")).json() == {"found": False}
        assert (await c.post("/subjects/os/drop")).status_code == 200


async def test_a_search_racing_a_drop_never_recreates_the_index(tmp_path):
    """The subject is removed while the search embeds its query, after it found the index."""
    IndexStore(tmp_path / "subjects/os/representations/default/index.db").close()

    class RemovedWhileEmbedding(HashEmbedder):
        def encode(self, texts):
            shutil.rmtree(tmp_path / "subjects/os")
            return super().encode(texts)

    app = create_app(
        token="t", home=tmp_path, embedder=RemovedWhileEmbedding(), reranker=OverlapReranker()
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        r = await c.post(
            "/search", json={"subject": "os", "representation": "default", "query": "x"}
        )
    assert r.status_code == 404 and r.json()["detail"] == "subject os has no index"
    assert not (tmp_path / "subjects/os").exists()


async def test_a_file_that_changed_after_the_scan_is_not_indexed_as_the_scanned_revision(
    rag, tmp_path
):
    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    body = _body("s", [{"source": "x", "path": str(note), "relative_path": "note.md"}])
    note.write_text("# Deadlock\n\nedited after the scan")
    [out] = _outcomes(await rag.post("/index", json=body))
    assert (out["status"], out["sha256"]) == ("failed", None)
    assert "changed after the scan" in out["error"]
    assert (
        await rag.post("/indexed", json={"subject": "s", "representation": "default"})
    ).json() == {"title": "Standard", "files": []}


async def test_indexed_lists_each_files_revision_and_nothing_for_a_missing_index(rag, tmp_path):
    assert (
        await rag.post("/indexed", json={"subject": "s", "representation": "default"})
    ).json() == {"title": "Standard", "files": []}
    assert not (tmp_path / "subjects").exists()  # asking never creates an index
    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    body = _body("s", [{"source": "x", "path": str(note), "relative_path": "note.md"}])
    [out] = _outcomes(await rag.post("/index", json=body))
    assert out["status"] == "indexed"
    files = (await rag.post("/indexed", json={"subject": "s", "representation": "default"})).json()[
        "files"
    ]
    assert files == [{"source": "x", "relative_path": "note.md", "sha256": _sha(note)}]
    [hit] = (
        await rag.post(
            "/search", json={"subject": "s", "representation": "default", "query": "wait", "k": 1}
        )
    ).json()["hits"]
    assert hit["sha256"] == _sha(note)


async def test_a_symlinked_file_is_never_read(rag, tmp_path):
    secret = tmp_path / "secret.md"
    secret.write_text("# private")
    link = tmp_path / "link.md"
    link.symlink_to(secret)
    body = _body("s", [{"source": "x", "path": str(link), "relative_path": "link.md"}])
    [out] = _outcomes(await rag.post("/index", json=body))
    assert out["status"] == "failed" and "cannot read the file" in out["error"]

    secret_txt = tmp_path / "secret.txt"
    secret_txt.write_text("private plain text")
    link_txt = tmp_path / "link.txt"
    link_txt.symlink_to(secret_txt)
    txt_body = _body("s", [{"source": "x", "path": str(link_txt), "relative_path": "link.txt"}])
    [txt_out] = _outcomes(await rag.post("/index", json=txt_body))
    assert txt_out["status"] == "failed" and "cannot read the file" in txt_out["error"]

    hardlink = tmp_path / "hardlink.txt"
    import os

    os.link(secret_txt, hardlink)
    hard_body = _body(
        "s", [{"source": "x", "path": str(hardlink), "relative_path": "hardlink.txt"}]
    )
    [hard_out] = _outcomes(await rag.post("/index", json=hard_body))
    assert hard_out["status"] == "indexed"


async def test_page_reads_what_index_stored(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    [out] = _outcomes(
        await rag.post(
            "/index",
            json=_body(
                "demo",
                [{"source": "lec", "path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}],
            ),
        )
    )
    assert out["status"] == "indexed"
    r = await rag.post(
        "/page",
        json={
            "subject": "demo",
            "representation": "default",
            "source": "lec",
            "relative_path": "Lectures/01-processes.pdf",
            "page": 1,
        },
    )
    assert r.status_code == 200
    chunks = r.json()["chunks"]
    assert chunks
    assert all(c["page"] == 1 and c["sha256"] == _sha(pdf) for c in chunks)

    whole = await rag.post(
        "/page",
        json={
            "subject": "demo",
            "representation": "default",
            "source": "lec",
            "relative_path": "Lectures/01-processes.pdf",
        },
    )
    assert whole.status_code == 200
    all_chunks = whole.json()["chunks"]
    assert {c["page"] for c in all_chunks} == {1, 2, 3}
    assert [c["page"] for c in all_chunks] == sorted(c["page"] for c in all_chunks)


async def test_page_of_a_subject_without_index_is_404(rag):
    r = await rag.post(
        "/page",
        json={
            "subject": "nope",
            "representation": "default",
            "source": "lec",
            "relative_path": "a.pdf",
            "page": 1,
        },
    )
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index"


async def test_search_returns_explain_only_when_requested(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    [out] = _outcomes(
        await rag.post(
            "/index",
            json=_body(
                "demo",
                [{"source": "lec", "path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}],
            ),
        )
    )
    assert out["status"] == "indexed"
    plain = (
        await rag.post(
            "/search",
            json={
                "subject": "demo",
                "representation": "default",
                "query": "circular wait deadlock",
            },
        )
    ).json()["hits"]
    assert plain and all(h["explain"] is None for h in plain)

    explained = (
        await rag.post(
            "/search",
            json={
                "subject": "demo",
                "representation": "default",
                "query": "circular wait deadlock",
                "explain": True,
            },
        )
    ).json()["hits"]
    assert explained[0]["explain"]["channels"] == {"dense": 1, "sparse": 1, "bm25": 1}
    assert explained[0]["explain"]["fused_score"] == pytest.approx(3 / 61)
    assert explained[0]["explain"]["fused_rank"] == 1
    assert explained[0]["explain"]["rerank_score"] == pytest.approx(1.0)
    assert explained[0]["score"] == pytest.approx(explained[0]["explain"]["rerank_score"])

    unreranked = (
        await rag.post(
            "/search",
            json={
                "subject": "demo",
                "representation": "default",
                "query": "circular wait deadlock",
                "explain": True,
                "rerank": False,
            },
        )
    ).json()["hits"]
    del unreranked[0]["explain"]["other_methods"]  # holds every method registered besides rrf
    assert unreranked[0]["explain"] == {
        "channels": {"dense": 1, "sparse": 1, "bm25": 1},
        "fused_score": pytest.approx(3 / 61),
        "fused_rank": 1,
        "rerank_score": None,
    }


@pytest.mark.parametrize(
    ("stage", "outcome", "expected_detail"),
    [
        (
            "encode",
            ModelDownloadError("failed to download BAAI/bge-m3: network unreachable"),
            "failed to download BAAI/bge-m3: network unreachable",
        ),
        (
            "encode",
            ModelOutputError("dense row dimension 512 != expected 1024"),
            "dense row dimension 512 != expected 1024",
        ),
        (
            "rerank",
            ModelDownloadError("failed to load BAAI/bge-reranker-v2-m3: offline"),
            "failed to load BAAI/bge-reranker-v2-m3: offline",
        ),
        (
            "rerank",
            ModelOutputError("reranker returned misaligned scores"),
            "reranker returned misaligned scores",
        ),
        (
            "rerank",
            [float("nan")],
            "reranker returned non-finite score",
        ),
    ],
)
async def test_search_surfaces_model_errors_as_502(tmp_path, stage, outcome, expected_detail):
    class _SwitchEmbedder(HashEmbedder):
        def __init__(self) -> None:
            super().__init__()
            self.exc: Exception | None = None

        def encode(self, texts):
            if self.exc is not None:
                raise self.exc
            return super().encode(texts)

    class _SwitchReranker(OverlapReranker):
        def __init__(self) -> None:
            self.outcome: Exception | list[float] | None = None

        def compute_score(self, pairs):
            if isinstance(self.outcome, Exception):
                raise self.outcome
            if self.outcome is not None:
                return self.outcome
            return super().compute_score(pairs)

    emb = _SwitchEmbedder()
    rer = _SwitchReranker()
    app = create_app(token="t", home=tmp_path, embedder=emb, reranker=rer, extractor_argv=STUB)
    async with _client(app) as c:
        await _index_note(c, "s", tmp_path)
        if stage == "encode":
            assert isinstance(outcome, Exception)
            emb.exc = outcome
        else:
            rer.outcome = outcome
        r = await c.post(
            "/search", json={"subject": "s", "representation": "default", "query": "quantum"}
        )
    assert r.status_code == 502
    assert r.json() == {"detail": expected_detail}


def test_each_model_gets_its_own_window(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder_idle=1, reranker_idle=2)
    assert isinstance(app.state.embedder, BgeM3)
    assert isinstance(app.state.reranker, BgeReranker)
    assert app.state.embedder.idle_seconds == 1
    assert app.state.reranker.idle_seconds == 2
    assert app.state.embedder.loaded is False
    assert app.state.reranker.loaded is False


class _ControllableEmbedder(HashEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.loaded = False
        self.armed = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.exc: Exception | None = None

    def arm(self) -> None:
        self.entered.clear()
        self.release.clear()
        self.armed = True

    def encode(self, texts):
        self.loaded = True
        if self.exc is not None:
            raise self.exc
        if self.armed:
            self.armed = False
            self.entered.set()
            self.release.wait(5)
        return super().encode(texts)


class _TrackingReranker(OverlapReranker):
    def __init__(self) -> None:
        self.loaded = False

    def compute_score(self, pairs):
        self.loaded = True
        return super().compute_score(pairs)


async def test_health_names_the_work_in_progress_and_the_loaded_models(tmp_path):
    emb = _ControllableEmbedder()
    rer = _TrackingReranker()
    app = create_app(token="t", home=tmp_path, embedder=emb, reranker=rer, extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        assert (await c.get("/health")).json() == {"working": [], "loaded": []}

        emb.arm()
        index_task = asyncio.create_task(
            c.post("/index", json=_body("demo", _notes(tmp_path, "a.txt")))
        )
        await asyncio.to_thread(emb.entered.wait, 5)
        assert (await c.get("/health")).json() == {
            "working": ["indexing demo"],
            "loaded": ["bge-m3"],
        }
        emb.release.set()
        assert _outcomes(await index_task)[0]["status"] == "indexed"
        assert (await c.get("/health")).json() == {"working": [], "loaded": ["bge-m3"]}

        emb.arm()
        search_task = asyncio.create_task(
            c.post(
                "/search", json={"subject": "demo", "representation": "default", "query": "notes"}
            )
        )
        await asyncio.to_thread(emb.entered.wait, 5)
        assert (await c.get("/health")).json() == {"working": ["a search"], "loaded": ["bge-m3"]}
        emb.release.set()
        assert (await search_task).status_code == 200
        assert (await c.get("/health")).json() == {
            "working": [],
            "loaded": ["bge-m3", "bge-reranker-v2-m3"],
        }

        emb.exc = RuntimeError("embedder exploded")
        failed = await c.post(
            "/search", json={"subject": "demo", "representation": "default", "query": "notes"}
        )
        assert failed.status_code == 500
        assert (await c.get("/health")).json() == {
            "working": [],
            "loaded": ["bge-m3", "bge-reranker-v2-m3"],
        }


async def test_a_search_its_caller_gave_up_on_still_counts_as_work(tmp_path):
    emb = _ControllableEmbedder()
    app = create_app(
        token="t", home=tmp_path, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with _client(app) as c:
        assert (
            _outcomes(await c.post("/index", json=_body("demo", _notes(tmp_path, "a.txt"))))[0][
                "status"
            ]
            == "indexed"
        )
        emb.arm()
        task = asyncio.create_task(
            c.post(
                "/search", json={"subject": "demo", "representation": "default", "query": "notes"}
            )
        )
        await asyncio.to_thread(emb.entered.wait, 5)
        assert (await c.get("/health")).json()["working"] == ["a search"]

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert (await c.get("/health")).json()["working"] == ["a search"]
        emb.release.set()
        for _ in range(100):
            if (await c.get("/health")).json()["working"] == []:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("search never finished after release")


async def test_health_reports_downloading_and_search_ensures_missing_models(tmp_path):
    import time

    from groundly_rag.embedding.mlx_xlmr import mlx_available

    class _RecordingStore(ModelStore):
        def __init__(self, root: Path, specs, fetcher) -> None:
            super().__init__(root, specs, fetcher)
            self.ensured: list[list[str]] = []

        def ensure(self, names):
            batch = list(names)
            self.ensured.append(batch)
            super().ensure(batch)

    fetcher = [sys.executable, str(Path(__file__).parent / "stub_fetcher.py")]
    models_root = tmp_path / "models"
    models_root.mkdir()
    specs = catalog(mlx=mlx_available())
    (models_root / "folders.json").write_text(
        json.dumps({name: spec.folder for name, spec in specs.items()})
    )
    store = _RecordingStore(models_root, specs, fetcher)

    # Own reranker is enabled; embedder and extractor are stubs so only the reranker is ensured.
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=None,
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        assert (
            _outcomes(await c.post("/index", json=_body("demo", _notes(tmp_path, "a.txt"))))[0][
                "status"
            ]
            == "indexed"
        )
        assert store.ensured == []

        # rerank=False never ensures the reranker
        r_no_rerank = await c.post(
            "/search",
            json={
                "subject": "demo",
                "representation": "default",
                "query": "notes",
                "rerank": False,
            },
        )
        assert r_no_rerank.status_code == 200
        assert store.ensured == []

        # rerank=True ensures only bge-reranker-v2-m3 (never bge-m3 since embedder is a stub)
        (models_root / "bge-reranker-v2-m3.hold").touch()
        search_task = asyncio.create_task(
            c.post(
                "/search",
                json={
                    "subject": "demo",
                    "representation": "default",
                    "query": "notes",
                    "rerank": True,
                },
            )
        )
        started = models_root / "bge-reranker-v2-m3.started"
        deadline = time.monotonic() + 10.0
        while not started.exists():
            assert time.monotonic() < deadline, "reranker fetch never started"
            await asyncio.sleep(0.01)

        health = (await c.get("/health")).json()
        assert "downloading bge-reranker-v2-m3" in health["working"]
        assert "a search" in health["working"]
        assert store.ensured == [["bge-reranker-v2-m3"]]

        (models_root / "bge-reranker-v2-m3.hold").unlink()
        r = await search_task
        # stub_fetcher created an empty folder with no weights, so loading fails cleanly as 502
        assert r.status_code == 502
        assert (await c.get("/health")).json()["working"] == []


async def test_stub_bypass_never_touches_model_store(tmp_path):
    class _ForbiddenStore(ModelStore):
        def path(self, name: str) -> Path:
            raise AssertionError(f"path({name!r}) must not be called when stubs are injected")

        def ensure(self, names) -> None:
            raise AssertionError(f"ensure({list(names)!r}) must not be called for stubs")

    store = _ForbiddenStore(tmp_path / "models", catalog(mlx=False), [])
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        out = _outcomes(await c.post("/index", json=_body("demo", _notes(tmp_path, "a.txt"))))
        assert out[0]["status"] == "indexed"
        r = await c.post(
            "/search", json={"subject": "demo", "representation": "default", "query": "notes"}
        )
        assert r.status_code == 200 and r.json()["hits"]


async def test_index_fails_by_name_with_502_when_docling_is_missing(tmp_path):
    empty_store = ModelStore(tmp_path / "models", catalog(mlx=False), [])
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        models=empty_store,
    )
    async with _client(app) as c:
        r = await c.post(
            "/index", json=_body("demo", _notes(tmp_path, "a.txt"), operation="op-missing1")
        )
        assert r.status_code == 502
        assert r.json() == {"detail": "docling is not installed — run `groundly models install`"}
        # Subject and operation were released cleanly when /index failed.
        assert (await c.post("/subjects/demo/drop")).status_code == 200


@pytest.mark.parametrize(
    "exc",
    [
        ModelFetchError("bge-m3", "no network"),
        ModelMissing("bge-m3"),
    ],
)
async def test_search_surfaces_model_store_errors_as_502(tmp_path, exc):
    class _FailingStore(ModelStore):
        def ensure(self, names) -> None:
            raise exc

    store = _FailingStore(tmp_path / "models", catalog(mlx=False), [])
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=None,
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        await _index_note(c, "s", tmp_path)
        r = await c.post(
            "/search", json={"subject": "s", "representation": "default", "query": "quantum"}
        )
    assert r.status_code == 502
    assert r.json() == {"detail": str(exc)}


async def test_uninstall_is_refused_by_name_while_rag_works(tmp_path):
    import time

    from groundly_rag.embedding.mlx_xlmr import mlx_available

    fetcher = [sys.executable, str(Path(__file__).parent / "stub_fetcher.py")]
    models_root = tmp_path / "models"
    models_root.mkdir()
    specs = catalog(mlx=mlx_available())
    (models_root / "folders.json").write_text(
        json.dumps({name: spec.folder for name, spec in specs.items()})
    )
    store = ModelStore(models_root, specs, fetcher)
    store.ensure(["bge-m3", "docling"])

    emb = _ControllableEmbedder()
    rer = _TrackingReranker()
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=emb,
        reranker=rer,
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        # 1. Index in progress refuses uninstall
        emb.arm()
        index_task = asyncio.create_task(
            c.post("/index", json=_body("demo", _notes(tmp_path, "a.txt")))
        )
        try:
            await asyncio.to_thread(emb.entered.wait, 5)
            r_idx = await c.post("/models/uninstall")
            assert r_idx.status_code == 200
            assert r_idx.json() == {"freed": 0, "working": ["indexing demo"]}
            assert store.path("bge-m3").is_dir()
        finally:
            emb.release.set()
        assert _outcomes(await index_task)[0]["status"] == "indexed"

        # 2. Search in progress refuses uninstall
        emb.arm()
        search_task = asyncio.create_task(
            c.post(
                "/search", json={"subject": "demo", "representation": "default", "query": "notes"}
            )
        )
        try:
            await asyncio.to_thread(emb.entered.wait, 5)
            r_search = await c.post("/models/uninstall")
            assert r_search.status_code == 200
            assert r_search.json() == {"freed": 0, "working": ["a search"]}
            assert store.path("bge-m3").is_dir()
        finally:
            emb.release.set()
        assert (await search_task).status_code == 200

        # 3. Download in progress refuses uninstall
        (models_root / "bge-reranker-v2-m3.hold").touch()
        install_task = asyncio.create_task(c.post("/models/install", json={"purpose": "all"}))
        started = models_root / "bge-reranker-v2-m3.started"
        deadline = time.monotonic() + 10.0
        while not started.exists():
            assert time.monotonic() < deadline, "download never started"
            await asyncio.sleep(0.01)
        try:
            r_dl = await c.post("/models/uninstall")
            assert r_dl.status_code == 200
            assert r_dl.json() == {"freed": 0, "working": ["downloading bge-reranker-v2-m3"]}
            assert store.path("bge-m3").is_dir()
        finally:
            (models_root / "bge-reranker-v2-m3.hold").unlink(missing_ok=True)
        assert (await install_task).status_code == 200


async def test_a_search_without_reranking_does_not_fetch_the_reranker(tmp_path):
    fetcher = [sys.executable, str(Path(__file__).parent / "stub_fetcher.py")]
    models_root = tmp_path / "models"
    store = ModelStore(models_root, catalog(mlx=False), fetcher)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=None,
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        await _index_note(c, "s", tmp_path)
        r = await c.post(
            "/search",
            json={"subject": "s", "representation": "default", "query": "quantum", "rerank": False},
        )
        assert r.status_code == 200
        listing = (await c.get("/models")).json()
    by_name = {m["name"]: m for m in listing["models"]}
    assert by_name["bge-reranker-v2-m3"]["state"] == "missing"
    assert not (models_root / "calls").exists()


async def test_uninstall_returns_409_when_models_folder_is_a_symlink(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    link = tmp_path / "models"
    link.symlink_to(outside)
    store = ModelStore(link, catalog(mlx=False), [])
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        r = await c.post("/models/uninstall")
    assert r.status_code == 409
    assert "models" in r.json()["detail"]
    assert (outside / "keep.txt").read_text() == "keep"


async def test_install_returns_502_naming_the_model_and_reason_on_failure(tmp_path):
    fetcher = [sys.executable, str(Path(__file__).parent / "stub_fetcher.py")]
    models_root = tmp_path / "models"
    models_root.mkdir()
    (models_root / "bge-m3.fail").write_text("no network", encoding="utf-8")
    store = ModelStore(models_root, catalog(mlx=False), fetcher)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        models=store,
    )
    async with _client(app) as c:
        r = await c.post("/models/install", json={"purpose": "all"})
    assert r.status_code == 502
    assert r.json() == {"detail": "could not install bge-m3: no network"}


async def test_staging_cleanup(tmp_path):
    import fcntl
    import os

    from groundly_contracts.rag import RagFile
    from groundly_rag.staging import SnapshotMismatch, snapshot, workspace

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    original = corpus / "notes.md"
    before = b"# Notes\n\nverified bytes\n"
    original.write_bytes(before)
    sha = _sha(original)
    rag_file = RagFile(source="lec", path=str(original), relative_path="notes.md", sha256=sha)

    # 1. Normal exit cleans up the staging workspace and per-file directory.
    staging_root = tmp_path / "staging"
    with workspace(staging_root) as work:
        assert work.is_dir()
        with snapshot(rag_file, work) as staged:
            assert staged.exists()
            assert staged != original
            assert staged.name == original.name
            assert staged.read_bytes() == before
        assert list(work.glob("f-*")) == []
    assert list(staging_root.iterdir()) == []

    # 2. Cancellation (and arbitrary exception inside extraction) cleans up.
    with (
        pytest.raises(asyncio.CancelledError),
        workspace(staging_root) as work,
        snapshot(rag_file, work) as staged,
    ):
        assert staged.exists()
        raise asyncio.CancelledError()
    assert list(staging_root.iterdir()) == []

    # 3. Digest mismatch cleans up and raises SnapshotMismatch.
    bad_file = RagFile(source="lec", path=str(original), relative_path="notes.md", sha256="0" * 64)
    with workspace(staging_root) as work:
        with pytest.raises(SnapshotMismatch), snapshot(bad_file, work):
            pass
        assert list(work.glob("f-*")) == []
    assert list(staging_root.iterdir()) == []

    # 4. Storage failure on staging write fails without falling back to the original path.
    home_ro = tmp_path / "home_ro"
    (home_ro / "staging").mkdir(parents=True)
    app_ro = create_app(
        token="t",
        home=home_ro,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    (home_ro / "staging").chmod(0o500)
    try:
        async with _client(app_ro) as c:
            out = _outcomes(
                await c.post(
                    "/index",
                    json=_body(
                        "s", [{"source": "lec", "path": str(original), "relative_path": "notes.md"}]
                    ),
                )
            )
        assert out[0]["status"] == "failed"
    finally:
        (home_ro / "staging").chmod(0o700)

    # 5. Stale abandoned directories are reaped, while a live concurrent owner is preserved.
    stale_dir = staging_root / "op-stale"
    stale_dir.mkdir(parents=True)
    (stale_dir / ".lock").write_text("")
    (stale_dir / "leftover.md").write_text("stale")

    live_dir = staging_root / "op-live"
    live_dir.mkdir(parents=True)
    live_lock = os.open(live_dir / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(live_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        (live_dir / "active.md").write_text("live")
        with workspace(staging_root):
            assert not stale_dir.exists()
            assert live_dir.exists() and (live_dir / "active.md").exists()
    finally:
        fcntl.flock(live_lock, fcntl.LOCK_UN)
        os.close(live_lock)

    # 6. Unsafe links inside staging root or pointing outside are rejected and never followed.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")

    linked_entry = staging_root / "op-link"
    linked_entry.symlink_to(outside, target_is_directory=True)
    with workspace(staging_root):
        assert linked_entry.is_symlink()
    assert (outside / "keep.txt").read_text() == "keep"
    linked_entry.unlink()

    linked_root = tmp_path / "linked_staging"
    linked_root.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError), workspace(linked_root):
        pass
    assert (outside / "keep.txt").read_text() == "keep"

    assert original.read_bytes() == before


async def test_staging_flush_failure_and_extractor_oserror(tmp_path, monkeypatch, stub_chunker):
    import errno
    import os

    from groundly_contracts.rag import RagFile
    from groundly_rag.staging import StagingWriteError, snapshot, workspace

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    original = corpus / "small.md"
    original.write_bytes(b"small")
    rag_file = RagFile(
        source="lec", path=str(original), relative_path="small.md", sha256=_sha(original)
    )

    # Write/close-time ENOSPC on a small file raises StagingWriteError (never overwritten on close).
    real_fdopen = os.fdopen

    class _FailingWriteWriter:
        def __init__(self, inner):
            self._inner = inner

        def write(self, _data):
            raise OSError(errno.ENOSPC, "No space left on device")

        def close(self):
            self._inner.close()
            raise OSError(errno.ENOSPC, "No space left on device")

    def fdopen_with_failing_write(fd, mode="r", *args, **kwargs):
        fh = real_fdopen(fd, mode, *args, **kwargs)
        if mode == "wb":
            return _FailingWriteWriter(fh)
        return fh

    monkeypatch.setattr(os, "fdopen", fdopen_with_failing_write)
    staging_root = tmp_path / "staging"
    with workspace(staging_root) as work:
        with pytest.raises(StagingWriteError), snapshot(rag_file, work):
            pass
        assert list(work.glob("f-*")) == []

    # Close-only ENOSPC (after write succeeds) also raises StagingWriteError.
    class _FailingCloseWriter:
        def __init__(self, inner):
            self._inner = inner

        def write(self, data):
            return self._inner.write(data)

        def close(self):
            self._inner.close()
            raise OSError(errno.ENOSPC, "No space left on device")

    def fdopen_with_failing_close(fd, mode="r", *args, **kwargs):
        fh = real_fdopen(fd, mode, *args, **kwargs)
        if mode == "wb":
            return _FailingCloseWriter(fh)
        return fh

    monkeypatch.setattr(os, "fdopen", fdopen_with_failing_close)
    with workspace(staging_root) as work:
        with pytest.raises(StagingWriteError), snapshot(rag_file, work):
            pass
        assert list(work.glob("f-*")) == []

    # Through /index, flush failure reports "cannot stage the file", not "cannot read the file".
    app = create_app(
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with _client(app) as c:
        [out] = _outcomes(
            await c.post(
                "/index",
                json=_body(
                    "s", [{"source": "lec", "path": str(original), "relative_path": "small.md"}]
                ),
            )
        )
    assert out["status"] == "failed" and "cannot stage the file" in out["error"]
    monkeypatch.undo()

    # An OSError from SubprocessExtractor.__exit__ must not re-emit failed outcomes or drop chunks.
    class _FailingExitExtractor:
        reader = "docling"
        max_pages = 2000
        max_image_pixels = 100_000_000

        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def extract_document(self, _path, key, output, *, validate: bool = True):
            from groundly_rag.document import Block, Locator, Page
            from groundly_rag.document_io import write_document

            pages = [
                Page(
                    ordinal=0,
                    physical_page=1,
                    blocks=(
                        Block(
                            kind="paragraph",
                            text="small",
                            heading_path=(),
                            order=0,
                            locator=Locator(page=1),
                        ),
                    ),
                )
            ]
            with output.open("wb") as fh:
                write_document(fh, key, pages)

        def __exit__(self, *_args):
            raise OSError(errno.EIO, "worker close failed")

    monkeypatch.setattr(rag_app, "SubprocessExtractor", _FailingExitExtractor)
    app2 = create_app(
        token="t",
        home=tmp_path / "home2",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        extra_presets=[StubDefault(stub_chunker)],
    )
    async with _client(app2) as c:
        resp = await c.post(
            "/index",
            json=_body(
                "s", [{"source": "lec", "path": str(original), "relative_path": "small.md"}]
            ),
        )
        events = _lines(resp)
        assert len(events) == 1
        assert events[0]["status"] == "indexed"
        indexed = (
            await c.post("/indexed", json={"subject": "s", "representation": "default"})
        ).json()["files"]
        assert len(indexed) == 1


def test_cancel_finishes_current_file_only(tmp_path, stub_chunker):
    from groundly_contracts.rag import RagFile, RagFileOutcome, RagIndexDone, RagIndexRequest
    from groundly_rag.pipeline import IndexPipeline

    emb = _Blocks()
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first file body", encoding="utf-8")
    second.write_text("second file body", encoding="utf-8")

    files = [
        RagFile(source="lec", path=str(first), relative_path="first.txt", sha256=_sha(first)),
        RagFile(source="lec", path=str(second), relative_path="second.txt", sha256=_sha(second)),
    ]
    req = RagIndexRequest(
        representation="default", subject="demo", operation="op-cancel-pipe", files=files
    )
    store = IndexStore(tmp_path / "index.db")
    stop = threading.Event()
    pipeline = IndexPipeline(
        staging_root=tmp_path / "staging",
        store=store,
        embedder=emb,
        chunker=stub_chunker,
        extractor_argv=STUB,
    )

    events = []
    reader_done = threading.Event()

    def _consume():
        try:
            events.extend(pipeline.run(req, stop))
        finally:
            reader_done.set()

    t = threading.Thread(target=_consume)
    t.start()
    assert emb.entered.wait(timeout=5)
    stop.set()
    emb.release.set()
    assert reader_done.wait(timeout=10)
    t.join(timeout=5)
    store.close()

    outcomes = [e for e in events if isinstance(e, RagFileOutcome)]
    done = events[-1]
    assert isinstance(done, RagIndexDone)
    committed = [o.relative_path for o in outcomes if o.status == "indexed"]
    assert committed == ["first.txt"]
    assert done.cancelled is True

    check_store = IndexStore(tmp_path / "index.db", read_only=True)
    try:
        assert [f.relative_path for f in check_store.indexed()] == ["first.txt"]
    finally:
        check_store.close()


def test_next_file_recovery_after_parser_failure(tmp_path, stub_chunker):
    from groundly_contracts.rag import RagFile, RagFileOutcome, RagIndexDone, RagIndexRequest
    from groundly_rag.pipeline import IndexPipeline

    bad = tmp_path / "crash.pdf"
    good = tmp_path / "ok.txt"
    bad.write_bytes(b"%PDF-1.4")
    good.write_text("recovered plain text", encoding="utf-8")

    files = [
        RagFile(source="lec", path=str(bad), relative_path="crash.pdf", sha256=_sha(bad)),
        RagFile(source="lec", path=str(good), relative_path="ok.txt", sha256=_sha(good)),
    ]
    req = RagIndexRequest(
        representation="default", subject="demo", operation="op-recover-1", files=files
    )
    store = IndexStore(tmp_path / "index.db")
    pipeline = IndexPipeline(
        staging_root=tmp_path / "staging",
        store=store,
        embedder=HashEmbedder(),
        chunker=stub_chunker,
        extractor_argv=STUB,
    )
    events = list(pipeline.run(req, threading.Event()))
    store.close()

    outcomes = [e for e in events if isinstance(e, RagFileOutcome)]
    assert [(o.relative_path, o.status) for o in outcomes] == [
        ("crash.pdf", "failed"),
        ("ok.txt", "indexed"),
    ]
    assert events[-1] == RagIndexDone(done=True, cancelled=False)


def test_pipeline_validates_once_and_closes_extractor_on_invalid_document(
    tmp_path, monkeypatch, stub_chunker
):
    from groundly_contracts.rag import RagFile, RagIndexRequest
    from groundly_rag import pipeline as rag_pipeline
    from groundly_rag import staging
    from groundly_rag.extraction import extract as rag_extract
    from groundly_rag.extraction.extract import SubprocessExtractor
    from groundly_rag.extraction_cache import ExtractionCache
    from groundly_rag.pipeline import IndexPipeline

    note = tmp_path / "note.txt"
    note.write_text("cold miss single validation pass", encoding="utf-8")
    rag_file = RagFile(source="lec", path=str(note), relative_path="note.txt", sha256=_sha(note))

    extract_read_calls = 0
    pipeline_read_calls = 0
    real_extract_read = rag_extract.read_document
    real_pipeline_read = rag_pipeline.read_document

    def _count_extract_read(*args, **kwargs):
        nonlocal extract_read_calls
        extract_read_calls += 1
        return real_extract_read(*args, **kwargs)

    def _count_pipeline_read(*args, **kwargs):
        nonlocal pipeline_read_calls
        pipeline_read_calls += 1
        return real_pipeline_read(*args, **kwargs)

    monkeypatch.setattr(rag_extract, "read_document", _count_extract_read)
    monkeypatch.setattr(rag_pipeline, "read_document", _count_pipeline_read)

    seen_validate_args: list[object] = []

    class _RecordingExtractor(SubprocessExtractor):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.close_calls = 0

        def extract_document(self, path: Path, key, output: Path, **kwargs) -> None:
            seen_validate_args.append(kwargs.get("validate", "<missing>"))
            super().extract_document(path, key, output, **kwargs)

        def close(self) -> None:
            self.close_calls += 1
            super().close()

    cache = ExtractionCache(tmp_path / "subjects" / "demo" / "extraction-cache")
    store = IndexStore(tmp_path / "index.db")
    try:
        pipeline = IndexPipeline(
            staging_root=tmp_path / "staging",
            store=store,
            embedder=HashEmbedder(),
            chunker=stub_chunker,
            extractor_argv=STUB,
            extractor_factory=lambda: _RecordingExtractor(argv=STUB),
            cache=cache,
        )
        events = list(
            pipeline.run(
                RagIndexRequest(
                    representation="default",
                    subject="demo",
                    operation="op-single-val",
                    files=[rag_file],
                ),
                threading.Event(),
            )
        )
        assert events[0].status == "indexed"
        assert seen_validate_args == [False]
        assert extract_read_calls == 0
        assert pipeline_read_calls == 2

        # When extract_document with validate=False emits an invalid stream,
        # _extract_and_validate catches InvalidDocument and closes the active extractor.
        bad_worker = tmp_path / "bad_worker.py"
        bad_worker.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "from groundly_rag.lifeline import parent_requests\n"
            "for line in parent_requests(sys.stdin):\n"
            "    req = json.loads(line)\n"
            "    Path(req['out']).write_bytes(b'corrupt-stream')\n"
            "    sys.stdout.write(json.dumps({'status': 'ok', 'v': req.get('v')}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        bad_note = tmp_path / "bad_note.txt"
        bad_note.write_text("corrupt extraction output", encoding="utf-8")
        bad_file = RagFile(
            source="lec", path=str(bad_note), relative_path="bad_note.txt", sha256=_sha(bad_note)
        )
        bad_extractor = _RecordingExtractor(argv=[sys.executable, str(bad_worker)])
        try:
            with staging.workspace(tmp_path / "staging") as work:
                out = pipeline.index_one(bad_file, 1, extractor=bad_extractor, work=work)
        finally:
            bad_extractor.close()
        assert out.status == "failed"
        assert out.error is not None and out.error.startswith("parser failed:")
        # Once inside _extract_and_validate on InvalidDocument, once in finally above.
        assert bad_extractor.close_calls == 2
    finally:
        store.close()


async def test_index_loads_docling_path_and_chunker_off_event_loop(
    tmp_path, monkeypatch, stub_chunker
):
    loop_thread = threading.current_thread()
    path_threads: list[threading.Thread] = []
    chunker_threads: list[threading.Thread] = []

    docling_dir = tmp_path / "models" / "docling"
    docling_dir.mkdir(parents=True)

    def _fake_path(self, name: str) -> Path:
        path_threads.append(threading.current_thread())
        assert name == "docling"
        return docling_dir

    def _fake_tokenizer(docling: Path):
        chunker_threads.append(threading.current_thread())
        assert docling == docling_dir
        return OfflineTokenizer()

    monkeypatch.setattr(ModelStore, "path", _fake_path)
    monkeypatch.setattr(rag_app, "load_tokenizer", _fake_tokenizer)

    store = ModelStore(tmp_path / "models", catalog(mlx=False), [])
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        models=store,
        extra_presets=[StubDefault(stub_chunker)],
    )
    async with _client(app) as c:
        r = await c.post("/index", json=_body("demo", [], operation="op-threadpool1"))
    assert r.status_code == 200
    assert path_threads and all(t is not loop_thread for t in path_threads)
    assert chunker_threads and all(t is not loop_thread for t in chunker_threads)


# -- transfers -----------------------------------------------------------------------------


def _transfer_app(home, **kwargs):
    app = create_app(token="t", home=home, **kwargs)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


def _built_index(home):
    emb = HashEmbedder()
    store = IndexStore(home / "subjects/apd/representations/default/index.db")
    chunks = [ChunkData(text="round robin", heading_path="1", page=1, token_count=2)]
    store.replace_file("lec", "a.pdf", "a" * 64, chunks, emb.encode(["round robin"]))
    store.close()


def _transfer_request(route, root, /, **over):
    folder, staged = root / "transfers/export-1", root / "transfers/import-1"
    files = [{"source": "lec", "relative_path": "a.pdf", "sha256": "a" * 64}]
    bodies = {
        "export": {"subject": "apd", "representation": "default", "folder": str(folder)}
        | {"files": files},
        "build": {
            "operation": "op-build-1",
            "home": str(staged),
            "subject": "apd2",
            "representation": "default",
            "folder": str(folder),
            "files": files,
            "model": pins.EMBEDDING_MODEL,
            "revision": pins.HF_REVISION,
            "dimensions": pins.EMBEDDING_DIM,
            "kind": "classic-rag",
        },
        "citations": {"home": str(staged), "subject": "apd2", "representation": "default"}
        | {"file": files[0], "citations": []},
    }
    url = "/citations" if route == "citations" else f"/transfer/{route}"
    return url, bodies[route] | over


def _transfer_home(home):
    _built_index(home)
    for name in ("transfers/export-1", "transfers/import-1", "staging/op-x"):
        (home / name).mkdir(parents=True)


@pytest.mark.parametrize("where", ["outside", "staging", "dots", "link", "root"])
@pytest.mark.parametrize(
    ("route", "field"),
    [
        ("export", "folder"),
        ("build", "folder"),
        ("build", "home"),
        ("citations", "home"),
    ],
)
async def test_the_transfer_routes_refuse_a_folder_outside_transfers(tmp_path, route, field, where):
    home, outside = tmp_path / "home", tmp_path / "outside"
    outside.mkdir()
    _transfer_home(home)
    (home / "transfers/linked").symlink_to(outside, target_is_directory=True)
    path = {
        "outside": str(outside),
        "staging": str(home / "staging/op-x"),
        "dots": f"{home}/transfers/export-1/../../staging/op-x",
        "link": str(home / "transfers/linked"),
        "root": str(home / "transfers"),
    }[where]
    before = sorted(tmp_path.rglob("*"))
    url, body = _transfer_request(route, home, **{field: path})
    async with _transfer_app(home) as c:
        reply = await c.post(url, json=body)
    assert reply.status_code == 409, reply.text
    assert "transfers" in reply.json()["detail"]
    assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("staged", [False, True])
async def test_a_lookup_in_a_missing_index_is_a_404(tmp_path, staged):
    (tmp_path / "transfers/import-1").mkdir(parents=True)
    url, body = _transfer_request("citations", tmp_path)
    if not staged:
        del body["home"]
    async with _transfer_app(tmp_path) as c:
        reply = await c.post(url, json=body)
    assert (reply.status_code, reply.json()["detail"]) == (404, "subject apd2 has no index")


async def test_an_export_is_refused_while_the_subject_is_being_indexed(tmp_path):
    emb = _Blocks()
    home = tmp_path / "home"
    (home / "transfers/export-1").mkdir(parents=True)
    note = tmp_path / "a.txt"
    note.write_text("notes about scheduling")
    app = create_app(
        token="t", home=home, embedder=emb, reranker=OverlapReranker(), extractor_argv=STUB
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [{"source": "lec", "path": str(note), "relative_path": "a.txt"}]
        task = asyncio.create_task(c.post("/index", json=_body("apd", files)))
        await asyncio.to_thread(emb.entered.wait, 10)
        url, body = _transfer_request("export", home)
        reply = await c.post(url, json=body)
        emb.release.set()
        await task
    assert (reply.status_code, reply.json()["detail"]) == (409, "subject apd is being indexed")


async def test_a_build_shows_as_work_until_its_thread_ends(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _transfer_home(home)
    entered, release = threading.Event(), threading.Event()
    replace = IndexStore.replace_staged

    def slow(self, file, path):
        entered.set()
        assert release.wait(10)
        replace(self, file, path)

    async with _transfer_app(home) as c:
        url, body = _transfer_request("export", home)
        assert (await c.post(url, json=body)).status_code == 200
        monkeypatch.setattr(IndexStore, "replace_staged", slow)
        url, body = _transfer_request("build", home)
        task = asyncio.create_task(c.post(url, json=body))
        await asyncio.to_thread(entered.wait, 10)
        working = ["importing for apd2"]
        assert (await c.get("/health")).json()["working"] == working
        task.cancel()
        await asyncio.sleep(0.05)
        assert (await c.get("/health")).json()["working"] == working
        cancel = await c.post("/index/op-build-1/cancel")
        assert cancel.json() == {"found": True}
        release.set()
        for _ in range(500):
            if not (await c.get("/health")).json()["working"]:
                break
            await asyncio.sleep(0.01)
        assert (await c.get("/health")).json()["working"] == []
        assert (await c.post("/index/op-build-1/cancel")).json() == {"found": False}
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_an_export_of_a_subject_without_an_index_is_a_404_the_client_reads_as_index_not_built(
    tmp_path,
):
    (tmp_path / "transfers/export-1").mkdir(parents=True)
    url, body = _transfer_request("export", tmp_path)
    async with _transfer_app(tmp_path) as c:
        assert (await c.post(url, json=body)).status_code == 404
        with pytest.raises(IndexNotBuilt):
            await HttpRag(FixedWorker(c)).export_passages(RagTransferExportRequest(**body))


async def test_no_model_is_loaded_by_a_transfer(tmp_path):
    class _Fails:
        loaded = False

        def __getattr__(self, name):
            raise AssertionError("a transfer loaded a model")

    _transfer_home(tmp_path)
    async with _transfer_app(tmp_path, embedder=_Fails(), reranker=_Fails()) as c:
        for route in ("export", "build", "citations"):
            url, body = _transfer_request(route, tmp_path)
            reply = await c.post(url, json=body)
            assert reply.status_code == 200, reply.text
        assert (await c.get("/health")).json()["loaded"] == []


async def test_searches_at_the_same_time_do_not_share_their_lists(tmp_path, cached_models):
    both = threading.Barrier(2, timeout=10)

    class Together(HashEmbedder):
        """Holds each query until the other has arrived, so both search at once."""

        def encode(self, texts):
            if texts == ["quantum"]:
                both.wait()
            return super().encode(texts)

    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=Together(),
        reranker=OverlapReranker(),
    )
    files = []
    for name in ("kept.md", "left.md"):
        (tmp_path / name).write_text(f"quantum notes of {name}")
        files.append({"source": "x", "path": str(tmp_path / name), "relative_path": name})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        _outcomes(await c.post("/index", json=_body("s", files)))
        query = {"subject": "s", "representation": "default", "query": "quantum"}
        leaving = {**query, "leave_out": [{"source": "x", "relative_path": "left.md"}]}
        for _ in range(20):
            replies = await asyncio.gather(
                c.post("/search", json=leaving), c.post("/search", json=query)
            )
            found = [sorted(h["relative_path"] for h in r.json()["hits"]) for r in replies]
            assert found == [["kept.md"], ["kept.md", "left.md"]]


async def _indexed_note(client, home, subject="os"):
    """One indexed note with a cached extraction of its own."""
    note = home / "gone.txt"
    note.write_text("round robin quantum")
    body = _body(subject, [{"source": "x", "path": str(note), "relative_path": "gone.txt"}])
    assert _outcomes(await client.post("/index", json=body))[0]["status"] == "indexed"


def _prune(subject="os", removed=("gone.txt",)):
    removed = [{"source": "x", "relative_path": n} for n in removed]
    return {"subject": subject, "current": [], "removed": removed}


def _stored(home, subject="os"):
    path = home / "subjects" / subject / "representations" / "default" / "index.db"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute("SELECT relative_path FROM chunks")]


def _cache_entries(home, subject="os"):
    return list((home / "subjects" / subject / "extraction-cache").rglob("*.zst"))


def _stub_app(home):
    return create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )


async def test_prune_deletes_passages_of_removed_files(tmp_path):
    async with _client(_stub_app(tmp_path)) as c:
        await _indexed_note(c, tmp_path)
        assert _stored(tmp_path) == ["gone.txt"]
        response = await c.post("/cache/prune", json=_prune())
        assert response.json() == {"warnings": []}
        hits = (
            await c.post(
                "/search", json={"subject": "os", "representation": "default", "query": "quantum"}
            )
        ).json()
    assert _stored(tmp_path) == [] and hits["hits"] == []
    assert _cache_entries(tmp_path) == []


async def test_prune_without_an_index_creates_none(tmp_path):
    async with _client(_stub_app(tmp_path)) as c:
        response = await c.post("/cache/prune", json=_prune())
        assert response.json() == {"warnings": []}
    assert not list(tmp_path.rglob("index.db"))
    assert not (tmp_path / "subjects/os/representations").exists()


async def test_prune_works_when_the_cache_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(ExtractionCache, "available", False)
    async with _client(_stub_app(tmp_path)) as c:
        await _indexed_note(c, tmp_path)
        response = await c.post("/cache/prune", json=_prune())
        assert response.json() == {"warnings": []}
    assert _stored(tmp_path) == []


@pytest.mark.parametrize("why", ["locked", "another representation"])
async def test_a_failed_deletion_is_a_warning_and_the_cache_is_still_pruned(tmp_path, why, caplog):
    async with _client(_stub_app(tmp_path)) as c:
        await _indexed_note(c, tmp_path)
        folder = tmp_path / "subjects/os/representations/default"
        assert _cache_entries(tmp_path)
        lock = sqlite3.connect(folder / "index.db", isolation_level=None)
        try:
            if why == "locked":
                lock.execute("BEGIN IMMEDIATE")
            else:
                manifest = json.loads((folder / "manifest.json").read_text())
                manifest["id"] = "graph"
                (folder / "manifest.json").write_text(json.dumps(manifest))
            response = await c.post("/cache/prune", json=_prune())
        finally:
            lock.close()
    assert response.status_code == 200
    assert response.json() == {"warnings": ["prune_failed"]}
    assert _stored(tmp_path) == ["gone.txt"]
    assert _cache_entries(tmp_path) == []
    assert "gone.txt" not in caplog.text


@pytest.mark.parametrize("suffix", [".pdf", ".txt"])
@pytest.mark.parametrize("fault", ["gone", "unreadable", "a folder"])
async def test_a_file_gone_before_rag_opens_it_fails(tmp_path, suffix, fault):
    if fault == "unreadable" and (sys.platform == "win32" or os.geteuid() == 0):
        pytest.skip("cannot take read permission away here")
    path = tmp_path / f"note{suffix}"
    if fault == "unreadable":
        path.write_text("round robin")
    elif fault == "a folder":
        path.mkdir()
    cause = {
        "gone": "No such file or directory",
        "unreadable": "Permission denied",
        "a folder": "not a regular file",
    }[fault]
    body = _body("os", [{"source": "x", "path": str(path), "relative_path": path.name}])
    if fault == "unreadable":
        path.chmod(0)  # after the scan's digest was taken
    try:
        async with _client(_stub_app(tmp_path)) as c:
            [file] = _outcomes(await c.post("/index", json=body))
    finally:
        if fault == "unreadable":
            path.chmod(0o600)
    assert (file["status"], file["error"]) == ("failed", f"cannot read the file — {cause}")


async def test_a_text_file_whose_read_fails_is_failed_not_skipped(tmp_path, monkeypatch):
    class Broken(io.BytesIO):
        def read(self, *args):
            raise OSError(errno.EIO, "Input/output error")

    class Os:
        def __getattr__(self, name):
            return getattr(os, name)

        def fdopen(self, fd, *args):
            os.close(fd)
            return Broken()

    monkeypatch.setattr(formats, "os", Os())
    body = _body("os", _notes(tmp_path, "a.txt"))
    async with _client(_stub_app(tmp_path)) as c:
        [file] = _outcomes(await c.post("/index", json=body))
    assert (file["status"], file["error"]) == (
        "failed",
        "cannot read the file — Input/output error",
    )


_SETTINGS = {
    "profile": "rrf",
    "channels": ["dense", "sparse", "bm25"],
    "depth": 50,
    "fusion": "rrf",
    "rerank_pool": 12,
}
_UNKNOWN_PROFILE = "unknown profile \u2014 use one of: "


def _one_passage(home, subject="s"):
    """An index of one passage, written without a run."""
    store = IndexStore(home / "subjects" / subject / "representations" / "default" / "index.db")
    chunk = ChunkData("round robin quantum", None, 1, 5)
    store.replace_file("lec", "a.md", "a" * 64, [chunk], HashEmbedder().encode([chunk.text]))
    store.conn.close()


@pytest.mark.parametrize(
    ("options", "pool"),
    [({}, 12), ({"k": 20}, 20), ({"rerank": False}, None)],
    ids=["default", "k above the pool", "no reranking"],
)
async def test_a_search_reports_its_settings(rag, tmp_path, options, pool):
    _one_passage(tmp_path)
    r = await rag.post(
        "/search", json={"subject": "s", "representation": "default", "query": "quantum", **options}
    )
    assert r.json()["settings"] == _SETTINGS | {"rerank_pool": pool}, r.text


class _EnsuredStore(ModelStore):
    def __init__(self, root) -> None:
        super().__init__(root, catalog(mlx=False), [])
        self.ensured: list[list[str]] = []

    def ensure(self, names) -> None:
        self.ensured.append(list(names))


@pytest.mark.parametrize("indexed", [True, False], ids=["indexed", "no index"])
@pytest.mark.parametrize("name", ["nope", ""], ids=["nope", "empty"])
async def test_an_unknown_profile_is_refused_before_anything_else(tmp_path, name, indexed):
    if indexed:
        _one_passage(tmp_path)
    store = _EnsuredStore(tmp_path / "models")
    # Its own embedder and reranker: a search that got this far would ask for their models.
    app = create_app(token="t", home=tmp_path, models=store, extractor_argv=STUB)
    async with _client(app) as c:
        r = await c.post(
            "/search",
            json={"subject": "s", "representation": "default", "query": "x", "profile": name},
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == _UNKNOWN_PROFILE + ", ".join(METHODS)
    assert store.ensured == []


async def test_a_known_profile_without_an_index_is_404(rag):
    r = await rag.post(
        "/search",
        json={"subject": "nope", "representation": "default", "query": "x", "profile": "rrf"},
    )
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index", r.text


async def test_every_profile_answers_a_query_of_only_signs(rag, tmp_path):
    _one_passage(tmp_path)
    for name in METHODS:
        body = {
            "subject": "s",
            "representation": "default",
            "query": "!!!",
            "profile": name,
            "explain": True,
        }
        r = await rag.post("/search", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["settings"]["profile"] == name
        assert r.json()["hits"]
        assert all(hit["explain"]["channels"]["bm25"] is None for hit in r.json()["hits"])


async def test_an_explained_search_can_find_nothing(rag, tmp_path):
    _one_passage(tmp_path)
    body = {
        "subject": "s",
        "representation": "default",
        "query": "quantum",
        "explain": True,
        "leave_out": [{"source": "lec", "relative_path": "a.md"}],
    }
    r = await rag.post("/search", json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {"hits": [], "settings": _SETTINGS}


GONE = ("echo-gone.txt",)


def _index_folder(home, name):
    return home / "subjects/os/representations" / name


async def _two_indexes(client, home):
    """The indexes `by-line` and `default` of one course, each holding the same two notes."""
    files = []
    for name, text in (
        ("echo-gone.txt", "quokkasaurus quantum\n" * 400),
        ("echo-kept.txt", "round robin"),
    ):
        note = home / name
        note.write_text(text)
        files.append({"source": "x", "path": str(note), "relative_path": name})
    for number, representation in enumerate(("by-line", "default")):
        body = _body("os", files, f"op-{number:05}") | {"representation": representation}
        done = _outcomes(await client.post("/index", json=body))
        assert [out["status"] for out in done] == ["indexed", "indexed"]


def _bytes(home, name):
    return b"".join(p.read_bytes() for p in _index_folder(home, name).glob("index.db*")).lower()


def _held(home, name):
    path = _index_folder(home, name) / "index.db"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return sorted({r[0] for r in conn.execute("SELECT relative_path FROM chunks")})


def _edit_manifest(folder, **changes):
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | changes))


def _earlier_schema(folder):
    with contextlib.closing(sqlite3.connect(folder / "index.db")) as conn:
        conn.execute("PRAGMA user_version = 7")


def _newer_schema(folder):
    with contextlib.closing(sqlite3.connect(folder / "index.db")) as conn:
        conn.execute("PRAGMA user_version = 999")


def _two_index_app(home):
    return create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        extra_presets=(BY_LINE,),
    )


def _search_in(client, representation):
    body = {"subject": "os", "representation": representation, "query": "round"}
    return client.post("/search", json=body)


async def test_cleanup_reaches_every_index(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        other = {"chunker": "lines", "version": 99, "settings": {}}
        _edit_manifest(_index_folder(tmp_path, "by-line"), built_with=other)
        names = ("by-line", "default")
        manifests = [(_index_folder(tmp_path, n) / "manifest.json").read_bytes() for n in names]
        assert all(b"quokkasaurus" in _bytes(tmp_path, n) for n in names)
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": []}
    for name, manifest in zip(names, manifests, strict=True):
        folder = _index_folder(tmp_path, name)
        assert b"quokkasaurus" not in _bytes(tmp_path, name), name
        assert _held(tmp_path, name) == ["echo-kept.txt"]
        assert (folder / "manifest.json").read_bytes() == manifest


@pytest.mark.parametrize("removed", [GONE, ()], ids=["removed", "nothing-removed"])
@pytest.mark.parametrize(
    "broken",
    [_earlier_schema, lambda folder: _edit_manifest(folder, hf_revision="0" * 40)],
    ids=["schema", "revision"],
)
async def test_cleanup_deletes_an_index_it_cannot_search(tmp_path, broken, removed):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        broken(_index_folder(tmp_path, "by-line"))
        response = await c.post("/cache/prune", json=_prune(removed=removed))
        assert response.json() == {"warnings": []}
        assert not _index_folder(tmp_path, "by-line").exists()
        assert (await _search_in(c, "by-line")).status_code == 404
        assert (await _search_in(c, "default")).json()["hits"]


async def test_cleanup_skips_a_stray_file(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        stray = _index_folder(tmp_path, ".DS_Store")
        stray.write_bytes(b"stray")
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": []}
    assert stray.read_bytes() == b"stray"


def _linked_away(folder, elsewhere):
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere, target_is_directory=True)


def _files_under(folder):
    """Every file's bytes, but for SQLite's own shared-memory and log files."""
    return {
        p.relative_to(folder): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and not p.name.endswith(("-shm", "-wal"))
    }


@pytest.mark.parametrize("foreign", ["newer", "kind", "linked-index", "linked-representations"])
async def test_cleanup_leaves_another_owners_index(tmp_path, foreign):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        folder = _index_folder(tmp_path, "by-line")
        untouched = folder
        if foreign == "newer":
            _newer_schema(folder)
        elif foreign == "kind":
            _edit_manifest(folder, kind="graph")
        elif foreign == "linked-index":
            untouched = tmp_path / "elsewhere"
            _linked_away(folder, untouched)
        else:
            _earlier_schema(folder)
            untouched = tmp_path / "elsewhere"
            _linked_away(folder.parent, untouched)
        before = _files_under(untouched)
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": ["prune_failed"]}
    assert _files_under(untouched) == before
    if foreign != "linked-representations":
        assert _held(tmp_path, "default") == ["echo-kept.txt"]


async def test_cleanup_reaches_the_others_when_default_is_linked(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        elsewhere = tmp_path / "elsewhere"
        _linked_away(_index_folder(tmp_path, "default"), elsewhere)
        before = _files_under(elsewhere)
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": ["prune_failed"]}
    assert _files_under(elsewhere) == before
    assert _held(tmp_path, "by-line") == ["echo-kept.txt"]


def _as_an_earlier_build_left_it(home):
    """The `default` index of `os`, with `echo-gone.txt` deleted from it without wiping."""
    path = _index_folder(home, "default") / "index.db"
    with contextlib.closing(IndexStore(path)) as store:
        store.conn.execute("PRAGMA secure_delete=OFF")
        store.remove_files([("x", "echo-gone.txt")])
        store.conn.execute("PRAGMA application_id = 0")
    assert b"quokkasaurus" in _bytes(home, "default")


def _marked_clean(home):
    path = _index_folder(home, "default") / "index.db"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA application_id").fetchone()[0] == CLEAN


async def test_cleanup_wipes_what_an_earlier_build_left(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        _as_an_earlier_build_left_it(tmp_path)
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": []}
    assert b"quokkasaurus" not in _bytes(tmp_path, "default")
    assert _marked_clean(tmp_path)


class _HeldReranker(OverlapReranker):
    def __init__(self):
        super().__init__()
        self.entered, self.go = threading.Event(), threading.Event()

    def compute_score(self, pairs):
        self.entered.set()
        assert self.go.wait(30)
        return super().compute_score(pairs)


async def test_cleanup_during_a_search_leaves_no_removed_text(tmp_path):
    reranker = _HeldReranker()
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=reranker,
        extractor_argv=STUB,
        extra_presets=(BY_LINE,),
    )
    async with _client(app) as c:
        await _two_indexes(c, tmp_path)
        search = asyncio.create_task(_search_in(c, "default"))
        try:
            assert await asyncio.to_thread(reranker.entered.wait, 30)
            response = await c.post("/cache/prune", json=_prune(removed=GONE))
            assert response.json() == {"warnings": []}
            assert b"quokkasaurus" not in _bytes(tmp_path, "default")
        finally:
            reranker.go.set()
        assert (await search).status_code == 200


async def _cleaned_at_the_next_try(client, home):
    """The index still answers, is not marked clean, and a later cleanup finishes the work."""
    assert not _marked_clean(home)
    assert (await _search_in(client, "default")).json()["hits"]
    response = await client.post("/cache/prune", json=_prune(removed=GONE))
    assert response.json() == {"warnings": []}
    assert b"quokkasaurus" not in _bytes(home, "default")
    assert _marked_clean(home)


async def test_cleanup_blocked_by_a_reader_warns_and_is_tried_again(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        _as_an_earlier_build_left_it(tmp_path)
        path = _index_folder(tmp_path, "default") / "index.db"
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM files").fetchone()
            response = await c.post("/cache/prune", json=_prune(removed=GONE))
            assert response.json() == {"warnings": ["prune_failed"]}
        await _cleaned_at_the_next_try(c, tmp_path)


async def test_a_reader_also_blocks_the_cleanup_of_a_clean_index(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": []}
        assert _marked_clean(tmp_path)
        path = _index_folder(tmp_path, "default") / "index.db"
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM files").fetchone()
            # Without something in the log that the reader has not seen, nothing blocks.
            with contextlib.closing(sqlite3.connect(path)) as writer, writer:
                writer.execute("INSERT INTO files VALUES ('x', 'later.md', '0')")
            response = await c.post("/cache/prune", json=_prune(removed=GONE))
            assert response.json() == {"warnings": ["prune_failed"]}
        assert _marked_clean(tmp_path)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')",
        "VACUUM",
        "PRAGMA wal_checkpoint",
        "PRAGMA application_id =",
    ],
)
async def test_a_failed_wipe_is_a_warning_and_is_tried_again(tmp_path, monkeypatch, statement):
    class Failing(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith(statement):
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)

    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        _as_an_earlier_build_left_it(tmp_path)
        with monkeypatch.context() as patched:
            patched.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=Failing))
            response = await c.post("/cache/prune", json=_prune(removed=GONE))
        assert response.json() == {"warnings": ["prune_failed"]}
        await _cleaned_at_the_next_try(c, tmp_path)


async def test_one_index_is_deleted_alone(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        cache_dir = tmp_path / "subjects/os/extraction-cache"
        cache_before = _files_under(cache_dir) if cache_dir.exists() else {}
        hits_before = (await _search_in(c, "default")).json()["hits"]

        r = await c.post("/subjects/os/representations/by-line/drop")
        assert (r.status_code, r.json()) == (200, {"subject": "os", "representation": "by-line"})
        assert not _index_folder(tmp_path, "by-line").exists()
        assert (await _search_in(c, "default")).json()["hits"] == hits_before
        assert (_files_under(cache_dir) if cache_dir.exists() else {}) == cache_before


async def test_deleting_a_missing_index_succeeds(tmp_path):
    async with _client(_two_index_app(tmp_path)) as c:
        r = await c.post("/subjects/os/representations/by-line/drop")
        assert (r.status_code, r.json()) == (200, {"subject": "os", "representation": "by-line"})
        assert not (tmp_path / "subjects").exists()


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(_earlier_schema, id="outdated"),
        pytest.param(_newer_schema, id="newer-schema"),
        pytest.param(lambda folder: _edit_manifest(folder, kind="graph"), id="foreign-manifest"),
    ],
)
async def test_an_index_that_cannot_be_searched_is_deleted(tmp_path, broken):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        broken(_index_folder(tmp_path, "by-line"))
        r = await c.post("/subjects/os/representations/by-line/drop")
        assert (r.status_code, r.json()) == (200, {"subject": "os", "representation": "by-line"})
        assert not _index_folder(tmp_path, "by-line").exists()
        assert _held(tmp_path, "default") == ["echo-gone.txt", "echo-kept.txt"]


async def test_deleting_an_index_is_refused_while_the_course_is_indexed(tmp_path):
    emb = _Blocks(on=1)
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=emb,
        reranker=OverlapReranker(),
        extractor_argv=STUB,
        extra_presets=(BY_LINE,),
    )
    async with _client(app) as c:
        task = asyncio.create_task(c.post("/index", json=_body("os", _notes(tmp_path, "a.txt"))))
        try:
            await asyncio.to_thread(emb.entered.wait, 5)
            r = await c.post("/subjects/os/representations/by-line/drop")
            assert (r.status_code, r.json()["detail"]) == (409, "subject os is being indexed")
        finally:
            emb.release.set()
        assert _outcomes(await task)[0]["status"] == "indexed"
        assert (await c.post("/subjects/os/representations/by-line/drop")).status_code == 200


@pytest.mark.parametrize("where", ["representations", "index"])
async def test_deleting_an_index_follows_no_link(tmp_path, where):
    async with _client(_two_index_app(tmp_path)) as c:
        await _two_indexes(c, tmp_path)
        folder = _index_folder(tmp_path, "by-line")
        target = tmp_path / "elsewhere"
        _linked_away(folder.parent if where == "representations" else folder, target)
        before = _files_under(target)

        r = await c.post("/subjects/os/representations/by-line/drop")
        assert r.status_code == 409
        assert _files_under(target) == before

        bad = await c.post("/subjects/os/representations/bad.name/drop")
        assert bad.status_code == 422
        bad_subject = await c.post("/subjects/bad.name/representations/by-line/drop")
        assert bad_subject.status_code == 422


async def test_deleting_an_index_refuses_non_directory_and_leaves_it_untouched(tmp_path):
    target = tmp_path / "subjects/demo/representations/fixed"
    target.parent.mkdir(parents=True)
    target.write_text("not an index directory")

    async with _client(_two_index_app(tmp_path)) as c:
        r = await c.post("/subjects/demo/representations/fixed/drop")
        assert r.status_code == 409
        assert "is not a directory" in r.json()["detail"]
    assert target.read_text() == "not an index directory"


async def test_deleting_an_index_hides_paths_when_rmtree_fails(tmp_path, monkeypatch):
    folder = tmp_path / "subjects/demo/representations/fixed"
    folder.mkdir(parents=True)

    def fail_remove(_path):
        raise OSError(f"Permission denied: '{tmp_path}/secret'")

    monkeypatch.setattr(rag_app.shutil, "rmtree", fail_remove)
    async with _client(_two_index_app(tmp_path)) as c:
        r = await c.post("/subjects/demo/representations/fixed/drop")
        assert r.status_code == 500
        assert str(tmp_path) not in r.json()["detail"]
        assert r.json()["detail"] == "could not delete an index of demo"


@pytest.mark.parametrize("link_rel", ["subjects/demo/representations/fixed", "subjects/demo"])
async def test_deleting_an_index_refuses_reparse_point_detected_by_is_link(
    tmp_path, monkeypatch, link_rel
):
    folder = tmp_path / "subjects/demo/representations/fixed"
    folder.mkdir(parents=True)
    marker = folder / "keep.txt"
    marker.write_text("keep")
    target = tmp_path / link_rel
    real_lstat = Path.lstat

    def fake_lstat(self: Path, *args, **kwargs):
        if self == target:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR,
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
        return real_lstat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    async with _client(_two_index_app(tmp_path)) as c:
        r = await c.post("/subjects/demo/representations/fixed/drop")
        assert r.status_code == 409
        assert "symlink or junction" in r.json()["detail"]
    assert marker.read_text() == "keep"


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
async def test_deleting_an_index_refuses_a_windows_junction(tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("keep")
    parent = tmp_path / "subjects/demo/representations"
    parent.mkdir(parents=True)
    _winapi.CreateJunction(str(outside), str(parent / "fixed"))

    async with _client(_two_index_app(tmp_path)) as c:
        r = await c.post("/subjects/demo/representations/fixed/drop")
        assert r.status_code == 409
        assert "symlink or junction" in r.json()["detail"]
    assert marker.read_text() == "keep"


def _two_passages(home, subject="apd"):
    emb = HashEmbedder()
    store = IndexStore(home / f"subjects/{subject}/representations/default/index.db")
    texts = ["round robin", "shortest job first"]
    chunks = [ChunkData(text=t, heading_path="1", page=1, token_count=2) for t in texts]
    store.replace_file("lec", "a.pdf", "a" * 64, chunks, emb.encode(texts))
    store.close()


@pytest.fixture
def held(monkeypatch):
    """An export stops inside its first passage until `release` is set."""
    entered, release = threading.Event(), threading.Event()

    def loads(text):
        entered.set()
        assert release.wait(10)
        return json.loads(text)

    monkeypatch.setattr(rag_transfer, "json", SimpleNamespace(loads=loads, dumps=json.dumps))
    yield SimpleNamespace(entered=entered, release=release)
    release.set()


def _exporting_home(home):
    _two_passages(home)
    (home / "transfers/export-1").mkdir(parents=True)


async def _held_export(client, home, held, **over):
    url, body = _transfer_request("export", home, **over)
    task = asyncio.create_task(client.post(url, json=body))
    assert await asyncio.to_thread(held.entered.wait, 10)
    return task


_BACKUP = {"operation": "op-backup1"}


def _others(home):
    note = home / "a.txt"
    note.write_text("notes about scheduling")
    files = [{"source": "lec", "path": str(note), "relative_path": "a.txt"}]
    return {
        "index": ("/index", _body("apd", files)),
        "drop": ("/subjects/apd/drop", None),
        "drop index": ("/subjects/apd/representations/default/drop", None),
        "prune": ("/cache/prune", {"subject": "apd", "current": [], "removed": []}),
        "clear": ("/cache/clear", {"subjects": ["apd"]}),
    }


_OTHERS = ["index", "drop", "drop index", "prune", "clear"]


@pytest.mark.parametrize("other", _OTHERS)
async def test_a_backups_export_gives_way(tmp_path, held, other):
    _exporting_home(tmp_path)
    url, body = _others(tmp_path)[other]
    async with _transfer_app(
        tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker(), extractor_argv=STUB
    ) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        request = asyncio.create_task(c.post(url, json=body))
        await asyncio.sleep(0.05)
        assert not request.done()  # it waits for the export's end, off the event loop
        held.release.set()
        reply, exported = await request, await export
    assert reply.status_code == 200, reply.text
    assert (exported.json()["cancelled"], exported.json()["passages"]) == (True, 0)


@pytest.mark.parametrize("other", _OTHERS)
async def test_a_bundles_export_still_refuses_others(tmp_path, held, other):
    _exporting_home(tmp_path)
    url, body = _others(tmp_path)[other]
    async with _transfer_app(tmp_path, extractor_argv=STUB) as c:
        export = await _held_export(c, tmp_path, held)
        reply = await c.post(url, json=body)
        held.release.set()
        exported = await export
    assert (reply.status_code, reply.json()["detail"]) == (409, "subject apd is busy (exporting)")
    assert (exported.json()["cancelled"], exported.json()["passages"]) == (False, 2)


async def test_a_drop_stops_waiting_for_an_export_after_half_a_second(tmp_path, held):
    _exporting_home(tmp_path)
    async with _transfer_app(tmp_path) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        before = time.monotonic()
        reply = await c.post("/subjects/apd/drop")
        waited = time.monotonic() - before
        held.release.set()
        await export
    assert (reply.status_code, reply.json()["detail"]) == (409, "subject apd is busy (exporting)")
    assert 0.4 < waited < 3


async def test_an_export_is_cancelled_by_its_operation(tmp_path, held):
    _exporting_home(tmp_path)
    async with _transfer_app(tmp_path) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        assert (await c.post("/index/op-backup1/cancel")).json() == {"found": True}
        held.release.set()
        exported = (await export).json()
        assert (await c.post("/index/op-backup1/cancel")).json() == {"found": False}
    assert (exported["cancelled"], exported["passages"]) == (True, 0)
    # It ended between the two passages.
    lines = (tmp_path / "transfers/export-1/index/passages.jsonl").read_text().splitlines()
    assert len(lines) == 1


async def test_a_course_is_searched_while_it_is_exported(tmp_path, held):
    _exporting_home(tmp_path)
    at = {"subject": "apd", "representation": "default"}
    url, citations = _transfer_request("citations", tmp_path, subject="apd")
    del citations["home"]
    async with _transfer_app(tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker()) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        replies = [
            await c.post("/search", json=at | {"query": "round robin"}),
            await c.post("/page", json=at | {"source": "lec", "relative_path": "a.pdf", "page": 1}),
            await c.post(url, json=citations),
        ]
        held.release.set()
        exported = await export
    assert [r.status_code for r in replies] == [200, 200, 200], [r.text for r in replies]
    assert exported.json()["cancelled"] is False


async def test_another_courses_export_is_left_alone(tmp_path, held):
    _exporting_home(tmp_path)
    _two_passages(tmp_path, "so")
    async with _transfer_app(tmp_path) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        reply = await c.post("/subjects/so/drop")
        held.release.set()
        exported = await export
    assert reply.status_code == 200, reply.text
    assert (exported.json()["cancelled"], exported.json()["passages"]) == (False, 2)


async def test_an_index_cancelled_while_it_waits_leaves_the_course_free(tmp_path, held):
    _exporting_home(tmp_path)
    url, body = _others(tmp_path)["index"]
    async with _transfer_app(
        tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker(), extractor_argv=STUB
    ) as c:
        export = await _held_export(c, tmp_path, held, **_BACKUP)
        request = asyncio.create_task(c.post(url, json=body))
        await asyncio.sleep(0.1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        held.release.set()
        await export
        for _ in range(100):  # the waiting thread may still be on its way out
            await asyncio.sleep(0.01)
        assert (await c.get("/health")).json()["working"] == []
        assert (await c.post("/subjects/apd/drop")).status_code == 200
