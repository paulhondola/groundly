"""SubprocessExtractor keeps one worker for a run and replaces it after a crash or timeout,
driven by a stub worker that speaks the protocol without loading any model."""

import json
import os
import sys
from pathlib import Path

import groundly_rag.app as rag_app
import pytest
from groundly_rag.document import DOCUMENT_SCHEMA_VERSION, DocumentKey
from groundly_rag.document_io import read_document
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.pins import IngestionSettings

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"


def _ex(timeout=30):
    return SubprocessExtractor(IngestionSettings(timeout_seconds=timeout), argv=STUB)


def _extract_doc(ex, path: Path, out_dir: Path | None = None, *, fmt: str | None = None):
    inferred = fmt or (path.suffix.lstrip(".").lower() or "txt")
    key = _doc_key(path.name, fmt=inferred)
    dest = (out_dir or path.parent) / f"{path.name}.out.jsonl.zst"
    ex.extract_document(path, key, dest)
    with dest.open("rb") as f:
        return list(read_document(f, expected=key))


def _pid(pages):
    return pages[0].blocks[0].text


def test_the_worker_starts_onnxruntime_without_its_telemetry(tmp_path, monkeypatch):
    """ONNX Runtime writes a device ID and an upload queue under the home folder as it loads."""
    for name in list(os.environ):
        if name.startswith(("XDG_", "ORT_", "GITHUB_")) or name == "CI":
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    loads = "import onnxruntime; onnxruntime.get_available_providers()"
    with SubprocessExtractor(argv=[sys.executable, "-c", loads]) as ex:
        ex._start()
        assert ex._proc.wait(timeout=60) == 0
    assert [p.name for p in tmp_path.rglob("*") if "onnxruntime" in p.name] == []


def test_one_worker_serves_the_whole_run(tmp_path):
    files = [tmp_path / f"f{i}.txt" for i in range(3)]
    for f in files:
        f.write_text("x")
    with _ex() as ex:
        assert len({_pid(_extract_doc(ex, f, tmp_path)) for f in files}) == 1


def test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        with pytest.raises(ExtractionFailure, match="^parser failed: Segmentation fault"):
            _extract_doc(ex, tmp_path / "crash.pdf", tmp_path)
        assert _extract_doc(ex, tmp_path / "ok.txt", tmp_path)[0].blocks


