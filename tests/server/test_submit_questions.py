"""Submitting questions: what is checked before the search, what the search decides, and what
happens when the course changes while it runs."""

import asyncio
import hashlib
import shutil
import sqlite3
from typing import get_args

import pytest
from groundly_contracts.api import QuestionReason as PublicReason
from groundly_contracts.ids import CourseId
from groundly_contracts.rag import (
    RagBatchSearchResponse,
    RagHit,
    RagPassage,
    RagPassagesResponse,
    RelativeFile,
)
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagCrashed, RagFailed, RagUnavailable
from groundly_server.modules.grounding import (
    Option,
    QuestionDraft,
    RemoveQuestions,
    SubmitQuestions,
    SubmitTree,
    TopicChanged,
    TopicDraft,
    UnknownQuestions,
)
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlMapStore, SqlQuestionStore
from groundly_server.modules.grounding.application import (
    RemoveQuestionsHandler,
    SubmitQuestionsHandler,
    SubmitTreeHandler,
)
from groundly_server.modules.grounding.domain import (
    MAX_HANDLES,
    MAX_QUESTIONS,
    Passage,
    PlannedTopic,
    QuestionReason,
    shape,
)
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.subjects import (
    IndexChanged,
    Manifest,
    Material,
    OutdatedId,
    RemoveSubject,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import (
    RemoveSubjectHandler,
    SubjectCatalog,
    link_source,
)

from tests.ids import present, present_tree
from tests.server.fakes import InMemoryJobStore
from tests.server.material_rows import replace_by_line, use_by_line

SHA, NEW = "a" * 64, "b" * 64
PATHS = {"p1": "a.pdf", "p2": "a.pdf", "p3": "b.pdf", "ghost": "ghost.pdf"}


def _handle(name):
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def _passage(name):
    return Passage(_handle(name), "course", PATHS[name], SHA, 1, "Intro", f"text of {name}", 2.0)


H1, H2, H3, GHOST = (_handle(n) for n in ("p1", "p2", "p3", "ghost"))
MISSING = _handle("missing")


class FakeRag:
    """Knows the passages p1..p3 and ghost. `during` runs while a search is in progress; `silent`
    stems retrieve nothing and `only` maps a stem to the handles it retrieves."""

    def __init__(self):
        self.known = {_handle(n): _passage(n) for n in PATHS}
        self.silent: set[str] = set()
        self.only: dict[str, list[str]] = {}
        self.lookups, self.searches = [], []
        self.during = self.during_lookup = None

    async def passages(self, request):
        self.lookups.append(request)
        if self.during_lookup is not None:
            await self.during_lookup()
        found = [self.known[h] for h in request.handles if h in self.known]
        return RagPassagesResponse(
            passages=[
                RagPassage(
                    handle=p.handle,
                    source=p.source,
                    relative_path=p.relative_path,
                    sha256=p.sha256,
                    page=p.page,
                    heading_path=p.heading_path,
                    text=p.text,
                )
                for p in found
            ]
        )

    async def search_batch(self, request):
        self.searches.append(request)
        if self.during is not None:
            await self.during()
        results = []
        for query in request.queries:
            stem = query.split("\n")[0]
            wanted = self.only.get(stem)
            results.append(
                []
                if stem in self.silent
                else [
                    RagHit(
                        source=p.source,
                        relative_path=p.relative_path,
                        sha256=p.sha256,
                        page=p.page,
                        heading_path=p.heading_path,
                        text=p.text,
                        handle=p.handle,
                        score=p.score,
                    )
                    for p in self.known.values()
                    if wanted is None or p.handle in wanted
                ]
            )
        return RagBatchSearchResponse(results=results)

    @property
    def calls(self):
        return [*self.lookups, *self.searches]


class Admissions:
    def __init__(self):
        self._locks = {}

    def admission(self, subject):
        return self._locks.setdefault(subject, asyncio.Lock())


class Demo:
    """Subject `os` with one linked folder `course`, whose a.pdf and b.pdf are indexed at SHA, and
    a leaf topic."""

    def __init__(self, home, folder):
        self.home, self.folder = home, folder
        self.registry = FileRegistry(home)
        database = SubjectDatabase(home)
        self.database = database
        self.files = SqlSubjectStore(database)
        self.catalog = SubjectCatalog(self.registry, self.files)
        self.maps = SqlMapStore(database)
        self.questions = SqlQuestionStore(database)
        self.admissions = Admissions()
        self.rag = FakeRag()
        link_source(self.registry, "os", folder, None)

    async def file(self, path, sha=SHA, available=True, status="indexed", error=None, at="now"):
        material = Material("course", path, sha, 1, 1, status, available, 1, 1, error, at)
        await self.files.record_import("os", "default", "Standard", [material])

    async def leaf(self, title="Leaf", *subtopics):
        planned = PlannedTopic(None, title, "about it", (_passage("p1"),), subtopics)
        await self.maps.replace("os", "default", [planned], shape(await self.maps.read("os")))
        (topic,) = [t for t in await self.maps.read("os") if t.title == title]
        return topic.id

    def handler(self, admissions=None, questions=None):
        return SubmitQuestionsHandler(
            self.catalog,
            SqlBankStore(self.database),
            self.rag,
            self.rag,
            questions or self.questions,
            admissions or self.admissions,
        )

    async def submit(self, topic, *questions, subject="os"):
        if isinstance(topic, int):
            # A subject that isn't there has no marker to show.
            known = (self.home / "subjects" / subject).exists()
            topic = present(self.home, topic, subject) if known else CourseId.of(topic, "gone")
        return await self.handler().handle(SubmitQuestions(subject, topic, tuple(questions)))

    async def remove(self, *ids, subject="os"):
        handler = RemoveQuestionsHandler(self.catalog, self.questions, self.admissions)
        known = (self.home / "subjects" / subject).exists()

        def given(i):
            if isinstance(i, str):
                return CourseId.parse(i)
            return present(self.home, i, subject) if known else CourseId.of(i, "gone")

        ids = tuple(map(given, ids))
        return await handler.handle(RemoveQuestions(subject, ids))

    async def bank(self):
        return [q.stem for t in await self.maps.read("os") for q in t.questions]


@pytest.fixture
async def demo(tmp_path):
    (tmp_path / "course").mkdir()
    world = Demo(tmp_path / "home", tmp_path / "course")
    await world.file("a.pdf")
    await world.file("b.pdf")
    return world


def _q(stem, *handles, kind="single", **fields):
    values = {
        "options": (Option("yes", True), Option("no", False)),
        "code": None,
        "reference_answer": None,
        **fields,
    }
    return QuestionDraft(kind, stem, handles=handles or (H1,), **values)


async def test_an_accepted_question_stores_the_handle_it_cited(demo):
    topic = await demo.leaf()
    assert (await demo.submit(topic, _q("Why?", H2))).accepted
    with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db") as conn:
        stored = conn.execute("SELECT handle, indexed_at FROM evidence_handles").fetchall()
    assert (H2, "now") in stored


async def test_a_file_indexed_again_during_the_lookup_gets_no_handle(demo):
    topic = await demo.leaf()
    demo.rag.during_lookup = lambda: demo.file("a.pdf", at="later")  # the same revision
    assert (await demo.submit(topic, _q("Why?", H2))).accepted
    (read,) = await demo.maps.read("os")
    assert not read.questions[0].source_changed
    with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db") as conn:
        stored = conn.execute("SELECT handle FROM evidence_handles").fetchall()
    assert (H2,) not in stored


def test_the_public_reasons_are_the_domains():
    assert get_args(PublicReason) == get_args(QuestionReason) and len(get_args(PublicReason)) == 16


async def test_whole_call_faults_come_back_alone_and_never_reach_rag(demo):
    small = PlannedTopic(None, "Small", "s", (_passage("p1"),), ())
    big = PlannedTopic(None, "Big", "s", (), (small,))
    other = PlannedTopic(None, "Other", "s", (_passage("p1"),), ())
    await demo.maps.replace("os", "default", [big, other], ())
    big, leaf = [t.id for t in await demo.maps.read("os")]
    for topic, reason in (
        (999, "unknown_topic_id"),
        (big, "not_a_leaf_topic"),
    ):
        result = await demo.submit(topic, _q("one"))
        assert (result.accepted, [(r.index, r.reason) for r in result.rejected]) == (
            [],
            [(None, reason)],
        )
    result = await demo.submit(leaf)
    assert [(r.index, r.reason) for r in result.rejected] == [(None, "no_questions")]
    result = await demo.submit(leaf, *(_q(f"q{i}") for i in range(51)))
    assert result.accepted == []
    assert [(r.index, r.reason) for r in result.rejected] == [(None, "too_large")]
    assert demo.rag.calls == []
    assert len((await demo.submit(leaf, *(_q(f"q{i}") for i in range(50)))).accepted) == 50


async def test_structural_faults_are_rejected_and_nothing_is_stored(demo):
    topic = await demo.leaf()
    result = await demo.submit(topic, _q("  "), _q("x", H1, H1, kind="what"))
    assert result.accepted == []
    assert [(r.index, r.reason) for r in result.rejected] == [
        (0, "invalid_text"),
        (1, "unknown_kind"),
    ]
    assert demo.rag.calls == [] and await demo.bank() == []

    result = await demo.submit(topic, _q("  "), _q("Good one"))
    assert [(a.index) for a in result.accepted] == [1]
    assert [r.index for r in result.rejected] == [0]
    (search,) = demo.rag.searches
    assert [q.split("\n")[0] for q in search.queries] == ["Good one"]
    assert await demo.bank() == ["Good one"]


async def test_the_search_is_one_unranked_request_of_twenty(demo):
    topic = await demo.leaf()
    await demo.submit(topic, _q("one"), _q("  "), _q("two", H2))
    (search,) = demo.rag.searches
    assert (search.subject, search.representation) == ("os", "default")
    assert (search.channels, search.depth, search.fusion, search.k, search.rerank) == (
        ["dense", "sparse", "bm25"],
        50,
        "rrf",
        20,
        False,
    )
    assert search.queries == ["one\nyes", "two\nyes"]


async def test_a_question_that_does_not_retrieve_its_citation_is_rejected(demo):
    topic = await demo.leaf()
    demo.rag.only["lost"] = [H3]
    demo.rag.only["partly"] = [H2]
    result = await demo.submit(topic, _q("lost", H1), _q("partly", H1, H2))
    assert [(r.index, r.reason) for r in result.rejected] == [(0, "not_answerable_from_sources")]
    assert [a.index for a in result.accepted] == [1]
    cited = sqlite3.connect(demo.home / "subjects" / "os" / "subject.db").execute(
        "SELECT count(*) FROM question_evidence"
    )
    assert cited.fetchone() == (2,)


async def test_unresolvable_handles_are_named_in_the_detail(demo):
    topic = await demo.leaf()
    result = await demo.submit(topic, _q("one", H1, MISSING))
    (rejected,) = result.rejected
    assert rejected.reason == "unknown_passage"
    assert MISSING in rejected.detail and H1 not in rejected.detail
    assert demo.rag.searches == []


@pytest.mark.parametrize("bad", ["ABCDEF0123456789", "abc", ""])
async def test_a_malformed_handle_is_never_sent_to_rag(demo, bad):
    topic = await demo.leaf()
    result = await demo.submit(topic, _q("only bad", bad))
    assert [(r.index, r.reason) for r in result.rejected] == [(0, "unknown_passage")]
    assert demo.rag.calls == []
    result = await demo.submit(topic, _q("mixed", H1, bad))
    assert [r.reason for r in result.rejected] == ["unknown_passage"]
    (lookup,) = demo.rag.lookups
    assert lookup.handles == [H1] and demo.rag.searches == []


async def test_an_unknown_handle_with_files_waiting_is_index_incomplete(demo):
    topic = await demo.leaf()
    await demo.file("c.pdf", status=None)
    result = await demo.submit(topic, _q("one", "abc", MISSING), _q("two", MISSING))
    assert [r.reason for r in result.rejected] == ["unknown_passage", "index_incomplete"]
    detail = result.rejected[1].detail
    assert detail.startswith("some of this course's files are waiting to be indexed")
    assert "`groundly index os`" in detail


@pytest.mark.parametrize(
    "status, available",
    [("failed", True), ("skipped", True), ("indexed", True), (None, False)],
)
async def test_an_unknown_handle_with_nothing_waiting_is_an_unknown_passage(
    demo, status, available
):
    topic = await demo.leaf()
    await demo.file("c.pdf", status=status, available=available)
    result = await demo.submit(topic, _q("one", MISSING))
    assert [r.reason for r in result.rejected] == ["unknown_passage"]


async def test_a_passage_of_a_changed_file_is_outdated_and_names_it(demo):
    topic = await demo.leaf()
    await demo.file("a.pdf", sha=NEW, status=None)
    await demo.file("b.pdf", available=False)
    result = await demo.submit(topic, _q("changed", H1), _q("deleted", H3), _q("unknown", GHOST))
    assert [r.reason for r in result.rejected] == ["sources_outdated"] * 3
    changed, deleted, unknown = (r.detail for r in result.rejected)
    assert changed.startswith("'a.pdf' changed since it was indexed — ")
    assert "`groundly index os`" in changed
    assert deleted.startswith("'b.pdf' is no longer in the course's folders")
    assert unknown.startswith("'ghost.pdf' is no longer in the course's folders")
    assert demo.rag.searches == []


async def test_a_passage_of_a_file_the_scan_could_not_read_is_outdated(demo):
    """Its revision is unchanged: only the status says the text is not usable."""
    topic = await demo.leaf()
    await demo.file("a.pdf", status="failed", error="it is locked")
    result = await demo.submit(topic, _q("on a", H1))
    (rejected,) = result.rejected
    assert rejected.reason == "sources_outdated"
    assert rejected.detail == "'a.pdf' couldn't be read: it is locked"
    assert demo.rag.searches == []


async def test_the_search_leaves_out_the_files_of_the_second_read(demo):
    topic = await demo.leaf()
    lookup = demo.rag.passages

    async def change_during_lookup(request):
        await demo.file("c.pdf", status=None)
        return await lookup(request)

    demo.rag.passages = change_during_lookup
    await demo.submit(topic, _q("one"))
    (search,) = demo.rag.searches
    assert search.leave_out == [RelativeFile(source="course", relative_path="c.pdf")]


@pytest.mark.parametrize(
    "status, why",
    [
        (None, "'a.pdf' changed since it was indexed"),
        ("indexed", "'a.pdf' changed during this check — search again"),
        ("failed", "'a.pdf' couldn't be read: it is locked"),
    ],
    ids=["waiting", "indexed again", "unread"],
)
async def test_only_questions_citing_the_changed_file_are_refused_at_the_commit(demo, status, why):
    topic = await demo.leaf()
    sha = SHA if status == "failed" else NEW
    error = "it is locked" if status == "failed" else None
    demo.rag.during = lambda: demo.file("a.pdf", sha=sha, status=status, error=error)
    result = await demo.submit(topic, _q("on a", H1), _q("on b", H3))
    assert [(r.index, r.reason) for r in result.rejected] == [(0, "sources_outdated")]
    assert result.rejected[0].detail.startswith(why)
    assert [a.index for a in result.accepted] == [1]
    assert await demo.bank() == ["on b"]


async def test_a_file_on_an_unplugged_source_is_accepted(demo):
    topic = await demo.leaf()
    shutil.rmtree(demo.folder)
    assert len((await demo.submit(topic, _q("one"))).accepted) == 1


async def test_a_topic_removed_or_split_during_the_search_is_named(demo):
    topic = await demo.leaf()
    other = PlannedTopic(None, "Other", "s", (_passage("p1"),), ())

    async def delete():
        await demo.maps.replace("os", "default", [other], shape(await demo.maps.read("os")))

    demo.rag.during = delete
    with pytest.raises(TopicChanged, match=f"topic {present(demo.home, topic)} was removed"):
        await demo.submit(topic, _q("one"))

    topic = await demo.leaf("Third")
    child = PlannedTopic(None, "Child", "s", (_passage("p1"),), ())
    split = PlannedTopic(topic, "Third", "s", (), (child,))

    async def give_subtopic():
        await demo.maps.replace(
            "os", "default", present_tree(demo.home, [split]), shape(await demo.maps.read("os"))
        )

    demo.rag.during = give_subtopic
    with pytest.raises(TopicChanged):
        await demo.submit(topic, _q("two"))
    assert await demo.bank() == []


async def test_a_subject_removed_during_the_search_is_named(demo):
    topic = await demo.leaf()

    async def remove():
        async with demo.admissions.admission("os"):
            demo.registry.remove("os")

    demo.rag.during = remove
    with pytest.raises(SubjectNotFound):
        await demo.submit(topic, _q("one"))
    assert not (demo.home / "subjects" / "os").exists()


async def test_a_subject_replaced_during_the_search_gets_no_question(demo):
    """An import with replace: another subject at the name, whose topic has the same id."""
    topic = await demo.leaf()

    async def swap():
        demo.rag.during = None
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        await demo.file("a.pdf")
        await demo.file("b.pdf")
        assert await demo.leaf("Unrelated") == topic

    demo.rag.during = swap
    old = present(demo.home, topic)
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(old, _q("for the old topic"))
    assert str(refused.value) == _outdated(old)
    assert await demo.bank() == []
    # The next submission is for the subject that is there now.
    assert len((await demo.submit(topic, _q("for the new topic"))).accepted) == 1


async def test_the_search_holds_no_admission_and_no_transaction(demo):
    topic = await demo.leaf()
    checked = []

    async def probe():
        async with asyncio.timeout(1), demo.admissions.admission("os"):
            pass
        with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db", timeout=0) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE materials SET size = 2")
        checked.append(True)

    demo.rag.during = probe
    assert len((await demo.submit(topic, _q("one"))).accepted) == 1
    assert checked == [True]


