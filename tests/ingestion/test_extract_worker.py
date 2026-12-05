"""Worker-internal tests: import extract_worker directly rather than going through
the subprocess (extract.py) boundary."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from groundly.core.manifest import CHUNK_MAX_TOKENS
from groundly.ingestion import extract_worker


@pytest.fixture(autouse=True)
def _fresh_converter():
    """The worker keeps one converter per OCR language; tests that stub the class need a miss."""
    extract_worker._converter.cache_clear()
    yield
    extract_worker._converter.cache_clear()


def test_docling_model_fetch_failure_exits_retryable(monkeypatch, tmp_path):
    """Docling's layout models load before the document is parsed: a fetch failure
    (cold HF cache + offline) must exit EXIT_MODEL_UNAVAILABLE (retryable), never be
    recorded as the PDF's terminal parse failure."""
    from docling.document_converter import DocumentConverter

    from groundly.ingestion import extract_worker

    def offline_init(self, format):
        raise OSError("couldn't connect to huggingface.co")

    def no_convert(self, path):
        raise AssertionError("document must not be parsed when models are unavailable")

    monkeypatch.setattr(DocumentConverter, "initialize_pipeline", offline_init)
    monkeypatch.setattr(DocumentConverter, "convert", no_convert)
    with pytest.raises(SystemExit) as exc:
        extract_worker._extract_docling(tmp_path / "lec.pdf")
    assert exc.value.code == extract_worker.EXIT_MODEL_UNAVAILABLE


def _captured_format_options(monkeypatch, ocr_lang):
    """Run _extract_docling with a stub DocumentConverter and return the captured
    format_options — construction only, no models, no parsing."""
    import docling.document_converter as dc

    from groundly.ingestion import extract_worker

    captured = {}

    class StubConverter:
        def __init__(self, format_options):
            captured.update(format_options)

        def initialize_pipeline(self, format):
            raise OSError("stop before any model load")

    monkeypatch.setattr(dc, "DocumentConverter", StubConverter)
    with pytest.raises(SystemExit):  # the stub's OSError → EXIT_MODEL_UNAVAILABLE
        extract_worker._extract_docling(Path("lec.pdf"), ocr_lang)
    return captured


def test_ocr_lang_lands_in_rapidocr_options(monkeypatch):
    """--ocr-lang must reach RapidOcrOptions — both lang and the Rec.lang_type
    pass-through (docling's own mapping yields 'latin', which rapidocr's default
    PP-OCRv6 rec model rejects; the ISO code itself is accepted)."""
    from docling.datamodel.base_models import InputFormat

    opts = _captured_format_options(monkeypatch, "ro")
    ocr_options = opts[InputFormat.PDF].pipeline_options.ocr_options
    assert ocr_options.lang == ["ro"]
    assert ocr_options.rapidocr_params == {"Rec.lang_type": "ro"}


def test_no_ocr_lang_keeps_default_langs(monkeypatch):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import RapidOcrOptions

    opts = _captured_format_options(monkeypatch, None)
    ocr_options = opts[InputFormat.PDF].pipeline_options.ocr_options
    assert ocr_options.lang == RapidOcrOptions(backend="onnxruntime").lang


def test_image_suffixes_route_to_docling(tmp_path):
    """Standalone image extensions land on the docling allowlist and map to the
    'image' format, so `_handle` reads them through the page loop."""
    from groundly.ingestion.formats import DOCLING_FORMATS, DOCLING_SUFFIXES, skip_reason

    for suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"):
        img = tmp_path / f"slide{suffix}"
        img.write_bytes(b"\x89PNG\r\n\x1a\n\x00")
        assert skip_reason(img) is None
        assert suffix in DOCLING_SUFFIXES
        assert DOCLING_FORMATS[suffix] == "image"


