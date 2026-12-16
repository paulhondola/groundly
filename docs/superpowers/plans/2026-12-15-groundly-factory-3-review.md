# Groundly Factory 3 — Review routing and remediation Implementation Plan

> Historical reference. The [T3 delivery workflow](../specs/2026-12-15-delivery-workflow-design.md) supersedes this delivery plan. Do not execute the old factory tasks.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a fresh, auditable verdict on a pinned PR and safely recheck fixes.

**Architecture:** Evaluate routing in shadow mode under the existing ten-role rule. Activate only from an independently approved and merged policy on the trusted base. Keep this PR manual through merge.

**Tech Stack:** Python >=3.11,<3.15, uv, stdlib, SQLite, Git, pytest, gh.

**Spec:** [Approved Groundly software factory design](../specs/2026-12-15-groundly-software-factory-design.md). Read it and the plan together.

## Global Constraints

- Paul selected sequential inline `superpowers:executing-plans`. One active harness, PR, task and reviewer. No per-task review. Obtain Opus plan critique and explicit approval before implementation. This plan grants no execution or publication authority.
- PR 3 of 4. Requires merged [PR 2 plan deliverables](2026-12-15-groundly-factory-2-delivery.md). Next up is [Merge safeguards and governed learning](2026-12-15-groundly-factory-4-merge.md).
- Follow AGENTS.md, the three binding rules and the skill table in the spec. Use CodeGraph first when indexed. Keep all tooling outside runtime packages. Type public functions, Ruff width 100. No new runtime dependencies.
- Use temporary SQLite files, synthetic Git repos, isolated home directories and stub remote calls. No live writes, course data, raw prompts or credentials. Never stage unrelated changes. Record progress locally without changing approved plan bytes.

## Review Focus

- `test_shadow` — routine changes propose three roles but still dispatch ten under the existing policy.
- `test_deleted_contract` — deleted shared contracts include consumers and unknown impact forces ten even when a PR edits its own router.
- `test_missing_role` — a duplicate, wrong-head or missing reviewer prevents Ready, a verified blocker remains Block.
- `test_narrow_fix` — a local fix reruns its owners and affected roles, preserves justified unaffected evidence and never copies a verdict.
- `test_same_pr` — policy changes in the candidate cannot reduce coverage for this PR or an already active run.

---

## File map

- `tooling/factory/routing.py`, `tests/integration/test_factory_routing.py` — calculate coverage.
- `tooling/factory/review.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_review.py` — coordinate independent read-only reviews.
- `tooling/factory/remediation.py`, `tooling/factory/workflow.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_remediation.py` — recheck fixes and disputed findings.
- `tooling/factory/policy.py`, `AGENTS.md`, `.agents/skills/review/SKILL.md`, `.claude/skills/review/SKILL.md`, `docs/agents/review/protocol.md`, `docs/agents/review/orchestrator.md`, `docs/agents/review/smoke.md`, `tests/architecture/test_review_suite.py`, `tooling/factory/routing.py`, `tests/integration/test_factory_policy.py` — migrate the shared policy together.

