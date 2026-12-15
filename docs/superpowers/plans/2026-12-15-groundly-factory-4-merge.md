# Groundly Factory 4 — Merge safeguards and governed learning Implementation Plan

> Historical reference. The [T3 delivery workflow](../specs/2026-12-15-delivery-workflow-design.md) supersedes this delivery plan. Do not execute the old factory tasks.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow verified ordinary PRs to advance and turn recurring failures into separately approved improvements.

**Architecture:** Evaluate merge eligibility independently of performing a merge. Require independent human action for protected decisions and build summaries from sanitized local events.

**Tech Stack:** Python >=3.11,<3.15, uv, stdlib, SQLite, Git, pytest, gh.

**Spec:** [Approved Groundly software factory design](../specs/2026-12-15-groundly-software-factory-design.md). Read it and the plan together.

## Global Constraints

- Paul selected sequential inline `superpowers:executing-plans`. One active harness, PR, task and reviewer. No per-task review. Obtain Opus plan critique and explicit approval before implementation. This plan grants no execution or publication authority.
- PR 4 of 4. Requires merged [PR 3 plan deliverables](2026-12-15-groundly-factory-3-review.md). This closes the phase and requires all ten roles and human merge approval.
- Follow AGENTS.md, the three binding rules and the skill table in the spec. Use CodeGraph first when indexed. Keep all tooling outside runtime packages. Type public functions, Ruff width 100. No new runtime dependencies.
- Use temporary SQLite files, synthetic Git repos, isolated home directories and stub remote calls. No live writes, course data, raw prompts or credentials. Never stage unrelated changes. Record progress locally without changing approved plan bytes.

## Review Focus

- `test_empty_rules` — no branch requirements still needs all ten target jobs and a missing matrix member blocks.
- `test_wrong_origin` — a same-name job from another workflow or earlier head cannot satisfy the gate.
- `test_forged_confirmation` — agent input, terminal flags, chat and locally invented receipts do not authorize a protected action.
- `test_race` — a changed head after ready or server rejection leaves the next PR blocked.
- `test_unknown_usage` — an interrupted session with missing usage does not produce a zero or an AI call for a routine summary.

---

## File map

- `tooling/factory/ci.py`, `tests/integration/test_factory_ci.py` — check trusted ci evidence.
- `tooling/factory/authority.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_authority.py` — separate protected authorization.
- `tooling/factory/merge.py`, `tooling/factory/workflow.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_merge.py` — advance verified deliverables.
- `tooling/factory/retro.py`, `tooling/factory/__main__.py`, `docs/factory/acceptance.md`, `tests/integration/test_factory_retro.py` — summarize and propose improvements.

