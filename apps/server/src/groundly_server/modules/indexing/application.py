"""Index a subject's sources: scan each folder against subject.db, send only what changed to the
RAG service in one streamed run, and record every outcome."""

import asyncio
import errno
import hashlib
import logging
import os
import shutil
import stat
from collections.abc import Awaitable, Callable, Mapping
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self
from uuid import uuid4

from groundly_contracts.api import CacheWarning, FileOutcome, IndexResult
from groundly_contracts.paths import without_path
from groundly_contracts.rag import (
    RagFile,
    RagFileOutcome,
    RagIndexDone,
    RagIndexedFile,
    RagIndexRequest,
    RelativeFile,
)
from mediary.cqrs import Command, command

from groundly_server.infra.threads import run_to_end
from groundly_server.infra.workers import RagFailed, RagTimedOut, RagUnavailable
from groundly_server.modules.indexing.domain import (
    MAX_RULES_BYTES,
    CopyFailed,
    DiskFile,
    FileClass,
    IgnoreRules,
    IgnoreRulesFaulty,
    PlannedFile,
    Recorded,
    SourcePlan,
    UnknownSource,
    parse_rules,
    plan_source,
    under,
)
from groundly_server.modules.indexing.ports import (
    EvidenceRevalidator,
    RagIndexer,
    SourceCatalog,
)
from groundly_server.modules.subjects import (
    Material,
    ReplacedCopySetAside,
    Source,
    SubjectName,
    SubjectNotFound,
)

log = logging.getLogger(__name__)


# Tooling and build output that is never course material, as v1 skipped it.
IGNORED_DIRS = frozenset({"node_modules", "venv", "dist", "build", "__pycache__", "target"})


@dataclass(frozen=True)
class Walk:
    files: dict[str, DiskFile]
    symlinks: list[str]
    outside: list[str]
    # By path, each folder that cannot be listed and each file that cannot be looked at, with
    # its cause.
    unlisted: dict[str, str]
    # What the root and each folder that was entered were before they were listed.
    folders: dict[Path, os.stat_result | None]


_BLOCK_DEVICES = Path("/sys/dev/block")
_UNLISTABLE = "cannot list folder — check its permissions, or whether its drive is plugged in"
_JUNCTION = 0xA0000003  # st_reparse_tag of a Windows junction
_RULES_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)


def _reachable(root: Path) -> bool:
    """Whether a source's folder is a directory that is itself and can be listed and entered."""
    try:
        if not root.is_dir() or root.resolve() != root:
            return False
        with os.scandir(root):
            pass
    except OSError:
        return False
    return os.access(root, os.X_OK)


def _folder(root: Path) -> os.stat_result | None:
    try:
        return os.stat(root)
    except OSError:
        return None


def _plugged(st: os.stat_result) -> bool:
    """Whether the device of `st` still exists. Only a Linux block device can be asked about: a
    major number of 0 is a network folder or Btrfs."""
    if not os.path.isdir(_BLOCK_DEVICES) or os.major(st.st_dev) == 0:
        return True
    return os.path.lexists(_BLOCK_DEVICES / f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}")


def _same_drive(folder: Path, before: os.stat_result | None) -> bool:
    """Whether `folder` is on the drive `before` describes, and that drive still exists. The
    inode number says nothing: FAT, exFAT and sshfs give a healthy folder a new one."""
    now = _folder(folder)
    if now is None or before is None:
        return False
    return now.st_dev == before.st_dev and _plugged(now)


def _stayed(root: Path, before: os.stat_result | None) -> bool:
    """Whether `root` can still be reached and is on the drive `before` describes. A pulled drive
    drops names from a listing, fails reads, or leaves an empty folder behind. The drive is asked
    about last: Linux can answer a listing just before it notices the pull."""
    return _reachable(root) and _same_drive(root, before)


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == _JUNCTION


def _links_elsewhere(folder: Path) -> bool:
    """A symlink or a Windows junction. A folder gone since it was listed is neither."""
    try:
        return _is_link(os.lstat(folder))
    except OSError:
        return False


