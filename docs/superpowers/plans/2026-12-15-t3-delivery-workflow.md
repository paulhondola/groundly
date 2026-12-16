# Groundly T3 delivery workflow implementation plan

> Superseded on 16 December 2026 by the [deliver orchestrator design](../specs/2026-12-16-deliver-orchestrator-design.md). Do not execute.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take a sequential queue of independently approved, committed plans through implementation, draft publication, CI, review and fixes to a ready PR for Paul to merge.

**Architecture:** T3 owns durable steps, waiting and agent threads. A single TypeScript workflow runs Git and gh and checks their results. Keep Groundly policy together so a second repository can later show which parts should be shared.

**Tech Stack:** T3 Code 0.1.16 Labs, TypeScript, T3's Effect and Schema, Node built-ins, Git and gh.

**Spec:** [Approved Claude-only queue amendment](../specs/2026-12-15-claude-delivery-queue-design.md) takes precedence over the [Approved delivery workflow](../specs/2026-12-15-delivery-workflow-design.md). The previous Python factory plans are historical.

## Global constraints

- Bootstrap on a dedicated branch containing the approved documents and review suite. If absent, bring over just the relevant documentation. Use inline `superpowers:executing-plans` after plan critique and approval. One task, harness and reviewer at a time. No per-task review.
- Use Auto mode, one checkout, no parallel edits, no worktree creation, automatic provider fallback, merge, release or persistent state outside T3 and Git. No custom daemon, plugin installation or global configuration changes.
- All implementation commits include the corresponding task ticks in this plan. Keep all other plan text immutable. Run from repository root. Read AGENTS.md and the three binding rules. Apply CodeGraph first when indexed.
- Use isolated temporary Git repositories, a local bare origin and stub gh for rehearsals. Never push fixtures to Groundly. A live pilot needs its own approved plan and chosen branch. No course material, private logs, credentials or benchmark dumps in commits, workflow results or PR text.

## Review focus

- Restart after a successful external write with no recorded result must adopt the matching PR.
- An Advisor status from an earlier thread cannot authorize an unverified replacement.
- An agent ticking boxes while editing requirements must stop before publication.
- Delayed, missing or green checks on a previous SHA must never enable review.
- A changed head or merge base must prevent stale review from marking a PR ready.

---

## File map and ownership

- Create `tooling/factory/deliver.ts` for one workflow named `groundly-deliver`. Keep model choices, branch policy, skill guidance, CI expectations and review rules in a single Groundly section. Resolve the checkout from the payload, never a developer's absolute path.
- Create `tooling/factory/README.md` for one page of installation, profile verification, input examples, control commands and recovery. Update the approved spec's evidence section only with observed pilot results.
- Proposed home is Groundly for the pilot. Source and installation are distinct. Copy a trusted revision to `~/.t3/workflows/groundly-deliver.ts` while idle. Never symlink or overwrite an unrelated file. Stop and revisit if a second runtime module or private state store is needed.
- Create `tests/integration/t3_delivery.test.mjs` as a development-only Node test, never copied to T3. Tests use a disposable `$LAB` directory created with `mktemp -d`. Keep reusable test instructions in the README. Use Node's built-in test runner with a test-local harness that sets T3 globals, captures the workflow definition and substitutes scripted agent, ask, sleep and command effects. Require no network, credentials or model calls for these tests. Use a disposable T3 workflow copy for real runtime checks. Keep fixtures out of Git. Include the test file in every task that extends it. Pytest will not discover this file, so run it explicitly with Node 26.

## Shared contracts

Use a versioned `T3.workflow` with `concurrency: 1`. Supply a project root, approved branch, tracked plan and base, or an ordered items array. Require included-only billing confirmation. Use Sonnet with Opus Advisor, Sonnet CI fixes, Advisor review fixes and Opus review. Require verified isolated Advisor configuration. Use durable waits for known resets and no subscription reserve. Never launch another provider. A fresh run key approves only the initial branch, plan and scope captured by preflight.

Use named durable steps for reads and effects. Include stage, cycle and attempt in every repeated step name. No blind write retries. Capture the original baseline once. Use `step.try` with zero automatic retries for writes, and `sleep` for polling. Require the registered project path to match the verified checkout. Use live reads in new steps before acting on a resumed run. Shell out via argument arrays with fixed executables, explicit cwd, bounded output and timeouts. Never evaluate interpolation from plan text or agent responses.

For each task below, first write the indicated failing cases in `tests/integration/t3_delivery.test.mjs`, then run the indicated command before and after the change. A missing behavior must fail first. All selected cases must pass afterward. Commit only named files and this plan using explicit paths. A missing tool or broken harness is a setup failure, never a valid red test.

### Task 1 — Prove runtime support and protect the checkout

