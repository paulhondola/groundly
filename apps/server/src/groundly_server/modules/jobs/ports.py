from typing import Protocol

from groundly_contracts.api import FileOutcome

from groundly_server.modules.jobs.domain import Job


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
