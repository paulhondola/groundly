"""The map and the bank as data files: what is written reads back equal, and one fault refuses the
whole load."""

import dataclasses
import json
import math
import re
import sqlite3
import tracemalloc

import pytest
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_table,
)
from groundly_server.modules.grounding import (
    InvalidMapData,
    MapCounts,
    UnexportableEvidence,
)
from groundly_server.modules.grounding.adapters import (
    SqlBankStore,
    SqlTransferStore,
)
from groundly_server.modules.grounding.application import BankTransfer, transfer
from groundly_server.modules.grounding.domain import (
    Checked,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
    shape,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from pydantic import ValidationError
from sqlalchemy import update

from tests.server.material_rows import (
    change_material,
    confirm,
    insert_material,
    insert_outcome,
)
from tests.server.present_stores import PresentMaps, PresentQuestions

SHA, SHA2, SHA3 = "a" * 64, "b" * 64, "c" * 64
BOTH = ("map", "questions")


def _handle(n):
    return f"{n:016x}"


def _subject(home, *paths):
    FileRegistry(home).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(home)
    with database.engine("os").begin() as conn:
        for path in paths:
            insert_material(conn, path, SHA)
    return database


@pytest.fixture
def database(tmp_path):
    return _subject(tmp_path / "home", "a.pdf", "b.pdf")


@pytest.fixture
def staged(tmp_path):
    FileRegistry(tmp_path / "staged").write_manifest(Manifest("os", None, "t"))
    return SubjectDatabase(tmp_path / "staged")


def _transfer(database):
    return BankTransfer(SqlTransferStore(database), SqlBankStore(database))


async def _move_materials(database, staged):
    materials = await SqlSubjectStore(database).materials("os", "default")
    copies = [dataclasses.replace(m, id=None) for m in materials]
    await SqlSubjectStore(SubjectDatabase(staged._home)).save("os", "default", copies)


def _passage(n, path="a.pdf", page=1):
    return Passage(_handle(n), "course", path, SHA, page, "Intro", f"passage {n} ş", 2.5)


def _topic(title, *sources, id=None, subtopics=()):
    return PlannedTopic(id, title, f"about {title}", sources, tuple(subtopics))


def _checked(stem, *passages, kind="single", options=None, **draft):
    if options is None:
        options = (Option("yes", True), Option("no", False))
    question = QuestionDraft(kind, stem, None, options, None, tuple(p.handle for p in passages))
    question = QuestionDraft(**{**question.__dict__, **draft})
    return Checked(0, question, tuple(passages), None, True)


async def _fill(database):
    """Two big topics, one with two subtopics; questions of all three kinds on the leaves."""
    maps, bank = PresentMaps(database), PresentQuestions(database)
    shared = _passage(1)
    await maps.replace(
        "os",
        "default",
        [
            _topic(
                "A",
                _passage(2),
                subtopics=[_topic("A1", shared), _topic("A2", _passage(3, "b.pdf", None))],
            ),
            _topic("B", _passage(4, "b.pdf"), _passage(5)),
        ],
        (),
    )
    a, b = await maps.read("os")
    a1, a2 = a.subtopics
    three = (Option("x", True), Option("y", True), Option("z", False))
    await bank.add("os", "default", a1.id, [_checked("One?", shared, _passage(6), code="  x = 1")])
    await bank.add(
        "os",
        "default",
        a2.id,
        [_checked("Two?", _passage(7, "b.pdf"), kind="multiple", options=three)],
    )
    await bank.add(
        "os",
        "default",
        b.id,
        [_checked("Three?", _passage(5), kind="open", options=(), reference_answer="So.")],
    )
    return maps, bank


async def _read(database):
    topics = await PresentMaps(database).read("os")
    ids = [q.id for t in topics for s in (t, *t.subtopics) for q in s.questions]
    _, questions = await SqlBankStore(database).questions("os", ids, include_sources=True)
    return topics, questions


def _bytes(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*.jsonl")}


def _numbered(folder):
    """The data files with each citation's key replaced by the order it first appears in: every
    load gives fresh keys."""
    seen = {}

    def number(found):
        return seen.setdefault(found[0], b'"key %d"' % len(seen))

    files = sorted(_bytes(folder).items())
    return {name: re.sub(rb'"[0-9a-f]{16}"', number, data) for name, data in files}


def _keys(database):
    """Each citation's key by its text."""
    with database.engine("os").connect() as conn:
        return dict(conn.exec_driver_sql("SELECT text, handle FROM evidence").all())


def _citations(database):
    """What each topic and question cites, by the text of the passages."""
    with database.engine("os").connect() as conn:
        return [
            conn.exec_driver_sql(
                f"SELECT {owner}_id, position, text FROM {owner}_evidence"
                " JOIN evidence ON evidence.id = evidence_id ORDER BY 1, 2"
            ).all()
            for owner in ("topic", "question")
        ]


async def test_every_loaded_citation_gets_a_fresh_key(database, tmp_path):
    await _fill(database)
    await _transfer(database).dump("os", tmp_path / "data", BOTH)
    original = _keys(database)
    loads = []
    for name in ("one", "two"):
        FileRegistry(tmp_path / name).write_manifest(Manifest("os", None, "t"))
        target = SubjectDatabase(tmp_path / name)
        await _transfer(target).load(tmp_path / name, "os", tmp_path / "data", BOTH, "default")
        assert _citations(target) == _citations(database)
        keys = _keys(target)
        assert all(re.fullmatch("[0-9a-f]{16}", key) for key in keys.values())
        assert len(keys) == len(original)
        assert not set(keys.values()) & set(original.values())
        loads.append(set(keys.values()))
    assert not loads[0] & loads[1]


async def test_a_dump_loads_back_equal(database, staged, tmp_path):
    await _fill(database)
    # b.pdf gets a newer revision, and one of its passages is found again in it
    with database.engine("os").begin() as conn:
        change_material(conn, "b.pdf", sha256=SHA2)
    await confirm(database, {_handle(4): (9, None)})
    counts = await _transfer(database).dump("os", tmp_path / "data", BOTH)
    assert counts == MapCounts(4, 3)

    await _move_materials(database, staged)
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
    )
    assert loaded == counts
    highest = {
        name: json.loads((tmp_path / "data" / f"{part}/{name}.jsonl").read_text().splitlines()[0])[
            "highest_id"
        ]
        for part, name in (("map", "topics"), ("questions", "questions"))
    }
    assert (loaded.highest_topic, loaded.highest_question) == (
        highest["topics"],
        highest["questions"],
    )
    assert await _read(staged) == await _read(database)
    await _transfer(staged).dump("os", tmp_path / "again", BOTH)
    assert _numbered(tmp_path / "again") == _numbered(tmp_path / "data")


async def test_two_dumps_of_an_unchanged_subject_are_byte_identical(database, tmp_path):
    await _fill(database)
    for name in ("one", "two"):
        await _transfer(database).dump("os", tmp_path / name, BOTH)
    assert _bytes(tmp_path / "one") == _bytes(tmp_path / "two")
    assert len(_bytes(tmp_path / "one")) == 4


async def test_ids_continue_above_the_highest_ever_given(database, staged, tmp_path):
    maps, bank = await _fill(database)
    topics, questions = await _read(database)
    last_topic, last_question = topics[1].id, max(questions)
    await bank.remove("os", [last_question])
    await maps.replace(
        "os",
        "default",
        [
            _topic(
                "A",
                _passage(2),
                id=topics[0].id,
                subtopics=[
                    _topic("A1", _passage(1), id=topics[0].subtopics[0].id),
                    _topic("A2", _passage(3, "b.pdf", None), id=topics[0].subtopics[1].id),
                ],
            )
        ],
        shape(topics),
    )
    assert last_topic > max(t.id for t in (topics[0], *topics[0].subtopics))

    await _transfer(database).dump("os", tmp_path / "data", BOTH)
    await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")

    await _move_materials(database, staged)
    kept = await PresentMaps(staged).read("os")
    await PresentMaps(staged).replace(
        "os",
        "default",
        [
            _topic(
                "A",
                _passage(2),
                id=kept[0].id,
                subtopics=[_topic(t.title, _passage(1), id=t.id) for t in kept[0].subtopics],
            ),
            _topic("New", _passage(1)),
        ],
        shape(kept),
    )
    new = (await PresentMaps(staged).read("os"))[1]
    assert new.id > last_topic
    accepted, _ = await PresentQuestions(staged).add(
        "os", "default", new.id, [_checked("N?", _passage(1))]
    )
    assert accepted[0][1] > last_question


@pytest.mark.parametrize("has_database", [True, False])
async def test_an_empty_map_loads_back(tmp_path, staged, has_database):
    FileRegistry(tmp_path / "home").write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path / "home")
    if has_database:
        database.engine("os")
    transfer = _transfer(database)
    assert await transfer.dump("os", tmp_path / "data", BOTH) == MapCounts(0, 0)
    assert database.exists("os") is has_database
    assert set(_bytes(tmp_path / "data").values()) == {b""}
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
    )
    assert loaded == MapCounts(0, 0)
    assert await PresentMaps(staged).read("os") == []


