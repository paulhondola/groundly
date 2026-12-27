import math
from types import SimpleNamespace

import pytest
import sqlite_vec
from groundly_contracts.rag import RagFile, RelativeFile
from groundly_rag import profiles
from groundly_rag.channels import (
    CHANNELS,
    Bm25Channel,
    DenseChannel,
    EncodedQuery,
    SparseChannel,
)
from groundly_rag.chunking import Passage, SourceSpan
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.embedding.embeddings import ModelOutputError
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.fusion import METHODS
from groundly_rag.index_store import IndexStore
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelStore
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.profiles import CHANNEL_K, RERANK_POOL
from groundly_rag.reranker import BgeReranker, OverlapReranker
from groundly_rag.retrieval import search, search_many
from groundly_rag.spool import stage_vectors

A, B = "a" * 64, "b" * 64


def _ids(ranking):
    return [cid for cid, _ in ranking]


def _chunks(*texts, page=1):
    return [ChunkData(text=t, heading_path="1 Processes", page=page, token_count=5) for t in texts]


def test_constants_match_v1():
    assert (CHANNEL_K, RERANK_POOL) == (50, 12)


def test_dense_only_search_keeps_the_order_the_store_had(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db", channels=(DenseChannel(),))
    a = _chunks("round-robin gives a fixed time quantum", page=2)
    b = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("lec", "L/01.pdf", A, a + b, emb.encode([c.text for c in a + b]))

    q_dense, _ = emb.encode(["circular wait"])[0]
    raw_ids = [
        r[0]
        for r in store.conn.execute(
            "SELECT chunk_id FROM vectors WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (sqlite_vec.serialize_float32(q_dense), 2),
        ).fetchall()
    ]
    resolved = store.chunks(raw_ids)
    expected = [(resolved[cid][0], resolved[cid][1], resolved[cid][2].text) for cid in raw_ids]

    hits = search(store, emb, OverlapReranker(), "circular wait", k=2, rerank=False)
    assert [(h.source, h.relative_path, h.text) for h in hits] == expected
    assert (hits[0].source, hits[0].relative_path, hits[0].page) == ("lec", "L/01.pdf", 3)
    assert hits[0].score == pytest.approx(1 / 61)

    store.replace_file("lec", "L/01.pdf", B, a, emb.encode([a[0].text]))
    [hit] = search(store, emb, OverlapReranker(), "x", k=10, rerank=False)
    assert hit.sha256 == B
    store.close()


class _StubChannel:
    ddl: tuple[str, ...] = ()

    def __init__(self, name: str, ranking: list[int]) -> None:
        self.name = name
        self._ranking = ranking

    def write(self, conn, chunk_id, text, encoded) -> None:
        pass

    def delete(self, conn, chunk_ids) -> None:
        pass

    def search(self, conn, query, k, filtered=False) -> list[tuple[int, float]]:
        return [(cid, -float(place)) for place, cid in enumerate(self._ranking[:k])]


class _CountingEmbedder(HashEmbedder):
    def __init__(self) -> None:
        self.calls = 0

    def encode(self, texts: list[str]):
        self.calls += 1
        return super().encode(texts)


def test_explain_reports_each_channel_rank_and_the_fused_rank(tmp_path):
    emb = HashEmbedder()
    channels = (_StubChannel("dense", [1, 2, 3]), _StubChannel("sparse", [3, 1]))
    store = IndexStore(tmp_path / "index.db", channels=channels)
    chunks = _chunks("first chunk", "second chunk", "third chunk", page=1)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    counter = _CountingEmbedder()
    hits = search(store, counter, OverlapReranker(), "query", k=10, explain=True, rerank=False)
    assert counter.calls == 1
    assert [h.text for h in hits] == ["first chunk", "third chunk", "second chunk"]

    assert hits[0].score == pytest.approx(1 / 61 + 1 / 62)
    assert hits[0].explain is not None
    assert hits[0].explain.channels == {"dense": 1, "sparse": 2}
    assert hits[0].explain.fused_rank == 1
    assert hits[0].explain.fused_score == pytest.approx(1 / 61 + 1 / 62)
    assert hits[0].explain.rerank_score is None

    assert hits[1].explain is not None
    assert hits[1].explain.channels == {"dense": 3, "sparse": 1}
    assert hits[1].explain.fused_rank == 2
    assert hits[1].explain.fused_score == pytest.approx(1 / 63 + 1 / 61)

    assert hits[2].explain is not None
    assert hits[2].explain.channels == {"dense": 2, "sparse": None}
    assert hits[2].explain.fused_rank == 3
    assert hits[2].explain.fused_score == pytest.approx(1 / 62)
    store.close()


def test_explain_is_absent_unless_asked(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    default_hits = search(store, emb, OverlapReranker(), "circular wait", k=5)
    false_hits = search(store, emb, OverlapReranker(), "circular wait", k=5, explain=False)
    assert default_hits and all(h.explain is None for h in default_hits)
    assert false_hits and all(h.explain is None for h in false_hits)
    store.close()


def test_sparse_channel_ranks_by_weighted_overlap(tmp_path):
    store = IndexStore(tmp_path / "index.db", channels=(SparseChannel(),))
    zero_dense = [0.0] * EMBEDDING_DIM
    chunks = _chunks("first", "second", "third", page=1)
    encoded = [
        (zero_dense, {1: 0.5}),
        (zero_dense, {1: 0.1, 2: 0.9}),
        (zero_dense, {3: 1.0}),
    ]
    store.replace_file("lec", "L/01.pdf", A, chunks, encoded)

    eq = EncodedQuery(text="q", dense=zero_dense, sparse={1: 1.0, 2: 1.0})
    assert _ids(SparseChannel().search(store.conn, eq, k=10)) == [2, 1]
    assert _ids(SparseChannel().search(store.conn, eq, k=1)) == [2]
    assert SparseChannel().search(store.conn, eq, k=0) == []
    assert (
        SparseChannel().search(
            store.conn, EncodedQuery(text="empty", dense=zero_dense, sparse={}), k=10
        )
        == []
    )

    store.replace_file("lec", "L/01.pdf", B, chunks[:1], [(zero_dense, {1: 0.25})])
    assert _ids(SparseChannel().search(store.conn, eq, k=10)) == [1]
    assert store.conn.execute("SELECT chunk_id, weight FROM sparse_terms").fetchall() == [(1, 0.25)]

    store.replace_file("lec", "L/01.pdf", None, [], [])
    assert store.conn.execute("SELECT COUNT(*) FROM sparse_terms").fetchone()[0] == 0
    store.close()


def _python_sparse_rank(
    chunk_maps: dict[int, dict[int, float]], query_weights: dict[int, float], k: int
) -> list[int]:
    scored: list[tuple[float, int]] = []
    for cid, cmap in chunk_maps.items():
        score = sum(cmap.get(tid, 0.0) * qw for tid, qw in query_weights.items())
        if score > 0.0:
            scored.append((score, cid))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [cid for _, cid in scored[:k]]


def test_sparse_values_and_json_paths_rank_identically(tmp_path):
    store = IndexStore(tmp_path / "index.db", channels=(SparseChannel(),))
    zero_dense = [0.0] * EMBEDDING_DIM
    chunk_specs = [
        ("c1", {1: 0.8, 2: 0.2}),
        ("c2", {451: 0.9, 10: 0.1}),
        ("c3", {1: 0.3, 2: 0.4, 3: 0.5, 450: 0.6}),
        ("c4", {200: 0.7, 300: 0.8, 451: 0.2}),
        ("c5", {999: 1.0}),
    ]
    chunks = _chunks(*(text for text, _ in chunk_specs), page=1)
    encoded = [(zero_dense, weights) for _, weights in chunk_specs]
    store.replace_file("lec", "L/01.pdf", A, chunks, encoded)
    chunk_maps = {cid: weights for cid, (_, weights) in enumerate(chunk_specs, start=1)}

    small_query = {1: 1.0, 2: 2.0, 3: 0.5}
    large_query = {tid: 0.01 + (tid % 7) * 0.13 for tid in range(1, 452)}
    boundary_query = {tid: 0.01 + (tid % 5) * 0.11 for tid in range(1, 451)}

    for query_weights in (small_query, boundary_query, large_query):
        eq = EncodedQuery(text="q", dense=zero_dense, sparse=query_weights)
        got = _ids(SparseChannel().search(store.conn, eq, k=10))
        assert got == _python_sparse_rank(chunk_maps, query_weights, k=10)
    store.close()


def test_two_way_rrf_fuses_dense_and_sparse_channels(tmp_path):
    def basis(idx: int) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        v[idx] = 1.0
        return v

    mapping = {
        "dense-top": (basis(0), {10: 0.1}),
        "both-mid": (basis(1), {10: 0.5}),
        "sparse-top": (basis(2), {10: 1.0}),
        "query": ([0.9, 0.4, 0.1] + [0.0] * (EMBEDDING_DIM - 3), {10: 1.0}),
    }

    class _StubEmbedder:
        def encode(self, texts: list[str]):
            return [mapping[t] for t in texts]

    emb = _StubEmbedder()
    store = IndexStore(tmp_path / "index.db", channels=(DenseChannel(), SparseChannel()))
    chunks = _chunks("dense-top", "both-mid", "sparse-top", page=1)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    hits = search(store, emb, OverlapReranker(), "query", k=3, explain=True, rerank=False)
    # Dense ranks: 1=dense-top, 2=both-mid, 3=sparse-top.
    # Sparse ranks: 1=sparse-top, 2=both-mid, 3=dense-top.
    # RRF(dense-top) = 1/61 + 1/63 == RRF(sparse-top) = 1/63 + 1/61 > RRF(both-mid) = 2/62.
    by_text = {h.text: h for h in hits}
    assert by_text["dense-top"].explain is not None
    assert by_text["dense-top"].explain.channels == {"dense": 1, "sparse": 3}
    assert by_text["both-mid"].explain is not None
    assert by_text["both-mid"].explain.channels == {"dense": 2, "sparse": 2}
    assert by_text["sparse-top"].explain is not None
    assert by_text["sparse-top"].explain.channels == {"dense": 3, "sparse": 1}
    assert by_text["dense-top"].score == pytest.approx(1 / 61 + 1 / 63)
    assert by_text["both-mid"].score == pytest.approx(2 / 62)
    assert [h.text for h in hits] == ["dense-top", "sparse-top", "both-mid"]
    store.close()


def test_bm25_finds_an_exact_term_the_vectors_miss(tmp_path):
    flat_dense = [1.0] + [0.0] * (EMBEDDING_DIM - 1)

    class _BlindEmbedder:
        def encode(self, texts: list[str]):
            return [(flat_dense, {}) for _ in texts]

    emb = _BlindEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = _chunks(
        "general overview of scheduling", "exact token pthread_mutex_timedlock semantics"
    )
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    eq = EncodedQuery(text="pthread_mutex_timedlock", dense=flat_dense, sparse={})
    assert _ids(Bm25Channel().search(store.conn, eq, k=10)) == [2]
    assert Bm25Channel().search(store.conn, eq, k=0) == []

    hits = search(
        store, emb, OverlapReranker(), "pthread_mutex_timedlock", k=2, explain=True, rerank=False
    )
    assert hits[0].text == "exact token pthread_mutex_timedlock semantics"
    assert hits[0].explain is not None
    assert hits[0].explain.channels["bm25"] == 1
    store.close()


@pytest.mark.parametrize(
    "q",
    [
        '"',
        'a"b',
        "x*",
        "NEAR(a b)",
        "-deadlock",
        "AND OR NOT",
        "!!!",
        "   ",
        "deadlock\x00wait",
        "\x00",
    ],
)
def test_bm25_treats_query_syntax_as_literal_text(tmp_path, q):
    store = IndexStore(tmp_path / "index.db", channels=(Bm25Channel(),))
    zero_dense = [0.0] * EMBEDDING_DIM
    chunks = _chunks("deadlock circular wait", "xenon gas")
    store.replace_file("lec", "L/01.pdf", A, chunks, [(zero_dense, {}), (zero_dense, {})])

    hits = Bm25Channel().search(store.conn, EncodedQuery(text=q, dense=zero_dense, sparse={}), k=10)
    assert isinstance(hits, list)
    if q in ("   ", "!!!", "x*"):
        assert hits == []
    if q in ("-deadlock", "deadlock\x00wait"):
        assert _ids(hits) == [1]
    store.close()


def test_replacing_a_file_removes_its_old_text_from_bm25(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    zero_dense = [0.0] * EMBEDDING_DIM
    old_chunks = _chunks("old unique_alpha_term")
    store.replace_file("lec", "L/01.pdf", A, old_chunks, emb.encode([c.text for c in old_chunks]))

    assert _ids(
        Bm25Channel().search(
            store.conn, EncodedQuery(text="unique_alpha_term", dense=zero_dense, sparse={}), k=10
        )
    ) == [1]

    new_chunks = _chunks("new unique_beta_term")
    store.replace_file("lec", "L/01.pdf", B, new_chunks, emb.encode([c.text for c in new_chunks]))

    assert (
        Bm25Channel().search(
            store.conn, EncodedQuery(text="unique_alpha_term", dense=zero_dense, sparse={}), k=10
        )
        == []
    )
    assert _ids(
        Bm25Channel().search(
            store.conn, EncodedQuery(text="unique_beta_term", dense=zero_dense, sparse={}), k=10
        )
    ) == [1]

    store.replace_file("lec", "L/01.pdf", None, [], [])
    assert (
        Bm25Channel().search(
            store.conn, EncodedQuery(text="unique_beta_term", dense=zero_dense, sparse={}), k=10
        )
        == []
    )
    store.close()


def test_three_channels_fuse_with_v1_tie_break(tmp_path):
    assert [ch.name for ch in CHANNELS] == ["dense", "sparse", "bm25"]

    def basis(idx: int) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        v[idx] = 1.0
        return v

    c1_text = "zephyr pad1 pad2"
    c2_text = "zephyr zephyr"
    c3_text = "zephyr pad3 pad4 pad5 pad6"
    c4_text = "unrelated chunk"
    mapping = {
        c1_text: (basis(2), {10: 1.0}),  # dense=3, sparse=1, bm25=2 -> {1, 2, 3}
        c2_text: (basis(1), {10: 0.1}),  # dense=2, sparse=3, bm25=1 -> {1, 2, 3}
        c3_text: (basis(0), {10: 0.5}),  # dense=1, sparse=2, bm25=3 -> {1, 2, 3}
        c4_text: (basis(3), {10: 0.05}),  # dense=4, sparse=4, bm25=None
        "zephyr": ([0.9, 0.4, 0.2, 0.05] + [0.0] * (EMBEDDING_DIM - 4), {10: 1.0}),
    }

    class _StubEmbedder:
        def encode(self, texts: list[str]):
            return [mapping[t] for t in texts]

    emb = _StubEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = _chunks(c1_text, c2_text, c3_text, c4_text, page=1)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    hits = search(store, emb, OverlapReranker(), "zephyr", k=4, explain=True, rerank=False)
    by_text = {h.text: h for h in hits}
    assert by_text[c1_text].explain is not None
    assert by_text[c1_text].explain.channels == {"dense": 3, "sparse": 1, "bm25": 2}
    assert by_text[c2_text].explain is not None
    assert by_text[c2_text].explain.channels == {"dense": 2, "sparse": 3, "bm25": 1}
    assert by_text[c3_text].explain is not None
    assert by_text[c3_text].explain.channels == {"dense": 1, "sparse": 2, "bm25": 3}
    assert by_text[c4_text].explain is not None
    assert by_text[c4_text].explain.channels == {"dense": 4, "sparse": 4, "bm25": None}

    tied_score = 1 / 61 + 1 / 62 + 1 / 63
    assert by_text[c1_text].score == pytest.approx(tied_score)
    assert by_text[c2_text].score == pytest.approx(tied_score)
    assert by_text[c3_text].score == pytest.approx(tied_score)
    # Tied RRF scores & vote counts (3 each) break by lowest chunk id, not dense-channel order.
    assert [h.text for h in hits] == [c1_text, c2_text, c3_text, c4_text]
    store.close()


class _CountingReranker:
    def __init__(self, scores=None, *, fail: bool = False) -> None:
        self.scores = scores
        self.fail = fail
        self.calls = 0
        self.pairs: list[tuple[str, str]] | None = None

    def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]:
        self.calls += 1
        if self.fail:
            raise AssertionError("reranker must not be called")
        self.pairs = pairs
        if callable(self.scores):
            return self.scores(pairs)
        return self.scores if self.scores is not None else [0.0] * len(pairs)


def _deadlock_store(tmp_path):
    flat_dense = [1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2)

    class _NearEmbedder:
        def encode(self, texts: list[str]):
            return [(flat_dense, {1: 1.0}) for _ in texts]

    emb = _NearEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = [
        ChunkData("deadlock requires mutual exclusion", "Intro > Deadlocks", 1, 5),
        ChunkData("semaphores synchronize threads", "Intro > Sync", 2, 4),
        ChunkData("deadlock circular wait", "Intro > Deadlocks", 3, 4),
    ]
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))
    return store, emb


