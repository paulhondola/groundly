import pytest
import sqlite_vec
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.retrieval import CHANNEL_K, RRF_K, rrf, search

A, B = "a" * 64, "b" * 64


def _chunks(*texts, page=1):
    return [ChunkData(text=t, heading_path="1 Processes", page=page, token_count=5) for t in texts]


def test_constants_match_v1():
    assert (CHANNEL_K, RRF_K) == (50, 60)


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


def test_dense_only_search_keeps_the_order_the_store_had(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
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

    hits = search(store, emb, "circular wait", k=2)
    assert [(h.source, h.relative_path, h.text) for h in hits] == expected
    assert (hits[0].source, hits[0].relative_path, hits[0].page) == ("lec", "L/01.pdf", 3)
    assert hits[0].score == pytest.approx(1 / (RRF_K + 1))

    store.replace_file("lec", "L/01.pdf", B, a, emb.encode([a[0].text]))
    [hit] = search(store, emb, "x", k=10)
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

    def search(self, conn, query, k) -> list[int]:
        return list(self._ranking[:k])


class _CountingEmbedder(HashEmbedder):
    def __init__(self) -> None:
        self.calls = 0

    def encode(self, texts: list[str]):
        self.calls += 1
        return super().encode(texts)


def test_explain_reports_each_channel_rank_and_the_fused_rank(tmp_path):
    emb = HashEmbedder()
    channels = (_StubChannel("a", [1, 2, 3]), _StubChannel("b", [3, 1]))
    store = IndexStore(tmp_path / "index.db", channels=channels)
    chunks = _chunks("first chunk", "second chunk", "third chunk", page=1)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    counter = _CountingEmbedder()
    hits = search(store, counter, "query", k=10, explain=True)
    assert counter.calls == 1
    assert [h.text for h in hits] == ["first chunk", "third chunk", "second chunk"]

    assert hits[0].score == pytest.approx(1 / 61 + 1 / 62)
    assert hits[0].explain is not None
    assert hits[0].explain.channels == {"a": 1, "b": 2}
    assert hits[0].explain.fused_rank == 1
    assert hits[0].explain.fused_score == pytest.approx(1 / 61 + 1 / 62)
    assert hits[0].explain.rerank_score is None

    assert hits[1].explain is not None
    assert hits[1].explain.channels == {"a": 3, "b": 1}
    assert hits[1].explain.fused_rank == 2
    assert hits[1].explain.fused_score == pytest.approx(1 / 63 + 1 / 61)

    assert hits[2].explain is not None
    assert hits[2].explain.channels == {"a": 2, "b": None}
    assert hits[2].explain.fused_rank == 3
    assert hits[2].explain.fused_score == pytest.approx(1 / 62)
    store.close()


def test_explain_is_absent_unless_asked(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    chunks = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("lec", "L/01.pdf", A, chunks, emb.encode([c.text for c in chunks]))

    default_hits = search(store, emb, "circular wait", k=5)
    false_hits = search(store, emb, "circular wait", k=5, explain=False)
    assert default_hits and all(h.explain is None for h in default_hits)
    assert false_hits and all(h.explain is None for h in false_hits)
    store.close()
