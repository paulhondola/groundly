"""Composition root, part 2: the FastAPI app with every host. The only module that wires
adapters and infrastructure into the hosts."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from dishka import make_async_container
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastmcp.utilities.lifespan import combine_lifespans
from groundly_contracts.runtime import VERSION
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware

from groundly_server.container import providers
from groundly_server.hosts import api, web
from groundly_server.hosts.mcp import build_mcp
from groundly_server.hosts.perimeter import Perimeter
from groundly_server.infra.rag import HttpRag
from groundly_server.settings import Settings


def build_app(settings: Settings, rag_client: httpx.AsyncClient) -> FastAPI:
    container = make_async_container(*providers(settings, HttpRag(rag_client)))
    mcp = build_mcp(container)
    mcp_app = mcp.http_app(path="/", allowed_hosts=["groundly.localhost"])

    @asynccontextmanager
    async def close_container(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await container.close()

    app = FastAPI(
        title="Groundly",
        version=VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        telemetry=FASTAPI_TELEMETRY_OFF,
        lifespan=combine_lifespans(close_container, mcp_app.lifespan),
    )
    app.state.mcp = mcp
    setup_dishka(container, app)
    app.include_router(api.router)
    api.add_error_handlers(app)
    app.mount("/mcp", mcp_app)
    web.mount(app)
    app.add_middleware(Perimeter, port=settings.port)
    app.add_middleware(TracingMiddleware)
    return app


def openapi_document(app: FastAPI) -> dict[str, Any]:
    """The OpenAPI document of the /api routes only, for the page's generated types."""
    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/")]
    return get_openapi(title=app.title, version=app.version, routes=routes)
