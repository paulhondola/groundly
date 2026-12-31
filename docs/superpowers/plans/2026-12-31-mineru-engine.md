# `mineru-engine` — Read PDFs and images with MinerU2.5 Implementation Plan

> **For agentic workers:** steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time, test first.

**Goal:** With `groundly[research]` installed, MinerU2.5 reads PDFs and images through the same pipeline and benchmarks as Granite. Without it, a job on `mineru` fails with its cause. The diff shows what one more engine costs.

**Architecture:** One adapter module, one entry in RAG's table of engines, one preset that isn't offered, one optional model in the catalog, and one extra. The shared pipeline and Core don't change. The benchmarks need one small fix, because they recognize causes by Granite's name.

**Tech Stack:** Python ≥3.11 and <3.15, uv, docling 2.115.0, pypdfium2, MLX or transformers, pytest. One new dependency, behind the extra only: `mineru-vl-utils` 2.1.2.

**Spec:** [Extraction design](../specs/2026-12-27-v2-extraction-design.md), the parts marked `mineru-engine`: Must items 11 to 14 and 19

**Card:** mineru-engine, #111

**Rule files changed:** `.github/workflows/ci.yml`

**Shared code:** none

**Lands after:** none

**Approved runs:** none. No task starts a live agent. Approving this plan approves one download from Hugging Face in Task 2: MinerU's weights, 2.33 GB, into `~/.cache/groundly-tests/optional`.

**Removed guards and accepted limits:**

- No guard, refusal or check is removed or weakened.
- **A repeating block may reach the time limit before the output limit.** The trial of `granite-engine` gives 236 to 301 seconds for 8,192 tokens, worked out from a whole page's speed; the limit is 300 seconds per page. The file still fails, but then the cause is "extraction timed out — no page finished within 300s" and names no page. Item 38 (Later) covers it. A very dense page can time out the same way.
- **The 95% rule is a heuristic:** 7,783 tokens or more in one raw reply count as cut. A complete reply of that length would fail its file.
- **Text inside a block that MinerU calls an image or a chart isn't read.** Its library skips those by default, as in v1. A page that is one such block is an empty page.
- **A single lost block isn't noticed** if the rest of the page has text: a block whose reply is blank, and a box that the library skips because of its coordinates or its type. A page that loses all its text that way fails its file, and so does a page that loses a table.
- **Reading is slow:** 7.6 to 9.7 seconds for one simple page in the trial, so about 2.5 to 4 hours for the 1,191 PDF pages of the two reference courses (an estimate).
- **MinerU sometimes writes ş and ţ with a cedilla** instead of ș and ț (one heading in the trial). The text is stored as the model wrote it. The accuracy benchmark treats both as equal.

**Paul's part:**

- After the merge: item 41, MinerU on an NVIDIA GPU on Colab, with generated pages only. *Access:* it needs a Google sign-in. Until then `README.md` calls that path untested.
- Nothing is due before the merge. The accuracy pages were released on 27 December 2026 for reading on this Mac only, and that covers this card.

## Global Constraints

- Work from the repository root on `feat/mineru-engine`. "Item N" is the spec's numbered acceptance item. `R/` is `services/rag/src/groundly_rag/`.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. Whatever needs MinerU's library runs through `uv run --locked --all-packages --extra research`. `uv sync --locked --all-packages` takes the extra out again.
- Never use the `mineru` package or the `MinerU2.5-2509-1.2B` weights.
- No version already in `uv.lock` may change.
- **The claim:** product code changes only in `R/extraction/mineru.py`, `R/engines.py`, `R/presets.py`, `R/pins.py`, `R/models/catalog.py` and packaging. If something else in `services/rag`, `apps` or `packages` has to change, make that change in a commit of its own, note where and why, and Task 5 records that the claim failed (item 14).
- Never edit `R/extraction/extract_worker.py`, `formats.py`, `failures.py`, `granite.py`, `R/document.py` or `R/document_io.py` for convenience: a change there also makes the saved home of Granite old, which `engine-choice` needs.
- **The order and content of the commits are a result.** Never squash, and never mix two of these in one commit: benchmarks (Task 1), pins and packaging (Task 2), adapter and registration (Task 3), documents (Tasks 4 and 5). A later fix is a commit of its own whose message names the row it belongs to.
- No commit offers `mineru`: its preset stays `offered=False`.
- Edit neither the Extraction spec nor the architecture spec.
- Never open, read or write `~/.groundly`. Never stop a server or process you did not start. Checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Course text, file names, paths, queries and topic titles never go into a commit, a log you quote, a note or a document. Counts, scores, times, settings and hardware may. Never commit `bench/reference/` or `bench/results/`.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Each task ends green on the tests it names, and on `uv run --locked --all-packages ruff check src apps packages services tests bench`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- If `tests/architecture/test_ci_table.py` fails on a new path or import, extend `tooling/ci_jobs.py` as it says.
- Later, not here: items 38 and 39 (real scans and photos). Item 39 goes into the card's `later` issue when its PR opens.

