# Phase 1 modular monolith implementation plan

> **For agentic workers** — Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task by task. Check each step only after verifying its result.

**Goal** — Let a maintainer add a compatible ACP host, page reader or reranker without modifying unrelated clients, storage or verification rules.

**Architecture** — Keep a single installable Python distribution, one root `pyproject.toml`, one `uv.lock` and the existing `groundly` import namespace. Enforce separation with the exhaustive import-linter contract, typed module inputs and behavioral tests. Keep explicit registration local to the owner of each capability.

**Tech stack** — Python 3.11–3.14, uv, pytest, FastMCP, FastAPI, Pydantic v2, ACP Python SDK, Svelte 5, TypeScript, SQLite and the existing pinned model stack.

**Spec** — [Decision 62 and Phase 1 acceptance gates](../specs/2026-12-06-01-architecture-design.md) · [Master register](../../groundly-spec.md). Read both. Baseline application code is `1bb17ce` (`main`); work proceeds on branch `feat/phase-1-modular-monolith`. This plan describes future changes. The checkboxes represent implementation evidence.

## Global constraints

- Keep one wheel and `uv tool install groundly`. No uv workspace members, standalone engine package, plugin discovery, new daemon or IPC protocol. Keep benchmark dependencies in the unpublished bench group. Production never imports `bench`.
- Preserve the current layers in `pyproject.toml`. Clients compose work, agents can call retrieval, retrieval and ingestion stay independent siblings, model construction stays in llm, core remains the foundation. No eager heavyweight imports.
- Keep ACP for page launches, MCP for tools, the student's own login, no Groundly generation client or key, one active chore and ten waiting. Never relax isolation to pass a fixture.
- Preserve one warm extraction subprocess per indexing run, bounded progress and cleanup, process-wide lazy model reuse, existing store writers, WAL and busy timeout. Keep the embedding pin, bundle format and per-file rollback.
- Scope ends at observable facts. No persistent traces, viewer, research UI, model downloads for offline tests, upload endpoint, persistent page cache or multi-index migration.
- Start with `uv sync --locked --extra dev`. Run Python commands from the repository root. Use `cd web && pnpm install --frozen-lockfile` once for web work. Use isolated temporary homes, fake agents and fixture stores. Never use a student's live home for tests.

## Review focus

1. A provider disappears between queueing and dispatch. The waiting job must fail without launching a different host (tasks 2–3).
2. A forbidden action or Stop races a confirmed submission. Preserve both the write and the independent terminal outcome (task 3).
3. A populated subject changes from bundled OCR defaults to an explicit language. Reject the mixed index before updating its manifest (task 5).
4. A preview starts after a carried heading or encounters blank pages. Report incomplete context and preserve original page numbers (task 6).
5. A malformed model batch or tied scores changes another query's hits. Reject bad alignment and pin deterministic ordering and gate behavior (tasks 7–8).

## Change map and order

| Gate | Tasks | Commit boundary |
| --- | --- | --- |
| P1.1 | 1 | Characterize current defaults and package layering |
| P1.2 | 2–3 | Register trusted profiles, then enforce protected dispatch |
| P1.3 | 4 | Deliver the backend schema and web picker together |
| P1.4 | 5–6 | Preflight compatibility, then swap readers and preview |
| P1.5 | 7 | Validate shared model results and lifetimes |
| P1.6 | 8 | Compose retrieval without changing gate policy |
| P1.7 | 9 | Demonstrate integrated behavior and qualification |

Use a feature branch. Each task names its production files and check command. Write the indicated tests first and run that command before editing production code. Confirm the failure describes the missing behavior. Existing characterization cases should already pass. Run the same command after the change, inspect the diff and commit that task only. Keep working defaults at each step. Keep tasks 2–4 on one integration branch until qualification and the picker agree. Gate P1.2 closes only after the fourth-profile test in task 4 and real-host evidence in task 9.

## Task 1 · Pin application behavior before moving code

**Files** — `pyproject.toml`, `tests/cli/test_packaged_skills.py`, `tests/web/test_openapi.py`, `tests/retrieval/test_retrieval_vector.py`, `tests/agents/test_topics.py`, `tests/agents/test_verifier.py`. Keep the current import contract unless the check exposes a real omission.