@pytest.mark.parametrize("handle", [None, _handle(40), "junk"])
async def test_a_confirmation_travels_without_a_handle(database, staged, tmp_path, handle):
    await _fill(database)
    with database.engine("os").begin() as conn:
        change_material(conn, "b.pdf", sha256=SHA2)
    await confirm(database, {_handle(4): (9, None)})
    await _transfer(database).dump("os", tmp_path / "data", BOTH)
    path = tmp_path / "data/map/evidence.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert {"sha256": SHA2, "page": 9, "handle": None} in [line["confirmation"] for line in lines]

    for line in lines:
        if line["confirmation"]:
            line["confirmation"]["handle"] = handle
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
    with staged.engine("os").connect() as conn:
        stored = conn.exec_driver_sql("SELECT sha256, page FROM evidence_confirmations").all()
    assert [tuple(row) for row in stored] == [(SHA2, 9)]


async def test_a_part_is_written_and_read_only_when_named(database, staged, tmp_path):
    await _fill(database)
    assert await _transfer(database).dump("os", tmp_path / "data", ("map",)) == MapCounts(4, 0)
    assert not (tmp_path / "data/questions").exists()
    # the passages only a question cites stay behind
    text = (tmp_path / "data/map/evidence.jsonl").read_text()
    assert _handle(1) in text and _handle(6) not in text
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", ("map",), "default"
    )
    assert loaded == MapCounts(4, 0)
    assert await _transfer(staged).counts("os") == MapCounts(4, 0)


