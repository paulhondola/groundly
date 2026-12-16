# Groundly Factory 1 — Local execution and recovery Implementation Plan

> Historical reference. The [T3 delivery workflow](../specs/2026-12-15-delivery-workflow-design.md) supersedes this delivery plan. Do not execute the old factory tasks.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resume an approved task in a fresh harness without repeating verified work or losing edits.

**Architecture:** A local Python command records decisions in SQLite and reads Git before it proposes the next action. The active harness performs work inline. This slice cannot publish, merge or authorize protected actions.

**Tech Stack:** Python >=3.11,<3.15, uv, stdlib, SQLite, Git, pytest.

**Spec:** [Approved Groundly software factory design](../specs/2026-12-15-groundly-software-factory-design.md). Read it and the plan together.

## Global Constraints

- Paul selected sequential inline `superpowers:executing-plans`. One active harness, PR, task and reviewer. No per-task review. Obtain Opus plan critique and explicit approval before implementation. This plan grants no execution or publication authority.
- PR 1 of 4. Start a dedicated phase branch from main. If these approved documents are still on v2-phase-5, carry only the design and plan files over, without merging unrelated changes. Keep Phase 5 work separate. Next up is [Harness handoffs and draft delivery](2026-12-15-groundly-factory-2-delivery.md).
- Follow AGENTS.md, the three binding rules and the skill table in the spec. Use CodeGraph first when indexed. Keep all tooling outside runtime packages. Type public functions, Ruff width 100. No new runtime dependencies.
- Use temporary SQLite files, synthetic Git repos, isolated home directories and stub remote calls. No live writes, course data, raw prompts or credentials. Never stage unrelated changes. Record progress locally without changing approved plan bytes.

## Review Focus

- `test_missing_scope` — unknown task, duplicate ID or dependency cycle raises ValueError.
- `test_results_only` — appending a measured result preserves scope digest while changing a threshold or plan invalidates it.
- `test_stale_owner` — a second connection from a worktree cannot acquire a live lease or write with an old token after takeover.
- `test_approval_boundary` — approval for A and B admits only their tasks, a task-only run stops after its task and unapproved C stays paused.
- `test_interrupted_edit` — a new owner sees task 2 pending, task 1 verified, dirty bytes unchanged and no check credit from the previous head.

---

## File map

- `tooling/factory/scope.py`, `tooling/factory/__init__.py`, `docs/factory/local.md`, `tests/integration/test_factory_scope.py` — bind work to reviewed inputs.
- `tooling/factory/store.py`, `tests/integration/test_factory_store.py` — persist ownership and events.
- `tooling/factory/workflow.py`, `tooling/factory/store.py`, `tests/integration/test_factory_workflow.py` — decide the next authorized action.
- `tooling/factory/checkpoint.py`, `tests/integration/test_factory_checkpoint.py` — capture checks and recover interrupted work.
- `tooling/factory/__main__.py`, `docs/factory/local.md`, `tests/integration/test_factory_main.py` — expose the local session loop.

Create new modules and tests at the listed paths. Extend existing shared files in place. Use the same state keys across tasks. Keep the CLI importable as `python -m tooling.factory` from the repository root.

## State contract

Use JSON objects with string IDs. Manifest keys are `run`, `phase` and `prs`. PR entries contain `id, requires, spec, plan, criteria, tasks`. Tasks contain `id, checks, gate` with a nullable gate. Paths are relative to the repository. Store state keys `run, phase, pr, task, stage, status, revision, owner, scope, approvals, evidence, attempts, until, next`. Events carry `id, kind, at, actor, payload`. The store applies the pure reducer inside its transaction once task 3 lands. Task 2 initially persists ownership events only.  Treat events as immutable. Hash canonical UTF-8 JSON with sorted keys and compact separators. Only allow one trailing results section marked by paired HTML comments `factory-results-start` and `factory-results-end`. Reject malformed markers.

### Task 1 — Bind work to reviewed inputs

**Files:** `tooling/factory/scope.py`, `tooling/factory/__init__.py`, `docs/factory/local.md`, `tests/integration/test_factory_scope.py`

**Interfaces:** Consumes the approved manifest format. Produces `load_scope(path: Path, root: Path) -> dict`.