async def test_the_same_call_twice_stores_each_question_once(demo):
    topic = await demo.leaf()
    both_searching = asyncio.Barrier(2)

    async def meet():
        await both_searching.wait()

    demo.rag.during = meet
    async with asyncio.timeout(10):
        first, second = await asyncio.gather(
            demo.submit(topic, _q("one"), _q("two")), demo.submit(topic, _q("one"), _q("two"))
        )
    assert len(first.accepted) + len(second.accepted) == 2
    rejected = [*first.rejected, *second.rejected]
    assert [r.reason for r in rejected] == ["duplicate_question"] * 2
    demo.rag.during, searches = None, len(demo.rag.searches)
    again = await demo.submit(topic, _q("one"))
    assert [r.reason for r in again.rejected] == ["duplicate_question"]
    assert len(demo.rag.searches) == searches
    assert sorted(await demo.bank()) == ["one", "two"]


async def test_accepted_and_rejected_are_in_call_order(demo):
    topic = await demo.leaf()
    demo.rag.silent.add("last")
    result = await demo.submit(
        topic, _q("a"), _q("  "), _q("b"), _q("a"), _q("last"), _q("c", MISSING)
    )
    assert [(a.index) for a in result.accepted] == [0, 2]
    assert [(r.index, r.reason) for r in result.rejected] == [
        (1, "invalid_text"),
        (3, "duplicate_question"),
        (4, "not_answerable_from_sources"),
        (5, "unknown_passage"),
    ]
    assert await demo.bank() == ["a", "b"]


