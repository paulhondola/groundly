# Delivery workflow

> Superseded on 16 December 2026 by the [deliver orchestrator design](2026-12-16-deliver-orchestrator-design.md).

Approved 15 December 2026. This [implementation plan](../plans/2026-12-15-t3-delivery-workflow.md) supersedes the delivery portion of the [software factory design](2026-12-15-groundly-software-factory-design.md) and its four plans. Keep the earlier documents for historical context.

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
- Switching models automatically, parallel agents, worktrees, a metrics service and automated retrospectives. Use existing per-turn usage for the pilot.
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

Use Superpowers `executing-plans` inline with one task at a time and no per-task review. Use the approved plan as the baseline and compare it with the current plan after normalizing checkbox marks. Stop if requirements or tasks changed. Reuse Matt Pocock's TDD guidance and Ponytail's simplicity checks where applicable. Use Impeccable for web work. Keep plugin publishing, merging and extra review loops out of the workflow.

**2. Publish.** Push without force. Reuse the branch's open PR, or create a draft targeting `main` with the agent's summary. Looking for an existing PR first keeps a repeated step from opening a second one.

**3. CI.** Wait until the checks for the commit just pushed have settled. GitHub can report no checks for a short while after a push, so allow for that delay. Only `passing` continues. Still having none, or a timeout, becomes a question. On failure, the fix agent gets the PR URL and reads the failing logs itself.

**4. Review.** The agent follows `docs/agents/review/orchestrator.md` against the PR. Run all ten roles sequentially. Return the target, merge base, reviewed commit, verdict, coverage and findings marked blocker or advice. Recheck target, merge base and head before reporting and before leaving draft. Changed or unverifiable scope invalidates readiness.

| Verdict | Next |
| --- | --- |
| Ready, Ready with advice | Stage 6 |
| Block | Stage 5 |
| Incomplete | Ask Paul to retry, switch review harness or stop. Keep the PR in draft. |

**5. Fix and recheck.** The fix agent verifies each blocker against the code before changing anything, and reports any it disputes. After CI is green again, the original review thread checks that each blocker is resolved and examines the new commits. This is remediation evidence only. A changed head invalidates the previous verdict. Until the repository explicitly defines how to refresh coverage after fixes, pause in draft for a fresh authorized review. A disputed blocker goes to Paul.

**6. Ready.** If the PR conflicts with `main`, ask Paul instead of resolving it. Otherwise verify fresh CI and review evidence, take the PR out of draft and ask Paul a final question showing the PR link, verdict, remaining advice and rounds used. He can finish, or ask for the advice to be fixed. In that case return to draft before edits and apply the same CI and review rules as stage 5. He merges on GitHub.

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
| Implement | Sonnet 5.5 with Opus Advisor | Paul's preferred default. Require an isolated profile and the verification below before work starts. |
| Fix | Gemini 4 Neon, high | Existing provisional default for CI and review fixes, independently selectable. |
| Review | Astra (`gpt-6.3-astra`), high | Paul's current choice for code review |

Also selectable are Neon + Hydrogen via `gemini-pro-orchestrator-neon`, standalone Neon High, plain Claude Sonnet and Claude Opus. Use the actual provider instance ID. This installation's shared Claude instance is `claudeAgent`. The default requests Sonnet with Opus Advisor. A missing or unverified isolated profile leads to a question before coding. Never silently substitute plain Sonnet or modify the shared profile.

### Capability probes, 15 December 2026

These observations apply to T3 Code 0.1.16 on this machine. Use supported workflow results at runtime. Do not couple the workflow to private provider databases.

