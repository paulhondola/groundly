"""The question bank in subject.db: stored whole or not at all, sharing evidence with the map."""

import asyncio
import sqlite3
import threading

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    index_outcomes_table,
    materials_table,
    question_evidence_table,
)
from groundly_server.modules.grounding.adapters import SqlMapStore, SqlQuestionStore
from groundly_server.modules.grounding.adapters import questions as question_adapters
from groundly_server.modules.grounding.adapters.evidence import evidence_by_owner
from groundly_server.modules.grounding.domain import (
    Checked,
    Fault,
    Option,
    Passage,
    PassageMismatch,
    PlannedTopic,
    QuestionDraft,
    TopicChanged,
    UnknownQuestions,
    shape,
)
from groundly_server.modules.subjects import IndexChanged, Manifest, OutdatedId
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError

from tests.ids import present
from tests.server.material_rows import change_material, confirm, insert_material
from tests.server.present_stores import PresentMaps, PresentQuestions


@pytest.fixture
def database(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    for path in ("a.pdf", "b.pdf"):
        with database.engine("os").begin() as conn:
            insert_material(conn, path)
    return database


@pytest.fixture
def maps(database):
    return PresentMaps(database)


@pytest.fixture
def store(database):
    return PresentQuestions(database)


def _change(database, path, **values):
    with database.engine("os").begin() as conn:
        change_material(conn, path, **values)


def _passage(handle, path="a.pdf", sha="s1", page=1, text=None, indexed_at="t"):
    text = text or f"text of {handle}"
    return Passage(handle, "course", path, sha, page, "Intro", text, indexed_at=indexed_at)


def _topic(title, *sources, id=None, subtopics=()):
    return PlannedTopic(
        id, title, f"about {title}", sources or (_passage(f"t-{title}"),), tuple(subtopics)
    )


def _checked(index, stem, *passages, options=None, kind="single", **draft):
    if options is None:
        options = (Option("yes", True), Option("no", False))
    question = QuestionDraft(kind, stem, None, options, None, tuple(p.handle for p in passages))
    question = QuestionDraft(**{**question.__dict__, **draft})
    return Checked(index, question, tuple(passages), None, True)


def _rows(database, sql):
    with sqlite3.connect(database._path("os")) as conn:
        return conn.execute(sql).fetchall()


def _tables(database):
    return [
        _rows(database, f"SELECT * FROM {t} ORDER BY 1, 2")
        for t in ("evidence", "questions", "question_options", "question_evidence")
    ]


async def _leaf(maps, title="Leaf"):
    await maps.replace("os", "default", [_topic(title)], ())
    return (await maps.read("os"))[0].id


async def test_a_stored_question_keeps_everything_it_was_given(database, maps, store):
    topic = await _leaf(maps)
    first, second = _passage("h1"), _passage("h2", "b.pdf", page=None)
    options = (Option("x", False), Option("y", True), Option("z", False))
    accepted, rejected = await store.add(
        "os",
        "default",
        topic,
        [
            _checked(0, "Pick one", first, second, options=options, code="  if x:\n    y"),
            _checked(1, "Explain", first, kind="open", options=(), reference_answer="Because."),
        ],
    )
    assert rejected == [] and [i for i, _ in accepted] == [0, 1]
    ids = [q for _, q in accepted]

    assert _rows(
        database, "SELECT id, topic_id, kind, stem, code, reference_answer FROM questions"
    ) == [
        (ids[0], topic, "single", "Pick one", "  if x:\n    y", None),
        (ids[1], topic, "open", "Explain", None, "Because."),
    ]
    assert _rows(database, "SELECT * FROM question_options ORDER BY 1, 2") == [
        (ids[0], 0, "x", 0),
        (ids[0], 1, "y", 1),
        (ids[0], 2, "z", 0),
    ]
    cited = _rows(
        database,
        "SELECT question_id, e.handle, position FROM question_evidence "
        "JOIN evidence e ON e.id = evidence_id ORDER BY 1, 3",
    )
    assert cited == [(ids[0], "h1", 0), (ids[0], "h2", 1), (ids[1], "h1", 0)]

    (read,) = await maps.read("os")
    assert [(q.id, q.kind, q.stem, q.source_changed) for q in read.questions] == [
        (ids[0], "single", "Pick one", False),
        (ids[1], "open", "Explain", False),
    ]


async def test_evidence_is_shared_between_the_gates(database, maps, store):
    shared = _passage("h1")
    await maps.replace("os", "default", [_topic("One", shared)], ())
    before = _rows(database, "SELECT * FROM evidence")
    (topic,) = await maps.read("os")
    await store.add("os", "default", topic.id, [_checked(0, "Why?", shared)])
    assert _rows(database, "SELECT * FROM evidence") == before

    await store.add("os", "default", topic.id, [_checked(0, "And?", _passage("h9", "b.pdf"))])
    assert [r[1] for r in _rows(database, "SELECT * FROM evidence ORDER BY id")] == ["h1", "h9"]
    assert _rows(database, "SELECT profile FROM evidence WHERE handle = 'h9'") == [
        ("question-gate-1",)
    ]


def _handles(database):
    return _rows(
        database,
        "SELECT e.handle, h.handle, h.indexed_at FROM evidence_handles h "
        "JOIN evidence e ON e.id = h.evidence_id ORDER BY 1",
    )


async def test_a_gate_stores_the_handle_it_was_given(database, maps, store):
    topic = await _leaf(maps)
    await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    assert ("h1", "h1", "t") in _handles(database)


@pytest.mark.parametrize("indexed_at", ["before", None])
async def test_a_gate_stores_no_handle_for_a_file_indexed_again(database, maps, store, indexed_at):
    topic = await _leaf(maps)
    passage = _passage("h1", indexed_at=indexed_at)
    accepted, _ = await store.add("os", "default", topic, [_checked(0, "Why?", passage)])
    assert accepted and "h1" not in [row[0] for row in _handles(database)]
    (read,) = await maps.read("os")
    assert not read.questions[0].source_changed


async def test_a_reused_snapshot_gets_the_handle_of_the_new_outcome(database, maps, store):
    topic = await _leaf(maps)
    await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    _change(database, "a.pdf", indexed_at="u")
    again = _passage("h1", indexed_at="u")
    await store.add("os", "default", topic, [_checked(0, "And?", again)])
    assert ("h1", "h1", "u") in _handles(database)


async def test_two_citations_in_one_passage_show_its_handle(database, maps, store):
    topic = await _leaf(maps)
    cited = _checked(0, "Why?", _passage("h1"), _passage("h2"))
    await store.add("os", "default", topic, [cited])
    _change(database, "a.pdf", indexed_at="u")
    await confirm(database, {"h1": (1, "both"), "h2": (1, "both")})
    with database.engine("os").connect() as conn:
        found = evidence_by_owner(conn, question_evidence_table, "question_id", "default")
    assert [[s.handle for s in sources] for sources in found.values()] == [["both", "both"]]


CHANGES = [
    {"source": "other"},
    {"relative_path": "b.pdf"},
    {"sha256": "s2"},
    {"page": 7},
    {"text": "another text"},
]


@pytest.mark.parametrize("change", CHANGES)
async def test_a_passage_that_reads_differently_is_refused(database, maps, store, change):
    stored = _passage("h1")
    await maps.replace("os", "default", [_topic("One", stored)], ())
    topic = (await maps.read("os"))[0].id
    await store.add("os", "default", topic, [_checked(0, "Why?", stored)])
    before = _tables(database) + [_rows(database, "SELECT * FROM topic_evidence")]
    other = Passage(**{**stored.__dict__, **change})

    with pytest.raises(PassageMismatch, match="different text for a saved passage"):
        await store.add("os", "default", topic, [_checked(0, "Again?", other)])
    with pytest.raises(PassageMismatch):
        await maps.replace(
            "os", "default", [_topic("One", other, id=topic)], shape(await maps.read("os"))
        )
    assert _tables(database) + [_rows(database, "SELECT * FROM topic_evidence")] == before


async def test_a_duplicate_stored_by_a_concurrent_session_is_rejected_not_stored_twice(
    database, maps, store
):
    topic = await _leaf(maps)
    one, two = _passage("h1"), _passage("h2")
    results = await asyncio.gather(
        store.add("os", "default", topic, [_checked(0, "Same question?", one)]),
        store.add("os", "default", topic, [_checked(0, " same QUESTION? ", two)]),
    )
    stored = [r for r in results if r[0]]
    refused = [r for r in results if r[1]]
    assert len(stored) == 1 and len(refused) == 1
    assert refused[0][1][0][1].reason == "duplicate_question"
    assert len(_rows(database, "SELECT * FROM questions")) == 1
    assert len(_rows(database, "SELECT * FROM evidence WHERE handle IN ('h1', 'h2')")) == 1


async def test_the_last_place_in_a_full_topic_goes_to_one_of_two_calls(database, maps, store):
    topic = await _leaf(maps)
    with sqlite3.connect(database._path("os")) as conn:
        conn.executemany(
            "INSERT INTO questions (topic_id, kind, stem, created_at) VALUES (?, 'open', ?, 't')",
            [(topic, f"stem {i}") for i in range(199)],
        )
    results = await asyncio.gather(
        store.add("os", "default", topic, [_checked(0, "late one", _passage("h1"))]),
        store.add("os", "default", topic, [_checked(0, "late two", _passage("h2"))]),
    )
    assert sorted(len(r[0]) for r in results) == [0, 1]
    (full,) = [r[1] for r in results if r[1]]
    assert full[0][1].reason == "bank_full"
    assert len(_rows(database, "SELECT * FROM questions")) == 200


async def test_a_topic_that_changed_meanwhile_stores_nothing(database, maps, store):
    topic = await _leaf(maps)
    await maps.replace(
        "os",
        "default",
        [_topic("Leaf", id=topic, subtopics=[_topic("Child")])],
        shape(await maps.read("os")),
    )
    with pytest.raises(
        TopicChanged,
        match=f"topic {present(maps.database._path('os').parents[2], topic)} was removed or given subtopics",
    ):
        await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    await maps.replace("os", "default", [_topic("Other")], shape(await maps.read("os")))
    with pytest.raises(TopicChanged):
        await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    assert _rows(database, "SELECT * FROM evidence WHERE handle = 'h1'") == []
    assert _tables(database)[1:] == [[], [], []]


async def test_a_file_changed_meanwhile_rejects_only_the_questions_citing_it(database, maps, store):
    topic = await _leaf(maps)
    _change(database, "b.pdf", sha256="s2")
    accepted, rejected = await store.add(
        "os",
        "default",
        topic,
        [_checked(0, "From b", _passage("h2", "b.pdf")), _checked(1, "From a", _passage("h1"))],
    )
    assert [i for i, _ in accepted] == [1]
    assert [(i, f.reason) for i, f in rejected] == [(0, "sources_outdated")]
    assert rejected[0][1].detail.startswith("'b.pdf' ")
    assert [r[0] for r in _rows(database, "SELECT stem FROM questions")] == ["From a"]
    assert [r[0] for r in _rows(database, "SELECT handle FROM evidence WHERE handle = 'h2'")] == []


@pytest.mark.parametrize(
    "change, state, handled",
    [
        ({"sha256": "s2", "status": "failed"}, "changed", False),
        ({"status": "failed"}, "current", False),
        ({"status": "skipped"}, "current", False),
        ({"available": False}, "removed", False),
    ],
    ids=["failed new revision", "unread", "skipped", "removed"],
)
async def test_evidence_of_a_file_without_text_reads_by_its_state(
    database, maps, store, change, state, handled
):
    topic = await _leaf(maps)
    await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    _change(database, "a.pdf", **change)
    with database.engine("os").connect() as conn:
        (sources,) = evidence_by_owner(
            conn, question_evidence_table, "question_id", "default"
        ).values()
    assert [(e.state, e.handle is not None) for e in sources] == [(state, handled)]


async def test_evidence_of_a_waiting_or_lost_file_reads_by_its_state(database, maps, store):
    topic = await _leaf(maps)
    await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])

    def read():
        with database.engine("os").connect() as conn:
            (sources,) = evidence_by_owner(
                conn, question_evidence_table, "question_id", "default"
            ).values()
        return [(e.state, e.handle) for e in sources]

    with database.engine("os").begin() as conn:
        conn.execute(delete(index_outcomes_table))  # lost: the revision is unchanged
    assert read() == [("current", None)]
    with database.engine("os").begin() as conn:
        conn.execute(update(materials_table).values(sha256="s2"))  # waiting: a new revision
    assert read() == [("changed", None)]


