"""Subject-scoped verified extraction cache with pinned parents and atomic publication."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from groundly_contracts.api import CacheWarning
from groundly_contracts.rag import RagIndexedFile, RelativeFile

from groundly_rag.document import DocumentKey, InvalidDocument
from groundly_rag.document_io import read_document, read_document_key
from groundly_rag.models.paths import is_link

_COPY_CHUNK_BYTES = 64 * 1024
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
_WRITE_NEW_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)


class ExtractionCacheError(Exception):
    """Base class for extraction cache failures distinct from a clean miss."""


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


def _open_dir(path: Path | str, *, dir_fd: int | None = None) -> int:
    if dir_fd is None:
        return os.open(path, _DIR_FLAGS)
    return os.open(path, _DIR_FLAGS, dir_fd=dir_fd)


def _is_unsafe_errno(err: int | None) -> bool:
    return err in {errno.ELOOP, errno.ENOTDIR}


class ExtractionCache:
    """Disposable subject-local cache under `subjects/<subject>/extraction-cache`."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    @contextmanager
    def open(self, key: DocumentKey) -> Iterator[BinaryIO | None]:
        """Return a rewound verified stream on hit, `None` on miss, or raise a typed cache error."""
        _check_owned_ancestors(self._root)
        prefix, filename = _key_location(key)
        if is_link(self._root / prefix) or is_link(self._root / prefix / filename):
            raise CacheUnsafePathError("cache entry path contains a link")

        root_fd: int | None = None
        prefix_fd: int | None = None
        file_fd: int | None = None
        fh: BinaryIO | None = None
        try:
            try:
                root_fd = _open_dir(self._root)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheReadError(f"cannot open cache root: {exc}") from exc

            try:
                prefix_fd = _open_dir(prefix, dir_fd=root_fd)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                raise CacheReadError(f"cannot open cache bucket: {exc}") from exc

            try:
                file_fd = os.open(filename, _READ_FLAGS, dir_fd=prefix_fd)
            except FileNotFoundError:
                yield None
                return
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache entry: {exc}") from exc
                raise CacheReadError(f"cannot open cache entry: {exc}") from exc

            st = os.fstat(file_fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise CacheUnsafePathError("cache entry must be a regular single-link file")

            fh = os.fdopen(file_fd, "rb")
            file_fd = None
            try:
                for _page in read_document(fh, expected=key):
                    pass
                fh.seek(0)
            except InvalidDocument as exc:
                with contextlib.suppress(OSError):
                    os.unlink(filename, dir_fd=prefix_fd)
                raise CacheCorruptionError(str(exc)) from exc
            except OSError as exc:
                raise CacheReadError(f"failed to read cache entry: {exc}") from exc

            # Parent fds are no longer needed once `fh` is verified and pinned.
            os.close(prefix_fd)
            prefix_fd = None
            os.close(root_fd)
            root_fd = None

            yield fh
        finally:
            if fh is not None:
                with contextlib.suppress(OSError):
                    fh.close()
            if file_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(file_fd)
            if prefix_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(prefix_fd)
            if root_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(root_fd)

    def publish(self, key: DocumentKey, validated: BinaryIO) -> None:
        """Atomically publish a validated stream to the subject cache."""
        _check_owned_ancestors(self._root)
        prefix, filename = _key_location(key)
        if is_link(self._root / prefix) or is_link(self._root / prefix / filename):
            raise CacheUnsafePathError("cache destination contains a link")

        root_fd: int | None = None
        prefix_fd: int | None = None
        tmp_fd: int | None = None
        tmp_name: str | None = None
        try:
            try:
                self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
                _check_owned_ancestors(self._root)
                root_fd = _open_dir(self._root)
            except CacheUnsafePathError:
                raise
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheWriteError(f"cannot prepare cache root: {exc}") from exc

            try:
                try:
                    os.mkdir(prefix, 0o700, dir_fd=root_fd)
                except FileExistsError:
                    pass
                prefix_fd = _open_dir(prefix, dir_fd=root_fd)
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                raise CacheWriteError(f"cannot prepare cache bucket: {exc}") from exc

            try:
                existing = os.lstat(filename, dir_fd=prefix_fd)
            except FileNotFoundError:
                existing = None
            except OSError as exc:
                raise CacheWriteError(f"cannot inspect cache target: {exc}") from exc
            if existing is not None and stat.S_ISLNK(existing.st_mode):
                raise CacheUnsafePathError("cache target is a link")

            tmp_name = f".tmp-{uuid.uuid4().hex}.jsonl.zst"
            try:
                tmp_fd = os.open(tmp_name, _WRITE_NEW_FLAGS, 0o600, dir_fd=prefix_fd)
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
                os.rename(tmp_name, filename, src_dir_fd=prefix_fd, dst_dir_fd=prefix_fd)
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
            if tmp_name is not None and prefix_fd is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name, dir_fd=prefix_fd)
            if prefix_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(prefix_fd)
            if root_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(root_fd)

    def prune(
        self,
        current: Sequence[RagIndexedFile],
        removed: Sequence[RelativeFile],
    ) -> list[CacheWarning]:
        """Evict only confirmed obsolete revisions for `current` files and explicit `removed`
        entries. Never deletes entries for unmentioned sources or unreadable/unsafe paths."""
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

        root_fd: int | None = None
        try:
            try:
                root_fd = _open_dir(self._root)
            except FileNotFoundError:
                return warnings
            except OSError as exc:
                warn("cache_unsafe_path" if _is_unsafe_errno(exc.errno) else "prune_failed")
                return warnings

            try:
                prefixes = sorted(os.listdir(root_fd))
            except OSError:
                warn("prune_failed")
                return warnings

            for prefix in prefixes:
                if prefix.startswith(".") or len(prefix) != 2:
                    continue
                if is_link(self._root / prefix):
                    warn("cache_unsafe_path")
                    continue
                prefix_fd: int | None = None
                try:
                    try:
                        prefix_fd = _open_dir(prefix, dir_fd=root_fd)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        warn("cache_unsafe_path" if _is_unsafe_errno(exc.errno) else "prune_failed")
                        continue

                    try:
                        filenames = sorted(os.listdir(prefix_fd))
                    except OSError:
                        warn("prune_failed")
                        continue

                    for filename in filenames:
                        if filename.startswith(".") or not filename.endswith(".jsonl.zst"):
                            continue
                        if is_link(self._root / prefix / filename):
                            warn("cache_unsafe_path")
                            continue
                        file_fd: int | None = None
                        fh: BinaryIO | None = None
                        key: DocumentKey | None = None
                        try:
                            file_fd = os.open(filename, _READ_FLAGS, dir_fd=prefix_fd)
                            st = os.fstat(file_fd)
                            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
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
                                os.unlink(filename, dir_fd=prefix_fd)
                            except FileNotFoundError:
                                pass
                            except OSError as exc:
                                warn(
                                    "cache_unsafe_path"
                                    if _is_unsafe_errno(exc.errno)
                                    else "prune_failed"
                                )
                    with contextlib.suppress(OSError):
                        os.rmdir(prefix, dir_fd=root_fd)
                finally:
                    if prefix_fd is not None:
                        with contextlib.suppress(OSError):
                            os.close(prefix_fd)
        finally:
            if root_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(root_fd)
        return warnings

    def usage(self) -> tuple[int, int]:
        """Return `(entries, bytes)` for cached `.jsonl.zst` files without loading or reading them."""
        _check_owned_ancestors(self._root)
        entries = 0
        total_bytes = 0
        root_fd: int | None = None
        try:
            try:
                root_fd = _open_dir(self._root)
            except FileNotFoundError:
                return 0, 0
            except OSError as exc:
                if _is_unsafe_errno(exc.errno):
                    raise CacheUnsafePathError(f"unsafe cache root: {exc}") from exc
                raise CacheReadError(f"cannot open cache root: {exc}") from exc

            try:
                prefixes = sorted(os.listdir(root_fd))
            except OSError as exc:
                raise CacheReadError(f"cannot list cache root: {exc}") from exc

            for prefix in prefixes:
                if is_link(self._root / prefix):
                    raise CacheUnsafePathError("cache bucket is a link")
                if prefix.startswith(".") or len(prefix) != 2:
                    continue
                prefix_fd: int | None = None
                try:
                    try:
                        prefix_fd = _open_dir(prefix, dir_fd=root_fd)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        if _is_unsafe_errno(exc.errno):
                            raise CacheUnsafePathError(f"unsafe cache bucket: {exc}") from exc
                        raise CacheReadError(f"cannot open cache bucket: {exc}") from exc

                    try:
                        filenames = sorted(os.listdir(prefix_fd))
                    except OSError as exc:
                        raise CacheReadError(f"cannot list cache bucket: {exc}") from exc

                    for filename in filenames:
                        if is_link(self._root / prefix / filename):
                            raise CacheUnsafePathError("cache entry is a link")
                        if filename.startswith(".") or not filename.endswith(".jsonl.zst"):
                            continue
                        try:
                            st = os.lstat(filename, dir_fd=prefix_fd)
                        except FileNotFoundError:
                            continue
                        except OSError as exc:
                            if _is_unsafe_errno(exc.errno):
                                raise CacheUnsafePathError(f"unsafe cache entry: {exc}") from exc
                            raise CacheReadError(f"cannot stat cache entry: {exc}") from exc
                        if (
                            stat.S_ISLNK(st.st_mode)
                            or not stat.S_ISREG(st.st_mode)
                            or st.st_nlink != 1
                        ):
                            raise CacheUnsafePathError(
                                "cache entry must be a regular single-link file"
                            )
                        entries += 1
                        total_bytes += st.st_size
                finally:
                    if prefix_fd is not None:
                        with contextlib.suppress(OSError):
                            os.close(prefix_fd)
        finally:
            if root_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(root_fd)
        return entries, total_bytes

    def clear(self) -> tuple[int, int, str | None]:
        """Delete safe cache entries and report `(entries, bytes, failure_reason)`. Never follows
        links and continues past per-entry I/O failures."""
        try:
            _check_owned_ancestors(self._root)
        except CacheUnsafePathError as exc:
            return 0, 0, str(exc)

        cleared_entries = 0
        cleared_bytes = 0
        failures: list[str] = []
        root_fd: int | None = None
        try:
            try:
                root_fd = _open_dir(self._root)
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
                prefixes = sorted(os.listdir(root_fd))
            except OSError as exc:
                return 0, 0, f"cannot list cache root: {exc.strerror or exc}"

            for prefix in prefixes:
                if is_link(self._root / prefix):
                    failures.append("refused unsafe link in extraction cache")
                    continue
                if prefix.startswith(".") or len(prefix) != 2:
                    continue
                prefix_fd: int | None = None
                try:
                    try:
                        prefix_fd = _open_dir(prefix, dir_fd=root_fd)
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
                        filenames = sorted(os.listdir(prefix_fd))
                    except OSError as exc:
                        failures.append(f"cannot list cache bucket: {exc.strerror or exc}")
                        continue

                    for filename in filenames:
                        if is_link(self._root / prefix / filename):
                            failures.append("refused unsafe link in extraction cache")
                            continue
                        try:
                            st = os.lstat(filename, dir_fd=prefix_fd)
                        except FileNotFoundError:
                            continue
                        except OSError as exc:
                            failures.append(exc.strerror or str(exc))
                            continue
                        if (
                            stat.S_ISLNK(st.st_mode)
                            or not stat.S_ISREG(st.st_mode)
                            or st.st_nlink != 1
                        ):
                            failures.append("refused unsafe entry in extraction cache")
                            continue
                        if filename.endswith(".jsonl.zst") and not filename.startswith("."):
                            try:
                                os.unlink(filename, dir_fd=prefix_fd)
                            except FileNotFoundError:
                                continue
                            except OSError as exc:
                                failures.append(exc.strerror or str(exc))
                            else:
                                cleared_entries += 1
                                cleared_bytes += st.st_size
                        elif filename.startswith(".tmp-"):
                            try:
                                os.unlink(filename, dir_fd=prefix_fd)
                            except FileNotFoundError:
                                continue
                            except OSError as exc:
                                failures.append(exc.strerror or str(exc))
                    with contextlib.suppress(OSError):
                        os.rmdir(prefix, dir_fd=root_fd)
                finally:
                    if prefix_fd is not None:
                        with contextlib.suppress(OSError):
                            os.close(prefix_fd)
        finally:
            if root_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(root_fd)

        if not failures:
            with contextlib.suppress(OSError):
                os.rmdir(self._root)
        error = "; ".join(dict.fromkeys(failures)) if failures else None
        return cleared_entries, cleared_bytes, error
