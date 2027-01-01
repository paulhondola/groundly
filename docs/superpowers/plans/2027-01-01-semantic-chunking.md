# `semantic-chunking`: a third chunker that cuts where the topic changes: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. Do one task at a time, test first. Read **Global Constraints** before any task.

**Goal:** Benchmarks can build an index with the preset `semantic`, which cuts a page where neighbouring sentences are least alike, and the baseline says what it finds, costs and took to add.

**Architecture:** `SemanticChunker` in RAG's `chunking.py` splits a page into units, embeds them with the service's shared embedder, cuts, joins short pieces and cuts long ones into windows. The window code is `FixedChunker`'s, moved into a helper both use. `presets.py` registers the chunker, not offered. No other product file changes.

**Tech Stack:** Python ≥3.11, numpy, pytest. No new dependency and no new model.

**Spec:** [Split passages where the topic changes](../specs/2027-01-01-semantic-chunking-design.md)

**Card:** semantic-chunking, #113

**Rule files changed:** none

**Shared code:** with `feat/engine-choice` (only a plan so far): `services/rag/src/groundly_rag/presets.py` (it changes the entries `granite` and `mineru`, this plan adds one after them), `tests/rag/test_presets.py` (the pinned lists), `bench/retrieval/citations.py` and `tests/bench/test_citation_survival.py` (it gives `survival` a third argument; this plan doesn't touch `survival`), `docs/v2/baseline.md` and the row "Offering engines to students" of `docs/v2/architecture-map.md`. With `fix/cancel-frozen-rag`: one other line of `architecture-map.md`. `feat/backup-restore`, `feat/usage-limit`, `feat/material-reader` and the open pull requests 203, 225 and 235 share no function with this plan.

**Lands after:** none

**Approved runs:** none. No task starts a real agent or a paid service. The benchmarks use the local models on this Mac, for about 40 minutes.

**Removed guards and accepted limits:** no guard is removed.

- Limit: passages of `semantic` don't overlap, Task 2. Today: `default` and `fixed` overlap long text by 64 tokens. After this change: they still do, and `semantic` repeats nothing. Spec: accepts it.
- Limit: a build of `semantic` embeds every sentence as well as every passage, Task 2. Today: a build embeds passages only. After this change: the same for the other presets, and for `semantic` about 23 s more on `apd` (6,161 sentences in 657 calls, the spec's trial). Spec: orders it, in The chunker, step 2.
- Limit: a cancel during a very large file waits longer on `semantic`, Task 2. Today: a cancelled index job ends after its current file. After this change: the same, but that file also has its sentences embedded first. Not measured yet, Task 6 measures one file of more than 1,000,000 characters. Spec: doesn't say.
- Limit: a gate benchmark that `semantic` fails doesn't stop the merge, Task 7. Today: a preset that fails a gate isn't offered to students. After this change: the same, and `semantic` isn't offered even if it passes. Spec: orders it, in Decisions.
- Limit: a plain-text or source-code file of more than 1,000,000 characters is cut at the edges of its parts, Task 2. Today: extraction hands such a file to every chunker as several pages without a number, and `default` and `fixed` cut at each edge too. After this change: the same for them, and `semantic` also always cuts there, so a piece of fewer than 64 tokens beside an edge can't join across it, although the spec calls a file without page numbers one page. Spec: doesn't say.
- Limit: `bench.retrieval.citations` loads the embedding model a second time, Task 5. Today: it builds `default` through Core, where RAG loads the model, and only `fixed` is built without it. After this change: the benchmark also loads the model in its own process, to split and embed `semantic`, and takes longer. No product code is involved. Spec: doesn't say.

## Global Constraints

- Work from the repository root on `feat/semantic-chunking`. `R/` is `services/rag/src/groundly_rag/`. "Must N" is the spec's acceptance item N.
- Run Python only through `uv run --locked`. This worktree may have no `.venv`: run `uv sync --locked --all-packages` first.
- **Product code changes only in `R/chunking.py` and `R/presets.py`.** If anything else in `apps/`, `packages/` or `services/` has to change, stop and tell the coordinator: the spec's claim has then failed, and the baseline must say why.
- The settings are `size` 512, `overlap` 0, `minimum` 64, `cutoff_percent` 43. No result changes them, and no gate limit changes.
- Passages and recorded settings of `default`, `fixed`, `granite` and `mineru` stay exactly as they are.
- `semantic` is never offered (`offered=False`).
- Commits stay separate, because the baseline counts their lines: Tasks 1, 2, 3, 4 and 5 each end in a commit of their own.
- Comments and docstrings state intent and invariants, never history. Line length 100.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Course text, file names, paths, queries and topic titles never go into a commit, a log, a note or a document. Never commit `bench/results/` or `bench/reference/`.
- Each code task ends green on the tests it names and on:
  ```sh
  uv run --locked --all-packages ruff check src apps packages services tests bench
  uv run --locked ruff format --check .
  uv run --locked --all-packages pyrefly check
  uv run --locked --all-packages lint-imports --no-cache
  ```
  Never run the full suite; CI does.
- No Co-Authored-By line. Never amend, and never use a bare `git stash`.

## Files

| File | Change |
| --- | --- |
| `R/chunking.py` | The window helper, then `SemanticChunker` |
| `R/presets.py` | The preset `semantic` |
| `tests/rag/test_chunking.py` | The digest that pins the other chunkers |
| `tests/rag/test_semantic_chunking.py` (new) | The chunker by itself, and a failing embedder in RAG |
| `tests/rag/test_citations.py` | Pages rebuilt, citations found in the other index |
| `tests/rag/test_presets.py` | The pinned presets |
| `tests/integration/test_semantic_index.py` (new) | Refused, built and searched through Core |
| `bench/retrieval/citations.py`, `tests/bench/test_citation_survival.py` | `semantic` beside the other two, and the time of its extra embedding |
| `docs/v2/baseline.md`, `docs/v2/architecture-map.md` | Results, and what is built |

---

### Task 1: Pin the other chunkers, then share `fixed`'s windows

**Files:** modify `services/rag/src/groundly_rag/chunking.py`. Test in `tests/rag/test_chunking.py`.

**Produces**, in `chunking.py`, for Task 2:

```python
@dataclass(frozen=True, slots=True)
class _Joined:
    """A page as one text, a line break between two blocks, with one tokenization of it."""
    page: int | None
    text: str
    blocks: tuple[tuple[Block, int, int], ...]  # a block, its start and end in `text`
    offsets: tuple[tuple[int, int], ...]

def _joined(tokenizer: Tokenizer, page: Page) -> _Joined | None: ...  # None: no block has text

def _windows(
    tokenizer: Tokenizer, joined: _Joined, start: int, end: int, *,
    size: int, overlap: int,
    heading: Callable[[int, int], tuple[str, ...]],  # of a window, by its start and end
) -> Iterator[Passage]: ...
```

- [x] **Step 1: Write `test_the_passages_of_default_and_fixed_are_pinned`.** Generate 120 pages by index arithmetic, not with `random`, whose sequences aren't promised between Python versions. Together they hold every block kind (`title`, `heading`, `paragraph`, `list_item`, `text`, `table` with `header_row`, `row` and `cell` boundaries, `code` with `line` boundaries, `equation`), nested heading paths, pages that end in headings, pages without a page number, one-word blocks and blocks of more than 600 words. Split them with `OfflineTokenizer` by `StructuralChunker` and `FixedChunker` at (size, overlap) (512, 64), (30, 5), (12, 2) and (12, 0). Serialize each passage with `json.dumps` of `[text, ranking_text, page, heading_path, [[order, start, end], …], token_count]`, and compare one SHA-256 per chunker class with a constant in the test.
- [x] **Step 2:** Run it on the unchanged code, put the two digests it prints into the test, and run it again: it passes. From here on the constants don't change. Commit `test(rag): pin the passages of the structural and fixed chunkers`.
- [x] **Step 3: Move the window loop** of `FixedChunker.chunks` into `_windows`, and the joining of blocks into `_joined`. `FixedChunker.chunks` then calls `_windows` once, over the whole text, with its own overlap and heading rule. Decisions:
  - `_windows` never reads or cuts outside `[start, end)`. The first block and the first token of a window are found with `bisect`, not by walking from the page's start. The source spans are collected from that first block on and stop at the first block that starts at or after the window's end. `FixedChunker` today slices and scans all blocks for every window, which is quadratic once a page has many pieces.
  - `fixed` keeps its heading rule: the first block that ends after the window's start and isn't a heading, **also beyond the window's end**, else the page's last block. Its `heading` ignores the second argument.
  - The heading depends on where the window ends, and the end depends on the room the heading takes. So fit, look again, and refit under the same end if the heading changed:
    ```python
    limit = …  # the end, or where the token `size` places after the first one starts
    path = heading(cursor, limit)
    while True:
        prefix = _build_context_prefix(tokenizer, path, max_context_tokens)
        end_pos, ranking, count = _fit_token_slice(tokenizer, size, text, cursor, limit, prefix)
        found = heading(cursor, end_pos)
        if found == path:
            break
        path, limit = found, end_pos  # the window only shrinks, so this ends
    ```
    With `fixed`'s rule the loop always ends at its first pass.
  - `max_context_tokens` stays `floor(0.20 * size)`.
- [x] **Step 4:** Run `uv run --locked pytest tests/rag/test_chunking.py tests/rag/test_citations.py tests/bench/test_citation_survival.py -q`. All pass and the digests are unchanged. Run the checks and commit `refactor(rag): share the windows of the fixed chunker`.

---

### Task 2: `SemanticChunker`

**Files:** modify `services/rag/src/groundly_rag/chunking.py`. Create `tests/rag/test_semantic_chunking.py`. Modify `tests/rag/test_citations.py`.

**Consumes:** `_joined` and `_windows` of Task 1, `_contiguous_units`, `Embedder` from `groundly_rag.embedder`, `validate_dense_row` and `ModelOutputError` from `groundly_rag.embedding.embeddings` (neither loads a model library when imported).

**Produces:** exported in `__all__`:

```python
class SemanticChunker:
    def __init__(self, tokenizer: Tokenizer, embedder: Embedder, *,
                 size: int = CHUNK_MAX_TOKENS, minimum: int = 64, cutoff_percent: int = 43) -> None
    def chunks(self, page: Page) -> Iterator[Passage]
```

The constructor only stores its arguments, as `_size`, `_minimum` and `_cutoff_percent`. There is no `overlap` argument: windows are always cut with overlap 0.

**What `chunks` does,** on the joined text of a page:

1. **Units,** as `(start, end)` in the joined text. A block of `_PROSE_KINDS` gives one for each span of `_contiguous_units` over its `sentence` boundaries. A block that has none gets them from the chunker first, by extraction's own rule: extraction gives a plain-text or source-code file as one `text` block without boundaries. A text in which the rule finds no break is one unit. Every other kind gives one for the whole block. A heading (`_HEADING_KINDS`) doesn't end a unit: the next unit starts where the first waiting heading starts. Headings left at the end of the page form one unit. The line break between two units belongs to neither.
   The rule is repeated in `chunking.py`, as `_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")` and `_sentence_boundaries(text) -> tuple[SplitBoundary, ...]`, which returns what `_sentence_split_boundaries` in `R/extraction/extract_worker.py` returns. Importing that private function would tie the chunkers to the module of the extraction child, and moving it would change extraction, which breaks the claim. A test holds the two together. `StructuralChunker` and `FixedChunker` don't use it.
2. **Similarity,** only when there are at least two units. Encode `text[start:end]` of the units in order, at most `EMBED_UNITS = 32` in a call. Raise `ModelOutputError(f"embedder returned {rows} rows for {n} units")` when the counts differ, and pass every dense row through `validate_dense_row(row, expected_dim=EMBEDDING_DIM, as_numpy=True)`. Keep `float(np.dot(previous, row))` for each neighbouring pair, and of each batch only the last row for the next.
3. **Cuts** where the similarity is below `cutoff_percent / 100`. An equal one doesn't cut.
4. **Joining,** with the function below. A piece's tokens are those whose **end** lies in `(start, end]` of the piece, counted with `bisect` in the page's one tokenization, because a token can begin at the space before its word.
5. **Size.** `_windows` over each piece, from its first unit's start to its last unit's end, with overlap 0. A piece that fits comes out as one passage.
6. **Heading** of a window: the path of the first block that isn't a heading and has a visible character inside the window. If there is none, the path of the last block the window touches, which is then the last heading's own. Only blocks inside the window are looked at.

No failure is caught: an exception of the embedder leaves `chunks`, and the pipeline already turns it into that file's cause.

```python
def _join_short(tokens: list[int], cuts: list[float], minimum: int) -> list[int]:
    """The pieces that begin a joined piece. `cuts[i]` is the similarity at the cut before piece
    i; `cuts[0]` isn't read. The smallest piece joins first, the first one of equals."""
    count = len(tokens)
    tokens = list(tokens)
    before, after = list(range(-1, count - 1)), list(range(1, count + 1))
    gone = [False] * count
    short = [(size, i) for i, size in enumerate(tokens) if size < minimum]
    heapq.heapify(short)
    while short:
        size, i = heapq.heappop(short)
        if gone[i] or size != tokens[i]:
            continue  # it joined another piece, or grew, after this entry was made
        left, right = before[i], after[i]
        if left < 0 and right == count:
            break
        if right == count or (left >= 0 and cuts[i] >= cuts[right]):
            keep, lost = left, i
        else:
            keep, lost = i, right
        tokens[keep] += tokens[lost]
        gone[lost] = True
        after[keep] = after[lost]
        if after[lost] < count:
            before[after[lost]] = keep
        if tokens[keep] < minimum:
            heapq.heappush(short, (tokens[keep], keep))
    return [i for i in range(count) if not gone[i]]
```

- [x] **Step 1: Write the stub embedder** `Alike(similarities, rest=1.0)` in `test_semantic_chunking.py`. It records the texts of each call. Its text number `i`, counted over all calls, gets a numpy row of `EMBEDDING_DIM` zeros with 1.0 at `i % EMBEDDING_DIM` and `similarities[i]` (or `rest`) at `(i + 1) % EMBEDDING_DIM`. So the product of two neighbours is exactly the similarity set for them. Use `OfflineTokenizer` for words as tokens.
- [x] **Step 2: Write the failing tests** in `test_semantic_chunking.py`:
  - `test_passages_are_verbatim_bounded_and_cover_the_page`, with the stub tokenizer and the installed one (the fixture `docling_models` with `load_tokenizer`), and similarities that alternate between 0.1 and 0.9. Pages: prose of 1,500 words under long headings, a table, code, an equation, headings alone, diacritics with combining marks, and a page without a number. Every passage has `token_count == count_tokens(ranking_text) <= 512`, its `ranking_text` ends with its `text`, and its `page` is the page's. Its text equals its spans' text joined with line breaks, apart from one leading or trailing line break. For each block, the spans of all passages in order run from 0 to the block's end without a gap or an overlap (Must 1).
  - `test_a_cut_comes_only_below_the_cutoff`: four units of 80 words with similarities 0.9, 0.42, 0.43 give two passages, cut after the second unit (Must 2).
  - `test_a_text_without_boundaries_is_split_into_its_sentences`: a `text` block with empty `split_boundaries` and four sentences of 80 words, with similarities 0.9, 0.1, 0.9. The recorded call holds the four sentences, and there are two passages, cut after the second. The same words without `.`, `!` or `?` are one unit and call no embedder.
  - `test_sentences_are_found_as_extraction_finds_them`: `_sentence_boundaries` and extraction's `_sentence_split_boundaries` return equal tuples for an empty text, a text without a break, one with `.`, `!` and `?`, line breaks and several spaces between sentences, whitespace at both ends, `3.14`, and source code.
  - `test_a_heading_alone_makes_no_cut_and_stays_with_its_text`: two sections whose units are alike give one passage. With a low similarity between them, the second passage starts with its heading. Two headings in a row stay with the text after them. Headings at the page's end are one unit: the recorded call holds their texts joined by a line break.
  - `test_a_table_code_and_equation_are_one_unit_each`: the recorded texts are the three whole blocks, without a heading path.
  - `test_a_short_piece_joins_the_neighbour_it_is_more_alike_to`, parametrized over pieces of 80, 20 and 80 words with cuts (0.1, 0.3), (0.3, 0.1) and (0.2, 0.2): it joins the one after, the one before, the one before. A short first and a short last piece join their only neighbour. With 80, 30, 20, 80 words the piece of 20 joins first. A page with fewer than 64 tokens in all is one passage. 63 tokens join and 64 don't.
  - `test_each_window_names_the_section_it_starts_in`: one piece of 400 words in section A and 500 in B, all alike, gives a window that starts in B with B's path in `heading_path` and at the start of `ranking_text`, and no B in the first window's `heading_path`. A window that holds only part of a heading of 700 words has that heading's own path (Must 2).
  - `test_a_page_with_one_unit_calls_no_embedder`, for one sentence, for a heading with one sentence, and for a page without text, which gives no passage.
  - `test_a_very_long_text_is_split_in_bounded_work`, for a page without a number, with N = 500,000 and 1,000,000 characters and a few more (Must 4). Cases:
    - many blocks of one sentence of 80 words, with a similarity of 0.1 everywhere: one passage for each block;
    - one block of sentences that are all alike, with `sentence` boundaries;
    - the same as a `text` block without boundaries;
    - one `text` block without boundaries and without `.`, `!` or `?`: one unit, which calls no embedder.

    In the first three, no call has more than 32 texts, and the number of texts is the number of sentences. In all four, the passages cover the text, and the characters handed to the tokenizer at 2N are less than 2.5 times those at N. Scanning blocks costs no tokenizer work, so count it too: wrap `chunking._joined` with `monkeypatch`, so that `blocks` and `offsets` of its result are tuples that count every item read by index, slice or iteration. In the first case, the reads of each, divided by the number of passages, are at 2N less than 1.5 times those at N.
  - `test_joining_many_short_pieces_does_not_scan_them_all`: `_join_short` on 20,000 pieces of 1 token, with a list subclass for `cuts` that counts its reads, reads `cuts` at most four times per piece.
  - `test_an_embedder_that_fails_while_splitting_fails_only_that_file`, through `/index` of `create_app` with the stub worker and an extra preset `BuiltWith("semantic", 1, {})` built by `SemanticChunker`, named `topics`. The stub worker gives a file named `slide…pdf` a title and two bullets, which are two units. Index `slide-a.pdf` and `slide-b.pdf` once. Then break the embedder's first call of the next run, parametrized: it raises `RuntimeError("out of memory")`, or returns one row for two texts. The broken call's texts are `["Deadlocks\ncircular wait", "hold and wait"]`, so it was made while splitting. `slide-a.pdf` is `failed` with a cause that holds "out of memory" or "embedder returned 1 rows for 2 units". `slide-b.pdf` is `indexed`. `/indexed` lists only `slide-b.pdf`, and `/search` for "circular wait" returns hits of `slide-b.pdf` only (Must 5).
- [x] **Step 3: Extend `tests/rag/test_citations.py`** (Must 3). `_random_page` also makes some blocks headings, with the heading path of the headings before them. `_chunkers()` also yields `SemanticChunker(tokenizer, HashEmbedder(), size=size, minimum=4)` for sizes 12 and 30, because with a minimum of 64 tokens these short pages would never be cut. Add `test_a_citation_of_one_chunker_is_found_in_the_other`: over 200 random pages, every passage of `default`'s chunker as a current citation is found in the passages of the small `SemanticChunker`, and the other way round. Assert that at least 50 of the pages gave it two or more passages.
- [x] **Step 4:** Run `uv run --locked pytest tests/rag/test_semantic_chunking.py tests/rag/test_citations.py -q`. They fail because `SemanticChunker` doesn't exist.
- [x] **Step 5:** Implement it, and run the two files and `tests/rag/test_chunking.py`, which also checks that importing `chunking.py` loads no model library. Run the checks and commit `feat(rag): a chunker that cuts where neighbouring sentences are least alike`.

---

### Task 3: Register the preset `semantic`

**Files:** modify `services/rag/src/groundly_rag/presets.py`. Test in `tests/rag/test_presets.py`. Nothing else is in this commit (Must 9).

- [x] **Step 1: Change the tests first** (Must 6, 8):
  - `test_both_presets_are_pinned` becomes `test_the_presets_are_pinned`, with a fifth row: name `semantic`, title `Semantic`, `BuiltWith("semantic", 1, {"size": 512, "overlap": 0, "minimum": 64, "cutoff_percent": 43})`, not offered, type `SemanticChunker`. Its chunker has `(_size, _minimum, _cutoff_percent) == (512, 64, 43)`. The other four keep `(_size, _overlap) == (512, 64)`. Its `_embedder` is the very object given to `build` (Must 7).
  - `test_the_presets_keep_their_chunkers` lists it last, with engine `docling`.
  - `test_the_list_holds_only_offered_presets`: `{"name": "semantic", "title": "Semantic"}` appears after `mineru` with `all_presets=True`, and not without it.
  - `test_an_unoffered_preset_is_refused` runs for `semantic` as well as `by-line`, on all three routes, with the message "the preset `semantic` isn't offered — use one of: default, fixed".
  - `test_making_a_chunker_never_calls_the_embedder` covers it as it is (Must 7).
- [x] **Step 2:** Run `uv run --locked pytest tests/rag/test_presets.py -q` and see them fail.
- [x] **Step 3:** Add the preset as the last entry of `PRESETS`, because tests read `PRESETS[0]`. Its `build` is `lambda tokenizer, embedder: SemanticChunker(tokenizer, embedder, size=512, minimum=64, cutoff_percent=43)`, with a comment that only benchmarks use it.
- [x] **Step 4:** Run `tests/rag/test_presets.py tests/rag/test_citations.py tests/rag/test_granite.py tests/rag/test_mineru.py tests/rag/test_transfer.py tests/bench/test_preset_argument.py`, then the checks. Commit `feat(rag): register the preset semantic, for benchmarks only`.

---

### Task 4: `semantic` through Core

**Files:** create `tests/integration/test_semantic_index.py`. No product code. If a test here needs some, stop: see Global Constraints.

- [x] **Step 1: Write the tests** (Must 6, 7):
  - `test_semantic_is_refused_without_the_benchmark_variable`, with the fixture `core`. `POST /api/subjects/demo/index` with `"index": "semantic"` answers 422 with "there is no index `semantic` — use one of: default, fixed", and afterwards there is no job and no `subjects` folder. An import of `sound_bundle(tmp_path, representation="semantic")` ends `failed` with "the preset `semantic` isn't offered — use one of: default, fixed", and places no course.
  - `test_semantic_is_built_through_core_and_searched`. Build Core as `presets_core` in `test_index_presets.py` does, with `all_presets=True`, no extra preset and its `Recorder` as the embedder. The course is one Markdown file with two headings and six sentences. Index `default`, then `semantic`. The second job succeeds with `job["cache"]["misses"] == 0` and `hits == 1`. The `Recorder` holds a call whose texts are the file's units, and a later one with its passages, so both use the one embedder. `manifest.json` records `{"chunker": "semantic", "version": 1, "settings": {"size": 512, "overlap": 0, "minimum": 64, "cutoff_percent": 43}, "engine": "docling"}`. Switch to it with `POST …/indexes/semantic/use`; a search returns a hit whose `uri` opens with `GET /api/page`, and the page's text holds the hit's text.
  - `test_a_second_build_of_semantic_extracts_nothing`: index the same course with `semantic`, change `size` in its `manifest.json` to 256 and index it again. The file is indexed again with no miss.
- [x] **Step 2:** Run the file and `tests/integration/test_index_presets.py`. They pass without a product change. To see that the tests can fail, set `offered=True` on the preset, watch the first one fail, and set it back.
- [x] **Step 3:** Run the checks and commit `test: the preset semantic through Core`.

---

### Task 5: The benchmark of citations and of the extra embedding

**Files:** modify `bench/retrieval/citations.py`. Test in `tests/bench/test_citation_survival.py`.

`bench.topic_gate`, `bench.question_gate` and `bench.retrieval.run` already accept `--preset semantic`, and need no change.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_timer_counts_calls_texts_and_seconds`: `_Timed(inner)` passes texts and rows through unchanged and adds up `calls`, `texts` and `seconds`, with `time.perf_counter` patched.
  - `test_a_text_that_is_not_found_fails_the_run`: a new function `holds(report) -> bool` is False when `default_in_fixed` misses its limit as today, when either of `default_in_semantic` and `semantic_in_default` has `found` below `passages`, and when any of these three has no passages. A low `with_handle` in the two `semantic` rows doesn't matter.
- [ ] **Step 2: Implement:**
  - `_build_both` becomes `_build_all`. After `fixed`, it builds `semantic` in the same home from the same cache. One `BgeM3(default_store(home))` is shared. One `_Timed` around it goes to the preset's `build`, and another to `rebuild(embedder=…)`. So splitting and passages are timed apart, without a change to the pipeline.
  - Encode one short made-up text before timing, so that loading the model isn't counted. Unload the model at the end, also after an error.
  - `fixed` is still built with `HashEmbedder`.
  - The `semantic` build must index every file, without a cache miss, or the run stops with "the semantic index does not hold every file of the default one".
  - The report gains `default_in_semantic`, `semantic_in_default`, the record of `semantic` in `built_with`, and `embedding: {"splitting": {units, calls, seconds}, "passages": {passages, calls, seconds}}`. Like the rest, it holds counts only.
  - `main` exits 1 unless `holds(report)`. `MIN_WITH_HANDLE` and `survival` don't change. Correct the module's docstring.
- [ ] **Step 3:** Run `uv run --locked pytest tests/bench/test_citation_survival.py tests/bench/test_preset_argument.py -q` and the checks. Commit `bench: citations of the semantic index, and its extra embedding apart`.

---

### Task 6: Check it for real

**Files:** none. Made-up notes only, never Paul's courses.

Use a fresh temporary home and a free port, and put `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on **every** `groundly` command itself. After `start`, and again before `stop`, `groundly status` must show that port. If it doesn't, run no further command and ask. Copy `~/.cache/groundly-tests/models` to `<home>/models` first, so that nothing is downloaded.

- [ ] **Step 1:** Make a course outside the repository: copies of the files under `tests/fixtures/corpus`, and one generated Markdown file of more than 1,000,000 characters, with headings and sentences on a few topics.
- [ ] **Step 2:** Start with `GROUNDLY_RAG_ALL_PRESETS=1` in front of `groundly start` too. Index the course, then index it with `--index semantic`. Both succeed, and the job of the second shows no cache miss in `GET /api/jobs/<id>`. Note how long the large file took on both, and the peak memory of RAG's process while it was read. A crash, a failed file or memory that keeps growing is a bug.
- [ ] **Step 3:** `groundly indexes use demo semantic`, then search three times with `groundly search`, once for words that stand only near the end of the large file. Each hit has a citation. Open one hit's page with `GET /api/page?uri=…`: it holds the hit's text.
- [ ] **Step 4:** Check `status`, stop, and start again **without** the variable. `groundly index demo --index semantic` is refused and names `default, fixed`. The course still answers a search on its `semantic` index. Check `status` and stop.
- [ ] **Step 5:** Fix a bug where it lives, with a test that shows it, in the commit style of its task. Write the results into the task note, without paths.

---

### Task 7: Measure, and write it down

**Files:** modify `docs/v2/baseline.md`, `docs/v2/architecture-map.md`. Only if the question gate has to be fixed in Step 3, also `bench/question_gate.py` and `tests/bench/test_question_gate.py`.

- [ ] **Step 1: Prepare.** Everything is committed and `git status` is clean. Take `origin/main` in first if it changed `services/rag/` or `bench/`. Check with `pmset -g batt` that the Mac is on AC power and that no other Groundly, benchmark or GPU work runs. Note the commit.
- [ ] **Step 2: Run these one after another, in one session,** each detached with `nohup caffeinate -i uv run --locked python -m …` and its output in `bench/results/`, because a foreground command ends after 10 minutes. Don't pass `--home`: each run makes a home of its own.
  1. `bench.retrieval.run --label semantic-chunking --preset default`, then the same for `fixed` and `semantic`
  2. `bench.topic_gate --preset semantic`
  3. `bench.question_gate --preset semantic`
  4. `bench.retrieval.citations`

  Expect about 40 minutes in all, judged by the times of the runs of 27 December. The course materials are found in the main checkout by themselves.
- [ ] **Step 3: Judge them.**
  - `default` must score 0.960, 1.000 and 0.840 and have 2,186 passages; `fixed` 0.940, 0.980 and 0.852 and 1,212. Anything else means that Task 1 changed them: stop and find out why.
  - A gate that exits 1 and wrote a result with `failures` missed a limit. Record the counts and go on. Change and tune nothing. A gate that wrote no result crashed, which is a bug. In one case a missed limit is behind it:
  - If the question gate also refuses the map of `apd` without its rejected topics, no map is stored, `_wrong` finds no topic to submit to, and the run ends with `LookupError: every leaf holds questions`. It writes no result, and `passc`, which comes second, is never measured. The same error can also come from a stored map whose every leaf holds questions, so confirm it: with a throwaway script outside the repository, submit that map to a `semantic` index of `apd` in a temporary home, drop the rejected topics and submit it again. If `accepted` is true, treat the error as any other crash.
    If it is false, the refused map is a missed limit and stays one, but ending without a result is a bug of the benchmark. Fix it before going on, in `bench/question_gate.py` and a commit of its own, `bench: the question gate finishes when a map is refused`:
    - First write `test_a_refused_apd_map_is_recorded_and_passc_is_still_measured` in `tests/bench/test_question_gate.py` and watch it fail with the `LookupError`. Its fake refuses the map of `apd` both times and accepts that of `passc`. The result then holds the counts of `passc`, `failures` holds "apd: the map without its rejected topics was refused", and `main` prints its summary, writes the result file and exits 1.
    - When the second map of `apd` is refused, the gate skips the wrong citations, which need a topic, and records them as 0 submitted and not timed. The real and new questions of `apd` count as not accepted, with the reason `no topic`, as they already do. Then it goes on to `passc`. `_judge` already writes a refused map of either course into `failures`; only `apd` never got that far.
    - Change no limit and no product code. Then run the question gate again and record its counts for both courses.

    If this doesn't happen, change nothing in the gate.
  - `bench.retrieval.citations` must exit 0. A text that isn't found, or a hit without a citation, is a bug.
  - After fixing a bug, run again every benchmark whose code it touches, and use only the last results.
- [ ] **Step 4:** Copy the result files to `bench/results/` of the main checkout, which git ignores, because this worktree is removed later. Overwrite nothing there.
- [ ] **Step 5: Write the section** ``## v2: a chunker that follows the topic (`semantic-chunking`)`` at the end of `baseline.md` (Must 10), in the form of the section on two presets:
  - date, machine, macOS, AC power, commit, model revisions, and each index's settings as its own `manifest.json` records them;
  - both gates on `semantic`: every count beside its limit, and whether it passed;
  - the 50 queries on the three presets: the three scores, build time, peak memory, size of `index.db`, `search` p50 and p95, number of passages;
  - the extra embedding: units, calls and seconds of splitting, beside passages, calls and seconds of embedding them, with the model already loaded;
  - citations: the four rows (`default` in `fixed`, `fixed` in `default`, `default` in `semantic`, `semantic` in `default`), and one sentence in the older citations section that points to these newer figures;
  - the large file of Task 6: characters, seconds, peak memory;
  - from the spec: the cutoff is about the 20th percentile of neighbouring sentences on `apd` and `passc`, three variants were tried on these same 50 queries, so they are no clean test, and a difference in a long text can come from the missing overlap;
  - lines added and removed for each commit of Tasks 1 to 5 and any fix, from `git show --numstat`, with source, tests and benchmarks apart.
- [ ] **Step 6: Say whether the claim held** (Must 9), in the same section. Run `git diff --name-only $(git merge-base HEAD origin/main) -- apps packages services`. It held if the two files `chunking.py` and `presets.py` of RAG are all it prints. Otherwise name what else changed, and why. Name the registration's commit.
- [ ] **Step 7: `architecture-map.md`** (Must 11). In the table of RAG's parts, replace the last row with two: "Semantic chunker, for benchmarks only", linked as `semantic-chunking` to the spec, and "Offering engines to students", 5d. In the table of phases, the row 5e becomes `semantic-chunking`, linked to the spec: "Add a chunker that cuts where neighbouring sentences are least alike, for benchmarks only, and compare it with structural and fixed-size chunks."
- [ ] **Step 8:** Read both diffs for course text, file names, queries and private paths. Commit `docs: measure the semantic chunker`.

**If a later fix or merge, one from the review included, changes `chunking.py`, `presets.py`, `citations.py`, `index_store.py`, retrieval or a gate,** run the affected benchmarks again and correct the section, its commit and its line counts.

---

## Where each Must item is proven

| Must | Task |
| --- | --- |
| 1, 2, 4, 5 | 2: `test_semantic_chunking.py` |
| 3 | 2: `test_citations.py`; 7: citations benchmark on real files |
| 6 | 3: `test_presets.py`; 4: `test_semantic_index.py`; 6 |
| 7 | 3: the same object, nothing called; 4: one `Recorder` sees both kinds of call |
| 8 | 1: the digests; 3: the pinned settings; 7: the scores of `default` and `fixed` |
| 9 | 3: the commit; 7, Step 6 |
| 10 | 5, 7 |
| 11 | 7, Steps 7 and 8 |

**Human-only checks:** none.