def test_image_format_overrides_docling_auto_ocr(monkeypatch):
    """The IMAGE registration is load-bearing: docling's *default* IMAGE OCR is the auto
    resolver (`OcrAutoOptions` → ocrmac/rapidocr/easyocr by environment), which would
    silently diverge from the decision-14 pin. `_converter` must override it with
    the explicit RapidOcrOptions — and deleting the registration drops the IMAGE key,
    failing the second assert."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import OcrAutoOptions, RapidOcrOptions
    from docling.document_converter import ImageFormatOption

    # what we're protecting against: docling's unconfigured IMAGE default is auto, not the pin
    assert isinstance(ImageFormatOption().pipeline_options.ocr_options, OcrAutoOptions)

    opts = _captured_format_options(monkeypatch, None)
    img_pipeline = opts[InputFormat.IMAGE].pipeline_options
    assert img_pipeline.do_ocr is True
    assert isinstance(img_pipeline.ocr_options, RapidOcrOptions)


def test_oversized_image_exits_input_too_large(tmp_path, monkeypatch):
    """An image whose pixel count exceeds the cap must fail fast before docling decodes it
    (decompression-bomb bound), with a specific cause. Cap is lowered so the fixture stays
    tiny — no need to allocate a real 100 MP raster."""
    from PIL import Image

    from groundly.ingestion import extract_worker

    png = tmp_path / "big.png"
    Image.new("RGB", (300, 300), "white").save(png)  # 90k px
    monkeypatch.setattr(extract_worker, "MAX_IMAGE_PIXELS", 100)

    with pytest.raises(SystemExit) as exc:
        extract_worker._first_frame(png)
    assert exc.value.code == extract_worker.EXIT_INPUT_TOO_LARGE


def _image_only_pdf(path, lines):
    # ponytail: PIL's own "PDF" save format is a real (if minimal) single-image-per-page
    # PDF — no need for reportlab/img2pdf just to build a fixture. Page-sized canvas +
    # large font matter: a small font/canvas OCRs to nothing. There is no text layer,
    # so a passing test proves OCR ran (with do_ocr=False it fails at "OCR found no text").
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 80)
    for i, line in enumerate(lines):
        draw.text((100, 200 + i * 150), line, fill="black", font=font)
    img.save(path, "PDF", resolution=200.0)


@pytest.mark.slow
def test_scanned_pdf_indexes_via_ocr(tmp_path):
    """A scanned (image-only) PDF with no text layer must be readable via docling's
    bundled RapidOCR — chunks non-empty, page attribution intact."""

    pdf = tmp_path / "scanned.pdf"
    _image_only_pdf(pdf, ["Deadlock requires mutual exclusion", "and circular wait to occur."])

    result = _via_handle(pdf, tmp_path)

    assert result["chunks"], "OCR found no text"
    assert any("mutual exclusion" in c["text"] for c in result["chunks"])
    assert result["chunks"][0]["page"] == 1


@pytest.mark.slow
def test_scanned_pdf_romanian_diacritics_via_ocr_lang(tmp_path):
    """End-to-end through the explicit ocr_lang path (bundled models, no download):
    Romanian diacritics must survive OCR, not be flattened to ASCII. Note: the
    bundled PP-OCRv6 rec model is multilingual, so the default path reads these
    diacritics too — the plumbing guard is test_ocr_lang_lands_in_rapidocr_options."""

    pdf = tmp_path / "scanned_ro.pdf"
    _image_only_pdf(pdf, ["Excludere mutuală și așteptare circulară", "trebuie să aibă loc."])

    result = _via_handle(pdf, tmp_path, ocr_lang="ro")

    assert result["chunks"], "OCR found no text"
    text = " ".join(c["text"] for c in result["chunks"])
    assert "mutuală" in text or ("ă" in text and "ș" in text)


@pytest.mark.slow
def test_blank_pdf_exits_no_text(tmp_path, monkeypatch):
    """A PDF with no text and no meaningful bitmap content must still exit
    EXIT_NO_TEXT — OCR doesn't invent text that isn't there."""
    from PIL import Image

    from groundly.ingestion import extract_worker

    pdf = tmp_path / "blank.pdf"
    Image.new("RGB", (1700, 2200), "white").save(pdf, "PDF", resolution=200.0)

    monkeypatch.setattr("sys.argv", ["extract_worker", str(pdf), str(tmp_path / "out.json")])
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        extract_worker.main()
    assert exc.value.code == extract_worker.EXIT_NO_TEXT


def _slide_bitmap(text):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1920, 1080), "white")
    ImageDraw.Draw(img).text((120, 440), text, fill="black", font=ImageFont.load_default(size=120))
    return img


def _via_handle(path, tmp_path, ocr_lang=None):
    """Worker output through the product path, `_handle`, as the indexing run gets it."""
    out = tmp_path / "out.json"
    extract_worker._handle(path, out, ocr_lang)
    return json.loads(out.read_text())


@pytest.mark.parametrize("name", ["deck.pdf", "slide.png"])
def test_handle_reads_pdfs_and_images_page_by_page(tmp_path, monkeypatch, name):
    from PIL import Image

    from tests.ingestion.pdf_fixtures import Page, make_pdf
    from tests.ingestion.test_pages import _docling_doc, _fake_chunk_document

    src = tmp_path / name
    if name.endswith(".pdf"):
        make_pdf(src, [Page(lines=[("Mutual exclusion is required here.", 16)])])
    else:
        Image.new("RGB", (64, 64), "white").save(src)
    recorded = []

    def fake_pages(path, pages, lang):
        recorded.append((path.name, pages, lang))
        yield 1, _docling_doc(1)

    monkeypatch.setattr(extract_worker, "docling_pages", fake_pages)
    monkeypatch.setattr(extract_worker, "chunk_document", _fake_chunk_document)
    seen = []
    extract_worker._handle(src, tmp_path / "out.json", "ro", seen.append)
    assert recorded == [(name, None, "ro")]
    assert json.loads((tmp_path / "out.json").read_text())["chunks"][0]["page"] == 1
    assert seen == [1]


@pytest.mark.slow
def test_deck_pages_each_cite_their_own_page(tmp_path):
    """Every page of a slide deck, text, image and mixed alike, is read by docling and
    chunked on its own, so every chunk cites its own page."""
    from tests.ingestion.pdf_fixtures import Page, make_pdf

    body = ("Mutual exclusion and hold-and-wait are both required.", 16)
    pdf = make_pdf(
        tmp_path / "deck.pdf",
        [
            Page(lines=[("Deadlock conditions", 32), body]),
            Page(lines=[("Scheduling", 32)]),
            Page(image=_slide_bitmap("Circular wait occurs"), image_cover=1.0),
            Page(lines=[body], image=_slide_bitmap("Resource graph"), image_cover=0.10),
        ],
    )

    result = _via_handle(pdf, tmp_path)

    assert result["pages"] == 4
    assert {c["page"] for c in result["chunks"]} == {1, 2, 3, 4}
    assert any("Circular wait" in c["text"] and c["page"] == 3 for c in result["chunks"])
    assert any("Deadlock conditions" in c["text"] and c["page"] == 1 for c in result["chunks"])
    assert any("Scheduling" in c["text"] and c["page"] == 2 for c in result["chunks"])


def _image_with_text(path, lines):
    # Standalone image fixture: text rendered onto a page-tall white canvas, no text
    # layer, so a passing OCR read proves the IMAGE pipeline ran. Page-sized canvas +
    # large font matter (a small one OCRs to nothing).
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 80)
    for i, line in enumerate(lines):
        draw.text((100, 150 + i * 150), line, fill="black", font=font)
    img.save(path)


@pytest.mark.slow
def test_standalone_image_indexes_via_ocr(tmp_path):
    """A standalone PNG of text must be readable via the IMAGE pipeline (pinned
    RapidOCR) — chunks non-empty, single-page attribution."""

    png = tmp_path / "slide.png"
    _image_with_text(
        png,
        [
            "Deadlock Conditions",
            "A deadlock requires mutual exclusion",
            "and a circular wait among processes.",
        ],
    )

    result = _via_handle(png, tmp_path)

    assert result["chunks"], "OCR found no text"
    assert any("mutual exclusion" in c["text"] for c in result["chunks"])
    assert result["chunks"][0]["page"] == 1


@pytest.mark.slow
def test_title_only_image_salvages_heading_text(tmp_path):
    """A title-only image parses to a heading-only doc that HybridChunker drops. The
    salvage fallback keeps the OCR'd text so it indexes (searchable, page-1) instead of
    failing with a "found nothing" message that OCR would contradict."""

    png = tmp_path / "title.png"
    _image_with_text(png, ["Mutual Exclusion Principle"])  # single line → section_header

    result = _via_handle(png, tmp_path)

    assert result["chunks"], "heading-only text should be salvaged, not dropped"
    assert "Mutual Exclusion" in result["chunks"][0]["text"]
    assert result["chunks"][0]["page"] == 1


@pytest.mark.slow
def test_multi_frame_image_indexes_first_frame_only(tmp_path):
    """A multi-frame raster (multi-page TIFF) must index frame 0 only — one page, page-1
    attribution — so no chunk carries later-frame text under a page-1 citation (the
    cross-page HybridChunker merge that would otherwise misattribute the page)."""

    tif = tmp_path / "scan.tiff"
    frame0 = _rendered(
        [
            "Deadlock Conditions",
            "A deadlock requires mutual exclusion",
            "in each of the processes here",
        ]
    )
    frame1 = _rendered(["Second Frame", "circular wait lives on the second frame here"])
    frame0.save(tif, save_all=True, append_images=[frame1])

    result = _via_handle(tif, tmp_path)

    assert result["pages"] == 1
    text = " ".join(c["text"] for c in result["chunks"])
    assert "mutual exclusion" in text
    assert "second frame" not in text
    assert all(c["page"] == 1 for c in result["chunks"])


def _rendered(lines):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 80)
    for i, line in enumerate(lines):
        draw.text((100, 150 + i * 150), line, fill="black", font=font)
    return img


@pytest.mark.slow
def test_blank_image_reports_ocr_failure(tmp_path):
    """A text-free image through the subprocess boundary must surface the OCR-specific
    cause, not the generic 'no extractable text'."""
    from PIL import Image

    from groundly.ingestion.extract import ExtractionFailure, SubprocessExtractor

    png = tmp_path / "blank.png"
    Image.new("RGB", (1700, 1000), "white").save(png)

    with pytest.raises(ExtractionFailure, match="OCR found nothing to extract"):
        SubprocessExtractor().extract(png)


class _WhitespaceTokenizer:
    """One token per word, and a decode that collapses whitespace the way bge-m3's does."""

    def __call__(self, text, add_special_tokens, return_offsets_mapping):
        return {"offset_mapping": [m.span() for m in re.finditer(r"\S+", text)]}

    def decode(self, ids):
        raise AssertionError("chunk text is cut from the source, never decoded from tokens")


