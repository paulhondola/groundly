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

## v2: two presets (`index-presets`)

Measured on 27 December 2026 on the same machine, macOS 27.3, on AC power, on commit `3c869e26`, with the offer of `fixed` withdrawn. They are the third measurement: the two before, on `c5ea2a63` and `b3b9f1a3`, were made before review fixes to the RAG service and indexing. In all three, each preset decides every part of both gates, and ranks the 50 queries, the same. Not comparable with the v1 rows above.

| Preset | Settings in the index's own `manifest.json` |
|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64 |
| `fixed` | chunker `fixed`, version 1, size 512, overlap 64 |

Models: `BAAI/bge-m3` at `5617a9f61b028005a4858fdac845db406aefb181`, `BAAI/bge-reranker-v2-m3` at `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`; files read by docling.

### Both gates

`bench.topic_gate` and `bench.question_gate` with `--preset`, one run each, all four within the existing limits.

| Count | `default`, apd | `default`, passc | `fixed`, apd | `fixed`, passc | Limit |
|---|---|---|---|---|---|
| Topics passed | 79 of 80 | 47 of 47 | 79 of 80 | 47 of 47 | 79; 47 |
| Real questions accepted | 68 of 70 | 10 of 10 | 68 of 70 | 10 of 10 | 78 of 80 together |
| New questions accepted | 20 of 20 | none | 20 of 20 | none | 19 |
| Wrong citations accepted | 8 of 350 | none | 8 of 350 | none | 18 |
| Longest search wait (s) | 3.1 (17 searches) | not timed | 3.9 (16 searches) | not timed | 5.0 |

The other course's topics, proposed for a course, were rejected as a tree on both presets: apd's in passc 77 of 80 topics rejected on `default` and 79 on `fixed`, passc's in apd 46 of 47 and 47 of 47. The topic gate's 80 apd topics took 29.1 s cold on `default` and 36.7 s on `fixed`.

`default` decides as it did before the card (`bf63f2c7`): 233 of 233 topic gate decisions, which include the hits of the 50 apd queries in order, and 688 of 688 question gate decisions are equal.

### 50 queries on apd

`bench.retrieval.run --preset`, `k=8`, reranked, each preset in a temporary home of its own, so both builds started with an empty extraction cache. One run each.

| Metric | `default` | `fixed` |
|---|---|---|
| `hit_exact@8` | 0.960 | 0.940 |
| `hit_within1@8` | 1.000 | 0.980 |
| `mrr_within1@8` | 0.840 | 0.852 |
| Build time, 200 files (s) | 233.7 | 225.0 |
| Size of `index.db` (bytes) | 19,763,200 | 14,721,024 |
| `search` p50 / p95 (ms) | 541 / 798 | 603 / 810 |
| Peak RSS (MB) | 4,434 | 4,134 |

`index.db` of passc: 6,209,536 bytes on `default` and 6,139,904 on `fixed`.

Peak RSS of the three runs was 4,074, 4,554 and 4,434 MB on `default` and 4,192, 4,143 and 4,134 MB on `fixed`: single runs vary too much to rank the presets by memory.

### What missing headings cost

One topic map of apd built with `fixed`, made by the real Claude from the page on 27 December 2026, on commit `dd7570d2`. The topic gate accepted it with the first run of the 2 allowed.

| Count | Value |
|---|---|
| Topics (top-level, subtopics) | 84 (14, 70) |
| Topics that cite a file with pages | 84 |
| Topics that cite a file without pages | 31, each of them also a file with pages |
| Topics that cite a note | at least 20 |
| Citations of PDF files, of notes, of `.c` files | 335, 38, 11 |

A note is a Markdown file. Files without pages are notes and source code. The files with pages are PDFs and images. All 384 citations were current. The 20 is deduced, not counted: the 11 citations of `.c` files can be all that at most 11 of the 31 topics cite without pages.

Distinct headings in the index, counted per file:

| Kind | `default` | `fixed` |
|---|---|---|
| Files with pages | 644 | 605 |
| Files without pages | 184 | 48 |

Every heading `fixed` holds is one `default` holds too.

The cost: on files without pages `fixed` keeps 48 of the 184 headings `default` has. The map was still accepted. Whether it is coarser than a map made on `default` was not measured: there was one run and no map on `default`.

### What adding `fixed` cost

Lines added and removed (`git show --numstat`).

| Commit | Source | Tests | Benchmarks |
|---|---|---|---|
| `6a8c246b`, registers `fixed` | +8 −1, `presets.py` | +15 −11 | none |
| `a48ec8df`, offers it | +0 −1, `presets.py` | +8 −9 | none |
| `22348579`, the chunker itself in 5a | +212 −64, `chunking.py` | +175 −1 | +81 −0 |

Of the 212 lines of 5a, the class `FixedChunker` is 113; the rest moved helpers it shares with the structural chunker out of that class. Between the registry and `6a8c246b`, `771d98b0` gave a window the heading of its first text: +9 −1 in `chunking.py`, +106 −2 in tests.

## v2: citations found by text (`citations-by-text`)

Measured on 27 December 2026 on the same machine, macOS 27.3, on AC power, on commit `ae4b5e70`, with `bench.retrieval.citations`: apd's 200 files indexed with `default` through Core in a temporary home, then `fixed` built beside it in RAG from the same extraction cache (200 hits, no miss). Every passage of one index was looked up in the other as a current citation of its own page. No vector plays a part, so `fixed` was built without the embedding model. One run.

| Index | Settings in the index's own `manifest.json` |
|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64 |
| `fixed` | chunker `fixed`, version 1, size 512, overlap 64 |

| Passages of | Looked up in | Passages | Found by text | With a handle | With an identical passage's handle | Share with a handle |
|---|---|---|---|---|---|---|
| `default` | `fixed` | 2,186 | 2,186 | 2,148 | 947 | 98.3% |
| `fixed` | `default` | 1,212 | 1,212 | 953 | 947 | 78.6% |

The limit is on the first row: every passage found, and at least 97% with a handle. A passage that is found without a handle stays current, and no one passage of the other index holds it. A later change to `citations.py`, `chunking.py`, `presets.py` or `index_store.py` of the RAG service makes these figures old.
