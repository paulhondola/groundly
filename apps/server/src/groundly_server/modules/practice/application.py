"""Practice's use cases: the student's answers, scored and summed on every read."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast

from groundly_contracts.api import (
    AnswerResult,
    AnswersToReview,
    AttemptCreated,
    AttemptList,
    AttemptResult,
    AttemptSummary,
    AwaitingAnswer,
    BrokenSubject,
    CheckResult,
    DrawnOption,
    DrawnQuestion,
    DrawnTest,
    QuestionKind,
    ResultOption,
    ReviewsRecorded,
    Score,
    Standing,
    Standings,
    StudyNext,
    SubjectProgress,
    TopicProgress,
)
from groundly_contracts.ids import CourseId
from mediary.cqrs import Command, Query, command, query

from groundly_server.modules.grounding import BankAvailability, BankQuestion, BankTopic
from groundly_server.modules.practice.domain import (
    Answer,
    Attempt,
    BankReplaced,
    Given,
    InvalidTest,
    Item,
    Key,
    Mastery,
    NothingLeft,
    ProgressUnreadable,
    QuestionGone,
    Review,
    ReviewRefused,
    Topic,
    UnknownAttempt,
    UnknownScope,
    answer_state,
    check_call,
    check_id,
    draw,
    grade,
    leaves,
    mastery,
    review_faults,
    score,
    study_next,
)
from groundly_server.modules.practice.ports import (
    Admissions,
    AttemptStore,
    QuestionBank,
    Subjects,
)
from groundly_server.modules.subjects import (
    SubjectName,
    SubjectNotFound,
    broken,
    refuse_other_course,
)


def _require_subject(subjects: Subjects, subject: str) -> None:
    if not subjects.exists(subject):
        raise SubjectNotFound(subject)


@asynccontextmanager
async def _evidence_read(
    subjects: Subjects, bank: QuestionBank, admissions: Admissions, subject: str
) -> AsyncIterator[tuple[str | None, BankAvailability]]:
    """Capture the bank and source identities under admission, probe the linked folders outside
    it, and reacquire it to assemble a fresh snapshot of the same bank."""
    async with admissions.admission(subject):
        _require_subject(subjects, subject)
        marker, _ = await bank.questions(subject, [])
        if marker is None:
            yield marker, {}
            return
        sources = bank.sources(subject)
    while True:
        availability = await bank.availability(sources)
        async with admissions.admission(subject):
            _require_subject(subjects, subject)
            sources = bank.sources(subject)
            if set(sources) == availability.keys():
                yield marker, availability
                return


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
    def __init__(
        self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore, admissions: Admissions
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions
        self._attempts = attempts

    async def handle(self, q: DrawTest) -> DrawnTest:
        subject = SubjectName.parse(q.subject)
        async with self._admissions.admission(subject):
            _require_subject(self._subjects, subject)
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
                        options=[
                            DrawnOption(position=p, text=o.text) for p, o in enumerate(f.options)
                        ],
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
    def __init__(self, subjects: Subjects, bank: QuestionBank, admissions: Admissions) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions

    async def handle(self, q: CheckAnswer) -> CheckResult:
        subject = SubjectName.parse(q.subject)
        check_id("the question id", q.question_id)
        async with _evidence_read(self._subjects, self._bank, self._admissions, subject) as (
            before,
            present,
        ):
            marker, found = await self._bank.questions(subject, [q.question_id], present)
            if marker != q.bank or marker != before:
                raise BankReplaced(subject)
            question = found.get(q.question_id)
            if question is None:
                raise QuestionGone()
            if question.kind == "open":
                raise InvalidTest(f"question {question.id} is open and has no check")
            key = _key(question)
            graded = grade(key, Given(question.id, q.selected, None))
            return CheckResult(
                correct=bool(graded.correct),
                key=sorted(key.correct),
                sources=list(question.sources),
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
            # A removed topic stays allowed; one the map never gave would refuse a restore.
            if cmd.topic_id is not None and cmd.topic_id > await self._bank.highest_topic(subject):
                raise UnknownScope(f"no topic has id {cmd.topic_id} in this subject")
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


def _question_ids(topics: Sequence[Topic]) -> set[int]:
    return {i for t in topics for i in (*(q.id for q in t.questions), *_question_ids(t.subtopics))}


def _counts(topic: Topic) -> tuple[int, int]:
    """(questions, questions left out of tests) of a topic and everything under it."""
    subs = [_counts(t) for t in topic.subtopics]
    return (
        len(topic.questions) + sum(n for n, _ in subs),
        sum(not q.usable for q in topic.questions) + sum(c for _, c in subs),
    )


def _progress(topic: Topic, known: dict[int, Mastery]) -> TopicProgress:
    m = known[topic.id]
    questions, changed = _counts(topic)
    return TopicProgress(
        id=topic.id,
        title=topic.title,
        question_count=questions,
        changed_question_count=changed,
        graded=m.graded,
        recent=m.recent,
        recent_correct=m.recent_correct,
        state=m.state,
        subtopics_mastered=m.subtopics_mastered,
        subtopics=[_progress(t, known) for t in topic.subtopics],
    )


def _flat(topics: Sequence[Topic]) -> list[Topic]:
    return [x for t in topics for x in (t, *_flat(t.subtopics))]


def _summary(attempt: Attempt, topics: Sequence[Topic], present: set[int]) -> AttemptSummary:
    scope = next((t for t in _flat(topics) if t.id == attempt.scope_topic_id), None)
    correct, graded, awaiting = score(attempt.answers, present.__contains__)
    return AttemptSummary(
        id=attempt.id,
        submitted_at=attempt.submitted_at,
        scope_topic_id=attempt.scope_topic_id,
        scope_title=None if scope is None else scope.title,
        score=Score(correct=correct, graded=graded, awaiting=awaiting),
    )


@dataclass(frozen=True)
class CourseProgress:
    """Progress and the marker of the bank it was read from, which tags its topic IDs."""

    marker: str | None
    progress: SubjectProgress


@query
@dataclass(frozen=True)
class GetProgress(Query[CourseProgress]):
    subject: str


class GetProgressHandler:
    def __init__(
        self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore, admissions: Admissions
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions
        self._attempts = attempts

    async def handle(self, q: GetProgress) -> CourseProgress:
        subject = SubjectName.parse(q.subject)
        async with self._admissions.admission(subject):
            _require_subject(self._subjects, subject)
            overview = await self._bank.overview(subject)
            topics = tuple(_topic(t) for t in overview.topics)
            stored = await self._attempts.read(subject)
            history = [a for attempt in stored for a in attempt.answers]
            known = mastery(topics, history)
            progress = SubjectProgress(
                subject=subject,
                awaiting_review=len(_awaiting(history, _question_ids(topics))),
                topics=[_progress(t, known) for t in topics],
                study_next=_next(topics, stored, history, known),
            )
            return CourseProgress(overview.marker, progress)


def _next(
    topics: Sequence[Topic],
    stored: Sequence[Attempt],
    history: Sequence[Answer],
    known: dict[int, Mastery],
) -> StudyNext | None:
    if (topic := study_next(topics, history, known)) is None:
        return None
    last = next(  # by stored order, never by the clock
        (
            a.submitted_at
            for a in reversed(stored)
            if any(x.topic_id == topic.id for x in a.answers)
        ),
        None,
    )
    return StudyNext(id=topic.id, title=topic.title, last_practised_at=last)


@query
@dataclass(frozen=True)
class GetStandings(Query[Standings]):
    pass


class GetStandingsHandler:
    """Every course's mastery, one after another. It takes no admission, so a course being
    indexed or graded still answers."""

    def __init__(self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore) -> None:
        self._subjects = subjects
        self._bank = bank
        self._attempts = attempts

    async def _standing(self, subject: str) -> Standing:
        overview = await self._bank.overview(subject)
        topics = tuple(_topic(t) for t in overview.topics)
        history = [a for attempt in await self._attempts.read(subject) for a in attempt.answers]
        known = mastery(topics, history)
        own = leaves(topics)
        return Standing(
            subject=subject,
            topics=len(own),
            mastered=sum(known[t.id].state == "mastered" for t in own),
            awaiting_review=len(_awaiting(history, _question_ids(topics))),
            bank=overview.marker,
        )

    def _listed(self) -> tuple[set[str], dict[str, Exception]]:
        """Every course the course list shows, a folder no course can be named after too, and
        why it can't show one."""
        faults = self._subjects.faults()
        return {*self._subjects.names(), *faults}, faults

    async def handle(self, _query: GetStandings) -> Standings:
        names, faults = await asyncio.to_thread(self._listed)
        standings: list[Standing] = []
        unread: list[BrokenSubject] = []
        for name in sorted(names):
            error = faults.get(name)
            if error is None:
                try:
                    standings.append(await self._standing(name))
                    continue
                except Exception as failure:  # noqa: BLE001 - one course never hides the others
                    error = failure
            if isinstance(error, ProgressUnreadable):
                unread.append(BrokenSubject(name=name, error=str(error)))
            elif (fault := broken(name, error)) is not None:
                unread.append(fault)
        # A removed course's reads return empty rather than fail, so ask after every read.
        left, _ = await asyncio.to_thread(self._listed)
        return Standings(
            subjects=[s for s in standings if s.subject in left],
            broken=[b for b in unread if b.name in left],
        )


