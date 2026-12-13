"""Composition root, part 2: the FastAPI app with every host. The only module that wires
adapters and infrastructure into the hosts."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from dishka import make_async_container
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from fastmcp.utilities.lifespan import combine_lifespans
from groundly_contracts.runtime import VERSION
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware
from starlette.routing import Route

from groundly_server.container import providers
from groundly_server.hosts import api, web
from groundly_server.hosts.mcp import build_mcp
from groundly_server.hosts.perimeter import Perimeter
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.settings import Settings


def build_app(settings: Settings, rag_client: httpx.AsyncClient) -> FastAPI:
    container = make_async_container(*providers(settings, HttpRag(rag_client)))
    mcp = build_mcp(container)
    # Served at exactly /mcp (the documented host URL); /mcp/ redirects there.
    mcp_app = mcp.http_app(path="/mcp", allowed_hosts=["groundly.localhost"])

    @asynccontextmanager
    async def core_lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runner = await container.get(JobRunner)
        await runner.start()
        try:
            yield
        finally:
            await runner.shutdown()
        await container.close()

    app = FastAPI(
        title="Groundly",
        version=VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        telemetry=FASTAPI_TELEMETRY_OFF,
        lifespan=combine_lifespans(core_lifespan, mcp_app.lifespan),
    )
    app.state.mcp = mcp
    setup_dishka(container, app)
    app.include_router(api.router)
    api.add_error_handlers(app)
    app.include_router(web.router)
    app.router.routes += [Route("/mcp", mcp_app), Route("/mcp/", mcp_app)]
    web.mount(app)
    app.add_middleware(Perimeter, port=settings.port)
    app.add_middleware(TracingMiddleware)
    return app


def openapi_document(app: FastAPI) -> dict[str, Any]:
    """The OpenAPI document of the /api routes only, for the page's generated types."""
    document = app.openapi()
    document["paths"] = {p: v for p, v in document["paths"].items() if p.startswith("/api/")}
    return document
