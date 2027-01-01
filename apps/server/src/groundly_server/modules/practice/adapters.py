"""The student's attempts in progress.db, each stored whole or not at all."""

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from typing import Any, TypeVar

from groundly_contracts.ids import CourseId
from sqlalchemy import func, select, update
from sqlalchemy.exc import StatementError

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.progress_db import (
    ProgressDatabase,
    answers_table,
    attempts_table,
    progress_error,
)
from groundly_server.modules.practice.domain import (
    MAX_ID,
    Answer,
    Attempt,
    NewAnswer,
    Review,
    ReviewReason,
    ReviewRefused,
)

_attempts = attempts_table.c
_answers = answers_table.c
T = TypeVar("T")


async def _work(work: Callable[[Callable[[], None]], T]) -> T:
    try:
        return await run_unit_of_work(work)
    except (StatementError, sqlite3.DatabaseError) as error:
        raise progress_error(error) from None


def _response(kind: str, text: str) -> tuple[int, ...] | str:
    value = json.loads(text)
    return value if kind == "open" else tuple(value)


class SqlAttemptStore:
    def __init__(self, database: ProgressDatabase) -> None:
        self._database = database

    async def read(self, subject: str) -> list[Attempt]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject, create=False)

        def work(_check) -> list[Attempt]:
            with engine.connect() as conn:
                conn.exec_driver_sql("BEGIN")
                rows = conn.execute(select(attempts_table).order_by(_attempts.id)).all()
                by_attempt: dict[int, list[Answer]] = {row.id: [] for row in rows}
                for a in conn.execute(select(answers_table).order_by(_answers.position)):
                    by_attempt[a.attempt_id].append(
                        Answer(
                            question_id=a.question_id,
                            topic_id=a.topic_id,
                            kind=a.kind,
                            response=_response(a.kind, a.response),
                            correct=a.correct,
                            id=a.id,
                            comment=a.comment,
                        )
                    )
            return [
                Attempt(r.id, r.submitted_at, r.scope_topic_id, r.drawn, tuple(by_attempt[r.id]))
                for r in rows
            ]

        return await _work(work)

    async def find(self, subject: str, token: str) -> int | None:
        if not self._database.exists(subject):
            return None
        engine = self._database.engine(subject, create=False)

        def work(_check) -> int | None:
            with engine.connect() as conn:
                return conn.scalar(select(_attempts.id).where(_attempts.token == token))

        return await _work(work)

    async def add(
        self,
        subject: str,
        token: str,
        scope_topic_id: int | None,
        drawn: int,
        answers: Sequence[NewAnswer],
    ) -> int:
        engine = self._database.engine(subject)

        def work(check) -> int:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                if known := conn.scalar(select(_attempts.id).where(_attempts.token == token)):
                    return known
                attempt_id = conn.execute(
                    attempts_table.insert()
                    .values(
                        token=token,
                        submitted_at=datetime.now(UTC).isoformat(),
                        scope_topic_id=scope_topic_id,
                        drawn=drawn,
                    )
                    .returning(_attempts.id)
                ).scalar_one()
                for position, a in enumerate(answers):
                    conn.execute(
                        answers_table.insert().values(
                            attempt_id=attempt_id,
                            position=position,
                            question_id=a.question_id,
                            topic_id=a.topic_id,
                            kind=a.kind,
                            response=json.dumps(a.response, ensure_ascii=False),
                            correct=a.correct,
                        )
                    )
                check()
                return attempt_id

        return await _work(work)

    async def record(self, subject: str, reviews: Sequence[Review]) -> None:
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                ids = [r.answer_id for r in reviews]
                rows = {
                    row.id: row
                    for row in conn.execute(
                        select(_answers.id, _answers.kind, _answers.correct).where(
                            _answers.id.in_([i.number for i in ids if 0 < i.number <= MAX_ID])
                        )
                    )
                }
                faults: list[tuple[CourseId, ReviewReason]] = []
                seen: set[CourseId] = set()
                for i in ids:
                    row = rows.get(i.number)
                    reason: ReviewReason | None = None
                    if row is None or row.kind != "open":
                        reason = "unknown_answer_id"
                    elif row.correct is not None:
                        reason = "already_reviewed"
                    elif i in seen:
                        reason = "duplicate_answer_id"
                    if reason and all(f != i for f, _ in faults):
                        faults.append((i, reason))
                    seen.add(i)
                if faults:
                    raise ReviewRefused(faults)
                now = datetime.now(UTC).isoformat()
                for r in reviews:
                    conn.execute(
                        update(answers_table)
                        .where(_answers.id == r.answer_id.number)
                        .values(correct=r.correct, comment=r.comment, reviewed_at=now)
                    )
                check()

        await _work(work)