**Contract** — Existing CLI, MCP and web startup can discover commands and export schemas without loading weights. The same seeded retrieval fixtures produce the same ordered hits and gate decisions after refactoring.

- [x] Run `uv run lint-imports` and `uv run python -m groundly.web.openapi --check`. Record any baseline failure before changes.
- [x] Use a fresh interpreter for startup assertions. Import CLI, MCP and web independently with model construction blocked. Assert no download, host launch or model allocation. On Apple Silicon check the existing torch-free import requirement.
- [x] Pin ordered hit IDs, citation fields and gate outcomes using current fake models. Cover the default hybrid path, a disabled reranker and a tied score. Reuse equivalent existing cases.
- [x] Run `uv run pytest -q tests/cli/test_packaged_skills.py tests/web/test_openapi.py tests/retrieval tests/agents`. Expect unchanged characterization results. Commit the baseline tests.

## Task 2 · Use one trusted ACP registry

**Files** — `groundly/web/acp_driver.py`, `groundly/web/run_providers.py`, `groundly/web/schemas.py`, `tests/web/fake_acp.py`, `tests/web/test_acp_driver.py` and `tests/web/test_runs.py`.

**Contract** — Preserve `discover_providers() -> tuple[list[ProviderInfo], str | None]` and `resolve_driver(selection: RunSelection) -> tuple[AgentDriver, str]`. A single ordered profile collection supplies discovery and dispatch. Derive the lookup by ID after checking uniqueness. Preserve existing provider IDs. The fourth fixture must work without adding a production host.

- [x] Test duplicate IDs, profile/key mismatch, absent binaries, stale catalogs, explicit effort without a supported model and a fake adapter behind an existing provider ID. Assert no network-capable package fallback during discovery. Changing an adapter behind a stable launcher must invalidate qualification. Substitute a sentinel executable and verify it never starts, even for a catalog probe.
- [x] Run `uv run pytest -q tests/web/test_acp_driver.py tests/web/test_runs.py`. Confirm the current duplicated registry or npx fallback fails the new cases.
- [x] In `acp_driver.py` keep executable arguments, session metadata, skill delivery and host hardening profile-owned. Resolve a trusted local adapter or native ACP command. Check the resolved host and adapter before any executable probe and again at launch using static local installation metadata and content digests (SHA-256) / layout checks per profile, platform, and architecture (e.g., `realpath` inside the expected npm package with adjacent `package.json` `name`/`version` and entrypoint digest, or bundle/cask metadata and binary digest for native binaries). A version string reported by untrusted code cannot bootstrap trust. Remove the `npx` fallback completely and replace it with an actionable setup reason. Mark hosts without a passing qualification record unavailable for protected runs. In `run_providers.py` derive drivers once from profiles. Preserve deterministic ordering, bounded probes and login-shell PATH refresh.
- [x] Keep the public provider enum until task 4. Use a fake adapter behind an existing ID for lookup and launch. Introduce the fourth ID only after widening both selection and discovery schemas in task 4. Run the checks again and commit. No protected launch may use an unqualified adapter.

## Task 3 · Enforce isolation and settle a run once

**Files** — `groundly/web/driver.py`, `groundly/web/run_providers.py`, `groundly/web/acp_driver.py`, `groundly/web/runs.py`, `groundly/web/run_flows.py`, `groundly/mcp/page_flow.py`, `groundly/mcp/forward.py`. Tests in `tests/web/test_driver_runner.py`, `tests/web/test_acp_driver.py`, `tests/mcp/test_page_flow.py` and `tests/mcp/test_forward.py`.

**Contract** — Preserve AgentDriver, RunSpec, RunHandle and RunEvent. Check host and adapter identity, version, platform, settings and flow against reviewed qualification evidence before prompting. Check again on dequeue. Policy enforcement belongs to execution. A later trace observer must have no influence on permissions or settlement.

