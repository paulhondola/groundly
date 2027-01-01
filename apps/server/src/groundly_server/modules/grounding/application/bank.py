"""The question bank as another module reads it: ids, kinds and sources, never a draw or a key
beyond what the caller asks for by id."""

from collections.abc import Sequence
from dataclasses import dataclass

from groundly_contracts.api import TopicSource

from groundly_server.modules.grounding.application.evidence import topic_source
from groundly_server.modules.grounding.domain import Option, Topic
from groundly_server.modules.grounding.ports import BankFiles, BankStore
from groundly_server.modules.subjects import Source

BankAvailability = dict[Source, bool]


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
    sources: tuple[TopicSource, ...]  # in citation order, when availability was requested


def _topic(topic: Topic) -> BankTopic:
    return BankTopic(
        topic.id,
        topic.title,
        tuple(BankItem(q.id, q.kind, q.source_changed) for q in topic.questions),
        tuple(_topic(t) for t in topic.subtopics),
    )


class BankReader:
    def __init__(self, files: BankFiles, bank: BankStore) -> None:
        self._files = files
        self._bank = bank

    async def overview(self, subject: str) -> BankOverview:
        marker, topics = await self._bank.overview(subject)
        return BankOverview(marker, tuple(_topic(t) for t in topics))

    async def highest_topic(self, subject: str) -> int:
        return await self._bank.highest_topic(subject)

    def sources(self, subject: str) -> list[Source]:
        return self._files.sources(subject)

    async def availability(self, sources: Sequence[Source]) -> BankAvailability:
        return await self._files.source_presence(sources)

    async def questions(
        self, subject: str, ids: Sequence[int], availability: BankAvailability | None = None
    ) -> tuple[str | None, dict[int, BankQuestion]]:
        marker, stored = await self._bank.questions(
            subject, ids, include_sources=availability is not None
        )
        present = {s.name: available for s, available in (availability or {}).items()}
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
