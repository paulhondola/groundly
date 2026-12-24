from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from groundly_server.modules.grounding import BankAvailability, BankOverview, BankQuestion
from groundly_server.modules.practice.domain import Attempt, NewAnswer, Review
from groundly_server.modules.subjects import Source


class AttemptStore(Protocol):
    async def read(self, subject: str) -> list[Attempt]: ...  # in the order they were stored

    async def find(self, subject: str, token: str) -> int | None: ...

    async def add(
        self,
        subject: str,
        token: str,
        scope_topic_id: int | None,
        drawn: int,
        answers: Sequence[NewAnswer],
    ) -> int: ...  # the id of the attempt that has this token, new or not

    async def record(self, subject: str, reviews: Sequence[Review]) -> None: ...  # all or none


class QuestionBank(Protocol):
    async def overview(self, subject: str) -> BankOverview: ...

    def sources(self, subject: str) -> list[Source]: ...

    async def availability(self, sources: Sequence[Source]) -> BankAvailability: ...

    async def questions(
        self, subject: str, ids: Sequence[int], availability: BankAvailability | None = None
    ) -> tuple[str | None, dict[int, BankQuestion]]: ...  # marker, and those that exist


class Subjects(Protocol):
    def exists(self, subject: str) -> bool: ...

    def names(self) -> list[str]: ...  # every course, the unreadable ones too

    def faults(self) -> dict[str, Exception]: ...  # why the course list can't show a course


class Admissions(Protocol):
    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...
