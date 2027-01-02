"""MinerU: what installing it needs, and what its adapter makes of an answer. A fake stands in
for the library's client. The tests with the real library are skipped without the `research`
extra, the last one without the weights too."""

import hashlib
import importlib.util
import json
import platform
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from groundly_contracts.rag import RagFile
from groundly_rag import engines, pipeline
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.engines import ENGINES, model_revisions
from groundly_rag.extraction import mineru
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction.extract_worker import _iter_paged_document_pages
from groundly_rag.extraction.failures import EngineUnavailable, PageFailed
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelMissing, default_store
from groundly_rag.pins import MINERU_MODEL, MINERU_REVISION
from groundly_rag.presets import PRESETS
from groundly_rag.reranker import OverlapReranker
from PIL import Image

from tests.presets import MARK, write_pdf
from tests.rag.mineru_worker import (
    COVERED_ROWS,
    EMPTY_1,
    EMPTY_PAGES,
    UNREADABLE,
    FakeClient,
    at,
    box,
)
from tests.rag.real_engine import reads_a_generated_file

WORKER = Path(__file__).with_name("mineru_worker.py")
APPLE_SILICON = pytest.mark.skipif(
    (sys.platform, platform.machine()) != ("darwin", "arm64"), reason="MLX needs Apple Silicon"
)
EXTRA = pytest.mark.skipif(
    importlib.util.find_spec("mineru_vl_utils") is None, reason="needs groundly[research]"
)


@pytest.fixture
def cached_mineru() -> Path:
    """MinerU's folder in the test cache, apart from the required models'. Never downloaded."""
    try:
        return default_store(Path.home() / ".cache" / "groundly-tests" / "optional").path("mineru")
    except ModelMissing as exc:
        pytest.skip(str(exc))


@pytest.mark.slow
@APPLE_SILICON
@EXTRA
def test_the_child_can_import_mineru(tmp_path):
    """In the environment the extraction child gets, without weights."""
    code = "import mlx_vlm; from mineru_vl_utils import MinerUClient; print('imported')"
    extractor = SubprocessExtractor(
        argv=[sys.executable, "-P", "-c", code], docling=tmp_path, engine_model=tmp_path
    )
    with extractor:
        extractor._start()
        child = extractor._proc
        assert child is not None and child.stdout is not None and extractor._tmp is not None
        status = child.wait(timeout=180)
        assert status == 0, (Path(extractor._tmp.name) / "stderr.log").read_text()


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Puts the fake client in the library's place."""
    monkeypatch.setenv("GROUNDLY_ENGINE_MODEL", str(tmp_path))

    def put(layout="", replies=(), **kwargs) -> FakeClient:
        client = FakeClient(layout, replies, **kwargs)
        monkeypatch.setattr(mineru, "_client", lambda model: client)
        return client

    return put


@pytest.fixture
def page(tmp_path) -> Path:
    """A grey PNG: the fake doesn't look at it."""
    path = tmp_path / "a.png"
    Image.new("L", (1000, 1000), "white").save(path)
    return path


def _blocks(path: Path, n: int = 12):
    """The page as the extraction worker turns it into blocks, numbered `n`."""
    [(_, doc)] = list(mineru.read_pages(path, [1], None))
    [found] = _iter_paged_document_pages([(n, doc)], expected_pages=[n])
    return found.blocks


@pytest.fixture
def pdf12(monkeypatch, page):
    """The page read as number 12, so that a cause shows where the number comes from."""
    monkeypatch.setattr(mineru, "_render", lambda path, n: Image.open(page).convert("RGB"))
    return lambda: list(mineru.read_pages(Path("a.pdf"), [12], None))


def _fails(read, cause: str) -> None:
    with pytest.raises(PageFailed) as raised:
        read()
    assert str(raised.value) == f"page 12: {cause}"


AT_LIMIT = "MinerU reached its output limit, probably by repeating itself"
UNREAD = "MinerU's answer couldn't be read"
THREE = at("text", 0) + at("text", 1) + at("text", 2)


def test_one_block_at_the_output_limit_fails_the_page(fake, pdf12):
    fake(THREE, ["one", "word " * 7783, "three"])
    _fails(pdf12, AT_LIMIT)
    fake(THREE, ["one", "word " * 7782, "three"])
    assert [n for n, _ in pdf12()] == [12]
    client = fake("word " * 7783)
    _fails(pdf12, AT_LIMIT)
    assert client.batches == 0
    html = f"<table><tr><td>{'w ' * 9000}</td></tr></table>"
    fake(at("table", 0), ["<fcel>" + "w " * 9], contents={0: html})
    assert [n for n, _ in pdf12()] == [12]


