# Backup and Restore Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Back up every course (store, test history, materials) plus course-processing settings to a folder a drive client syncs, hourly or on demand, and restore it on another machine from the CLI or the page.

**Architecture:** Two new core modules: `core/backup.py` writes a mirror folder with a `backup.json` written last, and `core/restore.py` reads a folder or Drive zips, checks each course and moves it into place. The CLI (`groundly backup`, `groundly restore`) and a web service (`web/backup.py`: hourly timer, background jobs, routes) both call them. The page adds a header backup button with a popover, a restore dialog, and a restore entry on the empty courses page.

**Tech Stack:** Python 3.11 stdlib (`sqlite3` backup API, `hashlib.file_digest`, `fcntl`/`msvcrt`, `zipfile`), typer, FastAPI + Pydantic v2, Svelte 5 + TanStack Query + bits-ui Popover/Dialog.

**Spec:** `docs/superpowers/specs/2026-12-05-backup-restore-design.md`

## Global Constraints

- Backup never writes `models/`, `remote.db`, `activity.db`, `start.json`, `.host-run/`, `.imports/`, the install-id file, or `-wal`/`-shm` files.
- Share is unchanged: `core/bundle.py` never imports `core/progress.py`, and a `.groundly` bundle never contains `progress.db`. UC-30's tests stay green, untouched.
- Layering (import-linter): `core` imports nothing above it. Re-embedding is injected into `core/restore.py` as a callable by the CLI; the page passes none.
- The page loads no model. A course whose embedding pin differs is skipped on the page with exactly: `built with a different embedding model — run \`groundly restore\` in a terminal to re-embed it`.
- Every SQLite connection is WAL + `busy_timeout` (existing `store.connect` / `progress.connect`). A read of a backup source is read-only: URI `file:…?mode=ro&immutable=1`, so nothing (WAL, SHM) is written beside a file in a synced folder.
- Backup writes only into a folder that is empty or holds `backup.json`, that is not inside `groundly_home()`, and that does not contain it. It creates the destination folder only if its parent exists.
- Every file lands in the destination as `.<name>.tmp` in the same directory, then `os.replace`. `backup.json` is written last.
- One backup or restore at a time machine-wide: non-blocking lock on `groundly_home() / "backup.lock"`.
- A home overwrites a backup only if `backup.json["install_id"]` equals its own; otherwise it asks (CLI prompt, `-y` skips; page confirmation). The hourly timer never does. A successful restore adopts the source's id.
- Restore of `config.toml` copies only `[ingestion]` and `[retrieval]`, field by field through `Settings`. It never writes `[web]` or `[backup]`.
- Every backup and restore route is `404` on the Tailscale socket. Write routes go through `_require_page_json`.
- Layer-3 strings from a backup (`machine`, course names, file names, error text) reach the DOM only as text nodes. The CLI prints them through `_visible`.
- Fixed copy (spec): the popover statement is `All {n} courses, your test history and settings. Paired devices and models are left out.` The prompt for a backup another machine made is `this folder holds a backup from {machine}, {n} courses, made {when} — replace it with this computer's {m} courses?`
- Comments state intent and invariants, never history (conventions.md).

## Review Focus

1. **The drive isn't connected.** `backup.dir`'s parent is missing, for example Google Drive is unmounted. Expected: the run fails with `the backup folder's parent {parent} does not exist — is the drive connected?`, nothing is created, and the timer tries again next hour. Owner: Task 3 `test_backup_refuses_when_parent_missing`.
2. **The disk fills up partway through a restore.** Expected: that course's temporary folder is removed, no half-restored course appears, and the other courses still restore. Owner: Task 4 `test_restore_copy_failure_leaves_no_partial_course`.
3. **A share bundle is passed to `restore`.** Expected: refused with `this is a share bundle — import it with \`groundly import\``, not "not a backup". Owner: Task 4 `test_restore_names_a_share_bundle`.
4. **The page's folder field holds `~` or spaces.** Given `~/My Drive/Groundly`, the path is expanded and stored absolute. A relative path is refused with `backup folder must be an absolute path`. Owner: Task 1 `test_backup_dir_expands_tilde_and_refuses_relative`.
5. **The server restarts.** Expected: the timer runs only when `auto` is on and the last finished backup is at least 60 minutes old (read from the state file), so a restart neither skips nor doubles a backup. Owner: Task 6 `test_timer_runs_only_when_last_backup_is_older_than_an_hour`.

