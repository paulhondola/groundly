# Groundly Factory 2 — Harness handoffs and draft delivery Implementation Plan

> Historical reference. The [T3 delivery workflow](../specs/2026-12-15-delivery-workflow-design.md) supersedes this delivery plan. Do not execute the old factory tasks.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Guide the selected harness from collaborative planning to a single reconciled draft PR.

**Architecture:** Extend the local session loop with skill selection, budgets and an operation journal. Separate authorized GitHub delivery from review and merge.

**Tech Stack:** Python >=3.11,<3.15, uv, stdlib, SQLite, Git, pytest, gh.

**Spec:** [Approved Groundly software factory design](../specs/2026-12-15-groundly-software-factory-design.md). Read it and the plan together.

## Global Constraints

- Paul selected sequential inline `superpowers:executing-plans`. One active harness, PR, task and reviewer. No per-task review. Obtain Opus plan critique and explicit approval before implementation. This plan grants no execution or publication authority.
- PR 2 of 4. Requires merged [PR 1 plan deliverables](2026-12-15-groundly-factory-1-local.md). Next up is [Review routing and remediation](2026-12-15-groundly-factory-3-review.md).
- Follow AGENTS.md, the three binding rules and the skill table in the spec. Use CodeGraph first when indexed. Keep all tooling outside runtime packages. Type public functions, Ruff width 100. No new runtime dependencies.
- Use temporary SQLite files, synthetic Git repos, isolated home directories and stub remote calls. No live writes, course data, raw prompts or credentials. Never stage unrelated changes. Record progress locally without changing approved plan bytes.

## Review Focus

- `test_backend_web` — backend omits Impeccable, web selects shape and rendered checks, neither selects task-to-pr or duplicate test loops.
- `test_missing_mode` — a missing plugin records an equivalent procedure or blocks, unconfirmed Advisor waits and never changes providers.
- `test_overlap` — one combined failure consumes one CI and one review round and replay consumes neither twice.
- `test_lost_reply` — a draft created before a crash is adopted by ID with zero additional creates.
- `test_private_fields` — synthetic credentials, course text, local paths, handoffs and usage never appear in any published arguments or body.

---

## File map

- `tooling/factory/sessions.py`, `.agents/skills/factory/SKILL.md`, `.claude/skills/factory/SKILL.md`, `docs/factory/session.md`, `tests/integration/test_factory_sessions.py` — select existing skills and model modes.
- `tooling/factory/recovery.py`, `tooling/factory/__main__.py`, `tooling/factory/workflow.py`, `docs/factory/session.md`, `tests/integration/test_factory_recovery.py` — bound retries and hand off safely.
- `tooling/factory/delivery.py`, `tests/integration/test_factory_delivery.py` — reconcile external operations.
- `tooling/factory/github.py`, `tooling/factory/__main__.py`, `tooling/factory/workflow.py`, `docs/factory/session.md`, `tests/integration/test_factory_github.py` — publish authorized milestones and drafts.

