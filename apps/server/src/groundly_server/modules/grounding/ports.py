"""What grounding needs from the outside."""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Literal, Protocol, TypeAlias, TypeVar

from groundly_contracts.ids import CourseId
from groundly_contracts.rag import (
    RagBatchSearchRequest,
    RagBatchSearchResponse,
    RagCitationPlace,
    RagCitationsRequest,
    RagPassagesRequest,
    RagPassagesResponse,
)

from groundly_server.modules.grounding.domain import (
    Checked,
    Fault,
    Found,
    LookupFile,
    MapShape,
    PlannedTopic,
    StoredQuestion,
    Topic,
    Wanted,
)
from groundly_server.modules.subjects import CourseFiles as Course
from groundly_server.modules.subjects import Material, Source

_T = TypeVar("_T")

# A line of a data file as the store gives or takes it.
Row: TypeAlias = Mapping[str, Any]
Numbered = Literal["topics", "questions"]  # the tables whose ids are never reused


class CourseFiles(Protocol):
    def exists(self, subject: str) -> bool: ...

    def created(self, subject: str) -> str | None:
        """When the subject now at the name was made; None when there is none. An import that
        replaces it, or a removal and a new one, changes it."""
        ...

    async def course(self, subject: str) -> Course:
        """The course's index and its files, read together."""
        ...

    async def reread(self, subject: str, course: Course) -> list[Material]: ...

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


class CitationSearch(Protocol):
    async def find_citations(self, request: RagCitationsRequest) -> list[RagCitationPlace | None]:
        """In the request's order; None where the text isn't in that revision."""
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
        self,
        subject: str,
        index: str,
        topics: list[PlannedTopic],
        expected: MapShape,
        first_map: bool = False,
    ) -> None:
        """Store the whole map or nothing. Raises MapChanged unless the stored map has the shape
        `expected` and every topic that has questions is kept as a leaf, and MaterialChanged when
        a passage's file is no longer the one it was taken from, or `index` doesn't hold it. With `first_map`, raises
        MapExists when any map is stored, whatever `expected` says. Raises OutdatedId for a topic
        ID of another course."""
        ...


class CitationStore(Protocol):
    """Which citations have no handle that counts, and what a lookup stores of them."""

    def at(self, home: Path) -> "CitationStore":
        """A twin on another home's subject.db."""
        ...

    async def files(self, subject: str, index: str) -> list[LookupFile]:
        """The searchable files of `index` with such a citation."""
        ...

    async def wanted(
        self, subject: str, index: str, file: LookupFile, after: int, limit: int
    ) -> list[Wanted]:
        """Up to `limit` of them in `file` with ids above `after`, in id order."""
        ...

    async def store(
        self, subject: str, index: str, file: LookupFile, answers: Sequence[Found]
    ) -> None:
        """All in one transaction, and nothing unless the file is still searchable through the
        outcome `file` names."""
        ...


class QuestionStore(Protocol):
    async def add(
        self, subject: str, index: str, topic: CourseId, checked: Sequence[Checked]
    ) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
        """Store the questions that still pass, all in one transaction: (index, id) of each
        stored one, and (index, fault) of the others. Raises TopicChanged unless the topic is
        still a leaf, and
        OutdatedId for a topic ID of another course."""
        ...

    async def remove(self, subject: str, ids: Sequence[CourseId]) -> None:
        """All of them or none. Raises OutdatedId, then UnknownQuestions."""
        ...


class BankStore(Protocol):
    """Reads of a subject's question bank, each in one transaction with the subject's marker. A
    subject without a subject.db has no marker and an empty bank, and none is created."""

    async def overview(self, subject: str) -> tuple[str | None, list[Topic]]:
        """The marker and the map, whose topics carry their own questions."""
        ...

    async def highest_topic(self, subject: str) -> int:
        """The highest topic id the map ever gave, a removed topic's too; 0 when none."""
        ...

    async def questions(
        self, subject: str, ids: Sequence[int], *, include_sources: bool
    ) -> tuple[str | None, dict[int, StoredQuestion]]:
        """The marker and each question that exists, with passages only when requested."""
        ...


class TransferSnapshot(Protocol):
    """One subject.db in one read transaction, as data-file rows in id order."""

    def highest_id(self, table: Numbered) -> int:
        """The highest id ever given, 0 when none was."""
        ...

    def topics(self) -> Iterable[Row]: ...

    def questions(self) -> Iterable[Row]: ...

    def evidence(self, cited_by: Numbered) -> Iterable[Row]:
        """What topics cite, or what questions cite and no topic does. A row with a stored mark
        has it as `not_found_at`."""
        ...

    def lost(self) -> Mapping[str, str]:
        """By key, the citations whose stored facts already say the index lacks their text (an
        empty confirmation, or a mark that still holds) and whose file the course's index
        searches, each with that file's present revision."""
        ...

    def unread(self) -> Collection[str]:
        """The keys of the current citations whose file the course's index failed to read."""
        ...


class TransferWriter(Protocol):
    """One write transaction on a staged subject.db. Parents before their subtopics."""

    def topic(self, row: Row) -> None: ...

    def question(self, row: Row) -> None: ...

    def evidence(self, row: Row) -> int:
        """The stored row's id."""
        ...

    def cite_topic(self, topic_id: int, evidence_id: int, position: int, score: float) -> None: ...

    def cite_question(self, question_id: int, evidence_id: int, position: int) -> None: ...

    def highest_id(self, table: Numbered, value: int) -> None: ...


class TransferStore(Protocol):
    def at(self, home: Path) -> "TransferStore":
        """A twin on another home's subject.db."""
        ...

    async def dump(self, subject: str, work: Callable[[TransferSnapshot | None], _T]) -> _T:
        """`work` gets None for a subject without a subject.db, and none is created."""
        ...

    async def load(
        self, subject: str, work: Callable[[TransferWriter], _T], index: str | None
    ) -> _T:
        """Commits what `work` wrote, or nothing when it raises. Evidence records `index`."""
        ...
