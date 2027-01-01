"""Subjects and their sources: link a folder, list, title, remove and outline subjects."""

import asyncio
import os
import threading
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from groundly_contracts.api import (
    FailedFile,
    IndexInfo,
    IndexList,
    OutlineNode,
    Removed,
    SourceInfo,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
)
from groundly_contracts.rag import RagIndexedFile
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.threads import run_to_end
from groundly_server.infra.workers import IndexNotBuilt, IndexRefused
from groundly_server.modules.subjects.domain import (
    CourseFiles,
    CourseIndex,
    FolderNotAbsolute,
    FolderNotFound,
    FolderOverlapsHome,
    IndexChanged,
    IndexNotFound,
    IndexNotSearchable,
    InvalidSourceName,
    InvalidSubjectName,
    LeftoverSubjectData,
    Manifest,
    Material,
    NotAFolder,
    NothingSearchable,
    Source,
    SourceIsCopied,
    SourceIsLinked,
    SourceName,
    SourceNameTaken,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectBusy,
    SubjectName,
    SubjectNotFound,
    Unreadable,
    broken,
    build_outline,
    check_link,
    coverage,
    failed_files,
    own_spelling,
    within,
)
from groundly_server.modules.subjects.ports import (
    ActiveJobs,
    MapPresence,
    MaterialFiles,
    MaterialUnreadable,
    RagAdmin,
    SubjectRegistry,
    SubjectStore,
    SwitchLookup,
)

# ponytail: one process-wide lock around every read-modify-write of manifest.json and
# sources.toml; it holds because one Core process is the only writer. A second writer process
# would need a file lock.
REGISTRY_WRITE = threading.Lock()


async def _source_presence(sources: Sequence[Source]) -> dict[Source, bool]:
    """Probe exactly the listed source paths off the event loop: an unplugged network drive
    can hang a directory check."""
    return {s: await asyncio.to_thread(os.path.isdir, s.path) for s in sources}


async def source_availability(registry: SubjectRegistry, subject: str) -> dict[str, bool]:
    return {
        s.name: present
        for s, present in (await _source_presence(registry.sources(subject))).items()
    }


def _manifest(registry: SubjectRegistry, subject: str) -> Manifest:
    manifest = registry.manifest(SubjectName.parse(subject))
    if manifest is None:
        raise SubjectNotFound(subject)
    return manifest


async def _info(
    registry: SubjectRegistry, store: SubjectStore, maps: MapPresence, manifest: Manifest
) -> SubjectInfo:
    presence = await _source_presence(registry.sources(manifest.name))
    materials = (await store.course(manifest.name)).materials
    unread = coverage(materials)
    return SubjectInfo(
        name=manifest.name,
        title=manifest.title,
        materials=sum(m.available for m in materials),
        indexed=any(m.searchable for m in materials),
        mapped=await maps.mapped(manifest.name),
        sources=[SourceInfo(name=s.name, available=a, mode=s.mode) for s, a in presence.items()],
        created_at=manifest.created_at,
        waiting=unread.waiting,
        failed=unread.failed,
    )


@dataclass(frozen=True)
class LinkResult:
    source: str
    created: bool


