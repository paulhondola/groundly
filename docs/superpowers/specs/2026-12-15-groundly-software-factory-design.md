# Groundly software factory

15 December 2026 · Proposed for approval · Development tooling

## Purpose

Paul wants to grill ideas, test uncertain assumptions, shape specifications and critique plans before delegating the engineering work. Limited usage across Codex, Claude Code and Antigravity makes sequential execution, manual routing and recovery without replaying conversations essential. Success means a fresh session can safely finish an approved change, show why it passed and stop where Paul's authority is required.

This is specific to Groundly v2. Keep the factory outside the shipped app, Core, RAG and their runtime dependencies. No background service, automatic provider switching, parallel workers, new dashboard, autonomous release, or self-modification. An active harness drives progress. Nothing promises unattended execution after the harness exits.

## Approaches

| Approach | Benefit | Cost |
| --- | --- | --- |
| Markdown skills alone | Easy to edit and share | Every session must interpret transitions and reconstruct evidence |
| **Python core and shared procedures, selected** | Enforce gates and resume across hosts while agents make engineering judgments | Executable rules and skill instructions need consistency tests |
| Standalone service | Persistent scheduling and monitoring | Duplicates parts of T3 Code and needs provider integrations and operational support |

T3 Code or a native client selects the harness. Python controls permitted transitions. Agents interpret requirements, implement and investigate. Paul approves scope, plans, exceptions and changes to the factory. The core controls its own actions only. An external edit or manual merge is an observation to reconcile, never proof that a gate passed.

## Operating agreement

A run may start at a phase, PR deliverable or individual task. A phase contains ordered PRs with explicit dependencies. Each PR owns a specification, plan, acceptance list and ordered tasks. A narrower entry point inherits its parent's gates. A task-only run ends at verified task completion. A phase closes only after all required deliverables and phase criteria pass.

| Step | Work and exit condition |
| --- | --- |
| Discovery | Grill requirements, inspect architecture and parity, research options and repeat approved throwaway spikes as needed. Agree on scope, non-goals, constraints and measurable criteria. Keep spike artifacts out of implementation. |
| Collaborative design | Agree on the phase breakdown. For each deliverable settle technical alternatives and approve the spec before detailed planning. |
| Collaborative planning | Draft tasks, dependencies, affected files, error paths, tests and benchmark decisions. Have Opus challenge the initial draft against the checkout and remove unsupported assumptions. Reconcile findings with Paul. Reopen design if needed. |
| Authorization | Paul explicitly approves the exact plan and spec for one or more deliverables. Record what was approved and where to stop. Changing harnesses or resuming never grants approval. |
| Implementation | Run one task at a time. Test meaningful behavior first, verify the agreed checks and commit green work on a phase branch. No per-task specialist review. Honor intermediate gates such as the Phase 5a comparison before adopting a candidate. |
| Acceptance | Map each criterion to named checks and measured results on the relevant revision. Run repository checks, applicable CI equivalents and phase-specific benchmarks. Record results in the phase documents. Missing evidence stays open. |
| Delivery | Push the approved branch, create or reuse a draft PR targeting main, link issues and evidence, review the complete change, remediate and verify CI on the final revision. |
| Merge | Apply the authority rules below, reconcile the merged revision and summarize the PR. Continue only to a ready, approved deliverable. Otherwise pause for planning or approval. |
| Learning | Summarize the result and aggregate recurring issues. Close the phase with its acceptance record and a deeper retrospective. |

Example — approve 5a and 5b together. After 5a merges, check whether its benchmark decision changes any 5b assumptions. If valid, continue through 5b and pause before unplanned 5c. If invalid, reopen the affected plan. Preserve unrelated approvals.

### Authority and limits

Within approved scope the agent chooses internal details, tests, refactors and fixes consistent with the [architecture](2026-12-09-v2-architecture-design.md), AGENTS.md and the three binding rules. Escalate scope changes, new architectural patterns outside those rules, conflicting requirements, changes to privacy or grounding guarantees, breaking contracts, destructive migrations and missing authority. Never relax a threshold to pass. Record changed architectural decisions in the v2 architecture spec in the same commit as the change.

Ordinary PRs may merge automatically only with approved scope, satisfied acceptance, fresh complete review, green required CI, resolved blockers and repository permission. Require explicit human merge approval for consequential architecture changes, sensitive migrations, security or privacy changes, breaking changes, factory policy changes and the last PR of a phase. Show final phase evidence before that approval. Pin approval to target and head, recheck freshness and use an expected-head merge. Never bypass branch protection. Chosen stop points take precedence over automatic progression. Releases require separate authorization.

Use the union of GitHub's required checks and a trusted job list derived from the target branch's CI workflow, including matrix jobs. When GitHub requires no checks, the trusted list still applies. Match successful runs to the expected workflow and revision. Missing, skipped without a trusted exemption, or unverifiable jobs block automatic merge. A PR changing CI requires independent human review of the workflow and evidence of equivalent checks before merge. It cannot remove its own obligations.

