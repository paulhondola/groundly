"""Which citations a lookup is asked about, and what it may store: confirmations and handles."""

import sqlite3

import pytest
from groundly_contracts.rag import RagCitationPlace
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    index_outcomes_table,
    indexes_table,
)
from groundly_server.modules.grounding.adapters import (
    SqlCitationStore,
)
from groundly_server.modules.grounding.application import CitationLookup
from groundly_server.modules.grounding.domain import (
    NOT_FOUND,
    Checked,
    Found,
    LookupFile,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
    evidence_state,
    shape,
)
from groundly_server.modules.subjects import Manifest, Material
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from sqlalchemy import delete

from tests.server.material_rows import change_material, insert_material
from tests.server.present_stores import PresentMaps, PresentQuestions


@pytest.fixture
def database(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    _file(database, "a.pdf")
    return database


@pytest.fixture
def maps(database):
    return PresentMaps(database)


@pytest.fixture
def store(database):
    return SqlCitationStore(database)


def _file(database, path, **row):
    with database.engine("os").begin() as conn:
        insert_material(conn, path, **row)


def _change(database, path, **values):
    with database.engine("os").begin() as conn:
        change_material(conn, path, **values)


def _passage(handle, path="a.pdf", sha="s1", page=1, source="course", indexed_at="t"):
    return Passage(
        handle, source, path, sha, page, "Intro", f"text of {handle}", indexed_at=indexed_at
    )


def _topic(title, *sources):
    return PlannedTopic(None, title, f"about {title}", sources, ())


async def _map(maps, *topics):
    await maps.replace("os", "default", list(topics), shape(await maps.read("os")))


def _rows(database, table):
    with sqlite3.connect(database._path("os")) as conn:
        return conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()


async def _wanted(store, index="default"):
    """Every file with what is asked about it."""
    found = {}
    for file in await store.files("os", index):
        found[file] = await store.wanted("os", index, file, 0, 500)
    return found


async def _keys(store):
    return sorted(w.key for wanted in (await _wanted(store)).values() for w in wanted)


async def _one(store):
    ((file, wanted),) = (await _wanted(store)).items()
    return file, wanted


async def _shown(maps):
    """(state, page, handle) of each citation of the map, in order."""
    return [(s.state, s.page, s.handle) for t in await maps.read("os") for s in t.sources]


async def test_only_citations_without_a_counting_handle_are_wanted(database, maps, store):
    paths = ["waiting.pdf", "failed.pdf", "missing.pdf", "ignored.pdf", "changed.pdf", "asked.pdf"]
    for path in paths:
        _file(database, path)
    await _map(maps, *(_topic(p, _passage(p, p, indexed_at=None)) for p in paths[:-1]))
    (topic, *_) = await maps.read("os")
    question = QuestionDraft(
        "single", "Why?", None, (Option("y", True), Option("n", False)), None, ("h",)
    )
    by_question = _passage("asked.pdf", "asked.pdf", indexed_at=None)
    await PresentQuestions(database).add(
        "os", "default", topic.id, [Checked(0, question, (by_question,), None, True)]
    )
    with database.engine("os").begin() as conn:  # a new revision, with no outcome of it yet
        conn.exec_driver_sql(
            "UPDATE materials SET sha256 = 's2' WHERE relative_path = 'waiting.pdf'"
        )
    _change(database, "failed.pdf", status="failed")
    _change(database, "missing.pdf", available=False)
    _change(database, "ignored.pdf", available=False)
    _change(database, "changed.pdf", sha256="s2")
    # current without a handle, and changed: cited by a question and by a topic
    assert await _keys(store) == ["asked.pdf", "changed.pdf"]
    wanted = {w.key: w for ws in (await _wanted(store)).values() for w in ws}
    assert (wanted["asked.pdf"].current, wanted["changed.pdf"].current) == (True, False)


async def test_a_citation_with_a_counting_handle_is_not_wanted(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    assert await store.files("os", "default") == []
    _change(database, "a.pdf", indexed_at="u")  # indexed again: the handle no longer counts
    file, (wanted,) = await _one(store)
    assert file == LookupFile("course", "a.pdf", "s1", "u")
    assert (wanted.key, wanted.page, wanted.text, wanted.current) == ("h1", 1, "text of h1", True)


async def test_a_moved_citation_is_wanted_where_it_stands_now(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    _change(database, "a.pdf", sha256="s2")
    file, (wanted,) = await _one(store)
    assert (wanted.page, wanted.current) == (1, False)
    await store.store("os", "default", file, [Found("h1", True, 4, "n4")])
    _change(database, "a.pdf", indexed_at="u")
    file, (wanted,) = await _one(store)
    assert (wanted.page, wanted.current) == (4, True)
    _change(database, "a.pdf", sha256="s1")  # back as it was first read
    file, (wanted,) = await _one(store)
    assert (wanted.page, wanted.current) == (1, True)


async def test_two_sources_with_one_path_stay_apart(database, maps, store):
    _file(database, "a.pdf", source="other")
    await _map(
        maps,
        _topic("One", _passage("h1", indexed_at=None)),
        _topic("Two", _passage("h2", source="other", indexed_at=None)),
    )
    asked = await _wanted(store)
    assert {(f.source, tuple(w.key for w in ws)) for f, ws in asked.items()} == {
        ("course", ("h1",)),
        ("other", ("h2",)),
    }
    course = next(f for f in asked if f.source == "course")
    await store.store(
        "os", "default", course, [Found("h1", True, 1, "n1"), Found("h2", True, 1, "n2")]
    )
    assert [s[2] for s in await _shown(maps)] == ["n1", None]


async def test_wanted_pages_through_a_file(database, maps, store):
    passages = [_passage(f"h{n}", indexed_at=None) for n in range(5)]
    await _map(maps, _topic("One", *passages))
    (file,) = await store.files("os", "default")
    seen, after = [], 0
    while page := await store.wanted("os", "default", file, after, 2):
        seen.append([w.key for w in page])
        after = page[-1].id
    assert seen == [["h0", "h1"], ["h2", "h3"], ["h4"]]


async def test_storing_confirms_only_another_revision(database, maps, store):
    await _map(maps, _topic("One", _passage("h1", indexed_at=None)))
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 1, "n1")])
    assert _rows(database, "evidence_confirmations") == []
    assert await _shown(maps) == [("current", 1, "n1")]

    _change(database, "a.pdf", sha256="s2")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 3, "n3")])
    assert [row[1:] for row in _rows(database, "evidence_confirmations")] == [("s2", 3)]
    assert await _shown(maps) == [("current", 3, "n3")]
    assert await store.files("os", "default") == []