def test_plain_text_chunks_keep_the_source_verbatim(monkeypatch, tmp_path):
    """Windows are contiguous source slices: indentation and newlines survive, including at
    the start of a window, and joining the chunks gives back the file."""
    from groundly.ingestion import extract_worker

    source = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(400))
    path = tmp_path / "code.py"
    path.write_text(source)
    monkeypatch.setattr(extract_worker, "_bge_m3_tokenizer", _WhitespaceTokenizer)

    chunks = extract_worker._extract_plain_text(path)["chunks"]

    assert len(chunks) > 1
    assert "".join(c["text"] for c in chunks) == source.rstrip()
    assert all(c["token_count"] <= CHUNK_MAX_TOKENS for c in chunks)


@pytest.mark.slow
def test_plain_text_keeps_whitespace_with_the_real_tokenizer(tmp_path):
    from groundly.ingestion import extract_worker

    source = "".join(f"def f{i}(x):\n    if x:\n        return 'ă{i}'\n\n" for i in range(300))
    path = tmp_path / "code.py"
    path.write_text(source)

    chunks = extract_worker._extract_plain_text(path)["chunks"]

    assert len(chunks) > 1
    assert "".join(c["text"] for c in chunks) == source.rstrip()
    assert all(c["token_count"] <= CHUNK_MAX_TOKENS for c in chunks)


