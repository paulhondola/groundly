"""The map and its evidence in subject.db: stored whole or not at all, evidence never edited."""

import asyncio
import sqlite3
import threading

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    index_outcomes_table,
    materials_table,
)
from groundly_server.modules.grounding import MapChanged, MaterialChanged
from groundly_server.modules.grounding.adapters import (
    SqlBankStore,
    SqlMapStore,
    SqlQuestionStore,
)
from groundly_server.modules.grounding.adapters import topics as topic_adapters
from groundly_server.modules.grounding.adapters.evidence import read_files
from groundly_server.modules.grounding.application.evidence import file_states
from groundly_server.modules.grounding.domain import (
    Checked,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
    shape,
)
from groundly_server.modules.subjects import IndexChanged, Manifest, OutdatedId
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError

from tests.ids import present
from tests.server.material_rows import (
    change_material,
    confirm,
    insert_material,
    insert_outcome,
    record_index,
    replace_by_line,
    use_by_line,
)
from tests.server.present_stores import PresentMaps


@pytest.fixture
def database(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    _file(database, "a.pdf")
    _file(database, "b.pdf")
    return database


@pytest.fixture
def store(database):
    return PresentMaps(database)


def _file(database, path, sha="s1", available=True, status="indexed"):
    with database.engine("os").begin() as conn:
        insert_material(conn, path, sha, available, status)


def _change(database, path, **values):
    with database.engine("os").begin() as conn:
        change_material(conn, path, **values)


def _passage(handle, path="a.pdf", sha="s1", page=1, score=2.0, indexed_at="t"):
    text = f"text of {handle}"
    return Passage(handle, "course", path, sha, page, "Intro", text, score, indexed_at)


def _topic(title, *sources, id=None, subtopics=()):
    return PlannedTopic(
        id, title, f"about {title}", sources or (_passage(title),), tuple(subtopics)
    )


def _rows(database, table):
    path = database._path("os")
    with sqlite3.connect(path) as conn:
        return conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()


def _cite(database, handle):
    """A question on the first topic that cites the snapshot, as the question bank will."""
    with sqlite3.connect(database._path("os")) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO questions (topic_id, kind, stem, created_at) "
            "SELECT MIN(id), 'open', '?', 't' FROM topics"
        )
        conn.execute(
            "INSERT INTO question_evidence SELECT 1, id, 0 FROM evidence WHERE handle = ?",
            (handle,),
        )


def _everything(database):
    return [
        _rows(database, t)
        for t in ("topics", "evidence", "evidence_confirmations", "topic_evidence")
    ]


async def _shape(store):
    return shape(await store.read("os"))


async def test_a_stored_map_reads_back_in_order(store):
    best, second = _passage("h1", score=3.0, page=2), _passage("h2", "b.pdf", score=1.5)
    await store.replace(
        "os",
        "default",
        [
            _topic("Processes", best, second, subtopics=[_topic("Threads"), _topic("Fork")]),
            _topic("Memory"),
        ],
        (),
    )
    topics = await store.read("os")
    assert [t.title for t in topics] == ["Processes", "Memory"]
    assert [t.title for t in topics[0].subtopics] == ["Threads", "Fork"]
    assert topics[0].summary == "about Processes"
    first = topics[0].sources[0]
    assert [s.text for s in topics[0].sources] == ["text of h1", "text of h2"]
    assert (first.source, first.relative_path, first.page) == ("course", "a.pdf", 2)
    assert (first.heading_path, first.state) == ("Intro", "current")
    assert not topics[0].source_changed
    assert await _shape(store) == tuple(
        (t.id, t.title, t.summary, tuple((c.id, c.title, c.summary, ()) for c in t.subtopics))
        for t in topics
    )


