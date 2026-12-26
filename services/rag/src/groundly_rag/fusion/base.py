"""What a fusion method is, and the order every method's result keeps."""

from collections.abc import Sequence
from typing import Protocol

Ranking = list[tuple[int, float]]
"""Passage ID and score, best first."""


class FusionMethod(Protocol):
    def __call__(self, rankings: Sequence[Ranking]) -> Ranking:
        """One ranking out of the channels' rankings. Pure function, no I/O."""
        ...


def best_first(totals: dict[int, float], found_by: dict[int, int]) -> Ranking:
    """Higher total first, then found by more channels, then the lower ID: otherwise a stable
    sort would hand equal totals to whichever channel was passed first."""
    return sorted(totals.items(), key=lambda kv: (kv[1], found_by[kv[0]], -kv[0]), reverse=True)
