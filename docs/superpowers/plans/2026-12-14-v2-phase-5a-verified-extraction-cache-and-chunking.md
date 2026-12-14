# Phase 5a — Verified extraction, shared cache and page-local chunking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild an index from verified cached pages without repeating OCR and let students inspect and clear that cache.

**Architecture:** Core retains the catalog, job admission and public contracts. The existing extraction child writes structured pages from a verified file snapshot. RAG validates, caches, chunks and embeds them in bounded batches, then swaps a complete file in one transaction.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Mediary, Dishka, SQLite, SQLAlchemy, Typer, Docling, BGE-M3, tokenizers, Zstandard, pytest.

**Spec:** [Approved 5a design](../specs/2026-12-14-v2-phase-5a-pipeline-design.md) · [Phase boundaries](../specs/2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 4 control](../specs/2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance). Read these before execution.

## Global Constraints

- One PR on `v2-phase-5`. Commit each green task. Read `AGENTS.md` and the three binding rules. Run from the repository root. Retain the Phase 4 product path until the Task 8 quality decision. No student chunker switch, additional MCP tool, new web view or 5b configuration in this PR.
- Never edit a linked file. Keep model pins, installation preflight on every nonempty work list, offline loading, extraction isolation and Apple Silicon's no-torch rule for long-lived processes. Only the fetch process uses the network.
- Preserve the 300-second extraction progress timeout, 2,000-page limit, 100,000,000-pixel limit and 200 MiB extraction output guard. Never log text, queries, file names or paths in traces. Exclude staging and cache from export and backup.
- Preserve per-file cancellation, no automatic job replay, WAL, busy timeout and a coherent read snapshot. Never hold a write transaction across parsing or embedding. Retain availability and stale-hit behavior through 5a.
- Use only synthetic fixtures in git. Keep APD inputs, private paths, raw results and benchmark homes out of commits. Never stop or repurpose the student's running server.
- Run `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)` with each public contract change. Stage both generated files in the same commit.

## Review Focus

1. A synced PDF changes and is restored while being parsed. Only the verified bytes may reach the child (Task 2).
2. A valid-looking cache file loses its final record or is swapped while being checked. No partial or substituted passage enters search (Tasks 3, 9).
3. Repeated headings and a long Unicode table cross token limits. Preserve every source span and its correct page, without adding contextual text to a citation (Task 5).
4. A cancellation or crash interrupts a replacement. Readers see a complete revision and the next scan reconciles what was committed (Tasks 6–7).
5. A subject is literally named `clear`, or indexing starts while clearing all subjects. Inspection is harmless and a busy refusal deletes nothing (Tasks 11–12).

---

## File map and execution conventions

Paths below use these exact prefixes. Existing files are modified unless marked **new**.

| Prefix | Directory | Responsibility |
| --- | --- | --- |
| R | `services/rag/src/groundly_rag/` | Extraction child, document stream, cache, chunkers, file pipeline and derived index |
| S | `apps/server/src/groundly_server/` | Core module handlers, HTTP adapter, admission and composition |
| C | `packages/contracts/src/groundly_contracts/` | Private RAG and public API DTOs |
| W | `apps/web/` | Generated `openapi.json` and `src/lib/api/schema.d.ts` |
| B | `bench/retrieval/` | Control, measurements and comparison through real ports |

Each test step names a test and its essential assertions. Build the fixture in the listed test module using the existing fakes or a temporary directory. For each red/green pair run the indicated command twice. Red must fail for the named missing behavior, green must pass. Stage only that task's listed changes, check `git diff --cached --check` and commit with the indicated message. Tasks 1, 2, 3–4, 5–7, 8, 9–10, 11, 12 and 13 correspond to the nine approved increments.

### Task 1 — Capture the control and reject incomplete measurements

**Files:** B `run.py`, **new** B `comparison.py`, `tests/bench/test_retrieval_metrics.py`.

**Interfaces:** Consume `validate_corpus(corpus: Path) -> str` and `run_bench(*, label: str, queries_path: Path, corpus: Path, no_rerank: bool = False) -> Path`. Add `complete_footprint_mb(samples: dict[int, float | None], *, physical: bool) -> float | None` and `quality_passes(scores: dict[str, float]) -> bool` in `comparison.py`.

