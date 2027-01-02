# CI: run only what a change can affect, and faster

Status: approved on 2026-12-26.

A pull request runs only the CI jobs its files can affect. The slow jobs run their tests side by side.

## Why

Every push starts all 20 jobs and takes about 19 minutes, even for a change to one document. Paul wants CI to run only for the changed packages and the packages that use them, and not at all for docs.

The repository is public, and GitHub billed 0 minutes for the run that was checked. So the gain is waiting time, not money.

Medians of 16 green runs, 2026-12-25 and 26, in minutes: `browser` 19.0, `macos` 15.6, `workspace` 14.0, `web` 7.8, `py (bridge)` 5.4, and 4.1 or less for each of the others. A run adds up to about 96 job-minutes.

## Goals

| Change | Wait today | Target |
| --- | --- | --- |
| Docs only | 19 min | under 1 min |
| Factory and agent files | 19 min | about 2 min |
| Website | 19 min | 5 to 8 min |
| App code | 19 min | 10 to 13 min, about 15 on a slow Mac |

The trial below measured them: see Results.

**Not included:** making single tests faster, removing tests, publishing the website (`web.yml`), and the checks before a commit (`lefthook.yml`).

**It fails even if it works when** a PR merges green although a skipped job would have failed, tests start failing at random, or `/deliver` and `/phase` stop because they find no CI run.

## Approaches

**Skipping.** One way fits: the run always starts, and a first job decides which others run.

| Approach | Why not |
| --- | --- |
| **A script with a table of jobs and what they depend on** | Chosen |
| GitHub's `paths` filter on the workflow | A docs change would start no run. The factory needs a green `ci.yml` run on the commit: without one, `deliver ci` answers `missing` and `ready` refuses |
| A ready-made filter action | Needs the same table in YAML, where no test can compare it with the imports |

**Shortening.**

| Approach | App change (estimate) | Trade-off |
| --- | --- | --- |
| **A. Tests side by side inside a job** | about 10 min | Adds `pytest-xdist`. A busy machine can make time-sensitive tests fail at random |
| B. Tests split over more machines | 8 to 9 min | Almost no such risk, but the groups need balancing and the factory must learn several new job names |

Claude recommended A, and Paul chose it on 2026-12-26. In a sample of 95 browser and integration tests on a busy Mac, all passed with 3 workers, in 2:00 instead of 3:38.

## Design

### Choosing the jobs

A new first job, `changes`, runs a script that prints which jobs to run. Every other job waits for it and is skipped if it isn't chosen. A run whose other jobs were all skipped is green, and the factory already accepts skipped jobs.

- **What is compared:** on a PR, everything the PR changes against its target, never only the last push. A renamed file counts at both its old and its new path.
- **When in doubt, run everything:** for a path the table doesn't know, for a comparison that can't be made, and for a change to something all jobs share: `ci.yml`, the script, the root `pyproject.toml`, `uv.lock`, `.python-version`, `tests/conftest.py` or `tests/worker.py`. If the script itself crashes, the run is red.
- **On `main`:** a push that changes only docs is handled as on a PR. The Markdown files in `packages/` and `tests/` aren't docs: they ship to students or are test data. Every other push runs everything. This catches a mistake in the table, and keeps the caches that PRs read. A green run after a docs-only push says nothing about the commits before it.
- **Changing a PR's target** starts no run, so the choice made against the old target stays. Push a commit afterwards.
- **The Python matrix:** a job can't be skipped per matrix entry, so the script gives the list of entries to run. An empty list skips the job.

The table lives in the script, not in `ci.yml`.

