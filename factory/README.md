# Plan and deliver a phase

| Command | From | To |
| --- | --- | --- |
| `/phase <card, component or idea>` | Something you want to build | An approved spec and a committed plan. For a component with several cards, its spec on `main` |
| `/deliver <plan>` | That plan | A merged PR, or one held for you to merge |
| `/wave <plan> [<plan> ...]` | Several such plans | The same for each, from one session |
| `/retro <plan>` | The merged run | What worked, what didn't, and the changes to approve |

## The pipeline

```mermaid
flowchart TB
    idea(["A card, a component or an idea"]):::you --> P

    subgraph P["/phase"]
        explore["Explore, then grill you<br/>on what is still open"]:::session
        explore --> spec["Test doubts, write the spec"]:::session
        spec --> approve{"You approve<br/>the spec?"}:::you
        approve -- "changes" --> spec
        approve -- "yes" --> plan["Write the plan,<br/>script checks its format"]:::session
        plan --> checker["Two plan-checkers<br/>compare plan and spec"]:::opus
        checker -- "problems" --> plan
    end

    checker -- "clean" --> start(["You type /deliver"]):::you
    start --> D

    subgraph D["/deliver"]
        task["implementer<br/>a new one for each task"]:::sonnet
        task --> gate{"Script: is the<br/>task finished?"}:::script
        gate -- "refused, or next task" --> task
        gate -- "all tasks done" --> push["Push,<br/>draft PR the first time"]:::session
        push --> ci{"CI"}:::script
        ci -- "a job failed<br/>(3 rounds)" --> cifix["ci-fixer<br/>finds the cause, fixes it"]:::sonnet
        cifix -- "checked by script" --> push
        ci -- "short jobs passed" --> review["10 reviewers<br/>in parallel, read-only"]:::opus
        review -- "blockers<br/>(2 rounds)" --> revfix["review-fixer<br/>confirms, then fixes"]:::sonnet
        revfix -- "checked by script" --> push
        review -- "no blockers,<br/>whole CI run passed" --> land{"Script: take main in.<br/>Clean, green, nothing waived?"}:::script
        land -- "conflict" --> resolver["merge-resolver,<br/>then 3 reviewers"]:::sonnet
    end

    land -- "yes" --> merged(["Merged by the script"]):::script
    land -- "no" --> merge(["Held: you merge"]):::you
    resolver --> merge
    merged --> R
    merge --> R

    subgraph R["/retro"]
        retro["Read the history and transcripts,<br/>write the retrospective"]:::session
        retro --> agree{"You approve<br/>each change?"}:::you
    end

    agree -. "better agents, rules and checks" .-> idea

    classDef you fill:#fde68a,stroke:#b45309,color:#1c1917
    classDef session fill:#e5e7eb,stroke:#4b5563,color:#111827
    classDef opus fill:#ddd6fe,stroke:#6d28d9,color:#1e1b4b
    classDef sonnet fill:#bfdbfe,stroke:#1d4ed8,color:#172554
    classDef script fill:#bbf7d0,stroke:#15803d,color:#052e16
```

| Color | Who does it |
| --- | --- |
| Yellow | You |
| Gray | The Claude Code session you typed the command in |
| Purple | Agents on Opus, which only read |
| Blue | Agents on Sonnet, which write code |
| Green | The delivery script or GitHub, with no model involved |

A failure the change didn't cause is rerun once before anyone fixes anything. When a fixer runs out of rounds, or a decision is yours, `/deliver` stops and asks you.

## Plan

`/phase` reads the architecture and the previous phase, then grills you on what's still open. You choose how to test doubts, and you approve the spec, including which criteria the phase must meet and which can come later. It writes the plan in the format `/deliver` needs and checks it, and two separate `plan-checker` agents compare it with the whole spec. The plan sets how many real runs of Claude agents may use, and typing `/deliver` or `/wave` approves them. A check is left to you only if it needs your judgment, your access, or has consequences such as a cost. The plan also names the functions another open phase changes, and which phase lands second. A plan or spec edited after its last check can't be handed over.