@pytest.mark.parametrize("step", ["passages", "search_batch"])
@pytest.mark.parametrize("error", [RagFailed("out of memory"), RagCrashed("exit code 9")])
async def test_a_worker_failure_fails_the_call_once_and_stores_nothing(
    demo, monkeypatch, step, error
):
    topic = await demo.leaf()
    asked = []

    async def fail(request):
        asked.append(request)
        raise error

    with monkeypatch.context() as broken:
        broken.setattr(demo.rag, step, fail)
        with pytest.raises(type(error), match=str(error.args[0])[:12]):
            await demo.submit(topic, _q("one"))
    assert len(asked) == 1  # never tried again
    assert await demo.bank() == []
    assert len((await demo.submit(topic, _q("one"))).accepted) == 1


async def test_the_largest_call_fits_in_one_lookup(demo):
    topic = await demo.leaf()
    largest = [
        _q(f"q{i}", *(_handle(f"{i}-{j}") for j in range(MAX_HANDLES)))
        for i in range(MAX_QUESTIONS)
    ]
    result = await demo.submit(topic, *largest)
    (lookup,) = demo.rag.lookups
    assert len(lookup.handles) == MAX_QUESTIONS * MAX_HANDLES
    assert {r.reason for r in result.rejected} == {"unknown_passage"}


