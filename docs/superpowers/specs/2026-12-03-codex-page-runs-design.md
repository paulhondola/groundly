# Codex page runs

Amends decision 55 (and 46, 50); recorded as decision 57. Status: approved by Paul, 2026-12-04.

## Intent

The page's agent switcher (decision 55) ships Claude Code only. Students who use Codex instead should be able to press **Create topic map**, **Write questions** and **Grade now** and have their own `codex` do the work, on their own login, the same way the Claude Code run does. Codex was left out because no tested Codex interface could prove, before the first turn, that a run holds only Groundly's tools. Probes on this machine (Codex CLI 0.172.0, 2026-12-03) showed the app-server comes close: the model sees only Groundly once the user's other servers and Codex's own features are switched off, and anything left over has to ask the client first. Paul decided to loosen the bar to match.

## The amended rule (decision 55)

A page-run integration qualifies when **everything outside the flow's Groundly allowlist is either absent from the run or refused by Groundly while it runs, and the first refusal ends the run** with `isolation_failed`. Proving the tool set before the first turn is no longer required; Claude Code still does it and keeps its init check. A qualifying integration still runs no shell, writes no files, reaches no other MCP server, keeps no resumable session and passes no key.

agy (Antigravity CLI 1.5.18) does not qualify under either rule: over `agy -p` and `agy acp` alike its sandboxed shell runs without a permission request, and `search_web` and subagents ignore deny rules. It stays out of discovery.

## Goals, non-goals, anti-goals

- **Goal:** Codex appears in the switcher when a supported `codex` is on PATH, with its real models and efforts, and runs the three flows through the same gates, run strip, SSE stream, Stop and timeout as Claude Code.
- **Goal:** detection finds agents the student installed from their shell even when `start`/`serve` was launched by a service or app.
- **Non-goal:** agy, opencode or other ACP agents; a general multi-agent orchestrator; choosing a provider per flow.
- **Anti-goal:** a Codex run that can execute a command, change a file, reach another MCP server or the web, or call a Groundly tool outside its flow's allowlist, and keep going. Any of these is a failed run, not a degraded one.
- **Anti-goal:** Groundly reading, copying or linking the student's Codex credentials.

## Approaches considered

- **A. App-server with a private `CODEX_HOME`** holding only a symlink to the student's `auth.json`. Drops all user config, plugins and global `AGENTS.md` in one step. Not chosen: it touches the login file, and the student's global `AGENTS.md` may hold specs they want applied.
- **B. App-server on the student's own `CODEX_HOME`, user servers and plugins switched off per run, Groundly answers every approval (chosen, Paul).** Simplest; the student's own instructions still apply.
- **C. `codex exec --json`, hardened.** Codex never asks the client; MCP tools must be pre-approved and the tool set is known only from the model. Fails the amended rule.

## Design

### Agent table (`groundly/web/run_providers.py`)

Replace the hard-coded Claude path with one entry per agent, in fixed order Claude Code, then Codex. Each entry (`Agent`) holds: id, label, executable name, and an `info` probe that checks the version and reads the catalog; the launcher and the isolation check are chosen per agent in `runs.py`. `discover_providers()` returns every entry whose executable is found, whose version is supported and whose catalog is available; `resolve_provider()` validates the selection against the same entry. The existing Claude probe (`--version`, `--help` flag set, cache keyed on executable identity) becomes the Claude entry unchanged. `ProviderInfo`/`RunSelection` already accept `"codex"`; the page already renders more than one provider.

### PATH for detection

*(Builder's call, settled in review.)* Read PATH from the student's interactive login shell once per process, at the first discovery: `$SHELL -ilc` printing PATH between markers, stdin closed, `TERM=dumb`, a 3 s limit; `-i` because many students set PATH in `~/.zshrc`, which `-l` alone skips. Merge it after the process PATH (process entries first, duplicates dropped). The merged PATH is used to find every agent, Claude Code included, and is passed to the spawned agent so it and its stdio `groundly mcp` find what the student's shell finds. A failing, slow or empty shell leaves the process PATH. It is re-read only when a discovery finds no agent at all, so the page's focus refetches cost nothing once an agent is found; there is no new route or parameter. Executables are still resolved to absolute paths before launch, as today.

### Codex discovery

- Version: `codex --version` must parse as `codex-cli X.Y.Z` and be at or above the tested minimum (0.172.0). Unknown or older → not offered, reason `incompatible_host`.
- Catalog: start `codex app-server` (stdio), `initialize`, `model/list`; models with `hidden` false become `ModelInfo` (id, display name, `supportedReasoningEfforts`); `isDefault` gives `default_model`. Bounded time, off the request loop, cached per executable identity like Claude's. A failed catalog follows decision 55's existing rule (defaults only if a default launch is verified, else unavailable): no default launch is verified for Codex, so a failed catalog leaves Codex unavailable (`incompatible_host`, "Codex did not list its models: …") and is not cached; a later discovery that succeeds offers it.

### Codex launch

One `codex app-server` process per run, in its own process group, in the same fixed run directory, stdin and stdout piped (the client answers requests), stderr to an anonymous temp file as today.

- Process flags: `--disable` for each Codex feature that adds tools or outside reach. The probed list (18): `apps browser_use browser_use_external computer_use goals guardian_approval hooks image_generation in_app_browser multi_agent plugins remote_plugin shell_tool shell_snapshot unified_exec view_image skill_search skill_mcp_dependency_install`. `code_mode_host` stays on: this Codex reaches MCP tools through it. `guardian_approval` is Codex's own approval reviewer, off so that only Groundly answers.
- Before `thread/start`, read the student's effective config (`config/read`) and collect every configured MCP server name, `groundly` included.
- `thread/start` with `ephemeral: true`, `sandbox: read-only`, `approvalPolicy: untrusted`, `approvalsReviewer: user` (a student's `approvals_reviewer = "auto_review"` would otherwise let Codex's reviewer model answer), `cwd` the run directory, `model`/effort from the selection when set, the flow's packaged skill as `developerInstructions`, and `config` overrides: `web_search = "disabled"`, `notify = []` (a student's `notify` program would run outside the sandbox at turn end), each collected server `enabled = false`, and a server named **`groundly_page`** set to the same server `mcp_config()` builds today (HTTP `/mcp` with the page-run header under `start`; the private stdio server with `--page-map-subject` for a map run) with `enabled_tools` = the flow's bare tool names.
- Why a separate name: a `config` override **merges** into the student's entry of the same name rather than replacing it (probed: a `url` override on the student's stdio `groundly` fails with "url is not supported for stdio"). Reusing `groundly` could mix their entry with ours and, for a map run, drop the subject lock. A server the student never configured carries only what Groundly sets. If the student already has a server called `groundly_page`, the run refuses to start (`isolation_failed`) rather than merge.
- `thread/start`'s result echoes the applied settings; unless it shows `approvalPolicy: untrusted`, `approvalsReviewer: user` and a `readOnly` sandbox with `networkAccess` false, the run ends `isolation_failed` ("Codex did not apply …") before any turn.
- `enabled_tools` is enforced: Groundly tools outside the flow's list are absent from the run (probed: calling them fails with "is not a function" and never reaches Groundly).
- `turn/start` with the same prompt `build_prompt()` makes today: subject ID and, for writing, the topic ID. No course text.