## Decisions

- **The document is built directly,** not through Markdown as v1 did. Markdown would change characters of the text, and a `|` in a cell needs no trick this way. Docling's own HTML reader turns a table into cells, merged cells included.
- **Limits are counted on the model's raw replies.** The library rewrites them afterwards: a table becomes HTML, and pictures in it become long data URIs, so counting its result would report false limits and miss real ones. The reply that lists the blocks is counted too, because a cut list loses blocks.
- **Only `header`, `footer` and `page_number` blocks are left out,** as the spec lists. v1 also dropped `aside_text`; here it is kept as text.
- **The library's log is turned off.** It writes raw replies to stderr, and the last line there can become a file's cause, which Core stores.
- **On an NVIDIA GPU the model is loaded onto CUDA by name.** The library's default is "auto", which can use the CPU.
- **`mineru.py` imports `_cause` and `_lines` from `granite.py`.** They only word causes, so a change to them can't change stored text.

## Review Focus

1. A reply list that is cut or can't be parsed must never end as a blank page (Task 3).
2. A lost table must fail its page, also when the rest of the page has text (Task 3).
3. Without the extra, nothing may ask for the engine's version, which would raise: the refusal comes first (Task 3).
4. No course text on the child's stderr (Task 3).
5. The macOS job of CI installs the extra, and every other job shows the plain install (Task 2).

---

### Task 1: The benchmarks recognize any engine's causes

**Files:**
- Modify: `bench/prepared.py` (`KINDS`)
- Test: `tests/bench/test_prepared.py`

**Interfaces:**
- Produces: `failure_kinds(causes)` unchanged in signature; it no longer depends on an engine's title

- [ ] **Step 1: Write the failing test.** Parametrize `test_kinds_of_causes_hold_no_name` over the titles `Granite` and `MinerU`, putting the title where each cause says Granite today. The expected kinds stay the same. Add the cause `parser failed: x` to its first list: it counts as `other`, so `other` becomes 2.
- [ ] **Step 2: Watch it fail.** `uv run --locked pytest tests/bench/test_prepared.py -q -k kinds`. The `MinerU` case fails, because its causes count as `other`.
- [ ] **Step 3: Implement.** In `KINDS`, replace the entries that hold "Granite" by these parts: `'s model isn't installed`, `'s model couldn't be loaded` and ` stopped while reading page` (all `computer`), and ` failed:` (`error`). Put `("parser failed:", "other")` before ` failed:`. The first match still wins; the other entries stay.
- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/bench/test_prepared.py tests/bench/test_accuracy.py -q`. Commit: `test(bench): recognize any engine's causes`.

---

### Task 2: MinerU's pins and packaging

