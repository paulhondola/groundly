"""groundly/retrieval/vector.py: rrf() math, VectorRetriever fusion/rerank, search()."""

import pytest

from groundly.core.config import RetrievalSettings
from groundly.core.manifest import EMBEDDING_DIM
from groundly.core.paths import subject_dir
from groundly.core.store import SubjectStore
from groundly.retrieval.vector import VectorRetriever, rrf, search


class QueryEmbedder:
    """Returns a fixed dense/sparse pair for any query text (one encode() call)."""

    def __init__(self, dense, sparse):
        self.dense = dense
        self.sparse = sparse
        self.calls = 0

    def encode(self, texts):
        self.calls += 1
        return [self.dense for _ in texts], [self.sparse for _ in texts]


class StubReranker:
    def __init__(self, scores=None, fail=False):
        self.scores = scores
        self.fail = fail
        self.pairs = None

    def compute_score(self, pairs):
        if self.fail:
            raise AssertionError("reranker must not be called when rerank=False")
        self.pairs = pairs
        return self.scores if self.scores is not None else [0.0] * len(pairs)


def _near_embedder():
    return QueryEmbedder([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 1.0})


# --- rrf() pure math ----------------------------------------------------------------


def test_rrf_fuses_multiple_rankings_by_reciprocal_rank():
    fused = rrf([[1, 2, 3], [2, 1, 3]], k=60)
    ids = [doc_id for doc_id, _ in fused]
    assert ids[0] in (1, 2)  # 1 and 2 both appear at rank 0/1 across lists — tied for top
    assert set(ids) == {1, 2, 3}
    # exact score check for id 1: rank 0 in list A (1/61) + rank 1 in list B (1/62)
    scores = dict(fused)
    assert scores[1] == pytest.approx(1 / 61 + 1 / 62)
    assert scores[3] == pytest.approx(1 / 63 + 1 / 63)


def test_rrf_empty_rankings_returns_empty():
    assert rrf([]) == []
    assert rrf([[], []]) == []


def test_rrf_single_ranking_preserves_order():
    fused = rrf([[5, 1, 9]])
    assert [doc_id for doc_id, _ in fused] == [5, 1, 9]


# --- VectorRetriever ------------------------------------------------------------------


def test_vector_retriever_fuses_channels_and_ranks_relevant_chunk_first(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), rerank=False)
    hits = retriever.retrieve("deadlock")
    assert [h.chunk_id for h in hits] == [1, 3, 2]
    assert [h.score for h in hits] == pytest.approx(
        [1 / 61 + 1 / 61 + 1 / 62, 1 / 62 + 1 / 62 + 1 / 61, 1 / 63]
    )


def test_vector_retriever_returns_hits_with_citation_fields(retrievable_subject):
    from groundly.retrieval.hits import Hit

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), rerank=False)
    hits = retriever.retrieve("deadlock")
    assert all(isinstance(h, Hit) for h in hits)
    assert [(h.chunk_id, h.filename, h.page, h.heading_path) for h in hits] == [
        (1, "lec.pdf", 1, "Intro > Deadlocks"),
        (3, "lec.pdf", 3, "Intro > Deadlocks"),
        (2, "lec.pdf", 2, "Intro > Sync"),
    ]
    assert "mutual exclusion" in hits[0].text


def test_vector_retriever_reranker_skipped_when_rerank_false(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    reranker = StubReranker(fail=True)
    retriever = VectorRetriever(
        store_obj, embedder=_near_embedder(), reranker=reranker, rerank=False
    )
    retriever.retrieve("deadlock")  # must not raise — reranker.compute_score never called


def test_vector_retriever_reranks_when_enabled(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    # invert the fused order: chunk 2 ("semaphores") scores highest under the reranker
    reranker = StubReranker(scores=None)

    def scored(pairs):
        reranker.pairs = pairs
        # pairs are (query, chunk_text); score chunk 2's text highest
        return [1.0 if "semaphores" in text else 0.0 for _, text in pairs]

    reranker.compute_score = scored
    retriever = VectorRetriever(
        store_obj, embedder=_near_embedder(), reranker=reranker, rerank=True
    )
    hits = retriever.retrieve("deadlock")
    assert hits[0].chunk_id == 2


def test_default_hybrid_path_pins_ordered_hits_and_citation_fields(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    reranker = StubReranker()
    reranker.compute_score = lambda pairs: [
        3.0 if "circular wait" in text else (2.0 if "mutual exclusion" in text else 0.5)
        for _, text in pairs
    ]
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), reranker=reranker)
    assert retriever.rerank is True
    hits = retriever.retrieve("deadlock")
    assert [(h.chunk_id, h.filename, h.page, h.heading_path, h.score) for h in hits] == [
        (3, "lec.pdf", 3, "Intro > Deadlocks", 3.0),
        (1, "lec.pdf", 1, "Intro > Deadlocks", 2.0),
        (2, "lec.pdf", 2, "Intro > Sync", 0.5),
    ]


def test_tied_reranker_scores_preserve_fused_order(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    reranker = StubReranker(scores=[2.5, 2.5, 2.5])
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), reranker=reranker)
    hits = retriever.retrieve("deadlock")
    assert [(h.chunk_id, h.filename, h.page, h.heading_path, h.score) for h in hits] == [
        (1, "lec.pdf", 1, "Intro > Deadlocks", 2.5),
        (3, "lec.pdf", 3, "Intro > Deadlocks", 2.5),
        (2, "lec.pdf", 2, "Intro > Sync", 2.5),
    ]


