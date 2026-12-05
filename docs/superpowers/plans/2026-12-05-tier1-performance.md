# Performance Implementation Plan — Storage v4, MLX Vocab mmap & Micro-Batching, Pool=12, Worker Footprint

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Speed up Groundly's retrieval, gate verification, model load, and extraction while shrinking Metal/worker RAM by moving `sparse_terms` to `WITHOUT ROWID` (schema v4), lowering `RERANK_POOL`/`GATE_RERANK_POOL` to `12` with safe `top_k` guarding, batching multi-query retrieval over one `SubjectStore.open()` handle, `np.memmap`-ing `word_embeddings` directly inside `.safetensors` with a torch-free `f16` reranker conversion, switching `MlxReranker` to length-sorted padded micro-batches under a `256 MiB` cache limit, and replacing `AutoTokenizer` with direct `tokenizers.Tokenizer` at `PAGE_BATCH = 32`.

**Architecture:** `SubjectStore` remains stateless across calls while `open()` becomes re-entrant per thread so `VectorRetriever.retrieve_many()` runs all three channels and `chunk_details` on one SQLite connection (slicing `rrf(...)` by `max(rerank_pool, top_k)` when `rerank=True` and `top_k` when `rerank=False`) and closes it before GPU reranking runs. `groundly/llm/convert.py` gains an atomic `safetensors`-only `--reranker` `f16` conversion path (`ensure_reranker_converted`) with zero `torch` import, while `mlx_xlmr.py`'s `_load()` excludes `word_embeddings.weight` from MLX buffer allocation and maps it read-only via `np.memmap` at its raw `.safetensors` byte offset. `MlxReranker` replaces `[1, N]` masked attention packing with length-sorted padded `[B, L_max]` micro-batches (`forward_padded`), `MlxBgeM3` keeps consecutive `pack_groups` (`1024`) for bit-identical stored vectors, and `extract_worker.py` loads `tokenizer.json` directly via `tokenizers` and `BaseTokenizer`.

**Tech Stack:** Python 3.11+, stdlib `sqlite3`, `sqlite-vec`, `mlx` 0.32.4 (macOS arm64), `safetensors`, `numpy`, `tokenizers`, `huggingface_hub`, `docling` 2.115.0, `pytest`, `pyrefly`, `import-linter`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-05-tier1-performance-design.md`

## Global Constraints

- Exact `_SPARSE_DDL`: `CREATE TABLE sparse_terms (token_id INTEGER NOT NULL, chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE, weight REAL NOT NULL, PRIMARY KEY (token_id, chunk_id)) WITHOUT ROWID` plus `CREATE INDEX idx_sparse_chunk ON sparse_terms(chunk_id)` (no `idx_sparse_token`).
- `STORE_USER_VERSION = 4`; no `FORMAT_VERSION` bump; never run `VACUUM` inside `store.connect()`.
- Schema upgrades run inside `_upgrade(conn)` under `BEGIN IMMEDIATE` + `UPGRADE_BUSY_TIMEOUT_MS`, re-reading `PRAGMA user_version` under the lock; `connect()` maps both `sqlite3.OperationalError` (`SQLITE_ERROR`) and `sqlite3.IntegrityError` from `_upgrade` to `SchemaUpgradeError`.
- Never hold an open SQLite connection during `embedder.encode(...)` or `reranker.compute_score(...)`.
- `RERANK_POOL = 12` and `GATE_RERANK_POOL = 12`, **but** `retrieve_many` MUST slice fused RRF results with `pool = max(self.rerank_pool, self.top_k) if self.rerank else self.top_k` so `submit_questions` (`rerank=False, top_k=20`) and `search(..., k=15)` never get truncated at `12`.
- Never import `torch` in either the parent or child process during `--reranker` safetensors conversion, and never mutate `~/.groundly/models/bge-m3-<rev>/model.safetensors` schema.
- `_gather_words` handles both `np.ndarray` (`np.memmap`) and `mx.array` (used by `_tiny_weights` in unit tests).
- Structural or missing-chunk rejections in `submit_tree` and `submit_questions` never touch `embedder` or `reranker`.
- `MlxBgeM3.encode` keeps `forward` + consecutive `pack_groups(PACK_TOKENS = 1024)` so stored embeddings are bit-identical; `pyproject.toml` dependency pins stay untouched (`.claude/hooks/guard-pins.sh`).
- Comments and docstrings state intent and invariants only — no history or measurement tables in code (`.claude/rules/conventions.md`).
- Work on feature branch `perf/tier1-sqlite-mlx-worker` (never `main`). Run `uv run pytest -q`, `uv run ruff check`, `uv run pyrefly check`, and `uv run lint-imports` before each commit.

## Review Focus

- **Monkeypatched 1-arg `store.chunk_details` (`lambda ids: ...` in `tests/retrieval/test_retrieval_vector.py`):** `retrieve_many` reuses one connection via re-entrant `with store.open():` without passing unexpected keyword arguments to `store.chunk_details(ids)` — pinned in Task 2.
- **`top_k > RERANK_POOL` (`VERIFY_TOP_K = 20` in `submit_questions`, `search(..., k=15)`):** `retrieve_many` computes `pool = max(self.rerank_pool, self.top_k) if self.rerank else self.top_k` instead of slicing blindly by `self.rerank_pool` — pinned in Task 2.
- **`_convert_calls` monkeypatch & `models uninstall` prompt in `tests/cli/test_cli_models.py`:** `models install` must keep converting via explicit module functions mocked in tests (`convert.ensure_converted`, `convert.ensure_reranker_converted`), and `models uninstall` must keep exact `"remove the converted bge-m3 weights?"` wording when only `bge-m3` converted weights exist — pinned in Task 3.
- **Pre-v4 stores with duplicate `(token_id, chunk_id)` rows, `NULL`s, or orphan `chunk_id`s:** `_SPARSE_REBUILD` deduplicates via `MAX(weight)` and drops orphans/`NULL`s instead of failing PK/FK checks on open or bundle import — pinned in Task 1.
- **Sparse queries with `> 450` non-zero tokens or `weights == {}`:** `sparse_search` returns `[]` on `{}` and falls back cleanly from `VALUES` CTE to `json_each(?)` above 450 terms (unscoped and material-scoped) — pinned in Task 2.
- **Intra-batch duplicate stem in `submit_questions` where item 0 fails re-retrieval and item 1 has the same stem with a valid citation:** item 0's rejected stem is not added to `stems`, so item 1 is accepted rather than falsely rejected as `duplicate_question` — pinned in Task 5.
- **Plain-text files with trailing whitespace or pure whitespace (`"   \n\n"`) under `_BgeM3Tokenizer`:** `text.rstrip()` keeps `"".join(c["text"] for c in chunks) == source.rstrip()` on normal files and produces `[]` (`EXIT_NO_TEXT`) without `IndexError` on whitespace-only files — pinned in Task 6.

---

### Task 1: `store.db` Schema v4 (`WITHOUT ROWID` `sparse_terms`), In-Place `v1/v2/v3 → v4` Upgrade, and Bundle Import

**Files:**
- Modify: `groundly/core/store.py` (`STORE_USER_VERSION`, `_SPARSE_DDL`, `_BASE_SCHEMA`, `_SPARSE_REBUILD`, `_upgrade`, `connect`)
- Test: `tests/core/test_store.py`, `tests/core/test_bundle.py`

**Interfaces:**
- Produces: `store.STORE_USER_VERSION = 4`, `store._SPARSE_DDL: tuple[str, ...]` (the `WITHOUT ROWID` `sparse_terms` DDL and `idx_sparse_chunk`), and `_upgrade(conn)` handling `v1/v2/v3 → v4`.
- Preserves: `store.connect(path, create=False, upgrade=True)`, `store.schema_problem(conn)`, `bundle.check_store_shape(store_db_path)`.

- [ ] **Step 1: Write failing tests in `tests/core/test_store.py` and `tests/core/test_bundle.py`**

Update `tests/core/test_store.py::test_a_fresh_store_is_version_3` → `test_a_fresh_store_is_version_4`:
```python
def test_a_fresh_store_is_version_4(db):
    assert store.STORE_USER_VERSION == 4
    sql = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='sparse_terms'"
    ).fetchone()[0]
    assert "WITHOUT ROWID" in sql
    assert (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_sparse_token'"
        ).fetchone()
        is None
    )
    assert (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_sparse_chunk'"
        ).fetchone()
        is not None
    )
