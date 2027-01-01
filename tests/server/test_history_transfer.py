"""The test history as a data file: what is written reads back equal, and one fault refuses the
whole load."""

import copy
import json

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.infra.progress_db import ProgressDatabase, answers_table, attempts_table
from groundly_server.modules.grounding.domain.questions import _OPTION_COUNTS
from groundly_server.modules.practice import InvalidHistory, Review, transfer
from groundly_server.modules.practice.adapters import SqlAttemptStore, SqlHistoryStore
from groundly_server.modules.practice.domain import MAX_OPTIONS, NewAnswer
from groundly_server.modules.practice.transfer import HistoryTransfer
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry
from sqlalchemy import delete, select

FILE = "progress/tests.jsonl"
SECRET = "SECRETTEXT"


def _database(home):
    FileRegistry(home).write_manifest(Manifest("os", None, "t"))
    return ProgressDatabase(home)


def _history(database):
    return HistoryTransfer(SqlHistoryStore(database))


def _rows(database):
    with database.engine("os").connect() as conn:
        return (
            conn.execute(select(attempts_table).order_by(attempts_table.c.id)).all(),
            conn.execute(select(answers_table).order_by(answers_table.c.id)).all(),
            sorted(conn.exec_driver_sql("SELECT name, seq FROM sqlite_sequence").all()),
        )


def _staged(tmp_path):
    return _database(tmp_path / "staged")


async def _load(tmp_path, highest_question=100, highest_topic=100):
    _staged(tmp_path)  # its manifest
    return await _history(_database(tmp_path / "home")).load(
        tmp_path / "staged", "os", tmp_path / "data", highest_question, highest_topic
    )


def _answer(id=1, position=0, kind="single", response=None, correct=True):
    return {
        "id": id,
        "position": position,
        "question_id": id,
        "topic_id": 2,
        "kind": kind,
        "response": [0] if response is None else response,
        "correct": correct,
        "comment": None,
        "reviewed_at": None,
    }


def _test(id=1, *answers):
    return {
        "id": id,
        "token": f"token-{id}",
        "submitted_at": "2027-01-01T10:00:00+00:00",
        "scope_topic_id": None,
        "drawn": max(len(answers), 1),
        "answers": list(answers) or [_answer(id)],
    }


def _good():
    return [
        {"highest_attempt": 5, "highest_answer": 9},
        _test(1, _answer(1), _answer(2, 1, "open", SECRET, None)),
        _test(3, _answer(4)),
    ]


def _write(folder, lines):
    path = folder / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))


async def test_a_history_comes_back_row_for_row(tmp_path):
    source = _database(tmp_path / "home")
    attempts = SqlAttemptStore(source)
    await attempts.add("os", "gone", None, 5, [NewAnswer(1, 2, "single", (0,), True)])
    await attempts.add(
        "os",
        "kept",
        2,
        4,
        [
            NewAnswer(1, 2, "single", (1,), False),
            NewAnswer(2, 2, "multiple", (0, 2), True),
            NewAnswer(3, 2, "open", "Răspuns", None),  # waiting
            NewAnswer(4, 2, "open", "altul", None),
        ],
    )
    await attempts.add("os", "blank", None, 1, [NewAnswer(3, 2, "open", "", False)])
    await attempts.record("os", [Review(CourseId.of(5, "abcdef01"), True, "bine")])
    with source.engine("os").begin() as conn:
        conn.execute(delete(attempts_table).where(attempts_table.c.token == "gone"))

    assert await _history(source).dump("os", tmp_path / "data", 100) == 2
    staged = _staged(tmp_path)
    loaded = await _history(source).load(tmp_path / "staged", "os", tmp_path / "data", 4, 2)
    await _history(staged).dump("os", tmp_path / "again", 100)

    assert loaded == 2
    assert await _history(staged).count("os") == 2
    assert _rows(staged) == _rows(source)
    assert (tmp_path / "again" / FILE).read_bytes() == (tmp_path / "data" / FILE).read_bytes()


async def test_an_empty_history_creates_no_database(tmp_path):
    database = _database(tmp_path / "home")

    assert await _history(database).dump("os", tmp_path / "data", 100) == 0
    assert await _history(database).count("os") == 0
    assert await _load(tmp_path) == 0

    assert json.loads((tmp_path / "data" / FILE).read_text()) == {
        "highest_attempt": 0,
        "highest_answer": 0,
    }
    assert not database.exists("os")
    assert not _staged(tmp_path).exists("os")


def _set(line, path, value):
    def change(lines):
        target = lines[line]
        for key in path[:-1]:
            target = target[key]
        if value is ...:
            del target[path[-1]]
        else:
            target[path[-1]] = value

    return change


_A = ("answers", 0)
_OPEN = ("answers", 1)

