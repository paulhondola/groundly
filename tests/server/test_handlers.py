import asyncio
import gc
import hashlib
import os
import re
import shutil
import sqlite3
from dataclasses import replace

import pytest
from groundly_contracts.api import FusedPlace, HitExplain, SearchSettings
from groundly_contracts.rag import (
    RagChunk,
    RagFileOutcome,
    RagHeadingsResponse,
    RagHit,
    RagHitExplain,
    RagIndexDone,
    RagIndexedFile,
    RagIndexedResponse,
    RagPageResponse,
    RagSearchResponse,
)
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.indexing import IgnoreRulesFaulty, UnknownSource, application
from groundly_server.modules.indexing.application import SourceIndexer
from groundly_server.modules.jobs.ports import JobStore
from groundly_server.modules.retrieval import (
    GetHeadings,
    GetPage,
    InvalidCitation,
    NotSearchable,
    Search,
    UnknownMaterial,
    citation_uri,
)
from groundly_server.modules.retrieval.application import (
    GetHeadingsHandler,
    GetPageHandler,
    SearchHandler,
)
from groundly_server.modules.subjects import (
    Coverage,
    FolderNotFound,
    FolderOverlapsHome,
    IndexChanged,
    InvalidSubjectName,
    LeftoverSubjectData,
    LinkResult,
    Material,
    NotAFolder,
    SourceNested,
    SubjectNotFound,
    coverage,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog, link_source

from tests.conftest import wait_job
from tests.server.fakes import InMemorySubjectStore, RecordingRevalidator

# The revision of the one-byte file "x" that _indexed_demo indexes.
X_SHA = hashlib.sha256(b"x").hexdigest()


SETTINGS = SearchSettings(
    profile="rrf",
    channels=["dense", "sparse", "bm25"],
    depth=50,
    fusion="rrf",
    rerank_pool=12,
)


class FakeRag:
    """Streams one outcome per sent file, then the done line; `events` replaces that stream."""

    def __init__(self, fail=(), events=None, hit_sha=X_SHA):
        self.hit_sha = hit_sha
        self.requests = []
        self.cancelled = []
        self.closed = False
        self.fail = set(fail)
        self.events = events
        self.held = {}  # (source, relative_path) -> the revision the index holds
        self.asked = []  # the index each `indexed` call named
        self.search_requests = []
        self.page_requests = []

    async def index(self, request, accepted=None):
        self.requests.append(request)
        try:
            if self.events is not None:
                for event in self.events:
                    yield event
                return
            for f in request.files:
                failed = f.relative_path in self.fail
                if failed:
                    self.held.pop((f.source, f.relative_path), None)
                else:
                    self.held[(f.source, f.relative_path)] = f.sha256
                yield RagFileOutcome(
                    source=f.source,
                    relative_path=f.relative_path,
                    status="failed" if failed else "indexed",
                    pages=3,
                    chunks=4,
                    error="broken" if failed else None,
                    sha256=None if failed else f.sha256,
                )
            yield RagIndexDone(done=True, cancelled=False)
        finally:
            self.closed = True

    async def cancel(self, operation):
        self.cancelled.append(operation)

    async def silent(self):
        return False

    async def stop_now(self):
        return True

    async def prepare(self):
        return None

    async def health(self):
        return True

    async def indexed(self, subject, index):
        self.asked.append(index)
        files = [
            RagIndexedFile(source=src, relative_path=rel, sha256=sha)
            for (src, rel), sha in self.held.items()
        ]
        return RagIndexedResponse(title="Standard", files=files)

    async def prune_cache(self, subject, current, removed):
        for f in removed:  # as the service does: the passages of these files go
            self.held.pop((f.source, f.relative_path), None)
        return []

    async def search(self, request):
        self.search_requests.append(request)
        return RagSearchResponse(
            hits=[
                RagHit(
                    source="corpus",
                    relative_path="Lectures/01 processes.pdf",
                    sha256=self.hit_sha,
                    page=3,
                    heading_path="1.2 Deadlock",
                    text="circular wait",
                    handle="a1" * 8,
                    score=0.9,
                )
            ],
            settings=SETTINGS,
        )

    async def page(self, request):
        self.page_requests.append(request)
        return RagPageResponse(
            chunks=[
                RagChunk(
                    page=request.page,
                    heading_path="1.2 Deadlock",
                    text="circular wait",
                    sha256=self.hit_sha,
                    handle="a1" * 8,
                )
            ]
        )


class World:
    def __init__(self, tmp_path, rag=None, store=None):
        self.registry = FileRegistry(tmp_path / "home")
        self.store = store or InMemorySubjectStore()
        self.catalog = SubjectCatalog(self.registry, self.store)
        self.rag = rag or FakeRag()
        self.evidence = RecordingRevalidator()

    async def link(self, subject, folder, name=None) -> LinkResult:
        return await asyncio.to_thread(link_source, self.registry, subject, folder, name)

    async def index(self, subject, sources=None, index="default"):
        indexer = SourceIndexer(self.catalog, self.rag, self.evidence)
        chosen = None if sources is None else list(sources)
        return (await indexer.run(subject, index, chosen)).result

    async def link_and_index(self, subject, folder, name=None):
        link = await self.link(subject, folder, name)
        return await self.index(subject, (link.source,))


def _statuses(result):
    return {f.relative_path: f.status for f in result.files}


def _states(rows):
    return {path: m.status for (_, path), m in rows.items()}


def _indexed(relative_path, sha256=None):
    """By default the revision of a _two_files file, whose content is its own name."""
    return RagFileOutcome(
        source="corpus",
        relative_path=relative_path,
        status="indexed",
        pages=1,
        chunks=1,
        error=None,
        sha256=sha256 or hashlib.sha256(relative_path.split("/")[-1].encode()).hexdigest(),
    )


def _two_files(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("a.md", "b.md"):
        (corpus / name).write_text(name)
    return corpus


async def test_an_outcome_for_a_file_that_was_not_sent_is_refused_by_name(tmp_path):
    rag = FakeRag(events=[_indexed("ghost.md"), RagIndexDone(done=True, cancelled=False)])
    with pytest.raises(RagFailed, match="corpus/ghost.md"):
        await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))


async def test_a_sent_file_with_no_outcome_fails_when_the_run_finished(tmp_path):
    rag = FakeRag(events=[_indexed("a.md"), RagIndexDone(done=True, cancelled=False)])
    result = await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))
    b = next(f for f in result.files if f.relative_path == "b.md")
    assert _statuses(result) == {"a.md": "indexed", "b.md": "failed"}
    assert b.error == "the RAG service returned no outcome for this file"


@pytest.mark.parametrize(
    ("cause", "stored"),
    [
        (
            "cannot open /Users/ana/os/a.md",
            "the file couldn't be read — index the subject again",
        ),
        ("parser failed: no text", "parser failed: no text"),
    ],
)
async def test_a_workers_cause_is_stored_and_reported_without_a_path(tmp_path, cause, stored):
    failed = RagFileOutcome(
        source="corpus",
        relative_path="a.md",
        status="failed",
        pages=None,
        chunks=0,
        error=cause,
        sha256=None,
    )
    events = [failed, _indexed("b.md"), RagIndexDone(done=True, cancelled=False)]
    w = World(tmp_path, FakeRag(events=events))
    await w.link("os", _two_files(tmp_path))
    reported = []

    async def on_outcome(o):
        reported.append(o)

    result = (await _run(w, "os", on_outcome)).result
    assert (await _rows(w))["corpus", "a.md"].error == stored
    for outcomes in (reported, result.files):
        assert {o.relative_path: o.error for o in outcomes} == {"a.md": stored, "b.md": None}


async def test_a_cancelled_run_reports_only_the_files_it_processed(tmp_path):
    rag = FakeRag(events=[_indexed("a.md"), RagIndexDone(done=True, cancelled=True)])
    result = await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))
    assert _statuses(result) == {"a.md": "indexed"}


class StopAfterFirstRag(FakeRag):
    """Commits the first file, then holds the stream until it is cancelled, as the RAG service
    stops after its current file."""

    def __init__(self, cancel_error=None):
        super().__init__()
        self.cancel_error = cancel_error
        self.stopped = asyncio.Event()

    async def index(self, request, accepted=None):
        self.requests.append(request)
        try:
            f = request.files[0]
            self.held[(f.source, f.relative_path)] = f.sha256
            yield _indexed(f.relative_path, f.sha256)
            await self.stopped.wait()
            yield RagIndexDone(done=True, cancelled=True)
        finally:
            self.closed = True

    async def cancel(self, operation):
        self.cancelled.append(operation)
        self.stopped.set()
        if self.cancel_error:
            raise self.cancel_error


async def _let_the_loop_run():
    for _ in range(5):
        await asyncio.sleep(0)


