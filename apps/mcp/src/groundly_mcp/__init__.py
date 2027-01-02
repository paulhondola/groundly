"""`groundly mcp`: a stdio MCP server that relays every call to the running Groundly server.
It loads no model and holds no data; with no server, every tool names the missing server."""

from collections.abc import Callable
from typing import Annotated

import httpx2
from fastmcp import FastMCP
from fastmcp.client.transports import ClientTransport, FastMCPTransport
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.dependencies import get_context
from fastmcp.server.middleware import Middleware
from fastmcp.server.providers.proxy import FastMCPProxy, ProxyClient
from groundly_contracts.api import QuestionInput, ReviewInput, TopicInput
from groundly_contracts.mcp import SERVER_INSTRUCTIONS
from groundly_contracts.runtime import NOT_RUNNING
from mcp.types import Implementation
from pydantic import Field

__all__ = ["build_relay"]

# httpx2.ConnectError: a unix socket that is not there raises no ConnectionError underneath.
_UNREACHABLE = (httpx2.ConnectError, ConnectionError)


def _unreachable(exc: BaseException) -> bool:
    """True when `exc`, or anything it was raised from, says the server cannot be reached.
    A server that is slow to answer is running."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, _UNREACHABLE):
            return True
        if isinstance(seen, BaseExceptionGroup):
            return any(_unreachable(e) for e in seen.exceptions)
        seen = seen.__cause__ or seen.__context__
    return False


def _agent() -> Implementation:
    """The name and version the relay's own agent gave it, both empty when it gave none: left
    out, FastMCP would send its own name."""
    try:
        params = get_context().session.client_params
    except RuntimeError:  # no request of the agent's is being served
        params = None
    info = params.client_info if params else None
    if info is None:
        return Implementation(name="", version="")
    return Implementation(name=info.name, version=info.version)


def _offline() -> FastMCP:
    mcp = FastMCP("groundly", instructions=SERVER_INSTRUCTIONS)

    @mcp.tool
    async def search(subject: str, query: str, k: Annotated[int, Field(ge=1, le=50)] = 8) -> dict:
        """Search this course's own materials. Returns `hits`, plus `waiting` and `failed`,
        which count files whose text is not in the results, not indexed yet or unreadable: when
        either isn't 0, tell the student. Groundly isn't running, so this names how to start
        it."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def list_subjects() -> dict:
        """List the subjects. Groundly isn't running, so this names how to start it."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def outline(subject: str, path: str | None = None) -> dict:
        """Show a subject's files, topic map or headings. Groundly isn't running, so this names how
        to start it. An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def get_page(uri: str) -> list[dict]:
        """Open what a search citation points to. Groundly isn't running, so this names how to
        start it."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def submit_tree(subject: str, tree: list[TopicInput]) -> dict:
        """Check and store a course's topic map. Groundly isn't running, so this names how to start
        it. An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def topic(subject: str, topic_id: str) -> dict:
        """Read a topic before writing questions. Groundly isn't running, so this names how to start
        it. An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def submit_questions(subject: str, topic_id: str, questions: list[QuestionInput]) -> dict:
        """Check and store questions for a topic. Groundly isn't running, so this names how to start
        it. An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool(annotations={"destructiveHint": True})
    async def remove_questions(
        subject: str, question_ids: Annotated[list[str], Field(min_length=1)]
    ) -> dict:
        """Remove questions. Groundly isn't running, so this names how to start it. An ID is copied
        whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def progress(subject: str) -> dict:
        """Show the student's progress. Groundly isn't running, so this names how to start it. An ID
        is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def answers_to_review(subject: str) -> dict:
        """List written answers awaiting review. Groundly isn't running, so this names how to start
        it. An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    @mcp.tool
    async def review_answers(
        subject: str, reviews: Annotated[list[ReviewInput], Field(min_length=1, max_length=20)]
    ) -> dict:
        """Record reviews of written answers. Groundly isn't running, so this names how to start it.
        An ID is copied whole, as in `42-k7f3`."""
        raise ToolError(NOT_RUNNING)

    return mcp


class _NotRunning(Middleware):
    """A server that stopped mid-session answers like one that was never started."""

    def __init__(self, offline: FastMCP) -> None:
        self._offline = offline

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
        transport = target if target is not None else FastMCPTransport(offline)
        return ProxyClient(transport, client_info=_agent())

    # Its own instructions: a host that spawned the relay before Core started still gets the
    # retrieval norm, which is sent only once, at initialize.
    relay = FastMCPProxy(
        client_factory=client,
        provider_error_strategy="raise",
        name="groundly",
        instructions=SERVER_INSTRUCTIONS,
    )
    relay.add_middleware(_NotRunning(offline))
    return relay