---

### Task 1: `[backup]` settings

**Files:**
- Modify: `groundly/core/config.py` (new `BackupSettings`, `Settings.backup`, string rendering, `_EXPECTED[str]`)
- Modify: `tests/conftest.py` (add a `home` fixture: sets `GROUNDLY_HOME` to `tmp_path/"home"`, creates it, returns it)
- Test: `tests/core/test_config.py`

**Interfaces:**
- Produces: `BackupSettings(dir: str | None = None, auto: bool = False)`; `Settings.backup`; `set_key("backup.dir", "~/x")` stores the expanded absolute path; `set_key("backup.dir", "none")` clears it.

- [ ] **Step 1: Write failing tests**

```python
def test_backup_settings_default_off(home):
    assert load_settings().backup == BackupSettings(dir=None, auto=False)


def test_backup_dir_expands_tilde_and_refuses_relative(home):
    set_key("backup.dir", "~/My Drive/Groundly")
    assert load_settings().backup.dir == str(Path.home() / "My Drive" / "Groundly")
    with pytest.raises(ConfigKeyError, match="backup folder must be an absolute path"):
        set_key("backup.dir", "rel/dir")


def test_backup_dir_with_quotes_and_backslash_round_trips(home):
    set_key("backup.dir", '/tmp/a "b" \\c')
    assert load_settings().backup.dir == '/tmp/a "b" \\c'


def test_backup_auto_set_and_rendered(home):
    set_key("backup.auto", "true")
    assert "auto = true" in config_path().read_text()
```

- [ ] **Step 2: Run** `uv run pytest tests/core/test_config.py -v`. Expected: the new tests FAIL (unknown section `backup`).

- [ ] **Step 3: Implement in `groundly/core/config.py`**
  - `BackupSettings` has a `field_validator("dir")`: `None` passes; otherwise apply `os.path.expanduser` and refuse a path that isn't absolute (`ValueError("backup folder must be an absolute path")`). Make `_coerce` surface that message as `ConfigKeyError`.
  - `_toml_value` renders `str` as a TOML basic string with `json.dumps(v, ensure_ascii=False)`. Update the `ponytail:` comment to name this.
  - Add `str: "a path"` to `_EXPECTED`.
  - `render_config_toml` gets a `[backup]` block: `dir` is commented out when it is `None` (`# dir =        # folder a drive client syncs; unset = no backup folder`), and `auto = false   # back up every hour while groundly start/serve runs`.

- [ ] **Step 4: Run** `uv run pytest tests/core/test_config.py -v`. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(config): [backup] dir and auto settings"`

---

### Task 2: Share the course checks between import and restore

**Files:**
- Modify: `groundly/core/bundle.py` (add `parse_manifest`, `check_store`, `unsafe_entry`; make `read_manifest` and `validate_entries` use them)
- Modify: `groundly/cli/sharing.py:91-95` (call `bundle.check_store`)
- Test: `tests/core/test_bundle.py`

**Interfaces:**
- Produces:
  - `bundle.parse_manifest(raw: bytes) -> Manifest`: today's checks from `read_manifest` after the size check, raising `BundleError`.
  - `bundle.check_store(store_db_path: Path, manifest: Manifest) -> None`: `check_store_shape`, `check_counts`, `check_tree`, `check_questions`, in that order.
  - `bundle.unsafe_entry(info: zipfile.ZipInfo) -> str | None`: the reason an entry's path is unsafe (absolute, drive letter, backslash, `..`, symlink), using today's messages, or `None`.

- [ ] **Step 1: Write failing tests**

```python
def test_check_store_runs_shape_check_first(
    tmp_path, monkeypatch
):  # reuse the hostile-view fixture of test_import_names_a_hostile_schema…
    with pytest.raises(bundle.BundleError, match="views or triggers"):
        bundle.check_store(hostile_store, manifest)


def test_unsafe_entry_names_each_case():
    assert "escapes the bundle root" in bundle.unsafe_entry(zipfile.ZipInfo("../x"))
    assert bundle.unsafe_entry(zipfile.ZipInfo("apd/store.db")) is None
```

