# Retro: `bundle-fixes` (PR #184)

The first `full` run through `servo` to get a retro: [PR 184](https://github.com/paulhondola/groundly/pull/184), card #119, merged on 31 December 2026 at 01:05 (`58c640d3`). Written from the run history, commits, CI logs, worker transcripts and Paul's answer. Times are local (EET).

**In short:** seven tasks landed in 2 h 17 min with no fix round, and Paul found nothing annoying. Two known faults still reached `main` (#185 and #186). In both cases the planner had looked at the problem and the plan didn't mention it.

**Needs action: CI on `main` is red** for the merge commit ([run 52858734704](https://github.com/paulhondola/groundly/actions/runs/52858734704)). One browser test failed, `test_a_model_under_a_new_name_takes_it`. See item 1 under What Didn't.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` |
| Cycle time | 2 h 17 min, start to merge |
| Where it went | Writing the plan 38 min, checking and correcting it 37, tasks 35, CI 15, review 9 |
| Tasks | 7 of 7 |
| Rounds | Plan 3 of 3, CI 0, review 0. Landing laps 0 |
| Blockers | 2, both deferred to #183, 0 waived |
| Findings | 15 entries: 2 blockers and 13 advice. Several roles filed the same fault |
| Failovers | 1: the Antigravity plan checker hit its usage limit, so all later plan checks were Claude only |
| Questions to Paul | 2, both about the plan |
| Post-merge fixes | 0 so far |
| Later fallout | 0. #182, #183, #185 and #186 were all filed before the merge |

Paul's check-in answer: "Nothing, it went smoothly."

The `servo stats` baseline is one `fast` run, so no trend can be read from it yet.

## What Worked

- **Ready diffs in the plan.** The planner built the change in a scratch copy first. Implementers applied the 12 diffs and saw the listed tests fail first. No task was blocked or redone.
- **Plan checks found real defects.** They found an uncut subject name, a wrongly typed `handle` that was accepted, and a cancel during the citation lookup that would have read as failed. All three were fixed before any code was written.
- **The live check on a real Core.** It measured the 0.2 s limit (67 ms at worst) and reported two slower answers outside the criterion.
- **The review found every fault listed here that shipped in the code.** Both #185 and #186 were reported by several roles, with a remedy.

## What Didn't

**1. `main` is red after the merge.** Origin: an existing test, not this PR.

- The merge commit has the same tree as the PR's head, whose browser job passed. The result therefore varies between runs of the same code.
- The test waits for the picker to replace a stored model name. That needs the agent's option list, but the assertion uses the default 5 s. Other tests in the file wait for the list with the longer `RAN`.
- Slow loading is the likely cause, but it isn't confirmed. In Phase 8a an intermittent browser failure turned out to be a real page fault.
- `servo` finished the run without looking at CI on `main`.

**2. #185: `groundly export` lost its named refusal for an unreadable course folder.** Origin: `plan`, missed by `check`.

- At the base, `GetExportInfoHandler` turned an `OSError` into a named refusal. Task 3's diff removed that and kept it in `ExportBundleHandler`.
- The planner thought about the `OSError` mapping while writing this part, on the grounds that the request no longer writes. The plan doesn't say that the guard goes.
- No export test covered it at the base, so nothing failed.
- **Which step should have caught it:** the plan check. The checkers compare the plan with the spec, and nothing asks them what a diff removes. The implementer applied the diff as written.
- Correctness, reliability and usability found it. As advice that breaks nothing on the list, it didn't hold the PR.

**3. #186: many unknown fields in one line use too much memory.** Origin: `plan`.

- The planner measured this case (about 340 MiB) and accepted it. The plan explains `fail_fast` for lists and doesn't mention unknown fields.
- Two plan checkers measured it again (about 380 and 600 MB) and wrote "not a defect". Their brief has four kinds of defect, and this fits none.
- Task 1's implementer measured 442 MiB, and said the fix needed the coordinator's or the owner's call. The coordinator passed the question to the security reviewer. No question to Paul about it is recorded.
- **The figures differ by probe:** performance measured about 785 MiB and security about 1.1 GB. A rerun for this retro gave 705 MiB with 360,000 fields. Nobody has isolated why.
- So it was measured four times before the review: by the planner, two checkers and the implementer. This is the third retro in which a known gap was written down and not put to Paul, after 9a and 8a. The marker added after 8a covers only differences from the spec.

**4. The spec can be read in two ways about long paths in export refusals.** Origin: `spec`.

- It says "What a bundle holds and *when* an export is refused stay as in 9a", which is about when, not about the wording.
- "Every refusal shortens a path or a name from the bundle" stands under Import. Criterion 4 says only "A refusal that quotes a path of 5,000 characters stays under 500".
- One plan checker and the architecture reviewer read this as import only. The requirements reviewer read criterion 4 as covering export too, and filed two blockers. That is a fair reading of a `Must` item.
- Task 2 recorded the difference, and it was deferred to #183. The third refusal, `UnexportableEvidence`, was found only in review.

**5. A decision reached `main` before its spec.** Origin: `check`. Paul approved at 23:28 that export also refuses a heading over 1,000 characters. `AGENTS.md` says that such a decision lands first, in a PR for the component's spec. The code merged without it. Architecture and requirements both said so.

**6. Each plan check found something in text that an earlier check had passed.** Origin: `check`. The untyped `handle` and the unguarded lookup were both in the first version checked (`f00987a7`). In rounds 2 and 3, one checker found the defect and the other reported none. All three rounds were used, and #185 still passed all seven finished checks.

**7. The audit gave six wrong verdicts on test-driven development.** Origin: `servo`, not the workers.

- The commits and the run history of Tasks 1 to 6 all say `applied`. Only Task 7, the live check, says `not_applicable`, and rightly.
- `collectClaimedStatuses` in `src/core/retro.ts` keeps one claim for each skill name across the whole run. Task 7's claim overwrote the other six.
- The same bug can hide a real skip behind a later `applied`.
- The last retro also found wrong audit verdicts, from another cause.

**8. A header that says "none" was read as three dependencies.** Origin: `servo`. Reproduced: `**Lands after:** none (...)` with three names in backticks gives those three names, `main` among them. `servo land` would have waited for them. `Shared code` and `Approved runs` come back as the text `none`.

**9. Time lost.**

- Task 5 ran 34 extra test files after its named tests had passed. That took 14 of the 35 task minutes.
- The short CI jobs had finished by 00:47, but the review started at 00:56, after the whole run. `early_review_on_short_jobs` is on, but nothing checked CI in between.

**10. A commit message holds a wrong measurement.** Origin: `implementer`. `a5a0d14f` says 12 ms at worst. The implementer checked its data again only after committing and found 67 ms. Its report and the PR body are right.

## Reviewer Scorecard

Counted per entry. Each was checked against the code. The performance reviewer's event loop figures were not measured again.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 1 | 0 | 0 | 0 | #185 |
| `architecture` | 2 | 0 | 0 | 0 | Spec out of date; `UnexportableEvidence` missing from #183 |
| `security` | 1 | 0 | 0 | 0 | #186, with the highest figure |
| `simplicity` | 2 | 0 | 0 | 0 | Cancel guard written twice; optional `on_outcomes` |
| `testing` | 1 | 0 | 1 | 0 | Heading limit tested only on the refusing side. Missed that #185 removed a guard with no test |
| `reliability` | 1 | 0 | 0 | 0 | #185 |
| `performance` | 1 | 0 | 0 | 0 | #186, measured against the base |
| `requirements` | 3 | 0 | 0 | 0 | Both blockers, and the spec out of date |
| `grounding` | 1 | 0 | 0 | 0 | The heading refusal names no file |
| `usability` | 2 | 0 | 0 | 0 | #185, and the heading refusal gives no way out |

## Layer 3 Skill Audit

14 of 30 dispatches audited: 21 verified, 11 `not_applicable_claimed`, 0 unverified claims, 0 required skills missed, 0 transcripts unavailable. The summary leaves out 5 `missed_recommended` entries.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_501daa4c6b67`, `ctx_1bfb35576522`, `ctx_c75688bc6796`, `ctx_8b6acab0a91c`, `ctx_bfa85bb8997b`, `ctx_37adff77020e` (Tasks 1 to 6) | `superpowers:test-driven-development` | `not_applicable_claimed` | **Wrong.** Claimed as applied, with failing tests named |
| `ctx_8f48d178c39f` (Task 7) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: no code changed |
| `ctx_c75688bc6796`, `ctx_bfa85bb8997b` (Tasks 3 and 5) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: only generated API types changed under `apps/ui` |
| `ctx_de10556490e5` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_31954ce9b0a6` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_9aa51aa704f1` (usability) | `review-animations` | `missed_recommended` | Optional; no animation changed |

**Gaps in the evidence:**

- The other 16 dispatches aren't in the audit: 4 planner follow-ups, 8 plan checks and 4 reviewers. These had no skills assigned or only continued an audited planner session.
- The transcript of the Antigravity checker that hit its limit was not read.
- Session search was cut at 20 hits, and Orca's worker discovery returned 0 workers.

## Did the last retrospective's changes help?

- **8a: differences from the spec need a decision before review.** It worked for the uncut export paths. It doesn't cover a known gap that is no spec difference, such as #185 and #186.
- **8a: requirements reads the run's notes.** It worked. Requirements used note 8 and found the refusal that #183 had missed.
- **`agent-choice-refresh`: transcripts longer than 50 messages.** It worked. None of the 14 audited Claude transcripts was cut off, the longest with 437 messages.
- Nothing to remove.

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs Paul's approval, and none may land during a delivery.

**Tier 1 (`~/Developer/servo`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Match a skill claim to its own dispatch, not to the skill's name alone. Test it with two tasks that claim different statuses | Code and test | Wrong audit verdicts in two retros in a row |
| The plan lists every guard, refusal or check that its diffs remove or weaken, and every limit the planner measured and accepted. The plan checker compares the removed lines with that list, and reports anything unlisted, or a control that doesn't do what the plan claims, as `conflict` | Agent prompts (`planner.md`, `plan-checker.md`) | #185 and #186 in this run; known gaps also in 9a and 8a |
| A known gap that isn't a spec difference gets the same marker, and needs a recorded decision before review | Check in `servo`, plus `implementer.md` | Third retro, after 9a and 8a |

**Tier 2 (`groundly`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Find out why `test_a_model_under_a_new_name_takes_it` failed. If loading is slow, wait for the option list first, as the test at line 118 does. If the page is wrong, fix the page | Test or page fix | `main` is red. Another test in this file failed in CI on 27 December, while `agent-choice` was still being built |

## Watch / Check Next Time

- `servo watch add "A Lands after header that starts with none but holds backticked names is parsed as dependencies; Shared code and Approved runs return the literal none" --repo servo --area src/core/plan.ts`
- `servo watch add "early_review_on_short_jobs never fires in bot mode when nothing checks CI between the short jobs and the end of the run" --repo servo --area skills/servo-deliver`
- `servo watch add "A run ends at the merge without looking at CI on the default branch" --repo servo --area skills/servo-deliver`
- `servo watch add "A decision Paul approved during planning merged before its spec PR" --repo groundly --area docs/superpowers/specs`
- `servo watch add "An implementer committed a measurement before checking it again" --repo servo --area prompts/implementer.md`
- `servo watch add "An implementer ran many test files beyond the ones its task names" --repo servo --area prompts/implementer.md`
- `servo watch remove w-3f309ad4`: this run settled it.
- Leave `w-c8d8bb6b` as it is. No Svelte component changed here.

Check next time:

- Did a plan check still find something in text that an earlier check had passed?
- Did a second provider check the plan, and did it find anything different?

## Open Review Advice Triage

**`fix-now`**

- Red CI on `main`.
- #185: catch `OSError` in the info request, with one test.
- #186: one error for unknown fields, with one test.
- The one-sentence spec PR for the export heading limit, before `bundles-on-page` and `backup-restore` read the old rule. The same PR can say whether criterion 4 covers export refusals.

**`next-phase`** (all in #183)

- Cut long paths in the three export refusals.
- Name the file and a way out when a heading is too long.
- Test that RAG accepts a heading of exactly 1,000 characters.
- One cancel guard instead of two, and `on_outcomes` always given.

**`skip`**: none.
