# Groundly v2 `activity` — Agent calls and where time went

**Design approved · 25 December 2026** · Card [`activity`](https://github.com/paulhondola/groundly/issues/125) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 8d](2026-12-22-v2-phase-8d-new-page-design.md) · [Parity matrix](../../v2/parity.md)

## Intent and scope

A student opens Settings and sees which agents used Groundly, what each call did and how long it took. Any call and any finished job opens into a tree that shows where its time went. The same tree gives the thesis its timings without a query in a terminal.

| In this card | Not in this card |
| --- | --- |
| One span for each tool call an agent makes, in `traces.db` | A second store: `activity.db` is dropped |
| Agents that connect through `groundly mcp` under their own names | Which agents are *connected*: Core can't know it |
| The list of agents and their newest calls in Settings | Sending traces anywhere: the OTLP export is dropped |
| A tree of times for a call or a job | A list of every trace |
| Start and duration on each job's row | The percentage of a model download: it stays in [issue 87](https://github.com/paulhondola/groundly/issues/87) |
| One message while Groundly isn't running, and one refusal for each job, both from issue 87 | Any change to the MCP tools, the CLI or a database's schema |

## What was checked first

Read from the code at `a904781f`, and tried with throwaway scripts that are not in the repository. The trees and times come from a copy of the real `traces.db` on Paul's Mac: 6,071 spans in six days.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Does Core know who calls? | Over HTTP yes: Claude Code 2.1.357 names itself `claude-code`. Through `groundly mcp` every agent arrives as `fastmcp`. | The relay passes the agent's name on. |
| Can the relay do that? | Yes, over real stdio, from an agent on the 2025-11-25 protocol and from one that negotiates its version. | The relay names its agent whenever it opens a connection. |
| Is a call already recorded? | Only as `POST /mcp` with a step for each message. No tool, agent, course or count. Wrong arguments leave nothing that tells the call from a ping. | A span of its own for each call. |
| Can Core know who is connected? | No. Claude Code uses the 2026-07-28 protocol, which has no session, and one relayed call opens several. | The page says when an agent last called. |
| Can a caller hide its calls? | Yes: a `traceparent` header that asks not to be recorded leaves no span. So does `OTEL_TRACES_SAMPLER=always_off` in the environment. | Groundly records every span itself, whatever either asks. |
| Is a tree readable? | An index job of 1,022 spans became 19 rows once equal steps were joined, and a run of 517 became 31. | Equal steps are one row. |
| Does reading need a new index? | No. With 300,000 spans, about fifty times the Mac's, the newest 50 calls took 3 ms and a whole trace 24 ms. The slowest read, a job without a trace, took 155 ms. | The schema stays as it is. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Where a call is recorded | A span in `traces.db`. Pruning, writing in the background and the filter on what may be stored exist, and a call opens its own trace. | `activity.db`: a store, a schema, an owner and a prune of its own, for the same facts. It would survive a crash better by a few seconds. |
| Sending traces out (OTLP) | Dropped. The filter that keeps course text out is inside the SQLite writer, so a second exporter would bypass it. Nothing uses one. | Build it: a dependency, settings, set-up in four processes and a filter in front of both exporters. |
| Agents | When each last called a tool. | "Connected" by recent requests, as v1 guessed it: wrong for an agent that waits, and for one that has gone. |
| Page runs | Left out of the agents' list. A run is a job, its row is already there, and its tree shows its calls. | In the list: one run made 64 requests and would push the student's own chats out. |
| The tree | Equal steps under the same step are one row, with their number and time. | Each span on a time axis: 1,022 rows for one course. |
| Where a tree opens | In place, under a call or a job. | A page of all traces: mostly the page's own polling. |

## Recording a call

**The span.** Core opens one span around each `tools/call`, inside the request's `POST /mcp` span and around the steps the call causes. Its name is `tool <name>`, such as `tool search`. A name that isn't one of Groundly's tools is recorded as `tool unknown`, because the caller chose it.

| Attribute | Holds |
| --- | --- |
| `groundly.client` (new) | The name the agent gave itself: printable characters only, cut to 64. Absent when it gave none or nothing is left. |
| `groundly.subject` | The course as the call spelled it, only when the call succeeded. A failed call may hold a name that doesn't exist, which is the caller's text. For `get_page` it is the course in the address. |
| `groundly.count`, `groundly.rejected` | See the table below. |
| `groundly.outcome` | Only when the call failed: the kind of error, which is the name of its type, never its message. A known cause is named by its own type and not as `ToolError`. |
| `groundly.kind` | `run`, for a call that carries a bearer token, valid or not. Only runs are given one. |

| Tool | `count` | `rejected` |
| --- | --- | --- |
| `search` | Passages found | |
| `submit_tree` | Topics stored, on both levels; 0 when the map was refused | Faults found |
| `submit_questions` | Questions stored | Questions refused, a fault of the whole call included |
| `remove_questions` | Questions removed | |
| `answers_to_review` | Answers given | |
| `review_answers` | Reviews recorded | |
| `list_subjects`, `outline`, `get_page`, `topic`, `progress` | None | |

- A map or a question that a gate refuses is an ordinary answer, not a failed call.
- **A record never costs a call.** Spans are written in the background, and a failed write is dropped. Reading the counts happens while the call is served, so any error there is swallowed: the span then has no counts.
- **Runs.** The span looks only at whether the request carries a token. It sends no message of its own, because any message outside the run's list ends the run.
- **Every span is kept.** Tracing is set to record always, in all four processes. A caller's `traceparent` still says which trace a request belongs to, but no longer whether it is recorded.

**Through `groundly mcp`.** The relay gives Core the name and version that its own agent gave it, on every connection it opens. For an agent that gave none it sends an empty name, because FastMCP would otherwise send its own, `fastmcp`. The agent of a page run also goes through this relay. Its token, not its name, is what makes its calls a run's.

The name is the agent's own claim. Groundly shows it and decides nothing by it.

## Reading it back

| Route | Returns |
| --- | --- |
| `GET /api/activity` | `agents`: each name and when it last called, from every call still kept and not only the 50, the latest first, at most 20. `calls`: the newest 50, newest first, each with an id, start, milliseconds, agent, tool, course, counts and kind of error. |
| `GET /api/activity/{call}/trace` | The tree of one call. |
| `GET /api/jobs/{id}/trace` | The tree of one job: index, import or run. |

- They only read `traces.db`, start no service and don't reset an idle time. No MCP tool and no CLI command offers them.
- Core first writes the spans it still holds, so a call that has just ended is there. It does so off the event loop and waits at most 1 second, then reads what is there: a locked `traces.db` never holds up another request.
- A job's span closes a moment after the job is shown as ended, and the services write theirs up to 5 seconds later. So the page reads an open tree again every 2 seconds until 10 seconds after its call or job ended.
- An unknown call or job answers 404. Without a `traces.db` the lists are empty. One that can't be read gives a named error, never SQL or a path.
- Calls with `groundly.kind` = `run` are in neither list. Calls without a name are one agent without a name.

**A tree** starts at the span of the call or the job and holds only what is below it. So a caller that sends one trace id with many calls still gets one tree for each.

- Steps with the same name and service under the same row are one row: how many, how many failed, and their time.
- Only a file the search service worked on has a step. One that Core couldn't open never got there, so the tree doesn't count it. The job's own list of files does, as today.
- **Time** is how long at least one of them was running, counted only between the start and the end of the call or job. Steps that overlap aren't counted twice, and a search that goes on after its call was cancelled isn't counted further, so no row is longer than the whole.
- **A step failed** when its span ended in an error, its outcome is `failed`, or its HTTP status is 400 or more. One that was cancelled, stopped or interrupted didn't.
- **A step whose parent is missing** stands directly under the job, because a job's trace is its own. That happens when a service crashed. In a call's tree it is left out, because a caller can share one trace among calls.
- Rows stand in the order in which their first step started.
- `trace` is null when there is none: the job hasn't ended or never started, a crash cut it off, or its 7 days are up.

**Structure.** The queries live in the `system` module, behind one port. Its adapter is in `packages/telemetry`, beside the pruning, because that package owns the file. No module is added.

## Settings

The section Activity gets two parts, each with its heading: Agents, then Jobs.

```text
Activity
  Agents
    claude-code          last call 2 minutes ago
    codex-mcp-client     last call yesterday, 18:04

    20:14  claude-code   Searched databases · 8 passages                      1.2 s
    20:13  claude-code   Wrote questions in databases · 8 stored, 2 rejected  1.4 s
    20:11  claude-code   Search failed · subject not found                    10 ms
    [ Show all 50 ]
  Jobs
    databases · #41 · succeeded · 19:50 · 5 min 24 s
      Where time went
```

- **A call** shows when it started, the agent, what it did in words, the counts and how long it took. The words come from the page, one sentence for each tool. A tool the page doesn't know reads "Used a tool".
- **A failed call** shows the tool, "failed" and the kind of error in words, with the mark and colour that errors have elsewhere.
- An agent without a name reads "An agent without a name".
- The newest 10 calls show, and a button shows the rest of the 50.
- **With no call at all:** "No agent has called Groundly in the last 7 days. An agent appears here after its first call."
- The list is read again every 5 seconds while Settings is open and its tab is visible.
- **Opening a call** shows its tree under it. One call is open at a time, as in Jobs. It keeps its row until it is closed, also when newer calls would push it out of the list.
- **Times** are in the computer's time zone. One that isn't today's also names its day.
- **A job's row** gains when it started and, once it has ended, how long it took. An interrupted job shows its start only, because Groundly notes its end at the next start. A job that never started shows neither. An opened job has a button "Where time went", which reads its tree only when pressed.
- **A row of the tree** shows the step's name as the code has it, the number when it is more than one, the time, a bar for its share of the whole, and failures in words. Where the service changes, it is named as in the Groundly group: Core, Reading and search, Agent bridge, Agent sandbox.
- **Without a tree:** "Shown once the job has ended." for a job that hasn't. In the first 10 seconds after a call or job ended its last steps may still be on their way, so it reads "Loading…", and from then on "No times are kept for this one."
- Everything works with the keyboard and at 375 px, and no state is shown by colour alone. Names from an agent enter the page as text only.

## One message while Groundly isn't running

While the alert at the top of the page says that Groundly isn't running:

- **A part that failed to load says nothing.** It keeps what it had read. If it never read anything, it stays empty: never "No jobs", never how to add a course, and no Try again beside nothing. A test that can't be drawn is such a part: its page keeps the heading and the link back.
- **What the student pressed still says why it failed**, where it does today. That holds for Stop, Cancel, Retry, Read the folder again, a search, a run, an answer check, Submit, opening a job or a call, and "Where time went".
- **A run button that was there stays.** Today the button goes when the read of the course list or the agents fails, and takes its own message with it.
- A request that fails while Groundly answers the status read keeps its own message, as today.
- When Groundly returns, every part is read again, as today. The message of something pressed goes when it is pressed again, as today.

A part can show its message for a moment, until the status read that its failure causes has come back.

## In the jobs list

A refused Stop, Cancel or Retry stands at its own job's row. It goes when that action is repeated or, for a Stop or Cancel, when that job has finished. Acting on another job doesn't clear it.

## Acceptance

### Must

**Recording**

1. Each of the eleven tools leaves one span with its name, the agent's name, the course and the counts of the table. A test holds the table to the pinned list of tools.
2. Through the real relay over stdio, a call has the name its agent gave, from an agent on the 2025-11-25 protocol and from one on 2026-07-28. An agent that gives no name has none in Core, over HTTP and through the relay.
3. For every tool, called well and called badly, `traces.db` holds no query, passage, title, question, answer, file name, path or error message, and no argument but the course. It holds no name of a course or a tool that doesn't exist, apart from the case of a course's name on a disk that ignores case. Tested on what the file received, from a caller that Core's process doesn't trace.
4. A name with control characters or of 1,000 characters is stored cleaned and cut.
5. A call with a `traceparent` that asks not to be recorded is recorded, and so is one with `OTEL_TRACES_SAMPLER=always_off`, tested in a process of its own.
6. With a `traces.db` that can't be written, and with an error while the counts are read, a tool gives the same result, and a failing tool the same error.
7. A failed call has the kind of its error: a course that doesn't exist, wrong arguments, a tool that doesn't exist (over HTTP, because the relay answers that itself) and a cancelled call. A refused map and a refused question are no failures.
8. A call made in a run is marked and is in neither list. The run goes on as before, its tools and its end included.

**Reading**

9. `GET /api/activity` gives the newest 50 calls, newest first, and each agent once with its last call, also one that last called before those 50. A call is in the first read after it ended. With `traces.db` locked by another process, the read still answers and other requests aren't held up.
10. Without `traces.db` the lists are empty. With a damaged one the reply is a named error without SQL or a path, and the rest of the page works.
11. None of the three routes starts a service or resets an idle time.
12. In a tree, equal steps are one row with their number, failures and time, and overlapping steps count once. No step is longer than the whole, also after a cancelled call. An index job shows as many failed files as the search service failed on. A file that Core couldn't open isn't in the tree, and the job's own list still has it. Two calls with the same trace id give two trees, neither with the other's steps.
13. An index job, an import and a run each give their tree. Files read before the search service crashed are in it. A job that hasn't ended or never started, one that a crash cut off and one whose spans are pruned give null.
14. An `activity.db` left by v1 is neither read nor changed.

**Page**

15. Settings shows the agents and calls as described, with the words for each tool, a failed call, a call without a course and an agent without a name.
16. Ten calls show, then up to 50. A new call appears without a reload. A hidden tab makes no repeated request.
17. The tree opens under a call and under a job, with the keyboard and at 375 px without sideways scrolling of the page. An opened call stays open and in the list while newer calls arrive. A tree opened as its job ends fills in without a reload. A job that hasn't ended, and one without a trace, each say so.
18. A job's row shows its start and duration, an interrupted one its start only, and one that never started neither. A time from another day names it.
19. An agent's name that holds HTML shows as text.
20. Each of `/`, Map, Practice, Material, Settings, a test and a result that was open when Groundly stopped shows exactly one alert, and so does one whose first reads fail. No part claims to be empty. Whatever is pressed says why it failed, a run button included, which stays. A single request that fails while Groundly answers shows its own message. After a restart the alert goes and every part is read again, without a reload.
21. A refusal stays at its job when the student acts on another.

**With the real Claude Code**

22. Claude Code appears as `claude-code` in Settings after one call over HTTP and after one through `groundly mcp`. An agent checks it in a home of its own, with the tool `list_subjects`, which needs no model.

### Later

| Later | Until then |
| --- | --- |
| A course page read as an MCP resource, and not with `get_page`, counts as a call | It isn't in the list. Its steps are in `traces.db`. |
| The tree of a job that is still working | It says "Shown once the job has ended." |
| A page of Groundly opened for the first time in a tab while Groundly is stopped, such as Settings from a course | The browser can't fetch it and shows an error until a reload, as today. |

### Paul

23. *Judgment, before the merge:* whether the list and the tree read well, in dark and in light, with calls of your own agent in it. An agent prepares both and checks everything around them that can be observed.

## Risks accepted

- **An agent can call itself anything**, also `claude-code`. The list is information, not a control.
- **Two chats of the same agent are one agent.**
- **A crash loses the last seconds.** So can a burst of more than 2,048 spans at once.
- **`traces.db` now says which agent used which course, and when**, for 7 days. Course names were already there on jobs. The file stays on this computer and is in no export or backup. Other accounts on the computer can read it, as they can read the rest of Groundly's API.
- **A call with a token that isn't a working run's** is refused and is in neither list, so an agent set up with a token of its own never appears.
- **One course can appear in two spellings** on a disk that ignores case, when an agent writes its name differently.
- **A removed course stays named** in the list until its calls are 7 days old, as it does on its jobs.
- **Settings left open adds spans of its own**, two for each read, as the open Groundly group does.
- **A student who turns OpenTelemetry off** for their whole computer (`OTEL_SDK_DISABLED`) has no list and no trees.

## Decision changes recorded with this spec

**Architecture spec**

- §3: traces never leave this computer, so they are in no backup and no paired device reads them. The exception for an OTLP export goes.
- §5 group 5: `activity.db` leaves the layout.
- §5 group 8: each MCP tool call has a span, with its reason, cost and alternative. The OTLP export goes, with its reason. The trace view is a tree for one call or job.
- §6: the activity log becomes the list of agent calls, and the trace inspector the tree.

**Rules**

- `.claude/rules/grounding-and-privacy.md`: traces never leave this computer. `remote.db`, `jobs.db` and `traces.db` are in no backup either. `activity.db` is no longer named.
- `.claude/rules/architecture.md`: the Tailscale socket answers 404 for agent calls and traces, as it does for backup and restore. `remote-pairing` builds that socket.
- `.claude/rules/conventions.md`: a span for each MCP tool call, and what it may hold.

**Other documents**

- `docs/v2/architecture-map.md` and `docs/v2/full-doc.md`: `activity.db` and the OTLP export go.
- `docs/v2/parity.md`, when it is built: `GET /api/activity` and activity logging are redesigned.

**What this card supersedes in the finished [8d spec](2026-12-22-v2-phase-8d-new-page-design.md)**, which stays as it is: that a part whose own read failed keeps its message beside the alert, and that, while Groundly isn't running, a course list that was never read shows its error with Try again and Map offers no run. The browser tests that pin these change with it.

The [feature-cards design](2026-12-24-feature-cards-design.md) gave this card the percentage of a model download. It stays in issue 87, as agreed on 25 December.

## Filled in while writing this spec

| Choice | Chosen | Why |
| --- | --- | --- |
| The course of a failed call | Left out | Nothing proves that every tool checks the course before it fails for another reason. |
| The name of the span | Holds the tool | A run's tree then has one row for each tool. |
| Recording regardless of the caller | Set in all four processes | A run's calls cross three of them. |
| Spans still in memory | Written before each read | Otherwise a job that has just ended would say that no times are kept. |
| Agents in the list | At most 20 | A caller can send a new name with every call. |
| Paired phones | The three routes aren't served to them | Traces never leave this computer. `remote-pairing` builds the socket that refuses them. |
| A tree just after its job ended | Read again for 10 seconds | The last steps are written a few seconds late. |
| How long an interrupted job took | Not shown | Its end is noted at the next start, which can be the next morning. |
| v1's list of results (map built, questions written) | Not carried over | The calls and the jobs show the same, with counts. |

## Left to the builder

- Names of the DTOs, the port and the components, within the import rules.
- The wording of each tool's sentence and of the kinds of error, as long as every tool has one and a kind that isn't known still gives words.
- How the one-message rule is shared, as long as it is one function or component.
- The look of the bar and of the tree's lines.
