# `AgentDriver` Interface & ACP Experimental Branch (`exp/acp-agent-driver`)

Status: experimental branch design, 2026-12-05. Lives on `exp/acp-agent-driver` only; does **not** amend decisions 55 or 57 on `main` unless promoted after real-work evaluation.

## Intent

Groundly's page runner currently pairs two bespoke CLI integrations (`claude -p --output-format stream-json` and `codex app-server`), with Codex translating its events into Claude's `stream-json` dict shape so `Steps` and `StreamTracker` can read them. Meanwhile, our ACP feasibility spike (`agent-client-protocol` 1.1.0) showed two concrete realities:

1. One Python ACP client can drive `@agentclientprotocol/claude-agent-acp`, `@agentclientprotocol/codex-acp`, and native `agy acp` (and future native-ACP CLIs such as Gemini CLI or OpenCode), **but** none of the three enforce Decision 57 isolation out of the box (all three ran `ls /` and web search in default ACP mode without calling `request_permission`, and `agy acp` omitted `raw_output` on MCP `tool_call_update`).
2. `Runner`, `Steps`, and `StreamTracker` benefit immediately from a driver-agnostic `AgentDriver` interface and neutral internal event IR, regardless of which protocol wins long-term.

This branch swaps page runs onto a single `AgentDriver` abstraction backed by `AcpDriver` across **`claude`**, **`codex`**, and **`agy`**, adds Groundly-side flow-scoped stdio MCP (`page_flow.py`) with a run-scoped outcome side-channel, and runs in **audit mode** (hardening what each ACP agent supports, denying non-Groundly permission requests, and surfacing any unasked non-Groundly tool calls in the run strip without aborting) so we can evaluate real-work chore quality and isolation behavior side-by-side.

## Goals, non-goals, anti-goals

- **Goal:** Decouple `Runner`, `Steps`, and `StreamTracker` (`groundly/web/runs.py`) from Claude's `stream-json` dict shape via an `AgentDriver` protocol and Groundly-owned `RunEvent` IR (`groundly/web/driver.py`).
- **Goal:** Drive `claude` (`claude-agent-acp`), `codex` (`codex-acp`), and native `agy` (`agy acp`) through one `AcpDriver` (`groundly/web/acp_driver.py`) over `agent-client-protocol>=1.1`, keeping Groundly's browser REST/SSE contract, single-run queue, Stop, 20-minute timeout, and process-group cleanup unchanged.
- **Goal:** Enforce per-flow Groundly tool allowlists and single-subject scoping inside Groundly's own stdio MCP surface (`groundly/mcp/page_flow.py`), paired with a run-scoped JSONL outcome side-channel so `Steps`, `map_written`, `accepted`/`rejected` counts, and UI refreshes work identically even when an agent (such as `agy`) emits `raw_output: null`.
- **Goal:** Run ACP chores in **audit mode**: apply per-agent hardening, deny every non-Groundly `request_permission` call, and surface any denied or unasked non-Groundly tool execution as an `[audit]` step in the run strip without halting the chore.
- **Non-goal:** Interactive multi-turn study chat in the browser (deferred; enabled later by `AgentDriver` + `RunEvent`), A2A support, bundling Node/`npm` inside Groundly, or relaxing Decision 57 on `main`.
- **Anti-goal:** Groundly holding API keys or constructing an LLM client (Decision 37 still holds); trusting model prose instead of Groundly MCP tool results for `map_written`, question counts, or grading verdicts; leaking grandchild `groundly mcp` or adapter processes on Stop/timeout/shutdown; pulling ML/retrieval modules into `groundly/web/` or breaking `import-linter` layer boundaries.

---

## 1. `AgentDriver` Interface & Neutral Event IR (`groundly/web/driver.py`, `runs.py`, `run_providers.py`)

### Neutral internal event IR (`RunEvent`)

Drivers yield frozen dataclasses instead of raw provider JSON dicts:

```python
@dataclass(frozen=True)
class ReadyEvent:
    """Handshake/session initialization succeeded; transition Runner from starting to thinking."""


@dataclass(frozen=True)
class DeltaBlockStart:
    channel: Literal["thinking", "text"]


@dataclass(frozen=True)
class DeltaChunk:
    channel: Literal["thinking", "text"]
    text: str


@dataclass(frozen=True)
class ToolStart:
    call_id: str
    name: str  # bare Groundly tool name, e.g. "search", "submit_questions"
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolEnd:
    call_id: str
    name: str
    output: dict[str, Any] | None
    is_error: bool


@dataclass(frozen=True)
class AuditViolation:
    tool: str
    action: Literal["denied", "ran_unasked"]


@dataclass(frozen=True)
class RunDone:
    summary: str | None
    error: tuple[str, str] | None


RunEvent = (
    ReadyEvent | DeltaBlockStart | DeltaChunk | ToolStart | ToolEnd | AuditViolation | RunDone
)
```

