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
