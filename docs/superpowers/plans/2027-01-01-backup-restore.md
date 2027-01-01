# `backup-restore` — Back up every course and restore it on another computer: Implementation Plan

> **For agentic workers:** steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time, test first. Read **Global Constraints** and **Decisions** before any of them.

**Goal:** `groundly backup --to <folder>` writes every course, its test history included, into a folder, and `groundly restore <folder>` brings the courses back on any computer.

**Architecture:** A backup is the bundle format unzipped, with one more part and files named by their sha256. `sharing` plans, writes and reads it; `practice` supplies the history rows through a port, as `grounding` does for the map. Backups run in a lane of their own in `JobRunner`. A restore is an import job with another reader.

**Tech Stack:** Python ≥3.11, FastAPI, Mediary, Dishka, SQLAlchemy Core, Pydantic, Typer; pytest. No new dependency. No database gets a new version.

**Spec:** [Backup and sharing design](../specs/2026-12-26-v2-backup-and-sharing-design.md), the section "The backup": Must items 20 to 38 and 49, Paul's item 58

**Card:** backup-restore, #122

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

**Shared code:** with `bundles-on-page` (PR 204): `S/container.py` (providers and `_register`), `S/hosts/api.py` (routes and `_STATUS`), `S/modules/sharing/{__init__,application,domain}.py`, `packages/contracts/src/groundly_contracts/api.py`, `.claude/rules/architecture.md` (another line), `docs/v2/architecture-map.md`, `docs/v2/parity.md` (other rows) and the tests `tests/server/test_export.py`, `tests/integration/test_export_http.py`, `tests/security/test_perimeter.py`. This card adds its handlers in a file of its own and only appends elsewhere. Whichever lands second regenerates `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts` and `S/static`, and never merges them by hand. With `mineru-engine` (PR 215): `docs/v2/architecture-map.md`, and `tooling/ci_jobs.py` if Task 10 has to extend it.

**Lands after:** none

**Approved runs:** none

**Removed guards and accepted limits:**

- **Guard narrowed (Task 3):** "one working job per course" no longer covers backups. A backup runs beside an index job's copy phase, an agent run, Check and Submit. In its place: rows are read while holding the course, and read again before the list is replaced.
- **Guard narrowed (Task 6):** export refuses a course with any active job, a waiting agent run included. A backup refuses only one that is being read or imported, or waits for that. Export keeps its refusal.
- **Guard narrowed (Task 4):** RAG refuses other maintenance of a course while it exports. A backup's export gives way instead: it is stopped, and the other operation goes on. A normal export still refuses.
- **Guard narrowed (Task 3):** `remove` and a replacing import go on half a second after they ended a backup, even if its thread still hangs in a slow write. In its place: that thread checks the stop flag after each chunk and right before it replaces the list.
- **Guard narrowed (Task 1):** in a backup's list, `map` may stand without `index`. A bundle still refuses that.
- **Limit:** a source that no scan has read yet has no rows, so its files aren't in the backup, and the summary names it. A course where that is true of every source fails with that cause instead of being backed up empty. This includes a course imported from a bundle of files only, until `groundly index` has run.
- **Limit:** a course that an import would refuse can't be backed up: a file name that import refuses, over 100,000 files, 200,000 passages or 100,000 tests, a stored citation or passage that is too long. It fails with its cause, and the other courses are backed up.
- **Limit:** each request writes a course's map, questions and history into staging to compare them, while holding that course. The spec measured the reading.
- **Limit:** a linked folder that a broken course names can't be checked against the backup folder, because its list of sources can't be read.
- **Limit:** after an update of Groundly, each course makes one job, because the list names the version.
- **Limit:** the first backup after a restore writes the passages anew, because the restore gave the index new times.
- **Limit:** the digest of a list is checked right before the list is replaced. A drive that brings in another list between that check and the rename, some microseconds, isn't noticed.
- **Limit:** an index job that starts between the last check of the course and the rename of the list isn't noticed. The backup then holds the whole state from before it.
- **Limit:** two computers that write to one folder at the same moment can delete each other's temporary and newly stored files. A backup that loses a file before its list is written fails with a cause. A list can also be left that names a file the other one deleted. A restore refuses that course, and the next backup writes the file again.
- **Limit:** without `O_NOFOLLOW` and `dir_fd` (Windows), each part of a path is checked for a link before it is used, not in the same step.

**Paul's part:**

- After the merge: item 58, a real backup to a folder that a drive's app syncs, restored into an empty home from the synced copy. *Access: the drive needs an account.*
- Nothing is due before the merge.

## Global Constraints