def read_rules(root: Path) -> tuple[IgnoreRules | None, list[str]]:
    """The rules of a source's folder, or None without a file. The second item is what is wrong
    with the file, each entry with its path."""
    folder = root / ".groundly"
    path = folder / "ignore"
    looked_at = folder
    # Both are looked at before anything is opened, so a pipe or device never is.
    try:
        st = os.lstat(folder)
        if _is_link(st):
            return None, [f"{folder} is a link — replace it with a folder"]
        if not stat.S_ISDIR(st.st_mode):
            return None, [f"{folder} is not a folder — rename or remove it"]
        looked_at = path
        st = os.lstat(path)
        if _is_link(st):
            return None, [f"{path} is a link — replace it with a file"]
        not_text = f"{path} is not a text file — replace it with one"
        if not stat.S_ISREG(st.st_mode):
            return None, [not_text]
        fd = os.open(path, _RULES_FLAGS)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None, [not_text]
            with os.fdopen(fd, "rb", closefd=False) as file:
                raw = file.read(MAX_RULES_BYTES + 1)
        finally:
            os.close(fd)
    except FileNotFoundError:
        return None, []
    except OSError as exc:
        return None, [f"{looked_at} cannot be read: {exc.strerror} — check its permissions"]
    rules, faults = parse_rules(raw)
    return rules, [f"{path}, {f}" if f.startswith("line ") else f"{path} {f}" for f in faults]


def check_rules(
    folders: Mapping[str, Path], before: Mapping[str, os.stat_result | None] | None = None
) -> dict[str, IgnoreRules | None]:
    """By source, the rules of each folder that can be reached and stayed what `before`, or else
    a look at the start, says it was: any other is left out.
    Raises IgnoreRulesFaulty with the faults of all of them."""
    if before is None:
        before = {name: _folder(root) for name, root in folders.items()}
    checked: dict[str, IgnoreRules | None] = {}
    faults: list[str] = []
    for name, root in folders.items():
        if not _reachable(root):
            continue
        rules, wrong = read_rules(root)
        # What was read of a folder that did not stay says nothing: an empty one left behind
        # would look like a folder without rules, and a failing drive like a faulty file.
        if not _stayed(root, before[name]):
            continue
        checked[name] = rules
        faults += wrong
    if faults:
        raise IgnoreRulesFaulty(faults)
    return checked


def walk_source(
    root: Path, rules: IgnoreRules | None = None, before: os.stat_result | None = None
) -> Walk | None:
    """The regular, non-hidden files below a source folder, keyed by relative POSIX path. Hidden
    and IGNORED_DIRS folders are not entered and links are listed, never followed. What
    `rules` ignore is left out unmentioned, a folder without being entered. A folder that cannot
    be listed or did not stay on its drive is named and nothing in it is read, and a file that
    cannot be looked at is named too. `before` is what `root` was when the run began, else it is
    looked at now. None when `root` is not a directory, resolves elsewhere, cannot be listed or
    is not on that drive."""
    # ponytail: the root is resolved once and must be itself; a swap between this check and
    # os.walk is still followed. os.fwalk from an O_NOFOLLOW dir fd closes it if that matters.
    if not _reachable(root):
        return None
    files: dict[str, DiskFile] = {}
    symlinks: list[str] = []
    outside: list[str] = []
    unlisted: dict[str, str] = {}
    folders = {root: _folder(root) if before is None else before}

    def on_error(exc: OSError) -> None:
        # A folder that cannot be listed says nothing about the files under it.
        unlisted[Path(str(exc.filename)).relative_to(root).as_posix()] = _UNLISTABLE

    for dirpath, dirnames, filenames in os.walk(root, onerror=on_error, followlinks=False):
        here = Path(dirpath)
        # Asked after the listing: what a drive that went has listed says nothing.
        if not os.access(here, os.X_OK) or not _same_drive(here, folders[here]):
            unlisted[here.relative_to(root).as_posix()] = _UNLISTABLE
            dirnames[:] = []
            continue
        kept = []
        for d in sorted(dirnames):
            if d.startswith(".") or d in IGNORED_DIRS:
                continue
            rel = (here / d).relative_to(root).as_posix()
            link = _links_elsewhere(here / d)
            if rules is not None and rules.ignores(rel, folder=not link):
                continue
            if link:
                symlinks.append(rel)
            else:
                kept.append(d)
                folders[here / d] = _folder(here / d)
        dirnames[:] = kept
        for name in sorted(filenames):
            path = here / name
            rel = path.relative_to(root).as_posix()
            if name.startswith(".") or (rules is not None and rules.ignores(rel, folder=False)):
                continue
            try:
                st = os.lstat(path)
            except OSError as exc:
                # Gone from a folder that stayed means deleted. Anything else tells nothing.
                if not (isinstance(exc, FileNotFoundError) and _stayed(here, folders[here])):
                    cause = exc.strerror or type(exc).__name__
                    unlisted[rel] = f"cannot look at the file: {cause}"
                continue
            if _is_link(st):
                symlinks.append(rel)
            elif not stat.S_ISREG(st.st_mode):
                continue
            elif not path.resolve().is_relative_to(root):
                outside.append(rel)
            else:
                files[rel] = DiskFile(rel, path, st.st_size, st.st_mtime_ns)
    if "." in unlisted:  # nothing is known of the root: the source is unreachable
        return None
    return Walk(
        dict(sorted(files.items())), symlinks, outside, dict(sorted(unlisted.items())), folders
    )


