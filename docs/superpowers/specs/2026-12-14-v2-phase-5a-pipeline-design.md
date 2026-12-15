# Groundly v2 Phase 5a — Verified extraction, shared cache and page-local chunking

**Design approved · 14 December 2026** · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 4 measurements](2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance)

[Implementation plan](../plans/2026-12-14-v2-phase-5a-verified-extraction-cache-and-chunking.md)

## Intent and scope

Rebuild a textbook index with a different chunker without running OCR again. Preserve the exact revision and page behind every passage. Show what this costs on a cold index and what it saves on a second build. Ship one PR with independently tested increments.

Today the extraction child sends finished chunks to RAG. Docling's HybridChunker consumes a native document and prepends heading context to the text. RAG encodes all chunks for the file and swaps them in one transaction. Hashing the linked path on both sides of extraction cannot detect a change that is reversed while the parser is reading. See the [Phase 3 review](../../v2/2026-12-13-phase-3-architecture-review.md#what-remains-open).

5a keeps the current single default representation, linked-source rules, model pins and search interfaces. It adds verified input snapshots, an engine-independent document format, two real chunkers, a disposable shared extraction cache, cache statistics and CLI management. Production uses structural chunking only after acceptance. Tests and benchmarks can select fixed-size through the same RAG pipeline. No temporary public chunker flag. Multiple representations, stricter search freshness, presets, local configuration, fusion changes, new OCR engines and semantic chunking follow in [5b–5e](2026-12-14-v2-phase-5-extension-proofs-design.md).

## Approaches

| Decision | Chosen approach and reason | Alternative and cost |
| --- | --- | --- |
| Process boundary | Keep parsers and OCR in the isolated child. Chunk in RAG so cache hits need no parser and later semantic chunking can share BGE-M3. | Chunking in the child couples replay to extraction. A third process adds lifecycle and transport work. |
| Document contract | Structured blocks preserve reading order, locators and headings across engines. | Plain text loses structure. Native documents couple every chunker to an engine. |
| Structural algorithm | Groundly owns the algorithm subject to the quality gate below. | Translating back to Docling adds a second conversion. Retain the proven Phase 4 path as the fallback during evaluation. |
| Persistence | One subject-local cache shared across classic RAG builds amortizes OCR. | Transient or per-index extraction repeats work across builds. A database adds another store to coordinate. |
| Data movement | Disk-backed JSON Lines allows bounded validation, replay and atomic publication. | Whole-document allocation increases peak memory. A live producer/consumer protocol complicates retries and isolation. |

## Ownership and the file lifecycle

Core owns the catalog, job, scanned identities and public and private contracts. RAG owns the file pipeline, cache, temporary files, tokenizer, chunking, embedding and index. Move orchestration out of RAG's HTTP handler. Keep protocols local to the service. No Docling classes, model imports or cache paths in Core. Keep torch out of long-lived Apple Silicon processes.

