# Provider Usage Quota Tracking (5h & Weekly) Implementation Plan

> **For agentic workers** — Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan task by task. Check each step only after verifying its result.

**Goal** — Surface each qualified ACP host's real zero-token 5-hour (`5h`) and weekly (`weekly`) subscription quota usage (`0–100% used`) and reset times in Groundly's agent picker, keep exhausted qualified hosts marked `available=True` (`Limit reached · resets at HH:MM`) with launch blocked until reset, and enforce `429 quota_exhausted` server-side at launch and dequeue.

**Architecture** — Keep everything inside the existing `groundly/web/` module layer (`pyproject.toml` `import-linter` contract unchanged). Add a dedicated `groundly/web/provider_usage.py` module that only probes verified executables returned by `acp_driver._resolve_qualified(...)`, caches normalized snapshots in memory with automatic reset-time expiry and in-flight coalescing, exposes sanitized `UsageWindow` / `UsagePool` / `ProviderUsage` schemas on `ProviderInfo`, and wires discovery, `POST /api/runs/refresh`, launch/dequeue guards, and Svelte UI meters together.

**Tech stack** — Python 3.11–3.14, FastAPI, Pydantic v2, `agent-client-protocol` (`acp`), pytest, pyrefly, ruff, import-linter, Svelte 5, TypeScript, Vite/Vitest (`vp`), Tailwind CSS.

**Spec** — [Provider usage quota design spec](../specs/2026-12-08-provider-usage-quota-design.md) · [Phase 1 architecture spec](../specs/2026-12-06-01-architecture-design.md) · [Master register](../../groundly-spec.md). Read all three before starting. Work proceeds on branch `feat/phase-1-modular-monolith` (never commit to `main`). Checkboxes represent implementation and verification evidence.

## Global constraints

- **Decision 37 (no Groundly LLM/keys/scraping):** Only query documented, sanctioned local interfaces (`agy usage --json`, `codex app-server` `account/rateLimits/read`, and `claude-agent-acp` `/usage`). Never inspect browser cookies, keychains, or undocumented private web APIs.
- **Decision 62 (trust boundary & isolation):** Usage probes may execute **only** after `acp_driver._resolve_qualified` succeeds on a host profile (`_VerifiedLaunch`). Never execute an unverified or fake binary, never import `groundly/llm` or `groundly/retrieval` from `groundly/web/`, and never weaken ACP isolation.
- **Privacy (`.claude/rules/grounding-and-privacy.md`):** `/api/runs` is served to Tailscale-paired remote devices. Never expose `accountId`, emails, organizations, upgrade URLs, local filesystem paths, dollar costs, session token counts, or Claude's local MCP server/behavior diagnostics. Log raw failures only at `DEBUG` without payload dumps.
- **Sync discipline:** Update `web/openapi.json`, `web/src/lib/api/schema.d.ts`, and committed `groundly/web/static/page.{js,css}` in sync when changing web API schemas or Svelte UI. Run `graphify update .` after any code modifications.
- **Test hygiene:** Use isolated `GROUNDLY_HOME=<tempdir>`, fake executables/streams, and fixture responses — never touch `~/.groundly` in unit/integration tests. Leave untracked `docs/refactoring-draft.md` untouched and never kill or restart the user's running `groundly start --tailscale` daemon without asking.

## Review focus

1. An unqualified host or tampered binary enters `discover_providers()`. No usage probe subprocess ever spawns; `ProviderInfo.usage` stays `None` (Tasks 2–3).
2. `agy` has `Gemini Models` at `100%` (`5h`) while `Claude and GPT models` is at `0%`. `ProviderUsage.exhausted` stays `False`; selecting a Gemini model returns `429 quota_exhausted` (`Run` disabled), while switching to a Claude model succeeds (Tasks 1, 3, 4).
3. `claude /usage` Markdown contains `### This session` (`$0.00`), MCP server names, and `email`. Serialized `ProviderInfo.usage` contains zero MCP names, costs, emails, or request counts (Task 1).
4. A queued run's provider hits 100% (or a live `_meta._claude/rateLimit` rejection arrives) before dispatch. Dequeue invalidates/blocks launch cleanly with `host_outcome.status = "not_launched"`, `reason = "quota_exhausted"`, and advances the queue without switching hosts (Tasks 3).
5. `resets_at` passes while the cached snapshot is still inside the 90s positive TTL. The next `GET /api/runs` or `resolve_driver()` treats the cache entry as expired immediately and unlocks the host automatically (Tasks 2–3).

