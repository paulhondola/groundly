"""The vector retriever: bge-m3 dense + learned sparse + BM25, fused by reciprocal rank
fusion, then an optional cross-encoder rerank. `search()` is the zero-key shared function
behind `groundly search` and the MCP `search` tool."""

import logging
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

from groundly.core.manifest import EMBEDDING_DIM
from groundly.core.store import SubjectStore
from groundly.llm.embeddings import (
    ModelOutputError,
    validate_batch_alignment,
    validate_dense_row,
    validate_sparse_map,
)
from groundly.llm.rerank import validate_scores
from groundly.retrieval.hits import Hit

logger = logging.getLogger(__name__)

CHANNEL_K = 50  # candidates pulled per channel before fusion
RRF_K = 60  # standard reciprocal-rank-fusion constant
RERANK_POOL = 12  # fused candidates handed to the cross-encoder

SearchChannel = Literal["dense", "sparse", "bm25"]
SUPPORTED_CHANNELS: tuple[SearchChannel, ...] = ("dense", "sparse", "bm25")
MAX_CHANNEL_K = 500
MAX_RRF_K = 1000
MAX_TOP_K = 200
MAX_RERANK_POOL = 200


def _validate_bound(value: object, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"{name} must be an integer between {minimum} and {maximum}, got {type(value).__name__}"
        )
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


@dataclass(frozen=True)
class SearchStrategy:
    """Immutable retrieval strategy: channel subset, per-channel depth, and RRF constant."""

    channels: tuple[SearchChannel, ...] = SUPPORTED_CHANNELS
    channel_k: int = CHANNEL_K
    rrf_k: int = RRF_K

    def __post_init__(self) -> None:
        if not isinstance(self.channels, tuple):
            raise TypeError(
                f"channels must be a non-empty tuple of supported channels {SUPPORTED_CHANNELS}, "
                f"got {type(self.channels).__name__}"
            )
        if not self.channels:
            raise ValueError("channels must not be empty")
        seen: set[str] = set()
        for ch in self.channels:
            if not isinstance(ch, str):
                raise TypeError(f"channel name must be str, got {type(ch).__name__}")
            if ch not in SUPPORTED_CHANNELS:
                raise ValueError(
                    f"unsupported channel {ch!r}; supported channels: {SUPPORTED_CHANNELS}"
                )
            if ch in seen:
                raise ValueError(f"duplicate channel {ch!r} in strategy.channels")
            seen.add(ch)
        _validate_bound(self.channel_k, "channel_k", 1, MAX_CHANNEL_K)
        _validate_bound(self.rrf_k, "rrf_k", 1, MAX_RRF_K)


@dataclass(frozen=True)
class QueryObservation:
    """Stage counts for one query in a retrieval batch."""

    channel_counts: Mapping[SearchChannel, int]
    fused_count: int
    live_count: int
    hit_count: int


@dataclass(frozen=True)
class RetrievalObservation:
    """Structured batch-level observation computed without shared mutable state."""

    channels: tuple[SearchChannel, ...]
    batch_size: int
    requested_k: int
    effective_pool: int
    reranked: bool
    score_kind: Literal["rrf", "rerank"]
    per_query: tuple[QueryObservation, ...]
    scored_pairs: int


