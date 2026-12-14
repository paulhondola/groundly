"""Extraction worker: `python -m groundly_rag.extraction.extract_worker <in> <out.json> [ocr_lang]`,
or `--serve` to extract many files in one process over a line protocol (see `serve`).

Always a child process, so a parser crash on a hostile or broken file kills only this
process, not the indexing run (UC-01 A2). PDFs and standalone images are read page by page
(`docling_pages`) and chunked one page at a time (`chunk_pages`), so every chunk cites its own
page; other docling formats convert whole. OCR uses docling's bundled RapidOCR. Exits
EXIT_NO_TEXT when nothing is readable even after OCR, and EXIT_MODEL_UNAVAILABLE when a
model cannot load: an environment failure, retryable, never a bad document.

Output JSON: {"pages": N|null, "chunks": [{"text", "heading_path", "page", "token_count"}]}
"""

import functools
import itertools
import json
import os
import re
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, TypeGuard

from groundly_rag.document import Block, DocumentKey, Locator, Page, SplitBoundary
from groundly_rag.document_io import _parse_key, write_document
from groundly_rag.extraction.formats import (
    DOCLING_FORMATS,
    DOCLING_SUFFIXES,
    IMAGE_SUFFIXES,
    NOTEBOOK_SUFFIXES,
)
from groundly_rag.lifeline import parent_requests
from groundly_rag.pins import DEFAULT_READER, validate_ocr_lang

if TYPE_CHECKING:
    from docling_core.types.doc import DoclingDocument

# Silence the fast-tokenizer advisory HybridChunker triggers, and disable transformers'
# threaded safetensors loader (deadlocks on Python 3.14 in pyo3::sync::once_lock).
os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")
os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")

EXIT_NO_TEXT = 3
EXIT_MODEL_UNAVAILABLE = 4
EXIT_INPUT_TOO_LARGE = 5
# ~100 MP (10000×10000), far above any course image: bounds decompression-bomb memory
# before docling rasterizes an image.
MAX_IMAGE_PIXELS = 100_000_000
# the timeout restarts on every page, so only a page ceiling bounds a file's total time
MAX_PAGES = 2000
# CPU threads for docling's models — RapidOCR dominates a scanned page. One worker runs at a
# time, so it may take every performance core; a thread on an efficiency core (Apple Silicon)
# or a hyper-thread sibling makes the whole pool wait on it, which measured slower than
# docling's default of 4.
INFERENCE_THREADS = 8
# Pages per docling conversion: the worker reports progress (and the parent's timeout
# restarts) once per batch, so a batch of slow OCR pages must finish within the timeout.
PAGE_BATCH = 32
PAGED_SUFFIXES: frozenset[str] = frozenset({".pdf", *IMAGE_SUFFIXES})
PROTOCOL_VERSION = 2
_READER_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ALLOWED_SETTINGS: frozenset[str] = frozenset({"max_image_pixels", "max_pages"})
ALLOWED_REQUEST_KEYS: frozenset[str] = frozenset(
    {"in", "out", "ocr_lang", "v", "reader", "pages", "preview", "settings", "mode", "key"}
)
_ACTIVE_MAX_PAGES: int | None = None


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_reader_id(reader: str) -> str:
    """Validate a registered reader identifier (bare slug, never a module path or command)."""
    if not isinstance(reader, str) or not _READER_ID.fullmatch(reader):
        raise ValueError(
            f"invalid reader {reader!r} — use up to 32 lowercase letters, digits, '-' or '_'"
        )
    return reader


def _image_pixel_cap(override: int | None = None) -> int:
    env_cap = os.environ.get("GROUNDLY_MAX_IMAGE_PIXELS")
    base = int(env_cap) if env_cap else MAX_IMAGE_PIXELS
    return min(base, override) if override is not None else base


def _max_pages_cap(override: int | None = None) -> int:
    env_cap = os.environ.get("GROUNDLY_MAX_PAGES")
    base = int(env_cap) if env_cap else MAX_PAGES
    effective = override if override is not None else _ACTIVE_MAX_PAGES
    return min(base, effective) if effective is not None else base


class _BgeM3Tokenizer:
    """Direct Rust tokenizer wrapper matching AutoTokenizer's trailing-whitespace
    handling while keeping transformers and torch out of the worker process."""

    def __init__(self, raw) -> None:
        self.raw = raw

    def __call__(
        self,
        text: str,
        add_special_tokens: bool = False,
        return_offsets_mapping: bool = False,
    ) -> dict:
        return {
            "offset_mapping": self.raw.encode(
                text.rstrip(), add_special_tokens=add_special_tokens
            ).offsets
        }