async def test_cancelling_during_the_search_stores_nothing(demo):
    topic = await demo.leaf()
    searching = asyncio.Event()

    async def hang():
        searching.set()
        await asyncio.sleep(30)

    demo.rag.during = hang
    task = asyncio.create_task(demo.submit(topic, _q("one")))
    await searching.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await demo.bank() == []


async def test_removing_returns_each_id_once_in_the_order_given(demo):
    topic = await demo.leaf()
    result = await demo.submit(topic, _q("a"), _q("b"), _q("c"))
    a, b, c = (x.id for x in result.accepted)
    removed = await demo.remove(c, a, c)
    assert removed.ids == [c, a]
    assert await demo.bank() == ["b"]
    with pytest.raises(UnknownQuestions, match=f"no question {a} "):
        await demo.remove(b, a)
    assert await demo.bank() == ["b"]


@pytest.mark.parametrize("call", ["submit", "remove"])
async def test_an_unknown_subject_is_refused(demo, call):
    args = (1, _q("one")) if call == "submit" else (1,)
    with pytest.raises(SubjectNotFound):
        await getattr(demo, call)(*args, subject="nope")
    assert not (demo.home / "subjects" / "nope").exists()


class Holding:
    """Stops a store's write until released, to see what waits for it."""

    def __init__(self, inner, method, events, entered, release):
        self._inner, self._method = inner, method
        self._events, self._entered, self._release = events, entered, release

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def _write(self, *args):
        self._entered.set()
        await self._release.wait()
        result = await getattr(self._inner, self._method)(*args)
        self._events.append("written")
        return result

    replace = add = _write


