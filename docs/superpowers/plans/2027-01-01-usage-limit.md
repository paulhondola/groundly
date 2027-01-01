# `usage-limit` — Show the agent's limit, and don't start a run once it is reached: Implementation Plan

> **For agentic workers:** run this plan with `/servo-deliver`. Steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time, test first. Read **Global Constraints** and **Decisions** before any of them.

**Goal:** The picker shows how much of the chosen agent's limit is used and when it resets, and a run is refused with the reset time once that limit is reached. If the limit can't be read, runs still start.

**Architecture:** The bridge asks the agent for `quota/status` over ACP v2, in a short launch without a prompt for the page and the click, and in the run's own session before its prompt. It turns the answer into pools and meters in its own words. One pure function in `groundly_contracts` decides whether they refuse a run and writes the sentence, so Core and the bridge can't disagree. Core holds a reading for 60 seconds, in the class that already holds the model lists.

**Tech Stack:** Python ≥3.11 and <3.15, uv, `agent-client-protocol==1.2.0` (from `1.2.0rc1`), FastAPI, Pydantic, Mediary, Dishka, SvelteKit with Svelte 5, TanStack Query, pytest, Playwright for Python. No new Python or page dependency.

**Spec:** [Agents design](../specs/2026-12-27-v2-agents-design.md), "The limit", Must items 14 to 21, Paul's items 51 and 52 · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** usage-limit, #117

**Rule files changed:** none

**Shared code:** `backup-restore` (#122, branch `feat/backup-restore`): `apps/server/src/groundly_server/container.py` (providers, `_register`), and by its plan `apps/server/src/groundly_server/hosts/api.py` (routes, `_STATUS`), `docs/v2/architecture-map.md` and `docs/v2/parity.md`, in other rows. `mineru-engine` (PR 215): `docs/v2/architecture-map.md`, in other rows. Both branches only append to `_register`, `_STATUS` and the tables. Whichever lands second regenerates `uv.lock`, `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts` and the built page, and never merges them by hand. PRs 203 and 225 and `fix/old-address-leftovers` share nothing.

**Lands after:** none

**Approved runs:** Task 7: Create topic map with the real Claude on macOS, 1 run (item 20). If it fails, stop and ask the coordinator before another. Tasks 4 and 7 also read the real Claude's limit and models. A reading sends no prompt and uses no tokens. No task uses a real Codex sign-in.

**Removed guards and accepted limits:**

- Guard `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` in `SWITCHES` of `services/bridge/src/groundly_bridge/profiles.py`, Task 3. Today: Linux runs, readings and the sign-in check `claude auth status` get it, and it switches off all of Claude's optional traffic at once. After this change: they get `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING` and `DISABLE_AUTOUPDATER` instead. Optional traffic of another kind is no longer switched off. In a run or reading the sandbox's proxy still lets only `api.anthropic.com` through. The sign-in check runs outside the sandbox, so nothing else stops it there. Spec: orders it, in "The limit", "On Linux", and item 19.
- Guard: the click no longer starts at once, Task 5. Today: a run with the defaults reads nothing from the agent at the click. After this change: a click without a reading of the last 60 seconds first launches the agent for one, which takes about 1 to 3 s and at most 10 s. Spec: orders it, in "When a run is refused".
- Limit: a run starts when the limit can't be read, also if it is in fact reached, Tasks 3 and 5. Today: every run starts, and one at the limit fails with "Claude's rate or usage limit is reached — try again later". If the student turned on paid usage with the provider, a run at the plan's limit goes on with it and costs money. After this change: both stay so, only in this case. Spec: orders that the run starts, in "When a run is refused" and item 17; it doesn't name the cost of paid usage there.
- Limit: a run that began below the limit can finish on paid usage, if the student turned that on with the provider, and cost money, Tasks 3 and 5. Today: the same. After this change: the same; only a start at the limit is refused. Spec: accepts it, in "Risks accepted".
- Limit: the picker says after 10 seconds that the limit can't be read, while the reading may go on for up to 40 seconds behind a reading of the models, Tasks 3 and 6. Today: the picker reads no limit. After this change: a limit that still arrives replaces the sentence. Spec: orders the 10 seconds, in item 17; it doesn't say what a later answer does.
- Limit: an unreadable `sources.toml` of any course counts as an unread limit, Task 5. Today: a click with the defaults is queued, and the job fails and names the file. After this change: the same, and the picker says that the limit can't be read, without the file's name. Spec: orders that a run starts when the limit can't be read, in "When a run is refused"; it doesn't name this cause.
- Limit: a held reading can be 60 seconds old, and "can't be read" is held for the same time, Task 5. Today: there is no reading. After this change: a click within that minute is judged by the old reading, and the run's own check before its prompt finds what changed. A limit that has become readable shows after at most a minute, or at once if the adapter was updated. Spec: accepts it for a reading; it doesn't say that a failed one is held.
- Limit: a pool for one model that matches no model the agent offers is shown as "Another model" and refuses nothing, Tasks 2, 3 and 6. Today: no pool is shown and nothing is refused. If the student turned on paid usage with the provider, such a run can go on with it and cost money. After this change: the student sees its meters but not whose they are, and the provider ends a run at that limit with today's sentence, or the run goes on with paid usage and costs money if the student turned that on. Spec: doesn't say; item 18 forbids passing on a name that could be a plan's.
- Limit: a used-up limit of one model doesn't refuse a run with the default model, because Groundly doesn't know which model that is, Task 2. Today: every run starts. If the student turned on paid usage with the provider, such a run can go on with it and cost money. After this change: the same for the default. Spec: accepts that the default isn't refused, in "Risks accepted", but says that the provider then ends the run; it doesn't name the cost of paid usage.
- Limit: an unpaid pool of Claude with an ID that Groundly doesn't know is left out, Task 3. Adapter 0.120.1 has none, but the update command installs the newest version. Today: no pool is shown and nothing is refused. If the student turned on paid usage with the provider, such a run can go on with it and cost money. After this change: such a pool isn't shown and refuses nothing, and a run at its limit can still go on with paid usage and cost money. Spec: doesn't name this case; items 14 and 15 ask for each unpaid meter and for a refusal at the plan's limit.
- Limit: an exhausted pool with two or more windows and none of them full refuses without a reset time, Tasks 2 and 6. Today: the run starts and fails with "Codex's usage limit is reached — try again later". If the student turned on paid usage with the provider, it can go on with it and cost money. After this change: the click is refused with "Codex's usage limit is reached. Try again later.", and the picker shows "Limit reached" above the meters with their reset times. Spec: doesn't say; the owner decided it on 1 January 2027: no reset time.
- Limit: a Codex model with an allowance of its own is refused when the general allowance is used up, even if its own has something left, Task 2. Today: a run on such a model starts. After this change: it is refused with the general limit's reset time. Spec: orders that an exhausted pool that covers every model refuses, in "When a run is refused"; it doesn't name a model with an allowance of its own.
- Limit: an account whose answer has only paid pools, such as one billed by use, shows "can't be read", and its runs start and cost money, Tasks 2 and 6. Today: they start as well, without any sentence. After this change: the same, with that sentence. Spec: says that paid usage is never started on, in its table of approaches, and also that a run starts when the limit can't be read; it doesn't name this kind of account.
- Limit: item 20 is shown in two parts, Task 7. Today: no test shows which tools the real Claude is offered; Phase 8a looked once, with a throwaway stand-in for its API. After this change: a check with a local stand-in and an invented API key records the tools the real adapter and its Claude offer a model, and one real run with the student's sign-in finishes without a violation. What that sign-in alone could add, such as connectors of a claude.ai account, would show only if Claude used it, and then the bridge ends the run. Spec: doesn't say how it is shown.

**Paul's part:** item 51, *Access*: compare the picker's numbers with Claude's own usage page. Due after the merge. Item 52, *Access*: on a Linux computer with a Claude sign-in and the newer adapter, `uv run --locked python tooling/real_run.py limit`, which sends no prompt (Task 7). Due after the merge.

## Global Constraints

- Work from the repository root on `feat/usage-limit`. "Item N" is a Must item of the spec. Read `AGENTS.md`, its three rule files and the spec's sections "The limit", "Interfaces", "What holds between the cards" and "Risks accepted" first.
- Build only items 14 to 21. Not in this card: the limit in the status view or the terminal (item 45), live text, any change to how Codex's version is checked.
- Edit neither the Agents spec nor the architecture spec, and no rule file. If a decision has to change, stop and report it.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. Only Task 1 changes a dependency.
- Never open, read or write `~/.groundly`, and never stop a server or process you didn't start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`, both on every `groundly` command itself.
- No test in the default suite starts a real agent or uses the network.
- What an agent writes is data: text nodes only on the page, never in a cause, a log, a span or a trace. This includes the SDK's validation errors, which quote it. One exception: a cause may name the label of the model the student chose, cut to 100 characters, as today's causes do. The label and the ID of a pool are only compared and never leave the bridge.
- No account name, email, plan name, link or amount of money leaves the bridge.
- A control is tested by what the fake agent or the started program received, never by what was meant to be sent.
- Don't change this Mac's global adapters (`claude-agent-acp` 0.115.1, `codex-acp` 2.13.0). Its `npm` is a wrapper that changes global links even with `--prefix`. Install into a new temporary folder, with the npm beside the real Node.js:
  ```sh
  DIR="$(mktemp -d)"; NODE_BIN="$(node -p 'require("path").dirname(process.execPath)')"; mkdir -p "$DIR/lib"
  PATH="$NODE_BIN:$PATH" npm_config_prefix="$DIR" "$NODE_BIN/npm" install -g @agentclientprotocol/claude-agent-acp@0.120.1
  ```
  Then put `$DIR/bin` and `$NODE_BIN` first on `PATH` for the check alone. Afterwards compare the `version` in both global `package.json` files with what it was before, and delete `$DIR`.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/ui && pnpm run gen:api)`, and commits `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts`. If `apps/ui/node_modules` is missing, run `(cd apps/ui && pnpm install --frozen-lockfile)`.
- A sentence this plan gives is used word for word.
- A task that changes behavior an existing test pins changes that test in the same commit. If one fails that this plan doesn't name, because it asserts the old behavior, change it and say so in the task's note.
- Each task ends green on the tests in its run step and on the **checks**: `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that aren't used yet: change the body first, add the import last.
- Commit messages carry no Co-Authored-By line.