def test_a_page_without_an_answer_fails(fake, pdf12):
    fake(at("text", 0) + at("text", 1), ["", " "])
    _fails(pdf12, "MinerU gave no answer")


@pytest.mark.parametrize("case", [c for c in UNREADABLE if c.for_the_fake], ids=lambda c: c.name)
def test_an_answer_that_cant_be_read_fails(fake, pdf12, case):
    fake(case.layout, case.replies, contents=case.contents)
    _fails(pdf12, UNREAD)


def test_a_lost_block_beside_text_is_accepted(fake, page):
    fake(at("text", 0) + at("text", 1) + box("text", 100, 200, 100, 280), ["words", ""])
    assert [b.text for b in _blocks(page)] == ["words"]


@pytest.mark.parametrize("case", [c for c in EMPTY_PAGES if c.for_the_fake], ids=lambda c: c.name)
def test_an_answer_without_text_is_an_empty_page(fake, page, case):
    fake(case.layout, case.replies, contents=case.contents)
    assert _blocks(page) == ()


@pytest.mark.parametrize("kind", ["table", "equation"])
def test_a_block_without_text_leaves_the_paragraph(fake, page, kind):
    fake(at("text", 0) + at(kind, 2), ["words", "[Non-Text]"])
    assert [b.text for b in _blocks(page)] == ["words"]


@pytest.mark.parametrize(
    ("own", "content", "text"),
    [
        (
            (
                "<table><tr><td>alpha</td><td>beta | gamma</td></tr>"
                "<tr><td>1 &lt; 2</td><td>*d*</td></tr></table>"
            ),
            None,
            "alpha\tbeta | gamma\n1 < 2\t*d*",
        ),
        (
            '<table><tr><td rowspan="2">A</td><td>b</td></tr><tr><td>c</td></tr></table>',
            None,
            "A\tb\n\tc",
        ),
        (
            "<fcel>A – “q”<lcel><nl><fcel>x<y<fcel>½…<nl>",
            (
                '<table><tr><td colspan="2">A – “q”</td></tr>'
                "<tr><td>x&lt;y</td><td>½…</td></tr></table>"
            ),
            None,
        ),
        (
            "<fcel>O(n²)<fcel>T∞<nl>",
            "<table><tr><td>O(n²)</td><td>T∞</td></tr></table>",
            "O(n²)\tT∞",
        ),
        ("<fcel>10⁻³<nl>", "<table><tr><td>10⁻³</td></tr></table>", "10⁻³"),
    ],
    ids=["html", "rowspan", "rewritten punctuation", "superscripts", "negative exponent"],
)
def test_a_table_becomes_rows_and_cells(fake, page, own, content, text):
    fake(at("table", 0), [own], contents={} if content is None else {0: content})
    [block] = _blocks(page)
    assert block.kind == "table"
    if text is not None:
        assert block.text == text


@pytest.mark.parametrize(
    ("html", "text"),
    [(reply, text) for reply, text in COVERED_ROWS if reply.startswith("<table")],
)
def test_a_row_that_spans_cover_whole_moves_no_cell(fake, page, html, text):
    fake(at("table", 0), [html])
    assert [b.text for b in _blocks(page)] == [text]


def test_a_table_with_a_row_docling_wouldnt_count_fails(fake, pdf12, monkeypatch):
    """The guard behind the removal of covered rows."""
    monkeypatch.setattr(mineru, "_without_covered_rows", lambda text: (text, 3))
    fake(at("table", 0), ['<table><tr><td rowspan="2">A</td></tr><tr></tr><tr></tr></table>'])
    _fails(pdf12, UNREAD)