class NoJobs:
    async def run(self, *args, **kwargs):
        raise AssertionError("no job runs here")


class SlowDrop:
    def __init__(self, events):
        self._events = events

    async def drop(self, subject):
        self._events.append("dropped")


@pytest.mark.parametrize("gate", ["tree", "questions"])
async def test_a_removal_waits_for_a_commit(demo, gate):
    topic = await demo.leaf()
    runner = JobRunner(InMemoryJobStore(), NoJobs(), now=lambda: "t")
    await runner.start()
    events, entered, release = [], asyncio.Event(), asyncio.Event()
    if gate == "tree":
        holding = Holding(demo.maps, "replace", events, entered, release)
        write = SubmitTreeHandler(
            demo.catalog, demo.rag, holding, SqlBankStore(demo.database), runner
        ).handle(SubmitTree("os", (TopicDraft("New", "about it"),)))
    else:
        holding = Holding(demo.questions, "add", events, entered, release)
        write = demo.handler(runner, holding).handle(
            SubmitQuestions("os", present(demo.home, topic), (_q("one"),))
        )
    writing = asyncio.create_task(write)
    await asyncio.wait_for(entered.wait(), 10)
    removal = asyncio.create_task(
        RemoveSubjectHandler(demo.registry, SlowDrop(events), runner).handle(RemoveSubject("os"))
    )
    await asyncio.sleep(0.05)
    assert not removal.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(writing, removal), 10)
    assert events == ["written", "dropped"]
    assert not (demo.home / "subjects" / "os").exists()
    await runner.shutdown()


