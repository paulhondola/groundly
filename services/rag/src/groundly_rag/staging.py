"""Private per-operation staging and verified per-file snapshots for extraction."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
import sys
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from groundly_contracts.rag import RagFile

from groundly_rag.extraction_cache_windows import (
    WindowsDirectory,
    create_private_dir,
    lock_byte,
    open_dir,
    open_lock_file,
    open_read,
)
from groundly_rag.models.paths import is_link

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

_COPY_CHUNK_BYTES = 256 * 1024
_LOCK_FILE = ".lock"
_WINDOWS = sys.platform == "win32"
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)


class SnapshotMismatch(Exception):
    """The source file's bytes did not match the scanned SHA-256."""


class StagingWriteError(OSError):
    """Writing or preparing a private staging path failed."""


def private_subdirectory(root: Path, *, prefix: str) -> Path:
    """Create a fresh private directory inside the active staging workspace."""
    if not _WINDOWS:
        return Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    directory = root / f"{prefix}{uuid.uuid4().hex}"
    create_private_dir(directory)
    return directory


def open_regular_readonly(path: Path) -> BinaryIO:
    """Open `path` without following symlinks and verify it is a single-link regular file."""
    if _WINDOWS:
        parent = open_dir(path.parent, private=True)
        try:
            fd = open_read(parent.path / path.name)
        finally:
            parent.close()
    else:
        flags = os.O_RDONLY | _BINARY | _NO_FOLLOW | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(errno.EINVAL, "not a regular single-link file", str(path))
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def _safe_basename(path: Path) -> str:
    name = path.name
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError(f"unsafe file name {name!r}")
    return name


def _check_owned_dir(path: Path) -> None:
    if is_link(path):
        raise StagingWriteError(
            errno.ELOOP, "a staging folder is a link — staging refuses links", str(path)
        )


def _safe_rmtree(path: Path, owned_root: Path) -> None:
    """Remove `path` inside `owned_root` without ever following symlinks or junctions."""
    if is_link(path):
        return
    try:
        resolved_root = owned_root.resolve(strict=True)
        resolved_path = path.resolve(strict=False)
    except OSError:
        return
    if resolved_path == resolved_root or not resolved_path.is_relative_to(resolved_root):
        raise StagingWriteError(
            errno.EACCES, "refusing to delete outside owned staging root", str(path)
        )
    if not path.exists():
        return
    for entry in path.iterdir():
        if is_link(entry):
            entry.unlink()
        elif stat.S_ISDIR(entry.lstat().st_mode):
            _safe_rmtree(entry, owned_root)
        else:
            entry.unlink()
    path.rmdir()


def _try_lock_nonblocking(fd: int) -> bool:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        elif _WINDOWS:
            lock_byte(fd)
        else:
            return False
    except OSError:
        return False
    return True


def _lock_path(work: Path) -> Path:
    # Windows cannot delete a workspace containing an open lock file.
    if _WINDOWS:
        return work.with_name(f".{work.name}.lock")
    return work / _LOCK_FILE


def _reap_abandoned(root: Path) -> None:
    """Remove abandoned `op-*` directories only after acquiring their exclusive lock."""
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith("op-") or is_link(entry):
            continue
        try:
            info = entry.lstat()
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            continue
        lock_path = _lock_path(entry)
        if is_link(lock_path):
            continue
        try:
            if _WINDOWS:
                fd = open_lock_file(lock_path)
            else:
                fd = os.open(lock_path, os.O_RDWR | _BINARY | _NO_FOLLOW)
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                continue
            if not _try_lock_nonblocking(fd):
                continue
            with contextlib.suppress(OSError):
                _safe_rmtree(entry, root)
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)
        if _WINDOWS and not entry.exists():
            with contextlib.suppress(OSError):
                lock_path.unlink()


@contextmanager
def workspace(root: Path) -> Iterator[Path]:
    """Create a private, exclusively locked per-operation staging directory under `root`,
    reap any abandoned staging directories whose lock can be claimed, and clean up on exit."""
    with contextlib.ExitStack() as stack:
        if _WINDOWS:
            pin = open_dir(root, create=True, private=True)
            stack.callback(pin.close)
            root = pin.path
        else:
            _check_owned_dir(root)
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check_owned_dir(root)
        yield stack.enter_context(_locked_workspace(root))