async def test_a_kept_topic_keeps_its_id_when_renamed_and_moved(store):
    await store.replace("os", "default", [_topic("Old parent", subtopics=[_topic("Child")])], ())
    old_parent = (await store.read("os"))[0]
    child = old_parent.subtopics[0]

    await store.replace(
        "os", "default", [_topic("Promoted", id=child.id), _topic("Fresh")], await _shape(store)
    )
    promoted, fresh = await store.read("os")
    assert (promoted.id, promoted.title, promoted.subtopics) == (child.id, "Promoted", ())
    assert fresh.id > max(old_parent.id, child.id)  # a dropped id is never given again
    assert old_parent.id not in await _shape(store)

    # and back down, under a topic that did not exist before
    await store.replace(
        "os",
        "default",
        [_topic("New parent", subtopics=[_topic("Demoted", id=child.id)])],
        await _shape(store),
    )
    (parent,) = await store.read("os")
    assert [(t.id, t.title) for t in parent.subtopics] == [(child.id, "Demoted")]


async def test_identical_evidence_is_stored_once(database, store):
    shared = _passage("h1")
    await store.replace("os", "default", [_topic("One", shared), _topic("Two", shared)], ())
    assert len(_rows(database, "evidence")) == 1
    await store.replace("os", "default", [_topic("Three", _passage("h2"))], await _shape(store))
    assert [row[1] for row in _rows(database, "evidence")] == ["h2"]
    assert len(_rows(database, "topic_evidence")) == 1


async def test_a_map_replaced_meanwhile_is_refused(database, store):
    await store.replace("os", "default", [_topic("Kept")], ())
    before = _everything(database)
    with pytest.raises(MapChanged):
        await store.replace("os", "default", [_topic("Late")], ())
    assert _everything(database) == before


async def test_a_map_that_differs_in_title_summary_or_order_is_refused(database, store):
    await store.replace("os", "default", [_topic("A", subtopics=[_topic("A1")]), _topic("B")], ())
    expected = await _shape(store)
    a, b = await store.read("os")
    (a1,) = a.subtopics
    reworded = PlannedTopic(a.id, "A", "reworded", (_passage("A"),), (_topic("A1", id=a1.id),))
    for other in (
        [_topic("A!", id=a.id, subtopics=[_topic("A1", id=a1.id)]), _topic("B", id=b.id)],
        [reworded, _topic("B", id=b.id)],
        [_topic("B", id=b.id), _topic("A", id=a.id, subtopics=[_topic("A1", id=a1.id)])],
    ):
        await store.replace("os", "default", other, expected)
        before = _everything(database)
        with pytest.raises(MapChanged):
            await store.replace("os", "default", [_topic("Late")], expected)
        assert _everything(database) == before
        await store.replace(
            "os",
            "default",
            [_topic("A", id=a.id, subtopics=[_topic("A1", id=a1.id)]), _topic("B", id=b.id)],
            await _shape(store),
        )


@pytest.mark.parametrize("fault", ["removed", "split"])
async def test_questions_that_arrived_meanwhile_refuse_a_map_that_loses_them(
    database, store, fault
):
    await store.replace("os", "default", [_topic("One"), _topic("Two")], ())
    expected = await _shape(store)
    _cite(database, "One")
    after = _everything(database)
    one, two = await store.read("os")
    tree = (
        [_topic("Two", id=two.id)]
        if fault == "removed"
        else [_topic("One", id=one.id, subtopics=[_topic("Part")]), _topic("Two", id=two.id)]
    )
    with pytest.raises(MapChanged):
        await store.replace("os", "default", tree, expected)
    assert _everything(database) == after
    await store.replace(
        "os", "default", [_topic("One", id=one.id), _topic("Two!", id=two.id)], expected
    )
    assert [t.title for t in await store.read("os")] == ["One", "Two!"]


async def test_two_submissions_at_once_store_one_whole_map(store):
    outcomes = await asyncio.gather(
        store.replace("os", "default", [_topic("A1"), _topic("A2")], ()),
        store.replace("os", "default", [_topic("B1"), _topic("B2")], ()),
        return_exceptions=True,
    )
    assert sorted(type(o).__name__ for o in outcomes) == ["MapChanged", "NoneType"]
    assert [t.title for t in await store.read("os")] in (["A1", "A2"], ["B1", "B2"])


