import asyncio
import json
import sqlite3
import sys
import time
from dataclasses import dataclass

import pytest
from groundly_contracts.api import FileOutcome, IndexResult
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
    JobNotFound,
    ListJobs,
    NotRetryable,
    RetryJob,
    RetryRefused,
)
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.subjects import Manifest, SubjectNotFound
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.application import SubjectCatalog
from groundly_telemetry import setup_tracing, shutdown_tracing
from mediary import Mediator

from tests.server.fakes import InMemoryJobStore, InMemorySubjectStore


@dataclass
class Call:
    subject: str
    sources: list[str] | None
    on_outcome: object
    cancel: asyncio.Event | None
    started: asyncio.Event


class ScriptedExecutor:
    """The n-th call runs the n-th scripted step; every call is recorded and announced."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls: list[Call] = []
        self.entered = asyncio.Queue()

    async def run(self, subject, sources, on_outcome=None, cancel=None) -> IndexRun:
        call = Call(subject, sources, on_outcome, cancel, asyncio.Event())
        self.calls.append(call)
        self.entered.put_nowait(call)
        return await self.steps[len(self.calls) - 1](call)

    async def next_call(self) -> Call:
        return await asyncio.wait_for(self.entered.get(), 2)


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


async def make(*steps, store: InMemoryJobStore | None = None):
    store = store or InMemoryJobStore()
    executor = ScriptedExecutor(*steps)
    runner = JobRunner(store, executor, now=lambda: "t")
    await runner.start()
    return runner, store, executor


async def test_one_running_one_queued_and_a_third_request_joins_the_queue():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    running = await runner.enqueue_index("os", ["a"])
    await executor.next_call()
    assert (await store.get(running.id)).state == "running"
    assert runner.active("os") == (running.id, "running")

    queued = await runner.enqueue_index("os", ["b"])
    assert queued.id != running.id and queued.state == "queued"
    joined = await runner.enqueue_index("os", None)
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
    await runner.enqueue_index("os", None)
    await executor.next_call()
    queued = await runner.enqueue_index("os", ["b", "a"])
    assert (await runner.enqueue_index("os", ["c", "a"])).sources == ["a", "b", "c"]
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
    job = await runner.enqueue_index("os", None)
    await asyncio.wait_for(committed.wait(), 2)
    assert (await runner.cancel(job.id)).state == "cancelling"
    assert runner.active("os") == (job.id, "cancelling")
    assert (await finished(store, job.id)).state == "cancelled"
    assert [o.relative_path for o in await store.items(job.id)] == ["one.pdf"]
    await runner.shutdown()


async def test_cancel_losing_to_completion_records_succeeded():
    async def step(call: Call) -> IndexRun:
        await call.cancel.wait()  # the last file committed before the stop arrived
        return result(call.subject, stopped=False)

    runner, store, executor = await make(step)
    job = await runner.enqueue_index("os", None)
    await executor.next_call()
    await runner.cancel(job.id)
    assert (await finished(store, job.id)).state == "succeeded"
    await runner.shutdown()


async def test_cancel_is_idempotent_and_never_touches_a_finished_job():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate, stopped=True), done())
    running = await runner.enqueue_index("os", None)
    call = await executor.next_call()
    queued = await runner.enqueue_index("os", ["a"])

    assert (await runner.cancel(queued.id)).state == "cancelled"
    assert (await runner.cancel(queued.id)).state == "cancelled"
    assert runner.active("os") == (running.id, "running")
    assert (await runner.cancel(running.id)).state == "cancelling"
    assert (await runner.cancel(running.id)).state == "cancelling"
    assert call.cancel.is_set()
    # A request after a cancel opens a new queued job; the cancelled one never runs.
    fresh = await runner.enqueue_index("os", ["b"])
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

    fresh = await runner.enqueue_index("os", None)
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
    running = await runner.enqueue_index("os", None)
    await executor.next_call()
    queued = await runner.enqueue_index("db", None)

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
    failed = await runner.enqueue_index("os", ["a"])
    assert (await finished(store, failed.id)).state == "failed"

    retry = await runner.retry(failed.id)
    assert (retry.retry_of, retry.sources, retry.subject) == (failed.id, ["a"], "os")
    await executor.next_call()
    await executor.next_call()
    queued = await runner.enqueue_index("os", None)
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
    rag = await runner.enqueue_index("os", None)
    odd = await runner.enqueue_index("db", None)
    ok = await runner.enqueue_index("ml", None)
    got = await finished(store, rag.id)
    assert (got.state, got.error) == ("failed", str(RagUnavailable()))
    got = await finished(store, odd.id)
    assert (got.state, got.error) == ("failed", "unexpected error: boom")
    # The worker survives both and runs the next job.
    assert (await finished(store, ok.id)).state == "succeeded"
    await runner.shutdown()


async def test_one_files_failure_never_aborts_the_job():
    async def step(call: Call) -> IndexRun:
        for o in (outcome("a.pdf"), outcome("b.pdf", "failed"), outcome("c.pdf")):
            await call.on_outcome(o)
        return result(call.subject)

    runner, store, _ = await make(step)
    job = await runner.enqueue_index("os", None)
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
    job = await runner.enqueue_index("os", None)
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
    job = await runner.enqueue_index("os", None)
    await finished(store, job.id)
    assert seen == [(job.id, "running")]
    await runner.shutdown()


async def test_requests_after_shutdown_are_refused_by_name():
    runner, store, _ = await make(raising(RagUnavailable()))
    failed = await runner.enqueue_index("os", None)
    await finished(store, failed.id)
    await runner.shutdown()
    with pytest.raises(CoreStopping, match="Groundly is stopping"):
        await runner.enqueue_index("db", None)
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
            got, items = await mediator.send(GetJob(job.id))
            if got.state in FINISHED:
                break
            await asyncio.sleep(0.01)
        assert (got.state, items) == ("failed", [])
        assert "sources.toml" in got.error
        assert [j.id for j in await mediator.send(ListJobs())] == [job.id]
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
    first = await runner.enqueue_index("os", None)
    for _ in range(100):
        if failures:
            break
        await asyncio.sleep(0.01)
    # jobs.db and the runner agree: still queued, so a request joins it and remove refuses.
    assert (await store.get(first.id)).state == "queued"
    assert runner.active("os") == (first.id, "queued")
    assert (await runner.enqueue_index("os", ["a"])).id == first.id
    second = await runner.enqueue_index("db", None)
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
    enqueue = asyncio.create_task(EnqueueIndexHandler(runner, subjects).handle(EnqueueIndex("os")))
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
    failed = await runner.enqueue_index("os", None)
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
    first = await runner.enqueue_index("os", None)
    assert (await finished(store, first.id)).state == "succeeded"
    assert failures == [first.id]
    await runner.shutdown()


async def test_running_and_queued_reflect_queue_activity():
    gate = asyncio.Event()
    runner, store, executor = await make(blocked(gate), done())
    assert runner.running() is None
    assert runner.queued() == 0

    first = await runner.enqueue_index("os", None)
    await executor.next_call()
    second = await runner.enqueue_index("db", None)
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
        job = await runner.enqueue_index("os", None)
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
    from groundly_server.modules.subjects.domain import SubjectBusy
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
    job_os = await runner.enqueue_index("os", None)
    await asyncio.sleep(0.05)
    assert executor.calls == []  # _run is waiting on admission("os")
    job_db = await runner.enqueue_index("db", None)  # JobRunner._lock is free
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
