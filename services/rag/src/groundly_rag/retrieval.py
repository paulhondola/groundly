"""Search orchestration: run channels, fuse with RRF, optional cross-encoder rerank."""

import json
import sqlite3
from collections.abc import Collection, Sequence
from contextlib import nullcontext
from dataclasses import dataclass

from groundly_contracts.rag import RagChunk, RagHit, RagHitExplain, RelativeFile
from groundly_telemetry import traced

from groundly_rag.channels import EncodedQuery
from groundly_rag.embedder import Embedder
from groundly_rag.index_store import IndexStore
from groundly_rag.reranker import Reranker, validate_scores

CHANNEL_K = 50  # candidates pulled per channel before fusion
RRF_K = 60  # standard reciprocal-rank-fusion constant
RERANK_POOL = 12  # minimum fused candidates passed to the cross-encoder
# Queries scored per reranker call. The scoring lock is free between groups, so other searches
# take their turn instead of waiting for a whole batch.
RERANK_GROUP = 8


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


def _leave_out(conn: sqlite3.Connection, files: Sequence[RelativeFile]) -> bool:
    """Put the passages of `files` in `temp.left_out`, inside the caller's snapshot. False when
    the index holds none, so the channels run unfiltered. One bound JSON value holds every name:
    a value per name exceeds SQLite's limit on large courses."""
    if not files:
        return False
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS left_out(chunk_id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM temp.left_out")
    names = [(f.source, f.relative_path) for f in files]
    found = conn.execute(
        "INSERT OR IGNORE INTO temp.left_out "
        "SELECT c.id FROM json_each(?) AS j CROSS JOIN chunks AS c "
        "ON c.source = j.value ->> 0 AND c.relative_path = j.value ->> 1",
        (json.dumps(names, ensure_ascii=False),),
    )
    return found.rowcount > 0


def _candidates(
    store: IndexStore,
    eq: EncodedQuery,
    pool: int,
    filtered: bool,
    channels: Collection[str],
    depth: int,
    span=traced,
) -> tuple[dict[str, list[int]], list[_Candidate]]:
    """The ranking of every channel in `channels`, in the index's order, and the fused passages,
    read inside the caller's snapshot."""
    rankings: dict[str, list[int]] = {}
    for ch in [ch for ch in store.channels if ch.name in channels]:
        with span(f"channel {ch.name}") as ch_span:
            ids = ch.search(store.conn, eq, depth, filtered)
            if ch_span:
                ch_span.set_attribute("groundly.count", len(ids))
            rankings[ch.name] = ids
    with span("fuse") as fuse_span:
        fused = rrf(list(rankings.values()))[:pool]
        if fuse_span:
            fuse_span.set_attribute("groundly.count", len(fused))
    resolved = store.chunks([cid for cid, _ in fused])
    ranking_map = store.ranking_texts(list(resolved))
    return rankings, [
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


def _rerank(reranker: Reranker, batches: list[tuple[str, list[_Candidate]]]) -> None:
    """Score each query's candidates, RERANK_GROUP queries per scoring call, then order each
    query's own list."""
    count = sum(len(candidates) for _, candidates in batches)
    if not count:
        return
    with traced("rerank", count=count):
        for start in range(0, len(batches), RERANK_GROUP):
            group = batches[start : start + RERANK_GROUP]
            pairs = [(query, c.ranking_text) for query, candidates in group for c in candidates]
            if not pairs:
                continue
            scores = validate_scores(reranker.compute_score(pairs), len(pairs))
            scored = [c for _, candidates in group for c in candidates]
            for candidate, score in zip(scored, scores, strict=True):
                candidate.rerank_score = score
        for _, candidates in batches:
            # Stable sort keeps fused order on equal reranker scores.
            candidates.sort(key=lambda c: c.score, reverse=True)


def _hit(c: _Candidate, explain: RagHitExplain | None = None) -> RagHit:
    return RagHit(
        source=c.source,
        relative_path=c.relative_path,
        sha256=c.chunk.sha256,
        page=c.chunk.page,
        heading_path=c.chunk.heading_path,
        text=c.chunk.text,
        handle=c.chunk.handle,
        score=c.score,
        explain=explain,
    )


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
    leave_out: Sequence[RelativeFile] = (),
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
        rankings, candidates = _candidates(
            store,
            eq,
            pool,
            _leave_out(store.conn, leave_out),
            [ch.name for ch in store.channels],
            CHANNEL_K,
        )
    if rerank:
        _rerank(reranker, [(query, candidates)])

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
        hits.append(_hit(c, details))
    return hits


def encode_queries(embedder: Embedder, queries: list[str]) -> list[EncodedQuery]:
    """Encode a batch of queries in one embedder call."""
    return [
        EncodedQuery(text=query, dense=dense, sparse=sparse)
        for query, (dense, sparse) in zip(queries, embedder.encode(queries), strict=True)
    ]


def search_many(
    store: IndexStore,
    embedder: Embedder,
    reranker: Reranker,
    queries: list[str],
    k: int,
    *,
    channels: Collection[str],
    depth: int,
    rerank: bool,
    encoded: list[EncodedQuery] | None = None,
    leave_out: Sequence[RelativeFile] = (),
) -> list[list[RagHit]]:
    """Search many queries with the caller's settings, keeping `k` fused passages of each: one
    encode, one snapshot for all of them, reranked in groups."""
    if k <= 0:
        return [[] for _ in queries]
    eqs = encoded if encoded is not None else encode_queries(embedder, queries)
    with store.conn:
        store.conn.execute("BEGIN")
        filtered = _leave_out(store.conn, leave_out)
        with traced("channels", count=len(queries)):
            # No span per query: a batch holds up to 150 of them.
            found = [
                _candidates(store, eq, k, filtered, channels, depth, lambda _: nullcontext())[1]
                for eq in eqs
            ]
    if rerank:
        _rerank(reranker, list(zip(queries, found, strict=True)))
    return [[_hit(c) for c in candidates[:k]] for candidates in found]