**Files:** Create both deliverables and the test file. **Produces:** `preflight(input: Input): Baseline` with root, branch, origin, start SHA, tracked plan path, original content and ordered checkbox positions.

- [x] Write `preflight` cases for main, branch mismatch, dirty and untracked files, external symlinks, uncommitted or empty plans, no unticked tasks and a valid clean branch. Assert zero agent calls for every refusal.
- [x] Run `node --test --test-name-pattern=preflight tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Prove T3 can import the chosen Node process API and execute a read-only Git step in a disposable copy. Use `t3 workflow start groundly-deliver --key <unique-key> --input '<payload>'` with a scratch project. Confirm a second run cannot concurrently enter the checkout. Stop for design review if unsupported.
- [x] Implement the schema and preflight. Compare canonical paths, validate branch names, reject detached HEAD and confirm the working plan matches its committed blob. Parse task boxes outside fenced examples. Reject an unexpected repository before any remote write. Use `paulhondola/groundly` as the allowed live remote. Test against a substituted local origin only in the harness. Document fixtures, install and start.
- [x] Repeat the preflight command and verify green. Confirm the valid scratch run ends at the planned boundary without invoking a real agent.
- [x] Commit `feat(tooling): validate T3 delivery inputs and pin the approved plan`.

### Task 2 — Verify model selection and recover failed turns

**Files:** Both deliverables. **Consumes:** Baseline. **Produces:** `runStage(stage: Stage, request: Request)` as an Effect yielding structured output and thread or an explicit stop.

- [x] Write `route` cases for omitted overrides, unknown route, missing isolated profile, plain Sonnet, non-Opus response, lost thread after resume, quota failure and explicit switch. Assert no setter, unrequested spend or model fallback.
- [x] Run `node --test --test-name-pattern=route tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Use only Claude Code instances with Sonnet or Opus. Require independent confirmation of Advisor isolation. Test quota waits without consuming subscription usage.
- [x] Start the isolated Sonnet thread with a standalone `/advisor` status brief, no output schema. Require an unambiguous active Opus response. Continue via `thread` alone plus brief, output schema and limits. Never pass model or project again on continuation. Recheck on new or recovered sessions. Never send the setter to a shared profile. If T3 cannot establish persistence, pause for confirmation.
- [x] Use `agent.try` for recoverable turns. Start with 90 minutes for implementation, 45 for review or fixes, 15 minutes quiet for structured work and 90 seconds for Advisor status. Follow failures with an untimed `ask` offering retry, switch, answer or stop. On failure check the supported thread result for a redacted cause. Do not retry a still-running turn. Record unknowns and distinguish T3's own internal attempts from workflow retries. Keep interrupted edits.
- [x] Repeat route tests. Separately verify an actual native Opus consultation on synthetic input, a resumed status and unchanged shared settings checksum in the isolated profile. Mark this route unavailable if real verification is blocked. Continue other tasks using fixtures.
- [x] Commit `feat(tooling): verify Sonnet Advisor and handle manual route changes`.

### Task 3 — Implement one committed plan sequentially

**Files:** `tooling/factory/deliver.ts`. **Consumes:** Baseline and runStage. **Produces:** `verifyWork(base: Baseline, result: Work): Verified` with verified head and sanitized summary.

- [x] Write `work` cases for interrupted task two, switch after task one, all boxes ticked without work, changed criteria, a removed task, reverted ticks, foreign commits and a failed intermediate gate. Assert no publication on mismatch.
- [x] Run `node --test --test-name-pattern=work tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Give one thread the committed plan, current progress and instructions from spec stage 1. Require `{status: "done" | "blocked", summary: string, question: string, commits: string[]}`. Require each completed task's commit to include its ticks and work. Include repository checks and plan-specific gates. Reuse existing skills on demand. No task reviewers, push or merge.
- [x] Verify branch, ancestry, expected commit list, per-task changes, clean tree and completed checkboxes. Compare the entire original plan after normalizing only checkbox marks. For interrupted work, inspect dirty changes before resuming, reconcile prior commits and do only outstanding tasks. Ask on ambiguous ownership or a missing completion report. Never stash or reset.
- [x] Repeat work tests. Interrupt a disposable T3 run between commits and resume with a different chosen route. Assert exactly one commit per completed task.
- [x] Commit `feat(tooling): execute and verify approved tasks in order`.

### Task 4 — Reconcile draft publication and CI

**Files:** `tooling/factory/deliver.ts`. **Consumes:** Verified. **Produces:** `publish(work: Verified)` yielding repository, number, URL and head, and `waitForCI(pr: PR, head: string)` yielding passing, failed or unknown.

- [x] Write `delivery` cases for a crash after push, crash after creation, duplicate candidates, lookup errors, delayed checks, stale green, missing matrix job, repeated failures and CI timeout. Assert one PR, no force push and no review on unknown.
- [x] Run `node --test --test-name-pattern=delivery tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Re-read local and remote refs. Push only the verified branch to the matching origin without force. Resolve the exact owner, branch and base through gh. Adopt a matching open draft or create one targeting main using a sanitized PR body via stdin. Verify the resulting head. On uncertain writes reconcile before retry, never treat a lookup error as absence.
- [x] Poll gh for the exact revision with durable sleeps every 30 seconds. Allow 5 minutes for runs to appear and 60 minutes overall. Check the trusted CI job list and required checks, including the seven Python matrix entries, workspace, web and macOS. Match actual check names and latest runs to the SHA. Ask on timeout, missing, ambiguous or stale evidence. Re-read PR head before accepting green.
- [x] On confirmed failure, have the selected fix agent inspect logs as data, fix locally and commit. Verify the result before pushing and waiting again. Allow two CI fix rounds across the PR. Only an explicit answer adds one round. Never charge quota interruptions as code fixes.
- [x] Repeat delivery tests. Restart the disposable T3 runtime during a simulated CI wait. Verify no duplicate PR or push.
- [x] Commit `feat(tooling): reconcile draft publication and wait for exact CI results`.

