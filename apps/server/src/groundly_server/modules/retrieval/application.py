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
from groundly_contracts.rag import RagHeadingsRequest, RagPageRequest, RagSearchRequest
from mediary.cqrs import Query, query

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.retrieval.domain import (
    HEADINGS_BUDGET,
    PATHS_BUDGET,
    UnknownPath,
    citation_uri,
    parse_citation_uri,
)
from groundly_server.modules.retrieval.ports import (
    MaterialCatalog,
    RagSearcher,
    UnknownMaterial,
)
from groundly_server.modules.subjects import SubjectName, SubjectNotFound

log = logging.getLogger(__name__)


@query
@dataclass(frozen=True)
class Search(Query[SearchResult]):
    subject: str
    query: str
    k: int = 8
    explain: bool = False
    rerank: bool = True


class SearchHandler:
    def __init__(self, catalog: MaterialCatalog, rag: RagSearcher) -> None:
        self._catalog = catalog
        self._rag = rag

    async def handle(self, q: Search) -> SearchResult:
        subject = SubjectName.parse(q.subject)
        if not self._catalog.exists(subject):
            raise SubjectNotFound(subject)
        response = await self._rag.search(
            RagSearchRequest(
                subject=subject, query=q.query, k=q.k, explain=q.explain, rerank=q.rerank
            )
        )
        present = await self._catalog.source_availability(subject)
        rows = {(m.source, m.relative_path): m for m in await self._catalog.materials(subject)}
        hits: list[SearchHit] = []
        explain: list[HitExplain] | None = [] if q.explain else None
        for h in response.hits:
            row = rows.get((h.source, h.relative_path))
            if row is None:
                # Every hit must be citable to a material Core knows; one it does not is the
                # RAG service out of step with subject.db, never evidence.
                log.warning("search in %s returned a passage of an unknown file", subject)
                continue
            if explain is not None:
                if h.explain is None:
                    raise RagFailed("the RAG service omitted explain details")
                explain.append(
                    HitExplain(
                        channels=h.explain.channels,
                        fused_score=h.explain.fused_score,
                        fused_rank=h.explain.fused_rank,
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
                    available=bool(row.available and present.get(h.source)),
                    stale=h.sha256 != row.sha256,
                )
            )
        return SearchResult(subject=subject, query=q.query, hits=hits, explain=explain)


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
        row = next(
            (
                m
                for m in await self._catalog.materials(c.subject)
                if (m.source, m.relative_path) == (c.source, c.relative_path)
            ),
            None,
        )
        if row is None:
            raise UnknownMaterial(c.subject, c.source, c.relative_path)
        response = await self._rag.page(
            RagPageRequest(
                subject=c.subject,
                source=c.source,
                relative_path=c.relative_path,
                page=c.page,
            )
        )
        present = await self._catalog.source_availability(c.subject)
        available = bool(row.available and present.get(c.source))
        chunks = [
            PageChunk(
                uri=citation_uri(c.subject, c.source, c.relative_path, ch.page),
                handle=ch.handle,
                page=ch.page,
                heading_path=ch.heading_path,
                text=ch.text,
                available=available,
                stale=ch.sha256 != row.sha256,
            )
            for ch in response.chunks
        ]
        return PageResult(
            uri=citation_uri(c.subject, c.source, c.relative_path, c.page),
            chunks=chunks,
        )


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
        sources = await self._catalog.source_availability(subject)
        rows = {
            m.relative_path: m for m in await self._catalog.materials(subject) if m.source == source
        }
        # Only a path the outline shows reaches the RAG service.
        if source not in sources or (
            separator and not any(p == prefix or p.startswith(f"{prefix}/") for p in rows)
        ):
            raise UnknownPath(subject, q.path)
        response = await self._rag.headings(
            RagHeadingsRequest(subject=subject, source=source, prefix=prefix if separator else None)
        )
        files: list[FileHeadings] = []
        omitted: list[str] = []
        used = 0
        for file in sorted(response.files, key=lambda f: f.relative_path):
            row = rows.get(file.relative_path)
            if row is None or not row.available:
                continue
            entry = FileHeadings(
                path=f"{source}/{file.relative_path}",
                stale=file.sha256 != row.sha256,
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
        indexed = {f.relative_path for f in response.files}
        missing = [
            f"{source}/{path}"
            for path, row in sorted(rows.items())
            if row.available
            and path not in indexed
            and (not separator or path == prefix or path.startswith(f"{prefix}/"))
        ]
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
