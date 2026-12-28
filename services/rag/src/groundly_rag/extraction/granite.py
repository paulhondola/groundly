"""Granite-Docling 258M reads PDFs and images through Docling's VlmPipeline: MLX on a Mac,
transformers on an NVIDIA GPU. One page per conversion, so a finished page is handed on at once
and a page the model didn't finish is named.

Runs in the extraction child, with the model's folder in GROUNDLY_ENGINE_MODEL. Imports no model
library until it is called; `ocr_lang` means nothing to this model."""

import functools
import os
import re
import sys
import warnings
from collections.abc import Iterator
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from groundly_contracts.paths import without_path

from groundly_rag.extraction.failures import EngineUnavailable, PageFailed, gpu_failed

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter
    from docling_core.types.doc import DoclingDocument

MAX_TOKENS = 8192  # the output limit of one page
SCALE = 2.0  # the render scale of a page
# A tag, whole, or cut off at the end of an answer
_TAG = re.compile(r"<[/A-Za-z_|][^<>]*>|<(?:[/A-Za-z_|][^<>]*)?$")


def _runtime() -> str:
    return "mlx" if sys.platform == "darwin" else "transformers"


def version() -> str:
    library = "mlx-vlm" if _runtime() == "mlx" else "transformers"
    return f"{metadata.version('docling')}+{metadata.version(library)}+groundly.1"


def settings() -> dict[str, str | int | float]:
    return {"runtime": _runtime(), "output_limit": MAX_TOKENS, "render_scale": SCALE}


@functools.cache
def _converter(model: Path) -> "DocumentConverter":
    """One converter a process, with its model loaded."""
    from docling.datamodel import vlm_model_specs
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import VlmPipelineOptions
    from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
    from docling.pipeline.vlm_pipeline import VlmPipeline

    # Docling warns about these options on stderr, whose last line names a file's failure.
    warnings.filterwarnings("ignore", "Using legacy VLM options", DeprecationWarning)
    mlx = _runtime() == "mlx"
    spec = (
        vlm_model_specs.GRANITEDOCLING_MLX if mlx else vlm_model_specs.GRANITEDOCLING_TRANSFORMERS
    )
    options = VlmPipelineOptions(
        vlm_options=spec.model_copy(update={"max_new_tokens": MAX_TOKENS, "scale": SCALE}),
        artifacts_path=model,
    )
    if not mlx:
        # never "auto": Docling's options for this model also allow the CPU
        options.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CUDA)
    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_cls=VlmPipeline, pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(
                pipeline_cls=VlmPipeline, pipeline_options=options
            ),
        }
    )
    converter.initialize_pipeline(InputFormat.PDF)  # images share this pipeline
    return converter


def _lines(error: BaseException) -> list[str]:
    return [line.strip() for line in str(error).splitlines() if line.strip()]


def _cause(error: BaseException) -> str:
    """The last line of what was raised first: Docling's own message around it says nothing."""
    while error.__cause__ is not None:
        error = error.__cause__
    named = type(error).__name__
    lines = _lines(error)
    # A path would cost the whole cause, page number included, further up.
    return without_path(lines[-1], named) or named if lines else named


def _at_limit(response: Any) -> bool:
    from docling.datamodel.base_models import VlmStopReason

    full = (response.num_tokens or 0) >= MAX_TOKENS
    if _runtime() == "mlx":
        # MLX reports no stop reason on a normal end, so the count backs it up
        return full or response.stop_reason == VlmStopReason.LENGTH
    # transformers counts the prompt and the picture too, so a long page can end normally above
    # the limit. A normal end leaves `</doctag` in the answer: Docling strips the rest of it.
    return full and not response.text.rstrip().rstrip(">").endswith("</doctag")


def _holds_text(document: "DoclingDocument") -> bool:
    """Page headers and footers count, which `iterate_items` leaves out by default."""
    return any(item.text.strip() for item in document.texts) or any(
        cell.text.strip() for table in document.tables for cell in table.data.table_cells
    )


def _read_page(converter: "DocumentConverter", path: Path, n: int) -> "DoclingDocument":
    try:
        result = converter.convert(path, page_range=(n, n))
    except Exception as error:
        if gpu_failed(error):
            raise EngineUnavailable(f"the GPU failed while Granite read page {n}") from error
        raise PageFailed(n, f"Granite failed: {_cause(error)}") from error
    response = result.pages[0].predictions.vlm_response if result.pages else None
    if response is None:
        raise PageFailed(n, "Granite gave no answer")
    if _at_limit(response):
        raise PageFailed(n, "Granite reached its output limit, probably by repeating itself")
    if _TAG.sub("", response.text).strip() and not _holds_text(result.document):
        raise PageFailed(n, "Granite's answer couldn't be read")
    return result.document


def read_pages(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, DoclingDocument]]":
    """Each page as Docling's document of it, which numbers it 1."""
    assert pages is not None, "the worker counts the pages of an engine's file"
    try:
        # before the first page, so that a load failure isn't a page's
        converter = _converter(Path(os.environ["GROUNDLY_ENGINE_MODEL"]))
    except Exception as error:
        line = next(iter(_lines(error)), type(error).__name__)
        raise EngineUnavailable(f"Granite's model couldn't be loaded: {line}") from error
    for n in pages:
        yield n, _read_page(converter, path, n)
