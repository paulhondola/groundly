# v2 Phase 3 — hybrid retrieval and reading

Parent: [v2 architecture](2026-12-09-v2-architecture-design.md). Depends on: [Phase 2](2026-12-09-v2-phase-2-subjects-sources-jobs-design.md). Scope settled in the 2026-12-11 session.

## Why

Phase 2 left search on one channel (dense) and no way to read around a hit. v1 searched with three channels, fused and reranked them, and let agents and students open the page a citation points to. Phase 3 brings that behavior over.

A phase is a run of small increments, not a finish line. Each increment ports a v1 behavior and ends with a check against v1. Pieces with no v1 counterpart move to the phase whose feature needs them.

## Goals, non-goals, anti-goals

**Goals**
- `search` ranks like v1: dense + learned sparse + BM25, three-way RRF, cross-encoder rerank, top 8, measured on v1's 50 apd queries against v1's quality.
- `get_page` and the `groundly://` resource open what a citation points to, as in v1.
- The page shows a subject's source tree and opens a linked PDF at the cited page.
- `groundly search --explain` shows how each hit was ranked.

**Non-goals (moved, see the table at the end)**: named presets, the extraction/chunking split, `<folder>/.groundly/` configuration, the `retrieval.*` settings file, a second fusion strategy, model unload.

**Anti-goals**
- A ranking change nobody can see: every channel's contribution is visible through `--explain` and the bench numbers.
- `search` or `get_page` returning anything that is not verbatim indexed text with a citation.
- The material route serving a byte from outside a linked source, or following a symlink.

## Approaches

**What "checked against v1" means.** Three were considered: (A) port v1's unit tests with stub encoders; (B) the quality numbers, v1's 50 apd queries through v2 against v1's baseline; (C) side-by-side top-8 lists from v1 and v2. **Chosen: A in CI for every increment, plus B run at the retrieval increments** (the student's pick). A miss against v1's numbers is recorded, not blocking (the student's call). C fails on harmless chunking differences.

**Code shape for the channels.** Three were considered: (A) v1's shape, the store gains sparse and FTS5 search and one function fuses and reranks; (B) a channel interface that the three channels implement, with search orchestration in its own module outside `app.py`; (C) a strategy registry with profiles now. **Chosen: B** (the student's pick). A leaves Phase 5's extensibility diff carrying a refactor; C is the presets work moved to Phase 5.

## v1 behavior being ported

From `docs/architecture/retrieval.md` and `groundly/retrieval/vector.py` at `d4cc0fb`:

- Query → dense + sparse + BM25 → RRF (k = 60, ties broken by how many channels found the chunk) → `bge-reranker-v2-m3` over the fused top `max(12, k)` → top `k` (default 8).
- Dense: bge-m3 1024-d, exact KNN (sqlite-vec). Sparse: bge-m3's lexical weights from the same forward pass, stored as an inverted table; query with a `VALUES` CTE, falling back to `json_each` above 450 terms. BM25: SQLite FTS5 over chunk text, each query term double-quoted and joined with `OR`. Per-channel depth `CHANNEL_K` as in v1.
- Rerank on by default; off with `--no-rerank`. When off, hits are in RRF order.
- Engines: MLX on Apple Silicon, FlagEmbedding/torch elsewhere, within the tolerance in `docs/v1/tech-stack/tech-stack.md` (dense cosine ≥ 0.9997; sparse top-10 identical up to f16 near-ties; rerank top-5 identical as a set; reranker scores within 0.026 on search pools).
- `get_page(uri)` returns every chunk on that page in order; a URI without `#page` returns the whole material; past the end returns an empty list; a malformed URI is an error naming it. The resource returns the material's chunks grouped by page (`str(chunk.page)` for paginated files, `"unpaginated"` when `page` is `None`).
- `/s/{subject}/materials/{id}` served the stored PDF inline (`Content-Disposition: inline`, `nosniff`).

## Increments

Each one leaves a running system with its check passing.