## Decisions

Read in the published packages on 1 January 2027, without running them.

**What the agents send.** Both adapters register `quota/status` for ACP v2 and announce `capabilities.quota` in the answer to `initialize`. Claude's 0.115.1 has neither. Claude answers from a live session only, so a session has to be open.

| | General pool | Paid pool | Pools for one model | Windows |
| --- | --- | --- | --- | --- |
| Claude 0.120.1 | `plan`, label "Plan usage" | `extra_usage` | IDs that start with `seven_day_`, label "Opus weekly" | `PT5H`, `P7D` |
| Codex 2.18.0 | `codex`, often without a label | `credits` | any other ID, such as a model's; the label is the model's name, or is missing | `PT<h>H`, `P<d>D`, `PT<m>M`; labels such as "5h limit" |

**Too old** means that `capabilities.quota` is missing. The bridge then opens no session for a reading, and a run doesn't ask. Only this case gives the update command.

**What the bridge passes on.** Everything below is written by the bridge, except the labels and IDs of models that the agent offers in that session. The models' list passes those on today.

- A pool is *paid* if its ID is the profile's paid one. It covers every model if it is the general one. For Claude, a pool whose ID starts with `seven_day_` covers one model, and any other unknown pool is left out: its label could name a plan or an organization. For Codex, every other pool is for one model.
- *Which model:* the pool's own name is its label, else its ID without a leading `limit:` or `seven_day_`, in both cases without a trailing " weekly". It is compared with the ID and the label of each model in the session's `model` option, as `_listed` gives them. Names are compared as lists of lower-case words of letters and digits. They match if the lists are equal, or if the pool's name is a single word that is among the model's words. So "Opus" matches "Opus 5", and "GPT-5.3-Codex-Spark" doesn't match "GPT-5.3-Codex". The pool covers every model that matches, because "Opus" can be a family. Without a match, or without a `model` option, it covers none. The offered models are at hand in both places: a reading and a run each get them from `new_session`.
- A pool's label is "Plan" for the general one, "Paid usage" for the paid one, and for a pool for one model the labels of the offered models it covers, joined with ", " and cut to 100 characters. If it covers none, it is "Another model". The agent's own label is always dropped, because it can name the student's plan.
- `state`: `available` and `exhausted` stay. Everything else, missing ones included, is `unknown`.
- `used`: a number from 0 to 100. Above 100 is 100, below 0 is 0, not finite is none. A meter whose own status is `exceeded` is at 100.
- `window`: the ISO 8601 text if it matches `^P(\d{1,4}[DWM]|T\d{1,4}[HM])$`, else none.
- `resets_at`: rounded up to the full minute, so that a try at the stated time works. None if it isn't after now or is more than 400 days ahead.
- At most 20 pools and 10 meters for each.

