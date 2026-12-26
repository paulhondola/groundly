"""Search orchestration: run channels, fuse their rankings, optional cross-encoder rerank."""

import json
import sqlite3
from collections.abc import Collection, Sequence
from contextlib import nullcontext
from dataclasses import dataclass

from groundly_contracts.api import FusedPlace
from groundly_contracts.rag import RagChunk, RagHit, RagHitExplain, RelativeFile
from groundly_telemetry import traced

from groundly_rag import profiles
from groundly_rag.channels import EncodedQuery
from groundly_rag.embedder import Embedder
from groundly_rag.fusion import METHODS
from groundly_rag.fusion.base import Ranking
from groundly_rag.index_store import IndexStore
from groundly_rag.profiles import Profile
from groundly_rag.reranker import Reranker, validate_scores

# Queries scored per reranker call. The scoring lock is free between groups, so other searches
# take their turn instead of waiting for a whole batch.
RERANK_GROUP = 8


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
    fusion: str,
    span=traced,
) -> tuple[dict[str, Ranking], list[_Candidate]]:
    """The ranking of every channel in `channels`, in the index's order, and the fused passages,
    read inside the caller's snapshot."""
    rankings: dict[str, Ranking] = {}
    for ch in [ch for ch in store.channels if ch.name in channels]:
        with span(f"channel {ch.name}") as ch_span:
            ranking = ch.search(store.conn, eq, depth, filtered)
            if ch_span:
                ch_span.set_attribute("groundly.count", len(ranking))
            rankings[ch.name] = ranking
    with span("fuse") as fuse_span:
        fused = METHODS[fusion](list(rankings.values()))[:pool]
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
    profile: Profile | None = None,
    leave_out: Sequence[RelativeFile] = (),
) -> list[RagHit]:
    """Search with a profile's channels, depth, fusion method and pool, the default profile's
    without one; optionally rerank, return top k."""
    if k <= 0:
        return []
    used = profile if profile is not None else profiles.find(None)
    eq = encoded if encoded is not None else encode_query(embedder, query)
    pool = used.rerank_pool(k, rerank) or k
    # Replacing a file can reuse chunk ids. All ranks and the passages they describe
    # must come from one WAL snapshot. Release it before running the cross-encoder.
    with store.conn:
        store.conn.execute("BEGIN")
        rankings, candidates = _candidates(
            store,
            eq,
            pool,
            _leave_out(store.conn, leave_out),
            used.channels,
            used.depth,
            used.fusion,
        )
    if rerank:
        _rerank(reranker, [(query, candidates)])

    channel_ranks = (
        {
            name: {cid: place for place, (cid, _) in enumerate(ranking, 1)}
            for name, ranking in rankings.items()
        }
        if explain
        else {}
    )
    # Every other method over the same lists. A place counts in the method's whole list.
    other_places = (
        {
            name: {
                cid: FusedPlace(score=score, rank=rank)
                for rank, (cid, score) in enumerate(method(list(rankings.values())), 1)
            }
            for name, method in METHODS.items()
            if name != used.fusion
        }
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
                other_methods={name: places[c.chunk_id] for name, places in other_places.items()},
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
    fusion: str,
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
                _candidates(
                    store, eq, k, filtered, channels, depth, fusion, lambda _: nullcontext()
                )[1]
                for eq in eqs
            ]
    if rerank:
        _rerank(reranker, list(zip(queries, found, strict=True)))
    return [[_hit(c) for c in candidates[:k]] for candidates in found]
