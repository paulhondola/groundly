"""The page reader (`docling_pages`) and the page loop (`chunk_pages`). The converter is
stubbed, so no model loads."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from docling.datamodel.base_models import InputFormat
from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
)

from groundly.ingestion import extract_worker


def _docling_doc(page_nos, text="read by docling", header=None) -> DoclingDocument:
    """One document holding `page_nos` (an int or an iterable), each page with an optional
    level-1 header followed by one text item, every item cited to its own page."""
    pages = [page_nos] if isinstance(page_nos, int) else list(page_nos)
    doc = DoclingDocument(name="stub")
    for n in pages:
        doc.add_page(page_no=n, size=Size(width=960, height=540))
        prov = ProvenanceItem(page_no=n, bbox=BoundingBox(l=0, t=540, r=960, b=0), charspan=(0, 0))
        if header:
            doc.add_heading(header, level=1, prov=prov)
        if text:
            doc.add_text(DocItemLabel.TEXT, f"{text} {n}", prov=prov)
    return doc


class _StubConverter:
    def __init__(self, page_count, init_error=None):
        self.page_count = page_count
        self.init_error = init_error
        self.calls: list[tuple[int, int]] = []
        self.formats: list[InputFormat] = []

    def initialize_pipeline(self, fmt):
        self.formats.append(fmt)
        if self.init_error:
            raise self.init_error

    def convert(self, path, page_range):
        self.calls.append(page_range)
        start, end = page_range
        doc = _docling_doc(range(start, min(end, self.page_count) + 1))
        return SimpleNamespace(document=doc, input=SimpleNamespace(page_count=self.page_count))


@pytest.fixture
def install(monkeypatch):
    langs: list[str | None] = []

    def _install(stub):
        def converter(lang):
            langs.append(lang)
            return stub

        monkeypatch.setattr(extract_worker, "_converter", converter)
        return stub

    _install.langs = langs
    return _install


PDF = Path("lec.pdf")


def test_reads_every_page_in_batches(install):
    stub = install(_StubConverter(40))
    assert [n for n, _ in extract_worker.docling_pages(PDF, None, None)] == list(range(1, 41))
    assert stub.calls == [(1, 32), (33, 40)]


def test_each_page_document_holds_only_its_page(install):
    install(_StubConverter(3))
    for n, doc in extract_worker.docling_pages(PDF, None, None):
        assert {t.prov[0].page_no for t in doc.texts} == {n}


def test_page_count_a_multiple_of_the_batch_makes_one_call(install):
    stub = install(_StubConverter(32))
    list(extract_worker.docling_pages(PDF, None, None))
    assert stub.calls == [(1, 32)]


def test_requested_pages_are_read_in_contiguous_runs(install):
    stub = install(_StubConverter(20))
    assert [n for n, _ in extract_worker.docling_pages(PDF, [9, 3, 4], None)] == [3, 4, 9]
    assert stub.calls == [(3, 4), (9, 9)]


def test_a_document_over_the_page_ceiling_is_refused_before_any_page(install, monkeypatch, capsys):
    stub = install(_StubConverter(50))
    monkeypatch.setenv("GROUNDLY_MAX_PAGES", "40")
    read: list[int] = []
    with pytest.raises(SystemExit) as exc:
        read += [n for n, _ in extract_worker.docling_pages(PDF, None, None)]
    assert exc.value.code == extract_worker.EXIT_INPUT_TOO_LARGE
    assert read == [] and stub.calls == [(1, 32)]
    assert "too many pages — 50 exceeds the 40-page limit" in capsys.readouterr().err


def test_a_document_at_the_page_ceiling_is_read(install, monkeypatch):
    install(_StubConverter(20))
    monkeypatch.setenv("GROUNDLY_MAX_PAGES", "20")
    assert len(list(extract_worker.docling_pages(PDF, None, None))) == 20


def test_ocr_lang_reaches_the_converter(install):
    install(_StubConverter(2))
    list(extract_worker.docling_pages(PDF, None, "ro"))
    assert install.langs and set(install.langs) == {"ro"}


def test_model_load_failure_is_retryable(install):
    stub = install(_StubConverter(2, init_error=OSError("couldn't connect to huggingface.co")))
    with pytest.raises(SystemExit) as exc:
        list(extract_worker.docling_pages(PDF, None, None))
    assert exc.value.code == extract_worker.EXIT_MODEL_UNAVAILABLE
    assert stub.calls == []


def test_an_image_is_one_page_on_the_image_pipeline(install):
    stub = install(_StubConverter(1))
    assert [n for n, _ in extract_worker.docling_pages(Path("slide.png"), None, None)] == [1]
    assert stub.formats == [InputFormat.IMAGE]


def _fake_chunk_document(doc, page=None):
    """One chunk per document that has text; its heading is the last section header."""
    texts = [t.text for t in doc.texts]
    if not any(t.label == DocItemLabel.TEXT for t in doc.texts):
        return []
    headers = [t.text for t in doc.texts if t.label == DocItemLabel.SECTION_HEADER]
    return [
        {
            "text": "\n".join(texts),
            "heading_path": headers[-1] if headers else None,
            "page": page,
            "token_count": 1,
        }
    ]


@pytest.fixture
def fake_chunker(monkeypatch):
    monkeypatch.setattr(extract_worker, "chunk_document", _fake_chunk_document)


def _headings(pages):
    return [c["heading_path"] for c in extract_worker.chunk_pages(pages)["chunks"]]


def test_untitled_page_carries_the_previous_heading(fake_chunker):
    pages = [(1, _docling_doc(1, header="Deadlock")), (2, _docling_doc(2))]
    assert _headings(pages) == ["Deadlock", "Deadlock"]


def test_first_untitled_page_has_no_heading(fake_chunker):
    pages = [(1, _docling_doc(1)), (2, _docling_doc(2, header="Later"))]
    assert _headings(pages) == [None, "Later"]


def test_a_page_with_its_own_heading_keeps_it(fake_chunker):
    pages = [(1, _docling_doc(1, header="Deadlock")), (2, _docling_doc(2, header="Scheduling"))]
    assert _headings(pages) == ["Deadlock", "Scheduling"]


def test_blank_page_gets_no_chunk_and_the_carry_continues(fake_chunker):
    pages = [
        (1, _docling_doc(1, header="Deadlock")),
        (2, _docling_doc(2, text=None)),
        (3, _docling_doc(3)),
    ]
    result = extract_worker.chunk_pages(pages)
    assert result["pages"] == 3
    assert [(c["page"], c["heading_path"]) for c in result["chunks"]] == [
        (1, "Deadlock"),
        (3, "Deadlock"),
    ]


def test_on_page_reports_every_page_in_order(fake_chunker):
    seen: list[int] = []
    pages = [(n, _docling_doc(n, text=None if n == 2 else "x")) for n in (1, 2, 3)]
    extract_worker.chunk_pages(pages, seen.append)
    assert seen == [1, 2, 3]


@pytest.mark.slow
def test_carried_heading_is_embedded_like_contextualize():
    pages = [
        (1, _docling_doc(1, text="Mutual exclusion is required.", header="Deadlock")),
        (2, _docling_doc(2, text="Circular wait occurs among processes.")),
    ]
    page2 = [c for c in extract_worker.chunk_pages(pages)["chunks"] if c["page"] == 2]
    assert page2[0]["heading_path"] == "Deadlock"
    assert page2[0]["text"].startswith("Deadlock\n")


@pytest.mark.slow
def test_a_page_with_only_a_picture_and_a_footer_gets_no_chunk():
    """No carried heading and no furniture may become a chunk cited to a page whose body
    holds no text: that chunk's citation would point at content the page does not have."""
    page2 = _docling_doc(2, text=None)
    prov = ProvenanceItem(page_no=2, bbox=BoundingBox(l=0, t=540, r=960, b=0), charspan=(0, 0))
    page2.add_picture(prov=prov)
    page2.add_text(DocItemLabel.PAGE_FOOTER, "2", prov=prov, content_layer=ContentLayer.FURNITURE)
    pages = [
        (1, _docling_doc(1, text="Mutual exclusion is required.", header="Deadlock")),
        (2, page2),
    ]
    assert [c["page"] for c in extract_worker.chunk_pages(pages)["chunks"]] == [1]


