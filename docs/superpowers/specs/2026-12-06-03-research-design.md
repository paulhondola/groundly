# Phase 3 · Reproducible experiments in a separate workspace

**Design draft · 6 December 2026 · baseline 91f1c44**

[Phase 1 · Architecture](2026-12-06-01-architecture-design.md) · [Phase 2 · Observability](2026-12-06-02-observability-design.md) · [Existing benchmarks](../../../bench/README.md)

## Purpose

A researcher should be able to compare OCR, retrieval, reranking and agent choices on the same course without changing a student's index, generated questions, progress or preferences. Students retain the ordinary page, simple indexing controls and the Phase 2 trace viewer. Research tools use the same production modules, verification gates and instrumentation.

Launch research explicitly. Keep one index per ordinary subject. Multiple index variants inside a subject remain deferred. A research workspace is a way to separate data for one user. It provides no operating-system sandbox or multi-tenant access control.

## Workspace contract

Today `GROUNDLY_HOME` selects the root for subject discovery, configuration, activity and `start.json`. The ACP driver supplies an absolute home to scoped MCP. These are the seams to test. A port alone cannot separate data.

| Property | Student process | Proposed research process |
| --- | --- | --- |
| Launch | Existing `groundly start` | Proposed `groundly research` and research CLI subcommands |
| Root | Existing configured home, normally `~/.groundly` | Dedicated `~/.groundly-research` by default |
| Web | Existing loopback port and optional pairing | Separate loopback origin, suggested port 8766, no remote pairing |
| Navigation | Subjects, practice, progress and traces | Datasets, extraction, retrieval, profiles, experiments and traces |
| Writable state | Student subjects and preferences | Research subjects, configuration, history, scratch files, cache and results |
| Models | Production adapters | Same adapters and compatible downloaded weights. Each process can still load its own copy. |

Resolve the two homes before creating anything. Reject equal or nested roots, links resolving to the same directory, aliases and ambiguous overrides. Never inherit a student home as the research destination. A missing research root or invalid configuration must never fall back to the student root. Bind the choice once per process before configuration or model discovery. Keep temporary files, locks, outcomes and forwarding discovery inside that workspace.

Use a private, reserved metadata directory without a subject manifest. Keep profiles, run records and labels outside ordinary subject directories. Use distinct browser origins and workspace-scoped preference keys. Reusing a port after shutdown must not resurrect settings from another workspace. Enforce research access in backend routes as well as navigation. Reject cross-origin state changes and direct access to research actions on the student server.

Do not change the student's registered MCP server, host configuration or default backup destination. Use scoped MCP launched with the research home. Check that both warm forwarding and direct execution resolve the intended workspace. Fail closed on stale or mismatched discovery. Until a workspace identity can be verified, disable research forwarding and execute locally. Keep automated backups, restores and remote access disabled in research initially. A host with filesystem access still has the user's rights. Require the Phase 1 isolation checks and use disposable fixtures for unqualified harness evaluations.

## From materials to a repeatable result

1. **Create a dataset.** Index an explicitly selected source folder or upload copies through the same staging and validation path as Phase 1. A second option imports an existing bundle using ordinary import validation. Show that a bundle can contain a topic tree and question bank. It excludes progress. Never mount a live student database, attach it for writes or link writable files across homes.
2. **Freeze the baseline.** Record source digests, language and page labels, expected query set, reference revision, approved model pins and the starting tree and bank state. Make a new dataset revision when any of these change. Keep raw references private. Cross-index labels use source digest and page, since chunk IDs can change.
3. **Save a profile.** The UI and CLI validate the same registered settings. Preview the earliest invalidated stage and estimated additional storage if known. Reject unavailable models and incompatible index identities. A profile cannot override verification or permit arbitrary executable paths.
4. **Plan a comparison.** Show changed settings, repetitions, trial order, cache state and any agent launches before starting. Default to serial execution. Require explicit initiation of host work that consumes the student's subscription. Cancel stops further trials and preserves partial results with their status.
5. **Run and inspect.** Freeze effective settings for each trial, execute the production operation and save measurements with an optional trace reference. A trace may expire or be disabled. Preserve the result and mark unavailable detail accurately. An interrupted write with unknown outcome needs a fresh subject before another trial.
6. **Compare and clean up.** Present paired differences, failures and sample counts. Delete only explicitly selected research artifacts after showing what they own. Keep reusable baselines independent of disposable runs. No experiment cleanup may cross the workspace root.

### Which changes need another subject?