### Task 5 — Review and remediate without stale approval

**Files:** `tooling/factory/deliver.ts`. **Consumes:** PR and passing head. **Produces:** `review(pr: PR)` yielding Review and thread, and `canReady(scope: Scope, report: Review): boolean`.

- [x] Write `review` cases for nine roles, duplicate role, unavailable reviewer, disputed blocker, stale head, changed target, changed merge base, blocked fixes and a complete ready verdict. Assert no stale or incomplete path reaches ready.
- [x] Run `node --test --test-name-pattern=review tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Run the trusted [orchestrator](../../agents/review/orchestrator.md) once with all ten distinct roles sequentially. Verify trusted instructions against the base before loading a review context. Return target, base SHA, merge base, head, role statuses, verdict and evidence-backed findings with severity. Keep review read-only. Missing isolation or unsupported delegation means Incomplete.
- [x] Validate the evidence against the current PR and unique merge base. For Block, verify blockers before editing. Escalate disputes. Allow two review remediation rounds independently of the CI budget. Verify commits, push, repeat CI and use the original review thread to inspect fixes. Pause for fresh authorized review of the revised head. Never turn a narrow recheck into a full verdict.
- [x] Repeat review tests. Confirm that Incomplete offers retry, switch or stop only. Confirm a third remediation round requires an explicit grant.
- [x] Commit `feat(tooling): enforce the Groundly review and remediation rules`.

### Task 6 — Finish delivery and validate the pilot

- [x] Skip unmet dependencies. Collect ready and deferred outcomes without waiting at each finished PR. Stop on dirty checkout or global blockers. Test queue restart, isolation and manual merge.

**Files:** Both deliverables and `docs/superpowers/specs/2026-12-15-delivery-workflow-design.md` for evidence. **Consumes:** canReady and current checks. **Produces:** final T3 question with URL, verdict, advice and rounds used.

- [x] Write `finish` cases for conflicts, unknown mergeability, late pushes, ready already applied, advice revisions, lost quota and withdrawn questions. Assert no merge or release action is possible.
- [x] Run `node --test --test-name-pattern=finish tests/integration/t3_delivery.test.mjs` and observe red.
- [x] Immediately before `gh pr ready` re-read scope, CI, mergeability and verdict. Verify after the write and return to draft on a race. Offer finish or one advice pass. Convert to draft first, then use the same fix, CI and review gates. Withdrawal stops safely. Document manual merge, recovery controls and how to identify remaining edits.
- [x] Repeat finish tests and run `node --test tests/integration/t3_delivery.test.mjs`. Expect every group green. Run the five repository checks in AGENTS.md. Record failures separately from unavailable tests.
- [x] Run a disposable end-to-end rehearsal with simulated CI failure, blocker, interruption and exhausted budget. Document results for all seven spec criteria. Track the independent real Groundly pilot as pending until an approved small change is available. After the pilot record actual prompts, questions, reported usage and Paul's merge separately. Do not claim a cost winner without comparable evidence.
- [x] Commit `feat(tooling): guard the ready transition and document the pilot`. Run the repository's full review once at PR completion. Paul merges.

## Acceptance boundaries

Tasks 1 and 3 cover spec criteria 1–2. Tasks 3–4 cover restart criterion 3. Task 6 owns the live pilot in criterion 4. Tasks 4–6 cover failures in criterion 5. Task 2 owns quota and isolated Advisor evidence in criteria 6–7. The optional Gemini cost comparison is separate from route availability. Label simulated, live and unverified evidence explicitly.
