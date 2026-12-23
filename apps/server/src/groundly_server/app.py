"""Composition root, part 2: the FastAPI app with every host. The only module that wires
adapters and infrastructure into the hosts."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, Literal

from dishka import make_async_container
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI
from fastmcp.utilities.lifespan import combine_lifespans
from groundly_contracts.runtime import VERSION
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware, prune_spans
from mediary import Mediator
from starlette.routing import Route

from groundly_server.container import providers
from groundly_server.hosts import api, web
from groundly_server.hosts.mcp import build_mcp
from groundly_server.hosts.perimeter import Perimeter
from groundly_server.infra.rag import ManagedWorker
from groundly_server.infra.supervisor import ManagedService
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.subjects.ports import SubjectRegistry
from groundly_server.modules.system.application import StopIdleWorker
from groundly_server.settings import Settings

logger = logging.getLogger(__name__)
_PRUNE_INTERVAL_SECONDS = 3600


def build_app(
    settings: Settings,
    worker: ManagedWorker,
    bridge: ManagedService,
    sandbox: ManagedService,
) -> FastAPI:
    container = make_async_container(*providers(settings, worker, bridge, sandbox))
    mcp = build_mcp(container)
    # Served at exactly /mcp (the documented host URL); /mcp/ redirects there.
    mcp_app = mcp.http_app(path="/mcp", allowed_hosts=["groundly.localhost"])

    @asynccontextmanager
    async def core_lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async def _stop_idle(service: Literal["rag", "bridge", "sandbox"]) -> None:
            async with container() as scope:
                mediator = await scope.get(Mediator)
                await mediator.send(StopIdleWorker(service))

        worker.on_idle = partial(_stop_idle, "rag")
        bridge.on_idle = partial(_stop_idle, "bridge")
        sandbox.on_idle = partial(_stop_idle, "sandbox")
        registry = await container.get(SubjectRegistry)
        # Before any job: it puts back what a stopped server left set aside.
        await asyncio.to_thread(registry.recover)
        runner = await container.get(JobRunner)
        await runner.start()
        first_done = asyncio.Event()

        async def _prune_loop() -> None:
            traces_db = settings.home / "traces.db"
            while True:
                try:
                    await asyncio.to_thread(prune_spans, traces_db)
                except Exception as exc:  # noqa: BLE001 - tracing failure never breaks Core
                    logger.warning("traces prune failed: %s", type(exc).__name__)
                finally:
                    first_done.set()
                await asyncio.sleep(_PRUNE_INTERVAL_SECONDS)

        prune_task = asyncio.create_task(_prune_loop())
        try:
            await first_done.wait()
            yield
        finally:
            prune_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await prune_task
            worker.on_idle = bridge.on_idle = sandbox.on_idle = None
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
