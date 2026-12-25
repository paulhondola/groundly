# Deliver orchestrator

> The [phase workspaces design](2026-12-17-factory-phase-workspaces-design.md) supersedes this document's shared-checkout assumption. Each delivery retains this orchestrator and task order inside its own phase worktree. The [factory waves design](2026-12-23-factory-wave-design.md) lets one session run several of these orchestrators as agents.

Approved by Paul on 16 December 2026. Development tooling only. Nothing here ships with Groundly.

This replaces the [Claude-native delivery design](2026-12-15-claude-native-delivery-design.md) and its plan. The T3 [delivery](2026-12-15-delivery-workflow-design.md) and [queue](2026-12-15-claude-delivery-queue-design.md) designs stay as history.

## Why

Grilling, the spec and the plan need Paul. After they approve a plan, they still carry the work between agents with prompts that hold almost no decisions: "proceed", "review the PR", "fix the issues found", "fix the failing CI".

**Success:** Paul types `/deliver <plan>` and is next needed at a real question, or at a PR that is ready to merge.

**It has failed if** Paul has to watch it, if it uses noticeably more of their Claude limits than working by hand, or if maintaining it becomes a project.

## Scope

**Goals**

- Take one approved plan to a reviewed PR that is ready to merge, using a dedicated agent for each job.
- Give every plan task its own new implementer.
- Continue after a crash, a usage limit or a new session without repeating finished work.

**Non-goals**

- Writing specs or plans, merging, releasing, or changing the review policy.
- Several plans in one go. The queue waits until single runs have proved themselves.
- Parallel agents within a delivery, other providers, or a background service.

## Approaches

