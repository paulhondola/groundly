import pytest


@pytest.fixture(scope="session", autouse=True)
def _ensure_docling_models(docling_models):
    return docling_models
