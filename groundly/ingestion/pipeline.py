"""The index pipeline (UC-01): hash-skip idempotent, per-file transactions, the run
continues past failures. Ingestion writes the stores; it never serves queries."""

import fnmatch
import hashlib
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np

from groundly.core.bundle import safe_file_name
from groundly.core.config import load_settings
from groundly.core.manifest import (
    DEFAULT_READER,
    EMBEDDING_DIM,
    Chunking,
    CompatibilityStage,
    Embedding,
    Manifest,
    Ocr,
    index_compatibility,
    resolve_ocr_lang,
    sync_counts,
    validate_ocr_lang,
)
from groundly.core.store import SubjectStore
from groundly.core.subject import Subject
from groundly.ingestion.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly.ingestion.formats import skip_reason
from groundly.ingestion.results import FileResult, OnEvent, Status
from groundly.llm.embeddings import (
    ModelOutputError,
    shared_embedder,
    validate_dense_row,
    validate_sparse_map,
)

DEFAULT_IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    "target",
    ".idea",
    ".vscode",
}


def _load_ignore_patterns(root: Path) -> list[str]:
    ignore_file = root / ".groundlyignore"
    if not ignore_file.is_file():
        return []
    lines = (line.strip() for line in ignore_file.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _ignored(rel_posix: str, name: str, patterns: list[str]) -> bool:
    return any(
        fnmatch.fnmatch(rel_posix, pat) if "/" in pat else fnmatch.fnmatch(name, pat)
        for pat in patterns
    )


def _iter_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            patterns = _load_ignore_patterns(p)
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames.sort()
                filenames.sort()
                cur = Path(dirpath)
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d not in DEFAULT_IGNORED_DIRS
                    and not d.startswith(".")
                    and not _ignored((cur / d).relative_to(p).as_posix(), d, patterns)
                ]
                for name in filenames:
                    if name.startswith("."):
                        continue
                    rel = (cur / name).relative_to(p).as_posix()
                    if _ignored(rel, name, patterns):
                        continue
                    files.append(cur / name)
        else:
            files.append(p)
    return files


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _copy_to_materials(src: Path, sha256: str, materials_dir: Path) -> str:
    """Original files are the citation targets; they ship in exports, under a name every
    platform keeps inside materials/."""
    name = Path(safe_file_name(src.name))
    dest = materials_dir / name
    if dest.exists():
        if dest.samefile(src):  # orphan already in materials/ — or a hard link to it
            return dest.name
        if _sha256(dest) != sha256:
            dest = materials_dir / f"{name.stem}-{sha256[:8]}{name.suffix}"
    shutil.copy2(src, dest)
    return dest.name


def _sibling_result(path: Path, primary: FileResult) -> FileResult:
    """Result for a duplicate-content file deferred behind its first occurrence in a run."""
    if primary.status in (Status.INDEXED, Status.SKIPPED_DUPLICATE):
        return FileResult(path, Status.SKIPPED_DUPLICATE, "already indexed")
    if primary.status == Status.EXTRACTION_FAILED:
        error = primary.detail or "unknown error"
        return FileResult(
            path,
            Status.SKIPPED_FAILED,
            f"failed previously: {error} — re-run with --retry-failed",
        )
    return FileResult(path, primary.status, primary.detail)


SUPPORTED_READERS: frozenset[str] = frozenset({DEFAULT_READER})


class CompatibilityError(ValueError):
    """Incremental indexing conflicts with an already-populated subject's index."""

    def __init__(self, stage: CompatibilityStage, message: str) -> None:
        super().__init__(message)
        self.stage = stage


def _format_ocr_lang(lang: list[str]) -> str:
    if not lang:
        return "bundled default"
    return repr(lang[0]) if len(lang) == 1 else repr(lang)