**Files:**
- Modify: `R/pins.py`, `R/models/catalog.py`, `services/rag/pyproject.toml`, `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `tooling/ci_jobs.py`
- Create: `tests/rag/test_mineru.py`, `tests/architecture/test_research_extra.py`
- Test: `tests/rag/test_fetch.py`, `tests/architecture/test_ci_matrix.py`

**Interfaces:**
- Produces: `MINERU_MODEL`, `MINERU_REVISION` in `R/pins.py`; the model `mineru` in `catalog(mlx=...)`, with `engine_title="MinerU"`; the extra `research` of `groundly` and of `groundly-rag`; the fixture `cached_mineru` in `tests/rag/test_mineru.py`

- [ ] **Step 1: Write the failing tests.**
  - `tests/rag/test_fetch.py`: `test_the_catalog_pins_full_commits_and_hashes` expects `mineru` last. New `test_mineru_is_optional_and_the_same_on_both_runtimes`: for `mlx` true and false, `catalog(mlx=mlx)["mineru"]` has `engine_title` "MinerU", `form` "", `scratch` 0 and the same 11 files; every repository is `opendatalab/MinerU2.5-Pro-2605-1.2B`; `finish` leaves each file under its own name directly in the model's folder.
  - `tests/architecture/test_research_extra.py`: run `uv export --frozen --offline --no-dev --no-hashes --no-emit-workspace` as a list, without and with `--extra research`, from the root, and compare the sets of package names. `test_a_plain_install_has_no_mineru`: the first set holds neither `mineru-vl-utils` nor `mineru`. `test_the_extra_adds_only_its_own_packages`: the second set is the first plus exactly `mineru-vl-utils`, `aiofiles`, `httpx-retries`, `loguru` and `win32-setctime` (Windows only), so it has no `mineru` either (item 12).
  - `tests/architecture/test_ci_matrix.py`, `test_the_macos_job_installs_the_extra`: the block of `macos` holds `uv sync --locked --extra research` and `uv run --locked --extra research pytest`, and no other job's block holds `--extra`.
  - `tests/rag/test_mineru.py`, `test_the_child_can_import_mineru`: a copy of `test_the_child_can_import_mlx_vlm` in `tests/rag/test_granite.py`, `slow` and skipped off Apple Silicon, whose child runs `import mlx_vlm; from mineru_vl_utils import MinerUClient`. It is also skipped when `importlib.util.find_spec("mineru_vl_utils")` is None. The fixture `cached_mineru` follows `cached_granite` with the name `mineru`.
- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_fetch.py tests/architecture/test_research_extra.py tests/architecture/test_ci_matrix.py -q --continue-on-collection-errors`.
- [ ] **Step 3: Pin the model.** Repository `opendatalab/MinerU2.5-Pro-2605-1.2B`, revision `08aaea840498d49ce16247b6263196cf02814885`. `dest` is the file's own name, and `finish` is `partial(_move_files, <files>)`. The files:

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `added_tokens.json` | 800 | `14155f41a9e51bee8ee7e5ff1b458418928d9ea86822ea5e98ae7bbdf1912ec8` |
| `chat_template.jinja` | 1017 | `a0bc6f6fc7a29a80017a433e8f03a1cc1236e838a944a2d034295a60c4f2fddb` |
| `config.json` | 2871 | `f91cad3c52a3d8f1d420b51459455b27d792db28bf5d1d08097ae96bf1c44730` |
| `generation_config.json` | 215 | `405a603af8aed51b82ef71a5e16e7c053d11576fdc2db3c168d32bac2fd75f0d` |
| `merges.txt` | 1671853 | `8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5` |
| `model.safetensors` | 2312126640 | `abf8681ca63b8dec7b67de257af47b821f179442f72998d0696ae2ed9232a5f0` |
| `preprocessor_config.json` | 316 | `7070ae84a684ce2eb8d239c2cb38ff848085075784b213ea28a5ef5b3cdb445f` |
| `special_tokens_map.json` | 919 | `badbadb9452d98337219d280879a65eafe224d661a0216114c7cbd3e40ff4984` |
| `tokenizer.json` | 11423550 | `dceac5fc54a795ee7570d17902b47bd05412dc2afa62bdf325c3f97fcb5b87fe` |
| `tokenizer_config.json` | 6596 | `d762430b9c668b5c3ad95e26626e3982d5b2a59c18ff214d621d1de4318ff376` |
| `vocab.json` | 2776833 | `ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910` |