- [ ] Add `test_footprint_requires_every_live_process` with `assert complete_footprint_mb({1: 120, 2: None}, physical=True) is None`. Also reject empty, zero, nonfinite and RSS-only measurements. In `test_quality_limits_are_inclusive` use `assert quality_passes({"hit_exact@8": .920, "hit_within1@8": .960, "mrr_within1@8": .815})` and fail each metric just below its limit.
- [ ] Red · `uv run --locked pytest tests/bench -q`. Expect missing comparison functions.
- [ ] Keep existing best-effort samples for diagnostics. Record physical versus RSS provenance, descendants present, coverage of extraction, failed samples and complete peaks separately. Treat missing extraction coverage and partial peak measurements as inconclusive. Record per-query ranks, digest, pins, hardware, process tree and job counts. Ensure an isolated home and free port before starting. Never stop a server this run did not start.
- [ ] Green · repeat the bench tests. Before changing ingestion, run `uv run --locked python -m bench.retrieval.run --label phase-5a-control` with the verified 200-file corpus and 50 queries. Save the private result path. Verify 0.940 / 0.980 / 0.835 against `c19f3db`. Reconcile mismatches before using the control. Missing real inputs leave the gate unverified.
- [ ] Commit `test(bench): capture the Phase 4 control and validate footprint coverage`.

### Task 2 — Pin the bytes consumed by the parser

**Files:** **New** R `staging.py`, R `app.py`, `tests/security/test_linked_folders.py`, `tests/rag/test_app.py`.

**Interfaces:** Consume `RagFile` and existing format and digest checks. Add `snapshot(file: RagFile, work: Path) -> AbstractContextManager[Path]` and `workspace(root: Path) -> AbstractContextManager[Path]`.

- [ ] Add `test_replace_then_restore_during_parse` using synchronization either side of the child read. Assert `assert parsed == scanned_bytes` and `assert parser_path != original`. In `test_staging_cleanup` cover normal exit, cancellation, mismatch, storage failure, stale directories, a live concurrent owner and unsafe links. Assert `assert original.read_bytes() == before` after cleanup.
- [ ] Red · `uv run --locked pytest tests/security/test_linked_folders.py tests/rag/test_app.py -q`. The parser sees the linked path today.
- [ ] Check the original name and format exclusions first. Stage a single regular file under its original safe basename in a private per-operation directory, stream the copy and compare SHA-256. Reject link traversal and paths outside the owned root. Preserve the final original digest check. Clean in `finally` and reap abandoned staging only with proof of exclusive ownership. A required write failure cannot fall back to the source path. Keep file size checks and original-name secret detection ahead of copying.
- [ ] Green · repeat both files and verify stale model and unsupported-file outcomes still match Phase 4.
- [ ] Commit `feat(rag): extract from verified per-file snapshots`.

### Task 3 — Define a bounded, engine-independent stream

**Files:** **New** R `document.py` and `document_io.py`, `services/rag/pyproject.toml`, `uv.lock`, **new** `tests/rag/test_document_io.py`.

**Interfaces:** Add immutable `DocumentKey` (source, relative path, byte SHA-256, adapter and model revisions, format, effective settings, schema), `Block` (kind, text, heading path, order, locator and split boundaries), `Page` (ordinal, optional physical page, blocks). Provide `DocumentKey.digest() -> str`, `write_document(out: BinaryIO, key: DocumentKey, pages: Iterable[Page]) -> None` and `read_document(src: BinaryIO, expected: DocumentKey) -> Iterator[Page]`.

- [ ] Write `test_stream_round_trip_and_identity` with `assert list(read_document(stream, key)) == pages`. Verify canonical setting order, changed model/format/revision, empty page positions and unpaginated offsets. Add `test_bad_frame_never_validates` using `with pytest.raises(InvalidDocument): list(read_document(stream, key))` for lost footer, wrong key, reversed pages, duplicate fields, invalid locators, trailing data and excessive decompression. Supply a frame header declaring a window above 16 MiB and assert rejection before decoding its payload.
- [ ] Red · `uv run --locked pytest tests/rag/test_document_io.py -q`. Expect missing codec.
- [ ] Add `zstandard` directly to the RAG package and lock via uv. Use canonical UTF-8 JSON with sorted keys, compact separators and no nonfinite values. Version 1 has one header, ordered page records and a final count and SHA-256 of preceding uncompressed lines. Limit the Zstandard decoder window to 16 MiB before parsing any frame, including frames of unknown output size. Configure the writer to stay within that window. Bound compressed input and total expanded bytes at 200 MiB each, records at 16 MiB and JSON depth at 32 before materialization. Reject oversize records explicitly. Use bounded reads and exhaust the stream before publication. No pickle or native document objects.
- [ ] Green · `uv sync --locked` then repeat the test file. Verify the reader works with a non-seekable bounded stream.
- [ ] Commit `feat(rag): validate versioned compressed page streams`.