def _page(n, *items):
    """A one-page document holding `items` in order: ("h", text) a level-1 heading,
    ("t", text) body text, ("header", text) a running page header (furniture)."""
    doc = DoclingDocument(name="stub")
    doc.add_page(page_no=n, size=Size(width=960, height=540))
    prov = ProvenanceItem(page_no=n, bbox=BoundingBox(l=0, t=540, r=960, b=0), charspan=(0, 0))
    for kind, text in items:
        if kind == "h":
            doc.add_heading(text, level=1, prov=prov)
        elif kind == "header":
            doc.add_text(
                DocItemLabel.PAGE_HEADER, text, prov=prov, content_layer=ContentLayer.FURNITURE
            )
        else:
            doc.add_text(DocItemLabel.TEXT, text, prov=prov)
    return doc


def test_a_heading_met_mid_page_is_the_one_carried_on(fake_chunker):
    pages = [
        (1, _page(1, ("h", "2.1 Processes"), ("t", "a"))),
        (2, _page(2, ("t", "b"), ("h", "2.2 Threads"), ("t", "c"))),
        (3, _page(3, ("t", "d"))),
    ]
    assert _headings(pages)[2] == "2.2 Threads"


def test_a_running_header_does_not_freeze_the_carry(fake_chunker):
    pages = [
        (1, _page(1, ("header", "OS"), ("h", "Deadlock"), ("t", "a"))),
        (2, _page(2, ("header", "OS"), ("h", "Scheduling"), ("t", "b"))),
        (3, _page(3, ("header", "OS"), ("t", "c"))),
    ]
    assert _headings(pages)[2] == "Scheduling"