| Job | Runs when one of these changes |
| --- | --- |
| `quick` (new) | Anything except docs that no test reads |
| `py (cli)` | cli, client, mcp, server, rag, bridge, sandbox, contracts, telemetry |
| `py (mcp)` | mcp, server, rag, contracts, telemetry |
| `py (server)`, `py (rag)`, `py (contracts)` | server, rag, contracts, telemetry |
| `py (client)` | client, contracts |
| `py (telemetry)` | telemetry, contracts |
| `py (sandbox)` | sandbox, contracts, telemetry |
| `py (bridge)` | bridge, mcp, sandbox, contracts, telemetry |
| `workspace`, `browser`, `macos`, `macos-models`, `macos-kills` | any Python package. `browser` also for `apps/ui` |
| `linux-sandbox`, `windows` | the packages their listed tests use |
| `ui` | `apps/ui`, server, contracts |
| `web` | `web/`, `tests/web` |
| `factory` | `factory/` |

A job also runs when its own test folder changes, or a helper, fixture or `bench` file its tests load. That includes helpers in another job's folder: `tests/browser`, for example, imports from `tests/integration`.

**`quick`** takes over ruff, the format check, the import contracts and `tests/architecture` from `workspace`. They take seconds, and they cover the whole repository, so they can't depend on one package. Ruff skips `docs/`, `README.md` and `PRODUCT.md`, whose changes run no job.

**Docs that tests read:** `docs/v2/`, `docs/agents/`, the v2 architecture spec, `AGENTS.md`, `CLAUDE.md`, `factory/README.md` and `.claude/`. They run `quick`. The website tests also check that two of these documents exist, because `llms.txt` links to them. That one check moves to `tests/architecture`, so a docs change never needs the `web` job. All other docs, such as specs, plans, `README.md` and `PRODUCT.md`, run nothing after `changes`.

### Keeping the table right

Tests in `tests/architecture` fail when:

- a test folder uses a package that the table doesn't list for its job, directly, through a helper, or through that package's own dependencies in its `pyproject.toml`
- a workspace package, a test folder or a job in `ci.yml` is missing from the table
- a test opens a file outside its own folder that the table doesn't list for its job, such as `tests/fake_agent.py`, `tests/rag/stub_worker.py` or `tests/fixtures/corpus`
- a doc that any test reads is listed as running nothing.

Imports alone miss two more things. A package can be started by name as a process, as Core starts the services and the bridge starts the relay. These links are written in the table by hand. And `tests/conftest.py` loads the server and RAG for every folder. A folder counts as using them only if it imports from that file or `tests/worker.py`, or uses one of its fixtures by name. The automatic one doesn't count.

The tests read the code without running it. They miss a file a test finds with a glob, builds with an f-string or takes from a loop over folders, a file directly in `tests/` that is named through a loop or an imported constant, and a doc in the main folder that a test outside `tests/architecture` doesn't open directly.

The script gets tests of its own: docs only, one package, a shared file, an unknown path, a rename, a push to `main`, and a comparison that can't be made.

`test_ci_matrix.py` keeps its guarantee that each test folder has exactly one main job.

### Shortening

- **Side by side:** `browser`, `workspace` and `web` run their tests with `pytest-xdist`, starting with 4 workers. It joins the dev dependencies and is turned on only in those CI commands, so a local `pytest` works as before.
- **`macos` becomes two jobs**, because its tests load real models that may not fit in one machine's memory together. `macos` keeps its name and the sandbox and agent tests. `macos-models` gets the tests that load the real embedding and reranking models. Their run times decide where the rest go. Together they run every `slow` test that `macos` runs today, and a test checks that none is lost. Since 2027-01-02 a third job, `macos-kills`, runs the tests that kill a backup or a restore (`tests/integration/test_backup_kills.py`), about 10 minutes, beside `macos`. It starts whenever `macos` does. A full run then needs four of the five macOS jobs GitHub runs at once, `install` included, so some jobs of a second full run at the same time wait.
- **The factory** starts a review without waiting for its `SLOW_JOBS`. `macos-models` joins that list, and the test that pins it.
- **No uv cache on Linux x86.** Restoring its 3.1 GB takes about 50 s and the install another 16 s. Jobs without the cache need about 31 s in all.
- **Old runs are cancelled** when a PR gets a newer commit. Runs on `main` never are.
- **The test models** must be in place before the workers start, so that they don't all download them when the cache is empty.

### Words to update