class RegisteringRag(FakeRag):
    """Knows an operation only once it accepts the request, as the RAG service registers a run
    before it sends the response headers: a cancel before that is answered found=False and lost.
    Like the service's worker thread, it checks for a stop straight after emitting a file, before
    Core has read that file's outcome. `on_file(i)` runs as file i starts."""

    def __init__(self, on_post=None, on_file=None):
        super().__init__()
        self.on_post = on_post
        self.on_file = on_file
        self.live = None
        self.stop = False
        self.missed = []

    async def index(self, request, accepted=None):
        self.requests.append(request)
        if self.on_post:
            self.on_post()
        await _let_the_loop_run()  # the request is in flight, not yet registered
        self.live = request.operation
        if accepted is not None:
            accepted.set()  # the headers: the operation is registered
        cancelled = False
        try:
            for i, f in enumerate(request.files):
                if self.stop:
                    cancelled = True
                    break
                if self.on_file:
                    self.on_file(i)
                await _let_the_loop_run()  # the file's extraction and embedding
                self.held[(f.source, f.relative_path)] = f.sha256
                yield _indexed(f.relative_path, f.sha256)
            yield RagIndexDone(done=True, cancelled=cancelled)
        finally:
            self.live = None
            self.closed = True

    async def cancel(self, operation):
        self.cancelled.append(operation)
        if operation == self.live:
            self.stop = True
        else:
            self.missed.append(operation)


class FailingOnceStore(InMemorySubjectStore):
    """Loses Core's record of a file the RAG service committed, as a crash between the two
    commits would."""

    def __init__(self):
        super().__init__()
        self.armed = True

    async def save(self, subject, index, materials):
        if self.armed and any(m.status == "indexed" for m in materials):
            self.armed = False
            raise OSError("disk full")
        await super().save(subject, index, materials)


async def _rows(w, subject="os"):
    return {(m.source, m.relative_path): m for m in await w.store.materials(subject, "default")}


async def _run(w, subject, on_outcome=None, cancel=None):
    return await SourceIndexer(w.catalog, w.rag, w.evidence).run(
        subject, "default", None, on_outcome, cancel
    )


async def test_each_outcome_is_saved_before_it_is_reported(tmp_path):
    corpus = _two_files(tmp_path)
    (corpus / "c.md").write_text("c")
    w = World(tmp_path)
    await w.link_and_index("os", corpus)
    (corpus / "b.md").write_text("b, edited")
    (corpus / "c.md").unlink()
    (corpus / "d.md").write_text("d")
    reported = []

    async def on_outcome(o):
        row = w.store.rows["os"][(o.source, o.relative_path)]
        if o.status in ("indexed", "unchanged"):
            assert (row.status, row.available) == ("indexed", True)
        if o.status == "missing":
            assert row.available is False
        if o.relative_path in ("b.md", "d.md"):
            assert row.sha256 == hashlib.sha256((corpus / o.relative_path).read_bytes()).hexdigest()
        reported.append(o)

    run = await _run(w, "os", on_outcome)
    assert run.stopped_on_cancel is False
    assert sorted(reported, key=lambda o: o.relative_path) == run.result.files
    assert _statuses(run.result) == {
        "a.md": "unchanged",
        "b.md": "indexed",
        "c.md": "missing",
        "d.md": "indexed",
    }
    assert len({r.operation for r in w.rag.requests}) == 2


async def test_cancel_is_forwarded_once_and_committed_files_are_kept(tmp_path):
    w = World(tmp_path, StopAfterFirstRag())
    await w.link("os", _two_files(tmp_path))
    cancel = asyncio.Event()

    async def on_outcome(o):
        cancel.set()

    run = await _run(w, "os", on_outcome, cancel)
    assert run.stopped_on_cancel is True
    assert _statuses(run.result) == {"a.md": "indexed"}
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}
    assert w.rag.cancelled == [w.rag.requests[0].operation]


async def test_a_failed_cancel_still_reads_the_stream_to_its_end(tmp_path, caplog):
    w = World(tmp_path, StopAfterFirstRag(cancel_error=RagFailed("the RAG service is gone")))
    await w.link("os", _two_files(tmp_path))
    cancel = asyncio.Event()

    async def on_outcome(o):
        cancel.set()

    run = await _run(w, "os", on_outcome, cancel)
    assert run.stopped_on_cancel is True
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}
    assert "the RAG service is gone" in caplog.text


async def test_a_cancel_during_the_scan_stops_before_the_rag_run(tmp_path):
    corpus = _two_files(tmp_path)
    w = World(tmp_path, RegisteringRag())
    await w.link_and_index("os", corpus)
    (corpus / "c.md").write_text("c")
    cancel = asyncio.Event()

    async def on_outcome(o):
        cancel.set()  # reported before the RAG run: the scan's own outcomes

    run = await _run(w, "os", on_outcome, cancel)
    assert run.stopped_on_cancel is True
    assert _statuses(run.result) == {"a.md": "unchanged", "b.md": "unchanged"}
    assert (len(w.rag.requests), w.rag.cancelled) == (1, [])
    assert w.store.rows["os"][("corpus", "c.md")].waiting


async def test_a_cancel_right_after_the_request_still_reaches_the_service(tmp_path):
    cancel = asyncio.Event()
    w = World(tmp_path, RegisteringRag(on_post=cancel.set))
    await w.link("os", _two_files(tmp_path))
    run = await _run(w, "os", None, cancel)
    assert (run.stopped_on_cancel, w.rag.missed) == (True, [])
    assert w.rag.cancelled == [w.rag.requests[0].operation]
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}


async def test_a_cancel_during_the_first_of_two_files_stops_before_the_second(tmp_path):
    cancel = asyncio.Event()
    w = World(tmp_path, RegisteringRag(on_file=lambda i: i == 0 and cancel.set()))
    await w.link("os", _two_files(tmp_path))
    run = await _run(w, "os", None, cancel)
    assert (run.stopped_on_cancel, w.rag.missed) == (True, [])
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}


@pytest.mark.parametrize("sends", ["last file", "no file"])
async def test_a_cancel_that_stops_nothing_still_cleans_up(tmp_path, sends):
    corpus = _two_files(tmp_path)
    w = World(tmp_path, RegisteringRag())
    await w.link_and_index("os", corpus)
    (corpus / ".groundly").mkdir()
    (corpus / ".groundly/ignore").write_text("b.md\n")
    cancel = asyncio.Event()
    if sends == "last file":
        (corpus / "a.md").write_text("a, edited")
        w.rag.on_file = lambda i: cancel.set()
    else:
        cancel.set()
    w.evidence.calls.clear()
    run = await _run(w, "os", None, cancel)
    assert (run.stopped_on_cancel, w.rag.missed) == (False, [])
    assert list(w.rag.held) == [("corpus", "a.md")]
    assert w.evidence.calls == [("os", "default")]


async def test_the_cancel_watcher_ends_when_the_stream_fails(tmp_path):
    rag = FakeRag(events=[_indexed("ghost.md")])
    w = World(tmp_path, rag)
    await w.link("os", _two_files(tmp_path))
    before = asyncio.all_tasks()
    with pytest.raises(RagFailed, match="corpus/ghost.md"):
        await _run(w, "os", None, asyncio.Event())
    assert asyncio.all_tasks() == before
    assert (rag.closed, rag.cancelled) == (True, [])


async def test_the_cancel_watcher_ends_when_the_run_is_cancelled(tmp_path):
    w = World(tmp_path, StopAfterFirstRag())
    await w.link("os", _two_files(tmp_path))
    committed = asyncio.Event()

    async def on_outcome(o):
        committed.set()

    before = asyncio.all_tasks()
    task = asyncio.create_task(_run(w, "os", on_outcome, asyncio.Event()))
    await committed.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert asyncio.all_tasks() == before
    assert (w.rag.closed, w.rag.cancelled) == (True, [])
    assert _states(await _rows(w)) == {"a.md": "indexed", "b.md": None}


async def test_a_cancel_with_nothing_to_send_never_reaches_the_rag_service(tmp_path):
    w = World(tmp_path)
    await w.link_and_index("os", _two_files(tmp_path))
    cancel = asyncio.Event()
    cancel.set()
    run = await _run(w, "os", None, cancel)
    assert run.stopped_on_cancel is False
    assert (len(w.rag.requests), w.rag.cancelled) == (1, [])


async def test_the_cancel_watcher_ends_with_the_run(tmp_path):
    w = World(tmp_path)
    await w.link("os", _two_files(tmp_path))
    before = asyncio.all_tasks()
    run = await _run(w, "os", None, asyncio.Event())
    assert run.stopped_on_cancel is False
    assert asyncio.all_tasks() == before
    assert w.rag.cancelled == []


async def test_evidence_is_rechecked_once_after_the_outcomes_are_saved(tmp_path):
    w = World(tmp_path)
    saved = []

    class Evidence:
        async def revalidate(self, subject, index, cancel=None):
            saved.append(
                sorted(m.relative_path for m in await w.store.materials(subject, "default"))
            )

    w.evidence = Evidence()
    await w.link_and_index("os", _two_files(tmp_path))
    assert saved == [["a.md", "b.md"]]
    await w.index("os")  # nothing to send: a missed check is still made up
    assert len(saved) == 2


