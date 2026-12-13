"""The MCP host: tools dispatch the same messages the HTTP routes do."""

from typing import Annotated, Any
from urllib.parse import quote

import fastmcp
from dishka import AsyncContainer
from fastmcp import FastMCP
from fastmcp.exceptions import ResourceError, ToolError
from groundly_contracts.api import PageChunk, PageResult, SearchHit, SubjectList, SubjectOutline
from groundly_contracts.mcp import SERVER_INSTRUCTIONS
from mediary import Mediator
from pydantic import Field

from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.retrieval import (
    GetPage,
    InvalidCitation,
    Search,
    UnknownMaterial,
    citation_uri,
)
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
    InvalidCitation,
    UnknownMaterial,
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

    async def send(message: object, error: type[Exception] = ToolError) -> Any:
        async with container() as request:
            mediator = await request.get(Mediator)
            try:
                return await mediator.send(message)
            except _DOMAIN_ERRORS as exc:
                raise error(str(exc)) from exc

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

    @mcp.tool
    async def get_page(uri: str) -> list[PageChunk]:
        """Open what a search citation points to: pass a hit's `uri` verbatim to read every
        chunk on that page, in order — use it when a hit needs its surrounding context. A uri
        without `#page` returns the whole material; change N to read a neighbouring page; an
        empty list means you are past the end. Verbatim indexed text only."""
        result: PageResult = await send(GetPage(uri))
        return result.chunks

    @mcp.resource("groundly://{subject}/{source}/{path*}", mime_type="application/json")
    async def document(subject: str, source: str, path: str) -> dict[str, list[dict[str, Any]]]:
        """A material's verbatim chunks grouped by page — never raw file bytes, never
        summaries. FastMCP drops a citation's `#page=N` before matching (a fragment is not
        part of a resource's identity), so this is always the whole document; `get_page`
        is the tool that opens one page."""
        # FastMCP already percent-decodes template segments once; re-encode before parsing so
        # literal `%` or `#` in filenames is never decoded twice or split as a fragment, and
        # quote `/` in subject/source so an encoded slash cannot shift segments.
        uri = citation_uri(quote(subject, safe=""), quote(source, safe=""), path, None)
        result: PageResult = await send(GetPage(uri), error=ResourceError)
        pages: dict[str, list[dict[str, Any]]] = {}
        for chunk in result.chunks:
            key = "unpaginated" if chunk.page is None else str(chunk.page)
            pages.setdefault(key, []).append(chunk.model_dump())
        return pages

    return mcp
