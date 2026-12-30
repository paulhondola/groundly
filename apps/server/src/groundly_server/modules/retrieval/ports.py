from typing import Protocol

from groundly_contracts.rag import (
    RagHeadingsRequest,
    RagHeadingsResponse,
    RagPageRequest,
    RagPageResponse,
    RagSearchRequest,
    RagSearchResponse,
)

from groundly_server.modules.subjects import CourseFiles, Material


class UnknownMaterial(LookupError):
    def __init__(self, subject: str, source: str, relative_path: str) -> None:
        super().__init__(f"{subject} has no material {source}/{relative_path}")


class NotSearchable(RuntimeError):
    """A file of the course whose text can't be read now; the message says why."""

    def __init__(self, source: str, relative_path: str, cause: str) -> None:
        super().__init__(f"{source}/{relative_path} {cause}")


class MaterialCatalog(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def course(self, subject: str) -> CourseFiles:
        """The course's index and its files, read together."""
        ...

    async def reread(self, subject: str, course: CourseFiles) -> list[Material]: ...

    async def source_availability(self, subject: str) -> dict[str, bool]: ...


class RagSearcher(Protocol):
    async def search(self, request: RagSearchRequest) -> RagSearchResponse: ...

    async def page(self, request: RagPageRequest) -> RagPageResponse: ...

    async def headings(self, request: RagHeadingsRequest) -> RagHeadingsResponse: ...
