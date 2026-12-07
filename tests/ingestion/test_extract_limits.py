"""Configurable ingestion limits: the parent-side file-size guard and the worker's
env-driven image-pixel cap."""

import io
import json
import sys
from pathlib import Path

import pytest

from groundly.core.config import IngestionSettings
from groundly.ingestion import extract as extract_mod
from groundly.ingestion.extract import ExtractionFailure, SubprocessExtractor

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]


def test_file_size_guard_rejects_before_spawn(tmp_path):
    big = tmp_path / "huge.pdf"
    big.write_bytes(b"x" * 2048)  # 2 KB
    extractor = SubprocessExtractor(IngestionSettings(max_file_size_mb=0.001))  # ~1 KB limit
    with pytest.raises(ExtractionFailure, match="file too large"):
        extractor.extract(big)


def test_no_limit_when_unset(tmp_path):
    # max_file_size_mb=None must not trigger the guard (a subprocess failure would be a
    # different error, so a non-"too large" failure proves the guard was skipped)
    f = tmp_path / "x.pdf"
    f.write_bytes(b"x" * 2048)
    extractor = SubprocessExtractor(IngestionSettings(timeout_seconds=30))
    with pytest.raises(ExtractionFailure) as exc:
        extractor.extract(f)
    assert "file too large" not in str(exc.value)


def test_worker_honors_env_pixel_cap(monkeypatch, tmp_path):
    from PIL import Image

    from groundly.ingestion import extract_worker

    img_path = tmp_path / "small.png"
    Image.new("RGB", (4, 4)).save(img_path)  # 16 px — well under the default cap
    monkeypatch.setenv("GROUNDLY_MAX_IMAGE_PIXELS", "1")  # now even 16 px is "too large"
    with pytest.raises(SystemExit) as exc:
        extract_worker._first_frame(img_path)
    assert exc.value.code == extract_worker.EXIT_INPUT_TOO_LARGE


def test_preview_file_size_guard_rejects_before_spawn(tmp_path):
    big = tmp_path / "huge.pdf"
    big.write_bytes(b"x" * 2048)
    extractor = SubprocessExtractor(IngestionSettings(max_file_size_mb=0.001), argv=STUB)
    with pytest.raises(ExtractionFailure, match="file too large"):
        extractor.preview(big, [1])
    assert extractor._proc is None


def test_preview_page_limit_rejects_before_spawn(tmp_path):
    pdf = tmp_path / "many.pdf"
    pdf.write_bytes(b"%PDF-")
    extractor = SubprocessExtractor(IngestionSettings(max_pages=2), argv=STUB)
    with pytest.raises(ExtractionFailure, match="too many pages"):
        extractor.preview(pdf, [1, 2, 3])
    assert extractor._proc is None


def test_oversized_json_rejected_before_decode_and_cleaned(monkeypatch, tmp_path):
    pdf = tmp_path / "oversizejson.pdf"
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setattr(extract_mod, "MAX_EXTRACTION_JSON_BYTES", 100)

    real_loads = json.loads
    decoded_payloads: list[str] = []

    def spy_loads(s, *a, **k):
        decoded_payloads.append(s)
        return real_loads(s, *a, **k)

    monkeypatch.setattr(extract_mod.json, "loads", spy_loads)
    with SubprocessExtractor(IngestionSettings(timeout_seconds=10), argv=STUB) as ex:
        with pytest.raises(ExtractionFailure, match="extraction output too large"):
            ex.extract(pdf)
        assert not any("x" * 200 in p for p in decoded_payloads)
        with pytest.raises(ExtractionFailure, match="extraction output too large"):
            ex.preview(pdf, [1])
        assert not any("x" * 200 in p for p in decoded_payloads)
        # Stale output file was cleaned up before next request
        assert ex._tmp is None or not (Path(ex._tmp.name) / "extraction.json").exists()


def test_oversized_image_rejected_before_any_reader_runs(tmp_path):
    from PIL import Image

    from groundly.ingestion import extract_worker

    img = tmp_path / "big.png"
    Image.new("RGB", (300, 300), "white").save(img)
    called: list[Path] = []

    def never_called(path, pages, ocr_lang):
        called.append(path)
        return iter([])

    out = tmp_path / "out.json"
    req = json.dumps(
        {
            "in": str(img),
            "out": str(out),
            "ocr_lang": None,
            "reader": "alt",
            "pages": [1],
            "preview": True,
            "settings": {"max_image_pixels": 100},
            "v": 2,
        }
    )
    stdout = io.StringIO()
    extract_worker.serve(io.StringIO(req + "\n"), stdout, readers={"alt": never_called})
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert replies == [{"status": "input_too_large", "v": 2}]
    assert called == []
    assert not out.exists()


@pytest.mark.parametrize("stem", ["badjson", "badstdout", "badshape", "missingout"])
def test_malformed_json_and_invalid_shape_rejected_and_worker_replaced(tmp_path, stem):
    bad = tmp_path / f"{stem}.pdf"
    ok = tmp_path / "ok.pdf"
    bad.write_bytes(b"%PDF-")
    ok.write_bytes(b"%PDF-")

    with SubprocessExtractor(IngestionSettings(timeout_seconds=10), argv=STUB) as ex:
        with pytest.raises(ExtractionFailure):
            ex.extract(bad)
        assert ex.extract(ok).chunks

        with pytest.raises(ExtractionFailure):
            ex.preview(bad, [1])
        preview = ex.preview(ok, [1])
        assert [p.page for p in preview.pages] == [1]