def holds_a_file(root: Path) -> bool:
    """Whether a walk of `root` without rules could find a file; it stops at the first. A folder
    that cannot be listed or a file that cannot be looked at counts, so that the job names it."""
    unseen: list[OSError] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=unseen.append, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if not (d.startswith(".") or d in IGNORED_DIRS or _links_elsewhere(here / d))
        ]
        for name in filenames:
            if name.startswith("."):
                continue
            try:
                if stat.S_ISREG(os.lstat(here / name).st_mode):
                    return True
            except OSError as exc:
                unseen.append(exc)
    return bool(unseen)


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    # A file swapped for a link since the walk is copied as a link, never followed.
    shutil.copy2(source, target, follow_symlinks=False)
    if hasattr(os, "chflags"):  # a locked file would make a copy that cannot be deleted
        os.chflags(target, 0, follow_symlinks=False)


def _write_rules(copy: Path, raw: bytes) -> None:
    (copy / ".groundly").mkdir(parents=True, exist_ok=True)
    (copy / ".groundly" / "ignore").write_bytes(raw)


def _kept(source: Source) -> str:
    """What a failed copy says of the source's copy."""
    return "the copy is unchanged" if os.path.isdir(source.path) else "nothing was copied"


def _unreachable(folder: Path, kept: str) -> CopyFailed:
    return CopyFailed(f"cannot reach {folder} — is its drive plugged in? {kept}")


def _unlisted(folder: Path, walk: Walk, kept: str) -> CopyFailed:
    path, cause = next(iter(walk.unlisted.items()))
    return CopyFailed(f"{folder / path}: {cause}; {kept}")


def _walk_to_copy(
    folder: Path, rules: IgnoreRules | None, before: os.stat_result | None, kept: str
) -> Walk:
    """`walk_source` of a folder to copy. Raises CopyFailed when the folder did not stay."""
    walk = walk_source(folder, rules, before)
    if walk is None or not _stayed(folder, before):
        raise _unreachable(folder, kept)
    return walk


