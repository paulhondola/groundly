"""The embedder the service uses: bge-m3 dense and sparse rows, loaded on the first call,
never at import."""

import hashlib
import math
import re
from typing import Any, Protocol

from groundly_rag.pins import EMBEDDING_DIM

Encoded = tuple[Any, dict[int, float]]


class Embedder(Protocol):
    def encode(self, texts: list[str]) -> list[Encoded]:
        """One (dense row, sparse token weights) pair per text."""
        ...


class BgeM3:
    """Dense and sparse rows from the process-wide bge-m3 (MLX on Apple Silicon, FlagEmbedding
    elsewhere). The engine module is imported on the first call, so importing the app loads no
    model."""

    def encode(self, texts: list[str]) -> list[Encoded]:
        from groundly_rag.embedding.embeddings import shared_embedder

        # Streamed in bounded batches as numpy fp32 rows: a whole textbook never sits in RAM
        # as boxed Python floats.
        return [(row, sparse) for row, sparse in shared_embedder().encode_stream(texts)]


_WORD = re.compile(r"\w+")


class HashEmbedder:
    """Deterministic test stub: lowercase word tokens hashed into EMBEDDING_DIM buckets,
    L2-normalized for dense and term-frequency weighted for sparse. No model is involved."""

    def encode(self, texts: list[str]) -> list[Encoded]:
        return [self._one(t) for t in texts]

    @staticmethod
    def _one(text: str) -> Encoded:
        vec = [0.0] * EMBEDDING_DIM
        counts: dict[int, int] = {}
        words = _WORD.findall(text.lower())
        for word in words:
            digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
            bucket = int.from_bytes(digest, "big") % EMBEDDING_DIM
            vec[bucket] += 1.0
            counts[bucket] = counts.get(bucket, 0) + 1
        n_words = len(words)
        if n_words == 0:
            vec[0] = 1.0
            return vec, {}
        norm = math.sqrt(sum(v * v for v in vec))
        dense = [v / norm for v in vec]
        sparse = {bucket: count / n_words for bucket, count in counts.items()}
        return dense, sparse
