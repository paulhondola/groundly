"""The engines that read PDFs and images beside Docling, which reads every other type on every
index. A preset names its engine; the reading itself happens in the extraction child.

Imports no model library: an engine's `read_pages` imports its own when it is called."""

import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.util import find_spec

from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.extraction import granite, mineru
from groundly_rag.extraction.extract_worker import PageReader
from groundly_rag.models.catalog import ModelSpec


@dataclass(frozen=True)
class Engine:
    name: str  # also the reader's name in the extraction child
    title: str  # in causes
    version: Callable[[], str]  # raised whenever the output can change
    read_pages: PageReader  # (path, pages, ocr_lang) -> (page number, one-page document)
    model: str | None = None  # an optional model of the catalog
    # What else changes the output.
    settings: Callable[[], Mapping[str, str | int | float]] = dict
    cannot_run: Callable[[], str | None] = lambda: None  # why not on this computer


class CannotBuild(Exception):
    """An index job is refused because the preset's engine can't run here; str() is the cause."""


def has_nvidia_gpu() -> bool:
    """Asked of torch in a short child, which alone imports it, and never on a Mac."""
    if sys.platform == "darwin":
        return False
    ask = "import sys, torch; sys.exit(not torch.cuda.is_available())"
    try:
        return (
            subprocess.run(
                [sys.executable, "-P", "-c", ask],  # -P: no import from the cwd
                timeout=45,  # Core waits 60 seconds for the reply this is asked in
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        )
    except subprocess.TimeoutExpired:
        raise CannotBuild(
            "Groundly couldn't check for an NVIDIA GPU within 45 seconds — try again"
        ) from None


def model_revisions(engine: Engine, specs: Mapping[str, ModelSpec]) -> dict[str, str]:
    """The revisions an extraction of this engine's is keyed by."""
    if engine.model is None:
        return {}
    return {file.repo: file.revision for file in specs[engine.model].files}


def _cannot_run_a_model(title: str) -> str | None:
    able = mlx_available() if sys.platform == "darwin" else has_nvidia_gpu()
    return (
        None if able else f"{title} needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU"
    )


def _mineru_cannot_run() -> str | None:
    if cause := _cannot_run_a_model("MinerU"):
        return cause
    if find_spec("mineru_vl_utils") is None:  # it imports nothing
        return "MinerU isn't part of this install — install `groundly[research]`"
    return None


ENGINES: dict[str, Engine] = {
    "granite": Engine(
        "granite",
        "Granite",
        granite.version,
        granite.read_pages,
        model="granite",
        settings=granite.settings,
        cannot_run=lambda: _cannot_run_a_model("Granite"),
    ),
    "mineru": Engine(
        "mineru",
        "MinerU",
        mineru.version,
        mineru.read_pages,
        model="mineru",
        settings=mineru.settings,
        cannot_run=_mineru_cannot_run,
    ),
}
