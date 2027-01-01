import errno
import hashlib
import json
import sqlite3
import threading
import tracemalloc
from pathlib import Path

import httpx
import numpy as np
import pytest
from groundly_contracts.rag import RagTransferBuildRequest, RagTransferExportRequest
from groundly_rag import transfer
from groundly_rag.app import create_app
from groundly_rag.channels import Bm25Channel, DenseChannel, EncodedQuery, SparseChannel
from groundly_rag.chunking import Passage, SourceSpan
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.index_store import IndexStore
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_rag.presets import PRESETS
from groundly_rag.spool import stage_vectors
from pydantic import ValidationError

A, B = "a" * 64, "b" * 64
DEFAULT = "representations/default/index.db"
DEFAULT_PRESET = PRESETS[0]


class _Words:
    """One passage per line of a block, with the span it came from."""

    def chunks(self, page):
        [block] = page.blocks
        start = 0
        for line in block.text.split("\n"):
            yield Passage(
                text=line,
                ranking_text=f"Unit 1\n{line}",
                page=page.physical_page,
                heading_path=("Unit 1", "Processes"),
                source_spans=(SourceSpan(block.order, start, start + len(line), block.locator),),
                token_count=len(line.split()),
            )
            start += len(line) + 1


class _Fails:
    loaded = False

    def __getattr__(self, name):
        raise AssertionError("a transfer loaded a model")


CORPUS = {
    "a.pdf": [
        "round robin gives each process a fixed time quantum",
        "a deadlock needs mutual exclusion and circular wait",
        "același proces așteaptă în coada de planificare",
    ],
    "b/two.pdf": [
        "a page fault loads the page that is not resident",
        "the translation lookaside buffer caches page table entries",
        "round robin gives each process a fixed time quantum",
    ],
    "empty.pdf": [],
}
QUERIES = [
    "round robin time quantum",
    "deadlock circular wait",
    "page fault resident",
    "translation lookaside buffer",
    "coada de planificare",
]


def _files(names=CORPUS, sha=A):
    return [{"source": "lec", "relative_path": name, "sha256": sha} for name in names]


def _index(home: Path, subject="apd", corpus=CORPUS) -> Path:
    path = home / "subjects" / subject / DEFAULT
    store = IndexStore(path)
    for number, (name, lines) in enumerate(corpus.items()):
        pages = []
        if lines:
            locator = Locator(page=number + 1)
            block = Block(
                order=0, kind="paragraph", text="\n".join(lines), locator=locator, heading_path=()
            )
            pages = [Page(ordinal=number, physical_page=number + 1, blocks=(block,))]
        spool = home / f"spool-{number}.db"
        stage_vectors(pages, _Words(), HashEmbedder(), spool)
        store.replace_staged(
            transfer.RagFile(source="lec", path=name, relative_path=name, sha256=A), spool
        )
        spool.unlink()
    store.close()
    return path


def _transfers(home: Path, name: str) -> Path:
    folder = home / "transfers" / name
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def home(tmp_path) -> Path:
    return tmp_path / "home"


def _client(home: Path) -> httpx.AsyncClient:
    app = create_app(token="t", home=home, embedder=_Fails(), reranker=_Fails())
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


def _export_body(folder, files=None, subject="apd"):
    return {
        "subject": subject,
        "representation": "default",
        "folder": str(folder),
        "files": _files() if files is None else files,
    }


def _build_body(staged, folder, files=None, **over):
    return {
        "operation": "op-00001",
        "home": str(staged),
        "subject": "apd2",
        "representation": "default",
        "folder": str(folder),
        "files": _files() if files is None else files,
        "model": EMBEDDING_MODEL,
        "revision": HF_REVISION,
        "dimensions": EMBEDDING_DIM,
        "kind": "classic-rag",
    } | over


async def _export(home, name="export-1", **kwargs) -> Path:
    folder = _transfers(home, name)
    async with _client(home) as c:
        reply = await c.post("/transfer/export", json=_export_body(folder, **kwargs))
    assert reply.status_code == 200, reply.text
    return folder


