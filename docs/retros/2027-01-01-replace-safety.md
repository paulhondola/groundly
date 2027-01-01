# Retro: `replace-safety` (PR #209)

A `full` run through `servo`: [PR 209](https://github.com/paulhondola/groundly/pull/209), card #120, merged on 1 January 2027 at 00:26 (`d9287205`). Written from the run history, commits, CI, worker transcripts, a probe of the old and new code, and Paul's answer. Times are local (EET).

**In short:** seven tasks landed in 7 h 36 min, with two blockers found and fixed in review. CI on `main` is green, and no fault has turned up since. Paul was asked four things. Three of them came from one sentence in the spec, and the fourth wasn't needed. In both cases nobody had compared with what Groundly already did.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` |
| Cycle time | 7 h 36 min, start to merge |
| Tasks | 7 of 7 |
| Rounds | plan 2, CI 0, review 1 |
| Landing laps | 1: `main` had moved, so CI ran once more |
| Blockers | 2, both fixed, 0 waived, 0 deferred |
| Findings | 21 entries: 2 blockers and 19 advice |
| Failovers | No new one. Antigravity was still in the cooldown set on 30 December, so Claude did all six plan checks |
| Real Claude runs | 3 of at most 6 |
| Post-merge fixes | 0 |
| Later fallout | 0 |

Where the time went:

| Part | Minutes |
| --- | ---: |
| Writing the plan | 16 |
| First plan check | 9 |
| Parked: Paul's answer, the spec PR, then no free slot | 175 |
| Two plan corrections and checks | 9 |
| Tasks 1 to 7 | 175 |
| Publishing, and CI until the review could start | 9 |
| Review, fixes, second review and the CI between them | 49 |
| Landing | 15 |

## What Paul was asked

Paul's check-in answer: "Too many questions" and "You had to decide things Servo should have settled". Paul named no question. **My reading:** it means question 4 most of all, and the three steps that question 1 took.

| | Asked, answered | Needed? |
| --- | --- | --- |
| 1. Should `groundly remove` also delete the leftover of the replaced course? | 17:16, 17:33 | **Yes, but it belonged in the spec session.** The spec said "and nothing else", and a plan can't change that. The card didn't say that Groundly already deleted this leftover |
| 2. Merge PR 196 with that sentence | 17:35, 17:36 | **As a step of its own, no.** It follows from answer 1 |
| 3. Approve component #102 again | 20:12, 20:22 | **The approval is needed, a separate question isn't.** PR 196 had made a new version. It could have been asked with the merge, 2 h 35 min earlier. It held up only later cards |
| 4. Accept that an old course can return after its deletion failed twice | 20:41, 20:46 | **No.** The change makes this case rarer, and Servo's rule already said not to ask |

The first approval of #102, at 16:32, came before this run and isn't counted.

**The probe behind 1 and 4.** I ran the registry code from before and after the card in temporary folders, with imported courses only, and made the move that starts a deletion fail.

| Case | Before the card | After |
| --- | --- | --- |
| One replace whose deletion fails, then `remove` | The old course is gone | Gone |
| The deletion fails once, a second replace works, then `remove` | **The old course returns** | Gone |
| The deletion fails in both replaces, then `remove` | The old course returns | Returns |

## What Worked

- **The plan checks.** The first round found nine defects, such as a set-aside copy that could be lost and a fake agent that couldn't do what its test needed. All were fixed before any code was written.
- **A shorter plan phase.** The planner no longer builds the change first. Writing took 16 minutes, against 38 for `bundle-fixes`. The cards differ, so this is only a hint.
- **Reviewers that tried to break the code.** Testing ran 32 mutants. Correctness ran about 42,000 random sequences and found only the accepted double failure.
- **The early review.** It started while slow CI jobs still ran. In `bundle-fixes` it didn't.
- **The spec changed before the code.** PR 196 merged before the plan was corrected, as `AGENTS.md` asks. `bundle-fixes` had missed that.

## What Didn't

**1. Nobody compared with what Groundly did before.** Origin: `spec`, then `check` and `implementer`. It happened four times:

- **`remove`:** "and nothing else" would have made Groundly worse than it was. Neither the spec, the plan, the checkers nor the question said so.
- **The double failure:** Task 2's worker reported it as a `Known gap:` without the comparison, and the coordinator asked. Since Servo PR 11, merged that morning, this marker is only for what a change causes or makes worse. The worker's brief contained that rule.
- **A limit that is new wasn't asked.** A set-aside course whose owner file can't be read stays until someone repairs it by hand. Owner files came with this card. The PR lists it under "Known limits, accepted", but Paul was only told about it.
- **Power loss:** see item 2. The reliability reviewer named the difference and still filed it as advice.

**2. Both blockers came from the plan.** Origin: `plan`, missed by `check`.

- **A missing test:** nothing proved that a replace deletes only the course it replaced. The plan's tests for "kept" covered `recover` and `remove`, but not `place`. The code was right.
- **Power loss:** the plan says "The owner is written before the rename" and doesn't say that it must reach the disk first. Before the card, the folder's name was enough to restore the course. The reviewer set `addedBug: false` because the case was inferred. The coordinator raised it to a blocker, rightly.

**3. 2 h 34 min without a free slot.** Origin: none to fix here. Once Paul had answered and merged, all three slots were taken. Parking frees the slot on purpose. The cost of a question during planning is therefore mostly the wait for a slot, not for the answer, which took 16 minutes.

**4. Tasks 4 and 5 spent about 1 h 50 min of 2 h 15 min waiting for tests.** Origin: `implementer`, partly `plan`.

- Task 4 ran the integration, security and relay folders six times and the browser folder three times.
- Task 5 ran nearly all Python folders twice and the browser folder twice.
- The first broad run was worth it, because these tasks change a type used in about 40 test files. The repeats after each correction could have been only the failed tests.
- Two commands hit the 10-minute limit of a command.
- The plan ordered the browser folder in both tasks. Servo's planner prompt now allows a slow suite once.

**5. The plan contradicted an existing test.** Origin: `plan`, missed by all checks. It said that `apps/ui` doesn't change. `test_each_kind_of_error_has_its_words` needs page words for every refusal, and the card adds two. The coordinator allowed the words without asking Paul.

- `servo task 4` then refused twice, because a change under `apps/ui` needs two UI skills that the worker hadn't been told about. It ended with an empty commit (`0e2a4c74`) that only records them.

**6. A test that fails now and then wasn't filed when it was seen.** Origin: `implementer`. `test_material_shows_the_working_reading_and_not_the_waiting_one` failed in Task 4 and passed alone. Only the commit message of `63b76d7b` says so. It was filed three hours later as #214. This PR didn't cause it: #214 points to the test's own two index requests, which the PR leaves alone.

**7. The skill audit is still wrong in places.** See below.

## Reviewer Scorecard

Counted per entry over both review rounds. I checked each against the code or the fix commit. I didn't run the mutants or the performance timings again.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 0 | 0 | 0 | 0 | Clean, with the widest search for failures |
| `architecture` | 3 | 0 | 0 | 0 | Outdated texts, all fixed |
| `security` | 0 | 0 | 0 | 0 | Clean in both rounds |
| `simplicity` | 4 | 0 | 0 | 0 | All in #210 |
| `testing` | 10 | 0 | 0 | 0 | One blocker. Two entries are about the fixer's own new tests |
| `reliability` | 1 | 0 | 0 | 0 | Found the power-loss blocker, but rated it as advice |
| `performance` | 1 | 0 | 0 | 0 | Startup rereads every set-aside folder for each copy |
| `requirements` | 0 | 0 | 0 | 0 | All seven items met, in both rounds |
| `grounding` | 1 | 0 | 0 | 0 | Same finding as one of architecture's |
| `usability` | 1 | 0 | 0 | 0 | A bare number as an ID gets a technical message first |

## Layer 3 Skill Audit

The audit reports 18 dispatches: 30 verified, 9 `not_applicable_claimed`, 1 `transcript_unavailable`, 0 unverified claims and 0 required skills missed. It leaves 6 `missed_recommended` out of its summary.

**One dispatch is counted twice.** `servo prepare fix-review` ran twice before the fixer started, and the audit lists the fixer for each. Without the double there are 17 dispatches, 28 verified and 7 `not_applicable_claimed`.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_969462b99b58` (planner) | `superpowers:writing-plans` | `transcript_unavailable` | **Read.** The full local transcript shows it at 16:51. Orca returned only the last 50 of 112 messages, and the audit's fallback didn't find the rest. Cause unknown |
| `ctx_33ca45f1a506` (Task 6) | `superpowers:test-driven-development` | `not_applicable_claimed` | **Wrong.** `13dd56fd` says `applied`, with seven tests that failed first. The claim of the later line-wrap commit `4ef39997` replaced it |
| `ctx_c019fac11167` (Task 7) | `superpowers:test-driven-development`, `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: it only ticked the plan |
| `ctx_9527d45347cb` (fixer, listed twice) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: no page file changed |
| `ctx_a076e7821572` (usability) | `review-animations` | `not_applicable_claimed` | Right: no animation changed |
| `ctx_fad0f5bc5731` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_1fb4d7544612` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_2114109e62c9`, `ctx_9ad74be37765` (requirements) | `mattpocock:code-review` | `missed_recommended` | Optional |

**Gaps in the evidence:**

- 16 of 33 dispatches aren't in the audit: two planner follow-ups, six plan checks, two follow-ups of Task 4 and six reviewers.
- The audit couldn't tie Task 4's claims to one of its three dispatches. It did find that the first one had read the skills.
- Session search was cut at 20 hits, and Orca's worker discovery returned 0 workers.

## Did the last retrospective's changes help?

- **Plans list removed guards and accepted limits:** partly. The list was there and the checkers used it. It doesn't say which limits are new and which were there before.
- **A known gap needs the owner's decision:** it worked as a stop, but it asked about the wrong gap (item 1).
- **The audit ties a claim to its dispatch:** better. Tasks 1, 2, 3 and 5 are right this time. Task 6 is wrong for a new reason.
- **Did a check find something in text that an earlier check had passed?** Yes. In round 2, one checker found that `remove` could miss a copy of the replaced course. That text was in the first version.
- **Did a second provider check the plan?** No, because of the Antigravity cooldown.
- Nothing to remove.

**Already in Servo, so not proposed again:**

- A known gap is only what a change causes or makes worse (PR 11, before this run).
- `servo retro archive` accepts a merged report (PR 12, before this run).
- A gap holds up only `servo ready`, no longer CI and review (PR 21).
- Known limits are asked in one message after `servo plan bind`, a card can take a newer spec, a slow suite runs once per plan, and CI on `main` is checked after a merge (PR 22, on 1 January).

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs Paul's approval, and none may land during a delivery.

**Tier 1 (`~/Developer/servo`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Every `Known gap:` line and every question to the owner about behavior says what happens today and what will happen. `servo note` refuses a `Known gap:` without both | Check in `servo` with a test, plus `implementer.md` and `servo-deliver` | Questions 1 and 4, and the limit that wasn't asked |
| After `servo plan bind`, ask only about limits that the spec doesn't accept and that are worse than today. List the others in the PR | `servo-deliver` and `planner.md` | The new rule asks about every limit. This plan lists five, and the spec already accepts the first two. Without this, Paul gets more questions, not fewer |
| After a failed broad test run, rerun only the failed tests, and run the broad selection once more at the end | `implementer.md` | `w-21ffe73f`, now seen twice: `bundle-fixes` Task 5, and Tasks 4 and 5 here |
| The audit counts a dispatch once, and `applied` in one commit of a task isn't replaced by `not_applicable` in a later one | Code and tests in `src/core/` | The third retro in a row with wrong audit verdicts |

**Designed but not built:** Servo merges a spec PR and records the component's approval after one tap ("Work that continues while Paul is away", §5.4 and step 6). It would have turned questions 2 and 3 into one. I suggest building it next.

**Tier 2 (`groundly`):** none. The rules here held, and #214 is an ordinary bug.

## Watch / Check Next Time

- `servo watch bump w-21ffe73f`: ready to graduate, see the third change above.
- `servo watch remove w-bd5ce8f1`: Servo PR 13 fixed the `none` header, and `Lands after: none` held nothing up here.
- `servo watch remove w-9b22da2a`: the early review ran.
- `servo watch remove w-5039ab12`: the spec PR merged first this time.
- Leave `w-5ba257bb` until a run has used the new check of `main`. Here the coordinator looked by hand.
- Leave `w-1db8abbf` and `w-c8d8bb6b` as they are. Neither came up.
- `servo watch add "A spec sentence such as 'and nothing else' ruled out something the product already did, and nobody noticed before the plan check" --repo servo --area skills/servo-phase`
- `servo watch add "A plan said a folder doesn't change, but an existing test needed a change there" --repo servo --area prompts/planner.md`
- `servo watch add "A worker learns that UI skills are required only when servo task refuses, because the plan named no UI file" --repo servo --area src/core/run.ts`
- `servo watch add "An unrelated test that failed once was noted only in a commit message, not filed" --repo servo --area prompts/implementer.md`
- `servo watch add "The audit's local transcript fallback didn't find a planner session longer than 50 messages" --repo servo --area src/core/retro.ts`

Check next time:

- How many questions did Paul get, and did each say what happens today?
- Did the limits asked after `servo plan bind` need Paul?

## Open Review Advice Triage

Everything open is in #210.

**`fix-now`**: none. The merged code is correct in each case.

**`next-phase`**

- Two tests for the synced owner file. Do these first, because they protect the power-loss fix.
- Tell an agent that sends a bare number to copy the ID whole.
- One helper for the ownership rule, with the next change to `files.py`. Read the set-aside folders once in the same change.
- The docstrings of the two ports for placing (spec item 55).

**`skip`**

- The small cuts (`MAX_ID`, `prompt()`, the test constructors), unless someone edits those lines anyway.
