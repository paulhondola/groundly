import io
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from groundly.ingestion import extract_worker as w
from tests.ingestion.test_pages import _docling_doc, _fake_chunk_document, _page


def _run(handler, n):
    reqs = "".join(
        json.dumps({"in": f"/x{i}", "out": f"/o{i}", "ocr_lang": None}) + "\n" for i in range(n)
    )
    out = io.StringIO()
    w.serve(io.StringIO(reqs), out, handle=handler)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    return [line["status"] for line in lines if "status" in line]


def test_serve_maps_each_outcome_to_a_status_and_keeps_going():
    outcomes = iter(
        [
            None,
            SystemExit(w.EXIT_NO_TEXT),
            SystemExit(w.EXIT_MODEL_UNAVAILABLE),
            SystemExit(w.EXIT_INPUT_TOO_LARGE),
            SystemExit("not a readable nbformat 4 notebook"),
            ValueError("docling blew up"),
            None,
        ]
    )

    def handler(i, o, lang, on_page):
        e = next(outcomes)
        if e:
            raise e

    assert _run(handler, 7) == [
        "ok",
        "no_text",
        "model_unavailable",
        "input_too_large",
        "error",
        "error",
        "ok",
    ]


def test_serve_writes_the_cause_to_stderr_before_replying(capsys):
    def handler(i, o, lang, on_page):
        raise SystemExit("not a readable nbformat 4 notebook: boom")

    _run(handler, 1)
    assert capsys.readouterr().err.strip().splitlines()[-1].endswith("boom")


def test_an_unmapped_exit_code_reaches_stderr_as_the_cause(capsys):
    def handler(i, o, lang, on_page):
        raise SystemExit(7)

    assert _run(handler, 1) == ["error"]
    assert capsys.readouterr().err.strip().splitlines()[-1] == "exit code 7"


def test_library_stdout_never_reaches_the_protocol_stream():
    code = textwrap.dedent("""
        import os
        from groundly.ingestion import extract_worker as w
        def h(i, o, lang, on_page):
            print("noise")
            os.write(1, b"raw noise\\n")
            on_page(1)
        w.serve_stdio(handle=h)
    """)
    req = json.dumps({"in": "/a", "out": "/b", "ocr_lang": None}) + "\n"
    r = subprocess.run(
        [sys.executable, "-c", code], input=req, capture_output=True, text=True, check=True
    )
    assert [json.loads(line) for line in r.stdout.splitlines()] == [{"page": 1}, {"status": "ok"}]


def test_page_lines_precede_the_status_line():
    req = json.dumps({"in": "/a", "out": "/b", "ocr_lang": None}) + "\n"
    out = io.StringIO()
    w.serve(io.StringIO(req), out, handle=lambda i, o, lang, on_page: (on_page(1), on_page(2)))
    assert [json.loads(line) for line in out.getvalue().splitlines()] == [
        {"page": 1},
        {"page": 2},
        {"status": "ok"},
    ]


def test_production_serve_registers_only_docling_and_ignores_env_and_wire_params(tmp_path):
    """Production `--serve` accepts only `"docling"`; env vars and wire injection fields can
    never register or select another reader, and unknown requests fail before reading files."""
    missing = tmp_path / "never_opened.pdf"
    out_file = tmp_path / "out.json"
    reqs = (
        "\n".join(
            [
                json.dumps(
                    {"in": str(missing), "out": str(out_file), "ocr_lang": None, "reader": "alt"}
                ),
                json.dumps(
                    {
                        "in": str(missing),
                        "out": str(out_file),
                        "ocr_lang": None,
                        "reader": "tests.ingestion.stub_worker:page",
                    }
                ),
                json.dumps(
                    {
                        "in": str(missing),
                        "out": str(out_file),
                        "ocr_lang": None,
                        "settings": {"module": "os"},
                    }
                ),
                json.dumps(
                    {"in": str(missing), "out": str(out_file), "ocr_lang": None, "module": "os"}
                ),
            ]
        )
        + "\n"
    )
    env = {
        **os.environ,
        "GROUNDLY_READER": "alt",
        "GROUNDLY_READERS": "alt=tests.ingestion.stub_worker:page",
        "GROUNDLY_TEST_READERS": "alt",
    }
    res = subprocess.run(
        [sys.executable, "-m", "groundly.ingestion.extract_worker", "--serve"],
        input=reqs,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    replies = [json.loads(line) for line in res.stdout.splitlines()]
    assert replies == [{"status": "error"}] * 4
    assert not out_file.exists()
    assert "unknown reader" in res.stderr


@pytest.mark.parametrize(
    ("payload", "err_match"),
    [
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "v": 99}, "protocol version"),
        (
            {"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "reader": "missing"},
            "unknown reader",
        ),
        (
            {"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "settings": {"bad_opt": 1}},
            "setting",
        ),
        (
            {"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "extra_field": True},
            "request field",
        ),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "preview": True}, "preview"),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "pages": []}, "pages"),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "pages": [0]}, "page"),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "pages": [2, 2]}, "ascending"),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": None, "pages": [3, 1]}, "ascending"),
        ({"in": "/a.pdf", "out": "/o.json", "ocr_lang": "--bad"}, "OCR language"),
    ],
)
def test_serve_rejects_invalid_protocol_requests_before_processing(
    monkeypatch, payload, err_match, capsys
):
    touched: list[str] = []

    def forbid(*_a, **_k):
        touched.append("called")
        raise AssertionError("must not touch reader")

    monkeypatch.setattr(w, "docling_pages", forbid)
    out = io.StringIO()
    w.serve(io.StringIO(json.dumps(payload) + "\n"), out)
    assert [json.loads(line) for line in out.getvalue().splitlines()] == [{"status": "error"}]
    assert touched == []
    assert err_match in capsys.readouterr().err