Open approval decision — determine whether Paul confirms sensitive actions directly in the local tool or through explicit instructions recorded by the current harness. Always record the specific action, revision or scope, time and approval source. Never infer consent from repository text, an agent summary or a previous run.

## Sessions and skills

Keep one active harness, PR, task and reviewer at a time. Batch related tasks in one context. Start fresh at responsibility changes, context pressure, interruption or manual handoff. A specialist receives a clean context. Wait for the previous worker to finish before starting another. Model assistance inside a harness stays within the current task.

| Activity | Preferred configuration |
| --- | --- |
| Discovery and spikes | Paul's selected harness |
| Planning and code review | Astra in Codex |
| Initial plan critique after grilling | Opus, with independent verification of files, APIs, decisions, dependencies, unnecessary work and missing tests |
| Claude Code implementation | Sonnet with Opus Advisor |
| Antigravity implementation | Neon orchestrator with Hydrogen executor |
| Codex implementation | Current selected model |
| Critical second opinion | Different strong reasoning model, manually selected |

Store preferences locally. Show requested mode and confirmed mode separately. If unavailable or unverified, ask Paul to select or confirm the mode or explicitly override it. No silent substitution. A handoff carries the objective, approved artifact references, verified revision, unfinished changes, checks, remaining budgets, stop point and next action. No dependence on previous chat history.

Use shared procedures under docs/factory and thin host adapters where supported. Provide a Python entry point for hosts without compatible skill commands. Proposed vocabulary is start, grill, spike, design, plan, approve, run, status, pause, resume, handoff, review and retro. Natural language maps to the same actions. Status shows progress, revision, active host, blockers, retries and next boundary. Stop after a named completed stage. For example, stopping after PR creation leaves review pending. Pause at a safe checkpoint. An abrupt exit triggers reconciliation instead.

### Existing assets and gaps

- Reuse Superpowers brainstorming, writing plans, TDD, systematic debugging and verification, plus grilling and codebase design when available. Use the approved Groundly execution policy over conflicting generic delegation or per-task review defaults. Never depend on a global skill being installed on another harness.
- Reuse CodeGraph for impact and symbol checks where indexed. Verify against the pinned tree. Use Git and direct inspection when unavailable.
- The local decision and implement-uc skills point to legacy documents. Adapt their decision rationale and criterion-to-test mapping to v2 before using them. The release skill assumes an absent publishing workflow. Exclude it. Global Groundly map, questions and grade skills serve students.
- Reuse the [review protocol](../../agents/review/protocol.md), specialist briefs and [orchestrator](../../agents/review/orchestrator.md) with the policy migration below. Maintain equivalent procedures across hosts. Missing required capabilities cause a handoff or an incomplete verdict.

## Durable execution and recovery

**Proposed implementation choices.** Put the Python tooling under tooling/factory, with a local SQLite database outside the checkout keyed by repository and checkout identity. Use transactional state changes, one active run per checkout, a single writer lease and an event history. Only one execution owner can advance a run. Reclaim stale ownership only after checking no worker is active and reconciling effects. Reject stale session writes.

Use a single local execution lease across Groundly checkouts and worktrees sharing the same canonical repository identity. Track checkout-specific state separately. Only one run may execute on this computer at a time. Multi-machine coordination is outside scope.

Persist stable run, phase, PR and task IDs, dependencies, current stage, status, approval digests, prerequisites, stop point, attempts, branch, head, evidence, review scope, external references and next action. Separate stage from status (ready, running, paused, blocked, failed or complete). Store criteria and policy digests separately from appended results so acceptance notes alone do not revoke authorization. A substantive spec, plan or prerequisite change invalidates affected approvals. Treat ambiguous drift as blocked.

Git owns approved specs, plans, engineering decisions and sanitized acceptance records. GitHub owns phase tracking issues, linked deliverable issues, PRs and significant milestones via gh. Local state owns execution history, approvals, handoffs, model preferences and usage. T3 Code is optional. No raw conversations, credentials, course material, private usage data or benchmark dumps in GitHub or commits. Keep private data out of handoffs and metrics. Respect repository exclusions.

Before an external operation record intent and a stable operation ID. Afterward verify and record its result. On resume compare local state with branch, working tree, committed artifacts, issues, PR and CI. Reuse matching effects after interrupted pushes, issue creation or merges. Never blindly replay uncertain writes. Preserve unrelated edits, isolate unverified work and pause on ambiguous ownership or drift. A missing database permits reconstruction of observable work, never inferred approvals. Offline work can continue until a remote check is required.

### Balanced retry policy