def _two_readers(doc_by_page: dict[int, DoclingDocument], monkeypatch):
    """Build both the default docling_pages reader (backed by _StubConverter) and an
    independent deterministic second reader over the same per-page documents."""

    class MappingConverter:
        def __init__(self):
            self.calls: list[tuple[int, int]] = []

        def initialize_pipeline(self, fmt):
            pass

        def convert(self, path, page_range):
            self.calls.append(page_range)
            start, end = page_range
            doc = DoclingDocument(name="stub")
            for n in range(start, end + 1):
                if n not in doc_by_page:
                    continue
                src = doc_by_page[n]
                doc.add_page(page_no=n, size=Size(width=960, height=540))
                prov = ProvenanceItem(
                    page_no=n, bbox=BoundingBox(l=0, t=540, r=960, b=0), charspan=(0, 0)
                )
                for item, _ in src.iterate_items(
                    included_content_layers={ContentLayer.BODY, ContentLayer.FURNITURE}
                ):
                    label = getattr(item, "label", None)
                    text = getattr(item, "text", None)
                    if label in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE):
                        doc.add_heading(text, level=1, prov=prov)
                    elif label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER):
                        doc.add_text(label, text, prov=prov, content_layer=ContentLayer.FURNITURE)
                    elif text is not None:
                        doc.add_text(label or DocItemLabel.TEXT, text, prov=prov)
            return SimpleNamespace(document=doc, input=SimpleNamespace(page_count=max(doc_by_page)))

    conv = MappingConverter()
    monkeypatch.setattr(extract_worker, "_converter", lambda _lang: conv)

    alt_calls: list[list[int] | None] = []

    def alt_reader(path: Path, pages: list[int] | None, ocr_lang: str | None):
        alt_calls.append(pages)
        target = sorted(doc_by_page) if pages is None else pages
        for n in target:
            yield n, doc_by_page[n].model_copy(deep=True)

    return (
        ("docling", lambda pages: extract_worker.docling_pages(PDF, pages, None), conv.calls),
        ("alt", lambda pages: alt_reader(PDF, pages, None), alt_calls),
    )


@pytest.mark.parametrize("reader_idx", [0, 1])
def test_leading_blank_and_carry_through_blank_for_both_readers(
    fake_chunker, monkeypatch, reader_idx
):
    docs = {
        1: _docling_doc(1, text=None),
        2: _docling_doc(2, text="Mutual exclusion.", header="Deadlock"),
        3: _docling_doc(3, text=None),
        4: _docling_doc(4, text="Circular wait."),
    }
    _, read_fn, _ = _two_readers(docs, monkeypatch)[reader_idx]
    seen: list[int] = []
    result = extract_worker.chunk_pages(read_fn(None), seen.append, include_preview=True)

    assert seen == [1, 2, 3, 4]
    assert result["pages"] == 4
    assert [(c["page"], c["heading_path"]) for c in result["chunks"]] == [
        (2, "Deadlock"),
        (4, "Deadlock"),
    ]
    assert [p["page"] for p in result["preview_pages"]] == [1, 2, 3, 4]
    assert result["preview_pages"][0]["text"] == ""
    assert result["preview_pages"][2]["text"] == ""
    assert all(p["heading_context_complete"] for p in result["preview_pages"])
    assert result["heading_context_complete"] is True