Unbuilt v2 work is on the [board](../docs/agents/issue-tracker.md#the-board): a component holds one or more cards, and each card is one PR. When a component has several cards, `/phase <component>` writes one spec for all of them, and each item names the card that builds it. That spec gets a PR of its own with only files under `docs/superpowers/specs/` and `docs/v2/`. It gets no ten-agent review, and your yes to the spec also merges it. After that, `/phase <card>` writes the card's plan from it. Nothing is built, and only a component's spec is pushed.

## Deliver

`/deliver <plan>` takes one approved plan to a merged PR. Your Claude Code session acts as the orchestrator. It starts a new implementer for each task, opens a draft PR, runs the ten reviewers, has failures fixed, and lands the PR. The review starts once the short CI jobs have passed, without waiting for `workspace`, `browser`, `macos` and `macos-models`. A failed job is looked at while the others still run. The merge needs every job green. After a fix, a smaller round follows: the reviewers with open blockers and those whose area the fix touches read the fix, while requirements and security read the whole PR again. A problem that breaks neither the phase's main path, study data, citations, privacy nor security goes into the run's `later` issue, and the reports list it. Agents run the live checks themselves, in their own browser and their own Groundly, and record what they saw in the commit. The checks left to you come in one question, once the PR is open. You can answer later: the PR waits for you before it is marked ready. You're asked only when a decision is yours. The [design](../docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md) explains why it works this way.

### Start

Run `/phase <id>`. A card's key is its ID, as in `/phase search-fusion`. The factory creates or reopens its Git worktree. By default a new checkout is `.claude/worktrees/<id>` inside the main checkout, which `.gitignore` excludes, on branch `<kind>/<id>`, such as `feat/search-fusion`. The kind is one of `feat`, `fix`, `bug`, `docs`, `design`, `web`, `ci`, `test` or `chore`, and the script refuses new work without one. Set `GROUNDLY_WORKSPACE_HOME` to an absolute directory to use a different parent. Work on an existing phase in its original checkout. A branch named `v2-phase-<id>`, as before 27 December 2026, still works and keeps its name. If you rename a branch to `<kind>/<id>` before delivery starts, run `/phase <id>` again so the factory records the new name. For a fresh delivery session, open the exact workspace path from the planning handoff.

Launch Claude Code from that directory and type `/deliver docs/superpowers/plans/<plan>.md`. This approves the committed plan. The planning handoff records which plan belongs to that workspace. The factory can plan or deliver another phase concurrently in its own worktree. The Git worktree isolates checkout files and run state. Git remotes, the upstream base and any Groundly services you start are shared.

The branch must contain the current `origin/main` and have no uncommitted changes. The plan needs numbered `### Task N` headings, each with its own checkboxes. It can't change the files that control a run: `.claude` (except `.claude/rules`), `.mcp.json` and `factory`.

Changes to `AGENTS.md`, `CLAUDE.md`, `.claude/rules` or `.github` need a line in the plan's header that lists each file. Mentioning them elsewhere isn't enough:

```markdown
**Rule files changed:** `AGENTS.md`, `.github/workflows/ci.yml`
```

A delivery refuses to start from a session that was started in another worktree, because Claude Code refuses that session's file writes later.

Keep the session open, and don't edit the checkout during a run.

### From a project thread

A thread of the Claude project can plan and deliver a phase. Ask for it in your own words instead of typing a command. Each thread opens in a worktree with a generated name and can't write to any other, so `workspace <kind>/<id> --here` makes that worktree the phase's own. A new phase gets its branch there. The folder keeps its generated name: the app chooses it before the thread starts, and nothing in this repository can. `git worktree list` shows which branch each folder holds. An existing branch and its plan move there, and the worktree they leave keeps its files: check its ignored files, then remove it with `git worktree remove <path>`. The move is refused while someone holds the old worktree's writing claim, when it has uncommitted changes, and once a delivery has started in it.

A move that is cut off loses no commit. Take over the claim it left in the old worktree and release it. Then run `git switch <branch>` there, or, if the thread already has the branch, delete the old worktree's `groundly-delivery/phase.json` under `git rev-parse --absolute-git-dir`, and run `--here` again.

Three things differ from a run you type yourself:

- The thread asks you to approve the plan, and builds only after your yes. A plan that changed since needs a new one.
- You merge the PR. The script merges one itself only when the session's transcript shows that a person typed `/deliver` or `/wave` with that plan.
- One thread holds one phase. Keep its worktree until `/retro` has archived the run, because the history is in there.

`/wave` and `/retro` still have to be typed.

### During a run

- **Status:** invoke the delivery skill with no plan in the phase workspace. Status is read-only and available to another session.
- **Resume:** after a stopped session, reopen the same workspace and invoke delivery with the same plan. Finished tasks aren't repeated.
- **Recover a writer:** if a stopped session left a claim, confirm that its orchestrator, agents and post-ready monitor are stopped. Use the owner ID in the refusal with `node factory/src/cli.ts claim recover <owner> <activity> <new-session-label>` in the same workspace. Pass the new token when invoking the skill again and to guarded commands via `GROUNDLY_FACTORY_CLAIM`. Keep that token local. A normal handoff releases the claim with `claim release`. A finished delivery needs no recovery: `/retro` takes its claim over once the PR is merged.
- **Change the plan:** commit the approved change, then resume delivery. The script asks for acceptance when the plan has changed, or when another branch was merged.
- **Take in `main` before landing:** `deliver update` does it when CI can't run because of a conflict, or when a task needs another phase's code. A conflict goes to a `merge-resolver`, and you merge that PR.

- **Differences from the spec:** an agent that leaves a gap says so in a note containing `Differs from the spec:`. The script won't go on to the review until each one is decided, saved as `Decided <note number>: ...`. You decide, except on one that breaks nothing: that goes into the run's `later` issue. The [design](../docs/superpowers/specs/2026-12-23-factory-later-design.md) draws the line.

### Several phases at once

`/wave <plan> [<plan> ...]` delivers up to three plans at the same time. Type it in a session started in the main checkout, on a clean `main`. It approves each plan you name. The session coordinates: it starts one `phase-lead` agent per phase, brings you their questions and decides which PR lands next. Each lead follows `/deliver` in its phase's worktree.

- **Leave the main checkout alone until the wave ends.** Other work needs its own worktree.
- **Order:** a plan names the phases that must be merged first in its header, as ``**Lands after:** `<phase>` ``.
- **Status:** `/wave` without a plan shows where each phase stands. Typed again with a plan, it adds that plan.
- **Tests:** full runs happen only in CI, so the phases don't compete for your Mac.
- **After a stopped session:** type `/wave` with the same plans. Finished tasks aren't repeated. If the coordinator doesn't work out, `/deliver <plan>` in a phase's worktree continues that phase alone.

`/wave` hasn't passed its [rehearsal](workspace-verification.md#results-so-far) yet, so stay at hand until its first real push has gone through. The [design](../docs/superpowers/specs/2026-12-23-factory-wave-design.md) explains the rules.

### Landing

Once the PR is ready, the run lands it. The script takes `main` in when the PR is behind and waits for CI again. It merges the PR itself when every update was exactly Git's own merge, CI is green and no blocker was waived. A blocker moved to the `later` issue doesn't hold it. When `main` and the branch both raised the same database's `SCHEMA_VERSION`, the script treats it as a conflict even if Git doesn't, because two different upgrades would share a number. If `main` moves in the meantime it runs another lap, up to five.

A run is held for you instead when a `merge-resolver` had to settle a conflict, when a fix was needed after taking `main` in, when you waived a blocker, or when nothing shows that a person typed the command. Three reviewers (correctness, requirements, testing) read what changed since the full review, and the session shows you their findings and the diff. You merge. Several deliveries can land in any order, unless a plan's `**Lands after:**` line names a phase that isn't merged yet: then the session asks you first. One that loses a race runs one more lap.

The [landing design](../docs/superpowers/specs/2026-12-21-factory-landing-design.md) explains the rules.

### After a run

In the Claude desktop app, Auto-fix can run while a held PR waits for you. Keep the delivery workspace and its writing claim until the PR is merged and the monitor has stopped writing. Terminal sessions report when the monitor is unavailable.

After merge, run `/retro` in the same worktree. It locates the worktree-local history, writes the retrospective on a branch from current `origin/main`, and archives the run locally. The archive stores transcript locators rather than their contents. Once committed and archived, move any ignored local files you need to keep, then remove the clean worktree explicitly from another checkout with `node factory/src/cli.ts workspace remove <id>`. The report remains on its branch. Look up archived evidence with `node factory/src/cli.ts retro resolve <plan-or-PR>`.

See the [parallel-session verification runbook](workspace-verification.md) for the disposable test procedure and its coverage.

## Change the tooling

This folder is a standalone TypeScript project, separate from Groundly's own packages. Node 26 runs the `.ts` files directly, so there is no build step and `/deliver` works without installing anything. Install the development tools only to change the code:

```sh
cd factory
pnpm install
pnpm check
pnpm test
```

| File | Responsibility |
| --- | --- |
| `src/cli.ts` | Commands and JSON output |
| `src/plan.ts` | Splits a plan into tasks and boxes |
| `src/run.ts` | The run record and history, the task and fix checks, and the next step |
| `src/github.ts` | The PR, CI, the review and readiness |
| `src/land.ts` | Taking `main` in, before landing too, holding a run and merging the PR |
| `src/schema.ts` | Finds a database version that `main` or another open phase also changed |
| `src/here.ts` | Makes a project thread's worktree the phase's own |
| `src/session.ts` | Finds the worktree a Claude Code session was started in, and whether a person typed the command |
| `src/git.ts` | Runs `git` and `gh` |

The instructions are in `.claude/skills/phase/`, `.claude/skills/deliver/` and `.claude/skills/wave/`, and the agents in `.claude/agents/`. Claude Code only loads them from there. CI runs the type check and the tests.
