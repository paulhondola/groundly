"""The scan planner: classifies a source folder's files against what is recorded, using size and
mtime as the fast path and sha256 only when they differ. Pure: the caller supplies the digest."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class UnknownSource(LookupError):
    def __init__(self, subject: str, name: str, known: Sequence[str]) -> None:
        listed = ", ".join(known) if known else "none yet"
        super().__init__(f"no source named {name} in {subject} — its sources: {listed}")


class CopyFailed(RuntimeError):
    """A folder could not be copied into its subject; the previous copy is kept."""


@dataclass(frozen=True)
class DiskFile:
    relative_path: str
    path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class Recorded:
    sha256: str
    size: int
    mtime_ns: int
    status: str | None
    available: bool


class FileClass(StrEnum):
    NEW = "new"
    MODIFIED = "modified"
    UNCHANGED = "unchanged"
    RETRY = "retry"
    MISSING = "missing"
    RETURNED = "returned"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class PlannedFile:
    source: str
    relative_path: str
    cls: FileClass
    path: Path | None
    sha256: str | None
    size: int
    mtime_ns: int
    error: str | None = None


@dataclass(frozen=True)
class SourcePlan:
    source: str
    available: bool
    files: list[PlannedFile]
    unlisted: tuple[str, ...] = ()

    def to_index(self) -> list[PlannedFile]:
        wanted = (FileClass.NEW, FileClass.MODIFIED, FileClass.RETRY)
        return [f for f in self.files if f.cls in wanted]


def _planned(
    source: str, f: DiskFile, cls: FileClass, sha: str | None, error: str | None = None
) -> PlannedFile:
    return PlannedFile(source, f.relative_path, cls, f.path, sha, f.size, f.mtime_ns, error)


def plan_source(
    source: str,
    disk: Mapping[str, DiskFile] | None,
    recorded: Mapping[str, Recorded],
    digest: Callable[[DiskFile], str],
    unlisted: Sequence[str] = (),
    indexed: Mapping[str, str] | None = None,
) -> SourcePlan:
    """`disk` is None when the source folder is unreachable: nothing is then marked missing.
    Recorded files under an `unlisted` folder (one that could not be listed) are left out too.
    `indexed` is the revision the representation holds for each file; a file recorded indexed
    whose revision it does not hold (its index was lost or rebuilt) is indexed again."""
    if disk is None:
        return SourcePlan(source, available=False, files=[])
    planned: list[PlannedFile] = []
    for rel, f in disk.items():
        r = recorded.get(rel)

        if r is not None and (f.size, f.mtime_ns) == (r.size, r.mtime_ns):
            sha = r.sha256
        else:
            try:
                sha = digest(f)
            except OSError as exc:
                planned.append(
                    _planned(source, f, FileClass.UNREADABLE, None, f"cannot read: {exc}")
                )
                continue
        if r is None:
            planned.append(_planned(source, f, FileClass.NEW, sha))
        elif sha != r.sha256:
            planned.append(_planned(source, f, FileClass.MODIFIED, sha))
        elif r.status == "failed" or (
            indexed is not None and r.status == "indexed" and indexed.get(rel) != sha
        ):
            planned.append(_planned(source, f, FileClass.RETRY, sha))
        elif not r.available:
            planned.append(_planned(source, f, FileClass.RETURNED, sha))
        else:
            planned.append(_planned(source, f, FileClass.UNCHANGED, sha))
    for rel, r in recorded.items():
        under_unlisted = any(rel.startswith(u + "/") for u in unlisted)
        if rel not in disk and r.available and not under_unlisted:
            planned.append(
                PlannedFile(source, rel, FileClass.MISSING, None, r.sha256, r.size, r.mtime_ns)
            )
    return SourcePlan(
        source,
        available=True,
        files=sorted(planned, key=lambda p: p.relative_path),
        unlisted=tuple(unlisted),
    )
