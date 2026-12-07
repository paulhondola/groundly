# Phase 1 · Groundly as a modular monolith

**Implementation specification · decision 62 · 6 December 2026 · baseline 91f1c44**

[Implementation plan](../plans/2026-12-06-phase-1-modular-monolith.md) · [Master specification](../../groundly-spec.md) · [Phase 2 · Observability](2026-12-06-02-observability-design.md) · [Phase 3 · Research](2026-12-06-03-research-design.md)

## Purpose and scope

A student indexes a course, selects an installed agent and asks it to map the course, write questions or grade answers. A maintainer adding a harness, reader or reranker should change the relevant adapter, its registration and its tests. The orchestration, citation rules and storage guarantees should survive the swap.

Keep one local installation and one Python distribution. Use the existing import rules and contract tests to enforce module separation. Splitting the package into uv workspace members adds release coordination without isolating conflicting model dependencies. Use ACP for Groundly-launched agents and MCP for tools. Keep the warm extraction subprocess and process-wide model instances. The user has one machine and primarily waits for indexing. Reuse earlier work before introducing inter-process optimizations. Distributed scheduling, a model daemon, dynamic plugins, new binary transports and a second native launcher are outside this phase.

This document defines the Phase 1 target. It does not certify that the baseline meets it. The [use cases](../../use-cases/knowledge-base.md), [page chores](../../use-cases/student-modes.md), [interchange](../../use-cases/sharing.md) and [security rules](../../infrastructure/security.md) remain release requirements. The earlier ACP experiment supplies implementation evidence. The parallel host-observability proposal at commit `924a59a` supplies no permission to weaken isolation, retain raw content or export traces.

## Release boundary

| Required for Phase 1 | Deferred |
| --- | --- |
| One registry for ACP profiles, capability-driven selection, scoped MCP, protected launch qualification and manual fallback | Native launchers, automatic plugin discovery, comparative host experiments |
| A swappable page reader, independent chunking, compatibility planning and preview through a disposable extraction job | Browser upload transport, persistent page cache and a visual side-by-side inspector |
| Shared lazy models, selectable search stages and a replaceable reranker with stable gate behavior | Additional model downloads, a change to the portable embedding pin, inference daemon or IPC redesign |
| Structured operation facts available to callers and tests | Phase 2 persistence, viewer and export decisions, Phase 3 profiles, datasets and research UI |

A second production model is unnecessary for acceptance. Exercise a second implementation through the same registration and execution paths with deterministic fixtures. A model requiring different semantics, permissions or an index migration receives its own compatibility review.

## Execution paths and ownership

```mermaid
flowchart TD
  UI[Student page] --> Web[Web routes]
  Web --> Run[Page runner]
  Run --> ACP[ACP client and host profile]
  ACP --> Host[Installed agent]
  Host --> Scoped[Scoped stdio MCP]
  Outside[Independent MCP host] --> MCP[Groundly tools]
  Scoped --> MCP
  CLI[CLI] --> Index[Ingestion]
  Web -. future upload .-> Index
  CLI --> Search[Search]
  MCP --> Search
  MCP --> Gates[Topic and question gates]
  Gates --> Retrieve[Retrieval]
  Search --> Retrieve
  Index --> Worker[Warm extraction worker]
  Index --> Models[Local models]
  Retrieve --> Models
  Retrieve --> Store[Subject store]
  Index --> Store
  Gates --> Store
```

The arrows describe work, including calls between processes. For Python imports retain clients → domain modules → foundations. Keep client wiring in the clients, model construction in `groundly/llm` and storage primitives in `groundly/core`. Agents may use retrieval. Retrieval never imports agents. Keep the import-linter contract current. Web routes must avoid eager model imports. Shared logic moves to the lowest appropriate existing module only when a second caller needs it.

