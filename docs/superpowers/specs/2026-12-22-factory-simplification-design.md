# Factory simplification

**Status:** approved by Paul on 22 December 2026. Amended on 23 December 2026 after the Phase 9a retrospective (commit `f0a45acb`, not on `main` yet) and the [Phase 8a](../../../factory/retros/2026-12-23-phase-8a.md) one: a round after a fix runs fewer reviewers, in parallel, and requirements and security read the whole PR in it.

Two changes to the development tooling: review rounds after a fix read only the fix, and Codex goes. Nothing here ships with Groundly.

## Why

Paul asked whether Claude Code's ultracode could replace the factory's agents, and whether the factory could be simpler.

- **Ultracode stays off.** It makes Claude write the orchestration, so it competes with `/deliver`, not with the agents. A [workflow](https://code.claude.com/docs/en/workflows) can't ask Paul anything mid-run, and a new session starts it over. The agents stay as they are.
- **Repeat reviews cost too much.** After any fix, ten reviewers read the whole PR again. Phase 7 did that twice.
- **Paul no longer uses Codex.** The factory still carries a second copy of every registration, and instructions for two hosts.

## Scope

**Goals**

- A review after a fix covers the fix and the earlier blockers. Only requirements and security read the whole PR again.
- The development tooling knows one host, Claude Code.

**Non-goals**

- Removing or merging agents.
- Changing `/review` on its own. It still reads the whole PR.
- Changing the three-reviewer check of a held landing.
- Codex support in Groundly itself: `groundly skill install`, the MCP instructions and the Codex agent planned for Phase 8b. Those serve students, and dropping them would be a product decision.

**Anti-goal**

A blocker, waiver or piece of advice disappears because a later round didn't look at it again.

## Approaches

For repeat reviews:

| Approach | Trade-off |
| --- | --- |
| A. All ten reviewers read only the fix (Paul's first pick) | Every kind of reviewer still checks each fix, which is where Phase 7's new blockers came from. It misses older bugs the first round overlooked: round 2 caught at least three. |
| **D. The roles with open blockers, requirements, security and the roles whose area the fix touches (Paul's pick since 23 December)** | On 9a this would have run the finder of every late blocker. Requirements and security read the whole PR, because all three genuine late blockers of 8a, and four of 9a's nine, were in original code. The orchestrator can misjudge which areas a fix touches. |
| B. Only the reviewers that found blockers, plus requirements | Fewer agents. In Phase 7's round 2 it would have skipped `performance`, which caught a problem the first fix introduced. |
| C. Leave it | Nothing is missed, and the cost stays. |

For Codex, the alternative was to leave the files unused. They would still have to be kept in sync, because a test compares them with the Claude agents.

## 1. Reviews after a fix

**The first review** of a run is unchanged: ten reviewers, the whole PR.

**A later review** starts, in parallel, the roles with open blockers, requirements, security and every role whose area the fix touches. Requirements and security read the whole PR again. Each of the others gets:

- the commit the last review covered (`since`) and the current one. The scope is `git diff <since> <head>`.
- the blockers from the last review, including the waived ones, and the criteria that requirements left unmet or uncertain
- this instruction: review what the fix changed, and follow it into the callers, stored data and locks it touches. Check the same case on the other side of any condition it changed. Don't look for new problems elsewhere in the PR, but report one you come across.

A reviewer whose area the fix doesn't touch returns `no applicable change`, as the protocol already allows, unless it raised one of the open blockers. That reviewer always says whether the blocker is fixed, and reports it again if it isn't. The script refuses a report in which it skipped. The script also refuses a later report without requirements, security or a role that has an open blocker. It can't judge which other roles the fix touches.

**The script needs three small changes.** The earlier proposal said wording alone would do. It wouldn't, because each review replaces the last one in the run record:

1. **`status` returns `since`** with the `review` step when the run has an earlier review, so a resumed session uses the right scope.
2. **`review` carries findings forward.** It keeps the previous report's advice and waived blockers unless the new report has the same finding (same role, place and problem). A waived blocker is only replaced by a blocker, not by the same finding as advice. Without this, a waived blocker the new round didn't mention would vanish from the record, and `deliver land` would merge a PR that should wait for Paul. Open blockers aren't carried. The new round decides those.
3. **`start --accept` asks for a full review**, unless the PR is landing or the only change is the plan's "Rule files changed" line. Paul uses it after the plan changed or `main` was merged in, and then the whole PR needs reading again. Earlier advice and waivers stay, so a waived blocker still holds the PR. (The approved version cleared the whole review. The branch review showed that this dropped waivers, against the anti-goal.)

While landing, the existing rules apply: three reviewers read the commits after `landing.reviewed`.

**Wording changes**

- `.claude/skills/deliver/SKILL.md`: the `review` step says what a later round gets.
- `.claude/skills/review/SKILL.md` and `protocol.md`: the coordinator can give a narrower scope for a later round of a delivery. Coverage then means that scope.
- The deliver orchestrator design: one line pointing here from its Review section, which says all ten run again. `factory/README.md`: one sentence on later rounds.

## 2. Codex

**Delete**

- `.codex/`: 14 agent files, the config, the hooks and the pin guard
- `.agents/`: five links to the Claude skills

**Edit**

| Where | Change |
| --- | --- |
| `AGENTS.md` | Remove `$review` and the sentence about `.agents` and `.codex`. `AGENTS.md` itself stays: `CLAUDE.md` loads it. |
| `/phase`, `/deliver`, `/retro` skills, `review/smoke.md`, `factory/README.md` | Remove the Codex commands, host choices and transcript instructions |
| The four agents that write code | Remove `.agents` and `.codex` from the list of files they can't edit |
| `factory/src/run.ts` | Remove both folders from the delivery files. A session record keeps the session and its folder, without a host, so `GROUNDLY_FACTORY_HOST` goes |
| `factory/src/workspace.ts` | Remove support for `codex/v2-phase-<id>` branches |
| `factory/workspace-verification.md` | Remove the Codex rehearsal and its results |
| `tests/architecture/test_review_suite.py` | Drop the Codex comparisons and the links test. Keep the check that each reviewer names Opus and reads the protocol |
| `factory/test` | Update session records. The test for renaming `codex/` branches becomes one for renaming a phase, which uses the same code |

**Leave alone**

- Old specs, plans, retrospectives and archived runs. They record what happened. The archived Phase 7 run lists Codex sessions, and `/retro` must still open it.
- The `codex/website-swarm` branch and its worktree. It isn't a phase, so the factory never touches it.

No phase worktree or archived run uses a `codex/` branch, so removing that support breaks nothing.

## Order

Phases 8a and 9a are being delivered now, and the factory doesn't change during a run. Paul chose to build this meanwhile on its own branch, which can't affect them. Merge it only once both have landed and no other delivery is active. This branch changes delivery files, so it can't go through `/deliver`. It is an ordinary branch and PR, reviewed with `/review`, and Paul merges it.

Make the two changes as separate commits, so either can be reverted alone.

## Acceptance

Factory tests:

1. After a review with blockers and an accepted fix, `status` returns `review` with `since` set to the commit that review covered. A run's first review has no `since`.
2. A waived blocker missing from the next report stays in the record, and `deliver land` holds the PR.
3. Advice missing from the next report stays in the record, and repeated findings appear once. An open blocker missing from the next report is not carried.
4. Recording the same report again with a waiver added keeps earlier advice and doesn't leave the blocker open.
5. After `start --accept` before landing, the next review has no `since`, and earlier advice and waivers stay in the record. During landing the review is kept unchanged.
6. A later review that lacks requirements, security or a role with an open blocker is refused, a first review and one after `start --accept` still need all ten, and so is one where a reviewer with an open blocker returns `no applicable change`.
7. An archived run whose sessions name a Codex host still resolves.

Then:

8. `git grep -i codex` finds nothing in `AGENTS.md`, `.claude/`, `factory/` outside `retros/`, or `tests/architecture/`, except the archived-run test. `.codex/` and `.agents/` are gone.
9. `pnpm check` and `pnpm test` pass in `factory`, and so do the repository's architecture tests.
10. The next `/retro` of a run with a second review reports what that round cost, what it found, and any bug found later that a full review should have caught. If one was missed, reconsider option D.

## Left to the builder

The exact wording of the skills and the reviewer instruction, and how the tests are arranged.
