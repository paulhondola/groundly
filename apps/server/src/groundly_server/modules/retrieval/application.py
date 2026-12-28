"""Search and read a subject's evidence."""

import json
import logging
from dataclasses import dataclass

from groundly_contracts.api import (
    FileHeadings,
    HeadingList,
    HitExplain,
    PageChunk,
    PageHeading,
    PageResult,
    SearchHit,
    SearchResult,
)
from groundly_contracts.rag import (
    RagHeadingsRequest,
    RagHeadingsResponse,
    RagPageRequest,
    RagSearchRequest,
    RelativeFile,
)
from mediary.cqrs import Query, query

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.retrieval.domain import (
    HEADINGS_BUDGET,
    PATHS_BUDGET,
    Citation,
    UnknownPath,
    citation_uri,
    parse_citation_uri,
)
from groundly_server.modules.retrieval.ports import (
    MaterialCatalog,
    NotSearchable,
    RagSearcher,
    UnknownMaterial,
)
from groundly_server.modules.subjects import (
    Material,
    SubjectName,
    SubjectNotFound,
    coverage,
    index_kept,
    unread_cause,
)

log = logging.getLogger(__name__)


@query
@dataclass(frozen=True)
class Search(Query[SearchResult]):
    subject: str
    query: str
    k: int = 8
    explain: bool = False
    rerank: bool = True
    profile: str | None = None


class SearchHandler:
    def __init__(self, catalog: MaterialCatalog, rag: RagSearcher) -> None:
        self._catalog = catalog
        self._rag = rag

    async def handle(self, q: Search) -> SearchResult:
        subject = SubjectName.parse(q.subject)
        if not self._catalog.exists(subject):
            raise SubjectNotFound(subject)
        course = await self._catalog.course(subject)
        before = course.materials
        async with index_kept(self._catalog, subject, course):
            response = await self._rag.search(
                RagSearchRequest(
                    subject=subject,
                    representation=course.index,
                    query=q.query,
                    k=q.k,
                    explain=q.explain,
                    rerank=q.rerank,
                    profile=q.profile,
                    leave_out=[
                        RelativeFile(source=m.source, relative_path=m.relative_path)
                        for m in before
                        if not m.searchable
                    ],
                )
            )
        after = await self._catalog.reread(subject, course)
        present = await self._catalog.source_availability(subject)
        rows = {(m.source, m.relative_path): m for m in after}
        hits: list[SearchHit] = []
        explain: list[HitExplain] | None = [] if q.explain else None
        for h in response.hits:
            row = rows.get((h.source, h.relative_path))
            if row is None:
                # Every hit must be citable to a material Core knows; one it does not is the
                # RAG service out of step with subject.db, never evidence.
                log.warning("search in %s returned a passage of an unknown file", subject)
                continue
            # A scan may have been recorded while the search ran.
            if not row.searchable or h.sha256 != row.sha256:
                continue
            if explain is not None:
                if h.explain is None:
                    raise RagFailed("the RAG service omitted explain details")
                explain.append(
                    HitExplain(
                        channels=h.explain.channels,
                        fused_score=h.explain.fused_score,
                        fused_rank=h.explain.fused_rank,
                        other_methods=h.explain.other_methods,
                        rerank_score=h.explain.rerank_score,
                    )
                )
            hits.append(
                SearchHit(
                    uri=citation_uri(subject, h.source, h.relative_path, h.page),
                    handle=h.handle,
                    source=h.source,
                    relative_path=h.relative_path,
                    page=h.page,
                    heading_path=h.heading_path,
                    text=h.text,
                    score=h.score,
                    available=present.get(h.source, False),
                )
            )
        left_out = coverage(after, before)
        return SearchResult(
            subject=subject,
            query=q.query,
            hits=hits,
            explain=explain,
            waiting=left_out.waiting,
            failed=left_out.failed,
            settings=response.settings,
        )


@query
@dataclass(frozen=True)
class GetPage(Query[PageResult]):
    uri: str