def link_source(
    registry: SubjectRegistry, subject: str, folder: Path, name: str | None, copy: bool = False
) -> LinkResult:
    """Record `folder` as a source of the subject, linked or copied, creating the subject when
    it is new. A folder already linked returns its source; a copy is found by its name,
    whatever folder is given, and the caller decides whether that folder may refresh it. A
    source never changes mode. Every refusal comes before anything is written, so a refused
    link creates nothing; no file is copied here.
    Blocking: call it off the event loop, under the subject's admission."""
    subject = SubjectName.parse(subject)
    if not folder.is_absolute():
        raise FolderNotAbsolute(folder)
    if os.path.isfile(folder):
        raise NotAFolder(folder, subject)
    if not os.path.isdir(folder):
        raise FolderNotFound(folder)
    home = registry.home
    if within(folder, home) or within(home, folder):
        raise FolderOverlapsHome(folder, home)
    target = folder.resolve()
    with REGISTRY_WRITE:
        manifest = registry.manifest(subject)
        if manifest is None and (leftover := registry.leftover(subject)) is not None:
            raise LeftoverSubjectData(leftover)
        existing = registry.sources(subject) if manifest is not None else []
        source_name = SourceName.parse(name) if name is not None else SourceName.derive(target)
        copies = [s.name for s in existing if s.mode == "copied"]
        if copy:
            if (found := next((s for s in existing if s.name == source_name), None)) is not None:
                if found.mode == "linked":
                    raise SourceIsLinked(source_name)
                return LinkResult(source_name, created=False)
            # Two copies differing only in case would share one folder on macOS.
            if source_name.casefold() in (c.casefold() for c in copies):
                raise SourceNameTaken(subject, source_name)
        else:
            if name in copies:
                raise SourceIsCopied(source_name)
            for source in existing:
                if _same_folder(source.path, target):
                    return LinkResult(source.name, created=False)
            if source_name in copies:
                raise SourceIsCopied(source_name)
        check_link(existing, target, source_name, subject=subject)
        if manifest is None:
            now = datetime.now(UTC).isoformat()
            registry.write_manifest(Manifest(subject, None, now))
        added = (
            Source(source_name, registry.copy_path(subject, source_name), "copied")
            if copy
            else Source(source_name, target)
        )
        registry.write_sources(subject, [*existing, added])
    return LinkResult(source_name, created=True)


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:  # a source folder that is gone is not this one
        return False


class SubjectCatalog:
    """Adapts the subject registry and store to the narrow ports other modules define."""

    def __init__(self, registry: SubjectRegistry, store: SubjectStore) -> None:
        self._registry = registry
        self._store = store

    def exists(self, subject: str) -> bool:
        return self._registry.manifest(subject) is not None

    def created(self, subject: str) -> str | None:
        manifest = self._registry.manifest(subject)
        return None if manifest is None else manifest.created_at

    def names(self) -> list[str]:
        """Sorted subject IDs currently registered in Core's catalog."""
        names: list[str] = []
        for entry in self._registry.manifests():
            if isinstance(entry, Manifest):
                names.append(entry.name)
                continue
            folder = entry.name if isinstance(entry, Unreadable) else entry.path.parent.name
            try:
                names.append(SubjectName.parse(folder))
            except InvalidSubjectName:
                continue
        return sorted(set(names))

    def faults(self) -> dict[str, Exception]:
        """By folder name, the courses whose own files the course list can't read."""
        found: dict[str, Exception] = {}
        for entry in self._registry.manifests():
            if isinstance(entry, SourcesFileInvalid):
                found[entry.path.parent.name] = entry
            elif isinstance(entry, Unreadable):
                found[entry.name] = entry.error
        return found

    def sources(self, subject: str) -> list[Source]:
        return self._registry.sources(subject)

    def linked_folders(self) -> list[Path]:
        """Groundly's home and every linked folder. A course whose sources can't be read is
        passed over: what the sandbox closes never is."""
        folders = [self._registry.home]
        for name in self.names():
            try:
                sources = self._registry.sources(name)
            except (SourcesFileInvalid, InvalidSourceName, OSError):
                continue
            folders += (s.path for s in sources if s.mode == "linked")
        return folders

    def backup_note(self, subject: str) -> str | None:
        return self._registry.backup_note(subject)

    def write_backup_note(self, subject: str, created_at: str, text: str) -> None:
        self._registry.write_backup_note(subject, created_at, text)

    def link(self, subject: str, folder: Path, name: str | None, copy: bool = False) -> LinkResult:
        return link_source(self._registry, subject, folder, name, copy)

    def transfer(self, prefix: str) -> Path:
        return self._registry.transfer(prefix)

    async def place_copy(self, subject: str, source: str, staged: Path) -> None:
        await run_to_end(self._registry.place_copy, subject, source, staged)

    def manifest(self, subject: str) -> Manifest | None:
        return self._registry.manifest(subject)

    def leftover(self, subject: str) -> Path | None:
        return self._registry.leftover(subject)

    def other_case(self, subject: str) -> str | None:
        return self._registry.other_case(subject)

    def stage(
        self,
        staged_home: Path,
        manifest: Manifest,
        sources: Sequence[str],
        backup_note: str | None = None,
    ) -> Path:
        """Write a staged subject's manifest and its sources, every one copied; returns its
        folder."""
        staged = self._registry.at(staged_home)
        staged.write_manifest(manifest)
        staged.write_sources(
            manifest.name,
            [Source(n, staged.copy_path(manifest.name, n), "copied") for n in sources],
        )
        if backup_note is not None:
            staged.write_backup_note(manifest.name, manifest.created_at, backup_note)
        return staged_home / "subjects" / manifest.name

    async def stage_materials(
        self,
        staged_home: Path,
        subject: str,
        index: str,
        title: str,
        materials: Sequence[Material],
        *,
        mapped: bool,
    ) -> None:
        """An imported course's rows and its index. With no file and no topic there is no index
        to record, and no subject.db is created for one."""
        if materials or mapped:
            store = self._store.at(staged_home)
            await store.record_import(subject, index, title, list(materials))

    async def place(self, staged_home: Path, subject: str, replace: bool) -> None:
        """Once begun it runs to its end. The caller holds the subject's admission."""
        await run_to_end(self._registry.place, staged_home, subject, replace)

    async def course(self, subject: str) -> CourseFiles:
        return await self._store.course(subject)

    async def reread(self, subject: str, course: CourseFiles) -> list[Material]:
        return await self._store.reread(subject, course)

    async def materials(self, subject: str, index: str) -> list[Material]:
        return await self._store.materials(subject, index)

    async def records(self, subject: str, index: str) -> bool:
        if not await asyncio.to_thread(self.exists, subject):
            return False
        return await self._store.records(subject, index)

    async def course_index(self, subject: str) -> CourseIndex | None:
        # A folder that isn't listed may still hold a subject.db.
        if not await asyncio.to_thread(self.exists, subject):
            return None
        return await self._store.course_index(subject)

    async def drop_removed(self, subject: str, removed: Collection[tuple[str, str]]) -> None:
        await self._store.drop_removed(subject, removed)

    async def save(self, subject: str, index: str, materials: list[Material]) -> None:
        await self._store.save(subject, index, materials)

    async def record_scan(
        self,
        subject: str,
        index: str,
        title: str,
        materials: list[Material],
        held: Collection[tuple[str, str, str]],
    ) -> None:
        await self._store.record_scan(subject, index, title, materials, held)

    async def source_availability(self, subject: str) -> dict[str, bool]:
        return await source_availability(self._registry, subject)

    async def source_presence(self, sources: Sequence[Source]) -> dict[Source, bool]:
        return await _source_presence(sources)


