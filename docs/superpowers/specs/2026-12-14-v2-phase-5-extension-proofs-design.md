# Groundly v2 Phase 5 — Configurable extraction, chunking and search

**Design approved · 14 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 4 acceptance](2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance) · [Phase 5a design](2026-12-14-v2-phase-5a-pipeline-design.md)

## Why this phase exists

The thesis asks how much of Groundly has to change to compare two OCR engines or two fusion strategies. Phase 4 already reproduces v1's APD retrieval scores. Phase 5 keeps that control and separates the work of defining an extension point from the work of adding the next implementation. A student can keep a working index while trying another engine. A researcher can vary one stage at a time through the same pipeline students use.

Phase 5 has no standalone v1 rows in the [parity matrix](../../v2/parity.md). Its evidence is working extensions, measured costs and reviewable diffs. The topic and question gates, passage handles and immutable accepted evidence belong to Phase 6, which is built first.

## Delivery and approaches

One large PR would bury the cost of each adapter in the pipeline refactor. A separate benchmark implementation would leave production extensibility untested. We chose independently reviewable PRs, six since 5b was split. Each has its own design, implementation plan, tests and acceptance record. Main phases merge directly into `main`. There is no permanent rebuild branch.

| PR | Feature | Evidence needed to close it |
| --- | --- | --- |
| [5a](2026-12-14-v2-phase-5a-pipeline-design.md) | Verify source bytes, inspect and clear a shared extraction cache, and compare page-local structural and fixed-size chunking. Fixed-size selection is internal until 5b. | Retrieval and performance gates, cache reuse, source integrity and failure isolation |
| [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) | Search only files indexed at their present revision, report the files left out, and read ignore rules from source folders. | Every file state checked across hosts, a refused rules file that changes nothing, unchanged ranking and speed |
| 5b2 | Keep several indexes in a subject, built from named presets that choose the chunker, and switch the active one. | Switch without rebuilding, saved citations found by text in another index, both gates measured on it |
| 5c | Add retrieval profiles, select RRF or a second fusion strategy and compare explained rankings on the same index. | Same index and queries, ranked results and measured differences, extension diff |
| 5d | Install and use Granite-Docling or optional MinerU2.5 for OCR alongside standard Docling, and set OCR languages per folder where an engine reacts to them. | Real extraction with each engine, independent adapter diffs, offline and resource checks |
| 5e | Split passages at topic changes with the existing local BGE-M3 embedder as an experimental option. | Same cached extraction, boundary and citation tests, cost and retrieval comparison, extension diff |

