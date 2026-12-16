import pytest
from groundly_rag.chunking import StructuralChunker
from groundly_rag.pipeline import OfflineTokenizer


@pytest.fixture(scope="session", autouse=True)
def _ensure_docling_models(docling_models):
    return docling_models


@pytest.fixture
def stub_chunker() -> StructuralChunker:
    """Deterministic offline structural chunker for stub-worker tests."""
    return StructuralChunker(OfflineTokenizer())
