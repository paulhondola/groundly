"""What a student has answered, stored as they gave it: nothing here is derived."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
from typing import Literal

from groundly_contracts.ids import CourseId

LENGTHS, MAX_ANSWERS, MAX_TEXT = (5, 10, 20), 20, 4_000
WINDOW, MASTERED_AT = 10, 9
MAX_TOKEN = 100
MAX_OPTIONS = 8  # the most options a stored question has
MAX_ID = 2**63 - 1


@dataclass(frozen=True)
class NewAnswer:
    question_id: int
    topic_id: int
    kind: str
    response: tuple[int, ...] | str  # chosen positions in order, or the written text
    correct: bool | None  # None while it awaits review


@dataclass(frozen=True)
class Answer(NewAnswer):
    id: int
    comment: str | None


@dataclass(frozen=True)
class Attempt:
    id: int
    submitted_at: str
    scope_topic_id: int | None  # None for the whole course
    drawn: int
    answers: tuple[Answer, ...]  # in test order


@dataclass(frozen=True)
class Review:
    answer_id: CourseId
    correct: bool
    comment: str


ReviewReason = Literal["unknown_answer_id", "already_reviewed", "duplicate_answer_id"]


class ReviewRefused(ValueError):
    def __init__(self, faults: Sequence[tuple[CourseId, ReviewReason]]) -> None:
        self.faults = tuple(faults)
        super().__init__(
            "reviews refused, none recorded: "
            + ", ".join(f"answer {i} ({reason})" for i, reason in self.faults)
        )


class ProgressUnreadable(RuntimeError):
    def __init__(
        self, name: str = "progress.db", *, reason: str = "is damaged and cannot be read"
    ) -> None:
        super().__init__(f"{name} {reason}")


@dataclass(frozen=True)
class Item:
    id: int
    usable: bool


@dataclass(frozen=True)
class Topic:
    id: int
    title: str
    questions: tuple[Item, ...]
    subtopics: tuple["Topic", ...] = ()


@dataclass(frozen=True)
class Mastery:
    graded: int
    recent: int  # how many of the last 10 exist
    recent_correct: int
    state: Literal["not_started", "in_progress", "mastered"]
    subtopics_mastered: int | None  # None without subtopics


@dataclass(frozen=True)
class Key:
    question_id: int
    topic_id: int
    kind: str
    options: int  # how many; 0 for open
    correct: frozenset[int]


@dataclass(frozen=True)
class Given:
    question_id: int
    selected: tuple[int, ...] | None
    text: str | None


class UnknownScope(LookupError):
    pass


class InvalidTest(ValueError):
    pass


class BankReplaced(RuntimeError):
    code = "bank_replaced"

    def __init__(self, subject: str) -> None:
        super().__init__(
            f"{subject} was removed and added again since this test was drawn — start a new test"
        )


class NothingLeft(RuntimeError):
    code = "nothing_left"

    def __init__(self) -> None:
        super().__init__("every question in this test was removed — start a new test")


class UnknownAttempt(LookupError):
    def __init__(self, subject: str) -> None:
        super().__init__(f"{subject} has no such test")


class QuestionGone(LookupError):
    def __init__(self) -> None:
        super().__init__("this question was removed")


def _leaves(topic: Topic) -> list[Topic]:
    return [leaf for sub in topic.subtopics for leaf in _leaves(sub)] or [topic]


def leaves(topics: Sequence[Topic]) -> list[Topic]:
    """The topics without subtopics, in map order."""
    return [leaf for topic in topics for leaf in _leaves(topic)]


def in_turn(leaves: Sequence[Topic], history: Sequence[Answer]) -> list[Topic]:
    """Never practised first, in map order, then practised longest ago."""
    practised = {answer.topic_id: index for index, answer in enumerate(history)}
    return sorted(leaves, key=lambda leaf: practised.get(leaf.id, -1))  # stable


def _find(topics: Sequence[Topic], topic_id: int) -> Topic | None:
    for topic in topics:
        if topic.id == topic_id:
            return topic
        if (found := _find(topic.subtopics, topic_id)) is not None:
            return found
    return None


def draw(
    topics: Sequence[Topic], history: Sequence[Answer], topic_id: int | None, n: int
) -> list[int]:
    """Question ids, one per topic in turn: topics least recently practised first, and within a
    topic never answered, then last answered wrong, then the rest, oldest answer first."""
    if n not in LENGTHS:
        raise InvalidTest(f"a test has {', '.join(map(str, LENGTHS))} questions, not {n}")
    if topic_id is None:
        scoped = leaves(topics)
    elif (scope := _find(topics, topic_id)) is None:
        raise UnknownScope(f"no topic has id {topic_id} in this subject")
    else:
        scoped = _leaves(scope)
    last = {a.question_id: (index, a.correct) for index, a in enumerate(history)}

    def priority(item: Item) -> tuple[int, int, int]:
        if item.id not in last:
            return (0, 0, item.id)
        index, correct = last[item.id]
        return (1 if correct is False else 2, index, item.id)

    queues = [
        sorted((i for i in leaf.questions if i.usable), key=priority, reverse=True)
        for leaf in in_turn(scoped, history)
    ]  # pop() takes the best from the end
    drawn: list[int] = []
    while len(drawn) < n and any(queues):
        for queue in queues:
            if queue and len(drawn) < n:
                drawn.append(queue.pop().id)
    return drawn


def mastery(topics: Sequence[Topic], history: Sequence[Answer]) -> dict[int, Mastery]:
    """Every topic's state from graded answers in stored order. Only a topic without subtopics
    owns answers; a big topic reads its subtopics', so answers recorded before it got
    subtopics decide nothing."""
    graded: dict[int, list[tuple[int, bool]]] = {}
    for index, answer in enumerate(history):
        if answer.correct is not None:
            graded.setdefault(answer.topic_id, []).append((index, answer.correct))
    out: dict[int, Mastery] = {}

    def walk(topic: Topic) -> list[tuple[int, bool]]:
        if topic.subtopics:
            subs = [walk(sub) for sub in topic.subtopics]
            mine = sorted(chain.from_iterable(subs))
        else:
            subs = []
            mine = graded.get(topic.id, [])
        recent = [correct for _, correct in mine[-WINDOW:]]
        right = sum(recent)
        if topic.subtopics:
            states = [out[sub.id].state for sub in topic.subtopics]
            done = states.count("mastered")
            state = (
                "mastered"
                if done == len(states)
                else "in_progress"
                if any(s != "not_started" for s in states)
                else "not_started"
            )
        else:
            done = None
            state = (
                "not_started"
                if not mine
                else "mastered"
                if len(recent) == WINDOW and right >= MASTERED_AT
                else "in_progress"
            )
        out[topic.id] = Mastery(len(mine), len(recent), right, state, done)
        return mine

    for topic in topics:
        walk(topic)
    return out


def study_next(
    topics: Sequence[Topic], history: Sequence[Answer], known: Mapping[int, Mastery]
) -> Topic | None:
    """The first topic a whole-course test draws from that isn't mastered."""
    return next(
        (
            leaf
            for leaf in in_turn(leaves(topics), history)
            if known[leaf.id].state != "mastered" and any(q.usable for q in leaf.questions)
        ),
        None,
    )


