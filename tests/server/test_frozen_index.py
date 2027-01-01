"""A cancelled index run ends also when the RAG service is frozen, and stops that service."""

import asyncio

import pytest
from groundly_contracts.rag import RagIndexDone
from groundly_server.infra.workers import RagCrashed, RagTimedOut
from groundly_server.modules.indexing import application
from groundly_server.modules.indexing.application import SourceIndexer

from tests.server.test_handlers import FakeRag, World, _indexed, _rows, _states, _two_files
from tests.server.test_scan import Copied, _on_second_copy


@pytest.fixture(autouse=True)
def _limits(monkeypatch):
    monkeypatch.setattr(application, "_SILENT_SECONDS", 0.3)
    monkeypatch.setattr(application, "_ASK_AGAIN_SECONDS", 0.02)
    monkeypatch.setattr(application, "_LAST_CHANCE_SECONDS", 0.2)


def _slow_limit(monkeypatch):
    monkeypatch.setattr(application, "_SILENT_SECONDS", 30)


class FreezingRag(FakeRag):
    """Freezes in the one call `where` names, after `on_freeze` ran, until `stop_now` has run;
    that call then fails as one to a killed service does. `mute` answers `silent`."""

    def __init__(self, where=None, on_freeze=lambda: None, stop_takes=0.0):
        super().__init__()
        self.where = where
        self.on_freeze = on_freeze
        self.stop_takes = stop_takes
        self.frozen = False
        self.stopped = asyncio.Event()
        self.stops = 0
        self.stop_over = False
        self.questions = 0
        self.prepared = 0
        self.mute = lambda: self.frozen and not self.stopped.is_set()

    async def silent(self):
        self.questions += 1
        return self.mute()

    async def stop_now(self):
        self.stops += 1
        self.questions_at_stop = self.questions
        self.stopped.set()
        await asyncio.sleep(self.stop_takes)
        self.stop_over = True
        return True

    async def _freeze(self, where):
        if self.where != where:
            return
        self.frozen = True
        self.on_freeze()
        await self.stopped.wait()
        raise RagCrashed("SIGKILL")

    async def indexed(self, subject, index):
        await self._freeze("indexed")
        return await super().indexed(subject, index)

    async def prepare(self):
        self.prepared += 1
        await self._freeze("prepare")

    async def index(self, request, accepted=None):
        self.requests.append(request)
        f = request.files[0]
        self.held[(f.source, f.relative_path)] = f.sha256
        yield _indexed(f.relative_path, f.sha256)
        await self._freeze("index")
        yield RagIndexDone(done=True, cancelled=False)

    async def prune_cache(self, subject, current, removed):
        await self._freeze("prune_cache")
        return await super().prune_cache(subject, current, removed)


async def _run(w, cancel, on_outcome=None):
    indexer = SourceIndexer(w.catalog, w.rag, w.evidence)
    return await asyncio.wait_for(indexer.run("os", "default", None, on_outcome, cancel), 10)


async def _linked(tmp_path, rag):
    w = World(tmp_path, rag)
    await w.link("os", _two_files(tmp_path))
    return w


async def test_a_cancel_ends_a_run_frozen_in_a_file(tmp_path):
    cancel = asyncio.Event()
    rag = FreezingRag("index")
    w = await _linked(tmp_path, rag)

    async def on_outcome(o):
        cancel.set()

    run = await _run(w, cancel, on_outcome)
    assert (run.stopped_on_cancel, rag.stops) == (True, 1)
    assert [(f.relative_path, f.status) for f in run.result.files] == [("a.md", "indexed")]
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}

    w.rag = FakeRag()
    w.rag.held = dict(rag.held)
    await w.index("os")
    assert [f.relative_path for f in w.rag.requests[0].files] == ["b.md"]


@pytest.mark.parametrize("where", ["indexed", "prepare"])
async def test_a_cancel_before_the_first_file_ends_the_run(tmp_path, where):
    cancel = asyncio.Event()
    rag = FreezingRag(where, on_freeze=cancel.set)
    run = await _run(await _linked(tmp_path, rag), cancel)
    assert (run.stopped_on_cancel, run.result.files, rag.stops) == (True, [], 1)
    assert rag.requests == []


class TimingOutRag(FreezingRag):
    """`indexed` waits for the cancel and `until`, then runs out of its own time."""

    def __init__(self, cancel, until=None):
        super().__init__()
        self.cancel_event = cancel
        self.until = until

    async def indexed(self, subject, index):
        self.cancel_event.set()
        while self.until is not None and not self.until():
            await asyncio.sleep(0.005)
        raise RagTimedOut("no answer")