@pytest.mark.parametrize("cancelled_by", ["the service", "the caller"])
async def test_only_a_stopped_run_skips_the_evidence_recheck(tmp_path, cancelled_by):
    cancel = asyncio.Event()
    by_service = cancelled_by == "the service"
    done = RagIndexDone(done=True, cancelled=by_service)
    w = World(tmp_path, FakeRag(events=[_indexed("a.md"), done]))
    await w.link("os", _two_files(tmp_path))

    async def on_outcome(o):
        if not by_service:
            cancel.set()

    await _run(w, "os", on_outcome, cancel)
    assert w.evidence.calls == ([] if by_service else [("os", "default")])


async def test_a_failed_recheck_leaves_the_run_as_it_was_and_is_logged_by_type(tmp_path, caplog):
    w = World(tmp_path)

    class Evidence:
        async def revalidate(self, subject, index, cancel=None):
            raise ValueError("course/a.md has a secret")

    w.evidence = Evidence()
    result = await w.link_and_index("os", _two_files(tmp_path))
    assert _statuses(result) == {"a.md": "indexed", "b.md": "indexed"}
    assert "ValueError" in caplog.text and "secret" not in caplog.text


async def test_a_committed_but_unrecorded_file_is_reprocessed_next_time(tmp_path):
    w = World(tmp_path, store=FailingOnceStore())
    await w.link("os", _two_files(tmp_path))
    with pytest.raises(OSError, match="disk full"):
        await _run(w, "os")
    assert w.rag.closed is True  # the stream is closed, not left for the garbage collector
    assert _states(await _rows(w)) == {"a.md": None, "b.md": None}
    run = await _run(w, "os")
    assert [f.relative_path for f in w.rag.requests[1].files] == ["a.md", "b.md"]
    assert _statuses(run.result) == {"a.md": "indexed", "b.md": "indexed"}


async def test_a_duplicate_outcome_is_refused_by_name(tmp_path):
    rag = FakeRag(events=[_indexed("a.md"), _indexed("a.md")])
    with pytest.raises(RagFailed, match="twice.*corpus/a.md|corpus/a.md.*twice"):
        await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))
    assert rag.closed is True