def _rows(path: Path):
    store = IndexStore(path, read_only=True)
    try:
        query = "SELECT handle FROM chunks ORDER BY id"
        handles = [h for (h,) in store.conn.execute(query)]
        counts = [
            store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("chunks", "vectors", "sparse_terms", "files")
        ]
        vectors = [
            blob
            for (blob,) in store.conn.execute(
                "SELECT v.embedding FROM chunks c JOIN vectors v ON v.chunk_id = c.id ORDER BY c.id"
            )
        ]
        spans = store.conn.execute(
            "SELECT page, heading_path, text, ranking_text, source_spans, token_count "
            "FROM chunks ORDER BY id"
        ).fetchall()
        top = []
        for text in QUERIES:
            [(dense, sparse)] = HashEmbedder().encode([text])
            query = EncodedQuery(text=text, dense=dense, sparse=sparse)
            for channel in (DenseChannel(), SparseChannel(), Bm25Channel()):
                ids = [cid for cid, _ in channel.search(store.conn, query, 10)]
                top.append([store.chunks(ids)[i][2].handle for i in ids])
        return handles, counts, vectors, spans, top
    finally:
        store.close()


def _digest(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


async def test_an_exported_index_builds_back_identical(home):
    original = _index(home)
    folder = _transfers(home, "export-1")
    staged = _transfers(home, "import-1")
    async with _client(home) as c:
        exported = (await c.post("/transfer/export", json=_export_body(folder))).json()
        built = (await c.post("/transfer/build", json=_build_body(staged, folder))).json()
    assert exported == {
        "passages": 6,
        "cancelled": False,
        "stale": [],
        "model": EMBEDDING_MODEL,
        "revision": HF_REVISION,
        "dimensions": EMBEDDING_DIM,
        "representation": "default",
        "kind": "classic-rag",
    }
    assert built == {
        "title": "Standard",
        "cancelled": False,
        "files": [
            {"source": "lec", "relative_path": name, "chunks": len(lines)}
            for name, lines in CORPUS.items()
        ],
    }
    before, after = _rows(original), _rows(staged / "subjects/apd2" / DEFAULT)
    assert after == before
    assert any(before[4])


async def test_two_exports_of_an_unchanged_index_are_byte_identical(home):
    _index(home)
    first = _digest(await _export(home, "export-1"))
    assert first == _digest(await _export(home, "export-2"))
    assert set(first) == {"index/passages.jsonl", "index/vectors.f32"}


async def test_an_export_leaves_index_db_unchanged(home):
    path = _index(home)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    await _export(home)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize(
    ("limit", "value", "cause"),
    [
        ("MAX_PASSAGES", 5, "more than 5 passages"),
        ("MAX_TEXT_CHARS", 10, "a passage too long"),
        ("MAX_LINE_BYTES", 100, "a passage too long"),
        ("MAX_HEADING_PATH", 5, "a heading too long"),
    ],
)
async def test_an_export_a_build_would_refuse_is_refused(home, monkeypatch, limit, value, cause):
    _index(home)
    monkeypatch.setattr(transfer, limit, value)
    folder = _transfers(home, "export-1")
    async with _client(home) as c:
        reply = await c.post("/transfer/export", json=_export_body(folder))
    assert reply.status_code == 409 and cause in reply.json()["detail"]


async def test_only_the_listed_files_are_exported(home):
    _index(home)
    folder = await _export(home, files=_files(["a.pdf"]))
    lines = (folder / "index/passages.jsonl").read_text().splitlines()
    assert [json.loads(line)["relative_path"] for line in lines] == ["a.pdf"] * 3
    assert (folder / "index/vectors.f32").stat().st_size == 3 * 1024 * 4


async def test_a_listed_file_the_index_holds_at_another_revision_is_reported_stale(home):
    _index(home)
    folder = _transfers(home, "export-1")
    stale = _files(["b/two.pdf"], sha=B) + _files(["gone.pdf"])
    async with _client(home) as c:
        reply = await c.post(
            "/transfer/export", json=_export_body(folder, files=_files(["a.pdf"]) + stale)
        )
    assert (reply.json()["passages"], reply.json()["stale"]) == (0, stale)
    assert list(folder.iterdir()) == []


async def test_the_built_index_is_at_the_staged_home(home):
    _index(home)
    folder, staged = await _export(home), _transfers(home, "import-1")
    (staged / "subjects/apd2").mkdir(parents=True)  # Core has written the manifest there already
    async with _client(home) as c:
        assert (
            await c.post("/transfer/build", json=_build_body(staged, folder))
        ).status_code == 200
    index = staged / "subjects/apd2/representations/default/index.db"
    IndexStore(index, read_only=True).close()
    assert not (home / "subjects/apd2").exists()
    assert not list((home / "staging").glob("op-*"))


async def test_a_build_into_a_home_that_is_gone_is_refused_and_creates_nothing(home):
    _index(home)
    folder, staged = await _export(home), _transfers(home, "import-1")
    staged.rmdir()
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder))
    assert reply.status_code == 409
    assert not staged.exists()


