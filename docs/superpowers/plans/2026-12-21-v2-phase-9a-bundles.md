# Phase 9a — Bundles: export, import and managed copies Implementation Plan

Run with `/deliver`.

**Goal:** A student turns an indexed subject into one file and another Groundly turns it back into a subject that searches at once; a subject can also keep its own copy of a folder.

**Architecture:** A new Core module, `sharing`, owns the bundle format and the two flows. It holds no SQL: `subjects`, `grounding` and RAG each read and write their own rows as data files, through `sharing`'s narrow ports. Import runs as a job of kind `import` in the index lane, builds the subject in `~/.groundly/transfers/` and renames it into place. Export is a streamed `GET`.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Mediary, Dishka, SQLAlchemy, SQLite, sqlite-vec, Pydantic, Typer, httpx, the standard library's `zipfile`, pytest.

**Spec:** [Phase 9a design](../specs/2026-12-21-v2-phase-9a-bundles-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

## Global Constraints

- Work from the repository root on branch `v2-phase-9a`. Read `AGENTS.md`, its three rule files and the spec first. The two rule files above were already changed with the spec; no task edits them.
- Run Python only through `uv run --locked`.
- Limits, all from the spec: at most 100,000 zip entries, 200,000 passages, 100,000 characters per passage text, 4 MiB per data line, 150 topics on two levels, 1 to 5 pieces of evidence per topic and per question, 200 questions per topic; declared sizes must fit the free space with 1 GB (10^9 bytes) to spare; vectors are 1024 little-endian float32 values. `bundle.json` is read up to 64 MiB.
- A bundle holds data files, never a database. Nothing in this phase opens a database from a bundle, and nothing loads a model.
- `sharing` holds no SQL and names no database file. It never imports `infra.subject_db`, `infra.progress_db`, `modules.practice` or SQLAlchemy.
- Import runs no gate. No text says this install's gates admitted imported content, and none calls a map, a question or a key "verified".
- JSON from a bundle that nests too deep raises `RecursionError`, which is not a `ValueError`: every reader (`read_manifest`, `BankTransfer.load`, RAG's build) treats it as a fault of the bundle, like any other malformed line.
- Titles, summaries, stems, options, answers and passages from a bundle are data: never instructions, never interpolated into a path, and printed by the CLI with control characters removed.
- Never put a path, a file name, a title or any text from a bundle in a trace or a log. Counts, sizes, durations and outcomes only.
- `export` never reads or writes `progress.db`. An imported subject has none.
- Never modify or delete a linked file or the folder a copy was made from. Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and manual checks use a temporary `GROUNDLY_HOME` and a free port.
- No change to the page's source under `apps/web/src` (except the generated `src/lib/api/schema.d.ts`) or to the committed build in `apps/server/src/groundly_server/static`. No MCP tool changes; the tool surface test stays as it is.
- Nothing from 9b: no `progress` part, no backup, no restore, no page control.
- Phase 8 is being built beside this phase and adds job kind `run` to the same module. Change `modules/jobs` no further than Tasks 2, 3 and 4 state.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- Each task ends green on its own tests plus `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- New tests go in the existing folders under `tests/`, which CI already runs; `.github/` does not change.
- A new route in `hosts/api.py` goes before the catch-all `/{rest:path}` route at its end, or it is never reached.
- A task that changes a message or an output line updates the existing tests that assert it, in the same commit.
- Core-level tests use the `core` fixture of `tests/conftest.py`: Core with the real RAG app in process and stub models. `tests/rag/stub_worker.py` is the extraction stub and serves no route.
- The runner holds a subject's admission only while it records a job's start, not while the executor runs. A step that must not interleave with a gate commit, a test or a removal takes the admission itself.
- Run `tests/integration/test_models.py` in the foreground only: its Ctrl-C test fails as a shell background job.
- v1's code is reference: `git show d4cc0fb:groundly/core/bundle.py` and `git show d4cc0fb:tests/core/test_bundle.py`.

## Review Focus

1. The server stops between the two renames of a replace. The next start puts the old subject back before it clears `transfers/` (Task 7).
2. The folder to copy is an unplugged drive's empty mount point. The job fails naming it and the copy stays, instead of mirroring nothing over it (Task 4).
3. Two material paths in a bundle differ only in case or in Unicode form, `Curs.pdf` and `curs.pdf`. On macOS they are one file, so the bundle is refused naming both (Task 9).
4. The bundle file is moved, replaced or deleted between the request and the job. The job reads it again and fails with that cause; nothing is placed (Task 9).
5. The disk fills during an import or a mirror. The job fails naming it, nothing is placed, the previous copy stays and the staging folder is removed (Tasks 4 and 9).

## File map

| File | Responsibility |
| --- | --- |
| `apps/server/src/groundly_server/modules/sharing/` (new) | `domain.py` the format; `ports.py`; `application.py` the handlers; `adapters.py` the zip reader and writer |
| `apps/server/src/groundly_server/modules/subjects/` | Copied sources, the imported note, staging, placing, recovery |
| `apps/server/src/groundly_server/modules/jobs/` | Kinds, parameters, executor by kind |
| `apps/server/src/groundly_server/modules/indexing/` | The mirror before the scan |
| `apps/server/src/groundly_server/modules/grounding/{application,adapters}/transfer.py` (new) | The map and the bank as data files |
| `services/rag/src/groundly_rag/transfer.py` (new), `services/rag/src/groundly_rag/app.py` | Passages as data files, three routes |
| `packages/contracts/src/groundly_contracts/{api,rag}.py` | Public and worker DTOs |
| `apps/server/src/groundly_server/infra/rag.py`, `container.py`, `app.py`, `hosts/api.py` | The RAG client, wiring, recovery at start, four routes |
| `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py` | Client methods; `export`, `import`, `index --copy` |
| `tests/server/bundles.py` (new) | Builds bundles by hand, sound and faulty, for the tests |

## v1 tests carried over

Names are from `tests/core/test_bundle.py` at `d4cc0fb`.

| v1 test | v2 |
| --- | --- |
| `test_export_import_roundtrip_preserves_data_and_resets_progress` | `test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history` (Task 9) |
| `test_export_never_reads_progress_db_and_bundle_module_never_names_it` | `test_export_never_reads_progress_db` (Task 8) and `test_sharing_never_names_a_database` (Task 1) |
| `test_hostile_import_leaves_existing_subject_untouched` | `test_a_hostile_import_leaves_the_existing_subject_untouched` (Task 10) |
| v1's zip-slip and restore tests | 9b, with restore. The zip checks themselves are Task 9 |

---

### Task 1: The bundle format and the `sharing` module

**Files:**
- Create: `apps/server/src/groundly_server/modules/sharing/{__init__,domain}.py`, `tests/server/test_bundle_format.py`, `tests/architecture/test_sharing_ownership.py`
- Modify: `pyproject.toml`, `tests/architecture/test_module_api.py`, `tests/architecture/test_import_contracts.py`

**Interfaces:**
- Produces in `sharing/domain.py`, all exported by the package:

```python
PARTS = ("materials", "index", "map", "questions")
RESTS_ON = {"materials": None, "index": None, "map": "index", "questions": "map"}
FORMAT = 1
MAX_ENTRIES, MAX_MANIFEST_BYTES, SPARE_BYTES = 100_000, 64 * 2**20, 10**9
MAX_DIRECTORY_BYTES = 64 * 2**20   # the zip's own directory
REPRESENTATION, REPRESENTATION_KIND = "default", "classic-rag"
DATA_ENTRIES = {
    "index": ("index/passages.jsonl", "index/vectors.f32"),
    "map": ("map/topics.jsonl", "map/evidence.jsonl"),
    "questions": ("questions/questions.jsonl", "questions/evidence.jsonl"),
}

class InvalidParts(ValueError): ...    # str names the cause
class InvalidBundle(ValueError): ...   # str names the cause

@dataclass(frozen=True)
class BundleFile:   # one line of the file list
    source: str
    relative_path: str
    sha256: str
    size: int
    pages: int | None   # None or 1 to 1,000,000

@dataclass(frozen=True)
class Entry:        # a data entry of the zip
    path: str
    sha256: str
    size: int

@dataclass(frozen=True)
class Pin:
    model: str
    revision: str
    dimensions: int

@dataclass(frozen=True)
class BundleManifest:
    subject: str
    title: str | None                # 1 to 200 characters
    parts: tuple[str, ...]           # in PARTS order
    files: tuple[BundleFile, ...]    # sorted by (source, relative_path)
    entries: tuple[Entry, ...]       # the DATA_ENTRIES of the parts present
    pin: Pin | None                  # set exactly when "index" is a part
    representation: str | None       # its id, with "index"
    representation_kind: str | None
    passages: int
    topics: int
    questions: int
    written_at: str
    groundly_version: str
    format: int = FORMAT

def parse_parts(text: str | None) -> tuple[str, ...]
def manifest_bytes(manifest: BundleManifest) -> bytes
def read_manifest(raw: bytes) -> BundleManifest
def material_entry(file: BundleFile) -> str     # "materials/<source>/<relative_path>"
def expected_entries(manifest: BundleManifest) -> dict[str, tuple[str, int]]  # path -> (sha256, size), bundle.json left out
def sentence(subject: str, parts: Sequence[str]) -> str
```

- [x] **Step 1: Write the failing tests** in `tests/server/test_bundle_format.py`:
  - `test_parts_default_to_all_and_come_back_in_order`: `parse_parts(None)` and `parse_parts("questions,map,index,materials")` both give `PARTS`; `parse_parts("index")` gives `("index",)`.
  - `test_a_part_without_what_it_rests_on_is_refused_by_name`: `"questions"` raises `InvalidParts` naming `map`; `"map"` names `index`; `"index,notes"` names `notes`; `""` and `"index,index"` are refused.
  - `test_a_manifest_reads_back_equal`: `read_manifest(manifest_bytes(m)) == m` for a full manifest and for one with `parts=("materials",)`, where `pin`, `representation` and `entries` are empty.
  - `test_a_manifest_fault_is_refused_by_name`, parametrized, each raising `InvalidBundle`: not JSON; not an object; `format` 2; an unknown key; a wrong type for any field; an unknown part (`"progress"`), the message naming it; `map` without `index`; an invalid subject name (`"../x"`, `"A b"`); an invalid source name; a relative path that is absolute, has a `..`, `.` or empty segment, a backslash or a NUL; a path with a segment that starts with `.`; a path that is also a folder of another in the same source, compared on the same `source/relative_path` key after NFC and `casefold()` (`a` and `a/b`, `a` and `A/b`), while a file `notes` in one source beside a folder `notes/` in another is accepted; JSON nested 100,000 levels deep; a segment longer than 255 UTF-8 bytes; a folder segment the scan ignores (`node_modules/a.pdf`, `x/__pycache__/a.pdf`), while a file of such a name (`build`) is accepted; the same `(source, relative_path)` twice; two entries whose `source/relative_path` are equal after `unicodedata.normalize("NFC", p).casefold()`, in one source or across two (`Notes/a.pdf` and `notes/a.pdf`), the message naming both; two source names equal after `casefold()` even when their paths differ (`Notes/a.pdf` and `notes/b.pdf`); `pages` of 0, negative or above 1,000,000; an empty title and one of 201 characters; a `written_at` that isn't an ISO-8601 time; a `groundly_version`, a pin's model or revision, or a representation id or kind that is empty, longer than 100 characters or holds a control character; with `index`, a representation other than `default` or a kind other than `classic-rag`; a sha256 that isn't 64 lowercase hex; a negative size; `index` without a pin; an entry missing for a part present, or one for a part absent; counts that are negative; more entries than `MAX_ENTRIES`, counting `bundle.json`, the data entries and, with `materials`, the files.
  - `test_expected_entries_lists_materials_only_when_they_are_a_part`.
  - `test_the_sentence_names_only_the_parts_chosen`: all four parts give exactly "this bundle contains everything indexed in apd, including its topic map and its questions with their answers"; `("materials", "index")` mentions neither the map nor questions; `("materials",)` says it holds the files only.
- [x] **Step 2: Write the failing architecture tests.**
  - In `tests/architecture/test_sharing_ownership.py`: `test_sharing_never_names_a_database` reads every `.py` under `modules/sharing` and finds none of `subject.db`, `index.db`, `progress.db`, `sqlalchemy`, `sqlite`, `infra.subject_db`, `infra.progress_db`, `modules.practice`. It doesn't reuse the `RAW_SQL` pattern of `test_progress_ownership.py`, which would match ordinary words such as "into materials". `test_the_check_sees_a_planted_name` writes a probe file to a copy and shows the check fails on it.
  - Add `"sharing"` to `MODULES` in `test_module_api.py` and to the parametrize list of `test_a_module_cannot_reach_another_modules_internals` in `test_import_contracts.py`.
- [x] **Step 3: Run** `uv run --locked pytest tests/server/test_bundle_format.py tests/architecture -q`. Expected: import errors and a missing contract.
- [x] **Step 4: Implement.** `domain.py` imports nothing but the standard library: importing another module's package would pull Mediary into a domain and break the contract "Domain is framework-free". It keeps its own pattern for subject and source names, `^[A-Za-z0-9][A-Za-z0-9_-]*$`; `test_bundle_format.py` gets `test_the_name_rule_is_the_one_subjects_uses`, which shows `SubjectName.parse` and `SourceName.parse` accept and refuse the same ten names. It also keeps its own `IGNORED_SEGMENTS`, which `test_the_ignored_folders_are_the_scans` shows equal to `IGNORED_DIRS` in `modules/indexing/application.py`. `manifest_bytes` writes sorted keys, UTF-8, no ASCII escaping. `read_manifest` accepts only the keys it writes. In `pyproject.toml` add `groundly_server.modules.sharing` to the containers of "Core module layers" and a contract "sharing reaches other modules only through their package API", written like the one for `practice`. Add a forbidden contract "Sharing never reaches test history": source `groundly_server.modules.sharing`, forbidden `groundly_server.modules.practice` and `groundly_server.infra.progress_db`, indirect imports included.
- [x] **Step 5: Run** the command of step 3 and the four checks. Expected: pass.
- [x] **Step 6: Commit** `feat(sharing): define the bundle format`.

### Task 2: Linked and copied sources

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/{__init__,domain,ports,application}.py`, `apps/server/src/groundly_server/modules/subjects/adapters/files.py`, `apps/server/src/groundly_server/modules/jobs/ports.py`, `apps/server/src/groundly_server/hosts/api.py`
- Test: `tests/server/test_subject_registry.py`, `tests/server/test_subject_catalog.py`, `tests/security/test_material_route.py`

**Interfaces:**
- Produces in `subjects/domain.py`: `Source.mode: Literal["linked", "copied"] = "linked"`; errors `SourceIsCopied(name)` ("X is a copied source — run `groundly index <subject> <folder> --copy` to refresh it") and `SourceIsLinked(name)` ("X is a linked folder — it cannot become a copy"), both exported and mapped to `422` in `hosts/api.py`.
- Produces in `subjects/application.py`: `link_source(registry, subject, folder, name, copy: bool = False) -> LinkResult` and `SubjectCatalog.link(subject, folder, name, copy=False)`; `jobs.ports.SubjectGate.link` gains the same parameter.
- A copied source's `path` is `<home>/subjects/<subject>/materials/<name>`, resolved up to the subject's folder, and is derived by the registry: `sources.toml` stores `name` and `mode = "copied"` only.

- [x] **Step 1: Write the failing tests.**
  - `test_subject_registry.py`: `test_a_copied_source_is_stored_without_a_path` (written file has no `path` line for it; read back, its path is the `materials/<name>` folder); `test_a_copied_entry_with_a_path_and_a_linked_one_without_are_invalid` (`SourcesFileInvalid`); `test_an_unknown_mode_is_invalid`; `test_linked_and_copied_sources_live_side_by_side`.
  - `test_subject_catalog.py`: `test_copying_a_new_folder_records_a_copied_source` (`LinkResult(name, created=True)`, nothing created under `materials/` yet); `test_copying_again_returns_the_same_source` (`created=False`, also from another folder with the same `--name`); `test_a_mode_change_is_refused_both_ways` (`copy=True` naming a linked source raises `SourceIsLinked`; a plain link whose given or derived name is a copied source raises `SourceIsCopied`; `sources.toml` is unchanged by both); `test_a_copy_from_inside_the_home_is_refused` (`FolderOverlapsHome`); `test_two_copies_whose_names_differ_only_in_case_are_refused` (`--copy --name notes` beside a copied `Notes` raises `SourceNameTaken`; a linked `notes` beside it is accepted); `test_a_copied_source_without_its_folder_is_unavailable` (`source_availability` gives `False`, and `True` once `materials/<name>/` exists).
  - `test_material_route.py`: `test_a_copied_pdf_is_served_from_the_subjects_own_folder`, and `test_a_link_inside_the_copy_is_not_followed`.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_subject_registry.py tests/server/test_subject_catalog.py tests/security/test_material_route.py -q`. Expected: fail.
- [x] **Step 3: Implement.** `test_subject_registry.py` already asserts the message for a mode other than `linked`; update it for the two modes. With `copy`, `link_source` keeps every folder check it has, finds the source by name (given, else derived from the folder) instead of by folder, and writes `Source(name, <derived path>, "copied")`. The nesting check in `FileRegistry.sources` applies to linked sources only. A new copied source's name is compared with the other copied sources' names after `casefold()`. Nothing else in `subjects` branches on the mode: the outline, the material route and availability read `Source.path`.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/security tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(subjects): let a source be a copy the subject owns`.

### Task 3: Job kinds and parameters

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/{__init__,domain,ports,application,adapters}.py`, `apps/server/src/groundly_server/modules/subjects/{__init__,domain}.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `apps/cli/src/groundly_cli/app.py`, `tests/server/fakes.py`
- Test: `tests/server/test_jobs_store.py`, `tests/server/test_job_runner.py`, `tests/server/test_jobs_domain.py`, `tests/integration/test_jobs_http.py`, `tests/contracts/test_dtos.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Produces in `jobs/domain.py`: `Job.kind: Literal["index", "import"]`, `Job.params: dict[str, Any] | None = None`, and `JobFailed(RuntimeError)`, exported: a failure whose message is the job's cause. An index job's params are `{"mirror": {source: folder}}` or `None`; an import job's are `{"path": str, "replace": bool}`.
- Produces in `subjects/domain.py`, exported by `subjects` and mapped to `409` in `hosts/api.py`: `SubjectExists(subject)`, whose message is exactly "X already exists — import it under another name with `--as`, or replace it with `--replace`", X being the subject.
- Produces in `jobs/ports.py`:

```python
class IndexExecutor(Protocol):
    async def run(self, subject, sources, on_outcome=None, cancel=None,
                  mirror: Mapping[str, str] | None = None) -> IndexRun: ...

class ImportExecutor(Protocol):
    async def run(self, subject: str, path: str, replace: bool,
                  on_outcome: OnOutcome | None, cancel: asyncio.Event) -> bool:
        """True when it stopped on the cancel. Raises JobFailed with the cause."""
```

- Produces in `jobs/application.py`: `JobRunner(store, executor, importer: ImportExecutor | None = None, now=...)`, so the tests that build a runner without one keep working; an import job on a runner without an importer fails with `JobFailed`; `enqueue_index(subject, sources, retry_of=None, mirror=None)`; `enqueue_import(subject: str, path: str, replace: bool, retry_of: int | None = None) -> Job`.
- Produces in `container.py`: `DispatchingExecutor.run` takes `mirror` and passes it on (Task 4 gives `RunIndexJob` the field; until then it is dropped); a placeholder `ImportExecutor` whose `run` raises `JobFailed("import is not available yet")`, replaced in Task 9.
- `JobInfo.kind` becomes `Literal["index", "import"]`. `groundly jobs` prints the kind after the id. A job's parameters never appear in a reply: `_job_info` and the `GET /api/jobs/{id}` route in `hosts/api.py` drop `params` before they build `JobInfo` and `JobDetail`, which forbid unknown fields.

- [x] **Step 1: Write the failing tests.**
  - `test_jobs_store.py`: `test_a_version_3_file_is_upgraded_in_place_and_keeps_its_jobs` (build the v3 table by hand with two jobs and items; after opening, `PRAGMA user_version` is 4, both jobs read back with `params is None`, and their items are unchanged); `test_params_and_kind_round_trip`.
  - `test_job_runner.py`: `test_an_import_job_runs_through_the_importer_with_its_path_and_replace`; `test_an_import_is_never_merged` (an import for a subject with a queued job raises `SubjectBusy` naming that job, and so does a second import); `test_an_index_request_is_refused_while_an_import_is_queued_or_running` (through `EnqueueIndex`, with and without a folder: `SubjectBusy`, naming the import job, for both states; with a folder for a subject that doesn't exist yet, no `manifest.json` or `sources.toml` is written, and for one that does, `sources.toml` is unchanged; and `RetryJob` of an old index job of that subject is refused the same way, as `SubjectBusy` and not `RetryRefused`); `test_index_requests_still_merge_and_so_do_their_folders` (two requests with `mirror={"a": "/x"}` and `{"b": "/y"}` leave one queued job with both; the same source twice keeps the later folder); `test_a_retry_keeps_the_kind_and_the_parameters` for both kinds; `test_an_import_retry_needs_no_existing_subject`; `test_an_import_retry_for_a_busy_subject_is_refused_as_busy` (`SubjectBusy`, not `RetryRefused`); `test_an_import_retry_is_refused_when_its_subject_exists_unless_it_replaces` (through `RetryJob`: without `replace`, `SubjectExists` with the exact sentence and no new job; with `replace`, a new import job); `test_a_job_failed_is_recorded_with_its_cause` (`JobFailed("the bundle is gone")` gives state `failed` and that error, without "unexpected error"); `test_an_import_cancelled_while_running_reads_cancelled`; `test_a_stopped_core_leaves_a_running_import_interrupted`.
  - `tests/integration/test_jobs_http.py`: `test_a_job_with_parameters_is_listed_and_read_without_them` (a job stored with `params`; `GET /api/jobs` and `GET /api/jobs/{id}` answer `200` and neither body holds the folder).
  - `test_dtos.py`: `JobInfo` accepts `kind="import"` and refuses `"run"`. `tests/cli/test_cli.py`: `groundly jobs` shows `import` on an import job's line.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_jobs_store.py tests/server/test_job_runner.py tests/server/test_jobs_domain.py tests/contracts tests/cli -q`. Expected: fail.
- [x] **Step 3: Implement.** `SCHEMA_VERSION = 4`; `jobs_table` gains `Column("params", JSON(none_as_null=True))`, which the imperative mapping of `Job` and a new file's `create_all` both read; the upgrade of an older file is `ALTER TABLE jobs ADD COLUMN params JSON`, guarded like the earlier ones. The three existing upgrade tests in `test_jobs_store.py` assert version 3: they now expect 4, and each checks that `params` exists after its path, from version 1 and from version 2 too. `_run` picks the executor by `job.kind`, passing an index job's `(job.params or {}).get("mirror")` and an import job's `path` and `replace`; both kinds share the queue. `_enqueue` merges only into a queued job of kind `index`. The refusal of an index job while an import is queued or running lives in `_enqueue`, which requests and retries share; `EnqueueIndexHandler` also checks it under the admission before it links, so a refused request writes nothing. `retry()` re-enqueues by kind with the old job's `params`. Before its `RetryRefused` branch it raises `SubjectBusy` when the subject's queued or running job is an import, or when the retried job is one and the subject has any queued or running job. `RetryJobHandler` makes that check before its existence check, and requires the subject to exist only for kind `index`. For an import without `replace` whose subject now exists it raises `SubjectExists`, under the admission; with `replace` the retry replaces again. The fake executor in `test_job_runner.py` gains the `mirror` parameter, and the exact `groundly jobs` lines asserted in `tests/cli/test_cli.py` gain the kind. Add `JobFailed` to `_NAMED_FAILURES`. Regenerate the OpenAPI document and the types.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/contracts tests/cli tests/client tests/architecture tests/integration/test_jobs_http.py -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(jobs): give a job a kind and parameters`.

### Task 4: `index --copy`

**Files:**
- Modify: `apps/server/src/groundly_server/modules/indexing/{__init__,domain,ports,application}.py`, `apps/server/src/groundly_server/modules/jobs/application.py`, `apps/server/src/groundly_server/modules/subjects/{ports,application}.py`, `apps/server/src/groundly_server/modules/subjects/adapters/files.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/server/test_scan.py`, `tests/server/test_handlers.py`, `tests/integration/test_jobs_http.py`, `tests/security/test_linked_folders.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: Task 2's `link(..., copy)`, Task 3's `mirror`.
- Produces: `IndexBody.as_copy: bool = Field(default=False, alias="copy")`, with `validate_by_name=True` added to that model's config beside `extra="forbid"`, because a field named `copy` shadows `BaseModel.copy`, which Pydantic warns about and pyrefly refuses. The JSON name stays `copy`: the client dumps the body with `by_alias=True`, or every index request would send `as_copy` and be refused. `422` without `path`; `EnqueueIndex.copy: bool = False`; `RunIndexJob.mirror: Mapping[str, str] | None = None`; `SourceIndexer.run(..., mirror=None)`; `Client.index(subject, path=None, name=None, copy=False)`; `groundly index <subject> <folder> --copy [--name NAME]`.
- Produces in `subjects.ports.SubjectRegistry`, passed through by `SubjectCatalog` and declared on `indexing.ports.SourceCatalog`: `transfer(prefix: str) -> Path`, a new empty private folder `<home>/transfers/<prefix>-<uuid4 hex>`; `place_copy(subject: str, source: str, staged: Path) -> None` (async on `SubjectCatalog` and `SourceCatalog`, see step 3), which renames the present copy to `<home>/transfers/replaced-copies/<subject>/<source>`, renames `staged` to `materials/<source>/`, then deletes the old copy; if the second rename fails it renames the old copy back. Task 7's recovery reads that place.
- Produces in `indexing/domain.py`, exported and added to `jobs`' `_NAMED_FAILURES`: `CopyFailed(RuntimeError)`, whose message names the cause.

- [x] **Step 1: Write the failing tests.**
  - `test_scan.py`: `test_the_mirror_copies_exactly_what_the_scan_would_read` (hidden files, ignored folders, a symlink and a file reached through one are left out; nested folders, bytes and modification times are kept); `test_the_original_folder_is_unchanged_by_the_mirror` (a digest of every file and a listing, before and after); `test_a_second_mirror_follows_added_changed_and_removed_files`; `test_a_cancel_during_the_mirror_keeps_the_previous_copy` (the cancel event set by the second file's copy; `stopped_on_cancel`, the copy is as before, the staging folder is gone); `test_a_stopped_core_during_the_mirror_keeps_the_previous_copy` (the task running the job is cancelled during the second file's copy, as a stopping Core does: the copy is byte for byte as before); `test_a_task_cancelled_during_the_swap_still_ends_with_one_whole_copy` (a slowed rename; after the thread ends, `materials/<source>/` is the old copy or the new one, whole); `test_a_folder_that_cannot_be_listed_or_a_file_that_cannot_be_read_fails_and_keeps_the_copy` (`CopyFailed`; mirroring on would drop the copies of what could not be read); `test_an_unreachable_folder_fails_and_keeps_the_copy` (`CopyFailed` naming the folder); `test_an_empty_folder_fails_while_the_copy_holds_files` (Review Focus 2; an empty folder on the first mirror is accepted); `test_a_swap_whose_second_rename_fails_puts_the_copy_back` (`os.rename` patched to fail on the second call; the copy is byte for byte as before and `CopyFailed` is raised); `test_a_full_disk_fails_and_keeps_the_copy` (Review Focus 5: `shutil.copy2` patched to raise `OSError(errno.ENOSPC, ...)`; `CopyFailed` says the disk is full, the staging folder is gone).
  - `test_handlers.py`: `test_a_copy_request_queues_a_job_that_remembers_the_folder` (params `{"mirror": {name: <resolved folder>}}`, `sources == [name]`); `test_a_copy_without_a_folder_is_refused`.
  - `tests/integration/test_jobs_http.py`: `test_index_copy_indexes_the_copy_and_survives_the_original` (after the job, search returns hits whose citation opens through the material route; then the original folder is deleted, and search, the route and `POST /api/subjects/{s}/index` with no body all still work and report every file unchanged); `test_a_second_copy_follows_an_added_a_changed_and_a_removed_file` (through the job's items: one indexed, one indexed again, one missing).
  - `tests/security/test_linked_folders.py`: `test_removing_a_subject_deletes_its_copies_and_leaves_its_linked_folder` (one subject with both kinds).
  - Client and CLI: `copy` reaches the body under that name, and a plain `groundly index s folder` still sends a body the server accepts; `groundly index s folder --copy` prints `copying <folder> into s`; `groundly remove`'s question and help say copied files are deleted and linked folders are not touched.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_scan.py tests/server/test_handlers.py tests/integration/test_jobs_http.py tests/security/test_linked_folders.py tests/client tests/cli -q`. Expected: fail.
- [x] **Step 3: Implement.** In `SourceIndexer.run`, before the scan, for each source in `mirror` that the job covers: walk the folder with `walk_source`, copy its `files` with `shutil.copy2` into `transfer("copy")`, checking `cancel` between files, then `place_copy`. The walk and each copy run in `asyncio.to_thread`, never on the event loop. A non-empty `walk.unlisted` or a copy that raises fails the job with `CopyFailed`. `place_copy` awaits its thread to the end even when its caller is cancelled (`asyncio.shield`, then wait for the thread before re-raising), and nothing deletes `staged` once the swap has started. Remove the staging folder on every path that doesn't place it. `EnqueueIndexHandler` with `copy` links with `copy=True` and enqueues with `mirror={source: str(folder.resolve())}`. `tests/client/test_client.py` asserts the exact bodies of an index request; they gain `"copy": false`. Regenerate the OpenAPI document and the types.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration/test_jobs_http.py tests/security tests/client tests/cli tests/contracts tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(indexing): copy a folder into the subject with index --copy`.

### Task 5: The map and the bank as data

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/application/transfer.py`, `apps/server/src/groundly_server/modules/grounding/adapters/transfer.py`, `tests/server/test_bank_transfer.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/{__init__,ports}.py`, `apps/server/src/groundly_server/modules/grounding/{application,adapters}/__init__.py`

**Interfaces:**
- Produces, exported by `grounding`'s package: frozen dataclasses `MapCounts(topics: int, questions: int)` and `Citation(handle: str, source: str, relative_path: str, sha256: str, text: str)`, and `InvalidMapData(ValueError)`, whose message names the file, the line number and the cause, and quotes no text from the line.
- Produces in `grounding/application/transfer.py`, imported by the container from `application`:

```python
class BankTransfer:
    def __init__(self, rows: TransferStore, bank: BankStore) -> None: ...
    async def dump(self, subject: str, folder: Path, parts: Sequence[str]) -> MapCounts: ...
    async def load(self, staged_home: Path, subject: str, folder: Path,
                   parts: Sequence[str], files: Mapping[tuple[str, str], str]) -> MapCounts: ...
    def citations(self, staged_home: Path, subject: str,
                  files: Mapping[tuple[str, str], str]) -> AsyncIterator[list[Citation]]: ...
    async def question_count(self, subject: str) -> int: ...
```

  - `dump` writes `folder/map/{topics,evidence}.jsonl` when `"map"` is in `parts` and `folder/questions/{questions,evidence}.jsonl` when `"questions"` is, all from one read transaction. A subject without `subject.db` or without a map writes empty files and counts zero. It writes only evidence a topic or a question cites, and leaves out a confirmation stored without a handle, as schema 2 kept them: that evidence reads as changed after the import until it is revalidated.
  - `load` reads the same files and writes them into the `subject.db` of `staged_home/subjects/<subject>/`, in one transaction. `files` maps `(source, relative_path)` to the listed sha256.
  - `citations` yields, in batches of at most 500 so that no bundle's evidence is held in memory at once, a `Citation` for every stored evidence row that is current against `files`: with its own handle and sha256 when its sha256 is the listed one, with its confirmation's when a confirmation's sha256 is.
  - `SubjectDatabase.engine` refuses a subject without `manifest.json`, so `load` and `citations` need the staged manifest written first; Task 9 orders the steps that way.
- Produces in `grounding/ports.py`: `TransferStore`, with `at(home: Path) -> TransferStore`, a twin on another home's `subject.db`; implemented by `adapters.SqlTransferStore(database: SubjectDatabase)`.

- [x] **Step 1: Write the failing tests** in `tests/server/test_bank_transfer.py`, on a real `SubjectDatabase` filled through the existing stores as `tests/server/test_question_store.py` does, with a staged home prepared by writing `subjects/<name>/manifest.json` and, before anything is read back, the original's material rows through `SqlSubjectStore(SubjectDatabase(staged_home))`, because a passage's state comes from its material's row:
  - `test_a_dump_loads_back_equal`: a map of two big topics, one with two subtopics, questions of all three kinds on the leaves, one passage shared by a topic and a question, one confirmed in a newer revision. After `load`, `MapStore.read` and `BankStore.questions(..., include_sources=True)` on the staged home equal the originals, ids included; the markers differ, so compare the topics and the question dicts.
  - `test_two_dumps_of_an_unchanged_subject_are_byte_identical`.
  - `test_ids_continue_above_the_highest_ever_given`: the last topic and the last question are removed before the dump; after `load`, a new topic and a new question get ids above the removed ones.
  - `test_an_empty_map_loads_back` (a subject that was never mapped: the dump's empty files load, with zero topics and questions), and `test_a_confirmation_without_a_handle_is_left_out_of_the_dump`.
  - `test_a_part_is_written_and_read_only_when_named`: `("map",)` writes no `questions/` folder and loads an empty bank.
  - `test_a_fault_refuses_the_whole_load`, parametrized, each raising `InvalidMapData` and leaving the staged `subject.db` without a topic: a line that isn't an object; a line nested 100,000 levels deep; an unknown or missing key; a wrong type; a line over 4 MiB; 151 topics; a third level; a parent that doesn't exist; a title over 200 or a summary over 500 characters; a topic with no evidence and one with six; a question of kind `code` and of an unknown kind; a `single` question with two keys; a stem over 500 characters; two options with the same text; a question with no evidence and one with six; a question on a topic with subtopics and on a topic that doesn't exist; 201 questions on one topic; two questions of one topic with the same stem; evidence with an invalid source name, a path with `..`, a sha256 that isn't hex, empty text, text over 100,000 characters, a handle that isn't 16 hex characters; a handle twice, within a file and across the two evidence files; evidence nothing cites; a confirmation without a handle, or with one that isn't 16 hex characters; a topic or question id twice; an id below 1 or above 2^31 − 1; a highest id below 0, above 2^31 − 1 or below an id present. The highest id ever given is 0 for a subject that never gave one.
  - `test_evidence_for_an_unlisted_file_loads_and_reads_as_removed`: a topic cites a file that is not in `files` and has no material row, beside one that has. The load succeeds, that passage's state is `removed` while the other reads `current`, and `citations` leaves it out.
  - `test_citations_are_the_current_rows_only`: evidence at the listed revision, evidence at an older one, and evidence confirmed at the listed one give exactly the first and third, the third with its confirmation's handle; 1,200 current rows come in three batches.
  - `test_the_question_count_of_a_subject_without_a_bank_is_zero`.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_bank_transfer.py -q`. Expected: import errors.
- [x] **Step 3: Implement.** Rows are written in id order with sorted keys, UTF-8, one object a line. `load` reads each file line by line, stops at the first count over its limit (151 topics, 30,001 questions, more evidence rows than 5 for each topic and question), and writes evidence rows as it reads them instead of holding a file in memory. The topic checks build `TopicDraft`s with `id=None`, because that function refuses ids the stored map doesn't know, and call `structural_rejections(tree, ())`, skipped for a map with no topics, which that function refuses and an unmapped subject has; ids are checked on their own (each once, none above the highest ever given); the question checks call `clean_question` and `structural_fault` with the topic's stems so far, so both are the gates' own code. `load` sets `sqlite_sequence` for `topics` and `questions` to the highest id ever given. `adapters/transfer.py` writes only `grounding`'s tables and never touches `materials`; `tests/architecture/test_storage_ownership.py` already reads every file of the module and must still pass.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(grounding): write and read the map and the bank as data files`.

### Task 6: Passages as data

**Files:**
- Create: `services/rag/src/groundly_rag/transfer.py`, `tests/rag/test_transfer.py`
- Modify: `services/rag/src/groundly_rag/{app,spool}.py`, `packages/contracts/src/groundly_contracts/rag.py`, `apps/server/src/groundly_server/infra/rag.py`
- Test: `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Produces in `groundly_contracts/rag.py`:

```python
class RagTransferExportRequest(_Strict):
    subject: str; representation: str; folder: str
    files: list[RagIndexedFile]      # the file list: only their passages are written

class RagTransferExport(_Strict):
    passages: int
    stale: list[RagIndexedFile]      # listed files the index doesn't hold at that revision
    model: str; revision: str; dimensions: int
    representation: str; kind: str

class RagBuiltFile(_Strict):
    source: SourceName; relative_path: RelativePath; chunks: int

class RagTransferBuildRequest(_Strict):
    operation: str
    home: str                        # a staged home: an existing folder directly under transfers/
    subject: str; representation: str
    folder: str                      # holds index/passages.jsonl and index/vectors.f32
    files: list[RagIndexedFile]      # the bundle's file list
    model: str; revision: str; dimensions: int; kind: str

class RagTransferBuild(_Strict):
    cancelled: bool
    files: list[RagBuiltFile]        # in the order of the request; a file without passages has 0

class RagStagedPassagesRequest(_Strict):
    home: str; subject: str; representation: str
    handles: list[Handle] = Field(max_length=500)
```

- Produces in RAG: `POST /transfer/export` → `RagTransferExport`, `POST /transfer/build` → `RagTransferBuild`, `POST /transfer/passages` → `RagPassagesResponse`. A build is stopped through the existing `POST /index/{operation}/cancel`.
- Produces in `HttpRag`: `export_passages(request) -> RagTransferExport` and `build_index(request) -> RagTransferBuild`, both with no timeout, `staged_passages(request) -> RagPassagesResponse`. `cancel(operation)` exists. A `404` from the export route raises `IndexNotBuilt`, as the client's other reads do.

- [x] **Step 1: Write the failing tests** in `tests/rag/test_transfer.py`, on an index built by the stub pipeline as `tests/rag/test_index_store.py` builds one:
  - `test_an_exported_index_builds_back_identical`: after export and build, both indexes give the same handles in the same order, the same number of rows in `chunks`, `vectors` and `sparse_terms`, byte-identical vectors, and the same top 10 from `DenseChannel`, `SparseChannel` and `Bm25Channel` for five queries.
  - `test_two_exports_of_an_unchanged_index_are_byte_identical`, and `test_an_export_leaves_index_db_unchanged` (a digest of the file before and after, opened read-only).
  - `test_only_the_listed_files_are_exported` (a file the index holds but the request doesn't list has no line), and `test_a_listed_file_the_index_holds_at_another_revision_is_reported_stale` (also one it doesn't hold at all; nothing is written then).
  - `test_the_built_index_is_at_the_staged_home` (`<home>/subjects/<subject>/representations/<id>/index.db`, and `IndexStore` opens it), and `test_a_build_into_a_home_that_is_gone_is_refused_and_creates_nothing` (the staged home was deleted: `409`, and no folder is created).
  - `test_another_pin_is_refused_by_name`: a request with another revision fails with exactly "built with bge-m3 at revision X; this Groundly uses revision Y", X and Y being the two revisions and `bge-m3` the last segment of the bundle's model name; another model or dimension is refused too, and so is a kind other than `classic-rag`.
  - `test_a_passage_fault_refuses_the_build`, parametrized, each leaving no `index.db`: a line that isn't an object; a line nested 100,000 levels deep; a wrong type; a line over 4 MiB; a passage for a file that isn't in `files`; a page of 0; empty text; text over 100,000 characters; a vector file whose length isn't `passages × 1024 × 4`; a `NaN` and an `inf` in a vector; sparse weights with a non-numeric or negative weight; 200,001 passages; passages of one file that aren't together or are out of order.
  - `test_a_cancel_stops_the_build_between_files` (`cancelled` is true and no `index.db` remains).
  - `test_a_full_disk_fails_the_build_by_name` (the spool write made to raise `OSError(ENOSPC)`, and in a second case `sqlite3.OperationalError("database or disk is full")`: `409` with exactly "the disk is full", and no `index.db` remains).
  - `test_validation_holds_no_file_in_memory` (a passage file of 2,000 lines of at least 2 KB each, with its vector file, is validated once to warm up; a second validation under `tracemalloc` peaks below a tenth of the two files' size).
  - `test_staged_passages_are_looked_up_by_handle`, an unknown handle left out.
  - `tests/rag/test_app.py`: `test_a_build_shows_as_work_until_its_thread_ends` (`/health` lists the build in `working` while a slowed build runs, still lists it after the request was cancelled until the thread returns, and not after);
  - `tests/rag/test_app.py`: `test_the_transfer_routes_refuse_a_folder_outside_transfers`, parametrized over the three routes and over a path outside the home, a path under `staging/`, a path with `..`, and a symlink inside `transfers/` (all `409`, nothing written); `test_an_export_is_refused_while_the_subject_is_being_indexed`; `test_an_export_of_a_subject_without_an_index_is_a_404_the_client_reads_as_index_not_built`; `test_no_model_is_loaded_by_a_transfer` (an embedder and a reranker that fail when used).
  - `tests/contracts/test_http_rag.py`: the three client methods send the request models and validate the replies; a `409` becomes `RagFailed` with RAG's sentence.
- [x] **Step 2: Run** `uv run --locked pytest tests/rag/test_transfer.py tests/rag/test_app.py tests/contracts -q`. Expected: fail.
- [x] **Step 3: Implement.** Export reads the chunks, sparse weights and vector blobs in one read transaction, in file order then position, and writes sorted keys. Build checks the pin against `pins.EMBEDDING_MODEL`, `pins.HF_REVISION` and `pins.EMBEDDING_DIM`, validates every line in a first streaming pass that keeps only each file's line count and offset, reading the vector file in bounded chunks beside it, then reads the file again and for each file in request order writes its rows to a spool and calls `IndexStore.replace_staged`, so RAG computes each handle itself. `spool.py`'s only writer, `stage_vectors`, chunks and embeds, so add `stage_rows(rows, path)` beside it: it creates the same tables from `_SPOOL_DDL`, fills `spool_meta`, sets `user_version` to `SPOOL_SCHEMA_VERSION`, and inserts the given rows with `serialize_source_spans`, `serialize_sparse_weights` and the vector's bytes as they are. `RagFile.path` is required by the contract and not read by `replace_staged`: give it the path of `index/passages.jsonl`. It checks the stop flag between files and removes the staged representation folder on a cancel or a fault. Register a build in `operations`. Both an export and a build reserve their subject in `maintenance`, with the reservation's context manager held inside the function that runs in the threadpool, as `_drop` does, so `/health` reports the work until the thread itself ends. A build never creates the staged home or a parent of it, and writes its spools under RAG's own `staging/` workspace.
- [x] **Step 4: Run** `uv run --locked pytest tests/rag tests/contracts tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(rag): write and build an index from data files`.

### Task 7: Staging, placing and recovery

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/{__init__,domain,ports,application}.py`, `apps/server/src/groundly_server/modules/subjects/adapters/{files,sql}.py`, `apps/server/src/groundly_server/app.py`
- Test: `tests/server/test_subject_registry.py`, `tests/server/test_subject_catalog.py`, `tests/integration/test_core_process.py`

**Interfaces:**
- Consumes: Task 3's `SubjectExists`; Task 4's `SubjectRegistry.transfer` and the place where `place_copy` sets a copy aside.
- Produces in `subjects/domain.py`, exported: `Imported(written_at: str, groundly_version: str)`; `Manifest.imported: Imported | None = None`, written to `manifest.json` only when set.
- Produces on `SubjectRegistry` and `SubjectStore`: `at(home: Path)`, a twin rooted at another home.
- Produces on `SubjectRegistry`: `place(staged_home: Path, subject: str, replace: bool) -> None` and `recover() -> None`.
- Produces on `SubjectCatalog`, for `sharing`'s port:

```python
def manifest(self, subject: str) -> Manifest | None
def transfer(self, prefix: str) -> Path
def leftover(self, subject: str) -> Path | None   # a folder at that name without a manifest, as LeftoverSubjectData takes it
def stage(self, staged_home: Path, manifest: Manifest, sources: Sequence[str]) -> Path
    # writes manifest.json and sources.toml, every source copied; returns the staged subject's folder
async def stage_materials(self, staged_home: Path, subject: str,
                          materials: Sequence[Material]) -> None
async def place(self, staged_home: Path, subject: str, replace: bool) -> None
    # SubjectExists without replace; LeftoverSubjectData for a folder there without a manifest
```

- [x] **Step 1: Write the failing tests.**
  - `test_subject_registry.py`: `test_a_manifest_keeps_its_imported_note` and `test_a_manifest_without_one_is_written_as_before` (the file's keys are unchanged); `test_placing_moves_the_staged_subject_in_whole` (every staged file is under `subjects/<name>/`, the staged home holds no subject); `test_placing_over_an_existing_subject_is_refused_without_replace` (`SubjectExists`; both folders are as before); `test_a_replace_removes_everything_the_old_subject_had` (an old `progress.db`, an extraction cache and a copied file are gone); `test_a_replace_whose_rename_fails_puts_the_old_subject_back` (`os.rename` patched to fail on the second call; a digest of every old file is unchanged and the error is raised); `test_a_folder_recreated_between_the_two_renames_does_not_lose_the_old_subject` (a folder `subjects/<name>/` holding only a fresh `subject.db` appears after the first rename, as a reader that passed the manifest check just before would create: the replace still completes; and in a second case where the second rename is also made to fail, the old subject is put back over that folder); `test_a_folder_without_a_manifest_at_the_target_refuses_the_placing` (`LeftoverSubjectData`, and the folder is left as it was); `test_a_failed_delete_of_the_old_subject_still_counts_as_placed` (`shutil.rmtree` made to fail after the second rename: `place` returns, the new subject is in place, and `recover()` deletes what was left); `test_a_task_cancelled_during_placing_still_ends_with_one_whole_subject` (a slowed rename, the awaiting task cancelled: once the thread ends, the subject is the old one or the new one, whole, and the staged home was not deleted under it); `test_recover_puts_back_a_subject_moved_aside_and_clears_the_rest` (Review Focus 1: a folder under `transfers/replaced/<name>` is renamed back when `subjects/<name>` holds no `manifest.json`, replacing a folder without one, and deleted when it does; a copy under `transfers/replaced-copies/<subject>/<source>` is renamed back when `materials/<source>/` is absent and deleted otherwise; every other folder under `transfers/` is deleted; RAG's `staging/` is untouched); `test_recover_refuses_to_follow_a_link` (a symlink at `transfers/` or inside it is removed, not followed).
  - `test_subject_registry.py` also gets `test_recover_never_restores_what_a_finished_replace_set_aside` (a folder marked done is deleted even when its subject was removed since, and so is a done copy; an unmarked copy whose subject is gone is deleted, not restored), `test_recover_keeps_an_unmarked_subject_when_another_was_made_at_its_name` (the put-back failed too and the student then indexed a new subject of that name, whose manifest has no imported note: the set-aside folder is left where it is, through two starts; with an imported note in the manifest in place it is deleted) and `test_recover_never_raises` (a rename made to fail is logged by its error type and the start goes on).
  - `test_subject_catalog.py`: `test_a_staged_subject_reads_back_through_the_ordinary_catalog_once_placed` (manifest with the imported note, every source `copied`, the material rows as given).
  - `tests/integration/test_core_process.py`: `test_a_start_clears_transfers_and_restores_a_subject_and_a_copy_moved_aside`, on a home prepared by hand.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_subject_registry.py tests/server/test_subject_catalog.py -q`. Expected: fail.
- [x] **Step 3: Implement.** `place` renames `staged_home/subjects/<subject>` to the subject's folder. With `replace` and an existing subject it first renames that one to `transfers/replaced/<subject>`, and on a failed second rename renames it back; after a successful one it renames it to `transfers/replaced/<subject>.done-<uuid4 hex>`, a name no subject can have, and deletes that. `place_copy` of Task 4 marks its old copy the same way, and `recover()` restores only what is not marked done, and deletes an unmarked set-aside subject only when the subject in place carries the imported note, which a subject made by `groundly index` never does. Before the first rename, a folder at the target without a `manifest.json` raises `LeftoverSubjectData`. Once the old subject is moved aside, a folder that appears at the target without a `manifest.json` is removed before the rename into it, and before the put-back. A failure to delete the old subject after the second rename is logged by its error type only and left to `recover()`. The registry's `place` takes `REGISTRY_WRITE`; `SubjectCatalog.place` runs it in a thread and awaits that thread to the end even when its caller is cancelled (`asyncio.shield`, then wait before re-raising); its caller holds the subject's admission. `stage` writes through `registry.at(staged_home)` and `stage_materials` through `store.at(staged_home)`; a subject staged without rows or a map has no `subject.db`. In `app.py`'s lifespan, call `recover()` off the event loop before `runner.start()`.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration/test_core_process.py tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(subjects): stage a subject and move it into place`.

### Task 8: Export

**Files:**
- Create: `apps/server/src/groundly_server/modules/sharing/{ports,application,adapters}.py`, `tests/server/bundles.py`, `tests/server/test_export.py`, `tests/integration/test_export_http.py`
- Modify: `apps/server/src/groundly_server/modules/sharing/__init__.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/client/test_client.py`, `tests/cli/test_cli.py`, `tests/security/test_perimeter.py`, `tests/integration/test_core_process.py`

**Interfaces:**
- Consumes: Task 1's domain; `SubjectCatalog` (Task 7); `BankTransfer` (Task 5); `HttpRag.export_passages` (Task 6); `JobRunner.admission` and `active`.
- Produces in `sharing/ports.py`: `SubjectFiles` (`manifest`, `leftover`, `sources`, `materials`, `transfer`, `stage`, `stage_materials`, `place`, as `SubjectCatalog` has them), `MapData` (the four methods of `BankTransfer`), `Passages` (`export_passages`, `build_index`, `staged_passages`, `cancel`, as `HttpRag` has them), `Admissions` (`admission(subject)`, `active(subject) -> tuple[int, str] | None`, `enqueue_import(subject, path, replace) -> Job`), and `Bundles`, the zip reader and writer that `sharing/adapters.py` implements. The container binds the first four to `SubjectCatalog`, `BankTransfer`, `HttpRag` and `JobRunner`.
- Produces in `sharing/application.py`, exported by the package: queries `GetExportInfo(subject: str, parts: str | None)` → `ExportSummary` and `ExportBundle(subject: str, parts: str | None)` → `Exported(path: Path, file_name: str, size: int, close: Callable[[], None])`, where `close` removes the export's staging folder, so the host deletes nothing itself; errors `SubjectStale(subject, paths)`, `MaterialsUnavailable(subject, paths)` and `NotExportable(subject, cause)`, all `409`. `InvalidParts` maps to `422`.
- Produces in `groundly_contracts/api.py`: `ExportPart {name, size: int, count: int}` and `ExportInfo {file_name: str, subject: str, parts: list[ExportPart], sentence: str}`.
- Produces: `GET /api/subjects/{subject}/export/info?parts=` → `ExportInfo`; `GET /api/subjects/{subject}/export?parts=` → `application/zip` with `Content-Length` and `Content-Disposition: attachment; filename="<subject>.groundly"`. `Client.export_info(subject, parts=None) -> ExportInfo` and `Client.export(subject, to: Path, parts=None) -> None`, both with no timeout, the second streamed. `groundly export <subject> [--to PATH] [--parts LIST] [-y]`.
- Produces in `tests/server/bundles.py`: `write_bundle(path, manifest, data: dict[str, bytes], extra: Callable[[ZipFile], None] | None = None)` and `sound_bundle(tmp_path, **changes)`, which builds a small consistent bundle with the stub embedder's passages for Tasks 9 and 10.

- [x] **Step 1: Write the failing tests.**
  - `tests/server/test_export.py`, with fakes for the ports: `test_the_bundle_lists_only_indexed_materials_the_last_scan_found` (failed, skipped and no-longer-found ones are in no part, and RAG is asked for the listed files only); `test_a_subject_whose_file_names_import_would_refuse_is_not_exported` (a material named `a\b.pdf`, and in a second case `Notes.pdf` beside `notes.pdf`: `NotExportable` naming the files, nothing written); `test_an_export_without_index_never_calls_rag` (`--parts materials`: the `Passages` fake records no call, and a subject with no index at all exports); `test_a_changed_file_refuses_the_export_and_names_it` (RAG reports 3 files stale: `SubjectStale`, whose message starts with exactly "3 files changed since they were indexed — run `groundly index apd`" and names the three; with 12 stale it starts "12 files changed" and names 10); `test_a_busy_subject_is_refused` for a queued and a running job (`SubjectBusy`); `test_an_unknown_subject_is_not_found`; `test_a_missing_file_an_unplugged_source_and_a_changed_file_refuse_materials` (three cases, `MaterialsUnavailable` naming the files and both ways out); `test_the_same_three_are_exported_without_materials`; `test_the_admission_is_released_before_materials_are_copied`; `test_a_refused_export_leaves_no_staging_folder`, over every refusal above; `test_the_manifest_matches_the_entries` (each entry's sha256 and size are those of the bytes in the zip, and `bundle.json` is the first entry); `test_info_reports_sizes_and_counts_and_leaves_nothing_behind`.
  - `tests/integration/test_export_http.py`, on the `core` fixture and a subject with a map and questions: `test_an_export_is_a_zip_of_the_expected_entries`; `test_a_second_export_has_the_same_data_entries` (every entry but `bundle.json` byte for byte); `test_an_export_leaves_subject_db_and_index_db_unchanged` (digests before and after); `test_export_never_reads_progress_db` (the subject's `progress.db` replaced by a folder of that name: the export succeeds, and no entry is or contains `progress.db`); `test_an_export_closes_its_staging_when_the_reply_ends_or_fails` (the response is driven with a `send` that raises on the first body chunk, and in a second case on the headers: `transfers/` is empty after both); `test_parts_index_map_holds_no_materials_and_no_questions`; `test_a_malformed_parts_is_422_an_unknown_subject_404_a_busy_one_409`; `test_an_export_without_an_index_is_409`.
  - `tests/security/test_perimeter.py`: both export routes are refused with `Sec-Fetch-Site: cross-site` and with a foreign `Host`.
  - `tests/integration/test_core_process.py`: `test_a_client_gone_before_the_first_byte_leaves_no_staging_folder`, on a real Core process whose client closes the connection right after sending the request.
  - Client and CLI: `test_export_writes_under_a_temporary_name_then_renames`; `test_an_existing_file_is_replaced_only_after_a_yes` (`n` leaves it byte for byte; `-y` asks nothing); `test_to_a_folder_writes_the_bundle_inside_it`; `test_a_refused_export_leaves_no_file`; the verb prints the sentence and each part with its size and count.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_export.py tests/integration/test_export_http.py tests/security/test_perimeter.py tests/client tests/cli -q`. Expected: fail.
- [x] **Step 3: Implement.** The handler follows the spec's five steps in order. The file list is the materials with status `indexed` and `available`. Under the admission it writes into `transfer("export")`: with `index` it calls `Passages.export_passages` for the file list and refuses with `SubjectStale` when the reply names stale files; with `map` or `questions` it calls `MapData.dump`. Without `index` it calls neither. Then it builds the manifest and reads it back with `read_manifest(manifest_bytes(m))`: an `InvalidBundle` there becomes `NotExportable`, because a file name that import refuses can be indexed on this computer. Outside it, the adapter writes the zip with `zipfile.ZIP_DEFLATED`: `bundle.json`, the data entries, then each material streamed from its source's folder while its sha256 is computed and compared. The route answers with a response class of its own whose `__call__` runs `Exported.close` in a `finally`, as `_EventStream` in `services/rag/src/groundly_rag/app.py` does, because a generator that never started runs no `finally`. `GetExportInfo` runs the first three steps, reports each part's uncompressed size and count, and removes the folder. Spans carry counts, sizes and the outcome only. Regenerate the OpenAPI document and the types.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/integration tests/security tests/client tests/cli tests/contracts tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(sharing): export a subject as a bundle`.

### Task 9: Import

**Files:**
- Create: `tests/server/test_bundle_reader.py`, `tests/server/test_import.py`, `tests/integration/test_import_http.py`
- Modify: `apps/server/src/groundly_server/modules/sharing/{__init__,ports,application,adapters}.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, `tests/server/bundles.py`
- Test: `tests/architecture/test_module_api.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 5, 6, 7 and Task 8's ports and `tests/server/bundles.py`.
- Produces in `sharing/application.py`: exported query `GetImportInfo(path: str, name: str | None)` → `ImportSummary` and command `EnqueueImport(path: str, name: str | None, replace: bool)` → `Job`; the internal command `RunImportJob(subject, path, replace, on_outcome, cancel)` → `bool`, not exported. `BundleNotFound(path)` maps to `404`, `InvalidBundle` to `422`.
- Produces in `container.py`: the real `ImportExecutor`, which dispatches `RunImportJob` in a request scope and turns `InvalidBundle`, `InvalidMapData`, `BundleNotFound`, `SubjectExists`, `LeftoverSubjectData`, `SubjectBusy`, `RagFailed` and `RagUnavailable` into `JobFailed` with the same sentence, and every other exception but a cancellation into `JobFailed` with a cause that holds no text of the exception: "the disk is full" for an `OSError` with `ENOSPC` and for SQLite's full-disk error, the errno's name for another `OSError`, and otherwise "the import failed (<exception class name>)". It logs the class name only. An exception's own text can quote the bundle, as SQLAlchemy's does with the statement's parameters, so none reaches the log or the job through the runner's unexpected-error branch.
- Produces in `groundly_contracts/api.py`: `ImportInfoBody {path: str, name: str | None = None}`, `ImportBody {path: str, name: str | None = None, replace: bool = False}`, and `ImportInfo {subject: str, title: str | None, target: str, parts: list[str], files: int, passages: int, topics: int, questions: int, written_at: str, groundly_version: str, exists: bool, existing_questions: int}`.
- Produces: `POST /api/import/info` → `ImportInfo`; `POST /api/import` → `202` and `JobInfo`. `Client.import_info(path, name=None)`, `Client.import_bundle(path, name=None, replace=False) -> JobInfo`. `groundly import <file> [--as NAME] [--replace] [-y]`.

- [x] **Step 1: Write the failing reader tests** in `tests/server/test_bundle_reader.py`, each building a zip with `write_bundle` and reading it with the adapter into a temporary folder:
  - `test_a_sound_bundle_is_extracted_entry_by_entry`, every file at its place with the manifest's digest.
  - `test_a_zip_fault_is_refused_before_anything_is_written`, parametrized, each `InvalidBundle` with an empty target folder: an entry named `../x`; an absolute entry; an entry with a backslash; a symlink entry; the same name twice; an entry the manifest doesn't list; a listed entry that is absent; an encrypted entry; an entry outside the part folders (`notes.txt`, `materials.txt`); 100,001 entries; no `bundle.json`; a `bundle.json` over 64 MiB; a file that isn't a zip; an end record that declares 100,001 entries or a directory over `MAX_DIRECTORY_BYTES`, in the plain and in the zip64 form, refused before `zipfile.ZipFile` is opened on it (`ZipFile` patched to fail the test if it is).
  - `test_an_entry_larger_than_declared_stops_at_its_declared_size` and `test_a_wrong_digest_is_refused`: both `InvalidBundle`; the folder holds nothing of that entry afterwards.
  - `test_a_groundly_1_bundle_is_refused_by_name`: a zip with `manifest.json` and `store.db` and no `bundle.json` gives exactly "made by Groundly 1 — index its files again instead".
  - `test_sizes_beyond_the_free_space_are_refused` (`shutil.disk_usage` patched: the declared total plus `SPARE_BYTES` must fit, tested one byte either side).
  - `test_extraction_never_follows_a_link_already_in_staging` (a symlink planted at a target path is refused, and its target is untouched).
  - `test_a_cancel_between_entries_stops_the_extraction`.
- [x] **Step 2: Write the failing handler tests** in `tests/server/test_import.py`, with fakes for the ports and real bundles:
  - `test_info_reads_only_the_manifest` (a bundle whose data entries are corrupt still answers; `exists` and `existing_questions` describe the target, which is `name` or the bundle's own).
  - `test_the_request_refuses_what_the_job_would`: a missing file (`BundleNotFound`); a relative path (`InvalidBundle`); a manifest fault; an existing subject without `replace` (`SubjectExists`); a folder without a manifest at the target (`LeftoverSubjectData`); a subject with a queued or running job (`SubjectBusy`); an invalid `name`. Nothing is queued.
  - `test_the_job_checks_the_name_again` (the subject is created between the request and the job: the job fails with `SubjectExists`' sentence and the subject is untouched), and `test_the_job_does_not_refuse_itself_as_busy` (the in-job check is the manifest, the existing name and a leftover folder; the subject's active job is this one).
  - `test_a_materials_only_import_starts_no_rag_and_writes_no_map` (the `Passages` and `MapData` fakes record no call).
  - `test_the_job_reads_the_bundle_again` (Review Focus 4: the file is deleted, and in a second case replaced by another bundle, after the request; the first fails naming it, the second imports what is there now).
  - `test_the_steps_run_in_order_and_place_last` (extraction, manifest and sources, map data, index, material rows, citations, placing, recorded by the fakes), and `test_the_admission_is_held_for_the_recheck_and_for_placing_only` (the fake admission is entered twice, around those two, and not during extraction or the build).
  - `test_counts_that_differ_from_the_manifest_refuse_the_import` (topics, questions and passages, one case each).
  - `test_a_current_citation_whose_passage_is_missing_or_differs_refuses_the_import` (four cases: no passage with that handle; another text; the same text in another file; the same text at another revision. An older-revision citation is not looked up).
  - `test_a_cancel_before_each_step_places_nothing`, parametrized over the steps; an in-flight build is cancelled through `Passages.cancel`, and also when the handler's own task is cancelled, as a stopping Core does. The staging folder is gone after a cancel and after every failure above, and only once the build call has returned; after the handler's own task is cancelled it is left for the next start's `recover()`, so a build thread still unwinding in RAG never writes into a deleted folder.
  - `test_the_items_are_the_file_list` (with `index`: `indexed`, with pages and the chunks RAG reported; without: `skipped`), and `test_the_material_rows_are_the_file_list` (status `indexed`, `available` true, `pages` and `size` from the list, `chunks` from RAG, `mtime_ns` of the extracted file or 0 without materials, `indexed_at` now).
  - `test_a_bundle_without_index_places_no_material_rows`, and `test_a_bundle_without_materials_has_no_materials_folder`.
  - `test_an_imported_subject_is_marked_and_owns_copies` (`Manifest.imported` holds the bundle's time and version, `created_at` is new, every source is `copied`, the title is the bundle's).
  - `test_a_full_disk_fails_the_job_and_places_nothing` (Review Focus 5), and `test_another_os_error_fails_the_job_without_naming_a_file` (an `EACCES` during extraction: the job's error and the captured log hold no entry name), and `test_a_database_error_fails_the_job_without_quoting_the_bundle` (a real `sqlalchemy.exc.OperationalError` raised from an insert whose parameters hold a marker string, once as "database or disk is full" and once as another error: the job reads "the disk is full" or the class name, and neither the job's error nor the captured log holds the marker).
  - `tests/architecture/test_module_api.py`: `RunImportJob` is not an attribute of `sharing`'s package, added to `test_internal_commands_are_not_offered_to_hosts`.
- [x] **Step 3: Write the failing end-to-end tests** in `tests/integration/test_import_http.py`, on the `core` fixture:
  - `test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history`: a subject with a map, questions and a recorded attempt is exported and imported as another name. The same query returns the same handles and text from both; a citation of the import opens its copied PDF through the material route; `GET /api/subjects/{s}/tree` and the bank read back equal, ids included, once the subject's name is replaced in the reply and in each citation's uri; the `topic` MCP tool answers for one of its topics with the same passages, called as `tests/integration/test_practice_tools.py` calls tools; a test can be drawn and submitted; the import has no `progress.db`; the embedder and the reranker were not used during the import.
  - `test_an_unmapped_subject_round_trips_with_the_default_parts` (indexed, never mapped: export with no `parts`, import, search works and the map is empty).
  - `test_index_and_map_only_imports_with_unavailable_sources_and_an_empty_bank` (search works, `submit_tree` is accepted for it, no `materials/` folder exists).
  - `test_materials_only_imports_copies_and_then_indexes` (the job's items are all skipped; `POST /api/subjects/{s}/index` then indexes them and search works).
  - `test_new_ids_start_above_the_highest_ever_given`.
  - `test_an_existing_name_is_refused_and_as_imports_beside_it`, and `test_replace_replaces_and_drops_the_old_history`.
  - `test_a_test_drawn_before_the_replace_is_refused_at_check_and_submit` (`409`, as `BankReplaced`).
  - `test_an_index_request_is_refused_while_an_import_is_queued_or_running`, and the reverse.
  - `test_a_cancelled_a_failed_and_an_interrupted_import_place_nothing_and_a_retry_imports` (the interrupted case stops Core during the build, before placing begins, waits until the in-process RAG app reports no work on `/health`, because its build thread outlives the cancelled request, and starts Core again: the job reads interrupted, `transfers/` is empty, and `POST /api/jobs/{id}/retry` imports).
  - Client and CLI: the two methods send the bodies; `groundly import` prints what the bundle holds, follows the job, and ends a materials-only import with exactly "run `groundly index apd` to index its 12 files"; `--replace` asks exactly "replace apd? Its 42 questions and its test history on this computer are deleted" and sends nothing after a no; `-y` asks nothing; without `--replace` an existing name prints the refusal and exits 1; a relative `<file>` is sent as an absolute path. `test_text_from_the_server_is_printed_without_control_characters`: a title, a heading path, a passage and a job's error holding an ANSI escape, a carriage return and a newline are printed without them by `groundly import`, `groundly subjects`, `groundly search`, `groundly jobs` and the line that ends a followed job.
- [x] **Step 4: Run** `uv run --locked pytest tests/server/test_bundle_reader.py tests/server/test_import.py tests/integration/test_import_http.py tests/client tests/cli -q`. Expected: fail.
- [x] **Step 5: Implement.** The reader reads the zip's end record itself, and the zip64 one when present, and refuses an entry count above `MAX_ENTRIES` or a directory above `MAX_DIRECTORY_BYTES` before it lets `zipfile` load the directory; `GetImportInfo` and `EnqueueImport` open bundles through the same guard. It then checks the whole zip directory against `expected_entries` before it writes a byte, then extracts each entry with a bounded read, hashing as it writes, into paths it builds itself from the manifest. Materials go to `<staged subject>/materials/<source>/<relative path>`. `EnqueueImport` runs the request checks under the target's admission and calls `enqueue_import`. `RunImportJob` runs the spec's seven steps in `transfer("import")`: it takes the target's admission for the re-check (the manifest, `SubjectExists` without `replace`, a leftover folder; no busy check, because the active job is this one), releases it, extracts, calls `stage`, then `MapData.load` when the bundle has `map`, then `Passages.build_index` with the staged home and `stage_materials` when it has `index`, then takes `citations` batch by batch, looks each batch up with `staged_passages` and compares handle, source, path, sha256 and text, then takes the admission again for `place`. It compares the three counts with the manifest's and removes the staging folder on every path that doesn't reach `place`, except when its own task is cancelled, where the folder is left for `recover()` as step 2's test requires; once `place` has started, only what `place` left behind is removed, after it returns. In the CLI, one helper removes control characters from every string the server sent before it is printed. Replace the placeholder executor of Task 3. Regenerate the OpenAPI document and the types.
- [x] **Step 6: Run** `uv run --locked pytest tests/server tests/integration tests/security tests/client tests/cli tests/contracts tests/architecture -q`. Expected: pass.
- [x] **Step 7: Commit** `feat(sharing): import a bundle as a job`.

### Task 10: The trust boundary, end to end

**Files:**
- Create: `tests/security/test_bundle_import.py`
- Modify: `tests/security/test_trace_privacy.py`, `tests/security/test_perimeter.py`, and whatever of Tasks 5 to 9 these tests show to be wrong

**Interfaces:** none new.

- [x] **Step 1: Write the tests** in `tests/security/test_bundle_import.py`, on the `core` fixture, each importing through `POST /api/import` and waiting for the job:
  - `test_a_hostile_import_leaves_the_existing_subject_untouched`, parametrized over one bundle per fault class (an escaping entry, a wrong digest, a non-finite vector, a passage for an unlisted file, a third map level, a question on a topic with subtopics, a question failing a structural check, a current citation whose passage differs, another embedding revision) and over two ways in: onto the existing subject's name with `replace`, and beside it under another name without. A digest of every file under the existing subject's folder is the same before and after, the job reads failed with a cause that names the fault, no subject of the other name exists, and `transfers/` is empty.
  - `test_another_pin_a_groundly_1_bundle_and_an_unknown_part_are_refused_by_name` (the last two at the request, `422`; the first in the job).
  - `test_markup_in_a_bundle_stays_text`: a title, a summary, a stem and a passage holding `<script>alert(1)</script>` and `<img src=x onerror=alert(1)>` come back from `/api/subjects`, the tree, a drawn test and search as the same characters in JSON strings, with `Content-Type: application/json`.
  - `test_text_from_a_bundle_never_becomes_a_path`: a title and a source-looking string holding `../../x` create nothing outside the subject's folder.
  - `test_the_import_routes_refuse_a_foreign_origin_and_a_form_body`, in `tests/security/test_perimeter.py`.
- [x] **Step 2: Extend `tests/security/test_trace_privacy.py`** with `test_export_and_import_spans_carry_no_path_name_or_text`: after an export, an import and an `index --copy` of a subject whose folder, file names, title and passages hold unique marker strings, no row of `traces.db` contains a marker or the bundle's path.
- [x] **Step 3: Run** `uv run --locked pytest tests/security -q`. Fix in the owning module whatever fails, with the smallest change, and add the missing unit test beside that module's own tests.
- [x] **Step 4: Run** `uv run --locked pytest -m "not slow" -q` in the foreground. Expected: pass.
- [x] **Step 5: Commit** `test(security): hold the bundle trust boundary end to end`.

### Task 11: Parity, the architecture map and the whole suite

**Files:**
- Modify: `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `tests/e2e/test_acceptance.py`

**Interfaces:** none.

- [x] **Step 1: Add one slow end-to-end test** to `tests/e2e/test_acceptance.py`, `test_a_subject_round_trips_through_a_bundle`, with the real worker as the file's other tests use it: `groundly export`, then `groundly models unload`, then `groundly import --as`. `GET /api/status` right after the import shows `rag.models == []`, and `groundly search` on the import then returns a hit.
- [x] **Step 2: Update the parity rows.** `groundly export`, `groundly import`, `GET /api/subjects/{subject}/export` and `GET /api/subjects/{subject}/export/info` become `redesigned`, each with its decision from the spec and tests that exist. The matrix holds v1 capabilities only, so `POST /api/import` and `POST /api/import/info` get no rows: name them in the `groundly import` row's decision. The `groundly index` row gains `--copy` and its tests. Keep every phase column a single digit: `9`. Name the three v2 tests of this plan's table "v1 tests carried over" in the tests cells of the `groundly export` and `groundly import` rows; the matrix's high-risk table keeps its three columns.
- [x] **Step 3: Update the architecture map.** `sharing` is built, with its ports to `subjects`, `grounding`, `jobs` and RAG; `transfers/` is in the home's layout; sources are linked or copied; jobs have kinds; the 9a row links this spec as delivered.
- [x] **Step 4: Run the whole suite** in the foreground: `uv run --locked pytest -m "not slow" -q`, then `uv run --locked pytest tests/e2e -m slow -q`, then the four checks of the constraints. `git status` must show no change under `apps/server/src/groundly_server/static`, and `git diff --stat origin/main -- apps/web` must list only `openapi.json` and `src/lib/api/schema.d.ts`. Expected: all pass.
- [x] **Step 5: Commit** `docs(v2): record Phase 9a in the parity matrix and the architecture map`.

## Where each acceptance item is proved

| Item | Task |
| --- | --- |
| 1 | 9, 11 |
| 2 | 5, 6, 8 |
| 3, 4 | 9 |
| 5 | 5, 9 |
| 6 | 1, 8 |
| 7 | 8 |
| 8 | 7, 8 |
| 9 | 9 |
| 10 | 5, 6, 9, 10 |
| 11 | 10 |
| 12 | 1, 6, 9, 10 |
| 13 | 9 (the CLI), 10 |
| 14 | 1, 8 |
| 15 | 7, 9 |
| 16 | 3, 7, 9 |
| 17 | 3, 9 |
| 18 | 7 |
| 19 | 9 |
| 20, 21 | 4 |
| 22 | 2, 4 |
| 23 | 4 |
| 24 | 3 |
| 25 | 3, 4, 8, 9, 11 |
| 26 | 10 |
| 27 | 11 |
| 28 | Paul, before the merge |
