# Claude-native Groundly Delivery Implementation Plan

> Superseded on 16 December 2026 by the [deliver orchestrator design](../specs/2026-12-16-deliver-orchestrator-design.md). Do not execute.

> **For agentic workers:** Use superpowers:executing-plans inline. Work sequentially and use the Groundly review suite at PR completion. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take an explicitly approved Groundly plan through implementation, draft publication, CI and review in Claude Code.

**Architecture:** Claude Code skills direct the work. A repository-local Node command validates approvals, records progress, reconciles interruptions and performs eligible Git and GitHub operations.

**Tech stack:** Claude Code, Node 26 built-ins, Git, GitHub CLI.

**Spec:** [Approved Claude-native design](../specs/2026-12-15-claude-native-delivery-design.md).

## Global constraints

- One active worker or reviewer per checkout. No per-task review. Use all ten existing independent roles at PR completion.
- Sonnet with Opus Advisor implements and fixes review blockers. Plain Sonnet handles CI fixes. Opus coordinates review. Explicit operator choice governs route changes and use of Fable.
- Claude Max included usage only. Single owner for quota recovery. No fallback, paid overage, budget reserve, polling by a model or automatic provider settings changes.
- The explicit delivery command authorizes work on the previewed committed plan and the pinned repository and branch. Status is read-only. Merge and release remain operator actions.
- Two CI fix rounds and two review fix rounds per item across restarts. Head changes invalidate previous CI and review evidence.
- Keep the helper and review controls pinned to a trusted revision. Use trusted Git object content for the pins. Stop on unknown ownership, changed controls or unexplained work. Never force-push, stash, rebase or reset.
- Make the first release single-item. Enable batch only after the single-item pilot and checkout and quota recovery acceptance. The T3 pilot can supply fixtures and checked logic. The native runtime has zero T3 imports, calls or configuration dependencies.

## Review focus

- Starting with a changed preview must fail before any agent call or remote mutation (Task 2).
- An interrupted task with a committed progress tick must advance once. A dirty or foreign change must pause (Task 3).
- A lost push or create response must reconcile. A foreign remote branch or PR must never be adopted (Task 4).
- A changed candidate or missing specialist must prevent readiness even after a previously green candidate (Task 5).
- A quota pause must preserve fix counts and permit at most one owner to resume (Tasks 1 and 6).

## Task 1. Probe the native runtime and record supported routes

**Files:** Create `tooling/factory/claude-native-pilot.md`.

- [ ] In a disposable, isolated Claude profile, verify a foreground Opus session can dispatch the registered specialist roles one at a time. Verify Sonnet can consult native Opus Advisor, identify effective model and Advisor before work, and resume with the same settings. Probe plain Sonnet separately. Verify whether the implementation worker can maintain one context across tasks. Record versions, reproducible steps and observed outcomes without storing transcripts or course data.
- [ ] Check the supported interactive session and permission configuration for resuming at quota. Verify interrupt/resume with a benign task and no GitHub writes. Log five-hour and weekly resets when observed. Use included usage only and avoid exhausting quota deliberately. Record unobserved reset behavior as pending acceptance. If any default route requires intervention, document the checkpointed handoff before coding assumptions about it.
- [ ] Document the intended permissions for trusted local commands, the fallback when Claude asks, and the checks that must pass before an unattended run. Keep Ultracode off by default. Verify the trusted review protocol exists on the target before scheduling a live PR pilot. Commit the probe notes.

## Task 2. Add read-only preview and explicit admission

**Files:** Create `tooling/factory/native/{cli,admission,state}.mjs`, `.claude/skills/delivery-status/SKILL.md`, `.claude/skills/deliver/SKILL.md` and `tests/integration/claude_native_delivery.test.mjs`. Update `CLAUDE.md`.

**Interfaces:** `preview(root, planPath)` resolves the canonical repository and checkout, current branch and committed start, plan path and blob, live target SHA, trusted controls and routes. `admit(root, preview, routeEvidence)` re-resolves those fields, checks billing confirmation and effective routes, and returns a run ID. CLI `status [run]` and `preview <plan>` are read-only. CLI `start` consumes the exact preview displayed by the skill.

- [ ] Write temp-repo tests `preview_is_read_only` and `admission_rejects_drift`. Assert zero mutations for status and rejection for path traversal, symlinks, wrong remote, non-committed plans, dirty trees, main, stale or non-ancestor base, changed plan blob, unsupported routes and missing target protocol. Add `checkout_admits_one_owner` with competing starts and assert one winner.
- [ ] Reuse the preflight and checkbox rules in `tooling/factory/deliver.ts` where applicable. Add canonical preview comparison and an exclusive per-checkout lease under the Git directory. Use atomic replacement for versioned run state. A helper subprocess quitting does not release its Claude session's lease. Unknown ownership pauses. Preserve the existing `@AGENTS.md` import. Make `/deliver` explicit-only with `disable-model-invocation: true`. Display the preview before the operator invokes it. Keep commands that can write disabled until their acceptance tests exist.
- [ ] Run `node --test tests/integration/claude_native_delivery.test.mjs`. Commit.

## Task 3. Implement and resume one approved plan

**Files:** Create `tooling/factory/native/work.mjs`. Extend native CLI, state, delivery skill and fixture tests.

**Interfaces:** `nextAction(run)` exposes only the current step, approved route, expected head and evidence paths. `recordTask(run, commit)` checks the actual commit and advances after validating the approved plan. `resume(run)` reconciles pending action, lease, repository, branch and worktree before authorizing a next action.

