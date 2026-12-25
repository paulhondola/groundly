# Faster Tests and Fewer Waits Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tests share one Docling process, agents run only the tests a change needs, and `/deliver` acts on CI before the slow jobs end.

**Architecture:** A test fixture replaces the extractor that in-process RAG apps start. `deliver ci` returns early when a job has failed or when the review can start, and records only a finished run. The rest is instructions, pinned by architecture tests.

**Tech Stack:** Python 3.11+ with pytest, TypeScript run directly by Node 26 (`node:test`), GitHub Actions, Markdown skills.

**Spec:** [2026-12-24-faster-deliveries-design.md](../specs/2026-12-24-faster-deliveries-design.md), and for Task 7 [2026-12-24-agent-run-checks-design.md](../specs/2026-12-24-agent-run-checks-design.md)

## Global Constraints

- Paul approved Tasks 3 to 7 on 24 December 2026, to be built by one session with superpowers:executing-plans and a single review at the end.
- Two PRs. Tasks 1 and 2 are the first, on branch `faster-tests`, and can start now. Tasks 3 to 7 are the second, on `faster-deliveries`.
- **Tasks 3 to 7 start only when 8c, 8d and 5b1 are merged and no delivery is running.** The second PR merges before `factory-component-cards` ([issue 96](https://github.com/paulhondola/groundly/issues/96)) starts. `/deliver` can't build it, so Paul merges it.
- Work in the main checkout, not in a new worktree. Before switching branches, check that no other session is using it: `git status` and `git reflog -5`. Leave the untracked `.github/hooks/` alone.
- No product code changes. Nothing under `apps/`, `packages/` or `services/` is touched.
- Landing doesn't change, and a merge still needs green CI. Run records written before this must still load.
- The slow jobs are exactly `workspace`, `browser` and `macos`.
- Commits and PR texts carry no attribution lines. Comments state intent, never history.
- Pushing and opening a PR each wait for Paul's yes.

## Review Focus

- A test calls `monkeypatch.undo()`: the shared process must stay in place for the rest of that test (Task 1).
- GitHub lists a new run before all its jobs: the review must not start (Task 3).
- A job was rerun: the recorded failure of attempt 1 must not lead back to `fix-ci` while attempt 2 runs, and a second failure must carry attempt 2, so that Paul is asked (Task 3).
- A blocker is waived when CI has failed on the same commit: the waiver must be in the record before a fix is committed, or the PR could merge without Paul (Task 5).
- The review finds blockers while CI still runs, and CI then fails: both are fixed before the next push (Tasks 4 and 5).
- A live check used up its runs in an earlier session: the count comes from the commit messages and notes, and when it can't be known, Paul is asked (Task 7).

---

## First PR: faster tests

### Task 1: One Docling process for the tests

**Files:**
- Modify: `tests/conftest.py`
- Create: `tests/integration/test_shared_docling.py`
- Test: also `tests/rag/test_extract_session.py`, which no running phase changes. 5b1 changes `tests/rag/test_app.py`.

**Interfaces:**
- Consumes: `SubprocessExtractor(argv=None, *, docling=None)` in `groundly_rag.extraction.extract`. `create_app` in `groundly_rag.app` looks the name up in its own module for every index run.
- Produces: the session fixture `shared_extractors: dict[Path, SharedExtractor]`, by model folder, and the autouse fixture `shared_docling`.

- [ ] **Step 1: Count, then write the failing tests.** Create the branch and keep the last line of `uv run --locked pytest --collect-only -q -m "not slow"`. Then, in `tests/integration/test_shared_docling.py`:
  - `test_two_index_runs_share_a_process_and_a_dead_one_is_replaced(core, tmp_path, shared_extractors)`: index a folder with one Markdown file through `indexed`. `(shared,) = shared_extractors.values()`, and keep `first = shared._proc`. Add a file and index again: `shared._proc is first`. Kill `first`, wait for it, add a third file and index: the job's state is `succeeded` and `shared._proc is not first`.
  - `test_undo_keeps_the_shared_process(monkeypatch)`: after `monkeypatch.undo()`, `rag_app.SubprocessExtractor is not SubprocessExtractor`.
  - `test_a_slow_test_starts_its_own()`, marked `slow`: `rag_app.SubprocessExtractor is SubprocessExtractor`.

  In `tests/rag/test_extract_session.py` add `test_rag_tests_start_their_own_extractor()` with the same assertion as the slow one.

- [ ] **Step 2: Run them.** `uv run --locked pytest tests/integration/test_shared_docling.py -q`. Expected: the first errors with "fixture 'shared_extractors' not found", the second fails, the slow one passes.

- [ ] **Step 3: Add the fixtures** to `tests/conftest.py`:

```python
class SharedExtractor(SubprocessExtractor):
    """One docling process for the whole test run. Starting it takes most of an index run."""

    def __init__(self, *, docling: Path) -> None:
        super().__init__(docling=docling)
        self._one_file = threading.Lock()  # an index run can outlive its test

    def __exit__(self, *exc: object) -> None:
        """An index run ends here, but the process stays for the next one."""

    def extract_document(self, *args, **kwargs) -> None:
        with self._one_file:
            super().extract_document(*args, **kwargs)

    def end(self) -> None:
        with self._one_file:
            self.close()


@pytest.fixture(scope="session")
def shared_extractors():
    """The shared process by model folder, started by the first test that indexes."""
    found: dict[Path, SharedExtractor] = {}
    yield found
    for extractor in found.values():
        extractor.end()


def _starts_its_own_docling(item: pytest.Item) -> bool:
    return item.path.is_relative_to(TESTS / "rag") or item.get_closest_marker("slow") is not None


@pytest.fixture(autouse=True)
def shared_docling(request, shared_extractors):
    """Index runs of an in-process RAG app share a docling process. The patch has a context of
    its own, so a test's `monkeypatch.undo()` keeps it."""
    if _starts_its_own_docling(request.node):
        yield
        return

    def extractor(*, argv=None, docling=None):
        if argv is not None or docling is None:
            return SubprocessExtractor(argv=argv, docling=docling)
        if docling not in shared_extractors:
            shared_extractors[docling] = SharedExtractor(docling=docling)
        return shared_extractors[docling]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rag_app_module, "SubprocessExtractor", extractor)
        yield
```

  with `TESTS = Path(__file__).parent` and `import groundly_rag.app as rag_app_module` at the top. `shared_docling` must not ask for `cached_models`: that would download the model for tests that never index.

- [ ] **Step 4: Run the affected tests**, in three parts at the same time. The new file runs without a marker, so its slow test runs too. Everything else has `-m "not slow"`, as in CI.
  1. the new file, `tests/rag/test_extract_session.py`, `tests/contracts/test_http_rag.py`, `tests/cli/test_cli.py`, `tests/relay/test_relay.py`, `tests/server/test_handlers.py` and `tests/server/test_mediation.py`
  2. the rest of `tests/integration`, and `tests/security`
  3. `tests/browser`

  Expected: all pass, except `test_the_panel_recovers_after_core_restarts`, which also fails on Paul's Mac without this change. Say so if it does.

- [ ] **Step 5: Compare what is collected** with the count from Step 1. Expected: exactly three more tests that aren't slow.

- [ ] **Step 6: Commit**, `test: share one docling process between tests`, with the design and this plan in a commit of their own before it.

### Task 2: Cache the model in CI, and measure

**Files:**
- Modify: `.github/workflows/ci.yml` (jobs `py`, `workspace`, `browser`)

- [ ] **Step 1: Add the cache step** of the `macos` job, unchanged, to the three jobs, after `uv sync --locked` and before their `pytest` line. In `py` it has `if: contains(fromJSON('["cli","mcp","server","contracts","rag"]'), matrix.name)`: those jobs index. The others never download the model, so after a change of `catalog.py` they could save the old one under the new key.
- [ ] **Step 2: Check.** `uv run --locked pytest tests/architecture/test_ci_matrix.py -q` passes. `git merge-tree --write-tree HEAD v2-phase-<id>` reports no conflict for `5b`, `8c` and `8d`.
- [ ] **Step 3: Commit**, `ci: cache the docling model on Linux`.
- [ ] **Step 4: Run the project review** (`/review`) and fix confirmed blockers.
- [ ] **Step 5: Ask Paul to push and open the PR.** Don't merge while a delivery is between `ready` and merged.
- [ ] **Step 6: Measure.** Put a table in the PR: the times of `workspace`, `browser` and `macos` and the whole run, for the last three successful runs on `main` before this and three runs of the PR (`gh run rerun <id>` for the second and third). Expected: `workspace` 6 to 10 minutes and `browser` 5 to 8, which are estimates. If either isn't at least a third shorter, find out why before merging. Note for each run whether the model cache was hit, and compare `macos` only between runs that hit it. Read earlier attempts with `gh run view <id> --attempt <n>`. Check that no test is newly skipped.

---

## Second PR: rules and shorter waits

### Task 3: `deliver ci` returns when there is something to do

**Files:**
- Modify: `factory/src/github.ts` (`CiOutcome`, `ci`), `factory/src/run.ts` (`remember`), `factory/src/cli.ts`
- Test: `factory/test/deliver.test.ts`, `tests/architecture/test_ci_matrix.py`

**Interfaces:**
- Produces: `export const SLOW_JOBS = ["workspace", "browser", "macos"]` in `github.ts`.
- Produces: `CiOutcome.result` also takes `"failing"` and `"review"`. New optional fields: `job?: { id: number; name: string }` and `blockers?: Finding[]` with `failing`, `since?: string` with `review`.
- Produces: `ci(root, { wait, write, bind, whole = false })`. `deliver ci --wait` sets `whole`.
- Produces: `export const knownBlockers = (run: Run): Finding[]` in `run.ts`: the open blockers of a review whose `head` is `run.head`, otherwise none. Task 4 uses it.
- Produces: `remember(root, command, { refused, outcome })`. With `outcome`, the history entry holds it instead of the recorded CI result.

- [x] **Step 1: Write the failing tests.** `published(t)` also answers `run view` with `{ jobs: [] }`, so the present tests keep waiting. A helper `running(f, ...jobs)` sets `run list` to an unfinished run and `run view` to its jobs. A `wait` that throws "still waiting" shows that nothing was returned.
  - `ci asks for the review once every short job has passed`: with `web` passed and `py (rag)` still running it waits. With only `web` listed it waits, and with only the three slow jobs too. With all three slow jobs running, `web` passed and `py (rag)` skipped it returns `{ result: "review", runId: 5, attempt: 1 }`, `run.ci` stays `null` and the next step is still `ci`. After `review(...)` is recorded it waits again, and a finished run then leads to `ready`.
  - `a rerun that is under way replaces the recorded failure`: attempt 1 is recorded as failed and attempt 2 runs with its short jobs passed. `ci` returns `review` with attempt 2, and the next step is `ci`, before and after the review is recorded.
  - `a difference noted while CI runs holds the review back`: the note is added inside `wait`. `ci` keeps waiting, and the next step is `ask`.
  - `an early review after a fix starts from the last one`: the result has `since`, the commit of the last review.
  - `ci names the first job that failed, before the review`: for `failure`, `cancelled` and `timed_out`, with an attempt of 2 as well, it returns `failing` with that attempt and the job's id and name. Nothing is recorded. With `whole: true` it waits.
  - `a failed job brings the blockers of a review of the same commit`: `failing` has `blockers`, without the advice.
  - `landing waits for the whole run`: with `run.landing` set, a failed job and passed short jobs return nothing early.
  - `the history keeps an outcome that isn't recorded`: `remember(root, ["ci"], { outcome })` writes `outcome` and no `ci`.

  In `tests/architecture/test_ci_matrix.py` add `test_the_jobs_a_review_does_not_wait_for_exist`: read `SLOW_JOBS` from `factory/src/github.ts` the way `test_what_a_blocker_breaks_has_the_same_words_everywhere` reads `BREAKS`. The list is exactly the three names, and each is a job key in `ci.yml` without a `strategy:` or a `name:` of its own, because GitHub would then report another name.

- [x] **Step 2: Run them.** `node --test --test-name-pattern="<part of the name>" test/deliver.test.ts` in `factory`. Expected: they fail, except `landing waits for the whole run`, which guards what must not change.

- [x] **Step 3: Implement.** In the wait loop, after the finished-run branch, when a run was found, `whole` is false and `run.landing` is unset, read `gh run view <id> --json jobs` and decide in this order, from the record as it is now and not as it was before the wait:
  1. a completed job whose conclusion isn't `success`, `skipped` or `neutral`: `failing`
  2. this commit has a review, a difference from the spec is undecided, a slow job isn't listed yet, no other job is listed yet, or one of those isn't completed: keep waiting
  3. otherwise: `review`

  Return either through `write` after `currentRun()`, like the other unrecorded outcomes. If the record holds a CI result for this commit, set it to `null` in the same `write`: that run has been started again. In `cli.ts`, `ci` accepts `--wait` and nothing else, every outcome but `passed` and `failed` goes to `remember` as `outcome`, and `review` exits with 0 like `passed`.

- [x] **Step 4: Run** `pnpm check` and the tests whose names match `ci|CI|review|landing|history`, then the architecture test. Expected: pass.
- [x] **Step 5: Commit**, `feat(factory): act on CI before its slow jobs end`.

### Task 4: The next step after an early review

**Files:**
- Modify: `factory/src/run.ts` (`Next`, `nextAfterTasks`)
- Test: `factory/test/deliver.test.ts`

**Interfaces:**
- Consumes: `knownBlockers` from Task 3.
- Produces: `{ step: "fix-ci"; runId: number; attempt: number; blockers?: Finding[] }`.

- [x] **Step 1: Write the failing tests:**
  - `a difference from the spec is asked while CI runs`: on a published run without a CI result, an undecided difference gives `ask`, and `ci` once it is decided.
  - `a failed run brings the blockers of a review of the same commit`: `fix-ci` has `blockers`. After `round ci`, `round review`, one commit and `fix`, the next step is `publish`, then `ci` once it is pushed. It is never `fix-review`.
  - Extend `landing waits for the whole run`: a difference noted while landing still gives `ci` first.
- [x] **Step 2: Run them.** Expected: they fail, except the landing test.
- [x] **Step 3: Implement.** Outside a landing, the question about differences comes right after `publish` and before `ci`. During a landing its place stays as it is. `fix-ci` carries `knownBlockers(run)` when there are any and no `landing` is set.
- [x] **Step 4: Run** `pnpm check` and the whole of `pnpm test`, because the order of steps touches every state. It takes about 5 minutes on a busy Mac. Expected: pass, with no existing assertion changed.
- [x] **Step 5: Commit**, `feat(factory): ask about differences while CI runs`.

### Task 5: What the agents do with it

**Files:**
- Modify: `.claude/skills/deliver/SKILL.md` (rows `ci`, `fix-ci` and `check-fix`), `.claude/agents/ci-fixer.md`, `.claude/skills/review/protocol.md` (Safe checks), `factory/README.md` (Deliver)
- Test: `tests/architecture/test_delivery_agents.py`

- [x] **Step 1: Write the failing test** `test_deliver_acts_on_ci_before_it_ends`: the `ci` row names `review`, `failing` and `since`. The `fix-ci` row names `deliver ci --wait`, `--log-failed` and `blockers`, and the `check-fix` row names open blockers. `ci-fixer.md` contains `--allow-escape-sequences` and `actions/jobs/<job id>/logs`. The protocol contains "CI that hasn't finished isn't a gap".
- [x] **Step 2: Run it.** Expected: it fails.
- [x] **Step 3: Edit the text.**
  - **`ci` row**, before `conflicted`: "On `review`, every short job has passed: do the `review` step now, with the `since` it gives, if any, then run `deliver ci` again. On `failing`, do the `fix-ci` step for the `job` it names."
  - **`fix-ci` row, the change caused it:** give the `ci-fixer` the run ID and the job, if one is named, and ask for the cause, as today. If `blockers` is set, next do the first half of `fix-review`, before anything is committed: a `review-fixer` checks them, Paul decides disputes, and waivers and deferrals are recorded with `deliver review`. After a commit the script refuses that report, and a lost waiver would let the PR merge without Paul. Then run `deliver round ci` and, if confirmed blockers remain, `deliver round review`. The `ci-fixer` commits its fix, then the `review-fixer` its own, and only then `deliver fix` runs, so one push holds both.
  - **`fix-ci` row, the change didn't cause it:** after `failing`, run `deliver ci --wait` first, because GitHub reruns a job only once the run is over. Then have the same `ci-fixer` read every failure of the finished run with `gh run view <id> --log-failed`. Rerun only if the change caused none of them.
  - **`check-fix` row:** if the review in the run record covers the accepted `head` and has open blockers the new commits don't fix, a session ended between the two fixes. Have a `review-fixer` finish them, then run `deliver fix`.
  - **`ci-fixer.md`:** for a named job, read `gh api --allow-escape-sequences repos/{owner}/{repo}/actions/jobs/<job id>/logs`. `gh run view --log-failed` refuses while the run goes on, and without the option `gh` prints an error instead of the log.
  - **Protocol**, after "trusted CI for the exact revision": "CI that hasn't finished isn't a gap, and doesn't make a review partial: the PR can't merge until it is green. Name a criterion that only a CI job can prove, and the job."
  - **README**, Deliver: "waits for CI, runs the ten reviewers" becomes the new order: the review starts once the short CI jobs have passed, a failed job is looked at while the others run, and the merge still needs every job green. In the diagram, the edge from `ci` to `review` says "short jobs passed", and landing needs the whole run.
- [x] **Step 4: Run** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: pass.
- [x] **Step 5: Commit**, `docs(factory): start the review before the slow CI jobs end`.

### Task 6: Which tests agents run

**Files:**
- Modify: `AGENTS.md` (Working rules), `.claude/agents/implementer.md` (step 5), `review-fixer.md`, `ci-fixer.md`, `phase-lead.md`, `plan-checker.md`, `.claude/skills/phase/SKILL.md` (step 5), `.claude/skills/review/protocol.md` (Safe checks)
- Test: `tests/architecture/test_delivery_agents.py`

- [ ] **Step 1: Write the failing test** `test_ci_runs_the_full_suite_and_agents_do_not`: each of the eight files contains "CI runs the full suite". No `.md` file in `.claude/agents` or `.claude/skills` matches `(?i)(?<!never )run the full suite`.
- [ ] **Step 2: Run it.** Expected: it fails, because the phrase is missing.
- [ ] **Step 3: Edit the text.** `AGENTS.md` holds the rule, and the others say their own part of it. Each of the eight contains the words "CI runs the full suite":
  - **`AGENTS.md`:** "Run the tests a change affects: the ones the plan names, and those of any other module the change touched. CI runs the full suite. A change to macOS-specific code also runs its macOS tests that aren't marked `slow`, because CI runs those only on Linux." In the Checks block, `uv run --locked pytest` gets the comment `# the full suite: CI runs it, agents don't`.
  - **`implementer`:** the tests the task names, those of any other module its change touched, and `ruff` and `pyrefly` on changed Python.
  - **`review-fixer`:** the sentence "Run the full suite once, …" goes. The one before it stays.
  - **`ci-fixer`:** "Run the failing job's checks again" becomes the failing tests or the failing check, not the whole job.
  - **`phase-lead`:** "This replaces the full run `review-fixer` is told to make" goes, and "CI runs the full suite" replaces "CI runs that".
  - **`phase`**, in the plan rules: each task names the tests it needs, "watch it fail" names only the new ones, and no task orders a full suite, the last one included.
  - **`plan-checker`**, a new check: a step that orders a full suite, or tests its task can't affect, is a `conflict`.
  - **Protocol:** reviewers run single tests, never a whole folder.
- [ ] **Step 4: Run** the test file and `tests/architecture/test_agent_rules.py`. Expected: pass.
- [ ] **Step 5: Commit**, `docs(factory): leave the full test suite to CI`.

### Task 7: Agents run the checks, and plans name shared code

**Spec:** [Checks that agents run themselves](../specs/2026-12-24-agent-run-checks-design.md) for everything about checks, and "Code shared with other work" in this plan's own spec.

**Files:**
- Modify: `.claude/skills/phase/SKILL.md` (steps 4, 5 and 6), `.claude/skills/deliver/SKILL.md` (rows `task`, `publish`, `review` and `done`, and Rules), `.claude/agents/implementer.md`, `review-fixer.md`, `requirements-reviewer.md`, `plan-checker.md`, `factory/README.md` (Plan and Deliver), the newest file in `factory/retros/` on `main`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Produces: two optional lines in a plan's header.
  - ``**Approved runs:** Task 8: Create topic map, at most 2 runs``
  - ``**Shared code:** `<path>` `<function>` with `<phase>`; `<phase>` lands second``, where the second can be this phase
- Produces: the heading `## Live checks` in `implementer.md`. `review-fixer.md` points to it.

- [ ] **Step 1: Write the failing tests:**
  - `test_agents_run_every_check_they_can`: the phase skill contains `**Judgment:**`, `**Access:**`, `**Consequences:**` and `Check it for real`. `**Approved runs:**` is in the phase skill, the deliver skill, the implementer, the `review-fixer` and the plan-checker. `## Live checks` is in the implementer, and `Live checks` in the `review-fixer`. No `.md` file in `.claude/agents` or `.claude/skills` contains "needs Paul when it uses an account or quota" or "A gate that needs Paul, or inputs".
  - `test_a_plan_names_its_shared_code`: `**Shared code:**` is in the phase skill and the plan-checker.
- [ ] **Step 2: Run them.** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: both fail.
- [ ] **Step 3: Edit `phase`.**
  - **Step 4, Spec:** an agent runs every check, unless it is one of the three kinds in the design's "Who runs a check", copied with their bold names. Using the page, using the real Claude or being manual isn't a reason. A check an agent can run is an ordinary criterion. Only the others stand under "Paul", each with its reason beside it.
  - **Step 5, the rule about outside programs:** the first real run is the first step of the next task, as soon as the path works from end to end. "and that it needs Paul when it uses an account or quota" goes. The sentence about fakes stays.
  - **Step 5, a new rule:** the remaining agent checks form the last task, "Check it for real". Each check step says what to prepare, what to do, what to look for and the most real runs it may use. A behavior that a test can cover still gets its test.
  - **Step 5, a new rule:** `/phase` sets the limit on `**Approved runs:**` without asking: what the check needs, plus one repeat.
  - **Step 5, before the two plan-checkers start:** compare the plan's files with every other open plan and phase branch (`git worktree list`, `gh pr list`, `git diff origin/main...<branch>`). Name each function both change, and which phase lands second, on `**Shared code:**`. Generated files don't count.
  - **Step 6:** show Paul the approved runs, the checks left to them with each reason, and the shared code. Typing `/deliver` or `/wave` approves the runs with the plan.
- [ ] **Step 4: Edit the delivery texts.**
  - **`implementer`, step 2:** "A gate that needs Paul, or inputs you don't have" becomes: a gate that only Paul can pass, or inputs you don't have. A live check within `**Approved runs:**` isn't a reason to return `blocked`.
  - **`implementer`, new section `## Live checks`:** the design's "How an agent runs one", in full. Add that every started run counts, also a failed or stopped one, that the number used goes into the commit message and the note, also when the task isn't finished, and that a used-up limit, an unknown count or a failed sign-in is `blocked`.
  - **`review-fixer`:** a fix that can change what a live check covered repeats that check as `## Live checks` in `.claude/agents/implementer.md` says, within what is left of `**Approved runs:**`.
  - **`requirements-reviewer`:** evidence of a live check in a commit message counts for its criterion. The criterion is uncertain if a later commit changed what was checked, and unmet if something the step lists wasn't seen.
  - **`deliver`, Rules:** `**Approved runs:**` is Paul's standing permission. The limit covers the whole delivery, across agents and sessions: tell each new `implementer` or `review-fixer` what is left. Ask Paul when it is used up, when it isn't known how many runs were used, or when sign-in fails. It never allows paid usage, and a usage limit is waited out as below.
  - **`deliver`, `publish` row:** right after creating the PR, and only then, ask for the checks left to Paul, all in one dialog, each with its number and reason, so CI runs meanwhile. In Rules, the sentence about pending manual criteria then covers only these. Paul never confirms a check an agent ran.
  - **`deliver`, `task` row:** pass on the runs that are left. **`review` row:** `requirements-reviewer` also gets the commits that hold the evidence. **`done` row:** one line for each agent check, with the runs used.
  - **`plan-checker`, new checks:** a check left to Paul without one of the three reasons, or that an agent could run, is a `conflict`. A real run without a limit on `**Approved runs:**`, or a check step that doesn't say what to look for, is `missing`. So is a function that another open plan or phase branch also changes and `**Shared code:**` doesn't name. Check 8 stays, with "gate" replaced by "step".
  - **README:** Plan gets one sentence each for the approved runs, the checks left to Paul and the shared code. Deliver says that agents run the live checks and record what they saw.
  - **Newest retrospective**, two "Check next time" lines. First: compare CI failures and test time with 8a and 9a. If failures that a local run would have caught cost more than the rules save, change the rules. Second: list every question Paul was asked that an agent could have settled, and every fault Paul found that an agent's check had passed. Any of the second kind reopens the idea of a separate checker agent.
- [ ] **Step 5: Run** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: pass.
- [ ] **Step 6: Try the new `plan-checker`** on `docs/superpowers/plans/2026-12-22-v2-phase-8d-new-page.md`, on `main` by then. A session keeps the agent files it started with, so start a `plan-checker` that is told to read the changed `.claude/agents/plan-checker.md` first and follow it. Expected: it reports the gate of Task 10 as a check an agent can run, and accepts criterion 41, the real study session, as Paul's. If not, correct its text and try once more. The 8d plan stays as it is.
- [ ] **Step 7: Commit**, `docs(factory): let agents run every check they can`.
- [ ] **Step 8: Run the project review** (`/review`), fix confirmed blockers, and ask Paul to push and open the PR. Paul merges it.
