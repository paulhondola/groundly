# Groundly v2 Phase 5 — Configurable extraction, chunking and search

**Design approved · 14 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 4 acceptance](2026-12-13-v2-phase-4-services-on-demand-design.md#acceptance) · [Phase 5a design](2026-12-14-v2-phase-5a-pipeline-design.md)

## Why this phase exists

The thesis asks how much of Groundly has to change to compare two OCR engines or two fusion strategies. Phase 4 already reproduces v1's APD retrieval scores. Phase 5 keeps that control and separates the work of defining an extension point from the work of adding the next implementation. A student can keep a working index while trying another engine. A researcher can vary one stage at a time through the same pipeline students use.

Phase 5 has no standalone v1 rows in the [parity matrix](../../v2/parity.md). Its evidence is working extensions, measured costs and reviewable diffs. The topic and question gates, passage handles and immutable accepted evidence belong to Phase 6, which is built first.

## Delivery and approaches

One large PR would bury the cost of each adapter in the pipeline refactor. A separate benchmark implementation would leave production extensibility untested. We chose five independently reviewable PRs. Each has its own design, implementation plan, tests and acceptance record. Main phases merge directly into `main`. There is no permanent rebuild branch.

| PR | Feature | Evidence needed to close it |
| --- | --- | --- |
| [5a](2026-12-14-v2-phase-5a-pipeline-design.md) | Verify source bytes, inspect and clear a shared extraction cache, and compare page-local structural and fixed-size chunking. Fixed-size selection is internal until 5b. | Retrieval and performance gates, cache reuse, source integrity and failure isolation |
| 5b | Select chunkers through named presets, switch active indexes and retrieval profiles, reject outdated searches and validate folder languages and ignore rules. | Switch without rebuilding, reject incompatible changes, exercise strict freshness and preflight across hosts |
| 5c | Select RRF or a second fusion strategy and compare explained rankings on the same index. | Same index and queries, ranked results and measured differences, extension diff |
| 5d | Install and use Granite-Docling or optional MinerU2.5 for OCR alongside standard Docling. | Real extraction with each engine, independent adapter diffs, offline and resource checks |
| 5e | Split passages at topic changes with the existing local BGE-M3 embedder as an experimental option. | Same cached extraction, boundary and citation tests, cost and retrieval comparison, extension diff |

5a is merged. 5b is built as 5b1 and 5b2. 5b–5e start on 1 March 2027 at the latest ([order and reason](2026-12-09-v2-architecture-design.md#order-of-the-remaining-phases)). 5c, 5d and 5e depend on 5b and can be evaluated independently. Consolidate measurements after the five PRs. The core thesis comparisons remain OCR and fusion. Semantic chunking is a separate experiment that can be deferred by an explicit scope decision if the timetable changes. This overview records cross-phase decisions. The later phase specs settle their remaining implementation choices.

## To settle before 5b

Exploring 5b and 6b found five points that its design has to resolve. 5b can probably be smaller than described below.

- **OCR languages do nothing today.** The bundled PP-OCRv6 model is multilingual: `ro`, `de`, `fr` and the default all select the same file. Greek, Russian, Korean and Arabic are refused. A language setting needs an engine that reacts to it.
- **Profile compatibility has nothing to check.** Every index holds the dense, sparse and BM25 channels, so no profile can be incompatible until an index without one exists.
- **Two rules conflict.** Plain indexing updates only standard Docling, and an outdated active index refuses searches. A student with another index active would lose search after an ordinary `groundly index`.
- **Both gates must stay fixed.** They pass only their depth and reranking to RAG. Once profiles can change channels, fusion or candidate depth, the gates have to fix those too.
- **Maps and questions exist by then.** Adding per-representation state migrates `subject.db` files that hold them.

## What changes an index

A **build preset** is a mutable global definition. Building a **representation** captures an immutable resolved configuration and its fingerprint in the subject. It identifies the provider, extraction engine and model revisions, chunking strategy and parameters, pinned embedding identity and indexed channels. Editing the preset never changes an existing build. A representation has one engine and one chunker across all sources. Per-source extraction settings participate in each file's processing identity. Changing a language reprocesses only the affected source.

A **retrieval profile** is a named, live global definition for querying a compatible representation. It chooses among indexed channels, fusion and its parameters, candidate depths, reranking, top-k and filters. These changes require no indexing. Check compatibility on selection and on each edit. Reject incompatible edits atomically and identify affected subjects. Resolve once per operation so an edit cannot change a running search. Record the resolved configuration and fingerprint in benchmarks and later in accepted evidence provenance. The Phase 6 verification profile stays fixed and separate.

We chose persistent subject-local indexes over rebuilding a single index or keeping experiments in scratch homes only. This costs storage on explicit request and preserves the student's working index. Core separates shared material identity, revision and availability from each representation's per-file revision, configuration, outcome, error and processing statistics. RAG owns each derived index. Topics, questions and progress stay shared at subject level.

## Indexing, activation and search in 5b

| Student action | Effect |
| --- | --- |
| `groundly index apd` | Build or update standard Docling, even when another representation is active. |
| `groundly index apd --representation granite` | Explicitly target that named representation. Granite and MinerU are opt-in. |
| `groundly index apd --all-representations` | Update the subject's representations, standard Docling first. Respect the single index lane and subject admission. |
| Activate a usable representation | Check the selected profile, then switch atomically. Only this representation serves student and agent searches. Other subjects have independent selections. |

The first usable build activates automatically. Subsequent builds never switch the student. A failed experiment cannot replace the working index. A concurrent build of another representation leaves the active one available while it remains current. Refuse deletion of the active representation until another is selected. Subject removal retains its own existing lifecycle.

Freshness is evaluated against the latest committed explicit scan. There is no filesystem watcher. **Current** means every eligible material has a processing outcome for the current known revision and effective extraction settings. **Complete** means none of the required material failed. Keep the two conditions separate.

| Condition | Search behavior |
| --- | --- |
| Ready and active | Serve cited hits. |
| Partial with usable current content | Warn on activation, allow search, report incomplete coverage to students and agents. Exclude failed files and all previous revisions of them. |
| New material, changed revision or changed applicable settings awaiting processing | Refuse search with a machine-readable cause and recovery action. Never silently switch, refresh or serve stale passages. |
| Pending, building, failed without usable results, or inactive | No search against that representation. |
| Explicitly removed or newly ignored | Revoke eligibility across all representations at successful scan commit. Remaining up-to-date files stay searchable. Purge obsolete index entries on each representation's next update. |
| Temporarily unavailable | Keep the last known revision and availability flag under the existing offline rules. Unavailability alone is not removal. |

Apply exclusions in **every channel before selecting candidates**. Dropping hits after top-k can hide all eligible results. Enforce eligibility on page reads, MCP resources and the inline material route. In a 5b regression test, save a working PDF URL, ignore that file, commit the scan, then require a 404 for the old URL and no passages from that file through any host. Accepted evidence from Phase 6 retains its independent history. A changed active representation must never silently resolve an old passage handle to different evidence.

## Source configuration in 5b

Only OCR languages in `.groundly/config.toml` and exclusion patterns in `.groundly/ignore` belong to a linked folder. Source languages override preset defaults. Ignore rules set shared material eligibility. A folder cannot select a strategy, trigger model installation, execute code or reach outside its root.

Validate all selected source configurations for the entire job before applying scans, mutating material or index state, loading models or extracting. Collect all errors with file, location and corrective action. An unknown key, invalid language or malformed ignore rule aborts the whole operation, including an all-representations request. Retain the previous committed state. Existing handling of an unplugged source still applies. Job admission and recording a failed preflight remain possible.

## Proving the extensions

- **5c.** Establish the fusion interface with RRF first. Compare the second strategy against RRF using identical channels, query set, index and reranker settings. Preserve meaningful explanations. The 5c design chooses the algorithm and any channel score requirements.
- **5d.** Keep Docling + RapidOCR as the standard. Ship Granite-Docling support with the student install. MinerU2.5 belongs to `groundly[research]`. Recheck backend licenses and model distribution before shipment per [architecture group 4](2026-12-09-v2-architecture-design.md#group-4--knowledge-and-retrieval). Retain the private model store, pinned assets, fetch-only network access, offline execution and Apple Silicon process constraints. Settle optional download selection and platform support in 5d.
- **5e.** Boundaries may use neighboring units' embedding similarity within a page. Measure the additional embedding work separately from embedding final chunks. No new remote model, duplicate BGE-M3 instance or semantic default. Settle segmentation and tuning in 5e.

For each extension, record the base and extension commits, changed files, registration and adapter diff, and tests. Count packaging, model pins, fixtures and benchmark changes separately and report them. A change to Core or shared pipeline logic needed to add the next strategy fails the extension claim. Resolve the missing abstraction explicitly before claiming success. Do not hide supporting changes in the adapter count.

Run `bench/` through product ports with pinned input revisions, effective configurations, model revisions and hardware recorded. Report quality, elapsed time, memory and reuse. Three engines × three chunkers × two fusion strategies × reranking on/off give 36 possible configurations from nine indexes and three extraction variants per document, assuming compatible settings. This describes reuse potential, not a requirement to run every combination. Keep course data and raw results out of git.
