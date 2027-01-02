"""Engines: which one reads a file, and what its extraction's cache key names."""

import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from docx import Document
from groundly_contracts.rag import RagFile
from groundly_rag import pipeline
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.engines import (
    ENGINES,
    CannotBuild,
    Engine,
    has_nvidia_gpu,
    model_revisions,
)
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelStore
from groundly_rag.pins import (
    DOCLING_LAYOUT_MODEL,
    DOCLING_LAYOUT_REVISION,
    DOCLING_MODELS_MODEL,
    DOCLING_MODELS_REVISION,
    EMBEDDING_MODEL,
    HF_REVISION,
)
from groundly_rag.presets import PRESETS
from groundly_rag.reranker import OverlapReranker

from tests.presets import THROWAWAY, THROWAWAY_PRESET

CORPUS = Path(__file__).parents[1] / "fixtures/corpus"
WORKER = Path(__file__).with_name("engine_worker.py")


@pytest.mark.parametrize(
    ("name", "digest"),
    [
        ("a.pdf", "2542b1007d88f4bc967d4b58c36ae64ea482bc991ee8e6221c7f763011405c8b"),
        ("a.png", "5487ba6788cc0e37ad3794b08ada9545a1cdadc0515cbe0a57c3b6e24171583a"),
        ("a.docx", "48e8c28cb6fe7ca1cf5aa9fa7c849d1d6eb8925ff20fe4fd8b2b1157c5fbeae3"),
        ("a.txt", "0b61d8f2d0d20d7ef665f3f2e98bba600e0c7a888e53c2eb9127252fd59e4637"),
    ],
)
def test_doclings_cache_keys_stay_the_same(monkeypatch, name, digest):
    """Never edit this: a changed digest means every course is read again."""
    monkeypatch.setattr(pipeline, "_adapter_version", lambda: "2.115.0+groundly.2")
    file = RagFile(source="lec", path=name, relative_path=name, sha256="0" * 64)
    key = pipeline._document_key(file, Path(name), SubprocessExtractor())
    assert key.digest() == digest


def _file(folder: Path, name: str) -> dict:
    path = folder / name
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"source": "lec", "path": str(path), "relative_path": name, "sha256": sha}


@pytest.fixture
def course(tmp_path, monkeypatch, docling_models) -> list[dict]:
    """A PDF, an image, a DOCX and a note, and a child that finds Docling's models."""
    for name in ("HF_HUB_CACHE", "GROUNDLY_DOCLING"):
        monkeypatch.setenv(name, str(docling_models))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    for name in ("Lectures/02-memory.pdf", "Labs/scan-clock.png", "Labs/README.md"):
        shutil.copy(CORPUS / name, tmp_path)
    document = Document()
    document.add_paragraph("A semaphore counts the processes that may enter.")
    document.save(str(tmp_path / "notes.docx"))
    names = ("02-memory.pdf", "scan-clock.png", "notes.docx", "README.md")
    return [_file(tmp_path, name) for name in names]