**When a run is refused.** A pool that isn't paid, covers the run, and is `exhausted` or has a meter at 100. A pool for one model covers the run only if the run chose a model whose ID is among the pool's `models`. "Another model" therefore refuses nothing.

**The sentence.** Among the full meters of all refusing pools, the one that resets last is named, and one with a reset time comes before one without. An exhausted pool without a full meter counts its only meter, if it has exactly one. With two or more it gives no window and no time. For a pool for one model the sentence names the label of the model the run chose, never the pool's.

| Case | Sentence |
| --- | --- |
| Resets today | `Claude's 5-hour limit is reached. It resets at 14:00.` |
| Resets on another day | `Claude's weekly limit is reached. It resets on 5 January at 14:00.` |
| Pool for one model, the run chose "Opus 5" | `Claude's weekly limit for Opus 5 is reached. It resets on 5 January at 14:00.` |
| No reset time | `Claude's 5-hour limit is reached. Try again later.` |
| No known window | `Claude's usage limit is reached. …` |

Times are in the time zone of this computer, on which Core and the bridge run.

**Words for a window:** `PT5H` "5-hour", `PT30M` "30-minute", `P1D` "daily", `P7D` and `P1W` "weekly", `P30D` "30-day", `P2W` "2-week", `P1M` "monthly", `P3M` "3-month". A meter's label is these words and "limit" with a capital first letter, such as "Weekly limit". If it is already taken in its pool, the second one is "Other weekly limit" and so on. With an unknown window it is "Limit". The agent's own label of a meter is never used.

**Time limits.** A reading has 10 seconds from when it gets its turn, because a reading of the models may be ahead of it. A click waits at most 10 seconds in total, then starts the run while the reading goes on. The check in the run's session has 10 seconds. The picker waits 10 seconds too, then says that the limit can't be read, and shows the limit if it still arrives.

**Codex's reader.** `codex-runs` is merged, so this card lands second and adds it, as the spec says.

**Names.** `S/` is `apps/server/src/groundly_server/`, `B/` is `services/bridge/src/groundly_bridge/`, `C/` is `packages/contracts/src/groundly_contracts/`, `W/` is `apps/ui/src/`.

| Item | Task | Shown by |
| --- | --- | --- |
| 14 | 2, 6 | `test_usage_rules.py`, `test_agent_limit.py::test_each_unpaid_meter_shows` |
| 15 | 2, 5, 6 | `test_run_limit.py`, `test_agent_limit.py::test_a_click_at_the_limit_says_when_it_resets` |
| 16 | 3, 5 | `test_usage.py::test_a_run_at_the_limit_gets_no_prompt`, `test_run_limit.py::test_a_run_that_starts_at_the_limit_fails` |
| 17 | 3, 5, 6 | `test_usage.py`, `test_run_limit.py`, `test_agent_limit.py` |
| 18 | 3, 5 | `test_usage.py::test_nothing_private_leaves_the_bridge`, `test_run_limit.py::test_nothing_private_is_kept` |
| 19 | 3 | `test_usage.py::test_the_linux_switches_reach_the_agent`, `test_signin.py::test_what_the_check_gives_the_program` |
| 20 | 7 | `test_real_claude.py`, one real run |
| 21 | 1 | `services/bridge/pyproject.toml`, `uv.lock`, `tests/bridge` |

---

### Task 1: The SDK that knows the limit's messages

**Files:**

- Modify: `services/bridge/pyproject.toml`, `uv.lock`
- Modify only if the new SDK needs it: `B/session.py`, `B/options.py`, `tests/fake_agent.py`

**Interfaces:** produces `connection.quota_status()` and, in `acp.experimental.v2.schema`, `QuotaStatusResponse`, `QuotaPool`, `QuotaMeter` and `QuotaCapabilities`.

The spec expected a release candidate. The final 1.2.0 came out on 27 December and has the messages.

- [x] **Step 1:** Pin `agent-client-protocol==1.2.0` in `services/bridge/pyproject.toml`. Run `uv lock --upgrade-package agent-client-protocol` and `uv sync --locked --all-packages`. *Look for:* `git diff uv.lock` changes that package alone.
- [x] **Step 2:** Run `uv run --locked pytest tests/bridge tests/relay -q` and, beside it, `uv run --locked pytest tests/packaging -q`. If a test fails, adapt the code to the new SDK and keep what the test expects. A test whose expectation would have to change is a reason to stop and report.
- [x] **Step 3:** Run the checks and commit: `build(bridge): pin the ACP SDK that can read an agent's limit`.

### Task 2: The shape of a limit, and when it refuses a run

**Files:**

- Create: `C/usage.py`
- Modify: `C/acp.py`
- Test: `tests/contracts/test_usage_rules.py`

**Interfaces — produces:**

