"""The committed page in headless Chromium, against a Core served on a real loopback socket."""

import asyncio
import os
import socket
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

from tests.worker import FixedWorker, no_agents

NO_BROWSER = "no browser — run: uv run playwright install --only-shell chromium"


@dataclass
class Site:
    url: str
    client: httpx.AsyncClient
    app: FastAPI
    folder: Path
    server: Server
    task: asyncio.Task[None]

    async def stop(self) -> None:
        """Stop Core; the page then sees a server that is not running."""
        self.server.should_exit = True
        await self.task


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
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = build_app(
        Settings(home=tmp_path / "home", port=port), FixedWorker(rag_client), *no_agents()
    )
    server = Server(Config(app, log_level="warning"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        assert not task.done(), "Core did not start"
        await asyncio.sleep(0.01)
    folder = tmp_path / "corpus"
    folder.mkdir()
    url = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient(base_url=url) as client:
        found = Site(url, client, app, folder, server, task)
        yield found
        await found.stop()
    sock.close()


@pytest.fixture
async def page():
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch()
        except Error as error:
            if "Executable doesn't exist" not in str(error):
                raise
            if os.environ.get("CI"):
                pytest.fail(NO_BROWSER)
            pytest.skip(NO_BROWSER)
        async with await browser.new_context(viewport={"width": 1280, "height": 800}) as context:
            yield await context.new_page()
        await browser.close()
