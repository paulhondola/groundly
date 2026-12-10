# v2 Phase 1 — End-to-End Path Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Index one fixture PDF and `search` it through the CLI, `/mcp`, the stdio relay and the page, with Core and the RAG service as separate processes and every adopted framework carrying part of that path.

**Architecture:** `groundly start` launches Core (`apps/server`: FastAPI + FastMCP hosts → Mediary → module handlers → SQLAlchemy `subject.db` and an HTTP `RagPort`). Core spawns the RAG service (`services/rag`: FastAPI, docling worker child, bge-m3 dense, `index.db` with sqlite-vec) on a loopback port with a bearer token. The CLI and the relay are HTTP clients of Core found through `~/.groundly/start.json`. OTel spans from both processes land in `~/.groundly/traces.db`.

**Tech Stack:** Python 3.11+, uv workspace, FastAPI, uvicorn, FastMCP 4.1, Mediary 0.4.0, Dishka 1.10.1, SQLAlchemy 2 (imperative mapping), httpx, Pydantic v2, OpenTelemetry API/SDK, typer, docling 2.115.0, bge-m3 (MLX / FlagEmbedding), sqlite-vec; SvelteKit + Svelte 5, Tailwind 4, shadcn-svelte, TanStack Query, openapi-fetch, Vite+ (`vp`), pnpm.

