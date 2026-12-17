from typing import Protocol

from groundly_contracts.rag import (
    RagHeadingsRequest,
    RagHeadingsResponse,
    RagPageRequest,
    RagPageResponse,
    RagSearchRequest,
    RagSearchResponse,
)

from groundly_server.modules.subjects import Material


class UnknownMaterial(LookupError):
    def __init__(self, subject: str, source: str, relative_path: str) -> None:
        super().__init__(f"{subject} has no material {source}/{relative_path}")


class MaterialCatalog(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def materials(self, subject: str) -> list[Material]: ...

    async def source_availability(self, subject: str) -> dict[str, bool]: ...


class RagSearcher(Protocol):
    async def search(self, request: RagSearchRequest) -> RagSearchResponse: ...

    async def page(self, request: RagPageRequest) -> RagPageResponse: ...

    async def headings(self, request: RagHeadingsRequest) -> RagHeadingsResponse: ...