1. **Plan.** Preserve Core's incremental reconciliation against RAG's indexed revisions. Unchanged compatible files do no extraction or embedding. A missing or incompatible derived index needs a rebuild even if input digests match. A cache entry alone never proves that an index exists. Preserve [Phase 4 model preflight](2026-12-13-v2-phase-4-services-on-demand-design.md#what-is-installed). For any nonempty work list, ensure BGE-M3 and Docling before the first file, even on a fully cached rebuild. Missing assets may require the fetch process. A failed fetch fails the job once before any file outcome. Cache hits skip parsing and OCR model loading, not this installation check.
2. **Check eligibility and identity.** Retain file type and secret exclusions, input limits and linked-path protections. A cache hit cannot bypass eligibility or source revision checks. Check the actual source against Core's scanned SHA-256 on a hit. For a miss, copy one regular file into a private, exclusively created staging area, hashing as it is copied. Compare to the scanned digest before invoking the parser. Preserve format routing without exposing the original path to the parser. A hit skips this copy and extraction.
3. **Extract on a miss.** The child consumes only the verified snapshot. Keep offline loading, per-file isolation, page progress, timeouts, resource limits, cancellation boundaries and restart after a failed child. No parser startup for a valid hit. Keep the existing file-format support, title-only text recovery, notebook handling, image limits and no-readable-text behavior. A staged path must not alter format detection or allow external references to escape confinement.
4. **Validate.** RAG validates the complete staged stream incrementally before promoting or indexing it. On a hit, validate and replay the same pinned data. On corrupt or incompatible data discard that entry safely and try fresh extraction once. A bad fresh result fails this file. No unvalidated prefix becomes searchable.
5. **Publish and consume.** Atomically publish a complete validated cache entry when possible. An optional write failure leaves the validated staged document available for indexing. Read bounded page batches, chunk and embed in bounded batches. Preserve stable page and passage order. Stage output on disk as necessary to avoid retaining a whole document's vectors or chunks.
6. **Commit.** Recheck the linked source digest before the index swap on both paths. A mismatch fails this file and publishes no index under the wrong revision. Honor cancellation at the established safe boundary. Swap the file revision, all passages and all channel rows in one short SQLite transaction. No open write transaction during parsing, chunking or embedding. Readers see a coherent old or new version. Keep Phase 4's failure and retry semantics for file errors versus transient model failures. A cache entry can survive an aborted index operation if validated and keyed to the exact input revision.
7. **Clean up.** Release descriptors and remove snapshots, intermediate output and temporary embedding data on success, error or cancellation. Reap only abandoned Groundly-owned staging areas after crashes. Respect active work during unload, subject removal and cache clearing. Never modify linked files.

Distinguish optional cache writes from required staging. If there is no space to copy, validate or safely commit, fail that file with the cause. Never retry by parsing a mutable linked path. A worker crash retains Phase 4's job failure behavior. Neither jobs nor writes replay automatically.

## Intermediate document contract

Use a versioned, compressed JSON Lines stream. One header binds format version, identity and extraction provenance to the payload. Ordered records carry a page or a bounded part of an unpaginated input. Each block has a kind, verbatim extracted text, reading order, source locator and heading path. Preserve the structure needed to split paragraphs, table headers, rows and cells, list items, code lines, equations and headings. Keep unknown readable blocks as text. Retain empty page positions and title-only content. Never invent PDF page numbers for unpaginated material.

RAG checks identity, supported schema, types, record ordering, page ranges, locators, block bounds and complete termination. Bound compressed input, decompressed bytes, record size, nesting, pages and total output before allocating unbounded structures. A complete stream needs a verifiable end even when an otherwise valid last page was lost. Keep the existing page and extraction output protections or justify and test any new translation of those limits. No native object deserialization. Course content remains inert.

Only one page or bounded batch is needed to chunk. This bounds RAG's downstream working set. Record the extractor's own peak separately where possible. Do not promise constant memory inside Docling.

## Chunking and evidence

Both chunkers take the same document contract. They use the pinned BGE-M3 tokenizer and account for special tokens when enforcing the existing 512-token default. For paginated inputs a chunk belongs to exactly one physical page. Preserve unpaginated locators. A multi-page source element needs page-specific text provenance. If that cannot be established, surface a file failure rather than attributing later text to the first page.

Keep verbatim evidence and its source coordinates separate from constructed embedding text. Search, MCP, page reads and later evidence snapshots expose the original passage. Heading prefixes and repeated table context are never fabricated evidence. Keep [Phase 3 page semantics](2026-12-11-v2-phase-3-hybrid-retrieval-design.md#1-get_page-and-the-citation-resource) across HTTP, MCP and the grouped resource. Return every indexed chunk in order, with overlapping evidence intact so the full search passage still resolves. Keep original offsets internally for coverage checks. Never deduplicate by matching text.

**Ranking input.** Use the same bounded contextualized text for BGE-M3 dense and sparse encoding, BM25 and reranking as in Phase 4. Store or deterministically reconstruct this input independently of the verbatim passage. This keeps the quality comparison focused on chunk boundaries. Test that a heading can affect ranking without appearing as an invented prefix in an evidence response. Keep complete heading metadata regardless of truncation.

**Structural, the default after acceptance.** Group compatible adjacent blocks within their section and page. Keep meaningful headings, including standalone titles. Prefer whole blocks. On overflow split paragraphs by sentence, tables by row then cell, lists by item then sentence, and code by line. Keep equations whole when possible. An oversized indivisible unit falls back to safe text boundaries measured by tokens, with forward progress and no dropped content.

Overlap only within a forced split of one oversized logical block. Prefer full sentences or lines. Repeat table column headings as context only. Never overlap across pages or natural section boundaries.

**Fixed-size, test and benchmark selection in 5a.** Token windows have configurable size and overlap. Require positive size within the encoder budget and nonnegative overlap smaller than usable window capacity. Advance even after reserving context. Reset on page and file boundaries. Use a separate benchmark index with the same subject cache so comparisons cannot overwrite the student's default index.

**Evidence first.** Cap contextual metadata at 20% of the token budget, rounded down. Use remaining space for evidence, including unused context capacity. Prioritize relevant table column headings and the most specific headings. Trim distant ancestors and reduce optional overlap before splitting further. Verify the final encoded input length. Never rely on model truncation. Preserve all original content even when headings alone exceed the context cap.

## Cache identity, safety and lifecycle

A subject owns one RAG cache under `subjects/<name>/extraction-cache/<prefix>/<digest>.jsonl.zst`. No cross-subject sharing, provider sharing, writes to source folders or cache dependency for search. Everything here is derived private course material. Omit it and staging from exports and backups. Never log document text, paths or filenames in traces.

Compute a SHA-256 key from canonical, versioned data covering immutable source name, relative path, source byte revision, extraction engine and adapter version, model revisions, effective extraction settings and intermediate schema. Include format routing inputs. Exclude chunker, embedding settings unrelated to extraction, retrieval profiles and representation ID. The header must agree with the requested key. Check payload integrity separately. The key identifies inputs, so it cannot detect every mutation of the output.

- Write private files, validate before publication and atomically rename on the same filesystem. Refuse symlinks, traversal and unsafe locations for reads, writes, enumeration, cleanup and clear. Never follow untrusted links or deserialize instructions from a cache entry. On unsafe optional cache access, refuse that access, warn and use a safe independent staging path if available.
- On a miss, extract. On corruption, report and regenerate. On cache read, write or cleanup errors, warn and continue when indexing is otherwise safe. Retry cleanup during later maintenance. Do not hide an invalid fresh document, source mismatch or storage failure in the index.
- After a successful scan, evict obsolete revisions and explicitly removed or ignored materials. Keep extraction variants for current revisions across representation deletion. Never infer deletion from a partial job, missing worker request, cancellation or unplugged source. Core supplies committed revision and removal information through the worker contract, including scans with no new extraction work. RAG never reads Core's database.
- Subject deletion removes its cache with the RAG-owned data. Manual clearing can never remove a representation, installed model, accepted evidence or original. No size cap or time-based eviction in 5a.
- Report cache hits, misses, corrupt entries and write failures on the job. Surface actionable warnings without leaking course text into telemetry. A corrupt entry regenerated from source is a miss with a corruption count. Skipping unchanged material is neither a hit nor a miss.

## Student operations

| Command | Result |
| --- | --- |
| `groundly cache` | Per-subject entry counts, stored bytes and totals |
| `groundly cache apd` or `groundly cache --subject apd` | One subject’s usage. Use `--subject clear` for the valid subject named `clear`. |
| `groundly cache clear apd` | Clear only this subject's extraction cache |
| `groundly cache clear --all` | Explicitly clear all subject extraction caches |

Clear requires a subject or `--all`, never both. Test that bare `groundly cache clear`, even with `-y`, reports the missing target and deletes nothing. Explicit inspection never deletes anything. Confirm unless `-y` is supplied. Refuse clearing while any targeted subject is indexing. Name the conflict and check it before deleting anything. Serialize the check and operation against index starts and removal. Report actual results for filesystem errors. Listing and clearing require no model loads or downloads.

Use the existing CLI → Python client → Core HTTP → Mediary → private RAG route. Core owns and validates the DTOs. Keep the write perimeter, worker token, subject validation and existing error conventions. Regenerate OpenAPI and web types for public changes. No new MCP tools, UI or general settings commands.

## Acceptance and fallback

Compare with [Phase 4 at c19f3db](2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance) on the same machine and validated [APD input](../../v2/baseline.md), 200 files and 50 queries. Run the existing control before switching defaults. Hold model pins, engine, retrieval settings and query set fixed. Use isolated homes, install models ahead of timing, record actual hardware and inputs, and use medians of three comparable runs for timing and memory. Report per-query gains, losses and ranking changes. These are engineering limits, not claims of statistical significance.

| Structural default gate | Phase 4 (`c19f3db`) | Control (`a6e1563`) | Required | Task 8 single | 5a 3-trial median (`phase-5a-final`) | Status |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Exact page hit@8 | 0.940 | 0.940 | ≥ 0.920 (46/50) | 0.960 | 0.960 | Pass |
| Within one page hit@8 | 0.980 | 0.980 | ≥ 0.960 (48/50) | 1.000 | 1.000 | Pass |
| MRR within one page@8 | 0.835 | 0.835 | ≥ 0.815 | 0.840 | 0.840 | Pass |
| Cold index wall time | 240.7 s | 320.98 s | ≤ 264.77 s | 245.8 s | 256.74 s | Pass (-8.03 s) |
| Peak physical footprint | 8,930 MB | 7,838 MB | ≤ 9,823 MB | 9,073 MB | 8,194.1 MB | Pass |

**Three-trial acceptance decision (`phase-5a-final`, `accepted: true` — all 9 gates pass):**

- **Environment & pins:** MacBookPro18,1 (`macOS-27.3-arm64-arm-64bit-Mach-O`, 10 CPU cores, 16.0 GB RAM, Python `3.14.6`); `default_reader=docling`, `BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181`, `BAAI/bge-reranker-v2-m3@953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `docling-project/docling-layout-heron@8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`, `docling-project/docling-models@fc0f2d45e2218ea24bce5045f58a389aed16dc23`, `chunk_max_tokens=512`.
- **Revisions & trials:** `3` isolated, preinstalled trials against the 200-file, 50-query APD corpus (`0` missing/failed/skipped files). Phase 4 baseline at `c19f3db`; paired Phase 4 control capture at `a6e1563` (`phase-5a-control`); candidate code at `5652ce6` (`StructuralChunker` default since `dbfd63c`, after cold-path optimization improved the earlier `72e065b` median from `270.82 s` to `256.74 s`).
- **Cold trials (1 / 2 / 3):** Wall time `258.79 s / 256.43 s / 256.74 s` (median `256.74 s`, passing the `264.77 s` Phase 4 spec gate with `8.03 s` margin, and `64.24 s` faster than the paired `a6e1563` control run `320.98 s` on macOS 27.x); complete physical footprint `8,009.2 / 8,194.1 / 8,466.9 MB` (median `8,194.1 MB`, 100% complete physical samples `482/482`, `479/479`, `481/481` covering Core + RAG + extraction child); peak RSS `2,368.4 / 3,142.1 / 3,221.3 MB` (median `3,142.1 MB`); search `p50 = 566.4 / 580.0 / 579.2 ms` (median `579.2 ms`), `p95 = 830.2 / 822.5 / 863.0 ms` (median `830.2 ms`); `2,186` chunks, `283,788` tokens (`min 3 / p50 63.0 / p95 512.0 / max 512`); `1` child spawn, `200` child calls, `200` embed spans (`2,186` chunks embedded), `0` hits / `200` misses / `0` corrupt / `0` write failures, `200` cache entries (`597,747 B`), `1,090,371 B` staging peak, `0 B` staging leftovers.
- **Warm same-index reconstruction (trials 1 / 2 / 3):** Wall time `62.93 s / 64.99 s / 65.95 s` (median `64.99 s`, ~3.95× faster than cold); complete physical footprint `2,156.5 / 2,152.0 / 2,196.5 MB` (median `2,156.5 MB`); peak RSS `1,635.2 / 1,637.3 / 1,634.5 MB` (median `1,635.2 MB`); search `p50 = 556.7 / 560.2 / 607.3 ms`, `p95 = 809.7 / 829.2 / 860.9 ms`; `0` child spawns, `0` child calls, `200` cache hits, `0` misses, `200` embed spans (`2,186` chunks embedded), `659,456 / 598,016 / 598,016 B` staging peak, `0 B` leftovers; identical `0.960 / 1.000 / 0.840` retrieval quality.
- **Unchanged incremental indexing (trials 1 / 2 / 3):** Wall time `0.86 s / 0.94 s / 0.91 s` (median `0.91 s`), `200` unchanged files, `0` child spawns, `0` child calls, `0` extractions, `0` embeddings.
- **Fixed-size rebuild (`FixedChunker`, `size=512`, `overlap=64`, `bench-fixed`, trials 1 / 2 / 3):** Wall time `54.12 s / 56.29 s / 60.79 s` (median `56.29 s`), `0` child spawns, `0` child calls, `0` extractions, `200` cache hits, `0` misses, `1,212` chunks, `261,663` tokens (`min 4 / p50 141.5 / p95 512.0 / max 512`), `569,344 B` staging peak, `0 B` leftovers, `default` `index.db` byte-identical.
- **Synthetic multi-page stress & failure recovery:** A 120-page synthetic PDF (`57,034` tokens, `120` chunks, `min 444 / p50 483.0 / p95 490.0 / max 492`) indexed in `96.77 s` with `5,714.6 MB` peak physical footprint (`183/183` complete physical samples covering extraction), `2,252.8 MB` peak RSS, `900,403 B` staging peak and `0 B` leftover bytes. A subsequent mixed run failed `a-corrupt.pdf` cleanly (`status=failed`), indexed `z-recovery.md` (`status=indexed`), and kept both `z-recovery.md` and `large-synthetic.pdf` searchable.
- **Reviewed query differences (identical across all 3 cold & warm runs vs `phase-5a-control`):** `13` queries changed rank (`6` improved: `#3` 6→5 exact, `#13` 2→1, `#18` miss→5, `#32` 3→1, `#35` 2→1, `#39` 2→1; `7` regressed, all within top-5 with `0` misses: `#9` 3→4, `#12` 1→4, `#29` 2→3, `#31` 2→3, `#33` 3→5, `#36` 4→5, `#37` 1→4).
- **Extension and supporting diff (`main..5652ce6`):** RAG pipeline & extraction extensions (`document.py`, `document_io.py`, `staging.py`, `extraction_cache.py`, `chunking.py`, `spool.py`, `pipeline.py`, `index_store.py`, `extraction/extract.py`, `extraction/extract_worker.py`, `app.py`), Core/contracts/CLI/telemetry/web (`packages/contracts/`, `apps/server/`, `packages/client/`, `apps/cli/`, `packages/telemetry/`, `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`), and acceptance/benchmark harnesses (`bench/retrieval/`, `tests/`). All 9 `evaluate_trials` gates pass (`comparable_trials_ge_3`, `quality`, `cold_time`, `peak_footprint`, `footprint_coverage`, `warm_faster_than_cold`, `warm_zero_extraction`, `fixed_zero_extraction`, `unchanged_zero_work`).

Cold means an empty index and extraction cache. Warm reconstruction rebuilds the same index with valid cached extractions and must be faster than cold. A fixed-size rebuild over those entries must perform zero extraction for every valid hit. Unchanged incremental indexing must perform zero extraction and zero embedding. Report RSS separately from footprint, search p50/p95, chunk counts, token distribution, cache usage and failures. Stress a large document and report peak memory and temporary disk use. For the footprint gate require valid physical-footprint samples covering Core, RAG and live extraction children, including the extraction peak. Record sample coverage and measurement failures. A zero, partial process sum, unavailable peak or RSS fallback is inconclusive and cannot pass. Repeat affected trials with a working sampler.

**Stop on regression.** Require zero citation integrity regressions, silently dropped documents or lost meaningful blocks. Compare individual query changes even on a passing aggregate. If quality or integrity fails, keep HybridChunker as the production path, investigate and revisit the strategy before proceeding. The fallback is the prior working pipeline, never a silent per-file algorithm change. A missed performance bound also blocks acceptance. Record measurements and decisions here when run. No acceptance result is claimed by this design.

Required automated evidence includes the following.

- Fixtures covering supported formats, page-only titles, empty pages, unpaginated files, tables, code, lists, equations, long headings, oversized units and Unicode. Assert token bounds, source coverage, correct pages, overlap and verbatim search and page results through HTTP and MCP.
- A linked file replaced then restored during extraction, revision mismatch on both paths, unsafe links, malformed and truncated streams, decompression bounds, private cleanup on crash or cancellation and preservation of linked bytes.
- Exact cache reuse and invalidation, including version and setting changes, different chunkers, unavailable sources, no cross-subject reuse, corruption and optional versus required disk failures. Exercise cleanup even on an empty work list.
- Concurrent search during replacement, cancelled and failed files, child restart, unchanged reindex, missing index recovery, offline use, model unload protection and CLI confirmation, busy refusal, target isolation and global clearing. Verify trace privacy, contract drift and layer boundaries.

## Reviewable increments in one PR

1. Characterize Phase 4 behavior and reproduce the control.
2. Verify and isolate per-file snapshots.
3. Define the document contract and incremental serialization.
4. Separate the child and RAG stages and implement structural chunking.
5. Compare against HybridChunker and make the quality decision before building further.
6. Add shared cache publication, invalidation and recovery.
7. Demonstrate fixed-size chunking and reuse through product code.
8. Expose cache statistics and CLI management.
9. Record final performance, review architecture and security, and run acceptance.

## Approved implementation choices

Use a versioned header, ordered page records and a final count and payload digest with Zstandard compression. Use bounded logical records and explicit offsets for unpaginated text. Spool encoded batches privately before the atomic index swap. Bump derived index compatibility for changed chunk semantics so existing Phase 4 indexes rebuild through ordinary indexing. Use an internal benchmark composition choice for the second chunker, with no public override.

The builder chooses internal module names, concrete record fields, limit values within current safeguards, default overlap sizes within the agreed rules, batching, staging layout, HTTP routes, DTO names and compression library. Keep the existing model distribution and one student installation. Keep raw results, reference data and course materials out of version control.
