# Groundly v2 Phase 5 — Configurable extraction, chunking and search

**Design approved · 14 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 4 acceptance](2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance) · [Phase 5a design](2026-12-14-v2-phase-5a-pipeline-design.md)

## Why this phase exists

The thesis asks how much of Groundly has to change to compare two OCR engines or two fusion strategies. Phase 4 already reproduces v1's APD retrieval scores. Phase 5 keeps that control and separates the work of defining an extension point from the work of adding the next implementation. A student can keep a working index while trying another engine. A researcher can vary one stage at a time through the same pipeline students use.

Phase 5 has no standalone v1 rows in the [parity matrix](../../v2/parity.md). Its evidence is working extensions, measured costs and reviewable diffs. The topic and question gates, passage handles and immutable accepted evidence belong to Phase 6, which is built first.

## Delivery and approaches

One large PR would bury the cost of each adapter in the pipeline refactor. A separate benchmark implementation would leave production extensibility untested. We chose independently reviewable PRs: 5a, 5b1, and then one for each card. Each component has one design, and each card its own implementation plan, tests and acceptance items. Main phases merge directly into `main`. There is no permanent rebuild branch.

| PR | Feature | Evidence needed to close it |
| --- | --- | --- |
| [5a](2026-12-14-v2-phase-5a-pipeline-design.md) | Verify source bytes, inspect and clear a shared extraction cache, and compare page-local structural and fixed-size chunking. Fixed-size selection is internal until 5b2. | Retrieval and performance gates, cache reuse, source integrity and failure isolation |
| [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) | Search only files indexed at their present revision, report the files left out, and read ignore rules from source folders. | Every file state checked across hosts, a refused rules file that changes nothing, unchanged ranking and speed |
| [5b2](2026-12-22-v2-phase-5b2-several-indexes-design.md) | Keep several indexes in a subject, built from named presets that choose the chunker, and switch the active one. | Switch without rebuilding, saved citations found by text in another index, both gates measured on it |
| 5c | Add retrieval profiles, select RRF or a second fusion strategy and compare explained rankings on the same index. | Same index and queries, ranked results and measured differences, extension diff |
| 5d | Install and use Granite-Docling or optional MinerU2.5 for OCR alongside standard Docling. | Real extraction with each engine, independent adapter diffs, offline and resource checks |
| 5e | Split passages at topic changes with the existing local BGE-M3 embedder as an experimental option. | Same cached extraction, boundary and citation tests, cost and retrieval comparison, extension diff |