def _evidence(n, **changes):
    return {
        "handle": _handle(n),
        "source": "course",
        "relative_path": "a.pdf",
        "sha256": SHA,
        "page": 1,
        "heading_path": None,
        "text": "secret passage",
        "profile": "topic-gate-1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "confirmation": None,
    } | changes


def _topic_line(id, parent=None, n=1, **changes):
    return {
        "id": id,
        "parent_id": parent,
        "position": id,
        "title": f"secret title {id}",
        "summary": "secret summary",
        "evidence": [{"handle": _handle(n), "score": 2.5}],
    } | changes


def _question(id, topic=1, n=2, **changes):
    return {
        "id": id,
        "topic_id": topic,
        "kind": "single",
        "stem": f"secret stem {id}",
        "code": None,
        "reference_answer": None,
        "created_at": "2026-01-01T00:00:00+00:00",
        "options": [{"text": "yes", "correct": True}, {"text": "no", "correct": False}],
        "evidence": [_handle(n)],
    } | changes


def _good():
    return {
        "map/topics": [{"highest_id": 9}, _topic_line(1)],
        "map/evidence": [_evidence(1)],
        "questions/questions": [{"highest_id": 9}, _question(1)],
        "questions/evidence": [_evidence(2)],
    }


def _write(folder, lines):
    for name, rows in lines.items():
        path = folder / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            b"".join((r if isinstance(r, bytes) else json.dumps(r).encode()) + b"\n" for r in rows)
        )


def _set(name, index, **changes):
    def mutate(d):
        d[name][index] = d[name][index] | changes

    return mutate


def _topic_(**changes):
    return _set("map/topics", 1, **changes)


def _question_(**changes):
    return _set("questions/questions", 1, **changes)


def _evidence_(**changes):
    return _set("map/evidence", 0, **changes)


def _add(name, *rows):
    return lambda d: d[name].extend(rows)


def _line(name, raw):
    return lambda d: d[name].__setitem__(-1, raw)


def _drop(name, key):
    return lambda d: d[name][-1].pop(key)


def _cites(*numbers):
    return [{"handle": _handle(n), "score": 1.0} for n in numbers]


def _six(d):
    d["map/topics"][1]["evidence"] = _cites(1, 3, 4, 5, 6, 7)
    d["map/evidence"] += [_evidence(n) for n in range(3, 8)]


def _six_on_a_question(d):
    d["questions/questions"][1]["evidence"] = [_handle(n) for n in (2, 3, 4, 5, 6, 7)]
    d["questions/evidence"] += [_evidence(n) for n in range(3, 8)]


def _confirmation(**changes):
    value = {"sha256": SHA2, "page": None, "handle": _handle(50)} | changes
    return _evidence_(confirmation={k: v for k, v in value.items() if v is not ...})


