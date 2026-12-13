# v2 Phase 3 — hybrid retrieval and reading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port v1's search (dense + sparse + BM25 → RRF → rerank), `get_page`, the citation resource and the subject/material pages to v2, one increment at a time, each checked against v1.

**Architecture:** The RAG service gains a `Channel` interface (each channel owns its tables, its write, its delete and its search), a retrieval module that fuses and reranks, and a page read. Core adds citation parsing, `GetPage`, `explain`/`rerank` on `Search`, and a confined material read in the `subjects` module. Hosts (HTTP, MCP, CLI, page) dispatch those messages only.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic, FastMCP, sqlite-vec, SQLite FTS5, bge-m3 and bge-reranker-v2-m3 (MLX on Apple Silicon, FlagEmbedding elsewhere), SvelteKit + Svelte 5 + TanStack Query, openapi-fetch.

**Spec:** `docs/superpowers/specs/2026-12-11-v2-phase-3-hybrid-retrieval-design.md` (parent: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`). v1 reference: `git show d4cc0fb:<path>`.

## Global Constraints

- Work on branch `v2-phase-3` in the main checkout (`/Users/paulhondola/Developer/groundly`). No git worktrees.
- Run Python only through uv: `uv run --locked ...` (there is no bare `python` on PATH).
- An edit hook runs `ruff --fix` after each Python edit and deletes imports nothing uses yet: write the code that uses a name first, add its import last.
- Checks before every commit, from the repo root: `uv run --locked pytest -m "not slow"`, `uv run --locked --all-packages lint-imports --no-cache`, `uv run --locked --all-packages pyrefly check`, `uv run --locked --all-packages ruff check src apps packages services tests`.
- Any change to Core's HTTP models regenerates `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` (the OpenAPI drift test fails otherwise); any web change rebuilds the committed static page (`pnpm -C apps/web build`).
- v1 constants, verbatim: `CHANNEL_K = 50`, `RRF_K = 60`, `RERANK_POOL = 12`; the pool is `max(RERANK_POOL, k)` when reranking and `k` when not; sparse queries use a `VALUES` CTE up to 450 terms and `json_each` above; BM25 double-quotes each whitespace-split term (`"` doubled) and joins with ` OR `.
- Reranker pin: `RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"`, `RERANKER_HF_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"`.
- Engine tolerance (`docs/v1/tech-stack/tech-stack.md`): dense cosine ≥ 0.9997; sparse top-10 identical up to near-ties within 1.1e-3 of the 10th weight; rerank top-5 identical as a set; reranker scores within 0.026 on search pools.
- MCP `search` output is unchanged. The MCP tool list becomes exactly `["search", "list_subjects", "outline", "get_page"]` (pinned in `tests/relay/test_relay.py::TOOLS`).
- `search` and `get_page` return verbatim indexed text with citations only. No course text in spans or logs.
- Comments state intent and invariants, never history. User-facing errors name the specific cause.
- Never commit `bench/results/`, `bench/reference/`, `docs/refactoring-draft.md`, or the staged `docs/diagrams/*.delivery.json` files: commit with explicit paths.

## Review Focus

1. A query that is FTS5 syntax (`"`, `*`, `NEAR(`, `-x`, `AND`) or only punctuation: BM25 returns its matches or nothing, never an error (test in Task 7).
2. A long query whose sparse weights exceed 450 terms: the `json_each` path ranks the same as the `VALUES` path would (test in Task 6).
3. A citation URI with spaces or non-ASCII in its path (as `citation_uri` percent-encodes it), with `..`, `%2e%2e`, another subject, or a page of `0`: `get_page` opens the right file or names the fault (tests in Task 2).
4. The material route reached with an encoded `..`, through a symlinked folder inside the source, or after the file was swapped for a symlink: 404, nothing outside the source is read (tests in Task 9).
5. Core drops a hit whose file it does not know: the `explain` list stays aligned with the hits it describes (test in Task 3).

---

### Task 1: RAG page read

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`
- Modify: `services/rag/src/groundly_rag/index_store.py`
- Modify: `services/rag/src/groundly_rag/app.py`
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_app.py`

**Interfaces:**
- Produces (contracts): `RagPageRequest(_Strict)`: `subject: str`, `representation: str = "default"`, `source: SourceName`, `relative_path: RelativePath`, `page: int | None = Field(None, ge=1)`. `RagChunk(_Strict)`: `page: int | None = Field(ge=1)`, `heading_path: str | None`, `text: str = Field(min_length=1)`, `sha256: Sha256`. `RagPageResponse(_Strict)`: `chunks: list[RagChunk]`.
- Produces (store): `IndexStore.page_chunks(source: str, relative_path: str, page: int | None) -> list[RagChunk]`, ordered by page then chunk id; `page=None` returns the whole file.
- Produces (route): `POST /page` → `RagPageResponse`; 404 "subject {s} has no index" exactly as `/search` does for missing or outdated indexes.

- [ ] **Step 1: Write the failing tests**

```python
# tests/rag/test_index_store.py
def test_page_chunks_returns_one_page_in_order_or_the_whole_file(tmp_path): ...
    # store two pages of a.pdf (page 1: chunks "p1a", "p1b"; page 2: "p2") and one of b.pdf
    # page_chunks("s", "a.pdf", 1) -> texts ["p1a", "p1b"], every sha256 == a's revision
    # page_chunks("s", "a.pdf", None) -> texts ["p1a", "p1b", "p2"]
    # page_chunks("s", "a.pdf", 3) == []; page_chunks("s", "zz.pdf", 1) == []

# tests/rag/test_app.py
async def test_page_reads_what_index_stored(rag, tmp_path): ...
    # index the fixture PDF, POST /page {subject, source, relative_path, page: 1}
    # -> 200, chunks non-empty, every chunk.page == 1, every chunk.sha256 == the file's sha
async def test_page_of_a_subject_without_index_is_404(rag): ...
```

- [ ] **Step 2: Run them, expect FAIL** — `uv run --locked pytest tests/rag/test_index_store.py tests/rag/test_app.py -k page -v` (AttributeError / 404 route missing).
- [ ] **Step 3: Implement** the three contracts, `IndexStore.page_chunks` (join `chunks` with `files` for the revision, `ORDER BY page, id`), and the `/page` route (thread pool, read-only open, same error mapping as `_search`).
- [ ] **Step 4: Run them, expect PASS.**
- **Step 5: Commit** — `feat(rag): read one page or a whole file of an index`.

### Task 1b: Narrow module ports

**Files:**
- Create: `apps/server/src/groundly_server/infra/workers.py`, `tests/server/test_subject_catalog.py`
- Modify: `apps/server/src/groundly_server/modules/{retrieval,indexing,jobs}/{ports,application}.py`, `apps/server/src/groundly_server/modules/retrieval/__init__.py`, `apps/server/src/groundly_server/modules/subjects/application.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/{api,mcp}.py`, `apps/server/src/groundly_server/infra/rag.py`, `pyproject.toml`
- Test (update worker-error imports to `groundly_server.infra.workers`): `tests/server/test_subject_catalog.py`, `tests/server/test_subject_commands.py`, `tests/security/test_linked_folders.py`, `tests/server/test_job_runner.py`, `tests/server/test_handlers.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Produces (`retrieval/ports.py`): `MaterialCatalog(Protocol)` with `def exists(self, subject: str) -> bool`, `async def materials(self, subject: str) -> list[Material]`, `async def source_availability(self, subject: str) -> dict[str, bool]`.
- Produces (`indexing/ports.py`): `SourceCatalog(Protocol)` with `def exists(self, subject: str) -> bool`, `def sources(self, subject: str) -> list[Source]`, `async def materials(self, subject: str) -> list[Material]`, `async def save(self, subject: str, materials: list[Material]) -> None`, `async def set_available(self, subject: str, keys: list[tuple[str, str]], available: bool) -> None`.
- Produces (`jobs/ports.py`): `SubjectGate(Protocol)` with `def exists(self, subject: str) -> bool`, `def link(self, subject: str, folder: Path, name: str | None) -> LinkResult`.
- Produces (`subjects/application.py`): `SubjectCatalog(registry: SubjectRegistry, store: SubjectStore)` implementing all three (`exists` is `registry.manifest(subject) is not None`; `link` calls `link_source`).
- Produces (`infra/workers.py`): `RagUnavailable`, `RagFailed`, `IndexNotBuilt`, moved unchanged (names and messages kept) as their single canonical home; removed from `modules/retrieval/ports.py` and `modules/retrieval/__init__.py`; imported from `groundly_server.infra.workers` by `infra/rag.py`, `hosts/{api,mcp}.py`, `modules/{indexing,jobs}/application.py`, and the 5 test files.
- Container: `provide(SubjectCatalog, provides=AnyOf[MaterialCatalog, SourceCatalog, SubjectGate])` at APP scope; handlers take the narrow port instead of `SubjectRegistry`/`SubjectStore`.
- import-linter (`pyproject.toml`): one `forbidden` contract per module in `subjects`, `retrieval`, `indexing`, `jobs`, forbidding the other three modules' `application`, `ports`, `domain` and `adapters`, with `allow_indirect_imports = true` (so package-root `__init__` imports like `UnknownSource` from `modules.indexing` or `SubjectName` from `modules.subjects` stay allowed, while direct submodule imports fail). `infra.workers` remains allowed to modules and hosts.

- [ ] **Step 1: Write the failing test**

```python
# tests/server/test_subject_catalog.py
async def test_subject_catalog_reports_existence_and_availability(tmp_path): ...
    # SubjectCatalog over a temp home with one linked folder "course":
    # exists("demo") is True, exists("nope") is False
    # source_availability("demo") == {"course": True}, then {"course": False} after renaming the folder
```

- [ ] **Step 2: Run it, expect FAIL.**
- [ ] **Step 3: Implement** the narrow ports, `SubjectCatalog`, `infra/workers.py` moves (dropping from `retrieval/__init__.py` and updating the 5 test files), container wiring, and the 4 import-linter contracts.
- [ ] **Step 4: Run the full non-slow suite, `lint-imports`, `pyrefly check` and `ruff check`, expect PASS.**
- [ ] **Step 5: Verify enforcement** — temporarily add `from groundly_server.modules.subjects.ports import SubjectStore` to `modules/retrieval/application.py`, run `uv run --locked --all-packages lint-imports --no-cache`, expect the retrieval contract to fail, remove the line, expect PASS.
- [ ] **Step 6: Commit** — `refactor(server): narrow cross-module ports and per-module import contracts`.

### Task 2: Core `GetPage`, citation parsing, MCP `get_page` and the resource

**Files:**
- Modify: `apps/server/src/groundly_server/modules/retrieval/{domain,application,ports,__init__}.py`
- Modify: `apps/server/src/groundly_server/infra/rag.py`, `apps/server/src/groundly_server/container.py` (handler registration, following `SearchHandler`)
- Modify: `packages/contracts/src/groundly_contracts/api.py`
- Modify: `apps/server/src/groundly_server/hosts/{api,mcp}.py`
- Modify: `packages/client/src/groundly_client/*.py` (the module that defines `Client.search`)
- Test: `tests/server/test_citation.py` (create), `tests/integration/test_core_paths.py`, `tests/relay/test_relay.py`

**Interfaces:**
- Consumes: Task 1's `RagPageRequest`, `RagPageResponse`; Task 1b's `MaterialCatalog`.
- Produces (domain): `Citation` frozen dataclass `(subject: str, source: str, relative_path: str, page: int | None)`; `parse_citation_uri(uri: str) -> Citation`, the inverse of `citation_uri` (percent-decodes the path); `InvalidCitation(ValueError)` with message `f"not a groundly citation uri: {uri!r} — pass the `uri` field of a search result"`. It accepts only `groundly://`, a valid subject name, a valid source name, a relative path by `RelativePath`'s rule after decoding, and an optional `#page=N` with N an ASCII positive integer.
- Produces (ports): `RagSearcher.page(request: RagPageRequest) -> RagPageResponse`; `UnknownMaterial(LookupError)` with message `f"{subject} has no material {source}/{relative_path}"`.
- Produces (contracts): `PageChunk(_Strict)`: `uri: str`, `page: int | None`, `heading_path: str | None`, `text: str`, `available: bool`, `stale: bool`. `PageResult(_Strict)`: `uri: str`, `chunks: list[PageChunk]`.
- Produces (application): `GetPage(Query[PageResult])` with `uri: str`. Each chunk's `uri` is `citation_uri(subject, source, path, chunk.page)`; `available` and `stale` follow `SearchHandler`'s rules exactly (through `MaterialCatalog.source_availability` and `MaterialCatalog.materials`). Export `GetPage`, `InvalidCitation`, and `UnknownMaterial` from `modules/retrieval/__init__.py` (verified by `tests/architecture/test_module_api.py`).
- Produces (hosts): `GET /api/page?uri=` → `PageResult`; MCP tool `get_page(uri: str) -> list[PageChunk]`; MCP resource `groundly://{subject}/{source}/{path*}` → `dict[str, list[PageChunk]]` keyed by `"unpaginated"` when `chunk.page is None` else `str(chunk.page)`, raising `ResourceError` (not `ToolError`) on `_DOMAIN_ERRORS` and avoiding double percent-decoding of `{path*}`; `Client.page(uri: str) -> PageResult`. `InvalidCitation` and `UnknownMaterial` join `_DOMAIN_ERRORS` in `hosts/mcp.py` and map to 422 and 404 in the HTTP host, following the existing error mapping.

- [ ] **Step 1: Write the failing tests**

```python
# tests/server/test_citation.py
def test_parse_inverts_citation_uri_for_odd_paths():
    for path in ["Lectures/01 intro.pdf", "Curs ă/ș.pdf", "a#b.pdf"]:
        uri = citation_uri("demo", "corpus", path, 3)
        assert parse_citation_uri(uri) == Citation("demo", "corpus", path, 3)
    assert parse_citation_uri(citation_uri("demo", "corpus", "notes.md", None)).page is None

@pytest.mark.parametrize("uri", [
    "http://demo/corpus/a.pdf", "groundly://demo", "groundly://demo/corpus",
    "groundly://demo/corpus/../x.pdf", "groundly://demo/corpus/%2e%2e/x.pdf",
    "groundly://demo/corpus/a.pdf#page=0", "groundly://demo/corpus/a.pdf#page=٣",
    "groundly://demo/corpus/a.pdf#p=1", "groundly://Bad Name/corpus/a.pdf",
])
def test_parse_refuses_what_search_never_produces(uri):
    with pytest.raises(InvalidCitation, match="not a groundly citation uri"):
        parse_citation_uri(uri)

# tests/integration/test_core_paths.py
async def test_get_page_round_trips_a_search_uri(core, tmp_path): ...
    # v1 intent: index corpus, search, open hits[0].uri with MCP get_page:
    # hits[0].text is among the page's chunk texts; every chunk.page == hits[0].page;
    # page+1 opens (non-empty or empty, never an error); page 9999 -> [];
    # the resource for the same file returns pages keyed "1".."N";
    # an unpaginated material (e.g. notes.md) returns key "unpaginated"
async def test_get_page_names_an_unknown_material_and_a_malformed_uri(core, tmp_path): ...
    # ToolError matches "has no material corpus/nope.pdf"; "not a groundly citation uri";
    # MCP resource for an unknown material raises ResourceError matching "has no material"
```

Update `tests/relay/test_relay.py`: `TOOLS = ["search", "list_subjects", "outline", "get_page"]`, and add `test_get_page_works_through_the_relay` (search through the relay, `get_page` on the hit's uri returns its page).

- [ ] **Step 2: Run them, expect FAIL.**
- [ ] **Step 3: Implement** domain, port, adapter method (`POST /page`, 404 → `IndexNotBuilt`, validated with `RagPageResponse.model_validate_json`), handler, contracts, HTTP route, MCP tool and resource, client method. The MCP tool's docstring leads with when to call it: "Open what a search citation points to: pass a hit's `uri` verbatim to read every chunk on that page, in order — use it when a hit needs its surrounding context. A uri without `#page` returns the whole material; change N to read a neighbouring page; an empty list means you are past the end. Verbatim indexed text only." Regenerate OpenAPI and TS types.
- [ ] **Step 4: Run them and the full non-slow suite, expect PASS.**
- [ ] **Step 5: Commit** — `feat: get_page and the groundly:// resource open what a citation points to`.

### Task 3: Channel seam, retrieval module and `--explain` (dense only)

**Files:**
- Create: `services/rag/src/groundly_rag/channels.py`, `services/rag/src/groundly_rag/retrieval.py`
- Modify: `services/rag/src/groundly_rag/embedder.py`, `index_store.py`, `app.py`, `__main__.py`
- Modify: `packages/contracts/src/groundly_contracts/{rag,api}.py`
- Modify: `apps/server/src/groundly_server/modules/retrieval/application.py`, `hosts/api.py`
- Modify: the client module, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/rag/test_retrieval.py` (create), `tests/rag/test_index_store.py`, `tests/rag/test_app.py`, `tests/server/` (Search handler), `tests/cli/test_cli.py`

**Interfaces:**
- Produces (embedder): `Encoded = tuple[Any, dict[int, float]]` (dense row, sparse weights by token id). `Embedder.encode(texts: list[str]) -> list[Encoded]` replaces `encode_dense`. `BgeM3Dense` is renamed `BgeM3` and keeps the sparse weights `encode_stream` already yields. `HashEmbedder.encode` returns its dense row plus sparse weights `{bucket: count / n_words}` over the same word buckets.
- Produces (channels.py):

```python
@dataclass(frozen=True)
class EncodedQuery:
    text: str
    dense: Any
    sparse: dict[int, float]

class Channel(Protocol):
    name: str                      # "dense" | "sparse" | "bm25"
    ddl: tuple[str, ...]           # its own tables, created with the index
    def write(self, conn: sqlite3.Connection, chunk_id: int, text: str, encoded: Encoded) -> None: ...
    def delete(self, conn: sqlite3.Connection, chunk_ids: list[int]) -> None: ...
    def search(self, conn: sqlite3.Connection, query: EncodedQuery, k: int) -> list[int]: ...

class DenseChannel: ...            # owns the vec0 `vectors` table (DDL moves out of _DDL)
CHANNELS: tuple[Channel, ...] = (DenseChannel(),)   # the one registration line per channel
```

- Produces (store): `IndexStore(path, *, read_only=False, channels: tuple[Channel, ...] = CHANNELS)`; base DDL is `files` and `chunks` plus each channel's `ddl`. `replace_file(source, relative_path, sha256, chunks, encoded: Sequence[Encoded])` calls each channel's `delete` then `write`. `IndexStore.conn` (read-only property) and `IndexStore.chunks(ids: list[int]) -> dict[int, tuple[str, str, RagChunk]]` (source, relative path, chunk). `IndexStore.search` is removed; its tests move to `retrieval.search`. Schema stays 3.
- Produces (retrieval.py): constants `CHANNEL_K = 50`, `RRF_K = 60`; `rrf(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]` — v1's function verbatim (ties by number of rankings that contained the id, then by id); `search(store: IndexStore, embedder: Embedder, query: str, k: int, *, explain: bool) -> list[RagHit]`: encode the query once, run every channel at depth `CHANNEL_K`, fuse, take the top `k`, resolve with `store.chunks`, score = fused score.
- Produces (contracts): `RagHitExplain(_Strict)`: `channels: dict[str, int | None]` (1-based rank in each channel, `None` if absent), `fused_score: float`, `fused_rank: int = Field(ge=1)`, `rerank_score: float | None = None`. `RagHit.explain: RagHitExplain | None = None`. `RagSearchRequest.explain: bool = False`. Public `HitExplain` with the same fields; `SearchResult.explain: list[HitExplain] | None = None`, index-aligned with `hits` when requested.
- Produces (Core/hosts): `Search.explain: bool = False`; `GET /api/subjects/{subject}/search?explain=true`; `Client.search(subject, query, k=8, *, explain=False)`; CLI `groundly search … --explain` prints, under each hit, one line: `   dense #3   sparse #1   bm25 —   rrf 0.0489 (#1)   rerank 0.91` — only the channels present, `—` for absent, the rerank part only when reranked. MCP `search` is untouched.

- [ ] **Step 1: Write the failing tests**

```python
# tests/rag/test_retrieval.py — v1's rrf tests ported verbatim from
# d4cc0fb:tests/retrieval/test_retrieval_vector.py:
#   test_rrf_fuses_multiple_rankings_by_reciprocal_rank, test_rrf_empty_rankings_returns_empty,
#   test_rrf_single_ranking_preserves_order, test_rrf_breaks_ties_by_cross_ranking_agreement,
#   test_rrf_tie_break_is_independent_of_argument_order
def test_dense_only_search_keeps_the_order_the_store_had(tmp_path): ...
    # same chunks and HashEmbedder vectors as test_search_ranks_the_matching_chunk_first...;
    # the order of (source, path, text) equals pure vec0 KNN order (query vectors directly)
def test_explain_reports_each_channel_rank_and_the_fused_rank(tmp_path): ...
    # with a fake two-channel tuple (stub channels returning fixed id lists [1,2,3] and [3,1]):
    # hit for id 1: channels == {"a": 1, "b": 2}, fused_rank == 1,
    # fused_score == 1/61 + 1/62; id 2: channels == {"a": 2, "b": None}
def test_explain_is_absent_unless_asked(tmp_path): ...

# Core: test that a hit for a file Core does not know is dropped together with its explain
# entry (fake RagSearcher returning [unknown, known]; result.hits == [known];
# result.explain == [known's explain]).
# CLI: `search demo q --explain` prints a line matching r"dense #\d+\s+rrf \d\.\d{4} \(#1\)".
```

- [ ] **Step 2: Run them, expect FAIL.**
- [ ] **Step 3: Implement** in this order: embedder `encode`; `channels.py`; store changes (`replace_file`'s `vectors` argument becomes `encoded`, the app's `_index_one` passes `emb.encode(...)`); `retrieval.py`; `/search` calls `retrieval.search`; contracts; Core `SearchHandler` builds `hits` and `explain` in the same loop; HTTP, client, CLI. Update existing `tests/rag/test_index_store.py` callers of `replace_file` (`vectors` → `encoded`) and migrate `store.search` tests to `retrieval.search`. Regenerate OpenAPI and TS types.
- [ ] **Step 4: Run the full non-slow suite, expect PASS** (existing search tests keep passing unchanged in hit order; dense-only `RagHit.score` is now the RRF score `1 / (60 + rank)` instead of cosine `1 - distance`, so update score-value assertions accordingly).
- [ ] **Step 5: Commit** — `refactor(rag): search runs through a channel seam; groundly search --explain`.

### Task 4: bge-m3 engine tests ported

**Files:**
- Create: `tests/rag/test_engine.py`
- Test only (no product change expected; fix the product if a ported test exposes a v2 divergence)

**Interfaces:** Consumes `groundly_rag.embedding.mlx_xlmr` and `groundly_rag.embedding.embeddings` as they are.

- [ ] **Step 1: Port** from `d4cc0fb:tests/llm/test_llm_mlx.py` every test except the reranker one (Task 8 ports it), and from `d4cc0fb:tests/llm/test_llm_embeddings.py` every test whose subject exists in v2's `embeddings.py` (drop the ones naming `vector_retriever` or v1's `subject` fixture). Rewrite imports `groundly.llm.*` → `groundly_rag.embedding.*`. Keep `needs_mlx = pytest.mark.skipif(not mlx_available(), reason="MLX needs Apple Silicon")`.
- [ ] **Step 2: Add the tolerance test**

```python
@pytest.mark.slow
@needs_mlx
def test_mlx_and_torch_agree_within_tolerance_on_the_fixture_corpus():
    # chunk texts: extract tests/fixtures/corpus with the product extractor (SubprocessExtractor)
    # mlx = MlxBgeM3(...); torch = BGEM3FlagModel(snapshot, use_fp16=True); encode the same texts
    # every dense cosine >= 0.9997
    # sparse: top-10 token ids equal, except ids whose weight is within 1.1e-3 of the 10th weight
```

- [ ] **Step 3: Run** `uv run --locked pytest tests/rag/test_engine.py -v` and once with `-m slow`. Expected: PASS (on Linux CI the MLX tests skip).
- [ ] **Step 4: Commit** — `test(rag): bge-m3 engine and MLX/torch tolerance tests ported from v1`.

### Task 5: Bench B harness and the dense-only run

**Files:**
- Create: `bench/__init__.py`, `bench/retrieval/__init__.py`, `bench/retrieval/run.py`
- Create: `tests/bench/__init__.py`, `tests/bench/test_retrieval_metrics.py`
- Modify: `docs/superpowers/specs/2026-12-11-v2-phase-3-hybrid-retrieval-design.md` (append a `## Bench record` table)

**Interfaces:**
- Produces: `metrics(labelled: list[dict], hits: list[list[tuple]], k: int = 8) -> dict[str, float]` — v1's `bench/retrieval/run.py:metrics` verbatim (keys `hit_exact@8`, `hit_within1@8`, `mrr_within1@8`); a hit tuple is `(relative_path, page)`.
- Produces (CLI of the script): `uv run --locked python -m bench.retrieval.run --label <name> [--no-rerank] [--queries bench/retrieval/queries/apd.json] [--corpus bench/reference/apd-materials]`. It makes a temporary `GROUNDLY_HOME`, runs `groundly start`, `groundly index bench <corpus> --name apd-materials`, waits for the job, runs one warm-up search, then the 50 queries through `groundly_client.Client` at `k=8`, then `groundly stop`. Peak RSS: sample every 0.5 s during indexing the summed RSS of the server process (pid from its runtime file) and all its descendants via `ps -A -o pid=,ppid=,rss=`. Writes `bench/results/<UTC timestamp>-<label>.json` with the metrics, p50/p95 search latency (ms), index wall time (s) and peak RSS (MB), and prints them beside v1's numbers from `docs/v2/baseline.md`. v1's `file` field equals v2's `relative_path` (the corpus folder is flat).
- If `bench/reference/apd-materials` is missing or its digest differs from `baseline.md`'s, the script exits non-zero naming which.

- [ ] **Step 1: Write the failing test** — port `metrics` cases from `d4cc0fb:tests/bench/test_retrieval.py` (exact hit, within-one hit, miss, MRR of a rank-2 hit, `None` page never matches).
- [ ] **Step 2: Run it, expect FAIL; implement `run.py`; run it, expect PASS.**
- [ ] **Step 3: Run the bench** — `uv run --locked python -m bench.retrieval.run --label dense-only`. Expected: completes; numbers printed.
- [ ] **Step 4: Record** the dense-only row in the spec's `## Bench record` table (columns: increment, hit_exact@8, hit_within1@8, mrr_within1@8, p50 ms, p95 ms, index s, peak RSS MB; first row v1's baseline).
- [ ] **Step 5: Commit** — `bench: v2 retrieval bench against v1's apd queries; dense-only recorded` (never `bench/results/`).

### Task 6: Sparse channel and two-way RRF

**Files:**
- Modify: `services/rag/src/groundly_rag/channels.py`, `index_store.py` (`SCHEMA_VERSION = 4`)
- Test: `tests/rag/test_retrieval.py`, `tests/rag/test_index_store.py`, `tests/rag/test_engine.py`

**Interfaces:**
- Produces: `SparseChannel` (name `"sparse"`), owning v1's table: `sparse_terms(token_id INTEGER NOT NULL, chunk_id INTEGER NOT NULL, weight REAL NOT NULL, PRIMARY KEY (token_id, chunk_id)) WITHOUT ROWID` and index `idx_sparse_chunk ON sparse_terms(chunk_id)`; `delete` removes by chunk id explicitly (no FK cascade); `search` is v1's `sparse_search` without the material filter (`VALUES` CTE ≤ 450 terms, `json_each` above, `SUM(st.weight * q.weight)` best-first). `CHANNELS = (DenseChannel(), SparseChannel())`.

- [ ] **Step 1: Write the failing tests**

```python
def test_sparse_channel_ranks_by_weighted_overlap(tmp_path): ...
    # chunks with known sparse maps {1: .5}, {1: .1, 2: .9}, {3: 1.0}; query {1: 1.0, 2: 1.0}
    # -> ids in order [second, first]; the third is absent
def test_sparse_values_and_json_paths_rank_identically(tmp_path): ...
    # a 451-term query (json_each path) and a 3-term query (VALUES path) each rank exactly
    # as a plain-Python sum of weight products over the stored maps ranks them
def test_an_older_schema_index_is_refused_for_search_and_rebuilt_by_the_next_index(tmp_path): ...
    # write PRAGMA user_version = {SCHEMA_VERSION - 1} dynamically so Task 7's bump to 5 does not break it;
    # through the app: /search -> 404 naming the outdated index, /index then /search -> 200 — this is the `schema upgrades` parity test
```

Port to `test_engine.py`: `test_mlx_bge_m3_encode_sparse_mask_drops_special_ids_and_nonpositive_weights` if Task 4 deferred it.

- [ ] **Step 2: Run them, expect FAIL. Step 3: Implement. Step 4: Run the full non-slow suite, expect PASS.**
- [ ] **Step 5: Bench** — `uv run --locked python -m bench.retrieval.run --label sparse` and add its row to the spec's bench record.
- [ ] **Step 6: Commit** — `feat(rag): learned sparse channel fused with dense by RRF (index.db schema 4)`.

### Task 7: BM25 channel and three-way RRF

**Files:**
- Modify: `services/rag/src/groundly_rag/channels.py`, `index_store.py` (`SCHEMA_VERSION = 5`)
- Test: `tests/rag/test_retrieval.py`

**Interfaces:**
- Produces: `Bm25Channel` (name `"bm25"`), owning v1's FTS5 objects: `CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='id')` plus v1's three triggers on `chunks` (after insert, after delete, after update; `d4cc0fb:groundly/core/store.py:147-157`); `write` and `delete` do nothing (the triggers keep the index in step); `search` is v1's `bm25_search` without the material filter. `CHANNELS = (DenseChannel(), SparseChannel(), Bm25Channel())`.

- [ ] **Step 1: Write the failing tests**

```python
def test_bm25_finds_an_exact_term_the_vectors_miss(tmp_path): ...
@pytest.mark.parametrize("q", ['"', 'a"b', "x*", "NEAR(a b)", "-deadlock", "AND OR NOT", "!!!", "   "])
def test_bm25_treats_query_syntax_as_literal_text(tmp_path, q): ...
    # never raises; "   " and "!!!" return []
def test_replacing_a_file_removes_its_old_text_from_bm25(tmp_path): ...
def test_three_channels_fuse_with_v1_tie_break(tmp_path): ...
    # explain shows all three channel ranks for a chunk every channel found
```

- [ ] **Step 2–4: FAIL, implement, PASS (full non-slow suite).**
- [ ] **Step 5: Bench** — `--label bm25`, row added to the spec.
- [ ] **Step 6: Commit** — `feat(rag): BM25 channel over FTS5, three-way RRF (index.db schema 5)`.

### Task 8: Reranking

**Files:**
- Create: `services/rag/src/groundly_rag/reranker.py`
- Modify: `services/rag/src/groundly_rag/pins.py`, `embedding/convert.py`, `retrieval.py`, `app.py`, `__main__.py`
- Modify: `packages/contracts/src/groundly_contracts/rag.py`, Core `Search`, `hosts/api.py`, client, CLI
- Test: `tests/rag/test_retrieval.py`, `tests/rag/test_reranker.py` (create), `tests/rag/test_engine.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Produces (reranker.py): `class Reranker(Protocol): def compute_score(self, pairs: list[tuple[str, str]]) -> list[float]: ...`; `validate_scores(scores: object, expected_count: int, *, allow_scalar: bool = False) -> list[float]` (v1's, from `d4cc0fb:groundly/llm/rerank.py`); `BgeReranker(LazyModel)` (v1's, MLX via `MlxReranker` and `ensure_reranker_converted`, else `FlagReranker(use_fp16=False)`; its own lock serializes lazy initialization and FlagEmbedding scoring, while MLX forward passes continue sharing `_MLX_LOCK` inside `services/rag/src/groundly_rag/embedding/mlx_xlmr.py`); `shared_reranker() -> BgeReranker`; `OverlapReranker` (test stub: score = fraction of the query's lowercase words present in the passage).
- Produces (convert.py): `reranker_converted_dir(revision: str | None = None) -> Path`, `ensure_reranker_converted(snapshot: Path, revision: str | None = None) -> Path`, `main_reranker(snapshot: Path, out: Path) -> None` — v1's, ported.
- Produces (retrieval.py): `RERANK_POOL = 12`; `search(store, embedder, reranker: Reranker, query, k, *, explain: bool, rerank: bool) -> list[RagHit]`. Pool = `max(RERANK_POOL, k)` if `rerank` else `k`; reranked order breaks score ties by fused order; an empty pool never calls the reranker; hit score = rerank score when reranked; `explain.rerank_score` set when reranked.
- Produces (app): `create_app(..., reranker: Reranker | None = None)`, default `shared_reranker()` resolved on first use; `__main__`: `GROUNDLY_RAG_EMBEDDER=hash` also selects `OverlapReranker()`.
- Produces (contracts/hosts): `RagSearchRequest.rerank: bool = True`; `Search.rerank: bool = True`; HTTP `rerank: bool = True` query param; `Client.search(..., rerank=True)`; CLI `--no-rerank`. MCP `search` always reranks (no new parameter).

- [ ] **Step 1: Write the failing tests** — port from `d4cc0fb:tests/retrieval/test_retrieval_vector.py` the intent of `test_vector_retriever_reranker_skipped_when_rerank_false`, `test_vector_retriever_reranks_when_enabled`, `test_tied_reranker_scores_preserve_fused_order`, `test_rerank_pool_is_12_and_high_top_k_not_truncated`, `test_empty_store_skips_reranker_and_records_zero_scored_pairs`, `test_vector_retriever_rejects_malformed_reranker_scores_without_fallback` (against `retrieval.search` with stub encoders and a counting stub reranker); from `d4cc0fb:tests/llm/test_llm_rerank.py` every test into `tests/rag/test_reranker.py` (imports rewritten); the MLX reranker test into `test_engine.py`; plus

```python
@pytest.mark.slow
@needs_mlx
def test_mlx_and_torch_rerankers_agree_within_tolerance(): ...
    # pairs: one query against 12 fixture chunks; scores within 0.026; top-5 equal as sets
```

and a CLI test: `search demo q --no-rerank --explain` prints no `rerank` field; without `--no-rerank` it does.

- [ ] **Step 2–4: FAIL, implement, PASS (full non-slow suite, then `-m slow` for the engine tests).**
- [ ] **Step 5: Bench** — `--label rerank` and `--label rerank-off --no-rerank`; add both rows. Under the table, one line per gap to v1's `hit_within1@8` 0.98, naming its cause as found with `--explain` and the dense-only row. A gap does not block this task.
- [ ] **Step 6: Commit** — `feat(rag): cross-encoder rerank over the fused top 12, on by default; --no-rerank`.

### Task 9: The material route

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/{application,ports,__init__}.py`, `modules/subjects/adapters/` (a new file `material_files.py`), `container.py`
- Modify: `apps/server/src/groundly_server/hosts/web.py`, `apps/server/src/groundly_server/app.py` (router registered before the SPA mount)
- Test: `tests/security/test_material_route.py` (create)

**Interfaces:**
- Produces (port): `MaterialFiles.open_pdf(root: Path, relative_path: str) -> tuple[BinaryIO, int]`, raising `MaterialUnreadable(LookupError)`.
- Produces (adapter): opens `root` with `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`, then each path component with `os.open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=parent)` and the file with `O_RDONLY | O_NOFOLLOW`; refuses a component that is `""`, `.` or `..`; `fstat` must be a regular file (returns `st.st_size` alongside the open file object); the first five bytes must be `b"%PDF-"` (then seek back to 0); closes every directory fd.
- Produces (application): `OpenMaterial(Query[tuple[BinaryIO, int]])` with `subject: str, source: str, relative_path: str`; it serves any known material row for `(source, relative_path)` in `subject.db` (regardless of index `status` or stored `available` flag) whose source is listed in `sources.toml` and whose confined file on disk passes `open_pdf`; every refusal raises `MaterialUnreadable("unknown material")`. Export `OpenMaterial` and `MaterialUnreadable` from `modules/subjects/__init__.py`.
- Produces (host): `APIRouter(route_class=DishkaRoute)` in `hosts/web.py` registered before `web.mount(app)`; `GET /s/{subject}/materials/{source}/{relative_path:path}` dispatches `OpenMaterial` via `FromDishka[Mediator]` and streams via `StreamingResponse` wrapping a generator with `try: ... finally: fh.close()`, setting `media_type="application/pdf"`, `Content-Length: str(size)`, `Content-Disposition: inline`, `X-Content-Type-Options: nosniff` (HTTP `Range` / `206` deferred to Phase 9 / Tailscale); `MaterialUnreadable` and `SubjectNotFound` → plain 404 `unknown material`. Not in the OpenAPI schema (`include_in_schema=False`). In `_Spa.get_response`, never fall back to `index.html` for paths matching `/s/<subject>/materials` (or `/materials/` under `/s/`), returning plain 404 `"unknown material"` instead.

- [ ] **Step 1: Write the failing tests**

```python
async def test_a_linked_pdf_is_served_inline(core, corpus): ...   # 200, bytes equal, Content-Length & headers
@pytest.mark.parametrize("make", [
    "symlinked_file", "symlinked_folder", "encoded_dotdot", "unknown_file",
    "not_a_pdf_named_pdf", "markdown_material", "unknown_subject", "file_swapped_for_symlink",
    "malformed_materials_prefix",
])
async def test_the_material_route_refuses(core, corpus, make): ...
    # 404, body == "unknown material" (never index.html), and (for the symlink cases) the target outside
    # the source was never opened: its contents are not in the body
async def test_the_material_route_checks_the_host(core, corpus): ...  # foreign Host -> refused
```

- [ ] **Step 2–4: FAIL, implement, PASS.**
- [ ] **Step 5: Commit** — `feat(server): serve a linked PDF inline, confined to its source`.

### Task 10: Subject page and links

**Files:**
- Create: `apps/web/src/routes/s/[subject]/+page.svelte`, `apps/web/src/lib/subjects/SourceTree.svelte`, `apps/web/src/lib/subjects/material.ts`
- Modify: `apps/web/src/lib/subjects/SubjectList.svelte`, `apps/web/src/routes/+page.svelte`
- Modify: committed static build in the server package
- Test: `tests/integration/test_page.py`, plus a unit test for `material.ts` if the web package has a test runner (follow its existing setup; skip otherwise)

**Interfaces:**
- Consumes: `GET /api/subjects/{subject}/outline` (`SubjectOutline`), search hits (`source`, `relative_path`, `page`), Task 9's route.
- Produces: `materialHref(subject: string, source: string, relativePath: string, page: number | null): string` → `/s/${enc(subject)}/materials/${enc(source)}/${relativePath.split("/").map(enc).join("/")}` plus `#page=N` when `page` is set, with `enc = encodeURIComponent`. `isPdf(relativePath: string): boolean` (case-insensitive `.pdf`).
- The subject page shows the title (or name), then each source as a collapsible tree (folders before files, names sorted), each file with page count, outcome and an "unavailable" mark; a PDF file links to `materialHref(..., null)`. Material links open in a new tab with `data-sveltekit-reload` so the SPA router never handles them. Subject names in `SubjectList` link to `/s/{name}`. A search hit for a PDF links its uri text to `materialHref(..., hit.page)`. All course text and names render as text nodes (no `{@html}`).

- [ ] **Step 1: Write the failing test** — `tests/integration/test_page.py::test_the_subject_page_deep_link_serves_the_spa` (`GET /s/demo` → the SPA's `index.html`), and the `material.ts` unit test (`materialHref("demo","corpus","Lectures/01 intro.pdf",3) == "/s/demo/materials/corpus/Lectures/01%20intro.pdf#page=3"`).
- [ ] **Step 2–4: FAIL, implement, build (`pnpm -C apps/web build`), `pnpm -C apps/web check`, `pnpm -C apps/web lint`, PASS.**
- [ ] **Step 5: Verify in the browser** — `groundly start` with the fixture corpus indexed; open `/s/demo`, expand `corpus/Lectures`, open a PDF; search, follow a hit: the PDF opens at the cited page.
- [ ] **Step 6: Commit** — `feat(web): subject page with the source tree; hits and files open the PDF at the cited page`.

### Task 11: Acceptance and the parity matrix

**Files:**
- Modify: `tests/e2e/test_acceptance.py`, `docs/v2/parity.md`, the Phase 3 spec (acceptance note)

**Interfaces:** Consumes everything above through the running server.

- [ ] **Step 1: Add e2e tests** against `started` (real processes, hash embedder and stub extractor as the existing acceptance tests use):

```python
def test_8_get_page_opens_the_cited_page_through_the_relay(started, corpus): ...
def test_9_search_explain_shows_three_channels_and_the_rerank(started, corpus): ...
    # `groundly search demo <q> --explain` lists dense, sparse and bm25 ranks and a rerank score
def test_10_the_material_route_serves_the_cited_pdf(started, corpus): ...
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/e2e -m slow -v`. Expected: PASS.
- [ ] **Step 3: Update `docs/v2/parity.md`** — `get_page` → `ported`; `groundly://{subject}/{filename}` → `redesigned` (decision already in the row); `/s/{subject}` → `redesigned` (source tree; topic map in Phase 6); `/s/{subject}/materials/{id}` → `redesigned` (group 5: addressed by source and relative path); `schema upgrades` → `redesigned` (rebuild from empty on a schema change); each with its v2 tests. Run `uv run --locked pytest tests/architecture/test_parity_matrix.py`. Expected: PASS.
- [ ] **Step 4: Write the acceptance note** in the spec: the final bench rows and each recorded gap.
- [ ] **Step 5: Run every check in Global Constraints. Commit** — `docs(v2): Phase 3 acceptance and parity rows`.
