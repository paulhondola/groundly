"""Subject registry on plain files: manifest.json and sources.toml per subject folder."""

import errno
import json
import logging
import os
import shutil
import stat
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from groundly_server.infra.subject_db import marker_at
from groundly_server.modules.subjects.application import REGISTRY_WRITE
from groundly_server.modules.subjects.domain import (
    Imported,
    InvalidSourceName,
    LeftoverSubjectData,
    Manifest,
    ReplacedCopySetAside,
    ReplacedSubjectSetAside,
    Source,
    SourceName,
    SourcesFileInvalid,
    SubjectExists,
    SubjectName,
    Unreadable,
    own_spelling,
)

logger = logging.getLogger(__name__)
_KEYS = {"name", "mode", "path"}
_PAYLOADS = ("course", "copy")


@dataclass(frozen=True)
class _Owner:
    """Whose a set-aside folder is, as its owner.json records it."""

    subject: str
    marker: str
    source: str | None  # set for a source's copy, None for a whole course
    at: str  # UTC ISO time with microseconds, so text order is time order


def _exists(path: Path) -> bool:
    """Raises when the path cannot be reached. `Path.is_file()` would call that absent from
    Python 3.14 on."""
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _is_folder(named: Path, folder: Path) -> bool:
    try:
        return os.path.samefile(named, folder)
    except FileNotFoundError:
        return False


def _delete(path: Path) -> None:
    """Delete a folder or a file; a link is dropped, never followed. Nothing there is fine."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _log(what: str, error: Exception) -> None:
    # The type only: the text of a file system error names paths.
    logger.warning("%s failed: %s", what, type(error).__name__)


def _replace_finished(manifest: Manifest | None) -> bool:
    """Whether the subject now at a name proves that what was set aside under it was replaced.
    Only an import's subject does: one made by indexing does not."""
    return manifest is not None and manifest.imported is not None


def _payload(owner: _Owner) -> str:
    return "course" if owner.source is None else "copy"


def _read_owner(aside: Path) -> _Owner:
    """owner.json is input from disk: anything but the expected strings raises."""
    path = aside / "owner.json"
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError("not a file")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("not an object")
    subject, marker, at = data.get("subject"), data.get("marker"), data.get("at")
    source = data.get("source", "")
    if not (
        isinstance(subject, str)
        and isinstance(marker, str)
        and isinstance(at, str)
        and isinstance(source, str)
    ):
        raise TypeError("not a string")
    source = SourceName.parse(source) if "source" in data else None
    return _Owner(SubjectName.parse(subject), marker, source, at)


def _drop_set_aside(aside: Path) -> None:
    """Delete a set-aside folder whose payload has left it."""
    try:
        shutil.rmtree(aside)
    except OSError as error:
        _log("deleting a set-aside folder", error)


def _clear_without_payload(aside: Path) -> None:
    """Delete a set-aside folder that surely holds nothing: a cut came before its payload. A
    link, as the folder or as the payload, is dropped and never followed. One that cannot be
    listed stays."""
    if aside.is_symlink() or not stat.S_ISDIR(os.lstat(aside).st_mode):
        aside.unlink()
        return
    held = False
    for name in set(os.listdir(aside)).intersection(_PAYLOADS):
        if (aside / name).is_symlink():
            (aside / name).unlink()
        else:
            held = True
    if not held:
        _drop_set_aside(aside)


def _clear_unclaimed(folder: Path) -> None:
    """Remove a folder without a manifest, such as a reader makes between two renames."""
    if not (folder / "manifest.json").is_file():
        _delete(folder)


def _manifest_temp(entry: os.DirEntry) -> bool:
    """A file a cut `_atomic_write` of the manifest left."""
    name = entry.name
    return (
        entry.is_file(follow_symlinks=False)
        and name.startswith("manifest.json")
        and name.endswith(".tmp")
    )


def _entries(folder: Path) -> list[Path]:
    """The folder's entries. A link in its place is removed, not followed."""
    try:
        if folder.is_symlink():
            folder.unlink()
        return sorted(folder.iterdir()) if folder.is_dir() else []
    except OSError as error:
        _log("reading transfers", error)
        return []


