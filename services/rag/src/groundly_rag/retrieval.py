"""Search orchestration: run channels, fuse with RRF, optional cross-encoder rerank."""

from dataclasses import dataclass

from groundly_contracts.rag import RagChunk, RagHit, RagHitExplain
from groundly_telemetry import traced

from groundly_rag.channels import EncodedQuery
from groundly_rag.embedder import Embedder
from groundly_rag.index_store import IndexStore
from groundly_rag.reranker import Reranker, validate_scores

CHANNEL_K = 50  # candidates pulled per channel before fusion
RRF_K = 60  # standard reciprocal-rank-fusion constant
RERANK_POOL = 12  # minimum fused candidates passed to the cross-encoder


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


def encode_query(embedder: Embedder, query: str) -> EncodedQuery:
    """Encode a query once into its dense and sparse representations."""
    with traced("encode query") as span:
        dense, sparse = embedder.encode([query])[0]
        span.set_attribute("groundly.count", len(sparse))
        return EncodedQuery(text=query, dense=dense, sparse=sparse)


@dataclass
class _Candidate:
    chunk_id: int
    source: str
    relative_path: str
    chunk: RagChunk
    ranking_text: str
    fused_rank: int
    fused_score: float
    rerank_score: float | None = None

    @property
    def score(self) -> float:
        return self.fused_score if self.rerank_score is None else self.rerank_score


def search(
    store: IndexStore,
    embedder: Embedder,
    reranker: Reranker,
    query: str,
    k: int,
    *,
    explain: bool = False,
    rerank: bool = True,
    encoded: EncodedQuery | None = None,
) -> list[RagHit]:
    """Run every channel at depth CHANNEL_K, fuse with RRF, optionally rerank, return top k."""
    if k <= 0:
        return []
    eq = encoded if encoded is not None else encode_query(embedder, query)
    pool = max(RERANK_POOL, k) if rerank else k
    # Replacing a file can reuse chunk ids. All ranks and the passages they describe
    # must come from one WAL snapshot. Release it before running the cross-encoder.
    with store.conn:
        store.conn.execute("BEGIN")
        rankings: dict[str, list[int]] = {}
        for ch in store.channels:
            with traced(f"channel {ch.name}") as ch_span:
                ids = ch.search(store.conn, eq, CHANNEL_K)
                ch_span.set_attribute("groundly.count", len(ids))
                rankings[ch.name] = ids
        with traced("fuse") as fuse_span:
            fused = rrf(list(rankings.values()))[:pool]
            fuse_span.set_attribute("groundly.count", len(fused))
        candidate_ids = [cid for cid, _ in fused]
        resolved = store.chunks(candidate_ids)
        ranking_map = store.ranking_texts(list(resolved))

    candidates = [
        _Candidate(
            cid,
            *resolved[cid],
            ranking_map.get(cid, resolved[cid][2].text),
            rank,
            score,
        )
        for rank, (cid, score) in enumerate(fused, 1)
        if cid in resolved
    ]
    if rerank and candidates:
        with traced("rerank", count=len(candidates)):
            pairs = [(query, c.ranking_text) for c in candidates]
            scores = validate_scores(reranker.compute_score(pairs), len(pairs))
            for candidate, score in zip(candidates, scores, strict=True):
                candidate.rerank_score = score
            # Stable sort keeps fused order on equal reranker scores.
            candidates.sort(key=lambda c: c.score, reverse=True)

    channel_ranks = (
        {name: {cid: rank for rank, cid in enumerate(ids, 1)} for name, ids in rankings.items()}
        if explain
        else {}
    )
    hits: list[RagHit] = []
    for c in candidates[:k]:
        details = None
        if explain:
            details = RagHitExplain(
                channels={name: ranks.get(c.chunk_id) for name, ranks in channel_ranks.items()},
                fused_score=c.fused_score,
                fused_rank=c.fused_rank,
                rerank_score=c.rerank_score,
            )
        hits.append(
            RagHit(
                source=c.source,
                relative_path=c.relative_path,
                sha256=c.chunk.sha256,
                page=c.chunk.page,
                heading_path=c.chunk.heading_path,
                text=c.chunk.text,
                handle=c.chunk.handle,
                score=c.score,
                explain=details,
            )
        )
    return hits