async def test_a_request_that_runs_out_of_its_own_time_ends_the_run(tmp_path, monkeypatch):
    _slow_limit(monkeypatch)
    cancel = asyncio.Event()
    rag = TimingOutRag(cancel)
    rag.mute = lambda: not rag.stopped.is_set()
    run = await _run(await _linked(tmp_path, rag), cancel)
    assert (run.stopped_on_cancel, rag.stops) == (True, 1)
    assert rag.questions_at_stop >= 3


async def test_a_timeout_of_a_rag_that_answers_stops_nothing(tmp_path, monkeypatch):
    _slow_limit(monkeypatch)
    cancel = asyncio.Event()
    rag = TimingOutRag(cancel, until=lambda: rag.questions)
    run = await _run(await _linked(tmp_path, rag), cancel)
    assert (run.stopped_on_cancel, rag.stops) == (True, 0)


async def test_an_answer_after_a_timeout_stops_nothing(tmp_path, monkeypatch):
    _slow_limit(monkeypatch)
    cancel = asyncio.Event()
    rag = TimingOutRag(cancel, until=lambda: rag.questions)
    rag.mute = lambda: rag.questions == 1
    run = await _run(await _linked(tmp_path, rag), cancel)
    assert (run.stopped_on_cancel, rag.stops) == (True, 0)


class CancelledRag(FreezingRag):
    """The cancel arrives while no request runs: `at` names the call that sets it and returns."""

    def __init__(self, cancel, at, silent):
        super().__init__(stop_takes=0.1)
        self.cancel_event = cancel
        self.at = at
        if silent:
            self.mute = lambda: cancel.is_set() and not self.stopped.is_set()
        else:
            self.mute = lambda: False

    async def indexed(self, subject, index):
        if self.at == "indexed":
            self.cancel_event.set()
        return await super().indexed(subject, index)

    async def prepare(self):
        await super().prepare()
        if self.at == "prepare":
            self.cancel_event.set()


async def _cancelled_without_a_request(tmp_path, monkeypatch, exit_, silent):
    """The run, and its RAG with the index requests of the cancelled run only."""
    cancel = asyncio.Event()
    at = {"copy": None, "scan": "indexed", "before the fetch": "indexed"}.get(exit_, "prepare")
    rag = CancelledRag(cancel, at, silent)
    if exit_ == "copy":
        c = Copied(tmp_path, {"a.md": "a", "b.md": "b"})
        await c.mirror()
        c.write({"a.md": "a changed", "b.md": "b changed"})
        c.world.rag = rag
        _on_second_copy(monkeypatch, cancel.set)
        return await asyncio.wait_for(c.mirror(cancel), 10), rag
    w = await _linked(tmp_path, FakeRag())
    if exit_ == "before the fetch":
        await w.index("os")
        (tmp_path / "corpus" / "c.md").write_text("c")
        rag.held = dict(w.rag.held)
    w.rag = rag
    rag.store = w.store
    return await _run(w, cancel), rag


EXITS = ["copy", "scan", "before the fetch", "after the fetch"]


@pytest.mark.parametrize("exit_", EXITS)
async def test_a_cancel_without_a_request_ends_a_frozen_rag(tmp_path, monkeypatch, exit_):
    run, rag = await _cancelled_without_a_request(tmp_path, monkeypatch, exit_, silent=True)
    assert (run.stopped_on_cancel, rag.stops, rag.stop_over) == (True, 1, True)
    assert rag.requests == []
    assert rag.prepared == (exit_ == "after the fetch")
    # Each case leaves by its own exit: nothing is recorded, or the added file is left waiting.
    if exit_ == "scan":
        assert not rag.store.rows.get("os")
    if exit_ == "before the fetch":
        assert rag.store.rows["os"][("corpus", "c.md")].waiting


@pytest.mark.parametrize("exit_", EXITS)
async def test_a_cancel_without_a_request_does_not_wait_for_a_healthy_rag(
    tmp_path, monkeypatch, exit_
):
    _slow_limit(monkeypatch)
    async with asyncio.timeout(2):
        run, rag = await _cancelled_without_a_request(tmp_path, monkeypatch, exit_, silent=False)
    assert (run.stopped_on_cancel, rag.stops) == (True, 0)
    assert rag.requests == []
    assert rag.prepared == (exit_ == "after the fetch")


