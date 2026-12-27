"""What an engine reads in the extraction child, and what happens when it doesn't finish."""

import hashlib
import json
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

import httpx
import pypdfium2
import pytest
from groundly_rag import app as rag_app
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction import extract
from groundly_rag.extraction.failures import gpu_failed
from groundly_rag.pins import IngestionSettings
from groundly_rag.reranker import OverlapReranker
from PIL import Image

from tests.presets import THROWAWAY, THROWAWAY_PRESET

WORKER = Path(__file__).with_name("engine_worker.py")


def _pdf(folder: Path, behavior: str) -> Path:
    """A PDF of three blank pages. Each name has a size of its own, so the bytes differ."""
    path = folder / f"{behavior}.pdf"
    document = pypdfium2.PdfDocument.new()
    for _ in range(3):
        document.new_page(100 + len(behavior), 100)
    document.save(path)
    document.close()
    return path


def _file(path: Path, relative: str | None = None) -> dict:
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    name = relative or path.name
    return {"source": "lec", "path": str(path), "relative_path": name, "sha256": sha}


@pytest.fixture
async def client(tmp_path):
    app = create_app(
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=[sys.executable, str(WORKER)],
        extra_presets=[THROWAWAY_PRESET],
        extra_engines=[THROWAWAY],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as found:
        yield found


async def _index(client, *files: dict, operation: str = "op-00001") -> list[dict]:
    body = {
        "subject": "s",
        "representation": "throwaway",
        "operation": operation,
        "files": list(files),
    }
    reply = await client.post("/index", json=body)
    assert reply.status_code == 200, reply.text
    *outcomes, done = [json.loads(line) for line in reply.text.splitlines()]
    assert done == {"done": True, "cancelled": False}
    return outcomes


async def _hits(client, query: str = "throwaway") -> list[tuple[str, int | None, str]]:
    body = {"subject": "s", "representation": "throwaway", "query": query}
    reply = await client.post("/search", json=body)
    assert reply.status_code == 200, reply.text
    return [(h["relative_path"], h["page"], h["text"]) for h in reply.json()["hits"]]


@pytest.mark.parametrize(
    ("behavior", "cause"),
    [
        ("limit-2", "Throwaway reached its output limit, probably by repeating itself"),
        ("silent-2", "Throwaway gave no answer"),
        ("error-2", "Throwaway failed: the answer broke off"),
    ],
)
async def test_a_page_the_engine_doesnt_finish_fails_its_file(client, tmp_path, behavior, cause):
    [outcome] = await _index(client, _file(_pdf(tmp_path, behavior)))
    assert (outcome["status"], outcome["error"]) == ("failed", f"page 2: {cause}")
    cache = tmp_path / "home/subjects/s/extraction-cache"
    assert not [path for path in cache.rglob("*") if path.is_file() and path.suffix != ".lock"]
    assert await _hits(client) == []


async def test_a_page_without_text_is_empty_and_the_next_keeps_its_number(client, tmp_path):
    [outcome] = await _index(client, _file(_pdf(tmp_path, "empty-2")))
    assert (outcome["status"], outcome["pages"]) == ("indexed", 3), outcome
    found = {(page, text) for _, page, text in await _hits(client)}
    assert found == {(1, "throwaway alpha"), (3, "throwaway charlie")}


@pytest.mark.parametrize(
    ("behavior", "cause"),
    [
        ("gpu-2", "the GPU failed while Throwaway read page 2"),
        pytest.param(
            "abort-2",
            "Throwaway stopped while reading page 2, probably because the GPU failed or ran out "
            "of memory",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGABRT"),
        ),
    ],
)
async def test_a_fault_of_the_computer_keeps_the_earlier_passages(
    client, tmp_path, behavior, cause
):
    [first] = await _index(client, _file(_pdf(tmp_path, "ok"), "course.pdf"))
    assert first["status"] == "indexed", first
    before = await _hits(client)
    assert before

    failing = _file(_pdf(tmp_path, behavior), "course.pdf")
    other = _file(_pdf(tmp_path, "other"))
    failed, after = await _index(client, failing, other, operation="op-00002")
    assert (failed["status"], failed["error"]) == ("failed", cause)
    assert after["status"] == "indexed", after
    kept = [hit for hit in await _hits(client) if hit[0] == "course.pdf"]
    assert sorted(kept) == sorted(before)


async def test_a_missing_last_page_fails_the_file(client, tmp_path):
    [outcome] = await _index(client, _file(_pdf(tmp_path, "short")))
    assert outcome["status"] == "failed"
    assert "missing expected page(s): [3]" in outcome["error"]
    assert await _hits(client) == []


def _encrypted(folder: Path) -> Path:
    """A PDF that asks for a password: its stored password checks match none."""
    path = folder / "locked.pdf"
    check = b"0" * 64
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [] /Count 0 >>",
        b"<< /Filter /Standard /V 1 /R 2 /P -4 /O <" + check + b"> /U <" + check + b"> >>",
    ]
    body = b"%PDF-1.4\n"
    offsets = []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    table = b"xref\n0 4\n0000000000 65535 f \n" + b"".join(
        b"%010d 00000 n \n" % offset for offset in offsets
    )
    trailer = b"trailer\n<< /Size 4 /Root 1 0 R /Encrypt 3 0 R /ID [<00> <00>] >>\n"
    path.write_bytes(body + table + trailer + b"startxref\n%d\n%%%%EOF\n" % len(body))
    return path