@contextmanager
def _locked_workspace(root: Path) -> Iterator[Path]:
    candidate = root / f"op-{uuid.uuid4().hex}"
    init_dir: Path | None = None
    lock_fd: int | None = None
    published = False
    lock_path: Path | None = None
    work_pin: WindowsDirectory | None = None
    try:
        if not _WINDOWS:
            init_dir = Path(tempfile.mkdtemp(prefix=".init-", dir=root))
        lock_path = _lock_path(init_dir if init_dir is not None else candidate)
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | _BINARY | _NO_FOLLOW
        lock_fd = os.open(lock_path, flags, 0o600)
        if not _try_lock_nonblocking(lock_fd):
            raise StagingWriteError(errno.EBUSY, "could not lock new staging workspace", str(root))
        if init_dir is None:
            create_private_dir(candidate)
            published = True
            work_pin = open_dir(candidate, private=True)
        else:
            os.rename(init_dir, candidate)
            published = True
        _reap_abandoned(root)
        yield candidate
    finally:
        target = candidate if published else init_dir
        try:
            if work_pin is not None:
                work_pin.close()
            if target is not None:
                with contextlib.suppress(OSError):
                    _safe_rmtree(target, root)
        finally:
            if lock_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(lock_fd)
                if _WINDOWS and lock_path is not None and not candidate.exists():
                    with contextlib.suppress(OSError):
                        lock_path.unlink()


@contextmanager
def snapshot(file: RagFile, work: Path) -> Iterator[Path]:
    """Copy `file.path` (a single regular file, never a link) into a private directory under
    `work` using its safe basename, verify its SHA-256 against `file.sha256`, yield the staged
    path, and remove the snapshot in `finally`."""
    _check_owned_dir(work)
    if not work.is_dir():
        raise StagingWriteError(errno.ENOTDIR, "staging workspace is not a directory", str(work))

    source = Path(file.path)
    name = _safe_basename(source)

    stage_pin: WindowsDirectory | None = None
    stage_dir: Path | None = None
    try:
        stage_dir = private_subdirectory(work, prefix="f-")
        if _WINDOWS:
            stage_pin = open_dir(stage_dir, private=True)
    except OSError as exc:
        if stage_dir is not None:
            with contextlib.suppress(OSError):
                _safe_rmtree(stage_dir, work)
        raise StagingWriteError(exc.errno or errno.EIO, exc.strerror, str(work)) from exc

    try:
        dest = stage_dir / name
        if dest.resolve(strict=False).parent != stage_dir.resolve(strict=True):
            raise ValueError(f"staged path escapes workspace: {name!r}")

        src_flags = os.O_RDONLY | _BINARY | _NO_FOLLOW | getattr(os, "O_NONBLOCK", 0)
        src_fd = os.open(source, src_flags)
        try:
            if not stat.S_ISREG(os.fstat(src_fd).st_mode):
                raise OSError(errno.EINVAL, "not a regular file", str(source))
        except BaseException:
            os.close(src_fd)
            raise

        dest_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY | _NO_FOLLOW
        try:
            dest_fd = os.open(dest, dest_flags, 0o600)
        except OSError as exc:
            os.close(src_fd)
            raise StagingWriteError(exc.errno or errno.EIO, exc.strerror, str(dest)) from exc

        digest = hashlib.sha256()
        with os.fdopen(src_fd, "rb") as src_fh:
            dst_fh = os.fdopen(dest_fd, "wb", buffering=0)
            try:
                while chunk := src_fh.read(_COPY_CHUNK_BYTES):
                    digest.update(chunk)
                    view = memoryview(chunk)
                    written = 0
                    while written < len(view):
                        try:
                            n = dst_fh.write(view[written:])
                        except OSError as exc:
                            raise StagingWriteError(
                                exc.errno or errno.EIO, exc.strerror, str(dest)
                            ) from exc
                        if not n:
                            raise StagingWriteError(errno.EIO, "short write", str(dest))
                        written += n
            except BaseException:
                with contextlib.suppress(OSError):
                    dst_fh.close()
                raise
            try:
                dst_fh.close()
            except OSError as exc:
                raise StagingWriteError(exc.errno or errno.EIO, exc.strerror, str(dest)) from exc

        if digest.hexdigest() != file.sha256:
            raise SnapshotMismatch("the file changed after the scan — index the subject again")

        yield dest
    finally:
        if stage_pin is not None:
            stage_pin.close()
        with contextlib.suppress(OSError):
            _safe_rmtree(stage_dir, work)
