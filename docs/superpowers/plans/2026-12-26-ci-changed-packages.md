# CI for changed packages Implementation Plan

> **How this is built (Paul, 2026-12-26):** in one session. That session starts one Sonnet subagent, which does Tasks 1 to 5 in order and commits each one. The session then reads the commits against this plan, runs the named tests itself, and does Task 6. There is no review after each task: `/review` checks the whole branch at the end. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A PR runs only the CI jobs its files can affect, and a full run takes about 10 minutes instead of 19.

**Architecture:** A first job, `changes`, runs a standard-library script that compares the PR with its target, looks the files up in a table and prints the jobs to run. Every other job is skipped unless it is named. Architecture tests compare the table with what the tests really import and open. The slow jobs run their tests side by side, and `macos` is split in two.

**Tech Stack:** GitHub Actions, Python standard library, pytest with `pytest-xdist` 3.9, the factory's TypeScript.

**Spec:** [CI: run only what a change can affect, and faster](../specs/2026-12-26-ci-changed-packages-design.md)

## Global Constraints

- Start only after `safe-files` is merged, on `ci-changed-packages` with `origin/main` merged in. One PR, built in a normal session: `/deliver` refuses changes to `factory/`.
- A run always starts. Never add `paths` or `paths-ignore` to `ci.yml`.
- An unknown path, or a comparison that can't be made, runs everything. If the script crashes, the run is red.
- `workspace`, `browser`, `macos` and `macos-models` get no `name:` and no `strategy:`. The factory finds them by name.
- The script needs no install step and works on Python 3.11.
- `pytest-xdist` is used only in CI commands. Never put `-n` in `pyproject.toml`.
- Never loosen what a test checks to make it pass side by side.
- Run only the tests named here. CI runs the full suite.
- Pushing, opening a PR and merging each need Paul's yes.

## Review Focus

1. A PR that only deletes files: the jobs of the deleted files still run.
2. A file name with a space or `ă`: it is matched like any other, not read as an unknown path.
3. A folder whose name only starts like a known one, such as `services/ragtime/`: unknown, so everything runs.
4. Docs changed together with one package: that package's jobs run.
5. A push to `main` whose earlier commit GitHub no longer has: everything runs.

Task 1 tests all five.

## Files

| File | Responsibility |
| --- | --- |
| `tooling/ci_jobs.py` (new) | The table, and which jobs a set of files needs |
| `tests/architecture/test_ci_jobs.py` (new) | How the script decides |
| `tests/architecture/test_ci_table.py` (new) | The table matches the repository |
| `tests/architecture/test_ci_matrix.py` | Each test folder has one main job; the names the factory relies on |
| `.github/workflows/ci.yml` | `changes`, `quick`, the conditions, tests side by side, two macOS jobs |
| `tests/architecture/test_website_documents.py` (new), `tests/web/test_crawlers.py` | The check that linked docs exist moves to the first |
| `pyproject.toml`, `uv.lock` | `pytest-xdist` and the `models` marker |
| `factory/src/github.ts`, `factory/test/deliver.test.ts` | `macos-models` counts as slow |
| `AGENTS.md` | What CI runs |

---

### Task 1: The script

**Files:**
- Create: `tooling/ci_jobs.py`
- Test: `tests/architecture/test_ci_jobs.py`

**Interfaces:**
- Produces:
  - `PACKAGES: dict[str, str]`, a package's short name to its folder
  - `JOBS: dict[str, tuple[str, str]]`, a job to its packages and its other paths, both separated by spaces
  - `EVERYTHING`, `QUICK`, `NOTHING`: `str`, paths separated by spaces
  - `PY: dict[str, tuple[str, str]]`, a matrix entry to its source folder and its test folder
  - `covers(entries: str, path: str) -> bool`
  - `jobs_for(files: list[str] | None, on_main: bool = False) -> set[str]`
  - `changed_files(base: str) -> list[str] | None`
  - `main() -> None`

- [x] **Step 1: Write the failing tests**

`every = {*JOBS, "quick"}`. Parametrize `test_a_change_runs_only_what_it_can_affect(files, jobs)`:

