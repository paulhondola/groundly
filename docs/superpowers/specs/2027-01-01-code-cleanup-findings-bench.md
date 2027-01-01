# Findings for `cleanup-bench`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/248)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


## Code

**BN-1 delete** — the Phase 5a acceptance suite. Net −1,410 lines. Risk: low, it is finished and its results are in `docs/v2/baseline.md`.
- `bench/retrieval/run.py`: `_tree_bytes` 604-614, `DiskPeakMonitor` 617-644, `_traces_summary` 647-692, `_write_synthetic_pdf` 720-781, `_run_retrieval` 816-840, `_stress_and_recovery` 843-963, `_run_phase_5a_trial` 966-1232, `_default_control_path` 1235, `run_phase_5a` 1240-1338 (680 lines), and the flags in `main` 1502-1504, 1511-1527. **Keep `_read_indexed_files` 695-717:** `citations.py` uses it.
- `bench/retrieval/comparison.py`: everything except `complete_footprint_mb`, `footprint_conclusive` and `query_ranks` (559 lines). The comparison the thesis needs is `against` in `fusion.py`.
- `bench/retrieval/rebuild.py` 93-250: `_percentile`, `index_token_stats`, `_tree_bytes`, `measure_fixed_rebuild` (158 lines). Keep `rebuild()`.
- `bench/colab.py` 519-520.
- Replacement: none. Evidence: every caller is inside the suite or its tests; grep of the issues, specs, plans and the four open branches finds no future use. [recheck #113 #112: both keep using `run.py` and `rebuild.py`, not these parts]

**BN-4 delete** — `bench/acceptance/lifecycle.py` (260) and `bench/acceptance/current_files.py` (199). Net −459 lines. Risk: low.
- Evidence: no importer and no test; named only as records in the Phase 4 and 5b1 specs and in `docs/v2/baseline.md`. `current_files` compares with a server from before 5b1, which no longer exists.
- Behaviour stays covered by: `tests/rag/test_engine.py` (279, 295, 336, 483, 551) and `tests/rag/test_reranker.py:118` for idle unloading; `tests/integration/test_current_files.py` for files left out. The timings themselves lose their script; the numbers stay in the baseline.
- Update the link in `docs/v2/baseline.md:53` to name the commit.

**BN-5 shrink** — memory helpers only tests use, `bench/retrieval/run.py`: `_parse_ps_tree` 198, `parse_ps_tree_rss_mb` 203, `parse_ps_tree_footprint_mb` 211, `_sample_tree_memory_mb` 289 (no caller), and the `sample_fn` branch of `MemorySampler` 301-332. Net −45 lines. Risk: low. Measured values don't change. The peak test then patches the real sampling function.

**BN-6 shrink** — `rebuild()` in `bench/retrieval/rebuild.py` 25-90: `stop` is never passed, an embedder is always passed, and the checks on folder names guard fixed names. Net −20 lines. Risk: low. Evidence: two callers, `citations.py:91` and `tests/rag/test_extraction_cache.py:756`. [recheck #113 #112]

**BN-7 merge** — `run_bench` repeats `_start_and_prepare` (`run.py` 1369-1379, 1383-1392 against 784-797). Call it. Net −18 lines. Risk: low; keep where the clock starts, or #114's times stop being comparable. Evidence: compared both blocks.

**BN-8 shrink** — the gates' forgiveness of a late `OSError`: `bench/topic_gate.py` 101-107, `bench/question_gate.py` 373-379, and the comment at `run.py:469`. Net −13 lines. Risk: low. Evidence: the comment's reason is that a stopped server still writes, but `_stop_server` (`run.py` 800-813) now waits for Core to exit. Decisions don't change, and no test in `tests/bench` covers the forgiveness. [recheck #113]

**BN-9 merge** — `metrics` (`run.py` 98-120) works out the ranks `query_ranks` (`comparison.py` 63-99) already gives. Net −12 lines. Risk: low; prove it on a saved result, digit for digit. Evidence: read both functions.

**BN-10 shrink** — small ones in the gates: `_total` (`topic_gate.py:54`) is `len(_paths())`; `question_gate.py` `Course.outline` 137 equals `tool("outline")`, and the value `_accepted_tree` returns and `del pruned` (341) do nothing; `out["platform"]` repeats the hardware entry. Net −12 lines. Risk: none. Evidence: read every use in both files. [recheck #113]

**BN-11 merge** — the same resampling stands in `accuracy/score.py` 61-65 and `fusion.py` 75-78 (10,000 samples, seed 0). Net −5 lines. Risk: low. Worth doing because #114 adds a third, within a course. Keep the seed and the order of draws. Evidence: compared both loops.

**BN-12 shrink** — `bench/corpus/manifest.json`, 4,324 lines of data: 338 pages, of which the accuracy benchmark reads the 100 rendered ones. Keep those and the 40 with `"ref": true`, which item 39 of the [Extraction spec](2026-12-27-v2-extraction-design.md) still needs, and of each only the fields that the benchmark or that item uses. `path_hint` is not one of them, also inside `render_of`. A page's number is its place in the list, and the rendered pages are 239 to 338 today: keep those numbers, so that older results stay comparable.

## Tests

**BN-13 delete** — the tests of BN-1: `tests/bench/test_retrieval_metrics.py` 157-168 and 224-622 (413 lines), `test_preset_argument.py` 208-211, `test_colab.py` 514-518. Net −422 lines. Risk: none once BN-1 lands. Still covered: metrics, ranks and sampler by the rest of `test_retrieval_metrics.py`, comparisons by `test_fusion_comparison.py`.

**BN-14 merge** — six metrics tests with the same shape, `test_retrieval_metrics.py` 30-99: one parametrized test with the same cases. Net −30 lines. Risk: none. Evidence: read them; every case stays.

**BN-15 merge** — manifest, worker and run set up four times in `test_accuracy.py` (120-134, 151-162, 206-218, 252-261): one helper. Net −20 lines. Risk: none. Evidence: compared the four; the asserts don't change.

**BN-16 delete** — the two tests of BN-5's parsers, `test_retrieval_metrics.py` 114-125. Net −14 lines. Risk: low. `test_memory_sampler_keeps_peak_rss_and_footprint` **stays**, as it guards the peak #114 needs; `test_footprint_requires_every_live_process` keeps the sum. Evidence: no code outside the tests calls the parsers.

Small: `test_preset_argument.py` 134-135 patches a name the gates no longer have, hidden by `raising=False` (−2). [recheck #113]

## Broken rules

**BN-17 rule** — "Comments and docstrings state intent and invariants, never history." Phases and tasks are told in: `run.py:1`, 1502-1504; `comparison.py` 1, 39, 161, 262, 312; `rebuild.py:163` ("Task 11's"); `topic_gate.py:1`; `question_gate.py:1`; the acceptance scripts. Most go with BN-1 and BN-4; left are the first lines of `run.py`, `comparison.py` and both gates. Net 0.

**BN-18 rule** — "ruff line length 100": the comment at `tests/bench/test_accuracy.py:98` has 110 characters. Ruff doesn't report it, because the configuration selects no line-length rule. Net 0.

## Looks redundant, keep

- `bench/colab.py` and `bench/colab_job.sh`: the owner still has a GPU check to run on Colab (#193). Decided again after #114.
- `bench/acceptance/offline.py`: for the review before 2.0.
- `bench/acceptance/gate_decisions.py`: it proves that `cleanup-rag` changes no gate decision. `cleanup-cli`, the last card, deletes it with its tests (−67 code, −85 tests).
- The reading of a process's memory also stands in `apps/server/src/groundly_server/infra/memory.py`. Don't merge: that one rounds to whole MB and falls back to resident size off macOS, which would change measured results.
- `complete_footprint_mb` and `footprint_conclusive`: the sampler uses them, and they stop an incomplete peak from being reported.
- `_percentile` in `run.py`: `statistics.quantiles` could change the last digit of a frozen measure.
- `bench/prepared.py` accepting only folders under `bench/results/`: it protects the owner's own courses.
- `bench/__init__.py` files, and `bench/acceptance/` itself while `gate_decisions.py` is there.

## Needed by #114, missing today (no cut)

`fusion.py` names `apd` only, `validate_corpus` knows only its digest, and `prepared.COURSES` holds two courses. #114 has to add the course, files, queries and preset as arguments. BN-1, BN-7 and BN-9 first make that change smaller.

## Also fix

- `bench.retrieval.run` with `--home` silently ignores `--corpus`: refuse the pair.
