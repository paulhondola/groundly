"""Integration tests for inspecting and clearing extraction caches through Core."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
from groundly_cli import app as cli_app_mod
from groundly_cli.app import app as cli_app
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.settings import Settings
from typer.testing import CliRunner

from tests.conftest import running, wait_job
from tests.presets import StubDefault
from tests.worker import FixedWorker, no_agents

STUB_WORKER = [sys.executable, str(Path(__file__).parents[1] / "rag" / "stub_worker.py")]


def _notes(tmp_path: Path, name: str = "notes", *, suffix: str = ".md") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    (folder / f"faults{suffix}").write_text("# Faults\n\nA page fault occurs on a missing page.")
    (folder / f"tlb{suffix}").write_text("# TLB\n\nThe TLB caches page table entries.")
    return folder


async def _index_subject(client: httpx.AsyncClient, subject: str, folder: Path) -> dict:
    r = await client.post(f"/api/subjects/{subject}/index", json={"path": str(folder)})
    assert r.status_code == 202, r.text
    job = await wait_job(client, r.json()["id"])
    assert job["state"] == "succeeded", job
    return job


async def test_cache_clear_is_explicit(core, tmp_path, monkeypatch):
    from groundly_contracts.api import CacheListing, CacheUsage

    _app, client = core
    home = tmp_path / "home"
    await _index_subject(client, "clear", _notes(tmp_path, "clear-src"))
    await _index_subject(client, "apd", _notes(tmp_path, "apd-src"))

    # Inspect before clearing: confirm hits are preserved and cache --subject clear works
    before = await client.get("/api/cache")
    assert before.status_code == 200, before.text
    by_subj = {item["subject"]: item for item in before.json()["items"]}
    assert by_subj["clear"]["entries"] == 2
    assert by_subj["apd"]["entries"] == 2
    before_hits = sum(item["entries"] for item in before.json()["items"])

    only_clear = await client.get("/api/cache", params={"subject": "clear"})
    assert only_clear.status_code == 200, only_clear.text
    assert [i["subject"] for i in only_clear.json()["items"]] == ["clear"]

    # CLI explicitness: bare `cache clear -y`, conflicting targets, declined prompt, `cache --subject clear`
    deletions: list[object] = []

    class _BridgeClient:
        def __init__(self, base_url=None) -> None:
            pass

        def cache(self, subject=None):
            items = [
                CacheUsage(
                    subject=i["subject"],
                    entries=i["entries"],
                    bytes=i["bytes"],
                )
                for i in before.json()["items"]
                if subject is None or i["subject"] == subject
            ]
            return CacheListing(items=items)

        def clear_cache(self, *, subject=None, all_subjects=False):
            deletions.append((subject, all_subjects))
            raise AssertionError("should not be called")

    monkeypatch.setattr(cli_app_mod, "Client", _BridgeClient)

    r_lit = CliRunner().invoke(cli_app, ["cache", "--subject", "clear"])
    assert r_lit.exit_code == 0, r_lit.output
    assert "clear" in r_lit.output
    assert deletions == []

    r_bare = CliRunner().invoke(cli_app, ["cache", "clear", "-y"])
    assert r_bare.exit_code != 0
    assert deletions == []

    r_conflict = CliRunner().invoke(cli_app, ["cache", "clear", "apd", "--all", "-y"])
    assert r_conflict.exit_code != 0
    assert deletions == []

    r_declined = CliRunner().invoke(cli_app, ["cache", "clear", "apd"], input="n\n")
    assert r_declined.exit_code != 0
    assert deletions == []

    after = await client.get("/api/cache")
    assert after.status_code == 200
    after_hits = sum(item["entries"] for item in after.json()["items"])
    assert before_hits == after_hits
    assert (home / "subjects" / "clear" / "extraction-cache").is_dir()
    assert (home / "subjects" / "apd" / "extraction-cache").is_dir()


async def test_clear_all_races_index_start(tmp_path, cached_models, stub_chunker):
    index_started = asyncio.Event()
    release_index = asyncio.Event()
    clear_started = asyncio.Event()
    release_clear = asyncio.Event()
    release_clear.set()

    class GatedRag(httpx.AsyncBaseTransport):
        def __init__(self, app) -> None:
            self._inner = httpx.ASGITransport(app)

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/index":
                index_started.set()
                await release_index.wait()
            elif request.url.path == "/cache/clear":
                clear_started.set()
                await release_clear.wait()
            return await self._inner.handle_async_request(request)

    home = tmp_path / "home"
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB_WORKER,
        extra_presets=[StubDefault(stub_chunker)],
    )
    rag_client = httpx.AsyncClient(
        transport=GatedRag(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    src = _notes(tmp_path, "os-src")
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        try:
            # First index populates cache
            r = await client.post("/api/subjects/os/index", json={"path": str(src)})
            assert r.status_code == 202
            await asyncio.wait_for(index_started.wait(), timeout=5.0)
            release_index.set()
            assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"

            cache_dir = home / "subjects" / "os" / "extraction-cache"
            before_files = sorted(p for p in cache_dir.rglob("*.jsonl.zst"))
            assert len(before_files) == 2

            # Synchronize (indexing wins): start a new index run with a changed file so Core
            # dispatches POST /index, wait until it is running in RAG, then clear --all
            index_started.clear()
            release_index.clear()
            (src / "faults.md").write_text("# Faults\n\nUpdated page fault note.")
            r2 = await client.post("/api/subjects/os/index", json={})
            assert r2.status_code == 202
            await asyncio.wait_for(index_started.wait(), timeout=5.0)

            clear_resp = await client.post("/api/cache/clear", json={"all_subjects": True})
            status = clear_resp.status_code
            removed = clear_resp.json().get("cleared", [])
            assert status == 409 and removed == []

            # Cache files are still intact
            assert sorted(p for p in cache_dir.rglob("*.jsonl.zst")) == before_files
            release_index.set()
            assert (await wait_job(client, r2.json()["id"]))["state"] == "succeeded"

            # Synchronize (clear wins): hold /cache/clear in RAG, then start an index run;
            # the index run cannot enter RAG /index until clear finishes and releases admission.
            clear_started.clear()
            release_clear.clear()
            index_started.clear()
            (src / "faults.md").write_text("# Faults\n\nThird page fault note.")

            clear_task = asyncio.create_task(
                client.post("/api/cache/clear", json={"all_subjects": True})
            )
            clear_waiter = asyncio.create_task(clear_started.wait())
            done, _ = await asyncio.wait(
                {clear_task, clear_waiter},
                timeout=5.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not clear_waiter.done():
                clear_waiter.cancel()
            if clear_task in done:
                early = await clear_task
                raise AssertionError(
                    f"/api/cache/clear returned early: {early.status_code} {early.text}"
                )
            assert clear_started.is_set(), "timed out waiting for RAG /cache/clear"
            index_task = asyncio.create_task(client.post("/api/subjects/os/index", json={}))
            await asyncio.sleep(0.05)
            assert not index_started.is_set()

            release_clear.set()
            clear_ok = await clear_task
            assert clear_ok.status_code == 200, clear_ok.text
            assert clear_ok.json()["cleared"][0]["entries"] == 2
            assert list(cache_dir.rglob("*.jsonl.zst")) == []

            index_resp = await index_task
            assert index_resp.status_code == 202
            assert (await wait_job(client, index_resp.json()["id"]))["state"] == "succeeded"
        finally:
            release_index.set()
            release_clear.set()
            await rag_client.aclose()


async def test_cache_clear_preserves_sources_index_and_models_and_unknown_subject_404(
    core, tmp_path
):
    _app, client = core
    home = tmp_path / "home"
    # Use the real extractor with a model-independent format for the cache lifecycle smoke test.
    src = _notes(tmp_path, suffix=".txt")
    await _index_subject(client, "os", src)

    # Unknown subject -> 404
    assert (await client.get("/api/cache", params={"subject": "missing"})).status_code == 404
    assert (await client.post("/api/cache/clear", json={"subject": "missing"})).status_code == 404

    # Snapshot source files, index.db, subject.db, models/
    index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"
    subject_db = home / "subjects" / "os" / "subject.db"
    models_sentinel = home / "models" / "sentinel.bin"
    models_sentinel.parent.mkdir(parents=True, exist_ok=True)
    models_sentinel.write_bytes(b"keep-model-bytes")
    assert index_db.is_file()
    assert subject_db.is_file()
    src_contents = {p.name: p.read_text() for p in src.iterdir()}

    clear_resp = await client.post("/api/cache/clear", json={"all_subjects": True})
    assert clear_resp.status_code == 200, clear_resp.text
    assert clear_resp.json()["failures"] == {}
    assert clear_resp.json()["cleared"][0]["entries"] == 2

    # Sources, index.db, subject.db, models/ untouched
    assert {p.name: p.read_text() for p in src.iterdir()} == src_contents
    assert index_db.is_file()
    assert subject_db.is_file()
    assert models_sentinel.read_bytes() == b"keep-model-bytes"

    # Listing after clear shows 0 entries
    after = await client.get("/api/cache", params={"subject": "os"})
    assert after.status_code == 200
    assert after.json()["items"] == [{"subject": "os", "entries": 0, "bytes": 0}]


async def test_cache_clear_handles_unsafe_paths_and_partial_io_failures(
    core, tmp_path, monkeypatch
):
    _app, client = core
    home = tmp_path / "home"
    await _index_subject(client, "os", _notes(tmp_path, "os-src"))
    await _index_subject(client, "db", _notes(tmp_path, "db-src"))

    # 1. Partial I/O failure on `os`: fail one unlink
    os_cache = home / "subjects" / "os" / "extraction-cache"
    os_entries = sorted(os_cache.rglob("*.jsonl.zst"))
    assert len(os_entries) == 2
    target_fail = os_entries[1].name
    real_unlink = os.unlink

    def flaky_unlink(path, *, dir_fd=None):
        if str(path) in (target_fail, str(os_entries[1])):
            raise PermissionError("operation not permitted")
        return real_unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", flaky_unlink)
    partial = await client.post("/api/cache/clear", json={"subject": "os"})
    assert partial.status_code == 200, partial.text
    data = partial.json()
    assert "os" in data["failures"]
    assert len(data["cleared"]) == 1 and data["cleared"][0]["entries"] == 1
    monkeypatch.undo()

    # 2. Unsafe file symlink in `db` cache
    db_cache = home / "subjects" / "db" / "extraction-cache"
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    (db_cache / "zz").mkdir(exist_ok=True)
    (db_cache / "zz" / "evil.jsonl.zst").symlink_to(outside)

    unsafe = await client.post("/api/cache/clear", json={"subject": "db"})
    assert unsafe.status_code == 200, unsafe.text
    assert "db" in unsafe.json()["failures"]
    assert outside.read_text() == "keep me"

    # 3. Unsafe bucket directory symlink in `db` cache
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    outside_entry = outside_dir / "keep.jsonl.zst"
    outside_entry.write_bytes(b"keep")
    (db_cache / "yy").symlink_to(outside_dir)

    unsafe_dir = await client.post("/api/cache/clear", json={"subject": "db"})
    assert unsafe_dir.status_code == 200, unsafe_dir.text
    assert "db" in unsafe_dir.json()["failures"]
    assert outside_entry.read_bytes() == b"keep"

    # 4. Invalid clear body (neither or both targets) -> 422
    assert (await client.post("/api/cache/clear", json={})).status_code == 422
    assert (
        await client.post(
            "/api/cache/clear",
            json={"subject": "os", "all_subjects": True},
        )
    ).status_code == 422


async def test_cache_clear_removal_race(tmp_path, cached_models, stub_chunker):
    dropping, release_drop = asyncio.Event(), asyncio.Event()

    class SlowDropRag(httpx.AsyncBaseTransport):
        def __init__(self, app) -> None:
            self._inner = httpx.ASGITransport(app)

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/drop"):
                dropping.set()
                await release_drop.wait()
            return await self._inner.handle_async_request(request)

    home = tmp_path / "home"
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB_WORKER,
        extra_presets=[StubDefault(stub_chunker)],
    )
    rag_client = httpx.AsyncClient(
        transport=SlowDropRag(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        try:
            await _index_subject(client, "os", _notes(tmp_path, "os-src"))
            remove_task = asyncio.create_task(client.post("/api/subjects/os/remove", json={}))
            drop_waiter = asyncio.create_task(dropping.wait())
            done, _ = await asyncio.wait(
                {remove_task, drop_waiter},
                timeout=5.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not drop_waiter.done():
                drop_waiter.cancel()
            if remove_task in done:
                early = await remove_task
                raise AssertionError(
                    f"/api/subjects/os/remove returned early: {early.status_code} {early.text}"
                )
            assert dropping.is_set(), "timed out waiting for RAG /drop"
            clear_task = asyncio.create_task(
                client.post("/api/cache/clear", json={"subject": "os"})
            )
            await asyncio.sleep(0.05)
            assert not clear_task.done()
            release_drop.set()
            assert (await asyncio.wait_for(remove_task, timeout=5.0)).status_code == 200
            # Subject is now gone -> 404
            assert (await asyncio.wait_for(clear_task, timeout=5.0)).status_code == 404
        finally:
            release_drop.set()
            await rag_client.aclose()


async def test_cache_list_and_clear_load_no_models(tmp_path, cached_models, stub_chunker):
    class NoLoadEmbedder(HashEmbedder):
        def embed_documents(self, texts):
            raise AssertionError("embedder should not be called")

        def embed_query(self, text):
            raise AssertionError("embedder should not be called")

    home = tmp_path / "home"
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=NoLoadEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB_WORKER,
        extra_presets=[StubDefault(stub_chunker)],
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        try:
            assert (await client.get("/api/cache")).status_code == 200
            assert (
                await client.post("/api/cache/clear", json={"all_subjects": True})
            ).status_code == 200
        finally:
            await rag_client.aclose()


async def test_clear_cache_internal_invalid_target_maps_to_422(core):
    from groundly_server.modules.system import ClearCache, InvalidCacheClearTarget
    from mediary import Mediator

    app, client = core
    assert (await client.post("/api/cache/clear", json={})).status_code == 422
    assert (
        await client.post(
            "/api/cache/clear",
            json={"subject": "os", "all_subjects": True},
        )
    ).status_code == 422

    async with app.state.dishka_container() as req:
        mediator = await req.get(Mediator)
        for bad in (ClearCache(), ClearCache(subject="os", all_subjects=True)):
            with pytest.raises(InvalidCacheClearTarget):
                await mediator.send(bad)

    from groundly_server.hosts.api import _STATUS

    assert _STATUS[InvalidCacheClearTarget] == 422


async def test_a_schema_7_index_is_rebuilt_without_extraction(core, tmp_path):
    _app, client = core
    folder = tmp_path / "old"
    folder.mkdir()
    (folder / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    await _index_subject(client, "demo", folder)
    index_db = tmp_path / "home/subjects/demo/representations/default/index.db"
    with sqlite3.connect(index_db) as c:
        c.execute("PRAGMA user_version = 7")

    stale = await client.get("/api/subjects/demo/search", params={"q": "page fault"})
    assert stale.status_code == 409, stale.text
    assert "has no usable index" in stale.json()["detail"]

    job = await _index_subject(client, "demo", folder)
    assert (job["cache"]["hits"], job["cache"]["misses"]) == (1, 0), job
    again = await client.get("/api/subjects/demo/search", params={"q": "page fault"})
    assert again.status_code == 200 and again.json()["hits"], again.text
