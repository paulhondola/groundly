"""Search orchestration: run channels, fuse with RRF, optional cross-encoder rerank."""

from groundly_contracts.rag import RagChunk, RagHit, RagHitExplain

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
    dense, sparse = embedder.encode([query])[0]
    return EncodedQuery(text=query, dense=dense, sparse=sparse)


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
    rankings: list[list[int]] = []
    channel_ranks: dict[str, dict[int, int]] = {}
    for channel in store.channels:
        ids = channel.search(store.conn, eq, CHANNEL_K)
        rankings.append(ids)
        if explain:
            channel_ranks[channel.name] = {cid: rank for rank, cid in enumerate(ids, 1)}

    pool = max(RERANK_POOL, k) if rerank else k
    fused = rrf(rankings, k=RRF_K)[:pool]
    resolved = store.chunks([cid for cid, _ in fused])

    live: list[tuple[int, int, float, tuple[str, str, RagChunk]]] = []
    for fused_rank, (chunk_id, fused_score) in enumerate(fused, 1):
        entry = resolved.get(chunk_id)
        if entry is not None:
            live.append((fused_rank, chunk_id, fused_score, entry))

    if rerank and live:
        pairs = [(query, entry[2].text) for _, _, _, entry in live]
        rerank_scores = validate_scores(reranker.compute_score(pairs), len(pairs))
        # Break equal reranker scores deterministically by fused order.
        ordered = [
            (fused_rank, chunk_id, fused_score, entry, r_score, r_score)
            for _, (fused_rank, chunk_id, fused_score, entry, r_score) in sorted(
                enumerate(
                    (fr, cid, fs, ent, rs)
                    for (fr, cid, fs, ent), rs in zip(live, rerank_scores, strict=True)
                ),
                key=lambda item: (item[1][4], -item[0]),
                reverse=True,
            )
        ][:k]
    else:
        ordered = [
            (fused_rank, chunk_id, fused_score, entry, fused_score, None)
            for fused_rank, chunk_id, fused_score, entry in live[:k]
        ]

    hits: list[RagHit] = []
    for fused_rank, chunk_id, fused_score, entry, score, rerank_score in ordered:
        source, relative_path, chunk = entry
        hit_explain = (
            RagHitExplain(
                channels={ch.name: channel_ranks[ch.name].get(chunk_id) for ch in store.channels},
                fused_score=fused_score,
                fused_rank=fused_rank,
                rerank_score=rerank_score,
            )
            if explain
            else None
        )
        hits.append(
            RagHit(
                source=source,
                relative_path=relative_path,
                sha256=chunk.sha256,
                page=chunk.page,
                heading_path=chunk.heading_path,
                text=chunk.text,
                score=score,
                explain=hit_explain,
            )
        )
    return hits