class GetPageHandler:
    def __init__(self, catalog: MaterialCatalog, rag: RagSearcher) -> None:
        self._catalog = catalog
        self._rag = rag

    async def handle(self, q: GetPage) -> PageResult:
        c = parse_citation_uri(q.uri)
        if not self._catalog.exists(c.subject):
            raise SubjectNotFound(c.subject)
        course = await self._catalog.course(c.subject)
        row = _readable(c, course.materials)
        async with index_kept(self._catalog, c.subject, course):
            response = await self._rag.page(
                RagPageRequest(
                    subject=c.subject,
                    representation=course.index,
                    source=c.source,
                    relative_path=c.relative_path,
                    page=c.page,
                )
            )
        # Again, also for an empty reply: an empty list means "past the end".
        now = _readable(c, await self._catalog.reread(c.subject, course))
        if now.sha256 != row.sha256 or any(ch.sha256 != row.sha256 for ch in response.chunks):
            raise NotSearchable(
                c.source, c.relative_path, unread_cause(c.subject, None, True, None)
            )
        present = await self._catalog.source_availability(c.subject)
        chunks = [
            PageChunk(
                uri=citation_uri(c.subject, c.source, c.relative_path, ch.page),
                handle=ch.handle,
                page=ch.page,
                heading_path=ch.heading_path,
                text=ch.text,
                available=present.get(c.source, False),
            )
            for ch in response.chunks
        ]
        return PageResult(
            uri=citation_uri(c.subject, c.source, c.relative_path, c.page),
            chunks=chunks,
        )


def _readable(c: Citation, materials: list[Material]) -> Material:
    """The cited file's row, if its text can be read now."""
    row = next(
        (m for m in materials if (m.source, m.relative_path) == (c.source, c.relative_path)),
        None,
    )
    if row is None or not row.available:
        raise UnknownMaterial(c.subject, c.source, c.relative_path)
    if not row.searchable:
        cause = unread_cause(c.subject, row.status, row.changed, row.error)
        raise NotSearchable(c.source, c.relative_path, cause)
    return row


@query
@dataclass(frozen=True)
class GetHeadings(Query[HeadingList]):
    """`path` is a source, or a folder or file in it, written as in the outline."""

    subject: str
    path: str


class GetHeadingsHandler:
    def __init__(self, catalog: MaterialCatalog, rag: RagSearcher) -> None:
        self._catalog = catalog
        self._rag = rag

    async def handle(self, q: GetHeadings) -> HeadingList:
        subject = SubjectName.parse(q.subject)
        if not self._catalog.exists(subject):
            raise SubjectNotFound(subject)
        source, separator, prefix = q.path.partition("/")

        def found(materials: list[Material]) -> dict[str, Material]:
            """The found files at or under the path; a path without one is unknown."""
            rows = {
                m.relative_path: m
                for m in materials
                if m.source == source
                and m.available
                and (
                    not separator
                    or m.relative_path == prefix
                    or m.relative_path.startswith(f"{prefix}/")
                )
            }
            if not rows:
                raise UnknownPath(subject, q.path)
            return rows

        course = await self._catalog.course(subject)
        rows = found(course.materials)
        response = RagHeadingsResponse(files=[])
        # With nothing to list there may be no index to ask.
        if any(m.searchable for m in rows.values()):
            async with index_kept(self._catalog, subject, course):
                response = await self._rag.headings(
                    RagHeadingsRequest(
                        subject=subject,
                        representation=course.index,
                        source=source,
                        prefix=prefix if separator else None,
                    )
                )
            rows = found(await self._catalog.reread(subject, course))
        files: list[FileHeadings] = []
        omitted: list[str] = []
        used = 0
        for file in sorted(response.files, key=lambda f: f.relative_path):
            row = rows.get(file.relative_path)
            if row is None or not row.searchable or file.sha256 != row.sha256:
                continue
            entry = FileHeadings(
                path=f"{source}/{file.relative_path}",
                headings=[
                    PageHeading(page=h.page, heading_path=h.heading_path) for h in file.headings
                ],
            )
            used += len(entry.model_dump_json()) + 1
            # `used` only grows, so every file after the first that does not fit is left out too.
            if files and used > HEADINGS_BUDGET:
                omitted.append(entry.path)
            else:
                files.append(entry)
        named = {f.path for f in files} | set(omitted)
        missing = [name for path in sorted(rows) if (name := f"{source}/{path}") not in named]
        # `omitted` fills the path budget first; the first name that doesn't fit ends both lists.
        paths_used = 0
        fits = True
        kept: list[list[str]] = []
        for names in (omitted, missing):
            keep: list[str] = []
            for name in names if fits else ():
                paths_used += len(json.dumps(name)) + 1
                if paths_used > PATHS_BUDGET:
                    fits = False
                    break
                keep.append(name)
            kept.append(keep)
        return HeadingList(
            files=files,
            omitted=kept[0],
            not_indexed=kept[1],
            truncated=len(kept[0]) < len(omitted) or len(kept[1]) < len(missing),
        )
