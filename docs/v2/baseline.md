# v1 performance baseline

The numbers v2 is compared against in Phase 10. Measured with v1's own `bench/` suite; raw results stay in the v1 checkout's `bench/results/` (gitignored).

| | |
|---|---|
| Date | 2026-12-09 |
| Machine | MacBook Pro (MacBookPro18,1), Apple M1 Pro, 16 GB, macOS 27.2.1 |
| v1 commit | `d4cc0fb` |
| Session | `20261209T172716Z` |
| Subject | apd: 200 files, 1,395 chunks, `~/.groundly/apd/materials` |
| Input digest | `3c11d58782adce682cc97bcc0924317801e058d6d12a70596763ad10ed51aaa5` |
| Input copy | `bench/reference/apd-materials/` in the main checkout (gitignored), because v2 takes over `~/.groundly` |
| Power sampling | off (`--no-power`; `powermetrics` needs an interactive sudo prompt) |

## Commands

Phase 10 indexes the same 200 files. Check the input first; the digest must match the one above:

```bash
cd bench/reference/apd-materials && find . -type f | LC_ALL=C sort | xargs -I{} shasum -a 256 {} | shasum -a 256
```

From the v1 checkout:

```bash
uv sync --extra dev --group bench
uv run python -m bench.index.run --stacks product --runs 5 --subject apd \
    --input ~/.groundly/apd/materials --keep-homes --no-power
uv run python -m bench.retrieval.run --home <home kept by run 5> --subject apd \
    --queries bench/retrieval/queries/apd.json --arm product --session <session> --no-power
uv run python -m bench.report.run --session <session>
```

Search latency and peak RSS are read from `bench/results/bench.duckdb` (`query.latency_ms` for the retrieval run; `max(sample_proc.rss_mb)` per index run), because the report's R11 compares torch and MLX arms and has no rows for a single arm.

## Results

| Metric | Source | Value |
|---|---|---|
| Index wall time, median of 5 (s) | R8 | 259.5 (range 228.3–267.0) |
| Extract / embed, medians (s) | R8 | 179.5 / 63.7 |
| Peak RSS during indexing, median of 5 (MB) | `sample_proc` | 3,649 (range 2,792–4,114) |
| `search` p50 / p95 (ms), 50 queries | `query` | 920 / 1,304 |
| Model load before the first search (s) | `run.load_s` | 1.66 |
| `hit_within1@8` | R9 | 0.98 |
| `hit_exact@8` / `mrr_within1@8` | retrieval run output | 0.94 / 0.835 |

All five index runs returned 0 with no failed or timed-out files.

## v2: search with files left out (Phase 5b1)

Measured on 25 December 2026 on the same machine, macOS 27.3, with `bench/acceptance/current_files.py`. Not comparable with the v1 rows above, which used another corpus layout, chunking and server.

`search` as it ships (`k=8`, reranked) on apd: 200 files and 2,186 passages, indexed twice as two courses on one server, one of them with 100 files (1,119 passages) left out as waiting. 50 queries, five counted rounds after one that isn't, the two courses alternating. The 1-minute load was 2.8 before the run, which includes the second indexing, and 9.9 after it.

| Course | Median (ms) |
|---|---|
| No file left out | 566.8 |
| 100 files left out | 572.3 |

The ratio is 1.010, within the bound of 1.10. Against `main` before the phase (`d89539b5`), on one home upgraded in place, the 50 queries returned the same passages in the same order, with the same scores.