### Task 4 — Have the extraction child produce structured documents

**Files:** R `extraction/extract.py`, `extraction/extract_worker.py`, `tests/rag/stub_worker.py`, `tests/rag/test_extract_session.py`, `tests/rag/test_engine.py`.

**Interfaces:** Consume Task 3. Add `SubprocessExtractor.extract_document(self, path: Path, key: DocumentKey, output: Path) -> None` and child `extract_pages(path: Path, ocr_lang: str | None) -> Iterator[Page]`.

- [ ] In `test_document_session_reports_progress_and_recovers` assert `assert [p.page for p in pages] == [1, 2, 3]` with an empty middle page. Kill or stall the child, then assert the next file succeeds in a fresh child. In `test_document_preserves_supported_formats` assert `assert recovered == expected_text` for titles, scans, notebook cells, text, paragraphs, table cells, lists, equations and code. Check tabs, whitespace, heading carry and first-frame images.
- [ ] Red · `uv run --locked pytest tests/rag/test_extract_session.py tests/rag/test_engine.py -m "not slow" -q`. Expect missing document operation.
- [ ] Add a private document-output mode to the existing child protocol alongside the temporary legacy mode. Reuse routing, image limits, page progress, offline configuration and restart behavior. Write exclusively to the parent-issued staging destination. Preserve actual page provenance and source spans. Reject ambiguous cross-page attribution. Keep carried headings as context. Never synthesize page numbers for plain text.
- [ ] Green · repeat the test command and run `uv run --locked pytest tests/rag/test_engine.py -m slow -q` with real models. Validate title-only recovery and no extraction-only import of a model in Core.
- [ ] Commit `feat(rag): emit structured pages from the isolated extractor`.

### Task 5 — Split structural evidence without inventing cited text

**Files:** **New** R `chunking.py`, `services/rag/pyproject.toml`, `uv.lock`, **new** `tests/rag/test_chunking.py`.

**Interfaces:** Consume `Page`. Define immutable `Passage` with evidence `text`, `ranking_text`, page, heading path, source spans and token count. Define `Chunker.chunks(self, page: Page) -> Iterator[Passage]` and `StructuralChunker(tokenizer: Tokenizer, *, size: int = 512, overlap: int = 64)` implementing it.

