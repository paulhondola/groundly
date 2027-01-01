# `install-macos` — One pinned wheel, tested on a clean Mac: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read **Global Constraints** and **Decisions** before any task.

**Goal:** One command installs Groundly 2.0.0rc1 on a Mac with Apple Silicon, from one wheel that CI installed and ran on a clean Mac, and that a version tag publishes.

**Architecture:** The workspace keeps its nine members. A script puts their tracked files into one project whose requirements are the locked versions, and builds one wheel. A second script installs a given Groundly into an empty environment and uses it from start to stop. `ci.yml` runs both, and `publish.yml` calls `ci.yml`, then uploads the file it tested.

**Tech Stack:** Python ≥3.11 (standard library in the scripts), uv and `uv_build`, GitHub Actions, Playwright for Python. No new dependency.

**Spec:** [Release design](../specs/2026-12-31-release-design.md), the sections Packaging, Publishing and Browsers: Must items 8 to 15, and Paul's item 28

**Card:** install-macos, #126

**Rule files changed:** `AGENTS.md`, `.claude/rules/architecture.md`, `.claude/rules/conventions.md`, `.github/workflows/ci.yml`, `.github/workflows/publish.yml`

**Shared code:** `tooling/ci_jobs.py` `JOBS`, `tests/architecture/test_ci_matrix.py`, `.github/workflows/ci.yml`, `pyproject.toml`, `services/rag/pyproject.toml`, `uv.lock` and `README.md` with PR 215; `.claude/rules/architecture.md` and `tests/browser/test_sidebar.py` with PR 204; `.claude/rules/architecture.md` (another paragraph), the root `pyproject.toml` (it changes the import contract "Core module layers") and perhaps `tooling/ci_jobs.py` with the planned `backup-restore`

**Lands after:** none

**If another card lands first:** take `main` in and adapt. After PR 215 (`feat/mineru-engine`), its pins of `2.0.0.dev0` move to `2.0.0rc1`, and the wheel carries the extra `research` without a change to the builder. After PR 204 (`feat/bundles-on-page`), the critical tests for adding a course are those of its dialog, and the OpenAPI file and page build are generated again.

**Approved runs:** Task 7: one real Claude run that builds a map, on a generated course. One is needed, and one is the limit. If it fails, report it and ask the coordinator before another.

**Removed guards and accepted limits:**

- **Guard:** `tests/architecture/test_ci_table.py` demands that a job's row lists every package and file its tests use. Task 5 exempts the new `browsers` job. Instead, it runs on a PR only for `apps/ui` and `tests/browser`, as the spec says, and the `browser` job still covers every package in Chromium.
- **Guard:** today a change to `packages/contracts` runs every job. After Tasks 2 and 5 it runs every job but `install` and `browsers`. `main` and a publish still run both.
- **Guard:** in Task 4, a tag runs only the jobs `install` and `browsers`. The others ran on `main` for that commit, and nothing checks that they passed: Paul looks before pushing the tag.
- **Limit:** `.servo/config.toml` lists the slow jobs that Servo's early review doesn't wait for. It is protected and not declared by the spec, so the two new jobs aren't in it, and a review waits for them.
- **Limit:** on `main` and before a publish, the clean install downloads the models, which take 2.6 GB once installed. An outage of Hugging Face fails that job.
- **Limit:** requirements are pinned, so a fix in a dependency reaches students only with a Groundly release. Both OpenCV packages are installed, at one version. The spec accepts both.
- **Limit:** the README names `2.0.0rc1` from the merge on, but the command works only after Paul pushes the tag. Without a version, uv would install 1.9.0.
- **Limit:** Task 2 takes `opencv-python-headless` back from 5.1.0.95 to 5.0.0.93, because 5.1.0.95 has no wheel for macOS 14. OCR runs on it, so the text read from scans and pictures can differ a little. The extraction tests must pass on it, but the reading accuracy in the baseline was measured before and isn't measured again here. The version isn't part of the extraction cache's key, so pages that were read already keep their text.
- **Limit:** nothing here runs on macOS 14 itself: GitHub's `macos-latest` and Paul's Mac are newer. A test of the wheels' tags shows that every package can be installed there, not that Groundly works there.
- **Limit:** the clean install uses uv's own Python. A student's uv may pick one from Homebrew, which the clean install doesn't cover. The job `macos` runs the workspace's tests on Homebrew's Python today.
- **Limit:** GitHub runs `publish.yml` as it is in the tagged commit. A `v*` tag on a branch that changed the workflow or `tooling/check_release.py` therefore skips the check for `main`, and the environment `pypi` has no rule of its own today. Only someone who can push a tag can do that.
- **Limit:** `uv build` at the root still makes a `groundly` wheel that only names the workspace's packages. The development notes say not to publish it, and `publish.yml` never builds.

**Paul's part** (both *Access*, after the merge, item 28): push `v2.0.0rc1`, and set up the publisher on PyPI if it refuses. An agent then does [After the merge](#after-the-merge).

## Global Constraints

- Work from the repository root on `feat/install-macos`. "Item N" is the spec's numbered acceptance item.
- The version is `2.0.0rc1` in Python and `2.0.0-rc.1` in `apps/ui/package.json`. Outside those files no code or test repeats it as a constant.
- The wheel is named `groundly`. Its requirements name no `groundly-*` package.
- Supported: Apple Silicon, macOS 14 or later, Python 3.11 to 3.14. The wheel isn't blocked elsewhere.
- Under `.github`, touch only `ci.yml` and `publish.yml`: no third workflow and no composite action. Don't touch `.servo/`, `.claude/` outside the two named rule files, or any spec.
- Keep the text `--extra` out of the new CI jobs: PR 215 tests that only `macos` has it.
- Never run `uv tool install` without `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` set to folders of your own. Paul may have Groundly 1.9 installed as a uv tool.
- Never open, read or write `~/.groundly`, and never stop a server you didn't start. Every `groundly` command gets its own `GROUNDLY_HOME` and `GROUNDLY_PORT` in front of it, and `groundly skill` a temporary `HOME`.
- Never push a tag and never run `uv publish`.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- In zsh, quote glob arguments such as `--include='*.py'`.
- Each task ends green on the tests it names, `uv run --locked pytest tests/architecture -m "not slow" -q`, `uv run --locked --all-packages ruff check .`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- One commit per task, with a clear message and no Co-Authored-By line. Never amend, and never use a bare `git stash`.

