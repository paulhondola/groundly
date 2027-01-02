"""Export gathers a subject's rows and files into one bundle in staging. Import builds a subject
in staging from a bundle and renames it into place last."""

import asyncio
import contextlib
import errno
import hashlib
import secrets
import shutil
import threading
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from groundly_contracts.api import FileOutcome
from groundly_contracts.rag import (
    RagIndexedFile,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
)
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query
from opentelemetry import trace

from groundly_server.infra.threads import run_to_end
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagTimedOut, RagUnavailable
from groundly_server.modules.grounding import CitationNotFound, MapCounts, UnexportableEvidence
from groundly_server.modules.jobs import Job, JobFailed
from groundly_server.modules.sharing.domain import (
    DATA_ENTRIES,
    BackupFile,
    BackupList,
    BundleFile,
    BundleManifest,
    Entry,
    Exported,
    ExportGone,
    ExportPart,
    ExportSummary,
    ImportSummary,
    InvalidBundle,
    MaterialsUnavailable,
    Note,
    NotExportable,
    Pin,
    Prepared,
    SubjectStale,
    expected_entries,
    manifest_bytes,
    parse_parts,
    quoted,
    read_manifest,
    refuse_unimportable,
    sentence,
)
from groundly_server.modules.sharing.ports import (
    Admissions,
    Bundles,
    CitationCheck,
    CitationMarks,
    HistoryData,
    MapData,
    Passages,
    RestoreReader,
    SubjectFiles,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
    Coverage,
    Imported,
    Manifest,
    Material,
    SubjectBusy,
    SubjectExists,
    SubjectName,
    SubjectNotFound,
    coverage,
    own_spelling,
    refuse_taken,
)

_T = TypeVar("_T")


@query
@dataclass(frozen=True)
class GetExportInfo(Query[ExportSummary]):
    subject: str
    parts: str | None


@query
@dataclass(frozen=True)
class ExportBundle(Query[Exported]):
    subject: str
    parts: str | None


# How long a prepared bundle waits to be downloaded.
KEEP_SECONDS = 600.0


@command
@dataclass(frozen=True)
class PrepareExport(Command[Prepared]):
    subject: str
    parts: str | None


@command
@dataclass(frozen=True)
class TakeExport(Command[Exported]):
    id: str


def _remove(folder: Path) -> None:
    # What cannot be deleted now is cleared at the next start.
    shutil.rmtree(folder, ignore_errors=True)


def _kind(error: OSError) -> str:
    """An error is named by its kind alone: its own text holds paths."""
    return errno.errorcode.get(error.errno or 0, "an I/O error")


def _write_failure(subject: str, error: OSError) -> NotExportable:
    if error.errno == errno.ENOSPC:
        return NotExportable(subject, "the disk is full")
    return NotExportable(subject, f"the bundle could not be written: {_kind(error)}")


def _entries(folder: Path, parts: Sequence[str]) -> tuple[Entry, ...]:
    found = []
    for name in (name for part in parts for name in DATA_ENTRIES.get(part, ())):
        with (folder / name).open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        found.append(Entry(name, digest, (folder / name).stat().st_size))
    return tuple(found)


@dataclass(frozen=True)
class _Course:
    subject: str  # as the course spells it
    title: str | None
    index: str
    files: tuple[BundleFile, ...]
    passages: int
    left_out: Coverage


async def _course(subjects: SubjectFiles, admissions: Admissions, subject: str) -> _Course:
    """What the course's rows say of a bundle, or the refusal they already show. The caller holds
    the subject's admission."""
    manifest = subjects.manifest(subject)
    if manifest is None:
        raise SubjectNotFound(subject)
    # A disk that ignores case answers to any spelling.
    subject = own_spelling(subject, manifest.name)
    if (active := admissions.active(subject)) is not None:
        raise SubjectBusy(*active)
    course = await subjects.course(subject)
    materials = sorted(
        (m for m in course.materials if m.searchable), key=lambda m: (m.source, m.relative_path)
    )
    files = tuple(
        BundleFile(m.source, m.relative_path, m.sha256, m.size, m.pages) for m in materials
    )
    # A file name import refuses can still be indexed on this computer.
    refuse_unimportable(subject, files)
    return _Course(
        subject,
        manifest.title,
        course.index,
        files,
        sum(m.chunks for m in materials),
        coverage(course.materials),
    )


