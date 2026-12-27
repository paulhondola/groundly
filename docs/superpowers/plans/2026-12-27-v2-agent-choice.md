# `agent-choice` — Pick the agent, model and effort before a run Implementation Plan

Run with `/deliver`.

**Goal:** Beside every button that starts a run, the student picks the agent, its model and its effort from what the agent itself offers, and a run no longer holds its course while the agent service starts.

**Architecture:** The bridge gains a reading: it launches the agent in the sandbox without a token, a Groundly tool or a prompt, and returns its models with the efforts of each. Core holds that list in memory, one shared reading per agent, checks a choice against it at the click and stores the choice with the job. At the start the bridge sets the model, the effort and the permission mode, and sends the prompt only when the agent has confirmed all three. The page has one picker inside `RunButton`, and the strip and Activity name the choice from the job alone.

**Tech Stack:** Python ≥3.11 and <3.15, uv, `agent-client-protocol==1.2.0rc1`, FastAPI, Mediary, Dishka, SQLAlchemy on SQLite, Pydantic, SvelteKit, Svelte 5, TanStack Query, pytest, Playwright for Python. No new dependency.

**Spec:** [Agents design](../specs/2026-12-27-v2-agents-design.md), "Choosing an agent" · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `agent-choice`, [#115](https://github.com/paulhondola/groundly/issues/115)

**Shared code:** `apps/server/src/groundly_server/hosts/api.py` `_STATUS`, `apps/server/src/groundly_server/container.py` `CoreProvider` and `_register` with `index-presets`; `agent-choice` lands second

**Approved runs:** Task 5: Create topic map over HTTP with Sonnet, at most 2 runs · Task 8: Create topic map on the page with Sonnet, at most 2 runs

**Paul's part:** the spec's item 50, a judgment before the merge: whether the picker reads well and stays out of the way of starting a run. It is not a task. Task 8 prepares it.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec's sections "Choosing an agent", "What holds between the cards" and "Interfaces" first. The corrected bridge routes in the Agents spec, the architecture spec and the architecture map were committed with this plan.
- Build only items 1 to 13. Not in this card: item 44 (a choice per course or chore), Codex, the limit, live text.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- No test starts a real agent or uses the network.
- What an agent writes (ids, labels) is data: cut to 100 characters, a text node on the page and never `{@html}`, and never in a span, a log line or an exception that is logged. Error text from an agent never reaches a cause.
- The sandbox's token and a run's token never stand in a URL.
- A control is tested by what the fake agent or the sandbox service received, not by what was meant to be sent.
- Core never reads a list at start-up, on a timer, for a run with the defaults, or while a queued run starts.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/ui && pnpm run gen:api)`, and commits `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts` with it. If `apps/ui/node_modules` is missing, run `(cd apps/ui && pnpm install --frozen-lockfile)`.
- A change under `apps/ui` also runs `(cd apps/ui && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. Browser tests load that build.
- A test named in `docs/v2/parity.md` that is renamed or removed changes that file in the same commit.
- A task that changes behavior an existing test pins changes that test in the same commit. If a test this plan doesn't name fails because it asserts the old behavior, change it too and say so in the task's note.
- Each task ends green on the tests in its run step and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the new test and saw it fail for the stated reason.

## Review Focus

1. An adapter that offers no model option at all, such as an older one. The picker offers "Agent's default" alone, and a default run starts (Tasks 3 and 5).
2. The browser's storage is refused, or holds text that isn't a choice. The picker shows the default and works until the reload (Task 5).
3. The tab that caused a reading is closed. The reading ends normally and a second tab waiting for it gets the list (Task 4).
4. Escape in the picker inside the topic panel, wide or as a phone's sheet. Only the picker closes (Task 5).
5. An adapter that accepts a model it doesn't know by falling back to another. The run fails naming the model, before the prompt (Task 2).

## File map

`S/` is `apps/server/src/groundly_server/`, `B/` is `services/bridge/src/groundly_bridge/`, `C/` is `packages/contracts/src/groundly_contracts/`, `W/` is `apps/ui/src/`.

| Path | Holds |
| --- | --- |
| `C/acp.py` | `Option`, `ModelOption`, `AgentOptions`, `OptionsRequest`; the choice on `BridgeRunRequest`; `Provider.install` |
| `C/api.py` | The choice on `RunRequest` and `RunInfo` |
| `B/session.py` | Sets and confirms the choice; the launch, delete and cause helpers a reading shares |
| `B/options.py` (new) | A reading: what the agent offers, cut and checked |
| `B/app.py`, `B/profiles.py` | The route, its 30 seconds, the stop; the install key |
| `S/infra/bridge.py` | Core's side of the reading |
| `S/modules/runs/` | `OptionLists`, `GetAgentOptions`, the split check, the request in two admissions |
| `S/modules/jobs/` | Three columns, `enqueue_run` |
| `S/hosts/api.py`, `S/container.py` | The route, the request's fields, the codes, the wiring |
| `W/lib/runs/choice.svelte.ts`, `W/lib/runs/AgentPicker.svelte` (new) | The remembered choice; the picker |
| `W/lib/runs/RunButton.svelte`, `W/lib/runs/queries.ts`, `W/lib/runs/RunStrip.svelte`, `W/lib/jobs/` | Where it stands, what it reads, who ran |
| `tests/fake_agent.py`, `tests/runs.py`, `tests/worker.py` | Models, a record of every option set, the launches, a service that can be held |

## Where each Must criterion is proven

| Criterion | Task | Criterion | Task | Criterion | Task |
| --- | --- | --- | --- | --- | --- |
| 1 | 2, 4 | 6 | 4 | 11 | 1 |
| 2 | 4 | 7 | 3, 4, 5 | 12 | 5, 8 |
| 3 | 4 | 8 | 5 | 13 | 7 |
| 4 | 2, 4 | 9 | 5 | | |
| 5 | 4, 6 | 10 | 3, 4, 5, 6 | | |

---

### Task 1: The contracts and the job's columns

**Files:**
- Modify: `C/acp.py`, `C/api.py` (`RunInfo`), `S/modules/jobs/domain.py` (`Job`), `S/modules/jobs/adapters.py` (`SCHEMA_VERSION`, `jobs_table`, `SqlJobStore._engine`), `S/modules/jobs/application.py` (`JobRunner.enqueue_run`), `S/modules/runs/ports.py` (`RunJobs.enqueue_run`), `S/hosts/api.py` (`_RUN_FIELDS`, `agents`)
- Test: `tests/contracts/test_run_contracts.py`, `tests/server/test_jobs_store.py`, `tests/server/test_run_lane.py`

**Interfaces:**
- Produces, in `C/acp.py`, all `_Strict`:
  - `Option`: `id: str`, `label: str`, each 1 to 100 characters
  - `ModelOption(Option)`: `efforts: list[Option]`, at most 20
  - `AgentOptions`: `efforts: list[Option]`, at most 20, those of the agent's default model; `models: list[ModelOption]`, at most 50
  - `OptionsRequest`: `sandbox: Address`, `deny: list[str]`
  - `Provider.install: str | None = None`; `BridgeRunRequest.model: Option | None = None` and `effort: str | None = None` (1 to 100 characters)
- `RunInfo`: `model: str | None = None`, `model_label: str | None = None`, `effort: str | None = None`. `RunDetail` inherits them.
- `Job`: the same three fields, each `str | None = None`, after `agent`.
- `enqueue_run(self, subject, flow, topic_id, agent, *, model: str | None = None, model_label: str | None = None, effort: str | None = None) -> Job`, in `JobRunner` and `RunJobs`.

**Behavior:**
- `jobs.db` gets nullable `TEXT` columns `model`, `model_label` and `effort`. Its version is the next one after `main`'s at the time of this task. On 27 December 2026 `main` has 5 and no open branch changes it. The upgrade adds each column only if it is missing, like the step below version 5, so a crash between a column and the version is harmless. Add the version's line to the comment above `SCHEMA_VERSION`.
- The three names join `_RUN_FIELDS`, or every job reply fails on an unknown field.
- `install` never leaves Core: `agents` builds `AgentInfo(**p.model_dump(exclude={"install"}))`.
- The same chore with another model is still the same chore: `DuplicateRun` compares what it compares today.

- [x] **Step 1: Write the failing tests:**
  - `test_run_contracts.py::test_an_agents_options_are_bounded`: a label or an id of 101 characters, an empty one, 21 efforts and 51 models are each refused; 100, 20 and 50 pass.
  - `test_jobs_store.py::test_a_jobs_db_from_before_the_choice_keeps_its_runs`: build a file with `main`'s present columns and version, holding a finished run with agent `claude`. After `recent()` the version is the new one, the run is there with `model`, `model_label` and `effort` None, and a new run with all three round-trips. Also with one of the three columns already added and the old version.
  - `test_run_lane.py::test_a_run_keeps_its_choice`: `enqueue_run("demo", "map", None, "claude", model="opus", model_label="Opus", effort="high")` gives a stored job with all three.
  - In `test_jobs_store.py` change the pinned versions: every one that asserts 5, and the "newer" file of `test_a_newer_schema_is_refused`, to `SCHEMA_VERSION` and `SCHEMA_VERSION + 1`.
- [x] **Step 2: Watch the new ones fail** on the missing names: `uv run --locked pytest tests/contracts/test_run_contracts.py tests/server/test_jobs_store.py tests/server/test_run_lane.py -q`.
- [x] **Step 3: Implement**, then regenerate the OpenAPI file and the types.
- [x] **Step 4: Run** the three files and `tests/integration/test_jobs_http.py`. All pass.
- [x] **Step 5: Commit:** `feat(jobs): a run's job holds its model and effort`.

### Task 2: The bridge sets the choice before the prompt

**Files:**
- Modify: `B/session.py`, `tests/fake_agent.py`
- Test: `tests/bridge/test_session.py`

**Interfaces:**
- Consumes: `BridgeRunRequest.model`, `.effort` (Task 1).
- Produces in `B/session.py`: `select_option(options, category: str)`, the first option of type `select` with that category, else None. Task 3 uses it.
- Produces in the fake agent: the script key `"models"`, a list of `{"id", "name", "efforts": [[id, name], ...], "error": {"code": ...}, "becomes": "<other id>"}`. With it the session offers a `select` with `config_id` "model" and category `model`, and, for a model with efforts, one with `config_id` "effort" and category `thought_level`. Both start at the first entry. `error` refuses that model, `becomes` answers with another one. `"efforts_error": {"code": ...}` refuses every effort. `"grouped": true` puts the models in one group. Without `"models"` only the mode is offered, as today. `seen["config"]` holds every `[config_id, value]` it was sent, in order. Describe the keys in the file's docstring.

**Behavior:**
- After `new_session`: the model if the request has one, then the effort if it has one, then the mode `default`, last, because a change of model may change the mode. The config id of the model and the effort is the one of the option found by category in the newest list the agent sent: the session's, then each answer's. The answer to the model must hold exactly the asked `current_value` before the effort is looked up in it, so that a model replaced by one without efforts fails by the model's name.
- No prompt is sent unless the answer to the mode has all of these: the mode is `default`, and, where asked for, the model's and the effort's `current_value` is exactly what was asked. "No error" is no confirmation: the adapter resolves names loosely.
- A choice the agent has no option for, refuses or doesn't confirm fails the run: `<label> no longer offers <model's label> — choose another`, for the effort `<label> no longer offers the effort <effort> — choose another`. `<label>` is the profile's. A refusal that `_known` can name, such as a missing sign-in, keeps that sentence, whatever its code. The mode keeps today's sentences, and is judged first.
- With neither asked for, the agent gets the mode only, as today.

- [x] **Step 1: Write the failing tests** in `test_session.py`, on `Fake(tmp_path, models=[...])` with `default`, `opus` (efforts `low`, `high`) and `haiku` (none):
  - `test_a_choice_is_set_before_the_prompt`: model Opus and effort `high`. `seen()["config"] == [["model", "opus"], ["effort", "high"], ["mode", "default"]]`, one prompt, completed. The same with `grouped`.
  - `test_an_effort_alone_is_set_on_the_agents_model`: the fake's `default` with efforts; `config == [["effort", "high"], ["mode", "default"]]`.
  - `test_the_defaults_set_nothing`: `config == [["mode", "default"]]`.
  - `test_a_choice_the_agent_does_not_take_sends_no_prompt`, parametrized: the model has `error` with code -32602, or -32603; it has `becomes`; it `becomes` a model without efforts while an effort is asked for, which names the model; it isn't offered; the agent offers no models; the effort is refused; the model has no efforts. Each fails with its sentence, `seen()["prompts"] == []` and no sandbox is left.
  - `test_a_choice_refused_for_the_sign_in_says_so`: `error` with code -32000 gives `SIGNED_OUT`.
  - `test_a_mode_lost_to_the_model_sends_no_prompt`: `mode_takes` false with a model gives `_NO_MODE`.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/bridge/test_session.py -q -k "choice or effort or defaults or mode_lost"`. `test_the_defaults_set_nothing` fails only on the missing record.
- [x] **Step 3: Implement.** `_ask_first` becomes `_settle(connection, session_id, options)`.
- [x] **Step 4: Run** `uv run --locked pytest tests/bridge -q -m "not slow"`. All pass.
- [x] **Step 5: Commit:** `feat(bridge): set the model and the effort before the prompt`.

### Task 3: The bridge reads what an agent offers

**Files:**
- Create: `B/options.py`
- Modify: `B/session.py`, `B/app.py`, `B/profiles.py` (`provider`), `tests/bridge/harness.py`
- Test: `tests/bridge/test_options.py` (new), `tests/bridge/test_signin.py`

**Interfaces:**
- Consumes: `select_option` and the fake agent's `"models"` (Task 2), `OptionsRequest`, `AgentOptions` (Task 1).
- Produces: `POST /providers/{id}/options` with an `OptionsRequest`, answering `AgentOptions` with 200, or `{"detail": <cause>}` with 503 (unknown or unavailable agent, not signed in), 504 (too late) or 502 (anything else). `create_app(..., options_limit: float = 30.0)`. `Provider.install` is set for an available agent.
- `B/session.py` turns `Run._launch`, `Run._delete` and `Run._why` into module functions that both use: `launch_agent(sandbox, launch, deny) -> Launched`, `delete_sandbox(sandbox, launched) -> None`, `cause_of(transport, exc, checked, refuse) -> str`. `Run`'s behavior doesn't change.
- `harness.Bridge.options(agent="fake") -> httpx.Response`.

**Behavior of a reading,** in the order of its steps:
- The checks of `POST /runs`: the agent is known and offered, else 503 with its cause.
- One reading per agent at a time. Another request for the same agent waits its turn.
- The sign-in check where the launch has one (Linux), through the same `Checks`.
- The launch with the same `argv`, `env`, `read`, `write`, `hosts` and `deny` as a run's. No socket is forwarded, so nothing answers behind the relay's address.
- `initialize`, then `new_session` with the sandbox's folder, no MCP server, no system prompt and the profile's `session_meta`, so that the agent's isolation options are the run's. Never a prompt. A permission request gets "cancelled", and updates are ignored.
- The efforts of the default model come from the session's own list. Then each offered model is set in turn, and its efforts come from the answer. A model that is refused, or that the answer doesn't confirm by its exact id, is left out: a run couldn't start with it either. The adapter answers a listed model that the account may not use with a general error, so one such model must not cost the others. Two things end the reading with `cause_of`'s sentence instead, because a partial list would make the page drop a choice that is still offered: a refusal that `_known` can name, and every offered model being refused, as without a network. Only an error the agent answers with (`RequestError`) is a refusal: if the agent stops or sends something that isn't ACP partway, the reading ends with `cause_of`'s sentence too.
- The sandbox is deleted, however the reading ended.
- An agent that answers another protocol version is refused from then on, as after a run.

**Behavior of the list:** groups are flattened. An entry with the id `default` is dropped, for models and efforts. An id over 100 characters, an empty one or one with half a surrogate pair is dropped, never cut. A label goes through `_whole` and is cut to 100 characters; a blank one becomes the id. The first 50 models and 20 efforts count, before any model is set. Without a model option the list is empty and that is no error.

**Behavior of the time:** the request waits `options_limit` seconds, the turn and the sign-in check included, then answers 504 with `<label> did not list its models in 30 seconds` (the limit, `:g`). The reading itself runs in a task of its own that is told to give up: it leaves the talk at once, but a launch under way is awaited and deleted, as for a run. The same happens when the client goes away. At the service's stop every reading is told to give up, and its task is waited for in `end_runs` together with the runs', within `_STOP_SECONDS`.

**The install key:** `Provider.install` is the first 16 hex digits of the SHA-256 of `installed(launch)`'s path and version, joined by a NUL. None for an unavailable agent.

- [ ] **Step 1: Write the failing tests** in `test_options.py`:
  - `test_a_reading_lists_each_model_with_its_efforts`: `default` (efforts `default`, `low`), `opus` (`default`, `low`, `high`), `haiku` (none). The answer has the efforts `[low]`, and models Opus with `low`, `high` and Haiku with none. No entry is `default`. Also with `grouped`.
  - `test_a_reading_gets_no_token_no_tool_and_no_prompt`: what was received. `seen()["mcp_servers"] == []`, `prompts == []`, `system_prompt` None, the fake's `session_meta` is replaced with `claude_profile().session_meta`, as `test_session.py::test_the_session_options_reach_the_agent` does, and `meta` holds exactly those options; the one launch the sandbox got holds neither token in its JSON (the harness's sandbox token `"s"` becomes `sandbox-token-SECRET` wherever it stands, or this can't be told); `core.headers == []`. Afterwards `sandboxes() == []`, the agent's process is gone and its folder too.
  - `test_a_reading_opens_what_a_run_opens`: the launch of a reading and of a run with the same `deny` are equal.
  - `test_what_an_agent_writes_is_cut`: a name `"<b>x</b>" + "y" * 10_000` gives its first 100 characters, a name of one lone half `"\ud800"` a replacement, a blank name the id; an id of 101 characters is left out; 60 models give 50, and `seen()["config"]` holds 50.
  - `test_a_model_the_agent_does_not_take_is_left_out`: one with `error` -32602, one with -32603, one with `becomes`; the others are listed.
  - `test_another_error_ends_the_reading`: one model of three with `error` -32000 gives 502 with `SIGNED_OUT` and no list; all three with code -32603 give 502 with "the agent refused a request"; an agent that exits when its second model is set (a script key `"exits": true` on that model) gives 502 with "the agent stopped unexpectedly".
  - `test_an_agent_without_models_gives_an_empty_list`.
  - `test_two_readings_of_one_agent_take_turns`: two requests at once; `launched` never holds two live sandboxes.
  - `test_a_slow_reading_ends_at_its_limit_and_leaves_nothing`: `options_limit=0.5` with an agent that never answers (`argv` a sleeping Python). 504 with the sentence, then `sandboxes()` becomes empty within 5 seconds. A second case holds the sandbox's launch until after the 504: that sandbox is deleted too.
  - `test_a_stop_ends_a_reading`: leaving `bridge(...)` during such a reading takes under 5 seconds and leaves no process.
  - `test_a_reading_refuses_an_agent_of_another_version`: `protocol_version=1` gives 502 with the update sentence, and `/providers` lists it as unavailable.
  - `test_an_error_in_a_reading_keeps_the_agents_words_out`: every model refused with -32603 and a message, and an agent that prints text that isn't ACP; no reply, log line or span holds `SECRET-AGENT-TEXT` or a model's name.
  - `test_the_install_key_changes_with_the_version`: rewrite the version in the adapter's `package.json`, as `test_a_refused_adapter_is_offered_again_once_its_version_changes` does. The key differs, and holds no path.
  - `test_signin.py::test_a_reading_checks_the_sign_in_first`: a signed-out stand-in gives 503 with `SIGNED_OUT` and no launch.
- [ ] **Step 2: Watch them fail** with 404: `uv run --locked pytest tests/bridge/test_options.py -q`.
- [ ] **Step 3: Implement.** Move the three helpers first and run `tests/bridge/test_session.py` on that alone. The reading's client is a small class of its own in `options.py`.
- [ ] **Step 4: Run** `uv run --locked pytest tests/bridge -q`. All pass, on macOS with the slow ones of `test_claude_sandbox.py` left out: `-m "not slow"`.
- [ ] **Step 5: Commit:** `feat(bridge): read an agent's models and efforts`.

### Task 4: Core offers, checks and keeps the choice

**Files:**
- Modify: `C/api.py` (`RunRequest`), `S/modules/runs/{domain,ports,application,__init__}.py`, `S/infra/bridge.py`, `S/hosts/api.py`, `S/container.py` (`DispatchingRunExecutor.run`, `CoreProvider`, `_register`), `tests/worker.py` (`FixedService`), `tests/runs.py`
- Test: `tests/server/test_run_handlers.py`, `tests/server/test_run_options.py` (new), `tests/integration/test_run_choice.py` (new), `tests/integration/test_runs.py`

**Interfaces:**
- Consumes: Tasks 1 to 3.
- `RunRequest`: `agent` (1 to 40 of `[a-z0-9-]`, default `"claude"`), `model` and `effort` (1 to 100 characters or None, default None).
- `GET /api/runs/agents/{agent}/options?refresh=false -> AgentOptions`.
- `RequestRun(subject, flow, topic_id, agent=AGENT, model=None, effort=None)`; `StartRun` gains `agent: str`, `model: Option | None`, `effort: str | None` before `cancel`; `RunSpec` gains `model: Option | None = None`, `effort: str | None = None`.
- `GetAgentOptions(agent: str, refresh: bool)`, a query, exported from the module.
- `Agents.options(self, agent: str, deny: tuple[str, ...]) -> AgentOptions`, raising `OptionsUnread` or `BridgeUnavailable`.
- Errors in `domain.py`, exported: `ChoiceNotOffered(ValueError)` with `code = "choice_not_offered"`, status 409; `OptionsUnread(RuntimeError)`, status 503. The error handler adds `code` for `ChoiceNotOffered` as for `BankReplaced`.
- `OptionLists`, one per Core in `application.py`: `async def get(self, provider: Provider, read: Callable[[], Awaitable[AgentOptions]], refresh: bool = False) -> AgentOptions`.
- `FixedService.hold: asyncio.Event | None = None`: when set, `use` waits for it before it yields. `RunCore.launches: list[LaunchRequest]`, what the unconfined sandbox was asked to start.

**Behavior of the list:**
- `OptionLists.get`: a reading of that agent under way is joined, by a refresh too. Otherwise the held list is returned if it isn't a refresh and was read with the same `provider.install`. Otherwise the held one is dropped and a reading starts. A failure reaches everyone waiting and isn't kept, so the next request reads again. `drop(agent: str) -> None` forgets the held list.
- The reading runs in a task of its own that callers await shielded: one who leaves cancels nothing. The task's error is always retrieved, so asyncio never logs it.
- `GetAgentOptions` first checks the sandbox and the agent as a run does, so an unavailable one is refused with its cause and command, then calls `get`. `deny` is `closed_paths()`, read in a thread. Its errors keep their own status.
- `HttpBridge.options` keeps both services in use, posts an `OptionsRequest` built like `_request` builds its sandbox address, and waits 40 seconds, longer than the bridge's own 30, so the bridge's cause arrives. A reply other than 200 with a string `detail` raises `OptionsUnread(detail cut to 200)`; an unreadable reply or a transport error raises `BridgeUnavailable`.

**Behavior of a request:**
- `_check` is split: `_check_course(facts, subject, flow, topic_id) -> bool` holds everything up to the sandbox, and `_check_agent(agents, sandbox, agent) -> Provider` the rest. An agent that isn't listed raises `ChoiceNotOffered(f"Groundly offers no agent named {agent}")`. The row of `REFUSALS` with no agent listed changes to that.
- `RequestRunHandler`: under admission `_check_course`; released; `_check_agent`, then the choice; under admission again `_check_course` and `enqueue_run`. What changed in between refuses the run with the second check's cause.
- The choice: with no model and no effort nothing is read. Otherwise the list comes from `OptionLists.get`. A model not on it raises `ChoiceNotOffered(f"{provider.label} does not offer the model {model}")`. An effort must be one of the chosen model's, or of `AgentOptions.efforts` without a model; else `f"{provider.label} does not offer the effort {effort} for this model"`. The stored label is the list's, never the request's.
- `StartRunHandler` runs `_check_course` and `_check_agent` for the job's own agent, turns `ChoiceNotOffered` into a failed run like `NoAgent`, and never reads a list: the bridge confirms the choice. When a run with a model or an effort ends as failed and the bridge sent no `started` event, it calls `OptionLists.drop` for the agent, so that a model withdrawn without a new adapter isn't offered again from the old list. `DispatchingRunExecutor` passes the job's fields, with `Option(id=job.model, label=job.model_label or job.model)`.

- [ ] **Step 1: Write the failing tests.**
  - `test_run_options.py`, on `OptionLists` with a counting `read`: `test_a_list_is_read_once`; `test_callers_at_once_share_one_reading`; `test_a_refresh_and_a_changed_install_read_again`; `test_a_failure_reaches_everyone_and_is_not_kept`; `test_a_caller_who_leaves_cancels_nothing`: two callers, the first cancelled, the second gets the list and it is held; with both cancelled and a reading that fails, nothing is logged.
  - `test_run_handlers.py`: `test_a_choice_off_the_list_queues_nothing`, parametrized over an unknown agent, an unknown model, an unknown effort, an effort of another model, and an effort the default model lacks; `test_the_defaults_read_no_list`; `test_an_unread_list_refuses_a_choice_with_its_cause` and lets the defaults through; `test_the_label_comes_from_the_list`; `test_a_course_that_changed_meanwhile_refuses_the_run`: `providers()` maps the course while it is asked, and the run is refused with "already has a map"; `test_admission_is_free_while_the_agent_is_checked`; `test_a_queued_run_starts_with_its_own_choice_and_reads_no_list`.
  - `test_run_choice.py`, on `run_core` with the fake's models:
    - `test_a_chosen_model_and_effort_reach_the_agent`: `seen["config"]` as in Task 2, and the job's `run` has `model`, `model_label` and `effort`. After a second `run_core` on the same folder `GET /api/jobs/{id}` still has them.
    - `test_a_choice_off_the_list_is_409_with_its_code`, and no job is listed.
    - `test_a_model_gone_at_the_start_fails_by_name`: the script loses the model after the list was read. The error is "Fake Claude no longer offers Opus — choose another", and `seen["prompts"] == []`. The next `GET .../options` reads again and lacks Opus.
    - `test_a_reading_closes_what_a_run_closes`: the reading's entry in `launches` has a `deny` with the Groundly home and the linked course folder.
    - `test_two_pickers_cause_one_reading`: two `GET .../options` at once, one entry in `launches`. Before them, `GET /api/runs/agents` and the course's own routes cause none.
    - `test_a_refresh_reads_again`: the script gains a model; without `refresh` the old list, with it the new one.
    - `test_an_index_request_is_not_held_by_a_cold_agent` (criterion 6): `bridge.hold` is set and a run is requested. While it waits for 5 seconds, `POST /api/subjects/demo/index` answers 202 in under 1 second. Then the hold is released and the run is accepted. A second case stores a map meanwhile, and the run is refused with 409.
    - `test_labels_are_in_no_log_trace_or_url`: with tracing set up as `traced` does, a label with a marker text, read, chosen, run, and refused at the start. The marker is in no span, no log line and no path of the access log.
    - `test_the_agent_list_shows_no_install_key`.
  - `test_runs.py`: `_spec()` and `StartRun` calls elsewhere follow the new fields; `test_a_bridge_that_cannot_read_options`, on `_bridge_of`: a string detail, HTTP 500, garbage and a refused connection, each with its error.
- [ ] **Step 2: Watch them fail:** `uv run --locked pytest tests/server/test_run_options.py tests/server/test_run_handlers.py tests/integration/test_run_choice.py -q`.
- [ ] **Step 3: Implement**, then regenerate the OpenAPI file and the types. Correct the docstring of `SubjectFacts`, which is now asked under a request's two admissions and at a run's start under none.
- [ ] **Step 4: Run** those files, `tests/integration/test_runs.py`, `tests/server/test_run_lane.py`, `tests/contracts` and `tests/security/test_perimeter.py`. All pass.
- [ ] **Step 5: Commit:** `feat(runs): check and keep a run's agent, model and effort`.

### Task 5: The picker

**Files:**
- Create: `W/lib/runs/choice.svelte.ts`, `W/lib/runs/AgentPicker.svelte`
- Modify: `W/lib/runs/queries.ts`, `W/lib/runs/RunButton.svelte`, and `W/lib/map/TopicPanel.svelte` only if Escape needs it
- Test: `tests/browser/test_agent_picker.py` (new), `tests/browser/test_runs.py`

**Interfaces:**
- Consumes: the routes of Task 4, `read` and `write` of `W/lib/storage.ts`, `errorCode` of `W/lib/api/errors.ts`.
- Produces in `choice.svelte.ts`: `type Pick = { id: string; label: string }`, `type Choice = { agent: string | null; model: Pick | null; effort: Pick | null }`, one shared `$state` behind `chosen(): Choice` and `choose(next: Choice): void`, and `lostChoice(): string | null` with `lose(words: string)`. Stored as JSON under `groundly:agent`. Text that can't be read as a `Choice` counts as none.
- Produces in `queries.ts`: `optionsQuery(agent: string, open: boolean)`, key `["agent-options", { agent }]`, data `{ options: AgentOptions | null; cause: string | null }`. The read never throws, so a failed one keeps its cause on screen. `enabled: open`, `staleTime` 0, no refetch on focus or reconnect, no interval. A `choice_not_offered` invalidates it, so an open panel shows the new list. `RunButton` judges the refusal against the current choice first and invalidates after, not in `startRun`'s `onError`, which finishes before the click hears of the refusal. `refreshOptions(client, agent)` asks with `refresh=true` and sets the same data.
- The key is an object in its second place on purpose: `startRun`'s `onError` invalidates every key whose second part is the course's name.

**Behavior of the choice:**
- One choice for all courses and chores, shared by every picker on the page and by the next visit. Nothing chosen: the first available agent, else the first listed, with its defaults.
- A stored agent that Core no longer lists is lost. One that is listed but can't run stays chosen: its cause shows, and no start button.
- Once a list is read, a stored model it lacks, or an effort its model lacks, is lost. Core's `choice_not_offered` at a click means the same, for when no picker was opened.
- Losing: the choice becomes the agent's default, stored at once, and the place says, with `role="alert"`, "{words} is no longer offered. The agent's default is chosen." `{words}` are those of the lost choice, such as "Claude · Opus · High". It goes with the next choice or start. Nothing starts by itself. Core's own sentence isn't shown beside it. A refusal loses the choice only if it is still the one that click sent: a choice made while the click waited stays, and Core's sentence then shows as any failed start does.
- An unread list loses nothing, at a click either: Core's cause shows as any failed start does.

**Behavior of the picker:**
- It stands under the start button in `RunButton`, wherever `RunButton` shows its button or a cause today. So all four places get it. A button "{agent} · {model or Default} · {effort}", the effort only if one is chosen, with the accessible name "Agent: " before it, `aria-expanded` and `aria-controls`. No agent known: "Agent".
- It opens an inline panel under it, no popover: `TopicPanel` is a clipped column when wide and a dialog on a phone. The panel is in the page only while open. It is a group named "Agent, model and effort" with:
  - the agents as radio buttons; one that can't run is disabled and has its cause and its install command beside it
  - "Model" and "Effort", native selects with labels; the first entry is "Agent's default". The efforts are those of the chosen model, or of the default one. Without any the effort isn't shown
  - while the list is read, a `role="status"` "Reading what {agent} offers…"; the selects hold "Agent's default" and the current choice, so the default can be chosen and started
  - when it can't be read, the cause in place of that, and "Agent's default still works."
  - "Refresh", which reads the agents again, then the options of the chosen one if it can run. It is `aria-disabled` meanwhile, and keeps the focus
- Another agent resets the model and the effort. Another model keeps the effort if it has one with the same id.
- Options are read when a panel is open and its agent can run. Opening a course, or a start with the defaults, reads none.
- Escape closes the panel, puts the focus on its button and closes nothing else. Escape in an open native select belongs to the browser.
- It fits 320 px, long labels wrap, and the focus ring shows.

**Behavior of `RunButton`:**
- The start sends the agent, and the ids of the model and the effort. The sentence about whose account a run uses names the chosen agent.
- Where no run can start, the cause and the install command show in every place. Without a `sentence` today's "nothing is shown" goes: the cause and the picker show. With one, the sentence stays above them. If the agents can't be read, the picker shows with that cause and Refresh. Change the comment on `sentence`.
- A course with nothing indexed, a run under way and the root page stay as they are: no agents are asked for there.

- [ ] **Step 1: Check the path with the real Claude, before any page work.** At most 2 runs, one needed. Readings send no prompt and don't count.
  - *Prepare:* a folder in your scratchpad with an empty `home`, a `course` of three short Markdown files you write yourself on one subject, such as deadlocks, and the models: `mkdir -p <home> && cp -cR ~/.cache/groundly-tests/models <home>/models`. Start Core in the background with `GROUNDLY_HOME=<home>` and a free `GROUNDLY_PORT`: `uv run --locked python -m groundly_server`. Keep its process id. Index the course over HTTP and wait for the job.
  - *Do:* `GET /api/runs/agents/claude/options`. Then post a run `{"flow": "map", "model": "sonnet", "effort": "low"}` with the header `Origin: http://127.0.0.1:<port>`, and wait for it. If the list has other ids, take a model that isn't the default.
  - *Look for:* the list has several models, each with efforts, no `default`, and the labels Claude Code shows. The second `GET` answers in under a second. The run succeeds with a stored map, and its job has the model, its label and the effort. `<home>/logs` and `traces.db` hold no label of a model. No `claude` process and no sandbox folder of these two is left.
  - *After:* stop only the Core you started. Put the list, the seconds of both reads and the job's `run` in the task's note. If the adapter doesn't confirm a model it lists, stop and return `blocked` with what it answered.
- [ ] **Step 2: Write the failing tests** in `test_agent_picker.py`, on `run_site` with the fake's models:
  - `test_a_choice_starts_the_run`: open, Opus, High, start. The request's body and the agent's `seen["config"]` have both.
  - `test_opening_a_course_reads_no_options`: no request ends in `/options` until a picker opens.
  - `test_the_choice_is_kept_and_shared`: after a reload, and on another course's button, "Claude · Opus · High" shows (the label is the fake's).
  - `test_a_model_no_longer_offered_is_named`: once by opening the picker, once by a click with no picker opened, and once by a click with the panel open, whose select then lacks it. In each, one alert shows and Core's sentence doesn't. The alert names it, the button reads "Default", no job exists, and the next click starts a run without a model.
  - `test_an_unread_list_keeps_the_default_working`: the options route answers 503 with a cause; the cause shows, a stored model stays chosen, and after choosing the default a run starts.
  - `test_the_efforts_follow_the_model`: another model with the same effort keeps it, one without efforts hides the select and sends none.
  - `test_while_the_list_is_read_the_default_starts`: Opus is stored and the options route is held. The default is chosen, and a run starts without a model.
  - `test_a_choice_made_while_a_click_waits_stays`: the start with Opus is held, Haiku is chosen, and the start is then refused with `choice_not_offered`. Haiku stays chosen, and Core's sentence shows.
  - `test_refresh_finds_a_new_adapter`: the agent is unavailable with a command, then available; Refresh brings the start button without a reload, and the focus stays.
  - `test_every_place_says_why_no_run_can_start`: the map, a topic without questions, a topic with questions, Practice and a result; each shows the cause and the picker, which lists the agent with cause and command.
  - `test_the_picker_works_by_keyboard`: opened, chosen and closed with keys alone, `aria-expanded` right each time, the panel's group and selects found by name. Escape in the topic panel, wide and at 390 px as a sheet, closes the picker only.
  - `test_the_picker_fits_a_small_phone`: at 320 px with labels of 100 characters without a space, on the map and in the sheet, nothing is cut off and the page doesn't scroll sideways.
  - `test_a_label_with_markup_is_text`: no `img` or `b` element, no dialog, in the select, the button and the alert.
  - `test_a_browser_without_storage_still_picks`, with the init script `REFUSED` of `tests/browser/test_appearance.py`; and one with `groundly:agent` set to `{"agent": 3}`.
  - In `test_runs.py`, tests that pin "nothing is shown" for a place without a sentence change to the cause.
