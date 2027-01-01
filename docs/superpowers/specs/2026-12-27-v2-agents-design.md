# Groundly v2 Agents — Choose the agent, see its limit, watch it work

**Design approved · 27 December 2026** · [Component](https://github.com/paulhondola/groundly/issues/101) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 8a, agent runs](2026-12-21-v2-phase-8a-agent-runs-design.md) · [Phase 8c, Linux](2026-12-24-v2-phase-8c-linux-sandbox-design.md) · [Parity matrix](../../v2/parity.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

## Intent and scope

A student starts a run from the page with the agent, model and effort they want. They see how much of the agent's limit is left before they start, and what the agent is doing while it works. Codex becomes a second agent, held by the same sandbox, token and gates as Claude.

8a and 8c built runs with Claude on macOS and Linux. This component is four cards:

| Card | What it brings |
| --- | --- |
| [`agent-choice`](https://github.com/paulhondola/groundly/issues/115) | The student picks the agent, model and effort. A run no longer holds the course while its agent starts cold. |
| [`usage-limit`](https://github.com/paulhondola/groundly/issues/117) | The page shows the agent's limit, and no run starts once it is reached. |
| [`run-progress`](https://github.com/paulhondola/groundly/issues/118) | Live text for mapping and grading, the reason a run waits, and what to do when one fails. |
| [`codex-runs`](https://github.com/paulhondola/groundly/issues/116) | Codex maps, writes questions and grades, on macOS and Linux. |

**Order.** `agent-choice` comes first and blocks `codex-runs` and `usage-limit`. `agent-choice`, `usage-limit` and `run-progress` change the page, so they never run at the same time. Nothing waits for `codex-runs`.

**Not in this component:** Antigravity ([`antigravity-runs`](https://github.com/paulhondola/groundly/issues/128), parked), what a stopped run leaves behind ([`sandbox-leftovers`](https://github.com/paulhondola/groundly/issues/78), which has its own text), API keys, and any agent that Groundly picks by itself.

**Words.** A **reading** is a short launch of an agent, without a prompt, to ask for its models or its limit. A **pool** is one allowance of the agent's account, and a **meter** is one time window of a pool. The **adapter** is the program that speaks ACP for an agent: `claude-agent-acp` or `codex-acp`.

## What was checked first

On an M1 Pro on 26 and 27 December. No check sent a prompt to a real account. "Stand-in" means a local server or an invented sign-in in place of the real one.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Can models and efforts be read without a session or tokens? | Without tokens, yes. `session/options` answers in 0.7 to 3 s, but gives the efforts of the current model only. For those of each model, a session without a Groundly tool or a prompt sets one model after the other, 0.02 s each. Claude's efforts were the same for all five models. Codex offers efforts only for some models. Both adapters refuse an unknown model. | The list comes from the agent, with efforts for each model, read in a session that never gets a prompt. |
| Can Claude's limit be read over ACP v2 without tokens? | Yes, with `quota/status`, about 0.3 s after `session/new`. Adapter 0.115.1 doesn't have it, 0.120.1 does. It also works inside Groundly's macOS sandbox profile. | `usage-limit` keeps Claude. An older adapter shows no limit. |
| Does it work with the switches that Linux runs set? | No. With `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` the answer is an empty list, without an error. With `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING` and `DISABLE_AUTOUPDATER` instead, the limit is there, and only `api.anthropic.com` was contacted. Tested on macOS through a proxy, not on Linux. | `usage-limit` replaces that one switch. |
| What does a limit look like? | Claude: a plan pool with a 5-hour and a weekly meter, a weekly pool for one model, and extra usage. Codex on a free account: one 30-day meter, and credits. | Pools and meters, never two fixed windows. |
| Which tools does Codex keep? (stand-in model) | With its features switched off and `agents.enabled=false`: a JavaScript runner, file edits, a clock, reading MCP resources and messages to the user. Without `agents.enabled=false` it could start a helper agent that ACP never reported. | The settings remove what they can. The sandbox and the token's scope carry the guarantee. |
| What can that JavaScript runner reach? (stand-in model) | Only the run's own tools. It has no `fetch`, sockets, `require` or `process`, it refuses every import, and a local server it was told to call received nothing. | It can't send course text out by itself. |
| Does Codex ask first? (stand-in model) | It asks before file edits and before Groundly's tools that write. It doesn't ask before tools marked read-only. | The bridge also judges each reported call. |
| How does Codex name Groundly's calls? | The update has no `name`. `rawInput` holds the server and the tool. The permission request holds only the call's ID. | Each profile reads a call's name in its own way. |
| Does the student's `AGENTS.md` reach a run? (stand-in model) | Yes from their Codex home, no from an empty private one. | A private home for each run. |
| What does Codex write to stay signed in? (stand-in sign-in) | It replaces `auth.json` through a new file, `.auth-<random>`, in the same folder, and locks with `auth.json.lock`. Where it can't write, it still uses up the renewal token and saves nothing, which can end the student's own sign-in. | A run never renews. The bridge has Codex renew before the run. |
| Can a run be kept from renewing? (stand-in sign-in) | Yes. With its renewal address set to a dead one, nothing reached the sign-in server and the file stayed as it was. | `codex-runs` sets it. |
| What can a free Codex account do? | It answers the model list and the limit. It has one allowance for 30 days and no credits. How many runs that covers isn't published. | [Checks with a real Codex](#checks-with-a-real-codex). |

**Not tested yet**, and the first work of the card that needs it: Codex inside the real sandbox, the hosts it needs on Linux, a renewal of a real Codex sign-in (`codex-runs`), and the Python SDK's next release candidate, which has the limit's messages (`usage-limit`).

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Where the models come from | The agent itself, over ACP. A new model needs no Groundly release. | A list in Groundly: wrong within weeks, and it can't know the student's plan. |
| When they are read | When the student opens the picker, or asks for a model that Core has no list for. | When a run button appears: an agent would be launched for a student who only reads their map. The services already start there today. |
| The last check of a choice | The run's own session: the adapter refuses a model it no longer has. | A reading before every start: seconds of delay, and it can still be outdated a moment later. |
| The last check of the limit | The run's own session, before the prompt. It costs 0.3 s. | A second launch before each start. |
| Paid usage | Never started on. At the plan's limit the run is refused with the reset time. | Start on extra usage or credits: a click would spend money without saying so. |
| How the limit is shown | The agent's own pools and windows. | "5 hours" and "week" as fields: wrong for a free Codex account. |
| Codex's guarantee | Tools removed by settings, then the sandbox, then the token's scope at Core. The bridge ending a run is a backstop. | Rely on Codex asking or reporting: it does neither for some of its tools. |
| Codex's sign-in | The bridge has Codex renew it before the run, outside the sandbox. The run opens the file read-only. | Let the run write it: it needs write access to a pattern of names in the student's Codex folder. A copy: a renewal there ends the student's own sign-in. |
| Live text | The message being written, in memory, for mapping and grading. | For writing too: it can show an answer key before the test. |

## Choosing an agent

*`agent-choice`. It works with Claude alone.*

**The picker** stands beside every button that starts a run and names the current choice, such as "Claude · Default". It opens a small panel with the agent, the model, the effort and Refresh. An agent that can't run is listed with its cause and its install command. The sentence about whose account a run uses names the chosen agent.

- "Agent's default" is always the first choice for the model and the effort. It sets nothing in the session. An adapter's own entry named `default` is the same choice and isn't shown twice.
- The efforts are those of the chosen model. A model without any shows no effort.
- While the list is read, the panel says so and the default can be started. If it can't be read, the panel gives the cause, and the default still works.
- The browser remembers the last choice, one for all courses and chores. It isn't study data and doesn't go to `progress.db`. If the choice is no longer offered, the picker names it, says so and falls back to the default before anything starts. A choice made while a click was waiting stays, and the refused click says why.
- Refresh reads the agents and the models again, so a newly installed adapter shows up.
- Where no agent can run, the picker still shows, with each cause. Today a place without a sentence for the student's own agent shows nothing.

**A reading.** The bridge launches the agent in the sandbox as for a run, but without a token, a Groundly tool or a prompt, opens a session, sets each model in turn to read its efforts, and deletes the sandbox. A model the agent lists but refuses is left out. An error with a known cause, a refusal of every model, or an agent that stops, fails the reading. One reading per agent runs at a time, and others wait for its result. It ends after 30 seconds. Core keeps the list in memory until Refresh, a changed adapter or its own stop. Nothing reads at start-up or on a timer.

**The request.** `RequestRun` takes `agent`, `model` and `effort`. Core accepts only a model and an effort from its list, and reads the list first if it has none. If that fails, a choice other than the default is refused with the cause. The job stores the choice in new columns of `jobs.db`, whose version is the next one after `main`'s.

**Holding the course.** The course's admission is held only for reading its state. Core checks the course, lets go, checks the sandbox, the agent and the choice, then takes admission again, repeats the check of the course and queues the run. An index request in between isn't blocked.

**The start.** The bridge sets the model, then the effort, before the prompt. If the adapter refuses one, or doesn't confirm it, the run fails with "Claude no longer offers <model> — choose another", and no prompt is sent. For the effort it says "Claude no longer offers the effort <effort> — choose another". An error with a known cause, such as a missing sign-in or a limit, keeps that cause. When a run with a choice fails before its prompt, Core drops the agent's list, so the next one is read again.

**The strip and Activity** show the agent, the model and the effort. A run with the defaults, or from before this card, shows its agent only.

Names and labels from an agent are its writing: cut to 100 characters, inserted as text, and never in a log or a trace.

## The limit

*`usage-limit`. Codex's reader is added by whichever of this card and `codex-runs` lands second.*

**What it reads.** The bridge turns `quota/status` into pools: a label, whether it is a paid pool, the model it covers or none, a state (available, exhausted or unknown) and its meters. A meter has a label, the share used, the window's length and the reset time. Nothing else passes the bridge: no account, email, plan name or link.

**Where it shows.** In the picker, for the chosen agent: a bar for each meter with the share used and when it resets, in the student's time. Paid pools aren't shown.

**When a run is refused.** A pool that isn't paid, is exhausted or has a meter at 100%, and covers either every model or the chosen one. When the chosen Codex model has an allowance of its own, only that one can refuse the run, not the general one. A pool for one model doesn't block the default, because Groundly doesn't know which model that is.

- **At the click:** Core uses a reading of the last 60 seconds or makes one. The refusal is "Claude's 5-hour limit is reached. It resets at 14:00."
- **At the start:** the bridge asks in the run's own session, before the prompt. The run then fails with the same sentence.
- **If it can't be read** within 10 seconds, or the adapter is too old, the run starts. The picker says "Claude's limit can't be read", or names the update command.

Neither check holds the course. Groundly never switches agent or model by itself. A run that began below the limit isn't stopped when it crosses it.

**On Linux,** the switch that hides the limit is replaced by the three narrower ones, for runs, readings and the sign-in check. The hosts a run may reach stay the same.

**The adapter.** The student is asked to update it, so this card shows that Claude's safety options still reach Claude with the newer one, and updates the list of Claude's tool names.

## Watching a run

*`run-progress`.*

**Live text.** Core asks the bridge for text only for `map` and `grade`, and drops any that comes for `write`. The bridge sends the message being written, up to 2,000 characters, at most twice a second. A newer one replaces it, so neither the bridge nor Core keeps a history. The page shows it under "Your agent is writing:", as plain text. It is never in `jobs.db`, a log or a trace. A screen reader hears the steps, not each change of the text. For grading it can quote a reference answer. That is allowed, because grading reviews only submitted tests, whose results already show it.

**Why a run waits.** A queued run says "Waiting for this course's other work" or "Waiting for one of the 5 running agents to finish".

**What a failure says.** Each names what happened and the next step:

- A service that doesn't answer or stopped during the run: which one, and to run `groundly stop`, then `groundly start`.
- An agent that left its rules: which rule, on the strip as in Activity today.
- A run past 20 minutes: that it was stopped there, that what it stored is kept, and to start again.

**Names.** Activity names a run's topic by its title, as Map does, and "Removed topic" once it is gone. The title is read from the course, never stored in `jobs.db`.

**Counts.** A run that is just starting shows zero counts, not none ([#87](https://github.com/paulhondola/groundly/issues/87)).

**Runs that shouldn't start.** Removing a waiting run holds even if the request is cut off right after it is saved: today that run can still start. A write run is refused when every topic it would write on already holds 200 questions, the most a topic takes. Today it starts if fewer than 10 of them are usable, and can store nothing.

**From the 8a retrospective,** checked against the code: the account sentence, "Your agent wrote:", "Finished, but stored nothing" and not searching again when a run ends are already there. The cold start, the outdated agent list and the hidden cause are in `agent-choice`. The rest is above or in [Later](#acceptance-later).

## Codex

*`codex-runs`.*

**The profile seam.** The bridge's session code stops naming Claude. A profile gives the mode that a run must stay in, how a call's name is read, the sentences for each kind of error, the tool names a log may hold, the options of the session and how a sign-in is renewed. Claude's behavior doesn't change.

**Codex's profile**

- **Install:** `codex-acp`, checked as Claude's adapter is, in a version Groundly was tested with. With any other, Codex is unavailable, and the page gives the command that installs a tested one. The settings below work by name, and a new version could ignore one without a word.
- **Sign-in:** kept in a file. If it is kept elsewhere, such as in the Keychain, Codex is unavailable and the cause names the setting.
- **Home:** an empty one in the run's folder, deleted with it. The student's `AGENTS.md`, settings, hooks, plugins, memories and sessions stay out.
- **Tools off:** shell, web search, helper agents, apps, browser, computer use, image tools, plugins, hooks, memories and goals.
- **Mode:** `read-only`. A run that leaves it fails.
- **Calls:** a name comes from `rawInput`'s server and tool. A permission request is matched to its call by ID. A call to another server or tool, a file edit or a shell command ends the run. So does a call that is never named.
- **Questions to the student** are answered as cancelled, so a run can't hang on one.

**What carries the guarantee,** in this order: the tools the settings remove, the sandbox, the token's scope at Core, and last the bridge ending the run. Codex doesn't report its JavaScript runner, so the bridge can't see everything. The tools the runner calls are reported, and they meet the first three.

**Sign-in.** Before each run and reading, on both systems, the bridge starts Codex's own server outside the sandbox, without a prompt, in an empty private folder that links to the sign-in file. Codex renews the sign-in there if it has expired, under its own lock. One run may use the check that a reading has under way for the same sign-in, if it passes. Then the run opens the file read-only, with its renewal address set to a dead one. A run writes to none of the student's files. A sign-in that ends during a run fails it with a sentence that asks to start again. Groundly never reads the file.

**Linux.** The run reaches only the hosts that the first real run shows it needs. The sign-in host isn't among them. A Node.js named `node-<version>` is accepted wherever it lies ([#89](https://github.com/paulhondola/groundly/issues/89)). The other items of #89 aren't built.

### Checks with a real Codex

The account available for these checks is on the free plan, with an allowance for 30 days and no credits, so a check can't spend money.

- **Works without any allowance:** the model list, the limit, a renewal, the start in the sandbox and everything with the stand-in model.
- **Needs the free allowance:** one real run each of map, write and grade on macOS, in that order, and one on Linux.
- **Needs a paid plan:** seeing a plan with several windows, and credits. Tests use recorded shapes instead, so the card doesn't wait for it.

If the allowance runs out, the card's PR stays open until it resets, 30 days at most, or until a paid plan is available. It doesn't merge without the three macOS runs. Nothing else waits for it. If the Linux run is the only one missing, the card can merge with Codex unavailable on Linux, saying so.

## Interfaces

| Where | Change | Card |
| --- | --- | --- |
| Bridge `POST /providers/{id}/options` | The models, each with its efforts. The body holds the sandbox's address and token and the closed folders, which a URL must not hold. | `agent-choice` |
| Bridge `POST /providers/{id}/usage` | The pools and meters. The same body. | `usage-limit` |
| Bridge `POST /runs` | `model` and `effort`, or null for the default. | `agent-choice` |
| Bridge `POST /runs` | `text`: whether to send live text. | `run-progress` |
| Bridge events | `text`, with the message so far. Only the newest is kept. | `run-progress` |
| `GET /api/runs/agents/{agent}/options` | The list Core holds, read if there is none. `?refresh=true` reads again. | `agent-choice` |
| `GET /api/runs/agents/{agent}/usage` | The limit, at most 60 seconds old. | `usage-limit` |
| `POST /api/subjects/{subject}/runs` | `agent`, `model`, `effort`. Without them: Claude and its defaults. | `agent-choice` |
| `RunInfo` | `model`, its label and `effort`. | `agent-choice` |
| `JobInfo` | `waiting_for`: `course`, `runs` or null. | `run-progress` |
| Sandbox `POST /sandboxes` | Links to make in the run's folder, each to a path the launch opens. | `codex-runs` |

When `remote-pairing` adds the Tailscale socket, every route here answers 404 on it, as all agent calls do.

## What holds between the cards

- **Until `agent-choice`,** a run uses Claude with its defaults.
- **Until `usage-limit`,** a run at the limit starts and fails with today's sentence.
- **Until `run-progress`,** a run shows its steps, its counts and the last message at the end.
- **Until `codex-runs`,** the picker lists Claude only.
- **Whichever of `usage-limit` and `codex-runs` lands second** adds Codex's limit. Until then the picker says that Codex's limit can't be read.

## Acceptance: Must

**Choosing**

1. `agent-choice`: A run asked for with a model and an effort sets both in its session before the prompt. The fake agent records what it was sent. With the defaults it is sent neither.
2. `agent-choice`: A model, an effort or an agent that isn't on the list is refused at the click, and no job is queued. An effort of another model is refused too.
3. `agent-choice`: If the list can't be read, a run with the defaults starts, and one with a model is refused with the cause.
4. `agent-choice`: If the adapter refuses or doesn't confirm the model at the start, the run fails naming the model, and the fake agent has received no prompt.
5. `agent-choice`: A queued run keeps its choice when the picker changes. The strip and Activity show it, also after Core restarts.
6. `agent-choice`: While the agent service takes 5 seconds to start for a run, an index request for the same course is accepted in under a second. If the course changed meanwhile, so that the chore no longer applies, the run is refused.
7. `agent-choice`: Opening a course starts no reading. Two pickers opened at once cause one. A reading gets no token, no Groundly tool and no prompt, and leaves no process and no folder.
8. `agent-choice`: After a reload the picker shows the last choice. One that is no longer offered is named, and the default is chosen before a run can start.
9. `agent-choice`: Where no agent can run, every place that starts a run shows the cause. The picker works by keyboard alone, says its state to a screen reader and fits a 320-pixel screen.
10. `agent-choice`: A label from the agent with markup or 10,000 characters shows as cut plain text, and appears in no log or trace.
11. `agent-choice`: `jobs.db` of the earlier version is upgraded in place, and its runs still show.
12. `agent-choice`: One real Claude run with a model other than the default finishes on macOS, and the strip names that model.
13. `agent-choice`: `docs/v2/parity.md` marks the agent switcher and the model list's refresh as done.

**The limit**

14. `usage-limit`: The picker shows each unpaid meter with its share and reset time, for windows of 5 hours, 7 days and 30 days.
15. `usage-limit`: With an exhausted plan pool a click is refused with the reset time and no job is queued, also when a paid pool is available. An exhausted pool of one model refuses only that model. A Codex model with an allowance of its own isn't refused by the plan pool.
16. `usage-limit`: A run queued below the limit that starts at it fails with the reset time, and the fake agent has received no prompt.
17. `usage-limit`: With an adapter without `quota/status`, an empty answer, an error, or no answer in 10 seconds, the run starts and the picker says that the limit can't be read. For the old adapter it gives the update command.
18. `usage-limit`: An account name, an email, a plan name and a link in the adapter's answers reach no reply of the bridge, log, trace or database.
19. `usage-limit`: On Linux runs, readings and the sign-in check get the three narrower switches and not the old one, as the started program received them.
20. `usage-limit`: With the newer adapter, one real Claude run on macOS is offered no tool but Groundly's, and finishes.
21. `usage-limit`: The newer Python SDK is pinned exactly, and the bridge's tests pass on it.

**Watching**

22. `run-progress`: Live text shows for a map and a grade run, at most twice a second, and only the newest message is held in the bridge and in Core.
23. `run-progress`: For a write run the bridge is told to send no text. If text comes anyway, Core drops it, and no reply, event, log or trace holds it.
24. `run-progress`: Live text with markup shows as plain text. It is in no log, trace or database.
25. `run-progress`: A queued run says whether it waits for its course or for one of five runs, and changes when the reason does.
26. `run-progress`: For the bridge, the sandbox and the 20-minute limit, the strip names the cause and the next step. For each rule an agent can leave, the strip names it.
27. `run-progress`: Activity shows a topic's title, and "Removed topic" for one that is gone. `jobs.db` holds no title.
28. `run-progress`: A job list read between a run's start and its registration gives zero counts.
29. `run-progress`: A waiting run whose removal was cut off right after its save never starts.
30. `run-progress`: A write run on topics that all hold 200 questions is refused at the click, also when fewer than 10 are usable.

**Codex**

31. `codex-runs`: No sentence, tool name, mode or option of Claude is left in the bridge's session code. Claude's tests pass unchanged, apart from where they import from.
32. `codex-runs`: The fake agent has a Codex form made from recorded traffic: calls without a `name`, permission requests with only an ID, and read-only calls that don't ask. Map, write and grade finish on it.
33. `codex-runs`: A file edit, a shell command, a call to another server, a tool outside the run's list and a call that is never named each end the run and revoke its token.
34. `codex-runs`: The real Codex, with a stand-in model, is offered no shell, web search or helper agent, and its JavaScript runner reaches no file and no network. This check runs for each version Groundly accepts, and any other version is unavailable with the install command.
35. `codex-runs`: Inside the sandbox, Codex can't read the student's `AGENTS.md` or settings, and can't write to any file of theirs. A file edit reaches nothing outside the run's folder.
36. `codex-runs`: Reading an MCP resource under a run's token returns nothing outside the run's course and tools.
37. `codex-runs`: With an invented sign-in that has expired, the bridge renews it once before the run, through the link, and the student's file holds the new one. During the run the stand-in sign-in server receives nothing, also with an expired sign-in.
38. `codex-runs`: The renewal never runs with a prompt or the student's settings, ends after 20 seconds, and leaves no process and no folder.
39. `codex-runs`: A missing sign-in, one that isn't in a file, one that was refused, a reached limit and an outage each give Codex's own sentence with the next step.
40. `codex-runs`: A question to the student doesn't hold up a run.
41. `codex-runs`: On Linux, a run reaches its named hosts and no other. A `node-22` under `/opt` with a link named `node` runs the adapter.
42. `codex-runs`: One real run each of map, write and grade finishes on macOS, and the student's Codex is still signed in after them. The first comes before the first review.
43. `codex-runs`: `.claude/rules/architecture.md` says that on both systems the bridge starts Codex's own server outside the sandbox to renew the sign-in, and names what Codex's profile opens. The [architecture map](../../v2/architecture-map.md) then says the same as done.

## Acceptance: Later

44. `agent-choice`: A choice for each course or chore. Until then there is one for all.
45. `usage-limit`: The limit in the status view and in the terminal. Until then it is in the picker.
46. `run-progress`: A run whose submissions were all rejected says why. Until then it says "Finished, but stored nothing" and how many were rejected.
47. `run-progress`: A run asked for during a course's first import says that the import is running. Until then it says that the course isn't found.
48. `run-progress`: The retrospective's smaller points. Until then, the course list reads each course's whole map, the status view's requests fill the traces while it is open, a run whose end can't be saved reads "Working" until the next start, and a Stop that couldn't be saved reads as failed. Whether the page still reads twice when it opens wasn't checked.
49. `codex-runs`: A sign-in that isn't kept in a file. Until then Codex is unavailable and says why.

## Acceptance: Paul

50. `agent-choice`: The picker reads well and doesn't get in the way of starting a run. *Judgment.*
51. `usage-limit`: The numbers match Claude's own usage page. *Access: it needs a sign-in on the web.*
52. `usage-limit`: One reading on Linux with a real Claude sign-in. *Access.*
53. `run-progress`: Watching one real mapping run, the live text helps. *Judgment.*
54. `codex-runs`: One real run on Linux with a Codex sign-in. *Access.*

## Risks accepted

- **A run can cross into paid usage.** If the student has turned on extra usage or has credits, a run that began below the limit can finish on them. Groundly only refuses to start there.
- **A model's own limit is missed for the default.** The provider then ends the run with its limit sentence.
- **Codex's JavaScript runner isn't reported.** It reached no file and no network when tested, and it runs inside the sandbox.
- **Codex starts a second request for each run,** on a smaller model, to title the session. It holds Groundly's fixed prompt, no course text, and counts toward the student's allowance.
- **The bridge runs Codex outside the sandbox to renew a sign-in,** as it already runs `claude auth status` on Linux. It gets no prompt, no course text and no Groundly token.
- **The student's own Codex can renew during a run.** Whether the run's sign-in then stays valid isn't tested. If not, the run fails and asks to be started again.
- **ACP's limit messages are a preview,** like the rest of v2. A change shows as "can't be read", and runs still start.

## Changes to other documents

- **[Architecture spec](2026-12-09-v2-architecture-design.md):** the bridge's paragraph names the readings, the limit and Codex's renewal, each "from" its card.
- **[Architecture map](../../v2/architecture-map.md):** the rows that said 8b name the cards, and the bridge's routes gain the options.

Rule files change with `codex-runs`. The other cards may change those in this spec's header if they have to.

## Left to the builder

The picker's exact layout and words, how a pool is matched to a model, how the links are made on each system, the form of the profile seam, and how readings share the services' idle time.
