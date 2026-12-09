"""`groundly mcp`: a stdio MCP server that relays every call to the running Groundly server.
It loads no model and holds no data; with no server, every tool names the missing server."""

from collections.abc import Callable

import httpx
from fastmcp import FastMCP
from fastmcp.client.transports import ClientTransport, FastMCPTransport
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.server.providers.proxy import FastMCPProxy, ProxyClient
from groundly_contracts.runtime import NOT_RUNNING

__all__ = ["build_relay"]

_UNREACHABLE = (httpx.TransportError, ConnectionError)


def _unreachable(exc: BaseException) -> bool:
    """True when `exc`, or anything it was raised from, says the server cannot be reached."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, _UNREACHABLE):
            return True
        if isinstance(seen, BaseExceptionGroup):
            return any(_unreachable(e) for e in seen.exceptions)
        seen = seen.__cause__ or seen.__context__
    return False


def _offline() -> FastMCP:
    mcp = FastMCP("groundly")

    @mcp.tool
    async def search(subject: str, query: str, k: int = 8) -> list[dict]:
        """Search this course's own materials. Groundly isn't running, so this names how to
        start it."""
        raise ToolError(NOT_RUNNING)

    return mcp


class _NotRunning(Middleware):
    """A server that stopped mid-session answers like one that was never started."""

    def __init__(self) -> None:
        self._offline = _offline()

    async def on_call_tool(self, context, call_next):
        try:
            return await call_next(context)
        except NotFoundError as exc:
            # The proxy reports an unreachable backend as an unknown tool; a running server
            # always has every tool the offline relay lists.
            if await self._offline.get_tool(context.message.name) is not None:
                raise ToolError(NOT_RUNNING) from exc
            raise
        except Exception as exc:
            if _unreachable(exc):
                raise ToolError(NOT_RUNNING) from exc
            raise

    async def on_list_tools(self, context, call_next):
        try:
            return await call_next(context)
        except Exception as exc:
            if _unreachable(exc):
                return await self._offline.list_tools()
            raise


def build_relay(resolve: Callable[[], ClientTransport | None]) -> FastMCP:
    """`resolve` names the server's transport, or None when none runs. It is asked on every
    request, so a server started, stopped or restarted after the host spawned the relay is
    found without restarting the host."""

    offline = _offline()

    def client() -> ProxyClient:
        target = resolve()
        return ProxyClient(target if target is not None else FastMCPTransport(offline))

    relay = FastMCPProxy(client_factory=client, provider_error_strategy="raise", name="groundly")
    relay.add_middleware(_NotRunning())
    return relay
