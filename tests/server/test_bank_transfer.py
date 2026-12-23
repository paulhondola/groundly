"""The map and the bank as data files: what is written reads back equal, and one fault refuses the
whole load."""

import dataclasses
import json
import math
import sqlite3
import tracemalloc

import pytest
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_table,
    materials_table,
)
from groundly_server.modules.grounding import (
    Citation,
    InvalidMapData,
    MapCounts,
    UnexportableEvidence,
)
from groundly_server.modules.grounding.adapters import (
    SqlBankStore,
    SqlMapStore,
    SqlQuestionStore,
    SqlTransferStore,
)
from groundly_server.modules.grounding.application import BankTransfer
from groundly_server.modules.grounding.domain import (
    Checked,
    Confirmation,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
    shape,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from sqlalchemy import insert, select, update

SHA, SHA2, SHA3 = "a" * 64, "b" * 64, "c" * 64
BOTH = ("map", "questions")
FILES = {("course", "a.pdf"): SHA, ("course", "b.pdf"): SHA}


def _handle(n):
    return f"{n:016x}"


def _subject(home, *paths):
    FileRegistry(home).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(home)
    with database.engine("os").begin() as conn:
        for path in paths:
            conn.execute(
                insert(materials_table).values(
                    source="course",
                    relative_path=path,
                    sha256=SHA,
                    size=1,
                    mtime_ns=1,
                    status="indexed",
                    available=True,
                    chunks=1,
                    indexed_at="t",
                )
            )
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
    materials = await SqlSubjectStore(database).materials("os")
    copies = [dataclasses.replace(m, id=None) for m in materials]
    await SqlSubjectStore(SubjectDatabase(staged._home)).save("os", copies)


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
    maps, bank = SqlMapStore(database), SqlQuestionStore(database)
    shared = _passage(1)
    await maps.replace(
        "os",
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
    await bank.add("os", a1.id, [_checked("One?", shared, _passage(6), code="  x = 1")])
    await bank.add(
        "os", a2.id, [_checked("Two?", _passage(7, "b.pdf"), kind="multiple", options=three)]
    )
    await bank.add(
        "os",
        b.id,
        [_checked("Three?", _passage(5), kind="open", options=(), reference_answer="So.")],
    )
    return maps, bank


async def _read(database):
    topics = await SqlMapStore(database).read("os")
    ids = [q.id for t in topics for s in (t, *t.subtopics) for q in s.questions]
    _, questions = await SqlBankStore(database).questions("os", ids, include_sources=True)
    return topics, questions


def _bytes(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*.jsonl")}


async def test_a_dump_loads_back_equal(database, staged, tmp_path):
    maps, _ = await _fill(database)
    # b.pdf gets a newer revision, and one of its passages is found again in it
    with database.engine("os").begin() as conn:
        conn.execute(
            update(materials_table)
            .where(materials_table.c.relative_path == "b.pdf")
            .values(sha256=SHA2)
        )
    await maps.confirm("os", [Confirmation(_handle(4), SHA2, 9, _handle(40))])
    counts = await _transfer(database).dump("os", tmp_path / "data", BOTH)
    assert counts == MapCounts(4, 3)

    await _move_materials(database, staged)
    loaded = await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, FILES)
    assert loaded == counts
    assert await _read(staged) == await _read(database)
    await _transfer(staged).dump("os", tmp_path / "again", BOTH)
    assert _bytes(tmp_path / "again") == _bytes(tmp_path / "data")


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
    await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, FILES)

    await _move_materials(database, staged)
    kept = await SqlMapStore(staged).read("os")
    await SqlMapStore(staged).replace(
        "os",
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
    new = (await SqlMapStore(staged).read("os"))[1]
    assert new.id > last_topic
    accepted, _ = await SqlQuestionStore(staged).add("os", new.id, [_checked("N?", _passage(1))])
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
    loaded = await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, {})
    assert loaded == MapCounts(0, 0)
    assert await SqlMapStore(staged).read("os") == []


async def test_a_confirmation_without_a_handle_is_left_out_of_the_dump(database, tmp_path):
    maps, _ = await _fill(database)
    await maps.confirm("os", [Confirmation(_handle(4), SHA2, 9, _handle(40))])
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("UPDATE evidence_confirmations SET handle = NULL")
    await _transfer(database).dump("os", tmp_path / "data", BOTH)
    lines = (tmp_path / "data/map/evidence.jsonl").read_text().splitlines()
    assert lines and all(json.loads(line)["confirmation"] is None for line in lines)


async def test_a_part_is_written_and_read_only_when_named(database, staged, tmp_path):
    await _fill(database)
    assert await _transfer(database).dump("os", tmp_path / "data", ("map",)) == MapCounts(4, 0)
    assert not (tmp_path / "data/questions").exists()
    # the passages only a question cites stay behind
    text = (tmp_path / "data/map/evidence.jsonl").read_text()
    assert _handle(1) in text and _handle(6) not in text
    loaded = await _transfer(staged).load(
        tmp_path / "staged", "os", tmp_path / "data", ("map",), FILES
    )
    assert loaded == MapCounts(4, 0)
    assert await _transfer(staged).question_count("os") == 0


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


# Valid JSON, so the case fails unless the parser really is made to give up on it.
PARSER_GIVES_UP = b'"the parser gives up here"'

FAULTS = {
    "not an object": _line("map/evidence", b"[1]"),
    "not json": _line("map/evidence", b"{secret"),
    "not utf-8": _line("map/evidence", b'{"a": "\xff"}'),
    "a blank line": _add("map/evidence", b""),
    "nested too deep": _line("map/evidence", b"[" * 100_000 + b"]" * 100_000),
    "the parser gives up": _line("map/evidence", PARSER_GIVES_UP),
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
    "a bad handle": _evidence_(handle="secret"),
    "a page of 0": _evidence_(page=0),
    "a handle twice": _add("map/evidence", _evidence(1)),
    "a handle in both files": _add("questions/evidence", _evidence(1)),
    "evidence nothing cites": _add("map/evidence", _evidence(77)),
    "a cited handle without evidence": lambda d: d["questions/evidence"].clear(),
    "a confirmation without a handle": _confirmation(handle=...),
    "a confirmation with a null handle": _confirmation(handle=None),
    "a confirmation with a bad handle": _confirmation(handle="secret"),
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
    "not an object": "must be a JSON object",
    "not json": "not JSON",
    "not utf-8": "not JSON",
    "a blank line": "not JSON",
    # Whether this depth parses depends on the interpreter build and the thread's stack size.
    "nested too deep": ("not JSON", "must be a JSON object"),
    "the parser gives up": "not JSON",
    "unknown key": "unknown key",
    "missing key": "has no 'page'",
    "no header": "unknown key",
    "wrong type": "position: must be a whole number",
    "a bool for a number": "id: must be a whole number",
    "a line over 4 MiB": "over 4 MiB",
    "151 topics": "more than 150 topics",
    "a third level": "cannot have subtopics",
    "a parent that does not exist": "parent 7 is not a topic",
    "a parent cycle": "cannot have subtopics",
    "its own parent": "cannot have subtopics",
    "a long title": "the title is 201",
    "a long summary": "the summary is 501",
    "a lone surrogate": "title: is not valid UTF-8",
    "a topic with no evidence": "a topic cites 1 to 5",
    "a topic with six": "a topic cites 1 to 5",
    "a topic citing one twice": "a topic cites 1 to 5",
    "an infinite score": "finite number",
    "a score that is no number": "finite number",
    "a huge score": "finite number",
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
    "an invalid source": "not a valid source name",
    "a path with dots": "not a relative path",
    "an absolute path": "not a relative path",
    "a path with a backslash": "not a relative path",
    "a bad sha256": "sha256: must be 64",
    "empty text": "text: must be 1 to",
    "long text": "text: must be 1 to",
    "a bad handle": "handle: must be 16",
    "a page of 0": "page: must be a whole number",
    "a handle twice": "listed twice",
    "a handle in both files": "listed twice",
    "evidence nothing cites": "nothing cites",
    "a cited handle without evidence": "no evidence line holds",
    "a confirmation without a handle": "has no 'handle'",
    "a confirmation with a null handle": "handle: must be text",
    "a confirmation with a bad handle": "handle: must be 16",
    "a confirmation of the same revision": "other than the passage's own",
    "a topic id twice": "id 1 is used twice",
    "a question id twice": "id 1 is used twice",
    "an id below 1": "id: must be a whole number",
    "an id too large": "id: must be a whole number",
    "a highest id below 0": "highest_id: must be",
    "a highest id too large": "highest_id: must be",
    "a highest id below a topic": "above the highest id",
    "a highest id below a question": "above the highest id",
}


async def test_the_hand_built_data_is_sound(staged, tmp_path):
    """Every fault below is one change to this."""
    _write(tmp_path / "data", _good())
    loaded = await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, {})
    assert loaded == MapCounts(1, 1)