- [ ] **Step 2: Run** `uv run pytest tests/core/test_bundle.py -v`. Expected: the new tests FAIL. The existing ones pass.

- [ ] **Step 3: Implement the three helpers.** `validate_entries` keeps its allowlist and size cap, calling `unsafe_entry` for the path checks. `import_` calls `check_store` in place of the four calls. No message changes.

- [ ] **Step 4: Run** `uv run pytest tests/core/test_bundle.py tests/cli -v && uv run lint-imports`. Expected: PASS, with every UC-30 test unchanged.

- [ ] **Step 5: Commit** `git commit -m "refactor(bundle): shared course checks for import and restore"`

---

### Task 3: Writing a backup (`core/backup.py`)

**Files:**
- Create: `groundly/core/backup.py`
- Test: `tests/core/test_backup.py`

**Interfaces:**
- Consumes: `bundle.material_files`, `store.connect`, `progress.connect`, `paths.groundly_home`, `paths.discover_subjects`, `Subject`, `config.config_path`.
- Produces:
  - `BACKUP_FORMAT = 1`
  - `class BackupError(RuntimeError)`: every message names its cause.
  - `class ForeignBackupError(BackupError)` with attributes `machine: str`, `courses: int`, `created_at: str`.
  - `class BusyError(BackupError)`: the lock is held. Message: `a backup or restore is already running`.
  - `BackupIndex` (Pydantic, `extra="forbid"`): `format: int`, `groundly_version: str`, `created_at: str` (ISO-8601 UTC), `install_id: str` (32 hex), `machine: str` (≤64 chars), `courses: dict[str, CourseIndex]`.
  - `CourseIndex`: `manifest: str`, `store: str`, `progress: str` (sha256 hex), `materials: dict[str, str]` (filename → sha256).
  - `read_index(folder: Path) -> BackupIndex | None`: `None` when there is no `backup.json`. `BackupError` when it is unreadable, over 4 MB, or newer than `BACKUP_FORMAT`.
  - `install_id() -> str`: reads `groundly_home()/"install-id"`, or creates it (`secrets.token_hex(16)`, mode 0600). `adopt_install_id(value: str) -> None`.
  - `machine_lock() -> ContextManager[None]`: non-blocking; raises `BusyError`. Use `fcntl.flock` on POSIX and `msvcrt.locking` on Windows.
  - `check_destination(dest: Path) -> None`: the folder rules from Global Constraints, with these messages:
    - `backup folder must not be inside Groundly's own folder`
    - `backup folder must not contain Groundly's own folder`
    - `{dest} holds other files and no backup.json — choose an empty folder or an existing Groundly backup`
    - the missing-parent message from Review Focus 1
  - `run_backup(dest: Path, *, replace_foreign: bool = False, on_course: Callable[[str], None] | None = None) -> BackupResult`. `BackupResult` is a dataclass with `written: list[str]`, `unchanged: list[str]` and `removed: list[str]`.
  - `state_path() -> Path` (`groundly_home()/"backup-state.json"`), `record_state(**fields) -> None`, `read_state() -> dict` (`{}` when absent or unreadable). Fields: `finished_at`, `ok: bool`, `error: str | None`, `blocked_machine: str | None`, `dir: str`.

- [ ] **Step 1: Write failing tests** (seed courses with `init_subject` + the `_seed` helper pattern from `tests/core/test_bundle.py`; move `_seed` into `tests/conftest.py` as `seed_course` and import it in both; add a `two_homes` fixture returning `(home_a, home_b)` plus a `use(home)` helper that sets `GROUNDLY_HOME`)

