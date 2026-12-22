"""Two lanes of jobs. Indexing: one FIFO, at most one running job, and at most one queued job
per subject, which later requests for that subject join. Agent runs: several at once, oldest free
subject first. A subject has one working job across both, index first. Jobs never restart on their
own."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from groundly_contracts.api import FileOutcome
from groundly_telemetry import traced
from mediary.cqrs import Command, Query, command, event, query
from opentelemetry import trace

from groundly_server.infra.workers import (
    BridgeUnavailable,
    RagFailed,
    RagUnavailable,
    SandboxUnavailable,
)
from groundly_server.modules.indexing import UnknownSource
from groundly_server.modules.jobs.domain import (
    CORE_EXITED,
    MAX_WAITING_RUNS,
    MAX_WORKING_RUNS,
    NO_WRITES,
    RUN_LIMIT_SECONDS,
    SERVER_STOPPED,
    CoreStopping,
    DuplicateRun,
    Job,
    JobNotFound,
    JobState,
    NotRetryable,
    RetryRefused,
    RunNotRetryable,
    RunOutcome,
    RunQueueFull,
    merge_sources,
)
from groundly_server.modules.jobs.ports import (
    IndexExecutor,
    JobEvents,
    JobStore,
    RunExecutor,
    SubjectGate,
)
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
    BridgeUnavailable,
    SandboxUnavailable,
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


def _record_run(span: trace.Span, job: Job) -> None:
    if job.state in ("running", "cancelling"):
        return
    span.set_attribute("groundly.outcome", job.state)
    for name, count in (job.gate_writes or {}).items():
        span.set_attribute(f"groundly.{name}", count)
    if job.isolation is not None:
        span.set_attribute("groundly.isolation", job.isolation)


_ACTIVE = ("running", "cancelling")


@dataclass
class _Run:
    """A working run. `job` is the live copy the lane records."""

    job: Job
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    timed_out: bool = False
    outcome: RunOutcome | None = None  # set once the executor returns


class JobRunner:
    """Every queue mutation runs under one lock, so a request can never merge into a job the
    worker is taking. The runner is the only writer of jobs.db, which lets it keep the queued
    job of each subject, and the waiting and working runs, in memory."""

    def __init__(
        self,
        store: JobStore,
        executor: IndexExecutor,
        now: Callable[[], str] = _utc_now,
        runs: RunExecutor | None = None,
        events: JobEvents | None = None,
        run_limit: float = RUN_LIMIT_SECONDS,
    ) -> None:
        self._store = store
        self._executor = executor
        self._now = now
        self._runs = runs
        self._events = events
        self._run_limit = run_limit
        self._limit_error = f"stopped after {run_limit / 60:g} minutes"
        self._lock = asyncio.Lock()
        # Notified whenever a run may have ended or a queued index job left the queue.
        self._lane = asyncio.Condition(self._lock)
        self._waiting: dict[int, Job] = {}  # runs, oldest first
        self._working: dict[int, _Run] = {}
        self._retries: set[asyncio.Task[None]] = set()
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
            await self._save(job)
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
            await self._save(job)
            _record_enqueue(queued_id, retry_of)
            return job
        job = await self._add(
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

    async def enqueue_run(self, subject: str, flow: str, topic_id: int | None, agent: str) -> Job:
        """A queued run, which the lane starts as soon as its subject is free and fewer than
        the limit work. The same chore is never queued twice."""
        subject = SubjectName.parse(subject)
        async with self._lock:
            if self._stopped:
                raise CoreStopping()
            working = [r.job for r in self._working.values() if r.job.state in _ACTIVE]
            for other in (*working, *self._waiting.values()):
                if (other.flow, other.subject, other.topic_id) == (flow, subject, topic_id):
                    assert other.id is not None
                    raise DuplicateRun(other.id)
            if len(self._waiting) >= MAX_WAITING_RUNS:
                raise RunQueueFull()
            job = await self._add(
                Job(
                    "run",
                    subject,
                    None,
                    created_at=self._now(),
                    flow=flow,
                    topic_id=topic_id,
                    agent=agent,
                )
            )
            assert job.id is not None
            self._waiting[job.id] = job
            _record_enqueue(job.id, None)
            ctx = trace.get_current_span().get_span_context()
            if ctx.is_valid:
                self._links[job.id] = ctx
            queued = replace(job)
            await self._advance()
            return queued

    async def cancel(self, job_id: int) -> Job:
        """A queued job is cancelled at once; a running index job is asked to stop after its
        current file, a working run to stop its agent. Cancelling a cancelling or finished job
        changes nothing."""
        async with self._lock:
            current = self._current
            run = self._working.get(job_id)
            if current is not None and current.id == job_id:
                job = current  # the worker's own copy, so its finish sees the cancel
            elif run is not None:
                job = run.job
            else:
                job = await self._get(job_id)
            before = job.state
            stop = job.request_cancel(self._now())
            if job.state != before:
                if before == "queued":
                    if job.kind == "index":
                        self._queued.pop(job.subject, None)
                    self._links.pop(job_id, None)
                await self._save(job)
                self._waiting.pop(job_id, None)
            # A row left running by a failed save belongs to neither lane: stop nothing.
            if stop and run is not None:
                run.cancel.set()
            elif stop and job is current:
                self._cancel.set()
            await self._advance()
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
        """The subject's working (or cancelling) job, else its queued index job, else its oldest
        waiting run. The worker's job is already finished during its final save, and is then not
        reported."""
        current = self._current
        run = self._run_of(subject)
        for job in (current, None if run is None else run.job):
            if (
                job is not None
                and job.subject == subject
                and job.id is not None
                and job.state in _ACTIVE
            ):
                return job.id, job.state
        queued_id = self._queued.get(subject)
        if queued_id is None:
            queued_id = next((i for i, j in self._waiting.items() if j.subject == subject), None)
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

    def working(self) -> int:
        """Number of jobs running or cancelling, in both lanes."""
        runs = sum(r.job.state in _ACTIVE for r in self._working.values())
        return (self.running() is not None) + runs

    def queued(self) -> int:
        """Number of jobs waiting to run, in both lanes."""
        return len(self._queued) + len(self._waiting)

    async def shutdown(self, reason: str = SERVER_STOPPED) -> None:
        """Records every unfinished job interrupted, then stops the workers without waiting for
        what is in flight; files and gate writes committed so far stay."""
        try:
            async with self._lock:
                self._stopped = True
                self._links.clear()
                now = self._now()
                for stored in await self._store.unfinished():
                    assert stored.id is not None
                    run = self._working.get(stored.id)
                    if run is not None:
                        job = run.job  # the live copy, which the run's span reads
                        job.gate_writes, job.isolation = self._so_far(run)
                    else:
                        job = self._waiting.get(stored.id, stored)
                    job.interrupt(now, reason)
                    await self._save(job)
        finally:
            tasks = [run.task for run in self._working.values() if run.task is not None]
            tasks += self._retries
            if self._worker is not None:
                tasks.append(self._worker)
            if tasks:
                for task in tasks:
                    task.cancel()
                _done, pending = await asyncio.wait(tasks, timeout=_UNWIND_SECONDS)
                if pending:
                    log.warning("the job workers are still unwinding after shutdown")

    def _so_far(self, run: _Run) -> tuple[dict[str, int], str]:
        """What a working run has written: its outcome once the executor returned it."""
        if run.outcome is not None:
            return dict(run.outcome.gate_writes), run.outcome.isolation
        partial = None if self._runs is None else self._runs.so_far(run.job.id or 0)
        return partial or (dict(NO_WRITES), "held")

    async def _add(self, job: Job) -> Job:
        job = await self._store.add(job)
        await self._announce(job)
        return job

    async def _save(self, job: Job) -> None:
        await self._store.save(job)
        await self._announce(job)

    async def _announce(self, job: Job) -> None:
        """A listener's failure is never taken for a failed save."""
        if self._events is None:
            return
        try:
            await self._events.changed(replace(job))
        except Exception:
            log.exception("job %s: could not announce its change", job.id)

    def _run_of(self, subject: str) -> _Run | None:
        return next((r for r in self._working.values() if r.job.subject == subject), None)

    def _busy(self, subject: str) -> bool:
        current = self._current
        return (
            subject in self._queued
            or (current is not None and current.subject == subject and current.state in _ACTIVE)
            or self._run_of(subject) is not None
        )

    async def _advance(self) -> None:
        """Start the oldest waiting runs whose subject is free. The lock is held."""
        if self._stopped:
            return
        for job_id, waiting in list(self._waiting.items()):
            if len(self._working) >= MAX_WORKING_RUNS:
                break
            if self._busy(waiting.subject):
                continue
            job = replace(waiting)
            job.start(self._now())
            try:
                await self._save(job)
            except Exception:
                log.exception("job %s: could not record its start; it stays queued", job_id)
                self._advance_later()
                break
            except BaseException:
                self._advance_later()  # the request that advanced the lane was cancelled
                raise
            del self._waiting[job_id]
            run = self._working[job_id] = _Run(job)
            run.task = asyncio.create_task(self._drive(run, self._links.pop(job_id, None)))
        self._lane.notify_all()

    def _advance_later(self) -> None:
        def spawn() -> None:
            if not self._stopped:
                task = asyncio.create_task(self._advance_locked())
                self._retries.add(task)
                task.add_done_callback(self._retries.discard)

        asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, spawn)

    async def _advance_locked(self) -> None:
        async with self._lock:
            await self._advance()

    def _expire(self, run: _Run) -> None:
        if not run.cancel.is_set():  # a run the student already stopped stays cancelled
            run.timed_out = True
            run.cancel.set()

    async def _execute(self, run: _Run) -> RunOutcome:
        """The executor's outcome; a failure it raised becomes a failed one."""
        timer = asyncio.get_running_loop().call_later(self._run_limit, self._expire, run)
        try:
            assert self._runs is not None
            return await self._runs.run(replace(run.job), run.cancel)
        except _NAMED_FAILURES as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("job %s failed unexpectedly", run.job.id)
            error = f"unexpected error: {exc}"
        finally:
            timer.cancel()
        return RunOutcome("failed", error, dict(NO_WRITES), "held")

    async def _drive(self, run: _Run, link: trace.SpanContext | None) -> None:
        job = run.job
        assert job.id is not None
        with traced(
            "job",
            links=(link,) if link is not None else (),
            root=True,
            job_id=job.id,
            subject=job.subject,
            kind="run",
            flow=job.flow,
            agent=job.agent,
        ) as span:
            try:
                outcome = run.outcome = await self._execute(run)
                async with self._lock:
                    if self._stopped:
                        return  # shutdown already recorded it interrupted
                    if run.timed_out:
                        outcome = replace(outcome, state="failed", error=self._limit_error)
                    try:
                        job.finish_run(self._now(), outcome)
                        await self._save(job)
                    except Exception:
                        log.exception("job %s: could not record its state", job.id)
                    finally:
                        del self._working[job.id]
                        await self._advance()
            finally:
                _record_run(span, job)
                self._working.pop(job.id, None)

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
            # However the index job ended, its subject's runs may start now.
            await self._advance_locked()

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
            # Wait out the subject's run before taking its admission, which the run's own gate
            # commits need. A cancel of this job ends the wait.
            await self._lane.wait_for(
                lambda: self._queued.get(subject) != job_id or self._run_of(subject) is None
            )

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
                await self._save(job)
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
            if self._queued.get(job.subject) == job_id:
                del self._queued[job.subject]
            link = self._links.pop(job_id, None)

        async def record(outcome: FileOutcome) -> None:
            await self._store.add_item(job_id, outcome, self._now())
            await self._announce(job)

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
                    await self._save(job)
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


@event
@dataclass(frozen=True)
class JobChanged:
    """A job was queued, changed state or recorded a file."""

    job_id: int
    kind: Literal["index", "run"]
    subject: str
    state: JobState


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
        if job.kind == "run":
            raise RunNotRetryable(cmd.job_id)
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
