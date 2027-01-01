"""Two lanes of jobs. Index: one FIFO of index and import jobs, at most one running job, and at
most one queued job per subject, which later index requests for that subject join; an import runs
alone for its subject. Agent runs: several at once, oldest free subject first. A subject has one
working job across both, the index lane first. Backups: a third lane, one at a time, oldest first,
beside every other job; a course's backups don't make it busy. Jobs never restart on their
own."""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from groundly_contracts.api import FileOutcome
from groundly_contracts.rag import DEFAULT_INDEX
from groundly_telemetry import traced
from mediary.cqrs import Command, Query, command, event, query
from opentelemetry import trace

from groundly_server.infra.workers import (
    BridgeUnavailable,
    RagFailed,
    RagUnavailable,
    SandboxUnavailable,
)
from groundly_server.modules.indexing import CopyFailed, IgnoreRulesFaulty, UnknownSource
from groundly_server.modules.jobs.domain import (
    CORE_EXITED,
    MAX_WAITING_RUNS,
    MAX_WORKING_RUNS,
    NO_WRITES,
    RUN_LIMIT_SECONDS,
    SERVER_STOPPED,
    BackupNotRetryable,
    CoreStopping,
    DuplicateRun,
    Job,
    JobFailed,
    JobNotFound,
    JobState,
    NotRetryable,
    OtherIndexQueued,
    ReplaceRetryRefused,
    RestoreRetryRefused,
    RetryRefused,
    RunNotRetryable,
    RunOutcome,
    RunQueueFull,
    StaleCopyRetry,
    UnknownPreset,
    index_of,
    merge_sources,
)
from groundly_server.modules.jobs.ports import (
    BackupExecutor,
    CopyCheck,
    ImportExecutor,
    IndexExecutor,
    JobEvents,
    JobStore,
    PresetList,
    RunExecutor,
    SubjectGate,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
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
    short_name,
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
    IgnoreRulesFaulty,
    RagFailed,
    RagUnavailable,
    BridgeUnavailable,
    SandboxUnavailable,
    JobFailed,
)
# shutdown() waits this long for the worker to unwind; a file in flight never delays a stop.
_UNWIND_SECONDS = 0.5
# end_backups() waits this long for a working backup to let go of its course's files.
_ENDING_SECONDS = 0.5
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


@dataclass
class _Backup:
    """The working backup. `ended` is the cause it fails with once it returns."""

    job: Job
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    ended: str | None = None


