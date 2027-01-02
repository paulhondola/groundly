# v1 performance baseline

The numbers v2 is compared against in `release-2-0`. Measured with v1's own `bench/` suite; raw results stay in the v1 checkout's `bench/results/` (gitignored).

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

`release-2-0` indexes the same 200 files. Check the input first; the digest must match the one above:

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

Measured on 27 December 2026 on the same machine, macOS 27.3, on commit `534268b7`, with `bench.retrieval.citations`: apd's 200 files indexed with `default` through Core in a temporary home, then `fixed` built beside it in RAG from the same extraction cache (200 hits, no miss). Every passage of one index was looked up in the other as a current citation of its own page. No vector plays a part, so `fixed` was built without the embedding model. One run.

| Index | Settings in the index's own `manifest.json` |
|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64, engine `docling` |
| `fixed` | chunker `fixed`, version 1, size 512, overlap 64, engine `docling` |

| Passages of | Looked up in | Passages | Found by text | With a handle | With an identical passage's handle | Share with a handle |
|---|---|---|---|---|---|---|
| `default` | `fixed` | 2,186 | 2,186 | 2,148 | 947 | 98.3% |
| `fixed` | `default` | 1,212 | 1,212 | 953 | 947 | 78.6% |

The limit is on the first row: every passage found, and at least 97% with a handle. A passage that is found without a handle stays current, and no one passage of the other index holds it. A later change to `citations.py`, `chunking.py`, `presets.py` or `index_store.py` of the RAG service makes these figures old. Newer figures, with `semantic` beside them, are in [the section on `semantic-chunking`](#v2-a-chunker-that-follows-the-topic-semantic-chunking).

## v2: a second engine (`granite-engine`)

Measured on 27–28 December 2026 on the same machine (MacBook Pro, Apple M1 Pro, 16 GB, macOS 27.3, Python 3.14.6), on commit `13981919` (code commit `534268b7`). All timed runs (first readings, accuracy and reuse) ran strictly one at a time on AC power with no other Groundly or benchmark process running. Not comparable with the v1 rows above.

**Packages (`uv.lock`):** `docling` 2.115.0, `docling-core` 2.110.0, `mlx` 0.32.4, `mlx-vlm` 0.7.12, `pypdfium2` 5.14.0, `transformers` 5.24.1, `torch` 2.15.0, `sentence-transformers` 6.3.0, `huggingface-hub` 1.33.0, `onnxruntime` 1.32.0, `pillow` 12.3.0 (plus `mineru-vl-utils` 2.1.2 in the Task 1 scratch trial). No locked version changed.

**Presets and engines:**

| Preset | Settings in `manifest.json` | Engine version and settings |
|---|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64, engine `docling` | `2.115.0+groundly.2`; `max_image_pixels=100000000`, `max_pages=2000`, `ocr_lang=null` |
| `granite` | chunker `structural`, version 1, size 512, overlap 64, engine `granite` (`offered=false`) | `2.115.0+0.7.12+groundly.1`; `runtime=mlx`, `output_limit=8192`, `render_scale=2.0`, `max_image_pixels=100000000`, `max_pages=2000` |

**Model revisions:**
- `BAAI/bge-m3`: `5617a9f61b028005a4858fdac845db406aefb181`
- `BAAI/bge-reranker-v2-m3`: `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`
- `docling-project/docling-layout-heron`: `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`
- `docling-project/docling-models`: `fc0f2d45e2218ea24bce5045f58a389aed16dc23`
- `ibm-granite/granite-docling-258M-mlx`: `e9939db25d2f296c8678d0491c4609a8c596c50a`
- `ibm-granite/granite-docling-258M`: `cfc93c2fafd4b19bc7ea2f4206d4579d0ab9de6a` (Colab NVIDIA GPU check)
- `opendatalab/MinerU2.5-Pro-2605-1.2B`: `08aaea840498d49ce16247b6263196cf02814885` (Task 1 trial only)

### Pre-code trial of both models (Task 1)

Measured on commit `03f0a306` on AC power, offline, in a scratch environment pinned to `uv.lock` (adding nine packages across both models: `aiofiles`, `httpx-retries`, `llguidance`, `loguru`, `mineru-vl-utils`, `miniaudio`, `mlx-audio`, `mlx-vlm`, `sounddevice`). One generated picture-only PDF page in made-up Romanian with a heading, a paragraph and a 3×4 table, read twice in one process.

| Model | Load with imports (s) | Page 1st / 2nd (s) | Tokens | Overall tokens/s (1st / 2nd) | 8,192 tokens extrapolated (s) | Peak footprint (GB) |
|---|---|---|---|---|---|---|
| Granite (`e9939db25d2f296c8678d0491c4609a8c596c50a`) | 18.1 | 4.50 / 2.32 | 259 | 59.3 / 116.4 (decode 213 / 229) | ~37 (decode + 1.1 s TTFT) to ~138 (slowest overall) | 3.19 |
| MinerU (`08aaea840498d49ce16247b6263196cf02814885`) | 9.2 | 9.72 / 7.60 (4 calls) | 264 (re-encoded) | 27.2 / 34.7 (whole page) | ~301 / ~236 | 4.85 |

Both models returned the heading, paragraph and table: Granite's paragraph and table were right while the heading had one wrong capital and lost one diacritic (Docling page 1); MinerU was right except s-cedilla instead of s-comma in the heading (adapter assigns page 1), kept special tokens in its raw layout reply and returned an empty list for a blank white page.

### Reading accuracy on 100 rendered pages

`bench.accuracy.run --engine docling --engine granite` (`render_scale=2`, 10,000 bootstrap resamples, seed `0`). The 100 digital pages are 50 English (10 from apd, 5 from passc, 35 from other courses) and 50 Romanian (all from other courses).

| Engine | Language | Pages | F1 | Precision | Recall | Pair F1 | Romanian-letter words right | Failed pages | Pages at limit | Empty (`no text`) pages | Median s/page | Peak footprint (MB) | Mean F1 diff vs `docling` (95% CI) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `docling` | `en` | 50 | 0.9693 | 0.9737 | 0.9696 | 0.9334 | 1 / 1 | 0 | 0 | 0 | 0.978 | 5,679 | — |
| `docling` | `ro` | 50 | 0.9448 | 0.9728 | 0.9221 | 0.9031 | 2,373 / 2,561 (92.7%) | 0 | 0 | 0 | 1.521 | 4,608 | — |
| `granite` | `en` | 50 | 0.8906 | 0.9544 | 0.8763 | 0.8626 | 0 / 1 | 0 | 0 | 0 | 2.832 | 3,532 | −0.0787 [−0.1415, −0.0271] |
| `granite` | `ro` | 50 | 0.8487 | 0.8704 | 0.8342 | 0.8217 | 2,201 / 2,561 (85.9%) | 4 | 4 | 1 | 5.894 | 3,608 | −0.0961 [−0.1793, −0.0269] |

On Romanian, Granite had 4 failed pages (`output limit`, scored 0) and 1 empty (`no text`) page. Both intervals exclude 0. The help of `--index` takes Docling's accuracy from the run under [`engine-choice`](#v2-students-choose-the-engine-engine-choice), not from this table.

These 100 pages are rendered pictures, so this compares Docling's OCR with Granite rather than Docling's copying of digital text. The pages are clean digital renders; nothing here says anything about scans, photos or handwriting.

**Table observation on made-up pages.** On six made-up tables, Granite returned ruled tables as tables in 3 of 3 PDFs and 2 of 3 PNGs, and unruled tables in 0 of 3 PDFs and 0 of 3 PNGs at normal size. It lost words silently on some unruled tables: one empty table (all 16 words gone), one missing word with values placed in the wrong rows, and one missing column at another image size. This comes from the model, not the adapter; six tables only, so it is an observation rather than a rate.

### 50 queries on apd, first reading and reuse

`bench.retrieval.run --label granite-engine --preset <preset> --home <home>`, `k=8`, reranked, one run each from an empty home on AC power.

| Metric | `default` | `granite` |
|---|---|---|
| `hit_exact@8` | 0.960 | 0.920 |
| `hit_within1@8` | 1.000 | 0.960 |
| `mrr_within1@8` | 0.840 | 0.775 |
| `search` p50 / p95 (ms) | 551.5 / 802.5 | 550.4 / 810.3 |
| Model load before first search (s) | 1.13 | 1.11 |
| Size of `index.db` on apd (bytes) | 19,763,200 | 19,390,464 |
| First reading, apd (200 files): time (s) / peak footprint (MB) | 282.5 / 8,986 | 1,818.5 / 5,644 |
| First reading, passc (15 files): time (s) / peak footprint (MB) | 91.1 / 7,397 | 1,038.5 / 4,819 |
| Failed files, apd | 0 | 13 (`no text`: 12, `output limit`: 1) |
| Failed files, passc | 0 | 3 (`output limit`: 3) |

**Prepared-home reuse and gates.** Running `bench.retrieval.run --preset granite` a second time against the saved `granite` home read only the previously failed files (`apd`: 13 read, 187 reused; `passc`: 3 read, 12 reused), produced identical retrieval scores (`0.920` / `0.960` / `0.775`; `search` p50/p95 `567.1` / `819.7` ms) and left the saved home byte-identical (SHA-256 over all 218 relative file paths and bytes before and after: `f52ae2d6d9a1ea22c1ee4ba340b14a85b6c754c86852cd15cb7b377cd70d98d2`). On `default`, both gates from the prepared home (untimed) exited 0 with 233 of 233 topic gate decisions and 688 of 688 question gate decisions equal to Task 1's fresh runs (apd 79 of 80 topics and 78 of 80 questions accepted; passc 47 of 47 topics and 10 of 10 questions accepted). The gates on `granite` are under [`engine-choice`](#v2-students-choose-the-engine-engine-choice).

**NVIDIA GPU check (Colab Tesla T4, generated pages only).** Verified on commit `10f6ee7d` on Linux x86_64 (Tesla T4, 15,360 MiB VRAM, driver `580.82.07`, `torch` 2.15.0+cu132, `transformers` 5.24.1, no locked version changed). Groundly's model fetcher downloaded `granite` (`cfc93c2fafd4-torch`, 12 pinned files verified) in 9.1 s. `pytest tests/rag/test_granite.py` passed 53 of 54 tests (1 skipped, Apple Silicon MLX only), including `test_granite_reads_a_generated_file` (36.2 s, offline through a recording proxy with zero network connections). In an offline probe on two generated pages, cold load took 4.3 s (491 MiB allocated), reading took 5.1 s (heading and paragraph, 934 tokens) and 3.5 s (ruled table, 918 tokens), peak PyTorch CUDA allocation was 2,286 MiB and peak `nvidia-smi` memory was 2,581 MiB (2.5 GiB).

## v2: a third engine (`mineru-engine`)

Measured on 1 January 2027 on the same machine as Granite (MacBook Pro, Apple M1 Pro, 16 GB, macOS 27.3, Python 3.14.6), on commit `2f36b7e6`, on AC power. Docling was measured again in the same session. Granite's figures above come from an earlier session, so its times are not compared with these. Not comparable with the v1 rows. An earlier version was measured before the review's fixes; since then MinerU's English F1 moved from 0.9276 to 0.9277 (one page of 100 changed), its Romanian F1 and hit rates didn't move, and its `mrr_within1@8` went from 0.847 to 0.837.

**Packages (`uv.lock`, `--extra research`):** `docling` 2.115.0, `docling-core` 2.110.0, `mlx` 0.32.4, `mlx-vlm` 0.7.12, `mineru-vl-utils` 2.1.2, `pypdfium2` 5.14.0, `transformers` 5.24.1, `torch` 2.15.0, `sentence-transformers` 6.3.0, `huggingface-hub` 1.33.0, `onnxruntime` 1.32.0, `pillow` 12.3.0, `opencv-python-headless` 5.1.0.95 (the lockfile now has 5.0.0.93).

**A later adapter version.** The figures below are those of `+groundly.2`. `+groundly.3` also refuses a table whose cells contradict each other, and one too large to expand. The old version and a stricter form of the new one (`a1c9c2b3`, since reverted, which only refused more and stored nothing differently) were run on the same fresh replies of the model for 144 measured pages: the 41 pages of apd and passc whose saved extraction holds a table (54 tables, 11 with merge marks), the 3 failed images (no table) and the 100 accuracy pages (24 tables, 15 with merge marks). No stored text or cell differed and no page newly failed, so the same holds for `+groundly.3`. The course pages were chosen by the tables their saved extraction holds, so a table with no text in any cell wouldn't have been found.

**Presets and engines:**

| Preset | Settings in `manifest.json` | Engine version and settings |
|---|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64, engine `docling` | `2.115.0+groundly.2`; `max_image_pixels=100000000`, `max_pages=2000`, `ocr_lang=null` |
| `mineru` | chunker `structural`, version 1, size 512, overlap 64, engine `mineru` (`offered=false`) | `2.115.0+2.1.2+0.7.12+groundly.2`; `runtime=mlx`, `output_limit=8192`, `render_scale=2.0`, `max_image_pixels=100000000`, `max_pages=2000` |

**Model revisions:** `opendatalab/MinerU2.5-Pro-2605-1.2B` `08aaea840498d49ce16247b6263196cf02814885`; `bge-m3`, the reranker and Docling's two models as in the section above.

### Reading accuracy on 100 rendered pages

`bench.accuracy.run --engine docling --engine mineru` (`render_scale=2`, 10,000 bootstrap resamples, seed `0`), the same 100 pages as above (50 English, 50 Romanian).

| Engine | Language | Pages | F1 | Precision | Recall | Pair F1 | Romanian-letter words right | Failed pages | Pages at limit | Empty (`no text`) pages | Median s/page | Peak footprint (MB) | Mean F1 diff vs `docling` (95% CI) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `docling` | `en` | 50 | 0.9693 | 0.9737 | 0.9696 | 0.9334 | 1 / 1 | 0 | 0 | 0 | 1.822 | 4,924 | — |
| `docling` | `ro` | 50 | 0.9448 | 0.9728 | 0.9221 | 0.9031 | 2,373 / 2,561 (92.7%) | 0 | 0 | 0 | 1.791 | 5,425 | — |
| `mineru` | `en` | 50 | 0.9277 | 0.9649 | 0.9174 | 0.9018 | 0 / 1 | 0 | 0 | 0 | 9.916 | 7,506 | −0.0416 [−0.0855, −0.0093] |
| `mineru` | `ro` | 50 | 0.9569 | 0.9622 | 0.9582 | 0.9346 | 2,444 / 2,561 (95.4%) | 0 | 0 | 0 | 15.298 | 8,027 | +0.0121 [−0.0117, +0.0367] |

On English the interval excludes 0: MinerU scored below Docling. On Romanian the two are not distinguishable on 50 pages. Other sessions' work was seen in 5 of this run's 53 half-minute samples.

These 100 pages are clean rendered pictures, so this compares Docling's OCR with MinerU rather than Docling's copying of digital text. Nothing here says anything about scans, photos or handwriting.

**Where MinerU loses on English.** 14 of the 50 pages lie more than 0.02 below Docling and hold 2.517 of the 2.539 F1 points MinerU loses on single pages (2.080 after what it gains elsewhere). Of those 2.517, measured on this version by placing the PDF's words in the model's layout boxes, and split on a page with several causes in proportion to its missing and extra words:

- 62%: pictures and charts aren't read;
- 23%: the names of LaTeX commands in formulas count as words the page doesn't hold;
- 11%: headers, footers and page numbers are left out;
- 4%: blocks the model misreads or doesn't list, and other extra words.

All shares come from the same 100 pages, and nothing was changed because of them.

### 50 queries on apd, first reading and reuse

`bench.retrieval.run --label mineru-engine-g2 --preset <preset> --home <home>`, `k=8`, reranked, from an empty home.

| Metric | `default` | `mineru` |
|---|---|---|
| `hit_exact@8` | 0.960 | 0.940 |
| `hit_within1@8` | 1.000 | 0.980 |
| `mrr_within1@8` | 0.840 | 0.837 |
| `search` p50 / p95 (ms) | 541.0 / 805.1 | 504.3 / 781.0 |
| Model load before first search (s) | 0.64 | 0.76 |
| Size of `index.db` on apd (bytes) | 19,763,200 | 19,685,376 |
| First reading, apd (200 files): time (s) / peak footprint (MB) | 280.4 / 8,472 | 6,143.4 / 10,036 |
| First reading, passc (15 files): time (s) / peak footprint (MB) | 114.8 / 7,337 | 3,207.0 / 9,769 |
| Failed files, apd | 0 | 3 (`no text`: 3, all PNG; `timeout`: 0, `output limit`: 0) |
| Failed files, passc | 0 | 0 |

The search latencies and model load come from a second run of each preset on its saved home, with no other work seen, and with the same retrieval scores; `mineru`'s second run read only the 3 failed files again.

The first readings are loaded times: other sessions' test suites were seen in 11 of the 15 half-minute samples of the `default` run and in 29 of the 313 of the `mineru` run. A first attempt at the `mineru` reading was discarded: a model file disappeared from the benchmark's temporary home, most likely through macOS's nightly cleanup. The run reported here, and the accuracy run, kept that home outside the system's temporary folder.

The gates on `mineru` are under [`engine-choice`](#v2-students-choose-the-engine-engine-choice). The help of `--index` takes MinerU's accuracy from the run there, not from the table above.

## v2: a chunker that follows the topic (`semantic-chunking`)

Measured on 1 January 2027 on the same machine (MacBook Pro, Apple M1 Pro, 16 GB, macOS 27.3, Python 3.14.6), on AC power, on commit `f7225a52`, one benchmark at a time. Other worktrees ran their tests on the Mac throughout, so **every time below was measured under load**: the median of the 1-minute load average, sampled every 30 s, is given beside the benchmarks' times. None was sampled for the very large file. Scores, counts and passages don't depend on the load.

| Preset | Settings in the index's own `manifest.json` |
|---|---|
| `default` | chunker `structural`, version 1, size 512, overlap 64, engine `docling` |
| `fixed` | chunker `fixed`, version 1, size 512, overlap 64, engine `docling` |
| `semantic` | chunker `semantic`, version 1, size 512, overlap 0, minimum 64, cutoff_percent 43, engine `docling` |

Models: `BAAI/bge-m3` at `5617a9f61b028005a4858fdac845db406aefb181`, `BAAI/bge-reranker-v2-m3` at `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `docling-project/docling-layout-heron` at `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`, `docling-project/docling-models` at `fc0f2d45e2218ea24bce5045f58a389aed16dc23`.

**From the spec's trial, not measured again.** The cutoff is about the 20th percentile of the similarity of neighbouring sentences on apd (0.432) and passc (0.428). Three variants were tried on the same 50 queries used below, so they are no clean test of the one chosen. `semantic` doesn't overlap passages and the other two chunkers do, so a difference in a long text can come from that.

### Both gates on `semantic`

| Count | apd | passc | Limit | Passed |
|---|---|---|---|---|
| Topics passed | 78 of 80 | 47 of 47 | 79; 47 | **no** (apd) |
| Real questions accepted | 50 of 70 | 10 of 10 | 78 of 80 together | **no** (60) |
| New questions accepted | 20 of 20 | none | 19 | yes |
| Wrong citations accepted | 8 of 350 | none | 18 | yes |
| Longest search wait (s) | 4.5 (17 searches) | not timed | 5.0 | yes |
| Timed call of 50 questions (s) | 1.1 | not timed | under 10 | yes |

The median load was 9.3 during the topic gate and 7.0 during the question gate. The gate counts of `default` and `fixed` [above](#both-gates) were measured with `opencv-python-headless` 5.1.0.95, and no gate was run on either with 5.0.0.93 (see [below](#50-queries-on-apd-1)). So these counts don't show whether the chunker or that change is behind a missed limit. `default` has since passed both gates with 5.0.0.93, see [`engine-choice`](#v2-students-choose-the-engine-engine-choice).

Both limits that were missed come from topics. The topic gate rejected two of apd's topics as below the relevance cutoff. The question gate's map lost them and what was under them (74 of 80 topics kept, and that map was accepted), so 20 real questions had no topic and were not submitted. No real question that was submitted was rejected. passc's map lost nothing. The other course's topics, proposed for a course, were rejected as a tree: apd's in passc 79 of 80, passc's in apd 47 of 47. Nothing was changed or tuned to pass, and `semantic` isn't offered.

### 50 queries on apd

`bench.retrieval.run --preset`, `k=8`, reranked, each preset in a temporary home of its own with an empty extraction cache. One run each.

| Metric | `default` | `fixed` | `semantic` |
|---|---|---|---|
| `hit_exact@8` | 0.960 | 0.940 | 0.940 |
| `hit_within1@8` | 1.000 | 0.980 | 0.980 |
| `mrr_within1@8` | 0.830 | 0.842 | 0.852 |
| Passages | 2,186 | 1,212 | 1,275 |
| Build time, 200 files (s) | 260.6 | 271.3 | 387.6 |
| Peak RSS / peak footprint (MB) | 3,467 / 8,218 | 3,083 / 8,255 | 2,613 / 8,563 |
| Size of `index.db` (bytes) | 19,734,528 | 14,733,312 | 14,639,104 |
| `search` p50 / p95 (ms) | 564 / 803 | 613 / 815 | 582 / 805 |
| Load during the run (median) | 7.4 | 10.8 | 16.7 |

The load differed too much between the runs to rank the presets by build time. The MRR differences are small; the trial found a larger one not distinguishable. `index.db` of passc on `semantic`: 6,184,960 bytes.

**Why `default` and `fixed` differ from the older sections.** `default` read 0.840 and `fixed` 0.852 in earlier sessions. The lockfile has since gone back from `opencv-python-headless` 5.1.0.95 to 5.0.0.93 (`30a3803b`, for macOS 14), which changes a little of the text Docling reads from pictures. It isn't this card: on the base commit `d482f94b`, without the card, `default` gave the same hits and scores as above, and with 5.1.0.95 installed there it gave 0.840, 19,763,200 bytes and the same hits as the run of the same day at `2f36b7e6`. `fixed` moved the same way there: 0.842 with 5.0.0.93, with the hits above, and 0.852 with 5.1.0.95, with the hits of the 27 December run. The figures above are with the pinned 5.0.0.93.

### The extra embedding

From `bench.retrieval.citations`, with the model loaded before the clock starts. Load median 9.4.

| Work | Counted | Calls | Seconds |
|---|---|---|---|
| Splitting | 6,517 units | 716 | 34.2 |
| Embedding the passages | 1,275 passages | 216 | 49.3 |

The units are those that were embedded: a page with one unit calls no embedder and isn't counted.

### Citations

`bench.retrieval.citations`: apd's 200 files indexed with `default` through Core, then `fixed` and `semantic` built beside it from the same extraction cache (no miss for `semantic`).

| Passages of | Looked up in | Passages | Found by text | With a handle | With an identical passage's handle | Share with a handle |
|---|---|---|---|---|---|---|
| `default` | `fixed` | 2,186 | 2,186 | 2,148 | 947 | 98.3% |
| `fixed` | `default` | 1,212 | 1,212 | 953 | 947 | 78.6% |
| `default` | `semantic` | 2,186 | 2,186 | 1,923 | 744 | 88.0% |
| `semantic` | `default` | 1,275 | 1,275 | 832 | 744 | 65.3% |

Every text was found. The limit, on the first row, is met.

### A very large file

One made-up Markdown file of 1,100,217 characters, on a running Groundly, at `68fc74a3`, while other worktrees ran tests.

| Preset | Seconds | Peak footprint of RAG (MiB) | Passages |
|---|---|---|---|
| `default` | 53 | 1,944 | 660 |
| `semantic` | 109 | 2,231 | 504 |

A cancelled job ends after its current file, so on `semantic` a cancel during such a file can wait about 55 s longer.

### What adding `semantic` cost

Lines added and removed (`git show --numstat`), without the plan.

| Commit | Source | Tests | Benchmarks |
|---|---|---|---|
| `b0c1020a`, pins the other chunkers | none | +104 −1 | none |
| `58f2d0d0`, shares the windows of `fixed` | +122 −92, `chunking.py` | +35 −0 | none |
| `2faf8ebd`, the chunker | +165 −1, `chunking.py` | +476 −2 | none |
| `d916a47c`, registers `semantic` | +17 −1, `presets.py` | +32 −8 | none |
| `85c7f2eb`, through Core | none | +148 −0 | none |
| `68fc74a3`, the benchmark | none | +41 −0 | +89 −31 |

**The claim held.** Of `apps`, `packages` and `services`, only `chunking.py` and `presets.py` of RAG differ from `main`. The registration is `d916a47c`.

## v2: students choose the engine (`engine-choice`)

Measured on 1–2 January 2027 on the same machine (MacBook Pro, Apple M1 Pro, 16 GB, macOS 27.3, Python 3.14.6), from `uv.lock` with `--extra research` (`opencv-python-headless` 5.0.0.93, MinerU adapter `+groundly.3`).

| What | Code measured |
|---|---|
| First readings of `default`, `granite` and `mineru`; gates on `granite` | `33e939c2` (recorded in `5c6bddf8`, which changes only the plan) |
| Gates on `mineru` and `default`; accuracy | `95ccc76d` |
| Passages of `default` in each engine's index | `db84f861` |

### Both gates on each engine

| Count | `default` apd / passc | `mineru` apd / passc | `granite` apd / passc | Limit |
|---|---|---|---|---|
| Topics passed | 79 of 80 / 47 of 47 | 80 of 80 / **46 of 47** | 79 of 80 / **41 of 47** | 79; 47 |
| Real questions accepted, of 80 | 68 + 10 = 78 | 66 + 10 = **76** | 66 + 10 = **76** | 78 |
| New questions accepted (apd) | 20 of 20 | 20 of 20 | 20 of 20 | 19 |
| Wrong citations accepted (apd) | 8 of 350 | 8 of 350 | 8 of 350 | 18 |
| Longest search wait (s) | 3.5 | 3.2 | 3.2 | 5.0 |
| Timed call of 50 questions (s) | 1.3 | 1.2 | 1.2 | under 10 |

`default` passes both gates, with apd's topics, passc's topics and the real questions each exactly at the minimum. A control run on the code of the first readings gave the same three counts, so what the engines miss beyond them comes from the engines.

**MinerU** missed one topic of passc and, beyond `default`, two real questions. The topic's passage stands under its page's true heading, while `default` had carried over the heading of the slide before, and passes because of it. For the two questions, one page that `default` holds as one passage became five. One of the two is refused partly because of which passage the benchmark cites; counted otherwise, it would have 77 of 80, still below the limit. MinerU is offered as experimental by Paul's decision of 2 January 2027, although it misses these two limits. No limit changed.

**Granite** missed six topics of passc, because three PDFs each failed on one page and a failed file has no passages, and two more real questions than `default`. It also loses text on a page without reporting the file as failed. It isn't offered.

### First readings

| Preset | apd, 200 files: time (s) / peak footprint (MB) | passc, 15 files: time (s) / peak footprint (MB) | Failed files, apd / passc |
|---|---|---|---|
| `default` | 353.2 / 8,758 | 102.4 / 6,993 | 0 / 0 |
| `default`, again | 232.5 / 8,905 | 93.4 / 7,278 | 0 / 0 |
| `granite` | 2,043.6 / 5,773 | 1,013.8 / 4,819 | 13 / 3 |
| `mineru` | 6,517.8 / 9,930 | 3,278.2 / 9,719 | 3 / 3 (see below) |

Another worktree's tests ran during the first reading of `default` and the start of `granite`'s, so those times can be long. The help of `--index` compares MinerU with the second reading of `default`. Most likely macOS's cleanup of temporary files removed model files during `mineru`'s reading, which kept three files of passc from being embedded. Their extraction was already cached, and later runs from the saved home index all 15.

### Reading accuracy

`bench.accuracy.run --engine docling --engine mineru`, the same 100 rendered pages and settings as [above](#v2-a-third-engine-mineru-engine). The help of `--index` uses this run. It used `opencv-python-headless` 5.0.0.93 and MinerU's adapter `+groundly.3`; the run of 1 January used 5.1.0.95 and `+groundly.2`, which is why Docling was measured again.

| Engine | Language | Pages | F1 | Precision | Recall | Pair F1 | Romanian-letter words right | Failed pages | Pages at limit | Empty (`no text`) pages | Median s/page | Peak footprint (MB) | Mean F1 diff vs `docling` (95% CI) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `docling` | `en` | 50 | 0.9707 | 0.9751 | 0.9709 | 0.9352 | 1 / 1 | 0 | 0 | 0 | 1.684 | 5,716 | — |
| `docling` | `ro` | 50 | 0.9446 | 0.9719 | 0.9225 | 0.9029 | 2,374 / 2,561 (92.7%) | 0 | 0 | 0 | 2.149 | 5,414 | — |
| `mineru` | `en` | 50 | 0.9277 | 0.9649 | 0.9174 | 0.9018 | 0 / 1 | 0 | 0 | 0 | 10.683 | 7,787 | −0.0429 [−0.0867, −0.0106] |
| `mineru` | `ro` | 50 | 0.9569 | 0.9622 | 0.9582 | 0.9346 | 2,444 / 2,561 (95.4%) | 0 | 0 | 0 | 16.266 | 8,031 | +0.0123 [−0.0119, +0.0374] |

As before, these are clean rendered pages: nothing here says anything about scans, photos or handwriting.

### Passages of `default` in each engine's index

`bench.retrieval.engines_citations`: the passages `default` holds from PDFs and images, looked up by text in each engine's index. "In missing files" counts those whose file that index doesn't hold. There is no limit.

| Engine | Course | Passages of `default` | Found by text | With a handle | With an identical passage's handle | In missing files |
|---|---|---|---|---|---|---|
| `granite` | apd | 1,052 | 146 | 144 | 93 | 17 |
| `granite` | passc | 553 | 55 | 55 | 42 | 171 |
| `mineru` | apd | 1,052 | 118 | 110 | 60 | 5 |
| `mineru` | passc | 553 | 70 | 66 | 42 | 0 |

So a `mineru` index holds the exact text of about one passage in nine of `default`'s. An export from it would therefore mark most citations saved under `default`.
