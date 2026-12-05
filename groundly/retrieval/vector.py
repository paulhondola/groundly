"""The vector retriever: bge-m3 dense + learned sparse + BM25, fused by reciprocal rank
fusion, then an optional cross-encoder rerank. `search()` is the zero-key shared function
behind `groundly search` and the MCP `search` tool."""

import logging
from contextlib import nullcontext

from groundly.core.store import SubjectStore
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


class VectorRetriever:
    """dense + sparse + BM25 -> RRF -> optional cross-encoder rerank -> top_k hits.

    `embedder`/`reranker` default to the lazily loaded bge-m3 / bge-reranker-v2-m3
    models; tests inject stubs."""

    def __init__(
        self,
        store: SubjectStore,
        embedder=None,
        reranker=None,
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
        self._embedder = embedder
        self._reranker = reranker

    @property
    def embedder(self):
        if self._embedder is None:
            from groundly.llm.embeddings import shared_embedder

            self._embedder = shared_embedder()
        return self._embedder

    @property
    def reranker(self):
        if self._reranker is None:
            from groundly.llm.rerank import shared_reranker

            self._reranker = shared_reranker()
        return self._reranker

    def retrieve_many(self, queries: list[str], material_id: int | None = None) -> list[list[Hit]]:
        """Ranked hits for every query in `queries`, sharing one store connection for
        channels and chunk details before releasing it ahead of any reranker pass."""
        if not queries:
            return []
        dense_vecs, sparse_vecs = self.embedder.encode(queries)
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
            all_scores = list(self.reranker.compute_score(all_pairs)) if all_pairs else []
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
    embedder=None,
    reranker=None,
) -> list[Hit]:
    """The raw retrieval path: query -> ranked hits, no LLM call, no provider needed,
    nothing written. Shared by `groundly search` and the MCP `search` tool."""
    from groundly.core.subject import Subject

    store = SubjectStore(Subject(subject).store_db_path)
    retriever = VectorRetriever(store, embedder=embedder, reranker=reranker, rerank=rerank, top_k=k)
    return retriever.retrieve(query, material_id=material_id)