@pytest.mark.parametrize(
    ("reply", "fits"),
    [
        ("<ecel>" * 200 + "<nl>" + "<fcel>a<nl>" * 99, True),  # 100 rows of 200
        ("<ecel>" * 200 + "<nl>" + "<fcel>a<nl>" * 100, False),
        # rows are counted as the library does: no last `<nl>`, several in a row, any cell mark
        ("<lcel>" * 200 + "<nl>" + "<ucel><nl>" * 99 + "<xcel>", False),
        ("<fcel>a" * 200 + "<nl><nl>" + "<ecel><nl><nl>" * 100, False),
        ("<nl>" * 30_000 + "<fcel>a", True),
    ],
    ids=["at the bound", "a row more", "merge marks", "empty lines", "only line ends"],
)
def test_a_table_too_large_to_expand_fails_before_the_library_does(fake, pdf12, reply, fits):
    client = fake(at("table", 0), [reply], contents={0: EMPTY_1})
    if not fits:
        client.post_process = lambda blocks: pytest.fail("the table was expanded")
        _fails(pdf12, UNREAD)
        return
    # the bound passes it on: what the fake gives back is judged as any table
    client.replies = [reply.replace("a", "")]
    assert [n for n, _ in pdf12()] == [12]


TOO_MUCH_MEMORY = (
    "MinerU can't read this page's shape: it is so long and narrow, or holds so many large "
    "blocks, that it would need too much memory"
)


@pytest.mark.parametrize(
    ("size", "layout", "fits"),
    [
        ((10_000, 10_000), at("text", 0), True),  # the largest image the worker accepts
        ((10_000, 10_000), box("text", 0, 0, 1000, 1000), True),
        ((2400, 3400), "".join(at("text", row) for row in range(9)), True),
        ((300_000, 100), box("text", 0, 0, 1000, 1000), False),
        ((100, 300_000), box("table", 0, 0, 1000, 1000), False),
        ((60_000, 100), box("text", 0, 0, 1000, 1000) * 6, False),  # many boxes add up
        ((300_000, 100), box("image", 0, 0, 1000, 1000), True),  # a picture isn't cropped
    ],
)
def test_crops_that_would_take_too_much_memory_fail_before_they_are_made(
    fake, pdf12, monkeypatch, size, layout, fits
):
    client = fake(layout, ["words"] * 9)
    monkeypatch.setattr(mineru, "_render", lambda path, n: SimpleNamespace(size=size, mode="RGB"))
    if fits:
        assert [n for n, _ in pdf12()] == [12]
        return
    client.prepare_for_extract = lambda image, blocks: pytest.fail("the crops were made")
    _fails(pdf12, TOO_MUCH_MEMORY)


def test_the_page_that_is_rendered_is_the_one_asked_for(tmp_path):
    mark = "0 0 50 50 re f"
    path = write_pdf(tmp_path / "a.pdf", ["", mark, ""], (100, 100))
    dark = [mineru._render(path, n).convert("L").getextrema()[0] < 128 for n in (1, 2, 3)]
    assert dark == [False, True, False]


def test_the_stored_cells_are_the_workers(fake, page):
    """`_stored` decides what is lost, so it has to agree with what the worker stores."""
    html = (
        '<table><tr><td rowspan="2" colspan="2">merged</td><td>b</td></tr><tr><td>c</td></tr>'
        '<tr><td colspan="3">wide</td></tr><tr><td></td><td rowspan="2">tall</td><td>d</td></tr>'
        "<tr><td>e</td><td>f</td></tr></table>"
    )
    data = mineru._table(html)
    fake(at("table", 0), [html])
    [block] = _blocks(page)
    stored = [block.text[b.start : b.end] for b in block.split_boundaries if b.kind == "cell"]
    assert data is not None
    assert [text for text in mineru._stored(data) if text] == stored
    assert stored == ["merged", "b", "c", "wide", "tall", "d", "e", "f"]


@pytest.mark.parametrize("written", ["[G3XA]", "[ G3XA ]"])
def test_a_picture_in_a_table_is_no_lost_text(fake, page, written):
    html = '<table><tr><td><img src="data:image/jpeg;base64,AA"/> word</td></tr></table>'
    fake(at("table", 0), [f"<fcel>{written} word<nl>"], contents={0: html}, tokens={0: "[G3XA]"})
    assert [b.text.strip() for b in _blocks(page)] == ["word"]


def test_headers_footers_and_page_numbers_are_left_out(fake, page):
    kinds = ("header", "title", "aside_text", "text", "footer", "page_number")
    fake("".join(at(kind, row) for row, kind in enumerate(kinds)), list(kinds))
    assert [(b.kind, b.text, b.heading_path) for b in _blocks(page)] == [
        ("heading", "title", ()),
        ("paragraph", "aside_text", ("title",)),
        ("paragraph", "text", ("title",)),
    ]


