"""The zip a bundle is, and the folder a backup is.

A zip being read comes from a stranger: nothing is written before the whole directory matches the
manifest, and every file is made where the manifest's checked names say, never where the zip says.

A backup's folder is shared with a drive's app: no link below it is followed, only regular files
are read, and each file is whole or absent."""

import contextlib
import errno
import hashlib
import json
import os
import shutil
import stat
import struct
import threading
import uuid
import zipfile
import zlib
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from pathlib import Path, PurePath
from typing import BinaryIO

from groundly_server.modules.sharing.domain import (
    BACKUP_FORMAT,
    BACKUP_MESSAGE,
    FILE_PART,
    LIST_PART,
    MARKER,
    MARKER_PART,
    MAX_DIRECTORY_BYTES,
    MAX_ENTRIES,
    MAX_MANIFEST_BYTES,
    SPARE_BYTES,
    STORED_NAME,
    ZIP_FIRST,
    BackupChanged,
    BackupFolderFailed,
    BackupFolderRefused,
    BackupList,
    BackupStopped,
    BundleFile,
    BundleManifest,
    BundleNotFound,
    Found,
    Held,
    InvalidBundle,
    NotABackup,
    OtherList,
    SourceGone,
    SourceUnreadable,
    Stored,
    expected_entries,
    manifest_bytes,
    material_entry,
    quoted,
    read_list,
    read_manifest,
    readable_list,
)
from groundly_server.modules.sharing.ports import BackupFolders
from groundly_server.modules.subjects import SubjectName, within

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

_CHUNK = 2**20
_END = struct.Struct("<4s4H2LH")
_LOCATOR = struct.Struct("<4sLQL")
_END64 = struct.Struct("<4sQ2H2L4Q")
_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
# What the zip library raises over a damaged or unusual archive.
_DAMAGED = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    NotImplementedError,
    RuntimeError,
    ValueError,
    struct.error,
)


def _check_end(handle: BinaryIO) -> None:
    """Refuse an oversized directory from the end record, before the zip library loads it."""
    length = handle.seek(0, 2)
    start = max(0, length - _END.size - 0xFFFF)
    handle.seek(start)
    tail = handle.read()
    # Found as the zip library finds it: a record with no comment at the very end, else the last.
    at = len(tail) - _END.size
    if at < 0 or tail[at : at + 4] != b"PK\x05\x06" or tail[-2:] != b"\0\0":
        at = tail.rfind(b"PK\x05\x06")
    if at < 0 or at + _END.size > len(tail):
        raise InvalidBundle("this is not a bundle: it is not a zip file")
    _, _, _, _, entries, size, _, _ = _END.unpack_from(tail, at)
    end = start + at
    if end >= _LOCATOR.size:
        handle.seek(end - _LOCATOR.size)
        magic, _, offset, _ = _LOCATOR.unpack(handle.read(_LOCATOR.size))
        if magic == b"PK\x06\x07":
            # Libraries differ on where to read it from, so it must be where both would look.
            record = end - _LOCATOR.size - _END64.size
            if record < 0 or offset != record:
                raise InvalidBundle("this is not a bundle: its zip64 end record is misplaced")
            handle.seek(record)
            fields = _END64.unpack(handle.read(_END64.size))
            if fields[0] != b"PK\x06\x06":
                raise InvalidBundle("this is not a bundle: its zip64 end record is misplaced")
            entries, size = fields[7], fields[8]
    if entries > MAX_ENTRIES or size > MAX_DIRECTORY_BYTES:
        raise InvalidBundle(
            f"the zip's directory is too large: a bundle holds at most {MAX_ENTRIES} entries"
        )


def _unreadable(path: Path, error: OSError) -> InvalidBundle:
    kind = errno.errorcode.get(error.errno or 0, "an I/O error")
    return InvalidBundle(f"{path} cannot be read: {kind}")


