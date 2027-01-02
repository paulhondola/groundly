"""The bundle format: its parts and what each rests on, its manifest, limits and path rules.

A manifest comes from a stranger. Reading one either gives a manifest whose names and paths are
safe to build folders from, or raises InvalidBundle with the cause. Its strings are data."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, get_args

PARTS = ("materials", "index", "map", "questions")
RESTS_ON = {"materials": None, "index": None, "map": "index", "questions": "map"}
FORMAT = 1
MAX_ENTRIES, MAX_MANIFEST_BYTES, SPARE_BYTES = 100_000, 64 * 2**20, 10**9
MAX_DIRECTORY_BYTES = 64 * 2**20  # the zip's own directory
REPRESENTATION_KIND = "classic-rag"
DATA_ENTRIES = {
    "index": ("index/passages.jsonl", "index/vectors.f32"),
    "map": ("map/topics.jsonl", "map/evidence.jsonl"),
    "questions": ("questions/questions.jsonl", "questions/evidence.jsonl"),
}
# A backup is a bundle's format unzipped, with the test history as one more part. `BACKUP_FORMAT`
# numbers the folder, which `MARKER` marks; a course's list in it is numbered by `FORMAT`.
BACKUP_FORMAT = 1
MARKER = "groundly-backup.json"
HISTORY_ENTRY = "progress/tests.jsonl"
BACKUP_MESSAGE = "this is a backup, not a bundle — only `groundly restore <folder>` takes it"
_LIST_REQUIRED = ("materials", "map", "questions", "progress")
_LIST_PARTS = ("materials", "index", "map", "questions", "progress")
_LIST_ENTRIES = DATA_ENTRIES | {"progress": (HISTORY_ENTRY,)}
Missing = Literal["unplugged", "gone", "changed", "unreadable"]
# The folders a scan never enters; a path through one would be imported and then never seen.
IGNORED_SEGMENTS = frozenset({"node_modules", "venv", "dist", "build", "__pycache__", "target"})

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_PART = r"\.[0-9a-f]{32}\.part"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MAX_SEGMENT_BYTES = 255
# Comparing paths for clashes costs the square of their depth.
_MAX_SEGMENTS = 64
_MAX_INTEGER = 2**63 - 1  # the largest a column holds
_MAX_PAGES = 1_000_000
_MAX_TITLE, _MAX_SHORT = 200, 100
_MAX_INDEX = 64
_MAX_QUOTED = 200
# The temporary names a backup makes, each beside the file it becomes: of the marker, of a
# course's list and of a file under `files/`. Match them whole.
MARKER_PART = re.compile(re.escape(f".{MARKER}") + _PART)
LIST_PART = re.compile(r"\.bundle\.json" + _PART)
FILE_PART = re.compile(r"\.[0-9a-f]{64}" + _PART)
STORED_NAME = _SHA256

Stored = Literal["stored", "changed", "gone", "unreadable"]


class BackupFolderRefused(ValueError):
    """The folder a student chose can't hold a backup. Nothing was written."""


class BackupFolderFailed(RuntimeError):
    """A backup's folder failed, or holds something a backup doesn't follow or read."""


class NotABackup(RuntimeError):
    pass


ZIP_FIRST = "unzip it first — if the drive gave you several, unzip them all into one folder"


class BackupChanged(RuntimeError):
    """The list in the folder is not the one the student was shown."""

    def __init__(self, subject: str) -> None:
        super().__init__(
            f"the backup of {subject} changed since it was shown — run `groundly restore` again"
        )


class OtherList(RuntimeError):
    """The course's list in the folder is not the one the caller allowed."""


class BackupStopped(Exception):
    """The caller's `stop` said so."""


class SourceGone(OSError):
    """No regular file is at the path."""


class SourceUnreadable(OSError):
    """The file is there, but opening it fails."""


@dataclass(frozen=True)
class Found:
    """A folder in a backup."""

    name: str
    link: bool
    listed: bool  # an entry `bundle.json` is in it, readable or not


class InvalidParts(ValueError):
    pass


class InvalidBundle(ValueError):
    pass


