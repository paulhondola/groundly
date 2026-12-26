"""The fusion methods, by name."""

from groundly_rag.fusion.base import FusionMethod
from groundly_rag.fusion.rrf import rrf
from groundly_rag.fusion.score_sum import score_sum

METHODS: dict[str, FusionMethod] = {"rrf": rrf, "score-sum": score_sum}
