"""groundly/llm/rerank.py: lazy cross-encoder reranker. Fast tests only check
laziness (no model load on construction); real scoring is -m slow (test_slow_models.py)."""

import builtins

import pytest

from groundly.llm.rerank import RERANKER_HF_REVISION, RERANKER_MODEL, BgeReranker


def test_bge_reranker_exposes_compute_score():
    assert callable(BgeReranker().compute_score)


def test_bge_reranker_does_not_load_model_on_construction(monkeypatch):
    def must_not_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise AssertionError("FlagEmbedding must not be imported at construction")
        return real_import(name, *a, **k)

    import builtins

    real_import = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", must_not_import)
    BgeReranker()  # must not raise


def test_reranker_pin_is_a_hex_revision():
    assert RERANKER_MODEL == "BAAI/bge-reranker-v2-m3"
    assert len(RERANKER_HF_REVISION) == 40
    int(RERANKER_HF_REVISION, 16)  # valid hex sha


def test_bge_reranker_load_wraps_construction_failure_in_model_download_error(monkeypatch):
    from pathlib import Path

    from groundly.llm.embeddings import ModelDownloadError

    monkeypatch.setattr("groundly.llm.rerank.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.rerank.mlx_available", lambda: False)

    real_import = builtins.__import__

    def fail_flagembedding_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise RuntimeError("boom")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fail_flagembedding_import)

    with pytest.raises(ModelDownloadError) as exc_info, BgeReranker()._use():
        pass
    assert RERANKER_MODEL in str(exc_info.value)


def test_build_uses_mlx_when_available(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr("groundly.llm.rerank.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.rerank.mlx_available", lambda: True)
    monkeypatch.setattr(
        "groundly.llm.rerank.ensure_reranker_converted", lambda *a, **k: Path("/conv-rer")
    )
    monkeypatch.setattr("groundly.llm.rerank.MlxReranker", lambda *a, **k: ("mlx-model", a))
    with BgeReranker()._use() as model:
        assert model == ("mlx-model", (Path("/conv-rer"), Path("/fake/tokenizer.json")))


def test_build_wraps_reranker_conversion_failure_in_model_download_error(monkeypatch):
    from pathlib import Path

    from groundly.llm.embeddings import ModelDownloadError

    monkeypatch.setattr("groundly.llm.rerank.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.rerank.mlx_available", lambda: True)

    def fail(*a, **k):
        raise ModelDownloadError("converting bge-reranker-v2-m3 weights failed: boom")

    monkeypatch.setattr("groundly.llm.rerank.ensure_reranker_converted", fail)
    with pytest.raises(ModelDownloadError, match="boom"), BgeReranker()._use():
        pass


def test_shared_reranker_is_a_process_singleton_used_by_vector_retriever_default(monkeypatch):
    """One resident cross-encoder for every reranked `search` and `submit_tree`, not a
    fresh load per call (a reload costs about 3 s of load and warm-up per search)."""
    from pathlib import Path

    import groundly.llm.rerank as rerank_mod
    from groundly.core.store import SubjectStore
    from groundly.retrieval.vector import VectorRetriever

    monkeypatch.setattr(rerank_mod, "_shared", None)
    fake_instance = object()
    monkeypatch.setattr(rerank_mod, "BgeReranker", lambda: fake_instance)

    assert rerank_mod.shared_reranker() is rerank_mod.shared_reranker() is fake_instance
    retriever = VectorRetriever(SubjectStore(Path("/nonexistent/store.db")), rerank=True, top_k=1)
    assert retriever.reranker is fake_instance