- [ ] Write `test_missing_scope` in `tests/integration/test_factory_scope.py`. Assert unknown task, duplicate ID or dependency cycle raises ValueError.
- [ ] Add `test_results_only`. Assert appending a measured result preserves scope digest while changing a threshold or plan invalidates it.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_scope.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `load_scope` in `tooling/factory/scope.py`. Load a local JSON manifest with run, phase, ordered PR IDs, prerequisite IDs, per-PR spec and plan paths, criterion IDs, ordered task IDs, check IDs and optional decision gates. Reject missing, duplicate, cyclic, out-of-order or escaping references. Use SHA-256 over canonical JSON and Git artifact content, excluding only explicitly delimited append-only measured results in the spec. Never exclude changes to criteria or plans. Store plan progress outside the plan. Include one synthetic manifest in the guide.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_scope.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/scope.py tooling/factory/__init__.py docs/factory/local.md tests/integration/test_factory_scope.py
git commit --only -m "feat(factory): bind work to reviewed inputs" -- tooling/factory/scope.py tooling/factory/__init__.py docs/factory/local.md tests/integration/test_factory_scope.py
```

### Task 2 — Persist ownership and events

**Files:** `tooling/factory/store.py`, `tests/integration/test_factory_store.py`

**Interfaces:** Consumes `load_scope(path: Path, root: Path) -> dict`. Produces `apply(db: Path, run: str, owner: str, revision: int, event: dict) -> int`.

- [ ] Write `test_stale_owner` in `tests/integration/test_factory_store.py`. Assert a second connection from a worktree cannot acquire a live lease or write with an old token after takeover.
- [ ] Add `test_crash_atomicity`. Assert an exception between insert and snapshot update rolls both back and repeating one event ID cannot advance twice.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_store.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `apply` in `tooling/factory/store.py`. Use sqlite3 BEGIN IMMEDIATE with a unique event ID and compare-and-swap revision. Persist immutable events and latest JSON snapshot per run in one transaction. Use one lease per canonical repository across worktrees. Normalize GitHub SSH and HTTPS remotes without credentials, fall back to resolved common Git directory for offline worktrees. Keep checkout identity separate. Default to ~/.local/state/groundly-factory/state.sqlite3 with private directory and file permissions. Require explicit reconciliation and evidence the former worker is inactive before lease replacement. Rotate owner token on handoff. Record stage, status, scope hashes, actor, observed model, time, duration and outcome from day one.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_store.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/store.py tests/integration/test_factory_store.py
git commit --only -m "feat(factory): persist ownership and events" -- tooling/factory/store.py tests/integration/test_factory_store.py
```

### Task 3 — Decide the next authorized action

**Files:** `tooling/factory/workflow.py`, `tooling/factory/store.py`, `tests/integration/test_factory_workflow.py`

**Interfaces:** Consumes `load_scope(path: Path, root: Path) -> dict`. Produces `advance(state: dict, event: dict) -> dict`.

- [ ] Write `test_approval_boundary` in `tests/integration/test_factory_workflow.py`. Assert approval for A and B admits only their tasks, a task-only run stops after its task and unapproved C stays paused.
- [ ] Add `test_dependency_drift`. Assert a changed prerequisite blocks its dependent and leaves unrelated approvals intact, even after restart.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_workflow.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `advance` in `tooling/factory/workflow.py`. Implement a pure reducer called by store.apply before persistence. Progress through discovery, spec, plan, approval, implementation and acceptance. Require explicit chat decisions with source, current hashes, scope and timestamp. Record approvals for multiple PRs independently. Compare only declared prerequisite decisions and policy fingerprints on refresh. Pause on conflicting scope. Allow a narrower task entry only within an approved PR. Implement ready, running, paused, blocked, failed and complete separately from stage. Stop after the chosen stage. Until delivery support exists, end at local acceptance with delivery pending.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_workflow.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/workflow.py tooling/factory/store.py tests/integration/test_factory_workflow.py
git commit --only -m "feat(factory): decide the next authorized action" -- tooling/factory/workflow.py tooling/factory/store.py tests/integration/test_factory_workflow.py
```

### Task 4 — Capture checks and recover interrupted work

**Files:** `tooling/factory/checkpoint.py`, `tests/integration/test_factory_checkpoint.py`

**Interfaces:** Consumes `advance(state: dict, event: dict) -> dict`. Produces `reconcile(root: Path, state: dict) -> dict`.

- [ ] Write `test_interrupted_edit` in `tests/integration/test_factory_checkpoint.py`. Assert a new owner sees task 2 pending, task 1 verified, dirty bytes unchanged and no check credit from the previous head.
- [ ] Add `test_blocked_candidate`. Assert a failing benchmark leaves the control selected and prevents the dependent task even with green unit tests.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_checkpoint.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `reconcile` in `tooling/factory/checkpoint.py`. Capture checkout, branch, HEAD, task baseline, staged, unstaged and untracked path fingerprints locally. Compare with the last verified state. Keep unrelated changes untouched. A dirty task or unexpected commit requires inspection and fresh checks. Accept a task only with its scoped commit and passing evidence for that revision. Run trusted named commands as argument lists without shell expansion. Bind criterion, check, SHA, exit status and sanitized metrics. Reject missing benchmark inputs or failed thresholds before a candidate switch. Record an explicit stop on ambiguous ownership. Never run commands supplied by the manifest.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_checkpoint.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/checkpoint.py tests/integration/test_factory_checkpoint.py
git commit --only -m "feat(factory): capture checks and recover interrupted work" -- tooling/factory/checkpoint.py tests/integration/test_factory_checkpoint.py
```

