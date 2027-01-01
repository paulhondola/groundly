import asyncio
import json
import sqlite3

import pytest
from groundly_server.modules.indexing import IndexRun
from groundly_server.modules.jobs import (
    CORE_EXITED,
    FINISHED,
    SERVER_STOPPED,
    CoreStopping,
    DuplicateRun,
    GetJob,
    Job,
    ListJobs,
    RetryJob,
    RunNotRetryable,
    RunOutcome,
    RunQueueFull,
)
from groundly_server.modules.jobs.application import (
    GetJobHandler,
    JobRunner,
    ListJobsHandler,
    RetryJobHandler,
)
from groundly_server.modules.subjects import SubjectBusy
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.server.fakes import InMemoryJobStore

ZERO = {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0}
SOME = {"maps": 1, "questions": 3, "rejected": 2, "reviews": 4}


class Handle:
    def __init__(self, job: Job, cancel: asyncio.Event) -> None:
        self.job, self.cancel = job, cancel
        self.result: asyncio.Future[RunOutcome] = asyncio.get_running_loop().create_future()

    def finish(self, state="succeeded", error=None, writes=ZERO, isolation="held") -> None:
        self.result.set_result(RunOutcome(state, error, dict(writes), isolation))


class FakeRuns:
    """Runs the test finishes by hand."""

    def __init__(self) -> None:
        self.entered: asyncio.Queue[Handle] = asyncio.Queue()
        self.partial: dict[int, tuple[dict[str, int], str]] = {}

    async def run(self, job: Job, cancel: asyncio.Event) -> RunOutcome:
        handle = Handle(job, cancel)
        self.entered.put_nowait(handle)
        return await handle.result

    def so_far(self, job_id: int):
        return self.partial.get(job_id)

    async def next(self) -> Handle:
        return await asyncio.wait_for(self.entered.get(), 2)

    async def none_starts(self) -> None:
        await asyncio.sleep(0.05)
        assert self.entered.empty()


class FakeIndex:
    """Index jobs that run until the test releases them, per subject."""

    def __init__(self) -> None:
        self.entered: asyncio.Queue[str] = asyncio.Queue()
        self.release: dict[str, asyncio.Event] = {}
        self.cancels: dict[str, asyncio.Event] = {}

    async def run(
        self, subject, index, sources, on_outcome=None, cancel=None, mirror=None
    ) -> IndexRun:
        from tests.server.test_job_runner import outcome, result

        self.cancels[subject] = cancel
        self.entered.put_nowait(subject)
        await on_outcome(outcome("one.pdf"))
        await self.release.setdefault(subject, asyncio.Event()).wait()
        return result(subject)

    def done(self, subject: str) -> None:
        self.release.setdefault(subject, asyncio.Event()).set()

    async def next(self) -> str:
        return await asyncio.wait_for(self.entered.get(), 2)


class Heard:
    def __init__(self) -> None:
        self.seen: list[tuple[int, str, str]] = []

    async def changed(self, job: Job) -> None:
        self.seen.append((job.id, job.kind, job.state))


async def make(store=None, **options):
    store = store or InMemoryJobStore()
    index, runs = FakeIndex(), FakeRuns()
    runner = JobRunner(store, index, now=lambda: "t", runs=runs, **options)
    await runner.start()
    return runner, store, index, runs


async def reaches(store, job_id: int, *states: str) -> Job:
    for _ in range(200):
        job = await store.get(job_id)
        if job.state in states:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job {job_id}: {await store.get(job_id)}")


async def done(store, job_id: int) -> Job:
    return await reaches(store, job_id, *FINISHED)


def write(runner, subject: str, topic: int = 1):
    return runner.enqueue_run(subject, "write", topic, "claude")


async def test_a_run_keeps_its_choice():
    runner, store, _, _ = await make()
    job = await runner.enqueue_run(
        "demo", "map", None, "claude", model="opus", model_label="Opus", effort="high"
    )
    stored = await store.get(job.id)
    assert (stored.model, stored.model_label, stored.effort) == ("opus", "Opus", "high")
    await runner.shutdown()


