"""The question bank as another module reads it: the same evidence the map shows."""

import sqlite3
from pathlib import Path

import pytest
from groundly_server.infra.subject_db import SubjectDatabase, materials_table
from groundly_server.modules.grounding import BankOverview
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlMapStore, SqlQuestionStore
from groundly_server.modules.grounding.application import BankReader, GetTree, GetTreeHandler
from groundly_server.modules.grounding.application.bank import BankItem
from groundly_server.modules.grounding.domain import (
    Checked,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
)
from groundly_server.modules.subjects import Manifest, Source
from groundly_server.modules.subjects.adapters import FileRegistry
from sqlalchemy import insert, update


class _Files:
    def __init__(self, present):
        self._present = present

    def exists(self, subject):
        return True

    async def source_availability(self, subject):
        return self._present

    def sources(self, subject):
        return [Source(name, Path("/") / name) for name in self._present]

    async def source_presence(self, sources):
        return {s: self._present[s.name] for s in sources}


@pytest.fixture
def database(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    for path in ("a.pdf", "b.pdf", "c.pdf"):
        with database.engine("os").begin() as conn:
            conn.execute(
                insert(materials_table).values(
                    source="course",
                    relative_path=path,
                    sha256="s1",
                    size=1,
                    mtime_ns=1,
                    status="indexed",
                    available=True,
                    chunks=1,
                    indexed_at="t",
                )
            )
    return database


def _passage(handle, path="a.pdf", page=1):
    return Passage(handle, "course", path, "s1", page, "Intro", f"text of {handle}")


def _topic(title, *subtopics, sources=None):
    return PlannedTopic(
        None, title, f"about {title}", sources or (_passage(f"t-{title}"),), tuple(subtopics)
    )


def _checked(index, stem, *passages, kind="single", options=None, **draft):
    options = options if options is not None else (Option("yes", True), Option("no", False))
    question = QuestionDraft(kind, stem, None, options, None, tuple(p.handle for p in passages))
    question = QuestionDraft(**{**question.__dict__, **draft})
    return Checked(index, question, tuple(passages), None, True)


def _change(database, path, **values):
    with database.engine("os").begin() as conn:
        conn.execute(
            update(materials_table).where(materials_table.c.relative_path == path).values(**values)
        )


def _reader(database, present=None):
    return BankReader(_Files(present or {"course": True}), SqlBankStore(database))


async def test_the_overview_lists_topics_in_map_order_with_their_questions(database):
    maps, questions = SqlMapStore(database), SqlQuestionStore(database)
    await maps.replace(
        "os",
        [
            _topic("One", _topic("A"), _topic("B")),
            _topic("Two", sources=(_passage("t2", "b.pdf"),)),
        ],
        (),
    )
    tree = await maps.read("os")
    a = tree[0].subtopics[0]
    two = tree[1]
    await questions.add(
        "os",
        a.id,
        [
            _checked(0, "q1", _passage("h1")),
            _checked(
                1,
                "q2",
                _passage("h2"),
                kind="multiple",
                options=(Option("x", True), Option("y", True)),
            ),
        ],
    )
    await questions.add("os", two.id, [_checked(0, "q3", _passage("h3", "b.pdf"))])
    _change(database, "b.pdf", sha256="s2")

    overview = await _reader(database).overview("os")

    with sqlite3.connect(database._path("os")) as conn:
        stored = conn.execute("SELECT created_at FROM subject").fetchone()[0]
    assert overview.marker == stored
    assert [t.title for t in overview.topics] == ["One", "Two"]
    assert [t.title for t in overview.topics[0].subtopics] == ["A", "B"]
    assert overview.topics[0].questions == ()
    assert overview.topics[0].subtopics[0].questions == (
        BankItem(1, "single", False),
        BankItem(2, "multiple", False),
    )
    assert overview.topics[0].subtopics[1].questions == ()
    assert overview.topics[1].questions == (BankItem(3, "single", True),)


async def test_a_question_comes_in_full(database):
    maps, questions = SqlMapStore(database), SqlQuestionStore(database)
    cited = [_passage("h1"), _passage("h2", "b.pdf", page=None), _passage("h3", "c.pdf")]
    await maps.replace("os", [_topic("One", sources=tuple(cited))], ())
    topic = (await maps.read("os"))[0].id
    options = (Option("x", True), Option("y", False), Option("z", True))
    draft = _checked(0, "Pick", *cited, kind="multiple", options=options, code="  if x:\n    y")
    open_ = _checked(1, "Explain", cited[0], kind="open", options=(), reference_answer="Because.")
    accepted, _ = await questions.add("os", topic, [draft, open_])
    first, second = (i for _, i in accepted)
    _change(database, "b.pdf", sha256="s2")  # its file changed
    _change(database, "c.pdf", available=False)  # its file was not found by the last scan
    present = {"course": False}  # the source is unplugged

    reader = _reader(database, present)
    marker, found = await reader.questions(
        "os", [first, second, 999], await reader.availability(reader.sources("os"))
    )

    assert marker is not None and sorted(found) == [first, second]
    q = found[first]
    assert (q.topic_id, q.kind, q.stem, q.code) == (topic, "multiple", "Pick", "  if x:\n    y")
    assert q.options == options and q.reference_answer is None
    assert found[second].reference_answer == "Because." and found[second].options == ()

    tree = await GetTreeHandler(_Files(present), maps).handle(GetTree("os"))
    assert list(q.sources) == tree.topics[0].sources
    assert [(s.state, s.available) for s in q.sources] == [
        ("current", False),
        ("changed", False),
        ("removed", False),
    ]


async def test_an_unknown_id_is_left_out(database):
    marker, found = await _reader(database).questions("os", [1, 2])
    assert marker is not None and found == {}


async def test_a_subject_without_subject_db_has_an_empty_bank(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    reader = BankReader(_Files({}), SqlBankStore(SubjectDatabase(tmp_path)))

    assert await reader.overview("os") == BankOverview(None, ())
    assert await reader.questions("os", [1]) == (None, {})
    assert not (tmp_path / "subjects" / "os" / "subject.db").exists()
