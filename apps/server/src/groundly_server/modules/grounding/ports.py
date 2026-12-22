"""What grounding needs from the outside."""

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from groundly_contracts.rag import (
    RagBatchSearchRequest,
    RagBatchSearchResponse,
    RagIndexedFile,
    RagPageRequest,
    RagPageResponse,
    RagPassagesRequest,
    RagPassagesResponse,
)

from groundly_server.modules.grounding.domain import (
    Checked,
    Confirmation,
    Fault,
    MapShape,
    PlannedTopic,
    StoredQuestion,
    Topic,
    Unconfirmed,
)
from groundly_server.modules.subjects import Material, Source


class CourseFiles(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def materials(self, subject: str) -> list[Material]: ...

    async def source_availability(self, subject: str) -> dict[str, bool]: ...


class BankFiles(Protocol):
    def sources(self, subject: str) -> list[Source]: ...

    async def source_presence(self, sources: Sequence[Source]) -> dict[Source, bool]: ...


class PassageSearch(Protocol):
    async def search_batch(self, request: RagBatchSearchRequest) -> RagBatchSearchResponse: ...


class PassageLookup(Protocol):
    async def passages(self, request: RagPassagesRequest) -> RagPassagesResponse:
        """Only the passages the index holds; an unknown handle is left out."""
        ...


class HeldFiles(Protocol):
    async def indexed(self, subject: str) -> list[RagIndexedFile]:
        """Every file the index holds, with the revision of its chunks."""
        ...


class PassagePages(Protocol):
    async def page(self, request: RagPageRequest) -> RagPageResponse:
        """A file's indexed passages in order; all of them when the request names no page."""
        ...


class Admissions(Protocol):
    def admission(self, subject: str) -> AbstractAsyncContextManager[object]:
        """Held while the subject is removed, so a commit under it never races a removal."""
        ...


class MapStore(Protocol):
    """A subject's topic map, and every snapshot either gate stored. A subject that never stored a
    map has an empty one."""

    async def read(self, subject: str) -> list[Topic]:
        """The big topics in course order, each with its subtopics."""
        ...

    async def replace(
        self, subject: str, topics: list[PlannedTopic], expected: MapShape, first_map: bool = False
    ) -> None:
        """Store the whole map or nothing. Raises MapChanged unless the stored map has the shape
        `expected` and every topic that has questions is kept as a leaf, and MaterialChanged when
        a passage's file is no longer the one it was taken from. With `first_map`, raises
        MapExists when any map is stored, whatever `expected` says."""
        ...

    async def unconfirmed(self, subject: str) -> list[Unconfirmed]:
        """Snapshots to look for in their file's present revision, whether a topic or a question
        cites them."""
        ...

    async def confirm(self, subject: str, confirmations: list[Confirmation]) -> None: ...


class QuestionStore(Protocol):
    async def add(
        self, subject: str, topic_id: int, checked: Sequence[Checked]
    ) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
        """Store the questions that still pass, all in one transaction: (index, id) of each
        stored one, and (index, fault) of the others. Raises TopicChanged unless the topic is
        still a leaf."""
        ...

    async def remove(self, subject: str, ids: Sequence[int]) -> None:
        """All of them or none. Raises UnknownQuestions."""
        ...


class BankStore(Protocol):
    """Reads of a subject's question bank, each in one transaction with the subject's marker. A
    subject without a subject.db has no marker and an empty bank, and none is created."""

    async def overview(self, subject: str) -> tuple[str | None, list[Topic]]:
        """The marker and the map, whose topics carry their own questions."""
        ...

    async def questions(
        self, subject: str, ids: Sequence[int], *, include_sources: bool
    ) -> tuple[str | None, dict[int, StoredQuestion]]:
        """The marker and each question that exists, with passages only when requested."""
        ...
