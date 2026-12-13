"""Search a subject's evidence, and report service status."""

import logging
from dataclasses import dataclass

from groundly_contracts.api import SearchHit, SearchResult, Status
from groundly_contracts.rag import RagSearchRequest
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Query, query

from groundly_server.modules.retrieval.domain import citation_uri
from groundly_server.modules.retrieval.ports import MaterialCatalog, RagSearcher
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


class SearchHandler:
    def __init__(self, catalog: MaterialCatalog, rag: RagSearcher) -> None:
        self._catalog = catalog
        self._rag = rag

    async def handle(self, q: Search) -> SearchResult:
        subject = SubjectName.parse(q.subject)
        if not self._catalog.exists(subject):
            raise SubjectNotFound(subject)
        response = await self._rag.search(RagSearchRequest(subject=subject, query=q.query, k=q.k))
        present = await self._catalog.source_availability(subject)
        rows = {(m.source, m.relative_path): m for m in await self._catalog.materials(subject)}
        hits: list[SearchHit] = []
        for h in response.hits:
            row = rows.get((h.source, h.relative_path))
            if row is None:
                # Every hit must be citable to a material Core knows; one it does not is the
                # RAG service out of step with subject.db, never evidence.
                log.warning("search in %s returned a passage of an unknown file", subject)
                continue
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
        return SearchResult(subject=subject, query=q.query, hits=hits)