def test_vector_retriever_reranker_skipped_when_rerank_false(tmp_path):
    store, emb = _deadlock_store(tmp_path)
    reranker = _CountingReranker(fail=True)
    hits = search(store, emb, reranker, "deadlock", k=8, explain=True, rerank=False)
    assert reranker.calls == 0
    assert [h.text for h in hits] == [
        "deadlock circular wait",
        "deadlock requires mutual exclusion",
        "semaphores synchronize threads",
    ]
    assert hits[0].explain is not None
    assert hits[0].explain.rerank_score is None
    assert hits[0].score == pytest.approx(hits[0].explain.fused_score)
    store.close()


def test_vector_retriever_reranks_when_enabled(tmp_path):
    store, emb = _deadlock_store(tmp_path)
    reranker = _CountingReranker(
        scores=lambda pairs: [3.0 if "semaphores" in text else 0.5 for _, text in pairs]
    )
    hits = search(store, emb, reranker, "deadlock", k=8, explain=True, rerank=True)
    assert reranker.calls == 1
    assert hits[0].text == "semaphores synchronize threads"
    assert hits[0].score == pytest.approx(3.0)
    assert hits[0].explain is not None
    assert hits[0].explain.fused_rank == 3
    assert hits[0].explain.rerank_score == pytest.approx(3.0)
    store.close()


