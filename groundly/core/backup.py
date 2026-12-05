"""Write every course into a backup folder that a drive client syncs.

The folder mirrors Groundly's home for a fixed allowlist: per course manifest.json, store.db,
progress.db and the indexed materials, plus config.toml. backup.json indexes it by sha256 and
is written last: a run that fails partway leaves the previous index in place, and the next
run rewrites every course that differs from it or has a file missing from the folder. Every
file lands as `.<name>.tmp` beside its target, then os.replace. Files in the folder are never
read (reading a drive placeholder downloads it), only checked for existence: the previous
index is the record of their contents, and pruning deletes only paths it names.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import stat
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from groundly.core import bundle, progress, store
from groundly.core.config import config_path
from groundly.core.paths import discover_subjects, groundly_home, validate_subject_name
from groundly.core.subject import Subject

BACKUP_FORMAT = 1
_INDEX = "backup.json"
_INDEX_MAX_BYTES = 4 * 1024 * 1024
_INSTALL_ID = re.compile(r"[0-9a-f]{32}")
_BUSY = "a backup or restore is already running"


class BackupError(RuntimeError):
    """Every failure names its specific cause."""


class ForeignBackupError(BackupError):
    """The folder holds a backup another Groundly home wrote."""

    def __init__(self, dest: Path, machine: str, courses: int, created_at: str) -> None:
        super().__init__(
            f"{dest} holds a backup from {machine}, {courses} courses, made {created_at} — "
            "another Groundly install wrote it"
        )
        self.machine, self.courses, self.created_at = machine, courses, created_at


class BusyError(BackupError):
    """Another backup or restore holds the machine-wide lock."""


def _course_name(name: str) -> str:
    validate_subject_name(name)
    return name


def _file_name(name: str) -> str:
    # one path component: the index is read from a synced folder and steers deletes
    if not bundle.plain_file_name(name):
        raise ValueError(f"material name {name!r} is not a plain file name")
    return name


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    return f"{'.'.join(map(str, err['loc'])) or 'value'}: {err['msg']}"


_Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class CourseIndex(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest: _Sha256
    store: _Sha256
    progress: _Sha256
    materials: dict[Annotated[str, AfterValidator(_file_name)], _Sha256]


class BackupIndex(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: int
    groundly_version: Annotated[str, Field(max_length=64)]
    created_at: Annotated[str, Field(max_length=64)]
    install_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    machine: Annotated[str, Field(max_length=64)]
    courses: dict[Annotated[str, AfterValidator(_course_name)], CourseIndex]


@dataclass
class BackupResult:
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # course → cause


def read_index(folder: Path) -> BackupIndex | None:
    """The folder's backup.json, or None when it has none."""
    path = folder / _INDEX
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    if size > _INDEX_MAX_BYTES:
        raise BackupError(f"{path} is {size} bytes — too large for a Groundly backup index")
    try:
        raw = json.loads(path.read_bytes())
    except RecursionError:
        raise BackupError(f"{path} is damaged — nested too deeply") from None
    except (OSError, ValueError) as exc:
        raise BackupError(f"{path} is unreadable: {exc}") from exc
    fmt = raw.get("format") if isinstance(raw, dict) else None
    if isinstance(fmt, int) and fmt > BACKUP_FORMAT:
        raise BackupError(
            f"{path} has format {fmt}, newer than this groundly understands "
            f"(max {BACKUP_FORMAT}) — upgrade groundly"
        )
    try:
        return BackupIndex.model_validate(raw)
    except ValidationError as exc:
        raise BackupError(f"{path} is damaged — {_first_error(exc)}") from None


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def install_id() -> str:
    """This home's random id, created on first need. Never backed up."""
    path = groundly_home() / "install-id"
    try:
        value = path.read_text().strip()
        if _INSTALL_ID.fullmatch(value):
            return value
    except FileNotFoundError:
        pass
    except (OSError, UnicodeDecodeError) as exc:
        raise BackupError(f"{path} is not a readable install id file: {exc}") from exc
    value = secrets.token_hex(16)
    adopt_install_id(value)
    return value


def adopt_install_id(value: str) -> None:
    """Take another home's id, so this home may overwrite the backup it restored from."""
    if not _INSTALL_ID.fullmatch(value):
        raise ValueError(f"install id {value!r} is not 32 hex digits")
    path = groundly_home() / "install-id"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_private(path, value + "\n")
    except OSError as exc:
        raise BackupError(f"could not write {path}: {exc}") from exc


