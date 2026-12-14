"""Benchmark-only index rebuild helper sharing the subject's extraction cache."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path

from groundly_contracts.rag import RagFileOutcome, RagIndexRequest
from groundly_rag.chunking import Chunker
from groundly_rag.embedder import BgeM3, Embedder
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction_cache import ExtractionCache
from groundly_rag.index_store import IndexStore
from groundly_rag.models.paths import is_link
from groundly_rag.models.store import ModelStore, default_store
from groundly_rag.pipeline import IndexPipeline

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
    active_embedder: Embedder = embedder if embedder is not None else BgeM3(model_store)
    active_factory = (
        extractor_factory
        if extractor_factory is not None
        else (lambda: SubprocessExtractor(argv=extractor_argv, docling=docling))
    )
    active_stop = stop if stop is not None else threading.Event()

    store = IndexStore(index_path)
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