def digest(f: DiskFile) -> str:
    """The file's sha256; raises OSError when it cannot be read."""
    with open(f.path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


_UNSHOWN_WORKER_CAUSE = "the file couldn't be read — index the subject again"

Status = Literal["indexed", "failed", "skipped", "unchanged", "missing", "returned", "ignored"]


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


def _digesting(walk: Walk) -> Callable[[DiskFile], str]:
    """`digest` for the files of `walk`. One that cannot be read while its folder did not stay
    goes into `walk.unlisted`: nothing is then known of it."""

    def read(f: DiskFile) -> str:
        try:
            return digest(f)
        except OSError as exc:
            if not _stayed(f.path.parent, walk.folders.get(f.path.parent)):
                cause = exc.strerror or type(exc).__name__
                walk.unlisted[f.relative_path] = f"cannot read: {cause}"
            raise

    return read


def _scan(
    sources: list[Source],
    recorded: dict[str, dict[str, Recorded]],
    indexed: dict[str, dict[str, str]],
    checked: Mapping[str, IgnoreRules | None],
    folders: Mapping[str, os.stat_result | None],
) -> tuple[list[SourcePlan], list[FileOutcome]]:
    """A plan per source, and the paths it says nothing about or leaves out: symlinks, files
    resolving outside the source, and what could not be listed, looked at or read on a drive
    that went. `folders` is what each source's folder was when the run began."""
    plans: list[SourcePlan] = []
    refused: list[FileOutcome] = []
    for source in sources:
        known = recorded.get(source.name, {})
        # A source is the folder that was linked: if the path now resolves elsewhere (the
        # folder, or one above it, was replaced by a symlink) it is unreachable, never followed.
        real = source.path.resolve()
        if real != source.path and os.path.isdir(source.path):
            plans.append(plan_source(source.name, None, known, digest))
            refused.append(
                _outcome(
                    source.name,
                    ".",
                    "failed",
                    error=f"the folder now leads to {real} — link that folder itself instead",
                )
            )
            continue
        # A source `checked` lacks was unreachable then: its rules were not read, so it waits.
        rules = checked.get(source.name)
        before = folders[source.name]
        walk = walk_source(source.path, rules, before) if source.name in checked else None
        if walk is None:
            plans.append(plan_source(source.name, None, known, digest))
            continue
        plan = plan_source(
            source.name,
            walk.files,
            known,
            _digesting(walk),
            unlisted=walk.unlisted,
            indexed=indexed.get(source.name, {}),
            ignored=rules.covers if rules is not None else lambda _: False,
        )
        # Asked only once the files are hashed: what was read of a folder that did not stay
        # says nothing about it.
        if not _stayed(source.path, before):
            plans.append(plan_source(source.name, None, known, digest))
            continue
        plans.append(plan)
        name = source.name
        refused += [
            _outcome(name, p, "skipped", error="symlink — not followed") for p in walk.symlinks
        ]
        refused += [
            _outcome(name, p, "failed", error="outside the source folder — not indexed")
            for p in walk.outside
        ]
        refused += [_outcome(name, p, "failed", error=c) for p, c in walk.unlisted.items()]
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


@dataclass(frozen=True)
class IndexRun:
    """What a run recorded, and whether the RAG service stopped it early on a cancel."""

    result: IndexResult
    stopped_on_cancel: bool
    cache_warnings: list[CacheWarning] = field(default_factory=list)


def _reconciliation_targets(
    plans: list[SourcePlan],
    rows: dict[tuple[str, str], Material],
    checked: Mapping[str, IgnoreRules | None],
) -> tuple[list[RagIndexedFile], list[RelativeFile]]:
    """From the materials as indexing left them: the searchable revisions of the files found, and
    the files whose passages go. A plan that found no file removes only what a rule covers: an
    unplugged drive can leave an empty folder behind."""
    current: list[RagIndexedFile] = []
    removed: list[RelativeFile] = []
    for plan in plans:
        found = [f for f in plan.files if f.cls is not FileClass.MISSING]
        if not plan.available:
            continue
        rules = checked.get(plan.source)
        for f in found:
            row = rows.get((f.source, f.relative_path))
            if row is None:
                continue
            if row.searchable:
                current.append(
                    RagIndexedFile(
                        source=f.source, relative_path=f.relative_path, sha256=row.sha256
                    )
                )
            elif row.status == "skipped":
                removed.append(RelativeFile(source=f.source, relative_path=f.relative_path))
        for (source, rel), row in rows.items():
            if source != plan.source or row.available:
                continue
            if (found and not under(rel, plan.unlisted)) or (
                rules is not None and rules.covers(rel)
            ):
                removed.append(RelativeFile(source=source, relative_path=rel))
    return current, removed


def _scanned(
    plans: list[SourcePlan],
    rows: dict[tuple[str, str], Material],
    listed: set[str],
    now: str,
) -> list[Material]:
    """The rows as this scan leaves them. A new revision has no status, so the outcome of the
    revision before it is kept."""
    scanned: list[Material] = []
    for f in (f for plan in plans for f in plan.files):
        row = rows.get((f.source, f.relative_path))
        if f.cls in (FileClass.NEW, FileClass.MODIFIED):
            scanned.append(
                Material(
                    f.source,
                    f.relative_path,
                    str(f.sha256),
                    f.size,
                    f.mtime_ns,
                    None,
                    True,
                    None,
                    0,
                    None,
                    None,
                )
            )
        elif row is None:  # a new file that cannot be read has no revision to record
            continue
        elif f.cls is FileClass.MISSING:
            scanned.append(replace(row, available=False))
        elif f.cls is FileClass.UNREADABLE:
            # Size and time stay as recorded, so the next run reads the file again.
            scanned.append(
                replace(
                    row,
                    available=True,
                    status="failed",
                    pages=None,
                    chunks=0,
                    error=f.error,
                    indexed_at=now,
                )
            )
        else:
            scanned.append(replace(row, size=f.size, mtime_ns=f.mtime_ns, available=True))
    scanned += [replace(m, available=False) for m in rows.values() if m.source not in listed]
    return scanned


OnOutcome = Callable[[FileOutcome], Awaitable[None]]


# A cancelled run stops a RAG that has answered nothing for this long.
_SILENT_SECONDS = 30.0
# How often a cancelled run asks RAG's health route.
_ASK_AGAIN_SECONDS = 1.0
# What a silent RAG still gets once a cancelled run's request ran out of its own time: one missed
# answer never stops it.
_LAST_CHANCE_SECONDS = 5.0


class _SilenceWatch:
    """From the cancel on, stops a RAG that answers nothing, for as long as the run lasts."""

    def __init__(self, rag: RagIndexer, cancel: asyncio.Event | None) -> None:
        self._rag = rag
        self._cancel = cancel
        self._task: asyncio.Task[None] | None = None
        self._stop: asyncio.Task[bool] | None = None
        # Since the cancel, RAG has answered or was stopped, or holds nothing up.
        self._settled = asyncio.Event()

    async def __aenter__(self) -> Self:
        if self._cancel is not None:
            self._task = asyncio.create_task(self._watch(self._cancel))
        return self

    async def __aexit__(self, kind: type[BaseException] | None, *_: object) -> None:
        # A stopping Core waits for the stop itself, not this run.
        if self._stop is not None and kind is not asyncio.CancelledError:
            await asyncio.wait([self._stop])
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])

    async def _watch(self, cancel: asyncio.Event) -> None:
        await cancel.wait()
        loop = asyncio.get_running_loop()
        heard = loop.time()
        while True:
            if not await self._rag.silent():
                heard = loop.time()
                self._settled.set()
            elif loop.time() - heard >= _SILENT_SECONDS:
                await self._stop_rag()
                heard = loop.time()
            await asyncio.sleep(_ASK_AGAIN_SECONDS)

    async def _stop_rag(self) -> None:
        if self._stop is None or self._stop.done():
            self._stop = asyncio.ensure_future(self._rag.stop_now())
        await asyncio.wait([self._stop])
        self._settled.set()

    async def settle(self) -> None:
        """After a cancel, wait until RAG has answered or was stopped. Starts nothing."""
        if self._cancel is not None and self._cancel.is_set():
            await self._settled.wait()

    async def ended(self, error: Exception) -> bool:
        """Whether `error` ended a request because the run was cancelled: RAG was stopped for it,
        or the request ran out of its own time. RAG is then stopped too, unless it has answered
        since the cancel or does so within a last few questions."""
        if self._stop is not None and await asyncio.shield(self._stop):
            return True
        if self._cancel is None or not self._cancel.is_set() or not isinstance(error, RagTimedOut):
            return False
        with suppress(TimeoutError):
            async with asyncio.timeout(_LAST_CHANCE_SECONDS):
                await self._settled.wait()
        if not self._settled.is_set():
            await self._stop_rag()
        return True