- In `C/acp.py`, on `_Strict`:
  - `Meter(label: _Name, used: float | None, window: str | None, resets_at: AwareDatetime | None)`, with `used` from 0 to 100 and finite, and `window` held to the pattern in Decisions.
  - `Pool(label: _Name, paid: bool, models: list[_Name] | None, state: Literal["available", "exhausted", "unknown"], meters: list[Meter])`, at most 50 models and 10 meters. `models` holds the IDs of the offered models it covers. None is a pool that isn't for one model, and an empty list is one that matched none.
  - `AgentUsage(pools: list[Pool] = [], update_command: str | None = None)`, at most 20 pools. Its docstring says that the limit can't be read when no unpaid pool is exhausted and no unpaid meter has a share, and that the command is there only for an adapter that is too old.
  - `UsageRequest`: the same body as `OptionsRequest`. Use `OptionsRequest` itself if nothing differs.
- In `C/usage.py`, pure and without I/O but for the clock's default:
  - `window_words(window: str | None) -> str | None`
  - `reached(usage: AgentUsage, agent: str, model: Option | None, now: datetime | None = None) -> str | None`: the sentence, or None when the run may start. `agent` is the agent's label.

- [x] **Step 1: Write the failing tests** in `tests/contracts/test_usage_rules.py`. Set `TZ` to `Europe/Bucharest` with `time.tzset()` in a fixture that puts it back.
  - `test_each_window_has_its_words`: every pair in Decisions, and None for None, `P1Y` and `soon`.
  - `test_the_sentence_gives_the_reset`: every row of the sentence table, word for word. Add a weekly reset after the change to summer time, which names the local hour of that day.
  - `test_what_refuses_a_run`, parametrized: general pool exhausted → refused; meter at 100 in an `available` or `unknown` pool → refused; 99.9 → not; paid pool exhausted → not; general pool exhausted with a paid pool available → refused; no pools → not.
  - `test_a_models_pool_refuses_only_that_model`: an exhausted pool labelled "Opus 5, Opus 4.6" with the models `opus` and `opus-4-6`: refused for `opus`/"Opus 5", and the sentence names "Opus 5" alone; not refused for Sonnet or the default. An exhausted "Another model" with an empty list refuses nobody.
  - `test_the_latest_reset_is_named`: 5-hour and weekly both full → weekly. One full meter without a time beside one with → the one with.
  - `test_an_exhausted_pool_without_a_full_meter`: one meter at 97 → named with its reset; two → "usage limit" and "Try again later."
  - `test_a_usage_out_of_bounds_is_refused_by_the_contract`: `used` of 101 or NaN, 21 pools and a naive time each raise `ValidationError`.
- [x] **Step 2:** Run `uv run --locked pytest tests/contracts/test_usage_rules.py -q`. Expected: an import error.
- [x] **Step 3:** Write the models and the two functions. Month names come from a tuple in the file or `strftime("%B")`; the process sets no locale.
- [x] **Step 4:** Run `uv run --locked pytest tests/contracts -q` and the checks. Commit: `feat(contracts): say when an agent's limit refuses a run`.

### Task 3: The bridge reads the limit

**Files:**

- Create: `B/usage.py`
- Modify: `B/profiles.py`, `B/codex.py`, `B/options.py`, `B/session.py`, `B/app.py`, `tests/fake_agent.py`, `tests/bridge/harness.py`, `tests/bridge/test_profiles.py`, `tests/bridge/test_signin.py`
- Test: `tests/bridge/test_usage.py`

**Interfaces:**

- Consumes: `Meter`, `Pool`, `AgentUsage`, `OptionsRequest`, `window_words`, `reached` from Task 2.
- Produces:
  - `Talk` gains three required fields: `general_pool: str`, `paid_pool: str` and `model_pool: str`, what the ID of a pool for one model starts with. `CLAUDE_TALK` has `plan`, `extra_usage` and `seven_day_`. `codex.TALK` has `codex`, `credits` and an empty text, which every ID starts with.
  - `Profile` gains `update_command: str | None = None`. Claude's is `_INSTALL`, `npm install -g @agentclientprotocol/claude-agent-acp`. Codex's stays None: Groundly accepts only one version of it, and that one has the message.
  - `B/usage.py`: `pools_of(answer: schema.QuotaStatusResponse, talk: Talk, offered: list[Option], now: datetime) -> list[Pool]` and `has_limit(greeted) -> bool` for the answer to `initialize`. It imports neither `B/session.py` nor `B/options.py`, because `session.py` uses it.
  - `UsageReading(Reading)` in `B/options.py`. `_listed` and `_MODELS` move from there to `B/session.py`, beside `select_option`, so that a run can list the offered models without an import cycle.
  - `POST /providers/{agent}/usage`, body `OptionsRequest`, answer `AgentUsage`.
  - `create_app(..., usage_limit: float = 10.0)`.

**Decisions for this task:**

- `Reading` stays the one way to launch for a reading: the launch, the sign-in check, the turn, giving up and the deletion aren't written again. `UsageReading` replaces what is asked and the words for what couldn't be read ("the bridge could not read the agent's limit"). Its time starts once it has the turn and ends with `give_up()`.
- `UsageReading` asks `initialize`. Without `capabilities.quota` it answers `AgentUsage(update_command=profile.update_command)` and opens no session. Else it opens the session exactly as the models' reading does, asks `quota_status()` once and answers with `pools_of`, given the models in the session's `config_options`. It sets no model.
- Any failure of a usage reading is an HTTP error, as for the models. Core turns it into "can't be read".
- The route shares the waiting code of `/options`: a client that leaves gives the reading up. The whole request may last `options_limit + usage_limit`, then it is 504 with "`<label>` did not give its limit in time".
- `Run` keeps the answer to `initialize`. After `_settle` and before `_emit("started")` it asks `quota_status()`, within `usage_limit`, if `has_limit`. The offered models are those in the `config_options` of its own `new_session`. If `reached` gives a sentence for the profile's label and the run's model, the run fails with it. Every other end of the question, a timeout and an invalid answer included, lets the run go on, and nothing of it is logged but the exception's type. A stop during the question still stops the run.
- `SWITCHES` is now `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING` and `DISABLE_AUTOUPDATER`, each `"1"`, and the two that were there beside the old one.

