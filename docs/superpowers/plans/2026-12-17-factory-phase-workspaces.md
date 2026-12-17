# Factory Phase Workspaces Implementation Plan

> **For agentic workers:** Execute task by task using superpowers:executing-plans for native execution or superpowers:subagent-driven-development if Paul chooses delegation. Use the factory maintenance branch. The current delivery gate rejects changes to its own tooling, so this plan uses the maintenance path documented in the spec.

**Goal:** Give each phase one worktree from `/phase` through `/deliver` and `/retro`, so different phases can run in parallel.

**Architecture:** Git discovers worktrees and stores phase metadata alongside the existing local delivery state. A worktree-local writing claim protects each session's changes. After merge, the retrospective preserves a local archive that survives worktree removal.

**Tech Stack:** Node 26 TypeScript, Git linked worktrees, built-in Node SQLite for local claim transactions, pnpm, `node:test`, GitHub CLI.

**Spec:** [Factory phase workspaces](../specs/2026-12-17-factory-phase-workspaces-design.md).

## Global constraints

- Each delivery takes one approved plan to one PR, with tasks in plan order and Paul deciding when to merge. Preserve current start, commit, CI, review, readiness, and Auto-fix gates.
- A worktree is the unit of checkout and writer isolation. Git remains the inventory. Keep legacy runs readable. Never move dirty files or silently change another session's branch.
- Keep phase and run evidence local. Store transcript locators only. Resolve all hosted agent work to the selected, trusted checkout. Follow [the review protocol](../../../.claude/skills/review/protocol.md).
- Keep canonical skills and agent briefs under `.claude/` and link to them from the Codex registrations. Use the configured Codex worktree root and attach the Git-created checkout where supported. Host launch details must be verified in the live rehearsals.

## File map

| Files | Responsibility |
| --- | --- |
| `factory/src/workspace.ts`, `factory/src/cli.ts` | Git inventory, phase identity, creation, and command routing |
| `factory/src/claim.ts`, `factory/src/run.ts`, `factory/src/github.ts` | Session ownership, existing delivery state, CI and ready writes |
| `factory/src/retrospective.ts` | Merged-run lookup, evidence archive, and explicit cleanup |
| `.claude/skills/{phase,deliver,retro}/SKILL.md`, `.agents/skills/`, `.codex/agents/` | Host entry points and correct agent checkout |
| `factory/test/workspace.test.ts`, `claim.test.ts`, `deliver.test.ts`, `retrospective.test.ts` under `factory/test/` | Git, process, delivery, and archive regression coverage |
| `factory/README.md`, the delivery design, and `factory/workspace-verification.md` | Operator instructions, updated factory decision, and live rehearsal |

## Review focus

1. A phase already exists in a dirty legacy checkout or at a path with spaces. Verify reuse and preservation in Task 1.
2. Two sessions race to create or rename a phase. Verify one owner and a clear refusal or reuse in Task 1.
3. An old CI process wakes after the writer is replaced. Verify that it cannot save a result or append history in Task 2.
4. A ready PR is still open, or two PRs match a historical plan name. Verify merge and lookup behavior in Task 4.
5. Cleanup follows a partial archive write, or the retrospective commit lives only on a detached HEAD. Verify refusal and retry in Task 4.

### Task 1: Resolve and create phase worktrees

**Files:** Create `factory/src/workspace.ts` and `factory/test/workspace.test.ts`. Modify `factory/src/cli.ts`.

**Interfaces:** Export `type PhaseWorkspace = { phase: string; branch: string; root: string; gitDir: string }`, `gitDir(root: string): string`, `commonGitDir(root: string): string`, `ensureWorkspace(root: string, phase: string, workspaceHome: string): PhaseWorkspace`, `findWorkspace(root: string, phase: string): PhaseWorkspace | null`, and `renameWorkspace(root: string, phase: string): PhaseWorkspace`. Lookup throws on ambiguity. Provide JSON CLI commands `workspace <phase> [--home <absolute-path>]` and `workspace rename <phase>`; the latter must run in the current phase workspace under its writer claim once Task 2 lands.

- [ ] Add real-Git tests with a temporary local bare origin. Assert `assert.notEqual(a.gitDir, b.gitDir)`, `assert.equal(commonGitDir(a.root), commonGitDir(b.root))`, and `assert.equal(ensureWorkspace(root, "6b", home).root, a.root)`. Start with a dirty main or legacy phase checkout and a home path containing spaces. Assert all pre-existing files, index entries, branch refs, and the original checkout path survive. Run two creation processes for the same key and assert exactly one registered phase checkout. Assert that rename refuses a collision or a workspace with delivery history, and retains the draft and stable path on success.
- [ ] Run `cd factory && node --test test/workspace.test.ts`; expect failure on the missing workspace API.
- [ ] Implement inventory with `git worktree list --porcelain -z` and absolute per-worktree and common Git directories. Store the phase key and original delivery branch in per-worktree Git metadata. Validate a canonical ID or explicit idea slug before constructing a branch or path. Use `codex/v2-phase-<key>` and `<home>/<key>/groundly` for newly created phases, with unique existing legacy branches reused by identity. Fetch only for new work. Use branch creation as Git's exclusive reservation, and reread the inventory on collision. A destination occupied by unrelated files, an ambiguous match, or an incomplete registration must name the blocking paths. Keep the existing branch and path when the first independently delivered subphase inherits an umbrella phase's draft. Record its new key before delivery. Do not silently relocate or repair an existing checkout.
- [ ] Run `cd factory && node --test test/workspace.test.ts && pnpm check`; expect all tests and type checking to pass. Commit the task.