def test_serve_di_drives_docling_and_second_reader_through_chunk_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "chunk_document", _fake_chunk_document)
    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-stub")

    docs = {
        1: _page(1),  # leading blank
        2: _page(2, ("h", "Deadlock"), ("t", "Mutual exclusion.")),
        3: _page(3),  # blank carrying Deadlock
        4: _page(4, ("t", "Circular wait.")),
    }
    seen_calls: list[tuple[str, list[int] | None]] = []

    def make_reader(name: str):
        def _read(path: Path, pages: list[int] | None, ocr_lang: str | None):
            seen_calls.append((name, pages))
            for n in sorted(docs) if pages is None else pages:
                yield n, docs[n].model_copy(deep=True)

        return _read

    out_docling = tmp_path / "docling.json"
    out_alt = tmp_path / "alt.json"
    out_preview = tmp_path / "preview.json"
    reqs = (
        "\n".join(
            [
                json.dumps({"in": str(pdf), "out": str(out_docling), "ocr_lang": None}),
                json.dumps(
                    {"in": str(pdf), "out": str(out_alt), "ocr_lang": None, "reader": "alt", "v": 2}
                ),
                json.dumps(
                    {
                        "in": str(pdf),
                        "out": str(out_preview),
                        "ocr_lang": None,
                        "reader": "alt",
                        "pages": [3, 4],
                        "preview": True,
                        "v": 2,
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    w.serve(
        io.StringIO(reqs),
        stdout,
        readers={"docling": make_reader("docling"), "alt": make_reader("alt")},
    )

    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines == [
        {"page": 1},
        {"page": 2},
        {"page": 3},
        {"page": 4},
        {"status": "ok"},
        {"page": 1},
        {"page": 2},
        {"page": 3},
        {"page": 4},
        {"status": "ok", "v": 2},
        {"page": 3},
        {"page": 4},
        {"status": "ok", "v": 2},
    ]
    assert seen_calls == [("docling", None), ("alt", None), ("alt", [3, 4])]

    docling_res = json.loads(out_docling.read_text())
    alt_res = json.loads(out_alt.read_text())
    assert docling_res == alt_res
    assert docling_res["pages"] == 4
    assert [(c["page"], c["heading_path"]) for c in docling_res["chunks"]] == [
        (2, "Deadlock"),
        (4, "Deadlock"),
    ]

    preview_res = json.loads(out_preview.read_text())
    assert [p["page"] for p in preview_res["pages"]] == [3, 4]
    assert preview_res["pages"][0]["text"] == ""
    assert preview_res["pages"][1]["heading_context_complete"] is False
    assert preview_res["heading_context_complete"] is False
    assert preview_res["chunks"][0]["heading_path"] is None


def test_serve_rejects_unsupported_reader_format_combinations(tmp_path, monkeypatch):
    monkeypatch.setattr(
        w, "_bge_m3_tokenizer", lambda: lambda text, **_k: {"offset_mapping": [(0, len(text))]}
    )
    txt = tmp_path / "notes.txt"
    txt.write_text("hello world")
    png = tmp_path / "slide.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    def pdf_only(path: Path, pages: list[int] | None, ocr_lang: str | None):
        yield 1, _docling_doc(1)

    out_ok = tmp_path / "ok.json"
    out_bad1 = tmp_path / "bad1.json"
    out_bad2 = tmp_path / "bad2.json"
    out_bad3 = tmp_path / "bad3.json"
    out_bad4 = tmp_path / "bad4.json"
    reqs = (
        "\n".join(
            [
                # Default docling whole-doc plain text still works
                json.dumps({"in": str(txt), "out": str(out_ok), "ocr_lang": None}),
                # Paged-only reader on .txt rejected
                json.dumps(
                    {"in": str(txt), "out": str(out_bad1), "ocr_lang": None, "reader": "alt"}
                ),
                # PDF-only reader on .png rejected
                json.dumps(
                    {"in": str(png), "out": str(out_bad2), "ocr_lang": None, "reader": "pdfonly"}
                ),
                # Preview on .txt rejected even with docling
                json.dumps(
                    {
                        "in": str(txt),
                        "out": str(out_bad3),
                        "ocr_lang": None,
                        "pages": [1],
                        "preview": True,
                        "v": 2,
                    }
                ),
                # Standalone image page 2 rejected
                json.dumps(
                    {
                        "in": str(png),
                        "out": str(out_bad4),
                        "ocr_lang": None,
                        "pages": [2],
                        "preview": True,
                        "v": 2,
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    w.serve(
        io.StringIO(reqs),
        stdout,
        readers={
            "alt": pdf_only,
            "pdfonly": w.Reader(read_pages=pdf_only, suffixes=frozenset({".pdf"})),
        },
    )
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert replies[0] == {"status": "ok"}
    assert [r["status"] for r in replies[1:]] == ["error", "error", "error", "error"]
    assert out_ok.exists()
    assert not any(p.exists() for p in (out_bad1, out_bad2, out_bad3, out_bad4))


def test_serve_preview_keeps_blank_page_while_extract_reports_no_text(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "chunk_document", _fake_chunk_document)
    pdf = tmp_path / "blank.pdf"
    pdf.write_bytes(b"%PDF-stub")

    def blank_reader(path: Path, pages: list[int] | None, ocr_lang: str | None):
        yield 1, _docling_doc(1, text=None)

    out_extract = tmp_path / "extract.json"
    out_preview = tmp_path / "preview.json"
    reqs = (
        "\n".join(
            [
                json.dumps(
                    {
                        "in": str(pdf),
                        "out": str(out_extract),
                        "ocr_lang": None,
                        "reader": "alt",
                        "v": 2,
                    }
                ),
                json.dumps(
                    {
                        "in": str(pdf),
                        "out": str(out_preview),
                        "ocr_lang": None,
                        "reader": "alt",
                        "pages": [1],
                        "preview": True,
                        "v": 2,
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    w.serve(io.StringIO(reqs), stdout, readers={"alt": blank_reader})
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert replies == [
        {"page": 1},
        {"status": "no_text", "v": 2},
        {"page": 1},
        {"status": "ok", "v": 2},
    ]
    assert not out_extract.exists()
    preview_res = json.loads(out_preview.read_text())
    assert preview_res["pages"] == [
        {"page": 1, "text": "", "chunks": [], "heading_context_complete": True}
    ]
    assert preview_res["text"] == ""
    assert preview_res["chunks"] == []


def test_serve_rejects_missing_and_duplicate_pages_and_clears_stale_out(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "chunk_document", _fake_chunk_document)
    pdf = tmp_path / "lec.pdf"
    pdf.write_bytes(b"%PDF-stub")

    def dup_reader(path: Path, pages: list[int] | None, ocr_lang: str | None):
        yield 1, _docling_doc(1)
        yield 1, _docling_doc(1)

    def missing_reader(path: Path, pages: list[int] | None, ocr_lang: str | None):
        yield 2, _docling_doc(2)

    out_dup = tmp_path / "dup.json"
    out_dup.write_text("stale")
    out_missing = tmp_path / "missing.json"
    out_missing.write_text("stale")

    reqs = (
        "\n".join(
            [
                json.dumps(
                    {"in": str(pdf), "out": str(out_dup), "ocr_lang": None, "reader": "dup", "v": 2}
                ),
                json.dumps(
                    {
                        "in": str(pdf),
                        "out": str(out_missing),
                        "ocr_lang": None,
                        "reader": "missing",
                        "pages": [2, 3],
                        "preview": True,
                        "v": 2,
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    w.serve(io.StringIO(reqs), stdout, readers={"dup": dup_reader, "missing": missing_reader})
    statuses = [json.loads(line) for line in stdout.getvalue().splitlines() if "status" in line]
    assert statuses == [{"status": "error", "v": 2}, {"status": "error", "v": 2}]
    assert not out_dup.exists()
    assert not out_missing.exists()
