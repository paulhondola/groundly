# `codex-runs` — Map, write questions and grade with Codex Implementation Plan

> **For agentic workers:** run this plan with `/servo-deliver`. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A student with Codex picks it for mapping, writing questions and grading, on macOS and Linux, held by the same sandbox, token and gates as Claude.

**Architecture:** What the bridge's session code knows about Claude moves into one value on the profile, a `Talk`, and Codex gets a second one. The sandbox learns to make links in the run's folder, so a run gets a private Codex home that holds two links: the student's sign-in file and a settings file Groundly ships. Before each run and reading, the bridge starts Codex's own server outside the sandbox on that same pair of links, so that Codex renews its sign-in itself. The run then opens the file read-only, with a dead renewal address.

**Tech Stack:** Python ≥3.11 and <3.15, uv, `agent-client-protocol==1.2.0rc1` (ACP v2), FastAPI, Pydantic, Seatbelt, bubblewrap, SvelteKit, pytest, Playwright for Python. `@agentclientprotocol/codex-acp` 2.18.0 with `@openai/codex` 0.180.0, installed by the student. No new Python or page dependency.

**Spec:** [Agents design](../specs/2026-12-27-v2-agents-design.md), "Codex", Must items 31 to 43 · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** codex-runs, #116

**Rule files changed:** `.claude/rules/architecture.md`, `.github/workflows/ci.yml`

**Shared code:** `.github/workflows/ci.yml` job `macos` and `tooling/ci_jobs.py` `JOBS` with `mineru-engine`; `.claude/rules/architecture.md` with `bundles-on-page`, in other bullets; `tooling/real_run.py` with `replace-safety`, whose plan changes `Core.prepare` there and calls `run(core, flow, False)`. Task 10 keeps `run` callable with those three arguments

**Lands after:** none

**Approved runs:** Task 10: map, write and grade with the real Codex on macOS, at most 2 runs each · Task 10: map with the real Codex on Linux, at most 2 runs. All use the free plan's 30-day allowance and can't spend money. No other task sends a prompt to a real account. · Task 10, step 2: one real renewal of this Mac's Codex sign-in, without a prompt and outside the allowance. Its risk: if it is cut off, or the provider refuses it, this Mac's Codex may be signed out, and Paul then has to run `codex login` again.

**Removed guards and accepted limits:**

- `services/bridge/src/groundly_bridge/profiles.py` `_usable`, Task 4: a Node.js named `node-<version>` outside `/usr` is no longer refused on Linux. The run's folder gets a link named `node` to it, and also to one inside `/usr` that is found only through a link outside `/usr`. The checks for an ELF file, for version 22 or later and for `/nix` and Homebrew stay. The case `("node-22", "")` of `test_these_nodes_are_refused` moves to the accepted ones. It is the one Claude test whose expectation changes, and item 41 asks for it. One more changes its setup alone: the Fedora scene of `test_these_nodes_are_accepted` has its `node` link outside the folder that stands for `/usr`, and it moves inside, as on a real Fedora. What the scene expects stays.
- `.claude/rules/architecture.md`, Task 9: the bridge may start one more program outside the sandbox, on macOS too: Codex's own server, without a prompt, course text or a Groundly token.
- A renewal is ended after 20 seconds, as item 38 says. One that is cut off just after the provider answered can lose the new sign-in, and the student then signs in again. With a local stand-in a renewal took under 0.7 s.
- `groundly stop` ends a renewal sooner, after about 4 seconds (`_STOP_SECONDS` in `services/bridge/src/groundly_bridge/app.py`), with the same risk.
- `services/bridge/src/groundly_bridge/signin.py` `Checks`, Task 5: a check of Claude and one of Codex can now run at the same time. Until now only one check ran at a time. A slow Claude check, up to 90 s, must not use up Codex's 20 s, and the two share no file.
- The student's own Codex can renew at the same moment as the bridge's. Codex's locks cover only the saving of the file, not the request, so both can send the same renewal token (see "What was measured"). If the provider refuses the second use, the student may have to sign in again. Groundly can't prevent it without reading the file.
- An install that changes in the short moment between the second version check and the start of the agent, or while it runs, isn't noticed. The sandbox, the token and the gates hold for it all the same.
- Codex doesn't report its JavaScript runner, its clock or its messages to the user, so the bridge can't see them. In a run with a stand-in model the runner had no `fetch`, `require`, `import`, `process`, `Deno` or `WebSocket`. The tools it calls are reported.
- Codex sends a second request per run, on a smaller model, to title the session. It holds Groundly's fixed prompt and no course text.
- A request the provider refuses as malformed (400) can't be told from an outage: both arrive in the category `service`. Both get the outage sentence.
- With the provider out of reach on macOS, a run doesn't fail quickly: a probe had not ended after 50 s. The student can stop it. On Linux the launch itself fails and names the host.
- If the model lists or reads MCP resources by itself, the run ends as a violation: Codex reports that as server `codex` or as a tool that isn't on the list. Task 10 says what to do if a real run does it.
- On Linux, an account whose workspace the provider routes to an origin other than `chatgpt.com` can't reach it, and its run fails with the outage sentence. The free account isn't expected to be one; Task 10 looks at the hosts.
- Each CI run of `macos` and of the four `linux-sandbox` runners downloads the adapter, 389 MB installed.

**Paul's part:** item 54, *Access*: a Linux computer where Codex is signed in, for one real run, two at most. Due before the merge. If no Linux run has succeeded within the budget when everything else is ready, Codex ships unavailable on Linux (Task 10, step 6). The macOS runs also need the signed-in Codex account of this Mac, under the budget above, and step 2 of Task 10 renews its sign-in once.

## Global Constraints

- Work from the repository root on `feat/codex-runs`. "Item N" is a Must item of the spec. Read `AGENTS.md`, its three rule files and the spec's sections "Codex", "Interfaces" and "Risks accepted" first.
- Build only items 31 to 43. Not in this card: a sign-in that isn't kept in a file (item 49), Codex's limit (`usage-limit`), live text, the other items of #89.
- Edit neither the Agents spec nor the architecture spec. If a decision has to change, stop and report it.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a server or process you didn't start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Never open, print or copy `~/.codex/auth.json`. Groundly's code never opens a sign-in file either: it only checks that it exists and links to it. Tests use invented sign-ins.
- Only Task 10 may use a real sign-in. In every other test and check each address of Codex's points at the stand-in: `chatgpt_base_url`, `openai_base_url` and `CODEX_REFRESH_TOKEN_URL_OVERRIDE`. With `chatgpt_base_url` alone, Codex fetches its model list from the real provider.
- Don't change this Mac's global `codex-acp` (2.13.0). Its `npm` is a wrapper that rewrites global links even with `--prefix`. Install into a new temporary folder with the npm beside the real Node.js, in the student's layout:
  ```sh
  NODE_BIN="$(node -p 'require("path").dirname(process.execPath)')"; mkdir -p "$DIR/lib"
  PATH="$NODE_BIN:$PATH" npm_config_prefix="$DIR" "$NODE_BIN/npm" install -g --before 2026-12-31 @agentclientprotocol/codex-acp@2.18.0
  ```
  Then put `$DIR/bin` first on `PATH`.
- What an agent writes is data. Its text, an error's message included, may be compared but never reaches a cause, an event, a log or a span.
- A control is tested by its effect where it is received: what the provider's stand-in, Core's stand-in or the disk got, never what was meant to be sent.
- A sentence this plan gives is used word for word.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that aren't used yet: change the body first, add the import last.
- Each task ends green on its own run step and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- Tests marked `slow` are excluded by default: run them with `-m slow`. Those for the other system are skipped here and run in CI.
- Tick "watch it fail" only after you saw the new test fail for the stated reason. Commit messages carry no `Co-Authored-By` line.

## What was measured for this plan

On this Mac on 31 December, with codex-acp 2.18.0, Codex 0.180.0, an invented sign-in and a local stand-in for the provider. No prompt went to a real account.

- **The whole chain works under the real Seatbelt profile**, with `auth.json` and `config.toml` as links to files opened read-only. A tool call finished, the sign-in file stayed as it was, and nothing reached the sign-in address, also with an expired sign-in.
- **The pinned Python SDK passes all of it on.** With it as the client, every update of a run with calls, a permission, a file edit, a 401 and a usage limit reached `session_update`, with `rawInput`, `_meta` and `error` whole.
- **`openai_base_url` decides where model requests go,** also when `accounts/check` names another origin.
- **A settings file reaches every thread.** `CODEX_CONFIG` misses the title thread.
- **Tools aren't in the request's `tools`**, which is empty. They are in the `input` item of type `additional_tools`, and the runner lists its own in `ALL_TOOLS`. A test that reads `tools` passes without checking anything.
- **What stays with the settings of Task 4:** namespace `functions` with `exec`, `wait`, `request_user_input_async` and `send_message_to_user_async`; in the runner `apply_patch`, `clock__curr_time`, `list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`, `message_user__request_user_input` and Groundly's tools.
- **Codex's locks don't cover the renewal request.** Two servers, one in the student's folder and one in a private folder that links to its `auth.json`, both sent the same renewal token when the stand-in's answer took 2 s: with both started together, with the second 0.7 s later, and with `refreshToken: true` in both. With `auth.json.lock` beside the real file held by another program, or `auth.lock` in the private folder, the request still went out, and only the saving waited. The spec's "under its own lock" is true of the saving alone.
- **A forced renewal through the links** replaced the student's file, which stayed a regular file with mode 0600, and the link still led to it.