def test_a_chunk_vanishing_before_rerank_does_not_shift_scores_onto_others(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    real_details = store_obj.chunk_details
    store_obj.chunk_details = lambda ids: [r for r in real_details(ids) if r["chunk_id"] != 1]
    reranker = StubReranker()
    reranker.compute_score = lambda pairs: [float(len(text)) for _, text in pairs]
    retriever = VectorRetriever(
        store_obj, embedder=_near_embedder(), reranker=reranker, rerank=True
    )
    hits = retriever.retrieve("deadlock")
    assert {h.chunk_id for h in hits} == {2, 3}
    assert all(h.score == float(len(h.text)) for h in hits)


def test_vector_retriever_empty_store_returns_no_nodes(subject):
    store_obj = SubjectStore(subject_dir(subject) / "store.db")
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), rerank=False)
    assert retriever.retrieve("anything") == []


def test_vector_retriever_respects_top_k(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), rerank=False, top_k=1)
    hits = retriever.retrieve("deadlock")
    assert len(hits) == 1


# --- search() shared function ---------------------------------------------------------


def test_search_returns_ranked_nodes_and_writes_nothing_to_progress(retrievable_subject):
    """search is read-only: a query writes nothing to progress.db."""
    db = subject_dir(retrievable_subject) / "progress.db"
    before = db.read_bytes()

    hits = search(retrievable_subject, "deadlock", embedder=_near_embedder(), rerank=False)
    assert hits and len(hits) <= RetrievalSettings().top_k

    assert db.read_bytes() == before


def test_rrf_breaks_ties_by_cross_ranking_agreement():
    """Equal RRF scores must not be resolved by argument order. Both list A's rank-0 and
    list B's rank-0 score 1/61, and a stable `sorted` would hand rank 1 to whichever list
    came first. Id 7 is found by both channels and must win."""
    fused = rrf([[1, 7], [7, 2]], k=60)
    ids = [doc_id for doc_id, _ in fused]
    assert ids[0] == 7  # 1/61 + 1/62, strictly higher than either singleton
    # 1 and 2 are exactly tied at 1/61 each; order must be deterministic, not positional
    assert set(ids[1:]) == {1, 2}
    assert rrf([[1, 7], [7, 2]], k=60) == rrf([[1, 7], [7, 2]], k=60)


def test_rrf_tie_break_is_independent_of_argument_order():
    """The same two rankings swapped must produce the same fused order — that is the
    whole point of not letting `sorted`'s stability decide."""
    a = rrf([[3], [4]], k=60)
    b = rrf([[4], [3]], k=60)
    assert a == b
    assert a == [(3, pytest.approx(1 / 61)), (4, pytest.approx(1 / 61))]


def _add_other_material(subject):
    """other.pdf: one chunk that beats lec.pdf on every channel for a 'deadlock' query."""
    from groundly.ingestion.extract import ChunkData

    store_obj = SubjectStore(subject_dir(subject) / "store.db")
    store_obj.add_indexed(
        "other.pdf",
        "b" * 64,
        1,
        [ChunkData("deadlock deadlock deadlock deadlock", "Other", 1, 10)],
        iter([([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 1.0})]),
    )
    return store_obj


def test_retrieve_scoped_returns_only_that_material(retrievable_subject):
    store_obj = _add_other_material(retrievable_subject)
    lec_id = store_obj.find_materials("lec.pdf")[0]["id"]
    retriever = VectorRetriever(store_obj, embedder=_near_embedder(), rerank=False, top_k=10)
    hits = retriever.retrieve("deadlock", material_id=lec_id)
    assert hits and {h.filename for h in hits} == {"lec.pdf"}


