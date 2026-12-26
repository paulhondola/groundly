import pytest
from groundly_rag.fusion.rrf import RRF_K, rrf
from groundly_rag.fusion.score_sum import score_sum


def _ranked(*ids):
    """A channel's ranking of `ids`, with falling scores."""
    return [(doc_id, float(len(ids) - place)) for place, doc_id in enumerate(ids)]


def test_rrf_constant_matches_v1():
    assert RRF_K == 60


def test_rrf_fuses_multiple_rankings_by_reciprocal_rank():
    fused = rrf([_ranked(1, 2, 3), _ranked(2, 1, 3)])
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
    fused = rrf([_ranked(5, 1, 9)])
    assert [doc_id for doc_id, _ in fused] == [5, 1, 9]


def test_rrf_breaks_ties_by_cross_ranking_agreement():
    """Equal RRF scores must not be resolved by argument order. Both list A's rank-0 and
    list B's rank-0 score 1/61, and a stable `sorted` would hand rank 1 to whichever list
    came first. Id 7 is found by both channels and must win."""
    fused = rrf([_ranked(1, 7), _ranked(7, 2)])
    ids = [doc_id for doc_id, _ in fused]
    assert ids[0] == 7  # 1/61 + 1/62, strictly higher than either singleton
    # 1 and 2 are exactly tied at 1/61 each; order must be deterministic, not positional
    assert set(ids[1:]) == {1, 2}
    assert rrf([_ranked(1, 7), _ranked(7, 2)]) == rrf([_ranked(1, 7), _ranked(7, 2)])


def test_rrf_tie_break_is_independent_of_argument_order():
    """The same two rankings swapped must produce the same fused order — that is the
    whole point of not letting `sorted`'s stability decide."""
    a = rrf([_ranked(3), _ranked(4)])
    b = rrf([_ranked(4), _ranked(3)])
    assert a == b
    assert a == [(3, pytest.approx(1 / 61)), (4, pytest.approx(1 / 61))]


def test_rrf_reads_places_only():
    scored = rrf([[(5, 0.9), (1, 0.8)], [(1, 40.0), (9, 2.0)]])
    assert rrf([[(5, -1.0), (1, -7.0)], [(1, 0.2), (9, 0.2)]]) == scored


def test_score_sum_adds_the_stretched_scores():
    dense = [(1, 0.875), (4, 0.59375), (5, 0.5)]  # 1.0, 0.25, 0.0
    sparse = [(2, 8.0), (4, 5.0), (5, 4.0)]  # 1.0, 0.25, 0.0
    bm25 = [(3, 12.0), (4, 3.0), (5, 2.0)]  # 1.0, 0.1, 0.0
    fused = score_sum([dense, sparse, bm25])
    assert [i for i, _ in fused] == [1, 2, 3, 4, 5]
    assert [s for _, s in fused] == pytest.approx([1.0, 1.0, 1.0, 0.6, 0.0])
    # One channel alone puts a passage first; under RRF the ones all three found come first.
    assert [i for i, _ in rrf([dense, sparse, bm25])] == [4, 5, 1, 2, 3]


@pytest.mark.parametrize(
    ("rankings", "fused"),
    [
        ([[(3, 0.2)]], [(3, 1.0)]),
        ([[(4, 2.0), (3, 2.0)]], [(3, 1.0), (4, 1.0)]),
        ([[], [(1, 5.0)]], [(1, 1.0)]),
        ([], []),
        ([[(7, 2.0), (8, 1.0)], [(8, 5.0), (7, 1.0)]], [(7, 1.0), (8, 1.0)]),
        ([[(9, 3.0), (2, 1.0)], [(5, 4.0), (9, 2.0)]], [(9, 1.0), (5, 1.0), (2, 0.0)]),
    ],
    ids=[
        "a list of one",
        "equal scores",
        "an empty list",
        "no list",
        "equal totals: lower ID",
        "equal totals: more channels first",
    ],
)
def test_score_sum_at_its_edges(rankings, fused):
    assert score_sum(rankings) == fused
