"""The settings a CUDA device changes, checked where the model libraries receive them."""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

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


def _onnxruntime(monkeypatch, *, cuda):
    import onnxruntime

    providers = ["CUDAExecutionProvider"] * cuda + ["CPUExecutionProvider"]
    preloaded = []
    monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: providers)
    monkeypatch.setattr(onnxruntime, "preload_dlls", lambda: preloaded.append(1))
    return preloaded


@pytest.fixture
def fresh_worker():
    """The worker keeps its converter and its GPU check for the process."""
    cached = (extract_worker._converter, extract_worker._cuda_ocr)
    for fn in cached:
        fn.cache_clear()
    yield
    for fn in cached:
        fn.cache_clear()


class _FakeConverter:
    """Stands in for docling's DocumentConverter: two pages, and the errors a test asks for."""

    errors: ClassVar[list] = []
    status = None
    options: ClassVar[dict] = {}

    def __init__(self, format_options):
        type(self).options = format_options

    def initialize_pipeline(self, _format):
        pass

    def convert(self, _path, *, page_range, raises_on_error=True):
        from docling.datamodel.base_models import ConversionStatus
        from docling.exceptions import ConversionError
        from docling_core.types.doc import DoclingDocument, PageItem, Size

        if raises_on_error and self.status is ConversionStatus.FAILURE:
            raise ConversionError("Conversion failed")
        doc = DoclingDocument(name="scan")
        for n in (1, 2):
            doc.pages[n] = PageItem(page_no=n, size=Size(width=100, height=100))
        return SimpleNamespace(
            document=doc,
            errors=self.errors,
            status=self.status,
            input=SimpleNamespace(page_count=2),
        )


def _read_scan(monkeypatch, *, stage, status="partial_success", cuda=True):
    """The pages the worker reads when page 2 failed in one of docling's stages."""
    from docling.datamodel.base_models import ConversionStatus, DoclingComponentType, ErrorItem

    _onnxruntime(monkeypatch, cuda=cuda)
    error = ErrorItem(
        component_type=DoclingComponentType.MODEL,
        module_name=stage,
        # RapidOCR hands on a whole traceback
        error_message="Traceback (most recent call last):\n  File x\nFail: Failed to allocate memory\n",
        page_no=2,
    )
    monkeypatch.setattr(_FakeConverter, "errors", [error])
    monkeypatch.setattr(_FakeConverter, "status", ConversionStatus(status))
    monkeypatch.setattr("docling.document_converter.DocumentConverter", _FakeConverter)
    return [n for n, _ in extract_worker.docling_pages(Path("scan.pdf"), None, None)]


@pytest.mark.parametrize("lang", [None, "latin"])
@pytest.mark.parametrize("cuda", [True, False])
def test_ocr_uses_cuda_only_when_onnxruntime_offers_it(monkeypatch, fresh_worker, lang, cuda):
    from docling.datamodel.base_models import ConversionStatus, InputFormat

    preloaded = _onnxruntime(monkeypatch, cuda=cuda)
    monkeypatch.setattr(_FakeConverter, "status", ConversionStatus.SUCCESS)
    monkeypatch.setattr("docling.document_converter.DocumentConverter", _FakeConverter)
    assert len(list(extract_worker.docling_pages(Path("scan.pdf"), None, lang))) == 2
    expected = {"Rec.lang_type": lang} if lang else {}
    if cuda:
        expected["EngineConfig.onnxruntime.use_cuda"] = True
    for fmt in (InputFormat.PDF, InputFormat.IMAGE):
        options = _FakeConverter.options[fmt].pipeline_options.ocr_options
        assert options.rapidocr_params == expected
    assert len(preloaded) == cuda


def test_rapidocr_has_the_option_that_turns_cuda_on():
    """RapidOCR ignores an option it doesn't know, and OCR would stay on the CPU unnoticed."""
    import rapidocr
    import yaml

    config = yaml.safe_load((Path(rapidocr.__file__).parent / "config.yaml").read_text("utf-8"))
    assert config["EngineConfig"]["onnxruntime"]["use_cuda"] is False


@pytest.mark.parametrize("status", ["partial_success", "failure"])
@pytest.mark.parametrize("stage", ["ocr", "layout", "table"])
def test_a_page_the_gpu_failed_on_fails_the_file(monkeypatch, fresh_worker, capsys, stage, status):
    """docling returns such a page blank, so the file would count as indexed without it."""
    from docling.pipeline.standard_pdf_pipeline import STAGE_FAILURE_CATEGORY

    assert stage in STAGE_FAILURE_CATEGORY  # docling's own name for it
    with pytest.raises(SystemExit) as exit_info:
        _read_scan(monkeypatch, stage=stage, status=status)
    assert exit_info.value.code == extract_worker.EXIT_MODEL_UNAVAILABLE
    cause = capsys.readouterr().err.strip().splitlines()[-1]
    assert cause == (
        f"the GPU failed while reading page 2 ({stage}): Fail: Failed to allocate memory"
    )


@pytest.mark.parametrize(("stage", "cuda"), [("preprocess", True), ("ocr", False)])
def test_other_failed_pages_are_read_as_before(monkeypatch, fresh_worker, stage, cuda):
    assert _read_scan(monkeypatch, stage=stage, cuda=cuda) == [1, 2]


def test_an_unreadable_file_still_fails_as_a_file_with_cuda(monkeypatch, fresh_worker):
    with pytest.raises(RuntimeError, match="Failed to allocate memory"):
        _read_scan(monkeypatch, stage="preprocess", status="failure")


def _break_onnxruntime(monkeypatch):
    import onnxruntime

    def broken():
        raise RuntimeError("libcudart.so: cannot open shared object file")

    monkeypatch.setattr(onnxruntime, "get_available_providers", broken)


def test_a_broken_onnxruntime_is_the_environments_failure_not_the_files(monkeypatch, fresh_worker):
    """The indexer drops a bad file's earlier passages and keeps them when a model can't load."""
    _break_onnxruntime(monkeypatch)
    with pytest.raises(SystemExit) as exit_info:
        list(extract_worker.docling_pages(Path("scan.pdf"), None, None))
    assert exit_info.value.code == extract_worker.EXIT_MODEL_UNAVAILABLE


def test_a_file_that_needs_no_ocr_never_asks_onnxruntime(monkeypatch, fresh_worker, tmp_path):
    _break_onnxruntime(monkeypatch)
    notes = tmp_path / "notes.md"
    notes.write_text("# Trees\n\nA tree has no cycles.\n")
    (page,) = extract_worker._extract_docling_pages(notes)
    assert "A tree has no cycles." in [block.text for block in page.blocks]