def test_rerank_pool_is_12_and_high_top_k_not_truncated(subject):
    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.ingestion.extract import ChunkData
    from groundly.retrieval import vector

    assert vector.RERANK_POOL == 12
    store_obj = SubjectStore(subject_dir(subject) / "store.db")
    chunks = [ChunkData(f"deadlock item {i}", "Sec", 1, 4) for i in range(20)]
    vecs = [([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 1.0}) for _ in range(20)]
    store_obj.add_indexed("bulk.pdf", "d" * 64, 1, chunks, vecs)

    emb = _near_embedder()
    unreranked = VectorRetriever(store_obj, embedder=emb, rerank=False, top_k=20).retrieve(
        "deadlock"
    )
    assert len(unreranked) == 20

    reranked = VectorRetriever(
        store_obj, embedder=emb, reranker=StubReranker(), rerank=True, top_k=15
    ).retrieve("deadlock")
    assert len(reranked) == 15


def test_retrieve_many_opens_the_store_once_and_closes_before_rerank(
    retrievable_subject, monkeypatch
):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    opens = []
    real_connect = store_obj.connect

    def counting_connect():
        opens.append("open")
        return real_connect()

    monkeypatch.setattr(store_obj, "connect", counting_connect)
    open_during_rerank = []
    reranker = StubReranker()
    reranker.compute_score = lambda pairs: (
        open_during_rerank.append(getattr(store_obj._local, "conn", None) is not None),
        [1.0 for _ in pairs],
    )[1]

    emb = _near_embedder()
    hits_list = VectorRetriever(
        store_obj, embedder=emb, reranker=reranker, rerank=True
    ).retrieve_many(["deadlock", "semaphores"])
    assert len(hits_list) == 2 and emb.calls == 1 and len(opens) == 1
    assert open_during_rerank == [False]


def test_retrieve_many_empty_queries_touches_neither_model_nor_store(
    retrievable_subject, monkeypatch
):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    monkeypatch.setattr(
        store_obj, "connect", lambda: (_ for _ in ()).throw(AssertionError("no open"))
    )
    emb = _near_embedder()
    reranker = StubReranker(fail=True)
    assert (
        VectorRetriever(store_obj, embedder=emb, reranker=reranker, rerank=True).retrieve_many([])
        == []
    )
    assert emb.calls == 0


def test_vector_retriever_rejects_malformed_embedder_outputs(retrievable_subject):
    from groundly.llm.embeddings import ModelOutputError

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    good_dense = [1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2)

    class _BadEmbedder:
        def __init__(self, dense_rows, sparse_rows):
            self.dense_rows = dense_rows
            self.sparse_rows = sparse_rows

        def encode(self, _texts):
            return self.dense_rows, self.sparse_rows

    bad_cases = [
        # short dense rows for 2 queries
        ([good_dense], [{1: 1.0}, {1: 1.0}]),
        # extra dense rows for 2 queries
        ([good_dense, good_dense, good_dense], [{1: 1.0}, {1: 1.0}]),
        # short sparse rows
        ([good_dense, good_dense], [{1: 1.0}]),
        # wrong dimension on SubjectStore
        ([[1.0, 0.0], [1.0, 0.0]], [{1: 1.0}, {1: 1.0}]),
        # non-finite dense value
        ([[float("nan")] + [0.0] * (EMBEDDING_DIM - 1), good_dense], [{1: 1.0}, {1: 1.0}]),
        # non-finite sparse weight
        ([good_dense, good_dense], [{1: float("inf")}, {1: 1.0}]),
    ]

    for dense_rows, sparse_rows in bad_cases:
        retriever = VectorRetriever(
            store_obj, embedder=_BadEmbedder(dense_rows, sparse_rows), rerank=False
        )
        with pytest.raises(ModelOutputError):
            retriever.retrieve_many(["deadlock", "semaphores"])


@pytest.mark.parametrize(
    "bad_scores",
    [
        # short across two queries (must not leak scores across queries or raise raw zip ValueError)
        [1.0, 2.0, 3.0, 4.0],
        # extra across two queries (must not silently truncate)
        [1.0] * 10,
        # non-finite NaN / inf (must not fall back to unranked or sort with NaN)
        [1.0, float("nan"), 2.0, 3.0, 4.0, 5.0],
        [1.0, float("inf"), 2.0, 3.0, 4.0, 5.0],
    ],
)
def test_vector_retriever_rejects_malformed_reranker_scores_without_fallback(
    retrievable_subject, bad_scores
):
    from groundly.llm.embeddings import ModelOutputError

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    retriever = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=StubReranker(scores=bad_scores),
        rerank=True,
    )
    with pytest.raises(ModelOutputError):
        retriever.retrieve_many(["deadlock", "semaphores"])