@functools.cache
def _bge_m3_tokenizer():
    from tokenizers import Tokenizer

    docling_dir = os.environ.get("GROUNDLY_DOCLING")
    if not docling_dir:
        raise RuntimeError("GROUNDLY_DOCLING is not set")
    tok = Tokenizer.from_file(str(Path(docling_dir) / "tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()
    return _BgeM3Tokenizer(tok)


def _model_step(fn):
    """Model loading is the network/dependency-bound step. A failure (uncached + offline,
    HF rate-limit, missing dep) is transient — the parent retries it — so it exits
    distinctly, never collapsing into a terminal 'bad document'."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - any load failure is the retryable exit
        print(f"model unavailable: {exc}", file=sys.stderr)
        sys.exit(EXIT_MODEL_UNAVAILABLE)


def _first_frame(path: Path, max_image_pixels: int | None = None) -> Path:
    """Frame 0 of a standalone image, after the pixel cap. Only the first frame is indexed,
    so a crafted many-frame image cannot multiply the work; a multi-page scan belongs in a
    PDF."""
    from PIL import Image, ImageSequence

    img = Image.open(path)  # lazy: reads header (size) without decoding pixels
    try:
        w, h = img.size
        cap = _image_pixel_cap(max_image_pixels)
        if w * h > cap:
            print(
                f"image too large: {w}x{h} ({w * h // 1_000_000} MP) exceeds {cap // 1_000_000} MP cap",
                file=sys.stderr,
            )
            sys.exit(EXIT_INPUT_TOO_LARGE)
        if getattr(img, "n_frames", 1) <= 1:
            return path
        fd, tmp = tempfile.mkstemp(suffix=path.suffix)
        os.close(fd)
        ImageSequence.Iterator(img)[0].convert("RGB").save(tmp)
        return Path(tmp)
    finally:
        img.close()


@functools.cache
def _converter(ocr_lang: str | None):
    """One DocumentConverter per OCR language, kept for the process: docling caches the
    loaded pipeline inside it, so a serving worker pays model load once."""
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

    # OCR on explicitly, with the engine pinned to RapidOCR/onnxruntime: docling's "auto"
    # would switch engines if another appeared in the environment. A non-default ocr_lang
    # (decision 15) is also passed as Rec.lang_type, because docling maps ISO codes to a
    # "latin" model group that rapidocr's default multilingual rec model rejects. Any model
    # fetch is sha256-pinned and happens in initialize_pipeline (EXIT_MODEL_UNAVAILABLE).
    ocr_options = (
        RapidOcrOptions(
            backend="onnxruntime",
            lang=[ocr_lang],
            rapidocr_params={"Rec.lang_type": ocr_lang},
        )
        if ocr_lang
        else RapidOcrOptions(backend="onnxruntime")
    )
    pipeline_options = PdfPipelineOptions(
        do_ocr=True,
        ocr_options=ocr_options,
        accelerator_options=AcceleratorOptions(num_threads=INFERENCE_THREADS),
    )
    # IMAGE needs the same options, or docling's auto OCR picks a different engine (ocrmac,
    # easyocr) than the pinned RapidOCR (decision 14).
    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline_options),
        }
    )


@functools.cache
def _chunker():
    """The bge-m3 token-budget tokenizer and HybridChunker, built once per process."""
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
    from pydantic import ConfigDict

    from groundly_rag.pins import CHUNK_MAX_TOKENS

    class _RustDoclingTokenizer(BaseTokenizer):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        tok: Any
        max_tokens: int

        def count_tokens(self, text: str) -> int:
            if hasattr(self.tok, "encode"):
                return len(self.tok.encode(text.rstrip(), add_special_tokens=False).ids)
            return len(
                self.tok(text, add_special_tokens=False, return_offsets_mapping=True)[
                    "offset_mapping"
                ]
            )

        def get_max_tokens(self) -> int:
            return self.max_tokens

        def get_tokenizer(self) -> Any:
            return self.tok

    loaded = _model_step(_bge_m3_tokenizer)
    raw = getattr(loaded, "raw", loaded)
    tokenizer = _RustDoclingTokenizer(tok=raw, max_tokens=CHUNK_MAX_TOKENS)
    return tokenizer, HybridChunker(tokenizer=tokenizer, merge_peers=True)


def chunk_document(doc: "DoclingDocument", page: int | None = None) -> list[dict]:
    """Worker chunks for a parsed document. Each chunk cites the page of its first item,
    or `page` for every chunk when given (a one-page conversion)."""
    tokenizer, chunker = _chunker()
    chunks = []
    for chunk in chunker.chunk(doc):
        text = chunker.contextualize(chunk)  # heading path prepended — what gets embedded
        headings = getattr(chunk.meta, "headings", None) or []
        chunk_page = None
        for item in getattr(chunk.meta, "doc_items", []) or []:
            prov = getattr(item, "prov", None)
            if prov:
                chunk_page = prov[0].page_no
                break
        chunks.append(
            {
                "text": text,
                "heading_path": " > ".join(headings) or None,
                "page": page if page is not None else chunk_page,
                "token_count": tokenizer.count_tokens(text),
            }
        )

    if not chunks:
        # HybridChunker drops a doc whose only content is headings (a title-only slide), though
        # OCR read its text: keep that as one chunk rather than exit with a false "found nothing".
        # body text only: a page footer or number is not what the page says
        salvaged = _body_texts(doc)
        if salvaged:
            text = "\n".join(t.text.strip() for t in salvaged)
            chunk_page = next((t.prov[0].page_no for t in salvaged if t.prov), None)
            chunks.append(
                {
                    "text": text,
                    "heading_path": None,
                    "page": page if page is not None else chunk_page,
                    "token_count": tokenizer.count_tokens(text),
                }
            )
    return chunks


def _extract_docling(path: Path, ocr_lang: str | None = None) -> dict:
    from docling.datamodel.base_models import InputFormat

    input_format = InputFormat(DOCLING_FORMATS[path.suffix.lower()])
    # docling's layout models load here, before the document is touched — a fetch
    # failure is the environment's fault, never this document's parse failure
    _model_step(lambda: _converter(ocr_lang).initialize_pipeline(input_format))
    doc = _converter(ocr_lang).convert(path).document
    chunks = chunk_document(doc)
    pages = len(doc.pages) if doc.pages else None
    return {"pages": pages, "chunks": chunks}


def _page_runs(pages: list[int]) -> list[tuple[int, int]]:
    """Sorted contiguous runs of `pages`, each at most PAGE_BATCH pages long."""
    runs: list[tuple[int, int]] = []
    for n in sorted(set(pages)):
        if runs and n == runs[-1][1] + 1 and n - runs[-1][0] < PAGE_BATCH:
            runs[-1] = (runs[-1][0], n)
        else:
            runs.append((n, n))
    return runs


def _docling_batches(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, int, DoclingDocument]]":
    """Convert `path` with docling + RapidOCR in PAGE_BATCH runs without filtering pages."""
    from docling.datamodel.base_models import InputFormat

    input_format = InputFormat(DOCLING_FORMATS[path.suffix.lower()])
    converter = _converter(ocr_lang)
    # models load before the document is touched: a fetch failure is retryable, never this
    # document's parse failure
    _model_step(lambda: converter.initialize_pipeline(input_format))

    def convert(start: int, end: int):
        return converter.convert(path, page_range=(start, end))

    if pages is not None:
        for start, end in _page_runs(pages):
            yield start, end, convert(start, end).document
        return
    first = convert(1, PAGE_BATCH)
    total = first.input.page_count
    cap = _max_pages_cap()
    if total > cap:
        print(
            f"too many pages — {total} exceeds the {cap}-page limit "
            "(raise it with: groundly config set ingestion.max_pages <N>)",
            file=sys.stderr,
        )
        sys.exit(EXIT_INPUT_TOO_LARGE)
    yield 1, PAGE_BATCH, first.document
    del first
    for start in range(PAGE_BATCH + 1, total + 1, PAGE_BATCH):
        end = min(start + PAGE_BATCH - 1, total)
        yield start, end, convert(start, end).document


def _docling_batch_pages(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, DoclingDocument]]":
    """Yield `(page_no, batch_doc)` using un-filtered batch documents so `prov.page_no` stays exact."""
    wanted = set(pages) if pages is not None else None
    for start, end, doc in _docling_batches(path, pages, ocr_lang):
        for n in range(start, end + 1):
            if n in doc.pages and (wanted is None or n in wanted):
                yield n, doc


def docling_pages(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, DoclingDocument]]":
    """The product's page reader: docling + RapidOCR, PAGE_BATCH pages per conversion.

    Yields (page_no, one-page document) for every requested page (every page when `pages`
    is None) in ascending order, pages with no text included, as each batch finishes. No
    conversion ever starts past the last page: docling rejects that range. A whole-document
    read over the page ceiling is refused after its first batch, before any page is yielded."""
    wanted = set(pages) if pages is not None else None
    for start, end, doc in _docling_batches(path, pages, ocr_lang):
        for n in range(start, end + 1):
            if n in doc.pages and (wanted is None or n in wanted):
                yield n, doc.filter(page_nrs={n})


_REAL_DOCLING_PAGES = docling_pages


def _no_progress(n: int) -> None:
    """The default page callback: nothing listens."""


def _body_texts(doc: "DoclingDocument") -> list:
    """The document's non-empty text items in the body layer (no headers, footers or
    page numbers)."""
    from docling_core.types.doc import ContentLayer

    return [t for t in doc.texts if t.content_layer == ContentLayer.BODY and t.text.strip()]


def last_heading(doc: "DoclingDocument") -> str | None:
    """Text of the document's last section header or title, the heading a following
    untitled page carries."""
    from docling_core.types.doc import ContentLayer, DocItemLabel

    labels = {DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE}
    return next(
        (
            t.text
            for t in reversed(doc.texts)
            if t.label in labels
            and getattr(t, "content_layer", ContentLayer.BODY) == ContentLayer.BODY
            and t.text.strip()
        ),
        None,
    )


def _opens_with_heading(doc: "DoclingDocument") -> bool:
    """Whether the first non-empty body item on the page is a section header or title."""
    from docling_core.types.doc import DocItemLabel

    for item, _ in doc.iterate_items():
        text = getattr(item, "text", None)
        if text is not None and not text.strip():
            continue
        return getattr(item, "label", None) in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE)
    return False


def _normalized_page_text(doc: "DoclingDocument") -> str:
    """Normalized Markdown preview text of a single page's body layer (no carried headings
    or running furniture)."""
    if not _body_texts(doc):
        return ""
    raw = doc.export_to_markdown(image_placeholder="")
    if not raw.strip():
        raw = "\n".join(t.text.strip() for t in _body_texts(doc))
    lines = [line.rstrip() for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _carry_heading(doc: "DoclingDocument", heading: str) -> None:
    """Puts `heading` first on a page that has body text but does not open with a heading
    of its own, so the chunker treats it as the page's heading and embeds it. A page with
    no body text gets nothing: the heading would become a chunk cited to that page alone."""
    if not _body_texts(doc) or not doc.body.children:
        return
    if _opens_with_heading(doc):
        return
    first = doc.body.children[0].resolve(doc)
    doc.insert_heading(sibling=first, text=heading, level=1, after=False)


def _validate_ascending_pages(raw: Sequence[object], label: str) -> list[int]:
    pages: list[int] = []
    for p in raw:
        if not _is_strict_int(p) or p <= 0:
            raise ValueError(f"invalid page number {p!r}")
        pages.append(p)
    if not pages:
        raise ValueError(f"{label} must be non-empty")
    if any(a >= b for a, b in itertools.pairwise(pages)):
        raise ValueError(f"{label} must be strictly ascending without duplicates")
    return pages


def _validate_expected_pages(
    expected_pages: Sequence[int] | None,
) -> tuple[list[int] | None, set[int] | None]:
    if expected_pages is None:
        return None, None
    expected = _validate_ascending_pages(expected_pages, "expected_pages")
    return expected, set(expected)


def chunk_pages(
    pages: "Iterable[tuple[int, DoclingDocument]]",
    on_page: Callable[[int], None] = _no_progress,
    *,
    expected_pages: Sequence[int] | None = None,
    include_preview: bool = False,
    require_start_at_one: bool = False,
) -> dict:
    """Worker output for a document read page by page: each page chunked on its own, so
    every chunk cites its page. A page that opens without a heading carries the last one
    from an earlier page. `on_page` hears every page, blank ones included, in order."""
    expected, expected_set = _validate_expected_pages(expected_pages)
    chunks: list[dict] = []
    preview_pages: list[dict] = []
    carried: str | None = None
    context_known = False
    prev_page: int | None = None
    seen: list[int] = []

    for n, doc in pages:
        if not _is_strict_int(n) or n <= 0:
            raise ValueError(f"invalid page number {n!r}")
        if prev_page is not None:
            if n == prev_page:
                raise ValueError(f"duplicate page {n}")
            if n < prev_page:
                raise ValueError(f"out-of-order page {n} after {prev_page}")
            if expected is None and n != prev_page + 1:
                raise ValueError(f"missing page(s) between {prev_page} and {n}")
        elif require_start_at_one and expected is None and n != 1:
            raise ValueError(f"missing expected page 1 before page {n}")
        if expected_set is not None and n not in expected_set:
            raise ValueError(f"unexpected page {n} outside requested range {expected}")

        if prev_page is None:
            context_known = n == 1
        elif n != prev_page + 1:
            carried = None
            context_known = False

        has_body = bool(_body_texts(doc))
        if _opens_with_heading(doc):
            context_known = True

        page_text = _normalized_page_text(doc) if include_preview else ""
        # read before the carry: an inserted heading lands last in doc.texts
        own = last_heading(doc)
        if carried:
            _carry_heading(doc, carried)
        page_chunks = chunk_document(doc, page=n)
        chunks.extend(page_chunks)

        if include_preview:
            preview_pages.append(
                {
                    "page": n,
                    "text": page_text,
                    "chunks": page_chunks,
                    "heading_context_complete": context_known or not has_body,
                }
            )

        if own:
            carried = own
            context_known = True
        seen.append(n)
        prev_page = n
        on_page(n)

    if expected is not None and seen != expected:
        missing = [p for p in expected if p not in set(seen)]
        raise ValueError(f"missing expected page(s): {missing}")
    if require_start_at_one and expected is None and not seen:
        raise ValueError("missing expected page(s): reader yielded no pages")

    out: dict[str, Any] = {"pages": len(seen), "chunks": chunks}
    if include_preview:
        out["preview_pages"] = preview_pages
        out["preview_text"] = "\n\n".join(p["text"] for p in preview_pages if p["text"])
        out["heading_context_complete"] = all(p["heading_context_complete"] for p in preview_pages)
    return out


def _extract_plain_text(path: Path) -> dict:
    """Token-window chunks cut from the source by offset. Decoding the tokens instead would
    collapse all whitespace; each window starts where the last ended, so indentation at a
    window's start survives and the chunks join back into the file."""
    from groundly_rag.pins import CHUNK_MAX_TOKENS

    # ponytail: a legacy 8-bit file reads with U+FFFD for its accents; detect its encoding if that hurts search
    text = path.read_text(encoding="utf-8", errors="replace")
    tokenizer = _model_step(_bge_m3_tokenizer)
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)[
        "offset_mapping"
    ]
    chunks = []
    end = 0
    for start in range(0, len(offsets), CHUNK_MAX_TOKENS):
        window = offsets[start : start + CHUNK_MAX_TOKENS]
        begin, end = end, window[-1][1]
        chunks.append(
            {
                "text": text[begin:end],
                "heading_path": None,
                "page": None,
                "token_count": len(window),
            }
        )
    return {"pages": None, "chunks": chunks}


