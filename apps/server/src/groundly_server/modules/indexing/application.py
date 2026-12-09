"""IndexMaterials: send a file or folder's files to the RAG service and record each outcome."""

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


def _files(root: Path) -> list[tuple[Path, str]]:
    """(path, relative POSIX path) for a file, or for every regular, non-hidden file below a
    folder, sorted. Hidden folders are not entered and symlinks are not followed."""
    if root.is_file():
        return [(root, root.name)]
    if not root.is_dir():
        raise FileNotFoundError(f"no such file or folder: {root}")
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            path = Path(dirpath) / name
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            found.append((path, path.relative_to(root).as_posix()))
    return sorted(found, key=lambda f: f[1])


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class IndexMaterialsHandler:
    def __init__(self, store: SubjectStore, rag: RagIndexer) -> None:
        self._store = store
        self._rag = rag

    async def handle(self, cmd: IndexMaterials) -> IndexResult:
        subject = SubjectName.parse(cmd.subject)
        files = _files(Path(cmd.path))
        digests = {rel: _sha256(path) for path, rel in files}
        response = await self._rag.index(
            RagIndexRequest(
                subject=subject,
                files=[RagFile(path=str(path), relative_path=rel) for path, rel in files],
            )
        )
        now = datetime.now(UTC).isoformat()
        await self._store.save_materials(
            subject,
            [
                Material(
                    o.relative_path,
                    digests[o.relative_path],
                    o.status,
                    o.pages,
                    o.chunks,
                    o.error,
                    now,
                )
                for o in response.files
            ],
        )
        return IndexResult(
            subject=subject,
            files=[FileOutcome(**o.model_dump()) for o in response.files],
        )