def test_vector_retriever_preserves_repeated_queries_without_score_leakage(retrievable_subject):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    seen_pairs = []

    class _RecordingReranker:
        def compute_score(self, pairs):
            seen_pairs.extend(pairs)
            # Score second batch differently only by position to confirm per-query slicing
            return [3.0 if "circular wait" in t else 1.0 for _, t in pairs]

    retriever = VectorRetriever(
        store_obj, embedder=_near_embedder(), reranker=_RecordingReranker(), rerank=True
    )
    res = retriever.retrieve_many(["deadlock", "deadlock"])
    assert len(res) == 2
    assert [h.chunk_id for h in res[0]] == [h.chunk_id for h in res[1]] == [3, 1, 2]
    assert [h.score for h in res[0]] == [h.score for h in res[1]] == [3.0, 1.0, 1.0]
    assert len(seen_pairs) == 6


# --- Task 8: SearchStrategy, bounds, channel skipping, and RetrievalObservation ------


def test_search_strategy_defaults_and_immutability():
    from dataclasses import FrozenInstanceError

    from groundly.retrieval.vector import SearchStrategy

    strategy = SearchStrategy()
    assert strategy.channels == ("dense", "sparse", "bm25")
    assert strategy.channel_k == 50
    assert strategy.rrf_k == 60

    with pytest.raises(FrozenInstanceError):
        strategy.channel_k = 10  # type: ignore[misc]


@pytest.mark.parametrize(
    ("bad_channels", "exc"),
    [
        ((), ValueError),
        (("dense", "dense"), ValueError),
        (("bm25", "dense", "bm25"), ValueError),
        (("hybrid",), ValueError),
        (("dense", "fts"), ValueError),
        ("dense", TypeError),
        (["dense"], TypeError),
        ({"dense"}, TypeError),
        ({"dense": 1}, TypeError),
        (None, TypeError),
        (123, TypeError),
        ((1,), TypeError),
    ],
)
def test_search_strategy_rejects_invalid_channels(bad_channels, exc):
    from groundly.retrieval.vector import SearchStrategy

    with pytest.raises(exc):
        SearchStrategy(channels=bad_channels)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({"channel_k": 1}, None),
        ({"channel_k": 500}, None),
        ({"channel_k": 0}, ValueError),
        ({"channel_k": -1}, ValueError),
        ({"channel_k": 501}, ValueError),
        ({"channel_k": True}, TypeError),
        ({"channel_k": False}, TypeError),
        ({"channel_k": 1.5}, TypeError),
        ({"rrf_k": 1}, None),
        ({"rrf_k": 1000}, None),
        ({"rrf_k": 0}, ValueError),
        ({"rrf_k": -5}, ValueError),
        ({"rrf_k": 1001}, ValueError),
        ({"rrf_k": True}, TypeError),
        ({"rrf_k": False}, TypeError),
        ({"rrf_k": 2.5}, TypeError),
    ],
)
def test_search_strategy_enforces_bounds_and_rejects_bools(kwargs, exc):
    from groundly.retrieval.vector import SearchStrategy

    if exc is None:
        strategy = SearchStrategy(**kwargs)
        assert strategy.channel_k >= 1 and strategy.rrf_k >= 1
    else:
        with pytest.raises(exc):
            SearchStrategy(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({"top_k": 1}, None),
        ({"top_k": 200}, None),
        ({"top_k": 0}, ValueError),
        ({"top_k": -1}, ValueError),
        ({"top_k": 201}, ValueError),
        ({"top_k": True}, TypeError),
        ({"top_k": False}, TypeError),
        ({"top_k": 3.5}, TypeError),
        ({"rerank_pool": 1}, None),
        ({"rerank_pool": 200}, None),
        ({"rerank_pool": 0}, ValueError),
        ({"rerank_pool": -1}, ValueError),
        ({"rerank_pool": 201}, ValueError),
        ({"rerank_pool": True}, TypeError),
        ({"rerank_pool": False}, TypeError),
        ({"rerank_pool": 3.5}, TypeError),
        ({"strategy": "bm25"}, TypeError),
    ],
)
def test_vector_retriever_validates_limits_without_touching_model_or_store(
    retrievable_subject, monkeypatch, kwargs, exc
):
    from groundly.retrieval.vector import SearchStrategy

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    monkeypatch.setattr(
        store_obj, "connect", lambda: (_ for _ in ()).throw(AssertionError("store touched"))
    )

    class _NoTouchEmbedder:
        def encode(self, _texts):
            raise AssertionError("embedder touched")

    reranker = StubReranker(fail=True)
    if exc is None:
        retriever = VectorRetriever(
            store_obj,
            embedder=_NoTouchEmbedder(),
            reranker=reranker,
            rerank=False,
            strategy=SearchStrategy(),
            **kwargs,
        )
        assert retriever.retrieve_many([]) == []
    else:
        with pytest.raises(exc):
            VectorRetriever(
                store_obj,
                embedder=_NoTouchEmbedder(),
                reranker=reranker,
                rerank=False,
                **kwargs,
            )


