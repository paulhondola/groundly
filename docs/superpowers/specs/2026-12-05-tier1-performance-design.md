# Performance Design — Storage v4, MLX Vocab mmap & Micro-Batching, Pool=12, Worker Footprint

Date: 2026-12-05 · Status: design, awaiting review · Becomes **Decision 61** (`/decision`, amending Decisions 48, 49, and 56) when implemented.

## Intent

Cut search, gate, and indexing latency and reduce resident/peak memory footprint across three independent subsystems without changing any embedding pin, breaking single-file `.groundly` portability, or adding native build chains. Every change below is backed by measurements on an Apple M1 Pro (16 GB) against real local Groundly stores (`apd` at 1,231 chunks, `pm` at 30 benchmark queries, `pi` at 13,686 chunks / 1.36M `sparse_terms`, and `groundly` at 55,094 chunks / 3.82M `sparse_terms`):

| Workload | Baseline | Target | Measured Spike Result |
|---|---|---|---|
| `store.db` `sparse_search` (`pi`, 13.7k chunks) | `22.8 ms` p50 (`43.0 ms` p95), `132.3 MB` | `WITHOUT ROWID` PK `(token_id, chunk_id)` + `VALUES` CTE | **`3.28 ms` p50** (`6.2 ms` p95, **`7.0×` faster**), **`112.8 MB`** (`-14.8%`) |
| `VectorRetriever.retrieve` SQLite overhead (`apd`, 1.2k) | `12.6 ms` p50 (`4×` open + `sqlite_vec.load`) | 1 reused connection per call | **`5.13 ms` p50** (`-5.2 ms` open/PRAGMA churn) |
| `submit_questions` gate (50 questions) | `1.96 s` (50× `encode([q])`) | 1 packed `retrieve_many` call | **`0.48 s`** (**`4.1×` faster**) |
| Single `search` (`apd`, rerank ON) | `1,275 ms` p50 (`pool=20`) | Padded `[B, L_max]` micro-batches (`B=4`) + `RERANK_POOL=12` | **`834.4 ms` p50** (`-34.6%`, `mrr@8` `0.793 → 0.810` `apd`, `0.772 → 0.789` `pm`) |
| `submit_tree` gate rerank (50 nodes) | `52.7 s` (`pool=20`, packed `[1, N]`) | Sorted padded `[B, L_max]` (`B=8`) + `GATE_RERANK_POOL=12` | **`29.42 s`** (**`-44.2%`**; `-12.2%` from padding, `-36.7%` from `pool=12`) |
| MLX Metal cache & vocab tables (`CACHE_LIMIT_BYTES` + `mmap`) | `2,165.9 MB` active weights, `1,024.9 MB` cache, `4,331.7 MB` load peak | `256 MiB` cache + direct `.safetensors` `np.memmap` vocab + `f16` reranker cache | **`1,189.3 MB` active (`-976.6 MB`)**, **`1,189.3 MB` load peak (`-72.5%`)**, **`-768 MB` cache**, **`0.53 s` reranker load (`3.4×` faster)**, `0.0` bit-diff |
| Extraction worker tokenizer (`extract_worker.py`) | `AutoTokenizer`: `4.30 s`, `+682.4 MB` RSS | Direct Rust `tokenizers.Tokenizer` + `BaseTokenizer` | **`0.50 s` (`8.7×` faster)**, **`+423.8 MB` (`-258.6 MB` RSS)** |
| Docling PDF batching (`Curs 2`, 36 pages) | `PAGE_BATCH=16` keeping `first` alive (`12.72 s`) | `PAGE_BATCH=32` + `del first` | **`11.26 s` (`-11.5%`)**, `2,321 → 1,841 MB` (`-480 MB`) |

## Goals

