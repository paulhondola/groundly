# Phase 1 · Groundly as a modular monolith

**Design draft · 6 December 2026 · baseline 91f1c44**

[Master specification](../../groundly-spec.md) · [Phase 2 · Observability](2026-12-06-02-observability-design.md) · [Phase 3 · Research](2026-12-06-03-research-design.md)

## Purpose and scope

A student indexes a course, selects an installed agent and asks it to map the course, write questions or grade answers. A maintainer adding a harness, reader or reranker should change the relevant adapter, its registration and its tests. The orchestration, citation rules and storage guarantees should survive the swap.

Keep one local installation. Use ACP for Groundly-launched agents and MCP for tools. Keep the warm extraction subprocess and process-wide model instances. The user has one machine and primarily waits for indexing. Reuse earlier work before introducing inter-process optimizations. Distributed scheduling, a model daemon, dynamic plugins, new binary transports and a second native launcher are outside this phase.

The direction is agreed. The contracts and rollout below are proposals. Existing [architecture](../../architecture/overview.md), [security rules](../../infrastructure/security.md) and use cases remain authoritative until amended. Each phase must be usable before the next ships.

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
  Web -. proposed upload .-> Index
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

The ACP experiment [documented on 5 December](2026-12-05-acp-agent-driver-design.md) landed in main at 91f1c44. The driver registry now launches Claude, Codex and agy via ACP. Decisions 55 and 57 and parts of the architecture rules still describe older launchers. **Protocol support and permission enforcement are separate release criteria.** Audit mode can report activity after it ran. Stopping afterwards cannot undo a side effect.

Preserve the existing AgentDriver, RunHandle and neutral RunEvent seam. Concentrate launch arguments, skill delivery, configuration IDs and version-dependent behavior in host profiles or narrow adapters. Keep the page queue at one active run and ten waiting, with existing stop identity checks and process-group cleanup. Independent hosts continue using general MCP without entering the page queue. Groundly never acquires a generation key or constructs an LLM client.

**Proposed release rule pending approval.** Qualify each supported host version against the isolation guarantees in decision 57. Require evidence that forbidden effects are absent or can be refused before execution. Stop on a violation and record isolation separately from task success. Mark an unqualified host unavailable for protected chores. If no host qualifies, show that limitation and keep independent MCP usable. Shipping audit-only chores under a weaker promise requires an explicit security decision. Reconcile §4, §7, the rule files and page-run documentation together when resolving this conflict.

### Extraction and reuse

Keep one warm worker per indexing run. The parent owns a private staging directory, input and output limits, per-page timeout, cleanup and worker replacement. The current JSON Lines control channel and capped result file suffice. Preserve image guards before any reader. Never interpret a path from a document as a command or destination.

Keep the logical reader → pages → chunker seam within the worker. Today the page value is a one-page DoclingDocument. Test a second reader against that representation before generalizing it. An OCR-only change can stay inside the Docling adapter. The MinerU benchmark is evidence of another reader shape, not approval to ship it. Review licensing, resources and decision 37 before adopting any generative implementation.

For a future subject drop target, stage uploaded bytes under generated local names, validate filenames, types, sizes and subject ownership, and preview in a disposable job. Reuse the same ingestion checks as CLI indexing. No subject writes before confirmation. Cancel and clean up on failure. Before accepting any bytes, require loopback access and an exact same-origin browser request, with no CORS. Reject simple form submissions. Bound the streamed body independently of declared length. A dedicated binary upload route needs explicit review against the current JSON-only write policy. Preserve the existing JSON guard for confirmation and every other write. Only ingestion may commit materials. Render previews as inert text or bounded raster images. Never open arbitrary uploads as active content on the page origin. The extraction inspector may consume normalized pages in Phase 3.

**Proposed cache policy.** If enabled, cache completed normalized pages under the workspace, outside portable subjects, keyed by source digest, reader and OCR revisions, language, normalization version and relevant settings. Protect them like course text. Bound size, allow clearing, remove entries when the last owning source is removed and exclude them from shares and backups. A miss, corrupt entry or unknown revision triggers extraction. Never rely on the cache to resolve a citation.

| Change | Earliest work to redo |
| --- | --- |
| Source bytes, reader, OCR or normalization | Extraction for affected sources |
| Chunk policy or its tokenizer | Chunking from compatible pages, otherwise extraction |
| Embedding identity | Embedding from compatible chunks, subject to manifest migration |
| Compatible engine change under decision 48 | No rebuild after parity checks |
| Search settings or supported reranker | Next retrieval only |

Before deduplication compare the requested identity with the manifest. Old subjects with insufficient provenance remain readable under existing compatibility rules. Never infer a match for a new reader. Refuse incompatible incremental writes. Initially allow a rebuild into a fresh ordinary subject so old progress and citations survive. An in-place replacement that changes chunk IDs needs a separate migration design. Preserve the pinned BGE-M3 interchange contract. Selecting an incompatible embedder requires a manifest decision and import tests.

### Retrieval and shared resources

Keep the current hybrid strategy as the default. Compose dense, sparse and BM25 channels, reciprocal rank fusion, optional reranking and top K inside VectorRetriever. A dense-only strategy bypasses unused searches. Request only representations supported by the index. Keep raw fusion and reranker scores distinguishable. Validate dimensions, row counts, finite values and pair alignment before writes or ranking. Keep the default rerank pool of 12 subject to top K. Release the shared read connection before scoring. Test batch and single-query behavior together.

The tree gate forces reranking and the question verifier skips it today. An exploratory strategy cannot change either policy. Preserve per-file transaction rollback on embedding failure. Keep lazy model sharing and idle unloading within each process, including the Apple Silicon import constraints. Preserve stdio forwarding to a compatible warm start process for search and both submission tools. Never retry a possibly committed write. Separate CLI processes may load separate weights. Consolidate worker code only where two real consumers share behavior.

## Delivery and exit criteria

1. Baseline tests pin the default CLI, MCP and page results. Compare generated web schemas and run import checks. Reconcile the ACP policy before claiming protected launch support.
2. Add a fake harness through discovery, queue and stop. Verify a missing executable, unavailable model, forbidden call, failed handshake and surviving child. A successful submission and a failed isolation check remain distinguishable.
3. Drive two reader fixtures through the worker. Check blank pages, headings, page caps, crash recovery, mixed old and new hashes, and a preview that leaves the subject unchanged.
4. Swap retrieval strategies and a fake reranker using the same fixtures. Verify citations, gate invariants, failure rollback, single model reuse and unchanged default rankings. Refuse to reuse incompatible vectors on import and offer re-embedding from bundled chunk text.
5. Pass operation identity, effective settings, structured outcomes and failure categories to Phase 2 without relying on rendered UI text. No tracing backend is required to pass Phase 1.

Test anchors include `tests/web/test_acp_driver.py`, `tests/mcp/test_page_flow.py`, `tests/ingestion/test_extract_session.py`, `tests/ingestion/test_pages.py` and `tests/retrieval/test_retrieval_vector.py`. New acceptance cases above are proposed tests, not claims of coverage.
