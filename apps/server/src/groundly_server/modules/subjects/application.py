"""Subjects and their sources: link a folder, list, title, remove and outline subjects."""

import asyncio
import os
import threading
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.api import (
    BrokenSubject,
    OutlineNode,
    Removed,
    SourceInfo,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
)
from mediary.cqrs import Command, Query, command, query

from groundly_server.modules.subjects.domain import (
    FolderNotAbsolute,
    FolderNotFound,
    FolderOverlapsHome,
    LeftoverSubjectData,
    Manifest,
    NotAFolder,
    Source,
    SourceName,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectBusy,
    SubjectName,
    SubjectNotFound,
    build_outline,
    check_link,
    within,
)
from groundly_server.modules.subjects.ports import (
    ActiveJobs,
    RagAdmin,
    SubjectRegistry,
    SubjectStore,
)

# ponytail: one process-wide lock around every read-modify-write of manifest.json and
# sources.toml; it holds because one Core process is the only writer. A second writer process
# would need a file lock.
REGISTRY_WRITE = threading.Lock()


async def source_availability(registry: SubjectRegistry, subject: str) -> dict[str, bool]:
    """Each listed source by name: available when its folder is a directory right now. The check
    runs off the event loop, since an unplugged network drive can hang it."""
    return {s.name: await asyncio.to_thread(s.path.is_dir) for s in registry.sources(subject)}


def _manifest(registry: SubjectRegistry, subject: str) -> Manifest:
    manifest = registry.manifest(SubjectName.parse(subject))
    if manifest is None:
        raise SubjectNotFound(subject)
    return manifest


async def _info(registry: SubjectRegistry, store: SubjectStore, manifest: Manifest) -> SubjectInfo:
    availability = await source_availability(registry, manifest.name)
    return SubjectInfo(
        name=manifest.name,
        title=manifest.title,
        materials=len(await store.materials(manifest.name)),
        sources=[SourceInfo(name=n, available=a) for n, a in availability.items()],
    )


@dataclass(frozen=True)
class LinkResult:
    source: str
    created: bool


@command
@dataclass(frozen=True)
class LinkSource(Command[LinkResult]):
    subject: str
    folder: str
    name: str | None = None


class LinkSourceHandler:
    def __init__(self, registry: SubjectRegistry) -> None:
        self._registry = registry

    async def handle(self, cmd: LinkSource) -> LinkResult:
        subject = SubjectName.parse(cmd.subject)
        return await asyncio.to_thread(self._link, subject, Path(cmd.folder), cmd.name)

    def _link(self, subject: str, folder: Path, name: str | None) -> LinkResult:
        """Every refusal comes before anything is written, so a refused link creates nothing."""
        if not folder.is_absolute():
            raise FolderNotAbsolute(folder)
        if folder.is_file():
            raise NotAFolder(folder, subject)
        if not folder.is_dir():
            raise FolderNotFound(folder)
        home = self._registry.home
        if within(folder, home) or within(home, folder):
            raise FolderOverlapsHome(folder, home)
        target = folder.resolve()
        with REGISTRY_WRITE:
            manifest = self._registry.manifest(subject)
            if manifest is None and (leftover := self._registry.leftover(subject)) is not None:
                raise LeftoverSubjectData(leftover)
            existing = self._registry.sources(subject) if manifest is not None else []
            for source in existing:
                if _same_folder(source.path, target):
                    return LinkResult(source.name, created=False)
            source_name = SourceName.parse(name) if name is not None else SourceName.derive(target)
            check_link(existing, target, source_name, subject=subject)
            if manifest is None:
                now = datetime.now(UTC).isoformat()
                self._registry.write_manifest(Manifest(subject, None, now))
            self._registry.write_sources(subject, [*existing, Source(source_name, target)])
        return LinkResult(source_name, created=True)


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:  # a source folder that is gone is not this one
        return False


@query
@dataclass(frozen=True)
class ListSubjects(Query[SubjectList]):
    pass


class ListSubjectsHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore) -> None:
        self._registry = registry
        self._store = store

    async def handle(self, _query: ListSubjects) -> SubjectList:
        """A subject that cannot be read is named in `broken`; it never hides the others."""
        subjects, broken = [], []
        for entry in await asyncio.to_thread(self._registry.manifests):
            if isinstance(entry, SourcesFileInvalid):
                broken.append(BrokenSubject(name=entry.path.parent.name, error=str(entry)))
                continue
            try:
                subjects.append(await _info(self._registry, self._store, entry))
            except (ValueError, StoreTooNew) as error:  # a bad name or sources.toml, a newer db
                broken.append(BrokenSubject(name=entry.name, error=str(error)))
        return SubjectList(subjects=subjects, broken=broken)


@command
@dataclass(frozen=True)
class SetTitle(Command[SubjectInfo]):
    subject: str
    title: str


class SetTitleHandler:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore) -> None:
        self._registry = registry
        self._store = store

    def _set(self, subject: str, title: str) -> Manifest:
        with REGISTRY_WRITE:
            manifest = replace(_manifest(self._registry, subject), title=title)
            self._registry.write_manifest(manifest)
        return manifest

    async def handle(self, cmd: SetTitle) -> SubjectInfo:
        manifest = await asyncio.to_thread(self._set, cmd.subject, cmd.title)
        return await _info(self._registry, self._store, manifest)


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
        except (ValueError, TypeError):  # an unreadable manifest is still a subject to remove
            return True
        return manifest is not None or self._registry.leftover(subject) is not None

    async def handle(self, cmd: RemoveSubject) -> Removed:
        """Refused while the subject has a queued or running job. The index goes first, so a
        refused drop leaves the subject whole. Only Groundly's own folder is deleted; no source
        path is resolved or opened."""
        subject = SubjectName.parse(cmd.subject)
        # ponytail: a job enqueued just after this check may pass its manifest check before the
        # removal and reach the RAG service after it, leaving a stray representations/ folder;
        # hold the job runner's lock across drop and remove if that ever matters.
        if (active := self._jobs.active(subject)) is not None:
            raise SubjectBusy(subject, *active)
        if not await asyncio.to_thread(self._exists, subject):
            raise SubjectNotFound(subject)
        await self._rag.drop(subject)
        await asyncio.to_thread(self._registry.remove, subject)
        return Removed(subject=subject)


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
        tree = build_outline(list(availability.items()), await self._store.materials(manifest.name))
        return SubjectOutline(
            subject=manifest.name,
            title=manifest.title,
            sources=[OutlineNode.model_validate(asdict(node)) for node in tree],
        )
