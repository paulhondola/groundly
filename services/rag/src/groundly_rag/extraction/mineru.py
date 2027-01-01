"""MinerU2.5 reads PDFs and images through `mineru-vl-utils`: MLX on a Mac, transformers on an
NVIDIA GPU. A page is asked in two steps, its layout and then each block's text, so the adapter
judges the answer itself: a finished page is one that lost no table and, when it has no text, had
none to read.

Runs in the extraction child, with the model's folder in GROUNDLY_ENGINE_MODEL. Imports no model
library until it is called; `ocr_lang` means nothing to this model."""

import functools
import html
import itertools
import os
import re
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from importlib import metadata
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from groundly_rag.extraction.failures import EngineUnavailable, PageFailed, gpu_failed
from groundly_rag.extraction.formats import IMAGE_SUFFIXES
from groundly_rag.extraction.granite import _cause, _lines

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter
    from docling_core.types.doc import DoclingDocument, TableData
    from mineru_vl_utils import MinerUClient
    from PIL.Image import Image

MAX_TOKENS = 8192  # the output limit of one reply
SCALE = 2.0  # the render scale of a page
# The library drops the finish reason, so a reply this close to the limit counts as cut.
_AT_LIMIT = 0.95 * MAX_TOKENS

# The library pads a crop whose sides differ more than 50 times to width x width/50, enlarges one
# with a side under 28 pixels, and holds every crop of a page at once: 400 million pixels are
# 1.6 GB. A PDF page at scale 2 is about 2 million and the largest image the worker accepts
# 100 million, so only a long strip, or many large boxes on top of each other, get here.
_MAX_CROP_PIXELS = 400_000_000

# The library makes an object for each place of a table in MinerU's own format, every row padded
# to the longest. A full page of text names fewer than 8,000 cells.
_MAX_CELLS = 20_000

_LEFT_OUT = frozenset({"header", "footer", "page_number"})
_PICTURES = frozenset({"image", "chart", "image_block", "unknown"})
_CONTAINERS = frozenset({"list", "equation_block"})
_TOKEN_MAP = "_table_image_token_map"  # the library's key for a table's pictures

_RAW_BOX = re.compile(
    r"<\|box_start\|>\d+\s+\d+\s+\d+\s+\d+<\|box_end\|><\|ref_start\|>(\w+?)<\|ref_end\|>"
    r"(?:<\|rotate_(?:up|right|down|left)\|>)?"
)
_MARK = re.compile(r"<\|[^<>]*?\|>")
_LEFTOVER = re.compile(r"<\|(?:box|ref)_(?:start|end)\|>")
_CELL_TOKEN = re.compile(r"<(?:fcel|ecel|lcel|ucel|xcel|nl)>")
# Only these names, bare or with attributes that have values: anything else is text.
_TAG = re.compile(
    r"</?(table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col|br|strong|em|span|div|img)"
    r"""(\s+[\w-]+\s*=\s*("[^"]*"|'[^']*'|[^\s"'<>]+))*\s*/?>""",
    re.IGNORECASE,
)


def _runtime() -> str:
    return "mlx" if sys.platform == "darwin" else "transformers"


def version() -> str:
    library = "mlx-vlm" if _runtime() == "mlx" else "transformers"
    found = "+".join(metadata.version(n) for n in ("docling", "mineru-vl-utils", library))
    return f"{found}+groundly.3"


def settings() -> dict[str, str | int | float]:
    return {"runtime": _runtime(), "output_limit": MAX_TOKENS, "render_scale": SCALE}


@functools.cache
def _client(model: Path) -> "MinerUClient":
    """One client a process, with its model loaded."""
    from loguru import logger
    from mineru_vl_utils import MinerUClient
    from mineru_vl_utils.mineru_client import DEFAULT_SAMPLING_PARAMS

    # The library logs what it reads, course text included, on stderr.
    logger.disable("mineru_vl_utils")
    options: dict[str, Any] = {
        "sampling_params": {
            key: replace(value, max_new_tokens=MAX_TOKENS)
            for key, value in DEFAULT_SAMPLING_PARAMS.items()
        },
        "use_tqdm": False,
        # The library's other rewrites change formulas the model read, `x_{1}_{2}` to `x`.
        "simple_post_process": True,
    }
    if _runtime() == "mlx":
        return MinerUClient(backend="mlx-engine", model_path=str(model), **options)
    from mineru_vl_utils.transformers_loading import (
        load_transformers_model,
        load_transformers_processor,
    )

    return MinerUClient(
        backend="transformers",
        model=load_transformers_model(model, device_map="cuda"),
        processor=load_transformers_processor(model),
        **options,
    )


