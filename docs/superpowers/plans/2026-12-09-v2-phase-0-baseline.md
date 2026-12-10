# v2 Phase 0 — Baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn v1 into an explicit checklist (parity matrix), a set of reference numbers (baseline), a shared test corpus, and v2-native agent instructions, before any v2 application code exists.

**Architecture:** Documentation and data only. Two tests in `tests/architecture/` make the parity matrix and the fixture corpus checkable; everything else is Markdown, a fixture generator run with throwaway dependencies, and one long benchmark run in the v1 checkout.

**Tech Stack:** Markdown, pytest, a one-off generator using reportlab and Pillow through `uv run --with` (not project dependencies), v1's own `bench/` suite.

**Spec:** `docs/superpowers/specs/2026-12-09-v2-phase-0-baseline-design.md` (parent: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`).

## Global Constraints

- Work directly on branch `v2-rebuild` in this worktree; commit after every task.
- v1 is retired. Its fixed reference is commit `d4cc0fb`; read v1 files with `git show d4cc0fb:<path>`. The v1 checkout used for the benchmark is `/Users/paulhondola/Developer/groundly` (its `HEAD` must be `d4cc0fb`).
- Never commit `docs/refactoring-draft.md`, anything under `bench/results/` or `bench/reference/`, or any course material. Fixtures are generated text only.
- No new runtime or dev dependency in any `pyproject.toml`. The fixture generator runs with `uv run --no-project --with reportlab --with pillow`.
- Python code follows the workspace's ruff settings (line length 100, target py311).
- Test command: `uv run --locked pytest tests/architecture -q`.

## Review Focus

- A parity row with a phase like `?` or `TBD` slipping through — the matrix test requires an integer 0–10 (Task 3, `test_capability_rows_are_well_formed`).
- A *redesigned* or *retired* row without the decision that changed it — required non-empty (Task 3, same test).
- A fixture PDF whose text is not actually in a text layer, so Phase 1's search test fails for the wrong reason — the corpus test reads the uncompressed stream (Task 2, `test_pdfs_carry_their_probe_text`).
- An `expected.json` probe pointing past a file's last page — checked (Task 2, `test_probes_point_at_real_pages`).
- Baseline commands that cannot be rerun in Phase 10 because they used a temporary path — `baseline.md` must name the materials path and the session id (Task 4, Step 5 check).

---

### Task 1: Move v1 docs aside and write v2 agent instructions

**Files:**
- Move (git mv): `docs/groundly-spec.md`, `docs/architecture/`, `docs/use-cases/`, `docs/tech-stack/`, `docs/infrastructure/`, `docs/guides/`, `docs/diagrams/` → under `docs/v1/` (same relative names)
- Keep in place: `docs/design/` (brand assets), `docs/superpowers/`, `docs/agents/`
- Create: `docs/v1/README.md`
- Rewrite: `AGENTS.md`, `CLAUDE.md`, `.claude/rules/architecture.md`, `.claude/rules/conventions.md`, `.claude/rules/grounding-and-privacy.md`, `docs/agents/domain.md`
- Modify: `README.md` (section "Planning and migration"), `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (§1 and §3 references to v1 paths)

**Interfaces:**
- Produces: `AGENTS.md` as the single agent instruction file; `CLAUDE.md` contains only the line `@AGENTS.md`. Later phases add rules to `.claude/rules/` and link them from `AGENTS.md`.

- [ ] **Step 1: Move the v1 docs**

```bash
mkdir -p docs/v1
git mv docs/groundly-spec.md docs/architecture docs/use-cases docs/tech-stack docs/infrastructure docs/guides docs/diagrams docs/v1/
```

- [ ] **Step 2: Write `docs/v1/README.md`**

Two short paragraphs: these documents describe Groundly v1 as of `d4cc0fb`; they are reference material for porting behavior and are not maintained; the v2 source of truth is `docs/superpowers/specs/2026-12-09-v2-*.md` and `.claude/rules/`.

- [ ] **Step 3: Rewrite `AGENTS.md`**

Sections, in this order, each a few lines:
1. **Groundly v2** — one paragraph pitch (from `README.md`), bachelor thesis project, the architecture is a thesis result.
2. **Where things are decided** — the v2 architecture spec and phase specs (links), `docs/v2/parity.md`, `docs/v2/baseline.md`, `docs/v1/` as v1 reference only.
3. **Binding rules** — links to the three `.claude/rules/*.md` files with one line each; Codex and other agents must read them, Claude Code loads them automatically.
4. **Workspace** — the package table from `README.md` and the check commands (`uv sync --locked`, `uv run --locked pytest`, `uv run --locked --all-packages lint-imports --no-cache`, `uv run --locked --all-packages pyrefly check`, `uv run --locked --all-packages ruff check src apps packages services tests`).
5. **Working rules** — develop on `v2-rebuild`; a decision change updates the v2 spec in the same commit; review with the `security-reviewer` and `adversarial-reviewer` agents; keep `docs/refactoring-draft.md` out of commits.
6. **Issue tracker** — keep the existing GitHub Issues pointer to `docs/agents/issue-tracker.md`.

No v1 paths (`groundly/web`, `groundly/core`, `store.db`) as current facts.

- [ ] **Step 4: Make `CLAUDE.md` import `AGENTS.md`**

`CLAUDE.md` content is exactly one line: `@AGENTS.md`.

- [ ] **Step 5: Rewrite the three rule files from the architecture spec**

- `architecture.md` ← spec §5 groups 1–3 and 6: one explicitly started server; every host reaches it; workers private; four layers per module; hosts dispatch only through Mediary; Dishka out of domain code; RAG service owns extraction, models and `index.db`; Core never imports torch, docling or embedders; job manager and its states; uv workspace and single bundled install.
- `grounding-and-privacy.md` ← spec §3 and §5 group 4–5: grounding, gates, evidence snapshots with foreign keys inside `subject.db`, trust layers, privacy boundary, no key and no remote model (with the MeMo amendment marked "applies when MeMo lands").
- `conventions.md` ← spec §5 groups 7–8: contracts ownership, generated TS types, SvelteKit SPA prebuilt and committed, OTel with no course text, enforcement level, risk-based tests, failure messages name the cause, comments state intent not history.

Each file stays under 40 lines and states rules, not rationale (rationale lives in the spec).

- [ ] **Step 6: Update `docs/agents/domain.md`, `README.md` and the architecture spec references**

- `domain.md`: decisions live in the v2 specs under `docs/superpowers/specs/2026-12-09-v2-*.md`.
- `README.md` "Planning and migration": point to the v2 specs, the parity matrix and `docs/v1/`.
- Architecture spec: `docs/groundly-spec.md` §12 → `docs/v1/groundly-spec.md` §12; "their wording in v1 `.claude/rules/` and `docs/architecture/`" → "their wording at `d4cc0fb` (`.claude/rules/`, now `docs/v1/architecture/`)".

- [ ] **Step 7: Verify no current-tense v1 references remain**

Run: `grep -rnE 'groundly/(web|core|agents|mcp|ingestion|retrieval|llm)/|store\.db' AGENTS.md .claude/rules docs/agents README.md`
Expected: no output.

Run: `grep -rln 'docs/groundly-spec.md\|docs/architecture/' --include=*.md . | grep -v '^./docs/v1/\|^./docs/superpowers/'; grep -n 'docs/groundly-spec.md' docs/superpowers/specs/2026-12-09-v2-*.md`
Expected: no output (v1-era specs and plans under `docs/superpowers/` keep their old paths).

- [ ] **Step 8: Commit**

```bash
git add -A docs AGENTS.md CLAUDE.md .claude/rules README.md
git commit -m "docs: move v1 docs aside and write v2 agent instructions"
```

---

### Task 2: Fixture corpus

**Files:**
- Create: `tooling/make_fixtures.py`
- Create (generated, committed): `tests/fixtures/corpus/Lectures/01-processes.pdf`, `tests/fixtures/corpus/Lectures/02-memory.pdf`, `tests/fixtures/corpus/Labs/README.md`, `tests/fixtures/corpus/Labs/scan-clock.png`, `tests/fixtures/corpus/expected.json`
- Test: `tests/architecture/test_fixture_corpus.py`

**Interfaces:**
- Produces: the corpus at `tests/fixtures/corpus/` and `expected.json`, a list of `{"query": str, "path": str, "page": int | null}`. Phases 1 and 2 use it for search and folder-tree acceptance.

- [ ] **Step 1: Write the failing test**

```python
"""The shared fixture corpus: generated text only, a real text layer, probes that resolve."""

import json
import re
from pathlib import Path

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"
PAGE = re.compile(rb"/Type /Page\b")


def test_corpus_has_exactly_these_files():
    files = {p.relative_to(CORPUS).as_posix() for p in CORPUS.rglob("*") if p.is_file()}
    assert files == {
        "Lectures/01-processes.pdf",
        "Lectures/02-memory.pdf",
        "Labs/README.md",
        "Labs/scan-clock.png",
        "expected.json",
    }


def test_pdf_page_counts():
    assert len(PAGE.findall((CORPUS / "Lectures/01-processes.pdf").read_bytes())) == 3
    assert len(PAGE.findall((CORPUS / "Lectures/02-memory.pdf").read_bytes())) == 1


def test_pdfs_carry_their_probe_text():
    assert b"fixed time quantum" in (CORPUS / "Lectures/01-processes.pdf").read_bytes()
    assert b"circular wait" in (CORPUS / "Lectures/01-processes.pdf").read_bytes()
    assert b"not resident in physical memory" in (CORPUS / "Lectures/02-memory.pdf").read_bytes()


def test_scan_is_a_png_without_text():
    data = (CORPUS / "Labs/scan-clock.png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"clock algorithm" not in data


def test_probes_point_at_real_pages():
    probes = json.loads((CORPUS / "expected.json").read_text())
    assert len(probes) == 5
    for probe in probes:
        target = CORPUS / probe["path"]
        assert target.is_file(), probe
        if target.suffix == ".pdf":
            assert 1 <= probe["page"] <= len(PAGE.findall(target.read_bytes())), probe
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --locked pytest tests/architecture/test_fixture_corpus.py -q`
Expected: FAIL (corpus missing).

- [ ] **Step 3: Implement `tooling/make_fixtures.py`**

`main(out: Path = Path("tests/fixtures/corpus")) -> None`, writing these exact contents (the probes and later phases depend on them):

| File | Content |
|---|---|
| `Lectures/01-processes.pdf` | 3 A4 pages. Each: heading in Helvetica-Bold 18 pt, body sentence in Helvetica 11 pt. p1 "1 Processes" / "A process is a program in execution with its own address space." p2 "1.1 Scheduling" / "Round-robin scheduling gives each process a fixed time quantum." p3 "1.2 Deadlock" / "Deadlock requires mutual exclusion, hold and wait, no preemption and circular wait." |
| `Lectures/02-memory.pdf` | 1 page. "2 Virtual memory" / "A page fault occurs when a referenced page is not resident in physical memory." |
| `Labs/README.md` | `# Lab 1 — Shell` blank line `Write a minimal shell that forks a child and calls execvp.` |
| `Labs/scan-clock.png` | 1654×2339 white RGB image, black text "The clock algorithm approximates LRU page replacement." at (150, 300), `ImageFont.load_default(size=48)` |
| `expected.json` | the five probes below, indented 2 spaces |

```json
[
  {"query": "time quantum round-robin", "path": "Lectures/01-processes.pdf", "page": 2},
  {"query": "circular wait deadlock conditions", "path": "Lectures/01-processes.pdf", "page": 3},
  {"query": "page fault not resident", "path": "Lectures/02-memory.pdf", "page": 1},
  {"query": "fork execvp minimal shell", "path": "Labs/README.md", "page": null},
  {"query": "clock algorithm LRU", "path": "Labs/scan-clock.png", "page": 1}
]
```

Use `reportlab.pdfgen.canvas.Canvas(path, pagesize=A4, invariant=1, pageCompression=0)` so output is byte-stable and the text stays readable in the file. Start the module with a docstring giving the run command.

- [ ] **Step 4: Generate the corpus**

Run: `uv run --no-project --with reportlab --with pillow python tooling/make_fixtures.py`
Expected: five files written; running it twice leaves `git status` unchanged after the first commit.

- [ ] **Step 5: Run the test to verify it passes**

Run: `uv run --locked pytest tests/architecture/test_fixture_corpus.py -q`
Expected: 5 passed.

- [ ] **Step 6: Commit**

```bash
git add tooling/make_fixtures.py tests/fixtures/corpus tests/architecture/test_fixture_corpus.py
git commit -m "test: add the generated v2 fixture corpus"
```

---

### Task 3: Parity matrix

**Files:**
- Create: `docs/v2/parity.md`
- Test: `tests/architecture/test_parity_matrix.py`

**Interfaces:**
- Produces: `docs/v2/parity.md` with two tables. Phase 10 extends the test to require no `pending` rows.

Table 1, under `## Capabilities`, columns exactly: `| Capability | Kind | v1 reference | v2 phase | Status | Decision | v2 tests |`. Kind ∈ `mcp`, `cli`, `api`, `page`, `background`. Status ∈ `pending`, `ported`, `redesigned`, `retired`. Every row starts `pending` except rows already decided as `redesigned` or `retired` by the architecture spec.

Table 2, under `## High-risk behavior tests`, columns exactly: `| Area | v1 test | v2 phase |`, v1 test written `tests/<path>.py::<test_name>`.

- [ ] **Step 1: Write the failing test**

```python
"""The v1 → v2 parity matrix names every v1 capability exactly once, with a phase."""

import re
from pathlib import Path

MATRIX = Path(__file__).parents[2] / "docs" / "v2" / "parity.md"

MCP = {
    "list_subjects", "search", "get_page", "outline", "submit_tree", "submit_questions",
    "remove_questions", "progress", "review_answers", "topic", "groundly://{subject}/{filename}",
}
CLI = {
    "groundly " + verb
    for verb in (
        "index", "list", "title", "remove", "drop", "search", "import", "export", "backup",
        "restore", "config", "config set", "models install", "models uninstall",
        "skill install", "skill uninstall", "mcp", "serve", "start",
    )
}
API = {
    "GET /api/activity", "GET /api/auth", "GET /api/backup", "POST /api/backup/run",
    "POST /api/backup/settings", "POST /api/pair", "GET /api/remote",
    "POST /api/remote/devices/{id}/revoke", "POST /api/remote/revoke-all", "GET /api/restore",
    "POST /api/restore", "POST /api/restore/inspect", "GET /api/runs",
    "POST /api/runs/queue/remove", "POST /api/runs/refresh", "POST /api/runs/stop",
    "GET /api/runs/stream", "GET /api/subjects", "GET /api/subjects/{subject}/attempts",
    "POST /api/subjects/{subject}/attempts", "GET /api/subjects/{subject}/attempts/{id}",
    "GET /api/subjects/{subject}/export", "GET /api/subjects/{subject}/export/info",
    "POST /api/subjects/{subject}/questions/{id}/check", "POST /api/subjects/{subject}/runs",
    "GET /api/subjects/{subject}/test", "GET /api/subjects/{subject}/tree",
}
PAGE = {
    "/", "/pair", "/connections", "/s/{subject}", "/s/{subject}/test",
    "/s/{subject}/attempts/{id}", "/s/{subject}/materials/{id}",
}
BACKGROUND = {
    "start.json forwarding", "activity logging", "idle model unload", "schema upgrades",
    "extraction isolation per file",
}
AREAS = {
    "verification gate", "topic gate", "evidence and citations",
    "transactions and cancellation", "import/export trust boundary", "privacy boundary",
    "worker isolation", "local exposure", "ACP isolation",
}
STATUSES = {"pending", "ported", "redesigned", "retired"}


def _table(heading: str) -> list[list[str]]:
    section = MATRIX.read_text().split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")][2:]
    return [[cell.strip().strip("`") for cell in row.strip("|").split("|")] for row in rows]


def test_every_v1_capability_has_exactly_one_row():
    names = [row[0] for row in _table("Capabilities")]
    assert len(names) == len(set(names)), "duplicate capability rows"
    missing = (MCP | CLI | API | PAGE | BACKGROUND) - set(names)
    assert not missing, sorted(missing)


def test_capability_rows_are_well_formed():
    for name, kind, ref, phase, status, decision, _tests in _table("Capabilities"):
        assert kind in {"mcp", "cli", "api", "page", "background"}, name
        assert ref, f"{name}: no v1 reference"
        assert phase.isdigit() and 0 <= int(phase) <= 10, f"{name}: phase {phase!r}"
        assert status in STATUSES, f"{name}: status {status!r}"
        if status in {"redesigned", "retired"}:
            assert decision, f"{name}: {status} without a decision"


def test_every_high_risk_area_names_a_v1_test():
    rows = _table("High-risk behavior tests")
    assert {row[0] for row in rows} == AREAS
    for area, test, phase in rows:
        assert re.fullmatch(r"tests/[\w/]+\.py::test_\w+", test), f"{area}: {test!r}"
        assert phase.isdigit() and 0 <= int(phase) <= 10, f"{area}: phase {phase!r}"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --locked pytest tests/architecture/test_parity_matrix.py -q`
Expected: FAIL (`docs/v2/parity.md` missing).

- [ ] **Step 3: Write `docs/v2/parity.md`**

One intro line, then the two tables. Fill every row by reading v1 at `d4cc0fb` (`git show d4cc0fb:<path>`). The capability name column uses exactly the strings in the test sets; extra rows (for example a page action like "Share dialog") are welcome. Assign phases with the architecture spec §7; these are already decided:

| v1 capability | v2 phase | Status | Decision |
|---|---|---|---|
| `search`, `groundly search`, `groundly start`, `groundly index` | 1 | pending | |
| `groundly mcp` | 1 | redesigned | group 1: stdio relay to the one server |
| `groundly serve` | 1 | retired | group 1: one server, `groundly start` |
| `start.json forwarding` | 1 | redesigned | group 1: no local fallback, relay only |
| `list_subjects`, `groundly list`, `groundly title`, `GET /api/subjects` | 2 | pending | |
| `groundly remove`, `groundly drop` | 2 | redesigned | group 5: `groundly remove <subject>`; sources are unlinked, never deleted |
| `/`, `extraction isolation per file` | 1 | pending | |
| `/s/{subject}` | 2 | pending | |
| `get_page`, `groundly://{subject}/{filename}`, `/s/{subject}/materials/{id}` | 3 | pending | |
| `schema upgrades` | 3 | redesigned | group 5: clean v2 schema baseline, no v1 upgrade path |
| `idle model unload`, `groundly models install/uninstall` | 4 | pending | |
| `outline`, `submit_tree`, `topic`, `submit_questions`, `remove_questions`, `groundly skill …`, `GET /api/subjects/{subject}/tree` | 6 | pending | |
| `progress`, `review_answers`, attempts and test routes, `POST /api/subjects/{subject}/questions/{id}/check`, `/s/{subject}/test`, `/s/{subject}/attempts/{id}` | 7 | pending | |
| `/api/runs*`, `POST /api/subjects/{subject}/runs` | 8 | pending | |
| export, import, backup, restore, pairing, remote, auth, activity routes and verbs, `groundly config`, `groundly config set`, `activity logging`, `/pair`, `/connections` | 9 | pending | |

High-risk table: at least one row per area, choosing tests from these v1 files: verification gate `tests/agents/test_verifier.py`; topic gate `tests/agents/test_topics.py`; evidence and citations `tests/core/test_store.py`, `tests/mcp/test_mcp_server.py`; transactions and cancellation `tests/web/test_runs.py`, `tests/ingestion/test_pipeline.py`; import/export trust boundary `tests/core/test_bundle.py`, `tests/core/test_restore.py`; privacy boundary `tests/core/test_bundle.py`, `tests/core/test_backup.py`; worker isolation `tests/ingestion/test_extract_worker.py`, `tests/ingestion/test_extract_session.py`; local exposure `tests/web/test_remote.py`, `tests/web/test_tailscale.py`, `tests/web/test_app.py`; ACP isolation `tests/web/test_acp_driver.py`, `tests/web/test_driver_runner.py`. List the tests whose *intent* must survive (races, hostile input, leaks), not every test.

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --locked pytest tests/architecture/test_parity_matrix.py -q`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add docs/v2/parity.md tests/architecture/test_parity_matrix.py
git commit -m "docs: add the v1 to v2 parity matrix"
```

---

### Task 4: Baseline measurements

Runs v1's own benchmark once in the v1 checkout. Expect several hours for five apd index runs; start it in the background.

**Files:**
- Create: `docs/v2/baseline.md`
- No code changes; results land in the v1 checkout's `bench/results/` (gitignored there).

**Interfaces:**
- Produces: `docs/v2/baseline.md`, read by Phase 10's performance review, which reruns the same commands against v2.

- [ ] **Step 1: Check the v1 checkout and data**

Run: `git -C /Users/paulhondola/Developer/groundly rev-parse --short HEAD && ls ~/.groundly/apd/materials | head -3`
Expected: `d4cc0fb` and a list of apd materials. If `HEAD` differs, stop and report.

- [ ] **Step 2: Sync the bench environment (v1 checkout)**

Run: `cd /Users/paulhondola/Developer/groundly && uv sync --extra dev --group bench`
Expected: exits 0.

- [ ] **Step 3: Run the index bench, keeping the home**

Run (background, from the v1 checkout):
```bash
uv run python -m bench.index.run --stacks product --runs 5 --subject apd \
    --input ~/.groundly/apd/materials --keep-homes --no-power
```
Expected: five runs with return code 0; note the printed session id and the kept home path. `--no-power` because `powermetrics` would need an interactive sudo prompt.

- [ ] **Step 4: Run the retrieval bench and the report**

```bash
uv run python -m bench.retrieval.run --home <kept home> --subject apd \
    --queries bench/retrieval/queries/apd.json --arm product --session <session> --no-power
uv run python -m bench.report.run --session <session>
```
Expected: `bench/results/export/R5.csv`, `R8.csv`, `R9.csv` and `R11.csv` exist.

- [ ] **Step 5: Write `docs/v2/baseline.md`**

Contents: date; machine (model, chip, RAM, macOS version); v1 commit `d4cc0fb`; session id; the exact commands from Steps 2–4 with the materials path `~/.groundly/apd/materials` written out; and one table:

| Metric | Source | Value |
|---|---|---|
| Index wall time, median of 5 (s) | R8 | |
| Extract / embed split (s) | R8 | |
| Peak RSS during indexing (MB) | R5 | |
| `search` p50 / p95 (ms) | R11 | |
| `hit_within1@8` | R9 | |

Check: `grep -c '~/.groundly/apd/materials' docs/v2/baseline.md` ≥ 1 and the session id appears.

- [ ] **Step 6: Commit**

```bash
git add docs/v2/baseline.md
git commit -m "docs: record the v1 performance baseline"
```
