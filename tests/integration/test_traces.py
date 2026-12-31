"""End-to-end trace structure across Core requests, jobs, workers, models and search."""

import asyncio
import contextlib
import json
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.embedding.embeddings import BgeM3Embedder
from groundly_rag.models.catalog import ModelSpec
from groundly_rag.models.store import ModelStore
from groundly_rag.reranker import BgeReranker, OverlapReranker
from groundly_server.app import build_app
from groundly_server.infra.rag import RAG_PROTOCOL
from groundly_server.infra.supervisor import Supervisor
from groundly_server.settings import Settings
from groundly_telemetry import flush_tracing, setup_tracing, shutdown_tracing, traced

from tests.conftest import indexed, running, wait_job
from tests.integration.test_jobs_http import GatedRag, until_state
from tests.worker import FixedWorker, no_agents

STUB_SERVICE = Path(__file__).parents[1] / "server" / "stub_service.py"
STUB_FETCHER = Path(__file__).parents[1] / "rag" / "stub_fetcher.py"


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


def _spans(db: Path) -> list[tuple[str, str, str | None, str, dict, list[str]]]:
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "select trace_id, span_id, parent_id, name, attributes, links "
            "from spans order by start_ns"
        ).fetchall()
    return [(t, s, p, n, json.loads(a), json.loads(lnk)) for t, s, p, n, a, lnk in rows]


async def _until_jobs_traced(db: Path, *job_ids: int) -> None:
    """A job's span ends after its end is saved, so a job read as finished may still hold it.
    This waits for it, with tracing still on: a span that ends after shutdown is lost."""
    async with asyncio.timeout(30):
        while True:
            await asyncio.to_thread(flush_tracing)
            with contextlib.suppress(sqlite3.OperationalError):  # no table before the first write
                ended = {r[4]["groundly.job_id"] for r in _spans(db) if r[3] == "job"}
                if ended >= set(job_ids):
                    return
            await asyncio.sleep(0.05)


async def test_a_job_is_followed_from_its_request_to_its_last_file(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "one.md").write_text("# Memory\n\nVirtual memory maps pages.")
    (folder / "two.md").write_text("# Locks\n\nMutexes guard critical sections.")

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "demo", path=str(folder))
        await _until_jobs_traced(db, job["id"])
    finally:
        shutdown_tracing()

    assert job["state"] == "succeeded"
    rows = _spans(db)
    enq = next(r for r in rows if r[3] == "EnqueueIndex")
    assert enq[4] == {"groundly.job_id": job["id"]}

    job_span = next(r for r in rows if r[3] == "job")
    job_trace, job_sid, job_parent, _, job_attrs, job_links = job_span
    assert job_parent is None
    assert job_trace != enq[0]
    assert job_links == [f"{enq[0]}:{enq[1]}"]
    assert job_attrs == {
        "groundly.job_id": job["id"],
        "groundly.subject": "demo",
        "groundly.outcome": "succeeded",
    }

    in_job = [r for r in rows if r[0] == job_trace]
    run_span = next(r for r in in_job if r[3] == "RunIndexJob")
    assert run_span[2] == job_sid
    post_index = next(r for r in in_job if r[3] == "POST /index")
    assert post_index[2] == run_span[1]

    file_spans = [r for r in in_job if r[3] == "file"]
    assert len(file_spans) == 2
    assert {r[2] for r in file_spans} == {post_index[1]}
    assert {r[4]["groundly.file"] for r in file_spans} == {1, 2}
    for fs in file_spans:
        assert fs[4]["groundly.outcome"] == "indexed"
        assert fs[4]["groundly.chunks"] >= 1
        children = {r[3]: r for r in in_job if r[2] == fs[1]}
        assert set(children) == {"extract", "embed", "store"}
        for name in ("embed", "store"):
            assert children[name][4]["groundly.chunks"] == fs[4]["groundly.chunks"]


async def test_a_merged_request_records_the_job_it_joined_and_a_retry_its_origin(gated, tmp_path):
    client, gate = gated
    db = tmp_path / "traces.db"
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "one.md").write_text("# Faults\n\nA page fault occurs on a missing page.")

    setup_tracing("groundly-server", db)
    try:
        first = (await client.post("/api/subjects/demo/index", json={"path": str(folder)})).json()
        first_id = first["id"]
        await until_state(client, first_id, "running")

        second = (await client.post("/api/subjects/demo/index", json={})).json()
        second_id = second["id"]
        assert second["state"] == "queued"

        third = (await client.post("/api/subjects/demo/index", json={})).json()
        assert third["id"] == second_id

        cancelled = (await client.post(f"/api/jobs/{second_id}/cancel", json={})).json()
        assert cancelled["state"] == "cancelled"

        retry = (await client.post(f"/api/jobs/{second_id}/retry", json={})).json()
        retry_id = retry["id"]
        assert retry["retry_of"] == second_id

        gate.set()
        assert (await wait_job(client, first_id))["state"] == "succeeded"
        assert (await wait_job(client, retry_id))["state"] == "succeeded"
        await _until_jobs_traced(db, first_id, retry_id)
    finally:
        shutdown_tracing()

    rows = _spans(db)
    enqs = [r for r in rows if r[3] == "EnqueueIndex"]
    assert [r[4]["groundly.job_id"] for r in enqs] == [first_id, second_id, second_id]

    retry_req = next(r for r in rows if r[3] == "RetryJob")
    assert retry_req[4] == {"groundly.job_id": retry_id, "groundly.retry_of": second_id}

    jobs = {r[4]["groundly.job_id"]: r for r in rows if r[3] == "job"}
    assert set(jobs) == {first_id, retry_id}
    assert jobs[first_id][5] == [f"{enqs[0][0]}:{enqs[0][1]}"]
    assert "groundly.retry_of" not in jobs[first_id][4]
    assert jobs[retry_id][5] == [f"{retry_req[0]}:{retry_req[1]}"]
    assert jobs[retry_id][4]["groundly.retry_of"] == second_id
    assert jobs[retry_id][4]["groundly.outcome"] == "succeeded"