async def test_reindex_sends_only_new_modified_and_failed_files(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (corpus / name).write_text(name)
    w = World(tmp_path, FakeRag(fail={"c.md"}))
    first = await w.link_and_index("os", corpus)
    assert _statuses(first) == {"a.md": "indexed", "b.md": "indexed", "c.md": "failed"}
    w.rag.fail.clear()
    (corpus / "b.md").write_text("b, edited")
    os.utime(corpus / "b.md", ns=(1, 1))
    result = await w.index("os")
    assert [f.relative_path for f in w.rag.requests[1].files] == ["b.md", "c.md"]
    assert _statuses(result) == {"a.md": "unchanged", "b.md": "indexed", "c.md": "indexed"}
    assert {f.source for f in result.files} == {"corpus"}
    assert w.store.rows["os"][("corpus", "b.md")].mtime_ns == 1


@pytest.mark.parametrize("sql", [False, True], ids=["memory", "sql"])
async def test_a_deleted_file_is_missing_and_kept_then_returns(tmp_path, sql):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("a")
    (corpus / "b.md").write_text("b")
    w = World(tmp_path, store=SqlSubjectStore(SubjectDatabase(tmp_path / "home")) if sql else None)

    async def b_available():
        rows = {m.relative_path: m for m in await w.store.materials("os", "default")}
        return rows["b.md"].available

    await w.link_and_index("os", corpus)
    (corpus / "b.md").unlink()
    result = await w.index("os")
    assert _statuses(result) == {"a.md": "unchanged", "b.md": "missing"}
    assert await b_available() is False
    assert len(w.rag.requests) == 1  # nothing new to send
    (corpus / "b.md").write_text("b")
    result = await w.index("os")
    assert _statuses(result)["b.md"] == "indexed"  # its passages were cleaned up
    assert await b_available() is True
    assert [f.relative_path for f in w.rag.requests[1].files] == ["b.md"]
    assert _statuses(await w.index("os", ("corpus", "corpus")))["b.md"] == "unchanged"


async def test_a_file_path_is_refused_with_its_folder_named(tmp_path):
    (tmp_path / "x.md").write_text("x")
    w = World(tmp_path)
    with pytest.raises(NotAFolder, match=re.escape(f"groundly index os {tmp_path}")):
        await w.link("os", tmp_path / "x.md")
    assert not (tmp_path / "home" / "subjects" / "os").exists()


async def test_linking_the_same_folder_through_a_symlink_reuses_the_source(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (tmp_path / "alias").symlink_to(corpus)
    w = World(tmp_path)
    assert await w.link("os", corpus) == LinkResult("corpus", created=True)
    assert await w.link("os", tmp_path / "alias", name="other") == LinkResult(
        "corpus", created=False
    )
    assert [s.name for s in w.registry.sources("os")] == ["corpus"]


async def test_concurrent_links_to_one_subject_all_land(tmp_path):
    folders = []
    for i in range(12):
        (tmp_path / f"f{i}").mkdir()
        folders.append(tmp_path / f"f{i}")
    for trial in range(5):
        w = World(tmp_path / f"t{trial}")
        results = await asyncio.gather(*(w.link("os", f) for f in folders))
        assert all(r.created for r in results)
        assert sorted(s.name for s in w.registry.sources("os")) == sorted(f.name for f in folders)


async def test_a_case_variant_of_a_linked_folder_is_the_same_source(tmp_path):
    course = tmp_path / "Course"
    (course / "Labs").mkdir(parents=True)
    if not os.path.exists(tmp_path / "COURSE"):
        pytest.skip("the file system is case-sensitive")
    w = World(tmp_path)
    assert await w.link("os", course) == LinkResult("Course", created=True)
    assert await w.link("os", tmp_path / "course") == LinkResult("Course", created=False)
    with pytest.raises(SourceNested, match="inside source Course"):
        await w.link("os", tmp_path / "COURSE" / "Labs")
    assert [s.name for s in w.registry.sources("os")] == ["Course"]


async def test_a_symlink_alias_cannot_nest_with_a_linked_folder(tmp_path):
    course = tmp_path / "Course"
    (course / "Labs").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(course)
    w = World(tmp_path)
    await w.link("os", course / "Labs")
    with pytest.raises(SourceNested, match="contains source Labs"):
        await w.link("os", tmp_path / "alias")


async def test_the_groundly_home_never_overlaps_a_linked_folder(tmp_path):
    w = World(tmp_path)
    inside = tmp_path / "home" / "notes"
    inside.mkdir(parents=True)
    for folder in (tmp_path, tmp_path / "home", inside):
        with pytest.raises(FolderOverlapsHome, match="Groundly's own folder"):
            await w.link("os", folder)
    assert w.registry.manifest("os") is None


async def test_a_missing_folder_is_named(tmp_path):
    with pytest.raises(FolderNotFound, match=re.escape(f"no folder at {tmp_path / 'none'}")):
        await World(tmp_path).link("os", tmp_path / "none")


async def test_two_sources_with_a_readme_each_are_both_indexed(tmp_path):
    w = World(tmp_path)
    for lab in ("lab1", "lab2"):
        (tmp_path / lab).mkdir()
        (tmp_path / lab / "README.md").write_text(lab)
        await w.link("os", tmp_path / lab)
    result = await w.index("os")
    assert [(f.source, f.relative_path, f.status) for f in result.files] == [
        ("lab1", "README.md", "indexed"),
        ("lab2", "README.md", "indexed"),
    ]
    assert set(w.store.rows["os"]) == {("lab1", "README.md"), ("lab2", "README.md")}


async def test_leftover_phase_1_data_is_refused(tmp_path):
    (tmp_path / "home" / "subjects" / "os").mkdir(parents=True)
    (tmp_path / "home" / "subjects" / "os" / "subject.db").write_bytes(b"")
    (tmp_path / "corpus").mkdir()
    with pytest.raises(LeftoverSubjectData, match=re.escape(str(tmp_path / "home"))):
        await World(tmp_path).link("os", tmp_path / "corpus")


async def test_an_unknown_source_names_the_subjects_sources(tmp_path):
    (tmp_path / "corpus").mkdir()
    w = World(tmp_path)
    await w.link("os", tmp_path / "corpus")
    with pytest.raises(UnknownSource, match="no source named labs in os — its sources: corpus"):
        await w.index("os", ("labs",))


async def test_indexing_a_subject_without_a_manifest_names_how_to_create_it(tmp_path):
    with pytest.raises(SubjectNotFound, match="groundly index os <folder>"):
        await World(tmp_path).index("os")


async def test_an_unplugged_source_is_unavailable_and_nothing_goes_missing(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("a")
    w = World(tmp_path)
    await w.link_and_index("os", corpus)
    corpus.rename(tmp_path / "unplugged")
    result = await w.index("os")
    assert result.unavailable_sources == ["corpus"] and result.files == []
    assert w.store.rows["os"][("corpus", "a.md")].available is True


async def test_symlinks_unreadable_files_and_unlisted_folders_are_reported(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "locked").mkdir(parents=True)
    (corpus / "ok.md").write_text("ok")
    (corpus / "secret.md").write_text("s")
    (corpus / "link.md").symlink_to(corpus / "ok.md")
    w = World(tmp_path)
    (corpus / "secret.md").chmod(0)
    (corpus / "locked").chmod(0)
    try:
        result = await w.link_and_index("os", corpus)
    finally:
        (corpus / "secret.md").chmod(0o600)
        (corpus / "locked").chmod(0o700)
    by_path = {f.relative_path: f for f in result.files}
    assert (by_path["link.md"].status, by_path["link.md"].error) == (
        "skipped",
        "symlink — not followed",
    )
    assert (by_path["locked"].status, by_path["locked"].error) == (
        "failed",
        "cannot list folder — check its permissions, or whether its drive is plugged in",
    )
    assert by_path["secret.md"].status == "failed"
    assert by_path["secret.md"].error.startswith("cannot read:")
    assert [f.relative_path for f in w.rag.requests[0].files] == ["ok.md"]


async def _indexed_demo(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "Lectures").mkdir(parents=True)
    (corpus / "Lectures" / "01 processes.pdf").write_text("x")
    w = World(tmp_path)
    await w.link_and_index("demo", corpus)
    return w, corpus


async def _search(w):
    return await SearchHandler(w.catalog, FakeRag()).handle(Search("demo", "deadlock"))


async def test_search_builds_the_citation_from_source_and_path(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    hit = (await _search(w)).hits[0]
    assert hit.uri == "groundly://demo/corpus/Lectures/01%20processes.pdf#page=3"
    assert (hit.source, hit.available) == ("corpus", True)


def test_citation_omits_the_fragment_without_a_page():
    assert (
        citation_uri("demo", "corpus", "Labs/README.md", None)
        == "groundly://demo/corpus/Labs/README.md"
    )


async def test_a_missing_files_passages_are_dropped(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    (corpus / "Lectures" / "01 processes.pdf").unlink()
    await w.index("demo")
    assert (await _search(w)).hits == []


async def test_hits_from_an_unplugged_source_are_unavailable(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    shutil.rmtree(corpus)
    assert (await _search(w)).hits[0].available is False


async def test_hits_from_an_unlisted_source_are_unavailable(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    (tmp_path / "home" / "subjects" / "demo" / "sources.toml").write_text("")
    assert (await _search(w)).hits[0].available is False


@pytest.mark.parametrize("name", ["../x", "a/b", "", "-x", "x\n"])
async def test_bad_subject_names_are_refused_before_any_io(name, tmp_path):
    w = World(tmp_path)
    with pytest.raises(InvalidSubjectName):
        await SearchHandler(w.catalog, FakeRag()).handle(Search(name, "q"))
    with pytest.raises(InvalidSubjectName):
        await w.link(name, tmp_path)
    assert not (tmp_path / "home").exists()


async def test_search_of_an_unknown_subject_names_how_to_create_it(tmp_path):
    w = World(tmp_path)
    with pytest.raises(SubjectNotFound, match="index it first: groundly index demo <folder>"):
        await SearchHandler(w.catalog, FakeRag()).handle(Search("demo", "q"))


async def test_a_lost_index_is_rebuilt_by_an_ordinary_reindex(tmp_path):
    corpus = _two_files(tmp_path)
    w = World(tmp_path)
    await w.link_and_index("os", corpus)
    assert _statuses(await w.index("os")) == {"a.md": "unchanged", "b.md": "unchanged"}
    w.rag.held.clear()  # index.db deleted, or rebuilt for another embedding model
    assert _statuses(await w.index("os")) == {"a.md": "indexed", "b.md": "indexed"}
    assert [f.relative_path for f in w.rag.requests[-1].files] == ["a.md", "b.md"]


async def test_only_the_files_the_index_lacks_are_sent_again(tmp_path):
    corpus = _two_files(tmp_path)
    w = World(tmp_path)
    await w.link_and_index("os", corpus)
    w.rag.held[("corpus", "b.md")] = "0" * 64  # the index holds another revision of b.md
    assert _statuses(await w.index("os")) == {"a.md": "unchanged", "b.md": "indexed"}


async def test_an_outcome_at_another_revision_than_sent_is_refused(tmp_path):
    rag = FakeRag(events=[_indexed("a.md", "0" * 64), RagIndexDone(done=True, cancelled=False)])
    with pytest.raises(RagFailed, match="corpus/a.md at another revision"):
        await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))


async def test_a_passage_from_an_earlier_revision_is_dropped(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    search = SearchHandler(w.catalog, FakeRag(hit_sha="0" * 64))
    assert (await search.handle(Search("demo", "deadlock"))).hits == []
    assert len((await _search(w)).hits) == 1


async def test_a_passage_of_a_file_core_does_not_know_is_never_returned(tmp_path, caplog):
    w = World(tmp_path)
    corpus = tmp_path / "corpus"
    (corpus / "Lectures").mkdir(parents=True)
    (corpus / "Lectures" / "other.pdf").write_text("x")
    await w.link_and_index("demo", corpus)
    assert (await _search(w)).hits == []
    assert "unknown file" in caplog.text


async def test_a_rebuilt_index_brings_back_the_sources_that_were_not_chosen(tmp_path):
    w = World(tmp_path)
    await w.link_and_index("os", _two_files(tmp_path))
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    w.rag.held.clear()  # the index was rebuilt: every source's chunks are gone
    await w.link_and_index("os", labs)
    sent = {(f.source, f.relative_path) for f in w.rag.requests[-1].files}
    assert sent == {("labs", "l.md"), ("corpus", "a.md"), ("corpus", "b.md")}


async def test_get_page_tracks_availability_and_unknowns(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    uri = citation_uri("demo", "corpus", "Lectures/01 processes.pdf", 3)

    page = await GetPageHandler(w.catalog, FakeRag()).handle(GetPage(uri))
    assert (page.uri, len(page.chunks)) == (uri, 1)
    assert (page.chunks[0].uri, page.chunks[0].available) == (uri, True)

    shutil.rmtree(corpus)
    unavailable = await GetPageHandler(w.catalog, FakeRag()).handle(GetPage(uri))
    assert unavailable.chunks[0].available is False

    with pytest.raises(UnknownMaterial, match="demo has no material corpus/nope.pdf"):
        await GetPageHandler(w.catalog, FakeRag()).handle(
            GetPage("groundly://demo/corpus/nope.pdf#page=1")
        )

    with pytest.raises(SubjectNotFound, match="no subject named other"):
        await GetPageHandler(w.catalog, FakeRag()).handle(
            GetPage("groundly://other/corpus/Lectures/01%20processes.pdf#page=1")
        )

    with pytest.raises(InvalidCitation, match="not a groundly citation uri"):
        await GetPageHandler(w.catalog, FakeRag()).handle(
            GetPage("groundly://demo/corpus/%2e%2e/x.pdf")
        )


LECTURE = "Lectures/01 processes.pdf"
NEW_SHA = "f" * 64
THEN_INDEX = " — connect its source if it is unplugged, then run `groundly index demo`"


async def _set(w, path=LECTURE, **values):
    """Change what `subject.db` says of one file of the demo course, adding it if unknown."""
    row = next(iter(await w.store.materials("demo", "default")))
    known = {m.relative_path: m for m in await w.store.materials("demo", "default")}
    await w.store.save(
        "demo", "default", [replace(known.get(path, row), relative_path=path, **values)]
    )


def _page_uri(path=LECTURE):
    return citation_uri("demo", "corpus", path, 3)


async def test_a_search_names_the_files_to_leave_out(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    await _set(w, "new.md", status=None)
    await _set(w, "broken.md", status="failed", error="broken")
    await _set(w, "gone.md", available=False)
    rag = FakeRag()

    await SearchHandler(w.catalog, rag).handle(Search("demo", "deadlock"))

    assert [(f.source, f.relative_path) for f in rag.search_requests[0].leave_out] == [
        ("corpus", "broken.md"),
        ("corpus", "gone.md"),
        ("corpus", "new.md"),
    ]


@pytest.mark.parametrize(
    "change", [{"sha256": NEW_SHA, "status": None}, {"sha256": NEW_SHA}, {"available": False}]
)
async def test_a_hit_whose_file_changed_during_the_search_is_dropped(tmp_path, change):
    w, _ = await _indexed_demo(tmp_path)
    await _set(w, "other.md")

    def hit(path, rank):
        return RagHit(
            source="corpus",
            relative_path=path,
            sha256=X_SHA,
            page=1,
            heading_path=None,
            text=path,
            handle="a1" * 8,
            score=1 / (60 + rank),
            explain=RagHitExplain(
                channels={"dense": rank},
                fused_score=1 / (60 + rank),
                fused_rank=rank,
                other_methods={},
            ),
        )

    class TwoHits(FakeRag):
        async def search(self, request):
            await _set(w, **change)
            return RagSearchResponse(hits=[hit(LECTURE, 1), hit("other.md", 2)], settings=SETTINGS)

    result = await SearchHandler(w.catalog, TwoHits()).handle(
        Search("demo", "deadlock", explain=True)
    )

    assert [h.relative_path for h in result.hits] == ["other.md"]
    assert result.explain is not None
    assert [e.fused_rank for e in result.explain] == [2]


@pytest.mark.parametrize(
    ("path", "values", "cause"),
    [
        (LECTURE, {"sha256": NEW_SHA, "status": None}, "changed since it was indexed" + THEN_INDEX),
        ("new.md", {"status": None}, "isn't indexed yet" + THEN_INDEX),
        (LECTURE, {"status": "failed", "error": "broken"}, "couldn't be read: broken"),
        (LECTURE, {"status": "skipped", "error": "too big"}, "isn't read: too big"),
    ],
    ids=["changed", "new", "failed", "skipped"],
)
async def test_a_page_read_is_refused_with_its_cause(tmp_path, path, values, cause):
    w, _ = await _indexed_demo(tmp_path)
    await _set(w, path, **values)
    rag = FakeRag()

    with pytest.raises(NotSearchable) as exc:
        await GetPageHandler(w.catalog, rag).handle(GetPage(_page_uri(path)))

    assert str(exc.value) == f"corpus/{path} {cause}"
    assert rag.page_requests == []


@pytest.mark.parametrize("passages", [True, False], ids=["passages", "none"])
@pytest.mark.parametrize(
    "change",
    [{"sha256": NEW_SHA, "status": None}, {"sha256": NEW_SHA}],
    ids=["waiting", "indexed again"],
)
async def test_a_page_read_is_refused_when_the_scan_moved_meanwhile(tmp_path, change, passages):
    w, _ = await _indexed_demo(tmp_path)

    class Moved(FakeRag):
        async def page(self, request):
            await _set(w, **change)
            return await super().page(request) if passages else RagPageResponse(chunks=[])

    with pytest.raises(NotSearchable) as exc:
        await GetPageHandler(w.catalog, Moved()).handle(GetPage(_page_uri()))

    assert str(exc.value) == f"corpus/{LECTURE} changed since it was indexed{THEN_INDEX}"


async def test_a_page_of_another_revision_is_refused(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    with pytest.raises(NotSearchable, match="changed since it was indexed"):
        await GetPageHandler(w.catalog, FakeRag(hit_sha="0" * 64)).handle(GetPage(_page_uri()))


async def test_a_deleted_files_page_is_unknown(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    (corpus / "Lectures" / "01 processes.pdf").unlink()
    await w.index("demo")
    rag = FakeRag()

    with pytest.raises(UnknownMaterial):
        await GetPageHandler(w.catalog, rag).handle(GetPage(_page_uri()))

    assert rag.page_requests == []


async def test_past_the_last_page_is_empty(tmp_path):
    w, _ = await _indexed_demo(tmp_path)

    class Ended(FakeRag):
        async def page(self, request):
            return RagPageResponse(chunks=[])

    assert (await GetPageHandler(w.catalog, Ended()).handle(GetPage(_page_uri()))).chunks == []


async def test_a_file_that_finished_indexing_during_the_search_is_still_counted(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    await _set(w, "late.md", status=None)

    class Finishes(FakeRag):
        async def search(self, request):
            await _set(w, "late.md", status="indexed")
            return await super().search(request)

    result = await SearchHandler(w.catalog, Finishes()).handle(Search("demo", "deadlock"))

    assert [h.relative_path for h in result.hits] == [LECTURE]
    assert (result.waiting, result.failed) == (1, 0)


async def test_search_drops_unknown_file_together_with_its_explain_entry(tmp_path, caplog):
    w, _ = await _indexed_demo(tmp_path)

    class ExplainRag(FakeRag):
        def __init__(self) -> None:
            super().__init__()
            self.search_requests = []

        async def search(self, request):
            self.search_requests.append(request)
            return RagSearchResponse(
                hits=[
                    RagHit(
                        source="corpus",
                        relative_path="Lectures/ghost.pdf",
                        sha256=self.hit_sha,
                        page=1,
                        heading_path="Ghost",
                        text="unknown passage",
                        handle="a1" * 8,
                        score=1 / 61,
                        explain=RagHitExplain(
                            channels={"dense": 1},
                            fused_score=1 / 61,
                            fused_rank=1,
                            other_methods={},
                        ),
                    ),
                    RagHit(
                        source="corpus",
                        relative_path="Lectures/01 processes.pdf",
                        sha256=self.hit_sha,
                        page=3,
                        heading_path="1.2 Deadlock",
                        text="circular wait",
                        handle="a1" * 8,
                        score=1 / 62,
                        explain=RagHitExplain(
                            channels={"dense": 2},
                            fused_score=1 / 62,
                            fused_rank=2,
                            other_methods={"other": FusedPlace(score=0.5, rank=1)},
                        ),
                    ),
                ],
                settings=SETTINGS,
            )

    rag = ExplainRag()
    result = await SearchHandler(w.catalog, rag).handle(Search("demo", "deadlock", explain=True))
    assert rag.search_requests[0].explain is True
    assert rag.search_requests[0].rerank is True
    assert [h.relative_path for h in result.hits] == ["Lectures/01 processes.pdf"]
    assert result.explain == [
        HitExplain(
            channels={"dense": 2},
            fused_score=1 / 62,
            fused_rank=2,
            other_methods={"other": FusedPlace(score=0.5, rank=1)},
            rerank_score=None,
        )
    ]
    assert result.settings == SETTINGS
    assert "unknown file" in caplog.text

    plain = await SearchHandler(w.catalog, rag).handle(Search("demo", "deadlock", rerank=False))
    assert rag.search_requests[1].explain is False
    assert rag.search_requests[1].rerank is False
    assert plain.explain is None


async def test_models_are_fetched_once_before_any_file_and_only_when_needed(tmp_path):
    events: list[str] = []

    class PrepareRag(FakeRag):
        async def prepare(self) -> None:
            events.append("prepare")

        async def index(self, request, accepted=None):
            events.append("index")
            async for item in super().index(request, accepted):
                yield item

    rag = PrepareRag()
    corpus = _two_files(tmp_path)
    w = World(tmp_path, rag)
    await w.link_and_index("os", corpus)
    assert events == ["prepare", "index"]

    events.clear()
    again = await w.index("os")
    assert _statuses(again) == {"a.md": "unchanged", "b.md": "unchanged"}
    assert events == []


async def test_a_failed_fetch_fails_the_run_before_any_file(tmp_path):
    class FailingPrepareRag(FakeRag):
        async def prepare(self) -> None:
            raise RagFailed("could not install bge-m3: no network")

    rag = FailingPrepareRag()
    w = World(tmp_path, rag)
    with pytest.raises(RagFailed, match="could not install bge-m3: no network"):
        await w.link_and_index("os", _two_files(tmp_path))
    assert rag.requests == []
    assert _states(await _rows(w)) == {"a.md": None, "b.md": None}


async def test_cancelling_during_the_fetch_stops_with_no_outcomes(tmp_path):
    class SlowPrepareRag(FakeRag):
        def __init__(self) -> None:
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def prepare(self) -> None:
            self.entered.set()
            await self.release.wait()

    rag = SlowPrepareRag()
    w = World(tmp_path, rag)
    await w.link("os", _two_files(tmp_path))
    cancel = asyncio.Event()
    task = asyncio.create_task(_run(w, "os", cancel=cancel))
    try:
        await asyncio.wait_for(rag.entered.wait(), timeout=2.0)
        cancel.set()
        run = await asyncio.wait_for(task, timeout=2.0)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert run.stopped_on_cancel is True
    assert run.result.files == []
    assert rag.requests == []
    assert _states(await _rows(w)) == {"a.md": None, "b.md": None}


async def test_external_cancel_during_prepare_cancels_child_task_and_retrieves_exception(tmp_path):
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, object]] = []
    prev_handler = loop.get_exception_handler()

    def _capture(cur_loop: asyncio.AbstractEventLoop, context: dict[str, object]) -> None:
        unhandled.append(context)
        if prev_handler is not None:
            prev_handler(cur_loop, context)

    class FailingCancelledPrepareRag(FakeRag):
        def __init__(self) -> None:
            super().__init__()
            self.entered = asyncio.Event()
            self.cleaned_up = asyncio.Event()

        async def prepare(self) -> None:
            self.entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cleaned_up.set()
                raise RuntimeError("prepare cleanup boom")

    rag = FailingCancelledPrepareRag()
    w = World(tmp_path, rag)
    await w.link("os", _two_files(tmp_path))
    loop.set_exception_handler(_capture)
    try:
        task = asyncio.create_task(_run(w, "os", cancel=asyncio.Event()))
        await asyncio.wait_for(rag.entered.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert rag.cleaned_up.is_set()
        gc.collect()
        await asyncio.sleep(0)
        assert unhandled == []
    finally:
        loop.set_exception_handler(prev_handler)


async def test_prune_cache_skips_a_stopped_run_and_preserves_offline_and_unselected_sources(
    tmp_path,
):
    class RecordingRag(FakeRag):
        def __init__(self):
            super().__init__()
            self.prune_calls = []

        async def prune_cache(self, subject, current, removed):
            self.prune_calls.append((subject, current, removed))
            return []

    rag = RecordingRag()
    w = World(tmp_path, rag)
    s1 = tmp_path / "s1"
    s1.mkdir()
    (s1 / "a.md").write_text("a")
    s2 = tmp_path / "s2"
    s2.mkdir()
    (s2 / "b.md").write_text("b")
    await w.link("os", s1, "s1")
    await w.link("os", s2, "s2")
    await w.index("os")
    assert len(rag.prune_calls) == 1

    # A run that sends no file has nothing to stop: it is complete, so a cancel changes nothing.
    rag.prune_calls.clear()
    cancel = asyncio.Event()

    async def cancel_after_scan(_outcome):
        cancel.set()

    run = await SourceIndexer(w.catalog, rag, w.evidence).run(
        "os", "default", ["s1"], on_outcome=cancel_after_scan, cancel=cancel
    )
    assert not run.stopped_on_cancel
    assert len(rag.prune_calls) == 1

    # Cancelled run must not prune.
    rag.prune_calls.clear()
    (s1 / "a.md").write_text("a2")
    cancel = asyncio.Event()
    cancel.set()
    await SourceIndexer(w.catalog, rag, w.evidence).run("os", "default", ["s1"], cancel=cancel)
    assert rag.prune_calls == []

    # Offline s1 + unselected s2: neither appears in current or removed.
    rag.prune_calls.clear()
    shutil.rmtree(s1)
    await w.index("os", ["s1"])
    assert len(rag.prune_calls) == 1
    _, current, removed = rag.prune_calls[0]
    assert current == [] and removed == []


async def test_a_copy_request_queues_a_job_that_remembers_the_folder(core, tmp_path):
    app, client = core
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "a.md").write_text("# A\n\nA page fault.")
    r = await client.post("/api/subjects/os/index", json={"path": str(folder), "copy": True})
    assert r.status_code == 202, r.text
    assert r.json()["sources"] == ["course"] and "params" not in r.json()
    store = await app.state.dishka_container.get(JobStore)
    job = await store.get(r.json()["id"])
    mirror = {"course": str(folder.resolve())}
    assert job is not None and job.params == {"index": "default", "mirror": mirror}
    await wait_job(client, r.json()["id"])


async def test_a_copy_without_a_folder_is_refused(core):
    _app, client = core
    r = await client.post("/api/subjects/os/index", json={"copy": True})
    assert r.status_code == 422 and "pass the folder to copy" in r.json()["detail"]


def _sql_world(tmp_path, rag=None):
    return World(tmp_path, rag, SqlSubjectStore(SubjectDatabase(tmp_path / "home")))


def _sent(w):
    return [f.relative_path for f in w.rag.requests[-1].files]


class Cancels(FakeRag):
    """While `stopping`, ends a run as cancelled before its first file."""

    stopping = False

    async def index(self, request, accepted=None):
        if self.stopping:
            self.requests.append(request)
            yield RagIndexDone(done=True, cancelled=True)
            return
        async for event in super().index(request, accepted):
            yield event


class Dies(Cancels):
    async def index(self, request, accepted=None):
        if self.stopping:
            self.requests.append(request)
            raise RagUnavailable("the RAG service stopped")
        async for event in super().index(request, accepted):
            yield event


async def test_the_scan_is_recorded_before_anything_is_sent(tmp_path):
    seen = []

    class Looks(FakeRag):
        async def index(self, request, accepted=None):
            seen.append(await _rows(w))
            async for event in super().index(request, accepted):
                yield event

    w = _sql_world(tmp_path, Looks())
    await w.link_and_index("os", _two_files(tmp_path))
    assert _states(seen[0]) == {"a.md": None, "b.md": None}
    assert all(m.waiting for m in seen[0].values())


@pytest.mark.parametrize("rag", [Dies, Cancels], ids=["the service dies", "a cancel"])
async def test_a_run_that_dies_on_its_first_file_leaves_the_rest_waiting(tmp_path, rag):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path, rag())
    await w.link_and_index("os", corpus)
    del w.rag.held[("corpus", "a.md")]  # lost
    (corpus / "b.md").write_text("b, edited")
    (corpus / "c.md").write_text("c")
    w.rag.stopping = True
    if rag is Dies:
        with pytest.raises(RagUnavailable):
            await w.index("os")
    else:
        await w.index("os")
    rows = await _rows(w)
    assert all(m.waiting for m in rows.values()) and len(rows) == 3
    assert {path: m.changed for (_, path), m in rows.items()} == {
        "a.md": False,
        "b.md": True,
        "c.md": False,
    }
    assert len(w.evidence.calls) == 1
    w.rag.stopping = False
    await w.index("os")
    assert _sent(w) == ["a.md", "b.md", "c.md"]
    assert all(m.searchable for m in (await _rows(w)).values())
    assert len(w.evidence.calls) == 2


async def test_an_edit_that_was_undone_is_searchable_without_being_sent(tmp_path):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path, Cancels())
    await w.link_and_index("os", corpus)
    w.rag.stopping = True
    (corpus / "a.md").write_text("a, edited")
    await w.index("os")
    assert (await _rows(w))["corpus", "a.md"].waiting
    (corpus / "a.md").write_text("a.md")

    async def refused():
        raise AssertionError("prepare was called with nothing to send")

    w.rag.prepare = refused
    result = await w.index("os")
    a = next(f for f in result.files if f.relative_path == "a.md")
    assert (a.status, a.pages, a.chunks) == ("unchanged", 3, 4)
    assert len(w.rag.requests) == 2
    assert (await _rows(w))["corpus", "a.md"].searchable


@pytest.mark.parametrize("left", ["waiting", "failed"])
async def test_a_touched_waiting_or_failed_file_is_still_sent(tmp_path, left):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path, Cancels())
    await w.link_and_index("os", corpus)
    (corpus / "a.md").write_text("a, edited")
    if left == "waiting":
        w.rag.stopping = True
    else:
        w.rag.fail = {"a.md"}
    await w.index("os")
    assert getattr((await _rows(w))["corpus", "a.md"], left)
    os.utime(corpus / "a.md", ns=(1, 1))
    w.rag.stopping, w.rag.fail = False, set()
    await w.index("os")
    assert _sent(w) == ["a.md"]


async def test_a_waiting_file_of_a_source_that_returns_is_sent(tmp_path):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path, Cancels())
    w.rag.stopping = True
    await w.link_and_index("os", corpus)
    corpus.rename(tmp_path / "unplugged")
    w.rag.stopping = False
    await w.index("os")
    assert len(w.rag.requests) == 1 and all(m.waiting for m in (await _rows(w)).values())
    (tmp_path / "unplugged").rename(corpus)
    await w.index("os")
    assert _sent(w) == ["a.md", "b.md"]


async def test_a_known_file_that_cannot_be_read_fails_and_is_read_again(tmp_path):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path)
    await w.link_and_index("os", corpus)
    before = (await _rows(w))["corpus", "a.md"]
    (corpus / "a.md").write_text("a, edited")  # locking alone would never open it
    (corpus / "a.md").chmod(0)
    try:
        result = await w.index("os")
    finally:
        (corpus / "a.md").chmod(0o600)
    a = (await _rows(w))["corpus", "a.md"]
    assert a.failed and (a.pages, a.chunks) == (None, 0) and a.indexed_at != before.indexed_at
    assert (a.sha256, a.size, a.mtime_ns) == (before.sha256, before.size, before.mtime_ns)
    assert a.error == "cannot read: Permission denied"
    assert _statuses(result)["a.md"] == "failed" and len(w.rag.requests) == 1
    await w.index("os")
    assert _sent(w) == ["a.md"] and (await _rows(w))["corpus", "a.md"].searchable


async def test_a_new_file_that_cannot_be_read_gets_no_row(tmp_path):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path)
    (corpus / "a.md").chmod(0)
    try:
        result = await w.link_and_index("os", corpus)
    finally:
        (corpus / "a.md").chmod(0o600)
    assert _statuses(result) == {"a.md": "failed", "b.md": "indexed"}
    assert set(await _rows(w)) == {("corpus", "b.md")}


class SkipsAndFails(Cancels):
    """Fails `bad.md` and skips `skip.md`."""

    async def index(self, request, accepted=None):
        async for event in super().index(request, accepted):
            if getattr(event, "relative_path", None) == "skip.md":
                del self.held[(event.source, "skip.md")]
                event = event.model_copy(update={"status": "skipped", "sha256": None})
            yield event


async def test_a_lost_index_leaves_every_file_waiting(tmp_path):
    w = _sql_world(tmp_path, SkipsAndFails(fail={"bad.md"}))
    corpus = _two_files(tmp_path)
    (corpus / "bad.md").write_text("bad")
    (corpus / "skip.md").write_text("skip")
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    await w.link("os", corpus)
    await w.link("os", labs)
    await w.index("os")
    labs.rename(tmp_path / "unplugged")
    w.rag.held.clear()
    w.rag.stopping = True
    await w.index("os")
    rows = await _rows(w)
    assert rows["corpus", "a.md"].waiting and rows["corpus", "b.md"].waiting
    assert rows["labs", "l.md"].waiting
    assert rows["corpus", "bad.md"].failed
    assert rows["corpus", "skip.md"].status == "skipped"


async def test_an_empty_folder_deletes_no_passages(tmp_path):
    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path)
    await w.link_and_index("os", corpus)
    held = dict(w.rag.held)
    corpus.rename(tmp_path / "away")
    corpus.mkdir()
    await w.index("os")
    assert w.rag.held == held
    assert not any(m.available for m in (await _rows(w)).values())
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    result = await w.link_and_index("os", labs)
    assert {f.source for f in result.files} == {"labs"}
    assert held.items() <= w.rag.held.items()
    requests = len(w.rag.requests)
    corpus.rmdir()
    (tmp_path / "away").rename(corpus)
    result = await w.index("os")
    assert _statuses(result) == {"a.md": "returned", "b.md": "returned", "l.md": "unchanged"}
    assert len(w.rag.requests) == requests
    assert all(m.searchable for m in (await _rows(w)).values())


async def test_a_deleted_file_does_not_bring_its_source_into_other_runs(tmp_path):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    await w.link_and_index("os", labs)
    (corpus / "a.md").unlink()
    await w.index("os")
    assert ("corpus", "a.md") not in w.rag.held
    result = await w.index("os", ("labs",))
    assert {f.source for f in result.files} == {"labs"}


async def test_files_of_a_source_removed_from_the_list_are_not_found(tmp_path):
    w = _sql_world(tmp_path)
    await w.link_and_index("os", _two_files(tmp_path))
    w.registry.write_sources("os", [])
    await w.index("os")
    rows = await _rows(w)
    assert len(rows) == 2 and not any(m.available for m in rows.values())


async def test_a_failed_cleanup_is_tried_again_by_the_next_run(tmp_path):
    class FailsPrune(FakeRag):
        failing = False

        async def prune_cache(self, subject, current, removed):
            if self.failing:
                raise RagFailed("prune boom")
            return await super().prune_cache(subject, current, removed)

    corpus = _two_files(tmp_path)
    w = _sql_world(tmp_path, FailsPrune())
    await w.link_and_index("os", corpus)
    (corpus / "a.md").unlink()
    w.rag.failing = True
    run = await _run(w, "os")
    assert run.cache_warnings == ["prune_failed"] and ("corpus", "a.md") in w.rag.held
    w.rag.failing = False
    await w.index("os")
    assert ("corpus", "a.md") not in w.rag.held


async def test_a_subject_with_neither_rows_nor_files_gets_no_db(tmp_path):
    (tmp_path / "corpus").mkdir()
    w = _sql_world(tmp_path)
    await w.link_and_index("os", tmp_path / "corpus")
    assert not (tmp_path / "home" / "subjects" / "os" / "subject.db").exists()


def _rules_file(folder, text):
    (folder / ".groundly").mkdir(exist_ok=True)
    (folder / ".groundly" / "ignore").write_text(text)


class Prepares(FakeRag):
    prepared = 0

    async def prepare(self):
        self.prepared += 1


async def _state(w, tmp_path):
    """Everything a failed check must leave as it was."""
    with sqlite3.connect(tmp_path / "home" / "subjects" / "os" / "subject.db") as conn:
        tables = [
            conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3").fetchall()
            for t in ("materials", "index_outcomes")
        ]
    copies = tmp_path / "home" / "subjects" / "os" / "materials"
    return (
        tables,
        {p: p.read_bytes() for p in copies.rglob("*") if p.is_file()},
        dict(w.rag.held),
        w.rag.prepared,
        len(w.rag.requests),
    )


async def test_a_faulty_rules_file_changes_nothing(tmp_path):
    w = _sql_world(tmp_path, Prepares())
    corpus = _two_files(tmp_path)
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    await w.link_and_index("os", corpus)
    await w.link_and_index("os", labs)
    before = await _state(w, tmp_path)
    (corpus / "a.md").write_text("a, edited")
    (labs / "new.md").write_text("new")
    _rules_file(corpus, "a//b\n")
    _rules_file(labs, "[z-a]\n")
    with pytest.raises(IgnoreRulesFaulty) as failed:
        await w.index("os")
    assert str(corpus / ".groundly" / "ignore") + ", line 1" in str(failed.value)
    assert str(labs / ".groundly" / "ignore") + ", line 1" in str(failed.value)
    assert await _state(w, tmp_path) == before


async def test_a_faulty_original_leaves_the_copy_and_the_index_as_they_were(tmp_path):
    w = _sql_world(tmp_path, Prepares())
    folder = _two_files(tmp_path).resolve()
    await asyncio.to_thread(link_source, w.registry, "os", folder, None, True)
    indexer = SourceIndexer(w.catalog, w.rag, w.evidence)
    await indexer.run("os", "default", ["corpus"], mirror={"corpus": str(folder)})
    before = await _state(w, tmp_path)
    (folder / "a.md").write_text("a, edited")
    _rules_file(folder, "a//b\n")
    with pytest.raises(IgnoreRulesFaulty, match="line 1"):
        await indexer.run("os", "default", ["corpus"], mirror={"corpus": str(folder)})
    assert await _state(w, tmp_path) == before


async def test_a_faulty_file_in_the_copy_does_not_stop_the_copy_that_replaces_it(tmp_path):
    w = _sql_world(tmp_path)
    folder = _two_files(tmp_path).resolve()
    await asyncio.to_thread(link_source, w.registry, "os", folder, None, True)
    indexer = SourceIndexer(w.catalog, w.rag, w.evidence)
    await indexer.run("os", "default", ["corpus"], mirror={"corpus": str(folder)})
    copy = w.registry.copy_path("os", "corpus")
    _rules_file(copy, "a//b\n")
    with pytest.raises(IgnoreRulesFaulty):
        await indexer.run("os", "default", ["corpus"])
    await indexer.run("os", "default", ["corpus"], mirror={"corpus": str(folder)})
    assert not (copy / ".groundly").exists()


async def test_a_faulty_source_nobody_named_fails_the_run(tmp_path):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    labs = tmp_path / "labs"
    labs.mkdir()
    (labs / "l.md").write_text("lab")
    await w.link_and_index("os", corpus)
    await w.link_and_index("os", labs)
    _rules_file(corpus, "a//b\n")
    await w.index("os", ("labs",))  # corpus is not part of this run
    w.rag.held.clear()
    with pytest.raises(IgnoreRulesFaulty, match=re.escape(str(corpus))):
        await w.index("os", ("labs",))


async def test_an_unplugged_source_with_faulty_rules_does_not_fail_the_run(tmp_path):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    _rules_file(corpus, "a//b\n")
    corpus.rename(tmp_path / "unplugged")
    result = await w.index("os")
    assert result.unavailable_sources == ["corpus"] and result.files == []


async def test_a_source_back_after_the_check_waits_for_the_next_run(tmp_path, monkeypatch):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    _rules_file(corpus, "a.md\n")
    corpus.rename(tmp_path / "unplugged")
    check = application.check_rules

    def then_back(folders, before):
        checked = check(folders, before)
        (tmp_path / "unplugged").rename(corpus)
        return checked

    monkeypatch.setattr(application, "check_rules", then_back)
    result = await w.index("os")
    assert result.unavailable_sources == ["corpus"] and result.files == []
    assert all(m.available for m in (await _rows(w)).values())
    monkeypatch.setattr(application, "check_rules", check)
    assert _statuses(await w.index("os")) == {"a.md": "ignored", "b.md": "unchanged"}


async def test_a_rule_added_later_takes_a_file_out_and_its_removal_brings_it_back(tmp_path):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    _rules_file(corpus, "a.md\n")
    assert _statuses(await w.index("os")) == {"a.md": "ignored", "b.md": "unchanged"}
    assert ("corpus", "a.md") not in w.rag.held
    (corpus / ".groundly" / "ignore").unlink()
    assert _statuses(await w.index("os")) == {"a.md": "indexed", "b.md": "unchanged"}
    assert _sent(w) == ["a.md"]


async def test_the_rules_of_a_run_are_the_ones_it_checked(tmp_path):
    class Deletes(FakeRag):
        async def index(self, request, accepted=None):
            (tmp_path / "corpus" / ".groundly" / "ignore").unlink(missing_ok=True)
            async for event in super().index(request, accepted):
                yield event

    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    w.rag.__class__ = Deletes
    _rules_file(corpus, "a.md\n")
    (corpus / "b.md").write_text("b, edited")
    await w.index("os")
    assert _sent(w) == ["b.md"] and ("corpus", "a.md") not in w.rag.held


async def test_an_ignored_file_is_removed_even_when_the_scan_found_nothing(tmp_path):
    w = _sql_world(tmp_path)
    corpus = _two_files(tmp_path)
    await w.link_and_index("os", corpus)
    _rules_file(corpus, "a.md\n")
    (corpus / "b.md").unlink()
    await w.index("os")
    # `b.md` could be an unplugged drive; a rule says what `a.md` is.
    assert set(w.rag.held) == {("corpus", "b.md")}


@pytest.mark.parametrize("read", ["search", "page", "headings"])
async def test_every_reader_uses_the_courses_index(tmp_path, read):
    w, _ = await _indexed_demo(tmp_path)
    rag = w.rag

    async def call():
        if read == "search":
            result = await SearchHandler(w.catalog, rag).handle(Search("demo", "deadlock"))
            return rag.search_requests[-1].representation, result
        if read == "page":
            await GetPageHandler(w.catalog, rag).handle(GetPage(_page_uri()))
            return rag.page_requests[-1].representation, None
        asked = []

        async def headings(request):
            asked.append(request.representation)
            return RagHeadingsResponse(files=[])

        rag.headings = headings
        await GetHeadingsHandler(w.catalog, rag).handle(GetHeadings("demo", "corpus"))
        return asked[-1], None

    assert (await call())[0] == "default"  # no index is recorded

    (row,) = await w.store.materials("demo", "default")
    w.store.indexes["demo"] = "by-line"
    await w.store.save("demo", "by-line", [row])
    await w.store.save("demo", "by-line", [replace(row, relative_path="b.md", status="failed")])
    await w.store.save("demo", "default", [replace(row, status="failed", error="not by-line's")])

    representation, result = await call()
    assert representation == "by-line"
    if result is not None:
        assert [h.relative_path for h in result.hits] == [LECTURE]
        assert (result.waiting, result.failed) == (0, 1)


def _recorded(tmp_path):
    with sqlite3.connect(tmp_path / "home" / "subjects" / "os" / "subject.db") as c:
        indexes = c.execute("SELECT name, active FROM indexes").fetchall()
        outcomes = c.execute(
            "SELECT representation, material_id, status, indexed_at FROM index_outcomes "
            "ORDER BY 1, 2"
        ).fetchall()
    return indexes, outcomes


async def test_a_job_touches_only_its_index(tmp_path):
    w = _sql_world(tmp_path)
    await w.link_and_index("os", _two_files(tmp_path))
    _, before = _recorded(tmp_path)
    w.rag.asked.clear()
    w.rag.held.clear()
    await w.index("os", index="by-line")
    assert w.rag.asked == ["by-line"]
    assert w.rag.requests[-1].representation == "by-line"
    indexes, outcomes = _recorded(tmp_path)
    assert [o for o in outcomes if o[0] == "default"] == before
    assert [o[0] for o in outcomes] == ["by-line", "by-line", "default", "default"]
    assert sorted(indexes) == [("by-line", 0), ("default", 1)]


async def test_a_preset_no_longer_offered_answers_but_is_not_run(tmp_path):
    class Withdrawn(FakeRag):
        withdrawn = False

        async def indexed(self, subject, index):
            if self.withdrawn:
                raise RagFailed("`by-line` isn't offered")
            return await super().indexed(subject, index)

    w = _sql_world(tmp_path, Withdrawn())
    corpus = _two_files(tmp_path)
    link = await asyncio.to_thread(link_source, w.registry, "os", corpus, None, True)
    indexer = SourceIndexer(w.catalog, w.rag, w.evidence)
    mirror = {link.source: str(corpus)}
    await indexer.run("os", "by-line", None, mirror=mirror)
    before = (await _rows(w), _recorded(tmp_path))
    rows = await w.store.materials("os", "by-line")
    (corpus / "a.md").write_text("a, edited")
    w.rag.withdrawn = True
    with pytest.raises(RagFailed, match="`by-line` isn't offered"):
        await indexer.run("os", "by-line", None, mirror=mirror)
    assert (await _rows(w), _recorded(tmp_path)) == before
    assert await w.store.materials("os", "by-line") == rows
    copy = w.registry.copy_path("os", link.source)
    assert (copy / "a.md").read_text() == "a.md"


async def test_every_file_failing_reads_as_failed(tmp_path):
    w = _sql_world(tmp_path, FakeRag(fail={"a.md", "b.md"}))
    await w.link_and_index("os", _two_files(tmp_path))
    course = await w.store.course("os")
    assert coverage(course.materials) == Coverage(waiting=0, failed=2)
    assert _recorded(tmp_path)[0] == [("default", 0)]


async def test_a_plain_run_continues_a_recorded_index(tmp_path):
    w = _sql_world(tmp_path, Dies())
    w.rag.stopping = True
    await w.link("os", _two_files(tmp_path))
    with pytest.raises(RagUnavailable):
        await w.index("os", index="by-line")
    course = await w.store.course("os")
    assert course.index == "by-line"
    assert coverage(course.materials) == Coverage(waiting=2, failed=0)


async def _two_indexes_for_readers(tmp_path):
    w = _sql_world(tmp_path)
    folder = tmp_path / "corpus"
    folder.mkdir()
    (folder / "Lectures").mkdir()
    (folder / "Lectures/01 processes.pdf").write_text("x")
    await w.link("os", folder)
    m = Material(
        "corpus",
        "Lectures/01 processes.pdf",
        X_SHA,
        1,
        1,
        "indexed",
        True,
        3,
        4,
        None,
        "now",
    )
    for name, title in (("default", "Standard"), ("by-line", "By line")):
        await w.store.record_scan("os", name, title, [replace(m, status=None)], set())
        await w.store.save("os", name, [m])
    return w


@pytest.mark.parametrize("reader", ["search", "page"])
@pytest.mark.parametrize("moment", ["step1-ok", "step2-404", "step2-failed", "step3"])
async def test_search_and_page_whose_index_is_deleted_say_so(tmp_path, reader, moment):
    w = await _two_indexes_for_readers(tmp_path)

    async def delete_during(request):
        await w.store.switch("os", "by-line")
        await w.store.begin_delete("os", "default")
        if moment == "step3":
            await w.store.finish_delete("os", "default")
        if moment == "step2-404":
            raise IndexNotBuilt("os")
        if moment == "step2-failed":
            raise RagFailed("database disk image is malformed")
        if reader == "search":
            return await FakeRag.search(w.rag, request)
        return await FakeRag.page(w.rag, request)

    if reader == "search":
        w.rag.search = delete_during
        call = SearchHandler(w.catalog, w.rag).handle(Search("os", "deadlock"))
    else:
        w.rag.page = delete_during
        uri = citation_uri("os", "corpus", "Lectures/01 processes.pdf", 3)
        call = GetPageHandler(w.catalog, w.rag).handle(GetPage(uri))

    with pytest.raises(IndexChanged) as exc:
        await call
    assert "changed meanwhile" in str(exc.value)
    assert "index it with" not in str(exc.value)


@pytest.mark.parametrize("reader", ["search", "page"])
async def test_a_switch_meanwhile_changes_nothing_for_search_and_page(tmp_path, reader):
    w = await _two_indexes_for_readers(tmp_path)
    uri = citation_uri("os", "corpus", "Lectures/01 processes.pdf", 3)
    if reader == "search":
        baseline = await SearchHandler(w.catalog, w.rag).handle(Search("os", "deadlock"))

        async def switch_during(request):
            await w.store.switch("os", "by-line")
            return await FakeRag.search(w.rag, request)

        w.rag.search = switch_during
        result = await SearchHandler(w.catalog, w.rag).handle(Search("os", "deadlock"))
        assert result == baseline and w.rag.search_requests[-1].representation == "default"
    else:
        baseline = await GetPageHandler(w.catalog, w.rag).handle(GetPage(uri))

        async def switch_during(request):
            await w.store.switch("os", "by-line")
            return await FakeRag.page(w.rag, request)

        w.rag.page = switch_during
        result = await GetPageHandler(w.catalog, w.rag).handle(GetPage(uri))
        assert result == baseline and w.rag.page_requests[-1].representation == "default"


@pytest.mark.parametrize("reader", ["search", "page"])
@pytest.mark.parametrize(
    "error",
    [IndexNotBuilt("os"), RagFailed("bad reply"), RagUnavailable("rag down")],
)
async def test_other_failures_keep_their_cause_in_search_and_page(tmp_path, reader, error):
    w = await _two_indexes_for_readers(tmp_path)

    async def fail(_request):
        raise error

    if reader == "search":
        w.rag.search = fail
        call = SearchHandler(w.catalog, w.rag).handle(Search("os", "deadlock"))
    else:
        w.rag.page = fail
        uri = citation_uri("os", "corpus", "Lectures/01 processes.pdf", 3)
        call = GetPageHandler(w.catalog, w.rag).handle(GetPage(uri))

    with pytest.raises(type(error)) as exc:
        await call
    assert str(exc.value) == str(error)