5a is merged. 5b1 and 5b2 follow 8a and 9a. 5b–5e start on 1 March 2027 at the latest ([order and reason](2026-12-09-v2-architecture-design.md#order-of-the-remaining-phases)). 5c, 5d and 5e depend on 5b2 and can be evaluated independently. Consolidate measurements after the last PR. The core thesis comparisons remain OCR and fusion. Semantic chunking is a separate experiment that can be deferred by an explicit scope decision if the timetable changes. This overview records cross-phase decisions. The later phase specs settle their remaining implementation choices.

## What was settled before 5b

Exploring 5b found that its first description was too large and partly wrong. On 22 December 2026 it was split and changed:

- **OCR languages move to 5d.** The bundled PP-OCRv6 model reads the same file for `ro`, `de`, `fr` and the default, and refuses Greek, Russian, Korean and Arabic. A language setting needs an engine that reacts to it.
- **Retrieval profiles move to 5c**, the first phase with something to choose. The compatibility check is dropped: every index holds the dense, sparse and BM25 channels, so no profile can be incompatible.
- **Files waiting to be indexed no longer block search.** They are left out and counted. Under the first rule, one changed PDF blocked the course until a run finished.
- **Plain indexing updates the active index**, not always standard Docling. Otherwise a student using another index would fall further behind after every run.
- **Both gates keep their own fixed search** and run it on the active index.
- **Presets are built-in names only.** Editing presets would need validation and rules for indexes built before an edit. The benchmark can still pass exact settings.

## What changes an index

A **build preset** is a built-in name for a set of choices. Building a **representation** captures an immutable resolved configuration and its fingerprint in the subject. It identifies the provider, extraction engine and model revisions, chunking strategy and parameters, pinned embedding identity and indexed channels. When a later Groundly changes what a preset means, its index is rebuilt on its next run. A representation has one engine and one chunker across all sources. From 5d, per-source extraction settings participate in each file's processing identity, so changing a language reprocesses only the affected source.

A **retrieval profile** (5c) is a named, live global definition for querying a representation. It chooses among indexed channels, fusion and its parameters, candidate depths, reranking, top-k and filters. These changes require no indexing. Resolve once per operation so an edit cannot change a running search. Record the resolved configuration and fingerprint in benchmarks and later in accepted evidence provenance. The gates' own searches stay fixed and separate.

We chose persistent subject-local indexes over rebuilding a single index or keeping experiments in scratch homes only. This costs storage on explicit request and preserves the student's working index. Core separates shared material identity, revision and availability from each representation's per-file revision, configuration, outcome, error and processing statistics. RAG owns each derived index. Topics, questions and progress stay shared at subject level.

## Several indexes in 5b2

| Student action | Effect |
| --- | --- |
| `groundly index apd` | Update the active index, and only that one. |
| Index with a named preset | Build or update that index. The active one doesn't change. |
| Switch the active index | Atomic. Allowed when the index is behind, naming how many files are waiting. Refused when it has nothing usable. |
| Delete an index | Asks first. The active one can't be deleted. |

- A subject has at most one index per preset, named after it: `default` (Docling, structural chunker) and `fixed` (Docling, fixed-size chunker). `default` keeps its name because every subject's folder, its saved evidence and 9a's bundles already use it.
- The first usable build activates itself. Later builds never switch the student.
- Only the active index serves searches, both gates and exports. Other subjects have their own selection.
- The page shows the active index and how many files are waiting, and switches. The CLI also builds and deletes.
- A failed build can't replace a working index.
- Topics, questions and progress belong to the subject and survive every switch.

**Saved citations are matched by text.** A citation is valid while its exact text is still in its file, whichever way the index splits it. An agent gets a handle for it only where the active index holds the identical passage. Measured on `apd`:

| 2,187 passages of the structural index, looked up in a fixed-size one | Found |
| --- | --- |
| As an identical passage | 948 (43%) |
| As text on the same page, rebuilt from the stored passages and their spans | 2,187 (100%) |

After one block was edited in each of 182 files, all 1,752 untouched citations in them were still found as text, and 597 (34%) as identical passages. A block that starts in two overlapping windows must be rebuilt from its longest copy; taking the first one lost text on 10 of 964 pages.

**The gates on a fixed-size index.** Both cutoffs were set on the structural index. On fixed-size indexes of the same two courses, 126 of 127 real topics pass, as before (79 of 80 in `apd`, 47 of 47 in `passc`). Of the topics from the other course, 1 of 127 passes, against 4 before, and no foreign map passes whole. Real questions and wrong citations are to be measured before the 5b2 design.

## Files left out of search, from 5b1

The [5b1 design](2026-12-22-v2-phase-5b1-current-files-design.md) defines the state of a file, what every read does with it, and the ignore rules. In short: a file is searchable when the active index holds its last scanned revision; every other file is left out of each channel before candidates are picked; waiting and failed files are counted for the student and the agent; and a deleted or ignored file is gone from every read, saved links included. Accepted evidence keeps its own history.

A source folder can hold ignore rules from 5b1 and, from 5d, OCR languages in `.groundly/config.toml`. All selected configurations are checked before a job changes anything, and a fault aborts the job. A folder cannot select a strategy, trigger model installation, execute code or reach outside its root.

## Proving the extensions

- **5c.** Establish the fusion interface with RRF first. Compare the second strategy against RRF using identical channels, query set, index and reranker settings. Preserve meaningful explanations. The 5c design chooses the algorithm and any channel score requirements.
- **5d.** Keep Docling + RapidOCR as the standard. Ship Granite-Docling support with the student install. MinerU2.5 belongs to `groundly[research]`. Recheck backend licenses and model distribution before shipment per [architecture group 4](2026-12-09-v2-architecture-design.md#group-4--knowledge-and-retrieval). Retain the private model store, pinned assets, fetch-only network access, offline execution and Apple Silicon process constraints. Settle optional download selection and platform support in 5d.
- **5e.** Boundaries may use neighboring units' embedding similarity within a page. Measure the additional embedding work separately from embedding final chunks. No new remote model, duplicate BGE-M3 instance or semantic default. Settle segmentation and tuning in 5e.

For each extension, record the base and extension commits, changed files, registration and adapter diff, and tests. Count packaging, model pins, fixtures and benchmark changes separately and report them. A change to Core or shared pipeline logic needed to add the next strategy fails the extension claim. Resolve the missing abstraction explicitly before claiming success. Do not hide supporting changes in the adapter count.

Run `bench/` through product ports with pinned input revisions, effective configurations, model revisions and hardware recorded. Report quality, elapsed time, memory and reuse. Three engines × three chunkers × two fusion strategies × reranking on/off give 36 possible configurations from nine indexes and three extraction variants per document, assuming compatible settings. This describes reuse potential, not a requirement to run every combination. Keep course data and raw results out of git.