- `RunFault(reason: str, detail: str)` moves to `groundly/web/driver.py` as the shared driver failure exception.
- `StreamTracker` consumes `ReadyEvent`, `DeltaBlockStart`, `DeltaChunk`, `ToolStart`, and `ToolEnd` to produce `PhaseEvent` and `DeltaEvent` — preserving the browser's exact SSE frames (`snapshot`, `queue`, `phase`, 40 ms coalesced `delta`, `step`, `done`) with zero frontend protocol changes.
- `Steps` consumes `ToolStart`, `ToolEnd`, and `AuditViolation`:
  - `ToolStart` / `ToolEnd` keep the existing plain-English wording (`"Reading the course"`, `"Submitting N questions"`, `"N stored, M rejected"`, `"Topic map stored"`, `"A topic map already exists"`), `map_written`, `map_conflict`, and `refresh` flags.
  - `AuditViolation` emits `("[audit] Denied {tool}", False)` when `action == "denied"` and `("[audit] Unasked tool: {tool}", False)` when `action == "ran_unasked"`.

### `RunSpec`, `RunHandle`, and `AgentDriver` protocol

```python
ProviderId = Literal["claude", "codex", "agy"]


@dataclass(frozen=True)
class RunSpec:
    kind: Literal["write", "grade", "map"]
    subject: str
    topic_id: int | None
    prompt: str
    skill_path: str
    allowed_tools: frozenset[str]  # bare Groundly names from run_flows.py
    selection: RunSelection
    cwd: Path
    path_env: str
    mcp_url: str | None
    outcome_file: Path


class RunHandle(Protocol):
    def events(self) -> Iterator[RunEvent]: ...
    def stop(self) -> None: ...  # cooperative cancel + process-group kill
    def alive(self) -> bool: ...
    def wait(self) -> int | None: ...
    def stderr_tail(self, max_bytes: int = 500) -> str: ...


class AgentDriver(Protocol):
    id: ProviderId
    label: str

    def discover(self, path_env: str) -> ProviderInfo: ...  # raises RunError
    def launch(self, spec: RunSpec) -> RunHandle: ...  # raises RunError
```

- `Runner` (`groundly/web/runs.py`) creates the run's private `outcome_file` (`0600` temp file, cleaned up in `_read`'s `finally`), resolves the `AgentDriver` from `run_providers.py`, calls `driver.launch(spec)`, iterates `handle.events()`, and on `stop()` / 20-minute timeout / `shutdown()` calls `handle.stop()`.
- `Runner` holds no `subprocess.Popen` or `provider.id == "codex"` branches.
- Because `exp/acp-agent-driver` is an **ACP-only experiment**, `groundly/web/codex_app.py`, `groundly/web/codex_run.py`, and Claude's `build_argv` / `_claude_events` / `check_init` are removed from the active code path so `Runner` is exercised end-to-end strictly through `AgentDriver` and `AcpDriver`.

---

## 2. `AcpDriver`, Per-Agent Profiles, Discovery & Audit Mode (`groundly/web/acp_driver.py`)

### Subprocess & asyncio bridge

`agent-client-protocol` (`acp`) is `asyncio`-native while `Runner` drives runs from worker threads. `AcpDriver.launch(spec)` starts one daemon worker thread inside `RunHandle` owning a private `asyncio` event loop and pushing `RunEvent` items into a `queue.Queue[RunEvent | Exception | None]`.

Rather than `acp.spawn_agent_process()` (whose `spawn_stdio_transport` helper does not accept `start_new_session=True`), `AcpDriver` spawns the child process directly via:

```python
proc = await asyncio.create_subprocess_exec(
    *argv,
    stdin=asyncio.subprocess.PIPE,
    stdout=asyncio.subprocess.PIPE,
    stderr=stderr_fd,
    cwd=str(spec.cwd),
    env={**os.environ, "PATH": spec.path_env},
    start_new_session=True,
    limit=10_000_000,
)
conn = acp.connect_to_agent(client, proc.stdin, proc.stdout, use_unstable_protocol=True)
```

Two spike findings dictate this exact setup:
1. `start_new_session=True` places the agent, any `npx` wrapper, and any stdio `groundly mcp` grandchild in their own process group so `os.killpg` reaps the entire tree cleanly.
2. `use_unstable_protocol=True` handles `auth/status_update` notifications emitted by both `claude-agent-acp` and `codex-acp` cleanly instead of raising `RequestError: Method not found`.
3. `limit=10_000_000` prevents `asyncio.LimitOverrunError` on large tool-result JSON-RPC lines.