async def test_a_pdf_that_cant_be_opened_says_what_pdfium_said(client, tmp_path):
    damaged = tmp_path / "damaged.pdf"
    damaged.write_bytes(b"%PDF-1.7\nnot a document")
    broken, locked = await _index(client, _file(damaged), _file(_encrypted(tmp_path)))
    for outcome, said in ((broken, "Data format error"), (locked, "Incorrect password error")):
        assert outcome["status"] == "failed"
        assert outcome["error"].startswith("parser failed")
        assert f"PDFium: {said}" in outcome["error"]
        assert str(tmp_path) not in outcome["error"]


async def test_an_engine_meets_the_page_limit(client, tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "IngestionSettings", partial(IngestionSettings, max_pages=2))
    [outcome] = await _index(client, _file(_pdf(tmp_path, "ok")))
    assert outcome["error"] == (
        "too many pages — 3 exceeds the 2-page limit "
        "(raise it with: groundly config set ingestion.max_pages <N>)"
    )


async def test_an_engine_reads_an_images_first_frame(client, tmp_path):
    path = tmp_path / "scan.tif"
    frame = Image.new("RGB", (20, 20))
    frame.save(path, save_all=True, append_images=[frame.copy()])
    [outcome] = await _index(client, _file(path))
    assert (outcome["status"], outcome["pages"]) == ("indexed", 1), outcome
    assert await _hits(client) == [("scan.tif", 1, "throwaway alpha")]


async def test_an_engine_meets_the_pixel_limit(client, tmp_path, monkeypatch):
    limited = partial(IngestionSettings, max_image_pixels=100)
    monkeypatch.setattr(extract, "IngestionSettings", limited)
    path = tmp_path / "scan.png"
    Image.new("RGB", (20, 20)).save(path)
    [outcome] = await _index(client, _file(path))
    assert outcome["status"] == "failed"
    assert outcome["error"].startswith("image too large: 20x20")


async def test_other_types_stay_with_docling_in_the_same_child(client, tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("A semaphore counts the processes that may enter.\n")
    outcomes = await _index(client, _file(_pdf(tmp_path, "ok")), _file(note))
    assert [o["status"] for o in outcomes] == ["indexed"] * 2, outcomes
    texts = {name: text for name, _, text in await _hits(client, "semaphore")}
    assert "throwaway" not in texts["note.txt"]


async def test_the_child_is_given_the_folder_of_the_engines_model(
    tmp_path, monkeypatch, cached_models
):
    argv = [sys.executable, str(WORKER)]
    start = rag_app.SubprocessExtractor
    monkeypatch.setattr(
        rag_app, "SubprocessExtractor", lambda **given: start(**{**given, "argv": argv})
    )
    app = create_app(
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        models=cached_models,
        extra_presets=[THROWAWAY_PRESET],
        extra_engines=[replace(THROWAWAY, model="docling")],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        [outcome] = await _index(client, _file(_pdf(tmp_path, "model")))
        assert outcome["status"] == "indexed", outcome
        texts = {text for _, _, text in await _hits(client)}
    assert texts == {f"throwaway {cached_models.path('docling')}"}


async def test_a_model_that_cant_load_is_named_by_the_engine_that_reads(
    client, tmp_path, monkeypatch
):
    def unloadable(*args, **kwargs):
        raise extract.ModelUnavailable(f"no weights in {tmp_path / 'models'}")

    monkeypatch.setattr(extract.SubprocessExtractor, "extract_document", unloadable)
    note = tmp_path / "note.txt"
    note.write_text("A semaphore counts.\n")
    read, left = await _index(client, _file(_pdf(tmp_path, "ok")), _file(note))
    assert read["error"] == "Throwaway's model couldn't be loaded"
    assert left["error"] == (
        "the extraction model couldn't be loaded — run `groundly models install`"
    )


def _chained(link: str, inner: BaseException) -> RuntimeError:
    outer = RuntimeError("conversion failed")
    setattr(outer, link, inner)
    return outer


class OutOfMemoryError(Exception):
    pass


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("[METAL] command buffer execution failed"),
        RuntimeError("cuda error: device-side assert"),
        OutOfMemoryError("tried to allocate"),
        _chained("__cause__", RuntimeError("[metal::malloc] too much")),
        _chained("__context__", _chained("__cause__", RuntimeError("CUDA out of memory"))),
    ],
)
def test_a_gpu_failure_is_recognized_anywhere_in_the_chain(error):
    assert gpu_failed(error)


def test_another_error_is_no_gpu_failure():
    error = _chained("__cause__", ValueError("a bad page"))
    error.__context__ = error  # a cycle ends
    assert not gpu_failed(error)
