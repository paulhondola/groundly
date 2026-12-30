"""Indexing over HTTP runs as a job: the request enqueues, the job does the work."""

import asyncio
import os
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
import zstandard as zstd
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.presets import PRESETS
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.modules.jobs import Job
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.jobs.ports import JobStore
from groundly_server.settings import Settings
from sqlalchemy.exc import OperationalError

from tests.conftest import indexed, running, wait_job
from tests.worker import FixedWorker, no_agents

PAGE = {"Origin": "http://127.0.0.1:8765"}


def notes(tmp_path, name="notes"):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    (folder / "tlb.md").write_text("# TLB\n\nThe TLB caches page table entries.")
    return folder


class GatedRag(httpx.AsyncBaseTransport):
    """The RAG app, with every /index run held until `gate` is set."""

    def __init__(self, app, gate: asyncio.Event) -> None:
        self._inner = httpx.ASGITransport(app)
        self._gate = gate

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index":
            await self._gate.wait()
        return await self._inner.handle_async_request(request)


@pytest.fixture
async def gated(tmp_path, cached_models):
    gate = asyncio.Event()
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=GatedRag(rag_app, gate),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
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
        try:
            yield client, gate
        finally:
            gate.set()


async def until_state(client, job_id, state):
    for _ in range(500):
        job = (await client.get(f"/api/jobs/{job_id}")).json()
        if job["state"] == state:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job {job_id} never became {state}: {job}")


async def test_index_returns_a_job_and_it_finishes(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] in ("queued", "running") and job["linked"] == "notes"
    assert (job["kind"], job["subject"], job["sources"]) == ("index", "demo", ["notes"])
    done = await wait_job(client, job["id"])
    assert done["state"] == "succeeded" and done["finished_at"] is not None
    assert sorted((i["relative_path"], i["status"]) for i in done["items"]) == [
        ("faults.md", "indexed"),
        ("tlb.md", "indexed"),
    ]
    listed = (await client.get("/api/jobs")).json()["jobs"]
    assert [j["id"] for j in listed] == [job["id"]] and "items" not in listed[0]

    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 202 and r.json()["linked"] is None and r.json()["sources"] is None
    again = await wait_job(client, r.json()["id"])
    assert {i["status"] for i in again["items"]} == {"unchanged"}


async def test_concurrent_index_requests_make_one_running_and_one_queued(gated, tmp_path):
    client, gate = gated
    folder = str(notes(tmp_path))
    first = await client.post("/api/subjects/demo/index", json={"path": folder}, headers=PAGE)
    assert first.status_code == 202, first.text
    await until_state(client, first.json()["id"], "running")
    second = await client.post("/api/subjects/demo/index", json={"path": folder})
    assert second.status_code == 202 and second.json()["state"] == "queued"
    third = await client.post("/api/subjects/demo/index", json={}, headers=PAGE)
    assert third.json()["id"] == second.json()["id"] and third.json()["sources"] is None
    states = {j["id"]: j["state"] for j in (await client.get("/api/jobs")).json()["jobs"]}
    assert states == {first.json()["id"]: "running", second.json()["id"]: "queued"}
    gate.set()
    for r in (first, second):
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"


async def test_the_list_counts_files_while_an_index_job_works(gated, tmp_path):
    client, gate = gated

    async def files(job_id: int) -> tuple[dict, dict]:
        (listed,) = (await client.get("/api/jobs")).json()["jobs"]
        return listed["files"], (await client.get(f"/api/jobs/{job_id}")).json()["files"]

    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    assert r.json()["files"] is None
    job_id = r.json()["id"]
    await until_state(client, job_id, "running")
    assert await files(job_id) == ({"read": 0, "failed": 0},) * 2
    gate.set()
    await wait_job(client, job_id)
    assert await files(job_id) == ({"read": 2, "failed": 0},) * 2


