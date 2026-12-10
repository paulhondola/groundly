from typing import Protocol

from groundly_server.modules.subjects.domain import Material


class SubjectStore(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def save_materials(self, subject: str, materials: list[Material]) -> None:
        """Create the subject on first use; upsert materials by relative path, in one unit of
        work."""
        ...
