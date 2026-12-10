from typing import Protocol

from groundly_server.modules.subjects.domain import (
    Manifest,
    Material,
    Source,
    SourcesFileInvalid,
)


class SubjectStore(Protocol):
    def exists(self, subject: str) -> bool: ...

    async def sources(self, subject: str) -> dict[str, str | None]:
        """Each recorded material's source path by relative path; empty for a new subject."""
        ...

    async def save_materials(self, subject: str, materials: list[Material]) -> None:
        """Create the subject on first use; upsert materials by relative path, in one unit of
        work."""
        ...


class SubjectRegistry(Protocol):
    """Which subjects exist and which folders they link; files under the Groundly home."""

    def manifest(self, subject: str) -> Manifest | None: ...

    def write_manifest(self, manifest: Manifest) -> None: ...

    def manifests(self) -> list[Manifest | SourcesFileInvalid]:
        """Sorted by name; a subject whose files are broken comes back as its error."""
        ...

    def sources(self, subject: str) -> list[Source]:
        """Raises SourcesFileInvalid naming the bad entry."""
        ...

    def write_sources(self, subject: str, sources: list[Source]) -> None: ...

    def leftover(self, subject: str) -> bool:
        """A subject folder exists but holds no manifest."""
        ...

    def remove(self, subject: str) -> None: ...