| `files` | `jobs` |
| --- | --- |
| `docs/superpowers/plans/x.md`, `README.md` | none |
| `docs/v2/parity.md` | `quick` |
| `.claude/skills/phase/SKILL.md` | `quick` |
| `web/src/app.css` | `quick`, `web` |
| `factory/src/run.ts` | `quick`, `factory` |
| `apps/ui/src/app.html` | `quick`, `ui`, `browser` |
| `services/bridge/src/x.py` | `quick`, `workspace`, `browser`, `macos`, `linux-sandbox`, `py (bridge)`, `py (cli)`, `windows` |
| `docs/a.md`, `packages/telemetry/ă b.py` | the same set as `packages/telemetry/x.py` alone, and not empty |
| `uv.lock` | `every` |
| `services/ragtime/x.py` | `every` |
| `brand-new.toml` | `every` |

```python
def test_no_comparison_runs_everything():
    assert jobs_for(None) == every


def test_main_runs_everything_unless_only_docs_changed():
    assert jobs_for(["docs/superpowers/plans/x.md"], on_main=True) == set()
    assert jobs_for(["docs/v2/parity.md"], on_main=True) == {"quick"}
    assert jobs_for(["web/src/app.css"], on_main=True) == every
```

With a temporary Git repository (`monkeypatch.chdir`), for `changed_files("HEAD^1")`:

- `test_a_rename_counts_at_both_paths`: rename `a.py` to `ă b.py`; the result, sorted, is `["a.py", "ă b.py"]`.
- `test_a_deleted_file_counts`: delete `a.py`; the result is `["a.py"]`.
- `test_a_commit_git_does_not_have_gives_none`: `changed_files("0" * 40) is None`.

For `main()`, with `GITHUB_OUTPUT` a temporary file, and `changed_files` replaced:

- `test_the_output_names_the_jobs_and_the_matrix`: for `["packages/client/x.py"]`, `jobs` holds `py`, `workspace` and `quick` but no name starting with `py (`, and `py` holds `{"name": "client", "src": "packages/client", "tests": "tests/client"}` and no entry named `telemetry`.
- `test_no_python_job_leaves_an_empty_matrix`: for `["web/x"]`, `jobs` has no `py`, and `py` is `[]`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --locked pytest tests/architecture/test_ci_jobs.py -q`
Expected: `ModuleNotFoundError: No module named 'tooling.ci_jobs'`

- [x] **Step 3: Write `tooling/ci_jobs.py`**

The table, checked with no gaps against the imports after `activity`, `search-fusion` and `safe-files` had merged (2026-12-26):

```python
PACKAGES = {
    "cli": "apps/cli",
    "mcp": "apps/mcp",
    "server": "apps/server",
    "client": "packages/client",
    "contracts": "packages/contracts",
    "telemetry": "packages/telemetry",
    "bridge": "services/bridge",
    "rag": "services/rag",
    "sandbox": "services/sandbox",
}
ANY = " ".join(PACKAGES)
RUNS = "tests/runs.py tests/fake_agent.py"
STUBS = "tests/rag/conftest.py tests/rag/stub_fetcher.py tests/rag/stub_worker.py"

