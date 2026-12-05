"""Restore a backup folder, or Drive's zips of one, course by course.

The source is untrusted: a synced folder may be half-written and a zip may be hostile. Every
zip entry is checked (zip-slip, allowlist, duplicates, declared size) before anything is
extracted; a folder is read in place and nothing is written beside its files. Each course is
copied into its own folder under .imports/, checked against backup.json's hashes and the
import checks, and renamed into place whole: a failure leaves no partial course and never
stops the others.
"""

import os
import shutil
import sqlite3
import tempfile
import tomllib
import zipfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import ValidationError

from groundly.core import bundle, progress, store
from groundly.core.backup import (
    BackupError,
    BackupIndex,
    CourseIndex,
    _file_name,
    _sha256,
    adopt_install_id,
    machine_lock,
    read_index,
)
from groundly.core.config import Settings, load_settings, write_config
from groundly.core.manifest import Embedding, Manifest
from groundly.core.paths import groundly_home, validate_subject_name

PIN_SKIPPED = (
    "built with a different embedding model — run `groundly restore` in a terminal to re-embed it"
)
_EXISTS = "already here — choose replace to overwrite"
_MISMATCH = (
    "this course's files do not match the backup — the drive may still be syncing, or a "
    "backup was running; try again once it finishes"
)
_COURSE_FILES = ("manifest.json", "store.db", "progress.db")
_CONFIG_MAX_BYTES = 1024 * 1024
# Every dotless name Groundly itself creates in its home: a course is never placed there.
# Compared case-folded, as APFS and NTFS compare names.
_RESERVED = frozenset({"models", "install-id"})


def _incomplete(n: int) -> str:
    return (
        f"{n} course files missing or changed — the download may be incomplete (Drive "
        "splits large downloads: add every part) or still syncing"
    )


@dataclass
class Source:
    root: Path
    index: BackupIndex


@dataclass
class CoursePreview:
    name: str
    status: Literal["new", "exists"]
    bytes: int
    tests: int | None  # None when its progress.db is refused
    pin_matches: bool


@dataclass
class RestoreResult:
    restored: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)


@contextmanager
def open_source(paths: list[Path]) -> Iterator[Source]:
    """One backup folder, read in place, or the zips of one, extracted under .imports/ and
    removed on exit."""
    if len(paths) == 1 and paths[0].is_dir():
        root = paths[0].resolve()
        yield Source(root, _read_folder(root, str(paths[0])))
        return
    if any(p.is_dir() for p in paths):
        raise BackupError("give one backup folder, or every zip part of one — not both")
    imports = groundly_home() / ".imports"
    imports.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="restore-", dir=imports))
    try:
        _extract(paths, tmp)
        yield Source(tmp, _index(tmp, " + ".join(map(str, paths))))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _index(root: Path, label: str) -> BackupIndex:
    index = read_index(root)
    if index is None:
        raise BackupError(f"{label} is not a Groundly backup (no backup.json)")
    return index


def _hidden(name: str) -> bool:
    """Finder's and drive clients' dotfiles (.DS_Store, temp files): never restored, so
    never a reason to refuse a backup."""
    return PurePosixPath(name).name.startswith(".")


def _check_free(need: int) -> None:
    # Measured on the nearest folder that exists: opening a backup on a computer with no
    # Groundly home yet creates nothing; restore creates the home.
    where = groundly_home()
    while not where.exists():
        where = where.parent
    free = shutil.disk_usage(where).free
    if need > free:
        raise BackupError(f"backup needs {format_size(need)} free, {format_size(free)} available")


def _read_folder(root: Path, label: str) -> BackupIndex:
    """root is already resolved: the folder may be reached through a symlink (a drive
    mount), but nothing restore reads inside it may be one, or a "backup" could point
    restore at any file on this machine. Hidden entries are never read, so never checked."""
    need = 0
    for folder, dirs, files in os.walk(root):  # never follows a symlinked folder
        dirs[:] = [d for d in dirs if not _hidden(d)]
        for name in dirs + files:
            path = os.path.join(folder, name)
            if _hidden(name):
                continue
            if os.path.islink(path):
                raise BackupError(f"{path} is a symlink — a backup folder holds none, rejected")
            if name in files:
                need += os.lstat(path).st_size
    _check_free(need)  # each course is copied once, into .imports/
    return _index(root, label)