@pytest.mark.parametrize(
    ("over", "message"),
    [
        (
            {"revision": "0" * 40},
            f"built with bge-m3 at revision {'0' * 40}; this Groundly uses revision {HF_REVISION}",
        ),
        ({"model": "BAAI/other"}, f"built with BAAI/other; this Groundly uses {EMBEDDING_MODEL}"),
        ({"dimensions": 768}, "built with 768-value vectors; this Groundly uses 1024"),
        ({"kind": "graph"}, "built as a graph index; this Groundly builds only classic-rag"),
    ],
)
async def test_another_pin_is_refused_by_name(home, over, message):
    _index(home)
    folder, staged = await _export(home), _transfers(home, "import-1")
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder, **over))
    assert (reply.status_code, reply.json()["detail"]) == (409, message)
    assert list(staged.iterdir()) == []


# -- faults in the data --------------------------------------------------------------------

VECTOR = np.ones(EMBEDDING_DIM, "<f4").tobytes()
TWO = _files(["a.pdf", "b.pdf"])


def _line(**over) -> dict:
    return {
        "source": "lec",
        "relative_path": "a.pdf",
        "sha256": A,
        "position": 0,
        "page": 1,
        "heading_path": None,
        "text": "words",
        "ranking_text": "words",
        "source_spans": [],
        "token_count": 1,
        "sparse": [[1, 0.5]],
    } | over


def _data(folder: Path, lines, vectors: bytes | None = None) -> Path:
    (folder / "index").mkdir()
    raw = [line if isinstance(line, bytes) else json.dumps(line).encode() for line in lines]
    (folder / "index/passages.jsonl").write_bytes(b"".join(line + b"\n" for line in raw))
    (folder / "index/vectors.f32").write_bytes(VECTOR * len(raw) if vectors is None else vectors)
    return folder


def _vector(value: float) -> bytes:
    row = np.ones(EMBEDDING_DIM, "<f4")
    row[7] = value
    return row.tobytes()


def _span(**over) -> dict:
    locator = {"page": 1, "char_start": None, "char_end": None}
    return {"block_order": 0, "start": 0, "end": 1, "locator": locator} | over


MARKER = "Zq-course-secret"

FAULTS = {
    "not an object": ([b"[1]"], None, "passage 1"),
    "not JSON": ([f"{MARKER}".encode()], None, "passage 1"),
    "blank": ([b""], None, "passage 1"),
    "nested": ([b"[" * 100_000 + b"]" * 100_000], None, "passage 1"),
    "nested inside": (
        [b'{"source":' + b"[" * 100_000 + b"]" * 100_000 + b"}"],
        None,
        "passage 1",
    ),
    "wrong type": ([_line(page="1")], None, "page"),
    "boolean page": ([_line(page=True)], None, "page"),
    "unknown key": ([_line(**{MARKER: 1})], None, "passage 1"),
    "missing key": ([{k: v for k, v in _line().items() if k != "page"}], None, "page"),
    "long line": ([_line(ranking_text="x" * (4 * 1024 * 1024))], None, "longer than 4 MiB"),
    "unlisted file": ([_line(relative_path=f"{MARKER}.pdf")], None, "isn't in the bundle's file"),
    "other revision": ([_line(sha256=B)], None, "another revision"),
    "page 0": ([_line(page=0)], None, "page"),
    "page too large": ([_line(page=2**63)], None, "page"),
    "token count too large": ([_line(token_count=2**63)], None, "token_count"),
    "empty text": ([_line(text="")], None, "text"),
    "long text": ([_line(text="x" * 100_001)], None, "text"),
    "long heading": ([_line(heading_path="x" * 1001)], None, "heading_path"),
    "lone surrogate": ([_line(text="\ud800")], None, "passage 1"),
    "short vectors": ([_line()], VECTOR[:-4], "vectors"),
    "fewer vectors": ([_line(), _line(position=1)], VECTOR, "vectors"),
    "long vectors": ([_line()], VECTOR * 2, "vectors"),
    "nan vector": ([_line()], _vector(np.nan), "non-finite"),
    "inf vector": ([_line()], _vector(np.inf), "non-finite"),
    "text weight": ([_line(sparse=[[1, "0.5"]])], None, "sparse"),
    "negative weight": ([_line(sparse=[[1, -0.5]])], None, "sparse"),
    "nan weight": ([_line(sparse=[[1, float("nan")]])], None, "sparse"),
    "huge weight": ([_line(sparse=[[1, 10**400]])], None, "sparse"),
    "huge token": ([_line(sparse=[[2**63, 0.5]])], None, "sparse"),
    "token twice": ([_line(sparse=[[1, 0.5], [1, 0.7]])], None, "token twice"),
    "bad span": ([_line(source_spans=[_span(end=-1)])], None, "source_spans"),
    "empty locator": (
        [_line(source_spans=[_span(locator={"page": None, "char_start": None, "char_end": None})])],
        None,
        "locator",
    ),
    "apart": (
        [_line(), _line(relative_path="b.pdf"), _line(position=1)],
        None,
        "together",
    ),
    "out of order": ([_line(position=1), _line(position=0)], None, "out of order"),
}