| Module and current starting point | Caller provides | Module guarantees and hides |
| --- | --- | --- |
| Selection · `web/run_providers.py`, `web/schemas.py` | Saved preferences or explicit choices | Validated selection, availability and reasons. The adapter owns executable discovery, catalog interpretation and host quirks. |
| Execution · `web/driver.py`, `web/runs.py` | Chore, subject, optional topic and selection | Queue, revalidation, timeout, cancellation and one terminal result. ACP wire messages stay in `web/acp_driver.py`. |
| Tool access · `web/run_flows.py`, `mcp/page_flow.py` | Flow and locked subject | One allowlist, scoped reads and writes, gate outcomes independent of agent prose. |
| Extraction · `ingestion/extract.py`, `ingestion/extract_worker.py` | Validated source and reader settings | Ordered pages, original numbering, blank-page progress and typed failures. Reader owns conversion and OCR. |
| Chunking · `chunk_pages` | Normalized pages and chunk settings | Verbatim text, page citation, heading carry and token limits. Whole-document formats retain their existing routes. |
| Embedding · `llm/embeddings.py` | Ordered texts and compatible model identity | One dense row and sparse weights per input for the current index. Stream bounded indexing batches. Hide device, backend and idle unloading. |
| Retrieval · `retrieval/vector.py` | Queries, subject scope, optional material and validated strategy | Ordered cited hits per query. Own channel execution, fusion, candidate selection and missing-row handling. |
| Reranking · `llm/rerank.py` | Ordered query–candidate pairs | One finite score per pair in input order. Own batching, tokenizer locking and backend. |
| Gates · `agents/topics.py`, `agents/verifier.py` | Proposed items and evidence | Validate citations and re-retrieve under gate-owned settings before writing. Preserve accepted and rejected counts and reasons. |

### Configuration follows the module

Use explicitly registered implementations and the project's typed validation. A setting has an owner, supported values or limits, default and scope. The CLI and web clients consume the same validated choices. Show a human-readable reason for unavailable options. Reject unsupported explicit choices before work starts. Missing settings in existing configurations retain current defaults. Distinguish requested, resolved and host-confirmed values. Unconfirmed host defaults remain unknown.

| Scope | Examples | Change consequence |
| --- | --- | --- |
| Subject | Reader, OCR model or language, chunking, embedding pin | Check compatibility before skipping known hashes. Explain the affected stages and obtain an explicit rebuild choice. |
| Retrieval call | Channels, fusion, candidate pool, reranker and top K | Validate against indexed representations. Preserve the original index. |
| Agent run | Harness, available model and effort | Freeze requested selection at enqueue. Revalidate when starting. Never silently switch hosts. |
| Product policy | Tool scope, citation checks, gate retrieval settings | Owned by Groundly. Exclude from user presets. |

Use existing selection and model code as the first adapters. Adding a new setting may require a control and a schema change. Adding another implementation with existing capabilities should reuse those controls. Avoid a universal settings language. The student page keeps subject choice, materials, host and ordinary preferences. Reserve comparative tuning screens for Phase 3.

### ACP execution and isolation

The ACP experiment [documented on 5 December](2026-12-05-acp-agent-driver-design.md) landed in main at 91f1c44. The baseline driver registry can launch Claude, Codex and agy via ACP. Decision 62 supersedes the native launch mechanics recorded in decisions 55 and 57. **Protocol support and permission enforcement are separate release criteria.** Audit mode can report activity after it ran. Stopping afterwards cannot undo a side effect.

Preserve the existing AgentDriver, RunHandle and neutral RunEvent seam. Concentrate launch arguments, skill delivery, configuration IDs and version-dependent behavior in host profiles or narrow adapters. Keep the page queue at one active run and ten waiting, with existing stop identity checks and process-group cleanup. Independent hosts continue using general MCP without entering the page queue. Groundly never acquires a generation key or constructs an LLM client.

**Protected launch requirement.** Qualify each supported host version against the isolation guarantees in decision 57. Require evidence that forbidden effects are absent or can be refused before execution. Stop on a violation and record isolation separately from task success. Mark an unqualified host unavailable for protected chores. If no host qualifies, show that limitation and keep independent MCP usable. Shipping audit-only chores under a weaker promise requires an explicit security decision. The release qualification record must name the host and adapter versions, platform, flow, test fixture and observed result. A changed binary or configuration invalidates that evidence until compatibility is established.

#### Selection and run contract