@pytest.mark.parametrize("fault", FAULTS)
async def test_a_fault_refuses_the_whole_load(staged, tmp_path, monkeypatch, fault):
    data = _good()
    FAULTS[fault](data)
    _write(tmp_path / "data", data)
    parse = json.loads

    def loads(text, *args, **kwargs):
        if text.strip() == PARSER_GIVES_UP.decode():
            raise RecursionError
        return parse(text, *args, **kwargs)

    monkeypatch.setattr(json, "loads", loads)
    with pytest.raises(InvalidMapData) as refused:
        await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, {})
    message = str(refused.value)
    assert ".jsonl, line " in message
    causes = CAUSES[fault]
    assert any(c in message for c in ([causes] if isinstance(causes, str) else causes))
    assert "secret" not in message.lower()
    with sqlite3.connect(staged._path("os")) as conn:
        for table in ("topics", "questions", "evidence"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


async def test_the_refusal_names_the_file_and_line(staged, tmp_path):
    data = _good()
    _add("map/topics", _topic_line(2, title="x" * 201))(data)
    _write(tmp_path / "data", data)
    with pytest.raises(InvalidMapData, match=r"map/topics\.jsonl, line 3: the title is 201"):
        await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, {})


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
            tmp_path / "staged", "os", tmp_path / "data", BOTH, {}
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
    await _transfer(staged).load(tmp_path / "staged", "os", tmp_path / "data", BOTH, {})
    (big,) = await SqlMapStore(staged).read("os")
    assert (big.id, [t.id for t in big.subtopics]) == (2, [1])