| Question | Setup | What stays fixed |
| --- | --- | --- |
| Does the reranker help? | One read-only research index, reranking off and on, then vary pool size | Queries, judgments, channels, fusion and top K |
| Does OCR change retrieval? | One ordinary research subject per reader, indexed from identical source bytes | Page labels, chunker, embedding pin and retrieval strategy |
| Does chunk size matter? | Reuse compatible normalized pages and rebuild into separate subjects | Reader, source, tokenizer revision and downstream models |
| Does the agent improve accepted work? | Fresh ordinary subject per mutating trial from the same validated baseline | Skill, flow, input state, time budget and enforcement requirements |
| Does ACP differ from native launch? | Optional separate benchmark against a controlled reference implementation | Same host revision, model, effort, permissions, tools and capture coverage where verifiable |

An external MCP chat is not a native page-run baseline. If host versions, system instructions, policy or measurement coverage differ, label the result as a comparison of complete setups. Do not attribute differences to ACP alone. No second production launcher is required.

## Research UI and CLI

**Extraction inspector.** Select a dataset and page. Show the source alongside normalized text, heading carry, chunks, citations and token counts. Show skipped and blank pages explicitly. Use the existing guarded PDF route for stored PDFs, escaped text or a bounded raster preview. Never serve imported HTML or SVG as active content on the research origin. A preview runs without committing an index. Read course content only in the authorized dataset view. The trace contains timing and counts.

**Retrieval playground.** Choose supported channels, fusion settings, candidate depth, reranker and top K. Compare each candidate's channel ranks, fused rank and final rank alongside the cited page. Distinguish absent candidates from a score of zero. Hide unsupported controls with an explanation. Production gate policies remain fixed.

**Experiment comparison.** Select two immutable runs. Show differences in inputs before quality or latency. Link a discrepant result to its source and local trace when available. A saved profile edit creates a new revision. A CLI run of the same revision must resolve the same settings and produce equivalent measurements under deterministic fixtures.

The proposed CLI should support dataset preparation, profile validation, running a bounded comparison and reading results without a browser. Keep one orchestration path for both clients. Do not import `bench` from `groundly`. The existing benchmark suite can continue to call production code. Reuse its metric definitions through shared fixtures or a narrowly extracted dependency when both callers require it. Keep reference text and benchmark results out of version control.

## Measurement contract

A profile records intent. A trial records what actually ran. Preserve an immutable trial ID, dataset and label revisions, profile snapshot, code revision, model and adapter versions, backend, hardware class, cache state, trial order, seed where supported, requested and confirmed settings, result status, measurement units and optional trace ID. Exclude credentials and raw host configuration. Label unreported values as unknown. Keep private evaluation inputs separate from operational trace metadata.

| Area | Primary evidence | Guard against |
| --- | --- | --- |
| OCR | Word F1 on labeled pages, blank or failed pages, elapsed time and peak memory | Dropping failures or comparing different page subsets |
| Retrieval | Exact-page hit at K, same-file hit within one page and reciprocal rank within one page, matching `bench/retrieval/run.py` | Comparing chunk IDs across indexes, mixing K values or changing judgments |
| Reranking | Paired rank changes, hit-rate delta, scored pairs and added latency | Confusing a larger candidate pool with better scoring |
| Agent chores | Attempted, accepted, rejected, failed and uncertain writes, policy violations and independent quality review | Treating a completed turn or gate acceptance as evidence of answer quality |

Report counts and denominators, paired differences and uncertainty where sample size permits. Separate cold and warm trials, queue time and execution time. Alternate order, retain failures, report missing labels and keep tuning examples separate from held-out evaluation. Use a fixed query set and record metric versions. No performance target is assumed.

## Delivery and acceptance

1. Launch both workspaces with the same subject name and different sentinel content. Index, map, submit, grade, clear traces and delete a research trial. Verify student data, progress, configuration and backup destination remain unchanged. Repeat with stale discovery, swapped ports, path aliases, a canceled job and missing configuration.
2. Verify that research endpoints and navigation are absent from student mode. Reject cross-origin writes and remote research access. Check that subject export and backup exclude experiment metadata, trace data, labels and cached pages.
3. Run an OCR comparison and a reranker comparison through CLI and UI. Confirm the former uses separate subjects and the latter reuses one index. Compare fixed fixtures with the existing benchmark metrics. Changing a profile leaves earlier trial snapshots unchanged.
4. Repeat a mutating chore from identical clean baselines. Confirm a prior accepted tree or question cannot leak into the next trial. Delete its trace and verify the result remains intelligible.
5. Before promotion, amend the master specification, privacy and distribution docs, use cases and import-layer rules. Document additional disk costs and how to remove the workspace. Revisit multiple indexes per subject only when measured duplication or setup time warrants a migration.