5a and 5b1 are merged. The rest starts on 1 March 2027 at the latest ([reason](2026-12-09-v2-architecture-design.md#7-phases)). 5d and 5e depend on 5b2. 5c doesn't: it works on whichever index is active. All three can be evaluated independently. Consolidate measurements after the last PR. The core thesis comparisons remain OCR and fusion. Semantic chunking is a separate experiment, which Paul decided on 1 January 2027 to build. This overview records cross-phase decisions. The later phase specs settle their remaining implementation choices.

## What was settled before 5b

Exploring 5b found that its first description was too large and partly wrong. On 22 December 2026 it was split and changed:

- **OCR languages are dropped.** The bundled PP-OCRv6 model reads the same file for `ro`, `de`, `fr` and the default, and refuses Greek, Russian, Korean and Arabic, so a language setting would change nothing.
- **Retrieval profiles move to 5c**, the first phase with something to choose. The compatibility check is dropped: every index holds the dense, sparse and BM25 channels, so no profile can be incompatible.
- **Files waiting to be indexed no longer block search.** They are left out and counted. Under the first rule, one changed PDF blocked the course until a run finished.
- **Plain indexing updates the active index**, not always standard Docling. Otherwise a student using another index would fall further behind after every run.
- **Both gates keep their own fixed search** and run it on the active index.
- **Presets are built-in names only.** Editing presets would need validation and rules for indexes built before an edit. The benchmark can still pass exact settings.

## What changes an index

A **build preset** is a built-in name for a set of choices. Building a **representation** records what it was built with in its folder's `manifest.json`: the provider and the pinned embedding identity, and from `index-presets` the chunker, its settings and its version. The extraction cache identifies the engine and its model revisions. When a later Groundly changes what a preset means, its index is rebuilt on its next run. A representation has one engine and one chunker across all sources. The extraction engine is fixed to Docling until 5d, which first makes that step replaceable in commits of its own and then adds each engine.

A **retrieval profile** (5c) is a built-in name for how a representation is searched, the same for every subject. It holds the channels, the depth, the fusion method and the rerank pool, and is chosen per search. Choosing another requires no indexing. Reranking and the number of results stay options of each search, and files that aren't searchable are always left out. The reply to a single search names the settings it used, and the comparison records them. Accepted evidence keeps only its gate's own label. The gates' own searches stay fixed and separate. See the [5c design](2026-12-25-v2-search-fusion-design.md).

We chose persistent subject-local indexes over rebuilding a single index or keeping experiments in scratch homes only. This costs storage on explicit request and preserves the student's working index. Core separates shared material identity, revision and availability from each representation's per-file revision, configuration, outcome, error and processing statistics. RAG owns each derived index. Topics, questions and progress stay shared at subject level.

## Several indexes in 5b2

The [5b2 design](2026-12-22-v2-phase-5b2-several-indexes-design.md) defines the presets, building, switching and deleting, and how a saved citation is found in another index. In short: a subject has at most one index per preset, `default` (structural) and `fixed` (fixed-size); one is active and serves searches, both gates and exports; plain indexing updates only that one; and a citation is valid while its exact text is still in its file, whichever way an index splits it.

A preset is offered to students only after both gate benchmarks pass on it. Until then only the benchmarks can use it. This also holds for the engines of 5d, with [one exception, MinerU as experimental](2026-12-27-v2-extraction-design.md#choosing-an-engine). The chunker of 5e [stays for benchmarks only](2027-01-01-semantic-chunking-design.md#decisions).

## Files left out of search, from 5b1

The [5b1 design](2026-12-22-v2-phase-5b1-current-files-design.md) defines the state of a file, what every read does with it, and the ignore rules. In short: a file is searchable when the active index holds its last scanned revision; every other file is left out of each channel before candidates are picked; waiting and failed files are counted for the student and the agent; and a deleted or ignored file is gone from every read, saved links included. Accepted evidence keeps its own history.

A source folder can hold ignore rules in `.groundly/ignore`, and nothing else. All selected configurations are checked before a job changes anything, and a fault aborts the job. A folder cannot select a strategy, trigger model installation, execute code or reach outside its root.

## Proving the extensions

- **5c.** Establish the fusion interface with RRF first. Compare the second strategy against RRF using identical channels, query set, index and reranker settings. Preserve meaningful explanations. The [5c design](2026-12-25-v2-search-fusion-design.md) chooses the algorithm and what channels hand over.
- **5d.** Keep Docling + RapidOCR as the standard. Ship Granite-Docling support with the student install. MinerU2.5 belongs to `groundly[research]`. Recheck backend licenses and model distribution before shipment per [architecture group 4](2026-12-09-v2-architecture-design.md#group-4--knowledge-and-retrieval). Retain the private model store, pinned assets, fetch-only network access, offline execution and Apple Silicon process constraints. Settle optional download selection and platform support in 5d.
- **5e.** Boundaries may use neighboring units' embedding similarity within a page. Measure the additional embedding work separately from embedding final chunks. No new remote model, duplicate BGE-M3 instance or semantic default. The [semantic-chunking design](2027-01-01-semantic-chunking-design.md) settles segmentation and its fixed settings, and keeps it for benchmarks only, whatever the gates say.

For each extension, record the base and extension commits, changed files, registration and adapter diff, and tests. Count packaging, model pins, fixtures and benchmark changes separately and report them. A change to Core or shared pipeline logic needed to add the next strategy fails the extension claim. Resolve the missing abstraction explicitly before claiming success. Do not hide supporting changes in the adapter count.

Run `bench/` through product ports with pinned input revisions, effective configurations, model revisions and hardware recorded. Report quality, elapsed time, memory and reuse. Three engines × three chunkers × two fusion strategies × reranking on/off give 36 possible configurations from nine indexes and three extraction variants per document, assuming compatible settings. This describes reuse potential, not a requirement to run every combination. Keep course data and raw results out of git.