async def _cancel_before_commit(monkeypatch, call):
    """Cancel `call` once its work is done and only the check before the commit is left."""
    reached, release, finished = threading.Event(), threading.Event(), threading.Event()
    real = question_adapters.run_unit_of_work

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

    monkeypatch.setattr(question_adapters, "run_unit_of_work", paused)
    task = asyncio.create_task(call)
    assert await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert await asyncio.to_thread(finished.wait, 5)


async def test_a_cancelled_add_stores_nothing(database, maps, store, monkeypatch):
    topic = await _leaf(maps)
    before = _tables(database)
    await _cancel_before_commit(
        monkeypatch, store.add("os", "default", topic, [_checked(0, "Never", _passage("h1"))])
    )
    assert _tables(database) == before


async def test_a_cancelled_removal_keeps_the_questions_and_their_evidence(
    database, maps, store, monkeypatch
):
    topic = await _leaf(maps)
    accepted, _ = await store.add("os", "default", topic, [_checked(0, "Kept", _passage("h1"))])
    before = _tables(database)
    await _cancel_before_commit(monkeypatch, store.remove("os", [accepted[0][1]]))
    assert _tables(database) == before


async def test_an_error_on_the_last_insert_stores_nothing(database, maps, store):
    topic = await _leaf(maps)
    before = _tables(database)
    twice = _passage("h9")  # the second question_evidence row for it breaks the primary key
    with pytest.raises(IntegrityError):
        await store.add(
            "os",
            "default",
            topic,
            [_checked(0, "Fine", _passage("h1")), _checked(1, "Broken", twice, twice)],
        )
    assert _tables(database) == before


