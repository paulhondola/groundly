from typing import Protocol

from groundly_contracts.rag import RagIndexRequest, RagIndexResponse


class RagIndexer(Protocol):
    async def index(self, request: RagIndexRequest) -> RagIndexResponse: ...