**Cooperative Stop & teardown (`RunHandle.stop()`):**
1. Schedule `conn.cancel(session_id)` on the handle's event loop (up to `2.0 s` grace).
2. Close `stdin`, send `SIGTERM` to the process group (`os.killpg(proc.pid, signal.SIGTERM)`), wait up to `5.0 s`, and escalate to `SIGKILL` (`os.killpg(proc.pid, signal.SIGKILL)`).

### Per-agent `AcpProfile` definitions

All three profiles:
- Advertise minimal disabled `ClientCapabilities(fs=FileSystemCapabilities(read_text_file=False, write_text_file=False), terminal=False)`.
- Inject a single stdio MCP server named **`groundly_page`** (`McpServerStdio`) pointing at `sys.executable -P -m groundly mcp --page-flow <kind> --page-subject <subject> --page-outcome-file <outcome_file>`, with `GROUNDLY_HOME` and `HF_*` env vars preserved. Naming it `groundly_page` avoids merging with any student-configured `groundly` server in Codex, and using stdio satisfies `agy` (`mcp_capabilities.http = false`) while still forwarding model calls to a running `groundly start` via `ForwardMiddleware`.
- Prefer a direct adapter binary on `PATH` (`claude-agent-acp` / `codex-acp`) when installed, falling back to `npx -y --package=@agentclientprotocol/<pkg> -- <bin>` (eliminating the ~7–8 s `npx` cold startup when preinstalled).

| Profile (`id`) | Required binaries | Launch command | Hardening & skill delivery |
|---|---|---|---|
| `claude` (`Claude Code`) | `claude` + (`claude-agent-acp` or `npx`) | `claude-agent-acp` (or `npx -y --package=@agentclientprotocol/claude-agent-acp -- claude-agent-acp`) | `new_session(..., field_meta={"claudeCode": {"options": {"settingSources": [], "tools": [], "strictMcpConfig": True, "persistSession": False, "permissionMode": "default"}}})`, `system_prompt` carrying packaged `SKILL.md`, plus `set_session_mode("default")` if supported |
| `codex` (`Codex`) | `codex` + (`codex-acp` or `npx`) | `codex-acp` (or `npx -y --package=@agentclientprotocol/codex-acp -- codex-acp`) | `set_session_mode("read-only")`; packaged `SKILL.md` prepended to the prompt (`system_prompt` capability is `null`) |
| `agy` (`Antigravity`) | `agy` (native ACP; zero Node/`npx`) | `agy acp --include-default-customizations=false --sandbox` | `set_session_mode("default")`; packaged `SKILL.md` passed via `field_meta={"antigravity": {"systemPrompt": {"append": skill_text}}}` (falling back to prompt prefix if `initialize.agent_capabilities.field_meta.antigravity.systemPrompt` is absent) |

For each run, after `new_session`, if `spec.selection.model` or `spec.selection.effort` is set, `AcpDriver` applies it via `conn.set_config_option(session_id=..., config_id=..., value=...)` using the option IDs learned during discovery.

### Discovery & catalog caching (`groundly/web/run_providers.py`, `acp_driver.py`)

- `discover(path_env)` verifies required binaries exist on `path_env` (`claude`/`codex`/`agy`, plus adapter or `npx` for Claude/Codex), then runs a bounded short-lived ACP handshake (`initialize` + `new_session` in a temporary directory with `mcp_servers=[]`, 20 s timeout) to read `NewSessionResponse.config_options` by `category`:
  - `category == "model"` → `ProviderInfo.models` (`ModelInfo(id=opt.value, label=opt.name, efforts=...)`) and `default_model = opt.current_value` when `opt.current_value` matches a returned `ModelInfo.id` (otherwise `None`).
  - `category == "thought_level"` → available effort values and the provider's exact `config_id` (`effort` on Claude, `reasoning_effort` on Codex, `thought_level` on `agy`).
- Results are cached in memory keyed on `(driver.id, executable_path, stat_identity)` for the server process; failures raise `RunError` (`no_host` or `incompatible_host`) and are never cached.
- `discover_providers()` runs probes for all three drivers concurrently (bounded `ThreadPoolExecutor(max_workers=len(DRIVERS))`), so cold discovery pays `max(t)` rather than `sum(t)`, and retains the existing single-shot interactive login-shell `PATH` refresh when zero drivers are found.

### Audit mode (`request_permission` & `session_update`)