async def test_an_unexpected_index_error_reaches_no_reply(core, tmp_path):
    app, client = core
    broken = OperationalError(
        "INSERT INTO chunks VALUES (?)", ("CANARY-NAME.pdf",), sqlite3.OperationalError("locked")
    )

    class Broken:
        async def run(self, *args, **kwargs):
            raise broken

    runner = await app.state.dishka_container.get(JobRunner)
    runner._executor = Broken()
    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    job = await wait_job(client, r.json()["id"])
    (listed,) = (await client.get("/api/jobs")).json()["jobs"]
    assert job["error"] == listed["error"] == "unexpected error (OperationalError)"


async def test_remove_is_refused_while_a_job_runs(gated, tmp_path):
    client, gate = gated
    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    job_id = r.json()["id"]
    await until_state(client, job_id, "running")
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 409
    assert r.json()["detail"] == (
        f"demo has job {job_id} running — wait for it or run `groundly jobs cancel {job_id}`"
    )
    assert (tmp_path / "home/subjects/demo/manifest.json").is_file()
    gate.set()
    await wait_job(client, job_id)
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200 and not (tmp_path / "home/subjects/demo").exists()


async def test_cancel_and_retry_over_http(gated, tmp_path):
    client, gate = gated
    folder = str(notes(tmp_path))
    running_id = (await client.post("/api/subjects/demo/index", json={"path": folder})).json()["id"]
    await until_state(client, running_id, "running")
    queued_id = (await client.post("/api/subjects/demo/index", json={})).json()["id"]
    r = await client.post(f"/api/jobs/{queued_id}/cancel", json={})
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    r = await client.post(f"/api/jobs/{running_id}/retry", json={})
    assert r.status_code == 409 and "only failed, interrupted or cancelled" in r.json()["detail"]
    retry = await client.post(f"/api/jobs/{queued_id}/retry", json={})
    assert retry.status_code == 200 and retry.json()["retry_of"] == queued_id
    gate.set()
    assert (await wait_job(client, running_id))["state"] == "succeeded"
    assert (await wait_job(client, retry.json()["id"]))["state"] == "succeeded"
    missing = [await client.get("/api/jobs/99")]
    missing += [
        await client.post(f"/api/jobs/99/{action}", json={}) for action in ("cancel", "retry")
    ]
    for r in missing:
        assert r.status_code == 404 and r.json()["detail"] == "job 99 does not exist"


async def test_index_refusals_come_before_any_job(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 404 and "no subject named demo" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={"name": "labs"})
    assert r.status_code == 422 and "pass the folder" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={"path": "notes"})
    assert r.status_code == 422 and "not an absolute path" in r.json()["detail"]
    assert (await client.get("/api/jobs")).json()["jobs"] == []
    assert not (tmp_path / "home/subjects/demo").exists()


async def test_cache_totals_survive_restart(tmp_path, cached_models, monkeypatch):
    from groundly_contracts.api import JobDetail
    from groundly_rag.extraction_cache import CacheWriteError, ExtractionCache

    home = tmp_path / "home"
    src = tmp_path / "notes"
    src.mkdir()
    (src / "hit.md").write_text("# Hit\n\nCached content.")
    (src / "corrupt.md").write_text("# Corrupt\n\nWill be corrupted.")
    (src / "unchanged.md").write_text("# Unchanged\n\nStays the same.")

    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app1 = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app1),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app1), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        r = await client.post("/api/subjects/demo/index", json={"path": str(src)})
        assert r.status_code == 202
        await wait_job(client, r.json()["id"])

    # Corrupt corrupt.md's cache entry, drop hit.md/corrupt.md from index.db? No:
    # Modify write_fail.md (new file), corrupt corrupt.md's cache file, and make hit.md
    # re-index (by removing hit.md and corrupt.md from index.db or by dropping index.db?
    # If we drop index.db, unchanged.md would also re-index! Instead, mark hit.md and
    # corrupt.md as failed in subject.db or delete their rows from index.db).
    cache_files = sorted((home / "subjects/demo/extraction-cache").rglob("*.jsonl.zst"))
    assert len(cache_files) == 3

    import sqlite3

    from groundly_rag.document_io import read_document_key

    # Find which cache file belongs to corrupt.md and corrupt it; keep hit.md's cache intact.
    for cf in cache_files:
        with cf.open("rb") as fh:
            key = read_document_key(fh)
        if key.relative_path == "corrupt.md":
            cf.write_bytes(b"not-a-valid-zstd-stream")

    # Delete hit.md and corrupt.md from index.db so Core sends them for indexing while
    # unchanged.md stays unchanged.
    idx_db = home / "subjects/demo/representations/default/index.db"
    with sqlite3.connect(idx_db) as conn:
        conn.execute("DELETE FROM files WHERE relative_path IN ('hit.md', 'corrupt.md')")

    (src / "write_fail.md").write_text("# Write fail\n\nPublish fails.")
    orig_publish = ExtractionCache.publish

    def fail_write_fail(self, key, validated):
        if key.relative_path == "write_fail.md":
            raise CacheWriteError("simulated disk full")
        return orig_publish(self, key, validated)

    monkeypatch.setattr(ExtractionCache, "publish", fail_write_fail)

    app2 = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app2),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        r = await client.post("/api/subjects/demo/index", json={})
        assert r.status_code == 202
        job_id = r.json()["id"]
        done = await wait_job(client, job_id)
        assert done["state"] == "succeeded"

    # Restart Core and check persisted JobDetail cache totals.
    app3 = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app3),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app3), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        reloaded = JobDetail.model_validate((await client.get(f"/api/jobs/{job_id}")).json())
        s = reloaded.cache
        assert (s.hits, s.misses, s.corrupt, s.write_failures) == (1, 2, 1, 1)