```python
def test_backup_writes_allowlist_only(home, tmp_path):
    seed_course("apd"); (groundly_home()/"remote.db").write_bytes(b"x"); (groundly_home()/"models").mkdir()
    run_backup(tmp_path/"bk")
    assert sorted(p.relative_to(tmp_path/"bk").as_posix() for p in (tmp_path/"bk").rglob("*") if p.is_file()) == \
        ["apd/manifest.json", "apd/materials/lec.pdf", "apd/progress.db", "apd/store.db", "backup.json", "config.toml"]
def test_index_hashes_match_files(home, tmp_path): ...   # sha256 of each written file == CourseIndex fields
def test_unchanged_course_is_not_rewritten(home, tmp_path):   # second run: result.unchanged == ["apd"], store.db mtime unchanged
def test_progress_change_rewrites_course(home, tmp_path):     # write an attempt via ProgressStore between runs → written == ["apd"]
def test_removed_course_and_material_are_pruned(home, tmp_path)
def test_backup_refuses_non_empty_folder_without_index(home, tmp_path)
def test_backup_refuses_inside_or_containing_home(home, tmp_path)
def test_backup_refuses_when_parent_missing(home, tmp_path)   # dest = tmp_path/"gone"/"Groundly"; nothing created
def test_foreign_backup_needs_replace(home, tmp_path):        # index with another install_id → ForeignBackupError(machine, courses, created_at); replace_foreign=True succeeds and stamps our id
def test_second_runner_gets_busy(home, tmp_path)               # hold machine_lock(), run_backup → BusyError
def test_no_tmp_files_left_and_index_last(home, tmp_path)      # monkeypatch os.replace to record order: backup.json is the final replace
def test_backup_while_store_is_open_is_consistent(home, tmp_path)  # an open writer connection with an uncommitted txn; the copy opens and passes integrity_check
```

- [ ] **Step 2: Run** `uv run pytest tests/core/test_backup.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement `groundly/core/backup.py`.** Per course, in this order:
  1. Snapshot `store.db` and `progress.db` with `sqlite3.Connection.backup` into `groundly_home()/".backup-work"/<course>/`, and hash the snapshots and `manifest.json`.
  2. If all three hashes equal the previous `CourseIndex`, skip the course (`unchanged`). Write nothing into `dest`.
  3. Otherwise copy each material whose filename/sha256 pair differs from the previous index (or whose file is missing in `dest`), then the two database snapshots, then `manifest.json`. Write each through `.<name>.tmp` and `os.replace`.

  Then delete course folders and material files that the previous index lists but that no longer exist locally. Delete only paths the previous index names. Write `config.toml` (a copy) and `backup.json` last. Remove `.backup-work` in `finally`. A course without `progress.db` gets one from `progress.create_progress` in the work folder.

  The hashes of materials come from their `materials` rows, which already hold each file's sha256 (`ingestion/pipeline.py::_sha256`). Never read files in `dest` to compare: reading a Drive placeholder downloads it.

- [ ] **Step 4: Run** `uv run pytest tests/core/test_backup.py -v && uv run lint-imports`. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(core): write a backup folder with a hash index"`

---

### Task 4: Reading and restoring a backup (`core/restore.py`)

**Files:**
- Create: `groundly/core/restore.py`
- Modify: `groundly/core/progress.py` (add `check_progress`)
- Test: `tests/core/test_restore.py`, `tests/core/test_progress.py`

