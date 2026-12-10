# v2 Phase 0 — baseline

Parent: [v2 architecture](2026-12-09-v2-architecture-design.md). Reference: v1 at `d4cc0fb`.

## Why

A clean rebuild loses behavior nobody remembers. v1's ~1,600 tests encode much of that behavior (cancellation after committed writes, concurrent duplicate submissions, hostile bundles, process cleanup, private data kept out of exports). Phase 0 turns v1 into an explicit checklist and a set of numbers, so every later phase can say what it ported, what it retired on purpose, and whether it got slower.

## Deliverables

### 1. Parity matrix — `docs/v2/parity.md`

One row per v1 capability, grouped by surface:

- every MCP tool (11 entries, pinned by v1 `tests/mcp/test_mcp_server.py`)
- every CLI verb (`index list title remove drop search import export backup restore config models skill mcp serve start`)
- every `/api/*` route in v1 `groundly/web/` (34 route decorators at `d4cc0fb`)
- every page view and page action (map, test, result, share/export, backup, devices, agent switcher, run queue)
- background behaviors that no surface names (start.json forwarding, activity logging, idle model unload, schema upgrades, extraction isolation per file)

Columns: `capability | v1 reference (file or test) | v2 phase | status (pending / ported / redesigned / retired) | v2 tests`. A row marked *redesigned* or *retired* names the decision that changed it (for example: standalone CLI → retired by v2 group 1; stdio forwarding → replaced by the relay). Phase 10 closes only when no row is *pending*.

### 2. Behavior-test inventory — inside the parity matrix

For each high-risk area, list the v1 tests whose intent must be ported, by file and test name. High-risk areas (from the risk-based testing decision): verification gate, topic gate, evidence and citations, transactions and cancellation races, import/export trust boundary, privacy boundary, worker isolation, local exposure (Host/Origin checks, Tailscale perimeter), ACP isolation. Low-risk tests (formatting, copy) are not listed; their behavior is covered by the capability row.

### 3. Baseline measurements

Run v1's own bench at `d4cc0fb` (v1 checkout, unchanged) on this machine, one session:

```bash
uv run python -m bench.index.run --stacks product --runs 5 --subject apd --input <apd materials> --keep-homes
uv run python -m bench.retrieval.run --home <kept home> --subject apd --queries bench/retrieval/queries/apd.json --arm product
```

Record, per subject (apd, and pm if time allows): index wall time and its extract/embed split, peak RSS, `search` p50/p95, `hit_within1@8`. Results stay in `bench/results/` (gitignored); `docs/v2/baseline.md` records only the session id, machine, commands and the headline numbers, so Phase 10 can rerun the same commands against v2.

### 4. Fixtures

A small synthetic corpus under `tests/fixtures/corpus/` usable by every phase's tests: two text-layer PDFs (one with headings, one multi-page), one scanned page image, one Markdown file, one nested folder (`Lectures/`, `Labs/`) so the folder-tree behavior of Phase 2 has data. Generated or license-free only; no course material.

### 5. v2 agent instructions

Replace the v1 sections of `AGENTS.md`/`CLAUDE.md` and `.claude/rules/` in this worktree with v2 rules derived from the architecture spec: package and module boundaries, the hosts-reach-only-the-mediator rule, grounding/privacy/trust invariants (§3 of the parent), how to run each package's checks. v1 docs under `docs/` stay as reference material, marked as describing v1.

## Acceptance

- The parity matrix lists every MCP tool, CLI verb, `/api/*` route and page view of `d4cc0fb`, each with a v2 phase.
- Every high-risk area lists at least one v1 test by name.
- `docs/v2/baseline.md` holds the session id, commands and headline numbers; the commands rerun unchanged.
- The fixture corpus exists and contains no course material.
- The v2 agent instructions no longer describe v1 paths as current.

## Not in this phase

No application code. No dependency changes beyond what the fixture generation needs.
