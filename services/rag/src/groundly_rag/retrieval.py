"""Search orchestration: run channels, fuse with RRF, resolve chunks and optional explain."""

from groundly_contracts.rag import RagHit, RagHitExplain

from groundly_rag.channels import EncodedQuery
from groundly_rag.embedder import Embedder
from groundly_rag.index_store import IndexStore

CHANNEL_K = 50  # candidates pulled per channel before fusion
RRF_K = 60  # standard reciprocal-rank-fusion constant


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
    query: str,
    k: int,
    *,
    explain: bool = False,
    encoded: EncodedQuery | None = None,
) -> list[RagHit]:
    """Run every channel at depth CHANNEL_K, fuse with RRF, take top k, resolve with store."""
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

    fused = rrf(rankings, k=RRF_K)[:k]
    resolved = store.chunks([cid for cid, _ in fused])

    hits: list[RagHit] = []
    for fused_rank, (chunk_id, fused_score) in enumerate(fused, 1):
        entry = resolved.get(chunk_id)
        if entry is None:
            continue
        source, relative_path, chunk = entry
        hit_explain = (
            RagHitExplain(
                channels={ch.name: channel_ranks[ch.name].get(chunk_id) for ch in store.channels},
                fused_score=fused_score,
                fused_rank=fused_rank,
                rerank_score=None,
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
                score=fused_score,
                explain=hit_explain,
            )
        )
    return hits