def _allowed(name: str) -> bool:
    if name in ("backup.json", "config.toml"):
        return True
    course, _, rest = name.partition("/")
    try:
        validate_subject_name(course)
    except ValueError:
        return False
    if rest in _COURSE_FILES:
        return True
    folder, _, filename = rest.partition("/")
    return folder == "materials" and bundle.plain_file_name(filename)


def format_size(n: float) -> str:
    unit = "B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            break
        n /= 1000
    return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"


def _extract(paths: list[Path], dest: Path) -> None:
    """Check every entry of every part, then extract. Drive wraps the folder in one top
    directory (`Groundly/…`), unwrapped here, and splits large downloads across parts."""
    with ExitStack() as stack:
        entries: list[tuple[zipfile.ZipFile, zipfile.ZipInfo]] = []
        for path in paths:
            try:
                zf = stack.enter_context(zipfile.ZipFile(path))
            except (OSError, zipfile.BadZipFile) as exc:
                raise BackupError(f"{path} is not a backup folder or a zip of one: {exc}") from exc
            entries += [(zf, info) for info in zf.infolist()]
        names = [info.filename for _, info in entries]
        if "manifest.json" in names and "backup.json" not in names:
            raise BackupError("this is a share bundle — import it with `groundly import`")
        for _, info in entries:
            if reason := bundle.unsafe_entry(info):
                raise BackupError(reason)
        files = [
            (zf, info) for zf, info in entries if not info.is_dir() and not _hidden(info.filename)
        ]
        tops = {PurePosixPath(i.filename).parts[0] for _, i in files}
        wrapped = (
            "backup.json" not in names
            and len(tops) == 1
            and all(len(PurePosixPath(i.filename).parts) > 1 for _, i in files)
        )
        cut = len(next(iter(tops))) + 1 if wrapped else 0
        if "backup.json" not in (info.filename[cut:] for _, info in files):
            raise BackupError(
                f"{' + '.join(map(str, paths))} is not a Groundly backup (no backup.json)"
            )
        seen: set[str] = set()
        for _, info in files:
            name = info.filename[cut:]
            if not _allowed(name):
                raise BackupError(
                    f"backup entry {name!r} is outside the backup allowlist — rejected"
                )
            if name in seen:
                raise BackupError(f"backup entry {name!r} appears twice — rejected")
            if info.flag_bits & 0x1:
                raise BackupError(
                    f"backup entry {name!r} is encrypted — Groundly backups never are, rejected"
                )
            seen.add(name)
        # extracted once, then each course copied once more before the extraction is removed
        _check_free(2 * sum(info.file_size for _, info in files))
        for zf, info in files:
            name = info.filename[cut:]
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                # exclusive create: two names one entry on this disk (case) never overwrite
                with zf.open(info) as src, open(target, "xb") as out:
                    shutil.copyfileobj(src, out)
            except FileExistsError:
                raise BackupError(f"backup entry {name!r} appears twice — rejected") from None
            except (zipfile.BadZipFile, NotImplementedError) as exc:
                raise BackupError(f"backup entry {name!r} could not be read: {exc}") from exc


def _read_manifest(path: Path) -> Manifest:
    with open(path, "rb") as f:
        raw = f.read(bundle._MANIFEST_MAX_BYTES + 1)
    if len(raw) > bundle._MANIFEST_MAX_BYTES:
        raise bundle.BundleError("manifest.json is too large for a groundly manifest — rejected")
    return bundle.parse_manifest(raw)


