"""What `sharing` needs from other modules and from the zip. Each owner reads and writes its own
rows."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol

from groundly_contracts.rag import (
    RagTransferBuild,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
)

from groundly_server.modules.grounding import MapCounts
from groundly_server.modules.jobs import Job
from groundly_server.modules.sharing.domain import BundleManifest
from groundly_server.modules.subjects import CourseFiles, Manifest, Material, Source


class SubjectFiles(Protocol):
    def manifest(self, subject: str) -> Manifest | None: ...

    def leftover(self, subject: str) -> Path | None: ...

    def other_case(self, subject: str) -> str | None: ...

    def sources(self, subject: str) -> list[Source]: ...

    async def course(self, subject: str) -> CourseFiles:
        """The course's index and its files, read together."""
        ...

    def transfer(self, prefix: str) -> Path:
        """A new private staging folder."""
        ...

    def stage(self, staged_home: Path, manifest: Manifest, sources: Sequence[str]) -> Path: ...

    async def stage_materials(
        self,
        staged_home: Path,
        subject: str,
        index: str,
        title: str,
        materials: Sequence[Material],
        *,
        mapped: bool,
    ) -> None: ...

    async def place(self, staged_home: Path, subject: str, replace: bool) -> None: ...


class MapData(Protocol):
    async def dump(self, subject: str, folder: Path, parts: Sequence[str]) -> MapCounts: ...

    async def load(
        self,
        staged_home: Path,
        subject: str,
        folder: Path,
        parts: Sequence[str],
        index: str | None,
    ) -> MapCounts: ...

    async def counts(self, subject: str) -> MapCounts:
        """What the course's rows hold. A course without a map counts nothing, and no file is
        created for it."""
        ...


class HistoryData(Protocol):
    async def dump(self, subject: str, folder: Path) -> int:
        """The number of tests written. Nothing is created for a course without any."""
        ...

    async def load(
        self,
        staged_home: Path,
        subject: str,
        folder: Path,
        highest_question: int,
        highest_topic: int,
    ) -> int: ...

    async def count(self, subject: str) -> int: ...


class Passages(Protocol):
    async def export_passages(self, request: RagTransferExportRequest) -> RagTransferExport: ...

    async def build_index(self, request: RagTransferBuildRequest) -> RagTransferBuild: ...

    async def cancel(self, operation: str) -> None: ...


class CitationCheck(Protocol):
    async def check_import(
        self, staged_home: Path, subject: str, index: str, check: Callable[[], None]
    ) -> None:
        """Raises CitationNotFound when a current citation's text isn't on the page it names in
        the staged index, and stores the handles of those found. `check` is called before each
        request."""
        ...


class Admissions(Protocol):
    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...

    def active(self, subject: str) -> tuple[str, int, str] | None: ...

    async def end_backups(self, subject: str, cause: str) -> None: ...

    async def enqueue_import(self, subject: str, path: str, replace: bool) -> Job: ...


class Bundles(Protocol):
    def manifest(self, path: Path) -> BundleManifest:
        """The checked manifest, reading no other entry. Raises BundleNotFound or
        InvalidBundle. Blocking."""
        ...

    def extract(
        self,
        path: Path,
        manifest: BundleManifest,
        data: Path,
        materials: Path,
        stop: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> None:
        """Check the zip against the manifest, then extract its data entries under `data` and
        its files under `materials`, until `stop` says so. `progress` takes the bytes written
        and in all, and never falls. Blocking."""
        ...

    def write(
        self,
        target: Path,
        manifest: BundleManifest,
        staging: Path,
        roots: Mapping[str, Path],
    ) -> list[tuple[str, str]]:
        """Write the bundle: the manifest, its data entries from `staging`, then its materials
        from their sources' folders. Returns the materials that could not be copied as listed;
        with any, the bundle is unusable. Blocking."""
        ...