FAULTS = {
    "not an object": _line("map/evidence", b"[1]"),
    "not json": _line("map/evidence", b"{secret"),
    "not utf-8": _line("map/evidence", b'{"a": "\xff"}'),
    "a blank line": _add("map/evidence", b""),
    "nested too deep": _line("map/evidence", b"[" * 100_000 + b"]" * 100_000),
    "unknown key": _evidence_(secret_key=1),
    "missing key": _drop("map/evidence", "page"),
    "no header": lambda d: d["map/topics"].pop(0),
    "wrong type": _topic_(position="secret"),
    "a bool for a number": _topic_(id=True),
    "a line over 4 MiB": _evidence_(heading_path="x" * 4 * 2**20),
    "151 topics": lambda d: (
        _set("map/topics", 0, highest_id=500)(d),
        _add("map/topics", *(_topic_line(i) for i in range(2, 152)))(d),
    ),
    "a third level": _add("map/topics", _topic_line(2, 1), _topic_line(3, 2)),
    "a parent that does not exist": _topic_(parent_id=7),
    "a parent cycle": _add("map/topics", _topic_line(2, 3), _topic_line(3, 2)),
    "its own parent": _topic_(parent_id=1),
    "a long title": _topic_(title="x" * 201),
    "a long summary": _topic_(summary="x" * 501),
    "a lone surrogate": _topic_(title="\ud800"),
    "a topic with no evidence": _topic_(evidence=[]),
    "a topic with six": _six,
    "a topic citing one twice": _topic_(evidence=_cites(1, 1)),
    "an infinite score": _topic_(evidence=[{"handle": _handle(1), "score": math.inf}]),
    "a score that is no number": _topic_(evidence=[{"handle": _handle(1), "score": math.nan}]),
    "a huge score": _topic_(evidence=[{"handle": _handle(1), "score": 10**400}]),
    "kind code": _question_(kind="code"),
    "unknown kind": _question_(kind="secret kind"),
    "two keys": _question_(
        options=[{"text": "y", "correct": True}, {"text": "n", "correct": True}]
    ),
    "a long stem": _question_(stem="x" * 501),
    "two same options": _question_(
        options=[{"text": "secret", "correct": True}, {"text": "Secret", "correct": False}]
    ),
    "a question with no evidence": _question_(evidence=[]),
    "a question with six": _six_on_a_question,
    "a question on a parent": _add("map/topics", _topic_line(2, 1)),
    "a question on no topic": _question_(topic_id=8),
    "201 questions": lambda d: (
        _set("questions/questions", 0, highest_id=500)(d),
        _add("questions/questions", *(_question(i) for i in range(2, 202)))(d),
    ),
    "two same stems": _add("questions/questions", _question(2, stem="SECRET STEM 1")),
    "an invalid source": _evidence_(source="../secret"),
    "a path with dots": _evidence_(relative_path="secret/../a.pdf"),
    "an absolute path": _evidence_(relative_path="/secret"),
    "a path with a backslash": _evidence_(relative_path="secret\\a.pdf"),
    "a bad sha256": _evidence_(sha256="secret"),
    "empty text": _evidence_(text=""),
    "long text": _evidence_(text="x" * 100_001),
    "a long heading": _evidence_(heading_path="x" * 1001),
    "a bad handle": _evidence_(handle="secret"),
    "a page of 0": _evidence_(page=0),
    "a handle twice": _add("map/evidence", _evidence(1)),
    "a handle in both files": _add("questions/evidence", _evidence(1)),
    "evidence nothing cites": _add("map/evidence", _evidence(77)),
    "a cited handle without evidence": lambda d: d["questions/evidence"].clear(),
    "a confirmation without a handle": _confirmation(handle=...),
    "a confirmation of the same revision": _confirmation(sha256=SHA),
    "a topic id twice": _add("map/topics", _topic_line(1)),
    "a question id twice": _add("questions/questions", _question(1, stem="other")),
    "an id below 1": _topic_(id=0),
    "an id too large": _question_(id=2**31),
    "a highest id below 0": _set("map/topics", 0, highest_id=-1),
    "a highest id too large": _set("questions/questions", 0, highest_id=2**31),
    "a highest id below a topic": _set("map/topics", 0, highest_id=0),
    "a highest id below a question": _set("questions/questions", 0, highest_id=0),
}

# What each refusal must say, so none passes for another's reason.
CAUSES = {
    "not an object": "should be an object",
    "not json": "not JSON",
    "not utf-8": "not JSON",
    "a blank line": "not JSON",
    "nested too deep": "not JSON",
    "unknown key": "line 1: Extra inputs are not permitted",
    "missing key": "page: Field required",
    "no header": "highest_id: Field required",
    "wrong type": "position: Input should be a valid integer",
    "a bool for a number": "id: Input should be a valid integer",
    "a line over 4 MiB": "over 4 MiB",
    "151 topics": "more than 150 topics",
    "a third level": "cannot have subtopics",
    "a parent that does not exist": "parent 7 is not a topic",
    "a parent cycle": "cannot have subtopics",
    "its own parent": "cannot have subtopics",
    "a long title": "the title is 201",
    "a long summary": "the summary is 501",
    "a lone surrogate": "not JSON",
    "a topic with no evidence": "a topic cites 1 to 5",
    "a topic with six": "a topic cites 1 to 5",
    "a topic citing one twice": "a topic cites 1 to 5",
    "an infinite score": "finite number",
    "a score that is no number": "finite number",
    "a huge score": "score: Input should be a valid number",
    "kind code": "aren't supported",
    "unknown kind": "unknown question kind",
    "two keys": "exactly one correct option",
    "a long stem": "the stem is 501",
    "two same options": "two options are the same",
    "a question with no evidence": "cites 0",
    "a question with six": "cites 6",
    "a question on a parent": "topic 1 is not a topic without subtopics",
    "a question on no topic": "topic 8 is not a topic without subtopics",
    "201 questions": "the most it can",
    "two same stems": "already has this question",
    "an invalid source": "source: String should match",
    "a path with dots": "not a relative path",
    "an absolute path": "not a relative path",
    "a path with a backslash": "not a relative path",
    "a bad sha256": "sha256: String should match",
    "empty text": "text: String should have at least 1",
    "long text": "text: String should have at most 100000",
    "a long heading": "heading_path: String should have at most 1000 characters",
    "a bad handle": "handle: String should match",
    "a page of 0": "page: Input should be greater than or equal to 1",
    "a handle twice": "listed twice",
    "a handle in both files": "listed twice",
    "evidence nothing cites": "nothing cites",
    "a cited handle without evidence": "no evidence line holds",
    "a confirmation without a handle": "confirmation.handle: Field required",
    "a confirmation of the same revision": "other than the passage's own",
    "a topic id twice": "id 1 is used twice",
    "a question id twice": "id 1 is used twice",
    "an id below 1": "id: Input should be greater than or equal to 1",
    "an id too large": "id: Input should be less than or equal to 2147483647",
    "a highest id below 0": "highest_id: Input should be greater",
    "a highest id too large": "highest_id: Input should be less",
    "a highest id below a topic": "above the highest id",
    "a highest id below a question": "above the highest id",
}


