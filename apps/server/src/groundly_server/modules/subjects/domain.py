"""Subjects and their materials. A subject's name is its ID: strict, used in paths and URIs."""

import errno
import logging
import re
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from groundly_contracts.api import BrokenSubject
from groundly_contracts.ids import CourseId

from groundly_server.infra.workers import IndexNotBuilt, RagFailed

logger = logging.getLogger(__name__)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


UNREADABLE = "This course's data can't be read"
_MAX_SHOWN = 80


def short_name(name: str) -> str:
    """A subject's name as a refusal shows it: a bundle can bring one of 255 characters. No name
    holds a dot, so a command copied with a cut one is refused and never meets another subject."""
    return name if len(name) <= _MAX_SHOWN else f"{name[:_MAX_SHOWN]}..."


def _short_path(path: Path) -> Path:
    """`path` with each long part cut, as one can be a subject's name."""
    return Path(*map(short_name, path.parts))


class InvalidSubjectName(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"invalid subject name {name!r}: use letters, digits, - and _")


class SubjectNotFound(LookupError):
    def __init__(self, name: str) -> None:
        name = short_name(name)
        super().__init__(
            f"no subject named {name} — index it first: groundly index {name} <folder>"
        )


class OutdatedId(LookupError):
    def __init__(self, id: CourseId, subject: str) -> None:
        super().__init__(
            f"{id} doesn't belong to the present {short_name(subject)} — read the course again"
        )


def refuse_other_course(subject: str, marker: str | None, ids: Iterable[CourseId]) -> None:
    """Raise OutdatedId for the first ID that the course made at `marker` never showed. Without
    a course, every ID is."""
    for given in ids:
        if marker is None or given != CourseId.of(given.number, marker):
            raise OutdatedId(given, subject)


class StoreTooNew(RuntimeError):
    def __init__(self, name: str, version: int) -> None:
        super().__init__(
            f"{name} was written by a newer Groundly (schema {version}) — upgrade Groundly"
        )


class SubjectBeingIndexed(RuntimeError):
    def __init__(self, name: str) -> None:
        super().__init__(f"subject {name} is being indexed")


class SubjectBusy(RuntimeError):
    def __init__(self, subject: str, job_id: int, state: str) -> None:
        super().__init__(
            f"{short_name(subject)} has job {job_id} {state} — wait for it or run "
            f"`groundly jobs cancel {job_id}`"
        )


class SubjectExists(RuntimeError):
    def __init__(self, subject: str, asked: str | None = None) -> None:
        same = asked is None or asked == subject
        subject = short_name(subject)
        if same:
            super().__init__(
                f"{subject} already exists — import it under another name with `--as`, "
                "or replace it with `--replace`"
            )
        else:
            super().__init__(
                f"{subject} already exists, and {short_name(asked)} differs from it only in case — pass "
                f"`--as {subject} --replace` to replace it, or another name with `--as`"
            )


class IndexNotFound(LookupError):
    def __init__(self, subject: str, index: str, present: list[str]) -> None:
        has = f" — it has {', '.join(f'`{name}`' for name in present)}" if present else ""
        super().__init__(f"{subject} has no index `{index}`{has}")


class NothingSearchable(RuntimeError):
    def __init__(self, subject: str, index: str) -> None:
        super().__init__(
            f"the index `{index}` of {subject} has no file that can be searched — run "
            f"`groundly index {subject} --index {index}`"
        )


class IndexIsActive(RuntimeError):
    def __init__(self, title: str) -> None:
        super().__init__(f"{title} is active — switch to another index first")


class IndexChanged(RuntimeError):
    def __init__(self, subject: str) -> None:
        super().__init__(f"the index of {subject} changed meanwhile — try again")


class IndexNotSearchable(RuntimeError):
    """RAG can't search the index. `cause` is what it named, when building alone can't help."""

    def __init__(self, subject: str, index: str, cause: str | None, active: bool) -> None:
        build = f"`groundly index {subject} --index {index}`"
        if cause is None:
            then = f"build it again with {build}"
        elif active:  # it can't be deleted
            then = cause
        else:
            then = (
                f"{cause}. To build it again, run `groundly indexes delete {subject} {index}` "
                f"and then {build}"
            )
        super().__init__(f"the index `{index}` of {subject} can't be searched — {then}")


