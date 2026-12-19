from collections.abc import Sequence
from typing import Protocol

from groundly_server.modules.practice.domain import Attempt, NewAnswer, Review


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
