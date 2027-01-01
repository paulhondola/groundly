# `cleanup-tooling` — Clean up the import contracts, CI and leftovers of v1: Implementation Plan

> **For agentic workers:** run this plan with `/servo-deliver`. Steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time. Read **Global Constraints** before any of them.

**Goal:** One import contract each covers the layers and the package API of every module, two new ones keep databases and frameworks out, and what v1 and Copilot left behind is gone. Behavior stays the same.

**Architecture:** In `pyproject.toml`, wildcards replace the lists of modules. One parametrized test plants violations in a copy of the code and reads the linter's output for each contract. In `ci.yml`, YAML anchors share the blocks that are equal today, so the parsed workflow doesn't change.

**Tech Stack:** import-linter 2.17, pytest, PyYAML, GitHub Actions. No dependency is added.

**Spec:** [Code cleanup](../specs/2027-01-01-code-cleanup-design.md), Must items 1 to 3 and A to D · [Findings](../specs/2027-01-01-code-cleanup-findings-tooling.md)

**Card:** cleanup-tooling, #253

**Rule files changed:** `.github/workflows/ci.yml`, `.github/hooks/impeccable.json`

**Shared code:**
- `feat/backup-restore` (#122, PR 244), `pyproject.toml`: the `layers` line of "Core module layers", right under the `containers` that Task 1 replaces. Expect a conflict: keep the wildcard container and #122's `layers` line. That branch also adds `sharing/backup.py` and `practice/transfer.py`, which the package API and database contracts don't name. Whichever lands second adds `groundly_server.modules.*.backup` and `groundly_server.modules.*.transfer` to the `forbidden_modules` of the first and the `source_modules` of the second. The code on that branch obeys both.
- `tooling/ci_jobs.py`, other lines: `feat/backup-restore`, `fix/cancel-frozen-rag` (PR 262) and `feat/cleanup-agents` (#249). `feat/engine-choice` (#112, only a plan so far) may change it too.
- `docs/v2/architecture-map.md`, other rows: `feat/backup-restore` and `fix/cancel-frozen-rag`.
- PR 263 changes `tests/architecture/test_ci_matrix.py`, which reads `ci.yml` as text; this plan leaves that test alone.
- PRs 203 and 225, `fix/run-error-kind`, `feat/material-reader` and `feat/semantic-chunking` share nothing.

**Lands after:** none

**Approved runs:** none. No task starts a real agent.

**Removed guards and accepted limits:**

- Guard: `test_the_contracts_hold` in `tests/architecture/test_import_contracts.py`, Task 1. Today: `pytest tests/architecture` fails when the code breaks a contract. After this change: only the step `lint-imports` of CI's `quick` job and the commit hook in `lefthook.yml` do; pytest alone no longer notices. Spec: orders it, in finding CC-20.
- Guard: import-linter stops with an error when a module named in the layers or package API contract doesn't exist, Task 1. Today: a renamed module makes `lint-imports` fail. After this change: a wildcard that matches nothing is reported as kept, and the planted violations in `test_import_contracts.py` fail instead. Spec: orders the wildcards, in finding SJ-1; it doesn't name this effect.
- Guard: the Copilot hook `.github/hooks/impeccable.json`, Task 3. Today: an edit made with Copilot runs the Impeccable check, if it is installed in the home folder. After this change: it doesn't. Spec: orders it, in finding TL-5.
- Guard: the line `logs/` in `.gitignore`, Task 3. Today: Git ignores every folder of that name. After this change: a new one outside the ignored folders shows up as untracked and could be committed. On 1 January 2027 no checkout held a file that only this line ignores. Spec: orders it, in finding TL-6, after that check.
- Limit: whether GitHub accepts an anchor on a step or on a `with` block, Task 2. GitHub's docs show anchors for `env` and for a whole job only. Today: there are no anchors. After this change: if GitHub refuses the file, no job runs, and that commit is reverted before the review starts. Spec: accepts it, in finding TL-4: it can only be proved by a CI run.
- Limit: the anchors land before #231, which pins the actions that build the wheel, Task 2. Today: the `install` job uses tags that can move. After this change: the same. Pinning `setup-uv` then takes one change for seven jobs. Spec: doesn't say which rule wins: its table lets this card wait for nothing, and finding TL-4 says "Land after #231 or with it". #231 has no branch yet, and its full fix needs `publish.yml`, which this component may not change.

**Paul's part:** none.

## Findings checked again

Compared with `c09380f8`. All still hold. The PR lists each as follows, with the reasons:

| Finding | Result |
| --- | --- |
| SJ-1, SJ-23 | done, Task 1 |
| What the contracts miss, first two points | done, Task 1. Changed: `infra.mediation` is no database, so it joins "Adapters and infrastructure are wired only by the composition root" |
| The same list: Pydantic and OpenTelemetry in `domain`; `infra/bridge.py` imports `runs.ports` | no change: the spec adds two contracts, and these are in neither. The code has no such import in `domain` |
| CC-20 | done, Task 1 |
| TL-4 | done, Task 2. Changed: lands before #231, see above |
| TL-5 | done, Task 3 |
| TL-6 | changed, Task 3: `/data/` and `results-*.json` stay in `.gitignore`, because a checkout still holds such files. The rest goes |
| Dependencies | no change: the list says it is not a cut |

Item D adds Task 4: 11 Python lines in this card's files are too long. The empty `.gitkeep` files in `tests/contracts`, `tests/integration` and `tests/security` aren't in the list; the PR mentions them for `cleanup-cli`.

## Global Constraints

- Work from the repository root on `feat/cleanup-tooling`. Read `AGENTS.md`, its three rule files, and the spec's "How a card works" and "What holds for every card" first.
- Change only the files a task names. Never change `.servo/hooks`, `.claude/`, `AGENTS.md`, `.servo/config.toml`, `publish.yml`, `web.yml`, a spec, `uv.lock`, or anything in `apps/`, `packages/` or `services/`, except for a break that you undo.
- One commit for each commit step, with the finding's ID in the subject. A deletion and a merge never share a commit. Add no co-author line.
- **Break:** make the change, run the named command, see it fail for that reason, undo the change, and check with `git diff` that it is gone. Write into the commit message what was broken and what failed. The PR lists these.
- This repository is public. Name no course, and no file of a checkout that Git ignores, in a commit or the PR.
- Comments state intent, never history. No Python line is longer than 100 characters.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. Never run the full suite.
- An edit hook removes unused imports after each Python edit: change the body first, add the import last.
- The **checks** of a task are:
  ```sh
  uv run --locked --all-packages ruff check .
  uv run --locked ruff format --check .
  uv run --locked --all-packages pyrefly check
  uv run --locked --all-packages lint-imports --no-cache
  ```

---

### Task 1: One contract for every module, and two new ones (SJ-1, SJ-23, CC-20)

**Files:**
- Modify: `pyproject.toml` (`[tool.importlinter]`)
- Modify: `docs/v2/architecture-map.md:112`
- Test: `tests/architecture/test_import_contracts.py`

- [x] **Step 1: Write the merged test.** Replace everything but `test_the_contracts_hold` and what it uses with one test, `test_a_planted_import_breaks_its_contract`, parametrized over `(contract, planted)`, with a short ID for each row. `planted` is a list of `(importer, imported)` module names.

  `MODULES` is the sorted names of the folders in `apps/server/src/groundly_server/modules` that hold an `__init__.py`, so a new module is covered without an edit. The test file asserts once, in `test_every_module_is_probed`, that it holds `runs` and has at least nine names.

  One helper, `_lint_with(tmp_path, planted) -> subprocess.CompletedProcess`, does the following:
  - It copies each package that an importer belongs to into `tmp_path`, once. A dict maps `groundly_server`, `groundly_mcp`, `groundly_bridge` and `groundly_sandbox` to their `src` folders.
  - It appends `\nimport <imported>\n` to the importer's file, and creates the file if it isn't there. Importers are always plain files, never packages.
  - It runs `lint-imports --no-cache` with `tmp_path` first on `PYTHONPATH` and with `COLUMNS=200`. Without that the output wraps at 80 characters, in the middle of what the test reads.

  The same import can be printed under another contract too, so the test reads only its own contract's section:
  ```python
  assert result.returncode != 0
  assert f"{contract} BROKEN" in result.stdout
  # Each broken contract's details stand under its name, between two rules.
  details = result.stdout.partition(f"\n{contract}\n-----")[2].partition("\n-----")[0]
  missing = [f"{a} -> {b}" for a, b in planted if f"{a} -> {b} (l." not in details]
  assert missing == [], result.stdout
  ```

  The rows, with `S` for `groundly_server` and `M` for `groundly_server.modules`:

  Two old host probes were written `from … import <class>`. The linter records the same import of the module for both forms, so no case is lost.

  | Contract | Planted |
  | --- | --- |
  | `Hosts reach only the mediator and contracts` | `S.hosts._repository` → `M.subjects.adapters`; `S.hosts._handler` → `M.subjects.application` |
  | `Modules reach each other only through their package API` | for each module `m`: `M.<m>._probe` → `M.<other>.ports`, where other is `jobs` for `subjects` and `subjects` for the rest |
  | `Core module layers` | for each module `m`: `M.<m>.ports` → `M.<m>.application` |
  | `Only the CLI imports the public HTTP client` | `groundly_mcp._probe`, `groundly_bridge._probe` and `groundly_sandbox._probe`, each → `groundly_client` |
  | `Adapters and infrastructure are wired only by the composition root` | `M.runs._probe` → `S.infra.events` |

- [x] **Step 2: Run it.** `uv run --locked pytest tests/architecture/test_import_contracts.py -q`. Expected: the row for the package API fails, because no contract has that name. The others pass on today's contracts.
- [x] **Step 3: Merge the contracts (SJ-1).** In `pyproject.toml`:
  - "Core module layers": `containers = ["groundly_server.modules.*"]`. Leave `layers` and `exhaustive` as they are on the branch.
  - Replace the nine contracts "<module> reaches other modules only through their package API" with one, named `Modules reach each other only through their package API`: `type = "forbidden"`, `source_modules = ["groundly_server.modules.*"]`, the same four `forbidden_modules`, `allow_indirect_imports = true`. import-linter skips a module's own parts by itself.
  - If `sharing/backup.py` or `practice/transfer.py` exists in `apps/server/src/groundly_server/modules` on the branch, #122 has landed: add `groundly_server.modules.*.backup` and `groundly_server.modules.*.transfer` to these `forbidden_modules`.

  In `docs/v2/architecture-map.md:112`, `one import-linter contract per module` becomes `import contracts that hold for every module`.
- [x] **Step 4: Run** the test again and the checks. Expected: all pass. **Break:** set `source_modules` of the new contract to `["groundly_server.modules.jobs"]`; the package API row must fail and list the other eight modules. Then set `containers` to `["groundly_server.modules.jobs"]`; the layers row must do the same. Commit: `test(architecture): one import contract for every module (SJ-1, SJ-23, CC-20)`.
- [x] **Step 5: Add the failing rows for the new contracts.** Also add `M.runs._probe` → `S.infra.mediation` to the row of "Adapters and infrastructure…".

  | Contract | Planted |
  | --- | --- |
  | `Only a module's adapters reach a database` | `M.subjects.domain` → `sqlite3`; `M.subjects.application` → `S.infra.subject_db`; `M.jobs.ports` → `sqlalchemy`; `M.jobs.application` → `S.infra.db`; `M.practice.ports` → `S.infra.progress_db` |
  | `No module imports Dishka or a web framework` | `M.jobs.adapters` → `dishka`; `M.subjects.application` → `fastapi`; `M.runs.application` → `fastmcp`; `M.sharing.domain` → `starlette`; `M.system.ports` → `httpx` |

  Run the test. Expected: these three rows fail.
- [x] **Step 6: Add the contracts.** Both are `forbidden` with `allow_indirect_imports = true`, and stand after "Domain is framework-free", which stays as it is:
  - `Only a module's adapters reach a database`: `source_modules` are `groundly_server.modules.*.domain`, `.application` and `.ports`; `forbidden_modules` are `sqlalchemy`, `sqlite3`, `groundly_server.infra.db`, `groundly_server.infra.subject_db` and `groundly_server.infra.progress_db`. If `sharing/backup.py` or `practice/transfer.py` exists on the branch, add `groundly_server.modules.*.backup` and `groundly_server.modules.*.transfer` to the `source_modules`.
  - `No module imports Dishka or a web framework`: `source_modules = ["groundly_server.modules"]`; `forbidden_modules` are `dishka`, `fastapi`, `fastmcp`, `starlette` and `httpx`.
  - Add `groundly_server.infra.mediation` to the `forbidden_modules` of "Adapters and infrastructure are wired only by the composition root".

  Run the test and the checks. Expected: all pass, and `lint-imports` reports every contract as kept with no change to the code. If one is broken by code that came to `main` since, stop and report it. Commit: `test(architecture): keep databases and frameworks out of the modules (SJ-1)`.
- [x] **Step 7: Delete `test_the_contracts_hold` (CC-20)**, with what only it uses. **Break:** append `import groundly_server.modules.subjects.ports  # noqa: F401` to `apps/server/src/groundly_server/modules/jobs/domain.py`, check with `git diff` that the edit hook left it there, and run `uv run --locked lint-imports`, the command of CI's `quick` job. It must exit with an error and name that import. Undo it. Run the test and the checks. Commit: `test(architecture): leave the contracts' own run to CI (CC-20)`.

### Task 2: Share the equal blocks of `ci.yml` (TL-4)

**Files:**
- Modify: `.github/workflows/ci.yml`
- Test: `tests/architecture/test_ci_matrix.py`, `tests/architecture/test_ci_table.py`, `tests/packaging/test_publish.py` (unchanged)

- [x] **Step 1: Add three anchors**, each at its first use inside a job. Use no merge key (`<<`) and no new top-level key.

  | Anchor | Defined at | Used instead of the same block in |
  | --- | --- | --- |
  | `- &setup-uv`, the whole step with `enable-cache: false` | `quick` | `py`, `workspace`, `browser`, `browsers`, `install`, `linux-sandbox` |
  | `with: &model-cache`, only the mapping with the `models-` key | the cache step of `py` | the cache steps of `workspace`, `browser`, `browsers`, `macos-models`, `windows` and `linux-sandbox`, and the `actions/cache/restore` step of `install` |
  | `- &fetch-docling`, the whole step that fetches docling | `workspace` | `browser`, `browsers` |

  `- &setup-uv` and `- &fetch-docling` stand on a line of their own, with the step's keys below: in `- &setup-uv uses: …` the anchor would belong to the key `uses`. An alias of a step is a line `- *setup-uv`; one of a mapping is `with: *model-cache`. At `&setup-uv`, one comment gives both of today's reasons: restoring 3 GB takes longer than downloading, and these caches would push the models' cache out of the repository's limit. The comment "Before the workers start: each would download its own copy." stays at `&fetch-docling` only.

  These look alike but differ, so leave them: `macos` has a `docling-` cache key; `macos` and `macos-models` set up uv without `with`; `windows` has `enable-cache: true`. Leave every `needs`, `if`, `strategy`, `name`, one-line `checkout` and `pytest` line as it is, because tests read them as text. If #231 is on the branch, keep its pinned SHAs.
- [x] **Step 2: Prove that nothing changed.**
  ```sh
  git show "$(git merge-base HEAD origin/main):.github/workflows/ci.yml" > "${TMPDIR:-/tmp}/ci-before.yml"
  uv run --locked python -c "import sys, yaml; a, b = (yaml.safe_load(open(p)) for p in sys.argv[1:]); assert a == b; print('same')" "${TMPDIR:-/tmp}/ci-before.yml" .github/workflows/ci.yml
  ```
  Expected: `same`.
- [x] **Step 3: Run** `uv run --locked pytest tests/architecture/test_ci_matrix.py tests/architecture/test_ci_table.py tests/packaging/test_publish.py -q`. Expected: all pass, with no test changed. Commit only this file: `ci: share the steps that are the same in several jobs (TL-4)`. It must stay a commit of its own, so that it can be reverted alone.

### Task 3: Leftovers of v1 and Copilot (TL-5, TL-6)

**Files:**
- Delete: `.github/hooks/impeccable.json`, `.groundlyignore`, `tooling/.gitkeep`
- Modify: `tooling/ci_jobs.py` (`QUICK`), `.gitignore`
- Test: `tests/architecture/test_ci_jobs.py`, `tests/architecture/test_ci_table.py` (unchanged)

- [ ] **Step 1: TL-5.** Search again: `git grep -n "github/hooks"` must show only `tooling/ci_jobs.py` and files in `docs/`. Delete the hook file and take ` .github/hooks` out of `QUICK`. `.impeccable` stays there, because that folder holds a tracked file. Run `uv run --locked pytest tests/architecture/test_ci_jobs.py tests/architecture/test_ci_table.py -q` and the checks. Commit: `chore: remove the Copilot hook (TL-5)`.
- [ ] **Step 2: Look before removing the ignore line.** List what only `logs/` ignores, in every checkout:
  ```sh
  git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r w; do
    git -C "$w" ls-files -oi --exclude='logs/' | git -C "$w" check-ignore -v --stdin | grep -F '.gitignore:' | grep -F ':logs/'
  done
  ```
  Expected: nothing. If a line shows a file outside `.venv`, leave `logs/` in `.gitignore` and report it as dropped, without the file's name. Only read in the other checkouts.
- [ ] **Step 3: TL-6.** Search again for `groundlyignore`: only files in `docs/` may name it. Delete `.groundlyignore` and `tooling/.gitkeep`. In `.gitignore`, remove the line `logs/` with its comment. Keep `/data/` and `results-*.json`. The comment of `results-*.json` names a command of v1, so it becomes `# Evaluation results: they can hold course text.` Run `git status --short` in this checkout: no new untracked file. Commit: `chore: remove leftovers of v1 (TL-6)`.

### Task 4: Line lengths and comments (item D)

**Files:**
- Modify: `tooling/ci_jobs.py:42`, `tooling/real_run.py:6-7`, `tests/architecture/test_agent_instructions.py:35,69`, `tests/architecture/test_core_imports.py:37,53,57`, `tests/architecture/test_parity_matrix.py:118,125,126`
- Modify, only where a comment tells history: `pyproject.toml`, `.gitignore`, `.github/workflows/ci.yml`, `tooling/`, `tests/architecture/`, `tests/packaging/`, `tests/conftest.py` and `src/`

- [ ] **Step 1: Find them.** `uv run --locked ruff check --select E501 tooling tests/architecture tests/packaging tests/conftest.py src`. Expected: the 11 reports above, and nothing in the files of Tasks 1 and 3 that is new.
- [ ] **Step 2: Shorten them** without changing a value:
  - Comments and the docstring of `real_run.py` are wrapped. Its first paragraph stays as it is, because `--help` shows it.
  - Strings are split into adjacent literals inside parentheses. In `ci_jobs.py` the space between the two parts stays.
  - In `test_core_imports.py` the lines are inside a generated script: split the response's first literal, and name the home and the course folder in variables of the script's `main` before they are used.
  - Switch no rule on and add no `noqa`: `cleanup-cli` switches the rule on.
- [ ] **Step 3: Read the comments and docstrings** of `pyproject.toml`, `.gitignore`, `.github/workflows/ci.yml`, `tooling/`, `tests/architecture/`, `tests/packaging/`, `tests/conftest.py` and `src/`. Reword one that tells what the code used to be or what changed, so that it states the intent or the invariant. Leave one that gives a reason or a dated fact the code still depends on. Expect little or nothing: a search found none outside `.gitignore`, which Task 3 rewords. Change no code here. If something changed in `ci.yml`, run Task 2's Step 2 again. Commit a rewording on its own: `docs: state intent in the tooling's comments`.
- [ ] **Step 4: Run** Step 1 again, expecting no report, then the checks, `uv run --locked python tooling/real_run.py --help`, which starts nothing, and `uv run --locked pytest tests/architecture/test_agent_instructions.py tests/architecture/test_core_imports.py tests/architecture/test_parity_matrix.py tests/architecture/test_ci_jobs.py tests/architecture/test_ci_table.py -q`. Commit: `style: keep the tooling's lines within 100 characters`.

### Task 5: Check it for real

**Files:** none

- [ ] **Step 1: The linter as CI runs it.** Run `uv run --locked lint-imports` on the finished branch: every contract is kept. In the output, "Core module layers", "Modules reach each other only through their package API" and the two new contracts each stand once.
- [ ] **Step 2: What didn't change (item B).** `git diff --name-only "$(git merge-base HEAD origin/main)" HEAD` lists nothing in `apps/`, `packages/`, `services/` or `bench/`, no `uv.lock`, and under `.github` only the two files of this plan. Run Task 2's Step 2 again. For item D, read the comments and docstrings of `pyproject.toml`, `.gitignore`, `.github/workflows/ci.yml`, `tooling/`, `tests/architecture/`, `tests/packaging/`, `tests/conftest.py` and `src/` once more, and write down for the PR which ones Task 4 reworded, or that none told history. If one still does, report it: it is fixed in Task 4, not here.
- [ ] **Step 3: Write down for the PR** the table under "Findings checked again" with what really happened, each break with what failed (item A), and that no test that `docs/v2/parity.md` names went (item C).

## After the last task (item 3)

The agent that delivers the PR does both checks, not an implementer.

**Right after the draft PR is opened, before the review starts:** check that GitHub accepted `ci.yml` and started its jobs. `gh run list --workflow ci.yml --branch feat/cleanup-tooling --limit 1` names the run, and `gh run view <run>` must list its jobs, without an error about the workflow file. If GitHub refused the file because of an anchor, revert Task 2's commit at once, push, and check again, so that the reviewers read the final diff. Report TL-4 as dropped, with GitHub's message.

**When the run has ended, before the merge:** changing `ci.yml` makes the PR run every job. Compare the run with the last one on `main` that ran every job:

```sh
steps() { gh run view "$1" --json jobs --jq '.jobs[] | .name as $job | .steps[] | "\($job): \(.name)"' | sort; }
diff <(steps <run on main>) <(steps <run on the PR>)
```

Expected: no difference, and every job passed. The run on `main` of 1 January 2027 for PR 242, `53166241452`, is one that ran them all. A difference that `main` brought is named in the PR. Put both run links in the PR.
