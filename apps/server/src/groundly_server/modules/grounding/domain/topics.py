"""The topic gate's rules: what a map must look like and which passages support a topic. The gate
shows that a topic is in the course, never that its summary is true."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Literal, TypeAlias

from groundly_contracts.ids import CourseId

from groundly_server.modules.grounding.domain.evidence import (
    Evidence,
    Files,
    Passage,
    usable,
)
from groundly_server.modules.grounding.domain.questions import Question

MAX_TOPICS, MAX_TITLE, MAX_SUMMARY = 150, 200, 500
CUTOFF, POOL, MAX_SOURCES = 1.0, 12, 5
PROFILE = "topic-gate-1"
CHANNELS, DEPTH, FUSION = ("dense", "sparse", "bm25"), 50, "rrf"

Reason = Literal[
    "empty_tree",
    "too_large",
    "invalid_text",
    "too_deep",
    "unknown_topic_id",
    "duplicate_topic_id",
    "below_relevance_cutoff",
    "topic_has_questions",
    "index_incomplete",
    "map_already_exists",
]

MAP_ALREADY_EXISTS = "this subject already has a map, and this run only makes the first one"

_BELOW_CUTOFF = (
    "no passage in this course matches closely enough (needs a score of 1.0) — reword it in the "
    "course's own terms, or drop it"
)
INDEX_INCOMPLETE = (
    "some of this course's files are waiting to be indexed, so this topic's passages may not be "
    "in the index yet — connect any unplugged source, run `groundly index {subject}` and let it "
    "finish, then submit again"
)


class MapChanged(RuntimeError):
    def __init__(self, *, replaced: bool = False) -> None:
        super().__init__(
            "the subject was replaced while this map was being checked — nothing was stored, "
            "call outline and submit again"
            if replaced
            else "the map changed while this one was being checked — call outline and submit again"
        )


class MapExists(Exception):
    """A first map found a map stored."""


class UnknownTopic(LookupError):
    def __init__(self, subject: str, topic_id: CourseId) -> None:
        super().__init__(f"topic {topic_id} is not in {subject}'s map — call outline for topic ids")


@dataclass(frozen=True)
class TopicDraft:
    title: str
    summary: str
    id: CourseId | None = None
    subtopics: tuple["TopicDraft", ...] = ()


@dataclass(frozen=True)
class Rejection:
    path: tuple[str, ...]
    reason: Reason
    detail: str
    score: float | None = None
    nearest: Passage | None = None


@dataclass(frozen=True)
class PlannedTopic:
    id: CourseId | None
    title: str
    summary: str
    sources: tuple[Passage, ...]
    subtopics: tuple["PlannedTopic", ...]


@dataclass(frozen=True)
class Topic:
    id: int
    title: str
    summary: str
    sources: tuple[Evidence, ...]
    subtopics: tuple["Topic", ...]
    questions: tuple[Question, ...] = ()  # its own, in id order

    @property
    def source_changed(self) -> bool:
        return all(source.state != "current" for source in self.sources)

    @property
    def question_count(self) -> int:
        return len(self.questions) + sum(t.question_count for t in self.subtopics)

    @property
    def changed_question_count(self) -> int:
        own = sum(q.source_changed for q in self.questions)
        return own + sum(t.changed_question_count for t in self.subtopics)


# (id, title, summary, subtopics) of every topic in course order: what a submission was judged
# against. Questions are not part of it; `replace` checks those on their own.
MapShape: TypeAlias = "tuple[tuple[int, str, str, MapShape], ...]"


def shape(topics: Sequence[Topic]) -> MapShape:
    return tuple((t.id, t.title, t.summary, shape(t.subtopics)) for t in topics)


def _questions(count: int) -> str:
    return f"{count} question" + ("" if count == 1 else "s")


def clean(tree: Sequence[TopicDraft]) -> tuple[TopicDraft, ...]:
    return tuple(
        replace(t, title=t.title.strip(), summary=t.summary.strip(), subtopics=clean(t.subtopics))
        for t in tree
    )


def tree_ids(tree: Sequence[TopicDraft | PlannedTopic]) -> Iterator[CourseId]:
    """Every ID the tree sends, at any depth, in reading order."""
    for topic in tree:
        if topic.id is not None:
            yield topic.id
        yield from tree_ids(topic.subtopics)


def _number(topic: TopicDraft | PlannedTopic) -> int | None:
    """The stored number a topic was sent with; its course was checked before."""
    return None if topic.id is None else topic.id.number


def _stored_by_id(stored: Sequence[Topic]) -> dict[int, tuple[Topic, tuple[str, ...]]]:
    found: dict[int, tuple[Topic, tuple[str, ...]]] = {}

    def walk(topics: Sequence[Topic], parent: tuple[str, ...]) -> None:
        for topic in topics:
            found[topic.id] = (topic, (*parent, topic.title))
            walk(topic.subtopics, found[topic.id][1])

    walk(stored, ())
    return found


def lost_questions(
    stored: Sequence[Topic], tree: Sequence[TopicDraft | PlannedTopic]
) -> list[tuple[Topic, Literal["removed", "split"]]]:
    """Each stored topic with questions that the tree leaves out, or gives subtopics."""
    drafts = [t for big in tree for t in (big, *big.subtopics)]
    kept = {_number(t) for t in drafts}
    split = {_number(t) for t in drafts if t.subtopics}
    return [
        (topic, "split" if topic_id in split else "removed")
        for topic_id, (topic, _) in _stored_by_id(stored).items()
        if topic.questions and (topic_id not in kept or topic_id in split)
    ]


def structural_rejections(
    tree: Sequence[TopicDraft], stored: Sequence[Topic], marker: str | None
) -> list[Rejection]:
    """Every fault that needs no search, over a cleaned tree and the map as stored in the course
    made at `marker`, whose IDs the tree's were checked against."""
    known = _stored_by_id(stored)
    if not tree:
        return [Rejection((), "empty_tree", "the map needs at least one big topic")]
    count = len(tree) + sum(len(t.subtopics) for t in tree)
    if count > MAX_TOPICS:
        detail = f"the map has {count} topics; the limit is {MAX_TOPICS}"
        return [Rejection((), "too_large", detail)]

    rejections: list[Rejection] = []
    seen: set[int] = set()
    lost = lost_questions(stored, tree)
    split = {topic.id for topic, how in lost if how == "split"}

    def check(topics: Sequence[TopicDraft], parent: tuple[str, ...]) -> None:
        for number, topic in enumerate(topics, start=1):
            path = (*parent, topic.title or f"#{number}")
            for name, text, limit in (
                ("title", topic.title, MAX_TITLE),
                ("summary", topic.summary, MAX_SUMMARY),
            ):
                if not text:
                    rejections.append(Rejection(path, "invalid_text", f"the {name} is empty"))
                elif len(text) > limit:
                    detail = f"the {name} is {len(text)} characters; the limit is {limit}"
                    rejections.append(Rejection(path, "invalid_text", detail))
            if topic.id is not None:
                stored_id = topic.id.number
                if stored_id not in known:
                    detail = (
                        f"id {topic.id} is not in the current map — leave id out for a new topic"
                    )
                    rejections.append(Rejection(path, "unknown_topic_id", detail))
                elif stored_id in seen:
                    detail = f"id {topic.id} is used more than once"
                    rejections.append(Rejection(path, "duplicate_topic_id", detail))
                seen.add(stored_id)
                if stored_id in split and topic.subtopics:
                    asked = len(known[stored_id][0].questions)
                    detail = (
                        f"it has {_questions(asked)}, and a topic with subtopics can't hold any — "
                        "keep it without subtopics, or remove its questions first"
                    )
                    rejections.append(Rejection(path, "topic_has_questions", detail))
            if parent and topic.subtopics:
                detail = "a subtopic cannot have subtopics of its own"
                rejections.append(Rejection(path, "too_deep", detail))
            else:
                check(topic.subtopics, path)

    check(tree, ())
    for topic, how in lost:
        if how == "removed":
            assert marker is not None  # a stored topic is in a course
            detail = (
                f"it has {_questions(len(topic.questions))} — keep it with id {CourseId.of(topic.id, marker)}, or "
                "remove its questions first"
            )
            rejections.append(Rejection(known[topic.id][1], "topic_has_questions", detail))
    return rejections