def _record(files: int, passages: int, size: int) -> None:
    span = trace.get_current_span()
    if span.is_recording():
        span.set_attribute("groundly.count", files)
        span.set_attribute("groundly.chunks", passages)
        span.set_attribute("groundly.bytes", size)
        span.set_attribute("groundly.outcome", "succeeded")


class GetExportInfoHandler:
    """Answers from the course's rows alone: it prepares nothing and asks RAG nothing. What only
    the data shows, such as an index that lost a file, the export itself refuses."""

    def __init__(self, subjects: SubjectFiles, map_data: MapData, admissions: Admissions) -> None:
        self._subjects = subjects
        self._map = map_data
        self._admissions = admissions

    async def handle(self, q: GetExportInfo) -> ExportSummary:
        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
        try:
            async with self._admissions.admission(subject):
                course = await _course(self._subjects, self._admissions, subject)
                mapped = "map" in parts
                bank = await self._map.counts(course.subject) if mapped else MapCounts(0, 0)
        except OSError as e:
            cause = f"the course could not be read: {_kind(e)}"
            raise NotExportable(subject, cause) from None
        size = sum(f.size for f in course.files)
        counts = {
            "materials": len(course.files),
            "index": course.passages,
            "map": bank.topics,
            "questions": bank.questions,
        }
        _record(len(course.files), course.passages, size)
        return ExportSummary(
            f"{course.subject}.groundly",
            course.subject,
            tuple(ExportPart(p, size if p == "materials" else None, counts[p]) for p in parts),
            sentence(course.subject, parts),
            course.left_out.waiting,
            course.left_out.failed,
        )


class ExportBundleHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        passages: Passages,
        admissions: Admissions,
        bundles: Bundles,
        marks: CitationMarks,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._passages = passages
        self._admissions = admissions
        self._bundles = bundles
        self._marks = marks

    async def handle(self, q: ExportBundle) -> Exported:
        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
        try:
            folder, bundle, roots, counts = await self._gather(subject, parts)
            # The admission is released: copying the files can take long.
            try:
                target = folder / f"{bundle.subject}.groundly"
                failed = await run_to_end(self._bundles.write, target, bundle, folder, roots)
                if failed:
                    raise MaterialsUnavailable(subject, failed)
                size = target.stat().st_size
            except BaseException:
                _remove(folder)
                raise
        except OSError as e:
            raise _write_failure(subject, e) from None
        _record(len(bundle.files), bundle.passages, size)
        marked, unread = (counts.marked, counts.unread) if counts else (0, 0)
        return Exported(target, target.name, size, partial(_remove, folder), marked, unread)

    async def _gather(
        self, subject: str, parts: tuple[str, ...]
    ) -> tuple[Path, BundleManifest, dict[str, Path], MapCounts | None]:
        """A new staging folder holding the data entries, the manifest and each source's folder,
        and what the map data counted, all read under the subject's admission. A refusal leaves no folder."""
        async with self._admissions.admission(subject):
            course = await _course(self._subjects, self._admissions, subject)
            subject, files = course.subject, course.files
            roots = {s.name: s.path for s in self._subjects.sources(subject)}
            folder = self._subjects.transfer("export")
            try:
                reply = await self._export_passages(subject, course.index, folder, files, parts)
                counts = None
                if "map" in parts:
                    marks = await self._marks.missing(subject, course.index)
                    try:
                        counts = await self._map.dump(subject, folder, parts, marks)
                    except UnexportableEvidence as e:
                        cause = f"{e} — leave map out with `--parts`"
                        raise NotExportable(subject, cause) from None
                bundle = BundleManifest(
                    subject=subject,
                    title=course.title,
                    parts=parts,
                    files=files,
                    entries=await run_to_end(_entries, folder, parts),
                    pin=Pin(reply.model, reply.revision, reply.dimensions) if reply else None,
                    representation=reply.representation if reply else None,
                    representation_kind=reply.kind if reply else None,
                    passages=reply.passages if reply else 0,
                    topics=counts.topics if counts else 0,
                    questions=counts.questions if counts else 0,
                    written_at=datetime.now(UTC).isoformat(),
                    groundly_version=VERSION,
                )
                try:
                    read_manifest(manifest_bytes(bundle))
                except InvalidBundle as e:
                    raise NotExportable(subject, str(e)) from None
            except BaseException:
                _remove(folder)
                raise
        return folder, bundle, roots, counts

    async def _export_passages(
        self,
        subject: str,
        index: str,
        folder: Path,
        files: Sequence[BundleFile],
        parts: Sequence[str],
    ) -> RagTransferExport | None:
        if "index" not in parts:
            return None
        reply = await self._passages.export_passages(
            RagTransferExportRequest(
                subject=subject,
                representation=index,
                folder=str(folder),
                files=[
                    RagIndexedFile(source=f.source, relative_path=f.relative_path, sha256=f.sha256)
                    for f in files
                ],
            )
        )
        if reply.stale:
            raise SubjectStale(subject, [f"{f.source}/{f.relative_path}" for f in reply.stale])
        return reply


