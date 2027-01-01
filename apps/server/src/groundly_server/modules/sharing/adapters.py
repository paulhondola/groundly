"""The zip a bundle is. One being read comes from a stranger: nothing is written before the
whole directory matches the manifest, and every file is made where the manifest's checked names
say, never where the zip says."""

import contextlib
import errno
import hashlib
import os
import shutil
import stat
import struct
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path, PurePath
from typing import BinaryIO

from groundly_server.modules.sharing.domain import (
    BACKUP_MESSAGE,
    MARKER,
    MAX_DIRECTORY_BYTES,
    MAX_ENTRIES,
    MAX_MANIFEST_BYTES,
    SPARE_BYTES,
    BundleFile,
    BundleManifest,
    BundleNotFound,
    InvalidBundle,
    expected_entries,
    manifest_bytes,
    material_entry,
    quoted,
    read_manifest,
)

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