- [ ] In `test_budget_and_verbatim_spans` assert `assert encoded_length <= 512`, `assert context_tokens <= 102` and `assert reconstructed_from_spans == original`. In `test_page_local_splits` cover combining characters, heading-only slides, duplicate headings, long rows, equations, lists and code. Check `assert len(source_pages) == 1` and no overlap across natural boundaries.
- [ ] Red · `uv run --locked pytest tests/rag/test_chunking.py -q`. Expect missing structural chunker.
- [ ] Declare direct `tokenizers` dependency using the existing lock resolution. Load the pinned tokenizer from the installed Docling folder outside the child. Slice original text by tokenizer offsets, never decoded approximations. Group adjacent blocks by section. Apply the [approved split hierarchy](../specs/2026-12-14-v2-phase-5a-pipeline-design.md#chunking-and-evidence). Prefer table headers and nearest headings within floor(0.20 × size). Reduce optional overlap first. Recount the final input including special tokens. Require progress or return a named error.
- [ ] Green · repeat the test file with stub and installed tokenizer cases. Verify imports do not pull Docling or torch into RAG on Apple Silicon.
- [ ] Commit `feat(rag): chunk structural evidence within page and token limits`.

### Task 6 — Stage bounded embeddings and swap all channels atomically

**Files:** **New** R `spool.py`, R `index_store.py`, `retrieval.py`, `tests/rag/test_index_store.py`, `tests/rag/test_retrieval.py`.

**Interfaces:** Consume `Chunker.chunks` and `Embedder.encode(texts: list[str]) -> list[Encoded]`. Produce `stage_vectors(pages: Iterable[Page], chunker: Chunker, embedder: Embedder, path: Path) -> int` and `IndexStore.replace_staged(self, file: RagFile, path: Path) -> None`.

- [ ] In `test_staged_swap_rolls_back_all_channels` inject a final channel failure and assert `assert visible_after == old_revision_hits` from another connection. In `test_bounded_batches_and_ranking_context` assert `assert max(batch_sizes) <= 32`, `assert ranked_text == passage.ranking_text` and `assert hit.text == passage.text`. Assert `assert not reader.conn.in_transaction` in the reranker, then test old schema refusal and ordinary rebuild.
- [ ] Red · `uv run --locked pytest tests/rag/test_index_store.py tests/rag/test_retrieval.py -q`. Expect missing staged replacement.
- [ ] Use a private, ordered SQLite spool with bounded dense blobs and validated sparse weights, no object serialization. Close the spool writer before swapping. Bump derived schema 5 → 6, keep ownership and pin checks. Store source spans and ranking text separately. Keep the public RagChunk unchanged. Read ranking text by candidate ID inside the existing search snapshot. Feed ranking text to dense/sparse encoding and FTS5 writes. Release the read snapshot before passing the resolved ranking text to the reranker. Fetch and delete old IDs in batches. Consume staged rows in order in one atomic replacement. Preserve deletion and legacy call paths during comparison.
- [ ] Green · repeat both files. Verify a simultaneous reader sees only old or new evidence and a lost index still triggers a rebuild.
- [ ] Commit `feat(rag): stage bounded embeddings and preserve verbatim citations`.

### Task 7 — Connect the candidate pipeline to a real index run

**Files:** **New** R `pipeline.py`, R `app.py`, `tests/rag/test_app.py`, `tests/rag/conftest.py`, `tests/conftest.py`, `tests/integration/test_core_paths.py`, `tests/security/test_trace_privacy.py`.

**Interfaces:** Consume Tasks 2–6. Move RAG's nested `_index_one` and run orchestration into `IndexPipeline`. Provide `IndexPipeline.index_one(self, file: RagFile, ordinal: int) -> RagFileOutcome` and `IndexPipeline.run(self, request: RagIndexRequest, stop: threading.Event) -> Iterator[RagIndexEvent]`. Inject the chunker via RAG composition only. Add `chunker: Chunker | None = None` to `create_app`. Pass a deterministic offline tokenizer to structural chunking in stub-worker fixtures, where model preflight is bypassed.

- [ ] Add `test_cancel_finishes_current_file_only` with `assert committed == [first]`, `assert done.cancelled is True`. In `test_context_is_never_cited` assert `assert hit.text in [c.text for c in page.chunks]` through HTTP and MCP, including repeated overlap and heading context. Assert ordered grouped resource results, empty past-end reads, no private text in traces and next-file recovery after parser failure.
- [ ] Red · `uv run --locked pytest tests/rag/test_app.py tests/integration/test_core_paths.py tests/security/test_trace_privacy.py -q`. Expect the new pipeline or evidence assertions to fail.
- [ ] Build a candidate revision using structural chunking in the real service. Keep the prior control commit recoverable by hash. Keep HTTP authentication, response streaming, operation tracking and work registration in `app.py`. In the pipeline use a single validated open stream, rewind that descriptor, stage vectors and recheck the linked digest before replacing. Preserve the existing transient model versus file failure policies and worker shutdown. Never select the old algorithm on a single-file failure.
- [ ] Green · repeat the focused tests plus `uv run --locked pytest tests/rag tests/integration tests/security -m "not slow" -q`. Record the candidate commit. No merge before Task 8.
- [ ] Commit `refactor(rag): run extraction and structural chunking as separate stages`.

### Task 8 — Decide whether structural chunking replaces HybridChunker

**Files:** B `comparison.py`, `tests/bench/test_retrieval_metrics.py`, R `extraction/extract.py`, `extraction/extract_worker.py`, `tests/rag/{stub_worker,test_engine,test_extract_session}.py`, [5a acceptance record](../specs/2026-12-14-v2-phase-5a-pipeline-design.md#acceptance-and-fallback).

**Interfaces:** Consume Task 1 reports. Add `compare(control: Path, candidate: Path) -> dict[str, object]` and a module entry point accepting both paths as positional arguments.

- [ ] Add `test_compare_rejects_mismatched_corpora_and_lost_files` with `assert report["accepted"] is False` for lost content even on improved metrics. Require matching input and query digests, model pins and query order. Verify `assert report["regressed_queries"] == [7]` for a known single ranking loss.
- [ ] Red · `uv run --locked pytest tests/bench -q`. Expect missing `compare`.
- [ ] Implement paired comparisons with per-query movement, missing files and the three unrounded thresholds. Run `uv run --locked python -m bench.retrieval.run --label phase-5a-structural` then `uv run --locked python -m bench.retrieval.comparison "$CONTROL" "$CANDIDATE"` using the two private report paths. Require 200 inputs, 50 queries, no integrity or content loss and ≥ 0.920 / 0.960 / 0.815. Inspect all changed queries.
- [ ] Green · repeat the bench tests. On any failure stop replacement, keep the working Phase 4 pipeline and report the cause for redesign. On pass remove the temporary legacy child mode and migrate its remaining callers and stubs to the real document reader and chunker. Re-run `uv run --locked pytest tests/rag tests/e2e -q`. Record the control, candidate and aggregate evidence only.
- [ ] Commit `test(rag): record the structural chunking decision against Phase 4`.

### Task 9 — Reuse validated pages without trusting cache paths

**Files:** **New** R `extraction_cache.py`, R `pipeline.py`, `staging.py`, **new** `tests/rag/test_extraction_cache.py`, `tests/security/test_linked_folders.py`.

**Interfaces:** Consume `DocumentKey.digest` and the document codec. Add `ExtractionCache.open(self, key: DocumentKey) -> AbstractContextManager[BinaryIO | None]` and `ExtractionCache.publish(self, key: DocumentKey, validated: BinaryIO) -> None`. Return a rewound verified descriptor on hit. Use typed cache errors to distinguish failures from misses.

- [ ] In `test_hit_rebuild_does_not_parse` assert `assert child_starts == 0` with valid installed assets and an absent index. In `test_corruption_or_replacement` assert `assert recovered_text == original` after truncation, changed payload or path swap. Cover different subjects, same file name in two sources, changed revision, language, adapter, model and schema, cache write denial and final source mismatch.
- [ ] Red · `uv run --locked pytest tests/rag/test_extraction_cache.py tests/security/test_linked_folders.py -q`. Expect no cache reuse.
- [ ] Scope keys under `subjects/<subject>/extraction-cache/<first-two-hex>/<digest>.jsonl.zst`. Use private exclusive staging, pinned parents, regular-file checks, safe atomic publication and no link following. On a hit check source bytes and replay validated data from the same open file. If replay validation fails, discard staged output and re-extract once. Never downgrade invalid fresh output. Preserve staging on optional publish failure. Check BGE-M3 and Docling installation before nonempty work even for hits.
- [ ] Green · repeat the focused tests and check cold and hit paths produce identical ordered passages and provenance.
- [ ] Commit `feat(rag): reuse verified pages within a subject`.

### Task 10 — Reconcile cache revisions and report job statistics

**Files:** R `extraction_cache.py`, `pipeline.py`, `app.py`, C `rag.py`, `api.py`, S `infra/rag.py`, `modules/indexing/{ports,application}.py`, `modules/jobs/{domain,application,adapters}.py`, `hosts/api.py`, W generated files, `tests/contracts/test_http_rag.py`, `tests/server/{fakes,test_handlers,test_jobs_store}.py`, `tests/integration/test_jobs_http.py`.

**Interfaces:** Add `CacheStats(hits: int, misses: int, corrupt: int, write_failures: int)`, zero-defaulted, on `JobDetail`. Carry single-file deltas and bounded warning codes through `RagFileOutcome` and `FileOutcome`. Add `RagIndexer.prune_cache(self, subject: str, current: list[RagIndexedFile], removed: list[RelativeFile]) -> list[str]` where `RelativeFile` carries source and relative path. Implement via `HttpRag` and authenticated `POST /cache/prune`.

- [ ] In `test_cache_totals_survive_restart` assert `assert (s.hits, s.misses, s.corrupt, s.write_failures) == (1, 2, 1, 1)` for a hit, corrupt miss, write-failed miss and unchanged item. In `test_empty_scan_prunes_only_confirmed_obsolete_revisions` assert `assert remaining == {current, other_variant, offline, unselected}`. Add `test_prune_warning_survives_empty_job_restart` with `assert reloaded.items == [] and reloaded.cache_warnings == ["prune_failed"]`. Cover cancellation, old job rows and rejected malformed counters.
- [ ] Red · `uv run --locked pytest tests/contracts tests/server tests/integration/test_jobs_http.py -q`. Expect absent stats and prune operation.
- [ ] Persist each outcome's cache data atomically with the job item. Migrate `jobs.db` v2 → v3 with nullable JSON for old rows and compute totals on detail reads. Keep material records separate. After a successful scan send only committed identities and explicit removals, even with no extraction work. Never interpret absence or temporary unavailability as removal. Validate paths and scope. Propagate cleanup warnings even with zero file outcomes via `IndexRun.cache_warnings: list[str]` through JobRunner and `Job.finish` to a nullable JSON field on Job and a default-empty list on JobDetail. Retry cleanup on later scans. Drop the cache on subject deletion. Regenerate contracts.
- [ ] Green · repeat the focused command and `uv run --locked pytest tests/architecture -q`. Verify recovery after a failed cleanup and no attempts to touch other programs' caches.
- [ ] Commit `feat(indexing): reconcile extraction revisions and persist cache outcomes`.

### Task 11 — Prove fixed-size chunking on the same extracted pages

**Files:** R `chunking.py`, **new** B `rebuild.py`, `tests/rag/test_chunking.py`, `tests/rag/test_extraction_cache.py`.

**Interfaces:** Add `FixedChunker(tokenizer: Tokenizer, *, size: int = 512, overlap: int = 64)` implementing `Chunker.chunks`. Provide benchmark-only `rebuild(home: Path, request: RagIndexRequest, chunker: Chunker) -> list[RagFileOutcome]` using `IndexPipeline.run`.

- [ ] In `test_fixed_window_progress_and_reset` assert `assert reconstructed_from_spans == original` across adjacent pages. Reject zero size, size above 512, negative overlap and overlap at or above usable capacity. In `test_two_indexes_one_extraction` assert `assert (extractions, indexes) == (1, 2)` and compare identical extraction digests.
- [ ] Red · `uv run --locked pytest tests/rag/test_chunking.py tests/rag/test_extraction_cache.py -q`. Expect missing fixed-size strategy.
- [ ] Reuse token offsets, the final token check and context budget. Validate overlap after reserving special tokens and context. In an isolated benchmark home run the second strategy through production RAG composition with a distinct index ID and the same cache. Keep the public API unchanged. Never directly mutate the active production index.
- [ ] Green · repeat both files. Verify a fixed-size rebuild performs no OCR and leaves the structural index byte-identical while closed.
- [ ] Commit `feat(rag): compare fixed-size windows against shared extraction`.

### Task 12 — Inspect and clear caches safely from the CLI

**Files:** R `app.py`, `extraction_cache.py`, C `api.py`, `rag.py`, S `modules/system/{__init__,application,ports}.py`, `modules/jobs/application.py`, `modules/subjects/application.py`, `container.py`, `infra/rag.py`, `hosts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, W generated files, **new** `tests/integration/test_cache.py`, `tests/{client/test_client,cli/test_cli,server/test_job_runner,security/test_perimeter}.py`.

**Interfaces:** Add `CacheUsage(subject: str, entries: int, bytes: int)`, `CacheListing(items: list[CacheUsage])`, `CacheClearResult(cleared: list[CacheUsage], failures: dict[str, str])`. Core exposes `ListCache` and `ClearCache` via Mediary with a narrow `CacheAdmin` port. The port defines `async def list_cache(self, subjects: list[str]) -> CacheListing` and `async def clear_cache(self, subjects: list[str]) -> CacheClearResult`. Add client methods `cache(self, subject: str | None = None) -> CacheListing` and `clear_cache(self, *, subject: str | None = None, all_subjects: bool = False) -> CacheClearResult`.

- [ ] In `test_cache_clear_is_explicit` assert `assert deletions == []` for bare `cache clear -y`, conflicting targets, declined prompts and `cache --subject clear`. In `test_clear_all_races_index_start` synchronize the two operations and assert `assert status == 409 and removed == []` when indexing wins. Exercise clear winning, removal races, unsafe paths, partial I/O failures, an unknown subject, invalid Origin and worker authentication. Verify `assert before_hits == after_hits`.
- [ ] Red · `uv run --locked pytest tests/cli tests/client tests/integration/test_cache.py tests/server/test_job_runner.py tests/security/test_perimeter.py -q`. Expect missing commands and routes.
- [ ] Implement `GET /api/cache` with optional subject and `POST /api/cache/clear` with exactly one target. Validate names and worker replies, resolve global targets from Core's subject catalog, send explicit targets to private `POST /cache/list` and `POST /cache/clear`. Order target admission locks consistently. Use the same short reservation guard at job transition to running and removal as at clear admission. Reject busy targets before deleting any file. Hold reservations across worker I/O, release on all exits, and independently guard RAG's in-flight set through actual completion. Avoid holding the job runner's state lock during HTTP. No model loads.
- [ ] Wire commands through the Python client. Parse `cache [SUBJECT]` and `cache --subject clear` as inspection, `cache clear SUBJECT` and `cache clear --all` as mutations. Require confirmation unless `-y`. Report per-subject entries and bytes, totals, failures and job warnings. Regenerate contracts.
- [ ] Green · repeat focused tests plus `uv run --locked pytest tests/architecture tests/integration/test_models.py -q`. Check global clear does not touch source files, indexes or models.
- [ ] Commit `feat(cli): inspect and clear extraction caches through Core`.

### Task 13 — Record the acceptance decision

**Files:** B `run.py`, `comparison.py`, `rebuild.py`, `tests/bench/test_retrieval_metrics.py`, `tests/e2e/test_acceptance.py`, [5a spec](../specs/2026-12-14-v2-phase-5a-pipeline-design.md), [architecture map](../../v2/architecture-map.md).

**Interfaces:** Add `evaluate_trials(trials: list[dict[str, object]]) -> dict[str, object]` to B `comparison.py`. Extend `python -m bench.retrieval.run` with `--phase-5a --trials 3`.

- [ ] In `test_trials_require_complete_evidence` assert `assert report["accepted"] is False` for incomplete footprint coverage, fewer than three comparable trials, cold median above 264.77 s, footprint median above 9,823 MB, warm time ≥ cold time, repeated extraction on a valid hit or any embedding of unchanged files. Exercise equality at both maximums. Add `test_cache_clear_preserves_search_and_page` to the real end-to-end suite with `assert after == before`.
- [ ] Red · `uv run --locked pytest tests/bench -q`. Expect missing trial evaluator.
- [ ] Orchestrate three isolated, preinstalled trials. Measure cold indexing and same-index reconstruction via the same running product path, starting with equivalent model state. For warm reconstruction stop the benchmark server, remove only its disposable derived index, preserve its catalog and cache, restart and repeat the same model preparation outside timing. Measure unchanged indexing before clearing anything. Run Task 11's alternative rebuild separately. Count child calls, embeddings, cache events, tokens, chunks, temporary disk peak and process coverage. Include a large synthetic multi-page stress run and failure recovery. Preserve per-query detail only in ignored results.
- [ ] Green · repeat bench tests, then run `uv run --locked python -m bench.retrieval.run --label phase-5a-final --phase-5a --trials 3` and compare each retrieval run against the saved control. Require Task 8 quality again and every performance and integrity check in the [acceptance table](../specs/2026-12-14-v2-phase-5a-pipeline-design.md#acceptance-and-fallback). Report p50/p95, RSS and footprint separately. An unavailable measurement blocks acceptance.
- [ ] Run `uv sync --locked`, `uv run --locked pytest`, `uv run --locked --all-packages lint-imports --no-cache`, `uv run --locked --all-packages pyrefly check`, `uv run --locked --all-packages ruff check src apps packages services tests bench` and `(cd apps/web && pnpm run gen:api && pnpm run check)`. Require passing checks and no generated drift. Verify worker death, offline preinstallation and unload protection against Phase 4. Review the complete branch with the security and adversarial reviewers. Resolve material findings and repeat affected gates.
- [ ] Record measured results, hardware, pins, trial count, control/candidate revisions, reviewed query differences and extension diff in the spec. Record any unmet gate without claiming completion. Mark diagram features built only on delivery. Check staged paths exclude raw results, reference files and course material. Commit `docs(v2): record Phase 5a quality, reuse and resource measurements`.
