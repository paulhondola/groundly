"""The scan planner: classifies a source folder's files against what is recorded, using size and
mtime as the fast path and sha256 only when they differ. Pure: the caller supplies the digest."""

import codecs
import re
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class UnknownSource(LookupError):
    def __init__(self, subject: str, name: str, known: Sequence[str]) -> None:
        listed = ", ".join(known) if known else "none yet"
        super().__init__(f"no source named {name} in {subject} — its sources: {listed}")


class CopyFailed(RuntimeError):
    """A folder could not be copied into its subject; the previous copy is kept."""


class IgnoreRulesFaulty(RuntimeError):
    """A source's ignore file cannot be followed; the message names each fault on one line."""

    def __init__(self, faults: Sequence[str]) -> None:
        named = list(faults[:10])
        if len(faults) > 10:
            named.append(f"and {len(faults) - 10} more")
        super().__init__(" ".join("; ".join(named).splitlines()))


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
    unlisted: frozenset[str] = frozenset()


def under(relative_path: str, unlisted: Collection[str]) -> bool:
    """Whether the path is one of `unlisted` or lies below one."""
    parts = relative_path.split("/")
    return any("/".join(parts[:n]) in unlisted for n in range(1, len(parts) + 1))


def _planned(
    source: str, f: DiskFile, cls: FileClass, sha: str | None, error: str | None = None
) -> PlannedFile:
    return PlannedFile(source, f.relative_path, cls, f.path, sha, f.size, f.mtime_ns, error)


