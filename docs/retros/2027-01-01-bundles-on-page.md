# Retro: `bundles-on-page` (PR #204)

A `full` run through `servo`: [PR 204](https://github.com/paulhondola/groundly/pull/204), card #121, merged on 1 January 2027 at 11:43 (`d54fff06`). Written from the run history, commits, CI, the skill audit, Servo's code and Paul's answer. Times are local (EET).

**In short:** five tasks took 93 minutes. The whole run took 18 h 43 min, and 11 h 20 min of that was waiting for Paul or for a free slot. Six of seven blockers were fixed, and the seventh is in #198. Servo has since changed the rules behind the two waits at 20:05 and 08:43. The long night wait can still happen again.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` |
| Cycle time | 18 h 43 min, start to merge |
| Tasks | 5 of 5 |
| Rounds | plan 2, CI 0, review 3 (the third with Paul's permission) |
| Reviews | 5: all ten roles three times, three roles twice |
| Landing laps | 2, no conflict |
| Blockers | 7: 6 fixed, 1 deferred to #198, 0 waived |
| Failovers | None recorded. All six plan checks were Claude |
| CI runs that failed by chance | 4, in code and tests this PR doesn't change |
| Post-merge fixes | 0 |
| Later fallout | 0 |
| CI on the merge commit | [Passed](https://github.com/paulhondola/groundly/actions/runs/53121010292) |

Where the time went:

| Part | Minutes |
| --- | ---: |
| Writing, checking and correcting the plan | 28 |
| Waiting for Paul, four times | 394 |
| Waiting for a free slot after his answer, twice | 287 |
| Tasks 1 to 5 | 93 |
| CI before landing | 134 |
| Five reviews | 62 |
| Three rounds of fixes | 34 |
| Three merges of `main` with conflicts | 55 |
| Landing | 33 |

Paul's check-in answer: "Nothing".

## What Worked

- **The plan checks.** They found eight defects and one gap in the spec before any code was written. One was a late reply that could close the wrong dialog.
- **Small tasks with real tests.** No task was redone. The live check in Task 5 found no fault that needed code.
- **The first review.** It found three bugs and a missing security test. One bug hid the running preparation in the Share dialog.
- **Merges lost nothing.** Two of the three conflicts were only in the built page. The third also had one row of a document.
- **Chance failures were examined, not just rerun.** Two got a reproduced cause (#219, #232), and #217 says plainly that its cause isn't proven.

## What Didn't

**1. A small layout bug waited 3 h 37 min for permission to fix it.** Origin: `servo`.

- The third review, at 03:45, found that a long path makes the phone page scroll sideways. The two allowed rounds were used up, so the card was parked until 07:22. The fix is one CSS class and took 5 minutes.
- The reviewer had marked it as a bug this PR adds. Servo forbids deferring those, so Paul could only say "fix it" or waive it.
- `mineru-engine` stopped for the same reason this morning, for 2 h 2 min. Its two open blockers were added bugs too.

**2. Both later fix rounds were for bugs in the code since Task 3.** Origin: `implementer`, missed by `plan` and `reviewer`.

- **Refusal out of view (round 2):** after a refused import, the cause can appear below the visible part of the dialog. The first usability review looked at a refused dialog and didn't report it.
- **Long path (round 3):** the import form stands in a dialog, on the empty page and in the phone's empty list. Only the dialog wraps long text, and `28a8bcaf` added the form without its own wrapping.
  - The plan asks for "never wider than 375 px" in the dialog, but not for the form in the phone's list.
  - The first usability review tried a path of 180 characters and wrote that it wraps. It names the import dialog, not the list. The second looked at the phone's list and reported no sideways scrolling.
- Had the first review found both, one round of fixes could have been enough.

**3. The finished PR waited 2 h 27 min for two limits that the plan already listed.** Origin: the coordinator.

- These are the names that differ only in case, and the refusals that name terminal options. Both were in the plan at 18:19 and were saved as known gaps only at 08:34.
- The requirements reviewer pointed out both in time: at 03:13 that no decision of Paul's on the names was recorded, and at 03:45 that the other limit was recorded nowhere. Both went to #198 instead of to Paul.
- At 03:45 the card was parked with a question about the third round only. Asked together, the two limits would probably have cost no extra wait.
- Servo PR 22 now asks about limits right after the plan is bound, and PR 23 asks only about what is worse than today. Neither was in place when this plan was bound. Neither says what to do when a reviewer finds a limit without a decision.

**4. Two waits for a slot took 4 h 47 min.** Origin: parking, as in `replace-safety`.

- The longer one, 4 h 9 min, followed a question asked at 20:05, when CI was green and the review could have started.
- Servo PR 21 lets CI and review go on while a known gap is open. It merged at 23:41, so this wait should not come back in this form.

**5. Four CI runs failed by chance, not three.** Origin: existing tests.

| Commit | Failed | Issue |
| --- | --- | --- |
| `03054f2f` | Three sign-in checks, over their 5 s limit | #217 |
| `2186da9e` | `test_failed_files_say_so_when_the_job_cannot_be_read` | #219 |
| `7939c690` | The same test again | #219 |
| `ecbd1ffa` | `test_study_next_counts_only_the_questions_a_test_draws`, after it had passed | #232 |

- Three passed on the rerun. The second was never rerun: `main` was being merged by then, and the run notes don't mention it.
- #230 repeats #214, which was filed seven hours earlier. PR 233 fixed it, and that fix is in the merged code.

**6. After a rerun, Servo contradicted itself twice.** Origin: `servo`.

- `servo ci --once` said "review", because the quick jobs of the rerun had passed. `servo prepare review` refused, because the run still stood at "fix-ci" from the first attempt.
- The cause is in the code: `prepare` allows the early review only from step `ci`.
- The reviews started 11 and 13 minutes later than they could have.

**7. Built page files cost a full merge step each time.** Origin: `servo`'s process.

- All three merges before landing conflicted in the committed page build. For two of them it was the only conflict.
- Each time a worker rebuilt the page and ran about 950 to 1,400 tests, which CI then ran again. The two build-only merges took 12 and 26 minutes.

**8. `servo review` refused three reports for their shape.** Origin: the coordinator for two, `servo` for one.

- `mergeBase` and `coverage` were wrong in the first report. It cost 10 seconds.
- Later, advice with `breaks: null` was refused. The protocol requires `breaks` only for blockers, so null is a natural way to say "none given". `mineru-engine` hit the same refusal.

## Was the third full review worth it?

It read a merge in which only built page files conflicted. The review before it had left no blocker open.

| | Second full review | Third full review |
| --- | --- | --- |
| Time | 10 min | 13 min |
| New blockers | 1, a real bug | 0. The one it lists was already deferred |
| New advice | 17 entries | 18 entries, several of them repeats |
| Worth keeping | The bug, and the case-only names | The bundle date without a year, and a measured cause for the double press on Retry |

Two of the ten roles would have run after any change. The other eight cost tokens, but hardly any time, because they run side by side. The second full review paid for itself and the third didn't. One case isn't enough to change the rule, so this goes on the watch list.

Before landing, `servo update` always asks for all ten again, even after a merge without conflicts. During landing, a resolved conflict needs only three. The Phase 6b and 7 retros had already asked for fewer reviewers after a fix round. Servo does that now, but not after a merge.

## Reviewer Scorecard

Counted once per problem and role, over all five reviews. Later reports carry earlier findings along, so their raw counts are higher. I checked a sample of the findings in the merged code, and the blockers against their fix commits. I didn't repeat the mutation tests or the browser timings.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 3 | 0 | 0 | 0 | One blocker. The case-only names and the missing year came later |
| `architecture` | 3 | 0 | 0 | 0 | Rules and a spec that no longer match |
| `security` | 1 | 0 | 0 | 0 | Quoted text of ignored files travels without a notice. Reported in four reviews |
| `simplicity` | 10 | 0 | 0 | 0 | All small, most repeated in each full review |
| `testing` | 11 | 0 | 0 | 0 | One blocker: nothing proved that a bundle's ID can't be guessed |
| `reliability` | 1 | 0 | 0 | 0 | A double press on Retry cancels the import |
| `performance` | 1 | 0 | 0 | 0 | A prepared bundle takes more disk than the run note said |
| `requirements` | 3 | 0 | 0 | 0 | One deferred blocker, already known from Task 1 |
| `grounding` | 2 | 0 | 0 | 0 | Led to the sentence about quoted passages that Paul asked for |
| `usability` | 10 | 0 | 2 | 0 | Four blockers. The first review missed the refusal out of view, and the first two missed the long path |

## Layer 3 Skill Audit

The audit covers 34 dispatches: 70 verified, 4 `not_applicable_claimed`, 0 unverified claims, 0 required skills missed and 0 transcripts unavailable. Its summary leaves out 17 `missed_recommended` entries.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_62bec47a922b` (Task 1) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: only generated API types changed under `apps/ui` |
| `ctx_2be515af4336` (Task 5) | `superpowers:test-driven-development`, `modern-web-guidance` | `not_applicable_claimed` | Right: a live check, no code changed |
| `ctx_ad2f5919fbc2`, `ctx_9808ff002134`, `ctx_6d2ef95e0edc` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_7afb57c7cfbe`, `ctx_d8855829a404`, `ctx_cfe745af8227` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_d0be769e04f2`, `ctx_4d457eef3362`, `ctx_224d895fba4f`, `ctx_1ea2bc464aa3` (requirements) | `mattpocock:code-review` | `missed_recommended` | Optional |
| `ctx_4d47c4246594` (usability) | `review-animations` | `missed_recommended` | Optional: the fix it read changed no animation |

**Gaps in the evidence:**

- 29 of 63 dispatches aren't in the audit: 2 planner follow-ups, 6 plan checks, 3 merge workers, 4 fixer follow-ups and 14 reviewers.
- The audit couldn't tie the claims of the four fix commits to one dispatch each. The claims themselves are in the commits.
- Session search was cut at 20 hits, and Orca's worker discovery returned 0 workers.
- I couldn't open the coordinator's combined review files: reading them hung. The run history holds the same accepted reports, and I used those.
- The history doesn't hold the wording of the questions to Paul, so I can't say whether each one said what happens today.

## Did the last retrospective's changes help?

- **Its four proposals are in Servo PR 23,** merged at 11:11 today. That was too late for this run, except for the audit. The audit now lists no dispatch twice.
- **Accepted limits in the plan:** the plan had the list, but the coordinator saved only some of its entries as known gaps (item 3).
- **A chance failure filed at once:** better. Each got an issue on the same day, and one got two.
- Nothing to remove.

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs Paul's approval, and none may land during a delivery. I searched the earlier retros, and none proposed any of these.

**Tier 1 (`~/Developer/servo`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Use the one extra review round without asking when every open blocker is an added bug and the fixer has confirmed it. Ask when one is disputed, or when blockers are still open after that round. Paul loses the choice to waive at that point | `src/core/run.ts` with a test, plus `servo-deliver` | Here and in `mineru-engine`: 5 h 39 min of waiting together |
| Allow the early review while the rerun of a failed CI run is working and its quick jobs have passed | `src/core/prepare.ts` with a test | Twice in this run, 24 minutes |
| `servo review` reads `breaks: null` in advice as "not given" | `src/core/review.ts` with a test | Here and in `mineru-engine` |
| When only generated files conflict, the merge worker rebuilds them and checks the build, and leaves the wider tests to CI | `prompts/merge-resolver.md` | Two of three merges in this run |

**Tier 2 (`groundly`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Fix the two browser tests in #219 and #232. Both issues already describe the cause and the fix | Tests | Three failed CI runs in this PR |

Both issues carry the `bug` label, so Servo's small fixes can pick them up without a plan. #217 first needs someone to find out what takes the time.

## Watch / Check Next Time

- `servo watch add "After a review without open blockers, a merge of main in which only generated files conflict starts all ten reviewers again" --repo servo --area src/core/land.ts`
- `servo watch add "A reviewer said that a limit has no owner decision, and it was filed for later instead of asked with the open question" --repo servo --area skills/servo-deliver`
- `servo watch add "A component is used in several places, but the plan asks for the phone-width check in only one of them" --repo servo --area prompts/planner.md`
- `servo watch add "A test that fails by chance was filed again while an open issue already described it" --repo servo --area prompts/merge-resolver.md`
- `servo watch remove w-21ffe73f`: Servo PR 23 covers it.
- Leave `w-fb851ea6`. The audit found this planner's session, but PR 23 didn't change that lookup.
- Leave `w-c8d8bb6b`. A reviewer again found that a screen reader says nothing after "Show what it holds", but that is a missing message, not proof of the VoiceOver question.
- Leave `w-5ba257bb` until a run's history shows Servo's own check of `main` after a merge. CI on this merge commit passed, but I read that myself.
- Leave the other entries as they are.

Check next time:

- Did the limits asked right after the plan was bound remove the wait at the end?
- Did a card still wait hours for a slot after an answer?

## Open Review Advice Triage

Everything open is in #198, unless another issue is named.

**`fix-now`**

- Close #230 as a duplicate of #214, which is fixed.
- Say in the Share dialog that quoted passages of ignored or removed files travel too. A student who ignored a private file gets no notice today. The export itself follows the spec, so this is only the wording. Paul can decide it together with item 57.

**`next-phase`**

- Keep a double press on Retry from cancelling the import.
- Show the year of an old bundle, and no "Invalid Date".
- Offer no replacement when the name differs only in case.
- Word refusals for the page, without terminal options.
- The missing tests, in one change. Start with the double press on Import and Download, and the late reply to "Show what it holds", because no test guards them now.
- The exception for imports in `grounding-and-privacy.md`, and the two additions to the architecture spec, in the next spec PR.
- The messages for screen readers, and the focus after Cancel.
- The course's name beside equal titles, the path lost on the wide empty page, and the 10 minutes during sleep.
- Pin the actions that build the wheel (#231) before the first upload.

**`skip`**

- The small cuts, the shared test helper and "0 questions, with their answers", unless someone edits those lines anyway.