class FakeImports:
    """Imports that run until the test releases them."""

    def __init__(self) -> None:
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def run(
        self, subject, path, replace, on_outcomes, cancel, on_progress, digest=None
    ) -> bool:
        self.entered.set()
        await self.release.wait()
        return False


@pytest.mark.parametrize("waiting", [False, True], ids=["working run", "waiting run"])
@pytest.mark.parametrize("replace", [False, True])
async def test_an_import_is_refused_beside_a_run(waiting, replace):
    runner, store, _, runs = await make(importer=FakeImports())
    first = await write(runner, "os", 1)
    handle = await runs.next()
    run = first
    if waiting:
        run = await write(runner, "os", 2)
        await runner.cancel(first.id)  # still cancelling: it holds the subject
    for name in ("os", "OS"):
        with pytest.raises(SubjectBusy, match=f"os has job {first.id}"):
            await runner.enqueue_import(name, "/b", replace)
    if waiting:
        # With the first run gone and no free slot taken by the second yet, it still counts.
        handle.finish("cancelled")
        assert (await runs.next()).job.id == run.id
        with pytest.raises(SubjectBusy, match=f"os has job {run.id} running"):
            await runner.enqueue_import("os", "/b", replace)
    assert {j.kind for j in store.jobs.values()} == {"run"}
    await runner.shutdown()


async def test_an_import_is_refused_beside_a_run_that_only_waits():
    runner, _, _, runs = await make(importer=FakeImports())
    for i in range(5):
        await write(runner, f"s{i}")
        await runs.next()
    waiting = await write(runner, "os")
    with pytest.raises(SubjectBusy, match=f"os has job {waiting.id} queued"):
        await runner.enqueue_import("os", "/b", True)
    await runner.shutdown()


async def test_a_run_is_refused_beside_a_queued_or_running_import():
    imports = FakeImports()
    runner, store, index, runs = await make(importer=imports)
    await runner.enqueue_index("db", None, "default")  # holds the index lane
    await index.next()
    importing = await runner.enqueue_import("os", "/b", True)
    for name in ("os", "OS"):
        with pytest.raises(SubjectBusy, match=f"os has job {importing.id} queued"):
            await write(runner, name)
    index.done("db")
    await asyncio.wait_for(imports.entered.wait(), 2)
    with pytest.raises(SubjectBusy, match=f"os has job {importing.id} running"):
        await write(runner, "os")
    imports.release.set()
    assert (await done(store, importing.id)).state == "succeeded"
    run = await write(runner, "os")
    assert (await runs.next()).job.id == run.id
    await runner.shutdown()


async def test_cancelling_frees_only_the_cancelled_jobs_place():
    runner, store, index, runs = await make(importer=FakeImports())
    await runner.enqueue_index("db", None, "default")
    await index.next()
    importing = await runner.enqueue_import("os", "/b", False)
    await runner.cancel(importing.id)
    first = await write(runner, "os")
    assert (await runs.next()).job.id == first.id
    second = await write(runner, "os", 2)
    indexing = await runner.enqueue_index("os", None, "default")
    await runner.cancel(second.id)
    assert runner.queued() == 1
    assert (await store.get(indexing.id)).state == "queued"
    await runner.shutdown()


async def test_live_counts_are_given_only_while_a_run_works():
    runner, store, _, runs = await make()
    assert runner.live_counts() == {}
    first = await write(runner, "os", 1)
    second = await write(runner, "os", 2)
    handle = await runs.next()
    runs.partial[first.id] = (SOME, "held")
    assert runner.live_counts() == {first.id: SOME}, "none for the waiting run"
    await runner.cancel(second.id)
    handle.finish(writes=SOME)
    await done(store, first.id)
    assert runner.live_counts() == {}
    await runner.shutdown()