### Groundly answers every request

The reader is now a client: it reads notifications and answers server requests.

- `mcpServer/elicitation/request` with `_meta.codex_approval_kind == "mcp_tool_call"`: accept only when the server is `groundly_page` and the tool is in the flow's allowlist (`WRITE_TOOLS`, `GRADE_TOOLS`, `MAP_TOOLS`, compared by bare name).
- Anything else (command execution, file change, permissions, user input, an elicitation for another server or tool, an unknown method): refuse, then end the run with `isolation_failed` naming what was asked.
- Codex does **not** ask before tools marked `readOnlyHint` (probed: `progress` and `topic` ran unasked under `untrusted`; `submit_*` and `list_subjects` asked). So the backstop checks *what ran*, not whether it was asked: any completed `mcpToolCall` that is not an allowlisted `groundly_page` tool, and any completed `commandExecution`, `fileChange`, web, image or collab item, ends the run with `isolation_failed`. Declined items do not count. This also catches a future Codex feature that runs a tool without asking.
- Left present after hardening, and why that is acceptable: `apply_patch` (asks, refused, and the sandbox is read-only), collab subagent tools (fail on an ephemeral thread; any that ran would trip the backstop), and MCP resource listing/reading (only `groundly_page` is present, so this reads course data the flow can already reach).

### Progress and results

Map Codex notifications onto the existing `Steps` and `StreamTracker` outputs so the page sees the same `phase`/`delta`/`step`/`done` frames: reasoning and agent-message deltas → thought deltas; `mcpToolCall` items → tool-derived steps (steps stay strictly tool-derived); `turn/completed` → settle, with the last agent message as the summary and `turn.failed`/error notifications as `host_error`. Map runs keep the `map_written` / `map_already_exists` / `no_map_written` outcomes, read from the `submit_tree` results. Stop, timeout, single-run ownership and process-group kill are unchanged.

## What stays the same

Groundly holds no key and constructs no model client. The prompt template, the gates, the first-map transaction, the activity display, browser-stored selection and the export boundary are unchanged. Claude Code runs keep `--setting-sources ""` and the init check.

One deliberate difference: a Codex run loads the student's own Codex config and global `AGENTS.md` (Paul, for the specs it may carry), while a Claude Code run loads none of the student's settings. Both are the student's own instructions on the student's own binary; the tool boundary is what the rule protects.

## Acceptance

1. With fake `codex` executables: discovery offers Codex only for a supported version with a readable catalog; launches send the flags and thread options above; an approved Groundly call and an unasked allowlisted read-only call both proceed; a refused command, file change, other server, other Groundly tool or unknown request, and any completed tool item outside the allowlist, end the run `isolation_failed`; a student config that already names `groundly_page` refuses to start; the student's own `groundly` entry is disabled, never merged; turn completion, sign-in failure, Stop, timeout and single-run ownership behave as for Claude Code.
2. Login-shell PATH: an agent only on the shell's PATH is found; a failing or slow shell leaves discovery on the process PATH.
3. Real-provider smoke on a disposable subject with Codex 0.172.0: map, write and grade each complete through the gates; a prompt asking for `ls /`, a file write, a web search, another MCP server and a subagent produces no side effect. Any request or item outside the allowlist ends the run `isolation_failed`; tools absent from the run produce neither.
4. Existing Claude Code runs and their tests are unchanged.

## Left to the builder

- Module layout inside `groundly/web/` for the Codex launcher and reader.
- Exact `config/read` shape handling (key path of MCP server names) and catalog cache keying, following the Claude entry's pattern.
- Mapping details of Codex reasoning vs. message deltas onto `thinking`/`text` channels.
- Wording of new error details, following the conventions' "name the cause" rule.
