"""Retrieval profiles: what a search uses besides its query. Every fusion method gives the
profile of its own name. The gates take no profile."""

from dataclasses import dataclass

from groundly_rag.fusion import METHODS

CHANNEL_K = 50  # candidates pulled per channel before fusion
RERANK_POOL = 12  # minimum fused candidates passed to the cross-encoder
DEFAULT = "rrf"


@dataclass(frozen=True)
class Profile:
    name: str
    channels: tuple[str, ...]
    depth: int
    fusion: str
    pool: int

    def rerank_pool(self, k: int, rerank: bool) -> int | None:
        """How many fused passages the reranker reads for `k` results; None without it."""
        return max(self.pool, k) if rerank else None


class UnknownProfile(LookupError):
    def __init__(self) -> None:
        # The names that exist, never what was asked for.
        super().__init__(f"unknown profile — use one of: {', '.join(METHODS)}")


def find(name: str | None) -> Profile:
    """The profile of that name, the default one without a name."""
    if name is None:
        name = DEFAULT
    if name not in METHODS:
        raise UnknownProfile
    return Profile(name, ("dense", "sparse", "bm25"), CHANNEL_K, name, RERANK_POOL)
