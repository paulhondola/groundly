# Provider Usage Quota Tracking (5h & Weekly)

**Approved design spec, 2026-12-08 (branch `feat/phase-1-modular-monolith`). Handoff ready for implementation.**

[Implementation plan](../plans/2026-12-08-provider-usage-quota.md) · [Phase 1 architecture spec](./2026-12-06-01-architecture-design.md) · [ACP agent driver spec](./2026-12-05-acp-agent-driver-design.md) · [Master spec](../../groundly-spec.md)

---

## Motivation & Goals

A qualified host whose subscription quota is exhausted (for example, Codex hitting its 5-hour limit during qualification on `2026-12-08`) must remain **qualified** (`available=True`) rather than appearing broken or unqualified, while Groundly surfaces each host's real 5-hour (`5h`) and weekly (`weekly`) usage percentage (`0–100% used`) and reset time before launch.

### Goals
- Read real, zero-token 5-hour (`5h`) and weekly (`weekly`) usage percentages (`used_percent`, 0–100) and reset times from sanctioned local host interfaces for `agy`, `codex`, and `claude`.
- Preserve Decision 37 (no Groundly LLM client, no API keys, no scraping private endpoints, cookies, or keychains) and Decision 62 (never execute an unqualified or unverified executable; keep `import-linter` layer boundaries intact).
- Keep exhausted qualified hosts `available=True`, display `"Limit reached · resets at HH:MM"` in the agent picker, disable `Run` until reset (with a manual Refresh button), and enforce a `429 quota_exhausted` guard server-side at launch and dequeue.
- Display **both** Antigravity model pools (`Gemini Models` and `Claude and GPT models`) side by side in the popover.
- Degrade gracefully (`usage: null`) for API-key accounts, timeouts, or upstream format drift so usage probes never block a working host.

### Non-goals
- Persisting historical usage graphs in SQLite.
- Billing or dollar cost tracking.
- Auto-switching providers behind the user's back.
- Adding an LLM or HTTP client inside Groundly.

### Anti-goals
- Exposing `accountId`, email, org, upgrade URLs, local filesystem paths, or Claude's local MCP/session behavior diagnostics over `/api/runs` (which is served to Tailscale-paired remote devices).
- Spawning unverified binaries before `_resolve_qualified`.
- Blocking every `GET /api/runs` with redundant probes.

---

## 1. Feasibility Spike Evidence (`2026-12-08`, `darwin/arm64`)

Live probe findings recorded against installed local hosts (zero LLM tokens consumed):

- **Antigravity (`agy` `1.5.23`):**
  - **Sanctioned interface:** `agy usage --json` (first-class CLI subcommand, 0 tokens, ~2–3s).
  - **Payload shape:** `command.data.groups[]`, each with `name`, `description` (`"Models within this group: ..."`), and `buckets[]` (`id`, `name`, `window` in `{"5h", "weekly"}`, `remaining_fraction` float `0..1`, `reset_time` ISO-8601 UTC; `"1970-01-01T00:00:00Z"` when 100% remaining / inactive).
  - **Live snapshot (`2026-12-08T12:48Z`):**
    - `Gemini Models`: `weekly` `remaining_fraction=0.1776529` → `82% used` (`reset_time=2026-12-13T00:28:21Z`); `5h` `remaining_fraction=0.4493587` → `55% used` (`reset_time=2026-12-08T14:29:09Z`).
    - `Claude and GPT models`: `weekly` `remaining_fraction=1` → `0% used` (epoch-0 reset); `5h` `remaining_fraction=1` → `0% used` (epoch-0 reset).

- **Codex (`codex` `0.174.0` + `@agentclientprotocol/codex-acp` `2.13.0`):**
  - **Sanctioned interface:** `codex app-server` stdio JSON-RPC (`initialize` with `capabilities.experimentalApi: true` → `initialized` → `account/rateLimits/read`), the same RPC `@agentclientprotocol/codex-acp` calls internally. 0 tokens, **0.80s**, pure structured JSON.
  - **Payload shape:** `result.ordinaryUsageAllowed` (bool), `result.rateLimits.primary` (`usedPercent`, `windowDurationMins: 300`, `resetsAt` Unix seconds), `result.rateLimits.secondary` (`usedPercent`, `windowDurationMins: 10080`, `resetsAt` Unix seconds).
  - **Live snapshot (`2026-12-08T12:49Z`):** `ordinaryUsageAllowed=false`, `primary` (`usedPercent=100`, `windowDurationMins=300`, `resetsAt=1796734520` → `2026-12-08T12:55:20Z` / `14:55:20 EET`), `secondary` (`usedPercent=28`, `windowDurationMins=10080`, `resetsAt=1797285655`).
  - **Fields that MUST be stripped:** `accountId`, `rateLimitUpsell`, `credits`, `planType`.