class PreparedExports:
    """The bundles waiting for their one download, in memory only: what a stopped Core leaves
    in staging is cleared at the next start."""

    def __init__(self) -> None:
        self._waiting: dict[str, tuple[Exported, asyncio.TimerHandle]] = {}

    def keep(self, exported: Exported) -> Prepared:
        key = secrets.token_urlsafe(32)
        timer = asyncio.get_running_loop().call_later(KEEP_SECONDS, self._expire, key)
        self._waiting[key] = (exported, timer)
        return Prepared(key, exported.file_name, exported.size, exported.marked, exported.unread)

    def take(self, id: str) -> Exported:
        """Hand a bundle over once; whoever takes it closes it. Never suspends, so neither a
        second request nor the timer can get it too."""
        if (found := self._waiting.pop(id, None)) is None:
            raise ExportGone
        exported, timer = found
        timer.cancel()
        return exported

    def _expire(self, key: str) -> None:
        self._waiting.pop(key)[0].close()


class PrepareExportHandler:
    def __init__(self, export: ExportBundleHandler, prepared: PreparedExports) -> None:
        self._export = export
        self._prepared = prepared

    async def handle(self, cmd: PrepareExport) -> Prepared:
        return self._prepared.keep(await self._export.handle(ExportBundle(cmd.subject, cmd.parts)))


class TakeExportHandler:
    def __init__(self, prepared: PreparedExports) -> None:
        self._prepared = prepared

    async def handle(self, cmd: TakeExport) -> Exported:
        return self._prepared.take(cmd.id)


# A cancel RAG gets before it has registered the build is lost, so it is sent again this often.
_CANCEL_AGAIN_SECONDS = 0.5
# How long a cancelled import or backup waits for RAG. Its result is thrown away, so RAG is then
# stopped.
_CANCELLED_SECONDS = 30.0
# A cancel is noticed between two batches of recorded files.
_RECORDED_AT_ONCE = 500
# A stopping Core waits half a second for the job; a cancel to RAG must fit in that.
_STOPPING_SECONDS = 0.3


@query
@dataclass(frozen=True)
class GetImportInfo(Query[ImportSummary]):
    path: str
    name: str | None = None