async def test_the_hand_built_data_is_sound(staged, tmp_path):
    """Every fault below is one change to this."""
    _write(tmp_path / "data", _good())
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
    )
    assert loaded == MapCounts(1, 1)


@pytest.mark.parametrize("fault", FAULTS)
async def test_a_fault_refuses_the_whole_load(staged, tmp_path, fault):
    data = _good()
    FAULTS[fault](data)
    _write(tmp_path / "data", data)
    with pytest.raises(InvalidMapData) as refused:
        await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
    message = str(refused.value)
    assert ".jsonl, line " in message
    assert CAUSES[fault] in message
    assert "secret" not in message.lower()
    with sqlite3.connect(staged._path("os")) as conn:
        for table in ("topics", "questions", "evidence"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


# Where one object of each kind stands in the sound data: file, line index, and the way inside it.
KINDS = {
    "the map's header": ("map/topics", 0, ()),
    "a topic": ("map/topics", 1, ()),
    "a topic's citation": ("map/topics", 1, ("evidence", 0)),
    "the bank's header": ("questions/questions", 0, ()),
    "a question": ("questions/questions", 1, ()),
    "an option": ("questions/questions", 1, ("options", 0)),
    "evidence": ("map/evidence", 0, ()),
    "a confirmation": ("map/evidence", 0, ("confirmation",)),
}


@pytest.mark.parametrize("fault", ["missing", "unknown", "wrong type"])
@pytest.mark.parametrize("kind", KINDS)
async def test_every_field_of_every_kind_of_line_is_checked(staged, tmp_path, kind, fault):
    name, index, way = KINDS[kind]

    def spoiled(field):
        data = _good()
        _confirmation()(data)
        found = data[name][index]
        for step in way:
            found = found[step]
        if fault == "missing":
            del found[field]
        else:
            found[field] = {"secret": 1}
        return data

    data = _good()
    _confirmation()(data)
    row = data[name][index]
    for step in way:
        row = row[step]
    fields = ["secret_field"] if fault == "unknown" else list(row)
    for field in fields:
        _write(tmp_path / "data", spoiled(field))
        with pytest.raises(InvalidMapData) as refused:
            await _transfer(staged).load(
                tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
            )
        message = str(refused.value)
        assert message.startswith(f"{name}.jsonl, line {index + 1}: "), message
        assert "secret" not in message.lower()
        assert fault == "unknown" or field in message


async def test_a_heading_of_1000_characters_loads(staged, tmp_path):
    data = _good()
    _evidence_(heading_path="x" * 1000)(data)
    _write(tmp_path / "data", data)
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
    )
    assert loaded == MapCounts(1, 1)


@pytest.mark.parametrize(
    ("shape", "field"),
    [
        (transfer._Topic, "evidence"),
        (transfer._Question, "options"),
        (transfer._Question, "evidence"),
    ],
)
def test_a_list_of_wrong_items_stops_at_the_first(shape, field):
    """Every error is kept in memory: a million of them take over 1 GB."""
    with pytest.raises(ValidationError) as refused:
        shape.model_validate_json(json.dumps({field: [1] * 1000}))
    assert len([e for e in refused.value.errors() if e["loc"][0] == field]) == 1


def test_a_line_of_unknown_fields_is_one_error():
    """pydantic keeps one error for each unknown field: hundreds of MB for one line."""
    unknown = {f"secret_{n}": 1 for n in range(1000)}
    for model, line, field in (
        (transfer._Header, unknown, None),
        (transfer._Topic, {"evidence": [unknown]}, "evidence"),
    ):
        with pytest.raises(ValidationError) as refused:
            model.model_validate_json(json.dumps(line))
        errors = refused.value.errors()
        assert [e["type"] for e in errors].count("extra_forbidden") == 1
        assert len([e for e in errors if field is None or e["loc"][0] == field]) <= 3
        assert "secret" not in transfer._fault(refused.value)
        assert "<" not in transfer._fault(refused.value)


