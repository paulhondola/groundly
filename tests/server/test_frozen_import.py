"""A cancelled import whose RAG doesn't end its request: RAG is stopped, and only then is the
staging folder deleted."""

import asyncio
import sys
from pathlib import Path

import pytest
from groundly_contracts.rag import RagTransferBuildRequest
from groundly_server.container import DispatchingImporter
from groundly_server.infra.rag import RAG_PROTOCOL, HttpRag
from groundly_server.infra.supervisor import Supervisor
from groundly_server.infra.workers import RagCrashed, RagFailed, RagTimedOut
from groundly_server.modules.jobs.adapters import SqlJobStore
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.sharing import application

from tests.server.bundles import sound_bundle
from tests.server.test_import import _Container, _ended, _placed, _Rig, _run, _SlowBuild

STUB = Path(__file__).with_name("stub_service.py")


@pytest.fixture(autouse=True)
def short_limits(monkeypatch):
    monkeypatch.setattr(application, "_CANCELLED_SECONDS", 0.2)
    monkeypatch.setattr(application, "_CANCEL_AGAIN_SECONDS", 0.05)


def _start(rig: _Rig, tmp_path: Path, cancel: asyncio.Event | None = None) -> asyncio.Task:
    return asyncio.create_task(_run(rig, sound_bundle(tmp_path), cancel=cancel))


async def _until(done) -> None:
    async with asyncio.timeout(10):
        while not done():
            await asyncio.sleep(0.01)


def _frozen_build(rig: _Rig) -> tuple[asyncio.Event, asyncio.Event]:
    """A build that ends only once RAG is gone, as its request does. Returns when it was sent
    and the event its end waits for."""
    building, gone = asyncio.Event(), asyncio.Event()

    async def build(request):
        rig.builds.append(request)
        building.set()
        await gone.wait()
        raise RagCrashed("SIGKILL")

    rig.build_index = build  # pyrefly: ignore
    return building, gone


async def test_staging_goes_only_after_the_stop(tmp_path):
    rig = _Rig(tmp_path)
    building, gone = _frozen_build(rig)
    staged_at_end: list[Path] = []

    async def stop_now():
        await asyncio.sleep(0.1)
        staged_at_end.extend(rig.staging())
        gone.set()
        return True

    rig.stop_now = stop_now  # pyrefly: ignore
    cancel = asyncio.Event()
    run = _start(rig, tmp_path, cancel)
    await building.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 10) is True
    assert staged_at_end and rig.staging() == []
    assert not _placed(rig)


async def test_a_build_that_answers_cancels_but_does_not_end_is_stopped(tmp_path):
    rig = _SlowBuild(tmp_path, deaf=10**6)
    sent_at_stop: list[int] = []

    async def stop_now():
        sent_at_stop.append(len(rig.cancelled_operations))
        await asyncio.sleep(0.15)  # longer than the pause between two cancels
        rig.stopped.set()
        return True

    rig.stop_now = stop_now  # pyrefly: ignore
    cancel = asyncio.Event()
    run = _start(rig, tmp_path, cancel)
    await rig.building.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 10) is True
    assert len(sent_at_stop) == 1 and sent_at_stop[0] > 1
    assert len(rig.cancelled_operations) == sent_at_stop[0]


async def test_a_build_that_ends_within_the_limit_keeps_its_rag(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "_CANCELLED_SECONDS", 5)
    rig = _SlowBuild(tmp_path, deaf=1)
    cancel = asyncio.Event()
    run = _start(rig, tmp_path, cancel)
    await rig.building.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 10) is True
    assert rig.stops == 0


async def test_a_frozen_build_ends_the_job_as_cancelled(tmp_path):
    rig = _Rig(tmp_path)
    building, gone = _frozen_build(rig)

    async def stop_now():
        gone.set()
        return True

    rig.stop_now = stop_now  # pyrefly: ignore
    store = SqlJobStore(rig.home / "jobs.db")
    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
    await runner.start()
    job = await runner.enqueue_import("apd", str(sound_bundle(tmp_path)), False)
    await asyncio.wait_for(building.wait(), 10)
    await runner.cancel(job.id)
    found = await _ended(store, job.id)
    await runner.shutdown()
    assert (found.state, found.error) == ("cancelled", None)
    assert not _placed(rig) and rig.staging() == []