```
Add `_downgrade_to_v3(path)` in `tests/core/test_store.py` (rebuilding `sparse_terms` as rowid table with `idx_sparse_token` + `idx_sparse_chunk` and `PRAGMA user_version = 3`), update `_downgrade_to_v2` to call `_downgrade_to_v3(path)` first, and add:
```python
def test_a_version_3_store_is_upgraded_keeping_sparse_results_and_dropping_orphans_and_duplicates(
    db, tmp_path, two_materials
):
    s = SubjectStore(tmp_path / "store.db")
    before = s.sparse_search({1: 1.0, 2: 0.5}, k=10)
    db.close()
    path = tmp_path / "store.db"
    _downgrade_to_v3(path)
    raw = _raw(path)
    with raw:
        raw.execute("PRAGMA foreign_keys = OFF")
        raw.execute("INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (1, 1, 9.5)")
        raw.execute("INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (1, 999999, 5.0)")
        raw.execute("INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (NULL, 1, 1.0)")
    raw.close()

    conn = s.connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
        assert store.schema_problem(conn) is None
        assert (
            conn.execute("SELECT COUNT(*) FROM sparse_terms WHERE chunk_id = 999999").fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM sparse_terms WHERE token_id = 1 AND chunk_id = 1"
            ).fetchone()[0]
            == 1
        )
        assert conn.execute(
            "SELECT weight FROM sparse_terms WHERE token_id = 1 AND chunk_id = 1"
        ).fetchone()[0] == pytest.approx(9.5)
    finally:
        conn.close()
    assert s.sparse_search({1: 1.0, 2: 0.5}, k=10) == before
```
In `tests/core/test_bundle.py`, add `_SPARSE_TO_V3` statements (temp copy, drop `sparse_terms`, recreate rowid `sparse_terms` + `idx_sparse_token` + `idx_sparse_chunk`, copy back), prepend `*_SPARSE_TO_V3` to `_VECTORS_TO_V2` so v2/v1 downgrades stay valid, and add `test_a_version_3_bundle_is_upgraded_on_import` + `test_a_version_3_bundle_without_sparse_terms_is_refused` mirroring lines 1175–1206.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/core/test_store.py -k "version_4 or version_3" tests/core/test_bundle.py -k "version_3"`
Expected: FAIL (`STORE_USER_VERSION == 3`, `WITHOUT ROWID` absent).