**Interfaces:**
- Consumes: Task 2's `bundle.parse_manifest`, `bundle.check_store` and `bundle.unsafe_entry`; Task 3's `read_index`, `machine_lock`, `adopt_install_id` and `BackupIndex`; `config.Settings`; `config.render_config_toml`.
- Produces:
  - `progress.check_progress(path: Path) -> None`. Opens with `file:{path}?mode=ro&immutable=1`. `RuntimeError` with a specific cause when:
    - `user_version` is greater than `PROGRESS_USER_VERSION`;
    - there is any view or trigger;
    - the table set is not exactly `{attempts, answers}` (plus `sqlite_sequence`), or a table's column names differ from `_SCHEMA`;
    - `foreign_key_check` is not clean.
    A version-1 empty file passes.
  - `open_source(paths: list[Path]) -> ContextManager[Source]`:
    - one folder: read in place;
    - one or more zips: validated with `bundle.unsafe_entry`, unwrapped when every entry shares one top folder and there is no `backup.json` at the root, duplicates refused, extracted into `groundly_home()/".imports"/<tmp>`, and removed on exit.
    `Source` exposes `root: Path` and `index: BackupIndex`.
    Refusals:
    - a `.groundly` share bundle: Review Focus 3 message;
    - no `backup.json`: `{path} is not a Groundly backup (no backup.json)`;
    - an entry outside `backup.json | config.toml | <course>/(manifest.json|store.db|progress.db|materials/<file>)`: `backup entry {name!r} is outside the backup allowlist — rejected`;
    - declared size over the free space of `groundly_home()`: `backup needs {n} free, {m} available`;
    - a folder source holding a symlink anywhere: refused.
  - `CoursePreview` dataclass: `name: str`, `status: Literal["new", "exists"]`, `bytes: int`, `tests: int | None` (None when `check_progress` refuses), `pin_matches: bool`.
  - `inspect(source: Source) -> tuple[list[CoursePreview], list[str]]`: the previews and the problems. Read-only: no SQLite file in the source is opened except through `check_progress`'s immutable URI (the manifest is read as JSON for `pin_matches`). A course name that fails `validate_subject_name` is left out of the previews and named in the problems.
  - `restore(source: Source, courses: list[str], *, replace: set[str], restore_config: bool, reembed: Callable[[Path], None] | None, on_course: Callable[[str, str], None] | None = None) -> RestoreResult`. `RestoreResult` holds `restored: list[str]`, `skipped: dict[str, str]` and `failed: dict[str, str]` (name → cause). The whole call holds `machine_lock()`. `courses` is every name to restore. A name in `courses` that already exists here and is not in `replace` is skipped with `already here — choose replace to overwrite`.

