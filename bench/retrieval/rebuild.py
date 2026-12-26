"""Benchmark-only index rebuild helper sharing the subject's extraction cache."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from groundly_contracts.rag import RagFile, RagFileOutcome, RagIndexRequest
from groundly_rag.chunking import Chunker, FixedChunker, load_tokenizer
from groundly_rag.document import DocumentKey
from groundly_rag.embedder import BgeM3, Embedder, Encoded
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction_cache import ExtractionCache
from groundly_rag.index_store import IndexStore
from groundly_rag.models.paths import is_link
from groundly_rag.models.store import ModelStore, default_store
from groundly_rag.pipeline import IndexPipeline
from groundly_rag.presets import BuiltWith

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


def _index_path(home: Path, subject: str, representation: str) -> Path:
    for name in (subject, representation):
        if not _NAME.fullmatch(name):
            raise ValueError(f"invalid name {name!r}")
    folder = home
    for part in ("subjects", subject, "representations", representation):
        folder /= part
        if is_link(folder):
            raise ValueError("the representation path contains a symlink or junction")
    return folder / "index.db"


def rebuild(
    home: Path,
    request: RagIndexRequest,
    chunker: Chunker,
    *,
    built_with: BuiltWith,
    embedder: Embedder | None = None,
    extractor_argv: list[str] | None = None,
    extractor_factory: Callable[[], SubprocessExtractor] | None = None,
    models: ModelStore | None = None,
    stop: threading.Event | None = None,
) -> list[RagFileOutcome]:
    """Rebuild `request.representation` under `home` using `chunker` and the shared cache."""
    index_path = _index_path(home, request.subject, request.representation)
    if is_link(home / "staging"):
        raise ValueError("the staging path contains a symlink or junction")

    model_store = models if models is not None else default_store(home)
    own_extractor = extractor_argv is None and extractor_factory is None
    docling = model_store.path("docling") if own_extractor else None
    own_embedder = embedder is None
    active_embedder: Embedder = embedder if embedder is not None else BgeM3(model_store)
    active_factory = (
        extractor_factory
        if extractor_factory is not None
        else (lambda: SubprocessExtractor(argv=extractor_argv, docling=docling))
    )
    active_stop = stop if stop is not None else threading.Event()

    store = IndexStore(index_path, built_with=built_with)
    try:
        pipeline = IndexPipeline(
            staging_root=home / "staging",
            store=store,
            embedder=active_embedder,
            chunker=chunker,
            extractor_argv=extractor_argv,
            docling=docling,
            extractor_factory=active_factory,
            cache=ExtractionCache(home / "subjects" / request.subject / "extraction-cache"),
            models=model_store,
        )
        return [
            event
            for event in pipeline.run(request, active_stop)
            if isinstance(event, RagFileOutcome)
        ]
    finally:
        store.close()
        if own_embedder and isinstance(active_embedder, BgeM3):
            active_embedder.unload()


def _percentile(values: list[int], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def index_token_stats(index_path: Path) -> dict[str, object]:
    """Read chunk count and token distribution from a closed or WAL `index.db` read-only."""
    conn = sqlite3.connect(
        f"{index_path.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
    )
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        tokens = [
            int(row[0])
            for row in conn.execute("SELECT token_count FROM chunks ORDER BY id").fetchall()
        ]
    finally:
        conn.close()
    if not tokens:
        return {
            "chunks": 0,
            "tokens_total": 0,
            "tokens_min": 0,
            "tokens_p50": 0.0,
            "tokens_p95": 0.0,
            "tokens_max": 0,
            "tokens_mean": 0.0,
        }
    total = sum(tokens)
    return {
        "chunks": len(tokens),
        "tokens_total": total,
        "tokens_min": min(tokens),
        "tokens_p50": _percentile(tokens, 0.50),
        "tokens_p95": _percentile(tokens, 0.95),
        "tokens_max": max(tokens),
        "tokens_mean": total / len(tokens),
    }


def _tree_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            try:
                total += (Path(dirpath) / name).lstat().st_size
            except OSError:
                pass
    return total


def measure_fixed_rebuild(
    home: Path,
    *,
    subject: str,
    files: Sequence[RagFile],
    representation: str = "bench-fixed",
    size: int = 512,
    overlap: int = 64,
) -> dict[str, object]:
    """Run Task 11's fixed-size rebuild over `files` using `home`'s shared cache and measure it."""
    model_store = default_store(home)
    docling = model_store.path("docling")
    chunker = FixedChunker(load_tokenizer(docling), size=size, overlap=overlap)
    base_embedder = BgeM3(model_store)

    child_spawns = 0
    child_calls = 0
    embed_batches = 0
    embedded_texts = 0

    class _CountingEmbedder:
        def encode(self, texts: list[str]) -> list[Encoded]:
            nonlocal embed_batches, embedded_texts
            embed_batches += 1
            embedded_texts += len(texts)
            return base_embedder.encode(texts)

    class _CountingExtractor(SubprocessExtractor):
        def _start(self) -> None:
            nonlocal child_spawns
            child_spawns += 1
            super()._start()

        def extract_document(
            self, path: Path, key: DocumentKey, output: Path, *, validate: bool = True
        ) -> None:
            nonlocal child_calls
            child_calls += 1
            super().extract_document(path, key, output, validate=validate)

    staging_dir = home / "staging"
    peak_staging_bytes = 0
    stop_monitor = threading.Event()

    def _poll_disk() -> None:
        nonlocal peak_staging_bytes
        while not stop_monitor.is_set():
            peak_staging_bytes = max(peak_staging_bytes, _tree_bytes(staging_dir))
            stop_monitor.wait(0.1)
        peak_staging_bytes = max(peak_staging_bytes, _tree_bytes(staging_dir))

    monitor = threading.Thread(target=_poll_disk, daemon=True)
    request = RagIndexRequest(
        subject=subject,
        representation=representation,
        operation=f"bench-fixed-{int(time.time() * 1000)}",
        files=list(files),
    )

    monitor.start()
    t0 = time.perf_counter()
    try:
        outcomes = rebuild(
            home,
            request,
            chunker,
            built_with=BuiltWith("fixed", 1, {"size": size, "overlap": overlap}),
            embedder=_CountingEmbedder(),
            extractor_factory=lambda: _CountingExtractor(docling=docling),
            models=model_store,
        )
    finally:
        elapsed = time.perf_counter() - t0
        stop_monitor.set()
        monitor.join()
        base_embedder.unload()

    index_path = _index_path(home, subject, representation)
    token_stats = index_token_stats(index_path) if index_path.is_file() else {}
    return {
        "representation": representation,
        "index_s": elapsed,
        "child_spawns": child_spawns,
        "child_calls": child_calls,
        "extractions": child_calls,
        "embed_batches": embed_batches,
        "embeddings": embedded_texts,
        "cache_hits": sum(o.cache.hits for o in outcomes),
        "cache_misses": sum(o.cache.misses for o in outcomes),
        "cache_corrupt": sum(o.cache.corrupt for o in outcomes),
        "cache_write_failures": sum(o.cache.write_failures for o in outcomes),
        "indexed_files": sum(1 for o in outcomes if o.status == "indexed"),
        "failed_files": sum(1 for o in outcomes if o.status == "failed"),
        "skipped_files": sum(1 for o in outcomes if o.status == "skipped"),
        "temp_disk_peak_bytes": peak_staging_bytes,
        **token_stats,
    }
