"""The index lane: one FIFO of index and import jobs, at most one running job, and at most one
queued job per subject, which later index requests for that subject join. An import runs alone
for its subject. Jobs never restart on their own."""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from groundly_contracts.api import FileOutcome
from groundly_telemetry import traced
from mediary.cqrs import Command, Query, command, query
from opentelemetry import trace

from groundly_server.infra.workers import RagFailed, RagUnavailable
from groundly_server.modules.indexing import CopyFailed, UnknownSource
from groundly_server.modules.jobs.domain import (
    CORE_EXITED,
    SERVER_STOPPED,
    CoreStopping,
    Job,
    JobFailed,
    JobNotFound,
    NotRetryable,
    ReplaceRetryRefused,
    RetryRefused,
    StaleCopyRetry,
    merge_sources,
)
from groundly_server.modules.jobs.ports import (
    ImportExecutor,
    IndexExecutor,
    JobStore,
    SubjectGate,
)
from groundly_server.modules.subjects import (
    CopyFromElsewhere,
    InvalidSourceName,
    InvalidSubjectName,
    Manifest,
    SourceName,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectBusy,
    SubjectExists,
    SubjectName,
    SubjectNotFound,
    own_spelling,
)

log = logging.getLogger(__name__)

# Failures whose message already names the cause for the student.
_NAMED_FAILURES = (
    InvalidSubjectName,
    InvalidSourceName,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectNotFound,
    UnknownSource,
    CopyFailed,
    RagFailed,
    RagUnavailable,
    JobFailed,
)
# shutdown() waits this long for the worker to unwind; a file in flight never delays a stop.
_UNWIND_SECONDS = 0.5
# A job whose start could not be recorded is taken up again after this pause.
_START_RETRY_SECONDS = 2.0


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _record_enqueue(job_id: int, retry_of: int | None) -> None:
    span = trace.get_current_span()
    if span.is_recording():
        span.set_attribute("groundly.job_id", job_id)
        if retry_of is not None:
            span.set_attribute("groundly.retry_of", retry_of)


