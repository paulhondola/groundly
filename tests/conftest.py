import asyncio
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.chunking import StructuralChunker
from groundly_rag.embedder import HashEmbedder
from groundly_rag.models.store import ModelStore, default_store
from groundly_rag.pipeline import OfflineTokenizer
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.settings import Settings

from tests.worker import FixedWorker, no_agents


@pytest.fixture(scope="session")
def cached_models() -> ModelStore:
    """Tests inject their cache explicitly. Production always owns home/models."""
    store = default_store(Path.home() / ".cache" / "groundly-tests")
    store.ensure(["docling"])
    return store


@pytest.fixture(scope="session")
def docling_models(cached_models) -> Path:
    return cached_models.path("docling")


@pytest.fixture
def stub_chunker() -> StructuralChunker:
    """Deterministic offline structural chunker for stub-worker fixtures."""
    return StructuralChunker(OfflineTokenizer())


@pytest.fixture(scope="module")
def corpus(tmp_path_factory) -> Path:
    """Only course files are searchable. The probe list contains the exact test queries."""
    return shutil.copytree(
        Path(__file__).parent / "fixtures/corpus",
        tmp_path_factory.mktemp("copy") / "corpus",
        ignore=shutil.ignore_patterns("expected.json"),
    )


@asynccontextmanager
async def running(app):
    """Run the app's lifespan in a task of its own: pytest-asyncio sets a fixture up and tears
    it down in different tasks, and FastMCP's lifespan holds an anyio cancel scope that must be
    exited by the task that entered it."""
    started, stop = asyncio.Event(), asyncio.Event()

    async def run():
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    task = asyncio.create_task(run())
    await started.wait()
    try:
        yield
    finally:
        stop.set()
        await task


@pytest.fixture
async def core(tmp_path, cached_models):
    """In-process Core with the RAG app on ASGITransport and a stub embedder."""
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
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
        yield app, client


FINISHED = ("succeeded", "failed", "interrupted", "cancelled")


async def wait_job(client: httpx.AsyncClient, job_id: int, timeout: float = 600) -> dict:
    """Poll the job until it is finished and return its detail. The cap is above the RAG
    service's 300 s per-page extraction limit: a cold docling start under a loaded test run can
    take over a minute, which is slow, not stuck."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        r = await client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()
        if job["state"] in FINISHED:
            return job
        assert loop.time() < deadline, f"job {job_id} did not finish: {job}"
        await asyncio.sleep(0.02)


async def indexed(client: httpx.AsyncClient, subject: str, **body) -> dict:
    """POST the index route and wait for its job; returns the finished job with `linked`."""
    r = await client.post(f"/api/subjects/{subject}/index", json=body)
    assert r.status_code == 202, r.text
    return {**await wait_job(client, r.json()["id"]), "linked": r.json()["linked"]}
