"""The indexing queue: one FIFO, at most one running job, and at most one queued job per subject,
which later requests for that subject join. Jobs never restart on their own."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.api import FileOutcome
from groundly_telemetry import traced
from mediary.cqrs import Command, Query, command, query
from opentelemetry import trace

from groundly_server.infra.workers import RagFailed, RagUnavailable
from groundly_server.modules.indexing import UnknownSource
from groundly_server.modules.jobs.domain import (
    CORE_EXITED,
    SERVER_STOPPED,
    CoreStopping,
    Job,
    JobNotFound,
    NotRetryable,
    RetryRefused,
    merge_sources,
)
from groundly_server.modules.jobs.ports import IndexExecutor, JobStore, SubjectGate
from groundly_server.modules.subjects import (
    InvalidSourceName,
    InvalidSubjectName,
    SourceName,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectName,
    SubjectNotFound,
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
    RagFailed,
    RagUnavailable,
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
        self, store: JobStore, executor: IndexExecutor, now: Callable[[], str] = _utc_now
    ) -> None:
        self._store = store
        self._executor = executor
        self._now = now
        self._lock = asyncio.Lock()
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._queued: dict[str, int] = {}  # subject -> its queued job's id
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
        return self._admissions.setdefault(subject, asyncio.Lock())

    async def enqueue_index(
        self, subject: str, sources: list[str] | None, retry_of: int | None = None
    ) -> Job:
        subject = SubjectName.parse(subject)
        sources = None if sources is None else [SourceName.parse(s) for s in sources]
        async with self._lock:
            return await self._enqueue(subject, sources, retry_of)

    async def _enqueue(self, subject: str, sources: list[str] | None, retry_of: int | None) -> Job:
        """Refused once shutdown began: the worker is gone, so the job would never run."""
        if self._stopped:
            raise CoreStopping()
        queued_id = self._queued.get(subject)
        if queued_id is not None:
            job = await self._get(queued_id)
            job.sources = merge_sources(job.sources, sources)
            await self._store.save(job)
            _record_enqueue(queued_id, retry_of)
            return job
        job = await self._store.add(
            Job("index", subject, sources, created_at=self._now(), retry_of=retry_of)
        )
        assert job.id is not None
        self._queued[subject] = job.id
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
                    self._queued.pop(job.subject, None)
                    self._links.pop(job_id, None)
                await self._store.save(job)
            if stop:
                self._cancel.set()
            return job

    async def retry(self, job_id: int) -> Job:
        """A new job linked to the old one that scans its sources again."""
        async with self._lock:
            job = await self._get(job_id)
            if job.state not in ("failed", "interrupted", "cancelled"):
                raise NotRetryable(job_id, job.state)
            queued_id = self._queued.get(job.subject)
            if queued_id is not None:
                raise RetryRefused(job_id, queued_id, job.subject)
            return await self._enqueue(job.subject, job.sources, job_id)

    def active(self, subject: str) -> tuple[int, str] | None:
        """The subject's running (or cancelling) job, else its queued one. The worker's job is
        already finished during its final save, and is then not reported."""
        current = self._current
        if (
            current is not None
            and current.subject == subject
            and current.id is not None
            and current.state in ("running", "cancelling")
        ):
            return current.id, current.state
        queued_id = self._queued.get(subject)
        return None if queued_id is None else (queued_id, "queued")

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
                asyncio.get_running_loop().call_later(
                    _START_RETRY_SECONDS, self._requeue, job_id
                )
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
                asyncio.get_running_loop().call_later(
                    _START_RETRY_SECONDS, self._requeue, job_id
                )
                return
            except BaseException:
                self._current = None
                raise
            if self._queued.get(job.subject) == job_id:
                del self._queued[job.subject]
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
                    run = await self._executor.run(job.subject, job.sources, record, self._cancel)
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
    subject when it is new) and index that source only."""

    subject: str
    sources: tuple[str, ...] | None = None
    folder: str | None = None
    name: str | None = None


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
            if cmd.folder is not None:
                link = await asyncio.to_thread(
                    self._subjects.link, subject, Path(cmd.folder), cmd.name
                )
                job = await self._runner.enqueue_index(subject, [link.source])
                return Enqueued(job, link.source if link.created else None)
            if not await asyncio.to_thread(self._subjects.exists, subject):
                raise SubjectNotFound(subject)
            sources = None if cmd.sources is None else list(cmd.sources)
            return Enqueued(await self._runner.enqueue_index(subject, sources), None)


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

    async def handle(self, cmd: RetryJob) -> Job:
        """Refused for a subject that was removed since; admitted like any new job."""
        job = await self._store.get(cmd.job_id)
        if job is None:
            raise JobNotFound(cmd.job_id)
        async with self._runner.admission(job.subject):
            if not await asyncio.to_thread(self._subjects.exists, job.subject):
                raise SubjectNotFound(job.subject)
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
