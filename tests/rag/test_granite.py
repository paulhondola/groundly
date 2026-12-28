"""Granite: what installing it needs, who never loads it, and what its adapter makes of an
answer. A fake stands in for Docling's converter; the last test runs the real model."""

import hashlib
import json
import platform
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pypdfium2
import pytest
from docling.datamodel.accelerator_options import AcceleratorDevice
from docling.datamodel.base_models import InputFormat, VlmStopReason
from docling.document_converter import DocumentConverter
from docling_core.types.doc import DocItemLabel, DoclingDocument, Size, TableCell, TableData
from groundly_contracts.rag import RagFile
from groundly_rag import engines, pipeline
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.engines import ENGINES, model_revisions
from groundly_rag.extraction import granite
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction.extract_worker import _iter_paged_document_pages
from groundly_rag.extraction.failures import EngineUnavailable, PageFailed
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelMissing, default_store
from groundly_rag.pins import GRANITE_MLX_MODEL, GRANITE_MLX_REVISION
from groundly_rag.presets import PRESETS
from groundly_rag.reranker import OverlapReranker
from PIL import Image, ImageDraw, ImageFont


@pytest.fixture
def cached_granite() -> Path:
    """Granite's folder in the test cache, apart from the required models'. Never downloaded."""
    try:
        return default_store(Path.home() / ".cache" / "groundly-tests" / "optional").path("granite")
    except ModelMissing as exc:
        pytest.skip(str(exc))


def test_rags_process_loads_no_engine_library():
    code = (
        "import sys, groundly_rag.app, groundly_rag.engines; "
        "print([m for m in ('mlx_vlm', 'mineru_vl_utils', 'torch', 'docling') if m in sys.modules])"
    )
    out = subprocess.run(
        [sys.executable, "-P", "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


@pytest.mark.slow
@pytest.mark.skipif(
    (sys.platform, platform.machine()) != ("darwin", "arm64"), reason="MLX needs Apple Silicon"
)
def test_the_child_can_import_mlx_vlm(tmp_path):
    """In the environment the extraction child gets, without weights."""
    code = (
        "import mlx_vlm; from docling.pipeline.vlm_pipeline import VlmPipeline; print('imported')"
    )
    extractor = SubprocessExtractor(
        argv=[sys.executable, "-P", "-c", code], docling=tmp_path, engine_model=tmp_path
    )
    with extractor:
        extractor._start()
        child = extractor._proc
        assert child is not None and child.stdout is not None and extractor._tmp is not None
        status = child.wait(timeout=180)
        assert status == 0, (Path(extractor._tmp.name) / "stderr.log").read_text()


def _doc(*texts: str, label=DocItemLabel.TEXT) -> DoclingDocument:
    """As Docling builds it from one page's answer: its only page is number 1."""
    doc = DoclingDocument(name="page")
    doc.add_page(page_no=1, size=Size(width=100, height=100))
    for text in texts:
        doc.add_text(label=label, text=text)
    return doc


def _result(text="<doctag><text>words</text></doctag", doc=None, tokens=10, stop=None):
    response = SimpleNamespace(
        text=text, num_tokens=tokens, stop_reason=stop or VlmStopReason.UNSPECIFIED
    )
    page = SimpleNamespace(predictions=SimpleNamespace(vlm_response=response))
    return SimpleNamespace(pages=[page], document=doc if doc is not None else _doc("words"))


class _Converter:
    """Gives the same answer to every page, or raises it."""

    def __init__(self, answer) -> None:
        self.answer = answer
        self.calls: list[tuple[int, int]] = []

    def convert(self, path, page_range):
        self.calls.append(page_range)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Puts a converter with the given answer in Docling's place."""
    monkeypatch.setenv("GROUNDLY_ENGINE_MODEL", str(tmp_path))

    def put(answer, runtime="mlx") -> _Converter:
        converter = _Converter(answer)
        monkeypatch.setattr(granite, "_runtime", lambda: runtime)
        monkeypatch.setattr(granite, "_converter", lambda model: converter)
        return converter

    return put


def _read(*pages: int):
    return list(granite.read_pages(Path("a.pdf"), list(pages or (12,)), None))


@pytest.mark.parametrize(
    "answer",
    [
        _result(tokens=8192),
        _result(tokens=9000),
        _result(stop=VlmStopReason.LENGTH),
        # A closed answer doesn't excuse a count that only holds what MLX generated.
        _result("<doctag></doctag>", tokens=8192),
    ],
)
def test_a_page_at_the_output_limit_fails_on_mlx(fake, answer):
    fake(answer)
    with pytest.raises(PageFailed) as raised:
        _read()
    assert str(raised.value) == (
        "page 12: Granite reached its output limit, probably by repeating itself"
    )


@pytest.mark.parametrize(
    ("text", "tokens", "at_limit"),
    [
        ("<doctag><text>words</text>\n</doctag", 8300, False),
        ("<doctag><text>words</text></doctag>", 8300, False),
        ("<doctag><text>words</text><text>words words", 8300, True),
        ("<doctag><text>words</text>", 8192, True),
        ("<doctag><text>words</text><text>words words", 8191, False),
    ],
)
def test_on_transformers_the_count_holds_the_prompt_too(fake, text, tokens, at_limit):
    fake(_result(text, tokens=tokens), runtime="transformers")
    if at_limit:
        with pytest.raises(PageFailed, match="page 12: Granite reached its output limit"):
            _read()
    else:
        assert [n for n, _ in _read()] == [12]


@pytest.mark.parametrize(
    "answer",
    [
        SimpleNamespace(pages=[], document=_doc()),
        SimpleNamespace(
            pages=[SimpleNamespace(predictions=SimpleNamespace(vlm_response=None))],
            document=_doc(),
        ),
    ],
)
def test_a_page_without_a_prediction_has_no_answer(fake, answer):
    fake(answer)
    with pytest.raises(PageFailed) as raised:
        _read()
    assert str(raised.value) == "page 12: Granite gave no answer"


def _wrapped(inner: BaseException, context: bool = False) -> RuntimeError:
    """As Docling wraps what a model raises: the outer message says nothing of it."""
    outer = RuntimeError("Pipeline VlmPipeline failed")
    if context:
        outer.__context__ = inner
    else:
        outer.__cause__ = inner
    return outer


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (_wrapped(ValueError("first\nthe answer broke off\n")), "the answer broke off"),
        (ValueError("plain"), "plain"),
        (_wrapped(ValueError("no file /Users/someone/a course/a.pdf")), "ValueError"),
        (_wrapped(KeyError()), "KeyError"),
    ],
)
def test_an_exception_fails_the_page_with_its_last_line(fake, error, cause):
    fake(error)
    with pytest.raises(PageFailed) as raised:
        _read()
    assert str(raised.value) == f"page 12: Granite failed: {cause}"


