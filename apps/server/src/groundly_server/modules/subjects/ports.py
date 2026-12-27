from collections.abc import Collection
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import BinaryIO, Protocol

from groundly_server.modules.subjects.domain import (
    CourseFiles,
    CourseIndex,
    Manifest,
    Material,
    Source,
    SourcesFileInvalid,
    Unreadable,
)


class MaterialUnreadable(LookupError):
    """The material cannot be opened or is not a confined PDF."""


class MaterialFiles(Protocol):
    def open_pdf(self, root: Path, relative_path: str) -> tuple[BinaryIO, int]:
        """Open a confined PDF under `root`, returning `(stream, byte_size)`."""
        ...


class SubjectStore(Protocol):
    async def course(self, subject: str) -> CourseFiles:
        """The course's index and `materials` of it, in one transaction. A subject with no
        subject.db has the default index and no file, and none is created."""
        ...

    async def course_index(self, subject: str) -> CourseIndex | None:
        """The active index, else the recorded one; a subject with no subject.db has none, and
        none is created."""
        ...

    async def indexes(self, subject: str) -> list[tuple[CourseIndex, list[Material]]]:
        """Every recorded index, the active one first, each with `materials` of it, all in one
        transaction; none for a subject with no subject.db, and none is created."""
        ...

    async def materials(self, subject: str, index: str) -> list[Material]:
        """Every recorded material, with what `index` did with it; empty for a subject with no
        subject.db."""
        ...

    async def save(self, subject: str, index: str, materials: list[Material]) -> None:
        """Create the db on first use; upsert on (source, relative_path), and each status as an
        outcome of `index`, in one unit of work. The first file `index` read makes it active, if
        it is recorded."""
        ...

    async def record_scan(
        self,
        subject: str,
        index: str,
        title: str,
        materials: list[Material],
        held: Collection[tuple[str, str, str]],
    ) -> None:
        """One transaction: upsert as `save` does, delete every `indexed` outcome of `index`, of
        any source, whose (source, relative path, the outcome's own sha256) isn't in `held`, and,
        when one of `materials` is available, record `index` under `title`. While no index is
        active, that removes every other index with its outcomes."""
        ...

    async def record_import(
        self, subject: str, index: str, title: str, materials: list[Material]
    ) -> None:
        """One transaction: upsert as `save` does, record `index` under `title`, also with no
        material, and activate it as `save` does."""
        ...

    def at(self, home: Path) -> "SubjectStore":
        """The same store over another home, such as a staged one."""
        ...


class SubjectRegistry(Protocol):
    """Which subjects exist and which folders they link; files under the Groundly home."""

    home: Path

    def manifest(self, subject: str) -> Manifest | None:
        """None when the subject does not exist; raises SourcesFileInvalid when its
        manifest.json is not a manifest, and OSError when it cannot be reached."""
        ...

    def write_manifest(self, manifest: Manifest) -> None: ...

    def manifests(self) -> list[Manifest | SourcesFileInvalid | Unreadable]:
        """Sorted by folder; a subject whose files are broken or cannot be read comes back as
        its error, and so does one whose manifest names another folder."""
        ...

    def present(self, subject: str) -> bool:
        """False only when this folder name surely holds no manifest.json. Never raises for a
        folder that cannot be reached, and takes names outside the subject charset."""
        ...

    def sources(self, subject: str) -> list[Source]:
        """Raises SourcesFileInvalid naming the bad entry."""
        ...

    def write_sources(self, subject: str, sources: list[Source]) -> None: ...

    def copy_path(self, subject: str, source: str) -> Path:
        """Where a copied source's files live, under the subject. Creates nothing."""
        ...

    def transfer(self, prefix: str) -> Path:
        """A new empty private folder under the home's `transfers/`."""
        ...

    def place_copy(self, subject: str, source: str, staged: Path) -> None:
        """Replace the source's copy with `staged`, which is gone on return. The present copy
        waits in `transfers/replaced-copies/<subject>/<source>` until the new one is in place,
        and comes back when that fails."""
        ...

    def other_case(self, subject: str) -> str | None:
        """The registered subject that differs from this name only in case, when none has
        exactly it."""
        ...

    def leftover(self, subject: str) -> Path | None:
        """The subject's folder when it exists but holds no manifest."""
        ...

    def remove(self, subject: str) -> None: ...

    def at(self, home: Path) -> "SubjectRegistry":
        """The same registry over another home, such as a staged one."""
        ...

    def place(self, staged_home: Path, subject: str, replace: bool) -> None:
        """Rename the staged home's subject into place. Raises SubjectExists without
        `replace`, LeftoverSubjectData for a folder there without a manifest. With `replace`
        the present subject waits in `transfers/replaced/<subject>` until the new one is in
        place, and comes back when that fails."""
        ...

    def recover(self) -> None:
        """At start: put back what a stopped server left set aside and clear the rest of
        `transfers/`. Never raises and never follows a link."""
        ...


class MapPresence(Protocol):
    async def mapped(self, subject: str) -> bool:
        """Whether the subject has a topic map."""
        ...


class RagAdmin(Protocol):
    async def drop(self, subject: str) -> None:
        """Delete the subject's representations; raises SubjectBeingIndexed while it indexes."""
        ...


class ActiveJobs(Protocol):
    def active(self, subject: str) -> tuple[str, int, str] | None:
        """The subject's queued, running or cancelling job as (subject as the job names it, id,
        state); None when it has none."""
        ...

    def admission(self, subject: str) -> AbstractAsyncContextManager[object]:
        """Held while a job for the subject is admitted (linked, queued or retried) and while
        the subject is removed, so the two never interleave."""
        ...
