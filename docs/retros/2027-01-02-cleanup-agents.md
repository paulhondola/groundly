# Retro: `cleanup-agents` (PR #266)

A `full` run through `servo`: [PR 266](https://github.com/paulhondola/groundly/pull/266), card #249, merged on 2 January 2027 at 03:53 (`2ef095e1`). Written from the run history, the card's questions, commits, CI and chat transcripts. Times are local (EET).

**In short:** the work itself took 3 h 35 min, from the plan to the second review. The merge then took 5 h 37 min. At 00:25 the PR had passed CI and review and could have merged, but another of Servo's chats had merged PR 263 while this PR held the merge lock. That forced one more CI run, and two tests that fail by chance stretched it to 03:53. Paul got three questions before the merge and one message with two after it. A rule could have answered two of the three.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` |
| Cycle time | 9 h 12 min, start to merge |
| Tasks | 10 of 10 |
| Rounds | plan 2, CI 1, review 0 (the one blocker was fixed in the CI round) |
| Reviews | 3: all ten roles, then three roles twice |
| Landing laps | 3, one with a conflict |
| Blockers | 1, fixed. 0 waived, 0 deferred |
| Failovers | No new one. Antigravity was still in a cooldown, so Claude did all six plan checks |
| CI runs | 6, with 3 reruns of a failed job |
| Post-merge fixes | 0 |
| Later fallout | 0 |
| CI on the merge commit | [Passed at the first try](https://github.com/paulhondola/groundly/actions/runs/53232215838) |

## Where the time went

The parts follow each other and add up to the whole run. Work that ran beside them is named in the text. The times come from the history file, the card's events and GitHub, rounded to minutes.

| From | Part | Minutes |
| --- | --- | ---: |
| 18:41 | Writing the plan | 11 |
| 18:52 | Three plan checks and two corrections | 11 |
| 19:03 | Tasks 1 to 10 | 110 |
| 20:53 | Publishing and the first CI run, until `main` moved (PR 262) | 10 |
| 21:02 | Resolving the conflict with PR 262 | 8 |
| 21:10 | Second CI run, until the review could start | 12 |
| 21:22 | First review, all ten roles | 12 |
| 21:34 | Waiting for the browser job's rerun (#219) | 7 |
| 21:41 | Finding the cause, and two test fixes | 8 |
| 21:50 | Third CI run | 21 |
| 22:11 | Second review | 5 |
| 22:16 | **Waiting for the merge lock** | **89** |
| 23:45 | Resolving the conflict with `main` | 6 |
| 23:51 | Fourth CI run | 30 |
| 00:21 | Review of the resolved conflicts | 4 |
| 00:25 | Fifth CI run, after PR 263 had merged | 28 |
| 00:52 | Rerun of its macOS job, which failed again (#269) | 30 |
| 01:22 | **A failed job that nobody noticed, and preparing the question** | **21** |
| 01:43 | **The question about #269 was open** | **94** |
| 03:17 | Sixth CI run, with the fix from PR 273 | 32 |
| 03:49 | Rerun of one job (#277), then the merge | 5 |

By kind: CI that nothing else ran beside took about 175 minutes, or a third of the run. Tasks took 110, waiting for other PRs to merge 89, and open questions about 95.

**The 89 minutes at the merge lock:** about 15 behind `backup-restore` (PR 244), 70 behind `cleanup-tooling` (PR 265), and 4 until this card's next try. About 30 of the 70 came from PR 268, see cause 1. All of it was time in which this PR was ready.

## What Didn't

### 1. A merge past the lock cost about 3 h 29 min

Origin: the coordinator of another piece of work, and Servo, which doesn't stop it.

- This PR took the merge lock at 23:45. PR 263 was merged at 23:53 with `gh pr merge`, by the chat that prepared the last retrospective's improvements.
- It did so at the owner's word, given on the assumption that nothing else was running. The chat didn't say first that this PR was landing, or what the merge would cost it. Servo's playbook forbids that command, so a rule alone wasn't enough.
- CI on `e448fca3` passed at 00:20 and the review was clean at 00:24. PR 263 was the only new merge on `main`. **Without it, this PR would have merged at about 00:25.** That is an estimate, but no other step was left.
- It happened three times that night. PR 268 was merged by hand at 23:00 while `cleanup-tooling` was landing. That gave `cleanup-tooling` a second CI run of about 30 minutes, and this card waited behind it. PR 203 was merged at 00:57, again during this PR's turn.

### 2. Cards waited for each other in a circle

Origin: Servo's scheduling.

- This PR held the merge lock and failed on #269.
- The fix for #269 couldn't start, because Servo allows one run of small fixes at a time. That run was PR 271, for another test.
- PR 271 was ready at 00:33, and waited for the merge lock that this PR held.
- The circle opened at 01:43, when this card was set aside and gave up the lock. PR 271 merged at 01:56.
- Asking the question added more delay: Servo starts no small fix for 30 minutes after a card asks something. The fix of #269 was picked at 02:21, opened as PR 273 at 02:49 and merged at 03:17.

So the 94 minutes weren't all spent waiting for Paul. From 02:21 the fix was being made, and when Paul answered at 03:17 it was about to merge. An earlier answer would have helped only if it had come before 02:21.

### 3. A failed job went unnoticed for 20 minutes

Origin: `servo`, then the coordinator.

- At 00:53, while the macOS job ran again, `servo ci --once` said `review` and `servo status` said `ci`. The review was long done.
- The coordinator's script sets a wake-up only for `pending`, so none was set. It told Paul that it would wake by 01:10 at the latest.
- The job failed at 01:22. The chat of PR 271 noticed at 01:41 that this PR had stalled, and told it.
- The cause is still in Servo: the check for an early review doesn't look at whether the PR is already landing.

### 4. The macOS job sets the length of every CI run

Origin: this repository.

- Until PR 244 merged, `macos` took 18 to 19 minutes, about as long as `workspace`. Since then it takes 27 to 29.
- The tests that kill a backup at random moments take about 10 of them.
- This card waited for that longer job four times. I estimate 40 minutes in all.
- A rerun of the one failed job took as long as a whole new CI run.

### 5. The plan's new test missed a security check

Origin: `plan`, found by the testing review.

- The test that Task 1 ordered only connects to this computer's own address. A service open to the whole network would have passed it too.
- It was the only blocker. Fixing it took part of the 8 minutes at 21:41.

### What could have run at the same time, or not at all

- **Not at all:** the fifth and sixth CI run with their reruns, the unnoticed failure and the question about #269, if PR 263 had waited its turn.
- **At the same time:** the review of the resolved conflicts beside the fourth CI run (4 minutes), and the missing loopback test beside the browser rerun (up to 7).
- **Shorter:** Tasks 2 and 7 took 60 of the 110 minutes, mostly for running tests, and three of their commands hit the 10-minute limit. There are two reasons:
  - The tests ran without parallel workers. `AGENTS.md` has said how to run these folders in parallel since PR 263.
  - In Task 2 the Mac was overloaded, with a load average of 146, while another delivery was testing too. The same 138 tests took 5 min 22 s before the change and 11 min 33 s after it. The worker suspected a hang, and the tests passed. Five deliveries with parallel tests could make this worse.
- **No change needed:** the coordinator reached its own usage limit at 21:54 and went on at 22:10. CI ran until 22:09, so this cost at most the 5 minutes of the second review.

## Which questions were asked

Paul's check-in answer: "Took very long and asked many questions".

| | Asked, answered | Waited | Answer | Could a rule have answered it? |
| --- | --- | ---: | --- | --- |
| 1. May Groundly stop upgrading trace files last written before 14 December 2026? | 19:02, 19:03 | 12 s | Yes, as recommended | **The spec could have.** The approved finding AG-4 orders the removal and says that such a file stores no more traces. It didn't say what Settings then stops showing. Under today's rule, asking was right |
| 2. May I fix the browser test of #219 in this PR? | 21:45, 21:46 | 38 s | Yes, as recommended | **Yes.** A known test that fails by chance, a fix in the test only, and proof that this PR didn't cause it |
| 3. The backup test of #269 blocks this PR. What should happen? | 01:43, 03:17 | 94 min | Fix it here, as recommended | **Yes.** The same kind as question 2, with the same answer. The scheduled fix made the answer unnecessary |
| 4. Run a retrospective? | 04:23, 10:25 | 6 h | Yes | Needed for a card. Asked after the merge, so it held up nothing |
| 5. What was annoying or needed your hand? | 04:23, 10:25 | 6 h | See above | In the same message as 4, as agreed after `usage-limit` |

**Why it felt like more.** This is my reading, Paul didn't say it. From the start of this run to its merge, I count about 25 different questions from all of Servo's chats, and only three came from this card. After four small fixes that night, Servo also asked whether to run a retrospective and what was annoying. All four times the answer to the first was "No". With five deliveries at once, this grows.

## What Worked

- **The plan checks.** They found five defects in 11 minutes, corrections included. One was a new test that could have failed on correct code.
- **Question 1 was asked while Task 1 ran,** and held up nothing.
- **The testing review** found that no test showed that the bridge and the sandbox accept connections only from this computer. The code was right, and the new test now guards it.
- **Every deleted or merged test was proved first** by breaking the behavior on purpose. I found no fault since the merge that points to this card.
- **#219 stayed fixed.** The browser job passed in all four CI runs after it.
- **The chats looked out for each other.** Without the message from PR 271's chat, this PR would have stood still for longer.

## Tests that failed by chance

None of the three was written or changed by this card before it failed.

| Test | Failed here | Cost | Now |
| --- | --- | --- | --- |
| #219, browser | Twice | 15 minutes and question 2 | Fixed in this PR |
| #269, killing a backup | Twice | Most of the time from 00:52 to 03:17, and question 3 | Fixed in PR 273 |
| #277, files of a backup | Once | 5 minutes | Closed by PR 279 |

## Reviewer Scorecard

Counted once per problem and role over the three reviews. I checked each finding against the code or the PR text.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 0 | 0 | 0 | 0 | Two reviews, nothing found |
| `architecture` | 0 | 0 | 0 | 0 | |
| `security` | 0 | 0 | 0 | 0 | Checked the loopback bind in the code, which was right |
| `simplicity` | 1 | 0 | 0 | 0 | The launch helper, still open |
| `testing` | 1 | 0 | 0 | 0 | The one blocker |
| `reliability` | 0 | 0 | 0 | 0 | |
| `performance` | 0 | 0 | 0 | 0 | |
| `requirements` | 2 | 0 | 0 | 0 | A line of 102 characters, and outdated text in the PR. Both are corrected |
| `grounding` | 0 | 0 | 0 | 0 | Nothing in its area changed |
| `usability` | 0 | 0 | 0 | 0 | No page, command or contract changed |

## Layer 3 Skill Audit

The audit covers 22 dispatches: 38 verified, 2 `not_applicable_claimed`, 0 unverified claims, 0 required skills missed and 0 transcripts unavailable. It also lists 9 `missed_recommended` entries.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_0b4753fd2bcf` (Task 8) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: comments and line breaks |
| `ctx_c261b0d71723` (Task 10) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: checks only |
| `ctx_e7f3b80bd571`, `ctx_d38c5e92a9ee` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_a43e45db4afa` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_0ceacf88a46c`, `ctx_6112b1199f3b`, `ctx_75a44db8672b` (requirements) | `mattpocock:code-review` | `missed_recommended` | Optional |

**Gaps in the evidence:**

- 20 of 42 dispatches aren't in the audit: 2 planner corrections, 6 plan checks, 2 follow-ups in Tasks 6 and 7, 2 merge resolvers, 2 follow-ups of the CI fixer, and 6 reviewers (security twice, reliability, performance, grounding, usability).
- The audit couldn't tie the skill claims of `83634c4c`, `5b5f7010` and `1e059efd` to one dispatch.
- Session search was cut at 20 hits, and worker discovery returned none.
- Servo itself changed during the run: its PRs 25 and 26 came into use at 23:54.

## Did the last retrospective's changes help?

- **One message after the merge:** yes. Two questions in one message, against five in four messages last time.
- **Flaky tests are fixed before new cards:** yes, PR 273 came from it. The limit of one fix run held it back.
- **A test that failed once gets an issue the same day:** yes, #277.
- **An earlier review, and parallel test folders:** too late for this card. Both are in PR 263, whose merge also caused the extra CI run.
- Nothing to remove.

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs Paul's approval, and none may land during a delivery. They are in the order of what they would have saved here. The savings overlap and can't be added up: with the first change, most of the second and fourth wouldn't have come up in this run.

| | Change | Tier and lever | Would have saved here | Evidence |
| --- | --- | --- | --- | --- |
| 1 | **Every merge waits for the merge lock.** A Servo command merges a PR that isn't a delivery's own. While another PR is landing it refuses, and says which one and that a merge now costs it a CI run. Servo's chats use only this command, and ask for a merge by hand only when the lock is free | 1, `servo`: a command with a test | About 3 h 29 min, and question 3 | Three merges past the lock in one night. The command would have stopped PR 263, and the rule about asking would have covered PR 268. Neither stops a merge made on GitHub at any other time, such as PR 203. `servo greenflag --pr` already respects the lock, but only for spec PRs |
| 2 | **A known flaky test that blocks a PR is fixed without a question.** If a test that the PR doesn't touch fails twice and has an open `flaky` issue, Servo waits for a fix that is already under way. Otherwise it starts one at once, past the limit of one fix run and the pause after a question. It asks only if no cause is found | 1, `servo`: `servo next` with a test, and `servo-deliver` | Questions 2 and 3, and about an hour: the fix could have started at 01:22 instead of 02:21 | #219 and #269, both answered as recommended. Today the second failure always goes to the owner |
| 3 | **The backup-kill tests get a CI job of their own.** All of them still run | 2, `groundly`: `ci.yml`, `tooling/ci_jobs.py`, its tests, and `slow_jobs` | About 40 min, and about 10 for each later CI run that includes macOS | Four waits here. The next longest job takes 15 to 19 minutes. Check first how many macOS jobs GitHub runs at once for this account: with five deliveries they could queue |
| 4 | **While a PR is landing, `servo ci --once` says `review` only if a review is due,** and `pending` otherwise. As a second part, it reports the early review of a resolved conflict too, which `servo prepare` already allows | 1, `servo`: a code fix with a test | About 20 min, and 4 from the second part | The unnoticed failure, and the review at 00:21 |
| 5 | **No question about a retrospective after a small fix.** Servo only reports the merge | 1, `servo`: `servo-deliver` and `bot/SOUL.md` | Nothing on this card. Four messages to Paul that night | Four small fixes, four times "No" |

I suggest 1 and 2 first, because they answer both of Paul's points, and then 3, which shortens the CI run of every card that needs the macOS job. With five deliveries at once, PRs still land one after the other, so the length of a CI run decides how many can merge in an hour: about two today, about three after change 3.

## Watch / Check Next Time

- `servo watch remove w-7dc41d17`: done. #277 was filed the same night.
- `servo watch add "A spec ordered a removal but didn't name what the page then stops showing, so the owner was asked again after the plan" --repo servo --area skills/servo-phase`
- `servo watch add "The coordinator reached its own usage limit, and nothing took over until the reset" --repo servo --area bot/SOUL.md`
- `servo watch add "The fix of a review blocker waited for the rerun of an unrelated CI job" --repo servo --area skills/servo-deliver`
- `servo watch add "Tests took twice as long because several deliveries tested on the same Mac at once" --repo servo --area src/core/resources.ts`
- Leave the other entries as they are.

Check next time:

- How high was the Mac's load with five deliveries, and did a test fail or time out because of it?
- Did anything merge while another PR held the lock?
- How long was the PR ready before it merged?
- How many questions did Paul get from all chats that day, and how many needed Paul?

## Open Review Advice Triage

**`fix-now`:** nothing.

**`next-phase`:** nothing.

**`skip`**

- Use the new launch helper in two more tests, in `tests/bridge/test_session.py` and `tests/bridge/test_usage.py`. It saves about two lines. Do it only when someone edits those tests anyway.
- The faults of the fake agent that no test shows any more. The spec orders this, and the product doesn't change.