- Work from the repository root on `feat/backup-restore`. "Item N" is the spec's numbered acceptance item. `S/` is `apps/server/src/groundly_server/`, `C/` is `packages/contracts/src/groundly_contracts/`, `R/` is `services/rag/src/groundly_rag/`.
- Run Python only through `uv run --locked`. If a package is missing, run `uv sync --locked --all-packages`. If `apps/ui/node_modules` is missing, run `pnpm install --frozen-lockfile` in `apps/ui`.
- Never open, read or write `~/.groundly`. Never stop a server or process you did not start. Checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT` on every command.
- Edit neither the component spec nor the architecture spec. The only rule files you may edit are the two in the header, in Tasks 6 and 7.
- `sharing` holds no SQL and doesn't name a database file, `sqlite`, `sqlalchemy` or `modules.practice`, also not in a comment (`tests/architecture/test_sharing_ownership.py`). Say "the test history". Only `practice/adapters.py` and `container.py` import `infra.progress_db`.
- Nothing an export reaches reads the test history. `ExportBundleHandler` and `GetExportInfoHandler` never get the history port.
- No path, file name, course text or list digest goes into a span or a log line. An OS error is named by its kind alone (`_kind`).
- Everything from a backup is data: causes quote it with `quoted`, and the CLI prints it through `_echo` and `_inert`.
- Everything that touches the backup folder, a source or a hash runs in a thread, never on the event loop, and never while a course's admission is held.
- No MCP tool. No setting. No hourly run. No page for backups. These belong to `backup-hourly-page` or to no card.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Keep the names of tests that `docs/v2/parity.md` lists. If `tests/architecture/test_ci_table.py` fails on a new path, extend `tooling/ci_jobs.py` as it says.
- **The checks** after each task: `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check`, `uv run --locked --all-packages lint-imports --no-cache` and `uv run --locked pytest tests/architecture -q -m "not slow"`. Never run the full suite.
- One commit per task, with a clear message and no Co-Authored-By line. Never amend, and never use a bare `git stash`.
- The spec has no Later item for this card.

## Decisions

**The list**

- **Keys:** a backup's `bundle.json` has all keys of a bundle's, `format` 1 included, plus `tests` (a number). Each file also has `indexed` (bool) and `missing` (`null`, `"unplugged"`, `"gone"` or `"changed"`). An exported bundle keeps exactly its present keys and bytes.
- **Parts:** `materials`, `map`, `questions` and `progress` always; `index` only if at least one file is searchable. `representation` always names the course's index. `pin` and `representation_kind` are set exactly when `index` is a part.
- **The history is one file,** `progress/tests.jsonl`. Its first line is `{"highest_attempt": n, "highest_answer": n}`, always present. Then one line for each test in id order: `id`, `token`, `submitted_at`, `scope_topic_id`, `drawn` and `answers`, each with `id`, `position`, `question_id`, `topic_id`, `kind`, `response`, `correct`, `comment`, `reviewed_at`.
- **Which files:** every row that the last scan found (`available`). `indexed` is `searchable`; every other row is listed with `pages` null. A row that the last scan didn't find is not part of the course.
- **The digest of a list** is the sha256 of the bytes of its `bundle.json`.

**Writing**

- **Temporary names:** `.<name>.<32 hex>.part`, beside the file they become. They are hidden, so a folder whose marker was never finished still counts as empty.
- **Names a backup makes:** the marker, `bundle.json`, `files/<64 lowercase hex>` and the temporary names of these. Nothing else is ever deleted.
- **The note** is `backups.json` in the course's folder: `{"lists": [{"digest", "kept"}], "index": {...}}`, newest last, at most 100 lists. `kept` holds the names that only the list it replaced names, for the newest 10. `index` holds the fingerprint of the index that was last written, with the two data entries, pin, kind and passages. An unreadable note counts as none, so the student is asked rather than a copy overwritten.
- **Did the index change?** The fingerprint is the sha256 over the index's name and, sorted, each searchable file's source, path, sha256 and `indexed_at`. Every outcome that a run records gets that run's time, so reading a file again always changes it.
- **Unchanged** means: the rows give the list in the folder, `written_at` aside; that list is this course's own; each named file is there with its size; no `unplugged` or `gone` file can be opened now; no temporary file lies there; and, if the note knows the list, no file lies in `files/` that neither the list nor its `kept` names. The last two let the next backup clean up after a cut.
- **Order in the job:** passages if needed, then rows again while holding the course, then files, then the note, then the list, then the old files.
- **Read again during a backup** ends it in every phase (item 26). While RAG exports, the index run stops the export. Later, the note step holds the course and compares. Nothing makes the index job wait.
- **A yes** also goes into the note, as the digest of the list it covers. So a cut between the note and the list leads to no second question.
- **A list that can't be parsed** counts as another copy: the student is asked, without a date or counts. A list that can't be *read* (an I/O error) fails that course. Neither is ever taken for "no list".
- **Names that differ only in case:** if the folder holds `APD` and the course is `apd`, the course fails with that cause, on every disk.

**Jobs**

- **Kind `backup`,** `params` `{"folder", "created_at", "confirmed"}`. `jobs.kind` is free text, so `jobs.db` keeps its version.
- **Files that couldn't be copied** are the job's items with status `failed` and the reason as their cause. The CLI reads them from there.
- **A retry of a backup** is refused and names `groundly backup --to <folder>`. Only the request can ask about another copy.
- **`GET /api/jobs`** leaves backups out. `GET /api/jobs?backups=true` adds the newest 20, for `groundly jobs`. The counts in `GET /api/status` leave them out too, because the page reads them.
- **A restore** is a job of kind `import` whose params also hold `digest`. Its handler is the import's, with a second reader.

**Restoring**

- **The title of an index that isn't built** (no file was searchable) comes from RAG's `indexed`, which also refuses a preset that isn't offered. It loads no model.
- **A course is restored only under its own name.** There is no `--as`.

## Coverage

| Item | Task | Tests |
| --- | --- | --- |
| 20 | 7, 8, 12 | `test_a_restored_course_is_the_course_that_was_backed_up` |
| 21 | 6 | `test_the_folder_holds_only_what_the_format_names` |
| 22 | 6 | `test_a_second_backup_makes_no_job_and_asks_rag_nothing`, `test_one_test_changes_only_the_list_and_the_history`, `test_each_change_is_in_the_next_backup` |
| 23 | 10 | `test_a_backup_killed_at_any_moment_restores` on APFS and on exFAT |
| 24 | 6 | `test_a_file_that_cannot_be_copied_is_named_with_its_reason`, `test_an_earlier_copy_counts`, `test_an_edited_file_makes_one_job` |
| 25 | 6, 7 | `test_waiting_and_failed_files_come_back_waiting` |
| 26 | 3, 4, 6, 8 | `test_a_course_being_read_is_skipped`, `test_a_backup_beside_an_agent_run`, `test_a_reread_in_each_phase_keeps_the_earlier_backup`, `test_remove_and_replace_end_a_backup_within_a_second` |
| 27 | 10 | `test_a_slow_folder_holds_nothing_up` |
| 28 | 6 | the five table tests and the four others that Task 6 names |
| 29 | 5 | `test_a_folder_is_refused_and_nothing_is_written`, `test_no_link_inside_is_followed` |
| 30 | 5, 6 | `test_only_names_a_backup_makes_are_deleted` |
| 31 | 7, 9 | `test_a_course_already_here_is_skipped`, `test_replace_asks_for_each_course`, `test_one_failed_restore_stops_no_other` |
| 32 | 7 | `test_missing_and_damaged_files_are_counted`, `test_a_backup_that_changed_since_it_was_shown_is_refused` |
| 33 | 2, 7 | `test_a_hostile_history_is_refused`, `test_a_hostile_backup_changes_nothing` |
| 34 | 1, 7, 9 | `test_import_refuses_a_backup`, `test_restore_refuses_a_zip`, `test_export_refuses_the_history_part` |
| 35 | 7 | `test_a_restored_history_goes_on` |
| 36 | 7, 10 | `test_a_restore_cut_anywhere_leaves_a_whole_course`, `test_a_retried_replacing_restore_is_refused` |
| 37 | 3, 8, 9 | `test_the_backup_routes_refuse_foreign_requests`, `test_a_backup_leaves_no_private_text`, `test_the_page_never_sees_a_backup`, `test_text_from_a_backup_is_printed_inert` |
| 38 | 6, 7 | the two rule files; read in review |
| 49 | 8, 11 | `tests/architecture/test_openapi_drift.py`, the parity tests, and the counterparts that Task 11 names |
| 58 | none | Paul, after the merge |

## Review Focus

- Can anything lead to a list being replaced that this course neither wrote nor was given a yes for?
- Can any path delete or write through a link, or delete a name that a backup doesn't make?
- Is the backup folder or a source ever touched while a course's admission is held?
- Can an export, also indirectly, reach the test history?
- Does a hung thread of a backup block `remove`, an import, an index job or `groundly stop`?
- Is a course that lost rows or files ever reported as backed up?

---

### Task 1: The list, and who may read it

**Files:**

- Modify: `S/modules/sharing/domain.py`, `S/modules/sharing/adapters.py` (`_opened`), `S/modules/sharing/__init__.py`
- Test: `tests/server/test_backup_format.py` (new), `tests/server/test_bundle_format.py`, `tests/server/test_bundle_reader.py`, `tests/server/test_export.py`

**Interfaces:**

- `BackupFile(BundleFile)` with `indexed: bool`, `missing: Missing | None`; `Missing = Literal["unplugged", "gone", "changed"]`.
- `BackupList(BundleManifest)` with `tests: int`; its `files` are `BackupFile`.
- `HISTORY_ENTRY = "progress/tests.jsonl"`, `BACKUP_FORMAT = 1`, `MARKER = "groundly-backup.json"`.
- `read_list(raw: bytes) -> BackupList`, raising `InvalidBundle`. `read_manifest(raw)` keeps its signature. Both share the present checks; the code isn't copied.
- `list_digest(raw: bytes) -> str`.
- `stored_files(listed: BackupList) -> dict[str, int]`: each name under `files/` that the list needs, with its size: its entries and its files without `missing`. Two uses of one sha256 with different sizes raise `InvalidBundle`.

**What must hold:**

- `read_list` accepts exactly the keys, parts and nulls under "The list" above. Unknown keys, an unknown `missing`, `indexed` that isn't a bool, `pages` on an unindexed file, `index` without an indexed file or the reverse: `InvalidBundle`.
- `read_manifest` refuses a `progress` part, before any other check of parts or keys, and a file with a `missing` or `indexed` key: "this is a backup, not a bundle — only `groundly restore <folder>` takes it".
- `PARTS` and `parse_parts` stay as they are, so `--parts progress` stays an unknown part.
- `_opened` on a folder that holds the marker or a `bundle.json` gives the same message. Another folder keeps "is not a file".
- `manifest_bytes` of a bundle gives the same bytes as before.

**Steps:**

- [ ] **Step 1: Write the failing tests.** `test_backup_format.py`: `test_a_list_is_read_back_as_written`, with and without `index`; `test_a_faulty_list_is_refused`, one case for each refusal above, and for a path that escapes, a name listed twice and two names that differ in case; `test_one_digest_with_two_sizes_is_refused`. `test_bundle_reader.py`: `test_import_refuses_a_backup`, for a zip with a `progress` part, a zip with a missing file and a backup's folder, each with the message. `test_export.py`: `test_export_refuses_the_history_part`. `test_bundle_format.py`: `test_a_bundles_manifest_keeps_its_keys`, against a literal set of keys.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4:** Run the four files and `tests/security/test_bundle_import.py`, then the checks. Commit: `feat(sharing): read and write a backup's list`.

