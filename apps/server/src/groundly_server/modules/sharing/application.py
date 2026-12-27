"""Export gathers a subject's rows and files into one bundle in staging. Import builds a subject
in staging from a bundle and renames it into place last."""

import asyncio
import contextlib
import errno
import hashlib
import shutil
import threading
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

from groundly_contracts.api import FileOutcome
from groundly_contracts.rag import (
    RagIndexedFile,
    RagStagedPassagesRequest,
    RagTransferBuild,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
)
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query
from opentelemetry import trace

from groundly_server.infra.threads import run_to_end
from groundly_server.infra.workers import RagFailed, RagUnavailable
from groundly_server.modules.grounding import UnexportableEvidence
from groundly_server.modules.jobs import Job, JobFailed
from groundly_server.modules.sharing.domain import (
    DATA_ENTRIES,
    BundleFile,
    BundleManifest,
    Entry,
    Exported,
    ExportPart,
    ExportSummary,
    ImportSummary,
    InvalidBundle,
    MaterialsUnavailable,
    NotExportable,
    Pin,
    SubjectStale,
    expected_entries,
    manifest_bytes,
    parse_parts,
    read_manifest,
    refuse_unimportable,
    sentence,
)
from groundly_server.modules.sharing.ports import (
    Admissions,
    Bundles,
    MapData,
    Passages,
    SubjectFiles,
)
from groundly_server.modules.subjects import (
    Coverage,
    Imported,
    LeftoverSubjectData,
    Manifest,
    Material,
    SubjectBusy,
    SubjectExists,
    SubjectName,
    SubjectNotFound,
    coverage,
    own_spelling,
)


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


def _remove(folder: Path) -> None:
    # What cannot be deleted now is cleared at the next start.
    shutil.rmtree(folder, ignore_errors=True)


def _write_failure(subject: str, error: OSError) -> NotExportable:
    """By its kind alone: the error's own text holds paths."""
    if error.errno == errno.ENOSPC:
        return NotExportable(subject, "the disk is full")
    kind = errno.errorcode.get(error.errno or 0, "an I/O error")
    return NotExportable(subject, f"the bundle could not be written: {kind}")


def _entries(folder: Path, parts: Sequence[str]) -> tuple[Entry, ...]:
    found = []
    for name in (name for part in parts for name in DATA_ENTRIES.get(part, ())):
        with (folder / name).open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        found.append(Entry(name, digest, (folder / name).stat().st_size))
    return tuple(found)


class _Export:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        passages: Passages,
        admissions: Admissions,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._passages = passages
        self._admissions = admissions

    async def _gather(
        self, subject: str, parts: tuple[str, ...]
    ) -> tuple[Path, BundleManifest, dict[str, Path], Coverage]:
        """A new staging folder holding the data entries, the manifest, each source's folder and
        the count of files left out, all read under the subject's admission. A refusal leaves
        no folder."""
        async with self._admissions.admission(subject):
            manifest = self._subjects.manifest(subject)
            if manifest is None:
                raise SubjectNotFound(subject)
            # A disk that ignores case answers to any spelling.
            subject = own_spelling(subject, manifest.name)
            if (active := self._admissions.active(subject)) is not None:
                raise SubjectBusy(*active)
            course = await self._subjects.course(subject)
            rows = course.materials
            materials = sorted(
                (m for m in rows if m.searchable), key=lambda m: (m.source, m.relative_path)
            )
            roots = {s.name: s.path for s in self._subjects.sources(subject)}
            files = tuple(
                BundleFile(m.source, m.relative_path, m.sha256, m.size, m.pages) for m in materials
            )
            folder = self._subjects.transfer("export")
            try:
                reply = await self._export_passages(subject, course.index, folder, files, parts)
                counts = None
                if "map" in parts:
                    try:
                        counts = await self._map.dump(subject, folder, parts)
                    except UnexportableEvidence as e:
                        cause = f"{e} — leave map out with `--parts`"
                        raise NotExportable(subject, cause) from None
                bundle = BundleManifest(
                    subject=subject,
                    title=manifest.title,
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
                # A file name import refuses can still be indexed on this computer.
                refuse_unimportable(subject, files)
                try:
                    read_manifest(manifest_bytes(bundle))
                except InvalidBundle as e:
                    raise NotExportable(subject, str(e)) from None
            except BaseException:
                _remove(folder)
                raise
        return folder, bundle, roots, coverage(rows)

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


def _record(bundle: BundleManifest, size: int) -> None:
    span = trace.get_current_span()
    if span.is_recording():
        span.set_attribute("groundly.count", len(bundle.files))
        span.set_attribute("groundly.chunks", bundle.passages)
        span.set_attribute("groundly.bytes", size)
        span.set_attribute("groundly.outcome", "succeeded")


def _summary(bundle: BundleManifest, left_out: Coverage) -> ExportSummary:
    counts = {
        "materials": len(bundle.files),
        "index": bundle.passages,
        "map": bundle.topics,
        "questions": bundle.questions,
    }
    sizes = {e.path: e.size for e in bundle.entries}
    parts = tuple(
        ExportPart(
            part,
            sum(f.size for f in bundle.files)
            if part == "materials"
            else sum(sizes[path] for path in DATA_ENTRIES[part]),
            counts[part],
        )
        for part in bundle.parts
    )
    return ExportSummary(
        f"{bundle.subject}.groundly",
        bundle.subject,
        parts,
        sentence(bundle.subject, bundle.parts),
        left_out.waiting,
        left_out.failed,
    )


class GetExportInfoHandler(_Export):
    async def handle(self, q: GetExportInfo) -> ExportSummary:
        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
        try:
            folder, bundle, _, left_out = await self._gather(subject, parts)
        except OSError as e:
            raise _write_failure(subject, e) from None
        _remove(folder)
        summary = _summary(bundle, left_out)
        _record(bundle, sum(p.size for p in summary.parts))
        return summary


class ExportBundleHandler(_Export):
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        passages: Passages,
        admissions: Admissions,
        bundles: Bundles,
    ) -> None:
        super().__init__(subjects, map_data, passages, admissions)
        self._bundles = bundles

    async def handle(self, q: ExportBundle) -> Exported:
        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
        try:
            folder, bundle, roots, _ = await self._gather(subject, parts)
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
        _record(bundle, size)
        return Exported(target, target.name, size, partial(_remove, folder))


