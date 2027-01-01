"""The test history as a data file, and back.

`progress/tests.jsonl` starts with the highest test and answer ids ever given, then holds one
test a line, in id order, with its answers. Loading reads a stranger's file: one fault refuses
everything, and no message quotes text from a line."""

import asyncio
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import AfterValidator, Field
from pydantic_core import PydanticCustomError

from groundly_server.infra.data_lines import (
    FailFastList,
    Line,
    LineFault,
    Strict,
    read_lines,
    write_lines,
)
from groundly_server.modules.practice.domain import (
    MAX_ANSWERS,
    MAX_ID,
    MAX_OPTIONS,
    MAX_TEXT,
    MAX_TOKEN,
)
from groundly_server.modules.practice.ports import HistoryStore

FILE = "progress/tests.jsonl"
MAX_TESTS = 100_000
MAX_HIGHEST = 2**62  # half of what SQLite can count to, so new ids always have room
_MAX_TIME = 100

_T = TypeVar("_T")


class InvalidHistory(LineFault):
    pass


def _iso(value: str) -> str:
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise PydanticCustomError("time", "is not an ISO-8601 time") from None
    return value


_Highest = Annotated[int, Field(ge=0, le=MAX_HIGHEST)]
_Id = Annotated[int, Field(ge=1, le=MAX_ID)]
_Time = Annotated[str, Field(max_length=_MAX_TIME), AfterValidator(_iso)]
_Text = Annotated[str, Field(max_length=MAX_TEXT)]
_Positions = FailFastList[Annotated[int, Field(ge=0, lt=MAX_OPTIONS)]]


class _Header(Strict):
    highest_attempt: _Highest
    highest_answer: _Highest


class _Answer(Strict):
    id: _Id
    position: int
    question_id: _Id
    topic_id: _Id
    kind: Literal["single", "multiple", "open"]
    response: _Text | _Positions
    correct: bool | None
    comment: _Text | None
    reviewed_at: _Time | None


class _Test(Strict):
    id: _Id
    token: str = Field(min_length=1, max_length=MAX_TOKEN)
    submitted_at: _Time
    scope_topic_id: _Id | None
    drawn: int = Field(ge=1, le=MAX_ANSWERS)
    answers: FailFastList[_Answer] = Field(min_length=1, max_length=MAX_ANSWERS)


def _capped(items: Iterable[_T]) -> Iterator[_T]:
    for number, item in enumerate(items):
        if number >= MAX_TESTS:
            cause = f"the test history holds more than {MAX_TESTS} tests, the most a backup carries"
            raise InvalidHistory(FILE, number + 2, cause)  # the header is line 1
        yield item


def _restorable(tests: Iterable[Mapping[str, Any]], highest_topic: int) -> Iterator[Mapping]:
    for number, test in enumerate(tests):
        if (scope := test["scope_topic_id"]) is not None and scope > highest_topic:
            cause = (
                f"test {test['id']} is on a topic the map never had, so no restore would take it"
            )
            raise InvalidHistory(FILE, number + 2, cause)
        yield test


def _answer_fault(answer: _Answer) -> str | None:
    response = answer.response
    if answer.kind == "open":
        if not isinstance(response, str):
            return "a written answer is text"
        return None
    if not isinstance(response, list) or response != sorted(set(response)):
        return "a choice answer is option positions in order, each once"
    if answer.kind == "single" and len(response) > 1:
        return "a single question takes one option"
    if answer.correct is None:
        return "only a written answer waits for review"
    if answer.comment is not None or answer.reviewed_at is not None:
        return "only a written answer is reviewed"
    return None


def _tests(
    lines: Iterator[Line], header: _Header, highest_question: int, highest_topic: int
) -> Iterator[dict[str, Any]]:
    tests: set[int] = set()
    tokens: set[str] = set()
    answers: set[int] = set()
    for line in _capped(lines):
        test = line.read(_Test)
        if test.id in tests or test.token in tokens:
            raise line.refuse("a test is listed twice")
        if test.id > header.highest_attempt:
            raise line.refuse("a test id is above the highest ever given")
        tests.add(test.id)
        tokens.add(test.token)
        if len(test.answers) > test.drawn:
            raise line.refuse("a test has more answers than were drawn")
        if [a.position for a in test.answers] != list(range(len(test.answers))):
            raise line.refuse("the answers' positions have a gap")
        if test.scope_topic_id is not None and test.scope_topic_id > highest_topic:
            raise line.refuse("the test is on a topic the map never had")
        for answer in test.answers:
            if answer.id in answers:
                raise line.refuse("an answer id is used twice")
            if answer.id > header.highest_answer:
                raise line.refuse("an answer id is above the highest ever given")
            answers.add(answer.id)
            if answer.question_id > highest_question or answer.topic_id > highest_topic:
                raise line.refuse("an answer is on a question or topic the bank never had")
            if fault := _answer_fault(answer):
                raise line.refuse(fault)
        yield test.model_dump()


def _load_lines(folder: Path) -> tuple[_Header, Iterator[Line]]:
    lines = read_lines(folder, FILE, InvalidHistory)
    if (first := next(lines, None)) is None:
        raise InvalidHistory(FILE, 1, "the file has no header")
    return first.read(_Header), lines


class HistoryTransfer:
    def __init__(self, store: HistoryStore) -> None:
        self._store = store

    async def dump(self, subject: str, folder: Path, highest_topic: int) -> int:
        """The number of tests written."""

        def write(
            highest_attempt: int, highest_answer: int, tests: Iterator[Mapping[str, Any]]
        ) -> int:
            header = {"highest_attempt": highest_attempt, "highest_answer": highest_answer}
            rows = _restorable(_capped(tests), highest_topic)
            return write_lines(folder, FILE, rows, header)

        return await self._store.dump(subject, write)

    async def load(
        self,
        staged_home: Path,
        subject: str,
        folder: Path,
        highest_question: int,
        highest_topic: int,
    ) -> int:
        """The number of tests stored. The highests are the bank's own: an answer may be on a
        question that is gone, never on one the bank never had."""
        header, lines = await asyncio.to_thread(_load_lines, folder)
        tests = _tests(lines, header, highest_question, highest_topic)
        if not header.highest_attempt and not header.highest_answer:
            # Any test would be above these, so this only checks: no database is created.
            return await asyncio.to_thread(lambda: sum(1 for _ in tests))
        return await self._store.at(staged_home).load(
            subject, header.highest_attempt, header.highest_answer, tests
        )

    async def count(self, subject: str) -> int:
        return await self._store.count(subject)
