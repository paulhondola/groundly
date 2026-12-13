"""Search a subject's evidence, and report service status."""

import logging
from dataclasses import dataclass

from groundly_contracts.api import (
    HitExplain,
    PageChunk,
    PageResult,
    SearchHit,
    SearchResult,
    Status,
)
from groundly_contracts.rag import RagPageRequest, RagSearchRequest
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Query, query

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.retrieval.domain import citation_uri, parse_citation_uri
from groundly_server.modules.retrieval.ports import (
    MaterialCatalog,
    RagSearcher,
    UnknownMaterial,
)
from groundly_server.modules.subjects import SubjectName, SubjectNotFound

log = logging.getLogger(__name__)


@query
@dataclass(frozen=True)
class GetStatus(Query[Status]):
    pass


class GetStatusHandler:
    def __init__(self, rag: RagSearcher) -> None:
        self._rag = rag

    async def handle(self, _query: GetStatus) -> Status:
        return Status(version=VERSION, rag="ready" if await self._rag.health() else "down")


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