async def test_empty_scan_prunes_only_confirmed_obsolete_revisions(tmp_path, cached_models):
    import hashlib

    from groundly_rag.document import DocumentKey, Page
    from groundly_rag.document_io import write_document
    from groundly_rag.extraction_cache import ExtractionCache

    home = tmp_path / "home"
    s_main = tmp_path / "main"
    s_offline = tmp_path / "offline"
    s_unselected = tmp_path / "unselected"
    for d in (s_main, s_offline, s_unselected):
        d.mkdir()
    (s_main / "keep.md").write_text("# Keep\n\nCurrent.")
    (s_main / "gone.md").write_text("# Gone\n\nWill be removed.")
    (s_offline / "off.md").write_text("# Offline\n\nOffline source.")
    (s_unselected / "unsel.md").write_text("# Unselected\n\nUnselected source.")

    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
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
        for name, folder in (
            ("main", s_main),
            ("offline", s_offline),
            ("unselected", s_unselected),
        ):
            r = await client.post(
                "/api/subjects/demo/index", json={"path": str(folder), "name": name}
            )
            assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"

        cache_root = home / "subjects/demo/extraction-cache"
        cache = ExtractionCache(cache_root)

        def _write_variant(source: str, rel: str, sha: str, ocr: str | None) -> str:
            key = DocumentKey(
                source=source,
                relative_path=rel,
                source_sha256=sha,
                adapter="docling",
                adapter_version="1",
                model_revisions={"m": "r1"},
                format="md",
                settings={"ocr_lang": ocr},
            )
            tmp_doc = tmp_path / f"{key.digest()}.jsonl.zst"
            with tmp_doc.open("wb") as fh:
                write_document(fh, key, [Page(ordinal=0, physical_page=None, blocks=())])
            with tmp_doc.open("rb") as fh:
                cache.publish(key, fh)
            return f"{key.digest()[:2]}/{key.digest()}.jsonl.zst"

        from groundly_rag.document_io import read_document_key

        by_rel: dict[tuple[str, str, str], str] = {}
        for p in cache_root.rglob("*.jsonl.zst"):
            rel_cache = p.relative_to(cache_root).as_posix()
            with p.open("rb") as fh:
                k = read_document_key(fh)
            by_rel[(k.source, k.relative_path, k.source_sha256)] = rel_cache

        keep_sha = hashlib.sha256((s_main / "keep.md").read_bytes()).hexdigest()
        other_variant = _write_variant("main", "keep.md", keep_sha, "ron")
        obsolete = _write_variant("main", "keep.md", "0" * 64, None)

        current = by_rel[("main", "keep.md", keep_sha)]
        offline_sha = hashlib.sha256((s_offline / "off.md").read_bytes()).hexdigest()
        offline = by_rel[("offline", "off.md", offline_sha)]
        unsel_sha = hashlib.sha256((s_unselected / "unsel.md").read_bytes()).hexdigest()
        unselected = by_rel[("unselected", "unsel.md", unsel_sha)]
        gone_sha = hashlib.sha256((s_main / "gone.md").read_bytes()).hexdigest()
        removed = by_rel[("main", "gone.md", gone_sha)]
        assert {obsolete, removed}.issubset(
            {p.relative_to(cache_root).as_posix() for p in cache_root.rglob("*.jsonl.zst")}
        )

        # Remove gone.md and make offline folder unavailable; scan only "main" (empty extraction work).
        (s_main / "gone.md").unlink()
        s_offline.rename(tmp_path / "offline-unplugged")

        # Note: gone.md is MISSING, so 0 files are sent to /index (empty scan).
        # With path=str(s_main), only "main" is scanned, leaving "unselected" unselected.
        r = await client.post("/api/subjects/demo/index", json={"path": str(s_main)})
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"

        remaining = {p.relative_to(cache_root).as_posix() for p in cache_root.rglob("*.jsonl.zst")}
        assert remaining == {current, other_variant, offline, unselected}