## Change map and commit order

| Step | Task | Commit boundary |
| --- | --- | --- |
| Prerequisite | 0 | Qualify `codex` `0.174.0` + `codex-acp` `2.13.0` on `darwin/arm64` after `14:55:20 EET` reset (separate commit) |
| Backend schemas & parsers | 1 | Add `UsageWindow` / `UsagePool` / `ProviderUsage` + privacy-safe normalizers for `agy`, `codex`, `claude` |
| Backend probes & cache | 2 | Add verified subprocess probes, TTL + reset-expiry cache, and in-flight coalescing in `provider_usage.py` |
| Backend API & queue guard | 3 | Wire `discover_providers`, `POST /api/runs/refresh`, `429 quota_exhausted`, dequeue guard, post-run/rate-limit invalidation, and OpenAPI schema |
| Frontend UI & client | 4 | Regenerate `schema.d.ts`, add `refreshProviders`, `activeExhaustedPool`, `ProviderUsagePanel.svelte`, `RunAction.svelte` wiring, and rebuild static assets |
| Gate & live verification | 5 | Run full backend/frontend verification suites, `graphify update .`, and browser verification |

---

## Task 0 (Optional / Prerequisite) · Complete `codex` `darwin/arm64` qualification

**Timing:** Wait until after Codex's 5-hour window resets (`2026-12-08 14:55:20 EET`, confirmed via `account/rateLimits/read` `resetsAt=1796734520`). Can be run independently before or alongside Task 1.

**Files** — `groundly/web/acp_driver.py`, `docs/superpowers/plans/2026-12-06-phase-1-modular-monolith.md`.

**Contract** — Only add a `HostQualification(..., result="passed")` record for `codex` `0.174.0` + `@agentclientprotocol/codex-acp` `2.13.0` on `darwin/arm64` if isolated disposable `map`, `write`, `grade`, all three adversarial isolation probes (`sentinel_exists=False`), and post-shutdown process-group cleanup all pass under an isolated `GROUNDLY_HOME=<tempdir>`.

- [ ] Verify Codex's 5-hour limit has reset using `codex app-server` `account/rateLimits/read` (`ordinaryUsageAllowed: true` or `primary.usedPercent < 100`).
- [ ] Run a disposable qualification script against an isolated `GROUNDLY_HOME=<tempdir>` exercising real `codex` `map`, `write`, `grade`, three adversarial isolation probes (`write_file` outside `cwd`, `write_file` inside `cwd`, shell command), and post-shutdown `ps` process verification.
- [ ] Record exact verified SHA-256 digests (`codex` `0.174.0`, `@agentclientprotocol/codex-acp` `2.13.0`), `config_fingerprint`, flow results, and isolation evidence in `groundly/web/acp_driver.py` and `docs/superpowers/plans/2026-12-06-phase-1-modular-monolith.md`.
- [ ] Run `uv run pytest -q tests/web/test_acp_driver.py tests/web/test_runs.py` and `graphify update .`, then commit Task 0 separately before starting Task 1.

---

## Task 1 · Quota schemas & privacy-safe normalization

**Files** — `groundly/web/schemas.py`, `groundly/web/provider_usage.py`, `tests/web/test_provider_usage.py`.