def test_text_is_kept_as_written(fake, page):
    paragraph, code = "1. #a_b* | <c>", "for x in y:\n    pass"
    fake(at("text", 0) + at("code", 1), [paragraph, code])
    assert [(b.kind, b.text) for b in _blocks(page)] == [("paragraph", paragraph), ("code", code)]


def test_pages_keep_their_numbers(fake, tmp_path, page):
    client = fake(at("text", 0), ["words"])
    path = write_pdf(tmp_path / "a.pdf", [MARK] * 3, (100, 100))
    found = list(mineru.read_pages(path, [2, 3], None))
    assert [n for n, _ in found] == [2, 3]
    assert client.sizes == [(200, 200)] * 2
    assert [n for n, _ in mineru.read_pages(page, [1], None)] == [1]


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (ValueError("first\nthe answer broke off"), "the answer broke off"),
        (ValueError("no file /Users/someone/a course/a.pdf"), "ValueError"),
    ],
)
def test_an_exception_fails_the_page(fake, pdf12, error, cause):
    fake(error=error)
    _fails(pdf12, f"MinerU failed: {cause}")


class OutOfMemoryError(Exception):
    pass


def _wrapped(inner: BaseException) -> RuntimeError:
    outer = RuntimeError("the batch failed")
    outer.__cause__ = inner
    return outer


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("[METAL] Command buffer execution failed"),
        _wrapped(RuntimeError("CUDA error: device-side assert")),
        OutOfMemoryError("no more"),
    ],
)
def test_a_failure_of_the_gpu_is_not_the_pages(fake, pdf12, error):
    fake(error=error)
    with pytest.raises(EngineUnavailable) as raised:
        pdf12()
    assert str(raised.value) == "the GPU failed while MinerU read page 12"


def test_a_model_that_wont_load_is_not_the_files_fault(monkeypatch, tmp_path, pdf12):
    def broken(model):
        raise OSError("\nweights are cut short\nsecond line")

    monkeypatch.setenv("GROUNDLY_ENGINE_MODEL", str(tmp_path))
    monkeypatch.setattr(mineru, "_client", broken)
    with pytest.raises(EngineUnavailable) as raised:
        pdf12()
    assert str(raised.value) == "MinerU's model couldn't be loaded: weights are cut short"
    built = []
    monkeypatch.delenv("GROUNDLY_ENGINE_MODEL")
    monkeypatch.setattr(mineru, "_client", built.append)
    with pytest.raises(EngineUnavailable, match="^MinerU's model couldn't be loaded: "):
        pdf12()
    assert built == []


@pytest.mark.parametrize(("runtime", "library"), [("mlx", "mlx-vlm"), ("transformers",) * 2])
def test_the_cache_key_names_what_changes_minerus_output(monkeypatch, runtime, library):
    monkeypatch.setattr(mineru, "_runtime", lambda: runtime)
    monkeypatch.setattr(mineru.metadata, "version", lambda name: f"{name}-1")
    specs = catalog(mlx=True)

    def key(name: str, engine=None):
        file = RagFile(source="lec", path=name, relative_path=name, sha256="0" * 64)
        revisions = model_revisions(engine, specs) if engine else {}
        return pipeline._document_key(
            file, Path(name), SubprocessExtractor(), engine=engine, revisions=revisions
        )

    for name in ("a.pdf", "a.png"):
        found = key(name, ENGINES["mineru"])
        assert (found.adapter, found.adapter_version) == (
            "mineru",
            f"docling-1+mineru-vl-utils-1+{library}-1+groundly.3",
        )
        assert found.model_revisions == {MINERU_MODEL: MINERU_REVISION}
        assert found.settings["runtime"] == runtime
        assert (found.settings["output_limit"], found.settings["render_scale"]) == (8192, 2.0)
        digests = {found.digest(), key(name).digest(), key(name, ENGINES["granite"]).digest()}
        assert len(digests) == 3
    assert key("a.docx", ENGINES["mineru"]) == key("a.docx")


NO_GPU = "MinerU needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU"
NO_EXTRA = "MinerU isn't part of this install — install `groundly[research]`"