@dataclass(frozen=True)
class RetrievalBatchResult:
    """Return value of `retrieve_many_observed`: ranked hits paired with observation."""

    hits: list[list[Hit]]
    observation: RetrievalObservation

    def __iter__(self) -> Iterator[list[list[Hit]] | RetrievalObservation]:
        yield self.hits
        yield self.observation


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal rank fusion over best-first id lists. Pure function, no I/O.

    Ties break by how many rankings contributed, then by id: otherwise a stable sort would
    hand equal scores to whichever list was passed first."""
    scores: dict[int, float] = {}
    votes: dict[int, int] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank + 1)
            votes[doc_id] = votes.get(doc_id, 0) + 1
    return sorted(scores.items(), key=lambda kv: (kv[1], votes[kv[0]], -kv[0]), reverse=True)


class _QueryEmbedder(Protocol):
    def encode(
        self, texts: list[str]
    ) -> tuple[Sequence[Sequence[float]], Sequence[Mapping[int, float]]]: ...


class _PairReranker(Protocol):
    def compute_score(self, pairs: list[tuple[str, str]]) -> Sequence[float]: ...


def _validate_runtime_params(
    strategy: object, rerank: object, rerank_pool: object, top_k: object
) -> tuple[SearchStrategy, bool, int, int]:
    if not isinstance(strategy, SearchStrategy):
        raise TypeError(f"strategy must be a SearchStrategy, got {type(strategy).__name__}")
    if not isinstance(rerank, bool):
        raise TypeError(f"rerank must be a bool, got {type(rerank).__name__}")
    valid_pool = _validate_bound(rerank_pool, "rerank_pool", 1, MAX_RERANK_POOL)
    valid_top_k = _validate_bound(top_k, "top_k", 1, MAX_TOP_K)
    return strategy, rerank, valid_pool, valid_top_k


class VectorRetriever:
    """Selectable channels (dense, sparse, bm25) -> RRF -> optional cross-encoder rerank -> top_k hits.

    `embedder`/`reranker` default to the lazily loaded bge-m3 / bge-reranker-v2-m3
    models; tests inject stubs."""

    def __init__(
        self,
        store: SubjectStore,
        embedder: _QueryEmbedder | None = None,
        reranker: _PairReranker | None = None,
        rerank: bool | None = None,
        rerank_pool: int = RERANK_POOL,
        top_k: int | None = None,
        strategy: SearchStrategy | None = None,
    ) -> None:
        chosen_strategy = SearchStrategy() if strategy is None else strategy
        valid_strategy, _, valid_pool, _ = _validate_runtime_params(
            chosen_strategy,
            True if rerank is None else rerank,
            rerank_pool,
            1 if top_k is None else top_k,
        )
        # rerank/top_k default from config (retrieval.*); explicit args override.
        if rerank is None or top_k is None:
            from groundly.core.config import load_settings

            settings = load_settings().retrieval
            rerank = settings.rerank if rerank is None else rerank
            top_k = settings.top_k if top_k is None else top_k
        valid_strategy, valid_rerank, valid_pool, valid_top_k = _validate_runtime_params(
            valid_strategy, rerank, valid_pool, top_k
        )
        self.store = store
        self.rerank = valid_rerank
        self.rerank_pool = valid_pool
        self.top_k = valid_top_k
        self.strategy = valid_strategy
        self._embedder: _QueryEmbedder | None = embedder
        self._reranker: _PairReranker | None = reranker
        self._lazy_lock = threading.Lock()

    @property
    def embedder(self) -> _QueryEmbedder:
        with self._lazy_lock:
            if self._embedder is None:
                from groundly.llm.embeddings import shared_embedder

                self._embedder = shared_embedder()
            return self._embedder

    @property
    def reranker(self) -> _PairReranker:
        with self._lazy_lock:
            if self._reranker is None:
                from groundly.llm.rerank import shared_reranker

                self._reranker = shared_reranker()
            return self._reranker

    def _encode_queries(
        self, queries: list[str]
    ) -> tuple[list[list[float]], list[dict[int, float]]]:
        encoded = self.embedder.encode(queries)
        if (
            isinstance(encoded, (str, bytes, Mapping))
            or not isinstance(encoded, Sequence)
            or len(encoded) != 2
        ):
            raise ModelOutputError("embedder.encode must return a (dense_vecs, sparse_vecs) pair")
        raw_dense, raw_sparse = validate_batch_alignment(
            encoded[0], encoded[1], len(queries), item_label="queries"
        )
        expected_dim = EMBEDDING_DIM if isinstance(self.store, SubjectStore) else None
        dense_vecs = [
            list(validate_dense_row(vec, expected_dim=expected_dim, as_numpy=False))
            for vec in raw_dense
        ]
        if expected_dim is None and dense_vecs:
            first_dim = len(dense_vecs[0])
            if any(len(vec) != first_dim for vec in dense_vecs[1:]):
                raise ModelOutputError("embedder returned inconsistent dense dimensions")
        sparse_vecs = [validate_sparse_map(weights, allow_str_keys=False) for weights in raw_sparse]
        return dense_vecs, sparse_vecs

    def _run_channels(
        self,
        queries: list[str],
        dense_vecs: list[list[float]],
        sparse_vecs: list[dict[int, float]],
        material_id: int | None,
        strategy: SearchStrategy,
        effective_pool: int,
    ) -> tuple[
        list[list[tuple[int, float]]], list[dict[SearchChannel, int]], dict[int, sqlite3.Row]
    ]:
        store_ctx = self.store.open() if hasattr(self.store, "open") else nullcontext(None)
        per_query_fused: list[list[tuple[int, float]]] = []
        per_query_channel_counts: list[dict[SearchChannel, int]] = []
        with store_ctx:
            for query, dense, sparse in zip(queries, dense_vecs, sparse_vecs, strict=True):
                rankings: list[list[int]] = []
                channel_counts: dict[SearchChannel, int] = {}
                for channel in strategy.channels:
                    if channel == "dense":
                        ids = self.store.dense_search(dense, strategy.channel_k, material_id)
                    elif channel == "sparse":
                        ids = self.store.sparse_search(sparse, strategy.channel_k, material_id)
                    else:
                        ids = self.store.bm25_search(query, strategy.channel_k, material_id)
                    channel_counts[channel] = len(ids)
                    rankings.append(ids)
                logger.debug("channel hits: %s", channel_counts)
                fused = rrf(rankings, k=strategy.rrf_k)[:effective_pool]
                logger.debug("fused pool size=%d rerank=%s", len(fused), self.rerank)
                per_query_fused.append(fused)
                per_query_channel_counts.append(channel_counts)

            all_ids = sorted({doc_id for fused in per_query_fused for doc_id, _ in fused})
            details: dict[int, sqlite3.Row] = (
                {row["chunk_id"]: row for row in self.store.chunk_details(all_ids)}
                if all_ids
                else {}
            )
        return per_query_fused, per_query_channel_counts, details

    def _rerank_live_pairs(
        self,
        queries: list[str],
        per_query_live_fused: list[list[tuple[int, float]]],
        details: Mapping[int, sqlite3.Row],
    ) -> tuple[list[list[tuple[int, float]]], int]:
        all_pairs = [
            (query, details[cid]["text"])
            for query, live_fused in zip(queries, per_query_live_fused, strict=True)
            for cid, _ in live_fused
        ]
        scored_pairs = len(all_pairs)
        all_scores = (
            validate_scores(self.reranker.compute_score(all_pairs), scored_pairs)
            if all_pairs
            else []
        )
        per_query_ranked: list[list[tuple[int, float]]] = []
        offset = 0
        for live_fused in per_query_live_fused:
            n = len(live_fused)
            scores = all_scores[offset : offset + n]
            offset += n
            # Preserve fused order deterministically when reranker scores tie.
            per_query_ranked.append(
                [
                    (cid, score)
                    for _, (cid, score) in sorted(
                        enumerate(zip((cid for cid, _ in live_fused), scores, strict=True)),
                        key=lambda item: (item[1][1], -item[0]),
                        reverse=True,
                    )
                ]
            )
        return per_query_ranked, scored_pairs

    def retrieve_many_observed(
        self, queries: list[str], material_id: int | None = None
    ) -> RetrievalBatchResult:
        """Ranked hits plus thread-safe stage counts for every query in `queries`."""
        strategy, rerank, rerank_pool, top_k = _validate_runtime_params(
            self.strategy, self.rerank, self.rerank_pool, self.top_k
        )
        effective_pool = max(rerank_pool, top_k) if rerank else top_k
        score_kind: Literal["rrf", "rerank"] = "rerank" if rerank else "rrf"

        if not queries:
            return RetrievalBatchResult(
                hits=[],
                observation=RetrievalObservation(
                    channels=strategy.channels,
                    batch_size=0,
                    requested_k=top_k,
                    effective_pool=effective_pool,
                    reranked=rerank,
                    score_kind=score_kind,
                    per_query=(),
                    scored_pairs=0,
                ),
            )

        needs_embedder = "dense" in strategy.channels or "sparse" in strategy.channels
        if needs_embedder:
            dense_vecs, sparse_vecs = self._encode_queries(queries)
        else:
            dense_vecs = [[] for _ in queries]
            sparse_vecs = [{} for _ in queries]

        per_query_fused, per_query_channel_counts, details = self._run_channels(
            queries, dense_vecs, sparse_vecs, material_id, strategy, effective_pool
        )

        per_query_live_fused: list[list[tuple[int, float]]] = []
        for fused in per_query_fused:
            live_fused: list[tuple[int, float]] = []
            for chunk_id, score in fused:
                if chunk_id in details:
                    live_fused.append((chunk_id, score))
                else:  # removed between fusion and detail lookup — skip, don't crash
                    logger.debug("chunk %s vanished between fusion and detail lookup", chunk_id)
            per_query_live_fused.append(live_fused)

        if rerank:
            per_query_ranked, scored_pairs = self._rerank_live_pairs(
                queries, per_query_live_fused, details
            )
        else:
            per_query_ranked = per_query_live_fused
            scored_pairs = 0

        results: list[list[Hit]] = []
        per_query_obs: list[QueryObservation] = []
        for channel_counts, fused, live_fused, ranked in zip(
            per_query_channel_counts,
            per_query_fused,
            per_query_live_fused,
            per_query_ranked,
            strict=True,
        ):
            hits = [
                Hit(
                    chunk_id=chunk_id,
                    text=details[chunk_id]["text"],
                    filename=details[chunk_id]["filename"],
                    page=details[chunk_id]["page"],
                    heading_path=details[chunk_id]["heading_path"],
                    score=float(score),
                )
                for chunk_id, score in ranked[:top_k]
            ]
            logger.debug("top=%s", [(h.chunk_id, h.score) for h in hits])
            results.append(hits)
            per_query_obs.append(
                QueryObservation(
                    channel_counts=MappingProxyType(channel_counts),
                    fused_count=len(fused),
                    live_count=len(live_fused),
                    hit_count=len(hits),
                )
            )

        return RetrievalBatchResult(
            hits=results,
            observation=RetrievalObservation(
                channels=strategy.channels,
                batch_size=len(queries),
                requested_k=top_k,
                effective_pool=effective_pool,
                reranked=rerank,
                score_kind=score_kind,
                per_query=tuple(per_query_obs),
                scored_pairs=scored_pairs,
            ),
        )

    def retrieve_many(self, queries: list[str], material_id: int | None = None) -> list[list[Hit]]:
        """Ranked hits for every query in `queries`, sharing one store connection for
        channels and chunk details before releasing it ahead of any reranker pass."""
        return self.retrieve_many_observed(queries, material_id=material_id).hits

    def retrieve(self, query: str, material_id: int | None = None) -> list[Hit]:
        """Ranked hits for `query`; `material_id` scopes every channel to one material."""
        return self.retrieve_many([query], material_id=material_id)[0]


def search(
    subject: str,
    query: str,
    *,
    k: int | None = None,
    rerank: bool | None = None,
    material_id: int | None = None,
    embedder: _QueryEmbedder | None = None,
    reranker: _PairReranker | None = None,
    strategy: SearchStrategy | None = None,
) -> list[Hit]:
    """The raw retrieval path: query -> ranked hits, no LLM call, no provider needed,
    nothing written. Shared by `groundly search` and the MCP `search` tool."""
    from groundly.core.subject import Subject

    store = SubjectStore(Subject(subject).store_db_path)
    retriever = VectorRetriever(
        store, embedder=embedder, reranker=reranker, rerank=rerank, top_k=k, strategy=strategy
    )
    return retriever.retrieve(query, material_id=material_id)