- **`request_permission(session_id, tool_call, options)`:**
  - Parse the requested tool name (`tool_call.name`, `tool_call.title`, `tool_call.raw_input`) and determine whether it targets `groundly_page` and its bare name is in `spec.allowed_tools`.
  - If allowlisted: select the first `allow_once` option (`AllowedOutcome(option_id=...)`).
  - Otherwise: select the first `reject_once` / `reject_always` option if offered, else `DeniedOutcome()`, log a warning (`logger.warning`), and emit `AuditViolation(tool=..., action="denied")`.
- **`session_update(session_id, update)`:**
  - `AgentThoughtChunk` / `AgentMessageChunk`: track current channel (`"thinking"` / `"text"`), emit `DeltaBlockStart` on channel switch and `DeltaChunk` with text; accumulate `AgentMessageChunk` text (tail-capped at `MAX_SUMMARY_CHARS`) as the run summary.
  - `ToolCallStart` (`tool_call`) / `ToolCallProgress` (`tool_call_update`):
    - Ignore Codex's internal review bookkeeping (`tool_call_id` starting with `"guardian_assessment:"` or `kind == "think"` with title `"Guardian Review"`).
    - Identify Groundly tool calls (by matching `groundly_page` + bare name in `spec.allowed_tools`, stripping adapter prefixes such as `mcp__groundly_page__` or `mcp_groundly_page_`). Emit `ToolStart` when entering `in_progress`/`pending` (once per `tool_call_id`) and `ToolEnd` when `status` reaches `completed` or `failed`.
    - For any **non-Groundly** tool reaching `in_progress` or `completed` (e.g. `Bash`, `exec_command`, `run_command`, `WebSearch`, `webSearch`, `search_web`, or another MCP server): log a warning and emit `AuditViolation(tool=..., action="ran_unasked")` once per `tool_call_id` without aborting the run.
  - Unsupported client callbacks (`read_text_file`, `write_text_file`, `create_terminal`) raise `RuntimeError` so even a misbehaving adapter cannot delegate FS/shell execution to Groundly.

---

## 3. Flow-Scoped Stdio MCP & Outcome Side-Channel (`groundly/mcp/page_flow.py`, `groundly/cli/mcp.py`)

Generalize `groundly/mcp/page_map.py` into `groundly/mcp/page_flow.py` (`PageFlowMiddleware`, `create_page_flow_server`) and expose hidden CLI options on `groundly mcp`:

- `--page-flow [map|write|grade]`
- `--page-subject <subject>`
- `--page-outcome-file <path>` (optional; `0600` regular file created by `Runner`)
- Keep `--page-map-subject <subject>` working as a backwards-compatible alias for `--page-flow map --page-subject <subject>`.

### Per-flow server allowlists and subject enforcement

| Flow (`--page-flow`) | Exposed tools | Subject lock rules |
|---|---|---|
| `map` | `outline`, `get_page`, `search`, `submit_tree` | All tools require `subject == target`; `submit_tree` injects `if_unmapped=True` (identical to existing `page_map.py`) |
| `write` | `list_subjects`, `progress`, `topic`, `search`, `get_page`, `submit_questions` | `progress`, `topic`, `search`, `submit_questions`, and `get_page` (`parse_citation_uri`) require `subject == target`; `list_subjects` filters its returned list to `[entry for entry in result if entry.get("subject") == target]` |
| `grade` | `review_answers`, `get_page` | `review_answers` and `get_page` (`parse_citation_uri`) require `subject == target` |

- `ActivityMiddleware(..., page_run=True)` and `ForwardMiddleware(..., page_run=True)` remain registered, so `search`, `submit_tree`, and `submit_questions` still forward to a running `groundly start` and share its single `bge-m3` + reranker model load (Decision 54).
- When `--page-outcome-file` is passed, `PageFlowMiddleware` appends one JSON line per completed tool call (best-effort `0600`, serialized via `json.dumps`):
  ```json
  {"tool": "submit_questions", "is_error": false, "result": {"accepted": [...], "rejected": [...]}}
  ```
- In `AcpDriver`, whenever a `groundly_page` `ToolCallProgress` finishes (`completed` or `failed`) with `raw_output is None` (such as on `agy acp`), `AcpDriver` parses the matching tool record from `spec.outcome_file` and populates `ToolEnd.output` / `is_error`. If `raw_output` is present (`claude-agent-acp`, `codex-acp`), `AcpDriver` parses `raw_output` directly (extracting `structuredContent.result` / JSON text) and falls back to `outcome_file` if parsing fails.

---

## 4. Schemas, Frontend (`agy`), Dependency & Error Mapping