class JobRunner:
    """Every queue mutation runs under one lock, so a request can never merge into a job the
    worker is taking. The runner is the only writer of jobs.db, which lets it keep the queued
    job of each subject in memory."""

    def __init__(
        self,
        store: JobStore,
        executor: IndexExecutor,
        importer: ImportExecutor | None = None,
        now: Callable[[], str] = _utc_now,
    ) -> None:
        self._store = store
        self._executor = executor
        self._importer = importer
        self._now = now
        self._lock = asyncio.Lock()
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        # Both keyed by the subject's name casefolded: a disk that ignores case holds apd and APD
        # in one folder. refuse_busy keeps one spelling at a time under a key.
        self._queued: dict[str, tuple[str, int]] = {}  # -> its queued job: subject, id
        self._links: dict[int, trace.SpanContext] = {}  # queued job id -> request span
        self._current: Job | None = None
        self._cancel = asyncio.Event()
        self._stopped = False
        self._worker: asyncio.Task[None] | None = None
        self._admissions: dict[str, asyncio.Lock] = {}

    async def start(self) -> None:
        """Jobs a previous Core left unfinished are recorded interrupted, never resumed."""
        now = self._now()
        for job in await self._store.unfinished():
            job.interrupt(now, CORE_EXITED)
            await self._store.save(job)
        self._worker = asyncio.create_task(self._work())

    def admission(self, subject: str) -> asyncio.Lock:
        """Held while a job for the subject is admitted and while the subject is removed."""
        # ponytail: one small lock per subject name ever seen, kept for the process's life
        return self._admissions.setdefault(subject.casefold(), asyncio.Lock())

    async def enqueue_index(
        self,
        subject: str,
        sources: list[str] | None,
        retry_of: int | None = None,
        mirror: Mapping[str, str] | None = None,
    ) -> Job:
        subject = SubjectName.parse(subject)
        sources = None if sources is None else [SourceName.parse(s) for s in sources]
        params = {"mirror": dict(mirror)} if mirror else None
        async with self._lock:
            return await self._enqueue("index", subject, sources, params, retry_of)

    async def enqueue_import(
        self, subject: str, path: str, replace: bool, retry_of: int | None = None
    ) -> Job:
        """The caller holds the subject's admission, as for an index request."""
        subject = SubjectName.parse(subject)
        params = {"path": path, "replace": replace}
        async with self._lock:
            return await self._enqueue("import", subject, None, params, retry_of)

    async def refuse_busy(self, subject: str, kind: str) -> None:
        """An import runs alone: it is refused beside any job of its subject, and any job
        beside it. So is every request under another spelling of a busy subject's name."""
        active = self.active(subject)
        if active is not None and (
            kind == "import"
            or active[0] != subject
            or (await self._get(active[1])).kind == "import"
        ):
            raise SubjectBusy(*active)

    async def _enqueue(
        self,
        kind: Literal["index", "import"],
        subject: str,
        sources: list[str] | None,
        params: dict[str, Any] | None,
        retry_of: int | None,
    ) -> Job:
        """Refused once shutdown began: the worker is gone, so the job would never run."""
        if self._stopped:
            raise CoreStopping()
        await self.refuse_busy(subject, kind)
        queued = self._queued.get(subject.casefold())
        if queued is not None:  # an index job of this subject: anything else is refused above
            queued_id = queued[1]
            job = await self._get(queued_id)
            job.sources = merge_sources(job.sources, sources)
            if params is not None:
                old = (job.params or {}).get("mirror", {})
                job.params = {"mirror": {**old, **params["mirror"]}}
            await self._store.save(job)
            _record_enqueue(queued_id, retry_of)
            return job
        job = await self._store.add(
            Job(kind, subject, sources, created_at=self._now(), retry_of=retry_of, params=params)
        )
        assert job.id is not None
        self._queued[subject.casefold()] = subject, job.id
        _record_enqueue(job.id, retry_of)
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            self._links[job.id] = ctx
        self._queue.put_nowait(job.id)
        return job

    async def cancel(self, job_id: int) -> Job:
        """A queued job is cancelled at once; a running one is asked to stop after its current
        file. Cancelling a cancelling or finished job changes nothing."""
        async with self._lock:
            current = self._current
            if current is not None and current.id == job_id:
                job = current  # the worker's own copy, so its finish sees the cancel
            else:
                job = await self._get(job_id)
            before = job.state
            stop = job.request_cancel(self._now())
            if job.state != before:
                if before == "queued":
                    self._queued.pop(job.subject.casefold(), None)
                    self._links.pop(job_id, None)
                await self._store.save(job)
            if stop:
                self._cancel.set()
            return job

    async def retryable(self, job_id: int) -> Job:
        """The job, when it may be retried now."""
        job = await self._get(job_id)
        if job.state not in ("failed", "interrupted", "cancelled"):
            raise NotRetryable(job_id, job.state)
        await self.refuse_busy(job.subject, job.kind)
        return job

    async def retry(self, job_id: int) -> Job:
        """A new job linked to the old one, of its kind and with its parameters."""
        async with self._lock:
            job = await self.retryable(job_id)
            queued = self._queued.get(job.subject.casefold())
            if queued is not None:
                waiting = await self._get(queued[1])
                covered = _mirror(job).items() <= _mirror(waiting).items()
                raise RetryRefused(job_id, queued[1], job.subject, covered)
            return await self._enqueue(job.kind, job.subject, job.sources, job.params, job_id)

    async def jobs_since(self, since: str) -> list[Job]:
        """The jobs created since then, newest first."""
        return await self._store.since(since)

    def active(self, subject: str) -> tuple[str, int, str] | None:
        """The subject's running (or cancelling) job, else its queued one, as the job names the
        subject, its id and its state. Case is ignored. The worker's job is already finished
        during its final save, and is then not reported."""
        key = subject.casefold()
        current = self._current
        if (
            current is not None
            and current.subject.casefold() == key
            and current.id is not None
            and current.state in ("running", "cancelling")
        ):
            return current.subject, current.id, current.state
        queued = self._queued.get(key)
        return None if queued is None else (*queued, "queued")

    def running(self) -> tuple[int, str] | None:
        """The running or cancelling job as (id, subject), or None."""
        current = self._current
        if (
            current is not None
            and current.id is not None
            and current.state in ("running", "cancelling")
        ):
            return current.id, current.subject
        return None

    def queued(self) -> int:
        """Number of queued jobs waiting to run."""
        return len(self._queued)

    async def shutdown(self, reason: str = SERVER_STOPPED) -> None:
        """Records every unfinished job interrupted, then stops the worker without waiting for
        the file in flight; files committed so far stay."""
        try:
            async with self._lock:
                self._stopped = True
                self._links.clear()
                now = self._now()
                for job in await self._store.unfinished():
                    job.interrupt(now, reason)
                    await self._store.save(job)
        finally:
            if self._worker is not None:
                self._worker.cancel()
                await asyncio.wait([self._worker], timeout=_UNWIND_SECONDS)
                if not self._worker.done():
                    log.warning("the job worker is still unwinding after shutdown")

    async def _get(self, job_id: int) -> Job:
        job = await self._store.get(job_id)
        if job is None:
            raise JobNotFound(job_id)
        return job

    def _requeue(self, job_id: int) -> None:
        if not self._stopped:
            self._queue.put_nowait(job_id)

    async def _work(self) -> None:
        while not self._stopped:
            job_id = await self._queue.get()
            try:
                await self._run(job_id)
            except Exception:
                log.exception("job %s: could not record its state", job_id)

    async def _run(self, job_id: int) -> None:
        async with self._lock:
            try:
                job = await self._store.get(job_id)
            except Exception:
                log.exception("job %s: could not read it; it stays queued", job_id)
                asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, self._requeue, job_id)
                return
            if self._stopped or job is None or job.state != "queued":
                self._links.pop(job_id, None)
                return  # cancelled while it waited
            subject = job.subject

        async with self.admission(subject), self._lock:
            try:
                job = await self._store.get(job_id)
            except Exception:
                log.exception("job %s: could not read it; it stays queued", job_id)
                asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, self._requeue, job_id)
                return
            if self._stopped or job is None or job.state != "queued":
                self._links.pop(job_id, None)
                return  # cancelled while it waited for admission
            # The job becomes the current one before it leaves the queue, so active() sees it
            # as queued or running throughout, the save included.
            job.start(self._now())
            self._current, self._cancel = job, asyncio.Event()
            try:
                await self._store.save(job)
            except Exception:
                # jobs.db still says queued, so the job stays the subject's queued job and goes
                # back on the queue after a pause: memory never disagrees with jobs.db, and a
                # store that stays down keeps failing requests by name instead of hiding a job.
                self._current = None
                log.exception("job %s: could not record its start; it stays queued", job_id)
                asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, self._requeue, job_id)
                return
            except BaseException:
                self._current = None
                raise
            if self._queued.get(job.subject.casefold()) == (job.subject, job_id):
                del self._queued[job.subject.casefold()]
            link = self._links.pop(job_id, None)

        async def record(outcome: FileOutcome) -> None:
            await self._store.add_item(job_id, outcome, self._now())

        links = (link,) if link is not None else ()
        with traced(
            "job",
            links=links,
            root=True,
            job_id=job.id,
            subject=job.subject,
            retry_of=job.retry_of,
        ) as span:
            error: str | None = None
            stopped = False
            unavailable: list[str] = []
            cache_warnings: list[str] = []
            try:
                try:
                    params = job.params or {}
                    if job.kind == "import":
                        if self._importer is None:
                            raise JobFailed("import is not available")
                        stopped = await self._importer.run(
                            job.subject, params["path"], params["replace"], record, self._cancel
                        )
                    else:
                        run = await self._executor.run(
                            job.subject,
                            job.sources,
                            record,
                            self._cancel,
                            mirror=params.get("mirror"),
                        )
                        stopped = run.stopped_on_cancel
                        unavailable = run.result.unavailable_sources
                        cache_warnings = list(run.cache_warnings)
                except _NAMED_FAILURES as exc:
                    error = str(exc)
                except asyncio.CancelledError:
                    if self._stopped:
                        span.set_attribute("groundly.outcome", "interrupted")
                    raise
                except Exception as exc:
                    log.exception("job %s failed unexpectedly", job_id)
                    error = f"unexpected error: {exc}"

                async with self._lock:
                    if self._stopped:
                        span.set_attribute("groundly.outcome", "interrupted")
                        return  # shutdown already recorded it interrupted
                    if error is None:
                        job.finish(
                            self._now(),
                            stopped_on_cancel=stopped,
                            unavailable_sources=unavailable,
                            cache_warnings=cache_warnings,
                        )
                    else:
                        job.fail(self._now(), error)
                    await self._store.save(job)
                    span.set_attribute("groundly.outcome", job.state)
            finally:
                self._current = None