async def test_a_text_no_passage_holds_loses_its_handle(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    _change(database, "a.pdf", indexed_at="u")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 1, None)])
    assert await _shown(maps) == [("current", 1, None)]
    assert _rows(database, "evidence_handles") == []
    assert await _keys(store) == ["h1"]  # looked for again at the next run


async def test_a_text_not_found_loses_its_handle_and_confirms_nothing(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    _change(database, "a.pdf", sha256="s2")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", False, None, None)])
    assert _rows(database, "evidence_handles") == []
    assert _rows(database, "evidence_confirmations") == []
    assert await _shown(maps) == [("changed", 1, None)]


def _reindexed(database):
    _change(database, "a.pdf", indexed_at="u")


def _edited(database):
    """A scan that finds an edit keeps the outcome of the revision before it."""
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("UPDATE materials SET sha256 = 's2'")


def _removed(database):
    _change(database, "a.pdf", available=False)


def _replaced_index(database):
    with database.engine("os").begin() as conn:
        conn.execute(delete(index_outcomes_table))
        conn.execute(delete(indexes_table))


@pytest.mark.parametrize("meanwhile", [_reindexed, _edited, _removed, _replaced_index])
async def test_a_late_answer_stores_nothing(database, maps, store, meanwhile):
    await _map(maps, _topic("One", _passage("h1", indexed_at=None)))
    file, _ = await _one(store)
    meanwhile(database)
    await store.store("os", "default", file, [Found("h1", True, 1, "n1")])
    assert _rows(database, "evidence_handles") == []
    assert _rows(database, "evidence_confirmations") == []


async def test_a_citation_confirmed_meanwhile_keeps_its_page(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    _change(database, "a.pdf", sha256="s2")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 3, "n3")])
    await store.store("os", "default", file, [Found("h1", True, 5, "n5")])
    assert await _shown(maps) == [("current", 3, "n3")]