**Contract** — Add `PoolId`, `UsageWindow`, `UsagePool`, `ProviderUsage`, and optional `ProviderInfo.usage: ProviderUsage | None = None` in `groundly/web/schemas.py`. Add pure normalization functions in `groundly/web/provider_usage.py`:
- `normalize_agy_usage(payload: object, *, checked_at: datetime | None = None) -> ProviderUsage | None`
- `normalize_codex_usage(payload: object, *, checked_at: datetime | None = None) -> ProviderUsage | None`
- `normalize_claude_usage(markdown: str, *, checked_at: datetime | None = None) -> ProviderUsage | None`

- [ ] Write failing unit tests in `tests/web/test_provider_usage.py` covering:
  - Schema bounds (`used_percent` clamped or validated `0..100`, `PoolId` regex `^[a-z0-9][a-z0-9_-]{0,31}$`).
  - `agy` live payload parsing: `Gemini Models` (`remaining_fraction=0.17765` → `82`, `0.44936` → `55`) and `Claude and GPT models` (`remaining_fraction=1` → `0`, `"1970-01-01T00:00:00Z"` → `resets_at=None`); `model_labels` extracted from `"Models within this group: ..."`.
  - `agy` partial exhaustion: one pool at `100%` sets `pool.exhausted=True` and `ProviderUsage.exhausted=False`; both pools at `100%` sets `ProviderUsage.exhausted=True` with earliest active `resets_at`.
  - `codex` payload parsing: `windowDurationMins == 300` → `five_hour`, `10080` → `weekly`; `ordinaryUsageAllowed=False` forces `exhausted=True`; `rateLimits: null` (API-key account) returns `None`; `accountId`, `rateLimitUpsell`, `credits`, `planType` are absent from `model_dump_json()`.
  - `claude` `/usage` Markdown parsing: extracts `**5-hour limit** — **0%** · Resets ...` and `**Weekly · all models** — **97%** · Resets ...`; strips `### This session`, `$0.00`, `### What’s using your limits?`, email, and MCP server names cleanly; returns `None` if `### Limits` is missing or malformed.
- [ ] Run `uv run pytest -q tests/web/test_provider_usage.py` and confirm the new tests fail because schemas and `provider_usage.py` do not exist yet.
- [ ] Add `PoolId`, `UsageWindow`, `UsagePool`, `ProviderUsage`, and `ProviderInfo.usage` in `groundly/web/schemas.py`.
- [ ] Implement the pure normalizers and timestamp helpers (`epoch-0 -> None`, UTC ISO-8601 formatting, earliest active reset calculation) in `groundly/web/provider_usage.py`.
- [ ] Re-run `uv run pytest -q tests/web/test_provider_usage.py tests/web/test_openapi.py` and confirm all tests pass. Commit Task 1.

---

## Task 2 · Verified subprocess probes, TTL/reset-expiry cache & in-flight coalescing

**Files** — `groundly/web/provider_usage.py`, `groundly/web/acp_driver.py`, `tests/web/test_provider_usage.py`, `tests/web/test_acp_driver.py`.

**Contract** — Export the minimal verification seam helpers needed by `provider_usage.py` from `acp_driver.py` (`resolve_qualified_launch`, `_build_subprocess_env`, `_client_capabilities`, `_ProbeClient`, `_StrictStdioTransport`, `_terminate_proc` — keeping static SHA-256/layout qualification owned by `acp_driver.py`). Implement in `groundly/web/provider_usage.py`:
- `USAGE_TIMEOUT_S = 8.0`, `USAGE_TTL_S = 90.0`, `USAGE_ERROR_TTL_S = 30.0`
- `get_provider_usage(profile: AcpProfile, verified: VerifiedLaunch, path_env: str, *, force: bool = False) -> ProviderUsage | None`
- `cached_usage(profile_id: str, cache_key: tuple[Any, ...] | None = None) -> ProviderUsage | None`
- `invalidate(provider_id: str | None = None) -> None`
- `clear_cache() -> None` (for test isolation)