@query
@dataclass(frozen=True)
class ListSubjects(Query[SubjectList]):
    pass


class ListSubjectsHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore, maps: MapPresence) -> None:
        self._registry = registry
        self._store = store
        self._maps = maps

    async def handle(self, _query: ListSubjects) -> SubjectList:
        """A subject that cannot be read is named in `broken`; it never hides the others. One
        removed during the read is in neither list."""
        subjects, unread = [], []
        for entry in await asyncio.to_thread(self._registry.manifests):
            info, error = None, None
            if isinstance(entry, SourcesFileInvalid):
                name, error = entry.path.parent.name, entry
            elif isinstance(entry, Unreadable):
                name, error = entry.name, entry.error
            else:
                name = entry.name
                try:
                    info = await _info(self._registry, self._store, self._maps, entry)
                except Exception as failure:  # noqa: BLE001 - one course never hides the others
                    error = failure
            # A removed course's reads return empty rather than fail, so ask after every read.
            if not await asyncio.to_thread(self._registry.present, name):
                continue
            if info is not None:
                subjects.append(info)
            elif error is not None and (fault := broken(name, error)) is not None:
                unread.append(fault)
        return SubjectList(subjects=subjects, broken=unread)


def _index_info(index: CourseIndex, materials: list[Material]) -> IndexInfo:
    unread = coverage(materials)
    return IndexInfo(
        name=index.name,
        title=index.title,
        active=index.active,
        searchable=sum(m.searchable for m in materials),
        waiting=unread.waiting,
        failed=unread.failed,
    )


@query
@dataclass(frozen=True)
class ListIndexes(Query[IndexList]):
    subject: str


class ListIndexesHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore) -> None:
        self._registry = registry
        self._store = store

    async def handle(self, q: ListIndexes) -> IndexList:
        """From subject.db alone. A course that isn't listed has no index, even when its folder
        holds a subject.db."""
        subject = SubjectName.parse(q.subject)
        if await asyncio.to_thread(self._registry.manifest, subject) is None:
            return IndexList(items=[])
        items = [_index_info(index, files) for index, files in await self._store.indexes(subject)]
        return IndexList(items=items)


@command
@dataclass(frozen=True)
class SwitchIndex(Command[IndexInfo]):
    subject: str
    index: str


class SwitchIndexHandler:
    def __init__(
        self,
        registry: SubjectRegistry,
        store: SubjectStore,
        jobs: ActiveJobs,
        lookup: SwitchLookup,
    ) -> None:
        self._registry = registry
        self._store = store
        self._jobs = jobs
        self._lookup = lookup

    async def handle(self, cmd: SwitchIndex) -> IndexInfo:
        """RAG is asked before the admission, because starting it takes long. What it was asked
        about is checked again under the admission, which a removal, an import's placing, an
        export's reading and a deletion hold too."""
        manifest = await asyncio.to_thread(_manifest, self._registry, cmd.subject)
        subject = own_spelling(cmd.subject, manifest.name)
        await self._jobs.refuse_busy(subject, "index")
        listed = {i.name: (i, files) for i, files in await self._store.indexes(subject)}
        if cmd.index not in listed:
            raise IndexNotFound(subject, cmd.index, sorted(listed))
        index, materials = listed[cmd.index]
        file = next((m for m in materials if m.searchable), None)
        if file is None:
            raise NothingSearchable(subject, index.name)
        asked = RagIndexedFile(
            source=file.source, relative_path=file.relative_path, sha256=file.sha256
        )
        try:
            await self._lookup.before_switch(subject, index.name, asked)
        except IndexNotBuilt as exc:
            raise IndexNotSearchable(subject, index.name, None, index.active) from exc
        except IndexRefused as exc:
            raise IndexNotSearchable(subject, index.name, str(exc), index.active) from exc
        async with self._jobs.admission(subject):
            await self._jobs.refuse_busy(subject, "index")
            now = await asyncio.to_thread(_manifest, self._registry, subject)
            if now.created_at != manifest.created_at:
                raise IndexChanged(subject)
            return _index_info(*await self._store.switch(subject, index.name))


@command
@dataclass(frozen=True)
class SetTitle(Command[SubjectInfo]):
    subject: str
    title: str


class SetTitleHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore, maps: MapPresence) -> None:
        self._registry = registry
        self._store = store
        self._maps = maps

    def _set(self, subject: str, title: str) -> Manifest:
        with REGISTRY_WRITE:
            manifest = replace(_manifest(self._registry, subject), title=title)
            self._registry.write_manifest(manifest)
        return manifest

    async def handle(self, cmd: SetTitle) -> SubjectInfo:
        manifest = await asyncio.to_thread(self._set, cmd.subject, cmd.title)
        return await _info(self._registry, self._store, self._maps, manifest)


@command
@dataclass(frozen=True)
class RemoveSubject(Command[Removed]):
    subject: str


class RemoveSubjectHandler:
    def __init__(self, registry: SubjectRegistry, rag: RagAdmin, jobs: ActiveJobs) -> None:
        self._registry = registry
        self._rag = rag
        self._jobs = jobs

    def _exists(self, subject: str) -> bool:
        try:
            manifest = self._registry.manifest(subject)
        except (ValueError, TypeError, OSError):  # an unreadable manifest is still to remove
            return True
        return manifest is not None or self._registry.leftover(subject) is not None

    async def handle(self, cmd: RemoveSubject) -> Removed:
        """Refused while the subject has a queued or running job. The index goes first, so a
        refused drop leaves the subject whole. Only Groundly's own folder is deleted; no source
        path is resolved or opened."""
        subject = SubjectName.parse(cmd.subject)
        # Under the subject's admission no job can be queued, linked or retried for it, so
        # none can reach the RAG service between this check and the removal.
        async with self._jobs.admission(subject):
            if (active := self._jobs.active(subject)) is not None:
                raise SubjectBusy(*active)
            if not await asyncio.to_thread(self._exists, subject):
                raise SubjectNotFound(subject)
            cause = f"the backup of {subject} was stopped so that {subject} could be removed"
            await self._jobs.end_backups(subject, cause)
            await self._rag.drop(subject)
            await asyncio.to_thread(self._remove, subject)
        return Removed(subject=subject)

    def _remove(self, subject: str) -> None:
        with REGISTRY_WRITE:
            self._registry.remove(subject)


