# Phase 8a — One sandboxed agent run Implementation Plan

Run with `/deliver`.

**Goal:** A student presses a button on Groundly's page and their own Claude maps the course, writes questions or grades answers, confined by an operating-system sandbox and a per-run token.

**Architecture:** A run is a job of kind `run` in a second lane of the `jobs` module. A new Core module, `runs`, owns the chores, their tools and prompts, the run tokens and the scope check in the Mediary pipeline. Two new services run as child processes of Core: `groundly_sandbox` confines a command with Seatbelt and relays its stdio, and `groundly_bridge` speaks ACP v2 to the agent, answers its permission requests and forwards its MCP traffic from a unix socket to Core's `/mcp` with the token. The page follows one `GET /api/events` stream.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP 4.2, Mediary, Dishka, SQLAlchemy, SQLite, Pydantic, `agent-client-protocol==1.2.0rc1` (`acp.experimental.v2`), `sse-starlette`, macOS `sandbox-exec`, Typer, SvelteKit, Svelte 5, TanStack Query, pytest, Playwright for Python.

**Spec:** [Phase 8a design](../specs/2026-12-21-v2-phase-8a-agent-runs-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `AGENTS.md`, `.claude/rules/architecture.md`, `.claude/rules/conventions.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

Paul's two checks before the merge (spec acceptance 44 and 45) need the real Claude. They are not tasks.

## Global Constraints

- Work from the repository root on branch `v2-phase-8a`. Read `AGENTS.md`, its three rule files and the spec first. The three rule files above were already changed with the spec; no task edits them. Tasks 2 and 4 each add one line to the `py` matrix in `.github/workflows/ci.yml`; no other task edits it.
- Run Python only through `uv run --locked`. A task that adds a dependency runs `uv lock` and commits `uv.lock`.
- No test starts `claude`, `claude-agent-acp` or any real agent, and no test uses the network. Runs are tested with the fake agent of Task 3.
- Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests use a temporary `GROUNDLY_HOME` and a free port. Never modify a linked file.
- Limits, exactly: 5 runs working, 10 waiting, a 20-minute limit (1,200 s), 5 s between asking an agent to stop and killing it, services idle-stop after 300 s, the last 50 steps and a 2,000-character summary kept per run, the last 10 finished runs kept in memory, a 256-event queue per listener, a keep-alive comment every 15 s.
- Tools per flow, exactly: `map`: `outline`, `search`, `get_page`, `submit_tree`. `write`: `topic`, `progress`, `search`, `get_page`, `submit_questions`. `grade`: `answers_to_review`, `review_answers`, `get_page`. The MCP tool surface stays at 11 tools with unchanged parameters.
- A run token is 32 random bytes from `secrets.token_urlsafe(32)`. It is never written to `jobs.db`, a log, a trace, an error message or an event.
- No setting, environment variable or request field selects an agent binary or turns the sandbox off. Test doubles are passed to `build_app` and to the services' `create_app` by the test.
- No prompt, agent text, token, file name or path enters a trace. The agent's text is never stored on disk.
- The agent's summary, and any name or cause that came from an agent, is data: a text node in the page, never an instruction, and nothing calls it verified.
- Unix socket paths stay under 100 bytes: run folders are made with `tempfile.mkdtemp(prefix="groundly-run-")` in the system temp folder, never under `GROUNDLY_HOME` or pytest's `tmp_path`.
- Tests that need Seatbelt carry `@pytest.mark.slow` and `@pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only")`. The macOS CI job runs every `slow` test.
- Nothing from 8b or 8c: no second agent, no model or effort choice, no usage or quota, no live agent text, no Linux sandbox.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it.
- A change under `apps/web/src` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- Each task ends green on its own tests, on the tests named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Run `tests/integration/test_models.py` in the foreground only: its Ctrl-C test fails as a shell background job.
- Tick "watch it fail" only after you ran the test and saw it fail for the stated reason.
- v1's code is reference only: `git show d4cc0fb:groundly/web/acp_driver.py`, `d4cc0fb:groundly/web/runs.py`, `d4cc0fb:groundly/web/run_flows.py`, `d4cc0fb:tests/web/test_acp_driver.py`, `d4cc0fb:tests/web/test_runs.py`, `d4cc0fb:tests/web/test_driver_runner.py`.

## Review Focus

1. Two clicks on one button in the same moment. Exactly one run is queued and the other request gets the duplicate refusal (Task 5).
2. A path that reaches a closed place through a symlink, such as a linked folder given as `/tmp/course` or an agent config folder that is a link. The profile is written from resolved paths, so the denial holds and the allowance works (Task 2).
3. A folder name with a quote, a parenthesis or a backslash. It is escaped in the profile and cannot add a rule (Task 2).
4. An agent that prints a line that is not JSON, prints a line of several megabytes, or exits during the handshake. The run fails with a cause and the bridge keeps serving other runs (Task 4).
5. The page loses its event stream, because Core restarted or the laptop slept. After reconnecting it reads the state again, and a run that was interrupted shows as interrupted instead of working for ever (Task 11).

## File structure

| Path | Holds |
| --- | --- |
| `packages/contracts/src/groundly_contracts/acp.py`, `sandbox.py` | Transport models of the two services |
| `packages/contracts/src/groundly_contracts/skills/` | The three skills, moved from `apps/cli` |
| `packages/telemetry/src/groundly_telemetry/service.py` | What every service's entry point shares: bearer check, port report, exit at end of input |
| `services/sandbox/src/groundly_sandbox/` | `policy.py`, `app.py`, `__main__.py` |
| `services/bridge/src/groundly_bridge/` | `profiles.py`, `session.py`, `forward.py`, `app.py`, `__main__.py` |
| `apps/server/src/groundly_server/modules/runs/` | `domain.py`, `application.py`, `ports.py`, `__init__.py` |
| `apps/server/src/groundly_server/infra/bridge.py`, `sandbox.py`, `events.py` | Supervisors, HTTP adapters, the event hub |
| `tests/fake_agent.py`, `tests/runs.py` | The fake ACP v2 agent and the helpers that build a Core with runs |
| `tests/sandbox/`, `tests/bridge/` | The two services' own tests |

---

### Task 1: Contracts, and the skills' new home

**Files:**
- Create: `packages/contracts/src/groundly_contracts/acp.py`, `packages/contracts/src/groundly_contracts/sandbox.py`
- Move: `apps/cli/src/groundly_cli/skills/` to `packages/contracts/src/groundly_contracts/skills/`
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/cli/src/groundly_cli/skill.py`, `apps/cli/pyproject.toml` (add `groundly-contracts==2.0.0.dev0`), `tests/cli/test_skill.py` (its `_packaged` reads from `groundly_contracts`), `tests/cli/test_cli.py`, `tests/client/test_client.py` and `tests/server/test_system.py` (their `Status` fakes gain `bridge` and `sandbox`), `apps/server/src/groundly_server/modules/system/application.py`
- Test: `tests/contracts/test_run_contracts.py` (new), `tests/cli` (existing skill tests)

**Interfaces:**
- Produces in `groundly_contracts.sandbox`, all on the package's `_Strict` base:

```python
class SandboxSupport(_Strict):
    supported: bool
    cause: Annotated[str, Field(max_length=200)] | None

class SandboxHealth(_Strict):
    working: list[str]
    support: SandboxSupport

class LaunchRequest(_Strict):
    argv: Annotated[list[str], Field(min_length=1)]
    env: dict[str, str]     # a value may hold "{folder}"; the sandbox fills in the run's folder
    read: list[str]
    write: list[str]
    deny: list[str]

class Launched(_Strict):
    id: str
    folder: str   # the run's folder, its working directory
    socket: str   # folder + "/mcp.sock", the one unix socket it may connect to

class Stdin(_Strict):
    data: str

class Output(_Strict):
    next: int               # offset to ask for next
    data: str
    exit_code: int | None   # set once the process has exited and `data` is drained
```

- Produces in `groundly_contracts.sandbox`: `platform_support() -> SandboxSupport`, the one place that decides whether this platform has a sandbox. It is supported only on `darwin` with an executable `/usr/bin/sandbox-exec`; any other platform answers `supported=False` with a cause that names the platform ("agent runs need a sandbox, and Groundly has none for Linux yet").
- Produces in `groundly_contracts.acp`:

```python
Flow = Literal["map", "write", "grade"]
ToolState = Literal["started", "finished", "failed"]
ViolationCode = Literal["foreign_tool", "outside_scope"]

class Provider(_Strict):
    id: str
    label: str
    available: bool
    cause: Annotated[str, Field(max_length=200)] | None
    install_command: str | None

class Providers(_Strict):
    providers: list[Provider]

class Address(_Strict):
    url: str
    token: str

class BridgeRunRequest(_Strict):
    run_id: int
    agent: str
    skill: Literal["groundly-map", "groundly-questions", "groundly-grade"]
    prompt: Annotated[str, Field(max_length=2000)]
    tools: list[str]
    core: Address      # Core's /mcp URL and the run token
    sandbox: Address   # the Sandbox service
    deny: list[str]

class BridgeEvent(_Strict):
    seq: int
    type: Literal["started", "tool", "violation", "ended"]
    tool: str | None = None
    state: ToolState | None = None
    code: ViolationCode | None = None
    outcome: Literal["completed", "stopped", "failed", "violated"] | None = None
    cause: Annotated[str, Field(max_length=200)] | None = None
    summary: Annotated[str, Field(max_length=2000)] | None = None

class BridgeEvents(_Strict):
    events: list[BridgeEvent]

class BridgeHealth(_Strict):
    working: list[str]
```

- Produces in `groundly_contracts.api`:

```python
RunFlow = Literal["map", "write", "grade"]
Isolation = Literal["held", "foreign_tool", "outside_scope"]

class RunRequest(_Strict):
    flow: RunFlow
    topic_id: Annotated[int, Field(ge=1)] | None = None

class GateWrites(_Strict):
    maps: int = 0
    questions: int = 0
    rejected: int = 0
    reviews: int = 0

class RunStep(_Strict):
    tool: str
    state: Literal["started", "finished", "failed"]

class RunInfo(_Strict):
    flow: RunFlow
    topic_id: int | None
    agent: str
    gate_writes: GateWrites | None   # None until the run ends, and for a run a crashed Core left
    isolation: Isolation | None      # None in the same two cases

class RunDetail(RunInfo):
    steps: list[RunStep]
    summary: str | None

class AgentInfo(_Strict):
    id: str
    label: str
    available: bool
    cause: str | None
    install_command: str | None

class AgentList(_Strict):
    agents: list[AgentInfo]

class ServiceStatus(_Strict):
    state: Literal["stopped", "starting", "running", "not_answering"]
    cause: Annotated[str, Field(max_length=200)] | None
    memory_mb: int | None
    children_mb: int | None

class JobEvent(_Strict):
    id: int
    kind: Literal["index", "run"]
    subject: str
    state: JobState

class RunEvent(_Strict):
    id: int
    tool: str | None = None
    state: Literal["started", "finished", "failed"] | None = None
    summary: str | None = None
```

  `JobInfo.kind` becomes `Literal["index", "run"]` and gains `run: RunInfo | None = None`. `JobDetail` gains `run: RunDetail | None = None`. `Status` gains `bridge: ServiceStatus` and `sandbox: ServiceStatus`.
- Produces: `groundly_contracts.skills.skill_text(name: str) -> str`, which reads `skills/<name>/SKILL.md` through `importlib.resources`, and `SKILL_NAMES = ("groundly-map", "groundly-questions", "groundly-grade")`.

- [x] **Step 1: Write the failing tests** in `tests/contracts/test_run_contracts.py`:
  - `test_the_transport_models_refuse_unknown_fields`: an extra key fails for `LaunchRequest`, `BridgeRunRequest` and `BridgeEvent`.
  - `test_a_summary_longer_than_2000_characters_is_refused` and `test_a_cause_longer_than_200_characters_is_refused`.
  - `test_another_platform_has_no_sandbox_and_names_the_cause` (with `sys.platform` patched).
  - `test_a_run_request_needs_a_known_flow`: `{"flow": "remap"}` fails; `{"flow": "write", "topic_id": 0}` fails.
  - `test_every_packaged_skill_is_readable`: `skill_text(name)` for each of `SKILL_NAMES` starts with `---` and its front matter names that skill.
- [x] **Step 2: Run** `uv run --locked pytest tests/contracts/test_run_contracts.py -q`. Expected: import errors.
- [x] **Step 3: Implement.** Move the skill folders with `git mv`; the build backend ships every file inside a package folder, as it did in `apps/cli`. `git diff -M --stat --cached` must show the three `SKILL.md` files as renames with no changed line. `skill.py` installs from `importlib.resources.files("groundly_contracts") / "skills"`. In `GetStatusHandler`, fill the new `Status` fields with `ServiceStatus(state="stopped", cause=None, memory_mb=None, children_mb=None)` for now; Task 8 replaces that.
- [x] **Step 4: Regenerate** the OpenAPI document and the TypeScript types (Global Constraints), and update `packages/client` and the CLI only as far as the new required `Status` fields need.
- [x] **Step 5: Run** `uv run --locked pytest tests/contracts tests/cli tests/client tests/server tests/architecture -q` and `(cd apps/web && pnpm run check)`. Expected: pass.
- [x] **Step 6: Commit** `feat(contracts): add run, bridge and sandbox models and move the skills`.

### Task 2: The Sandbox service

**Files:**
- Create: `packages/telemetry/src/groundly_telemetry/service.py`, `services/sandbox/pyproject.toml`, `services/sandbox/src/groundly_sandbox/{__init__,__main__,app,policy}.py`, `services/sandbox/src/groundly_sandbox/py.typed`
- Modify: `services/rag/src/groundly_rag/{__main__,app,lifeline}.py` (use the shared helpers), `packages/telemetry/pyproject.toml` (add `psutil>=7`), `packages/telemetry/src/groundly_telemetry/sqlite.py` (the span attribute allowlist), `pyproject.toml` (workspace member, source, root dependency, import-linter `root_packages` and the first contract's top layer), `.github/workflows/ci.yml`, `uv.lock`
- Test: `tests/telemetry/test_service.py` (new), `tests/sandbox/test_policy.py`, `tests/sandbox/test_app.py`, `tests/sandbox/test_seatbelt.py` (all new)

**Interfaces:**
- Consumes: `groundly_contracts.sandbox` (Task 1).
- Produces in `groundly_telemetry.service`: `BearerToken(app, token: str, name: str)` (plain ASGI middleware that imports no web framework, 401 with `{"detail": f"missing or wrong {name} token"}`), `write_port(out_fd: int, port: int) -> None`, `exit_at_eof(stream, grace: float = 5) -> None` (its signature today; RAG's fetch process passes `grace`). They are RAG's own, moved. `groundly_rag.lifeline` keeps `parent_requests` and re-exports `exit_at_eof` with `from groundly_telemetry.service import exit_at_eof as exit_at_eof` (the form the edit hook's unused-import fix leaves alone), so every existing import of it still works, and `tests/rag/test_lifeline.py` stays. RAG's behavior and its 401 message ("missing or wrong RAG token") do not change.
- Produces in `groundly_telemetry.sqlite`: `ATTRIBUTES` gains the bounded names this phase's spans use, because the exporter drops every other key: `kind`, `flow`, `agent`, `isolation`, `maps`, `questions`, `rejected`, `reviews`, `run_id`, `sandbox_id`, `exit_code`. Spans set them through `traced()`, which adds the `groundly.` prefix.
- Produces in `groundly_sandbox.policy`:

```python
class Refused(ValueError): ...   # the message names the path and the rule

BASE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL", "TERM")

def check(request: LaunchRequest, home: Path, closed: Sequence[Path]) -> None: ...   # raises Refused
def environment(request: LaunchRequest, folder: Path) -> dict[str, str]: ...
def seatbelt_profile(request: LaunchRequest, home: Path, folder: Path) -> str: ...
```

- Produces in `groundly_sandbox.app`:

```python
Confine = Callable[[LaunchRequest, Path], list[str]]   # the argv to start; default wraps with sandbox-exec
def create_app(
    *,
    token: str,
    confine: Confine | None = None,
    supported: SandboxSupport | None = None,   # default: platform_support() (Task 1)
    home: Path | None = None,                  # the user's home folder; default Path.home()
    closed: Sequence[Path] = (),               # checked by `check`, then added to every launch's deny
) -> FastAPI: ...
```

  Routes: `GET /health` → `SandboxHealth`; `POST /sandboxes` (`LaunchRequest`) → `201` `Launched`, or `422` with the refusal, or `503` when unsupported; `POST /sandboxes/{id}/stdin` (`Stdin`) → `204`; `GET /sandboxes/{id}/stdout?after=<int>` → `Output`, answering as soon as there is output after `after` or the process has exited, and after 25 s otherwise; `DELETE /sandboxes/{id}` → `204`. An unknown id is `404`.
- Produces: `python -m groundly_sandbox`, started as RAG is: it binds `127.0.0.1` port 0, writes the port to stdout, takes its token from `GROUNDLY_SANDBOX_TOKEN` (removed from its environment before anything else runs), passes `closed=[groundly_contracts.runtime.home()]`, exits when its stdin closes, and kills every process tree it started when it exits. A confined process's stderr goes to `DEVNULL`: an agent's text is never stored. It sets up logging and tracing as RAG's entry point does (`setup_tracing("groundly-sandbox", home / "traces.db")`) and writes one span per launch with only `sandbox_id`, `count` (the allowances) and `exit_code`: no path, argv or environment.

**The policy.** `check` refuses a relative path as it was sent, then resolves every path with `Path.resolve()` and refuses: an allowance that is `/`, the user's home folder, or an ancestor of the home folder; an allowance that contains, or lies inside, a `closed` folder (the Groundly home); an `argv[0]` that is not absolute. A `deny` entry never refuses a launch: it is written last, so it wins over any allowance around it. `environment` is `BASE_ENV` copied from the service's own environment where set, then `request.env` with every `{folder}` in a value replaced by the run folder, then `TMPDIR=<folder>`; nothing else, and never a name starting with `GROUNDLY_`. The profile is this, with every path resolved and escaped (`\` and `"`), `deny` last so it wins:

```scheme
(version 1)
(allow default)
(deny file-read* file-write* (subpath "<home folder>") (subpath "/Volumes") (subpath "/Users/Shared"))
(deny file-read* file-write* (subpath "/private/tmp") (subpath "/private/var/tmp") (subpath "/private/var/folders"))
(allow file-read-metadata (literal "<each ancestor of an allowed path or of the run folder>") ...)
(allow file-read* (subpath "<each read and write path>") ...)
(allow file-write* (subpath "<each write path>") ...)
(allow file-read* file-write* (subpath "<run folder>"))
(deny file-read* file-write* (subpath "<each deny path>") ...)
(deny network-outbound (remote ip "localhost:*"))
(deny network-bind network-inbound (local ip "*:*"))
(deny network-outbound (remote unix-socket))
(allow network-outbound
  (remote unix-socket (path-literal "/private/var/run/mDNSResponder"))
  (remote unix-socket (path-literal "<run folder>/mcp.sock")))
```

A write path that is a file, not a folder, uses `(literal …)` plus a `(regex …)` for the same path with any suffix, because Claude rewrites `~/.claude.json` through temporary siblings. `policy.py` takes a `home` argument instead of reading the real one, so tests use a temporary home.

- [x] **Step 1: Write the failing tests.**
  - `tests/telemetry/test_service.py`: `test_a_request_without_the_token_is_refused_by_name`; `test_the_port_is_written_once_and_the_descriptor_closed`.
  - `tests/sandbox/test_policy.py`: `test_an_allowance_that_opens_the_home_is_refused` (parametrized: `/`, the home, its parent, a relative path, a path inside the Groundly home, a path that contains the Groundly home); `test_a_symlink_into_the_groundly_home_is_refused`; `test_a_denied_folder_inside_an_allowance_is_denied_and_not_refused`; `test_closed_folders_are_written_with_the_last_denials`; `test_a_folder_placeholder_in_the_environment_is_filled`; `test_a_linked_allowance_is_written_as_its_real_path` (Review Focus 2); `test_a_folder_name_cannot_add_a_rule` with a folder named `a"b) (allow default` and one with a backslash: the profile holds one escaped string and no extra rule (Review Focus 3); `test_denials_come_after_every_allowance`; `test_the_environment_is_built_from_the_allowlist`: `GROUNDLY_RAG_TOKEN`, `GROUNDLY_SANDBOX_TOKEN` and `ANTHROPIC_API_KEY` set in the service's environment are absent, `TMPDIR` is the run folder, and a `GROUNDLY_X` in `request.env` is refused.
  - `tests/sandbox/test_app.py`, with `confine=lambda request, folder: request.argv` and `supported=SandboxSupport(supported=True, cause=None)`: `test_a_launch_runs_in_its_own_folder_and_relays_stdio` (a Python one-liner that echoes stdin lines; `Output.next` advances and `exit_code` arrives after the last data); `test_stdout_waits_for_output`; `test_deleting_a_sandbox_kills_its_process_tree_and_removes_its_folder` (the command starts a grandchild that sleeps; neither pid is alive afterwards); `test_an_unsupported_platform_starts_nothing` (`503`, with the cause); `test_a_refused_launch_starts_nothing` (`422`); `test_every_route_needs_the_token`; `test_the_service_ends_its_children_when_it_exits`; `test_a_launch_span_is_stored_with_its_id_and_exit_code_and_no_path_argv_or_environment` (read back from `traces.db`); `test_a_childs_stderr_reaches_no_log`.
  - `tests/sandbox/test_seatbelt.py`, marked `slow` and macOS only, each starting `/bin/sh -c` through the real `create_app`, or `sys.executable -c` with the interpreter's `sys.prefix` and `sys.base_prefix` as read allowances (it lives in the closed home). The temp-folder rule already closes everything pytest creates, so each test is built to fail when its own rule is removed: `test_the_real_home_is_closed` (default `home`, started with `/bin/sh -c` and no allowance: `ls "$HOME"` fails and so does `touch` of a new file there; the test itself reads and writes nothing in the home); `test_a_denied_folder_inside_an_allowance_is_closed` (a read allowance on `<tmp>/open` and a `deny` of `<tmp>/open/course`: `open/a.txt` is read, `open/course/b.txt` is refused — the linked-folder rule); `test_another_runs_folder_is_closed`; `test_writing_outside_the_run_folder_is_refused`; `test_loopback_and_listening_are_refused` (a listener the test opened on `127.0.0.1` and on `::1` cannot be reached, and binding fails); `test_only_its_own_socket_can_be_connected` (the test listens on two unix sockets, the run's and another); `test_a_read_allowance_is_readable_and_not_writable`.