def _notebook_markdown(path: Path) -> str:
    """A notebook's cells as Markdown: code fenced, saved outputs dropped. Outputs are
    machine-generated and can be megabytes of base64 that would index as junk chunks."""
    try:
        cells = json.loads(path.read_bytes())["cells"]
        parts = []
        for cell in cells:
            source = "".join(cell["source"])
            if not source.strip():
                continue
            if cell["cell_type"] == "code":
                longest = max(map(len, re.findall("`+", source)), default=0)
                fence = "`" * max(3, longest + 1)
                source = f"{fence}\n{source}\n{fence}"
            parts.append(source)
    except (ValueError, LookupError, TypeError) as exc:
        sys.exit(f"not a readable nbformat 4 notebook: {exc!r}")
    return "\n\n".join(parts)


def _extract_notebook(path: Path) -> dict:
    markdown = _notebook_markdown(path)
    if not markdown:
        return {"pages": None, "chunks": []}
    with tempfile.TemporaryDirectory() as tmp:
        rendered = Path(tmp) / "notebook.md"
        rendered.write_text(markdown, encoding="utf-8")
        return _extract_docling(rendered)


_PLAIN_TEXT_SEGMENT_CHARS = 1_000_000
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")


def _line_split_boundaries(text: str) -> tuple[SplitBoundary, ...]:
    """Return character-offset line boundaries covering `text`."""
    boundaries: list[SplitBoundary] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        end = pos + len(line)
        boundaries.append(SplitBoundary(kind="line", start=pos, end=end))
        pos = end
    if not boundaries and text:
        boundaries.append(SplitBoundary(kind="line", start=0, end=len(text)))
    return tuple(boundaries)


