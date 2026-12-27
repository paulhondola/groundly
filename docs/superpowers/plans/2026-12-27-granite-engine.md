# `granite-engine` — Read a course with Granite-Docling Implementation Plan

Run with `/deliver`.

**Goal:** A preset names the engine that reads PDFs and images, Granite is the second engine, and its reading accuracy, search quality, time and memory are measured against Docling.

**Architecture:** RAG gets a table of engines. A preset names one, the pipeline picks it per file and puts it in the cache key, and the extraction child calls its page function through the reader registry it already has. An index job is refused in RAG's `/indexed` reply when the engine can't run, before Core scans anything. The three benchmarks can start from a saved home whose extractions are reused.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, docling 2.115.0 (`VlmPipeline`), pypdfium2, MLX, pytest. One new dependency: `mlx-vlm`, on Apple Silicon only.

**Spec:** [Extraction design](../specs/2026-12-27-v2-extraction-design.md), the parts marked `granite-engine` · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `granite-engine`, [#110](https://github.com/paulhondola/groundly/issues/110)

**Rule files changed:** `.claude/rules/architecture.md`

**Shared code:** `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` section 7 and `docs/v2/architecture-map.md` with `agent-choice`; `granite-engine` lands second · `services/rag/src/groundly_rag/app.py` `create_app` (that card adds the route `/citations` and removes `/transfer/passages`), `tests/integration/test_index_presets.py`, and section 7 and the map again, with `citations-by-text`; `granite-engine` lands second. That card's measurements get old when `presets.py` changes, and this card's reading stays good when that one lands, so this order costs less. The other order also works: whichever lands second takes `main` in

**Approved runs:** none. No task starts a real agent. Approving this plan approves these downloads from Hugging Face: about 3 GB in Task 1 (both models, into the scratchpad) and 631 MB in Task 8 (Granite, into the test cache).

**Paul's part:**
- Before the start: this plan's yes also covers copying the source PDFs of the 100 accuracy pages, read-only and by checksum, from the paths that `bench/corpus/manifest.json` names (they lie under `~/.groundly`) into the ignored `bench/reference/accuracy` of the main checkout (Task 10). Paul agreed on 27 December 2026 that these pages may be read, on this Mac only (item 43). Nothing else under `~/.groundly` is opened.
- Before the start: three points the spec leaves open, found while planning. This plan's yes settles them as written here, and Task 11 adds them to the spec:
  1. A saved question whose topic the topic gate rejected on the measured index counts as **not accepted**, under the reason "no topic". Today the question gate benchmark stops there, so an engine that loses one topic would get no result at all.
  2. When Granite answers a page with text, but Docling can turn none of it into content, the page **fails its file**: "Granite's answer couldn't be read". Otherwise the page would be stored as blank and nobody would know.
  3. "Results hold no file name or path" (item 20) means everything that leaves the Mac or goes into git, and the new accuracy results. The raw retrieval and gate results keep the relative paths they always held, in folders git ignores.
- After the merge, optional: item 40, Granite on an NVIDIA GPU on Colab with generated pages. *Access:* it needs a Google sign-in. Until then `README.md` calls that path untested.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec first. "Item N" is the spec's numbered acceptance item.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. Only Task 8 changes a dependency, and no version already in `uv.lock` may change.
- Never open, read or write `~/.groundly`, except the one copy in Task 10. Never stop a server or a process you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Course text, file names, paths, queries and topic titles never go into a commit, a log you quote, a note or a document. Counts, scores, times, settings and hardware may. Never commit `bench/reference/` or `bench/results/`.
- **The order of the commits is a result** ("Proving the extension"): benchmarks (Tasks 2 to 4), supporting change (5 to 7), Granite's pins and packaging (8), Granite's adapter and registration (9). Tasks 5, 6 and 8 each add one follow-up commit to the row "Benchmarks", because the benchmarks have to follow the new interfaces. Never squash or reorder commits, and never mix two rows in one commit. A later fix is a commit of its own whose message names the row it belongs to.
- **GPU:** one measurement at a time, on AC power. Before each, `pgrep -fl "bench\.|groundly index|groundly_rag"` must be empty. If it isn't, wait; return `blocked` after an hour.
- Nothing about MinerU is built: no preset, no extra, no import. Nothing from the spec's Later list: a page over 300 seconds keeps today's cause, "extraction timed out — no page finished within 300s" (item 38).
- No commit offers `granite`: its preset stays `offered=False`.
- No product code outside `services/rag` names `granite` or any engine. Core needs no change. If you find that it does, stop and return `blocked`: the claim of the extension would fail.
- A change to extraction code after Task 10's first reading makes that reading old: the prepared home refuses it, and Task 10 is repeated from its step 3.
- After an update from `main` that changes `services/rag` outside the reading code, `apps/server`, `packages/` or `uv.lock`, Task 10's steps 3 and 4 are repeated from the saved homes, without step 3's deletion, which takes minutes, and the baseline gets the new search figures. If the homes are refused or files are read again, so is everything after step 3.
- A task that changes behavior an existing test pins changes that test in the same commit, and says so in its note.
- Each task ends green on the tests its run step names, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that aren't used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the new tests with `--continue-on-collection-errors` and saw them fail for the stated reason.
- If `tests/architecture/test_ci_table.py` fails on a new path or import, extend `tooling/ci_jobs.py` as it says.

## Review Focus

1. The GPU gives out in the middle of a long PDF and the child aborts without raising. The file's earlier passages stay, the cause names the GPU and the page, and the next file is read by a new child (Task 6).
2. A password-protected or damaged PDF on an engine's index. The file fails with a "parser failed" cause that says what PDFium said, and the run goes on (Task 6).
3. The last page of a PDF never comes back from the engine. The file fails instead of being indexed without it (Task 6).
4. The model folder is removed between the refusal check and the first file. The cause names Granite's model, never `groundly models install`, which wouldn't install it (Task 7).
5. An image with several frames or above the pixel limit, on an engine's index. It meets the same limits and reads the same first frame as with Docling (Task 6).

## File map

`R/` is `services/rag/src/groundly_rag/`.

| Path | Holds |
| --- | --- |
| `bench/prepared.py` (new) | Where the reference folder is, the prepared home, counts of files read, reused and failed |
| `bench/question_gate.py`, `bench/topic_gate.py`, `bench/retrieval/run.py` | The `--home` argument; the question gate's "no passage" |
| `bench/accuracy/` (new) | `score.py`: the measures. `run.py`: rendering, reading, the result |
| `R/engines.py` (new) | `Engine`, the table `ENGINES`, the check for an NVIDIA GPU |
| `R/extraction/failures.py` (new) | `PageFailed` and `EngineUnavailable`, raised by an engine's page function |
| `R/extraction/granite.py` (new) | Granite's adapter |
| `R/extraction/extract_worker.py`, `R/extraction/extract.py` | The child's readers from the table; statuses and causes |
| `R/presets.py`, `R/pipeline.py`, `R/app.py` | The engine in presets, cache keys and refusals |
| `R/models/catalog.py`, `R/models/store.py` | Optional models, Granite's pins |

---

### Task 1: Try both models, and record how the gates decide today

No product code. **If Granite doesn't run, stop: return `blocked` with the error, and the delivery tells Paul.**

**Files:** none in the repository

- [ ] **Step 1: Prepare.** Check the GPU as the Global Constraints say. In the scratchpad, make a folder with a uv project of its own that installs the versions `uv.lock` holds: `uv export --locked --all-packages --no-emit-workspace --no-hashes > constraints.txt` from the repository, then `docling==2.115.0`, `mlx-vlm>=0.7.12,<0.8` and `mineru-vl-utils` installed with that file as constraints, plus the override `opencv-python ; sys_platform == 'never'` that the root `pyproject.toml` has. If no set of versions fits the constraints, that is the result: changing a locked version isn't allowed.
- [ ] **Step 2: Make the page.** One PDF page with a heading, a paragraph and a table of 3 columns and 4 rows, in made-up Romanian with ă, â, î, ș and ț.
- [ ] **Step 3: Fetch the weights** into the scratchpad with `huggingface_hub.snapshot_download(repo, revision=..., local_dir=...)`:

| Model | Repository | Revision |
| --- | --- | --- |
| Granite, MLX | `ibm-granite/granite-docling-258M-mlx` | `e9939db25d2f296c8678d0491c4609a8c596c50a` |
| MinerU | `opendatalab/MinerU2.5-Pro-2605-1.2B`, never the 2509 weights | `08aaea840498d49ce16247b6263196cf02814885` |

- [ ] **Step 4: Read the page with each**, offline (`HF_HUB_OFFLINE=1`), one after the other, twice in one process so that the second time excludes loading. Granite as `git show d4cc0fb:bench/stacks/granite.py` does, MinerU as `git show d4cc0fb:bench/stacks/mineru.py` does. Note for each: package versions, load time, time for the page, tokens and tokens per second, peak memory footprint, whether heading, paragraph and table came back, and the page number Docling gives. From the tokens per second work out how long 8192 tokens take. **If that is over 300 seconds for Granite, a looping page would hit the timeout before the limit: return `blocked` with the figures, because the cause could not name the page.** For MinerU, only note the figure.
- [ ] **Step 5: If only MinerU fails,** go on. The note says so, and `mineru-engine` waits for Paul.
- [ ] **Step 6: Record today's decisions.** The reference folder is missing from a new worktree: `cp -Rc "$(git rev-parse --path-format=absolute --git-common-dir)/../bench/reference" bench/reference`. Run `uv run --locked python -m bench.topic_gate` and `uv run --locked python -m bench.question_gate`. Both exit 0. Remove the copy again.
- [ ] **Step 7: Note them.** The trial's figures, the names of the two result files and the commit go in the task's note and in an empty commit (`git commit --allow-empty`). Delete the MinerU weights and the environment. Keep the Granite weights until Task 8.

---

### Task 2: The question gate goes on when a page has no text

**Files:**
- Modify: `bench/question_gate.py`
- Test: `tests/bench/test_question_gate.py` (new)

**Interfaces:**
- Produces: `NO_PASSAGE = "no passage"`, `NO_TOPIC = "no topic"`; `Course(mcp, subject, folder, failed: frozenset[str] = frozenset())`, where `failed` holds relative paths of files that could not be read; `Course.handles(question) -> list[str] | None`, None when any citation has no passage

- [ ] **Step 1: Write the failing tests** against a fake `mcp` whose `call_tool` records its arguments and answers from a dict:
  - `test_a_question_without_a_passage_is_not_submitted`: three questions of one topic, the second cites a page whose `get_page` result is empty. `_real` submits two drafts and returns `submitted == 3`, `accepted == 2`, `rejected == {"no passage": 1}`.
  - `test_a_question_on_a_failed_file_asks_for_no_page`: the cited file is in `failed`. The question counts as "no passage", and no `get_page` call was made for it.
  - `test_a_topic_whose_questions_all_lack_passages_submits_nothing`.
  - `test_a_question_whose_topic_is_gone_is_counted`: its topic isn't a leaf of the stored map. With passages it counts as "no topic"; with its file in `failed` it counts as "no passage", which is looked at first. The run goes on in both cases.
  - `test_wrong_citations_come_only_from_questions_with_passages`: `_wrong` still submits `ROUNDS * len(questions)`, and no draft holds an empty list of handles.
  - `test_the_draws_are_unchanged_when_every_question_has_passages`: the handles `_wrong` submits for six made-up questions of three topics equal a list written down from the code **before** this change.
  - `test_the_limits_count_no_passage_as_not_accepted`: `_judge` on a made-up result with 80 submitted, 77 accepted and 3 "no passage" has exactly one failure, the one about 78; with 78 accepted and 2 "no passage" it has none.
- [ ] **Step 2: Watch them fail.** For `test_the_draws_are_unchanged_when_every_question_has_passages`, first write down the draws from the unchanged code; it passes before and after, so it isn't part of "watch it fail". Run `uv run --locked pytest tests/bench/test_question_gate.py -q --continue-on-collection-errors`.
- [ ] **Step 3: Implement.** Only an empty `get_page` result and a file in `failed` mean "no passage": any other error of the tool still stops the benchmark. In `_wrong` the pool becomes the questions of another topic **whose own handles aren't None**; the seed and the order of the draws stay. `_tally` gets the questions that were held back, so `submitted` still counts them. `_real` looks up the handles before the topic, and the `SystemExit` for a topic that isn't a leaf goes. `_judge` allows the reasons `UNANSWERABLE`, `NO_PASSAGE` and `NO_TOPIC`. No limit changes.
- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/bench -q`.

---

### Task 3: Benchmarks read a course once

**Files:**
- Create: `bench/prepared.py`
- Modify: `bench/retrieval/run.py`, `bench/topic_gate.py`, `bench/question_gate.py`
- Test: `tests/bench/test_prepared.py` (new), `tests/bench/test_preset_argument.py`

**Interfaces:**
- Consumes: `Course(..., failed=...)` (Task 2)
- Produces, in `bench/prepared.py`:

```python
def reference_folder() -> Path: ...
    # ROOT/bench/reference if it exists, else the main checkout's, found with
    # `git rev-parse --path-format=absolute --git-common-dir`; ROOT/bench/reference if git fails

@dataclass(frozen=True)
class Reading:
    seconds: float
    peak_footprint_mb: float
    files: int               # indexed or failed
    read: int                # extraction cache misses
    reused: int              # extraction cache hits
    failed: dict[str, int]   # kind of cause -> files
    failed_files: frozenset[str]  # relative paths; never written into a result

def index_course(groundly_bin, env, home, pid, subject, folder, preset) -> Reading: ...
def open_home(groundly_bin, home, env, port, preset, saved: Path | None) -> dict[str, Reading]: ...
def failure_kinds(causes: Iterable[str]) -> dict[str, int]: ...
def reading_code(preset: str) -> list[Path]: ...
```

  `open_home` starts Groundly in `home` with `_start_and_prepare`, leaves it running with both courses of `COURSES` indexed, and returns this run's reading of each. Each benchmark gets `--home FOLDER` (`Path | None`, default None). Its result then also holds `"home": {"first": ..., "now": ...}` `first` with the fields of `Reading` but `failed_files`, `now` with only `files`, `read`, `reused` and `failed`: time and memory come only from a first reading.

- [ ] **Step 1: Write the failing tests** with the fake `groundly` of `tests/bench/test_preset_argument.py`, extended to write a small cache folder and an `index.db` when it indexes:
  - `test_an_empty_folder_is_filled_before_anything_is_searched`: after `open_home` with a missing folder, that folder holds the home and a `prepared.json`, holds no `models`, and was complete when the fake recorded the first command after `stop`.
  - `test_a_saved_home_is_never_changed`: a digest over names and bytes of the saved folder is equal before and after a second `open_home`.
  - `test_the_second_run_deletes_the_indexes_and_indexes_again`: the copy has no `representations/<preset>` when `groundly index` runs.
  - `test_a_home_of_other_reading_code_is_refused`: change one byte of a file that `reading_code` names (monkeypatch it to a temporary file). The message says that the code that reads files changed since the home was made. A change to another file isn't refused.
  - `test_a_home_of_another_preset_is_refused`, and `test_another_engine_needs_a_home`.
  - `test_files_read_again_are_reported`: with a changed file in the course, `now` says 1 read and the rest reused, and the benchmark goes on.
  - `test_a_run_cut_while_saving_leaves_no_home`: an exception while copying leaves the folder absent or empty and a `<FOLDER>.partial`. The next run deletes that before it reads anything, and fills the folder.
  - `test_a_failed_file_stops_default_and_not_an_engine`: with `default` a failed item is a `SystemExit`; with a preset whose engine isn't Docling (monkeypatch the check) it is counted. A job that isn't `succeeded` stops both.
  - `test_kinds_of_causes_hold_no_name`: the causes "page 12: Granite reached its output limit, probably by repeating itself", "page 3: Granite gave no answer", "page 4: Granite failed: x", "page 5: Granite's answer couldn't be read", "extraction timed out — no page finished within 300s", "no readable text — OCR found nothing to extract", and "secret-name.pdf broke" give the kinds `output limit`, `no answer`, `error`, `unreadable answer`, `timeout`, `no text` and `other`. These four give `computer`: "Granite's model isn't installed", "Granite's model couldn't be loaded: x", "the GPU failed while Granite read page 12" and "Granite stopped while reading page 2, probably because the GPU failed or ran out of memory".
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement.**
  - The home is built in the temporary home, as today. To save it: stop Groundly (`_stop_server`), copy everything but `models` to `<FOLDER>.partial`, write `prepared.json` there, rename it to FOLDER, then start Groundly again in the temporary home.
  - `prepared.json` holds the preset, both first readings with `failed_files`, the commit, and the SHA-256 over the contents of `reading_code(preset)`. In this task that is `R/extraction/extract_worker.py`, `R/extraction/formats.py`, `R/document.py` and `R/document_io.py`; Task 5 adds the engine's own module.
  - With a saved home: check it, copy it into the temporary home, delete `subjects/<name>/representations` of both courses in the copy, add the models with `_prepare_models`, start, and run `groundly index <name> --index <preset>` without a folder.
  - Judge a job by the job, not by the exit code of `groundly index`, which is 1 when any file failed: read the newest index job of the subject with `Client.jobs()` and `Client.job(id)`. Cache hits and misses are `JobDetail.cache`. "The preset isn't Docling's" is, until Task 5, `preset not in ("default", "fixed")`.
  - A FOLDER outside a `bench/results` folder is refused: it holds course text.
  - `REFERENCE` in `bench/topic_gate.py` and `DEFAULT_CORPUS` in `bench/retrieval/run.py` use `reference_folder()`, so the saved home names the main checkout's folder and survives this worktree. Mind the import order: `bench/prepared.py` imports from `bench/retrieval/run.py`, so `reference_folder` lives in `run.py` if that would be a cycle, and is imported into `prepared.py`.
  - With `--home`, `run_bench` measures the subject `apd` with the source name the course folder gives (`apd-materials`), as the gates do. Without it, nothing changes for `default` and `fixed`: subject `bench`, a home of its own, `index_s` and memory as today. A preset with another engine is refused without `--home` by all three benchmarks, before anything is read: "--home is needed for this preset". With a saved home, `index_s` and peak memory in the result are those of the first reading of `apd`, and this run's are left out. A failed file counts as not found, which `metrics` already does.
  - The gates pass `failed_files` of each course to `Course`.
- [ ] **Step 4: Run the tests and commit.** `uv run --locked pytest tests/bench -q`.
- [ ] **Step 5: Check it for real on `default`.** With `H=<main checkout>/bench/results/homes/default`: run `uv run --locked python -m bench.topic_gate --home $H`, then `bench.question_gate --home $H`. The first reads every file, the second reports 0 read. `uv run --locked python -m bench.acceptance.gate_decisions` against Task 1's files exits 0 for both pairs, and a digest of `$H` is the same before and after the second run (items 15 and 16). Put the two "N of N decisions equal" lines in an empty commit.

---

### Task 4: Measure how well an engine reads

**Files:**
- Create: `bench/accuracy/__init__.py`, `bench/accuracy/score.py`, `bench/accuracy/run.py`
- Test: `tests/bench/test_accuracy.py` (new)

**Interfaces:**
- Produces:

```python
# score.py
def words(text: str) -> list[str]: ...
@dataclass(frozen=True)
class PageScore:
    f1: float; precision: float; recall: float; pair_f1: float
    romanian: tuple[int, int]  # right, of how many
def score(reference: str, read: str | None) -> PageScore: ...   # None: the page failed
def interval(differences: Sequence[float]) -> tuple[float, float, float]: ...  # mean, low, high
# run.py: python -m bench.accuracy.run --sources FOLDER --engine docling [--engine granite]
def find_sources(rows, folder: Path) -> dict[str, Path]: ...    # sha256 -> file
```

The rules below are fixed before any page is read, and don't change after a result is seen:

- A **word** is a run of three or more letters, `[^\W\d_]{3,}`, in lower case, after NFC, after removing `<!-- image -->`, link targets and the characters `#*|` and backtick, and after turning cedilla ş and ţ into comma-below ș and ț. The same goes for both sides.
- Precision, recall and F1 count words as multisets. Two empty sides score 1, one empty side scores 0.
- Pairs are neighboring words. A Romanian-letter word holds one of ă, â, î, ș, ț; it is right when the read text holds it, counted as a multiset.
- A failed page scores 0 in every measure, and all its Romanian-letter words count as wrong.
- The interval: 10,000 resamples of the pages of one language with `random.Random(0)`, the mean of each, and the 2.5th and 97.5th percentiles. If it includes 0, the result says "not distinguishable on 50 pages".

- [ ] **Step 1: Write the failing tests** with made-up text only: each measure on a pair of sentences whose scores you work out by hand (one extra word lowers precision and not recall, one missing word the reverse, two swapped words change only pairs, `anii 2024 ab` has one word); cedilla equals comma-below; a failed page scores 0; both sides empty score 1; the interval of 50 equal differences is that value three times, and of a list symmetric around 0 includes 0; `find_sources` finds a file by checksum under another name, and with one missing raises `SystemExit("1 of 2 source files are missing")`, naming none; a run over two generated PDF pages with the stub worker writes a result that holds no text, name or path, and one failed page doesn't stop it.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement.** The pages are the rows of `bench/corpus/manifest.json` whose `source` is `rendered`: 100, with `lang`, `render_of.sha256` and `render_of.page`. All sources are found before the first page is read. Each page is rendered once with pypdfium2 at `scale=2` to an RGB PNG in a temporary folder with a number for a name. The reference is `get_textpage().get_text_range()` of the same page. For each engine: one `SubprocessExtractor` for all pages, made as `R/app.py` makes it; the key comes from `R/pipeline.py` `_document_key`; the text is the blocks of the page joined by newlines. The clock covers `extract_document`. `MemorySampler` of `bench/retrieval/run.py` gives the peak footprint. A failure is counted with `failure_kinds` of Task 3. The kind `no text` isn't a failed page: it is scored as an empty text and counted apart, because a page answered without text is an empty page. Models are those of `MODEL_CACHE`.
  The result file `<stamp>-accuracy.json` in `bench/results` holds, per engine and language: the means, failed pages, pages at the limit, median seconds a page, peak memory, the engine's version and settings, and for each engine but `docling` the difference with its interval; and per page only its number in the manifest and its scores.
- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/bench -q`. With it, the benchmarks work with only Docling, as the spec asks before the supporting change.

---

### Task 5: A preset names an engine

**Files:**
- Create: `R/engines.py`
- Modify: `R/presets.py`, `R/pipeline.py`, `R/app.py`, `bench/prepared.py`, `bench/retrieval/run.py`
- Test: `tests/rag/test_engines.py` (new), `tests/rag/test_presets.py`, `tests/integration/test_index_presets.py`, `tests/bench/test_preset_argument.py`

**Interfaces:**
- Produces:

```python
# R/engines.py — imports no model library, at the top or in ENGINES
@dataclass(frozen=True)
class Engine:
    name: str                       # also the reader's name in the extraction child
    title: str                      # in causes: "Granite"
    version: Callable[[], str]      # raised whenever the output can change
    read_pages: PageReader          # (path, pages, ocr_lang) -> (page number, one-page document)
    model: str | None = None        # an optional model of the catalog
    settings: Callable[[], Mapping[str, str | int | float]] = dict  # what else changes the output
    cannot_run: Callable[[], str | None] = lambda: None             # why not on this computer

ENGINES: dict[str, Engine]          # the engines beside Docling; empty until Task 9
```

  `BuiltWith` gets a last field `engine: str = "docling"`. `create_app(..., extra_engines: Sequence[Engine] = ())`. `IndexPipeline(..., engine: Engine | None = None)`, None meaning Docling. `_document_key(file, path, extractor, *, ocr_lang=None, engine: Engine | None = None, revisions: Mapping[str, str] = {})`

- [ ] **Step 1: Pin today's keys, on unchanged code.** `test_doclings_cache_keys_stay_the_same` in `tests/rag/test_engines.py` fixes source, relative path, checksum and `_adapter_version` (monkeypatched to `"2.115.0+groundly.2"`) and asserts the literal `digest()` of the key of a `.pdf`, a `.png`, a `.docx` and a `.txt`. Write the four values down from the unchanged code and commit the test alone. It must never be edited again (item 1).
- [ ] **Step 2: Write the failing tests.**
  - `test_a_record_without_an_engine_means_docling`: `recorded` of a manifest with today's three keys equals the `default` preset's `built_with`, `same` is true, and an index with that manifest isn't rebuilt by a run. `"engine": 7` can't be read and gives None. A record with `"engine": "other"` isn't the same as `default`.
  - `test_the_two_presets_keep_their_chunkers`: chunker, version and settings of `default` and `fixed` as literals, both with `docling` (item 10).
  - `test_an_engine_reads_only_pdfs_and_images`: with a throwaway engine, `_document_key` of `.pdf`, `.png` and `.jpg` names the engine, its version, its model revisions, its settings, `max_pages` and `max_image_pixels`, and no `ocr_lang`; for `.docx`, `.pptx`, `.md`, `.ipynb` and `.txt` the key equals Docling's.
  - `test_a_second_engine_reuses_what_docling_read_of_other_types` (item 2): the extraction child is a small script that calls the real `serve_stdio(readers={"throwaway": ...})` with a reader that gives each page the word `throwaway`. In one RAG home, index a PDF, an image, a DOCX and a note with `default`, then with the throwaway preset. The second run has all four files `indexed`, 2 misses and 2 hits, and only the PDF and the image hold the word `throwaway`. Then `default` again after deleting its index: 4 hits.
  - The script goes in as `extractor_argv`, and then RAG passes no model folder on. So the test sets `HF_HUB_CACHE`, `GROUNDLY_DOCLING` (both the folder of the fixture `docling_models`) and `HF_HUB_OFFLINE=1` with `monkeypatch`, which the child inherits. The same goes for every test of Task 6 that lets Docling read a PDF or an image.
  - `test_an_engines_own_version_changes_its_key_and_rebuilds_nothing`.
- [ ] **Step 3: Watch them fail.**
- [ ] **Step 4: Implement.** `IndexPipeline` decides by suffix with the worker's `PAGED_SUFFIXES`. Don't touch `_adapter_version`. `recorded` reads `engine` with `.get("engine", "docling")` and refuses a value that isn't a text: its pattern ignores keys it doesn't name, so without that an engine's index would read as Docling's. `index_store.py` writes `asdict(built_with)` and needs no change; tests and `BUILT_WITH` constants that compare a whole new manifest gain `"engine": "docling"`. In the app, the engine of a preset is None for `docling`, and otherwise `engines[preset.built_with.engine]`, looked up among `ENGINES` and `extra_engines`. The model revisions of an engine's key are `{file.repo: file.revision}` over the files of its model in `ModelStore.specs`, and empty for an engine without a model.
- [ ] **Step 5: The benchmarks follow, in a commit of their own** (row "Benchmarks"). `bench/prepared.py` uses the preset's engine instead of the two names, and `reading_code` adds the file of `engine.read_pages.__module__`. The retrieval result's `pins` gain the engine's name, version, settings and model revision.
- [ ] **Step 6: Run and commit.** `uv run --locked pytest tests/rag/test_engines.py tests/rag/test_presets.py tests/rag/test_extraction_cache.py tests/rag/test_document_io.py tests/integration/test_index_presets.py tests/bench -q`.

---

### Task 6: The extraction child runs any engine of the table

**Files:**
- Create: `R/extraction/failures.py`, `tests/rag/engine_worker.py`
- Modify: `R/extraction/extract_worker.py`, `R/extraction/extract.py`, `R/pipeline.py`, `R/app.py`, `tests/conftest.py`
- Test: `tests/rag/test_engine_reading.py` (new), `tests/integration/test_index_presets.py`

**Interfaces:**
- Consumes: `Engine`, `ENGINES`, `create_app(extra_engines=...)` (Task 5)
- Produces:

```python
# R/extraction/failures.py — a leaf module, because the worker runs as __main__ and would
# otherwise hold a second copy of these classes
class PageFailed(Exception):
    def __init__(self, page: int, cause: str) -> None: ...   # str(): f"page {page}: {cause}"
class EngineUnavailable(Exception): ...                      # the computer's fault; str() is the cause
```

  In `extract_worker.py`: `Reader(read_pages, suffixes=PAGED_SUFFIXES, counted=False)`; `EXIT_PAGE_FAILED = 6`, status `page_failed`. `SubprocessExtractor(..., engine: Engine | None = None, engine_model: Path | None = None)`; the child finds the folder in the environment variable `GROUNDLY_ENGINE_MODEL`.

- [ ] **Step 1: Write the test worker.** `tests/rag/engine_worker.py` replaces the small script of Task 5 and calls the real `serve_stdio(readers={"throwaway": Reader(read_pages, counted=True)})`. Its `read_pages` builds a one-page `DoclingDocument` for each asked page and takes its behavior from the PDF's file name: `ok`, `empty-2` (page 2 has no text), `limit-2`, `silent-2` and `error-2` (raise `PageFailed` with the three causes below), `gpu-2` (raises `EngineUnavailable`), `abort-2` (`os.abort()`), `short` (leaves out the last page).
- [ ] **Step 2: Write the failing tests,** all through `create_app` with that worker as `extractor_argv`, the throwaway engine and its preset, and generated PDFs of three pages:
  - each of `limit-2`, `silent-2`, `error-2` fails the file with a cause that starts with `page 2: ` and has no "parser failed:" before it; the extraction cache holds nothing of the file, and a search finds none of its words (item 4);
  - `empty-2` is indexed, and the words of page 3 are cited on page 3;
  - `gpu-2` and `abort-2` on a file that was indexed before as `ok`: the outcome is failed, the earlier passages are still there (item 5), and the cause names the engine. For `abort-2` it is "Throwaway stopped while reading page 2, probably because the GPU failed or ran out of memory". The next file of the same run is indexed;
  - `short` fails; a `.pdf` that isn't one fails with a cause that starts with "parser failed" and holds "PDFium: Data format error", as `tests/integration/test_file_causes.py` expects of Docling, and a password-protected one starts with "parser failed" and holds no path; a PDF of three pages with `max_pages` 2 fails with today's "too many pages" cause; an image of two frames gives one page, and one above the pixel limit gives today's cause;
  - a `.txt` in the same run is read by Docling's path in the same child.
  - In `tests/integration/test_index_presets.py`, `test_a_third_engine_is_built_and_searched_through_core` (item 9): with `extra_engines` and `extra_presets`, a job on the throwaway preset through Core succeeds and a search returns its passage with the page. The same test reads every `.py` file under `apps`, `packages`, `services/bridge` and `services/sandbox` and finds neither `throwaway` nor `granite`.
- [ ] **Step 3: Watch them fail.**
- [ ] **Step 4: Implement.**
  - `_default_readers` adds `Reader(engine.read_pages, counted=True)` for each engine in `ENGINES`, imported inside the function because `R/engines.py` needs `PageReader` from this module.
  - For a `counted` reader the worker counts the pages itself, with pypdfium2 for a PDF and 1 for an image, refuses more than `_max_pages_cap()` with the message `_docling_batches` prints (move it to one function), and asks for exactly those pages. `_iter_paged_document_pages(expected_pages=...)` then refuses a missing page. So no engine has to know the ceiling.
  - The worker counts with `PdfDocument(path)` and lets its error through, so that the last line of the traceback is PDFium's.
  - `PageFailed` prints its text, cut to its first line, as the last line of stderr and exits with 6; `EngineUnavailable` the same with 4. In the parent, `page_failed` raises `ExtractionFailure` with that text unchanged.
  - In `_exchange`, when the key's adapter isn't Docling and the child died from `SIGABRT` or `SIGKILL`, raise `ModelUnavailable` with the cause above, naming the page after the last one reported. Metal ends the process that way instead of raising. Any other death stays `parser failed`. The single resend of a silent death before the first page stays.
  - `reading_code` in `bench/prepared.py` gains `R/extraction/failures.py`, in a commit of its own (row "Benchmarks").
  - The fallback text for a cause that holds a path, "the extraction model couldn't be loaded — run `groundly models install`", becomes "Granite's model couldn't be loaded" with the engine's title, when an engine read the file.
  - `extractor` in `tests/conftest.py` replaces `SubprocessExtractor` with `(*, argv=None, docling=None)` and would raise on a new argument: accept the new ones, and share a process only when no engine is given.
- [ ] **Step 5: Run and commit.** `uv run --locked pytest tests/rag/test_engine_reading.py tests/rag/test_extract_session.py tests/rag/test_engine.py tests/rag/test_cause_paths.py tests/integration/test_index_presets.py -q -m "not models"`.

---

### Task 7: Optional models, and the refusal of a job

**Files:**
- Modify: `R/models/catalog.py`, `R/models/store.py`, `R/app.py`, `R/pipeline.py`, `R/engines.py`
- Test: `tests/rag/test_engines.py`, `tests/rag/test_store.py`, `tests/integration/test_index_presets.py`, `tests/integration/test_models.py`

**Interfaces:**
- Produces: `ModelSpec.engine_title: str = ""`, set for an optional model; `CannotBuild(Exception)` in `R/engines.py`, answered with 409 and its text as `detail`; `has_nvidia_gpu() -> bool` in `R/engines.py`

- [ ] **Step 1: Write the failing tests.**
  - `test_a_job_is_refused_before_anything_changes` (item 6), through Core with a throwaway engine, on a course that already has a map, questions and an index: once with `cannot_run` giving a cause and the model missing too (the job's error is the platform's cause), once with only the model missing (`Throwaway's model isn't installed`). In both cases `subject.db`'s scan records, the index's files, the map and the questions are unchanged, and the stub fetcher's `calls` folder is empty.
  - `test_everything_but_a_job_works_without_the_engine` (item 6): build the throwaway index, then remove the model and let `cannot_run` give a cause. Search, page read, `submit_tree`, `submit_questions` and export succeed.
  - `test_no_request_fetches_an_optional_model` (item 7): `POST /models/install` for purpose `all` and for an index job, on `default` and on the throwaway preset. The stub fetcher recorded only the required names. `groundly models install` with all required models present prints "all models are installed".
  - `test_an_optional_model_is_listed_only_once_installed`, and `uninstall` removes it.
  - `test_a_model_removed_after_the_check_names_no_command`: the folder goes between `/indexed` and `/index`. The cause names the engine's model and doesn't hold "groundly models install".
  - `test_the_gpu_is_asked_in_a_child_and_never_on_a_mac`: with `sys.platform` set to `darwin` no process starts. Elsewhere the started command is recorded, exit code 0 means yes, 1 means no, and a child that takes longer than 45 seconds raises `CannotBuild("Groundly couldn't check for an NVIDIA GPU within 45 seconds — try again")`. Core waits 60 seconds for this reply.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement.** `ModelStore.path` raises `ModelMissing` with the text "<engine_title>'s model isn't installed" for an optional model. `listing()` leaves out an optional model that isn't installed. `_install` for `all` uses the specs without `engine_title`. In `_indexed`, right after `find`: the engine's `cannot_run()`, then `model_store.path(engine.model)`, each turned into `CannotBuild`. `/index` passes the engine and its model folder to the pipeline and the extractor, and a `ModelMissing` there keeps today's 502 with the new text. `_build` (import) gets no such check. `has_nvidia_gpu` runs `[sys.executable, "-c", "import sys, torch; sys.exit(not torch.cuda.is_available())"]`.
- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_engines.py tests/rag/test_store.py tests/integration/test_index_presets.py tests/integration/test_models.py tests/rag/test_app.py -q`. This is the last commit of the row "Supporting: exchangeable engines".

---

### Task 8: Granite's pins and packaging

**Files:**
- Modify: `R/pins.py`, `R/models/catalog.py`, `services/rag/pyproject.toml`, `pyproject.toml`, `uv.lock`
- Test: `tests/rag/test_store.py`, `tests/rag/test_fetch.py`, `tests/e2e/test_acceptance.py`, `tests/architecture/test_core_imports.py`, `tests/rag/test_granite.py` (new)

**Interfaces:**
- Produces: the model `granite` in `catalog(mlx=...)`, with `engine_title="Granite"`; `cached_granite` fixture in `tests/rag/test_granite.py`

- [ ] **Step 1: Pin the files.** The MLX repository and revision are in Task 1; for transformers it is `ibm-granite/granite-docling-258M` at `cfc93c2fafd4b19bc7ea2f4206d4579d0ab9de6a`. Both hold, by size in bytes:

| File | MLX | transformers |
| --- | --- | --- |
| `added_tokens.json` | 35 | 35 |
| `chat_template.jinja` | 588 | 588 |
| `config.json` | 6873 | 1641 |
| `generation_config.json` | 169 | 169 |
| `merges.txt` | 916646 | 916646 |
| `model.safetensors` | 630696724 | 515093104 |
| `model.safetensors.index.json` | 38105 | none |
| `preprocessor_config.json` | 486 | 486 |
| `processor_config.json` | 68 | 68 |
| `special_tokens_map.json` | 1078 | 812 |
| `tokenizer.json` | 7153329 | 7153134 |
| `tokenizer_config.json` | 17985 | 17774 |
| `vocab.json` | 1612698 | 1612698 |

  The SHA-256 of `model.safetensors` is `b0891fbbf7a634d3e778e2dadb9c972fa1a516eff88cb1b09452ed7f32c962ae` on MLX and `1cdad234deb1cde18ee6a586f849057f19851daf1fedce2e40aff791dbe46f61` on transformers. Work out the others from the files themselves: the MLX ones from Task 1's folder, the transformers ones from a download of only the small files at that revision. Hugging Face's `blobId` of a small file is a git hash, not a SHA-256. `dest` is `ibm-granite--granite-docling-258M-mlx/<file>` and `ibm-granite--granite-docling-258M/<file>`, where Docling looks below `artifacts_path`. `finish` moves the files as `_finish_docling` does.
- [ ] **Step 2: Write the failing tests.** The catalog's `granite` has 13 files on MLX and 12 on transformers, every digest has 64 hex digits, and `groundly models install` still names three models. `tests/rag/test_fetch.py` pins the catalog's names: it gains `granite`, last. `tests/e2e/test_acceptance.py` ensures and copies `cached_models.specs`: it takes only those without `engine_title`, or CI would download Granite and every benchmark home would hold it. `test_core_imports.py`: Core imports neither `mlx_vlm` nor `mineru_vl_utils`; a new test in `tests/rag/test_granite.py` starts `import groundly_rag.app, groundly_rag.engines` in a new process and finds none of `mlx_vlm`, `mineru_vl_utils`, `torch` and `docling` in `sys.modules` (item 8). `test_the_child_can_import_mlx_vlm`, marked `slow` and skipped off Apple Silicon, runs `import mlx_vlm` and `from docling.pipeline.vlm_pipeline import VlmPipeline` in the environment `SubprocessExtractor` gives its child, without weights. The `macos` job runs it.
- [ ] **Step 3: Add the dependency.** `mlx-vlm>=0.7.12,<0.8` in `services/rag/pyproject.toml` with the marker its `mlx` line has. Run `uv lock`. `git diff uv.lock` may only add packages: if a version that was there changes, return `blocked`. Add `mlx_vlm.*` to pyrefly's `ignore-missing-imports`, and `mlx_vlm` to the modules the import contract "Core loads no model" forbids. If `opencv-python` appears in the environment, the override in the root `pyproject.toml` isn't working: fix that, don't accept it.
- [ ] **Step 4: Fetch the model as a benchmark does.** `uv run --locked python -m groundly_rag.models.fetch --engine mlx granite ~/.cache/groundly-tests/optional/models < <(sleep 3600)`: the process ends when its stdin closes. It checks every digest. This folder is apart from `~/.cache/groundly-tests/models` so that tests which list the models still see three. `_prepare_models(home, preset="default")` in `bench/retrieval/run.py`, which `citations-by-text` also calls, copies the model of the preset's engine from there; if it is missing, it runs this fetch first. `bench/accuracy/run.py` takes `docling` and every name in `ENGINES` for `--engine`, gives `_document_key` and `SubprocessExtractor` the engine, its revisions and its model folder, and gets the folder the same way.
- [ ] **Step 5: Run and commit.** `uv sync --locked --all-packages`, then `uv run --locked pytest tests/rag/test_granite.py tests/rag/test_store.py tests/rag/test_fetch.py tests/rag/test_app.py tests/architecture tests/bench -q`. The changes under `bench` are a commit of their own (row "Benchmarks"); the rest is the row "Granite, pins and packaging". Delete Task 1's weights.

---

### Task 9: Granite reads

**Files:**
- Create: `R/extraction/granite.py`
- Modify: `R/engines.py`, `R/presets.py`
- Test: `tests/rag/test_granite.py`, `tests/rag/test_presets.py`

**Interfaces:**
- Consumes: `Engine`, `ENGINES`, `has_nvidia_gpu` (Tasks 5 and 7), `PageFailed`, `EngineUnavailable`, `GROUNDLY_ENGINE_MODEL` (Task 6), the model `granite` (Task 8)
- Produces: `granite.read_pages`, `granite._converter(model: Path)`, the entry `granite` in `ENGINES`, the preset `granite`

- [ ] **Step 1: Write the failing tests,** with `_converter` replaced by a fake whose `convert(path, page_range)` returns results built by hand:
  - on MLX, 8192 tokens or more, or a stop reason `LENGTH`, is `PageFailed`: "page 12: Granite reached its output limit, probably by repeating itself";
  - on transformers, `num_tokens` counts the prompt and the picture too (docling 2.115.0, `hf_transformers_model.py`). There the page is at the limit only when `num_tokens` is 8192 or more **and** the answer's text, encoded again with the model folder's `tokenizer.json`, has at least 95% of 8192 tokens **and** the answer doesn't end with `</doctag`, which a normal end leaves in it: Docling strips the characters of its padding token from the end there, and the last `>` with them. Encoding again can give a few tokens fewer, so 95% alone would also fail a long page that ended normally. An answer of 8,150 tokens again and 9,100 with its prompt fails without `</doctag` at its end and not with it; one of 5,000 and 8,300 never does;
  - no prediction for the page is "page 12: Granite gave no answer"; an exception is "page 12: Granite failed: " and its last line, without a path;
  - an exception that holds `[metal` or `CUDA` in any letter case, or a class named `OutOfMemoryError`, anywhere along `__cause__` and `__context__`, is `EngineUnavailable`: "the GPU failed while Granite read page 12". Docling wraps what a model raises, so the outer message alone doesn't show it;
  - before an answer is checked for text, its tags are removed, and so is an unfinished tag at its end. The fakes for transformers have the cut form: `<doctag></doctag` and a picture alone that ends in `</doctag` are empty pages. An answer whose text, without its tags, is empty is a page without text, also when Docling's document then has no page. An answer that holds text outside its tags, while no item of the document holds any (paragraphs, captions, table cells, page headers and footers), is "page 12: Granite's answer couldn't be read". Test it with untagged text alone, and with a picture and stray text; page 12 keeps its number although Docling's document calls it 1;
  - the converter is called once a page with `(n, n)`, and built once a process;
  - a `_converter` that raises is `EngineUnavailable`: "Granite's model couldn't be loaded: " and the first line of the exception that has text. Docling's own message for a missing model has many lines, and the parent takes only the last: test it with such a message;
  - the cache key of a PDF on `granite` holds the runtime `mlx` or `transformers`, `output_limit` 8192, `render_scale` 2.0 and the model's full revision;
  - on macOS without a working MLX, and elsewhere without an NVIDIA GPU, the refusal is "Granite needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU";
  - `granite` isn't in `/presets`, is there with `all_presets`, has the title "Granite", engine `granite` and the chunker settings of `default`, and `groundly index x --index granite` is refused as today for a preset that isn't offered.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement,** as a port of `git show d4cc0fb:bench/stacks/granite.py`: `DocumentConverter` with `VlmPipeline` for PDF and IMAGE. The options are `GRANITEDOCLING_MLX` on macOS and `GRANITEDOCLING_TRANSFORMERS` elsewhere, with `max_new_tokens=8192`, and `artifacts_path` is the folder in `GROUNDLY_ENGINE_MODEL`. Off a Mac the accelerator device is CUDA, never "auto": Docling's options also allow the CPU. Model libraries are imported inside functions. Load the model with `initialize_pipeline` before the first page, so that a load failure isn't a page's. Turn Docling's `DeprecationWarning` for these options off in the child: the parent takes the last line of stderr as the cause. The version joins the versions of docling and of `mlx-vlm` or `transformers` with `+groundly.1`, read with `importlib.metadata`. `cannot_run` uses `mlx_available()` on macOS and `has_nvidia_gpu()` elsewhere. The preset is `BuiltWith("structural", 1, {"size": 512, "overlap": 64}, engine="granite")` with `offered=False`.
- [ ] **Step 4: The real model.** `test_granite_reads_a_generated_file` in `tests/rag/test_granite.py`, marked `slow` and `models`, skipped when `~/.cache/groundly-tests/optional/models/granite` is missing: a generated PDF of two pages (a heading and a paragraph; a table) and a generated image go through `create_app` with `HashEmbedder` and `all_presets=True`. Words of each part are cited on the right page. The child runs with `HTTPS_PROXY` and `HTTP_PROXY` pointing at a local socket that records connections, and it recorded none (item 3). Run it here, on the Mac, and say in the note that it ran and wasn't skipped.
- [ ] **Step 5: Run and commit.** `uv run --locked pytest tests/rag/test_granite.py tests/rag/test_presets.py tests/rag/test_engines.py tests/rag/test_engine_reading.py tests/integration/test_index_presets.py -q`. This commit is the row "Granite, adapter and registration" and changes only `R/extraction/granite.py`, `R/engines.py`, `R/presets.py` and tests. If anything else has to change, do that first, in a commit of the supporting row.

---

### Task 10: Check it for real, and measure

Everything here runs on this Mac, one measurement at a time. No run of Claude.

**Files:**
- Modify: `docs/v2/baseline.md`

- [ ] **Step 1: Check that `main` is in.** `git fetch origin main`. If `git log --oneline HEAD..origin/main` lists a commit, change nothing and return `blocked`: the delivery takes `main` in, and this task starts again.
- [ ] **Step 2: Collect the accuracy sources.** For each distinct `render_of.sha256` of the 100 rendered rows of `bench/corpus/manifest.json` (63 files), copy the file its `path_hint` names to `<main checkout>/bench/reference/accuracy/<sha256>.pdf`, if its checksum matches. Read nothing else there. If files are missing, look for them by checksum in `bench/reference`; if any is still missing, return `blocked` with the number.
- [ ] **Step 3: First readings.** With `HOMES=<main checkout>/bench/results/homes`: delete `$HOMES/default`, which Task 3 made with older code. Then `uv run --locked python -m bench.retrieval.run --label granite-engine --preset default --home $HOMES/default`, and the same with `--preset granite --home $HOMES/granite`. Granite may need one to two hours. Look for: Groundly starts from a temporary home with the models copied in, both courses are indexed, the result holds the 50 queries, the first reading's time and memory, and the failed files by kind. If more than a quarter of the files fail on `granite`, look for a fault of the adapter before you accept it. Never delete `$HOMES/granite` afterwards: `engine-choice` needs it for its gates.
- [ ] **Step 4: The homes hold.** Run the `granite` command again: it reports only the files that failed before as read, and a digest of `$HOMES/granite` is unchanged (item 15). Run both gates on `default` with `--home $HOMES/default`: both exit 0, and `gate_decisions` against Task 1's files exits 0 for both pairs. The gates on `granite` belong to `engine-choice` and aren't run.
- [ ] **Step 5: Accuracy.** `uv run --locked python -m bench.accuracy.run --sources <main checkout>/bench/reference/accuracy --engine docling --engine granite`.
- [ ] **Step 6: Use it as a student and as a benchmark would.** In a temporary home with the models of `~/.cache/groundly-tests/models` copied in with `cp -Rc`, and a copy of `tests/fixtures/corpus` without `expected.json` as `demo`:
  1. `groundly index demo <folder>` works; `groundly index demo --index granite` is refused, naming the offered presets; `groundly models` lists three models.
  2. Restart with `GROUNDLY_RAG_ALL_PRESETS=1`, on a second course: `groundly index demo2 <folder> --index granite` fails with "Granite's model isn't installed", `groundly indexes demo2` shows no index, and nothing was downloaded.
  3. Copy `granite` into the home's `models/`: the same command succeeds, and `groundly search demo2` cites a PDF page that holds the words. `groundly models` now lists four.
  4. Remove `models/granite`: the search still works, and an index job is refused as in 2.
- [ ] **Step 7: Write `docs/v2/baseline.md`,** a new last section "v2: a second engine (`granite-engine`)": machine, commit, package versions, settings and model revisions; the trial of Task 1 for both models; per engine and language the accuracy measures, the difference with its interval, failed pages and pages at the limit; the 50 queries on `default` and `granite`; time and peak memory of the first reading of `apd` and of `passc`; failed files by kind. It says that the accuracy pages are pictures, so that it compares Docling's OCR and not its copying of digital text, that they are clean, and that nothing is said about scans, photos or handwriting. Counts and scores only.
- [ ] **Step 8: Keep the raw results.** Copy this card's new files of `bench/results/` to the main checkout's with `cp -n`. Stop the server you started and delete the temporary homes. `git status` shows only the baseline. Commit.

---

### Task 11: The documents say it is built

**Files:**
- Modify: `.claude/rules/architecture.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (section 7), `docs/superpowers/specs/2026-12-27-v2-extraction-design.md` (the table of "Proving the extension", and the three decisions), `docs/v2/architecture-map.md`, `README.md`

- [ ] **Step 1: The rule** (item 33), under "Compute and storage" in `.claude/rules/architecture.md`: "From `granite-engine`, a build preset names the engine that reads PDFs and images; every other file is read by docling. A page an engine doesn't finish fails its file. An engine's model is optional: it is fetched only when asked for by name, never by `groundly models install` or an index job."
- [ ] **Step 2: Section 7 of the architecture spec, in the same commit.** Take `granite-engine` out of 5d's row and leave the row's other two cards, with its text describing only them. Add to "Merged from Phase 5", after `index-presets`: `` [`granite-engine`](2026-12-27-v2-extraction-design.md) ``, "Read a course with a second engine", "Made the engine that reads PDFs and images part of a preset, added Granite-Docling with an optional model for benchmarks only, refused a job whose engine can't run, and measured accuracy, search, time and memory against docling." Check `docs/v2/parity.md` for a pending row that names this card. None did when this plan was written; say so in the commit.
- [ ] **Step 3: `docs/v2/architecture-map.md`.** The row "OCR extensions, experimental semantic chunker" splits: the engine table and Granite are built, MinerU and the semantic chunker stay planned. The roadmap row 5d keeps `mineru-engine` and `engine-choice`.
- [ ] **Step 4: `README.md`,** in the section on NVIDIA GPUs: Granite can also run on an NVIDIA GPU, that path is untested, and Granite isn't offered to students yet.
- [ ] **Step 5: The evidence table.** Fill in the rows "Benchmarks, counted apart", "Supporting: exchangeable engines", "Granite, adapter and registration", "Granite, pins and packaging" and "Tests of each row, and later fixes" from `git show --numstat` of the commits, product code apart from tests, `uv.lock` named apart. Later fixes from the review are added by whoever makes them.
- [ ] **Step 6: The spec.** Add the three decisions under "Paul's part" to the Extraction spec, where it speaks of the question gate benchmark, of what counts as read, and in item 20, each marked `granite-engine`. The second one holds for any engine.
- [ ] **Step 7: Check and commit.** `uv run --locked pytest tests/architecture -q` passes, and every link you added opens a file that exists.