`AGENTS.md` says in two places that CI runs the full suite. Both become: CI runs the full suite on `main`, and on a PR every job the change can affect. The agent and skill files in `.claude/` keep their sentence, because its point is that agents don't run the suite, and that stays true. The v2 architecture spec said the browser tests run on every PR; it now says on every PR that can affect the page.

## Trial before merging

1. Run the full set five times on GitHub, on the PR's branch.
2. Every run passes, and none takes more than 12 minutes. Note each job's time. After the first runs Paul accepted up to about 15 minutes when GitHub gives `macos` a slow machine, instead of a third macOS job, and then 12 to 13 minutes as the usual time.
3. If a job fails at random, find the cause and fix the test if it wrongly assumes a quiet machine. Never loosen what it checks. If that isn't enough, only that job moves to approach B, and Paul hears about it first. The same goes for a job that is stable but takes more than 12 minutes.
4. Check the skipping with four small throwaway PRs that target this branch: one doc, one file in `web/`, one in `factory/`, one in `services/bridge`. On the branch itself every commit runs everything, because the PR changes `ci.yml`. Compare the jobs that ran with the table, then close them.

## Results

Measured on 2026-12-26 and 2026-12-27 on PR 158.

**Five full runs, all green.** They took 12.0, 12.2, 12.0, 11.8 and 12.3 minutes. Earlier runs on the PR took 10 to 13 minutes, and one took 15.1, most likely because GitHub gave `macos` a slow machine. The last three pushes to `main` before this took 19 to 23 minutes. A full run uses about 80 job-minutes.

| Slow job | Median | Longest |
| --- | --- | --- |
| `macos` | 11.5 min | 11.9 min |
| `workspace` | 10.3 min | 11.7 min |
| `browser` | 9.3 min | 9.5 min |
| `macos-models` | 8.5 min | 9.8 min |
| `web` | 4.9 min | 5.4 min |

The app target was "about 10 minutes" and is corrected above. There is no room to spare: new tests in `workspace` or `macos` make a full run longer. GitHub runs at most five macOS jobs at once and a full run needed two then, so a third full run at the same time waited for a free machine. Shortening, above, has the number since `macos-kills`.

**Random failures.** Before those five runs, five tests failed at random, each once. All five were timing mistakes in the tests' own setup, and no fix loosened what a test checks. The last fix got one more change after the five runs: each agent writes a file of its own, because agents sharing one could crash each other. More failures can turn up after the merge.

| Job | What the test assumed | Fix |
| --- | --- | --- |
| `web` | a download in progress was a finished build | it reads the two in the right order |
| `browser` | an agent starts within a few seconds | it waits up to 60 s |
| `workspace` | the server keeps an idle connection as long as its client does | the test servers keep it for 60 s |
| `web` | the page can go back again at once | it waits until the page has taken over |
| `workspace` | the fake agent's record is always complete | each agent writes its own file and renames it once it is whole |

**Skipping.** Each throwaway PR ran exactly the jobs the table names. The `services/bridge` one failed `quick` on the format of its throwaway line.

| Change | Jobs besides `changes` | Wait |
| --- | --- | --- |
| A plan in `docs/` | none | 13 s |
| `factory/` | `quick`, `factory` | 2.4 min |
| `web/` | `quick`, `web` | 4.9 min |
| `services/bridge` | `quick`, `workspace`, `browser`, both macOS jobs, `linux-sandbox`, `windows`, `py (bridge)`, `py (cli)` | stopped once the jobs were known; as a full run |

## Landing

One PR, built in a normal session. `/deliver` refuses a branch that changes `factory/`, and `SLOW_JOBS` must change together with the jobs it names.

This changes `ci.yml`, and so does the open `safe-files` branch, which adds client and CLI tests to `windows`. This lands after `safe-files`, and the table then covers those tests.

## Left to the builder

- the script's name, place and language, as long as it needs no install step in CI
- the exact worker count and how tests are shared out among workers
- which `slow` tests go to which macOS job, within the rule above
- how the tests find imports and fixtures.
