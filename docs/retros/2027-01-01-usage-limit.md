# Retro: `usage-limit` (PR #242)

A `full` run through `servo`: [PR 242](https://github.com/paulhondola/groundly/pull/242), card #117, merged on 1 January 2027 at 18:30 (`7c52b903`). Written from the run history, commits, CI, worker transcripts, the questions as Paul saw them, and Paul's answer. Times are local (EET).

**In short:** seven tasks and one added fix landed in 6 h 39 min. Paul got eight questions, three before the merge and five after it. No answer held up the run, so the questions cost attention and the hours went elsewhere: to tests run one after the other, two rounds of fixes, and waiting for CI. The last 17 minutes before the merge were avoidable: Servo already said that the PR could land.

## Numbers

| | |
| --- | --- |
| Outcome | `full` mode, merged by `servo land` |
| Cycle time | 6 h 39 min, start to merge |
| Tasks | 7 of 7, plus one fix that Paul asked for |
| Rounds | plan 3 and a last look, CI 2, review 2 |
| Reviews | 3: all ten roles twice, then five roles |
| Landing laps | 2, no conflict |
| Blockers | 11: 9 fixed, 2 deferred to #237, 0 waived |
| Failovers | None recorded. All eight plan checks were Claude |
| Real Claude runs | 2, both finished. The plan allowed 1, and Paul approved the second |
| Post-merge fixes | 0 in code. [PR 258](https://github.com/paulhondola/groundly/pull/258) then corrected four specs and a rule file |
| Later fallout | 0 |
| CI on the merge commit | [Passed](https://github.com/paulhondola/groundly/actions/runs/53166241452) |

## Why so many questions

Paul's check-in answer: "A lot of questions, it took quite a bit of time".

| | Asked, answered | Answer | Could it have been avoided? |
| --- | --- | --- | --- |
| 1. Which reset time to name when Codex says its limit is reached but no window is full | 12:12, 12:16 | None, as recommended | **Yes.** The spec doesn't say. But the plan already did this, and today's message also says "try again later" |
| 2. Should a Codex model with its own allowance start when the general one is used up? | 12:21, 12:34 | Yes, as recommended | **Not in this run, but the spec session could have asked it.** The plan as written was worse than today, and the spec ordered the refusal without naming such models |
| 3. One more real Claude run | 16:48, 17:11 | Yes, as recommended | **Yes.** The only approved run was used before the review, and a review fix then changed the order of a run |
| 4. May I open a PR that updates the specs? | 18:50, 18:50 | Yes, as recommended | **Yes.** `AGENTS.md` and `servo-deliver` already order it |
| 5. Shall I run a retrospective? | 18:50, 18:50 | Yes, as recommended | Together with question 6 |
| 6. What was annoying? | 18:51, 18:57 | See above | Needed, but it could have been asked with 4 and 5 |
| 7. May I also correct a line in a rule file? | 18:56, 18:57 | Yes, as recommended | **As a question of its own, yes.** A reviewer had named that line at 16:38, two hours before question 4 |
| 8. Will you merge PR 258? | 19:01, 19:02 | "Merge it" | As a step of its own, yes. It follows from 4 and 7 |

One more follows: Servo asks Paul to approve the new version of the spec before `run-progress` can start.

- **Could some have been asked together?** 1 and 2, because the case behind 2 was in the first plan at 12:05. 4 to 8 in one message, if Servo could merge a spec PR after one tap. With question 3, that makes three messages instead of seven.
- **Could fewer have been asked?** With the changes below, and a second real run allowed from the start, a run like this needs three: the Codex allowance, one tap for the spec change that follows from it, and one message after the merge.
- **Did an answer hold anything up?** No. A plan check ran during question 1, Task 1 during 2, and the fixes during 3.
- **Why question 2 came late:** the plan marked that case as "Spec: orders it". Three check rounds passed the mark. The planner corrected it in the last correction, and only then did it count as Paul's to decide.

**Paul was told about one decision, but not asked.** A run may now use a sign-in check that a reading has started. The 8c spec said that a check comes before every launch. The architecture reviewer wrote at 16:38 that this was the coordinator's decision and not the owner's. Paul read about it in the chat at 15:38 and 15:57. It was saved as a plain note, not as `Differs from the spec:`, so nothing made sure that the spec would follow.

## Where the time went

| Part | Minutes |
| --- | ---: |
| Writing the plan | 14 |
| Four plan checks and three corrections | 16 |
| Tasks 1 to 7 | 149 |
| The fix Paul asked for in question 2 | 18 |
| Publishing, and CI until the first review | 13 |
| First review | 12 |
| First fixes | 27 |
| CI, which failed on a test nobody had run locally, and its fix | 21 |
| CI until the second review | 14 |
| Second review | 12 |
| Second fixes | 33 |
| CI until the third review, with the second real run beside it | 16 |
| Third review | 12 |
| Waiting for `semantic-chunking` to merge | 6 |
| First landing lap | 18 |
| Second landing lap | 17 |
| **Waiting for Paul** | **0** |

**1. Tests ran one after the other.** Origin: `plan`.

- In Tasks 1 to 6, about 89 of 123 minutes were commands that ran tests.
- `tests/bridge` took about 8 minutes each time without parallel workers. It was started that way eight times in the run.
- The first fixer used `-n 4`, and the same folder took 2 min 18 s to 2 min 41 s, with every test passing in three full runs.
- The plan's commands don't have `-n 4`, and no rule file mentions it. CI uses it for the browser and integration tests.
- Two serial runs reached the 10-minute limit of a command: `tests/bridge` in Task 3, and the browser tests in the second fixes.

**2. The second landing lap wasn't needed.** Origin: the coordinator, helped by `servo`.

- PR 257 changed one spec document while CI ran. `untested_paths` names such files, so Servo kept the passed CI run.
- After the push, `servo status` said `land`. In the same output, `servo ci --once` said `pending`, because it looked only at the new run on GitHub. The coordinator waited for that run.
- The first lap was needed: #245 had changed code.

**3. The early review waits for two slow jobs.** Origin: this repository's `.servo/config.toml`.

- `py (bridge)` takes 9 to 12 minutes and `linux-sandbox` 7 to 10. Neither is in `slow_jobs`.
- Without them, the quick jobs of the three reviewed commits would have been done 3 to 6 minutes earlier, about 15 minutes in all.

## What Worked

- **Question 2 was asked while Task 1 ran,** not at the end. In `bundles-on-page` such limits held a finished PR for 2 h 27 min.
- **The plan checks.** The first round found two tests with time limits too short to work, and a way for private text to leave the bridge. Rounds 2, 3 and the last look took 9 minutes, corrections included.
- **The real adapters were read before the page was built.** They matched the plan, and nothing had to be redone.
- **The first review.** It found four bugs: a prompt that could follow a change of permission mode, an answer that could block the bridge for 20 seconds, a slow sign-in check that could fail a run, and a click that said nothing while it waited.
- **The third review was small.** Five roles read the fixes and found no new blocker.

## What Didn't

**1. The coordinator's fix instruction went against a spec.** Origin: the coordinator.

- After the first review it let every caller share a sign-in check. Item 22 of the 8c spec says that two runs check one after the other.
- The reliability reviewer had proposed this, and had said that `test_two_runs_check_one_after_the_other` forbids it today. The coordinator allowed the test to change without looking for the rule behind it.
- It noticed the mistake itself and narrowed the fix in `6259cfb3`, before anything was pushed.
- The narrower form still let two runs share one reading's check. Architecture and requirements reported that as advice, and correctness as a blocker. At 16:39 the coordinator had decided to leave it, and at 16:41 it changed its mind. `5005af57` fixed it and added the two missing tests.
- Two of the three blockers of the second review came from this.

**2. A refusal was off screen again.** Origin: `implementer`, missed by `plan` and `usability`.

- The new limit section makes the open picker 146 px taller, and the refusal stood below it. In a window 720 px high or less it couldn't be seen.
- The first usability review rendered windows 900 px high, where it fits. The second measured it.
- `bundles-on-page` had the same kind of bug, also missed by the first usability review.

**3. The second review read everything again.** Origin: the coordinator.

- `servo status` said `publish`, but the coordinator ran `servo update` first. That command clears the reviewed commit, so all ten roles start over.
- Without it, five roles would have run. Correctness wouldn't have, and it reported the shared check as a blocker. Requirements reads the whole PR either way and had it as advice. So the extra roles cost tokens, and weren't useless.

**4. The fake agent broke the same test twice.** Origin: `implementer`, then the coordinator.

- `tests/relay` compares the fake agent's whole record. Task 3 added a field and saw the failure at once, because its plan named that folder.
- The first fix round added another field. The coordinator's list of tests left `tests/relay` out, and CI found it. That cost 21 minutes.

**5. A missing skill cost an empty commit.** Origin: `servo`.

- `0b148244` named five skills. `servo fix` also wanted `superpowers:systematic-debugging`, which the coordinator's own brief hadn't named, because `servo prepare` has no step for a fix that the owner asks for.
- The result was `d8648384` and 6 minutes. `replace-safety` had the same problem with two UI skills.

**6. The specs were wrong after the merge.** Origin: the coordinator.

- `AGENTS.md` wants a changed decision to land first, in a PR for the spec. Paul decided at 12:34, and PR 258 was opened at 18:54.
- Reviewers pointed it out in all three reviews.
- Following the rule to the letter would have meant a merge, a new approval and a new plan check in the middle of the run. A spec PR opened at 12:35 and merged with one tap would have been enough.

**7. A test that failed once wasn't filed.** Origin: the coordinator. `test_the_folder_is_gone_after_every_outcome[killed]` failed once in Task 7 and passed twice after. The run notes and the PR say so, but I found no issue.

## Reviewer Scorecard

Counted once per problem and role over the three reviews, from each reviewer's own report. The combined reports leave out findings that two roles shared. I checked the blockers against their fix commits and the open advice against `main`. I didn't repeat the mutation tests or the timings.

| Role | Confirmed | False alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 2 | 0 | 0 | 0 | One blocker. In round 1 it saw that two slow sign-in checks could fail a run, and wrote that it didn't report it |
| `architecture` | 3 | 0 | 0 | 0 | The outdated specs, a prefix stated twice, and the shared check as advice |
| `security` | 2 | 0 | 0 | 0 | Two blockers, both real bugs |
| `simplicity` | 5 | 0 | 0 | 0 | All small |
| `testing` | 6 | 0 | 0 | 0 | Three blockers |
| `reliability` | 2 | 0 | 0 | 0 | One blocker. Its remedy led to item 1 above |
| `performance` | 2 | 0 | 0 | 0 | Rated the blocking answer as advice, security as a blocker |
| `requirements` | 5 | 0 | 0 | 0 | Two are the deferred cases, known since Task 3. It also saw that the real run was out of date |
| `grounding` | 0 | 0 | 0 | 0 | Nothing in its area changed |
| `usability` | 6 | 0 | 1 | 0 | Two blockers. Missed the hidden refusal in round 1 |

## Layer 3 Skill Audit

The audit covers 26 dispatches: 47 verified, 6 `not_applicable_claimed`, 0 unverified claims, 0 required skills missed and 0 transcripts unavailable. Its summary leaves out 13 `missed_recommended` entries.

| Dispatch | Skill | Audit says | Actually |
| --- | --- | --- | --- |
| `ctx_e006df20b18a` (Task 1) | `superpowers:test-driven-development` | `not_applicable_claimed` | Right: a version change without new behavior |
| `ctx_7b4c5b84374f` (Task 5) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: only generated API types changed under `apps/ui` |
| `ctx_fe49f9248342` (Task 7) | `impeccable`, `modern-web-guidance` | `not_applicable_claimed` | Right: real checks and documents |
| `ctx_c31ecf09bfde` (usability) | `review-animations` | `not_applicable_claimed` | Right: no animation changed |
| `ctx_7bc67001df63`, `ctx_617d72a75661`, `ctx_d3d79e5f2dc2` (correctness) | `ponytail-review`, `superpowers:systematic-debugging` | `missed_recommended` | Optional |
| `ctx_05c854efad59`, `ctx_d2f015003028` (architecture) | `mattpocock:codebase-design`, `mattpocock:domain-modeling` | `missed_recommended` | Optional |
| `ctx_34bf30816ff4`, `ctx_efddffb83783`, `ctx_2305716e8266` (requirements) | `mattpocock:code-review` | `missed_recommended` | Optional |

**Gaps in the evidence:**

- 27 of 53 dispatches aren't in the audit: 3 planner corrections, 8 plan checks, 2 follow-ups for the added fix, 4 fixer follow-ups, the second real run and 9 reviewers.
- The audit couldn't tie the claims of four fix commits to one dispatch: `d8648384`, `6259cfb3`, `90949f43` and `99b44eca`. The claims are in the commits.
- Session search was cut at 20 hits, and Orca's worker discovery returned 0 workers.
- Servo itself changed during the run: its PR 24 merged at 17:22. I saw no effect on this run.

## Did the last retrospectives' changes help?

- **Asking about limits right after the plan is bound:** yes. Nothing was left to ask when the PR was ready.
- **Asking only about what is worse than today:** it kept nine listed limits from Paul. It doesn't cover a gap in the spec, which is how question 1 got through.
- **Every question says what happens today:** yes, for 1, 2, 3 and 7.
- **Did a card wait hours for a slot?** No. It was never parked.
- **CI on `main` after the merge:** the coordinator waited for it and reported it.
- Nothing to remove.

## Proposed Two-Tier Changes

Nothing here has been applied. Each needs Paul's approval, and none may land during a delivery. None of them adds a question.

**Tier 1 (`~/Developer/servo`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| A gap in the spec isn't asked when the plan's answer is no worse than today, costs no money and breaks no invariant. It goes into the PR under "Known limits, not asked". Today `check-plan` sends every gap to the owner at once | `servo-deliver`, with a test of its text | Question 1 here. Question 4 in `replace-safety` was the same kind, about a known gap. Servo PR 23 settled that half, and this settles the other |
| When an answer changes the spec, open the spec PR at once and without asking, rule lines included. Merge it and record the new approval after one tap | The unbuilt part of step 6 in "Work that continues while Paul is away" | Questions 4, 7 and 8 and the approval that follows. In `replace-safety`, questions 2 and 3 |
| After the merge, send one message: the retrospective, "What was annoying?", and anything still open | `servo-deliver`, `servo-retro` and `bot/SOUL.md` | Five questions in four messages within 13 minutes |
| `servo ci --once` says `passed` when the kept CI run covers the commit. The coordinator follows `next.step`, and runs `servo update` only when it says so or the PR has a conflict | `src/core/run.ts` with a test, plus `servo-deliver` | Twice here: 17 minutes of landing, and ten reviewers instead of five |
| `servo prepare` writes the brief for a fix that the owner asked for, with the skills that `servo fix` will want | `src/core/prepare.ts` with a test | `w-c7b4889c`, now seen twice |
| A fixer who changes a shared test helper runs every test file that uses it | `ci-fixer.md` and `review-fixer.md` | The fake agent's record, twice in this run |
| A test that failed once without a known cause gets an issue the same day | `servo-deliver` | `w-7dc41d17`, now seen twice |

**Tier 2 (`groundly`)**

| Change | Lever | Evidence |
| --- | --- | --- |
| Run `tests/bridge`, `tests/browser` and `tests/integration` with `-n 4 --dist worksteal`, and say so beside the checks | `AGENTS.md` | Eight serial runs of `tests/bridge` here, each 5 to 6 minutes longer than needed. Three clean parallel runs aren't proof: #217 is about a time limit in this folder, so watch for it |
| Add `py (bridge)` and `linux-sandbox` to `slow_jobs`. `servo ready` still needs them green | `.servo/config.toml` | About 15 minutes over three reviews |
| A browser test that a refusal is in view at 1280 x 640, for each dialog and panel that can show one | Test. `test_a_refused_click_shows_in_a_low_window` is the pattern | Here and in `bundles-on-page` |
| The usability reviewer also renders each refusal in a window 640 px high, with every panel open | `.servo/reviewers/usability.md` | The same two runs |

I suggest the first two of each table first. They address most of what Paul named.

## Watch / Check Next Time

- `servo watch bump w-c7b4889c`: ready to graduate, see above.
- `servo watch bump w-7dc41d17`: ready to graduate, see above.
- `servo watch bump w-d0a3a029`: a reviewer said that the shared sign-in check had no decision of the owner, and it wasn't asked with the question that was sent ten minutes later. The change about spec PRs covers it.
- `servo watch remove w-5ba257bb`: this run waited for CI on the merge commit.
- `servo watch add "The only approved real run was used before the review, and a review fix then changed what it had shown" --repo servo --area skills/servo-phase`
- `servo watch add "A plan marked a limit as ordered by the spec, but the spec didn't name that case, and three check rounds passed it" --repo servo --area prompts/plan-checker.md`
- `servo watch add "The coordinator allowed a fix to change an existing test without looking for the spec item behind it" --repo servo --area skills/servo-deliver`
- Leave `w-6cd25eab`. Here the review had open blockers, and the full second review found something.
- Leave `w-c8d8bb6b`. A reviewer again found that the arrival of the limit isn't announced, but nobody tried VoiceOver.
- Leave the other entries as they are.

Check next time:

- How many messages did Paul get, and how many needed Paul?
- Did a landing lap with only documents go through without new CI?
- How long did `tests/bridge` take in each task?

## Open Review Advice Triage

None of the open advice is in an issue yet. #237 holds only the two deferred cases.

**`fix-now`**

- File the sign-in test that failed once (item 7).

**`next-phase`**

- A test that stops a run while it waits for a reading's sign-in check. Do this first: cutting such a check short can sign the student out, and no test guards that line.
- Announce to a screen reader that the limit can't be read.
- Show the reset time in the picker when a used-up limit has one but no share. The refused click already names it.
- The two deferred cases in #237.
- One helper for the two places that turn the agent's answer into limits, with the next change there.

**`skip`**

- The double check of a window's form, the optional callback in `Readings`, the repeated request code in `infra/bridge.py` and the `sleep(0)` in `test_real_claude.py`, unless someone edits those lines anyway.
- The button that moves down 28 px while a click waits. It is inactive at that moment.