- **Claude Code (`claude` `2.1.339` + `@agentclientprotocol/claude-agent-acp` `0.115.1`):**
  - **Sanctioned interface:** ACP `session/prompt` with `TextContentBlock(type="text", text="/usage")` on `claude-agent-acp` (0 tokens, `Cost $0.00`, ~2.97s cold). Under the hood, `claude-agent-acp` invokes the local slash handler (`query.usage_EXPERIMENTAL_MAY_CHANGE_DO_NOT_RELY_ON_THIS_API_YET()`) and formats deterministic Markdown via `usage-markdown.js`. During active runs, `claude-agent-acp` also emits `session/update` `usage_update` frames with `_meta: {"_claude/rateLimit": ...}`.
  - **Live snapshot (`2026-12-08T12:49Z`):** `### Limits` section containing `**5-hour limit** — **0%** · Resets Dec 8, 5:30 PM GMT+2` and `**Weekly · all models** — **97%** · Resets Dec 9, 6:00 PM GMT+2`.
  - **Fields that MUST be discarded immediately:** `> Claude ... subscription usage`, `### This session`, and `### What’s using your limits?` (request counts, MCP server names/usage, recommendations).
  - **Caveat:** `claude-agent-acp` relies on an experimental SDK method, and API-key accounts omit limits (`rate_limits_available: false`); the parser MUST return `None` cleanly if `### Limits` is absent or if the format changes.

---

## 2. Data Model & OpenAPI Contract (`groundly/web/schemas.py`)

Add strict Pydantic v2 models to `groundly/web/schemas.py` and expose them on `ProviderInfo`:

```python
PoolId = Annotated[
    str,
    Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$", min_length=1, max_length=32),
]


class UsageWindow(BaseModel):
    """One host subscription quota window (5-hour or weekly)."""

    window: Literal["5h", "weekly"]
    used_percent: int = Field(ge=0, le=100)
    resets_at: str | None = None
    resets_label: str | None = None


class UsagePool(BaseModel):
    """Normalized quota windows for one model pool (default or host-grouped)."""

    id: PoolId
    label: str | None = None
    model_labels: list[str] = Field(default_factory=list)
    five_hour: UsageWindow | None = None
    weekly: UsageWindow | None = None
    exhausted: bool = False
    resets_at: str | None = None
    resets_label: str | None = None


class ProviderUsage(BaseModel):
    """Privacy-safe quota snapshot across one provider's model pools."""

    pools: list[UsagePool]
    exhausted: bool
    resets_at: str | None = None
    resets_label: str | None = None
    checked_at: str
```