- [ ] **Step 4: Add the extra.** In `services/rag/pyproject.toml`: `[project.optional-dependencies]` with `research = ["mineru-vl-utils[transformers]==2.1.2"]`; `mlx-vlm` is already a dependency on a Mac. In the root `pyproject.toml`: `research = ["groundly-rag[research]==2.0.0.dev0"]`. Run `uv lock`. `git diff uv.lock` may only add the five packages of Step 1 and the extras' own lines (checked with uv 0.14.0 on `d55c41c2`). If a locked version changes, return `blocked`.
- [ ] **Step 5: Keep the checks honest.** In the root `pyproject.toml`, add `mineru_vl_utils.*` and `loguru` to pyrefly's `ignore-missing-imports`, and `mineru_vl_utils` to the modules that the import contract "Core loads no model" forbids.
- [ ] **Step 6: CI.** In the job `macos` of `ci.yml`, change `uv sync --locked` to `uv sync --locked --extra research`, and `uv run --locked pytest` to `uv run --locked --extra research pytest`. Its marks stay, and no job is added: `test_the_macos_jobs_share_out_every_slow_test` allows one pytest command there. In `tooling/ci_jobs.py`, add `tests/rag/test_mineru.py` beside `tests/rag/test_granite.py` in `macos` and `macos-models`.
- [ ] **Step 7: Fetch the model as a benchmark does.** `uv run --locked python -m groundly_rag.models.fetch --engine mlx mineru ~/.cache/groundly-tests/optional/models < <(sleep 3600)`. It checks every digest.
- [ ] **Step 8: Run and commit.** `uv run --locked --all-packages --extra research pytest tests/rag/test_mineru.py tests/rag/test_fetch.py tests/rag/test_store.py tests/architecture -q`: the child test ran and wasn't skipped. Commit: `feat(rag): pin MinerU2.5 and add groundly[research]`.

---

### Task 3: MinerU reads

**Files:**
- Create: `R/extraction/mineru.py`, `tests/rag/mineru_worker.py`
- Modify: `R/engines.py`, `R/presets.py`
- Test: `tests/rag/test_mineru.py`, `tests/rag/test_presets.py`, `tests/integration/test_index_presets.py`; `tooling/ci_jobs.py` if its test asks for the worker file

**Interfaces:**
- Consumes: the model `mineru` (Task 2); `Engine`, `has_nvidia_gpu`, `mlx_available` in `R/engines.py`; `PageFailed(page, cause)`, `EngineUnavailable(cause)` and `gpu_failed(error)` from `R/extraction/failures.py`; `_cause(error)` and `_lines(error)` from `R/extraction/granite.py`; the environment variable `GROUNDLY_ENGINE_MODEL`
- Produces, in `R/extraction/mineru.py`: `MAX_TOKENS = 8192`, `SCALE = 2.0`, `version() -> str`, `settings() -> dict[str, str | int | float]`, `read_pages(path, pages, ocr_lang)` in the form of `PageReader`, `_runtime() -> str` as Granite's, `_client(model: Path)` (cached for the process), and `_Answers`; the entry `mineru` in `ENGINES`; the preset `mineru`

`_Answers(inner)` stands in for the library's inner client, `MinerUClient(...).client`. `predict(*args)` and `batch_predict(*args)` pass on to `inner` and keep every raw reply, in order, in the list `texts`; the first reply of a page is the layout. `tokens(text)` is the length of `inner.processor.tokenizer.encode(text, add_special_tokens=False)`. `_client` returns the outer client with its `client` replaced by one.

**What a page becomes.** `texts` is emptied before each page. After `two_step_extract(image)` returned `blocks`, in this order; a *mark* is `<|…|>`, or one of `<fcel>`, `<ecel>`, `<lcel>`, `<ucel>`, `<xcel>`, `<nl>`:

1. Any raw reply, the layout included, of `0.95 * MAX_TOKENS` tokens or more: `PageFailed(n, "MinerU reached its output limit, probably by repeating itself")`.
2. No raw reply at all, or block replies that are all blank although the layout asked for them: `PageFailed(n, "MinerU gave no answer")`.
3. The layout holds text once its marks are removed, but there is no block and no block reply: `PageFailed(n, "MinerU's answer couldn't be read")`.
4. Each block with text goes into a `DoclingDocument` in reading order:

| Block type | Item |
| --- | --- |
| `header`, `footer`, `page_number` | none |
| `doc_title` | title |
| `title`, `paragraph_title` | heading, level 1 |
| `table` | the first table that Docling's `DocumentConverter`, for HTML only and cached for the process, finds in the block's text |
| `equation` | text labelled formula |
| `code`, `algorithm` | code |
| every other type | text |

   A `table` block in which Docling finds no table, or without content: the cause of 3, unless its content is blank and a raw reply is `[Non-Text]`. When the library can't convert a table, it hands on either nothing or the raw marks, which must not be indexed. A table of empty cells still arrives as HTML and is no failure.
