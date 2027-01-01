import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

from groundly_contracts.api import FileOutcome
from groundly_contracts.rag import RagPreset

from groundly_server.modules.indexing import IndexRun
from groundly_server.modules.jobs.domain import Job, RunOutcome
from groundly_server.modules.subjects import CourseIndex, LinkResult, Manifest


class JobStore(Protocol):
    async def add(self, job: Job) -> Job:
        """Insert and return the job with its id."""
        ...

    async def save(self, job: Job) -> None: ...

    async def get(self, job_id: int) -> Job | None: ...

    async def recent(self, limit: int = 50) -> list[Job]:
        """Newest first."""
        ...

    async def listed(self, limit: int) -> list[Job]:
        """Newest first, each once, backups left out: the newest `limit` jobs, every unfinished job, and the job
        that finished last without being cancelled of each subject, kind, flow and set of
        sources."""
        ...

    async def backups(self, limit: int) -> list[Job]:
        """Newest first: the newest `limit` backups and every unfinished one. `listed` leaves
        backups out."""
        ...

    async def file_counts(self, job_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
        """Files read and failed by job id; a job without items is absent."""
        ...

    async def since(self, created_at: str) -> list[Job]:
        """Every job created at or after `created_at`, newest first."""
        ...

    async def unfinished(self) -> list[Job]:
        """Queued, running and cancelling jobs."""
        ...

    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
        """Append them in one transaction."""
        ...

    async def items(self, job_id: int) -> list[FileOutcome]:
        """In the order recorded."""
        ...


class IndexExecutor(Protocol):
    async def run(
        self,
        subject: str,
        index: str,
        sources: list[str] | None,
        on_outcome: Callable[[FileOutcome], Awaitable[None]] | None = None,
        cancel: asyncio.Event | None = None,
        mirror: Mapping[str, str] | None = None,
    ) -> IndexRun:
        """Index the subject's sources (all when None) into `index`, reporting each outcome as it is
        recorded; setting `cancel` stops it after the current file. `mirror` names the folder
        to copy into each of those copied sources first."""
        ...


class CopyCheck(Protocol):
    async def refuse_empty(self, folder: Path) -> None:
        """Raises CopyFailed when `folder` holds no file that could be copied."""
        ...


class ImportExecutor(Protocol):
    async def run(
        self,
        subject: str,
        path: str,
        replace: bool,
        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
        cancel: asyncio.Event,
        on_progress: Callable[[int, int], None],
        digest: str | None = None,
    ) -> bool:
        """With a `digest` the job restores the course folder at `path`, whose list must still
        have it. True when it stopped on the cancel. Raises JobFailed with the cause. `on_progress`
        takes the bytes extracted and in all, and is called from another thread."""
        ...


class BackupExecutor(Protocol):
    async def run(
        self,
        job_id: int,
        subject: str,
        folder: str,
        created_at: str,
        confirmed: str | None,
        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]],
        cancel: asyncio.Event,
        on_progress: Callable[[int, int], None],
    ) -> bool:
        """True when it stopped on the cancel. Raises JobFailed with the cause. It never waits
        for a course's admission without also watching `cancel`: `end_backups` is called while
        that admission is held."""
        ...


class RunExecutor(Protocol):
    async def run(self, job: Job, cancel: asyncio.Event) -> RunOutcome: ...

    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None:
        """A working run's gate writes and isolation."""
        ...


class JobEvents(Protocol):
    async def changed(self, job: Job) -> None:
        """Called after every saved change and all files recorded at once."""
        ...


class SubjectGate(Protocol):
    def exists(self, subject: str) -> bool: ...

    def other_case(self, subject: str) -> str | None: ...

    def manifest(self, subject: str) -> Manifest | None: ...

    async def course_index(self, subject: str) -> CourseIndex | None:
        """The subject's active index, else its recorded one; None for a subject that isn't
        listed. Creates no file."""
        ...

    def link(
        self, subject: str, folder: Path, name: str | None, copy: bool = False
    ) -> LinkResult: ...


class PresetList(Protocol):
    async def presets(self) -> list[RagPreset]:
        """The presets that are offered."""
        ...