### Task 5 — Expose the local session loop

**Files:** `tooling/factory/__main__.py`, `docs/factory/local.md`, `tests/integration/test_factory_main.py`

**Interfaces:** Consumes `apply(db: Path, run: str, owner: str, revision: int, event: dict) -> int and reconcile(root: Path, state: dict) -> dict`. Produces `main(argv: list[str]) -> int`.

- [ ] Write `test_fresh_process` in `tests/integration/test_factory_main.py`. Assert start, approve, run, check, handoff and resume in a second process recover the exact next task and stop after acceptance.
- [ ] Add `test_lost_database`. Assert deleting the test database never reconstructs an approval from a commit or plan text.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_main.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `main` in `tooling/factory/__main__.py`. Use argparse. Add start MANIFEST, status, approve PR, run, check ID, pause, handoff and resume with --run ID, --until STAGE and --json. Read-only status never takes ownership. Require explicit scope digest and chat reference for approval. Report stage, progress, revision, owner, mode, budgets, blocker and next action. Exit 0 for successful reads or advances, 2 for invalid input, 3 for a blocked transition. Demonstrate two CLI processes with a temporary HOME and a synthetic Git repo. A missing database allows observation only. No command launches another model. `run` returns one authorized action to the harness. `check ID` executes a trusted check against the current commit. Repeating `run` advances only on complete evidence. Bind each check ID to its task and criteria in the manifest. Use an allowlist of repository checks from AGENTS.md. Treat unknown gates as blocked until a trusted implementation exists.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_main.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/__main__.py docs/factory/local.md tests/integration/test_factory_main.py
git commit --only -m "feat(factory): expose the local session loop" -- tooling/factory/__main__.py docs/factory/local.md tests/integration/test_factory_main.py
```

## Local rehearsal

With a disposable Git fixture and a synthetic approved manifest, run `uv run --locked python -m tooling.factory start demo.json`, then `status --json`. Assert delivery is disabled. Record conversational approval with `approve A --digest HASH --source REF` using the displayed scope hash and decision reference. Run through one committed task, check its evidence and call `handoff`. In a clean process call `resume --run demo` and compare the next task and hashes. Verify an old session cannot advance. Never use a real approval in this fixture.

## PR acceptance

- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_*.py tests/architecture/test_review_suite.py -q`. All tests must pass.
- [ ] Run `uv run --locked --all-packages ruff check tooling/factory tests/integration/test_factory_*.py` and `uv run --locked --all-packages pyrefly check -c pyproject.toml tooling/factory`. Expect zero diagnostics. The root type-check include list omits tooling.
- [ ] Run the repository checks in AGENTS.md and record each result against the final commit. Report unavailable checks as gaps.
- [ ] Map the two assertions per task to the spec acceptance criteria 1–3. Record the revision and sanitized evidence separately from plan text. Apply the review policy on the trusted base exactly once at PR completion, then handle any findings under that policy.