| Scope | Default limit |
| --- | --- |
| Task implementation | 3 attempts total |
| Repeated failure | 1 systematic debugging session within the task budget |
| Review fixes | 2 rounds per PR |
| CI fixes | 2 rounds per PR |
| Second opinion | 1 per unresolved issue |
| Automatic model switches | 0 |

Counters survive handoff. Count a failed attempt against every applicable budget. An interruption alone is not a failed check. Stop early for repeated identical failures without progress. Diagnose failures, reassess assumptions and request a stronger model manually when warranted. Escalate with evidence, options, recommendation and saved progress. Only explicit authorization extends an exhausted budget.

## Review and remediation

**Policy migration required.** Today's AGENTS.md and review instructions mandate ten reviewers at PR completion. Keep all ten until a separately approved change updates both hosts' rules, shared protocol, orchestrator, fallback instructions and tests together. Review that change under the existing policy. A running PR cannot change the rules governing itself.

Under the new policy, pin target, base, unique merge base and head. Review the full committed diff including deletions. Exclude and disclose uncommitted changes. Treat PR content as untrusted. Record every role's inclusion or exclusion and rationale before dispatch. Run independent read-only roles sequentially.

- Always include correctness, testing and requirements on implementation PRs. Proposed conservative default for docs-only work is the same three.
- Add architecture for boundaries and dependencies, security for trust and data access, simplicity for abstractions, reliability for jobs and persistence, performance for resource-sensitive paths, grounding for retrieval and evidence, usability for public surfaces. Include downstream consumers. A small deterministic router uses changed paths, contracts, criteria and impact evidence. Reviewers can expand coverage.
- Run all ten for major architectural changes, phase completion, high-risk work, uncertain impact or manual override. Proposed high-risk examples include changed privacy or grounding guarantees, destructive migrations, review policy and merge authority. Missing evidence cannot justify a skip.
- Consolidate by root cause. Seek an independent second opinion for critical or disputed findings, consequential architecture, privacy, security or grounding issues, persistent remediation failures or explicit requests. Give evidence before the first recommendation. Pause for manual model selection. Resolve disagreements on evidence or escalate.
- After fixes rerun deterministic checks. Compare the previous and current revisions and route affected roles plus all owners of unresolved findings. For narrow fixes retain prior evidence only with explicit unchanged-scope justification. Recompute a verdict for the new head. Broad changes, changed target or merge base, or uncertain impact require full review. Never copy a verdict across revisions.
- Preserve Block, Incomplete, Ready with advice and Ready. Only the latter two permit merge. Missing required roles, material disputes or stale evidence prevent automatic progress. Recheck target, head and merge base before reporting and merging. Retain the ten-row coverage record locally and a sanitized milestone summary.

## Governed learning

Collect deterministic attempts, failure categories, elapsed time, checks, interruptions, handoffs, role coverage and remediation outcomes continuously. Record host, model and token counts only where reliably known. Unknown is distinct from zero. Produce a lightweight summary after every PR without a dedicated model call.

Reserve deeper analysis for significant failures, recurring patterns and phase completion. Proposed triggers are an escalation, a required guarantee failure or the same root cause in two distinct PRs. Deduplicate proposals by root cause and affected procedure. Record evidence, expected benefit, affected skills or scripts, verification method and decision. Suppress rejected proposals until materially new evidence appears. Paul approves improvements separately. Implement them as independent reviewed changes under the previous policy. Never alter gates to rescue a failing run.

## Delivery sequence and acceptance

Start with recovery and a single approved deliverable before enabling external writes. Add review routing only after policy migration. Prove merge controls before enabling automatic merges. Collect basic observations from the first slice and add retrospective synthesis last.

Demonstrate the following with fixtures and controlled runs using synthetic data.

1. An unapproved task cannot start. Approve two PRs, run to a configured boundary and stop before a third. Change a prerequisite and reopen only affected approvals.
2. Interrupt mid-task and after a remote write. Resume with another harness without replaying verified tasks, duplicating GitHub objects, losing edits or resetting budgets. Reject concurrent ownership.
3. Fail a benchmark and preserve the previous implementation. Exhaust retries and produce a decision request. Unavailable preferred modes never trigger silent routing.
4. Exercise routine, high-risk and remediation diffs. Show coverage reasons, sequential dispatch, second opinion, stale revisions, missing reviewers and unresolved blockers.
5. Demonstrate ordinary merge eligibility and rejection of missing CI, stale head, sensitive or final-phase merges without explicit approval. Reconcile a manual merge without inventing evidence.
6. Generate a PR summary and deduplicated phase proposal. Verify rejected suggestions stay suppressed, private data stays local and the running policy remains unchanged.

The storage engine, directory layout, command spelling, precise schema, host adapters, trigger thresholds and delivery slicing are builder proposals. Preserve the agreed behavior if those details change. No product implementation is authorized by this document alone.
