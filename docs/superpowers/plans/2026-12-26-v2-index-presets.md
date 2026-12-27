# `index-presets` — Build a course's index from a named preset Implementation Plan

Run with `/deliver`.

**Goal:** `groundly index apd --index fixed` builds a course's index with another chunker, and search, both gates, page reads, evidence and bundles all use that index.

**Architecture:** RAG owns a registry of presets, each a chunker with recorded settings, and says which are offered. `subject.db` gains a table of indexes with at most one active, and one rule in `infra/subject_db.py` says which index is the course's. Core passes that name through every read, gate and job, and refuses a second index until `index-switch`.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Mediary, Dishka, SQLAlchemy Core, Typer, SQLite with FTS5 and sqlite-vec, pytest. No new dependency.

**Spec:** [Several indexes design](../specs/2026-12-22-v2-phase-5b2-several-indexes-design.md), the parts marked `index-presets` · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `index-presets`, [#106](https://github.com/paulhondola/groundly/issues/106)

**Takes over:** [#139](https://github.com/paulhondola/groundly/issues/139), the job's word for a newly ignored file and its count of waiting files · [#139](https://github.com/paulhondola/groundly/issues/139), the gates' duplicated rule for a file's state, a waiting file that fails during a gate's search, and evidence that uses only the present revision's outcome

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

**Shared code:** `tests/rag/test_engine.py` `test_mlx_and_torch_agree_within_tolerance_on_the_fixture_corpus` and `test_mlx_and_torch_rerankers_agree_within_tolerance` with `ci-changed-packages` (PR 158), which adds a mark to each; `index-presets` lands second

**Approved runs:** Task 15: Create topic map, at most 2 runs

**Before each landing:** the coordinator of the delivery looks at what `main` changed since the commit Task 13 measured: `git diff --name-only <measured>...origin/main`, with three dots, so that this card's own changes don't count. If it lists a path that makes the figures old (Global Constraints), it takes `main` in, has Task 13's measurements repeated, and only then lands.

**Paul's part:** none.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec first. Items named "item N" are the spec's Must items.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server or any process you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Course material is private. Counts, scores, times and settings may go in commits, notes and documents. Passages, file names, queries and topic titles may not. Never commit `bench/reference/` or `bench/results/`.
- The order of the commits is a result (items 14, 19, 28, 29): groups of 6, then the heading rule, then `fixed` registered but not offered, then the benchmarks, then the offer. Never squash or reorder them.
- Task 13's figures are old after an update from `main` that changes `services/`, `packages/`, `apps/server`, `apps/cli`, `bench/`, `pyproject.toml` or `uv.lock`, and after a fix of this card in `services/rag`, `C/rag.py` or `S/modules/{grounding,retrieval,indexing}`, whichever task or review round makes it. Then the measurements are repeated as Task 13 says before the next review or landing.
- A course has at most one index in this card. Nothing here switches, deletes or lists the size of an index. The refusal that names a queued job and says to retry once it finishes is item 50 of `index-switch`: here every request for another index gets the "second one isn't supported yet" cause.
- Nothing from the spec's Later list. `groundly indexes` needs a course.
- Core knows one preset name, `default`. A title comes from RAG's reply, never from a bundle or a request. Until Task 11 no file names `fixed`; tests use the test-only preset of Task 2.
- MCP tools, their inputs and `list_subjects` don't change. The committed page build in `S/static` doesn't change.
- No index name in a span, trace attribute or log line.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/ui && pnpm run gen:api)`, and commits `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts`. If `apps/ui/node_modules` is missing, run `(cd apps/ui && pnpm install --frozen-lockfile)`.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests below come from reading the code: if another one fails because it asserts what the spec replaces, change it too and say so in the task's note.
- Each task ends green on the tests its run step names, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the new tests with `--continue-on-collection-errors` and saw them fail for the stated reason.
- `tooling/ci_jobs.py`, if `main` has it by then, lists which packages each test folder may import. If its test fails on a new import, extend the table as it says.

## Review Focus

1. Groundly is stopped between recording a scan with another index and the first indexed file. The next plain `groundly index` continues that index, and search says what is waiting (Task 6).
2. A rebuild for changed settings is cut after the old passages are gone. The next run rebuilds again, and never serves the new settings' name over old passages (Task 2).
3. A bundle names a preset such as `../x`, `Default` or a name of 300 characters. It is refused before a folder is created (Task 9).
4. Two requests for different indexes on a new course arrive at the same time. One is accepted, the other refused, and nothing of the refused one is linked (Task 7).
5. A course's index is replaced while a gate is searching. The gate stores nothing against an index that is gone (Task 5).

## File map

`S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.

| Path | Holds |
| --- | --- |
| `R/presets.py` (new) | `Preset`, the registry, what an index records of its settings |
| `R/index_store.py`, `R/app.py`, `R/__main__.py`, `R/transfer.py`, `R/pipeline.py` | Settings in the manifest, presets in every route, cleanup of every index |
| `R/chunking.py`, `R/retrieval.py` | Heading of a window, groups of 6 |
| `C/rag.py`, `C/api.py` | Index names in requests, list of presets, list of a course's indexes, `ignored` |
| `S/infra/subject_db.py` | Table `indexes`, its upgrade, `course_index`, `activate` |
| `S/infra/rag.py` | `presets()`, the index named in every request |
| `S/modules/{subjects,retrieval,grounding,indexing,jobs,sharing}` | The name passed through reads, gates, jobs and bundles |
| `S/hosts/api.py`, `S/container.py` | `--index` on the route, list route, statuses, wiring |
| `apps/cli/src/groundly_cli/app.py`, `packages/client/src/groundly_client/__init__.py` | `--index`, `groundly indexes`, the waiting line |
| `tests/presets.py` (new) | The test-only preset `by-line` |
| `bench/topic_gate.py`, `bench/question_gate.py`, `bench/retrieval/run.py`, `bench/retrieval/rebuild.py` | A preset argument, settings recorded |

## Where each Must item is proven

| Item | Task | Test or check |
| --- | --- | --- |
| 2 | 7, 9, 11 | `test_no_order_of_requests_leaves_two_indexes`, `test_imports_between_requests_leave_one_index`, `test_a_plain_request_joins_the_index_just_asked_for` |
| 3 | 4, 6, 11 | `test_the_first_indexed_file_activates`, `test_scans_without_a_read_keep_the_last_index`, `test_a_run_that_finds_nothing_records_no_index` |
| 6 | 3 | `test_cleanup_reaches_every_index`, `test_cleanup_deletes_an_index_it_cannot_search`, `test_cleanup_leaves_another_owners_index` |
| 7 | 2, 6 | `test_changed_settings_still_answer`, `test_the_next_run_rebuilds_from_cached_extractions`, `test_an_index_without_recorded_settings_is_kept`, `test_both_presets_are_pinned` |
| 14, 15 | 13 | Both gate benchmarks and the 50 queries on both presets |
| 16 | 9, 11 | `test_a_course_with_another_index_round_trips` and its variants |
| 18 | 7 | `test_a_third_chunker_is_built_and_searched_through_core` |
| 19 | 11, 13 | The commit's own diff, counted in `docs/v2/baseline.md` |
| 20 | 4 | `test_each_earlier_version_upgrades_and_reads_back_equal`, `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable` |
| 22 | 6, 7, 8 | `tests/architecture/test_openapi_drift.py`, the MCP surface test, `git diff` of `S/static` |
| 24 | 2, 7 | `test_an_unoffered_name_is_refused_before_anything_changes`, `test_a_rag_that_cannot_start_refuses_a_named_index`, `test_the_benchmark_variable_adds_the_others` |
| 25 | 7 | `test_another_index_is_refused` |
| 26 | 7 | `test_a_joined_job_keeps_its_index_and_takes_the_folder`, `test_a_retry_keeps_its_index`, `test_a_stored_job_without_an_index_is_default` |
| 27 | 5, 11 | `test_every_reader_uses_the_courses_index`, `test_one_rule_for_a_files_state`, `test_a_waiting_file_that_fails_meanwhile_counts` |
| 28 | 11 | `test_a_window_takes_the_heading_of_its_first_text` |
| 29 | 10 | `bench.acceptance.gate_decisions` against Task 1 |
| 30 | 6 | `test_a_preset_no_longer_offered_answers_but_is_not_run` |
| 31 | 8 | `test_indexes_lists_without_a_service` |
| 32 | 9 | `test_an_import_of_an_unoffered_preset_places_nothing`, `test_a_malformed_index_name_is_refused` |
| 33 | 13 | `test_the_help_states_both_limits` |
| 34, 35 | 6, 8 | `test_a_newly_ignored_file_reads_ignored`, `test_a_stopped_job_says_how_many_files_wait` |
| 36 | 15 | The real run |
| 37 | 5, 14 | `tests/architecture/test_storage_ownership.py`, the two rule files |

---

### Task 1: Record how both gates decide today

`apps/`, `packages/` and `services/` must equal the plan's commit. Task 10 compares with these runs.

**Files:** none.

- [x] **Step 1: Prepare.** If `bench/reference` isn't there, copy it, never link it: `cp -Rc "$(git rev-parse --path-format=absolute --git-common-dir)/../bench/reference" bench/reference`. `git status` must not show it. Nothing else may use the GPU: `pgrep -fl "bench\.|_probe\.py|groundly index"` must be empty. If it isn't, wait, and return `blocked` after an hour.
- [x] **Step 2: Run both.** `uv run --locked python -m bench.topic_gate`, then `uv run --locked python -m bench.question_gate`. Both exit 0. If only a time bound fails, run that one once more: `gate_decisions` accepts only a run that passed. The topic gate's file also holds the hits of the 50 `apd` queries, so it is the base for "the order of `default`'s results is unchanged" in item 15.
- [x] **Step 3: Note them.** Put the two file names, the commit and the printed counts in the task's note and in an empty commit (`git commit --allow-empty`), with this task's boxes ticked in it. Leave `bench/reference` in place until Task 15 removes it.

---

### Task 2: Presets in RAG

**Files:**
- Create: `R/presets.py`, `tests/presets.py`, `tests/rag/test_presets.py`
- Modify: `R/app.py`, `R/__main__.py`, `R/index_store.py`, `R/pipeline.py` (`default_chunker`), `R/transfer.py` (`build_index`), `C/rag.py`, `S/infra/rag.py`, every Core call that builds one of the changed requests, `bench/retrieval/rebuild.py`
- Test: `tests/rag/test_presets.py`, `tests/rag/test_index_store.py`; adjust `tests/rag/{test_app,test_engine,test_transfer,test_extraction_cache,test_gate_settings}.py`, `tests/rag/test_cause_paths.py`, `tests/contracts/{test_http_rag,test_dtos}.py`, `tests/integration/test_cache.py`, `tests/server/{test_mediation,test_headings,test_revalidation}.py`, `tests/security/test_linked_folders.py`, and `tests/architecture/test_core_imports.py`, whose fake `/indexed` reply needs a `title`

**Interfaces:**
- Produces, in `R/presets.py`:

```python
@dataclass(frozen=True)
class BuiltWith:            # what an index's manifest.json records under "built_with"
    chunker: str
    version: int
    settings: Mapping[str, int]

@dataclass(frozen=True)
class Preset:
    name: str
    title: str
    built_with: BuiltWith
    build: Callable[[Tokenizer, Embedder], Chunker]
    offered: bool = True

PRESETS: tuple[Preset, ...]                                # only `default` until Task 11
UNRECORDED = BuiltWith("structural", 1, {"size": 512, "overlap": 64})
SETTINGS_BEFORE: Mapping[str, int]                         # empty: a new setting's value before it existed
def recorded(manifest: Mapping[str, Any]) -> BuiltWith | None   # None: unreadable, so it differs
def same(record: BuiltWith | None, wanted: BuiltWith) -> bool
class NotOffered(Exception): ...
def find(presets: Mapping[str, Preset], name: str) -> Preset    # raises NotOffered
```

- Produces: `create_app(..., extra_presets: Sequence[Preset] = (), all_presets: bool = False)`. `chunker` goes. An extra preset replaces a built-in one of the same name, which is how tests that passed `chunker=stub_chunker` now give `default` a stub.
- Produces: `IndexStore(path, *, read_only=False, channels=CHANNELS, built_with: BuiltWith | None = None)`
- Produces, in `C/rag.py`: `DEFAULT_INDEX = "default"`, `IndexName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$", max_length=64)]`, `RagPreset(name: IndexName, title: str)`, `RagPresetList(items: list[RagPreset])`. `RagIndexedResponse` gains `title: str`. `RagTransferBuild` gains `title: str`.
- Produces: `representation: IndexName` without a default on every RAG request that had one, and no such field on `RagCachePruneRequest`
- Produces: `HttpRag.presets() -> list[RagPreset]`; `HttpRag.indexed(subject: str, index: str) -> RagIndexedResponse`
- Produces, in `tests/presets.py`: `BY_LINE = Preset("by-line", "By line", BuiltWith("lines", 1, {}), ...)`, whose chunker makes one passage of each line of a page and calls `encode` of the embedder it was given once for each page it splits; and `StubDefault(chunker) -> Preset`

- [x] **Step 1: Write the failing tests** in `tests/rag/test_presets.py`, unless another file is named.

```python
def test_both_presets_are_pinned(): ...
    # default == ("Standard", BuiltWith("structural", 1, {"size": 512, "overlap": 64})), and the chunker it
    # builds is a StructuralChunker with those values. Task 11 adds fixed. The assertion's message says:
    # "a changed preset needs `citations-by-text` first: without it a rebuild turns saved citations to changed"
async def test_the_list_holds_only_offered_presets(tmp_path): ...
    # GET /presets needs the token; an extra Preset(offered=False) is missing, with all_presets=True it is there
async def test_an_unoffered_preset_is_refused(tmp_path, route): ...
    # /indexed, /index, /transfer/build: 409, the detail names the preset and every offered one, and no
    # folder appears under representations/ or transfers/
async def test_an_index_whose_preset_is_gone_still_answers(tmp_path): ...
    # built with BY_LINE, then an app without it: /search, /search/batch, /page, /headings, /passages and
    # /transfer/export give 200
async def test_changed_settings_still_answer(tmp_path): ...
    # the same calls on an index whose manifest records {"size": 256}: 200, and /indexed gives no file
async def test_the_next_run_rebuilds_from_cached_extractions(tmp_path): ...
    # /index on it: outcomes `indexed` with cache hits and no parse; the manifest then records the preset
async def test_an_index_without_recorded_settings_is_kept(tmp_path): ...
    # drop "built_with" from the manifest: /indexed lists the file, a run on default keeps index.db's rows
async def test_a_rebuild_cut_halfway_is_done_again(tmp_path, monkeypatch, cut): ...
    # cut after the old index.db is gone, and before the new manifest is in place: /indexed gives no file
    # and the next /index rebuilds
def test_making_a_chunker_never_calls_the_embedder(): ...  # every preset of PRESETS and BY_LINE
def test_the_benchmark_variable_adds_the_others(monkeypatch): ...
    # GROUNDLY_RAG_ALL_PRESETS=1 in R/__main__.py's environment reaches create_app as all_presets=True
@pytest.mark.parametrize("model", REQUESTS_ABOUT_ONE_INDEX)
def test_a_request_about_an_index_names_it(model): ...     # without it: the one error is "missing"
def test_a_cleanup_names_no_index(): ...                   # RagCachePruneRequest refuses representation
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_presets.py -q --continue-on-collection-errors`. Expected: no module `groundly_rag.presets`.

- [x] **Step 3: Implement.**
  - `built_with` is not part of `_IDENTITY` and `_matches_identity` doesn't read it: an index with other settings stays searchable. Only a writable open that is given `built_with` compares, and rebuilds as for another identity. The existing order, passages first and manifest last, is what makes a cut safe: keep it.
  - `/index` opens with its preset's `built_with`. `/indexed` answers with no file when it differs. `build_index` writes it into the new manifest. `_remove_passages` passes none.
  - `/indexed`, `/index` and `/transfer/build` call `find` before anything is opened or reserved. `NotOffered` becomes a 409 whose detail is ``the preset `by-line` isn't offered — use one of: default``. `HttpRag._fail` already turns that into a named failure. No other route calls `find`.
  - `_prepare` makes the tokenizer (`load_tokenizer(docling)`, or `OfflineTokenizer()` without one) and calls `preset.build(tokenizer, emb)`. `default_chunker` goes. The two uses in `tests/rag/test_engine.py` become `StructuralChunker(load_tokenizer(docling_models))`.
  - Core passes `DEFAULT_INDEX` in every request for now, written at the call. Tasks 5 to 9 replace these. `SourceIndexer` uses `.files` of the new reply.
  - `rebuild` in `bench/retrieval/rebuild.py` gains `built_with: BuiltWith` and passes it to its store, so an index with exact settings records them.

- [x] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_presets.py tests/rag/test_app.py tests/rag/test_engine.py tests/rag/test_index_store.py tests/rag/test_transfer.py tests/rag/test_extraction_cache.py tests/rag/test_gate_settings.py tests/contracts tests/integration/test_cache.py tests/integration/test_core_paths.py tests/rag/test_cause_paths.py tests/server/test_handlers.py tests/server/test_mediation.py tests/server/test_headings.py tests/server/test_revalidation.py tests/security/test_linked_folders.py tests/architecture/test_core_imports.py -q`. Expected: all pass, `gate_answers.json` unchanged.

---

### Task 3: Cleanup reaches every index of a course

**Files:**
- Modify: `R/app.py` (`_remove_passages`, `_prune_cache`)
- Test: `tests/rag/test_app.py`

**Interfaces:**
- Consumes: `RagCachePruneRequest` without an index, `BY_LINE` (Task 2)

- [x] **Step 1: Write the failing tests.** Each course has two index folders, `default` and `by-line`, built through `/index`.

```python
async def test_cleanup_reaches_every_index(tmp_path): ...
    # after /cache/prune with one removed file, its words are in neither index.db's bytes, the other file's
    # passages are in both, and both manifests are unchanged. One of the two records other settings: it
    # loses that file only and isn't rebuilt
async def test_cleanup_deletes_an_index_it_cannot_search(tmp_path, broken): ...
    # broken: an earlier schema, another embedding revision; with a removed file and with none. Its folder is gone, /search says 404, the
    # other index still answers, and there is no warning
async def test_cleanup_skips_a_stray_file(tmp_path): ...        # a .DS_Store beside the indexes: no warning
async def test_cleanup_leaves_another_owners_index(tmp_path, foreign): ...
    # foreign: a newer schema, another kind in the manifest, a symlinked index folder, a symlinked
    # representations/ with an outdated index behind it. Every byte is as before, also behind the link, and
    # warnings == ["prune_failed"]. Except behind a linked representations/, the other index lost the file
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_app.py -q -k cleanup`. Expected: only `default` is cleaned.

- [x] **Step 3: Implement.** `_remove_passages(req) -> bool` walks the folders and links in `subjects/<name>/representations/` in name order, skipping plain files such as `.DS_Store`, and returns whether every index was dealt with. `_prune_cache` now calls it also when `removed` is empty, so that an index nothing can search goes at the end of any completed run. Build each path with `_index_path`, which refuses a link at any level: a linked `representations/` or a linked folder above it counts as not dealt with, and nothing behind it is opened or deleted. Open each index read-only first, which decides without changing anything: `IndexOutdated` deletes the folder, `IndexMissing` needs nothing, `IndexTooNew`, `RepresentationMismatch`, a link or any other error leaves it and counts as not dealt with. Otherwise open it writable without `built_with` and call `remove_files`. One index's failure never stops the next. `False` adds `prune_failed`. Log the exception's type only.

- [x] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_app.py tests/rag/test_index_store.py tests/integration/test_jobs_http.py -q`. Expected: all pass.

---

### Task 4: `subject.db` knows a course's indexes

**Files:**
- Modify: `S/infra/subject_db.py`, and the uses of `OUTCOME`, `CURRENT_OUTCOME` and `REPRESENTATION` it exports, which take `DEFAULT_INDEX` until Task 5
- Test: `tests/server/test_subject_db.py`

**Interfaces:**
- Produces, in `S/infra/subject_db.py`:

```python
indexes_table                          # name PK, title, created_at, active; a partial unique index allows one active row
def outcome_of(index: str) -> ColumnElement[bool]           # replaces OUTCOME
def current_outcome_of(index: str) -> ColumnElement[bool]   # replaces CURRENT_OUTCOME: at the file's present revision
@dataclass(frozen=True)
class CourseIndex: name: str; title: str; active: bool
def course_index(conn: Connection) -> CourseIndex | None    # the active one, else the recorded one
def index_name(conn: Connection) -> str                     # course_index's name, else DEFAULT_INDEX
def activate(conn: Connection, index: str) -> None
```

- [x] **Step 1: Write the failing tests.** Copy today's schema into the test file as `SCHEMA_5`, add 5 to both parametrized lists, and assert the new version as `SCHEMA_VERSION`, not a number.

```python
def test_each_earlier_version_upgrades_and_reads_back_equal(...): ...
    # also: exactly one row ("default", "Standard"), created_at that of the subject, and index_outcomes unchanged
def test_the_upgrade_decides_activity(tmp_path, holds, active): ...
    # nothing: False; only failed outcomes: False; one outcome `indexed` at an old revision: True;
    # stored evidence without any outcome: True
def test_a_new_subject_has_no_index(tmp_path): ...            # course_index is None, index_name is "default"
def test_at_most_one_index_is_active(tmp_path): ...           # a second active row raises IntegrityError
def test_the_first_indexed_file_activates(tmp_path): ...
    # activate(conn, "by-line") with an `indexed` outcome of it, at any revision, or any evidence: active.
    # With neither: not. With another index active: nothing changes. Without its row: nothing changes
```

  `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable` also covers 5, and fails at the insert of the index row.

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_subject_db.py -q`. Expected: no table `indexes`.

- [x] **Step 3: Implement.** The new version is the next one after `main`'s. No other open card changes this database. The two steps guarded by `version > 0`, renaming `materials` and `_split_materials`, now run only for `0 < version < 5`. For any `version > 0` the upgrade then inserts `default` titled Standard and calls `activate`. A new file gets no row. `index_outcomes` gets no foreign key. `activate` is the only place that decides activity.

- [x] **Step 4: Run and commit.** `uv run --locked pytest tests/server/test_subject_db.py tests/server/test_subjects_store.py tests/server/test_map_store.py tests/server/test_question_store.py -q`. Expected: all pass.

---

### Task 5: Every reader uses the course's index

**Files:**
- Modify: `S/modules/subjects/{ports,application,domain}.py`, `S/modules/subjects/adapters/sql.py`, `S/modules/indexing/{ports,application}.py` (it passes `DEFAULT_INDEX` until Task 6), `S/modules/retrieval/{ports,application}.py`, `S/modules/grounding/{ports.py,domain/evidence.py,domain/__init__.py,application/evidence.py,application/topics.py,application/questions.py,adapters/evidence.py,adapters/topics.py,adapters/questions.py,adapters/bank.py}`, `S/modules/sharing/application.py` (reading materials), `S/container.py` (`CoreSubjectFacts`), `.claude/rules/architecture.md`
- Test: `tests/server/{fakes,material_rows,test_subjects_store,test_handlers,test_submit_tree,test_submit_questions,test_revalidation,test_map_store,test_question_store,test_topic_gate,test_question_gate}.py`, `tests/architecture/test_storage_ownership.py`, `tests/integration/test_current_files.py`; adjust the calls in `tests/server/{test_subject_catalog,test_bank_reader,test_headings,test_scan,test_drives,test_subject_commands,test_run_handlers,practice_bank}.py`, `tests/security/test_material_route.py` and `tests/integration/{test_core_paths,test_core_process}.py`. Pyrefly doesn't look at tests, so only running them shows a missed call

**Interfaces:**
- Consumes: `outcome_of`, `current_outcome_of`, `course_index`, `index_name` (Task 4)
- Produces, in `S/modules/subjects/domain.py`: `CourseFiles(index: str, materials: list[Material])`
- Produces, on `SubjectStore`, `SubjectCatalog` and the narrow ports of indexing, retrieval, grounding and sharing: `course(subject) -> CourseFiles`, one transaction for the name and the files, and `materials(subject, index: str) -> list[Material]`
- Produces: `SubjectStore.save(subject, index: str, materials)`; `record_scan` keeps its shape until Task 6 with `index: str` added after `subject`
- Produces, in grounding: `MapStore.replace(subject, index: str, topics, expected, first_map=False)`, `MapStore.unconfirmed(subject) -> tuple[str, list[Unconfirmed]]`, `QuestionStore.add(subject, index: str, topic_id, checked)`, `read_files(conn, subject, index)`, `check_files(conn, subject, index, passages)`, `store_evidence(conn, passages, profile, index)`, `evidence_by_owner(conn, link, owner, index, only=None)` with `index` required, and in `domain/evidence.py` `file_state(subject: str, *, sha256: str, available: bool, status: str | None, outcome_sha256: str | None, error: str | None) -> FileState`

- [x] **Step 1: Write the failing tests.** A course whose recorded or active index is `by-line`, with rows of `default` beside it that must never be read.

```python
# tests/server/test_handlers.py
async def test_every_reader_uses_the_courses_index(tmp_path, read): ...
    # search, page, headings: the request the fake RAG received names "by-line", and the counts and causes come
    # from by-line's outcomes. Without an index row the request names "default"
# tests/server/test_submit_tree.py, test_submit_questions.py
async def test_a_gate_keeps_the_index_it_started_with(...): ...
    # the batch, the passages looked up and the stored evidence's representation are all "by-line"
async def test_an_index_replaced_during_the_check_stores_nothing(...): ...
    # the recorded index and its outcomes are replaced while the fake RAG searches: MaterialChanged or a
    # refusal, and neither a topic, a question nor evidence is stored
async def test_a_waiting_file_that_fails_meanwhile_counts(...): ...
    # waiting before the search, failed after it: the rejection still says files were waiting
# tests/server/test_map_store.py
@pytest.mark.parametrize("state", STATES)   # searchable, waiting, changed, failed, skipped, missing
def test_one_rule_for_a_files_state(tmp_path, state): ...
    # file_states(materials) == read_files(conn) for the same row, cause included
def test_a_tests_citations_use_the_courses_index(tmp_path): ...
    # read through adapters/bank.py on a by-line course: the citation keeps its link
def test_evidence_uses_only_the_present_revisions_outcome(tmp_path): ...
    # an `indexed` outcome at an earlier revision: the evidence's `indexed` is False and it has no link
# tests/server/test_revalidation.py
async def test_revalidation_reads_the_courses_index(...): ...      # the page request names "by-line"
# tests/architecture/test_storage_ownership.py
    # grounding may select from `indexes`; an insert, update or delete of it outside subjects is caught
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_handlers.py tests/server/test_submit_tree.py tests/server/test_submit_questions.py tests/server/test_map_store.py tests/server/test_revalidation.py tests/architecture/test_storage_ownership.py -q`. Expected: requests name `default`.

- [x] **Step 3: Implement.**
  - A handler that reads twice calls `course(subject)` first and `materials(subject, before.index)` afterwards. It never asks again which index is the course's. The gates pass that name into `replace` and `add`, whose checks under the write lock use it.
  - A read that shows stored evidence (`read_map`, `read_questions`, and the reads of `adapters/bank.py` behind a test's citations) takes `index_name(conn)` inside its own transaction and joins with `current_outcome_of`.
  - `read_files` and `file_states` both call `file_state`. `REPRESENTATION` leaves grounding: the evidence row records the index it was given.
  - `unconfirmed` returns the index it read, and `Revalidator` looks passages up in that one.
  - Export reads `course(subject)` under its admission and asks RAG for that index. The manifest follows in Task 9.
  - In `.claude/rules/architecture.md`, "Modules": grounding's storage adapter reads (never writes) `materials`, `index_outcomes` and, from `index-presets`, the table of indexes.

- [x] **Step 4: Run and commit.** The files of step 2 and `uv run --locked pytest tests/server/test_subjects_store.py tests/server/test_topic_gate.py tests/server/test_question_gate.py tests/server/test_question_store.py tests/server/test_export.py tests/server/test_subject_catalog.py tests/server/test_bank_reader.py tests/server/test_headings.py tests/server/test_scan.py tests/server/test_drives.py tests/server/test_subject_commands.py tests/server/test_run_handlers.py tests/server/test_practice_results.py tests/server/test_practice_reviews.py tests/server/test_practice_tests.py tests/security/test_material_route.py tests/integration/test_core_paths.py tests/integration/test_core_process.py tests/integration/test_current_files.py tests/integration/test_topic_map.py tests/integration/test_questions.py -q`. Expected: all pass.

---

### Task 6: A job builds the index it was asked for

**Files:**
- Modify: `S/modules/indexing/{application,ports}.py`, `S/modules/subjects/{ports,application}.py`, `S/modules/subjects/adapters/sql.py`, `S/modules/jobs/{application,ports}.py` (the executor's `index`), `S/container.py` (`DispatchingExecutor`), `C/api.py` (`FileOutcome.status`)
- Test: `tests/server/{fakes,test_subjects_store,test_handlers,test_ignore_rules,test_job_runner}.py`, `tests/integration/test_jobs_http.py`

**Interfaces:**
- Consumes: `HttpRag.indexed(subject, index) -> RagIndexedResponse` (Task 2), `activate` (Task 4), `materials(subject, index)` and `save(subject, index, materials)` (Task 5)
- Produces: `SourceIndexer.run(subject, index: str, sources, on_outcome=None, cancel=None, mirror=None)`, `RunIndexJob` and `IndexExecutor.run` with `index: str` after `subject`
- Produces: `SubjectStore.record_scan(subject, index: str, title: str, materials, held)`
- Produces: `EvidenceRevalidator.revalidate(subject)` unchanged. It checks the course's index, which until `index-switch` is always the job's
- Produces: `FileOutcome.status` also takes `"ignored"`

- [x] **Step 1: Write the failing tests.**

```python
# tests/server/test_subjects_store.py, on SqlSubjectStore
async def test_a_scan_records_its_index(tmp_path): ...         # row ("by-line", "By line"), not active
async def test_a_recorded_index_is_replaced_with_its_outcomes(tmp_path): ...
    # default recorded with only failed files, then a scan of by-line: one index row, no outcome of default
async def test_scans_without_a_read_keep_the_last_index(tmp_path): ...  # default, by-line, default: only default
async def test_a_scan_leaves_an_active_index_and_its_outcomes(tmp_path): ...
    # default active, then a scan of by-line in the store: default stays active with every outcome
async def test_a_run_that_finds_nothing_records_no_index(tmp_path): ...
    # no material of the scan is available: no index row is added or replaced
async def test_saving_before_the_scan_records_no_index(tmp_path): ...   # the pre-scan mirror's save
async def test_the_first_indexed_file_activates_through_the_store(tmp_path): ...
    # save with one `indexed`: active in the same transaction. Only `failed`: not active
# tests/server/test_handlers.py
async def test_a_job_touches_only_its_index(tmp_path): ...     # /indexed, /index and every row say "by-line"
async def test_a_preset_no_longer_offered_answers_but_is_not_run(tmp_path): ...
    # the fake RAG refuses /indexed with RagFailed: rows, index row and mtimes are as before, the run fails with
    # that sentence, and no copy was mirrored
async def test_every_file_failing_reads_as_failed(tmp_path): ...  # coverage: waiting 0, failed 2; not active
async def test_a_plain_run_continues_a_recorded_index(tmp_path): ...
    # by-line's run is stopped after its scan and before a file: course() names by-line, both files wait
# tests/server/test_ignore_rules.py
async def test_a_newly_ignored_file_reads_ignored(...): ...
    # covered by a rule: "ignored"; a deleted file no rule covers: "missing"; a second run lists neither anew
    # beyond what today's does
# tests/integration/test_jobs_http.py
async def test_the_title_comes_from_rag(...): ...              # after a run the index row's title is RAG's
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_subjects_store.py tests/server/test_handlers.py tests/server/test_ignore_rules.py -q`. Expected: `record_scan` takes no title, and an ignored file reads `missing`.

- [x] **Step 3: Implement.**
  - `run` reads its rows for its own index and calls `rag.indexed(subject, index)` before the mirror and the scan, as today. That call refuses an unoffered preset, gives no file for changed settings, and brings the title.
  - `record_scan`, in its one transaction: write the rows, drop this index's outcomes that RAG doesn't hold, and, if one of the materials is available, record the index. Recording adds the row unless it is there, and while no index is active removes every other index row with its outcomes. Outcomes of other indexes are touched nowhere else.
  - `save` calls `activate(conn, index)` after its writes, in the same transaction. No other caller in the subjects module does, apart from Task 9's import.
  - An early outcome of a missing file is `ignored` when `checked[source]` has rules that cover it, else `missing`. `Status` in `application.py` and `FileOutcome` gain the word. `jobs.db` stores it as text and needs no change.
  - The job runner passes `DEFAULT_INDEX` until Task 7.
  - Export the API and its types. No component of `apps/ui/src` reads a file's status, so the build doesn't change.

- [x] **Step 4: Run and commit.** The files of step 2 and `uv run --locked pytest tests/server/test_job_runner.py tests/server/test_drives.py tests/server/test_scan.py tests/server/test_jobs_store.py tests/integration/test_jobs_http.py tests/integration/test_current_files.py tests/security/test_linked_folders.py tests/architecture/test_openapi_drift.py -q`. Expected: all pass. `git diff --stat` names nothing under `S/static`.

---

### Task 7: A request names an index

**Files:**
- Modify: `S/modules/jobs/{application,ports,domain,__init__}.py`, `S/modules/subjects/application.py` (`course_index`), `S/hosts/api.py`, `S/container.py`, `C/api.py`, `packages/client/src/groundly_client/__init__.py`
- Test: `tests/server/test_job_runner.py`, `tests/server/test_run_handlers.py`, `tests/server/test_events.py`, `tests/integration/test_jobs_http.py`, `tests/client/test_client.py`; new `tests/integration/test_index_presets.py`

**Interfaces:**
- Consumes: `HttpRag.presets()` (Task 2), `IndexExecutor.run(subject, index, ...)` (Task 6), `BY_LINE`
- Produces: `IndexBody.index: str | None = None`, a plain string so that every wrong name gets the same sentence, `EnqueueIndex(..., index: str | None = None)`, `Client.index(subject, path=None, name=None, copy=False, index: str | None = None)`
- Produces: an index job's `params` are always `{"index": str, "mirror": {source: folder} | None}`, and `index_of(job) -> str` gives `DEFAULT_INDEX` for a stored job without one
- Produces: `JobRunner.enqueue_index(subject, sources, index: str, retry_of=None, mirror=None)`, `JobRunner.pending_index(subject) -> str | None`
- Produces, on the `SubjectGate` port: `course_index(subject) -> CourseIndex | None`, which creates no file and is `None` also for a course that isn't listed, even when its folder holds a `subject.db`. A port `PresetList` with `presets() -> list[RagPreset]`, implemented by `HttpRag`
- Produces: `async def choose_index(runner, subjects, subject: str, asked: str | None) -> str` in `S/modules/jobs/application.py`, called only under the course's admission
- Produces: `UnknownPreset` (422) and `SecondIndexUnsupported` (409) in `S/modules/jobs/domain.py`

- [x] **Step 1: Write the failing tests.** `test_index_presets.py` runs Core in process as the `core` fixture does, with `create_rag(..., extra_presets=[BY_LINE])`.

```python
# tests/server/test_job_runner.py
@pytest.mark.parametrize("held", ["queued", "running", "cancelling"])
@pytest.mark.parametrize("request", ["named", "retry"])
async def test_another_index_is_refused(tmp_path, held, request): ...
    # the unfinished job is for by-line, the request for default. Also with an agent run working on the same
    # course, and with no job once by-line is active. Each time: SecondIndexUnsupported, whose text holds
    # "by-line" and "a second one isn't supported yet"; no source linked, no folder copied, no job stored
async def test_the_courses_own_index_by_name_is_a_plain_request(tmp_path): ...
async def test_which_index_a_plain_request_takes(tmp_path, state, index): ...
    # active by-line: by-line; an unfinished by-line job and nothing recorded: by-line; recorded by-line: by-line;
    # nothing: default. An unfinished import or agent run counts for nothing
async def test_a_plain_request_joins_the_index_just_asked_for(tmp_path): ...
    # named by-line, then at once a plain one: one queued job, for by-line
async def test_a_joined_job_keeps_its_index_and_takes_the_folder(tmp_path): ...
    # queued by-line without a mirror, joined by a --copy request: params == {"index": "by-line", "mirror": {...}}
    # and a plain request joining a --copy job keeps that job's folder
async def test_a_retry_keeps_its_index(tmp_path): ...
async def test_a_stored_job_without_an_index_is_default(tmp_path): ...   # params None and {"mirror": {...}}
async def test_a_copy_after_a_plain_run_finds_its_origin(tmp_path): ...  # an earlier job has "mirror": None
async def test_an_ended_job_no_longer_names_an_index(tmp_path): ...
    # by-line cancelled before its scan: as soon as the job reads cancelled, a request for default is accepted
async def test_a_retried_import_keeps_its_refusal(tmp_path): ...
    # on a course with by-line active: SubjectExists or ReplaceRetryRefused, never SecondIndexUnsupported
async def test_two_first_requests_at_once_leave_one_index(tmp_path): ...
    # gather(named by-line, named default): one job, one refusal, one linked source
async def test_no_order_of_requests_leaves_two_indexes(tmp_path, order): ...
    # orders of: named, plain, cancel before the scan, cancel after it, retry, a first indexed file. After each
    # step the store holds at most one index, and a refusal changed nothing
# tests/integration/test_index_presets.py
async def test_a_third_chunker_is_built_and_searched_through_core(...): ...
    # POST index with {"index": "by-line"}: the job succeeds, a search hit is exactly one line of the file, the
    # shared embedder saw the call made while splitting, and the job's items count as usual
async def test_an_unoffered_name_is_refused_before_anything_changes(...): ...
    # "nope", "../x", "fixed size" and "": 422, the detail is one sentence that names the asked one and every
    # offered one; no subject folder, no job
async def test_a_rag_that_cannot_start_refuses_a_named_index(...): ...
    # the worker raises RagUnavailable, then RagStartFailed: 503 with that cause, and nothing linked or queued
async def test_a_leftover_folder_keeps_its_refusal(...): ...
    # a course folder with a subject.db and no manifest.json: LeftoverSubjectData, as today
async def test_a_plain_request_starts_no_service(...): ...    # the worker is unused until the job runs
async def test_a_course_with_another_index_answers_everywhere(...): ...
    # search, page, outline, map, questions and evidence through HTTP and MCP on a by-line course; stored
    # evidence records "by-line"
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_job_runner.py tests/integration/test_index_presets.py -q --continue-on-collection-errors`. Expected: no argument `index`.

- [x] **Step 3: Implement.**
  - `EnqueueIndexHandler` asks `presets()` first and only when an index is named, before it takes the admission. The refusal reads ``there is no index `nope` — use one of: default``. Any name that isn't on the list gets it, a badly formed or empty one too: only `None` means that no index was named.
  - `choose_index` reads `pending_index`, then `course_index`, in that order: a job that ends in between has then been seen. With a name asked for, it raises `SecondIndexUnsupported` when a pending or an active index has another name, and otherwise returns the asked one. Without: the active, else the pending, else the recorded, else `DEFAULT_INDEX`. `EnqueueIndexHandler` calls it under the admission, before a folder is linked. `RetryJobHandler` calls it there with its own job's index, and only for `kind == "index"`: a retried import keeps its own refusals. Its place among the other refusals is right after `refuse_busy`.
  - `SecondIndexUnsupported(subject, existing)` reads ``the index of apd is `fixed`, and a second one isn't supported yet``.
  - `pending_index` looks at `_queued` and `_current` for `kind == "index"`, and counts `_current` only while its state is running or cancelling: it stays set for a moment after a job's end is saved. `active()` can't be used: it returns a working agent run first and counts imports.
  - `_enqueue` joins an index request by merging sources and mirrors, never the index. `_mirror(job)` becomes `(job.params or {}).get("mirror") or {}`, because the key is now there with `None`, and `_enqueue` merges through it.
  - The route passes `body.index`. The page's empty request still compiles, because the OpenAPI default is null. Export the API and its types.

- [x] **Step 4: Run and commit.** The files of step 2 and `uv run --locked pytest tests/server/test_run_handlers.py tests/server/test_run_lane.py tests/server/test_events.py tests/server/test_import.py tests/integration/test_jobs_http.py tests/integration/test_import_http.py tests/integration/test_core_paths.py tests/client/test_client.py tests/architecture/test_openapi_drift.py -q`. Expected: all pass, `S/static` unchanged.

---

### Task 8: The command line

**Files:**
- Modify: `C/api.py`, `S/modules/subjects/{application,ports,__init__}.py`, `S/modules/subjects/adapters/sql.py`, `S/hosts/api.py`, `S/container.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, `README.md`
- Test: `tests/cli/test_cli.py`, `tests/server/test_subject_commands.py`, `tests/client/test_client.py`, `tests/integration/test_index_presets.py`

**Interfaces:**
- Consumes: `coverage(materials) -> Coverage` in `S/modules/subjects/domain.py`, `materials(subject, index)`
- Produces, in `C/api.py`: `IndexInfo(name: str, title: str, active: bool, searchable: int, waiting: int, failed: int)`, `IndexList(items: list[IndexInfo])`
- Produces: query `ListIndexes(subject)`, route `GET /api/subjects/{subject}/indexes`, `Client.indexes(subject) -> IndexList`

- [x] **Step 1: Write the failing tests.**

```python
# tests/integration/test_index_presets.py
async def test_indexes_lists_without_a_service(...): ...
    # the worker refuses every use. by-line course with one searchable, one waiting, one failed file:
    # [("by-line", "By line", True, 1, 1, 1)]. A course without an index: [] and no subject.db appears.
    # A course that isn't listed: [] too, and no folder appears. A malformed name such as "a b": refused with
    # InvalidSubjectName before any file is looked at. The numbers equal the waiting and failed of a search
# tests/cli/test_cli.py
def test_indexes_prints_each_index(fake): ...
    # "by-line  By line  active  1 searchable, 1 waiting, 1 failed"
def test_a_course_without_an_index_says_so(fake): ...
    # "apd has no index yet. Run `groundly index apd`."
def test_index_passes_the_name(tmp_path, fake): ...           # --index by-line reaches Client.index(index=...)
def test_a_newly_ignored_file_reads_ignored(fake): ...
    # the line starts with "ignored ", and the summary is "1 indexed, 0 unchanged, 1 ignored, 0 missing, 0 failed"
@pytest.mark.parametrize("state", ["cancelled", "failed"])
def test_a_stopped_job_says_how_many_files_wait(fake, state): ...
    # "2 files still wait. Run `groundly index apd`."; one file: "1 file still waits. ..."; none: no line.
    # Not after a job that succeeded or an import. An error of this extra request is not shown and keeps the exit code
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/cli/test_cli.py tests/integration/test_index_presets.py -q`. Expected: no command `indexes`.

- [x] **Step 3: Implement.** `ListIndexes` parses the name with `SubjectName.parse` first, then gives an empty list for a course that has no `subject.db` or isn't listed. Otherwise it reads the rows of `indexes` and each one's files in one transaction, and counts with `coverage`. It never asks RAG. `--index` has the help "Which index to build or update; without it, the course's own." for now: Task 13 adds the limits. `_follow` fetches `indexes` after an index job ended cancelled or failed and adds up `waiting`. `README.md` line 37 says that the job lists a file a rule newly leaves out as `ignored`, and its command list gains `groundly indexes`.

- [x] **Step 4: Run and commit.** The files of step 2 and `uv run --locked pytest tests/server/test_subject_commands.py tests/client/test_client.py tests/architecture/test_openapi_drift.py -q`. Expected: all pass, `S/static` unchanged.

---

### Task 9: Bundles carry the course's index

**Files:**
- Modify: `S/modules/sharing/{domain,application,ports}.py`, `S/modules/subjects/application.py` (`stage_materials`), `S/modules/subjects/adapters/sql.py`, `S/modules/grounding/adapters/transfer.py`, `S/modules/grounding/application/transfer.py`, `S/modules/grounding/ports.py`, `S/container.py`
- Test: `tests/server/{bundles,test_bundle_format,test_export,test_import,test_bank_transfer,test_subjects_store,test_subject_catalog}.py`, `tests/integration/{test_export_http,test_import_http}.py`, `tests/integration/test_index_presets.py`

**Interfaces:**
- Consumes: `course(subject)` (Task 5), `RagTransferBuild.title` (Task 2), `activate` (Task 4)
- Produces: `BundleManifest.representation: str | None` with any well-formed name. `REPRESENTATION` leaves `sharing/domain.py`, `REPRESENTATION_KIND` stays
- Produces: `TransferStore.load(..., index: str | None)`, which imported evidence records; `SubjectCatalog.stage_materials(staged_home, subject, index: str, title: str, materials, *, mapped: bool)`

- [x] **Step 1: Write the failing tests.**

```python
# tests/server/test_bundle_format.py
@pytest.mark.parametrize("name", ["../x", "", ".", "a/b", "é", "-a", "a" * 65, 3, None])
def test_a_malformed_index_name_is_refused(name): ...         # InvalidBundle, before anything is extracted
def test_any_well_formed_index_name_is_read(): ...            # "by-line"; format number unchanged; and a
    # bundle without the index part that names one is refused as today
# tests/server/test_import.py
async def test_an_import_of_an_unoffered_preset_places_nothing(...): ...
    # RAG refuses the build: the job's error names the preset and the offered ones, no subject, no transfers/ left.
    # A replacing import leaves the old subject as it was
async def test_a_map_whose_index_lists_no_file_is_active(...): ...
async def test_materials_without_an_index_record_none(...): ...
async def test_an_empty_map_and_no_file_record_none(...): ...
async def test_the_title_is_rags_not_the_bundles(...): ...
# tests/integration/test_index_presets.py, by-line courses through HTTP
async def test_a_course_with_another_index_round_trips(..., replaced): ...
    # replaced: None, or a course with `default`. With map and questions: one active index by-line, citations
    # current, imported evidence records by-line, and submit_tree and submit_questions work on it
async def test_indexing_after_an_import_without_materials_keeps_answering(...): ...
    # `groundly index` on it: search still gives the same hits, and the imported manifest records the preset's settings
async def test_imports_between_requests_leave_one_index(..., order): ...
    # a replacing import of a by-line bundle before and after a job for default that was queued, cancelled, failed
    # or is retried: after each step `indexes` holds at most one, and a refused step changed nothing
async def test_a_bundle_without_the_index_part_can_be_built_with_a_name(...): ...
    # indexes == [], then {"index": "by-line"} is accepted
```

- [x] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_bundle_format.py tests/server/test_import.py tests/integration/test_index_presets.py -q`. Expected: "cannot serve representation".

- [x] **Step 3: Implement.**
  - Export writes the name its materials were read with into the manifest, and asks RAG for that index. An export of an index whose preset is no longer offered works.
  - `_index_fields` checks the name against the pattern of a course's name and 64 characters, and still refuses another kind. RAG decides whether the preset is offered. Its refusal reaches the student through the existing `_IMPORT_CAUSES`.
  - The map is loaded with the bundle's name before the index is built. `stage_materials` runs whenever the bundle has the index part and brings a file or a map with at least one topic, which is what `mapped` says, also with no material row: it writes the rows, records the index with RAG's title and calls `activate`.
  - `build_index` in RAG already writes the preset's settings (Task 2). Without that the next run would take the import for a structural index.
  - Nothing in the bundle's format changes, and it carries no settings.

- [x] **Step 4: Run and commit.** The files of step 2 and `uv run --locked pytest tests/server/test_export.py tests/server/test_bank_transfer.py tests/server/test_subjects_store.py tests/server/test_subject_catalog.py tests/server/test_bundle_reader.py tests/integration/test_export_http.py tests/integration/test_import_http.py tests/rag/test_transfer.py -q`. Expected: all pass.

---

### Task 10: The topic gate ranks 6 topics at a time

**Files:**
- Modify: `R/retrieval.py` (`RERANK_GROUP`)
- Test: `tests/rag/test_retrieval.py`

- [ ] **Step 1: Write the failing test.** `test_topics_are_ranked_six_at_a_time`: 13 queries through `search_many` with reranking give calls of 6, 6 and 1 queries to a recording reranker, and the lock is free between them. Adjust any test that counts groups of 8.
- [ ] **Step 2: Watch it fail**, set `RERANK_GROUP = 6`, run `uv run --locked pytest tests/rag/test_retrieval.py tests/rag/test_gate_settings.py -q` and commit only this change.
- [ ] **Step 3: Compare with Task 1.** Check the GPU as in Task 1. Run `bench.topic_gate` and `bench.question_gate` on this commit. Both exit 0, and `uv run --locked python -m bench.acceptance.gate_decisions BASE NOW` exits 0 for both pairs of files. A difference means Tasks 2 to 10 changed how `default` answers: find the commit, fix it with a test and repeat. Put the file names and both "N of N decisions equal" lines in an empty commit's message.

---

### Task 11: `fixed`, not yet offered

Three commits: the heading rule, the preset, and its tests through Core.

**Files:**
- Modify: `R/chunking.py` (`FixedChunker.chunks`), then `R/presets.py`, then tests only
- Test: `tests/rag/test_chunking.py`, `tests/rag/test_presets.py`, `tests/integration/test_index_presets.py`

**Interfaces:**
- Produces: the preset `Preset("fixed", "Fixed-size", BuiltWith("fixed", 1, {"size": 512, "overlap": 64}), ..., offered=False)`

- [ ] **Step 1: Write the failing test of the heading rule.**

```python
def test_a_window_takes_the_heading_of_its_first_text(case): ...
    # title + bullets on one page: ("Title",)
    # a window that starts inside a paragraph of section A and runs into section B: A's path
    # a window that starts exactly at the end of a paragraph: the next block's path
    # a window that starts inside a heading: the path of the text below it
    # a page with only headings: the last heading's own heading_path, which doesn't include its text, as
    #   StructuralChunker gives a group of headings
```

  In `tests/rag/test_presets.py`, `test_a_slides_title_is_its_heading`: a slide with a title and bullets, indexed with `FixedChunker`, has its title as heading in `/headings` and on a search hit.

- [ ] **Step 2: Watch it fail, implement, commit.** "Its first text" is the first block that ends after the window's start and whose kind isn't in `_HEADING_KINDS`. If no such block follows on the page, it is the last heading's `heading_path`. Only `FixedChunker` changes. Run `uv run --locked pytest tests/rag/test_chunking.py tests/rag/test_extraction_cache.py tests/rag/test_presets.py -q`.

- [ ] **Step 3: Register `fixed` in one commit that touches only `R/` and `tests/`.** Extend `test_both_presets_are_pinned` with it first: name, title, `BuiltWith`, a `FixedChunker` of 512 and 64. Add that `/presets` lists only `default`, and both with `all_presets=True`. Run `uv run --locked pytest tests/rag/test_presets.py -q`. Nothing else goes into this commit: its diff is item 19's evidence.

- [ ] **Step 4: Test it through Core, in a third commit.** In `test_index_presets.py`, with `create_rag(..., all_presets=True)`, run the by-line tests of Tasks 7 to 9 for `fixed` too, by a parameter: `test_a_course_with_another_index_answers_everywhere`, `test_a_course_with_another_index_round_trips`, `test_indexing_after_an_import_without_materials_keeps_answering`, `test_a_bundle_without_the_index_part_can_be_built_with_a_name`. Add `test_fixed_then_a_plain_run_builds_only_fixed`: a request with `{"index": "fixed"}` followed at once by a plain one, then "read the folder again" with an empty body, leaves one index, `fixed`, active, and no folder `representations/default`. A first `fixed` job cancelled after its scan leaves the choice open: a plain request continues `fixed`, and `default` is accepted. Cancelled earlier, a plain request builds `default`.

- [ ] **Step 5: Run and commit.** `uv run --locked pytest tests/integration/test_index_presets.py tests/rag/test_presets.py tests/rag/test_chunking.py -q`. Expected: all pass.

---

### Task 12: The benchmarks take a preset

**Files:**
- Modify: `bench/topic_gate.py`, `bench/question_gate.py`, `bench/retrieval/run.py`
- Test: `tests/bench/test_preset_argument.py` (new)

**Interfaces:**
- Produces: `--preset NAME` (default `default`) for `python -m bench.topic_gate`, `python -m bench.question_gate` and `python -m bench.retrieval.run`. Each result holds `"preset"`, `"built_with"` read from the measured index's own `manifest.json`, and `"index_bytes"`

- [ ] **Step 1: Write the failing tests.** The parsed argument reaches `run`; the command becomes `groundly index <name> <folder> --index <preset>`; `GROUNDLY_RAG_ALL_PRESETS=1` is in the environment of the started Groundly; a result whose manifest records other settings than the preset's is refused.
- [ ] **Step 2: Watch them fail, implement, commit.** File names gain the preset. `run_bench` first copies the test models as `_prepare_models` does, so that it downloads nothing; move that function where both can import it. Limits don't change. Run `uv run --locked pytest tests/bench -q`.

---

### Task 13: Measure both presets, then offer `fixed`

**Files:**
- Modify: `R/presets.py`, then `apps/cli/src/groundly_cli/app.py`, then `docs/v2/baseline.md`
- Test: `tests/rag/test_presets.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: `--preset` of the three benchmarks (Task 12)

- [ ] **Step 1: Check that `main` is in.** `git fetch origin main`. If `git log --oneline HEAD..origin/main` lists a commit, change nothing and return `blocked`: the delivery takes `main` in, and this task starts again. An implementer never merges.

- [ ] **Step 2: Prepare** `bench/reference` and the GPU as in Task 1, step 1.

- [ ] **Step 3: Run both gates on both presets.** One at a time, with the GPU checked as in Task 1: `bench.topic_gate --preset default`, `bench.question_gate --preset default`, then both with `--preset fixed`. All four exit 0: topics of `apd` at least 79 of 80 and of `passc` 47 of 47, real questions at least 78 of 80, new ones at least 19 of 20, wrong citations at most 18 of 350, the longest wait at most 5.0 s. If only a time bound fails, run that one once more. `gate_decisions` on `default` still equals Task 1. **If a limit fails on `fixed`, change no limit: leave `offered=False`, write the figures down, and return `blocked` so that the delivery stops and tells Paul.**

- [ ] **Step 4: Run the 50 queries on both presets**, each in its own home: `uv run --locked python -m bench.retrieval.run --label index-presets-default --preset default`, then the same for `fixed`. Both start with an empty extraction cache, so their build times can be compared.

- [ ] **Step 5: Keep the raw results.** Copy the new files of `bench/results/` from steps 3 and 4 to `bench/results/` of the main checkout with `cp -n`. They are never committed. Don't change anything else there.

- [ ] **Step 6: Offer it.** One commit: `offered=True` for `fixed`, and the test of the list. `/presets` gives both. Tests that needed `all_presets=True` only for `fixed` drop it. Run `uv run --locked pytest tests/rag/test_presets.py tests/integration/test_index_presets.py -q`.

- [ ] **Step 7: Say what it can't do.** `test_the_help_states_both_limits` reads `groundly index --help`. The help of `--index` becomes: "Which index to build or update; without it, the course's own. `fixed` splits text into equal windows: it keeps few of the headings of notes, so a map made from them is coarser, and an edit to a file without pages marks most of its citations changed." Commit.

- [ ] **Step 8: Write `docs/v2/baseline.md`.** A new last section "v2: two presets (`index-presets`)" with, for each preset and course, topics, questions and wrong citations counted and the longest wait; for the 50 queries the scores, build time, size of `index.db`, settings from the index's own manifest, models and hardware; and the cost of the extension: added and removed lines of the commit that registered `fixed` and of the one that offered it, from `git show --numstat`, next to the chunker's lines in 5a's commit `22348579`, with tests and benchmarks counted apart. Counts and scores only. Commit.

The Global Constraints say when these figures are old. A repeat sets `offered=False` in a commit, then does steps 2 to 6 and the figures of step 8. If a limit then fails on `fixed`, it stays benchmark-only and step 3's rule applies.

---

### Task 14: The documents say it is built

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (section 7), `docs/v2/architecture-map.md`, `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

- [ ] **Step 1: Architecture spec, section 7.** Take the key `index-presets` out of 5b2's row in the table of remaining work and leave the row's other two cards, with its text describing only them. Add to "Merged from Phase 5", after `search-fusion`: `` [`index-presets`](2026-12-22-v2-phase-5b2-several-indexes-design.md) ``, "Build a course's index from a named preset", "Registered chunkers as presets with recorded settings, added the preset `fixed` after both gate benchmarks passed on it, made every read, gate, job and bundle use the course's index, and listed it with `groundly indexes`." No row of `docs/v2/parity.md` is about presets, so none is settled: check that and say so in the commit.
- [ ] **Step 2: `docs/v2/architecture-map.md`.** The row "Named presets, several representations and activation" splits: presets and the active index are built, several at once and switching stay planned. The row "Representation catalog and the active one" names the table of indexes as built. The roadmap row of 5b2 keeps `citations-by-text` and `index-switch`.
- [ ] **Step 3: Rule files.** In `architecture.md`, "From 5b2, ordinary indexing updates the active representation" names `index-presets` instead. In `grounding-and-privacy.md`, "From 5b2, a build preset is offered to students only after both gate benchmarks pass on it" does too. Task 5 already changed the sentence on what grounding reads. The line on evidence that names 5b2 belongs to `citations-by-text` and stays.
- [ ] **Step 4: Check and commit.** `uv run --locked pytest tests/architecture/test_agent_rules.py tests/architecture/test_parity_matrix.py tests/architecture/test_delivery_agents.py -q` passes, and every link you added opens a file that exists.

---

### Task 15: Check it for real

At most 2 real Claude runs. If a check fails on something the spec decides, fix it with a test and repeat the check. The Global Constraints say which fixes also repeat Task 13's measurements.

**Files:**
- Modify: `docs/v2/baseline.md` (the cost of missing headings)

- [ ] **Step 1: Prepare.** A temporary home and a free port. Copy the models from `~/.cache/groundly-tests/models` to its `models/` with `cp -Rc`. Check `claude auth status`: if it isn't signed in, return `blocked`. `bench/reference` is there.
- [ ] **Step 2: Use it from the command line.** On `tests/fixtures/corpus`, copied without `expected.json`, as `demo`:
  1. `groundly indexes demo` before anything says that it has no index yet, and `groundly index demo <folder> --index nope` names both offered presets. `groundly subjects` shows no course.
  2. `groundly index demo <folder> --index fixed`, then `groundly index demo`: the second reads every file as unchanged. `groundly indexes demo` shows one line, `fixed`, "Fixed-size", active.
  3. `groundly index demo --index default` is refused with "a second one isn't supported yet".
  4. Add a rule to a `.groundly/` folder of the copy that leaves out one file, and index again: that file reads `ignored`.
  5. Start indexing a larger copy and cancel it: the command says how many files still wait, and the next `groundly index` finishes them.
  6. Export `demo`, import it as `demo2`: `groundly indexes demo2` shows `fixed`, and the same search gives the same hits.
- [ ] **Step 3: Map a real course.** `groundly index apd bench/reference/apd-materials --index fixed`, then press "Create topic map" for `apd` on the page, in a browser you drive. Look for: the run ends well, the gate accepted the tree, its topics cite both paged files and notes, and every cited page opens. If the run fails for a cause outside this card, use the second one.
- [ ] **Step 4: Record what missing headings cost.** In the section of Task 13, from the stored map and the outline: number of topics, how many cite a file with pages and how many a note, how many distinct headings the index holds of each kind next to those of `default` (the spec's figures are 605 of 644 for paged files and 48 of 184 for notes), and the number of runs used. No titles, no file names.
- [ ] **Step 5: Clean up and commit.** Stop the server you started, delete the temporary home, and remove `bench/reference` from this checkout: it is a copy. `git status` is clean after the commit, whose message says which commit each check ran on, what was run and what was seen.