class SourceIndexer:
    def __init__(
        self, catalog: SourceCatalog, rag: RagIndexer, evidence: EvidenceRevalidator
    ) -> None:
        self._catalog = catalog
        self._rag = rag
        self._evidence = evidence

    async def refuse_empty(self, folder: Path) -> None:
        """Raises CopyFailed when `folder` holds no file that could be copied."""
        if not await asyncio.to_thread(holds_a_file, folder):
            raise CopyFailed(f"{folder} holds no file to index — nothing was copied")

    async def run(
        self,
        subject: str,
        index: str,
        sources: list[str] | None,
        on_outcome: OnOutcome | None = None,
        cancel: asyncio.Event | None = None,
        mirror: Mapping[str, str] | None = None,
    ) -> IndexRun:
        """Builds or updates `index` of the course, and touches no other index's outcomes.
        `mirror` names, by source, the folders to copy into copied sources before the scan.

        The whole scan is recorded before anything is sent, so a run that stops after that leaves
        the files it did not reach waiting. A run cancelled before its scan is recorded, for an
        index the course doesn't record yet, records nothing. Every outcome is recorded in
        subject.db before it is reported to `on_outcome`; each file the RAG service commits is
        its own unit of work. Setting `cancel` asks the RAG service to stop after its current
        file; the stream is still read to its end."""
        async with _SilenceWatch(self._rag, cancel) as watch:
            run = await self._run(subject, index, sources, on_outcome, cancel, mirror, watch)
            if run.stopped_on_cancel:
                await watch.settle()
            return run

    async def _run(
        self,
        subject: str,
        index: str,
        sources: list[str] | None,
        on_outcome: OnOutcome | None,
        cancel: asyncio.Event | None,
        mirror: Mapping[str, str] | None,
        watch: _SilenceWatch,
    ) -> IndexRun:
        """`run` under the watch of a silent RAG."""
        subject = SubjectName.parse(subject)
        if not self._catalog.exists(subject):
            raise SubjectNotFound(subject)
        linked = self._catalog.sources(subject)
        by_name = {s.name: s for s in linked}
        for name in sources or []:
            if name not in by_name:
                raise UnknownSource(subject, name, list(by_name))
        rows = await self._rows(subject, index)
        recorded: dict[str, dict[str, Recorded]] = {}
        for m in rows.values():
            recorded.setdefault(m.source, {})[m.relative_path] = Recorded(
                m.sha256, m.size, m.mtime_ns, m.status, m.available
            )
        # What the representation holds decides as much as subject.db: a file whose chunks were
        # lost with the index is indexed again.
        indexed: dict[str, dict[str, str]] = {}
        # Refused here for a preset that isn't offered, before anything changes.
        try:
            inspected = await self._rag.indexed(subject, index)
        except (RagFailed, RagUnavailable) as exc:
            if not await watch.ended(exc):
                raise
            nothing = IndexResult(subject=subject, linked=None, files=[], unavailable_sources=[])
            return IndexRun(nothing, stopped_on_cancel=True)
        held = inspected.files
        for f in held:
            indexed.setdefault(f.source, {})[f.relative_path] = f.sha256
        # A rebuilt index lost every source, not only the chosen ones: a source whose indexed
        # files the representation no longer holds is indexed again with them.
        lost = {
            source
            for source, files in recorded.items()
            for rel, r in files.items()
            if r.available
            and r.status == "indexed"
            and indexed.get(source, {}).get(rel) != r.sha256
        }
        wanted = by_name if sources is None else dict.fromkeys([*sources, *sorted(lost)])
        chosen = [by_name[n] for n in wanted if n in by_name]
        mirrored = {
            s.name: Path(mirror[s.name])
            for s in chosen
            if s.mode == "copied" and mirror is not None and s.name in mirror
        }
        read = {s.name: mirrored.get(s.name, s.path) for s in chosen}
        # Noted before anything of them is read, to be compared once it has been.
        folders = await asyncio.to_thread(lambda: {n: _folder(p) for n, p in read.items()})
        # The rules of the whole run, read before anything changes: a fault stops it here.
        checked = await asyncio.to_thread(check_rules, read, folders)
        for source in chosen:
            folder = mirrored.get(source.name)
            if folder is None:
                continue
            if source.name not in checked:
                raise _unreachable(folder, _kept(source))
            # A mirrored file can keep its size and time and hold other content. The times are
            # forgotten before the swap, so this run's scan or a later one reads every file.
            stale = [replace(m, mtime_ns=-1) for m in rows.values() if m.source == source.name]
            await self._catalog.save(subject, index, stale)
            for m in stale:
                rows[m.source, m.relative_path] = m
                known = recorded[m.source]
                known[m.relative_path] = replace(known[m.relative_path], mtime_ns=-1)
            if await self._mirror(
                subject, source, folder, folders[source.name], cancel, checked[source.name]
            ):
                nothing = IndexResult(
                    subject=subject, linked=None, files=[], unavailable_sources=[]
                )
                return IndexRun(nothing, stopped_on_cancel=True)
            # From here on the copy is compared with itself, not with where it came from.
            folders[source.name] = await asyncio.to_thread(_folder, source.path)
        # Walking and hashing a course folder can take minutes: never on the event loop.
        plans, early = await asyncio.to_thread(_scan, chosen, recorded, indexed, checked, folders)
        planned = [f for plan in plans for f in plan.files]
        now = datetime.now(UTC).isoformat()
        scanned = _scanned(plans, rows, set(by_name), now)
        if rows or scanned:  # a subject with neither gets no subject.db
            # A cancelled run never chooses a new index: it records the scan only for an
            # index the course already records.
            chosen_before = await self._catalog.records(subject, index)
            if not chosen_before and cancel is not None and cancel.is_set():
                nothing = IndexResult(
                    subject=subject, linked=None, files=[], unavailable_sources=[]
                )
                return IndexRun(nothing, stopped_on_cancel=True)
            found = [(f.source, f.relative_path, f.sha256) for f in held]
            await self._catalog.record_scan(subject, index, inspected.title, scanned, found)
        rows = await self._rows(subject, index)
        # What the scan found is sent for what its row now says, not for its class: an edit that
        # was undone is searchable again through the outcome it kept.
        sent: dict[tuple[str, str], PlannedFile] = {}
        for f in planned:
            row = rows.get((f.source, f.relative_path))
            if f.path is None or f.cls is FileClass.UNREADABLE or row is None:
                continue
            if row.waiting or row.failed:
                sent[f.source, f.relative_path] = f
        outcomes: list[FileOutcome] = []

        async def report(o: FileOutcome) -> None:
            outcomes.append(o)
            if on_outcome is not None:
                await on_outcome(o)

        # What the scan alone decides is reported before the RAG call.
        for f in planned:
            key = (f.source, f.relative_path)
            if f.cls is FileClass.UNREADABLE:
                early.append(_outcome(*key, "failed", error=f.error))
            elif key not in sent:
                row = rows[key]
                rules = checked.get(f.source)
                left_out = rules is not None and rules.covers(f.relative_path)
                status: Status = (
                    ("ignored" if left_out else "missing")
                    if f.cls is FileClass.MISSING
                    else "returned"
                    if f.cls is FileClass.RETURNED
                    else "unchanged"
                )
                early.append(_outcome(*key, status, row.pages, row.chunks, row.error))
        for o in early:
            await report(o)

        async def commit(f: PlannedFile, o: RagFileOutcome) -> None:
            # A stored cause holds no absolute path, whatever the worker answered.
            o = o.model_copy(update={"error": without_path(o.error, _UNSHOWN_WORKER_CAUSE)})
            await self._catalog.save(subject, index, [_material(f, o, now)])
            await report(FileOutcome(**o.model_dump(exclude={"sha256"})))

        stopped = False
        if sent:
            stopped = cancel is not None and cancel.is_set()
            try:
                if not stopped:
                    stopped = await self._prepare(cancel)
                if not stopped:
                    stopped = await self._index(subject, index, sent, commit, cancel)
            except (RagFailed, RagUnavailable) as exc:
                if not await watch.ended(exc):
                    raise
                stopped = True

        cache_warnings: list[CacheWarning] = []
        # A run that no cancel stopped is complete, so it cleans up, however late the cancel came.
        if not stopped:
            current, removed = await asyncio.to_thread(
                _reconciliation_targets, plans, await self._rows(subject, index), checked
            )
            # Outcomes go before passages: a cleanup that fails afterwards leaves the file
            # waiting, never searchable without its text.
            await self._catalog.drop_removed(
                subject, [(f.source, f.relative_path) for f in removed]
            )
            try:
                for warning in await self._rag.prune_cache(subject, current, removed):
                    if warning not in cache_warnings:
                        cache_warnings.append(warning)
            except (RagFailed, RagUnavailable) as exc:
                log.warning("cache prune failed for %s: %s", subject, type(exc).__name__)
                if "prune_failed" not in cache_warnings:
                    cache_warnings.append("prune_failed")
                await watch.ended(exc)
            try:
                await self._evidence.revalidate(subject, index, cancel)
            except Exception as exc:  # noqa: BLE001 - the files are indexed; the next run retries
                log.warning("evidence recheck failed for %s: %s", subject, type(exc).__name__)
                await watch.ended(exc)

        result = IndexResult(
            subject=subject,
            linked=None,
            files=sorted(outcomes, key=lambda o: (o.source, o.relative_path)),
            unavailable_sources=[p.source for p in plans if not p.available],
        )
        return IndexRun(result, stopped, cache_warnings)

    async def _rows(self, subject: str, index: str) -> dict[tuple[str, str], Material]:
        return {
            (m.source, m.relative_path): m for m in await self._catalog.materials(subject, index)
        }

    async def _mirror(
        self,
        subject: str,
        source: Source,
        folder: Path,
        before: os.stat_result | None,
        cancel: asyncio.Event | None,
        rules: IgnoreRules | None,
    ) -> bool:
        """Copy the files a scan of `folder` would read under `rules`, and the rules, and swap
        them in as the source's copy. `before` is what `folder` was when the run began. True when
        cancel stopped it first. Raises CopyFailed; either way the copy stays."""

        def cancelled() -> bool:
            return cancel is not None and cancel.is_set()

        kept = _kept(source)
        try:
            walk = await asyncio.to_thread(_walk_to_copy, folder, rules, before, kept)
            if walk.unlisted:
                raise _unlisted(folder, walk, kept)
            if not walk.files:
                found = walk
                if rules is not None:  # the rules may have left every file out
                    found = await asyncio.to_thread(_walk_to_copy, folder, None, before, kept)
                if not found.files:
                    if found.unlisted:  # what could not be seen may hold the files
                        raise _unlisted(folder, found, kept)
                    raise CopyFailed(f"{folder} holds no file to index — {kept}")
            if cancelled():
                return True
            staged = self._catalog.transfer("copy")
            swapping = False
            try:
                for relative_path, f in walk.files.items():
                    if cancelled():
                        break
                    await run_to_end(_copy, f.path, staged / relative_path)
                if rules is not None:
                    await run_to_end(_write_rules, staged, rules.raw)
                if cancelled():
                    return True
                swapping = True
                await self._catalog.place_copy(subject, source.name, staged)
            finally:
                if not swapping:  # once started, the swap owns the staging folder
                    await asyncio.to_thread(shutil.rmtree, staged, ignore_errors=True)
        except ReplacedCopySetAside as exc:
            raise CopyFailed(str(exc)) from exc
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise CopyFailed(f"the disk is full — could not copy {folder}; {kept}") from exc
            if not await asyncio.to_thread(_stayed, folder, before):
                raise _unreachable(folder, kept) from exc
            raise CopyFailed(f"could not copy {folder}: {exc}; {kept}") from exc
        return False

    async def _prepare(self, cancel: asyncio.Event | None) -> bool:
        """Fetch missing indexing models before sending files; True when cancel wins the wait."""
        if cancel is None:
            await self._rag.prepare()
            return False
        prepare_task = asyncio.create_task(self._rag.prepare())
        cancel_task = asyncio.create_task(cancel.wait())
        consume_prepare = True
        try:
            done, _ = await asyncio.wait(
                {prepare_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if prepare_task in done:
                cancel_task.cancel()
                await asyncio.gather(cancel_task, return_exceptions=True)
                consume_prepare = False
                prepare_task.result()
                return cancel.is_set()
            return True
        finally:
            for task in (prepare_task, cancel_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(prepare_task, cancel_task, return_exceptions=True)
            if consume_prepare and prepare_task.done() and not prepare_task.cancelled():
                prepare_task.exception()

    async def _index(
        self,
        subject: str,
        index: str,
        sent: dict[tuple[str, str], PlannedFile],
        commit: Callable[[PlannedFile, RagFileOutcome], Awaitable[None]],
        cancel: asyncio.Event | None,
    ) -> bool:
        """One streamed RAG run over the sent files; True when it stopped on a cancel."""
        operation = uuid4().hex
        request = RagIndexRequest(
            subject=subject,
            representation=index,
            operation=operation,
            files=[
                RagFile(
                    source=f.source,
                    relative_path=f.relative_path,
                    path=str(f.path),
                    sha256=str(f.sha256),
                )
                for f in sent.values()
            ],
        )
        accepted = asyncio.Event()
        watcher = (
            None
            if cancel is None
            else asyncio.create_task(self._forward(cancel, accepted, operation))
        )
        done: RagIndexDone | None = None
        unanswered = dict(sent)
        try:
            # aclosing: a failure mid-stream closes the connection at once, which stops the run
            # after the service's current file.
            async with aclosing(self._rag.index(request, accepted)) as events:
                async for event in events:
                    accepted.set()  # an event proves acceptance, whatever the adapter signals
                    if isinstance(event, RagIndexDone):
                        done = event
                        continue
                    key = (event.source, event.relative_path)
                    named = f"{event.source}/{event.relative_path}"
                    if key not in sent:
                        raise RagFailed(
                            f"the RAG service returned an outcome for {named}, which was not sent"
                        )
                    if key not in unanswered:
                        raise RagFailed(f"the RAG service returned {named} twice")
                    if event.status == "indexed" and event.sha256 != sent[key].sha256:
                        raise RagFailed(
                            f"the RAG service indexed {named} at another revision than sent"
                        )
                    await commit(unanswered.pop(key), event)
        finally:
            if watcher is not None:
                watcher.cancel()
                await asyncio.wait([watcher])
        if done is not None and done.cancelled:
            # A cancelled run leaves the rest unprocessed, with no outcome.
            return True
        for f in unanswered.values():
            # A finished run answers for every file sent.
            o = RagFileOutcome(
                source=f.source,
                relative_path=f.relative_path,
                status="failed",
                pages=None,
                chunks=0,
                error="the RAG service returned no outcome for this file",
            )
            await commit(f, o)
        return False

    async def _forward(
        self, cancel: asyncio.Event, accepted: asyncio.Event, operation: str
    ) -> None:
        await cancel.wait()
        # The service knows an operation once it has accepted the request, and it checks for a
        # stop before each file: forwarding at acceptance, not at the first outcome, stops a run
        # cancelled during its first file before the second.
        await accepted.wait()
        try:
            await self._rag.cancel(operation)
        except Exception as exc:  # noqa: BLE001 - the run reads its stream to the end either way
            log.warning("could not ask the RAG service to stop operation %s: %s", operation, exc)


@command
@dataclass(frozen=True)
class RunIndexJob(Command[IndexRun]):
    """Internal command dispatched by the job runner so indexing executes inside Mediary."""

    subject: str
    index: str
    sources: tuple[str, ...] | None
    on_outcome: OnOutcome | None = None
    cancel: asyncio.Event | None = None
    mirror: Mapping[str, str] | None = None


class RunIndexJobHandler:
    def __init__(self, indexer: SourceIndexer) -> None:
        self._indexer = indexer

    async def handle(self, cmd: RunIndexJob) -> IndexRun:
        sources = None if cmd.sources is None else list(cmd.sources)
        return await self._indexer.run(
            cmd.subject, cmd.index, sources, cmd.on_outcome, cmd.cancel, cmd.mirror
        )