class SubjectName:
    @staticmethod
    def parse(raw: str) -> str:
        if not _NAME.fullmatch(raw):
            raise InvalidSubjectName(raw)
        return raw

    @staticmethod
    def valid(raw: str) -> bool:
        return _NAME.fullmatch(raw) is not None


def own_spelling(subject: str, recorded: object) -> str:
    """The manifest's spelling of a validated subject name, for building a path or a file name.
    A manifest is a file anyone can edit: a recorded name that is not this name apart from case
    is ignored."""
    if isinstance(recorded, str) and recorded.casefold() == subject.casefold():
        return recorded
    return subject


@dataclass
class Material:
    source: str
    relative_path: str
    sha256: str
    size: int
    mtime_ns: int
    status: Literal["indexed", "failed", "skipped"] | None  # None: no outcome at `sha256`
    available: bool  # the last recorded scan found the file
    pages: int | None
    chunks: int
    error: str | None
    indexed_at: str | None
    id: int | None = None
    changed: bool = False  # status is None and an outcome exists at another revision

    @property
    def searchable(self) -> bool:
        return self.available and self.status == "indexed"

    @property
    def waiting(self) -> bool:
        return self.available and self.status is None

    @property
    def failed(self) -> bool:
        return self.available and self.status == "failed"


@dataclass(frozen=True)
class CourseIndex:
    """A course's index: the active one, else the recorded one."""

    name: str
    title: str
    active: bool


@dataclass(frozen=True)
class CourseFiles:
    """The course's index and each file as that index last did it, read together."""

    index: str
    materials: list[Material]
    recorded: bool = False  # the index had a row when this was read


class Rereads(Protocol):
    async def reread(self, subject: str, course: CourseFiles) -> list[Material]: ...


@asynccontextmanager
async def index_kept(catalog: Rereads, subject: str, course: CourseFiles) -> AsyncIterator[None]:
    """Around a request to RAG about `course.index`. What RAG says of an index that was deleted
    meanwhile, such as that none is built, would mislead: IndexChanged is raised in its place."""
    try:
        yield
    except (IndexNotBuilt, RagFailed):
        await catalog.reread(subject, course)
        raise


@dataclass(frozen=True)
class Coverage:
    waiting: int
    failed: int


def coverage(now: Iterable[Material], before: Iterable[Material] | None = None) -> Coverage:
    """How many files a read left out. `before` is what was read before RAG was asked."""
    searched = (
        None
        if before is None
        else {(m.source, m.relative_path, m.sha256) for m in before if m.searchable}
    )
    waiting = failed = 0
    for m in now:
        if not m.available or m.status == "skipped":
            continue
        if m.failed:
            failed += 1
        elif not m.searchable or (
            searched is not None and (m.source, m.relative_path, m.sha256) not in searched
        ):
            waiting += 1
    return Coverage(waiting, failed)


def unread_cause(subject: str, status: str | None, changed: bool, error: str | None) -> str:
    """Why a found file that isn't searchable has no text to read, to follow the file's name."""
    if status == "failed":
        return f"couldn't be read: {error}"
    if status == "skipped":
        return f"isn't read: {error}"
    what = "changed since it was indexed" if changed else "isn't indexed yet"
    return f"{what} — connect its source if it is unplugged, then run `groundly index {subject}`"


class InvalidSourceName(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"invalid source name {name!r}: use letters, digits, - and _")


class SourceNameTaken(ValueError):
    def __init__(self, subject: str, name: str) -> None:
        super().__init__(f"source name {name} is taken in {subject} — pass --name <other>")


class SourceNested(ValueError):
    def __init__(self, folder: Path, other: "Source", *, inside: bool) -> None:
        relation = "inside" if inside else "contains"
        super().__init__(f"{folder} {relation} source {other.name} ({other.path})")


class CopyFromElsewhere(ValueError):
    def __init__(self, subject: str, name: str) -> None:
        super().__init__(
            f"{subject} already has a copy named {name}, and Groundly has no record that it "
            f"holds only this folder — pass `--name {name}` to replace it, or `--name <other>` "
            "to keep both"
        )


