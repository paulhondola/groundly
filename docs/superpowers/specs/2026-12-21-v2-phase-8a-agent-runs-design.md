# Groundly v2 Phase 8a — One sandboxed agent run

**Design approved · 21 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 7](2026-12-18-v2-phase-7-tests-and-mastery-design.md) · [v1 ACP driver](2026-12-05-acp-agent-driver-design.md) · [v1 run queue](2026-12-04-page-run-queue-design.md) · [Parity matrix](../../v2/parity.md)

## Intent and scope

A student presses a button on Groundly's page and their own Claude does the chore: it maps the course, writes questions on a topic or grades written answers. The agent runs in an operating-system sandbox, sees only the tools of that chore for that subject, and writes only through the gates.

Phase 8 is delivered in three parts. This spec is the first: every new pattern, carried by one agent on one platform.

| Part | Delivers |
| --- | --- |
| **8a** (this spec) | One sandboxed Claude run on macOS, end to end |
| 8b | Codex, the agent switcher with model and effort, usage and the quota check, live agent text. Antigravity joins when it speaks ACP v2. |
| 8c | The Linux sandbox |

| In 8a | Not in 8a |
| --- | --- |
| Runs as jobs in their own lane, with stop and remove | Choosing an agent, a model or an effort: 8b |
| The run token, and the tools each chore may use | Usage display and the quota check before each start: 8b |
| The Sandbox service on macOS (Seatbelt) | Linux: 8c. Windows: not planned |
| The ACP bridge service, speaking ACP v2, with the Claude profile | Codex and Antigravity profiles: 8b |
| `GET /api/events`, with the jobs panel moved onto it | The agent's live text and thinking: 8b |
| Three buttons on the page and the run strip | Updating an existing map from the page: stays in chat |

## What was checked first

All on an Apple M1 Pro, macOS 27.3, with `claude` 2.1.353 and `claude-agent-acp` 0.115.1. The scripts are throwaway and not in the repository.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Does Claude work with the home folder closed? | Yes. Under a Seatbelt profile that denies the home folder, it logged in through the Keychain and answered in 4 s. `~/.groundly`, `~/Documents`, `~/.ssh`, `127.0.0.1`, `::1` and listening on a port were all refused. | The home folder is closed by default, not three named folders. |
| Can the user's temp folders be closed too? | Yes, once `TMPDIR` and `CLAUDE_CODE_TMPDIR` point at the run's own folder. Without the second, Claude fails at start. | The sandbox closes them. The Claude profile sets both variables. |
| Does the relay work over a unix socket? | Yes, with the pinned FastMCP 4.2.8, also from inside the sandbox. Claude's only tool was the relayed one, and it had no shell. | No loopback port is opened for a run. |
| Which ACP version do the agents speak? | Asked for v2, `claude-agent-acp` 0.115.1 and `codex-acp` 2.13.0 answer v2. `agy` 1.5.31 answers v1. | The bridge speaks v2 only. Antigravity waits. |
| Does a whole v2 turn work with the Python SDK? | Yes, with `agent-client-protocol` 1.2.0rc1 (`acp.experimental.v2`). The system prompt field, a stdio MCP server, a config option and the turn's end as a state update all worked. | The bridge uses the SDK, pinned exactly. |
| Does the agent ask before it calls a tool? | Only in permission mode `default`. A session starts in `auto`, where the tool ran unasked. Not for every call: after `session/set_config_option` set `mode` to `default`, Claude still ran `ToolSearch` and a read-only `Bash` command unasked (Claude Code 2.1.337 against a local stand-in for its API). The session therefore offers only the flow's tools, and the bridge judges every reported call as well. | The bridge sets the mode and checks the reply before it sends the prompt. |
| Does an allowed tool run, and how is a call named? | Yes. In `default` mode, answering `allow_once` let the relayed tool complete. The adapter names a call on its first update and in the permission subject, and leaves the name out of later updates. Checked on 22 December. | The bridge keeps each call's name by its id. |
| How much memory does a run take? | 539 MB at peak for adapter, Claude and relay together on a tiny prompt. | Five runs need about 2.7 GB. Stated as a risk. |
| Could Apple's `container` replace Seatbelt? | Not for this. It runs Linux containers in a VM, so the student's Keychain login and installed Claude are not there. It needs an admin install on Apple silicon. Read from its documentation only. | Seatbelt for 8a. Containers are looked at again for 8c. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Protocol | ACP v2 only. Both adapters speak it, and its turn model replaces three per-agent workarounds v1 carried: the system prompt is a session field, modes are config options, and a turn ends with a state update. | v1 for every agent: stable and Antigravity speaks it, but the bridge would be written a second time when v1 is retired. Cost of v2: it is a Preview that can still change, the SDK is a release candidate, and Antigravity waits. |
| Sandbox on macOS | Seatbelt through `sandbox-exec`. It ships with macOS and confines the student's own installed agent. | Apple `container`: stronger isolation, but another agent, another login and an admin install. |
| File policy | The home folder and the temp folders are closed, and each agent profile opens what it needs. "The agent can read nothing of yours" can be tested. | Three named denials (`~/.groundly`, linked folders, loopback): the rest of the home stays readable. |
| Where the sandbox lives | Its own service, as the architecture decided. The bridge asks it to launch and never starts an agent itself. | A library inside the bridge: one process fewer, but the process that speaks to the agent would also write its own confinement. |
| Path to Groundly | A unix socket in the run's folder. The bridge listens on it and forwards to Core's `/mcp` with the run token. | A loopback port per run: the sandbox would have to open loopback, which is the thing it denies. |
| Where the token is checked | One Mediary behavior, for every message, whatever host sent it. | In each MCP tool: eleven places to forget one. |
| Start, stop and remove | The job routes. A run is a job, so `cancel` removes a waiting run and stops a working one. | v1's separate `/api/runs` routes: a second vocabulary for the same states. |
| First map only | Core decides from the run's scope. The `submit_tree` tool keeps its parameters. | v1's `if_unmapped` tool parameter: any agent could omit it. |
| Live updates | One `GET /api/events` stream that says what changed. The page then reads the state. | A stream that carries the state: two sources of truth after a reconnect. |
| The page's words for a step | The page maps a tool name to a sentence. | Core or the bridge sends sentences: wording would live in three places. |