Create new modules and tests at the listed paths. Extend existing shared files in place. Use the same state keys across tasks. Reuse the [local state contract](2026-12-15-groundly-factory-1-local.md#state-contract) and extend events additively.

### Task 1 — Check trusted CI evidence

**Files:** `tooling/factory/ci.py`, `tests/integration/test_factory_ci.py`

**Interfaces:** Consumes `verdict(scope: dict, coverage: dict, reports: list[dict]) -> dict`. Produces `check_ci(base: dict, required: set[str], runs: list[dict], head: str) -> dict`.

- [ ] Write `test_empty_rules` in `tests/integration/test_factory_ci.py`. Assert no branch requirements still needs all ten target jobs and a missing matrix member blocks.
- [ ] Add `test_wrong_origin`. Assert a same-name job from another workflow or earlier head cannot satisfy the gate.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_ci.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `check_ci` in `tooling/factory/ci.py`. Obtain required contexts and check runs via gh. Pin the trusted target workflow digest to a reviewed job list. Include py (cli), py (mcp), py (server), py (client), py (contracts), py (telemetry), py (rag), workspace, web and macos. Union with GitHub requirements. Validate workflow identity, expected revision and latest attempt. Missing, unverifiable, skipped without trusted exemption or stale results block. Changed workflow needs independent review and equivalent evidence. Never trust a list supplied by the candidate.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_ci.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/ci.py tests/integration/test_factory_ci.py
git commit --only -m "feat(factory): check trusted ci evidence" -- tooling/factory/ci.py tests/integration/test_factory_ci.py
```

### Task 2 — Separate protected authorization

**Files:** `tooling/factory/authority.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_authority.py`

**Interfaces:** Consumes `effective_policy(base: str, approved: bool) -> dict`. Produces `authorize(request: dict, receipt: dict | None) -> str`.

- [ ] Write `test_forged_confirmation` in `tests/integration/test_factory_authority.py`. Assert agent input, terminal flags, chat and locally invented receipts do not authorize a protected action.
- [ ] Add `test_receipt_replay`. Assert a valid fixture authorizes its exact action once, changed head, governance versus merge and replay fail.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_authority.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `authorize` in `tooling/factory/authority.py`. Classify the protected actions in the spec. Bind request ID, run, action, scope, target, head and policy digest. Allow chat only for listed conversational decisions. Return `allowed`, `blocked` or `external-only`. Never interpret external-only as permission to act. Show consequences and a pending CLI request. Default protected requests to external-only if no independently trusted user-presence verifier exists. Never implement self-confirmation through a CLI flag. Verify and consume single-use receipts atomically with intent where an independent verifier is available. Use a test double only in tests. With no verified provider, require Paul to act outside the factory and reconcile. Release is always excluded.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_authority.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/authority.py tooling/factory/__main__.py tests/integration/test_factory_authority.py
git commit --only -m "feat(factory): separate protected authorization" -- tooling/factory/authority.py tooling/factory/__main__.py tests/integration/test_factory_authority.py
```

### Task 3 — Advance verified deliverables

**Files:** `tooling/factory/merge.py`, `tooling/factory/workflow.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_merge.py`

**Interfaces:** Consumes `check_ci(base: dict, required: set[str], runs: list[dict], head: str) -> dict and authorize(request: dict, receipt: dict | None) -> str`. Produces `merge(state: dict, observed: dict) -> dict`.

- [ ] Write `test_race` in `tests/integration/test_factory_merge.py`. Assert a changed head after ready or server rejection leaves the next PR blocked.
- [ ] Add `test_phase_path`. Assert simulate A and B approved, stop after A draft, resume to ordinary merge, pause at unplanned C and require human action for final merge.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_merge.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `merge` in `tooling/factory/merge.py`. Reuse the operation journal for ready and merge steps. Recheck approval scope, acceptance, review freshness, CI, branch rules, stop boundary and authority immediately before acting. Recheck after leaving draft. Use gh pr merge with --match-head-commit, repository-permitted merge method and no admin bypass. Verify merged revision before releasing the next dependency. Reopen changed prerequisites, preserve unrelated approvals and show phase evidence before final authorization. A manually merged PR without required evidence remains flagged. No live merge in tests.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_merge.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/merge.py tooling/factory/workflow.py tooling/factory/__main__.py tests/integration/test_factory_merge.py
git commit --only -m "feat(factory): advance verified deliverables" -- tooling/factory/merge.py tooling/factory/workflow.py tooling/factory/__main__.py tests/integration/test_factory_merge.py
```

### Task 4 — Summarize and propose improvements

**Files:** `tooling/factory/retro.py`, `tooling/factory/__main__.py`, `docs/factory/acceptance.md`, `tests/integration/test_factory_retro.py`

**Interfaces:** Consumes `apply(db: Path, run: str, owner: str, revision: int, event: dict) -> int`. Produces `summarize(events: list[dict], prior: list[dict]) -> dict`.

- [ ] Write `test_unknown_usage` in `tests/integration/test_factory_retro.py`. Assert an interrupted session with missing usage does not produce a zero or an AI call for a routine summary.
- [ ] Add `test_rejected_proposal`. Assert two distinct PRs trigger one proposal, replay and rejection suppress it until new evidence and the active policy stays unchanged.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_retro.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `summarize` in `tooling/factory/retro.py`. Implement retro and automatic per-PR summaries from recorded attempts, failures, elapsed time, checks, coverage, handoffs, remediation, host, model and reliable usage. Separate missing usage from zero. Request deeper analysis only at escalation, guarantee failure, same cause across two distinct PRs or phase completion. Deduplicate by cause and affected procedure. Persist evidence IDs, expected benefit, affected files, verification and decision. Reopen rejected suggestions only for materially new evidence. Require separate governance authorization and an independently reviewed change. Document the complete synthetic rehearsal and acceptance matrix.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_retro.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/retro.py tooling/factory/__main__.py docs/factory/acceptance.md tests/integration/test_factory_retro.py
git commit --only -m "feat(factory): summarize and propose improvements" -- tooling/factory/retro.py tooling/factory/__main__.py docs/factory/acceptance.md tests/integration/test_factory_retro.py
```

## PR acceptance

- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_*.py tests/architecture/test_review_suite.py -q`. All tests must pass.
- [ ] Run `uv run --locked --all-packages ruff check tooling/factory tests/integration/test_factory_*.py` and `uv run --locked --all-packages pyrefly check -c pyproject.toml tooling/factory`. Expect zero diagnostics. The root type-check include list omits tooling.
- [ ] Run the repository checks in AGENTS.md and record each result against the final commit. Report unavailable checks as gaps.
- [ ] Map the two assertions per task to the spec acceptance criteria 1, 5, 6 and 7. Record the revision and sanitized evidence separately from plan text. Apply the review policy on the trusted base exactly once at PR completion, then handle any findings under that policy.