def _sql(demo, work):
    with SubjectDatabase(demo.home).engine("os").begin() as conn:
        work(conn)


def _stored(demo, query):
    with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db") as conn:
        return conn.execute(query).fetchall()


async def test_a_gate_keeps_the_index_it_started_with(demo):
    topic = await demo.leaf()
    _sql(demo, use_by_line)
    await demo.files.switch("os", "by-line")
    for path in ("a.pdf", "b.pdf"):
        m = Material("course", path, SHA, 1, 1, "indexed", True, 1, 1, None, "now")
        await demo.files.record_scan("os", "default", "Standard", [m], set())
        await demo.files.save("os", "default", [m])

    demo.rag.during = lambda: demo.files.switch("os", "default")
    assert (await demo.submit(topic, _q("one", H2))).accepted
    (lookup,), (search,) = demo.rag.lookups, demo.rag.searches
    assert (lookup.representation, search.representation) == ("by-line", "by-line")
    assert search.leave_out == []
    stored = f"SELECT representation FROM evidence WHERE handle = '{H2}'"
    assert _stored(demo, stored) == [("by-line",)]


async def test_an_index_replaced_during_the_check_stores_nothing(demo):
    topic = await demo.leaf()
    _sql(demo, use_by_line)

    async def replaced():
        _sql(demo, replace_by_line)

    demo.rag.during = replaced
    with pytest.raises(IndexChanged):
        await demo.submit(topic, _q("one", H2))
    assert len(demo.rag.searches) == 1  # the swap happened
    assert await demo.bank() == []
    assert _stored(demo, f"SELECT * FROM evidence WHERE handle = '{H2}'") == []


