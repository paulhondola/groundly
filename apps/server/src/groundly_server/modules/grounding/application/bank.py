"""The question bank as another module reads it: ids, kinds and sources, never a draw or a key
beyond what the caller asks for by id."""

from collections.abc import Sequence
from dataclasses import dataclass

from groundly_contracts.api import TopicSource

from groundly_server.modules.grounding.application.evidence import topic_source
from groundly_server.modules.grounding.domain import Option, Topic
from groundly_server.modules.grounding.ports import BankStore, CourseFiles


@dataclass(frozen=True)
class BankItem:
    id: int
    kind: str
    source_changed: bool  # none of its passages is current


@dataclass(frozen=True)
class BankTopic:
    id: int
    title: str
    questions: tuple[BankItem, ...]  # its own, in id order
    subtopics: tuple["BankTopic", ...]


@dataclass(frozen=True)
class BankOverview:
    marker: str | None  # None while the subject has no subject.db
    topics: tuple[BankTopic, ...]  # in map order


@dataclass(frozen=True)
class BankQuestion:
    id: int
    topic_id: int
    kind: str
    stem: str
    code: str | None
    options: tuple[Option, ...]  # a position is an index
    reference_answer: str | None
    sources: tuple[TopicSource, ...]  # in citation order


def _topic(topic: Topic) -> BankTopic:
    return BankTopic(
        topic.id,
        topic.title,
        tuple(BankItem(q.id, q.kind, q.source_changed) for q in topic.questions),
        tuple(_topic(t) for t in topic.subtopics),
    )


class BankReader:
    def __init__(self, files: CourseFiles, bank: BankStore) -> None:
        self._files = files
        self._bank = bank

    async def overview(self, subject: str) -> BankOverview:
        marker, topics = await self._bank.overview(subject)
        return BankOverview(marker, tuple(_topic(t) for t in topics))

    async def questions(
        self, subject: str, ids: Sequence[int]
    ) -> tuple[str | None, dict[int, BankQuestion]]:
        marker, stored = await self._bank.questions(subject, ids)
        if not stored:
            return marker, {}
        present = await self._files.source_availability(subject)
        return marker, {
            i: BankQuestion(
                q.id,
                q.topic_id,
                q.kind,
                q.stem,
                q.code,
                q.options,
                q.reference_answer,
                tuple(TopicSource(**topic_source(subject, present, s)) for s in q.sources),
            )
            for i, q in stored.items()
        }
