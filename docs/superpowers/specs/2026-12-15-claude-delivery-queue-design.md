# Claude-only delivery queue

> Superseded on 16 December 2026 by the [deliver orchestrator design](2026-12-16-deliver-orchestrator-design.md).

Approved 15 December 2026. This amendment covers the [T3 delivery design](2026-12-15-delivery-workflow-design.md) and its [implementation plan](../plans/2026-12-15-t3-delivery-workflow.md). This amendment takes precedence for Claude-only and queued delivery.

## Decisions

Keep T3 as the workflow engine and use Claude Code exclusively for Groundly delivery. Antigravity stays available for independent projects. No Codex or Antigravity login, command, skill or model is required for delivery. Keep interactive planning outside the workflow.

Paul chooses an ordered batch of approved plans. Execute one item at a time in one checkout. Paul merges each PR. Use maximum throughput on Claude Max. No daily allocation, overnight cap or weekly reserve. Run while work is eligible and included usage is available. The queue never enables usage credits, purchases resets, switches accounts or falls back to another provider.

## Implementation choices

- **Models.** Sonnet with Opus Advisor implements, plain Sonnet handles CI, Sonnet with Opus Advisor handles review fixes and Opus coordinates review. Fable stays interactive or explicitly selected by Paul. Preserve isolated Advisor verification. Keep the existing ten-role review policy and sequential dispatch.
- **Admission.** An explicit start approves only the listed branch, plan blob, baseline SHA and dependency PRs. Each branch must exist and contain its plan before admission. Reject duplicate branches, cyclic dependencies and unknown scope. Use the existing single-item path when no batch is supplied. No automatic intake from open issues.
- **Dispatch.** Keep one T3 run with item-specific step names and durable outcomes. Select the first eligible item in priority order, checking GitHub for merged prerequisites and verifying the branch contains the required base. Never build on another open PR. If main moves, defer branches that no longer contain the required baseline for revalidation. Never reset, stash, rebase or force-push to manufacture a clean start.
- **Release the checkout.** In batch mode replace the final blocking question with a recorded ready outcome. Leave the PR open for Paul. Record disputed findings, missing approvals and item-specific questions in draft and move on when safe. Confirm the previous worker stopped, all changes are committed, the checkout is clean and the branch is accounted for before switching. Dirty files, an active worker or ambiguous ownership pause the entire batch.
- **Quota.** A shared limit affects the entire queue. Preserve task progress and retry counters. When T3 exposes a reliable future reset time, use one durable wait and reconcile before resuming the same route. Apply this to both five-hour and weekly limits. No model polling. On missing or contradictory timing, a second limit for the same reset, or uncertain billing, pause and notify Paul. Verify included-only billing before unattended operation. Do not rely on prompt instructions to prevent paid overage. A provider-managed retry and a workflow retry must never both resume the same turn.
- **Report.** At completion or a global pause, show ready PR links, remaining advice, deferred dependencies, questions, usage where known and the next reset if applicable. When nothing is eligible, stop spending. Recheck deferred work on explicit resume. Keep manual merge and fresh-review requirements intact.

## Changes to the six-task plan

1. Extend preflight with the ordered batch and validated approval references. Test independent A and B plus C dependent on A.
2. Replace the mixed-provider routes with the Claude routes above. Simulate both reset windows, unavailable reset metadata, duplicate wakeups and paid overage risk. Verify no calls during a wait and no budget reset.
3. Keep a single implementation thread per item. Restart mid-task and demonstrate that neither completed tasks nor completed items replay.
4. Scope publication and CI checks to the current branch and SHA. A delayed result for A cannot advance B.
5. Exercise the full review suite using Claude alone. An incomplete verdict leaves that PR in draft. A clean unrelated item can proceed.
6. Exercise a ready A, blocked B, dependent C and eligible D. Expect A to await manual merge, B to retain its question, C to stay deferred and D to run. Repeat with dirty B and expect no branch switch. Verify the summary survives restart and no merge occurs.

Prove single-PR delivery first. Enable batch dispatch only after the restart, usage-limit and checkout tests pass. No recurring schedule is required for a manually started batch.