@pytest.mark.parametrize("fault", FAULTS)
async def test_a_passage_fault_refuses_the_build(home, fault):
    lines, vectors, message = FAULTS[fault]
    folder = _data(_transfers(home, "export-1"), lines, vectors)
    staged = _transfers(home, "import-1")
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder, files=TWO))
    assert reply.status_code == 409, reply.text
    detail = reply.json()["detail"]
    assert message in detail
    assert MARKER not in detail
    assert not list(staged.rglob("index.db"))
    assert not (staged / "subjects/apd2/representations/default").exists()


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({f"{MARKER}-{n}": 1 for n in range(1000)}, None),
        ({"source_spans": [_span(**{MARKER: 1})] * 1000}, "source_spans"),
        ({"sparse": [[MARKER, 0.5]] * 1000}, "sparse"),
    ],
    ids=["unknown fields", "spans", "sparse"],
)
def test_a_line_of_wrong_fields_keeps_few_errors(over, field):
    """pydantic keeps each error in memory: hundreds of MB for one line."""
    raw = json.dumps(_line(**over)).encode()
    with pytest.raises(ValidationError) as refused:
        transfer._Line.model_validate_json(raw)
    errors = refused.value.errors()
    within = [e for e in errors if field is None or e["loc"][0] == field]
    assert len(within) == 1
    if field != "sparse":
        assert within[0]["type"] == "extra_forbidden"
    with pytest.raises(transfer.TransferRefused) as message:
        transfer._parse(raw, 1)
    assert MARKER not in str(message.value)
    assert "<" not in str(message.value)


@pytest.mark.parametrize(
    ("over", "cause"),
    [
        ({"text": ...}, "(text: Field required)"),
        ({"token_count": None}, "(token_count: Input should be a valid integer)"),
    ],
    ids=["missing", "wrong type"],
)
def test_an_unknown_field_does_not_hide_the_faulty_one(over, cause):
    line = {k: v for k, v in _line(**over, **{MARKER: 1}).items() if v is not ...}
    with pytest.raises(transfer.TransferRefused) as refused:
        transfer._parse(json.dumps(line).encode(), 1)
    assert str(refused.value).endswith(cause)


def test_a_sound_line_with_spans_and_sparse_terms_is_read():
    raw = json.dumps(_line(source_spans=[_span()], sparse=[[1, 0.5], [2, 1]])).encode()
    _, spans, sparse = transfer._parse(raw, 1)
    assert len(spans) == 1
    assert sparse == {1: 0.5, 2: 1.0}


@pytest.mark.parametrize("item", [["1", 0.5], [1, "0.5"], [True, 0.5], [1, 0.5, 3], {"1": 2}])
def test_a_wrong_sparse_item_is_refused(item):
    with pytest.raises(ValidationError) as refused:
        transfer._Line.model_validate_json(json.dumps(_line(sparse=[item])))
    assert refused.value.errors()[0]["loc"][0] == "sparse"


async def test_more_than_200_000_passages_are_refused(home):
    lines = [_line(position=n, text="w", ranking_text="w", sparse=[]) for n in range(200_001)]
    folder = _data(_transfers(home, "export-1"), lines, b"")
    with (folder / "index/vectors.f32").open("r+b") as fh:
        fh.truncate(200_001 * 1024 * 4)  # sparse: the zeros take no disk
    staged = _transfers(home, "import-1")
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder, files=TWO))
    assert reply.status_code == 409
    assert "more than 200000 passages" in reply.json()["detail"]
    assert not list(staged.rglob("index.db"))