@pytest.mark.parametrize("detail", [False, True], ids=["list", "detail"])
async def test_a_run_that_ends_during_the_read_shows_its_stored_counts(detail):
    class EndsFirst(InMemoryJobStore):
        """The working run ends, and is saved, between the request and the read's rows."""

        handle: Handle | None = None

        async def _end(self) -> None:
            if self.handle is not None:
                handle, self.handle = self.handle, None
                handle.finish(writes=SOME)
                while self.jobs[handle.job.id].state not in FINISHED:
                    await asyncio.sleep(0.01)

        async def listed(self, limit: int) -> list[Job]:
            await self._end()
            return await super().listed(limit)

        async def get(self, job_id: int) -> Job | None:
            await self._end()
            return await super().get(job_id)

    store = EndsFirst()
    runner, _, _, runs = await make(store)
    job = await write(runner, "os")
    store.handle = await runs.next()
    if detail:
        found, _items = await GetJobHandler(store, runner).handle(GetJob(job.id))
    else:
        (found,) = await ListJobsHandler(store, runner).handle(ListJobs())
    assert (found.job.state, found.job.gate_writes) == ("succeeded", SOME)
    await runner.shutdown()


async def test_a_sixth_run_waits_while_five_work():
    runner, store, _, runs = await make()
    jobs = [await write(runner, f"s{i}") for i in range(6)]
    assert [j.state for j in jobs] == ["queued"] * 6
    started = [await runs.next() for _ in range(5)]
    await runs.none_starts()
    assert (await store.get(jobs[5].id)).state == "queued"
    assert (runner.working(), runner.queued()) == (5, 1)
    assert runner.running() is None  # the index lane's, which model unload reads
    started[0].finish()
    assert (await runs.next()).job.id == jobs[5].id
    await runner.shutdown()


async def test_an_eleventh_waiting_run_is_refused():
    runner, store, _, _ = await make()
    for i in range(15):
        await write(runner, f"s{i}")
    with pytest.raises(RunQueueFull, match="10 runs are already waiting — try again when one"):
        await write(runner, "late")
    assert len(store.jobs) == 15
    await runner.shutdown()


@pytest.mark.parametrize("working", [False, True])
async def test_the_same_chore_twice_is_refused_with_the_first_jobs_id(working):
    runner, *_ = await make()
    if not working:
        await runner.enqueue_run("os", "grade", None, "claude")
    first = await write(runner, "os")
    with pytest.raises(DuplicateRun, match=f"job {first.id} is already doing this") as refused:
        await write(runner, "os")
    assert refused.value.job_id == first.id
    await write(runner, "os", topic=2)
    await write(runner, "db")
    await runner.enqueue_run("os", "map", None, "claude")
    await runner.shutdown()


async def test_two_clicks_at_once_queue_one_run():
    runner, store, _, _ = await make()
    one, two = await asyncio.gather(
        write(runner, "os"), write(runner, "os"), return_exceptions=True
    )
    job, refusal = (one, two) if isinstance(one, Job) else (two, one)
    assert isinstance(refusal, DuplicateRun) and refusal.job_id == job.id
    assert len(store.jobs) == 1
    await runner.shutdown()


async def test_two_runs_of_one_subject_never_work_together():
    runner, store, _, runs = await make()
    first = await write(runner, "os", 1)
    second = await write(runner, "os", 2)
    handle = await runs.next()
    await runs.none_starts()
    assert runner.active("os") == ("os", first.id, "running")
    handle.finish()
    assert (await runs.next()).job.id == second.id
    assert (await done(store, first.id)).state == "succeeded"
    await runner.shutdown()


@pytest.mark.parametrize("queued", [False, True])
async def test_a_run_waits_for_its_subjects_index_job(queued):
    runner, store, index, runs = await make()
    if queued:
        await runner.enqueue_index("db", None, "default")  # holds the index lane
        await index.next()
    indexing = await runner.enqueue_index("os", None, "default")
    if not queued:
        await index.next()
    run = await write(runner, "os")
    await runs.none_starts()
    assert runner.active("os")[1] == indexing.id
    index.done("db")
    index.done("os")
    assert (await runs.next()).job.id == run.id
    assert (await store.get(indexing.id)).state == "succeeded"
    await runner.shutdown()