1. Derive discovery and resolver entries from the same ordered set of trusted AcpProfile definitions. Reject duplicate or malformed IDs before probing. Resolve the existing IDs `claude`, `codex` and `agy` unchanged. Host-specific launch arguments and skill delivery stay behind the adapter. A request can select an ID, never an executable, command line, package, arbitrary environment or MCP URL.
2. Keep `GET /api/runs` and the existing start, stop, queue and stream routes. Preserve `provider`, `model` and `effort` in RunSelection. Make registry membership authoritative instead of duplicating a Python literal, a driver tuple and a Svelte allowlist. Keep a bounded string ID in the public schema and validate it on the server against the trusted registry. Return labels, supported models and efforts, default model when known, and availability with a bounded reason. Render labels as text and use a generic icon for a new ID.
3. Read existing browser preferences defensively. A saved ID absent from discovery requires a new choice. Never turn a missing catalog into permission to accept arbitrary model strings. Preserve `provider_unavailable`, `catalog_unavailable` and `invalid_selection`. Reject unsupported options before launching a chore. If a selected option cannot be applied during the handshake, stop before prompting. Omitted options retain host defaults. Don't claim a default was observed unless the host reported it.
4. Queue the immutable request, resolve it again at the head and recheck subject, scope and policy. Preserve first-use confirmation, `already_queued`, `queue_full`, FIFO dispatch and removal by waiting ID and the 20-minute limit. A failed launch cleans the private outcome file, returns the existing failure and allows the next job to start. Stop targets the displayed ID and start time. Stop, timeout and shutdown must reap descendants even if the leader already exited.
5. Treat host and adapter discovery as execution of local software. The baseline can fall back to `npx`, which can fetch code. A protected profile must identify the actual adapter being run. A launcher path alone cannot prove the package version. Never automatically fetch an unverified package during discovery. Reuse a qualified installed adapter or report setup required. No package manager is added to the Groundly installation.
6. Feed ready, tool, audit and terminal events through the existing neutral driver interface. A missing terminal event, malformed stream or stop race must settle the attempt exactly once. Record denied requests and unasked actions separately. A host message is never proof of an accepted submission. Preserve a confirmed gate commit even when Stop wins the UI race.

| Flow | Exact tools from `web/run_flows.py` | Write authority |
| --- | --- | --- |
| map | outline, get_page, search, submit_tree | First map only. Preserve an existing winner. |
| write | list_subjects, progress, topic, search, get_page, submit_questions | Question gate for the locked subject. Filter subject listing to that subject. |
| grade | review_answers, get_page | Review pending answers for the locked subject. |

Use a scoped stdio server under both `serve` and `start`. Enforce the flow and subject before local execution or warm forwarding. Never let discovery metadata, display labels or a forwarded marker grant access. Test a cross-subject request and a forbidden tool against both paths. Validate isolation independently of the flow server since a host may have other tools. An after-the-fact audit is diagnostic only.

### Extraction and reuse

Keep one warm worker per indexing run. The parent owns a private staging directory, input and output limits, per-page timeout, cleanup and worker replacement. The current JSON Lines control channel and capped result file suffice. Preserve image guards before any reader. Never interpret a path from a document as a command or destination.

Keep the logical reader → pages → chunker seam within the worker. Today the page value is a one-page DoclingDocument. Test a second reader against that representation before generalizing it. An OCR-only change can stay inside the Docling adapter. The MinerU benchmark is evidence of another reader shape, not approval to ship it. Review licensing, resources and decision 37 before adopting any generative implementation.

#### Reader and indexing contract

Keep the parent-facing `SubprocessExtractor.extract(path, ocr_lang)` result compatible with Extraction and ChunkData. Resolve a registered reader and typed options for the indexing job. The worker maps the identifier to trusted code. No module path or arbitrary executable may arrive over the wire. Existing requests without reader settings select the current Docling and RapidOCR behavior. Reject unknown settings before processing. Keep the worker protocol private and version the extension if older workers can misinterpret it.

For paged inputs, read the document once in ascending original page order. Require a page record even for a blank page. Emit exactly one completion notification per finished page, preserve heading carry across blanks and keep citations on the original page. Fail on duplicate, missing expected or out-of-order pages. Whole-document formats keep existing nullable page semantics. A preview consumes the same normalized output with a bounded page range and an isolated temporary destination. If a preview starts mid-document, recover preceding heading context or mark it incomplete. Never present a missing carry as the final heading. The preview must never create a subject, change counts or write to the bank, store or progress database.

The parent checks result size before decoding, validates the result shape, positive page numbers where present and nonnegative token counts, and rejects corrupted or stale output. Keep model-unavailable failures distinct from parser failures. Preserve current timeout, crash replacement, retry and file-limit behavior. Failed preview or cancellation removes temporary material. Only ingestion commits successfully validated chunks and embeddings.