_TEST = ("id", "token", "submitted_at", "scope_topic_id", "drawn")
_ANSWER = ("position", "question_id", "topic_id", "kind", "correct", "comment", "reviewed_at")


def _stored_tests(conn) -> Iterator[dict[str, Any]]:
    query = (
        select(
            *(_attempts[name] for name in _TEST),
            _answers.id.label("answer_id"),
            _answers.response,
            *(_answers[name] for name in _ANSWER),
        )
        .join_from(attempts_table, answers_table, isouter=True)
        .order_by(_attempts.id, _answers.position)
    )
    for _, rows in groupby(conn.execute(query), key=lambda row: row.id):
        rows = list(rows)
        yield {name: getattr(rows[0], name) for name in _TEST} | {
            "answers": [
                {name: getattr(row, name) for name in _ANSWER}
                | {"id": row.answer_id, "response": json.loads(row.response)}
                for row in rows
                if row.answer_id is not None
            ]
        }


class SqlHistoryStore:
    def __init__(self, database: ProgressDatabase) -> None:
        self._database = database

    def at(self, home: Path) -> "SqlHistoryStore":
        return SqlHistoryStore(ProgressDatabase(home))

    async def dump(
        self, subject: str, write: Callable[[int, int, Iterator[Mapping[str, Any]]], int]
    ) -> int:
        if not self._database.exists(subject):
            return await _work(lambda _check: write(0, 0, iter(())))
        engine = self._database.engine(subject, create=False)

        def work(_check) -> int:
            with engine.connect() as conn:
                conn.exec_driver_sql("BEGIN")
                sequences = "SELECT name, seq FROM sqlite_sequence"
                highest = {name: seq for name, seq in conn.exec_driver_sql(sequences)}
                return write(
                    highest.get("attempts", 0), highest.get("answers", 0), _stored_tests(conn)
                )

        return await _work(work)

    async def load(
        self,
        subject: str,
        highest_attempt: int,
        highest_answer: int,
        tests: Iterable[Mapping[str, Any]],
    ) -> int:
        engine = self._database.engine(subject)

        def work(check) -> int:
            count = 0
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                for test in tests:
                    conn.execute(attempts_table.insert().values({n: test[n] for n in _TEST}))
                    for a in test["answers"]:
                        response = json.dumps(a["response"], ensure_ascii=False)
                        conn.execute(
                            answers_table.insert().values(
                                {**a, "attempt_id": test["id"], "response": response}
                            )
                        )
                    count += 1
                # An id is never given twice, also not one of a test that is gone.
                for table, highest in (("attempts", highest_attempt), ("answers", highest_answer)):
                    conn.exec_driver_sql("DELETE FROM sqlite_sequence WHERE name = ?", (table,))
                    conn.exec_driver_sql(
                        "INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, highest)
                    )
                check()
            return count

        try:
            return await _work(work)
        finally:
            engine.dispose()  # a staged folder is renamed next

    async def count(self, subject: str) -> int:
        if not self._database.exists(subject):
            return 0
        engine = self._database.engine(subject, create=False)

        def work(_check) -> int:
            with engine.connect() as conn:
                return conn.scalar(select(func.count()).select_from(attempts_table)) or 0

        return await _work(work)
