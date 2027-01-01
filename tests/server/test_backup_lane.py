"""Backups have a lane of their own: one at a time, beside every other job."""

import asyncio
import time
from contextlib import asynccontextmanager

import pytest
from groundly_server.container import PublishedJobEvents
from groundly_server.modules.jobs import (
    SERVER_STOPPED,
    BackupNotRetryable,
    JobFailed,
    ListJobs,
    RetryJob,
)
from groundly_server.modules.jobs.application import JobRunner, ListJobsHandler, RetryJobHandler

from tests.server.fakes import InMemoryJobStore
from tests.server.test_run_lane import FakeIndex, FakeRuns, done, reaches, write

FOLDER, OTHER = "/drive/groundly", "/drive/other"
AT = "2027-01-01T00:00:00+00:00"


class Call:
    def __init__(self, job_id, subject, folder, created_at, confirmed, outcomes, cancel, progress):
        self.job_id, self.subject, self.folder = job_id, subject, folder
        self.created_at, self.confirmed = created_at, confirmed
        self.on_outcomes, self.cancel, self.on_progress = outcomes, cancel, progress
        self.result: asyncio.Future[bool] = asyncio.get_running_loop().create_future()


class FakeBackups:
    """Backups the test finishes by hand; an obedient one also returns on its cancel."""

    def __init__(self, obeys: bool = False) -> None:
        self.obeys = obeys
        self.entered: asyncio.Queue[Call] = asyncio.Queue()

    async def run(self, *args) -> bool:
        call = Call(*args)
        self.entered.put_nowait(call)
        if self.obeys:
            cancelled = asyncio.ensure_future(call.cancel.wait())
            await asyncio.wait([cancelled, call.result], return_when=asyncio.FIRST_COMPLETED)
            cancelled.cancel()
            return True if call.cancel.is_set() else call.result.result()
        return await call.result

    async def next(self) -> Call:
        return await asyncio.wait_for(self.entered.get(), 2)

    async def none_starts(self) -> None:
        await asyncio.sleep(0.05)
        assert self.entered.empty()


async def make(obeys: bool = False, store=None, **options):
    store = store or InMemoryJobStore()
    index, runs, backups = FakeIndex(), FakeRuns(), FakeBackups(obeys)
    runner = JobRunner(store, index, now=lambda: "t", runs=runs, backups=backups, **options)
    await runner.start()
    return runner, store, index, runs, backups


def back_up(runner, subject: str, folder: str = FOLDER, confirmed: str | None = None):
    return runner.enqueue_backup(subject, folder, AT, confirmed)


async def test_backups_run_one_at_a_time_beside_everything():
    runner, store, index, runs, backups = await make()
    first, second = await back_up(runner, "os"), await back_up(runner, "db")
    call = await backups.next()
    assert (call.job_id, call.subject, call.folder) == (first.id, "os", FOLDER)
    assert (call.created_at, call.confirmed) == (AT, None)
    await backups.none_starts()
    assert runner.active("os") is None and runner.running() is None
    assert (runner.working(), runner.queued(), runner.reading("os")) == (0, 0, False)
    await runner.refuse_busy("os", "import")

    run = await write(runner, "os")
    handle = await runs.next()
    handle.finish()
    await done(store, run.id)
    job = await runner.enqueue_index("os", None, "default")
    assert await index.next() == "os"
    assert runner.reading("OS")
    index.done("os")
    await done(store, job.id)
    assert not runner.reading("os")

    call.on_progress(3, 10)
    assert runner.progress() == {first.id: (3, 10)}
    call.result.set_result(False)
    assert (await done(store, first.id)).state == "succeeded"
    assert (await backups.next()).job_id == second.id
    await runner.shutdown()


async def test_asking_again_returns_the_job():
    runner, _, _, _, backups = await make()
    working, waiting = await back_up(runner, "os"), await back_up(runner, "db")
    await backups.next()
    assert (await back_up(runner, "OS")).id == working.id
    assert (await back_up(runner, "db")).id == waiting.id
    assert (await runner.backup_of("os", FOLDER, None)).id == working.id
    assert (await runner.backup_of("DB", FOLDER, None)).id == waiting.id
    assert await runner.backup_of("os", OTHER, None) is None
    assert (await back_up(runner, "os", OTHER)).id not in (working.id, waiting.id)
    await runner.shutdown()


@pytest.mark.parametrize("ask", ["enqueue_backup", "backup_of"])
async def test_a_yes_reaches_a_waiting_backup(ask):
    runner, store, _, _, backups = await make()
    await back_up(runner, "db")
    job = await back_up(runner, "os")
    first = await backups.next()
    if ask == "enqueue_backup":
        assert (await back_up(runner, "os", confirmed="abc")).id == job.id
    else:
        assert (await runner.backup_of("os", FOLDER, "abc")).id == job.id
    assert (await store.get(job.id)).params["confirmed"] == "abc"
    await back_up(runner, "os")  # asking without one takes nothing back
    first.result.set_result(False)
    call = await backups.next()
    assert call.confirmed == "abc"

    assert (await back_up(runner, "os", confirmed="def")).id == job.id  # it already works
    assert (await store.get(job.id)).params["confirmed"] == "abc"
    await runner.shutdown()