@pytest.mark.parametrize(
    ("system", "mlx", "cuda", "runs"),
    [
        ("darwin", True, False, True),
        ("darwin", False, True, False),
        ("linux", True, False, False),
        ("win32", False, True, True),
    ],
)
def test_where_mineru_runs(monkeypatch, system, mlx, cuda, runs):
    monkeypatch.setattr(engines.sys, "platform", system)
    monkeypatch.setattr(engines, "mlx_available", lambda: mlx)
    monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: cuda)
    monkeypatch.setattr(engines, "find_spec", lambda name: None)
    assert ENGINES["mineru"].cannot_run() == (NO_EXTRA if runs else NO_GPU)
    monkeypatch.setattr(engines, "find_spec", lambda name: object())
    assert ENGINES["mineru"].cannot_run() == (None if runs else NO_GPU)


def _rag(home: Path, **kwargs) -> httpx.AsyncClient:
    app = create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        **kwargs,
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


def _named(index="mineru", **body) -> dict:
    return {"subject": "s", "representation": index, **body}


def _model_folder(home: Path) -> Path:
    folder = home / "models/mineru" / default_store(home).specs["mineru"].folder
    folder.mkdir(parents=True)
    return folder


async def test_a_job_is_refused_with_the_first_cause(tmp_path, monkeypatch):
    def no_version(name):
        raise AssertionError("a job asked for the version")

    monkeypatch.setattr(mineru, "metadata", SimpleNamespace(version=no_version))
    monkeypatch.setattr(engines.sys, "platform", "linux")
    async with _rag(tmp_path, all_presets=True) as client:

        async def refused(cause):
            reply = await client.post("/indexed", json=_named())
            assert (reply.status_code, reply.json()["detail"]) == (409, cause)
            assert (await client.post("/indexed", json=_named("default"))).status_code == 200

        monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: False)
        monkeypatch.setattr(engines, "find_spec", lambda name: None)
        await refused(NO_GPU)
        monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: True)
        await refused(NO_EXTRA)
        monkeypatch.setattr(engines, "find_spec", lambda name: object())
        await refused("MinerU's model isn't installed — run `groundly models install mineru`")


async def test_installing_mineru_is_refused_where_it_cannot_run(tmp_path, monkeypatch):
    stub = Path(__file__).parent / "stub_fetcher.py"
    monkeypatch.setenv("GROUNDLY_RAG_FETCHER", str(stub))
    monkeypatch.setattr(engines.sys, "platform", "linux")
    async with _rag(tmp_path) as client:

        async def refused(cause):
            asked = {"purpose": "model", "model": "mineru"}
            reply = await client.post("/models/install", json=asked)
            assert (reply.status_code, reply.json()["detail"]) == (409, cause)

        monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: False)
        monkeypatch.setattr(engines, "find_spec", lambda name: None)
        await refused(NO_GPU)
        monkeypatch.setattr(engines, "has_nvidia_gpu", lambda: True)
        await refused(NO_EXTRA)
    assert not (tmp_path / "models").exists()


def test_an_engines_model_is_named_like_the_engine():
    """`models install` takes the one name for both."""
    assert all(e.model in (None, name) and e.name == name for name, e in ENGINES.items())


async def test_minerus_preset_is_offered(tmp_path, monkeypatch):
    engine = replace(ENGINES["mineru"], cannot_run=lambda: None)
    monkeypatch.setitem(ENGINES, "mineru", engine)
    [preset] = [p for p in PRESETS if p.name == "mineru"]
    [default] = [p for p in PRESETS if p.name == "default"]
    assert (preset.title, preset.offered, preset.built_with.engine) == ("MinerU", True, "mineru")
    assert preset.built_with.settings == default.built_with.settings
    assert (preset.built_with.chunker, preset.built_with.version) == ("structural", 1)
    async with _rag(tmp_path) as client:
        reply = await client.post("/indexed", json=_named())
    assert (reply.status_code, reply.json()["detail"]) == (
        409,
        "MinerU's model isn't installed — run `groundly models install mineru`",
    )


@pytest.fixture
def usable(monkeypatch):
    """MinerU as if this computer could run it."""
    engine = replace(ENGINES["mineru"], cannot_run=lambda: None, version=lambda: "test")
    monkeypatch.setitem(ENGINES, "mineru", engine)


def _child(home: Path, behavior: str) -> httpx.AsyncClient:
    """RAG whose extraction child reads with the fake."""
    argv = [sys.executable, str(WORKER), behavior]
    return _rag(home, extractor_argv=argv, all_presets=True)