async def test_a_frozen_lookup_is_stopped(tmp_path):
    rig = _Rig(tmp_path)
    looking, gone = asyncio.Event(), asyncio.Event()

    async def find_citations(request):
        looking.set()
        await gone.wait()
        raise RagCrashed("SIGKILL")

    async def stop_now():
        rig.stops += 1
        gone.set()
        return True

    rig.find_citations, rig.stop_now = find_citations, stop_now  # pyrefly: ignore
    cancel = asyncio.Event()
    run = _start(rig, tmp_path, cancel)
    await looking.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 10) is True
    assert rig.stops == 1 and rig.cancelled_operations == []
    assert not _placed(rig) and rig.staging() == []


async def test_a_lookup_that_runs_out_of_its_own_time_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "_CANCELLED_SECONDS", 30)
    rig = _Rig(tmp_path)
    cancel = asyncio.Event()
    looking = asyncio.Event()
    staged_at_stop: list[Path] = []

    async def find_citations(request):
        looking.set()
        await cancel.wait()
        raise RagTimedOut("the RAG service did not answer within 60 s")

    async def stop_now():
        staged_at_stop.extend(rig.staging())
        return True

    rig.find_citations, rig.stop_now = find_citations, stop_now  # pyrefly: ignore
    run = _start(rig, tmp_path, cancel)
    await looking.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 5) is True
    assert len(staged_at_stop) == 1 and rig.staging() == []  # one stop, staging still there
    assert not _placed(rig)


async def test_a_timeout_without_a_cancel_still_fails_the_import(tmp_path):
    rig = _Rig(tmp_path)

    async def find_citations(request):
        raise RagTimedOut("the RAG service did not answer within 60 s")

    rig.find_citations = find_citations  # pyrefly: ignore
    with pytest.raises(RagTimedOut):
        await asyncio.wait_for(_run(rig, sound_bundle(tmp_path)), 10)
    assert rig.stops == 0


async def test_a_starting_rag_is_left_alone_and_gets_no_build(tmp_path):
    log = tmp_path / "rag.log"
    sup = Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, str(STUB)],
        env={"STUB_START_DELAY": "1.5"},
        log_path=log,
    )
    rag = HttpRag(sup)
    rig = _Rig(tmp_path)
    rig.build_index, rig.cancel = rag.build_index, rag.cancel  # pyrefly: ignore
    rig.stop_now = rag.stop_now  # pyrefly: ignore
    try:
        cancel = asyncio.Event()
        run = _start(rig, tmp_path, cancel)
        await _until(lambda: sup.state.state == "starting" and sup.state.pid is not None)
        pid = sup.state.pid
        cancel.set()
        assert await asyncio.wait_for(run, 10) is True
        assert sup.state.state == "starting"
        assert rig.staging() == [] and not _placed(rig)
        await _until(lambda: sup.state.state == "running")
        assert sup.state.pid == pid
        assert "posted /transfer/build" not in log.read_text()

        # The control: a build that is sent does reach the log.
        with pytest.raises(RagFailed):
            await rag.build_index(_build_request(tmp_path))
        assert "posted /transfer/build" in log.read_text()
    finally:
        await sup.shutdown()


def _build_request(tmp_path: Path) -> RagTransferBuildRequest:
    return RagTransferBuildRequest(
        operation="control-build",
        home=str(tmp_path),
        subject="apd",
        representation="r",
        folder=str(tmp_path),
        files=[],
        model="m",
        revision="r",
        dimensions=1,
        kind="k",
    )


async def test_a_core_that_stops_during_the_stop_keeps_the_staging(tmp_path):
    rig = _SlowBuild(tmp_path, deaf=10**6)
    stopping, release = asyncio.Event(), asyncio.Event()
    sent_at_stop: list[int] = []

    async def stop_now():
        sent_at_stop.append(len(rig.cancelled_operations))
        stopping.set()
        await release.wait()
        return True

    rig.stop_now = stop_now  # pyrefly: ignore
    cancel = asyncio.Event()
    run = _start(rig, tmp_path, cancel)
    await rig.building.wait()
    cancel.set()
    await asyncio.wait_for(stopping.wait(), 10)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run, 10)
    assert rig.staging(), "a build still unwinding in RAG must not write into a deleted folder"
    assert len(rig.cancelled_operations) == sent_at_stop[0]
    assert not _placed(rig)