@pytest.mark.parametrize(
    ("subject", "mirror"), [("os", None), ("Os", None), ("os", {"notes": "/x"})]
)
async def test_an_index_job_waits_for_its_subjects_run(subject, mirror):
    """A copy is an index job too, and a name's case never splits the lanes."""
    runner, store, index, runs = await make()
    run = await write(runner, subject)
    handle = await runs.next()
    indexing = await runner.enqueue_index(subject, None, "default", mirror=mirror)
    await asyncio.sleep(0.05)
    assert index.entered.empty()
    assert (await store.get(indexing.id)).state == "queued"
    assert runner.active(subject) == (subject, run.id, "running")
    handle.finish()
    assert await index.next() == subject
    index.done(subject)
    assert (await done(store, indexing.id)).state == "succeeded"
    await runner.shutdown()


async def test_an_index_job_waiting_for_a_run_leaves_the_subjects_admission_free():
    runner, _, _, runs = await make()
    await write(runner, "os")
    await runs.next()
    await runner.enqueue_index("os", None, "default")
    await asyncio.sleep(0.05)
    async with asyncio.timeout(1), runner.admission("os"):
        pass
    await runner.shutdown()


async def test_cancelling_a_waiting_index_job_frees_the_index_lane():
    runner, store, index, runs = await make()
    await write(runner, "os")
    await runs.next()
    blocked = await runner.enqueue_index("os", None, "default")
    await asyncio.sleep(0.05)
    await runner.enqueue_index("db", None, "default")
    await runner.cancel(blocked.id)
    assert await index.next() == "db"
    assert (await store.get(blocked.id)).state == "cancelled"
    await runner.shutdown()


async def test_a_waiting_run_behind_a_blocked_one_starts_first():
    runner, _, index, runs = await make()
    await runner.enqueue_index("os", None, "default")
    await index.next()
    blocked = await write(runner, "os")
    free = await write(runner, "db")
    assert (await runs.next()).job.id == free.id
    index.done("os")
    assert (await runs.next()).job.id == blocked.id
    await runner.shutdown()


async def test_cancelling_a_waiting_run_removes_it():
    runner, store, index, runs = await make()
    await runner.enqueue_index("os", None, "default")
    await index.next()
    indexing = await runner.enqueue_index("os", None, "default")  # queued behind the running one
    run = await write(runner, "os")
    got = await runner.cancel(run.id)
    assert (got.state, got.gate_writes, got.isolation) == ("cancelled", ZERO, "held")
    assert runner.queued() == 1 and not index.cancels["os"].is_set()
    index.done("os")
    assert (await done(store, indexing.id)).state == "succeeded"
    await runs.none_starts()
    await runner.shutdown()


async def test_cancelling_a_working_run_sets_its_event_and_records_cancelled():
    runner, store, index, runs = await make()
    await runner.enqueue_index("db", None, "default")
    await index.next()
    run = await write(runner, "os")
    handle = await runs.next()
    assert (await runner.cancel(run.id)).state == "cancelling"
    assert handle.cancel.is_set() and not index.cancels["db"].is_set()
    assert runner.active("os") == ("os", run.id, "cancelling")
    handle.finish("cancelled", writes=SOME)
    got = await done(store, run.id)
    assert (got.state, got.gate_writes) == ("cancelled", SOME)
    await runner.shutdown()


async def test_a_cancel_after_the_outcome_keeps_the_outcome():
    runner, store, _, runs = await make()
    run = await write(runner, "os")
    handle = await runs.next()
    handle.finish("succeeded", writes=SOME)
    await runner.cancel(run.id)  # before the lane records what the executor returned
    assert (await done(store, run.id)).state == "succeeded"
    await runner.shutdown()