@pytest.mark.parametrize(
    ("model", "line", "cause"),
    [
        (transfer._Header, {"secret": 1}, "highest_id: Field required"),
        (transfer._Question, _question(1) | {"stem": ..., "secret": 1}, "stem: Field required"),
        (transfer._Topic, _topic_line(1) | {"title": 1, "secret": 1}, "title: Input should be"),
        (transfer._Evidence, _evidence(1) | {"handle": ..., "secret": 1}, "handle: Field required"),
    ],
    ids=["header", "question", "topic", "evidence"],
)
def test_an_unknown_field_does_not_hide_the_faulty_one(model, line, cause):
    line = {k: v for k, v in line.items() if v is not ...}
    sent = dict(line)
    with pytest.raises(ValidationError) as refused:
        model.model_validate(line)
    assert transfer._fault(refused.value).startswith(cause)
    assert line == sent


async def test_the_refusal_names_the_file_and_line(staged, tmp_path):
    data = _good()
    _add("map/topics", _topic_line(2, title="x" * 201))(data)
    _write(tmp_path / "data", data)
    with pytest.raises(InvalidMapData, match=r"map/topics\.jsonl, line 3: the title is 201"):
        await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")


async def test_a_load_does_not_keep_the_lines_it_has_read(staged, tmp_path):
    """Padding costs a bundle nearly nothing zipped; kept, it would cost its full size in memory."""
    rows = 20
    padding = b" " * 2**20

    def padded(row):
        return json.dumps(row).encode()[:-1] + padding + b"}"

    _write(
        tmp_path / "data",
        {
            "map/topics": [{"highest_id": rows}]
            + [padded(_topic_line(n, n=n)) for n in range(1, rows + 1)],
            "map/evidence": [_evidence(n) for n in range(1, rows + 1)],
            "questions/questions": [{"highest_id": rows}]
            + [padded(_question(n, topic=n, n=rows + n)) for n in range(1, rows + 1)],
            "questions/evidence": [_evidence(n) for n in range(rows + 1, 2 * rows + 1)],
        },
    )
    tracemalloc.start()
    try:
        loaded = await _transfer(staged).load(
            tmp_path / "staged", "os", tmp_path / "data", BOTH, "default"
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert loaded == MapCounts(rows, rows)
    assert peak < 10 * 2**20  # the 40 padded lines are 40 MiB


async def test_a_child_may_have_a_lower_id_than_its_parent(staged, tmp_path):
    data = _good()
    data["map/topics"] = [{"highest_id": 9}, _topic_line(1, 2), _topic_line(2)]
    data["questions/questions"][1]["topic_id"] = 1
    _write(tmp_path / "data", data)
    await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
    (big,) = await PresentMaps(staged).read("os")
    assert (big.id, [t.id for t in big.subtopics]) == (2, [1])


async def test_evidence_for_an_unlisted_file_loads_and_reads_as_removed(database, staged, tmp_path):
    data = _good()
    data["map/topics"][1]["evidence"] = _cites(1, 3)
    data["map/evidence"].append(_evidence(3, relative_path="gone.pdf"))
    _write(tmp_path / "data", data)
    await _move_materials(database, staged)
    transfer = _transfer(staged)
    await transfer.load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
    (topic,) = await PresentMaps(staged).read("os")
    assert [s.state for s in topic.sources] == ["current", "removed"]


async def test_a_subject_without_a_bank_counts_nothing(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    assert await _transfer(database).counts("os") == MapCounts(0, 0)
    assert not database.exists("os")


async def test_the_counts_are_those_of_a_dump(database, tmp_path):
    await _fill(database)
    counts = await _transfer(database).counts("os")
    assert counts == await _transfer(database).dump("os", tmp_path / "data", BOTH)
    assert counts.topics and counts.questions == 3


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"relative_path": "old\\b.pdf"}, r"course/old\\b\.pdf"),
        ({"heading_path": "x" * 1001}, r"heading .* course/b\.pdf"),
    ],
)
async def test_evidence_a_load_would_refuse_is_not_dumped(database, tmp_path, change, named):
    """Old evidence can cite a file no bundle lists, so only this check sees its name."""
    await _fill(database)
    with database.engine("os").begin() as conn:
        conn.execute(
            update(evidence_table).where(evidence_table.c.relative_path == "b.pdf").values(**change)
        )
    with pytest.raises(UnexportableEvidence, match=named):
        await _transfer(database).dump("os", tmp_path / "data", BOTH)


# A citation's mark: the revision at which its text wasn't found