async def test_a_search_shows_where_its_time_went(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "one.md").write_text("# Paging\n\nA page fault loads the missing page from disk.")
    (folder / "two.md").write_text("# TLB\n\nThe TLB caches recent page table translations.")
    await indexed(client, "demo", path=str(folder))

    setup_tracing("groundly-server", db)
    try:
        r = await client.get("/api/subjects/demo/search", params={"q": "page fault"})
        assert r.status_code == 200 and r.json()["hits"]
    finally:
        shutdown_tracing()

    rows = _spans(db)
    search_span = next(r for r in rows if r[3] == "Search")
    in_search = [r for r in rows if r[0] == search_span[0]]
    post_search = next(r for r in in_search if r[3] == "POST /search")
    assert post_search[2] == search_span[1]

    by_name = {r[3]: r for r in in_search if r[2] == post_search[1]}
    expected = {
        "encode query",
        "channel dense",
        "channel sparse",
        "channel bm25",
        "fuse",
        "rerank",
    }
    assert expected <= set(by_name)
    for name in expected:
        assert isinstance(by_name[name][4]["groundly.count"], int)


async def test_a_profile_is_not_traced(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "one.md").write_text("# Paging\n\nA page fault loads the missing page from disk.")
    await indexed(client, "demo", path=str(folder))

    setup_tracing("groundly-server", db)
    try:
        url = "/api/subjects/demo/search"
        used = await client.get(
            url, params={"q": "page fault", "explain": "true", "profile": "rrf"}
        )
        refused = await client.get(url, params={"q": "page fault", "profile": "nope"})
        assert used.status_code == 200 and refused.status_code == 422
    finally:
        shutdown_tracing()

    assert [r[3] for r in _spans(db)].count("Search") == 2
    with sqlite3.connect(db) as conn:
        values = [str(v) for row in conn.execute("select * from spans") for v in row]
    assert any("UnknownProfile" in v for v in values)
    assert not [v for v in values if "rrf" in v or "nope" in v]


async def test_supervisor_fetch_and_lazy_model_spans(tmp_path, monkeypatch):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    sup = Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, str(STUB_SERVICE)],
        env={},
        log_path=tmp_path / "rag.log",
    )
    try:
        with traced("op") as op_span:
            op_trace = f"{op_span.get_span_context().trace_id:032x}"
            async with sup.use("work") as client:
                r = await client.get("/pid")
                assert r.status_code == 200
            assert await sup.unload() is True

            store = ModelStore(
                root=tmp_path / "models",
                specs={
                    "stub-model": ModelSpec(name="stub-model", files=(), finish=lambda _s, _o: None)
                },
                fetcher=[sys.executable, str(STUB_FETCHER)],
            )
            store.ensure(["stub-model"])

        monkeypatch.setattr(BgeM3Embedder, "_build", lambda _self: object())
        monkeypatch.setattr(BgeReranker, "_build", lambda _self: object())
        emb = BgeM3Embedder(store, idle_seconds=0)
        with emb._use():
            pass
        emb.unload()

        rer = BgeReranker(store, idle_seconds=0)
        with rer._use():
            pass
        rer.unload()
    finally:
        await sup.shutdown()
        shutdown_tracing()

    rows = _spans(db)
    op_row = next(r for r in rows if r[3] == "op")
    rag_start = next(r for r in rows if r[3] == "rag start")
    rag_stop = next(r for r in rows if r[3] == "rag stop")
    assert rag_start[0] == op_trace and rag_start[2] == op_row[1]
    assert rag_stop[0] == op_trace and rag_stop[2] == op_row[1]

    fetch = next(r for r in rows if r[3] == "model fetch")
    assert fetch[0] == op_trace and fetch[2] == op_row[1]
    assert fetch[4] == {"groundly.model": "stub-model"}

    loads = [r for r in rows if r[3] == "model load"]
    unloads = [r for r in rows if r[3] == "model unload"]
    assert {
        (r[4]["groundly.model"], r[4]["groundly.engine"] in ("mlx", "torch")) for r in loads
    } == {
        ("bge-m3", True),
        ("bge-reranker-v2-m3", True),
    }
    assert {
        (r[4]["groundly.model"], r[4]["groundly.engine"] in ("mlx", "torch")) for r in unloads
    } == {
        ("bge-m3", True),
        ("bge-reranker-v2-m3", True),
    }
