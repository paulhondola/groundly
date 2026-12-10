# CI: one Python job per workspace project

## Why

The single `python` job in `.github/workflows/ci.yml` runs every check for the whole
workspace in sequence. A red check says "python" and nothing more; the first failing step
also hides every step after it. Splitting by workspace project makes the PR checks list
name the project that broke.

## Goals / non-goals

- Goal: one check per workspace member, named after it, running that member's tests and
  type check independently (`fail-fast: false`).
- Goal: cross-cutting checks keep running, in their own job.
- Non-goal: skipping projects whose files did not change (path filters). Rejected for
  now: `contracts` and `client` feed nearly everything, so a hand-kept dependency map
  would drift; running all seven is cheap.
- Non-goal: touching the `web` or `macos` jobs.

## Approaches considered

1. **Per-project matrix** (chosen): one matrix job over the 7 members + one `workspace`
   job.
2. Split by check kind (lint / types / imports / tests): simpler, but a red "tests"
   still does not say which project.
3. Matrix + path filters: fewer runs, needs a dependency map that drifts.

## Design

Replace the `python` job with two jobs.

**`py` — matrix, `fail-fast: false`**, one entry per member:

| name        | src                   | tests              |
|-------------|-----------------------|--------------------|
| cli         | `apps/cli`            | `tests/cli`        |
| mcp         | `apps/mcp`            | `tests/relay`      |
| server      | `apps/server`         | `tests/server`     |
| client      | `packages/client`     | `tests/client`     |
| contracts   | `packages/contracts`  | `tests/contracts`  |
| telemetry   | `packages/telemetry`  | `tests/telemetry`  |
| rag         | `services/rag`        | `tests/rag`        |

Steps: checkout, setup-uv (cache on), `uv sync --locked`, `pyrefly check <src>/src`,
`pytest <tests> -m "not slow" -q`.

**`workspace`**: `uv sync --locked`, `ruff check .`, `ruff format --check .`,
`lint-imports`, `pytest tests/architecture tests/integration tests/e2e tests/security
-m "not slow" -q`.

## Constraints

- Every test folder under `tests/` must be covered by exactly one job. A new member or
  test folder needs a matrix entry; a missing one silently goes untested.
- `--locked` everywhere, as today.

## Left to the builder

- Whether `pyrefly check <path>` honours the root `[tool.pyrefly]` config (the `mlx.*`
  ignore); if not, use `--project-includes` or equivalent.
- Guard for the coverage constraint (e.g. a small step that diffs `ls tests/` against the
  folders the jobs name). Builder's call whether it is worth the lines.
- Full workspace `uv sync` per job (my call). `uv sync --package <member>` would also catch
  undeclared dependencies, but needs checking that the root `dev` group still installs.
