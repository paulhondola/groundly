"""The fusion methods, by name."""

from groundly_rag.fusion.base import FusionMethod
from groundly_rag.fusion.rrf import rrf

METHODS: dict[str, FusionMethod] = {"rrf": rrf}