- [ ] **Step 1: Write failing tests** (build sources with Task 3's `run_backup` into a temp home, then switch `GROUNDLY_HOME` to a fresh home)

```python
def test_round_trip_restores_courses_and_history(two_homes): # attempts/answers identical; search over restored store returns hits with no re-embed
def test_restore_from_split_zips(two_homes)                   # zip backup folder under "Groundly/" into two parts by entry → restore(open_source([z1, z2]))
def test_restore_names_a_share_bundle(home, tmp_path)
def test_zip_slip_and_allowlist_refused(home, tmp_path)       # "../x", "apd/evil.sh", symlink entry
def test_hash_mismatch_refuses_only_that_course(two_homes)    # overwrite apd/progress.db after backup → failed["apd"] mentions "do not match the backup"; gac restored
def test_missing_material_refuses_course(two_homes)           # failed cause starts with "1 course files missing or changed"
def test_hostile_progress_refused(two_homes)                  # add a view to progress.db and re-stamp backup.json hashes → failed cause from check_progress
def test_existing_course_kept_unless_replaced(two_homes)
def test_restore_copy_failure_leaves_no_partial_course(two_homes, monkeypatch)  # shutil.copyfile raises OSError(ENOSPC) for one course
def test_pin_mismatch_skipped_without_reembed(two_homes)      # skipped cause == the Global Constraints page message
def test_pin_mismatch_reembeds_with_callable(two_homes, stub_embedder)
def test_config_restores_only_ingestion_and_retrieval(two_homes)  # source config tailscale=true, backup.auto=true → target keeps its own [web]/[backup]; an unknown field is dropped and named
def test_restore_adopts_install_id(two_homes)
def test_restore_takes_the_lock(two_homes)                    # hold machine_lock → BusyError
def test_inspect_writes_nothing_beside_source_files(two_homes) # no -wal/-shm files appear in the source folder
```

`tests/core/test_progress.py`: `test_check_progress_refuses_view_trigger_extra_table_newer_version` and `test_check_progress_accepts_fresh_and_v1`.

- [ ] **Step 2: Run** `uv run pytest tests/core/test_restore.py tests/core/test_progress.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.** Per chosen course, in a fresh `groundly_home()/".imports"/<tmp>`:
  1. Copy `manifest.json`, `store.db` and `progress.db` from the source, and check their sha256 against the `CourseIndex`. A mismatch fails the course with the spec's message: `this course's files do not match the backup — the drive may still be syncing, or a backup was running; try again once it finishes`.
  2. `parse_manifest`. Then `manifest.subject` must equal the folder name.
  3. `bundle.check_store`.
  4. If the pin differs: call `reembed(store_path)` when given, otherwise skip with the page message.
  5. `progress.check_progress`.
  6. Copy materials for every `materials` row, checking each sha256. If any are missing or different, fail the course with: `{n} course files missing or changed — the download may be incomplete (Drive splits large downloads: add every part) or still syncing`.
  7. `rename` into place, replacing (`rmtree`, then `rename`) only for names in `replace`.

  Clean up the temporary folder on any failure. Write the config through `Settings.model_validate`, merging the source's `[ingestion]`/`[retrieval]` fields one by one (with an invalid field dropped and named in `RestoreResult.skipped["config.toml"]`) when `restore_config` is set or this home has no `config.toml`. After at least one course is restored, call `adopt_install_id(source.index.install_id)`.

- [ ] **Step 4: Run** `uv run pytest tests/core -v && uv run lint-imports`. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(core): check and restore a backup folder or Drive zips"`

---

### Task 5: CLI verbs `groundly backup` and `groundly restore`

**Files:**
- Create: `groundly/cli/backup.py`
- Modify: `groundly/cli/__init__.py` (import the module so its verbs register, as the other verb modules are)
- Test: `tests/cli/test_cli_backup.py`

**Interfaces:**
- Consumes: Tasks 3–4. For re-embedding: a callable `lambda p: bundle.re_embed(p, shared_embedder(), on_step=…)` built in the CLI only.
- Produces:
  - `groundly backup [--to DIR] [-y]`. With no `--to` and no `backup.dir`: `no backup folder — pass --to DIR or run: groundly config set backup.dir DIR`. On `ForeignBackupError` the CLI prompts with the Global Constraints text (`-y` skips), then runs again with `replace_foreign=True`. It prints per-course progress and records state through `record_state`.
  - `groundly restore PATH... [--replace] [-y]`. Without `--replace`, existing courses are skipped and named. With it, each existing course is confirmed (`-y` skips), and so is replacing `[ingestion]`/`[retrieval]` when this home has a config. A pin mismatch prompts `embedding pin mismatch — re-embed {course} locally now? (free, takes a few minutes)`; with `-y` or a yes, it passes `reembed`. It prints a summary with one line per restored, skipped and failed course. The exit code is 1 when any course failed.

- [ ] **Step 1: Write failing tests** with `CliRunner`:

```python
def test_backup_without_folder_names_both_ways(home)
def test_backup_to_dir_then_restore_round_trip(two_homes)
def test_backup_foreign_prompt_and_yes(two_homes)          # input="n\n" → exit 1, folder untouched; -y → replaced
def test_restore_skips_existing_without_replace(two_homes)
def test_restore_exit_code_1_when_a_course_fails(two_homes)
def test_restore_output_escapes_hostile_course_text(two_homes)  # a machine name with ESC is printed through _visible
```

- [ ] **Step 2: Run** `uv run pytest tests/cli/test_cli_backup.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement**, following `cli/sharing.py`'s style: `console.status` for progress, and `_fail` for errors.

- [ ] **Step 4: Run** `uv run pytest tests/cli -v`. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "feat(cli): groundly backup and groundly restore"`

---

### Task 6: Page API, background jobs and the hourly timer

**Files:**
- Create: `groundly/web/backup.py` (`BackupService`: job state, timer, Drive-folder suggestion)
- Modify: `groundly/web/app.py` (routes, lifespan starts and stops `BackupService`), `groundly/web/remote.py` (404s), `groundly/web/schemas.py`, `web/openapi.json` (regenerated)
- Test: `tests/web/test_backup_routes.py`, `tests/web/test_remote.py`

**Interfaces:**
- Consumes: Tasks 1, 3 and 4.
- Produces (every `/api/backup*` and `/api/restore*` path returns `404 {"error":"not_found","detail":"backup is local only"}` on the Tailscale socket):
  - `GET /api/backup` → `BackupInfoResponse` (`getBackup`): `dir`, `auto`, `suggested_dir` (the first `~/Library/CloudStorage/GoogleDrive-*/My Drive` + `/Groundly`, or null), `courses: int`, `running: bool`, `last` (`finished_at`, `ok`, `error`, `blocked_machine`) or null.
  - `POST /api/backup/settings` (`setBackupSettings`) with `{dir: str|null, auto: bool}`. Goes through `config.set_key`; a refused path → `400 invalid_backup_dir` with the message.
  - `POST /api/backup/run` (`runBackup`) with `{replace_foreign: bool}`. Starts a background job and returns `202 {started: true}`. If the job is already busy → `409 busy`. A foreign folder found before starting → `409 foreign_backup` with `{machine, courses, created_at}`, raised by a pre-check that runs `check_destination` and `read_index` synchronously.
  - `POST /api/restore/inspect` (`inspectRestore`) with `{paths: list[str]}` (1–20 absolute paths) → `{machine, created_at, courses: [CoursePreview], problems: [str]}`. `open_source` stays open in `BackupService` until restore or a new inspect. Refusals → `400 invalid_backup` with the cause.
  - `POST /api/restore` (`startRestore`) with `{courses: list[str], replace: list[str], restore_config: bool}` → `202`. Runs `restore(..., reembed=None)` in a background thread.
  - `GET /api/restore` (`getRestore`) → `{running, current: str|null, restored, skipped, failed}`.
  - `BackupService.timer()`: an asyncio task started in `create_app`'s lifespan. Every 300 s, if `settings.backup.auto and settings.backup.dir` and `read_state().finished_at` is absent or at least 3600 s old, it runs `run_backup` in a thread with `replace_foreign=False`. On `ForeignBackupError` it records `blocked_machine`. Any `BackupError`/`OSError` is recorded and never raised. The task is cancelled in the lifespan's `finally`.

- [ ] **Step 1: Write failing tests** (follow `tests/web/test_app.py`'s client fixtures and its Origin/JSON helpers)

```python
def test_backup_info_and_settings_round_trip(client, home)
def test_backup_settings_refuses_relative_dir(client)
def test_run_backup_then_info_shows_last(client, home, tmp_path)
def test_run_backup_foreign_returns_409_with_machine(client, home, tmp_path)
def test_restore_inspect_and_restore_flow(client, two_homes)   # poll GET /api/restore until not running
def test_restore_on_page_skips_pin_mismatch_with_message(client, two_homes)
def test_write_routes_need_page_origin(client)                 # missing Origin → 403 on each POST
def test_timer_runs_only_when_last_backup_is_older_than_an_hour(home, monkeypatch)  # drive BackupService.tick() directly
def test_timer_records_failure_and_keeps_running(home, monkeypatch)  # dir parent missing → state ok=false, no exception
```

In `tests/web/test_remote.py`, add `test_backup_and_restore_routes_are_404_on_tailscale`, parametrized over every route above.

- [ ] **Step 2: Run** `uv run pytest tests/web/test_backup_routes.py tests/web/test_remote.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.** Expose `BackupService.tick()` as the testable body of one timer pass. Add Pydantic models to `schemas.py` with `extra="forbid"`. Register routes with explicit `operation_id`s and `_error_responses`.

- [ ] **Step 4: Run** `uv run python -m groundly.web.openapi && uv run pytest tests/web -v && uv run lint-imports`. Expected: PASS, with `web/openapi.json` updated and `test_openapi.py` green.

- [ ] **Step 5: Commit** `git commit -m "feat(web): backup and restore routes, hourly backup timer"`

---

### Task 7: Header backup button, popover, restore dialog, empty-state entry

**Files:**
- Create: `web/src/lib/components/BackupButton.svelte` (copy `DevicesButton.svelte`'s Popover trigger; icon `@lucide/svelte/icons/hard-drive-download`), `web/src/lib/components/BackupCard.svelte`, `web/src/lib/components/RestoreDialog.svelte`
- Modify: `web/src/App.svelte` (render `BackupButton` after `StatusPill` when `authStore.access === "loopback"` and paired), `web/src/lib/views/SubjectsView.svelte` (empty state: a **Restore from backup** primary button opening `RestoreDialog`, above the `groundly index` hint), `web/src/lib/api/queries.ts` (`backup: () => ["backup"]`, `restore: () => ["restore"]`), `web/src/lib/api/schema.d.ts` (regenerated)
- Test: `web/src/lib/components/__tests__/backup.test.ts`
- Build: `groundly/web/static/page.{js,css}`

**Interfaces:**
- Consumes: Task 6 routes, through `apiClient`/`unwrap`.

- [ ] **Step 1: Write failing tests** (vitest via `vp test`; follow `remote.test.ts`'s mocking of `apiClient`)

```ts
test("popover shows last backup, statement with course count, and both buttons")
test("Back up now on 409 foreign_backup asks, then resends replace_foreign: true")
test("hourly switch is disabled until a folder is saved")
test("suggested Drive folder fills the empty field")
test("restore dialog ticks new courses, leaves existing unticked, and confirms replacement")
test("machine name and causes render as text, never HTML")   // pass "<img src=x onerror=…>" and assert no img element
test("empty courses page offers Restore from backup")
```

- [ ] **Step 2: Run** `cd web && pnpm run gen:api && vp test run src/lib/components/__tests__/backup.test.ts`. Expected: FAIL.

- [ ] **Step 3: Implement.**
  - `BackupCard` contents:
    - the last backup, formatted with `time.ts` helpers, or the error, or `Blocked — this folder holds {machine}'s backup`;
    - the folder field, a **Save** button and the hourly switch;
    - the fixed statement;
    - **Back up now** and **Restore…**.

    It polls `GET /api/backup` every 2 s while `running` and every 60 s otherwise.
  - `RestoreDialog` (bits-ui `Dialog`) flow:
    1. A path field, then **Read** → inspect.
    2. A list of courses: `name — new|already here`, size (`formatBytes`) and test count. Ticks follow the spec. Ticking an existing course shows `Replacing deletes this course's questions and test history on this computer.` and needs a second confirm.
    3. An optional **Also restore course settings** tick.
    4. **Restore N courses**, then progress through polling `GET /api/restore`, then a summary listing each skip and failure with its cause.

    After a restore, invalidate `queryKeys.subjects()`.
  - Use no `{@html}` anywhere.

- [ ] **Step 4: Run** `cd web && vp test run && pnpm run check && pnpm run build && cd .. && uv run pytest tests/web/test_icons.py -q`. Expected: PASS, with the `groundly/web/static/page.{js,css}` rebuild committed.

- [ ] **Step 5: Check in the browser.** Run `uv run groundly start --port 8766` with `GROUNDLY_HOME` set to a scratch copy. Open the popover, save a folder under the scratch path, click **Back up now**, then restore into a second scratch home. Check the empty state, the dialog and a foreign-folder prompt.

- [ ] **Step 6: Commit** `git commit -m "feat(web): header backup button, restore dialog, empty-state restore"`

---

### Task 8: Decision record and docs

**Files:**
- Modify (through `/decision`):
  - `docs/groundly-spec.md`: §4, decision 60 in §7, and the layout block.
  - `docs/architecture/data-model.md`: layout, a backup folder section, `install-id`, `backup.lock`, `backup-state.json`.
  - `docs/use-cases/sharing.md`: UC-31 with the spec's acceptance criteria, each naming the test from Tasks 3–7 that proves it.
  - `docs/infrastructure/security.md`: backup folder threat notes, restore as a trust boundary, routes local-only.
  - `docs/infrastructure/distribution.md`: the `launchd`/`cron` alternative.
  - `.claude/rules/architecture.md` and `.claude/rules/grounding-and-privacy.md`: `progress.db` leaves only through a backup the student chose; the page and the process serving it write files outside `~/.groundly`; the page can create courses through restore; `web/` still writes no rows to `store.db` itself.
  - `README.md`, if it lists verbs.
- Test: none new. Run the full suite.

- [ ] **Step 1: Run `/decision`** with the spec's "Decision and docs changes" section as input, so every doc changes in this one commit.
- [ ] **Step 2: Run** `uv run pytest -q && uv run lint-imports && uv run ruff check && uv run pyrefly check`. Expected: all green.
- [ ] **Step 3: Commit** `git commit -m "docs: decision 60 — backup and restore"`
- [ ] **Step 4: Review.** Dispatch `spec-guardian` and `security-reviewer` on the branch diff, and fix their findings in a follow-up commit.
