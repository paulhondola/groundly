from typing import Protocol

from groundly_contracts.rag import RagSearchRequest, RagSearchResponse

from groundly_server.modules.subjects import Material


class MaterialCatalog(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def materials(self, subject: str) -> list[Material]: ...

    async def source_availability(self, subject: str) -> dict[str, bool]: ...


class RagSearcher(Protocol):
    async def search(self, request: RagSearchRequest) -> RagSearchResponse: ...

    async def health(self) -> bool: ...