@contextlib.contextmanager
def _opened(path: Path) -> Iterator[zipfile.ZipFile]:
    if not path.is_absolute():
        raise InvalidBundle("give the bundle's absolute path")
    try:
        # A pipe left at that name would never finish opening.
        if not stat.S_ISREG(path.stat().st_mode):
            # isfile opens nothing, so a pipe of that name can't hold it up
            if any(os.path.isfile(path / name) for name in (MARKER, "bundle.json")):
                raise InvalidBundle(BACKUP_MESSAGE)
            raise InvalidBundle(f"{path} is not a file")
        handle = path.open("rb")
    except InvalidBundle:
        raise
    except (FileNotFoundError, NotADirectoryError):
        raise BundleNotFound(path) from None
    except OSError as e:
        raise _unreadable(path, e) from None
    except ValueError:  # a NUL in it
        raise InvalidBundle("that is not the path of a file") from None
    with handle:
        _check_end(handle)
        try:
            with zipfile.ZipFile(handle) as bundle:
                if len(bundle.infolist()) > MAX_ENTRIES:
                    raise InvalidBundle(f"a bundle holds at most {MAX_ENTRIES} entries")
                yield bundle
        except InvalidBundle:
            raise
        except _DAMAGED:
            raise InvalidBundle("this is not a bundle: its zip is damaged") from None


def _plain(info: zipfile.ZipInfo) -> str:
    """The entry's name, once it is a plain file stored a way Groundly reads."""
    name = info.orig_filename  # `filename` is cut at a NUL
    if info.flag_bits & 0x1:
        raise InvalidBundle(f"entry {quoted(name)} is encrypted")
    if stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG):
        raise InvalidBundle(f"entry {quoted(name)} is a link or a special file")
    if info.compress_type not in _METHODS:
        raise InvalidBundle(f"entry {quoted(name)} is compressed a way Groundly does not read")
    return name


def _directory(
    bundle: zipfile.ZipFile, expected: Mapping[str, tuple[str, int]]
) -> dict[str, zipfile.ZipInfo]:
    """Every entry by name, once the zip holds exactly the manifest's."""
    found: dict[str, zipfile.ZipInfo] = {}
    for info in bundle.infolist():
        name = _plain(info)
        if name in found:
            raise InvalidBundle(f"entry {quoted(name)} appears twice")
        if name != "bundle.json" and name not in expected:
            raise InvalidBundle(f"entry {quoted(name)} is not in bundle.json")
        if name != "bundle.json" and info.file_size != expected[name][1]:
            raise InvalidBundle(f"entry {quoted(name)} is not the size bundle.json declares")
        found[name] = info
    for name in expected:
        if name not in found:
            raise InvalidBundle(f"entry {quoted(name)} is missing from the zip")
    return found


def _stays(folder: PurePath, name: str) -> bool:
    """Whether every segment of `name` lands directly under the one before. Windows reads a
    drive in a segment such as "D:x" and joins it somewhere else."""
    for segment in name.split("/"):
        child = folder / segment
        if child.parent != folder or child.name != segment:
            return False
        folder = child
    return True


def _new_file(base: Path, name: str) -> tuple[Path, BinaryIO]:
    """A new file at `name` below `base`, reached and made without following a link."""
    if not _stays(base, name):
        raise InvalidBundle(
            f"entry {quoted(name)} would be written outside its folder on this computer"
        )
    path = base
    refused = InvalidBundle(f"staging already holds something where entry {quoted(name)} goes")
    base.parent.mkdir(parents=True, exist_ok=True)
    for segment in name.split("/"):
        if path.is_symlink():
            raise refused
        try:
            path.mkdir(exist_ok=True)
        except FileExistsError:
            raise refused from None
        path = path / segment
    try:
        return path, path.open("xb")
    except FileExistsError:
        raise refused from None


def _save(
    bundle: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    base: Path,
    name: str,
    listed: tuple[str, int],
    written: Callable[[int], None],
) -> None:
    expected, size = listed
    path, out = _new_file(base, name)
    saved = False
    try:
        digest, read = hashlib.sha256(), 0
        with out, bundle.open(info) as entry:
            # One byte past the declared size is enough to know an entry is larger.
            while chunk := entry.read(min(_CHUNK, size + 1 - read)):
                read += len(chunk)
                if read > size:
                    break
                digest.update(chunk)
                out.write(chunk)
                written(read)
        if (read, digest.hexdigest()) != (size, expected):
            raise InvalidBundle(f"entry {quoted(info.orig_filename)} has the wrong size or digest")
        saved = True
    finally:
        if not saved:
            path.unlink(missing_ok=True)


