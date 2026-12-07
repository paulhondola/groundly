"""Cross-encoder reranker for the retriever's fused candidate pool. Lives in llm/
alongside embeddings.py (model clients constructed only here); local and key-free,
lazy-loaded — never at import/spawn time (.claude/rules/architecture.md). Pinned at
the resolved hf_revision, same interchange-compatibility contract as bge-m3."""

import math
import threading
from collections.abc import Iterable, Mapping, Sequence

import numpy as np

from groundly.llm.convert import ensure_reranker_converted
from groundly.llm.embeddings import (
    FORWARD_BATCH,
    LazyModel,
    ModelDownloadError,
    ModelOutputError,
    ensure_downloaded,
)
from groundly.llm.mlx_xlmr import MlxReranker, mlx_available

RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
RERANKER_HF_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"  # pinned 2026-07-18 (P3 start)


def validate_scores(
    scores: object, expected_count: int, *, allow_scalar: bool = False
) -> list[float]:
    """Validate reranker output: one finite float per submitted pair, in input order."""
    if isinstance(scores, bool):
        raise ModelOutputError("reranker returned bool instead of score sequence")
    if allow_scalar and (
        isinstance(scores, (int, float, np.number))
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

    out: list[float] = []
    for s in raw:
        if isinstance(s, bool) or not isinstance(s, (int, float, np.number)):
            raise ModelOutputError(f"reranker score must be numeric, got {type(s).__name__}")
        val = float(s)
        if not math.isfinite(val):
            raise ModelOutputError("reranker returned non-finite score")
        out.append(val)
    return out


class BgeReranker(LazyModel):
    def __init__(self) -> None:
        super().__init__()
        # FlagReranker re-sets the shared tokenizer's truncation on every batch, so two
        # concurrent calls (FastMCP runs tools in a threadpool) would cut each other's text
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


def shared_reranker() -> BgeReranker:
    """Process-wide singleton, like `shared_embedder()`: one resident cross-encoder serves
    every reranked call instead of a reload per `search`. Tests inject stubs via
    `reranker=`."""
    global _shared
    if _shared is None:
        _shared = BgeReranker()
    return _shared
