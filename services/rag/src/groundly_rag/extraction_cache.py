"""Subject-scoped verified extraction cache with pinned parents and atomic publication."""

from __future__ import annotations

import contextlib
import errno
import os
import re
import stat
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from groundly_contracts.api import CacheWarning
from groundly_contracts.rag import RagIndexedFile, RelativeFile

from groundly_rag.document import DocumentKey, InvalidDocument
from groundly_rag.document_io import read_document, read_document_key
from groundly_rag.models.paths import is_link

try:
    import fcntl
except ImportError:  # Windows cannot pin cache directories through Python's file descriptors.
    fcntl = None

_WINDOWS = os.name == "nt"
if TYPE_CHECKING or _WINDOWS:
    from groundly_rag import extraction_cache_windows as windows

_COPY_CHUNK_BYTES = 64 * 1024
_CACHE_SUPPORTED = _WINDOWS or (
    fcntl is not None
    and hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "O_DIRECTORY")
    and os.listdir in os.supports_fd
    and {os.open, os.mkdir, os.lstat, os.rename, os.rmdir, os.unlink} <= os.supports_dir_fd
)
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
_WRITE_NEW_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
_BUCKET_NAME = re.compile(r"[0-9a-f]{2}")
_ENTRY_NAME = re.compile(r"[0-9a-f]{64}\.jsonl\.zst")
_PUBLICATION_TEMP = re.compile(r"\.tmp-[0-9a-f]{32}\.jsonl\.zst")


class ExtractionCacheError(Exception):
    """Base class for extraction cache failures distinct from a clean miss."""


class CacheUnavailableError(ExtractionCacheError):
    """The platform does not provide the filesystem operations needed for safe caching."""


class CacheUnsafePathError(ExtractionCacheError):
    """A symlink, junction, traversal or non-regular file was encountered in the cache."""


class CacheCorruptionError(ExtractionCacheError):
    """A cached document stream failed integrity or identity verification."""


class CacheReadError(ExtractionCacheError):
    """Reading an existing cache entry failed due to an I/O error."""


class CacheWriteError(ExtractionCacheError):
    """Writing or publishing a cache entry failed due to an I/O error."""


def _key_location(key: DocumentKey) -> tuple[str, str]:
    digest = key.digest()
    return digest[:2], f"{digest}.jsonl.zst"


def _check_owned_ancestors(root: Path) -> None:
    """Refuse symlinks/junctions on `subjects`, `subjects/<subject>`, and `extraction-cache`."""
    candidates: list[Path] = []
    if root.parent.parent.name == "subjects":
        candidates.append(root.parent.parent)
    if root.parent.name:
        candidates.append(root.parent)
    candidates.append(root)
    for candidate in candidates:
        if is_link(candidate):
            raise CacheUnsafePathError(f"{candidate} is a link — cache refuses links")


def _is_unsafe_errno(err: int | None) -> bool:
    return err in {errno.ELOOP, errno.ENOTDIR}