@command
@dataclass(frozen=True)
class EnqueueImport(Command[Job]):
    path: str
    name: str | None = None
    replace: bool = False


@command
@dataclass(frozen=True)
class RunImportJob(Command[bool]):
    """Internal: the import job's work. True when it stopped on the cancel."""

    subject: str
    path: str
    replace: bool
    on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None
    cancel: asyncio.Event
    on_progress: Callable[[int, int], None]  # bytes extracted and in all, from another thread
    digest: str | None = None  # set for a restore: of the list at `path`, as it was shown


def _already_here(subjects: SubjectFiles, subject: str) -> AlreadyHere:
    here = subjects.other_case(subject)
    if here is None:
        manifest = subjects.manifest(subject)
        here = subject if manifest is None else own_spelling(subject, manifest.name)
    return AlreadyHere(here, subject)


def refuse_restore(subjects: SubjectFiles, subject: str, replace: bool) -> None:
    """`refuse_taken`, with a restore's own cause for a taken name."""
    try:
        refuse_taken(subjects, subject, replace)
    except SubjectExists:
        raise _already_here(subjects, subject) from None


def _listed_as_indexed(file: BundleFile) -> bool:
    return not isinstance(file, BackupFile) or file.indexed


def _without_bytes(file: BundleFile) -> bool:
    return isinstance(file, BackupFile) and file.missing is not None


def _target(manifest: BundleManifest, name: str | None) -> str:
    return SubjectName.parse(manifest.subject if name is None else name)


class GetImportInfoHandler:
    def __init__(self, subjects: SubjectFiles, map_data: MapData, bundles: Bundles) -> None:
        self._subjects = subjects
        self._map = map_data
        self._bundles = bundles

    async def handle(self, q: GetImportInfo) -> ImportSummary:
        bundle = await asyncio.to_thread(self._bundles.manifest, Path(q.path))
        target = _target(bundle, q.name)
        exists = self._subjects.manifest(target) is not None
        return ImportSummary(
            subject=bundle.subject,
            title=bundle.title,
            target=target,
            parts=bundle.parts,
            files=len(bundle.files),
            passages=bundle.passages,
            topics=bundle.topics,
            questions=bundle.questions,
            written_at=bundle.written_at,
            groundly_version=bundle.groundly_version,
            exists=exists,
            existing_questions=(await self._map.counts(target)).questions if exists else 0,
        )


class EnqueueImportHandler:
    def __init__(self, subjects: SubjectFiles, admissions: Admissions, bundles: Bundles) -> None:
        self._subjects = subjects
        self._admissions = admissions
        self._bundles = bundles

    async def handle(self, cmd: EnqueueImport) -> Job:
        """Refuse what the job would refuse, then queue it. Only the manifest is read."""
        bundle = await asyncio.to_thread(self._bundles.manifest, Path(cmd.path))
        target = _target(bundle, cmd.name)
        async with self._admissions.admission(target):
            refuse_taken(self._subjects, target, cmd.replace)
            if (active := self._admissions.active(target)) is not None:
                raise SubjectBusy(*active)
            return await self._admissions.enqueue_import(target, cmd.path, cmd.replace)


class _Stopped(Exception):
    """The job was cancelled before a step."""


def _check(cancel: asyncio.Event) -> None:
    if cancel.is_set():
        raise _Stopped


def _same(found: int, declared: int, what: str) -> None:
    if found != declared:
        raise InvalidBundle(f"bundle.json says {declared} {what}; the bundle holds {found}")