- **Slice 1 (Storage v4 & single-connection `pool=12` retrieval):** Migrate `sparse_terms` to `WITHOUT ROWID` (`STORE_USER_VERSION = 4`), rewrite `sparse_search` using a `VALUES` CTE without an unconditional `JOIN chunks`, lower `RERANK_POOL = 12` (guarding `top_k > rerank_pool` and `rerank=False`), and batch multi-query retrieval over one `SubjectStore.open()` connection in `VectorRetriever.retrieve_many()`.
- **Slice 2 (MLX vocab `mmap`, `f16` reranker conversion, padded reranker & batched `pool=12` gates):** Keep `embeddings.word_embeddings.weight` out of Metal buffers via zero-copy `np.memmap` directly into `model.safetensors`, convert `bge-reranker-v2-m3` to `f16` safetensors in a child process (zero `torch`), lower `CACHE_LIMIT_BYTES` to `256 MiB`, vectorize `MlxBgeM3` sparse post-processing, switch `MlxReranker` to length-sorted padded `[B, L_max]` micro-batches, and batch `submit_tree` (`GATE_RERANK_POOL = 12`) and `submit_questions` through `retrieve_many()`.
- **Slice 3 (Extraction worker footprint & batching):** Replace `transformers.AutoTokenizer` with direct `tokenizers.Tokenizer` (`BaseTokenizer` for `HybridChunker`, `.rstrip()` offset wrapper for plain text), raise `PAGE_BATCH` to `32`, and drop `first` immediately after yielding batch 1.
- Preserve every public CLI/MCP contract, Decision 48's engine tolerance (`dense cosine ≥ 0.9997`, `sparse top-10 ≤ 1.1e-3`, `rerank top-5` set match, `max_logit_diff ≤ 0.026`), and single-file `.groundly` bundle compatibility.

## Non-Goals (Evaluated and Rejected in Spikes)

- **Adopting `pyturso` (`0.8.4`) or `libsql` (`0.1.11`):**
  - `pyturso` opened connections fast (`0.068 ms`) and ran Tantivy BM25 in `0.717 ms` (at `0.853` top-20 overlap with FTS5, which would require re-validating retrieval benchmarks), **but** regressed on Groundly's primary bottlenecks: `2.2–2.6×` slower dense KNN (`27.4 ms` at 13.7k / `122.0 ms` at 55.1k vs `sqlite-vec` `12.4 / 46.2 ms`), `1.6–2.6×` slower relational joins (`list_materials`, `outline`, `tree`), `+51%` higher cold-query RSS (`58.5 vs 38.8 MB`), `3.5×` ingestion RSS delta (`+296.8 vs +85.3 MB`), and `+37%` larger `pi` DB (`161.8 vs 118.1 MB`) because `CREATE INDEX on WITHOUT ROWID tables is not supported`. It also hit an experimental `multiprocess_wal` `database is locked` self-deadlock on single transactions over ~900k indexed rows and a `-tshm` same-process reopen error after directory deletion.
  - `libsql` (`0.1.11`) has no Python 3.14 wheel (stops at `cp313`), lacks `Row` dict indexing, and its `libsql_vector_idx` DiskANN build exceeded `180 s` with a `2.0 GB` WAL at 13.7k vectors (a 2k `F16_BLOB` sample still took `42.6 s` and `420.3 MB` peak WAL).
