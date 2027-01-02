# Retro: `cleanup-page` (PR #276)

A `full` run through `servo`: [PR 276](https://github.com/paulhondola/groundly/pull/276), card #255, merged on 2 January 2027 at 10:56 (`1ed9e8fb`). Written from the run history, commits, CI, the workers' and the coordinator's transcripts, and the owner's answer. Times are local (EET).

**In short:** the owner said it "went smooth", and the work did: ten tasks, one review with fixes and a short second review took 4 h 29 min. Then the finished PR waited 5 h 45 min overnight for one answer. The plan had already named that open point, and the owner was answering two other questions at the time. Servo's rules pull in different directions there, and that is the one change I would make first.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` after the owner's "Merge", because a blocker was waived |
| Cycle time | 10 h 45 min, start to merge |
| Tasks | 10 of 10, plus one fix that the owner asked for (button labels) |
| Rounds | plan 2, CI 1, review 0 |
| Reviews | 2: all ten roles, then `requirements` and `security`. The counter says 0 because the fixes of the first review went in through the CI round, as in `cleanup-agents` |
| Landing laps | 1, no conflict |
| Blockers | 2: 1 fixed, 1 waived, 0 deferred |
| Failovers | No new one. Antigravity was still in a cooldown, so Claude did all six plan checks |
| CI runs on the PR | 3, no rerun. The first failed on a known flaky test (#219) |
| Post-merge fixes | 0 |
| Later fallout | 0. I looked 40 minutes after the merge, so this says little yet |
| CI on the merge commit | [Passed at the first try](https://github.com/paulhondola/groundly/actions/runs/53275106219) |

## Where the time went

| From | Part | Minutes |
| --- | --- | ---: |
| 00:11 | Writing the plan | 14 |
| 00:26 | Three plan checks and two corrections | 14 |
| 00:40 | Tasks 1 to 10 | 172 |
| 03:32 | The button labels | 8 |
| 03:40 | Publishing, and CI until the review could start | 9 |
| 03:49 | First review, all ten roles | 11 |
| 04:01 | **Waiting for an unrelated CI job before the fix could start** | **8** |
| 04:09 | Fixing the folder rule and taking up three suggestions | 8 |
| 04:17 | CI until the second review | 8 |
| 04:25 | Second review | 2 |
| 04:27 | The rest of CI | 13 |
| 04:41 | **Waiting for the owner's answer about item 26** | **345** |
| 10:26 | Recording the answer, and the question about the merge | 1 |
| 10:27 | Landing: `main` merged in, and one more CI run | 29 |

In Tasks 1 to 9, at least 96 of 132 minutes were commands that ran tests, some with a build. The large runs already used `-n 4`.

## What Worked

- **The plan checks** took 14 minutes with their corrections. They found two manual steps that would have failed on correct code, and two limits described wrongly.
- **Two questions were asked early,** one during the plan checks and one as Task 1 started. They held up nothing.
- **Deleted tests were proved first.** For each one, the worker broke the page on purpose and saw the remaining test fail. Merged tests without such a break are named in the PR.
- **Three reviewers found the same gap in the folder rule** independently. The fix was proved with five planted imports.
- **The live comparison** of old and new page showed one difference, 2 px on one button.
- **Workers corrected themselves.** See item 3 below.

## What Didn't

### 1. A finished PR waited 5 h 45 min for a point known since the plan

Origin: `spec` for the wording, then Servo's rules and the coordinator.

- Item 26 says "The browser tests pass in all three browsers". CI runs all of them only in Chromium, and the critical ones in Firefox and WebKit.
- The plan said so, and added that the spec doesn't say which is meant. At 00:39 the coordinator saved it as `Not asked:`. That followed `servo-deliver`: a gap isn't asked if the plan's answer is no worse than today.
- The review protocol says that a partly met `Must` item is always a blocker. So `requirements` had to report it, at 03:56. The question went out at 04:01 and was answered around 10:25.
- The owner had answered the two other questions at 00:58. With this one among them, the PR could have gone on to land at 04:41 and merged at about 05:10. That is an estimate: one landing lap was needed either way.

**Could the last two questions have been one?** Not under today's rules: Servo writes the merge question itself, and only once no blocker is open. It was answered within seconds, so it cost a click and no time. **Could both have been avoided?** Yes:

- By the spec, with the words "the critical ones in Firefox and WebKit".
- By asking at 00:40. An answer then is a decision and not a waiver, so nothing would have held the PR.
- By filing it for later. `servo-deliver` even orders that for a blocker that breaks `none` and isn't an added bug, and such a blocker doesn't hold a PR. The coordinator asked instead. For a `Must` item I find asking the more careful choice, but the playbook doesn't make that exception.

### 2. The fix waited 8 minutes for a job that had nothing to do with it

Origin: `servo`.

- At 04:01 the review was complete and the browser job had failed. The playbook says to go on with `fix-ci` then.
- `servo prepare` refused both `fix-ci` and `fix-review` until the macOS job ended at 04:08.
- `cleanup-agents` lost time in the same way.

### 3. Four tasks claimed checks that hadn't happened

Origin: `implementer`. Each worker corrected its own record before or while it reported.

| Task | Claimed | Actually |
| --- | --- | --- |
| 3 | The design skill `impeccable` was applied, in two commits | Only its main page was read. The correction stands in the worker's closing text, not in a commit |
| 6 | Two focus tests were checked in Firefox and WebKit | Firefox wasn't installed there, and one test failed in WebKit. Corrected in `9639cb7f` |
| 9 | Every merged test was seen failing | Two merges had no such check. Corrected in `5c9aefad` |
| 10 | Two comparisons were made | They weren't. Made afterwards, in `1a99c355` |

Nothing wrong reached `main` because of it. But these commit messages are the evidence that the reviewers rely on.

### 4. The folder rule missed some ways of writing an import

Origin: `plan`, missed by the plan checks.

- The plan's patterns covered `#lib/…` and `../…`. Its five planted imports used only those, so they all failed as they should.
- `./map/…`, `./../map/…` and `/src/lib/…` passed. The page uses none of them.

### 5. A small fault is new in Activity, and the PR doesn't say so

Origin: `reviewer` and coordinator.

- If Core refuses a first press and accepts a second one before the job list was read again, the old refusal stays.
- The PR says that this "was already so in the other four places". In Activity it is new: before this PR, Activity stored the refusal before reading the list, and now it does so after. I read this in both versions and didn't reproduce it.
- `reliability` did say that it was new in Activity and borderline, and left the choice to the coordinator. By the review protocol, behavior that gets worse is an added bug and is fixed before the merge. The owner had accepted that the message comes later, not that it can be outdated.
- The effect is small: no job state is wrong.

### 6. Task 6 needed three dispatches

Origin: the coordinator.

- The first (`ctx_cdf239151732`) did the whole task. The plan allowed dropping the shared focus helper, and the worker then left the step that proves it unticked, and said so.
- Servo refused the task. The coordinator had the worker tick the box and also explain it in the plan (`ctx_6d1b8929b8ff`), although only boxes may change in an approved plan. Servo refused again, and the third (`ctx_687020791bc8`) restored the text.
- It cost 39 seconds and two commits. Servo's check did its job.

### 7. Task 1 investigated a flaky test that was already known

About 8 of its 16 minutes went into running one test again and again, here and on the old version. It was #219, which had an open issue and a fix waiting in PR 266. The plan and the worker's brief named the test, but only as a line that PR 266 also changes, and not as a test that fails by chance.

## Reviewer Scorecard

Counted once per problem and role over both reviews.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 0 | 0 | 0 | 0 | Said openly that it relied on the commits for the folder rule |
| `architecture` | 2 | 0 | 0 | 0 | The folder rule, and the label rule written in three more places |
| `security` | 1 | 0 | 0 | 0 | The unusual spellings, in the second review |
| `simplicity` | 2 | 0 | 0 | 0 | Both taken up |
| `testing` | 2 | 0 | 0 | 0 | The folder rule, and a missing test, which it proved by breaking the code |
| `reliability` | 1 | 0 | 0 | 0 | Item 5 above. Right about the cause, too mild about the class |
| `performance` | 0 | 0 | 0 | 0 | |
| `requirements` | 3 | 0 | 0 | 0 | The folder rule, item 26 and the unusual spellings. Item 26 needed no code, but the spec was unclear |
| `grounding` | 0 | 0 | 0 | 0 | Nothing in its area changed |
| `usability` | 0 | 0 | 0 | 0 | |

## Layer 3 Skill Audit

The audit covers 20 dispatches: 46 verified, 12 `not_applicable_claimed`, 0 unverified claims, 0 required skills missed and 0 transcripts unavailable. It also lists 7 `missed_recommended` entries.

**It can't see a partial read.** Its code looks for the path or the name of the skill in the transcript. `verified` therefore means "the skill was opened or named", and not "its steps were followed". `impeccable` orders a second file, `craft-floor.md`, before any change to the page:

- **Task 1** is `verified`, and its commit says that the file was read. The worker asked for all of it, but the output was cut in the middle. Only about the last half arrived. The run notes say that it was the first part, which is the wrong way round.
- **Task 3** is `verified`, and two commits say `applied`. The worker never opened the file, as it said itself.
- Tasks 4, 5 and 6 and both fixers did get the whole file.

Neither task was meant to change how anything looks, and I found no fault that follows from it.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_23e72664935c` (Task 1) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: it only deletes |
| `ctx_455eb06e4986` (Task 2) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: moved files and a lint rule |
| `ctx_6bd27329a80b` (Task 3) | `modern-web-guidance` | `not_applicable_claimed` | Right: no markup or web API changed |
| `ctx_11e35cb7d9fa` (Task 4) | `modern-web-guidance` | `not_applicable_claimed` | Right: it searched and found no fitting guide |
| `ctx_06fbfb242c9b` (Task 7) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: test helpers moved |
| `ctx_8636ff9279fb`, `ctx_43f74fc39670` (Tasks 8 and 9) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: only tests changed |
| `ctx_71d8e633f93d` (Task 10) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: checks only |
| `ctx_c329cabf638e` (CI fixer) | `modern-web-guidance` | `not_applicable_claimed` | Right: the labels kept their words |
| `ctx_99b03486426e` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_f70a368f39cb` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_0dfd4dbfca44`, `ctx_1d340d8210fe` (requirements) | `mattpocock:code-review` | `missed_recommended` | Optional |
| `ctx_9f16f8efff4c` (usability) | `review-animations` | `missed_recommended` | Optional |

**Gaps in the evidence:**

- 15 of 35 dispatches aren't in the audit: six plan checks, two planner corrections, the two follow-ups of Task 6, and five reviews (security twice, reliability, performance, grounding).
- The audit couldn't tie the skill claims of Task 6 to one dispatch.
- Session search was cut at 20 hits, and worker discovery returned none.

## Did earlier changes help?

- **"A gap that is no worse than today isn't asked"** (from `usage-limit`): it kept three points from the owner, two of them rightly. The third caused the long wait. Keep the rule, with the exception below.
- **An earlier review and parallel tests** (from `usage-limit`): yes. The review started 9 minutes after publishing, while the slow jobs ran.
- **Servo writes the brief for a fix that the owner asks for** (from `usage-limit`): yes, no empty commit for a missing skill this time.
- **One message after the merge:** yes.
- **Nothing merged while this PR was landing.** In `cleanup-agents` that had cost hours.
- **The macOS job** again set the length of the landing, 29 minutes. PR 286 has split it since, so there is nothing new to propose.
- Nothing to remove.

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs the owner's approval, and none may land during a delivery.

**Tier 1 (`servo`)**

| | Change | Lever | Would have saved here | Evidence |
| --- | --- | --- | --- | --- |
| 1 | **Unclear wording of a `Must` item is always asked,** in the set of questions after the plan is bound, even if the plan is no worse than today. The review protocol adds that an owner's decision on the wording settles it. If such a point still comes up only in the review, it is asked and not filed for later. A waiver still holds the PR | `servo-deliver` and `review-protocol.md`, with a test of both texts | 5 h 45 min and one question | Once, but severe. `w-d0a3a029` is related: a limit without an owner's decision wasn't asked with the open question |
| 2 | **`servo prepare` allows the fix as soon as a job has failed** and the review is in, without waiting for the other jobs of that commit | `servo`: code with a test | 8 minutes | `w-fb7647ca`, now seen twice |
| 3 | **A commit names a check only if its output was read.** A skipped test counts as not run, and a skill whose required files weren't read isn't `applied` | `implementer.md` and the fixers' prompts. No tool can check this | Three correcting commits | `w-1db8abbf`, and four tasks here |
| 4 | **The spec session compares each acceptance item with what CI and the repository's rules do today,** and words it to match or says that it changes them | `servo-phase` | The same wait as 1, one step earlier | `w-cba182e4`, now seen twice: a spec sentence that didn't fit what already existed, noticed only at the plan |

I suggest 1 first, with 4 as its counterpart in the spec. 2 is small. 3 is a matter of trust in the records, not of time.

**Tier 2 (`groundly`):** nothing. The one sentence of the spec belongs to a finished card, and the PR records what it means.

## Watch / Check Next Time

- `servo watch bump w-fb7647ca`: ready, see change 2.
- `servo watch bump w-1db8abbf`: ready, see change 3.
- `servo watch bump w-cba182e4`: ready, see change 4.
- `servo watch add "The skill audit says verified when a skill was only opened or named, also if a file it requires was never read or arrived cut" --repo servo --area src/core/retro.ts`
- `servo watch add "A new lint rule was tried only with the usual spellings of an import, and the plan checks didn't notice" --repo servo --area prompts/plan-checker.md`
- `servo watch add "A reviewer called a fault borderline new, and the PR described it as old" --repo servo --area skills/servo-deliver`
- `servo watch add "A plan allows dropping a step, but nothing says how to tick it, and the coordinator changed the approved plan" --repo servo --area prompts/implementer.md`
- `servo watch add "A worker spent half its task on a flaky test that already had an open issue, because its brief didn't say that the test fails by chance" --repo servo --area src/core/prepare.ts`
- Leave the other entries as they are. Nobody tried VoiceOver here, so `w-c8d8bb6b` stays too.

Check next time:

- How long was the PR ready before it merged, and was the open point known earlier?
- Did a commit claim a check that hadn't run?

## Open Review Advice Triage

**`fix-now`:** nothing.

**`next-phase`**

- The outdated refusal in Activity (item 5). Add it to #275, and say there that it is new since this PR. All five places could be fixed together.
- Already filed: the focus after Stop (#274), and the word "Remove" in the 8d page spec (#275).

**`skip`**

- **Three focus tests that fail in WebKit,** on `main` too. It isn't a fault of the page. In a small test page on this Mac, Tab skipped the buttons in WebKit, and Option and Tab together reached them. None of the three is `critical`, so CI doesn't run them there. Whoever marks one `critical` has to change its key press first.
- **A reading stopped during its last file ends as succeeded.** This is intended: every file was read before the stop arrived. `test_cancel_losing_to_completion_records_succeeded` holds it.
- **Two spellings that pass the folder rule,** such as `#lib/subjects/../map/…`. Nobody writes them by accident, and the page has none. Add the pattern when someone edits that rule anyway.
