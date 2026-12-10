"""The embedder the service uses: bge-m3 dense rows, loaded on the first call, never at import."""

import hashlib
import math
import re
from typing import Any, Protocol

from groundly_rag.pins import EMBEDDING_DIM


class Embedder(Protocol):
    def encode_dense(self, texts: list[str]) -> list[Any]:
        """One dense row (a float sequence or a numpy array) per text."""
        ...


class BgeM3Dense:
    """Dense rows from the process-wide bge-m3 (MLX on Apple Silicon, FlagEmbedding elsewhere).
    The engine module is imported on the first call, so importing the app loads no model."""

    def encode_dense(self, texts: list[str]) -> list[Any]:
        from groundly_rag.embedding.embeddings import shared_embedder

        # Streamed in bounded batches as numpy fp32 rows: a whole textbook never sits in RAM
        # as boxed Python floats.
        return [row for row, _sparse in shared_embedder().encode_stream(texts)]


_WORD = re.compile(r"\w+")


class HashEmbedder:
    """Deterministic test stub: lowercase word tokens hashed into EMBEDDING_DIM buckets,
    L2-normalized. Shared words make vectors close; no model is involved."""

    def encode_dense(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    @staticmethod
    def _one(text: str) -> list[float]:
        vec = [0.0] * EMBEDDING_DIM
        for word in _WORD.findall(text.lower()):
            digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
            vec[int.from_bytes(digest, "big") % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]
