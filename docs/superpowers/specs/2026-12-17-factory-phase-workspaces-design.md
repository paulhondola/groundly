# Factory phase workspaces

Status: approved on 2026-12-17.

## Intent

Paul wants to plan one Groundly phase while another is in delivery. Give each phase a dedicated Git worktree by default, from the start of `/phase` through `/deliver` and `/retro`. Different sessions can plan, implement, wait for CI, review, or prepare a retrospective at the same time. Each delivery still takes one approved plan to one PR, with tasks in plan order and Paul deciding when to merge.

This design supersedes the shared-checkout assumption in the [delivery orchestrator design](2026-12-16-deliver-orchestrator-design.md). It covers concurrency between phases. Parallel tasks or reviewers inside a delivery, a central queue, automatic merging, and isolation of Groundly runtime data or services are outside scope.

## Approaches

| Approach | Trade-off |
| --- | --- |
| **One worktree from phase planning through retrospective** | Paul's choice. Planning and delivery can overlap, and each phase has one place to reopen. The factory needs to carry the workspace identity across session launches and retain delivery evidence through cleanup. |
| **Create a worktree at delivery** | A smaller change because run state is already worktree-local. It leaves concurrent planning sessions in the shared checkout and introduces a checkout move at handoff. |
| **One clone per phase** | Also isolates Git metadata, at the cost of separate clones, extra setup, and more effort finding local phases and their histories. Linked worktrees already give each phase its own files, index, checked-out branch, and delivery state. |

## Workspace identity

- Use the phase ID, such as `6b`, as the stable key. Discover checkouts with Git's registered worktree list. Give new phases a dedicated branch and a predictable directory. In Codex, use the configured Codex worktree root and attach the checkout to the chat. The Claude Code path uses the same Git identity and works from a session opened in that directory.
- Give an unnumbered idea a stable key derived from its name before creating the workspace. When a phase is split into separately delivered subphases, give each subphase its own key and workspace. If planning is already under way, the first subphase keeps the existing checkout and its drafts. Update its workspace identity before delivery, and create later workspaces when those subphases start.
- Create from a fetched `origin/main` once the phase ID is known, before phase-specific exploration, experiments, or file edits. When invoked without an ID, `/phase` may read the roadmap first to identify the phase.
- Reuse an existing workspace. Preserve uncommitted drafts. If the branch already lives in the primary checkout, show that location and continue there for an existing phase, or move it explicitly once its work can be preserved. Never create a competing branch for the same phase, switch a different session's checkout, or move dirty files automatically.
- Keep phase identity after the retrospective creates its own branch in that worktree. Record the phase ID and original branch in workspace-local Git metadata, alongside the existing factory state. Git's worktree list is the inventory. There is no separate list of active phases to reconcile. Reuse an existing isolated checkout when it can be identified unambiguously, and refuse ambiguous matches with their paths.
- Phase dependencies still follow the existing roadmap and start gate. A phase can be drafted while another is in delivery, with the dependency and any assumptions recorded in the plan. Before delivery, reconcile the plan with the required changes once they are on `main`. Keep the existing freshness and approval checks.

## Session handoffs

### `/phase`

Resolve or create the workspace and enter it before writing. Launch or attach a session rooted there where the host supports it. Otherwise, give the exact directory and command to resume in that checkout. A shell command's working directory alone does not establish where a host will launch its agents. Verify the root and branch at entry and when dispatching agents. The plan checker receives the same workspace path. Hand over the committed plan, workspace path, and exact `/deliver <plan>` invocation.

### `/deliver`

Open a fresh session in the phase workspace. Typing `/deliver <plan>` there still approves the committed plan. Validate the workspace, branch, and plan before any mutation. A command in the wrong checkout reports the expected path when it can resolve it. A status query in a workspace reports that workspace's run.

Keep the current worktree-local `run.json` and command history. Resume uses the same accepted head, completed task boxes, notes, fix budgets, and open PR. Preserve the existing gates for a changed plan, merges, and stale CI or review evidence. Record the PR identity and delivery transcript lookup information for the retrospective. The phase workspace stays available through any post-ready fixes and merge.

### `/retro`

With no argument in a phase workspace, select that phase's finished delivery. An explicit plan or PR resolves to its specific workspace or archived record. Preserve the existing lookup for legacy runs in the primary checkout and retrospectives for PRs that bypassed delivery. If more than one candidate matches, show the matches and ask which run to use.

`done` means the factory marked the PR ready. Check GitHub for the merge before starting the retrospective. Resolve the delivery record via Git's per-worktree metadata, and use the original delivery session location to find transcripts. Preserve the original branch and record while creating the retrospective branch from current `origin/main` in the same clean checkout. The report can follow the existing format and approval process.

After the retrospective is committed, preserve the final delivery record and command history under the repository's common Git directory, keyed by repository and PR, with the phase, plan, transcript lookup information, and retrospective commit and path. Keep this archive local. Do not copy transcript contents or commit run state. Archive publication must be safe to repeat and must finish before the factory offers cleanup. Cleanup is explicit and refuses dirty worktrees or a retrospective commit that has no surviving branch. Looking up an archived run after removal returns the existing retrospective and its evidence. Reopening or rewriting an archived retrospective is outside scope.

## Concurrent ownership and recovery

- Allow one writing session per workspace at a time, including post-ready fixes. A phase-to-delivery handoff releases the planning session's claim. Read-only status stays available while a session holds the claim. Another phase uses a separate claim.
- Acquire the claim atomically and carry its identity through commands and agent dispatch. A competing writer sees the workspace and the current operation. An interrupted writer's claim can be recovered explicitly after the session and its agents have stopped. One takeover needs no recovery: once a delivery's PR is merged, `claim acquire retro` replaces that delivery's claim. Recovery resumes from committed work and the existing run record. Do not discard dirty work. Delayed commands from a replaced claim must fail before recording results.
- Serialize short run-record updates within the claim. CI waiting must leave status and notes available. Before recording a CI result, confirm it still belongs to the same claim, run, and accepted head.
- Git objects and remote refs are shared. Continue publishing distinct branches and matching CI to the accepted commit. A change to `main` can still cause a merge conflict or require revalidation. Use the existing merge and approval flow.

## Acceptance

1. Start `/phase` from the primary checkout while another phase is waiting for CI. Verify that opening the planning workspace and committing its plan leave the delivery checkout's branch, files, index, and run record untouched.
2. Verify on Codex and Claude Code that a newly opened phase session, plan checker, delivery implementer, and retrospective use the intended checkout. Exercise the explicit open-in-workspace handoff when the host cannot launch it directly.
3. Resume an interrupted delivery in its original worktree without repeating a finished task or opening a duplicate PR. Refuse a concurrent writer to that worktree while allowing a writer in a different one. Verify that a delayed CI result from a replaced session cannot update the record.
4. Verify that `/retro` chooses the correct merged run when two phases have completed, uses the original transcript location, and writes from current `origin/main`. Verify that the final record and retrospective remain findable after explicit cleanup. Cover legacy and ambiguous lookup cases.
5. Verify the original delivery checks for approval, current base, PR head, CI, and review. Use Git integration tests with real linked worktrees and isolated remotes, and exercise the host handoffs separately.

## Implementation boundaries

Use the existing TypeScript factory and Git commands for workspace discovery and run state. Keep host-specific session opening in the respective skill or adapter. The implementation plan can choose the command names, workspace metadata format, and synchronization primitives. Update the factory README, the affected skills, and the delivery design together. Land that tooling change through the dedicated maintenance path because the current delivery gate forbids a run from changing its own controls.
