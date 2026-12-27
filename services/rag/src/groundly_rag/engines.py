"""The engines that read PDFs and images beside Docling, which reads every other type on every
index. A preset names its engine; the reading itself happens in the extraction child.

Imports no model library: an engine's `read_pages` imports its own when it is called."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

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


ENGINES: dict[str, Engine] = {}


def model_revisions(engine: Engine, specs: Mapping[str, ModelSpec]) -> dict[str, str]:
    """The revisions an extraction of this engine's is keyed by."""
    if engine.model is None:
        return {}
    return {file.repo: file.revision for file in specs[engine.model].files}
