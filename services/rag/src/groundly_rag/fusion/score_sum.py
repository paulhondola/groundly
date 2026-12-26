"""Score sum: each channel's scores are stretched to 0-1 for the query, then added."""

from collections.abc import Sequence

from groundly_rag.fusion.base import Ranking, best_first


def score_sum(rankings: Sequence[Ranking]) -> Ranking:
    """A channel's best passage gets 1 from it and its worst 0; a list of equal scores gives 1
    to each. A channel that didn't return a passage adds nothing."""
    totals: dict[int, float] = {}
    found_by: dict[int, int] = {}
    for ranking in rankings:
        if not ranking:
            continue
        lowest = min(score for _, score in ranking)
        spread = max(score for _, score in ranking) - lowest
        for doc_id, score in ranking:
            stretched = (score - lowest) / spread if spread else 1.0
            totals[doc_id] = totals.get(doc_id, 0.0) + stretched
            found_by[doc_id] = found_by.get(doc_id, 0) + 1
    return best_first(totals, found_by)
