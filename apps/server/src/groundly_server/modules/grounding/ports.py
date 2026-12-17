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
    PlannedTopic,
    Topic,
    Unconfirmed,
)
from groundly_server.modules.subjects import Material


class CourseFiles(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def materials(self, subject: str) -> list[Material]: ...

    async def source_availability(self, subject: str) -> dict[str, bool]: ...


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
    """A subject's topic map and the evidence behind it. A subject that never stored one has an
    empty map."""

    async def topic_ids(self, subject: str) -> frozenset[int]: ...

    async def read(self, subject: str) -> list[Topic]:
        """The big topics in course order, each with its subtopics."""
        ...

    async def replace(
        self, subject: str, topics: list[PlannedTopic], expected: frozenset[int]
    ) -> None:
        """Store the whole map or nothing. Raises MapChanged unless the stored topic ids are
        `expected`, and MaterialChanged when a passage's file is no longer the one it was taken
        from."""
        ...

    async def unconfirmed(self, subject: str) -> list[Unconfirmed]: ...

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
