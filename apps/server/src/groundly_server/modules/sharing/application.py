"""Export: a subject's rows and files gathered into one bundle in staging."""

import errno
import hashlib
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from groundly_contracts.rag import RagIndexedFile, RagTransferExport, RagTransferExportRequest
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Query, query
from opentelemetry import trace

from groundly_server.infra.threads import run_to_end
from groundly_server.modules.grounding import UnexportableEvidence
from groundly_server.modules.sharing.domain import (
    DATA_ENTRIES,
    REPRESENTATION,
    BundleFile,
    BundleManifest,
    Entry,
    Exported,
    ExportPart,
    ExportSummary,
    InvalidBundle,
    MaterialsUnavailable,
    NotExportable,
    Pin,
    SubjectStale,
    manifest_bytes,
    parse_parts,
    read_manifest,
    sentence,
)
from groundly_server.modules.sharing.ports import (
    Admissions,
    Bundles,
    MapData,
    Passages,
    SubjectFiles,
)
from groundly_server.modules.subjects import SubjectBusy, SubjectName, SubjectNotFound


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
    ) -> tuple[Path, BundleManifest, dict[str, Path]]:
        """A new staging folder holding the data entries, the manifest and each source's folder,
        all read under the subject's admission. A refusal leaves no folder."""
        async with self._admissions.admission(subject):
            manifest = self._subjects.manifest(subject)
            if manifest is None:
                raise SubjectNotFound(subject)
            if (active := self._admissions.active(subject)) is not None:
                raise SubjectBusy(subject, *active)
            materials = sorted(
                (
                    m
                    for m in await self._subjects.materials(subject)
                    if m.status == "indexed" and m.available
                ),
                key=lambda m: (m.source, m.relative_path),
            )
            roots = {s.name: s.path for s in self._subjects.sources(subject)}
            files = tuple(
                BundleFile(m.source, m.relative_path, m.sha256, m.size, m.pages) for m in materials
            )
            folder = self._subjects.transfer("export")
            try:
                reply = await self._export_passages(subject, folder, files, parts)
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
                try:
                    # A file name import refuses can still be indexed on this computer.
                    read_manifest(manifest_bytes(bundle))
                except InvalidBundle as e:
                    raise NotExportable(subject, str(e)) from None
            except BaseException:
                _remove(folder)
                raise
        return folder, bundle, roots

    async def _export_passages(
        self, subject: str, folder: Path, files: Sequence[BundleFile], parts: Sequence[str]
    ) -> RagTransferExport | None:
        if "index" not in parts:
            return None
        reply = await self._passages.export_passages(
            RagTransferExportRequest(
                subject=subject,
                representation=REPRESENTATION,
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


def _summary(bundle: BundleManifest) -> ExportSummary:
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
    )


class GetExportInfoHandler(_Export):
    async def handle(self, q: GetExportInfo) -> ExportSummary:
        parts, subject = parse_parts(q.parts), SubjectName.parse(q.subject)
        try:
            folder, bundle, _ = await self._gather(subject, parts)
        except OSError as e:
            raise _write_failure(subject, e) from None
        _remove(folder)
        summary = _summary(bundle)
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
            folder, bundle, roots = await self._gather(subject, parts)
            # The admission is released: copying the files can take long.
            try:
                target = folder / f"{subject}.groundly"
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