def _count_tests(path: Path) -> int | None:
    try:
        progress.check_progress(path)
        with closing(progress.connect_immutable(path)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'attempts'").fetchone():
                return 0  # an older, empty file
            return conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    except (RuntimeError, sqlite3.Error):
        return None


def _taken(name: str) -> str:
    return f"{name} is the name of one of Groundly's own folders — not restored"


def _here(name: str) -> Literal["new", "exists", "taken"]:
    """A course here is a folder holding manifest.json (as discover_subjects counts them);
    any other entry by that name (models/, a leftover folder) is never replaced."""
    if name.casefold() in _RESERVED:
        return "taken"
    folder = groundly_home() / name
    if (folder / "manifest.json").is_file():
        return "exists"
    return "taken" if os.path.lexists(folder) else "new"


def inspect(source: Source) -> tuple[list[CoursePreview], list[str]]:
    """What a restore would bring, and the courses it cannot. Reads only: the manifest as
    JSON, progress.db through an immutable URI, and file sizes."""
    previews: list[CoursePreview] = []
    problems: list[str] = []
    for name, entry in source.index.courses.items():  # names are validated by BackupIndex
        folder = source.root / name
        files = [folder / f for f in _COURSE_FILES]
        files += [folder / "materials" / m for m in entry.materials]
        missing = sum(not f.is_file() for f in files)
        if missing:
            problems.append(f"{name}: {_incomplete(missing)}")
            continue
        status = _here(name)
        if status == "taken":
            problems.append(_taken(name))
            continue
        try:
            manifest = _read_manifest(folder / "manifest.json")
        except (OSError, bundle.BundleError) as exc:
            problems.append(f"{name}: {exc}")
            continue
        previews.append(
            CoursePreview(
                name=name,
                status=status,
                bytes=sum(f.stat().st_size for f in files),
                tests=_count_tests(folder / "progress.db"),
                pin_matches=manifest.embedding == Embedding(),
            )
        )
    return previews, problems


def restore(
    source: Source,
    courses: list[str],
    *,
    replace: set[str],
    restore_config: bool,
    reembed: Callable[[Path], None] | None,
    on_course: Callable[[str, str], None] | None = None,
) -> RestoreResult:
    """Restore the named courses, each whole or not at all. An existing course is replaced
    only when named in `replace`. Config's [ingestion] and [retrieval] are merged only when
    `restore_config` asks. The source's install id is adopted only when this run restored
    every course it holds; otherwise this home's next backup to that folder must be
    confirmed, so it never prunes a course that did not come back or overwrites one this
    home kept. `on_course(name, step)` reports progress."""
    result = RestoreResult()
    with machine_lock():
        imports = groundly_home() / ".imports"
        imports.mkdir(parents=True, exist_ok=True)
        for name in courses:
            entry = source.index.courses.get(name)
            if entry is None:
                result.failed[name] = "not in this backup"
                continue
            target = groundly_home() / name  # an index key: a valid subject name
            here = _here(name)
            if here == "taken":
                result.failed[name] = _taken(name)
                continue
            if here == "exists" and name not in replace:
                result.skipped[name] = _EXISTS
                continue
            work = Path(tempfile.mkdtemp(prefix="restore-", dir=imports))
            stranded = placed = False
            try:
                skip = _assemble(source.root, name, entry, work / name, reembed, on_course)
                if skip:
                    result.skipped[name] = skip
                    continue
                # index and import run without the lock: a course may have appeared here
                # since it was first checked, and is never replaced unasked
                now = _here(name)
                if now == "taken":
                    raise BackupError(_taken(name))
                if now == "exists" and name not in replace:
                    raise BackupError(f"{name} appeared here while restoring — not replaced")
                _place(work / name, target, work / "replaced")
                placed = True
                result.restored.append(name)
            except _Stranded as exc:
                stranded = True  # work holds the original course: never delete it
                result.failed[name] = str(exc)
            except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
                result.failed[name] = str(exc) or type(exc).__name__
            finally:
                # an interrupt mid-place may leave the original under work: keep it there
                if not stranded and (placed or not (work / "replaced").exists()):
                    shutil.rmtree(work, ignore_errors=True)
        if set(source.index.courses) <= set(result.restored):
            adopt_install_id(source.index.install_id)
        config = source.root / "config.toml"
        if restore_config and config.is_file():
            try:
                dropped = _restore_config(config)
            except (OSError, ValueError) as exc:
                dropped = f"not restored: {exc}"
            if dropped:
                result.skipped["config.toml"] = dropped
    return result


def _read_flags() -> int:
    """Binary (Windows opens text-mode descriptors by default) and never through a final
    symlink."""
    return os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _copy_in(root: Path, rel: str, out: Path) -> None:
    """Copy root/rel to out, refusing a symlink anywhere below root: the source may sit open
    for minutes between inspect and restore, and a link swapped in meanwhile would point the
    copy at any file on this machine."""
    path = root
    for part in PurePosixPath(rel).parts:
        path = path / part
        if path.is_symlink():
            raise BackupError(f"{path} is a symlink — a backup holds none, rejected")
    fd = os.open(path, _read_flags())
    with os.fdopen(fd, "rb") as src, open(out, "wb") as dst:
        shutil.copyfileobj(src, dst)


def _assemble(
    root: Path,
    name: str,
    entry: CourseIndex,
    out: Path,
    reembed: Callable[[Path], None] | None,
    on_course: Callable[[str, str], None] | None,
) -> str | None:
    """Build one checked course in out; the reason when it is skipped. Hashes are taken of
    the copies, so a file that changes mid-copy cannot slip through."""

    def step(what: str) -> None:
        if on_course:
            on_course(name, what)

    step("checking")
    out.mkdir()
    for filename, want in zip(_COURSE_FILES, (entry.manifest, entry.store, entry.progress)):
        try:
            _copy_in(root, f"{name}/{filename}", out / filename)
        except FileNotFoundError:
            raise BackupError(_MISMATCH) from None
        if _sha256(out / filename) != want:
            raise BackupError(_MISMATCH)
    manifest = _read_manifest(out / "manifest.json")
    if manifest.subject != name:
        raise BackupError(
            f"manifest.json names course {manifest.subject!r}, not {name!r} — rejected"
        )
    bundle.check_store(out / "store.db", manifest)
    pinned = manifest.embedding == Embedding()
    if not pinned and reembed is None:
        return PIN_SKIPPED
    progress.check_progress(out / "progress.db")

    step("copying materials")
    # The store decides completeness, not backup.json: an indexed material is a file a
    # citation opens. A failed extraction has no file.
    with closing(store.connect(out / "store.db")) as conn:
        rows = conn.execute(
            "SELECT filename, sha256 FROM materials WHERE status = 'indexed'"
        ).fetchall()
    (out / "materials").mkdir()
    bad = 0
    for filename, want in rows:
        try:
            # one plain path component, checked here and not only by check_store: the name
            # is joined to paths on both sides of the copy
            _file_name(filename)
        except (ValueError, TypeError):
            bad += 1
            continue
        if _hidden(filename):  # hidden entries are never restored
            bad += 1
            continue
        copy = out / "materials" / filename
        try:
            _copy_in(root, f"{name}/materials/{filename}", copy)
        except FileNotFoundError:
            bad += 1
            continue
        if _sha256(copy) != want:
            bad += 1
    if bad:
        raise BackupError(_incomplete(bad))

    if not pinned:
        assert reembed is not None  # a missing re-embedder skipped the course above
        step("re-embedding")
        reembed(out / "store.db")
        manifest.embedding = Embedding()
        manifest.save(out / "manifest.json")
    return None


class _Stranded(BackupError):
    """The replaced course could not be put back; it stays where the message says."""


def _place(new: Path, target: Path, aside: Path) -> None:
    """Rename the checked course into place. A course it replaces is moved aside first and
    put back if the rename fails or is interrupted, so a course is never lost between the
    two."""
    try:
        if target.exists():
            target.rename(aside)
        new.rename(target)
    except BaseException as exc:
        if aside.exists():
            try:
                aside.rename(target)
            except OSError:
                raise _Stranded(
                    f"could not put the restored course in place ({exc}) nor the existing one "
                    f"back — the existing course is kept at {aside}; move it to {target} to "
                    "recover it"
                ) from exc
        raise


def _restore_config(path: Path) -> str | None:
    """Merge the source's [ingestion] and [retrieval] into this home's config field by field;
    [web] and [backup] always stay this machine's. Returns the dropped fields, if any."""
    if path.is_symlink():
        raise ValueError(f"{path} is a symlink — rejected")
    fd = os.open(path, _read_flags())
    with os.fdopen(fd, "rb") as f:
        text = f.read(_CONFIG_MAX_BYTES + 1)
    if len(text) > _CONFIG_MAX_BYTES:
        raise ValueError("config.toml is too large for a groundly config")
    raw = tomllib.loads(text.decode("utf-8"))
    data = load_settings().model_dump()
    dropped, taken = [], 0
    for section in ("ingestion", "retrieval"):
        values = raw.get(section, {})
        if not isinstance(values, dict):
            dropped.append(section)
            continue
        model = type(getattr(Settings(), section))
        for key, value in values.items():
            trial = {**data, section: {**data[section], key: value}}
            if key in model.model_fields:
                try:
                    Settings.model_validate(trial)
                    data, taken = trial, taken + 1
                    continue
                except ValidationError:
                    pass
            dropped.append(f"{section}.{key}")
    if taken:
        write_config(Settings.model_validate(data))
    return f"dropped {', '.join(dropped)} — not valid settings here" if dropped else None
