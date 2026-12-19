"""Practice's use cases: the student's answers, scored and summed on every read."""

from dataclasses import dataclass
from typing import cast

from groundly_contracts.api import (
    AttemptCreated,
    CheckResult,
    DrawnOption,
    DrawnQuestion,
    DrawnTest,
    QuestionKind,
)
from mediary.cqrs import Command, Query, command, query

from groundly_server.modules.grounding import BankQuestion, BankTopic
from groundly_server.modules.practice.domain import (
    BankReplaced,
    Given,
    InvalidTest,
    Item,
    Key,
    NothingLeft,
    QuestionGone,
    Topic,
    check_call,
    check_id,
    draw,
    grade,
)
from groundly_server.modules.practice.ports import (
    Admissions,
    AttemptStore,
    QuestionBank,
    Subjects,
)
from groundly_server.modules.subjects import SubjectName, SubjectNotFound


def _known(subjects: Subjects, raw: str) -> str:
    subject = SubjectName.parse(raw)
    if not subjects.exists(subject):
        raise SubjectNotFound(subject)
    return subject


def _topic(topic: BankTopic) -> Topic:
    return Topic(
        topic.id,
        topic.title,
        tuple(Item(q.id, not q.source_changed) for q in topic.questions),
        tuple(_topic(t) for t in topic.subtopics),
    )


def _key(q: BankQuestion) -> Key:
    return Key(
        q.id,
        q.topic_id,
        q.kind,
        len(q.options),
        frozenset(i for i, o in enumerate(q.options) if o.correct),
    )


@query
@dataclass(frozen=True)
class DrawTest(Query[DrawnTest]):
    subject: str
    topic_id: int | None
    n: int


class DrawTestHandler:
    def __init__(self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore) -> None:
        self._subjects = subjects
        self._bank = bank
        self._attempts = attempts

    async def handle(self, q: DrawTest) -> DrawnTest:
        subject = _known(self._subjects, q.subject)
        if q.topic_id is not None:
            check_id("the topic id", q.topic_id)
        overview = await self._bank.overview(subject)
        history = [a for attempt in await self._attempts.read(subject) for a in attempt.answers]
        ids = draw(tuple(_topic(t) for t in overview.topics), history, q.topic_id, q.n)
        if not ids:
            return DrawnTest(bank=overview.marker, questions=[])
        marker, found = await self._bank.questions(subject, ids)
        if marker != overview.marker:
            raise BankReplaced(subject)
        return DrawnTest(
            bank=marker,
            questions=[
                DrawnQuestion(
                    id=f.id,
                    topic_id=f.topic_id,
                    kind=cast(QuestionKind, f.kind),
                    stem=f.stem,
                    code=f.code,
                    options=[DrawnOption(position=p, text=o.text) for p, o in enumerate(f.options)],
                )
                for i in ids
                if (f := found.get(i)) is not None
            ],
        )


@query
@dataclass(frozen=True)
class CheckAnswer(Query[CheckResult]):
    subject: str
    question_id: int
    bank: str
    selected: tuple[int, ...]


class CheckAnswerHandler:
    def __init__(self, subjects: Subjects, bank: QuestionBank) -> None:
        self._subjects = subjects
        self._bank = bank

    async def handle(self, q: CheckAnswer) -> CheckResult:
        subject = _known(self._subjects, q.subject)
        check_id("the question id", q.question_id)
        marker, found = await self._bank.questions(subject, [q.question_id])
        if marker != q.bank:
            raise BankReplaced(subject)
        question = found.get(q.question_id)
        if question is None:
            raise QuestionGone()
        if question.kind == "open":
            raise InvalidTest(f"question {question.id} is open and has no check")
        key = _key(question)
        graded = grade(key, Given(question.id, q.selected, None))
        return CheckResult(
            correct=bool(graded.correct), key=sorted(key.correct), sources=list(question.sources)
        )


@command
@dataclass(frozen=True)
class SubmitAttempt(Command[AttemptCreated]):
    subject: str
    token: str
    bank: str
    topic_id: int | None
    answers: tuple[Given, ...]


class SubmitAttemptHandler:
    def __init__(
        self,
        subjects: Subjects,
        bank: QuestionBank,
        attempts: AttemptStore,
        admissions: Admissions,
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._attempts = attempts
        self._admissions = admissions

    async def handle(self, cmd: SubmitAttempt) -> AttemptCreated:
        subject = SubjectName.parse(cmd.subject)
        async with self._admissions.admission(subject):
            if not self._subjects.exists(subject):
                raise SubjectNotFound(subject)
            if (known := await self._attempts.find(subject, cmd.token)) is not None:
                return AttemptCreated(id=known)
            marker, _ = await self._bank.questions(subject, [])
            if marker != cmd.bank:
                raise BankReplaced(subject)
            check_call(cmd.token, cmd.topic_id, cmd.answers)
            _, found = await self._bank.questions(subject, [g.question_id for g in cmd.answers])
            graded = [
                grade(_key(found[g.question_id]), g) for g in cmd.answers if g.question_id in found
            ]
            if not graded:
                raise NothingLeft()
            created = await self._attempts.add(
                subject, cmd.token, cmd.topic_id, len(cmd.answers), graded
            )
        return AttemptCreated(id=created)