**Recorded messages** (the `update`, or the request's `params`, shortened). The fake agent copies these shapes.

| What | Message |
| --- | --- |
| A Groundly call | `{"sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "execute", "title": "groundly: search", "status": "in_progress", "rawInput": {"server": "groundly", "tool": "search", "arguments": {…}}, "_meta": {"is_mcp_tool_call": true}}`, then `{"toolCallId": "c1", "status": "completed", "rawOutput": {…}}` |
| Permission for a tool that writes | `{"title": "Run MCP tool?", "subject": {"type": "tool_call", "toolCall": {"toolCallId": "c1", "kind": "execute"}}, "options": [allow_once, allow_session, allow_always, cancel], "_meta": {"is_mcp_tool_approval": true}}`; the kinds are `allow_once`, `allow_always`, `allow_always`, `reject_once`. A tool marked read-only doesn't ask |
| A file edit | `{"toolCallId": "e1", "kind": "edit", "title": "Editing files", "status": "in_progress", "locations": [{"path": …}]}` without `rawInput`, then a permission request with `"toolCall": {"toolCallId": "e1", "title": "Edit files", "kind": "edit", "locations": […]}` |
| Listing resources | as a Groundly call, with `rawInput.server` `codex` and `rawInput.tool` `list_mcp_resources` |
| Reading a resource | the same with server `groundly` and tool `read_mcp_resource` |
| The relay didn't start | `{"toolCallId": "mcp_startup.groundly.<uuid>", "kind": "other", "title": "mcp__groundly__startup", "status": "failed", "content": […]}` |
| A question to the student | an `agent_message_chunk` with the question; the turn goes on |
| Sleep, with `sleep_tool` on | `{"toolCallId": "c1", "kind": "other", "title": "Sleep 100ms", "rawInput": {"durationMs": 100}}`: a call that is never named, so the settings switch it off |
| A shell command, with `shell_tool` on, that doesn't ask | `{"toolCallId": "s1", "name": "exec_command", "kind": "execute", "title": "echo hi", "status": "in_progress", "rawInput": {"command": "/bin/zsh -lc 'echo hi'", "cwd": …}, "content": [{"type": "terminal", "terminalId": …}]}`, then `{"toolCallId": "s1", "status": "completed"}` |
| A shell command that asks to leave Codex's own sandbox | the same without `name`, then a permission request `{"title": "Run command?", "description": …, "subject": {"type": "tool_call", "toolCall": {"toolCallId": "s1", "title": "echo hi > x", "kind": "execute", "rawInput": {"command": …, "cwd": …}}}, "options": [allow_once, accept_execpolicy_amendment, cancel]}`; the kinds are `allow_once`, `allow_always`, `reject_once`. After a cancel: `status` `failed`, and idle with `stopReason` `cancelled` |

**Recorded failures.** Each is a `state_update` with `state: "idle"`, `stopReason: "error"`, an `error`, and in `_meta.jetbrains.air.sessionFailure.category` a category. The category comes only if the client announced `{"_meta": {"jetbrains": {"air": {"version": 1, "capabilities": ["sessionFailure"]}}}}` as its capabilities.

| Provider's answer | `error.code` | Category | Message |
| --- | --- | --- | --- |
| 401, renewal address dead | -32603 | `service` | `error sending request for url (<the dead address>)`, its path included |
| 429 `usage_limit_reached` | -32003 | `limit` | the provider's |
| 429 otherwise | -32603 | `limit` | the provider's |
| 500, 400 | -32603 | `service` | the provider's |
| 503 | -32603 | `connection` | the provider's |

**Codex's server outside the sandbox** (`codex app-server`, one JSON message per line). `account/read` with `refreshToken: false` renews an expired sign-in once, through the link, and sends nothing for a valid one; `true` renews always.

| Sign-in | `account/read` | `getAuthStatus` |
| --- | --- | --- |
| Valid, or renewed | `result.account.type` `chatgpt` | `authMethod` `chatgpt` |
| No file, or a broken one | `result.account` null | `authMethod` null |
| Renewal refused | `result.account` null | `authMethod` `chatgpt` |
| API key | `result.account.type` `apiKey` | `authMethod` `apikey` |
| Provider out of reach | an `error` | `authMethod` `chatgpt` |

`account/read` asks the provider for `GET /backend-api/wham/accounts/check`. The stand-in's answer that works is `{"accounts": {"acc": {"account": {"account_id": "acc", "plan_type": "free", "structure": "personal", "is_deactivated": false, "account_routing_override": "us", "workspace_backend_origin": "https://127.0.0.1:9"}}}, "account_ordering": ["acc"]}`. The origin has to be https, and must never be the real one.

## Decisions

- **`Talk`'s default is Claude's**, so every existing `Profile(...)` of the tests keeps its meaning (item 31). Codex's profile names its own, and a test checks that.
- **Both versions are checked.** codex-acp 2.18.0 asks for `@openai/codex ^0.180.0`, so the same adapter can carry a newer Codex. `--before 2026-12-31` in the install command makes npm take the tested pair.
- **Codex has to lie inside the adapter's own package**, as `npm install -g` puts it. Any other layout is "unavailable" with the install command.
- **The settings are a file in `groundly_bridge`,** linked as the run's `config.toml`. Nothing is written per run.
- **A sign-in with an API key is refused** with a sentence. A run uses the student's plan, as Claude's on Linux, and never an account billed by use.
- **An error from `account/read` stops the run** as "could not be checked". The run could not renew and would fail later with a worse sentence.
- **One check at a time per kind of sign-in.** A slow Claude check, up to 90 s, must not use up Codex's 20 s.
- **The versions are checked twice:** when the profile is resolved, and again after the renewal, just before the launch. The renewal can take 20 s, and an update may finish in that time.
- **CI needs no step for Node.js.** By the published image lists the four `linux-sandbox` runners have Node.js 24.24.0 (both 26.04), 22.23.5 (24.04) and 22.24.0 (24.04 on arm64). An image that fell below 22 would fail the real-Codex tests, not skip them.
- **The real Codex runs in tests only where `GROUNDLY_REAL_CODEX=1`.** CI's `macos` and `linux-sandbox` jobs set it. Without it those tests are skipped; with it, an adapter that is missing or untested fails them. So item 34 is checked for the accepted version, and nobody needs Codex to run the tests. `conventions.md` says that no test needs a real agent or a network; item 34 asks for this one check, it is opt-in, and once the adapter is installed it uses no network and no account.
- **On macOS those tests add one rule to the real profile:** the stand-in's port on loopback. Everything else is the shipped profile, and the closed loopback has its own tests in `tests/sandbox/test_seatbelt.py`.
- **`chatgpt.com` is the one Linux host** until Task 10 confirms it. All paths seen lie under `chatgpt_base_url` and `openai_base_url`, which are both on that host by default.

## File map

`B/` is `services/bridge/src/groundly_bridge/`, `X/` is `services/sandbox/src/groundly_sandbox/`.

| Path | Holds |
| --- | --- |
| `B/profiles.py` | `Failure`, `Talk`, `CLAUDE_TALK`; the shared install check and node lookup; `CodexSignIn`, `AnySignIn`, `Launch.links`, `Launch.recheck` |
| `B/codex.py` (new) | Codex's talk, profile, sentences and `renew` |
| `B/codex.toml` (new) | The settings of every run, reading and renewal |
| `B/session.py`, `B/options.py` | Speak through the profile's `Talk` |
| `B/signin.py` | `Checks` for both kinds of sign-in |
| `apps/ui/src/lib/runs/AgentPicker.svelte` | Says that Codex's limit can't be read |
| `B/app.py` | Lists Codex |
| `packages/contracts/src/groundly_contracts/sandbox.py`, `X/policy.py`, `X/app.py`, `X/bubblewrap.py` | The links |
| `tests/fake_agent.py`, `tests/bridge/harness.py`, `tests/runs.py` | The Codex form |
| `tests/bridge/codex_provider.py` (new) | The provider's and sign-in server's stand-in |
| `tests/bridge/test_codex.py`, `tests/bridge/test_codex_signin.py`, `tests/bridge/test_real_codex.py`, `tests/sandbox/test_links.py` (all new) | This card's tests |
| `apps/ui/src/lib/jobs/queries.ts` | Codex's name |
| `tooling/real_run.py` | The real runs, with either agent and on macOS |

## Where each item is proven

| Item | Task | Item | Task | Item | Task |
| --- | --- | --- | --- | --- | --- |
| 31 | 1 | 36 | 8 | 41 | 2, 4, 7 |
| 32 | 3, 8 | 37 | 5, 6 | 42 | 10 |
| 33 | 3 | 38 | 5 | 43 | 9 |
| 34 | 4, 5, 6, 7 | 39 | 3, 4, 5 | 54 (Paul) | 10 |
| 35 | 2, 4, 6 | 40 | 3, 6 | | |

---

### Task 1: The session code stops naming Claude

**Files:**
- Modify: `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/session.py`, `services/bridge/src/groundly_bridge/options.py`, `services/bridge/src/groundly_bridge/signin.py`
- Test: `tests/bridge/test_session.py`

**Interfaces, produced in `profiles.py`:**
- `Failure`, a frozen dataclass: `code: object`, `data: object = None`, `message: str = ""`, `meta: object = None`.
- `Talk`, a frozen dataclass, how the bridge speaks with one agent:
  - `adapter: str`, named in "update <adapter>"
  - `mode: str`, the mode a run must stay in
  - `tools: frozenset[str]`, the names a log may hold
  - `call_name: Callable[[Any], str | None]`, takes a tool call update or a permission's call
  - `cause: Callable[[Failure, bool], str | None]`, the sentence for a failure it knows; the flag says that a sign-in check came first
  - `capabilities: dict[str, object] | None = None`, sent with `initialize`
  - `startup: str | None = None`, the title of the report that Groundly's tools didn't start
- `CLAUDE_TALK: Talk`, and `Profile.talk: Talk = CLAUDE_TALK` as the last field.

**Behavior:**
- Claude's behavior and sentences don't change. `_PREFIX` stays in `session.py`: it is Groundly's own server name.
- To `profiles.py` move `SIGNED_OUT`, `_REFUSED_SIGN_IN`, `_BILLING`, `_UNAVAILABLE`, `_ERROR_KINDS`, `_AUTH_REQUIRED` and the body of `_known`. `signin.py` imports `SIGNED_OUT` from there, so `from groundly_bridge.signin import SIGNED_OUT` keeps working.
- `CLAUDE_TALK` has adapter `claude-agent-acp`, mode `default`, `CLAUDE_TOOLS`, the call's `name`, and no capabilities or startup title.
- `Run` and `Reading` take everything from `self.profile.talk`: `_settle`, the `config_option_update` branch, `_name`, `_violate`, the idle error, `_set` and `cause_of`, which gains a `talk` argument in place of what it imported. The idle error passes the update's `_meta` as `Failure.meta`, a `RequestError` its code, data and message. Both `initialize` calls pass `capabilities` only when the talk has some.
- `_name` keeps the last name that isn't None.
- `Failure.message` is compared inside a talk only. It is in no event, log or span.

**Steps:**

- [x] **Step 1: Write the failing tests** in `tests/bridge/test_session.py`:
  - `test_the_session_code_names_no_agent`: the source of `session.py` and `options.py`, lowercased, contains none of `claude`, `codex`, `anthropic`, `openai`, `errorkind`, and no string `"default"` in `session.py`. (`options.py` keeps its `"default"`: that is an entry of a list, not a mode.)
  - `test_a_profile_decides_how_its_agent_is_spoken_to`: a `Fake` whose profile is replaced with `dataclasses.replace(profile, talk=...)`, with mode `auto`, a `call_name` that gives `mcp__groundly__search` for every call, and a `cause` that answers `known` for code -5. The fake saw `["mode", "auto"]`, a step `{"tool_update": "Bash"}` doesn't end the run, and a `prompt_error` of code -5 ends it with `known`.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/bridge/test_session.py -q -k "names_no_agent or spoken_to"`. The first finds `claude`, the second has no `talk`.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge -q`. All pass, and `git diff --stat tests/` shows only the added tests in `test_session.py`.
- [x] **Step 5: Commit:** `refactor(bridge): keep what is Claude's in its profile`.

### Task 2: The sandbox makes links in the run's folder

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/sandbox.py`, `services/sandbox/src/groundly_sandbox/policy.py`, `services/sandbox/src/groundly_sandbox/app.py`, `services/sandbox/src/groundly_sandbox/bubblewrap.py`, `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/session.py`
- Create: `tests/sandbox/test_links.py`
- Test: `tests/sandbox/test_policy.py`, `tests/sandbox/test_bubblewrap.py`

**Interfaces:**
- `LaunchRequest.links: dict[str, str] = Field(default={}, description="Links to make in the run's folder: a name in it, and the opened path it leads to.")`
- `Launch.links: dict[str, str]`, an empty dict by default, after `sign_in`. `launch_agent` sends it.

**Behavior:**
- `policy.check` refuses, with `Refused`:
  - a name that isn't a plain path inside the folder: empty, absolute, unequal to its own `os.path.normpath`, `.`, with a part `..`, or with a NUL → `<name>: a link's name must lie in the run's folder`
  - the name `mcp.sock` in any case (`casefold`), or one below it → `<name>: this name belongs to the run`
  - a name equal to or below another link's name → `<name>: a link may not lie behind another link`. Making `a/b` after the link `a` would write into the student's folder.
  - a target that isn't absolute → `<target>: a path must be absolute`
  - a target whose real path isn't within the real path of one of `read` → `<target>: a link may only lead to what the launch opens`. A path in `write` doesn't count. The target goes through `note` first, like every path.
- A target that doesn't exist is fine, as for `read`.
- **Without bubblewrap,** which is macOS and, on either system, a test's own `confine`: after `command` has returned and before the process starts, `launch` makes each parent folder inside the run's folder and the link, with the target as it was given. `command` itself still changes nothing. The disk usually ignores case, so `A` and `a/b` pass `check` although `a/b` lies behind `A`. So before it makes a parent or a link, `launch` refuses the name with `<name>: a link may not lie behind another link` unless `os.path.realpath` of the link's parent folder, which need not exist yet, is the run's folder or lies in it. A name already taken on the disk is refused with the same sentence.
- **With bubblewrap:** `mounts` adds `--symlink <target> <folder>/work/<name>` for each link, after all opened paths and before `--remount-ro /`. bubblewrap makes the parents.
- The run's end removes the links and never what they lead to.
- The launch's span gets no new attribute: a name and a target are paths.

**Steps:**

- [x] **Step 1: Write the failing tests.**
  - `tests/sandbox/test_policy.py`: `test_a_link_outside_the_rules_is_refused`, one parameter per refusal above with its message, among them `../x`, `/x`, `a/../b`, `a//b`, `mcp.sock`, `mcp.sock/x`, `MCP.SOCK`, `Mcp.sock/x`, the pair `a` and `a/b`, a target opened only by `write`, a target beside an opened folder that shares its prefix (`/x/opened-2`), and a target inside an opened folder that is itself a link to somewhere else. `test_a_link_to_an_opened_path_passes`: the opened file itself and a file in an opened folder.
  - `tests/sandbox/test_links.py`, `slow`, macOS only, with `launch`, `finish` and `sandbox` of `test_seatbelt.py` and a stand-in home: `test_a_link_is_read_and_not_written`: `{"codex/auth.json": <file in the closed home>}` with that file in `read`. The command reads the text through the link; `echo x > codex/auth.json` fails; the file has its old text; a new file beside the target can't be made. `test_the_end_of_a_run_keeps_what_a_link_leads_to`: after the delete the run's folder is gone and the target, a folder with a file, is whole. `test_a_refused_link_starts_nothing`: 422 with the message, no process, and no `groundly-run-` folder left. `test_a_link_behind_another_in_a_different_case_is_refused`: the links `A`, to an opened folder of the student's, and each of `a/b` and `a/b/c`, in both orders: 422 with the message, no process, no run folder left, and the student's folder holds exactly what it held.
  - `tests/sandbox/test_bubblewrap.py`: the same three on Linux, as `test_a_link_is_read_and_not_written`, `test_the_end_of_a_run_keeps_what_a_link_leads_to` and `test_a_refused_link_starts_nothing`. The link lies in the working folder, and the agent can make another file beside it there.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/sandbox/test_policy.py -q -k link` and `uv run --locked pytest tests/sandbox/test_links.py -m slow -q`. The contract refuses the extra field `links`.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run**, at the same time: `uv run --locked pytest tests/sandbox tests/contracts tests/bridge -q` and `uv run --locked pytest tests/sandbox/test_links.py tests/sandbox/test_seatbelt.py tests/bridge/test_claude_sandbox.py -m slow -q`. All pass. The Linux tests run in CI's `linux-sandbox` job; say so in the task's note.
- [x] **Step 5: Commit:** `feat(sandbox): make links in a run's folder to what it opens`.

### Task 3: Speak with Codex

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "What was measured for this plan" with its tables "Recorded messages" and "Recorded failures", and "Decisions".

**Files:**
- Create: `services/bridge/src/groundly_bridge/codex.py`, `tests/bridge/test_codex.py`
- Modify: `services/bridge/src/groundly_bridge/session.py`, `services/bridge/src/groundly_bridge/options.py`, `tests/fake_agent.py`, `tests/bridge/harness.py`

**Interfaces:**
- Consumes `Talk`, `Failure` and `Profile.talk` of Task 1.
- Produces in `codex.py`: `TALK: Talk`; `DEAD_RENEWAL = "http://127.0.0.1:9/groundly-no-renewal"`; `CODEX_TOOLS: frozenset[str]`; `SIGNED_OUT`, `REFUSED`, `ENDED`, `LIMIT` and `OUTAGE`, the sentences below.
- `tests/fake_agent.py`: the script key `"form": "codex"`. `Fake(..., talk=codex.TALK)` in the harness, which passes it to `Profile` and sets the form.

**Behavior of `TALK`:** adapter `codex-acp`, mode `read-only`, the capabilities of "Recorded failures", startup title `mcp__groundly__startup`.

- **`call_name`:**
  1. `mcp__<server>__<tool>`, when the call has no `name`, its `_meta.is_mcp_tool_call` is `True`, and `rawInput` is an object whose `server` and `tool` are text. Without that mark, `rawInput` may be arguments the model wrote.
  2. else the call's `name`, if it has one
  3. else `apply_patch` when its `kind` is `edit`
  4. else None
- **`CODEX_TOOLS`:** `apply_patch`, `exec_command`, `write_stdin`, `request_permissions`, `mcp__codex__list_mcp_resources`, `mcp__codex__list_mcp_resource_templates`, `mcp__groundly__read_mcp_resource`.
- **`cause`,** the first that fits. The message is only compared:
  1. code -32000, or `DEAD_RENEWAL` in the message → `ENDED` if a check came first, else `SIGNED_OUT`
  2. code -32003, or category `limit` → `LIMIT`
  3. category `connection` or `service` → `OUTAGE`
  4. else None

  A category that isn't text, or a `_meta` of another shape, is None, never an exception.
- **The sentences:**

| Name | Sentence |
| --- | --- |
| `SIGNED_OUT` | Codex isn't signed in — run `codex login` in a terminal, then try again |
| `REFUSED` | Codex's sign-in is no longer accepted — run `codex login` in a terminal, then try again |
| `ENDED` | Codex's sign-in ended — start again; if that fails too, run `codex login` in a terminal |
| `LIMIT` | Codex's usage limit is reached — try again later |
| `OUTAGE` | Codex's service is unavailable — try again in a few minutes |

**Behavior of the session code:**
- An update that has the talk's startup title, no name and the status `failed` ends the run as failed with `Groundly's tools did not start in the agent — try again`. It isn't a violation. With any other status it is a call without a name, as today.
- `Run` and the reading's `_Client` answer `create_elicitation` with a cancel, whatever the talk. It must not await.
- Everything else stays: a permission is matched by the call's ID, an allowed one is answered with the option of kind `allow_once`, and a call never named ends the run at idle.

**The fake's Codex form** copies the recorded messages:
- The mode option has the category `mode`, the values `read-only`, `workspace-write`, `agent` and `agent-full-access`, and starts at `agent`.
- A `call` step reports without a `name`. It asks for permission, by ID alone, only if the MCP tool isn't marked `readOnlyHint`. The harness's `search` and Core's stand-in get that mark.
- New steps: `{"edit": "/a/path"}`, reports and asks, and writes the file if allowed; `{"foreign": ["server", "tool"]}`, reports a call of another server without asking; `{"shell": "echo hi"}`, reports with `name` `exec_command` and doesn't ask; `{"shell_asks": "echo hi > x"}`, reports without a `name` and asks, both as recorded; `{"startup_failed": true}`; `{"ask_student": "Q?"}`, sends an elicitation request and records the answer's action in `seen["answers"]`.
- `"failure": {"code", "message", "category"}` ends the turn with that error. The category is sent only if the client announced the capability; `seen["capabilities"]` records what it announced.
- The module's docstring names the new keys.

**Steps:**

- [x] **Step 1: Write the failing tests** in `tests/bridge/test_codex.py`:
  - `test_a_run_with_codex_finishes`: `search`, then `submit_tree`. Both are reported as started and finished, Core's stand-in got both calls with the run's token, the fake saw the mode `read-only`, and exactly one permission was asked, for `submit_tree`, answered `allow_once`.
  - `test_what_ends_a_run_with_codex`, parametrized: an edit, a shell command that doesn't ask, one that asks, `["other", "search"]`, `["groundly", "review_answers"]` (not on the run's list), `["codex", "list_mcp_resources"]`, and `{"tool_update": null}`. Each has one `violation` event and the outcome `violated`, and the sandbox is deleted. The call without a name ends the run at idle, the others when they are reported or asked about. No permission was answered `allow_once`, so for the edit the file isn't there. That the token is revoked is Core's part, in Task 8.
  - `test_arguments_that_look_like_a_groundly_call_are_not_one`: an update with `rawInput` `{"server": "groundly", "tool": "search"}` without the mark ends the run.
  - `test_the_log_names_only_codexs_own_tools`: the log line of an edit holds `apply_patch`, that of `["other", "SECRET"]` holds `other` and not `SECRET`.
  - `test_leaving_read_only_fails_the_run`, and `test_no_prompt_without_read_only`, with `"mode_takes": false`.
  - `test_each_failure_has_codexs_sentence`, parametrized with the rows of "Recorded failures" and code -32000. The profile's launch carries a `sign_in` in half of the cases; a `Checks` stand-in lets it pass. The fake's message ends in `SECRET-AGENT-TEXT`, which is in no event and no log.
  - `test_a_failure_without_a_category_keeps_the_neutral_sentence`: `_meta` null, a list, and a number as category.
  - `test_a_question_does_not_hold_up_a_run`: `ask_student`, then `search`. The run completes, and `seen["answers"]` is `["cancel"]`.
  - `test_groundlys_tools_that_do_not_start_are_named`: the sentence above, no `violation` event.
  - `test_a_reading_of_codex`: the options come back, and a request refused with code -32003 gives `LIMIT`. A reading has no turn: its failures are `RequestError`s without `_meta`, so no category reaches it.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/bridge/test_codex.py -q`. There is no `groundly_bridge.codex`.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge tests/integration/test_runs.py tests/integration/test_run_choice.py -q`. All pass.
- [x] **Step 5: Commit:** `feat(bridge): speak with Codex as its adapter does`.

### Task 4: Codex's profile

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "Global Constraints", for the install snippet, and "Decisions".

**Files:**
- Modify: `services/bridge/src/groundly_bridge/codex.py`, `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/session.py`, `services/bridge/src/groundly_bridge/signin.py`
- Create: `services/bridge/src/groundly_bridge/codex.toml`
- Test: `tests/bridge/test_codex.py`, `tests/bridge/test_profiles.py`, `tests/sandbox/test_bubblewrap.py`

**Interfaces, in `codex.py`:**
- `ADAPTER_VERSION = "2.18.0"`, `CODEX_VERSION = "0.180.0"`, `INSTALL = "npm install -g --before 2026-12-31 @agentclientprotocol/codex-acp@2.18.0"`, built from the version.
- `SETTINGS: Path`, the shipped `codex.toml`.
- `CodexSignIn`, a frozen dataclass: `argv: tuple[str, ...]`, `file: str`, `settings: str`, `env: dict[str, str]` (empty by default), `limit: float = 20.0`.
- `codex_profile(platform: str = sys.platform, settings: Path = SETTINGS, renewal_env: dict[str, str] | None = None) -> Profile`. The last two are for tests with a stand-in.
- `UNCHECKED = "Codex's sign-in could not be checked — check your connection, then try again"`.
- `profiles.py`: `AnySignIn = SignIn | CodexSignIn` is what `Launch.sign_in` holds. To keep `profiles.py` from importing `codex.py`, define `CodexSignIn` in `profiles.py` and re-export it from `codex.py`.
- `Run._check` in `session.py`, and `Checks.check` and `Checks._run` in `signin.py`, take `AnySignIn`. `session.py` uses that name alone, because Task 1's test lets it name no agent. Until Task 5, `Checks._run` answers a `CodexSignIn` with `UNCHECKED` and starts nothing, so no run could start unchecked.
- `_is_adapter(entry, adapter, package)` takes the names it now reads from constants.

**`codex.toml`,** complete, with a comment line that says a name Codex doesn't know is ignored without a word, so a new version needs the real-Codex tests:

```toml
web_search = "disabled"
cli_auth_credentials_store = "file"
check_for_update_on_startup = false

[agents]
enabled = false

[analytics]
enabled = false

[history]
persistence = "none"

[skills]
include_instructions = false

[skills.bundled]
enabled = false

[features]
shell_tool = false
unified_exec = false
shell_snapshot = false
apps = false
browser_use = false
browser_use_external = false
browser_use_full_cdp_access = false
in_app_browser = false
computer_use = false
image_generation = false
view_image = false
multi_agent = false
plugins = false
remote_plugin = false
plugin_sharing = false
hooks = false
memories = false
goals = false
tool_suggest = false
sleep_tool = false
statsig_gates = false
skill_mcp_dependency_install = false
```

**Behavior of `resolve`,** in this order. Each cause is an `Unavailable`:

| Condition | Cause | Install command |
| --- | --- | --- |
| Neither `codex` nor `codex-acp` on the PATH, and no sign-in file | `Codex isn't installed` | none |
| No `codex-acp` on the PATH | `Codex is installed — it needs the codex-acp adapter` | `INSTALL` |
| It isn't the bin of `@agentclientprotocol/codex-acp` | `the codex-acp on your PATH isn't the @agentclientprotocol/codex-acp package` | `INSTALL` |
| The package's version isn't `ADAPTER_VERSION` | `Groundly was tested with codex-acp 2.18.0, and another version is installed` | `INSTALL` |
| `<package>/node_modules/@openai/codex/package.json` is missing or its version isn't `CODEX_VERSION` | `Groundly was tested with Codex 0.180.0 inside codex-acp, and another version is installed` | `INSTALL` |
| The student's `config.toml` keeps the sign-in elsewhere | `Codex's sign-in isn't kept in a file — set cli_auth_credentials_store = "file" in Codex's config.toml, then run codex login` | none |
| No Node.js, or on Linux one that `_usable` refuses | as for Claude, with `codex-acp needs Node.js, which isn't on your PATH` for the first | none |

- The student's Codex folder is `$CODEX_HOME`, else `~/.codex`. Of its `config.toml`, read with `tomllib`, only the top-level `cli_auth_credentials_store` is looked at. Missing, unreadable or invalid, it counts as `file`, Codex's default. Any value but `file` is "elsewhere", `auto` too.
- The sign-in file is `os.path.realpath(<folder>/auth.json)`. Whether it is there is checked before each run (Task 5), not here, apart from the first row. So with the tested adapter and no sign-in, Codex is available and the run fails with `SIGNED_OUT`; with an untested adapter, the student gets the install command.
- The two version rows are one function, which gives the cause or None: Task 5 calls it again.
- **The launch:** `argv` is the adapter's real entry. `env`: `CODEX_HOME` `{folder}/codex`, `INITIAL_AGENT_MODE` `read-only`, `NO_BROWSER` `1`, `CODEX_REFRESH_TOKEN_URL_OVERRIDE` `DEAD_RENEWAL`, `PATH` as for Claude. `links`: `codex/auth.json` to the sign-in file, `codex/config.toml` to the settings. `write` is empty on both systems.
  - macOS `read`: the package, the node's prefix as for Claude, the relay's reads, the sign-in file, the settings.
  - Linux `read`: the same with the node's file alone. `hosts` is `("chatgpt.com",)`.
- **The sign-in:** `CodexSignIn((<node>, <package>/node_modules/@openai/codex/bin/codex.js), <sign-in file>, <settings>, renewal_env or {})` on both systems.
- **The profile:** id `codex`, label `Codex`, `enforces_isolation` true, empty `session_meta`, `talk=TALK`.
- **A `node-<version>` wherever it lies (#89), for both agents:** `_usable` accepts the names `node` and `node-<digits>`, the latter also with up to two more parts (`node-22.11.0`). When the real file isn't named `node`, the Linux launch gets the link `bin/node` to it, and `PATH` starts with `{folder}/bin` in place of the node's folder. The one exception is Fedora's case: the first `node` on the PATH is itself in `/usr` and leads to that file, so the adapter finds it inside too. A real file in `/usr` that is found through a link outside `/usr`, such as `/usr/local/lib/nodejs/node-22`, does get the link: the sandbox doesn't open the link outside. In all other cases Claude's launch stays exactly as it is.

**Steps:**

- [x] **Step 1: Write the failing tests.** In `tests/bridge/test_codex.py`, with a fake install made like `install()` of `test_profiles.py`:
  - `test_codex_is_found_in_its_tested_versions`: available, with an install key.
  - `test_why_codex_is_unavailable`: one parameter per row of the table with its cause and command, among them the adapter one patch newer, the nested Codex one patch newer, and no nested Codex. Two more, both without `codex` on the PATH and without a sign-in file: with the tested adapter the profile is available, and its `sign_in.file` is the missing file; with an untested adapter, the cause and `INSTALL` of its row. Every cause is at most 200 characters.
  - `test_where_the_sign_in_is_kept`: no file, no key, `"file"`, invalid TOML → available; `"keyring"`, `"auto"`, `"ephemeral"` → the cause that names the setting.
  - `test_the_launch_opens_exactly_what_it_names`, for each platform: the whole `Launch` compared field by field, with `CODEX_HOME` unset, set, and with `auth.json` as a link into another folder, whose real path is then opened. Nothing in `read` is the Codex folder or a parent of it.
  - `test_the_run_can_not_renew`: `CODEX_REFRESH_TOKEN_URL_OVERRIDE` is `DEAD_RENEWAL` although the environment of the bridge holds another one, and `OPENAI_API_KEY` of the bridge's environment is in no launch.
  - `test_codexs_launch_reads_the_sign_in_and_nothing_else_of_the_students`, `slow`, macOS only, as `confined()` in `test_claude_sandbox.py` does it: `/bin/sh` under the profile's own launch and a real `sandbox-exec`, with a fake install in a stand-in home. Reading the student's `AGENTS.md`, `config.toml` and `sessions/x` fails, listing their Codex folder fails, and writing `auth.json`, a file beside it and `AGENTS.md` fails, each by its own path. Reading `$CODEX_HOME/auth.json` and `$CODEX_HOME/config.toml` through the links works: that is the control.
  - `test_the_settings_are_valid_and_installed`: `codex.toml` parses, no feature is true, and the built wheel holds it (`uv build --package groundly-bridge --wheel -o <tmp_path>`, `slow`).
  - `tests/bridge/test_profiles.py`: `("node-22", "")` leaves `test_these_nodes_are_refused`. New `test_a_versioned_node_outside_usr_gets_a_link_named_node`: `node-22` and `node-22.11.0` under a folder that stands for `/opt`, found through a link named `node`; the launch has `links == {"bin/node": <real path>}` and `PATH` starts with `{folder}/bin`. The same for `usr/local/lib/nodejs/node-22` under the folder that stands for `/usr`, found through a link outside it. In `test_these_nodes_are_accepted` the Fedora scene's `node` link moves from `fedora/fedora-path` to `fedora/usr/bin/node`, beside `node-22`, and the scene's `linked` becomes None, so that folder is on the PATH. Its assertions stay as they are. The nvm, fnm, Debian and Fedora scenes have no `Launch.links`, which the test now also asserts.
  - `tests/sandbox/test_bubblewrap.py`: `test_a_versioned_node_runs_a_script_that_asks_for_node`: a copy of the runner's node as `node-22` in a folder outside `/usr` and the home, a script with `#!/usr/bin/env node` that prints `process.version`, and a launch with that link and `PATH`. It prints the version.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/bridge/test_codex.py tests/bridge/test_profiles.py -q`.
- [x] **Step 3: Implement.** `codex_profile` isn't offered yet: Task 8 does that.
- [x] **Step 4: Confirm the install command.** Run it as in the Global Constraints in a new folder. `node_modules/@agentclientprotocol/codex-acp/package.json` under `$DIR/lib` says 2.18.0 and its nested `@openai/codex/package.json` says 0.180.0; `codex_profile().resolve("$DIR/bin:$PATH")` finds it. `codex-acp --version` of this Mac still says 2.13.0. Keep `$DIR` for Task 6 and name it in the task's note.
- [x] **Step 5: Run** `uv run --locked pytest tests/bridge -q` and `uv run --locked pytest tests/bridge/test_codex.py -m slow -q`. All pass.
- [x] **Step 6: Commit:** `feat(bridge): find a tested Codex and give it a home of its own`.

### Task 5: Codex renews its sign-in before a run

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "What was measured for this plan", its table "Codex's server outside the sandbox", and the sentences in Task 3.

**Files:**
- Modify: `services/bridge/src/groundly_bridge/codex.py`, `services/bridge/src/groundly_bridge/signin.py`, `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/session.py`
- Create: `tests/bridge/test_codex_signin.py`

**Interfaces:**
- Consumes `CodexSignIn`, `UNCHECKED` and the version check of Task 4, and the sentences of Task 3.
- Produces `async renew(sign_in: CodexSignIn, folder: str) -> str | None` in `codex.py`: None when a run may start, else the sentence.
- `OTHER_LOGIN = "Agent runs need Codex signed in with ChatGPT — run `codex login` in a terminal, then try again"`.
- `Launch.recheck: Callable[[], str | None] | None = field(default=None, compare=False)`, last: the cause if the install is no longer the one that was resolved. Claude's launch has none.

**Behavior of `renew`:**
- No sign-in file: `SIGNED_OUT`, and no program is started.
- It links `auth.json` and `config.toml` in the empty private folder to the sign-in file and the settings, and starts `(*argv, "app-server")` in that folder, in a session of its own, with stderr thrown away. The environment is `short_env(PATH)` with `HOME`, `CODEX_HOME` and `TMPDIR` all set to the folder, then `sign_in.env`. So neither the student's settings nor a `CODEX_*` or `OPENAI_*` variable reaches it.
- It writes four lines: `initialize` (id 1, client `groundly-bridge`), the notification `initialized`, `account/read` with `{"refreshToken": false}` (id 2) and `getAuthStatus` with `{"includeToken": false, "refreshToken": false}` (id 3). It writes nothing else, so there is never a thread or a prompt.
- It reads lines until the answers 2 and 3 have come, at most 1 MiB in all. Then it closes the input and waits for the exit. `sign_in.limit` covers everything from the start on. When it runs out, or after any error, the whole process group is killed and awaited.
- Of the answers only `account.type` and `authMethod` are read. The rest, the student's email address among it, is kept, logged and traced nowhere.
- **The verdict:** `chatgpt` → None · account null and `authMethod` null → `SIGNED_OUT` · account null and `authMethod` set → `REFUSED` · any other account → `OTHER_LOGIN` · an error, anything unreadable, an early exit or the limit → `UNCHECKED`.

**Behavior of `Checks`:**
- `_run` calls `renew` for a `CodexSignIn` and `_ask` for Claude's, in the same kind of `groundly-check-` folder, removed after every outcome. `UNCHECKED` of the right agent is used where a wait runs out or a stop came.
- One check at a time for each kind of sign-in, and `close` waits for all that are under way. What a run that is stopped does to a started check doesn't change.

**The second version check:** `launch_agent` calls `launch.recheck`, when there is one, before it asks the sandbox for anything, and a cause ends the run or reading as a `_Fault` with that sentence. Both reach it only after their sign-in check. Codex's `recheck` is Task 4's version check of the same package, so the cause is the one the picker would show.

**Steps:**

- [x] **Step 1: Write the failing tests** in `tests/bridge/test_codex_signin.py`. A small Python program stands for `codex app-server`: it records its environment, folder, links and input lines, and answers as its script says.
  - `test_what_the_renewal_gives_the_program`: the four lines and nothing after them, the two links and nothing else in the folder, `HOME` and `CODEX_HOME` the folder; `CODEX_HOME`, `CODEX_CONFIG` and `OPENAI_API_KEY` of the bridge's environment don't reach it.
  - `test_each_answer_ends_or_starts_the_run`: a run of the Codex-form fake with this sign-in, one parameter per row of "Codex's server outside the sandbox" and for unreadable output, 2 MiB of output and an early exit. With the first the run completes; with the others it fails with the sentence, and the sandbox got no launch.
  - `test_a_missing_file_starts_no_program`.
  - `test_the_renewal_ends_at_its_limit`: a program that ignores SIGTERM and starts a child, both silent, with `limit=0.5`: within 5 s the answer is `UNCHECKED`, both processes are gone and no `groundly-check-` folder is left. `CodexSignIn`'s default limit is 20.
  - `test_nothing_is_left_after_every_outcome`: the process, its child and the folder, for a good answer, an error and a stopped service.
  - `test_the_email_address_goes_nowhere`: as the test of that name in `test_signin.py`.
  - `test_a_reading_renews_first`.
  - `test_an_install_that_changes_during_the_renewal_starts_nothing`: the stand-in program rewrites a `package.json` of the fake install before it answers `chatgpt`. For the adapter's version and for the nested Codex's, and for a run and a reading: the cause is that row's of Task 4's table, and the sandbox got no launch. Without the rewrite the run completes.
  - `test_a_slow_check_of_claude_does_not_hold_up_codex`: a Claude check that takes 3 s is under way, and Codex's answer comes within 1 s.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/bridge/test_codex_signin.py -q`.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge -q`. All pass, `test_signin.py` unchanged.
- [x] **Step 5: Commit:** `feat(bridge): let Codex renew its sign-in before a run`.

### Task 6: The real Codex on macOS, with a stand-in provider

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "Global Constraints", "What was measured for this plan" with all its tables, and "Decisions". If `$DIR` of Task 4 is gone, make it again with the snippet there.

**Files:**
- Create: `tests/bridge/codex_provider.py`, `tests/bridge/test_real_codex.py`
- Modify: `tests/bridge/harness.py`, `.github/workflows/ci.yml`; `services/bridge/src/groundly_bridge/codex.py` or `codex.toml` where a test finds a fault

**Interfaces:**
- `codex_provider.Provider`, an async context manager around a threaded HTTP server on 127.0.0.1, with `tls: ssl.SSLContext | None`:
  - `.url`, `.port`, of the plain listener, which is always there; `.tls_port`, of a second one that speaks TLS, only with `tls`
  - `.requests` (listener, `plain` or `tls`, then method, path and JSON body of each, in order)
  - `.items`, what the model answers, one item per request; the last one repeats. A request whose `text` asks for a title gets `{"title": "A b c"}`.
  - `.status`, to refuse each model request with a status and a body; `.renewal`, `"ok"` or `"refuse"`
  - `settings(folder) -> Path`: a copy of `SETTINGS` with `chatgpt_base_url = "<url>/backend-api"` and `openai_base_url = "<url>/v1"` before the first table and `enable_request_compression = false` in `[features]`. Without the last, requests arrive compressed.
  - `sign_in(path, seconds)`: writes an invented sign-in that expires in `seconds`: `{"auth_mode": "chatgpt", "OPENAI_API_KEY": null, "tokens": {"id_token", "access_token", "refresh_token": "OLD-REFRESH", "account_id": "acc"}, "last_refresh"}`. The tokens are unsigned JWTs with `exp`, an `email`, and `https://api.openai.com/auth` holding `chatgpt_account_id` `acc`, `chatgpt_plan_type` `free` and `chatgpt_user_id` `u`.
  - It answers `POST /v1/responses` with the events `response.created`, `response.output_item.done` and `response.completed` (with `usage`), `accounts/check` as in "What was measured", `/oauth/token` with new tokens and the refresh token `NEW-REFRESH`, and everything else with 404, the WebSocket included. Codex then falls back to HTTPS.
- `harness.bridge(..., box=None)`: a sandbox app to use in place of the unconfined one.
- `ex(js)`: the item `{"type": "custom_tool_call", "namespace": "functions", "name": "exec", "input": js, …}`, which runs JavaScript in Codex's runner.

**Behavior of the tests:**
- All are `slow`, and skipped unless `GROUNDLY_REAL_CODEX=1`. Then an `Unavailable` profile fails them.
- They run `codex_profile(settings=provider.settings(...), renewal_env={"CODEX_REFRESH_TOKEN_URL_OVERRIDE": provider.url + "/oauth/token"})` with `CODEX_HOME` set to a stand-in for the student's folder, inside a stand-in home, through the real bridge app and a sandbox app whose `confine` is `policy.seatbelt_profile` plus the line `(allow network-outbound (remote ip4 "localhost:<port>"))`. The file for stderr must not lie in the closed home: Node.js aborts there. The service already uses `/dev/null`.
- **Every Codex these tests start has stand-in addresses only,** all three: `chatgpt_base_url`, `openai_base_url` and `CODEX_REFRESH_TOKEN_URL_OVERRIDE`. Seatbelt lets a run reach the internet, so on macOS only the addresses keep it local, confined or not. The stand-in for the student's folder always holds a `config.toml` too, with the two base URLs at `<url>/student/…`: a Codex that read it by mistake would stay local, and the fixture asserts after each test that no request came to `/student/`.
- "The runner's tools" are what `text(JSON.stringify(ALL_TOOLS.map(t => t.name)))` answers. "The offered tools" are the names in the `additional_tools` item of the model request.

**Steps:**

- [x] **Step 1: Write the tests** in `tests/bridge/test_real_codex.py`:
  - `test_every_feature_named_in_the_settings_exists`: each key of `[features]` is a name in the output of `codex features list`, run with `provider.settings(...)` and `CODEX_REFRESH_TOKEN_URL_OVERRIDE` at `DEAD_RENEWAL` in an empty home, and is reported there as false. It runs outside any sandbox on both systems. This finds a renamed switch.
  - `test_codex_is_offered_no_shell_search_or_helper`: the offered tools of the task's thread are exactly `exec`, `wait`, `request_user_input_async` and `send_message_to_user_async`, and no request has a tool in `tools`. The runner's tools are exactly those named in "What was measured", `mcp__groundly__search` and `mcp__groundly__submit_tree` among them: that is the control that the list was read at all. The title thread's offered tools are a subset. No request holds `<skills_instructions>`.
  - `test_the_javascript_runner_reaches_no_file_and_no_network`: one script tries `fetch` and `WebSocket` on a second listener, `require('fs')`, `import('fs')`, `process.env` and `Deno`. Each throws, and the listener got no connection.
  - `test_a_run_finishes_and_never_renews`: `search` and `submit_tree` through the runner. The run completes, Core's stand-in got both with the token, and the student's folder is byte for byte as before. Then with an expired sign-in and `checks` replaced by one that lets it pass: while the provider still takes the token the run completes, and when it answers 401 the run fails with `ENDED`. Both times `/oauth/token` was never asked and the file is unchanged.
  - `test_an_expired_sign_in_is_renewed_once_through_the_link`: `/oauth/token` was asked once, before the first model request; the student's file is still a regular file with mode 0600 and holds `NEW-REFRESH`; the run completes. With `renewal = "refuse"` the run fails with `REFUSED` and no model request was made.
  - `test_the_renewal_makes_no_model_request`: a bare `renew` with the `sign_in` of the resolved launch, so with the plain listener's settings and `renewal_env`. No request to a path that ends in `/responses`, no process and no folder left.
  - `test_nothing_of_the_students_codex_reaches_a_run`: their folder holds `AGENTS.md`, `config.toml` with an MCP server and `developer_instructions`, a hook, a skill and a memory, each with a marker. No marker is in any request, and the MCP server's program, which would write a file, never ran.
  - `test_a_file_edit_reaches_nothing_outside_the_runs_folder`: a bare ACP client over `AgentTransport` that allows everything asked, so that the sandbox and not the bridge is tested. `apply_patch` adds a file to the student's folder, to their home and to `/private/tmp`, and changes `auth.json` through the link. Nothing of it is on the disk. As the control, the same client with the sandbox unconfined writes the first of them.
  - `test_the_bridge_ends_a_run_at_a_file_edit` and `test_reading_resources_ends_a_run`: a `violation` event each, through the bridge.
  - `test_a_question_does_not_hold_up_the_real_codex`: `request_user_input_async` with `{"questions": [{"title": "Q?", "options": ["x", "y"]}]}`, then a message. The run completes within 30 s.
  - `test_each_failure_of_the_provider_has_its_sentence`: 401, the two kinds of 429, 500 and 503.
  - `test_the_real_models_are_read`: a reading lists at least one model with an effort, and no model request was made.
- [x] **Step 2: Watch one fail for the right reason:** with `shell_tool = false` taken out of the stand-in's copy, the first or second test fails. Then run all with `$DIR/bin` of Task 4 first on the PATH: `GROUNDLY_REAL_CODEX=1 uv run --locked pytest tests/bridge/test_real_codex.py -m slow -q`.
- [x] **Step 3: Fix what they find** in the task's files. If a tool stays that the spec wants off and no setting removes it, stop and report it.
- [x] **Step 4: CI.** In job `macos` of `.github/workflows/ci.yml`, after `uv sync --locked`:
  ```yaml
      # The student's own layout; the version is the one the profile accepts.
      - run: |
          mkdir -p "$RUNNER_TEMP/codex/lib"
          npm_config_prefix="$RUNNER_TEMP/codex" $(uv run --locked python -c "from groundly_bridge.codex import INSTALL; print(INSTALL)")
          echo "$RUNNER_TEMP/codex/bin" >> "$GITHUB_PATH"
          echo "GROUNDLY_REAL_CODEX=1" >> "$GITHUB_ENV"
  ```
- [x] **Step 5: Run** the file as in step 2, `uv run --locked pytest tests/bridge -q`, and `uv run --locked pytest tests/bridge/test_real_codex.py -m slow -q` without the variable: all skipped. All else passes. No process of Codex is left.
- [x] **Step 6: Commit:** `test(bridge): hold the real Codex to its settings and its sandbox`.

### Task 7: Codex on Linux

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "Global Constraints", "What was measured for this plan" with all its tables, and Task 6, whose tests and stand-in this task extends.

**Files:**
- Modify: `tests/bridge/test_real_codex.py`, `tests/bridge/codex_provider.py`, `.github/workflows/ci.yml`, `tooling/ci_jobs.py`, `tests/architecture/test_ci_jobs.py`; `services/bridge/src/groundly_bridge/codex.py` where a test finds a fault

**Behavior:**
- A run inside bubblewrap has a network of its own and leaves it only through the service's proxy, over HTTPS to a named host. So the stand-in speaks TLS, the settings' base URLs are `https://chatgpt.com/backend-api` and `https://chatgpt.com/v1`, and the sandbox app gets `resolve` and `connect` that lead `chatgpt.com` to the stand-in's TLS listener, as `tests/sandbox/stand_in.py` does. No packet leaves the runner.
- The fixture makes two certificates with `openssl`: a test CA, and a server certificate that it signs, with `basicConstraints=CA:FALSE` and `subjectAltName=DNS:chatgpt.com`. A CA certificate used as the server's own is refused by common Rust TLS stacks. The launch gets the CA as an opened file and in `CODEX_CA_CERTIFICATE`: the profile under test is wrapped with `dataclasses.replace` on its `Launch`, and nothing in the product knows about it.
- **The renewal must not see those settings.** It runs outside the sandbox, where `resolve` and `connect` don't apply, and `https://chatgpt.com` would be the real provider. So the same wrapper replaces `launch.sign_in.settings` with a second copy, whose two base URLs point at the plain listener of the same `Provider`, and `renewal_env` points there too. After each test that starts a run or a reading through the bridge, or calls `renew`, the fixture asserts that this listener got the renewal's `accounts/check`. `test_every_feature_named_in_the_settings_exists` and `test_a_file_edit_reaches_nothing_outside_the_runs_folder` do neither, so it asserts nothing for them.
- **Only a launch inside bubblewrap gets the settings with `https://chatgpt.com`.** Whatever else starts Codex on Linux gets the copy that points at the plain listener: each renewal, the bare `renew`, `codex features list`, and the unconfined control of `test_a_file_edit_reaches_nothing_outside_the_runs_folder`. That control has no proxy, and `https://chatgpt.com` would be the real provider. Its launch has the plain copy in `links` and in `read`, and keeps `DEAD_RENEWAL`.

**Steps:**

- [x] **Step 1: First check that Codex takes the certificate.** It isn't proven yet: 0.180.0's program holds the name `CODEX_CA_CERTIFICATE`, nobody has used it here. On this Mac, unconfined, with `HTTPS_PROXY` at a small CONNECT proxy that leads every host to the TLS stand-in and prints its name, an invented sign-in and `DEAD_RENEWAL`: a model request arrives. The two base URLs are `https://codex.test/backend-api` and `https://codex.test/v1`, and this check's certificate names `codex.test`. Never use `chatgpt.com` here: a request that passed the proxy by would reach the real provider, while a `.test` name leads nowhere. If not, try `SSL_CERT_FILE`. If neither works, stop and report it.
- [x] **Step 2: Write the tests,** Linux only:
  - The tests of Task 6 run on both systems through one fixture that picks the setup. Only `test_a_file_edit_reaches_nothing_outside_the_runs_folder` names other places on Linux: their folder, their home and `/var/tmp`.
  - `test_a_run_on_linux_reaches_its_named_host_and_no_other`: `resolve` records each name it is asked for; `connect` gets an address, never a name, and neither is called for a refused host. The proxy asks for each named host once before the agent starts. First, with the profile's own hosts: the run completes, the only name is `chatgpt.com`, and the log has no `a run asked for an address it may not reach`. Then with `hosts=("other.test",)` in the launch, which `resolve` answers too: the agent was launched, the log has that warning, and the stand-in's TLS listener got no request. The plain one did get the renewal's.
  - `test_codex_runs_on_a_versioned_node`: the runner's node copied to `/opt/groundly-test-node/node-22` with a link `node` in another folder of the PATH. The adapter runs and the run completes. Under `/opt`, made with `sudo` in the CI step, since item 41 names it.
- [x] **Step 3: CI.** The install step of Task 6, step 4, goes into `linux-sandbox` after `uv sync --locked`, with `sudo install -d -o "$USER" /opt/groundly-test-node` added. The job's pytest command gets `tests/bridge/test_real_codex.py`. In `tooling/ci_jobs.py` the `linux-sandbox` paths get `tests/bridge/test_real_codex.py tests/bridge/codex_provider.py tests/bridge/harness.py`. In `tests/architecture/test_ci_jobs.py` a new case: `["tests/bridge/test_real_codex.py"]` starts `macos` and `linux-sandbox`.
- [x] **Step 4: Run** `uv run --locked pytest tests/architecture/test_ci_jobs.py -q` and Task 6's command. The Linux tests are first proven in CI's `linux-sandbox` job on the PR. If Docker with Ubuntu is at hand, run them there first. Say in the task's note which of the two happened.
- [x] **Step 5: Commit:** `test(bridge): run the real Codex in the Linux sandbox`.

### Task 8: Offer Codex on the page

**UI:** yes

**Files:**
- Modify: `services/bridge/src/groundly_bridge/app.py`, `apps/ui/src/lib/jobs/queries.ts`, `apps/ui/src/lib/runs/AgentPicker.svelte`, `tests/runs.py`, `apps/server/src/groundly_server/static` (built)
- Test: `tests/bridge/test_app.py`, `tests/integration/test_runs.py`, `tests/integration/test_run_scope.py`, `tests/browser/test_agent_picker.py`

**Behavior:**
- The bridge's default profiles are `(claude_profile(), codex_profile())`. Claude stays first and stays Core's default agent.
- `AGENTS` in `queries.ts` is `{ claude: "Claude", codex: "Codex" }`. Besides the sentence below, nothing else of the page changes: the picker's list, the causes and the sentence about whose account a run uses already come from the agent's label.
- `run_core(..., codex: dict | None = None)`: with a script, a second profile `Profile("codex", "Fake Codex", True, {}, resolve, talk=codex.TALK)` runs the fake in its Codex form from a script file of its own. `RunCore.start` already takes `agent`.
- While Codex is the picked agent and available, the open picker says `Codex's limit can't be read`, as a muted paragraph like the cause of an unread list. It is fixed text without a request, and doesn't hold up a start. `usage-limit` (#117) is still open, so this card lands first, and that card replaces the sentence with Codex's limit. Claude shows nothing about a limit until then.

**Steps:**

- [x] **Step 1: Write the failing tests.**
  - `tests/bridge/test_app.py::test_claude_and_codex_are_offered`: an app with its default profiles and an empty PATH lists `claude` and `codex` in that order, each with a cause.
  - `tests/integration/test_runs.py::test_each_flow_finishes_with_codex`: map, write and grade on one course through Core, `/mcp` and the gates, as `test_the_fake_agent_completes_each_flow` in `tests/e2e/test_linux_run.py` does it. The map, one question and one review are stored, and each job says `codex`.
  - `tests/integration/test_runs.py::test_a_foreign_call_of_codex_revokes_its_token`, for each of item 33's five: an edit, a shell command that doesn't ask, another server's tool, a Groundly tool outside the flow and a call without a name. The job has failed, and a call to `/mcp` with that run's token is refused.
  - `tests/integration/test_run_scope.py::test_resources_show_nothing_outside_the_run`, for each flow, with a second indexed course: `list_resources` and `list_resource_templates` name neither course nor a file; reading a page of the other course is refused and revokes the token. Every flow has `get_page`, so a page of the run's own course stays readable: that is the control.
  - `tests/browser/test_agent_picker.py::test_codex_is_picked_beside_claude`: both are listed, Codex is chosen, the sentence about the account names Codex, the run starts with `agent: "codex"`, and the strip and Activity read "Codex". `test_codex_alone_can_be_picked`: Claude is unavailable with a cause, and a run with Codex starts. `test_an_untested_codex_shows_its_command`: the cause and `INSTALL` are shown, and nothing is cut off at 320 px. `test_codexs_limit_can_not_be_read`: with Codex picked the open picker shows the sentence, whole at 320 px, and a run can be started; with Claude picked, or Codex unavailable, it isn't there.
- [x] **Step 2: Watch them fail,** at the same time: `uv run --locked pytest tests/bridge/test_app.py tests/integration/test_runs.py tests/integration/test_run_scope.py -q -k "codex or resources"` and `uv run --locked pytest tests/browser/test_agent_picker.py -q -k codex`. The scope test may pass at once: Core already holds this. Then break `_allows` for `GetPage` on purpose, see it fail, and put it back.
- [x] **Step 3: Implement.** Build the page: `(cd apps/ui && pnpm install --frozen-lockfile && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)`.
- [x] **Step 4: Run,** at the same time: `uv run --locked pytest tests/bridge tests/integration/test_runs.py tests/integration/test_run_scope.py tests/integration/test_run_choice.py -q` and `uv run --locked pytest tests/browser/test_agent_picker.py tests/browser/test_runs.py tests/browser/test_jobs_panel.py -q`. All pass.
- [x] **Step 5: Commit:** `feat: run the page's chores with Codex`.

### Task 9: The rules and the documents

**UI:** yes

**Files:**
- Modify: `.claude/rules/architecture.md`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`, `README.md`, `web/src/routes/+page.svelte`, `web/static/llms.txt`

One commit holds all of it. Neither spec is edited.

- [x] **Step 1: The rules** (item 43), in `.claude/rules/architecture.md`, "Compute and storage":
  - In "Agents run inside the Sandbox service", the macOS sentence's "a profile opens only the agent's own install and, for writing, what staying signed in takes" becomes "a profile opens only the agent's own install and what staying signed in takes: for Claude the files it writes for that, for Codex its sign-in file, read-only". After the Linux sentence add: "Codex's profile opens its adapter's package, the Node.js that runs it, its sign-in file and Groundly's settings for it, all read-only on both systems, and no other file of the student's Codex. Its home is a private one in the run's folder, with links to the last two, and its renewal address is a dead one."
  - The last bullet becomes: "The bridge starts no agent for a run itself. Outside the sandbox it starts, on Linux, `claude auth status`, which renews Claude's login before a run, and `node --version`; and on both systems, before each run and reading with Codex, Codex's own server, which renews its sign-in: without a prompt, a Groundly token or the student's settings, in a private folder, for at most 20 seconds. Groundly never reads the sign-in file."
  - Add: "A Codex or an adapter of a version Groundly wasn't tested with is unavailable. A new version is accepted only after `tests/bridge/test_real_codex.py` passes on it."
- [x] **Step 2: The architecture map.** The sequence's line about `claude auth status` becomes "Renew the sign-in outside the sandbox: Codex's server, and on Linux `claude auth status`". In the table of parts, "More profiles, the limit" is split: Codex's profile, its renewal and the links are delivered in 8b, the limit stays with `usage-limit`. The paragraph under the table says that runs with Codex need a sign-in with ChatGPT kept in a file. In the row 8b, Codex moves from "Still to build" to "Delivered".
- [x] **Step 3: Parity.** In the row "Agent switcher" of `docs/v2/parity.md`, "with Claude alone until `codex-runs`" becomes "with Claude and Codex", and `tests/browser/test_agent_picker.py::test_codex_is_picked_beside_claude` joins its tests.
- [x] **Step 4: README and website.** README, "Agent runs": they work with Claude Code and with Codex; on Linux Claude needs a claude.ai sign-in; Codex needs a ChatGPT sign-in kept in a file and the adapter version the page names; both need Node.js 22 or later on Linux. `web/src/routes/+page.svelte`: "It works with Claude Code and Codex on macOS and Linux.", without the "Planned" mark. `web/static/llms.txt`, line 9: "Starting the agent from Groundly's own page works with Claude Code and Codex on macOS and Linux. Planned: studying from a phone, and backups."
- [x] **Step 5: Check.** `git grep -n "codex-runs" -- docs/v2 README.md web .claude/rules` finds nothing that calls it future work. Run `uv run --locked pytest tests/architecture -q`, `(cd web && pnpm install --frozen-lockfile && pnpm run check && pnpm run build)` and `uv run --locked pytest tests/web -q -n 4 --dist worksteal`. A page picture at 1280 px and 320 px shows the changed sentence whole.
- [x] **Step 6: Commit:** `docs: record Codex runs as built`.

### Task 10: Check it for real

**Read first,** in `docs/superpowers/plans/2026-12-31-codex-runs.md`: "Approved runs" and "Global Constraints". If `$DIR` of Task 4 is gone, make it again with the snippet there.

Before the first review. Budget: at most 2 runs each of map, write and grade on macOS, at most 2 on Linux, and one real renewal.

**Files:**
- Modify: `tooling/real_run.py`. A fault found here is fixed, with a test, in the files of the task that owns it.

- [x] **Step 1: The script takes either agent.** `--agent claude|codex`, `claude` by default, goes into the run's request. `run` takes it as an optional last parameter, `run(core, flow, expired, agent="claude")`, because `replace-safety` calls `run(core, flow, False)`. With `codex` it also runs on macOS, where the run folders lie in `tempfile.gettempdir()`; Claude and `--expired` stay Linux only. Before the first flow and after the last it asks `Checks().check(codex_profile().resolve(PATH).sign_in)` and prints `signed in: yes` or the sentence. It prints no file's content. Commit: `chore(tooling): real runs with Codex`.
- [x] **Step 2: Without the allowance.** With `$DIR/bin` of Task 4 first on the PATH and the real sign-in: the script's check says `signed in: yes`, and `codex login status` agrees. A Core on a new home and free port lists the real models with their efforts for Codex. Then list the hosts: the adapter with the run's settings in a private home, unconfined, `HTTPS_PROXY` at a CONNECT proxy that prints each host, one session opened and closed without a prompt. *Look for:* `chatgpt.com`. Note any other host. It joins `hosts` only if a run fails without it.
  - **One real renewal,** before any run. First see that no other Codex is running: it could renew at the same moment. Look at the programs, not at whole command lines, which also match an editor or a shell that only names `~/.codex` or this worktree. This prints what counts, a `codex`, a `codex-acp` or a Node.js running one of them:
    ```sh
    uv run --locked python - <<'EOF'
    import re, psutil
    ours = re.compile(r"(^|/)(codex|codex\.js|codex-acp)$|/@agentclientprotocol/codex-acp/")
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        name, args = p.info["name"] or "", p.info["cmdline"] or []
        script = next((a for a in args[1:] if not a.startswith("-")), "")
        if name in ("codex", "codex-acp") or (name.startswith("node") and ours.search(script)):
            print(p.info["pid"], name)
    EOF
    ```
    If one is, don't stop it: ask Paul through the coordinator. Then a script outside the repository links `auth.json` and `config.toml` in a new private folder as `renew` does, with the same environment, starts the tested `codex app-server` there, and sends `renew`'s lines with `{"refreshToken": true}` in `account/read`. It has no time limit and isn't run under one: a renewal cut off can sign the student out. Run it in the background and wait for its answer. It prints `account.type` and nothing else of the answer.
  - *Look for:* `chatgpt`; the sign-in file's inode or modification time changed (`stat`), so it was replaced or rewritten; it is a regular file with mode 0600; the link in the private folder still leads to it; `codex login status` says signed in. Never open or print the file. If it fails, stop, start no run, and report it. Don't try a second one.
- [x] **Step 3: Map** on macOS: `uv run --locked python tooling/real_run.py map --agent codex`. *Look for:* `succeeded`, one map stored, steps with Groundly's tools only, no process of the adapter and no run folder left, `signed in: yes` after it.
  - If it ends as a violation because the model listed or read MCP resources, append to the system prompt, for Codex only, a new `Talk.note`: "Use only Groundly's tools. Don't list or read MCP resources." Add a test that Codex's system prompt ends with it and Claude's has nothing added, then use the second run. Never widen the list of allowed calls.
- [x] **Step 4: Write, then grade,** each the same way with `write` and `grade`. *Look for:* at least one question, and one review stored. Afterwards `codex login status` still says signed in, and so does a plain `codex app-server` asked for `account/read` with `refreshToken: false` (item 42). That sends no renewal for a valid sign-in. Never `true` here: it would be a second real renewal, which isn't approved.
  - If the allowance runs out: report it and leave the PR open until it resets, 30 days at most. The card doesn't merge without these three runs.
- [x] **Step 5: The page.** Core on a new home with one indexed course: pick Codex in the picker, look at the closed and open picker at 1280 px and 320 px, dark and light, without starting a run. *Look for:* its name, models and efforts, nothing cut off. Then with this Mac's 2.13.0 first on the PATH: the cause and the install command.
- [x] **Step 6: Linux** (item 54, *Access*, before the merge). Ask Paul through the coordinator for a Linux computer where Codex is signed in, with the tested adapter installed by the page's own command. Run `real_run.py map --agent codex` there. *Look for:* `succeeded`, `an address was refused: no`, `signed in: yes`. If an address was refused and the run succeeded, the host isn't needed: leave it out. If the run failed, add the host that step 2 noted, and only that one, and use the second run.
  - If no Linux run has succeeded within the budget when everything else is ready, whether for want of a computer, after two failed runs or because the allowance is used up, Codex ships unavailable on Linux: `codex_profile("linux")` raises `Unavailable("Codex runs on Linux aren't ready yet")` before any other check, with a test; the real-Codex tests call the profile's launch directly; and the rules, map, parity, README, website and `llms.txt` say "Codex on macOS". One commit: `feat(bridge): leave Codex on Linux for later`. The PR says so.
- [x] **Step 7: The note.** What each step showed, how many runs were used, the hosts seen, and what is left for Paul. Stop what you started and delete `$DIR`.