class _CacheDirectory:
    """Keep the directory pinned while operating on names relative to it."""

    def __init__(
        self,
        path: Path | str,
        *,
        parent: _CacheDirectory | None = None,
        create: bool = False,
        private: bool = False,
    ) -> None:
        self._windows: windows.WindowsDirectory | None = None
        self._fd: int | None = None
        if _WINDOWS:
            self._windows = windows.open_dir(
                path, parent=parent._windows if parent else None, create=create, private=private
            )
        else:
            self._fd = os.open(path, _DIR_FLAGS, dir_fd=parent._fd if parent else None)

    def close(self) -> None:
        if self._windows is not None:
            self._windows.close()
        elif self._fd is not None:
            os.close(self._fd)

    def listdir(self) -> list[str]:
        if self._windows is not None:
            return os.listdir(self._windows.path)
        assert self._fd is not None
        return os.listdir(self._fd)

    def _target(self, name: str) -> str | Path:
        return self._windows.path / name if self._windows is not None else name

    def mkdir(self, name: str) -> None:
        if self._windows is not None:
            windows.create_private_dir(self._windows.path / name)
        else:
            os.mkdir(name, 0o700, dir_fd=self._fd)

    def rmdir(self, name: str) -> None:
        os.rmdir(self._target(name), dir_fd=self._fd)

    def lstat(self, name: str) -> os.stat_result:
        return os.lstat(self._target(name), dir_fd=self._fd)

    def unlink(self, name: str) -> None:
        os.unlink(self._target(name), dir_fd=self._fd)

    def publish(self, src: str, dest: str) -> None:
        if self._windows is not None:
            os.replace(self._windows.path / src, self._windows.path / dest)
        else:
            os.rename(src, dest, src_dir_fd=self._fd, dst_dir_fd=self._fd)

    def open_read(self, name: str) -> int:
        if self._windows is not None:
            return windows.open_read(self._windows.path / name)
        return os.open(name, _READ_FLAGS, dir_fd=self._fd)

    def open_new(self, name: str) -> int:
        flags = _WRITE_NEW_FLAGS | getattr(os, "O_BINARY", 0)
        return os.open(self._target(name), flags, 0o600, dir_fd=self._fd)

    def lock(self, *, publishing: bool) -> None:
        # Acquire before creating temporary files so an exclusive maintenance lock proves
        # there is no publication underway even in another worker process.
        if self._windows is not None:
            self._windows.lock(publishing=publishing)
        else:
            assert fcntl is not None and self._fd is not None
            mode = fcntl.LOCK_SH if publishing else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(self._fd, mode)


def _is_cache_entry(filename: str, prefix: str) -> bool:
    return filename.startswith(prefix) and bool(_ENTRY_NAME.fullmatch(filename))


def _is_regular_entry(st: os.stat_result) -> bool:
    return (
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _is_private_temp(st: os.stat_result) -> bool:
    return _is_regular_entry(st) and (
        _WINDOWS or (st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) & ~0o600 == 0)
    )