async def test_prune_warning_survives_empty_job_restart(tmp_path, cached_models):
    from groundly_contracts.api import JobDetail

    home = tmp_path / "home"
    src = tmp_path / "notes"
    src.mkdir()
    (src / "a.md").write_text("# A\n\nContent.")

    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )

    class FailPruneTransport(httpx.AsyncBaseTransport):
        def __init__(self, inner):
            self._inner = inner
            self.fail = True

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if self.fail and request.url.path == "/cache/prune":
                return httpx.Response(500, json={"detail": "prune boom"})
            return await self._inner.handle_async_request(request)

    transport = FailPruneTransport(httpx.ASGITransport(rag_app))
    rag_client = httpx.AsyncClient(
        transport=transport,
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app1 = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app1),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app1), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        r = await client.post("/api/subjects/demo/index", json={"path": str(src)})
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
        # Remove file and run empty scan? Or even without removing, run empty scan with no changes?
        # Wait: if no files changed and a.md is unchanged, items has a.md ("unchanged").
        # For items == [], source must have 0 files (or be an empty folder)!
        (src / "a.md").unlink()
        r1 = await client.post("/api/subjects/demo/index", json={})
        await wait_job(client, r1.json()["id"])
        # Now a.md is already marked missing in subject.db, so a second scan has items == []!
        r2 = await client.post("/api/subjects/demo/index", json={})
        job_id = r2.json()["id"]
        assert (await wait_job(client, job_id))["state"] == "succeeded"

    app2 = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app2),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app2), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        reloaded = JobDetail.model_validate((await client.get(f"/api/jobs/{job_id}")).json())
        assert reloaded.items == [] and reloaded.cache_warnings == ["prune_failed"]
        # Recovery: once prune succeeds on a later empty scan, the removed file's cache is pruned.
        before = set((home / "subjects/demo/extraction-cache").rglob("*.jsonl.zst"))
        assert before
        transport.fail = False
        # A scan that finds no file deletes nothing, so the last run needs one.
        (src / "b.md").write_text("# B\n\nContent.")
        r3 = await client.post("/api/subjects/demo/index", json={})
        recovered = JobDetail.model_validate(await wait_job(client, r3.json()["id"]))
        assert recovered.cache_warnings == []
        after = set((home / "subjects/demo/extraction-cache").rglob("*.jsonl.zst"))
        assert after and not before & after