JOBS = {
    "py (cli)": (
        ANY,
        "tests/cli tests/fixtures tests/server/bundles.py tests/rag/conftest.py"
        f" tests/rag/test_retrieval.py {RUNS}",
    ),
    "py (mcp)": (
        "mcp server rag contracts telemetry",
        "tests/relay tests/fixtures tests/fake_agent.py tests/server/stub_service.py"
        " tests/integration/test_agent_calls.py tests/integration/test_run_scope.py"
        " tests/integration/test_topic_map.py",
    ),
    "py (server)": ("server rag contracts telemetry", "tests/server"),
    "py (client)": ("client contracts", "tests/client"),
    "py (contracts)": ("server rag contracts telemetry", "tests/contracts tests/fixtures"),
    "py (telemetry)": ("telemetry contracts", "tests/telemetry"),
    "py (rag)": ("server rag contracts telemetry", "tests/rag tests/fixtures bench/retrieval"),
    "py (sandbox)": ("sandbox contracts telemetry", "tests/sandbox"),
    "py (bridge)": (
        "bridge mcp sandbox contracts telemetry",
        "tests/bridge tests/fake_agent.py tests/sandbox/test_seatbelt.py",
    ),
    "workspace": (
        ANY,
        f"bench tests/bench tests/integration tests/e2e tests/security tests/fixtures {RUNS}"
        f" {STUBS} tests/linux_bridge.py tests/bridge/test_profiles.py tests/sandbox/linux.py"
        " tests/server/__init__.py tests/server/bundles.py tests/server/fakes.py"
        " tests/server/stub_service.py tests/server/test_handlers.py tests/server/test_scan.py",
    ),
    "browser": (
        ANY,
        "apps/ui tests/browser tests/integration tests/fixtures"
        f" tests/server/bundles.py tests/server/stub_service.py {RUNS}",
    ),
    "ui": ("server contracts", "apps/ui"),
    "web": ("", "web tests/web"),
    "factory": ("", "factory"),
    "macos": (
        ANY,
        "tests/bridge tests/cli tests/e2e tests/integration tests/sandbox tests/fixtures"
        f" tests/linux_bridge.py tests/rag/test_engine.py tests/rag/test_retrieval.py {RUNS} {STUBS}",
    ),
    "windows": (
        ANY,
        "tests/rag tests/server tests/client tests/cli tests/integration/test_cache.py"
        f" tests/fixtures bench/retrieval {RUNS}",
    ),
    "linux-sandbox": (
        "bridge mcp server rag sandbox contracts telemetry",
        "tests/sandbox tests/e2e tests/fixtures tests/linux_bridge.py"
        f" tests/bridge/test_profiles.py tests/integration/test_runs.py {RUNS} {STUBS}",
    ),
}
EVERYTHING = (
    ".github/workflows/ci.yml tooling/ci_jobs.py pyproject.toml uv.lock .python-version"
    " tests/__init__.py tests/conftest.py tests/worker.py"
)
QUICK = (
    "docs/v2 docs/agents docs/superpowers/specs/2026-12-09-v2-architecture-design.md"
    " AGENTS.md CLAUDE.md .claude tests/architecture tooling lefthook.yml"
    " .github/workflows/web.yml .github/hooks .impeccable"
)
NOTHING = "docs README.md PRODUCT.md LICENSE"
```

`PY` pairs each `py (…)` name with its package folder and `tests/<name>`, except `mcp`, whose tests are in `tests/relay`.

`covers` is true for the entry itself or anything below it. `jobs_for` takes the first rule that fits a file:

1. `EVERYTHING`: return every job.
2. Rows of `JOBS` that cover it: those jobs and `quick`.
3. `QUICK`: `quick`.
4. `NOTHING`: no job.
5. Otherwise: return every job.

With `on_main`, any result beyond `quick` becomes every job.

`changed_files` runs `git diff --name-only --no-renames -z <base> HEAD`, and returns `None` when Git fails. `main` reads the environment variables `BASE` and `GITHUB_EVENT_NAME` (`push` means `main`), appends the lines `jobs=<JSON list>` and `py=<JSON list>` to `GITHUB_OUTPUT`, and prints the files and the jobs to the log. In `jobs`, all `py (…)` names become one `py`.

- [x] **Step 4: Run the tests and see them pass**

Run: `uv run --locked pytest tests/architecture/test_ci_jobs.py -q`
Expected: all pass

- [x] **Step 5: Commit**

```bash
git add tooling/ci_jobs.py tests/architecture/test_ci_jobs.py
git commit -m "feat(ci): work out the jobs a change can affect"
```

---

### Task 2: The table can't go stale

**Files:**
- Test: `tests/architecture/test_ci_table.py`

**Interfaces:**
- Consumes: `PACKAGES`, `JOBS`, `EVERYTHING`, `NOTHING`, `PY`, `covers`, `jobs_for`
- Produces: `used(files: list[str]) -> tuple[set[str], set[str]]`, the packages and the repository files those test files need. Task 5 uses it.

- [x] **Step 1: Write `used`**

It walks from the given files, reading each with `ast`:

- **Packages:** `groundly_<name>` imports, at any depth in the file, plus those packages' `groundly-*` dependencies in `pyproject.toml`, followed to the end.
- **Files it loads:** imported modules under `tests`, `bench` and `tooling`, and the `conftest.py` of the file's own folder. Each is walked too.
- **Files it opens:** paths built from `Path(__file__)` with `.parents[N]`, `.parent` or `with_name`, including through a constant such as `TESTS / "rag" / "stub_worker.py"`. Python files found this way are walked too. A path that is only the repository or `tests/` itself is ignored.
- **`tests/conftest.py`** counts only if a file imports it, or a test or fixture takes a parameter named after one of its fixtures that isn't `autouse`, and no fixture of that name is defined closer.

- [x] **Step 2: Test `used` on small inputs**

With files written to a temporary root (give `used` a `root: Path = ROOT` parameter):

- `test_a_helper_brings_its_packages`: `tests/a/test_x.py` imports `tests.helper`, which imports `groundly_rag`; `rag` is in the packages.
- `test_a_file_opened_by_path_counts`: `Path(__file__).parents[1] / "rag" / "stub.py"` gives `tests/rag/stub.py`.
- `test_the_shared_conftest_counts_only_when_used`: a test without parameters doesn't bring it, a test with the parameter `core` does.

- [x] **Step 3: Compare the table with the repository**

A job's test files are:

| Job | Files |
| --- | --- |
| `py (…)`, `browser`, `web` | its folder |
| `workspace` | `tests/bench`, `tests/integration`, `tests/e2e`, `tests/security` |
| `windows`, `linux-sandbox` | every `tests/…py` path in its block of `ci.yml`, plus `tests/sandbox/follow_commands.py` for the second |
| `macos` | every test file that contains `mark.slow` |

- `test_a_job_lists_every_package_its_tests_use`, one case per job: `packages - set(JOBS[job][0].split()) == set()`.
- `test_a_job_lists_every_file_its_tests_need`, one case per job: every file is covered by the job's paths or by `EVERYTHING`.
- `test_every_package_is_in_the_table`: `set(PACKAGES.values())` equals `tool.uv.workspace.members` in `pyproject.toml`.
- `test_every_test_folder_has_a_job`: for each folder under `tests/` with a `test_*.py`, except `architecture`, `jobs_for([f"{folder}/test_new.py"])` is neither every job nor only `quick`.
- `test_a_doc_that_a_test_reads_runs_something`: for every string in a test file that contains `/`, ends in `.md` and is a tracked file, `jobs_for([path])` isn't empty.

- [x] **Step 4: Prove that the comparison can fail**

Run: `uv run --locked pytest tests/architecture/test_ci_table.py -q`
Expected: all pass

Then remove `mcp` from the packages of `py (bridge)` and `tests/fake_agent.py` from the paths of `py (mcp)`, run it again, and expect one failure for each that names what is missing. Undo both.

- [x] **Step 5: Commit**

```bash
git add tests/architecture/test_ci_table.py
git commit -m "test(ci): compare the job table with what the tests use"
```

---

### Task 3: CI skips what a change can't affect

**Files:**
- Modify: `.github/workflows/ci.yml`, `tests/architecture/test_ci_matrix.py`, `tests/web/test_crawlers.py:89-98`, `AGENTS.md:44`, `AGENTS.md:56`
- Create: `tests/architecture/test_website_documents.py`

**Interfaces:**
- Consumes: the outputs `jobs` and `py` of `tooling/ci_jobs.py`; `JOBS`, `PY`
- Produces: the jobs `changes` and `quick`

- [x] **Step 1: Write the failing tests in `test_ci_matrix.py`**

- `test_every_job_waits_for_the_choice`: the jobs in `ci.yml` are `changes`, `quick`, `py` and every name in `JOBS` that doesn't start with `py (`. Each one except `changes` contains `needs: changes` and `if: contains(fromJSON(needs.changes.outputs.jobs), '<its name>')`.
- `test_a_run_always_starts`: the text before `jobs:` contains neither `paths:` nor `paths-ignore:`.
- `test_every_test_file_is_run_by_exactly_one_ci_job` counts a folder in `ci.yml` plus in the test folders of `PY`.

Run: `uv run --locked pytest tests/architecture/test_ci_matrix.py -q`
Expected: the first fails because `changes` and `quick` don't exist

- [x] **Step 2: Add `changes` and `quick`**

```yaml
concurrency:
  group: ci-${{ github.event.pull_request.number || github.run_id }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  changes:
    runs-on: ubuntu-latest
    outputs:
      jobs: ${{ steps.choose.outputs.jobs }}
      py: ${{ steps.choose.outputs.py }}
    env:
      # A PR is checked out merged into its target, so the first parent is the target.
      BASE: ${{ github.event_name == 'push' && github.event.before || 'HEAD^1' }}
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 2
      - if: github.event_name == 'push'
        run: git fetch --depth=1 origin "$BASE" || true # without it, everything runs
      - id: choose
        run: python3 tooling/ci_jobs.py
```

`quick` runs, after `uv sync --locked`: `ruff check .`, `ruff format --check .`, `lint-imports`, and `pytest tests/architecture -m "not slow" -q`, each through `uv run --locked`. Remove those four from `workspace`.

- [x] **Step 3: Give every other job its condition**

Add `needs: changes` and its `if`. The matrix of `py` becomes `include: ${{ fromJSON(needs.changes.outputs.py) }}`, and its commands keep using `matrix.src`, `matrix.tests` and `matrix.name`.

- [x] **Step 4: Drop the uv cache on Linux x86**

`enable-cache: false` for `setup-uv` in `quick`, `py`, `workspace`, `browser` and `web`, with the comment `# Restoring 3 GB takes longer than downloading.` `windows` keeps its cache.

- [x] **Step 5: Move the check of the linked docs**

`test_website_documents.py` gets `test_every_document_llms_txt_links_exists`: every link in `web/static/llms.txt` that starts with `https://raw.githubusercontent.com/paulhondola/groundly/main/` names a file in the repository, and there is at least one. Remove the loop over `documents` and its `is_file` assertion from `test_crawlers.py`, and rename that test to `test_llms_txt_names_every_page_and_the_documents`.

- [x] **Step 6: Update `AGENTS.md`**

- Line 44: `# the full suite: CI runs it on main, agents don't`
- Line 56: replace "CI runs the full suite." with "CI runs the full suite on `main`, and on a PR every job the change can affect."

- [x] **Step 7: Run the tests**

Run: `uv run --locked pytest tests/architecture -q` and `uvx --from actionlint-py actionlint .github/workflows/ci.yml`
Expected: all pass, and `actionlint` prints nothing. If it only complains about an unknown `ubuntu-26.04` runner, that is its own list being old.

- [x] **Step 8: Commit**

```bash
git add .github/workflows/ci.yml AGENTS.md tests/architecture tests/web/test_crawlers.py
git commit -m "feat(ci): run only the jobs a change can affect"
```

---

### Task 4: Tests side by side

**Files:**
- Modify: `pyproject.toml:49-58`, `uv.lock`, `.github/workflows/ci.yml` (`workspace`, `browser`, `web`)

- [x] **Step 1: Add the dependency**

Run: `uv add --dev "pytest-xdist>=3.9"`
Expected: only `pytest-xdist` and `execnet` are new in `uv.lock`

- [x] **Step 2: Fetch the test models before the workers start**

In `workspace` and `browser`, after the model cache:

```yaml
      # Before the workers start: each would download its own copy.
      - run: >-
          uv run --locked python -c "from pathlib import Path;
          from groundly_rag.models.store import default_store;
          default_store(Path.home() / '.cache' / 'groundly-tests').ensure(['docling'])"
```

- [x] **Step 3: Turn it on**

Add `-n 4 --dist worksteal --durations=15` to the pytest commands of `workspace`, `browser` and `web`.

- [x] **Step 4: Check a sample on this Mac**

Run: `uv run --locked pytest tests/browser/test_status_group.py tests/integration/test_events.py tests/integration/test_questions.py tests/security/test_perimeter.py -n 3 --dist worksteal -q`
Expected: all pass

- [x] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock .github/workflows/ci.yml
git commit -m "perf(ci): run the slow suites side by side"
```

---

### Task 5: Two macOS jobs

**Files:**
- Modify: `pyproject.toml` (markers), `tests/e2e/test_acceptance.py:20`, `tests/rag/test_engine.py:580,682`, `.github/workflows/ci.yml` (`macos`), `tooling/ci_jobs.py`, `tests/architecture/test_ci_matrix.py`, `tests/architecture/test_ci_table.py`, `factory/src/github.ts:48`, `factory/test/deliver.test.ts:551`

**Interfaces:**
- Consumes: `JOBS`, `used`
- Produces: the job `macos-models` and the pytest marker `models`

- [x] **Step 1: Write the failing tests**

- In `test_ci_matrix.py`, the pinned list becomes `["workspace", "browser", "macos", "macos-models"]`.
- `test_the_macos_jobs_share_out_every_slow_test`: the block of `macos` contains `pytest -m "slow and not models" -q`, and the block of `macos-models` contains `pytest -m "slow and models" -q`. Neither command names a file or folder, so together they run every slow test.
- `test_a_models_test_is_slow`: every test file that contains `mark.models` also contains `mark.slow`.
- In `test_ci_table.py`, `macos-models` gets the files that contain `mark.models`.
- In `deliver.test.ts`, `slowJobs` gets `"macos-models"`.

Run: `uv run --locked pytest tests/architecture/test_ci_matrix.py tests/architecture/test_ci_table.py -q` and `pnpm test` in `factory/`
Expected: the new and changed Python tests fail because the job doesn't exist, and "ci asks for the review once every short job has passed" fails in the factory

- [x] **Step 2: Mark the tests that load the large models**

Add `"models: loads the real embedding or reranking models"` to `markers`. Mark all of `test_acceptance.py` and the two slow tests in `test_engine.py` with `slow` and `models`.

- [x] **Step 3: Split the job**

`macos-models` is today's `macos` with the new `-m`, and keeps its model cache. `macos` needs only Docling, so its cache key becomes `docling-${{ runner.os }}-<the same hash>` with `docling-${{ runner.os }}-` as its restore key. That avoids restoring 5 GB. Both get `--durations=20` and the condition from Task 3.

- [x] **Step 4: Add it to the table and the factory**

In `JOBS`: `"macos-models": (ANY, "tests/e2e tests/rag tests/fixtures bench/retrieval")`. In `github.ts`: `SLOW_JOBS = ["workspace", "browser", "macos", "macos-models"]`. In `test_ci_jobs.py`, the `services/bridge` case gains `macos-models`.

- [x] **Step 5: Run the tests**

Run: `uv run --locked pytest tests/architecture -q`, `uv run --locked pytest --collect-only -q -m "slow and models"`, and `pnpm check && pnpm test` in `factory/`
Expected: all pass, and the collection lists only `test_acceptance.py` and `test_engine.py`

- [x] **Step 6: Commit**

```bash
git add pyproject.toml tests .github/workflows/ci.yml tooling/ci_jobs.py factory/src/github.ts factory/test/deliver.test.ts
git commit -m "perf(ci): split the macOS job by the models it loads"
```

---

### Task 6: Trial on GitHub

**Files:**
- Modify: `docs/superpowers/specs/2026-12-26-ci-changed-packages-design.md` (the results)

- [ ] **Step 1: Ask Paul before anything is public**

One question, covering all of it: push the branch, open a draft PR, and open and close four throwaway PRs that target the branch.

- [ ] **Step 2: Run the full set five times**

The PR changes `ci.yml`, so its run has every job. After it ends, run `gh run rerun <run>` four more times, one after another. For each attempt, record every job's time and result.

Expected: five green attempts, with no attempt over 12 minutes. The first attempt on the new `docling-macOS` cache key may be slower: say so, and run a sixth instead of counting it.

- [ ] **Step 3: Settle what isn't good enough**

- **A random failure:** use superpowers:systematic-debugging. Fix a test that wrongly assumes a quiet machine, without loosening what it checks, then start the five attempts again.
- **A macOS job over 12 minutes:** use the `--durations` lists to move whole test files between the two jobs with the `models` marker, and reword the marker if it then covers more than models.
- **Anything else, or a job that stays unstable or over 12 minutes:** stop and tell Paul, with the times, before that job is split over more machines.

- [ ] **Step 4: Check the skipping**

Four throwaway PRs that target `ci-changed-packages`, each adding one comment or line:

| File | Jobs that run besides `changes` |
| --- | --- |
| a plan in `docs/superpowers/plans/` | none, and the run is green in under 1 minute |
| `web/src/app.css` | `quick`, `web` |
| `factory/src/claim.ts` | `quick`, `factory` |
| `services/bridge/src/groundly_bridge/app.py` | `quick`, `workspace`, `browser`, `macos`, `macos-models`, `linux-sandbox`, `windows`, `py (bridge)`, `py (cli)` |

For the docs PR, also check that `gh run list --workflow ci.yml --commit <head> --event pull_request` reports `success`, because the factory looks for exactly that. Close all four and delete their branches.

- [ ] **Step 5: Write the results into the spec**

Add a short "Results" section with the median time of each slow job and the wait of each row in the spec's Goals table. Correct any target the trial disproved.

- [ ] **Step 6: Commit and hand over**

```bash
git add docs/superpowers/specs/2026-12-26-ci-changed-packages-design.md
git commit -m "docs(ci): record the trial"
```

Run the project review (`/review`) on the PR. Give Paul the times and the review's result. The merge is Paul's decision: it makes every open PR update and run CI again.
<!-- trial -->