async def test_evidence_for_an_unlisted_file_loads_and_reads_as_removed(database, staged, tmp_path):
    data = _good()
    data["map/topics"][1]["evidence"] = _cites(1, 3)
    data["map/evidence"].append(_evidence(3, relative_path="gone.pdf"))
    _write(tmp_path / "data", data)
    await _move_materials(database, staged)
    transfer = _transfer(staged)
    await transfer.load(tmp_path / "staged", "os", tmp_path / "data", BOTH, FILES)
    (topic,) = await SqlMapStore(staged).read("os")
    assert [s.state for s in topic.sources] == ["current", "removed"]
    found = [b async for b in transfer.citations(tmp_path / "staged", "os", FILES)]
    assert [c.handle for batch in found for c in batch] == [_handle(1), _handle(2)]


def _insert_evidence(database, rows):
    with database.engine("os").begin() as conn:
        for n, sha in rows:
            row = _evidence(n, sha256=sha, representation="default", text=f"text {n}")
            del row["confirmation"]
            conn.execute(insert(evidence_table).values(row))
        return dict(conn.execute(select(evidence_table.c.handle, evidence_table.c.id)).all())


async def test_citations_are_the_current_rows_only(staged, tmp_path):
    ids = _insert_evidence(staged, [(1, SHA), (2, SHA2), (3, SHA2)])
    with staged.engine("os").begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO evidence_confirmations VALUES (?, ?, 2, ?)",
            (ids[_handle(3)], SHA, _handle(30)),
        )
    citations = _transfer(staged).citations(tmp_path / "staged", "os", FILES)
    assert [batch async for batch in citations] == [
        [
            Citation(_handle(1), "course", "a.pdf", SHA, "text 1", 1),
            Citation(_handle(30), "course", "a.pdf", SHA, "text 3", 2),
        ]
    ]


async def test_citations_come_in_batches(staged, tmp_path):
    _insert_evidence(staged, [(n, SHA) for n in range(1200)])
    citations = _transfer(staged).citations(tmp_path / "staged", "os", FILES)
    assert [len(batch) async for batch in citations] == [500, 500, 200]


async def test_the_question_count_of_a_subject_without_a_bank_is_zero(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    assert await _transfer(database).question_count("os") == 0
    assert not database.exists("os")


async def test_the_question_count_counts_every_topic(database):
    await _fill(database)
    assert await _transfer(database).question_count("os") == 3


async def test_evidence_a_load_would_refuse_is_not_dumped(database, tmp_path):
    """Old evidence can cite a file no bundle lists, so only this check sees its name."""
    await _fill(database)
    with database.engine("os").begin() as conn:
        conn.execute(
            update(evidence_table)
            .where(evidence_table.c.relative_path == "b.pdf")
            .values(relative_path="old\\b.pdf")
        )
    with pytest.raises(UnexportableEvidence, match=r"course/old\\b\.pdf"):
        await _transfer(database).dump("os", tmp_path / "data", BOTH)
