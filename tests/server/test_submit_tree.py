"""Submitting a map: nothing is searched for a malformed tree, nothing is half stored, and what
changes during the search is named."""

import asyncio
import hashlib
import shutil
import sqlite3
from collections import defaultdict

import pytest
from groundly_contracts.rag import RagBatchSearchResponse, RagHit
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.grounding import (
    GetTopics,
    GetTree,
    MapChanged,
    MaterialChanged,
    SubmitTree,
    TopicDraft,
)
from groundly_server.modules.grounding.adapters import SqlMapStore
from groundly_server.modules.grounding.application import (
    GetTopicsHandler,
    GetTreeHandler,
    SubmitTreeHandler,
)
from groundly_server.modules.grounding.domain import Confirmation, Passage, PlannedTopic
from groundly_server.modules.subjects import Material, SubjectNotFound
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog, link_source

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
        self.files = SqlSubjectStore(database)
        self.catalog = SubjectCatalog(self.registry, self.files)
        self.maps = SqlMapStore(database)
        self.admissions = Admissions()
        self.search = FakeSearch()
        link_source(self.registry, "os", folder, None)

    async def file(self, sha=SHA, available=True):
        material = Material("course", "a.pdf", sha, 1, 1, "indexed", available, 1, 1, None, "now")
        await self.files.save("os", [material])

    async def submit(self, *tree, subject="os"):
        handler = SubmitTreeHandler(self.catalog, self.search, self.maps, self.admissions)
        return await handler.handle(SubmitTree(subject, tree))

    async def tree(self, subject="os"):
        return await GetTreeHandler(self.catalog, self.maps).handle(GetTree(subject))

    async def topics(self, subject="os"):
        return await GetTopicsHandler(self.catalog, self.maps).handle(GetTopics(subject))

    async def stored_elsewhere(self, title):
        """Another submission's map, committed without the gate."""
        passage = Passage(_handle(title), "course", "a.pdf", SHA, 1, None, title, 2.0)
        planned = PlannedTopic(None, title, title, (passage,), ())
        await self.maps.replace("os", [planned], await self.maps.topic_ids("os"))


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
    assert node.id == big.id and node.subtopics[0].title == "Threads"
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
    assert (request.k, request.rerank) == (12, True)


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
    before = await demo.topics()
    demo.search.during = lambda: demo.file(sha=NEW)
    with pytest.raises(MaterialChanged, match="a.pdf changed"):
        await demo.submit(_draft("Processes"))
    assert [t.title for t in await demo.topics()] == [t.title for t in before] == ["Kept"]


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
            conn.execute("UPDATE materials SET chunks = 2")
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
        return (found.state, found.page, found.uri.partition("#")[2], found.available)

    await demo.file(sha=NEW)
    assert await source() == ("changed", 1, "page=1", True)
    (waiting,) = await demo.maps.unconfirmed("os")
    await demo.maps.confirm("os", [Confirmation(waiting.handle, NEW, 5, "n5")])
    assert await source() == ("current", 5, "page=5", True)
    await demo.file(sha=NEW, available=False)
    assert await source() == ("removed", 1, "page=1", False)


@pytest.mark.parametrize("call", ["submit", "tree", "topics"])
async def test_an_unknown_subject_is_refused(demo, call):
    with pytest.raises(SubjectNotFound):
        await getattr(demo, call)(subject="nope")
    assert not (demo.home / "subjects" / "nope").exists()
