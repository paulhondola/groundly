# Plan and deliver a phase

| Command | From | To |
| --- | --- | --- |
| `/phase <phase or idea>` | A phase you want to build | An approved spec and a committed plan |
| `/deliver <plan>` | That plan | A reviewed PR, ready for you to merge |
| `/retro <plan>` | The merged run | What worked, what didn't, and the changes to approve |

## The pipeline

```mermaid
flowchart TB
    idea(["A phase or an idea"]):::you --> P

    subgraph P["/phase"]
        explore["Explore, then grill you<br/>on what is still open"]:::session
        explore --> spec["Test doubts, write the spec"]:::session
        spec --> approve{"You approve<br/>the spec?"}:::you
        approve -- "changes" --> spec
        approve -- "yes" --> plan["Write the plan,<br/>script checks its format"]:::session
        plan --> checker["plan-checker<br/>compares plan and spec"]:::opus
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
        ci -- "failed<br/>(3 rounds)" --> cifix["ci-fixer<br/>finds the cause, fixes it"]:::sonnet
        cifix -- "checked by script" --> push
        ci -- "passed" --> review["10 reviewers<br/>one at a time, read-only"]:::opus
        review -- "blockers<br/>(2 rounds)" --> revfix["review-fixer<br/>confirms, then fixes"]:::sonnet
        revfix -- "checked by script" --> push
    end

    review -- "no blockers" --> merge(["PR is ready, you merge"]):::you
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

`/phase` reads the architecture and the previous phase, then grills you on what's still open. You choose how to test doubts, and you approve the spec. It writes the plan in the format `/deliver` needs and checks it, and a separate `plan-checker` agent compares it with the whole spec. Nothing is built or pushed.

## Deliver

`/deliver <plan>` takes one approved plan to a reviewed PR that is ready to merge. Your Claude Code session acts as the orchestrator. It starts a new implementer for each task, opens a draft PR, waits for CI, runs the ten reviewers, and has failures fixed. You're asked only when a decision is yours, and you merge. The [design](../docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md) explains why it works this way.

### Start

Switch to the plan's branch in the main checkout, then run:

```sh
claude --model opus --advisor opus --permission-mode auto
```

The session's model is only the orchestrator's. Each agent's file names its own: Sonnet for the implementer and fixers, Opus for the ten reviewers.

Type `/deliver docs/superpowers/plans/<plan>.md`. That approves the plan as committed.

The branch must contain the current `origin/main` and have no uncommitted changes. The plan needs numbered `### Task N` headings, each with its own checkboxes. It can't change the files that control a run: `.claude` (except `.claude/rules`), `.mcp.json`, `.agents`, `.codex` and `factory`.

Changes to `AGENTS.md`, `CLAUDE.md`, `.claude/rules` or `.github` need a line in the plan's header that lists each file. Mentioning them elsewhere isn't enough:

```markdown
**Rule files changed:** `AGENTS.md`, `.github/workflows/ci.yml`
```

Keep the session open, and don't edit the checkout during a run.

### During a run

- **See where it stands:** `/deliver`
- **Resume** after a crash, a closed session or a weekly limit: type `/deliver <plan>` again. Finished tasks aren't repeated.
- **Change the plan, or merge `main` into the branch:** commit it, then type `/deliver <plan>` again. You'll be asked to confirm.
- **Stop for good:** end the session and run `rm .git/groundly-delivery/run.json`. The history, commits and the PR stay.

### After a run

In the Claude desktop app, Auto-fix turns on when the PR is ready. New CI failures go to the Sonnet `ci-fixer`, while merge conflicts and review comments come to you first. Keep the session open until you merge. A terminal session doesn't have Auto-fix.

`.git/groundly-delivery/<plan>.jsonl` keeps the run's history: every command, refusal, CI result and review. The next run doesn't overwrite it. After you merge, `/retro <plan>` turns it and the session's transcripts into a page in [`retros/`](retros/).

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
| `src/git.ts` | Runs `git` and `gh` |

The instructions are in `.claude/skills/phase/` and `.claude/skills/deliver/`, and the agents in `.claude/agents/`. Claude Code only loads them from there. CI runs the type check and the tests.