def test_vector_retriever_defaults_and_retrieve_many_observed_empty_batch(
    retrievable_subject, monkeypatch
):
    from groundly.retrieval.vector import RetrievalBatchResult, SearchStrategy

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    monkeypatch.setattr(
        store_obj, "connect", lambda: (_ for _ in ()).throw(AssertionError("store touched"))
    )
    emb = _near_embedder()
    reranker = StubReranker(fail=True)
    retriever = VectorRetriever(store_obj, embedder=emb, reranker=reranker)
    assert retriever.strategy == SearchStrategy()
    assert retriever.top_k == 8
    assert retriever.rerank is True
    assert retriever.rerank_pool == 12

    observed = retriever.retrieve_many_observed([])
    assert isinstance(observed, RetrievalBatchResult)
    assert observed.hits == []
    assert observed.observation.channels == ("dense", "sparse", "bm25")
    assert observed.observation.batch_size == 0
    assert observed.observation.requested_k == 8
    assert observed.observation.effective_pool == 12
    assert observed.observation.reranked is True
    assert observed.observation.score_kind == "rerank"
    assert observed.observation.per_query == ()
    assert observed.observation.scored_pairs == 0
    assert emb.calls == 0

    # Tuple unpacking also yields (hits, observation).
    hits, obs = observed
    assert hits == [] and obs == observed.observation


def test_channel_invocation_counts_material_filters_and_encoder_skipping(
    retrievable_subject, monkeypatch
):
    from groundly.retrieval.vector import SearchStrategy

    store_obj = _add_other_material(retrievable_subject)
    lec_id = store_obj.find_materials("lec.pdf")[0]["id"]

    calls: list[tuple[str, int, int | None]] = []
    real_dense = store_obj.dense_search
    real_sparse = store_obj.sparse_search
    real_bm25 = store_obj.bm25_search

    def spy_dense(emb, k, material_id=None, conn=None):
        calls.append(("dense", k, material_id))
        return real_dense(emb, k, material_id, conn=conn)

    def spy_sparse(weights, k, material_id=None, conn=None):
        calls.append(("sparse", k, material_id))
        return real_sparse(weights, k, material_id, conn=conn)

    def spy_bm25(query, k, material_id=None, conn=None):
        calls.append(("bm25", k, material_id))
        return real_bm25(query, k, material_id, conn=conn)

    monkeypatch.setattr(store_obj, "dense_search", spy_dense)
    monkeypatch.setattr(store_obj, "sparse_search", spy_sparse)
    monkeypatch.setattr(store_obj, "bm25_search", spy_bm25)

    # 1. Default hybrid invokes all three channels with channel_k=50 and material_id.
    emb = _near_embedder()
    hybrid = VectorRetriever(store_obj, embedder=emb, rerank=False)
    res_hybrid = hybrid.retrieve_many_observed(["deadlock", "semaphores"], material_id=lec_id)
    assert calls == [
        ("dense", 50, lec_id),
        ("sparse", 50, lec_id),
        ("bm25", 50, lec_id),
        ("dense", 50, lec_id),
        ("sparse", 50, lec_id),
        ("bm25", 50, lec_id),
    ]
    assert emb.calls == 1
    assert all(h.filename == "lec.pdf" for hits in res_hybrid.hits for h in hits)
    assert res_hybrid.observation.score_kind == "rrf"
    assert res_hybrid.observation.reranked is False
    assert res_hybrid.observation.scored_pairs == 0
    assert res_hybrid.observation.batch_size == 2

    # 2. Dense-only skips sparse and bm25 channels completely.
    calls.clear()
    emb_dense = _near_embedder()
    dense_only = VectorRetriever(
        store_obj,
        embedder=emb_dense,
        rerank=False,
        top_k=2,
        strategy=SearchStrategy(channels=("dense",), channel_k=2),
    )
    res_dense = dense_only.retrieve_many_observed(["deadlock"], material_id=lec_id)
    assert calls == [("dense", 2, lec_id)]
    assert emb_dense.calls == 1
    assert res_dense.observation.channels == ("dense",)
    assert res_dense.observation.requested_k == 2
    assert res_dense.observation.effective_pool == 2
    assert dict(res_dense.observation.per_query[0].channel_counts) == {"dense": 2}
    assert res_dense.observation.per_query[0].hit_count == 2
    assert all(h.filename == "lec.pdf" for h in res_dense.hits[0])

    # 3. BM25-only skips dense/sparse channels AND never touches shared_embedder or encode.
    calls.clear()
    monkeypatch.setattr(
        "groundly.llm.embeddings.shared_embedder",
        lambda: (_ for _ in ()).throw(AssertionError("BM25-only must not load embedder")),
    )
    reranker_pairs: list[tuple[str, str]] = []
    reranker = StubReranker()
    reranker.compute_score = lambda pairs: (
        reranker_pairs.extend(pairs),
        [float(len(t)) for _, t in pairs],
    )[1]
    bm25_only = VectorRetriever(
        store_obj,
        embedder=None,
        reranker=reranker,
        rerank=True,
        top_k=5,
        strategy=SearchStrategy(channels=("bm25",), channel_k=10, rrf_k=15),
    )
    res_bm25 = bm25_only.retrieve_many_observed(["deadlock"], material_id=lec_id)
    assert calls == [("bm25", 10, lec_id)]
    assert res_bm25.observation.channels == ("bm25",)
    assert res_bm25.observation.score_kind == "rerank"
    assert res_bm25.observation.reranked is True
    assert res_bm25.observation.scored_pairs == 2
    assert dict(res_bm25.observation.per_query[0].channel_counts) == {"bm25": 2}
    assert all(h.filename == "lec.pdf" for h in res_bm25.hits[0])
    # Reranker never sees chunks outside the material_id filter (other.pdf text excluded).
    assert all("deadlock deadlock deadlock deadlock" != txt for _, txt in reranker_pairs)


