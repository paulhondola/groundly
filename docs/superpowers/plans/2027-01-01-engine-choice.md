# `engine-choice` — Students choose the engine that reads their PDFs: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read **Global Constraints** before any task.

**Goal:** A student installs MinerU's model by name, builds an index with it, switches to it and back, and loses no citation, also through an export, an import or a backup.

**Architecture:** RAG keeps the only list of engines. Installing by name adds one value to an existing request. A citation whose text an index doesn't hold gets a mark, the revision at which it wasn't found. A new table in `subject.db` stores that mark, every bundle carries it and no backup does, and the one function that decides a citation's state reads it. MinerU is then offered as experimental by one switch in RAG and the help of `--index`, after both gates and Paul's look. Granite stays for benchmarks only.

**Tech Stack:** Python ≥3.11, FastAPI, Mediary, SQLAlchemy Core on SQLite, Pydantic, Typer. No new dependency.

**Spec:** [Extraction design](../specs/2026-12-27-v2-extraction-design.md): Models, Choosing an engine, Must items 21 to 32 and 34, and Paul's item 42. Paul decided on 2 January 2027 that MinerU is offered although it missed limits of both gates, and that Granite isn't.

**Card:** engine-choice, #112

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

**Shared code:**
- With `feat/backup-hourly-page` (#123), by its plan at `c62daab4`: `apps/server/src/groundly_server/modules/grounding/application/citations.py`: `CitationLookup._look_up` and `check_import` return there how many citations they marked. Here Task 4 takes the building of a request out of `_look_up`. It doesn't change what the two return.
- With #123 too: `apps/server/src/groundly_server/modules/sharing/` (`application.py`, `domain.py`, `ports.py`), `apps/server/src/groundly_server/modules/system/` (`application.py`, `ports.py`), `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `packages/contracts/src/groundly_contracts/api.py`, `packages/client/src/groundly_client/__init__.py` and `apps/cli/src/groundly_cli/app.py`.
- With #123 too, generated: `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts` and the built page in `apps/server/src/groundly_server/static/`. Whichever lands second generates them again and never merges them by hand.
- With #123 too: `.claude/rules/architecture.md`, `docs/v2/parity.md` and `docs/v2/architecture-map.md`.
- With #123 too, tests: `tests/server/test_citation_lookup.py`, `test_restore.py` and `test_import.py`, `tests/integration/test_backup_http.py`, `tests/client/test_client.py`, `tests/contracts/test_dtos.py` and `tests/browser/test_sharing.py`.
- With `feat/remote-pairing`: both rule files, `docs/v2/architecture-map.md` and `docs/v2/parity.md`. With `fix/markdown-passages`: `.claude/rules/architecture.md`. With PR 286 (`ci/backup-kills-job`): `tooling/ci_jobs.py`, only if `test_ci_table.py` asks for a new entry.
- No other open branch touches the code this plan changes, and none raises the version of `subject.db`.

**Lands after:** `backup-restore` (#122)

**Approved runs:** none. No task starts a real agent or a paid service. Local model runs: the readings of Task 1 are done and serve to the end. Both gates run once more on `mineru` and on `default`, on the final code, and the accuracy benchmark runs once on `docling` and `mineru` (about 25 minutes). Readings, gates and accuracy can run again when Task 10, Step 1 or the section after Task 13 orders it. One more reading of both courses takes about 2 hours 45 minutes with MinerU and 7 minutes with `default`. Granite isn't read again, and its gates don't run again.

**Removed guards and accepted limits:**

- **An engine that missed limits of the gates is offered.** Today: no engine is offered, and the rule is that both gates pass first. After this change: MinerU is offered, as experimental, if it reaches at least 46 of 47 `passc` topics and 76 of 80 real questions and every other limit. The limits stay. Spec: the extraction spec orders it, in Choosing an engine.
- **Citations in a bundle.** A citation that is current in the exported course can arrive as "changed", and a question that rests only on such citations is then not drawn. Today: the import refuses the whole bundle, also that of a restored course with a citation the restore didn't find. After this change: it imports, and the export says how many citations it marked. Spec: orders it, in Saved citations of the extraction spec. It doesn't name restored courses.
- **A confirmation left out of a bundle.** A confirmation at the very revision where the text wasn't found isn't written, because it would make the marked citation current again. The citation then shows the page of its snapshot. Today: every confirmation is written but the empty one of a restore. After this change: all but those and the ones at the mark's revision. Spec: follows from the extraction spec's rule that a citation is "changed" while "no confirmation at it exists". It doesn't name the missing line.
- **A backup leaves marks out.** Today: there are no marks, and the empty confirmation of a restore isn't in a backup either. After this change: a backup holds neither, and the next restore asks RAG again. A marked citation comes back unmarked if its file is no longer in the index by then, or is at another revision than the marked one. If the file later returns to the marked revision, the citation reads current in the restored course. Spec: the backup and sharing spec orders it, under "A current citation whose text isn't on the page it names". It names the file that left the index, but not the one at another revision.
- **An older Groundly refuses a bundle that holds a mark,** because it refuses unknown fields. Today: it refuses such a bundle because of the citation itself. After this change: it refuses it because of the field. A bundle without marks is still readable, and so is every backup. Spec: follows from the backup and sharing spec, which refuses a line with an unknown field, and from the extraction spec, which keeps the format number.
- **An export takes longer.** Today: an export asks RAG once. After this change: it also asks once for each file in the bundle that has current citations without a handle, 500 citations at a time, while the course is held. Spec: the extraction spec orders the lookup, in Saved citations.
- **Files an engine failed on.** Today: a bundle leaves failed files out, their citations read "removed" after an import, and nothing says so for citations. After this change: the same, and the export and the page say how many. An engine fails on more files (in the baseline 13 of 200 for Granite, 3 for MinerU). Spec: the extraction spec orders it, in Saved citations.
- **The size of a model that isn't listed.** Today: an installed one is listed. After this change: it isn't, while the total still counts it and uninstall still deletes it. Spec: the extraction spec orders that it is never listed and that uninstall removes it with the rest. No spec says what the total counts.
- **A bundle from an engine that isn't offered.** Today: a bundle whose index has such a preset is refused. After this change: the same for `granite`, and for `mineru` if it gets Paul's no. Spec: the spec on several indexes orders it, in its item 32.
- **The test that no code outside RAG names an engine.** Item 31 orders help that names MinerU, but not a narrower test. Today: `test_a_third_engine_is_built_and_searched_through_core` refuses "granite" or "mineru" in any Python file of `apps` and `packages`. After this change: one file, which holds only the help of `--index`, is exempt. Spec: no spec names this test. The extraction spec orders the help, in item 31.
- **Cancelling, failed files and removing one model.** Today: no student can use an engine. After this change: a cancel waits for the current file, a run reads a failed file again, and uninstall removes every model. Spec: the extraction spec accepts it, in items 35 to 37 (Later).

**Paul's part:** item 42, *Judgment*, before MinerU is offered: look at ten pages of `apd` beside what MinerU read (Task 10).

## Global Constraints

- Work from the repository root on `feat/engine-choice`. `cd` is aliased on this computer: use absolute paths or `builtin cd`.
- Shorthands: `S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.
- "Item N" is the spec's numbered acceptance item. Edit no spec. Of the protected files, only `.claude/rules/architecture.md` and `.claude/rules/grounding-and-privacy.md` change, both in Task 12.
- Take `origin/main` into this branch before Task 3: it already holds the new wording of both rule files for MinerU. Line numbers below are those of commit `6863e1b6`. If one doesn't fit, search for the name.
- Don't change `R/extraction/extract_worker.py`, `R/extraction/formats.py`, `R/extraction/failures.py`, `R/extraction/granite.py`, `R/extraction/mineru.py`, `R/document.py` or `R/document_io.py`. A change there makes the prepared homes useless and costs another 3 hours.
- No limit of a gate changes, whatever a run says.
- Course text, file names, paths, queries and topic titles never go into a commit, a log, a note or a document. Never commit `bench/results/` or `bench/reference/`.
- Never open `~/.groundly`, and never stop a server you didn't start. Put `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on every `groundly` command itself. After `start` and before `stop`, `groundly status` must show your port. If it doesn't, stop and ask.
- Run one benchmark at a time, on AC power, with nothing else using the GPU.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Each code task ends green on the tests it names and on:
  ```sh
  uv run --locked --all-packages ruff check src apps packages services tests bench
  uv run --locked ruff format --check .
  uv run --locked --all-packages pyrefly check
  uv run --locked --all-packages lint-imports --no-cache
  uv run --locked pytest tests/architecture -m "not slow" -q
  ```
  Never run the full suite. Set up with `uv sync --locked --all-packages`; add `--extra research` where MinerU runs. If `test_ci_table.py` fails, extend `tooling/ci_jobs.py`. Its rows name whole folders, so a new file in `tests/integration`, `tests/bench` or `bench/retrieval` needs no entry. Run `tests/integration` and `tests/browser` one folder at a time, with `-n 4 --dist worksteal` when a step names several files. They need docling in `~/.cache/groundly-tests`: run one of their tests without `-n` first.
- Write the named tests first and watch them fail. Where a step says that a test passes at once, it says how to prove it instead.
- In `apps/ui`, use `pnpm` (`pnpm install --frozen-lockfile` once). After a change there, run `pnpm exec vp lint`, `pnpm exec vp fmt --check` and `pnpm run check`.
- Commits are separable: citations (Tasks 2 to 5 and 8), installing by name (Task 6), and offering (Task 11) never share one, because `docs/v2/engine-costs.md` counts them apart. No Co-Authored-By line. Never amend, and never use a bare `git stash`.

## Files

| File | Change |
| --- | --- |
| `S/infra/subject_db.py` | Version 8, table `evidence_marks` |
| `S/modules/grounding/domain/evidence.py` | The state rule reads the mark |
| `S/modules/grounding/adapters/{evidence,questions,citations,transfer}.py` | Read, clear, write and load marks |
| `S/modules/grounding/application/{citations,transfer}.py` | Find what to mark; the bundle's field |
| `S/modules/sharing/` | The export writes marks; both counts |
| `apps/ui/src/lib/course/ShareDialog.svelte`, `S/static/` | Share says both counts |
| `C/rag.py`, `C/api.py`, `R/app.py`, `R/models/store.py` | One model by name, the state `optional` |
| `S/modules/system/`, `S/infra/{rag,workers}.py`, `S/hosts/api.py` | The same through Core |
| `packages/client`, `apps/cli` | Both, for the student |
| `apps/cli/src/groundly_cli/index_help.py` (new) | The help of `--index` |
| `bench/retrieval/engines_citations.py` (new) | Item 30 |
| `R/presets.py` | The switch for MinerU |

---

### Task 1: Read both courses with each engine and run the gates once

The engines may fail a gate. This finds out before anything is built. The same readings serve Tasks 9, 10 and 13. The readings of earlier cards can't be used: `backup-restore` changes `extraction/formats.py`, and MinerU's adapter changed after its reading.

**Files:** none in the repository. Results stay under the main checkout's `bench/results/`, which git ignores.

- [x] **Step 1:** Check that `origin/main` holds `backup-restore` and that this branch contains it. If not, stop and tell the coordinator.
- [x] **Step 2:** `uv sync --locked --all-packages --extra research`. The benchmarks fetch Granite's and MinerU's models into their own cache when they are missing (about 3 GB).
- [x] **Step 3:** With `H=/Users/paulhondola/Developer/groundly/bench/results/homes`, run `bench.retrieval.run --label engine-choice --preset <preset> --home $H/<preset>-engine-choice` for `default`, then `granite`, then `mineru`, one after the other. Expect about 7 minutes, 50 minutes and 2 hours 40 minutes. Start each detached with `nohup caffeinate -i`, its output in `bench/results/`, because a foreground command ends after 10 minutes. Each makes its saved home. Don't touch the older homes.
- [x] **Step 4:** Run `bench.topic_gate` and `bench.question_gate`, each with `--preset granite --home $H/granite-engine-choice`, then the same for `mineru`. Note exit code, counts, the longest wait and the commit.
- [x] **Step 5:** Decide:
  - Both engines pass both gates: go on.
  - One fails: go on. Keep its numbers for Task 12. Task 10 runs both gates on it again, on the final code.
  - Neither passes: **stop** and tell Paul through the coordinator, with the numbers. Build nothing.

**Done when:** three saved homes exist, and each engine has two gate results. No other task starts before that: an edit to RAG's code during a reading would change what is measured.

---

### Task 2: `subject.db` version 8 stores marks, and a citation's state reads them

**Files:** modify `S/infra/subject_db.py`, `S/modules/grounding/domain/evidence.py`, `S/modules/grounding/adapters/evidence.py`, `adapters/questions.py`, `adapters/citations.py`, `S/modules/grounding/application/citations.py`. Test in `tests/server/test_subject_db.py`, `test_citation_store.py`, `test_citation_lookup.py`, `test_topic_gate.py`, `test_import.py`.

**What a mark is:** the revision (sha256) at which a citation's text wasn't found in an index. Only an import stores one (Task 3). This task stores, reads and clears it.

**Table** `evidence_marks_table`, named `evidence_marks`:

| Column | Type |
| --- | --- |
| `evidence_id` | integer, primary key, foreign key to `evidence.id`, `ondelete="CASCADE"` |
| `sha256` | text, not null |

A table of its own, because evidence rows are written once and never updated. `SCHEMA_VERSION` becomes 8, and `metadata.create_all` adds the table to an older file. In `engine()`, `_file_handles` must run only for `0 < version < 7`. Today it runs for every `version > 0`, and on a version 7 file it would insert handles that exist.

**State rule,** in `evidence_state(sha256, confirmed, present, marked)`, where `marked` is the mark's revision or None. First match wins:

1. `present is None`: `removed`
2. `present == confirmed`: `current`
3. `present == marked`: `changed`
4. `present == sha256`: `current`
5. otherwise: `changed`

`standing(...)` takes `marked` as its last argument and passes it on. Make both arguments required, so that no caller forgets them. The callers are `evidence_by_owner`, `read_questions`, and `wanted` and `_store` in `adapters/citations.py`. Each joins `evidence_marks` with an outer join. Look for further callers with `grep -rnE "evidence_state\(|standing\(|Wanted\(" apps tests`. In `tests`, `test_topic_gate.py::test_evidence_state` calls `evidence_state` with three arguments and gets `None` as the fourth, its expected values unchanged. `_wanted` in `test_citation_lookup.py` and `_Citations.wanted` in `test_import.py` build a `Wanted` and get its new fields. In `_wanted`, the SQL expression `current` must say the same as the rule: confirmed at the file's revision, or taken at it and not marked at it.

**Lookup.** A marked citation counts as wanted, so a completed run and the lookup before a switch look it up. A completed run or the lookup before a switch removes a mark. An import check never removes a mark that decides the citation's state.

- `Wanted` gets a field `own_page: bool`: true if the citation is current, or if it was taken from the file's present revision. `Wanted.current` keeps its meaning, the state.
- `Wanted` also gets `marked: bool`: true if rule 3 decided its state. A mark at another revision has no effect, so it doesn't count here.
- The request to RAG sends `current=w.own_page`. RAG then looks only on the citation's own page. A passage's own revision can't be confirmed (the bundle format refuses that), so a text found on another page of it must not count.
- `check_import` leaves every citation with `marked` out of its request and out of `store`. Otherwise it could find the same text on another page and make the citation current there. A batch that holds only such citations sends no request and stores nothing, and the next batch still starts after its last id. For the others nothing changes: it refuses if `citation.current` and nothing was found.
- `_store`, when the answer is found: delete the citation's mark, whatever its revision. Write a confirmation only if the citation isn't current and `row.sha256 != file.sha256`. Then store the handle as today.
- `_store`, when nothing is found: no mark is written. A run or a switch never marks.

- [x] **Step 1: Write the failing tests.**
  - `test_subject_db.py`: add `SCHEMA_7` and rows for it (the present schema) to `SCHEMAS`, so every test over `EARLIER` covers 7. Its handle is under an index other than the one `_file_handles` would choose, and `representation` is a foreign key, so `indexes` needs two rows: `default`, not active, with the handle, and `fixed`, active, with the outcomes. Adapt `_index_of`, and let `JOINED` take the active index (`SELECT name FROM indexes WHERE active`). For version 7, `test_each_earlier_version_upgrades_and_reads_back_equal` expects both rows of `indexes`, and `SHOWN` gives the handle under `default`. The test must also assert that `evidence_marks` is empty and that version 7's handles are the same rows as before. `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable` needs a third `halfway`: for version 7 it is `CREATE TABLE evidence_marks`, because that upgrade inserts nothing. SQLAlchemy starts a `CREATE TABLE` with a line break, so compare `statement.lstrip()`.
  - `test_citation_store.py::test_the_state_of_a_citation`, parametrized over the five rules, plus: a mark at an older revision than the file's has no effect.
  - `test_citation_store.py::test_a_marked_citation_is_wanted_and_reads_changed`: `evidence_by_owner` and `read_questions` both show `changed`, no handle, and the snapshot's page; `wanted` returns it with `current=False, own_page=True, marked=True`. With the mark at another revision, `marked` is false.
  - `test_citation_store.py::test_finding_a_marked_text_clears_the_mark`: taken at the file's revision: the mark is gone, a handle is there, no confirmation. Taken at an earlier one: a confirmation too.
  - `test_citation_lookup.py::test_a_marked_citation_is_looked_for_on_its_own_page`: the fake RAG records a request with `current=True`.
  - `test_citation_lookup.py::test_an_import_asks_nothing_about_a_marked_citation`: beside an unmarked one, the request and `store` hold only the unmarked one. Alone, neither is called. More than 500 marked ones followed by a current one that isn't found: the import is still refused.
  - `test_citation_store.py::test_an_import_check_leaves_a_marked_citation_changed`: the real store and the real `CitationLookup`, with a fake RAG that would find the text on another page. The citation was taken at an older revision and is marked at the file's. After `check_import` it reads `changed`, its mark is there, there is no confirmation, and RAG got no request. After `revalidate` it is current on the other page.
  - `test_citation_lookup.py::test_a_run_that_does_not_find_a_text_marks_nothing`.
- [x] **Step 2:** Run them and see them fail.
- [x] **Step 3:** Implement.
- [x] **Step 4:** Run the five files, `tests/server/test_bank_transfer.py`, `tests/integration/test_citations_by_text.py` and the checks.
- [x] **Step 5: Commit** `feat(grounding): store where a citation's text was not found`.

---

### Task 3: A bundle's citation can carry a mark, and a backup's doesn't

**Files:** modify `S/modules/grounding/adapters/transfer.py`, `S/modules/grounding/application/transfer.py`, `S/modules/grounding/ports.py` (the snapshot), `S/modules/sharing/ports.py` (`MapData.dump`), `S/modules/sharing/application.py` (`ExportBundleHandler._gather`). Test in `tests/server/test_bank_transfer.py`, `test_export.py`, `test_restore.py`.

**Given by Task 2:** the table `evidence_marks(evidence_id, sha256)`. A citation reads "changed" while its file is at the mark's revision and no confirmation at that revision exists.

**Two ways to store "not found", and both stay:** the empty confirmation of a restore (`NOT_FOUND`) holds at every revision until a lookup finds the text, and a mark holds at one revision only. Change nothing about the first: not the restore, not the upgrade, not its tests, among them `tests/security/test_backup_restore.py` and `test_restore.py::test_a_gate_that_accepts_a_marked_passage_removes_its_mark`.

**Format.** An evidence line gets one optional field `"not_found_at": "<sha256>"`. It is written only when there is a mark, so that a bundle without marks keeps its exact bytes and an older Groundly can read it. The format number stays. `_Evidence` gets `not_found_at: Sha256 | None = None`.

**Dump.** `BankTransfer.dump(subject, folder, parts, marks=None)` and `MapData.dump` take `marks: Mapping[str, str] | None`, from an evidence row's `handle` (its key) to the revision at which its text wasn't found.

- **`None` is a backup.** No mark is written, also none stored in `evidence_marks`, and every line is as today. Both calls in `sharing/backup.py` stay as they are. The next restore asks RAG about the citation again, as the backup spec says.
- **A mapping is an export,** also an empty one. `ExportBundleHandler._gather` always passes one: `{}` in this task, and from Task 4 what it looked up. Then the mark of a row is the first of these that exists:
  1. `marks[handle]`;
  2. for a row with an empty confirmation: its file's present revision, if the file is in the bundle. That means the last scan found it and the course's active index holds it at that revision, which is how an export picks its files. The snapshot gets a method `lost() -> Mapping[str, str]` with these keys and revisions, and `_dump` reads it. If the file isn't in the bundle, no mark is written, and the citation reads "removed" after the import;
  3. the stored mark, whatever its revision.

A key in `marks` that no row has is ignored. If the row's confirmation is at the mark's revision, write `"confirmation": null`: a confirmation there would make the citation current again. A confirmation at another revision stays. An empty confirmation itself is never written, as today. Nothing is stored in the dumped course.

Without step 2, an export of a restored course writes such a citation without a mark and as current, and the import refuses the whole bundle. It needs no RAG, because the restore's answer is already stored.

A bundle with citations always has an index: `map` rests on `index` and `questions` on `map` (`RESTS_ON` in `S/modules/sharing/domain.py`), and Groundly refuses an export or a bundle without what a part rests on. Don't loosen `RESTS_ON`.

**Load.** `_Writer.evidence` inserts a row into `evidence_marks` when the line has the field. `_load` refuses a line whose mark and confirmation name the same revision, with "a confirmation names the revision at which the text was not found". A mark that names neither the passage's revision nor the file's is accepted, because it has no effect.

- [x] **Step 1: Write the failing tests,** in `test_bank_transfer.py` unless named otherwise.
  - `test_a_dump_without_marks_has_the_same_bytes`: with `None` and with `{}`, compare with lines written out in the test, without the new field.
  - `test_a_given_mark_is_written_and_the_course_keeps_its_rows`: the line has the field, and every table of the dumped `subject.db` reads as before.
  - `test_a_mark_drops_only_the_confirmation_at_its_revision`.
  - `test_a_stored_mark_travels_in_a_bundle_and_not_in_a_backup`: written with `{}`, and with a mapping that names another citation. With `None` the field is missing.
  - `test_an_empty_confirmation_becomes_a_mark_in_a_bundle`: at its file's present revision, also when that isn't the citation's own. None for a file the scan didn't find, for one that waits or failed in the active index, and none with `None`. The course keeps its empty confirmation.
  - `test_a_loaded_mark_makes_the_citation_changed`.
  - `test_a_mark_that_contradicts_a_confirmation_is_refused`, and a mark that is no sha256 is refused without quoting it.
  - `test_export.py::test_a_stored_mark_is_in_every_bundle`: through the export handler, with the parts `index,map` and with all parts.
  - `test_restore.py::test_a_course_with_a_stored_mark_is_backed_up_and_looked_up_again`: the list in the folder has no such field. The restore asks RAG about the citation (let `Search` there record its requests). If RAG finds the text, it is current. If not, it reads "changed" through the empty confirmation. `evidence_marks` is empty both times.
- [x] **Step 2:** Run them and see them fail.
- [x] **Step 3:** Implement.
- [x] **Step 4:** Run `tests/server/test_bank_transfer.py tests/server/test_import.py tests/server/test_export.py tests/server/test_backup.py tests/server/test_restore.py tests/security/test_backup_restore.py` and the checks.
- [x] **Step 5: Commit** `feat(grounding): carry a citation's mark in a bundle`.

---

### Task 4: An export marks what its index doesn't hold, and counts what it can't keep

**Files:** modify `S/modules/grounding/application/citations.py`, `S/modules/grounding/application/transfer.py`, `S/modules/grounding/adapters/transfer.py`, `S/modules/grounding/ports.py`, `C/api.py`, `S/modules/sharing/{ports,domain,application}.py`, `S/container.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py` (`export`), `apps/cli/src/groundly_cli/app.py`, `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts` (generated). Test in `tests/server/test_citation_lookup.py`, `test_bank_transfer.py`, `test_export.py`, `tests/integration/test_export_http.py`, `test_import_http.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`.

**Given by Tasks 2 and 3:** `Wanted` has `key`, `current` and `own_page`. `MapData.dump(subject, folder, parts, marks)` takes `marks`, from a citation's key to the revision at which its text wasn't found. An export always passes a mapping, and then stored marks and the empty confirmations of a restore are written as marks too.

**Lookup.** A new method of `CitationLookup`, `missing(subject, index) -> dict[str, str]`: the current citations without a handle that `index` doesn't hold, by key, with their file's revision. It asks only about citations whose file is searchable in `index`. That is what `files` and `wanted` return, and it is exactly the files of a bundle. So a citation from a file the index failed to read is never looked up or marked. It pages through `files` and `wanted` as `_look_up` does, leaves out those that aren't current, and asks RAG with `current=True`. It stores nothing, sends no request without a citation, and lets every error through. Share the request-building with `_look_up`.

`sharing/ports.py` gets a protocol `CitationMarks` with this method, and `container.py` adds it to the `AnyOf[...]` that already provides `CitationLookup`.

**Export.** In `ExportBundleHandler._gather`, under the course's admission, after `_export_passages` and before `dump`: if `map` is in `parts`, call `missing` and pass its answer to `dump`, in place of Task 3's `{}`. The index is then always in the bundle too. `missing` never asks about a citation with an empty confirmation, because it isn't current. `dump` marks it by itself, so the two never name the same one. If the lookup fails, the error goes up as it is. The existing `except BaseException` removes the staging folder, and the API already maps those errors.

**Two counts,** never added up, both on `MapCounts` with the default 0 and `compare=False`, like `highest_topic` and `highest_question` there:

- `marked`: how many rows `dump` wrote with a mark from `marks` or for an empty confirmation. Counting what `missing` returned would be too high, because `--parts index,map` leaves out evidence that only questions cite. By the owner's decision of 2 January 2027, a mark stored in `evidence_marks` that still holds counts too, also one that came with an earlier bundle: its file is in the bundle at the marked revision, and the text isn't confirmed at it. One citation is counted once.
- `unread`: how many rows `dump` wrote whose citation is current (`evidence_state`, with its mark) and whose file the course's active index failed to read: the outcome of that index at the file's present revision is `failed`. A waiting, skipped or missing file doesn't count. It needs no RAG. The snapshot gets a method `unread() -> Collection[str]` that returns the keys of such citations, and `_dump` counts the written rows among them.

Both go through `Exported` and `Prepared` (`PreparedExports.keep` copies them), as `marked: int` and `unread: int`:

- `GET /api/subjects/{subject}/export` answers with the headers `X-Groundly-Marked` and `X-Groundly-Unread`. `client.export` returns a `NamedTuple` `ExportCounts(marked, unread)`, 0 for a missing header.
- `PreparedExport` gets the required fields `marked: int` and `unread: int`. The page reads them in Task 8.

**CLI.** After "wrote …", a line for each count that isn't 0. For `marked`:

`<n> citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again.`

With 1: `1 citation is marked as changed: this index doesn't hold its text. After an import, a question that rests only on it isn't drawn until an index holds the text again.` A question is drawn while any of its citations is current (`read_questions`), so "only" matters.

For `unread`: `<n> citations come from files this index could not read. Those files aren't in the bundle, so after an import the citations read as removed.` With 1: `1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed.`

- [x] **Step 1: Write the failing tests.**
  - `test_citation_lookup.py::test_missing_names_only_current_citations_not_found`: of a found, a not found, an already changed and a marked citation, only the second is in the answer, and RAG is asked only about the first two. One from a file the index failed to read isn't asked about. More than 500 citations take two requests. The store gets no write.
  - `test_export.py::test_an_export_marks_citations_its_index_does_not_hold`: `marked` is 1, and the exported course's rows are unchanged.
  - `test_bank_transfer.py::test_only_written_marks_are_counted`: with the parts `index,map` and one marked citation of a topic and one that only a question cites, `marked` is 1. With a third citation of a topic that has an empty confirmation and a fourth with a mark stored in `evidence_marks`, it is 3.
  - `test_bank_transfer.py::test_citations_from_files_that_could_not_be_read_are_counted_apart`: `unread` counts a current citation of a failed file, also one that is current through a confirmation. It doesn't count one of a waiting file, of a file the scan didn't find, of a file that failed only in another index, or one that is already changed. `marked` doesn't include them.
  - `test_export.py::test_an_export_without_the_map_asks_nothing`: with `materials` alone and with `materials,index`, the lookup gets no call, and both counts are 0.
  - `test_export.py::test_a_failed_lookup_fails_the_export_and_leaves_no_file`, for `RagFailed`, `RagUnavailable` and `IndexNotBuilt`: the error's cause is kept and no staging folder is left.
  - `test_export_http.py::test_both_counts_are_in_the_headers_and_in_a_prepared_bundle`, and `test_client.py`: the client returns both, and 0 without the headers.
  - `test_cli.py::test_export_says_both_counts`: each for 0 (no line), 1 and 3, and both together in two lines.
  - `test_import_http.py::test_an_unmarked_citation_without_its_text_is_still_refused`: take an export with a mark, delete the field from the line and correct the manifest's checksum. The import fails and no course is placed.
  - `test_import_http.py::test_a_bundle_from_before_marks_imports`.
- [x] **Step 2:** Run them and see them fail.
- [x] **Step 3:** Implement.
- [x] **Step 4:** Run the seven files, `tests/architecture/test_openapi_drift.py` and the checks. First regenerate the OpenAPI file and the types with `uv run --locked python tooling/export_openapi.py` and, in `apps/ui`, `pnpm run gen:api`.
- [x] **Step 5: Commit** `feat(sharing): mark citations an exported index does not hold`.

---

### Task 5: A backed up course restores, and a restored course can be exported

A backup of a course on another engine already restores: the restore gives each citation that the index lacks an empty confirmation. And since Task 3 an export of a restored course writes those as marks. This task proves both through Core. It changes no backup code.

**Files:** create `tests/integration/test_engine_choice.py`, which Task 7 extends. Modify product code only to fix what a test finds.

**Given:** `BackUpHandler` and `RunBackupJobHandler` call `dump` without `marks`, so a backup holds no mark. A restore runs `check_import(..., mark_missing=True)`, which stores an empty confirmation for each current citation whose text the backup's index lacks. An export writes those as `not_found_at`, and counts them in `marked`.

**Setup.** `tests/presets.py` has an engine `THROWAWAY` with the preset `THROWAWAY_PRESET`, and `tests/rag/engine_worker.py` is its reader; `tests/integration/test_index_presets.py` (line 172) shows how a RAG gets them. One course with a PDF, a note, a map and questions that cite both, and one taken test, built on `default`, then on `throwaway`, and switched to it. The engine reads the PDF with other words, so the citations of the PDF aren't in its index and those of the note are. The second home needs a RAG with the same preset and engine: `_home` in `test_backup_http.py` passes neither, so give it an optional argument for more `create_app` arguments. `_backed_up` and `_restored` there fit as they are.

- [x] **Step 1: Write the tests.**
  - `test_a_backup_of_a_switched_course_restores`: back the course up and restore it in the second home. The job succeeds. Every citation of the PDF reads `changed` with its text, and every citation of the note, every question, topic and attempt reads as before. The course that was backed up is unchanged, and a second backup of it says `unchanged`.
  - `test_a_restored_course_is_exported_and_imported`: export that restored course and import the bundle under another name. The import succeeds. The same citations read `changed` with their text, and all others as before. The export's `marked` is the number of the PDF's citations.
- [x] **Step 2:** Run them. Both should pass at once. Prove that they can fail: once without `mark_missing` in the restore, once without `lost` in the export, and put each back.
- [x] **Step 3:** Run `tests/integration/test_engine_choice.py`, `test_backup_core.py` and `test_backup_http.py`, and the checks.
- [x] **Step 4: Commit** `test(sharing): back up, restore and export a course on another engine`.

---

### Task 6: Install one model by name

**Files:** modify `C/rag.py`, `C/api.py`, `R/app.py`, `R/models/store.py`, `S/infra/rag.py`, `S/infra/workers.py`, `S/modules/system/{application,ports}.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py` (`install_models`), `apps/cli/src/groundly_cli/app.py`, `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts` (generated). Test in `tests/rag/test_store.py`, `tests/rag/test_granite.py`, `tests/rag/test_mineru.py`, `tests/integration/test_models.py`, `tests/integration/test_index_presets.py`, `tests/server/test_system.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`, `tests/contracts/test_dtos.py`, `tests/bench/test_prepared.py`.

**Names.** A name is that of an engine that has a model and whose preset is **offered**, which means `Preset.offered` is true. The benchmark variable `GROUNDLY_RAG_ALL_PRESETS` doesn't change that: benchmarks fetch models themselves. In `create_app`, take the names from the merged presets before the unoffered ones are dropped. Only RAG knows them. `bge-m3`, the reranker and `docling` aren't names here, because installing without a name installs them.

**Until Task 11, no real engine is offered.** So the tests get one of their own: `create_app(extra_presets=[THROWAWAY_PRESET], extra_engines=[replace(THROWAWAY, model="throwaway")])` with `THROWAWAY_MODEL` in the store, as `test_no_request_fetches_an_optional_model` and `optional_model_core` already do. `THROWAWAY_PRESET` is offered. An engine that isn't offered is the same with `replace(THROWAWAY_PRESET, offered=False)`.

**Contracts.**
- `RagInstallRequest.purpose` gets the value `"model"`, and the request a field `model: str | None = None` (any text, so that an empty or very long name gets the words for an unknown one). A validator requires `model` exactly when the purpose is `"model"`.
- `InstallModelsBody(name: str | None = None)` with the same bounds replaces `Empty` on `POST /api/models/install`. `{}` stays valid.
- `ModelInfo.state` gets the value `"optional"`.

**RAG** (`_install`). For the purpose `"model"`, before anything is downloaded:

1. A name that isn't one, which includes an engine that isn't offered: 422, "there is no optional model `<name>` — use one of: mineru", with the offered names. If none is offered: "there is no optional model `<name>` — this Groundly offers none". The answer never says that an unoffered engine exists.
2. `engine.cannot_run()` gives a cause: 409 with that cause. It already checks the platform first, then the extra.
3. Otherwise `ensure([engine.model])`, counted as an active install like the others. An installed model downloads nothing.

**List.** `listing()` takes the names to leave out, and `R/app.py` gives it the models of engines that aren't offered, installed or not. An offered one that isn't installed is `optional`, with its total download size, and `downloading` while it is fetched.

**Cause.** `ModelMissing` keeps its text, "Granite's model isn't installed", because the store doesn't know what is offered. `R/app.py` adds " — run `groundly models install <engine>`" in the two places that raise or catch it for an engine, `_refuse_unbuildable` and `_prepare`, but only if the preset is offered and the model is simply not installed, not damaged. `ModelMissing` gets an attribute for its reason, so that this isn't read from the text. Pin in a test that each engine's `model`, where it has one, equals the engine's name.

**Core.** `ModelAdmin.install(name: str | None = None)` and `InstallModels(name: str | None = None)`. `infra/rag.py` turns 422 into `UnknownModel(ValueError)` and 409 into `ModelRefused(RuntimeError)`, both new in `infra/workers.py` with the service's message, and every other failure into `RagFailed` as today. `hosts/api.py` maps them to 422 and 409.

**CLI.** `groundly models install [NAME]`:
- Without a name: as today, but "all models are installed" ignores models in the state `optional`.
- With a name: always ask Core, also if the list shows that name as installed. Only Core knows which names are offered, and `bge-m3` or `docling` must be refused here although they are installed. Show progress lines only for that model, and end with "`<name>` is installed". A refusal is printed and exits 1.
- `groundly models` prints an optional model as `optional     <size> to download`.
- `groundly models uninstall`: `missing` and `optional` both count as not installed. The question ends "The next index or search will download the required models again; an optional model has to be installed again by name." The last line: "deleted <size> — the next index or search downloads the required models again. Install an optional model again with `groundly models install <name>`".

- [x] **Step 1: Write the failing tests.**
  - `test_store.py`: `test_an_optional_model_is_listed_only_once_installed` becomes `test_an_optional_model_is_listed_as_optional_until_installed`. Add the state while it downloads, and a name left out. The message stays.
  - `test_models.py::test_a_name_installs_only_that_model`: the stub fetcher's recorded calls name one model.
  - `test_models.py::test_a_refused_name_downloads_nothing`: an unknown name, `docling`, an engine that isn't offered, a wrong platform, a missing extra. The first three get the same answer but for the name, and it lists the offered one. The same without any offered engine. For each: the status, the message, no recorded fetch, and `models/` unchanged.
  - `test_models.py::test_the_model_of_an_unoffered_engine_is_never_listed`: installed and not installed, also with `all_presets=True`.
  - `test_models.py::test_no_request_fetches_an_optional_model` stays, with the optional model now listed and the CLI still saying "all models are installed".
  - `test_index_presets.py`: the two pinned causes end with the command (`test_a_job_is_refused_before_anything_changes`, and `test_a_model_removed_after_the_check_names_no_command`, which becomes `…_names_the_command`). With an engine that isn't offered and `all_presets=True`, the cause names no command. Add `test_a_job_works_after_the_named_install`: the job fails with the cause and changes nothing, the model is installed by name, and the same request then succeeds (item 23).
  - `test_prepared.py` near line 266: the cause with the command is still sorted as `computer`. The pinned cause in `test_mineru.py` near line 480 stays, because MinerU isn't offered yet.
  - Existing assertions that change with the uninstall text: in `tests/integration/test_models.py`, `test_install_then_list_then_uninstall` (line 105) expects "the next index or search downloads the required models again". In `tests/cli/test_cli.py`, `test_uninstall_asks_and_minus_y_does_not` (lines 852 and 861) expects the last line "deleted 2.8 GB — the next index or search downloads the required models again. Install an optional model again with `groundly models install <name>`".
  - Existing fakes of `install_models` in `test_cli.py` (lines 912, 940, 960, 970 and 1236) and of `install` in `test_system.py` (line 384) take `name=None`. The pinned request bodies in `test_client.py` (`{}`) and `tests/contracts/test_http_rag.py` (`{"purpose":"index"}`, `{"purpose":"all"}`) don't change: the client and `S/infra/rag.py` leave an absent name out.
  - In the new tests on RAG's answers and lists, pass the presets `granite` and `mineru` with `offered=False` in `extra_presets`, which replaces a built-in preset of the same name. Then Task 11 doesn't change what they expect.
  - `test_cli.py`: one test for each line of the CLI list above, and `test_an_installed_required_model_is_still_refused_by_name`: `bge-m3` and `docling` are listed as installed, the command asks Core, prints its refusal and exits 1.
  - `test_system.py`, `test_client.py`, `test_dtos.py`: the name is passed on, an unknown one is 422, a refused one 409, and the validator holds.
- [x] **Step 2:** Run them and see them fail.
- [x] **Step 3:** Implement. Regenerate with `uv run --locked python tooling/export_openapi.py` and, in `apps/ui`, `pnpm run gen:api`. Then `pnpm run build` there, and check that `git status` shows nothing under `S/static/`. Only generated types change here, and they don't reach the build.
- [x] **Step 4:** Run the named files, `tests/contracts/test_http_rag.py`, `tests/architecture/test_openapi_drift.py` and the checks. Run `tests/rag/test_mineru.py` with `--extra research`.
- [x] **Step 5: Commit** `feat(models): install an engine's model by name`.

---

### Task 7: The whole path, with a made-up engine

Items 24 to 28, without the page, on the real RAG application with stub models.

**Files:** extend `tests/integration/test_engine_choice.py`. Modify product code only to fix what a test finds.

**Setup.** Task 5's course, with a second PDF of two pages named `error-2.pdf`: Docling reads it, and the engine's reader fails on its second page, so `throwaway` holds nothing of it. The map and the questions cite it too.

- [x] **Step 1: Write the tests.**
  - `test_switching_to_an_engine_and_back_changes_nothing`: build `throwaway`, switch, switch back. Map, questions, attempts and citations read the same at the start and the end. While `throwaway` is active, each PDF citation is current without a handle, its link (`/s/<subject>/materials/…`) answers 200, and a question that rests on it is drawn.
  - `test_a_course_on_an_engine_round_trips`: with `throwaway` active, export and import under another name. `marked` equals the number of citations of the first PDF, and `unread` the number of those of `error-2.pdf`, which RAG is never asked about. In the import the former read `changed` and the latter `removed`, all with the same text, and every citation of the note as before. Both gates accept a passage that the new index holds. The exported course's `subject.db` rows are unchanged.
  - `test_a_run_that_holds_a_marked_text_makes_it_current`: on the imported course, build `default` from its copied files. The marked citations it holds become current, and their questions are drawn again.
  - `test_a_second_round_trip_keeps_the_marks`.
  - `test_a_bundle_of_an_engine_that_cannot_run_here`, for two causes, a wrong platform and a missing extra, in the words of `R/engines.py`: import into a second RAG whose engine's `cannot_run` gives the cause. Its `version` raises `PackageNotFoundError`, as MinerU's does without `groundly[research]`. The import, a search and both gates work, so none of them asks for the version. An index job fails with the cause, and the index's files, outcomes and material rows are unchanged.
- [x] **Step 2:** Run `uv run --locked pytest tests/integration/test_engine_choice.py tests/integration/test_index_switch.py tests/integration/test_citations_by_text.py`. Fix what fails in the code of Tasks 2 to 5, in a commit of its own.
- [x] **Step 3: Commit** `test: engines that read one file differently, from index to import`.

---

### Task 8: Share says both counts

**UI:** yes

**Surfaces:** browser

**Files:** modify `apps/ui/src/lib/course/ShareDialog.svelte` and the built page under `S/static/`. Test in `tests/browser/test_sharing.py`.

**Given by Task 4:** the answer of `POST /api/subjects/{subject}/export` has `marked` and `unread`. `marked` counts citations whose text the bundled index doesn't hold, and `unread` those from files that index couldn't read. The generated types have both.

**What changes.** When the download starts, the status line says "Your browser is downloading notes.groundly." as today. Below it, in the same `role="status"` element so that a screen reader says it too, comes one sentence for each count that isn't 0, in the words of `groundly export`:

- `<n> citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again.` With 1: `1 citation is marked as changed: this index doesn't hold its text. After an import, a question that rests only on it isn't drawn until an index holds the text again.`
- `<n> citations come from files this index could not read. Those files aren't in the bundle, so after an import the citations read as removed.` With 1: `1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed.`

With both at 0, the line reads exactly as today. Keep the counts with the file name in one state, so that `leave()`, a new press and a late reply clear or ignore them together. `downloading` holds only the file name today. Use the text style the dialog has. The box itself is the shared `#lib/components/DialogFrame.svelte`: don't change it. Import nothing into `lib/course` from a folder that comes after it in `FOLDERS` in `apps/ui/vite.config.ts`. Nothing else on the page changes.

- [x] **Step 1: Write the failing tests** in `test_sharing.py`. Play Core's answer with `page.route`, as `test_share_names_the_files_it_leaves_out` does (the route is `PREPARE`), and put the two numbers into a real reply, so that the download still works.
  - `test_share_says_what_an_import_will_not_keep`: for (0, 0), (1, 0), (0, 1) and (3, 2), the exact text of the status line.
  - `test_closing_share_forgets_both_counts`: open it again, and the line is empty. A second download with 0 and 0 shows only the file.
  - `test_both_counts_fit_a_phone`: `no_sideways_scrolling` of `tests/browser/course.py` holds at 375 pixels, and both sentences can be scrolled into view.
  - `test_share_counts_a_file_that_failed`: no played answer. In a mapped course of two files, the cited file's outcome in the active index is set to `failed` in `subject.db`. Share then says one citation comes from such a file.
- [x] **Step 2:** Run them and see them fail. Implement. In `apps/ui`, run `pnpm run build` and its checks (Global Constraints), and commit the changed files under `S/static/` with the source.
- [x] **Step 3:** Run `uv run --locked pytest tests/browser/test_sharing.py -q` and the checks. No test of that file is marked `critical`; CI runs the marked ones in Firefox and WebKit, because `apps/ui` changes.
- [x] **Step 4: Look at the running page.** Start Groundly in a temporary home on a free port with a small generated course, as in Global Constraints. Share it, in light and dark, at 1280 and at 375 pixels, with both sentences shown (play the answer in the browser). Check that nothing is cut off and that the dialog scrolls. Stop it and delete the home.
- [x] **Step 5: Commit** `feat(ui): say in Share which citations an import will not keep`.

---

### Task 9: How many of `default`'s passages each engine's index holds

Item 30. It has no limit.

**Files:** create `bench/retrieval/engines_citations.py`. Modify `bench/retrieval/citations.py`. Test in `tests/bench/test_citation_survival.py`.

- `survival(held, other, suffixes=None)`: with `suffixes`, count only files whose suffix is in it. The existing call doesn't change.
- `python -m bench.retrieval.engines_citations --default HOME --other PRESET=HOME [--other …]` takes saved homes. It copies each `index.db` of `apd` and `passc` (`subjects/<course>/representations/<preset>/`, with a `-wal` file if there is one) into a temporary folder, because a saved home is never opened in place. It checks each home with `bench.prepared._check` first.
- It counts the files whose suffix is in RAG's `PAGED_SUFFIXES` and writes, for each engine and course: passages of `default`, found, with a handle, identical, and how many passages belong to files that the engine's index doesn't hold. Counts only, no name and no text, to the screen and to `bench/results/`.

- [x] **Step 1: Write the failing tests:** `test_survival_counts_only_the_given_suffixes`, `test_passages_of_a_missing_file_are_counted_apart`, `test_a_saved_home_is_not_changed` (every file's name, size and time is the same) and `test_the_report_names_no_file`.
- [x] **Step 2:** Implement, run `tests/bench/test_citation_survival.py` and the checks, and commit `bench: count citations that survive another engine`.
- [x] **Step 3:** Run it and keep the result for Task 12. `granite` is counted too, because item 30 asks for each engine.
  - For `default` and `granite`, use Task 1's homes.
  - **Not for `mineru`:** the index of `passc` in `mineru-engine-choice` lacks three of 15 files. macOS had cleaned the benchmark's temporary home before they were embedded. Their extractions are complete. So copy the home to a folder under the main checkout's `bench/results/`, delete `subjects/*/representations` in the copy, and index both courses there with `mineru`, as `open_home` in `bench/prepared.py` does. That reads only the three images of `apd` again that failed in Task 1. Check that `passc` has 15 of 15 files, stop Groundly, run the step on the copy, which keeps its `prepared.json`, and delete it.

---

### Task 10: Gates and accuracy on the final code, and ten pages for Paul

**Files:** none in the repository.

**The prepared homes.** On commit `6863e1b6` they are still good: since the readings, nothing under `services/rag` and no locked version changed, and `bench.prepared._check` accepts all three. In `bench/`, only the fixes for #280 and #281 came in, which don't change a reading. They also make a wrapper needless: the question gate runs as it is. So no reading has to be repeated unless Step 1 says so.

- [x] **Step 1:** The tree is clean and holds Tasks 2 to 9. Take `origin/main` in first if it moved. Then run `uv sync --locked --all-packages --extra research`: a plain sync in an earlier task removes MinerU, and `uv run --locked` alone doesn't update what only the extra brings. Read `mineru` or `default` again, as in Task 1, if either holds:
  - `bench.prepared._check` refuses its home, because the reading code changed;
  - the locked version of a package that reads for it, or its model's revision, changed since the `commit` in its home's `prepared.json`. `_check` compares only source files, so look yourself: `git diff <commit> HEAD -- uv.lock services/rag/src/groundly_rag/models/catalog.py services/rag/src/groundly_rag/pins.py`. `docling` and its models count for both presets, because Docling reads every file that isn't a PDF or an image; `mlx-vlm` and `mineru-vl-utils` only for `mineru`.

  Granite isn't read again. If its home no longer fits, its counts of item 30 stay, with the commit they come from.

  Before a new reading, delete that preset's home, `<preset>-engine-choice` in the folder `H` of Task 1, and no other: `open_home` reuses or refuses a folder that isn't empty, so the reading wouldn't start. Set `TMPDIR` for a new reading to a folder under `bench/results/`, so that macOS doesn't clean it.

  After a new reading, or after a change to how passages are split, two results are old:
  - **Item 30's counts.** Run Task 9, Step 3 again on current indexes. A new reading saves a home with a current index. After a change to splitting alone, a saved home isn't enough: its `index.db` keeps the old splitting, because a benchmark builds the new index only in its own copy. Then make a copy with a new index for each preset, as Task 9, Step 3 does for `mineru`.
  - **The times, the peak memory and the accuracy** (Step 3), only after a new reading. The help (Task 11) and the baseline (Task 12) take them from the new runs.
- [x] **Step 2:** Run `bench.topic_gate` and `bench.question_gate` on `mineru` and on `default`, each with `--preset <preset> --home /Users/paulhondola/Developer/groundly/bench/results/homes/<preset>-engine-choice`. Note the counts, the longest wait, the `failures` in each result file, and the commit. Granite's gates don't run.
  - `default` must pass both. If not, **stop** and tell Paul through the coordinator.
  - `mineru` is expected to end with exit code 1, because the limits stay. Judge it by `failures`. Only these two may be there: `passc: <n> passed, needs 47` with n at least 46, and `<n> of 80 real questions passed, needs 78` with n at least 76. With any other failure, or a lower number, `mineru` isn't offered: **stop** and tell Paul through the coordinator, with the numbers.
- [x] **Step 3: Accuracy.** The figures of 1 January in the baseline were measured before the lockfile went back from `opencv-python-headless` 5.1.0.95 to 5.0.0.93, which changes a little of what Docling reads from pictures. So run once, with nothing beside it, about 25 minutes, detached as in Task 1:
  ```sh
  uv run --locked --all-packages --extra research python -m bench.accuracy.run --sources /Users/paulhondola/Developer/groundly/bench/reference/accuracy --engine docling --engine mineru
  ```
  Keep the result under the main checkout's `bench/results/`. Note F1 for each engine and language, the difference to Docling with its interval, the failed and empty pages, and the commit. It has no limit. If a figure differs from the one of 1 January by more than 0.02, tell the coordinator.
- [x] **Step 4:** Prepare the pages of MinerU. Write a script outside the repository that:
  - works on copies of the two `index.db` files of `apd` in a temporary folder;
  - takes every PDF or image file of `apd` that both indexes hold, and each page that either index has text for. It joins each index's passages of that page; a page that one index lacks counts as empty text there, so that a page the engine read as nothing isn't hidden;
  - ranks the pages by `difflib.SequenceMatcher` over the two lists of words, lowest first, and takes the first ten;
  - writes one HTML file under the main checkout's `bench/results/engine-choice/`: for each page its picture, Docling's text and MinerU's text side by side. Every text is escaped. No network address and no script is in the file.
- [x] **Step 5:** Open the file once and check that all pictures and texts show. It stays on this Mac.
- [x] **Step 6: Stop and ask Paul through the coordinator:** "Is the text that MinerU read good enough to study from?", with the file's path and the gate results. Wait for the answer. After a no, `mineru` isn't offered and stays for benchmarks only: ask Paul what the card still delivers before going on.

**Done when:** `mineru` and `default` have gate results on the final code, the accuracy run is done, and Paul has said yes.

---

### Task 11: Offer MinerU as experimental

Only after Task 10 is done. Granite's `offered=False` stays.

**Files:** create `apps/cli/src/groundly_cli/index_help.py`. Modify `apps/cli/src/groundly_cli/app.py` and `R/presets.py`. Test in `tests/cli/test_cli.py`, `tests/rag/test_presets.py`, `tests/rag/test_granite.py`, `tests/rag/test_mineru.py`, `tests/integration/test_index_presets.py`, `tests/integration/test_semantic_index.py`, `tests/integration/test_models.py`.

- [x] **Step 1: Move the help.** `index_help.py` holds one constant, `INDEX_HELP`, the present help of `--index` (`app.py`, lines 324 to 328), and `app.py` uses it. In `test_a_third_engine_is_built_and_searched_through_core`, the search for engine names skips exactly this file. Commit `refactor(cli): keep the help of --index in one place`.
- [x] **Step 2:** Write the failing tests, then remove `offered=False` from the preset `mineru` and add MinerU's sentences to `INDEX_HELP`.

  The help says, in words a student knows:
  1. what it is: "`mineru` (experimental) reads PDFs and images with the MinerU model";
  2. what it missed: that it missed checks the standard index passes, one topic of 47 in one course, and two more of 80 questions than the standard index. The numbers come from Task 10's gates: topics as 47 minus what `mineru` passed in `passc`, questions as the difference to `default`. If a count is no longer missed, the help doesn't claim it;
  3. how many times as long the first reading took as the standard one, as a range over `apd` and `passc`, from `first` in the `prepared.json` of `mineru-engine-choice` and of `default-engine-choice-repeat`. That gives 28 to 35 times. `default-engine-choice` isn't used for this, because another worktree's tests ran during its reading. After a new reading, use that one;
  4. the peak memory while reading a course, from the same `mineru` reading: about 10 GB, on a Mac with 16 GB;
  5. the accuracy on pictures of pages, each next to Docling's: F1 in English and in Romanian from Task 10's accuracy run, to two decimals. On 1 January they were 0.93 and 0.96 for MinerU, 0.97 and 0.94 for Docling; don't use these. It says with them that they come from clean pages and don't hold for bad scans, photos or handwriting, and that MinerU's makers don't list Romanian among its languages;
  6. that the standard index copies the text of a digital PDF, where MinerU reads a picture of it and can get a word wrong;
  7. that it needs `groundly[research]`, and the command for its model: `groundly models install mineru`.

  Tests:
  - `test_cli.py::test_the_help_of_index_states_minerus_cost`: the help names `mineru`, calls it experimental, and holds both misses, the range, the peak memory, the four accuracy figures, the three warnings (clean pages only, Romanian not listed, a picture instead of the text), `groundly[research]` and the command. The numbers are written out in the test. It doesn't name `granite`.
  - `test_models.py` in `tests/integration::test_the_offered_names_are_minerus_alone`: on the real presets, an unknown name and `granite` are refused with "use one of: mineru". Nothing is downloaded in a test.

  Existing assertions that change. Search again with `grep -rn "default, fixed" tests`.

  | Test | New value |
  | --- | --- |
  | `tests/integration/test_models.py::test_install_then_list_then_uninstall` (lines 86 and 99) | Both line counts are 4. The three required models are `missing`, then `installed`, then `missing` again. MinerU's line says `optional` all three times. |
  | `test_models.py::test_ctrl_c_leaves_the_download_running` | It waits until `bge-m3`, `bge-reranker-v2-m3` and `docling` are installed, not every listed model. |
  | `tests/integration/test_index_presets.py`, line 213 | "… use one of: default, fixed, mineru, by-line" |
  | `test_index_presets.py`, line 557 | "the preset `by-line` isn't offered — use one of: default, fixed, mineru" |
  | `tests/integration/test_semantic_index.py`, lines 89 and 95 | both end "use one of: default, fixed, mineru" |
  | `tests/rag/test_presets.py::test_the_presets_are_pinned` (line 126) | `offered` is `True` for `mineru` |
  | `test_presets.py::test_the_list_holds_only_offered_presets` (line 234) | The first list also holds `mineru` and its title. The second, with every preset, stays the same: name its entries once, not `*offered` and MinerU again. |
  | `test_presets.py::test_an_unoffered_preset_is_refused`, line 279 | "use one of: default, fixed, mineru", for both names |
  | `tests/rag/test_granite.py::test_a_job_on_granite_is_refused_as_not_offered`, line 410 | still refused as not offered, with "use one of: default, fixed, mineru" |
  | `tests/rag/test_mineru.py::test_minerus_preset_is_not_offered`, line 493 | Becomes `test_minerus_preset_is_offered`: `offered` is `True`, and the job without the model is refused with "MinerU's model isn't installed — run `groundly models install mineru`" (with `cannot_run` giving no cause, as CI has no GPU). |
  | `test_mineru.py::test_a_job_is_refused_with_the_first_cause`, line 480 | "MinerU's model isn't installed — run `groundly models install mineru`" |
- [x] **Step 3:** Run the seven files (MinerU's with `--extra research`), `tests/architecture/test_openapi_drift.py`, the test that pins the MCP tools, and the checks. Check that `S/static/` is unchanged. Commit `feat(rag): offer mineru`, with the help and its tests.
- [x] **Step 4:** This is the last code task. In `tests/integration`, run the files this card touches: `test_engine_choice.py`, `test_models.py`, `test_index_presets.py`, `test_semantic_index.py`, `test_index_switch.py`, `test_citations_by_text.py`, `test_export_http.py`, `test_import_http.py`, `test_backup_core.py` and `test_backup_http.py`, with `-n 4 --dist worksteal`. CI runs the rest. Fix what fails in a commit of its own.

---

### Task 12: Rule, baseline and documents

**Files:** modify `.claude/rules/grounding-and-privacy.md`, `.claude/rules/architecture.md`, `docs/v2/baseline.md`, `docs/v2/engine-costs.md`, `docs/v2/architecture-map.md`, `docs/development.md`, `docs/v2/parity.md`, `README.md`. No spec.

- [x] **Step 1: The rules** (item 34). `main` already has the sentence on MinerU's exception in `grounding-and-privacy.md` and the one on `groundly[research]` in `architecture.md`: leave both.
  - Under Evidence in `grounding-and-privacy.md`, add: a citation stays valid at the revision it was taken from, also when another engine reads the file differently; an export marks a citation whose file is in the bundle but whose text the bundled index doesn't hold, or a restore didn't find, and after an import it isn't current until a completed run or the lookup before a switch finds the text. A stored mark travels in every bundle and never in a backup.
  - The line that begins "A restore keeps a course with a current citation" stays as it is, and stays true.
  - In `architecture.md`, "never by `groundly models install` or an index job" becomes "never by `groundly models install` without a name or by an index job".

  Change nothing else in either file.
- [x] **Step 2: The baseline.** A section `engine-choice`, with machine and commits:
  - Both gates beside their limits: `mineru` and `default` from Task 10, `granite` from Task 1 (commit `5c6bddf8`).
  - What item 21 asks, for both engines. MinerU missed one topic of `passc`, whose passage stands under its page's true heading while `default` carried over the heading of the slide before, and two questions, for which one page became five passages. It is offered as experimental by Paul's decision of 2 January 2027. Granite missed six topics of `passc`, because three PDFs each failed on one page, and two more questions than `default`. It also loses text on a page without reporting it, and isn't offered. Correct the numbers if Task 10 gave others. Name no topic and no file.
  - The times and peak memory of each preset's reading in Task 1, or of a later one, and both readings of `default`. Say that another worktree's tests ran during the first one, and that macOS's cleanup kept three files of `passc` from being embedded in `mineru`'s.
  - Accuracy of `docling` and `mineru` from Task 10, in the form of the table of 1 January, with the OpenCV version of each. Beside the older tables, say which run the help uses.
  - Item 30's counts from the latest run.

  Replace "The gates on `granite` belong to `engine-choice`" (line 229) and "The gates on `mineru` belong to `engine-choice` and were not run." (line 295) with a link to the new section.
- [x] **Step 3: `engine-costs.md`.** Fill the three rows from `git show --numstat`: citations (Tasks 2 to 5, and the page in Task 8), installing by name (Task 6), and offering (Task 11), which is MinerU's alone. Name that row so. Add their tests to the last row, and remove the sentence that says rows are open.
- [x] **Step 4: The rest.** `architecture-map.md`: the row "Offering engines to students" (line 262), the row of MinerU's adapter above it, which says "for benchmarks only", the row of confirmations in `subject.db` (line 398), which gets one for marks in version 8, and the two rows of `mineru-engine` and `engine-choice` in the list of phases (lines 574 and 577). `parity.md`: the rows of `groundly models` and `models install` (lines 29 and 30). `docs/development.md` line 75: MinerU is offered as experimental, Granite isn't. `README.md`, next to the line about `--index fixed`: that MinerU is experimental, needs `groundly[research]`, how to install its model and build an index, and that `groundly index --help` says what it costs.
- [x] **Step 5:** Run `uv run --locked pytest tests/architecture -m "not slow" -q` and commit `docs: record what choosing an engine costs`.

---

### Task 13: Check it for real

On a built Groundly, on `apd` as item 24 demands, before the review.

**Files:** none. Don't set `GROUNDLY_RAG_ALL_PRESETS`: this also proves the offer. Install with `uv sync --locked --all-packages --extra research`.

Use a temporary home and a free port, `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on every command, and `groundly status` before and after as in Global Constraints. Copy the three required models from the benchmark's cache into the home, not the engine's.

- [x] **Step 1: Models.** On an empty home with a small generated course:
  - `groundly models` shows MinerU as optional and no Granite. `groundly models install nonsense` is refused and lists `mineru`, so are `docling` and `granite`, and `models/` is unchanged.
  - `groundly index <course> <folder> --index mineru` fails with the command. `groundly indexes <course>` shows no new index.
  - `groundly models install mineru` downloads only that model (about 2.3 GB). The same index command then succeeds.
- [x] **Step 2: Switch on `apd`.** Copy the saved home `default-engine-choice` to a temporary home, never working in the saved one. Add the engine's extraction cache of `apd` from the engine's saved home, so that the index builds without reading again, except for files that failed. Add the three required models, start Groundly and install the engine's model by name. Send the reference map and questions with the helpers of `bench/topic_gate.py` and `bench/question_gate.py`, and take one test over the API. Save the map, questions, attempts and citations that the API returns. Build the engine's index, switch to it, and check **every** citation without a handle in the new index over the API:
  - it is current;
  - its link, `/s/<course>/materials/<source>/<path>`, answers 200 with the file. Groundly links only PDFs, so count citations of images apart: they have no link, before a switch as after it;
  - each question that rests on it is drawn by `GET /api/subjects/<course>/test` for its topic, with the longest test. A topic with more questions than that needs submitted tests to reach the rest: do that on a copy of the home, so that the course's own tests stay as they are.

  Report how many citations have no handle, and how many passed each check; the numbers must be equal, apart from images for the link (for questions, drawn of all that rest on one). Switch back and compare: everything equals what was saved.
- [x] **Step 3: Bundle.** Switch to the engine again. Export with `groundly export`. It says how many citations it marked and, apart from those, how many come from files the engine failed on. Compare both with what the API says of the course. If no cited file failed, add a generated PDF that the engine can't read and that a topic cites, or report that the second count was 0 and is covered by Task 7. Share the same course on the page: it says the same two numbers beside the file name. Import the bundle under another name: the first number of citations read "changed", the second "removed", and the others as before. A search and both gates answer. Index the import with `default`: the marked ones become current. Export and import once more.
- [x] **Step 4: Backup.** Back up the course into a temporary folder while the engine's index is active, and restore it into another home. It succeeds. The citations whose text that index doesn't hold read "changed", as many as the export marked, and every other one as before. A second backup of the first course says it is unchanged. Export the restored course and import the bundle under another name: it succeeds, with the same citations "changed", and the export says as many.
- [x] **Step 5: The page.** Open the address in a browser: the course, its map, a test and Material with both indexes show as before.
- [x] **Step 6:** `groundly models uninstall -y` shows the new message. Stop the server, check that it is gone, and delete the temporary homes, the bundle and the backup.
- [x] **Step 7:** Fix what failed, with a test, in a commit of its own. Report counts only, no course text and no file names.

**Run both gates again** on `mineru` and `default` (Task 10, Step 2, with the same numbers to reach) after any later change to code that reads, splits, embeds, stores or searches passages, or to the gates. That covers a fix, a review's included, and a merge from `main`. Then correct the counts in the baseline, and what MinerU missed in the help of `--index` and in its test. After a merge from `main`, run `uv sync --locked --all-packages --extra research` before any gate or reading. If the change touched how MinerU or Docling reads (`bench.prepared._check` refuses the home, or a locked version or a model's revision changed, as Task 10, Step 1 says), delete only that preset's `<preset>-engine-choice` home, read it again as in Task 1, run the accuracy benchmark again (Task 10, Step 3), prepare the ten pages again and ask Paul again. After a new reading or a change to splitting, also run Task 9, Step 3 again on current indexes, as Task 10, Step 1 says, and correct the counts in the baseline. After a new reading, correct the times, the peak memory and the accuracy in the baseline, in the help and in its test. If MinerU then does worse than Task 10 allows, or gets a no, it isn't offered: stop and tell Paul.

**After the last merge from `main` and the last review fix, right before the merge:** the coordinator has an agent delete the prepared homes and `bench/results/engine-choice/`. Not earlier, because a merge from `main` can need them again. That covers the homes this plan made (`default-engine-choice`, `default-engine-choice-repeat`, `granite-engine-choice`, `mineru-engine-choice`) and the older ones in `bench/results/homes/` (`default`, `default-mineru-engine`, `granite`, `mineru`). Look at the folder first and delete only these. Files with results stay.

## Where each item is done

| Item | Task and check |
| --- | --- |
| 21 | 1: both gates on both engines; 10: again on `mineru` on the final code, before Task 11 offers it; 12, Step 2: what each missed |
| 22, 23 | 6: `test_models.py`, `test_index_presets.py`; 13, Step 1 |
| 24 | 7: `test_switching_to_an_engine_and_back_changes_nothing`; 13, Step 2 on `apd`, every citation without a handle |
| 25 | 4, 7 (`test_a_course_on_an_engine_round_trips`) and 8; 13, Step 3 |
| 26 | 3: stored marks travel in every bundle; 7: the run that clears a mark, the second round trip |
| 27 | 4: unmarked refused, older bundle imports, failed lookup |
| 28 | 7: `test_a_bundle_of_an_engine_that_cannot_run_here` |
| 29 | 2: `test_subject_db.py` over every earlier version |
| 30 | 9, recorded in 12 |
| 31 | 10, Step 3: the accuracy; 11: `test_the_help_of_index_states_minerus_cost` |
| 32 | 4 and 6: drift test; 8: the page and its build; 6 and 11: unchanged `S/static/`; 11: pinned MCP tools |
| 34 | 12, Step 1 |
| 42 | 10, Step 6, before Task 11 |

Items 35 to 37 go into the card's `later` issue when the PR opens.
