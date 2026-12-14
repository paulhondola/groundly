"""Private per-operation staging and verified per-file snapshots for extraction."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from groundly_contracts.rag import RagFile

from groundly_rag.models.paths import is_link

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

_COPY_CHUNK_BYTES = 256 * 1024
_LOCK_FILE = ".lock"


class SnapshotMismatch(Exception):
    """The source file's bytes did not match the scanned SHA-256."""


class StagingWriteError(OSError):
    """Writing or preparing a private staging path failed."""


def open_regular_readonly(path: Path) -> BinaryIO:
    """Open `path` without following symlinks and verify it is a single-link regular file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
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
        raise StagingWriteError(errno.ELOOP, f"{path} is a link — staging refuses links", str(path))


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
    if fcntl is None:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fd: int) -> None:
    if fcntl is not None:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)


def _reap_abandoned(root: Path) -> None:
    """Remove abandoned `op-*` directories only after acquiring an exclusive lock on `.lock`."""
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
        lock_path = entry / _LOCK_FILE
        if is_link(lock_path):
            continue
        try:
            fd = os.open(lock_path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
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
            _unlock(fd)
            with contextlib.suppress(OSError):
                os.close(fd)


@contextmanager
def workspace(root: Path) -> Iterator[Path]:
    """Create a private, exclusively locked per-operation staging directory under `root`,
    reap any abandoned staging directories whose lock can be claimed, and clean up on exit."""
    _check_owned_dir(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_owned_dir(root)

    init_dir = Path(tempfile.mkdtemp(prefix=".init-", dir=root))
    lock_fd: int | None = None
    op_dir: Path | None = None
    try:
        lock_path = init_dir / _LOCK_FILE
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        lock_fd = os.open(lock_path, flags, 0o600)
        if not _try_lock_nonblocking(lock_fd):
            raise StagingWriteError(errno.EBUSY, "could not lock new staging workspace", str(root))
        candidate = root / f"op-{uuid.uuid4().hex}"
        os.rename(init_dir, candidate)
        op_dir = candidate
        _reap_abandoned(root)
        yield op_dir
    finally:
        target = op_dir if op_dir is not None else init_dir
        try:
            with contextlib.suppress(OSError):
                _safe_rmtree(target, root)
        finally:
            if lock_fd is not None:
                _unlock(lock_fd)
                with contextlib.suppress(OSError):
                    os.close(lock_fd)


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

    try:
        stage_dir = Path(tempfile.mkdtemp(prefix="f-", dir=work))
    except OSError as exc:
        raise StagingWriteError(exc.errno or errno.EIO, exc.strerror, str(work)) from exc

    try:
        dest = stage_dir / name
        if dest.resolve(strict=False).parent != stage_dir.resolve(strict=True):
            raise ValueError(f"staged path escapes workspace: {name!r}")

        src_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        src_fd = os.open(source, src_flags)
        try:
            if not stat.S_ISREG(os.fstat(src_fd).st_mode):
                raise OSError(errno.EINVAL, "not a regular file", str(source))
        except BaseException:
            os.close(src_fd)
            raise

        dest_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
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
                raise StagingWriteError(
                    exc.errno or errno.EIO, exc.strerror, str(dest)
                ) from exc

        if digest.hexdigest() != file.sha256:
            raise SnapshotMismatch("the file changed after the scan — index the subject again")

        yield dest
    finally:
        with contextlib.suppress(OSError):
            _safe_rmtree(stage_dir, work)
