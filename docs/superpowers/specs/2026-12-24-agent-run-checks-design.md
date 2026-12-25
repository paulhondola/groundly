# Checks that agents run themselves

**Status:** approved by Paul on 24 December 2026. Development tooling only. Nothing here ships with Groundly.

An agent runs every check it can, including live ones on the page with the real Claude, and records what it saw. Paul is asked only for what nobody else can do or judge.

This replaces the paragraph "Stops that need Paul" in [Faster tests and fewer waits](2026-12-24-faster-deliveries-design.md). The rest of that spec stands.

## Why

Paul is often called for live tests of the page that an agent could do in its own browser. The specs of Phases 7, 8a, 8c, 8d, 5b1 and 9a give Paul 12 checks. About ten don't need a person. In 8a the orchestrator ran two of them itself, and Paul only confirmed the result.

**It has failed if** Paul is still asked for a check that an agent could have run, or if a PR merges with a fault that Paul would have seen in a check an agent recorded as passed.

## Approaches

| Approach | Trade-off |
| --- | --- |
| **A. Checks are plan steps, run by the task's `implementer` (Paul's pick)** | Changes only texts and the tests that pin them. The script already refuses a task with unticked boxes. The checker is the same kind of agent that built the page |
| B. A separate checker agent | More independent, but needs a new agent, a new step in the script and a new entry in the run record |
| C. The orchestrator runs them | Fewest changes, but page contents fill the longest session, whose job is to direct agents |

## Who runs a check

An agent runs it, unless it is one of these:

- **Judgment:** whether something reads well, looks right or helps in a real study session. An agent still checks everything around it that can be observed, such as the layout at phone width.
- **Access:** a sign-in, a password, a system dialog, a device the agent can't reach, or a command only a person can type, such as `/wave`.
- **Consequences:** anything that costs money, publishes something or can't be undone.

"It uses the page", "it uses the real Claude" and "it is a manual check" aren't reasons. A check left to Paul names its reason in the spec, beside the check.

## Where checks go

- **Spec:** a check an agent can run is an ordinary acceptance criterion. Only the others stand under "Paul".
- **During the build:** the first real run of an outside program is the first step of the next task, as soon as the path works from end to end.
- **Before the merge:** the remaining agent checks form the plan's last task, "Check it for real". It comes before the review, so `requirements-reviewer` sees the evidence.

Each such step says what to prepare, what to do, what to look for, and the most real runs it may use.

A behavior that a test can cover still gets its test. A live check is for what tests with fakes can't show.

## Real runs of Claude

Paul gives standing permission. The plan's header sets the limit, and agents use it without asking:

``**Approved runs:** Task 8: Create topic map, at most 2 runs``

- `/phase` sets each limit itself: what the check needs, plus one repeat. It shows them at the handover, and typing `/deliver` or `/wave` approves them with the plan.
- The limit covers the whole delivery, across agents and sessions. Every started run counts, including one that failed or was stopped. The number used goes into the commit message and the note.
- Paul is asked when the limit is used up, when it isn't known how many runs were used, or when sign-in fails. It never allows paid usage.
- A usage limit isn't a question. The agent is resumed after the reset, as today.

## How an agent runs one

- It uses the built-in browser, in its own tab. If the session has none, it uses the Playwright browser of `tests/browser`. With neither, it returns `blocked`.
- It starts its own Groundly in a temporary home on a free port, with course material the plan names, and stops it afterwards. It names that home and port on every command, and checks that it reached its own server before it goes on and before it stops it. It never uses Paul's own courses or progress, and never stops a server it didn't start.
- **Evidence** goes into the commit message: the commit it ran on, what it did, what it saw for each thing to look for, and the runs used. No course text, private paths or account details, because the repository is public.
- It ticks the step only if it saw everything the step lists. "Probably fine" and "couldn't check" aren't passes.
- **If the check fails** and the spec says what is right, the same agent fixes it with a test and repeats the check. Otherwise it returns `blocked`.

## After the check

- A later fix can change what a check covered. `review-fixer` then repeats that check, within what is left of the limit, and records it the same way. After any other commit, such as a CI fix, the orchestrator has the check repeated when `requirements-reviewer` calls it uncertain. The result is then saved as a note, because a commit would need a new review.
- `requirements-reviewer` counts recorded evidence for a criterion. It is uncertain if a later commit changed what was checked, and unmet if something the step lists wasn't seen.
- Paul doesn't confirm agent checks. The final report lists them in one line each, with the runs used.
- Checks left to Paul are asked once, all together, when the PR is published, so CI runs meanwhile. Paul's answers are saved by criterion number, as today. One without an answer is asked again before the PR is marked ready, and the PR waits for it.

## What changes

| File | Change |
| --- | --- |
| `.claude/skills/phase` | Who runs a check, where it goes, the limits, and the handover list |
| `.claude/skills/deliver` | Limits used without asking, Paul's checks asked once, and the final report |
| `implementer` | How to run a check. A step within the limit isn't a reason to return `blocked` |
| `review-fixer`, `requirements-reviewer` | As under After the check |
| `plan-checker` | Reports a check left to Paul without a valid reason, a real run without a limit, and a step that doesn't say what to look for |
| `factory/README.md` | A sentence for each rule Paul meets |
| `tests/architecture/test_delivery_agents.py` | Pins these rules |

`/wave` and `phase-lead` follow the deliver skill. Only `phase-lead`'s own list of what it returns gets the agent checks added. The delivery script doesn't change.

## Order

This goes into Task 7 of the [faster deliveries plan](../plans/2026-12-24-faster-deliveries.md) and lands in that PR, after 8c, 8d and 5b1 have merged. The factory doesn't change while a delivery runs. Those three keep their approved plans. Paul can tell each session to run its remaining checks itself.

## Acceptance

1. Architecture tests check that the phase skill lists the three reasons, that the phase and deliver skills, `implementer` and `plan-checker` name `**Approved runs:**`, and that no text says a real run needs Paul because it uses an account or quota.
2. A `plan-checker`, given a copy of the 8d plan, reports the gate of Task 10 as a check an agent can run. It accepts criterion 41, the real study session, as Paul's.
3. In the next delivery, an agent runs at least one live check from start to finish without asking, and its evidence is in the commit.
4. The next `/retro` lists every question Paul was asked and says which an agent could have settled, and every fault Paul found that an agent's check had passed. If there are any of the second kind, approach B is considered again.

## Left out

- Changing the plans of 8c, 8d and 5b1.
- Screenshots as evidence. They would have to be stored somewhere, and could show course text.