### Task 2: Claim a writing session and guard delivery mutations

**Files:** Create `factory/src/claim.ts` and `factory/test/claim.test.ts`. Modify `factory/src/{cli,run,github}.ts` and `factory/test/deliver.test.ts`.

**Interfaces:** Export `type Claim = { owner: string; token: string; activity: "phase" | "deliver" | "retro"; session: string }`, `acquireClaim(root: string, activity: Claim["activity"], session: string, replace?: string): Claim`, `releaseClaim(root: string, token: string): void`, and `withClaim<T>(root: string, token: string, operation: () => T): T` for synchronous mutations. Add `claim acquire <activity> <session>`, `claim release`, and `claim recover <owner> <activity> <session>`. Pass the acquired token to factory subprocesses in `GROUNDLY_FACTORY_CLAIM`. Show the activity, session, and opaque owner ID suitable for recovery. Keep the token out of public status and refusal output.

- [ ] Add process-level tests. Assert competing A writers cannot both acquire a claim, B can acquire its own claim, status works without a token, and recovery requires the currently reported owner ID. Assert a stale token cannot dispatch another checked mutation or append refusal history. Simulate CI pausing after reading the published head. While paused, verify a note can be recorded. Replace the claim and let CI complete. Assert `assert.equal(load(a.root)?.ci, null)` and the old CI command recorded no history entry. Also test concurrent notes under one claim and CI completion on a different accepted head.
- [ ] Run `cd factory && node --test test/claim.test.ts test/deliver.test.ts`; expect failure on missing ownership behavior.
- [ ] Store the claim and short write lock in a local `node:sqlite` database under the per-worktree Git directory. Use an immediate transaction around token verification and synchronous writes. Preserve JSON state and JSONL history under the existing paths. Guard delivery mutations, their history, and workspace rename at the CLI boundary. Keep status and draft-plan checks read-only. Split CI polling and the readiness wait from final writes. Reacquire the synchronous write guard and compare claim, plan, branch, start identity and accepted head before committing CI results. Revalidate under the guard before the final readiness change. Managed workspaces require a claim. Keep the existing CLI working in unregistered legacy checkouts, and enforce the claim there once acquired. Recovery is an explicit user-confirmed handoff after the prior session, agents, and post-ready monitor writers have stopped. The CLI must compare the observed owner during recovery. Document that a claim does not stop arbitrary Git edits.
- [ ] Run `cd factory && pnpm check && pnpm test`; expect new claim and stale-CI regressions and existing approval, PR, CI, review, and readiness tests to pass. Commit the task.

### Task 3: Route planning and delivery through the workspace on both hosts

**Files:** Modify `.claude/skills/{phase,deliver}/SKILL.md`, `factory/src/{cli,run,github}.ts`, `factory/test/deliver.test.ts`, and `factory/README.md`. Add the missing Codex skill links and the `plan-checker`, `implementer`, `ci-fixer`, and `review-fixer` registrations in `.codex/agents/` if still absent.

**Interfaces:** Use Tasks 1–2. Persist an optional delivery origin on the run with `{ host: "codex" | "claude-code"; session: string; root: string }`. Persist the PR identity when a published PR is first verified, including repository identity and number. Keep both fields optional on legacy records. A resumed run preserves its original locator and records additional session locators without duplicates. Add CLI entry validation before a managed `start` mutates state.

- [ ] Add integration checks for two managed worktrees, each with a committed plan. Assert starting A's plan in B refuses and includes A's root when resolvable. Assert B's run and history are untouched. Resume A with one finished task and assert its next step picks up at the next task and retains the original plus resumed transcript locators. Test that a PR left on a reused branch cannot bind to the wrong run.
- [ ] Run `cd factory && node --test test/deliver.test.ts`; expect the new entry and evidence tests to fail.
- [ ] Wire `/phase` to resolve its worktree before phase-specific research or writes, then acquire and release the planning claim at handoff. Wire `/deliver` to validate the fresh session's root and branch before accepting the committed plan. Attach the Codex checkout where supported and document the explicit open-in-workspace fallback for either host. For Codex use the registered skill invocation the host exposes. For Claude Code use its slash skills. Pass the absolute workspace to every writing agent and the plan checker, with an entry check of Git root and branch before editing. Reviewers receive the pinned PR scope from trusted instructions. Preserve handoff to Auto-fix and keep ownership during post-ready writes. Status remains available without claim acquisition. Record host-provided session locators when known, and keep enough path and run identity for a transcript lookup when a host only gives an indirect locator.
- [ ] Run `cd factory && pnpm check && pnpm test`; expect success. Inspect tracked registrations and skill links from a clean checkout before committing the task.

