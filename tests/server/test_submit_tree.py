"""Submitting a map: nothing is searched for a malformed tree, nothing is half stored, and what
changes during the search is named."""

import asyncio
import hashlib
import shutil
import sqlite3
from collections import defaultdict
from contextlib import asynccontextmanager

import pytest
from groundly_contracts.api import SubtopicRef, TopicRef
from groundly_contracts.ids import CourseId
from groundly_contracts.rag import RagBatchSearchResponse, RagHit, RelativeFile
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.grounding import (
    GetTopic,
    GetTopics,
    GetTree,
    MapChanged,
    MaterialChanged,
    Option,
    QuestionDraft,
    SubmitTree,
    TopicDraft,
    UnknownTopic,
)
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlMapStore, SqlQuestionStore
from groundly_server.modules.grounding.application import (
    GetTopicHandler,
    GetTopicsHandler,
    GetTreeHandler,
    SubmitTreeHandler,
)
from groundly_server.modules.grounding.domain import (
    Checked,
    Passage,
    PlannedTopic,
    shape,
)
from groundly_server.modules.subjects import (
    IndexChanged,
    Manifest,
    Material,
    OutdatedId,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog, link_source

from tests.ids import present, present_tree
from tests.server.material_rows import confirm, replace_by_line, use_by_line

SHA, NEW = "a" * 64, "b" * 64


def _handle(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class FakeSearch:
    """One passage of a.pdf per query. `during` runs while the search is in progress."""

    def __init__(self, score=2.0):
        self.requests = []
        self.score = score
        self.during = None

    async def search_batch(self, request):
        self.requests.append(request)
        if self.during is not None:
            await self.during()
        return RagBatchSearchResponse(
            results=[[_hit(query, self.score)] for query in request.queries]
        )


def _hit(query, score):
    return RagHit(
        source="course",
        relative_path="a.pdf",
        sha256=SHA,
        page=1,
        heading_path="Intro",
        text=f"about {query}",
        handle=_handle(query),
        score=score,
    )


class Admissions:
    def __init__(self):
        self._locks = defaultdict(asyncio.Lock)

    def admission(self, subject):
        return self._locks[subject]


class Demo:
    """Subject `os` with one linked folder `course` whose a.pdf is indexed at revision SHA."""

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
        self.search = FakeSearch()
        link_source(self.registry, "os", folder, None)

    async def file(self, sha=SHA, available=True, path="a.pdf", status="indexed", at="now"):
        material = Material("course", path, sha, 1, 1, status, available, 1, 1, None, at)
        await self.files.record_import("os", "default", "Standard", [material])

    async def submit(self, *tree, subject="os", first_map=False):
        handler = SubmitTreeHandler(
            self.catalog, self.search, self.maps, SqlBankStore(self.database), self.admissions
        )
        tree = tuple(present_tree(self.home, tree, subject))
        return await handler.handle(SubmitTree(subject, tree, first_map))

    async def tree(self, subject="os"):
        return await GetTreeHandler(self.catalog, self.maps).handle(GetTree(subject))

    async def topic(self, topic_id, subject="os"):
        return await GetTopicHandler(self.catalog, SqlBankStore(self.database)).handle(
            GetTopic(subject, self.shown(topic_id, subject))
        )

    def shown(self, topic_id, subject="os"):
        """A topic's ID as the tools give it, from a stored number or from the ID itself."""
        if isinstance(topic_id, str):
            return CourseId.parse(topic_id)
        return present(self.home, topic_id, subject)

    async def topics(self, subject="os"):
        return await GetTopicsHandler(self.catalog, SqlBankStore(self.database)).handle(
            GetTopics(subject)
        )

    async def stored_elsewhere(self, title):
        """Another submission's map, committed without the gate."""
        passage = Passage(_handle(title), "course", "a.pdf", SHA, 1, None, title, 2.0)
        planned = PlannedTopic(None, title, title, (passage,), ())
        await self.maps.replace("os", "default", [planned], shape(await self.maps.read("os")))

    async def store_map(self, *topics):
        """A map committed without the gate; every topic cites the one passage."""
        planned = present_tree(self.home, topics)
        await self.maps.replace("os", "default", planned, shape(await self.maps.read("os")))
        return await self.maps.read("os")

    async def ask(self, topic_id, stem="Why?"):
        """One accepted question on a leaf topic, as the question gate stores it."""
        question = QuestionDraft(
            "single", stem, None, (Option("yes", True), Option("no", False)), None, ("h",)
        )
        await self.questions.add(
            "os",
            "default",
            present(self.home, topic_id),
            [Checked(0, question, (_PASSAGE,), None, True)],
        )


_PASSAGE = Passage(
    _handle("shared"), "course", "a.pdf", SHA, 1, None, "shared", 2.0, indexed_at="now"
)


def _planned(id, title, summary=None, *subtopics):
    return PlannedTopic(id, title, summary or f"about {title}", (_PASSAGE,), subtopics)


@pytest.fixture
async def demo(tmp_path):
    (tmp_path / "course").mkdir()
    world = Demo(tmp_path / "home", tmp_path / "course")
    await world.file()
    return world


def _draft(title, *subtopics, id=None):
    return TopicDraft(title, f"about {title}", id, tuple(subtopics))


async def test_an_accepted_map_is_returned_as_stored(demo):
    result = await demo.submit(_draft("  Processes ", _draft("Threads")))
    assert result.accepted and result.rejections == []
    (big,) = result.topics
    assert (big.title, big.source_count, big.source_changed) == ("Processes", 1, False)
    assert [t.title for t in big.subtopics] == ["Threads"]
    assert await demo.topics() == result.topics
    node = (await demo.tree()).topics[0]
    (source,) = node.sources
    assert str(demo.shown(node.id)) == big.id and node.subtopics[0].title == "Threads"
    assert source.uri == "groundly://os/course/a.pdf#page=1"
    assert (source.state, source.available) == ("current", True)


async def test_a_tree_with_a_structural_fault_never_reaches_search(demo):
    result = await demo.submit(_draft("Processes"), TopicDraft(" ", "empty title"))
    assert not result.accepted and result.topics is None
    assert [r.reason for r in result.rejections] == ["invalid_text"]
    assert result.rejections[0].path == ["#2"]
    assert demo.search.requests == []
    assert await demo.topics() == []


async def test_one_call_carries_every_query_in_tree_order(demo):
    await demo.submit(_draft("A", _draft("A1"), _draft("A2")), _draft("B"))
    (request,) = demo.search.requests
    assert request.queries == ["A\nabout A", "A1\nabout A1", "A2\nabout A2", "B\nabout B"]
    assert (request.subject, request.representation) == ("os", "default")
    assert (request.channels, request.depth, request.fusion, request.k, request.rerank) == (
        ["dense", "sparse", "bm25"],
        50,
        "rrf",
        12,
        True,
    )


async def test_a_weak_match_rejects_the_map_and_names_the_nearest_passage(demo):
    demo.search.score = 0.5
    result = await demo.submit(_draft("Volcanoes"))
    (rejection,) = result.rejections
    assert not result.accepted
    assert (rejection.reason, rejection.score) == ("below_relevance_cutoff", 0.5)
    assert rejection.nearest.uri == "groundly://os/course/a.pdf#page=1"
    assert (rejection.nearest.page, rejection.nearest.heading_path) == (1, "Intro")
    assert await demo.topics() == []


async def test_a_material_that_changes_during_the_search_is_named(demo):
    await demo.stored_elsewhere("Kept")
    demo.search.during = lambda: demo.file(sha=NEW, status=None)
    (rejection,) = (await demo.submit(_draft("Processes"))).rejections
    assert rejection.reason == "index_incomplete"
    assert [t.title for t in await demo.topics()] == ["Kept"]


def test_a_changed_file_cannot_break_out_of_its_quotes():
    name = "a'\nb.pdf"
    assert str(MaterialChanged(name)).startswith(f"{name!r} changed")


async def test_a_file_changed_before_the_commit_stores_nothing(demo):
    """After the gate's second read, so only the check under the write lock can see it."""
    await demo.stored_elsewhere("Kept")
    replace = demo.maps.replace

    async def change_then_replace(*args):
        await demo.file(sha=NEW, status=None)
        await replace(*args)

    demo.maps.replace = change_then_replace
    with pytest.raises(MaterialChanged, match="^'a.pdf' changed"):
        await demo.submit(_draft("Processes"))
    assert [t.title for t in await demo.topics()] == ["Kept"]


async def test_files_that_are_not_searchable_are_named_to_the_search(demo, tmp_path):
    await demo.file(path="waiting.pdf", status=None)
    await demo.file(path="failed.pdf", status="failed")
    await demo.file(path="skipped.pdf", status="skipped")
    await demo.file(path="gone.pdf", available=False)
    shutil.rmtree(demo.folder)  # an unplugged source leaves nothing out
    await demo.submit(_draft("Processes"))
    (request,) = demo.search.requests
    assert request.leave_out == [
        RelativeFile(source="course", relative_path=f"{name}.pdf")
        for name in ("failed", "gone", "skipped", "waiting")
    ]


@pytest.mark.parametrize("finishes", [False, True], ids=["still waiting", "indexed meanwhile"])
async def test_a_topic_whose_only_source_waits_is_index_incomplete(demo, finishes):
    """The fake returns the waiting file's passage: Core refuses it without RAG's help."""
    await demo.file(sha=SHA, path="b.pdf")
    await demo.file(sha=NEW, status=None)
    if finishes:
        demo.search.during = lambda: demo.file(sha=NEW)
    (rejection,) = (await demo.submit(_draft("Processes"))).rejections
    assert (rejection.reason, rejection.score) == ("index_incomplete", None)
    assert "waiting to be indexed" in rejection.detail
    assert "`groundly index os`" in rejection.detail


@pytest.mark.parametrize("status", ["failed", "skipped"])
async def test_failed_files_alone_leave_the_topic_below_the_cutoff(demo, status):
    await demo.file(status=status)
    (rejection,) = (await demo.submit(_draft("Processes"))).rejections
    assert (rejection.reason, rejection.nearest) == ("below_relevance_cutoff", None)


async def test_a_map_stored_during_the_search_wins(demo):
    demo.search.during = lambda: demo.stored_elsewhere("Theirs")
    with pytest.raises(MapChanged):
        await demo.submit(_draft("Mine"))
    assert [t.title for t in await demo.topics()] == ["Theirs"]


async def test_a_subject_removed_during_the_search_is_named(demo):
    async def remove():
        async with demo.admissions.admission("os"):
            demo.registry.remove("os")

    demo.search.during = remove
    with pytest.raises(SubjectNotFound):
        await demo.submit(_draft("Processes"))
    assert not (demo.home / "subjects" / "os").exists()


async def test_two_submissions_at_once_store_exactly_one(demo):
    both_searching = asyncio.Barrier(2)

    async def meet():
        await both_searching.wait()

    demo.search.during = meet
    async with asyncio.timeout(10):
        results = await asyncio.gather(
            demo.submit(_draft("First")), demo.submit(_draft("Second")), return_exceptions=True
        )
    assert sorted(type(r).__name__ for r in results) == ["MapChanged", "TreeResult"]
    accepted = next(r for r in results if not isinstance(r, Exception))
    assert await demo.topics() == accepted.topics


async def test_the_search_holds_no_admission_and_no_transaction(demo):
    checked = []

    async def probe():
        async with asyncio.timeout(1), demo.admissions.admission("os"):
            pass
        with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db", timeout=0) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE materials SET size = 2")
        checked.append(True)

    demo.search.during = probe
    assert (await demo.submit(_draft("Processes"))).accepted
    assert checked == [True]


async def test_a_file_on_an_unplugged_source_is_a_source(demo):
    shutil.rmtree(demo.folder)
    assert (await demo.submit(_draft("Processes"))).accepted
    (source,) = (await demo.tree()).topics[0].sources
    assert (source.state, source.available) == ("current", False)


async def test_a_link_follows_only_current_evidence_to_its_confirmed_page(demo):
    await demo.submit(_draft("Processes"))

    async def source():
        (found,) = (await demo.tree()).topics[0].sources
        return (found.state, found.page, (found.uri or "").partition("#")[2], found.available)

    await demo.file(sha=NEW)
    assert await source() == ("changed", 1, "", True)
    key = _handle("Processes\nabout Processes")
    await confirm(demo.database, {key: (5, "n5")})
    assert await source() == ("current", 5, "page=5", True)
    await demo.file(sha=NEW, available=False)
    assert await source() == ("removed", 1, "", False)


async def test_a_source_has_a_uri_only_while_it_resolves_to_its_text(demo):
    await demo.submit(_draft("Processes"))
    (big,) = await demo.topics()

    async def uris():
        (in_tree,) = (await demo.tree()).topics[0].sources
        (in_topic,) = (await demo.topic(big.id)).sources
        assert in_tree.uri == in_topic.uri
        return in_tree.uri

    current = "groundly://os/course/a.pdf#page=1"
    assert await uris() == current
    shutil.rmtree(demo.folder)  # an unplugged source still holds what was indexed
    assert await uris() == current
    await demo.file(status="failed")  # the last indexing of the file failed
    assert await uris() is None
    await demo.file()
    await demo.file(sha=NEW)  # the file changed
    assert await uris() is None


async def test_a_topic_is_read_with_its_family_its_handles_and_its_questions(demo):
    (big,) = await demo.store_map(
        _planned(None, "Big", None, _planned(None, "Small"), _planned(None, "Other"))
    )
    small, other = big.subtopics
    await demo.ask(small.id, "First?")
    await demo.ask(small.id, "Second?")

    detail = await demo.topic(small.id)
    assert (detail.subject, detail.id, detail.title, detail.summary) == (
        "os",
        str(demo.shown(small.id)),
        "Small",
        "about Small",
    )
    assert (
        detail.parent == TopicRef(id=str(demo.shown(big.id)), title="Big")
        and detail.subtopics == []
    )
    (passage,) = detail.sources
    assert (passage.handle, passage.state, passage.available) == (
        _handle("shared"),
        "current",
        True,
    )
    assert passage.uri == "groundly://os/course/a.pdf#page=1" and not detail.source_changed
    assert [(q.stem, q.kind, q.source_changed) for q in detail.questions] == [
        ("First?", "single", False),
        ("Second?", "single", False),
    ]

    whole = await demo.topic(big.id)
    assert whole.parent is None and whole.questions == []
    assert whole.subtopics == [
        SubtopicRef(
            id=str(demo.shown(small.id)), title="Small", question_count=2, changed_question_count=0
        ),
        SubtopicRef(
            id=str(demo.shown(other.id)), title="Other", question_count=0, changed_question_count=0
        ),
    ]
    (node,) = (await demo.tree()).topics
    assert (node.question_count, node.changed_question_count) == (2, 0)
    (summary,) = await demo.topics()
    assert (summary.question_count, summary.changed_question_count) == (2, 0)

    await demo.file(sha=NEW)  # nothing it cites is current any more
    detail = await demo.topic(small.id)
    assert detail.source_changed and detail.sources[0].handle is None
    assert [q.source_changed for q in detail.questions] == [True, True]
    assert (await demo.topics())[0].changed_question_count == 2


async def test_an_unknown_topic_is_named(demo):
    with pytest.raises(UnknownTopic) as unknown:
        await demo.topic(12)
    assert str(unknown.value) == (
        f"topic {demo.shown(12)} is not in os's map — call outline for topic ids"
    )
    assert isinstance(unknown.value, LookupError)


@pytest.mark.parametrize("call", ["submit", "tree", "topics"])
async def test_an_unknown_subject_is_refused(demo, call):
    with pytest.raises(SubjectNotFound):
        await getattr(demo, call)(subject="nope")
    assert not (demo.home / "subjects" / "nope").exists()


async def test_a_tree_that_would_lose_questions_never_reaches_search(demo):
    (kept,) = await demo.store_map(_planned(None, "Kept"))
    await demo.ask(kept.id)
    result = await demo.submit(_draft("Other"))
    (rejection,) = result.rejections
    assert not result.accepted and (rejection.reason, rejection.path) == (
        "topic_has_questions",
        ["Kept"],
    )
    assert demo.search.requests == []
    assert [t.title for t in await demo.topics()] == ["Kept"]


async def test_a_waiting_file_makes_a_weak_match_index_incomplete(demo):
    demo.search.score = 0.5
    await demo.file(path="c.pdf", status=None)
    (rejection,) = (await demo.submit(_draft("Volcanoes"))).rejections
    assert (rejection.reason, rejection.score) == ("index_incomplete", 0.5)
    assert rejection.nearest.uri == "groundly://os/course/a.pdf#page=1"


async def test_a_file_indexed_during_the_search_makes_the_index_incomplete(demo):
    demo.search.score = 0.5
    demo.search.during = lambda: demo.file(path="c.pdf")
    (rejection,) = (await demo.submit(_draft("Volcanoes"))).rejections
    assert rejection.reason == "index_incomplete"


@pytest.mark.parametrize(
    "other",
    [
        lambda a, a1, b: [_planned(a, "A!", None, _planned(a1, "A1")), _planned(b, "B")],
        lambda a, a1, b: [_planned(a, "A", "reworded", _planned(a1, "A1")), _planned(b, "B")],
        lambda a, a1, b: [_planned(b, "B"), _planned(a, "A", None, _planned(a1, "A1"))],
        lambda a, a1, b: [_planned(a, "A"), _planned(b, "B", None, _planned(a1, "A1"))],
    ],
    ids=["title", "summary", "order", "subtopic moved"],
)
async def test_any_other_change_of_the_map_during_the_search_is_named(demo, other):
    a, b = await demo.store_map(
        _planned(None, "A", None, _planned(None, "A1")), _planned(None, "B")
    )
    (a1,) = a.subtopics
    theirs = other(a.id, a1.id, b.id)

    async def rewrite():
        await demo.store_map(*theirs)

    demo.search.during = rewrite
    mine = (_draft("A", _draft("A1", id=a1.id), id=a.id), _draft("B", id=b.id))
    with pytest.raises(MapChanged):
        await demo.submit(*mine)
    assert [t.title for t in await demo.topics()] == [t.title for t in theirs]


async def test_questions_stored_during_the_search_under_a_topic_it_removes_or_splits(demo):
    one, two = await demo.store_map(_planned(None, "One"), _planned(None, "Two"))
    for mine in (
        (_draft("Two", id=two.id),),
        (_draft("One", _draft("Part"), id=one.id), _draft("Two", id=two.id)),
    ):
        demo.search.during = lambda: demo.ask(one.id)
        with pytest.raises(MapChanged):
            await demo.submit(*mine)
        demo.search.during = None
        assert [t.title for t in await demo.topics()] == ["One", "Two"]
        stored = await demo.maps.read("os")
        assert [t.question_count for t in stored] == [1, 0]
        await demo.questions.remove(
            "os", [present(demo.home, q.id) for t in stored for q in t.questions]
        )


async def test_questions_stored_during_the_search_under_a_topic_it_keeps_do_not_matter(demo):
    one, two = await demo.store_map(_planned(None, "One"), _planned(None, "Two"))
    demo.search.during = lambda: demo.ask(one.id)
    result = await demo.submit(_draft("One", id=one.id), _draft("Two!", id=two.id))
    assert result.accepted
    stored = await demo.maps.read("os")
    assert [(t.title, t.question_count) for t in stored] == [("One", 1), ("Two!", 0)]


async def test_a_first_map_is_refused_when_a_map_exists(demo):
    await demo.stored_elsewhere("Kept")
    # A malformed tree too: the one answer is that there is a map, and nothing is searched.
    result = await demo.submit(TopicDraft(" ", "empty title"), first_map=True)
    assert not result.accepted and result.topics is None
    assert [(r.reason, r.path) for r in result.rejections] == [("map_already_exists", [])]
    assert demo.search.requests == []
    assert [t.title for t in await demo.topics()] == ["Kept"]


async def test_a_first_map_that_loses_the_race_gets_map_already_exists(demo):
    demo.search.during = lambda: demo.stored_elsewhere("Theirs")
    result = await demo.submit(_draft("Mine"), first_map=True)
    assert [(r.reason, r.path) for r in result.rejections] == [("map_already_exists", [])]
    assert not result.accepted and result.topics is None
    assert [t.title for t in await demo.topics()] == ["Theirs"]


async def test_a_first_map_is_stored_on_an_unmapped_subject(demo):
    result = await demo.submit(_draft("Processes"), first_map=True)
    assert result.accepted
    assert [t.title for t in await demo.topics()] == ["Processes"]


async def test_without_the_flag_a_second_tree_replaces_the_map(demo):
    await demo.stored_elsewhere("Old")
    assert (await demo.submit(_draft("New"))).accepted
    assert [t.title for t in await demo.topics()] == ["New"]


@pytest.mark.parametrize("mapped", [False, True], ids=["no map", "an equal map"])
async def test_a_subject_replaced_during_the_search_gets_no_map(demo, mapped):
    """An import with replace: another subject at the name, whose map reads the same."""
    if mapped:
        await demo.stored_elsewhere("Kept")

    async def swap():
        demo.search.during = None
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        await demo.file()
        if mapped:
            await demo.stored_elsewhere("Kept")

    demo.search.during = swap
    with pytest.raises(MapChanged, match="the subject was replaced"):
        await demo.submit(_draft("Processes"))
    assert [t.title for t in await demo.topics()] == (["Kept"] if mapped else [])
    # The next submission is for the subject that is there now.
    assert (await demo.submit(_draft("Processes"))).accepted


def _sql(demo, work):
    with SubjectDatabase(demo.home).engine("os").begin() as conn:
        work(conn)


def _stored(demo, query):
    with sqlite3.connect(demo.home / "subjects" / "os" / "subject.db") as conn:
        return conn.execute(query).fetchall()


async def test_a_gate_keeps_the_index_it_started_with(demo):
    _sql(demo, use_by_line)
    await demo.files.switch("os", "by-line")
    m = Material("course", "a.pdf", SHA, 1, 1, "indexed", True, 1, 1, None, "now")
    await demo.files.record_scan("os", "default", "Standard", [m], set())
    await demo.files.save("os", "default", [m])

    demo.search.during = lambda: demo.files.switch("os", "default")
    assert (await demo.submit(_draft("Processes"))).accepted
    (request,) = demo.search.requests
    assert (request.representation, request.leave_out) == ("by-line", [])
    assert _stored(demo, "SELECT DISTINCT representation FROM evidence") == [("by-line",)]


async def test_an_index_replaced_during_the_check_stores_nothing(demo):
    _sql(demo, use_by_line)

    async def replaced():
        _sql(demo, replace_by_line)

    demo.search.during = replaced
    with pytest.raises(IndexChanged):
        await demo.submit(_draft("Processes"))
    assert _stored(demo, "SELECT * FROM topics") == _stored(demo, "SELECT * FROM evidence") == []


async def test_a_waiting_file_that_fails_meanwhile_counts(demo):
    await demo.file(path="b.pdf", status=None)
    demo.search.score = 0.5

    async def fails():
        await demo.file(path="b.pdf", status="failed")

    demo.search.during = fails
    (rejection,) = (await demo.submit(_draft("Volcanoes"))).rejections
    assert rejection.reason == "index_incomplete"


_HANDLES = "SELECT handle, indexed_at FROM evidence_handles"


async def test_an_accepted_map_stores_the_handle_it_cites(demo):
    await demo.submit(_draft("Processes"))
    assert _stored(demo, _HANDLES) == [(_handle("Processes\nabout Processes"), "now")]


async def test_a_file_indexed_again_during_the_search_gets_no_handle(demo):
    demo.search.during = lambda: demo.file(at="later")  # the same revision, indexed anew
    assert (await demo.submit(_draft("Processes"))).accepted
    (source,) = (await demo.tree()).topics[0].sources
    assert source.state == "current"
    assert _stored(demo, _HANDLES) == []


async def _add_second_index(demo):
    m = Material("course", "a.pdf", SHA, 1, 1, "indexed", True, 1, 1, None, "now")
    await demo.files.record_scan("os", "by-line", "By line", [m], set())
    await demo.files.save("os", "by-line", [m])


@pytest.mark.parametrize("moment", ["step1-ok", "step2-404", "step2-failed", "step3"])
async def test_topic_gate_whose_index_is_deleted_says_so(demo, moment):
    await _add_second_index(demo)

    async def delete_during():
        await demo.files.switch("os", "by-line")
        await demo.files.begin_delete("os", "default")
        if moment == "step3":
            await demo.files.finish_delete("os", "default")
        if moment == "step2-404":
            raise IndexNotBuilt("os")
        if moment == "step2-failed":
            raise RagFailed("corrupt")

    demo.search.during = delete_during
    with pytest.raises(IndexChanged) as exc:
        await demo.submit(_draft("Processes"))
    assert "changed meanwhile" in str(exc.value)
    assert "index it with" not in str(exc.value)
    assert _stored(demo, "SELECT * FROM topics") == []


async def test_topic_gate_notices_deletion_before_write(demo):
    await _add_second_index(demo)
    real_replace = demo.maps.replace

    async def delete_then_replace(*args):
        await demo.files.switch("os", "by-line")
        await demo.files.begin_delete("os", "default")
        await real_replace(*args)

    demo.maps.replace = delete_then_replace
    with pytest.raises(IndexChanged):
        await demo.submit(_draft("Processes"))
    assert _stored(demo, "SELECT * FROM topics") == []


async def test_a_switch_meanwhile_changes_nothing_for_topic_gate(demo):
    await _add_second_index(demo)
    demo.search.during = lambda: demo.files.switch("os", "by-line")
    result = await demo.submit(_draft("Processes"))
    assert result.accepted and not result.rejections
    assert _stored(demo, "SELECT representation FROM evidence_handles") == [("default",)]


@pytest.mark.parametrize("error", [IndexNotBuilt("os"), RagFailed("bad"), RagUnavailable("down")])
async def test_other_failures_keep_their_cause_in_topic_gate(demo, error):
    async def fail():
        raise error

    demo.search.during = fail
    with pytest.raises(type(error)) as exc:
        await demo.submit(_draft("Processes"))
    assert str(exc.value) == str(error)


@pytest.mark.parametrize("failure", [None, IndexNotBuilt("os")], ids=["answers", "no index"])
async def test_a_replaced_course_is_still_reported_as_replaced_in_tree(demo, failure):
    async def replace_with_other_index():
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        m = Material("course", "a.pdf", SHA, 1, 1, "indexed", True, 1, 1, None, "now")
        await demo.files.record_import("os", "by-line", "By line", [m])
        if failure is not None:
            raise failure

    demo.search.during = replace_with_other_index
    with pytest.raises(MapChanged, match="the subject was replaced"):
        await demo.submit(_draft("Processes"))


def _stale(number):
    """An ID as another course showed it."""
    return CourseId.of(number, "another course")


def _outdated(topic_id):
    return f"{topic_id} doesn't belong to the present os — read the course again"


@pytest.mark.parametrize("deep", [False, True], ids=["a big topic", "a subtopic"])
async def test_an_outdated_id_is_refused_before_anything_else(demo, deep):
    (big,) = await demo.store_map(_planned(None, "Big", None, _planned(None, "Small")))
    before = await demo.tree()
    stale = _stale(big.subtopics[0].id if deep else big.id)
    part = _draft("Small", id=stale if deep else None)
    tree = _draft("Big", part, id=None if deep else stale)
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(tree, TopicDraft(" ", "a structural fault"))
    assert str(refused.value) == _outdated(stale)
    assert demo.search.requests == []
    assert await demo.tree() == before


def _replace_course(demo, *, fail=None):
    async def swap():
        demo.search.during = None
        shutil.rmtree(demo.home / "subjects" / "os")
        demo.registry.write_manifest(Manifest("os", None, "a later time"))
        link_source(demo.registry, "os", demo.folder, None)
        await demo.file()
        if fail is not None:
            raise fail

    demo.search.during = swap


@pytest.mark.parametrize(
    "failure",
    [None, IndexNotBuilt("os"), RagFailed("bad")],
    ids=["the search answers", "no index", "the worker fails"],
)
async def test_a_course_replaced_during_the_search_names_the_outdated_id(demo, failure):
    (kept,) = await demo.store_map(_planned(None, "Kept"))
    old = present(demo.home, kept.id)
    _replace_course(demo, fail=failure)
    with pytest.raises(OutdatedId) as refused:
        await demo.submit(_draft("Kept", id=old))
    assert str(refused.value) == _outdated(old)
    assert await demo.topics() == []


async def test_a_course_replaced_before_the_admission_gets_no_map(demo):
    """A tree without IDs carries no tag, so nothing but the gate can tell the courses apart."""
    _replace_course(demo)
    swap, demo.search.during = demo.search.during, None

    class Replacing(Admissions):
        @asynccontextmanager
        async def admission(self, subject):
            await swap()
            async with super().admission(subject):
                yield

    demo.admissions = Replacing()
    with pytest.raises(MapChanged, match="the subject was replaced"):
        await demo.submit(_draft("Processes"))
    assert await demo.topics() == []