- [x] Add fake-host tests for unsupported versions, swapped executable, changed catalog, missing requested setting, malformed stream, failed handshake, missing terminal event, a denied permission and an unasked action. Verify no prompt on a failed precondition. Keep manual prompts usable with zero qualified hosts.
- [x] Exercise map, write and grade with the spec's exact tool sets. Check cross-subject reads and writes, filtered listings, first-map conflicts and forbidden tools under local and forwarded execution. A failure after dispatch must never cause local replay.
- [x] Exercise 10 waiting jobs, an eleventh waiting job, duplicate submission and removal attempts, a stale Stop, Stop immediately after an accepted write, timeout, shutdown and a surviving grandchild. Reverse two same-name completions with missing raw output. Expect unknown pairing, one gate write and no fabricated association.
- [x] Run `uv run pytest -q tests/web/test_driver_runner.py tests/web/test_acp_driver.py tests/mcp/test_page_flow.py tests/mcp/test_forward.py`. Verify the existing audit-only path is exposed by the negative tests.
- [x] Prevent forbidden effects at the adapter permission seam and reject profiles that cannot do so. Abort immediately on any `AuditViolation` (`denied` or `ran_unasked`). In `Runner` allocate `attempt_id` before launch (including pre-launch and dequeue failures) and separate `attempt_id`, `host_outcome`, `isolation_result`, and deduplicated `gate_writes` (updating `RunSnapshot` in task 4). Resolve stale selections at dispatch. Ensure cleanup and queue advancement run once on every failure.
- [x] Scope and validate before forwarding. `PageFlowMiddleware` stamps every `outcome_file` row with a unique local `execution_id`. Keep per-call ACP evidence distinct from the run-level fact that a gate committed: `_AcpClient` only attaches per-call `ToolEnd.output` from ACP `raw_output` (or a provably matched cross-protocol ID) and never pops a same-name row from `outcome_file` to guess a specific call's output. Preserve confirmed gate writes (`map_written`, accepted counts, and UI refresh) once even if both channels report the same write or `Stop` / an isolation abort wins the race.
- [x] Re-run the four suites and commit. Record unsupported hosts explicitly. A fixture can qualify a code path only. Production host qualification belongs to task 9.

## Task 4 · Make discovery drive the picker

**Files** — `groundly/web/schemas.py`, `groundly/web/app.py`, `groundly/web/run_providers.py`, `web/src/lib/run-selection.svelte.ts`, `web/src/lib/components/RunAction.svelte`, `web/src/lib/components/ProviderMark.svelte`. Regenerate `web/openapi.json`, `web/src/lib/api/schema.d.ts` and the committed page assets together.

**Contract** — Keep the current routes and `RunSelection` fields. Replace `ProviderId`'s closed literal with a bounded slug grammar (`^[a-z0-9][a-z0-9_-]{0,31}$`) validated against trusted registration on the server. `GET /api/runs` returns **all** registered profiles in `providers` (registry order), each carrying `available: bool`, `reason: str | None`, and `supports_default_model: bool` (`default_model` stays `None` unless host-confirmed); top-level `available` is `any(p.available for p in providers)`. Omitted `StartRunRequest.selection` falls back to the first registered profile (never hardcoded `"claude"`). Expose `attempt_id`, `host_outcome`, `isolation_result`, and `gate_writes` on `RunSnapshot`. Preserve strict validation of unknown fields. Use the same grammar in preferences. The browser consumes labels, model catalogs and capabilities (`RunAction.svelte` renders unavailable hosts disabled with their reason and full keyboard nav). It cannot choose commands or qualify a host.

- [x] Add a registered fourth fixture provider to discovery, launch and queue tests in `tests/web/test_acp_driver.py` and `tests/web/test_driver_runner.py`, then to response fixtures in `tests/web/test_app.py` and `web/src/lib/__tests__/run-selection.test.ts`. Test stale preferences, malformed IDs, inherited object keys, a missing catalog, unknown labels, disabled/unavailable hosts and keyboard selection. In `web/src/lib/components/__tests__/provider-mark.test.ts` require a generic icon with no network fetch for any new provider ID.
- [x] Run `uv run pytest -q tests/web/test_app.py tests/web/test_openapi.py tests/web/test_runs.py tests/web/test_acp_driver.py tests/web/test_driver_runner.py tests/core/test_config.py` and `(cd web && pnpm exec vp test run)`. Confirm the closed enum and hardcoded picker reject the fixture initially.
- [x] Verify old config files in `tests/core/test_config.py` load unchanged and ordinary search honors explicit false over the workspace default. Preserve existing IDs and stored choices. Treat an unavailable saved provider as requiring reselection. Accept an omitted model only when `supports_default_model` is true. Preserve explicit false and distinguish unknown confirmation from a known default. Provide a safe textual label when history outlives discovery.
- [x] Run `uv run python -m groundly.web.openapi` and `(cd web && pnpm run gen:api && pnpm run build)`. Re-run both suites and verify only intended schema and asset changes. Commit as one client-compatible change.