async def test_ending_a_backup_waits_half_a_second_at_most():
    runner, store, _, _, backups = await make()
    first, second = await back_up(runner, "os"), await back_up(runner, "db")
    call = await backups.next()
    began = time.monotonic()
    await runner.end_backups("os", "os was removed during its backup")
    assert 0.4 < time.monotonic() - began < 0.8
    assert call.cancel.is_set()
    await backups.none_starts()  # never a second one beside a hung thread
    call.result.set_result(False)  # it finished all the same
    ended = await done(store, first.id)
    assert (ended.state, ended.error) == ("failed", "os was removed during its backup")
    assert (await backups.next()).job_id == second.id
    await runner.shutdown()


async def test_ending_takes_waiting_backups_and_other_folders():
    runner, store, _, _, backups = await make(obeys=True)
    working = await back_up(runner, "os")
    waiting = await back_up(runner, "os", OTHER)
    other = await back_up(runner, "db")
    await backups.next()
    began = time.monotonic()
    await runner.end_backups("OS", "gone")
    assert time.monotonic() - began < 0.4  # it returns as soon as the backup let go
    for job in (working, waiting):
        ended = await store.get(job.id)
        assert (ended.state, ended.error) == ("failed", "gone")
    assert (await backups.next()).job_id == other.id
    await backups.none_starts()
    await runner.shutdown()


async def test_a_cancelled_backup_is_cancelled():
    runner, store, index, _, backups = await make(obeys=True)
    working = await back_up(runner, "db")
    await backups.next()
    waiting = await back_up(runner, "os")
    blocker = await runner.enqueue_index("zz", None, "default")
    await index.next()
    queued = await runner.enqueue_index("os", None, "default")

    assert (await runner.cancel(waiting.id)).state == "cancelled"
    assert runner.active("os") == ("os", queued.id, "queued")  # the index job keeps its place
    assert await runner.backup_of("os", FOLDER, None) is None
    await runner.cancel(working.id)
    assert (await done(store, working.id)).state == "cancelled"
    await backups.none_starts()
    assert (await store.get(blocker.id)).state == "running"
    await runner.shutdown()


async def test_a_stop_leaves_backups_interrupted():
    runner, store, _, _, backups = await make()
    jobs = [await back_up(runner, "os"), await back_up(runner, "db")]
    await backups.next()
    await runner.shutdown()
    for job in jobs:
        stopped = await store.get(job.id)
        assert (stopped.state, stopped.reason) == ("interrupted", SERVER_STOPPED)
    again, _, _, _, restarted = await make(store=store)
    await restarted.none_starts()
    await again.shutdown()


async def test_a_backup_is_not_retried():
    runner, store, _, _, backups = await make()
    job = await back_up(runner, "os")
    (await backups.next()).result.set_exception(JobFailed("the drive is full"))
    assert (await done(store, job.id)).error == "the drive is full"
    with pytest.raises(BackupNotRetryable) as refused:
        await RetryJobHandler(runner, store, None).handle(RetryJob(job.id))
    assert str(refused.value) == (
        f"job {job.id} was a backup — run `groundly backup --to <folder>` again"
    )
    await runner.shutdown()


async def test_an_unexpected_error_keeps_only_its_kind(caplog):
    runner, store, _, _, backups = await make()
    job = await back_up(runner, "os")
    (await backups.next()).result.set_exception(OSError("/private/folder"))
    assert (await done(store, job.id)).error == "unexpected error (OSError)"
    assert "/private/folder" not in caplog.text
    await runner.shutdown()


class Published:
    """Enough of a container for the events: one mediator that records."""

    def __init__(self) -> None:
        self.events = []

    @asynccontextmanager
    async def __call__(self):
        yield self

    async def get(self, _type):
        return self

    async def publish(self, event):
        self.events.append(event)


async def test_the_page_never_sees_a_backup():
    published = Published()
    runner, store, index, _, backups = await make(events=PublishedJobEvents(published))
    job = await back_up(runner, "os")
    await back_up(runner, "db")
    call = await backups.next()
    assert (runner.working(), runner.queued()) == (0, 0)
    await call.on_outcomes([])
    call.result.set_result(False)
    await done(store, job.id)
    await backups.next()
    await runner.end_backups("db", "gone")
    assert published.events == []

    await runner.enqueue_index("os", None, "default")
    await index.next()
    assert [e.kind for e in published.events][:1] == ["index"]
    await runner.shutdown()


async def test_backups_are_listed_only_when_asked_for():
    runner, store, _, _, backups = await make()
    job = await back_up(runner, "os")
    call = await backups.next()
    call.on_progress(1, 2)
    await reaches(store, job.id, "running")
    listing = ListJobsHandler(store, runner)
    assert await listing.handle(ListJobs()) == []
    (listed,) = await listing.handle(ListJobs(backups=True))
    assert (listed.job.id, listed.job.progress, listed.files) == (job.id, (1, 2), None)
    await runner.shutdown()


@pytest.mark.parametrize("how", ["cancel", "end"])
async def test_a_backup_that_is_being_stopped_is_not_joined(how):
    runner, _, _, _, backups = await make()
    stopping = await back_up(runner, "os")
    call = await backups.next()
    if how == "cancel":
        await runner.cancel(stopping.id)
    else:
        await runner.end_backups("os", "gone")
    assert await runner.backup_of("os", FOLDER, None) is None
    again = await back_up(runner, "os")
    assert again.id != stopping.id
    await backups.none_starts()
    call.result.set_result(True)
    assert (await backups.next()).job_id == again.id
    await runner.shutdown()
