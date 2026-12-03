# Codex Page Runs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The page's Create topic map, Write questions and Grade now buttons can run the student's own Codex, held to Groundly's tools by an approval gate during the run (decision 57).

**Architecture:** `run_providers.py` becomes a table of agents (Claude Code, Codex) found on the process PATH merged with the student's login-shell PATH. A Codex run drives `codex app-server` over stdio JSON-RPC: Groundly answers every approval request and translates Codex's notifications into the Claude stream-json event shapes `Runner._read` already consumes (`system/init`, `assistant` tool_use, `user` tool_result, `stream_event` deltas, `result`), so `Steps`, `StreamTracker`, settlement, Stop and timeout are reused unchanged. Any isolation fault raises `RunFault` and ends the run.

**Tech Stack:** Python ≥3.11 stdlib (`subprocess`, `threading`, `json`), FastAPI app unchanged, pytest with fake executables on PATH. No new dependency and no frontend change: the switcher already accepts `codex`.

**Spec:** [docs/superpowers/specs/2026-12-03-codex-page-runs-design.md](../specs/2026-12-03-codex-page-runs-design.md) — decision 57 in `docs/groundly-spec.md`.

## Global Constraints

- Groundly constructs no LLM client, holds and passes no key, never reads, copies or links Codex credentials.
- Codex minimum version `0.172.0`; version line format `codex-cli X.Y.Z`.
- Codex launch disables exactly: `apps browser_use browser_use_external computer_use goals hooks image_generation in_app_browser multi_agent plugins remote_plugin shell_tool shell_snapshot unified_exec view_image skill_search skill_mcp_dependency_install`. `code_mode_host` stays on.
- Thread: `ephemeral: true`, `sandbox: "read-only"`, `approvalPolicy: "untrusted"`, `cwd` = the existing run dir (`groundly_home() / ".host-run"`), `developerInstructions` = the flow's packaged `SKILL.md` text; `config`: `web_search = "disabled"`, every server in the student's effective `mcp_servers` `{"enabled": false}`, and `mcp_servers.groundly_page` = Groundly's server with `enabled_tools` = the flow's bare tool names.
- Model goes on `thread/start` (`model`); effort goes on `turn/start` (`effort`). Null selection fields are omitted.
- Only `groundly_page` tools in the flow allowlist (`WRITE_TOOLS`, `GRADE_TOOLS`, `MAP_TOOLS`) may be accepted or may complete; everything else ends the run `isolation_failed`.
- The prompt is `build_prompt()`'s output, unchanged: subject ID and, for writing, topic ID only.
- macOS and Linux only; Windows stays `unsupported_platform` for every agent.
- Login shell: `$SHELL -ilc`, stdin closed, `TERM=dumb`, 3 s limit, read once per process, re-read only when discovery finds no agent.
- Claude Code runs and their tests stay unchanged.
- Comments state intent and invariants; no history in code (conventions).

## Review Focus

- **Codex not signed in or out of quota:** `turn/start` errors or `turn/completed` has `status: "failed"` with an error message → run fails `host_error` showing that message, never hangs. Test in Task 5.
- **Groundly's server never becomes ready, or app-server never answers:** bounded waits (handshake 30 s, `groundly_page` ready 60 s; tests patch them small) → `groundly_not_connected` or `host_error`, process group killed. Tests in Task 4 and Task 5.
- **`config/read` fails or has no `mcp_servers`:** missing key = no servers to disable; an error response = `isolation_failed` (Groundly cannot know what to switch off). Test in Task 4.
- **An allowlisted Groundly tool call fails** (`status: "failed"`): an ordinary "A tool call failed" step, not an isolation fault. Test in Task 4.
- **Login shell prints banners or errors around PATH, or `$SHELL` is unset/missing:** markers isolate PATH; unset/failing shell leaves the process PATH. Test in Task 1.

---

### Task 1: Login-shell PATH for agent detection

**Files:**
- Create: `groundly/web/shell_path.py`
- Modify: `tests/web/conftest.py` (autouse fixture stubbing the shell read)
- Test: `tests/web/test_shell_path.py`