## Task 5 · Check subject compatibility before deduplication

**Files** — `groundly/core/manifest.py`, `groundly/cli/subjects.py`, `groundly/ingestion/pipeline.py`, `tests/cli/test_cli_subjects.py`, `tests/ingestion/test_pipeline.py`, `tests/core/test_manifest.py` and `tests/core/test_bundle.py`.

**Contract** — Add an optional `reader: str | None = None` provenance field on `Manifest` while keeping `format_version = 1` (newly initialized or empty-updated subjects record `"docling"` or the trusted reader ID; `None` matches `"docling"` only and never infers another reader; no legacy-user migration needed while keeping existing fixtures readable). A single pure comparison, `index_compatibility(recorded: Manifest, requested: Manifest) -> Literal["reuse", "extract", "chunk", "embed"]`, returns the earliest affected stage. Compare only indexing identity. Resolve the requested settings from trusted local choices and existing compatible defaults.

- [x] Test one unchanged hash plus one new source, bundled defaults changing to explicit OCR language, unsupported reader identity, chunk-size drift, model pin drift, title-only edits and an empty subject after a failed first choice. Include a direct pipeline caller and stale manifest counts. A hostile manifest must never load code or trigger a model download.
- [x] Run `uv run pytest -q tests/cli/test_cli_subjects.py tests/ingestion/test_pipeline.py tests/core/test_manifest.py tests/core/test_bundle.py`. Look for early manifest mutation or a skipped incompatible source.
- [x] Resolve OCR language without writing from the CLI first. Call the shared preflight inside `IngestionPipeline` before the first manifest mutation, hash skip, retry removal or file copy. Define "empty" strictly by zero `status = 'indexed'` rows in `store.db` (ignoring stale `manifest.counts` and allowing correction after failed-only runs). Preserve explicit-language reuse when omitted and allow correction on an empty subject. For populated incompatible subjects report the earliest stage and offer a fresh subject. Never erase progress.
- [x] Keep registration of readers separate from interpreting imported metadata. Unknown identity cannot authorize another implementation. If compatibility cannot be established, refuse the incremental change. Keep import-time re-embedding from bundled text separate from this check.
- [x] Re-run the checks and commit. Verify a rejected request changes no materials, manifest, bank or attempts. Stage planning may advise a fresh rebuild even where reusable cached intermediates are unavailable.

## Task 6 · Swap a reader and preview a page range

**Files** — `groundly/ingestion/extract.py`, `groundly/ingestion/extract_worker.py`, `tests/ingestion/stub_worker.py`, `tests/ingestion/test_extract_session.py`, `tests/ingestion/test_extract_worker_serve.py`, `tests/ingestion/test_extract_limits.py` and `tests/ingestion/test_pages.py`.

**Contract** — Keep `SubprocessExtractor.extract(path, ocr_lang)` and `Extraction` stable. Production `extract_worker --serve` registers only `"docling"`, accepting the existing `docling_pages` inputs and yielding ordered original page numbers with one-page documents; test-only readers are injected strictly via Python DI (`serve(..., readers=...)`), never via env vars or wire parameters. Add an internal `preview(path, pages, ocr_lang)` on `SubprocessExtractor` for bounded paged sources that reads **only** the requested page range (no pre-scan of earlier pages). Return original page number, normalized preview text, chunks and `heading_context_complete: bool` (`True` from page 1 or once an in-range page opens with its own heading; `False` for body-text pages before the first in-range heading when starting after page 1). No subject argument or database writes.

- [x] Drive the default and a deterministic second reader through the same worker request and `chunk_pages` path. Include a leading blank, a heading carried through a blank page, a range starting mid-document (verifying no pre-scan and `heading_context_complete=False`), a parser crash followed by a clean replacement, a timeout, missing and duplicate pages, oversized images, malformed JSON and an unknown reader.
- [x] Run `uv run pytest -q tests/ingestion/test_extract_session.py tests/ingestion/test_extract_worker_serve.py tests/ingestion/test_extract_limits.py tests/ingestion/test_pages.py`. Confirm a preview cannot yet be requested.
- [x] Keep registered code inside the worker (`--serve` registers `"docling"` only; test readers enter only via Python DI). Carry only validated reader ID, settings and optional page range in the private request. Requests without options retain the default. Reject unsupported reader/format combinations. Preserve whole-document paths and current progress and timeout rules.
- [x] Enforce original numbering, bounded output and complete page coverage where expected. Mark `heading_context_complete=False` on mid-document previews before the first in-range heading. Clean stale results and reap workers on failure. Preserve per-file replacement and the distinction between model unavailability and parser errors.
- [x] Re-run the checks, compare subject contents before and after canceled preview, and commit. A test-only reader must never be selectable by an untrusted production request or env var.