class OutOfMemoryError(Exception):
    pass


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("[METAL] Command buffer execution failed"),
        _wrapped(RuntimeError("CUDA error: device-side assert")),
        _wrapped(OutOfMemoryError("no more"), context=True),
    ],
)
def test_a_failure_of_the_gpu_is_not_the_pages(fake, error):
    fake(error)
    with pytest.raises(EngineUnavailable) as raised:
        _read()
    assert str(raised.value) == "the GPU failed while Granite read page 12"


@pytest.mark.parametrize(
    "text",
    [
        "<doctag></doctag",
        "<doctag></doctag>",
        "<doctag><picture><loc_1><loc_2><loc_3><loc_4></picture></doctag",
        "<doctag>\n<|end_of_text|>",
        "<doctag",
        "",
    ],
)
@pytest.mark.parametrize("doc", [_doc(), DoclingDocument(name="none")], ids=["page", "no page"])
def test_an_answer_without_text_is_an_empty_page(fake, text, doc):
    fake(_result(text, doc=doc), runtime="transformers")
    [(n, found)] = _read()
    [page] = _iter_paged_document_pages([(n, found)], expected_pages=[12])
    assert (page.physical_page, page.blocks) == (12, ())


@pytest.mark.parametrize(
    "text",
    [
        "stray words",
        "<doctag><picture><loc_1><loc_2><loc_3><loc_4></picture>stray words</doctag",
    ],
)
def test_text_that_docling_turns_into_nothing_fails_the_page(fake, text):
    doc = _doc()
    doc.add_picture()
    fake(_result(text, doc=doc))
    with pytest.raises(PageFailed) as raised:
        _read()
    assert str(raised.value) == "page 12: Granite's answer couldn't be read"


def _table_doc() -> DoclingDocument:
    doc = _doc()
    cell = TableCell(
        text="cell",
        start_row_offset_idx=0,
        end_row_offset_idx=1,
        start_col_offset_idx=0,
        end_col_offset_idx=1,
    )
    doc.add_table(data=TableData(num_rows=1, num_cols=1, table_cells=[cell]))
    return doc


@pytest.mark.parametrize(
    "doc",
    [
        _doc("words"),
        _doc("words", label=DocItemLabel.CAPTION),
        _doc("words", label=DocItemLabel.PAGE_HEADER),
        _doc("words", label=DocItemLabel.PAGE_FOOTER),
        _table_doc(),
    ],
    ids=["paragraph", "caption", "header", "footer", "table"],
)
def test_any_item_with_text_is_a_page_that_was_read(fake, doc):
    fake(_result(doc=doc))
    assert [n for n, _ in _read()] == [12]