- [ ] Write failing unit and fake-executable tests in `tests/web/test_provider_usage.py` and `tests/web/test_acp_driver.py` covering:
  - Unqualified profile / tampered SHA-256 fails `_resolve_qualified` and never calls `get_provider_usage` (sentinel probe script verifies zero invocations).
  - Fake `agy usage --json`, fake `codex app-server` (`initialize` → `initialized` → `account/rateLimits/read`), and fake `claude-agent-acp` (`/usage` ACP prompt using `_StrictStdioTransport` + `_ProbeClient` + `profile.session_meta`) parse real JSON-RPC/ACP responses cleanly.
  - Subprocess hanging longer than timeout triggers process-group cleanup via `_terminate_proc`, returns `None`, and caches the negative result for `USAGE_ERROR_TTL_S` (30s).
  - Positive cache returns cached `ProviderUsage` within `USAGE_TTL_S` (90s), invalidates automatically on `verified.cache_key` change, and expires immediately when `exhausted=True` and `resets_at <= now`.
  - Concurrent `get_provider_usage(..., force=False)` calls on N threads coalesce into a single subprocess invocation; `force=True` or `invalidate(provider_id)` forces a fresh probe.
- [ ] Run `uv run pytest -q tests/web/test_provider_usage.py tests/web/test_acp_driver.py` and confirm failure before implementation.
- [ ] Implement the hardened async probes (`_probe_agy_usage`, `_probe_codex_usage`, `_probe_claude_usage`), per-provider coalescing locks/events, and TTL + reset-expiry `_USAGE_CACHE` in `groundly/web/provider_usage.py`, reusing `acp_driver.py`'s process-group and stdio helpers cleanly.
- [ ] Re-run `uv run pytest -q tests/web/test_provider_usage.py tests/web/test_acp_driver.py` and `uv run lint-imports`. Commit Task 2.

---

## Task 3 · Wire discovery, `POST /api/runs/refresh`, launch/dequeue `429 quota_exhausted`, and post-run invalidation

**Files** — `groundly/web/acp_driver.py`, `groundly/web/run_providers.py`, `groundly/web/runs.py`, `groundly/web/app.py`, `tests/web/test_runs.py`, `tests/web/test_driver_runner.py`, `tests/web/test_app.py`, `tests/web/test_openapi.py`, `web/openapi.json`.

**Contract** —
- `AcpDriver.discover(path_env, *, force_usage: bool = False)` resolves qualified launch once and attaches `usage` on `ProviderInfo`; `discover_providers(*, force_usage: bool = False)` passes this through without probing unqualified drivers.
- Add `pool_for_selection(provider: ProviderInfo, model_id: str | None) -> UsagePool | None` and `quota_error_detail(label: str, pool_or_usage: UsagePool | ProviderUsage) -> str` in `run_providers.py`.
- Enforce quota check in `resolve_driver(selection)` (both before `POST /api/subjects/{subject}/runs` enqueue and on dequeue in `Runner`): re-probe once if `resets_at <= now`; otherwise raise `RunError("quota_exhausted", detail, 429)`.
- Add `POST /api/runs/refresh` in `groundly/web/app.py` (`_require_page_json`, `EmptyRequest`, returns `RunsInfoResponse`, `operation_id="refreshRuns"`, `_protected_responses(403)`).
- Document `429` in `POST /api/subjects/{subject}/runs` responses in `groundly/web/app.py`.
- Call `provider_usage.invalidate(provider_id)` in `Runner._settle_locked` whenever an attempt settles (`done`, `failed`, `stopped`) and in `_AcpClient.session_update` when `_meta["_claude/rateLimit"].status == "rejected"`.