def _sentence_split_boundaries(text: str) -> tuple[SplitBoundary, ...]:
    """Return non-overlapping sentence boundaries within `text`."""
    if not text:
        return ()
    boundaries: list[SplitBoundary] = []
    start = 0
    for match in _SENTENCE_BREAK.finditer(text):
        end = match.start()
        if end > start:
            boundaries.append(SplitBoundary(kind="sentence", start=start, end=end))
        start = match.end()
    if start < len(text):
        boundaries.append(SplitBoundary(kind="sentence", start=start, end=len(text)))
    return tuple(boundaries)


def _table_text_and_boundaries(item: Any) -> tuple[str, tuple[SplitBoundary, ...]]:
    """Serialize a Docling TableItem grid into tab/newline text with row and cell spans."""
    grid = getattr(getattr(item, "data", None), "grid", None) or []
    if not any(getattr(cell, "text", "").strip() for row in grid for cell in row):
        return "", ()

    parts: list[str] = []
    boundaries: list[SplitBoundary] = []
    pos = 0
    for r_idx, row in enumerate(grid):
        if r_idx > 0:
            parts.append("\n")
            pos += 1
        row_start = pos
        for c_idx, cell in enumerate(row):
            if c_idx > 0:
                parts.append("\t")
                pos += 1
            cell_text = getattr(cell, "text", "") or ""
            cell_start = pos
            parts.append(cell_text)
            pos += len(cell_text)
            if pos > cell_start:
                boundaries.append(SplitBoundary(kind="cell", start=cell_start, end=pos))
        row_end = pos
        row_kind = (
            "header_row"
            if row and all(bool(getattr(c, "column_header", False)) for c in row)
            else "row"
        )
        if row_end > row_start:
            boundaries.append(SplitBoundary(kind=row_kind, start=row_start, end=row_end))
    return "".join(parts), tuple(boundaries)


def _iterate_docling_items(doc: "DoclingDocument"):
    """Iterate Docling items including text inside PictureItems, with fallback for stub docs."""
    try:
        return doc.iterate_items(traverse_pictures=True)
    except TypeError:
        return doc.iterate_items()


def _valid_charspan(prov_item: Any, *, max_len: int | None = None) -> tuple[int, int] | None:
    cs = getattr(prov_item, "charspan", None)
    if (
        cs is not None
        and len(cs) == 2
        and _is_strict_int(cs[0])
        and _is_strict_int(cs[1])
        and 0 <= cs[0] <= cs[1]
        and (max_len is None or cs[1] <= max_len)
    ):
        return (cs[0], cs[1])
    return None