async def test_a_question_is_changed_only_when_none_of_its_passages_is_current(
    database, maps, store
):
    await maps.replace(
        "os",
        "default",
        [_topic("Big", subtopics=[_topic("Small"), _topic("Tiny")]), _topic("Other")],
        (),
    )
    big, other = await maps.read("os")
    small, tiny = big.subtopics
    await store.add(
        "os",
        "default",
        small.id,
        [
            _checked(0, "both", _passage("h1"), _passage("h2", "b.pdf")),
            _checked(1, "only b", _passage("h2", "b.pdf")),
        ],
    )
    await store.add("os", "default", tiny.id, [_checked(0, "only a", _passage("h1"))])
    _change(database, "a.pdf", sha256="s2")

    big, other = await maps.read("os")
    small, tiny = big.subtopics
    assert [(q.stem, q.source_changed) for q in small.questions] == [
        ("both", False),
        ("only b", False),
    ]
    assert [(q.stem, q.source_changed) for q in tiny.questions] == [("only a", True)]
    assert (big.question_count, big.changed_question_count) == (3, 1)
    assert (small.question_count, tiny.changed_question_count) == (2, 1)
    assert (other.question_count, other.changed_question_count) == (0, 0)

    _change(database, "b.pdf", available=False)
    big, _ = await maps.read("os")
    assert (big.question_count, big.changed_question_count) == (3, 3)