async def test_a_run_job_is_served_with_its_run_object_and_an_index_job_without(tmp_path):
    app = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(httpx.AsyncClient()), *no_agents()
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        store = await app.state.dishka_container.get(JobStore)
        index = await store.add(Job("index", "os", None, state="succeeded", created_at="t"))
        run = await store.add(
            Job(
                "run",
                "os",
                None,
                state="succeeded",
                created_at="t",
                flow="write",
                topic_id=3,
                agent="claude",
                model="opus",
                model_label="Opus",
                effort="high",
                gate_writes={"maps": 0, "questions": 2, "rejected": 1, "reviews": 0},
                isolation="held",
            )
        )
        served = {
            "flow": "write",
            "topic_id": 3,
            "agent": "claude",
            "model": "opus",
            "model_label": "Opus",
            "effort": "high",
            "gate_writes": {"maps": 0, "questions": 2, "rejected": 1, "reviews": 0},
            "isolation": "held",
        }
        listed = {j["id"]: j for j in (await client.get("/api/jobs")).json()["jobs"]}
        assert listed[run.id]["run"] == served and listed[index.id]["run"] is None
        detail = (await client.get(f"/api/jobs/{run.id}")).json()
        assert detail["run"] == {**served, "steps": [], "summary": None}
        assert (await client.get(f"/api/jobs/{index.id}")).json()["run"] is None


async def test_a_job_with_parameters_is_listed_and_read_without_them(core):
    app, client = core
    store = await app.state.dishka_container.get(JobStore)
    params = {"mirror": {"notes": "/private/course"}}
    job = await store.add(
        Job("index", "demo", None, state="succeeded", created_at="t", params=params)
    )
    for url in ("/api/jobs", f"/api/jobs/{job.id}"):
        r = await client.get(url)
        assert r.status_code == 200, r.text
        assert "/private/course" not in r.text and "params" not in r.text


PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"


async def test_index_copy_indexes_the_copy_and_survives_the_original(core, tmp_path):
    _app, client = core
    folder = tmp_path / "course"
    folder.mkdir()
    shutil.copy(PDF, folder / "processes.pdf")
    job = await indexed(client, "demo", path=str(folder), copy=True)
    assert job["state"] == "succeeded" and job["linked"] == "course", job

    async def check() -> None:
        r = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
        cited = r.json()["hits"][0]["uri"]
        assert cited.startswith("groundly://demo/course/processes.pdf#page=")
        r = await client.get("/s/demo/materials/course/processes.pdf")
        assert r.status_code == 200 and r.content == PDF.read_bytes()

    await check()
    shutil.rmtree(folder)
    await check()
    again = await indexed(client, "demo")
    assert again["state"] == "succeeded" and again["unavailable_sources"] == []
    assert [i["status"] for i in again["items"]] == ["unchanged"]


async def test_a_second_copy_follows_an_added_a_changed_and_a_removed_file(core, tmp_path):
    _app, client = core
    folder = notes(tmp_path)
    assert (await indexed(client, "demo", path=str(folder), copy=True))["state"] == "succeeded"
    (folder / "faults.md").write_text("# Faults\n\nA major page fault reads from disk.")
    (folder / "swap.md").write_text("# Swap\n\nSwap holds evicted pages.")
    (folder / "tlb.md").unlink()
    job = await indexed(client, "demo", path=str(folder), copy=True)
    assert job["state"] == "succeeded" and job["linked"] is None, job
    assert sorted((i["relative_path"], i["status"]) for i in job["items"]) == [
        ("faults.md", "indexed"),
        ("swap.md", "indexed"),
        ("tlb.md", "missing"),
    ]


async def _copy_request(client, path, copy: bool = True):
    return await client.post("/api/subjects/demo/index", json={"path": str(path), "copy": copy})


async def _jobs(client) -> list:
    return (await client.get("/api/jobs")).json()["jobs"]


@pytest.mark.parametrize("holds", ["nothing", "hidden files", "a link", "tooling"])
async def test_a_copy_of_a_folder_without_a_file_is_refused_and_writes_nothing(
    core, tmp_path, holds
):
    _app, client = core
    folder = tmp_path / "course"
    folder.mkdir()
    match holds:
        case "hidden files":
            (folder / ".git").mkdir()
            (folder / ".git" / "a.md").write_text("a")
            (folder / ".notes.md").write_text("a")
        case "a link":
            (tmp_path / "a.md").write_text("a")
            (folder / "a.md").symlink_to(tmp_path / "a.md")
        case "tooling":
            (folder / "node_modules").mkdir()
            (folder / "node_modules" / "a.md").write_text("a")
    r = await _copy_request(client, folder)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == f"{folder} holds no file to index — nothing was copied"
    assert not (tmp_path / "home/subjects/demo").exists()
    assert await _jobs(client) == []