- **`UsageWindow` semantics:**
  - `used_percent`: integer percentage `0–100` (`100 - round(remaining_fraction * 100)` for `agy`, clamped `0..100`).
  - `resets_at`: ISO-8601 UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`) when known and active; epoch-0 timestamps (`<= 0` or `1970-01-01T00:00:00Z`) MUST normalize to `None`.
  - `resets_label`: sanitized human-readable fallback when only formatted text is available (for example, Claude `/usage` `"Dec 8, 5:30 PM GMT+2"`).
- **`UsagePool` semantics:**
  - Single-pool hosts (`claude`, `codex`) emit one pool with `id="default"`, `label=None`, `model_labels=[]`.
  - Multi-pool hosts (`agy`) emit one pool per `command.data.groups[]` entry (for example `id="gemini"`, `label="Gemini Models"`, `model_labels=[...]` parsed from `"Models within this group: ..."`; `id="claude_gpt"`, `label="Claude and GPT models"`, `model_labels=[...]`).
  - `exhausted`: `True` when either `five_hour` or `weekly` is at `100%` (and, for Codex, or `ordinaryUsageAllowed is False`).
  - `resets_at` / `resets_label`: earliest active blocking reset time among exhausted windows in the pool (or `None` when not exhausted).
- **`ProviderUsage` semantics:**
  - `exhausted`: `True` only when **all** pools in `pools` are exhausted (`pools` non-empty and `all(pool.exhausted for pool in pools)`). For single-pool hosts this equals `pools[0].exhausted`.
  - `resets_at` / `resets_label`: earliest active blocking reset among exhausted pools when `exhausted` is `True`.
  - `checked_at`: ISO-8601 UTC timestamp when the probe settled.
- **`ProviderInfo`:** add `usage: ProviderUsage | None = None`.
- **Error contract on `POST /api/subjects/{subject}/runs`:** add HTTP `429` (`ErrorResponse(error="quota_exhausted", detail=...)`) when the selected provider/pool is exhausted and `now < resets_at`.

---

## 3. Backend Module, Trust Boundary, Caching & Refresh

### Module Ownership
- Add `groundly/web/provider_usage.py` inside the existing `web` layer in `pyproject.toml` (no `import-linter` contract changes).

### Trust Boundary
- Usage probes ONLY run for a provider after `_resolve_qualified(profile, path_env)` succeeds, receiving the verified `_VerifiedLaunch` (`verified.cli.real_path`, `verified.argv`, `verified.cache_key`) directly.
- Unqualified, missing, or statically failed hosts NEVER run usage probes and always return `usage=None`.
- For `agy`, invoke verified `verified.cli.real_path` directly with `["usage", "--json"]`.
- For `codex`, invoke verified `verified.cli.real_path` directly with `["app-server"]`.
- For `claude`, invoke verified `verified.argv` (already pinned to the verified `@agentclientprotocol/claude-agent-acp` adapter + `claude` CLI).

### Subprocess Hardening
- Every probe runs with `start_new_session=True`, an isolated `tempfile.TemporaryDirectory`, `_build_subprocess_env(profile, path_env)`, a hard timeout `USAGE_TIMEOUT_S = 8.0`, and process-group teardown via `acp_driver._terminate_proc`.
- For `claude`, `new_session` passes `mcp_servers=[]` and `**profile.session_meta` (`tools: []`, `settingSources: []`, `strictMcpConfig: True`, `persistSession: False`, `permissionMode: "default"`) through `_StrictStdioTransport` + `_ProbeClient` (denying any permission request).

### Caching, Coalescing & Lifecycle Hooks
- Process-local `_USAGE_CACHE: dict[str, _CachedUsage]` keyed by `profile.id`, also storing `verified.cache_key` so any binary, adapter, or config fingerprint change invalidates immediately.
- **TTLs:**
  - Positive snapshot TTL: `USAGE_TTL_S = 90.0` seconds.
  - Negative/error/timeout TTL: `USAGE_ERROR_TTL_S = 30.0` seconds (prevents a stalled probe from repeatedly slowing `GET /api/runs`).
- **Automatic reset-time expiry:** If a cached snapshot has `exhausted=True` or any pool has `exhausted=True` whose `resets_at` timestamp is `<= now` (UTC), treat that cache entry as expired immediately so the host unlocks automatically right after the reset window without waiting for the 90s TTL.
- **In-flight coalescing:** Per-provider `threading.Event` / lock coordination so concurrent `GET /api/runs` or refresh calls share one active probe per provider instead of spawning duplicate subprocesses.
- **Integration hooks:**
  - `GET /api/runs`: `discover_providers()` attaches cached or freshly probed `usage` to each qualified `ProviderInfo` (running probes concurrently across providers via `ThreadPoolExecutor`).
  - `POST /api/runs/refresh`: new same-origin CSRF-protected endpoint (`_require_page_json`, `EmptyRequest`, returns `RunsInfoResponse`, `operation_id="refreshRuns"`). Invalidates `_USAGE_CACHE` for all providers, refreshes `shell_path`, re-runs discovery + usage probes in parallel, and returns fresh `RunsInfoResponse`.
  - **Post-run invalidation:** When `Runner` finishes any attempt (`done`, `failed`, `stopped`), call `provider_usage.invalidate(provider_id)` so the next `GET /api/runs` reads fresh percentages.
  - **Live Claude rate-limit signal:** If `_AcpClient` receives a `session/update` `usage_update` frame with `_meta["_claude/rateLimit"]` indicating `status == "rejected"`, call `provider_usage.invalidate("claude")` immediately (and optionally cache the structured `resetsAt` hint until a full `/usage` probe completes).

### Server-Side Launch & Dequeue Guard (`run_providers.py` + `runs.py`)
- Add helper `pool_for_selection(provider: ProviderInfo, model_id: str | None) -> UsagePool | None`:
  - If `provider.usage is None` or `not provider.usage.pools`: return `None`.
  - Single-pool (`len(pools) == 1`): return `pools[0]`.
  - Multi-pool (`len(pools) > 1`, e.g. `agy`): resolve target `model_id` (falling back to `provider.default_model`), find its display `ModelInfo.label` in `provider.models`, and match case-insensitively against each `pool.model_labels`. Fallback prefix heuristics are limited to `"Gemini"` → `"gemini"` pool and `"Claude"`/`"GPT"` → `"claude_gpt"` pool; if still ambiguous/unknown, return `None` rather than blocking blindly.
- In `resolve_driver(selection)`:
  - Resolve qualified driver and attach/read usage (`force=False`; if exhausted and `resets_at <= now`, force one fresh probe before deciding).
  - Determine `blocking_pool = pool_for_selection(info, selection.model)`; if `info.usage and info.usage.exhausted`, treat all pools as exhausted.
  - If the blocking pool (or all pools) is still exhausted after any reset check, raise `RunError("quota_exhausted", detail, 429)` with a path-free message containing the reset time (e.g. `"Codex limit reached — resets at 14:55."` or `"Codex limit reached — try again after reset."`).
- On dequeue in `Runner`, `RunError("quota_exhausted", ...)` fails that attempt cleanly with `host_outcome.status = "not_launched"`, `host_outcome.reason = "quota_exhausted"`, and advances the queue without switching hosts.

---

## 4. Privacy & Security Guarantees

- **Explicit allowlist serialization:** Only normalized `{window, used_percent, resets_at, resets_label}`, `{id, label, model_labels, five_hour, weekly, exhausted, resets_at, resets_label}`, and `checked_at` cross `/api/runs`.
- **Discard all sensitive / local-host data before caching or serialization:** Never persist or return `accountId`, `email`, `organization`, `planType`, `rateLimitUpsell`, `upgradeUri`, `behaviors` (`day`/`week` request counts, recommendations), `mcp_servers`, or `session` cost/tokens.
- **No path or raw payload logging:** Path-free detail strings on API responses; log only sanitized error classes/messages at `DEBUG` (never raw probe payloads at `INFO` or `WARNING`).
- **Zero `{@html}` in Svelte:** All strings (`label`, `resets_label`, pool names, model labels) render strictly as text nodes.
- **Timestamp normalization:** Epoch-0 timestamps (`<= 0` or `1970-01-01T00:00:00Z`) normalize to `None`.

---

## 5. Frontend UX & Components (`web/src/lib/`)

### Typed API & Stores
- **`web/src/lib/api/client.ts`:** Re-export `ProviderUsage`, `UsagePool`, `UsageWindow` from `schema.d.ts`.
- **`web/src/lib/run.svelte.ts`:**
  - Add `refreshProviders(): Promise<RunsInfo | null>` calling `POST /api/runs/refresh` (`body: {}`), guarding concurrent updates with `stateSeq` and updating `available`, `providers`, `reason`, `target` (plus queue/recent).
  - After `applySettled(settled)`, trigger a quiet `void attach()` so usage percentages refresh automatically once a run completes, fails, or stops.
  - Handle HTTP `429` (`quota_exhausted`) in `postStart()` by calling `await attach()` (matching `409` handling) so the picker updates immediately with the latest reset time.
- **`web/src/lib/run-selection.svelte.ts`:**
  - Add `activeExhaustedPool(provider: ProviderInfo, modelId: string | null): UsagePool | null` matching backend `pool_for_selection` semantics (if `provider.usage?.exhausted` is true, return the first exhausted pool; otherwise check the matched pool for `modelId ?? provider.default_model`).
  - Add `formatResetTime(target: { resets_at?: string | null; resets_label?: string | null }): string | null` formatting ISO UTC timestamps into local `HH:MM` (if today) or `MMM d, HH:MM` (using `Intl.DateTimeFormat`), falling back to sanitized `resets_label` when `resets_at` is absent.
  - Extend `issue(providers)` to return `"quota_exhausted"` when `activeExhaustedPool(provider, current.model)` is non-null (checked after availability/catalog/model validity checks).

### UI Components
- **New component `web/src/lib/components/ProviderUsagePanel.svelte`:**
  - Props: `provider: ProviderInfo`, `selectedModelId: string | null`, `refreshing: boolean`, `onrefresh: () => void`.
  - Header row: `"Usage"` label + compact `"Refresh usage"` icon button (`RefreshCw`, spinning when `refreshing`).
  - **Single-pool layout (`pools.length === 1`):** Two compact meter rows (`5h` and `Weekly`), each showing `"5h"` / `"Weekly"`, `used_percent + "%"` (`tabular-nums`), horizontal progress bar (`<75%` `bg-foreground/70`, `75–94%` `bg-amber-500`, `≥95%` `bg-destructive`), and subtle reset time caption (`Resets HH:MM` / `Resets MMM d, HH:MM`).
  - **Multi-pool layout (`pools.length > 1`, Antigravity):** **Side-by-side 2-column grid** (`grid-cols-2 gap-2`), rendering one compact card per pool (`Gemini Models` | `Claude and GPT models`), subtly highlighting the card whose pool matches `selectedModelId` (`border-foreground/30`), each showing its `5h` and `Weekly` `%` bars and reset times.
  - **Exhausted banner:** When `activeExhaustedPool` is non-null (or `usage.exhausted` is true), render `"Limit reached · resets at <time>"` (or `"Limit reached"` if no reset time) + inline `"Refresh"` action; for multi-pool hosts where another pool still has quota, include `"Switch model pool or refresh"`.
  - **Null/unavailable usage (`provider.usage === null`):** Render a quiet `"Usage unavailable"` line with the `"Refresh"` button; never blocks launching.
- **`web/src/lib/components/RunAction.svelte`:**
  - Widen the popover slightly (`w-[22rem] max-w-[calc(100vw-24px)]`) so side-by-side Antigravity pools fit without clipping on mobile or desktop.
  - Keep exhausted qualified hosts clickable/selectable as normal qualified tabs (`entry.available === true`), with a subtle status indicator dot when `entry.usage?.exhausted` is true (never mark an exhausted host unavailable).
  - Render `<ProviderUsagePanel>` inside the `viewedAvailable` branch directly beneath the provider tabs so switching between `Claude Code`, `Codex`, and `Antigravity` immediately displays real 5h/weekly quota before choosing models/effort.
  - When `problem === "quota_exhausted"`, disable the popover's `Run` button (`disabled={blocked || !viewedAvailable || Boolean(problem)}`), include `"quota_exhausted"` in `needsChoice` (so clicking primary `Run` opens the popover instead of silently launching), and show `problemMessage` (`"Limit reached · resets at <time>. Refresh or choose another provider."`).
  - Wire both `"Re-check"` (for unavailable providers) and `"Refresh"` (for usage) to `runStore.refreshProviders()` so explicit user clicks always bypass the 90s TTL cache.

---

## 6. Edge Cases & Testing Strategy

Every behavior below MUST have dedicated unit/integration test coverage:
1. **`agy` epoch-0 normalization:** `1970-01-01T00:00:00Z` normalizes to `resets_at=None`, `used_percent=0`.
2. **`agy` partial exhaustion:** Gemini `5h` = `100%`, Claude/GPT = `0%` → `ProviderUsage.exhausted=False`; selecting a Gemini model disables Run (`quota_exhausted`), whereas switching to a Claude model enables Run.
3. **`codex` exhaustion & API key:** `ordinaryUsageAllowed=False` + `usedPercent=100` sets `exhausted=True` and ISO UTC `resets_at`; API-key account (`rateLimits=None`) yields `usage=None` without failing discovery or launch.
4. **`claude` privacy stripping & format drift:** `/usage` output containing `### This session`, `### What’s using your limits?`, and MCP tables never leaks MCP server names, request counts, email, or dollar cost into `ProviderUsage`; missing `### Limits` returns `usage=None` cleanly.
5. **Unqualified binary boundary:** Unqualified, fake, or swapped binaries never invoke a usage probe.
6. **Timeout & negative cache:** Subprocess exceeding `USAGE_TIMEOUT_S` kills its process group, returns `usage=None`, caches negative result for `USAGE_ERROR_TTL_S` (30s), and keeps the host launchable.
7. **Coalescing & reset expiry:** Concurrent `GET /api/runs` requests trigger a single probe per provider; expired `resets_at <= now` busts the cache prior to the 90s TTL.
8. **Run lifecycle invalidation & queue guard:** Settling a run invalidates that provider's cache; Claude `_meta._claude/rateLimit` `rejected` invalidates cache immediately; a queued run whose provider becomes exhausted fails cleanly on dequeue with `host_outcome.reason == "quota_exhausted"` and advances the queue without switching hosts.