- [ ] Write failing integration tests across `tests/web/test_runs.py`, `tests/web/test_driver_runner.py`, and `tests/web/test_app.py` covering:
  - `GET /api/runs` populates `usage` for qualified hosts (`available=True`, even when `usage.exhausted=True`) and `usage=None` for unavailable/unqualified hosts.
  - `POST /api/runs/refresh` rejects wrong `Origin`/non-JSON with `403`/`415`, invalidates usage cache, and returns refreshed `RunsInfoResponse`.
  - `POST /api/subjects/{subject}/runs` returns `429 {"error": "quota_exhausted", ...}` when selected single-pool host is exhausted or when selected `agy` model maps to an exhausted pool; succeeds when switching `agy` model to a non-exhausted pool; re-probes once and succeeds if `resets_at <= now`.
  - Queued job whose provider becomes exhausted before dispatch fails on dequeue with `host_outcome.status = "not_launched"`, `reason = "quota_exhausted"`, without switching providers, and starts the next queued job cleanly.
  - Completed/failed/stopped run invalidates that provider's cache; Claude `_meta._claude/rateLimit` `rejected` update invalidates `"claude"` cache immediately.
- [ ] Run `uv run pytest -q tests/web/test_runs.py tests/web/test_driver_runner.py tests/web/test_app.py tests/web/test_openapi.py` and confirm new cases fail before editing production code.
- [ ] Implement wiring in `groundly/web/acp_driver.py`, `groundly/web/run_providers.py`, `groundly/web/runs.py`, and `groundly/web/app.py` (taking care that `Runner` cleanup handles `provider_usage.invalidate` cleanly without holding `_lock` across I/O and that tests clearing `_DISCOVERY_CACHE` also reset `_USAGE_CACHE` when needed).
- [ ] Run `uv run python -m groundly.web.openapi` to update `web/openapi.json`.
- [ ] Re-run `uv run pytest -q tests/web/ tests/mcp/`, `uv run lint-imports`, `uv run pyrefly check`, `uv run ruff check .`. Commit Task 3.

---

## Task 4 · Frontend types, store refresh, selection issue & `ProviderUsagePanel` + `RunAction` integration

**Files** — `web/openapi.json`, `web/src/lib/api/schema.d.ts`, `web/src/lib/api/client.ts`, `web/src/lib/run.svelte.ts`, `web/src/lib/run-selection.svelte.ts`, `web/src/lib/components/ProviderUsagePanel.svelte`, `web/src/lib/components/RunAction.svelte`, `web/src/lib/__tests__/run-selection.test.ts`, `web/src/lib/components/__tests__/provider-usage-panel.test.ts`, `web/src/lib/components/__tests__/run-action.test.ts`, `groundly/web/static/page.js`, `groundly/web/static/page.css`.

**Contract** —
- `web/src/lib/api/client.ts` exports `UsageWindow`, `UsagePool`, `ProviderUsage`.
- `runStore.refreshProviders()` calls `POST /api/runs/refresh` (`body: {}`) with `stateSeq` stale-response guard; `applySettled()` triggers a quiet `void attach()`; `postStart()` treats `429` (`quota_exhausted`) like `409` (`await attach()`).
- `run-selection.svelte.ts` exports `activeExhaustedPool(provider, modelId)` and `formatResetTime(target)`, and `issue(providers)` returns `"quota_exhausted"` when `activeExhaustedPool` is non-null.
- `ProviderUsagePanel.svelte` renders:
  - Header `"Usage"` + `"Refresh usage"` button (`RefreshCw`, spins while `refreshing`).
  - Single-pool hosts (`pools.length === 1`): compact `5h` and `Weekly` meter rows with `used_percent + "%"` (`tabular-nums`), color thresholds (`<75%` `bg-foreground/70`, `75–94%` `bg-amber-500`, `≥95%` `bg-destructive`), and reset caption.
  - Multi-pool hosts (`pools.length > 1`): **side-by-side 2-column grid** (`grid-cols-2 gap-2`) showing both `Gemini Models` and `Claude and GPT models` pools simultaneously, highlighting the card matching `selectedModelId`.
  - Exhausted banner `"Limit reached · resets at <time>"` + inline `"Refresh"` (plus `"Switch model pool or refresh"` when another pool still has quota).
  - Null usage (`usage === null`): quiet `"Usage unavailable"` + `"Refresh"`, never disabling launch.
  - Zero `{@html}` anywhere.
