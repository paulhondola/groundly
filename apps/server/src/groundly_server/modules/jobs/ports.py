import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol

from groundly_contracts.api import FileOutcome

from groundly_server.modules.indexing import IndexRun
from groundly_server.modules.jobs.domain import Job, RunOutcome
from groundly_server.modules.subjects import LinkResult


class JobStore(Protocol):
    async def add(self, job: Job) -> Job:
        """Insert and return the job with its id."""
        ...

    async def save(self, job: Job) -> None: ...

    async def get(self, job_id: int) -> Job | None: ...

    async def recent(self, limit: int = 50) -> list[Job]:
        """Newest first."""
        ...

    async def unfinished(self) -> list[Job]:
        """Queued, running and cancelling jobs."""
        ...

    async def add_item(self, job_id: int, outcome: FileOutcome, at: str) -> None: ...

    async def items(self, job_id: int) -> list[FileOutcome]:
        """In the order recorded."""
        ...


class IndexExecutor(Protocol):
    async def run(
        self,
        subject: str,
        sources: list[str] | None,
        on_outcome: Callable[[FileOutcome], Awaitable[None]] | None = None,
        cancel: asyncio.Event | None = None,
    ) -> IndexRun:
        """Index the subject's sources (all when None), reporting each outcome as it is
        recorded; setting `cancel` stops it after the current file."""
        ...


class RunExecutor(Protocol):
    async def run(self, job: Job, cancel: asyncio.Event) -> RunOutcome: ...

    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None:
        """A working run's gate writes and isolation."""
        ...


class JobEvents(Protocol):
    async def changed(self, job: Job) -> None:
        """Called after every saved change and every recorded file."""
        ...


class SubjectGate(Protocol):
    def exists(self, subject: str) -> bool: ...

    def link(self, subject: str, folder: Path, name: str | None) -> LinkResult: ...
