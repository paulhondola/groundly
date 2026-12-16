"""The topic gate's rules: what a map must look like, which passages support a topic, and whether
a stored passage still matches its file. The gate shows that a topic is in the course, never that
its summary is true."""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from typing import Literal

MAX_TOPICS, MAX_TITLE, MAX_SUMMARY = 150, 200, 500
CUTOFF, POOL, MAX_SOURCES = 1.0, 12, 5
REPRESENTATION, PROFILE = "default", "topic-gate-1"

Reason = Literal[
    "empty_tree",
    "too_large",
    "invalid_text",
    "too_deep",
    "unknown_topic_id",
    "duplicate_topic_id",
    "sources_outdated",
    "below_relevance_cutoff",
]
EvidenceState = Literal["current", "changed", "removed"]

_BELOW_CUTOFF = (
    "no passage in this course matches closely enough (needs a score of 1.0) — reword it in the "
    "course's own terms, or drop it"
)
_OUTDATED = (
    "the passages that match come from files that changed or were deleted since they were "
    "indexed — run `groundly index`, then submit again"
)


class MapChanged(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "the map changed while this one was being checked — call outline and submit again"
        )


class MaterialChanged(RuntimeError):
    def __init__(self, relative_path: str) -> None:
        super().__init__(
            f"{relative_path} changed while the map was being checked — nothing was stored, "
            "submit the map again"
        )


@dataclass(frozen=True)
class TopicDraft:
    title: str
    summary: str
    id: int | None = None
    subtopics: tuple["TopicDraft", ...] = ()


@dataclass(frozen=True)
class Passage:
    handle: str
    source: str
    relative_path: str
    sha256: str
    page: int | None
    heading_path: str | None
    text: str
    score: float


@dataclass(frozen=True)
class FileState:
    """A material as Core last scanned it."""

    sha256: str
    present: bool  # the scan found the file


@dataclass(frozen=True)
class Rejection:
    path: tuple[str, ...]
    reason: Reason
    detail: str
    score: float | None = None
    nearest: Passage | None = None


@dataclass(frozen=True)
class PlannedTopic:
    id: int | None
    title: str
    summary: str
    sources: tuple[Passage, ...]
    subtopics: tuple["PlannedTopic", ...]


Files = Mapping[tuple[str, str], FileState]  # keyed by (source, relative_path)


@dataclass(frozen=True)
class Evidence:
    """A stored passage as it reads today: `page` follows it into the confirmed revision."""

    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    state: EvidenceState


@dataclass(frozen=True)
class Topic:
    id: int
    title: str
    summary: str
    sources: tuple[Evidence, ...]
    subtopics: tuple["Topic", ...]

    @property
    def source_changed(self) -> bool:
        return all(source.state != "current" for source in self.sources)


@dataclass(frozen=True)
class Unconfirmed:
    """A stored passage whose file has a revision it has not been looked for in."""

    evidence_id: int
    source: str
    relative_path: str
    sha256: str  # the file's present revision
    page: int | None  # the snapshot's
    text: str


@dataclass(frozen=True)
class Confirmation:
    """The passage's exact text was found in revision `sha256`, on `page`."""

    evidence_id: int
    sha256: str
    page: int | None


def clean(tree: Sequence[TopicDraft]) -> tuple[TopicDraft, ...]:
    return tuple(
        replace(t, title=t.title.strip(), summary=t.summary.strip(), subtopics=clean(t.subtopics))
        for t in tree
    )


def structural_rejections(
    tree: Sequence[TopicDraft], known_ids: AbstractSet[int]
) -> list[Rejection]:
    """Every fault that needs no search, over a cleaned tree."""
    if not tree:
        return [Rejection((), "empty_tree", "the map needs at least one big topic")]
    count = len(tree) + sum(len(t.subtopics) for t in tree)
    if count > MAX_TOPICS:
        detail = f"the map has {count} topics; the limit is {MAX_TOPICS}"
        return [Rejection((), "too_large", detail)]

    rejections: list[Rejection] = []
    seen: set[int] = set()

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
                if topic.id not in known_ids:
                    detail = (
                        f"id {topic.id} is not in the current map — leave id out for a new topic"
                    )
                    rejections.append(Rejection(path, "unknown_topic_id", detail))
                elif topic.id in seen:
                    detail = f"id {topic.id} is used more than once"
                    rejections.append(Rejection(path, "duplicate_topic_id", detail))
                seen.add(topic.id)
            if parent and topic.subtopics:
                detail = "a subtopic cannot have subtopics of its own"
                rejections.append(Rejection(path, "too_deep", detail))
            else:
                check(topic.subtopics, path)

    check(tree, ())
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
            eligible = [
                p
                for p in passages
                if evidence_state(p.sha256, None, files.get((p.source, p.relative_path)))
                == "current"
            ]
            sources = tuple(p for p in eligible if p.score >= CUTOFF)[:MAX_SOURCES]
            if not sources:
                nearest = eligible[0] if eligible else None
                score = nearest.score if nearest else None
                if any(p.score >= CUTOFF for p in passages):
                    rejection = Rejection(path, "sources_outdated", _OUTDATED, score, nearest)
                else:
                    rejection = Rejection(
                        path, "below_relevance_cutoff", _BELOW_CUTOFF, score, nearest
                    )
                rejections.append(rejection)
            subtopics = tuple(choose(topic.subtopics, path))
            planned.append(PlannedTopic(topic.id, topic.title, topic.summary, sources, subtopics))
        return planned

    planned = choose(tree, ())
    return ([] if rejections else planned), rejections


def evidence_state(sha256: str, confirmed: str | None, file: FileState | None) -> EvidenceState:
    """`sha256` is the revision a passage was taken from, `confirmed` a later one in which its
    exact text was found again."""
    if file is None or not file.present:
        return "removed"
    return "current" if file.sha256 in (sha256, confirmed) else "changed"