- [ ] **Step 3: Implement schema v4 and `_upgrade` in `groundly/core/store.py`**
  - Set `STORE_USER_VERSION = 4`.
  - Define `_SPARSE_DDL` (`CREATE TABLE sparse_terms (... PRIMARY KEY (token_id, chunk_id)) WITHOUT ROWID`, `CREATE INDEX idx_sparse_chunk ON sparse_terms(chunk_id)`) and interpolate into `_BASE_SCHEMA` (removing `idx_sparse_token`).
  - Define `_SPARSE_REBUILD` using `TEMP TABLE upgrade_sparse` (`SELECT st.token_id, st.chunk_id, MAX(st.weight) FROM sparse_terms st JOIN chunks c ON c.id = st.chunk_id WHERE st.token_id IS NOT NULL AND st.weight IS NOT NULL GROUP BY st.token_id, st.chunk_id`), `DROP TABLE sparse_terms`, `*_SPARSE_DDL`, copy back, `DROP TABLE temp.upgrade_sparse`.
  - In `_upgrade(conn)`, run `if version < 3:` for `_VECTORS_REBUILD` and `if version < 4:` for `_SPARSE_REBUILD`, then `PRAGMA user_version = 4`.
  - In `connect()`, catch `(sqlite3.OperationalError, sqlite3.IntegrityError)` around `_upgrade(conn)` and map `IntegrityError` (alongside `OperationalError` with `SQLITE_ERROR`) to `SchemaUpgradeError`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/core tests/retrieval tests/cli tests/web/test_app.py`
Expected: PASS (all v1, v2, v3, and v4 store & bundle tests green).

- [ ] **Step 5: Commit**

```bash
git add groundly/core/store.py tests/core/test_store.py tests/core/test_bundle.py
git commit -m "feat(store): migrate sparse_terms to WITHOUT ROWID (schema v4)"
```

---

### Task 2: Fast `VALUES` CTE `sparse_search`, Re-entrant `SubjectStore.open()`, `RERANK_POOL = 12`, and `VectorRetriever.retrieve_many()`

**Files:**
- Modify: `groundly/core/store.py` (`SubjectStore.__init__`, `open`, `_open`, `dense_search`, `sparse_search`, `bm25_search`, `chunk_details`)
- Modify: `groundly/retrieval/vector.py` (`RERANK_POOL`, `VectorRetriever.retrieve_many`, `VectorRetriever.retrieve`)
- Test: `tests/core/test_store.py`, `tests/retrieval/test_retrieval_vector.py`

**Interfaces:**
- Consumes: `SubjectStore` v4 schema (Task 1).
- Produces:
  - `SubjectStore.open(self) -> Iterator[sqlite3.Connection]` (thread-local re-entrant: outermost entry opens/closes; nested entry yields the active connection).
  - `SubjectStore.{dense_search,sparse_search,bm25_search,chunk_details}(..., conn: sqlite3.Connection | None = None)`.
  - `vector.RERANK_POOL = 12` and `VectorRetriever.retrieve_many(self, queries: list[str], material_id: int | None = None) -> list[list[Hit]]`.

- [ ] **Step 1: Write failing tests in `tests/core/test_store.py` and `tests/retrieval/test_retrieval_vector.py`**

In `tests/core/test_store.py`:
```python
def test_sparse_search_values_and_json_fallback_agree_for_unscoped_and_scoped(
    two_materials, tmp_path
):
    s = SubjectStore(tmp_path / "store.db")
    mid = two_materials["lec_id"]
    assert s.sparse_search({}, k=5) == []
    big_weights = {i: 0.01 for i in range(1000, 1500)}  # > 450 terms -> json_each fallback
    big_weights[1] = 2.0
    assert s.sparse_search(big_weights, k=5) == s.sparse_search({1: 2.0}, k=5)
    assert s.sparse_search(big_weights, k=5, material_id=mid) == s.sparse_search(
        {1: 2.0}, k=5, material_id=mid
    )
```
In `tests/retrieval/test_retrieval_vector.py`:
```python
def test_rerank_pool_is_12_and_high_top_k_not_truncated(subject):
    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.ingestion.extract import ChunkData
    from groundly.retrieval import vector

    assert vector.RERANK_POOL == 12
    store_obj = SubjectStore(subject_dir(subject) / "store.db")
    chunks = [ChunkData(f"deadlock item {i}", "Sec", 1, 4) for i in range(20)]
    vecs = [([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 1.0}) for _ in range(20)]
    store_obj.add_indexed("bulk.pdf", "d" * 64, 1, chunks, vecs)

    emb = _near_embedder()
    unreranked = VectorRetriever(store_obj, embedder=emb, rerank=False, top_k=20).retrieve(
        "deadlock"
    )
    assert len(unreranked) == 20

    reranked = VectorRetriever(
        store_obj, embedder=emb, reranker=StubReranker(), rerank=True, top_k=15
    ).retrieve("deadlock")
    assert len(reranked) == 15


def test_retrieve_many_opens_the_store_once_and_closes_before_rerank(
    retrievable_subject, monkeypatch
):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    opens = []
    real_connect = store_obj.connect

    def counting_connect():
        opens.append("open")
        return real_connect()

    monkeypatch.setattr(store_obj, "connect", counting_connect)
    open_during_rerank = []
    reranker = StubReranker()
    reranker.compute_score = lambda pairs: (
        open_during_rerank.append(getattr(store_obj._local, "conn", None) is not None),
        [1.0 for _ in pairs],
    )[1]

    emb = _near_embedder()
    hits_list = VectorRetriever(
        store_obj, embedder=emb, reranker=reranker, rerank=True
    ).retrieve_many(["deadlock", "semaphores"])
    assert len(hits_list) == 2 and emb.calls == 1 and len(opens) == 1
    assert open_during_rerank == [False]