class JobRunner:
    """Every queue mutation runs under one lock, so a request can never merge into a job the
    worker is taking. The runner is the only writer of jobs.db, which lets it keep the queued
    job of each subject, and the waiting and working runs and backups, in memory."""

    def __init__(
        self,
        store: JobStore,
        executor: IndexExecutor,
        importer: ImportExecutor | None = None,
        now: Callable[[], str] = _utc_now,
        runs: RunExecutor | None = None,
        events: JobEvents | None = None,
        run_limit: float = RUN_LIMIT_SECONDS,
        backups: BackupExecutor | None = None,
    ) -> None:
        self._store = store
        self._executor = executor
        self._importer = importer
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
        self._backup_executor = backups
        self._backups: dict[int, Job] = {}  # waiting, oldest first
        self._backup: _Backup | None = None
        self._retries: set[asyncio.Task[None]] = set()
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
            await self._save(job)
        self._worker = asyncio.create_task(self._work())

    def admission(self, subject: str) -> asyncio.Lock:
        """Held while a job for the subject is admitted and while the subject is removed."""
        # ponytail: one small lock per subject name ever seen, kept for the process's life
        return self._admissions.setdefault(subject.casefold(), asyncio.Lock())

    async def enqueue_index(
        self,
        subject: str,
        sources: list[str] | None,
        index: str,
        retry_of: int | None = None,
        mirror: Mapping[str, str] | None = None,
    ) -> Job:
        """The caller holds the subject's admission and has chosen `index` with
        `choose_index`."""
        subject = SubjectName.parse(subject)
        sources = None if sources is None else [SourceName.parse(s) for s in sources]
        params = {"index": index, "mirror": dict(mirror) if mirror else None}
        async with self._lock:
            return await self._enqueue("index", subject, sources, params, retry_of)

    async def enqueue_import(
        self,
        subject: str,
        path: str,
        replace: bool,
        retry_of: int | None = None,
        *,
        digest: str | None = None,
    ) -> Job:
        """The caller holds the subject's admission, as for an index request."""
        subject = SubjectName.parse(subject)
        params: dict[str, Any] = {"path": path, "replace": replace}
        if digest is not None:
            params["digest"] = digest
        async with self._lock:
            return await self._enqueue("import", subject, None, params, retry_of)

    async def refuse_busy(self, subject: str, kind: str) -> None:
        """An import runs alone: it is refused beside any job of its subject, a waiting run
        included, and any job beside it. So is every request under another spelling of a busy
        subject's name."""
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
            if params is not None:  # never the index: the request was refused if it differs
                mirror = {**_mirror(job), **(params["mirror"] or {})}
                job.params = {"index": index_of(job), "mirror": mirror or None}
            await self._save(job)
            _record_enqueue(queued_id, retry_of)
            return job
        job = await self._add(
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

    async def enqueue_run(
        self,
        subject: str,
        flow: str,
        topic_id: int | None,
        agent: str,
        *,
        model: str | None = None,
        model_label: str | None = None,
        effort: str | None = None,
    ) -> Job:
        """A queued run, which the lane starts as soon as its subject is free and fewer than
        the limit work. The same chore is never queued twice."""
        subject = SubjectName.parse(subject)
        async with self._lock:
            if self._stopped:
                raise CoreStopping()
            # A run never waits behind an import: a replace would hand it another subject.
            await self.refuse_busy(subject, "run")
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
                    model=model,
                    model_label=model_label,
                    effort=effort,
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

    async def enqueue_backup(
        self, subject: str, folder: str, created_at: str, confirmed: str | None
    ) -> Job:
        """A queued backup of the course to `folder`, or the one it already has. The caller
        holds the subject's admission."""
        subject = SubjectName.parse(subject)
        async with self._lock:
            if self._stopped:
                raise CoreStopping()
            if (job := await self._join_backup(subject, folder, confirmed)) is not None:
                return job
            params = {"folder": folder, "created_at": created_at, "confirmed": confirmed}
            job = await self._add(
                Job("backup", subject, None, created_at=self._now(), params=params)
            )
            assert job.id is not None
            self._backups[job.id] = job
            _record_enqueue(job.id, None)
            ctx = trace.get_current_span().get_span_context()
            if ctx.is_valid:
                self._links[job.id] = ctx
            queued = replace(job)
            await self._start_backup()
            return queued

    async def backup_of(self, subject: str, folder: str, confirmed: str | None) -> Job | None:
        """The course's waiting or working backup to `folder`; a waiting one takes `confirmed`
        over. The caller holds the subject's admission."""
        async with self._lock:
            return await self._join_backup(subject, folder, confirmed)

    async def _join_backup(self, subject: str, folder: str, confirmed: str | None) -> Job | None:
        """The lock is held. A backup that is being cancelled or ended backs nothing up, so
        it is not joined."""
        key = subject.casefold()

        def same(job: Job) -> bool:
            return job.subject.casefold() == key and (job.params or {}).get("folder") == folder

        working = self._backup
        if (
            working is not None
            and working.ended is None
            and working.job.state == "running"
            and same(working.job)
        ):
            return replace(working.job)
        waiting = next((job for job in self._backups.values() if same(job)), None)
        if waiting is None:
            return None
        if confirmed is not None:
            params = {**(waiting.params or {}), "confirmed": confirmed}
            confirmed_job = replace(waiting, params=params)
            await self._save(confirmed_job)
            assert confirmed_job.id is not None
            self._backups[confirmed_job.id] = waiting = confirmed_job
        return replace(waiting)

    def reading(self, subject: str) -> bool:
        """An index or import job of the course is queued, running or being cancelled."""
        key, current = subject.casefold(), self._current
        return key in self._queued or (
            current is not None and current.subject.casefold() == key and current.state in _ACTIVE
        )

    async def importing(self, subject: str) -> bool:
        """The job that makes the course busy is an import."""
        active = self.active(subject)
        return active is not None and (await self._get(active[1])).kind == "import"

    async def end_backups(self, subject: str, cause: str) -> None:
        """Fails every backup of the course with `cause`, to any folder: a waiting one at once,
        the working one when it returns. Waits for that half a second at most."""
        key, task = subject.casefold(), None
        async with self._lock:
            working = self._backup
            if working is not None and working.job.subject.casefold() == key:
                working.ended = working.ended or cause
                working.cancel.set()
                task = working.task
            for job_id, waiting in list(self._backups.items()):
                if waiting.subject.casefold() != key:
                    continue
                failed = replace(waiting)
                failed.fail(self._now(), cause)
                await self._save(failed)
                del self._backups[job_id]
                self._links.pop(job_id, None)
        if task is not None:  # outside the lock, which the backup's end needs
            await asyncio.wait([task], timeout=_ENDING_SECONDS)

    async def cancel(self, job_id: int) -> Job:
        """A queued job is cancelled at once; a running index job is asked to stop after its
        current file, a working run to stop its agent. Cancelling a working job again records
        the cancel again, in case the first save failed; a finished job is left as it is."""
        async with self._lock:
            current = self._current
            run = self._working.get(job_id)
            backup = self._backup
            if backup is not None and backup.job.id != job_id:
                backup = None
            if current is not None and current.id == job_id:
                job = current  # the worker's own copy, so its finish sees the cancel
            elif run is not None:
                job = run.job
            elif backup is not None:
                job = backup.job
            else:
                job = await self._get(job_id)
            before = job.state
            stop = job.request_cancel(self._now())
            # Told to stop before the save: a store that refuses it must not leave the job
            # working. A row left running by a failed save belongs to neither lane: stop nothing.
            if stop and run is not None:
                run.cancel.set()
            elif stop and backup is not None:
                backup.cancel.set()
            elif stop and job is current:
                self._cancel.set()
            live = run is not None or backup is not None or job is current
            if job.state != before or (live and job.state == "cancelling"):
                await self._save(job)
                # A queued job holds its place until its cancel is recorded.
                if before == "queued":
                    if job.kind in ("index", "import"):
                        self._queued.pop(job.subject.casefold(), None)
                    self._links.pop(job_id, None)
                self._waiting.pop(job_id, None)
                self._backups.pop(job_id, None)
            await self._advance()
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
            # RetryJobHandler refuses a run and a backup
            assert job.kind != "run" and job.kind != "backup"
            queued = self._queued.get(job.subject.casefold())
            if queued is not None:
                waiting = await self._get(queued[1])
                covered = _mirror(job).items() <= _mirror(waiting).items()
                raise RetryRefused(job_id, queued[1], job.subject, covered)
            params = job.params
            if job.kind == "index":  # a stored job may name no index
                params = {"index": index_of(job), "mirror": _mirror(job) or None}
            return await self._enqueue(job.kind, job.subject, job.sources, params, job_id)

    async def jobs_since(self, since: str) -> list[Job]:
        """The jobs created since then, newest first."""
        return await self._store.since(since)

    def active(self, subject: str) -> tuple[str, int, str] | None:
        """The subject's working (or cancelling) job, else its queued index or import job, else
        its oldest waiting run, as the job names the subject, its id and its state. Case is
        ignored. The worker's job is already finished during its final save, and is then not
        reported."""
        key = subject.casefold()
        run = self._run_of(subject)
        for job in (self._current, None if run is None else run.job):
            if (
                job is not None
                and job.subject.casefold() == key
                and job.id is not None
                and job.state in _ACTIVE
            ):
                return job.subject, job.id, job.state
        if (queued := self._queued.get(key)) is not None:
            return (*queued, "queued")
        waiting = self._waiting.items()
        return next(
            ((j.subject, i, "queued") for i, j in waiting if j.subject.casefold() == key), None
        )

    async def queued_index(self, subject: str) -> tuple[int, str] | None:
        """The subject's queued index job as (id, index), or None."""
        if (queued := self._queued.get(subject.casefold())) is None:
            return None
        job = await self._get(queued[1])  # a cancel is saved before the job leaves the queue
        if job.kind != "index" or job.state != "queued":
            return None
        assert job.id is not None
        return job.id, index_of(job)

    async def pending_index(self, subject: str) -> str | None:
        """The index of the subject's unfinished index job: the queued one, else the running or
        cancelling one. Agent runs and imports don't count."""
        if (queued := await self.queued_index(subject)) is not None:
            return queued[1]
        current = self._current
        # The worker's job stays current for a moment after its end is saved.
        if (
            current is not None
            and current.kind == "index"
            and current.subject.casefold() == subject.casefold()
            and current.state in _ACTIVE
        ):
            return index_of(current)
        return None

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
                    elif self._backup is not None and self._backup.job.id == stored.id:
                        job = self._backup.job
                    else:
                        job = self._waiting.get(stored.id, stored)
                    job.interrupt(now, reason)
                    await self._save(job)
        finally:
            tasks = [run.task for run in self._working.values() if run.task is not None]
            tasks += self._retries
            if self._backup is not None and self._backup.task is not None:
                tasks.append(self._backup.task)
            if self._worker is not None:
                tasks.append(self._worker)
            if tasks:
                for task in tasks:
                    task.cancel()
                _done, pending = await asyncio.wait(tasks, timeout=_UNWIND_SECONDS)
                if pending:
                    log.warning("the job workers are still unwinding after shutdown")

    def live_counts(self) -> dict[int, dict[str, int]]:
        """What each working run has written so far, by job id."""
        return {job_id: self._so_far(run)[0] for job_id, run in self._working.items()}

    def progress(self) -> dict[int, tuple[int, int]]:
        """How far the working index or import job and the working backup are, by job id."""
        backup = None if self._backup is None else self._backup.job
        return {
            job.id: job.progress
            for job in (self._current, backup)
            if job is not None and job.id and job.progress is not None
        }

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
        key = subject.casefold()
        return next((r for r in self._working.values() if r.job.subject.casefold() == key), None)

    def _busy(self, subject: str) -> bool:
        key, current = subject.casefold(), self._current
        return (
            key in self._queued
            or (
                current is not None
                and current.subject.casefold() == key
                and current.state in _ACTIVE
            )
            or self._run_of(subject) is not None
        )

    async def _advance(self) -> None:
        """Start the next backup, and the oldest waiting runs whose subject is free. The lock
        is held."""
        if self._stopped:
            return
        await self._start_backup()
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

    async def _start_backup(self) -> None:
        """The oldest waiting backup, once the one before it has returned. The lock is held."""
        if self._stopped or self._backup is not None or not self._backups:
            return
        job_id, waiting = next(iter(self._backups.items()))
        job = replace(waiting)
        job.start(self._now())
        try:
            await self._save(job)
        except Exception:
            log.exception("job %s: could not record its start; it stays queued", job_id)
            self._advance_later()
            return
        except BaseException:
            self._advance_later()
            raise
        del self._backups[job_id]
        backup = self._backup = _Backup(job)
        backup.task = asyncio.create_task(self._drive_backup(backup, self._links.pop(job_id, None)))

    async def _drive_backup(self, backup: _Backup, link: trace.SpanContext | None) -> None:
        job = backup.job
        job_id = job.id
        assert job_id is not None

        async def record(outcomes: Sequence[FileOutcome]) -> None:
            await self._store.add_items(job_id, outcomes, self._now())

        def progressed(done: int, total: int) -> None:
            job.progress = (done, total)

        with traced(
            "job",
            links=(link,) if link is not None else (),
            root=True,
            job_id=job_id,
            subject=job.subject,
            kind="backup",
        ) as span:
            error: str | None = None
            stopped = False
            try:
                try:
                    if self._backup_executor is None:
                        raise JobFailed("backup is not available")
                    params = job.params or {}
                    stopped = await self._backup_executor.run(
                        job_id,
                        job.subject,
                        params["folder"],
                        params["created_at"],
                        params["confirmed"],
                        record,
                        backup.cancel,
                        progressed,
                    )
                except _NAMED_FAILURES as exc:
                    error = str(exc)
                except asyncio.CancelledError:
                    if self._stopped:
                        span.set_attribute("groundly.outcome", "interrupted")
                    raise
                except Exception as exc:  # noqa: BLE001 - logged below, by kind only
                    # Its text can hold the backup folder: only its kind is kept or logged.
                    kind = type(exc).__name__
                    log.error("job %s failed unexpectedly: %s", job_id, kind)
                    error = f"unexpected error ({kind})"

                async with self._lock:
                    if self._stopped:
                        span.set_attribute("groundly.outcome", "interrupted")
                        return  # shutdown already recorded it interrupted
                    try:
                        if (cause := backup.ended or error) is not None:
                            job.fail(self._now(), cause)
                        else:
                            job.finish(
                                self._now(), stopped_on_cancel=stopped, unavailable_sources=[]
                            )
                        await self._save(job)
                        span.set_attribute("groundly.outcome", job.state)
                    except Exception:
                        log.exception("job %s: could not record its state", job_id)
                    finally:
                        self._backup = None
                        await self._advance()
            finally:
                if self._backup is backup:
                    self._backup = None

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

    def _forget_queued(self, job_id: int) -> None:
        """A job that is not to run holds no place. A cancel cut off after its save leaves one."""
        self._queued = {k: v for k, v in self._queued.items() if v[1] != job_id}
        self._links.pop(job_id, None)

    async def _run(self, job_id: int) -> None:
        async with self._lock:
            try:
                job = await self._store.get(job_id)
            except Exception:
                log.exception("job %s: could not read it; it stays queued", job_id)
                asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, self._requeue, job_id)
                return
            if self._stopped or job is None or job.state != "queued":
                self._forget_queued(job_id)
                return  # cancelled while it waited
            subject = job.subject
            # Wait out the subject's run before taking its admission, which the run's own gate
            # commits need. A cancel of this job ends the wait.
            await self._lane.wait_for(
                lambda: (
                    self._queued.get(subject.casefold()) != (subject, job_id)
                    or self._run_of(subject) is None
                )
            )

        async with self.admission(subject), self._lock:
            try:
                job = await self._store.get(job_id)
            except Exception:
                log.exception("job %s: could not read it; it stays queued", job_id)
                asyncio.get_running_loop().call_later(_START_RETRY_SECONDS, self._requeue, job_id)
                return
            if self._stopped or job is None or job.state != "queued":
                self._forget_queued(job_id)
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
            if self._queued.get(job.subject.casefold()) == (job.subject, job_id):
                del self._queued[job.subject.casefold()]
            link = self._links.pop(job_id, None)

        async def record(outcomes: Sequence[FileOutcome]) -> None:
            await self._store.add_items(job_id, outcomes, self._now())
            await self._announce(job)

        def progressed(done: int, total: int) -> None:
            job.progress = (done, total)

        async def record_one(outcome: FileOutcome) -> None:
            await record([outcome])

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
                            job.subject,
                            params["path"],
                            params["replace"],
                            record,
                            self._cancel,
                            progressed,
                            params.get("digest"),
                        )
                    else:
                        run = await self._executor.run(
                            job.subject,
                            index_of(job),
                            job.sources,
                            record_one,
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
                except Exception as exc:  # noqa: BLE001 - logged below, by kind only
                    # Its text can quote SQL and file names: only its kind is kept or logged.
                    kind = type(exc).__name__
                    log.error("job %s failed unexpectedly: %s", job_id, kind)
                    error = f"unexpected error ({kind})"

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
    """Queue indexing of the named sources of a subject, or all of them when `sources` is None,
    into `index`, or the subject's own when it is None;
    joins the subject's queued job when it has one. With `folder`, link it first (creating the
    subject when it is new) and index that source only; with `copy`, the folder is copied into
    the subject by the job instead of linked."""

    subject: str
    sources: tuple[str, ...] | None = None
    folder: str | None = None
    name: str | None = None
    copy: bool = False
    index: str | None = None


@event
@dataclass(frozen=True)
class JobChanged:
    """A job was queued, changed state or recorded a file."""

    job_id: int
    kind: Literal["index", "import", "run"]  # nothing publishes a backup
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


@dataclass(frozen=True)
class ListedJob:
    """A job as it is read: a working run with its counts so far, an index job with the files
    it read and failed."""

    job: Job
    files: tuple[int, int] | None


@query
@dataclass(frozen=True)
class ListJobs(Query[list[ListedJob]]):
    """Newest first: the newest `limit` jobs, and each older one that is unfinished or is the
    last to have ended of its kind. Backups are only listed when asked for, and count among
    neither."""

    limit: int = 50
    backups: bool = False


@query
@dataclass(frozen=True)
class GetJob(Query[tuple[ListedJob, list[FileOutcome]]]):
    """A job with its per-file outcomes in the order recorded."""

    job_id: int


async def choose_index(
    runner: JobRunner,
    subjects: SubjectGate,
    subject: str,
    asked: str | None,
    retry_of: int | None = None,
) -> str:
    """The index a request works on; refused when another index is already queued. The caller
    holds the subject's admission."""
    # In this order: a job that ends in between has recorded its index by the second read.
    pending = await runner.pending_index(subject)
    recorded = await subjects.course_index(subject)
    active = recorded.name if recorded is not None and recorded.active else None
    index = asked or active or pending or (recorded.name if recorded else DEFAULT_INDEX)
    queued = await runner.queued_index(subject)
    if queued is not None and queued[1] != index:
        raise OtherIndexQueued(queued[0], subject, index=queued[1], retry_of=retry_of)
    return index


class EnqueueIndexHandler:
    def __init__(
        self, runner: JobRunner, subjects: SubjectGate, copies: CopyCheck, presets: PresetList
    ) -> None:
        self._runner = runner
        self._subjects = subjects
        self._copies = copies
        self._presets = presets

    async def handle(self, cmd: EnqueueIndex) -> Enqueued:
        """Link and queue under the subject's admission, so a removal never lands between them.
        An unknown subject is refused here, before any job exists."""
        subject = SubjectName.parse(cmd.subject)
        if cmd.index is not None:  # asked before the admission: it may start the RAG service
            offered = [preset.name for preset in await self._presets.presets()]
            if cmd.index not in offered:
                raise UnknownPreset(cmd.index, offered)
        async with self._runner.admission(subject):
            # Before the link and the existence check: a refused request writes nothing, and a
            # subject being imported for the first time does not exist yet.
            await self._runner.refuse_busy(subject, "index")
            index = await choose_index(self._runner, self._subjects, subject, cmd.index)
            if cmd.folder is not None:
                folder = Path(cmd.folder)
                # Any other path is left to the link, which names what is wrong with it.
                copying = cmd.copy and folder.is_absolute()
                if copying and await asyncio.to_thread(os.path.isdir, folder):
                    await self._copies.refuse_empty(folder)
                link = await asyncio.to_thread(
                    self._subjects.link, subject, folder, cmd.name, cmd.copy
                )
                mirror = None
                if cmd.copy:
                    # A copy found by the folder's own name may be of another folder.
                    if cmd.name is None and not link.created:
                        await self._refuse_other_origin(subject, link.source, folder)
                    mirror = {link.source: str(await asyncio.to_thread(folder.resolve))}
                job = await self._runner.enqueue_index(subject, [link.source], index, mirror=mirror)
                return Enqueued(job, link.source if link.created else None)
            if not await asyncio.to_thread(self._subjects.exists, subject):
                raise SubjectNotFound(subject)
            sources = None if cmd.sources is None else list(cmd.sources)
            return Enqueued(await self._runner.enqueue_index(subject, sources, index), None)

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
    return (job.params or {}).get("mirror") or {}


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
        if job.kind == "run":
            raise RunNotRetryable(cmd.job_id)
        if job.kind == "backup":
            raise BackupNotRetryable(cmd.job_id)
        async with self._runner.admission(job.subject):
            job = await self._runner.retryable(cmd.job_id)
            if job.kind == "index":
                await choose_index(
                    self._runner, self._subjects, job.subject, index_of(job), retry_of=cmd.job_id
                )
            restoring = job.kind == "import" and (job.params or {}).get("digest") is not None
            if restoring:
                other = await asyncio.to_thread(self._subjects.other_case, job.subject)
                if other is not None:
                    raise AlreadyHere(other, job.subject)
            exists = await asyncio.to_thread(self._subjects.exists, job.subject)
            if restoring and (exists or (job.params or {}).get("replace")):
                raise RestoreRetryRefused(cmd.job_id, short_name(job.subject))
            if job.kind == "index" and not exists:
                raise SubjectNotFound(job.subject)
            if job.kind == "index" and _mirror(job):
                await self._refuse_stale_copy(job)
            if job.kind == "import" and exists and not restoring:
                manifest = await asyncio.to_thread(self._subjects.manifest, job.subject)
                assert manifest is not None  # it exists
                name = own_spelling(job.subject, manifest.name)
                if (job.params or {}).get("replace"):
                    raise ReplaceRetryRefused(cmd.job_id, short_name(name))
                raise SubjectExists(name, job.subject)
            return await self._runner.retry(cmd.job_id)


async def _listed(
    store: JobStore,
    live: dict[int, dict[str, int]],
    progress: dict[int, tuple[int, int]],
    jobs: list[Job],
) -> list[ListedJob]:
    """`live` and `progress` must have been taken before `jobs` were read: a run that ended in
    between then shows its stored counts, never none, and an ended job no progress."""
    files = await store.file_counts([j.id for j in jobs if j.kind == "index" and j.id])
    listed = []
    for job in jobs:
        assert job.id is not None
        if job.state in _ACTIVE and job.id in live:
            job = replace(job, gate_writes=live[job.id])
        if job.state in _ACTIVE and job.id in progress:
            job = replace(job, progress=progress[job.id])
        counts = files.get(job.id or 0, (0, 0)) if job.kind == "index" else None
        listed.append(ListedJob(job, counts))
    return listed


class ListJobsHandler:
    def __init__(self, store: JobStore, runner: JobRunner) -> None:
        self._store = store
        self._runner = runner

    async def handle(self, q: ListJobs) -> list[ListedJob]:
        live, progress = self._runner.live_counts(), self._runner.progress()
        jobs = await self._store.listed(q.limit)
        if q.backups:
            jobs += await self._store.backups(q.limit)
            jobs.sort(key=lambda job: job.id or 0, reverse=True)
        return await _listed(self._store, live, progress, jobs)


class GetJobHandler:
    def __init__(self, store: JobStore, runner: JobRunner) -> None:
        self._store = store
        self._runner = runner

    async def handle(self, q: GetJob) -> tuple[ListedJob, list[FileOutcome]]:
        live, progress = self._runner.live_counts(), self._runner.progress()
        job = await self._store.get(q.job_id)
        if job is None:
            raise JobNotFound(q.job_id)
        (listed,) = await _listed(self._store, live, progress, [job])
        return listed, await self._store.items(q.job_id)