def test_strategy_rrf_k_changes_scores_and_tie_order_is_channel_order_independent(
    retrievable_subject,
):
    from groundly.retrieval.vector import SearchStrategy

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    emb = _near_embedder()
    r1 = VectorRetriever(
        store_obj,
        embedder=emb,
        rerank=False,
        strategy=SearchStrategy(channels=("dense", "bm25"), rrf_k=10),
    ).retrieve_many_observed(["deadlock"])
    r2 = VectorRetriever(
        store_obj,
        embedder=emb,
        rerank=False,
        strategy=SearchStrategy(channels=("bm25", "dense"), rrf_k=10),
    ).retrieve_many_observed(["deadlock"])

    assert r1.hits == r2.hits
    # Rank 0 in dense + rank 1 in bm25 for chunk 1 ties chunk 3 (rank 1 in dense + rank 0 in bm25)
    # at 1/(10+1) + 1/(10+2); deterministic -chunk_id tie-break puts chunk 1 first.
    assert [h.chunk_id for h in r1.hits[0]] == [1, 3, 2]
    assert r1.hits[0][0].score == pytest.approx(1.0 / 11.0 + 1.0 / 12.0)
    assert r1.hits[0][1].score == pytest.approx(1.0 / 11.0 + 1.0 / 12.0)


def test_observation_distinguishes_requested_k_pool_available_and_missing_details(
    retrievable_subject,
):
    from groundly.retrieval.vector import SearchStrategy

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    real_details = store_obj.chunk_details
    store_obj.chunk_details = lambda ids: [r for r in real_details(ids) if r["chunk_id"] != 1]

    retriever = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=StubReranker(scores=[2.0, 5.0]),
        rerank=True,
        rerank_pool=12,
        top_k=15,  # K above pool AND above the 2 live chunks available
        strategy=SearchStrategy(channels=("dense", "sparse", "bm25"), channel_k=50),
    )
    res = retriever.retrieve_many_observed(["deadlock"])
    obs = res.observation
    assert obs.requested_k == 15
    assert obs.effective_pool == 15
    assert obs.scored_pairs == 2
    assert obs.score_kind == "rerank"
    assert obs.per_query[0].fused_count == 3
    assert obs.per_query[0].live_count == 2
    assert obs.per_query[0].hit_count == 2
    assert [h.chunk_id for h in res.hits[0]] == [2, 3]
    assert res.hits == retriever.retrieve_many(["deadlock"])


