"""Granite's packaging: what installing it needs, and who never loads it."""

import platform
import subprocess
import sys
from pathlib import Path

import pytest
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.models.store import ModelMissing, default_store


@pytest.fixture
def cached_granite() -> Path:
    """Granite's folder in the test cache, apart from the required models'. Never downloaded."""
    try:
        return default_store(Path.home() / ".cache" / "groundly-tests" / "optional").path("granite")
    except ModelMissing as exc:
        pytest.skip(str(exc))


def test_rags_process_loads_no_engine_library():
    code = (
        "import sys, groundly_rag.app, groundly_rag.engines; "
        "print([m for m in ('mlx_vlm', 'mineru_vl_utils', 'torch', 'docling') if m in sys.modules])"
    )
    out = subprocess.run(
        [sys.executable, "-P", "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


@pytest.mark.slow
@pytest.mark.skipif(
    (sys.platform, platform.machine()) != ("darwin", "arm64"), reason="MLX needs Apple Silicon"
)
def test_the_child_can_import_mlx_vlm(tmp_path):
    """In the environment the extraction child gets, without weights."""
    code = (
        "import mlx_vlm; from docling.pipeline.vlm_pipeline import VlmPipeline; print('imported')"
    )
    extractor = SubprocessExtractor(
        argv=[sys.executable, "-P", "-c", code], docling=tmp_path, engine_model=tmp_path
    )
    with extractor:
        extractor._start()
        child = extractor._proc
        assert child is not None and child.stdout is not None and extractor._tmp is not None
        status = child.wait(timeout=180)
        assert status == 0, (Path(extractor._tmp.name) / "stderr.log").read_text()