### Task 2: The test history as rows

**Files:**

- Create: `S/infra/data_lines.py`, `S/modules/practice/transfer.py`
- Modify: `S/modules/grounding/application/transfer.py` (uses the shared reader), `S/modules/practice/{adapters,ports,__init__}.py`, `S/modules/sharing/ports.py`, `S/container.py`, `pyproject.toml` (layers)
- Test: `tests/server/test_history_transfer.py` (new), `tests/server/test_bank_transfer.py`

**Interfaces:**

- `infra/data_lines.py` holds what `grounding`'s transfer has today and both need: the strict base model, the line writer, the line reader with its 4 MiB limit, and the wording of a fault. It is pure and raises a `LineFault(file, line, cause)`, a `ValueError`. `InvalidMapData` stays exported by `grounding`, as a subclass with the same message.
- `sharing/ports.py`: `HistoryData` with `async dump(subject, folder) -> int`, the number of tests, `async load(staged_home, subject, folder, highest_question: int, highest_topic: int) -> int` and `async count(subject) -> int`.
- `MapData.load`'s result `MapCounts` gains `highest_topic: int = 0` and `highest_question: int = 0`.
- `practice/transfer.py`: `HistoryTransfer(store: HistoryStore)`, which implements `HistoryData` without importing it, and `InvalidHistory(LineFault)`, exported by `practice`. The SQL is in `practice/adapters.py`, `SqlHistoryStore`.
- `pyproject.toml`: the contract "Core module layers" reads `"(application) : (backup) : (transfer)"` in the place of `"(application)"`. `backup` is Task 6's file.

**What must hold:**

- `dump` reads in one transaction. A course without a test history writes a header with two zeros, and no database is created.
- `dump` refuses over `MAX_TESTS = 100_000` tests, as `load` does: "the test history holds more than 100000 tests, the most a backup carries".
- `load` writes everything in one transaction and sets `sqlite_sequence` of both tables to the header's numbers, so an id is never given twice. It disposes of its engine, so the staged folder can be renamed.
- Checks, each naming file, line and cause, never text: strict types and no unknown keys; kinds `single`, `multiple`, `open`; test ids, answer ids and tokens once; ids at most the header's; 1 to `MAX_ANSWERS` answers, at most `drawn`, and `drawn` at most `MAX_ANSWERS`; positions exactly 0 to n-1; `question_id` and `topic_id` at most the bank's highest; `response` of the shape and lengths that Submit stores for its kind; `correct` is null only for `open`; `comment` and `reviewed_at` only on `open`; times are ISO-8601. Use `practice`'s own constants.
- An answer whose question isn't in the bank is accepted.

**Steps:**

- [ ] **Step 1: Write the failing tests.** `test_a_history_comes_back_row_for_row`: reviewed and waiting answers, each kind, ids with gaps; all rows and both sequences are equal, and a second `dump` gives the same bytes. `test_an_empty_history_creates_no_database`. `test_a_hostile_history_is_refused`: one case for each check above; nothing is stored. `test_a_test_that_lost_a_question_loads`: `drawn` 3 with 2 answers, one of a question that is gone. `test_ids_go_on_after_a_load`: a new test and a new answer get ids above the header's. `test_no_message_quotes_a_line`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Move the shared reader first. `tests/server/test_bank_transfer.py` passes unchanged. Then build the rest.
- [ ] **Step 4:** Run `tests/server/test_history_transfer.py`, `test_bank_transfer.py`, `test_progress_db.py`, `test_import.py`, `test_export.py` and the checks. Commit: `feat(practice): write and read the test history as rows`.

### Task 3: A lane for backups

**Files:**

