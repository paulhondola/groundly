# Work that can wait

**Status:** approved by Paul on 23 December 2026, including the additions marked as mine. Development tooling only. Nothing here ships with Groundly.

A phase builds what its main job needs. The rest goes into one GitHub issue per phase, for when Paul has spare time.

## Why

Paul wants the remaining phases to land faster, before the thesis experiments start on 1 March 2027. Specs have grown from 14 acceptance criteria in 6b to 28 in 9a and 45 in 8a. Each one is built, tested and reviewed, and any that is unmet blocks the PR, however small.

**It has failed if** something that had to work is missing on `main` without Paul knowing, or if the issues are never cleared.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A. Decide only when planning | Instruction changes only. Small problems found in review still block |
| **B. Decide when planning and in review (Paul's pick)** | Saves the most. Needs a small script change |
| C. Decide only in review | Saves the least, because everything is still built first. In 7, 9a and 8a almost every extra round also had a blocker worth fixing |

## The line

Paul's decision: work can wait unless it breaks one of these.

| Never waits | Meaning |
| --- | --- |
| `main path` | What the phase is for, in normal use |
| `study data` | It can delete, corrupt or mix up what the student has |
| `citations` | It can show text that isn't what the source says, or accept evidence a gate should refuse |
| `privacy` | Private data can leave, or reach a log, trace or export |
| `security` | A control doesn't hold, or nothing proves that it does |

Three additions of mine:

- **A silent failure doesn't wait.** A case that reports success although nothing happened, or hangs Groundly, counts as `main path`. What waits has to fail with a plain error or be cosmetic.
- **Architecture and grounding rules don't wait.** A violation of `.claude/rules/architecture.md` or `grounding-and-privacy.md` counts as `main path`. `conventions.md` can wait.
- **When in doubt, it doesn't wait.**

## When planning

`/phase` writes the spec's acceptance list in two parts, **Must** and **Later**. Each Later item says in a few words what happens until it is built. Paul approves the split with the spec.

- The plan has no task for a Later item. The `plan-checker` reports a task that builds one, and doesn't report a missing one.
- Reviewers don't report a Later item as missing. They do report one that turns out to break the line.
- A v1 capability can be a Later item only if its parity row moves to Phase 10, so the parity check still sees it.

Specs that are already approved, 8d, 5b1 and 5b2, get their split when their plans are written or rechecked. Paul approves it.

## During a delivery

**Review.** Each blocker says what it breaks: one or more of the five, or `none`. A criterion that fails in normal use always breaks the main path. One that fails only in a rare case is judged by what that case does.

- **`none`:** the orchestrator adds it to the phase's issue and records it as deferred. It isn't fixed or reviewed again, and the PR can still merge itself.
- **If two reviewers describe the same problem and one names a break,** it blocks.
- **Anything else** goes on as today, including Paul's waivers, which still leave the merge to them.

**Gaps found while building.** An agent's `Differs from the spec:` line also says what it breaks. With `none`, the orchestrator defers it and saves the decision, without asking Paul. The script refuses to defer any other. The requirements reviewer still gets every note and can disagree. Any other gap goes to Paul before the review, as today.

**Late rounds.** What breaks nothing is deferred without a question. The rest stays as agreed: study data and citations are fixed, and other blockers go to Paul once.

**Paul sees it.** The update after a review round and the final report list everything deferred since the last one. Paul can answer that an item can't wait, and it becomes a blocker again. After the merge it is an ordinary fix.

## The issue

- One per phase, titled `Phase <id>: later`, with the label `later`. The orchestrator opens it with the PR if the spec has Later items, otherwise with the first deferred problem. `/deliver` authorizes this.
- A checklist. Each item says what is missing, what happens today, the place in the code, and whether anyone reproduced it.
- Reviewers' advice doesn't go in. The retrospective sorts it, as today.
- The orchestrator never puts a security or privacy hole there, because those don't wait. The repository is public.
- Issues 77 and 78 get the label too. 78 is a security limit that Paul accepted for 8a. Only a waiver from Paul can put one there.

**Clearing it.** In spare time, Paul picks items and has them fixed in an ordinary small PR. `/phase` shows open items in the code a phase touches, and Paul chooses whether to include any. Phase 10 can't finish until every item in a `later` issue is fixed or dropped by Paul.

## What changes

| Where | Change |
| --- | --- |
| `factory/src` | A finding can have `breaks` and `deferred`, the issue's URL. A blocker without `breaks` is refused. `deferred` is refused unless `breaks` is only `none`. A deferred blocker isn't open, stays in later reviews like a waiver, and doesn't hold the landing. `ready` lists the deferred ones |
| `.claude/skills/phase`, `deliver`, `review` (with its protocol), `retro` | The rules above. `/retro` checks whether anything deferred should have blocked |
| `requirements-reviewer`, `plan-checker`, `implementer`, `review-fixer` | Must and Later, and what a gap breaks |
| `AGENTS.md`, `factory/README.md` | The line, and that a deferred blocker doesn't hold a PR |
| Architecture spec, Phase 10 | The `later` issues are cleared |

It ships in one ordinary PR together with `/wave`, which edits the same skills, and is built first. Paul decided that, to wait for CI once. Leads in a wave then follow the same rules, and their `done` also lists what was deferred.

## Acceptance

1. Factory tests: a blocker without `breaks` is refused. A deferred one needs an issue URL and `none`. It asks for no fix, survives the next review, and the script still merges the PR. A waived one still holds it. The same problem reported again with a break is open again. An old run record still loads.
2. Architecture tests: the five words are the same in the script, the review protocol and the deliver skill.
3. On 9a's 15 blockers, given to a fresh reviewer without this document's opinion, every one that touched study data, citations or security is kept as a blocker. Paul sees the sorted list before the PR merges.
4. `pnpm check`, `pnpm test` and the architecture tests pass.