def _atomic_write(path: Path, text: str) -> None:
    """A temp file of its own in the same folder, then a rename: concurrent writers never share
    a temp file, and readers see the old file or the new one."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _quote(value: str) -> str:
    # ASCII JSON strings are valid TOML basic strings: every control character (U+007F
    # included) and every non-ASCII one is written as a \uXXXX escape.
    return json.dumps(value, ensure_ascii=True)


class FileRegistry:
    def __init__(self, home: Path) -> None:
        self.home = home
        self._root = home / "subjects"

    def _folder(self, subject: str) -> Path:
        return self._root / SourceName.parse(subject)

    def _retire(self, path: Path) -> None:
        """Delete what may never be restored. It is first moved to a name in transfers/ that
        recover() only deletes, and whose length depends on no subject or source name. A failed
        move raises. A failed delete is logged and left to the next start."""
        done = self.home / "transfers" / f"done-{uuid4().hex}"
        os.rename(path, done)
        try:
            _delete(done)
        except OSError as error:
            _log("deleting a set-aside folder", error)

    def _discard(self, old: Path) -> None:
        """`_retire` where a failed move is only logged and left to recover()."""
        try:
            self._retire(old)
        except OSError as error:
            _log("setting aside a replaced folder", error)

    def manifest(self, subject: str) -> Manifest | None:
        path = self._folder(subject) / "manifest.json"
        if not _exists(path):
            return None
        try:
            manifest = Manifest(**json.loads(path.read_text(encoding="utf-8")))
            if manifest.imported is not None:
                manifest.imported = Imported(**manifest.imported)  # pyrefly: ignore
            return manifest
        except (ValueError, TypeError) as error:  # bad JSON or UTF-8, a non-object, wrong keys
            raise SourcesFileInvalid(path, "manifest", str(error)) from error

    def other_case(self, subject: str) -> str | None:
        """The subject that differs from this name only in case, when none has exactly it: a
        disk that tells case apart would otherwise hold both."""
        names = [p.parent.name for p in self._root.glob("*/manifest.json")]
        if subject in names:
            return None
        return next((n for n in names if n.casefold() == subject.casefold()), None)

    def write_manifest(self, manifest: Manifest) -> None:
        folder = self._folder(manifest.name)
        folder.mkdir(parents=True, exist_ok=True)
        optional = ("imported", "replaced")
        data = {k: v for k, v in asdict(manifest).items() if k not in optional or v is not None}
        _atomic_write(folder / "manifest.json", json.dumps(data, ensure_ascii=False))

    def manifests(self) -> list[Manifest | SourcesFileInvalid | Unreadable]:
        found: list[Manifest | SourcesFileInvalid | Unreadable] = []
        for folder in sorted(self._root.glob("*")) if self._root.is_dir() else []:
            if not self.present(folder.name):
                continue
            path = folder / "manifest.json"
            try:
                manifest = self.manifest(folder.name)
                self.sources(folder.name)
                if manifest is None:  # removed since it was listed
                    continue
                name = manifest.name
                if name != own_spelling(folder.name, name) or not _is_folder(
                    self._root / name, folder
                ):
                    fault = f"{name!r} is not the name of this folder"
                    found.append(SourcesFileInvalid(path, "name", fault))
                    continue
            except SourcesFileInvalid as error:
                found.append(error)
            except InvalidSourceName as error:  # the folder's name is outside the charset
                found.append(SourcesFileInvalid(path, "manifest", str(error)))
            except Exception as error:  # noqa: BLE001 - one course never hides the others
                found.append(Unreadable(folder.name, error))
            else:
                found.append(manifest)
        return found

    def present(self, subject: str) -> bool:
        try:
            return _exists(self._root / subject / "manifest.json")
        except OSError:
            return True

    def sources(self, subject: str) -> list[Source]:
        path = self._folder(subject) / "sources.toml"
        if not _exists(path):
            return []
        try:
            entries = tomllib.loads(path.read_text(encoding="utf-8")).get("sources", [])
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise SourcesFileInvalid(path, "file", str(error)) from error
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise SourcesFileInvalid(path, "file", "sources must be an array of [[sources]] tables")
        sources: list[Source] = []
        for index, entry in enumerate(entries, 1):
            label = f"source {entry.get('name', f'#{index}')}"
            if unknown := sorted(set(entry) - _KEYS):
                raise SourcesFileInvalid(path, label, f"unknown key {unknown[0]!r}")
            # A copied source's folder is derived, never stored.
            required = {"name", "mode"} if entry.get("mode") == "copied" else _KEYS
            if missing := sorted(required - set(entry)):
                raise SourcesFileInvalid(path, label, f"missing key {missing[0]!r}")
            if bad := next((k for k in sorted(entry) if not isinstance(entry[k], str)), None):
                raise SourcesFileInvalid(path, label, f"{bad} must be a string")
            try:
                name = SourceName.parse(entry["name"])
            except InvalidSourceName as error:
                raise SourcesFileInvalid(path, label, str(error)) from error
            mode = entry["mode"]
            if mode not in ("linked", "copied"):
                raise SourcesFileInvalid(path, label, f"mode {mode!r} is not 'linked' or 'copied'")
            if mode == "copied":
                if "path" in entry:
                    raise SourcesFileInvalid(path, label, "a copied source has no path")
                folder = self.copy_path(subject, name)
            else:
                folder = Path(entry["path"])
                if not folder.is_absolute():
                    raise SourcesFileInvalid(path, label, f"path {entry['path']!r} is not absolute")
            if any(s.name == name for s in sources):
                raise SourcesFileInvalid(path, label, "name appears twice")
            for other in sources:
                if mode == other.mode == "linked" and (
                    folder.is_relative_to(other.path) or other.path.is_relative_to(folder)
                ):
                    raise SourcesFileInvalid(path, label, f"nests with source {other.name}")
            sources.append(Source(name, folder, mode))
        return sources

    def write_sources(self, subject: str, sources: list[Source]) -> None:
        folder = self._folder(subject)
        folder.mkdir(parents=True, exist_ok=True)
        text = "".join(
            f"[[sources]]\nname = {_quote(s.name)}\nmode = {_quote(s.mode)}\n"
            + (f"path = {_quote(str(s.path))}\n" if s.mode == "linked" else "")
            + "\n"
            for s in sources
        )
        _atomic_write(folder / "sources.toml", text)

    def copy_path(self, subject: str, source: str) -> Path:
        # Resolved up to the subject's folder only: confined reads refuse a link from here on.
        return self._folder(subject).resolve() / "materials" / SourceName.parse(source)

    def transfer(self, prefix: str) -> Path:
        folder = self.home / "transfers" / f"{prefix}-{uuid4().hex}"
        folder.mkdir(parents=True, mode=0o700)
        return folder

    def place_copy(self, subject: str, source: str, staged: Path) -> None:
        target = self.copy_path(subject, source)
        replaced = self.home / "transfers" / "replaced-copies" / SourceName.parse(subject)
        old = replaced / target.name
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            replaced.mkdir(parents=True, exist_ok=True)
            if target.exists():
                if old.exists():  # stale: the copy it stood in for is there
                    shutil.rmtree(old)
                os.rename(target, old)
            try:
                os.rename(staged, target)
            except OSError:
                if old.exists() and not target.exists():
                    try:
                        os.rename(old, target)
                    except OSError as error:
                        _log("putting a replaced copy back", error)
                        raise ReplacedCopySetAside(subject, source, error) from error
                raise
        finally:
            shutil.rmtree(staged, ignore_errors=True)
        if old.exists():
            self._discard(old)

    def leftover(self, subject: str) -> Path | None:
        folder = self._folder(subject)
        return folder if folder.is_dir() and not (folder / "manifest.json").is_file() else None

    def remove(self, subject: str) -> None:
        folder = self._folder(subject)
        # Set-asides first, or the next start would bring the removed subject back.
        self._clear_set_aside(subject)
        if folder.is_symlink():
            folder.unlink()  # drop the link itself, never what it points to
        elif folder.exists():
            # One rename takes the whole course out of every list and frees its name. A delete
            # cut off after it leaves only what recover() deletes.
            removed = self.transfer("removed")
            try:
                os.rename(folder, removed / folder.name)
            except OSError as error:
                if error.errno != errno.EXDEV:
                    raise
                removed.rmdir()
                shutil.rmtree(folder)  # subjects/ is on another disk: no rename can cross it
            else:
                shutil.rmtree(removed)

    def _clear_set_aside(self, subject: str) -> None:
        """Delete what a finished replace of this subject set aside. An unfinished one's subject
        is the only copy: it stays, with the source copies set aside for it, and so does a
        `.kept-` folder. A manifest that cannot be read proves nothing, so nothing goes. What
        cannot be deleted whole is never restored."""
        try:
            manifest = self.manifest(subject)
        except (SourcesFileInvalid, OSError):
            return
        name = own_spelling(subject, manifest and manifest.name)
        transfers = self.home / "transfers"
        unfinished = False
        for old in _entries(transfers / "replaced"):
            if old.name != name:
                continue
            if _replace_finished(manifest):
                self._retire(old)
            else:
                unfinished = True
        copies = transfers / "replaced-copies" / name
        if not unfinished and os.path.lexists(copies):
            self._retire(copies)

    def _markers(self, folder: Path, manifest: Manifest) -> set[str]:
        """Every time that names this course: a course without a readable database has only its
        manifest's, and keeps matching once a database appears."""
        found = (str(manifest.created_at), marker_at(folder))
        return {marker for marker in found if marker is not None}

    def _marker(self, folder: Path, manifest: Manifest) -> str:
        return marker_at(folder) or str(manifest.created_at)

    def _put_aside(self, path: Path, owner: _Owner) -> Path:
        """Move `path` into a set-aside folder of its own, whose owner is written first: a cut
        leaves an owner without a payload, never a payload without an owner."""
        aside = self.transfer("set-aside")
        data = {k: v for k, v in asdict(owner).items() if v is not None}
        try:
            _atomic_write(aside / "owner.json", json.dumps(data))
            os.rename(path, aside / _payload(owner))
        except OSError:
            shutil.rmtree(aside, ignore_errors=True)
            raise
        return aside

    def _owned(self) -> list[tuple[Path, _Owner]]:
        """Each set-aside folder with a readable owner and its payload, the newest first."""
        owned = []
        for aside in _entries(self.home / "transfers"):
            if not aside.name.startswith("set-aside-") or aside.is_symlink():
                continue
            try:
                owner = _read_owner(aside)
                if not stat.S_ISLNK(os.lstat(aside / _payload(owner)).st_mode):
                    owned.append((aside, owner))
            except Exception as error:  # noqa: BLE001 - one folder never hides the others
                _log("reading a set-aside folder", error)
        return sorted(owned, key=lambda pair: pair[1].at, reverse=True)

    def _discard_replaced(self, manifest: Manifest, subject: str) -> None:
        """Delete the set-aside course that the one at the name records as replaced: that
        replace had finished."""
        for aside, owner in self._owned():
            if (
                owner.source is None
                and owner.subject == subject
                and owner.marker == manifest.replaced
            ):
                self._discard(aside)

    def at(self, home: Path) -> "FileRegistry":
        return FileRegistry(home)

    def place(self, staged_home: Path, subject: str, replace: bool) -> None:
        target = self._folder(subject)
        staged = self.at(staged_home)._folder(subject)
        replaced = self.home / "transfers" / "replaced"
        old = replaced / target.name
        with REGISTRY_WRITE:
            if (leftover := self.leftover(subject)) is not None:
                raise LeftoverSubjectData(leftover)
            if (other := self.other_case(subject)) is not None:
                raise SubjectExists(other, subject)
            exists = (target / "manifest.json").is_file()
            held = self.manifest(subject) if exists else None
            if held is not None:
                name = own_spelling(subject, held.name)
                if not replace or name != subject:
                    raise SubjectExists(name, subject)
                self._discard_replaced(held, subject)
            target.parent.mkdir(parents=True, exist_ok=True)
            # A subject an earlier failure left here is the student's only copy of it: it is
            # kept under a name recover() never deletes.
            kept = replaced / f"{target.name}.kept-{uuid4().hex}" if old.exists() else None
            if kept is not None:
                os.rename(old, kept)
            aside = None
            try:
                if held is not None:
                    marker = self._marker(target, held)
                    twin = self.at(staged_home)
                    placed = twin.manifest(subject)
                    assert placed is not None  # the staged home was staged with one
                    placed.replaced = marker
                    twin.write_manifest(placed)
                    at = datetime.now(UTC).isoformat(timespec="microseconds")
                    aside = self._put_aside(target, _Owner(subject, marker, None, at))
                try:
                    if aside is not None:
                        _clear_unclaimed(target)
                    os.rename(staged, target)
                except OSError:
                    if aside is not None:
                        try:
                            _clear_unclaimed(target)
                            os.rename(aside / "course", target)
                        except OSError as error:
                            _log("putting a replaced subject back", error)
                            raise ReplacedSubjectSetAside(subject, error) from error
                        _drop_set_aside(aside)
                    raise
            except OSError:
                if kept is not None and not old.exists():
                    os.rename(kept, old)
                raise
        if aside is not None:
            self._discard(aside)
        # Copies the old subject had set aside belong to it.
        copies = self.home / "transfers" / "replaced-copies" / target.name
        if os.path.lexists(copies):
            self._discard(copies)

    def recover(self) -> None:
        transfers = self.home / "transfers"
        replaced, copies = transfers / "replaced", transfers / "replaced-copies"
        entries = []
        for entry in _entries(transfers):
            if not entry.name.startswith("set-aside-"):
                entries.append(entry)
                continue
            try:
                _clear_without_payload(entry)
            except OSError as error:
                _log("clearing a set-aside folder", error)
        # Subjects first: a copy belongs to a subject that may be about to come back.
        for aside, owner in self._owned():
            if owner.source is None:
                try:
                    self._recover_owned(aside, owner)
                except Exception as error:  # noqa: BLE001 - one entry never stops the start
                    _log("restoring a set-aside subject", error)
        for old in _entries(replaced):
            try:
                self._recover_subject(old)
            except Exception as error:  # noqa: BLE001 - one entry never stops the start
                _log("restoring a replaced subject", error)
        for folder in _entries(copies):
            if not folder.is_dir():
                entries.append(folder)
                continue
            for old in _entries(folder):
                try:
                    self._recover_copy(folder.name, old)
                except Exception as error:  # noqa: BLE001
                    _log("restoring a replaced copy", error)
        for entry in entries:
            if entry not in (replaced, copies):
                try:
                    _delete(entry)
                except OSError as error:
                    _log("clearing transfers", error)
        self._clear_unregistered()

    def _clear_unregistered(self) -> None:
        """Remove each course folder that a cut left before its manifest was in place: an empty
        one, or one with only the manifest's temp files. A folder with anything else stays, and
        a link or a junction is never looked through."""
        try:
            folders = list(os.scandir(self._root))
        except FileNotFoundError:
            return
        except OSError as error:
            _log("reading subjects", error)
            return
        for folder in folders:
            try:
                st = os.lstat(folder.path)
                if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_reparse_tag", 0):
                    continue
                inside = list(os.scandir(folder.path))
                if all(map(_manifest_temp, inside)):
                    for entry in inside:
                        os.unlink(entry.path)
                    os.rmdir(folder.path)
            except OSError as error:
                _log("clearing an unregistered subject", error)

    def _recover_owned(self, aside: Path, owner: _Owner) -> None:
        """Put a set-aside course back when its name is free, delete it when the course there
        replaced it, and otherwise keep it."""
        subject = owner.subject
        if not self.present(subject) and self.other_case(subject) is None:
            target = self._folder(subject)
            _clear_unclaimed(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(aside / "course", target)
            _drop_set_aside(aside)
            return
        manifest = self.manifest(subject)
        if (
            manifest is not None
            and manifest.replaced == owner.marker
            and own_spelling(subject, manifest.name) == subject
        ):
            self._discard(aside)

    def _recover_subject(self, old: Path) -> None:
        if old.is_symlink():
            _delete(old)
            return
        name, kept, _ = old.name.partition(".kept-")
        target = self._folder(name)
        if not (target / "manifest.json").is_file():
            _delete(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old, target)
        # A kept subject is older than the replace that finished and is never deleted.
        elif not kept and _replace_finished(self.manifest(name)):
            self._discard(old)

    def _recover_copy(self, subject: str, old: Path) -> None:
        if old.is_symlink():
            _delete(old)
            return
        target = self.copy_path(subject, old.name)
        if (self._folder(subject) / "manifest.json").is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old, target)
        else:
            self._discard(old)