async def test_an_answer_never_lands_on_the_snapshot_that_took_a_row_id(database, maps, store):
    _file(database, "b.pdf")
    kept = _passage("h0", "b.pdf")
    await _map(maps, _topic("One", kept, _passage("h1", indexed_at=None)))
    dropped = max(row[0] for row in _rows(database, "evidence"))
    file, _ = await _one(store)
    # replaced twice meanwhile: the snapshot goes, and a newer one takes its row id
    await _map(maps, _topic("Two", kept))
    await _map(maps, _topic("Three", kept, _passage("h2", indexed_at=None)))
    assert max((row[0], row[1]) for row in _rows(database, "evidence")) == (dropped, "h2")
    await store.store("os", "default", file, [Found("h1", True, 9, "n9")])
    assert [row[2] for row in _rows(database, "evidence_handles")] == ["h0"]


async def test_handles_go_with_their_citation_and_their_index(database, maps, store):
    _file(database, "b.pdf")
    await _map(maps, _topic("One", _passage("h1"), _passage("h2", "b.pdf")))
    assert len(_rows(database, "evidence_handles")) == 2
    await _map(maps, _topic("Two", _passage("h2", "b.pdf")))
    assert [row[2] for row in _rows(database, "evidence_handles")] == ["h2"]
    with database.engine("os").begin() as conn:
        conn.execute(delete(indexes_table))
    assert _rows(database, "evidence_handles") == []


async def test_a_scan_deletes_no_handle(database, maps):
    await _map(maps, _topic("One", _passage("h1")))
    before = _rows(database, "evidence_handles")
    files = SqlSubjectStore(database)
    changed = Material("course", "a.pdf", "s2", 1, 1, None, True, None, 0, None, None)
    await files.record_scan("os", "default", "Standard", [changed], [])
    assert _rows(database, "evidence_handles") == before and before


async def test_a_subject_without_subject_db_has_nothing_to_look_up(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("new", None, "t"))
    store = SqlCitationStore(SubjectDatabase(tmp_path))
    assert await store.files("new", "default") == []
    assert not (tmp_path / "subjects" / "new" / "subject.db").exists()


async def test_two_lookups_at_once_agree(database, maps, store):
    files = SqlSubjectStore(database)
    initial = Material("course", "a.pdf", "s1", 1, 1, "indexed", True, 1, 1, None, "t")
    await files.record_scan("os", "default", "Standard", [initial], {("course", "a.pdf", "s1")})
    await files.save("os", "default", [initial])
    await _map(maps, _topic("One", _passage("h1")))

    edited = Material("course", "a.pdf", "s2", 1, 1, "indexed", True, 1, 1, None, "u1")
    await files.record_scan("os", "by-line", "By line", [edited], set())
    await files.save("os", "by-line", [edited])
    await files.save("os", "default", [edited])

    (file_def,) = await store.files("os", "default")
    (file_by,) = await store.files("os", "by-line")
    assert await store.wanted("os", "default", file_def, 0, 500)
    assert await store.wanted("os", "by-line", file_by, 0, 500)

    # Different pages: first sets the page; second changes neither page nor stores its handle.
    await store.store("os", "default", file_def, [Found("h1", True, 3, "hd")])
    await store.store("os", "by-line", file_by, [Found("h1", True, 5, "hb")])
    assert [row[1:] for row in _rows(database, "evidence_confirmations")] == [("s2", 3)]
    assert [(r[1], r[2]) for r in _rows(database, "evidence_handles")] == [("default", "hd")]

    # Equal pages: both handles are stored, each under its index.
    await store.store("os", "by-line", file_by, [Found("h1", True, 3, "hb3")])
    assert [row[1:] for row in _rows(database, "evidence_confirmations")] == [("s2", 3)]
    assert sorted((r[1], r[2]) for r in _rows(database, "evidence_handles")) == [
        ("by-line", "hb3"),
        ("default", "hd"),
    ]


def _mark(database, sha, handle="h1"):
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO evidence_marks SELECT id, ? FROM evidence WHERE handle = ?", (sha, handle)
        )


async def _question(database, maps, passage):
    (topic, *_) = await maps.read("os")
    draft = QuestionDraft(
        "single", "Why?", None, (Option("y", True), Option("n", False)), None, ("h",)
    )
    await PresentQuestions(database).add(
        "os", "default", topic.id, [Checked(0, draft, (passage,), None, True)]
    )