async def test_a_copy_through_a_link_or_of_ignored_files_is_not_refused(core, tmp_path):
    _app, client = core
    folder = tmp_path / "course"
    (folder / "deep" / "er").mkdir(parents=True)
    (folder / "deep" / "er" / "a.md").write_text("# A")
    (folder / ".groundly").mkdir()
    (folder / ".groundly" / "ignore").write_text("*.md\n")
    (tmp_path / "link").symlink_to(folder)
    job = await indexed(client, "demo", path=str(tmp_path / "link"), copy=True)
    assert job["state"] == "succeeded" and job["items"] == [], job
    copy = tmp_path / "home/subjects/demo/materials/course"
    assert [p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()] == [
        ".groundly/ignore"
    ]


async def test_a_copy_that_exists_stays_when_its_folder_is_emptied(core, tmp_path):
    _app, client = core
    folder = notes(tmp_path)
    assert (await indexed(client, "demo", path=str(folder), copy=True))["state"] == "succeeded"
    for file in folder.iterdir():
        file.unlink()
    r = await _copy_request(client, folder)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == f"{folder} holds no file to index — nothing was copied"
    assert (tmp_path / "home/subjects/demo/materials/notes/faults.md").is_file()
    assert len(await _jobs(client)) == 1


@pytest.mark.parametrize("given", ["a file", "a missing path", "a relative path"])
async def test_a_copy_of_no_folder_names_that_instead(core, tmp_path, given):
    _app, client = core
    (tmp_path / "a.md").write_text("a")
    path = {
        "a file": tmp_path / "a.md",
        "a missing path": tmp_path / "gone",
        "a relative path": "course",
    }[given]
    copied, linked = [await _copy_request(client, path, copy) for copy in (True, False)]
    assert copied.status_code == linked.status_code != 202
    assert copied.json() == linked.json()
    assert "holds no file" not in copied.text


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="a mode locks no folder here")
async def test_a_copy_whose_only_files_cannot_be_listed_names_their_folder(core, tmp_path):
    _app, client = core
    folder = tmp_path / "course"
    (folder / "locked").mkdir(parents=True)
    (folder / "locked" / "a.md").write_text("# A\n\nA page fault.")
    (folder / "locked").chmod(0)
    try:
        job = await indexed(client, "demo", path=str(folder), copy=True)
    finally:
        (folder / "locked").chmod(0o700)
    assert job["state"] == "failed"
    assert job["error"] == (
        f"{folder / 'locked'}: cannot list folder — check its permissions, "
        "or whether its drive is plugged in; nothing was copied"
    )
    assert (await indexed(client, "demo", path=str(folder), copy=True))["state"] == "succeeded"
    assert (tmp_path / "home/subjects/demo/materials/course/locked/a.md").is_file()


async def test_a_deleted_files_words_leave_the_index(core, tmp_path):
    _app, client = core
    folder = notes(tmp_path)
    # A word whose first two letters nothing else here shares, so FTS5's prefix compression
    # keeps everything after its first letter in one piece.
    (folder / "gone.md").write_text("# Gone\n\nThe zyzzogeton paragraph.")
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    idx_db = tmp_path / "home/subjects/demo/representations/default/index.db"

    def held() -> bytes:
        with sqlite3.connect(idx_db) as conn:
            texts = conn.execute("SELECT text FROM chunks").fetchall()
            blocks = conn.execute("SELECT block FROM chunks_fts_data").fetchall()
        return b"".join([r[0].encode() for r in texts] + [bytes(r[0]) for r in blocks])

    assert b"yzzogeton" in held()
    (folder / "gone.md").unlink()
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    assert b"yzzogeton" not in held()