- **Custom `PyO3`/Rust search or OCR crates:** At 1k–14k chunks, fixed SQLite runs in `5–25 ms` (and ~`65–85 ms` at 55k); only multi-hundred-thousand-chunk unreranked search would justify a `maturin` wheel matrix. RapidOCR (`onnxruntime`), PDF rendering (`pypdfium2`), and tokenization (`tokenizers`) already execute in native C++/Rust.
- **MLX 8-bit quantization:** Full int8 (`Q2`, `group_size=64, bits=8`) halved active weights (`2,166 → 1,167 MB`) but broke Decision 48 (`dense_cos_min = 0.99952 < 0.9997`, `48/50` rerank top-5 sets, `max_logit_diff = 0.194`, `-9%` slower). Embedding-table-only int8 (`Q1`) saved `458 MB` with `cos_min = 0.99973` and `50/50` rerank top-5 sets, but its `sparse_top10_max_diff = 0.00354` and `rerank_max_logit_diff = 0.0273` exceeded Decision 48's tolerances and is strictly dominated by bit-exact `.safetensors` `np.memmap` (`-976.6 MB` active GPU weights, `0.0` diff).
- **RapidOCR CoreML EP (`use_coreml=True`):** Measured `1.78×` slower (`22.59 s` vs `12.72 s` on 36 pages) due to dynamic crop shape dispatch.
- **Pipelined extraction + embedding (`prefetch` queue) in `IngestionPipeline`:** Measured on 5 `apd` lecture PDFs (97 pages, 99 chunks): Docling extraction dominated embedding `10:1` (`41.37 s` vs `4.25 s`), so 1-file prefetch saved only `14.2%` wall time (`46.23 → 39.65 s`) while spiking concurrent parent+worker RSS by `+1,040 MB` (`2,114 → 3,154 MB`) because Metal embedding and child OCR peaked simultaneously.
- **Changing `pyproject.toml` dependency pins or the Linux/Windows `FlagEmbedding`/`torch` backend.**

## Anti-Goals (Failure Even If Tests Pass)

- Holding an open SQLite connection while `embedder.encode` or `reranker.compute_score` runs (pins WAL snapshots across slow GPU passes).
- Truncating `top_k > RERANK_POOL` when slicing fused RRF candidates (`submit_questions` uses `rerank=False, top_k=20`, and `search(..., k=15)` may request `> 12` hits).
- Importing `torch` in either the parent or child process during `bge-reranker-v2-m3` safetensors conversion, or mutating `~/.groundly/models/bge-m3-<rev>/model.safetensors` schema (both models use raw `safetensors` byte offsets cleanly).
- Loading or calling the embedder/reranker when structural validation or chunk-ID resolution rejects every item (`_NoModel` / `_Forbidden` contract).
- Altering stored `bge-m3` embeddings (`MlxBgeM3` must stay bit-identical to the shipped packed forward) or breaking plain-text verbatim chunking (`"".join(chunks) == source.rstrip()`).
- Running `VACUUM` inside `store.connect()` (rewrites hundreds of MB on first read).

## Constraints & Approaches Considered

Groundly enforces one-way layering (`clients -> agents | retrieval | ingestion -> llm | core`): SQL lives in `core/store.py`, RRF lives in `retrieval/vector.py`, and gates live in `agents/`.