class SourceIsCopied(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"{name} is a copied source — run "
            f"`groundly index <subject> <folder> --copy --name {name}` to refresh it"
        )


class SourceIsLinked(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"{name} is a linked folder — it cannot become a copy")


class FolderNotAbsolute(ValueError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} is not an absolute path — pass the folder's full path")


class FolderNotFound(LookupError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"no folder at {path} — check the path")


class FolderOverlapsHome(ValueError):
    def __init__(self, path: Path, home: Path) -> None:
        super().__init__(
            f"{path} overlaps Groundly's own folder {home} — link a course folder outside it"
        )


class NotAFolder(ValueError):
    def __init__(self, path: Path, subject: str) -> None:
        super().__init__(
            f"{path} is a file — link its folder: groundly index {subject} {path.parent}"
        )


def _set_aside(what: str, subject: str, error: OSError) -> str:
    """The cause by its kind alone: the error's own text holds paths."""
    kind = (
        "the disk is full"
        if error.errno == errno.ENOSPC
        else errno.errorcode.get(error.errno or 0, "an I/O error")
    )
    return (
        f"{what} is set aside: it could not be put back ({kind}) — run `groundly stop`, then "
        f"`groundly start` to bring it back, before you import or index {subject} again"
    )


class ReplacedSubjectSetAside(OSError):
    """A replace failed and could not put the old subject back: the next start does."""

    def __init__(self, subject: str, error: OSError) -> None:
        subject = short_name(subject)
        super().__init__(_set_aside(subject, subject, error))


class ReplacedCopySetAside(OSError):
    """A swap failed and could not put the old copy back: the next start does."""

    def __init__(self, subject: str, source: str, error: OSError) -> None:
        super().__init__(_set_aside(f"the copy of {source} in {subject}", subject, error))


class AlreadyHere(RuntimeError):
    """A restore's name is taken. A course is restored only under its own name, so nothing here
    advises another."""

    def __init__(self, subject: str, asked: str) -> None:
        if subject == asked:
            super().__init__(
                f"{short_name(subject)} is already here — run `groundly restore <folder> "
                f"{short_name(subject)} --replace`, which asks first"
            )
        else:
            super().__init__(
                f"{short_name(subject)} is already here and differs from {short_name(asked)} only "
                f"in case, so {short_name(asked)} can't be restored beside it"
            )


class LeftoverSubjectData(RuntimeError):
    def __init__(self, folder: Path) -> None:
        super().__init__(
            f"{_short_path(folder)} holds data from an earlier development build of Groundly — "
            "remove that folder first"
        )


class SourcesFileInvalid(ValueError):
    def __init__(self, path: Path, entry: str, fault: str) -> None:
        super().__init__(f"{_short_path(path)}: {entry}: {fault}")
        self.path, self.entry, self.fault = path, entry, fault


# The faults whose own text a student may read. Any other error's text is never passed on: a
# database error quotes SQL, and a file system error names paths.
_NAMED_FAULTS = (InvalidSubjectName, SourcesFileInvalid, StoreTooNew)


def broken(name: str, error: Exception) -> BrokenSubject | None:
    """How a course that could not be read is reported; None when it no longer exists."""
    if isinstance(error, SubjectNotFound):
        return None
    if isinstance(error, _NAMED_FAULTS):
        return BrokenSubject(name=name, error=str(error))
    logger.warning("reading a course failed: %s", type(error).__name__)
    return BrokenSubject(name=name, error=UNREADABLE)


@dataclass(frozen=True)
class Unreadable:
    """A course whose files could not be read at all; `broken()` says what may be told."""

    name: str
    error: Exception


class SourceName:
    @staticmethod
    def parse(raw: str) -> str:
        if not _NAME.fullmatch(raw):
            raise InvalidSourceName(raw)
        return raw

    @staticmethod
    def derive(folder: Path) -> str:
        name = re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9_-]", "-", folder.name))
        return name.strip("-_") or "source"


@dataclass(frozen=True)
class Source:
    name: str
    path: Path
    mode: Literal["linked", "copied"] = "linked"


