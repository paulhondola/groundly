import hashlib
import subprocess
import sys

import pytest
from groundly_rag.embedder import BgeM3, HashEmbedder
from groundly_rag.pins import EMBEDDING_DIM


def test_importing_the_rag_app_loads_no_model_stack():
    code = (
        "import sys, groundly_rag.app, groundly_rag.embedder; "
        "print(sorted(m for m in ('torch','docling','FlagEmbedding','transformers','mlx') "
        "if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_hash_embedder_encode_returns_dense_and_sparse_word_bucket_weights():
    emb = HashEmbedder()
    [(dense, sparse), (empty_dense, empty_sparse)] = emb.encode(["alpha beta alpha", ""])
    assert len(dense) == EMBEDDING_DIM
    alpha_bucket = (
        int.from_bytes(hashlib.blake2b(b"alpha", digest_size=4).digest(), "big") % EMBEDDING_DIM
    )
    beta_bucket = (
        int.from_bytes(hashlib.blake2b(b"beta", digest_size=4).digest(), "big") % EMBEDDING_DIM
    )
    if alpha_bucket != beta_bucket:
        assert sparse == {
            alpha_bucket: pytest.approx(2 / 3),
            beta_bucket: pytest.approx(1 / 3),
        }
    assert empty_dense[0] == 1.0
    assert empty_sparse == {}
    assert BgeM3 is not None