HOSTILE = {
    "no header": (lambda lines: lines.clear(), 1),
    "header of 2**63-1": (_set(0, ("highest_answer",), 2**63 - 1), 1),
    "header below zero": (_set(0, ("highest_attempt",), -1), 1),
    "header unknown key": (_set(0, ("extra",), SECRET), 1),
    "a wrong type": (_set(1, ("id",), "1"), 2),
    "a bool for a number": (_set(1, ("drawn",), True), 2),
    "an unknown key": (_set(1, (SECRET,), 1), 2),
    "an unknown answer key": (_set(1, (*_A, SECRET), 1), 2),
    "a missing key": (_set(1, ("token",), ...), 2),
    "an unknown kind": (_set(1, (*_A, "kind"), SECRET), 2),
    "a test id twice": (_set(2, ("id",), 1), 3),
    "an answer id twice": (_set(2, (*_A, "id"), 1), 3),
    "a token twice": (_set(2, ("token",), "token-1"), 3),
    "an empty token": (_set(1, ("token",), ""), 2),
    "a long token": (_set(1, ("token",), "t" * 101), 2),
    "a test id above the header": (_set(2, ("id",), 6), 3),
    "an answer id above the header": (_set(2, (*_A, "id"), 10), 3),
    "a test id of zero": (_set(1, ("id",), 0), 2),
    "no answers": (_set(1, ("answers",), []), 2),
    "more answers than drawn": (_set(1, ("drawn",), 1), 2),
    "drawn over the limit": (_set(1, ("drawn",), 21), 2),
    "a gap in positions": (_set(1, (*_OPEN, "position"), 2), 2),
    "a scope of zero": (_set(1, ("scope_topic_id",), 0), 2),
    "a scope of 2**63": (_set(1, ("scope_topic_id",), 2**63), 2),
    "a scope above the bank": (_set(1, ("scope_topic_id",), 101), 2),
    "a question above the bank": (_set(1, (*_A, "question_id"), 101), 2),
    "a topic above the bank": (_set(1, (*_A, "topic_id"), 101), 2),
    "a question of zero": (_set(1, (*_A, "question_id"), 0), 2),
    "text for a choice": (_set(1, (*_A, "response"), SECRET), 2),
    "positions for a written answer": (_set(1, (*_OPEN, "response"), [0]), 2),
    "two positions for single": (_set(1, (*_A, "response"), [0, 1]), 2),
    "a position twice": (_set(1, (*_A, "response"), [0, 0]), 2),
    "a negative position": (_set(1, (*_A, "response"), [-1]), 2),
    "a position no question has": (_set(1, (*_A, "response"), [8]), 2),
    "a long written answer": (_set(1, (*_OPEN, "response"), "x" * 4001), 2),
    "a choice not graded": (_set(1, (*_A, "correct"), None), 2),
    "a comment on a choice": (_set(1, (*_A, "comment"), SECRET), 2),
    "a review time on a choice": (_set(1, (*_A, "reviewed_at"), "2027-01-01"), 2),
    "a long comment": (_set(1, (*_OPEN, "comment"), "x" * 4001), 2),
    "not a time": (_set(1, ("submitted_at",), SECRET), 2),
    "not a review time": (_set(1, (*_OPEN, "reviewed_at"), SECRET), 2),
}


@pytest.mark.parametrize("case", HOSTILE)
async def test_a_hostile_history_is_refused(tmp_path, case):
    change, number = HOSTILE[case]
    lines = copy.deepcopy(_good())
    change(lines)
    _write(tmp_path / "data", lines)

    with pytest.raises(InvalidHistory) as refused:
        await _load(tmp_path)

    assert str(refused.value).startswith(f"{FILE}, line {number}: ")
    assert SECRET not in str(refused.value)
    staged = _staged(tmp_path)
    if staged.exists("os"):
        assert _rows(staged)[:2] == ([], [])


async def test_the_good_history_of_the_hostile_cases_loads(tmp_path):
    _write(tmp_path / "data", _good())
    assert await _load(tmp_path) == 2


def test_the_option_limit_is_the_gates():
    assert MAX_OPTIONS == max(high for _, high in _OPTION_COUNTS.values())


async def test_more_tests_than_a_backup_carries_are_refused(tmp_path, monkeypatch):
    source = _database(tmp_path / "home")
    for token in ("a", "b"):
        await SqlAttemptStore(source).add(
            "os", token, None, 1, [NewAnswer(1, 2, "single", (0,), True)]
        )
    _write(tmp_path / "data", _good())
    monkeypatch.setattr(transfer, "MAX_TESTS", 1)
    cause = "the test history holds more than 1 tests, the most a backup carries"

    with pytest.raises(InvalidHistory, match=cause):
        await _load(tmp_path)
    with pytest.raises(InvalidHistory, match=cause):
        await _history(source).dump("os", tmp_path / "dumped", 100)


async def test_a_test_that_lost_a_question_loads(tmp_path):
    test = _test(1, _answer(1), _answer(2, 1)) | {"drawn": 3}
    test["answers"][1]["question_id"] = 99  # no such question is in the bank any more
    _write(tmp_path / "data", [{"highest_attempt": 1, "highest_answer": 2}, test])

    assert await _load(tmp_path) == 1


async def test_ids_go_on_after_a_load(tmp_path):
    _write(tmp_path / "data", _good())
    await _load(tmp_path)
    staged = _staged(tmp_path)

    new = await SqlAttemptStore(staged).add(
        "os", "new", None, 1, [NewAnswer(1, 2, "single", (0,), True)]
    )

    assert new == 6
    assert _rows(staged)[1][-1].id == 10


async def test_no_message_quotes_a_line(tmp_path):
    for line in (f'{{"{SECRET}": ', f'"{SECRET}"', f'{{"highest_attempt": "{SECRET}"}}'):
        path = tmp_path / "data" / FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(line + "\n")
        with pytest.raises(InvalidHistory) as refused:
            await _load(tmp_path)
        assert SECRET not in str(refused.value)