5. The document holds no text, but a block reply, without its marks, holds text that is neither `[Non-Text]` nor the text of a left-out block: the cause of 3.
6. Otherwise the document, which may be empty. An empty layout reply, only pictures, only left-out blocks or a table of empty cells is an empty page.

The items carry no provenance: the extraction worker then gives them the page number that `read_pages` yields.

- [ ] **Step 1: Write the adapter's failing tests** in `tests/rag/test_mineru.py`. They need neither the extra nor the weights: a fixture replaces `mineru._client` by a fake outer client that has `client = _Answers(<fake inner>)`. Its `two_step_extract(image)` asserts `image.mode == "RGB"`, sends the given layout and block replies through `client.predict` and `client.batch_predict`, and returns the given blocks as dicts, or raises. Its tokenizer splits at spaces.
  - `test_one_block_at_the_output_limit_fails_the_page`: three block replies, the second of 7,783 words, on page 12: "page 12: MinerU reached its output limit, probably by repeating itself". With 7,782 words the page is read. A layout reply of 7,783 words fails the same way. A table block whose HTML has 9,000 words, but whose raw reply has 10, is read.
  - `test_a_page_without_an_answer_fails`: a layout with two boxes and the replies `""` and `" "` give "page 12: MinerU gave no answer".
  - `test_an_answer_that_cant_be_read_fails`, all with "page 12: MinerU's answer couldn't be read": a layout of stray words without a block; a table whose content is `""` while its raw reply holds a word, beside a paragraph; a table block that still holds `<fcel>word<nl>`, beside a paragraph; a text block whose content is `""` while its raw reply holds a word, beside only a header.
  - `test_an_answer_without_text_is_an_empty_page`: an empty layout; only an `image` block with content None; only a `header`; a reply `[Non-Text]` whose block the library dropped, and one whose table has no content; a table of the raw reply `<ecel><ecel><nl>`. Each gives page 12 without blocks through `_iter_paged_document_pages(expected_pages=[12])`.
  - `test_a_table_becomes_rows_and_cells` (item 13): `<table><tr><td>alpha</td><td>beta | gamma</td></tr><tr><td>1 &lt; 2</td><td>*d*</td></tr></table>` gives one block of kind `table` with the text `alpha\tbeta | gamma\n1 < 2\t*d*`. With `<td rowspan="2">A</td><td>b</td>` over `<td>c</td>`, the text is `A\tb\n\tc`.
  - `test_headers_footers_and_page_numbers_are_left_out` (item 13): of a header, a title, an `aside_text`, a paragraph, a footer and a page number, the title is a `heading`, the aside and the paragraph follow under it, and nothing else is there.
  - `test_text_is_kept_as_written`: a paragraph `1. #a_b* | <c>` and a code block of two lines come back character for character.
  - `test_pages_keep_their_numbers`: pages 2 and 3 of a PDF made with `tests.presets.write_pdf` are asked one by one, and yield 2 and 3. The picture given to the client is twice the page's size. A grey PNG is page 1.
  - `test_an_exception_fails_the_page`: `ValueError("first\nthe answer broke off")` gives "page 12: MinerU failed: the answer broke off"; one whose last line holds a path gives "page 12: MinerU failed: ValueError".
  - `test_a_failure_of_the_gpu_is_not_the_pages` (item 5): `[METAL]`, a wrapped CUDA error and an `OutOfMemoryError` give `EngineUnavailable("the GPU failed while MinerU read page 12")`.
  - `test_a_model_that_wont_load_is_not_the_files_fault` (item 5): a `_client` that raises, and a missing `GROUNDLY_ENGINE_MODEL`, give `EngineUnavailable` starting with "MinerU's model couldn't be loaded: ". For an error of several lines, the first one follows.