## Decisions

- **The version is looked up, not written in.** Every member depends on `groundly-contracts`, directly or through another, so its version answers in the workspace and in a member alone. Only the wheel lacks that package, and there `groundly` answers.
- **The wheel is built from tracked files.** A stray file in a developer's folder can't get into it.
- **The requirements come from `uv export`, and the test reads `uv.lock` itself.** A test that used the builder's own export would only repeat it.
- **Extras are generic.** For each extra of the root package, the wheel's extra holds the lines of the export with that extra that the plain export lacks.
- **One clean-install script** serves CI, the 3.11 check, the publish and the install by name after the tag. It uses the standard library and is no pytest test, because a `slow` one would also run in the job `macos`.
- **`publish.yml` calls `ci.yml`.** A third workflow file isn't declared. The artifact of the called job lies in the same run, so the file that is uploaded is the file that was tested.
- **`groundly models install` always runs in the clean install.** On a PR the models from CI's cache are copied in first, so it has nothing to do.
- **Critical browser tests carry a marker.** `ci.yml` may name the folder `tests/browser` only once, and a marker survives renames.

## Files

| File | Responsibility |
| --- | --- |
| `packages/contracts/src/groundly_contracts/runtime.py` | `VERSION`, right in all three settings |
| `tooling/build_wheel.py` (new) | Puts the packages together and builds the wheel |
| `tooling/clean_install.py` (new) | Installs a given Groundly in an empty environment and uses it |
| `tooling/check_release.py` (new) | Refuses a wrong tag or a commit that isn't on `main` |
| `tests/packaging/` (new) | `test_wheel.py`, `test_members.py`, `test_clean_install.py`, `test_publish.py` |
| `tests/architecture/test_versions.py` (new) | One version everywhere |
| `.github/workflows/ci.yml`, `publish.yml`, `tooling/ci_jobs.py` | The jobs `install` and `browsers`, and the publish |
| `tests/browser/conftest.py` and four test files there | Choice of browser, and the marker `critical` |
| `README.md`, `docs/development.md` (new) | Install page, development notes |

---

### Task 1: The version is right everywhere, and it is 2.0.0rc1

