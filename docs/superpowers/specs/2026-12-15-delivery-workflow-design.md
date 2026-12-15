# Delivery workflow

Draft, 15 December 2026. Awaiting Paul's approval. Once approved, it replaces the [software factory design](2026-12-15-groundly-software-factory-design.md) and its four plans, which are deleted in the first implementation commit. Git keeps them.

## Why

Paul's development pattern repeats. Grilling, spec and plan need him. After the plan is approved he still carries the work between Antigravity, Codex and Claude Code with prompts that hold almost no decisions: "proceed with the implementation", "retry", "review PR#59", "fix the issues found", "analyze the latest PR fail and fix it".

The earlier factory design recorded and guarded those steps but never started an agent. This one runs them.

**Success:** after approving a plan, Paul starts one run and is next needed at a real question or at a PR that is ready to merge.

## Scope

**Goals**

- Run one approved plan from implementation to a PR that is ready to merge.
- Let Paul choose the model for each stage when he starts the run.
- Continue after T3 Code restarts, and stop with a clear question when an agent cannot continue.

**Non-goals**

- Grilling, specs and plans. They stay conversations in whichever app Paul prefers.
- Merging, releasing, or chaining several PRs. Each PR is its own run, because the next one starts from what Paul merged.
- Switching models automatically, parallel agents, worktrees, metrics and retrospectives.
- Choosing fewer reviewers for small PRs. That changes the review policy and is a separate change.

**It has failed if** Paul has to watch it, if it costs noticeably more usage than working by hand, or if maintaining it becomes a project.

## Approaches considered

| Approach | Trade-off |
| --- | --- |
| **One T3 Code workflow (picked by Paul)** | T3 supplies saved steps, resume, time limits, questions and live threads. It is a Labs feature and only runs while T3 is open. |
| A Python script calling `claude`, `codex` and `agy` | No T3 dependency, but resume, stall detection, questions and progress display become ours to build. This is the fallback if T3 drops or breaks workflows. |
| The earlier four-PR factory | 17 tasks, and Paul would still start every agent himself. |

Paul picked T3 after a throwaway test on 15 December with T3 0.1.16. Antigravity made two commits, T3 was quit during the second task, the run resumed without repeating the first, and Codex reviewed the result. Neither agent asked for an approval in Auto mode.

## How a run goes

```text
start: branch + plan + model per stage
  │
  0  check    branch, plan and clean checkout           script
  1  implement every task, one commit each              implement model
  2  publish  push, open or reuse a draft PR            script
  3  CI       wait; on failure fix, push, wait again    fix model, 2 rounds
  4  review   the ten-reviewer suite, once              review model
  5  fix      blockers, push, back to CI, then recheck  fix + review model, 2 rounds
  6  ready    mark the PR ready and tell Paul           Paul merges
```

CI comes before review so the expensive step sees a working change.

**0. Check.** Stop before any agent starts unless the named branch is checked out, is not `main`, the working tree is clean, and the plan is committed. Starting the run is Paul's approval of that plan.

**1. Implement.** One agent works through the whole plan in one thread. Its instructions: read `AGENTS.md`, the plan and `git log`; do only unticked tasks, in order; tick a task's boxes in the same commit as its work; honor gates inside the plan; run the repository checks before finishing; do not push, merge or change the plan's requirements. It returns `done` or `blocked`, a PR summary, and any question.

The script then checks the result itself: same branch, clean tree, new commits, and no unticked boxes. If boxes remain, it counts as unfinished. Ticked boxes plus commits are the only progress record, which is what lets a fresh agent or a different model take over.

**2. Publish.** Push without force. Reuse the branch's open PR, or create a draft targeting `main` with the agent's summary. Looking for an existing PR first keeps a repeated step from opening a second one.

**3. CI.** Wait until the checks for the commit just pushed have settled. GitHub can report no checks for a short while after a push, so allow for that delay. Only `passing` continues. Still having none, or a timeout, becomes a question. On failure, the fix agent gets the PR URL and reads the failing logs itself.

