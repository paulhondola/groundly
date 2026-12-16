# Claude-native Groundly delivery

> Superseded on 16 December 2026 by the [deliver orchestrator design](2026-12-16-deliver-orchestrator-design.md).

Paul approved this design on 15 December 2026. It replaces the T3 engine in the [delivery design](2026-12-15-delivery-workflow-design.md) and [queue amendment](2026-12-15-claude-delivery-queue-design.md). Their delivery safeguards and queue behavior carry forward as specified below. The old implementation plan stays historical. See the [Claude-native implementation plan](../plans/2026-12-15-claude-native-delivery.md).

## Outcome and approaches

Paul chose native Claude Code so an approved plan can reach a reviewed PR without managing another application or copying handoff prompts. T3 alone already has tested recovery logic but requires a separate installation and run payload. A hybrid skill would hide that payload while retaining both runtimes. Native delivery removes that dependency, at the cost of proving recovery and model routing again.

My proposed implementation uses an interactive Claude Code terminal in a trusted Groundly checkout, a project skill and a small local command for mechanical checks. [Saved workflows](https://code.claude.com/docs/en/workflows) can coordinate agents but cannot directly run shell commands. Avoid an extra coordinator, generated workflows and automatic Ultracode fan-out. No daemon, scheduler, separate repository, provider adapter or new app dependency. Keep the T3 pilot inactive for comparison until native acceptance. Never run both on one checkout.

## What Paul does

1. Discuss requirements and grill assumptions. Use Matt Pocock grilling, optional throwaway prototypes and Superpowers brainstorming. Paul approves the written spec. Draft the plan with Superpowers writing-plans, use Fable only when Paul selects it, then have Opus check paths, APIs, assumptions and acceptance tests against the checkout. Show corrections and unresolved decisions before Paul approves the exact committed plan.
2. Ask for delivery in ordinary language. A short CLAUDE.md pointer and discoverable read-only `/delivery-status` show the proposed plan, branch, starting commit, origin/main, prerequisites, routes, billing confirmation and publication scope. Ambiguous choices require clarification. Resolve Git values locally. No hand-written JSON.
3. Explicitly invoke `/deliver <plan>` after preview. This authorizes implementation, commits, ordinary pushes, draft creation and marking ready for that unchanged preview. Reject changed inputs. For a batch, preview an ordered list of existing branch, plan and prerequisite PR entries and approve the whole list once. `/deliver resume <run>` continues the same authorization after reconciliation. Both forms use [explicit-only invocation](https://code.claude.com/docs/en/skills). Status never starts or resumes work.
4. Review the final report and merge personally. No automatic merge, release, governance edits, issue intake, scope expansion or global settings changes.

## Execution

My proposed pilot keeps existing Claude permissions. Before delivery, show which checks and publication operations may prompt. Paul may preauthorize specific trusted helper operations in his local project profile. Never grant blanket shell access, bypass prompts or edit permission settings automatically. An unexpected permission request pauses delivery pending Paul’s decision. Count any such intervention in pilot results. Claim unattended operation only for a tested route and permission configuration.

Try an Opus foreground coordinator with a single Sonnet implementation worker per item. Keep the worker active across tasks, return only the outcome and evidence locations, and release it before the coordinator dispatches reviewers. Verify Advisor availability inside the worker. If plain Sonnet isolation requires a separate CI session, checkpoint before requesting that handoff. Treat any routine manual handoff as a pilot limitation.

- One foreground session owns progress. Run one task or specialist at a time. Use Sonnet with verified [Opus Advisor](https://code.claude.com/docs/en/advisor) for implementation and review fixes. Verify in an isolated profile, including a real consultation and resume, before accepting that route. No prompt simulation. Use plain Sonnet for CI fixes and Opus for review coordination. Check effective routing before dispatch. Advisor can propagate to subagents, so a Sonnet label alone cannot establish plain Sonnet. If isolation or exact routing fails, pause for a verified session handoff or Paul's explicit route change. Never silently substitute models.
- Use Superpowers executing-plans inline, TDD for behavior, Ponytail for simplicity, Matt Pocock diagnosis for failures and Impeccable for relevant UI. Load only relevant skills. TokenEconomizer is optional. Preserve full failure evidence outside model context. Follow AGENTS.md and binding rules. Commit each tested task with only its corresponding plan progress updated. No per-task review.
- A trusted local helper under tooling/factory owns validation, state transitions and Git/GitHub operations via git and gh. Reuse tested checks from deliver.ts where possible without importing T3. Use Node and its built-in test runner as in the pilot. Pin helper and review instructions to a trusted revision. Stop on changes to loaded controls or untrusted branch instructions. This assumes trusted operators and local permissions. Skills cannot prevent arbitrary shell access.
- Bind each run to the repository, checkout, approved routes and ordered items. Each item pins branch, start, plan path and blob, base and prerequisites. Reject main as a work branch, dirty starts, duplicate branches, cycles, missing approvals and invalid plans. Require the trusted review protocol on the target before normal delivery. Bootstrap it separately through human review if missing.
- After all tasks, run applicable repository checks, push normally and create or reuse the matching draft. Wait for required CI on that exact head using local commands. Missing or ambiguous evidence blocks readiness. Allow two CI fix rounds and two review fix rounds per item across restarts. Stop at exhaustion. A fix repeats checks and publication on the new head.
- Follow the [review orchestrator](../../agents/review/orchestrator.md) and protocol from a trusted checkout. Opus coordinates ten independent registered roles sequentially with fresh contexts and no inherited findings. Use a top-level session capable of dispatching all roles. Never assume nested delegation works. Review once per candidate, repeat after changes. Resolve confirmed in-scope blockers, report advice and defer disputed or out-of-scope work. Require complete evidence and recheck target, head, merge base, CI and absence of blockers immediately before marking ready. Leave incomplete work in draft.

## Restart and limits

Keep an exclusive checkout lock and atomic, versioned local state under Git's private directory. Record item, task, expected head, pending operation, PR, checks, review evidence, retry counters and safe next action. Record intent before side effects. Reconcile local commits, remote refs and PR state before retrying. Recover a proven completed operation exactly once. Pause on conflicting evidence, unexplained edits, stale lock with unknown ownership or missing state. Never reset, stash, rebase or force-push. Store no secrets or course data.

Claude Max included usage only. Confirm billing and disable extra usage before unattended operation. Let Claude own supported usage-limit waits with the terminal open. No second retry timer, polling by a model, paid fallback or budget reserve. Verify both session and weekly recovery before claiming unattended support. If automatic recovery is unavailable, stop and show the resume command. Reconcile before further writes. Limits never consume fix rounds.

Carry forward the queue amendment's eligibility and checkout rules. Defer clean independent blockers, wait for merged prerequisites and require fresh approval on changed baselines. Stop globally on quota, active workers or uncertain checkout state. Report ready links, advice, questions, deferred items, usage and reset when known. Stop when no work is eligible.

## Evidence required before rollout

1. Offline fixtures with T3 absent cover approval drift, routes, dirty trees, duplicate starts, lost push and PR responses, stale CI and reviews, incomplete roles, exhausted retries, interrupted writes and both quota windows. Assert zero merges and no duplicate side effects.
2. In an isolated interactive pilot verify effective models, Advisor separation, sequential ten-role dispatch, permission prompts, interruption and resume. Compare token use and operator interventions against manual work on equivalent scope. Record unsupported behavior explicitly.
3. Prove one authorized low-risk draft through readiness before enabling batches. Exercise ready A, blocked B, dependent C and eligible D, then dirty B. Preserve outcomes across restart. Keep batch disabled until checkout and reset recovery are verified.

The builder chooses helper module boundaries, fixture layout and report formatting. The design author proposes the command names, terminal host and local state location. These decisions do not change Groundly's application architecture.