def _copy(bundle: zipfile.ZipFile, file: BundleFile, root: Path | None) -> str | None:
    """Why the file under `root` cannot go into the bundle as listed; None once it is in. A
    failure to write the bundle raises."""
    try:
        if root is None or not root.is_dir():
            return "its source is not available"
        path = root / file.relative_path
        if not path.is_file():  # a pipe left at that name would never finish opening
            return "missing"
        source = path.open("rb")
    except OSError:
        return "cannot be read"
    digest, size = hashlib.sha256(), 0
    # Stored as it is: course files are mostly PDFs and images, compressed already.
    info = zipfile.ZipInfo(material_entry(file))
    info.compress_type = zipfile.ZIP_STORED
    with source, bundle.open(info, "w", force_zip64=True) as entry:
        while True:
            try:
                # One byte past the listed size is enough to know a file grew.
                chunk = source.read(min(_CHUNK, file.size + 1 - size))
            except OSError:
                return "cannot be read"
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            entry.write(chunk)
    if (size, digest.hexdigest()) != (file.size, file.sha256):
        return "changed since it was indexed"
    return None


class ZipBundles:
    def manifest(self, path: Path) -> BundleManifest:
        """The checked manifest; no other entry is read. Blocking."""
        try:
            with _opened(path) as bundle:
                names = set(bundle.namelist())
                if "bundle.json" not in names:
                    if {"manifest.json", "store.db"} <= names:
                        raise InvalidBundle("made by Groundly 1 — index its files again instead")
                    raise InvalidBundle("this is not a bundle: it has no bundle.json")
                info = bundle.getinfo("bundle.json")
                _plain(info)
                with bundle.open(info) as entry:
                    raw = entry.read(MAX_MANIFEST_BYTES + 1)
        except OSError as e:  # a failing disk, or offsets that point nowhere
            raise _unreadable(path, e) from None
        return read_manifest(raw)

    def extract(
        self,
        path: Path,
        manifest: BundleManifest,
        data: Path,
        materials: Path,
        stop: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> None:
        """Extract every entry the manifest lists: the data entries under `data`, the files as
        `<source>/<relative path>` under `materials`. Returns early once `stop` says so.
        Blocking."""
        expected = expected_entries(manifest)
        total = sum(size for _, size in expected.values())
        where = {name: (data, name) for name in expected}
        if "materials" in manifest.parts:
            where |= {
                material_entry(f): (materials, f"{f.source}/{f.relative_path}")
                for f in manifest.files
            }
        with _opened(path) as bundle:
            found = _directory(bundle, expected)
            data.mkdir(parents=True, exist_ok=True)
            if total + SPARE_BYTES > shutil.disk_usage(data).free:
                raise InvalidBundle("there is not enough free space for what the bundle holds")
            done = 0
            progress(done, total)
            for name, listed in expected.items():
                if stop():
                    return
                base, relative = where[name]
                before = done
                _save(
                    bundle,
                    found[name],
                    base,
                    relative,
                    listed,
                    lambda read, before=before: progress(before + read, total),
                )
                done += listed[1]

    def write(
        self,
        target: Path,
        manifest: BundleManifest,
        staging: Path,
        roots: Mapping[str, Path],
    ) -> list[tuple[str, str]]:
        failed: list[tuple[str, str]] = []
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("bundle.json", manifest_bytes(manifest))
            for entry in manifest.entries:
                bundle.write(staging / entry.path, entry.path)
            files = manifest.files if "materials" in manifest.parts else ()
            for file in files:
                if cause := _copy(bundle, file, roots.get(file.source)):
                    failed.append((f"{file.source}/{file.relative_path}", cause))
        return failed


# With these a folder is held open and everything is done from its descriptor. Without them
# (Windows), each part of a path is checked for a link before it is used.
_ANCHORED = (
    os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# A pipe never makes an open wait.
_READ = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | getattr(os, "O_BINARY", 0)
_AWAY = "the backup folder can't be reached"
_MAX_MARKER = 4096
_JUNCTION = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_PREPARING = threading.Lock()


def _sync(fd: int) -> None:
    """Put a file on the disk itself. On macOS fsync alone leaves it in the drive's cache."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if fcntl is not None and full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:  # the file system refuses it
            pass
    os.fsync(fd)


def _is_link(st: os.stat_result) -> bool:
    reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(st.st_mode) or (
        bool(reparse) and getattr(st, "st_reparse_tag", 0) == _JUNCTION
    )


class _NotRegular(OSError):
    pass


class _Link(OSError):
    pass


class _Folder:
    """One open folder. Every name given to it is a single segment, and no link is followed."""

    def __init__(self, path: Path, fd: int | None) -> None:
        self.path, self.fd = path, fd

    @classmethod
    @contextlib.contextmanager
    def open(cls, path: Path) -> "Iterator[_Folder]":
        """`path` is resolved: a link put in its place since is not followed."""
        if _ANCHORED:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                yield cls(path, fd)
            finally:
                os.close(fd)
        else:
            st = os.lstat(path)
            if _is_link(st):
                raise _Link(errno.ELOOP, "a link")
            if not stat.S_ISDIR(st.st_mode):
                raise NotADirectoryError(errno.ENOTDIR, "not a folder")
            yield cls(path, None)

    def _name(self, name: str) -> str | Path:
        return name if self.fd is not None else self.path / name

    def stat(self, name: str) -> os.stat_result:
        return os.stat(self._name(name), dir_fd=self.fd, follow_symlinks=False)

    def lookup(self, name: str) -> os.stat_result | None:
        """None only when nothing is there."""
        try:
            return self.stat(name)
        except FileNotFoundError:
            return None

    def names(self) -> list[str]:
        return os.listdir(self.fd if self.fd is not None else self.path)

    @contextlib.contextmanager
    def child(self, name: str) -> "Iterator[_Folder]":
        if self.fd is None:
            with _Folder.open(self.path / name) as folder:
                yield folder
            return
        try:
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.fd)
        except OSError:
            # A link is reported differently from one system to the next.
            found = self.lookup(name)
            if found is not None and _is_link(found):
                raise _Link(errno.ELOOP, "a link") from None
            raise
        try:
            yield _Folder(self.path / name, fd)
        finally:
            os.close(fd)

    def reader(self, name: str) -> BinaryIO:
        """A regular file, open for reading."""
        try:
            if self.fd is None and _is_link(self.stat(name)):
                raise _Link(errno.ELOOP, "a link")
            fd = os.open(self._name(name), _READ, dir_fd=self.fd)
        except _Link:
            raise
        except OSError:
            found = self.lookup(name)
            if found is not None and _is_link(found):
                raise _Link(errno.ELOOP, "a link") from None
            if found is not None and not stat.S_ISREG(found.st_mode):
                raise _NotRegular(errno.EINVAL, "not a regular file") from None
            raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _NotRegular(errno.EINVAL, "not a regular file")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise

    def writer(self, name: str) -> BinaryIO:
        """A new private file."""
        fd = os.open(self._name(name), _NEW, 0o600, dir_fd=self.fd)
        return os.fdopen(fd, "wb")

    def make(self, name: str) -> None:
        try:
            os.mkdir(self._name(name), dir_fd=self.fd)
        except FileExistsError:
            return
        self.sync()

    def replace(self, old: str, new: str) -> None:
        os.replace(self._name(old), self._name(new), src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def unlink(self, name: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self._name(name), dir_fd=self.fd)

    def sync(self) -> None:
        """Keep the folder's entries. Not every platform or file system can, which stops
        nothing."""
        with contextlib.suppress(OSError):
            if self.fd is not None:
                _sync(self.fd)


def _flush(out: BinaryIO) -> None:
    out.flush()
    _sync(out.fileno())


def _part(name: str) -> str:
    return f".{name}.{uuid.uuid4().hex}.part"


def _cause(error: OSError) -> str:
    """An error is named by its kind alone: its own text holds paths."""
    if error.errno in (errno.ENOSPC, errno.EDQUOT):
        return "the disk is full"
    if error.errno in (errno.ENOENT, errno.ENXIO, errno.ENODEV, errno.ESTALE):
        return _AWAY
    return f"the backup folder failed: {errno.errorcode.get(error.errno or 0, 'an I/O error')}"


def _marker(root: _Folder) -> str | None:
    """Why the marker of the folder can't be taken, None once it can; raises
    FileNotFoundError without one."""
    try:
        with root.reader(MARKER) as handle:
            raw = handle.read(_MAX_MARKER + 1)
        number = json.loads(raw)["format"] if len(raw) <= _MAX_MARKER else None
    except FileNotFoundError:
        raise
    except _Link:
        return f"its {MARKER} is a link"
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return f"its {MARKER} can't be read"
    if type(number) is not int:
        return f"its {MARKER} can't be read"
    return None if number == BACKUP_FORMAT else "it was made by a later Groundly"


def _require_marker(root: _Folder) -> None:
    try:
        refused = _marker(root)
    except FileNotFoundError:
        raise BackupFolderFailed(_AWAY) from None
    if refused is not None:
        raise BackupFolderFailed(_AWAY)


@contextlib.contextmanager
def _marked(folder: Path) -> Iterator[_Folder]:
    """The backup's folder, its marker read through the handle the work is then done with."""
    try:
        with _Folder.open(folder) as root:
            _require_marker(root)
            yield root
    except (_Link, NotADirectoryError):
        raise BackupFolderFailed(_AWAY) from None
    except (SourceGone, SourceUnreadable):  # a file of the backup, not its folder
        raise
    except OSError as error:
        raise BackupFolderFailed(_cause(error)) from None


def _not_followed(subject: str, error: OSError) -> BackupFolderFailed:
    if isinstance(error, _Link):
        return BackupFolderFailed(
            f"{subject} in the backup folder is a link — Groundly doesn't follow it"
        )
    return BackupFolderFailed(f"the list of {subject} in the backup folder is not a regular file")


@contextlib.contextmanager
def _inside(parent: _Folder, name: str, subject: str, make: bool) -> Iterator[_Folder | None]:
    """The folder `name` of a course; None if it isn't there and `make` is not asked."""
    if make:
        parent.make(name)
    elif parent.lookup(name) is None:
        yield None
        return
    with contextlib.ExitStack() as opened:
        try:
            folder = opened.enter_context(parent.child(name))
        except _Link as error:
            raise _not_followed(subject, error) from None
        except NotADirectoryError:
            raise BackupFolderFailed(
                f"{subject} in the backup folder holds a file where a folder belongs"
            ) from None
        yield folder


@contextlib.contextmanager
def _course_of(
    folder: Path, subject: str, make: bool = False
) -> Iterator[tuple[_Folder, _Folder | None]]:
    """The backup's folder and the course's in it."""
    if not subject or subject.startswith(".") or Path(subject).name != subject or "\0" in subject:
        raise ValueError("not a course's name")
    with _marked(folder) as root, _inside(root, subject, subject, make) as course:
        yield root, course


def _list_of(course: _Folder, subject: str) -> tuple[bytes | None, str | None]:
    """The list's bytes and digest: both None without a list, the bytes also None when it is too
    large to load."""
    digest, chunks, size = hashlib.sha256(), [], 0
    try:
        with course.reader("bundle.json") as handle:
            # Asked first, so a list over the limit is never collected.
            large = os.fstat(handle.fileno()).st_size > MAX_MANIFEST_BYTES
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
                size += len(chunk)
                if not large and size <= MAX_MANIFEST_BYTES:
                    chunks.append(chunk)
                else:
                    chunks.clear()
    except FileNotFoundError:
        return None, None
    except (_Link, _NotRegular) as error:
        raise _not_followed(subject, error) from None
    small = not large and size <= MAX_MANIFEST_BYTES
    return (b"".join(chunks) if small else None), digest.hexdigest()


def _regular(folder: _Folder) -> Iterator[tuple[str, int]]:
    for name in folder.names():
        found = folder.lookup(name)  # never opened: that can make a drive's app download it
        if found is not None and stat.S_ISREG(found.st_mode) and not _is_link(found):
            yield name, found.st_size


def _open_to_read(folder: _Folder, name: str) -> BinaryIO:
    try:
        return folder.reader(name)
    except (FileNotFoundError, NotADirectoryError, _Link, _NotRegular):
        raise SourceGone("no file is there") from None
    except OSError as error:
        raise SourceUnreadable(errno.errorcode.get(error.errno or 0, "an I/O error")) from None


class FolderBackups:
    """A backup's folder. Every call blocks."""

    def check(self, folder: Path, closed: Sequence[Path]) -> Path:
        if not folder.is_absolute():
            raise BackupFolderRefused("give the backup folder's absolute path")
        try:
            resolved = folder.resolve()
            try:
                found = resolved.stat()
            except FileNotFoundError:
                found = None
            if found is not None and not stat.S_ISDIR(found.st_mode):
                raise BackupFolderRefused(f"{folder} is a file, not a folder")
            if found is None and not resolved.parent.is_dir():
                raise BackupFolderRefused(f"the folder that would hold {folder} doesn't exist")
            for other in closed:
                target = other.resolve()
                # The paths too: a folder that is gone, or not made yet, has no identity.
                if (
                    within(resolved if found else resolved.parent, other)
                    or (found and within(other, resolved))
                    or target.is_relative_to(resolved)
                    or resolved.is_relative_to(target)
                ):
                    # The folder it meets isn't named: a reply holds no path but the request's.
                    raise BackupFolderRefused(
                        f"{folder} is inside Groundly's own folder or a linked course folder, "
                        "or holds one — choose a folder outside it"
                    )
            if found is None:
                return resolved
            with _Folder.open(resolved) as root:
                shown = any(not name.startswith(".") for name in root.names())
                try:
                    refused = _marker(root)
                except FileNotFoundError:
                    if shown:
                        raise BackupFolderRefused(
                            f"{folder} is not empty and is not a Groundly backup"
                        ) from None
                    refused = None
        except BackupFolderRefused:
            raise
        except (ValueError, RuntimeError):  # a NUL; before 3.13, a loop of links
            raise BackupFolderRefused("that is not the path of a folder") from None
        except OSError as error:
            kind = errno.errorcode.get(error.errno or 0, "an I/O error")
            raise BackupFolderRefused(f"{folder} can't be read: {kind}") from None
        if refused is not None:
            raise BackupFolderRefused(f"{folder} can't be used: {refused}")
        return resolved

    def locate(self, folder: Path) -> tuple[Path, list[Found]]:
        if not folder.is_absolute():
            raise BackupFolderRefused("give the backup folder's absolute path")
        try:
            resolved = folder.resolve()
            file = resolved.exists() and not resolved.is_dir()
        except (ValueError, RuntimeError):  # a NUL; before 3.13, a loop of links
            raise BackupFolderRefused("that is not the path of a folder") from None
        except OSError as error:
            raise BackupFolderFailed(_cause(error)) from None
        if file:
            raise NotABackup(ZIP_FIRST)
        try:
            return resolved, self.courses(resolved)
        except NotABackup as error:  # named as the student gave it
            raise NotABackup(str(error).replace(str(resolved), str(folder), 1)) from None

    def prepare(self, folder: Path) -> None:
        with _PREPARING:
            try:
                folder.mkdir()
                with contextlib.suppress(OSError), _Folder.open(folder.parent) as parent:
                    parent.sync()
            except FileExistsError:
                pass
            except OSError as error:
                raise BackupFolderFailed(_cause(error)) from None
            try:
                with _Folder.open(folder) as root:
                    try:
                        if refused := _marker(root):
                            raise BackupFolderFailed(f"the folder can't be used: {refused}")
                    except FileNotFoundError:
                        self._replace(root, MARKER, json.dumps({"format": BACKUP_FORMAT}).encode())
                    for name, _ in list(_regular(root)):
                        if MARKER_PART.fullmatch(name):
                            root.unlink(name)
            except (_Link, NotADirectoryError):
                raise BackupFolderFailed(_AWAY) from None
            except OSError as error:
                raise BackupFolderFailed(_cause(error)) from None

    def _replace(
        self,
        folder: _Folder,
        name: str,
        raw: bytes,
        stop: Callable[[], bool] = lambda: False,
        ready: Callable[[], None] = lambda: None,
    ) -> None:
        """Write `raw` under a temporary name, asking `stop` before each chunk, then take the
        place of `name`, unless `ready`, asked once the bytes are on the disk, raises."""
        part = _part(name)
        try:
            with folder.writer(part) as out:
                for start in range(0, len(raw), _CHUNK):
                    if stop():
                        raise BackupStopped
                    out.write(raw[start : start + _CHUNK])
                _flush(out)
            ready()
            folder.replace(part, name)
            folder.sync()
        finally:
            with contextlib.suppress(OSError):
                folder.unlink(part)

    def courses(self, folder: Path) -> list[Found]:
        try:
            with _Folder.open(folder) as root:
                try:
                    refused = _marker(root)
                except FileNotFoundError:
                    raise NotABackup(f"{folder} is not a Groundly backup") from None
                if refused is not None:
                    raise NotABackup(f"{folder} can't be read as a backup: {refused}")
                found = []
                for name in sorted(root.names()):
                    if name.startswith(".") or (entry := root.lookup(name)) is None:
                        continue
                    # Replies are JSON: a name that isn't UTF-8 is listed with escapes.
                    shown = name.encode("utf-8", "backslashreplace").decode()
                    if _is_link(entry):
                        found.append(Found(shown, link=True, listed=False))
                    elif stat.S_ISDIR(entry.st_mode):
                        try:
                            with root.child(name) as course:
                                listed = course.lookup("bundle.json") is not None
                        except OSError:
                            # A course may hold one: its cause is `held`'s to name. Another
                            # folder, such as a drive's recycle bin, is not the backup's.
                            listed = SubjectName.valid(name)
                        found.append(Found(shown, link=False, listed=listed))
                return found
        except (_Link, NotADirectoryError):
            raise NotABackup(f"{folder} is not a Groundly backup") from None
        except OSError as error:
            raise BackupFolderFailed(_cause(error)) from None

    def held(self, folder: Path, subject: str) -> Held:
        raw = digest = listed = cause = None
        names: dict[str, int] = {}
        temporary: list[str] = []
        with _course_of(folder, subject) as (_, course):
            if course is not None:
                raw, digest = _list_of(course, subject)
                temporary += (n for n, _ in _regular(course) if LIST_PART.fullmatch(n))
                with _inside(course, "files", subject, make=False) as files:
                    for name, size in _regular(files) if files else ():
                        if STORED_NAME.fullmatch(name):
                            names[name] = size
                        elif FILE_PART.fullmatch(name):
                            temporary.append(name)
        if raw is not None:
            try:
                listed = read_list(raw)
            except InvalidBundle as error:
                cause = str(error)
        elif digest is not None:
            cause = f"bundle.json is over {MAX_MANIFEST_BYTES // 2**20} MiB"
        return Held(raw, digest, listed, cause, names, tuple(temporary))

    def store(
        self,
        folder: Path,
        subject: str,
        sha256: str,
        size: int,
        source: Callable[[], BinaryIO],
        stop: Callable[[], bool],
        wrote: Callable[[int], None],
    ) -> Stored:
        if not STORED_NAME.fullmatch(sha256):
            raise ValueError("not a file's sha256")
        with _course_of(folder, subject, make=True) as (_, course):
            assert course is not None
            with _inside(course, "files", subject, make=True) as files:
                assert files is not None
                try:
                    opened = source()
                except SourceGone:
                    return "gone"
                except OSError:
                    return "unreadable"
                part = _part(sha256)
                try:
                    digest, read = hashlib.sha256(), 0
                    with opened, files.writer(part) as out:
                        while True:
                            if stop():
                                raise BackupStopped
                            try:
                                # One byte past the size is enough to know a file grew.
                                chunk = opened.read(min(_CHUNK, size + 1 - read))
                            except OSError:
                                return "unreadable"
                            if not chunk:
                                break
                            digest.update(chunk)
                            read += len(chunk)
                            if read > size:
                                break
                            out.write(chunk)
                            wrote(read)
                        if (read, digest.hexdigest()) != (size, sha256):
                            return "changed"
                        _flush(out)
                    files.replace(part, sha256)
                    files.sync()
                    return "stored"
                finally:
                    with contextlib.suppress(OSError):
                        files.unlink(part)

    def open_source(self, root: Path, relative_path: str) -> BinaryIO:
        *folders, name = parts = relative_path.split("/")
        if any(p in ("", ".", "..") or "\0" in p for p in parts):
            raise SourceGone("no file is there")
        try:
            # The source's own path may go through a link; nothing below it may.
            with contextlib.ExitStack() as opened:
                folder = opened.enter_context(_Folder.open(root.resolve()))
                for part in folders:
                    folder = opened.enter_context(folder.child(part))
                return _open_to_read(folder, name)
        except (SourceGone, SourceUnreadable):
            raise
        except (FileNotFoundError, NotADirectoryError, _Link):
            raise SourceGone("no file is there") from None
        except OSError as error:
            kind = errno.errorcode.get(error.errno or 0, "an I/O error")
            raise SourceUnreadable(kind) from None

    def replace_list(
        self,
        folder: Path,
        subject: str,
        raw: bytes,
        allowed: Collection[str],
        stop: Callable[[], bool],
    ) -> None:
        with _course_of(folder, subject, make=True) as (root, course):
            assert course is not None

            def ready() -> None:
                # Nothing else may come between the comparison and the rename.
                if stop():
                    raise BackupStopped
                _require_marker(root)
                _, digest = _list_of(course, subject)
                if digest is not None and digest not in allowed:
                    raise OtherList(f"{subject} in the backup folder has another list")

            self._replace(course, "bundle.json", raw, stop, ready)

    def delete(
        self,
        folder: Path,
        subject: str,
        names: Collection[str],
        listed: str | None,
        stop: Callable[[], bool],
    ) -> None:
        for name in names:
            if not any(p.fullmatch(name) for p in (STORED_NAME, FILE_PART, LIST_PART)):
                raise ValueError(f"no backup makes the name {quoted(name)}")

        def remove(where: _Folder, name: str) -> None:
            if stop():
                raise BackupStopped
            found = where.lookup(name)
            if found is not None and stat.S_ISREG(found.st_mode) and not _is_link(found):
                where.unlink(name)

        with _course_of(folder, subject) as (_, course):
            if course is None or _list_of(course, subject)[1] != listed:
                raise OtherList(f"{subject} in the backup folder has another list")
            with _inside(course, "files", subject, make=False) as files:
                for name in names:
                    if LIST_PART.fullmatch(name):
                        remove(course, name)
                    elif files is not None:
                        remove(files, name)
                if files is not None:
                    files.sync()
            course.sync()

    def open_file(self, folder: Path, subject: str, sha256: str) -> BinaryIO:
        if not STORED_NAME.fullmatch(sha256):
            raise ValueError("not a file's sha256")
        with _course_of(folder, subject) as (_, course):
            if course is not None:
                with _inside(course, "files", subject, make=False) as files:
                    if files is not None:
                        return _open_to_read(files, sha256)
        raise SourceGone("no file is there")


class FolderBundles:
    """A course's folder in a backup, at `<backup>/<subject>`, read as a bundle is."""

    def __init__(self, folders: BackupFolders) -> None:
        self._folders = folders

    def manifest(self, path: Path, digest: str) -> BackupList:
        held = self._folders.held(path.parent, path.name)
        if held.digest != digest:
            raise BackupChanged(path.name)
        return readable_list(held, path.name)

    def extract(
        self,
        path: Path,
        manifest: BackupList,
        data: Path,
        materials: Path,
        stop: Callable[[], bool],
        progress: Callable[[int, int], None],
    ) -> None:
        expected = expected_entries(manifest)
        where = {name: (data, name) for name in expected}
        where |= {
            material_entry(f): (materials, f"{f.source}/{f.relative_path}") for f in manifest.files
        }
        # Per file written, so one stored file listed many times counts each time.
        total = sum(size for _, size in expected.values())
        data.mkdir(parents=True, exist_ok=True)
        if total + SPARE_BYTES > shutil.disk_usage(data).free:
            raise InvalidBundle("there is not enough free space for what the backup holds")
        # Sizes first: nothing of a file that is cut short is read.
        names = self._folders.held(path.parent, path.name).names
        whole = [(name, f) for name, f in expected.items() if names.get(f[0]) == f[1]]
        bad, done = len(expected) - len(whole), 0
        progress(done, total)
        for name, (sha256, size) in whole:
            if stop():
                return
            base, relative = where[name]
            before = done
            if not self._take(
                path,
                sha256,
                size,
                base,
                relative,
                stop,
                lambda read, before=before: progress(before + read, total),
            ):
                bad += 1
            done += size
        if bad and not stop():
            said = "1 file of this backup is" if bad == 1 else f"{bad} files of this backup are"
            raise InvalidBundle(
                f"{said} missing or incomplete — wait until the drive has synced, then try again"
            )

    def _take(
        self,
        path: Path,
        sha256: str,
        size: int,
        base: Path,
        name: str,
        stop: Callable[[], bool],
        written: Callable[[int], None],
    ) -> bool:
        """Copy one stored file to `name` below `base`. False, leaving nothing, if the backup
        doesn't give exactly it. A failure to write raises."""
        try:
            source = self._folders.open_file(path.parent, path.name, sha256)
        except (SourceGone, SourceUnreadable):
            return False
        with source:
            target, out = _new_file(base, name)
            saved = False
            try:
                digest, read = hashlib.sha256(), 0
                with out:
                    while not stop():
                        try:
                            # One byte past the size is enough to know a file is larger.
                            chunk = source.read(min(_CHUNK, size + 1 - read))
                        except OSError:
                            return False
                        if not chunk:
                            break
                        digest.update(chunk)
                        read += len(chunk)
                        if read > size:
                            break
                        out.write(chunk)
                        written(read)
                saved = (read, digest.hexdigest()) == (size, sha256)
                return saved
            finally:
                if not saved:
                    target.unlink(missing_ok=True)