def quoted(value: object) -> str:
    """`repr` of a value from a bundle, cut so that a cause written after it stays in sight."""
    text = repr(value)
    return text if len(text) <= _MAX_QUOTED else f"{text[:_MAX_QUOTED]}..."


class BundleNotFound(LookupError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"no bundle at {path}")


@dataclass(frozen=True)
class BundleFile:
    """One line of the file list."""

    source: str
    relative_path: str
    sha256: str
    size: int
    pages: int | None


@dataclass(frozen=True)
class BackupFile(BundleFile):
    """One line of a backup's file list."""

    indexed: bool
    missing: Missing | None  # why its bytes aren't in the backup


@dataclass(frozen=True)
class Entry:
    """A data entry of the zip."""

    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Pin:
    model: str
    revision: str
    dimensions: int


@dataclass(frozen=True)
class BundleManifest:
    subject: str
    title: str | None
    parts: tuple[str, ...]  # in PARTS order
    files: tuple[BundleFile, ...]  # sorted by (source, relative_path)
    entries: tuple[Entry, ...]  # the DATA_ENTRIES of the parts present
    pin: Pin | None  # set exactly when "index" is a part, like the representation
    representation: str | None
    representation_kind: str | None
    passages: int
    topics: int
    questions: int
    written_at: str
    groundly_version: str
    format: int = FORMAT


@dataclass(frozen=True, kw_only=True)
class BackupList(BundleManifest):
    """A course's `bundle.json` in a backup. Its representation is set with or without "index"."""

    files: tuple[BackupFile, ...]
    tests: int


def _in_order(names: Sequence[str]) -> tuple[str, ...]:
    """The named parts in PARTS order, each known, named once and beside what it rests on."""
    if not names:
        raise InvalidParts("no part is named")
    for name in names:
        if name not in PARTS:
            raise InvalidParts(f"unknown part {quoted(name)}: the parts are {', '.join(PARTS)}")
    if len(set(names)) != len(names):
        raise InvalidParts("a part is named twice")
    for name in names:
        base = RESTS_ON[name]
        if base is not None and base not in names:
            raise InvalidParts(f"the {name} part rests on {base} — name {base} too")
    return tuple(p for p in PARTS if p in names)


def parse_parts(text: str | None) -> tuple[str, ...]:
    if text is None:
        return PARTS
    return _in_order([p.strip() for p in text.split(",")])


def manifest_bytes(manifest: BundleManifest) -> bytes:
    return json.dumps(asdict(manifest), sort_keys=True, ensure_ascii=False).encode("utf-8")


def list_digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def stored_files(listed: BackupList) -> dict[str, int]:
    """Every name under `files/` the list needs, with its size."""
    found: dict[str, int] = {}
    for item in (*listed.entries, *(f for f in listed.files if f.missing is None)):
        if found.setdefault(item.sha256, item.size) != item.size:
            raise InvalidBundle(f"{item.sha256} is listed with two sizes")
    return found


def material_entry(file: BundleFile) -> str:
    return f"materials/{file.source}/{file.relative_path}"


def expected_entries(manifest: BundleManifest) -> dict[str, tuple[str, int]]:
    """Every zip entry besides bundle.json, with its sha256 and size."""
    entries = {e.path: (e.sha256, e.size) for e in manifest.entries}
    if "materials" in manifest.parts:
        # A backup's missing file has no bytes anywhere.
        entries |= {
            material_entry(f): (f.sha256, f.size)
            for f in manifest.files
            if not (isinstance(f, BackupFile) and f.missing)
        }
    return entries


def sentence(subject: str, parts: Sequence[str]) -> str:
    """What the student is told a bundle of these parts holds."""
    if "index" not in parts:
        return f"this bundle contains only the files indexed in {subject}"
    what = "everything" if "materials" in parts else "the text"
    text = f"this bundle contains {what} indexed in {subject}"
    if "map" in parts:
        text += ", including its topic map"
    if "questions" in parts:
        text += " and its questions with their answers"
    if "materials" not in parts:
        text += ", but not the files themselves"
    return text


