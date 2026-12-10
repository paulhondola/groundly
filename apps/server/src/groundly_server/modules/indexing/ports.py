import asyncio
from collections.abc import AsyncGenerator
from typing import Protocol

from groundly_contracts.rag import RagFileOutcome, RagIndexDone, RagIndexRequest


class RagIndexer(Protocol):
    def index(
        self, request: RagIndexRequest, accepted: asyncio.Event | None = None
    ) -> AsyncGenerator[RagFileOutcome | RagIndexDone, None]:
        """One outcome per processed file as it commits, then exactly one done line. `accepted`
        is set once the service has registered the operation, so a cancel can reach it."""
        ...

    async def cancel(self, operation: str) -> None: ...