def test_pages_are_read_one_by_one_and_keep_their_numbers(fake):
    converter = fake(_result())
    found = _read(12, 14)
    assert converter.calls == [(12, 12), (14, 14)]
    pages = list(_iter_paged_document_pages(found, expected_pages=[12, 14]))
    assert [(p.physical_page, [b.text for b in p.blocks]) for p in pages] == [
        (12, ["words"]),
        (14, ["words"]),
    ]


def test_the_converter_is_built_once_a_process(monkeypatch, tmp_path):
    loaded = []
    monkeypatch.setattr(
        DocumentConverter, "initialize_pipeline", lambda self, format: loaded.append(format)
    )
    granite._converter.cache_clear()
    for runtime, device in (("transformers", AcceleratorDevice.CUDA), ("mlx", None)):
        monkeypatch.setattr(granite, "_runtime", lambda runtime=runtime: runtime)
        folder = tmp_path / runtime
        converter = granite._converter(folder)
        assert granite._converter(folder) is converter
        options = converter.format_to_options[InputFormat.PDF].pipeline_options
        assert converter.format_to_options[InputFormat.IMAGE].pipeline_options == options
        assert options.artifacts_path == folder
        assert (options.vlm_options.max_new_tokens, options.vlm_options.scale) == (8192, 2.0)
        assert options.vlm_options.inference_framework.value.startswith(runtime)
        if device:
            assert options.accelerator_options.device == device
    assert loaded == [InputFormat.PDF, InputFormat.PDF]
    granite._converter.cache_clear()


@pytest.mark.parametrize(
    ("message", "line"),
    [
        (
            (
                "Model 'ibm-granite/granite-docling-258M-mlx' not found in artifacts_path.\n"
                "Expected location: /somewhere/private\nTo fix this issue:\n  1. Download it"
            ),
            "Model 'ibm-granite/granite-docling-258M-mlx' not found in artifacts_path.",
        ),
        ("\n\nweights are cut short\n", "weights are cut short"),
        ("", "OSError"),
    ],
)
def test_a_model_that_wont_load_is_not_the_files_fault(monkeypatch, tmp_path, message, line):
    def broken(model):
        raise OSError(message)

    monkeypatch.setenv("GROUNDLY_ENGINE_MODEL", str(tmp_path))
    monkeypatch.setattr(granite, "_converter", broken)
    with pytest.raises(EngineUnavailable) as raised:
        _read()
    assert str(raised.value) == f"Granite's model couldn't be loaded: {line}"


def test_without_a_model_folder_nothing_is_built(monkeypatch):
    built = []
    monkeypatch.delenv("GROUNDLY_ENGINE_MODEL", raising=False)
    monkeypatch.setattr(granite, "_converter", built.append)
    with pytest.raises(EngineUnavailable, match="Granite's model couldn't be loaded"):
        _read()
    assert built == []


@pytest.mark.parametrize(("runtime", "library"), [("mlx", "mlx-vlm"), ("transformers",) * 2])
def test_the_cache_key_names_what_changes_granites_output(monkeypatch, runtime, library):
    monkeypatch.setattr(granite, "_runtime", lambda: runtime)
    monkeypatch.setattr(granite.metadata, "version", lambda name: f"{name}-1")
    engine = ENGINES["granite"]
    specs = catalog(mlx=True)
    file = RagFile(source="lec", path="a.pdf", relative_path="a.pdf", sha256="0" * 64)
    key = pipeline._document_key(
        file,
        Path("a.pdf"),
        SubprocessExtractor(),
        engine=engine,
        revisions=model_revisions(engine, specs),
    )
    assert (key.adapter, key.adapter_version) == ("granite", f"docling-1+{library}-1+groundly.1")
    assert key.model_revisions == {GRANITE_MLX_MODEL: GRANITE_MLX_REVISION}
    assert len(GRANITE_MLX_REVISION) == 40
    assert key.settings["runtime"] == runtime
    assert (key.settings["output_limit"], key.settings["render_scale"]) == (8192, 2.0)


@pytest.mark.parametrize(
    ("system", "mlx", "cuda", "runs"),
    [
        ("darwin", True, False, True),
        ("darwin", False, True, False),
        ("linux", True, False, False),
        ("win32", False, True, True),
    ],
)
def test_where_granite_runs(monkeypatch, system, mlx, cuda, runs):
    monkeypatch.setattr(engines.sys, "platform", system)
    monkeypatch.setattr(engines, "mlx_available", lambda: mlx)
    monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: cuda)
    refusal = "Granite needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU"
    assert ENGINES["granite"].cannot_run() == (None if runs else refusal)


def test_granites_preset_is_not_offered():
    [preset] = [p for p in PRESETS if p.name == "granite"]
    [default] = [p for p in PRESETS if p.name == "default"]
    assert (preset.title, preset.offered, preset.built_with.engine) == ("Granite", False, "granite")
    assert preset.built_with.settings == default.built_with.settings
    assert (preset.built_with.chunker, preset.built_with.version) == ("structural", 1)