**Follow-on browser integration.** For a future subject drop target, stage uploaded bytes under generated local names, validate filenames, types, sizes and subject ownership, and preview in a disposable job. Reuse the same ingestion checks as CLI indexing. No subject writes before confirmation. Cancel and clean up on failure. Before accepting any bytes, require loopback access and an exact same-origin browser request, with no CORS. Reject simple form submissions. Bound the streamed body independently of declared length. A dedicated binary upload route needs explicit review against the current JSON-only write policy. Preserve the existing JSON guard for confirmation and every other write. Only ingestion may commit materials. Render previews as inert text or bounded raster images. Never open arbitrary uploads as active content on the page origin. The extraction inspector may consume normalized pages in Phase 3.

**Deferred cache policy.** If enabled, cache completed normalized pages under the workspace, outside portable subjects, keyed by source digest, reader and OCR revisions, language, normalization version and relevant settings. Protect them like course text. Bound size, allow clearing, remove entries when the last owning source is removed and exclude them from shares and backups. A miss, corrupt entry or unknown revision triggers extraction. Never rely on the cache to resolve a citation.

| Change | Earliest work to redo |
| --- | --- |
| Source bytes, reader, OCR or normalization | Extraction for affected sources |
| Chunk policy or its tokenizer | Chunking from compatible pages, otherwise extraction |
| Embedding identity | Embedding from compatible chunks, subject to manifest migration |
| Compatible engine change under decision 48 | No rebuild after parity checks |
| Search settings or supported reranker | Next retrieval only |

Treat imported manifest values as compatibility evidence only. They must never choose executable code, activate a different adapter or authorize a model download. Require a trusted local selection for changes. Before deduplication compare the requested identity with the manifest. Old subjects with insufficient provenance remain readable under existing compatibility rules. Never infer a match for a new reader. Refuse incompatible incremental writes. Initially allow a rebuild into a fresh ordinary subject so old progress and citations survive. An in-place replacement that changes chunk IDs needs a separate migration design. Preserve the pinned BGE-M3 interchange contract. Selecting an incompatible embedder requires a manifest decision and import tests.

### Retrieval and shared resources

Keep the current hybrid strategy as the default. Compose dense, sparse and BM25 channels, reciprocal rank fusion, optional reranking and top K inside VectorRetriever. A dense-only strategy bypasses unused searches. Request only representations supported by the index. Keep raw fusion and reranker scores distinguishable. Validate dimensions, row counts, finite values and pair alignment before writes or ranking. Keep the default rerank pool of 12 subject to top K. Release the shared read connection before scoring. Test batch and single-query behavior together.

The tree gate forces reranking and the question verifier skips it today. An exploratory strategy cannot change either policy. Preserve per-file transaction rollback on embedding failure. Keep lazy model sharing and idle unloading within each process, including the Apple Silicon import constraints. Preserve stdio forwarding to a compatible warm start process for search and both submission tools. Never retry a possibly committed write. Separate CLI processes may load separate weights. Consolidate worker code only where two real consumers share behavior.

#### Settings, resource lifetime and ranking

Apply explicit supported call options first, then compatible workspace settings, then shipped defaults. A subject's recorded identity constrains every indexing call. A missing configuration field inherits its default. A supplied but unsupported value fails before mutation. Never use truthiness to replace an explicit false. Keep ordinary search and gate-owned strategy selection separate.

| Input | Default and validation | Testable consequence |
| --- | --- | --- |
| Reader and OCR language | Docling, rapidocr-onnxruntime, existing language validation | Existing language refusal remains. Reader drift is detected before hash skipping. |
| Embedding | Existing BGE-M3 identity, including revision, 1,024 dimensions, manifest dtype and normalization | Incompatible vectors cannot be reused. Keep the existing format and re-embedding path. |
| Search channels | Dense, learned sparse and BM25. Require a nonempty supported set without duplicates. | Dense-only skips lexical lookups. BM25-only skips the encoder. The default fuses all three. |
| Candidate depth and fusion | 50 per channel, reciprocal rank fusion constant 60. Require positive bounded integers. | Preserve current score, vote and chunk-ID tie order. No reranker sees candidates outside the material filter. |
| Reranking | Enabled, BGE reranker v2 M3, pool 12. Feed at most the larger of pool and requested K from available candidates. | Disabling scoring avoids loading the model. Empty results skip scoring. |
| Output | Default top K of 8, respecting current caller limits | Return at most K live hits with chunk ID, original text, filename, page, heading path and score. |

Keep these controls typed inside their owning modules. Existing public flags and tool shapes remain compatible. Phase 1 proves alternate settings via direct calls and fixtures. Exposing all knobs to students, adding new MCP parameters and saving named profiles are outside scope. Apply existing external request limits before model work. No new unbounded controls enter external requests.