def test_plain_text_extraction_imports_neither_transformers_nor_torch(tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers

    tok_file = tmp_path / "tokenizer.json"
    tok = Tokenizer(
        models.WordLevel({"<unk>": 0, "def": 1, "hi():": 2, "return": 3, "1": 4}, unk_token="<unk>")
    )
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.save(str(tok_file))

    code = (
        "import sys, huggingface_hub; from pathlib import Path; "
        "huggingface_hub.hf_hub_download = lambda *a, **k: sys.argv[2]; "
        "from groundly.ingestion import extract_worker; "
        "res = extract_worker._extract_plain_text(Path(sys.argv[1])); "
        "bad = [m for m in ('transformers', 'torch') if m in sys.modules]; "
        "assert res['chunks'] and not bad, bad"
    )
    sample = tmp_path / "hello.py"
    sample.write_text("def hi():\n    return 1\n")
    proc = subprocess.run(
        [sys.executable, "-c", code, str(sample), str(tok_file)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_whitespace_only_plain_text_returns_no_chunks(monkeypatch, tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers

    from groundly.ingestion import extract_worker

    tok = Tokenizer(models.WordLevel({"<unk>": 0, "a": 1}, unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    monkeypatch.setattr(
        extract_worker, "_bge_m3_tokenizer", lambda: extract_worker._BgeM3Tokenizer(tok)
    )
    p = tmp_path / "blank.txt"
    p.write_text("   \n\t\n  ")
    assert extract_worker._extract_plain_text(p)["chunks"] == []


@pytest.mark.slow
def test_rust_docling_tokenizer_matches_overlength_paragraph_chunks():
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
    from docling_core.types.doc import DocItemLabel, DoclingDocument
    from transformers import AutoTokenizer

    from groundly.core.manifest import EMBEDDING_MODEL, HF_REVISION

    doc = DoclingDocument(name="long")
    doc.add_heading("Deadlocks", level=1)
    doc.add_text(
        DocItemLabel.TEXT,
        (
            "Deadlock requires mutual exclusion, hold and wait, no preemption, and circular wait. "
            * 120
        ).strip(),
    )

    mine = extract_worker.chunk_document(doc)
    hf_tok = HuggingFaceTokenizer(
        tokenizer=AutoTokenizer.from_pretrained(EMBEDDING_MODEL, revision=HF_REVISION),
        max_tokens=CHUNK_MAX_TOKENS,
    )
    hf_chunker = HybridChunker(tokenizer=hf_tok, merge_peers=True)
    ref = [
        {
            "text": (t := hf_chunker.contextualize(c)),
            "heading_path": " > ".join(getattr(c.meta, "headings", None) or []) or None,
            "page": None,
            "token_count": hf_tok.count_tokens(t),
        }
        for c in hf_chunker.chunk(doc)
    ]
    assert len(mine) > 1
    assert mine == ref


def _notebook(path, cells):
    path.write_text(json.dumps({"cells": cells, "metadata": {}, "nbformat": 4}))
    return path


def test_notebook_renders_cells_and_drops_outputs(tmp_path):
    from groundly.ingestion import extract_worker

    png = {"output_type": "display_data", "data": {"image/png": "QUJD"}, "metadata": {}}
    path = _notebook(
        tmp_path / "lab.ipynb",
        [
            {"cell_type": "markdown", "metadata": {"id": "x1"}, "source": ["# Lab\n", "Intro\n"]},
            {
                "cell_type": "code",
                "metadata": {},
                "source": "if x:\n    y()",  # nbformat allows a string as well as a list
                "outputs": [png],
                "execution_count": 1,
            },
            {"cell_type": "markdown", "metadata": {}, "source": []},
        ],
    )

    assert extract_worker._notebook_markdown(path) == "# Lab\nIntro\n\n\n```\nif x:\n    y()\n```"


def test_notebook_fence_outlasts_backticks_in_the_code(tmp_path):
    from groundly.ingestion import extract_worker

    code = 'doc = """\n```\nnot a fence\n```\n"""'
    path = _notebook(tmp_path / "lab.ipynb", [{"cell_type": "code", "source": code}])

    assert extract_worker._notebook_markdown(path) == f"````\n{code}\n````"


@pytest.mark.parametrize(
    "content",
    ["{not json", '{"worksheets": []}', '{"cells": [{"source": ["no cell_type"]}]}', "[1]"],
)
def test_unreadable_notebook_names_the_cause(tmp_path, content):
    from groundly.ingestion import extract_worker

    path = tmp_path / "lab.ipynb"
    path.write_text(content)

    with pytest.raises(SystemExit, match="not a readable nbformat 4 notebook"):
        extract_worker._notebook_markdown(path)


def test_empty_notebook_exits_no_text(tmp_path, monkeypatch):
    from groundly.ingestion import extract_worker

    path = _notebook(tmp_path / "lab.ipynb", [{"cell_type": "code", "source": ["  \n"]}])
    monkeypatch.setattr("sys.argv", ["extract_worker", str(path), str(tmp_path / "out.json")])

    with pytest.raises(SystemExit) as exc:
        extract_worker.main()
    assert exc.value.code == extract_worker.EXIT_NO_TEXT


@pytest.mark.slow
def test_notebook_indexes_with_headings_and_intact_code(tmp_path):
    """Through docling: the heading reaches heading_path, which is what `outline` shows the
    host, and no notebook JSON reaches a chunk."""
    from groundly.ingestion import extract_worker

    path = _notebook(
        tmp_path / "lab.ipynb",
        [
            {"cell_type": "markdown", "source": ["# Spark Lab\n", "## Skew\n", "Salting helps.\n"]},
            {"cell_type": "code", "source": ["if skewed:\n", "    salt(key)\n"], "outputs": []},
        ],
    )

    result = extract_worker._extract_notebook(path)
    text = "\n".join(c["text"] for c in result["chunks"])

    assert any("Skew" in (c["heading_path"] or "") for c in result["chunks"])
    assert "if skewed:\n    salt(key)" in text
    assert "cell_type" not in text
