"""Subject registry on plain files: manifest.json and sources.toml per subject folder."""

import json
import os
import shutil
import tempfile
import tomllib
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from groundly_server.modules.subjects.domain import (
    InvalidSourceName,
    Manifest,
    Source,
    SourceName,
    SourcesFileInvalid,
)

_KEYS = {"name", "mode", "path"}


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

    def manifest(self, subject: str) -> Manifest | None:
        path = self._folder(subject) / "manifest.json"
        if not path.is_file():
            return None
        try:
            return Manifest(**json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError) as error:  # bad JSON or UTF-8, a non-object, wrong keys
            raise SourcesFileInvalid(path, "manifest", str(error)) from error

    def write_manifest(self, manifest: Manifest) -> None:
        folder = self._folder(manifest.name)
        folder.mkdir(parents=True, exist_ok=True)
        _atomic_write(folder / "manifest.json", json.dumps(asdict(manifest), ensure_ascii=False))

    def manifests(self) -> list[Manifest | SourcesFileInvalid]:
        found: list[Manifest | SourcesFileInvalid] = []
        for folder in sorted(self._root.glob("*")) if self._root.is_dir() else []:
            if not (folder / "manifest.json").is_file():
                continue
            try:
                manifest = self.manifest(folder.name)
                self.sources(folder.name)
            except SourcesFileInvalid as error:
                found.append(error)
            except (ValueError, TypeError, InvalidSourceName) as error:
                found.append(SourcesFileInvalid(folder / "manifest.json", "manifest", str(error)))
            else:
                if manifest is not None:
                    found.append(manifest)
        return found

    def sources(self, subject: str) -> list[Source]:
        path = self._folder(subject) / "sources.toml"
        if not path.is_file():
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
                    os.rename(old, target)
                raise
        finally:
            shutil.rmtree(staged, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)

    def leftover(self, subject: str) -> Path | None:
        folder = self._folder(subject)
        return folder if folder.is_dir() and not (folder / "manifest.json").is_file() else None

    def remove(self, subject: str) -> None:
        folder = self._folder(subject)
        if folder.is_symlink():
            folder.unlink()  # drop the link itself, never what it points to
        elif folder.exists():
            shutil.rmtree(folder)
