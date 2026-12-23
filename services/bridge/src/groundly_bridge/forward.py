"""The server on a run's unix socket: everything that arrives at /mcp goes on to Core's /mcp with
the run token added, and nothing else can be reached through it."""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator

import httpx
import uvicorn
from groundly_contracts.acp import Address
from groundly_telemetry import inject_headers
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

# Per connection, or set by the bridge itself. The agent's side names no host, origin or token.
_DROPPED = frozenset(
    {
        "authorization",
        "connection",
        "content-length",
        "host",
        "keep-alive",
        "origin",
        "transfer-encoding",
        "upgrade",
    }
)


def _kept(headers) -> dict[str, str]:
    return {name: value for name, value in headers.items() if name.lower() not in _DROPPED}


class SocketFailed(RuntimeError):
    """The run's socket could not be opened."""


class _Server(uvicorn.Server):
    """The process's signals stay the service's: runs overlap, and each would restore them out
    of order."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


@contextlib.asynccontextmanager
async def forwarding(path: str, core: Address) -> AsyncIterator[None]:
    client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(30, read=600))

    async def mcp(request: Request) -> Response:
        headers = inject_headers(_kept(request.headers))
        headers["authorization"] = f"Bearer {core.token}"
        try:
            upstream = await client.send(
                client.build_request(
                    request.method, core.url, headers=headers, content=await request.body()
                ),
                stream=True,
            )
        except httpx.HTTPError:
            return Response(status_code=502)

        async def body() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(body(), upstream.status_code, headers=_kept(upstream.headers))

    app = Starlette(routes=[Route("/mcp", mcp, methods=["GET", "POST", "DELETE"])])
    # Bound here, so that a failure is the run's and not the server's exit, and listening before
    # the agent can connect.
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        try:
            listener.bind(path)
            listener.listen()
        except OSError as exc:
            raise SocketFailed(path) from exc
        server = _Server(
            uvicorn.Config(
                app,
                log_config=None,
                access_log=False,
                lifespan="off",
                timeout_graceful_shutdown=1,
                proxy_headers=False,
            )
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            yield
        finally:
            server.should_exit = True
            server.force_exit = True
            await serving
    finally:
        listener.close()
        await client.aclose()
