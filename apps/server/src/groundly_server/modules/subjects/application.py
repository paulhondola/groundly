"""LinkSource: make a folder one of a subject's named sources, creating the subject on first use."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from mediary.cqrs import Command, command

from groundly_server.modules.subjects.domain import (
    LeftoverSubjectData,
    Manifest,
    NotAFolder,
    Source,
    SourceName,
    SubjectName,
    check_link,
)
from groundly_server.modules.subjects.ports import SubjectRegistry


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
        manifest = self._registry.manifest(subject)
        if manifest is None and (leftover := self._registry.leftover(subject)) is not None:
            raise LeftoverSubjectData(leftover)
        if folder.is_file():
            raise NotAFolder(folder, subject)
        if not folder.is_dir():
            raise FileNotFoundError(f"no such folder: {folder}")
        target = folder.resolve()
        existing = self._registry.sources(subject) if manifest is not None else []
        for source in existing:
            if source.path.resolve() == target:
                return LinkResult(source.name, created=False)
        source_name = SourceName.parse(name) if name is not None else SourceName.derive(target)
        check_link(existing, target, source_name, subject=subject)
        if manifest is None:
            self._registry.write_manifest(Manifest(subject, None, datetime.now(UTC).isoformat()))
        self._registry.write_sources(subject, [*existing, Source(source_name, target)])
        return LinkResult(source_name, created=True)