async def test_remove_deletes_the_questions_and_the_evidence_nothing_else_uses(
    database, maps, store
):
    kept = _passage("h1")
    await maps.replace("os", "default", [_topic("One", kept)], ())
    topic = (await maps.read("os"))[0].id
    accepted, _ = await store.add(
        "os",
        "default",
        topic,
        [
            _checked(0, "shares", kept, _passage("h2", "b.pdf")),
            _checked(1, "alone", _passage("h3", "b.pdf", page=3)),
            _checked(2, "keeps", _passage("h2", "b.pdf")),
        ],
    )
    first, alone, last = (q for _, q in accepted)

    await store.remove("os", [alone, alone])
    handles = {r[0] for r in _rows(database, "SELECT handle FROM evidence")}
    assert handles == {"h1", "h2"}

    await store.remove("os", [first])
    assert {r[0] for r in _rows(database, "SELECT handle FROM evidence")} == {"h1", "h2"}
    await store.remove("os", [last])
    assert {r[0] for r in _rows(database, "SELECT handle FROM evidence")} == {"h1"}
    assert _rows(database, "SELECT * FROM questions") == []
    assert _rows(database, "SELECT * FROM question_options") == []


async def test_one_unknown_id_removes_nothing_and_names_only_the_unknown_ones(
    database, maps, store
):
    topic = await _leaf(maps)
    accepted, _ = await store.add("os", "default", topic, [_checked(0, "Why?", _passage("h1"))])
    (_, real) = accepted[0]
    before = _tables(database)
    with pytest.raises(UnknownQuestions) as caught:
        await store.remove("os", [real, 998, 999])
    home = database._path("os").parents[2]
    assert str(caught.value) == (
        f"os has no question {present(home, 998)}, {present(home, 999)} — nothing was removed"
    )
    assert _tables(database) == before