### 1. `get_page` and the citation resource
- The RAG service gains a page read: chunks of one file, one page or all pages, in order, each with its revision.
- Core parses `groundly://<subject>/<source>/<relative-path>[#page=N]` (strict: known subject, valid source name, relative path by the existing rules, positive page), checks the material in `subject.db`, asks the RAG service, and marks chunks `stale` and `available` by the same rules as search hits.
- MCP: `get_page(uri)` and the resource template `groundly://{subject}/{source}/{path*}` (grouped by `str(chunk.page)`, or `"unpaginated"` when `page` is `None`; raises `ResourceError` on domain errors). HTTP: a read route the CLI and page can use.
- Core's modules reach each other only through their package API. `retrieval`, `indexing` and `jobs` each declare the narrow port they need from `subjects` (`MaterialCatalog`, `SourceCatalog`, `SubjectGate`), which one `subjects` class (`SubjectCatalog`) implements; one import-linter contract per module enforces it; `RagUnavailable`, `RagFailed` and `IndexNotBuilt` move to `infra/workers.py` as their single home (dropped from `retrieval/__init__.py`, test imports updated). `get_page` reads the catalog through `MaterialCatalog`.
- **Check:** v1's `test_get_page_round_trips_a_search_uri` intent: search, open the hit's URI, its text is on that page; neighbour page; past the end; a malformed URI names the fault; the existing suite passes (with the 5 test files' worker-error imports updated to `infra.workers`) and each new import contract fails on a deliberate cross-module import.

### 2. Channel seam and `--explain`, dense only
- Search moves out of `app.py` into a retrieval module. A `Channel` takes an encoded query (text, dense vector, sparse weights) and a depth and returns chunk ids in rank order. Dense is the first implementation. Fusion is a plain function; reranking sits behind a protocol like `Embedder`.
- `explain` on the search request returns per hit: each channel's rank (or none), the fused score and rank, and the rerank score when reranked. HTTP and CLI only (`groundly search --explain`); MCP `search` output is unchanged and its pinned surface stays pinned.
- The MLX/torch dense tolerance tests are ported.
- **Check:** rankings identical to before the move on the fixture corpus; `--explain` values equal what the channel computed; bench B run dense-only and recorded, so any gap to v1 shows before the other channels land.

### 3. Sparse channel and RRF
- The embedder keeps bge-m3's sparse weights instead of discarding them. `index.db` gains the inverted table (schema 4); an older index rebuilds on the next index run, as today.
- Two-way RRF as in v1. The sparse tolerance tests are ported.
- **Check:** v1's sparse and RRF unit tests (stub encoders); bench B run and recorded.

### 4. BM25 channel
- FTS5 table over chunk text (v1's definition and query escaping); three-way RRF with v1's tie-break.
- **Check:** v1's BM25 tests including query escaping; bench B run and recorded.

### 5. Reranking
- `bge-reranker-v2-m3` in the RAG service, MLX or FlagEmbedding as for bge-m3, loaded lazily. `rerank` on the search request (default on); `groundly search --no-rerank`. The question gate's own fixed profile (Phase 6) does not depend on this flag.
- The reranker tolerance tests are ported.
- **Check:** v1's rerank tests (pool size, order kept when off); bench B run and recorded next to v1's numbers: `hit_within1@8` (v1 0.98), `hit_exact@8`, `mrr_within1@8`, search p50/p95 and peak RSS. A gap is recorded with its cause as found through `--explain` and the dense-only run; it does not block the increment.

### 6. Subject page and material view
- `/s/{subject}`: the source tree (sources → folders → files with pages, outcome, availability), from the same query as MCP `outline`.
- The material route serves a linked PDF inline: any known material row of that subject (regardless of index status or stored availability) whose file resolves inside its source root without following symlinks at any component and starts with `%PDF-`, streaming with `Content-Length` from `fstat` and `nosniff` (HTTP `Range` / `206` deferred to Phase 9 / Tailscale). Search hits and tree entries link to it with `#page=N`.
- **Check:** the page opens the cited page; a symlink, an escaping path, an unknown material or a non-PDF is a 404 naming nothing outside the subject.

## Bench B

A v2 harness under `bench/retrieval/` drives the product the way a student does: a throwaway `GROUNDLY_HOME`, `bench/reference/apd-materials/` linked and indexed through the running server, the 50 queries in `bench/retrieval/queries/apd.json` through the Python client. It reports the metrics in [baseline.md](../../v2/baseline.md). It runs on the student's machine only (real models, gitignored corpus); its results go to `bench/results/` (never committed) and the numbers that close increment 5 go into this spec's acceptance note.

## Acceptance

1. Increments 1–6 merged, each with its check passing.
2. Bench B after increment 5 recorded against v1's baseline, with the cause of any gap. Phase 10 judges v2 against v1; Phase 3 only measures.
3. Parity matrix: `get_page`, the `groundly://` resource, `/s/{subject}`, `/s/{subject}/materials/{id}` and `schema upgrades` carry their v2 tests (the high-risk table names v1 tests only; v1's `get_page` round-trip intent is ported in increment 1, the stalled-page test already is).

## Moved out of this phase

| Piece | To | Why |
|---|---|---|
| Named presets beyond the channel set | 5 | The second fusion strategy is the first thing that needs a choice of preset |
| Extraction/chunking split | 5 | The granite and MinerU adapters need it; no v1 behavior to check it against |
| `<folder>/.groundly/` config and ignore | 5 | A folder's settings are mostly OCR choices, which land with the OCR adapters |
| `retrieval.top_k` / `retrieval.rerank` in `config.toml` | 9 | v2 has no settings file yet; it arrives with `groundly config` |
| Fusion as a swappable seam | 5 | It gets its interface with its second implementation |
| Search filters by source, folder or file (Phase 2 said "filters in Phase 3") | later | v1 never exposed one; chunks already carry source and path, so a filter is a `WHERE` clause on the existing tables, not a redo |
| Review items without a v1 behavior (availability projections, scalable progress reads) | later | No v1 behavior to check; performance work |

## Left to the builder

- Exact routes, DTO field names and the `explain` record's shape, within the contracts rules.
- How bench B maps v1's flat `file` names to v2's source + relative path.
- Table layouts for the sparse and FTS5 indexes (increments 3 and 4 use schema 4 and schema 5, with the schema-upgrade parity test written against `SCHEMA_VERSION - 1`).

## Calls made while writing this down

- **`schema upgrades` closes as `redesigned`:** derived data (`index.db`) rebuilds from empty on a schema bump, as the architecture spec's clean baseline says; its test indexes on schema 3, bumps, and checks search is refused by name and the next index run rebuilds it. No v1-style in-place migration machinery.
- **Filters wait** (table above): the student's rule, a v1 behavior per increment, leaves them out.
- **Dense-only bench run in increment 2**, so a gap to v1 is found before three channels hide its cause.
- Module names inside `groundly_rag` (the review's suggested layout is a direction, not a requirement; no empty packages).

## Bench record

| increment | hit_exact@8 | hit_within1@8 | mrr_within1@8 | p50 ms | p95 ms | index s | peak RSS MB |
|---|---|---|---|---|---|---|---|
| v1 baseline (`d4cc0fb`) | 0.940 | 0.980 | 0.835 | 920 | 1304 | 259.5 | 3649 |
| 2 (dense-only) | 0.980 | 0.980 | 0.771 | 37.7 | 42.4 | 425.7 | 2967 |
| 3 (dense + sparse) | 0.920 | 0.940 | 0.690 | 83.9 | 119.1 | 2154.9 | 2484 |
| 4 (dense + sparse + bm25) | 0.920 | 0.960 | 0.707 | 28.3 | 33.9 | 253.4 | 3526 |
| 5 (rerank) | 0.940 | 0.980 | 0.835 | 623.6 | 875.5 | 234.9 | 4272 |
| 5 (rerank-off) | 0.920 | 0.960 | 0.707 | 28.2 | 31.8 | 239.8 | 3910 |

No gap remains between increment 5 (`rerank`) and v1's baseline (`hit_exact@8` 0.940, `hit_within1@8` 0.980, `mrr_within1@8` 0.835).

## Acceptance note

Phase 3 is accepted (2026-12-13):

- **Increments 1–6 verified:** All six increments (`get_page` and `groundly://` citation resource, channel seam and `--explain`, learned sparse channel + RRF, BM25 FTS5 channel, `bge-reranker-v2-m3` cross-encoder rerank + `--no-rerank`, and `/s/{subject}` source tree + inline PDF material route) are implemented and verified by unit, integration, security, CLI, relay, and slow end-to-end acceptance tests (`tests/e2e/test_acceptance.py` tests 1–10).
- **Final bench vs v1 baseline (`d4cc0fb`):**
  - Increment 5 (`rerank`): `hit_exact@8` **0.940** (v1 0.940), `hit_within1@8` **0.980** (v1 0.980), `mrr_within1@8` **0.835** (v1 0.835) — **zero quality gap** against v1's baseline.
  - Query latency and indexing wall time improved vs v1: search p50 **623.6 ms** / p95 **875.5 ms** (vs v1 920 ms / 1304 ms) and indexing wall time **234.9 s** (vs v1 259.5 s). Peak RSS was **4272 MB** (vs v1 3649 MB; both `bge-m3` and `bge-reranker-v2-m3` stay resident until Phase 4 adds idle model unload).
- **Intermediate gaps recorded in the progression:**
  - Increment 2 (`dense-only`): `hit_exact@8` 0.980, `hit_within1@8` 0.980, `mrr_within1@8` 0.771 (−0.064 MRR without lexical channels and reranking).
  - Increment 3 (`dense + sparse`): `hit_exact@8` 0.920, `hit_within1@8` 0.940, `mrr_within1@8` 0.690 (−0.020 exact, −0.040 within-1, −0.145 MRR prior to BM25, reranking, and the increment 4 sparse query optimization).
  - Increment 4 (`dense + sparse + bm25`) and Increment 5 (`rerank-off`): `hit_exact@8` 0.920, `hit_within1@8` 0.960, `mrr_within1@8` 0.707 (−0.020 exact, −0.020 within-1, −0.128 MRR without cross-encoder reranking; enabling `bge-reranker-v2-m3` over the top-12 RRF pool closes every retrieval metric to v1 parity).
- **Parity matrix:** All Phase 3 rows in `docs/v2/parity.md` (`get_page` → `ported`, `groundly://{subject}/{filename}` → `redesigned`, `/s/{subject}` → `redesigned`, `/s/{subject}/materials/{id}` → `redesigned`, `schema upgrades` → `redesigned`) carry their decisions and v2 test references, verified by `tests/architecture/test_parity_matrix.py`.