def _materials(
    manifest: BundleManifest, staged: Path, chunks: dict[tuple[str, str], int]
) -> list[Material]:
    now = datetime.now(UTC).isoformat()
    rows = []
    for f in manifest.files:
        file = staged / "materials" / f.source / f.relative_path
        indexed = _listed_as_indexed(f)
        copied = "materials" in manifest.parts and not _without_bytes(f)
        rows.append(
            Material(
                source=f.source,
                relative_path=f.relative_path,
                sha256=f.sha256,
                size=f.size,
                mtime_ns=file.stat().st_mtime_ns if copied else 0,
                status="indexed" if indexed else None,
                available=True,
                pages=f.pages,
                chunks=chunks[f.source, f.relative_path] if indexed else 0,
                error=None,
                indexed_at=now if indexed else None,
            )
        )
    return rows


def _record_import(manifest: BundleManifest, outcome: str) -> None:
    span = trace.get_current_span()
    if span.is_recording():
        span.set_attribute("groundly.count", len(manifest.files))
        span.set_attribute("groundly.chunks", manifest.passages)
        size = sum(size for _, size in expected_entries(manifest).values())
        span.set_attribute("groundly.bytes", size)
        span.set_attribute("groundly.outcome", outcome)


async def _stop_operation(passages: Passages, operation: str) -> None:
    # A cancel that fails is not the job's failure: the work is waited for either way.
    with contextlib.suppress(RagFailed, RagUnavailable, TimeoutError):
        async with asyncio.timeout(_STOPPING_SECONDS):
            await passages.cancel(operation)


async def _cancellable(
    passages: Passages,
    work: Coroutine[object, object, _T],
    cancel: asyncio.Event,
    ask: Callable[[], Awaitable[None]] | None = None,
) -> _T:
    """The result of `work`, which holds a request to RAG. After the cancel, `ask` is called
    again and again to have RAG end it. When the time is up, or the request ran out of its
    own, RAG is stopped and _Stopped raised. `work` is over on every way out."""
    loop = asyncio.get_running_loop()
    task = asyncio.ensure_future(work)
    cancelled = asyncio.ensure_future(cancel.wait())
    stopping = False  # from then on nothing is asked of RAG: that would start a new one
    try:
        await asyncio.wait([task, cancelled], return_when=asyncio.FIRST_COMPLETED)
        limit = loop.time() + _CANCELLED_SECONDS
        while not task.done() and not stopping:
            if loop.time() >= limit:
                stopping = True
                if not await passages.stop_now():
                    task.cancel()  # RAG is still starting, so the request was never sent
                await asyncio.wait([task])
                break
            if ask is not None:
                await ask()
            left = max(0.0, limit - loop.time())
            await asyncio.wait([task], timeout=min(_CANCEL_AGAIN_SECONDS, left))
        error = None if task.cancelled() else task.exception()
        if cancel.is_set() and not stopping and isinstance(error, RagTimedOut):
            stopping = True
            await passages.stop_now()
        if stopping:
            raise _Stopped
        return task.result()
    except asyncio.CancelledError:
        if ask is not None and not stopping:
            await ask()
        task.cancel()
        await asyncio.wait([task])
        raise
    finally:
        cancelled.cancel()


class RunImportJobHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        passages: Passages,
        admissions: Admissions,
        bundles: Bundles,
        citations: CitationCheck,
        history: HistoryData,
        restores: RestoreReader,
    ) -> None:
        self._history = history
        self._restores = restores
        self._subjects = subjects
        self._map = map_data
        self._passages = passages
        self._admissions = admissions
        self._bundles = bundles
        self._citations = citations

    async def handle(self, cmd: RunImportJob) -> bool:
        """Everything is built under a staging folder and placed last. A cancel or a failure
        removes the folder. When the task itself is cancelled, by a stopping Core, the folder
        stays for the next start: a thread may still be writing into it."""
        home = self._subjects.transfer("import")
        placing = stopping = False
        try:
            if cmd.digest is None:
                async with self._admissions.admission(cmd.subject):
                    manifest = await run_to_end(self._bundles.manifest, Path(cmd.path))
                    refuse_taken(self._subjects, cmd.subject, cmd.replace)
            else:
                # A backup's folder is never touched while a course is held.
                manifest = await run_to_end(self._restores.manifest, Path(cmd.path), cmd.digest)
                async with self._admissions.admission(cmd.subject):
                    refuse_restore(self._subjects, cmd.subject, cmd.replace)
            await self._build(cmd, home, manifest)
            async with self._admissions.admission(cmd.subject):
                _check(cmd.cancel)
                if cmd.replace:
                    name = cmd.subject
                    cause = f"the backup of {name} was stopped so that {name} could be replaced"
                    await self._admissions.end_backups(cmd.subject, cause)
                    _check(cmd.cancel)  # a cancel may have come during that wait
                placing = True
                await self._subjects.place(home, cmd.subject, cmd.replace)
            _record_import(manifest, "succeeded")
            return False
        except _Stopped:
            return True
        except SubjectExists:  # the placing asks too
            if cmd.digest is None:
                raise
            raise _already_here(self._subjects, cmd.subject) from None
        except asyncio.CancelledError:
            stopping = True
            raise
        finally:
            # A begun placing has run to its end, so what it left behind can go.
            if placing or not stopping:
                await run_to_end(_remove, home)

    async def _build(self, cmd: RunImportJob, home: Path, manifest: BundleManifest) -> None:
        subject, data = cmd.subject, home / "bundle"
        staged = home / "subjects" / subject
        _check(cmd.cancel)
        await self._extract(cmd, manifest, data, staged / "materials")
        _check(cmd.cancel)
        note = Imported(manifest.written_at, manifest.groundly_version)
        now = datetime.now(UTC).isoformat()
        sources = sorted({f.source for f in manifest.files})
        restored = None
        if cmd.digest is not None:
            # The one list this course may overwrite without asking.
            restored = Note().noted(cmd.digest, None, False).text()
        self._subjects.stage(
            home, Manifest(subject, manifest.title, now, imported=note), sources, restored
        )
        if cmd.digest is not None:
            # Also a source with nothing to copy: the next scan then finds its files gone.
            for source in sources:
                (staged / "materials" / source).mkdir(parents=True, exist_ok=True)
        topics = questions = highest_topic = highest_question = 0
        if "map" in manifest.parts:
            _check(cmd.cancel)
            counts = await self._map.load(
                home, subject, data, manifest.parts, manifest.representation
            )
            topics, questions = counts.topics, counts.questions
            highest_topic, highest_question = counts.highest_topic, counts.highest_question
        _same(topics, manifest.topics, "topics")
        _same(questions, manifest.questions, "questions")
        if isinstance(manifest, BackupList):
            _check(cmd.cancel)
            tests = await self._history.load(
                home,
                subject,
                data,
                highest_question=highest_question,
                highest_topic=highest_topic,
            )
            _same(tests, manifest.tests, "tests")
        chunks: dict[tuple[str, str], int] = {}
        if "index" in manifest.parts:
            _check(cmd.cancel)
            title, chunks = await self._index(cmd, home, manifest)
        elif cmd.digest is None:
            _same(0, manifest.passages, "passages")
            await self._record(cmd, manifest, None)
            return
        else:
            # Nothing to build; a restored course still records its index.
            assert manifest.representation is not None  # read_list
            _check(cmd.cancel)
            try:
                listed = await _cancellable(
                    self._passages,
                    self._passages.indexed(subject, manifest.representation),
                    cmd.cancel,
                )
            except (RagFailed, RagUnavailable):
                _check(cmd.cancel)  # a question that broke after the cancel was cancelled
                raise
            title = listed.title
        _same(sum(chunks.values()), manifest.passages, "passages")
        await self._record(cmd, manifest, chunks)
        _check(cmd.cancel)
        rows = _materials(manifest, staged, chunks)
        assert manifest.representation is not None  # read_manifest, with the index part
        mapped = topics > 0 or cmd.digest is not None
        await self._subjects.stage_materials(
            home, subject, manifest.representation, title, rows, mapped=mapped
        )
        if "map" in manifest.parts and "index" in manifest.parts:
            _check(cmd.cancel)
            await self._check_citations(cmd, home, manifest.representation)

    async def _extract(
        self, cmd: RunImportJob, manifest: BundleManifest, data: Path, materials: Path
    ) -> None:
        stopping = threading.Event()
        extraction = asyncio.ensure_future(
            run_to_end(
                self._bundles.extract if cmd.digest is None else self._restores.extract,
                Path(cmd.path),
                manifest,
                data,
                materials,
                lambda: stopping.is_set() or cmd.cancel.is_set(),
                cmd.on_progress,
            )
        )
        try:
            await asyncio.shield(extraction)
        except asyncio.CancelledError:
            stopping.set()  # so the wait for the thread is one entry long, not the bundle
            extraction.cancel()
            await asyncio.wait([extraction])
            raise

    async def _index(
        self, cmd: RunImportJob, home: Path, manifest: BundleManifest
    ) -> tuple[str, dict[tuple[str, str], int]]:
        """The preset's title, and the passages built for each listed file."""
        pin = manifest.pin
        assert pin is not None and manifest.representation_kind is not None  # read_manifest
        assert manifest.representation is not None  # read_manifest
        request = RagTransferBuildRequest(
            operation=uuid4().hex,
            home=str(home),
            subject=cmd.subject,
            representation=manifest.representation,
            folder=str(home / "bundle"),
            files=[
                RagIndexedFile(source=f.source, relative_path=f.relative_path, sha256=f.sha256)
                for f in manifest.files
                if _listed_as_indexed(f)
            ],
            model=pin.model,
            revision=pin.revision,
            dimensions=pin.dimensions,
            kind=manifest.representation_kind,
        )
        try:
            built = await _cancellable(
                self._passages,
                self._passages.build_index(request),
                cmd.cancel,
                lambda: _stop_operation(self._passages, request.operation),
            )
        except (RagFailed, RagUnavailable):
            _check(cmd.cancel)  # a build that broke after the cancel was cancelled
            raise
        _check(cmd.cancel)  # a cancel can reach RAG too late to show in its reply
        if built.cancelled:
            raise JobFailed("the index build was stopped before it finished")
        return built.title, {(f.source, f.relative_path): f.chunks for f in built.files}

    async def _record(
        self,
        cmd: RunImportJob,
        manifest: BundleManifest,
        chunks: dict[tuple[str, str], int] | None,
    ) -> None:
        if cmd.on_outcomes is None:
            return
        built = chunks or {}
        outcomes = [
            FileOutcome(
                source=f.source,
                relative_path=f.relative_path,
                status="skipped" if (f.source, f.relative_path) not in built else "indexed",
                pages=f.pages,
                chunks=built.get((f.source, f.relative_path), 0),
                error=None,
            )
            for f in manifest.files
        ]
        for start in range(0, len(outcomes), _RECORDED_AT_ONCE):
            _check(cmd.cancel)
            await cmd.on_outcomes(outcomes[start : start + _RECORDED_AT_ONCE])

    async def _check_citations(self, cmd: RunImportJob, home: Path, index: str) -> None:
        """Every current citation's text is on the page it names in the built index."""
        try:
            await _cancellable(
                self._passages,
                self._citations.check_import(
                    home,
                    cmd.subject,
                    index,
                    lambda: _check(cmd.cancel),
                    mark_missing=cmd.digest is not None,  # a restore's
                ),
                cmd.cancel,
            )
        except CitationNotFound as e:
            path = quoted(f"{e.source}/{e.relative_path}")
            raise InvalidBundle(
                f"a citation of {path} holds a text the bundle's index doesn't have on the page "
                "it names"
            ) from None
        except (RagFailed, RagUnavailable, IndexNotBuilt):
            _check(cmd.cancel)  # a lookup that broke after the cancel was cancelled
            raise
