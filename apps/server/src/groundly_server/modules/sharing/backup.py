"""Backing up: each course by itself into a folder, as a list and the files it names.

The request compares a course's rows with the list in the folder and queues a job only when
something has to be written. The folder and the sources are never touched while a course is
held."""

import asyncio
import contextlib
import errno
import hashlib
import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import BinaryIO, Literal, TypeVar
from uuid import uuid4

from groundly_contracts.api import FileOutcome
from groundly_contracts.keyfiles import is_key_file
from groundly_contracts.rag import RagIndexedFile, RagTransferExport, RagTransferExportRequest
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query
from opentelemetry import trace

from groundly_server.infra.data_lines import LineFault
from groundly_server.infra.threads import run_to_end
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.grounding import MapCounts, UnexportableEvidence
from groundly_server.modules.jobs import CoreStopping, Job
from groundly_server.modules.sharing.application import (
    _CANCEL_AGAIN_SECONDS,
    _STOPPING_SECONDS,
    _check,
    _kind,
    _remove,
    _Stopped,
    refuse_restore,
)
from groundly_server.modules.sharing.domain import (
    HISTORY_ENTRY,
    BackupChanged,
    BackupFile,
    BackupFolderFailed,
    BackupList,
    BackupStopped,
    Chosen,
    Entry,
    Held,
    Indexed,
    InvalidBundle,
    Missing,
    Note,
    NotExportable,
    OtherCopy,
    OtherList,
    Pin,
    SourceGone,
    SourceUnreadable,
    Stored,
    SubjectStale,
    list_digest,
    manifest_bytes,
    quoted,
    read_list,
    read_note,
    readable_list,
    refuse_unimportable,
    stored_files,
)
from groundly_server.modules.sharing.ports import (
    Admissions,
    BackupFolders,
    HistoryData,
    MapData,
    Passages,
    SubjectFiles,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
    LeftoverSubjectData,
    Manifest,
    Material,
    SourcesFileInvalid,
    SubjectBusy,
    SubjectName,
    SubjectNotFound,
)

_T = TypeVar("_T")
_CHUNK = 1 << 20
_PROGRESS = ("map", "questions")
State = Literal["job", "unchanged", "busy", "other", "failed"]


class BackupFailed(RuntimeError):
    """Why one course can't be backed up; its text is the whole cause."""


# Failures whose sentence already names the cause.
BACKUP_CAUSES = (
    BackupFailed,
    BackupFolderFailed,
    InvalidBundle,
    LineFault,
    NotExportable,
    SubjectStale,
    SubjectNotFound,
    SourcesFileInvalid,
    UnexportableEvidence,
    IndexNotBuilt,
    RagFailed,
    RagUnavailable,
)


def backup_fault(error: Exception) -> str:
    """Any other failure, by its kind alone: its own text can hold paths or course text."""
    if isinstance(error, OSError):
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            return "the disk is full"
        return f"the backup failed: {_kind(error)}"
    return f"the backup failed ({type(error).__name__})"


def _without_folder(error: SourcesFileInvalid) -> str:
    """Its own text names the file by its path, and a reply holds none but the request's."""
    course, file = error.path.parent.name, error.path.name
    return (
        f"the {file} of {course} is not valid ({error.entry}) — "
        f"run `groundly index {course}` for the detail"
    )


def backup_cause(error: Exception) -> str:
    """What the student is told of a course's failure, in an answer or a job."""
    if isinstance(error, SourcesFileInvalid):
        return _without_folder(error)
    if not isinstance(error, BACKUP_CAUSES):
        return backup_fault(error)
    # The refusals a backup shares with export.
    return str(error).replace("cannot be exported", "cannot be backed up", 1)


def _again(subject: str) -> str:
    return (
        f"another copy of {subject} appeared in the folder meanwhile — run `groundly backup` again"
    )


@dataclass(frozen=True)
class CourseBackup:
    subject: str
    state: State
    job: Job | None = None
    cause: str | None = None
    other: OtherCopy | None = None
    missing: tuple[tuple[str, str], ...] = ()  # files, each with its reason
    key_files: tuple[str, ...] = ()  # key and credentials files, left out
    skipped: tuple[tuple[str, str | None], ...] = ()  # what indexing skips, left out
    unread: tuple[str, ...] = ()  # sources without any row, whose files the backup lacks


@dataclass(frozen=True)
class BackupReport:
    courses: tuple[CourseBackup, ...]
    left: tuple[str, ...]  # folders of the backup with a list and no course here