def test_retrieve_many_empty_queries_touches_neither_model_nor_store(
    retrievable_subject, monkeypatch
):
    store_obj = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    monkeypatch.setattr(
        store_obj, "connect", lambda: (_ for _ in ()).throw(AssertionError("no open"))
    )
    emb = _near_embedder()
    reranker = StubReranker(fail=True)
    assert (
        VectorRetriever(store_obj, embedder=emb, reranker=reranker, rerank=True).retrieve_many([])
        == []
    )
    assert emb.calls == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/core/test_store.py -k "json_fallback" tests/retrieval/test_retrieval_vector.py -k "retrieve_many or rerank_pool"`
Expected: FAIL (`AttributeError: 'VectorRetriever' object has no attribute 'retrieve_many'` and `RERANK_POOL == 20`).

- [ ] **Step 3: Implement `SubjectStore.open`, fast `sparse_search`, `RERANK_POOL = 12`, and `VectorRetriever.retrieve_many`**
  - In `SubjectStore.__init__`: `self._local = threading.local()`.
  - Rename `_open` → `open` (keep `_open = open` for internal/test compatibility). If `getattr(self._local, "conn", None)` is not `None`, yield it without closing; otherwise open via `self.connect()`, store in `self._local.conn`, yield, and clear/close in `finally`.
  - Add `conn: sqlite3.Connection | None = None` to `dense_search`, `sparse_search`, `bm25_search`, and `chunk_details`, opening `nullcontext(conn) if conn is not None else self.open()`.
  - In `sparse_search`: return `[]` if `not weights`. When `len(weights) <= 450`, use `WITH qw(token_id, val) AS (VALUES (?,?),...)` and join `chunks c ON c.id = st.chunk_id WHERE c.material_id = ?` *only* when `material_id is not None`. When `len(weights) > 450`, keep the `json_each(?)` path (also skipping `JOIN chunks` when `material_id is None`).
  - In `groundly/retrieval/vector.py`: set `RERANK_POOL = 12`.
  - In `VectorRetriever.retrieve_many(self, queries, material_id=None)`:
    - Return `[]` if `not queries`.
    - `dense_vecs, sparse_vecs = self.embedder.encode(queries)` (outside any SQLite connection).
    - Compute `pool = max(self.rerank_pool, self.top_k) if self.rerank else self.top_k` (never truncates `top_k = 20` for `submit_questions` or `k = 15` in `search`).
    - Open `self.store.open() if hasattr(self.store, "open") else nullcontext(None)`: loop over `(q, dv, sw)` calling `dense_search`, `sparse_search`, `bm25_search` and `rrf(...)[:pool]`; fetch `chunk_details(sorted(all_fused_ids))` **once** via a 1-arg call `self.store.chunk_details(all_ids)` (so 1-arg monkeypatches like `test_retrieval_vector.py:120` continue working while re-entrant `open()` reuses the active connection!). Close the `with` block before reranking.
    - If `self.rerank`: flatten `(query, details[cid]["text"])` across queries, call `self.reranker.compute_score(pairs)` once when `pairs` is non-empty, slice scores back per query, sort descending, and build `Hit` lists up to `self.top_k`.
  - Delegate `retrieve(self, query, material_id=None)` to `self.retrieve_many([query], material_id=material_id)[0]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/core tests/retrieval`
Expected: PASS (including `test_a_chunk_vanishing_before_rerank_does_not_shift_scores_onto_others`).

- [ ] **Step 5: Commit**

```bash
git add groundly/core/store.py groundly/retrieval/vector.py tests/core/test_store.py tests/retrieval/test_retrieval_vector.py
git commit -m "perf(retrieval): reuse store connection, VALUES sparse query, pool=12, and retrieve_many"
```

---

### Task 3: Direct `.safetensors` `np.memmap` Vocab & Torch-Free `f16` Reranker Conversion

**Files:**
- Modify: `groundly/llm/convert.py` (`_run_convert`, `reranker_converted_dir`, `ensure_reranker_converted`, `--reranker` CLI entrypoint)
- Modify: `groundly/llm/mlx_xlmr.py` (`_mmap_word_embeddings`, `_gather_words`, `_load`, `forward`, `MlxReranker.__init__`)
- Modify: `groundly/llm/rerank.py` (`BgeReranker._build`)
- Modify: `groundly/cli/models.py` (`install`, `uninstall`)
- Test: `tests/llm/test_llm_convert.py`, `tests/llm/test_llm_mlx.py`, `tests/llm/test_llm_rerank.py`, `tests/cli/test_cli_models.py`

**Interfaces:**
- Produces:
  - `convert.reranker_converted_dir(revision: str = ...) -> Path` (`groundly_home() / "models" / f"bge-reranker-v2-m3-{revision}"`).
  - `convert.ensure_reranker_converted(snapshot: Path, revision: str = ...) -> Path` (reads `snapshot / "model.safetensors"` via `safetensors`, casts `F32 -> float16` skipping `*.position_ids`, atomic temp-dir rename, zero `torch` in caller or child).
  - `mlx_xlmr._mmap_word_embeddings(path: Path, key: str) -> np.ndarray | None` and `mlx_xlmr._gather_words(word_emb, ids)`.
  - `MlxReranker(model_dir: Path, tokenizer_json: Path | None = None)` defaulting `tokenizer_json` to `model_dir / "tokenizer.json"`.

- [ ] **Step 1: Write failing tests across `test_llm_convert.py`, `test_llm_mlx.py`, `test_llm_rerank.py`, and `test_cli_models.py`**

In `tests/llm/test_llm_convert.py`:
- Add `_fake_reranker_snapshot(tmp_path)` creating `model.safetensors` (`safetensors.numpy.save_file` with `roberta.embeddings.word_embeddings.weight` in `np.float32`, `roberta.embeddings.position_ids`, and a classifier weight) without `torch`.
- Add:
  - `test_converts_reranker_once_to_f16_safetensors_without_position_ids` (reuses directory on second call via mtime check, skips `position_ids`, casts `F32 -> float16`).
  - `test_a_half_finished_reranker_conversion_is_never_used`.
  - `test_reranker_conversion_never_imports_torch_in_caller_or_child` (assert `torch` is not in `sys.modules` in parent or `--reranker` child!).
  - `test_a_failed_reranker_conversion_names_the_model` (empty snapshot raises `ModelDownloadError` matching `bge-reranker-v2-m3`).

In `tests/llm/test_llm_mlx.py`:
- Add `test_load_mmaps_word_embeddings_from_safetensors_and_matches_mx_weights(tmp_path)`: save `_tiny_weights(...)` via `safetensors.numpy.save_file`, load with `_load(path)`, verify `isinstance(w["embeddings.word_embeddings.weight"], np.memmap)`, and verify `forward(w, [0, 5, 7, 2], [4], heads=2)` matches `mx.array`-backed `_tiny_weights` identically.

In `tests/llm/test_llm_rerank.py`:
- Update `test_build_uses_mlx_when_available` to stub `groundly.llm.rerank.ensure_reranker_converted` returning `Path("/conv-rer")` and assert `MlxReranker` receives `(Path("/conv-rer"), Path("/fake/tokenizer.json"))`.
- Add `test_build_wraps_reranker_conversion_failure_in_model_download_error` mirroring `test_llm_embeddings.py::test_build_wraps_an_mlx_load_failure_in_model_download_error`.

In `tests/cli/test_cli_models.py`:
- Update `_convert_calls(monkeypatch, mlx)` to stub both `convert.ensure_converted` and `convert.ensure_reranker_converted`, appending `("emb", *a)` / `("rer", *a)`, and update `test_models_install_converts_bge_m3_when_mlx_is_available` to verify both models convert when `mlx_available()` is `True`.
- Add `test_uninstall_removes_reranker_converted_weights` confirming `models uninstall -y` removes both `converted_dir()` and `reranker_converted_dir(...)`, while `test_uninstall_prompt_names_converted_weights_when_only_they_exist` still passes with exact `"remove the converted bge-m3 weights?"` wording.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/llm/test_llm_convert.py tests/llm/test_llm_mlx.py tests/llm/test_llm_rerank.py tests/cli/test_cli_models.py -k "reranker or mmap or converts_bge_m3 or uninstall_removes"`
Expected: FAIL (`ensure_reranker_converted` / `_mmap_word_embeddings` missing, `assert isinstance(..., np.memmap)` fails).