- Modify: `S/modules/jobs/{domain,application,ports,adapters,__init__}.py`, `S/modules/subjects/{application,ports}.py` (`ActiveJobs`, `RemoveSubjectHandler`), `S/modules/sharing/{application,ports}.py` (`Admissions`, the import's placing), `S/container.py` (`PublishedJobEvents`)
- Test: `tests/server/test_backup_lane.py` (new), `tests/server/test_jobs_store.py`, `tests/server/test_import.py`, `tests/server/test_handlers.py`, `tests/server/fakes.py`

**Interfaces:**

- `Job.kind` gains `"backup"`. `JobChanged.kind` doesn't: nothing publishes a backup.
- `BackupExecutor.run(job_id, subject, folder, created_at, confirmed, on_outcomes, cancel, on_progress) -> bool`, True when it stopped on the cancel. `JobRunner(..., backups: BackupExecutor | None = None)`.
- `JobRunner.enqueue_backup(subject, folder: str, created_at: str, confirmed: str | None) -> Job`. The caller holds the admission.
- `JobRunner.reading(subject) -> bool`: an index or import job of the course is queued, running or being cancelled. Case is ignored.
- `JobRunner.end_backups(subject, cause: str) -> None`.
- `ListJobs(limit=50, backups: bool = False)`; `JobStore.listed(limit)` leaves backups out; `JobStore.backups(limit)`.
- `BackupNotRetryable(job_id)`: "job 7 was a backup — run `groundly backup --to <folder>` again". `<folder>` stands there literally: no route returns a path that its request didn't name.

**What must hold:**

- One backup works at a time, oldest first. It takes no place in the other lanes: `active`, `refuse_busy`, `_busy`, `running`, `working` and `queued` ignore it. `progress()` includes it.
- The lane starts its next job only when the executor has returned, so a hung thread never has a second one beside it.
- The same course and folder, waiting or working: `enqueue_backup` returns that job. If `confirmed` is given and the job still waits, the job takes it over. If it already works without it, the job goes on and ends with its own cause.
- `end_backups` ends every backup of the course, to any folder. A waiting one is recorded `failed` with the cause at once. A working one gets its cancel event and is recorded `failed` with the cause when it returns. The call waits for that at most 0.5 s and then returns, whatever the thread does. RAG's drop may wait another 0.5 s (Task 4), so both together stay within the spec's second. It is called while the caller holds the admission, so the executor must never wait for an admission without also watching the cancel.
- `RemoveSubjectHandler` calls it after its refusal of active jobs and before `rag.drop`: "apd was removed during its backup". The import calls it under its second admission, right before `place`, when it replaces: "apd was replaced during its backup".
- A cancel by the student ends as `cancelled`. A stop or crash leaves `interrupted`, like other jobs. Nothing restarts.
- Backups never count among the 50 newest jobs, nor as the last to have ended.

**Steps:**

- [ ] **Step 1: Write the failing tests** with a fake executor that waits on an event. `test_backups_run_one_at_a_time_beside_everything`: an index job and a run of the same course start meanwhile. `test_asking_again_returns_the_job`, and with another folder it is a new job. `test_a_yes_reaches_a_waiting_backup`. `test_ending_a_backup_waits_half_a_second_at_most`: with an executor that ignores the cancel, the call returns in under 0.8 s, the next backup doesn't start, and the job ends `failed` with the cause once the executor returns. `test_ending_takes_waiting_backups_and_other_folders`. `test_a_cancelled_backup_is_cancelled`. `test_a_stop_leaves_backups_interrupted`. `test_a_backup_is_not_retried`. `test_jobs_store.py`: `test_backups_never_fill_the_newest_jobs`, with 60 backups after 50 other jobs. `test_the_page_never_sees_a_backup`: no event is published, and the counts stay 0. `test_handlers.py`: `remove` ends a backup before it drops the index. `test_import.py`: a replacing import ends it before `place`; an import into a new name doesn't call it.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4:** Run the named files and `tests/server/test_job_runner.py`, `test_run_lane.py`, `test_system.py`, `tests/integration/test_jobs_http.py`, `test_events.py`, and the checks. Commit: `feat(jobs): a lane of its own for backups`.

### Task 4: A backup's export gives way

**Files:**

- Modify: `C/rag.py` (`RagTransferExportRequest`, `RagTransferExport`), `R/app.py`, `R/transfer.py`, `S/infra/rag.py` only if the reply's check needs it
- Test: `tests/rag/test_transfer.py`, `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**

- `RagTransferExportRequest.operation: str | None = None`; `RagTransferExport.cancelled: bool = False`.
- `export_passages(store, folder, req, stop: threading.Event | None = None)`.

**What must hold:**

- With an `operation`, the export is registered like a build, so `POST /index/{operation}/cancel` stops it, and it is marked as one that gives way.
- `/index` and every caller of `_reserve_maintenance` stop such an export of the same course and wait for its end, then reserve. The two drops wait at most 0.5 s, the others 5 s. Waiting and reserving happen under one `threading.Condition` on `in_flight_lock`, so nothing gets in between. After that time the present 409 is given. `/index` waits in the threadpool, not on the event loop.
- Without an `operation` nothing changes: others get 409 while it exports.
- The export stops between two passages, and inside a long query through SQLite's progress handler. It then replies `cancelled`, with no passages. The handler is removed afterwards.
- Searches, page reads and citation lookups aren't refused during an export. That is so today; a test keeps it.

**Steps:**

- [ ] **Step 1: Write the failing tests** against the real RAG app, with an index whose export is held open by an event in a patched row. `test_a_backups_export_gives_way`: for `/index`, drop of the course, drop of an index, cache prune and cache clear, each succeeds and the export replies `cancelled`. `test_a_bundles_export_still_refuses_others`: 409 as today. `test_an_export_is_cancelled_by_its_operation`. `test_a_course_is_searched_while_it_is_exported`. `test_another_courses_export_is_left_alone`. In `test_transfer.py`: `test_a_stopped_export_ends_inside_a_query`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4:** Run the three files and `tests/server/test_export.py`, and the checks. Commit: `feat(rag): let a backup's export give way to other work`.

### Task 5: The folder

**Files:**

- Modify: `S/modules/sharing/{adapters,ports,domain,__init__}.py`, `S/modules/subjects/{application,__init__}.py` (only to export the overlap check that linking uses)
- Test: `tests/server/test_backup_folder.py` (new), `tests/security/test_backup_folder.py` (new)

**Interfaces:** the port `BackupFolders`, implemented by `FolderBackups` in `adapters.py`. All calls are blocking.

- `check(folder: Path, closed: Sequence[Path]) -> Path`: the resolved folder, or `BackupFolderRefused(cause)`. Writes nothing.
- `prepare(folder)`: creates the folder and its marker if they aren't there.
- `courses(folder) -> list[str]`: the names of the folders in it, hidden ones left out. Raises `NotABackup` without a marker.
- `held(folder, subject) -> Held | None`: the list's bytes and digest, the parsed `BackupList` or its cause, and `names`: each own name in `files/` with its size, and whether temporary files lie there.
- `store(folder, subject, sha256, size, source: Callable[[], BinaryIO], stop, wrote) -> bool`: copies into a temporary file while it hashes. False, and no file left, when the bytes differ.
- `replace_list(folder, subject, raw: bytes, allowed: Collection[str], stop)`: raises `OtherList` if the folder's list isn't absent and its digest isn't in `allowed`.
- `delete(folder, subject, names: Collection[str], stop)`.
- `open_file(folder, subject, sha256) -> BinaryIO`, for the restore.

**What must hold:**

- **Refused, in this order,** each with its cause: not an absolute path; a file; a parent that doesn't exist; inside, equal to or around Groundly's home or a linked folder; not empty and without a marker; a marker that is a link, unreadable or of another format ("made by a later Groundly"). Hidden entries don't count. The overlap check is the one linking uses (`within`), which compares by identity, so links and other spellings don't pass it. For a folder that doesn't exist yet, it is asked of the parent, and the folder's own path is compared too.
- **Links:** the folder's path is resolved once. Below it, each step opens with `O_DIRECTORY | O_NOFOLLOW` and `dir_fd`, as `subjects/adapters/material_files.py` does, and each file with `O_NOFOLLOW`; creating, renaming and deleting use the same `dir_fd`. Where the platform has neither, each part is checked with `lstat` and `is_junction` first. A link in the place of a course's folder, of `files` or of a list fails that course: "apd in the backup folder is a link — Groundly doesn't follow it". A link under `files/` with a digest's name isn't one of `names`, so it is replaced by the rename and never opened.
- **Special files:** everything in the folder is opened with `O_NONBLOCK` and used only if `fstat` says it is a regular file, so a pipe never hangs a thread. A list over `MAX_MANIFEST_BYTES` isn't read into memory: it counts as one that can't be parsed, and its digest is computed in chunks.
- **Each file:** created with `O_CREAT | O_EXCL`, mode 0600, written in chunks of 1 MiB with `stop` asked before each, flushed with the registry's `_sync` rule (`F_FULLFSYNC`, else `fsync`), renamed, and the folder synced. An experiment on an exFAT image showed that `F_FULLFSYNC`, `fsync` of a folder and `os.replace` with `dir_fd` all work there, and that macOS adds `._` files.
- **`replace_list`** writes and flushes the temporary file, then asks `stop`, then compares the digest, then renames. Nothing else stands between the comparison and the rename.
- **`delete`** takes only names of 64 lowercase hex characters, and temporary names of this format in the course's folder and in `files/`. It checks the pattern itself and refuses anything else with a `ValueError`. An entry that is not a regular file stays.
- **Causes:** a full disk is "the disk is full"; a folder that is gone is "the backup folder can't be reached"; others by their kind.

**Steps:**

- [ ] **Step 1: Write the failing tests.** `test_backup_folder.py`: `test_a_folder_is_refused_and_nothing_is_written`, one case for each refusal, also through a link, through another spelling of the case where the disk ignores it, and for a folder *around* a linked one; the tree is compared before and after. `test_an_empty_folder_and_a_cut_one_are_taken`: hidden files only, and a leftover temporary marker. `test_a_file_is_stored_whole_or_not_at_all`: wrong bytes, a stop after the first chunk, an error while writing. `test_another_list_is_never_replaced`: the list changes while the new one is flushed (patch the sync). `test_a_stop_after_the_flush_keeps_the_list`. `test_only_names_a_backup_makes_are_deleted`: `._<sha>`, `.DS_Store`, `notes.pdf`, `desktop.ini`, a folder with a digest's name and uppercase hex all stay. `tests/security/test_backup_folder.py`: `test_no_link_inside_is_followed`: a link as the course's folder, as `files`, as the list, as a stored file and as a temporary name, for reading, writing and deleting; the target outside keeps its bytes and gets no new file. `test_a_folder_swapped_for_a_link_is_not_followed`: swapped between two calls. `test_a_pipe_hangs_nothing`: as the marker, the list and a stored file, each answered within 1 s. `test_an_endless_list_is_not_loaded`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4:** Run the two files, `tests/server/test_bundle_reader.py` and the checks. Commit: `feat(sharing): write a backup folder that no cut can break`.

### Task 6: Backing up

**Files:**

- Create: `S/modules/sharing/backup.py`
- Modify: `S/modules/sharing/{domain,ports,__init__}.py`, `S/modules/subjects/{application,ports}.py`, `S/modules/subjects/adapters/files.py` (the note's text, read and written), `S/container.py`, `.claude/rules/architecture.md`
- Test: `tests/server/test_backup.py` (new)

**Interfaces:**

- `BackUp(folder: str, confirmed: Mapping[str, str])`, a command: `BackupReport(courses, left)`. Each `CourseBackup` has `subject`, `state` (`"job"`, `"unchanged"`, `"busy"`, `"other"`, `"failed"`), `job`, `cause`, `other: OtherCopy | None` (`digest`, `written_at`, `questions`, `tests`; the last three null when it can't be read) `missing`, the files with their reasons, and `unread`, the sources without any row, whose files the backup lacks. `left` names the folders in the backup that are no course here.
- `RunBackupJob(subject, folder, created_at, confirmed, on_outcomes, cancel, on_progress)`, internal, dispatched by a `DispatchingBackups` in `container.py` that mirrors `DispatchingImporter`, with its own tuple of causes.
- `SubjectFiles` gains `names()`, which includes broken courses, `backup_note(subject) -> str | None` and `write_backup_note(subject, created_at, text)`. The write is durable and atomic, and refuses when the manifest's `created_at` is another or the manifest is gone, so it never recreates a removed course's folder.
- `Admissions` gains `reading(subject)` and `enqueue_backup(...)`.
- Note functions, pure, in `domain.py`: `read_note(text) -> Note`, `Note.noted(digest, kept)`, `Note.owns(digest)`.

**The request,** for each course by itself. A failure of one is that course's `failed`, with its cause:

1. `check` the folder once, for all courses, against Groundly's home and every linked folder. They come from a method of its own, `SubjectFiles.linked_folders()`, which skips a course whose sources can't be read. `CoreSubjectFacts.closed_paths()`, which the sandbox relies on, stays as it is and keeps raising. Then `prepare`.
2. Outside the admission: `held(folder, subject)`.
3. Holding the admission: manifest, `reading` → `busy`, rows, sources, note; dump map, questions and history into a folder of `transfer("backup")`. An index or import never begins meanwhile.
4. Outside again: hash what was dumped and build the list these rows give. A file takes its `missing` from the list in the folder when path and sha256 are the same. Otherwise it counts as not missing. The index entries come from the note if the fingerprint is the same and both files are in the folder; otherwise the course has changed.
5. Compare as "Unchanged" above says. For `unplugged` and `gone`, open the file without reading it.
6. Changed, or to be cleaned: if the folder's list isn't absent, isn't `owns`, and isn't the one `confirmed` names → `other`. Otherwise `enqueue_backup`, under the admission, after `reading` and the marker were asked again.
7. The staging folder is removed.

**The job:**

1. Holding the admission: the marker and `reading` are asked and the rows are read. Without it: if the fingerprint is new or its files aren't in the folder, RAG exports into staging, with an `operation`. A cancel is sent again every 0.5 s, as for a build. If the export gives no passages, the cause is found in this order, holding the course again:
   - the job was cancelled or ended: that;
   - the course was removed or replaced: that;
   - it is being read, or its fingerprint is another: "apd was read again during its backup — its earlier backup stays";
   - the reply names stale files: `SubjectStale`, which names `groundly index apd`;
   - the reply is `cancelled`: "the backup of apd gave way to other work on its index — run `groundly backup` again";
   - RAG failed or refused, such as over a passage that is too long: RAG's own cause.
2. Holding the admission again: the marker and `reading` are asked, rows are read, the fingerprint is compared with step 1, and map, questions and history are dumped. They are hashed after the admission is released. A removed or replaced course, or one being read, ends the job with that cause.
3. Without the admission: each needed name that isn't in `held.names` with its size is stored. A course file comes from its source: the source's folder isn't there → `unplugged`; the file can't be opened → `gone`; the bytes differ → `changed`. A file that the folder's list marks as `changed` at the same path and sha256 keeps that mark and isn't read. A file whose sha256 is already in the folder is never opened. Progress counts bytes. The missing ones are recorded as items.
4. Holding the admission: marker and `reading` again, and the file rows and fingerprint must equal those of step 2. Then the note is written: the new digest with its `kept`, the digest of `confirmed` if that is the list in the folder, and the index's entries.
5. `replace_list`, allowing absent, the note's own digests and `confirmed`. `OtherList` ends the job: "another copy of apd appeared in the folder meanwhile — run `groundly backup` again".
6. Delete every own name that neither the new list nor the replaced one names, and the temporary files.

Waiting for the admission also watches `cancel`. If the index changed between the request and the job, the job takes the newer state. A list equal to the one in the folder isn't written again: then only step 6 runs.

**What must hold besides:**

- A course with sources but no recorded index: `failed`, "no file of apd has been read yet — run `groundly index apd`, then back up again". The same for a course without any source or file, with "apd holds nothing to back up".
- With no searchable file, RAG isn't asked and the list has no `index` part.
- Causes never suggest `--parts`. Wordings that do today are made without it here.
- The list holds no path of a source and nothing of the note.
- Span of the job: `groundly.count` (files), `groundly.bytes` (written), `groundly.outcome`.
- `.claude/rules/architecture.md`: in the bullet about lanes: backups have a lane of their own, one at a time, which runs beside a course's other job; a backup changes nothing in the course but its own note, `backups.json`; removing or replacing a course first ends it. In the bullet "Long work runs as jobs" nothing changes.

**Steps:**

- [ ] **Step 1: Write the failing tests,** with real subject files, `BankTransfer`, `HistoryTransfer` and `FolderBackups`, and a fake RAG that records what it is asked.
  - Item 21: `test_the_folder_holds_only_what_the_format_names`: every name matches the format; no file holds the home's path, a source's path or the note.
  - Item 22: `test_a_second_backup_makes_no_job_and_asks_rag_nothing`: the same names, bytes and times. `test_one_test_changes_only_the_list_and_the_history`. `test_each_change_is_in_the_next_backup`: title, map, question, review, file.
  - Item 24: `test_a_file_that_cannot_be_copied_is_named_with_its_reason`, for each reason. `test_an_earlier_copy_counts`. `test_a_source_that_is_back_is_copied`. `test_an_edited_file_makes_one_job`: edited before the first backup; the second request makes none and never opens the file.
  - Item 26: `test_a_course_being_read_is_skipped`, queued and running, index and import. `test_a_reread_in_each_phase_keeps_the_earlier_backup`: during RAG's export, during the copying and finished before the note step. `test_a_failed_export_names_its_own_cause`, one case for each of the six above. `test_a_course_removed_or_replaced_in_each_phase_keeps_the_earlier_backup`, and no folder of the removed course comes back. `test_a_question_stored_meanwhile_is_whole_or_absent`.
  - Item 28, the table: `test_a_new_course_of_the_name_asks`, `test_a_course_replaced_by_an_import_asks_once`, `test_the_first_backup_after_a_restore_goes_through` (the note is planted here; Task 7 writes it), `test_a_restored_course_asks_after_the_old_computer_wrote`, `test_the_second_of_two_computers_asks`.
  - Item 28, the rest: `test_a_removed_or_broken_course_stays_in_the_backup`. `test_a_list_that_arrives_after_the_yes_is_kept`, before the job starts, while it waits and while it copies. `test_a_cut_after_the_note_asks_nothing`, also after a yes. `test_an_unreadable_list_asks_without_counts`.
  - `test_one_bad_course_stops_no_other`: a broken manifest, a file name import refuses, a history over the limit. `test_a_course_never_read_says_so`. `test_a_source_never_read_is_named`. `test_a_changed_file_is_not_read_again_by_another_change`. `test_a_broken_course_leaves_the_sandboxs_folders_strict`: `closed_paths()` still raises. `test_a_course_with_only_waiting_files_is_backed_up`. `test_a_cut_cleanup_is_finished_by_the_next_backup`. `test_a_name_in_other_case_is_refused`. `test_the_note_keeps_a_hundred_lists`. `test_nothing_outside_is_touched_while_a_course_is_held`: every call of the folder port and every opened source finds the admission free.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it, and edit the rule.
- [ ] **Step 4:** Run `tests/server/test_backup.py`, `test_backup_lane.py`, `test_backup_folder.py`, `test_subject_registry.py`, `test_export.py` and the checks. Commit: `feat(sharing): back up every course into a folder`.

### Task 7: Restoring

**Files:**

- Modify: `S/modules/sharing/backup.py` (info and request), `S/modules/sharing/application.py` (the import job), `S/modules/sharing/{adapters,domain,ports,__init__}.py`, `S/modules/jobs/{application,domain,ports}.py` (the `digest` param and the refused retry), `S/container.py` (causes, wiring), `.claude/rules/grounding-and-privacy.md`
- Test: `tests/server/test_restore.py` (new), `tests/security/test_backup_restore.py` (new), `tests/server/test_import.py`

**Interfaces:**

- `GetRestoreInfo(folder)`, a query: for each course `subject`, `cause` or `digest`, `written_at`, `size`, `files`, `questions`, `tests`, `missing`, `exists`, `existing_questions`, `existing_tests`.
- `Restore(folder, courses: Sequence[Chosen])` with `Chosen(subject, digest, replace)`, a command: for each course its job or its cause.
- `enqueue_import(..., digest: str | None = None)`, `ImportExecutor.run(..., digest=None)`, `RunImportJob.digest: str | None = None`. With a digest, the handler uses the reader `FolderBundles`, which has the `manifest` and `extract` of the port `Bundles`.
- `RestoreRetryRefused(job_id, subject)`, whose text says `<folder>` literally too.

**What must hold:**

- **A zip,** or any file: "unzip it first — if the drive gave you several, unzip them all into one folder". A folder without a marker: "<folder> is not a Groundly backup".
- **Info** reads lists only. A course whose list can't be read, whose folder is a link, or whose list names another course has its cause. A folder without a list is left out if it holds no own name except temporary ones; otherwise its cause is "its backup never finished".
- **The request** refuses, for that course alone: a digest that isn't the list's ("the backup of apd changed since it was shown — run `groundly restore` again"), a course that is here without `replace`, a busy one, a name that differs from one here only in case. The others get their jobs.
- **The job** reads the list again and compares the digest before anything else. `FolderBundles.extract` first compares the size of every needed file, then copies each into staging while hashing it, with `_new_file` from the zip reader, so no name leaves its folder and no link is followed. It counts all files that are absent, of another size or of another digest, and then refuses: "3 files of this backup are missing or incomplete — wait until the drive has synced, then try again", with "1 file … is". It checks for free space as the zip reader does.
- **The build,** beyond what an import does: history is loaded after the map and questions, with their highest ids, and its count must equal `tests`. Only files with `indexed` go to RAG. With no `index` part RAG builds nothing, and the title comes from `indexed`. Rows: an indexed file as today, with `mtime_ns` 0 if `missing`; another file has status null, no pages and no outcome. A file marked as missing gets no bytes, and the folder of each source exists even if it is empty, so the next scan finds the files gone.
- The staged course gets a new `created_at` and a note whose only list is the one it was restored from.
- **A retry** of a restore that replaces: `RestoreRetryRefused`, "job 7 would replace apd — run `groundly restore <folder> apd --replace`, which asks first". Another retry goes through the present checks.
- Causes that can quote SQL or paths stay out, as for imports: new ones go into `_IMPORT_CAUSES`, whose completeness test is in `test_import.py`.
- `.claude/rules/grounding-and-privacy.md`, **Privacy and models:** the test history leaves only as rows in a backup to a folder the student chose, never as a database; a backup overwrites only a list that its own course wrote or was restored from, or one the student said yes to; `import` refuses a backup, and only `restore` takes it. The sentences there that say less are replaced, not repeated.

**Steps:**

- [ ] **Step 1: Write the failing tests.**
  - `test_restore.py`: `test_a_restored_course_has_the_same_rows`: map, questions, evidence, tests, files. `test_waiting_and_failed_files_come_back_waiting`, and RAG is asked only for the others. `test_a_course_with_only_waiting_files_is_restored`. `test_a_missing_file_keeps_its_passages`. `test_a_course_already_here_is_skipped`. `test_one_failed_restore_stops_no_other`. `test_missing_and_damaged_files_are_counted`: absent, cut short, changed; one and three. `test_a_backup_that_changed_since_it_was_shown_is_refused`, before the request and before the job. `test_restore_refuses_a_zip`. `test_a_restored_history_goes_on` (item 35): Check and Submit of a test drawn before are refused, a waiting answer is reviewed, and a new test, topic and question get new ids. `test_a_retried_replacing_restore_is_refused`. `test_a_restored_course_notes_its_list`, then a backup to that folder asks nothing. `test_a_restore_cut_anywhere_leaves_a_whole_course`: the process's end is raised before and after each step up to and after the renames, as the import's test of that kind does.
  - `tests/security/test_backup_restore.py`: `test_a_hostile_backup_changes_nothing`: each case of `tests/security/test_bundle_import.py` that a folder can express, a pipe in the place of the list or a file, and each hostile history of Task 2; the course that is here stays byte for byte, and another course in the same backup restores. `test_a_file_swapped_for_a_link_after_the_list_was_shown_is_not_followed`. `test_no_cause_holds_text_of_a_backup_uncut`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it, and edit the rule.
- [ ] **Step 4:** Run the named files, `tests/security/test_bundle_import.py`, `tests/server/test_job_runner.py`, `test_backup.py` and the checks. Commit: `feat(sharing): restore courses from a backup folder`.

### Task 8: Routes, contracts and the client

**UI:** yes

**Files:**

- Modify: `C/api.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/ui/src/lib/courses/CourseRow.svelte`
- Regenerate: `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts`, `S/static`
- Test: `tests/integration/test_backup_http.py` (new), `tests/security/test_perimeter.py`, `tests/security/test_trace_privacy.py`, `tests/contracts/test_dtos.py`, `tests/client/test_client.py`

**Interfaces:**

- `POST /api/backup` with `BackupBody(folder: str, confirmed: dict[str, str] = {})` → `BackupReply`. `POST /api/restore/info` with `RestoreInfoBody(folder: str)` → `RestoreInfo`. `POST /api/restore` with `RestoreBody(folder: str, courses: list[RestoreChoice])`, at least one and each once → `202`, `RestoreReply`. Fields as in Tasks 6 and 7.
- `GET /api/jobs?backups=true`.
- `JobInfo.kind` gains `"backup"`; `JobEvent.kind` doesn't.
- Client: `back_up(folder, confirmed)`, `restore_info(folder)`, `restore(folder, courses)`, `jobs(backups=False)`. `back_up` gets a timeout that fits many courses; use the longest one the client has today.

**What must hold:**

- The three routes accept a missing Origin, because the CLI sends none, and refuse a foreign one, a foreign Host and a body that isn't JSON. They are on no list of routes that only the page uses.
- `BackupFolderRefused`, `NotABackup` and the zip's refusal are 422. What concerns one course is in the reply, not a status.
- No route returns a path other than the folder the request named.
- `CourseRow.svelte`: the map of words gains `backup: "the backup"`, only so that the types fit. The page never gets such a job.

**Steps:**

- [ ] **Step 1: Write the failing tests.** `test_backup_http.py`, with the fixture `core`: `test_a_restored_course_is_the_course_that_was_backed_up` (item 20): two courses with a map, questions, reviewed and waiting answers, a linked, a copied and an unplugged source; restored into a second home. The same map, questions, tests, results, comments, mastery and Study next, `search` returns the same passages and a citation opens its page, while the embedder and the extractor of the second home fail on any use except the one query. `test_a_backup_beside_an_agent_run`, with the fake agent. `test_remove_and_replace_end_a_backup_within_a_second`, with the real RAG app, in each phase, an export of many passages included: the whole `remove` takes at most 1 s longer than without a backup. `test_backups_are_listed_only_when_asked_for`. `test_perimeter.py`: `test_the_backup_routes_refuse_foreign_requests`; nothing is written. `test_trace_privacy.py`: `test_a_backup_leaves_no_private_text`: folder, course files' names, title, question and answer texts are in no span and not in `server.log`, after a backup, a failed one, a restore and a refused one; wait for the job spans with `until_jobs_traced`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it. Then regenerate:

  ```sh
  uv run --locked python -m tooling.export_openapi
  (cd apps/ui && pnpm run gen:api && pnpm exec vp lint && pnpm run check && pnpm run build)
  ```

- [ ] **Step 4:** Run the named files, `tests/integration/test_import_http.py`, `test_export_http.py`, `test_events.py`, `uv run --locked pytest tests/browser/test_sidebar.py -q`, and the checks. Commit: `feat(api): routes for backup and restore`.

### Task 9: The commands

**Files:**

- Modify: `apps/cli/src/groundly_cli/app.py`
- Test: `tests/cli/test_backup.py` (new), `tests/cli/test_cli.py`

**`groundly backup --to <folder> [-y]`:**

- `--to` is required. The path is made absolute in the CLI and sent as typed otherwise; Core resolves it.
- The first request sends no digest. For each `other`: "the folder holds another copy of apd, written <time>, with 40 questions and 3 tests — overwrite it?", or "… another copy of apd that can't be read — overwrite it?". A no skips that course only. `-y` answers yes.
- With any yes, a second request names those digests. Its answer counts for the courses that were asked about and for any course it gives a job; for all others the first answer stays. Otherwise a course whose first job is already done would be called unchanged.
- It follows each job with a percentage, and Ctrl-C leaves the jobs working, as elsewhere.
- **At the end** one line for each course: backed up, unchanged, skipped (being read, or the student said no) or failed with the cause; under it each file that couldn't be copied, with its reason, and each unread source: "no file of slides has been read yet, so none is in the backup — run `groundly index apd`". Then for each name in `left`: "os is still in the backup — delete its folder there if you don't want it". Exit code 1 if a course failed.

**`groundly restore <folder> [courses] [--replace] [-y]`:**

- It lists every course: when it was written, size, tests, files missing, new or already here, or its cause. Named courses limit what is restored, and a name the backup doesn't hold is an error before anything starts.
- New courses: one question for all. A course that is here is skipped and named without `--replace`, also with `-y`. With it, each is asked for: "replace apd? Its 40 questions, its test history and any copied files on this computer are deleted". `-y` skips all questions.
- The request names the digests that were shown. Nothing to restore: it says so and exits 0.
- It follows each job. **At the end** each course as restored, skipped or failed. For files marked as missing it names them and `groundly index <course>`; for waiting ones it names that command too. Exit code 1 if a course failed.

`groundly jobs` asks for backups too and shows the newest 20 of all by id. `groundly import <folder of a backup>` shows Core's message.

**Steps:**

- [ ] **Step 1: Write the failing tests** in `tests/cli/test_backup.py`: `test_backup_names_every_outcome`. `test_backup_asks_before_it_overwrites`: no, yes and `-y`; the second request holds only the digests that were agreed to. `test_a_course_backed_up_before_the_question_is_not_called_unchanged`. `test_replace_asks_for_each_course`. `test_yes_never_replaces_without_replace`. `test_restore_takes_only_the_named_courses`. `test_restore_names_missing_and_waiting_files`. `test_text_from_a_backup_is_printed_inert`: control characters in a title, a file name and a cause. `test_jobs_shows_backups`. `test_backup_needs_a_folder`.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4:** Run `tests/cli/test_backup.py`, `tests/cli/test_cli.py` and the checks. Commit: `feat(cli): groundly backup and groundly restore`.

### Task 10: Killed, and slow

**Files:**

- Create: `tests/integration/test_backup_kills.py`, `tests/integration/backup_writer.py`
- Modify: `tests/integration/test_backup_http.py`, `tooling/ci_jobs.py` only if `test_ci_table.py` asks for it

**What the tests do:**

- `backup_writer.py` is one warmed process that has imported everything, runs a single thread and opens no database, because neither threads nor SQLite connections survive a fork. For each round it forks two children. The first changes the course (adds a file, removes one, adds a test, and every fifth round changes the index), writes the new state to a file and exits. The second runs the real `RunBackupJobHandler` with the real adapters and a stub for RAG's calls, and is killed with `SIGKILL` at a random moment within the time a whole run took, measured first. The seed is printed.
- `test_a_backup_killed_at_any_moment_restores`, `slow`, 200 kills each: once in `tmp_path` (APFS on macOS), once on an exFAT image made with `hdiutil` in `tmp_path`, attached with `-nobrowse` at a mount point of its own and detached in a `finally`. The second is skipped outside macOS. After each kill, `FolderBundles` and the history's and map's readers take the course from the folder: it is exactly the earlier or the new state. At the end one whole run: `files/` holds only what its list or the one before names, and no temporary file, and `._` files that macOS made don't matter.
- Across the 200 kills, at least 10 fall before the list is replaced and at least 10 after it, before the cleanup ends. Otherwise the test fails, because it didn't test what it says. Make files numerous enough for that.
- `test_a_restore_killed_in_a_real_core`, `slow`: a real Core is killed 5 times during a replacing restore, then started; the course is the old one or the restored one, whole. Follow `tests/integration/test_core_process.py`.
- `test_a_slow_folder_holds_nothing_up` (item 27), in `test_backup_http.py`: writing a chunk is patched to take 0.5 s. During the copying, another course is indexed to the end, an agent run starts in the course itself, and Check and Submit there answer within 1 s each.

**Steps:**

- [ ] **Step 1:** Write the tests. They should pass against Tasks 5 to 7. Show that they can fail: with the order of list and deletion swapped, and with the list written in place, the kill test fails. Undo both changes, and say so in the report.
- [ ] **Step 2:** Run `uv run --locked pytest tests/integration/test_backup_kills.py -q -m slow --durations=5`. Report the seconds of each. If one takes over 5 minutes on this Mac, make each round cheaper, never the number of kills smaller.
- [ ] **Step 3:** Fix what they find, each with a fast test in the file of the task it belongs to.
- [ ] **Step 4:** Run the slow tests of the packages this card changed once: `uv run --locked pytest tests/integration tests/cli -q -m "slow and not models"`. Then the checks. Commit: `test(sharing): kill a backup 200 times on APFS and exFAT`.

### Task 11: Parity and the map

**Files:**

- Modify: `docs/v2/parity.md`, `docs/v2/architecture-map.md`

**What must hold:**

- Five rows become `redesigned` and name their tests: `groundly backup`, `groundly restore`, `POST /api/backup/run` (as `POST /api/backup`), `POST /api/restore`, `POST /api/restore/inspect` (as `POST /api/restore/info`).
- The three v1 tests on restore under "High-risk behavior tests" have counterparts. That table has no column for them and stays as it is; the PR's description names them:
  - `test_zip_slip_and_allowlist_refused` → `test_a_hostile_backup_changes_nothing`. What only a zip can express is covered by `tests/security/test_bundle_import.py`.
  - `test_a_symlink_swapped_in_after_inspect_is_not_followed` → `test_a_file_swapped_for_a_link_after_the_list_was_shown_is_not_followed`.
  - `test_backup_and_restore_routes_are_404_on_tailscale` → `test_the_backup_routes_refuse_foreign_requests`. v2 has no Tailscale socket yet, so a foreign Host is the only way in; the `404` itself comes with `remote-pairing`, as the spec says.
- The architecture map shows the lane, the note in a course's folder, the folder's form, the history port and RAG's export that gives way, wherever it describes lanes, files and ports today. What it calls planned for this card is no longer planned.

**Steps:**

- [ ] **Step 1:** Edit both. `git diff --stat $(git merge-base HEAD origin/main) -- docs/superpowers/specs AGENTS.md CLAUDE.md .github` shows nothing.
- [ ] **Step 2:** Run the checks; `tests/architecture` has the parity tests. Commit: `docs(v2): backup and restore in the parity matrix and the map`.

### Task 12: Check it for real

**Files:** none, unless a check finds a fault. A fault gets a failing test in the file of the task it belongs to, then the fix, as a commit of its own. The report holds counts, states, messages and times, no course text and no paths.

Work in a folder from `mktemp -d`, called `$W`. Every `groundly` command gets `GROUNDLY_HOME=$W/a` (or `$W/b`) and a free `GROUNDLY_PORT` of that home on the command itself. After each `start` and before each `stop`, `groundly status` must show that port. If it doesn't, run no further `groundly` command and ask. Use `GROUNDLY_RAG_EMBEDDER=hash` and `GROUNDLY_RAG_EXTRACTOR=<repository>/tests/rag/stub_worker.py`; the stub reads files whose name starts with `echo`. Make the course files yourself. No real agent runs.

- [ ] **Step 1: Back up.** In home a: a linked and a copied course, with a map, questions and a submitted test with one written answer, made over HTTP and `/mcp`. Run `groundly backup --to $W/backup`, then again. *Look for:* both backed up, then both unchanged; the folder holds only the format's names; `grep -r` finds neither `$W` nor the home's path in it.
- [ ] **Step 2: Change and leave out.** Submit another test, move a linked file away and back up. *Look for:* one course backed up, the other unchanged. The moved file isn't called missing, because its earlier copy counts. Remove a course and back up: it is named as still in the backup.
- [ ] **Step 3: Restore.** Start home b and run `groundly restore $W/backup`. *Look for:* the list with dates, sizes and tests; both courses restored. Over HTTP, map, questions, results, comments and progress equal those of home a; search gives the same passages; the page shows the course and a citation opens its page. `groundly status` shows no loaded model before the first search.
- [ ] **Step 4: Ask.** Back up from home a after home b did. *Look for:* the question with time and counts; a no keeps the copy; a yes overwrites it. Then `groundly restore $W/backup` in home b skips both, and with `--replace` asks for each.
- [ ] **Step 5: Refuse.** `groundly import $W/backup`; `groundly restore` on a zip of the folder; `groundly backup --to` the home, a linked folder and a folder with a file in it; delete one file under `files/` and restore. *Look for:* each message as the spec or this plan words it, exit code 1, nothing written.
- [ ] **Step 6: Cut.** Kill Core of home a with `kill -9`, by the process id that its own `start` gave, during a backup of a course with files of about 500 MB in all, then start it and back up again. *Look for:* the job interrupted, the earlier list whole, the next backup whole and no temporary file left.
- [ ] **Step 7:** Stop both servers, each after its `groundly status`, and delete `$W`. Run the checks once more. `git status --short` is empty. `git diff --stat $(git merge-base HEAD origin/main) -- docs/superpowers/specs AGENTS.md CLAUDE.md .github` is empty. `uv run --locked pytest tests/architecture/test_openapi_drift.py -q` passes.
