# CI Per-Project Matrix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single `python` CI job with one job per workspace member plus a `workspace` job, so a red check names the project that broke.

**Architecture:** `.github/workflows/ci.yml` gets a `py` matrix job (7 entries, `fail-fast: false`) and a `workspace` job; `web` and `macos` are untouched. An architecture test guards that every test folder under `tests/` is named by exactly one job.

**Tech Stack:** GitHub Actions, uv, pyrefly, pytest, ruff, import-linter.

**Spec:** `docs/superpowers/specs/2026-12-10-ci-per-project-matrix-design.md`

## Global Constraints

- `--locked` on every `uv` invocation, as today.
- Full workspace `uv sync --locked` in every job.
- pytest runs with `-m "not slow" -q` (slow tests stay in the `macos` job).
- `web` and `macos` jobs unchanged.

## Review Focus

- A new folder under `tests/` that no job names → it must fail CI, not go silently untested. Pinned by `test_every_test_folder_is_run_by_exactly_one_ci_job`.
- A test folder named by two jobs → runs twice; pinned by the same test (exactly-once).
- `pyrefly check <path>` without `-c` picks the nearest config, which may be the member's own `pyproject.toml` and drop the root `mlx.*` ignore → Linux runners fail on `rag`. Pinned by always passing `-c pyproject.toml` (verified locally: `uv run --locked pyrefly check -c pyproject.toml services/rag/src` → 0 errors).
- `tests/fixtures` holds data, not tests → the guard must only count folders containing `test_*.py`.

---

### Task 1: Per-project CI matrix with a coverage guard

**Files:**
- Create: `tests/architecture/test_ci_matrix.py`
- Modify: `.github/workflows/ci.yml` (replace the `python` job)

**Interfaces:**
- Consumes: nothing.
- Produces: CI check names `py (cli)`, `py (mcp)`, `py (server)`, `py (client)`, `py (contracts)`, `py (telemetry)`, `py (rag)`, `workspace`.

- [ ] **Step 1: Write the failing test** in `tests/architecture/test_ci_matrix.py`

```python
def test_every_test_folder_is_run_by_exactly_one_ci_job() -> None:
    # folders = direct subdirs of tests/ that contain any test_*.py (excludes fixtures)
    # for each: count re.findall(rf"\btests/{name}\b", ci_yml_text)
    assert uncovered == []      # folders named 0 times
    assert duplicated == []     # folders named more than once
```

Read `ci.yml` as plain text (no yaml dependency); locate repo root via `Path(__file__).parents[2]`.

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --locked pytest tests/architecture/test_ci_matrix.py -q`
Expected: FAIL, `uncovered` lists all 11 folders (architecture, cli, client, contracts, e2e, integration, rag, relay, security, server, telemetry).

- [ ] **Step 3: Rewrite the `python` job in `.github/workflows/ci.yml`**

`py` job: `strategy.fail-fast: false`, `matrix.include` with `{name, src, tests}`:

| name      | src                  | tests             |
|-----------|----------------------|-------------------|
| cli       | apps/cli             | tests/cli         |
| mcp       | apps/mcp             | tests/relay       |
| server    | apps/server          | tests/server      |
| client    | packages/client      | tests/client      |
| contracts | packages/contracts   | tests/contracts   |
| telemetry | packages/telemetry   | tests/telemetry   |
| rag       | services/rag         | tests/rag         |

`name: py (${{ matrix.name }})`. Steps: checkout, `astral-sh/setup-uv@v6` with `enable-cache: true`, `uv sync --locked`, `uv run --locked pyrefly check -c pyproject.toml ${{ matrix.src }}/src`, `uv run --locked pytest ${{ matrix.tests }} -m "not slow" -q`.

`workspace` job: checkout, setup-uv (cache on), `uv sync --locked`, `ruff check .`, `ruff format --check .`, `lint-imports`, `uv run --locked pytest tests/architecture tests/integration tests/e2e tests/security -m "not slow" -q`.

- [ ] **Step 4: Run the guard to verify it passes**

Run: `uv run --locked pytest tests/architecture/test_ci_matrix.py -q`
Expected: PASS

- [ ] **Step 5: Run every job's commands locally**

Run each matrix entry's pyrefly + pytest command and the `workspace` job's commands.
Expected: all exit 0. Then `uv run --locked pytest -m "not slow" -q` once and confirm its pass count equals the sum of the per-job counts (nothing lost in the split).

- [ ] **Step 6: Commit**

```bash
git add .github/workflows/ci.yml tests/architecture/test_ci_matrix.py
git commit -m "ci: one Python job per workspace project"
```