def _everything_held(subject: Path) -> bytes:
    """The bytes of every table of index.db, FTS blocks raw, and of every cached extraction,
    decompressed."""
    found: list[bytes] = []
    with sqlite3.connect(subject / "representations/default/index.db") as conn:
        # Virtual tables keep their content in ordinary shadow tables, read here with the rest.
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        ).fetchall()
        for (table,) in tables:
            for row in conn.execute(f'SELECT * FROM "{table}"'):
                found += [
                    v.encode() if isinstance(v, str) else v
                    for v in row
                    if isinstance(v, str | bytes)
                ]
    for entry in (subject / "extraction-cache").rglob("*.jsonl.zst"):
        with entry.open("rb") as fh:
            found.append(zstd.ZstdDecompressor().stream_reader(fh).read())
    return b"".join(found)


@pytest.mark.parametrize("unlistable", [False, True], ids=["plain", "cannot be listed"])
async def test_an_ignored_file_leaves_the_index_and_the_cache(core, tmp_path, unlistable):
    _app, client = core
    folder = notes(tmp_path)
    (folder / "locked").mkdir()
    (folder / "locked" / "gone.md").write_text("# Gone\n\nThe zyzzogeton paragraph.")
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    subject = tmp_path / "home/subjects/demo"
    assert b"yzzogeton" in _everything_held(subject)
    assert list((subject / "extraction-cache").rglob("*.jsonl.zst"))

    (folder / ".groundly").mkdir()
    (folder / ".groundly" / "ignore").write_text("gone.md\n")
    if unlistable:
        (folder / "locked").chmod(0)
    try:
        assert (await indexed(client, "demo"))["state"] == "succeeded"
    finally:
        (folder / "locked").chmod(0o700)
    assert b"yzzogeton" not in _everything_held(subject)


async def test_a_faulty_rules_file_is_the_jobs_cause(core, tmp_path):
    _app, client = core
    folder = notes(tmp_path)
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    (folder / ".groundly").mkdir()
    (folder / ".groundly" / "ignore").write_text("a//b\n")
    job = await indexed(client, "demo")
    assert job["state"] == "failed" and job["items"] == []
    assert job["error"] == (
        f"{folder.resolve() / '.groundly' / 'ignore'}, line 1: it holds // — write a single /"
    )


async def test_the_title_comes_from_rag(tmp_path, cached_models):
    default = next(preset for preset in PRESETS if preset.name == "default")
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extra_presets=[replace(default, title="A title of RAG's own")],
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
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
        await indexed(client, "demo", path=str(notes(tmp_path)))
    with sqlite3.connect(tmp_path / "home" / "subjects" / "demo" / "subject.db") as c:
        assert c.execute("SELECT name, title, active FROM indexes").fetchall() == [
            ("default", "A title of RAG's own", 1)
        ]


async def test_job_index_is_reported_for_index_jobs_only(core, tmp_path):
    app, client = core
    folder = notes(tmp_path)
    queued = await client.post(
        "/api/subjects/demo/index", json={"path": str(folder), "index": "fixed"}
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["index"] == "fixed"
    done = await wait_job(client, queued.json()["id"])
    assert done["index"] == "fixed"

    store = await app.state.dishka_container.get(JobStore)
    legacy = await store.add(Job("index", "demo", None, state="succeeded", created_at="t"))
    imp = await store.add(Job("import", "demo", None, state="succeeded", created_at="t"))
    run = await store.add(
        Job("run", "demo", None, state="succeeded", created_at="t", flow="map", agent="claude")
    )

    listed = {j["id"]: j for j in (await client.get("/api/jobs")).json()["jobs"]}
    assert listed[queued.json()["id"]]["index"] == "fixed"
    assert listed[legacy.id]["index"] == "default"
    assert listed[imp.id]["index"] is None
    assert listed[run.id]["index"] is None

    assert (await client.get(f"/api/jobs/{legacy.id}")).json()["index"] == "default"
    assert (await client.get(f"/api/jobs/{imp.id}")).json()["index"] is None
    assert (await client.get(f"/api/jobs/{run.id}")).json()["index"] is None
