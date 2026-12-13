"""Cross-encoder reranker for the fused candidate pool: protocol, BGE model, and test stub.

Local and key-free, lazy-loaded at first use (never at import/spawn time), pinned at the
resolved hf_revision.
"""

import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

import numpy as np

from groundly_rag.embedding.convert import ensure_reranker_converted
from groundly_rag.embedding.embeddings import (
    FORWARD_BATCH,
    LazyModel,
    ModelDownloadError,
    ModelOutputError,
    ensure_downloaded,
    is_real_numeric_dtype,
    validate_real_float,
)
from groundly_rag.embedding.mlx_xlmr import MlxReranker, mlx_available
from groundly_rag.pins import RERANKER_HF_REVISION, RERANKER_MODEL

__all__ = [
    "RERANKER_HF_REVISION",
    "RERANKER_MODEL",
    "BgeReranker",
    "OverlapReranker",
    "Reranker",
    "shared_reranker",
    "validate_scores",
]


class Reranker(Protocol):
    def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]:
        """One finite relevance score per (query, passage) pair, in input order."""
        ...


def validate_scores(
    scores: object, expected_count: int, *, allow_scalar: bool = False
) -> list[float]:
    """Validate reranker output: one finite float per submitted pair, in input order."""
    if isinstance(scores, bool):
        raise ModelOutputError("reranker returned bool instead of score sequence")
    if isinstance(scores, np.ndarray) and not is_real_numeric_dtype(scores.dtype):
        raise ModelOutputError(f"reranker scores dtype {scores.dtype} is not numeric")
    if allow_scalar and (
        isinstance(scores, (int, float, np.integer, np.floating))
        or (isinstance(scores, np.ndarray) and scores.ndim == 0)
    ):
        raw: list[object] = [scores.item() if isinstance(scores, np.ndarray) else scores]
    elif isinstance(scores, (str, bytes, Mapping)) or not isinstance(
        scores, (Sequence, np.ndarray, Iterable)
    ):
        raise ModelOutputError(f"reranker returned invalid score container {type(scores).__name__}")
    else:
        if isinstance(scores, np.ndarray) and scores.ndim != 1:
            raise ModelOutputError(f"reranker scores ndarray must be 1-D, got {scores.ndim}-D")
        raw = list(scores)

    if len(raw) != expected_count:
        raise ModelOutputError(f"reranker returned {len(raw)} scores for {expected_count} pairs")

    return [
        validate_real_float(
            s,
            type_msg="reranker score must be numeric",
            nonfinite_msg="reranker returned non-finite score",
        )
        for s in raw
    ]


class BgeReranker(LazyModel):
    """Lazily loaded BAAI/bge-reranker-v2-m3 (MLX on Apple Silicon, FlagEmbedding elsewhere)."""

    def __init__(self) -> None:
        super().__init__()
        # FlagReranker mutates its tokenizer's truncation settings per batch, so its own lock
        # serializes scoring calls; MLX forward passes also synchronize on _FORWARD_LOCK.
        self._scoring = threading.Lock()

    def _build(self):
        local = ensure_downloaded(RERANKER_MODEL, RERANKER_HF_REVISION)
        try:
            if mlx_available():
                return MlxReranker(
                    ensure_reranker_converted(local, RERANKER_HF_REVISION),
                    local / "tokenizer.json",
                )
            from FlagEmbedding import FlagReranker

            return FlagReranker(str(local), use_fp16=False)
        except Exception as exc:
            raise ModelDownloadError(f"failed to load {RERANKER_MODEL}: {exc}") from exc

    def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        with self._use() as model, self._scoring:
            scores = model.compute_score(pairs, batch_size=FORWARD_BATCH)
        return validate_scores(scores, len(pairs), allow_scalar=True)


_shared: BgeReranker | None = None
_shared_lock = threading.Lock()


def shared_reranker() -> BgeReranker:
    """Process-wide singleton so every reranked search shares one resident cross-encoder."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = BgeReranker()
        return _shared


_WORD = re.compile(r"\w+")


class OverlapReranker:
    """Deterministic test stub: fraction of the query's lowercase words present in the passage."""

    def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]:
        scores: list[float] = []
        for query, passage in pairs:
            q_words = set(_WORD.findall(query.lower()))
            if not q_words:
                scores.append(0.0)
                continue
            p_words = set(_WORD.findall(passage.lower()))
            scores.append(len(q_words & p_words) / len(q_words))
        return scores