@pytest.mark.parametrize("change", [{"available": False}, {"sha256": "s2"}, {"status": "failed"}])
async def test_submit_tree_names_a_material_removed_during_the_check(database, store, change):
    await store.replace("os", "default", [_topic("Kept")], ())
    before = _everything(database)
    _change(database, "b.pdf", **change)
    with pytest.raises(MaterialChanged, match="^'b.pdf' changed"):
        await store.replace(
            "os",
            "default",
            [_topic("New", _passage("h1"), _passage("h2", "b.pdf"))],
            await _shape(store),
        )
    assert _everything(database) == before


async def test_a_cancelled_replace_leaves_the_old_map(database, store, monkeypatch):
    await store.replace("os", "default", [_topic("Kept")], ())
    before, ids = _everything(database), await _shape(store)
    reached, release, finished = threading.Event(), threading.Event(), threading.Event()
    real = topic_adapters.run_unit_of_work

    async def paused(work):
        def held(check):
            def wait_then_check():
                reached.set()
                release.wait(5)
                check()

            try:
                return work(wait_then_check)
            finally:
                finished.set()

        return await real(held)

    monkeypatch.setattr(topic_adapters, "run_unit_of_work", paused)
    task = asyncio.create_task(store.replace("os", "default", [_topic("Never")], ids))
    assert await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert await asyncio.to_thread(finished.wait, 5)
    assert _everything(database) == before and before[0]


async def test_an_error_halfway_leaves_the_old_map(database, store):
    await store.replace("os", "default", [_topic("Kept")], ())
    before = _everything(database)
    twice = _passage("h9")  # the second topic_evidence row for it breaks the primary key
    with pytest.raises(IntegrityError):
        await store.replace(
            "os", "default", [_topic("New"), _topic("Broken", twice, twice)], await _shape(store)
        )
    assert _everything(database) == before