- [ ] **Step 3: Implement `.safetensors` `np.memmap` vocab & `f16` reranker conversion**
  - In `groundly/llm/convert.py`:
    - Extract `_run_convert(final: Path, model_label: str, argv: list[str]) -> Path` from `ensure_converted` (preserving `torch`-free parent semantics and temp-dir cleanup/rename race handling).
    - Add `reranker_converted_dir(revision: str)` -> `groundly_home() / "models" / f"bge-reranker-v2-m3-{revision}"` and `ensure_reranker_converted(snapshot: Path, revision: str) -> Path` invoking `[sys.executable, "-m", "groundly.llm.convert", "--reranker", str(snapshot), str(tmp)]` (importing `RERANKER_HF_REVISION` locally inside defaults or accepting `revision: str` cleanly so layer rules hold).
    - Implement `main_reranker(snapshot: Path, out: Path) -> None` using `safetensors.safe_open(snapshot / "model.safetensors", framework="np")` + `safetensors.numpy.save_file` (casting every non-`position_ids` tensor to `np.float16` contiguous) — never imports `torch`.
  - In `groundly/llm/mlx_xlmr.py`:
    - Implement `_mmap_word_embeddings(path: Path, key: str) -> np.ndarray | None`: unpacks 8-byte header size from `path`, parses JSON header, looks up `key`, and maps `np.memmap(path, dtype=..., mode="r", offset=8 + header_len + start, shape=tuple(meta["shape"]))` for `F16` / `F32`.
    - Update `_load(path: Path, prefix: str = "")`: probe `emb_key = f"{prefix}embeddings.word_embeddings.weight"` with `_mmap_word_embeddings(path, emb_key)`; skip loading/evaluating `emb_key` in MLX when mapped, `mx.eval(list(w.values()))`, and assign `w["embeddings.word_embeddings.weight"] = word_mmap`.
    - Add `_gather_words(word_emb, ids)` handling both `np.ndarray` (`mx.array(np.asarray(word_emb[np.asarray(ids, dtype=np.int32)], dtype=np.float16))`) and `mx.array` (`word_emb[mx.array(ids)]`); wire `forward()` and `MlxBgeM3.encode` dimension lookup cleanly (`shape[1]` works for both).
    - Update `MlxReranker.__init__(self, model_dir: Path, tokenizer_json: Path | None = None)` to read `tokenizer_json or (model_dir / "tokenizer.json")`.
  - In `groundly/llm/rerank.py`:
    - Import `ensure_reranker_converted` from `groundly.llm.convert`; inside `BgeReranker._build()`, call `MlxReranker(ensure_reranker_converted(local, RERANKER_HF_REVISION), local / "tokenizer.json")` when `mlx_available()`.
  - In `groundly/cli/models.py`:
    - In `install()`: convert `EMBEDDING_MODEL` via `ensure_converted(snapshot, revision)` and `RERANKER_MODEL` via `ensure_reranker_converted(snapshot, revision)` when `mlx_available()`.
    - In `uninstall()`: inspect and remove both `converted_dir()` (`"the converted bge-m3 weights"`) and `reranker_converted_dir(RERANKER_HF_REVISION)` (`"the converted bge-reranker-v2-m3 weights"`), keeping `"remove {' and '.join(targets)}?"` phrasing intact.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/llm/test_llm_convert.py tests/llm/test_llm_mlx.py tests/llm/test_llm_rerank.py tests/cli/test_cli_models.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add groundly/llm/convert.py groundly/llm/mlx_xlmr.py groundly/llm/rerank.py groundly/cli/models.py tests/llm/test_llm_convert.py tests/llm/test_llm_mlx.py tests/llm/test_llm_rerank.py tests/cli/test_cli_models.py
git commit -m "perf(llm): mmap safetensors word_embeddings and cache f16 reranker weights"
```

---

### Task 4: MLX `256 MiB` Cache, Vectorized `MlxBgeM3` Sparse Extraction, and `forward_padded` Micro-Batch `MlxReranker`

**Files:**
- Modify: `groundly/llm/mlx_xlmr.py` (`CACHE_LIMIT_BYTES`, `RERANK_SEARCH_BATCH`, `RERANK_GATE_BATCH`, `forward_padded`, `MlxBgeM3.encode`, `MlxReranker.compute_score`)
- Test: `tests/llm/test_llm_mlx.py`

**Interfaces:**
- Consumes: unchanged `BgeReranker` / `BgeM3Embedder` duck-type contracts (`encode(texts, batch_size=..., return_dense=..., return_sparse=...)`, `compute_score(pairs, batch_size=...)`).
- Produces: `mlx_xlmr.CACHE_LIMIT_BYTES = 1 << 28` and `mlx_xlmr.forward_padded(weights: dict, ids_batch: list[list[int]], heads: int = 16)`.

- [ ] **Step 1: Write failing tests in `tests/llm/test_llm_mlx.py`**

```python
def test_cache_limit_is_256_mib():
    from groundly.llm import mlx_xlmr

    assert mlx_xlmr.CACHE_LIMIT_BYTES == 1 << 28