async def test_a_job_on_granite_is_refused_as_not_offered(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        reply = await client.post("/indexed", json={"subject": "s", "representation": "granite"})
    assert (reply.status_code, reply.json()["detail"]) == (
        409,
        "the preset `granite` isn't offered — use one of: default, fixed",
    )


HEADING = "Memory Paging"
PARAGRAPH = "The operating system keeps a page table for every running process."
CELLS = [["Policy", "Faults"], ["Optimal", "seven"], ["Clock", "twelve"]]
NOTE = "A semaphore counts the threads that may enter."


def _page(lines: list[tuple[str, int]], table: list[list[str]] | None = None) -> Image.Image:
    """An A4 page at 100 dpi: each line in its size, then a ruled table."""
    image = Image.new("RGB", (827, 1169), "white")
    draw = ImageDraw.Draw(image)
    y = 90
    for text, size in lines:
        draw.text((70, y), text, fill="black", font=ImageFont.load_default(size))
        y += size * 3
    font = ImageFont.load_default(20)
    for row in table or []:
        for column, text in enumerate(row):
            x = 70 + column * 300
            draw.rectangle((x, y, x + 300, y + 50), outline="black", width=2)
            draw.text((x + 15, y + 12), text, fill="black", font=font)
        y += 50
    return image


def _recording_proxy() -> tuple[socket.socket, list[bytes]]:
    """A local socket that notes what connects to it, and answers nothing."""
    server = socket.create_server(("127.0.0.1", 0))
    seen: list[bytes] = []

    def accept() -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            connection.settimeout(5)
            try:
                seen.append(connection.recv(200))
            except OSError:
                seen.append(b"")
            connection.close()

    threading.Thread(target=accept, daemon=True).start()
    return server, seen


@pytest.mark.slow
@pytest.mark.models
async def test_granite_reads_a_generated_file(
    cached_granite, docling_models, tmp_path, monkeypatch
):
    """The real model, through RAG and its extraction child, with no way out to the network."""
    home = tmp_path / "home"
    models = default_store(home)
    for folder in (cached_granite, docling_models):
        # a model lives at <name>/<revision folder>
        shutil.copytree(folder, home / "models" / folder.parent.name / folder.name)

    course = tmp_path / "course"
    course.mkdir()
    # the second page is blank: Granite invents a text for such a page when it is asked
    _page([(HEADING, 34), (PARAGRAPH, 20)]).save(
        course / "a.pdf",
        save_all=True,
        append_images=[_page([]), _page([], CELLS)],
        resolution=100,
    )
    _page([(NOTE, 20)]).save(course / "b.png")
    assert len(pypdfium2.PdfDocument(course / "a.pdf")) == 3
    files = [
        {
            "source": "lec",
            "path": str(course / name),
            "relative_path": name,
            "sha256": hashlib.sha256((course / name).read_bytes()).hexdigest(),
        }
        for name in ("a.pdf", "b.png")
    ]

    server, seen = _recording_proxy()
    proxy = f"http://127.0.0.1:{server.getsockname()[1]}"
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        models=models,
        all_presets=True,
    )
    named = {"subject": "s", "representation": "granite"}
    with server:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
            timeout=None,
        ) as client:
            reply = await client.post(
                "/index", json={**named, "operation": "op-00001", "files": files}
            )
            assert reply.status_code == 200, reply.text
            *outcomes, done = [json.loads(line) for line in reply.text.splitlines()]
            assert done == {"done": True, "cancelled": False}
            assert [(o["status"], o["pages"]) for o in outcomes] == [
                ("indexed", 3),
                ("indexed", 1),
            ], outcomes
            reply = await client.post("/search", json={**named, "query": "page table"})
            assert reply.status_code == 200, reply.text
    hits = reply.json()["hits"]
    held: dict[tuple[str, int], str] = {}
    for hit in hits:
        at = (hit["relative_path"], hit["page"])
        held[at] = f"{held.get(at, '')} {hit['heading_path'] or ''} {hit['text']}".casefold()
    assert set(held) == {("a.pdf", 1), ("a.pdf", 3), ("b.png", 1)}
    for at, words in (
        (("a.pdf", 1), ("paging", "page table", "running process")),
        (("a.pdf", 3), ("policy", "optimal", "twelve")),
        (("b.png", 1), ("semaphore", "threads")),
    ):
        assert all(word in held[at] for word in words), (at, held[at])
    # one table, with its rows and cells
    [table] = [h["text"] for h in hits if (h["relative_path"], h["page"]) == ("a.pdf", 3)]
    assert table == "\n".join("\t".join(row) for row in CELLS)
    assert seen == []