async def test_a_waiting_file_that_fails_meanwhile_counts(demo):
    topic = await demo.leaf()
    await demo.file("c.pdf", status=None)

    async def fails(request):
        await demo.file("c.pdf", status="failed")
        return RagPassagesResponse(passages=[])

    demo.rag.passages = fails
    (rejected,) = (await demo.submit(topic, _q("one", MISSING))).rejected
    assert rejected.reason == "index_incomplete"


async def _add_second_index(demo):
    for path in ("a.pdf", "b.pdf"):
        m = Material("course", path, SHA, 1, 1, "indexed", True, 1, 1, None, "now")
        await demo.files.record_scan("os", "by-line", "By line", [m], set())
        await demo.files.save("os", "by-line", [m])


@pytest.mark.parametrize("stage", ["lookup", "search"])
@pytest.mark.parametrize("moment", ["step1-ok", "step2-404", "step2-failed", "step3"])
async def test_question_gate_whose_index_is_deleted_says_so(demo, stage, moment):
    topic = await demo.leaf()
    await _add_second_index(demo)

    async def delete_now():
        await demo.files.switch("os", "by-line")
        await demo.files.begin_delete("os", "default")
        if moment == "step3":
            await demo.files.finish_delete("os", "default")
        if moment == "step2-404":
            raise IndexNotBuilt("os")
        if moment == "step2-failed":
            raise RagFailed("corrupt")

    if stage == "lookup":
        demo.rag.during_lookup = delete_now
    else:
        demo.rag.during = delete_now

    with pytest.raises(IndexChanged) as exc:
        await demo.submit(topic, _q("one", H2))
    assert "changed meanwhile" in str(exc.value)
    assert "index it with" not in str(exc.value)
    assert await demo.bank() == []