async def test_evidence_never_changes(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1", page=1))], ())
    before = _rows(database, "evidence")
    _change(database, "a.pdf", sha256="s2")
    (topic,) = await store.read("os")
    assert topic.sources[0].state == "changed" and topic.source_changed

    await confirm(database, {"h1": (2, "n2")})
    assert _rows(database, "evidence") == before
    (topic,) = await store.read("os")
    assert (topic.sources[0].state, topic.sources[0].page) == ("current", 2)

    _change(database, "a.pdf", sha256="s3")
    (topic,) = await store.read("os")
    assert (topic.sources[0].state, topic.sources[0].page) == ("changed", 1)
    await confirm(database, {"h1": (3, "n3")})
    (topic,) = await store.read("os")
    assert (topic.sources[0].state, topic.sources[0].page) == ("current", 3)

    _change(database, "a.pdf", sha256="s1")  # the file is back as it was first read
    (topic,) = await store.read("os")
    assert (topic.sources[0].state, topic.sources[0].page) == ("current", 1)
    _change(database, "a.pdf", available=False)
    (topic,) = await store.read("os")
    assert topic.sources[0].state == "removed"


async def _present(store):
    (topic,) = await store.read("os")
    (source,) = topic.sources
    return source.handle, source.indexed, source.state


async def test_the_present_handle_follows_the_evidence(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    assert await _present(store) == ("h1", True, "current")

    for status in ("failed", "skipped"):  # the index does not hold it, though the file is as read
        _change(database, "a.pdf", status=status)
        assert await _present(store) == (None, False, "current")
    _change(database, "a.pdf", status="indexed")  # indexed again: the handle must be found again
    assert await _present(store) == (None, True, "current")
    await confirm(database, {"h1": (1, "h1")})
    assert await _present(store) == ("h1", True, "current")

    _change(database, "a.pdf", sha256="s2")
    assert await _present(store) == (None, True, "changed")
    await confirm(database, {"h1": (1, "n1")})
    assert await _present(store) == ("n1", True, "current")
    _change(database, "a.pdf", status="failed")
    assert await _present(store) == (None, False, "current")

    _change(database, "a.pdf", sha256="s3", status="indexed")
    assert await _present(store) == (None, True, "changed")
    _change(database, "a.pdf", available=False)
    assert await _present(store) == (None, True, "removed")


async def test_a_gate_stores_the_handle_it_was_given(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    assert [row[1:] for row in _rows(database, "evidence_handles")] == [("default", "h1", "t")]


@pytest.mark.parametrize("indexed_at", ["before", None])
async def test_a_gate_stores_no_handle_for_a_file_indexed_again(database, store, indexed_at):
    passage = _passage("h1", indexed_at=indexed_at)
    await store.replace("os", "default", [_topic("One", passage)], ())
    assert _rows(database, "evidence_handles") == []
    assert await _present(store) == (None, True, "current")


async def test_a_reused_snapshot_gets_the_handle_of_the_new_outcome(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    _change(database, "a.pdf", indexed_at="u")
    assert await _present(store) == (None, True, "current")
    await store.replace(
        "os", "default", [_topic("One", _passage("h1", indexed_at="u"))], await _shape(store)
    )
    assert await _present(store) == ("h1", True, "current")
    assert [row[1:] for row in _rows(database, "evidence_handles")] == [("default", "h1", "u")]


async def test_two_citations_in_one_passage_show_its_handle(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"), _passage("h2"))], ())
    _change(database, "a.pdf", indexed_at="u")
    await confirm(database, {"h1": (1, "both"), "h2": (1, "both")})
    (topic,) = await store.read("os")
    assert [s.handle for s in topic.sources] == ["both", "both"]


async def test_evidence_of_a_waiting_or_lost_file_reads_by_its_state(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    with database.engine("os").begin() as conn:
        conn.execute(delete(index_outcomes_table))  # lost: the revision is unchanged
    assert await _present(store) == (None, False, "current")
    with database.engine("os").begin() as conn:
        conn.execute(update(materials_table).values(sha256="s2"))  # waiting: a new revision
    assert await _present(store) == (None, False, "changed")


async def test_evidence_a_question_cites_is_kept_when_the_map_drops_it(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    _cite(database, "h1")
    (topic,) = await store.read("os")
    await store.replace(
        "os", "default", [_topic("One", _passage("h2", "b.pdf"), id=topic.id)], await _shape(store)
    )
    assert [row[1] for row in _rows(database, "evidence")] == ["h1", "h2"]


async def test_dropping_confirmed_evidence_drops_its_confirmation(database, store):
    await store.replace("os", "default", [_topic("One", _passage("h1"))], ())
    _change(database, "a.pdf", sha256="s2")
    await confirm(database, {"h1": (3, "n1")})
    assert len(_rows(database, "evidence_confirmations")) == 1
    await store.replace(
        "os", "default", [_topic("Two", _passage("h2", "b.pdf"))], await _shape(store)
    )
    assert [row[1] for row in _rows(database, "evidence")] == ["h2"]
    assert _rows(database, "evidence_confirmations") == []


async def test_a_subject_without_subject_db_is_an_empty_map(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("new", None, "t"))
    store = SqlMapStore(SubjectDatabase(tmp_path))
    assert await store.read("new") == []
    assert not (tmp_path / "subjects" / "new" / "subject.db").exists()


STATES = ["searchable", "waiting", "changed", "failed", "skipped", "missing"]


@pytest.mark.parametrize("state", STATES)
async def test_one_rule_for_a_files_state(database, state):
    status = {"waiting": None, "failed": "failed", "skipped": "skipped"}.get(state, "indexed")
    with database.engine("os").begin() as conn:
        record_index(conn, "by-line")
        available = state != "missing"
        outcome_at = "s0" if state == "changed" else "s1"
        insert_material(conn, "c.pdf", "s1", available, status=None)
        if status is not None:
            insert_outcome(conn, "c.pdf", "by-line", outcome_at, status)
        insert_outcome(
            conn, "c.pdf", "default", "s1", "failed" if status != "failed" else "indexed"
        )

    materials = await SqlSubjectStore(database).materials("os", "by-line")
    with database.engine("os").begin() as conn:
        files = read_files(conn, "os", "by-line")
    assert file_states("os", materials) == files
    found = files["course", "c.pdf"]
    assert (found.indexed, found.present) == (state in ("searchable", "missing"), available)
    assert (found.cause is None) == (state in ("searchable", "missing"))


async def test_a_map_is_not_stored_against_an_index_that_is_gone(database, store):
    with database.engine("os").begin() as conn:
        use_by_line(conn)
        replace_by_line(conn)
    with pytest.raises(IndexChanged):
        await store.replace("os", "by-line", [_topic("One", _passage("h1"))], ())
    assert await store.read("os") == []


async def test_a_tests_citations_use_the_courses_index(database, store):
    with database.engine("os").begin() as conn:
        use_by_line(conn)
    passage = _passage("h1")
    await store.replace("os", "by-line", [_topic("One", passage)], ())
    (topic,) = await store.read("os")
    draft = QuestionDraft(
        "single", "Why?", None, (Option("yes", True), Option("no", False)), None, ("h1",)
    )
    accepted, _ = await SqlQuestionStore(database).add(
        "os",
        "by-line",
        present(database._path("os").parents[2], topic.id),
        [Checked(0, draft, (passage,), None, True)],
    )
    ((_, question_id),) = accepted
    _, found = await SqlBankStore(database).questions("os", [question_id], include_sources=True)
    (source,) = found[question_id].sources
    assert (source.indexed, source.handle) == (True, "h1")


async def test_evidence_uses_only_the_present_revisions_outcome(database, store):
    with database.engine("os").begin() as conn:
        use_by_line(conn)
    await store.replace("os", "by-line", [_topic("One", _passage("h1"))], ())
    with database.engine("os").begin() as conn:
        # the file moved on, and the index's `indexed` outcome stayed at the old revision
        conn.execute(update(materials_table).values(sha256="s2"))
    ((source,),) = [t.sources for t in await store.read("os")]
    assert (source.indexed, source.handle) == (False, None)


async def test_replace_raises_index_changed_before_other_checks_when_deletion_has_begun(
    database, store
):
    from groundly_server.modules.subjects import Material

    await store.replace("os", "default", [_topic("Kept")], ())
    subjects = SqlSubjectStore(database)
    await subjects.switch("os", "default")
    m = Material("course", "a.pdf", "s1", 1, 1, "indexed", True, 1, 1, None, "t")
    await subjects.record_scan("os", "by-line", "By line", [m], set())
    await subjects.save("os", "by-line", [m])
    await subjects.switch("os", "by-line")
    await subjects.begin_delete("os", "default")
    before = _everything(database)

    # Even with wrong expected shape and first_map=True, IndexChanged comes first.
    with pytest.raises(IndexChanged):
        await store.replace("os", "default", [_topic("New", _passage("h1"))], (), first_map=True)
    assert _everything(database) == before


async def test_a_tree_with_another_courses_id_is_refused_under_the_lock(database, store):
    await store.replace("os", "default", [_topic("Kept")], ())
    (kept,) = await store.read("os")
    before = [_rows(database, t) for t in _TABLES]
    stale = CourseId.of(kept.id, "another course")
    with pytest.raises(OutdatedId):
        await store.replace("os", "default", [_topic("Late", id=stale)], await _shape(store))
    assert [_rows(database, t) for t in _TABLES] == before


_TABLES = ("topics", "topic_evidence", "evidence", "evidence_handles")