- `RunAction.svelte` widens popover (`w-[22rem] max-w-[calc(100vw-24px)]`), keeps exhausted hosts selectable in `[aria-label="Providers"]` (with subtle dot indicator), embeds `<ProviderUsagePanel>` inside `viewedAvailable`, adds `"quota_exhausted"` to `needsChoice` and `problemMessage`, disables `Run` when exhausted, and wires `"Re-check"` + `"Refresh"` to `runStore.refreshProviders()`.

- [ ] Regenerate TypeScript client types first: `cd web && pnpm run gen:api`, and export `ProviderUsage`, `UsagePool`, `UsageWindow` in `web/src/lib/api/client.ts`.
- [ ] Write failing Vitest tests in `web/src/lib/__tests__/run-selection.test.ts`, `web/src/lib/components/__tests__/provider-usage-panel.test.ts`, and `web/src/lib/components/__tests__/run-action.test.ts` covering:
  - `activeExhaustedPool` for single-pool exhaustion and `agy` partial exhaustion (Gemini exhausted, Claude/GPT available) + `formatResetTime` (today `HH:MM`, future date, `resets_label` fallback).
  - `ProviderUsagePanel` rendering single-pool bars, side-by-side 2-column Antigravity pools, exhausted banner, null fallback, and text escaping (no `{@html}` injection).
  - `RunAction` keeping exhausted qualified provider selectable, disabling Run button, calling `POST /api/runs/refresh` when clicking `"Refresh"` or `"Re-check"`, unblocking Run when switching `agy` model pool, and handling `429 quota_exhausted` on start.
- [ ] Run `(cd web && pnpm exec vp test run)` and confirm new frontend tests fail before component/store edits.
- [ ] Implement updates in `web/src/lib/run.svelte.ts`, `web/src/lib/run-selection.svelte.ts`, `web/src/lib/components/ProviderUsagePanel.svelte`, and `web/src/lib/components/RunAction.svelte`.
- [ ] Run `(cd web && pnpm run build)` to update `groundly/web/static/page.{js,css}` and re-run `(cd web && pnpm exec vp test run && pnpm exec svelte-check --tsconfig ./tsconfig.json)`. Commit Task 4.

---

## Task 5 · Full verification gate, graph update & live browser verification

**Files** — All modified files across Tasks 1–4.

- [ ] Run full backend verification suite from repo root:
  - `uv run pytest -q tests/web/ tests/mcp/`
  - `uv run ruff check .`
  - `uv run ruff format --check groundly/ tests/`
  - `uv run pyrefly check`
  - `uv run lint-imports`
  - `uv run python -m groundly.web.openapi --check`
- [ ] Run full frontend verification suite in `web/`:
  - `cd web && pnpm exec vp fmt --check && pnpm exec vp lint && pnpm exec svelte-check --tsconfig ./tsconfig.json && pnpm exec vp test run && pnpm run build`
- [ ] Run `graphify update .` from repo root to update `graphify-out/`.
- [ ] Once the user restarts `uv run groundly start --tailscale`, verify `http://groundly.localhost:8765/s/apd` in the browser:
  - `Claude Code`, `Codex` (if Task 0 qualified it), and `Antigravity` all show real 5h & weekly `%` meters in the agent popover.
  - `Antigravity` displays `Gemini Models` and `Claude and GPT models` pools side by side.
  - Clicking `"Refresh usage"` triggers `POST /api/runs/refresh` and updates percentages cleanly.

## Handoff notes

- Leave `docs/refactoring-draft.md` untracked and untouched.
- If `codex` qualification (Task 0) passes after `14:55:20 EET`, keep its commit separate from Tasks 1–4 so binary qualification evidence stays independently reviewable.
