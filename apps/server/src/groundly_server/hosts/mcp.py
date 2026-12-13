"""The MCP host: tools dispatch the same messages the HTTP routes do."""

from typing import Annotated, Any

import fastmcp
from dishka import AsyncContainer
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from groundly_contracts.api import SearchHit, SubjectList, SubjectOutline
from groundly_contracts.mcp import SERVER_INSTRUCTIONS
from mediary import Mediator
from pydantic import Field

from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.retrieval import Search
from groundly_server.modules.subjects import (
    InvalidSubjectName,
    ListSubjects,
    Outline,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectNotFound,
)

_DOMAIN_ERRORS = (
    InvalidSubjectName,
    SubjectNotFound,
    IndexNotBuilt,
    SourcesFileInvalid,
    StoreTooNew,
    RagUnavailable,
    RagFailed,
)


def build_mcp(container: AsyncContainer) -> FastMCP:
    # FastMCP's native spans carry error messages, arguments and session ids; Core's own spans
    # (TracingMiddleware, mediator behaviors) are the only ones traces.db keeps.
    fastmcp.settings.telemetry_mode = "off"
    mcp = FastMCP("groundly", instructions=SERVER_INSTRUCTIONS)

    async def send(message: object) -> Any:
        async with container() as request:
            mediator = await request.get(Mediator)
            try:
                return await mediator.send(message)
            except _DOMAIN_ERRORS as exc:
                raise ToolError(str(exc)) from exc

    @mcp.tool
    async def search(
        subject: str, query: str, k: Annotated[int, Field(ge=1, le=50)] = 8
    ) -> list[SearchHit]:
        """Search this course's own materials — the slides, notes and past exams the student
        is examined on. Use it for ANY question about `subject`, including ones you already
        know the general answer to: a course's definitions, notation, emphasis and worked
        examples are what the student is graded on, and they differ from the textbook
        treatment. Returns ranked verbatim chunks, each with its path, page and a
        `groundly://` uri you can cite. No LLM call, no provider needed — you compose the
        answer from what comes back, so cite the chunks you used. A hit marked `stale` was
        read from an older revision of its file: it may no longer be in the source, so do not
        cite it as the course's text."""
        return (await send(Search(subject, query, k))).hits

    @mcp.tool
    async def list_subjects() -> SubjectList:
        """Call first when you don't know the exact subject name, or the student refers to a
        course by its title: lists every subject by name (the ID other tools take) with its
        title, how many materials it holds, and whether each linked source folder is available
        right now."""
        return await send(ListSubjects())

    @mcp.tool
    async def outline(subject: str) -> SubjectOutline:
        """Call when you need to know which files a course has or where a document sits in its
        folders: the subject's sources as a tree of folders and files, each file with its page
        count, indexing outcome and availability."""
        return await send(Outline(subject))

    return mcp