### Task 4: Resolve, preserve, and retire a retrospective

**Files:** Create `factory/src/retrospective.ts` and `factory/test/retrospective.test.ts`. Modify `factory/src/cli.ts`, `.claude/skills/retro/SKILL.md`, and `factory/README.md`. Add the Codex retro link if absent.

**Interfaces:** Export `resolveRetrospective(root: string, selector?: string): RetroSource`, `archiveRetrospective(root: string, reportPath: string): Archive`, and `removePhaseWorkspace(fromRoot: string, phase: string): void`. `RetroSource` discriminates live delivery, archived retrospective, and PR without a delivery record. `Archive` includes phase, plan, repository and PR number, final run, history, session locators, and report path and commit. Expose read-only `retro resolve [plan-or-pr]`, claim-guarded `retro archive <report-path>`, and explicit `workspace remove <phase>` from another checkout.

- [ ] Add tests with two finished runs and a legacy run. Assert argument-free resolution from A chooses A, same-name plan ambiguity lists both, and explicit PR selection finds B when invoked from another checkout. Assert a ready but open PR cannot start authoring. Cover a legacy primary-worktree delivery and a merged PR without factory state. Archive twice and assert identical evidence. Simulate a failed publication, missing report ref and dirty checkout. Assert cleanup refuses each case. Retry after correction, remove via Git, and assert the committed report and archived evidence still resolve.
- [ ] Run `cd factory && node --test test/retrospective.test.ts`; expect failure on the missing API.
- [ ] Implement per-worktree Git lookup and common Git directory archival. Resolve selectors by exact plan path, unambiguous plan basename, or repository-scoped PR identity. Coalesce the live and archived copy of one run. Verify merged state independently of `done`. For legacy deliveries without a PR binding, resolve a unique matching PR from the original run branch and accepted history. Keep direct PR evidence lookup for runs without a factory record. Open the retrospective in the original clean workspace on a fresh branch from fetched `origin/main`, retaining original phase metadata. Verify the committed report, write an atomic archive keyed by repository and PR, and report Git's surviving ref. Before ordinary Git removal, reserve cleanup through the same claim transaction so a new writer cannot enter after the checks. Validate archive, cleanliness, and the surviving ref. Release the reservation if Git refuses removal. For an archived lookup return the existing report and associated evidence.
- [ ] Run `cd factory && pnpm check && pnpm test`; expect success. Commit the task.

### Task 5: Rehearse parallel sessions in Codex and Claude Code

**Files:** Create `factory/workspace-verification.md`. Update `factory/README.md` and `docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md` with the final commands, scope and operator flow.

- [ ] Document a disposable rehearsal using the implementation revision, a local bare `origin`, two tiny plans that change different fixture files, and a per-rehearsal `gh` shim. The shim must log calls, serve PR state by branch and CI by commit, expose a controlled pending-to-passing transition, and refuse unexpected calls. Keep the real repository and origin out of both rehearsals. Exercise real host sessions and agent dispatch. Use controlled simulated PR/CI and merge state and record that boundary in the results.
- [ ] In **Codex**, open two visible workspace sessions through the current Codex entry point. Record whether direct opening/attachment works and exercise the explicit open-in-workspace fallback. In session A, start delivery and pause at pending CI. In B, start `/phase`, verify the plan checker reports B's actual Git root and branch, and commit its plan while A still waits. In A, confirm the implementer used A's actual Git root and branch. Snapshot both worktree roots, heads, status, run records and histories before and after B's commit. Assert A's files, refs, index and state are unaffected by B. Keep A's delayed CI response pending while taking that snapshot.
- [ ] In **the Claude Code host used for delivery**, repeat the same scenario with Claude Code sessions launched from their worktrees. Exercise direct workspace opening when available and the explicit directory handoff. Record the slash command, host version or mode, root and branch reported by the checker and implementer, and the same before/after evidence. Repeat the check for any second Claude Code surface for which the README promises a different launch path.
- [ ] On **each host**, close A while CI is waiting and verify the stopped-session recovery path. Attempt a second writer before recovery and verify refusal. Resume A in its original workspace, release the controlled CI result and finish delivery. Check the original PR identity, finished task count and accepted head. Advance the local origin and simulate the merge. Run `/retro` in A, verify the transcript lookup identifies the original delivery session, and commit the report on the current-main retrospective branch. Archive, explicitly remove the rehearsal worktree, and resolve the report by PR. Verify B is still usable throughout.
- [ ] Record each host's result, repo and fixture commit, commands, relevant sanitized evidence, fallback used, and any unverified capability in the verification runbook. Run `cd factory && pnpm install --frozen-lockfile && pnpm check && pnpm test` and repository-root `git diff --check`. Commit documentation and verification results. At PR completion, run the Groundly `$review` suite as required by `AGENTS.md`.
