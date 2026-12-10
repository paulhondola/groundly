"""IndexMaterials: send a file or folder's files to the RAG service and record each outcome."""

import asyncio
import hashlib
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.api import FileOutcome, IndexResult
from groundly_contracts.rag import RagFile, RagIndexRequest
from mediary.cqrs import Command, command

from groundly_server.modules.indexing.ports import RagIndexer
from groundly_server.modules.subjects import Material, SubjectName, SubjectStore


@command
@dataclass(frozen=True)
class IndexMaterials(Command[IndexResult]):
    subject: str
    path: str


# Tooling and build output that is never course material, as v1 skipped it.
IGNORED_DIRS = frozenset({"node_modules", "venv", "dist", "build", "__pycache__", "target"})


def _files(root: Path) -> list[tuple[Path, str]]:
    """(path, relative POSIX path) for a file, or for every regular, non-hidden file below a
    folder, sorted. Hidden and IGNORED_DIRS folders are not entered and symlinks are not
    followed."""
    if root.is_file():
        return [(root, root.name)]
    if not root.is_dir():
        raise FileNotFoundError(f"no such file or folder: {root}")
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in IGNORED_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            found.append((path, path.relative_to(root).as_posix()))
    return sorted(found, key=lambda f: f[1])


def _sha256(path: Path) -> str | OSError:
    """The file's digest, or the error that kept it from being read."""
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError as exc:
        return exc


def _failed(relative_path: str, error: str) -> FileOutcome:
    return FileOutcome(
        relative_path=relative_path, status="failed", pages=None, chunks=0, error=error
    )


class IndexMaterialsHandler:
    def __init__(self, store: SubjectStore, rag: RagIndexer) -> None:
        self._store = store
        self._rag = rag

    async def handle(self, cmd: IndexMaterials) -> IndexResult:
        subject = SubjectName.parse(cmd.subject)
        # Walking and hashing a course folder can take minutes: never on the event loop.
        files = await asyncio.to_thread(_files, Path(cmd.path))
        known = await self._store.sources(subject)
        refused: list[FileOutcome] = []
        accepted: list[tuple[Path, str]] = []
        for path, rel in files:
            other = known.get(rel)
            if other is not None and other != str(path):
                refused.append(
                    _failed(
                        rel,
                        f"name taken — {rel} is already indexed from {other}; "
                        "index their common parent folder instead",
                    )
                )
            else:
                accepted.append((path, rel))
        digests = await asyncio.to_thread(lambda: {rel: _sha256(p) for p, rel in accepted})
        for rel, digest in digests.items():
            if isinstance(digest, OSError):
                refused.append(_failed(rel, f"cannot read: {digest.strerror or digest}"))
        sent = [(p, rel) for p, rel in accepted if isinstance(digests[rel], str)]
        response = await self._rag.index(
            RagIndexRequest(
                subject=subject,
                files=[RagFile(path=str(path), relative_path=rel) for path, rel in sent],
            )
        )
        sources = {rel: str(path) for path, rel in sent}
        now = datetime.now(UTC).isoformat()
        await self._store.save_materials(
            subject,
            [
                Material(
                    o.relative_path,
                    str(digests[o.relative_path]),
                    o.status,
                    o.pages,
                    o.chunks,
                    o.error,
                    now,
                    sources[o.relative_path],
                )
                for o in response.files
            ],
        )
        outcomes = [FileOutcome(**o.model_dump()) for o in response.files] + refused
        return IndexResult(subject=subject, files=sorted(outcomes, key=lambda o: o.relative_path))