Items 8 (version) and 10 (workspace and wheel).

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/runtime.py` (line 20, `VERSION`)
- Modify: `pyproject.toml`, the nine members' `pyproject.toml`, `uv.lock`, `apps/ui/package.json`
- Generated: `apps/ui/openapi.json`, `apps/server/src/groundly_server/static/`
- Create: `tests/architecture/test_versions.py`
- Test: `tests/contracts/test_runtime.py`

**Interfaces:**
- Produces: `groundly_contracts.runtime.VERSION: str`, from `_version() -> str`.

- [x] **Step 1: Write the failing tests.**
  - `tests/contracts/test_runtime.py`:
    - `test_the_version_is_that_of_the_contracts_package`: `runtime.VERSION == importlib.metadata.version("groundly-contracts")`.
    - `test_in_the_one_wheel_groundly_gives_the_version`: patch `runtime.version` with a function that raises `PackageNotFoundError` for `groundly-contracts` and returns `"9.9"` for `groundly`. `runtime._version() == "9.9"`.
    - `test_without_either_package_the_lookup_fails`: patched to raise for both, `_version()` raises `PackageNotFoundError`. A made-up version would let a client trust the wrong server.
  - `tests/architecture/test_versions.py`:
    - `test_every_package_has_the_same_version`: the root and each folder of `tool.uv.workspace.members` have one version.
    - `test_every_pin_of_our_own_packages_names_it`: each requirement that starts with `groundly-`, in `dependencies` and in every list of `optional-dependencies`, ends with `==<that version>`.
    - `test_the_page_has_it_too`: `apps/ui/package.json` has the npm spelling. Convert with `re.sub(r"rc(\d+)$", r"-rc.\1", version)`; a final version stays as it is.
- [x] **Step 2: Run them.** `uv run --locked pytest tests/contracts/test_runtime.py tests/architecture/test_versions.py -q`. Expected: the two `_version` tests fail because it doesn't exist. `test_the_page_has_it_too` fails on `2.0.0-dev.0` against `2.0.0.dev0`.
- [x] **Step 3: Implement.** `_version()` returns `version("groundly-contracts")`, and on `PackageNotFoundError` returns `version("groundly")`. `VERSION = _version()`. Its docstring says: one wheel holds every package, so there only `groundly` is installed.
- [x] **Step 4: Set the version.** Replace `2.0.0.dev0` with `2.0.0rc1` in the ten `pyproject.toml` files, pins included, and `2.0.0-dev.0` with `2.0.0-rc.1` in `apps/ui/package.json`. Run `uv lock`. In `git diff uv.lock`, only versions and pins of `groundly*` packages may change. If another package moved, restore the file and find out why. Leave `tests/server/test_bundle_format.py` and the `"2.0.0"` that the bridge tells an agent: neither is a package's version.
- [x] **Step 5: Generate.** `uv sync --locked`, `uv run --locked python -m tooling.export_openapi`, then in `apps/ui`: `pnpm install --frozen-lockfile`, `pnpm run gen:api`, `pnpm run build`. Expected: the version changes in `openapi.json`, `static/_app/version.json` and the build. `schema.d.ts` stays as it is.
- [x] **Step 6: Run** the two test files again, and `uv run --locked pytest tests/integration/test_page.py tests/integration/test_core_process.py -q`. Expected: pass.
- [x] **Step 7: Commit:** `feat(packaging): look the version up in one wheel, and set 2.0.0rc1`

---

### Task 2: One wheel with pinned requirements

Item 8, and item 10 (members alone).

**Files:**
- Create: `tooling/build_wheel.py`, `tests/packaging/__init__.py`, `tests/packaging/test_wheel.py`, `tests/packaging/test_members.py`
- Modify: `pyproject.toml` (`[tool.uv]`), `uv.lock`, `tooling/ci_jobs.py` (`JOBS`), `.github/workflows/ci.yml`, `tests/architecture/test_ci_jobs.py`, `tests/architecture/test_ci_table.py`

**Interfaces:**
- Produces, in `tooling.build_wheel`:
  - `ROOT: Path`
  - `exported(*extra: str) -> list[str]`, the requirement lines of `uv export`
  - `requirements() -> list[str]`
  - `extras() -> dict[str, list[str]]`
  - `added(plain: list[str], with_extra: list[str]) -> list[str]`
  - `build(out: Path) -> Path`, the built wheel
  - Command: `python tooling/build_wheel.py <folder>`, which prints the wheel's path.
- Produces: the CI job `install`, which Tasks 3 and 4 extend.

- [x] **Step 1: Make every requirement installable on macOS 14.** `uv.lock` holds `opencv-python-headless` 5.1.0.95. Its only wheel for Apple Silicon needs macOS 15, and so does that of `opencv-python` at this version. Both have one for macOS 13 and later at 5.0.0.93.
  - In the root's `[tool.uv]`, add `constraint-dependencies = ["opencv-python-headless==5.0.0.93"]`, with a comment that gives the reason: 5.1.0.95 has no wheel for macOS 14.
  - Run `uv lock`, then `uv sync --locked`. In `git diff uv.lock`, only `opencv-python-headless` and the list of constraints may change.
  - Run `uv run --locked pytest tests/rag/test_extract_session.py tests/rag/test_engines.py tests/rag/test_engine.py tests/integration/test_core_paths.py -m "not models" -q`, which read the scanned page with the real OCR. Expected: pass. If one fails, report it to the coordinator: don't change what the test expects, and don't try other versions.
- [x] **Step 2: Write the failing tests** in `test_wheel.py`. A session fixture `wheel` calls `build(tmp_path_factory.mktemp("wheel"))`.
  - `test_it_is_one_wheel_for_every_platform`: the output folder holds exactly one file, `groundly-<root version>-py3-none-any.whl`.
  - `test_it_holds_every_tracked_file_and_no_other`: the names outside `*.dist-info/`, without folders, equal what `git ls-files -z` lists below the root's `src/` and each member's `src/`, relative to that `src/`. Each has the same bytes as in the working tree.
  - `test_the_page_and_the_skills_are_in_it`: it contains `groundly_server/static/index.html` and `groundly_contracts/skills/<name>/SKILL.md` for `groundly-map`, `groundly-questions` and `groundly-grade`.
  - `test_it_has_the_command`: `entry_points.txt` has `groundly = groundly_cli.app:main` under `console_scripts`, and no other script.
  - `test_it_requires_none_of_our_own_packages`: no `Requires-Dist` name starts with `groundly`.
  - `test_its_requirements_are_the_lockfiles`, parametrized over `ENVIRONMENTS`: `wanted(metadata, env) == locked(uv_lock, env)`.
  - `test_each_extra_is_the_lockfiles`: `Provides-Extra` equals the root's `optional-dependencies`, none today. For each extra and environment, the same comparison with that extra on.
  - `test_every_requirement_has_a_wheel_for_macos_14`, for Python 3.11, 3.12, 3.13 and 3.14: take each requirement of `wanted(metadata, env)`, and of each extra, in the environment of macOS arm64 with release `23.0.0`. One of its wheels in `uv.lock` must fit. The tags that fit are `cpython_tags((3, minor), platforms=platforms)` and `compatible_tags((3, minor), f"cp3{minor}", platforms)` from `packaging.tags`, with `platforms = list(mac_platforms((14, 0), "arm64"))`. A wheel's own tags come from `packaging.utils.parse_wheel_filename` on the last part of its URL.
    - `opencv-python` isn't in the lockfile, so its wheel can't be looked up there. The test has a constant `OPENCV_CHECKED = "5.0.0.93"` and demands that version, with a comment: its `macosx_13_0_arm64` wheel was seen on PyPI on 1 January 2027, and whoever changes the version looks there first.
  - `test_a_wheel_for_a_newer_macos_does_not_fit`: the same check refuses `x-1-cp37-abi3-macosx_15_0_arm64.whl` and accepts `x-1-cp37-abi3-macosx_13_0_arm64.whl`.
  - `test_a_difference_is_found`, parametrized: with one requirement removed, one version changed and one package added, the comparison no longer holds. This proves that the comparison can fail.
  - `test_an_extra_holds_only_what_it_adds`: `added(["a==1", "b==2 ; python_full_version < '3.12'"], ["a==1", "b==2", "c==3"]) == ["b==2", "c==3"]`. Whole lines are compared, because an extra can widen a marker.
- [x] **Step 3: Write the comparison** in `test_wheel.py`, from `uv.lock` itself:
  - `ENVIRONMENTS` updates `packaging.markers.default_environment()`. On macOS arm64 with `platform_release` `23.0.0`: Python 3.11.4, 3.11.9, 3.12, 3.13 and 3.14. On macOS arm64 with release `22.6.0`, on Linux x86_64 and on Windows AMD64: Python 3.14. Set `python_version`, `python_full_version`, `sys_platform`, `platform_system`, `platform_machine`, `platform_release` and `os_name` together.
  - `locked(lock, env, extra="") -> dict[str, str]` walks the `[[package]]` tables from `groundly`. The body isn't obvious, so follow this:

    ```python
    def locked(lock: dict, env: dict[str, str], extra: str = "") -> dict[str, str]:
        """What the lockfile installs with the root package, by name, without our own packages."""
        tables: dict[str, list[dict]] = {}
        for package in lock["package"]:
            tables.setdefault(package["name"], []).append(package)
        found: dict[str, str] = {}
        seen: set[tuple[str, str, str]] = set()
        todo = [("groundly", "", "")] + ([("groundly", "", extra)] if extra else [])
        while todo:
            name, version, wanted_extra = todo.pop()
            # A dependency names a version only when the lockfile holds several.
            (package,) = [p for p in tables[name] if version in ("", p["version"])]
            key = (name, package["version"], wanted_extra)
            if key in seen:
                continue
            seen.add(key)
            if not name.startswith("groundly"):
                assert found.setdefault(name, package["version"]) == package["version"], name
            edges = (
                package.get("optional-dependencies", {}).get(wanted_extra, [])
                if wanted_extra
                else package.get("dependencies", [])
            )
            for edge in edges:
                if "marker" in edge and not Marker(edge["marker"]).evaluate(env):
                    continue
                for more in ("", *edge.get("extra", [])):
                    todo.append((edge["name"], edge.get("version", ""), more))
        if "opencv-python-headless" in found:
            found["opencv-python"] = found["opencv-python-headless"]
        return found
    ```

  - `wanted(metadata, env, extra="")` reads the `Requires-Dist` lines with `packaging.requirements.Requirement`, keeps those whose marker holds with `{**env, "extra": extra}`, and demands exactly one `==` specifier from each.
- [x] **Step 4: Write `test_members.py`.** `test_a_member_alone_knows_the_version`, parametrized over the nine members, runs from the repository root:

  ```
  uv run --isolated --locked --no-dev --package groundly-<member> python -P -c <code>
  ```

  The code imports `VERSION` from `groundly_contracts.runtime` and prints it with the sorted names of installed distributions that start with `groundly`. The version equals the root's, and `groundly` itself isn't among the names, or the test would prove nothing. Import no `groundly_*` module in `tests/packaging`: the table would then run the job for that package's every change.
- [x] **Step 5: Run** `uv run --locked pytest tests/packaging -q`. Expected: `test_wheel.py` fails on the missing module, and `test_members.py` passes.
- [x] **Step 6: Implement `build_wheel.py`.**
  - `exported` runs `uv export --locked --no-dev --no-emit-workspace --no-hashes --no-annotate --no-header [--extra <name>]` in `ROOT`, and keeps the lines that aren't empty. uv's override drops `opencv-python` here, so for each `opencv-python-headless` line it adds the same line under the name `opencv-python`, marker included.
  - `extras` reads the root's `optional-dependencies`, and for each name gives `added(exported(), exported("--extra", name))`.
  - `build` works in a temporary folder. It copies the files that `git ls-files -z -- <src>` lists for the root and each member to `src/`, and `LICENSE` beside it. It refuses two packages with the same top folder. It writes a `pyproject.toml` with the root's `name`, `version`, `description`, `license` and `requires-python`, the requirements, the extras, the `[project.scripts]` of all members, the root's `[build-system]`, and `[tool.uv.build-backend] module-name = [<every top folder>]`. Strings are written with `json.dumps`, which is valid TOML. Then it runs `uv build --wheel --no-config --no-create-gitignore -o <out>` there. Without that last option uv also puts a `.gitignore` into the output folder.
  - A command that fails ends the script with its error output.
- [x] **Step 7: Run** `uv run --locked pytest tests/packaging -q`. Expected: pass. If a comparison fails, find the reason in `uv.lock`; never loosen the test.
- [x] **Step 8: Add the job.** In `ci.yml`, after `macos-models`, a job `install` with the same `needs` and `if` lines as the others, on `macos-latest`: checkout, `astral-sh/setup-uv@v6` with `enable-cache: false`, `uv sync --locked`, `uv run --locked pytest tests/packaging -q`, `uv run --locked python tooling/build_wheel.py dist`.
  - In `JOBS`, the row `"install"` has no packages (`""`). Its paths are `tests/packaging`, `tests/fixtures`, `tooling/build_wheel.py`, `tooling/clean_install.py`, `tooling/check_release.py`, `.github/workflows/publish.yml`, `LICENSE`, the nine `pyproject.toml` files of the members, `packages/contracts/src/groundly_contracts/runtime.py`, and every file that starts a process or is started as one (next step). The second kind includes `services/rag/src/groundly_rag/extraction/extract_worker.py` and `services/rag/src/groundly_rag/models/fetch.py`, which run with `-m`. Write these out in a constant `STARTS`. The root's `pyproject.toml` and `uv.lock` already run everything.
  - `LICENSE` also stands in `NOTHING`. A row wins over it, so a change there now runs `install` and `quick`.
- [x] **Step 9: Test the choice.**
  - `test_ci_table.py`, `test_install_runs_when_a_process_starts_differently`: each tracked `.py` file under `apps/*/src`, `packages/*/src` and `services/*/src` that is named `__main__.py`, has an `if __name__ == "__main__"` block, or contains `Popen`, `create_subprocess`, `os.exec`, `subprocess.run` or `sys.executable` is covered by the row's paths. Today they lie in the CLI, the MCP relay, Core, the bridge, RAG and the sandbox.
  - `test_ci_jobs.py`: add `([".github/workflows/publish.yml"], {"quick", "install"})`, `(["services/rag/pyproject.toml"], ...)` with `install` in it, and `(["apps/cli/src/groundly_cli/app.py"], CLI | {"install"})`. `packages/contracts/src/x.py` now gives `every - {"install"}`.
- [x] **Step 10: Run** `uv run --locked pytest tests/architecture -m "not slow" -q`. Expected: pass.
- [x] **Step 11: Commit:** `feat(packaging): build one wheel with the lockfile's versions`

---

### Task 3: The clean install

Item 9, and item 10 (the wheel).

**Files:**
- Create: `tooling/clean_install.py`, `tests/packaging/test_clean_install.py`
- Modify: `.github/workflows/ci.yml` (job `install`)

**Interfaces:**
- Consumes: `tooling.build_wheel.build(out: Path) -> Path`.
- Produces the command, which needs only the standard library and runs from any folder:

  ```
  python clean_install.py <wheel or requirement> --version V [--python 3.14] [--corpus FOLDER] [--models FOLDER] [--start-only]
  ```

  It exits 0, or 1 with one line that names the step and the cause. `--corpus` is required without `--start-only`.
- Produces: `left_over(*folders: Path) -> list[str]`, the command lines of running processes that contain one of these paths.

- [x] **Step 1: Write the failing tests.** A helper builds a tiny wheel named `groundly` with `uv build`. Its command `groundly` answers `start` with exit 0 and `status` with `Groundly <answer> at http://127.0.0.1:$GROUNDLY_PORT`. Each test runs the script as a process with `--start-only`.
  - `test_another_package_version_fails`: the wheel is 1.9.0 and `--version 2.0.0rc1`. Exit 1, and the output names both versions.
  - `test_another_version_that_answers_fails`: the wheel is 2.0.0rc1 but `status` says 1.9.0. Exit 1, and the output names both.
  - `test_our_packages_from_elsewhere_fail`: the version and the answer fit, but the wheel lacks `groundly_server`. Exit 1, and the output names it.
  - `test_it_keeps_out_of_the_students_folders`: with `HOME` set to an empty folder, a run leaves nothing of a tool or of `.groundly` in it.
  - `test_a_process_left_over_is_found`: start `[sys.executable, "-c", "import time; time.sleep(60)", str(tmp_path)]`. `left_over(tmp_path)` returns one line. After the process is killed and waited for, it returns none.
- [x] **Step 2: Run** `uv run --locked pytest tests/packaging/test_clean_install.py -q`. Expected: fail, no such script.
- [x] **Step 3: Implement.** Everything lies in one temporary folder: `tools`, `bin`, `home`, `corpus`.
  1. **Install:** `uv tool install --no-config --managed-python --python <P> <what>`, in that folder, with `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` set, and without `VIRTUAL_ENV`, `PYTHONPATH`, `PYTHONHOME` and every `UV_PROJECT*` variable. uv keeps its normal cache. `--managed-python` makes uv use its own Python. GitHub's Mac has Homebrew's, which uv would take, and `ps` then shows only Homebrew's path for each process, so `left_over` would find nothing while Groundly runs. `uv tool list` must show `groundly v<V>`.
  2. **Environment of every later command**, built anew: `PATH` is `bin` and `/usr/bin:/bin:/usr/sbin:/sbin`, `HOME` is `home`, `GROUNDLY_HOME` is `home/.groundly`, `GROUNDLY_PORT` a free port, plus `TMPDIR` and `LANG`. The current folder is the temporary one.
  3. **Start:** `groundly start`, then the first line of `groundly status` must be `Groundly <V> at http://127.0.0.1:<port>`.
  4. **Own packages:** the tool's Python, with `-P`, finds all nine `groundly_*` modules under `tools`, and `groundly` is the only installed distribution whose name starts with `groundly`.
  5. With `--start-only`, go to 11.
  6. **Models:** with `--models`, first copy each of its folders `bge-m3`, `bge-reranker-v2-m3` and `docling` that exists to `home/.groundly/models/`. Then `groundly models install` must succeed.
  7. **Index:** copy the corpus without `expected.json`, then `groundly index demo <corpus>` must succeed.
  8. **Search:** the first line of `groundly search demo "circular wait deadlock conditions"` starts with `1. groundly://demo/corpus/Lectures/01-processes.pdf#page=3`.
  9. **Relay:** the tool's Python runs a short `fastmcp` client with `StdioTransport(command="groundly", args=["mcp"])`, as `tests/e2e/test_acceptance.py` does. It calls `get_page` with that URI. The result has passages, all of page 3, and one contains "circular wait" in any case.
  10. **Skills and page:** make `home/.claude`, run `groundly skill install -y`, and `groundly skill` must call all three skills `installed` in both folders. `GET /` and `GET /s/demo` give 200 and HTML, and every `/_app/` address in that HTML gives 200. Use an opener without a proxy.
  11. **Stop:** `left_over(tools, home)` must not be empty now, or the next check would prove nothing. Then `groundly stop` must succeed, and within 10 seconds `left_over` must be empty. It reads `ps -axww -o pid=,command=` and leaves out its own process and its parents.
  - Print one line for each step that passed. On any failure, print the last 20 lines of each log in `home/.groundly/logs`, run `groundly stop`, end what `left_over` still finds, and delete the folder.
- [x] **Step 4: Run** the tests. Expected: pass.
- [x] **Step 5: Run it for real, once,** on this Mac with a wheel from `build_wheel.py` in a scratch folder, `--corpus tests/fixtures/corpus` and `--models ~/.cache/groundly-tests/models`. Then once with `--python 3.11 --start-only`. Expected: exit 0 both times. A fault of the installed wheel that the workspace hides is fixed in this task, with a test beside the code it changes.
- [x] **Step 6: Extend the job `install`**, after the build:
  - `actions/cache/restore@v4`, only `if: github.event_name == 'pull_request'`, with the path and both keys of the job `macos-models`. It never saves: an incomplete set under that key would hurt the other jobs.
  - Copy `tooling/clean_install.py`, `tests/fixtures/corpus` and `dist/*.whl` to `$RUNNER_TEMP/clean`. Later steps have `working-directory: ${{ runner.temp }}/clean`, outside the repository.
  - The full run with `uv run --no-project --python 3.14 python -I clean_install.py`. The version comes from the wheel's file name. Pass `--models "$HOME/.cache/groundly-tests/models"`; a folder that doesn't exist counts as none.
  - The same wheel with `--python 3.11 --start-only`.
  - `actions/upload-artifact@v4` with `name: wheel`, the path of the wheel in that folder and `if-no-files-found: error`. It is the last step, so only a wheel that passed is there.
- [x] **Step 7: Run** `uv run --locked pytest tests/packaging tests/architecture -m "not slow" -q`. Expected: pass.
- [x] **Step 8: Commit:** `ci(packaging): install the wheel on a clean Mac and use it`

---

### Task 4: A version tag publishes the tested wheel

Item 12.

**Files:**
- Create: `tooling/check_release.py`, `.github/workflows/publish.yml`, `tests/packaging/test_publish.py`
- Modify: `.github/workflows/ci.yml` (trigger), `tooling/ci_jobs.py` (`main`), `tests/architecture/test_ci_jobs.py`

**Interfaces:**
- Consumes: the job `install` and its artifact `wheel`.
- Produces: `python3 tooling/check_release.py`, run from the repository's root. It reads `GITHUB_REF_NAME` and the local ref `origin/main`, and needs no install.

- [x] **Step 1: Write the failing tests** in `test_publish.py`. The first four run the script as a process in a real temporary Git repository with a `pyproject.toml` of version `2.0.0rc1` and a bare `origin`.
  - `test_the_versions_tag_on_main_passes`: `v2.0.0rc1` on a commit of `origin/main`. Exit 0. Also for an older commit of `main`.
  - `test_another_tag_is_refused`, for `v2.0.0`, `v2.0.0rc2`, `2.0.0rc1` and `v2.0.0rc1-x`: exit 1, with `the tag is <tag>, but this commit's version is 2.0.0rc1`.
  - `test_a_commit_that_is_not_on_main_is_refused`: the right tag on a commit of another branch. Exit 1, with `commit <sha> is not on main`.
  - `test_a_missing_main_is_refused`: without the ref `origin/main`, exit 1. Doubt never publishes.
  - `test_nothing_runs_before_the_check`: read both workflows with `yaml.safe_load`, which reads the key `on` as `True`. The only trigger of `publish.yml` is a push of tags `v*`. The job `check` runs the script, `ci` needs `check` and uses `./.github/workflows/ci.yml`, and `upload` needs both. Only `upload` has an `if`, exactly the one in Step 3.
  - `test_only_the_upload_may_identify_itself`: `publish.yml` has the permissions `{"contents": "read"}` at the top. Only `upload` has permissions of its own, `{"id-token": "write"}`, and only it has the environment `pypi`. The text `id-token` isn't in `ci.yml`.
  - `test_the_uploaded_file_is_the_tested_one`: the steps of `upload` have no checkout and no `uv build`. It downloads the artifact that `install` uploads, by the same name. In `install` the upload comes after both clean installs, and only one job in `ci.yml` uploads an artifact.
  - In `test_ci_jobs.py`, `test_a_tag_runs_only_what_a_publish_needs`: with `GITHUB_REF=refs/tags/v1` and `GITHUB_EVENT_NAME=push`, the output's jobs are the publish jobs and `py` is empty. `run_main` must otherwise delete `GITHUB_REF`.
- [x] **Step 2: Run** `uv run --locked pytest tests/packaging/test_publish.py tests/architecture/test_ci_jobs.py -q`. Expected: fail.
- [x] **Step 3: Implement.**
  - `check_release.py` reads the version with `tomllib`, compares the tag with `v<version>`, and asks `git merge-base --is-ancestor HEAD origin/main`. Any exit code but 0 refuses.
  - `ci.yml` gets the trigger `workflow_call:` beside the two it has.
  - `ci_jobs.py` gets `PUBLISH = {"install"}`, and Task 5 adds `browsers`. In `main`, a `GITHUB_REF` that starts with `refs/tags/` chooses `PUBLISH` and doesn't compare files.
  - `publish.yml`:
    - `check` on `ubuntu-latest`: checkout with `fetch-depth: 0`, then the script.
    - `ci`, as the tests say.
    - `upload` on `ubuntu-latest`, with `if: ${{ !cancelled() && needs.check.result == 'success' && needs.ci.result == 'success' }}`. On a tag most jobs of `ci.yml` are skipped, and GitHub's own condition may then skip this one too. If `install` itself was skipped, the missing artifact fails the upload. Its steps: `actions/download-artifact` with `name: wheel` and `path: dist`, `astral-sh/setup-uv`, and `uv publish --trusted-publishing always dist/*.whl`. Both actions are pinned to the full commit of their v4 and v6 tag, with the tag in a comment, because this job can publish. Look the commits up with `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`.
- [x] **Step 4: Run** the tests again, and `uv run --locked pytest tests/architecture -m "not slow" -q`. Expected: pass.
- [x] **Step 5: Commit:** `ci(packaging): publish the tested wheel from a version tag`

---

### Task 5: The critical tests run in Firefox and WebKit

Item 13. **Surfaces:** `browser`

**Files:**
- Modify: `tests/browser/conftest.py` (`NO_BROWSER`, `page`), `tests/browser/test_subject_page.py`, `tests/browser/test_sidebar.py`, `tests/browser/test_taking_a_test.py`, `tests/browser/test_result_page.py`
- Modify: `pyproject.toml` (pytest markers), `.github/workflows/ci.yml`, `tooling/ci_jobs.py`, `tests/architecture/test_ci_table.py`, `tests/architecture/test_ci_jobs.py`

**Interfaces:**
- Consumes: `PUBLISH` in `tooling/ci_jobs.py`.
- Produces: the variable `GROUNDLY_TEST_BROWSER` (`chromium` without it, `firefox`, `webkit`), the marker `critical`, and the CI job `browsers`.

- [x] **Step 1: Write the new tests** in `test_subject_page.py`, both marked `critical`.
  - `test_the_chosen_browser_runs_the_page`: open the page. `navigator.userAgent` contains `Firefox/` for Firefox, `AppleWebKit/` without `Chrome` for WebKit, and `Chrome` for Chromium.
  - `test_a_cited_page_opens_its_file`: index `01-processes.pdf` and map it as `test_a_passage_links_only_where_the_file_is_reachable` does, open the topic and see the passage's text. Click its link. The browser's own request for `/s/demo/materials/corpus/slides.pdf` gets status 200 and `application/pdf`. Listen on the page's context, because the link opens a new tab. Don't test how the PDF is drawn: headless browsers differ there.
- [x] **Step 2: Run** `GROUNDLY_TEST_BROWSER=firefox uv run --locked pytest tests/browser/test_subject_page.py -k chosen_browser -q`. Expected: fail, because Chromium answers.
- [x] **Step 3: Implement.** `page` launches the browser that the variable names, and an unknown name fails the test with the three allowed ones. `NO_BROWSER` names the right install command: `uv run playwright install --only-shell chromium`, or `uv run playwright install <name>`. Register `critical: the page's main path, also run in Firefox and WebKit`.
- [x] **Step 4: Mark the critical tests.**

  | What | Test |
  | --- | --- |
  | Opening a course | `test_subject_page.py::test_the_files_are_on_material_with_their_number` |
  | Adding one | `test_sidebar.py::test_the_plus_gives_the_command` and `::test_a_course_made_from_the_terminal_appears_while_it_is_read` |
  | Reading a cited page | `test_subject_page.py::test_a_cited_page_opens_its_file` |
  | Taking a test | `test_taking_a_test.py::test_a_whole_test_by_keyboard`, both widths |
  | Seeing its result | `test_result_page.py::test_the_result_shows_each_state` |

- [x] **Step 5: The trial.** Install Chromium (`--only-shell chromium`), Firefox and WebKit into one scratch folder with `PLAYWRIGHT_BROWSERS_PATH`. With the same variable, and for each browser in turn with `GROUNDLY_TEST_BROWSER`, run `CI=1 uv run --locked pytest -m critical -q` three times. Without `CI=1` a browser that isn't found only skips its tests, and the run looks passed. No critical test may be skipped. Write the results into this plan, below this step. Chromium is the comparison: it must pass, and it never enters the new job, because the job `browser` covers it. Only Firefox and WebKit can. For each of those two:
  - **Passes three times:** it goes into the job.
  - **The test is at fault**, for example a wait that only suits Chromium: fix the test so that it still proves the same, and repeat the trial.
  - **The page is at fault:** don't change the page. Report the fault to the coordinator, who files the card. That browser stays out of the job, and Task 6 names it and the card in the README.

  **Trial results** (2027-01-01, Mac with Apple Silicon, `CI=1`, no test skipped, 8 critical tests per run):

  | Browser | Run 1 | Run 2 | Run 3 |
  | --- | --- | --- | --- |
  | Chromium | 8 passed, 35 s | 8 passed, 29 s | 8 passed, 28 s |
  | Firefox | 8 passed, 43 s | 8 passed, 42 s | 8 passed, 39 s |
  | WebKit | 8 passed, 37 s | 8 passed, 32 s | 8 passed, 30 s |

  Firefox and WebKit both go into the job. No test needed a change for them.

  This trial runs on a Mac and the job on Ubuntu, so the job's first run on the PR completes it. A failure there goes through the same three cases; never loosen a test to get it green. If a browser drops out then, change the job's matrix, the README's line on browsers and `conventions.md` together.
- [x] **Step 6: Add the job `browsers`** to `ci.yml`, a copy of `browser` with a matrix over those of Firefox and WebKit that passed, `fail-fast: false`, `playwright install --with-deps ${{ matrix.browser }}`, `GROUNDLY_TEST_BROWSER` from the matrix, and `uv run --locked pytest -m critical -q -n 4 --dist worksteal`. Don't write the folder's name there: a test allows it once.
  - Its row in `JOBS`: no packages, and the paths `apps/ui tests/browser`. Add it to `PUBLISH`.
  - If neither browser passed, add no job and no row.
  - `test_ci_table.py`: take `browsers` out of `TESTED`, with the comment that the spec limits it to the page's own changes and that `browser` covers the rest.
  - `test_ci_jobs.py`: `apps/ui/src/app.html` now gives `{"quick", "ui", "browser", "browsers"}`, and `packages/contracts/src/x.py` gives `every - {"install", "browsers"}`. Add `(["tests/browser/conftest.py"], {"quick", "browser", "browsers"})`.
- [x] **Step 7: Run** `uv run --locked pytest tests/architecture -m "not slow" -q` and the four changed browser files in Chromium. Expected: pass.
- [x] **Step 8: Commit:** `ci(browser): run the critical page tests in Firefox and WebKit`

---

### Task 6: The README installs Groundly, and the rules say how

Items 14 and 15.

**Files:**
- Modify: `README.md`, `AGENTS.md`, `.claude/rules/architecture.md` ("Packaging"), `.claude/rules/conventions.md` ("Observability, enforcement, tests")
- Create: `docs/development.md`

- [ ] **Step 1: Move the development notes.** `docs/development.md` takes these sections of the README: Workspace, Python development, NVIDIA GPU on Linux, and Planning and migration, with links that work from `docs/`. Add how to start Groundly from a checkout, and a section "The wheel": `uv run --locked python tooling/build_wheel.py dist` builds what students get, `tooling/clean_install.py` tries it, and the wheel of a plain `uv build` at the root must not be published, because it needs packages that aren't on PyPI.
- [ ] **Step 2: Write the README as an install page**, in this order:
  1. What Groundly is, in one sentence.
  2. **Install.** It needs a Mac with Apple Silicon, macOS 14 or later, and [uv](https://docs.astral.sh/uv/getting-started/installation/). The one command is `uv tool install --python 3.14 groundly==2.0.0rc1`. Say that this is a release candidate, and that without the version uv installs 1.9, the older Groundly.
  3. **First course:** `groundly start`, `groundly index <course> <folder>`, and the address that `start` prints. The first index or search downloads the models, which take 2.6 GB, and `groundly models install` does that ahead of time. `groundly stop` ends it.
  4. **Connect an agent:** `groundly skill install`, which prints the command for each agent.
  5. **Supported systems**, as a table:

     | System | State |
     | --- | --- |
     | Mac with Apple Silicon, macOS 14 or later | Supported |
     | Linux | Not supported yet. Parts are built and tested there. Agent runs from the page work with Claude Code only, on Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its bubblewrap profile is loaded |
     | WSL | Not supported yet. No agent runs from the page |
     | Windows | Not supported yet. Parts are tested there. No agent runs from the page, and reading a file can hang until its time limit ([#142](https://github.com/paulhondola/groundly/issues/142)) |
     | Mac with an Intel processor | Can't be installed: PyTorch has no package for it at the version Groundly uses |

     Below it, the browsers: the page is tested in Chromium, Firefox and WebKit. If Task 5 left one out, name what it lacks and link the card.
  6. **Agent runs**, **Keeping files out of a course** and **Trying a second index**, as they are, with `groundly` instead of `uv run groundly`.
  7. **Development:** links to `docs/development.md`, the architecture spec and the board.
- [ ] **Step 3: Check the facts.** Run each `groundly` command of the README, or its `--help`, from the installed wheel with your own `GROUNDLY_HOME`, `GROUNDLY_PORT` and `HOME`. Every relative link in `README.md` and `docs/development.md` must name a file that exists. Check with `grep` that no heading of the old README is lost.
- [ ] **Step 4: Change the rules.**
  - `architecture.md`, Packaging: "uv workspace, one lockfile. Students install one wheel, `groundly`, that holds every package, the page and the skills. Its requirements are pinned to the lockfile's versions and name no `groundly-*` package. `tooling/build_wheel.py` builds it, and only a version tag on `main` publishes it, after the clean install passed on that file." Then the sentence about `groundly[research]`, as an extra of that wheel once MinerU lands. If PR 215 is merged, drop "once MinerU lands".
  - `conventions.md`, the bullet on page behavior: Chromium runs all of `tests/browser` whenever a change can affect the page. The tests marked `critical` also run in the browsers that passed, on a PR that changes `apps/ui` or `tests/browser`, on `main` and before a publish.
  - `AGENTS.md`: in the checks block, `uv run --locked pytest tests/packaging  # the wheel, its pins and the publish; CI also installs it on a clean Mac`. In the workspace table, `tooling` becomes "Development and release tooling (fixtures, the wheel, the clean install)".
- [ ] **Step 5: Run** `uv run --locked pytest tests/architecture -m "not slow" -q`. Expected: pass.
- [ ] **Step 6: Commit:** `docs: make the README an install page and state the one wheel`

---

### Task 7: Check it for real

Item 11, and the whole of items 8 to 10 on this Mac. **Surfaces:** `browser`

**Files:** none, unless a fault is found. A fix gets its own test and commit.

- [ ] **Step 1: Install as a student does.** Build the wheel. Choose `<check>`, a new folder below the real home such as `~/.cache/groundly-install-check`, and not a temporary one: the sandbox closes temporary folders, and a student's tool lies below the home. Install with `UV_TOOL_DIR=<check>/tools UV_TOOL_BIN_DIR=<check>/bin uv tool install --no-config --managed-python --python 3.14 <wheel>`, with uv's own Python so that Step 6 can see its processes. Compare `uv tool list` without these variables before and after: nothing of Paul's may change.
- [ ] **Step 2: Start with an empty home.** Put `GROUNDLY_HOME=<check>/home GROUNDLY_PORT=<free port>` in front of every `<check>/bin/groundly` command. After `start`, `status` must show that port and the version 2.0.0rc1. If it doesn't, stop here and ask.
- [ ] **Step 3: Download the models** with `groundly models install`, and nothing copied in. Expected: all three are `installed` in `groundly models`. Note the time and size.
- [ ] **Step 4: Index** a copy of `tests/fixtures/corpus` without `expected.json` as `demo`, and search "circular wait deadlock conditions".
- [ ] **Step 5: One real Claude run.** Keep the real `HOME`, because Claude's sign-in is there. Open the page in a browser, choose Claude, and start the first map of `demo` from the page. This is the one approved run. Expected: the run succeeds, the map shows topics with passages, and the cited PDF opens from a topic. Check in `groundly jobs` that it succeeded, and that `<check>/home/logs` names no refused read of the tool's folder. If it fails, save the logs, report the cause, and don't start another.
- [ ] **Step 6: Stop.** `status` must show your port again, and `ps -axww -o pid=,command=` at least one process with `<check>` in its command. If it shows none, the next check proves nothing: find out why first. Then `groundly stop`, and `ps` must show no such process. Delete `<check>`.
- [ ] **Step 7: The refusal.** Run `tooling/clean_install.py groundly==1.9.0 --version 2.0.0rc1 --start-only`. Expected: exit 1, naming 1.9.0. This is the version that a student gets today without one.
- [ ] **Step 8: Write the results** below this step: the wheel's size, the time of the clean install, the download and the run's outcome. Commit: `docs: record the check of the installed wheel`

Once the PR is open, the coordinator confirms before the review ends that CI's jobs `install` and `browsers` are green on it. Item 9 is met only by `install` on GitHub's Mac.

---

## After the merge

Not part of the PR. Paul pushes `v2.0.0rc1` (item 28). If PyPI refuses, Paul adds the publisher: owner `paulhondola`, repository `groundly`, workflow `publish.yml`, environment `pypi`. An agent then runs, outside the repository:

```
python clean_install.py groundly==2.0.0rc1 --version 2.0.0rc1 --corpus <copy of tests/fixtures/corpus>
```

It must pass with models it downloaded itself. Then `uv tool install groundly` without a version, in folders of its own, must still give 1.9.0.

Later, not here: item 25, a bot that suggests a release. The website, the notes and 2.0.0 belong to `release-2-0`.