For ingestion, preserve `encode_stream` and consume aligned dense rows and sparse weights in bounded batches. For retrieval, preserve `encode` and `retrieve_many` ordering, including repeated queries. A scorer must preserve the order of submitted pairs. Count mismatches or nonfinite values fail the operation. Never pad, silently truncate or retry a failed rerank as an unranked search. Preserve the existing topic gate's fixed model, pool, cutoff and source limit. An alternate search scorer cannot inherit its threshold.

Model construction remains lazy. Reuse the existing shared embedder and reranker for the default identity. An injected test or alternate model cannot replace the process default. Keep scoring serialized where the tokenizer mutates shared settings. Do not unload during active inference or an open embedding iterator. Release resources on exceptions and cancellation. Different processes may hold different copies.

### Handoff to observability

Keep the following facts available at the owning call sites. Phase 1 tests may inspect typed results or existing events. They require no trace database, background recorder or logging of payloads.

| Owner | Facts Phase 2 can observe |
| --- | --- |
| Runner | Attempt identity including pre-launch failure, selected profile, requested and confirmed options, lifecycle, timeout and stop |
| ACP and MCP | Host call identity where supplied, local execution identity, tool name, route, audit action, gate counts and write certainty |
| Ingestion | File ordinal, compatibility decision, page and chunk counts, failure category, worker replacement and commit or rollback |
| Retrieval | Caller, actual channels, batch sizes, candidate counts, rerank choice, score kind and stage completion |

A repeated tool name is never a reliable join key. Preserve an authoritative gate outcome even if the adapter cannot pair it with a particular ACP call. Keep ambiguous associations unknown. Phase 2 owns cross-process trace propagation and storage.

## Delivery and exit criteria

Pin default CLI, MCP and page behavior before refactoring. For every gate, retain evidence from the same revision being qualified. Mark missing evidence explicitly. A fixture proves integration, while an installed host or actual model needs separate qualification.

Test anchors include `tests/web/test_acp_driver.py`, `tests/mcp/test_page_flow.py`, `tests/ingestion/test_extract_session.py`, `tests/ingestion/test_pages.py` and `tests/retrieval/test_retrieval_vector.py`. The checks below define completion. The baseline has not been certified against them.

| Gate | Required evidence |
| --- | --- |
| P1.1 · Dependency direction | `uv run lint-imports` passes. Importing CLI, MCP or web routes loads no model. Production imports no benchmark code. |
| P1.2 · ACP | A fourth fixture host appears without picker changes. Test a failed handshake, forbidden tools, cross-subject access, Stop after a confirmed write and a surviving grandchild. Test unavailable catalog, queued rediscovery, malformed calls, both forbidden-action paths and cleanup. Attach a qualification record for each enabled host and a manual-chore fallback check when none qualifies. |
| P1.3 · Configuration | Old settings and preferences still load. Test unknown IDs, stale choices and invalid combinations. Regenerate OpenAPI and the typed client together if their contract changes. |
| P1.4 · Ingestion | Two reader fixtures pass shared citation, heading carry, blank-page, progress, crash recovery and cap cases. Verify preview leaves no persistent state. An incompatible request containing one known and one new file changes neither. A hostile manifest cannot select another reader or trigger a download. |
| P1.5 · Models | Prove one default instance per process, idle unloading after use and safe concurrent scoring. Force row mismatch or model failure mid-file and verify no partially indexed material. |
| P1.6 · Retrieval | Compare default CLI and MCP hits on the same subject. For each strategy pass each MCP hit’s `groundly://` URI unchanged to `get_page` and verify the exact page or whole unpaged material. Test material filters, tied scores, empty and repeated batches, disabled stages, divergent scorer orders and unchanged gate verdicts. |
| P1.7 · Regression | Run the offline Python suite, web checks and tests, and the existing slow model parity suite on supported hardware. Verify UC-01, UC-02, UC-03, UC-30, UC-31 and page chores. Record any missing real-host or hardware evidence explicitly. |

Land slices in that order with existing defaults intact. Keep subject and bundle formats unchanged. To withdraw a failing adapter, remove its registration, invalidate stale selections and leave previously created subjects readable. Never reinterpret stored identity or erase an index on rollback. A failed protected-launch qualification leaves manual host prompts available. No trace or research functionality is required for this release.