def queries(tree: Sequence[TopicDraft]) -> list[str]:
    """One search per topic, each big topic followed by its subtopics: the order `plan` reads."""
    return [f"{t.title}\n{t.summary}" for big in tree for t in (big, *big.subtopics)]


def plan(
    tree: Sequence[TopicDraft], results: Sequence[Sequence[Passage]], files: Files
) -> tuple[list[PlannedTopic], list[Rejection]]:
    """Choose each topic's sources from its search results. One rejected topic rejects the whole
    tree, so no topics come back with rejections."""
    hits = iter(results)
    rejections: list[Rejection] = []

    def choose(topics: Sequence[TopicDraft], parent: tuple[str, ...]) -> list[PlannedTopic]:
        planned = []
        for topic in topics:
            path = (*parent, topic.title)
            passages = sorted(next(hits), key=lambda p: p.score, reverse=True)
            eligible = [p for p in passages if usable(p, files)]
            sources = tuple(p for p in eligible if p.score >= CUTOFF)[:MAX_SOURCES]
            if not sources:
                nearest = eligible[0] if eligible else None
                score = nearest.score if nearest else None
                rejections.append(
                    Rejection(path, "below_relevance_cutoff", _BELOW_CUTOFF, score, nearest)
                )
            subtopics = tuple(choose(topic.subtopics, path))
            planned.append(PlannedTopic(topic.id, topic.title, topic.summary, sources, subtopics))
        return planned

    planned = choose(tree, ())
    return ([] if rejections else planned), rejections
