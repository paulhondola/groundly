"""Reciprocal rank fusion: each channel gives a passage 1 / (60 + its place)."""

from collections.abc import Sequence

from groundly_rag.fusion.base import Ranking, best_first

RRF_K = 60  # standard reciprocal-rank-fusion constant


def rrf(rankings: Sequence[Ranking]) -> Ranking:
    """Reads each passage's place, never its score."""
    totals: dict[int, float] = {}
    found_by: dict[int, int] = {}
    for ranking in rankings:
        for place, (doc_id, _) in enumerate(ranking, 1):
            totals[doc_id] = totals.get(doc_id, 0.0) + 1.0 / (RRF_K + place)
            found_by[doc_id] = found_by.get(doc_id, 0) + 1
    return best_first(totals, found_by)
