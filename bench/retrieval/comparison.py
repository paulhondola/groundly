"""Comparison and acceptance-gate helpers for Groundly retrieval benchmarks."""

import math
from typing import Any

QUALITY_LIMITS: dict[str, float] = {
    "hit_exact@8": 0.920,
    "hit_within1@8": 0.960,
    "mrr_within1@8": 0.815,
}
COLD_INDEX_S_LIMIT = 264.77
PEAK_FOOTPRINT_MB_LIMIT = 9823.0


def complete_footprint_mb(
    samples: dict[int, float | None],
    *,
    physical: bool,
) -> float | None:
    """Sum physical footprint in MiB only when every live process has a valid positive sample."""
    if not physical or not samples:
        return None
    total = 0.0
    for value in samples.values():
        if value is None or not math.isfinite(value) or value <= 0.0:
            return None
        total += float(value)
    return total


def quality_passes(scores: dict[str, float]) -> bool:
    """Return True iff every Phase 5a retrieval quality metric meets its inclusive gate."""
    for metric, limit in QUALITY_LIMITS.items():
        value = scores.get(metric)
        if value is None or not math.isfinite(value) or value < limit:
            return False
    return True


def footprint_conclusive(
    *,
    physical: bool,
    complete_peak_mb: float | None,
    extraction_covered: bool,
) -> bool:
    """A footprint run is conclusive only with physical complete peaks covering extraction."""
    return (
        physical
        and extraction_covered
        and complete_peak_mb is not None
        and math.isfinite(complete_peak_mb)
        and complete_peak_mb > 0.0
    )


def query_ranks(
    labelled: list[dict[str, Any]],
    hits: list[list[tuple[Any, ...]]],
    k: int = 8,
) -> list[dict[str, Any]]:
    """Compute 1-based exact and within-1-page ranks for each labelled query."""
    ranks: list[dict[str, Any]] = []
    for index, (lab, got) in enumerate(zip(labelled, hits)):
        window = got[:k]
        target_file = lab["file"]
        target_page = lab["page"]
        exact_rank = next(
            (
                i
                for i, hit in enumerate(window, 1)
                if hit[0] == target_file and hit[1] is not None and hit[1] == target_page
            ),
            None,
        )
        within1_rank = next(
            (
                i
                for i, hit in enumerate(window, 1)
                if hit[0] == target_file and hit[1] is not None and abs(hit[1] - target_page) <= 1
            ),
            None,
        )
        ranks.append(
            {
                "index": index,
                "file": target_file,
                "page": target_page,
                "exact_rank": exact_rank,
                "within1_rank": within1_rank,
            }
        )
    return ranks