def _course(folder: Path, size: int = 100) -> dict:
    path = write_pdf(folder / "course.pdf", [MARK] * 3, (size, size))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"source": "lec", "path": str(path), "relative_path": path.name, "sha256": sha}


async def _index(client, file: dict, operation: str = "op-00001") -> dict:
    reply = await client.post("/index", json=_named(operation=operation, files=[file]))
    assert reply.status_code == 200, reply.text
    outcome, done = [json.loads(line) for line in reply.text.splitlines()]
    assert done == {"done": True, "cancelled": False}
    return outcome


async def _hits(client) -> list[dict]:
    reply = await client.post("/search", json=_named(query="mineru"))
    assert reply.status_code == 200, reply.text
    return reply.json()["hits"]


@pytest.mark.parametrize("behavior", ["limit-2", "silent-2", "error-2"])
async def test_a_page_that_isnt_finished_keeps_its_file_out(tmp_path, usable, behavior):
    home = tmp_path / "home"
    _model_folder(home)
    async with _child(home, behavior) as client:
        outcome = await _index(client, _course(tmp_path))
        assert outcome["status"] == "failed", outcome
        assert outcome["error"].startswith("page 2: MinerU "), outcome
        assert await _hits(client) == []
    cache = home / "subjects/s/extraction-cache"
    assert not [p for p in cache.rglob("*") if p.is_file() and p.suffix != ".lock"]


async def test_an_empty_page_keeps_the_numbers_after_it(tmp_path, usable):
    home = tmp_path / "home"
    _model_folder(home)
    async with _child(home, "empty-2") as client:
        outcome = await _index(client, _course(tmp_path))
        assert (outcome["status"], outcome["pages"]) == ("indexed", 3), outcome
        found = {(h["page"], h["text"]) for h in await _hits(client)}
    assert found == {(1, "mineru alpha"), (3, "mineru charlie")}


async def test_the_earlier_passages_stay_when_the_gpu_fails(tmp_path, usable):
    home = tmp_path / "home"
    _model_folder(home)
    async with _child(home, "ok") as client:
        assert (await _index(client, _course(tmp_path)))["status"] == "indexed"
        before = sorted(h["text"] for h in await _hits(client))
    assert before
    async with _child(home, "gpu-2") as client:
        outcome = await _index(client, _course(tmp_path, 101), "op-00002")
        assert (outcome["status"], outcome["error"]) == (
            "failed",
            "the GPU failed while MinerU read page 2",
        )
        assert sorted(h["text"] for h in await _hits(client)) == before


async def test_nothing_but_a_job_needs_mineru(tmp_path, usable, monkeypatch):
    home = tmp_path / "home"
    model = _model_folder(home)
    file = _course(tmp_path)
    async with _child(home, "ok") as client:
        assert (await _index(client, file))["status"] == "indexed"
    model.rmdir()
    engine = replace(ENGINES["mineru"], cannot_run=lambda: "not on this computer")
    monkeypatch.setitem(ENGINES, "mineru", engine)
    folder = home / "transfers/export-1"
    folder.mkdir(parents=True)
    at_file = {"source": "lec", "relative_path": "course.pdf"}
    async with _rag(home, all_presets=True) as client:
        hits = await _hits(client)
        calls = {
            "/page": _named(**at_file),
            "/passages": _named(handles=[hits[0]["handle"]]),
            "/transfer/export": _named(
                folder=str(folder), files=[{**at_file, "sha256": file["sha256"]}]
            ),
        }
        for route, body in calls.items():
            reply = await client.post(route, json=body)
            assert reply.status_code == 200, (route, reply.text)
        reply = await client.post("/indexed", json=_named())
    assert (reply.status_code, reply.json()["detail"]) == (409, "not on this computer")


@pytest.mark.slow
@APPLE_SILICON
@EXTRA
def test_the_library_is_used_as_it_is(tmp_path):
    """The real library with a stub for its model, against the cases the fake is held to."""
    run = subprocess.run(
        [sys.executable, "-P", str(WORKER), "contract", str(tmp_path)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "secret" not in run.stderr


@pytest.mark.slow
@pytest.mark.models
@EXTRA
async def test_mineru_reads_a_generated_file(cached_mineru, docling_models, tmp_path, monkeypatch):
    """The real model, through RAG and its extraction child, with no way out to the network."""
    await reads_a_generated_file("mineru", cached_mineru, docling_models, tmp_path, monkeypatch)