Create new modules and tests at the listed paths. Extend existing shared files in place. Use the same state keys across tasks. Reuse the [local state contract](2026-12-15-groundly-factory-1-local.md#state-contract) and extend events additively.

### Task 1 — Calculate coverage

**Files:** `tooling/factory/routing.py`, `tests/integration/test_factory_routing.py`

**Interfaces:** Consumes `reconcile(root: Path, state: dict) -> dict`. Produces `route(impact: dict, policy: dict) -> dict`.

- [ ] Write `test_shadow` in `tests/integration/test_factory_routing.py`. Assert routine changes propose three roles but still dispatch ten under the existing policy.
- [ ] Add `test_deleted_contract`. Assert deleted shared contracts include consumers and unknown impact forces ten even when a PR edits its own router.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_routing.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `route` in `tooling/factory/routing.py`. Read the router and policy from the pinned trusted base. Use the unique merge base, complete diff with renames and deletions, changed criteria and verified downstream consumers. Start with correctness, testing and requirements. Map the seven specialist triggers from the spec and include reasons for all ten roles. Unknown impact, force, high risk, phase end, architecture overhaul or unapproved policy means all ten. A reviewer can add roles only. Compare proposed and effective coverage until policy activation.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_routing.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/routing.py tests/integration/test_factory_routing.py
git commit --only -m "feat(factory): calculate coverage" -- tooling/factory/routing.py tests/integration/test_factory_routing.py
```

### Task 2 — Coordinate independent read-only reviews

**Files:** `tooling/factory/review.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_review.py`

**Interfaces:** Consumes `route(impact: dict, policy: dict) -> dict`. Produces `verdict(scope: dict, coverage: dict, reports: list[dict]) -> dict`.

- [ ] Write `test_missing_role` in `tests/integration/test_factory_review.py`. Assert a duplicate, wrong-head or missing reviewer prevents Ready, a verified blocker remains Block.
- [ ] Add `test_stale_scope`. Assert a target or merge-base change invalidates prior conclusions, unchanged merge base with same head and target remains fresh.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_review.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `verdict` in `tooling/factory/review.py`. Implement review as a sequential request and receipt loop. Use trusted base instructions and role briefs. Validate role, head, status and evidence. Retry failed dispatch once per protocol. No writes by reviewers. Consolidate by root cause with attribution and criteria map. Preserve Block, Incomplete, Ready with advice and Ready precedence. Re-resolve target, head and merge base before reporting. Retain all ten rows and disclose dirty exclusions. Never let a model's summary stand in for a role report.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_review.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/review.py tooling/factory/__main__.py tests/integration/test_factory_review.py
git commit --only -m "feat(factory): coordinate independent read-only reviews" -- tooling/factory/review.py tooling/factory/__main__.py tests/integration/test_factory_review.py
```

### Task 3 — Recheck fixes and disputed findings

**Files:** `tooling/factory/remediation.py`, `tooling/factory/workflow.py`, `tooling/factory/__main__.py`, `tests/integration/test_factory_remediation.py`

**Interfaces:** Consumes `verdict(scope: dict, coverage: dict, reports: list[dict]) -> dict and recover(state: dict, failure: dict) -> dict`. Produces `recheck(previous: dict, current: dict, findings: list[dict]) -> dict`.

- [ ] Write `test_narrow_fix` in `tests/integration/test_factory_remediation.py`. Assert a local fix reruns its owners and affected roles, preserves justified unaffected evidence and never copies a verdict.
- [ ] Add `test_dispute`. Assert a critical disputed defect waits for manual routing, the same model cannot satisfy it and a repeated request exhausts its budget.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_remediation.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `recheck` in `tooling/factory/remediation.py`. Request independent evidence-first assessment for the triggers in the spec. Wait for a different manually selected strong model. Preserve unresolved disputes as gaps. Convert confirmed defects into scoped tasks. Rerun deterministic checks and affected roles plus every unresolved owner. Explain any retained evidence against the new diff, issue a new verdict and expand uncertain changes to all ten. Respect retry budgets and halt before merge.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_remediation.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/remediation.py tooling/factory/workflow.py tooling/factory/__main__.py tests/integration/test_factory_remediation.py
git commit --only -m "feat(factory): recheck fixes and disputed findings" -- tooling/factory/remediation.py tooling/factory/workflow.py tooling/factory/__main__.py tests/integration/test_factory_remediation.py
```

### Task 4 — Migrate the shared policy together

**Files:** `tooling/factory/policy.py`, `AGENTS.md`, `.agents/skills/review/SKILL.md`, `.claude/skills/review/SKILL.md`, `docs/agents/review/protocol.md`, `docs/agents/review/orchestrator.md`, `docs/agents/review/smoke.md`, `tests/architecture/test_review_suite.py`, `tooling/factory/routing.py`, `tests/integration/test_factory_policy.py`

**Interfaces:** Consumes `route(impact: dict, policy: dict) -> dict`. Produces `effective_policy(base: str, approved: bool) -> dict`.

- [ ] Write `test_same_pr` in `tests/integration/test_factory_policy.py`. Assert policy changes in the candidate cannot reduce coverage for this PR or an already active run.
- [ ] Add `test_cross_host`. Assert both hosts and shadowed-command fallback reference the same policy with all ten registrations intact.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_policy.py -q`. Expect failure at the missing interface or new behavior.
- [ ] Implement `effective_policy` in `tooling/factory/policy.py`. Obtain separate governance authorization before changing instructions. Until a protected CLI exists, Paul must perform the protected step independently under the spec fallback. Load the policy version from the trusted base and pin it for the run. Update working rules, both entry points, shared instructions, smoke fallback and tests together. Preserve ten registered roles, role isolation and all-ten fallback when evidence is unavailable. CLAUDE.md already imports AGENTS.md. Have all ten review this migration under the old rules. Do not enable routing merely because the feature branch contains new text.
- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_policy.py -q` again. Both named cases and all existing cases in that file must pass.
- [ ] Commit this task only.

```sh
git add -- tooling/factory/policy.py AGENTS.md .agents/skills/review/SKILL.md .claude/skills/review/SKILL.md docs/agents/review/protocol.md docs/agents/review/orchestrator.md docs/agents/review/smoke.md tests/architecture/test_review_suite.py tooling/factory/routing.py tests/integration/test_factory_policy.py
git commit --only -m "feat(factory): migrate the shared policy together" -- tooling/factory/policy.py AGENTS.md .agents/skills/review/SKILL.md .claude/skills/review/SKILL.md docs/agents/review/protocol.md docs/agents/review/orchestrator.md docs/agents/review/smoke.md tests/architecture/test_review_suite.py tooling/factory/routing.py tests/integration/test_factory_policy.py
```

## PR acceptance

- [ ] Run `uv run --locked python -m pytest tests/integration/test_factory_*.py tests/architecture/test_review_suite.py -q`. All tests must pass.
- [ ] Run `uv run --locked --all-packages ruff check tooling/factory tests/integration/test_factory_*.py` and `uv run --locked --all-packages pyrefly check -c pyproject.toml tooling/factory`. Expect zero diagnostics. The root type-check include list omits tooling.
- [ ] Run the repository checks in AGENTS.md and record each result against the final commit. Report unavailable checks as gaps.
- [ ] Map the two assertions per task to the spec acceptance criteria 4 and 7. Record the revision and sanitized evidence separately from plan text. Apply the review policy on the trusted base exactly once at PR completion, then handle any findings under that policy.