**The fake agent** (`tests/fake_agent.py`, and its docstring):

- `"quota"` in the script makes it announce `capabilities.quota` and answer `quota/status`. Without the key it is an older adapter. The value is one of `{"pools": [...]}` in ACP's own wire form, `{"error": {"code", "data"}}`, which answers with the message `SECRET-AGENT-TEXT`, and `{"silent": true}`, which never answers.
- It records in the seen file the number of questions as `"quota_asked"`, and at `new_session` the environment variables whose name contains `DISABLE_` or `ENABLE_`, with their values, as `"switches"`.
- It writes no seen file before `new_session`, as today: three integration tests read "no file" as "no agent was given a prompt".

- [x] **Step 1: Extend the fake agent and the harness.** `Bridge` in `harness.py` gets `usage(agent="fake", deny=None)` beside `options`, and `Fake`'s profile an update command, which only the older adapter's answer may hold.
- [x] **Step 2: Write the failing tests** in `tests/bridge/test_usage.py`:
  - `test_claudes_answer_becomes_pools`: general pool with `PT5H` and `P7D`, "Opus weekly" and `extra_usage` with amounts, from an agent that offers `opus`/"Opus 5" and Sonnet. The Opus pool is labelled "Opus 5" and has the models `["opus"]`. The reply holds exactly the expected labels, shares, windows, times and `paid`, and no amount.
  - `test_codexs_answer_becomes_pools`, with `codex.TALK`: a `codex` pool without a label and with one `P30D` meter labelled "30d limit" gives "30-day limit"; `credits` is paid; a pool `limit:gpt-x` without a label covers the offered model `gpt-x` and has its label.
  - `test_a_pool_covers_the_offered_models_it_names`, on `pools_of`: "Opus weekly" covers "Opus 5" and "Opus 4.6" and has both labels; "GPT-5.3-Codex-Spark" covers that model and not `gpt-5.3-codex`; a pool that matches nothing, and any pool without offered models, is "Another model" with an empty list and keeps its meters.
  - `test_odd_values_are_cut`, on `pools_of`: every bound in "What the bridge passes on", a second weekly meter as "Other weekly limit", an unknown window as "Limit", an unknown Claude pool left out, a pool's label of 10,000 characters, and the joined labels of many models cut to 100.
  - `test_a_usage_reading_gets_no_token_no_tool_and_no_prompt`: as the same test for the models, on the usage route, with `quota_asked` 1 and no folder or process left.
  - `test_an_older_adapter_names_its_update`: 200, no pools, the command; no session was opened.
  - `test_an_unreadable_limit_is_an_error`, for an error, a silent agent with `usage_limit=5`, and an agent that exits: an error status, the sandbox deleted, no agent text in the reply or the log. In the silent case `quota_asked` is 1, so the question was reached: the limit covers the launch too, and the fake agent alone needs 1 to 1.6 s to start.
  - `test_the_time_starts_with_the_turn`: a models' reading is held at the gate for 6 s with `usage_limit=5`; the usage reading behind it still answers.
  - `test_a_run_at_the_limit_gets_no_prompt`: for both forms of the fake agent. The run fails with the sentence, `prompts` is empty, no `started` event came, and the sandbox is gone. With a paid pool available beside it, the same.
  - `test_a_models_limit_stops_only_that_model`: an exhausted "Opus weekly": a run with Opus fails before the prompt, one with Sonnet and one with the default complete.
  - `test_a_run_starts_when_its_limit_is_not_known`: no capability, empty pools, an error, and silent with `usage_limit=0.5`, which here covers the question alone: each run completes.
  - `test_a_stop_during_the_question_stops_the_run`: a silent agent; the outcome is `stopped` within the grace.
  - `test_a_quota_error_keeps_todays_sentence`: a prompt refused with code -32003 and `data.errorKind` `rate_limit` gives `_ERROR_KINDS["rate_limit"]` for Claude, and -32003 gives `codex.LIMIT` for Codex.
  - `test_the_linux_switches_reach_the_agent`: take the environment of `claude_profile(platform="linux")` on the stand-in install of `test_profiles.py`, without its `PATH` and folder values, as the fake's launch. For a run, a models' reading and a usage reading, `switches` holds the three names by their literal spelling with `"1"`, and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` is absent, also when the test's own process has it set.
  - `test_nothing_private_leaves_the_bridge`: a canary name, email, plan name and link in `description`, `url`, `_meta` and `meterId`, in the labels of a meter and of the general and the paid pool, in the ID and the label of an unknown Claude pool, of a `seven_day_` pool and, with `codex.TALK`, of an unknown Codex pool, and in an error's message and data. The last two pools are exhausted and arrive as "Another model" with their meters. None is in the usage reply, a run's events, the log or the spans.
- [x] **Step 3: Change the tests that pin the old switch.** In `test_profiles.py` the `SWITCHES` table names the new set. In `test_signin.py::test_what_the_check_gives_the_program` name the three switches literally and assert that the old one isn't in what the program received, with the old one set in the test's environment. It must not import its expectation from `profiles.py`.
- [x] **Step 4:** Run `uv run --locked pytest tests/bridge/test_usage.py tests/bridge/test_signin.py tests/bridge/test_profiles.py -q`. Expected: the new ones fail for the missing route, field or switch.
- [x] **Step 5: Build it**, as decided above.
- [x] **Step 6:** Run `uv run --locked pytest tests/bridge tests/relay -q` and the checks. Commit: `feat(bridge): read an agent's limit, and start no run at it`.

### Task 4: Check the reading with the real adapters

**Files:**

- Modify: `tests/bridge/codex_provider.py`, `tests/bridge/test_real_codex.py`
- Modify only if an assumption was wrong: Task 3's files, with a test

Before Core and the page are built on it. No prompt is sent to a real account, and no real Codex sign-in is used.