def test_empty_store_skips_reranker_and_records_zero_scored_pairs(subject):
    store_obj = SubjectStore(subject_dir(subject) / "store.db")
    retriever = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=StubReranker(fail=True),
        rerank=True,
        top_k=8,
    )
    res = retriever.retrieve_many_observed(["deadlock"])
    assert res.hits == [[]]
    assert res.observation.requested_k == 8
    assert res.observation.scored_pairs == 0
    assert res.observation.per_query[0].fused_count == 0
    assert res.observation.per_query[0].live_count == 0
    assert res.observation.per_query[0].hit_count == 0


def test_retrieve_many_observed_is_thread_safe_across_concurrent_queries(retrievable_subject):
    from concurrent.futures import ThreadPoolExecutor

    from groundly.retrieval.vector import SearchStrategy

    store_obj = _add_other_material(retrievable_subject)
    lec_id = store_obj.find_materials("lec.pdf")[0]["id"]
    other_id = store_obj.find_materials("other.pdf")[0]["id"]

    class _LenReranker:
        def compute_score(self, pairs):
            return [float(len(t)) for _, t in pairs]

    retriever = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=_LenReranker(),
        rerank=True,
        top_k=5,
        strategy=SearchStrategy(channels=("bm25", "dense")),
    )

    def run_one(idx: int):
        mid = lec_id if idx % 2 == 0 else other_id
        queries = ["deadlock"] if idx % 2 == 0 else ["deadlock", "deadlock"]
        res = retriever.retrieve_many_observed(queries, material_id=mid)
        return idx, mid, res

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(run_one, range(12)))

    for idx, mid, res in outcomes:
        if idx % 2 == 0:
            assert res.observation.batch_size == 1
            assert res.observation.scored_pairs == 3
            assert all(h.filename == "lec.pdf" for h in res.hits[0])
        else:
            assert res.observation.batch_size == 2
            assert res.observation.scored_pairs == 2
            assert all(h.filename == "other.pdf" for hits in res.hits for h in hits)
        assert res.observation.channels == ("bm25", "dense")
        assert res.observation.score_kind == "rerank"


def test_sparse_only_missing_details_unreranked_repeated_queries_and_pool_observations(
    retrievable_subject, monkeypatch
):
    from dataclasses import FrozenInstanceError

    from groundly.ingestion.extract import ChunkData
    from groundly.retrieval.vector import SearchStrategy

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")

    # Sparse-only skips dense and bm25 channels while preserving observation counts.
    calls: list[str] = []
    real_sparse = store_obj.sparse_search
    monkeypatch.setattr(
        store_obj,
        "dense_search",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("dense must be skipped")),
    )
    monkeypatch.setattr(
        store_obj,
        "bm25_search",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("bm25 must be skipped")),
    )
    monkeypatch.setattr(
        store_obj,
        "sparse_search",
        lambda w, k, material_id=None, conn=None: (
            calls.append("sparse"),
            real_sparse(w, k, material_id, conn=conn),
        )[1],
    )
    sparse_only = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        rerank=False,
        strategy=SearchStrategy(channels=("sparse",)),
    )
    sparse_res = sparse_only.retrieve_many_observed(["deadlock", "deadlock"])
    assert calls == ["sparse", "sparse"]
    assert sparse_res.observation.batch_size == 2
    assert sparse_res.observation.score_kind == "rrf"
    assert sparse_res.observation.scored_pairs == 0
    assert [q.hit_count for q in sparse_res.observation.per_query] == [2, 2]
    assert sparse_res.hits[0] == sparse_res.hits[1]
    with pytest.raises(FrozenInstanceError):
        sparse_res.observation.requested_k = 99  # type: ignore[misc]
    with pytest.raises(TypeError):
        sparse_res.observation.per_query[0].channel_counts["sparse"] = 99  # type: ignore[index]

    # Missing details with rerank=False still exposes fused_count > live_count == hit_count.
    monkeypatch.undo()
    real_details = store_obj.chunk_details
    monkeypatch.setattr(
        store_obj, "chunk_details", lambda ids: [r for r in real_details(ids) if r["chunk_id"] != 1]
    )
    unreranked_missing = VectorRetriever(
        store_obj, embedder=_near_embedder(), rerank=False, top_k=8
    ).retrieve_many_observed(["deadlock"])
    assert unreranked_missing.observation.per_query[0].fused_count == 3
    assert unreranked_missing.observation.per_query[0].live_count == 2
    assert unreranked_missing.observation.per_query[0].hit_count == 2
    assert unreranked_missing.observation.scored_pairs == 0

    # 20 chunks: top_k < rerank_pool vs top_k > rerank_pool observations.
    monkeypatch.undo()
    chunks = [ChunkData(f"deadlock bulk {i}", "Bulk", 1, 4) for i in range(20)]
    vecs = [([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 1.0}) for _ in range(20)]
    store_obj.add_indexed("bulk.pdf", "e" * 64, 1, chunks, vecs)

    low_k = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=StubReranker(scores=[float(i) for i in range(12)]),
        rerank=True,
        rerank_pool=12,
        top_k=5,
    ).retrieve_many_observed(["deadlock"])
    assert low_k.observation.requested_k == 5
    assert low_k.observation.effective_pool == 12
    assert low_k.observation.scored_pairs == 12
    assert low_k.observation.per_query[0].hit_count == 5

    high_k = VectorRetriever(
        store_obj,
        embedder=_near_embedder(),
        reranker=StubReranker(scores=[float(i) for i in range(15)]),
        rerank=True,
        rerank_pool=12,
        top_k=15,
    ).retrieve_many_observed(["deadlock"])
    assert high_k.observation.requested_k == 15
    assert high_k.observation.effective_pool == 15
    assert high_k.observation.scored_pairs == 15
    assert high_k.observation.per_query[0].hit_count == 15