| Approach | Trade-off |
| --- | --- |
| **Claude Code session as orchestrator (Paul's pick)** | Can ask questions mid-run, adapt, and pass on what earlier agents learned. A model can skip a step, so a script must pass at each gate. |
| Saved Claude Code workflow | Fixed order and a small session context. It can't ask anything mid-run, and a new session can't reuse the saved results of an old run. |
| Node program calling `claude -p` | Most control, but questions, progress display and usage-limit waits become ours to build. |

The earlier design kept one implementer for the whole plan. Paul chose one per task. A crash then loses one task at most, and no agent carries a very long context. The cost is that each implementer reads the plan and recent commits again.

## How a run goes

```text
/deliver <plan>
  start     script: branch, plan and checkout are fit to run
  task 1..N implementer → script: task check
  publish   orchestrator: push, draft PR
  CI        script: wait for this commit's run
              red → CI fixer → push → CI
  review    ten reviewers → one report → script: record it
              blockers → review fixer → push → CI → review
  ready     script: recheck everything, take the PR out of draft
  report    PR link, advice left over, questions asked, fix rounds used
```

**Starting.** Paul starts Claude Code in the phase worktree, on the branch that holds the plan:

```bash
claude --model opus --advisor opus --permission-mode auto
```

Typing `/deliver <plan>` approves that plan as committed. It authorizes commits, ordinary pushes to that branch, one draft PR to `main`, and marking it ready. Claude can't start the skill by itself. `/deliver` with no plan shows where the current run stands and changes nothing.

**Tasks.** The next task is the first `### Task N` with an unticked box. The orchestrator starts an implementer with the plan path, the task number and the notes from earlier tasks. The implementer reads `AGENTS.md`, the plan and recent commits, does that task only, ticks its boxes and commits. It can make several commits. It returns `done` or `blocked`, the checks it ran, and any note a later task needs. The task check must pass before the next task starts.

**Publishing.** Once every task is done, the orchestrator pushes without force. It reuses the branch's open PR or opens a draft. Looking first means a repeated step can't open a second PR.

**CI.** The script finds the `ci` workflow run for the exact commit and waits for it. Runs take 5 to 14 minutes, so it waits in the background. The run's own result decides about the merge. Since [faster deliveries](2026-12-24-faster-deliveries-design.md), `ci` also returns before the run ends, when a job has failed or every short job has passed, and the script names the three slow jobs. If no run appears, it checks for a conflict with `main`, because GitHub doesn't run PR checks on a conflicted branch. A conflict or a missing run goes to Paul. If the CI fixer finds the failure has nothing to do with the change, such as a network error, the orchestrator reruns the failed jobs once for that commit without using a round.

**Review.** The orchestrator follows `.claude/skills/review/SKILL.md`: all ten reviewers, in parallel, each in a fresh context. Advice is reported and not fixed. Blockers go to the review fixer, which checks each one against the code before changing anything. A blocker it disputes goes to Paul. Any new commit makes the old review stale. Since the [factory simplification](2026-12-22-factory-simplification-design.md), the next round runs only the reviewers a fix concerns. The review waits until Paul has decided on every note that names a difference from the spec.

**Ready.** The script marks the PR ready only if every check below passes at that moment. Paul merges. Superseded for clean updates by the [landing design](2026-12-21-factory-landing-design.md).

## The agents

| Agent | Job | Model |
| --- | --- | --- |
| Orchestrator (Paul's session) | Starts agents, runs the script, asks Paul, writes the PR text and the review report. Never edits code and doesn't read full diffs. | Opus |
| `implementer` (new) | One plan task | Sonnet with Opus Advisor |
| `ci-fixer` (new) | One failing CI run, starting from its logs | Sonnet with Opus Advisor |
| `review-fixer` (new) | The confirmed blockers from one review | Sonnet with Opus Advisor |
| Ten existing reviewers | Read-only review of the whole change | Opus, named in each reviewer's file |

The three new agents can edit and run commands but can't start other agents, push, merge, or change what the plan asks for. Only the first of those is enforced by their tool list. The rest are instructions, and the checks catch plan changes. They use test-driven development for behavior and the project's own rules. The `implementer` uses Impeccable for web work.

The `--advisor` flag applies to one session and changes no settings, so the isolated profile in the earlier design isn't needed. Subagents inherit the advisor, which is why the CI fixer has it too. The earlier design wanted plain Sonnet there.

## The script

One small TypeScript command in `factory/`, a standalone project that Node 26 runs directly. It has no runtime dependencies and no build step. It owns the run record and is the only thing that writes it. The record lives in `.git/groundly-delivery/`, so it's never committed.

| Command | Passes only if |
| --- | --- |
| `start <plan>` | The branch isn't `main`, contains the current `origin/main`, and has a clean tree. The plan is committed, every box sits under a numbered task, every task has boxes, and at least one is unticked. The delivery files match `origin/main`. Records the approved plan, the base and the starting commit. For a run already on record, it resumes instead (see below). |
| `status` | Always. Shows the plan, next step, rounds used, notes and PR. |
| `task <n>` | Same branch, clean tree, and new ordinary commits on top of the recorded one. Every box in task `n` is ticked, no other box changed, and the plan text is otherwise as approved. The delivery files are untouched. |
| `fix` | The same rules as `task` for the commits of a CI or review fix, except that no box may change. |
| `note <text>` | The text isn't empty and doesn't start with `--`. Saves a note for later agents: an implementer's, or Paul's answer to a question. |
| `round ci` or `round review` | A fix round is left. Uses it up, but only once per commit, so a resumed run isn't charged twice. `--extra` adds the round Paul just agreed to. |
| `ci` | The run for the current commit succeeded. Otherwise it reports failed, missing or conflicted. |
| `review` | The report covers the current commit and merge base, and includes all ten roles. Blockers are recorded and prevent `ready`, unless Paul waived them, with their reason recorded. |
| `ready` | CI and the review both passed for the commit now on GitHub, the PR targets `main` without conflicts, the merge base hasn't changed, and the tree is clean. |

**Delivery files** are the ones that control a run: `.claude/` except its rules, `.mcp.json`, `.agents/`, `.codex/` and `factory/`. A plan that changes them can't use `/deliver`, because a run must not rewrite its own rules. That includes the PR that builds this. `AGENTS.md`, `CLAUDE.md`, `.claude/rules/` and `.github/` can change only if the approved plan's header lists the file on its "Rule files changed" line. Phase plans do update the rules, and CI is one of the checks a run has to pass.

## When something goes wrong

- **A task check fails or an implementer stops early.** Send the reason to the same implementer once. If that fails, start a new one, told to inspect what was left. Then ask Paul.
- **An agent is blocked, or the plan needs a decision from Paul.** Ask them, save the answer as a note and continue. If the answer changes the plan, they edit and commit it, then type `/deliver <plan>` again.
- **Paul merged `main` into the branch**, for example to resolve a conflict. Ask before continuing, then record their yes the same way. Review and CI run again on the new commit.
- **The PR was closed or merged during the run.** Stop and ask. Never open a second one.
- **Rounds run out.** Ask Paul, showing what still fails. Each yes adds one round.
- **Crash, closed session or compacted context.** Type `/deliver <plan>` again. The script works out the next step from its record, the commits and GitHub. Finished tasks aren't repeated and rounds aren't reset. Resuming skips the checks that only make sense at the start:
  - If there are new commits, run the task check first. If it passes, the task was finished and only the record was behind. If not, a new implementer picks up the same task.
  - If the tree has uncommitted changes, the next agent is told to inspect them before doing anything else.
  - If `main` has moved, carry on. Only a conflict matters, and the CI and ready checks catch that.
- **The plan's text changed since it was approved.** Show the difference and ask before continuing, because an agent may have made the change. `start <plan> --accept` records their yes.
- **Whatever an agent leaves behind stays.** Never reset, stash, rebase or force-push.
- **Usage limit.** An open session waits and continues by itself if the limit resets within 24 hours, up to three times in a row. For a weekly limit further out, type `/deliver <plan>` again after the reset. Limits don't use up fix rounds. Never turn on paid usage.

**Fix rounds: three for CI, two for review.** The earlier design had two of each. PR 60 only went green on the third push after its first CI failure. One of those pushes was mainly a review fix, so this is a small margin rather than a measured need.

## What the checks can't do

- They catch forgotten steps and stale evidence, not a dishonest report. The orchestrator writes the review report itself.
- Agents use Paul's GitHub login, and `main` has no required checks. "Never merge" is an instruction, not a lock. Paul can change that in GitHub's branch settings.
- Nothing stops a second session or another tool from editing the checkout. The script notices foreign commits and uncommitted changes at the next check.

## What changes in the repository

- **Add** the `/deliver` skill, the three agent definitions, and a one-page README covering start, resume and stop.
- **Replace** `tooling/factory/` with the standalone `factory/` project: the commands above, their tests, and a type check. The profile and route evidence, the ownership lock and the fixed CI job list go.
- **Remove** the T3 workflow, its tests and its README, plus the `delivery-status` skill and its line in `CLAUDE.md`. They stay in the history of `agents/software-factory`. The earlier design kept T3 for comparison, but two delivery systems are more to maintain than the comparison is worth.

## Acceptance

1. **Script tests** in temporary repositories with a fake `gh`, run in CI together with the type check. Each command's refusals above have a test. Others cover a task with several commits, resuming after a crash before and after a commit, an edited plan, and rounds surviving a restart.
2. **Rehearsal** with a throwaway three-task plan in a scratch repository, stopping before publication. Confirm which models ran, that an implementer really consulted the advisor, and that the run resumes after the session is closed during task 2.
3. **First real run** on a small approved Groundly plan, through to a ready PR that Paul merges. Record their interventions, permission prompts, the questions asked, fix rounds and usage. If the orchestrator stops early without a question, try Claude Code's `/goal` before adding code.
4. **Then Phase 5b**, if the first run needed Paul only for real questions.

Waiting out a real usage limit stays unproven until one happens during a run.

## Rehearsal

Run by Paul on 16 December 2026 with Claude Code 2.1.339, on a three-task plan in a scratch repository. Checked afterwards from the commits and the session transcripts.

| Question | Result |
| --- | --- |
| New implementer per task, on Sonnet | Yes. Three separate agents, all `claude-sonnet-5-5`, with an Opus 5.5 orchestrator. |
| One task at a time, each accepted by the script | Yes. One commit per task, with a failing test first each time. |
| A later task uses an earlier task's choice | Yes. Task 2 imported the function name Task 1 chose, passed on as a note. |
| Resume in a new session | Yes. The first session closed after Task 2 was committed but before it was checked. The second checked it and went on to Task 3. Nothing was repeated. |
| Stops before publishing when told to | Yes. Nothing was pushed. |
| An implementer consults the advisor | **Not observed.** Opus 5.5 was attached to every agent, but none called it on tasks this small. |

It also showed a gap: Task 2's note was lost, because the session closed before the orchestrator saved it. Implementers now repeat their note in the commit message.

Not covered: closing a session in the middle of a task, a blocked agent, a refused check, permission prompts, and everything from publishing onwards.

## First real run

Phase 6a, on 17 December 2026. The [retrospective](../../../factory/retros/2026-12-17-phase-6a.md) has the details. The reviewers took the session's model and ran on Sonnet, so each reviewer's file now names Opus.

The plan had contradicted its spec in three places, and the implementer built what the plan said. Three things follow from that run:

- **`plan-checker`**, a read-only agent on Opus, compares the plan with the whole spec in `/phase`, before Paul approves it. Implementers and the requirements reviewer follow the spec where the plan differs.
- **History.** The script adds every command that can change a run to `.git/groundly-delivery/<plan>.jsonl`, with its refusal, CI result or review. Later runs never overwrite it.
- **`/retro`** writes the retrospective of a merged run from that history and the transcripts. Paul approves every change that comes out of it, and a lesson has to happen twice before it becomes a rule, unless it's serious.

## After Phase 6b

Phase 6b, merged on 18 December 2026. The [retrospective](../../../factory/retros/2026-12-18-phase-6b.md) has the details. These changes follow from it:

- **Two plan-checkers** read the committed plan, because each found problems the other missed. `workspace plan <plan> <checked-commit>` refuses a plan when the plan, a spec or a rule changed after the commit the last checker read.
- **An unmet mandatory criterion is a blocker**, whatever severity its reviewer gave it.
- **A finding from an automatic check during a task** goes to a `review-fixer` before the task is accepted, so its fix belongs to that task.
- **`/deliver` names Opus.** The setting covers only the turn that typed the command, so the orchestrator also checks its model on every resume.

## Auto-fix after the run

Added on 16 December 2026 at Paul's request. Auto-fix is on by default once a run is `done`, and covers the time until the merge. It isn't on earlier, because the run already sends CI failures to the Sonnet `ci-fixer`, and a second trigger would start a second fixer for the same failure. The same `ci-fixer` handles later CI failures, with at most two fixes before asking. Merge conflicts and review comments go to Paul first. Auto-fix belongs to the Claude desktop app, so a terminal session reports that it's off. Fixes made after `done` haven't been seen by the ten reviewers, and the orchestrator says so.

## Planning a phase

Added on 16 December 2026 at Paul's request. `/phase` covers the work before `/deliver`. It fixes the start (what to read) and the end (an approved spec, and a plan that `/deliver` accepts). How doubts get tested is up to Paul. It calls the existing `grilling` and `writing-plans` skills instead of copying them, so it keeps their updates. It uses `grilling` as the only interviewer, because it asks related questions together. `node factory/src/cli.ts plan <plan>` checks a plan's format before it's committed.

## Left to the builder

Agent and skill wording, the review report's format, the number of script files, and time limits.