@command
@dataclass(frozen=True)
class DeleteIndex(Command[IndexList]):
    subject: str
    index: str


class DeleteIndexHandler:
    def __init__(
        self,
        registry: SubjectRegistry,
        store: SubjectStore,
        rag: RagAdmin,
        jobs: ActiveJobs,
    ) -> None:
        self._registry = registry
        self._store = store
        self._rag = rag
        self._jobs = jobs

    async def handle(self, cmd: DeleteIndex) -> IndexList:
        """The admission is held through all three steps, so no job starts and no switch lands
        between them. Stopped after any of them, the index holds nothing searchable, and the same
        command finishes the work."""
        manifest = await asyncio.to_thread(_manifest, self._registry, cmd.subject)
        subject = own_spelling(cmd.subject, manifest.name)
        async with self._jobs.admission(subject):
            if (active := self._jobs.active(subject)) is not None:
                raise SubjectBusy(*active)
            await asyncio.to_thread(_manifest, self._registry, subject)  # removed while it waited
            await self._store.begin_delete(subject, cmd.index)
            await self._rag.drop_index(subject, cmd.index)
            await self._store.finish_delete(subject, cmd.index)
            left = await self._store.indexes(subject)
        return IndexList(items=[_index_info(index, files) for index, files in left])


@query
@dataclass(frozen=True)
class Outline(Query[SubjectOutline]):
    subject: str


class OutlineHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore) -> None:
        self._registry = registry
        self._store = store

    async def handle(self, q: Outline) -> SubjectOutline:
        manifest = _manifest(self._registry, q.subject)
        availability = await source_availability(self._registry, manifest.name)
        materials = (await self._store.course(manifest.name)).materials
        tree = build_outline(list(availability.items()), materials)
        return SubjectOutline(
            subject=manifest.name,
            title=manifest.title,
            sources=[OutlineNode.model_validate(asdict(node)) for node in tree],
            failed=[
                FailedFile(source=m.source, path=m.relative_path, error=m.error)
                for m in failed_files(list(availability), materials)
            ],
        )


@query
@dataclass(frozen=True)
class OpenMaterial(Query[tuple[BinaryIO, int]]):
    subject: str
    source: str
    relative_path: str


class OpenMaterialHandler:
    def __init__(
        self,
        registry: SubjectRegistry,
        store: SubjectStore,
        files: MaterialFiles,
    ) -> None:
        self._registry = registry
        self._store = store
        self._files = files

    def _resolve_source(self, subject: str, source: str) -> Path:
        manifest = self._registry.manifest(subject)
        if manifest is None:
            raise MaterialUnreadable("unknown material")
        for s in self._registry.sources(subject):
            if s.name == source:
                return s.path
        raise MaterialUnreadable("unknown material")

    async def handle(self, q: OpenMaterial) -> tuple[BinaryIO, int]:
        try:
            subject = SubjectName.parse(q.subject)
            source = SourceName.parse(q.source)
        except (InvalidSubjectName, InvalidSourceName) as exc:
            raise MaterialUnreadable("unknown material") from exc
        try:
            root = await asyncio.to_thread(self._resolve_source, subject, source)
            materials = (await self._store.course(subject)).materials
        except (SubjectNotFound, SourcesFileInvalid, StoreTooNew, OSError) as exc:
            raise MaterialUnreadable("unknown material") from exc
        if not any(
            m.available and (m.source, m.relative_path) == (source, q.relative_path)
            for m in materials
        ):
            raise MaterialUnreadable("unknown material")
        return await asyncio.to_thread(self._files.open_pdf, root, q.relative_path)