def _client(
    tmp_path: Path, engine: Engine = THROWAWAY, models: ModelStore | None = None
) -> httpx.AsyncClient:
    app = create_app(
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=[sys.executable, str(WORKER)],
        extra_presets=[THROWAWAY_PRESET],
        extra_engines=[engine],
        models=models,
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


async def _index(client, files: list[dict], index: str, operation: str) -> tuple[int, int]:
    """The run's cache hits and misses."""
    body = {"subject": "s", "representation": index, "operation": operation, "files": files}
    reply = await client.post("/index", json=body)
    assert reply.status_code == 200, reply.text
    *outcomes, done = [json.loads(line) for line in reply.text.splitlines()]
    assert done == {"done": True, "cancelled": False}
    assert [o["status"] for o in outcomes] == ["indexed"] * len(files), outcomes
    return (
        sum(o["cache"]["hits"] for o in outcomes),
        sum(o["cache"]["misses"] for o in outcomes),
    )


async def _read_by_the_engine(client, index: str) -> set[str]:
    body = {"subject": "s", "representation": index, "query": "throwaway"}
    reply = await client.post("/search", json=body)
    assert reply.status_code == 200, reply.text
    return {h["relative_path"] for h in reply.json()["hits"] if "throwaway" in h["text"]}


async def test_a_second_engine_reuses_what_docling_read_of_other_types(tmp_path, course):
    async with _client(tmp_path) as client:
        assert await _index(client, course, "default", "op-00001") == (0, 4)
        assert await _read_by_the_engine(client, "default") == set()
        assert await _index(client, course, "throwaway", "op-00002") == (2, 2)
        assert await _read_by_the_engine(client, "throwaway") == {
            "02-memory.pdf",
            "scan-clock.png",
        }
        shutil.rmtree(tmp_path / "home/subjects/s/representations/default")
        assert await _index(client, course, "default", "op-00003") == (4, 0)
        assert await _read_by_the_engine(client, "default") == set()


def _keys(name: str, engine: Engine, revisions: dict[str, str]):
    file = RagFile(source="lec", path=name, relative_path=name, sha256="0" * 64)
    extractor = SubprocessExtractor()
    docling = pipeline._document_key(file, Path(name), extractor, ocr_lang="ro")
    found = pipeline._document_key(
        file, Path(name), extractor, ocr_lang="ro", engine=engine, revisions=revisions
    )
    return found, docling, extractor


ENGINE = replace(THROWAWAY, version=lambda: "7", settings=lambda: {"runtime": "mlx", "scale": 2})


@pytest.mark.parametrize("name", ["a.pdf", "a.PNG", "a.jpg"])
def test_an_engine_reads_pdfs_and_images(name):
    key, docling, extractor = _keys(name, ENGINE, {"some/repo": "abc"})
    assert (key.adapter, key.adapter_version) == ("throwaway", "7")
    assert dict(key.model_revisions) == {"some/repo": "abc"}
    assert dict(key.settings) == {
        "runtime": "mlx",
        "scale": 2,
        "max_pages": extractor.max_pages,
        "max_image_pixels": extractor.max_image_pixels,
    }
    assert key.format == docling.format


@pytest.mark.parametrize("name", ["a.docx", "a.pptx", "a.md", "a.ipynb", "a.txt"])
def test_an_engine_leaves_other_types_to_docling(name):
    key, docling, _ = _keys(name, ENGINE, {"some/repo": "abc"})
    assert key == docling


def test_an_engines_revisions_come_from_its_model():
    specs = catalog(mlx=False)
    assert model_revisions(THROWAWAY, specs) == {}
    assert model_revisions(replace(THROWAWAY, model="docling"), specs) == {
        DOCLING_LAYOUT_MODEL: DOCLING_LAYOUT_REVISION,
        DOCLING_MODELS_MODEL: DOCLING_MODELS_REVISION,
        EMBEDDING_MODEL: HF_REVISION,
    }


async def test_an_engines_own_version_changes_its_key_and_rebuilds_nothing(tmp_path, course):
    pdf = course[:1]
    newer = replace(THROWAWAY, version=lambda: "2")
    held = {"subject": "s", "representation": "throwaway"}
    async with _client(tmp_path) as client:
        assert await _index(client, pdf, "throwaway", "op-00001") == (0, 1)
    async with _client(tmp_path, newer) as client:
        assert len((await client.post("/indexed", json=held)).json()["files"]) == 1
        assert await _index(client, [], "throwaway", "op-00002") == (0, 0)
        assert len((await client.post("/indexed", json=held)).json()["files"]) == 1
        assert await _index(client, pdf, "throwaway", "op-00003") == (0, 1)


async def test_an_engines_model_is_part_of_its_key(tmp_path, course, cached_models):
    pdf = course[:1]
    async with _client(tmp_path) as client:
        assert await _index(client, pdf, "throwaway", "op-00001") == (0, 1)
    modelled = replace(THROWAWAY, model="docling")
    async with _client(tmp_path, modelled, cached_models) as client:
        assert await _index(client, pdf, "throwaway", "op-00002") == (0, 1)
        assert await _index(client, pdf, "throwaway", "op-00003") == (1, 0)


def test_the_gpu_is_asked_in_a_child_and_never_on_a_mac(monkeypatch):
    started: list[list[str]] = []
    codes = [0, 1]

    def run(argv, *, timeout, **_):
        started.append(argv)
        assert timeout == 45
        if not codes:
            raise subprocess.TimeoutExpired(argv, timeout)
        return subprocess.CompletedProcess(argv, codes.pop(0))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert has_nvidia_gpu() is False and started == []

    monkeypatch.setattr(sys, "platform", "linux")
    assert [has_nvidia_gpu(), has_nvidia_gpu()] == [True, False]
    ask = "import sys, torch; sys.exit(not torch.cuda.is_available())"
    assert started == [[sys.executable, "-P", "-c", ask]] * 2
    with pytest.raises(CannotBuild) as refused:
        has_nvidia_gpu()
    assert str(refused.value) == (
        "Groundly couldn't check for an NVIDIA GPU within 45 seconds — try again"
    )


def test_the_gpu_check_runs_nothing_from_the_current_directory(tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    (tmp_path / "torch.py").write_text(f"open({str(ran)!r}, 'w').close()\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    has_nvidia_gpu()
    assert not ran.exists()


def test_an_engine_installed_by_name_has_a_model_of_that_name():
    """The command takes the engine's name, and the progress it prints follows the model's."""
    named = {p.built_with.engine for p in PRESETS if p.offered}
    installable = [ENGINES[n] for n in named if n in ENGINES and ENGINES[n].model is not None]
    assert installable
    assert [e.model for e in installable] == [e.name for e in installable]