- [ ] **Step 3: Watch them fail:** build the page, then `uv run --locked pytest tests/browser/test_agent_picker.py -q`.
- [ ] **Step 4: Implement.** Use the `modern-web-guidance` skill, if it is there, for the panel and the selects.
- [ ] **Step 5: Run** `uv run --locked pytest tests/browser/test_agent_picker.py tests/browser/test_runs.py tests/browser/test_course_tabs.py tests/browser/test_waiting_files.py tests/browser/test_map_practice.py tests/browser/test_result_page.py -q`. All pass.
- [ ] **Step 6: Commit:** `feat(ui): pick the agent, model and effort beside each run`.

### Task 6: The strip and Activity name the choice

**Files:**
- Modify: `W/lib/jobs/queries.ts`, `W/lib/runs/RunStrip.svelte`, `W/lib/jobs/JobsPanel.svelte`
- Test: `tests/browser/test_runs.py`, `tests/browser/test_jobs_panel.py`

**Interfaces:**
- Consumes: `RunInfo.model_label`, `.model`, `.effort`, `.agent`.
- Produces: `agentWords(run: RunInfo): string` in `W/lib/jobs/queries.ts`.

**Behavior:**
- "Claude · Opus · high effort": the agent's name, the model's label, else its id, and the effort's id with " effort". A part that is null is left out. So a run with the defaults, and one from before this card, reads "Claude". The agent's name comes from a constant `{ claude: "Claude" }`, else its id: the strip must not ask for the agents, because that starts the services.
- The strip shows it as a muted line under the state, live and ended. Activity shows it in a run's row after the flow. Both wrap.