1. **Stateless `SubjectStore.open()` + `VectorRetriever.retrieve_many()` + `store.db` v4 (chosen).** `SubjectStore` remains stateless across calls (safe under FastMCP's threadpool). Read methods take an optional `conn=None`, and `retrieve_many()` opens one `store.open()` handle for all channel queries + deduplicated `chunk_details`, closing it before reranking. `store.db` upgrades in place to `user_version = 4`.
2. **Thread-local / cached SQLite connections on `SubjectStore` with 1-by-1 gate loops (rejected).** Avoids `sqlite_vec.load()` overhead, **but** forfeits the `4.1×` packed query embedding win in `submit_questions`, forfeits batched reranking and deduplicated `chunk_details` in `submit_tree`, and risks leaking open file descriptors across short-lived `SubjectStore(path)` instances.
3. **Keep `store.db` v3 + in-memory Python CSR sparse index (rejected).** Adds 30–100 MB RAM per active subject, introduces cross-process cache invalidation between CLI `index`/`remove` and `groundly start`, and saves 0 MB in exported `.groundly` bundles.

---

## Detailed Design

### Slice 1 — Storage v4 (`WITHOUT ROWID`) & Single-Connection Retrieval

**Files:** `groundly/core/store.py`, `groundly/core/bundle.py`, `groundly/retrieval/vector.py`

1. **`store.db` schema v4 (`groundly/core/store.py`):**
   - Bump `STORE_USER_VERSION = 4`.
   - In `_BASE_SCHEMA`, replace `sparse_terms` + `idx_sparse_token` with:
     ```sql
     CREATE TABLE sparse_terms (
         token_id INTEGER NOT NULL,
         chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
         weight REAL NOT NULL,
         PRIMARY KEY (token_id, chunk_id)
     ) WITHOUT ROWID;
     CREATE INDEX idx_sparse_chunk ON sparse_terms(chunk_id);
     ```
     The `WITHOUT ROWID` primary key `(token_id, chunk_id)` serves as a single covering B-tree (`token_id -> chunk_id, weight`), eliminating both the rowid B-tree and `idx_sparse_token` while keeping `idx_sparse_chunk` so `remove_material`'s FK cascade stays $O(\text{deleted postings})$.
   - **In-place upgrade (`v1/v2/v3 -> v4`):** Inside `_upgrade(conn)` (`BEGIN IMMEDIATE` under `UPGRADE_BUSY_TIMEOUT_MS`), after existing `< 3` steps complete, any store with `0 < version < 4` runs `_SPARSE_REBUILD`:
     1. `CREATE TEMP TABLE upgrade_sparse AS SELECT st.token_id AS token_id, st.chunk_id AS chunk_id, MAX(st.weight) AS weight FROM sparse_terms st JOIN chunks c ON c.id = st.chunk_id WHERE st.token_id IS NOT NULL AND st.weight IS NOT NULL GROUP BY st.token_id, st.chunk_id` (drops orphan rows and deduplicates any repeated `(token_id, chunk_id)` pairs from an older unchecked store).
     2. `DROP TABLE sparse_terms`, recreate v4 `sparse_terms` and `idx_sparse_chunk`, `INSERT INTO sparse_terms (token_id, chunk_id, weight) SELECT token_id, chunk_id, weight FROM temp.upgrade_sparse`, `DROP TABLE temp.upgrade_sparse`, and `PRAGMA user_version = 4`.
   - **`connect()` error mapping & bundles (`groundly/core/store.py`, `groundly/core/bundle.py`):** Catch `sqlite3.IntegrityError` alongside `sqlite3.OperationalError` (`SQLITE_ERROR`) during `_upgrade` and raise `SchemaUpgradeError` so `bundle.check_store_shape()` reports damaged older bundles as `BundleError`. `FORMAT_VERSION` in `manifest.py` is unchanged: older Groundly versions refuse v4 stores via `user_version > STORE_USER_VERSION`.

2. **Optimized `sparse_search` & optional `conn` (`groundly/core/store.py`):**
   - Expose `open()` as the public context manager on `SubjectStore` (retaining `_open` as an alias if internal callers or tests reference it).
   - Add `conn: sqlite3.Connection | None = None` to `dense_search`, `sparse_search`, `bm25_search`, and `chunk_details`; each uses `nullcontext(conn)` when provided and `self.open()` otherwise.
   - Rewrite `sparse_search`: when `0 < len(weights) <= 450` (each term binds 2 parameters, safely inside SQLite's bind limit), build `WITH qw(token_id, val) AS (VALUES (?,?),...)`:
     - When `material_id is None`: query `FROM sparse_terms st JOIN qw ON qw.token_id = st.token_id GROUP BY st.chunk_id ORDER BY score DESC LIMIT ?` (no `JOIN chunks`).
     - When `material_id is not None`: add `JOIN chunks c ON c.id = st.chunk_id WHERE c.material_id = ?`.
     - Fall back to `json_each(?)` only if `len(weights) > 450`.

3. **Batched single-connection `VectorRetriever.retrieve_many` & `RERANK_POOL = 12` (`groundly/retrieval/vector.py`):**
   - Lower `RERANK_POOL = 12` (down from `20`). Measured on both retrieval benchmark corpora (`apd` 50 queries, `pm` 30 queries): preserves exact `hit_exact@8` (`0.80` / `0.70`) and `hit_within1@8` (`0.98` / `0.867`) while improving `mrr_within1@8` (`0.793 → 0.810` on `apd`, `0.772 → 0.789` on `pm`) and cutting single-search p50 (`1,222 → 834 ms`, `-31.7%`).
   - Add `retrieve_many(self, queries: list[str], material_id: int | None = None) -> list[list[Hit]]`:
     1. If `not queries`: return `[]`.
     2. Encode all queries once: `dense_vecs, sparse_vecs = self.embedder.encode(queries)`.
     3. Compute `pool = max(self.rerank_pool, self.top_k) if self.rerank else self.top_k` so callers passing `top_k > rerank_pool` or `rerank=False, top_k=VERIFY_TOP_K` never truncate candidates, while `rerank=False, top_k=8` resolves only 8 chunk rows. Open **one** connection (`self.store.open()` if `hasattr(self.store, "open")` else `nullcontext(None)` — keeps lightweight stub stores working in tests), run `dense_search`, `sparse_search`, `bm25_search`, and `rrf(...)[:pool]` per query, fetch `chunk_details` once for the deduplicated union of all fused IDs across queries, and **exit the `with` block (closing `conn`) before reranking**.
     4. If `self.rerank`: collect all `(query, details[cid]["text"])` pairs across every query that had live fused candidates, run **one** `self.reranker.compute_score(all_pairs)` call (only if `all_pairs` is non-empty), slice scores back per query, sort descending, and build up to `self.top_k` `Hit`s per query. If `not self.rerank`: rank by fused RRF score as today.
   - `retrieve(self, query: str, material_id: int | None = None) -> list[Hit]` delegates to `self.retrieve_many([query], material_id=material_id)[0]`.

---

### Slice 2 — MLX Vocab `mmap`, `f16` Reranker Conversion, Padded Reranker & Batched `pool=12` Gates

**Files:** `groundly/llm/convert.py`, `groundly/llm/mlx_xlmr.py`, `groundly/llm/rerank.py`, `groundly/cli/models.py`, `groundly/agents/topics.py`, `groundly/agents/verifier.py`

1. **Direct `.safetensors` `np.memmap` vocab & `f16` reranker conversion (`groundly/llm/convert.py`, `groundly/llm/mlx_xlmr.py`, `groundly/llm/rerank.py`, `groundly/cli/models.py`):**
   - Keep `embeddings.word_embeddings.weight` (`250,002 × 1,024`, `488.3 MB` in `f16` per model) out of wired Metal GPU buffers by reading its byte offset directly from the `.safetensors` 8-byte little-endian header + JSON metadata (`_mmap_word_embeddings` via `np.memmap`), excluding that key from `mx.load()`'s lazy dictionary before `mx.eval(list(w.values()))` in `_load()`, and slicing per pass via `_gather_words` (`mx.array(np.asarray(word_emb[np.asarray(ids, dtype=np.int32)], dtype=np.float16))` for `np.ndarray`, or `word_emb[mx.array(ids)]` when unit tests pass an `mx.array`). Stored vectors and reranker scores remain `0.0` bit-identical.
   - Because Hugging Face ships `BAAI/bge-reranker-v2-m3/model.safetensors` in `F32` (`2,165.9 MB`), add `reranker_converted_dir(revision)` (`groundly_home() / "models" / f"bge-reranker-v2-m3-{revision}"`) and `ensure_reranker_converted(snapshot, revision)` in `convert.py` sharing the atomic temp-dir rename helper `_run_convert`. Its `--reranker` child entrypoint streams tensors with `safetensors.safe_open(..., framework="np")` (skipping `*.position_ids`), casts each to `np.float16`, and writes `out / "model.safetensors"` via `safetensors.numpy.save_file` with **zero `torch` import** in parent or child (`~5.6 s` one-time conversion, cutting reranker cold load `1.79 → 0.53 s` and Metal load peak `4,331.7 → 1,189.3 MB`).
   - Update `MlxReranker.__init__(self, model_dir: Path, tokenizer_json: Path | None = None)` to accept a converted directory plus snapshot `tokenizer.json` (defaulting to `model_dir / "tokenizer.json"`), wire `BgeReranker._build()` in `rerank.py` through `ensure_reranker_converted(local, RERANKER_HF_REVISION)`, and update `groundly models install` / `uninstall` in `groundly/cli/models.py` to convert/clean up both models' converted weights when present.

2. **MLX Metal cache & vectorized sparse extraction (`groundly/llm/mlx_xlmr.py`):**
   - Lower `CACHE_LIMIT_BYTES = 1 << 28` (`256 MiB`, down from `1 << 30`).
   - Derive encoder layer count once at load (`self._layers`) or once in `forward` without scanning keys redundantly, while keeping `forward` + consecutive `pack_groups(PACK_TOKENS = 1024)` unchanged for `MlxBgeM3` so stored embeddings remain bit-identical.
   - In `MlxBgeM3.encode`, filter each sequence's sparse weights with NumPy masking:
     `mask = (seg_sp > 0.0) & (seg_ids > 3)` (`SPECIAL_IDS = {0, 1, 2, 3}`), building `{tid: max}` only over surviving non-special tokens.

2. **Length-sorted padded micro-batches in `MlxReranker` (`groundly/llm/mlx_xlmr.py`):**
   - Add `forward_padded(weights: dict, ids_batch: list[list[int]], heads: int = 16)`:
     - Pads sequences in `ids_batch` to `[B, L_max]` using `<pad> = 1`, computes `valid = ar < lens[:, None]`, `pos = mx.where(valid, ar + 2, 1)`, and key-padding mask `mask = valid[:, None, None, :]` (clamped by position-embedding table length since `RERANK_MAX_TOKENS = 512`).
     - Runs the 24 XLM-R layers over `[B, heads, L_max, head_dim]` and returns CLS states `x[:, 0, :]`.
   - Add `RERANK_SEARCH_BATCH = 4` (for single-search `<= 32` pairs) and `RERANK_GATE_BATCH = 8` (for `> 32` pairs).
   - In `MlxReranker.compute_score(pairs, batch_size=1)`:
     - Return `[]` immediately if `not pairs`.
     - Pre-encode unique queries once via `self._tok.encode_batch(unique_queries, add_special_tokens=False)` (truncated to `RERANK_QUERY_MAX_TOKENS`) and all passages in one `encode_batch(passages, add_special_tokens=False)` call, building `[CLS_ID, *q_ids, SEP_ID, SEP_ID, *p_ids, SEP_ID]` per pair.
     - Sort pair indices by encoded token length, slice into micro-batches of `RERANK_SEARCH_BATCH` or `RERANK_GATE_BATCH`, run `forward_padded` + `classifier.dense` + `classifier.out_proj` under `_FORWARD_LOCK`, and scatter scores back into the caller's original order.

3. **Batched topic (`GATE_RERANK_POOL = 12`) & question gates (`groundly/agents/topics.py`, `groundly/agents/verifier.py`):**
   - **`submit_tree` (`groundly/agents/topics.py`):** Lower `GATE_RERANK_POOL = 12` (down from `20`). After `_structural_rejections` passes, flatten all nodes in depth-first pre-order (`title + "\n" + summary`), run **one** `retriever.retrieve_many(queries)` call when `queries` is non-empty (skipping `retriever` when `tree` is empty so `replace_tree([])` still runs without touching models), keeping `reranker.calls == 1` and leaving zero DB connections open during GPU work, and walk the flattened results back in exact tree order to build `TopicWrite` objects and `below_relevance_cutoff` rejections.
   - **`submit_questions` (`groundly/agents/verifier.py`):** Split evaluation into two passes so structural or missing-chunk failures never touch the embedder:
     - **Pass 1 (no model):** Validate `_structure(raw)` per question; reject items whose stem already matches `stored_stems` (`duplicate_question`) or when `stored >= MAX_QUESTIONS_PER_TOPIC` (`bank_full`). Collect the union of `chunk_ids` across remaining valid candidates, resolve them in **one** `store.chunk_details` call, and reject any candidate with missing `chunk_ids` (`not_answerable_from_chunks`). If no candidates survive, return immediately without touching `retriever`.
     - **Pass 2 (one batched retrieve):** Run `retriever.retrieve_many([_retrieval_text(q) for _, q in candidates])`, then loop through `(index, q, hits)` in original submission order applying intra-batch `stems` duplicate checks, `stored + len(passed) >= MAX_QUESTIONS_PER_TOPIC`, and `set(q.chunk_ids) & {h.chunk_id for h in hits}` before `store.add_questions`.

---

### Slice 3 — Extraction Worker Footprint & Batching

**Files:** `groundly/ingestion/extract_worker.py`

1. **Direct Rust `tokenizers.Tokenizer` (`-259 MB` RSS, `-3.8 s` startup):**
   - Replace `from transformers import AutoTokenizer` in `_bge_m3_tokenizer()` with `huggingface_hub.hf_hub_download(EMBEDDING_MODEL, "tokenizer.json", revision=HF_REVISION)` + `tokenizers.Tokenizer.from_file(...)` (`no_truncation()`, `no_padding()`).
   - Return a thin `_BgeM3Tokenizer` wrapper exposing:
     - `raw`: the underlying `tokenizers.Tokenizer` instance.
     - `__call__(self, text: str, add_special_tokens: bool = False, return_offsets_mapping: bool = False) -> dict`: returns `{"offset_mapping": self.raw.encode(text.rstrip(), add_special_tokens=add_special_tokens).offsets}` (`text.rstrip()` matches `AutoTokenizer`'s trailing-whitespace handling so plain-text slicing keeps `"".join(chunks) == source.rstrip()`, while existing `_WhitespaceTokenizer` / lambda monkeypatches on `_bge_m3_tokenizer` in `test_extract_worker.py` and `test_mcp_server.py` continue working untouched).
   - In `_chunker()`, replace `HuggingFaceTokenizer` with a minimal `docling_core.transforms.chunker.tokenizer.base.BaseTokenizer` subclass (`_RustDoclingTokenizer`) wrapping `tok.raw` (`count_tokens` via `len(self.tok.encode(text, add_special_tokens=False).ids)`, `get_max_tokens`, `get_tokenizer`). Plain-text and notebook-less runs no longer import `transformers` or `torch`.

2. **`PAGE_BATCH = 32` & release `first` batch (`groundly/ingestion/extract_worker.py`):**
   - Raise `PAGE_BATCH = 32` (halving per-PDF batch conversions; note that under the default `300 s` `ingestion.timeout_seconds`, worst-case per-page budget is `~9.4 s/page`).
   - In `docling_pages()`, delete `first` (`del first`) immediately after `yield from split(first, 1, PAGE_BATCH)` so batch 1's `ConversionResult` and rendered page images are freed before batch 2 converts.

---

### Documentation & Architecture Rules (`/decision`)

When implementing these slices, record **Decision 60** in the same change set across:
- `docs/groundly-spec.md` (§4 component table & §7 Decision 60, amending Decisions 48, 49, and 56 — including the `pyturso 0.8.4` / `libsql 0.1.11` and `IngestionPipeline` prefetch spike findings).
- `docs/tech-stack/tech-stack.md` (MLX `256 MiB` cache, `.safetensors` `np.memmap` vocab, `f16` reranker conversion, padded reranker, `WITHOUT ROWID` `sparse_terms` & Turso/libsql findings, `PAGE_BATCH = 32` + direct `tokenizers`).
- `docs/architecture/data-model.md` (`store.db` schema v4 `WITHOUT ROWID` `sparse_terms`, `v1/v2/v3 → v4` in-place upgrade).
- `docs/architecture/retrieval.md` (rerank over fused top-12).
- `docs/architecture/agents.md` (batched `submit_tree` at `GATE_RERANK_POOL = 12`).
- `.claude/rules/architecture.md` (v4 schema upgrade, `PAGE_BATCH = 32`, both models converted to safetensors on Apple Silicon).
- Run `graphify update .` after code edits.

---

## Acceptance Criteria & Verification

1. **Storage v4 & upgrade (`tests/core/test_store.py`, `tests/core/test_bundle.py`):**
   - Fresh `create_store` produces `PRAGMA user_version == 4` and `WITHOUT ROWID` `sparse_terms` with `idx_sparse_chunk` and no `idx_sparse_token`.
   - Opening a seeded v1, v2, or v3 `store.db` upgrades it to v4 in one transaction, drops orphan `sparse_terms` rows, deduplicates duplicate `(token_id, chunk_id)` rows via `MAX(weight)`, and preserves `dense_search`, `sparse_search`, `bm25_search`, and `remove_material` cascade behavior.
   - `bundle.check_store_shape` still rejects hostile/malformed pre-v4 bundles (including `IntegrityError` during upgrade) as `BundleError`, and `store.db` exports and imports cleanly with `FORMAT_VERSION` unchanged.
   - `sparse_search` produces identical rankings for both `material_id=None` (`VALUES` CTE, no `JOIN chunks`), `material_id=<id>`, and `len(weights) > 450` (`json_each` fallback).
2. **Single-connection `retrieve_many` & `RERANK_POOL = 12` (`tests/retrieval/test_retrieval_vector.py`):**
   - `RERANK_POOL == 12`, `VectorRetriever.retrieve_many` opens `store.open()` exactly **once** across $N$ queries and closes it before `reranker.compute_score` runs, and `rerank=False, top_k=20` or `rerank=True, top_k=15` never truncates below `top_k`.
3. **MLX vocab `mmap`, `f16` reranker cache, micro-batching & gates (`tests/llm/`, `tests/cli/test_cli_models.py`, `tests/agents/`):**
   - `ensure_reranker_converted` produces atomic `f16` `model.safetensors` (stripping `position_ids`, no `torch` in caller or child), `BgeReranker` uses it under MLX, and `groundly models install`/`uninstall` manage both converted dirs cleanly.
   - `_load` maps `embeddings.word_embeddings.weight` as read-only `np.memmap` directly into `.safetensors` (while `_gather_words` still accepts `mx.array` test weights); `forward_padded` matches `forward` within `atol=1e-2`; `CACHE_LIMIT_BYTES == 1 << 28`; `MlxBgeM3.encode` matches the shipped dense/sparse outputs with `0.0` bit-diff.
   - On `apd`'s 50 `apd.json` queries (`-m slow` verification on Apple Silicon), `MlxReranker` keeps `50/50` top-5 set match and `max_logit_diff ≤ 0.026` against the Decision 48 reference.
   - All existing `test_topics.py` (`GATE_RERANK_POOL == 12`) and `test_verifier.py` contracts pass (including `_NoModel`, `_Forbidden`, `_RacingEmbedder`, `reranker.calls == 1`).
4. **Extraction worker (`tests/ingestion/test_extract_worker.py`, `tests/ingestion/test_pages.py`):**
   - Importing/calling `_extract_plain_text` does not import `transformers` or `torch` (subprocess check).
   - `test_plain_text_keeps_whitespace_with_the_real_tokenizer` and `test_title_only_image_salvages_heading_text` (`-m slow`) pass, and `HybridChunker` with `_RustDoclingTokenizer` matches `HuggingFaceTokenizer` on `>512`-token paragraphs.
5. **Repo quality gates:**
   - `uv run pytest -q`, `uv run pytest -m slow tests/ingestion/test_extract_worker.py tests/llm/test_slow_models.py`, `uv run ruff check`, `uv run pyrefly check`, and `uv run lint-imports` all pass.