MARKS = "SELECT evidence_id, sha256 FROM evidence_marks"


def _lines(folder, part="map"):
    """The part's evidence lines by key."""
    path = folder / f"{part}/evidence.jsonl"
    return {line["handle"]: line for line in map(json.loads, path.read_text().splitlines())}


def _sql(database, statement):
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql(statement)


def _store_mark(database, n, sha256):
    _sql(
        database,
        f"INSERT INTO evidence_marks SELECT id, '{sha256}' FROM evidence"
        f" WHERE handle = '{_handle(n)}'",
    )


def _empty_confirmation(database, n):
    _sql(
        database,
        "INSERT INTO evidence_confirmations SELECT id, '', NULL FROM evidence"
        f" WHERE handle = '{_handle(n)}'",
    )


def _tables(database):
    with database.engine("os").connect() as conn:
        names = conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'").all()
        return {n: conn.exec_driver_sql(f"SELECT * FROM {n}").all() for (n,) in names}


@pytest.mark.parametrize("marks", [None, {}])
async def test_a_dump_without_marks_has_the_same_bytes(database, tmp_path, marks):
    _write(tmp_path / "data", _good())
    await _transfer(database).load(tmp_path / "home", "os", tmp_path / "data", BOTH, "default")
    _sql(database, "UPDATE evidence SET handle = printf('%016x', id)")
    await _transfer(database).dump("os", tmp_path / "again", BOTH, marks)

    for part, key in (("map", 1), ("questions", 2)):
        line = (
            '{"confirmation": null, "created_at": "2026-01-01T00:00:00+00:00", '
            f'"handle": "{_handle(key)}", "heading_path": null, "page": 1, '
            '"profile": "topic-gate-1", "relative_path": "a.pdf", '
            f'"sha256": "{SHA}", "source": "course", "text": "secret passage"}}\n'
        )
        assert (tmp_path / f"again/{part}/evidence.jsonl").read_text() == line


async def test_a_given_mark_is_written_and_the_course_keeps_its_rows(database, tmp_path):
    await _fill(database)
    before = _tables(database)
    marks = {_handle(1): SHA, _handle(99): SHA}  # a key no row has is ignored
    await _transfer(database).dump("os", tmp_path / "data", BOTH, marks)

    lines = _lines(tmp_path / "data")
    assert lines[_handle(1)]["not_found_at"] == SHA
    assert [k for k, line in lines.items() if "not_found_at" in line] == [_handle(1)]
    assert _tables(database) == before


@pytest.mark.parametrize("revision", [SHA2, SHA3])
async def test_a_mark_drops_only_the_confirmation_at_its_revision(database, tmp_path, revision):
    await _fill(database)
    with database.engine("os").begin() as conn:
        change_material(conn, "b.pdf", sha256=SHA2)
    await confirm(database, {_handle(4): (9, None)})
    await _transfer(database).dump("os", tmp_path / "data", BOTH, {_handle(4): revision})

    line = _lines(tmp_path / "data")[_handle(4)]
    assert line["not_found_at"] == revision
    kept = {"sha256": SHA2, "page": 9, "handle": None}
    assert line["confirmation"] == (None if revision == SHA2 else kept)


async def test_a_stored_mark_travels_in_a_bundle_and_not_in_a_backup(database, tmp_path):
    await _fill(database)
    _store_mark(database, 1, SHA3)
    for name, marks, written in (
        ("empty", {}, SHA3),
        ("other", {_handle(2): SHA}, SHA3),
        ("looked", {_handle(1): SHA2}, SHA2),
        ("backup", None, None),
    ):
        await _transfer(database).dump("os", tmp_path / name, BOTH, marks)
        assert _lines(tmp_path / name)[_handle(1)].get("not_found_at") == written, name


@pytest.mark.parametrize(
    ("change", "written"),
    [
        ({}, SHA),
        ({"sha256": SHA2}, SHA2),  # the file's present revision, not the citation's own
        ({"available": False}, None),
        ({"status": "failed"}, None),
        ("no outcome", None),
        ("edited, not indexed again", None),
    ],
)
async def test_an_empty_confirmation_becomes_a_mark_in_a_bundle(
    database, tmp_path, change, written
):
    await _fill(database)
    _empty_confirmation(database, 1)
    if change == "no outcome":
        _sql(database, "DELETE FROM index_outcomes")
    elif change == "edited, not indexed again":
        _sql(database, f"UPDATE materials SET sha256 = '{SHA2}'")
    elif change:
        with database.engine("os").begin() as conn:
            change_material(conn, "a.pdf", **change)

    await _transfer(database).dump("os", tmp_path / "data", BOTH, {})
    line = _lines(tmp_path / "data")[_handle(1)]
    assert line.get("not_found_at") == written
    assert line["confirmation"] is None

    await _transfer(database).dump("os", tmp_path / "backup", BOTH)
    assert "not_found_at" not in _lines(tmp_path / "backup")[_handle(1)]
    with database.engine("os").connect() as conn:
        kept = conn.exec_driver_sql("SELECT sha256 FROM evidence_confirmations").all()
    assert [tuple(row) for row in kept] == [("",)]