@query
@dataclass(frozen=True)
class ListAttempts(Query[AttemptList]):
    subject: str


class ListAttemptsHandler:
    def __init__(
        self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore, admissions: Admissions
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions
        self._attempts = attempts

    async def handle(self, q: ListAttempts) -> AttemptList:
        subject = SubjectName.parse(q.subject)
        async with self._admissions.admission(subject):
            _require_subject(self._subjects, subject)
            topics = tuple(_topic(t) for t in (await self._bank.overview(subject)).topics)
            present = _question_ids(topics)
            stored = await self._attempts.read(subject)
            return AttemptList(attempts=[_summary(a, topics, present) for a in reversed(stored)])


@query
@dataclass(frozen=True)
class GetAttempt(Query[AttemptResult]):
    subject: str
    attempt_id: int


def _result(answer: Answer, question: BankQuestion | None) -> AnswerResult:
    choice = answer.kind != "open"
    options = [] if question is None else question.options
    return AnswerResult(
        answer_id=answer.id,
        question_id=answer.question_id,
        topic_id=answer.topic_id,
        kind=cast(QuestionKind, answer.kind),
        state=answer_state(answer, question is not None),
        removed=question is None,
        stem=None if question is None else question.stem,
        code=None if question is None else question.code,
        options=[
            ResultOption(position=p, text=o.text, correct=o.correct) for p, o in enumerate(options)
        ],
        selected=list(answer.response) if choice and not isinstance(answer.response, str) else None,
        text=answer.response if isinstance(answer.response, str) else None,
        reference_answer=None if question is None else question.reference_answer,
        comment=answer.comment,
        sources=[] if question is None else list(question.sources),
    )


class GetAttemptHandler:
    def __init__(
        self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore, admissions: Admissions
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions
        self._attempts = attempts

    async def handle(self, q: GetAttempt) -> AttemptResult:
        subject = SubjectName.parse(q.subject)
        check_id("the attempt id", q.attempt_id)
        async with _evidence_read(self._subjects, self._bank, self._admissions, subject) as (
            before,
            availability,
        ):
            overview = await self._bank.overview(subject)
            if overview.marker != before:
                raise BankReplaced(subject)
            topics = tuple(_topic(t) for t in overview.topics)
            stored = await self._attempts.read(subject)
            attempt = next((a for a in stored if a.id == q.attempt_id), None)
            if attempt is None:
                raise UnknownAttempt(subject)
            # A question the bank's two reads disagree about was removed in between.
            marker, found = await self._bank.questions(
                subject, [a.question_id for a in attempt.answers], availability
            )
            if marker != overview.marker:
                raise BankReplaced(subject)
            present = _question_ids(topics) & found.keys()
            known = mastery(topics, [a for t in stored for a in t.answers])
            touched = {a.topic_id for a in attempt.answers}
            return AttemptResult(
                **_summary(attempt, topics, present).model_dump(),
                drawn=attempt.drawn,
                answers=[
                    _result(a, found.get(a.question_id) if a.question_id in present else None)
                    for a in attempt.answers
                ],
                topics=[_progress(t, known) for t in _flat(topics) if t.id in touched],
            )


REVIEW_BATCH = 20
REVIEW_BUDGET = 39_500  # of the 40,000 characters a reply may hold; the rest is its other fields


def _awaiting(history: Sequence[Answer], present: set[int]) -> list[Answer]:
    return [a for a in history if a.correct is None and a.question_id in present]


async def awaiting_review(subject: str, bank: QuestionBank, attempts: AttemptStore) -> int:
    """How many written answers await review. Takes no admission: its caller holds the
    subject's, which is not reentrant."""
    topics = tuple(_topic(t) for t in (await bank.overview(subject)).topics)
    history = [a for attempt in await attempts.read(subject) for a in attempt.answers]
    return len(_awaiting(history, _question_ids(topics)))


@query
@dataclass(frozen=True)
class GetAnswersToReview(Query[AnswersToReview]):
    subject: str


class GetAnswersToReviewHandler:
    def __init__(
        self, subjects: Subjects, bank: QuestionBank, attempts: AttemptStore, admissions: Admissions
    ) -> None:
        self._subjects = subjects
        self._bank = bank
        self._admissions = admissions
        self._attempts = attempts

    async def handle(self, q: GetAnswersToReview) -> AnswersToReview:
        subject = SubjectName.parse(q.subject)
        async with _evidence_read(self._subjects, self._bank, self._admissions, subject) as (
            before,
            availability,
        ):
            overview = await self._bank.overview(subject)
            if overview.marker != before:
                raise BankReplaced(subject)
            history = [a for attempt in await self._attempts.read(subject) for a in attempt.answers]
            topics = tuple(_topic(t) for t in overview.topics)
            waiting = _awaiting(history, _question_ids(topics))
            found: dict[int, BankQuestion] = {}
            while waiting:
                # Hydrate evidence only for the next batch; counts need only the bank's ids.
                wanted = [a.question_id for a in waiting[:REVIEW_BATCH]]
                marker, found = await self._bank.questions(subject, wanted, availability)
                if marker != overview.marker:
                    raise BankReplaced(subject)
                missing = set(wanted) - found.keys()
                if not missing:
                    break
                # If the two reads disagree, exclude all answers to vanished questions and
                # refill the batch, preserving the order and remaining count.
                waiting = [a for a in waiting if a.question_id not in missing]
            batch = waiting[:REVIEW_BATCH]
            offered: list[AwaitingAnswer] = []
            size = 0
            for a in batch:
                f = found[a.question_id]
                assert marker is not None  # a waiting answer is on a question of the bank
                item = AwaitingAnswer(
                    answer_id=str(CourseId.of(a.id, marker)),
                    question_id=str(CourseId.of(a.question_id, marker)),
                    stem=f.stem,
                    reference_answer=f.reference_answer or "",
                    answer=str(a.response),
                    sources=list(f.sources),
                )
                size += len(item.model_dump_json()) + 1
                if offered and size > REVIEW_BUDGET:
                    break
                offered.append(item)
            return AnswersToReview(
                subject=subject,
                answers=offered,
                remaining=len(waiting) - len(offered),
            )


@command
@dataclass(frozen=True)
class ReviewAnswers(Command[ReviewsRecorded]):
    subject: str
    reviews: tuple[Review, ...]


class ReviewAnswersHandler:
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

    async def handle(self, cmd: ReviewAnswers) -> ReviewsRecorded:
        subject = SubjectName.parse(cmd.subject)
        async with self._admissions.admission(subject):
            if not self._subjects.exists(subject):
                raise SubjectNotFound(subject)
            if not cmd.reviews:
                raise InvalidTest("give at least one review")
            overview = await self._bank.overview(subject)
            refuse_other_course(subject, overview.marker, [r.answer_id for r in cmd.reviews])
            present = _question_ids(tuple(_topic(t) for t in overview.topics))
            history = [a for attempt in await self._attempts.read(subject) for a in attempt.answers]
            if faults := review_faults(cmd.reviews, {a.id: a for a in history}, present):
                raise ReviewRefused(faults)
            await self._attempts.record(subject, cmd.reviews)
            remaining = len(_awaiting(history, present)) - len(cmd.reviews)
        return ReviewsRecorded(ids=[str(r.answer_id) for r in cmd.reviews], remaining=remaining)