class ExtractionCache:
    """Disposable subject-local cache under `subjects/<subject>/extraction-cache`."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    @property
    def available(self) -> bool:
        return _CACHE_SUPPORTED

    def _require_available(self) -> None:
        if not self.available:
            raise CacheUnavailableError("the extraction cache is unavailable on this platform")

    @contextmanager
    def open(self, key: DocumentKey) -> Iterator[BinaryIO | None]:
        """Return a rewound verified stream on hit, `None` on miss, or raise a typed cache error."""
        self._require_available()
        _check_owned_ancestors(self._root)
        prefix, filename = _key_location(key)
        if is_link(self._root / prefix) or is_link(self._root / prefix / filename):
            raise CacheUnsafePathError("cache entry path contains a link")

        root: _CacheDirectory | None = None
        bucket: _CacheDirectory | None = None
        file_fd: int | None = None
        fh: BinaryIO | None = None
        try:
            try:
                root = _CacheDirectory(self._root, private=True)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheReadError(f"cannot open cache root: {exc}") from exc

            try:
                bucket = _CacheDirectory(prefix, parent=root, private=True)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                raise CacheReadError(f"cannot open cache bucket: {exc}") from exc

            try:
                file_fd = bucket.open_read(filename)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache entry: {exc}") from exc
                raise CacheReadError(f"cannot open cache entry: {exc}") from exc

            st = os.fstat(file_fd)
            if not _is_regular_entry(st):
                raise CacheUnsafePathError("cache entry must be a regular single-link file")

            fh = os.fdopen(file_fd, "rb")
            file_fd = None
            try:
                for _page in read_document(fh, expected=key):
                    pass
                fh.seek(0)
            except InvalidDocument as exc:
                with contextlib.suppress(OSError):
                    bucket.unlink(filename)
                raise CacheCorruptionError(str(exc)) from exc
            except OSError as exc:
                raise CacheReadError(f"failed to read cache entry: {exc}") from exc

            # Parent fds are no longer needed once `fh` is verified and pinned.
            bucket.close()
            bucket = None
            root.close()
            root = None

            yield fh
        finally:
            if fh is not None:
                with contextlib.suppress(OSError):
                    fh.close()
            if file_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(file_fd)
            if bucket is not None:
                with contextlib.suppress(OSError):
                    bucket.close()
            if root is not None:
                with contextlib.suppress(OSError):
                    root.close()

    def publish(self, key: DocumentKey, validated: BinaryIO) -> None:
        """Atomically publish a validated stream to the subject cache."""
        self._require_available()
        _check_owned_ancestors(self._root)
        prefix, filename = _key_location(key)
        if is_link(self._root / prefix) or is_link(self._root / prefix / filename):
            raise CacheUnsafePathError("cache destination contains a link")

        root: _CacheDirectory | None = None
        bucket: _CacheDirectory | None = None
        tmp_fd: int | None = None
        tmp_name: str | None = None
        try:
            try:
                if not _WINDOWS:
                    self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
                    _check_owned_ancestors(self._root)
                root = _CacheDirectory(self._root, create=True, private=True)
            except CacheUnsafePathError:
                raise
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheWriteError(f"cannot prepare cache root: {exc}") from exc

            try:
                try:
                    root.mkdir(prefix)
                except FileExistsError:
                    pass
                bucket = _CacheDirectory(prefix, parent=root, private=True)
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                raise CacheWriteError(f"cannot prepare cache bucket: {exc}") from exc

            try:
                existing = bucket.lstat(filename)
            except FileNotFoundError:
                existing = None
            except OSError as exc:
                raise CacheWriteError(f"cannot inspect cache target: {exc}") from exc
            if existing is not None and not _is_regular_entry(existing):
                raise CacheUnsafePathError("cache target must be a regular single-link file")

            try:
                bucket.lock(publishing=True)
                candidate = f".tmp-{uuid.uuid4().hex}.jsonl.zst"
                tmp_fd = bucket.open_new(candidate)
                tmp_name = candidate
                validated.seek(0)
                while chunk := validated.read(_COPY_CHUNK_BYTES):
                    view = memoryview(chunk)
                    written = 0
                    while written < len(view):
                        n = os.write(tmp_fd, view[written:])
                        if not n:
                            raise OSError(errno.EIO, "short write")
                        written += n
                os.fsync(tmp_fd)
                os.close(tmp_fd)
                tmp_fd = None
                bucket.publish(tmp_name, filename)
                tmp_name = None
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache write: {exc}") from exc
                raise CacheWriteError(f"cannot publish cache entry: {exc}") from exc
        finally:
            with contextlib.suppress(OSError):
                validated.seek(0)
            if tmp_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(tmp_fd)
            if tmp_name is not None and bucket is not None:
                with contextlib.suppress(OSError):
                    bucket.unlink(tmp_name)
            if bucket is not None:
                with contextlib.suppress(OSError):
                    bucket.close()
            if root is not None:
                with contextlib.suppress(OSError):
                    root.close()

    def prune(
        self,
        current: Sequence[RagIndexedFile],
        removed: Sequence[RelativeFile],
    ) -> list[CacheWarning]:
        """Remove abandoned publication files and confirmed obsolete entries.

        Obsolete entries belong to an explicit removal or a revision behind the current scan.
        """
        self._require_available()
        warnings: list[CacheWarning] = []

        def warn(code: CacheWarning) -> None:
            if code not in warnings:
                warnings.append(code)

        try:
            _check_owned_ancestors(self._root)
        except CacheUnsafePathError:
            warn("cache_unsafe_path")
            return warnings

        current_map = {(f.source, f.relative_path): f.sha256 for f in current}
        removed_set = {(f.source, f.relative_path) for f in removed}

        root: _CacheDirectory | None = None
        try:
            try:
                root = _CacheDirectory(self._root)
            except FileNotFoundError:
                return warnings
            except OSError as exc:
                warn("cache_unsafe_path" if _is_unsafe_errno(exc.errno) else "prune_failed")
                return warnings

            try:
                prefixes = sorted(root.listdir())
            except OSError:
                warn("prune_failed")
                return warnings

            for prefix in prefixes:
                if not _BUCKET_NAME.fullmatch(prefix):
                    continue
                if is_link(self._root / prefix):
                    warn("cache_unsafe_path")
                    continue
                bucket: _CacheDirectory | None = None
                try:
                    try:
                        bucket = _CacheDirectory(prefix, parent=root)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        warn("cache_unsafe_path" if _is_unsafe_errno(exc.errno) else "prune_failed")
                        continue

                    try:
                        bucket.lock(publishing=False)
                        filenames = sorted(bucket.listdir())
                    except BlockingIOError:
                        continue
                    except OSError:
                        warn("prune_failed")
                        continue

                    for filename in filenames:
                        if _PUBLICATION_TEMP.fullmatch(filename):
                            try:
                                st = bucket.lstat(filename)
                                if _is_private_temp(st):
                                    bucket.unlink(filename)
                                else:
                                    warn("cache_unsafe_path")
                            except FileNotFoundError:
                                pass
                            except OSError:
                                warn("prune_failed")
                            continue
                        if not _is_cache_entry(filename, prefix):
                            continue
                        if is_link(self._root / prefix / filename):
                            warn("cache_unsafe_path")
                            continue
                        file_fd: int | None = None
                        fh: BinaryIO | None = None
                        key: DocumentKey | None = None
                        try:
                            file_fd = bucket.open_read(filename)
                            st = os.fstat(file_fd)
                            if not _is_regular_entry(st):
                                warn("cache_unsafe_path")
                                continue
                            fh = os.fdopen(file_fd, "rb")
                            file_fd = None
                            key = read_document_key(fh)
                        except InvalidDocument:
                            warn("cache_corrupt")
                            continue
                        except OSError as exc:
                            warn(
                                "cache_unsafe_path"
                                if _is_unsafe_errno(exc.errno)
                                else "prune_failed"
                            )
                            continue
                        finally:
                            if fh is not None:
                                with contextlib.suppress(OSError):
                                    fh.close()
                            if file_fd is not None:
                                with contextlib.suppress(OSError):
                                    os.close(file_fd)

                        identity = (key.source, key.relative_path)
                        should_delete = (
                            identity in current_map and key.source_sha256 != current_map[identity]
                        ) or identity in removed_set
                        if should_delete:
                            try:
                                bucket.unlink(filename)
                            except FileNotFoundError:
                                pass
                            except OSError as exc:
                                warn(
                                    "cache_unsafe_path"
                                    if _is_unsafe_errno(exc.errno)
                                    else "prune_failed"
                                )
                    if not _WINDOWS:
                        with contextlib.suppress(OSError):
                            root.rmdir(prefix)
                finally:
                    if bucket is not None:
                        with contextlib.suppress(OSError):
                            bucket.close()
        finally:
            if root is not None:
                with contextlib.suppress(OSError):
                    root.close()
        return warnings

    def usage(self) -> tuple[int, int]:
        """Return `(entries, bytes)` for cached `.jsonl.zst` files without loading or reading them."""
        self._require_available()
        _check_owned_ancestors(self._root)
        entries = 0
        total_bytes = 0
        root: _CacheDirectory | None = None
        try:
            try:
                root = _CacheDirectory(self._root)
            except FileNotFoundError:
                return 0, 0
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheReadError(f"cannot open cache root: {exc}") from exc

            try:
                prefixes = sorted(root.listdir())
            except OSError as exc:
                raise CacheReadError(f"cannot list cache root: {exc}") from exc

            for prefix in prefixes:
                if is_link(self._root / prefix):
                    raise CacheUnsafePathError("cache bucket is a link")
                if not _BUCKET_NAME.fullmatch(prefix):
                    continue
                bucket: _CacheDirectory | None = None
                try:
                    try:
                        bucket = _CacheDirectory(prefix, parent=root)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        if _is_unsafe_errno(exc.errno):
                            raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                        raise CacheReadError(f"cannot open cache bucket: {exc}") from exc

                    try:
                        filenames = sorted(bucket.listdir())
                    except OSError as exc:
                        raise CacheReadError(f"cannot list cache bucket: {exc}") from exc

                    for filename in filenames:
                        if is_link(self._root / prefix / filename):
                            raise CacheUnsafePathError("cache entry is a link")
                        if not _is_cache_entry(filename, prefix):
                            continue
                        try:
                            st = bucket.lstat(filename)
                        except FileNotFoundError:
                            continue
                        except OSError as exc:
                            if _is_unsafe_errno(exc.errno):
                                raise CacheUnsafePathError(f"unsafe cache entry: {exc}") from exc
                            raise CacheReadError(f"cannot stat cache entry: {exc}") from exc
                        if not _is_regular_entry(st):
                            raise CacheUnsafePathError(
                                "cache entry must be a regular single-link file"
                            )
                        entries += 1
                        total_bytes += st.st_size
                finally:
                    if bucket is not None:
                        with contextlib.suppress(OSError):
                            bucket.close()
        finally:
            if root is not None:
                with contextlib.suppress(OSError):
                    root.close()
        return entries, total_bytes

    def clear(self) -> tuple[int, int, str | None]:
        """Delete safe cache entries and report `(entries, bytes, failure_reason)`. Never follows
        links and continues past per-entry I/O failures."""
        self._require_available()
        try:
            _check_owned_ancestors(self._root)
        except CacheUnsafePathError as exc:
            return 0, 0, str(exc)

        cleared_entries = 0
        cleared_bytes = 0
        failures: list[str] = []
        root: _CacheDirectory | None = None
        try:
            try:
                root = _CacheDirectory(self._root)
            except FileNotFoundError:
                return 0, 0, None
            except OSError as exc:
                reason = (
                    f"unsafe cache root: {exc.strerror or exc}"
                    if _is_unsafe_errno(exc.errno)
                    else f"cannot open cache root: {exc.strerror or exc}"
                )
                return 0, 0, reason

            try:
                prefixes = sorted(root.listdir())
            except OSError as exc:
                return 0, 0, f"cannot list cache root: {exc.strerror or exc}"

            for prefix in prefixes:
                if is_link(self._root / prefix):
                    failures.append("refused unsafe link in extraction cache")
                    continue
                if prefix.startswith(".") or len(prefix) != 2:
                    continue
                owned_bucket = _BUCKET_NAME.fullmatch(prefix) is not None
                bucket: _CacheDirectory | None = None
                try:
                    try:
                        bucket = _CacheDirectory(prefix, parent=root)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        failures.append(
                            "refused unsafe bucket in extraction cache"
                            if _is_unsafe_errno(exc.errno)
                            else f"cannot open cache bucket: {exc.strerror or exc}"
                        )
                        continue

                    try:
                        if owned_bucket:
                            bucket.lock(publishing=False)
                        filenames = sorted(bucket.listdir())
                    except BlockingIOError:
                        failures.append("cache publication is in progress")
                        continue
                    except OSError as exc:
                        failures.append(f"cannot list cache bucket: {exc.strerror or exc}")
                        continue

                    for filename in filenames:
                        if is_link(self._root / prefix / filename):
                            failures.append("refused unsafe link in extraction cache")
                            continue
                        try:
                            st = bucket.lstat(filename)
                        except FileNotFoundError:
                            continue
                        except OSError as exc:
                            failures.append(exc.strerror or str(exc))
                            continue
                        if not _is_regular_entry(st):
                            failures.append("refused unsafe entry in extraction cache")
                            continue
                        if not owned_bucket:
                            continue
                        if _is_cache_entry(filename, prefix):
                            try:
                                bucket.unlink(filename)
                            except FileNotFoundError:
                                continue
                            except OSError as exc:
                                failures.append(exc.strerror or str(exc))
                            else:
                                cleared_entries += 1
                                cleared_bytes += st.st_size
                        elif _PUBLICATION_TEMP.fullmatch(filename) and _is_private_temp(st):
                            try:
                                bucket.unlink(filename)
                            except FileNotFoundError:
                                continue
                            except OSError as exc:
                                failures.append(exc.strerror or str(exc))
                    if owned_bucket and not _WINDOWS:
                        with contextlib.suppress(OSError):
                            root.rmdir(prefix)
                finally:
                    if bucket is not None:
                        with contextlib.suppress(OSError):
                            bucket.close()
        finally:
            if root is not None:
                with contextlib.suppress(OSError):
                    root.close()

        if not failures and not _WINDOWS:
            with contextlib.suppress(OSError):
                os.rmdir(self._root)
        error = "; ".join(dict.fromkeys(failures)) if failures else None
        return cleared_entries, cleared_bytes, error