async def test_an_empty_confirmation_goes_before_a_stored_mark(database, tmp_path):
    await _fill(database)
    _empty_confirmation(database, 1)
    _store_mark(database, 1, SHA3)
    await _transfer(database).dump("os", tmp_path / "data", BOTH, {})
    assert _lines(tmp_path / "data")[_handle(1)]["not_found_at"] == SHA


async def test_a_loaded_mark_makes_the_citation_changed(database, staged, tmp_path):
    data = _good()
    data["map/evidence"][0]["not_found_at"] = SHA
    _write(tmp_path / "data", data)
    await _move_materials(database, staged)
    transfer = _transfer(staged)
    await transfer.load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")

    (topic,) = await PresentMaps(staged).read("os")
    assert [s.state for s in topic.sources] == ["changed"]
    with staged.engine("os").connect() as conn:
        assert [r.sha256 for r in conn.exec_driver_sql(MARKS)] == [SHA]


@pytest.mark.parametrize(
    ("changes", "cause"),
    [
        (
            {"not_found_at": SHA2, "confirmation": {"sha256": SHA2, "page": 1, "handle": None}},
            "a confirmation names the revision at which the text was not found",
        ),
        ({"not_found_at": "secret revision"}, "not_found_at"),
        ({"not_found_at": ""}, "not_found_at"),
    ],
)
async def test_a_mark_that_contradicts_a_confirmation_is_refused(staged, tmp_path, changes, cause):
    data = _good()
    data["map/evidence"][0] |= changes
    _write(tmp_path / "data", data)
    with pytest.raises(InvalidMapData, match=cause) as refused:
        await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, "default")
    assert "secret" not in str(refused.value)


# What an export counts


async def test_only_written_marks_are_counted(database, tmp_path):
    await _fill(database)
    marks = {_handle(2): SHA, _handle(6): SHA}  # a topic cites 2, only a question cites 6
    parts = ("index", "map")

    async def marked(name):
        return (await _transfer(database).dump("os", tmp_path / name, parts, marks)).marked

    assert await marked("one") == 1
    _empty_confirmation(database, 3)
    _store_mark(database, 4, SHA)  # came with an earlier bundle, and still holds
    _store_mark(database, 2, SHA)  # looked up too: one citation, counted once
    assert await marked("two") == 3
    assert (await _transfer(database).dump("os", tmp_path / "backup", parts)).marked == 0


@pytest.mark.parametrize(
    ("case", "counted"),
    [
        ("holds", 1),
        ("of another revision", 0),
        ("confirmed again", 0),
        ("its file could not be read", 0),
    ],
)
async def test_a_stored_mark_is_counted_only_while_it_holds(database, tmp_path, case, counted):
    await _fill(database)
    if case == "confirmed again":
        _sql(
            database,
            f"INSERT INTO evidence_confirmations SELECT id, '{SHA}', 9 FROM evidence"
            f" WHERE handle = '{_handle(4)}'",
        )
    _store_mark(database, 4, SHA3 if case == "of another revision" else SHA)
    if case == "its file could not be read":
        with database.engine("os").begin() as conn:
            change_material(conn, "b.pdf", status="failed")

    counts = await _transfer(database).dump("os", tmp_path / "data", BOTH, {})
    assert counts.marked == counted


@pytest.mark.parametrize(
    ("case", "unread"),
    [
        ("failed", 3),  # 3 and 4 of topics, 7 of a question
        ("current through a confirmation", 1),
        ("already changed", 2),
        ("waiting", 0),
        ("not found by the scan", 0),
        ("failed in another index", 0),
    ],
)
async def test_citations_from_files_that_could_not_be_read_are_counted_apart(
    database, tmp_path, case, unread
):
    await _fill(database)
    if case == "current through a confirmation":
        with database.engine("os").begin() as conn:
            change_material(conn, "b.pdf", sha256=SHA2)
        await confirm(database, {_handle(4): (9, None)})
    if case == "already changed":
        _store_mark(database, 4, SHA)
    with database.engine("os").begin() as conn:
        if case == "waiting":
            conn.exec_driver_sql("DELETE FROM index_outcomes")
        elif case == "not found by the scan":
            change_material(conn, "b.pdf", status="failed")
            change_material(conn, "b.pdf", available=False)
        elif case == "failed in another index":
            insert_outcome(conn, "b.pdf", "by-line", SHA, "failed")
        else:
            change_material(conn, "b.pdf", status="failed")

    counts = await _transfer(database).dump("os", tmp_path / "data", BOTH, {})
    assert (counts.unread, counts.marked) == (unread, 0)
