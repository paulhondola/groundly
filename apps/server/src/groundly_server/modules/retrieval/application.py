"""Search a subject's evidence, and report service status."""

from dataclasses import dataclass

from groundly_contracts.api import SearchHit, SearchResult, Status
from groundly_contracts.rag import RagSearchRequest
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Query, query

from groundly_server.modules.retrieval.domain import citation_uri
from groundly_server.modules.retrieval.ports import RagSearcher
from groundly_server.modules.subjects import (
    SubjectName,
    SubjectNotFound,
    SubjectRegistry,
    SubjectStore,
)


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
    def __init__(self, registry: SubjectRegistry, store: SubjectStore, rag: RagSearcher) -> None:
        self._registry = registry
        self._store = store
        self._rag = rag

    async def handle(self, q: Search) -> SearchResult:
        subject = SubjectName.parse(q.subject)
        if self._registry.manifest(subject) is None:
            raise SubjectNotFound(subject)
        response = await self._rag.search(RagSearchRequest(subject=subject, query=q.query, k=q.k))
        return SearchResult(
            subject=subject,
            query=q.query,
            hits=[
                SearchHit(
                    uri=citation_uri(subject, h.relative_path, h.page),
                    relative_path=h.relative_path,
                    page=h.page,
                    heading_path=h.heading_path,
                    text=h.text,
                    score=h.score,
                )
                for h in response.hits
            ],
        )