def test_a_timeout_names_the_limit_and_the_next_file_still_indexes(tmp_path):
    (tmp_path / "hang.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex(timeout=1) as ex:
        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            _extract_doc(ex, tmp_path / "hang.pdf", tmp_path)
        assert _extract_doc(ex, tmp_path / "ok.txt", tmp_path)[0].blocks


def test_no_text_keeps_todays_message(tmp_path):
    (tmp_path / "notext.pdf").write_text("x")
    with (
        _ex() as ex,
        pytest.raises(ExtractionFailure, match="^no readable text — OCR found nothing to extract$"),
    ):
        _extract_doc(ex, tmp_path / "notext.pdf", tmp_path)


def test_model_unavailable_raises_with_the_workers_cause(tmp_path):
    (tmp_path / "unavail.pdf").write_text("x")
    with _ex() as ex, pytest.raises(ModelUnavailable, match="^rapidocr model missing$"):
        _extract_doc(ex, tmp_path / "unavail.pdf", tmp_path)


def test_input_too_large_fails_the_file_with_the_workers_cause(tmp_path):
    (tmp_path / "toolarge.png").write_text("x")
    with _ex() as ex, pytest.raises(ExtractionFailure, match="^image exceeds 100 megapixels$"):
        _extract_doc(ex, tmp_path / "toolarge.png", tmp_path)


def test_a_worker_that_exits_between_files_is_restarted(tmp_path):
    (tmp_path / "bye.txt").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        _extract_doc(ex, tmp_path / "bye.txt", tmp_path)
        assert _extract_doc(ex, tmp_path / "ok.txt", tmp_path)[0].blocks


def test_a_worker_that_dies_between_files_does_not_fail_the_next(tmp_path):
    (tmp_path / "die.txt").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        _extract_doc(ex, tmp_path / "die.txt", tmp_path)
        assert _extract_doc(ex, tmp_path / "ok.txt", tmp_path)[0].blocks


def test_close_leaves_no_worker_running(tmp_path):
    (tmp_path / "ok.txt").write_text("x")
    ex = _ex()
    _extract_doc(ex, tmp_path / "ok.txt", tmp_path)
    proc = ex._proc
    ex.close()
    ex.close()
    assert proc.poll() is not None


def test_pages_that_each_finish_in_time_never_time_out(tmp_path):
    (tmp_path / "slowpages.pdf").write_text("x")
    with _ex(timeout=1) as ex:
        assert _extract_doc(ex, tmp_path / "slowpages.pdf", tmp_path)[0].blocks


def test_a_stalled_page_names_the_per_page_limit_and_the_next_file_indexes(tmp_path):
    (tmp_path / "pagehang.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex(timeout=1) as ex:
        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            _extract_doc(ex, tmp_path / "pagehang.pdf", tmp_path)
        assert _extract_doc(ex, tmp_path / "ok.txt", tmp_path)[0].blocks


def test_a_worker_that_dies_after_a_page_is_not_resent(tmp_path):
    (tmp_path / "pagedie.pdf").write_text("x")
    with _ex() as ex, pytest.raises(ExtractionFailure, match="^parser failed: exit code 9$"):
        _extract_doc(ex, tmp_path / "pagedie.pdf", tmp_path)
    assert len((tmp_path / "pagedie.pdf.seen").read_text().splitlines()) == 1


def test_the_page_ceiling_reaches_the_worker(tmp_path):
    f = tmp_path / "env.pdf"
    f.write_bytes(b"%PDF-")
    extractor = SubprocessExtractor(IngestionSettings(max_pages=7), argv=STUB)
    with extractor:
        assert _extract_doc(extractor, f, tmp_path)[0].blocks[0].text == "7"


def test_the_scan_reads_the_same_from_groundlys_folder(tmp_path, docling_models):
    with SubprocessExtractor(docling=docling_models) as extractor:
        pages = _extract_doc(extractor, CORPUS / "Labs/scan-clock.png", tmp_path, fmt="image")
    assert [p.physical_page for p in pages] == [1]
    assert pages[0].blocks[0].text == "The clock algorithm approximates LRU page replacement."


def test_subprocess_extractor_sets_offline_docling_env(tmp_path):
    docling_dir = tmp_path / "docling-folder"
    docling_dir.mkdir()
    script = tmp_path / "probe.py"
    script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "from groundly_rag.document import Block, Locator, Page\n"
        "from groundly_rag.document_io import _parse_key, write_document\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    env = {k: os.environ.get(k) for k in "
        "('HF_HUB_CACHE', 'GROUNDLY_DOCLING', 'HF_HUB_OFFLINE', 'HF_HUB_DISABLE_TELEMETRY')}\n"
        "    text = json.dumps(env)\n"
        "    key = _parse_key(req['key'])\n"
        "    page = Page(ordinal=0, physical_page=None, blocks=(Block(kind='text', text=text, heading_path=(), order=0, locator=Locator(page=None, char_start=0, char_end=len(text))),))\n"
        "    with Path(req['out']).open('wb') as f:\n"
        "        write_document(f, key, [page])\n"
        "    sys.stdout.write(json.dumps({'status': 'ok', 'v': req['v']}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    f = tmp_path / "note.txt"
    f.write_text("hello")
    with SubprocessExtractor(argv=[sys.executable, str(script)], docling=docling_dir) as ex:
        seen = json.loads(_extract_doc(ex, f, tmp_path)[0].blocks[0].text)
    assert seen == {
        "HF_HUB_CACHE": str(docling_dir),
        "GROUNDLY_DOCLING": str(docling_dir),
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }


def test_bge_m3_tokenizer_reads_from_groundly_docling_without_hub(
    tmp_path, monkeypatch, docling_models
):
    import builtins
    import shutil

    from groundly_rag.extraction import extract_worker

    docling_dir = docling_models
    copy_dir = tmp_path / "docling"
    copy_dir.mkdir()
    shutil.copy2(docling_dir / "tokenizer.json", copy_dir / "tokenizer.json")

    real_import = builtins.__import__

    def forbid_hub(name, *a, **k):
        if name == "huggingface_hub" or name.startswith("huggingface_hub."):
            raise AssertionError(
                "huggingface_hub must not be imported when GROUNDLY_DOCLING is set"
            )
        return real_import(name, *a, **k)

    monkeypatch.setenv("GROUNDLY_DOCLING", str(copy_dir))
    monkeypatch.setattr(builtins, "__import__", forbid_hub)
    extract_worker._bge_m3_tokenizer.cache_clear()
    try:
        tok = extract_worker._bge_m3_tokenizer()
        assert tok("hello world")["offset_mapping"]
    finally:
        extract_worker._bge_m3_tokenizer.cache_clear()

    monkeypatch.delenv("GROUNDLY_DOCLING", raising=False)
    try:
        with pytest.raises(RuntimeError, match="GROUNDLY_DOCLING is not set"):
            extract_worker._bge_m3_tokenizer()
    finally:
        extract_worker._bge_m3_tokenizer.cache_clear()


def _doc_key(relative_path: str, *, fmt: str = "pdf", sha: str = "a" * 64) -> DocumentKey:
    return DocumentKey(
        source="lectures",
        relative_path=relative_path,
        source_sha256=sha,
        adapter="docling",
        adapter_version="test",
        model_revisions={"docling-layout": "r1"},
        format=fmt,
        settings={"ocr_lang": None, "max_pages": 2000, "max_image_pixels": 100_000_000},
        schema=DOCUMENT_SCHEMA_VERSION,
    )


def test_document_session_reports_progress_and_recovers(tmp_path):
    empty_mid = tmp_path / "emptymiddle.pdf"
    empty_mid.write_bytes(b"%PDF-1.4")
    slow = tmp_path / "slowpages.pdf"
    slow.write_bytes(b"%PDF-1.4")
    hang = tmp_path / "pagehang.pdf"
    hang.write_bytes(b"%PDF-1.4")
    ok = tmp_path / "ok.txt"
    ok.write_text("hello\tworld\n", encoding="utf-8")

    out_empty = tmp_path / "out_empty.jsonl.zst"
    out_slow = tmp_path / "out_slow.jsonl.zst"
    out_hang = tmp_path / "out_hang.jsonl.zst"
    out_ok = tmp_path / "out_ok.jsonl.zst"

    k_empty = _doc_key("emptymiddle.pdf")
    k_slow = _doc_key("slowpages.pdf")
    k_hang = _doc_key("pagehang.pdf")
    k_ok = _doc_key("ok.txt", fmt="txt")

    with _ex(timeout=1) as ex:
        ex.extract_document(empty_mid, k_empty, out_empty)
        with out_empty.open("rb") as f:
            pages = list(read_document(f, expected=k_empty))
        assert [p.physical_page for p in pages] == [1, 2, 3]
        assert pages[1].blocks == ()

        ex.extract_document(slow, k_slow, out_slow)
        with out_slow.open("rb") as f:
            slow_pages = list(read_document(f, expected=k_slow))
        assert [p.physical_page for p in slow_pages] == [1, 2, 3]
        pid_before = slow_pages[0].blocks[0].text

        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            ex.extract_document(hang, k_hang, out_hang)
        assert not out_hang.exists()

        ex.extract_document(ok, k_ok, out_ok)
        with out_ok.open("rb") as f:
            ok_pages = list(read_document(f, expected=k_ok))
        assert len(ok_pages) == 1
        assert ok_pages[0].physical_page is None
        assert ok_pages[0].blocks[0].text != pid_before


def test_handle_document_uses_unfiltered_batches_for_real_docling_reader(tmp_path, monkeypatch):
    from docling_core.types.doc import (
        BoundingBox,
        CoordOrigin,
        DocItemLabel,
        DoclingDocument,
        PageItem,
        ProvenanceItem,
        Size,
    )
    from groundly_rag.document import Locator
    from groundly_rag.extraction import extract_worker

    bbox = BoundingBox(l=0, t=100, r=100, b=80, coord_origin=CoordOrigin.BOTTOMLEFT)
    batch_doc = DoclingDocument(name="batch")
    batch_doc.pages[33] = PageItem(page_no=33, size=Size(width=100, height=100))
    batch_doc.pages[34] = PageItem(page_no=34, size=Size(width=100, height=100))

    pic = batch_doc.add_picture(prov=ProvenanceItem(page_no=33, bbox=bbox, charspan=(0, 0)))
    batch_doc.add_text(
        label=DocItemLabel.TEXT,
        text="Chart text on p33",
        parent=pic,
        prov=ProvenanceItem(page_no=33, bbox=bbox, charspan=(0, 17)),
    )
    shared = "Page 33 prefix.... Page 34 suffix.."
    assert len(shared) == 35
    batch_doc.add_text(
        label=DocItemLabel.PARAGRAPH,
        text=shared,
        prov=ProvenanceItem(page_no=33, bbox=bbox, charspan=(0, 18)),
    )
    batch_doc.texts[-1].prov.append(ProvenanceItem(page_no=34, bbox=bbox, charspan=(19, 35)))

    monkeypatch.setattr(
        extract_worker,
        "_docling_batches",
        lambda path, pages, ocr_lang: [(33, 34, batch_doc)],
    )

    pdf_path = tmp_path / "long.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    out_path = tmp_path / "long.jsonl.zst"
    key = _doc_key("long.pdf")
    seen_pages: list[int] = []

    extract_worker._handle(
        pdf_path,
        out_path,
        None,
        seen_pages.append,
        pages=[33, 34],
        mode="document",
        document_key=key,
    )

    assert seen_pages == [33, 34]
    with out_path.open("rb") as f:
        pages = list(read_document(f, expected=key))
    assert [p.physical_page for p in pages] == [33, 34]
    assert [(b.text, b.locator) for b in pages[0].blocks] == [
        ("Chart text on p33", Locator(page=33, char_start=0, char_end=17)),
        (shared[0:18], Locator(page=33, char_start=0, char_end=18)),
    ]
    assert [(b.text, b.locator) for b in pages[1].blocks] == [
        (shared[19:35], Locator(page=34, char_start=19, char_end=35)),
    ]


def test_rag_tests_start_their_own_extractor():
    assert rag_app.SubprocessExtractor is SubprocessExtractor
