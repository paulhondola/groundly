"""In-memory stand-ins for Core's outbound ports."""

from collections.abc import Collection, Sequence
from dataclasses import replace
from pathlib import Path

from groundly_contracts.api import FileOutcome
from groundly_contracts.rag import DEFAULT_INDEX
from groundly_server.modules.jobs import FINISHED, Job
from groundly_server.modules.subjects import CourseFiles, CourseIndex, Material


class InMemorySubjectStore:
    """Outcomes are kept apart from rows, by index, as the real store keeps them. `indexes` names
    a subject's index, and `rows` holds each material as it reads in it."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[tuple[str, str], Material]] = {}
        self.indexes: dict[str, str] = {}
        self._outcomes: dict[tuple[str, str, str, str], Material] = {}

    def at(self, home: Path) -> "InMemorySubjectStore":
        return self

    def _index(self, subject: str) -> str:
        return self.indexes.get(subject, DEFAULT_INDEX)

    async def course(self, subject: str) -> CourseFiles:
        index = self._index(subject)
        return CourseFiles(index, await InMemorySubjectStore.materials(self, subject, index))

    async def course_index(self, subject: str) -> CourseIndex | None:
        name = self.indexes.get(subject)
        return None if name is None else CourseIndex(name, name, True)

    async def indexes(self, subject: str) -> list[tuple[CourseIndex, list[Material]]]:
        found = await InMemorySubjectStore.course_index(self, subject)
        if found is None:
            return []
        return [(found, await InMemorySubjectStore.materials(self, subject, found.name))]

    async def materials(self, subject: str, index: str) -> list[Material]:
        return sorted(
            (self._read(subject, index, m) for m in self.rows.get(subject, {}).values()),
            key=lambda m: (m.source, m.relative_path),
        )

    async def records(self, subject: str, index: str) -> bool:
        return self.indexes.get(subject) == index

    async def reread(self, subject: str, course: CourseFiles) -> list[Material]:
        return await InMemorySubjectStore.materials(self, subject, course.index)

    async def switch(self, subject: str, index: str) -> tuple[CourseIndex, list[Material]]:
        raise NotImplementedError

    async def begin_delete(self, subject: str, index: str) -> None:
        raise NotImplementedError

    async def finish_delete(self, subject: str, index: str) -> None:
        raise NotImplementedError

    async def drop_removed(self, subject: str, removed: Collection[tuple[str, str]]) -> None:
        gone = set(removed)
        for key, outcome in list(self._outcomes.items()):
            if (
                key[0] == subject
                and outcome.status == "indexed"
                and (outcome.source, outcome.relative_path) in gone
            ):
                del self._outcomes[key]
        for m in list(self.rows.get(subject, {}).values()):
            self._put(subject, m)

    async def save(self, subject: str, index: str, materials: list[Material]) -> None:
        for m in materials:
            if m.status is not None:
                self._outcomes[subject, index, m.source, m.relative_path] = replace(m)
            self._put(subject, m)

    async def record_import(
        self, subject: str, index: str, title: str, materials: list[Material]
    ) -> None:
        self.indexes[subject] = index
        await InMemorySubjectStore.save(self, subject, index, materials)

    async def record_scan(
        self,
        subject: str,
        index: str,
        title: str,
        materials: list[Material],
        held: Collection[tuple[str, str, str]],
    ) -> None:
        if any(m.available for m in materials):
            self.indexes[subject] = index
        await InMemorySubjectStore.save(self, subject, index, materials)
        for key, outcome in list(self._outcomes.items()):
            if (
                key[:2] == (subject, index)
                and outcome.status == "indexed"
                and (outcome.source, outcome.relative_path, outcome.sha256) not in held
            ):
                del self._outcomes[key]
        for m in list(self.rows.get(subject, {}).values()):
            self._put(subject, m)

    def _put(self, subject: str, m: Material) -> None:
        read = self._read(subject, self._index(subject), m)
        self.rows.setdefault(subject, {})[m.source, m.relative_path] = read

    def _read(self, subject: str, index: str, m: Material) -> Material:
        outcome = self._outcomes.get((subject, index, m.source, m.relative_path))
        current = outcome if outcome is not None and outcome.sha256 == m.sha256 else None
        return replace(
            m,
            status=current.status if current else None,
            pages=current.pages if current else None,
            chunks=current.chunks if current else 0,
            error=current.error if current else None,
            indexed_at=current.indexed_at if current else None,
            changed=outcome is not None and current is None,
        )


class RecordingRevalidator:
    """Notes each subject and index it was asked to recheck."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def revalidate(self, subject: str, index: str, cancel=None) -> None:
        self.calls.append((subject, index))


class InMemoryJobStore:
    """Hands out copies, as the SQL store does, so callers never share a Job by identity."""

    def __init__(self) -> None:
        self.jobs: dict[int, Job] = {}
        self.outcomes: dict[int, list[FileOutcome]] = {}

    async def add(self, job: Job) -> Job:
        job.id = len(self.jobs) + 1
        self.jobs[job.id] = replace(job)
        return job

    async def save(self, job: Job) -> None:
        assert job.id in self.jobs
        self.jobs[job.id] = replace(job)

    async def get(self, job_id: int) -> Job | None:
        job = self.jobs.get(job_id)
        return None if job is None else replace(job)

    async def recent(self, limit: int = 50) -> list[Job]:
        return [replace(j) for j in sorted(self.jobs.values(), key=lambda j: -(j.id or 0))][:limit]

    async def listed(self, limit: int) -> list[Job]:
        jobs = [j for j in await self.recent(len(self.jobs)) if j.kind != "backup"]
        last: dict[tuple, Job] = {}
        for job in sorted(jobs, key=lambda j: (j.finished_at or "", j.id or 0)):
            if job.state in ("succeeded", "failed", "interrupted"):
                sources = None if job.sources is None else tuple(job.sources)
                last[job.subject, job.kind, job.flow, sources] = job
        kept = {j.id for j in [*jobs[:limit], *last.values()]}
        return [j for j in jobs if j.id in kept or j.state not in FINISHED]

    async def backups(self, limit: int) -> list[Job]:
        jobs = [j for j in await self.recent(len(self.jobs)) if j.kind == "backup"]
        return [j for i, j in enumerate(jobs) if i < limit or j.state not in FINISHED]

    async def file_counts(self, job_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
        counts = {}
        for job_id in job_ids:
            if items := self.outcomes.get(job_id):
                statuses = [i.status for i in items]
                counts[job_id] = (statuses.count("indexed"), statuses.count("failed"))
        return counts

    async def since(self, created_at: str) -> list[Job]:
        return [j for j in await self.recent(len(self.jobs)) if j.created_at >= created_at]

    async def unfinished(self) -> list[Job]:
        return [replace(j) for j in self.jobs.values() if j.state not in FINISHED]

    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
        self.outcomes.setdefault(job_id, []).extend(outcomes)

    async def items(self, job_id: int) -> list[FileOutcome]:
        return list(self.outcomes.get(job_id, []))