**4. Review.** The agent follows `docs/agents/review/orchestrator.md` against the PR. It returns the reviewed commit, the verdict, and findings marked blocker or advice. A verdict for any commit other than the PR's current head does not count.

| Verdict | Next |
| --- | --- |
| Ready, Ready with advice | Stage 6 |
| Block | Stage 5 |
| Incomplete | Ask Paul: review again, continue anyway, or stop |

**5. Fix and recheck.** The fix agent verifies each blocker against the code before changing anything, and reports any it disputes. After CI is green again, the original review thread checks that each blocker is resolved and reviews only the new commits. The full suite is not repeated, in line with the once-per-PR rule in `AGENTS.md`. A disputed blocker goes to Paul.

**6. Ready.** If the PR conflicts with `main`, ask Paul instead of resolving it. Otherwise take the PR out of draft and ask Paul a final question showing the PR link, verdict, remaining advice and rounds used. He can finish, or ask for the advice to be fixed, which gets one more fix, CI and recheck pass. He merges on GitHub.

## When something goes wrong

Every agent stage handles failure the same way. If an agent fails, times out, reports `blocked`, or leaves the work unfinished, the run asks Paul and shows the reason:

- **Try again** with the same model.
- **Switch** to another model from the list below. This is also the answer to a usage limit.
- **Answer** in text, passed to the next attempt.
- **Stop.** Commits and the PR stay as they are.

Running out of fix rounds asks the same question, and choosing to continue grants one more round. Questions have no time limit. Uncommitted changes left by a failed attempt are kept, and the next agent is told to inspect them first. The script never resets or stashes.

## Models

Paul names one model per stage at start. Anything he leaves out uses the default.

| Stage | Default | Reason |
| --- | --- | --- |
| Implement, fix | Gemini 4 Neon, high | In the test, Orchestrator (Neon) reported running `gemini-flash-worker-agy`, so it is unclear whether Neon led. It also read about 607,000 input tokens in one short turn. |
| Review | Astra (`gpt-6.3-astra`), high | Paul's current choice for code review |

Also selectable: the Neon orchestrator, Claude Sonnet and Claude Opus. T3 exposes no setting for Claude's advisor, so "Sonnet with Opus Advisor" is not offered.

## Permissions and limits

- Agents run in T3's **Auto** mode, not Full access. If Auto blocks routine work in a real run, changing it is Paul's decision.
- The script itself never merges. Agents are told not to, but that is an instruction, not a lock: they use Paul's GitHub login, and `main` currently has no required checks and exempts admins. Paul can close that gap in GitHub's branch settings. This work does not change them.
- One run at a time. It uses the main checkout, so no other agent may edit there during a run. The script can detect foreign changes but cannot prevent them.

## Where it lives

- `tooling/factory/deliver.ts` — the workflow, including the stage instructions and model list.
- `tooling/factory/README.md` — install, start, answer and stop, on one page.

The file is **copied** to `~/.t3/workflows/`, not linked. T3 reloads that folder live, so a link would let a branch switch or an agent's edit change the rules of the run in progress. It stays outside every shipped package.

## Not yet proven

The test did not cover a real usage limit, pushing and opening a PR, waiting for CI, or a job lasting hours. Long tests can also end a turn early, so agent stages need T3's `quiet` allowance as well as a time limit.

## Acceptance

1. In a scratch repository, a dirty checkout, `main`, or an uncommitted plan stops the run before any agent starts.
2. A plan left half-ticked leads to a question. Switching model finishes the remaining tasks without repeating the ticked ones.
3. Quitting T3 during implementation and during the CI wait resumes the run with no duplicate commit or PR.
4. One small real Groundly change goes from approved plan to ready PR, and Paul merges it. Record his prompts, the questions asked and the usage reported by T3.
5. On that PR or a deliberate test PR, a CI failure and a review blocker are each fixed and rechecked, and an exhausted budget asks instead of looping.
6. The first real usage limit is recorded here with what T3 actually did. This does not hold up the other items.

## Left to the builder

Time limits and `quiet` values, exact wording of the instructions, result schemas, step names, and how the script runs `git` and `gh`. Keep it to one workflow file. If it needs a second module or its own saved state, stop and revisit this design.