@command
@dataclass(frozen=True)
class BackUp(Command[BackupReport]):
    folder: str
    confirmed: Mapping[str, str]  # course -> digest of the list that may be overwritten


@command
@dataclass(frozen=True)
class RunBackupJob(Command[bool]):
    """Internal: the backup job's work. True when it stopped on the cancel."""

    subject: str
    folder: str
    created_at: str
    confirmed: str | None
    on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]]
    cancel: asyncio.Event
    on_progress: Callable[[int, int], None]


# What a course's rows give.


@dataclass(frozen=True)
class _Course:
    manifest: Manifest
    index: str
    recorded: bool
    materials: tuple[Material, ...]
    roots: Mapping[str, Path]  # each source's folder

    @property
    def files(self) -> list[Material]:
        """The files a backup lists. Nothing else is ever done with a key file."""
        return sorted(
            (
                m
                for m in self.materials
                if m.available and m.status != "skipped" and not is_key_file(m.relative_path)
            ),
            key=lambda m: (m.source, m.relative_path),
        )

    @property
    def searchable(self) -> list[Material]:
        return [m for m in self.files if m.searchable]

    @property
    def fingerprint(self) -> str:
        rows = [(m.source, m.relative_path, m.sha256, m.indexed_at) for m in self.searchable]
        return hashlib.sha256(json.dumps([self.index, rows]).encode()).hexdigest()

    def answer(self, subject: str) -> CourseBackup:
        """What every "job" and "unchanged" answer names: key files, skipped files and sources
        never read. Its state is for the caller to set."""
        found = [(f"{m.source}/{m.relative_path}", m) for m in self.materials if m.available]
        keys = [path for path, m in found if is_key_file(m.relative_path)]
        skipped = [
            (path, m.error)
            for path, m in found
            if m.status == "skipped" and not is_key_file(m.relative_path)
        ]
        return CourseBackup(
            subject,
            "job",
            key_files=tuple(sorted(keys)),
            skipped=tuple(sorted(skipped)),
            unread=tuple(sorted(set(self.roots) - {m.source for m in self.materials})),
        )

    def refuse_empty(self) -> None:
        name = self.manifest.name
        if not self.materials and not self.roots:
            raise BackupFailed(f"{name} holds nothing to back up")
        if not self.recorded:
            raise BackupFailed(
                f"no file of {name} has been read yet — run `groundly index {name}`, "
                "then back up again"
            )


async def _read(subjects: SubjectFiles, subject: str) -> _Course:
    """The caller holds the course."""
    manifest = subjects.manifest(subject)
    if manifest is None:
        raise SubjectNotFound(subject)
    course = await subjects.course(subject)
    roots = {s.name: s.path for s in subjects.sources(subject)}
    return _Course(manifest, course.index, course.recorded, tuple(course.materials), roots)


# The list.


def _entry(folder: Path, name: str) -> Entry:
    with (folder / name).open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    return Entry(name, digest, (folder / name).stat().st_size)


def _data_entries(folder: Path) -> tuple[Entry, ...]:
    """The map's, the bank's and the history's files, as they were dumped into `folder`."""
    names = (
        "map/topics.jsonl",
        "map/evidence.jsonl",
        "questions/questions.jsonl",
        "questions/evidence.jsonl",
        HISTORY_ENTRY,
    )
    return tuple(_entry(folder, name) for name in names)


def _marks(held: Held, note: Note) -> dict[tuple[str, str, str], Missing]:
    """The missing files of a list this course wrote itself. Another's say nothing here."""
    if held.listed is None or not note.wrote(held.digest):
        return {}
    return {
        (f.source, f.relative_path, f.sha256): f.missing for f in held.listed.files if f.missing
    }


def _listed_files(
    course: _Course, missing: Callable[[Material], Missing | None]
) -> tuple[BackupFile, ...]:
    return tuple(
        BackupFile(
            source=m.source,
            relative_path=m.relative_path,
            sha256=m.sha256,
            size=m.size,
            pages=m.pages if m.searchable else None,
            indexed=m.searchable,
            missing=missing(m),
        )
        for m in course.files
    )


def _list(
    course: _Course,
    files: tuple[BackupFile, ...],
    data: tuple[Entry, ...],
    index: Indexed | None,
    counts: MapCounts,
    tests: int,
) -> BackupList:
    indexed = ("index",) if index else ()
    return BackupList(
        subject=course.manifest.name,
        title=course.manifest.title,
        parts=("materials", *indexed, *_PROGRESS, "progress"),
        files=files,
        entries=(*(index.entries if index else ()), *data),
        pin=index.pin if index else None,
        representation=course.index,
        representation_kind=index.kind if index else None,
        passages=index.passages if index else 0,
        topics=counts.topics,
        questions=counts.questions,
        written_at=datetime.now(UTC).isoformat(),
        groundly_version=VERSION,
        tests=tests,
    )