async def test_a_run_over_its_limit_fails_with_that_cause_and_keeps_its_counts():
    runner, store, _, runs = await make(run_limit=0.05)
    run = await write(runner, "os")
    handle = await runs.next()
    await asyncio.wait_for(handle.cancel.wait(), 2)
    handle.finish("cancelled", writes=SOME, isolation="foreign_tool")
    got = await done(store, run.id)
    assert (got.state, got.error) == ("failed", f"stopped after {0.05 / 60:g} minutes")
    assert (got.gate_writes, got.isolation) == (SOME, "foreign_tool")
    await runner.shutdown()


async def test_the_limit_is_named_in_minutes():
    runner, *_ = await make()
    assert runner._limit_error == "stopped after 20 minutes"
    await runner.shutdown()


async def test_a_stopped_run_that_outlives_its_limit_stays_cancelled():
    runner, store, _, runs = await make(run_limit=0.05)
    run = await write(runner, "os")
    handle = await runs.next()
    await runner.cancel(run.id)
    await asyncio.sleep(0.1)
    handle.finish("cancelled")
    got = await done(store, run.id)
    assert (got.state, got.error) == ("cancelled", None)
    await runner.shutdown()


async def test_a_run_requested_while_stopping_is_refused():
    runner, store, _, _ = await make()
    await runner.shutdown()
    with pytest.raises(CoreStopping):
        await write(runner, "os")
    assert store.jobs == {}


@pytest.mark.parametrize("state", ["failed", "succeeded"])
async def test_retrying_a_run_is_refused_with_its_sentence(state):
    class Gone:
        def exists(self, subject):
            return False  # a removed subject: the kind is what is refused

    runner, store, _, runs = await make()
    run = await write(runner, "os")
    (await runs.next()).finish(state, error="x" if state == "failed" else None)
    await done(store, run.id)
    handler = RetryJobHandler(runner, store, Gone())
    message = f"job {run.id} is an agent run — start it again from the page"
    with pytest.raises(RunNotRetryable, match=message):
        await handler.handle(RetryJob(run.id))
    assert len(store.jobs) == 1
    await runner.shutdown()


async def test_shutdown_records_working_runs_interrupted_with_their_counts():
    runner, store, _, runs = await make()
    counted = await write(runner, "os")
    silent = await write(runner, "db")
    waiting = await write(runner, "os", 2)
    await runs.next()
    await runs.next()
    runs.partial[counted.id] = (SOME, "outside_scope")
    await runner.shutdown()
    rows = [await store.get(j.id) for j in (counted, silent, waiting)]
    assert [(r.state, r.reason) for r in rows] == [("interrupted", SERVER_STOPPED)] * 3
    assert [(r.gate_writes, r.isolation) for r in rows] == [
        (SOME, "outside_scope"),
        (ZERO, "held"),
        (ZERO, "held"),
    ]


async def test_shutdown_keeps_the_counts_of_a_run_that_ended_but_was_not_recorded():
    runner, store, _, runs = await make()
    run = await write(runner, "os")
    handle = await runs.next()
    async with runner._lock:
        stopping = asyncio.create_task(runner.shutdown())
        await asyncio.sleep(0)  # the stop is first in line for the lock
        handle.finish(writes=SOME)
        await asyncio.sleep(0.02)  # the executor returned; so_far no longer knows the run
    await stopping
    got = await store.get(run.id)
    assert (got.state, got.gate_writes) == ("interrupted", SOME)


async def test_unfinished_runs_of_a_previous_core_are_interrupted_and_not_resumed():
    store = InMemoryJobStore()
    waiting = await store.add(Job("run", "os", None, flow="write", topic_id=1, agent="claude"))
    working = await store.add(Job("run", "db", None, flow="map", agent="claude"))
    working.start("t")
    await store.save(working)
    runner, _, _, runs = await make(store=store)
    await runs.none_starts()
    got = [await store.get(j.id) for j in (waiting, working)]
    assert [(j.state, j.reason) for j in got] == [("interrupted", CORE_EXITED)] * 2
    assert [(j.gate_writes, j.isolation) for j in got] == [(ZERO, "held"), (None, None)]
    await runner.shutdown()