- **Antigravity.** The original scratch implementation's generation records identify 10 Orchestrator (Neon) and 22 Gemini 4 Hydrogen (Orchestrator) entries. The latter corresponds to `gemini-flash-worker-agy`. T3 reported 607,250 input tokens including 492,263 cached (81.1%), 114,987 uncached by subtraction, and 7,276 output on the final turn. The cancelled and preceding completed turns lacked complete usage. These figures cannot establish total run cost or quota savings. No extra Gemini call was needed to identify the pair.
- **Claude Code 2.1.339.** In a Sonnet thread, a standalone `/advisor opus` brief returned “Advisor set to Opus 5.5”. A second step with `thread: first.thread` and only `/advisor` confirmed Opus 5.5. Send commands separately from the work brief, without a structured result schema. The command persisted `advisorModel` in the user's global settings. The probe restored the original file and verified its checksum. Never issue the setter against a shared profile in routine automation. Prefer a dedicated preconfigured provider profile and a status-only check. If unavailable, ask before using plain Sonnet. Recheck after a restart or model change.
- **Real usage limit.** The first substantive Sonnet request hit the weekly Claude limit. T3 attempted it twice and paused with a generic failure. The thread contained the actual quota message. Cancelled the probe to prevent retries. No Opus consultation was demonstrated. On a stage failure inspect the thread reason through supported T3 facilities, surface a redacted cause and ask before further spending. Do not count quota failures as code remediation.
- **Microsoft TokenEconomizer.** The T3 Claude session produced a plugin session record. The Codex scratch turn returned the correct short SHA and exposed all five plugin skills, but produced no matching plugin session record. Hook execution remains unverified on Codex. Check hook trust before relying on it. Antigravity has no installed TokenEconomizer plugin here. Keep optimization optional. Do not auto-enable hooks, pruning or paid side calls. A missing plugin must never remove required review coverage.

## Permissions and limits

- Agents run in T3's **Auto** mode, not Full access. If Auto blocks routine work in a real run, changing it is Paul's decision.
- The script itself never merges. Agents are told not to, but that is an instruction, not a lock: they use Paul's GitHub login, and `main` currently has no required checks and exempts admins. Paul can close that gap in GitHub's branch settings. This work does not change them.
- One run at a time. It uses the main checkout, so no other agent may edit there during a run. The script can detect foreign changes but cannot prevent them.

## Where it lives

- `tooling/factory/deliver.ts` — the workflow, including the stage instructions and model list.
- `tooling/factory/README.md` — install, start, answer and stop, on one page.

The file is **copied** to `~/.t3/workflows/`, not linked. T3 reloads that folder live, so a link would let a branch switch or an agent's edit change the rules of the run in progress. It stays outside every shipped package.

## Not yet proven

The probes did not cover recovering from a quota failure through a model switch, pushing and opening a PR, waiting for CI, or a job lasting hours. Long tests can also end a turn early, so agent stages need T3's `quiet` allowance as well as a time limit.

## Acceptance

1. In a scratch repository, a dirty checkout, `main`, or an uncommitted plan stops the run before any agent starts.
2. A plan left half-ticked leads to a question. Switching model finishes the remaining tasks without repeating the ticked ones.
3. Quitting T3 during implementation and during the CI wait resumes the run with no duplicate commit or PR.
4. One small real Groundly change goes from approved plan to ready PR, and Paul merges it. Record his prompts, the questions asked and the usage reported by T3.
5. On that PR or a deliberate test PR, a CI failure and a review blocker are each fixed and rechecked, and an exhausted budget asks instead of looping.
6. The real Claude quota failure is recorded above. Verify the delivery workflow turns that failure into a question without replaying completed work. Use a fixture rather than exhausting a subscription.
7. Before accepting the default implementation route, demonstrate one actual advisor call in an isolated profile, verify status after resume and confirm the shared settings file is unchanged. Before preferring either Gemini mode on cost, compare the same task from the same commit, recording fresh and cached input, output, retries, acceptance and any observable quota delta. Record unknowns explicitly.

## Left to the builder

Time limits and `quiet` values, exact wording of the instructions, result schemas, step names, and how the script runs `git` and `gh`. Keep it to one workflow file. If it needs a second module or its own saved state, stop and revisit this design.

## Pilot evidence, 15 December 2026

1. Real disposable Git repositories rejected dirty, uncommitted, wrong-branch and unsafe plan inputs. The installed T3 workflow rejected main and unconfirmed billing without dispatching a model. A separate local runtime probe executed Git and serialized two concurrent submissions.
2. Fixture commits prove partially completed work cannot publish and a successor can finish without repeating a task. A real Claude-to-Claude switch remains pending.
3. Simulated interruption after push or creation recovered one draft. Replaying durable step results issued no second turn. A live T3 restart during CI remains pending.
4. The real Groundly publication and human merge pilot is pending a separately approved deliverable. No usage savings claimed.
5. The simulated queue handled a CI fix and held a new review revision in draft. Retry limits were checked with synthetic counters. A live CI and blocker rehearsal remains pending.
6. A synthetic quota event waited for a known reset, rechecked Advisor and continued without a CI charge. Whether the installed T3 CLI exposes a usable provider reset timestamp remains unverified. When missing, the workflow asks.
7. Actual consultation on an isolated profile, persistence across restart and comparative quota measurements remain pending. The default route requires explicit verification before use.
