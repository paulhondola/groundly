# Use Case: Sharing Knowledge Bases (UC-30, UC-31)

Detail for [`groundly-spec.md`](../groundly-spec.md) §3. The professor's "basis" feature: an indexed knowledge base is a file any Groundly user can import and use directly. Interchange contract: [`../architecture/data-model.md`](../architecture/data-model.md).

## UC-30 — Export / import

**Export**

1. `groundly export <SUBJECT>` → zips the subject dir **minus `progress.db`** → `SUBJECT.groundly`.
2. Bundle contains: manifest (pins), materials (original files — the importer's citations must open the right page; `--no-materials` to shrink), `store.db` (chunks, vectors, sparse, FTS, the topic tree). Bundles from before decision 37 also carry `graph/`; import ignores it.
3. Output states plainly: *"this bundle contains everything indexed in this subject, including its topic map."* (No source filtering — decided; personal state is protected by the file split, not a flag.)
4. The page exports too (decision 53): `GET /api/subjects/{subject}/export/info` gives the file name and sizes, and `GET /api/subjects/{subject}/export?materials=` downloads the same bundle, built by the same code; both refuse a corrupt manifest with `409`, and the download refuses another site's request with `403`. A paired Tailscale device may export with its session. The topic map's **Share** dialog states the same sentence before the download (decision 59).

**Import**

1. `groundly import SUBJECT.groundly` → manifest validated first (format version, schema version, counts).
2. **Embedding pin match** (model + hf_revision + dim + normalization — the global bge-m3 pin makes this the default) → vectors used as-is. Mismatch → offer re-embed from chunk text (local, free, minutes).
3. Zip-slip-safe extraction → `~/.groundly/<SUBJECT>/` → **fresh empty `progress.db`** (your study state never comes from someone else).
4. Name collision → import under a new name, or replace with confirmation. **No merge in v1** — the honest merge is "import the materials and re-index the union."
5. Imported chunks are **untrusted layer-3 content**.
6. A bundle exported before decision 38 (its `store.db` still has the deck tables) is refused with a message to re-index from its materials.
7. The topic tree travels inside `store.db` and needs no manifest field. A bundle with no tree tables (exported by an older Groundly), with dangling tree references, or with a tree deeper than two levels is refused; the importer sees every node as "Not started" (decision 41).

**Why this is worth sharing:** the index is the expensive artifact — extraction, OCR and embedding take minutes to hours per subject — and it is exactly the exportable one. One student indexes; the course imports.

**Acceptance criteria**

- Export on machine A → import on machine B: `search` works immediately (no re-embedding on matched pins) and a `search` citation opens the correct page of the bundled PDF.
- An import with a mismatched embedding pin triggers the re-embed path and then passes the same checks.
- A crafted bundle with path-escaping entries is rejected; importer's `progress.db` is untouched by any import.
- A bundle's topic tree is shown by `groundly serve` after import, and a title containing markup renders as text.
- Importing a bundle never overwrites an existing subject without explicit confirmation.
- A bundle downloaded from the page imports exactly like one from `groundly export`, and neither ever contains `progress.db`, `remote.db` or `activity.db`.

## UC-31 — Back up and restore

Decision 60. A share bundle moves one course to someone else and never carries test history; a backup moves **all** of the student's courses, with their test history, to the student's next computer. The two never blur: backup has its own verbs, its own header button and its own file layout ([`../architecture/data-model.md`](../architecture/data-model.md#backup-folder-decision-60)), and nothing in **Share** changes.

**Back up**

1. `groundly backup [--to DIR]` (default `backup.dir`), the page's **Back up now**, or the hourly timer while `start` or `serve` runs (`backup.auto`) → every course's `manifest.json`, `store.db`, `progress.db` and materials, plus `config.toml`, mirrored into the folder; `backup.json` written last. No folder known → an error naming both ways to set one.
2. Only a changed course is rewritten, removed courses and materials are pruned, and each file lands whole (temporary name, then rename). One backup or restore runs at a time on the machine.
3. The folder must be empty (hidden entries aside) or already hold a `backup.json`, and must not be inside or contain `~/.groundly`. A folder another Groundly install wrote is replaced only after a confirmation naming its machine, course count and date (`-y` on the CLI); the hourly timer never replaces it and records the run as blocked.
4. The page states what a backup holds: all courses, the test history and settings; paired devices and models are left out. When no folder is set and Google Drive for desktop's folder exists, it suggests `<My Drive>/Groundly`.

**Restore**

1. `groundly restore PATH... [--replace] [-y]`, or the page's **Restore…** (also **Restore from backup** on an empty courses page): `PATH` is the backup folder, or every zip part a drive's website gave for it.
2. **Read** lists each course as *new* or *already here*, with its size and test count, and names every course that cannot be restored and why. The CLI prints one line per course; the page ticks new courses and leaves existing ones unticked, and shows a new course built with a different embedding model unticked and disabled, with "built with a different embedding model — run `groundly restore` in a terminal to re-embed it".
3. Each chosen course is checked against `backup.json`'s hashes, then like an import, plus its `progress.db` and its materials, and is placed whole or not at all. One failing course never stops the others; the summary names each restored, skipped and failed course with its cause.
4. An existing course is replaced only when the student chose it, after a confirmation that it deletes that course's questions and test history on this computer.
5. `[ingestion]` and `[retrieval]` are merged only when the student asks (the page's tick; the CLI asks whenever the backup holds a `config.toml`, `-y` answers yes); `[web]` and `[backup]` never change.
6. A course built on another embedding pin: the CLI offers to re-embed it; the page skips it with "built with a different embedding model — run `groundly restore` in a terminal to re-embed it".
7. A restore that brings back every course of the backup adopts the backup's install id, so this computer then backs up to the same folder without asking. After any other restore — some courses failed, were left unticked, or were kept because they were already here — the next backup to that folder asks first, since it would prune the courses that did not come back or overwrite the backup's copy of the ones kept.

**Acceptance criteria**

- A backup restored into a fresh home gives the same courses, materials and test history, and `search` works without re-embedding. *Tests:* `tests/core/test_restore.py::test_round_trip_restores_courses_and_history`, `::test_restore_from_split_zips`, `tests/cli/test_cli_backup.py::test_backup_to_dir_then_restore_round_trip`, `tests/web/test_backup_routes.py::test_restore_inspect_and_restore_flow`.
- A backup never contains `remote.db`, `activity.db`, `models/`, `start.json` or WAL files, and a zip entry outside the backup allowlist is refused on restore. *Tests:* `tests/core/test_backup.py::test_backup_writes_allowlist_only`, `tests/core/test_restore.py::test_zip_slip_and_allowlist_refused`.
- Zips with an escaping, symlinked, unlisted or duplicate entry, or a folder holding a symlink, are refused before anything is extracted or read. *Tests:* `tests/core/test_restore.py::test_zip_slip_and_allowlist_refused`, `::test_duplicate_across_parts_refused`, `::test_folder_with_a_symlink_refused`, `::test_not_a_backup_refused`.
- A hostile `progress.db` refuses its course and the rest restores. *Test:* `tests/core/test_restore.py::test_hostile_progress_refused`.
- An existing course is never replaced without explicit confirmation. *Tests:* `tests/core/test_restore.py::test_existing_course_kept_unless_replaced`, `tests/cli/test_cli_backup.py::test_restore_skips_existing_without_replace`, `::test_restore_replace_declined_leaves_course_untouched`, `::test_restore_replace_yes_replaces`, `web/src/lib/components/__tests__/backup.test.ts` › "restore dialog ticks new courses, leaves existing unticked, and confirms replacement".
- A failed restore leaves no partial course, and a replaced course that cannot be put in place is put back. *Tests:* `tests/core/test_restore.py::test_restore_copy_failure_leaves_no_partial_course`, `::test_a_failed_put_back_keeps_the_original_course`.
- Backup refuses a non-empty folder without `backup.json` (hidden entries do not count), and a folder inside or containing `~/.groundly`. *Tests:* `tests/core/test_backup.py::test_backup_refuses_non_empty_folder_without_index`, `::test_hidden_files_leave_a_folder_empty`, `::test_backup_refuses_inside_or_containing_home`.
- A home that has not restored from a backup never replaces it without confirmation, the hourly timer never does, and a restore adopts its id. *Tests:* `tests/core/test_backup.py::test_foreign_backup_needs_replace`, `::test_run_records_its_outcome`, `tests/cli/test_cli_backup.py::test_backup_foreign_prompt_and_yes`, `tests/web/test_backup_routes.py::test_run_backup_foreign_returns_409_with_machine`, `::test_timer_runs_only_when_last_backup_is_older_than_an_hour`, `tests/core/test_restore.py::test_restore_adopts_install_id_only_when_it_brought_back_every_course`, `backup.test.ts` › "Back up now on 409 foreign_backup asks, then resends replace_foreign: true".
- A course whose files do not match `backup.json`, or whose indexed materials are missing or changed, is refused with that reason and the rest restores. *Tests:* `tests/core/test_restore.py::test_hash_mismatch_refuses_only_that_course`, `::test_missing_material_refuses_course`, `::test_changed_material_refuses_course`, `::test_index_omitting_an_indexed_material_fails_course`.
- A course named like one of Groundly's own home entries is refused, on a fresh home too. *Tests:* `tests/core/test_restore.py::test_a_course_named_like_groundlys_own_folder_is_refused`, `::test_groundlys_own_names_are_refused_on_a_fresh_home`.
- One course that cannot be backed up is named and the others are still backed up and restorable. *Test:* `tests/core/test_backup.py::test_one_broken_course_leaves_the_others_backed_up`.
- A restore never changes `[web]` or `[backup]`, and merges the rest only when asked. *Tests:* `tests/core/test_restore.py::test_config_restores_only_ingestion_and_retrieval`, `::test_config_merged_only_when_asked_even_on_a_fresh_home`.
- The page never re-embeds; the CLI re-embeds when the student accepts. *Tests:* `tests/web/test_backup_routes.py::test_restore_on_page_skips_pin_mismatch_with_message`, `tests/cli/test_cli_backup.py::test_restore_pin_mismatch_accepted_reembeds`, `::test_restore_pin_mismatch_declined_is_skipped`.
- One backup or restore at a time; an hourly failure is recorded and the timer keeps running. *Tests:* `tests/core/test_backup.py::test_second_runner_gets_busy`, `tests/core/test_restore.py::test_restore_takes_the_lock`, `tests/web/test_backup_routes.py::test_timer_records_failure_and_keeps_running`.
- Every backup and restore route is `404` on the Tailscale socket, and every write route needs the page's own `Origin`. *Tests:* `tests/web/test_remote.py::test_backup_and_restore_routes_are_404_on_tailscale`, `tests/web/test_backup_routes.py::test_write_routes_need_page_origin`.
- A machine name, course name or cause from a backup renders as text on the page and inert in the terminal. *Tests:* `backup.test.ts` › "machine name and causes render as text, never HTML", `tests/cli/test_cli_backup.py::test_restore_output_escapes_hostile_course_text`.
