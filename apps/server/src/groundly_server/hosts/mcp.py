"""The MCP host: tools dispatch the same messages the HTTP routes do."""

import fastmcp
from dishka import AsyncContainer
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from groundly_contracts.api import SearchHit
from mediary import Mediator

from groundly_server.modules.retrieval import RagUnavailable, Search
from groundly_server.modules.subjects import InvalidSubjectName, SubjectNotFound

SERVER_INSTRUCTIONS = """Groundly serves local, indexed course knowledge bases. Each \
`subject` is one university course: its slides, notes and past exams.

When the student asks about a subject, retrieve before you answer. Do not answer from your \
own knowledge of the topic — a course's definitions, notation and emphasis are what the \
student is graded on, and general knowledge is not a substitute for them. Whichever groundly \
tools you have been given are enough to do this. Cite what you use: every chunk carries a \
`groundly://` uri that resolves to a document and page."""
"""The retrieval norm, stated once for the whole server. Never rank one tool above another
here: a host given a subset of tools falls back to answering from memory."""

_DOMAIN_ERRORS = (InvalidSubjectName, SubjectNotFound, RagUnavailable)


def build_mcp(container: AsyncContainer) -> FastMCP:
    # FastMCP's native spans carry error messages, arguments and session ids; Core's own spans
    # (TracingMiddleware, mediator behaviors) are the only ones traces.db keeps.
    fastmcp.settings.telemetry_mode = "off"
    mcp = FastMCP("groundly", instructions=SERVER_INSTRUCTIONS)

    @mcp.tool
    async def search(subject: str, query: str, k: int = 8) -> list[SearchHit]:
        """Search this course's own materials — the slides, notes and past exams the student
        is examined on. Use it for ANY question about `subject`, including ones you already
        know the general answer to: a course's definitions, notation, emphasis and worked
        examples are what the student is graded on, and they differ from the textbook
        treatment. Returns ranked verbatim chunks, each with its path, page and a
        `groundly://` uri you can cite. No LLM call, no provider needed — you compose the
        answer from what comes back, so cite the chunks you used."""
        async with container() as request:
            mediator = await request.get(Mediator)
            try:
                result = await mediator.send(Search(subject, query, k))
            except _DOMAIN_ERRORS as exc:
                raise ToolError(str(exc)) from exc
        return result.hits

    return mcp