def _describe_mismatch(recorded: Manifest, requested: Manifest, stage: CompatibilityStage) -> str:
    if stage == "extract":
        rec_reader = DEFAULT_READER if recorded.reader is None else recorded.reader
        req_reader = DEFAULT_READER if requested.reader is None else requested.reader
        parts: list[str] = []
        if rec_reader != req_reader:
            parts.append(f"reader is {rec_reader!r}, requested {req_reader!r}")
        if recorded.ocr.engine != requested.ocr.engine:
            parts.append(
                f"OCR engine is {recorded.ocr.engine!r}, requested {requested.ocr.engine!r}"
            )
        if recorded.ocr.lang != requested.ocr.lang:
            parts.append(
                f"OCR language is {_format_ocr_lang(recorded.ocr.lang)}, "
                f"requested {_format_ocr_lang(requested.ocr.lang)}"
            )
        return "; ".join(parts)
    if stage == "chunk":
        return (
            f"chunking is {recorded.chunking.strategy!r} "
            f"(max_tokens={recorded.chunking.max_tokens}, overlap={recorded.chunking.overlap}), "
            f"requested {requested.chunking.strategy!r} "
            f"(max_tokens={requested.chunking.max_tokens}, overlap={requested.chunking.overlap})"
        )
    return (
        f"embedding pin is {recorded.embedding.model!r}@{recorded.embedding.hf_revision!r} "
        f"(dim={recorded.embedding.dim}, dtype={recorded.embedding.dtype!r}, "
        f"normalized={recorded.embedding.normalized}), "
        f"requested {requested.embedding.model!r}@{requested.embedding.hf_revision!r} "
        f"(dim={requested.embedding.dim}, dtype={requested.embedding.dtype!r}, "
        f"normalized={requested.embedding.normalized})"
    )


def preflight_subject(
    subject: Subject,
    store: SubjectStore,
    *,
    ocr_lang: str | None = None,
    reader: str = DEFAULT_READER,
    supported_readers: AbstractSet[str] = SUPPORTED_READERS,
) -> str | None:
    """Validate local indexing options against `subject`'s manifest and live `store.db`.

    Runs before any manifest write, hash deduplication, failed-row deletion, or file copy.
    Empty subjects (zero `status = 'indexed'` rows) record trusted local identity before
    indexing; populated incompatible subjects are refused naming the earliest affected stage.
    """
    if not subject.exists():
        raise RuntimeError(
            f"subject '{subject.name}' is not initialized — run: groundly index {subject.name} <paths>"
        )
    if reader not in supported_readers:
        supported = ", ".join(sorted(supported_readers))
        raise ValueError(f"unsupported reader {reader!r} — supported readers: {supported}")
    if ocr_lang is not None:
        validate_ocr_lang(ocr_lang)

    recorded = subject.load_manifest()
    with store.open() as conn:
        populated = (
            conn.execute("SELECT 1 FROM materials WHERE status = 'indexed' LIMIT 1").fetchone()
            is not None
        )

    resolved_ocr_lang = resolve_ocr_lang(recorded, ocr_lang, reader=reader)
    requested = recorded.model_copy(
        update={
            "reader": reader,
            "ocr": Ocr(lang=[resolved_ocr_lang] if resolved_ocr_lang else []),
            "chunking": Chunking(),
            "embedding": Embedding(),
        }
    )
    stage = index_compatibility(recorded, requested)
    if populated and stage != "reuse":
        raise CompatibilityError(
            stage,
            f"cannot incrementally index into populated subject {subject.name!r}: "
            f"{_describe_mismatch(recorded, requested, stage)} "
            f"(earliest affected stage: {stage}) — index into a fresh subject instead "
            "to preserve existing materials and progress",
        )
    if not populated and (
        recorded.reader != requested.reader
        or recorded.ocr != requested.ocr
        or recorded.chunking != requested.chunking
        or recorded.embedding != requested.embedding
    ):
        subject.save_manifest(requested)
    return resolved_ocr_lang


@runtime_checkable
class _Closeable(Protocol):
    def close(self) -> object: ...


class _StreamEmbedder(Protocol):
    def encode_stream(
        self, texts: list[str]
    ) -> Iterator[tuple[Sequence[float] | np.ndarray, dict[int, float]]]: ...


