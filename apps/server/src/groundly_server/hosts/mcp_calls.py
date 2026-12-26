"""One span for each tool call: the tool, the name the agent gave itself, the course and counts.

Nothing else of the arguments or the result is read, because a span holds no course text."""

from collections.abc import Callable
from contextlib import suppress
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools.base import ToolResult
from groundly_telemetry import traced
from mcp.types import CallToolRequestParams

from groundly_server.modules.retrieval import parse_citation_uri


def _topics(topics: list[dict[str, Any]]) -> int:
    return sum(1 + _topics(t["subtopics"]) for t in topics)


def _uncounted(result: Any) -> tuple[None, None]:
    return None, None


# Every tool, with the `(count, rejected)` of its structured result.
COUNTS: dict[str, Callable[[Any], tuple[int | None, int | None]]] = {
    "search": lambda r: (len(r["hits"]), None),
    "submit_tree": lambda r: (_topics(r["topics"] or []), len(r["rejections"])),
    "submit_questions": lambda r: (len(r["accepted"]), len(r["rejected"])),
    "remove_questions": lambda r: (len(r["ids"]), None),
    "review_answers": lambda r: (len(r["ids"]), None),
    "answers_to_review": lambda r: (len(r["answers"]), None),
    "list_subjects": _uncounted,
    "outline": _uncounted,
    "get_page": _uncounted,
    "topic": _uncounted,
    "progress": _uncounted,
}


def _client(context: MiddlewareContext[Any]) -> str | None:
    """The agent's claim about itself, printable and short."""
    served = context.fastmcp_context
    params = served.session.client_params if served else None
    if params is None:
        return None
    printable = "".join(c for c in params.client_info.name if c.isprintable())
    return printable[:64].strip() or None


def _course(tool: str, arguments: dict[str, Any]) -> str | None:
    if tool == "list_subjects":
        return None
    if tool == "get_page":
        return parse_citation_uri(arguments["uri"]).subject
    return arguments["subject"]


class RecordCalls(Middleware):
    """Goes first, so its span covers all of a call. It sends no message of its own, because
    any message outside a run's list ends the run."""

    def __init__(self, is_run: Callable[[], bool]) -> None:
        self._is_run = is_run

    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        tool = context.message.name
        known = tool in COUNTS
        client = None
        with suppress(Exception):  # here and below: a record never costs a call
            client = _client(context)
        with traced(
            f"tool {tool if known else 'unknown'}",
            client=client,
            kind="run" if self._is_run() else None,
        ) as span:
            try:
                result = await call_next(context)
            except BaseException as exc:
                # `send` passes a known error on as the cause of a ToolError.
                cause = exc.__cause__ if isinstance(exc, ToolError) else None
                span.set_attribute("groundly.outcome", type(cause or exc).__name__)
                raise
            # Only a call that returned names its course: a failed one may name none that exists.
            if known:
                with suppress(Exception):
                    subject = _course(tool, context.message.arguments or {})
                    if subject is not None:
                        span.set_attribute("groundly.subject", subject)
                with suppress(Exception):
                    count, rejected = COUNTS[tool](result.structured_content)
                    if count is not None:
                        span.set_attribute("groundly.count", count)
                    if rejected is not None:
                        span.set_attribute("groundly.rejected", rejected)
            return result
