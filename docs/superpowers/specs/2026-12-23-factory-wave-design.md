# Factory waves

**Status:** approved by Paul on 23 December 2026, before [PR 79](https://github.com/paulhondola/groundly/pull/79) existed. Paul approved the changes under [After PR 79](#after-pr-79) later that day, together with the plan. Merged before its [rehearsal](#rehearsal) was finished. Development tooling only. Nothing here ships with Groundly.

One Claude Code session coordinates the deliveries of a wave. It starts one lead agent per phase, and each lead runs today's `/deliver` steps in that phase's worktree.

## Why

On 23 December 2026 Paul agreed to build the remaining v2 phases in waves of up to three. With today's factory that means three sessions, each opened in the right checkout, each asking its own questions, and Paul tracking which PR has to land first. Phases 7 and 9a both lost time to a session started in the wrong checkout.

**Success:** Paul types `/wave` with the approved plans in one session, answers questions in that session, and every phase ends merged or held for them.

**It has failed if** it needs its own run records or a background service, if one phase's problem stops the others, or if a phase can no longer be delivered alone with `/deliver`.

**This reverses a decision.** The [landing design](2026-12-21-factory-landing-design.md) of 21 December considered "one coordinator session drives every run" and rejected it, because one usage limit stalls every phase and `/deliver` would have to be rewritten. The rewrite turned out small, because nested agents can follow the existing steps and the script needs one new command. The usage limit is unchanged: all sessions share one account limit anyway, but one stopped session now stops every phase. [When something goes wrong](#when-something-goes-wrong) covers that.

## Scope

**Goals**

- Deliver up to three approved plans at once from one session.
- Keep the delivery script as the judge of every step.
- Land phases in the order their plans need.

**Non-goals**

- Planning. `/phase` interviews Paul and stays in its own sessions.
- Choosing what belongs to a wave, or starting a phase whose plan Paul hasn't approved.
- Running implementers of one phase in parallel. A phase has one writer at a time.
- Changing the workers' models: writers stay on Sonnet, reviewers and plan-checkers on Opus.
- Waves on a host other than Claude Code.

**Anti-goal**

An agent writes, commits or pushes outside its own phase's worktree and branch.

## After PR 79

[PR 79](https://github.com/paulhondola/groundly/pull/79) holds the factory simplification, the changes agreed after 8a and 9a, and the review rule. This design builds on it. What it changed here:

| Subject | Before | Now |
| --- | --- | --- |
| Review after a fix | Every chosen role reads only the fix | Requirements and security read the whole PR again. Agreed after 8a, already in PR 79 |
| Session check | To be adjusted for waves | PR 79 already accepts a session in the main checkout. One fault is left: it looks at the session's last folder, so a coordinator that once ran `cd` into one phase makes the script refuse every other phase. Reproduced with a real transcript on 23 December |
| Full test runs | One at a time across phases, through a lock on the Mac | None on the Mac. CI runs them. See [Tests](#tests) |
| A database version that `main` also changed | Not covered | `deliver update` and landing send it to the `merge-resolver`, like a conflict. `ready` lets it through to landing, where PR 79 refuses it |
| Late rounds | From the third round | Once two fix rounds are used, which is the same moment in a run without updates. A full review caused by taking `main` in doesn't count |

## Approaches

| Approach | Trade-off |
| --- | --- |
| **A. Coordinator, one lead per phase, workers under the leads (Paul's pick)** | One place for questions and landing order. Each lead keeps its own context, and `/deliver` is reused. One stopped session stops the wave. |
| B. One session that runs every phase's steps itself | One level fewer. Three deliveries' reports fill one context, and the steps of different phases can be mixed up. |
| C. One `/deliver` session per phase, as today | Nothing to build, and a stopped session stops one phase. Paul opens the sessions, answers in three places and orders the landings. It stays available, and it is the fallback. |

Agent teams were ruled out: they are experimental, and a teammate's own subagents can't run in the background.

## What is known about nested agents

From the [Claude Code documentation](https://code.claude.com/docs/en/sub-agents.md), and from a test in the desktop app on 23 December 2026 with one lead and two workers in a scratch repository:

| Fact | Source |
| --- | --- |
| Agents nest up to three layers below the session. This design uses two | Documentation. In the test, the second layer had no Agent tool, which this design doesn't need |
| 64 agents can run at once on this Mac. Three leads with ten reviewers each are 33 | Documentation |
| A lead can start several workers in one reply. They run in parallel, and the lead continues when the slowest returns | Test |
| A lead that ends its reply is woken when its own background command finishes | Test, with a 45-second command |
| A lead and its workers can use the Write tool and commit in an existing worktree when the session was started in another checkout of the same repository | Test, with a worktree outside the session's repository |
| Subagents can't ask Paul anything | Documentation and test |
| Every agent starts in the session's folder, not in the phase worktree | Documentation and test |

Not known yet, and part of the [rehearsal](#rehearsal): waits as long as real CI, continuing a lead that has returned, a restart or usage limit in the middle of a wave, permission checks on a lead's push, and Auto-fix on several PRs in one session.

## The agents

| Level | Model | Job |
| --- | --- | --- |
| Coordinator: the session Paul types `/wave` in | Opus, high effort | Starts leads, carries questions and answers, decides whose turn it is to land. Never edits, commits, pushes or runs a guarded factory command. It may run the read-only `locate` and `status` |
| `phase-lead`, one per phase | Opus, high effort, set in its agent file | Orchestrates one delivery, following the deliver skill |
| Existing workers | Unchanged | One task, fix, merge, check or review |

`opus` currently means Opus 5.6. The files use the alias, like the existing agents.

## `/wave`

A new skill, `.claude/skills/wave/SKILL.md`, which only Paul can start.

**`/wave <plan> [<plan> ...]`** approves each named plan as committed, exactly as `/deliver <plan>` does today, with the same authorization for that plan's branch and PR. The coordinator then:

1. Checks that the session's Git root is the main checkout, on `main` with nothing uncommitted. Otherwise it stops and says where to open the session. Notes the commit of the main checkout.
2. Finds each plan's worktree among the registered phase workspaces and runs `deliver locate <plan>` there. A plan that fails is reported, and the others go on.
3. Reads each plan's `**Lands after:**` line (see [Order](#order)) and refuses a circular wait.
4. Starts one `phase-lead` per plan, in the background, described as `Deliver <phase>`. It passes the plan, the worktree's absolute path, the branch and the main checkout's path. A plan that depends on a phase still being built starts too, and waits where its plan says so.
5. Handles what the leads return until every phase is merged, held or stopped by Paul.

At most three leads work at once. A lead that has returned uses no place, so three waiting leads can't block a fourth plan they wait for. When a place frees, a returned lead that can continue goes before a new plan, and new plans go in the order given. Typing `/wave <plan>` again in the same session adds a plan, so a phase planned later can join when it is ready.

**`/wave`** without a plan changes nothing. It runs `deliver status` in every registered phase workspace that has an unfinished run, and reports the phase, next step and PR. If this session has leads, it adds what each one waits for.

The coordinator keeps no record of its own. The run records in the worktrees and the PRs on GitHub are the state, so a new session can rebuild the picture from them.

## The lead

A new agent file, `.claude/agents/phase-lead.md`. It tells the lead to read `.claude/skills/deliver/SKILL.md` in the main checkout and follow it, with these differences:

- **Session.** The skill's instructions to open a fresh session in the worktree don't apply. It works in the worktree from the main checkout's session.
- **Folder.** Its shell starts in the main checkout, so every shell command starts with `cd <phase root> &&`. It pushes by branch name, `git push origin <branch>`, never `HEAD`, because a forgotten `cd` would otherwise push `main`. Before starting, it checks the worktree's Git root and branch.
- **Workers** get the phase root and branch, as today, and four more instructions: start every shell command with that `cd`, use absolute paths with the file tools, leave full test runs to CI (see [Tests](#tests)), and read `AGENTS.md` and `.claude/rules/` in the phase root. The session loads those files from `main`, and a phase may have changed them. Reviewers are the exception: their protocol has them read the rules at the base, so a branch can't relax the rules it is judged by.
- **Questions.** Where the deliver skill says to ask Paul, the lead returns the question instead. See [What a lead returns](#what-a-lead-returns).
- **Landing.** It runs `deliver land` only while it has the turn, and returns `ready-to-land` whenever it needs one: after `deliver ready`, whether `status` then says `land` or `held`, after a fix or a conflict on a held PR, and when a new lead takes over a landing. Closing the run of a merged PR needs no turn.
- **Auto-fix.** It never turns on the PR monitor. The app delivers those events to the session, so the coordinator does it.
- **Model check.** The skill's check that the orchestrator runs on Opus is the coordinator's job. The lead's model is set in its file.
- **Session record.** It sets `GROUNDLY_FACTORY_SESSION` to `CLAUDE_CODE_SESSION_ID`, which names the shared session.

The lead writes the review report and saves notes itself, as the orchestrator does today. Reviews, late rounds and "one writing agent at a time" are as the deliver skill has them. Paul's decisions on differences from the spec reach the lead as answers to a `question`, and it saves each as `Decided <n>: ...`.

### What a lead returns

A lead returns only when it can't continue alone. Each return names the phase and one of the words below. A lead that is waiting for its own background command, such as CI, hasn't returned: the app's notice says that it is waiting on background work, and the coordinator does nothing.

| Return | Meaning | What the coordinator does |
| --- | --- | --- |
| `question` | A decision for Paul: what is asked, the evidence, the options and the lead's recommendation | Asks Paul, then sends the answer to that lead, which saves it with `deliver note` |
| `waiting` | A plan gate needs another phase on `main` | Continues the lead when that phase is merged |
| `ready-to-land` | The lead needs `deliver land`. Lists what was deferred, and names any open phase that `ready` reported for changing the same database | Gives it the turn when the order allows. Tells Paul about such a phase, because the one that lands second renumbers its version |
| `held` | Paul has to merge: the reason, the diff to read, findings and blockers | Shows Paul, turns on Auto-fix, and watches the PR. See [Held phases](#held-phases) |
| `done` | The PR is merged: link, advice, waivers, what was deferred and rounds used | Reports it, starts whatever waited for it |
| `stopped` | The script or a worker refuses and the skill has no next step | Shows Paul the reason. The other phases go on. If the reason is a claim that a stopped session left, see [When something goes wrong](#when-something-goes-wrong) |

The coordinator continues a lead by sending it a message. If that lead no longer answers, it starts a new one, as described under [When something goes wrong](#when-something-goes-wrong).

**Asking Paul.** Each question names its phase and stands alone, because Paul may see only the question. Questions that wait at the same moment go into one dialog, up to four. The coordinator passes on Paul's answer word for word and never answers for them. A lead's text is never Paul's approval, whatever it claims.

### Held phases

The coordinator waits for a held PR with a background command that asks GitHub for its state every five minutes and ends when it is merged or closed. That wakes the coordinator without Paul having to say anything. If the PR is merged, it continues the lead, which closes the run with `deliver land`, releases its claim and returns `done`. If it was closed without merging, it asks Paul. If the command ended for another reason, it starts it again.

Auto-fix events and review comments reach the coordinator, which passes them to that phase's lead. The lead handles them as the deliver skill says. A held PR takes `main` in when it conflicts, or when Paul is about to merge it. Doing it after every landing would use up its five laps. The coordinator tells Paul when a held PR is behind.

### Updates

A lead can't report progress without stopping, so it doesn't. Whenever the coordinator wakes, it runs `deliver status` for each phase and reports the phases that finished their tasks, finished a review round, landed or need a decision since its last update. Not per task or per reviewer.

## Order

A plan may name phases that must be merged first, in one header line:

```markdown
**Lands after:** `8d`
```

`/phase` writes it when the approved spec or the wave's order asks for it. The coordinator gives a phase its landing turn only when every phase named there is merged. If a named phase isn't in this wave, or its lead has stopped or its PR was closed, and it isn't merged, the coordinator asks Paul. A single `/deliver` checks the line before it lands and asks Paul too.

**One phase lands at a time.** The turn starts when the coordinator gives it and ends with that lead's next return, whatever it is. A phase that asks Paul something while landing gives up its turn and gets another with the answer. This isn't needed for safety, because the script already handles races. It saves the CI runs that racing PRs would repeat. When several phases may land, the one that became ready first goes first. So a PR waiting for Paul doesn't block the wave, except for phases that must land after it.

**Work that needs another phase's code.** Some tasks can't start until another phase is on `main`: 5b1's page work belongs on the page that 8d builds. The plan puts those tasks last, behind a gate that names the phase and says that `main` is taken in there. A phase named at a gate is also on the `**Lands after:**` line, so a circular wait is found at the start. Approving the plan approves that merge. At the gate the lead returns `waiting`. Once the named phase is merged, it takes `main` in as described next, and continues with the task.

## Taking `main` in before landing

Today only a landing PR can take `main` in by itself. In a wave `main` moves while other phases are still being built, so three more cases need it:

| Case | Today | In this design |
| --- | --- | --- |
| A plan starts after another phase has merged | `deliver start` refuses, because the branch lacks the current `main` | The lead has a `merge-resolver` merge `origin/main` before `start`. The run hasn't begun, so the branch holds only documents Paul approved. If the merge had a conflict, the lead shows Paul the resolved text in a `question` before it starts. `deliver start` refuses such a branch without `--accept`, so a session that takes over can't skip the question. The PR isn't held for it |
| A plan reaches a gate, or `deliver ci` reports `conflicted` before landing | Paul merges and accepts with `--accept` | The lead runs `deliver update` |
| The PR conflicts with `main` after its review, with CI green, or `main` also changed one of its databases | `deliver ready` refuses, and Paul is asked | `deliver ready` passes. Landing already knows how to resolve both, have the result reviewed and hold it |

**`deliver update`** is new. It is the landing's update step, allowed before landing, when every commit so far is accepted and the checkout is clean:

- **Clean merge:** the script merges `origin/main` itself and proves that the result is exactly Git's own merge.
- **Conflict,** or a database version both sides changed: the script returns the checkout to where it was, records the conflict, and `status` reports `resolve`. After the `merge-resolver`'s commit, `deliver update` accepts it only if it merges the recorded commit onto the run's head and gives each such database a version above `main`'s. The record survives a new session, so an unfinished update continues instead of asking Paul.
- **Reviews:** an earlier review no longer counts, and the next one reads the whole PR with all ten roles. Its advice and waivers stay. It uses no fix round, so it doesn't bring the late-round limits closer.
- **Merging:** the run remembers each merge whose conflict an agent resolved, including one that Paul accepts with `--accept` because the script couldn't. The PR is then held for Paul once it is ready, who is shown those resolutions, even though all ten reviewers read the resolution. That keeps the rule in `AGENTS.md` that a delivery merges itself only when no conflict had to be resolved.

After any of these, while tasks are left, a `plan-checker` compares the remaining tasks with the merged code. It gets the plan, the commit and the first open task. A problem goes to Paul as a `question`. If Paul agrees to a change, the lead edits the plan exactly as agreed, commits it, has one `plan-checker` read it again, and runs `deliver start <plan> --accept`, or plain `start` if the run hasn't begun. The plan is the only file a lead ever edits, here and for the rule-file line the deliver skill allows.

## Tests

In a wave, no agent runs a full suite on the Mac. A worker runs the tests its change affects, plus `ruff` and `pyrefly`. The full run is CI on the pushed commit.

- One full run took 1 h 07 on the Mac in 8a. CI takes 25 to 30 minutes and doesn't use the Mac.
- Between them the CI jobs cover the whole Python suite, the browser and website tests, and on macOS the tests that start real processes and models.
- **The cost:** a failure that a local run would have caught uses one of the phase's three CI rounds. Tests not marked `slow` run in CI only on Linux, so a worker that changes macOS-specific code runs those tests itself.

`review-fixer` is told to run the full suite once before it returns. In a wave the lead's instruction replaces that. A single `/deliver` keeps it. A timing that decides a blocker is reported as measured on a busy machine.

## What changes in the repository

| File | Change |
| --- | --- |
| `.claude/skills/wave/SKILL.md` | New: the coordinator |
| `.claude/agents/phase-lead.md` | New: the lead |
| `factory/src` | `deliver update`. `ready` lets a conflicting PR and a database clash with `main` through to landing, and starts the landing held when an agent resolved a conflict earlier. The session check accepts a session that was started in the main checkout, wherever its shell went since |
| `factory/test` | The cases under Acceptance |
| `.claude/skills/deliver/SKILL.md` | That a `phase-lead` may follow it from the main checkout's session. When to run `deliver update`, and its two new steps. How late rounds are counted |
| `.claude/skills/phase/SKILL.md` | The `**Lands after:**` line and the gate. The handover offers `/wave <plan>` beside `/deliver <plan>` |
| `.claude/agents/merge-resolver.md` | It may be started before landing, and before a run begins with a merge that may not conflict |
| `.claude/agents/plan-checker.md` | It may be asked to check only the remaining tasks against merged code |
| `.claude/skills/retro/SKILL.md` | Finding a lead's transcript, below. In a wave, the phase's lead and workers must have stopped, not the whole session |
| `factory/README.md`, `AGENTS.md` | What `/wave` is, and that `/deliver` still works alone |
| The landing design and the deliver orchestrator design | One line each, pointing here |

**Run records, claims and landing stay as they are.** They are already per worktree, and the script takes the phase from the folder it runs in. `deliver update` also helps a single `/deliver`, which asks Paul about these conflicts today.

**`/retro` stays per phase.** A run record names the session, and a wave shares one. The retrospective opens `~/.claude/projects/*/<session>/subagents/`, takes the agents of type `phase-lead` described as `Deliver <phase>`, then the agents whose `parentAgentId` is one of those. Each agent's `.meta.json` holds these fields. The coordinator's own tokens are reported once, for the wave.

**The session check.** `claim acquire deliver` refuses a session started in another worktree, and accepts one started in the main checkout, which the deliver skill then judges: `/deliver` typed there stops, a `phase-lead` goes on. The coordinator runs commands for a phase in a subshell, `(cd <phase root> && ...)`, so its own folder never moves.

## When something goes wrong

| Case | What happens |
| --- | --- |
| A worker fails or a check refuses | As in `/deliver`. Only that phase is affected |
| A lead ends without a valid return and without background work | The coordinator runs `deliver status` in that worktree and sends the lead back to it once. If that fails, it starts a new lead |
| A new session finds the claims of an old one | The new leads return `stopped` with the owner named in the refusal. The coordinator makes sure that session and its agents have stopped, asking Paul if it wasn't this session, and then continues each lead with permission to use `claim recover` |
| A lead can't be continued | The coordinator makes sure the old lead and its workers are stopped, then starts a new lead, which uses `claim recover` with the owner named in the refusal. Finished tasks aren't repeated |
| Usage limit | Every agent stops. After the reset, the coordinator continues each lead. It uses no fix rounds. Never turn on paid usage |
| The session closed or the Mac restarted | Resume the session, or open a new one in the main checkout, and type `/wave` with the same plans. The run records decide what is left |
| Paul wants one phase out of the wave | The lead finishes or stops its worker, releases its claim and stops. If it can't, the claim is recovered as above. `/deliver <plan>` in its worktree then continues alone |
| The main checkout changed | After each return, the coordinator checks that the main checkout is still on the noted commit with nothing uncommitted. If not, it stops giving out work and shows Paul what changed. It doesn't repair it |
| Auto-fix can't watch several PRs | The coordinator says which held PRs aren't watched. Paul merges them as they are, or asks for `/wave` to continue them |

While a wave runs, Paul doesn't edit or switch the main checkout, and nobody changes `factory/` or `.claude/` there.

**This is a real cost.** A wave can take days, and the main checkout is where Paul's other work happens. Work on the website or the thesis during a wave needs its own worktree. Starting the coordinator in a worktree of its own would avoid this, but Claude Code guards sessions in worktrees differently, and a refused write stopped 9a for five hours.

## What this can't do

- The folder rule is an instruction. The check of the main checkout finds a stray write there after the fact. It doesn't find one in another phase's worktree, but that phase's script refuses foreign commits and uncommitted files at its next step.
- The coordinator sees only what leads return. As today, the script catches skipped steps, not a dishonest report.

## Rehearsal

On the disposable fixture from the [verification runbook](../../../factory/workspace-verification.md), with its fake `gh` and local `origin`. Paul starts it, because only they can type `/wave`. Leave `GROUNDLY_WORKSPACE_HOME` unset, so the worktrees sit in `.claude/worktrees/` as they do for real. Three plans of two tasks each: the second lands after the first, changes the same lines in its first task and has a gated last task, and the third is added with a second `/wave` line after the first has merged. The fake `gh` fails one CI run that the change caused.

Record for each: the version, what happened, and whether the design holds.

1. The leads work at the same time, each only in its own worktree, and the main checkout is unchanged.
2. A lead waits 20 minutes for CI and wakes when it ends.
3. A question from each lead reaches Paul in the session, and each answer reaches the right lead.
4. The second phase waits at its gate, takes in `main` after the first merges, and ends held because of the resolved conflict. After the merge is simulated, the coordinator notices and closes the run.
5. The third phase takes `main` in before it starts.
6. A lead sends its `ci-fixer` back to work after the fixer reported the cause, so the same agent makes the fix.
7. The session is closed in the middle of a task and resumed with `/wave`. No finished task is repeated.
8. In auto mode, a lead's push and PR commands aren't blocked. If they are, note what Paul has to allow.
9. `/retro` finds each phase's lead and workers.
10. A blocker that breaks nothing goes into the phase's issue. Paul says that it can't wait, and it is fixed before the merge.

The fixture pushes to a local folder, so it can't show how auto mode treats a push to GitHub. Auto-fix on two real PRs and a real usage limit can't be rehearsed there either. The first wave checks all three, so Paul stays at hand until the first real push, and the retrospective reports them.

If 2, 3, 6 or 8 fails with no small fix, waves wait and Paul uses one `/deliver` session per phase.

## Acceptance

1. `/wave` from a worktree, or from a main checkout that isn't clean and on `main`, starts nothing and names the right folder.
2. The agent file sets the lead's model to Opus and its effort to high. The rehearsal transcripts show it, with workers on their own models.
3. Rehearsal steps 1 to 10 are recorded, and steps 2, 3, 6 and 8 passed. Open: on 24 December Paul decided to merge before the rehearsal was finished. The [runbook](../../../factory/workspace-verification.md) has the results so far.
4. A single `/deliver <plan>` in a phase worktree still works from start to landing, on the same fixture.
5. A session started in the main checkout can claim a phase after its shell was in another phase's worktree. A session started in another worktree can't, as long as its shell is still there.
6. Factory tests for `deliver update`: a clean merge moves the run's head and base. A merge whose tree differs from Git's own is refused. A conflict leaves the checkout as it was and `status` reports `resolve`, also in a new session. A resolver commit that merges another commit is refused. A database version both sides changed reports `resolve` although Git merges it cleanly, and is refused until it is above `main`'s. It refuses while landing, with uncommitted changes or with unaccepted commits. An earlier review no longer counts, and its waivers stay.
7. Factory tests for landing: a PR with a resolved earlier conflict is held once ready and never merged by the script. A PR that conflicts after its review, or whose database version `main` also changed, passes `ready`, and `land` then reports `resolve`.
8. `pnpm check`, `pnpm test` and the repository's architecture tests pass. A test checks that `phase-lead` names its model and effort, like the one for the reviewers.

## When to build it

After [PR 79](https://github.com/paulhondola/groundly/pull/79) has merged, with no delivery running, because both edit the deliver skill. These are delivery files, so this can't run through `/deliver`. It is an ordinary branch and PR, shared with the [work that can wait](2026-12-23-factory-later-design.md), reviewed with `/review`, and Paul merges it.

If it isn't ready when Paul wants to start wave 1, the wave starts with one `/deliver` session per phase. Nothing waits for this.

## Left to the builder

- The wording of the skill, the agent file and the instructions to workers.
- How the coordinator finds the registered workspaces, for example from `git worktree list`.
- The exact fields of a lead's return, as long as they carry what the table says.