Create new modules and tests at the listed paths. Extend existing shared files in place. Use the same state keys across tasks. Reuse the [local state contract](2026-12-15-groundly-factory-1-local.md#state-contract) and extend events additively.

### Task 1 — Select existing skills and model modes

**Files:** `tooling/factory/sessions.py`, `.agents/skills/factory/SKILL.md`, `.claude/skills/factory/SKILL.md`, `docs/factory/session.md`, `tests/integration/test_factory_sessions.py`

**Interfaces:** Consumes `advance(state: dict, event: dict) -> dict`. Produces `session(stage: str, surfaces: set[str], available: dict, preferences: dict) -> dict`.

- [ ] Write `test_backend_web` in `tests/integration/test_factory_sessions.py`. Assert backend omits Impeccable, web selects shape and rendered checks, neither selects task-to-pr or duplicate test loops.
- [ ] Add `test_missing_mode`. Assert a missing plugin records an equivalent procedure or blocks, unconfirmed Advisor waits and never changes providers.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_sessions.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `session` in `tooling/factory/sessions.py`. Read local preferences outside Git and host-reported inventory. Implement the spec's skill table with one primary workflow, relevant criteria, versions or hashes and explicit fallback reasons. Default to Astra for planning and review, Opus critique, Sonnet with Opus Advisor, Neon with Hydrogen or the chosen Codex model for implementation. Separate requested from confirmed settings. Pause for manual selection or explicit override. No model launches. Add thin equivalent host entries pointing to one shared guide and a Python fallback for Antigravity. Use the existing domain guide and v2 rules. Never invoke legacy implementation or release skills.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_sessions.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/sessions.py .agents/skills/factory/SKILL.md .claude/skills/factory/SKILL.md docs/factory/session.md tests/integration/test_factory_sessions.py
git commit --only -m "feat(factory): select existing skills and model modes" -- tooling/factory/sessions.py .agents/skills/factory/SKILL.md .claude/skills/factory/SKILL.md docs/factory/session.md tests/integration/test_factory_sessions.py
```

### Task 2 — Bound retries and hand off safely

**Files:** `tooling/factory/recovery.py`, `tooling/factory/__main__.py`, `tooling/factory/workflow.py`, `docs/factory/session.md`, `tests/integration/test_factory_recovery.py`

**Interfaces:** Consumes `session(stage: str, surfaces: set[str], available: dict, preferences: dict) -> dict`. Produces `recover(state: dict, failure: dict) -> dict`.

- [ ] Write `test_overlap` in `tests/integration/test_factory_recovery.py`. Assert one combined failure consumes one CI and one review round and replay consumes neither twice.
- [ ] Add `test_handoff_budget`. Assert interruption preserves counters, changed harness cannot reset them and identical unproductive failures pause early.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_recovery.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `recover` in `tooling/factory/recovery.py`. Wire start, grill, spike, design, plan, approve, run, pause, handoff and resume into the shared guide and CLI. Require spike permission, approved design before planning and a recorded critique before plan approval. Include objective, revisions, incomplete work, evidence IDs, remaining budgets and boundary in handoffs. Count 3 task attempts including 1 debugging session, 2 review and 2 CI rounds per PR and 1 second opinion per issue. Count overlapping failures once per applicable budget by event ID. Interruptions cost no attempt. Stop after a repeated identical failure without progress. Report evidence, options, recommendation and saved state. Record explicit budget extensions.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_recovery.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/recovery.py tooling/factory/__main__.py tooling/factory/workflow.py docs/factory/session.md tests/integration/test_factory_recovery.py
git commit --only -m "feat(factory): bound retries and hand off safely" -- tooling/factory/recovery.py tooling/factory/__main__.py tooling/factory/workflow.py docs/factory/session.md tests/integration/test_factory_recovery.py
```

### Task 3 — Reconcile external operations

**Files:** `tooling/factory/delivery.py`, `tests/integration/test_factory_delivery.py`

**Interfaces:** Consumes `apply(db: Path, run: str, owner: str, revision: int, event: dict) -> int`. Produces `deliver(intent: dict, observe: Callable, execute: Callable) -> dict`.

- [ ] Write `test_lost_reply` in `tests/integration/test_factory_delivery.py`. Assert a draft created before a crash is adopted by ID with zero additional creates.
- [ ] Add `test_ambiguous_remote`. Assert two matches, delayed visibility or offline lookup leave the operation pending without another write.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_delivery.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `deliver` in `tooling/factory/delivery.py`. Journal intent before calling Git or gh and verify resulting IDs afterward. Key by repo, run, action, scope and expected SHA where relevant. Include an opaque marker in issue and PR bodies. Check existing references, target, branch and head before retrying. Adopt exactly one verified match. On an uncertain write with no visible result, wait for reconciliation rather than recreating it. Treat offline reads and ambiguous matches as pending. Stub both callables in tests.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_delivery.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/delivery.py tests/integration/test_factory_delivery.py
git commit --only -m "feat(factory): reconcile external operations" -- tooling/factory/delivery.py tests/integration/test_factory_delivery.py
```

### Task 4 — Publish authorized milestones and drafts

**Files:** `tooling/factory/github.py`, `tooling/factory/__main__.py`, `tooling/factory/workflow.py`, `docs/factory/session.md`, `tests/integration/test_factory_github.py`

**Interfaces:** Consumes `deliver(intent: dict, observe: Callable, execute: Callable) -> dict`. Produces `publish(state: dict, root: Path) -> dict`.

- [ ] Write `test_private_fields` in `tests/integration/test_factory_github.py`. Assert synthetic credentials, course text, local paths, handoffs and usage never appear in any published arguments or body.
- [ ] Add `test_draft_boundary`. Assert missing authority or criterion prevents push, success links one draft, resume after a manual merge never fabricates checks.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_github.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `publish` in `tooling/factory/github.py`. Add a separately authorized delivery scope to CLI run. Use git push without force and gh for phase issue, linked deliverable issues, major milestone summaries and draft PR to main. Allow issue tracking at approved milestones. Require complete acceptance, a phase branch and exact verified HEAD before publishing the branch and draft. Use Matt Pocock PR guidance with an allowlist of public fields. Reconcile manually closed or merged work on resume. Stop after draft creation until review support lands. Use fake Git and gh executables in PATH for integration tests.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_github.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/github.py tooling/factory/__main__.py tooling/factory/workflow.py docs/factory/session.md tests/integration/test_factory_github.py
git commit --only -m "feat(factory): publish authorized milestones and drafts" -- tooling/factory/github.py tooling/factory/__main__.py tooling/factory/workflow.py docs/factory/session.md tests/integration/test_factory_github.py
```

## PR acceptance

- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_*.py tests/architecture/test_review_suite.py -q`. All tests must pass.
- [ ] Run `uv run --locked --all-packages ruff check tooling/factory tests/integration/test_factory_*.py` and `uv run --locked --all-packages pyrefly check -c pyproject.toml tooling/factory`. Expect zero diagnostics. The root type-check include list omits tooling.
- [ ] Run the repository checks in AGENTS.md and record each result against the final commit. Report unavailable checks as gaps.
- [ ] Map the two assertions per task to the spec acceptance criteria 2, 3 and 7. Record the revision and sanitized evidence separately from plan text. Apply the review policy on the trusted base exactly once at PR completion, then handle any findings under that policy.