**Spec:** `docs/superpowers/specs/2026-12-09-v2-phase-1-end-to-end-path-design.md` (parent: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`). Ported v1 code is read from commit `d4cc0fb` with `git show d4cc0fb:<path>`.

## Global Constraints

- Pins: `mediary[dishka,anyio]==0.4.0`, `dishka==1.10.1`. Copy v1's exact pins for `docling==2.115.0`, `rapidocr==3.10.0`, `pypdfium2==5.14.0`, `FlagEmbedding==1.4.2`, `mlx==0.32.4` (with v1's marker), `transformers>=5`, `sqlite-vec>=0.1` from `git show d4cc0fb:pyproject.toml`. Everything else is a lower bound; `uv.lock` pins it.
- Core (`groundly_server`) never imports `torch`, `docling`, `FlagEmbedding`, `transformers`, `mlx` or `groundly_rag`. On Apple Silicon the RAG service process never imports `torch`; docling runs in the extraction child.
- Core listens on `127.0.0.1:8765` (`GROUNDLY_PORT` overrides, for tests only). Allowed Host names: `127.0.0.1`, `localhost`, `groundly.localhost`. Never bind `0.0.0.0` or `::`.
- Home is `GROUNDLY_HOME` or `~/.groundly`. Layout used here: `start.json`, `traces.db`, `logs/server.log`, `models/`, `subjects/<name>/subject.db`, `subjects/<name>/representations/default/{manifest.json,index.db}`.
- No-server message, exact: `Groundly isn't running — run \`groundly start\``.
- Citation URI: `groundly://<subject>/<relative-path>#page=N`; the fragment is omitted when the hit has no page. Path segments are percent-encoded with `urllib.parse.quote(relative_path, safe="/")`.
- Subject names match `^[A-Za-z0-9][A-Za-z0-9_-]*$` (`re.fullmatch`), as v1.
- Every SQLite connection: `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000`. `subject.db` and `index.db` carry `PRAGMA user_version = 1`; opening a newer version is refused with `"<file> was written by a newer Groundly (schema N) — upgrade Groundly"`.
- No course text, query text or file path in any span attribute or span status. A span's error status carries only the exception class name.
- Comments and docstrings state intent and invariants; no history. Ruff line length 100.
- Windows is out of Phase 1 (CI is Linux and macOS); `start.json` keeps v1's Windows behavior.
- Commit every task on `v2-rebuild` with the attribution line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Core stops while a stdio host still holds a `groundly mcp` session → the next tool call returns the no-server message, not a transport traceback. (Task 11)
2. `groundly start` when Core already runs, or when another program holds port 8765 → one named message, no second Core, no stale `start.json`. (Task 10)
3. A folder where one file fails extraction (no text, corrupt PDF, crash) → the other files index; the failed file is reported with v1's message; no material row says `indexed` for it. (Task 9)
4. A stale `start.json` (dead pid, group-writable, a symlink, another version) → treated as not running; `start` replaces it. (Task 1)
5. `search` or `index` with a subject name like `../x` or one never indexed → a named 422 or 404, no directory created. (Task 8)

---

## File map

```text
packages/contracts/src/groundly_contracts/
  api.py          public HTTP DTOs (IndexBody, FileOutcome, IndexResult, SearchHit, SearchResult, Status)
  rag.py          Core ↔ RAG DTOs (RagFile, RagIndexRequest, RagFileOutcome, RagIndexResponse,
                  RagSearchRequest, RagHit, RagSearchResponse)
  runtime.py      home(), NOT_RUNNING, VERSION, StartInfo, start.json read/write/remove (v1 trust rules)
packages/telemetry/src/groundly_telemetry/
  __init__.py     setup_tracing(), shutdown_tracing(), inject_headers(), TracingMiddleware
  sqlite.py       SQLiteSpanExporter
services/rag/src/groundly_rag/
  pins.py         EMBEDDING_MODEL, HF_REVISION, EMBEDDING_DIM, CHUNK_MAX_TOKENS, DEFAULT_READER,
                  validate_ocr_lang, IngestionSettings, home()
  extraction/     extract.py, extract_worker.py, formats.py   (ported from v1)
  embedding/      embeddings.py, mlx_xlmr.py, convert.py      (ported from v1, dense used)
  embedder.py     Embedder protocol, BgeM3Dense, HashEmbedder (test stub)
  index_store.py  IndexStore over index.db (chunks + vec0)
  app.py          create_app(), routes /health /index /search
  __main__.py     uvicorn entry, reads GROUNDLY_RAG_PORT / GROUNDLY_RAG_TOKEN
apps/server/src/groundly_server/
  settings.py     Settings
  infra/db.py     sqlite engine factory, run_unit_of_work(), Cancelled
  infra/mediation.py  build_mediator(), TracingBehavior, IsolatedPublish
  infra/rag.py    HttpRag (implements both RAG ports)
  infra/rag_process.py  RagProcess (spawn, health wait, kill)
  modules/subjects/{__init__,domain,ports,adapters}.py
  modules/indexing/{__init__,application,ports}.py
  modules/retrieval/{__init__,domain,application,ports}.py
  hosts/{__init__,api,mcp,perimeter,web}.py
  container.py    Dishka providers (composition root)
  app.py          build_app(settings, rag_client) -> FastAPI (composition root)
  __main__.py     run Core: lifespan spawns RAG, writes start.json
  static/         committed SvelteKit build
packages/client/src/groundly_client/__init__.py   Client, GroundlyError, NotRunning
apps/cli/src/groundly_cli/app.py                  typer app: start status stop index search mcp
apps/mcp/src/groundly_mcp/{__init__,__main__}.py  build_relay(), offline stub
apps/web/                                         SvelteKit SPA
tooling/export_openapi.py                         writes apps/web/openapi.json
.github/workflows/ci.yml
```

`packages/telemetry` is a new workspace member: Core and the RAG service both export spans, and the client, CLI and relay must not pull the OTel SDK. Add it to the root `[tool.uv.workspace]`, `[tool.uv.sources]`, the import-linter root packages and the layer contract (between the service layer and `groundly_contracts`).

---

### Task 1: Contracts and runtime file

**Files:**
- Modify: `packages/contracts/pyproject.toml` (add `pydantic>=2.14`)
- Create: `packages/contracts/src/groundly_contracts/{api,rag,runtime}.py`
- Test: `tests/contracts/test_runtime.py`, `tests/contracts/test_dtos.py`

**Interfaces:**
- Produces (`runtime.py`): `home() -> Path`; `NOT_RUNNING: str`; `VERSION: str` (`importlib.metadata.version("groundly-contracts")`); `@dataclass(frozen=True) StartInfo(pid: int, port: int, version: str)` with `url` property `f"http://127.0.0.1:{port}"`; `start_path() -> Path`; `write_start(port: int) -> None`; `read_start() -> StartInfo | None` (trusted, live pid, `version == VERSION`); `remove_start() -> None` (only if it names this pid). Port v1's `groundly/core/startfile.py` rules unchanged, adding the version check to `read_start`.
- Produces (`api.py`, Pydantic, `model_config = ConfigDict(extra="forbid")`):
  `IndexBody(path: str)`; `FileOutcome(relative_path: str, status: Literal["indexed","failed","skipped"], pages: int | None, chunks: int, error: str | None)`; `IndexResult(subject: str, files: list[FileOutcome])`; `SearchHit(uri: str, relative_path: str, page: int | None, heading_path: str | None, text: str, score: float)`; `SearchResult(subject: str, query: str, hits: list[SearchHit])`; `Status(version: str, rag: Literal["ready","down"])`.
- Produces (`rag.py`): `RagFile(path: str, relative_path: str)`; `RagIndexRequest(subject: str, representation: str = "default", files: list[RagFile])`; `RagFileOutcome(relative_path, status, pages, chunks, error)` (same fields as `FileOutcome`); `RagIndexResponse(files: list[RagFileOutcome])`; `RagSearchRequest(subject: str, representation: str = "default", query: str, k: int = Field(8, ge=1, le=50))`; `RagHit(relative_path: str, page: int | None, heading_path: str | None, text: str, score: float)`; `RagSearchResponse(hits: list[RagHit])`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/contracts/test_runtime.py
import json, os
import pytest
from groundly_contracts import runtime

@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    return tmp_path

def test_written_file_is_read_back_for_this_live_process():
    runtime.write_start(8765)
    info = runtime.read_start()
    assert info == runtime.StartInfo(os.getpid(), 8765, runtime.VERSION)
    assert info.url == "http://127.0.0.1:8765"
    assert oct(runtime.start_path().stat().st_mode & 0o777) == "0o600"

@pytest.mark.parametrize("mutate", ["dead_pid", "group_writable", "symlink", "other_version", "oversize"])
def test_untrusted_or_stale_file_reads_as_not_running(home, mutate):
    runtime.write_start(8765)
    p = runtime.start_path()
    data = json.loads(p.read_text())
    if mutate == "dead_pid":
        data["pid"] = 2**31 - 2
        p.write_text(json.dumps(data))
    elif mutate == "group_writable":
        p.chmod(0o620)
    elif mutate == "symlink":
        real = home / "real.json"; p.rename(real); p.symlink_to(real)
    elif mutate == "other_version":
        data["version"] = "0.0.1"; p.write_text(json.dumps(data))
    elif mutate == "oversize":
        p.write_text(json.dumps(data) + " " * 5000)
    assert runtime.read_start() is None

def test_remove_leaves_a_file_another_process_wrote():
    runtime.write_start(8765)
    p = runtime.start_path(); data = json.loads(p.read_text()); data["pid"] = 1
    p.write_text(json.dumps(data))
    runtime.remove_start()
    assert p.exists()

def test_not_running_message_is_exact():
    assert runtime.NOT_RUNNING == "Groundly isn't running — run `groundly start`"
```

```python
# tests/contracts/test_dtos.py
import pytest
from pydantic import ValidationError
from groundly_contracts.rag import RagSearchRequest, RagHit

def test_rag_dtos_refuse_unknown_fields_and_out_of_range_k():
    with pytest.raises(ValidationError):
        RagHit(relative_path="a.pdf", page=1, heading_path=None, text="t", score=1.0, extra=1)
    with pytest.raises(ValidationError):
        RagSearchRequest(subject="s", query="q", k=0)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/contracts -q`
Expected: FAIL with `ImportError` / `ModuleNotFoundError` for `groundly_contracts.runtime`.

- [ ] **Step 3: Implement `api.py`, `rag.py`, `runtime.py`** with the interfaces above; add `pydantic>=2.14` to contracts and run `uv lock`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/contracts -q`
Expected: PASS (9 tests).

- [ ] **Step 5: Commit**

```bash
git add packages/contracts tests/contracts uv.lock
git commit -m "feat(contracts): add public and RAG DTOs and the trusted start.json"
```

---

### Task 2: Telemetry package

**Files:**
- Create: `packages/telemetry/pyproject.toml` (`groundly-telemetry`, deps `opentelemetry-api>=1.45,<2`, `opentelemetry-sdk>=1.45,<2`, `groundly-contracts`), `packages/telemetry/src/groundly_telemetry/{__init__,sqlite,py.typed}`
- Modify: root `pyproject.toml` (workspace member, source, import-linter root package and layer), `tests/architecture/test_workspace.py` (add `"telemetry"`)
- Test: `tests/telemetry/test_tracing.py`

**Interfaces:**
- Produces: `setup_tracing(service: str, db_path: Path) -> TracerProvider` (sets the global provider with a `BatchSpanProcessor(SQLiteSpanExporter(db_path))` and `Resource({"service.name": service})`); `shutdown_tracing() -> None` (flush + shutdown the global provider); `inject_headers(headers: dict[str, str]) -> dict[str, str]` (W3C `traceparent` from the current context); `TracingMiddleware(app)` — pure ASGI middleware that extracts `traceparent`, opens a `SERVER` span named `"{method} {route}"` where `route` is the matched route template (`scope["route"].path` after the call, falling back to `"unmatched"`), and records only `http.request.method` and `http.response.status_code`.
- `SQLiteSpanExporter(db_path)`: table `spans(trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, service TEXT, kind TEXT, start_ns INTEGER, end_ns INTEGER, status TEXT, attributes TEXT)`, WAL + `busy_timeout=5000`, one connection per export call, ids as 32/16-char hex.

- [ ] **Step 1: Write the failing tests**

```python
# tests/telemetry/test_tracing.py
import sqlite3
import httpx
from fastapi import FastAPI
from opentelemetry import trace
from groundly_telemetry import TracingMiddleware, inject_headers, setup_tracing, shutdown_tracing

def _rows(db):
    with sqlite3.connect(db) as c:
        return c.execute("select trace_id, parent_id, name, service, attributes from spans").fetchall()

async def test_spans_from_two_services_share_one_trace(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    inner = FastAPI()
    @inner.post("/search")
    async def search() -> dict: return {}
    inner.add_middleware(TracingMiddleware)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(inner), base_url="http://rag") as c:
        with trace.get_tracer("t").start_as_current_span("Search"):
            await c.post("/search", headers=inject_headers({}))
    shutdown_tracing()
    rows = _rows(db)
    assert {r[2] for r in rows} == {"Search", "POST /search"}
    assert len({r[0] for r in rows}) == 1

async def test_query_string_and_path_never_reach_a_span(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    app = FastAPI()
    @app.get("/api/subjects/{subject}/search")
    async def s(subject: str, q: str) -> dict: return {}
    app.add_middleware(TracingMiddleware)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://x") as c:
        await c.get("/api/subjects/demo/search", params={"q": "circular wait secret"})
    shutdown_tracing()
    dump = repr(_rows(db))
    assert "GET /api/subjects/{subject}/search" in dump
    assert "circular wait" not in dump and "demo" not in dump
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/telemetry -q`
Expected: FAIL with `ModuleNotFoundError: groundly_telemetry`.

- [ ] **Step 3: Implement the package** with the interfaces above. `shutdown_tracing` must leave the process able to call `setup_tracing` again (tests do), so keep a module-level provider and set it with `trace.set_tracer_provider` only once, swapping its processor on later calls; `SQLiteSpanExporter.export` creates the table on first use.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/telemetry tests/architecture -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add packages/telemetry pyproject.toml uv.lock tests/telemetry tests/architecture/test_workspace.py
git commit -m "feat(telemetry): add the SQLite span exporter and privacy-safe ASGI tracing"
```

---

### Task 3: RAG extraction ported from v1

**Files:**
- Modify: `services/rag/pyproject.toml` (deps from Global Constraints plus `numpy`, `fastapi>=0.165`, `uvicorn>=0.54`, `sqlite-vec>=0.1`, `groundly-telemetry`)
- Create: `services/rag/src/groundly_rag/pins.py`, `services/rag/src/groundly_rag/extraction/{__init__,extract,extract_worker,formats}.py`
- Test: `tests/rag/stub_worker.py`, `tests/rag/test_extract_session.py`

**Interfaces:**
- `pins.py`: copy `DEFAULT_READER`, `EMBEDDING_MODEL`, `HF_REVISION`, `EMBEDDING_DIM`, `CHUNK_MAX_TOKENS`, `validate_ocr_lang` from `d4cc0fb:groundly/core/manifest.py`; `IngestionSettings` from `d4cc0fb:groundly/core/config.py` as a frozen dataclass with the same four fields and defaults; `home() -> Path` re-exported from `groundly_contracts.runtime`.
- `extraction/`: `git show d4cc0fb:groundly/ingestion/{extract,extract_worker,formats}.py`, with imports rewritten to `groundly_rag.pins` / `groundly_rag.extraction.*` and the worker argv default `[sys.executable, "-m", "groundly_rag.extraction.extract_worker", "--serve"]`. Remove `SubprocessExtractor.preview` and the parent-side preview types and helpers (`Preview`, `PreviewPage`, `_validate_preview_pages`, `_parse_preview_output`); leave the worker unchanged apart from imports.
- Produces: `SubprocessExtractor(settings: IngestionSettings | None = None, argv: list[str] | None = None, *, reader: str = DEFAULT_READER)` with `extract(path: Path, ocr_lang: str | None = None) -> Extraction`, `close()`, context manager; `Extraction(pages: int | None, chunks: list[ChunkData])`; `ChunkData(text, heading_path, page, token_count)`; `ExtractionFailure`, `ModelUnavailable`.

- [ ] **Step 1: Port the tests first.** Copy `d4cc0fb:tests/ingestion/stub_worker.py` to `tests/rag/stub_worker.py` unchanged and `d4cc0fb:tests/ingestion/test_extract_session.py` to `tests/rag/test_extract_session.py`, rewriting its imports to `groundly_rag.pins` and `groundly_rag.extraction.extract` and dropping tests of `preview`. It must keep these three tests with v1's exact messages:
  `test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next`,
  `test_a_timeout_names_the_limit_and_the_next_file_still_indexes`,
  `test_a_stalled_page_names_the_per_page_limit_and_the_next_file_indexes`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/rag/test_extract_session.py -q`
Expected: FAIL with `ModuleNotFoundError: groundly_rag.extraction`.

- [ ] **Step 3: Port the three modules and `pins.py`** as described.

- [ ] **Step 4: Run to verify they pass, then check a real extraction of the fixture**

Run: `uv run --locked pytest tests/rag/test_extract_session.py -q`
Expected: PASS.

Run: `uv run --locked python -c "from pathlib import Path; from groundly_rag.extraction.extract import SubprocessExtractor as S; e=S(); x=e.extract(Path('tests/fixtures/corpus/Lectures/01-processes.pdf')); print(x.pages, sorted({c.page for c in x.chunks})); e.close()"`
Expected: `3 [1, 2, 3]`.

- [ ] **Step 5: Commit**

```bash
git add services/rag tests/rag uv.lock
git commit -m "feat(rag): port v1's isolated docling extraction worker"
```

---

### Task 4: RAG embedder and index store

**Files:**
- Create: `services/rag/src/groundly_rag/embedding/{__init__,embeddings,mlx_xlmr,convert}.py` (ported), `services/rag/src/groundly_rag/embedder.py`, `services/rag/src/groundly_rag/index_store.py`
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_embedder.py`

**Interfaces:**
- `embedding/`: `git show d4cc0fb:groundly/llm/{embeddings,mlx_xlmr,convert}.py` with imports rewritten; `convert.converted_dir` uses `pins.home() / "models"`; remove the reranker functions (`reranker_converted_dir`, `ensure_reranker_converted`, `main_reranker` and the `--reranker` branch) — the reranker arrives in Phase 3.
- `embedder.py`: `class Embedder(Protocol): def encode_dense(self, texts: list[str]) -> list[list[float]]`; `class BgeM3Dense` wrapping `embedding.embeddings.shared_embedder()` and returning only the dense rows (loaded lazily on the first call, never at import); `class HashEmbedder` — deterministic test stub: lowercase word tokens hashed with `hashlib.blake2b(digest_size=4)` into `EMBEDDING_DIM` buckets, L2-normalized (empty text → a unit vector on bucket 0).
- `index_store.py`: `IndexStore(path: Path)` opening `index.db` (WAL, busy_timeout, `user_version` 1, `sqlite_vec.load`), tables `chunks(id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, page INTEGER, heading_path TEXT, text TEXT NOT NULL, token_count INTEGER NOT NULL)` with an index on `relative_path`, and `vec0(chunk_id INTEGER PRIMARY KEY, embedding float[1024] distance_metric=cosine)`. Methods: `replace_file(relative_path: str, chunks: list[ChunkData], vectors: list[list[float]]) -> None` (one transaction: delete that path's chunks and vectors, insert the new ones); `search(vector: list[float], k: int) -> list[RagHit]` (score = `1 - distance`, best first); `close()`. On first open it writes `manifest.json` beside `index.db`: `{"id": "default", "kind": "classic-rag", "embedding_model": EMBEDDING_MODEL, "hf_revision": HF_REVISION, "dim": EMBEDDING_DIM}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/rag/test_index_store.py
import json, sqlite3
import pytest
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore

def _chunks(*texts, page=1):
    return [ChunkData(text=t, heading_path="1 Processes", page=page, token_count=5) for t in texts]

def test_search_ranks_the_matching_chunk_first_and_reindex_replaces_rows(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    a = _chunks("round-robin gives a fixed time quantum", page=2)
    b = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("L/01.pdf", a + b, emb.encode_dense([c.text for c in a + b]))
    hits = store.search(emb.encode_dense(["circular wait"])[0], k=2)
    assert (hits[0].relative_path, hits[0].page) == ("L/01.pdf", 3)
    store.replace_file("L/01.pdf", a, emb.encode_dense([a[0].text]))
    assert len(store.search(emb.encode_dense(["x"])[0], k=10)) == 1
    store.close()

def test_index_db_is_wal_versioned_and_names_its_model(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        assert c.execute("pragma journal_mode").fetchone()[0] == "wal"
        assert c.execute("pragma user_version").fetchone()[0] == 1
    assert json.loads((tmp_path / "manifest.json").read_text())["hf_revision"]

def test_a_newer_index_db_is_refused_by_name(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        c.execute("pragma user_version = 2")
    with pytest.raises(RuntimeError, match=r"index\.db was written by a newer Groundly \(schema 2\)"):
        IndexStore(tmp_path / "index.db")
```

```python
# tests/rag/test_embedder.py
import subprocess, sys

def test_importing_the_rag_app_loads_no_model_stack():
    code = ("import sys, groundly_rag.app, groundly_rag.embedder; "
            "print(sorted(m for m in ('torch','docling','FlagEmbedding','transformers','mlx') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
```

(`test_importing_the_rag_app_loads_no_model_stack` imports `groundly_rag.app`, built in Task 5; it stays red until then and is listed in Task 5's verification.)

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/rag/test_index_store.py -q`
Expected: FAIL with `ModuleNotFoundError: groundly_rag.embedder`.

- [ ] **Step 3: Port `embedding/`, then implement `embedder.py` and `index_store.py`** with the interfaces above.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/rag/test_index_store.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add services/rag tests/rag uv.lock
git commit -m "feat(rag): add the bge-m3 dense embedder and the sqlite-vec index store"
```

---

### Task 5: RAG FastAPI app

**Files:**
- Create: `services/rag/src/groundly_rag/{app,__main__}.py`
- Test: `tests/rag/test_app.py`

**Interfaces:**
- Consumes: Task 1 `rag.py` DTOs, Task 2 `setup_tracing`/`TracingMiddleware`, Task 3 `SubprocessExtractor`, Task 4 `Embedder`, `IndexStore`.
- Produces: `create_app(*, token: str, home: Path, embedder: Embedder | None = None, extractor_argv: list[str] | None = None) -> FastAPI` (defaults: `BgeM3Dense()`, v1 worker argv).
  - Every route requires `Authorization: Bearer <token>` (`hmac.compare_digest`), else `401 {"detail": "missing or wrong RAG token"}`.
  - `TracingMiddleware` wraps the app, so Core's `traceparent` joins RAG spans to Core's trace.
  - `GET /health` → `{"status": "ok"}`.
  - `POST /index` (`RagIndexRequest` → `RagIndexResponse`): one `SubprocessExtractor` per call (closed in `finally`); per file: suffix check through `extraction.formats` (skipped files get `status="skipped"` and the v1 reason), extract, embed, `IndexStore.replace_file`; an `ExtractionFailure` makes that file `failed` with its message and the next file continues. The blocking work runs in `run_in_threadpool`.
  - `POST /search` (`RagSearchRequest` → `RagSearchResponse`): embeds the query and searches; a missing `index.db` → `404 {"detail": "subject <name> has no index"}`.
  - Paths: `home / "subjects" / subject / "representations" / representation / "index.db"`.
- `__main__.py`: reads `GROUNDLY_RAG_PORT`, `GROUNDLY_RAG_TOKEN`, `GROUNDLY_HOME`; calls `setup_tracing("groundly-rag", home / "traces.db")`; runs uvicorn on `127.0.0.1:<port>` with `log_level="warning"`; `shutdown_tracing()` on exit.

- [ ] **Step 1: Write the failing tests**

```python
# tests/rag/test_app.py
import sys
from pathlib import Path
import httpx, pytest
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"
STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]

@pytest.fixture
def rag(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag",
                             headers={"Authorization": "Bearer t"})

async def test_every_route_needs_the_token(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag") as c:
        for method, path in [("GET", "/health"), ("POST", "/index"), ("POST", "/search")]:
            r = await c.request(method, path, headers={"Authorization": "Bearer wrong"})
            assert r.status_code == 401, path

async def test_index_then_search_returns_the_cited_page(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    r = await rag.post("/index", json={"subject": "demo", "files": [
        {"path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}]})
    assert r.json()["files"][0] | {"error": None} == {"relative_path": "Lectures/01-processes.pdf",
        "status": "indexed", "pages": 3, "chunks": r.json()["files"][0]["chunks"], "error": None}
    hits = (await rag.post("/search", json={"subject": "demo", "query": "circular wait deadlock conditions"})).json()["hits"]
    assert (hits[0]["relative_path"], hits[0]["page"]) == ("Lectures/01-processes.pdf", 3)

async def test_a_failed_file_does_not_stop_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x"); (tmp_path / "ok.txt").write_text("x")
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag",
                                 headers={"Authorization": "Bearer t"}) as c:
        files = [{"path": str(tmp_path / n), "relative_path": n} for n in ("crash.pdf", "ok.txt")]
        out = (await c.post("/index", json={"subject": "s", "files": files})).json()["files"]
    assert out[0]["status"] == "failed" and out[0]["error"].startswith("parser failed:")
    assert out[1]["status"] == "indexed"

async def test_search_of_an_unindexed_subject_is_a_named_404(rag):
    r = await rag.post("/search", json={"subject": "nope", "query": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/rag/test_app.py -q`
Expected: FAIL with `ModuleNotFoundError: groundly_rag.app`.

- [ ] **Step 3: Implement `app.py` and `__main__.py`** with the interfaces above.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/rag -q`
Expected: PASS, including `test_importing_the_rag_app_loads_no_model_stack` from Task 4.

- [ ] **Step 5: Commit**

```bash
git add services/rag tests/rag
git commit -m "feat(rag): serve index, search and health behind a bearer token"
```

---

### Task 6: Core foundations — settings, database, mediator

**Files:**
- Modify: `apps/server/pyproject.toml` (deps: `fastapi>=0.165`, `uvicorn>=0.54`, `fastmcp>=4.1.6,<5`, `mediary[dishka,anyio]==0.4.0`, `dishka==1.10.1`, `sqlalchemy>=2.0.40`, `httpx>=0.28`, `groundly-telemetry`, `groundly-contracts`)
- Create: `apps/server/src/groundly_server/settings.py`, `apps/server/src/groundly_server/infra/{__init__,db,mediation}.py`
- Test: `tests/server/test_db.py`, `tests/server/test_mediation.py`

**Interfaces:**
- `Settings(home: Path, port: int = 8765)` frozen dataclass; `Settings.from_env() -> Settings` (`GROUNDLY_HOME` via `runtime.home()`, `GROUNDLY_PORT`).
- `infra/db.py`: `sqlite_engine(path: Path) -> sqlalchemy.Engine` (creates parent dirs; `connect` event sets WAL + `busy_timeout=5000`; `sqlite:///` URL; `poolclass=NullPool`); `class Cancelled(Exception)`; `async def run_unit_of_work(work: Callable[[Callable[[], None]], T]) -> T` — runs `work(check)` with `asyncio.to_thread`; if the awaiting task is cancelled it sets a `threading.Event`, so `check()` raises `Cancelled`; `work` calls `check()` immediately before `session.commit()`.
- `infra/mediation.py`: `class TracingBehavior` — `async def handle(self, message, next)` opens span `type(message).__name__` with `record_exception=False, set_status_on_exception=False`; on exception sets `Status(StatusCode.ERROR, type(exc).__name__)` and re-raises; no message fields as attributes. `class IsolatedPublish` — a `PublishStrategy` that awaits each `NotificationCall`, logs a failure as `logger.warning("notification subscriber %s failed: %s", call.handler, type(exc).__name__)` and never raises. `build_mediator(register: Callable[[Mediator], None]) -> Mediator` — `Mediator(publish_strategy=IsolatedPublish())`, `use(TracingBehavior(), order=-1000)`, then `register(mediator)`. No `scan()`: registration is explicit.

- [ ] **Step 1: Write the failing tests**

```python
# tests/server/test_db.py
import asyncio, threading
import pytest
from sqlalchemy import text
from groundly_server.infra.db import Cancelled, run_unit_of_work, sqlite_engine

def test_every_connection_is_wal_with_a_busy_timeout(tmp_path):
    with sqlite_engine(tmp_path / "x" / "s.db").connect() as c:
        assert c.execute(text("pragma journal_mode")).scalar() == "wal"
        assert c.execute(text("pragma busy_timeout")).scalar() == 5000

async def test_a_cancelled_unit_of_work_never_commits(tmp_path):
    engine = sqlite_engine(tmp_path / "s.db")
    with engine.begin() as c:
        c.execute(text("create table t (x int)"))
    reached, release = threading.Event(), threading.Event()
    def work(check):
        with engine.connect() as c:
            c.execute(text("insert into t values (1)"))
            reached.set(); release.wait(5)
            check()
            c.commit()
    task = asyncio.create_task(run_unit_of_work(work))
    await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    await asyncio.sleep(0.2)
    with engine.connect() as c:
        assert c.execute(text("select count(*) from t")).scalar() == 0
```

```python
# tests/server/test_mediation.py
import sqlite3
from dataclasses import dataclass
import pytest
from mediary import notification
from mediary.cqrs import Command, command
from groundly_server.infra.mediation import build_mediator
from groundly_telemetry import setup_tracing, shutdown_tracing

@command
@dataclass(frozen=True)
class Explode(Command[int]):
    path: str

async def explode(cmd: Explode) -> int:
    raise FileNotFoundError(f"cannot open {cmd.path}")

@notification
@dataclass(frozen=True)
class Happened:
    n: int

async def bad_subscriber(event: Happened) -> None:
    raise RuntimeError("subscriber broke")

async def test_a_failed_operation_never_puts_its_message_in_a_trace(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    m = build_mediator(lambda m: m.register(Explode, explode))
    with pytest.raises(FileNotFoundError):
        await m.send(Explode("/Users/someone/private/Secret Notes.pdf"))
    shutdown_tracing()
    rows = sqlite3.connect(db).execute("select name, status, attributes from spans").fetchall()
    assert rows and rows[0][0] == "Explode"
    assert "FileNotFoundError" in rows[0][1]
    assert "Secret Notes" not in repr(rows) and "/Users/someone" not in repr(rows)

async def test_a_raising_subscriber_never_fails_the_publisher():
    m = build_mediator(lambda m: m.register(Happened, bad_subscriber))
    await m.publish(Happened(1))
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/server -q`
Expected: FAIL with `ModuleNotFoundError: groundly_server.infra`.

- [ ] **Step 3: Implement `settings.py`, `infra/db.py`, `infra/mediation.py`** with the interfaces above.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/server -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add apps/server tests/server uv.lock
git commit -m "feat(server): add WAL engines, cancellable units of work and a private tracing pipeline"
```

---

### Task 7: Core modules — subjects, indexing, retrieval

**Files:**
- Create: `apps/server/src/groundly_server/modules/__init__.py`, `modules/subjects/{__init__,domain,ports,adapters}.py`, `modules/indexing/{__init__,application,ports}.py`, `modules/retrieval/{__init__,domain,application,ports}.py`
- Test: `tests/server/test_subjects_store.py`, `tests/server/test_handlers.py`

**Interfaces:**
- `subjects/domain.py`: `class InvalidSubjectName(ValueError)` (message `"invalid subject name <name>: use letters, digits, - and _"`); `class SubjectNotFound(LookupError)` (message `"no subject named <name> — index it first: groundly index <name> <folder>"`); `SubjectName.parse(raw: str) -> str` (Global Constraints regex); `@dataclass Material(relative_path: str, sha256: str, status: str, pages: int | None, chunks: int, error: str | None, indexed_at: str, id: int | None = None)`.
- `subjects/ports.py`: `class SubjectStore(Protocol)`: `exists(subject: str) -> bool`; `async def save_materials(subject: str, materials: list[Material]) -> None` (creates `subject.db` and the `subject(name, created_at)` row on first use; upserts by `relative_path`; one unit of work through `run_unit_of_work`).
- `subjects/adapters.py`: `class SqlSubjectStore(home: Path)` implementing it with SQLAlchemy imperative mapping (`registry().map_imperatively(Material, materials_table)`), tables `subject` and `materials(id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('indexed','failed','skipped')), pages INTEGER, chunks INTEGER NOT NULL, error TEXT, indexed_at TEXT NOT NULL)`, `user_version` 1 with the newer-version refusal. `class InMemorySubjectStore` for tests lives in `tests/server/fakes.py`, not in the package.
- `subjects/__init__.py` exports `SubjectName`, `SubjectNotFound`, `InvalidSubjectName`, `Material`, `SubjectStore`.
- `indexing/ports.py`: `class RagIndexer(Protocol): async def index(self, request: RagIndexRequest) -> RagIndexResponse`.
- `indexing/application.py`: `@command @dataclass(frozen=True) class IndexMaterials(Command[IndexResult]): subject: str; path: str`; `class IndexMaterialsHandler(store: SubjectStore, rag: RagIndexer)` — `async def handle(cmd) -> IndexResult`: parse the name; resolve `path` (a file → its name is the relative path; a folder → every regular, non-hidden file below it, sorted, relative POSIX paths, hidden directories skipped); a missing path raises `FileNotFoundError("no such file or folder: <path>")`; compute sha256 per file; call the RAG; build `Material` rows from the outcomes; `save_materials`; return `IndexResult`.
- `retrieval/domain.py`: `citation_uri(subject: str, relative_path: str, page: int | None) -> str`.
- `retrieval/ports.py`: `class RagUnavailable(RuntimeError)` (message `"the RAG service isn't answering — run \`groundly stop\`, then \`groundly start\`"`); `class RagSearcher(Protocol)`: `async def search(self, request: RagSearchRequest) -> RagSearchResponse`, `async def health(self) -> bool`.
- `retrieval/application.py`: `@query @dataclass(frozen=True) class GetStatus(Query[Status])` with `GetStatusHandler(rag: RagSearcher)` returning `Status(version=VERSION, rag="ready" if await rag.health() else "down")`; `@query @dataclass(frozen=True) class Search(Query[SearchResult]): subject: str; query: str; k: int = 8`; `class SearchHandler(store: SubjectStore, rag: RagSearcher)` — parse the name, `SubjectNotFound` if `not store.exists`, search, map each `RagHit` to `SearchHit` with `citation_uri`.
- Each module's `__init__.py` exports its messages, handlers, ports and errors (`RagUnavailable` included); nothing else.

- [ ] **Step 1: Write the failing tests**

```python
# tests/server/test_handlers.py
import pytest
from groundly_contracts.rag import RagFileOutcome, RagHit, RagIndexResponse, RagSearchResponse
from groundly_server.modules.indexing import IndexMaterials, IndexMaterialsHandler
from groundly_server.modules.retrieval import Search, SearchHandler, citation_uri
from groundly_server.modules.subjects import InvalidSubjectName, SubjectNotFound
from tests.server.fakes import InMemorySubjectStore

class FakeRag:
    def __init__(self): self.requests = []
    async def index(self, request):
        self.requests.append(request)
        return RagIndexResponse(files=[RagFileOutcome(relative_path=f.relative_path, status="indexed",
                                pages=3, chunks=4, error=None) for f in request.files])
    async def health(self): return True
    async def search(self, request):
        return RagSearchResponse(hits=[RagHit(relative_path="Lectures/01 processes.pdf", page=3,
                                 heading_path="1.2 Deadlock", text="circular wait", score=0.9)])

async def test_index_sends_sorted_relative_paths_and_skips_hidden_files(tmp_path):
    (tmp_path / "b").mkdir(); (tmp_path / "b" / "2.pdf").write_bytes(b"x")
    (tmp_path / "1.md").write_text("x"); (tmp_path / ".hidden").write_text("x")
    (tmp_path / ".git").mkdir(); (tmp_path / ".git" / "c").write_text("x")
    rag, store = FakeRag(), InMemorySubjectStore()
    result = await IndexMaterialsHandler(store, rag).handle(IndexMaterials("demo", str(tmp_path)))
    assert [f.relative_path for f in rag.requests[0].files] == ["1.md", "b/2.pdf"]
    assert [m.relative_path for m in store.materials["demo"]] == ["1.md", "b/2.pdf"]
    assert result.files[0].status == "indexed"

async def test_search_builds_the_citation_from_the_relative_path():
    store = InMemorySubjectStore(); store.materials["demo"] = []
    result = await SearchHandler(store, FakeRag()).handle(Search("demo", "deadlock"))
    assert result.hits[0].uri == "groundly://demo/Lectures/01%20processes.pdf#page=3"

def test_citation_omits_the_fragment_without_a_page():
    assert citation_uri("demo", "Labs/README.md", None) == "groundly://demo/Labs/README.md"

@pytest.mark.parametrize("name", ["../x", "a/b", "", "-x", "x\n"])
async def test_bad_subject_names_are_refused_before_any_io(name):
    with pytest.raises(InvalidSubjectName):
        await SearchHandler(InMemorySubjectStore(), FakeRag()).handle(Search(name, "q"))

async def test_search_of_an_unknown_subject_names_how_to_create_it():
    with pytest.raises(SubjectNotFound, match="index it first: groundly index demo <folder>"):
        await SearchHandler(InMemorySubjectStore(), FakeRag()).handle(Search("demo", "q"))
```

```python
# tests/server/test_subjects_store.py
import sqlite3
from groundly_server.modules.subjects import Material
from groundly_server.modules.subjects.adapters import SqlSubjectStore

def _m(path, status="indexed"):
    return Material(path, "ab" * 32, status, 1, 2, None, "2026-12-09T00:00:00Z")

async def test_materials_upsert_by_relative_path_in_a_versioned_db(tmp_path):
    store = SqlSubjectStore(tmp_path)
    assert not store.exists("demo")
    await store.save_materials("demo", [_m("a.pdf", "failed")])
    await store.save_materials("demo", [_m("a.pdf")])
    db = tmp_path / "subjects" / "demo" / "subject.db"
    with sqlite3.connect(db) as c:
        assert c.execute("select relative_path, status from materials").fetchall() == [("a.pdf", "indexed")]
        assert c.execute("pragma user_version").fetchone()[0] == 1
    assert store.exists("demo")
```

Also create `tests/server/__init__.py`, `tests/__init__.py` (empty) and `tests/server/fakes.py` with `InMemorySubjectStore` (`materials: dict[str, list[Material]]`, `exists` = key present, `save_materials` upserts by `relative_path`).

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/server/test_handlers.py tests/server/test_subjects_store.py -q`
Expected: FAIL with `ModuleNotFoundError: groundly_server.modules`.

- [ ] **Step 3: Implement the three modules** with the interfaces above.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/server -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/server tests
git commit -m "feat(server): add the subjects, indexing and retrieval modules"
```

---

### Task 8: Core hosts, composition root and the RAG adapter

**Files:**
- Create: `apps/server/src/groundly_server/infra/rag.py`, `container.py`, `app.py`, `hosts/{__init__,api,mcp,perimeter,web}.py`
- Test: `tests/contracts/test_http_rag.py`, `tests/conftest.py`, `tests/integration/test_core_paths.py`, `tests/security/test_perimeter.py`, `tests/architecture/test_core_imports.py`

**Interfaces:**
- `infra/rag.py`: `class HttpRag(client: httpx.AsyncClient)` implementing `RagIndexer` and `RagSearcher`: posts the DTO JSON with `inject_headers`, validates the reply with the contract model (Core validates everything a worker returns), maps `httpx.TransportError` to `RagUnavailable` (from `modules.retrieval`), a RAG 404 on search to `SubjectNotFound`; `index` uses `timeout=None`, `search` 60 s; `health()` is `GET /health` with a 2 s timeout, `False` on any error.
- `container.py`: `def providers(settings: Settings, rag: HttpRag) -> list[Provider]` — APP scope: `Settings`, `SubjectStore` (`SqlSubjectStore(settings.home)`), `RagIndexer`/`RagSearcher`/`HttpRag` (the given instance); plus `MediaryProvider(mediator)` with `mediator = build_mediator(register)` where `register` calls `m.register(IndexMaterials, IndexMaterialsHandler)`, `m.register(Search, SearchHandler)` and `m.register(GetStatus, GetStatusHandler)`.
- `app.py`: `def build_app(settings: Settings, rag_client: httpx.AsyncClient) -> FastAPI` — the only module that imports adapters and `infra`. FastAPI with `docs_url=None, redoc_url=None, openapi_url=None`; `setup_dishka(make_async_container(*providers(...)), app)`; `app.include_router(api.router)`; `/mcp` mounted from `hosts.mcp.build_mcp(container).http_app(path="/")` with its lifespan combined through `fastmcp.utilities.lifespan.combine_lifespans`; `hosts.web.mount(app)`; middlewares `TracingMiddleware` then `Perimeter(settings.port)`. `def openapi_document(app) -> dict` returns `fastapi.openapi.utils.get_openapi(...)` for the `/api` routes only (used by Task 12).
- `hosts/api.py`: `router` with `POST /api/subjects/{subject}/index` (`IndexBody` → `IndexResult`), `GET /api/subjects/{subject}/search?q=&k=8` (→ `SearchResult`), `GET /api/status` (→ `Status`); each route takes `mediator: FromDishka[Mediator]` and sends `IndexMaterials`, `Search` or `GetStatus`. Exception handlers: `InvalidSubjectName` 422, `SubjectNotFound` and `FileNotFoundError` 404, `RagUnavailable` 503, all as `{"detail": str(exc)}`.
- `hosts/mcp.py`: `build_mcp(container: AsyncContainer) -> FastMCP` named `"groundly"`, `instructions` copied from v1's `SERVER_INSTRUCTIONS` (`d4cc0fb:groundly/mcp/server.py`) with the `list_subjects` sentence removed; one tool `search(subject: str, query: str, k: int = 8) -> list[SearchHit]` whose docstring is v1's `search` docstring without the `get_page` and `retrieval.top_k` clauses; it opens `async with container() as req`, gets `Mediator`, sends `Search`, and turns the domain errors above into `ToolError(str(exc))`.
- `hosts/perimeter.py`: `class Perimeter(app, port)` — pure ASGI; `Host` must be one of `127.0.0.1:<port>`, `localhost:<port>`, `groundly.localhost:<port>` (bare names accepted too) else `400 "unknown host"`; a request with an `Origin` header must carry `http://<allowed host>:<port>` else `403 "foreign origin"`; a `POST` to `/api/*` must have `Content-Type: application/json` else `415`. Applies to `/mcp` too.
- `hosts/web.py`: `mount(app)` serves `groundly_server/static/` at `/` with SPA fallback to `index.html` for paths that are not `/api/*` or `/mcp`; until Task 12 builds the page, `static/index.html` is a one-line placeholder.
- Hosts import only `mediary`, `groundly_contracts`, module `__init__` messages and errors, and FastAPI/FastMCP/Dishka integration names — Task 13's contract enforces it.

- [ ] **Step 1: Write the failing tests**

```python
# tests/conftest.py  (shared by the integration, security and relay tests)
import httpx, pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_server.app import build_app
from groundly_server.settings import Settings

@pytest.fixture
async def core(tmp_path):
    """In-process Core with the RAG app on ASGITransport and a stub embedder."""
    rag_app = create_rag(token="t", home=tmp_path, embedder=HashEmbedder())
    rag_client = httpx.AsyncClient(transport=httpx.ASGITransport(rag_app), base_url="http://rag",
                                   headers={"Authorization": "Bearer t"})
    app = build_app(Settings(home=tmp_path, port=8765), rag_client)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                     base_url="http://127.0.0.1:8765") as client:
            yield app, client
```

```python
# tests/integration/test_core_paths.py
from pathlib import Path
from fastmcp import Client

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
QUERY = "circular wait deadlock conditions"

async def test_index_then_search_over_http_cites_the_right_page(core):
    app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    assert r.json()["files"][0]["status"] == "indexed"
    hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    assert hits[0]["uri"] == "groundly://demo/01-processes.pdf#page=3"

async def test_mcp_search_returns_the_same_hits_as_http(core):
    app, client = core
    await client.post("/api/subjects/demo/index", json={"path": str(PDF)})
    http_hits = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    async with Client(app.state.mcp) as mcp:
        result = await mcp.call_tool("search", {"subject": "demo", "query": QUERY})
    assert result.structured_content["result"] == http_hits

async def test_unknown_and_malformed_subjects_are_named_and_create_nothing(core, tmp_path):
    app, client = core
    r = await client.get("/api/subjects/demo/search", params={"q": "x"})
    assert r.status_code == 404 and "groundly index demo" in r.json()["detail"]
    r = await client.post("/api/subjects/..%2Fx/index", json={"path": str(PDF)})
    assert r.status_code in (404, 422)
    assert not (tmp_path / "x").exists() and not (tmp_path / "subjects" / "demo").exists()
```

`build_app` stores the FastMCP instance on `app.state.mcp` so tests reach it in memory.

```python
# tests/security/test_perimeter.py  (ports v1 test_foreign_host_header_is_rejected and
# test_start_app_mcp_refuses_foreign_host_and_origin)
async def test_foreign_host_header_is_rejected(core):
    app, client = core
    r = await client.get("/api/status", headers={"Host": "evil.example:8765"})
    assert r.status_code == 400

async def test_mcp_refuses_foreign_host_and_origin(core):
    app, client = core
    assert (await client.post("/mcp/", headers={"Host": "evil.example"}, json={})).status_code == 400
    r = await client.post("/mcp/", headers={"Origin": "http://evil.example"}, json={})
    assert r.status_code == 403

async def test_a_post_that_is_not_json_is_refused(core):
    app, client = core
    r = await client.post("/api/subjects/demo/index", content="path=/x",
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415
```

```python
# tests/contracts/test_http_rag.py
import httpx, pytest
from groundly_contracts.rag import RagSearchRequest
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.retrieval import RagUnavailable

async def test_a_reply_that_breaks_the_contract_is_refused():
    def handler(request): return httpx.Response(200, json={"hits": [{"relative_path": "a", "page": "x"}]})
    rag = HttpRag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(Exception, match="validation"):
        await rag.search(RagSearchRequest(subject="s", query="q"))

async def test_the_adapter_round_trips_against_the_rag_app(tmp_path):
    from pathlib import Path
    from groundly_contracts.rag import RagFile, RagIndexRequest
    from groundly_rag.app import create_app
    from groundly_rag.embedder import HashEmbedder
    pdf = Path(__file__).parents[1] / "fixtures/corpus/Lectures/02-memory.pdf"
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    rag = HttpRag(httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag",
                                    headers={"Authorization": "Bearer t"}))
    out = await rag.index(RagIndexRequest(subject="s", files=[RagFile(path=str(pdf), relative_path="m.pdf")]))
    assert out.files[0].status == "indexed"
    hits = (await rag.search(RagSearchRequest(subject="s", query="page fault not resident"))).hits
    assert (hits[0].relative_path, hits[0].page) == ("m.pdf", 1)
    assert await rag.health()

async def test_an_unreachable_service_is_a_named_error():
    def handler(request): raise httpx.ConnectError("refused")
    rag = HttpRag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagUnavailable, match="isn't answering"):
        await rag.search(RagSearchRequest(subject="s", query="q"))
```

```python
# tests/architecture/test_core_imports.py
import subprocess, sys, textwrap

def test_core_serves_index_and_search_without_loading_any_model_stack(tmp_path):
    pdf = tmp_path / "a.pdf"; pdf.write_bytes(b"%PDF-1.4")
    code = textwrap.dedent(f'''
        import asyncio, sys, httpx
        from pathlib import Path
        from groundly_server.app import build_app
        from groundly_server.settings import Settings
        def rag(request):
            if request.url.path == "/index":
                return httpx.Response(200, json={{"files": [{{"relative_path": "a.pdf",
                    "status": "indexed", "pages": 1, "chunks": 1, "error": None}}]}})
            return httpx.Response(200, json={{"hits": []}})
        async def main():
            client = httpx.AsyncClient(transport=httpx.MockTransport(rag), base_url="http://rag")
            app = build_app(Settings(home=Path({str(tmp_path)!r}), port=8765), client)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                             base_url="http://127.0.0.1:8765") as c:
                    assert (await c.post("/api/subjects/demo/index", json={{"path": {str(pdf)!r}}})).status_code == 200
                    assert (await c.get("/api/subjects/demo/search", params={{"q": "x"}})).status_code == 200
        asyncio.run(main())
        print(sorted(m for m in ("torch", "docling", "FlagEmbedding", "transformers", "mlx", "groundly_rag") if m in sys.modules))
    ''')
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "[]"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/integration tests/security tests/contracts/test_http_rag.py tests/architecture/test_core_imports.py -q`
Expected: FAIL with `ModuleNotFoundError: groundly_server.app`.

- [ ] **Step 3: Implement `infra/rag.py`, `container.py`, the hosts and `app.py`** with the interfaces above; add `static/index.html` placeholder.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/server tests
git commit -m "feat(server): serve index and search over HTTP and /mcp through Mediary"
```

---

### Task 9: Core process — RAG spawn, `start.json`, lifecycle

**Files:**
- Create: `apps/server/src/groundly_server/infra/rag_process.py`, `apps/server/src/groundly_server/__main__.py`
- Test: `tests/integration/test_core_process.py`

**Interfaces:**
- `RagProcess(home: Path)`: `async def start(self) -> httpx.AsyncClient` — picks a free loopback port (bind `127.0.0.1:0`, read, close; `# ponytail: port race; Phase 4's supervisor hands the port back from the child`), generates `secrets.token_urlsafe(32)`, spawns `[sys.executable, "-m", "groundly_rag"]` with Core's environment plus `GROUNDLY_RAG_PORT`, `GROUNDLY_RAG_TOKEN` and `GROUNDLY_HOME` in the environment (never argv), stdout/stderr appended to `home/logs/rag.log`, `start_new_session=True`; polls `GET /health` every 0.2 s up to 60 s; on timeout kills it and raises `RuntimeError("the RAG service did not start — see <home>/logs/rag.log")`. Returns an `httpx.AsyncClient(base_url=..., headers={"Authorization": f"Bearer {token}"})`. `async def stop(self)` — SIGTERM, wait 5 s, SIGKILL.
- `__main__.py` `main() -> None`: `settings = Settings.from_env()`; refuse to start when `read_start()` names a live Core (`"Groundly is already running at <url>"`, exit 1); `setup_tracing("groundly-server", home / "traces.db")`; lifespan: `RagProcess.start()`, `build_app(...)`, `write_start(port)` once uvicorn is listening; on shutdown `remove_start()`, `RagProcess.stop()`, `shutdown_tracing()`. uvicorn on `127.0.0.1`, `settings.port`; a port in use exits 1 with `"port <port> is in use — another program holds it"` and no `start.json` written.

- [ ] **Step 1: Write the failing test** — marked `slow` (real RAG process, stub embedder through `GROUNDLY_RAG_EMBEDDER=hash`, which `groundly_rag.__main__` honors for tests only).

```python
# tests/integration/test_core_process.py
import os, signal, subprocess, sys, time
import httpx, pytest
from groundly_contracts import runtime

pytestmark = pytest.mark.slow

def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

def test_core_spawns_rag_writes_start_json_and_cleans_up(tmp_path, monkeypatch):
    port = _free_port()
    env = {**os.environ, "GROUNDLY_HOME": str(tmp_path), "GROUNDLY_PORT": str(port),
           "GROUNDLY_RAG_EMBEDDER": "hash"}
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
    try:
        for _ in range(300):
            if runtime.read_start(): break
            time.sleep(0.2)
        info = runtime.read_start()
        assert info and info.port == port
        assert httpx.get(f"{info.url}/api/status").json()["rag"] == "ready"
        second = subprocess.run([sys.executable, "-m", "groundly_server"], env=env,
                                capture_output=True, text=True)
        assert second.returncode == 1 and "already running" in second.stderr
    finally:
        core.send_signal(signal.SIGTERM); core.wait(20)
    assert runtime.read_start() is None and not runtime.start_path().exists()
```

```python
def test_a_taken_port_is_named_and_leaves_no_start_json(tmp_path, monkeypatch):
    import socket
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0)); held.listen()
        port = held.getsockname()[1]
        env = {**os.environ, "GROUNDLY_HOME": str(tmp_path), "GROUNDLY_PORT": str(port),
               "GROUNDLY_RAG_EMBEDDER": "hash"}
        r = subprocess.run([sys.executable, "-m", "groundly_server"], env=env,
                           capture_output=True, text=True, timeout=90)
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    assert r.returncode == 1 and f"port {port} is in use" in r.stderr
    assert not runtime.start_path().exists()
```

Check the port before spawning the RAG service, so a taken port costs no model process.

Register the marker in the root `pyproject.toml`: `markers = ["slow: starts real processes or loads real models"]`, and keep `uv run pytest` running everything; CI's fast job passes `-m "not slow"`.

- [ ] **Step 2: Run to verify it fails**

Run: `uv run --locked pytest tests/integration/test_core_process.py -q`
Expected: FAIL (`No module named groundly_server.__main__`).

- [ ] **Step 3: Implement `rag_process.py` and `__main__.py`**, plus the `GROUNDLY_RAG_EMBEDDER=hash` switch in `groundly_rag/__main__.py`.

- [ ] **Step 4: Run to verify it passes**

Run: `uv run --locked pytest tests/integration/test_core_process.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/server services/rag pyproject.toml tests/integration
git commit -m "feat(server): run Core as a process that spawns and stops the RAG service"
```

---

### Task 10: Python client and CLI

**Files:**
- Modify: `packages/client/pyproject.toml` (`httpx>=0.28`), `apps/cli/pyproject.toml` (`typer>=0.26`, `[project.scripts] groundly = "groundly_cli.app:main"`)
- Create: `packages/client/src/groundly_client/__init__.py` (replace), `apps/cli/src/groundly_cli/app.py`
- Test: `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Client: `class GroundlyError(Exception)` (the server's `detail`); `class NotRunning(GroundlyError)` (message `NOT_RUNNING`); `class Client(base_url: str | None = None, transport: httpx.BaseTransport | None = None)` — `base_url` defaults to `read_start().url`, and with no trusted live `start.json` every method raises `NotRunning`; a connection error also raises `NotRunning`. Methods: `index(subject: str, path: Path) -> IndexResult` (sends `path.resolve()`, no timeout), `search(subject: str, query: str, k: int = 8) -> SearchResult`, `status() -> Status`. Sync httpx; replies parsed with the contract models.
- CLI (typer, one app, `-y/--yes` not needed yet):
  - `start`: if `read_start()` → print `Groundly is already running at <url>` and exit 0; else spawn `[sys.executable, "-m", "groundly_server"]` detached (`start_new_session=True`, output to `home/logs/server.log`), wait up to 60 s for `read_start()` and `Client().status()`; print `Groundly is running at <url>/`; if the process exits first, print the last line of `server.log` and exit 1.
  - `status`: prints `Groundly <version> at <url> — RAG <ready|down>`; not running → the no-server message, exit 1.
  - `stop`: SIGTERM to `read_start().pid`, wait up to 20 s for `start.json` to go; not running → the no-server message, exit 1.
  - `index SUBJECT PATH`: prints one line per file, `indexed  <path>  (<pages> pages, <chunks> chunks)` / `failed   <path>  — <error>` / `skipped  <path>  — <error>`; exit 1 if any file failed.
  - `search SUBJECT QUERY [-k 8]`: prints numbered hits: `1. <uri>  (<score:.3f>)` then the heading path and the first 300 characters of the text, indented.
  - `mcp`: `os.execv(sys.executable, [sys.executable, "-m", "groundly_mcp"])`.
  - Every `GroundlyError` prints its message to stderr and exits 1.

- [ ] **Step 1: Write the failing tests**

```python
# tests/client/test_client.py
import pytest
from groundly_client import Client, NotRunning
from groundly_contracts.runtime import NOT_RUNNING

def test_no_start_json_means_not_running(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    with pytest.raises(NotRunning, match=NOT_RUNNING.replace("`", ".")):
        Client().status()
```

```python
# tests/cli/test_cli.py
from typer.testing import CliRunner
from groundly_cli.app import app
from groundly_contracts.runtime import NOT_RUNNING

def test_every_verb_names_the_missing_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    for argv in (["status"], ["stop"], ["search", "demo", "q"], ["index", "demo", str(tmp_path)]):
        r = CliRunner().invoke(app, argv)
        assert r.exit_code == 1 and NOT_RUNNING in r.output, argv

def test_index_and_search_print_files_and_cited_hits(core_url, tmp_path):
    ...
```

Write `test_index_and_search_print_files_and_cited_hits` against a real Core: a module-scoped fixture `core_url` in `tests/cli/conftest.py` starts `python -m groundly_server` exactly as Task 9's test (stub embedder, free port, `GROUNDLY_HOME`), yields the URL and stops it; the test invokes `index demo tests/fixtures/corpus/Lectures/01-processes.pdf` (output contains `indexed  01-processes.pdf  (3 pages,`) and `search demo "circular wait deadlock conditions"` (first hit line contains `groundly://demo/01-processes.pdf#page=3`). Mark it `slow`. Also add `test_start_twice_reports_the_running_server` (slow): `start`, then `start` again prints `already running`, then `stop` removes `start.json`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/client tests/cli -q`
Expected: FAIL with `ImportError: cannot import name 'Client'`.

- [ ] **Step 3: Implement the client and the CLI** with the interfaces above.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/client tests/cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add packages/client apps/cli tests/client tests/cli uv.lock
git commit -m "feat(cli): add start, status, stop, index and search over the Python client"
```

---

### Task 11: stdio relay

**Files:**
- Modify: `apps/mcp/pyproject.toml` (`fastmcp>=4.1.6,<5`)
- Create: `apps/mcp/src/groundly_mcp/__init__.py` (replace), `apps/mcp/src/groundly_mcp/__main__.py`
- Test: `tests/relay/test_relay.py`

**Interfaces:**
- `build_relay(target: ClientTransport | None) -> FastMCP`: with a target, `create_proxy(target, name="groundly")` plus a middleware (`fastmcp.server.middleware.Middleware.on_call_tool`) that turns `httpx.TransportError` and `ConnectionError` into `ToolError(NOT_RUNNING)`; with `None`, an offline `FastMCP("groundly")` exposing `search(subject: str, query: str, k: int = 8)` that raises `ToolError(NOT_RUNNING)`.
- `__main__.main()`: `info = read_start()`; target = `StreamableHttpTransport(f"{info.url}/mcp/")` or `None`; `build_relay(target).run()` (stdio). Loads no model and holds no data.

- [ ] **Step 1: Write the failing tests**

```python
# tests/relay/test_relay.py
import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport, StreamableHttpTransport
from fastmcp.exceptions import ToolError
from groundly_contracts.runtime import NOT_RUNNING
from groundly_mcp import build_relay

QUERY = "circular wait deadlock conditions"

async def test_the_relay_returns_the_servers_hits(core, tmp_path):
    from pathlib import Path
    app, client = core
    pdf = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
    await client.post("/api/subjects/demo/index", json={"path": str(pdf)})
    direct = (await client.get("/api/subjects/demo/search", params={"q": QUERY})).json()["hits"]
    async with Client(build_relay(FastMCPTransport(app.state.mcp))) as relay:
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    assert result.structured_content["result"] == direct

async def test_no_server_means_every_call_names_it():
    async with Client(build_relay(None)) as relay:
        with pytest.raises(ToolError, match="isn't running"):
            await relay.call_tool("search", {"subject": "demo", "query": "q"})

async def test_a_server_that_went_away_names_it_too():
    relay = build_relay(StreamableHttpTransport("http://127.0.0.1:9/mcp/"))
    async with Client(relay) as c:
        with pytest.raises(ToolError, match="isn't running"):
            await c.call_tool("search", {"subject": "demo", "query": "q"})

async def test_offline_search_has_the_servers_parameters(core):
    app, _ = core
    async with Client(app.state.mcp) as online, Client(build_relay(None)) as offline:
        on = {t.name: t.inputSchema for t in await online.list_tools()}
        off = {t.name: t.inputSchema for t in await offline.list_tools()}
    assert on["search"]["properties"].keys() == off["search"]["properties"].keys()
```

The `core` fixture is Task 8's, in `tests/conftest.py`. If `test_a_server_that_went_away_names_it_too` fails at `list_tools` during `Client` entry rather than at the call, give the middleware an `on_list_tools` that returns the offline tool list when the backend is unreachable, and keep the assertion.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/relay -q`
Expected: FAIL with `ImportError: cannot import name 'build_relay'`.

- [ ] **Step 3: Implement `build_relay` and `__main__`.**

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --locked pytest tests/relay -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add apps/mcp tests uv.lock
git commit -m "feat(mcp): add the stdio relay to the running server"
```

---

### Task 12: The page

**Files:**
- Create: `apps/web/{package.json,pnpm-lock.yaml,svelte.config.js,vite.config.ts,tsconfig.json,components.json}`, `apps/web/src/{app.html,app.css}`, `apps/web/src/routes/{+layout.svelte,+layout.ts,+page.svelte}`, `apps/web/src/lib/api/{client.ts,schema.d.ts}`, `apps/web/src/lib/components/ui/*` (shadcn-svelte `button`, `input`), `apps/web/openapi.json`, `tooling/export_openapi.py`
- Modify: `apps/server/src/groundly_server/static/` (build output, committed)
- Test: `tests/architecture/test_openapi_drift.py`, `tests/integration/test_page.py`

**Interfaces:**
- `tooling/export_openapi.py`: `main(out: Path = Path("apps/web/openapi.json")) -> None` writes `openapi_document(build_app(...))` (Task 8) as sorted, indented JSON with a final newline; it builds the app with a dummy `httpx.AsyncClient` and never starts anything.
- `package.json`: `"packageManager": "pnpm@12.26.0"`; deps `svelte@^5.59`, `@sveltejs/kit`, `@sveltejs/adapter-static`, `@sveltejs/vite-plugin-svelte@^7.3`, `@tanstack/svelte-query@^6.4`, `openapi-fetch@^0.17`, `tailwindcss@^4.3`, `@tailwindcss/vite@^4.3`, `bits-ui`, `clsx`, `tailwind-merge`, `tailwind-variants`, `@lucide/svelte`; dev `openapi-typescript@^7.13`, `svelte-check@^4.7`, `typescript@^5.8`, `vite-plus@^1.8`. Scripts as v1's (`git show d4cc0fb:web/package.json`) plus `"build": "vp build"` with `adapter-static({ pages: "../server/src/groundly_server/static", assets: "../server/src/groundly_server/static", fallback: "index.html" })` and `export const ssr = false; export const prerender = false;` in `+layout.ts`.
- `vp lint` config enables oxlint's `import/no-cycle`.
- `+page.svelte`: a subject text input, a query input, a submit button; on submit `createQuery` calls `GET /api/subjects/{subject}/search` through `openapi-fetch`; each hit renders its `uri`, `heading_path` and `text` as text (`{hit.text}`; no `{@html}` anywhere); an error shows `detail`. Fonts and icons from `apps/web/static/`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/architecture/test_openapi_drift.py
import json
from pathlib import Path
from tooling.export_openapi import main

def test_committed_openapi_matches_the_app(tmp_path):
    main(tmp_path / "openapi.json")
    committed = Path(__file__).parents[2] / "apps/web/openapi.json"
    assert json.loads((tmp_path / "openapi.json").read_text()) == json.loads(committed.read_text())

def test_the_page_never_inserts_html():
    src = Path(__file__).parents[2] / "apps/web/src"
    assert not [p for p in src.rglob("*.svelte") if "{@html" in p.read_text()]
```

```python
# tests/integration/test_page.py
async def test_the_page_and_its_deep_links_serve_the_spa(core):
    app, client = core
    for path in ("/", "/s/demo"):
        r = await client.get(path)
        assert r.status_code == 200 and "<div" in r.text and "groundly" in r.text.lower()
    assert (await client.get("/api/nope")).status_code == 404
```

Add `tooling/__init__.py` (empty) so the test imports it.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/architecture/test_openapi_drift.py tests/integration/test_page.py -q`
Expected: FAIL (`No module named tooling.export_openapi`).

- [ ] **Step 3: Implement the exporter, scaffold the SvelteKit app, generate types, build**

Run in order:
```bash
uv run --locked python tooling/export_openapi.py
cd apps/web && pnpm install && pnpm run gen:api && pnpm exec vp lint && pnpm exec svelte-check --tsconfig ./tsconfig.json && pnpm run build
```
Expected: each command exits 0; `apps/server/src/groundly_server/static/index.html` exists.

- [ ] **Step 4: Run to verify they pass, then look at it**

Run: `uv run --locked pytest tests/architecture tests/integration/test_page.py -q`
Expected: PASS.

Then run `groundly start`, index the fixture as `demo`, open `http://127.0.0.1:8765/` in the browser pane, search `circular wait deadlock conditions`, and confirm the first hit shows `groundly://demo/01-processes.pdf#page=3`; `groundly stop`.

- [ ] **Step 5: Commit**

```bash
git add apps/web apps/server/src/groundly_server/static tooling tests
git commit -m "feat(web): add the SvelteKit search page served by Core"
```

---

### Task 13: Enforcement and CI

**Files:**
- Modify: root `pyproject.toml` (`[tool.importlinter]`)
- Create: `tests/architecture/test_import_contracts.py`, `.github/workflows/ci.yml`

**Interfaces:**
- Import-linter (keep the two existing contracts; set `include_external_packages = true`):
  1. `"Core module layers"` — `type = "layers"`, `containers = ["groundly_server.modules.subjects", "groundly_server.modules.indexing", "groundly_server.modules.retrieval"]`, `layers = ["adapters", "application", "ports", "domain"]`, `exhaustive = false`.
  2. `"Adapters and infrastructure are wired only by the composition root"` — `type = "forbidden"`, `source_modules = ["groundly_server.modules", "groundly_server.hosts"]`, `forbidden_modules = ["groundly_server.modules.*.adapters", "groundly_server.infra.rag", "groundly_server.infra.rag_process", "groundly_server.container", "groundly_server.app"]`, `ignore_imports` only for `groundly_server.modules.*.adapters -> groundly_server.modules.*.adapters` if needed, `allow_indirect_imports = true`.
  3. `"Hosts reach only the mediator and contracts"` — `type = "forbidden"`, `source_modules = ["groundly_server.hosts"]`, `forbidden_modules = ["groundly_server.modules.*.ports", "groundly_server.modules.*.adapters", "groundly_server.modules.*.domain", "groundly_server.infra.db", "sqlalchemy", "sqlite3"]`, `allow_indirect_imports = true`.
  4. `"Domain is framework-free"` — `type = "forbidden"`, `source_modules = ["groundly_server.modules.*.domain"]`, `forbidden_modules = ["sqlalchemy", "fastapi", "fastmcp", "dishka", "mediary", "httpx"]`.
  5. `"Core loads no model"` — `type = "forbidden"`, `source_modules = ["groundly_server"]`, `forbidden_modules = ["groundly_rag", "torch", "docling", "FlagEmbedding", "transformers", "mlx"]`.
- CI (`.github/workflows/ci.yml`, on `pull_request` and `push` to `v2-rebuild`): job `python` (ubuntu): `uv sync --locked`, `ruff check .`, `ruff format --check .`, `lint-imports`, `pyrefly check`, `pytest -m "not slow"`; job `web` (ubuntu, `working-directory: apps/web`): pnpm 12.26.0, node 22, `pnpm install --frozen-lockfile`, `vp lint`, `vp fmt --check`, `pnpm run gen:api && git diff --exit-code src/lib/api/schema.d.ts`, `svelte-check`, `pnpm run build && git diff --exit-code ../server/src/groundly_server/static`; job `macos` (`macos-14`): `uv sync --locked`, cache `~/.cache/huggingface` and `~/.groundly/models` keyed on `HF_REVISION`, `pytest -m slow`.

- [ ] **Step 1: Write the failing test**

```python
# tests/architecture/test_import_contracts.py
import os, shutil, subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]

def _lint(pythonpath: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ}
    if pythonpath:
        env["PYTHONPATH"] = f"{pythonpath}{os.pathsep}{env.get('PYTHONPATH', '')}"
    return subprocess.run(["lint-imports"], cwd=ROOT, env=env, capture_output=True, text=True)

def test_the_contracts_hold():
    r = _lint()
    assert r.returncode == 0, r.stdout

def test_a_host_importing_a_repository_breaks_the_contract(tmp_path):
    shutil.copytree(ROOT / "apps/server/src/groundly_server", tmp_path / "groundly_server")
    (tmp_path / "groundly_server/hosts/_probe.py").write_text(
        "from groundly_server.modules.subjects.adapters import SqlSubjectStore\n")
    r = _lint(tmp_path)
    assert r.returncode != 0
    assert "Hosts reach only the mediator and contracts" in r.stdout
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run --locked pytest tests/architecture/test_import_contracts.py -q`
Expected: FAIL — `test_a_host_importing_a_repository_breaks_the_contract` passes lint because contract 3 does not exist yet.

- [ ] **Step 3: Add the five contracts and the workflow.** Fix any real violation the contracts find in Tasks 6–12 code instead of adding `ignore_imports`.

- [ ] **Step 4: Run every check CI runs**

Run: `uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked lint-imports && uv run --locked pyrefly check && uv run --locked pytest -q`
Expected: all exit 0.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml tests/architecture .github/workflows/ci.yml
git commit -m "ci: enforce module, host and model boundaries and run the v2 checks"
```

---

### Task 14: End-to-end acceptance and the parity matrix

**Files:**
- Create: `tests/e2e/test_acceptance.py`
- Modify: `docs/v2/parity.md`

**Interfaces:**
- Consumes everything above; real `groundly start`, real RAG process, real bge-m3 (MLX on Apple Silicon).

- [ ] **Step 1: Write the acceptance test** (`slow`), one function per spec acceptance item it can check:

```python
# tests/e2e/test_acceptance.py
import json, os, sqlite3, subprocess, sys
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

pytestmark = pytest.mark.slow
PDF = "tests/fixtures/corpus/Lectures/01-processes.pdf"
QUERY = "circular wait deadlock conditions"

@pytest.fixture(scope="module")
def started(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    env = {**os.environ, "GROUNDLY_HOME": str(home)}
    def groundly(*argv):
        return subprocess.run(["groundly", *argv], env=env, capture_output=True, text=True)
    assert groundly("start").returncode == 0
    yield home, env, groundly
    groundly("stop")

def test_1_cli_index_then_search_cites_page_3(started):
    home, env, groundly = started
    assert groundly("index", "demo", PDF).returncode == 0
    out = groundly("search", "demo", QUERY).stdout
    assert out.splitlines()[0].startswith("1. groundly://demo/01-processes.pdf#page=3")

async def test_2_the_relay_returns_the_same_first_hit(started):
    home, env, groundly = started
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        result = await relay.call_tool("search", {"subject": "demo", "query": QUERY})
    assert result.structured_content["result"][0]["uri"] == "groundly://demo/01-processes.pdf#page=3"

def test_4_one_trace_spans_core_and_rag(started):
    home, env, groundly = started
    groundly("stop"); groundly("start")   # flushes both processes' span batches
    rows = sqlite3.connect(home / "traces.db").execute(
        "select trace_id, service, name from spans").fetchall()
    by_trace = {}
    for trace_id, service, name in rows:
        by_trace.setdefault(trace_id, set()).add((service, name))
    assert any({("groundly-server", "GET /api/subjects/{subject}/search"),
                ("groundly-server", "Search"),
                ("groundly-rag", "POST /search")} <= spans for spans in by_trace.values())
    assert "circular wait" not in json.dumps(rows)
```

Acceptance 3 is covered by `tests/cli/test_cli.py::test_every_verb_names_the_missing_server` and `tests/relay/test_relay.py::test_no_server_means_every_call_names_it`; acceptance 5 by `tests/architecture/test_core_imports.py` and contract 5; acceptance 6 by Task 13; the page half of acceptance 2 by Task 12's browser check.

- [ ] **Step 2: Run it**

Run: `uv run --locked pytest tests/e2e -q -m slow`
Expected: PASS (first run downloads and converts bge-m3; later runs reuse `~/.cache/huggingface`).

- [ ] **Step 3: Acceptance 7 — frameworks carry the path.** Confirm each framework appears on a path a passing acceptance test exercised: FastAPI (test 1), Mediary (trace span `Search`, test 4), Dishka (`FromDishka[Mediator]` in every route), SQLAlchemy (`SqlSubjectStore` on index, test 1), FastMCP (test 2), SvelteKit (Task 12 browser check), OTel (test 4). Write the result as one line per framework in the commit message; a framework with no line is removed before Phase 2 and that removal gets its own task.

- [ ] **Step 4: Update `docs/v2/parity.md`.** Mark with their v2 tests: `search` → `ported` (`tests/integration/test_core_paths.py::test_mcp_search_returns_the_same_hits_as_http`); `groundly index`, `groundly search`, `groundly start`, `groundly mcp` → `redesigned` (`tests/e2e/test_acceptance.py::test_1_cli_index_then_search_cites_page_3`, `tests/cli/test_cli.py::test_every_verb_names_the_missing_server`, `tests/relay/test_relay.py::test_no_server_means_every_call_names_it`); `/` → `redesigned` with decision `phase 1 spec: search view` (`tests/integration/test_page.py::test_the_page_and_its_deep_links_serve_the_spa`); `start.json forwarding` → `redesigned` (`tests/contracts/test_runtime.py::test_untrusted_or_stale_file_reads_as_not_running`); `extraction isolation per file` → `ported` (`tests/rag/test_extract_session.py::test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next`). Leave every other row as it is.

Run: `uv run --locked pytest tests/architecture -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/e2e docs/v2/parity.md
git commit -m "test: prove the Phase 1 path end to end and record it in the parity matrix"
```