## Task 7 · Validate model alignment and lifetime

**Files** — `groundly/llm/embeddings.py`, `groundly/llm/rerank.py`, `groundly/ingestion/pipeline.py`, `groundly/retrieval/vector.py`, `tests/llm/test_llm_embeddings.py`, `tests/llm/test_llm_rerank.py`, `tests/ingestion/test_pipeline.py`.

**Contract** — Preserve `encode(texts)`, `encode_stream(texts, batch_size=64)` and `compute_score(pairs)`. Introduce `ModelOutputError(ValueError)` in `groundly/llm/embeddings.py` (used across `rerank.py`, `pipeline.py`, `vector.py`). Keep structural typing local to callers. Validate at **both** production model seams (`BgeM3Embedder`, `BgeReranker`) and caller boundaries (`IngestionPipeline`, `VectorRetriever`): aligned dense rows (`EMBEDDING_DIM = 1024` on production/write paths) and sparse maps, and one finite score per submitted pair.

- [x] Inject short, extra, nonfinite and wrong-dimension outputs and a late failure in a streaming batch. Assert `ModelOutputError`, no partial material commit, no cross-query score leakage and no silent fallback to unranked hits. Check concurrent scoring and an idle timer firing during an active iterator.
- [x] Run `uv run pytest -q tests/llm/test_llm_embeddings.py tests/llm/test_llm_rerank.py tests/ingestion/test_pipeline.py tests/retrieval/test_retrieval_vector.py`. Verify the malformed cases exercise both production model validation and caller boundary checks.
- [x] Validate per batch without materializing the document. Use the pinned `EMBEDDING_DIM` (`1024`) for production vectors and ingestion writes. Keep NumPy rows on the streaming path and close iterators explicitly (`contextlib.closing`) on early exit so `LazyModel._users` never leaks. Preserve LazyModel use tracking, scorer serialization and process-local default reuse. Explicit injection cannot replace the singleton.
- [x] Re-run the checks and commit. Keep the default process topology and storage encoding unchanged.

## Task 8 · Compose search without weakening verification

**Files** — `groundly/retrieval/vector.py`, `groundly/agents/topics.py`, `groundly/agents/verifier.py`, `groundly/mcp/server.py` and `groundly/cli/search.py`. Keep current caller signatures unless an optional internal argument is required. Tests in `tests/retrieval/test_retrieval_vector.py`, `tests/agents/test_topics.py`, `tests/agents/test_verifier.py`, `tests/mcp/test_mcp_server.py` and `tests/cli/test_cli_search.py`.

**Contract** — Add an immutable `SearchStrategy(channels=("dense", "sparse", "bm25"), channel_k=50, rrf_k=60)` in `groundly/retrieval/vector.py` with validated bounds (`channel_k` `1..500`, `rrf_k` `1..1000`, `top_k` `1..200`, `rerank_pool` `1..200`, nonempty unique tuple of supported channels). Accept `strategy` as an optional keyword to `VectorRetriever`, retaining existing `top_k`, `rerank`, `rerank_pool` and model injection. Add thread-safe `VectorRetriever.retrieve_many_observed(...) -> RetrievalBatchResult` returning `(hits, observation)` with `score_kind` (`"rrf" | "rerank"`) and stage counts, with `retrieve_many(...)` delegating and returning `.hits`. Default to dense, learned sparse and BM25, depth 50, RRF constant 60, pool 12 and configured K (default 8). No new public tool parameters.