def test_search_rejects_invalid_bounds_before_touching_model_or_store(
    retrievable_subject, monkeypatch
):
    from groundly.retrieval.vector import SearchStrategy

    monkeypatch.setattr(
        "groundly.core.store.SubjectStore.open",
        lambda self: (_ for _ in ()).throw(AssertionError("store must not open")),
    )
    monkeypatch.setattr(
        "groundly.llm.embeddings.shared_embedder",
        lambda: (_ for _ in ()).throw(AssertionError("embedder must not load")),
    )
    monkeypatch.setattr(
        "groundly.llm.rerank.shared_reranker",
        lambda: (_ for _ in ()).throw(AssertionError("reranker must not load")),
    )
    for bad_k, exc in ((0, ValueError), (201, ValueError), (True, TypeError)):
        with pytest.raises(exc):
            search(retrievable_subject, "deadlock", k=bad_k)
    with pytest.raises(TypeError):
        search(retrievable_subject, "deadlock", strategy="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        search(retrievable_subject, "deadlock", strategy=SearchStrategy(channels=()))


def test_vector_retriever_validates_params_before_loading_settings(
    retrievable_subject, monkeypatch
):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    monkeypatch.setattr(
        "groundly.core.config.load_settings",
        lambda: (_ for _ in ()).throw(AssertionError("load_settings must not be called")),
    )

    for kwargs, exc in (
        ({"strategy": "invalid"}, TypeError),
        ({"rerank_pool": 0}, ValueError),
        ({"rerank_pool": 201}, ValueError),
        ({"rerank_pool": True}, TypeError),
        ({"rerank": "yes"}, TypeError),
        ({"top_k": 0}, ValueError),
        ({"top_k": 201}, ValueError),
        ({"top_k": True}, TypeError),
    ):
        with pytest.raises(exc):
            VectorRetriever(store_obj, **kwargs)


def test_vector_retriever_lazy_properties_synchronize_concurrent_cold_start(
    retrievable_subject, monkeypatch
):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    emb_calls = 0
    rer_calls = 0

    def slow_shared_embedder():
        nonlocal emb_calls
        time.sleep(0.02)
        emb_calls += 1
        return object()

    def slow_shared_reranker():
        nonlocal rer_calls
        time.sleep(0.02)
        rer_calls += 1
        return object()

    monkeypatch.setattr("groundly.llm.embeddings.shared_embedder", slow_shared_embedder)
    monkeypatch.setattr("groundly.llm.rerank.shared_reranker", slow_shared_reranker)

    retriever = VectorRetriever(store_obj, rerank=True, top_k=2)

    emb_barrier = threading.Barrier(4)
    with ThreadPoolExecutor(max_workers=4) as pool:
        emb_results = list(
            pool.map(
                lambda _: (emb_barrier.wait(timeout=2.0), retriever.embedder)[1],
                range(4),
            )
        )
    assert emb_calls == 1
    assert len({id(x) for x in emb_results}) == 1

    rer_barrier = threading.Barrier(4)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rer_results = list(
            pool.map(
                lambda _: (rer_barrier.wait(timeout=2.0), retriever.reranker)[1],
                range(4),
            )
        )
    assert rer_calls == 1
    assert len({id(x) for x in rer_results}) == 1