@functools.cache
def _html_converter() -> "DocumentConverter":
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    return DocumentConverter(allowed_formats=[InputFormat.HTML])


def _without_covered_rows(text: str) -> tuple[str, int]:
    """`text` with every row taken out in which no cell starts, and each row span that crossed
    one shortened; and the number of rows its first table then has. Docling doesn't count such a
    row, nor a row of `th` cells that all span rows, so its row spans would reach too far down
    and push later cells to the right: such a row's cells become `td`."""
    from bs4 import BeautifulSoup
    from docling.backend.html_backend import HTMLDocumentBackend

    def span(cell: Any) -> int:
        return HTMLDocumentBackend._get_cell_spans(cell)[1]  # as Docling will read it

    soup = BeautifulSoup(text, "html.parser")  # Docling's parser
    changed, counts = False, []
    for table in soup.find_all("table"):
        for group in table.find_all(["thead", "tbody"], recursive=False):
            group.unwrap()
        rows = table.find_all("tr", recursive=False)
        cells = [row.find_all(["td", "th"], recursive=False) for row in rows]
        covered = [i for i, own in enumerate(cells) if not own]
        for i, own in enumerate(cells):
            for cell in own:
                if crossed := sum(i < c < i + span(cell) for c in covered):
                    cell["rowspan"] = str(span(cell) - crossed)
            if own and all(cell.name == "th" and span(cell) > 1 for cell in own):
                for cell in own:
                    cell.name = "td"
                changed = True
        for i in covered:
            rows[i].decompose()
        changed = changed or bool(covered)
        counts.append(len(rows) - len(covered))
    return str(soup) if changed else text, counts[0] if counts else 0


def _mark_rows(reply: str) -> list[list[str]]:
    """The reply's rows of cell marks, as the library splits them."""
    marks = itertools.groupby(_CELL_TOKEN.findall(reply), lambda mark: mark == "<nl>")
    return [list(row) for end, row in marks if not end]


def _too_large(reply: str) -> bool:
    """Whether the library would expand the reply's cell marks past `_MAX_CELLS`."""
    rows = _mark_rows(reply)
    return len(rows) * max(map(len, rows), default=0) > _MAX_CELLS


def _places(cell: Any) -> Iterator[tuple[int, int]]:
    return itertools.product(
        range(cell.start_row_offset_idx, cell.end_row_offset_idx),
        range(cell.start_col_offset_idx, cell.end_col_offset_idx),
    )


def _misplaced(data: "TableData", reply: str) -> bool:
    """Whether a reply in MinerU's own format, where each mark names its row and column, is not
    stored so: each cell at its mark and each merge mark inside a cell."""
    if reply.startswith("<table") and reply.endswith("</table>"):  # the library keeps it as HTML
        return False
    rows = _mark_rows(reply)
    width = max(map(len, rows), default=0)
    rows = [row + ["<ecel>"] * (width - len(row)) for row in rows]  # as the library pads them
    # a row in which no cell starts isn't stored
    rows = [row for row in rows if {"<fcel>", "<ecel>"} & set(row)]
    marks = {(r, c): mark for r, row in enumerate(rows) for c, mark in enumerate(row)}
    starts = {(c.start_row_offset_idx, c.start_col_offset_idx) for c in data.table_cells}
    covered = {place for cell in data.table_cells for place in _places(cell)}
    return covered != set(marks) or starts != {
        place for place, mark in marks.items() if mark in ("<fcel>", "<ecel>")
    }


def _contradictory(data: "TableData") -> bool:
    """Whether a cell covers no place, reaches outside the table or shares a place: merges that
    can't be true, which store cells in the wrong column."""
    taken: set[tuple[int, int]] = set()
    for cell in data.table_cells:
        if (
            cell.end_row_offset_idx <= cell.start_row_offset_idx
            or cell.end_col_offset_idx <= cell.start_col_offset_idx
            or cell.end_row_offset_idx > data.num_rows
            or cell.end_col_offset_idx > data.num_cols
        ):
            return True
        for place in _places(cell):
            if place in taken:
                return True
            taken.add(place)
    return False