- [x] **Step 2: Run** `uv run --locked pytest tests/sandbox tests/telemetry -q`. Expected: import errors.
- [x] **Step 3: Implement** `service.py`, move RAG onto it, then the sandbox package. Stdout is read by a task into a buffer the long poll waits on. Killing reuses the approach of `_terminate_tree` in `apps/server/src/groundly_server/infra/supervisor.py` (the process is started with `start_new_session=True`).
- [x] **Step 4: Register the package.** Add `services/sandbox` to the workspace members, sources and root dependencies, `groundly_sandbox` to import-linter's `root_packages` and to the top layer of "The client and contracts are independent of their consumers", and `- { name: sandbox, src: services/sandbox, tests: tests/sandbox }` to the `py` matrix in `.github/workflows/ci.yml`. Run `uv lock`.
- [x] **Step 5: Run** `uv run --locked pytest tests/sandbox tests/telemetry tests/rag tests/architecture -m "not slow" -q`, and on macOS also `uv run --locked pytest tests/sandbox -m slow -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(sandbox): add the Sandbox service with the Seatbelt policy`.

### Task 3: The relay over a socket, and the fake agent

**Files:**
- Modify: `apps/mcp/src/groundly_mcp/__main__.py`
- Create: `tests/fake_agent.py`
- Modify: `pyproject.toml` (dev group: `agent-client-protocol==1.2.0rc1`), `uv.lock`
- Test: `tests/relay/test_relay_socket.py` (new), `tests/relay/test_fake_agent.py` (new)