def _present(held: Held, sha256: str, size: int) -> bool:
    return held.names.get(sha256) == size


def _held_index(course: _Course, note: Note, held: Held) -> Indexed | None:
    """The index the folder already holds for these rows."""
    index = note.index
    if index is None or index.fingerprint != course.fingerprint:
        return None
    return index if all(_present(held, e.sha256, e.size) for e in index.entries) else None


def _same(new: BackupList, held: Held) -> bool:
    return (
        held.listed is not None and replace(new, written_at=held.listed.written_at) == held.listed
    )


# A file and whether it can be copied now.


def _can_be_had(folders: BackupFolders, root: Path, file: BackupFile) -> bool:
    try:
        with folders.open_source(root, file.relative_path) as stream:
            if file.missing == "unreadable":
                while stream.read(_CHUNK):  # nothing of it is kept
                    pass
    except (SourceGone, SourceUnreadable, OSError):
        return False
    return True


def _as_it_began(
    course: _Course, note: Note, held: Held
) -> tuple[dict[tuple[str, str, str], Missing], Indexed | None]:
    """The marks that count and the index the folder holds for these rows. Blocking."""
    return _marks(held, note), _held_index(course, note, held) if course.searchable else None


def _built(
    course: _Course,
    missing: Mapping[tuple[str, str, str], Missing],
    data: tuple[Entry, ...],
    index: Indexed | None,
    counts: MapCounts,
    tests: int,
) -> tuple[BackupList, bytes]:
    """The new list and its bytes, which a restore will read. Blocking."""
    files = _listed_files(course, lambda m: missing.get((m.source, m.relative_path, m.sha256)))
    new = _list(course, files, data, index, counts, tests)
    refuse_unimportable(new.subject, new.files)
    raw = manifest_bytes(new)
    read_list(raw)
    return new, raw


def _stored(listed: BackupList) -> dict[str, int] | None:
    """None for another copy's list that gives one file two sizes."""
    try:
        return stored_files(listed)
    except InvalidBundle:
        return None


@dataclass(frozen=True)
class _Replacing:
    """What the new list does to the one in the folder."""

    needed: Mapping[str, int]
    equal: bool  # the folder's list gives the same rows, so it stays
    digest: str  # of the list that is there afterwards
    replaced: Mapping[str, int] | None  # the names of the list in the folder, if known


def _replacing(new: BackupList, raw: bytes, held: Held) -> _Replacing:
    """Blocking."""
    equal = _same(new, held)
    digest = held.digest if equal else list_digest(raw)
    assert digest is not None
    replaced = None if held.listed is None else _stored(held.listed)
    return _Replacing(stored_files(new), equal, digest, replaced)


# The request side of a restore. Each course by itself; the job is an import's.

_RESTORE_CAUSES = (
    AlreadyHere,
    BackupChanged,
    BackupFailed,
    BackupFolderFailed,
    InvalidBundle,
    LeftoverSubjectData,
    SourcesFileInvalid,
    SubjectBusy,
)


def _restore_cause(error: Exception) -> str:
    """By its kind alone unless its sentence already names the cause."""
    if isinstance(error, SourcesFileInvalid):
        return _without_folder(error)
    if isinstance(error, _RESTORE_CAUSES):
        return str(error)
    if isinstance(error, OSError):
        return f"the restore failed: {_kind(error)}"
    return f"the restore failed ({type(error).__name__})"


@dataclass(frozen=True)
class RestorableCourse:
    """A course in a backup, read from its list alone, or why it can't be restored."""

    subject: str  # the folder's name: data, like every name in a backup
    cause: str | None = None
    digest: str | None = None
    written_at: str | None = None
    size: int = 0  # the bytes of the course files that are in the backup
    files: int = 0
    questions: int = 0
    tests: int = 0
    missing: tuple[tuple[str, str], ...] = ()  # files the backup lacks, each with its reason
    exists: bool = False
    existing_questions: int | None = 0  # of the course here; None if they can't be read
    existing_tests: int | None = 0


@dataclass(frozen=True)
class RestoreInfo:
    courses: tuple[RestorableCourse, ...]


