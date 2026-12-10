"""Index a subject's sources: scan each folder against subject.db, send only what changed to the
RAG service in one streamed run, and record every outcome."""

import asyncio
import hashlib
import os
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from groundly_contracts.api import FileOutcome, IndexResult
from groundly_contracts.rag import RagFile, RagFileOutcome, RagIndexDone, RagIndexRequest
from mediary.cqrs import Command, command

from groundly_server.modules.indexing.domain import (
    DiskFile,
    FileClass,
    PlannedFile,
    Recorded,
    SourcePlan,
    UnknownSource,
    plan_source,
)
from groundly_server.modules.indexing.ports import RagIndexer
from groundly_server.modules.retrieval import RagFailed
from groundly_server.modules.subjects import (
    Material,
    Source,
    SubjectName,
    SubjectNotFound,
    SubjectRegistry,
    SubjectStore,
)


@command
@dataclass(frozen=True)
class IndexSources(Command[IndexResult]):
    """Index the named sources of a subject, or all of them when `sources` is None."""

    subject: str
    sources: tuple[str, ...] | None = None


# Tooling and build output that is never course material, as v1 skipped it.
IGNORED_DIRS = frozenset({"node_modules", "venv", "dist", "build", "__pycache__", "target"})


@dataclass(frozen=True)
class Walk:
    files: dict[str, DiskFile]
    symlinks: list[str]
    outside: list[str]
    unlisted: list[str]


def walk_source(root: Path) -> Walk | None:
    """The regular, non-hidden files below a source folder, keyed by relative POSIX path. Hidden
    and IGNORED_DIRS folders are not entered and symlinks are listed, never followed. None when
    `root` is not a directory or cannot be listed."""
    if not root.is_dir():
        return None
    real_root = root.resolve()
    files: dict[str, DiskFile] = {}
    symlinks: list[str] = []
    outside: list[str] = []
    unlisted: list[str] = []

    def on_error(exc: OSError) -> None:
        # A folder that cannot be listed says nothing about the files under it.
        unlisted.append(Path(str(exc.filename)).relative_to(root).as_posix())

    for dirpath, dirnames, filenames in os.walk(root, onerror=on_error, followlinks=False):
        here = Path(dirpath)
        kept = []
        for d in sorted(dirnames):
            if d.startswith(".") or d in IGNORED_DIRS:
                continue
            if (here / d).is_symlink():
                symlinks.append((here / d).relative_to(root).as_posix())
            else:
                kept.append(d)
        dirnames[:] = kept
        for name in sorted(filenames):
            path = here / name
            rel = path.relative_to(root).as_posix()
            if name.startswith("."):
                continue
            if path.is_symlink():
                symlinks.append(rel)
                continue
            if not path.is_file():
                continue
            if not path.resolve().is_relative_to(real_root):
                outside.append(rel)
                continue
            st = path.stat()
            files[rel] = DiskFile(rel, path, st.st_size, st.st_mtime_ns)
    if "." in unlisted:  # the root itself cannot be listed: the source is unreachable
        return None
    return Walk(dict(sorted(files.items())), symlinks, outside, sorted(unlisted))