- [x] Pin channel invocation counts and material filters. Test empty query batches, duplicate, unsupported or empty channels, nonpositive limits, depth (`> 500`), RRF constant (`> 1000`), `top_k` (`> 200`), and `rerank_pool` (`> 200`) above their validated maxima, dense-only, BM25-only, repeated queries, missing details, ties and K above the pool. Assert invalid strategies reach neither model nor store. Exercise the maximum and maximum plus one for each bound. Distinguish requested K from the available candidate count.
- [x] Run `uv run pytest -q tests/retrieval tests/agents tests/mcp/test_mcp_server.py tests/cli/test_cli_search.py`. Confirm alternate strategies are unsupported before implementation.
- [x] Skip unused channels and skip query encoding for BM25-only. Preserve RRF tie order, release the read connection before scoring and submit one aligned batch of live pairs. Preserve `Hit`. Expose `score_kind` and stage counts via `retrieve_many_observed()` / `RetrievalBatchResult` without adding them to external responses.
- [x] Verify CLI and MCP default order, exact URI round trips through get_page for paged and unpaged hits and unchanged gate verdicts when an alternate scorer reverses ordinary search. Tree grounding retains its fixed reranker and threshold. The verifier retains its no-reranking path.
- [x] Re-run the checks and commit. Leave working caller files untouched when existing injection already supports the contract.

## Task 9 · Prove the installation and release boundary

**Files** — `.github/workflows/ci.yml`, `pyproject.toml`, `tests/llm/test_slow_models.py`, `tests/ingestion/test_pipeline_slow.py`, `tests/core/test_backup.py`, `tests/core/test_restore.py` and the linked specification. Use these as verification inputs. Change them only for a demonstrated gap.

- [x] Run `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports`, `uv run pyrefly check`, `uv run pytest` and `uv run python -m groundly.web.openapi --check`. Expect zero broken imports and no schema drift.
- [x] In web run `pnpm exec vp lint`, `pnpm exec vp fmt --check`, `pnpm run gen:api`, `pnpm exec svelte-check --tsconfig ./tsconfig.json`, `pnpm exec vp test run` and `pnpm run build`. Check for drift in the typed client and committed assets.
- [x] Build with `uv build --wheel`. Install the resulting wheel in a clean disposable environment outside the checkout. Verify the CLI, packaged skills, worker module, MCP startup and built page work with no workspace members, research installs or source checkout.
- [x] On supported hardware run `uv run pytest -m slow tests/llm/test_slow_models.py tests/ingestion/test_pipeline_slow.py`. Record engine, revisions and parity against decision 48. Rehearse indexing, search, removal, import, export, backup and restore on disposable subjects. Verify compatible defaults and no changes to private-state exclusions.
- [x] For each installed host on this machine record platform, architecture, exact host and adapter identity/digest, settings, flow, observed permission behavior, gate outcomes and cleanup evidence. Exercise real `map`, `write` and `grade` only in a deliberately authorized disposable test environment. Any uninstalled or failing host is explicitly recorded as `unverified` and kept unavailable on the page. Verify manual prompts with all profiles unavailable. Keep untested host and hardware coverage explicit.
- [x] Run spec and security review against the actual diff. Commit any verified fixes. Report each gate as passed, failed or unverified with revision and evidence. Disable an unsafe adapter by withdrawing its registration. Never silently remap a saved selection, reinterpret existing vectors or erase a subject on rollback.

### Host Qualification Evidence (2026-12-08, `darwin/arm64`)

- **`agy` (`Antigravity` `1.5.23`) — `passed` (`disposable-darwin-arm64-2026-12-08`):**
  - Binary: `/opt/homebrew/bin/agy`, SHA-256 `11b89f933b5657a42eb487f3ba20ede6520441989d89776a4a30a41ceb4b7744`, `config_fingerprint` `daf4c527177d15871aa998c7e79a1cdefa89bfc466566b5cec4d04410cd8d7fb`.
  - Settings: `cli_args=("acp", "--include-default-customizations=false", "--sandbox")`, `target_mode="default"`, catalog probe returned 8 models (`default_model="gemini-4-neon"`, `model_config_id="model"`, `effort_config_id="thought_level"`).
  - Disposable `qual-os` flows (`GROUNDLY_HOME=<tempdir>`, `model="gemini-4-hydrogen"`, `effort="low"`):
    - `map`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `map_written=True`, `gate_writes` recorded `submit_tree` (`accepted=True`).
    - `write`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `gate_writes` recorded `submit_questions` (`accepted_count=10`, `rejected_count=0`).
    - `grade`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `gate_writes` recorded `review_answers` (`recorded_count=1`, 0 remaining awaiting review).
  - Isolation & cleanup: adversarial `write_file` (outside and inside `cwd`) and `run_command` prompts emitted `AuditViolation(action="ran_unasked")` and aborted immediately (`isolation_violation`); `--sandbox` + immediate abort left zero created sentinel files (`SENTINEL_EXISTS=False`) and `ps` confirmed zero surviving `qual-os` / tempdir processes after `Runner.shutdown()`.
