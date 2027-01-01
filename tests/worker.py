"""Test worker wrapping a pre-built httpx.AsyncClient in the Supervisor interface."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from groundly_contracts.rag import WorkerHealth
from groundly_server.infra.workers import (
    BridgeUnavailable,
    RagUnavailable,
    SandboxUnavailable,
)
from groundly_server.modules.system import WorkerState
from groundly_telemetry import inject_headers
from pydantic import ValidationError


class FixedWorker:
    """In-process stand-in for Supervisor when tests wire RAG over ASGI or MockTransport."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self.now = WorkerState("running", None, None)  # a test may set what the status reads
        self.mute = False  # set it, and the health probe gets no answer
        self.stops = 0  # how often stop_now was asked for
        self.stopped = True  # what stop_now answers
        self.on_idle: Callable[[], Awaitable[None]] | None = None

    @property
    def state(self) -> WorkerState:
        return self.now

    @asynccontextmanager
    async def use(self, work: str) -> AsyncIterator[httpx.AsyncClient]:
        try:
            yield self._client
        except httpx.TimeoutException:
            raise
        except httpx.TransportError as exc:
            raise RagUnavailable() from exc

    async def health(self) -> WorkerHealth | None:
        if self.mute:
            return None
        try:
            response = await self._client.get("/health", headers=inject_headers({}), timeout=0.5)
        except (httpx.HTTPError, RuntimeError):
            return None
        if response.status_code != 200:
            return None
        try:
            return WorkerHealth.model_validate_json(response.content)
        except ValidationError:
            return None

    async def stop_now(self) -> bool:
        self.stops += 1
        return self.stopped

    async def stop_if_idle(self) -> bool:
        return False

    async def unload(self) -> bool:
        return False

    async def shutdown(self) -> None:
        pass


class FixedService:
    """In-process stand-in for the bridge's or the sandbox's supervisor."""

    def __init__(
        self, client: httpx.AsyncClient, unavailable: type[RuntimeError], state: str = "stopped"
    ) -> None:
        self._client = client
        self._unavailable = unavailable
        self.now = WorkerState(state, None, None)  # a test may set what the status reads
        self.answers = False  # whether the health probe gets an answer
        self.used: list[str] = []  # the work of every use, which would start the real service
        self.broken: RuntimeError | None = None  # set it, and every use fails with it
        self.on_idle: Callable[[], Awaitable[None]] | None = None
        self.hold: asyncio.Event | None = None  # set it, and every use waits for it

    @property
    def state(self) -> WorkerState:
        return self.now

    @asynccontextmanager
    async def use(self, work: str) -> AsyncIterator[httpx.AsyncClient]:
        self.used.append(work)
        if self.hold is not None:
            await self.hold.wait()
        if self.broken is not None:
            raise self.broken
        try:
            yield self._client
        except httpx.TimeoutException:
            raise
        except httpx.TransportError as exc:
            raise self._unavailable() from exc

    async def health(self) -> object | None:
        return "answered" if self.answers else None

    async def stop_if_idle(self) -> bool:
        return False


def no_agents() -> tuple[FixedService, FixedService]:
    """A bridge and a sandbox for a Core that can run no agent."""
    support = {"supported": False, "cause": "this test has no sandbox"}

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/providers":
            claude = {"id": "claude", "label": "Claude", "available": True}
            claude |= {"cause": None, "install_command": None}
            return httpx.Response(200, json={"providers": [claude]})
        return httpx.Response(200, json={"working": [], "support": support})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://none")
    return (
        FixedService(client, BridgeUnavailable),
        FixedService(client, SandboxUnavailable),
    )