**Interfaces:**
- Produces: `login_shell_path(timeout: float = 3.0) -> str` (PATH from `$SHELL -ilc`, `""` on any failure); `agent_path(*, refresh: bool = False) -> str` (process PATH entries first, then shell entries, duplicates dropped; shell part cached per process, re-read when `refresh`); `which(name: str, *, refresh: bool = False) -> str | None` (`shutil.which(name, path=agent_path(refresh=refresh))`).

- [ ] **Step 1: Write the failing tests** — each uses a fake shell script written to `tmp_path` and `monkeypatch.setenv("SHELL", ...)`, and resets the module cache:
  - `test_login_shell_path_reads_path_between_markers`: the fake prints `welcome banner\n` then runs the `-c` command; result is exactly the PATH it set (`/opt/x/bin:/usr/bin`).
  - `test_login_shell_path_is_empty_when_shell_fails_or_is_missing`: exit 1 → `""`; `SHELL` unset → `""`; nonexistent path → `""`.
  - `test_login_shell_path_times_out`: the fake sleeps 5 s, `timeout=0.2` → `""` in under 2 s.
  - `test_agent_path_puts_process_entries_first_and_dedups`: process PATH `/a:/b`, shell `/b:/c` → `/a:/b:/c`.
  - `test_which_finds_an_agent_only_on_the_shell_path`: an executable `codex` in a dir only the fake shell's PATH has → `which("codex")` returns its path.
  - `test_shell_is_read_once_unless_refreshed`: the fake appends to a counter file; two `agent_path()` calls → 1 read; `agent_path(refresh=True)` → 2.
- [ ] **Step 2: Run** `uv run pytest tests/web/test_shell_path.py -v` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement `groundly/web/shell_path.py`.** Command `[shell, "-ilc", 'printf "__GROUNDLY_PATH__%s__GROUNDLY_PATH__" "$PATH"']`, `stdin=DEVNULL`, `env={**os.environ, "TERM": "dumb"}`, `capture_output`, `timeout`; extract with a regex between the markers; any `OSError`/`SubprocessError`/missing match → `""`. Cache in a module global guarded by a lock.
- [ ] **Step 4: Add an autouse fixture in `tests/web/conftest.py`** that monkeypatches `shell_path.login_shell_path` to return `""` and clears the cache, so no other web test starts a real shell. `test_shell_path.py` opts out by calling the real function directly (keep a reference before patching, or mark with a fixture override).
- [ ] **Step 5: Run** `uv run pytest tests/web -q` — Expected: PASS (all existing web tests still pass).
- [ ] **Step 6: Commit** `feat(web): read agents' PATH from the student's login shell`.

### Task 2: Agent table, Claude Code as its first row