@contextmanager
def machine_lock() -> Iterator[None]:
    """One backup or restore at a time on this machine; never waits."""
    home = groundly_home()
    home.mkdir(parents=True, exist_ok=True)
    fd = os.open(home / "backup.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise BusyError(_BUSY) from None
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise BusyError(_BUSY) from None
            yield  # closing the descriptor releases the lock
    finally:
        os.close(fd)


def check_destination(dest: Path) -> None:
    """Refuse a folder backup must not write into; creates nothing."""
    home = groundly_home()
    if _within(dest, home):
        raise BackupError("backup folder must not be inside Groundly's own folder")
    if _within(home, dest):
        raise BackupError("backup folder must not contain Groundly's own folder")
    if not dest.exists():
        if not dest.parent.is_dir():
            raise BackupError(
                f"the backup folder's parent {dest.parent} does not exist — is the drive connected?"
            )
        return
    if not dest.is_dir():
        raise BackupError(f"{dest} is a file, not a folder")
    # Hidden entries (.DS_Store, drive temp files) don't count: pruning never touches
    # a path the previous index doesn't name.
    visible = (p for p in dest.iterdir() if not p.name.startswith("."))
    if not (dest / _INDEX).exists() and any(visible):
        raise BackupError(
            f"{dest} holds other files and no backup.json — choose an empty folder or an "
            "existing Groundly backup"
        )


def _within(inner: Path, outer: Path) -> bool:
    """inner is outer or below it. Compared by path, then by file identity for each existing
    ancestor: a case-insensitive volume (APFS, NTFS) names one folder many ways."""
    inner, outer = inner.resolve(), outer.resolve()
    return inner.is_relative_to(outer) or any(
        _same_entry(p, outer) for p in (inner, *inner.parents)
    )


def state_path() -> Path:
    return groundly_home() / "backup-state.json"


def record_state(**fields) -> None:
    """Replace the last run's outcome: finished_at, ok, error, blocked_machine, dir."""
    _write_private(state_path(), json.dumps(fields))


def read_state() -> dict:
    try:
        state = json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _real_dir(path: Path) -> None:
    """Refuse a folder in the backup that is a symlink or not a folder: backup writes and
    deletes only inside the folder it was given, never through a link out of it."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise BackupError(f"{path} is a symlink or not a folder — backup writes only real folders")


def _not_link(path: Path) -> None:
    if path.is_symlink():
        raise BackupError(f"{path} is a symlink — backup never writes or deletes through one")


def _put(target: Path, src: Path | None = None, data: bytes | None = None) -> None:
    _not_link(target)
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        if src is not None:
            shutil.copyfile(src, tmp)
        else:
            tmp.write_bytes(data or b"")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _snapshot(conn: sqlite3.Connection, out: Path) -> None:
    """A consistent copy of a live database, even while another connection writes."""
    with closing(conn), closing(sqlite3.connect(out)) as copy:
        conn.backup(copy)


def _case_renames(folder: Path, old: Iterable[str], new: Iterable[str]) -> dict[str, str]:
    """Give entries whose names changed only by case their new name, where the filesystem
    holds both names as one entry (case-insensitive: APFS, Windows, drive mounts). Without
    this, pruning the old name would delete the new one. Returns {new name: old name}."""
    gone = {n.casefold(): n for n in old}
    renamed = {}
    for name in new:
        was = gone.get(name.casefold())
        if was and was != name and _same_entry(folder / was, folder / name):
            os.rename(folder / was, folder / name)
            renamed[name] = was
    return renamed


def _same_entry(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _back_up_course(
    subj: Subject, work: Path, dest: Path, prev: CourseIndex | None
) -> CourseIndex | None:
    """Write one course into dest; None when it matches prev and nothing was written."""
    work.mkdir(parents=True)
    _snapshot(store.connect(subj.store_db_path), work / "store.db")
    if subj.progress_db_path.exists():
        _snapshot(progress.connect(subj.progress_db_path), work / "progress.db")
    else:
        progress.create_progress(work / "progress.db")
    manifest = subj.manifest_path.read_bytes()
    uri = f"{(work / 'store.db').resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = dict(conn.execute("SELECT filename, sha256 FROM materials").fetchall())
    files = {f.name: f for f in bundle.material_files(subj) if f.parent == subj.materials_dir}
    try:
        index = CourseIndex(
            manifest=hashlib.sha256(manifest).hexdigest(),
            store=_sha256(work / "store.db"),
            progress=_sha256(work / "progress.db"),
            materials={name: rows[name] for name in files if name in rows},
        )
    except ValidationError as exc:
        raise BackupError(_first_error(exc)) from None
    out = dest / subj.name
    needed = [out / "manifest.json", out / "store.db", out / "progress.db"]
    needed += [out / "materials" / name for name in index.materials]
    unchanged = prev and (prev.manifest, prev.store, prev.progress) == (
        index.manifest,
        index.store,
        index.progress,
    )
    if unchanged and all(p.exists() for p in needed):
        return None

    _real_dir(out)
    _real_dir(out / "materials")
    try:  # every read is done: a failure from here on leaves the folder partly rewritten
        (out / "materials").mkdir(parents=True, exist_ok=True)
        before = prev.materials if prev else {}
        renamed = _case_renames(out / "materials", before, index.materials)
        for name, sha in index.materials.items():
            target = out / "materials" / name
            if before.get(renamed.get(name, name)) != sha or not target.exists():
                _put(target, src=files[name])
        for name in before.keys() - index.materials.keys() - set(renamed.values()):
            _not_link(out / "materials" / name)
            (out / "materials" / name).unlink(missing_ok=True)
        _put(out / "store.db", src=work / "store.db")
        _put(out / "progress.db", src=work / "progress.db")
        _put(out / "manifest.json", data=manifest)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        raise _PartlyWritten(str(exc) or type(exc).__name__) from exc
    return index


class _PartlyWritten(BackupError):
    """A course failed after some of its files in the folder were rewritten."""


def _prune_course(out: Path, prev: CourseIndex) -> None:
    """Delete a removed course's files; anything the index does not name stays."""
    _real_dir(out)
    _real_dir(out / "materials")
    named = [out / "materials" / n for n in prev.materials]
    for path in [*named, out / "store.db", out / "progress.db", out / "manifest.json"]:
        _not_link(path)
        path.unlink(missing_ok=True)
    for folder in (out / "materials", out):
        with suppress(OSError):  # not empty: it holds files backup never wrote
            folder.rmdir()


def _write_backup(
    dest: Path, replace_foreign: bool, on_course: Callable[[str], None] | None
) -> BackupResult:
    check_destination(dest)
    previous = read_index(dest)
    own_id = install_id()
    if previous and previous.install_id != own_id and not replace_foreign:
        raise ForeignBackupError(dest, previous.machine, len(previous.courses), previous.created_at)
    dest.mkdir(exist_ok=True)
    before = previous.courses if previous else {}
    result, courses = BackupResult(), {}
    work = groundly_home() / ".backup-work"
    shutil.rmtree(work, ignore_errors=True)
    local = discover_subjects()
    renamed = _case_renames(dest, before, local)
    try:
        for name in local:
            if on_course:
                on_course(name)
            prev = before.get(renamed.get(name, name))
            try:
                index = _back_up_course(Subject(name), work / name, dest, prev)
            except _PartlyWritten as exc:
                # its folder no longer matches prev: dropped, restore lists it as absent
                # rather than as damaged, and the next run rewrites it whole
                result.failed[name] = str(exc)
                continue
            except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
                # nothing was written: its previous copy stays restorable
                result.failed[name] = str(exc) or type(exc).__name__
                if prev:
                    courses[name] = prev
                continue
            assert index or prev  # None means it matched prev
            courses[name] = index or prev
            (result.written if index else result.unchanged).append(name)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    gone = before.keys() - courses.keys() - result.failed.keys() - set(renamed.values())
    for name in sorted(gone):
        try:
            _prune_course(dest / name, before[name])
        except (OSError, BackupError) as exc:
            result.failed[name] = str(exc)
            courses[name] = before[name]  # still named, so the next run tries again
            continue
        result.removed.append(name)
    if config_path().exists():
        _put(dest / "config.toml", src=config_path())
    index = BackupIndex(
        format=BACKUP_FORMAT,
        groundly_version=version("groundly"),
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        install_id=own_id,
        machine=socket.gethostname()[:64],
        courses=courses,
    )
    _put(dest / _INDEX, data=index.model_dump_json(indent=2).encode())
    return result


def failures(result: BackupResult) -> str | None:
    """The courses a run could not back up, each with its cause; None when there are none."""
    return (
        "; ".join(f"course {n} could not be backed up: {c}" for n, c in result.failed.items())
        or None
    )


def run_backup(
    dest: Path,
    *,
    replace_foreign: bool = False,
    on_course: Callable[[str], None] | None = None,
) -> BackupResult:
    """Back up every course into dest and record the outcome for the page. A course that
    fails is named in result.failed and the run goes on; the run is then recorded not ok. A
    run refused with BusyError records nothing: the run holding the lock records its own."""
    with machine_lock():
        error: str | None = None
        blocked: str | None = None
        try:
            try:
                result = _write_backup(dest, replace_foreign, on_course)
            except OSError as exc:
                raise BackupError(f"backup to {dest} failed: {exc}") from exc
            error = failures(result)
            return result
        except ForeignBackupError as exc:
            error, blocked = str(exc), exc.machine
            raise
        except BaseException as exc:
            error = str(exc) or type(exc).__name__
            raise
        finally:
            record_state(
                finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                ok=error is None,
                error=error,
                blocked_machine=blocked,
                dir=str(dest),
            )