@needs_mlx
def test_padded_forward_equals_one_input_per_pass():
    from groundly.llm.mlx_xlmr import forward_padded

    w = _tiny_weights(layers=2, hidden=32, vocab=50)
    a, b = [0, 5, 7, 2], [0, 9, 2]
    cls_batched = np.array(forward_padded(w, [a, b], heads=2))
    cls_a = np.array(forward(w, a, [4], heads=2))[0]
    cls_b = np.array(forward(w, b, [3], heads=2))[0]
    assert cls_batched.shape == (2, 32)
    assert np.allclose(cls_batched[0], cls_a, atol=1e-2)
    assert np.allclose(cls_batched[1], cls_b, atol=1e-2)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/llm/test_llm_mlx.py`
Expected: FAIL (`CACHE_LIMIT_BYTES == 1 << 30`, `forward_padded` not defined).

- [ ] **Step 3: Implement MLX optimizations in `groundly/llm/mlx_xlmr.py`**
  - Set `CACHE_LIMIT_BYTES = 1 << 28`, `RERANK_SEARCH_BATCH = 4`, `RERANK_GATE_BATCH = 8`.
  - Implement `forward_padded(weights, ids_batch, heads=16)`: pad sequences to `[B, L_max]` with `<pad> = 1`, use `_gather_words(w["embeddings.word_embeddings.weight"], pad_np)` (or `pad_ids`), compute `valid = ar < lens[:, None]`, `pos = mx.where(valid, ar + 2, 1)`, key-padding mask `mask = valid[:, None, None, :]`, run all encoder layers, and return CLS `x[:, 0, :]`.
  - In `MlxBgeM3.encode`: keep `forward` + consecutive `pack_groups(PACK_TOKENS = 1024)` unchanged; replace the per-token Python loop with NumPy masking `(seg_sp > 0.0) & (seg_ids > 3)`.
  - In `MlxReranker.compute_score`: return `[]` if `not pairs`; pre-tokenize unique queries once via `self._tok.encode_batch(unique_queries, add_special_tokens=False)` and passages once via `self._tok.encode_batch(passages, add_special_tokens=False)` to build pair token IDs; sort indices by length, run `forward_padded` + classifier projection in micro-batches of `RERANK_SEARCH_BATCH` (when `len(pairs) <= 32`) or `RERANK_GATE_BATCH` (when `> 32`) under `_FORWARD_LOCK`, and restore original order.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/llm/test_llm_mlx.py tests/llm/test_llm_embeddings.py tests/llm/test_llm_rerank.py`
Expected: PASS. (On Apple Silicon, also run `uv run pytest -m slow tests/llm/test_slow_models.py` to confirm real weights pass with `0.0` mmap parity.)

- [ ] **Step 5: Commit**

```bash
git add groundly/llm/mlx_xlmr.py tests/llm/test_llm_mlx.py
git commit -m "perf(llm): 256 MiB MLX cache, vectorized sparse, padded rerank micro-batches"
```

---

### Task 5: Batched `submit_tree` (`GATE_RERANK_POOL = 12`) and Two-Pass `submit_questions` Gates

**Files:**
- Modify: `groundly/agents/topics.py` (`GATE_RERANK_POOL`, `submit_tree`)
- Modify: `groundly/agents/verifier.py` (`submit_questions`)
- Test: `tests/agents/test_topics.py`, `tests/agents/test_verifier.py`