- [ ] **Step 1:** Install adapter 0.120.1 as Global Constraints say.
- [ ] **Step 2:** In a temporary folder outside the repository, write a short script that starts the real Sandbox app and the bridge app with `claude_profile()` in this process, as `tests/bridge/harness.py` connects them but with the real sandbox, and posts to `/providers/claude/options` and `/providers/claude/usage`. It prints the model IDs and labels, and the usage reply. It must finish within a minute.
- [ ] **Step 3:** *Look for:* at least one unpaid meter with a share and a reset time; each pool for one model has the label of the offered models it should match by the rule in Decisions, and none that should match is "Another model"; nothing but the fields of `AgentUsage`; no process of the adapter and no `groundly-run-*` folder left. Repeat with the global 0.115.1: no pools, and the update command.
- [ ] **Step 4:** If a pool ID, a label or the matching differs from Decisions, fix Task 3's code with a test that holds the observed shape, with invented numbers. Put only the shapes in the task's note, never the account's numbers. If the limit can't be read at all, stop and report `blocked` with the error's type.
- [ ] **Step 5: Codex's own adapter.** Install `@agentclientprotocol/codex-acp@2.18.0` into another temporary folder, with `--before 2026-12-31` as in `INSTALL` of `B/codex.py`. Teach `codex_provider.py` to answer Codex's usage request with one 30-day window and credits; the recorded requests show its path. Add `test_the_limit_is_read` to `test_real_codex.py`: the bridge's usage route gives "30-day limit" with its share and a paid pool. Add `test_a_run_at_the_limit_sends_nothing_to_the_model`: at 100% the run fails with Codex's sentence and the provider got no model request. Run the file with `GROUNDLY_REAL_CODEX=1`, in two halves side by side if it takes longer than a few minutes.
- [ ] **Step 6:** Run the checks and commit: `test(bridge): read the tested Codex's limit`. Delete the script and the installs, and check that both global adapters are unchanged.

### Task 5: Core holds the reading and refuses the click

**Files:**

- Modify: `S/modules/runs/application.py`, `S/modules/runs/domain.py`, `S/modules/runs/ports.py`, `S/modules/runs/__init__.py`, `S/infra/bridge.py`, `S/container.py`, `S/hosts/api.py`, `tests/runs.py` (its Claude profile gets `update_command="npm install -g the-adapter"`), `tests/server/test_run_handlers.py`
- Regenerate: `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts`
- Test: `tests/server/test_run_options.py`, `tests/server/test_run_handlers.py`, `tests/integration/test_run_limit.py`

**Interfaces:**

- Consumes: `AgentUsage`, `reached`, the bridge's route.
- Produces:
  - `Agents.usage(agent: str, deny: tuple[str, ...]) -> AgentUsage`. Its contract: it never raises for an agent or a service that didn't answer; that is an `AgentUsage()` without pools.
  - `Readings[T]`, the generic form of today's `OptionLists`. `OptionLists` and `UsageReadings` are its two subclasses. The constructor takes an optional test that says whether a held value, with the moment its reading began, still counts.
  - `GetAgentUsage(agent: str)`, a query, with `GetAgentUsageHandler`.
  - `LimitReached(RuntimeError)` with `code = "limit_reached"`; the message is the sentence.
  - `GET /api/runs/agents/{agent}/usage` → `AgentUsage`.

**Decisions for this task:**

- A held usage counts for 60 seconds from when its reading began, by the wall clock, because a monotonic clock stands still while a Mac sleeps. It no longer counts if the clock went back, or once one of its reset times has passed. A changed adapter install reads again, as for the models. A usage without pools is held like any other.
- `RequestRunHandler`: after the agent and the choice are checked, and between its two admissions, get the usage and wait at most 10 seconds (`_LIMIT_WAIT`). Running out of time counts as unread and doesn't cancel the reading, which others may be waiting for. If `reached` gives a sentence for the provider's label and the chosen model with its label, raise `LimitReached`. `StartRunHandler` reads nothing: the bridge checks in the run's session.
- `HttpBridge.usage` uses both services for the whole reading, like `options`, with an HTTP deadline of 45 seconds, longer than the bridge gives it. `BridgeUnavailable`, `SandboxUnavailable`, an HTTP error, another status and an invalid reply all give `AgentUsage()`. Nothing of the reply goes into a log.
- The closed folders are collected inside the reading, as for the models. If that fails, no agent is launched and the limit is unread: `SourcesFileInvalid` for a damaged `sources.toml`, `OSError` for one that can't be opened. Let it leave `UsageReadings.get`, which holds only what was read, and turn it into `AgentUsage()` in the one function that the click and the query share. The click then queues as today, the job fails and names the file, and the usage route answers 200 with no pools and no command. A click with a chosen model still gets today's answer if the models' reading fails for the same cause.
- `GetAgentUsageHandler` checks the agent first, so an agent that can't run answers 503 or 409 as `/options` does.
- `LimitReached` is 409 in `_STATUS`, with its `code` in the body.
- The container provides `UsageReadings` once for each Core, beside `option_lists`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/server/test_run_options.py`: `test_a_usage_is_held_for_a_minute`, `test_a_usage_is_read_again_after_a_reset`, `test_a_usage_is_read_again_when_the_clock_went_back`, `test_an_unread_usage_is_held_too`. Move the clock with a monkeypatched function, never with a sleep. The existing tests of `OptionLists` stay as they are.
  - `tests/server/test_run_handlers.py`: the stand-in `Agents` gets `usage`, which records its reads and answers `AgentUsage()` unless told otherwise. New: `test_a_click_at_the_limit_queues_nothing` (also with a paid pool available), `test_a_models_limit_refuses_that_model_only`, `test_an_unread_limit_queues_the_run`, `test_closed_folders_that_cannot_be_read_queue_the_run` (for `SourcesFileInvalid` and `PermissionError`: no usage is read from the agent, the run is queued, the query answers `AgentUsage()`, and once the folders can be read the next query reads the limit), `test_a_slow_reading_does_not_hold_the_click` (the wait shortened; the run is queued, the reading finishes and is held), `test_the_course_is_free_while_the_limit_is_read`, `test_a_queued_run_reads_no_limit_in_core`.
  - `tests/integration/test_run_limit.py`, all real but the agent:
    - `test_a_click_at_the_limit_is_409_with_the_reset_time`: status, `code`, the sentence, and no run in `/api/jobs`.
    - `test_a_run_that_starts_at_the_limit_fails`: request it below the limit while another run holds the course or the lane, set the script to an exhausted pool, let it start. It fails with the sentence and `prompts` is empty.
    - `test_the_limit_is_read_once_a_minute`: two requests for the usage at once and a click cause one launch for the usage.
    - `test_opening_a_course_reads_no_limit`: the page's ordinary routes cause no launch.
    - `test_an_unread_limit_starts_the_run`: an older adapter, an error and empty pools. The usage route answers 200 without pools, with the command for the first alone, and the run succeeds.
    - `test_nothing_private_is_kept`: the canaries of Task 3 for a reading, a refused click and a run that ends at the limit. They are in no reply, no log, no span of `traces.db` and no byte of `jobs.db` with its WAL. Use `until_jobs_traced` before reading the spans.
- [ ] **Step 2:** Run the three files. Expected: the new tests fail for the missing names and route.
- [ ] **Step 3: Build it.** Regenerate the OpenAPI file and the types.
- [ ] **Step 4:** Run these side by side: `uv run --locked pytest tests/server/test_run_options.py tests/server/test_run_handlers.py tests/server/test_run_lane.py tests/architecture -q`, `uv run --locked pytest tests/integration/test_run_limit.py tests/integration/test_run_choice.py tests/integration/test_runs.py tests/integration/test_events.py tests/security -q`, and `uv run --locked pytest tests/e2e/test_confined_run.py tests/integration/test_core_process.py -q`. A click now launches the agent once more than before, so check each assertion on `rc.launches` and `rc.seen` that fails: count the reading, don't loosen the assertion. `test_runs.py::test_an_unreadable_sources_file_fails_the_run_and_starts_no_agent` stays unchanged and passes in both of its cases.
- [ ] **Step 5:** Run the checks. Commit: `feat(runs): refuse a run at the agent's limit, with the reset time`.