def check_id(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ID:
        raise InvalidTest(f"{name} must be a whole number from 1 to {MAX_ID}")


def _shape(given: Given) -> None:
    """The faults of one answer that need no question."""
    q = given.question_id
    if (given.selected is None) == (given.text is None):
        raise InvalidTest(f"question {q} needs positions or text, and not both")
    if given.text is not None and len(given.text) > MAX_TEXT:
        raise InvalidTest(f"the answer to question {q} is longer than {MAX_TEXT} characters")
    if given.selected is not None and any(p < 0 for p in given.selected):
        raise InvalidTest(f"question {q} has a negative option position")
    if given.selected is not None and any(p > MAX_ID for p in given.selected):
        raise InvalidTest(f"question {q} has an option position greater than {MAX_ID}")


def check_call(token: str, topic_id: int | None, answers: Sequence[Given]) -> None:
    """The faults of a submission that need no question; raises on the first."""
    if not token or len(token) > MAX_TOKEN:
        raise InvalidTest(f"the token must be 1 to {MAX_TOKEN} characters")
    if topic_id is not None:
        check_id("the topic id", topic_id)
    if not 1 <= len(answers) <= MAX_ANSWERS:
        raise InvalidTest(f"a test has 1 to {MAX_ANSWERS} answers, not {len(answers)}")
    seen: set[int] = set()
    for given in answers:
        check_id("a question id", given.question_id)
        if given.question_id in seen:
            raise InvalidTest(f"question {given.question_id} is answered twice")
        seen.add(given.question_id)
        _shape(given)


def grade(key: Key, given: Given) -> NewAnswer:
    """Grades against the stored key; a written answer is stored as sent and awaits review
    unless it is blank, which is wrong at once."""
    _shape(given)
    q = key.question_id
    if key.kind == "open":
        if given.text is None:
            raise InvalidTest(f"question {q} takes a written answer, not positions")
        blank = not given.text.strip()
        return NewAnswer(q, key.topic_id, "open", given.text, False if blank else None)
    if given.selected is None:
        raise InvalidTest(f"question {q} takes option positions, not text")
    chosen = sorted(set(given.selected))
    if chosen and chosen[-1] >= key.options:
        raise InvalidTest(f"question {q} has no option at position {chosen[-1]}")
    if key.kind == "single" and len(chosen) > 1:
        raise InvalidTest(f"question {q} takes one option")
    return NewAnswer(
        q, key.topic_id, key.kind, tuple(chosen), bool(chosen) and frozenset(chosen) == key.correct
    )


def answer_state(
    answer: Answer, exists: bool
) -> Literal["correct", "wrong", "awaiting", "unreviewable"]:
    if answer.correct is None:
        return "awaiting" if exists else "unreviewable"
    return "correct" if answer.correct else "wrong"


def score(answers: Sequence[Answer], exists: Callable[[int], bool]) -> tuple[int, int, int]:
    """(correct, graded, awaiting); an answer that cannot be reviewed is in none of them."""
    states = [answer_state(a, exists(a.question_id)) for a in answers]
    correct = states.count("correct")
    return correct, correct + states.count("wrong"), states.count("awaiting")


def review_faults(
    reviews: Sequence[Review], answers: dict[int, Answer], present: set[int]
) -> list[tuple[CourseId, ReviewReason]]:
    """Each faulty id once, with the first reason that applies; a removed question's answer
    cannot be reviewed."""
    faults: list[tuple[CourseId, ReviewReason]] = []
    seen: set[CourseId] = set()
    for r in reviews:
        answer = answers.get(r.answer_id.number)
        reason: ReviewReason | None = None
        if answer is None or answer.kind != "open" or answer.question_id not in present:
            reason = "unknown_answer_id"
        elif answer.correct is not None:
            reason = "already_reviewed"
        elif r.answer_id in seen:
            reason = "duplicate_answer_id"
        if reason and all(i != r.answer_id for i, _ in faults):
            faults.append((r.answer_id, reason))
        seen.add(r.answer_id)
    return faults
