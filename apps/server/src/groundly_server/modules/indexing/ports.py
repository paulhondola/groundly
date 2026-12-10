from collections.abc import AsyncGenerator
from typing import Protocol

from groundly_contracts.rag import RagFileOutcome, RagIndexDone, RagIndexRequest


class RagIndexer(Protocol):
    def index(
        self, request: RagIndexRequest
    ) -> AsyncGenerator[RagFileOutcome | RagIndexDone, None]:
        """One outcome per processed file as it commits, then exactly one done line."""
        ...

    async def cancel(self, operation: str) -> None: ...
