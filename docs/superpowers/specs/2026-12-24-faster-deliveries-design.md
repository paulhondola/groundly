# Faster tests and fewer waits

**Status:** approved by Paul on 24 December 2026. Development tooling only. Nothing here ships with Groundly.

Tests share one Docling process, plans and fixers run only the tests a change needs, and a review no longer waits for the slow CI jobs.

## Why

Paul wants faster development without long waits or merge conflicts. In 8a and 9a almost 80% of task time went to tests or waiting for them. Conflicts cost about 1.3 hours in total.

**It has failed if** a PR merges with a test that CI would have caught, or if the time saved locally comes back as extra CI rounds.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A. Rules only | No code changes, but every CI run stays as slow as it is |
| **B. Rules plus faster tests (Paul's pick)** | Also shortens CI. Needs a test fixture and a small script change |
| C. Parallel tasks inside a phase | Would have saved about an hour at most in 8a and 9a, and adds merges |

## Part 1: faster tests

Almost every indexing test starts its own Docling process and loads the models again. `tests/conftest.py` gets one shared process per test run instead. No product code changes.

- The fixture replaces `SubprocessExtractor` in `groundly_rag.app`. A lock lets one file through at a time, because an index run can outlive its test. A test that passes its own `extractor_argv` gets its own process, as today.
- **Still a process of their own:** everything in `tests/rag`, which tests crashes, timeouts and isolation, every test marked `slow`, and the tests that start a real Core.
- The `workspace`, `browser` and `py` jobs cache the Docling model with the step `macos` already has. Today they download it in every run, which failed twice in 8a.

I tried the shared process from outside the repository, on a busy Mac, one run each:

| Tests | Today | Shared |
| --- | --- | --- |
| `test_topic_map.py`, `test_questions.py`, `test_traces.py` (33 tests) | 284 s | 57 s |
| `browser/test_jobs_panel.py` (14 tests) | 117 s | 69 s |

In all, 427 integration, security and browser tests ran with it. One failed, `test_the_panel_recovers_after_core_restarts`, and it fails on this Mac without the change too. CI passes it.

**Expected in CI (estimate):** `workspace` drops from about 23 minutes to 6 to 10, and `browser` from 16 to 5 to 8. `macos` then finishes last, at about 15, so a run ends about 8 minutes sooner.

## Part 2: rules

**Which tests to run.** CI runs the full suite. Locally:

- A plan names the tests each task needs. "Watch it fail" names only the new tests. No task orders a full suite, the last one included.
- The implementer runs those, plus the tests of any other module its change touched. Fixers run the tests their fix affects. Reviewers run single tests, never a whole folder.
- Exception: a change to macOS code also runs its macOS tests that aren't marked `slow`, because CI runs those only on Linux.

**Stops that need Paul.** `/phase` lists every one with its task number, just before the last plan check, and again at the handover. Where a stop needs only permission, such as a real agent run that uses quota, Paul can give it there. The plan records what may run and how often, and `/deliver` then doesn't stop. A stop that needs Paul's hands or eyes stays.

**Code shared with other work.** Before the handover, `/phase` compares the plan with every other open plan and branch. The plan's header names each function both change and which one lands second. `plan-checker` checks the list. This would have found the clash between 8c and 8d in `GetStatusHandler._service`.

## Part 3: shorter waits in `/deliver`

`workspace`, `browser` and `macos` are the slow jobs. The others usually finish within about 5 minutes. A job the script doesn't know counts as a short one, so it is waited for. A test checks that the three names exist in `ci.yml`.

Before landing, `deliver ci` returns as soon as there is something to do:

| It returns | When | Then |
| --- | --- | --- |
| `failing`, with the job | A job has failed and the run isn't over | `ci-fixer` looks for the cause at once, in that job's own log. If the change caused it, it is fixed and pushed. If not, `deliver ci --wait` waits for the end, and the job is rerun as today |
| `review` | Every short job has passed, none has failed, and this commit has no review | The review starts. Then `deliver ci` again |
| `passed` or `failed` | The run is over | As today |

8c shows the gain: today a job failed after 4 minutes, and the run ended 22 minutes later.

What keeps this safe:

- **The merge still needs green CI.** `deliver ready` asks GitHub once more, as today, and landing merges only a commit whose CI passed.
- **A review counts only for the commit it read.** A CI fix after it gets a later round, as any fix does.
- **CI failed and the review has blockers:** both are fixed before the next push, so no round is spent on known blockers.
- **Differences from the spec** are asked as soon as the PR is published, so CI runs during the question. They are still decided before the review.
- **Reviewers** don't count unfinished CI as a gap. The review protocol says so.
- **Landing** doesn't change. It waits for the whole run.

The cost: when a slow job fails after the review started, that review was partly wasted.

## What changes

| Where | Change |
| --- | --- |
| `tests/conftest.py`, `.github/workflows/ci.yml` | Part 1 |
| `.claude/skills/phase`, `plan-checker` | Test width, stops and shared code |
| `implementer`, `review-fixer`, `ci-fixer`, `phase-lead`, `AGENTS.md` | Test width. `ci-fixer` also reads one job's log during a run |
| `.claude/skills/deliver`, `.claude/skills/review` (protocol) | Part 3, reviewers' test width, and permissions recorded in a plan |
| `factory/src/github.ts`, `run.ts`, `cli.ts`, `factory/README.md` | Part 3 |

## Order

This corrects what I told Paul earlier, that everything has to wait for 5b1 and 8c.

1. **Part 1 now, as its own small PR.** No running phase changes `tests/conftest.py`, and 5b1 and 8c change other lines of `ci.yml`. GitHub tests a PR merged with `main`, so the three deliveries get faster CI from their next push.
2. **Parts 2 and 3 after 8c, 8d and 5b1 have merged,** because the factory doesn't change while a delivery runs. Paul merges this PR, since `/deliver` can't build it.

My call: the second PR goes just before `factory-component-cards` ([issue 96](https://github.com/paulhondola/groundly/issues/96)). Both edit the same skills and every other card waits for that one, so all later plans follow the new rules.

## Left out

- Running tests in parallel. The cost was the process starts.
- Small fixes found on the way: the fixed port in `test_acceptance.py`, the flaky `test_try_again_loads_what_failed`, the missing `openapi.json` command in `merge-resolver`, and a note about keeping the Mac awake.

## Acceptance

1. CI collects the same tests as before, with no new skips, and all pass.
2. The job times of three CI runs before and after Part 1 are in the PR.
3. A test shows that two index runs share one process, that a crash of it doesn't fail the next test, and that `tests/rag` and `slow` tests don't get it.
4. Factory tests cover each row of the table, both kinds of fix on one commit, a difference asked before CI ends, `ready` refused without green CI, and landing unchanged. An old run record still loads.
5. Architecture tests check the three job names, and that no agent or skill file orders a full local suite.
6. The next `/retro` compares CI failures and test time with 8a and 9a. If failures that a local run would have caught cost more than the rules save, the rules change.
