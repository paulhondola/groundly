"""Presets only tests have, and PDFs written by hand so that a test says what each page draws."""

from pathlib import Path

from groundly_rag.chunking import Chunker, Passage, SourceSpan, StructuralChunker
from groundly_rag.engines import Engine
from groundly_rag.models.catalog import ModelFile, ModelSpec
from groundly_rag.presets import PRESETS, BuiltWith, Preset


class _ByLine:
    """One passage per line of a page; splitting a page calls the shared embedder once."""

    def __init__(self, tokenizer, embedder) -> None:
        self._tokenizer = tokenizer
        self._embedder = embedder

    def chunks(self, page):
        found = []
        for block in page.blocks:
            start = 0
            for line in block.text.split("\n"):
                if line.strip():
                    found.append(
                        Passage(
                            text=line,
                            ranking_text=line,
                            page=page.physical_page,
                            heading_path=block.heading_path,
                            source_spans=(
                                SourceSpan(block.order, start, start + len(line), block.locator),
                            ),
                            token_count=self._tokenizer.count_tokens(line),
                        )
                    )
                start += len(line) + 1
        self._embedder.encode([passage.text for passage in found])
        yield from found


BY_LINE = Preset("by-line", "By line", BuiltWith("lines", 1, {}), _ByLine)


def StubDefault(chunker: Chunker) -> Preset:
    """`default` with `chunker` in place of its own."""
    default = next(preset for preset in PRESETS if preset.name == "default")
    return Preset(default.name, default.title, default.built_with, lambda _t, _e: chunker)


def _read_in_the_child(path, pages, ocr_lang):
    raise AssertionError("only the extraction child reads pages")


THROWAWAY = Engine("throwaway", "Throwaway", lambda: "1", _read_in_the_child)
THROWAWAY_PRESET = Preset(
    "throwaway",
    "Throwaway",
    BuiltWith("structural", 1, {"size": 512, "overlap": 64}, "throwaway"),
    lambda tokenizer, _embedder: StructuralChunker(tokenizer, size=512, overlap=64),
)
# The throwaway engine's optional model, for the tests that give the engine one.
THROWAWAY_MODEL = ModelSpec(
    name="throwaway",
    files=(ModelFile("test/throwaway", "000000000001", "file.bin", 1, "0" * 64, "file.bin"),),
    finish=lambda _source, _out: None,
    engine_title="Throwaway",
)


# a PDF content stream that draws a small black square
MARK = "10 10 5 5 re f"


def write_pdf(
    path: Path,
    pages: list[str],
    size: tuple[int, int] = (100, 100),
    annotations: dict[int, str] | None = None,
) -> Path:
    """One page per content stream. `annotations` gives a page, by number, an annotation that
    draws the given stream."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", ""]

    def add(body: str) -> int:
        objects.append(body)
        return len(objects)

    def stream(content: str, head: str = "") -> int:
        return add(f"<< {head}/Length {len(content)} >>\nstream\n{content}\nendstream")

    width, height = size
    box = f"[0 0 {width} {height}]"
    kids = []
    for number, content in enumerate(pages, 1):
        extra = ""
        if drawn := (annotations or {}).get(number):
            look = stream(drawn, f"/Type /XObject /Subtype /Form /BBox {box} ")
            note = add(f"<< /Type /Annot /Subtype /Stamp /Rect {box} /AP << /N {look} 0 R >> >>")
            extra = f" /Annots [{note} 0 R]"
        page = f"<< /Type /Page /Parent 2 0 R /MediaBox {box} /Contents {stream(content)} 0 R"
        kids.append(f"{add(page + extra + ' >>')} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    body = b"%PDF-1.7\n"
    offsets = []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{content}\nendobj\n".encode()
    count = len(objects) + 1
    table = f"xref\n0 {count}\n0000000000 65535 f \n"
    table += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    table += f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n"
    path.write_bytes(body + table.encode())
    return path