def plan_source(
    source: str,
    disk: Mapping[str, DiskFile] | None,
    recorded: Mapping[str, Recorded],
    digest: Callable[[DiskFile], str],
    unlisted: Collection[str] = frozenset(),
    indexed: Mapping[str, str] | None = None,
    ignored: Callable[[str], bool] = lambda _: False,
) -> SourcePlan:
    """`disk` is None when the source folder is unreachable: nothing is then marked missing.
    Recorded files at or under an `unlisted` path (a folder that could not be listed, a file that
    could not be looked at) are left out too, unless `ignored` says a rule leaves them out: that
    is known from the path alone. `digest` may add the file it raises for to `unlisted`: nothing
    is then known of it, and it is planned as nothing.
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
                if rel in unlisted:
                    continue
                # The error's own text holds the path, and this cause reaches agents and the page.
                cause = f"cannot read: {exc.strerror or type(exc).__name__}"
                planned.append(_planned(source, f, FileClass.UNREADABLE, None, cause))
                continue
        if r is None:
            planned.append(_planned(source, f, FileClass.NEW, sha))
        elif sha != r.sha256:
            planned.append(_planned(source, f, FileClass.MODIFIED, sha))
        elif r.status in (None, "failed") or (
            indexed is not None and r.status == "indexed" and indexed.get(rel) != sha
        ):
            planned.append(_planned(source, f, FileClass.RETRY, sha))
        elif not r.available:
            planned.append(_planned(source, f, FileClass.RETURNED, sha))
        else:
            planned.append(_planned(source, f, FileClass.UNCHANGED, sha))
    for rel, r in recorded.items():
        if rel not in disk and r.available and (not under(rel, unlisted) or ignored(rel)):
            planned.append(
                PlannedFile(source, rel, FileClass.MISSING, None, r.sha256, r.size, r.mtime_ns)
            )
    return SourcePlan(
        source,
        available=True,
        files=sorted(planned, key=lambda p: p.relative_path),
        unlisted=frozenset(unlisted),
    )


MAX_RULES_BYTES = 64 * 1024


class _BadPattern(ValueError):
    """What is wrong with a pattern, and how to correct it."""


@dataclass(frozen=True)
class IgnorePattern:
    ignores: bool
    folders_only: bool
    whole_path: bool
    regex: re.Pattern[str]


@dataclass(frozen=True)
class IgnoreRules:
    """The rules of one source, as in .gitignore: the last pattern that matches decides."""

    raw: bytes  # the file as it was checked
    patterns: tuple[IgnorePattern, ...]

    def ignores(self, relative_path: str, folder: bool) -> bool:
        """For an entry whose folders are not ignored."""
        path = unicodedata.normalize("NFC", relative_path)
        name = path.rpartition("/")[2]
        for p in reversed(self.patterns):
            if (folder or not p.folders_only) and p.regex.fullmatch(path if p.whole_path else name):
                return p.ignores
        return False

    def covers(self, relative_path: str) -> bool:
        """For a file known only by its path: itself or a folder above it is ignored."""
        parts = relative_path.split("/")
        folders = ("/".join(parts[:n]) for n in range(1, len(parts)))
        return any(self.ignores(f, True) for f in folders) or self.ignores(relative_path, False)


def _bracket(glob: str, i: int) -> tuple[str, int]:
    """The regex of the bracket expression that opens at `i`, and the index after it."""
    negated = glob[i + 1 : i + 2] in ("!", "^")
    i = first = i + 1 + negated
    out = ""
    while (c := glob[i : i + 1]) != "]" or i == first:
        if glob.startswith("[:", i):
            raise _BadPattern("classes such as [:digit:] don't work here — write [0-9]")
        i += c == "\\"
        low = high = glob[i : i + 1]
        i += 1
        if glob[i : i + 1] == "-" and glob[i + 1 : i + 2] != "]":
            i += 1 + (glob[i + 1 : i + 2] == "\\")
            high = glob[i : i + 1]
            i += 1
        if not low or not high:
            raise _BadPattern("a [ is never closed — add ], or write \\[ for the character itself")
        if high < low:
            raise _BadPattern("a range in [ ] runs backwards — swap its two ends")
        out += f"{re.escape(low)}-{re.escape(high)}"
    return (f"[^/{out}]" if negated else f"(?!/)[{out}]"), i + 1


def _segment(glob: str) -> str:
    """The regex of one name. Between two `*` the leftmost match is always enough, so an atomic
    group keeps a pattern with many `*` from backtracking for minutes."""
    pieces, i = [""], 0
    while i < len(glob):
        c = glob[i]
        i += 1
        if c == "*":
            pieces.append("")
        elif c == "?":
            pieces[-1] += "[^/]"
        elif c == "[":
            piece, i = _bracket(glob, i - 1)
            pieces[-1] += piece
        elif c == "\\":
            if i == len(glob):
                raise _BadPattern("it ends with a \\ — remove it, or write \\\\")
            pieces[-1] += re.escape(glob[i])
            i += 1
        else:
            pieces[-1] += re.escape(c)
    first, *rest = pieces
    if not rest:
        return first
    return first + "".join(f"(?>[^/]*?{p})" for p in rest[:-1]) + f"[^/]*{rest[-1]}"


def _path(glob: str) -> str:
    """The regex of a pattern with a `/` in it. `**` stands for any number of folders."""
    blocks: list[list[str]] = [[]]
    for name in glob.split("/"):
        if len(name) > 1 and not name.strip("*"):
            blocks.append([])
        else:
            blocks[-1].append(_segment(name))
    first, *rest = ["/".join(b) for b in blocks]
    if not rest:
        return first
    middle = "".join(f"(?>(?:[^/]+/)*?{b}/)" for b in rest[:-1] if b)
    return (first and first + "/") + middle + (f"(?:[^/]+/)*{rest[-1]}" if rest[-1] else ".+")


def _pattern(line: str) -> IgnorePattern | None:
    """The pattern on one line; None for a blank line or a comment."""
    body = line.rstrip(" ")
    if body != line and (len(body) - len(body.rstrip("\\"))) % 2:
        body += " "  # `\ ` keeps one trailing space
    if not body or body.startswith("#"):
        return None
    ignores = not body.startswith("!")
    glob = body if ignores else body[1:]
    if "//" in glob:
        raise _BadPattern("it holds // — write a single /")
    folders_only = glob.endswith("/")
    glob = glob.removesuffix("/")
    if not glob:
        raise _BadPattern("it names nothing — remove it")
    whole_path = "/" in glob
    regex = _path(glob.removeprefix("/")) if whole_path else _segment(glob)
    return IgnorePattern(ignores, folders_only, whole_path, re.compile(regex, re.DOTALL))


def parse_rules(raw: bytes) -> tuple[IgnoreRules | None, list[str]]:
    """The rules, or None and what is wrong with the file, each fault with its line."""
    if len(raw) > MAX_RULES_BYTES:
        return None, ["is over 64 KB — shorten it"]
    body = raw.removeprefix(codecs.BOM_UTF8)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = body.count(b"\n", 0, exc.start) + 1
        return None, [f"line {line}: not UTF-8 — save the file as UTF-8"]
    patterns: list[IgnorePattern] = []
    faults: list[str] = []
    for number, line in enumerate(text.split("\n"), 1):
        try:
            pattern = _pattern(unicodedata.normalize("NFC", line.removesuffix("\r")))
        except _BadPattern as exc:
            faults.append(f"line {number}: {exc}")
            continue
        if pattern is not None:
            patterns.append(pattern)
    return (None, faults) if faults else (IgnoreRules(raw, tuple(patterns)), [])