### Task 6: The picker shows the limit

**UI:** yes

**Surfaces:** browser

**Files:**

- Create: `W/lib/runs/AgentLimit.svelte`
- Modify: `W/lib/runs/AgentPicker.svelte`, `W/lib/runs/queries.ts`, `tests/browser/test_agent_picker.py`
- Regenerate: `apps/server/src/groundly_server/static`
- Test: `tests/browser/test_agent_limit.py`

**Interfaces:** consumes `GET /api/runs/agents/{agent}/usage` and `when` from `W/lib/activity/words.ts`. Produces `usageQuery(agent, open)` with the key `["agent-usage", { agent }]`. Like `optionsQuery` it never throws: a failed request is an answer without pools.

**Decisions for this task:**

- `AgentLimit` stands in the panel under the effort, for an agent that is available. It replaces the fixed sentence about Codex.
- It reads only while the panel is open and after the models' request has been answered, so that the models come first. It reads again on each opening and after Refresh. It doesn't read again by a timer.
- It has the heading "Limit" and a line for each meter with a share, of pools that aren't paid, in the order they came. The line is `<label>: <n>% used · resets <when>`, with the pool's label and ` · ` before it for a pool whose `models` isn't null, such as `Opus 5 · Weekly limit: …` or `Another model · Weekly limit: …`, and without the last part if there is no reset time. `<n>` is rounded down, so that only a full meter says 100%. Under it is a bar of that width. The line carries the meaning, so the bar is `aria-hidden`. A full meter's bar has the page's destructive color, and the line says 100%.
- An unpaid pool that is exhausted and has no full meter shows `Limit reached`, above its meters with a share if it has any. For a pool whose `models` isn't null, its label and ` · ` come before it.
- With none of these, it says `<agent label>'s limit can't be read`, and with a command `Update its adapter to see it:` and the command as `code`, as the panel shows an install command.
- While the first answer is awaited it says `Reading <agent label>'s limit…` as plain text, for at most 10 seconds from when that text appears, the wait for the models included. Then it says that the limit can't be read, without a command. The request goes on, and its answer replaces the sentence. A timer in the component does this, and it is cleared when the answer comes or the panel closes. The text isn't a second `role="status"`: existing tests and screen readers follow the one that is there.
- A refused click shows Core's sentence where failures show today. `startRun`'s `onError` also invalidates `agent-usage`. The run button stays enabled at the limit: the click decides.

- [ ] **Step 1: Write the failing tests** in `tests/browser/test_agent_limit.py`, with the helpers of `test_agent_picker.py`:
  - `test_each_unpaid_meter_shows`: windows of 5 hours, 7 days and 30 days and a pool for Opus, from the fake agent. Each line has its label, share and reset time in the browser's time zone, today as a time and another day with its date. Extra usage and its amounts are nowhere on the page.
  - `test_a_click_at_the_limit_says_when_it_resets`: the alert holds the sentence, no job is queued, and the choice stays.
  - `test_a_models_limit_leaves_the_others`: Opus is refused, and after choosing Sonnet the run starts.
  - `test_an_older_adapter_shows_its_update`: the sentence and the command, and the run starts.
  - `test_an_unread_limit_says_so`, for an error and for empty pools, and with the route answering 503.
  - `test_a_slow_limit_says_so_after_ten_seconds`: the test holds the usage route's answer and moves the page's clock with `page.clock`. At 9 seconds the picker says "Reading"; at 10 that the limit can't be read; once the answer is let go, its meters show and the sentence is gone. The same sentence shows while the models' answer is held.
  - `test_an_exhausted_pool_shows_it_above_its_meters`: an exhausted pool with two windows at 97% and 40% shows "Limit reached" above both lines, and one without meters shows it alone. With a full meter it doesn't show.
  - `test_a_pool_without_an_offered_model_is_another_model`: its meters show as "Another model", its own label is nowhere on the page, and a run starts although it is exhausted.
  - `test_ninety_nine_point_nine_is_not_full`: it says 99%.
  - `test_the_limit_is_read_only_with_the_panel_open`: no request before the picker opens; one after; another after closing and opening.
  - `test_a_label_with_markup_is_text`: the label of an offered model with markup, which a pool matches, shows as text in the line.
  - `test_the_limit_fits_a_small_phone`: at 320 px no sideways scrolling, with the longest label and the command.