def _item_provenance(
    item: Any,
    *,
    expected_page: int | None,
    target_prov_page: int | None = None,
    is_table: bool = False,
    text_len: int | None = None,
) -> tuple[int | None, int | None, int | None]:
    """Validate and extract single-page provenance and source charspan from a Docling item."""
    prov = getattr(item, "prov", None) or []
    if not prov:
        return expected_page, None, None
    target_page = expected_page if target_prov_page is None else target_prov_page
    pages_in_prov = {p.page_no for p in prov}
    if len(pages_in_prov) > 1:
        if is_table or expected_page is None or target_page is None or text_len is None:
            raise ValueError(f"ambiguous cross-page attribution: {sorted(pages_in_prov)}")
        if target_page not in pages_in_prov:
            raise ValueError(
                f"item page provenance {sorted(pages_in_prov)} does not match expected page {expected_page}"
            )
        target_provs = [p for p in prov if p.page_no == target_page]
        other_provs = [p for p in prov if p.page_no != target_page]
        target_spans = [
            s for p in target_provs if (s := _valid_charspan(p, max_len=text_len)) is not None
        ]
        other_spans = [
            s for p in other_provs if (s := _valid_charspan(p, max_len=text_len)) is not None
        ]
        if len(target_spans) != len(target_provs) or len(other_spans) != len(other_provs) or not target_spans:
            raise ValueError(f"ambiguous cross-page attribution: {sorted(pages_in_prov)}")
        char_start = min(s[0] for s in target_spans)
        char_end = max(s[1] for s in target_spans)
        if any(s[0] < char_end and char_start < s[1] for s in other_spans):
            raise ValueError(f"ambiguous cross-page attribution: {sorted(pages_in_prov)}")
        return target_page, char_start, char_end
    prov_page = next(iter(pages_in_prov))
    if target_page is not None and prov_page != target_page:
        raise ValueError(
            f"item page provenance {prov_page} does not match expected page {expected_page}"
        )
    spans = [s for p in prov if (s := _valid_charspan(p, max_len=text_len)) is not None]
    if spans and len(spans) == len(prov):
        return prov_page, min(s[0] for s in spans), max(s[1] for s in spans)
    return prov_page, None, None


def _docling_doc_to_blocks(
    doc: "DoclingDocument",
    *,
    physical_page: int | None,
    heading_stack: list[tuple[int, str]],
    char_cursor: int = 0,
    page_filter: int | None = None,
) -> tuple[tuple[Block, ...], int]:
    """Convert a DoclingDocument's body layer into ordered intermediate Blocks."""
    from docling_core.types.doc import ContentLayer, DocItemLabel

    prov_target_page = physical_page
    if page_filter is not None:
        prov_target_page = page_filter
    elif physical_page is not None:
        doc_pages = getattr(doc, "pages", None)
        if (
            isinstance(doc_pages, Mapping)
            and len(doc_pages) == 1
            and 1 in doc_pages
            and physical_page not in doc_pages
        ):
            # doc.filter(page_nrs={n}) renumbers the single retained page to 1.
            prov_target_page = 1

    blocks: list[Block] = []
    order = 0
    for item, _ in _iterate_docling_items(doc):
        if getattr(item, "content_layer", ContentLayer.BODY) != ContentLayer.BODY:
            continue
        label = getattr(item, "label", None)
        if label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER):
            continue

        prov = getattr(item, "prov", None) or []
        if page_filter is not None and not any(p.page_no == page_filter for p in prov):
            continue

        is_table = hasattr(item, "data") and hasattr(item.data, "grid")
        heading_level: int | None = None
        split_boundaries: tuple[SplitBoundary, ...] = ()
        if is_table:
            _, char_start, char_end = _item_provenance(
                item,
                expected_page=physical_page,
                target_prov_page=prov_target_page,
                is_table=True,
            )
            block_text, split_boundaries = _table_text_and_boundaries(item)
            if not block_text:
                continue
            kind = "table"
        else:
            raw_text = getattr(item, "text", None)
            if not isinstance(raw_text, str) or not raw_text.strip():
                continue
            _, char_start, char_end = _item_provenance(
                item,
                expected_page=physical_page,
                target_prov_page=prov_target_page,
                is_table=False,
                text_len=len(raw_text),
            )
            if len({p.page_no for p in prov}) > 1 and char_start is not None and char_end is not None:
                block_text = raw_text[char_start:char_end]
                if not block_text.strip():
                    continue
            else:
                block_text = raw_text
            if label == DocItemLabel.TITLE:
                kind = "title"
                heading_level = 0
            elif label == DocItemLabel.SECTION_HEADER:
                kind = "heading"
                raw_level = getattr(item, "level", 1)
                heading_level = max(1, int(raw_level)) if _is_strict_int(raw_level) else 1
            elif label == DocItemLabel.LIST_ITEM:
                kind = "list_item"
                split_boundaries = _sentence_split_boundaries(block_text)
            elif label == DocItemLabel.CODE:
                kind = "code"
                split_boundaries = _line_split_boundaries(block_text)
            elif label == DocItemLabel.FORMULA:
                kind = "equation"
            elif label in (DocItemLabel.PARAGRAPH, DocItemLabel.TEXT):
                kind = "paragraph"
                split_boundaries = _sentence_split_boundaries(block_text)
            else:
                kind = "text"
                split_boundaries = _sentence_split_boundaries(block_text)

        if heading_level is not None:
            while heading_stack and heading_stack[-1][0] >= heading_level:
                heading_stack.pop()
            heading_path = tuple(h_text for _, h_text in heading_stack)
            heading_stack.append((heading_level, block_text.strip()))
        else:
            heading_path = tuple(h_text for _, h_text in heading_stack)

        if physical_page is not None:
            locator = Locator(page=physical_page, char_start=char_start, char_end=char_end)
        else:
            c_start = char_cursor
            c_end = c_start + len(block_text)
            char_cursor = c_end + 1
            locator = Locator(page=None, char_start=c_start, char_end=c_end)

        blocks.append(
            Block(
                kind=kind,
                text=block_text,
                heading_path=heading_path,
                order=order,
                locator=locator,
                split_boundaries=split_boundaries,
            )
        )
        order += 1

    return tuple(blocks), char_cursor


def _iter_paged_document_pages(
    pages: "Iterable[tuple[int, DoclingDocument]]",
    *,
    expected_pages: Sequence[int] | None = None,
    require_start_at_one: bool = False,
    filter_by_page: bool = False,
) -> Iterator[Page]:
    """Convert per-page DoclingDocuments into ordered Page records with carried headings."""
    expected, expected_set = _validate_expected_pages(expected_pages)
    carried_stack: list[tuple[int, str]] = []
    prev_page: int | None = None
    seen: list[int] = []

    for ordinal, (n, doc) in enumerate(pages):
        if not _is_strict_int(n) or n <= 0:
            raise ValueError(f"invalid page number {n!r}")
        if prev_page is not None:
            if n == prev_page:
                raise ValueError(f"duplicate page {n}")
            if n < prev_page:
                raise ValueError(f"out-of-order page {n} after {prev_page}")
            if expected is None and n != prev_page + 1:
                raise ValueError(f"missing page(s) between {prev_page} and {n}")
        elif require_start_at_one and expected is None and n != 1:
            raise ValueError(f"missing expected page 1 before page {n}")
        if expected_set is not None and n not in expected_set:
            raise ValueError(f"unexpected page {n} outside requested range {expected}")

        if prev_page is not None and n != prev_page + 1:
            carried_stack = []

        page_stack = list(carried_stack)
        blocks, _ = _docling_doc_to_blocks(
            doc,
            physical_page=n,
            heading_stack=page_stack,
            page_filter=n if filter_by_page else None,
        )
        if blocks:
            carried_stack = page_stack

        yield Page(ordinal=ordinal, physical_page=n, blocks=blocks)
        seen.append(n)
        prev_page = n

    if expected is not None and seen != expected:
        missing = [p for p in expected if p not in set(seen)]
        raise ValueError(f"missing expected page(s): {missing}")
    if require_start_at_one and expected is None and not seen:
        raise ValueError("missing expected page(s): reader yielded no pages")