## Structure

| New | Holds |
| --- | --- |
| `apps/server` `modules/runs` | The chores, their tools and prompts, the checks before a run, run tokens and the scope check |
| `apps/server` `modules/jobs` | The run lane beside the index lane; still the only writer of `jobs.db` |
| `apps/server` `infra/` | The supervisors and HTTP adapters for the two services, and the event hub |
| `services/bridge` (`groundly_bridge`) | ACP v2 client, agent profiles, binary checks, the permission seam, the per-run socket, neutral events |
| `services/sandbox` (`groundly_sandbox`) | The Seatbelt profile, launching, stdio relay, killing a process tree |
| `packages/contracts` | The `acp` and `sandbox` transport models, the run and event API models, and the three skills |

Both services are workspace members and part of the one student install. They are child processes of Core under the existing `Supervisor`, on a loopback port with a token, started on first use and stopped after 300 seconds idle. `build_app` receives their supervisors as it receives the RAG worker, so tests pass their own.

Core imports no ACP SDK. The bridge and the sandbox import nothing from Core.

**What `runs` needs from outside**, as its own narrow ports:

| Port | Gives | Implemented by |
| --- | --- | --- |
| `RunJobs` | Queue a run, find a duplicate | `jobs` |
| `SubjectFacts` | Whether the subject exists, is indexed and has a map; a topic and whether it has subtopics; how many answers await review; every linked folder | `subjects`, `grounding`, `practice` |
| `Agents` | The agents with their availability; start, follow and stop a run | the bridge adapter |
| `SandboxSupport` | Whether this platform has a sandbox, and the cause when it has none | the sandbox adapter |

The three skills move from `apps/cli` to `packages/contracts` as package data. The CLI installs them from there and the bridge reads them from there. Their text does not change.

## A run from click to end

```mermaid
sequenceDiagram
    participant P as Page
    participant C as Core
    participant B as Bridge
    participant X as Sandbox
    participant A as Agent

    P->>C: POST /api/subjects/{subject}/runs
    C-->>P: job, queued
    C->>C: lane starts it, StartRun, token issued
    C->>B: POST /runs (prompt, skill, tools, token)
    B->>X: launch, with the profile's allowances
    X->>A: sandbox-exec
    B->>A: ACP v2 over the relayed stdio
    A->>B: MCP over the run's socket
    B->>C: /mcp with the token
    B-->>C: events
    C-->>P: /api/events
    B-->>C: ended
    C->>C: token revoked, outcome recorded
```

## Starting a run

`POST /api/subjects/{subject}/runs` with `{"flow": "map" | "write" | "grade", "topic_id": int | null}` dispatches `RequestRun`. It is a route only the page uses, so it needs the page's Origin and a JSON body. It answers `202` with the queued job.