def _table(text: str) -> "TableData | None":
    """The first table Docling finds in `text`, with plain cells: a rich cell points into the
    document it was read from."""
    from docling.datamodel.base_models import DocumentStream
    from docling_core.types.doc import TableCell, TableData

    if not text.strip():
        return None
    text, rows = _without_covered_rows(text)
    # Without the charset Docling guesses the encoding and changes characters such as `²`.
    page = BytesIO(f'<meta charset="utf-8">{text}'.encode())
    tables = (
        _html_converter().convert(DocumentStream(name="table.html", stream=page)).document.tables
    )
    # cells would be moved
    if not tables or tables[0].data.num_rows != rows or _contradictory(tables[0].data):
        return None
    data = tables[0].data
    cells = [TableCell.model_validate(c.model_dump(exclude={"ref"})) for c in data.table_cells]
    return TableData(num_rows=data.num_rows, num_cols=data.num_cols, table_cells=cells)


def _stored(data: "TableData") -> list[str]:
    """The texts the worker stores: each cell of the grid, once, at its top-left place. A cell
    outside the grid is in `table_cells` but in no passage."""
    return [
        cell.text
        for r, row in enumerate(data.grid)
        for c, cell in enumerate(row)
        if (cell.start_row_offset_idx, cell.start_col_offset_idx) == (r, c)
    ]


def _lost_text(data: "TableData", reply: str, pictures: list[str]) -> bool:
    """Whether the reply holds more of any letter or digit than the stored cells."""
    text = _CELL_TOKEN.sub("", _MARK.sub("", reply))
    for token in pictures:
        text = re.sub(rf"\[\s*{re.escape(token[1:-1])}\s*\]", "", text)
    if text.lower().startswith("<table") and text.lower().endswith("</table>"):
        text = html.unescape(_TAG.sub("", text))
    cells = "".join(_stored(data))
    return bool(Counter(filter(str.isalnum, text)) - Counter(filter(str.isalnum, cells)))


def _blank(reply: str) -> bool:
    return not _MARK.sub("", reply).strip()


def _no_text(reply: str) -> bool:
    return _MARK.sub("", reply).strip() in ("", "[Non-Text]")


def _body(kind: str) -> bool:
    return kind not in _LEFT_OUT | _PICTURES | _CONTAINERS


def _inside(inner: list[float], outer: list[float]) -> bool:
    """Whether more than 0.9 of `inner`'s area lies in `outer`."""
    width = min(inner[2], outer[2]) - max(inner[0], outer[0])
    height = min(inner[3], outer[3]) - max(inner[1], outer[1])
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return width > 0 and height > 0 and width * height > 0.9 * area


def _unread(helper: Any, layout: str, asked: list[tuple[Any, str, list[str], str]]) -> bool:
    """Whether a page without text had text that nobody read."""
    rest = _RAW_BOX.sub("", layout)
    if not _blank(rest) or _LEFTOVER.search(rest):
        return True
    raw = [(m.group(0), m.group(1).lower()) for m in _RAW_BOX.finditer(layout)]
    named = 0
    for kind in {kind for _, kind in raw if _body(kind)}:
        boxes = [box for box, found in raw if found == kind]
        # a duplicate isn't counted, a box the library can't read is
        named += len(helper.parse_layout_output("".join(boxes)))
        named += sum(not helper.parse_layout_output(box) for box in boxes)
    body = [(block, kind, reply) for block, kind, _, reply in asked if _body(kind)]
    if len(body) < named:
        return True
    if any(kind != "table" and _MARK.sub("", r).strip() != "[Non-Text]" for _, kind, r in body):
        return True
    for box, kind in raw:
        if kind in _CONTAINERS:
            found = helper.parse_layout_output(box)
            if not found or not any(_inside(block.bbox, found[0].bbox) for block, _, _ in body):
                return True
    return False


def _crop_pixels(block: Any, width: int, height: int) -> float:
    """The size of the block's crop after the library's padding and enlarging."""
    x1, y1, x2, y2 = block.bbox
    sides = max((x2 - x1) * width, 1), max((y2 - y1) * height, 1)
    long = max(sides)
    short = max(min(sides), long / 50)
    return long * short * max(1.0, 28 / short) ** 2