@pytest.mark.parametrize("reader_idx", [0, 1])
def test_mid_document_preview_skips_earlier_pages_and_marks_context_incomplete(
    fake_chunker, monkeypatch, reader_idx
):
    docs = {
        1: _docling_doc(1, text="Intro.", header="1. Intro"),
        2: _docling_doc(2, text="Continued body."),
        3: _docling_doc(3, text="More body."),
    }
    name, read_fn, calls = _two_readers(docs, monkeypatch)[reader_idx]
    seen: list[int] = []
    result = extract_worker.chunk_pages(
        read_fn([2, 3]), seen.append, expected_pages=[2, 3], include_preview=True
    )

    assert seen == [2, 3]
    if name == "docling":
        assert calls == [(2, 3)]  # no pre-scan of page 1
    else:
        assert calls == [[2, 3]]
    assert [(c["page"], c["heading_path"]) for c in result["chunks"]] == [(2, None), (3, None)]
    assert [p["heading_context_complete"] for p in result["preview_pages"]] == [False, False]
    assert result["heading_context_complete"] is False


def test_mid_document_preview_heading_completeness_transitions(fake_chunker):
    # Page 2 has body only (False), Page 3 opens with a heading after running furniture (True),
    # Page 4 carries Page 3's heading (True).
    pages_2_to_4 = [
        (2, _page(2, ("t", "orphan body"))),
        (3, _page(3, ("header", "OS"), ("h", "Scheduling"), ("t", "round robin"))),
        (4, _page(4, ("t", "time slice"))),
    ]
    res_mixed = extract_worker.chunk_pages(
        pages_2_to_4, expected_pages=[2, 3, 4], include_preview=True
    )
    assert [p["heading_context_complete"] for p in res_mixed["preview_pages"]] == [
        False,
        True,
        True,
    ]
    assert res_mixed["heading_context_complete"] is False
    assert [(c["page"], c["heading_path"]) for c in res_mixed["chunks"]] == [
        (2, None),
        (3, "Scheduling"),
        (4, "Scheduling"),
    ]

    # Starting directly on page 3 (which opens with its own heading after furniture) is complete.
    pages_3_to_4 = [
        (3, _page(3, ("header", "OS"), ("h", "Scheduling"), ("t", "round robin"))),
        (4, _page(4, ("t", "time slice"))),
    ]
    res_complete = extract_worker.chunk_pages(
        pages_3_to_4, expected_pages=[3, 4], include_preview=True
    )
    assert [p["heading_context_complete"] for p in res_complete["preview_pages"]] == [True, True]
    assert res_complete["heading_context_complete"] is True


def test_mid_document_body_before_inline_heading_marks_first_page_incomplete(fake_chunker):
    pages = [
        (2, _page(2, ("t", "orphan"), ("h", "2.2 Threads"), ("t", "details"))),
        (3, _page(3, ("t", "more"))),
    ]
    res = extract_worker.chunk_pages(pages, expected_pages=[2, 3], include_preview=True)
    assert [p["heading_context_complete"] for p in res["preview_pages"]] == [False, True]
    assert res["heading_context_complete"] is False
    assert res["chunks"][1]["heading_path"] == "2.2 Threads"


def test_non_contiguous_preview_drops_carry_across_unread_gap(fake_chunker):
    pages = [
        (2, _page(2, ("h", "2.0 Locks"), ("t", "a"))),
        (4, _page(4, ("t", "b"))),
    ]
    res = extract_worker.chunk_pages(pages, expected_pages=[2, 4], include_preview=True)
    assert [(c["page"], c["heading_path"]) for c in res["chunks"]] == [(2, "2.0 Locks"), (4, None)]
    assert [p["heading_context_complete"] for p in res["preview_pages"]] == [True, False]
    assert res["heading_context_complete"] is False


@pytest.mark.parametrize(
    ("pages", "expected", "match"),
    [
        ([(1, _docling_doc(1)), (1, _docling_doc(1))], None, "duplicate"),
        ([(2, _docling_doc(2)), (1, _docling_doc(1))], None, "out-of-order"),
        ([(0, _docling_doc(0))], None, "invalid page"),
        ([(1, _docling_doc(1)), (3, _docling_doc(3))], None, "missing"),
        ([(2, _docling_doc(2))], [2, 3], "missing expected"),
        ([(1, _docling_doc(1)), (2, _docling_doc(2))], [2], "unexpected page"),
    ],
)
def test_chunk_pages_rejects_bad_page_sequences(fake_chunker, pages, expected, match):
    with pytest.raises(ValueError, match=match):
        extract_worker.chunk_pages(pages, expected_pages=expected)