**Interfaces:**
- Consumes: `VectorRetriever.retrieve_many(queries)` (Task 2), `SubjectStore.chunk_details(ids)` (Task 2).
- Preserves: `submit_tree(store, tree, *, embedder=None, reranker=None, if_unmapped=False)` and `submit_questions(store, topic_id, questions, *, embedder=None)` signatures, return payloads, and rejection reasons (`VERIFY_TOP_K = 20` unaffected via Task 2's `pool` guard).

- [ ] **Step 1: Write/update failing tests in `tests/agents/test_topics.py` and `tests/agents/test_verifier.py`**

In `tests/agents/test_topics.py`, update `test_constants` line 120 for `GATE_RERANK_POOL == 12` and add:
```python
def test_submit_tree_batches_all_nodes_into_one_encode_and_one_rerank(store):
    class _CountingEmbedder(_Embedder):
        def __init__(self):
            self.calls = 0

        def encode(self, texts):
            self.calls += 1
            return super().encode(texts)

    emb = _CountingEmbedder()
    rer = _FnReranker(lambda _q, _t: 3.0)
    tree = [
        _node("Topic A", subtopics=[_node("Sub A1"), _node("Sub A2")]),
        _node("Topic B", subtopics=[_node("Sub B1")]),
    ]
    res = submit_tree(store, tree, embedder=emb, reranker=rer)
    assert res["accepted"] is True
    assert emb.calls == 1 and rer.calls == 1
```
In `tests/agents/test_verifier.py`:
```python
def test_submit_questions_batches_surviving_items_into_one_encode_and_ignores_failed_sibling_stem(
    gate,
):
    store, leaf, _ = gate

    class _CountingEmbedder(AlignedEmbedder):
        def __init__(self):
            super().__init__([1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2), {1: 0.9})
            self.calls = 0

        def encode(self, texts):
            self.calls += 1
            return super().encode(texts)

    emb = _CountingEmbedder()
    q_bad_cite = {
        **SINGLE,
        "stem": "Shared stem?",
        "chunk_ids": [2],
    }  # chunk 2 does not match chunk1 embedder
    q_good = {**SINGLE, "stem": "Shared stem?", "chunk_ids": [1]}
    q_other = {**OPEN, "chunk_ids": [1]}
    res = submit_questions(store, leaf, [q_bad_cite, q_good, q_other], embedder=emb)
    assert emb.calls == 1
    assert [(r["index"], r["reason"]) for r in res["rejected"]] == [
        (0, "not_answerable_from_chunks")
    ]
    assert [a["index"] for a in res["accepted"]] == [1, 2]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/agents/test_topics.py -k "batches_all_nodes or test_constants" tests/agents/test_verifier.py -k "batches_surviving"`
Expected: FAIL (`GATE_RERANK_POOL == 20`, `emb.calls == 4` / `emb.calls == 3`, and index 1 falsely rejected as `duplicate_question`).

- [ ] **Step 3: Implement batched gates and `GATE_RERANK_POOL = 12` in `groundly/agents/topics.py` and `groundly/agents/verifier.py`**
  - In `groundly/agents/topics.py`: lower `GATE_RERANK_POOL = 12`.
  - In `submit_tree`: after `_structural_rejections`, collect `(title, summary, node)` across `tree` depth-first; if non-empty, call `retriever.retrieve_many([f"{title}\n{summary}" for ...])` once and walk the tree consuming hits in order to populate `rejections` and `TopicWrite`s. (When `tree == []`, skip `retriever.retrieve_many` so `replace_tree([])` runs without loading models.)
  - In `submit_questions`:
    - **Pass 1:** Validate `_structure(raw)` per question; reject if `text_key(q.stem) in stems` (`duplicate_question`) or `stored >= MAX_QUESTIONS_PER_TOPIC` (`bank_full`). Collect the union of `chunk_ids` across surviving candidates, resolve them in **one** `store.chunk_details(list(all_chunk_ids))` call, and reject candidates with unresolved IDs. If no candidates remain, return immediately without calling `retriever`.
    - **Pass 2:** Call `retriever.retrieve_many([_retrieval_text(q) for _, q in candidates])`, then iterate `(index, q, hits)` in original order checking `text_key(q.stem) in stems`, `stored + len(passed) >= MAX_QUESTIONS_PER_TOPIC`, and `set(q.chunk_ids) & {h.chunk_id for h in hits}` before adding to `stems` and `passed`. Keep the existing `store.add_questions` conflict loop unchanged.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/agents`
Expected: PASS (all `test_topics.py`, `test_verifier.py`, `test_quiz.py` green, including `_RacingEmbedder`, `_NoModel`, and `_Forbidden`).

- [ ] **Step 5: Commit**

```bash
git add groundly/agents/topics.py groundly/agents/verifier.py tests/agents/test_topics.py tests/agents/test_verifier.py
git commit -m "perf(gates): batch retrieval in submit_tree and submit_questions with pool=12"
```

---

### Task 6: Extraction Worker Direct `tokenizers`, `PAGE_BATCH = 32`, and `first`-Batch Release

**Files:**
- Modify: `groundly/ingestion/extract_worker.py` (`PAGE_BATCH`, `_bge_m3_tokenizer`, `_chunker`, `docling_pages`)
- Test: `tests/ingestion/test_extract_worker.py`, `tests/ingestion/test_pages.py`

**Interfaces:**
- Consumes: `tokenizers.Tokenizer`, `huggingface_hub.hf_hub_download`, `docling_core.transforms.chunker.tokenizer.base.BaseTokenizer`.
- Preserves: `extract_worker._bge_m3_tokenizer()` callable contract `(text, add_special_tokens=..., return_offsets_mapping=...) -> {"offset_mapping": ...}` and `raw` attribute for `_chunker()`.

- [ ] **Step 1: Write/update tests in `tests/ingestion/test_pages.py` and `tests/ingestion/test_extract_worker.py`**

Update `tests/ingestion/test_pages.py` lines 77–107 for `PAGE_BATCH = 32`:
- `test_reads_every_page_in_batches`: `_StubConverter(40)` → `[(1, 32), (33, 40)]`.
- `test_page_count_a_multiple_of_the_batch_makes_one_call`: `_StubConverter(32)` → `[(1, 32)]`.
- `test_a_document_over_the_page_ceiling_is_refused_before_any_page`: `_StubConverter(50)` with `GROUNDLY_MAX_PAGES=40` → `stub.calls == [(1, 32)]`.

Add to `tests/ingestion/test_extract_worker.py`:
```python
def test_plain_text_extraction_imports_neither_transformers_nor_torch(tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers

    tok_file = tmp_path / "tokenizer.json"
    tok = Tokenizer(
        models.WordLevel({"<unk>": 0, "def": 1, "hi():": 2, "return": 3, "1": 4}, unk_token="<unk>")
    )
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.save(str(tok_file))

    code = (
        "import sys, huggingface_hub; from pathlib import Path; "
        "huggingface_hub.hf_hub_download = lambda *a, **k: sys.argv[2]; "
        "from groundly.ingestion import extract_worker; "
        "res = extract_worker._extract_plain_text(Path(sys.argv[1])); "
        "bad = [m for m in ('transformers', 'torch') if m in sys.modules]; "
        "assert res['chunks'] and not bad, bad"
    )
    sample = tmp_path / "hello.py"
    sample.write_text("def hi():\n    return 1\n")
    proc = subprocess.run(
        [sys.executable, "-c", code, str(sample), str(tok_file)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_whitespace_only_plain_text_returns_no_chunks(monkeypatch, tmp_path):
    from groundly.ingestion import extract_worker

    monkeypatch.setattr(extract_worker, "_bge_m3_tokenizer", _WhitespaceTokenizer)
    p = tmp_path / "blank.txt"
    p.write_text("   \n\t\n  ")
    assert extract_worker._extract_plain_text(p)["chunks"] == []
```
And a `@pytest.mark.slow` parity test `test_rust_docling_tokenizer_matches_overlength_paragraph_chunks` comparing `extract_worker.chunk_document(doc)` against `HuggingFaceTokenizer(AutoTokenizer...)` on a `>512`-token paragraph.

- [ ] **Step 2: Run fast tests to verify they fail**

Run: `uv run pytest -q tests/ingestion/test_pages.py tests/ingestion/test_extract_worker.py -k "imports_neither or whitespace_only or batches or multiple or ceiling"`
Expected: FAIL (`transformers` in `sys.modules` and `PAGE_BATCH == 16`).

- [ ] **Step 3: Implement worker changes in `groundly/ingestion/extract_worker.py`**
  - Set `PAGE_BATCH = 32`.
  - In `docling_pages()`, add `del first` immediately after `yield from split(first, 1, PAGE_BATCH)`.
  - Define `_BgeM3Tokenizer` wrapping `tokenizers.Tokenizer` (`no_truncation()`, `no_padding()`) loaded from `hf_hub_download(EMBEDDING_MODEL, "tokenizer.json", revision=HF_REVISION)` inside `_bge_m3_tokenizer()`; `__call__(text, add_special_tokens=False, return_offsets_mapping=False)` calls `self.raw.encode(text.rstrip(), add_special_tokens=add_special_tokens).offsets`.
  - Define `_RustDoclingTokenizer(BaseTokenizer)` in `_chunker()` (when `hasattr(tok, "raw")` use `tok.raw`; if a test monkeypatches `_bge_m3_tokenizer` with a custom object, handle gracefully) implementing `count_tokens`, `get_max_tokens`, and `get_tokenizer`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/ingestion && uv run pytest -m slow tests/ingestion/test_extract_worker.py -k "plain_text or rust_docling or title_only"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add groundly/ingestion/extract_worker.py tests/ingestion/test_pages.py tests/ingestion/test_extract_worker.py
git commit -m "perf(ingestion): direct tokenizers in worker and PAGE_BATCH=32"
```

---

### Task 7: Decision 60 Across Docs & Rules, `graphify update .`, and Full Gate

**Files:**
- Modify: `docs/groundly-spec.md` (§4 Extraction & §7 Decision 60)
- Modify: `docs/tech-stack/tech-stack.md`
- Modify: `docs/architecture/data-model.md` (`sparse_terms` `WITHOUT ROWID` & schema v4)
- Modify: `docs/architecture/retrieval.md` (`fused top-12`)
- Modify: `docs/architecture/agents.md` (batched `submit_tree` at `GATE_RERANK_POOL = 12`)
- Modify: `.claude/rules/architecture.md` (v4 upgrade rule, `32-page batch`, both MLX models converted to safetensors)

- [ ] **Step 1: Update docs via `/decision` rules**

Record **Decision 60** consistently across all six files:
- `docs/groundly-spec.md`: update §4 Extraction (`32-page batch`) and add Decision 60 in §7 (amending Decisions 48, 49, 56 — `store.db` v4 `WITHOUT ROWID` `sparse_terms` + `VALUES` CTE, single-connection `retrieve_many`, `RERANK_POOL = GATE_RERANK_POOL = 12`, `256 MiB` MLX cache + `.safetensors` `np.memmap` vocab + torch-free `f16` reranker conversion + padded micro-batch reranker + batched gates, direct `tokenizers` + `PAGE_BATCH = 32`, and why `pyturso 0.8.4`, `libsql 0.1.11`, and `IngestionPipeline` prefetch overlap were not adopted).
- `docs/tech-stack/tech-stack.md`: update Engine per platform (`256 MiB` MLX cache, `.safetensors` `np.memmap` vocab, `f16` reranker conversion, padded `[B, L_max]` reranker), Document extraction (`32-page batch`, direct `tokenizers`), and Storage alternatives (`pyturso` / `libsql` findings).
- `docs/architecture/data-model.md`: update `sparse_terms` note (`WITHOUT ROWID`) and add the **Schema version 4** paragraph (`v1/v2/v3 → v4` in-place upgrade).
- `docs/architecture/retrieval.md`: update rerank candidate count (`fused top-12`, down from `top-20`).
- `docs/architecture/agents.md`: note `submit_tree` batches its node retrieval (replacing "scores each node in turn") at `GATE_RERANK_POOL = 12`.
- `.claude/rules/architecture.md`: update `PAGE_BATCH` (`32-page batch`), schema upgrades (`v3 → v4` rebuilds `sparse_terms` as `WITHOUT ROWID`), and Apple Silicon safetensors conversion note (`bge-m3` and `bge-reranker-v2-m3` converted to safetensors in child processes).

- [ ] **Step 2: Check for stale doc/rule references**

Run: `grep -rn "16-page batch\|Schema version 3\|user_version = 3\|fused top-20\|scores each node in turn" docs/ .claude/rules/`
Expected: Only historical Decision 49/56 entries where appropriate; live descriptions reflect v4, `fused top-12`, batched gates, and 32-page batches.

- [ ] **Step 3: Refresh knowledge graph and run full verification gate**

Run:
```bash
graphify update .
uv run ruff check
uv run pyrefly check
uv run lint-imports
uv run pytest -q
uv run pytest -m slow tests/ingestion/test_extract_worker.py tests/llm/test_slow_models.py
```
Expected: All checks and tests pass with zero warnings/errors.

- [ ] **Step 4: Dispatch `spec-guardian` and `security-reviewer` on the branch diff (`git diff main...HEAD`)**

Verify schema upgrade boundary (`bundle.check_store_shape`), `store.db` privacy/layer boundaries, and Decision 60 invariants.

- [ ] **Step 5: Commit**

```bash
git add docs .claude/rules graphify-out
git commit -m "docs: decision 60 — store v4 WITHOUT ROWID, MLX batching, and worker tokenizers"
```
