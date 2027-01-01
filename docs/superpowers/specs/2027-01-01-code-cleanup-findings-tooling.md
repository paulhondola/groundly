# Findings for `cleanup-tooling`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/253)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.

`.servo/hooks`, `.claude/hooks` and `.claude/settings.json` are not in this card, because deliveries may not change them. The owner merges those separately.


## Code

**SJ-1** merge: `pyproject.toml:141-247` holds nine copies of "X reaches other modules only through their package API", and `:127-137` lists the nine modules again. Use one `forbidden` contract with `source_modules = ["groundly_server.modules.*"]` and `containers = ["groundly_server.modules.*"]` for the layers. A tenth module is then covered without anyone remembering it. Net −106. Risk: low. Evidence: tried with import-linter 2.17 on a scratch copy of the package. Both wildcard contracts are KEPT on the real code. Each is BROKEN, naming the line, when a cross-module or an upward import is planted in `jobs/domain.py`. `tests/architecture/test_import_contracts.py:65` asserts the old names (below). [recheck #122: it changes only the `layers` line]

### What the import contracts miss (the code obeys all of it today)
- Nothing stops an `application`, `ports` or `domain` from importing `sqlalchemy`, `sqlite3`, `infra.db`, `infra.subject_db`, `infra.progress_db` or `infra.mediation`. Only hosts are checked for the databases.
- Nothing stops a module from importing Dishka, FastAPI, FastMCP, Starlette or httpx outside `domain`.
- "Domain is framework-free" leaves out Starlette, Pydantic and OpenTelemetry.
- A scratch run with contracts for the first two was KEPT. Add both, about 25 lines. They need no code change.
- `S/infra/bridge.py` imports `modules.runs.ports`, where the other infra files use the package API. No rule covers infra.

## Tests

**SJ-23** merge: `tests/architecture/test_import_contracts.py`. With SJ-1 the eight runs at 45-65 become one run with a probe in every module. That adds `runs`, which the list leaves out today. The copied "copy the tree, plant a line, lint" becomes one helper. Net −25, and seven linter runs fewer. Risk: low. The test must check that the output names every module.

**CC-20 merge** — `tests/architecture/test_import_contracts.py`: 20-22 runs `lint-imports`, which CI runs one step earlier (`ci.yml:45`) and lefthook runs too (`lefthook.yml:20`). The probes at 25-42 and 85-92 become rows of one parametrized test. Keep the probes: they prove that the contracts bite. Add `runs` to the list at 47-56, and let the host rows check for `BROKEN`: 32 and 42 look only for the contract's name, which is printed when it holds too.
Net −25 lines. Risk: none. Evidence: CI, lefthook and `pyproject.toml` read.

## Code, continued

**TL-4 native** — `.github/workflows/ci.yml`: the cache step stands 7 times, the docling step 3 times, and the uv set-up in every job. YAML anchors: GitHub's docs describe `&` and `*` for workflows, but not merge keys (`<<`), so only whole blocks can be shared. Net −40 lines. Risk: medium: can only be proved by a CI run, and `tests/architecture/test_ci_matrix.py` reads the file as text. Makes #231's pinning a change in one place. Land after #231 or with it. Evidence: read the workflow and the docs.

**TL-5 delete** — `.github/hooks/impeccable.json` (13), a Copilot hook; only Claude Code is used. Also its path in `tooling/ci_jobs.py:151`. Net −14 lines. Risk: none. Evidence: grep finds no other use. [recheck #122: changes `ci_jobs.py`]

**TL-6 delete** — leftovers of v1: `.groundlyignore` (7, only `docs/v1` names it), the `.gitignore` entries `results-*.json`, `logs/` and `/data/` (about 7), `tooling/.gitkeep`. Net −14 lines. Risk: low. Before removing an ignore line, check that no checkout still holds such files: they could be course data and would show up as new files. Evidence: grep of each name over the tracked files.

## Dependencies

An import scan of every package found **no dependency to remove**. Declared but not imported, and needed: in RAG `transformers` and `rapidocr` (pins used through docling), `mlx-vlm`, and the `mineru-vl-utils` extra; in the bridge `groundly-mcp`, started as a program.

Imported but not declared, working because another package brings them: RAG `PIL`, `docling_core`, `safetensors`, `torch`, `pydantic`, `bs4`, `loguru`; server `mcp`, `pydantic`, `pydantic_core`, `starlette`, `opentelemetry`; relay `mcp`, `pydantic`; client `pydantic`; bridge `starlette`. The wheel pins the whole lockfile, so students aren't affected. Not a cut.

## Looks redundant, keep

- `.github/moved-site/research.html` and `engineering.html`: `404.html` forwards them too, but only with JavaScript, and it answers 404 without naming the new page to search engines. `tests/browser/test_moved_site.py` asserts both.
- `test_it_requires_none_of_our_own_packages` in `tests/packaging/test_wheel.py`: the lockfile comparison beside it looks like a cover, but this one alone names the packaging rule.
- `src/groundly/__init__.py`: the root wheel needs a module.
- `tooling/check_release.py` and the permission and digest checks in `tests/packaging/test_publish.py`: they guard the publish.
- The own `free_port` in `tooling/clean_install.py`: it runs with the standard library only.
- `tooling/ci_jobs.py` tables, `tooling/linux.sh`, `tooling/make_fixtures.py` (where the fixtures come from), `tooling/real_run.py` [recheck #117].
- `tests/conftest.py`: no finding.