def test_tied_reranker_scores_preserve_fused_order(tmp_path):
    store, emb = _deadlock_store(tmp_path)
    fused_order = [
        h.text
        for h in search(store, emb, _CountingReranker(fail=True), "deadlock", k=8, rerank=False)
    ]
    reranker = _CountingReranker(scores=[2.5, 2.5, 2.5])
    hits = search(store, emb, reranker, "deadlock", k=8, rerank=True)
    assert [(h.text, h.score) for h in hits] == [(text, 2.5) for text in fused_order]
    store.close()


def test_rerank_pool_is_12_and_high_top_k_not_truncated(tmp_path):
    assert RERANK_POOL == 12
    flat_dense = [1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2)

    class _NearEmbedder:
        def encode(self, texts: list[str]):
            return [(flat_dense, {1: 1.0}) for _ in texts]

    emb = _NearEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = _chunks(*(f"deadlock item {i}" for i in range(20)), page=1)
    store.replace_file("lec", "L/bulk.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    skip_reranker = _CountingReranker(fail=True)
    unreranked = search(store, emb, skip_reranker, "deadlock", k=20, rerank=False)
    assert len(unreranked) == 20
    assert skip_reranker.calls == 0

    low_k_reranker = _CountingReranker(scores=lambda pairs: [float(i) for i in range(len(pairs))])
    low_k = search(store, emb, low_k_reranker, "deadlock", k=5, rerank=True)
    assert len(low_k) == 5
    assert low_k_reranker.calls == 1
    assert low_k_reranker.pairs is not None and len(low_k_reranker.pairs) == 12

    high_k_reranker = _CountingReranker(scores=lambda pairs: [float(i) for i in range(len(pairs))])
    high_k = search(store, emb, high_k_reranker, "deadlock", k=15, rerank=True)
    assert len(high_k) == 15
    assert high_k_reranker.calls == 1
    assert high_k_reranker.pairs is not None and len(high_k_reranker.pairs) == 15
    store.close()


def test_empty_store_skips_reranker_and_records_zero_scored_pairs(tmp_path):
    store = IndexStore(tmp_path / "index.db")
    reranker = _CountingReranker(fail=True)
    assert search(store, HashEmbedder(), reranker, "deadlock", k=8, rerank=True) == []
    assert reranker.calls == 0
    store.close()


@pytest.mark.parametrize(
    "bad_scores",
    [
        # short
        [1.0, 2.0],
        # extra
        [1.0, 2.0, 3.0, 4.0],
        # scalar when len(pairs) > 1
        1.0,
        # non-finite (NaN / inf / -inf)
        [1.0, float("nan"), 2.0],
        [1.0, float("inf"), 2.0],
        [1.0, float("-inf"), 2.0],
        # non-numeric / bool
        [True, False, True],
        ["1.0", "2.0", "3.0"],
    ],
)
def test_vector_retriever_rejects_malformed_reranker_scores_without_fallback(tmp_path, bad_scores):
    store, emb = _deadlock_store(tmp_path)
    reranker = _CountingReranker(scores=bad_scores)
    with pytest.raises(ModelOutputError):
        search(store, emb, reranker, "deadlock", k=8, rerank=True)
    store.close()


def test_a_chunk_vanishing_before_rerank_does_not_shift_scores_onto_others(tmp_path, monkeypatch):
    store, emb = _deadlock_store(tmp_path)
    real_chunks = store.chunks
    monkeypatch.setattr(
        store, "chunks", lambda ids: {cid: val for cid, val in real_chunks(ids).items() if cid != 1}
    )
    reranker = _CountingReranker(scores=lambda pairs: [float(len(text)) for _, text in pairs])
    hits = search(store, emb, reranker, "deadlock", k=8, rerank=True)
    assert {h.text for h in hits} == {
        "semaphores synchronize threads",
        "deadlock circular wait",
    }
    assert all(h.score == float(len(h.text)) for h in hits)
    store.close()


def test_channel_ranks_and_chunks_share_a_snapshot_until_reranking(tmp_path, monkeypatch):
    emb = HashEmbedder()
    path = tmp_path / "index.db"
    writer = IndexStore(path)
    writer.replace_file("s", "a.md", A, _chunks("apple"), emb.encode(["apple"]))
    reader = IndexStore(path, read_only=True)
    dense = DenseChannel.search

    def replace_after_dense(self, conn, query, k, filtered=False):
        ids = dense(self, conn, query, k, filtered)
        writer.replace_file("s", "a.md", B, _chunks("orange"), emb.encode(["orange"]))
        return ids

    def score(pairs):
        assert not reader.conn.in_transaction
        return [1.0] * len(pairs)

    monkeypatch.setattr(DenseChannel, "search", replace_after_dense)
    try:
        [hit] = search(reader, emb, _CountingReranker(scores=score), "apple", k=1, explain=True)
        assert (hit.text, hit.sha256) == ("apple", A)
        assert hit.explain.channels == {"dense": 1, "sparse": 1, "bm25": 1}
        assert reader.page_chunks("s", "a.md", 1)[0].text == "orange"
    finally:
        reader.close()
        writer.close()


def test_bounded_batches_and_ranking_context(tmp_path):
    class _BatchRecordingEmbedder(HashEmbedder):
        def __init__(self) -> None:
            self.batch_sizes: list[int] = []
            self.encoded_texts: list[str] = []

        def encode(self, texts: list[str]):
            self.batch_sizes.append(len(texts))
            self.encoded_texts.extend(texts)
            return super().encode(texts)

    passages = [
        Passage(
            text=f"verbatim passage body {i}",
            ranking_text=f"Quantum Scheduling Context > verbatim passage body {i}",
            page=1,
            heading_path=("Quantum Scheduling Context",),
            source_spans=(
                SourceSpan(
                    block_order=i,
                    start=0,
                    end=len(f"verbatim passage body {i}"),
                    locator=Locator(page=1),
                ),
            ),
            token_count=8,
        )
        for i in range(70)
    ]

    class _ListChunker:
        def chunks(self, page: Page):
            for idx, _ in enumerate(page.blocks):
                yield passages[idx]

    pages = [
        Page(
            ordinal=1,
            physical_page=1,
            blocks=tuple(
                Block(
                    kind="paragraph",
                    text=p.text,
                    heading_path=p.heading_path,
                    order=i,
                    locator=Locator(page=1),
                )
                for i, p in enumerate(passages)
            ),
        )
    ]

    emb = _BatchRecordingEmbedder()
    spool_path = tmp_path / "spool.db"
    staged_count = stage_vectors(pages, _ListChunker(), emb, spool_path)
    assert staged_count == 70
    assert max(emb.batch_sizes) <= 32
    assert emb.encoded_texts == [p.ranking_text for p in passages]

    index_path = tmp_path / "index.db"
    writer = IndexStore(index_path)
    rag_file = RagFile(source="lec", path=str(tmp_path / "q.pdf"), relative_path="q.pdf", sha256=A)
    writer.replace_staged(rag_file, spool_path)
    reader = IndexStore(index_path, read_only=True)

    seen_pairs: list[tuple[str, str]] = []

    def score(pairs: list[tuple[str, str]]) -> list[float]:
        assert not reader.conn.in_transaction
        seen_pairs.extend(pairs)
        return [float(len(passages) - i) for i in range(len(pairs))]

    try:
        hits = search(
            reader,
            HashEmbedder(),
            _CountingReranker(scores=score),
            "Quantum Scheduling Context",
            k=1,
            rerank=True,
        )
        assert len(hits) == 1
        hit = hits[0]
        matching = [p for p in passages if p.text == hit.text]
        assert len(matching) == 1
        passage = matching[0]
        assert hit.text == passage.text
        ranked_texts = [rt for _, rt in seen_pairs]
        assert passage.ranking_text in ranked_texts
        ranked_text = next(rt for rt in ranked_texts if rt == passage.ranking_text)
        assert ranked_text == passage.ranking_text
        assert "Quantum Scheduling Context" not in hit.text
    finally:
        reader.close()
        writer.close()


def _three_topics(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    for name, topic in [
        ("a.md", "process scheduling"),
        ("b.md", "virtual memory"),
        ("c.md", "deadlock"),
    ]:
        chunks = _chunks(*(f"{topic} passage {i} {'round ' * i}" for i in range(5)))
        store.replace_file("s", name, A, chunks, emb.encode([c.text for c in chunks]))
    return store, emb


_QUERIES = ["process scheduling round", "virtual memory passage 3", "circular wait deadlock"]
_NAMES = ("dense", "sparse", "bm25")


@pytest.mark.parametrize("rerank", [True, False])
def test_a_batch_returns_what_separate_searches_return(tmp_path, rerank):
    store, emb = _three_topics(tmp_path)
    rer = OverlapReranker()
    separate = [search(store, emb, rer, q, 12, rerank=rerank) for q in _QUERIES]
    assert (
        search_many(
            store,
            emb,
            rer,
            _QUERIES,
            12,
            channels=_NAMES,
            depth=CHANNEL_K,
            fusion="rrf",
            rerank=rerank,
        )
        == separate
    )


def test_a_batch_encodes_once_and_reranks_once(tmp_path):
    store, emb = _three_topics(tmp_path)
    encoded: list[list[str]] = []
    encode = emb.encode

    class _Counting(HashEmbedder):
        def encode(self, texts):
            encoded.append(texts)
            return encode(texts)

    rer = _CountingReranker()
    search_many(
        store,
        _Counting(),
        rer,
        _QUERIES,
        12,
        channels=_NAMES,
        depth=CHANNEL_K,
        fusion="rrf",
        rerank=True,
    )
    assert encoded == [_QUERIES] and rer.calls == 1


def test_topics_are_ranked_six_at_a_time(tmp_path):
    store, emb = _three_topics(tmp_path)
    queries = [f"{_QUERIES[i % 3]} {i}" for i in range(13)]
    calls: list[list[tuple[str, str]]] = []

    def score(pairs, batch_size):
        assert ranking._scoring.locked()
        return [float(len(text) % 7) for _, text in pairs]

    ranking = BgeReranker(ModelStore(tmp_path, catalog(mlx=False), []))
    ranking._model = SimpleNamespace(compute_score=score)  # nothing to load

    def between(pairs):
        # Another search can take the reranker's lock between two groups.
        assert not ranking._scoring.locked()
        calls.append(pairs)
        return ranking.compute_score(pairs)

    rer = _CountingReranker(between)
    batch = search_many(
        store, emb, rer, queries, 12, channels=_NAMES, depth=CHANNEL_K, fusion="rrf", rerank=True
    )
    assert [{q for q, _ in pairs} for pairs in calls] == [
        set(queries[:6]),
        set(queries[6:12]),
        set(queries[12:]),
    ]
    assert [len(pairs) for pairs in calls] == [6 * 12, 6 * 12, 12]
    assert batch == [search(store, emb, rer, q, 12) for q in queries]


def test_a_batch_reranks_no_more_passages_than_it_keeps(tmp_path):
    store, emb = _three_topics(tmp_path)
    rer = _CountingReranker()
    search_many(
        store, emb, rer, _QUERIES, 3, channels=_NAMES, depth=CHANNEL_K, fusion="rrf", rerank=True
    )
    assert [query for query, _ in rer.pairs] == [query for query in _QUERIES for _ in range(3)]


def test_an_empty_store_answers_every_query_without_reranking(tmp_path):
    store = IndexStore(tmp_path / "index.db")
    rer = _CountingReranker(fail=True)
    assert search_many(
        store,
        HashEmbedder(),
        rer,
        _QUERIES,
        12,
        channels=_NAMES,
        depth=CHANNEL_K,
        fusion="rrf",
        rerank=True,
    ) == [[], [], []]


def test_a_batch_reads_one_snapshot(tmp_path, monkeypatch):
    emb = HashEmbedder()
    path = tmp_path / "index.db"
    writer = IndexStore(path)
    writer.replace_file("s", "a.md", A, _chunks("apple"), emb.encode(["apple"]))
    reader = IndexStore(path, read_only=True)
    dense = DenseChannel.search
    replaced = []

    def replace_after_first_dense(self, conn, query, k, filtered=False):
        ids = dense(self, conn, query, k, filtered)
        if not replaced:
            replaced.append(True)
            writer.replace_file("s", "a.md", B, _chunks("orange"), emb.encode(["orange"]))
        return ids

    def score(pairs):
        assert not reader.conn.in_transaction
        return [1.0] * len(pairs)

    monkeypatch.setattr(DenseChannel, "search", replace_after_first_dense)
    try:
        answers = search_many(
            reader,
            emb,
            _CountingReranker(scores=score),
            ["apple", "orange"],
            1,
            channels=_NAMES,
            depth=CHANNEL_K,
            fusion="rrf",
            rerank=True,
        )
        assert [(h.text, h.sha256) for hits in answers for h in hits] == [("apple", A)] * 2
        assert reader.page_chunks("s", "a.md", 1)[0].text == "orange"
    finally:
        reader.close()
        writer.close()


RANKED = 80
BEST = [RelativeFile(source="lec", relative_path=f"{i:02}.md") for i in range(60)]


def _axis(angle: float) -> list[float]:
    vector = [0.0] * EMBEDDING_DIM
    vector[0], vector[1] = math.cos(angle), math.sin(angle)
    return vector


def _ranked_store(path, channels=CHANNELS):
    """One passage a file, ranked by file number in every channel: farther from the query vector,
    a lighter sparse weight, a longer text."""
    store = IndexStore(path, channels=channels)
    for i in range(RANKED):
        encoded = [(_axis(i * 0.01), {1: (RANKED - i) / RANKED})]
        store.replace_file("lec", f"{i:02}.md", A, _chunks("zephyr" + " pad" * i), encoded)
    return store


def _ranked_query(terms: int = 1) -> EncodedQuery:
    sparse = dict.fromkeys(range(1, terms + 1), 1.0)
    return EncodedQuery(text="zephyr", dense=_axis(0.0), sparse=sparse)


def _search_ranked(store, leave_out=(), k=10):
    hits = search(
        store,
        HashEmbedder(),
        OverlapReranker(),
        "zephyr",
        k,
        rerank=False,
        encoded=_ranked_query(),
        leave_out=leave_out,
    )
    return [h.relative_path for h in hits]


@pytest.mark.parametrize(
    ("channel", "terms"),
    [(DenseChannel(), 1), (SparseChannel(), 1), (SparseChannel(), 451), (Bm25Channel(), 1)],
    ids=["dense", "sparse", "sparse-many-terms", "bm25"],
)
def test_each_channel_ranks_as_if_the_files_were_not_there(tmp_path, channel, terms):
    store = _ranked_store(tmp_path / "index.db", channels=(channel,))
    eq = _ranked_query(terms)
    ids = _ids(channel.search(store.conn, eq, RANKED))
    full = [store.chunks(ids)[i][1] for i in ids]
    left = {f.relative_path for f in BEST}
    assert len(full) == RANKED and set(full[: len(BEST)]) == left

    hits = search(
        store,
        HashEmbedder(),
        OverlapReranker(),
        "zephyr",
        10,
        rerank=False,
        encoded=eq,
        leave_out=BEST,
    )
    assert [h.relative_path for h in hits] == [p for p in full if p not in left][:10]


def test_a_search_still_returns_k_hits(tmp_path):
    store = _ranked_store(tmp_path / "index.db")
    hits = _search_ranked(store, BEST)
    assert len(hits) == 10
    assert not set(hits) & {f.relative_path for f in BEST}


def test_a_batch_leaves_the_same_files_out(tmp_path):
    store = _ranked_store(tmp_path / "index.db")
    results = search_many(
        store,
        HashEmbedder(),
        OverlapReranker(),
        ["zephyr", "zephyr pad"],
        10,
        channels=_NAMES,
        depth=CHANNEL_K,
        fusion="rrf",
        rerank=False,
        encoded=[_ranked_query(), _ranked_query()],
        leave_out=BEST,
    )
    assert [[h.relative_path for h in hits] for hits in results] == [
        _search_ranked(store, BEST)
    ] * 2


def test_names_the_index_does_not_hold_change_nothing(tmp_path):
    store = _ranked_store(tmp_path / "index.db")
    seen: list[str] = []
    store.conn.set_trace_callback(seen.append)

    def channel_sql(leave_out):
        seen.clear()
        hits = _search_ranked(store, leave_out)
        return hits, [s for s in seen if " MATCH " in s or "sparse_terms st" in s]

    absent = [RelativeFile(source="lec", relative_path="gone.md")]
    assert channel_sql(absent) == channel_sql(())
    assert not any("left_out" in s for s in channel_sql(absent)[1])
    assert any("left_out" in s for s in channel_sql(BEST)[1])


def test_names_match_exactly(tmp_path):
    emb = HashEmbedder()
    names = [
        'a "b".md',
        "a'b.md",
        "a\\b.md",
        "\U0001f393.md",
        "a\tb.md",
        "null",
        "\u0103.md",  # composed
        "a\u0306.md",  # decomposed: another file
    ]
    store = IndexStore(tmp_path / "index.db")
    for name in names:
        store.replace_file("lec", name, A, _chunks("zephyr"), emb.encode(["zephyr"]))
    for name in names:
        hits = search(
            store,
            emb,
            OverlapReranker(),
            "zephyr",
            20,
            rerank=False,
            leave_out=[RelativeFile(source="lec", relative_path=name)],
        )
        assert sorted(h.relative_path for h in hits) == sorted(set(names) - {name})


def test_20000_names_are_accepted(tmp_path):
    store = _ranked_store(tmp_path / "index.db")
    absent = [RelativeFile(source="lec", relative_path=f"gone-{i}.md") for i in range(19_999)]
    assert _search_ranked(store, [*absent, BEST[0]], k=1) == ["01.md"]


def _channel_scores(conn, name, query):
    """The IDs the channel's own SQL picks, in its order, each with the score to hand over."""
    if name == "dense":
        sql = "SELECT chunk_id, distance FROM vectors WHERE embedding MATCH ? AND k = ?"
        rows = conn.execute(
            f"{sql} ORDER BY distance", (sqlite_vec.serialize_float32(query.dense), RANKED)
        )
        return [(cid, 1 - distance) for cid, distance in rows]
    if name == "bm25":
        sql = "SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ?"
        rows = conn.execute(f"{sql} ORDER BY bm25(chunks_fts) LIMIT ?", (query.text, RANKED))
        return [(cid, -score) for cid, score in rows]
    # Passage i + 1 holds token 1 alone, which the query weighs 1.0.
    return [(i + 1, (RANKED - i) / RANKED) for i in range(RANKED)]


@pytest.mark.parametrize(
    ("channel", "terms"),
    [(DenseChannel(), 1), (SparseChannel(), 1), (SparseChannel(), 451), (Bm25Channel(), 1)],
    ids=["dense", "sparse", "sparse-many-terms", "bm25"],
)
def test_each_channel_hands_over_its_scores(tmp_path, channel, terms):
    store = _ranked_store(tmp_path / "index.db", channels=(channel,))
    query = _ranked_query(terms)
    ranking = channel.search(store.conn, query, RANKED)
    assert ranking == _channel_scores(store.conn, channel.name, query)
    assert _ids(ranking) == list(range(1, RANKED + 1))
    scores = [score for _, score in ranking]
    assert scores == sorted(scores, reverse=True)
    store.close()


_OVERFLOW = {1: 1.7e308, 2: 1.7e308}
_BROKEN = {  # kind -> the channel it breaks, and what the broken passage stores
    "zeros": (DenseChannel(), ([0.0] * EMBEDDING_DIM, {1: 1.0})),
    "tiny": (DenseChannel(), ([1e-23] * EMBEDDING_DIM, {1: 1.0})),
    "overflow": (SparseChannel(), (_axis(0.0), _OVERFLOW)),
}


def _raw_first_row(conn, name, query):
    """The first row of the channel's own SQL, before any passage is left out."""
    if name == "dense":
        return conn.execute(
            "SELECT chunk_id, distance FROM vectors WHERE embedding MATCH ? AND k = 10 "
            "ORDER BY distance",
            (sqlite_vec.serialize_float32(query.dense),),
        ).fetchone()
    return conn.execute(
        "WITH qw(token_id, val) AS (VALUES (1, 1.0), (2, 1.0)) "
        "SELECT st.chunk_id, SUM(st.weight * qw.val) AS score "
        "FROM sparse_terms st JOIN qw ON qw.token_id = st.token_id "
        "GROUP BY st.chunk_id ORDER BY score DESC LIMIT 10"
    ).fetchone()


def _broken_store(path, passages):
    """One passage a file, in order, so the first has ID 1."""
    store = IndexStore(path)
    for i, encoded in enumerate(passages):
        store.replace_file("lec", f"{i:02}.md", A, _chunks("zephyr" + " pad" * i), [encoded])
    return store


def _sound(i):
    return _axis(i * 0.01), {1: (10 - i) / 10}


@pytest.mark.parametrize(
    ("broken", "raw"), [("zeros", None), ("tiny", -math.inf), ("overflow", math.inf)]
)
def test_a_passage_without_a_finite_score_is_left_out_of_its_channel(tmp_path, broken, raw):
    channel, encoded = _BROKEN[broken]
    store = _broken_store(tmp_path / "index.db", [encoded, *map(_sound, range(1, 10))])
    query = _ranked_query(terms=2)
    assert _raw_first_row(store.conn, channel.name, query) == (1, raw)

    assert _ids(channel.search(store.conn, query, 10)) == list(range(2, 11))

    args = (store, HashEmbedder(), OverlapReranker())
    hits = search(*args, "zephyr", 10, explain=True, rerank=False, encoded=query)
    places = {h.relative_path: h.explain.channels[channel.name] for h in hits}
    assert places == {"00.md": None, **{f"{i:02}.md": i for i in range(1, 10)}}
    [batch] = search_many(
        *args,
        ["zephyr"],
        10,
        channels=_NAMES,
        depth=CHANNEL_K,
        fusion="rrf",
        rerank=False,
        encoded=[query],
    )
    assert [h.relative_path for h in batch] == [h.relative_path for h in hits]
    store.close()


def test_a_channel_with_no_finite_score_leaves_the_other_two(tmp_path):
    zero = [0.0] * EMBEDDING_DIM
    store = _broken_store(tmp_path / "index.db", [(zero, {1: 1.0}), (zero, {1: 0.5})])
    query = _ranked_query()
    assert DenseChannel().search(store.conn, query, 10) == []
    hits = search(
        store,
        HashEmbedder(),
        OverlapReranker(),
        "zephyr",
        10,
        explain=True,
        rerank=False,
        encoded=query,
    )
    assert [h.explain.channels for h in hits] == [
        {"dense": None, "sparse": 1, "bm25": 1},
        {"dense": None, "sparse": 2, "bm25": 2},
    ]
    store.close()


def reversed_rrf(rankings):
    """A second method for a test to register: RRF's list turned around."""
    fused = METHODS["rrf"](rankings)[::-1]
    return [(cid, 1 / place) for place, (cid, _) in enumerate(fused, 1)]


@pytest.mark.parametrize("rerank", [False, True])
def test_explain_gives_every_method_its_place(tmp_path, monkeypatch, rerank):
    monkeypatch.setitem(METHODS, "reversed", reversed_rrf)
    store = _ranked_store(tmp_path / "index.db")

    def explained(name, k, rerank):
        hits = search(
            store,
            HashEmbedder(),
            OverlapReranker(),
            "zephyr",
            k,
            explain=True,
            rerank=rerank,
            encoded=_ranked_query(),
            profile=profiles.find(name),
        )
        return {h.relative_path: h.explain for h in hits}

    whole = {name: explained(name, 50, False) for name in METHODS}
    places = []
    for name in METHODS:
        for path, details in explained(name, 8, rerank).items():
            assert details.other_methods.keys() == METHODS.keys() - {name}
            for other, place in details.other_methods.items():
                same = whole[other][path]
                assert (place.rank, place.score) == (same.fused_rank, same.fused_score)
                places.append(place.rank)
    # A place counted after the cut to the pool would never pass 12.
    assert max(places) > RERANK_POOL
    store.close()