async def test_a_run_records_its_gate_writes_and_isolation():
    runner, store, _, runs = await make()
    run = await write(runner, "os", 7)
    handle = await runs.next()
    assert (handle.job.subject, handle.job.flow, handle.job.topic_id) == ("os", "write", 7)
    handle.finish("failed", "the agent left its sandbox rules", SOME, "outside_scope")
    got = await done(store, run.id)
    assert (got.state, got.error) == ("failed", "the agent left its sandbox rules")
    assert (got.gate_writes, got.isolation, got.agent) == (SOME, "outside_scope", "claude")
    assert runner.active("os") is None and runner.working() == 0
    await runner.shutdown()


async def test_a_failing_executor_fails_only_its_run():
    runner, store, _, runs = await make()
    bad = await write(runner, "os")
    good = await write(runner, "db")
    one, two = await runs.next(), await runs.next()
    one.result.set_exception(ValueError("boom"))
    got = await done(store, bad.id)
    assert (got.state, got.error) == ("failed", "unexpected error: boom")
    assert (got.gate_writes, got.isolation) == (ZERO, "held")
    two.finish()
    assert (await done(store, good.id)).state == "succeeded"
    await runner.shutdown()


async def test_a_start_that_cannot_be_recorded_leaves_the_run_waiting(monkeypatch):
    from groundly_server.modules.jobs import application

    monkeypatch.setattr(application, "_START_RETRY_SECONDS", 0.01)
    failures = []

    class Flaky(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            if job.state == "running" and not failures:
                failures.append(job.id)
                raise OSError("disk I/O error")
            await super().save(job)

    runner, store, _, runs = await make(store=Flaky())
    run = await write(runner, "os")
    assert (await store.get(run.id)).state == "queued"
    (await runs.next()).finish()
    assert (await done(store, run.id)).state == "succeeded"
    await runner.shutdown()


async def test_every_change_is_announced():
    heard = Heard()
    runner, store, index, runs = await make(events=heard)
    indexing = await runner.enqueue_index("os", None, "default")
    await index.next()
    index.done("os")
    await done(store, indexing.id)
    run = await write(runner, "os")
    (await runs.next()).finish()
    await done(store, run.id)
    waiting = await write(runner, "db")
    await runner.shutdown()
    by_job = {j: [s for i, _, s in heard.seen if i == j] for j, _, _ in heard.seen}
    # queued, running, the recorded file, succeeded
    assert by_job[indexing.id] == ["queued", "running", "running", "succeeded"]
    assert by_job[run.id] == ["queued", "running", "succeeded"]
    assert by_job[waiting.id] == ["queued", "running", "interrupted"]


async def test_a_failing_listener_changes_no_jobs_state():
    class Broken:
        async def changed(self, job):
            raise RuntimeError("listener")

    runner, store, _, runs = await make(events=Broken())
    run = await write(runner, "os")
    (await runs.next()).finish()
    assert (await done(store, run.id)).state == "succeeded"
    await runner.shutdown()


@pytest.mark.parametrize("stopped", [False, True])
async def test_the_runs_span_carries_its_outcome_and_counts(tmp_path, stopped):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    try:
        runner, store, _, runs = await make()
        run = await write(runner, "os")
        handle = await runs.next()
        if stopped:
            runs.partial[run.id] = (SOME, "held")
        else:
            handle.finish(writes=SOME)
            await done(store, run.id)
        await runner.shutdown()
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as conn:
        ((attributes,),) = conn.execute("select attributes from spans where name = 'job'")
    got = json.loads(attributes)
    assert got == {
        "groundly.job_id": run.id,
        "groundly.subject": "os",
        "groundly.kind": "run",
        "groundly.flow": "write",
        "groundly.agent": "claude",
        "groundly.outcome": "interrupted" if stopped else "succeeded",
        "groundly.isolation": "held",
        **{f"groundly.{name}": n for name, n in SOME.items()},
    }


async def test_cancelling_a_run_whose_end_was_not_recorded_stops_no_other_job():
    class Flaky(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            if job.kind == "run" and job.state == "succeeded":
                raise OSError("disk I/O error")
            await super().save(job)

    runner, store, index, runs = await make(store=Flaky())
    await runner.enqueue_index("db", None, "default")
    await index.next()
    run = await write(runner, "os")
    (await runs.next()).finish()
    await asyncio.sleep(0.05)
    assert (await store.get(run.id)).state == "running"
    await runner.cancel(run.id)
    assert not index.cancels["db"].is_set()
    await runner.shutdown()


class FailingCancel(InMemoryJobStore):
    """Refuses the save that would record a cancel, as a full disk does."""

    broken = True

    async def save(self, job: Job) -> None:
        if self.broken and job.state in ("cancelling", "cancelled"):
            raise OSError("disk full")
        await super().save(job)


async def test_a_run_is_told_to_stop_though_the_cancel_cannot_be_saved():
    runner, store, _, runs = await make(FailingCancel())
    run = await write(runner, "os")
    handle = await runs.next()
    with pytest.raises(OSError):
        await runner.cancel(run.id)
    assert handle.cancel.is_set()
    with pytest.raises(OSError):
        await runner.cancel(run.id)
    store.broken = False
    assert (await runner.cancel(run.id)).state == "cancelling"
    assert (await store.get(run.id)).state == "cancelling"
    handle.finish("cancelled")
    assert (await done(store, run.id)).state == "cancelled"


async def test_an_index_job_is_told_to_stop_though_the_cancel_cannot_be_saved():
    runner, store, index, _ = await make(FailingCancel())
    job = await runner.enqueue_index("os", None, "default")
    await index.next()
    with pytest.raises(OSError):
        await runner.cancel(job.id)
    assert index.cancels["os"].is_set()
    with pytest.raises(OSError):
        await runner.cancel(job.id)
    store.broken = False
    assert (await runner.cancel(job.id)).state == "cancelling"
    assert (await store.get(job.id)).state == "cancelling"
    index.done("os")
    await done(store, job.id)


async def test_a_queued_index_job_stays_held_until_its_cancel_is_saved():
    runner, store, index, runs = await make(FailingCancel())
    first = await write(runner, "os", 1)
    handle = await runs.next()
    job = await runner.enqueue_index("os", None, "default")
    with pytest.raises(OSError):
        await runner.cancel(job.id)
    assert (await store.get(job.id)).state == "queued"
    assert runner.active("os") is not None and runner.queued() == 1
    second = await write(runner, "os", 2)
    # A run elsewhere wakes whatever waits on the lane.
    await write(runner, "db")
    assert (await runs.next()).job.subject == "db"
    await asyncio.sleep(0.05)
    assert index.entered.empty()
    handle.finish()
    await done(store, first.id)
    assert await index.next() == "os"
    await runs.none_starts()  # the index job goes first
    assert (await store.get(second.id)).state == "queued"
    index.done("os")
    await done(store, job.id)
    assert (await runs.next()).job.id == second.id


async def test_a_cancel_cut_off_after_its_save_leaves_no_place_held():
    class CutOff(InMemoryJobStore):
        async def save(self, job: Job) -> None:
            await super().save(job)
            if job.state == "cancelled":
                raise asyncio.CancelledError

    runner, store, index, runs = await make(CutOff())
    first = await write(runner, "os", 1)
    handle = await runs.next()
    job = await runner.enqueue_index("os", None, "default")
    await asyncio.sleep(0.05)  # the index worker now waits for the run
    with pytest.raises(asyncio.CancelledError):
        await runner.cancel(job.id)
    handle.finish()
    await done(store, first.id)
    second = await write(runner, "os", 2)
    assert (await runs.next()).job.id == second.id
    assert runner.queued() == 0
    assert index.entered.empty()
