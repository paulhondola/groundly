# Deliver a plan

`/deliver <plan>` takes one approved plan to a reviewed PR that is ready to merge. Your Claude Code session acts as the orchestrator. It starts a new implementer for each task, opens a draft PR, waits for CI, runs the ten reviewers, and has failures fixed. You're asked only when a decision is yours, and you merge. The [design](../../docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md) explains why it works this way.

## Start

Switch to the plan's branch in the main checkout, then run:

```sh
claude --model opus --advisor opus --permission-mode auto
```

Type `/deliver docs/superpowers/plans/<plan>.md`. That approves the plan as committed.

The branch must contain the current `origin/main` and have no uncommitted changes. The plan needs numbered `### Task N` headings, each with its own checkboxes. It can't change the files that control a run: `.claude/agents`, `.claude/skills`, `.claude/hooks`, `.claude/settings.json`, `.agents`, `.codex`, `docs/agents/review` and `tooling/factory`. Changes to `AGENTS.md`, `CLAUDE.md` or `.claude/rules/` must be named in the plan by path.

Keep the session open, and don't edit the checkout during a run.

## During a run

- **See where it stands:** `/deliver`
- **Resume** after a crash, a closed session or a weekly limit: type `/deliver <plan>` again. Finished tasks aren't repeated.
- **Change the plan, or merge `main` into the branch:** commit it, then type `/deliver <plan>` again. You'll be asked to confirm.
- **Stop for good:** end the session and run `rm -r .git/groundly-delivery`. Commits and the PR stay.

## Change the tooling

`native/` holds the script behind each step. Run its tests with `node --test tests/integration/deliver.test.mjs`. CI doesn't run them.