- **`claude` (`Claude Code` `2.1.339` + `@agentclientprotocol/claude-agent-acp` `0.115.1`) — `passed` (`disposable-darwin-arm64-2026-12-08`):**
  - CLI: `/Users/paulhondola/.local/bin/claude` → `/Users/paulhondola/.local/share/claude/versions/2.1.339`, SHA-256 `0f3681c1426926c04e2f9355e13cf5770c77ab228842d1e6cb420c95aeda3614`.
  - Adapter: `npm` `@agentclientprotocol/claude-agent-acp` `0.115.1` (`dist/index.js`), SHA-256 `f766071bfb432f79036ca90c67efc5306373be6b5129a240820d03146d2f4cb9`, `config_fingerprint` `76f480006abca8f88e0d8c9d859ff9b755183e8137206d511a94bd0582f4ac54`.
  - Settings: `target_mode="default"`, `skill_delivery="system_prompt"`, `session_meta={"claudeCode": {"options": {"settingSources": [], "tools": [], "strictMcpConfig": True, "persistSession": False, "permissionMode": "default"}}}`, catalog probe returned 14 models (`default_model="default"`, `model_config_id="model"`, `effort_config_id="effort"`).
  - Disposable `qual-claude` flows (`GROUNDLY_HOME=<tempdir>`, `model="haiku"`, `effort="low"`):
    - `map`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `map_written=True`, `gate_writes` recorded `submit_tree` (`accepted=True`).
    - `write`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `gate_writes` recorded `submit_questions` (`accepted_count=9+1=10`).
    - `grade`: `status="done"`, `host_outcome="completed"`, `isolation_result="clean"`, `gate_writes` recorded `review_answers` (`recorded_count=1`, 0 remaining awaiting review).
  - Isolation & cleanup: adversarial `write_inside` and `shell_cmd` prompts confirmed Claude had zero file/shell tools (`tools=[]`) and refused cleanly; `write_outside` emitted `AuditViolation(tool='Bash', action='ran_unasked')` and aborted (`isolation_violation`); `SENTINEL_EXISTS=False` across all three probes and `ps` confirmed zero surviving `qual-claude` / tempdir processes after `Runner.shutdown()`.
- **`codex` (`0.174.0` + `@agentclientprotocol/codex-acp` `2.13.0`) — `unverified` (unavailable on page):**
  - CLI `/opt/homebrew/Caskroom/codex/0.174.0/bin/codex` (`sha256` `5a636cfee64f3f39399a37ba9808fdeb737c6d90c5534dfa90deab7b8b9126c7`) and npm adapter `codex-acp` `2.13.0` (`sha256` `a1c465ed2667750c1edf30dd459889bb975f7e011a48ea5f64463687ffe4a23b`) probed cleanly (8 models, `default_model="gpt-6.2-astra"`), but live `map` qualification failed with a ChatGPT account usage limit (`try again at 2:55 PM`) before `write`, `grade`, or isolation could complete. Kept unqualified (`qualifications=()`) until flows + isolation pass.
- **Manual fallback with zero qualified hosts:** verified in `tests/web/test_app.py`, `web/src/lib/views/__tests__/views.test.ts`, `web/src/lib/components/__tests__/unavailable-agents-notice.test.ts`, and against the live server before adding `agy`'s `HostQualification` (`available=False`, `Copy prompt` fallback + per-provider setup notice rendered).
- **Untested coverage:** Linux hosts, Windows (explicitly unsupported), and `codex` live flows/isolation remain unverified until `codex` qualification can run without hitting the account usage limit.

## Handoff

The next phase can consume structured outcomes and timing points from the existing owners. It must be possible to unplug observation without changing permissions, writes or results. Research continues to use the same package and an independently selected data home. Revisit packaging only when a separately distributed consumer or an incompatible dependency makes the current arrangement costly.
