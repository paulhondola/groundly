"""SubprocessExtractor keeps one worker for a run and replaces it after a crash or timeout,
driven by a stub worker that speaks the protocol without loading any model."""

import sys
from pathlib import Path

import pytest

from groundly.core.config import IngestionSettings
from groundly.ingestion.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]


def _ex(timeout=30):
    return SubprocessExtractor(IngestionSettings(timeout_seconds=timeout), argv=STUB)


def _pid(extraction):
    return extraction.chunks[0].text


def test_one_worker_serves_the_whole_run(tmp_path):
    files = [tmp_path / f"f{i}.txt" for i in range(3)]
    for f in files:
        f.write_text("x")
    with _ex() as ex:
        assert len({_pid(ex.extract(f)) for f in files}) == 1


def test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        with pytest.raises(ExtractionFailure, match="^parser failed: Segmentation fault"):
            ex.extract(tmp_path / "crash.pdf")
        assert ex.extract(tmp_path / "ok.txt").chunks


def test_a_timeout_names_the_limit_and_the_next_file_still_indexes(tmp_path):
    (tmp_path / "hang.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex(timeout=1) as ex:
        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            ex.extract(tmp_path / "hang.pdf")
        assert ex.extract(tmp_path / "ok.txt").chunks


def test_no_text_keeps_todays_message(tmp_path):
    (tmp_path / "notext.pdf").write_text("x")
    with (
        _ex() as ex,
        pytest.raises(ExtractionFailure, match="^no readable text — OCR found nothing to extract$"),
    ):
        ex.extract(tmp_path / "notext.pdf")


def test_model_unavailable_raises_with_the_workers_cause(tmp_path):
    (tmp_path / "unavail.pdf").write_text("x")
    with _ex() as ex, pytest.raises(ModelUnavailable, match="^rapidocr model missing$"):
        ex.extract(tmp_path / "unavail.pdf")


def test_input_too_large_fails_the_file_with_the_workers_cause(tmp_path):
    (tmp_path / "toolarge.png").write_text("x")
    with _ex() as ex, pytest.raises(ExtractionFailure, match="^image exceeds 100 megapixels$"):
        ex.extract(tmp_path / "toolarge.png")


def test_a_worker_that_exits_between_files_is_restarted(tmp_path):
    (tmp_path / "bye.txt").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        ex.extract(tmp_path / "bye.txt")
        assert ex.extract(tmp_path / "ok.txt").chunks


def test_a_worker_that_dies_between_files_does_not_fail_the_next(tmp_path):
    (tmp_path / "die.txt").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex() as ex:
        ex.extract(tmp_path / "die.txt")
        assert ex.extract(tmp_path / "ok.txt").chunks


def test_close_leaves_no_worker_running(tmp_path):
    (tmp_path / "ok.txt").write_text("x")
    ex = _ex()
    ex.extract(tmp_path / "ok.txt")
    proc = ex._proc
    ex.close()
    ex.close()
    assert proc.poll() is not None


def test_pages_that_each_finish_in_time_never_time_out(tmp_path):
    (tmp_path / "slowpages.pdf").write_text("x")
    with _ex(timeout=1) as ex:
        assert ex.extract(tmp_path / "slowpages.pdf").chunks


def test_a_stalled_page_names_the_per_page_limit_and_the_next_file_indexes(tmp_path):
    (tmp_path / "pagehang.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    with _ex(timeout=1) as ex:
        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            ex.extract(tmp_path / "pagehang.pdf")
        assert ex.extract(tmp_path / "ok.txt").chunks


def test_a_worker_that_dies_after_a_page_is_not_resent(tmp_path):
    (tmp_path / "pagedie.pdf").write_text("x")
    with _ex() as ex, pytest.raises(ExtractionFailure, match="^parser failed: exit code 9$"):
        ex.extract(tmp_path / "pagedie.pdf")
    assert len((tmp_path / "pagedie.pdf.seen").read_text().splitlines()) == 1


def test_the_page_ceiling_reaches_the_worker(tmp_path):
    f = tmp_path / "env.pdf"
    f.write_bytes(b"%PDF-")
    extractor = SubprocessExtractor(IngestionSettings(max_pages=7), argv=STUB)
    with extractor:
        assert extractor.extract(f).chunks[0].text == "7"


def test_preview_mid_document_and_from_page_one_via_session(tmp_path):
    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-")
    with _ex() as ex:
        mid = ex.preview(pdf, [2, 3])
        assert [p.page for p in mid.pages] == [2, 3]
        assert mid.heading_context_complete is False
        assert all(not p.heading_context_complete for p in mid.pages)
        assert [c.page for c in mid.chunks] == [2, 3]
        assert all(c.heading_path is None for c in mid.chunks)
        assert "page 2" in mid.text and "page 3" in mid.text

        head = ex.preview(pdf, [1, 2])
        assert [p.page for p in head.pages] == [1, 2]
        assert head.heading_context_complete is True
        assert all(p.heading_context_complete for p in head.pages)


def test_preview_crash_and_timeout_replace_worker_cleanly(tmp_path):
    crash_pdf = tmp_path / "crash.pdf"
    hang_pdf = tmp_path / "pagehang.pdf"
    slow_pdf = tmp_path / "slowpages.pdf"
    ok_pdf = tmp_path / "ok.pdf"
    for p in (crash_pdf, hang_pdf, slow_pdf, ok_pdf):
        p.write_bytes(b"%PDF-")

    with _ex(timeout=1) as ex:
        first_pid = ex.preview(ok_pdf, [1]).pages[0].text
        with pytest.raises(ExtractionFailure, match="^parser failed: Segmentation fault"):
            ex.preview(crash_pdf, [1])
        after_crash_pid = ex.preview(ok_pdf, [1]).pages[0].text
        assert after_crash_pid != first_pid

        # Each page finishes within 1s -> succeeds
        assert [p.page for p in ex.preview(slow_pdf, [1, 2, 3]).pages] == [1, 2, 3]

        with pytest.raises(
            ExtractionFailure, match="^extraction timed out — no page finished within 1s$"
        ):
            ex.preview(hang_pdf, [1, 2])
        after_timeout_pid = ex.preview(ok_pdf, [1]).pages[0].text
        assert after_timeout_pid != after_crash_pid


def test_preview_preserves_model_unavailable_and_rejects_legacy_worker(tmp_path):
    unavail = tmp_path / "unavail.pdf"
    toolarge = tmp_path / "toolarge.png"
    legacy = tmp_path / "legacy.pdf"
    for p in (unavail, toolarge, legacy):
        p.write_bytes(b"x")

    with _ex() as ex:
        with pytest.raises(ModelUnavailable, match="^rapidocr model missing$"):
            ex.preview(unavail, [1])
        with pytest.raises(ExtractionFailure, match="^image exceeds 100 megapixels$"):
            ex.preview(toolarge, [1])
        with pytest.raises(ExtractionFailure, match="protocol"):
            ex.preview(legacy, [2, 3])


def test_preview_validates_inputs_and_reader_ids_before_spawn(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("hello")
    png = tmp_path / "slide.png"
    png.write_bytes(b"x")
    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-")

    with _ex() as ex:
        with pytest.raises(ExtractionFailure, match="paged"):
            ex.preview(txt, [1])
        with pytest.raises(ExtractionFailure, match="only has page 1"):
            ex.preview(png, [2])
        for bad_pages in ([], [0], [-1], [2, 2], [True]):
            with pytest.raises(ValueError):
                ex.preview(pdf, bad_pages)
        with pytest.raises(ValueError, match="reader"):
            ex.preview(pdf, [1], reader="evil:Explode")
        with pytest.raises(ValueError, match="reader"):
            ex.extract(pdf, reader="../bad")
        assert ex._proc is None


def test_production_worker_rejects_unknown_reader_even_with_env_set(monkeypatch, tmp_path):
    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setenv("GROUNDLY_READER", "alt")
    monkeypatch.setenv("GROUNDLY_READERS", "alt=tests.ingestion.stub_worker:page")
    monkeypatch.setenv("GROUNDLY_TEST_READERS", "alt")

    with (
        SubprocessExtractor(IngestionSettings(timeout_seconds=10), reader="alt") as ex,
        pytest.raises(ExtractionFailure, match="unknown reader"),
    ):
        ex.preview(pdf, [1])


def test_di_second_reader_through_real_worker_subprocess(tmp_path):
    """Drive both `"docling"` (stubbed inside DI worker) and a second reader `"alt"` through
    the real `extract_worker.serve_stdio(..., readers=...)` subprocess boundary."""
    import textwrap

    worker_code = textwrap.dedent("""
        from pathlib import Path
        from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size
        from groundly.ingestion import extract_worker as w

        def _fake_chunk(doc, page=None):
            texts = [t.text for t in doc.texts]
            if not any(t.label == DocItemLabel.TEXT for t in doc.texts):
                return []
            headers = [t.text for t in doc.texts if t.label == DocItemLabel.SECTION_HEADER]
            return [{
                "text": "\\n".join(texts),
                "heading_path": headers[-1] if headers else None,
                "page": page,
                "token_count": len(texts),
            }]

        w.chunk_document = _fake_chunk

        def _doc(n, heading=None, text=None):
            doc = DoclingDocument(name="di")
            doc.add_page(page_no=n, size=Size(width=960, height=540))
            prov = ProvenanceItem(page_no=n, bbox=BoundingBox(l=0, t=540, r=960, b=0), charspan=(0, 0))
            if heading:
                doc.add_heading(heading, level=1, prov=prov)
            if text:
                doc.add_text(DocItemLabel.TEXT, text, prov=prov)
            return doc

        DOCS = {
            1: _doc(1),  # leading blank
            2: _doc(2, heading="Deadlock", text="Mutual exclusion."),
            3: _doc(3),  # blank carrying Deadlock
            4: _doc(4, text="Circular wait."),
        }

        def make_reader(tag):
            def read_pages(path: Path, pages: list[int] | None, ocr_lang: str | None):
                if path.name.startswith("baddup"):
                    yield 1, _doc(1, text="a")
                    yield 1, _doc(1, text="a")
                    return
                if path.name.startswith("badmiss"):
                    yield 2, _doc(2, text="a")
                    return
                target = sorted(DOCS) if pages is None else pages
                for n in target:
                    if pages is not None and n not in pages:
                        raise AssertionError(f"pre-scan forbidden: {n}")
                    yield n, DOCS[n].model_copy(deep=True)
            return read_pages

        w.serve_stdio(readers={"docling": make_reader("docling"), "alt": make_reader("alt")})
    """)

    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-")
    dup_pdf = tmp_path / "baddup.pdf"
    dup_pdf.write_bytes(b"%PDF-")
    miss_pdf = tmp_path / "badmiss.pdf"
    miss_pdf.write_bytes(b"%PDF-")
    argv = [sys.executable, "-c", worker_code]

    with SubprocessExtractor(IngestionSettings(timeout_seconds=10), argv=argv) as ex:
        ext_docling = ex.extract(pdf)
        ext_alt = ex.extract(pdf, reader="alt")
        assert ext_docling == ext_alt
        assert ext_alt.pages == 4
        assert [(c.page, c.heading_path) for c in ext_alt.chunks] == [
            (2, "Deadlock"),
            (4, "Deadlock"),
        ]

        mid = ex.preview(pdf, [3, 4], reader="alt")
        assert [p.page for p in mid.pages] == [3, 4]
        assert mid.pages[0].text == ""
        assert "Circular wait." in mid.pages[1].text
        assert mid.heading_context_complete is False
        assert mid.chunks[0].heading_path is None

        with pytest.raises(ExtractionFailure, match="duplicate"):
            ex.extract(dup_pdf, reader="alt")
        with pytest.raises(ExtractionFailure, match="missing"):
            ex.preview(miss_pdf, [2, 3], reader="alt")
        # Still usable cleanly after failures
        assert ex.preview(pdf, [1, 2], reader="alt").heading_context_complete is True


def test_canceled_preview_reaps_worker_cleans_temp_and_leaves_subject_untouched(
    monkeypatch, tmp_path, subject, course, stub_embedder, stub_extractor
):
    from groundly.core.paths import groundly_home
    from groundly.core.subject import Subject
    from groundly.ingestion.pipeline import IngestionPipeline
    from tests.ingestion.test_pipeline import _snapshot_subject_state

    subj = Subject(subject)
    IngestionPipeline(subject=subj, extractor=stub_extractor(), embedder=stub_embedder()).run(
        [course / "notes.txt"]
    )
    before_subject = _snapshot_subject_state(subj)
    before_home_entries = sorted(
        p.relative_to(groundly_home()).as_posix() for p in groundly_home().rglob("*")
    )

    hang = tmp_path / "hang.pdf"
    hang.write_bytes(b"%PDF-")
    ex = SubprocessExtractor(IngestionSettings(timeout_seconds=30), argv=STUB)

    procs = []
    tmp_dirs = []
    real_start = ex._start

    def cancel_on_wait(*args, **kwargs):
        raise KeyboardInterrupt("canceled by user")

    def start_and_hook():
        real_start()
        procs.append(ex._proc)
        tmp_dirs.append(Path(ex._tmp.name))
        monkeypatch.setattr(ex._replies, "get", cancel_on_wait)

    monkeypatch.setattr(ex, "_start", start_and_hook)

    with pytest.raises(KeyboardInterrupt):
        ex.preview(hang, [1, 2])

    assert len(procs) == 1 and procs[0].poll() is not None
    assert len(tmp_dirs) == 1 and not tmp_dirs[0].exists()
    assert ex._proc is None
    assert ex._tmp is None
    assert _snapshot_subject_state(subj) == before_subject
    assert (
        sorted(p.relative_to(groundly_home()).as_posix() for p in groundly_home().rglob("*"))
        == before_home_entries
    )