@dataclass(frozen=True)
class Enqueued:
    """The queued job, and the source this request linked when it linked a new one."""

    job: Job
    linked: str | None


@command
@dataclass(frozen=True)
class EnqueueIndex(Command[Enqueued]):
    """Queue indexing of the named sources of a subject, or all of them when `sources` is None;
    joins the subject's queued job when it has one. With `folder`, link it first (creating the
    subject when it is new) and index that source only; with `copy`, the folder is copied into
    the subject by the job instead of linked."""

    subject: str
    sources: tuple[str, ...] | None = None
    folder: str | None = None
    name: str | None = None
    copy: bool = False


@command
@dataclass(frozen=True)
class CancelJob(Command[Job]):
    job_id: int


@command
@dataclass(frozen=True)
class RetryJob(Command[Job]):
    job_id: int


@query
@dataclass(frozen=True)
class ListJobs(Query[list[Job]]):
    """Newest first."""

    limit: int = 50


@query
@dataclass(frozen=True)
class GetJob(Query[tuple[Job, list[FileOutcome]]]):
    """A job with its per-file outcomes in the order recorded."""

    job_id: int


class EnqueueIndexHandler:
    def __init__(self, runner: JobRunner, subjects: SubjectGate) -> None:
        self._runner = runner
        self._subjects = subjects

    async def handle(self, cmd: EnqueueIndex) -> Enqueued:
        """Link and queue under the subject's admission, so a removal never lands between them.
        An unknown subject is refused here, before any job exists."""
        subject = SubjectName.parse(cmd.subject)
        async with self._runner.admission(subject):
            # Before the link and the existence check: a refused request writes nothing, and a
            # subject being imported for the first time does not exist yet.
            await self._runner.refuse_busy(subject, "index")
            if cmd.folder is not None:
                folder = Path(cmd.folder)
                link = await asyncio.to_thread(
                    self._subjects.link, subject, folder, cmd.name, cmd.copy
                )
                mirror = None
                if cmd.copy:
                    # A copy found by the folder's own name may be of another folder.
                    if cmd.name is None and not link.created:
                        await self._refuse_other_origin(subject, link.source, folder)
                    mirror = {link.source: str(await asyncio.to_thread(folder.resolve))}
                job = await self._runner.enqueue_index(subject, [link.source], mirror=mirror)
                return Enqueued(job, link.source if link.created else None)
            if not await asyncio.to_thread(self._subjects.exists, subject):
                raise SubjectNotFound(subject)
            sources = None if cmd.sources is None else list(cmd.sources)
            return Enqueued(await self._runner.enqueue_index(subject, sources), None)

    async def _refuse_other_origin(self, subject: str, source: str, folder: Path) -> None:
        """Refuse unless every folder the copy may hold is this one. A link of an existing copy
        writes nothing, so neither does this. Jobs older than the subject belong to one that
        was removed or replaced."""
        manifest = await asyncio.to_thread(self._subjects.manifest, subject)
        assert manifest is not None  # its source was just found
        jobs = await self._runner.jobs_since(manifest.created_at)
        jobs = await asyncio.to_thread(_jobs_of, self._subjects, subject, manifest, jobs)
        seen = _mirrored_from(jobs, source)
        if not seen or not await asyncio.to_thread(_all_same_folder, folder, seen):
            raise CopyFromElsewhere(subject, source)