def _read_page(client: "MinerUClient", image: "Image", n: int) -> "DoclingDocument":
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    helper: Any = client.helper
    model: Any = client.client

    def cut(reply: str) -> bool:
        tokens = model.processor.tokenizer.encode(reply, add_special_tokens=False)
        return len(tokens) >= _AT_LIMIT

    at_limit = PageFailed(n, "MinerU reached its output limit, probably by repeating itself")
    unreadable = PageFailed(n, "MinerU's answer couldn't be read")

    layout = model.predict(
        helper.prepare_for_layout(image),
        client.prompts["[layout]"],
        client.sampling_params["[layout]"],
    )
    if cut(layout):
        raise at_limit
    blocks = helper.parse_layout_output(layout)
    kept = list(blocks)  # the next call can drop some
    cropped = (block for block in blocks if block.type not in _CONTAINERS | _PICTURES)
    if sum(_crop_pixels(block, *image.size) for block in cropped) > _MAX_CROP_PIXELS:
        raise PageFailed(
            n,
            "MinerU can't read this page's shape: it is so long and narrow, or holds so many "
            "large blocks, that it would need too much memory",
        )
    pictures, prompts, params, indices = helper.prepare_for_extract(image, blocks)
    replies = model.batch_predict(pictures, prompts, params) if indices else []
    # a block's type and token map both change later
    asked = [
        (blocks[i], blocks[i].type, list(blocks[i].get(_TOKEN_MAP, {})), reply)
        for i, reply in zip(indices, replies, strict=True)
    ]
    if any(cut(reply) for *_, reply in asked):
        raise at_limit
    if asked and all(_blank(reply) for *_, reply in asked):
        raise PageFailed(n, "MinerU gave no answer")

    # by identity: a block is a dict, and two can be equal
    own = {id(block): (tokens, reply) for block, _, tokens, reply in asked}
    lost = (  # a table with bad coordinates, one that wasn't asked, one with a blank reply
        any(
            box.group(1).lower() == "table" and not helper.parse_layout_output(box.group(0))
            for box in _RAW_BOX.finditer(layout)
        )
        or any(block.type == "table" and id(block) not in own for block in kept)
        or any(kind == "table" and _blank(reply) for _, kind, _, reply in asked)
    )
    if lost or any(_too_large(reply) for *_, reply in asked):
        raise unreadable

    for block, _, _, reply in asked:
        block.content = reply
    empty = {id(block) for block, _, _, reply in asked if _no_text(reply)}
    processed = helper.post_process([block for block in blocks if id(block) not in empty])

    doc = DoclingDocument(name="page")
    for block in processed:
        kind, text = block.type, block.content or ""
        if kind in _LEFT_OUT:
            continue
        if kind == "table":
            data = _table(text)
            tokens, reply = own.get(id(block), ([], ""))
            if data is None or _lost_text(data, reply, tokens) or _misplaced(data, reply):
                raise unreadable
            doc.add_table(data=data)
        elif not text.strip():
            continue
        elif kind == "doc_title":
            doc.add_title(text=text)
        elif kind in ("title", "paragraph_title"):
            doc.add_heading(text=text, level=1)
        elif kind == "equation":
            doc.add_text(label=DocItemLabel.FORMULA, text=text)
        elif kind in ("code", "algorithm"):
            doc.add_code(text=text)
        else:
            doc.add_text(label=DocItemLabel.TEXT, text=text)

    holds_text = any(item.text.strip() for item in doc.texts) or any(
        text.strip() for table in doc.tables for text in _stored(table.data)
    )
    if not holds_text and _unread(helper, layout, asked):
        raise unreadable
    return doc


def _render(path: Path, n: int) -> "Image":
    """Page `n` as the model gets it."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        from PIL import Image

        with Image.open(path) as image:
            return image.convert("RGB")
    from pypdfium2 import PdfDocument

    pdf = PdfDocument(path)
    try:
        page = pdf[n - 1]
        try:
            return page.render(scale=SCALE).to_pil().convert("RGB")
        finally:
            page.close()
    finally:
        pdf.close()


def read_pages(
    path: Path, pages: list[int] | None, ocr_lang: str | None
) -> "Iterator[tuple[int, DoclingDocument]]":
    """Each page as a document without provenance: the worker numbers it."""
    assert pages is not None, "the worker counts the pages of an engine's file"
    try:
        # before the first page, so that a load failure isn't a page's
        client = _client(Path(os.environ["GROUNDLY_ENGINE_MODEL"]))
    except Exception as error:
        line = next(iter(_lines(error)), type(error).__name__)
        raise EngineUnavailable(f"MinerU's model couldn't be loaded: {line}") from error
    for n in pages:
        try:
            doc = _read_page(client, _render(path, n), n)
        except PageFailed:
            raise
        except Exception as error:
            if gpu_failed(error):
                raise EngineUnavailable(f"the GPU failed while MinerU read page {n}") from error
            raise PageFailed(n, f"MinerU failed: {_cause(error)}") from error
        yield n, doc