def _fields(value: Any, names: Sequence[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidBundle(f"{where} must be a JSON object")
    for key in value:
        if key not in names:
            raise InvalidBundle(f"{where} has an unknown key {quoted(key)}")
    for key in names:
        if key not in value:
            raise InvalidBundle(f"{where} has no {quoted(key)}")
    return value


def _list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidBundle(f"{what} must be a list")
    return value


def _str(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise InvalidBundle(f"{what} must be text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidBundle(f"{what} is not valid UTF-8: {quoted(value)}") from None
    return value


def _short(value: Any, what: str) -> str:
    text = _str(value, what)
    if not 0 < len(text) <= _MAX_SHORT or any(unicodedata.category(c) == "Cc" for c in text):
        raise InvalidBundle(
            f"{what} must be 1 to {_MAX_SHORT} characters without control characters"
        )
    return text


def _int(value: Any, what: str, low: int = 0, high: int = _MAX_INTEGER) -> int:
    # bool and float compare equal to integers, so the type itself is checked
    if type(value) is not int or not low <= value <= high:
        raise InvalidBundle(f"{what} must be a whole number from {low} to {high}")
    return value


def _sha256(value: Any, what: str) -> str:
    text = _str(value, what)
    if not _SHA256.fullmatch(text):
        raise InvalidBundle(f"{what} must be 64 lowercase hex characters")
    return text


def _segment(segment: str) -> None:
    if len(segment.encode("utf-8")) > _MAX_SEGMENT_BYTES:
        raise InvalidBundle(f"{quoted(segment)} is longer than {_MAX_SEGMENT_BYTES} bytes")


def _name(value: Any, kind: str) -> str:
    name = _str(value, kind)
    if not _NAME.fullmatch(name):
        raise InvalidBundle(f"invalid {kind} name {quoted(name)}: use letters, digits, - and _")
    _segment(name)
    return name


def _relative_path(value: Any) -> str:
    path = _str(value, "relative_path")
    # Counted before the split: a hostile path holds millions of segments.
    if (depth := path.count("/") + 1) > _MAX_SEGMENTS:
        raise InvalidBundle(
            f"a path of {depth} segments, over {_MAX_SEGMENTS}: it starts {quoted(path[:80])}"
        )
    if "\\" in path or "\0" in path:
        raise InvalidBundle(f"{quoted(path)} holds a backslash or a NUL")
    segments = path.split("/")
    for segment in segments:
        if not segment:
            raise InvalidBundle(f"{quoted(path)} is not a relative path: it has an empty segment")
        if segment.startswith("."):
            raise InvalidBundle(f"{quoted(path)} has a segment that starts with '.'")
        _segment(segment)
    for folder in segments[:-1]:
        if folder in IGNORED_SEGMENTS:
            raise InvalidBundle(f"{quoted(path)} is inside {folder}, a folder Groundly never scans")
    return path


def _file(value: Any) -> BundleFile:
    d = _fields(value, tuple(BundleFile.__dataclass_fields__), "a file")
    pages = d["pages"]
    return BundleFile(
        source=_name(d["source"], "source"),
        relative_path=_relative_path(d["relative_path"]),
        sha256=_sha256(d["sha256"], "a file's sha256"),
        size=_int(d["size"], "a file's size"),
        pages=None if pages is None else _int(pages, "a file's pages", 1, _MAX_PAGES),
    )


def _list_file(value: Any) -> BackupFile:
    d = _fields(value, tuple(BackupFile.__dataclass_fields__), "a file")
    indexed, missing = d["indexed"], d["missing"]
    if type(indexed) is not bool:
        raise InvalidBundle("a file's indexed must be true or false")
    if missing is not None and _str(missing, "a file's missing") not in get_args(Missing):
        raise InvalidBundle(f"a file's missing can't be {quoted(missing)}")
    base = _file({key: d[key] for key in BundleFile.__dataclass_fields__})
    if not indexed and base.pages is not None:
        raise InvalidBundle("a file's pages are set though it isn't indexed")
    return BackupFile(**asdict(base), indexed=indexed, missing=missing)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _clashes(files: Sequence[BundleFile]) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Every case of two listed files that would land on one another on a disk that ignores case
    and Unicode form: the cause, and the files it is about."""
    paths = [f"{f.source}/{f.relative_path}" for f in files]
    # Sorted by segments, a file comes before whatever lies under a folder of its name.
    keyed = sorted((tuple(_fold(p).split("/")), p) for p in paths)
    held: dict[tuple[str, ...], str] = {}
    for key, path in keyed:
        for length in range(1, len(key)):
            if (other := held.get(key[:length])) is not None:
                yield (
                    f"{quoted(other)} is both a file and a folder of {quoted(path)}",
                    (other, path),
                )
        if (other := held.get(key)) is None:
            held[key] = path
        elif other == path:
            yield f"{quoted(path)} is listed twice", (path,)
        else:
            yield (
                f"{quoted(other)} and {quoted(path)} would be the same file on this disk",
                (other, path),
            )
    sources: dict[str, str] = {}
    for source in sorted({f.source for f in files}):
        other = sources.setdefault(source.casefold(), source)
        if other != source:
            cause = f"sources {quoted(other)} and {quoted(source)} would be one folder on this disk"
            both = tuple(
                f"{f.source}/{f.relative_path}" for f in files if f.source in (other, source)
            )
            yield cause, both


def _check_files_stay_apart(files: Sequence[BundleFile]) -> None:
    if clash := next(_clashes(files), None):
        raise InvalidBundle(clash[0])


def refuse_unimportable(subject: str, files: Sequence[BundleFile]) -> None:
    """Raise NotExportable over every file name `read_manifest` would refuse, not only the
    first, which is all an import needs."""
    offenders: dict[str, str] = {}  # file -> the first cause naming it
    for f in files:
        try:
            _relative_path(f.relative_path)
        except InvalidBundle as e:
            offenders.setdefault(f"{f.source}/{f.relative_path}", str(e))
    for cause, paths in _clashes(files):
        for path in paths:
            offenders.setdefault(path, cause)
    if offenders:
        named = sorted(offenders)
        count = "1 file has a name" if len(named) == 1 else f"{len(named)} files have names"
        cause = offenders[named[0]]
        listed = _named([repr(path) for path in named])
        raise NotExportable(subject, f"{count} import would refuse ({cause}): {listed}")


def _entries(
    value: Any, parts: tuple[str, ...], by_part: Mapping[str, Sequence[str]]
) -> tuple[Entry, ...]:
    found: dict[str, Entry] = {}
    for item in _list(value, "entries"):
        d = _fields(item, ("path", "sha256", "size"), "an entry")
        path = _str(d["path"], "an entry's path")
        if path in found:
            raise InvalidBundle(f"entry {quoted(path)} is listed twice")
        found[path] = Entry(
            path,
            _sha256(d["sha256"], "an entry's sha256"),
            _int(d["size"], "an entry's size"),
        )
    expected = [path for part in parts for path in by_part.get(part, ())]
    for path in expected:
        if path not in found:
            raise InvalidBundle(f"entry {path} is missing")
    for path in found:
        if path not in expected:
            raise InvalidBundle(f"entry {quoted(path)} belongs to no part of this bundle")
    return tuple(found[path] for path in expected)


def _representation(value: Any) -> str:
    # It names a folder. Whether a preset goes by it is RAG's to decide.
    text = _str(value, "representation")
    if len(text) > _MAX_INDEX:
        raise InvalidBundle(f"the representation name is over {_MAX_INDEX} characters")
    return _name(text, "representation")


def _index_fields(
    d: dict[str, Any], parts: tuple[str, ...], *, always_named: bool = False
) -> tuple[Pin | None, str | None, str | None]:
    """The pin and the representation: all three with the index part, none without it. A backup
    names its representation even without."""
    if "index" not in parts:
        for key in ("pin", "representation", "representation_kind"):
            if d[key] is not None and not (always_named and key == "representation"):
                raise InvalidBundle(f"{key} is set in a bundle without the index part")
        named = _representation(d["representation"]) if always_named else None
        return None, named, None
    p = _fields(d["pin"], ("model", "revision", "dimensions"), "pin")
    pin = Pin(
        _short(p["model"], "the pin's model"),
        _short(p["revision"], "the pin's revision"),
        _int(p["dimensions"], "the pin's dimensions", 1),
    )
    representation = _representation(d["representation"])
    kind = _short(d["representation_kind"], "representation_kind")
    if kind != REPRESENTATION_KIND:
        raise InvalidBundle(
            f"this Groundly cannot serve representation {quoted(representation)} ({kind})"
        )
    return pin, representation, kind


def _load(raw: bytes) -> dict[str, Any]:
    """The JSON object of a `bundle.json` in this format."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise InvalidBundle(f"bundle.json is over {MAX_MANIFEST_BYTES // 2**20} MiB")
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise InvalidBundle("bundle.json is not JSON Groundly can read") from None
    if not isinstance(d, dict):
        raise InvalidBundle("bundle.json must be a JSON object")
    # Format and parts come first: a later Groundly's bundle is refused by what is new in it,
    # not by a key this one does not know.
    version = d.get("format")
    if type(version) is not int:  # never quoted: it may nest deeper than repr can walk
        raise InvalidBundle("format must be a whole number")
    if version != FORMAT:
        raise InvalidBundle(
            f"unknown bundle format {quoted(version)} — this Groundly reads {FORMAT}"
        )
    return d


def _is_a_backups(d: dict[str, Any]) -> bool:
    parts, files = d.get("parts"), d.get("files")
    return (isinstance(parts, list) and "progress" in parts) or (
        isinstance(files, list)
        and any(isinstance(f, dict) and ("missing" in f or "indexed" in f) for f in files)
    )


def _parts_of(d: dict[str, Any]) -> list[str]:
    return [_str(p, "a part") for p in _list(d.get("parts"), "parts")]


def _common(
    d: dict[str, Any],
    parts: tuple[str, ...],
    by_part: Mapping[str, Sequence[str]],
    file: Callable[[Any], BundleFile],
) -> dict[str, Any]:
    """What a bundle's manifest and a backup's list share, checked."""
    title = d["title"]
    if title is not None and not 0 < len(_str(title, "title")) <= _MAX_TITLE:
        raise InvalidBundle(f"title must be 1 to {_MAX_TITLE} characters")
    written_at = _short(d["written_at"], "written_at")
    try:
        datetime.fromisoformat(written_at)
    except ValueError:
        raise InvalidBundle(f"written_at {quoted(written_at)} is not an ISO-8601 time") from None
    if "T" not in written_at:
        raise InvalidBundle(f"written_at {quoted(written_at)} is not an ISO-8601 time")

    listed = _list(d["files"], "files")
    entries = _entries(d["entries"], parts, by_part)
    count = 1 + len(entries) + (len(listed) if "materials" in parts else 0)
    if count > MAX_ENTRIES:
        raise InvalidBundle(f"{count} entries: a bundle holds at most {MAX_ENTRIES}")
    files = tuple(sorted((file(f) for f in listed), key=lambda f: (f.source, f.relative_path)))
    _check_files_stay_apart(files)
    return {
        "subject": _name(d["subject"], "subject"),
        "title": title,
        "parts": parts,
        "files": files,
        "entries": entries,
        "passages": _int(d["passages"], "passages"),
        "topics": _int(d["topics"], "topics"),
        "questions": _int(d["questions"], "questions"),
        "written_at": written_at,
        "groundly_version": _short(d["groundly_version"], "groundly_version"),
    }


def read_manifest(raw: bytes) -> BundleManifest:
    d = _load(raw)
    # Before any other check of parts or keys, which would refuse a backup for the wrong thing.
    if _is_a_backups(d):
        raise InvalidBundle(BACKUP_MESSAGE)
    try:
        parts = _in_order(_parts_of(d))
    except InvalidParts as e:
        raise InvalidBundle(str(e)) from None
    d = _fields(d, tuple(BundleManifest.__dataclass_fields__), "bundle.json")
    common = _common(d, parts, DATA_ENTRIES, _file)
    pin, representation, kind = _index_fields(d, parts)
    return BundleManifest(
        **common, pin=pin, representation=representation, representation_kind=kind
    )


def read_list(raw: bytes) -> BackupList:
    """A backup's list. Unlike a bundle it may hold a map without an index."""
    d = _load(raw)
    named = _parts_of(d)
    for name in named:
        if name not in _LIST_PARTS:
            raise InvalidBundle(f"unknown part {quoted(name)} in a backup")
    if len(set(named)) != len(named):
        raise InvalidBundle("a part is named twice")
    for name in _LIST_REQUIRED:
        if name not in named:
            raise InvalidBundle(f"a backup has no {name} part")
    parts = tuple(p for p in _LIST_PARTS if p in named)
    d = _fields(d, tuple(BackupList.__dataclass_fields__), "bundle.json")
    common = _common(d, parts, _LIST_ENTRIES, _list_file)
    if ("index" in parts) != any(f.indexed for f in common["files"]):
        raise InvalidBundle("the index part belongs to a list with an indexed file, and only then")
    pin, representation, kind = _index_fields(d, parts, always_named=True)
    return BackupList(
        **common,
        pin=pin,
        representation=representation,
        representation_kind=kind,
        tests=_int(d["tests"], "tests"),
    )


def _named(paths: Sequence[str]) -> str:
    return ", ".join(paths[:10])


class SubjectStale(RuntimeError):
    """The index lost listed files since the last scan: the files themselves didn't change."""

    def __init__(self, subject: str, paths: Sequence[str]) -> None:
        files = "1 file" if len(paths) == 1 else f"{len(paths)} files"
        super().__init__(
            f"the index no longer holds {files} of {subject} — run `groundly index {subject}`: "
            f"{_named(paths)}"
        )


class MaterialsUnavailable(RuntimeError):
    def __init__(self, subject: str, failed: Sequence[tuple[str, str]]) -> None:
        """`failed` is (file, cause); at most 10 files are named, grouped by cause."""
        count = "1 file" if len(failed) == 1 else f"{len(failed)} files"
        causes: dict[str, list[str]] = {}
        for path, cause in failed[:10]:
            causes.setdefault(cause, []).append(path)
        listed = "; ".join(f"{cause}: {_named(paths)}" for cause, paths in causes.items())
        super().__init__(
            f"{count} cannot be copied — run `groundly index {subject}`, or leave materials "
            f"out with `--parts`. {listed}"
        )


class NotExportable(RuntimeError):
    def __init__(self, subject: str, cause: str) -> None:
        super().__init__(f"{subject} cannot be exported: {cause}")


@dataclass(frozen=True)
class ExportPart:
    """What one part adds to a bundle: how many things and, for the course files, their bytes.
    Another part's size is known only once it is prepared."""

    name: str
    size: int | None
    count: int


@dataclass(frozen=True)
class ExportSummary:
    file_name: str
    subject: str
    parts: tuple[ExportPart, ...]
    sentence: str
    waiting: int  # files the bundle lacks, counted when its rows were read
    failed: int


@dataclass(frozen=True)
class Exported:
    """A complete bundle in staging. `close` removes it, once the reply is over."""

    path: Path
    file_name: str
    size: int
    close: Callable[[], None]
    marked: int = 0  # citations the bundle carries as changed
    unread: int = 0  # citations of files the index failed to read, which it lacks


@dataclass(frozen=True)
class Prepared:
    """A bundle waiting to be downloaded, under an ID that can't be guessed."""

    id: str
    file_name: str
    size: int
    marked: int
    unread: int


class ExportGone(LookupError):
    def __init__(self) -> None:
        super().__init__("this download is no longer there — share the course again")


@dataclass(frozen=True)
class ImportSummary:
    """What a bundle holds, read from its manifest, and what importing it as `target` meets."""

    subject: str
    title: str | None
    target: str
    parts: tuple[str, ...]
    files: int
    passages: int
    topics: int
    questions: int
    written_at: str
    groundly_version: str
    exists: bool
    existing_questions: int


@dataclass(frozen=True)
class Held:
    """What a backup holds of one course. Without a list, the first four are None; a list over
    the size limit has a digest and a cause, but is not read."""

    raw: bytes | None
    digest: str | None
    listed: BackupList | None
    cause: str | None  # why the list can't be parsed
    names: Mapping[str, int]  # each file under `files/` with a backup's name, and its size
    temporary: tuple[str, ...]  # left in the course's folder or in `files/`


# A course's note of its backups: the lists it may overwrite, newest last, and the index it last
# wrote. A note that can't be read counts as none, so the student is asked.
NOTED_LISTS = 100
_NOTED_KEPT = 10


@dataclass(frozen=True)
class Listed:
    digest: str
    own: bool  # this course wrote the list itself
    kept: tuple[str, ...] | None  # the names that only the list it replaced names


@dataclass(frozen=True)
class Indexed:
    """The index as it was last written, under the fingerprint of the rows it was made from."""

    fingerprint: str
    entries: tuple[Entry, ...]
    pin: Pin
    kind: str
    passages: int


@dataclass(frozen=True)
class Note:
    lists: tuple[Listed, ...] = ()
    index: Indexed | None = None

    def _of(self, digest: str | None) -> Listed | None:
        return next((item for item in self.lists if item.digest == digest), None)

    def owns(self, digest: str | None) -> bool:
        return self._of(digest) is not None

    def wrote(self, digest: str | None) -> bool:
        found = self._of(digest)
        return found is not None and found.own

    def kept(self, digest: str) -> tuple[str, ...] | None:
        found = self._of(digest)
        return None if found is None else found.kept

    def noted(self, digest: str, kept: tuple[str, ...] | None, own: bool) -> "Note":
        """With `digest` as the newest list. One this course wrote stays its own."""
        added = Listed(digest, own or self.wrote(digest), kept)
        lists = [item for item in self.lists if item.digest != digest] + [added]
        lists = lists[-NOTED_LISTS:]
        older = len(lists) - _NOTED_KEPT
        lists = [replace(item, kept=None) if n < older else item for n, item in enumerate(lists)]
        return replace(self, lists=tuple(lists))

    def text(self) -> str:
        return json.dumps(asdict(self))


def read_note(text: str) -> Note:
    try:
        d = json.loads(text)
        lists = tuple(
            Listed(
                _sha256(item["digest"], "a digest"),
                item["own"] is True,
                None if item["kept"] is None else tuple(_sha256(n, "a name") for n in item["kept"]),
            )
            for item in d["lists"]
        )
        index = None
        if (found := d["index"]) is not None:
            pin = found["pin"]
            index = Indexed(
                _sha256(found["fingerprint"], "a fingerprint"),
                _entries(found["entries"], ("index",), DATA_ENTRIES),
                Pin(
                    _short(pin["model"], "a model"),
                    _short(pin["revision"], "a revision"),
                    _int(pin["dimensions"], "dimensions", 1),
                ),
                _short(found["kind"], "a kind"),
                _int(found["passages"], "passages"),
            )
    except (ValueError, KeyError, TypeError, RecursionError):
        return Note()
    return Note(lists[-NOTED_LISTS:], index)


@dataclass(frozen=True)
class OtherCopy:
    """A list in a backup that a course neither wrote nor was restored from. The counts and the
    time are None when it can't be read."""

    digest: str
    written_at: str | None
    questions: int | None
    tests: int | None


def readable_list(held: Held, subject: str) -> BackupList:
    """The list of `subject` as a restore may use it, or InvalidBundle with why not."""
    if held.digest is None:
        raise InvalidBundle("its backup never finished")
    if held.listed is None:
        raise InvalidBundle(held.cause)
    if held.listed.subject != subject:
        raise InvalidBundle(f"the list of {subject} in the backup folder names another course")
    stored_files(held.listed)  # refuses one file listed with two sizes
    return held.listed


@dataclass(frozen=True)
class Chosen:
    """A course to restore: the digest of the list that was shown, and the yes to replace."""

    subject: str
    digest: str
    replace: bool