def _mirror(job: Job) -> dict[str, str]:
    """The folders the job was to mirror, by source."""
    return (job.params or {}).get("mirror", {})


def _jobs_of(subjects: SubjectGate, subject: str, manifest: Manifest, jobs: list[Job]) -> list[Job]:
    """The jobs of this subject, under any spelling that finds its folder: a disk that ignores
    case finds the same one, another holds a different subject there. Blocking."""
    name = own_spelling(subject, manifest.name)
    spellings = {j.subject for j in jobs if j.subject.casefold() == name.casefold()}
    own = {s for s in spellings if (m := subjects.manifest(s)) and own_spelling(s, m.name) == name}
    return [j for j in jobs if j.subject in own]


def _mirrored_from(jobs: list[Job], source: str) -> list[str]:
    """The folders jobs were to mirror into this copy, newest first, down to and including
    the last job that succeeded: the copy may hold any of them, since a job that failed or
    was stopped may have swapped its folder in first. Empty when there is no record."""
    folders: list[str] = []
    for job in jobs:
        if (folder := _mirror(job).get(source)) is None:
            continue
        folders.append(folder)
        if job.state == "succeeded":
            break
    return folders


def _all_same_folder(folder: Path, others: list[str]) -> bool:
    try:
        return all(os.path.samefile(folder, other) for other in others)
    except OSError:  # a folder that is gone is not this one
        return False


