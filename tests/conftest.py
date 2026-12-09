import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_server.app import build_app
from groundly_server.settings import Settings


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
async def core(tmp_path):
    """In-process Core with the RAG app on ASGITransport and a stub embedder."""
    rag_app = create_rag(token="t", home=tmp_path, embedder=HashEmbedder())
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=tmp_path, port=8765), rag_client)
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield app, client