@pytest.mark.parametrize("known", [True, False], ids=["known-handles", "unknown-handles"])
async def test_question_gate_notices_deletion_before_write(demo, known):
    topic = await demo.leaf()
    await _add_second_index(demo)
    real_add = demo.questions.add

    async def delete_before_add(*args):
        await demo.files.switch("os", "by-line")
        await demo.files.begin_delete("os", "default")
        return await real_add(*args)

    if known:
        demo.questions.add = delete_before_add
        handle = H2
    else:
        # Delete between _check (no search ran because handle is unknown) and admission/add.
        orig_check = SubmitQuestionsHandler._check
        handler = demo.handler()

        async def check_then_delete(*args):
            checked = await orig_check(handler, *args)
            await demo.files.switch("os", "by-line")
            await demo.files.begin_delete("os", "default")
            return checked

        handler._check = check_then_delete
        with pytest.raises(IndexChanged):
            await handler.handle(
                SubmitQuestions("os", present(demo.home, topic), (_q("one", MISSING),))
            )
        assert await demo.bank() == []
        return

    with pytest.raises(IndexChanged):
        await demo.submit(topic, _q("one", handle))
    assert await demo.bank() == []


async def test_a_switch_meanwhile_changes_nothing_for_question_gate(demo):
    topic = await demo.leaf()
    await _add_second_index(demo)
    demo.rag.during = lambda: demo.files.switch("os", "by-line")
    result = await demo.submit(topic, _q("one", H2))
    assert result.accepted and not result.rejected
    assert _stored(demo, f"SELECT representation FROM evidence_handles WHERE handle = '{H2}'") == [
        ("default",)
    ]


@pytest.mark.parametrize("error", [IndexNotBuilt("os"), RagFailed("bad"), RagUnavailable("down")])
async def test_other_failures_keep_their_cause_in_question_gate(demo, error):
    topic = await demo.leaf()

    async def fail():
        raise error

    demo.rag.during_lookup = fail
    with pytest.raises(type(error)) as exc:
        await demo.submit(topic, _q("one", H2))
    assert str(exc.value) == str(error)


@pytest.mark.parametrize("failure", [None, IndexNotBuilt("os")], ids=["answers", "no index"])
async def test_a_replaced_course_is_still_reported_as_replaced_in_questions(demo, failure):
    topic = await demo.leaf()

    async def replace_with_other_index():
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        m = Material("course", "a.pdf", SHA, 1, 1, "indexed", True, 1, 1, None, "now")
        await demo.files.record_import("os", "by-line", "By line", [m])
        if failure is not None:
            raise failure

    demo.rag.during_lookup = replace_with_other_index
    old = present(demo.home, topic)
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(old, _q("one", H2))
    assert str(refused.value) == _outdated(old)


async def test_question_rejection_details_mention_index_change(demo):
    topic = await demo.leaf()
    (r1,) = (await demo.submit(topic, _q("one", MISSING))).rejected
    assert r1.reason == "unknown_passage"
    assert "course's index may have changed" in r1.detail and "call `topic` again" in r1.detail

    await demo.file("c.pdf", status=None)
    (r2,) = (await demo.submit(topic, _q("two", MISSING))).rejected
    assert r2.reason == "index_incomplete"
    assert "course's index may have changed" in r2.detail and "call `topic` again" in r2.detail


def _outdated(topic_id):
    return f"{topic_id} doesn't belong to the present os — read the course again"


async def test_an_outdated_topic_is_refused_before_rag_is_asked(demo):
    topic = await demo.leaf()
    stale = CourseId.of(topic, "another course")
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(stale, _q("  "))
    assert str(refused.value) == _outdated(stale)
    assert demo.rag.calls == [] and await demo.bank() == []


@pytest.mark.parametrize("failure", [IndexNotBuilt("os"), RagFailed("bad")])
@pytest.mark.parametrize("stage", ["during_lookup", "during"], ids=["lookup", "search"])
async def test_a_course_replaced_while_rag_fails_names_the_outdated_id(demo, stage, failure):
    old = present(demo.home, await demo.leaf())

    async def swap():
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        await demo.file("a.pdf")
        raise failure

    setattr(demo.rag, stage, swap)
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(old, _q("one", H2))
    assert str(refused.value) == _outdated(old)
    assert await demo.bank() == []