def digest(f: DiskFile) -> str:
    """The file's sha256; raises OSError when it cannot be read."""
    with open(f.path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


Status = Literal["indexed", "failed", "skipped", "unchanged", "missing", "returned"]


def _outcome(
    source: str,
    relative_path: str,
    status: Status,
    pages: int | None = None,
    chunks: int = 0,
    error: str | None = None,
) -> FileOutcome:
    return FileOutcome(
        source=source,
        relative_path=relative_path,
        status=status,
        pages=pages,
        chunks=chunks,
        error=error,
    )


def _scan(
    sources: list[Source], recorded: dict[str, dict[str, Recorded]]
) -> tuple[list[SourcePlan], list[FileOutcome]]:
    """A plan per source, and the paths the walk itself refused: symlinks, files resolving
    outside the source and folders that could not be listed."""
    plans: list[SourcePlan] = []
    refused: list[FileOutcome] = []
    for source in sources:
        walk = walk_source(source.path)
        known = recorded.get(source.name, {})
        if walk is None:
            plans.append(plan_source(source.name, None, known, digest))
            continue
        plans.append(plan_source(source.name, walk.files, known, digest, unlisted=walk.unlisted))
        name = source.name
        refused += [
            _outcome(name, p, "skipped", error="symlink — not followed") for p in walk.symlinks
        ]
        refused += [
            _outcome(name, p, "failed", error="outside the source folder — not indexed")
            for p in walk.outside
        ]
        refused += [
            _outcome(name, p, "failed", error="cannot list folder — check its permissions")
            for p in walk.unlisted
        ]
    return plans, refused


def _material(f: PlannedFile, o: RagFileOutcome, now: str) -> Material:
    return Material(
        f.source,
        f.relative_path,
        str(f.sha256),
        f.size,
        f.mtime_ns,
        o.status,
        True,
        o.pages,
        o.chunks,
        o.error,
        now,
    )


class SourceIndexer:
    def __init__(self, registry: SubjectRegistry, store: SubjectStore, rag: RagIndexer) -> None:
        self._registry = registry
        self._store = store
        self._rag = rag

    async def run(self, subject: str, sources: list[str] | None) -> IndexResult:
        subject = SubjectName.parse(subject)
        if self._registry.manifest(subject) is None:
            raise SubjectNotFound(subject)
        linked = self._registry.sources(subject)
        by_name = {s.name: s for s in linked}
        for name in sources or []:
            if name not in by_name:
                raise UnknownSource(subject, name, list(by_name))
        chosen = linked if sources is None else [by_name[n] for n in dict.fromkeys(sources)]
        rows = {(m.source, m.relative_path): m for m in await self._store.materials(subject)}
        recorded: dict[str, dict[str, Recorded]] = {}
        for m in rows.values():
            recorded.setdefault(m.source, {})[m.relative_path] = Recorded(
                m.sha256, m.size, m.mtime_ns, m.status, m.available
            )
        # Walking and hashing a course folder can take minutes: never on the event loop.
        plans, outcomes = await asyncio.to_thread(_scan, chosen, recorded)
        planned = [f for plan in plans for f in plan.files]
        sent: dict[tuple[str, str], PlannedFile] = {
            (f.source, f.relative_path): f for plan in plans for f in plan.to_index()
        }
        now = datetime.now(UTC).isoformat()
        saved: list[Material] = []
        if sent:
            events = self._rag.index(
                RagIndexRequest(
                    subject=subject,
                    operation=uuid4().hex,
                    files=[
                        RagFile(source=f.source, relative_path=f.relative_path, path=str(f.path))
                        for f in sent.values()
                    ],
                )
            )
            done: RagIndexDone | None = None
            unanswered = dict(sent)
            async for event in events:
                if isinstance(event, RagIndexDone):
                    done = event
                    continue
                f = sent.get((event.source, event.relative_path))
                if f is None:
                    raise RagFailed(
                        "the RAG service returned an outcome for "
                        f"{event.source}/{event.relative_path}, which was not sent"
                    )
                unanswered.pop((f.source, f.relative_path), None)
                saved.append(_material(f, event, now))
                outcomes.append(FileOutcome(**event.model_dump()))
            if not (done and done.cancelled):
                # A finished run answers for every file sent; a cancelled one leaves the rest
                # unprocessed, with no outcome.
                for f in unanswered.values():
                    o = RagFileOutcome(
                        source=f.source,
                        relative_path=f.relative_path,
                        status="failed",
                        pages=None,
                        chunks=0,
                        error="the RAG service returned no outcome for this file",
                    )
                    saved.append(_material(f, o, now))
                    outcomes.append(FileOutcome(**o.model_dump()))
        missing: list[tuple[str, str]] = []
        for f in planned:
            key = (f.source, f.relative_path)
            if f.cls is FileClass.UNREADABLE:
                outcomes.append(_outcome(f.source, f.relative_path, "failed", error=f.error))
            elif f.cls is FileClass.MISSING:
                missing.append(key)
                row = rows[key]
                outcomes.append(_outcome(*key, "missing", row.pages, row.chunks, row.error))
            elif f.cls in (FileClass.UNCHANGED, FileClass.RETURNED):
                row = rows[key]
                if (row.size, row.mtime_ns, row.available) != (f.size, f.mtime_ns, True):
                    saved.append(replace(row, size=f.size, mtime_ns=f.mtime_ns, available=True))
                status: Status = "unchanged" if f.cls is FileClass.UNCHANGED else "returned"
                outcomes.append(_outcome(*key, status, row.pages, row.chunks, row.error))
        if saved:
            await self._store.save(subject, saved)
        await self._store.set_available(subject, missing, False)
        return IndexResult(
            subject=subject,
            linked=None,
            files=sorted(outcomes, key=lambda o: (o.source, o.relative_path)),
            unavailable_sources=[p.source for p in plans if not p.available],
        )


class IndexSourcesHandler:
    def __init__(self, indexer: SourceIndexer) -> None:
        self._indexer = indexer

    async def handle(self, cmd: IndexSources) -> IndexResult:
        sources = None if cmd.sources is None else list(cmd.sources)
        return await self._indexer.run(cmd.subject, sources)
