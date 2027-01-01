import asyncio
from collections.abc import AsyncGenerator, Collection
from pathlib import Path
from typing import Protocol

from groundly_contracts.api import CacheWarning
from groundly_contracts.rag import (
    RagFileOutcome,
    RagIndexDone,
    RagIndexedFile,
    RagIndexedResponse,
    RagIndexRequest,
    RelativeFile,
)

from groundly_server.modules.subjects import Material, Source


class SourceCatalog(Protocol):
    def exists(self, subject: str) -> bool: ...

    def sources(self, subject: str) -> list[Source]: ...

    async def records(self, subject: str, index: str) -> bool: ...

    async def drop_removed(self, subject: str, removed: Collection[tuple[str, str]]) -> None: ...

    async def materials(self, subject: str, index: str) -> list[Material]: ...

    async def save(self, subject: str, index: str, materials: list[Material]) -> None: ...

    async def record_scan(
        self,
        subject: str,
        index: str,
        title: str,
        materials: list[Material],
        held: Collection[tuple[str, str, str]],
    ) -> None:
        """One transaction: `save`, delete every `indexed` outcome of `index`, of any source,
        whose (source, relative path, the outcome's own sha256) isn't in `held`, and record
        `index` under `title` when the scan found a file."""
        ...

    def transfer(self, prefix: str) -> Path:
        """A new empty private folder to stage into."""
        ...

    async def place_copy(self, subject: str, source: str, staged: Path) -> None:
        """Swap `staged` in as the source's copy, or raise and leave the copy as it was. It owns
        `staged` from the call on, and returns or raises only once the swap is over."""
        ...


class EvidenceRevalidator(Protocol):
    async def revalidate(
        self, subject: str, index: str, cancel: asyncio.Event | None = None
    ) -> None:
        """Look up each stored citation without a handle that counts in `index`. Once `cancel`
        is set, the first lookup that runs out of time ends it and is raised."""
        ...


class RagIndexer(Protocol):
    async def prepare(self) -> None:
        """Ensure indexing models are installed before sending files."""
        ...

    def index(
        self, request: RagIndexRequest, accepted: asyncio.Event | None = None
    ) -> AsyncGenerator[RagFileOutcome | RagIndexDone, None]:
        """One outcome per processed file as it commits, then exactly one done line. `accepted`
        is set once the service has registered the operation, so a cancel can reach it."""
        ...

    async def cancel(self, operation: str) -> None: ...

    async def silent(self) -> bool:
        """Whether RAG is running and leaves its health route unanswered. Starts nothing, and
        doesn't keep RAG awake."""
        ...

    async def stop_now(self) -> bool:
        """Stop RAG although it is working, and return once its process has ended. False when it
        is still starting, which is left alone."""
        ...

    async def indexed(self, subject: str, index: str) -> RagIndexedResponse:
        """Each file that index of the subject holds, with its revision; none when it has no
        usable index, or one built with other settings than its preset now has."""
        ...

    async def prune_cache(
        self, subject: str, current: list[RagIndexedFile], removed: list[RelativeFile]
    ) -> list[CacheWarning]:
        """Delete the passages of the `removed` files of `subject`, then prune their cached
        extractions and obsolete revisions. What fails comes back as a warning."""
        ...