@pytest.mark.parametrize(
    "confirmed, present, marked, expected",
    [
        ("s2", None, "s2", "removed"),
        (NOT_FOUND, "s1", None, "changed"),
        ("s2", "s2", "s2", "current"),
        (None, "s1", "s1", "changed"),
        (None, "s1", None, "current"),
        (None, "s2", None, "changed"),
        (None, "s1", "s0", "current"),  # a mark at another revision has no effect
    ],
)
def test_the_state_of_a_citation(confirmed, present, marked, expected):
    assert evidence_state("s1", confirmed, present, marked) == expected


async def test_a_marked_citation_is_wanted_and_reads_changed(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    await _question(database, maps, _passage("h1"))
    _mark(database, "s1")
    (topic,) = await maps.read("os")
    assert [(s.state, s.page, s.handle) for s in topic.sources] == [("changed", 1, None)]
    assert [q.source_changed for q in topic.questions] == [True]
    _, (wanted,) = await _one(store)
    assert (wanted.current, wanted.own_page, wanted.marked) == (False, True, True)
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("UPDATE evidence_marks SET sha256 = 's0'")
    _change(database, "a.pdf", indexed_at="u")
    _, (wanted,) = await _one(store)
    assert (wanted.current, wanted.marked) == (True, False)


@pytest.mark.parametrize("taken", ["s1", "s0"], ids=["at the file's revision", "earlier"])
async def test_finding_a_marked_text_clears_the_mark(database, maps, store, taken):
    await _map(maps, _topic("One", _passage("h1")))
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("UPDATE evidence SET sha256 = ?", (taken,))
        conn.exec_driver_sql("DELETE FROM evidence_handles")
    _mark(database, "s1")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 1, "n1")])
    assert _rows(database, "evidence_marks") == []
    assert await _shown(maps) == [("current", 1, "n1")]
    confirmed = [row[1:] for row in _rows(database, "evidence_confirmations")]
    assert confirmed == ([] if taken == "s1" else [("s1", 1)])


async def test_a_marked_text_on_another_page_of_its_own_revision_stays_marked(
    database, maps, store
):
    await _map(maps, _topic("One", _passage("h1")))
    _mark(database, "s1")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 4, "n4")])
    assert len(_rows(database, "evidence_marks")) == 1
    assert await _shown(maps) == [("changed", 1, None)]


async def test_a_gate_that_accepts_a_marked_passage_again_clears_the_mark(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    _mark(database, "s1")
    await _question(database, maps, _passage("h1"))
    assert _rows(database, "evidence_marks") == []
    (topic,) = await maps.read("os")
    assert [q.source_changed for q in topic.questions] == [False]


async def test_an_import_check_leaves_a_marked_citation_changed(database, maps, store, tmp_path):
    await _map(maps, _topic("One", _passage("h1", indexed_at=None)))
    _change(database, "a.pdf", sha256="e" * 64)
    _mark(database, "e" * 64)
    requests = []

    class Elsewhere:
        async def find_citations(self, request):
            requests.append(request)
            return [RagCitationPlace(page=4, passage=None) for _ in request.citations]

    lookup = CitationLookup(store, Elsewhere())
    await lookup.check_import(tmp_path, "os", "default", lambda: None)
    assert requests == []
    assert await _shown(maps) == [("changed", 1, None)]
    assert len(_rows(database, "evidence_marks")) == 1
    assert _rows(database, "evidence_confirmations") == []

    await lookup.revalidate("os", "default")
    assert await _shown(maps) == [("current", 4, None)]
    assert _rows(database, "evidence_marks") == []


async def test_a_citation_a_restore_did_not_find_is_wanted_despite_a_handle(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("INSERT INTO evidence_confirmations SELECT id, '', NULL FROM evidence")
    assert await _keys(store) == ["h1"]


async def test_clearing_a_mark_keeps_a_confirmation_at_another_revision(database, maps, store):
    await _map(maps, _topic("One", _passage("h1")))
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("INSERT INTO evidence_confirmations SELECT id, 's2', 3 FROM evidence")
        conn.exec_driver_sql("DELETE FROM evidence_handles")
    _mark(database, "s1")
    file, _ = await _one(store)
    await store.store("os", "default", file, [Found("h1", True, 1, "n1")])
    assert _rows(database, "evidence_marks") == []
    assert await _shown(maps) == [("current", 1, "n1")]
    assert [row[1:] for row in _rows(database, "evidence_confirmations")] == [("s2", 3)]