- [ ] **Step 2: Write the registration's failing tests.**
  - `test_the_cache_key_names_what_changes_minerus_output` (item 2), with `_runtime` and `metadata.version` replaced as in Granite's test: for a `.pdf` and a `.png`, adapter `mineru`, version `docling-1+mineru-vl-utils-1+mlx-vlm-1+groundly.1` on MLX and `…+transformers-1+groundly.1` elsewhere, model revisions `{MINERU_MODEL: MINERU_REVISION}`, and settings that hold `runtime`, `output_limit` 8192 and `render_scale` 2.0. The digest differs from Granite's and from Docling's. For a `.docx`, the key equals Docling's.
  - `test_where_mineru_runs`, parametrized as `test_where_granite_runs`, with `engines.find_spec` replaced: without a GPU the cause is "MinerU needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU", also when the extra is missing; with a GPU but no extra it is "MinerU isn't part of this install — install `groundly[research]`"; with both it is None.
  - `test_a_job_is_refused_with_the_first_cause` (items 6 and 12): `create_app(all_presets=True)` with an empty home. `POST /indexed` for `mineru` answers 409 with the platform's cause, then the extra's, then "MinerU's model isn't installed", as each one is put right. `metadata.version` raises throughout, which shows that nothing asks for the version. `/indexed` for `default` answers 200 each time.
  - `test_minerus_preset_is_not_offered`: title "MinerU", engine `mineru`, the chunker, version and settings of `default`, `offered` False; without `all_presets`, `/indexed` answers 409 with "the preset `mineru` isn't offered — use one of: default, fixed".
  - In `tests/rag/test_presets.py`, `test_both_presets_are_pinned` and `test_the_presets_keep_their_chunkers` gain `mineru`, last. In `tests/integration/test_index_presets.py`, the scan at the end of `test_a_third_engine_is_built_and_searched_through_core` also refuses `mineru` in the text of `apps`, `packages`, `services/bridge` and `services/sandbox`.
- [ ] **Step 3: Write the failing tests through the real child.** `tests/rag/mineru_worker.py` replaces `mineru._client` by a fake whose behavior is its first argument (`ok`, `limit-2`, `silent-2`, `error-2`, `empty-2`, `gpu-2`), counted by the pages it was asked for, and calls `serve_stdio()` without readers, so the child finds `mineru` in the product's own table. The tests use it as `extractor_argv` of `create_app(all_presets=True)`, with a stubbed model folder and `monkeypatch.setitem(ENGINES, "mineru", replace(..., cannot_run=lambda: None, version=lambda: "test"))`, on a three-page PDF from `write_pdf` with `MARK` on each page.
  - `test_a_page_that_isnt_finished_keeps_its_file_out` (items 4 and 11): `limit-2`, `silent-2` and `error-2` fail the file with a cause that starts with "page 2: MinerU ". The extraction cache holds nothing of it, and a search finds none of its words.
  - `test_an_empty_page_keeps_the_numbers_after_it`: with `empty-2`, the words of page 3 are cited on page 3.
  - `test_the_earlier_passages_stay_when_the_gpu_fails` (item 5): after a run with `ok`, the changed file under `gpu-2` ends failed, the cause names the GPU, and a search still finds the earlier words.
  - `test_nothing_but_a_job_needs_mineru` (item 6): a second app on the home of the index built with `ok`, whose engine's `cannot_run` gives a cause and whose model folder is gone. `/search`, `/page`, `/passages` and `/transfer/export` answer 200, and `/indexed` answers 409.
- [ ] **Step 4: Write the contract test with the real library.** `test_the_library_is_used_as_it_is`, `slow`, skipped off Apple Silicon and without the extra, so that the macOS job of CI runs it. A child process replaces `mineru_vl_utils.mlx_compat.load_mlx_model` by a stub that returns a model with `config.text_config.max_position_embeddings` and a processor, and calls `mineru._client(folder)` twice. It asserts: the same object, loaded once from that folder; `max_new_tokens` is 8192 for every entry of the client's sampling parameters; `client.client` is an `_Answers`. Then it replaces the inner client's two methods by fixed replies, one layout with a table's box and the reply `<fcel>alpha<fcel>beta<nl>`, and reads one page: one table of two cells. Last, `client.helper.parse_layout_output("secret words")` runs. The parent asserts exit code 0 and that `secret` isn't in the child's stderr.
- [ ] **Step 5: Watch them fail.** `uv run --locked --all-packages --extra research pytest tests/rag/test_mineru.py tests/rag/test_presets.py tests/integration/test_index_presets.py -q --continue-on-collection-errors`.
- [ ] **Step 6: Implement the adapter** as a port of `git show d4cc0fb:bench/stacks/mineru.py` with the decisions above.
  - Import model libraries and `loguru` inside functions only.
  - `_client` calls `loguru.logger.disable("mineru_vl_utils")` before the library reads a page. It takes the sampling parameters from the public `mineru_vl_utils.mineru_client.DEFAULT_SAMPLING_PARAMS`, each with `dataclasses.replace(..., max_new_tokens=MAX_TOKENS)`, and passes `use_tqdm=False`.
  - On MLX: `MinerUClient(backend="mlx-engine", model_path=str(model), ...)`. Elsewhere: `backend="transformers"` with `model=load_transformers_model(model, device_map="cuda")` and `processor=load_transformers_processor(model)`, both from `mineru_vl_utils.transformers_loading`.
  - `read_pages` builds the client before the first page, as Granite's does. It renders a PDF page with pypdfium2 at `SCALE` and converts it to RGB, and opens an image with Pillow and converts it to RGB. Rendering and reading are inside the same `try`, so a broken page is that page's failure. It closes the page and the document.
  - `version()` joins the versions of `docling`, `mineru-vl-utils` and `mlx-vlm` or `transformers` with `+`, and ends in `+groundly.1`.
