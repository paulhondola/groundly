"""Two-stage indexing pipeline: isolated document extraction followed by page-local chunking."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import importlib.metadata
import logging
import os
import re
import stat
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import BinaryIO

from groundly_contracts.api import CacheStats, CacheWarning
from groundly_contracts.paths import without_path
from groundly_contracts.rag import (
    RagFile,
    RagFileOutcome,
    RagIndexDone,
    RagIndexEvent,
    RagIndexRequest,
)
from groundly_telemetry import traced

from groundly_rag import staging
from groundly_rag.chunking import Chunker
from groundly_rag.document import DOCUMENT_SCHEMA_VERSION, DocumentKey, InvalidDocument, Page
from groundly_rag.document_io import read_document
from groundly_rag.embedder import BgeM3, Embedder
from groundly_rag.engines import Engine, model_revisions
from groundly_rag.extraction import formats
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.extraction.extract_worker import PAGED_SUFFIXES
from groundly_rag.extraction_cache import (
    CacheCorruptionError,
    CacheUnsafePathError,
    ExtractionCache,
    ExtractionCacheError,
)
from groundly_rag.index_store import IndexStore
from groundly_rag.models.store import ModelMissing, ModelStore
from groundly_rag.pins import (
    DOCLING_LAYOUT_MODEL,
    DOCLING_LAYOUT_REVISION,
    DOCLING_MODELS_MODEL,
    DOCLING_MODELS_REVISION,
)
from groundly_rag.spool import stage_vectors
from groundly_rag.staging import SnapshotMismatch, StagingWriteError

_TOKEN_RE = re.compile(r"\S+")
_UNREADABLE = "cannot read the file — check that it opens on this computer"
_UNSTAGED = "cannot stage the file — Groundly's staging folder can't be used"
_logger = logging.getLogger(__name__)


class OfflineTokenizer:
    """Deterministic whitespace tokenizer for stub-worker tests where model assets are absent."""

    def count_tokens(self, text: str) -> int:
        return len(self.token_offsets(text)) + 2

    def token_offsets(self, text: str) -> tuple[tuple[int, int], ...]:
        return tuple((m.start(), m.end()) for m in _TOKEN_RE.finditer(text.rstrip()))


def _sha256(path: Path) -> str:
    """The digest of the file's bytes; a symlink or non-regular file is refused, never followed."""
    if not getattr(os, "O_NOFOLLOW", 0) and path.is_symlink():
        raise OSError(errno.ELOOP, "symbolic link not followed", str(path))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _adapter_version() -> str:
    # Include Groundly's adapter revision as extraction changes independently of Docling.
    try:
        docling_version = importlib.metadata.version("docling")
    except importlib.metadata.PackageNotFoundError:
        docling_version = "0"
    return f"{docling_version}+groundly.2"


def _document_key(
    file: RagFile,
    path: Path,
    extractor: SubprocessExtractor,
    *,
    ocr_lang: str | None = None,
    engine: Engine | None = None,
    revisions: Mapping[str, str] = {},
) -> DocumentKey:
    """`engine` reads only PDFs and images; `revisions` are of its model. Every other type has
    Docling's key, so each index reuses the same extraction of it."""
    suffix = path.suffix.lower()
    fmt = formats.DOCLING_FORMATS.get(suffix) or suffix.lstrip(".") or "txt"
    limits = {"max_pages": extractor.max_pages, "max_image_pixels": extractor.max_image_pixels}
    if engine is not None and suffix in PAGED_SUFFIXES:
        return DocumentKey(
            source=file.source,
            relative_path=file.relative_path,
            source_sha256=file.sha256,
            adapter=engine.name,
            adapter_version=engine.version(),
            model_revisions=revisions,
            format=fmt,
            settings={**engine.settings(), **limits},
            schema=DOCUMENT_SCHEMA_VERSION,
        )
    return DocumentKey(
        source=file.source,
        relative_path=file.relative_path,
        source_sha256=file.sha256,
        adapter=extractor.reader,
        adapter_version=_adapter_version(),
        model_revisions={
            DOCLING_LAYOUT_MODEL: DOCLING_LAYOUT_REVISION,
            DOCLING_MODELS_MODEL: DOCLING_MODELS_REVISION,
        },
        format=fmt,
        settings={"ocr_lang": ocr_lang, **limits},
        schema=DOCUMENT_SCHEMA_VERSION,
    )


