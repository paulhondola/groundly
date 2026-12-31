"""MinerU: what installing it needs. The test with the real library is skipped without the
`research` extra."""

import importlib.util
import platform
import sys
from pathlib import Path

import pytest
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.models.store import ModelMissing, default_store


@pytest.fixture
def cached_mineru() -> Path:
    """MinerU's folder in the test cache, apart from the required models'. Never downloaded."""
    try:
        return default_store(Path.home() / ".cache" / "groundly-tests" / "optional").path("mineru")
    except ModelMissing as exc:
        pytest.skip(str(exc))


@pytest.mark.slow
@pytest.mark.skipif(
    (sys.platform, platform.machine()) != ("darwin", "arm64"), reason="MLX needs Apple Silicon"
)
@pytest.mark.skipif(
    importlib.util.find_spec("mineru_vl_utils") is None, reason="needs groundly[research]"
)
def test_the_child_can_import_mineru(tmp_path):
    """In the environment the extraction child gets, without weights."""
    code = "import mlx_vlm; from mineru_vl_utils import MinerUClient; print('imported')"
    extractor = SubprocessExtractor(
        argv=[sys.executable, "-P", "-c", code], docling=tmp_path, engine_model=tmp_path
    )
    with extractor:
        extractor._start()
        child = extractor._proc
        assert child is not None and child.stdout is not None and extractor._tmp is not None
        status = child.wait(timeout=180)
        assert status == 0, (Path(extractor._tmp.name) / "stderr.log").read_text()