@dataclass(frozen=True)
class Imported:
    """The bundle a subject was imported from: when and by which version it was written."""

    written_at: str
    groundly_version: str


@dataclass
class Manifest:
    name: str
    title: str | None
    created_at: str
    format: int = 1
    imported: Imported | None = None
    replaced: str | None = None  # the marker of the course that this one replaced


def _identity(folder: Path) -> tuple[int, int] | None:
    """The folder's (device, inode); None when it does not exist or cannot be read."""
    try:
        st = folder.stat()
    except OSError:
        return None
    return st.st_dev, st.st_ino


def within(folder: Path, ancestor: Path) -> bool:
    """`folder` is `ancestor` or below it, compared by file identity, so a case variant on a
    case-insensitive disk or a symlinked alias is still caught. False when either is gone."""
    wanted = _identity(ancestor)
    if wanted is None:
        return False
    resolved = folder.resolve()
    return any(_identity(p) == wanted for p in (resolved, *resolved.parents))


def check_link(
    existing: list[Source], folder: Path, name: str, subject: str = "this subject"
) -> None:
    """Refuse a name already used or a folder that nests with a linked one. Sources whose
    folder no longer exists are left out of the comparison."""
    for source in existing:
        if within(folder, source.path):
            raise SourceNested(folder, source, inside=True)
        if within(source.path, folder):
            raise SourceNested(folder, source, inside=False)
    if any(s.name == name for s in existing):
        raise SourceNameTaken(subject, name)


def failed_files(sources: Sequence[str], materials: Sequence[Material]) -> list[Material]:
    """The failed materials that a listed source's last scan still found, in source order,
    then by path."""
    return [
        m
        for name in sources
        for m in sorted(materials, key=lambda m: m.relative_path)
        if m.source == name and m.status == "failed" and m.available
    ]


@dataclass
class TreeNode:
    name: str
    kind: Literal["source", "folder", "file"]
    available: bool
    pages: int | None = None
    status: str | None = None
    children: list["TreeNode"] = field(default_factory=list)


def build_outline(sources: list[tuple[str, bool]], materials: list[Material]) -> list[TreeNode]:
    """One tree per listed source, in the given order: folders before files, each by name. It
    holds the files the last scan found, available when their source is; materials of unlisted
    sources are left out."""
    roots = []
    for name, available in sources:
        root = TreeNode(name, "source", available)
        folders: dict[tuple[str, ...], TreeNode] = {(): root}
        for m in materials:
            if m.source != name or not m.available:
                continue
            *parts, file = m.relative_path.split("/")
            for depth in range(1, len(parts) + 1):
                key = tuple(parts[:depth])
                if key not in folders:
                    folders[key] = TreeNode(key[-1], "folder", available)
                    folders[key[:-1]].children.append(folders[key])
            folders[tuple(parts)].children.append(
                TreeNode(file, "file", available, m.pages, m.status or "waiting")
            )
        for node in folders.values():
            node.children.sort(key=lambda c: (c.kind != "folder", c.name))
        roots.append(root)
    return roots


class CourseNames(Protocol):
    """What says whether a course's name is taken."""

    def leftover(self, subject: str) -> Path | None:
        """The subject's folder when it exists but holds no manifest."""
        ...

    def other_case(self, subject: str) -> str | None:
        """The registered subject that differs from this name only in case, when none has
        exactly it."""
        ...

    def manifest(self, subject: str) -> Manifest | None: ...


def refuse_taken(names: CourseNames, subject: str, replace: bool) -> Manifest | None:
    """Whether an import may take the name. Returns the manifest of the course it replaces,
    None when the name is free. Raises LeftoverSubjectData for a folder without a manifest,
    and SubjectExists for a course that differs only in case, or for one at the name unless
    `replace` is set and the name is its own spelling."""
    if (folder := names.leftover(subject)) is not None:
        raise LeftoverSubjectData(folder)
    if (other := names.other_case(subject)) is not None:
        raise SubjectExists(other, subject)
    manifest = names.manifest(subject)
    if manifest is not None:
        # A disk that ignores case finds another spelling's folder here: never replaced.
        name = own_spelling(subject, manifest.name)
        if not replace or name != subject:
            raise SubjectExists(name, subject)
    return manifest