- [ ] **Step 2: Change the tests that pin today's sentence.** `test_codexs_limit_can_not_be_read` becomes `test_codexs_limit_shows`: Claude and Codex each show their own meters when chosen. `test_an_unavailable_codex_has_no_limit_sentence` stays. In others, "the limit can't be read" now also shows for a fake Claude without `quota`; change an assertion only where it says the opposite.
- [ ] **Step 3: Build the component,** then run `(cd apps/ui && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commit the build with the source.
- [ ] **Step 4:** Run side by side: `uv run --locked pytest tests/browser/test_agent_limit.py tests/browser/test_agent_picker.py -q` and `uv run --locked pytest tests/browser/test_runs.py tests/browser/test_course_tabs.py tests/architecture/test_openapi_drift.py -q`. Run the checks.
- [ ] **Step 5:** Take pictures of the open picker at 1280 px and 320 px, dark and light, with three meters, with one full, and with the update command. Look at them and fix what is cut, crowded or hard to read. Commit: `feat(ui): show the agent's limit in the picker`.

### Task 7: Check it for real, and the documents

**Surfaces:** browser

**Files:**

- Create: `tests/bridge/test_real_claude.py`
- Modify: `B/profiles.py` (`CLAUDE_TOOLS` and its comment), `tooling/real_run.py`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`

**Decisions for this task:**

- `test_real_claude.py` is skipped unless `GROUNDLY_REAL_CLAUDE=1`, and marked `slow`. It runs the adapter that is first on the `PATH` and the Claude inside it, in the unconfined harness, against a stand-in for Anthropic's Messages API on loopback that records each request and streams one short text answer. The launch is `claude_profile()`'s, with `ANTHROPIC_BASE_URL` at the stand-in, an invented `ANTHROPIC_API_KEY`, and `HOME`, `CLAUDE_CONFIG_DIR` and `CLAUDE_SECURESTORAGE_CONFIG_DIR` in the test's folder, so that neither the student's sign-in nor their Keychain item is read. `HTTPS_PROXY` and `HTTP_PROXY` name a second listener on loopback that refuses and records every request, with `NO_PROXY=127.0.0.1`. Each test prints the hosts asked for there, and none of those requests leaves this computer.
- `tooling/real_run.py` gets a flow `limit`. It prints the usage reply of the chosen agent and sends no prompt. The script also accepts Claude on macOS. `--expired` stays for Claude on Linux. Its docstring says both.

- [ ] **Step 1: The tools Claude is offered.** Install adapter 0.120.1 as Global Constraints say. Write `test_real_claude.py`:
  - `test_a_run_is_offered_only_groundlys_tools`: a run with the harness's two tools. Every request that carries tools names exactly `mcp__groundly__search` and `mcp__groundly__submit_tree`. A student's `CLAUDE.md`, settings, hook and MCP server in the stand-in home leave no trace in any request. This is what `settingSources`, `tools`, `strictMcpConfig` and the run's own config folder promise.
  - `test_every_tool_claude_has_is_known`: the same launch without `tools: []` in the session's options. Every tool name in the request without the prefix `mcp__` is in `CLAUDE_TOOLS`.
- [ ] **Step 2:** Run it with `GROUNDLY_REAL_CLAUDE=1` and the install first on `PATH`. Add to `CLAUDE_TOOLS` what the second test finds, and the tools that `sdk-tools.d.ts` of `@anthropic-ai/claude-agent-sdk` 0.3.355 inside the install names. Remove none: a student may still have the older adapter. The comment names 0.120.1. If the first test fails, stop and report: a safety option no longer reaches Claude.
- [ ] **Step 3: One real run, on the page.** With a temporary home on a free port, adapter 0.120.1 first on `PATH`, and the stub extractor and hash embedder as `tooling/real_run.py` sets them: start Groundly, index an invented course, open its page in a browser. `groundly status` must show your port before you go on. *Look for:* the picker shows Claude's meters with shares and reset times, and nothing of the account. Click "Create topic map" once, with the default model. *Look for:* the run finishes, the map is stored, and no violation is recorded. Then search `logs`, `traces.db` and `jobs.db` of that home for the account's email address and for "Plan usage", and print only whether they are there. They must not be.
- [ ] **Step 4:** With the global 0.115.1 first on `PATH` and a new home: the picker names the update command. Send no run. Check that `groundly status` shows your port, stop both servers, and check that no process of the adapter and no run folder is left.
- [ ] **Step 5:** Run `uv run --locked python tooling/real_run.py limit` on this Mac with 0.120.1, so that Paul's command is known to work.
- [ ] **Step 6: The documents.**
  - `docs/v2/architecture-map.md`: the two rows whose phase is `usage-limit` say `8b`, as the delivered rows of that component do. The endpoint sentence names `POST /providers/{id}/usage` without "from `usage-limit`". The 8b row lists the limit as delivered and no longer as still to build.
  - `docs/v2/parity.md`, row `POST /api/runs/refresh`: the limit is read by `GET /api/runs/agents/{agent}/usage`, at most 60 seconds old, and again after an updated adapter. Add `tests/integration/test_run_limit.py::test_the_limit_is_read_once_a_minute`. If another row still promises the limit for later, update it too.
- [ ] **Step 7:** Run side by side: `uv run --locked pytest tests/architecture -q` and `uv run --locked pytest tests/bridge -q`. Run the checks. Delete the installs and temporary homes, and check that both global adapters are unchanged. *Look for:* `git diff --stat "$(git merge-base HEAD origin/main)" -- docs/superpowers/specs AGENTS.md CLAUDE.md .claude .github .servo` is empty.
- [ ] **Step 8:** Commit: `test(bridge): hold the newer Claude adapter to Groundly's tools` and `docs: the agent's limit is built`.