**Interfaces:**
- Produces: with `GROUNDLY_MCP_SOCKET=<path>` in its environment, `python -m groundly_mcp` connects to `http://groundly.localhost/mcp` over that unix socket (`httpx2.AsyncHTTPTransport(uds=path)`, `trust_env=False`, the timeouts of `loopback_client`) and never reads `start.json`. Without the variable nothing changes.
- Produces: `tests/fake_agent.py`, run as `python tests/fake_agent.py`, an ACP v2 agent built on `acp.experimental.v2` (`v2.Agent`, `v2.run_agent`; read their signatures with `inspect`). It reads its script from the JSON file named by `FAKE_AGENT_SCRIPT`:

```json
{
  "protocol_version": 2,
  "mode_takes": true,
  "ignore_cancel": false,
  "steps": [
    {"call": "search", "arguments": {"subject": "apd", "query": "q"}},
    {"permission": "Bash"},
    {"tool_update": "Bash"},
    {"sleep": 30},
    {"print": "not json"},
    {"exit": 3}
  ],
  "stop_reason": "end_turn",
  "summary": "Stored 2 questions."
}
```

  Behavior: it answers `initialize` with `protocol_version`. Its session offers a `mode` config option that starts at `auto`; `session/set_config_option` changes it only when `mode_takes` is true. On `session/new` it starts the first stdio MCP server it was given and connects to it with `fastmcp.Client`. For a `call` step it sends a `tool_call_update` named `mcp__<server>__<tool>`, then, when its mode is `default`, a `session/request_permission` whose subject is that tool call; as Claude's adapter does, it names the call on that first update and in the permission subject, and leaves `name` out of every later update; it calls the tool only when `allow_once` is selected, writes the tool's JSON result to the file named by `FAKE_AGENT_RESULTS` (one line per call), and sends the final update. `permission` and `tool_update` send those messages for the named tool without calling anything. On `session/cancel` it stops and ends the turn with `cancelled`, unless `ignore_cancel` is true: then it goes on as if nothing came. After the steps it sends the summary as agent message chunks and a `state_update` of `idle` with `stop_reason`. It records the session's `system_prompt` text, `cwd`, MCP server names and every prompt it receives in the file named by `FAKE_AGENT_SEEN`.

- [x] **Step 1: Write the failing tests.**
  - `tests/relay/test_relay_socket.py`: `test_the_relay_reaches_a_server_on_a_unix_socket` (a FastMCP server with one tool served by uvicorn with `uds=`, the relay started as a subprocess over stdio); `test_without_the_variable_the_relay_reads_start_json`; `test_a_missing_socket_names_the_cause`.
  - `tests/relay/test_fake_agent.py`, driving the fake agent with `v2.connect_to_agent` over its stdio: `test_it_asks_before_a_call_only_in_default_mode`; `test_it_calls_the_relayed_tool_when_allowed_and_records_the_result`; `test_it_ends_the_turn_with_its_stop_reason`; `test_a_cancel_ends_the_turn_cancelled`.
- [x] **Step 2: Run** `uv run --locked pytest tests/relay -q`. Expected: the new tests fail, the old pass.
- [x] **Step 3: Implement** the relay change and the fake agent.
- [x] **Step 4: Run** `uv run --locked pytest tests/relay tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(mcp): let the relay connect over a unix socket; add the fake agent`.

### Task 4: The bridge service

**Files:**
- Create: `services/bridge/pyproject.toml`, `services/bridge/src/groundly_bridge/{__init__,__main__,app,profiles,session,forward}.py`, `services/bridge/src/groundly_bridge/py.typed`
- Modify: `pyproject.toml` (as Task 2 did, for `groundly_bridge`; remove the dev-group pin of Task 3, the bridge now depends on `agent-client-protocol==1.2.0rc1`), `.github/workflows/ci.yml` (`- { name: bridge, src: services/bridge, tests: tests/bridge }`), `uv.lock`
- Test: `tests/bridge/test_profiles.py`, `tests/bridge/test_session.py`, `tests/bridge/test_app.py` (all new)

**Interfaces:**
- Consumes: `groundly_contracts.acp`, `groundly_contracts.sandbox`, `skill_text` (Task 1); the sandbox routes (Task 2); the fake agent and `GROUNDLY_MCP_SOCKET` (Task 3).
- Produces in `groundly_bridge.profiles`:

```python
@dataclass(frozen=True)
class Launch:
    argv: tuple[str, ...]
    env: dict[str, str]          # a value may hold "{folder}"; the sandbox fills in the run's folder
    read: tuple[str, ...]
    write: tuple[str, ...]

@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    enforces_isolation: bool
    session_meta: dict[str, object]
    resolve: Callable[[str], Launch]     # takes PATH; raises Unavailable

class Unavailable(RuntimeError):
    def __init__(self, cause: str, install_command: str | None = None) -> None: ...

def claude_profile() -> Profile: ...
def provider(profile: Profile, path_env: str) -> Provider: ...
```

- Produces in `groundly_bridge.app`:

```python
def create_app(
    *,
    token: str,
    profiles: Sequence[Profile] | None = None,                               # default: (claude_profile(),)
    sandbox: Callable[[Address], httpx.AsyncClient] | None = None,           # default: a loopback client with the address's token, trust_env=False, timeout=httpx.Timeout(5, read=40)
    relay_argv: Sequence[str] | None = None,                                 # default: (sys.executable, "-m", "groundly_mcp")
    stop_grace: float = 5.0,                                                 # seconds between session/cancel and the kill
) -> FastAPI: ...
```

  Routes: `GET /health` → `BridgeHealth`; `GET /providers` → `Providers`; `POST /runs` (`BridgeRunRequest`) → `202`, or `409` for a `run_id` it already has, or `503` with the cause when the agent is unavailable; `GET /runs/{id}/events?after=<seq>` → `BridgeEvents`, answering as soon as an event with a higher `seq` exists and after 25 s otherwise; `POST /runs/{id}/stop` → `204`. A run's events stay readable for 60 s after `ended`. Token from `GROUNDLY_BRIDGE_TOKEN`; entry point `python -m groundly_bridge`, started as the sandbox is, with tracing as `groundly-bridge`. One span per run carries only `run_id`, `agent`, `outcome` and `isolation` (the violation code, or `held`): no prompt, agent text, tool argument, token or path.

**The Claude profile.**
- Binaries: `claude` and `claude-agent-acp` found with `shutil.which` on the given `PATH`, then resolved. `claude` must be a regular executable file. The adapter's resolved path must lie in an npm package whose `package.json` name is `@agentclientprotocol/claude-agent-acp` (port `_verify_npm_package` of v1). A missing `claude` gives the cause "Claude Code isn't installed"; a missing adapter gives "Claude Code is installed — it needs the claude-agent-acp adapter" with `install_command="npm install -g @agentclientprotocol/claude-agent-acp"`.
- `argv` is the adapter's resolved path. `env` is `{"CLAUDE_CODE_TMPDIR": "{folder}"}`, plus `CLAUDE_CONFIG_DIR` with its value when the bridge's own environment sets it, so a confined Claude looks in the same config folder the profile opened.
- `read`: the adapter's package root; the folder of the `node` that runs it (`shutil.which("node")` on the same `PATH`, resolved, two levels up); the resolved folder of the `claude` binary; the relay's Python (`sys.prefix`, `sys.base_prefix`, and for each of `groundly_mcp`, `groundly_client`, `groundly_contracts` the `sys.path` entry that holds it, `Path(importlib.util.find_spec(name).origin).parent.parent`, when that lies outside `sys.prefix` (in a development checkout this is `apps/mcp/src` and its like; Python lists that folder to find the package, so the package folder alone is not enough); never an import, because the bridge may not import `groundly_mcp`). The bridge's `pyproject.toml` depends on `groundly-mcp`, so the relay is installed beside it.
- `write` (read too): Claude's config folder, which is `$CLAUDE_CONFIG_DIR` or `~/.claude`, both the path and its resolved target; `~/.claude.json`; `~/Library/Keychains`.
- `session_meta`: `{"claudeCode": {"options": {"settingSources": [], "tools": [], "strictMcpConfig": True, "persistSession": False}}}`.
- `enforces_isolation=True`. `provider` and `POST /runs` reject a profile where it is false, with the cause "this agent's profile does not enforce isolation".

**A run**, in `session.py`:
1. Resolve the profile. Ask the sandbox to launch: `argv`, `env`, `read`, `write` from the `Launch`, and `deny` from the request.
2. Serve the forwarder on `Launched.socket` (below). Then connect `v2.connect_to_agent` to streams backed by the sandbox's `stdin` and `stdout` routes.
3. `initialize` with `protocol_version=2`. Another answer ends the run `failed` with the cause "the agent speaks ACP v<n> — update claude-agent-acp". The bridge remembers that cause for the adapter's resolved path: until the bridge restarts, `GET /providers` lists the agent unavailable with it and `POST /runs` answers `503`.
4. `new_session` with `cwd=Launched.folder`, one `StdioMcpServer` named `groundly` (`relay_argv`, env `GROUNDLY_MCP_SOCKET=Launched.socket`), `system_prompt=SystemPrompt(mode="append", content=[text of skill_text(request.skill)])`, `field_meta=profile.session_meta`.
5. `set_config_option(config_id="mode", value="default", type="id")`. If the returned `mode` option's current value is not `default`, the run ends `failed` with the cause "the agent did not accept the permission mode", and no prompt is sent.
6. Emit `started`, send the prompt, and follow updates until a `state_update` of `idle`.
7. The bridge keeps each tool call's name by `tool_call_id`. An update, or the `tool_call` of a permission request's `ToolCallPermissionSubjectVariant`, sets it only when `name` is in its `model_fields_set` and not `None`: Claude's adapter names a call on its first `tool_call_update` (which comes before the permission request) and in the permission subject, and leaves `name` out of every later update (seen with claude-agent-acp 0.115.1). A call is judged by its stored name: allowed when that is `mcp__groundly__<tool>` with `<tool>` in `request.tools`. A permission request for an allowed call is answered `RequestPermissionResponse(outcome=SelectedPermissionOutcomeVariant(outcome="selected", option_id=<the option whose kind is allow_once>))`. A call stored under any other name, a permission request for one, a permission request for an id with no stored name, and a permission request with no tool-call subject are each foreign: the request, where there is one, gets `cancelled`, a `violation` event with `foreign_tool` is emitted, and the run ends `violated`. An update for an id that has no name yet is kept and judged when its name arrives.
8. Each allowed tool call emits `tool` events that carry the bare Groundly tool name, the stored name with its `mcp__groundly__` prefix stripped (`search`, not `mcp__groundly__search`): `started` on its first update, `finished` or `failed` on its final status.
9. `stop_reason` `end_turn` ends `completed`; any other ends `failed` with the stop reason as cause. The summary is the text of the last agent message, cut to 2,000 characters.
10. `POST /runs/{id}/stop` sends `session/cancel`, waits up to `stop_grace` for the turn to end, then deletes the sandbox. The run ends `stopped`. Whichever of result, stop and violation comes first decides the outcome, and exactly one `ended` event is emitted.
11. Always, at the end: close the forwarder, delete the sandbox. An agent that exits, prints a line that is not JSON, or prints a line longer than 1 MiB ends the run `failed` with a fixed sentence as its cause ("the agent stopped unexpectedly", "the agent sent something that is not ACP"), never text the agent wrote, and other runs are untouched.

