"""The settings a CUDA device changes, checked where the model libraries receive them."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest
from groundly_rag import reranker as reranker_mod
from groundly_rag.embedding import embeddings as embeddings_mod
from groundly_rag.embedding.embeddings import BgeM3Embedder, cuda_available, forward_batch
from groundly_rag.extraction import extract_worker
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelStore
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.reranker import BgeReranker


def _fake_torch(monkeypatch, *, cuda):
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda))
    monkeypatch.setitem(sys.modules, "torch", torch)


@pytest.fixture
def torch_engine(monkeypatch, tmp_path):
    """Both models installed for the torch engine, and a FlagEmbedding that records its calls."""
    for module in (embeddings_mod, reranker_mod):
        monkeypatch.setattr(module, "mlx_available", lambda: False)
    calls = []

    class FakeEmbedder:
        def __init__(self, path, use_fp16):
            calls.append(("embedder", use_fp16))

        def encode(self, texts, *, batch_size, **_):
            calls.append(("encode", batch_size))
            dense = np.eye(len(texts), EMBEDDING_DIM, dtype=np.float32)
            return {"dense_vecs": dense, "lexical_weights": [{} for _ in texts]}

    class FakeReranker:
        def __init__(self, path, use_fp16):
            calls.append(("reranker", use_fp16))

        def compute_score(self, pairs, *, batch_size):
            calls.append(("score", batch_size))
            return [0.0] * len(pairs)

    fake = SimpleNamespace(BGEM3FlagModel=FakeEmbedder, FlagReranker=FakeReranker)
    monkeypatch.setitem(sys.modules, "FlagEmbedding", fake)
    specs = catalog(mlx=False)
    for name in ("bge-m3", "bge-reranker-v2-m3"):
        (tmp_path / name / specs[name].folder).mkdir(parents=True)
    return ModelStore(tmp_path, specs, []), calls


@pytest.mark.parametrize(("cuda", "batch"), [(True, 4), (False, 1)])
def test_torch_models_follow_the_device(monkeypatch, torch_engine, cuda, batch):
    store, calls = torch_engine
    _fake_torch(monkeypatch, cuda=cuda)
    embedder = BgeM3Embedder(store, idle_seconds=0)
    embedder.encode(["a"])
    list(embedder.encode_stream(["a", "b"]))
    BgeReranker(store, idle_seconds=0).compute_score([("q", "p")])
    assert calls == [
        ("embedder", True),
        ("encode", batch),
        ("encode", batch),
        ("reranker", cuda),
        ("score", batch),
    ]


def test_the_cuda_check_never_imports_torch(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    assert cuda_available() is False
    assert forward_batch() == 1
    assert "torch" not in sys.modules


@pytest.mark.parametrize("lang", [None, "latin"])
@pytest.mark.parametrize("cuda", [True, False])
def test_ocr_uses_cuda_only_when_onnxruntime_offers_it(monkeypatch, lang, cuda):
    import onnxruntime
    from docling.datamodel.base_models import InputFormat

    providers = ["CUDAExecutionProvider"] * cuda + ["CPUExecutionProvider"]
    preloaded = []
    monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: providers)
    monkeypatch.setattr(onnxruntime, "preload_dlls", lambda: preloaded.append(1))
    extract_worker._converter.cache_clear()
    try:
        converter = extract_worker._converter(lang)
    finally:
        extract_worker._converter.cache_clear()
    expected = {"Rec.lang_type": lang} if lang else {}
    if cuda:
        expected["EngineConfig.onnxruntime.use_cuda"] = True
    for fmt in (InputFormat.PDF, InputFormat.IMAGE):
        options = converter.format_to_options[fmt].pipeline_options.ocr_options
        assert options.rapidocr_params == expected
    assert len(preloaded) == cuda


def test_a_broken_onnxruntime_is_the_environments_failure_not_the_files(monkeypatch):
    """The indexer drops a bad file's earlier passages and keeps them when a model can't load."""
    import onnxruntime

    def broken():
        raise RuntimeError("libcudart.so: cannot open shared object file")

    monkeypatch.setattr(onnxruntime, "get_available_providers", broken)
    extract_worker._converter.cache_clear()
    with pytest.raises(SystemExit) as exit_info:
        extract_worker._converter(None)
    assert exit_info.value.code == extract_worker.EXIT_MODEL_UNAVAILABLE