- [ ] Test `resume_adopts_completed_task_once`, `resume_pauses_dirty_or_foreign_work` and `task_cannot_change_requirements`. Cover clean shutdown, interruption after the commit and before reporting it, edited or reverted ticks and multiple or foreign commits.
- [ ] Record intent before dispatch. Have the verified Sonnet + Opus Advisor worker follow AGENTS.md and the plan inline, preserve test evidence, and tick the task in its tested commit. Check the parent, plan body and expected checkbox progression against the approved snapshot. Keep TDD, diagnosis, Ponytail and Impeccable conditional on the work. Apply the project's required checks before publication.
- [ ] Exercise `/deliver resume <run>` in an offline repository with mock agents. Confirm the PR stage stays unreachable with missing checks. Run the native integration test and commit.

## Task 4. Publish as draft and verify CI

**Files:** Create `tooling/factory/native/github.mjs`. Extend native CLI, state, delivery skill and fixture tests.

**Interfaces:** `publish(run)` returns repository, PR number and candidate SHA after reconciliation. `ciStatus(run)` returns passing, failed, pending, missing or unknown for that candidate. `requestFix(run, kind)` reserves one of the two allowed attempts for `ci` or `review`.

- [ ] Add `lost_push_and_create_are_reconciled`, `foreign_remote_is_rejected`, `missing_or_stale_ci_blocks` and `fix_budget_survives_restart`. Assert zero duplicate side effects, two attempts per kind and no budget charge for quota failures.
- [ ] Use recorded intent plus remote readback before retries. Use ordinary pushes. Match repository, target, head branch and SHA before adopting a draft. Reuse the pilot's exact-SHA CI checks and verify required job names against current workflows. Wait with a local command. For CI failures use the verified plain Sonnet route. After a valid repair commit, persist the new head and recheck from publication.
- [ ] Run the native integration test. Commit.

## Task 5. Review and mark ready

**Files:** Create `tooling/factory/native/review.mjs`. Extend native CLI, state, delivery skill and fixture tests.

**Interfaces:** `recordReview(run, report)` validates repository, PR, target, head, merge base, coverage and findings. `markReady(run)` re-reads current remote scope and CI, validates persisted review evidence and records intent before publishing readiness.

- [ ] Test `ten_distinct_fresh_roles_required`, `changed_candidate_invalidates_review` and `ready_retry_reconciles_remote_state`. Exercise missing evidence, wrong role or head, incomplete and blocked verdicts, a stale green run and a target change around readiness. A losing race must leave or restore draft when the same PR can be safely verified. Report unresolved remote state.
- [ ] Have the top-level Opus session follow the trusted `docs/agents/review/orchestrator.md` and dispatch each role in a fresh context. Keep it read-only. Apply confirmed in-scope review fixes in the verified Sonnet + Opus Advisor route, then push and rerun CI and the full review. Stop with a draft when evidence is incomplete or remediation runs out. Record advice and unresolved findings for the operator. End at readiness with a PR link.
- [ ] Run the native and T3 integration tests to verify both entry points. Commit.

## Task 6. Rehearse recovery, then run one authorized live pilot

**Files:** Extend `tooling/factory/claude-native-pilot.md` and native fixture tests. Write operational instructions in `tooling/factory/README.md`.

- [ ] Simulate five-hour and weekly limit events with automatic continuation available and unavailable. Assert a single resume owner, no activity while blocked, no extra usage or fallback, and unchanged fix budgets. Simulate interruption before and after each Git or GitHub mutation. Use a fixture environment with T3 absent. Assert no merge or release commands.
- [ ] Rehearse a complete single-item run with ten fixture reviewers and a fake GitHub remote. Verify read-only status, scope and output during failure and recovery. Run both integration suites and the repository checks in AGENTS.md. Run the full trusted project review at PR completion.
- [ ] For live acceptance, use one separately approved low-risk plan and the verified interactive profile. Check the target has the review protocol before starting. Confirm effective routes, permission prompts, a controlled interruption and safe resume, and a single draft through readiness. Record observed usage and operator interventions against a comparable manual run. Keep automatic quota recovery and batch support gated on the evidence required in the design. Commit the results when available.

## Task 7. Enable the sequential queue after acceptance

**Files:** Create `tooling/factory/native/queue.mjs`. Extend admission, CLI, state, skills, README and native fixture tests.

**Interfaces:** `eligibleItem(run, remote)` selects the first eligible item in approved order or returns a reason no item can start. `checkpointItem(run, outcome)` records per-item progress and releases the active worker before any branch switch.

- [ ] Test ready A, clean blocked B, C depending on unmerged A, and independent D. Expect A to await manual merge, B to retain its blocker, C to defer and D to finish. With dirty B expect no switch. Include stale bases, duplicate branches, cycles, resume after a clean handoff, and delayed results from a prior item.
- [ ] Preview the ordered branch and plan list in the native skill. Bind all items to the run approval once. Verify prerequisites on GitHub and revalidate the baseline before each checkout. Continue past clean item-specific blocks. Pause globally on a dirty checkout, active worker, unknown ownership or usage limits. Report ready links, advice, questions, deferred items, and usage and reset when available.
- [ ] Run both integration suites. Rehearse the full batch after the single-item and quota criteria are met. Commit the queue and evidence.

## Review before execution

Have an independent Opus session check the actual files, route assumptions, acceptance assertions and pilot boundaries. Record corrections and unresolved limits. Bring the resulting plan to Paul before starting implementation.