### Dependency & layer boundaries
- `pyproject.toml`: add `"agent-client-protocol>=1.1"` to `dependencies`.
- `groundly/web/acp_driver.py` imports only `acp`, stdlib, `groundly.core.paths`, `groundly.web.*` — zero ML or retrieval imports, keeping `test_importing_web_app_pulls_in_no_ml_or_retrieval` and `lint-imports` passing.

### Backend schemas & OpenAPI (`groundly/web/schemas.py`, `web/`)
- Define `ProviderId = Literal["claude", "codex", "agy"]` in `groundly/web/schemas.py` and use it on `RunSelection.provider` and `ProviderInfo.id`.
- Regenerate `web/openapi.json` and `web/src/lib/api/schema.d.ts` via Groundly's existing OpenAPI export script (`groundly/web/openapi.py` / `vp run`).

### Frontend (`web/src/`)
- `web/src/lib/run-selection.svelte.ts`: add `agy: "Antigravity"` to `PROVIDER_LABELS` and update `isProvider` to accept `"agy"`.
- `web/src/lib/components/ProviderMark.svelte`: add an inline `<svg>` mark for `provider === "agy"` alongside `"claude"` and `"codex"`.
- Rebuild committed static bundle (`groundly/web/static/page.js`, `groundly/web/static/page.css`).

### Error mapping

| Failure condition | `RunError` / `RunFault` reason | Student-facing behavior |
|---|---|---|
| Required CLI (`claude`, `codex`, `agy`) or adapter/Node missing from `PATH` | `no_host` / `provider_unavailable` | Provider absent from switcher; `503` on direct start |
| ACP handshake / `new_session` failure or timeout | `incompatible_host` (discovery) / `host_error` (run) | Provider omitted (uncached) or run fails naming cause + stderr tail |
| ACP `Authentication required` / expired login | `host_error` | Run fails with agent's login hint (e.g. `claude auth login`) |
| Agent process crashes mid-run | `host_exit` | Run fails with exit code + stderr tail; queue advances |
| Stop button or 20-minute timeout | `stopped` / `timeout` | `conn.cancel` + `os.killpg`; partial MCP commits stay visible on refresh |

---

## 5. Acceptance Criteria & Verification

### Automated (offline, CI-safe)
1. **Fake ACP agent contract tests (`tests/web/`):** Drive `AcpDriver` and `Runner` against an in-repo fake `acp.Agent` script (`run_agent`) covering:
   - `config_options` discovery (`model` + `thought_level` with distinct `config_id`s per profile) and non-caching of failed probes;
   - `claude` `_meta.claudeCode.options` hardening, `codex` `read-only` mode + `groundly_page` server naming, `agy` `--include-default-customizations=false --sandbox` + `field_meta.antigravity.systemPrompt.append`;
   - streaming `AgentThoughtChunk` + `AgentMessageChunk` → SSE `phase` / `delta` frames, and `ToolStart` / `ToolEnd` → `Steps` (`"N stored, M rejected"`, `"Topic map stored"`, `"A topic map already exists"`);
   - `raw_output: null` fallback reading from `outcome_file`;
   - audit mode denying non-Groundly `request_permission` (`[audit] Denied ...`) and logging unasked non-Groundly tool executions (`[audit] Unasked tool: ...`) without aborting the run;
   - Stop and timeout issuing `conn.cancel` and reaping the entire child process group (verified via child PID liveness check);
   - authentication error mapping and queue advance after failure.
2. **Flow-scoped MCP tests (`tests/mcp/`):** `PageFlowMiddleware` enforces per-flow tool allowlists (`map`, `write`, `grade`), subject-locks every tool including filtering `list_subjects` on `write`, preserves `if_unmapped=True` on `map`, and writes valid JSONL rows to `--page-outcome-file`.
3. **Full existing verification gates:** `uv run pytest`, `uv run ruff check`, `uv run pyrefly check`, `uv run lint-imports`, `test_committed_openapi_json_matches_fastapi_schema`, and frontend `vp test` / `svelte-check` / build all pass.

### Real-work evaluation matrix (manual smoke on disposable subject)
Run `groundly start` on `exp/acp-agent-driver` against a disposable subject and execute all three flows (`map`, `write`, `grade`) with each of `claude`, `codex`, and `agy`:
- Record whether each run completes through Groundly's verification gates;
- Inspect `[audit]` steps and stderr logs for any tool-isolation leaks or leaked user MCP servers;
- Compare wall time, streaming quality (thought vs. message chunks), and output quality against `main` to decide what to promote back to `main` (`AgentDriver` + IR + `page_flow.py` unconditionally, and whether ACP adapters warrant adoption).