- [ ] **Step 7: Register it.** In `R/engines.py`, add the entry `mineru` with the title "MinerU", `model="mineru"` and its `cannot_run`: first the platform, checked as Granite's, then `find_spec("mineru_vl_utils") is None`, which imports nothing. The shared code checks the model third. In `R/presets.py`, add the preset last: `BuiltWith("structural", 1, {"size": 512, "overlap": 64}, engine="mineru")`, `offered=False`.
- [ ] **Step 8: The real model** (items 3 and 11). Add `test_mineru_reads_a_generated_file`, marked `slow` and `models`, skipped without the extra or `cached_mineru`. Move the body of `test_granite_reads_a_generated_file`, with its page drawing and recording proxy, to a helper in a new `tests/rag/real_engine.py`, which both tests call with the engine's name and model folder. Import it as `tests.rag.real_engine`. Its table gains a cell `seven | eight` for both engines only if Granite's test still passes; otherwise only for MinerU. It asserts what Granite's asserts today: the right page on every passage, one table with its rows and cells, no connection at the proxy; and that no passage holds `<|`. Run both here on the Mac, and say in the note that they ran and weren't skipped.
- [ ] **Step 9: Run and commit.** The command of Step 5 plus `tests/rag/test_granite.py tests/rag/test_engines.py tests/rag/test_engine_reading.py tests/architecture`. Then `uv sync --locked --all-packages` and the same tests without `--extra research`: they pass, and only the three tests that need the library are skipped: the child's import, the contract test and the real model. Run pyrefly and the import contracts in this plain install too, because CI has no extra there. Commit: `feat(rag): read PDFs and images with MinerU2.5`. `git show --stat` lists only `R/extraction/mineru.py`, `R/engines.py`, `R/presets.py`, tests and perhaps `tooling/ci_jobs.py`.

---

### Task 4: Check it for real, and measure

Everything runs on this Mac, one measurement at a time, on AC power. No live agent.

**Surfaces:** benchmark

**Files:**
- Modify: `docs/v2/baseline.md`

- [ ] **Step 1: Prepare.** `git fetch origin main`. If `git log --oneline HEAD..origin/main -- services/rag apps/server packages uv.lock bench` lists a commit, return `blocked`: the delivery takes `main` in first. `pgrep -fl "bench\.|groundly index|groundly_rag"` must be empty before each measurement; if it isn't, wait, and return `blocked` after an hour.
- [ ] **Step 2: A plain install, as a student has it** (item 12). `uv sync --locked --all-packages`. In a temporary home with the models of `~/.cache/groundly-tests/models` copied in, and a copy of `tests/fixtures/corpus` without `expected.json`:
  1. `groundly start`, `groundly index demo <folder>` and `groundly search demo <words>` work. `groundly index demo --index mineru` is refused, naming the offered presets.
  2. Restart with `GROUNDLY_RAG_ALL_PRESETS=1`: `groundly index demo2 <folder> --index mineru` fails with "MinerU isn't part of this install — install `groundly[research]`". `groundly indexes demo2` shows no index, and `models/` is unchanged.
- [ ] **Step 3: With the extra.** `uv sync --locked --all-packages --extra research`, and start again with the variable:
  1. The same index command fails with "MinerU's model isn't installed", and nothing was downloaded.
  2. Copy `mineru` from `~/.cache/groundly-tests/optional/models` into the home's `models/`: the command succeeds, and `groundly search demo2` cites a PDF page that holds the words.
  3. Remove `models/mineru`: the search still works, and an index job is refused as in 1.
  4. Stop the server you started, and delete the home.