@query
@dataclass(frozen=True)
class GetRestoreInfo(Query[RestoreInfo]):
    folder: str


@dataclass(frozen=True)
class CourseRestore:
    subject: str
    job: Job | None = None
    cause: str | None = None


@dataclass(frozen=True)
class RestoreReport:
    courses: tuple[CourseRestore, ...]


@command
@dataclass(frozen=True)
class Restore(Command[RestoreReport]):
    folder: str
    courses: Sequence[Chosen]


def _course_name(name: str) -> str:
    try:
        return SubjectName.parse(name)
    except ValueError:
        raise BackupFailed(f"{quoted(name)} is not a course's name") from None


def _is_course_name(name: str) -> bool:
    try:
        SubjectName.parse(name)
    except ValueError:
        return False
    return True


async def _readable(count: Awaitable[int]) -> int | None:
    """A damaged course here is the one to replace, so not reading it refuses nothing."""
    try:
        return await count
    except CoreStopping:
        raise
    except Exception:  # noqa: BLE001 - the question before replacing says it can't be read
        return None


class GetRestoreInfoHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        history: HistoryData,
        folders: BackupFolders,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._history = history
        self._folders = folders

    async def handle(self, q: GetRestoreInfo) -> RestoreInfo:
        folder, found = await run_to_end(self._folders.locate, Path(q.folder))
        courses = []
        for entry in found:
            # A drive's own folder, such as Synology's '@eaDir', is no course of the backup.
            if not (entry.link or entry.listed or _is_course_name(entry.name)):
                continue
            try:
                if entry.link:
                    raise BackupFailed(
                        f"{quoted(entry.name)[1:-1]} in the backup folder is a link — Groundly "
                        "doesn't follow it"
                    )
                course = await self._course(folder, _course_name(entry.name))
            except CoreStopping:
                raise
            except Exception as error:  # noqa: BLE001 - one course never stops another
                course = RestorableCourse(entry.name, cause=_restore_cause(error))
            if course is not None:
                courses.append(course)
        return RestoreInfo(tuple(courses))

    async def _course(self, folder: Path, subject: str) -> RestorableCourse | None:
        held = await run_to_end(self._folders.held, folder, subject)
        if held.digest is None and not held.names:
            return None  # nothing of a backup but what a cut left
        listed = await run_to_end(readable_list, held, subject)
        # What no yes could restore over is the course's cause, and nothing is asked about it.
        refuse_restore(self._subjects, subject, replace=True)
        here = self._subjects.manifest(subject) is not None
        questions: int | None = 0
        tests: int | None = 0
        if here:
            questions = await _readable(self._question_count(subject))
            tests = await _readable(self._history.count(subject))
        return RestorableCourse(
            subject,
            digest=held.digest,
            written_at=listed.written_at,
            size=sum(f.size for f in listed.files if f.missing is None),
            files=len(listed.files),
            questions=listed.questions,
            tests=listed.tests,
            missing=tuple(
                (f"{f.source}/{f.relative_path}", f.missing) for f in listed.files if f.missing
            ),
            exists=here,
            existing_questions=questions,
            existing_tests=tests,
        )

    async def _question_count(self, subject: str) -> int:
        return (await self._map.counts(subject)).questions


class RestoreHandler:
    def __init__(
        self, subjects: SubjectFiles, admissions: Admissions, folders: BackupFolders
    ) -> None:
        self._subjects = subjects
        self._admissions = admissions
        self._folders = folders

    async def handle(self, cmd: Restore) -> RestoreReport:
        folder, _ = await run_to_end(self._folders.locate, Path(cmd.folder))
        courses = []
        for chosen in cmd.courses:
            try:
                courses.append(await self._course(folder, chosen))
            except CoreStopping:
                raise
            except Exception as error:  # noqa: BLE001 - one course never stops another
                courses.append(CourseRestore(chosen.subject, cause=_restore_cause(error)))
        return RestoreReport(tuple(courses))

    async def _course(self, folder: Path, chosen: Chosen) -> CourseRestore:
        subject = _course_name(chosen.subject)
        held = await run_to_end(self._folders.held, folder, subject)
        if held.digest != chosen.digest:
            raise BackupChanged(subject)
        await run_to_end(readable_list, held, subject)
        async with self._admissions.admission(subject):
            refuse_restore(self._subjects, subject, chosen.replace)
            if (active := self._admissions.active(subject)) is not None:
                raise SubjectBusy(*active)
            job = await self._admissions.enqueue_import(
                subject, str(folder / subject), chosen.replace, digest=chosen.digest
            )
        return CourseRestore(subject, job=job)


class BackUpHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        history: HistoryData,
        admissions: Admissions,
        folders: BackupFolders,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._history = history
        self._admissions = admissions
        self._folders = folders

    async def handle(self, cmd: BackUp) -> BackupReport:
        closed = self._subjects.linked_folders()
        folder = await run_to_end(self._folders.check, Path(cmd.folder), closed)
        await run_to_end(self._folders.prepare, folder)
        names = self._subjects.names()
        found = await run_to_end(self._folders.courses, folder)
        answers = []
        for name in names:
            other_case = next(
                (f.name for f in found if f.name != name and f.name.casefold() == name.casefold()),
                None,
            )
            try:
                if other_case is not None:
                    raise BackupFailed(
                        f"the backup folder holds {quoted(other_case)}, which differs from "
                        f"{name} only in case — rename or remove it there"
                    )
                subject = SubjectName.parse(name)
                answers.append(await self._course(folder, subject, cmd.confirmed.get(name)))
            except CoreStopping:
                raise
            except Exception as error:  # noqa: BLE001 - one course never stops another
                answers.append(CourseBackup(name, "failed", cause=backup_cause(error)))
        here = {name.casefold() for name in names}
        left = tuple(f.name for f in found if f.listed and f.name.casefold() not in here)
        return BackupReport(tuple(answers), left)

    async def _course(self, folder: Path, subject: str, confirmed: str | None) -> CourseBackup:
        staging = self._subjects.transfer("backup")
        try:
            async with self._admissions.admission(subject):
                course = await _read(self._subjects, subject)
                named = course.answer(subject)
                job = await self._admissions.backup_of(subject, str(folder), confirmed)
                if job is not None:
                    return replace(named, job=job)
                if self._admissions.reading(subject):
                    return replace(named, state="busy")
                course.refuse_empty()
                note = read_note(self._subjects.backup_note(subject) or "")
                counts = await self._map.dump(subject, staging, _PROGRESS)
                tests = await self._history.dump(subject, staging, counts.highest_topic)
            # The course is released: the folder and the sources can be slow.
            held = await run_to_end(self._folders.held, folder, subject)
            missing, unchanged = await run_to_end(
                self._compare, course, note, held, staging, counts, tests
            )
            if unchanged:
                return replace(named, state="unchanged", missing=missing)
            async with self._admissions.admission(subject):
                manifest = self._subjects.manifest(subject)
                if manifest is None or manifest.created_at != course.manifest.created_at:
                    fate = "removed" if manifest is None else "replaced"
                    raise BackupFailed(f"{subject} was {fate} during its backup")
                job = await self._admissions.backup_of(subject, str(folder), confirmed)
                if job is None:
                    if self._admissions.reading(subject):
                        return replace(named, state="busy")
                    # Read again: a job that ended meanwhile has noted the list it wrote.
                    note = read_note(self._subjects.backup_note(subject) or "")
                    digest = held.digest
                    if digest is not None and not note.owns(digest) and digest != confirmed:
                        listed = held.listed
                        other = OtherCopy(
                            digest,
                            listed.written_at if listed else None,
                            listed.questions if listed else None,
                            listed.tests if listed else None,
                        )
                        return replace(named, state="other", other=other)
                    job = await self._admissions.enqueue_backup(
                        subject, str(folder), manifest.created_at, confirmed
                    )
                return replace(named, job=job)
        finally:
            await run_to_end(_remove, staging)

    def _compare(
        self,
        course: _Course,
        note: Note,
        held: Held,
        staging: Path,
        counts: MapCounts,
        tests: int,
    ) -> tuple[tuple[tuple[str, str], ...], bool]:
        """The missing files of the list the rows give, and whether the folder holds it already.
        Blocking."""
        data = _data_entries(staging)
        marks = _marks(held, note)
        files = _listed_files(
            course,
            lambda m: (
                None
                if _present(held, m.sha256, m.size)
                else marks.get((m.source, m.relative_path, m.sha256))
            ),
        )
        index = _held_index(course, note, held) if course.searchable else None
        new = _list(course, files, data, index, counts, tests)
        refuse_unimportable(course.manifest.name, files)
        missing = tuple((f"{f.source}/{f.relative_path}", f.missing) for f in files if f.missing)
        return missing, self._unchanged(course, note, held, new)

    def _unchanged(self, course: _Course, note: Note, held: Held, new: BackupList) -> bool:
        """The rows give the list in the folder, all it names is there, nothing of a cut is left
        and no missing file can be had. Blocking."""
        listed = held.listed
        if listed is None or not _same(new, held):
            return False
        needed = stored_files(listed)
        if held.temporary or any(not _present(held, n, size) for n, size in needed.items()):
            return False
        assert held.digest is not None
        kept = note.kept(held.digest)
        if kept is not None and not set(held.names) <= set(needed) | set(kept):
            return False
        return not any(
            f.missing not in (None, "changed")
            and f.source in course.roots
            and _can_be_had(self._folders, course.roots[f.source], f)
            for f in new.files
        )


class RunBackupJobHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        history: HistoryData,
        passages: Passages,
        admissions: Admissions,
        folders: BackupFolders,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._history = history
        self._passages = passages
        self._admissions = admissions
        self._folders = folders

    async def handle(self, cmd: RunBackupJob) -> bool:
        staging = self._subjects.transfer("backup")
        stopping = False
        try:
            await self._run(cmd, staging)
            return False
        except _Stopped:
            return True
        except BackupStopped:
            if cmd.cancel.is_set():
                return True
            raise
        except asyncio.CancelledError:
            stopping = True  # a stopping Core: the staging is left to the next start
            raise
        finally:
            if not stopping:
                await run_to_end(_remove, staging)

    @contextlib.asynccontextmanager
    async def _holding(self, cmd: RunBackupJob) -> AsyncIterator[None]:
        """The course's admission, not waited for past the cancel: `end_backups` is called by
        whoever holds it."""
        admission = self._admissions.admission(cmd.subject)
        entering = asyncio.ensure_future(admission.__aenter__())
        cancelled = asyncio.ensure_future(cmd.cancel.wait())
        entered = False
        try:
            await asyncio.wait([entering, cancelled], return_when=asyncio.FIRST_COMPLETED)
            _check(cmd.cancel)
            await entering
            entered = True
            yield
        finally:
            cancelled.cancel()
            if not entered:
                entering.cancel()
                await asyncio.wait([entering])
                entered = not entering.cancelled() and entering.exception() is None
            if entered:
                await admission.__aexit__(None, None, None)

    async def _rows(self, cmd: RunBackupJob, first: _Course | None) -> _Course:
        """The course as it is now, or what ends the job. The caller holds the course."""
        subject = cmd.subject
        manifest = self._subjects.manifest(subject)
        if manifest is None or manifest.created_at != cmd.created_at:
            fate = "removed" if manifest is None else "replaced"
            raise BackupFailed(f"{subject} was {fate} during its backup")
        now = await _read(self._subjects, subject)
        if first is not None and now.index != first.index:
            raise BackupFailed(
                f"the index of {subject} was switched during its backup — its earlier backup stays"
            )
        # An import reads nothing of the course again, and it may still fail.
        if await self._admissions.importing(subject):
            raise BackupFailed(
                f"{subject} is being replaced by an import — its earlier backup stays"
            )
        if self._admissions.reading(subject) or (
            first is not None and now.materials != first.materials
        ):
            raise BackupFailed(
                f"{subject} was read again during its backup — its earlier backup stays"
            )
        return now

    async def _threaded(self, cmd: RunBackupJob, work: Callable[[Callable[[], bool]], _T]) -> _T:
        """Blocking work that asks its `stop`: the cancel, or a stopping Core."""
        stopping = threading.Event()
        running = asyncio.ensure_future(
            run_to_end(work, lambda: stopping.is_set() or cmd.cancel.is_set())
        )
        try:
            return await asyncio.shield(running)
        except asyncio.CancelledError:
            stopping.set()
            running.cancel()
            await asyncio.wait([running])
            raise

    async def _run(self, cmd: RunBackupJob, staging: Path) -> None:
        subject, folder = cmd.subject, Path(cmd.folder)
        held = await run_to_end(self._folders.held, folder, subject)
        async with self._holding(cmd):
            course = await self._rows(cmd, None)
            course.refuse_empty()
            note = read_note(self._subjects.backup_note(subject) or "")
        await run_to_end(
            lambda: refuse_unimportable(subject, _listed_files(course, lambda m: None))
        )
        await self._clear_leftovers(cmd, held, note)
        # The marks count as they stood when the job began.
        marks, index = await run_to_end(_as_it_began, course, note, held)
        if course.searchable and index is None:
            index = await self._export(cmd, course, staging)
        async with self._holding(cmd):
            course = await self._rows(cmd, course)  # the title may have changed
            counts = await self._map.dump(subject, staging, _PROGRESS)
            tests = await self._history.dump(subject, staging, counts.highest_topic)
        data = await run_to_end(_data_entries, staging)
        copy = partial(self._copy, cmd, course, staging, data, index, held, marks)
        missing, written = await self._threaded(cmd, copy)
        _check(cmd.cancel)
        new, raw = await run_to_end(_built, course, missing, data, index, counts, tests)
        if missing:
            await cmd.on_outcomes(
                [
                    FileOutcome(
                        source=source,
                        relative_path=path,
                        status="failed",
                        pages=None,
                        chunks=0,
                        error=reason,
                    )
                    for (source, path, _), reason in sorted(missing.items())
                ]
            )
        await self._publish(cmd, course, new, raw, index)
        span = trace.get_current_span()
        if span.is_recording():
            span.set_attribute("groundly.count", len(new.files))
            span.set_attribute("groundly.bytes", written)
            span.set_attribute("groundly.outcome", "succeeded")

    async def _clear_leftovers(self, cmd: RunBackupJob, held: Held, note: Note) -> None:
        """What a cut left goes before anything is written: on a full disk it would stand in
        the way of the very backup that cleans it up. Another copy's list keeps its own."""
        digest = held.digest
        if not held.temporary or not (
            digest is None or note.owns(digest) or digest == cmd.confirmed
        ):
            return
        delete = partial(
            self._folders.delete, Path(cmd.folder), cmd.subject, held.temporary, digest
        )
        try:
            await self._threaded(cmd, delete)
        except OtherList:
            raise BackupFailed(_again(cmd.subject)) from None

    async def _export(self, cmd: RunBackupJob, course: _Course, staging: Path) -> Indexed:
        """RAG writes the passages of the searchable files into `staging`."""
        operation = uuid4().hex
        request = RagTransferExportRequest(
            subject=cmd.subject,
            representation=course.index,
            folder=str(staging),
            files=[
                RagIndexedFile(source=m.source, relative_path=m.relative_path, sha256=m.sha256)
                for m in course.searchable
            ],
            operation=operation,
        )
        reply, error = None, None
        try:
            reply = await self._cancellable(request, cmd.cancel)
        except Exception as failure:  # noqa: BLE001 - raised again, unless the course says more
            error = failure
        _check(cmd.cancel)
        if reply is None or reply.stale or reply.cancelled:
            # What ends the job names the cause better than what RAG said of it.
            async with self._holding(cmd):
                await self._rows(cmd, course)
            if error is not None:
                raise error
            assert reply is not None
            if reply.stale:
                raise SubjectStale(
                    cmd.subject, [f"{f.source}/{f.relative_path}" for f in reply.stale]
                )
            raise BackupFailed(
                f"the backup of {cmd.subject} gave way to other work on its index — run "
                "`groundly backup` again"
            )
        names = ("index/passages.jsonl", "index/vectors.f32")
        entries = await run_to_end(lambda: tuple(_entry(staging, name) for name in names))
        pin = Pin(reply.model, reply.revision, reply.dimensions)
        fingerprint = await run_to_end(lambda: course.fingerprint)
        return Indexed(fingerprint, entries, pin, reply.kind, reply.passages)

    async def _stop_export(self, operation: str) -> None:
        with contextlib.suppress(RagFailed, RagUnavailable, TimeoutError):
            async with asyncio.timeout(_STOPPING_SECONDS):
                await self._passages.cancel(operation)

    async def _cancellable(
        self, request: RagTransferExportRequest, cancel: asyncio.Event
    ) -> RagTransferExport:
        assert request.operation is not None
        export = asyncio.ensure_future(self._passages.export_passages(request))
        cancelled = asyncio.ensure_future(cancel.wait())
        try:
            await asyncio.wait([export, cancelled], return_when=asyncio.FIRST_COMPLETED)
            while not export.done():
                await self._stop_export(request.operation)
                await asyncio.wait([export], timeout=_CANCEL_AGAIN_SECONDS)
            return export.result()
        except asyncio.CancelledError:
            await self._stop_export(request.operation)
            export.cancel()
            await asyncio.wait([export])
            raise
        finally:
            cancelled.cancel()

    def _copy(
        self,
        cmd: RunBackupJob,
        course: _Course,
        staging: Path,
        data: tuple[Entry, ...],
        index: Indexed | None,
        held: Held,
        marks: Mapping[tuple[str, str, str], Missing],
        stop: Callable[[], bool],
    ) -> tuple[dict[tuple[str, str, str], Missing], int]:
        """Store each needed name the folder lacks. Returns the files that are missing, each
        with its reason, and the bytes written. Blocking."""
        folder, subject = Path(cmd.folder), cmd.subject
        entries = (*(index.entries if index else ()), *data)
        same: dict[str, list[Material]] = {}
        for m in course.files:
            same.setdefault(m.sha256, []).append(m)
        needed = {e.sha256: e.size for e in entries} | {s: f[0].size for s, f in same.items()}
        total = sum(size for s, size in needed.items() if not _present(held, s, size))
        done = written = shown = 0

        def wrote(count: int) -> None:
            nonlocal shown
            shown = max(shown, done + count)  # never falls when another equal file is tried
            cmd.on_progress(shown, total)

        def store(sha256: str, size: int, source: Callable[[], BinaryIO]) -> Stored:
            return self._folders.store(folder, subject, sha256, size, source, stop, wrote)

        for entry in entries:
            if _present(held, entry.sha256, entry.size):
                continue
            # A reused index has no file here: `open` fails, and the job says so.
            result = store(entry.sha256, entry.size, partial(open, staging / entry.path, "rb"))
            if result != "stored":
                raise BackupFailed(f"the backup of {subject} could not copy {entry.path}")
            done += entry.size
            written += entry.size
        missing: dict[tuple[str, str, str], Missing] = {}
        for sha256, files in same.items():
            size = files[0].size
            if _present(held, sha256, size):
                continue
            reasons: dict[tuple[str, str, str], Missing] = {}
            for m in files:
                key = (m.source, m.relative_path, m.sha256)
                if marks.get(key) == "changed":
                    reasons[key] = "changed"
                    continue
                root = course.roots.get(m.source)
                if root is None:
                    reasons[key] = "gone"
                    continue
                if not root.is_dir():
                    reasons[key] = "unplugged"
                    continue
                source = partial(self._folders.open_source, root, m.relative_path)
                result = store(sha256, m.size, source)
                if result == "stored":
                    done += size
                    written += size
                    break
                # Asked again: the source can go while its file is read.
                gone = result != "changed" and not root.is_dir()
                reasons[key] = "unplugged" if gone else result
            else:
                missing |= reasons
        return missing, written

    async def _publish(
        self,
        cmd: RunBackupJob,
        course: _Course,
        new: BackupList,
        raw: bytes,
        index: Indexed | None,
    ) -> None:
        """The note, then the list, then the files neither the new list nor the replaced one
        names."""
        subject, folder, confirmed = cmd.subject, Path(cmd.folder), cmd.confirmed
        held = await run_to_end(self._folders.held, folder, subject)
        change = await run_to_end(_replacing, new, raw, held)
        needed, equal, digest, replaced = (
            change.needed,
            change.equal,
            change.digest,
            change.replaced,
        )
        async with self._holding(cmd):
            await self._rows(cmd, course)
            note = read_note(self._subjects.backup_note(subject) or "")
            if held.digest is not None and not note.owns(held.digest) and held.digest != confirmed:
                raise BackupFailed(_again(subject))
            if any(not _present(held, n, size) for n, size in needed.items()):
                raise BackupFailed(
                    f"a file of the backup of {subject} went missing from the folder while it "
                    "was written — run `groundly backup` again"
                )
            if equal:
                kept = note.kept(digest)
            elif held.digest is None:
                kept = ()
            else:
                kept = None if replaced is None else tuple(sorted(set(replaced) - set(needed)))
            if confirmed is not None and confirmed == held.digest and not note.wrote(confirmed):
                note = note.noted(confirmed, None, False)
            note = replace(note.noted(digest, kept, True), index=index)
            write = self._subjects.write_backup_note
            await run_to_end(write, subject, cmd.created_at, note.text())
        # Read before the list goes in: what may be deleted once it has.
        allowed = {item.digest for item in note.lists} | ({confirmed} if confirmed else set())
        keep: Collection[str] | None
        if equal:
            keep = None if kept is None else set(needed) | set(kept)
        elif held.digest is None:
            keep = set(needed)
        else:
            keep = None if replaced is None else set(needed) | set(replaced)
        stale = [] if keep is None else [n for n in held.names if n not in keep]

        def finish(stop: Callable[[], bool]) -> None:
            if not equal:
                self._folders.replace_list(folder, subject, raw, allowed, stop)
            self._folders.delete(folder, subject, [*held.temporary, *stale], digest, stop)

        try:
            await self._threaded(cmd, finish)
        except OtherList:
            raise BackupFailed(_again(subject)) from None
