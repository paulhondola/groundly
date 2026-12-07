"""The vector retriever: bge-m3 dense + learned sparse + BM25, fused by reciprocal rank
fusion, then an optional cross-encoder rerank. `search()` is the zero-key shared function
behind `groundly search` and the MCP `search` tool."""

import logging
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import Protocol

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


class VectorRetriever:
    """dense + sparse + BM25 -> RRF -> optional cross-encoder rerank -> top_k hits.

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
    ) -> None:
        # rerank/top_k default from config (retrieval.*); explicit args override.
        if rerank is None or top_k is None:
            from groundly.core.config import load_settings

            settings = load_settings().retrieval
            rerank = settings.rerank if rerank is None else rerank
            top_k = settings.top_k if top_k is None else top_k
        self.store = store
        self.rerank = rerank
        self.rerank_pool = rerank_pool
        self.top_k = top_k
        self._embedder: _QueryEmbedder | None = embedder
        self._reranker: _PairReranker | None = reranker

    @property
    def embedder(self) -> _QueryEmbedder:
        if self._embedder is None:
            from groundly.llm.embeddings import shared_embedder

            self._embedder = shared_embedder()
        return self._embedder

    @property
    def reranker(self) -> _PairReranker:
        if self._reranker is None:
            from groundly.llm.rerank import shared_reranker

            self._reranker = shared_reranker()
        return self._reranker

    def retrieve_many(self, queries: list[str], material_id: int | None = None) -> list[list[Hit]]:
        """Ranked hits for every query in `queries`, sharing one store connection for
        channels and chunk details before releasing it ahead of any reranker pass."""
        if not queries:
            return []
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
        pool = max(self.rerank_pool, self.top_k) if self.rerank else self.top_k

        store_ctx = self.store.open() if hasattr(self.store, "open") else nullcontext(None)
        per_query_fused: list[list[tuple[int, float]]] = []
        with store_ctx:
            for query, dense, sparse in zip(queries, dense_vecs, sparse_vecs, strict=True):
                dense_ids = self.store.dense_search(dense, CHANNEL_K, material_id)
                sparse_ids = self.store.sparse_search(sparse, CHANNEL_K, material_id)
                bm25_ids = self.store.bm25_search(query, CHANNEL_K, material_id)
                logger.debug(
                    "channel hits: dense=%d sparse=%d bm25=%d",
                    len(dense_ids),
                    len(sparse_ids),
                    len(bm25_ids),
                )
                fused = rrf([dense_ids, sparse_ids, bm25_ids])[:pool]
                logger.debug("fused pool size=%d rerank=%s", len(fused), self.rerank)
                per_query_fused.append(fused)

            all_ids = sorted({doc_id for fused in per_query_fused for doc_id, _ in fused})
            details = (
                {row["chunk_id"]: row for row in self.store.chunk_details(all_ids)}
                if all_ids
                else {}
            )

        if self.rerank:
            per_query_live = [
                [cid for cid, _ in fused if cid in details] for fused in per_query_fused
            ]
            all_pairs = [
                (query, details[cid]["text"])
                for query, live_ids in zip(queries, per_query_live, strict=True)
                for cid in live_ids
            ]
            all_scores = (
                validate_scores(self.reranker.compute_score(all_pairs), len(all_pairs))
                if all_pairs
                else []
            )
            per_query_ranked: list[list[tuple[int, float]]] = []
            offset = 0
            for live_ids in per_query_live:
                n = len(live_ids)
                scores = all_scores[offset : offset + n]
                offset += n
                per_query_ranked.append(
                    sorted(zip(live_ids, scores, strict=True), key=lambda cs: cs[1], reverse=True)
                )
        else:
            per_query_ranked = per_query_fused

        results: list[list[Hit]] = []
        for ranked in per_query_ranked:
            hits: list[Hit] = []
            for chunk_id, score in ranked[: self.top_k]:
                row = details.get(chunk_id)
                if row is None:  # removed between fusion and detail lookup — skip, don't crash
                    logger.debug("chunk %s vanished between fusion and detail lookup", chunk_id)
                    continue
                hits.append(
                    Hit(
                        chunk_id=chunk_id,
                        text=row["text"],
                        filename=row["filename"],
                        page=row["page"],
                        heading_path=row["heading_path"],
                        score=float(score),
                    )
                )
            logger.debug("top=%s", [(h.chunk_id, h.score) for h in hits])
            results.append(hits)
        return results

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
) -> list[Hit]:
    """The raw retrieval path: query -> ranked hits, no LLM call, no provider needed,
    nothing written. Shared by `groundly search` and the MCP `search` tool."""
    from groundly.core.subject import Subject

    store = SubjectStore(Subject(subject).store_db_path)
    retriever = VectorRetriever(store, embedder=embedder, reranker=reranker, rerank=rerank, top_k=k)
    return retriever.retrieve(query, material_id=material_id)
