"""The RAG service's pinned constants. The embedding model and its hf_revision are the
interchange compatibility contract: changing them is a full re-index, never a tweak."""

import re
from dataclasses import dataclass

from groundly_contracts.runtime import home

__all__ = [
    "CHUNK_MAX_TOKENS",
    "DEFAULT_READER",
    "EMBEDDING_DIM",
    "EMBEDDING_MODEL",
    "HF_REVISION",
    "IngestionSettings",
    "home",
    "validate_ocr_lang",
]

DEFAULT_READER = "docling"
EMBEDDING_MODEL = "BAAI/bge-m3"
HF_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBEDDING_DIM = 1024
CHUNK_MAX_TOKENS = 512

_OCR_LANG = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")


def validate_ocr_lang(lang: str) -> str:
    """An OCR language name reaches the extraction worker's argv, so it stays one bare token:
    no option prefix, console markup or control bytes."""
    if not _OCR_LANG.fullmatch(lang):
        raise ValueError(
            f"invalid OCR language {lang!r} — use up to 32 letters, digits, '-' or '_', "
            "starting with a letter"
        )
    return lang


@dataclass(frozen=True)
class IngestionSettings:
    timeout_seconds: float = 300  # seconds without a finished page (whole file if one piece)
    max_image_pixels: int = 100_000_000
    max_pages: int = 2000
    max_file_size_mb: float | None = None  # None/0 = no limit