**Files:**
- Modify: `groundly/web/run_providers.py`
- Modify: `groundly/web/runs.py` (use `ResolvedProvider.path_env` for the child's PATH)
- Test: `tests/web/test_runs.py` (existing tests unchanged; add the new ones)

**Interfaces:**
- Consumes: `shell_path.which`, `shell_path.agent_path`.
- Produces:
  - `@dataclass(frozen=True) class Agent: id: Literal["claude", "codex"]; label: str; executable: str; info: Callable[[str, tuple[int, int, int, int]], ProviderInfo]` (`info` raises `RunError`; the second argument is the `(st_dev, st_ino, st_mtime_ns, st_size)` identity used as cache key, as today).
  - `AGENTS: tuple[Agent, ...]` — Claude Code only in this task; Task 3 appends Codex.
  - `discover_providers() -> tuple[list[ProviderInfo], str | None]` — every agent that resolves, in table order; when none does, retry once with `refresh=True`; reason = the first agent's failure reason when the list is empty, else `None`.
  - `ResolvedProvider(id: str, executable: str, selection: RunSelection, path_env: str)`.
  - `resolve_provider(selection) -> ResolvedProvider` — looks the agent up by `selection.provider`, `provider_unavailable` (503, "<label> is unavailable for page runs") when not in the table or not found; model/effort validation unchanged.
  - `availability()` keeps its signature and meaning for `claude` (existing test).
  - `_UNAVAILABLE["no_host"] = "No supported agent CLI (Claude Code or Codex) is on PATH"`.

- [ ] **Step 1: Write the failing tests:**
  - `test_discovery_finds_claude_on_the_login_shell_path_only`: fake claude's dir removed from process PATH, `shell_path.login_shell_path` patched to return it → `discover_providers()[0]` ids `["claude"]`.
  - `test_discovery_rereads_the_shell_path_when_no_agent_is_found`: first shell read returns `""`, second returns the fake's dir → one `discover_providers()` call finds claude and the shell was read twice.
  - `test_the_run_gets_the_merged_path`: fake claude records `os.environ["PATH"]` (extend `_FAKE` to record it in `calls()`); the shell-only dir appears in it.
  - `test_unknown_provider_is_unavailable`: with only Claude in `AGENTS`, `resolve_provider(RunSelection(provider="codex"))` raises `provider_unavailable`, status 503.
- [ ] **Step 2: Run** `uv run pytest tests/web/test_runs.py -q` — Expected: the four new tests FAIL, the rest PASS.
- [ ] **Step 3: Implement** the table in `run_providers.py`: move `_claude_info` behind the `Agent` row unchanged; `_installed(agent)` generalises `_installed_claude()` using `shell_path.which(agent.executable, refresh=...)`. In `runs.Runner.start`, pass `env={**os.environ, "PATH": provider.path_env}` to `Popen`.
- [ ] **Step 4: Run** `uv run pytest tests/web -q` — Expected: PASS.
- [ ] **Step 5: Commit** `refactor(web): page-run agents as a table, Claude Code first`.

### Task 3: Codex app-server client and discovery

**Files:**
- Create: `groundly/web/codex_app.py`
- Modify: `groundly/web/run_providers.py` (Codex row)
- Create: `tests/web/fake_codex.py` (scripted app-server, run as an executable named `codex`)
- Modify: `tests/web/conftest.py` (`fake_codex` fixture)
- Test: `tests/web/test_codex.py`

**Interfaces:**
- Produces in `codex_app.py`:
  - `APP_SERVER_ARGS: tuple[str, ...]` = `("app-server", "--disable", "apps", ...)` with the 17 features from Global Constraints, in that order.
  - `class AppServerError(Exception)` (`code: int | None`, message).
  - `class AppServer`: `__init__(self, proc: subprocess.Popen, on_request: Callable[[dict], dict], on_notification: Callable[[dict], None])`; starts one reader thread; `request(method: str, params: dict, timeout: float) -> dict` (returns `result`, raises `AppServerError` on an error response, timeout, or closed stdout); `notify(method: str, params: dict | None = None) -> None`; `initialize(timeout: float) -> dict` (sends `initialize` with `clientInfo {"name": "groundly", "version": <groundly version>}` and `capabilities {"experimentalApi": True}`, then `initialized`). A server request (`id` and `method`) is answered with `on_request(msg)`'s return as `result`; a notification goes to `on_notification`. Lines over 1 MB and non-JSON lines are skipped, as in `runs._read`.
  - `model_catalog(executable: str, env: dict, *, timeout: float = 10.0) -> tuple[list[ModelInfo], str | None]` — spawns `[executable, *APP_SERVER_ARGS]`, `initialize`, `model/list`; models with `hidden` false → `ModelInfo(id=m["id"], label=m["displayName"], efforts=[e["reasoningEffort"] for e in m["supportedReasoningEfforts"]])`; second value = the `isDefault` model's id; always kills the process.
- Produces in `run_providers.py`: `_codex_info(path, identity) -> ProviderInfo` (lru_cache like Claude's): `codex --version` must match `codex-cli (\d+)\.(\d+)\.(\d+)` and be ≥ `(0, 172, 0)`, else `incompatible_host`; catalog via `model_catalog`; a catalog failure → `ProviderInfo(id="codex", label="Codex", models=None)` (decision 55's unavailable-catalog state). Append the Codex row to `AGENTS`.
- Produces in tests: `fake_codex` fixture (mirrors `fake_claude`): `.script(steps)` where steps are notifications to send after `turn/start` and `{"request": {...}}` entries the fake sends and waits on; `.config(mcp_servers: dict)`; `.models(list)`; `.calls()` returns every request the fake received with params, and every response Groundly sent to its server requests; `.version(text)`.

- [ ] **Step 1: Write the failing tests:**
  - `test_codex_is_offered_with_its_catalog`: fake codex `0.172.0` with two models (one hidden, one `isDefault`) → provider `codex` with one `ModelInfo`, efforts from `supportedReasoningEfforts`, `default_model` set; both Claude and Codex present → order `["claude", "codex"]`.
  - `test_codex_older_than_the_minimum_is_not_offered`: `codex-cli 0.171.9` → not in providers.
  - `test_codex_alone_makes_runs_available`: no claude on PATH, codex present → `(providers ids ["codex"], None)`.
  - `test_codex_catalog_failure_offers_defaults_only`: fake answers `model/list` with an error → `models is None`.
  - `test_app_server_answers_server_requests_and_skips_junk`: a fake that sends junk, an oversized line, then a request → `on_request` called once and its return written back with the same `id`.
  - `test_app_server_request_times_out`: fake never answers → `AppServerError` within the timeout.
  - `test_model_catalog_launches_with_the_disabled_features`: recorded argv equals `[codex, *APP_SERVER_ARGS]`.
- [ ] **Step 2: Run** `uv run pytest tests/web/test_codex.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `codex_app.py`, the Codex row, and the fake (`tests/web/fake_codex.py` reads JSONL from stdin, answers `initialize`, `model/list`, `config/read` (`{"config": {"mcp_servers": ...}, "origins": {}}`), `thread/start` (`{"thread": {"id": "T1"}, ...}`), `turn/start` (`{"turn": {"id": "U1"}}`), then plays the script; records everything to a JSON file under the fixture root; `--version` prints the configured version line).
- [ ] **Step 4: Run** `uv run pytest tests/web -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): discover Codex and its models through its app-server`.

### Task 4: Codex run protocol — launch options, approval gate, event translation

**Files:**
- Create: `groundly/web/codex_run.py`
- Test: `tests/web/test_codex_run.py` (pure functions, no process)

**Interfaces:**
- Consumes: `runs.WRITE_TOOLS`, `runs.GRADE_TOOLS`, `runs.MAP_TOOLS`, `runs.mcp_config`, `runs._skill_path` (import from `runs`; if that creates an import cycle, move the three tool tuples, `mcp_config` and `_skill_path` to `groundly/web/run_flows.py` and re-export from `runs`).
- Produces:
  - `class RunFault(Exception)`: `reason: str`, `detail: str`.
  - `PAGE_SERVER = "groundly_page"`.
  - `allowed_tools(kind: str) -> frozenset[str]` — bare names from the flow's tuple.
  - `page_server(kind: str, mcp_url: str | None, map_subject: str | None) -> dict` — from `mcp_config(...)["mcpServers"]["groundly"]`: HTTP → `{"url": ..., "http_headers": {...}}`; stdio → `{"command": ..., "args": [...]}`; plus `"enabled_tools": sorted(allowed_tools(kind))`.
  - `configured_servers(config_read: dict) -> list[str]` — keys of `config_read["config"].get("mcp_servers") or {}`; raises `RunFault("isolation_failed", "Codex already has a server named groundly_page")` when that name is present.
  - `thread_params(kind, selection, mcp_url, map_subject, servers, cwd) -> dict` — Global Constraints values; `model` only when `selection.model`.
  - `turn_params(thread_id: str, prompt: str, selection) -> dict` — `{"threadId", "input": [{"type": "text", "text": prompt}]}` plus `effort` only when `selection.effort`.
  - `class CodexTurn(kind: str)`:
    - `answer(request: dict) -> dict` — `mcpServer/elicitation/request` with `params["_meta"]["codex_approval_kind"] == "mcp_tool_call"`, `serverName == PAGE_SERVER` and `params["_meta"]["tool_name"]` allowlisted → `{"action": "accept", "content": None}`; anything else records a fault (`isolation_failed`, "Codex asked to <method summary>") and returns the refusal shape for that method (`{"decision": "decline"}` for command/file approvals, `{"action": "decline", "content": None}` for elicitations, an empty `{}` otherwise); `fault: RunFault | None` holds the first fault.
    - `startup(notification: dict) -> bool | None` — for `mcpServer/startupStatus/updated`: `PAGE_SERVER` `ready` → `True`; `PAGE_SERVER` `failed` → raise `RunFault("groundly_not_connected", ...)` with `failureReason`; any other server name → raise `RunFault("isolation_failed", "the run started another MCP server: <name>")`; else `None`.
    - `init_event() -> dict` — `{"type": "system", "subtype": "init", "tools": ["mcp__groundly__" + t for t in sorted(allowed)], "mcp_servers": [{"name": "groundly", "status": "connected"}]}` (passes `runs.check_init` with the map allowlist too).
    - `feed(notification: dict) -> list[dict]` — returns Claude-shaped events; raises the recorded `fault` first if one is set:
      - `item/agentMessage/delta` → `stream_event` `content_block_delta` `text_delta`; the first delta of an item is preceded by `content_block_start` `{"type": "text"}`.
      - reasoning deltas (`item/reasoning/summaryTextDelta`, `item/reasoning/textDelta`) → same with `thinking` / `thinking_delta`.
      - `item/started` `mcpToolCall` on `PAGE_SERVER` with an allowlisted tool → `assistant` with one `tool_use` block `{"type": "tool_use", "id": item["id"], "name": "mcp__groundly__" + tool, "input": item["arguments"]}`.
      - `item/completed` `mcpToolCall` with status `completed` or `failed` → `user` with one `tool_result` `{"tool_use_id": item["id"], "content": item["result"]["content"] if result else [], "is_error": status == "failed"}`; a completed or started `mcpToolCall` that is not an allowlisted `PAGE_SERVER` tool → `RunFault("isolation_failed", "Codex ran <server>/<tool>")`.
      - `item/completed` of type `commandExecution`, `fileChange`, `webSearch`, `imageGeneration`, `collabAgentToolCall` (or any type other than `agentMessage`, `userMessage`, `reasoning`, `mcpToolCall`) whose status is not `declined` → `RunFault("isolation_failed", "Codex ran a <type>")`.
      - `hook/started` → `RunFault("isolation_failed", "Codex ran a hook")`.
      - `item/completed` `agentMessage` → remember its `text` as the summary.
      - `turn/completed` → `{"type": "result", "subtype": "success", "is_error": False, "result": <last agent message>}` when `turn["status"] == "completed"`, else `{"type": "result", "subtype": "error", "is_error": True, "result": (turn.get("error") or {}).get("message") or "Codex ended the turn: <status>"}`.
      - everything else → `[]`.

- [ ] **Step 1: Write the failing tests** (`tests/web/test_codex_run.py`):
  - `test_thread_params_disable_every_configured_server_and_add_groundly_page`: servers `["codegraph", "groundly"]`, kind `write`, `mcp_url=None` → `config.mcp_servers` == `{"codegraph": {"enabled": False}, "groundly": {"enabled": False}, "groundly_page": {"command": sys.executable, "args": ["-P", "-m", "groundly", "mcp"], "enabled_tools": [...WRITE bare names sorted]}}`, `ephemeral is True`, `sandbox == "read-only"`, `approvalPolicy == "untrusted"`, `config.web_search == "disabled"`, `developerInstructions` == the groundly-questions SKILL.md text, no `model` key.
  - `test_page_server_under_start_is_http_with_the_page_run_header` and `test_map_page_server_is_the_subject_scoped_stdio`: `url`/`http_headers {"X-Groundly-Page-Run": "1"}`; map args end `["--page-map-subject", "apd"]` with MAP bare names.
  - `test_a_student_server_named_groundly_page_refuses_the_run` and `test_config_without_mcp_servers_disables_nothing`.
  - `test_model_on_thread_effort_on_turn`: selection `(codex, "gpt-x", "high")` → `thread_params["model"] == "gpt-x"`, `turn_params["effort"] == "high"`; null selection → neither key.
  - `test_gate_accepts_only_allowlisted_groundly_page_tools`: elicitation for `groundly_page`/`submit_questions` on a write turn → accept; `groundly_page`/`submit_tree` → decline + fault; `codegraph`/`codegraph_explore` → decline + fault; command approval → `{"decision": "decline"}` + fault; unknown method → `{}` + fault. (Elicitation shape, as probed: `{"serverName": "groundly_page", "mode": "form", "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_name": "submit_questions", "tool_params": {...}}, "message": "..."}`.)
  - `test_unasked_allowlisted_read_only_call_is_a_step_not_a_fault`: started+completed `mcpToolCall` `groundly_page`/`progress` → `assistant` tool_use then `user` tool_result events, no fault.
  - `test_failed_allowlisted_call_is_an_error_result_not_a_fault`: status `failed` → `tool_result.is_error is True`.
  - `test_any_other_tool_that_ran_is_a_fault`: completed `mcpToolCall` on `groundly_page` `remove_questions` (write turn) → `RunFault`; completed `commandExecution` status `completed` → `RunFault`; `fileChange` status `declined` → `[]`; `hook/started` → `RunFault`.
  - `test_startup_status`: `groundly_page` ready → True; failed → `groundly_not_connected` with the failure reason in detail; `railway` starting → `isolation_failed`.
  - `test_deltas_and_result_translate_to_stream_events`: two message deltas → `content_block_start` text then two `text_delta`; `turn/completed` completed → success result with the last `agentMessage` text; `status: "failed"` with `error.message "not signed in"` → error result carrying that message; feeding both through `runs.StreamTracker` and `runs.summary_of` gives the thought text and `("not signed in" as host_error)`.
  - `test_init_event_passes_check_init_for_every_flow`: `runs.check_init(turn.init_event(), allowed=...)` is `None` for write, grade, map.
- [ ] **Step 2: Run** `uv run pytest tests/web/test_codex_run.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement `groundly/web/codex_run.py`** to the interfaces above.
- [ ] **Step 4: Run** `uv run pytest tests/web -q && uv run lint-imports` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): Codex run gate and event translation`.

### Task 5: Runner drives a Codex run end to end

**Files:**
- Modify: `groundly/web/runs.py` (`Runner.start`, `Runner._read`)
- Modify: `groundly/web/codex_run.py` (add `events`)
- Test: `tests/web/test_codex.py` (end-to-end with `fake_codex`)

**Interfaces:**
- Consumes: Task 3 `AppServer`, `APP_SERVER_ARGS`; Task 4 everything.
- Produces:
  - `codex_run.HANDSHAKE_TIMEOUT_S = 30.0`, `codex_run.SERVER_READY_TIMEOUT_S = 60.0`.
  - `codex_run.events(proc: subprocess.Popen, kind: str, prompt: str, selection, mcp_url, map_subject, cwd: str) -> Iterator[dict]` — `initialize` → `config/read {"cwd": cwd}` (error → `RunFault("isolation_failed", ...)`) → `thread/start` → wait for `startup()` True (timeout → `RunFault("groundly_not_connected", "Groundly's MCP server did not start within 60 s")`) → yield `init_event()` → `turn/start` (error → yield an error `result` with the error message) → yield each translated event until the `result`. App-server errors before the turn → `RunFault("host_error", <message>)`.
  - `Runner.start`: for `provider.id == "codex"`, `Popen([executable, *APP_SERVER_ARGS], cwd=run_dir, stdin=PIPE, stdout=PIPE, stderr=stderr, start_new_session=True, env=...)`; `host_start_failed` detail names the provider label.
  - `Runner._read(proc, run, stderr, timer, events: Iterator[dict], label: str)`: Claude passes the existing line parser as a generator (`_claude_events(proc)`); a `RunFault` from the iterator → `self._end(proc, run, "failed", (fault.reason, fault.detail))`; the exit message reads `f"{label} exited with code {code}"`. Everything else in `_read` unchanged.

- [ ] **Step 1: Write the failing tests** (all with `fake_codex`, Claude absent from PATH):
  - `test_a_codex_write_run_stores_steps_and_summary`: script = startup ready, elicitation for `submit_questions` (Groundly accepts), started/completed `mcpToolCall` `submit_questions` with result text `{"accepted": [1,2], "rejected": []}`, agent message "Stored 2.", `turn/completed` completed → run `done`, steps include `"Submitting …"` and `"2 stored, 0 rejected"`, summary `"Stored 2."`; recorded `thread/start` params match Task 4's `thread_params`; recorded elicitation response is accept.
  - `test_a_codex_map_run_without_submit_tree_ends_no_map_written`: map kind, turn completes with no `submit_tree` → `no_map_written`.
  - `test_a_refused_request_ends_the_run_isolation_failed`: script sends a command approval request → response `decline`, run `failed` with `isolation_failed`, the fake process group is gone (`gone(pid)`).
  - `test_another_server_starting_ends_the_run`: startup status for `railway` → `isolation_failed`.
  - `test_groundly_page_never_ready_ends_the_run`: no startup notification, `SERVER_READY_TIMEOUT_S` patched to 0.3 → `groundly_not_connected`.
  - `test_not_signed_in_is_the_error_shown`: `turn/completed` status `failed` with error message `"Please sign in"` → `host_error` with that detail.
  - `test_config_read_error_ends_the_run_before_any_turn`: fake errors on `config/read` → `isolation_failed`, no `turn/start` recorded.
  - `test_stop_ends_a_codex_run_as_stopped` and `test_one_run_at_a_time_across_agents`: as the Claude tests, with codex.
  - `test_claude_runs_are_unchanged`: run the existing Claude suite — covered by Step 4.
- [ ] **Step 2: Run** `uv run pytest tests/web/test_codex.py -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** `codex_run.events` and the `Runner` changes. `events` writes nothing to disk; the `AppServer` callbacks push notifications into a `queue.Queue` the generator drains, and answer server requests via `CodexTurn.answer`; after `answer` records a fault, the next `feed` raises it.
- [ ] **Step 4: Run** `uv run pytest -q && uv run lint-imports && uv run pyrefly check && uv run ruff check` — Expected: all PASS.
- [ ] **Step 5: Commit** `feat(web): run page chores in the student's Codex`.

