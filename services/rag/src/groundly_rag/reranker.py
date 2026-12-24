"""Cross-encoder reranker for the fused candidate pool: protocol, BGE model, and test stub.

Local and key-free, lazy-loaded at first use (never at import/spawn time), pinned at the
resolved hf_revision.
"""

import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol

import numpy as np

from groundly_rag.embedding.embeddings import (
    LazyModel,
    ModelDownloadError,
    ModelOutputError,
    cuda_available,
    forward_batch,
    is_real_numeric_dtype,
    validate_real_float,
)
from groundly_rag.embedding.mlx_xlmr import MlxReranker, mlx_available
from groundly_rag.pins import RERANKER_HF_REVISION, RERANKER_MODEL

if TYPE_CHECKING:
    from groundly_rag.models.store import ModelStore

__all__ = [
    "RERANKER_HF_REVISION",
    "RERANKER_MODEL",
    "BgeReranker",
    "OverlapReranker",
    "Reranker",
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

    model_name = "bge-reranker-v2-m3"

    def __init__(self, models: "ModelStore", idle_seconds: float = 300) -> None:
        super().__init__(idle_seconds)
        self._models = models
        # FlagReranker mutates its tokenizer's truncation settings per batch, so its own lock
        # serializes scoring calls; MLX forward passes also synchronize on _FORWARD_LOCK.
        self._scoring = threading.Lock()

    def _engine_name(self) -> str:
        return "mlx" if mlx_available() else "torch"

    def _build(self):
        local = self._models.path("bge-reranker-v2-m3")
        try:
            if mlx_available():
                return MlxReranker(local, local / "tokenizer.json")
            from FlagEmbedding import FlagReranker

            return FlagReranker(str(local), use_fp16=cuda_available())
        except Exception as exc:
            raise ModelDownloadError(f"failed to load {RERANKER_MODEL}: {exc}") from exc

    def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        with self._use() as model, self._scoring:
            scores = model.compute_score(pairs, batch_size=forward_batch())
        return validate_scores(scores, len(pairs), allow_scalar=True)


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