**The forwarder**, in `forward.py`: an HTTP server on the unix socket (uvicorn with `uds=`) that sends every request on to `request.core.url` with `Authorization: Bearer <token>` added, and streams the answer back. Use FastMCP's `create_proxy` over a `StreamableHttpTransport` with that header and `trust_env=False`, served with `http_app(path="/mcp")`, or a plain HTTP forwarder if that is simpler; either way nothing but `/mcp` is reachable. The token appears in no log line.

- [x] **Step 1: Write the failing tests.** `tests/bridge` builds the sandbox app in-process with the unconfined `confine` of Task 2's tests and passes `sandbox=lambda address: httpx.AsyncClient(transport=httpx.ASGITransport(sandbox_app), ...)`. Its fake profile is `Profile("fake", "Fake", True, {}, lambda path: Launch((sys.executable, str(<absolute path of tests/fake_agent.py>)), {...script variables...}, (), ()))`: a launch runs in its own folder, so a relative path would not be found. "Core" is a FastMCP server with tools `search` and `submit_tree` on a real loopback port that records each request's `Authorization` header.
  - `test_profiles.py`: `test_a_profile_lacking_isolation_enforcement_is_rejected`; `test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs` (a temporary `PATH` with a fake npm tree: a second version of the adapter and of `claude` installed elsewhere is accepted, a script named `claude-agent-acp` outside the package is rejected); `test_a_missing_adapter_names_its_install_command`; `test_the_allowances_are_real_paths_and_never_the_home`; `test_a_set_config_dir_is_opened_and_passed_on`.
  - `test_session.py`: `test_a_run_calls_an_allowed_tool_through_the_socket_with_the_token` (the header reached "Core", the agent never saw the token: it is in neither its environment nor its `FAKE_AGENT_SEEN` file); `test_the_skill_is_the_system_prompt_and_the_folder_is_the_cwd`; `test_another_protocol_version_fails_with_the_cause`; `test_no_prompt_is_sent_when_the_mode_does_not_take`; `test_a_call_keeps_its_name_when_later_updates_leave_it_out` (the fake agent's final update has no name: the run completes); `test_a_permission_request_for_a_call_with_no_name_is_foreign`; `test_a_foreign_permission_request_ends_the_run_at_once` and `test_a_foreign_tool_call_ends_the_run_at_once` (each: one `violation`, outcome `violated`, the later steps never run); `test_a_stop_after_the_result_ends_the_run_once` (stop sent while the last update is delivered: exactly one `ended`); `test_a_stop_kills_an_agent_that_ignores_cancel` (`stop_grace=0.2`); `test_a_refusal_or_token_limit_is_a_failure_with_its_cause`; `test_an_agent_that_prints_rubbish_or_dies_fails_only_its_run` (Review Focus 4: `print`, a 2 MiB line, `exit` during the handshake, while a second run completes); `test_the_socket_reaches_only_mcp`.
  - `test_app.py`: `test_an_agent_that_answered_another_version_is_listed_unavailable`; `test_a_runs_span_is_stored_with_its_run_id_agent_and_outcome_and_no_prompt_text_token_or_path` (read back from `traces.db`); `test_providers_lists_each_agent_with_its_cause`; `test_events_wait_and_resume_from_a_sequence`; `test_a_second_start_of_one_run_is_refused`; `test_every_route_needs_the_token`; `test_health_names_the_working_runs`.
- [x] **Step 2: Run** `uv run --locked pytest tests/bridge -q`. Expected: import errors.
- [x] **Step 3: Implement** the profiles, then the session, the forwarder and the app. Register the package as Step 4 of Task 2 did, and add an import-linter contract "Core imports no ACP SDK": type `forbidden`, source `groundly_server`, forbidden `acp`.
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge tests/relay tests/sandbox tests/architecture -m "not slow" -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(bridge): add the ACP v2 bridge with the Claude profile`.

### Task 5: Runs in the job lane

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/{domain,ports,application,adapters,__init__}.py`, `apps/server/src/groundly_server/hosts/api.py`, `tests/server/fakes.py`
- Test: `tests/server/test_run_lane.py` (new), `tests/server/test_jobs_store.py`, `tests/server/test_jobs_domain.py`

**Interfaces:**
- Produces in `jobs/domain.py`:

```python
MAX_WORKING_RUNS, MAX_WAITING_RUNS, RUN_LIMIT_SECONDS = 5, 10, 1200.0

class RunQueueFull(RuntimeError): ...        # "10 runs are already waiting — try again when one starts"
class DuplicateRun(RuntimeError):            # "job N is already doing this"
    job_id: int
class RunNotRetryable(RuntimeError): ...     # f"job {job_id} is an agent run — start it again from the page"

@dataclass(frozen=True)
class RunOutcome:
    state: Literal["succeeded", "failed", "cancelled"]
    error: str | None
    gate_writes: dict[str, int]              # maps, questions, rejected, reviews
    isolation: str                           # held, foreign_tool or outside_scope
```

  `Job.kind` becomes `Literal["index", "run"]`. `Job` gains `flow: str | None = None`, `topic_id: int | None = None`, `agent: str | None = None`, `gate_writes: dict[str, int] | None = None`, `isolation: str | None = None`, and `finish_run(self, now: str, outcome: RunOutcome) -> None`.
- Produces in `jobs/ports.py`:

```python
class RunExecutor(Protocol):
    async def run(self, job: Job, cancel: asyncio.Event) -> RunOutcome: ...
    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None: ...   # a working run's gate writes and isolation

class JobEvents(Protocol):
    async def changed(self, job: Job) -> None: ...   # called after every saved change and every recorded file
```

- Produces on `JobRunner`: the constructor gains `runs: RunExecutor | None = None`, `events: JobEvents | None = None`, `run_limit: float = RUN_LIMIT_SECONDS`; `async def enqueue_run(self, subject: str, flow: str, topic_id: int | None, agent: str) -> Job`; `def working(self) -> int` (jobs running in both lanes); `queued()` counts both lanes; `active(subject)` also reports the subject's run, working before waiting.
- Produces in `hosts/api.py`: `_job_info` and the job detail route no longer pass a job's fields straight through. For a run they build `run` (`RunInfo`, and `RunDetail` with no steps and no summary until Task 8) from the five new fields; for an index job `run` is `None`.
- `jobs.db` schema 4: columns `flow`, `topic_id`, `agent`, `gate_writes` (JSON), `isolation` on `jobs`, added in place as schemas 2 and 3 were.

**The lane.** All of it under the runner's one lock.
- `enqueue_run` raises `CoreStopping` once shutdown has begun, as `_enqueue` does, then `DuplicateRun` when a waiting or working run has the same flow, subject and topic, then `RunQueueFull` when 10 wait.
- A subject is busy when it has a working or queued index job, or a working run. After every enqueue, start, finish and cancel, the lane starts the oldest waiting runs whose subject is not busy while fewer than 5 work.
- Before the index worker starts a job whose subject has a working run, it waits for that run to finish before it takes the subject's admission or the lock: the run's own gate commits need that admission.
- A run that works longer than `run_limit` has its `cancel` event set and is recorded `failed` with the error "stopped after 20 minutes" (the number from the limit). The gate writes and the isolation come from the outcome the executor then returns; only the state and the error are replaced.
- A run that ends without ever starting (a waiting run cancelled, or recorded `interrupted` by `shutdown` or by the next start) is recorded with zero gate writes and isolation `held`. A run that was working when Core crashed is recorded `interrupted` by the next start with both left `NULL`: its counts are unknown.
- `cancel`: a waiting run is `cancelled` at once and leaves the queue. A working run becomes `cancelling`, its event is set, and it is recorded from the executor's outcome: `cancelled`, or what it had already become.
- `RetryJobHandler` checks the job's kind right after it loads the job, before the subject and the state: a run raises `RunNotRetryable`.
- An executor that raises records the run `failed`, as an index job is, with zero gate writes and `held`.
- `shutdown` records every unfinished run `interrupted`, as it does for index jobs. For a working run it reads `so_far` before it cancels the task, and stores those gate writes and that isolation with the state. When `so_far` gives nothing, the run is recorded with zero gate writes and `held`: only a crash leaves them `NULL`.
- A run has its own root span `job` with `job_id`, `subject`, `kind="run"`, `flow`, `agent`, linked to the request that queued it, with `outcome`, the four gate-write counts (`maps`, `questions`, `rejected`, `reviews`) and `isolation` set at the end.

- [x] **Step 1: Write the failing tests** in `tests/server/test_run_lane.py`, with an in-memory store and a fake `RunExecutor` whose runs the test finishes by hand:
  - `test_a_sixth_run_waits_while_five_work`; `test_an_eleventh_waiting_run_is_refused`.
  - `test_the_same_chore_twice_is_refused_with_the_first_jobs_id`, for a waiting and for a working run; a different topic or flow is accepted.
  - `test_two_clicks_at_once_queue_one_run` (Review Focus 1): two `enqueue_run` calls gathered together give one job and one `DuplicateRun`.
  - `test_an_index_job_waiting_for_a_run_leaves_the_subjects_admission_free`.
  - `test_two_runs_of_one_subject_never_work_together`; `test_a_run_waits_for_its_subjects_index_job`, queued and running; `test_an_index_job_waits_for_its_subjects_run`; `test_a_waiting_run_behind_a_blocked_one_starts_first`.
  - `test_cancelling_a_waiting_run_removes_it`; `test_cancelling_a_working_run_sets_its_event_and_records_cancelled`; `test_a_cancel_after_the_outcome_keeps_the_outcome`.
  - `test_a_run_over_its_limit_fails_with_that_cause_and_keeps_its_counts`, with `run_limit=0.05`.
  - `test_a_run_requested_while_stopping_is_refused`.
  - `test_retrying_a_run_is_refused_with_its_sentence`, for a failed run, a succeeded run and a run whose subject was removed.
  - In `tests/integration/test_jobs_http.py`: `test_a_run_job_is_served_with_its_run_object_and_an_index_job_without` (a run row saved straight through the app's `JobStore`).
  - `test_shutdown_records_working_runs_interrupted_with_their_counts`; `test_unfinished_runs_of_a_previous_core_are_interrupted_and_not_resumed` (the waiting one has zero counts, the working one has none).
  - `test_a_run_records_its_gate_writes_and_isolation`; `test_a_failing_executor_fails_only_its_run`.
  - `test_every_change_is_announced`, for both lanes, a recorded file included.
  - In `test_jobs_store.py`: `test_a_schema_3_database_is_upgraded_in_place_and_keeps_its_jobs`; `test_a_run_round_trips_with_its_fields`.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_run_lane.py tests/server/test_jobs_store.py -q`. Expected: fail on the missing names.
- [x] **Step 3: Implement.** Keep `JobRunner` the only writer of `jobs.db`. Update `InMemoryJobStore` in `tests/server/fakes.py`.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration tests/architecture -q`. Expected: pass. The existing index-lane tests change only where `tests/server/test_jobs_store.py` asserts schema version 3, which becomes 4.
- [x] **Step 5: Commit** `feat(jobs): add the run lane and schema 4`.

### Task 6: The `runs` module

**Files:**
- Create: `apps/server/src/groundly_server/modules/runs/{__init__,domain,application,ports}.py`
- Modify: `pyproject.toml` (add `groundly_server.modules.runs` to the "Core module layers" containers, and a "runs reaches other modules only through their package API" contract like its neighbors)
- Test: `tests/server/test_runs_domain.py`, `tests/server/test_run_tokens.py`, `tests/server/test_run_handlers.py` (all new)

**Interfaces:**
- Consumes: `Job`, `RunOutcome`, `DuplicateRun`, `RunQueueFull` (Task 5); `BridgeEvent`, `Provider`, `Flow` (Task 1); the messages of the other modules through their package APIs.
- Produces in `runs/domain.py`, importing nothing from another layer:

```python
TOOLS: dict[Flow, tuple[str, ...]]            # the Global Constraints table
SKILLS: dict[Flow, str]                       # map → groundly-map, write → groundly-questions, grade → groundly-grade
TARGET_QUESTIONS = 10
AGENT = "claude"

@dataclass(frozen=True)
class RunScope:
    job_id: int
    subject: str
    flow: Flow

def prompt(flow: Flow, subject: str, topic_id: int | None, big: bool) -> str: ...

class NotEligible(RuntimeError): ...          # the message is the cause
class InvalidRunRequest(ValueError): ...     # "write needs a topic", "only write takes a topic"
class NoAgent(RuntimeError):
    install_command: str | None
class UnknownRunTopic(LookupError): ...
class RunTokenRefused(PermissionError): ...   # "this run has ended"
class OutsideRunScope(PermissionError): ...   # "this run may not do that"
```

  `prompt` returns v1's text exactly (`_PAGE_RUN + template + _ENDING` from `d4cc0fb:groundly/web/runs.py`, with `_WRITE_LEAF`, `_WRITE_BIG`, `_GRADE`, `_MAP`). It takes the subject only as a validated `SubjectName` and the topic id only as an `int`.
- Produces in `runs/ports.py`:

```python
class RunJobs(Protocol):
    async def enqueue_run(self, subject: str, flow: str, topic_id: int | None, agent: str) -> Job: ...
    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...

class SubjectFacts(Protocol):
    def exists(self, subject: str) -> bool: ...
    async def indexed(self, subject: str) -> bool: ...            # has at least one indexed material
    async def mapped(self, subject: str) -> bool: ...
    async def topic(self, subject: str, topic_id: int) -> bool | None: ...   # None unknown, True when it has subtopics
    async def awaiting_review(self, subject: str) -> int: ...
    def closed_paths(self) -> list[str]: ...                      # the Groundly home and every linked folder of every subject

@dataclass(frozen=True)
class RunSpec:
    scope: RunScope
    skill: str
    prompt: str
    tools: tuple[str, ...]
    token: str
    deny: tuple[str, ...]

class AgentRun(Protocol):
    def events(self) -> AsyncIterator[BridgeEvent]: ...   # ends after `ended`
    async def stop(self) -> None: ...

class Agents(Protocol):
    async def providers(self) -> list[Provider]: ...
    def run(self, spec: RunSpec) -> AbstractAsyncContextManager[AgentRun]: ...

class SandboxSupport(Protocol):
    async def support(self) -> tuple[bool, str | None]: ...

class RunFeed(Protocol):
    async def step(self, job_id: int, tool: str, state: str) -> None: ...
    async def summary(self, job_id: int, text: str) -> None: ...
```

- Produces in `runs/application.py`:

```python
run_token: ContextVar[str | None]             # set by the MCP host for one request

class RunTokens:                              # one per Core, app scope
    def issue(self, scope: RunScope) -> str: ...
    def resolve(self, token: str) -> RunScope: ...          # raises RunTokenRefused
    def revoke(self, token: str) -> None: ...
    def tools(self, token: str) -> tuple[str, ...]: ...
    def violate(self, token: str, code: str) -> None: ...   # revokes, and wakes the run's handler
    def violated(self, token: str) -> asyncio.Event: ...
    def writes(self, token: str) -> dict[str, int]: ...     # still readable after revoke, until forgotten
    async def settled(self, token: str) -> None: ...        # returns once no message is in flight under the token
    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None: ...   # writes and isolation of a live run
    def forget(self, token: str) -> None: ...

class RunScopeBehavior: ...                   # a Mediary behavior
class RunLog: ...                             # steps and summaries in memory; implements RunFeed's storage side

@command
class RequestRun(Command[Job]):   subject: str; flow: Flow; topic_id: int | None
@command
class StartRun(Command[RunOutcome]):   job_id: int; subject: str; flow: Flow; topic_id: int | None; cancel: asyncio.Event
@query
class ListAgents(Query[list[Provider]]): ...
@query
class GetRunScope(Query[RunScope | None]): ...   # the scope of the current request's token, None without one
@query
class GetRunLog(Query[tuple[list[tuple[str, str]], str | None] | None]):   job_id: int
```

  `runs/__init__.py` exports `RequestRun`, `ListAgents`, `GetRunScope`, `GetRunLog`, `run_token`, `TOOLS`, the errors and `RunScope`. `StartRun` is not exported: only the composition root imports it, from `runs.application`.

**Rules.**
- `RunScopeBehavior` is registered for commands and queries only, never notifications. With no `run_token`, it calls `next()` and does nothing else. It counts each message in flight under a token, for `settled`. After its check it calls `next()` with `run_token` reset to `None` (except for `GetRunScope`, whose handler reads it), so only the message a tool sent is checked: what a handler sends or schedules inside it (a nested message, a service's idle timer and its `StopIdleWorker`) carries no token. With one, it resolves the scope (an unknown or revoked token raises `RunTokenRefused`), then allows a message only when its type is one that a tool of the flow dispatches in `hosts/mcp.py` and its subject is the scope's. `GetPage` carries a citation: its subject is the one in the `groundly://` URI. A citation that does not parse is not a violation: it goes on to the handler, which answers `InvalidCitation`. `GetRunScope` is always allowed. Anything else calls `violate(token, "outside_scope")` and raises `OutsideRunScope`. After a successful `SubmitTree`, `SubmitQuestions` or `ReviewAnswers` it adds to the token's writes: `maps` 1 when the tree was accepted, `questions` and `rejected` from the two lists of the result, `reviews` from the recorded ids.
- `RequestRun`, under the subject's admission: `SubjectNotFound` for an unknown subject; `InvalidRunRequest` when `write` has no topic or another flow has one; `UnknownRunTopic` when `write` names an unknown topic; `NotEligible` with "index the course first" or "this subject already has a map" for `map`, and "no answers await review" for `grade`; `NoAgent` when the sandbox is unsupported (its cause) or the `claude` provider is unavailable (its cause and install command); then `enqueue_run`.
- `StartRun`: the same eligibility checks again. A run that no longer passes returns `RunOutcome("failed", <the cause>, zero counts, "held")` and starts nothing; it never raises for that. Then issue a token and run the agent. It forwards each `tool` event to `RunFeed.step` and the `ended` summary to `RunFeed.summary`. It stops the agent when `cancel` is set or the token's `violated` event is set. It returns `succeeded` for `completed`; `cancelled` for `stopped` after a cancel; `failed` otherwise, with the cause; a violation from either side is `failed` with the error "the agent left its sandbox rules" and `isolation` set to the code. `gate_writes` is always the token's count, read after the token is revoked and `settled` has returned (waited for at most 5 s), so a gate call that was committing when the run stopped is counted. An error after the token was issued (a bridge that stops answering, an event that fails validation) is caught and returned as a `failed` outcome with a named cause, the token's count and its isolation, so stored questions are never reported as zero; `asyncio.CancelledError` is never caught. In a `finally`: stop the agent if it has not ended, revoke and forget the token.
- A violation is checked first: it wins over `completed` and over `stopped`, whichever the bridge reports.
- `ListAgents` asks the sandbox for its support and the bridge for its providers, which starts both services. When the sandbox is unsupported, every provider is returned unavailable with the sandbox's cause and no install command.
- `RunLog` keeps the last 50 steps and one summary per run, for unfinished runs and the last 10 that ended.

- [x] **Step 1: Write the failing tests.**
  - `test_runs_domain.py`: `test_each_flow_has_exactly_its_tools`; `test_no_flow_may_remove_questions_or_list_subjects`; `test_the_prompts_are_v1s_text` (each of the four compared with the literal from v1); `test_a_big_topic_gets_the_subtopic_prompt`.
  - `test_run_tokens.py`: `test_a_token_resolves_until_it_is_revoked`; `test_an_unknown_token_is_refused`; `test_a_message_of_the_flow_for_the_subject_passes`, parametrized over every tool of every flow; `test_another_subject_is_a_violation` and `test_a_tool_outside_the_flow_is_a_violation` (the token is revoked, `violated` is set, `OutsideRunScope` is raised, the handler was not called); `test_get_page_is_scoped_by_its_citation`; `test_a_malformed_citation_is_an_error_and_not_a_violation`; `test_get_run_scope_gives_the_tokens_scope_through_the_behavior`; `test_without_a_token_nothing_is_checked`; `test_what_a_checked_message_sends_or_schedules_carries_no_token` (a handler that sends a message of another flow and schedules a `call_later` callback that sends one: neither is refused); `test_gate_writes_are_counted_from_results` (an accepted tree, a rejected tree, a questions result with 3 accepted and 2 rejected, 4 reviews); `test_a_failed_gate_call_counts_nothing`; `test_the_token_is_in_no_error_message`.
  - `test_run_handlers.py`, with fakes for every port: `test_each_refusal_has_its_cause`, parametrized over the `RequestRun` rules; `test_a_request_queues_a_run_for_claude`; `test_a_run_that_no_longer_qualifies_fails_with_the_cause_and_starts_no_agent` (a map appeared; the topic was removed; nothing awaits review: a `failed` outcome whose error is the cause, nothing raised); `test_the_agent_gets_the_flows_skill_prompt_tools_and_closed_paths`; `test_a_completed_run_succeeds_with_its_counts`; `test_a_cancel_stops_the_agent_and_the_run_is_cancelled`; `test_a_bridge_violation_fails_the_run_as_foreign_tool`; `test_a_core_violation_stops_the_agent_and_fails_the_run_as_outside_scope`; `test_a_stop_racing_a_violation_keeps_the_gate_writes` (two questions counted, then a violation and a cancel together: `failed`, `outside_scope`, `questions == 2`); `test_a_gate_call_in_flight_at_the_stop_is_counted`; `test_so_far_gives_a_live_runs_counts`; `test_the_token_is_revoked_however_the_run_ends`, parametrized over completed, failed, cancelled, a raising bridge and task cancellation; `test_a_bridge_that_raises_after_gate_writes_fails_the_run_with_its_counts`; `test_agents_are_unavailable_with_the_sandboxes_cause_when_it_is_unsupported`; `test_only_the_last_50_steps_and_the_last_10_runs_are_kept`.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_runs_domain.py tests/server/test_run_tokens.py tests/server/test_run_handlers.py -q`. Expected: import errors.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(runs): add the chores, run tokens and the scope check`.

### Task 7: The token at `/mcp`, and first maps

**Files:**
- Modify: `apps/server/src/groundly_server/hosts/mcp.py`, `apps/server/src/groundly_server/modules/grounding/adapters/topics.py`, `apps/server/src/groundly_server/modules/grounding/ports.py` (or the file that declares `MapStore`), `apps/server/src/groundly_server/modules/grounding/application/topics.py`, `apps/server/src/groundly_server/modules/grounding/domain/topics.py` (the gate's reasons), `packages/contracts/src/groundly_contracts/api.py` (`RejectionReason` gains `"map_already_exists"`), `apps/server/src/groundly_server/container.py` (register `RunTokens`, `RunScopeBehavior`, `GetRunScope` only)
- Test: `tests/server/test_submit_tree.py`, `tests/integration/test_run_scope.py` (new)

**Interfaces:**
- Consumes: `run_token`, `RunTokens`, `RunScopeBehavior`, `GetRunScope`, `TOOLS` (Task 6).
- Produces: `SubmitTree` gains `first_map: bool = False`. With it true and a stored map, the handler returns a rejected `TreeResult` with one rejection, reason `map_already_exists`, empty `path`, and stores nothing. The handler answers that from its first read, before any retrieval. `MapStore.replace` gains `first_map: bool = False`, and `_replace` checks it against the stored map inside its own transaction, so a first map that loses a race gets the same `map_already_exists` rejection and never `MapChanged`. The `submit_tree` tool's parameters do not change.
- Produces in `hosts/mcp.py`: for a request with `Authorization: Bearer <token>` (read through `fastmcp.server.dependencies.get_http_request`), `run_token` is set for the dispatch, `tools/list` returns only the tools `GetRunScope` allows (a FastMCP middleware `on_list_tools`), and the `submit_tree` tool sends `SubmitTree(..., first_map=True)` when `GetRunScope` gives a `map` scope. `RunTokenRefused` and `OutsideRunScope` become tool errors with their own messages. A request with no such header behaves exactly as before.

- [x] **Step 1: Write the failing tests.**
  - `test_submit_tree.py`: `test_a_first_map_is_refused_when_a_map_exists`; `test_a_first_map_that_loses_the_race_gets_map_already_exists` (a map stored between the handler's read and `replace`); `test_a_first_map_is_stored_on_an_unmapped_subject`; `test_without_the_flag_a_second_tree_replaces_the_map`.
  - `tests/integration/test_run_scope.py`, with Core served on a real loopback port (build it as `tests/browser/conftest.py::site` does) and tokens issued straight from the app's `RunTokens`: `test_with_a_token_mcp_lists_exactly_the_flows_tools`, for each flow; `test_without_a_token_all_eleven_tools_are_listed`; `test_a_call_for_another_subject_is_refused_and_revokes_the_token`; `test_a_tool_outside_the_flow_is_refused_and_revokes_the_token`; `test_a_revoked_or_unknown_token_is_refused`; `test_a_map_token_on_a_mapped_subject_gets_map_already_exists` (a gate rejection: the token still resolves afterwards); `test_gate_writes_under_a_token_are_counted`; `test_a_search_under_a_token_leaves_the_idle_stop_unscoped` (a short RAG idle time: after a `search` under a token the worker idle-stops, the run is not ended as violated and the token still resolves); `test_the_token_is_in_no_span`.
- [x] **Step 2: Run** them. Expected: fail.
- [x] **Step 3: Implement.** Regenerate the OpenAPI document and the types for the new reason.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration tests/relay tests/security tests/architecture -q`. Expected: pass; the pinned tool surface is unchanged.
- [x] **Step 5: Commit** `feat(mcp): scope a run's token to its flow and subject`.

### Task 8: Services, routes and status

**Files:**
- Create: `apps/server/src/groundly_server/infra/bridge.py`, `apps/server/src/groundly_server/infra/sandbox.py`, `tests/runs.py`
- Modify: `apps/server/src/groundly_server/infra/workers.py`, `apps/server/src/groundly_server/{app,__main__,container}.py`, `apps/server/src/groundly_server/hosts/api.py`, `apps/server/src/groundly_server/modules/system/{application,ports}.py`, `apps/server/src/groundly_server/modules/subjects/{ports,application}.py`, `tooling/export_openapi.py` (its `build_app` call), `apps/server/pyproject.toml` if a dependency is missing, `tests/conftest.py`, `tests/browser/conftest.py`, `tests/cli/test_cli.py` and `tests/client/test_client.py` (their subject fakes gain `indexed` and `mapped`)
- Test: `tests/integration/test_runs.py` (new), `tests/server/test_system.py`, `tests/integration/test_core_process.py`

**Interfaces:**
- Consumes: everything of Tasks 1 to 7.
- Produces in `infra/workers.py`: `BridgeUnavailable`, `SandboxUnavailable` (pure exceptions, "the agent bridge isn't answering" and "the sandbox service isn't answering", each with the log path when a start failed).
- Produces: `bridge_supervisor(settings) -> Supervisor[BridgeHealth]` (`argv=[sys.executable, "-m", "groundly_bridge"]`, token env `GROUNDLY_BRIDGE_TOKEN`, log `logs/bridge.log`, `idle_seconds=300`) and `sandbox_supervisor(settings) -> Supervisor[SandboxHealth]` (`groundly_sandbox`, `GROUNDLY_SANDBOX_TOKEN`, `logs/sandbox.log`, 300). Both get `GROUNDLY_HOME` in their environment explicitly, as `infra/rag.py` gives it to RAG. Neither stops itself outside Mediary: `StopIdleWorker` gains `service: Literal["rag", "bridge", "sandbox"] = "rag"`, its handler stops that service if idle, and `build_app`'s lifespan sets each supervisor's `on_idle` to dispatch it, as it does for RAG today. `HttpBridge(bridge, sandbox, settings)` implements `Agents`: for a run it holds `bridge.use(f"run {job_id}")` and `sandbox.use(f"run {job_id}")` for the whole run, builds `BridgeRunRequest` with `core=Address(url=f"http://127.0.0.1:{settings.port}/mcp", token=spec.token)` and the sandbox's address read from its client's `base_url` and `Authorization` header, follows `GET /runs/{id}/events?after=` until `ended` (each long poll with `timeout=httpx.Timeout(5, read=40)`), and validates every event. `HttpBridge` and `HttpSandbox` send the trace context with `inject_headers`, as `infra/rag.py` does, and the bridge passes it on to the sandbox. A bridge that stops answering ends the stream with an `ended` event of outcome `failed` and the cause from `BridgeUnavailable`. `HttpSandbox(sandbox)` implements `SandboxSupport` from `GET /health`.
- Produces: `build_app(settings, worker, bridge, sandbox)`; `__main__` builds both supervisors and shuts them down with the RAG worker.
- Produces the routes:

| Route | Dispatches | Answers |
| --- | --- | --- |
| `POST /api/subjects/{subject}/runs` (`RunRequest`), page only (`_needs_origin`) | `RequestRun` | `202` `JobInfo` |
| `GET /api/runs/agents` | `ListAgents` | `AgentList` |

  Errors: `DuplicateRun` and `RunQueueFull` `409` (the duplicate's detail names the job id), `NotEligible` `409`, `InvalidRunRequest` `422`, `UnknownRunTopic` `404`, `BridgeUnavailable` and `SandboxUnavailable` `503`, `NoAgent` `503` with `detail` the cause and, when set, `install_command` beside it, `RunNotRetryable` `409`. `GET /api/jobs` and `GET /api/jobs/{id}` fill `run` for runs; the detail's steps and summary come from `GetRunLog`.
- Produces: `SubjectInfo` gains `indexed: bool` (at least one of its materials was indexed, the fact `SubjectFacts.indexed` uses) and `mapped: bool`, so the subject list can offer the map button. `subjects` gets it through its own port `MapPresence` (`async def mapped(self, subject: str) -> bool`), implemented in the composition root from grounding's map store. `GET /api/subjects` and the `list_subjects` tool both return it; the tool's parameters do not change.
- Produces: until Task 9, `RunFeed` is implemented by `RunLog` alone and `JobRunner` gets no `JobEvents`.
- Produces: on a platform with no sandbox (`platform_support()`, Task 1), `GetStatus` puts its cause in the sandbox's `cause` without starting anything, and `groundly status` prints it.
- Produces: `GetStatus` fills `bridge` and `sandbox` from the supervisors' state without starting them, with memory and children memory as RAG's are read, and counts jobs with `working()` and `queued()`.
- Produces in `tests/runs.py`: `async def run_core(tmp_path, cached_models, *, script: dict, confined: bool = False, read: Sequence[str] = ()) -> RunCore`, an async context manager giving `app`, `client`, `url`, `results` (the fake agent's recorded tool results) and `seen`. It serves Core with uvicorn on a free loopback port, with RAG in-process as `tests/conftest.py::core` does, and with the real bridge and sandbox apps in-process behind `FixedWorker`-style doubles: the sandbox with the unconfined `confine` and `supported=SandboxSupport(supported=True, cause=None)`, or, with `confined=True`, with its own defaults (the real Seatbelt wrapper and `platform_support()`) and `closed=[<the test's Groundly home>]`, the bridge with a fake profile like Task 4's whose id is `"claude"`, the agent Core asks for: `Profile("claude", "Fake Claude", True, {}, ...)`. The Groundly home is `tmp_path / "home"` and the linked course folder is `tmp_path / "courses" / <name>`, so the course's parent does not contain the home. The script, results and seen files live in `tmp_path / "agent"`, which the fake profile lists under `write` (never `tmp_path` itself: an allowance that contains the Groundly home is refused); its `read` is the relay's Python as the Claude profile computes it, the `tests` folder and the `read` argument. So the same profile works confined. Also `async def wait_job(...)` re-exported from `tests/conftest.py`.

- [x] **Step 1: Write the failing tests** in `tests/integration/test_runs.py`, each on an indexed fixture course:
  - `test_a_map_run_stores_a_map_through_the_gate`, `test_a_write_run_stores_questions_through_the_gate`, `test_a_grade_run_records_reviews` (each: the job ends `succeeded`, `run.gate_writes` matches what the fake agent's script submitted and what the subject now holds, `run.isolation == "held"`).
  - `test_each_refusal_answers_with_its_status_and_cause`, parametrized: unknown subject `404`, unknown topic `404`, `write` without a topic `422`, an unindexed subject `409`, a mapped subject `409`, nothing to review `409`, a duplicate `409` naming the job, Groundly stopping `503`, a bridge that cannot start `503`, no `Origin` header `403`, a non-JSON body `415`.
  - `test_no_agent_answers_503_with_the_cause`: an unsupported sandbox, and an unavailable provider with its install command; `GET /api/runs/agents` shows the same.
  - `test_a_map_run_whose_subject_got_a_map_while_it_waited_stores_nothing`.
  - `test_cancelling_a_working_run_ends_it_cancelled_and_leaves_no_agent` (the script sleeps; afterwards the fake agent's pid is gone).
  - `test_a_scope_violation_ends_the_run_and_keeps_earlier_writes` (the script stores questions, then calls `search` on another subject: `failed`, `isolation == "outside_scope"`, the questions are in the bank and counted).
  - `test_a_foreign_tool_ends_the_run_as_foreign_tool`.
  - `test_retrying_a_run_answers_409_with_its_sentence`.
  - `test_the_job_detail_carries_the_steps_and_the_summary`.
  - `test_a_subject_with_a_run_cannot_be_removed`.
  - `test_the_token_is_in_no_log_trace_or_jobs_row` (search `traces.db`, `jobs.db` as bytes and the captured log for the token `RunTokens` issued).
  - `test_a_finished_runs_span_carries_its_flow_agent_counts_and_isolation` (the `job` row of `traces.db`).
  - `test_no_span_of_a_run_carries_a_prompt_text_or_path`, in the style of `tests/security/test_trace_privacy.py`.
  - In `tests/server/test_system.py`: `test_status_shows_both_services_and_asking_starts_neither`; `test_status_names_the_cause_on_a_platform_with_no_sandbox`; `test_an_idle_bridge_and_sandbox_are_stopped_by_a_dispatched_command`; `test_job_counts_cover_both_lanes`.
  - `test_stopping_core_records_a_working_run_interrupted_and_leaves_no_agent`: leave `run_core` while the script sleeps; the fake agent's pid is gone, the row in `jobs.db` is `interrupted`, and a Core started on the same home lists it `interrupted` and starts nothing.
  - `test_the_subject_list_says_which_subjects_are_indexed_and_mapped` (a subject whose only file failed is not indexed).
  - In `tests/integration/test_core_process.py`: `test_stopping_core_leaves_no_service` (real processes: `GET /api/runs/agents` starts both services; after `groundly stop`, polling for up to 10 s, neither pid is alive: the stop returns before the services have ended).
- [x] **Step 2: Run** `uv run --locked pytest tests/integration/test_runs.py -q`. Expected: fail.
- [x] **Step 3: Implement.** The composition root holds `DispatchingRunExecutor`, beside `DispatchingExecutor`, which dispatches `StartRun` and answers `so_far` from `RunTokens`; the `SubjectFacts` adapter built from the other modules' stores and registry; and `JobRunner` built with the run executor. Update every `build_app(` and `providers(` call in the tests (about 15 files, among them the subprocess string in `tests/architecture/test_core_imports.py`, `tests/server/test_subject_catalog.py` and `tests/server/test_practice_tests.py`), the handlers `tests/server/test_subject_commands.py` builds by hand, and `tooling/export_openapi.py`: `tests/conftest.py::core` and `tests/browser/conftest.py::site` pass doubles whose sandbox reports unsupported, so existing tests see no agent.
- [x] **Step 4: Regenerate** the OpenAPI document and the types.
- [x] **Step 5: Run** `uv run --locked pytest tests/server tests/integration tests/security tests/relay tests/bridge tests/sandbox tests/cli tests/client tests/architecture -m "not slow" -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(server): start, stop and report agent runs`.

### Task 9: `GET /api/events`

**Files:**
- Create: `apps/server/src/groundly_server/infra/events.py`
- Modify: `apps/server/src/groundly_server/modules/system/{application,ports,__init__}.py`, `apps/server/src/groundly_server/modules/jobs/{application,__init__}.py`, `apps/server/src/groundly_server/modules/runs/{application,__init__}.py`, `apps/server/src/groundly_server/hosts/api.py`, `apps/server/src/groundly_server/container.py`, `apps/server/pyproject.toml` (`sse-starlette`), `uv.lock`
- Test: `tests/server/test_events.py` (new), `tests/integration/test_events.py` (new)

**Interfaces:**
- Consumes: `JobEvents` (Task 5), `RunFeed` (Task 6), `JobEvent`, `RunEvent` (Task 1).
- Produces: Mediary notifications `JobChanged(job_id, kind, subject, state)` in `jobs` and `RunStepped(job_id, tool, state)`, `RunSummarized(job_id, summary)` in `runs`, published by the composition root's implementations of `JobEvents` and `RunFeed` (which also write to `RunLog`).
- Produces in `infra/events.py`: `EventHub` with `publish(name: str, data: BaseModel) -> None`, which never blocks and never raises, and `subscribe() -> AsyncIterator[tuple[str, str]]` (event name, JSON). A subscriber whose queue of 256 is full is ended. The hub is subscribed to the three notifications.
- Produces: a stream query `FollowEvents` in `system`, answered from its port `EventFeed.subscribe()`, which the hub implements. `GET /api/events` dispatches it with `mediator.stream(...)` and returns an `EventSourceResponse` with a 15 s ping. Events are `job` (`JobEvent`) and `run` (`RunEvent`). Both models reach the OpenAPI document through the route's `responses=` (a `200` `text/event-stream` whose schema is `JobEvent | RunEvent`), since no route returns them, so their TypeScript types are generated.

- [x] **Step 1: Write the failing tests.**
  - `tests/server/test_events.py`: `test_every_subscriber_gets_every_event_in_order`; `test_a_subscriber_that_falls_256_behind_is_ended_and_others_are_not`; `test_publishing_with_no_subscriber_does_nothing`; `test_a_failing_subscriber_never_fails_a_job` (through `IsolatedPublish`).
  - `tests/integration/test_events.py`, on `run_core` (Task 8) with a real HTTP stream: `test_an_index_job_is_followed_from_queued_to_succeeded`; `test_a_run_reports_its_steps_and_its_summary`; `test_a_client_that_reconnects_reads_the_state_and_misses_nothing` (drop the stream mid-run, read `GET /api/jobs/{id}`, reconnect: state plus later events give the whole run); `test_the_stream_carries_no_token_prompt_or_path`; `test_a_foreign_origin_is_refused`.
- [x] **Step 2: Run** them. Expected: fail.
- [x] **Step 3: Implement.** Regenerate the OpenAPI document and the types.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(server): stream job and run events over /api/events`.

### Task 10: The client and the CLI

**Files:**
- Modify: `packages/client/src/groundly_client/` (the module that holds `jobs`, `cancel_job`, `retry_job`, `status`), `apps/cli/src/groundly_cli/app.py`
- Test: `tests/client`, `tests/cli` (extend the existing job and status tests)

**Interfaces:**
- Consumes: `JobInfo.run`, `Status.bridge`, `Status.sandbox` (Task 1); the `409` of a retried run (Task 8).
- Produces: `groundly jobs` prints a run as `<id>  <subject>  <state>  <flow> run`, followed by "topic N" for a write run, its counts when it ended ("8 questions, 2 rejected", "1 map", "5 reviews"), and its cause when it failed. It makes no per-job request for a run. `groundly jobs cancel` prints `job N cancelled` or `job N cancelling`. `groundly jobs retry N` on a run prints the server's sentence and exits 1. `groundly status` prints one line each for the bridge and the sandbox in the format of the RAG line, the sandbox line with its children's memory.

- [x] **Step 1: Write the failing tests:** `test_jobs_lists_a_run_with_its_flow_and_counts`; `test_retrying_a_run_prints_the_refusal_and_exits_1`; `test_cancelling_a_working_run_says_cancelling`; `test_status_shows_the_bridge_and_the_sandbox`; in `tests/client`, `test_a_run_job_round_trips`.
- [x] **Step 2: Run** `uv run --locked pytest tests/cli tests/client -q`. Expected: the new tests fail.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** it again, with `tests/architecture`. Expected: pass.
- [x] **Step 5: Commit** `feat(cli): show agent runs in jobs and status`.

### Task 11: The page follows events

**Files:**
- Create: `apps/web/src/lib/events/stream.ts`, `apps/web/src/lib/jobs/queries.ts`
- Modify: `apps/web/src/lib/jobs/JobsPanel.svelte`, `apps/web/src/routes/+layout.svelte`
- Test: `tests/browser/test_jobs_panel.py` (new)

**Interfaces:**
- Consumes: `GET /api/events`, `JobEvent`, `RunEvent` (Task 9); `JobInfo.run` (Task 1).
- Produces in `stream.ts`: `followEvents(client: QueryClient): () => void`, started once in the root layout. It opens one `EventSource` on `/api/events`. On a `job` event it invalidates `["jobs"]` with `exact: true` (a prefix match would also re-read every open job detail) and `["jobs", id]`, at most once a second for each key (the last event in a second still causes one read), and, when the state is a finished one, `["subjects"]` and every query whose key has that subject second (`["tree", s]`, `["progress", s]`, `["outline", s]`, `["attempt", s, id]`: a predicate on `queryKey[1]`, not a prefix). On a `run` event it writes the step or the summary into the cached `["jobs", id]` detail. On every `open`, the first included, it invalidates every query whose key starts with `"jobs"`, so a change between the page's first read and the stream is not missed. It exports `runWords(tool: string, state: string): string`, the page's sentence for a step, with a fallback for an unknown tool.
- Produces in `lib/jobs/queries.ts`: `jobsQuery()` and `jobQuery(id: number)`, the query options for `["jobs"]` (`GET /api/jobs`) and `["jobs", id]` (`GET /api/jobs/{id}`), with no `refetchInterval`. `JobsPanel` uses them, and so does everything else that reads jobs.
- Produces: the jobs panel has no `refetchInterval`. It lists a run with its flow in words and its counts, offers **Stop** or **Remove** for a run and no **Retry**.

- [x] **Step 1: Write the failing tests.**
  - `tests/browser/test_jobs_panel.py`, on the `site` fixture: `test_the_panel_follows_an_index_job_without_polling` (count the requests to `/api/jobs` during a job that records 30 files: fewer than 10, and none in the 3 s after the panel shows it finished); `test_a_job_started_from_the_cli_appears`; `test_the_panel_recovers_after_core_restarts` (Review Focus 5: stop Core mid-job, start it on the same port and home: the job shows interrupted, not running); `test_a_finished_index_job_refreshes_the_subjects_files`. The page has no unit-test runner and this task adds none.
- [x] **Step 2: Run** `uv run --locked pytest tests/browser/test_jobs_panel.py -q`. Expected: fail.
- [x] **Step 3: Implement,** then lint, check and build (Global Constraints).
- [x] **Step 4: Run** `uv run --locked pytest tests/browser tests/integration/test_page.py -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(web): follow /api/events instead of polling jobs`.

### Task 12: The buttons and the run strip

**Files:**
- Create: `apps/web/src/lib/runs/RunButton.svelte`, `apps/web/src/lib/runs/queries.ts` (the agents query and the start mutation), `apps/web/src/lib/runs/visit.svelte.ts`
- Modify: `apps/web/src/routes/+layout.svelte`, `apps/web/src/lib/subjects/SubjectList.svelte`, `apps/web/src/routes/s/[subject]/+page.svelte`, `apps/web/src/lib/map/TopicPanel.svelte`, `apps/web/src/routes/s/[subject]/attempts/[id]/+page.svelte`, `tests/browser/conftest.py`
- Test: `tests/browser/test_runs.py` (new)

**Interfaces:**
- Consumes: `POST /api/subjects/{subject}/runs`, `GET /api/runs/agents`, the job routes (Task 8); `followEvents`, `runWords`, `jobsQuery`, `jobQuery` (Task 11); `run_core` (Task 8).
- Produces: `RunButton` with props `subject: string`, `flow: "map" | "write" | "grade"`, `topicId?: number`, `offer: boolean` (the place's own condition), `label: string`, `sentence?: string` (what to tell the agent, shown where runs can't start; with none, nothing is shown there).

**Behavior.**
- It looks for its run first: it observes `jobsQuery()` with `createQuery`, so the list is fetched on every page that shows a `RunButton`, and takes the newest job of kind `run` with its subject, flow and topic. A waiting, working or cancelling run, or one that ended since this route was entered, shows its strip whatever `offer` and the agents say. That time is one value for the whole page, a `$state` rune in `lib/runs/visit.svelte.ts` that the root layout sets when it loads and in `beforeNavigate`, so it is already new when the next page's components read it; it is not taken when a `RunButton` mounts: closing and reopening a topic's panel keeps its ended strip. For that run it also observes `jobQuery(id)`, the job detail, where the steps and the summary are.
- With no such run and `offer` false, it shows nothing and asks nothing.
- With no such run and `offer` true, it asks `GET /api/runs/agents` (`staleTime` 60 s). While that loads it shows nothing. With an available agent it shows the button. With none, or when the request fails: if it has a `sentence`, the sentence as today, then one line with the cause (the agent's cause, or the failed request's `detail`, or `UNREACHABLE` from `lib/api/client.ts` when it has none), then the install command in `<code>` when there is one; with no `sentence`, nothing.
- Waiting: "Waiting" and **Remove**. Working: "Working", the latest step in `runWords`, and **Stop**. Cancelling: "Stopping". Both buttons post the job's cancel route.
- Ended, for every ended state: one outcome line, then Core's counts for the run's flow in words, zeros included, when the job has them (`gate_writes` is `null` only for a run a crashed Core left, and then no count is shown) ("Stored 8 questions, 2 rejected"; "Stored the map" or "Stored no map"; "Reviewed 5 answers"), then the agent's summary when there is one, then, when `offer` is true, what the no-run case shows, asking the agents query as that case does: the button if an agent is available, else the sentence, the cause and the install command. The outcome line is "Done" for succeeded, the job's error for failed, "Stopped" for cancelled, and "Groundly stopped before this finished." for interrupted.
- A refusal of the start request shows its `detail` beside the button.
- The strip is `role="status"` with `aria-live="polite"`. Every text from the agent or the server is rendered as text, never as HTML.
- Where it goes. Each place mounts one `RunButton` always and passes its condition as `offer`:
  - **Create topic map** in each row of `SubjectList`: `offer` is `indexed && !mapped`, no `sentence`.
  - **Create topic map** on the subject page, above the map and mounted whatever the map holds: `offer` is `indexed === true` (from the `["subjects"]` query) and `tree.data !== undefined` with no topic in it, false while either still loads or has failed, so a map made in chat hides the button as soon as the page refetches its tree; the page's `refresh()` also refetches `["subjects"]`; `sentence` is today's "Tell your agent: map my <subject> course" lines with the skill hint. The page's own "No map yet" box shows, as today, when `tree.data` has no topic, until `["subjects"]` answers `indexed: true` for the subject; so it stays for a subject with nothing indexed, and while that answer is unknown.
  - **Write questions**, or **Write more questions** when the topic has questions, once in `TopicPanel`, after the block that holds either **Start test** or the "Tell your agent: write questions on" sentence: `offer` is true. That sentence moves into its `sentence`, passed only when the topic has no usable question.
  - **Grade now** in the result page's score section: `offer` is `(progress.data?.awaiting_review ?? 0) > 0 || data.score.awaiting > 0`, with `progress` from `GET /api/subjects/{subject}/progress`, which the page's `refresh()` also refetches. The "This score is provisional" note stays as it is, for this attempt; its "Tell your agent: grade my test" part moves into `sentence`, passed only while `data.score.awaiting > 0`.
- `tests/browser/conftest.py` gains a `run_site` fixture built on `run_core`, taking the fake agent's script from a marker or parameter. The existing `site` keeps its unsupported sandbox.

- [x] **Step 1: Write the failing tests** in `tests/browser/test_runs.py`:
  - `test_create_topic_map_runs_and_the_map_appears_without_a_reload`.
  - `test_write_questions_shows_waiting_working_a_step_and_the_counts`, with a script that sleeps between calls; the question count on the map changes without a reload.
  - `test_grade_now_reviews_the_answers_and_the_score_stops_being_provisional`.
  - `test_stop_and_remove_work_by_keyboard`: five sleeping runs on other subjects make this one wait; Tab and Enter on **Remove**; then a working run is stopped with the keyboard and the strip says "Stopped".
  - `test_a_second_click_is_refused_with_the_first_jobs_cause`.
  - `test_the_end_of_a_map_run_stays_beside_the_new_map`: after the map appears, the strip still shows "Stored the map" and the summary, and no button.
  - `test_a_strip_survives_the_agent_becoming_unavailable`: while a run works, `/api/runs/agents` starts answering unavailable; the strip stays.
  - `test_no_place_asks_for_agents_while_it_offers_nothing`: a subject list of mapped subjects makes no request to `/api/runs/agents`.
  - `test_a_failed_run_still_shows_its_counts_and_summary`: the script stores two questions, then calls a tool outside its flow.
  - `test_a_run_that_stored_nothing_says_so`: "Stored 0 questions, 0 rejected".
  - `test_an_ended_strip_survives_closing_and_reopening_the_topic_panel`.
  - `test_a_mapped_subject_never_flashes_the_map_button`: with the tree request held back, no **Create topic map** and no request to `/api/runs/agents`.
  - `test_a_map_made_outside_the_page_hides_the_button_on_focus`: store a map through `/mcp`, focus the window; the map shows and **Create topic map** is gone.
  - `test_grade_now_shows_for_another_attempts_answers`: this attempt has nothing awaiting, another one of the subject has.
  - `test_where_runs_cant_start_the_sentence_and_the_cause_are_shown`, on `site`: no button on any of the four places; the sentence and the cause are there on the subject page, the topic panel and the result page, which have a sentence today, and nothing is added to the subject list, which has none; a subject with nothing indexed keeps its "No map yet" box unchanged; a failed agents request shows its `detail` as the cause; with an unavailable provider the install command is shown.
  - `test_a_summary_with_markup_is_shown_as_text`: the script's summary is `<img src=x onerror=alert(1)><b>done</b>`; the page shows those characters and has no `img` or `b` element inside the strip.
  - `test_the_strip_is_announced_politely`.
  - `test_every_step_has_plain_words`: a script that calls every tool of its flow, for each flow; the strip never shows a raw tool name. A tool name the page does not know still gets a sentence.
- [x] **Step 2: Run** `uv run --locked pytest tests/browser/test_runs.py -q`. Expected: fail.
- [x] **Step 3: Implement,** then lint, check and build.
- [x] **Step 4: Run** `uv run --locked pytest tests/browser tests/integration/test_page.py -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(web): start agent runs from the page`.

### Task 13: A confined run, end to end

**Files:**
- Test: `tests/e2e/test_confined_run.py` (new)
- Modify: `tests/fake_agent.py` (steps `read`, `listdir`, `connect`, `env`), `tests/runs.py` only if the real `confine` needs a parameter the helper lacks

**Interfaces:**
- Consumes: `run_core(..., confined=True)` (Task 8); the fake agent (Task 3).

- [x] **Step 1: Write the tests,** all marked `slow` and macOS only. `run_core`'s fake profile already opens what a confined fake agent needs: the relay's Python, the `tests` folder and its own script-and-results folder.
  - `test_the_fake_agent_completes_a_write_run_confined`: questions are stored through the relay and the socket, and the job shows the counts.
  - `test_a_confined_agent_cannot_read_the_groundly_home_or_a_linked_folder`: a script step that tries to read `GROUNDLY_HOME/jobs.db` and a file of the linked course folder records two refusals in its results file, and a `{"listdir": "<the real home folder>"}` step records a third. The test passes `read=[<the course folder's parent>]`, so only Core's last denials close the course folder. Add `{"read": "<path>"}` and `{"listdir": "<path>"}` steps to the fake agent for this.
  - `test_a_confined_agent_cannot_reach_core_on_loopback`: a `{"connect": "127.0.0.1:<Core's port>"}` step is refused, while its MCP calls through the socket work.
  - `test_a_confined_agent_has_no_service_token_in_its_environment`: a `{"env": true}` step records the names of its environment variables; none starts with `GROUNDLY_` except `GROUNDLY_MCP_SOCKET` in the relay's own.
  - `test_stopping_a_confined_run_leaves_no_process_and_no_folder`.
- [x] **Step 2: Run** on macOS `uv run --locked pytest tests/e2e/test_confined_run.py -m slow -q`. Expected: pass, or a failure that shows a gap in the profile or the allowances. Fix the gap in `groundly_sandbox.policy` or `groundly_bridge.profiles` with a test beside it in `tests/sandbox` or `tests/bridge`.
- [x] **Step 3: Gate.** If this task runs on another platform than macOS, stop and report that it needs a macOS host: these tests are the phase's proof of confinement and cannot be skipped.
- [x] **Step 4: Run** `uv run --locked pytest tests/sandbox tests/bridge tests/e2e -q` and `uv run --locked pytest -m slow tests/sandbox tests/e2e/test_confined_run.py -q`. Expected: pass.
- [x] **Step 5: Commit** `test(e2e): prove a confined run on macOS`.

### Task 14: Parity, the documents and the whole suite

**Files:**
- Modify: `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `tests/architecture/test_parity_matrix.py`, `README.md` if it describes the page's buttons or `groundly status`
- Test: `tests/architecture`

- [x] **Step 1: Parity.** Mark these rows `redesigned` and list their v2 tests, keeping phase `8` and the decisions already written: `POST /api/subjects/{subject}/runs`, `GET /api/runs`, `POST /api/runs/queue/remove`, `POST /api/runs/stop`, `GET /api/runs/stream`, `Run queue`. Leave `POST /api/runs/refresh` and `Agent switcher` `pending`. Add `test_phase_eight_a_capabilities_name_v2_tests` beside `test_phase_seven_capabilities_name_v2_tests`, for those six rows.
- [x] **Step 2: The five high-risk tests.** Check that each exists under the name this plan gave it, and add a comment line above each naming the v1 test it ports:

| v1 test | v2 test |
| --- | --- |
| `test_stop_race_after_result_emits_single_done_and_sentinel` | `tests/bridge/test_session.py::test_a_stop_after_the_result_ends_the_run_once` |
| `test_runner_stop_and_isolation_abort_race_preserve_confirmed_gate_writes` | `tests/server/test_run_handlers.py::test_a_stop_racing_a_violation_keeps_the_gate_writes` |
| `test_profile_lacking_isolation_enforcement_is_rejected` | `tests/bridge/test_profiles.py::test_a_profile_lacking_isolation_enforcement_is_rejected` |
| `test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs` | `tests/bridge/test_profiles.py::test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs` |
| `test_runner_aborts_immediately_on_audit_violation_and_separates_isolation` | `tests/bridge/test_session.py::test_a_foreign_tool_call_ends_the_run_at_once` |

- [x] **Step 3: The documents.** In the architecture spec, move the 8a row from "Order of the remaining phases" to a "Merged from Phase 8" table in the style of "Merged from Phase 6", with what was delivered. In the architecture map, mark the 8a parts built (`:::built` in the diagrams, the tables unchanged).
- [x] **Step 4: Acceptance.** Go through the spec's acceptance list 1 to 43 and write, in the commit message body, the test that proves each number. A number with no test is a gap: write the test in the task's own folder before committing.
- [x] **Step 5: Run the whole suite:** `uv sync --locked`, `uv run --locked pytest -m "not slow" -q` (with `tests/integration/test_models.py` in the foreground), on macOS `uv run --locked pytest -m slow tests/sandbox tests/e2e/test_confined_run.py -q`, then the four checks of the Global Constraints over the whole workspace, `uv run --locked ruff format --check .`, and the web checks. Expected: all pass, and `git status` shows no generated file out of date.
- [x] **Step 6: Commit** `docs(8a): record agent runs as delivered`.