async def test_a_timeout_without_a_cancel_still_fails_the_run(tmp_path):
    class Rag(FreezingRag):
        async def indexed(self, subject, index):
            raise RagTimedOut("no answer")

    rag = Rag()
    with pytest.raises(RagTimedOut):
        await _run(await _linked(tmp_path, rag), asyncio.Event())
    assert rag.stops == 0


class SlowFileRag(FreezingRag):
    """Stays on one file for three times the limit after the cancel."""

    def __init__(self, cancel):
        super().__init__()
        self.cancel_event = cancel

    async def index(self, request, accepted=None):
        self.requests.append(request)
        self.cancel_event.set()
        await asyncio.sleep(0.9)
        yield RagIndexDone(done=True, cancelled=True)


async def _slow_file(tmp_path, missed):
    cancel = asyncio.Event()
    rag = SlowFileRag(cancel)
    rag.mute = lambda: rag.questions <= missed
    run = await _run(await _linked(tmp_path, rag), cancel)
    assert (run.stopped_on_cancel, rag.stops) == (True, 0)


async def test_a_rag_that_answers_is_never_stopped(tmp_path):
    await _slow_file(tmp_path, missed=0)


async def test_one_missed_answer_stops_nothing(tmp_path):
    await _slow_file(tmp_path, missed=1)


async def test_a_healthy_fetch_ends_at_once_on_a_cancel(tmp_path, monkeypatch):
    _slow_limit(monkeypatch)
    cancel = asyncio.Event()
    rag = FreezingRag("prepare", on_freeze=cancel.set)
    rag.mute = lambda: False
    w = await _linked(tmp_path, rag)
    async with asyncio.timeout(2):
        run = await _run(w, cancel)
    assert (run.stopped_on_cancel, rag.stops) == (True, 0)


async def test_a_frozen_cleanup_ends_the_job_as_finished(tmp_path):
    cancel = asyncio.Event()
    rag = FreezingRag("prune_cache", on_freeze=cancel.set)
    w = await _linked(tmp_path, rag)
    rag.index = lambda request, accepted=None: FakeRag.index(rag, request, accepted)
    run = await _run(w, cancel)
    assert (run.stopped_on_cancel, run.cache_warnings, rag.stops) == (False, ["prune_failed"], 1)
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": "indexed"}


class TimingOutRecheck:
    def __init__(self, cancel):
        self.cancel_event = cancel

    async def revalidate(self, subject, index, cancel=None):
        assert cancel is self.cancel_event
        cancel.set()
        raise RagTimedOut("no answer")


async def _recheck_timeout(tmp_path, monkeypatch, silent):
    _slow_limit(monkeypatch)
    cancel = asyncio.Event()
    rag = FreezingRag()
    rag.mute = lambda: silent and not rag.stopped.is_set()
    w = await _linked(tmp_path, rag)
    rag.index = lambda request, accepted=None: FakeRag.index(rag, request, accepted)
    w.evidence = TimingOutRecheck(cancel)
    run = await _run(w, cancel)
    assert (run.stopped_on_cancel, run.cache_warnings, rag.stops) == (False, [], int(silent))


async def test_a_recheck_that_runs_out_of_time_stops_a_silent_rag(tmp_path, monkeypatch):
    await _recheck_timeout(tmp_path, monkeypatch, silent=True)


async def test_a_recheck_that_runs_out_of_time_leaves_a_rag_that_answers(tmp_path, monkeypatch):
    await _recheck_timeout(tmp_path, monkeypatch, silent=False)


class CrashingRag(FreezingRag):
    def __init__(self, cancel):
        super().__init__()
        self.cancel_event = cancel

    async def index(self, request, accepted=None):
        self.cancel_event.set()
        raise RagCrashed("SIGKILL")
        yield


async def test_a_rag_that_crashes_after_a_cancel_still_fails_the_run(tmp_path):
    cancel = asyncio.Event()
    rag = CrashingRag(cancel)
    with pytest.raises(RagCrashed):
        await _run(await _linked(tmp_path, rag), cancel)
    assert rag.stops == 0


async def test_the_run_ends_only_after_the_stop(tmp_path):
    cancel = asyncio.Event()
    rag = FreezingRag("index", stop_takes=0.1)
    w = await _linked(tmp_path, rag)

    async def on_outcome(o):
        cancel.set()

    await _run(w, cancel, on_outcome)
    assert rag.stop_over


async def test_nothing_is_asked_without_a_cancel(tmp_path):
    rag = FreezingRag()
    await _run(await _linked(tmp_path, rag), asyncio.Event())
    assert rag.questions == 0
