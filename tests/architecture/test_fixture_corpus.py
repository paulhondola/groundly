"""The shared fixture corpus: generated text only, a real text layer, probes that resolve."""

import json
import re
from pathlib import Path

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"
PAGE = re.compile(rb"/Type /Page\b")


def test_corpus_has_exactly_these_files():
    files = {p.relative_to(CORPUS).as_posix() for p in CORPUS.rglob("*") if p.is_file()}
    assert files == {
        "Lectures/01-processes.pdf",
        "Lectures/02-memory.pdf",
        "Labs/README.md",
        "Labs/scan-clock.png",
        "expected.json",
    }


def test_pdf_page_counts():
    assert len(PAGE.findall((CORPUS / "Lectures/01-processes.pdf").read_bytes())) == 3
    assert len(PAGE.findall((CORPUS / "Lectures/02-memory.pdf").read_bytes())) == 1


def test_pdfs_carry_their_probe_text():
    assert b"fixed time quantum" in (CORPUS / "Lectures/01-processes.pdf").read_bytes()
    assert b"circular wait" in (CORPUS / "Lectures/01-processes.pdf").read_bytes()
    assert b"not resident in physical memory" in (CORPUS / "Lectures/02-memory.pdf").read_bytes()


def test_scan_is_a_png_without_text():
    data = (CORPUS / "Labs/scan-clock.png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"clock algorithm" not in data


def test_probes_point_at_real_pages():
    probes = json.loads((CORPUS / "expected.json").read_text())
    assert len(probes) == 5
    for probe in probes:
        target = CORPUS / probe["path"]
        assert target.is_file(), probe
        if target.suffix == ".pdf":
            assert 1 <= probe["page"] <= len(PAGE.findall(target.read_bytes())), probe