class CancelJobHandler:
    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    async def handle(self, cmd: CancelJob) -> Job:
        return await self._runner.cancel(cmd.job_id)


class RetryJobHandler:
    def __init__(self, runner: JobRunner, store: JobStore, subjects: SubjectGate) -> None:
        self._runner = runner
        self._store = store
        self._subjects = subjects

    async def _refuse_stale_copy(self, job: Job) -> None:
        """Refuse a mirror the copy has moved past: the subject was made or replaced after the
        job, or a later job asked for another folder, which it may have swapped in."""
        manifest = await asyncio.to_thread(self._subjects.manifest, job.subject)
        assert manifest is not None and job.id is not None  # it exists and was stored
        if job.created_at < manifest.created_at:
            raise StaleCopyRetry(job.id, job.subject, next(iter(_mirror(job))))
        jobs = await self._runner.jobs_since(job.created_at)
        jobs = await asyncio.to_thread(_jobs_of, self._subjects, job.subject, manifest, jobs)
        for source, folder in _mirror(job).items():
            asked = [
                other
                for j in jobs
                if (j.id or 0) > job.id and (other := _mirror(j).get(source, folder)) != folder
            ]
            if asked and not await asyncio.to_thread(_all_same_folder, Path(folder), asked):
                raise StaleCopyRetry(job.id, job.subject, source)

    async def handle(self, cmd: RetryJob) -> Job:
        """An index job is refused for a subject removed since or a copy that moved past it,
        an import for a subject that exists, as a replace must ask first; admitted like any
        new job."""
        job = await self._store.get(cmd.job_id)
        if job is None:
            raise JobNotFound(cmd.job_id)
        async with self._runner.admission(job.subject):
            job = await self._runner.retryable(cmd.job_id)
            exists = await asyncio.to_thread(self._subjects.exists, job.subject)
            if job.kind == "index" and not exists:
                raise SubjectNotFound(job.subject)
            if job.kind == "index" and _mirror(job):
                await self._refuse_stale_copy(job)
            if job.kind == "import" and exists:
                manifest = await asyncio.to_thread(self._subjects.manifest, job.subject)
                assert manifest is not None  # it exists
                name = own_spelling(job.subject, manifest.name)
                if (job.params or {}).get("replace"):
                    raise ReplaceRetryRefused(cmd.job_id, name)
                raise SubjectExists(name, job.subject)
            return await self._runner.retry(cmd.job_id)


class ListJobsHandler:
    def __init__(self, store: JobStore) -> None:
        self._store = store

    async def handle(self, q: ListJobs) -> list[Job]:
        return await self._store.recent(q.limit)


class GetJobHandler:
    def __init__(self, store: JobStore) -> None:
        self._store = store

    async def handle(self, q: GetJob) -> tuple[Job, list[FileOutcome]]:
        job = await self._store.get(q.job_id)
        if job is None:
            raise JobNotFound(q.job_id)
        return job, await self._store.items(q.job_id)