- [ ] **Step 1: Write the failing tests:**
  - `test_runs.py::test_the_strip_names_the_choice_of_its_own_run`: with one run working, a second one is queued with Opus and High. The picker then changes to the default. The strip still reads "Claude · Opus · high effort", waiting and ended, and no request to `/api/runs/agents` is made for the strip on a page that offers no run.
  - `test_jobs_panel.py::test_a_runs_row_names_its_choice`, with `serve_jobs`: all three, the model alone, the effort alone, none, and a label with markup of 100 characters at 375 px. It shows as text and the page doesn't scroll sideways.
  - `test_jobs_panel.py::test_a_run_keeps_its_choice_after_a_restart`: a run with a choice in one `run_core`, then Settings on a second one on the same folder.
- [ ] **Step 2: Watch them fail:** `uv run --locked pytest tests/browser/test_runs.py tests/browser/test_jobs_panel.py -q -k choice`.
- [ ] **Step 3: Implement** and build the page.
- [ ] **Step 4: Run** both files and `tests/browser/test_sidebar.py`. All pass.
- [ ] **Step 5: Commit:** `feat(ui): name a run's agent, model and effort`.

### Task 7: The documents

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`

One commit holds all of it.

- [ ] **Step 1: The architecture spec.** In section 7 take `agent-choice` out of the row 8b, and "the agent switcher with model and effort" out of its last column. Add to "Merged from Phase 8": `| [8b](2026-12-27-v2-agents-design.md) | Pick the agent, model and effort before a run |` with what was built: the picker beside each run button, the list read from the agent in the sandbox without a prompt or a token, the choice checked at the click and confirmed before the prompt, and a course no longer held while the agent service starts. In the paragraph on the bridge the options route stands without "from `agent-choice`".
- [ ] **Step 2: The architecture map.** The same for the row of parts (options in this phase's row, `codex-runs` and `usage-limit` stay), the list of bridge endpoints and the row 8b near the end.
- [ ] **Step 3: Parity.** `POST /api/runs/refresh` becomes `redesigned`: `GET /api/runs/agents/{agent}/options?refresh=true` reads the models again, and the limit's refresh is still to come in `usage-limit`. "Agent switcher" becomes `redesigned`: the picker beside each run button, with Claude alone until `codex-runs`. Each names its tests: `tests/integration/test_run_choice.py::test_a_refresh_reads_again` and `tests/browser/test_agent_picker.py::test_refresh_finds_a_new_adapter`; `tests/browser/test_agent_picker.py::test_a_choice_starts_the_run` and `::test_the_choice_is_kept_and_shared`. In the row of `POST /api/subjects/{subject}/runs` the body becomes `{flow, topic_id, agent, model, effort}`.
- [ ] **Step 4: Check.** `git grep -n "agent-choice" -- docs/v2 docs/superpowers/specs/2026-12-09-v2-architecture-design.md` finds nothing that calls it future work. Run `uv run --locked pytest tests/architecture/test_parity_matrix.py -q`.
- [ ] **Step 5: Commit:** `docs: record agent-choice as built`.

### Task 8: Check it for real

**Files:** none. A fault found here is fixed with a test in the files of the task that owns it.

- [ ] **Step 1: Prepare.** A new home, course and models as in Task 5, step 1, Core started on it, the course indexed, a second course of one file indexed that stays without a map, and `http://127.0.0.1:<port>/s/<course>` open in a browser you can take pictures of, such as the Chromium of the tests.
- [ ] **Step 2: A real run from the picker** (criterion 12). At most 2 runs, one needed. Open the picker, choose Sonnet and the effort Low, press Create topic map. *Look for:* "Reading what Claude offers…" and then the real models, within 10 seconds; the strip names Claude, the model and the effort while it works and after it ends; the map appears; Settings names the same under Activity. While it works, open the second course, change its picker to the default and go back: the strip doesn't change. Then choose Sonnet and Low there again for step 4.
- [ ] **Step 3: Nothing left.** *Look for:* after the reading and the run no process of the adapter and no sandbox folder of this Core remains, and `<home>/logs` and `traces.db` hold no label of a model.
- [ ] **Step 4: Refresh and restart.** Press Refresh: the list is read again and the choice stays. Reload: the choice is still there. Stop this Core and start it again on the same home and port: Activity still names the run's choice, and opening the course reads no options (no request ends in `/options`).
- [ ] **Step 5: The layout.** Pictures of the closed and the open picker at 1280 px and 320 px, in dark and in light, on the second course's map tab and in a topic's panel of the first, and of the picker with no agent available (start Core with a `PATH` without the adapter). *Look for:* nothing cut off or overlapping, no sideways scrolling, a visible focus ring, and the start button still the first thing one sees.
- [ ] **Step 6: Leave it ready for Paul.** Stop what you started. Put in the task's note: the commands that prepare this home and start Core on it, the paths of the pictures, what each step showed and how many runs of Claude it used. The spec's item 50 is Paul's: whether the picker reads well and stays out of the way.