| Flow | `topic_id` | Refused unless | Prompt |
| --- | --- | --- | --- |
| `map` | absent | the subject has indexed materials and no map | the first-map prompt |
| `write` | required | the topic exists, and it, or one of its subtopics when it has them, has fewer than 10 usable questions | the leaf prompt, or the big-topic prompt when the topic has subtopics; the target is 10 usable questions |
| `grade` | absent | at least one answer awaits review | the grading prompt |

The prompts are fixed templates, begun from v1's (`git show d4cc0fb:groundly/web/runs.py`) and filled only with the validated subject name and the topic id. They live in `runs`' domain. A run has only its flow's tools and a skill's first steps ask for more, so each prompt skips the skill's connection and subject checks and allows only the supplied tools. The write prompts also skip the map check, use `progress` where the skill or a tool says `outline`, and count usable questions (`question_count` minus `changed_question_count`).
 The skill of the flow is the session's system prompt. Course text reaches the agent only through tools.

Every request is also refused, naming the cause, when:

- the same chore is already waiting or working: same flow, subject and topic (`409`, with that job's id)
- ten runs are already waiting (`409`)
- the subject has a queued or running import, or a job under another spelling of its name (`409`, with that job's id)
- no agent can run: the platform has no sandbox, Claude or its adapter is missing, or a check failed (`503`)
- Groundly is stopping

The checks of the table run again when the lane starts the run, because a run can wait for a long time. A run that no longer passes fails with the cause and starts no agent.

## The run lane

A run is a job of kind `run`. It uses the job states and the job routes.

- Up to 5 runs work at once and up to 10 wait.
- A subject has one working job across both lanes. A run does not start while its subject has a working or waiting index job. An index job waits for its subject's working run.
- The lane starts the oldest waiting run whose subject is free, so a blocked run does not hold the others back.
- A run is stopped 20 minutes after it starts and fails with that cause.
- When Core can no longer follow a run at the bridge, it tells the bridge to stop it and fails the run.
- `POST /api/jobs/{id}/cancel` removes a waiting run at once. A working run becomes `cancelling`: Core tells the bridge to stop it, the bridge asks the agent to cancel and, after 5 seconds, has the sandbox kill it. It ends `cancelled`.
- `POST /api/jobs/{id}/retry` refuses a run: "job N is an agent run — start it again from the page".
- When Groundly stops, every unfinished run is recorded `interrupted` and its agent is killed. Nothing resumes at the next start.
- A subject cannot be removed while it has a waiting or working run, as with index jobs.

| Outcome | State |
| --- | --- |
| The agent ended its turn | `succeeded` |
| The student stopped it | `cancelled` |
| The agent refused, ran out of turns or tokens, or failed; the time limit; a service crashed; an isolation violation; the checks at start | `failed`, with the cause |
| Groundly stopped | `interrupted` |

Gate writes that were committed stay in every case. A stop that arrives while a gate is committing does not undo the commit, and the run still ends once.

`jobs.db` goes to schema 5, upgraded in place from 3 or from either 4 (Phase 9a and this phase each had builds that used 4), adding what is missing. A run's row adds its flow, topic id, agent, gate writes and isolation result. Gate writes are four counts: maps stored, questions stored, questions rejected (a call refused as a whole counts none), reviews recorded. The isolation result is `held`, or `violated` with one of the codes below. The agent's text is never stored.

## The run token

When the lane starts a run, Core issues a token: 32 random bytes, kept in memory only, never written to `jobs.db`, a log or a trace. Its scope is one subject and one flow. Core revokes it when the run ends, however it ends.

The bridge sends it as `Authorization: Bearer` on every request to `/mcp`. The agent never holds it. A request to `/mcp` without that header is an ordinary local host, as today.

| Flow | Tools |
| --- | --- |
| `map` | `outline`, `search`, `get_page`, `submit_tree` |
| `write` | `topic`, `progress`, `search`, `get_page`, `submit_questions` |
| `grade` | `answers_to_review`, `review_answers`, `get_page` |

No run gets `remove_questions` or `list_subjects`. The tool surface stays at 11.

- **Listing.** With a token, `/mcp` lists only the flow's tools.
- **Checking.** The MCP host passes the token on. One Mediary behavior resolves it and refuses a message that is not one of the flow's, or that names another subject. For `get_page` the subject is the one in the citation; a citation that does not parse is an ordinary error, not a violation. An unknown or revoked token is refused.
- **A refusal ends the run.** It is an isolation violation: Core revokes the token, stops the run and records `violated`.
- **Counting.** The same behavior counts the run's gate writes from each result. A gate call runs on when its request is given up, so that a committed write is still counted; one that has not committed by then may no longer commit.
- **First map only.** Under a `map` token the host marks `SubmitTree` as a first map. The topic gate refuses it inside its own transaction when the subject has a map, with reason `map_already_exists`. This is a gate rejection, not a violation.

## The bridge

| Route | Does |
| --- | --- |
| `GET /health` | The runs it is working on |
| `GET /providers` | Each agent with `available` and, when not, a cause and an install command |
| `POST /runs` | Starts a run |
| `GET /runs/{id}/events` | The run's events as they happen, ending with `ended` |
| `POST /runs/{id}/stop` | Stops it |

`GET /providers/{id}/usage` arrives with 8b.

**The Claude profile** holds what is specific to Claude: the two binaries, the session options, the environment and the sandbox allowances.

- **Binary checks**, as in v1 (`_resolve_qualified` in `groundly/web/acp_driver.py`). `claude` and `claude-agent-acp` are found on the `PATH` Core was started with and resolved to real paths. The adapter must be the npm package `@agentclientprotocol/claude-agent-acp`. A spoof placed earlier on the `PATH` that is not that package is rejected. A profile that does not enforce isolation is rejected.
- **Session.** `initialize` asks for version 2. Any other answer makes the agent unavailable, with "update claude-agent-acp", until the adapter's package version changes or the bridge restarts. The session has the run's folder as `cwd`, one stdio MCP server (the relay), the skill as system prompt in `append` mode, and Claude's hardening options: no settings sources, no built-in tools, strict MCP configuration, no stored session. The options go as the request's `_meta.claudeCode.options`; the adapter silently ignores them anywhere else, so a test asserts that the agent receives them there. The launch also sets `ENABLE_TOOL_SEARCH=false`: no tool is deferred behind a tool-search tool, which no flow has, whatever the account's server-side flags say.
- **Model and effort** are the agent's defaults.
- **Which Claude runs.** `claude-agent-acp` starts the Claude Code shipped inside its own package, not the installed `claude`, which the checks require and the sandbox opens read-only (read from the adapter 0.115.1). The run signs in with the student's own account. `CLAUDE_CODE_EXECUTABLE` is not passed on.

**A failed turn's cause** is a fixed sentence chosen from the error's code and its `data.errorKind`, never its message: signed out, a rate or usage limit, a billing problem, the provider unavailable, or otherwise that the request to the provider failed.

**The permission seam.** Before the prompt, the bridge sets `mode` to `default` and checks the reply. If the mode did not take, the run fails and no prompt is sent. It then answers each permission request: `allow_once` for a tool on the run's list, `cancelled` for anything else. A mode reported as anything but `default` after the prompt ends the run `failed`, "the agent left the permission mode".

**Violations.** The bridge ends the run as violated on a permission request or a tool call for anything outside the run's list, and when a turn ends with a call that was reported and never named. A call the agent never reports is invisible to the bridge, which forwards it: the token's scope at Core is what stops it. Core does the same on a refused message. At its first violation the bridge writes one line to `bridge.log`: what saw it (an update, a permission request, or a call unnamed when the turn ended) and the tool's name if it is one of the Claude Code tools the pinned adapter ships, else `other`. No other text of the agent's reaches a log, and none reaches a trace.

| Code | Seen by | Meaning |
| --- | --- | --- |
| `foreign_tool` | bridge | The agent asked for, or called, a tool outside the run's list |
| `outside_scope` | Core | A message under the token was not the flow's, or named another subject |

**The run's socket.** The bridge listens on a unix socket in the run's folder. Everything that arrives there goes to Core's `/mcp` with the token added, and nothing else can be reached through it. Inside the sandbox the agent starts the relay, `python -m groundly_mcp`, with `GROUNDLY_MCP_SOCKET` naming the socket. With that variable the relay connects there. Without it, it behaves as today.

**Events** are neutral, with no ACP types, and Core validates each one against the `acp` contract:

| Event | Carries |
| --- | --- |
| `started` | nothing |
| `tool` | the tool's name and `started`, `finished` or `failed` |
| `violation` | the code |
| `ended` | `completed`, `stopped`, `failed` or `violated`; a short cause; the agent's last message, cut to 2,000 characters |

Tool events are for display only. What a run wrote is what Core counted under its token.

## The sandbox

| Route | Does |
| --- | --- |
| `GET /health` | What it is running, and whether this platform is supported |
| `POST /sandboxes` | Creates the run's folder and starts a command confined |
| stdin and stdout of a sandbox | Relayed to the bridge as bytes; the end of stdout is the process's exit |
| `DELETE /sandboxes/{id}` | Kills the process tree and removes the run's folder |

A sandbox whose output nothing has asked for in 60 seconds is ended the same way, running or exited: only the bridge deletes one, so this is what ends the agent of a bridge that died. A request being held counts as asking, and a live bridge asks again as soon as each reply arrives.

On macOS it writes a Seatbelt profile and starts the command with `/usr/bin/sandbox-exec`. On any other platform it answers "unsupported" with the cause and starts nothing.

**The policy it always applies:**

| Area | Rule |
| --- | --- |
| Writing | Refused everywhere, except the run's folder, what the launch adds, and `/dev/null`, `/dev/zero`, `/dev/tty`, `/dev/dtracehelper` and `/dev/fd` |
| Mounting | Mounting, remounting and unmounting are refused: a mount in the run's folder would outlive the run and hold up the folder's removal |
| Home folder, `/Volumes`, `/Users/Shared` | Closed for reading and writing |
| Temp folders (`/private/tmp`, `/private/var/tmp`, `/private/var/folders`) | Closed, except the run's own folder, which is its working directory |
| Network | The IPv4 internet is open. Loopback and this computer's own addresses are refused under every spelling, and so is all outbound IPv6: Seatbelt does not recognise an IPv4-mapped spelling of a local address. Listening is refused. |
| Other terminals | Not read, written or controlled: a terminal's device gives what the student types in it |
| Unix sockets | Refused, except DNS and the run's socket |
| Environment | Built from a short allowlist, with `TMPDIR` set to the run's folder. No variable of Core or of a service reaches the agent. |
| System services | Only those for the user's name, the Keychain and certificate checks: `com.apple.system.opendirectoryd.libinfo`, `com.apple.SecurityServer`, `com.apple.securityd.xpc`, `com.apple.trustd.agent`, `com.apple.TrustEvaluationAgent`. Registering a service is refused. |
| Other programs | Opening an application, sending an Apple event and creating a job are refused |
| Preferences | Neither read nor written |
| Signals | Only to processes of the same sandbox |
| Process information | Only about processes of the same sandbox; process arguments and environments can't be read through `sysctl` |

The file and network rules bind only the confined process, so nothing outside the sandbox may act for it: that is what the last five rows are for. A confined process therefore can't check on its parent by signalling it. The five service names are chosen for a sign-in over TLS and are untested with the real Claude; if it fails, the missing service is added by name, and the list is not opened. The system proxy, PAC and VPN are untested too.

**What a launch may add:** paths to read, paths to write, and environment variables. For Claude: its install, the Node runtime that runs the adapter and, read-only, Groundly's own code for the relay. Writable, of the student's own files, is only what staying signed in takes: the Keychain folder, and in the config folder (`~/.claude`, or the student's `CLAUDE_CONFIG_DIR`) `.oauth_refresh.lock`, `.oauth_refresh.lock.owner`, `.storage-write` and `.credentials.json`, each with the siblings named after it with a dot. The rest of the config folder and `~/.claude.json` stay closed.

**Claude's config folder is the run's own.** The launch sets `CLAUDE_CONFIG_DIR` to `config` inside the run's folder, which goes with the run, and `CLAUDE_SECURESTORAGE_CONFIG_DIR` to the student's `CLAUDE_CONFIG_DIR`, or empty when they set none, so the sign-in and its locks stay where the student's own Claude has them. *Why:* a run that can write the student's config can plant a hook, a setting, an MCP server, a skill or an instruction file that their next unconfined session runs. The agent has no file tool, so this takes code running in the sandbox: a compromised adapter, dependency, Claude or Node. *Cost:* the second variable is not documented and can change with a Claude release.

*Fallback, only if the real Claude cannot sign in or finish a turn this way:* open the config folder and `~/.claude.json` again, deny writes to `settings.json`, `settings.local.json`, `CLAUDE.md`, `hooks`, `plugins`, `skills`, `agents` and `commands` there, and deny `file-write-unlink` on the config folder itself, without which it can be renamed, edited and renamed back. It is weaker: `~/.claude.json` and every name not listed stay writable.

**What a launch may never open.** Core sends the Groundly home and every linked folder of every subject. The sandbox writes them as the last denials, so they win over any allowance. It refuses a launch whose allowance is `/`, the home folder itself, a relative path, or a path that contains the Groundly home. Paths are resolved before they are written, because Seatbelt matches real paths. The last name of a written path is not followed: a run can leave a link wherever it may write, and the next launch would open its target.

## Events

`GET /api/events` is one server-sent event stream for the page, fed by Mediary notifications.

| Event | Data | Sent when |
| --- | --- | --- |
| `job` | id, kind, subject, state | A job is queued, changes state or records a file |
| `run` | id, and either a tool with its state or the summary | The bridge reports a tool or the end |

- Events say what changed. The page reads `GET /api/jobs` and `GET /api/jobs/{id}` each time the stream opens, the first time and after every reconnect, so no change falls between a read and the stream. Nothing is replayed.
- A comment line every 15 seconds keeps the connection open.
- Each listener has a queue of 256 events. A listener that falls behind is disconnected and reconnects. So is one that takes nothing for 15 seconds.
- A hidden tab closes its stream and reads the state again when it is shown. A browser opens at most 6 HTTP/1.1 connections to one host, and each visible page window holds one: five visible windows work, and with six, ordinary requests time out.
- The route is under Core's `/api` rules: a foreign Origin and a cross-site or same-site fetch are refused. A missing Origin is accepted, because the page's `EventSource` sends none.
- A failing or missing listener never affects a job.

Core keeps the steps (the last 50) and the summary of every unfinished run and of the last 10 finished ones in memory. `GET /api/jobs/{id}` returns them for a run. They are gone when Groundly stops. The outcome, gate writes and isolation result stay in `jobs.db`.

## Interfaces

| Interface | Change |
| --- | --- |
| `POST /api/subjects/{subject}/runs` | New, as above |
| `GET /api/runs/agents` | New. Each agent with `available`, cause and install command. It starts the two services when needed, so the page asks only where a button would show. |
| `GET /api/events` | New |
| `GET /api/subjects`, `list_subjects` | Each subject says whether it has indexed material and whether it has a map, so the subject list can offer **Create topic map**. The tool's parameters don't change. |
| `GET /api/jobs`, `GET /api/jobs/{id}` | `kind` is `index`, `import` or `run`. A run carries `run`: flow, topic id, agent, gate writes, isolation and, on the detail, steps and summary. |
| `POST /api/jobs/{id}/cancel`, `/retry` | As under [The run lane](#the-run-lane) |
| `GET /api/status`, `groundly status` | The bridge and the sandbox appear with state, cause and memory; the agents' memory is counted under the sandbox. On a platform with no sandbox, the sandbox's cause says so. Asking never starts them. Job counts cover both lanes. |
| `groundly jobs` | Lists runs with their flow. `cancel` works on them. `retry` prints the refusal. |
| `groundly stop` | Ends the services and every agent |
| `/mcp` | Unchanged without a token |
| TypeScript types, Python client | Regenerated and extended; CI fails on drift |

A trace gets one span per run, linked to the request that queued it, with the job id, subject, flow, agent, outcome, gate-write counts and isolation code. The bridge and the sandbox write their own spans. No prompt, agent text, token or path enters a trace.

## The page

| Button | Where | Shown when |
| --- | --- | --- |
| **Create topic map** | The subject list and the subject page | The subject is indexed and has no map. A subject with no map and nothing indexed keeps today's sentence on its page. |
| **Write questions** | A topic's panel | Always; **Write more questions** when the topic has some |
| **Grade now** | A test's result | Answers of the subject await review |

- **The run strip.** While a chore waits or works, its button's place shows the strip: "Waiting" or "Working", the latest step in plain words, and **Remove** or **Stop**. When it ends, the strip shows the outcome, Core's counts ("Stored 8 questions, 2 rejected") and the agent's summary, however the run ended. A write run has no summary, however it ended: the agent's last message could give away an answer key before any test, so Core never keeps it. An ended strip stays until the page is left, also when the button's own condition no longer holds. It is a polite live region and works by keyboard.
- **After a run.** The page reads the map, the topic or the result again.
- **What the page adds.** A refused start stays on screen after its button goes. A click made offline says so at once and queues nothing later. A live strip says when Core can't be reached.
- **The summary is data.** It is the agent's text, so it is inserted as a text node, and nothing in it is called verified.
- **Where runs can't start.** The page keeps today's sentence to say to the agent, where there is one (the subject list has none and shows nothing), and adds one line with the cause, and the install command when the adapter is missing. A failed availability request counts as a cause, with its own message. While the page is still asking, the place stays empty.
- **The jobs panel** lists runs beside index jobs, follows `/api/events` and stops polling. It reads a job again at most once a second.

## Acceptance

Automated tests use a fake agent: a small ACP v2 program whose script the test writes. No test needs Claude or a network. Tests that need Seatbelt run in the macOS CI job. Every other test runs on Linux too, with a stub sandbox that reports itself supported and starts the fake agent unconfined. The stub and the fake agent's profile are test code, handed to `build_app` and to the bridge by the test. No setting or environment variable selects an agent binary or turns the sandbox off.

**Runs and the lane**

1. A request for each flow queues a run. Each refusal of [Starting a run](#starting-a-run) answers with its status and cause, and queues nothing.
2. A sixth run waits while five work. An eleventh waiting run is refused.
3. Two runs of one subject never work at once. A run waits for its subject's index job, and an index job waits for its subject's run.
4. A waiting run behind a blocked one starts first.
5. Cancelling a waiting run removes it. Cancelling a working run ends it `cancelled` and no agent process is left.
6. A stop that arrives after the agent's result ends the run exactly once (v1 `test_stop_race_after_result_emits_single_done_and_sentinel`).
7. A stop racing an isolation abort keeps the gate writes already committed and records them (v1 `test_runner_stop_and_isolation_abort_race_preserve_confirmed_gate_writes`).
8. A run that outlives its limit fails with that cause. The limit is injected in the test.
9. Stopping Core records unfinished runs `interrupted` and leaves no agent process. The next start resumes nothing.
10. A run whose checks no longer pass at start fails with the cause and starts no agent.
11. `retry` on a run is refused with its sentence, over HTTP and in the CLI.
12. A `jobs.db` at schema 3, at Phase 9a's 4 or at this phase's 4 is upgraded in place to 5 and keeps its jobs.

**Token and scope**

13. With a token, `/mcp` lists exactly the flow's tools, for each flow.
14. A call to another subject, or to a tool outside the flow, is refused, ends the run as `violated: outside_scope` and revokes the token.
15. A revoked or unknown token is refused. A request without a token behaves as before.
16. A map run on a subject that got a map while it waited stores nothing. A `submit_tree` under a `map` token on a mapped subject is rejected with `map_already_exists`.
17. A run's gate writes are counted from Core's own results and are in its job afterwards.
18. The token is in no log, trace or `jobs.db` row.

**Bridge**

19. A profile that does not enforce isolation is rejected (v1 `test_profile_lacking_isolation_enforcement_is_rejected`).
20. The binary checks accept an updated Claude and adapter and reject a spoof on the `PATH` (v1 `test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs`).
21. An agent that answers another protocol version is unavailable, with the cause.
22. The run fails before any prompt when the permission mode does not take.
23. A permission request or a tool call for a foreign tool ends the run at once as `violated: foreign_tool` (v1 `test_runner_aborts_immediately_on_audit_violation_and_separates_isolation`).
24. A whole run with the fake agent, for each flow, stores a map, stores questions and records reviews through the real gates, and the job shows the counts.
25. The bridge's socket reaches `/mcp` with the token and nothing else.

**Sandbox, on macOS**

26. A command in the sandbox cannot read the Groundly home, a linked folder outside the home, a file in the home, or another run's folder, and cannot write outside its own folder.
27. It cannot connect to `127.0.0.1`, `::1`, `0.0.0.0`, their IPv4-mapped spellings or this computer's own address, cannot listen, and cannot connect to a unix socket other than its own.
28. It has none of Core's or a service's environment variables.
29. A launch whose allowance would open the Groundly home is refused.
30. The fake agent, confined, completes a run through the relay and the socket.
31. Killing a sandbox leaves no process of its tree and no run folder. *Two limits, accepted on 23 December ([issue 78](https://github.com/paulhondola/groundly/issues/78)):* see the risks.
32. On another platform the service reports unsupported with the cause, and Core offers no agent.

**Events and the page**

33. `/api/events` reports a job's changes and a run's steps. A reconnecting client that reads the state misses nothing it needs.
34. A slow listener is dropped without delaying a job.
35. In Chromium: each button starts its run, the strip shows waiting, working, a step and the end with Core's counts, and Stop and Remove work by keyboard.
36. In Chromium: after a run the page shows the new map, the new question count and the reviewed answers without a reload.
37. In Chromium: where runs can't start, the sentence and the cause are shown and no button.
38. In Chromium: the jobs panel follows an index job to its end without polling.
39. A summary containing markup is shown as text.

**Whole system**

40. `groundly status` shows both services with state and memory, and asking does not start them.
41. The isolated per-package installs, import contracts, type check, lint and OpenAPI drift check pass, with the two new packages in the CI matrix.
42. The parity matrix marks the 8a rows `redesigned` with their tests, and the five high-risk tests above exist under their new names.
43. No span of a run carries a prompt, agent text, a token or a path.

**Paul, before the merge**, on `apd` with the real Claude:

44. From the page only: write questions on a topic, take the test, press **Grade now**.
45. Start a first map on two fresh subjects at once, stop one, and see the other finish.

## Risks accepted

- **ACP v2 is a Preview.** Its schema can still change, and the SDK is a release candidate, pinned exactly. A breaking change is absorbed in the bridge alone.
- **The adapter moves fast.** `claude-agent-acp` had a release on the day of this design. The binary checks accept updates by design, so a release that changes its options can break runs until the profile follows.
- **`sandbox-exec` is deprecated by Apple.** It works on macOS 27.3 and other agent tools rely on it. If it goes, the Sandbox service changes and nothing else.
- **Six visible page windows stall the page**, as under [Events](#events). One stream shared across tabs would lift the limit; it is not built.
- **A client that stops reading the event stream can delay `groundly stop`** by up to Core's 5-second graceful shutdown.
- **The IPv4 internet stays open.** Seatbelt cannot filter by domain. The agent has no built-in tools, so its only use of the network is its own provider.
- **No IPv6 in a run.** On a network that offers only IPv6, a run probably cannot reach Claude. Not measured: the machine this was built on has no IPv6 route.
- **Memory.** Five runs take about 2.7 GB before long contexts, and nothing checks free memory.
- **An index job behind a run of its own subject holds the index lane** for at most 20 minutes.
- **The agent's summary and steps are lost when Groundly stops.** The outcome and the counts are not. After a crash, the counts of a run that was working are unknown, and the page shows none for it.
- **The real Claude is tested only by Paul's two checks.** CI cannot log in, so sign-in, token refresh and a turn with a fresh config folder are unproven until then.
- **A run can still write the Keychain folder** and `.credentials.json`, and can read Claude's own sign-in with the internet open.
- **The page finds a run among the 50 newest jobs.** Once 50 newer jobs exist, finished ones included, a run's strip is gone, whether the run still waits, works or has ended. A second click on a live one gets the duplicate refusal with its job id.
- **Hostile code in a run can outlive Stop on macOS.** A process that detaches itself and changes its working folder, or stays in the run's folder with a very long path, isn't found by parent, process group or folder. It stays confined and the run's token is revoked, but it keeps the IPv4 internet, the Keychain folder and `.credentials.json`. Course text alone can't cause it.
- **Hostile code can keep the run's folder on disk**, or make its removal slow, with locked, unchangeable or deeply nested folders. What stays is the run's own temporary files.
- **A killed Sandbox service leaves its runs behind.** The run's folder stays on disk, also after `groundly stop`, and an agent that was hung at that moment keeps running. An agent that is not hung exits when its input closes. Nothing is cleaned up at the next start: a sweep of the temp folder could reach another Core's live runs.
- **A development checkout inside the home** makes Groundly's own source readable to the agent, because the relay runs from it.

## Left for later, by name

- 8b: Codex, the agent switcher, model and effort, usage and the quota check, `POST /api/runs/refresh`, live agent text.
- Antigravity, when it speaks ACP v2.
- 8c: the Linux sandbox, with containers looked at again.
- Windows runs.
- Updating a map from the page.
- Phase 9: whether the Tailscale socket serves `/api/events`.
- From the Phase 7 retrospective, untouched here: the lighter history read and the duplicated review check in `practice`.

## Left to the builder

- How the lanes are arranged inside `jobs`, as long as it stays the only writer of `jobs.db`.
- How the sandbox relays stdio over its token-protected API, and how the bridge hands that to the SDK.
- Whether the bridge forwards the socket with an MCP proxy or a plain HTTP forwarder.
- How a profile finds its allowances from the resolved binaries, and how the relay's own Python environment is found.
- How the SSE route obtains its subscription, as long as the route dispatches through Mediary like every host.
- The fake agent's script format.
- The page's wording for each step and cause.
