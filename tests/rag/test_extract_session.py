"""SubprocessExtractor keeps one worker for a run and replaces it after a crash or timeout,
driven by a stub worker that speaks the protocol without loading any model."""

import json
import sys
from pathlib import Path

import pytest
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.pins import IngestionSettings

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"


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


def test_the_scan_reads_the_same_from_groundlys_folder(docling_models):
    with SubprocessExtractor(docling=docling_models) as extractor:
        [chunk] = extractor.extract(CORPUS / "Labs/scan-clock.png").chunks
    assert chunk.text == "The clock algorithm approximates LRU page replacement."


def test_subprocess_extractor_sets_offline_docling_env(tmp_path):
    docling_dir = tmp_path / "docling-folder"
    docling_dir.mkdir()
    script = tmp_path / "probe.py"
    script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    env = {k: os.environ.get(k) for k in "
        "('HF_HUB_CACHE', 'GROUNDLY_DOCLING', 'HF_HUB_OFFLINE', 'HF_HUB_DISABLE_TELEMETRY')}\n"
        "    chunk = {'text': json.dumps(env), 'heading_path': None, 'page': 1, 'token_count': 1}\n"
        "    Path(req['out']).write_text(json.dumps({'pages': 1, 'chunks': [chunk]}))\n"
        "    sys.stdout.write(json.dumps({'status': 'ok'}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    f = tmp_path / "note.txt"
    f.write_text("hello")
    with SubprocessExtractor(argv=[sys.executable, str(script)], docling=docling_dir) as ex:
        seen = json.loads(ex.extract(f).chunks[0].text)
    assert seen == {
        "HF_HUB_CACHE": str(docling_dir),
        "GROUNDLY_DOCLING": str(docling_dir),
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }


def test_bge_m3_tokenizer_reads_from_groundly_docling_without_hub(tmp_path, monkeypatch):
    import builtins
    import shutil

    from groundly_rag.extraction import extract_worker
    from groundly_rag.models.store import default_store

    store = default_store(Path.home() / ".groundly")
    docling_dir = store.path("docling")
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
