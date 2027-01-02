"""What `sharing` needs from other modules and from the zip. Each owner reads and writes its own
rows."""

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import BinaryIO, Protocol

from groundly_contracts.rag import (
    RagIndexedResponse,
    RagTransferBuild,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
)

from groundly_server.modules.grounding import MapCounts
from groundly_server.modules.jobs import Job
from groundly_server.modules.sharing.domain import (
    BackupList,
    BundleManifest,
    Found,
    Held,
    Stored,
)
from groundly_server.modules.subjects import CourseFiles, Manifest, Material, Source


class SubjectFiles(Protocol):
    def names(self) -> list[str]:
        """Every course, a broken one included."""
        ...

    def linked_folders(self) -> list[Path]:
        """Groundly's home and every linked folder of a course whose sources can be read."""
        ...

    def backup_note(self, subject: str) -> str | None: ...

    def write_backup_note(self, subject: str, created_at: str, text: str) -> None:
        """Durable and whole. Refused when the course was removed or replaced, so no folder of
        a removed one comes back."""
        ...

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

    def stage(
        self,
        staged_home: Path,
        manifest: Manifest,
        sources: Sequence[str],
        backup_note: str | None = None,
    ) -> Path:
        """`backup_note` is the note the staged course starts with."""
        ...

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
    async def dump(
        self,
        subject: str,
        folder: Path,
        parts: Sequence[str],
        marks: Mapping[str, str] | None = None,
    ) -> MapCounts:
        """A mapping, also an empty one, writes marks into the evidence lines."""
        ...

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
    async def dump(self, subject: str, folder: Path, highest_topic: int) -> int:
        """The number of tests written. Nothing is created for a course without any. A stored
        test that `load` would refuse for its topic is refused here, by its number."""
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

    async def indexed(self, subject: str, index: str) -> RagIndexedResponse:
        """Refuses a preset that isn't offered, and loads no model."""
        ...

    async def cancel(self, operation: str) -> None: ...

    async def stop_now(self) -> bool:
        """Stop RAG although it is working, and return once its process has ended. False when it
        is still starting, which is left alone."""
        ...


class CitationCheck(Protocol):
    async def check_import(
        self,
        staged_home: Path,
        subject: str,
        index: str,
        check: Callable[[], None],
        mark_missing: bool = False,
    ) -> None:
        """Raises CitationNotFound when a current citation's text isn't on the page it names in
        the staged index, and stores the handles of those found. With `mark_missing`, such a
        citation is marked changed instead. `check` is called before each request."""
        ...


class CitationMarks(Protocol):
    async def missing(self, subject: str, index: str) -> dict[str, str]:
        """The current citations without a handle that `index` doesn't hold, by key, each with
        its file's revision. Stores nothing."""
        ...


class Admissions(Protocol):
    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...

    def active(self, subject: str) -> tuple[str, int, str] | None: ...

    async def end_backups(self, subject: str, cause: str) -> None: ...

    def reading(self, subject: str) -> bool:
        """An index or import job of the course is waiting or working."""
        ...

    async def importing(self, subject: str) -> bool:
        """That job is an import."""
        ...

    async def backup_of(self, subject: str, folder: str, confirmed: str | None) -> Job | None: ...

    async def enqueue_backup(
        self, subject: str, folder: str, created_at: str, confirmed: str | None
    ) -> Job: ...

    async def enqueue_import(
        self, subject: str, path: str, replace: bool, *, digest: str | None = None
    ) -> Job: ...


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


class RestoreReader(Protocol):
    """A course's folder in a backup, read as a bundle is."""

    def manifest(self, path: Path, digest: str) -> BackupList:
        """The checked list. Raises BackupChanged unless it has `digest`, and InvalidBundle or
        BackupFolderFailed. Blocking."""
        ...

    def extract(
        self,
        path: Path,
        manifest: BackupList,
        data: Path,
        materials: Path,
        stop: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> None:
        """As `Bundles.extract`. Counts every file that is absent or differs, then refuses.
        Blocking."""
        ...


class BackupFolders(Protocol):
    """The folder a backup is written to. All calls block. No link below the folder is followed,
    and `held`, `store`, `replace_list`, `delete` and `open_file` read its marker first. A failure
    of the folder raises BackupFolderFailed; a `stop` that says so raises BackupStopped."""

    def check(self, folder: Path, closed: Sequence[Path]) -> Path:
        """The resolved folder, which every other call takes, or BackupFolderRefused. Writes
        nothing."""
        ...

    def prepare(self, folder: Path) -> None: ...

    def courses(self, folder: Path) -> list[Found]:
        """Raises NotABackup without a marker."""
        ...

    def locate(self, folder: Path) -> tuple[Path, list[Found]]:
        """For a restore: the resolved folder and its courses. Refuses a file, as a zip is,
        and a folder without a marker. Writes nothing."""
        ...

    def held(self, folder: Path, subject: str) -> Held: ...

    def store(
        self,
        folder: Path,
        subject: str,
        sha256: str,
        size: int,
        source: Callable[[], BinaryIO],
        stop: Callable[[], bool],
        wrote: Callable[[int], None],
    ) -> Stored:
        """Copy `source` to `files/<sha256>`, whole or not at all. `wrote` takes the bytes of
        this file written so far."""
        ...

    def open_source(self, root: Path, relative_path: str) -> BinaryIO:
        """A course file below its source's folder. Raises SourceGone or SourceUnreadable."""
        ...

    def replace_list(
        self,
        folder: Path,
        subject: str,
        raw: bytes,
        allowed: Collection[str],
        stop: Callable[[], bool],
    ) -> None:
        """Raises OtherList if there is a list and its digest is not in `allowed`."""
        ...

    def delete(
        self,
        folder: Path,
        subject: str,
        names: Collection[str],
        listed: str | None,
        stop: Callable[[], bool],
    ) -> None:
        """`listed` is the digest the course's list must have, or OtherList is raised and nothing
        is deleted. A name no backup makes raises ValueError."""
        ...

    def open_file(self, folder: Path, subject: str, sha256: str) -> BinaryIO:
        """Raises SourceGone or SourceUnreadable."""
        ...