def _validated_stream(
    raw_vectors: Iterable[tuple[Sequence[float] | np.ndarray, dict[int, float]]],
    expected_count: int,
) -> Iterator[tuple[Sequence[float] | np.ndarray, dict[int, float]]]:
    """Validate streamed (dense, sparse) rows per item without materializing the document."""
    count = 0
    for item in raw_vectors:
        if (
            isinstance(item, (str, bytes, Mapping))
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise ModelOutputError("embedder stream item must be a (dense, sparse) pair")
        vec, weights = item
        count += 1
        if count > expected_count:
            raise ModelOutputError(f"embedder stream yielded more than {expected_count} vectors")
        yield (
            validate_dense_row(
                vec, expected_dim=EMBEDDING_DIM, as_numpy=isinstance(vec, np.ndarray)
            ),
            validate_sparse_map(weights, allow_str_keys=False),
        )
    if count != expected_count:
        raise ModelOutputError(
            f"embedder stream yielded {count} vectors for {expected_count} chunks"
        )


class IngestionPipeline:
    """Orchestrates indexing of documents: extraction, embedding, and storage."""

    def __init__(
        self,
        subject: Subject,
        extractor: SubprocessExtractor | None = None,
        embedder: _StreamEmbedder | None = None,
        on_event: OnEvent | None = None,
        on_discovered: Callable[[int], None] | None = None,
        *,
        reader: str = DEFAULT_READER,
    ) -> None:
        self.subject = subject
        self.store = SubjectStore(subject.store_db_path)
        self._owns_extractor = extractor is None  # an injected extractor is the caller's to close
        self.extractor = extractor or SubprocessExtractor(
            load_settings().ingestion,
            reader=reader if reader in SUPPORTED_READERS else DEFAULT_READER,
        )
        self.embedder: _StreamEmbedder = embedder if embedder is not None else shared_embedder()
        self.on_event = on_event or (lambda path, stage: None)
        self.on_discovered = on_discovered or (lambda total: None)
        self.reader = reader

    def run(
        self,
        paths: list[Path],
        ocr_lang: str | None = None,
        retry_failed: bool = False,
        *,
        reader: str | None = None,
    ) -> list[FileResult]:
        active_reader = self.reader if reader is None else reader
        try:
            resolved_ocr_lang = preflight_subject(
                self.subject,
                self.store,
                ocr_lang=ocr_lang,
                reader=active_reader,
            )
            return self._run(paths, resolved_ocr_lang, retry_failed, reader=active_reader)
        finally:
            if self._owns_extractor:
                self.extractor.close()

    def _run(
        self,
        paths: list[Path],
        ocr_lang: str | None,
        retry_failed: bool,
        *,
        reader: str = DEFAULT_READER,
    ) -> list[FileResult]:
        known = self.store.hash_status()
        files = _iter_files(paths)
        results: dict[int, FileResult] = {}
        work: list[tuple[int, Path, str]] = []
        siblings: dict[str, list[tuple[int, Path]]] = {}
        planned: set[str] = set()

        # Pre-classify before reporting discovery so the progress total and terminal events
        # count only remaining work; keep existing DB rows untouched until actually retried.
        for idx, path in enumerate(files):
            if path.is_symlink():  # a hostile symlink would index (and later export)
                results[idx] = FileResult(
                    path, Status.SKIPPED_UNSUPPORTED, "symlink — not followed"
                )
                continue
            if not path.exists():
                results[idx] = FileResult(path, Status.ERROR, "file not found")
                continue
            if reason := skip_reason(path):
                results[idx] = FileResult(path, Status.SKIPPED_UNSUPPORTED, reason)
                continue

            sha = _sha256(path)
            if known.get(sha) == Status.INDEXED:
                results[idx] = FileResult(path, Status.SKIPPED_DUPLICATE, "already indexed")
                continue
            if known.get(sha) == Status.EXTRACTION_FAILED and not retry_failed:
                # terminal per UC-01 (a slow OCR timeout must not repeat every run) unless
                # the student asks
                materials = self.store.find_materials(sha)
                error = materials[0]["error"] if materials else "unknown error"
                results[idx] = FileResult(
                    path,
                    Status.SKIPPED_FAILED,
                    f"failed previously: {error} — re-run with --retry-failed",
                )
                continue
            if (
                sha in planned
            ):  # extract each content once; same-content siblings follow its outcome
                siblings.setdefault(sha, []).append((idx, path))
                continue
            planned.add(sha)
            work.append((idx, path, sha))

        self.on_discovered(len(work))
        for idx, path, sha in work:
            self.on_event(path, "queued")
            if known.get(sha) == Status.EXTRACTION_FAILED:
                # the old row goes first because sha256 is UNIQUE; delete only right before retry
                # so an interrupted run preserves untouched failure rows
                for row in self.store.find_materials(sha):
                    self.store.remove_material(row["id"])
                del known[sha]

            result = self._index_one(path, sha, ocr_lang, reader=reader)
            results[idx] = result
            if result.status in (Status.INDEXED, Status.EXTRACTION_FAILED):
                known[sha] = result.status
            for sib_idx, sib_path in siblings.get(sha, ()):
                results[sib_idx] = _sibling_result(sib_path, result)
            with closing(self.store.connect()) as conn:
                sync_counts(conn, self.subject.manifest_path)

        return [results[i] for i in range(len(files))]

    def _index_one(
        self,
        path: Path,
        sha: str,
        ocr_lang: str | None,
        *,
        reader: str = DEFAULT_READER,
    ) -> FileResult:
        self.on_event(path, "extracting")
        try:
            if reader == getattr(self.extractor, "reader", DEFAULT_READER):
                extraction = self.extractor.extract(path, ocr_lang=ocr_lang)
            else:
                extraction = self.extractor.extract(path, ocr_lang=ocr_lang, reader=reader)
        except (
            ModelUnavailable
        ) as exc:  # transient (offline/uncached model): no row, next run retries
            self.on_event(path, Status.ERROR)
            return FileResult(path, Status.ERROR, f"extractor unavailable: {exc}")
        except ExtractionFailure as failure:
            try:
                self.store.add_extraction_failed(safe_file_name(path.name), sha, str(failure))
            except sqlite3.IntegrityError:
                pass  # sha256 UNIQUE lost a race: a concurrent run recorded this content first
            self.on_event(path, Status.EXTRACTION_FAILED)
            return FileResult(path, Status.EXTRACTION_FAILED, str(failure))

        self.on_event(path, "embedding")
        try:
            stored_name = _copy_to_materials(path, sha, self.subject.materials_dir)
        except OSError as exc:  # transient (disk full, permissions): no row, next run retries
            self.on_event(path, Status.ERROR)
            return FileResult(path, Status.ERROR, f"copy to materials failed: {exc}")

        # Vectors stream lazily into the single per-file transaction (encode_stream runs
        # the model batch-by-batch), so peak RAM never holds the whole document's
        # embeddings. Embedding failure rolls the transaction back — no row, next run
        # retries; the already-copied material is reused by _copy_to_materials on retry.
        try:
            raw_vectors = self.embedder.encode_stream([c.text for c in extraction.chunks])
            if isinstance(raw_vectors, (str, bytes, Mapping)) or not isinstance(
                raw_vectors, Iterable
            ):
                raise ModelOutputError("embedder.encode_stream must return an iterable")
            stream_ctx = (
                closing(raw_vectors)
                if isinstance(raw_vectors, _Closeable)
                else nullcontext(raw_vectors)
            )
            with stream_ctx:
                self.store.add_indexed(
                    stored_name,
                    sha,
                    extraction.pages,
                    extraction.chunks,
                    _validated_stream(raw_vectors, len(extraction.chunks)),
                )
        except sqlite3.IntegrityError:
            # sha256 UNIQUE lost a race: a concurrent run (CLI + MCP share the store)
            # indexed the same content between our hash check and this write
            self.on_event(path, Status.SKIPPED_DUPLICATE)
            return FileResult(path, Status.SKIPPED_DUPLICATE, "already indexed (concurrent run)")
        except ModelOutputError:
            self.on_event(path, Status.ERROR)
            raise
        except Exception as exc:  # noqa: BLE001 - transient embed (load/OOM): no row, retried
            self.on_event(path, Status.ERROR)
            return FileResult(path, Status.ERROR, f"embedding failed: {exc}")
        self.on_event(path, Status.INDEXED)
        return FileResult(path, Status.INDEXED, chunks=len(extraction.chunks))


def index_paths(
    subject: str,
    paths: list[Path],
    embedder: _StreamEmbedder | None = None,
    on_event: OnEvent | None = None,
    on_discovered: Callable[[int], None] | None = None,
    ocr_lang: str | None = None,
    retry_failed: bool = False,
    *,
    reader: str = DEFAULT_READER,
) -> list[FileResult]:
    subj = Subject(subject)
    pipeline = IngestionPipeline(
        subject=subj,
        embedder=embedder,
        on_event=on_event,
        on_discovered=on_discovered,
        reader=reader,
    )
    return pipeline.run(paths, ocr_lang=ocr_lang, retry_failed=retry_failed, reader=reader)
