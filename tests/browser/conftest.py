"""The committed page in a headless browser (Chromium, or `GROUNDLY_TEST_BROWSER`), against a Core
served on a real loopback socket."""

import asyncio
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.settings import Settings
from playwright.async_api import Error, async_playwright
from uvicorn import Config, Server

from tests.runs import run_core
from tests.worker import FixedWorker, no_agents

BROWSERS = ("chromium", "firefox", "webkit")


@dataclass
class Site:
    url: str
    client: httpx.AsyncClient
    folder: Path
    port: int
    build: Callable[[], FastAPI]
    app: FastAPI = None  # pyrefly: ignore [bad-assignment]
    server: Server = None  # pyrefly: ignore [bad-assignment]
    task: asyncio.Task[None] = None  # pyrefly: ignore [bad-assignment]

    async def start(self) -> None:
        """A new Core on the same port and home, as after a restart."""
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", self.port))
        self.app = self.build()
        # Longer than the client keeps an idle connection, as in tests/runs.py.
        self.server = Server(Config(self.app, log_level="warning", timeout_keep_alive=60))
        self.task = asyncio.create_task(self.server.serve(sockets=[sock]))
        while not self.server.started:
            assert not self.task.done(), "Core did not start"
            await asyncio.sleep(0.01)

    async def stop(self) -> None:
        """Stop Core; the page then sees a server that is not running."""
        self.server.should_exit = True
        await self.task


@pytest.fixture(autouse=True)
async def index_runs_end():
    """RAG runs on the test's own loop here, so an index run that outlives its test would report
    to a closed loop. Set up first, this waits after Core has stopped."""
    yield
    for thread in threading.enumerate():
        if thread.name == "rag-index":
            await asyncio.to_thread(thread.join, 60)
            assert not thread.is_alive(), "an index run did not end"


@pytest.fixture
def gate(monkeypatch):
    """Indexing waits at the embedder while this is clear."""
    opened = threading.Event()
    encode = HashEmbedder.encode

    def wait(self, texts):
        assert opened.wait(60), "the test never opened the gate"
        return encode(self, texts)

    monkeypatch.setattr(HashEmbedder, "encode", wait)
    yield opened
    opened.set()


@pytest.fixture
async def site(tmp_path, cached_models):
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
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = Settings(home=tmp_path / "home", port=port)
    folder = tmp_path / "corpus"
    folder.mkdir()
    url = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient(base_url=url) as client:
        found = Site(
            url,
            client,
            folder,
            port,
            lambda: build_app(settings, FixedWorker(rag_client), *no_agents()),
        )
        await found.start()
        yield found
        await found.stop()


@pytest.fixture
async def run_site(request, tmp_path, cached_models):
    """A Core that can run the fake agent; an indirect parameter is its script."""
    script = getattr(request, "param", None)
    async with run_core(tmp_path, cached_models, script=script) as core:
        yield core


@pytest.fixture
async def page():
    name = os.environ.get("GROUNDLY_TEST_BROWSER", "chromium")
    if name not in BROWSERS:
        pytest.fail(f"GROUNDLY_TEST_BROWSER={name!r} — use one of: {', '.join(BROWSERS)}")
    async with async_playwright() as playwright:
        try:
            browser = await getattr(playwright, name).launch()
        except Error as error:
            if "Executable doesn't exist" not in str(error):
                raise
            what = "--only-shell chromium" if name == "chromium" else name
            missing = f"no browser — run: uv run playwright install {what}"
            if os.environ.get("CI"):
                pytest.fail(missing)
            pytest.skip(missing)
        async with await browser.new_context(viewport={"width": 1280, "height": 800}) as context:
            page = await context.new_page()
            yield page
            # A route handler still at work would fail on the closed context, in the teardown.
            await page.unroute_all(behavior="ignoreErrors")
        await browser.close()