async def test_a_second_build_into_the_same_home_is_refused_and_keeps_the_first(home):
    folder = _data(_transfers(home, "export-1"), [_line()])
    staged = _transfers(home, "import-1")
    body = _build_body(staged, folder, files=TWO)
    async with _client(home) as c:
        assert (await c.post("/transfer/build", json=body)).status_code == 200
        assert (await c.post("/transfer/build", json=body)).status_code == 409
    assert (staged / "subjects/apd2" / DEFAULT).is_file()


def _direct(home, files=None):
    """A build called without the app, so that a test can reach its stop flag."""
    folder, staged = _transfers(home, "export-1"), _transfers(home, "import-1")
    _data(folder, [_line(), _line(relative_path="b.pdf")])
    index = staged / "subjects/apd2" / DEFAULT
    request = RagTransferBuildRequest(**_build_body(staged, folder, files=TWO))
    return index, folder, home / "staging", request


async def test_a_cancel_stops_the_build_between_files(home, monkeypatch):
    index, folder, staging, request = _direct(home)
    stop, written = threading.Event(), []
    replace = IndexStore.replace_staged

    def replace_then_cancel(self, file, path):
        replace(self, file, path)
        written.append(file.relative_path)
        stop.set()

    monkeypatch.setattr(IndexStore, "replace_staged", replace_then_cancel)
    reply = transfer.build_index(index, folder, staging, request, stop, DEFAULT_PRESET)
    assert (reply.cancelled, reply.files, written) == (True, [], ["a.pdf"])
    assert not index.parent.exists()


@pytest.mark.parametrize(
    "fault",
    [
        OSError(errno.ENOSPC, "No space left on device"),
        sqlite3.OperationalError("database or disk is full"),
    ],
)
async def test_a_full_disk_fails_the_build_by_name(home, monkeypatch, fault):
    folder, staged = _data(_transfers(home, "export-1"), [_line()]), _transfers(home, "import-1")

    def full(rows, path):
        raise fault

    monkeypatch.setattr(transfer, "stage_rows", full)
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder, files=TWO))
    assert (reply.status_code, reply.json()["detail"]) == (409, "the disk is full")
    assert not list(staged.rglob("index.db"))


async def test_another_failure_names_its_kind_and_no_file(home, monkeypatch):
    folder, staged = _data(_transfers(home, "export-1"), [_line()]), _transfers(home, "import-1")

    def denied(rows, path):
        raise PermissionError(errno.EACCES, "Permission denied", f"/x/{MARKER}")

    monkeypatch.setattr(transfer, "stage_rows", denied)
    async with _client(home) as c:
        reply = await c.post("/transfer/build", json=_build_body(staged, folder, files=TWO))
    assert reply.status_code == 409
    assert "EACCES" in reply.json()["detail"] and MARKER not in reply.json()["detail"]


async def test_validation_holds_no_file_in_memory(home):
    lines = [_line(position=n, text="w" * 2000) for n in range(2000)]
    folder = _data(_transfers(home, "export-1"), lines)
    files = RagTransferBuildRequest(**_build_body(folder, folder, files=TWO)).files
    size = sum(p.stat().st_size for p in (folder / "index").iterdir())
    transfer.validate(folder, files)
    tracemalloc.start()
    try:
        transfer.validate(folder, files)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < size / 10


def test_a_stopped_export_ends_inside_a_query(home):
    """With no passage to write, only the query itself can notice the stop."""
    path = _index(home)
    store = IndexStore(path)
    with store.conn:
        store.conn.executemany(
            "INSERT INTO files VALUES ('lec', ?, ?)", ((f"{n}.md", A) for n in range(20_000))
        )
    stop = threading.Event()
    stop.set()
    request = RagTransferExportRequest(**_export_body(_transfers(home, "export-1"), files=[]))

    reply = transfer.export_passages(store, Path(request.folder), request, stop)

    assert (reply.cancelled, reply.passages, reply.stale) == (True, 0, [])
    # The handler is gone: the same long query now runs to its end.
    assert len(store.conn.execute("SELECT * FROM files ORDER BY sha256").fetchall()) > 20_000
    store.close()