- [ ] **Step 4: First readings** (item 19). RAG and Core changed since Granite's measurements, so Docling is measured again. `HOMES=<main checkout>/bench/results/homes`. Never touch `$HOMES/granite` or `$HOMES/default`. Run one after the other:

  ```sh
  uv run --locked --all-packages --extra research python -m bench.retrieval.run --label mineru-engine --preset default --home $HOMES/default-mineru-engine
  uv run --locked --all-packages --extra research python -m bench.retrieval.run --label mineru-engine --preset mineru --home $HOMES/mineru
  ```

  The second may take over three hours, longer than a background command may run: start it detached with `nohup caffeinate -is … > <scratch log> 2>&1 &` and look at it from time to time. If more than a quarter of the files fail on `mineru`, look for a fault of the adapter before you accept it. After a fix in `mineru.py`, delete only `$HOMES/mineru` and read again. Keep `$HOMES/mineru` afterwards: `engine-choice` needs it. The gates on `mineru` belong to that card and aren't run.
- [ ] **Step 5: Accuracy** (item 19). `uv run --locked --all-packages --extra research python -m bench.accuracy.run --sources <main checkout>/bench/reference/accuracy --engine docling --engine mineru`.
- [ ] **Step 6: Write `docs/v2/baseline.md`,** a new last section "v2: a third engine (`mineru-engine`)", in the form of Granite's: machine, commit, package versions, settings and model revision; accuracy per language with the difference to Docling and its interval, failed pages, pages at the limit, empty pages, median seconds and peak memory; the 50 queries on `default` and `mineru`; time and peak memory of the first reading of `apd` and `passc`; failed files by kind, with `timeout` named apart from `output limit`. It says that Docling was measured again in the same session, that Granite's figures come from an earlier one and its times aren't compared with these, that the accuracy pages are clean pictures, and that nothing is said about scans, photos or handwriting. Counts and scores only.
- [ ] **Step 7: Keep the raw results and commit.** Copy this card's new files of `bench/results/` to the main checkout's with `cp -n`. `git status` shows only the baseline. Commit: `docs: measure MinerU beside Docling`.

---

### Task 5: What one more engine cost

**Files:**
- Modify: `docs/v2/engine-costs.md`, `docs/v2/architecture-map.md`, `README.md`

- [ ] **Step 1: The cost table** (item 14). In `docs/v2/engine-costs.md`, fill in "Extension: MinerU, adapter and registration" and "Extension: MinerU, pins and packaging" from `git show --numstat` of the commits, counted like Granite's rows: product code only, `uv.lock`, `ci.yml` and `tooling/ci_jobs.py` named apart. Add Task 1's commit to "Benchmarks, counted apart", and MinerU's tests to the last row. Granite's figures stay. Whoever makes a later fix adds it to that row.
- [ ] **Step 2: The verdict,** below the table. Run `git fetch origin main`, then compare `git diff --name-only origin/main...HEAD` with the claim. If product code changed only in the adapter, its registration, its pins and its packaging, say that the claim held for `mineru-engine`, and that a later fix elsewhere would end that. Otherwise say that it failed, and name each file and why. Say that the benchmarks needed one fix, because they recognized causes by Granite's name. Change the introduction: only `engine-choice` still has rows to fill in.
- [ ] **Step 3: `docs/v2/architecture-map.md`.** In the RAG table, a row "MinerU2.5 adapter behind `groundly[research]`, for benchmarks only" for `mineru-engine`, and the planned row keeps "offering engines to students, experimental semantic chunker". In the roadmap, a row for `mineru-engine` after `granite-engine`'s, and 5d keeps only `engine-choice`.
- [ ] **Step 4: `README.md`,** after the sentence on Granite: `uv sync --locked --extra research` adds MinerU, a third engine for benchmarks that isn't offered to students, and its path on an NVIDIA GPU is untested.
- [ ] **Step 5: Check and commit.** `uv run --locked pytest tests/architecture -q` passes, and every link you added opens a file that exists. `git diff --name-only origin/main...HEAD` lists neither spec, and no rule file but `.github/workflows/ci.yml`. Commit: `docs: say what MinerU cost`.
