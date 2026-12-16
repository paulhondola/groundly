"""What grounding needs from the outside."""

from typing import Protocol

from groundly_server.modules.grounding.domain import (
    Confirmation,
    PlannedTopic,
    Topic,
    Unconfirmed,
)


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