class IndexPipeline:
    """Orchestrates verified snapshot staging, document extraction, structural chunking,
    bounded vector spooling, and atomic index replacement."""

    def __init__(
        self,
        *,
        staging_root: Path,
        store: IndexStore,
        embedder: Embedder,
        chunker: Chunker,
        extractor_argv: list[str] | None = None,
        docling: Path | None = None,
        extractor_factory: Callable[[], SubprocessExtractor] | None = None,
        cache: ExtractionCache | None = None,
        models: ModelStore | None = None,
        ocr_lang: str | None = None,
        engine: Engine | None = None,
    ) -> None:
        """`engine` reads the PDFs and images in place of Docling."""
        self._engine = engine
        self._staging_root = staging_root
        self._store = store
        self._embedder = embedder
        self._chunker = chunker
        self._extractor_argv = extractor_argv
        self._docling = docling
        self._extractor_factory = extractor_factory
        self._cache = cache
        self._models = models
        self._ocr_lang = ocr_lang

    def _preflight(self, files: Sequence[RagFile]) -> None:
        if not files:
            return
        if self._models is not None:
            if isinstance(self._embedder, BgeM3):
                self._models.path("bge-m3")
            if self._extractor_argv is None:
                self._models.path("docling")
        elif isinstance(self._embedder, BgeM3):
            self._embedder._models.path("bge-m3")

    def _make_extractor(self) -> SubprocessExtractor:
        if self._extractor_factory is not None:
            return self._extractor_factory()
        return SubprocessExtractor(
            argv=self._extractor_argv, docling=self._docling, engine=self._engine
        )

    def _outcome(
        self,
        file: RagFile,
        status: str,
        pages: int | None = None,
        chunks: int = 0,
        error: str | None = None,
        cache: CacheStats | None = None,
        cache_warnings: list[CacheWarning] | None = None,
        fallback: str = "the file couldn't be read — index the subject again",
    ) -> RagFileOutcome:
        """`fallback` is the cause given in place of an `error` that holds a path."""
        if status != "indexed":
            # The file's earlier chunks no longer match it: they stop being citable.
            # best effort: the outcome still names the cause
            with contextlib.suppress(Exception):
                self._store.replace_file(file.source, file.relative_path, None, [], [])
        return RagFileOutcome(
            source=file.source,
            relative_path=file.relative_path,
            status=status,  # type: ignore[arg-type]
            pages=pages,
            chunks=chunks,
            error=without_path(error, fallback),
            sha256=file.sha256 if status == "indexed" else None,
            cache=cache if cache is not None else CacheStats(),
            cache_warnings=list(cache_warnings) if cache_warnings else [],
        )

    def index_one(
        self,
        file: RagFile,
        ordinal: int = 1,
        *,
        extractor: SubprocessExtractor | None = None,
        work: Path | None = None,
    ) -> RagFileOutcome:
        """Index one file when the bytes read before extraction and before commit match
        `file.sha256`. Uses a single validated document stream, rewound for chunking/spooling."""

        cache_counts = {"hits": 0, "misses": 0, "corrupt": 0, "write_failures": 0}
        warnings: list[CacheWarning] = []

        def _warn(code: CacheWarning) -> None:
            if code not in warnings:
                warnings.append(code)

        suffix = Path(file.relative_path).suffix.lower()
        unparsed = (
            "parser failed: the file couldn't be opened or read — it may be damaged, "
            f"password-protected or not really a {suffix or 'text'} file"
        )

        def outcome(
            status: str,
            pages: int | None = None,
            chunks: int = 0,
            error: str | None = None,
            fallback: str = unparsed,
        ) -> RagFileOutcome:
            return self._outcome(
                file,
                status,
                pages=pages,
                chunks=chunks,
                error=error,
                cache=CacheStats(**cache_counts),
                cache_warnings=warnings,
                fallback=fallback,
            )

        def _extract_and_validate(
            active_extractor: SubprocessExtractor,
            active_work: Path,
            key: DocumentKey,
            doc_path: Path,
        ) -> tuple[BinaryIO, int | None]:
            with staging.snapshot(file, active_work) as staged_path:
                active_extractor.extract_document(staged_path, key, doc_path, validate=False)
            stream = staging.open_regular_readonly(doc_path)
            try:
                pages_count: int | None = None
                for page in read_document(stream, expected=key):
                    if page.physical_page is not None:
                        pages_count = (
                            page.physical_page
                            if pages_count is None
                            else max(pages_count, page.physical_page)
                        )
                stream.seek(0)
            except InvalidDocument:
                stream.close()
                active_extractor.close()
                raise
            except BaseException:
                stream.close()
                raise
            return stream, pages_count

        def _embed_and_count(
            stream: BinaryIO,
            key: DocumentKey,
            spool_path: Path,
        ) -> tuple[int, int | None]:
            pages_count: int | None = None

            def _track_pages(pages: Iterable[Page]) -> Iterator[Page]:
                nonlocal pages_count
                for page in pages:
                    if page.physical_page is not None:
                        pages_count = (
                            page.physical_page
                            if pages_count is None
                            else max(pages_count, page.physical_page)
                        )
                    yield page

            with traced("embed") as embed_span:
                chunks_count = stage_vectors(
                    _track_pages(read_document(stream, expected=key)),
                    self._chunker,
                    self._embedder,
                    spool_path,
                )
                embed_span.set_attribute("groundly.chunks", chunks_count)
            return chunks_count, pages_count

        def run_one(active_extractor: SubprocessExtractor, active_work: Path) -> RagFileOutcome:
            path = Path(file.path)
            try:
                reason = formats.skip_reason(path)
            except OSError as exc:
                return outcome(
                    "failed", error=f"cannot read the file — {exc.strerror}", fallback=_UNREADABLE
                )
            if reason is not None:
                return outcome("skipped", error=reason)
            changed = "the file changed after the scan — index the subject again"
            run_dir: Path | None = None
            doc_path: Path | None = None
            spool_path: Path | None = None
            try:
                run_dir = staging.private_subdirectory(active_work, prefix=f"r-{ordinal}-")
                doc_path = run_dir / "document.jsonl.zst"
                spool_path = run_dir / "spool.db"
                revisions: dict[str, str] = {}
                if self._engine is not None:
                    specs = self._models.specs if self._models is not None else {}
                    revisions = model_revisions(self._engine, specs)
                key = _document_key(
                    file,
                    path,
                    active_extractor,
                    ocr_lang=self._ocr_lang,
                    engine=self._engine,
                    revisions=revisions,
                )
                pages_count: int | None = None
                chunks_count = 0
                hit_used = False

                with contextlib.ExitStack() as stream_stack:
                    active_stream: BinaryIO | None = None
                    with traced("extract") as extract_span:
                        if self._cache is not None:
                            if _sha256(path) != file.sha256:
                                return outcome("failed", error=changed)
                            try:
                                cached_stream = stream_stack.enter_context(self._cache.open(key))
                                if cached_stream is not None:
                                    extract_span.set_attribute("groundly.cache_hit", True)
                                    active_stream = cached_stream
                                    hit_used = True
                            except CacheCorruptionError as exc:
                                _logger.warning(
                                    "extraction cache corrupt (%s); re-extracting",
                                    type(exc).__name__,
                                )
                                cache_counts["corrupt"] += 1
                                _warn("cache_corrupt")
                            except CacheUnsafePathError as exc:
                                _logger.warning(
                                    "extraction cache unsafe (%s); re-extracting",
                                    type(exc).__name__,
                                )
                                _warn("cache_unsafe_path")
                            except ExtractionCacheError as exc:
                                _logger.warning(
                                    "extraction cache read bypassed (%s); re-extracting",
                                    type(exc).__name__,
                                )
                                _warn("cache_read_failed")

                        if active_stream is None:
                            extract_span.set_attribute("groundly.cache_hit", False)
                            if self._cache is not None:
                                cache_counts["misses"] += 1
                            fresh_stream, pages_count = _extract_and_validate(
                                active_extractor, active_work, key, doc_path
                            )
                            active_stream = stream_stack.enter_context(fresh_stream)
                            if self._cache is not None:
                                try:
                                    self._cache.publish(key, active_stream)
                                except CacheUnsafePathError as exc:
                                    _logger.warning(
                                        "extraction cache publish skipped (%s); using staged copy",
                                        type(exc).__name__,
                                    )
                                    cache_counts["write_failures"] += 1
                                    _warn("cache_unsafe_path")
                                except ExtractionCacheError as exc:
                                    _logger.warning(
                                        "extraction cache publish skipped (%s); using staged copy",
                                        type(exc).__name__,
                                    )
                                    cache_counts["write_failures"] += 1
                                    _warn("cache_write_failed")
                                active_stream.seek(0)
                            if pages_count is not None:
                                extract_span.set_attribute("groundly.pages", pages_count)

                    try:
                        chunks_count, embed_pages = _embed_and_count(active_stream, key, spool_path)
                        if pages_count is None:
                            pages_count = embed_pages
                        if hit_used:
                            cache_counts["hits"] += 1
                    except InvalidDocument as exc:
                        if not hit_used:
                            raise
                        _logger.warning(
                            "extraction cache replay invalid (%s); re-extracting",
                            type(exc).__name__,
                        )
                        cache_counts["corrupt"] += 1
                        _warn("cache_corrupt")
                        spool_path.unlink(missing_ok=True)
                        stream_stack.close()
                        with traced("extract") as retry_span:
                            retry_span.set_attribute("groundly.cache_hit", False)
                            cache_counts["misses"] += 1
                            fresh_stream, pages_count = _extract_and_validate(
                                active_extractor, active_work, key, doc_path
                            )
                            retry_stream = stream_stack.enter_context(fresh_stream)
                            try:
                                self._cache.publish(key, retry_stream)  # type: ignore[union-attr]
                            except CacheUnsafePathError as pub_exc:
                                _logger.warning(
                                    "extraction cache publish skipped (%s); using staged copy",
                                    type(pub_exc).__name__,
                                )
                                cache_counts["write_failures"] += 1
                                _warn("cache_unsafe_path")
                            except ExtractionCacheError as pub_exc:
                                _logger.warning(
                                    "extraction cache publish skipped (%s); using staged copy",
                                    type(pub_exc).__name__,
                                )
                                cache_counts["write_failures"] += 1
                                _warn("cache_write_failed")
                            retry_stream.seek(0)
                            if pages_count is not None:
                                retry_span.set_attribute("groundly.pages", pages_count)
                        chunks_count, _ = _embed_and_count(retry_stream, key, spool_path)

                if _sha256(path) != file.sha256:
                    return outcome("failed", error=changed)
                with traced("store", chunks=chunks_count):
                    self._store.replace_staged(file, spool_path)
            except SnapshotMismatch as exc:
                return outcome("failed", error=str(exc))
            except StagingWriteError as exc:
                return outcome(
                    "failed", error=f"cannot stage the file — {exc.strerror}", fallback=_UNSTAGED
                )
            except (ModelUnavailable, ModelMissing) as exc:
                # The environment, not the file: its earlier chunks, with their own revision, stay
                # until a retry succeeds.
                unloaded = "the extraction model couldn't be loaded — run `groundly models install`"
                if self._engine is not None and suffix in PAGED_SUFFIXES:
                    unloaded = f"{self._engine.title}'s model couldn't be loaded"
                return RagFileOutcome(
                    source=file.source,
                    relative_path=file.relative_path,
                    status="failed",
                    pages=None,
                    chunks=0,
                    error=without_path(str(exc), unloaded),
                )
            except ExtractionFailure as exc:
                return outcome("failed", error=str(exc))
            except InvalidDocument as exc:
                return outcome("failed", error=f"parser failed: {exc}")
            except OSError as exc:
                return outcome(
                    "failed", error=f"cannot read the file — {exc.strerror}", fallback=_UNREADABLE
                )
            except Exception as exc:  # noqa: BLE001
                return outcome(
                    "failed",
                    error=f"indexing failed — {exc}",
                    fallback=f"indexing failed — an internal error ({type(exc).__name__})",
                )
            finally:
                if spool_path is not None:
                    with contextlib.suppress(OSError):
                        spool_path.unlink(missing_ok=True)
                if doc_path is not None:
                    with contextlib.suppress(OSError):
                        doc_path.unlink(missing_ok=True)
                if run_dir is not None:
                    with contextlib.suppress(OSError):
                        run_dir.rmdir()
            return outcome("indexed", pages=pages_count, chunks=chunks_count)

        with traced("file", file=ordinal) as span:
            with contextlib.ExitStack() as stack:
                active_work = (
                    work
                    if work is not None
                    else stack.enter_context(staging.workspace(self._staging_root))
                )
                active_extractor = (
                    extractor
                    if extractor is not None
                    else stack.enter_context(self._make_extractor())
                )
                res = run_one(active_extractor, active_work)
            span.set_attribute("groundly.outcome", res.status)
            if res.pages is not None:
                span.set_attribute("groundly.pages", res.pages)
            if res.status == "indexed":
                span.set_attribute("groundly.chunks", res.chunks)
            return res

    def run(self, request: RagIndexRequest, stop: threading.Event) -> Iterator[RagIndexEvent]:
        """Index `request.files` in order, yielding each outcome after commit, then `RagIndexDone`.
        `stop` is checked before each file so cancellation never interrupts a file mid-commit."""
        self._preflight(request.files)
        cancelled = False
        with contextlib.ExitStack() as stack:
            try:
                work = stack.enter_context(staging.workspace(self._staging_root))
            except OSError as exc:
                for file in request.files:
                    if stop.is_set():
                        cancelled = True
                        break
                    try:
                        reason = formats.skip_reason(Path(file.path))
                    except OSError as file_exc:
                        yield self._outcome(
                            file,
                            "failed",
                            error=f"cannot read the file — {file_exc.strerror}",
                            fallback=_UNREADABLE,
                        )
                        continue
                    if reason is not None:
                        yield self._outcome(file, "skipped", error=reason)
                    else:
                        yield self._outcome(
                            file,
                            "failed",
                            error=f"cannot stage the file — {exc.strerror}",
                            fallback=_UNSTAGED,
                        )
            else:
                with self._make_extractor() as extractor:
                    for ordinal, file in enumerate(request.files, 1):
                        if stop.is_set():
                            cancelled = True
                            break
                        yield self.index_one(file, ordinal, extractor=extractor, work=work)
        yield RagIndexDone(done=True, cancelled=cancelled)