# A cancel RAG gets before it has registered the build is lost, so it is sent again this often.
_CANCEL_AGAIN_SECONDS = 0.5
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
    on_outcome: Callable[[FileOutcome], Awaitable[None]] | None
    cancel: asyncio.Event


def _target(manifest: BundleManifest, name: str | None) -> str:
    return SubjectName.parse(manifest.subject if name is None else name)


def _refuse_taken(subjects: SubjectFiles, subject: str, replace: bool) -> None:
    if (folder := subjects.leftover(subject)) is not None:
        raise LeftoverSubjectData(folder)
    if (other := subjects.other_case(subject)) is not None:
        raise SubjectExists(other, subject)
    manifest = subjects.manifest(subject)
    if manifest is not None:
        # A disk that ignores case finds another spelling's folder here: never replaced.
        name = own_spelling(subject, manifest.name)
        if not replace or name != subject:
            raise SubjectExists(name, subject)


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
            existing_questions=await self._map.question_count(target) if exists else 0,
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
            _refuse_taken(self._subjects, target, cmd.replace)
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
        rows.append(
            Material(
                source=f.source,
                relative_path=f.relative_path,
                sha256=f.sha256,
                size=f.size,
                mtime_ns=file.stat().st_mtime_ns if "materials" in manifest.parts else 0,
                status="indexed",
                available=True,
                pages=f.pages,
                chunks=chunks[f.source, f.relative_path],
                error=None,
                indexed_at=now,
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


class RunImportJobHandler:
    def __init__(
        self,
        subjects: SubjectFiles,
        map_data: MapData,
        passages: Passages,
        admissions: Admissions,
        bundles: Bundles,
    ) -> None:
        self._subjects = subjects
        self._map = map_data
        self._passages = passages
        self._admissions = admissions
        self._bundles = bundles

    async def handle(self, cmd: RunImportJob) -> bool:
        """Everything is built under a staging folder and placed last. A cancel or a failure
        removes the folder. When the task itself is cancelled, by a stopping Core, the folder
        stays for the next start: a thread may still be writing into it."""
        home = self._subjects.transfer("import")
        placing = stopping = False
        try:
            async with self._admissions.admission(cmd.subject):
                manifest = await run_to_end(self._bundles.manifest, Path(cmd.path))
                _refuse_taken(self._subjects, cmd.subject, cmd.replace)
            await self._build(cmd, home, manifest)
            async with self._admissions.admission(cmd.subject):
                _check(cmd.cancel)
                placing = True
                await self._subjects.place(home, cmd.subject, cmd.replace)
            _record_import(manifest, "succeeded")
            return False
        except _Stopped:
            return True
        except asyncio.CancelledError:
            stopping = True
            raise
        finally:
            # A begun placing has run to its end, so what it left behind can go.
            if placing or not stopping:
                shutil.rmtree(home, ignore_errors=True)

    async def _build(self, cmd: RunImportJob, home: Path, manifest: BundleManifest) -> None:
        subject, data = cmd.subject, home / "bundle"
        staged = home / "subjects" / subject
        _check(cmd.cancel)
        await self._extract(cmd, manifest, data, staged / "materials")
        _check(cmd.cancel)
        note = Imported(manifest.written_at, manifest.groundly_version)
        now = datetime.now(UTC).isoformat()
        self._subjects.stage(
            home,
            Manifest(subject, manifest.title, now, imported=note),
            sorted({f.source for f in manifest.files}),
        )
        files = {(f.source, f.relative_path): f.sha256 for f in manifest.files}
        topics = questions = 0
        if "map" in manifest.parts:
            _check(cmd.cancel)
            counts = await self._map.load(
                home, subject, data, manifest.parts, files, manifest.representation
            )
            topics, questions = counts.topics, counts.questions
        _same(topics, manifest.topics, "topics")
        _same(questions, manifest.questions, "questions")
        if "index" not in manifest.parts:
            _same(0, manifest.passages, "passages")
            await self._record(cmd, manifest, None)
            return
        _check(cmd.cancel)
        title, chunks = await self._index(cmd, home, manifest)
        _same(sum(chunks.values()), manifest.passages, "passages")
        await self._record(cmd, manifest, chunks)
        _check(cmd.cancel)
        rows = _materials(manifest, staged, chunks)
        assert manifest.representation is not None  # read_manifest, with the index part
        await self._subjects.stage_materials(
            home, subject, manifest.representation, title, rows, mapped=topics > 0
        )
        if "map" in manifest.parts:
            _check(cmd.cancel)
            await self._check_citations(cmd, home, manifest.representation, files)

    async def _extract(
        self, cmd: RunImportJob, manifest: BundleManifest, data: Path, materials: Path
    ) -> None:
        stopping = threading.Event()
        extraction = asyncio.ensure_future(
            run_to_end(
                self._bundles.extract,
                Path(cmd.path),
                manifest,
                data,
                materials,
                lambda: stopping.is_set() or cmd.cancel.is_set(),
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
            ],
            model=pin.model,
            revision=pin.revision,
            dimensions=pin.dimensions,
            kind=manifest.representation_kind,
        )
        built = await self._cancellable(request, cmd.cancel)
        _check(cmd.cancel)  # a cancel can reach RAG too late to show in its reply
        if built.cancelled:
            raise JobFailed("the index build was stopped before it finished")
        return built.title, {(f.source, f.relative_path): f.chunks for f in built.files}

    async def _stop_build(self, operation: str) -> None:
        # A cancel that fails is not the job's failure: the build is waited for either way.
        with contextlib.suppress(RagFailed, RagUnavailable, TimeoutError):
            async with asyncio.timeout(_STOPPING_SECONDS):
                await self._passages.cancel(operation)

    async def _cancellable(
        self, request: RagTransferBuildRequest, cancel: asyncio.Event
    ) -> RagTransferBuild:
        build = asyncio.ensure_future(self._passages.build_index(request))
        cancelled = asyncio.ensure_future(cancel.wait())
        try:
            await asyncio.wait([build, cancelled], return_when=asyncio.FIRST_COMPLETED)
            while not build.done():
                await self._stop_build(request.operation)
                await asyncio.wait([build], timeout=_CANCEL_AGAIN_SECONDS)
            return build.result()
        except asyncio.CancelledError:
            await self._stop_build(request.operation)
            build.cancel()
            await asyncio.wait([build])
            raise
        finally:
            cancelled.cancel()

    async def _record(
        self,
        cmd: RunImportJob,
        manifest: BundleManifest,
        chunks: dict[tuple[str, str], int] | None,
    ) -> None:
        if cmd.on_outcome is None:
            return
        for f in manifest.files:
            await cmd.on_outcome(
                FileOutcome(
                    source=f.source,
                    relative_path=f.relative_path,
                    status="skipped" if chunks is None else "indexed",
                    pages=f.pages,
                    chunks=0 if chunks is None else chunks[f.source, f.relative_path],
                    error=None,
                )
            )

    async def _check_citations(
        self, cmd: RunImportJob, home: Path, index: str, files: dict[tuple[str, str], str]
    ) -> None:
        """Every current citation names a passage of the built index, with its text and page."""
        async for batch in self._map.citations(home, cmd.subject, files):
            _check(cmd.cancel)
            reply = await self._passages.staged_passages(
                RagStagedPassagesRequest(
                    home=str(home),
                    subject=cmd.subject,
                    representation=index,
                    handles=list(dict.fromkeys(c.handle for c in batch)),
                )
            )
            held = {
                p.handle: (p.source, p.relative_path, p.sha256, p.text, p.page)
                for p in reply.passages
            }
            for c in batch:
                if held.get(c.handle) != (c.source, c.relative_path, c.sha256, c.text, c.page):
                    raise InvalidBundle(
                        f"a citation of {c.source}/{c.relative_path} names a passage the "
                        "bundle's index does not hold with that text on that page"
                    )