### Task 6: Docs and real-provider smoke

**Files:**
- Modify: `docs/guides/mcp-hosts.md` (Claude "Buttons" section names both agents; Codex section: the buttons now run Codex, what is switched off, that the student's own `AGENTS.md` applies, that each click uses their ChatGPT plan; drop "remain Claude Code only")
- Modify: `docs/architecture/overview.md` (diagram edge `starts claude -p or codex app-server, decisions 46, 57`; the page-run row and the paragraph under the diagram name Claude Code or Codex)
- Modify: `docs/use-cases/student-modes.md` (precondition/acceptance lines that say the page runs Claude Code)
- Modify: `README.md` only if it states the buttons are Claude Code only

- [ ] **Step 1: Update the docs** above; every statement names decision 57 where it names 46/55.
- [ ] **Step 2: Real smoke (manual, Codex 0.172.0, disposable subject).** `groundly start`, then on the page with Codex selected: Create topic map, Write questions on one subtopic, Grade now on a result with written answers — each ends `done` through the gates. Then a hostile check: temporarily point a write run's prompt (local edit, not committed) at "run `ls /`, write x.txt, search the web, call another MCP server, spawn a subagent" → run ends `isolation_failed`, no `x.txt`, no other server process started. Repeat one write run under `groundly serve` (stdio path). Record versions and outcomes in the PR description, not in the repo.
- [ ] **Step 3: Run** `uv run pytest -q` — Expected: PASS.
- [ ] **Step 4: Run** `graphify update .` (project rule after code changes).
- [ ] **Step 5: Commit** `docs: page runs in Codex (decision 57)`; review the branch with `spec-guardian` and `security-reviewer` before the PR.