async def test_add_raises_index_changed_before_other_checks_when_deletion_has_begun(
    database, maps, store
):
    from groundly_server.modules.subjects import Material

    topic = await _leaf(maps)
    subjects = SqlSubjectStore(database)
    await subjects.switch("os", "default")
    m = Material("course", "a.pdf", "s1", 1, 1, "indexed", True, 1, 1, None, "t")
    await subjects.record_scan("os", "by-line", "By line", [m], set())
    await subjects.save("os", "by-line", [m])
    await subjects.switch("os", "by-line")
    await subjects.begin_delete("os", "default")
    before = _tables(database)

    # Even with a missing topic id, passages on a deleting index raise IndexChanged first.
    with pytest.raises(IndexChanged):
        await store.add("os", "default", 999_999, [_checked(0, "Why?", _passage("h1"))])
    assert _tables(database) == before
    assert topic is not None


async def test_malformed_handle_on_imported_course_without_index_keeps_unknown_passage(
    tmp_path,
):
    FileRegistry(tmp_path).write_manifest(Manifest("imp", None, "t"))
    db = SubjectDatabase(tmp_path)
    subjects = SqlSubjectStore(db)
    await subjects.record_import("imp", "default", "Standard", [])
    maps = SqlMapStore(db)
    # A topic with no passages (e.g. imported map without files).
    await maps.replace("imp", "default", [PlannedTopic(None, "Leaf", "about", (), ())], ())
    (topic,) = await maps.read("imp")
    q_store = SqlQuestionStore(db)
    draft = QuestionDraft(
        "single", "Why?", None, (Option("y", True), Option("n", False)), None, ("not-a-handle",)
    )
    fault = Fault("unknown_passage", "not in this course's index: not-a-handle")
    accepted, rejected = await q_store.add(
        "imp",
        "default",
        present(db._path("imp").parents[2], topic.id, "imp"),
        [Checked(0, draft, (), fault, False)],
    )
    assert accepted == [] and [(i, f.reason) for i, f in rejected] == [(0, "unknown_passage")]


async def test_a_question_for_another_courses_topic_is_refused_under_the_lock(
    database, maps, store
):
    topic = await _leaf(maps)
    await store.add("os", "default", topic, [_checked(0, "Kept?", _passage("h1"))])
    before = _tables(database)
    stale = CourseId.of(topic, "another course")
    with pytest.raises(OutdatedId):
        await store.add("os", "default", stale, [_checked(0, "Late?", _passage("h2"))])
    assert _tables(database) == before


async def test_one_outdated_id_removes_nothing(database, maps, store):
    topic = await _leaf(maps)
    accepted, _ = await store.add(
        "os",
        "default",
        topic,
        [_checked(0, "Why?", _passage("h1")), _checked(1, "How?", _passage("h1"))],
    )
    (_, first), (_, second) = accepted
    old = CourseId.of(second, "an earlier course")
    before = _tables(database)
    with pytest.raises(OutdatedId) as caught:
        await store.remove("os", [first, old])
    assert str(caught.value) == f"{old} doesn't belong to the present os — read the course again"
    assert _tables(database) == before
