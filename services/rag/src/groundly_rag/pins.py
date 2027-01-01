"""The RAG service's pinned constants. The embedding model and its hf_revision are the
interchange compatibility contract: changing them is a full re-index, never a tweak."""

import re
from dataclasses import dataclass

from groundly_contracts.runtime import home

__all__ = [
    "CHUNK_MAX_TOKENS",
    "DEFAULT_READER",
    "DOCLING_LAYOUT_MODEL",
    "DOCLING_LAYOUT_REVISION",
    "DOCLING_MODELS_MODEL",
    "DOCLING_MODELS_REVISION",
    "EMBEDDING_DIM",
    "EMBEDDING_MODEL",
    "GRANITE_MLX_MODEL",
    "GRANITE_MLX_REVISION",
    "GRANITE_MODEL",
    "GRANITE_REVISION",
    "HF_REVISION",
    "MINERU_MODEL",
    "MINERU_REVISION",
    "RERANKER_HF_REVISION",
    "RERANKER_MODEL",
    "IngestionSettings",
    "home",
    "validate_ocr_lang",
]

DEFAULT_READER = "docling"
EMBEDDING_MODEL = "BAAI/bge-m3"
HF_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBEDDING_DIM = 1024
CHUNK_MAX_TOKENS = 512
RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
RERANKER_HF_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
DOCLING_LAYOUT_MODEL = "docling-project/docling-layout-heron"
DOCLING_LAYOUT_REVISION = "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8"
DOCLING_MODELS_MODEL = "docling-project/docling-models"
DOCLING_MODELS_REVISION = "fc0f2d45e2218ea24bce5045f58a389aed16dc23"
# Granite-Docling's two forms: MLX weights on Apple Silicon, transformers elsewhere.
GRANITE_MLX_MODEL = "ibm-granite/granite-docling-258M-mlx"
GRANITE_MLX_REVISION = "e9939db25d2f296c8678d0491c4609a8c596c50a"
GRANITE_MODEL = "ibm-granite/granite-docling-258M"
GRANITE_REVISION = "cfc93c2fafd4b19bc7ea2f4206d4579d0ab9de6a"
# MinerU2.5: one set of weights for both runtimes.
MINERU_MODEL = "opendatalab/MinerU2.5-Pro-2605-1.2B"
MINERU_REVISION = "08aaea840498d49ce16247b6263196cf02814885"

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