def _extract_docling_pages(path: Path, ocr_lang: str | None = None) -> Iterator[Page]:
    from docling.datamodel.base_models import InputFormat

    input_format = InputFormat(DOCLING_FORMATS[path.suffix.lower()])
    converter = _converter(ocr_lang)
    _model_step(lambda: converter.initialize_pipeline(input_format))
    doc = converter.convert(path).document
    blocks, _ = _docling_doc_to_blocks(doc, physical_page=None, heading_stack=[])
    if blocks:
        yield Page(ordinal=0, physical_page=None, blocks=blocks)


def _extract_plain_text_pages(path: Path) -> Iterator[Page]:
    """Emit unpaginated Page record(s) from plain text with exact character offsets."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return
    if len(text) <= _PLAIN_TEXT_SEGMENT_CHARS:
        yield Page(
            ordinal=0,
            physical_page=None,
            blocks=(
                Block(
                    kind="text",
                    text=text,
                    heading_path=(),
                    order=0,
                    locator=Locator(page=None, char_start=0, char_end=len(text)),
                    split_boundaries=_line_split_boundaries(text),
                ),
            ),
        )
        return

    pos = 0
    ordinal = 0
    buf: list[str] = []
    buf_len = 0
    seg_start = 0
    for line in text.splitlines(keepends=True):
        buf.append(line)
        buf_len += len(line)
        pos += len(line)
        if buf_len >= _PLAIN_TEXT_SEGMENT_CHARS:
            segment = "".join(buf)
            yield Page(
                ordinal=ordinal,
                physical_page=None,
                blocks=(
                    Block(
                        kind="text",
                        text=segment,
                        heading_path=(),
                        order=0,
                        locator=Locator(page=None, char_start=seg_start, char_end=pos),
                        split_boundaries=_line_split_boundaries(segment),
                    ),
                ),
            )
            ordinal += 1
            seg_start = pos
            buf.clear()
            buf_len = 0
    if buf:
        segment = "".join(buf)
        yield Page(
            ordinal=ordinal,
            physical_page=None,
            blocks=(
                Block(
                    kind="text",
                    text=segment,
                    heading_path=(),
                    order=0,
                    locator=Locator(page=None, char_start=seg_start, char_end=pos),
                    split_boundaries=_line_split_boundaries(segment),
                ),
            ),
        )


def _extract_notebook_pages(path: Path) -> Iterator[Page]:
    markdown = _notebook_markdown(path)
    if not markdown:
        return
    with tempfile.TemporaryDirectory() as tmp:
        rendered = Path(tmp) / "notebook.md"
        rendered.write_text(markdown, encoding="utf-8")
        yield from _extract_docling_pages(rendered)


def extract_pages(path: Path, ocr_lang: str | None = None) -> Iterator[Page]:
    """Extract ordered structured Pages from a supported file in the isolated worker."""
    if ocr_lang is not None:
        validate_ocr_lang(ocr_lang)
    suffix = path.suffix.lower()
    if suffix in PAGED_SUFFIXES:
        tmp_frame: Path | None = None
        try:
            read_path = _first_frame(path) if suffix in IMAGE_SUFFIXES else path
            if read_path != path:
                tmp_frame = read_path
            if docling_pages is _REAL_DOCLING_PAGES:
                yield from _iter_paged_document_pages(
                    _docling_batch_pages(read_path, None, ocr_lang),
                    require_start_at_one=True,
                    filter_by_page=True,
                )
            else:
                yield from _iter_paged_document_pages(
                    _docling_page_reader(read_path, None, ocr_lang),
                    require_start_at_one=True,
                )
        finally:
            if tmp_frame is not None:
                tmp_frame.unlink(missing_ok=True)
        return
    if suffix in DOCLING_SUFFIXES:
        yield from _extract_docling_pages(path, ocr_lang)
        return
    if suffix in NOTEBOOK_SUFFIXES:
        yield from _extract_notebook_pages(path)
        return
    yield from _extract_plain_text_pages(path)


_SERVE_STATUS = {
    EXIT_NO_TEXT: "no_text",
    EXIT_MODEL_UNAVAILABLE: "model_unavailable",
    EXIT_INPUT_TOO_LARGE: "input_too_large",
}


PageReader = Callable[
    [Path, list[int] | None, str | None],
    Iterable[tuple[int, "DoclingDocument"]],
]


@dataclass(frozen=True)
class Reader:
    """Registered page reader inside the worker."""

    read_pages: PageReader
    suffixes: frozenset[str] = PAGED_SUFFIXES


def _docling_page_reader(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, DoclingDocument]]":
    # Resolve dynamically so unit tests monkeypatching `extract_worker.docling_pages` still hit it.
    return docling_pages(path, pages, ocr_lang)


def _default_readers() -> dict[str, Reader]:
    return {DEFAULT_READER: Reader(read_pages=_docling_page_reader, suffixes=PAGED_SUFFIXES)}


def _resolve_readers(
    readers: Mapping[str, PageReader | Reader] | None,
) -> dict[str, Reader]:
    resolved = _default_readers()
    if readers is None:
        return resolved
    for reader_id, entry in readers.items():
        validate_reader_id(reader_id)
        if isinstance(entry, Reader):
            resolved[reader_id] = entry
        elif callable(entry):
            resolved[reader_id] = Reader(read_pages=entry)
        else:
            raise TypeError(f"reader {reader_id!r} must be callable or Reader")
    return resolved


@dataclass(frozen=True)
class _WorkerRequest:
    in_path: Path
    out_path: Path
    ocr_lang: str | None
    reader: str
    pages: list[int] | None
    preview: bool
    settings: dict[str, int]
    protocol_version: int | None
    mode: str = "legacy"
    document_key: DocumentKey | None = None


def _parse_settings(raw: object) -> dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError("settings must be a JSON object")
    unknown = set(raw) - ALLOWED_SETTINGS
    if unknown:
        raise ValueError(f"unknown worker setting(s): {', '.join(sorted(unknown))}")
    parsed: dict[str, int] = {}
    for key, val in raw.items():
        if val is None:
            continue
        if not _is_strict_int(val) or val <= 0:
            raise ValueError(f"setting {key!r} must be a positive integer")
        parsed[key] = val
    return parsed


def _parse_pages(raw: object, *, max_pages_cap: int) -> list[int] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise TypeError("pages must be a list of positive integers")
    pages = _validate_ascending_pages(raw, "pages")
    if len(pages) > max_pages_cap:
        print(
            f"too many pages — {len(pages)} exceeds the {max_pages_cap}-page limit "
            "(raise it with: groundly config set ingestion.max_pages <N>)",
            file=sys.stderr,
        )
        sys.exit(EXIT_INPUT_TOO_LARGE)
    return pages


def _parse_request(raw_line: str, readers: Mapping[str, Reader]) -> _WorkerRequest:
    req = json.loads(raw_line)
    if not isinstance(req, dict):
        raise TypeError("worker request must be a JSON object")
    unknown = set(req) - ALLOWED_REQUEST_KEYS
    if unknown:
        raise ValueError(f"unknown request field(s): {', '.join(sorted(unknown))}")
    in_raw = req.get("in")
    out_raw = req.get("out")
    if not isinstance(in_raw, str) or not in_raw:
        raise ValueError("request 'in' must be a non-empty path string")
    if not isinstance(out_raw, str) or not out_raw:
        raise ValueError("request 'out' must be a non-empty path string")

    protocol_version = req.get("v")
    if protocol_version is not None and (
        not _is_strict_int(protocol_version) or protocol_version != PROTOCOL_VERSION
    ):
        raise ValueError(f"unsupported protocol version {protocol_version!r}")

    ocr_lang = req.get("ocr_lang")
    if ocr_lang is not None:
        if not isinstance(ocr_lang, str):
            raise ValueError("ocr_lang must be a string or null")
        validate_ocr_lang(ocr_lang)

    reader = req.get("reader", DEFAULT_READER)
    validate_reader_id(reader)
    if reader not in readers:
        raise ValueError(f"unknown reader {reader!r}")

    preview = req.get("preview", False)
    if not isinstance(preview, bool):
        raise TypeError("preview flag must be a boolean")

    settings = _parse_settings(req.get("settings"))
    pages = _parse_pages(req.get("pages"), max_pages_cap=_max_pages_cap(settings.get("max_pages")))
    if preview and pages is None:
        raise ValueError("preview requests require a bounded pages list")

    mode = req.get("mode", "legacy")
    if mode not in ("legacy", "document"):
        raise ValueError(f"unsupported worker mode {mode!r}")
    raw_key = req.get("key")
    document_key: DocumentKey | None = None
    if mode == "document":
        if protocol_version != PROTOCOL_VERSION:
            raise ValueError("document mode requires protocol v2")
        if preview:
            raise ValueError("preview is not supported in document mode")
        if raw_key is None:
            raise ValueError("document mode requires 'key'")
        document_key = _parse_key(raw_key)
    elif raw_key is not None:
        raise ValueError("key is only valid in document mode")

    return _WorkerRequest(
        in_path=Path(in_raw),
        out_path=Path(out_raw),
        ocr_lang=ocr_lang,
        reader=reader,
        pages=pages,
        preview=preview,
        settings=settings,
        protocol_version=protocol_version,
        mode=mode,
        document_key=document_key,
    )


def _handle_document(
    in_path: Path,
    out_path: Path,
    ocr_lang: str | None,
    on_page: Callable[[int], None],
    *,
    document_key: DocumentKey,
    reader: str,
    entry: Reader,
    pages: list[int] | None,
    max_image_pixels: int | None,
) -> None:
    suffix = in_path.suffix.lower()
    tmp_frame: Path | None = None
    has_text = False

    def _iter_pages() -> Iterator[Page]:
        nonlocal tmp_frame, has_text
        if suffix in PAGED_SUFFIXES:
            if suffix not in entry.suffixes:
                raise ValueError(
                    f"unsupported format {suffix or in_path.name!r} for reader {reader!r}"
                )
            read_path = (
                _first_frame(in_path, max_image_pixels=max_image_pixels)
                if suffix in IMAGE_SUFFIXES
                else in_path
            )
            if read_path != in_path:
                tmp_frame = read_path
            if entry.read_pages is _docling_page_reader and docling_pages is _REAL_DOCLING_PAGES:
                page_stream = _iter_paged_document_pages(
                    _docling_batch_pages(read_path, pages, ocr_lang),
                    expected_pages=pages,
                    require_start_at_one=pages is None,
                    filter_by_page=True,
                )
            else:
                page_stream = _iter_paged_document_pages(
                    entry.read_pages(read_path, pages, ocr_lang),
                    expected_pages=pages,
                    require_start_at_one=pages is None,
                )
        elif entry.read_pages is _docling_page_reader:
            if suffix in DOCLING_SUFFIXES:
                page_stream = _extract_docling_pages(in_path, ocr_lang)
            elif suffix in NOTEBOOK_SUFFIXES:
                page_stream = _extract_notebook_pages(in_path)
            else:
                page_stream = _extract_plain_text_pages(in_path)
        else:
            raise ValueError(f"unsupported format {suffix or in_path.name!r} for reader {reader!r}")

        for page in page_stream:
            if any(b.text.strip() for b in page.blocks):
                has_text = True
            yield page
            if page.physical_page is not None:
                on_page(page.physical_page)

    try:
        with out_path.open("wb") as f:
            write_document(f, document_key, _iter_pages())
    except BaseException:
        out_path.unlink(missing_ok=True)
        raise
    finally:
        if tmp_frame is not None:
            tmp_frame.unlink(missing_ok=True)

    if not has_text:
        out_path.unlink(missing_ok=True)
        sys.exit(EXIT_NO_TEXT)


def _handle(
    in_path: Path,
    out_path: Path,
    ocr_lang: str | None,
    on_page: Callable[[int], None] = _no_progress,
    *,
    reader: str = DEFAULT_READER,
    pages: list[int] | None = None,
    preview: bool = False,
    readers: Mapping[str, Reader] | None = None,
    settings: Mapping[str, int] | None = None,
    mode: str = "legacy",
    document_key: DocumentKey | None = None,
) -> None:
    global _ACTIVE_MAX_PAGES
    registry = readers if readers is not None else _default_readers()
    validate_reader_id(reader)
    if reader not in registry:
        raise ValueError(f"unknown reader {reader!r}")
    entry = registry[reader]
    if ocr_lang is not None:
        validate_ocr_lang(ocr_lang)
    if preview and pages is None:
        raise ValueError("preview requests require a bounded pages list")

    if out_path.is_symlink():
        raise ValueError("refusing to write extraction output through a symlink")
    out_path.unlink(missing_ok=True)
    suffix = in_path.suffix.lower()
    max_image_pixels = settings.get("max_image_pixels") if settings else None
    max_pages_override = settings.get("max_pages") if settings else None

    if pages is not None:
        if suffix not in PAGED_SUFFIXES:
            raise ValueError(
                f"page-range extraction is supported only for paged formats, not {suffix or in_path.name!r}"
            )
        if suffix in IMAGE_SUFFIXES and pages != [1]:
            raise ValueError(f"standalone image {in_path.name!r} only has page 1")

    prev_max_pages = _ACTIVE_MAX_PAGES
    _ACTIVE_MAX_PAGES = max_pages_override
    if mode == "document":
        if document_key is None:
            raise ValueError("document mode requires document_key")
        try:
            _handle_document(
                in_path,
                out_path,
                ocr_lang,
                on_page,
                document_key=document_key,
                reader=reader,
                entry=entry,
                pages=pages,
                max_image_pixels=max_image_pixels,
            )
        finally:
            _ACTIVE_MAX_PAGES = prev_max_pages
        return

    tmp_frame: Path | None = None
    try:
        if suffix in PAGED_SUFFIXES:
            if suffix not in entry.suffixes:
                raise ValueError(
                    f"unsupported format {suffix or in_path.name!r} for reader {reader!r}"
                )
            read_path = (
                _first_frame(in_path, max_image_pixels=max_image_pixels)
                if suffix in IMAGE_SUFFIXES
                else in_path
            )
            if read_path != in_path:
                tmp_frame = read_path
            result = chunk_pages(
                entry.read_pages(read_path, pages, ocr_lang),
                on_page,
                expected_pages=pages,
                include_preview=preview,
                require_start_at_one=pages is None,
            )
        elif entry.read_pages is _docling_page_reader:
            if suffix in DOCLING_SUFFIXES:
                result = _extract_docling(in_path, ocr_lang)
            elif suffix in NOTEBOOK_SUFFIXES:
                result = _extract_notebook(in_path)
            else:
                result = _extract_plain_text(in_path)
        else:
            raise ValueError(f"unsupported format {suffix or in_path.name!r} for reader {reader!r}")
    finally:
        _ACTIVE_MAX_PAGES = prev_max_pages
        if tmp_frame is not None:
            tmp_frame.unlink(missing_ok=True)

    if not preview and not any(c["text"].strip() for c in result["chunks"]):
        # no readable text even after OCR — nothing to index
        sys.exit(EXIT_NO_TEXT)

    if preview:
        payload: dict[str, Any] = {
            "pages": result["preview_pages"],
            "text": result["preview_text"],
            "chunks": result["chunks"],
            "heading_context_complete": result["heading_context_complete"],
        }
    else:
        payload = {"pages": result["pages"], "chunks": result["chunks"]}
    out_path.write_text(json.dumps(payload))


Handler = Callable[[Path, Path, str | None, Callable[[int], None]], None]


def serve(
    stdin: Iterable[str],
    stdout: TextIO,
    handle: Handler = _handle,
    *,
    readers: Mapping[str, PageReader | Reader] | None = None,
) -> None:
    """One JSON request per line in ({"in", "out", "ocr_lang", ...}). Out: one {"page": n} line
    per page as it finishes, then one status line ({"status": ok|no_text|model_unavailable|
    input_too_large|error}). Production `--serve` registers only `"docling"`; test readers are
    injected strictly via `readers=`."""
    if handle is not _handle and readers is not None:
        raise ValueError("cannot inject readers alongside a custom handle")
    resolved_readers = _resolve_readers(readers)

    def on_page(n: int) -> None:
        stdout.write(json.dumps({"page": n}) + "\n")
        stdout.flush()

    for line in stdin:
        status = "ok"
        reply_v: int | None = None
        try:
            parsed = _parse_request(line, resolved_readers)
            reply_v = parsed.protocol_version
            if handle is _handle:
                _handle(
                    parsed.in_path,
                    parsed.out_path,
                    parsed.ocr_lang,
                    on_page,
                    reader=parsed.reader,
                    pages=parsed.pages,
                    preview=parsed.preview,
                    readers=resolved_readers,
                    settings=parsed.settings,
                    mode=parsed.mode,
                    document_key=parsed.document_key,
                )
            else:
                if (
                    parsed.reader != DEFAULT_READER
                    or parsed.pages is not None
                    or parsed.preview
                    or parsed.settings
                    or parsed.mode != "legacy"
                    or parsed.document_key is not None
                ):
                    raise ValueError(
                        "custom worker handler does not support reader, pages, preview, settings, or document mode"
                    )
                handle(parsed.in_path, parsed.out_path, parsed.ocr_lang, on_page)
        except SystemExit as exc:
            if isinstance(exc.code, int):
                status = _SERVE_STATUS.get(exc.code, "error")
                if status == "error":
                    print(f"exit code {exc.code}", file=sys.stderr)
            else:
                print(exc.code, file=sys.stderr)
                status = "error"
        except Exception:  # noqa: BLE001 - one bad file must not end the worker
            traceback.print_exc()
            status = "error"
        sys.stderr.flush()
        reply: dict[str, Any] = {"status": status}
        if reply_v is not None:
            reply["v"] = reply_v
        stdout.write(json.dumps(reply) + "\n")
        stdout.flush()


def serve_stdio(
    handle: Handler = _handle,
    *,
    readers: Mapping[str, PageReader | Reader] | None = None,
) -> None:
    """`serve` on the process's stdin and a private copy of fd 1. fd 1 itself is pointed at
    stderr, so anything a library prints (even from C) can never corrupt the protocol."""
    reply = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    serve(parent_requests(sys.stdin), reply, handle, readers=readers)


def main() -> None:
    if sys.argv[1] == "--serve":
        serve_stdio()
        return
    _handle(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)


if __name__ == "__main__":
    main()
