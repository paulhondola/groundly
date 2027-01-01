import asyncio
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from groundly_contracts.api import FileOutcome, IndexResult
from groundly_contracts.rag import RagPreset
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagUnavailable
from groundly_server.modules.indexing import IndexRun
from groundly_server.modules.jobs import (
    CORE_EXITED,
    FINISHED,
    SERVER_STOPPED,
    CancelJob,
    CoreStopping,
    EnqueueIndex,
    GetJob,
    Job,
    JobFailed,
    JobNotFound,
    ListJobs,
    NotRetryable,
    OtherIndexQueued,
    ReplaceRetryRefused,
    RetryJob,
    RetryRefused,
    StaleCopyRetry,
)
from groundly_server.modules.jobs.application import GetJobHandler, JobRunner, ListJobsHandler
from groundly_server.modules.subjects import (
    CopyFromElsewhere,
    CourseIndex,
    LinkResult,
    Manifest,
    Material,
    SubjectBusy,
    SubjectExists,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog
from groundly_telemetry import setup_tracing, shutdown_tracing
from mediary import Mediator
from sqlalchemy.exc import OperationalError

from tests.server.fakes import InMemoryJobStore, InMemorySubjectStore


@dataclass
class Call:
    subject: str
    index: str
    sources: list[str] | None
    on_outcome: object
    cancel: asyncio.Event | None
    started: asyncio.Event
    mirror: object = None


class ScriptedExecutor:
    """The n-th call runs the n-th scripted step; every call is recorded and announced."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls: list[Call] = []
        self.entered = asyncio.Queue()

    async def run(
        self, subject, index, sources, on_outcome=None, cancel=None, mirror=None
    ) -> IndexRun:
        call = Call(subject, index, sources, on_outcome, cancel, asyncio.Event(), mirror)
        self.calls.append(call)
        self.entered.put_nowait(call)
        return await self.steps[len(self.calls) - 1](call)

    async def next_call(self) -> Call:
        return await asyncio.wait_for(self.entered.get(), 2)


class ScriptedImporter:
    """Records each import; `step` decides how it ends."""

    def __init__(self, step=None):
        self.step = step
        self.calls: list[tuple] = []
        self.entered = asyncio.Event()

    async def run(
        self, subject, path, replace, on_outcomes, cancel, on_progress, digest=None
    ) -> bool:
        self.calls.append((subject, path, replace))
        self.on_progress = on_progress
        self.entered.set()
        return False if self.step is None else await self.step(cancel)


def result(subject: str, stopped: bool = False) -> IndexRun:
    return IndexRun(
        IndexResult(subject=subject, linked=None, files=[], unavailable_sources=[]), stopped
    )


def outcome(path: str, status: str = "indexed") -> FileOutcome:
    failed = status == "failed"
    return FileOutcome(
        source="s",
        relative_path=path,
        status=status,
        pages=None if failed else 1,
        chunks=0 if failed else 2,
        error="broken" if failed else None,
    )


def done(stopped: bool = False):
    async def step(call: Call) -> IndexRun:
        return result(call.subject, stopped)

    return step


def blocked(gate: asyncio.Event, stopped: bool = False):
    async def step(call: Call) -> IndexRun:
        await gate.wait()
        return result(call.subject, stopped)

    return step


class _Presets:
    async def presets(self):
        return [
            RagPreset(name="default", title="Default"),
            RagPreset(name="by-line", title="By line"),
        ]


class _AnyFolder:
    """A CopyCheck that refuses no folder."""

    async def refuse_empty(self, folder: Path) -> None:
        pass


def raising(exc: Exception):
    async def step(call: Call) -> IndexRun:
        raise exc

    return step


async def finished(store: InMemoryJobStore, job_id: int) -> Job:
    for _ in range(200):
        job = await store.get(job_id)
        if job is not None and job.state in FINISHED:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {await store.get(job_id)}")


async def make(*steps, store: InMemoryJobStore | None = None, importer=None):
    store = store or InMemoryJobStore()
    executor = ScriptedExecutor(*steps)
    runner = JobRunner(store, executor, importer, now=lambda: "t")
    await runner.start()
    return runner, store, executor


async def test_one_running_one_queued_and_a_third_request_joins_the_queue():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    running = await runner.enqueue_index("os", ["a"], "default")
    await executor.next_call()
    assert (await store.get(running.id)).state == "running"
    assert runner.active("os") == ("os", running.id, "running")

    queued = await runner.enqueue_index("os", ["b"], "default")
    assert queued.id != running.id and queued.state == "queued"
    joined = await runner.enqueue_index("os", None, "default")
    assert joined.id == queued.id and joined.sources is None
    assert (await store.get(queued.id)).sources is None
    assert len(store.jobs) == 2

    gate.set()
    assert (await finished(store, running.id)).state == "succeeded"
    assert (await finished(store, queued.id)).state == "succeeded"
    assert [(c.subject, c.sources) for c in executor.calls] == [("os", ["a"]), ("os", None)]
    assert runner.active("os") is None
    await runner.shutdown()


async def test_queued_requests_merge_their_sources():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    await runner.enqueue_index("os", None, "default")
    await executor.next_call()
    queued = await runner.enqueue_index("os", ["b", "a"], "default")
    assert (await runner.enqueue_index("os", ["c", "a"], "default")).sources == ["a", "b", "c"]
    assert runner.active("db") is None
    gate.set()
    await finished(store, queued.id)
    assert executor.calls[1].sources == ["a", "b", "c"]
    await runner.shutdown()


async def test_cancel_after_a_commit_keeps_it_and_records_cancelled():
    committed = asyncio.Event()

    async def step(call: Call) -> IndexRun:
        await call.on_outcome(outcome("one.pdf"))
        committed.set()
        await call.cancel.wait()  # the service stops after the current file
        return result(call.subject, stopped=True)

    runner, store, _ = await make(step)
    job = await runner.enqueue_index("os", None, "default")
    await asyncio.wait_for(committed.wait(), 2)
    assert (await runner.cancel(job.id)).state == "cancelling"
    assert runner.active("os") == ("os", job.id, "cancelling")
    assert (await finished(store, job.id)).state == "cancelled"
    assert [o.relative_path for o in await store.items(job.id)] == ["one.pdf"]
    await runner.shutdown()


async def test_cancel_losing_to_completion_records_succeeded():
    async def step(call: Call) -> IndexRun:
        await call.cancel.wait()  # the last file committed before the stop arrived
        return result(call.subject, stopped=False)

    runner, store, executor = await make(step)
    job = await runner.enqueue_index("os", None, "default")
    await executor.next_call()
    await runner.cancel(job.id)
    assert (await finished(store, job.id)).state == "succeeded"
    await runner.shutdown()


async def test_cancel_is_idempotent_and_never_touches_a_finished_job():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate, stopped=True), done())
    running = await runner.enqueue_index("os", None, "default")
    call = await executor.next_call()
    queued = await runner.enqueue_index("os", ["a"], "default")

    assert (await runner.cancel(queued.id)).state == "cancelled"
    assert (await runner.cancel(queued.id)).state == "cancelled"
    assert runner.active("os") == ("os", running.id, "running")
    assert (await runner.cancel(running.id)).state == "cancelling"
    assert (await runner.cancel(running.id)).state == "cancelling"
    assert call.cancel.is_set()
    # A request after a cancel opens a new queued job; the cancelled one never runs.
    fresh = await runner.enqueue_index("os", ["b"], "default")
    assert fresh.id not in (running.id, queued.id)

    gate.set()
    assert (await finished(store, running.id)).state == "cancelled"
    await finished(store, fresh.id)
    assert [c.sources for c in executor.calls] == [None, ["b"]]

    before = await store.get(running.id)
    assert await runner.cancel(running.id) == before
    assert await store.get(running.id) == before
    with pytest.raises(JobNotFound):
        await runner.cancel(99)
    await runner.shutdown()


async def test_unfinished_jobs_at_start_become_interrupted_and_do_not_run():
    store = InMemoryJobStore()
    queued = await store.add(Job("index", "os", None, created_at="t0"))
    running = await store.add(Job("index", "db", ["x"], created_at="t0"))
    running.start("t1")
    await store.save(running)
    cancelling = await store.add(Job("index", "ml", None, created_at="t0"))
    cancelling.start("t1")
    cancelling.request_cancel("t2")
    await store.save(cancelling)
    succeeded = await store.add(Job("index", "os", None, created_at="t0"))
    succeeded.start("t1")
    succeeded.finish("t2", stopped_on_cancel=False, unavailable_sources=[])
    await store.save(succeeded)

    runner, store, executor = await make(done(), store=store)
    for job in (queued, running, cancelling):
        got = await store.get(job.id)
        assert (got.state, got.reason) == ("interrupted", CORE_EXITED)
    assert (await store.get(succeeded.id)) == succeeded
    assert runner.active("os") is None

    fresh = await runner.enqueue_index("os", None, "default")
    await finished(store, fresh.id)
    assert [c.subject for c in executor.calls] == ["os"]
    await runner.shutdown()


async def test_shutdown_interrupts_without_waiting_for_the_current_file():
    release, returned = asyncio.Event(), asyncio.Event()

    async def stubborn(call: Call) -> IndexRun:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()  # ignores cancellation for a while, then returns anyway
        returned.set()
        return result(call.subject)

    runner, store, executor = await make(stubborn)
    running = await runner.enqueue_index("os", None, "default")
    await executor.next_call()
    queued = await runner.enqueue_index("db", None, "default")

    began = time.monotonic()
    await runner.shutdown()
    assert time.monotonic() - began < 1
    for job in (running, queued):
        got = await store.get(job.id)
        assert (got.state, got.reason) == ("interrupted", SERVER_STOPPED)

    release.set()
    await asyncio.wait_for(returned.wait(), 2)
    for _ in range(10):
        await asyncio.sleep(0)
    assert (await store.get(running.id)).state == "interrupted"
    assert len(executor.calls) == 1


async def test_retry_links_rescans_and_is_refused_behind_a_queued_job():
    gate = asyncio.Event()
    runner, store, executor = await make(raising(RagUnavailable()), blocked(gate), done())
    failed = await runner.enqueue_index("os", ["a"], "default")
    assert (await finished(store, failed.id)).state == "failed"

    retry = await runner.retry(failed.id)
    assert (retry.retry_of, retry.sources, retry.subject) == (failed.id, ["a"], "os")
    await executor.next_call()
    await executor.next_call()
    queued = await runner.enqueue_index("os", None, "default")
    with pytest.raises(RetryRefused, match=f"job {queued.id} is already queued for os"):
        await runner.retry(failed.id)
    with pytest.raises(NotRetryable):
        await runner.retry(retry.id)  # running
    with pytest.raises(NotRetryable):
        await runner.retry(queued.id)
    with pytest.raises(JobNotFound):
        await runner.retry(99)

    gate.set()
    assert (await finished(store, retry.id)).state == "succeeded"
    await finished(store, queued.id)
    with pytest.raises(NotRetryable):
        await runner.retry(retry.id)  # succeeded
    assert [(c.subject, c.sources) for c in executor.calls] == [
        ("os", ["a"]),
        ("os", ["a"]),
        ("os", None),
    ]
    await runner.shutdown()


async def test_a_rag_failure_fails_the_job_with_its_cause():
    runner, store, _ = await make(raising(RagUnavailable()), raising(ValueError("boom")), done())
    rag = await runner.enqueue_index("os", None, "default")
    odd = await runner.enqueue_index("db", None, "default")
    ok = await runner.enqueue_index("ml", None, "default")
    got = await finished(store, rag.id)
    assert (got.state, got.error) == ("failed", str(RagUnavailable()))
    got = await finished(store, odd.id)
    assert (got.state, got.error) == ("failed", "unexpected error (ValueError)")
    # The worker survives both and runs the next job.
    assert (await finished(store, ok.id)).state == "succeeded"
    await runner.shutdown()


async def test_an_unexpected_index_error_keeps_only_its_kind(caplog):
    broken = OperationalError(
        "INSERT INTO chunks VALUES (?)", ("CANARY-NAME.pdf",), sqlite3.OperationalError("locked")
    )
    runner, store, _ = await make(raising(broken))
    job = await runner.enqueue_index("os", None, "default")
    got = await finished(store, job.id)
    await runner.shutdown()
    assert got.error == "unexpected error (OperationalError)"
    assert "OperationalError" in caplog.text
    for text in ("INSERT", "CANARY"):
        assert text not in caplog.text


async def test_one_files_failure_never_aborts_the_job():
    async def step(call: Call) -> IndexRun:
        for o in (outcome("a.pdf"), outcome("b.pdf", "failed"), outcome("c.pdf")):
            await call.on_outcome(o)
        return result(call.subject)

    runner, store, _ = await make(step)
    job = await runner.enqueue_index("os", None, "default")
    assert (await finished(store, job.id)).state == "succeeded"
    items = await store.items(job.id)
    assert [(o.relative_path, o.status) for o in items] == [
        ("a.pdf", "indexed"),
        ("b.pdf", "failed"),
        ("c.pdf", "indexed"),
    ]
    await runner.shutdown()


async def test_active_never_reports_a_finished_job():
    seen = []

    class Peeking(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            await super().save(job)
            if job.state in FINISHED:
                seen.append(runner.active(job.subject))

    store = Peeking()
    runner, _, _ = await make(done(), store=store)
    job = await runner.enqueue_index("os", None, "default")
    await finished(store, job.id)
    assert seen == [None]
    await runner.shutdown()


async def test_active_sees_a_job_while_the_worker_starts_it():
    seen = []

    class Peeking(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            if job.state == "running":
                seen.append(runner.active(job.subject))
            await super().save(job)

    store = Peeking()
    runner, _, _ = await make(done(), store=store)
    job = await runner.enqueue_index("os", None, "default")
    await finished(store, job.id)
    assert seen == [("os", job.id, "running")]
    await runner.shutdown()


async def test_requests_after_shutdown_are_refused_by_name():
    runner, store, _ = await make(raising(RagUnavailable()))
    failed = await runner.enqueue_index("os", None, "default")
    await finished(store, failed.id)
    await runner.shutdown()
    with pytest.raises(CoreStopping, match="Groundly is stopping"):
        await runner.enqueue_index("db", None, "default")
    with pytest.raises(CoreStopping):
        await runner.retry(failed.id)
    assert [j.id for j in await store.recent()] == [failed.id]


async def test_core_runs_jobs_through_the_mediator(core, tmp_path):
    app, _client = core
    FileRegistry(tmp_path / "home").write_manifest(Manifest("ghost", None, "t"))
    (tmp_path / "home/subjects/ghost/sources.toml").write_text("[[sources]\n")
    async with app.state.dishka_container() as request:
        mediator = await request.get(Mediator)
        with pytest.raises(SubjectNotFound):
            await mediator.send(EnqueueIndex("nobody", None))
        job = (await mediator.send(EnqueueIndex("ghost", None))).job
        for _ in range(200):
            listed, items = await mediator.send(GetJob(job.id))
            got = listed.job
            if got.state in FINISHED:
                break
            await asyncio.sleep(0.01)
        assert (got.state, items) == ("failed", [])
        assert "sources.toml" in got.error
        assert [j.job.id for j in await mediator.send(ListJobs())] == [job.id]
        assert (await mediator.send(CancelJob(job.id))).state == "failed"
        retry = await mediator.send(RetryJob(job.id))
        assert retry.retry_of == job.id
        with pytest.raises(JobNotFound):
            await mediator.send(GetJob(99))


async def test_a_start_that_cannot_be_recorded_leaves_the_job_queued_and_runnable(monkeypatch):
    from groundly_server.modules.jobs import application

    monkeypatch.setattr(application, "_START_RETRY_SECONDS", 0.01)
    failures = []

    class Flaky(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            if job.state == "running" and not failures:
                failures.append(job.id)
                raise OSError("disk I/O error")
            await super().save(job)

    store = Flaky()
    gate = asyncio.Event()
    runner, _, executor = await make(blocked(gate), done(), store=store)
    first = await runner.enqueue_index("os", None, "default")
    for _ in range(100):
        if failures:
            break
        await asyncio.sleep(0.01)
    # jobs.db and the runner agree: still queued, so a request joins it and remove refuses.
    assert (await store.get(first.id)).state == "queued"
    assert runner.active("os") == ("os", first.id, "queued")
    assert (await runner.enqueue_index("os", ["a"], "default")).id == first.id
    second = await runner.enqueue_index("db", None, "default")
    await executor.next_call()
    gate.set()
    assert (await finished(store, first.id)).state == "succeeded"
    assert (await finished(store, second.id)).state == "succeeded"
    await runner.shutdown()


async def test_a_job_cannot_be_admitted_while_its_subject_is_removed(tmp_path):
    from groundly_server.modules.jobs.application import EnqueueIndexHandler
    from groundly_server.modules.subjects import RemoveSubject
    from groundly_server.modules.subjects.application import RemoveSubjectHandler

    registry = FileRegistry(tmp_path / "home")
    registry.write_manifest(Manifest("os", None, "t"))
    dropping, release = asyncio.Event(), asyncio.Event()

    class SlowDrop:
        async def drop(self, subject):
            dropping.set()
            await release.wait()

    runner, store, executor = await make(done())
    remove = asyncio.create_task(
        RemoveSubjectHandler(registry, SlowDrop(), runner).handle(RemoveSubject("os"))
    )
    await dropping.wait()
    subjects = SubjectCatalog(registry, InMemorySubjectStore())
    enqueue = asyncio.create_task(
        EnqueueIndexHandler(runner, subjects, _AnyFolder(), _Presets()).handle(EnqueueIndex("os"))
    )
    await asyncio.sleep(0.05)
    assert not enqueue.done()  # it waits for the removal instead of racing it
    release.set()
    await remove
    with pytest.raises(SubjectNotFound):
        await enqueue
    assert executor.calls == [] and await store.recent() == []
    await runner.shutdown()


async def test_retry_is_refused_once_the_subject_is_gone(tmp_path):
    from groundly_server.modules.jobs.application import RetryJobHandler

    registry = FileRegistry(tmp_path / "home")
    runner, store, _ = await make(raising(RagUnavailable()))
    failed = await runner.enqueue_index("os", None, "default")
    await finished(store, failed.id)
    with pytest.raises(SubjectNotFound):
        subjects = SubjectCatalog(registry, InMemorySubjectStore())
        await RetryJobHandler(runner, store, subjects).handle(RetryJob(failed.id))
    assert [j.id for j in await store.recent()] == [failed.id]
    await runner.shutdown()


async def test_a_job_that_cannot_be_read_at_start_stays_queued_and_runs_later(monkeypatch):
    from groundly_server.modules.jobs import application

    monkeypatch.setattr(application, "_START_RETRY_SECONDS", 0.01)
    failures = []

    class Flaky(InMemoryJobStore):
        async def get(self, job_id: int) -> Job | None:
            # only the worker's read at start fails, never enqueue's own
            if not failures and sys._getframe(1).f_code.co_name == "_run":
                failures.append(job_id)
                raise OSError("database is locked")
            return await super().get(job_id)

    store = Flaky()
    runner, _, _ = await make(done(), store=store)
    first = await runner.enqueue_index("os", None, "default")
    assert (await finished(store, first.id)).state == "succeeded"
    assert failures == [first.id]
    await runner.shutdown()


async def test_running_and_queued_reflect_queue_activity():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    assert runner.running() is None
    assert runner.queued() == 0

    first = await runner.enqueue_index("os", None, "default")
    await executor.next_call()
    second = await runner.enqueue_index("db", None, "default")
    assert runner.running() == (first.id, "os")
    assert runner.queued() == 1

    gate.set()
    assert (await finished(store, second.id)).state == "succeeded"
    assert runner.running() is None
    assert runner.queued() == 0
    await runner.shutdown()


async def test_shutdown_propagating_cancelled_error_clears_current_and_marks_span_interrupted(
    tmp_path,
):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    try:

        async def cancelling_step(_call: Call) -> IndexRun:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        runner, store, executor = await make(cancelling_step)
        job = await runner.enqueue_index("os", None, "default")
        await executor.next_call()
        assert runner._current is not None

        await runner.shutdown()
        assert runner._current is None
        assert runner.running() is None
        got = await store.get(job.id)
        assert got is not None and (got.state, got.reason) == ("interrupted", SERVER_STOPPED)
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as conn:
        rows = conn.execute("select name, attributes from spans where name = 'job'").fetchall()
    assert len(rows) == 1
    assert json.loads(rows[0][1])["groundly.outcome"] == "interrupted"


async def test_clear_cache_and_job_start_serialize_via_admission(tmp_path):
    from groundly_contracts.api import CacheClearResult, CacheUsage
    from groundly_server.modules.system import ClearCache
    from groundly_server.modules.system.application import ClearCacheHandler

    registry = FileRegistry(tmp_path / "home")
    registry.write_manifest(Manifest("os", None, "t"))
    registry.write_manifest(Manifest("db", None, "t"))
    subjects = SubjectCatalog(registry, InMemorySubjectStore())

    clearing, release_clear = asyncio.Event(), asyncio.Event()

    class SlowCacheAdmin:
        async def list_cache(self, targets):
            raise AssertionError("not called")

        async def clear_cache(self, targets):
            clearing.set()
            await release_clear.wait()
            return CacheClearResult(
                cleared=[CacheUsage(subject=s, entries=1, bytes=10) for s in targets],
                failures={},
            )

    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())

    # 1. Clear holds admission("os") across worker I/O without holding JobRunner._lock:
    #    a queued job for "os" cannot transition to running until clear releases admission,
    #    while enqueueing for "db" is not blocked.
    clear_task = asyncio.create_task(
        ClearCacheHandler(SlowCacheAdmin(), subjects, runner).handle(ClearCache(subject="os"))
    )
    await clearing.wait()
    job_os = await runner.enqueue_index("os", None, "default")
    await asyncio.sleep(0.05)
    assert executor.calls == []  # _run is waiting on admission("os")
    job_db = await runner.enqueue_index("db", None, "default")  # JobRunner._lock is free
    assert job_db.state == "queued"

    release_clear.set()
    res = await clear_task
    assert res.cleared[0].subject == "os"

    await executor.next_call()  # now "os" runs
    assert runner.running() == (job_os.id, "os")

    # 2. While "os" is running, ClearCache refuses before touching worker I/O
    with pytest.raises(SubjectBusy):
        await ClearCacheHandler(SlowCacheAdmin(), subjects, runner).handle(
            ClearCache(all_subjects=True)
        )

    gate.set()
    assert (await finished(store, job_db.id)).state == "succeeded"
    await runner.shutdown()


async def test_an_import_job_runs_through_the_importer_with_its_path_and_replace():
    importer = ScriptedImporter()
    runner, store, executor = await make(importer=importer)
    job = await runner.enqueue_import("os", "/b/os.zip", True)
    assert (job.kind, job.sources) == ("import", None)
    assert job.params == {"path": "/b/os.zip", "replace": True}
    assert (await finished(store, job.id)).state == "succeeded"
    assert importer.calls == [("os", "/b/os.zip", True)] and executor.calls == []
    await runner.shutdown()


@pytest.mark.parametrize("end", ["succeeded", "failed", "cancelled", "interrupted"])
async def test_the_progress_of_an_import_is_shown_until_it_ends(end):
    gate = asyncio.Event()

    async def step(cancel):
        importer.on_progress(3, 10)
        await gate.wait()
        if end == "failed":
            raise JobFailed("broken")
        return cancel.is_set()

    importer = ScriptedImporter(step)
    runner, store, _ = await make(importer=importer)
    job = await runner.enqueue_import("os", "/b/os.zip", False)
    await asyncio.wait_for(importer.entered.wait(), 5)
    assert runner.progress() == {job.id: (3, 10)}
    for listed in (
        (await GetJobHandler(store, runner).handle(GetJob(job.id)))[0],
        *await ListJobsHandler(store, runner).handle(ListJobs()),
    ):
        assert listed.job.progress == (3, 10)
    if end == "cancelled":
        assert (await runner.cancel(job.id)).progress == (3, 10)
    if end == "interrupted":
        await runner.shutdown()
    gate.set()
    await finished(store, job.id)
    ended, _ = await GetJobHandler(store, runner).handle(GetJob(job.id))
    assert (ended.job.state, ended.job.progress) == (end, None)
    await runner.shutdown()


async def test_an_import_on_a_runner_without_an_importer_fails():
    runner, store, _ = await make()
    job = await runner.enqueue_import("os", "/b/os.zip", False)
    assert (await finished(store, job.id)).error == "import is not available"
    await runner.shutdown()


async def test_an_import_is_never_merged():
    gate = asyncio.Event()

    async def step(_cancel):
        await gate.wait()
        return False

    runner, store, executor = await make(blocked(gate), importer=ScriptedImporter(step))
    await runner.enqueue_index("db", None, "default")
    await executor.next_call()
    queued = await runner.enqueue_index("os", None, "default")
    with pytest.raises(SubjectBusy, match=f"os has job {queued.id} queued"):
        await runner.enqueue_import("os", "/b", False)
    waiting = await runner.enqueue_import("ml", "/b", False)
    with pytest.raises(SubjectBusy, match=f"ml has job {waiting.id} queued"):
        await runner.enqueue_import("ml", "/b", False)
    assert len(store.jobs) == 3
    gate.set()
    await finished(store, waiting.id)
    await runner.shutdown()


async def test_an_index_request_is_refused_while_an_import_is_queued_or_running(tmp_path):
    from groundly_server.modules.jobs.application import EnqueueIndexHandler, RetryJobHandler

    home = tmp_path / "home"
    registry = FileRegistry(home)
    registry.write_manifest(Manifest("os", None, "t"))
    folder = tmp_path / "notes"
    folder.mkdir()
    gate = asyncio.Event()

    async def step(_cancel):
        await gate.wait()
        return False

    importer = ScriptedImporter(step)
    runner, store, _ = await make(raising(RagUnavailable()), blocked(gate), importer=importer)
    subjects = SubjectCatalog(registry, InMemorySubjectStore())
    enqueue = EnqueueIndexHandler(runner, subjects, _AnyFolder(), _Presets())
    old = await runner.enqueue_index("os", None, "default")
    await finished(store, old.id)
    await runner.enqueue_index("db", None, "default")  # holds the lane, so the imports stay queued

    async def refused(subject: str, job_id: int, state: str) -> None:
        for command in (EnqueueIndex(subject), EnqueueIndex(subject, folder=str(folder))):
            with pytest.raises(SubjectBusy, match=f"{subject} has job {job_id} {state}"):
                await enqueue.handle(command)

    new = await runner.enqueue_import("new", "/b", False)
    queued = await runner.enqueue_import("os", "/b", True)
    await refused("new", new.id, "queued")
    await refused("os", queued.id, "queued")
    with pytest.raises(SubjectBusy, match=f"job {queued.id} queued"):
        await RetryJobHandler(runner, store, subjects).handle(RetryJob(old.id))
    with pytest.raises(SubjectBusy):
        await runner.retry(old.id)
    gate.set()
    await finished(store, queued.id)
    assert not (home / "subjects/new").exists()
    assert not (home / "subjects/os/sources.toml").exists()

    gate.clear()
    importer.entered.clear()
    running = await runner.enqueue_import("os", "/b", True)
    await asyncio.wait_for(importer.entered.wait(), 2)
    await refused("os", running.id, "running")
    assert not (home / "subjects/os/sources.toml").exists()
    gate.set()
    await finished(store, running.id)
    await runner.shutdown()


async def test_index_requests_still_merge_and_so_do_their_folders():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    await runner.enqueue_index("os", None, "default")
    await executor.next_call()
    queued = await runner.enqueue_index("os", ["a"], "default", mirror={"a": "/x"})
    await runner.enqueue_index("os", ["b"], "default", mirror={"b": "/y"})
    await runner.enqueue_index("os", ["c"], "default")
    await runner.enqueue_index("os", ["a"], "default", mirror={"a": "/z"})
    assert (await store.get(queued.id)).params == {
        "index": "default",
        "mirror": {"a": "/z", "b": "/y"},
    }
    gate.set()
    await finished(store, queued.id)
    assert executor.calls[0].mirror is None
    assert executor.calls[1].mirror == {"a": "/z", "b": "/y"}
    await runner.shutdown()


async def test_a_retry_keeps_the_kind_and_the_parameters():
    async def broken(_cancel):
        raise JobFailed("no")

    importer = ScriptedImporter(broken)
    runner, store, executor = await make(raising(RagUnavailable()), done(), importer=importer)
    for job in (
        await runner.enqueue_index("os", ["a"], "default", mirror={"a": "/x"}),
        await runner.enqueue_import("db", "/b", True),
    ):
        await finished(store, job.id)
        again = await runner.retry(job.id)
        assert (again.kind, again.sources, again.params, again.retry_of) == (
            job.kind,
            job.sources,
            job.params,
            job.id,
        )
        await finished(store, again.id)
    assert [c.mirror for c in executor.calls] == [{"a": "/x"}] * 2
    assert importer.calls == [("db", "/b", True)] * 2
    await runner.shutdown()


async def test_an_import_retry_needs_no_existing_subject_and_refuses_an_existing_one(tmp_path):
    from groundly_server.modules.jobs.application import RetryJobHandler

    async def broken(_cancel):
        raise JobFailed("no")

    registry = FileRegistry(tmp_path / "home")
    runner, store, _ = await make(importer=ScriptedImporter(broken))
    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))
    keeping = await runner.enqueue_import("os", "/b", False)
    replacing = await runner.enqueue_import("db", "/b", True)
    await finished(store, replacing.id)

    again = await handler.handle(RetryJob(keeping.id))
    assert (again.kind, again.retry_of) == ("import", keeping.id)
    await finished(store, again.id)

    registry.write_manifest(Manifest("os", None, "t"))
    registry.write_manifest(Manifest("db", None, "t"))
    before = len(store.jobs)
    with pytest.raises(SubjectExists) as refused:
        await handler.handle(RetryJob(keeping.id))
    assert str(refused.value) == (
        "os already exists — import it under another name with `--as`, "
        "or replace it with `--replace`"
    )
    assert len(store.jobs) == before
    with pytest.raises(ReplaceRetryRefused) as refused:
        await handler.handle(RetryJob(replacing.id))
    assert str(refused.value) == (
        f"db exists, and retrying job {replacing.id} would replace it and delete its test "
        "history — run `groundly import <file> --as db --replace`"
    )
    assert len(store.jobs) == before

    registry.remove("db")  # with no subject there is nothing to delete
    again = await handler.handle(RetryJob(replacing.id))
    assert again.params == {"path": "/b", "replace": True}
    await finished(store, again.id)
    await runner.shutdown()


async def test_an_import_retry_refusal_never_names_a_damaged_manifest_name(tmp_path):
    from groundly_server.modules.jobs.application import RetryJobHandler

    async def broken(_cancel):
        raise JobFailed("no")

    registry = FileRegistry(tmp_path / "home")
    runner, store, _ = await make(importer=ScriptedImporter(broken))
    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))
    keeping = await runner.enqueue_import("os", "/b", False)
    replacing = await runner.enqueue_import("db", "/b", True)
    await finished(store, replacing.id)
    for name in ("os", "db"):
        registry.write_manifest(Manifest(name, None, "t"))
        manifest = tmp_path / "home/subjects" / name / "manifest.json"
        manifest.write_text(manifest.read_text().replace(f'"{name}"', '"other"'))

    with pytest.raises(SubjectExists, match="^os already exists — "):
        await handler.handle(RetryJob(keeping.id))
    with pytest.raises(ReplaceRetryRefused, match="^db exists.*--as db --replace`$"):
        await handler.handle(RetryJob(replacing.id))
    await runner.shutdown()


async def test_an_import_retry_refusal_cuts_a_long_name(tmp_path):
    from groundly_server.modules.jobs.application import RetryJobHandler

    async def broken(_cancel):
        raise JobFailed("no")

    name = "a" * 255
    registry = FileRegistry(tmp_path / "home")
    runner, store, _ = await make(importer=ScriptedImporter(broken))
    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))
    job = await runner.enqueue_import(name, "/b", True)
    await finished(store, job.id)
    registry.write_manifest(Manifest(name, None, "t"))
    with pytest.raises(ReplaceRetryRefused, match=r"--as a{80}\.\.\. --replace`$") as refused:
        await handler.handle(RetryJob(job.id))
    assert "a" * 81 not in str(refused.value)
    await runner.shutdown()


async def test_an_import_retry_for_a_busy_subject_is_refused_as_busy(tmp_path):
    from groundly_server.modules.jobs.application import RetryJobHandler

    async def broken(_cancel):
        raise JobFailed("no")

    gate = asyncio.Event()
    registry = FileRegistry(tmp_path / "home")
    registry.write_manifest(Manifest("os", None, "t"))
    runner, store, _ = await make(blocked(gate), done(), importer=ScriptedImporter(broken))
    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))
    failed = await runner.enqueue_import("os", "/b", False)
    await finished(store, failed.id)
    await runner.enqueue_index("db", None, "default")
    queued = await runner.enqueue_index("os", None, "default")
    with pytest.raises(SubjectBusy, match=f"job {queued.id} queued"):
        await runner.retry(failed.id)
    with pytest.raises(SubjectBusy):
        await handler.handle(RetryJob(failed.id))
    with pytest.raises(NotRetryable):  # not "busy": a queued job was never retryable
        await handler.handle(RetryJob(queued.id))
    gate.set()
    await finished(store, queued.id)
    await runner.shutdown()


async def test_a_job_failed_is_recorded_with_its_cause():
    async def broken(_cancel):
        raise JobFailed("the bundle is gone")

    runner, store, _ = await make(importer=ScriptedImporter(broken))
    job = await runner.enqueue_import("os", "/b", False)
    got = await finished(store, job.id)
    assert (got.state, got.error) == ("failed", "the bundle is gone")
    await runner.shutdown()


async def test_an_import_cancelled_while_running_reads_cancelled():
    async def step(cancel):
        await cancel.wait()
        return True

    importer = ScriptedImporter(step)
    runner, store, _ = await make(importer=importer)
    job = await runner.enqueue_import("os", "/b", False)
    await asyncio.wait_for(importer.entered.wait(), 2)
    await runner.cancel(job.id)
    assert (await finished(store, job.id)).state == "cancelled"
    await runner.shutdown()


async def test_a_stopped_core_leaves_a_running_import_interrupted():
    async def step(_cancel):
        await asyncio.Event().wait()
        return False

    importer = ScriptedImporter(step)
    runner, store, _ = await make(importer=importer)
    job = await runner.enqueue_import("os", "/b", False)
    await asyncio.wait_for(importer.entered.wait(), 2)
    await runner.shutdown()
    got = await store.get(job.id)
    assert (got.state, got.reason) == ("interrupted", SERVER_STOPPED)


# A disk that ignores case holds apd and APD in one folder, so the jobs hold them as one subject.


@pytest.mark.parametrize("state", ["queued", "running"])
async def test_a_subject_is_busy_under_any_spelling_and_is_named_as_it_exists(state):
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), blocked(gate), importer=ScriptedImporter())
    if state == "queued":
        await runner.enqueue_index("db", None, "default")  # holds the lane
    job = await runner.enqueue_index("apd", None, "default")
    if state == "running":
        await executor.next_call()
    before = len(store.jobs)
    for request in (
        runner.enqueue_index("APD", None, "default"),
        runner.enqueue_import("APD", "/b", True),
    ):
        with pytest.raises(SubjectBusy, match=f"^apd has job {job.id} {state}"):
            await request
    assert runner.active("Apd") == ("apd", job.id, state)
    assert runner.admission("APD") is runner.admission("apd")
    assert len(store.jobs) == before
    gate.set()
    await finished(store, job.id)
    assert runner.active("APD") is None and runner.queued() == 0
    await runner.shutdown()


async def test_two_first_imports_differing_only_in_case_do_not_both_run():
    importer = ScriptedImporter()
    runner, store, _ = await make(importer=importer)
    first = await runner.enqueue_import("apd", "/b", False)
    with pytest.raises(SubjectBusy, match=f"^apd has job {first.id}"):
        await runner.enqueue_import("APD", "/b", False)
    await finished(store, first.id)
    assert importer.calls == [("apd", "/b", False)]
    await runner.shutdown()


async def test_a_cancelled_queued_job_frees_every_spelling():
    gate = asyncio.Event()
    runner, store, _ = await make(blocked(gate), done())
    await runner.enqueue_index("db", None, "default")
    queued = await runner.enqueue_index("apd", None, "default")
    await runner.cancel(queued.id)
    assert runner.active("APD") is None
    again = await runner.enqueue_index("APD", None, "default")
    gate.set()
    assert (await finished(store, again.id)).state == "succeeded"
    await runner.shutdown()


async def test_clearing_every_cache_takes_one_admission_for_two_spellings():
    """A disk that tells case apart can hold both; their one lock must not be taken twice."""
    from groundly_server.modules.system import ClearCache
    from groundly_server.modules.system.application import ClearCacheHandler

    class Subjects:
        def names(self):
            return ["APD", "apd"]

    class Cache:
        async def clear_cache(self, targets):
            return list(targets)

    runner, _, _ = await make()
    handler = ClearCacheHandler(Cache(), Subjects(), runner)
    cleared = await asyncio.wait_for(handler.handle(ClearCache(all_subjects=True)), 2)
    assert cleared == ["APD", "apd"]
    await runner.shutdown()


# `index --copy` without --name refreshes a copy only from the folder it was last made from.


class _Copies:
    """`index --copy` of folders named `notes` into the subject os."""

    def __init__(self, tmp_path, runner, store):
        self.registry = FileRegistry(tmp_path / "home")
        self.store, self.runner = store, runner
        self.a, self.b = tmp_path / "year1/notes", tmp_path / "year2/notes"
        for folder in (self.a, self.b):
            folder.mkdir(parents=True)

    async def copy(self, folder, name=None, runner=None):
        from groundly_server.modules.jobs.application import EnqueueIndexHandler

        subjects = SubjectCatalog(self.registry, InMemorySubjectStore())
        command = EnqueueIndex("os", folder=str(folder), name=name, copy=True)
        return (
            await EnqueueIndexHandler(
                runner or self.runner, subjects, _AnyFolder(), _Presets()
            ).handle(command)
        ).job

    async def run(self, folder, name=None):
        return await finished(self.store, (await self.copy(folder, name)).id)

    async def refused(self, folder, runner=None):
        sources = self.registry.home / "subjects/os/sources.toml"
        before = sources.read_bytes(), len(self.store.jobs)
        with pytest.raises(CopyFromElsewhere) as refused:
            await self.copy(folder, runner=runner)
        assert "`--name notes`" in str(refused.value)
        assert "`--name <other>`" in str(refused.value)
        assert (sources.read_bytes(), len(self.store.jobs)) == before


async def _fails(_call):
    raise RagUnavailable()


async def test_a_copy_is_refreshed_from_its_own_folder_only_also_after_a_restart(tmp_path):
    runner, store, _ = await make(done(), done())
    copies = _Copies(tmp_path, runner, store)
    await copies.run(copies.a)
    await copies.refused(copies.b)
    await runner.shutdown()

    restarted, _, _ = await make(done(), store=store)
    copies.runner = restarted
    await copies.refused(copies.b)
    assert (await copies.run(copies.a)).state == "succeeded"
    await restarted.shutdown()


async def test_a_queued_copy_is_refreshed_from_its_own_folder_only(tmp_path):
    gate = asyncio.Event()
    runner, store, _ = await make(blocked(gate), done())
    copies = _Copies(tmp_path, runner, store)
    await runner.enqueue_index("db", None, "default")  # holds the lane
    queued = await copies.copy(copies.a)
    await copies.refused(copies.b)
    assert (await copies.copy(copies.a)).id == queued.id
    gate.set()
    await finished(store, queued.id)
    await runner.shutdown()


async def test_a_failed_first_copy_is_run_again_from_its_own_folder_only(tmp_path):
    runner, store, _ = await make(_fails, done())
    copies = _Copies(tmp_path, runner, store)
    assert (await copies.run(copies.a)).state == "failed"
    await copies.refused(copies.b)
    assert (await copies.run(copies.a)).state == "succeeded"
    await runner.shutdown()


async def test_a_name_asked_for_replaces_the_copy_and_its_folder_becomes_the_origin(tmp_path):
    runner, store, _ = await make(done(), done(), done())
    copies = _Copies(tmp_path, runner, store)
    await copies.run(copies.a)
    await copies.run(copies.b, "notes")
    await copies.refused(copies.a)
    assert (await copies.run(copies.b)).state == "succeeded"
    await runner.shutdown()


async def test_after_a_failed_copy_from_another_folder_the_copy_may_hold_either(tmp_path):
    """The mirror runs before the steps that can fail, so neither folder is taken for granted."""
    runner, store, _ = await make(done(), _fails, done())
    copies = _Copies(tmp_path, runner, store)
    await copies.run(copies.a)
    await copies.run(copies.b, "notes")
    await copies.refused(copies.a)
    await copies.refused(copies.b)
    assert (await copies.run(copies.a, "notes")).state == "succeeded"
    await runner.shutdown()


async def test_a_record_older_than_the_subject_is_not_the_copys_origin(tmp_path):
    """A subject removed or replaced since starts with no record of where its copies are from."""
    runner, store, _ = await make(done())
    copies = _Copies(tmp_path, runner, store)
    await copies.run(copies.a)  # recorded at "t"
    copies.registry.write_manifest(Manifest("os", None, "u"))
    await copies.refused(copies.a)
    await runner.shutdown()


class CaseTellingGate:
    """Two subjects whose names differ only in case, as a disk that tells case apart holds them."""

    def __init__(self, *names: str) -> None:
        self.manifests = {name: Manifest(name, None, "") for name in names}

    def manifest(self, subject: str) -> Manifest | None:
        return self.manifests.get(subject)

    def exists(self, subject: str) -> bool:
        return subject in self.manifests

    async def course_index(self, subject: str) -> CourseIndex | None:
        return None

    def link(self, subject, folder, name, copy=False) -> LinkResult:
        return LinkResult("lectures", created=False)


async def test_a_copy_origin_counts_no_job_of_a_subject_spelled_in_another_case(tmp_path):
    from groundly_server.modules.jobs.application import EnqueueIndexHandler

    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir()
    other.mkdir()
    runner, store, _ = await make(done(), done(), done())
    for subject, folder in (("apd", mine), ("APD", other)):
        job = await runner.enqueue_index(
            subject, ["lectures"], "default", mirror={"lectures": str(folder.resolve())}
        )
        await finished(store, job.id)
    enqueue = EnqueueIndexHandler(runner, CaseTellingGate("apd", "APD"), _AnyFolder(), _Presets())
    with pytest.raises(CopyFromElsewhere):
        await enqueue.handle(EnqueueIndex("apd", folder=str(other), copy=True))
    refreshed = await enqueue.handle(EnqueueIndex("apd", folder=str(mine), copy=True))
    await finished(store, refreshed.job.id)
    await runner.shutdown()


def _copy_case(registry: FileRegistry, created_at: str = "") -> None:
    registry.write_manifest(Manifest("os", None, created_at))


async def _retry_rig(tmp_path, *steps):
    from groundly_server.modules.jobs.application import RetryJobHandler

    registry = FileRegistry(tmp_path / "home")
    _copy_case(registry)
    runner, store, _ = await make(*steps)
    handler = RetryJobHandler(runner, store, SubjectCatalog(registry, InMemorySubjectStore()))

    async def copied(folder: str, source: str = "lectures") -> Job:
        job = await runner.enqueue_index(
            "os", [source], "default", mirror={source: str(tmp_path / folder)}
        )
        return await finished(store, job.id)

    return registry, runner, store, handler, copied


async def test_a_retry_never_puts_an_older_folder_over_a_copy(tmp_path):
    failed = raising(RagUnavailable())
    _, runner, store, handler, copied = await _retry_rig(tmp_path, failed, done())
    old = await copied("a")
    await copied("b")
    with pytest.raises(StaleCopyRetry) as refused:
        await handler.handle(RetryJob(old.id))
    assert "`groundly index os <folder> --copy --name lectures`" in str(refused.value)
    assert str(tmp_path) not in str(refused.value)
    assert len(store.jobs) == 2
    await runner.shutdown()


async def test_a_retry_of_a_copy_job_older_than_the_subject_is_refused(tmp_path):
    """No later job asks another folder: the subject's creation time alone refuses it."""
    registry, runner, store, handler, copied = await _retry_rig(tmp_path, raising(RagUnavailable()))
    old = await copied("a")
    _copy_case(registry, "u")  # an import replaced the subject after the job, made at "t"
    with pytest.raises(StaleCopyRetry):
        await handler.handle(RetryJob(old.id))
    assert len(store.jobs) == 1
    await runner.shutdown()


async def test_an_honest_retry_of_a_copy_job_still_runs(tmp_path):
    failed = raising(RagUnavailable())
    steps = (failed, done(), done(), failed, done(), failed, done())
    _, runner, store, handler, copied = await _retry_rig(tmp_path, *steps)

    async def retried(job: Job) -> None:
        again = await handler.handle(RetryJob(job.id))
        assert (again.retry_of, again.params) == (job.id, job.params)
        await finished(store, again.id)

    await retried(await copied("a"))  # the first copy failed
    await copied("a")
    await retried(await copied("a"))  # a failure after a success from the same folder
    await retried(await copied("b"))  # the copy's --name with another folder
    await runner.shutdown()


async def test_a_retry_behind_a_queued_job_without_its_folder_says_to_retry_later():
    gate = asyncio.Event()
    runner, store, executor = await make(raising(RagUnavailable()), blocked(gate), done())
    failed = await runner.enqueue_index("os", ["a"], "default", mirror={"a": "/x"})
    await finished(store, failed.id)
    running = await runner.enqueue_index("os", None, "default")
    for _ in range(2):
        await executor.next_call()
    queued = await runner.enqueue_index("os", None, "default")
    with pytest.raises(RetryRefused) as refused:
        await runner.retry(failed.id)
    assert str(refused.value) == (
        f"job {queued.id} is already queued for os — retry job {failed.id} once it finishes"
    )
    gate.set()
    await finished(store, running.id)
    await finished(store, queued.id)
    await runner.shutdown()


@pytest.mark.parametrize("damaged", [7, "os"])
async def test_a_damaged_manifest_name_neither_breaks_nor_miscounts_a_copys_origin(
    tmp_path, damaged
):
    from groundly_server.modules.jobs.application import EnqueueIndexHandler

    mine = tmp_path / "mine"
    mine.mkdir()
    runner, store, _ = await make(done(), done())
    job = await runner.enqueue_index(
        "apd", ["lectures"], "default", mirror={"lectures": str(mine.resolve())}
    )
    await finished(store, job.id)
    gate = CaseTellingGate("apd")
    gate.manifests["apd"] = Manifest(damaged, None, "")
    enqueue = EnqueueIndexHandler(runner, gate, _AnyFolder(), _Presets())
    refreshed = await enqueue.handle(EnqueueIndex("apd", folder=str(mine), copy=True))
    await finished(store, refreshed.job.id)
    await runner.shutdown()


# Several indexes: what each request takes, and what is refused beside a queued job.


class _Course:
    """The subject apd, in a real subject.db, and a folder to link."""

    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.registry = FileRegistry(self.home)
        self.registry.write_manifest(Manifest("apd", None, "t"))
        self.store = SqlSubjectStore(SubjectDatabase(self.home))
        self.subjects = SubjectCatalog(self.registry, self.store)
        self.folder, self.other = tmp_path / "notes", tmp_path / "labs"
        self.folder.mkdir()
        self.other.mkdir()
        (self.folder / "a.md").write_text("a")

    async def record(self, index: str, active: bool = False) -> None:
        file = Material("notes", "a.md", "s1", 1, 1, None, True, None, 0, None, None)
        await self.store.record_scan("apd", index, index, [file], set())
        if active:
            read = Material("notes", "a.md", "s1", 1, 1, "indexed", True, 1, 1, None, "t")
            await self.store.save("apd", index, [read])

    def indexes(self) -> list[tuple[str, int]]:
        path = self.home / "subjects/apd/subject.db"
        if not path.exists():
            return []
        with sqlite3.connect(path) as c:
            return c.execute("SELECT name, active FROM indexes").fetchall()

    def sources(self) -> bytes | None:
        path = self.home / "subjects/apd/sources.toml"
        return path.read_bytes() if path.exists() else None

    def requests(self, runner, store):
        from groundly_server.modules.jobs.application import (
            EnqueueIndexHandler,
            RetryJobHandler,
        )

        return (
            EnqueueIndexHandler(runner, self.subjects, _AnyFolder(), _Presets()),
            RetryJobHandler(runner, store, self.subjects),
        )


@pytest.mark.parametrize("held", ["running", "cancelling", "active", "run"])
@pytest.mark.parametrize("how", ["named", "retry"])
async def test_another_index_is_queued_beside_a_working_job(tmp_path, held, how):
    from tests.server.test_run_lane import make as make_lanes
    from tests.server.test_run_lane import write

    course, gate = _Course(tmp_path), asyncio.Event()
    if held == "run":
        runner, store, _executor, runs = await make_lanes()
        enqueue, retry = course.requests(runner, store)
        if how == "retry":
            old = await store.add(
                Job(
                    "index",
                    "apd",
                    None,
                    state="failed",
                    created_at="t",
                    params={"index": "default", "mirror": None},
                )
            )
            await course.record("by-line", active=True)
        await write(runner, "apd")
        await runs.next()
    else:
        first = [raising(RagUnavailable())] if how == "retry" else []
        runner, store, executor = await make(*first, blocked(gate), done())
        enqueue, retry = course.requests(runner, store)
        if how == "retry":
            old = await runner.enqueue_index("apd", None, "default")
            await finished(store, old.id)
            await executor.next_call()
        if held == "active":
            await course.record("by-line", active=True)
        else:
            job = await runner.enqueue_index("apd", None, "by-line")
            await executor.next_call()
            if held == "cancelling":
                assert (await runner.cancel(job.id)).state == "cancelling"

    if how == "retry":
        queued = await retry.handle(RetryJob(old.id))
    else:
        queued = (
            await enqueue.handle(EnqueueIndex("apd", folder=str(course.folder), index="default"))
        ).job
    assert queued.params == {"index": "default", "mirror": None}
    gate.set()
    await runner.shutdown()


@pytest.mark.parametrize("how", ["named", "plain", "retry"])
async def test_another_index_is_refused_while_one_is_queued(tmp_path, how):
    course, gate = _Course(tmp_path), asyncio.Event()
    first = [raising(RagUnavailable())] if how == "retry" else []
    runner, store, executor = await make(*first, blocked(gate), done())
    enqueue, retry = course.requests(runner, store)
    if how == "retry":
        old = await runner.enqueue_index("apd", None, "default")
        await finished(store, old.id)
        await executor.next_call()
    if how == "plain":
        await course.record("default", active=True)
    await runner.enqueue_index("db", None, "default")  # holds the lane
    await executor.next_call()
    queued = await runner.enqueue_index("apd", None, "by-line")
    before = course.sources(), len(store.jobs), course.indexes()

    if how == "retry":
        with pytest.raises(OtherIndexQueued) as refused:
            await retry.handle(RetryJob(old.id))
        assert str(refused.value) == (
            f"job {queued.id} is already queued for the index `by-line` of apd — "
            f"retry job {old.id} once it finishes"
        )
    elif how == "plain":
        with pytest.raises(OtherIndexQueued) as refused:
            await enqueue.handle(EnqueueIndex("apd"))
        assert str(refused.value) == (
            f"job {queued.id} is already queued for the index `by-line` of apd — "
            "try again once it finishes"
        )
    else:
        for copy in (False, True):
            with pytest.raises(OtherIndexQueued) as refused:
                await enqueue.handle(
                    EnqueueIndex("apd", folder=str(course.folder), copy=copy, index="default")
                )
            assert str(refused.value) == (
                f"job {queued.id} is already queued for the index `by-line` of apd — "
                "try again once it finishes"
            )
    assert (course.sources(), len(store.jobs), course.indexes()) == before
    assert not (course.home / "subjects/apd/materials").exists()
    gate.set()
    await runner.shutdown()


async def test_a_retry_beside_a_queued_job_of_its_index_is_refused_as_before(tmp_path):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, executor = await make(raising(RagUnavailable()), blocked(gate), done())
    _enqueue, retry = course.requests(runner, store)
    old = await runner.enqueue_index("apd", None, "by-line")
    await finished(store, old.id)
    await executor.next_call()
    await runner.enqueue_index("db", None, "default")  # holds the lane
    await executor.next_call()
    await runner.enqueue_index("apd", None, "by-line")
    with pytest.raises(RetryRefused):
        await retry.handle(RetryJob(old.id))
    gate.set()
    await runner.shutdown()


async def test_a_plain_request_takes_the_queued_index_before_the_running_one(tmp_path):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    enqueue, _retry = course.requests(runner, store)
    await runner.enqueue_index("apd", None, "by-line")
    await executor.next_call()
    queued = await runner.enqueue_index("apd", None, "default")
    joined = (await enqueue.handle(EnqueueIndex("apd"))).job
    assert joined.id == queued.id and joined.params == {"index": "default", "mirror": None}
    gate.set()
    await finished(store, queued.id)
    await runner.shutdown()


async def test_the_courses_own_index_by_name_is_a_plain_request(tmp_path):
    course = _Course(tmp_path)
    await course.record("by-line", active=True)
    runner, store, executor = await make(done())
    enqueue, _retry = course.requests(runner, store)
    job = (await enqueue.handle(EnqueueIndex("apd", index="by-line"))).job
    assert (await finished(store, job.id)).state == "succeeded"
    assert executor.calls[0].index == "by-line"
    await runner.shutdown()


@pytest.mark.parametrize(
    ("state", "index"),
    [
        ("active", "by-line"),
        ("unfinished", "by-line"),
        ("recorded", "by-line"),
        ("nothing", "default"),
    ],
)
async def test_which_index_a_plain_request_takes(tmp_path, state, index):
    course, gate = _Course(tmp_path), asyncio.Event()
    if state in ("active", "recorded"):
        await course.record("by-line", active=state == "active")
    runner, store, executor = await make(blocked(gate), done())
    enqueue, _retry = course.requests(runner, store)
    if state == "unfinished":
        await runner.enqueue_index("apd", None, "by-line")
        await executor.next_call()
    job = (await enqueue.handle(EnqueueIndex("apd"))).job
    assert job.params == {"index": index, "mirror": None}
    gate.set()
    await finished(store, job.id)
    assert {call.index for call in executor.calls} == {index}
    await runner.shutdown()


async def test_an_import_or_a_run_names_no_index():
    from tests.server.test_run_lane import make as make_lanes
    from tests.server.test_run_lane import write

    runner, _, _, runs = await make_lanes()
    await write(runner, "os")
    await runs.next()
    await runner.enqueue_import("db", "/b", False)
    assert await runner.pending_index("os") is None
    assert await runner.pending_index("db") is None
    await runner.shutdown()


async def test_a_plain_request_joins_the_index_just_asked_for(tmp_path):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    enqueue, _retry = course.requests(runner, store)
    await runner.enqueue_index("db", None, "default")  # holds the lane
    await executor.next_call()
    named = await enqueue.handle(EnqueueIndex("apd", folder=str(course.folder), index="by-line"))
    plain = await enqueue.handle(EnqueueIndex("apd"))
    assert plain.job.id == named.job.id and len(store.jobs) == 2
    assert plain.job.params == {"index": "by-line", "mirror": None}
    gate.set()
    await finished(store, named.job.id)
    assert executor.calls[1].index == "by-line"
    await runner.shutdown()


async def test_a_joined_job_keeps_its_index_and_takes_the_folder(tmp_path):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    enqueue, _retry = course.requests(runner, store)
    await runner.enqueue_index("db", None, "default")  # holds the lane
    await executor.next_call()
    queued = (await enqueue.handle(EnqueueIndex("apd", index="by-line"))).job
    copying = EnqueueIndex("apd", folder=str(course.folder), copy=True)
    joined = (await enqueue.handle(copying)).job
    mirrored = {"index": "by-line", "mirror": {"notes": str(course.folder.resolve())}}
    assert joined.id == queued.id and joined.params == mirrored
    assert (await enqueue.handle(EnqueueIndex("apd"))).job.params == mirrored
    gate.set()
    await finished(store, queued.id)
    await runner.shutdown()


async def test_a_retry_keeps_its_index(tmp_path):
    course = _Course(tmp_path)
    runner, store, executor = await make(raising(RagUnavailable()), done())
    _enqueue, retry = course.requests(runner, store)
    old = await runner.enqueue_index("apd", None, "by-line")
    await finished(store, old.id)
    again = await retry.handle(RetryJob(old.id))
    assert again.params == {"index": "by-line", "mirror": None}
    await finished(store, again.id)
    assert [c.index for c in executor.calls] == ["by-line"] * 2
    await runner.shutdown()


@pytest.mark.parametrize("params", [None, {"mirror": {"notes": "/x"}}])
async def test_a_stored_job_without_an_index_is_default(params):
    store = InMemoryJobStore()
    old = Job("index", "apd", None, created_at="t", params=params, state="failed")
    await store.add(old)
    runner, store, executor = await make(done(), store=store)
    again = await runner.retry(old.id)
    assert again.params == {"index": "default", "mirror": (params or {}).get("mirror")}
    await finished(store, again.id)
    assert executor.calls[0].index == "default"
    await runner.shutdown()


async def test_a_copy_after_a_plain_run_finds_its_origin(tmp_path):
    course = _Course(tmp_path)
    runner, store, _ = await make(done(), done(), done())
    enqueue, _retry = course.requests(runner, store)
    for command in (
        EnqueueIndex("apd", folder=str(course.folder), copy=True),
        EnqueueIndex("apd"),  # stored with "mirror": None
        EnqueueIndex("apd", folder=str(course.folder), copy=True),
    ):
        await finished(store, (await enqueue.handle(command)).job.id)
    await runner.shutdown()


@pytest.mark.parametrize("state", ["queued", "running"])
async def test_an_ended_job_no_longer_names_an_index(tmp_path, state):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, executor = await make(blocked(gate, stopped=True), done())
    enqueue, _retry = course.requests(runner, store)
    if state == "queued":
        await runner.enqueue_index("db", None, "default")  # holds the lane
        await executor.next_call()
    job = await runner.enqueue_index("apd", None, "by-line")
    if state == "running":
        await executor.next_call()
    await runner.cancel(job.id)
    if state == "running":
        gate.set()
        assert (await finished(store, job.id)).state == "cancelled"
    accepted = (await enqueue.handle(EnqueueIndex("apd", index="default"))).job
    gate.set()
    await finished(store, accepted.id)
    await runner.shutdown()


@pytest.mark.parametrize(
    ("replace", "refusal"), [(False, SubjectExists), (True, ReplaceRetryRefused)]
)
async def test_a_retried_import_keeps_its_refusal(tmp_path, replace, refusal):
    async def broken(_cancel):
        raise JobFailed("no")

    course = _Course(tmp_path)
    await course.record("by-line", active=True)
    runner, store, _ = await make(importer=ScriptedImporter(broken))
    _enqueue, retry = course.requests(runner, store)
    job = await runner.enqueue_import("apd", "/b", replace)
    await finished(store, job.id)
    with pytest.raises(refusal):
        await retry.handle(RetryJob(job.id))
    await runner.shutdown()


async def test_two_first_requests_at_once_queue_one_index(tmp_path):
    course, gate = _Course(tmp_path), asyncio.Event()
    runner, store, _ = await make(blocked(gate))
    enqueue, _retry = course.requests(runner, store)
    outcomes = await asyncio.gather(
        enqueue.handle(EnqueueIndex("apd", folder=str(course.folder), index="by-line")),
        enqueue.handle(EnqueueIndex("apd", folder=str(course.other), index="default")),
        return_exceptions=True,
    )
    assert sum(isinstance(o, OtherIndexQueued) for o in outcomes) == 1
    assert len(store.jobs) == 1 and len(course.registry.sources("apd")) == 1
    gate.set()
    await runner.shutdown()


NAMED, OTHER, PLAIN = ("named", "by-line"), ("named", "default"), ("plain",)
CANCEL, SCAN, FILE, END, RETRY = ("cancel",), ("scan",), ("file",), ("end",), ("retry",)


@pytest.mark.parametrize(
    "order",
    [
        # cancelled before the scan: the other index is free again
        [NAMED, OTHER, CANCEL, END, OTHER, FILE, END, NAMED, RETRY],
        # cancelled after the scan, before a file: the choice is still open
        [NAMED, SCAN, CANCEL, END, OTHER, SCAN, END, RETRY, FILE, END, OTHER],
        [PLAIN, FILE, NAMED, PLAIN, END, NAMED, END, NAMED],
        [NAMED, SCAN, PLAIN, OTHER, FILE, END, OTHER, END, OTHER, PLAIN, END],
    ],
    ids=["cancel-before-scan", "cancel-after-scan", "first-file", "queued"],
)
async def test_no_order_of_requests_changes_the_active_index(tmp_path, order):
    course, actions = _Course(tmp_path), asyncio.Queue()

    async def step(call: Call) -> IndexRun:
        while True:
            (kind,), handled = await actions.get()
            if kind != "end":
                await course.record(call.index, active=kind == "file")
            handled.set()
            if kind == "end":
                return result(call.subject, call.cancel.is_set())

    runner, store, _ = await make(*[step] * 12)
    enqueue, retry = course.requests(runner, store)

    def snapshot():
        return course.sources(), len(store.jobs), course.indexes()

    async def working() -> int:
        for _ in range(100):  # the lane starts the next job by itself
            if (running := runner.running()) is not None:
                return running[0]
            await asyncio.sleep(0.01)
        raise AssertionError(f"no job is running: {store.jobs}")

    first_active: str | None = None
    requested_index: dict[int, str] = {}
    for op in order:
        before = snapshot()
        try:
            if op[0] == "named":
                job = (
                    await enqueue.handle(
                        EnqueueIndex("apd", folder=str(course.folder), index=op[1])
                    )
                ).job
                assert job.params["index"] == op[1]
                assert requested_index.setdefault(job.id, job.params["index"]) == op[1]
            elif op == PLAIN:
                job = (await enqueue.handle(EnqueueIndex("apd", folder=str(course.folder)))).job
                assert (
                    requested_index.setdefault(job.id, job.params["index"]) == job.params["index"]
                )
            elif op == RETRY:
                job = await retry.handle(RetryJob(1))
                assert job.params["index"] == requested_index[1]
                requested_index[job.id] = job.params["index"]
            elif op == CANCEL:
                await runner.cancel(await working())
            else:
                running = await working()
                handled = asyncio.Event()
                actions.put_nowait((op, handled))
                await asyncio.wait_for(handled.wait(), 2)
                if op == END:
                    await finished(store, running)
        except (OtherIndexQueued, RetryRefused):
            assert snapshot() == before, op
        active = {name for name, is_active in course.indexes() if is_active}
        assert len(active) <= 1, op
        if active:
            if first_active is None:
                (first_active,) = active
            assert active == {first_active}, op
        for job_id, wanted in requested_index.items():
            assert store.jobs[job_id].params["index"] == wanted, op
    await runner.shutdown()
