# `engine-choice` — Students choose the engine that reads their PDFs: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read **Global Constraints** before any task.

**Goal:** A student installs an engine's model by name, builds an index with it, switches to it and back, and loses no citation, also through an export, an import or a backup.

**Architecture:** RAG keeps the only list of engines. Installing by name adds one value to an existing request. A citation whose text the exported index doesn't hold is written with a mark, the revision at which it wasn't found. A new table in `subject.db` stores that mark, and the one function that decides a citation's state reads it. Each engine is then offered by one switch in RAG and one sentence of help, after both gates and Paul's look.

**Tech Stack:** Python ≥3.11, FastAPI, Mediary, SQLAlchemy Core on SQLite, Pydantic, Typer. No new dependency.

**Spec:** [Extraction design](../specs/2026-12-27-v2-extraction-design.md): Models, Choosing an engine, Must items 21 to 32 and 34, and Paul's item 42

**Card:** engine-choice, #112

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

**Shared code:** with `backup-restore` (#122): `apps/server/src/groundly_server/modules/sharing/` (`application.py`, `domain.py`, `ports.py`, `backup.py`), `apps/server/src/groundly_server/modules/grounding/application/transfer.py` (its line helpers move to `infra/data_lines.py`, and `MapCounts` gets fields), `apps/server/src/groundly_server/modules/grounding/ports.py`, `apps/server/src/groundly_server/container.py`, `apps/server/src/groundly_server/hosts/api.py`, `services/rag/src/groundly_rag/app.py`, `packages/contracts/src/groundly_contracts/api.py`, `packages/contracts/src/groundly_contracts/rag.py`, the client, the CLI, both rule files, the generated OpenAPI files and the built page. With `usage-limit` (#117, PR 242): `CoreProvider` in `apps/server/src/groundly_server/container.py`, `_STATUS` in `apps/server/src/groundly_server/hosts/api.py`, the generated OpenAPI files and the built page. With `fix/cancel-frozen-rag`, by its plan: `apps/server/src/groundly_server/infra/rag.py`, `apps/server/src/groundly_server/infra/workers.py`, `apps/server/src/groundly_server/modules/sharing/application.py` and `ports.py`, `revalidate` in `apps/server/src/groundly_server/modules/grounding/application/citations.py`, `tests/worker.py` and `.claude/rules/architecture.md`. With PR 203 (`fix/quote-file-names`): `apps/server/src/groundly_server/modules/grounding/domain/evidence.py`. With PR 225: `apps/server/src/groundly_server/modules/sharing/application.py` and `tests/server/test_export.py`. Whichever lands second generates the OpenAPI files and the built page again and never merges them by hand. No open branch raises the version of `subject.db`.

**Lands after:** `backup-restore` (#122)

**Approved runs:** none. No task starts a real agent or a paid service. Local model runs: both engines read `apd` and `passc` once (about 3.5 hours of GPU time), and the gates run twice. Readings and gates can run again when Task 10, Step 1 or the section after Task 13 orders it. One more reading of both courses takes about 50 minutes with Granite, 2 hours 40 minutes with MinerU and 7 minutes with `default`.

**Removed guards and accepted limits:**

- **Citations in a bundle.** A citation that is current in the exported course can arrive as "changed", and a question that rests only on such citations is then not drawn. Today: the import refuses the whole bundle. After this change: it imports, and the export says how many citations it marked. Spec: orders it, in Saved citations.
- **A confirmation left out of a bundle.** A confirmation at the very revision where the text wasn't found isn't written, because it would make the marked citation current again. The citation then shows the page of its snapshot. Today: every confirmation is written. After this change: all but those. Spec: doesn't say.
- **Backups carry marks.** Today: a backup writes no mark, and restoring a course with such citations is refused. After this change: it restores, with those citations "changed". The backup doesn't say how many it marked. Spec: doesn't say.
- **A backup can need RAG although it reuses its index.** Today: such a backup doesn't ask RAG. After this change: it does if the course has current citations without a handle, and it fails with the cause if RAG fails. The earlier backup stays. Spec: doesn't say.
- **One more backup for each course.** A backup from before this card never looked its citations up. Today: an unchanged course makes no job. After this change: each course that has an index makes one job, once. Spec: doesn't say.
- **A backup note whose index part is damaged.** Today: the whole note counts as unread, so the student is asked before the course's own list in the folder is overwritten. After this change: the note's lists still count, no question is asked, and the next backup writes the index again. Spec: doesn't say.
- **An older Groundly refuses a bundle or backup that holds a mark,** because it refuses unknown fields. Today: it refuses such a bundle because of the citation itself. After this change: it refuses it because of the field. A bundle without marks is still readable. Spec: doesn't say.
- **An export takes longer.** Today: an export asks RAG once. After this change: it also asks once for each file in the bundle that has current citations without a handle, 500 citations at a time, while the course is held. Spec: orders it, in Saved citations.
- **Files an engine failed on.** Today: a bundle leaves failed files out, their citations read "removed" after an import, and nothing says so for citations. After this change: the same, and the export and the page say how many. An engine fails on more files (in the baseline 13 of 200 for Granite, 3 for MinerU). Spec: orders it, in Saved citations.
- **The size of a model that isn't listed.** The spec orders that `groundly models` never lists the model of an engine that isn't offered, but says nothing about the disk total. Today: an installed one is listed. After this change: it isn't, while the total still counts it and uninstall still deletes it. Spec: doesn't say.
- **An engine that isn't offered.** Today: a bundle whose index has such a preset is refused. After this change: the same for an engine that fails a gate or gets Paul's no. Spec: doesn't say.
- **The test that no code outside RAG names an engine.** Item 31 orders help that names them, but not a narrower test. Today: `test_a_third_engine_is_built_and_searched_through_core` refuses "granite" or "mineru" in any Python file of `apps` and `packages`. After this change: one file, which holds only the help of `--index`, is exempt. Spec: doesn't say.
- **Cancelling, failed files and removing one model.** Today: no student can use an engine. After this change: a cancel waits for the current file, a run reads a failed file again, and uninstall removes every model. Spec: accepts it, in items 35 to 37 (Later).

**Paul's part:** item 42, *Judgment*, before an engine is offered: look at ten pages of `apd` beside what each engine read (Task 10).

## Global Constraints

- Work from the repository root on `feat/engine-choice`. `cd` is aliased on this computer: use absolute paths or `builtin cd`.
- Shorthands: `S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.
- "Item N" is the spec's numbered acceptance item. Edit no spec. Of the protected files, only `.claude/rules/architecture.md` and `.claude/rules/grounding-and-privacy.md` change, both in Task 12.
- `backup-restore` must be on `main` and in this branch before Task 1. It moves code that this plan names, so look each name up again.
- Don't change `R/extraction/extract_worker.py`, `R/extraction/formats.py`, `R/extraction/failures.py`, `R/extraction/granite.py`, `R/extraction/mineru.py`, `R/document.py` or `R/document_io.py`. A change there makes the prepared homes useless and costs another 3.5 hours.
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
  Never run the full suite. Set up with `uv sync --locked --all-packages`; add `--extra research` where MinerU runs. If `test_ci_table.py` fails, extend `tooling/ci_jobs.py`.
- Write the named tests first and watch them fail.
- Commits are separable: citations (Tasks 2 to 5 and 8), installing by name (Task 6), and offering (Task 11) never share one, because `docs/v2/engine-costs.md` counts them apart. No Co-Authored-By line. Never amend, and never use a bare `git stash`.

## Files

| File | Change |
| --- | --- |
| `S/infra/subject_db.py` | Version 8, table `evidence_marks` |
| `S/modules/grounding/domain/evidence.py` | The state rule reads the mark |
| `S/modules/grounding/adapters/{evidence,questions,citations,transfer}.py` | Read, clear, write and load marks |
| `S/modules/grounding/application/{citations,transfer}.py` | Find what to mark; the bundle's field |
| `S/modules/sharing/` | Export and backup write marks; both counts |
| `apps/ui/src/lib/course/ShareDialog.svelte`, `S/static/` | Share says both counts |
| `C/rag.py`, `C/api.py`, `R/app.py`, `R/models/store.py` | One model by name, the state `optional` |
| `S/modules/system/`, `S/infra/{rag,workers}.py`, `S/hosts/api.py` | The same through Core |
| `packages/client`, `apps/cli` | Both, for the student |
| `apps/cli/src/groundly_cli/index_help.py` (new) | The help of `--index` |
| `bench/retrieval/engines_citations.py` (new) | Item 30 |
| `R/presets.py` | The switch for each engine |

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

- [ ] **Step 1: Write the failing tests.**
  - `test_subject_db.py`: add `SCHEMA_7` and rows for it (the present schema) to `SCHEMAS`, so every test over `EARLIER` covers 7. Its handle is under an index other than the one `_file_handles` would choose, and `representation` is a foreign key, so `indexes` needs two rows: `default`, not active, with the handle, and `fixed`, active, with the outcomes. Adapt `_index_of`, and let `JOINED` take the active index (`SELECT name FROM indexes WHERE active`). For version 7, `test_each_earlier_version_upgrades_and_reads_back_equal` expects both rows of `indexes`, and `SHOWN` gives the handle under `default`. The test must also assert that `evidence_marks` is empty and that version 7's handles are the same rows as before. `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable` needs a third `halfway`: for version 7 it is `CREATE TABLE evidence_marks`, because that upgrade inserts nothing. SQLAlchemy starts a `CREATE TABLE` with a line break, so compare `statement.lstrip()`.
  - `test_citation_store.py::test_the_state_of_a_citation`, parametrized over the five rules, plus: a mark at an older revision than the file's has no effect.
  - `test_citation_store.py::test_a_marked_citation_is_wanted_and_reads_changed`: `evidence_by_owner` and `read_questions` both show `changed`, no handle, and the snapshot's page; `wanted` returns it with `current=False, own_page=True, marked=True`. With the mark at another revision, `marked` is false.
  - `test_citation_store.py::test_finding_a_marked_text_clears_the_mark`: taken at the file's revision: the mark is gone, a handle is there, no confirmation. Taken at an earlier one: a confirmation too.
  - `test_citation_lookup.py::test_a_marked_citation_is_looked_for_on_its_own_page`: the fake RAG records a request with `current=True`.
  - `test_citation_lookup.py::test_an_import_asks_nothing_about_a_marked_citation`: beside an unmarked one, the request and `store` hold only the unmarked one. Alone, neither is called. More than 500 marked ones followed by a current one that isn't found: the import is still refused.
  - `test_citation_store.py::test_an_import_check_leaves_a_marked_citation_changed`: the real store and the real `CitationLookup`, with a fake RAG that would find the text on another page. The citation was taken at an older revision and is marked at the file's. After `check_import` it reads `changed`, its mark is there, there is no confirmation, and RAG got no request. After `revalidate` it is current on the other page.
  - `test_citation_lookup.py::test_a_run_that_does_not_find_a_text_marks_nothing`.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the five files, `tests/server/test_bank_transfer.py`, `tests/integration/test_citations_by_text.py` and the checks.
- [ ] **Step 5: Commit** `feat(grounding): store where a citation's text was not found`.

---

### Task 3: A bundle's citation can carry a mark

**Files:** modify `S/modules/grounding/adapters/transfer.py`, `S/modules/grounding/application/transfer.py`, `S/modules/grounding/ports.py` (the snapshot's `evidence`), `S/modules/sharing/ports.py` (`MapData.dump`). Test in `tests/server/test_bank_transfer.py`.

**Given by Task 2:** the table `evidence_marks(evidence_id, sha256)`. A citation reads "changed" while its file is at the mark's revision and no confirmation at that revision exists.

**Format.** An evidence line gets one optional field `"not_found_at": "<sha256>"`. It is written only when there is a mark, so that a bundle without marks keeps its exact bytes and an older Groundly can read it. The format number stays. `_Evidence` gets `not_found_at: Sha256 | None = None`.

**Dump.** `BankTransfer.dump(subject, folder, parts, marks=None)` and `MapData.dump` take `marks: Mapping[str, str] | None`, from an evidence row's `handle` (its key) to the revision at which its text wasn't found. For each row, the mark is `marks[handle]` if given, else the stored one. A key in `marks` that no row has is ignored. If the row's confirmation is at the mark's revision, write `"confirmation": null`: a confirmation there would make the citation current again. A confirmation at another revision stays. Nothing is stored in the dumped course.

**Load.** `_Writer.evidence` inserts a row into `evidence_marks` when the line has the field. `_load` refuses a line whose mark and confirmation name the same revision, with "a confirmation names the revision at which the text was not found". A mark that names neither the passage's revision nor the file's is accepted, because it has no effect.

- [ ] **Step 1: Write the failing tests** in `test_bank_transfer.py`:
  - `test_a_dump_without_marks_has_the_same_bytes`: compare with lines written out in the test, without the new field.
  - `test_a_given_mark_is_written_and_the_course_keeps_its_rows`: the line has the field, and every table of the dumped `subject.db` reads as before.
  - `test_a_mark_drops_only_the_confirmation_at_its_revision`.
  - `test_a_stored_mark_travels_without_being_given`: for dumps with and without `marks`.
  - `test_a_loaded_mark_makes_the_citation_changed`.
  - `test_a_mark_that_contradicts_a_confirmation_is_refused`, and a mark that is no sha256 is refused without quoting it.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/server/test_bank_transfer.py tests/server/test_import.py tests/server/test_export.py` and the checks.
- [ ] **Step 5: Commit** `feat(grounding): carry a citation's mark in a bundle`.

---

### Task 4: An export marks what its index doesn't hold, and counts what it can't keep

**Files:** modify `S/modules/grounding/application/citations.py`, `S/modules/grounding/application/transfer.py`, `S/modules/grounding/adapters/transfer.py`, `S/modules/grounding/ports.py`, `C/api.py`, `S/modules/sharing/{ports,domain,application}.py`, `S/container.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py` (`export`), `apps/cli/src/groundly_cli/app.py`, `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts` (generated). Test in `tests/server/test_citation_lookup.py`, `test_bank_transfer.py`, `test_export.py`, `tests/integration/test_export_http.py`, `test_import_http.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`.

**Given by Tasks 2 and 3:** `Wanted` has `key`, `current` and `own_page`. `MapData.dump(subject, folder, parts, marks)` takes `marks`, from a citation's key to the revision at which its text wasn't found.

**Lookup.** Two methods of `CitationLookup`, both only for current citations without a handle whose file is searchable in `index`. That is what `files` and `wanted` return, and it is exactly the files of a bundle. So a citation from a file the index failed to read is never looked up or marked.

- `missing(subject, index, known=frozenset(), check=lambda: None) -> Looked`, with `Looked(asked: frozenset[str], not_found: dict[str, str])`, both by citation key and `not_found` with the file's revision. It pages through `files` and `wanted` as `_look_up` does, skips the keys in `known`, and asks RAG for the rest with `current=True`. It stores nothing, calls `check` before each request, sends no request without a citation, and lets every error through. Share the request-building with `_look_up`.
- `complete(subject, index, asked) -> bool`: whether `asked` holds every such key. It reads only the database. Task 5 uses it.

`sharing/ports.py` gets a protocol `CitationMarks` with both, and `container.py` adds it to the `AnyOf[...]` that already provides `CitationLookup`.

**Export.** In `ExportBundleHandler._gather`, under the course's admission, after `_export_passages` and before `dump`: if both `index` and `map` are in `parts`, call `missing` and pass its `not_found` to `dump`. Otherwise pass nothing: stored marks still travel. If the lookup fails, the error goes up as it is. The existing `except BaseException` removes the staging folder, and the API already maps those errors.

**Two counts,** never added up, both on `MapCounts` with the default 0 and `compare=False`, like the fields `backup-restore` adds there:

- `marked`: how many rows `dump` wrote with a mark from `marks`. Counting what `missing` returned would be too high, because `--parts index,map` leaves out evidence that only questions cite. Stored marks don't count, because their citations weren't current.
- `unread`: how many rows `dump` wrote whose citation is current (`evidence_state`, with its mark) and whose file the course's active index failed to read: the outcome of that index at the file's present revision is `failed`. A waiting, skipped or missing file doesn't count. It needs neither RAG nor the part `index`. The snapshot gets a method `unread() -> Collection[str]` that returns the keys of such citations, and `_dump` counts the written rows among them.

Both go through `Exported` and `Prepared`, as `marked: int` and `unread: int`:

- `GET /api/subjects/{subject}/export` answers with the headers `X-Groundly-Marked` and `X-Groundly-Unread`. `client.export` returns a `NamedTuple` `ExportCounts(marked, unread)`, 0 for a missing header.
- `PreparedExport` gets the required fields `marked: int` and `unread: int`. The page reads them in Task 8.

**CLI.** After "wrote …", a line for each count that isn't 0. For `marked`:

`<n> citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again.`

With 1: `1 citation is marked as changed: this index doesn't hold its text. After an import, a question that rests only on it isn't drawn until an index holds the text again.` A question is drawn while any of its citations is current (`read_questions`), so "only" matters.

For `unread`: `<n> citations come from files this index could not read. Those files aren't in the bundle, so after an import the citations read as removed.` With 1: `1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed.`

- [ ] **Step 1: Write the failing tests.**
  - `test_citation_lookup.py::test_missing_names_only_current_citations_not_found`: of a found, a not found, an already changed and a marked citation, only the second is in `not_found`. One from a file the index failed to read is in neither field. A key in `known` isn't asked. More than 500 citations take two requests. The store gets no write.
  - `test_citation_lookup.py::test_complete_reads_only_the_database`: false once a citation appears that wasn't asked, and the fake RAG gets no request.
  - `test_export.py::test_an_export_marks_citations_its_index_does_not_hold`: `marked` is 1, and the exported course's rows are unchanged.
  - `test_bank_transfer.py::test_only_written_marks_are_counted`: with the parts `index,map` and one marked citation of a topic and one that only a question cites, `marked` is 1.
  - `test_bank_transfer.py::test_citations_from_files_that_could_not_be_read_are_counted_apart`: `unread` counts a current citation of a failed file, also one that is current through a confirmation. It doesn't count one of a waiting file, of a file the scan didn't find, of a file that failed only in another index, or one that is already changed. The same number comes without the part `index`, and `marked` doesn't include them.
  - `test_export.py::test_an_export_without_index_or_map_asks_nothing`.
  - `test_export.py::test_a_failed_lookup_fails_the_export_and_leaves_no_file`, for `RagFailed`, `RagUnavailable` and `IndexNotBuilt`: the error's cause is kept and no staging folder is left.
  - `test_export_http.py::test_both_counts_are_in_the_headers_and_in_a_prepared_bundle`, and `test_client.py`: the client returns both, and 0 without the headers.
  - `test_cli.py::test_export_says_both_counts`: each for 0 (no line), 1 and 3, and both together in two lines.
  - `test_import_http.py::test_an_unmarked_citation_without_its_text_is_still_refused`: take an export with a mark, delete the field from the line and correct the manifest's checksum. The import fails and no course is placed.
  - `test_import_http.py::test_a_bundle_from_before_marks_imports`.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the seven files, `tests/architecture/test_openapi_drift.py` and the checks. First regenerate the OpenAPI file and the types with `uv run --locked python tooling/export_openapi.py` and, in `apps/ui`, `bun run gen:api`.
- [ ] **Step 5: Commit** `feat(sharing): mark citations an exported index does not hold`.

---

### Task 5: A backup carries the same marks

Without this, a course switched to another engine could be backed up but not restored: a restore runs the same citation check as an import.

**Files:** modify `S/modules/sharing/backup.py`, `S/modules/sharing/domain.py` (`Indexed`, `read_note`), `S/container.py`. Test in `tests/server/test_backup.py` and `tests/integration/test_backup_core.py`, both from `backup-restore`.

`backup.py` came with `backup-restore`. The names below are from its branch: read the file first.

**Given by Tasks 3 and 4:** `dump(subject, folder, parts, marks)` takes `{citation key: revision}` and ignores a key it has no row for. `CitationMarks.missing(subject, index, known, check)` asks RAG about the current citations without a handle that aren't in `known`, and returns `Looked(asked, not_found)`. It raises if RAG fails. `CitationMarks.complete(subject, index, asked)` says, from the database alone, whether `asked` holds all of them.

`backup.py` already calls its missing files "marks". Call these `not_found`.

**The job never holds the course while RAG works.** The backup spec promises that answer checks and submitted tests aren't held up, and that removing a course waits a second at most for its backup to end. In `RunBackupJobHandler._run`, when the backup includes the index, also when it reuses the index files in the folder, and after `_export`:

1. With the course released, call `missing` with the keys asked so far, and add its answer to them.
2. Hold the course and read its rows with `_rows`, as today. That ends the job if the index was switched or the course was read again, so an answer never outlives its index.
3. Still holding it, ask `complete`. If it says no, a citation appeared meanwhile: release the course and go back to 1, which asks only for the new ones. If it says yes, `dump` with `not_found` and go on as today.

The lookup runs as a task beside `cmd.cancel`. On a cancel it is cancelled at once, also in the middle of a request, and the job ends as cancelled. RAG only reads for it, so nothing there has to be stopped. A failed lookup fails this course's backup with its cause, and the list in the folder stays the old one.

**"Unchanged".** The request handler decides without RAG whether a backup is needed, by comparing what it dumps with what the folder holds. So the job remembers what it didn't find: `Indexed` gets `not_found: Mapping[str, str] | None`, written into the note with the index. When `note.index.fingerprint == course.fingerprint`, the request handler passes it to its own `dump`. The fingerprint covers the active index, each file's revision and when it was indexed. A new citation changes the dump and so starts a job.

**A note from before this card** has no `not_found`. That reads as `None`, "not looked up", never as "nothing missing". The request handler then never answers "unchanged" for a course with searchable files: it starts a job, which looks the citations up and writes the field, also when the list stays equal. An empty mapping means "looked up, all found". So each old backup gets one job and can be restored after it.

**A faulty note.** Today one bad field makes `read_note` drop everything, and then the course's own backup asks as if another copy had written it. Read the index part apart from the lists: if anything in it doesn't fit, `index` is `None` and the lists stay. The next backup then writes the index again. Faulty lists still make the whole note unread. In `not_found`, a key must match the contracts' handle pattern and a value must be a sha256.

- [ ] **Step 1: Write the failing tests,** in `test_backup.py` unless named otherwise.
  - `test_backup_core.py::test_a_backup_of_a_switched_course_restores`: a course whose active index lacks a cited text. The restore succeeds, that citation reads `changed`, and every other reads as before.
  - `test_a_second_backup_of_it_is_unchanged`: no job, and the fake RAG got no request.
  - `test_a_course_is_free_while_its_citations_are_looked_up`: the fake RAG holds its answer. Meanwhile the course's admission is given within 1 s, and a check and a submitted test are answered. Repeat it for a backup that reuses its index.
  - `test_a_removal_ends_a_backup_that_looks_citations_up`: the fake RAG never answers. The removal goes through within a second.
  - `test_a_citation_stored_during_the_lookup_is_looked_up_too`: a second request asks only for the new one, and the backup holds its mark.
  - `test_an_index_changed_during_the_lookup_keeps_the_earlier_backup`: switched, and read again.
  - `test_a_new_citation_is_looked_up_although_the_index_is_reused`.
  - `test_a_failed_lookup_fails_the_backup_and_keeps_the_old_list`.
  - `test_a_backup_from_before_citation_marks_makes_one_job`: write a note without the field and a list without marks. One job runs, the backup then restores, and the next one is unchanged. Repeat it for a course where nothing is missing: one job, the list keeps its bytes, and the next is unchanged.
  - `test_a_faulty_index_note_keeps_the_lists`: a bad key, a bad revision, a list in place of the mapping, and a bad fingerprint. For each, the course's own backup isn't taken for another copy.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/server/test_backup.py`, `test_backup_format.py`, `test_backup_folder.py`, `test_backup_lane.py`, `test_restore.py`, `tests/integration/test_backup_core.py`, `test_backup_http.py`, `tests/security/test_backup_folder.py`, `test_backup_restore.py` and the checks.
- [ ] **Step 5: Commit** `feat(sharing): carry citation marks in a backup`.

---

### Task 6: Install one model by name

**Files:** modify `C/rag.py`, `C/api.py`, `R/app.py`, `R/models/store.py`, `S/infra/rag.py`, `S/infra/workers.py`, `S/modules/system/{application,ports}.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py` (`install_models`), `apps/cli/src/groundly_cli/app.py`, `apps/ui/openapi.json` and `apps/ui/src/lib/api/schema.d.ts` (generated). Test in `tests/rag/test_store.py`, `tests/rag/test_granite.py`, `tests/rag/test_mineru.py`, `tests/integration/test_models.py`, `tests/integration/test_index_presets.py`, `tests/server/test_system.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`, `tests/contracts/test_dtos.py`, `tests/bench/test_prepared.py`.

**Names.** A name is that of an engine that has a model and whose preset is **offered**, which means `Preset.offered` is true. The benchmark variable `GROUNDLY_RAG_ALL_PRESETS` doesn't change that: benchmarks fetch models themselves. In `create_app`, take the names from the merged presets before the unoffered ones are dropped. Only RAG knows them. `bge-m3`, the reranker and `docling` aren't names here, because installing without a name installs them.

**Until Task 11, no real engine is offered.** So the tests get one of their own: `create_app(extra_presets=[THROWAWAY_PRESET], extra_engines=[replace(THROWAWAY, model="throwaway")])` with `THROWAWAY_MODEL` in the store, as `test_no_request_fetches_an_optional_model` and `optional_model_core` already do. `THROWAWAY_PRESET` is offered. An engine that isn't offered is the same with `replace(THROWAWAY_PRESET, offered=False)`.

**Contracts.**
- `RagInstallRequest.purpose` gets the value `"model"`, and the request a field `model: str | None = None` (1 to 100 characters). A validator requires `model` exactly when the purpose is `"model"`.
- `InstallModelsBody(name: str | None = None)` with the same bounds replaces `Empty` on `POST /api/models/install`. `{}` stays valid.
- `ModelInfo.state` gets the value `"optional"`.

**RAG** (`_install`). For the purpose `"model"`, before anything is downloaded:

1. A name that isn't one, which includes an engine that isn't offered: 422, "there is no optional model `<name>` — use one of: granite", with the offered names. If none is offered: "there is no optional model `<name>` — this Groundly offers none". The answer never says that an unoffered engine exists.
2. `engine.cannot_run()` gives a cause: 409 with that cause. It already checks the platform first, then the extra.
3. Otherwise `ensure([engine.model])`, counted as an active install like the others. An installed model downloads nothing.

**List.** `listing()` takes the names to leave out, and `R/app.py` gives it the models of engines that aren't offered, installed or not. An offered one that isn't installed is `optional`, with its total download size, and `downloading` while it is fetched.

**Cause.** `ModelMissing` keeps its text, "Granite's model isn't installed", because the store doesn't know what is offered. `R/app.py` adds " — run `groundly models install granite`" in the two places that raise or catch it for an engine, `_refuse_unbuildable` and `_prepare`, but only if the preset is offered and the model is simply not installed, not damaged. `ModelMissing` gets an attribute for its reason, so that this isn't read from the text. Pin in a test that each engine's `model`, where it has one, equals the engine's name.

**Core.** `ModelAdmin.install(name: str | None = None)` and `InstallModels(name: str | None = None)`. `infra/rag.py` turns 422 into `UnknownModel(ValueError)` and 409 into `ModelRefused(RagFailed)`, both new in `infra/workers.py` with the service's message, and every other failure into `RagFailed` as today. `hosts/api.py` maps them to 422 and 409. In `_STATUS`, `ModelRefused` goes before `RagFailed`, because the first match wins.

**CLI.** `groundly models install [NAME]`:
- Without a name: as today, but "all models are installed" ignores models in the state `optional`.
- With a name: always ask Core, also if the list shows that name as installed. Only Core knows which names are offered, and `bge-m3` or `docling` must be refused here although they are installed. Show progress lines only for that model, and end with "`<name>` is installed". A refusal is printed and exits 1.
- `groundly models` prints an optional model as `optional     <size> to download`.
- `groundly models uninstall`: `missing` and `optional` both count as not installed. The question ends "The next index or search will download the required models again; an optional model has to be installed again by name." The last line: "deleted <size> — the next index or search downloads the required models again. Install an optional model again with `groundly models install <name>`".

- [ ] **Step 1: Write the failing tests.**
  - `test_store.py`: `test_an_optional_model_is_listed_only_once_installed` becomes `test_an_optional_model_is_listed_as_optional_until_installed`. Add the state while it downloads, and a name left out. The message stays.
  - `test_models.py::test_a_name_installs_only_that_model`: the stub fetcher's recorded calls name one model.
  - `test_models.py::test_a_refused_name_downloads_nothing`: an unknown name, `docling`, an engine that isn't offered, a wrong platform, a missing extra. The first three get the same answer but for the name, and it lists the offered one. The same without any offered engine. For each: the status, the message, no recorded fetch, and `models/` unchanged.
  - `test_models.py::test_the_model_of_an_unoffered_engine_is_never_listed`: installed and not installed, also with `all_presets=True`.
  - `test_models.py::test_no_request_fetches_an_optional_model` stays, with the optional model now listed and the CLI still saying "all models are installed".
  - `test_index_presets.py`: the two pinned causes end with the command (`test_a_job_is_refused_before_anything_changes`, and `test_a_model_removed_after_the_check_names_no_command`, which becomes `…_names_the_command`). With an engine that isn't offered and `all_presets=True`, the cause names no command. Add `test_a_job_works_after_the_named_install`: the job fails with the cause and changes nothing, the model is installed by name, and the same request then succeeds (item 23).
  - `test_prepared.py` near line 266: the cause with the command is still sorted as `computer`. The pinned cause in `test_mineru.py` near line 480 stays, because MinerU isn't offered yet.
  - Existing assertions that change with the uninstall text: in `tests/integration/test_models.py`, `test_install_then_list_then_uninstall` (line 105) expects "the next index or search downloads the required models again". In `tests/cli/test_cli.py`, `test_uninstall_asks_and_minus_y_does_not` (lines 850 and 859) expects the last line "deleted 2.8 GB — the next index or search downloads the required models again. Install an optional model again with `groundly models install <name>`".
  - Existing fakes of `install_models` in `test_cli.py` (five) and of `install` in `test_system.py` take `name=None`. The pinned request bodies in `test_client.py` (`{}`) and `tests/contracts/test_http_rag.py` (`{"purpose":"index"}`, `{"purpose":"all"}`) don't change: the client and `S/infra/rag.py` leave an absent name out.
  - In the new tests on RAG's answers and lists, pass the presets `granite` and `mineru` with `offered=False` in `extra_presets`, which replaces a built-in preset of the same name. Then Task 11 doesn't change what they expect.
  - `test_cli.py`: one test for each line of the CLI list above, and `test_an_installed_required_model_is_still_refused_by_name`: `bge-m3` and `docling` are listed as installed, the command asks Core, prints its refusal and exits 1.
  - `test_system.py`, `test_client.py`, `test_dtos.py`: the name is passed on, an unknown one is 422, a refused one 409, and the validator holds.
- [ ] **Step 2:** Run them and see them fail.
- [ ] **Step 3:** Implement. Regenerate with `uv run --locked python tooling/export_openapi.py` and, in `apps/ui`, `bun run gen:api`. Then `bun run build` there, and check that `git status` shows nothing under `S/static/`. Only generated types change here, and they don't reach the build.
- [ ] **Step 4:** Run the named files, `tests/contracts/test_http_rag.py`, `tests/architecture/test_openapi_drift.py` and the checks. Run `tests/rag/test_mineru.py` with `--extra research`.
- [ ] **Step 5: Commit** `feat(models): install an engine's model by name`.

---

### Task 7: The whole path, with a made-up engine

Items 24 to 28, without the page, on the real RAG application with stub models. `tests/presets.py` has an engine `THROWAWAY`, and `tests/rag/engine_worker.py` is its reader.

**Files:** create `tests/integration/test_engine_choice.py`. Modify product code only to fix what a test finds.

**Setup.** One course with a PDF, a note, a map, questions and one taken test, built on `default`. A second preset `throwaway` with the engine, which reads the PDF with other words, so that the citations of the PDF aren't in its index and those of the note are. A second PDF of two pages is named `error-2.pdf`: Docling reads it, and the engine's reader fails on its second page, so `throwaway` holds nothing of it. The map and the questions cite it too.

- [ ] **Step 1: Write the tests.**
  - `test_switching_to_an_engine_and_back_changes_nothing`: build `throwaway`, switch, switch back. Map, questions, attempts and citations read the same at the start and the end. While `throwaway` is active, each PDF citation is current without a handle, its link (`/s/<subject>/materials/…`) answers 200, and a question that rests on it is drawn.
  - `test_a_course_on_an_engine_round_trips`: with `throwaway` active, export and import under another name. `marked` equals the number of citations of the first PDF, and `unread` the number of those of `error-2.pdf`, which RAG is never asked about. In the import the former read `changed` and the latter `removed`, all with the same text, and every citation of the note as before. Both gates accept a passage that the new index holds. The exported course's `subject.db` rows are unchanged.
  - `test_a_run_that_holds_a_marked_text_makes_it_current`: on the imported course, build `default` from its copied files. The marked citations it holds become current, and their questions are drawn again.
  - `test_a_second_round_trip_keeps_the_marks`.
  - `test_a_bundle_of_an_engine_that_cannot_run_here`: import into a second RAG whose engine's `cannot_run` gives a cause. The import, a search and both gates work. An index job fails with the cause, and the index's files, outcomes and material rows are unchanged.
- [ ] **Step 2:** Run `uv run --locked pytest tests/integration/test_engine_choice.py tests/integration/test_index_switch.py tests/integration/test_citations_by_text.py`. Fix what fails in the code of Tasks 2 to 5, in a commit of its own.
- [ ] **Step 3: Commit** `test: engines that read one file differently, from index to import`.

---

### Task 8: Share says both counts

**UI:** yes

**Surfaces:** browser

**Files:** modify `apps/ui/src/lib/course/ShareDialog.svelte` and the built page under `S/static/`. Test in `tests/browser/test_sharing.py`.

**Given by Task 4:** the answer of `POST /api/subjects/{subject}/export` has `marked` and `unread`. `marked` counts citations whose text the bundled index doesn't hold, and `unread` those from files that index couldn't read. The generated types have both.

**What changes.** When the download starts, the status line says "Your browser is downloading notes.groundly." as today. Below it, in the same `role="status"` element so that a screen reader says it too, comes one sentence for each count that isn't 0, in the words of `groundly export`:

- `<n> citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again.` With 1: `1 citation is marked as changed: this index doesn't hold its text. After an import, a question that rests only on it isn't drawn until an index holds the text again.`
- `<n> citations come from files this index could not read. Those files aren't in the bundle, so after an import the citations read as removed.` With 1: `1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed.`

With both at 0, the line reads exactly as today. Keep the counts with the file name in one state, so that `leave()`, a new press and a late reply clear or ignore them together. Use the text style the dialog has. Nothing else on the page changes.

- [ ] **Step 1: Write the failing tests** in `test_sharing.py`. Play Core's answer with `page.route`, as the tests there do, and put the two numbers into a real reply, so that the download still works.
  - `test_share_says_what_an_import_will_not_keep`: for (0, 0), (1, 0), (0, 1) and (3, 2), the exact text of the status line.
  - `test_closing_share_forgets_both_counts`: open it again, and the line is empty. A second download with 0 and 0 shows only the file.
  - `test_both_counts_fit_a_phone`: the page isn't wider than the window, and both sentences can be scrolled into view.
  - `test_share_counts_a_file_that_failed`: no played answer. In a mapped course of two files, the cited file's outcome in the active index is set to `failed` in `subject.db`. Share then says one citation comes from such a file.
- [ ] **Step 2:** Run them and see them fail. Implement. In `apps/ui`, run `bun run build`, and commit the changed files under `S/static/` with the source.
- [ ] **Step 3:** Run `uv run --locked pytest tests/browser/test_sharing.py -q` and the checks. No test of that file is marked `critical`; CI runs the marked ones in Firefox and WebKit, because `apps/ui` changes.
- [ ] **Step 4: Look at the running page.** Start Groundly in a temporary home on a free port with a small generated course, as in Global Constraints. Share it, in light and dark, at 1280 and at 375 pixels, with both sentences shown (play the answer in the browser). Check that nothing is cut off and that the dialog scrolls. Stop it and delete the home.
- [ ] **Step 5: Commit** `feat(ui): say in Share which citations an import will not keep`.

---

### Task 9: How many of `default`'s passages each engine's index holds

Item 30. It has no limit.

**Files:** create `bench/retrieval/engines_citations.py`. Modify `bench/retrieval/citations.py`. Test in `tests/bench/test_citation_survival.py`.

- `survival(held, other, suffixes=None)`: with `suffixes`, count only files whose suffix is in it. The existing call doesn't change.
- `python -m bench.retrieval.engines_citations --default HOME --other PRESET=HOME [--other …]` takes saved homes. It copies each `index.db` of `apd` and `passc` (`subjects/<course>/representations/<preset>/`, with a `-wal` file if there is one) into a temporary folder, because a saved home is never opened in place. It checks each home with `bench.prepared._check` first.
- It counts the files whose suffix is in RAG's `PAGED_SUFFIXES` and writes, for each engine and course: passages of `default`, found, with a handle, identical, and how many passages belong to files that the engine's index doesn't hold. Counts only, no name and no text, to the screen and to `bench/results/`.

- [ ] **Step 1: Write the failing tests:** `test_survival_counts_only_the_given_suffixes`, `test_passages_of_a_missing_file_are_counted_apart`, `test_a_saved_home_is_not_changed` (every file's name, size and time is the same) and `test_the_report_names_no_file`.
- [ ] **Step 2:** Implement, run `tests/bench/test_citation_survival.py` and the checks, and commit `bench: count citations that survive another engine`.
- [ ] **Step 3:** Run it on Task 1's three homes and keep the result for Task 12.

---

### Task 10: The gates on the final code, and ten pages for Paul

**Files:** none in the repository.

- [ ] **Step 1:** The tree is clean and holds Tasks 2 to 9. Take `origin/main` in first if it moved. Then run `uv sync --locked --all-packages --extra research`: a plain sync in an earlier task removes MinerU, and `uv run --locked` alone doesn't update what only the extra brings. Read a preset again, as in Task 1, if either holds:
  - `bench.prepared._check` refuses its home, because the reading code changed;
  - the locked version of a package that reads for it, or its model's revision, changed since the `commit` in its home's `prepared.json`. `_check` compares only source files, so look yourself: `git diff <commit> HEAD -- uv.lock services/rag/src/groundly_rag/models/catalog.py services/rag/src/groundly_rag/pins.py`. `docling` and its models count for all three presets, because Docling reads every file that isn't a PDF or an image; `mlx-vlm` for `granite` and `mineru`; `mineru-vl-utils` for `mineru`.

  Before a new reading, delete that preset's home, `<preset>-engine-choice` in the folder `H` of Task 1, and no other: `open_home` reuses or refuses a folder that isn't empty, so the reading wouldn't start.

  After a new reading, or after a change to how passages are split, two results are old:
  - **Item 30's counts.** Run Task 9, Step 3 again on current indexes. A new reading saves a home with a current index. After a change to splitting alone, a saved home isn't enough: its `index.db` keeps the old splitting, because a benchmark builds the new index only in its own copy. So for each of the three presets, copy the saved home to a folder under `bench/results/`, delete `subjects/*/representations` in the copy, and index both courses again with that preset, as `open_home` in `bench/prepared.py` does. That uses the saved extractions, and only files that failed are read again. Stop Groundly, run the step on the three copies, which keep their `prepared.json`, and delete them.
  - **The times,** only after a new reading. The help (Task 11) and the baseline (Task 12) take them from the new one.
- [ ] **Step 2:** For **both** engines, also one that failed in Task 1, run `bench.topic_gate` and `bench.question_gate` with `--preset <engine> --home /Users/paulhondola/Developer/groundly/bench/results/homes/<engine>-engine-choice`. Run both on `default` too, with its home. Note the counts, the longest wait and the commit. An engine that fails isn't offered, and Steps 3 to 5 and Task 11 skip it. If none is left, **stop** and tell Paul through the coordinator.
- [ ] **Step 3:** Prepare the pages. For each engine left, write a script outside the repository that:
  - works on copies of the two `index.db` files in a temporary folder;
  - takes every PDF or image file of `apd` that both indexes hold, and each page that either index has text for. It joins each index's passages of that page; a page that one index lacks counts as empty text there, so that a page the engine read as nothing isn't hidden;
  - ranks the pages by `difflib.SequenceMatcher` over the two lists of words, lowest first, and takes the first ten;
  - writes one HTML file under the main checkout's `bench/results/engine-choice/`: for each page its picture, Docling's text and the engine's text side by side. Every text is escaped. No network address and no script is in the file.
- [ ] **Step 4:** Open the file once and check that all pictures and texts show. It stays on this Mac.
- [ ] **Step 5: Stop and ask Paul through the coordinator,** once for each engine: "Is the text that <engine> read good enough to study from?", with the file's path and the gate results. Wait for the answer. After a no, that engine isn't offered, and Task 12 records it.

**Done when:** both engines have gate results on the final code, and each one that passed has Paul's answer.

---

### Task 11: Offer each engine that passed

Only for an engine that passed both gates in Task 10 **and** got Paul's yes. If there is none, do only Step 4 and tell the coordinator.

**Files:** create `apps/cli/src/groundly_cli/index_help.py`. Modify `apps/cli/src/groundly_cli/app.py` and `R/presets.py`. Test in `tests/cli/test_cli.py`, `tests/rag/test_presets.py`, `tests/rag/test_granite.py`, `tests/rag/test_mineru.py`, `tests/integration/test_index_presets.py`, `tests/integration/test_semantic_index.py`, `tests/integration/test_models.py`.

- [ ] **Step 1: Move the help.** `index_help.py` holds one constant, `INDEX_HELP`, the present help of `--index`, and `app.py` uses it. In `test_a_third_engine_is_built_and_searched_through_core`, the search for engine names skips exactly this file. Commit `refactor(cli): keep the help of --index in one place`.
- [ ] **Step 2: For each engine, in a commit of its own,** write the failing tests, then remove its `offered=False` and add its sentences to `INDEX_HELP`.

  The help says, with Groundly's words for a student:
  1. what it is: "`granite` reads PDFs and images with the Granite model";
  2. how much longer the first reading took than the standard one, as a range over `apd` and `passc`, from the latest readings of `<engine>` and `default` (`first` in each home's `prepared.json`): Task 1's, or a later one. Earlier measurements gave 6 to 11 times for Granite and 22 to 28 times for MinerU;
  3. the accuracy on pictures of pages, each next to Docling's, from the baseline: Granite 0.89 in English and 0.85 in Romanian, MinerU 0.93 and 0.96, Docling 0.97 and 0.94. It says with them that they come from clean pages and don't hold for bad scans, photos or handwriting, and that the makers of neither model list Romanian among its languages;
  4. that the standard index copies the text of a digital PDF, where this engine reads a picture of it and can get a word wrong;
  5. the command for its model: `groundly models install granite`. For MinerU also that it needs `groundly[research]`.

  Tests:
  - `test_cli.py::test_the_help_of_index_states_each_offered_engines_cost`: for every offered preset whose engine isn't Docling, the help names it, its two accuracy figures, its time and its command. It says that the figures don't hold for bad scans, photos or handwriting, and that Romanian isn't a language the model's makers list. It names no engine that isn't offered.
  - `test_models.py` in `tests/integration`: `groundly models install granite` is now a known name. It isn't downloaded in a test.

  Existing assertions that change. `<list>` is `default, fixed` and then the engines offered so far, in the order of `PRESETS`: `default, fixed, granite`, then `default, fixed, granite, mineru`, or `default, fixed, mineru` if only MinerU is offered. Line numbers are those before `backup-restore`. Search again with `grep -rn "default, fixed" tests`.

  | Test | New value |
  | --- | --- |
  | `tests/integration/test_models.py::test_install_then_list_then_uninstall` | Both line counts are 3 plus the number of offered engines. The three required models are `missing`, then `installed`, then `missing` again. Each offered engine's line says `optional` all three times. |
  | `test_models.py::test_ctrl_c_leaves_the_download_running` | It waits until `bge-m3`, `bge-reranker-v2-m3` and `docling` are installed, not every listed model. |
  | `tests/integration/test_index_presets.py`, line 213 | "… use one of: `<list>`, by-line" |
  | `test_index_presets.py`, line 557 | "the preset `by-line` isn't offered — use one of: `<list>`" |
  | `tests/integration/test_semantic_index.py`, lines 89 and 95 | both end "use one of: `<list>`" |
  | `tests/rag/test_presets.py::test_the_presets_are_pinned` | `offered` is `True` for the engine |
  | `test_presets.py::test_the_list_holds_only_offered_presets` | The first list also holds the engine's name and title. The second, with every preset, stays the same: name its entries once, not `*offered` and the engine again. |
  | `test_presets.py::test_an_unoffered_preset_is_refused`, line 279 | "use one of: `<list>`", for both names |
  | `tests/rag/test_granite.py::test_granites_preset_is_not_offered` and `test_a_job_on_granite_is_refused_as_not_offered`, line 410 | If Granite is offered: `offered` is `True`, and the job without the model is refused with "Granite's model isn't installed — run `groundly models install granite`" (with `cannot_run` giving no cause, as CI has no GPU). If only MinerU is offered: still refused as not offered, with "use one of: default, fixed, mineru". |
  | `tests/rag/test_mineru.py::test_minerus_preset_is_not_offered`, line 493 | The same for MinerU and its command. If only Granite is offered: still refused as not offered, with "use one of: default, fixed, granite". |
  | `test_mineru.py::test_a_job_is_refused_with_the_first_cause`, line 480 | If MinerU is offered: "MinerU's model isn't installed — run `groundly models install mineru`" |

  So `test_granite.py` and `test_mineru.py` both change in each engine's commit, also for an engine that stays unoffered.
- [ ] **Step 3:** Run the seven files (MinerU's with `--extra research`), `tests/architecture/test_openapi_drift.py`, the test that pins the MCP tools, and the checks. Check that `S/static/` is unchanged.
  The commits are `feat(rag): offer granite` and `feat(rag): offer mineru`.
- [ ] **Step 4:** This is the last code task. In `tests/integration`, run the files this card touches: `test_engine_choice.py`, `test_models.py`, `test_index_presets.py`, `test_semantic_index.py`, `test_index_switch.py`, `test_citations_by_text.py`, `test_export_http.py`, `test_import_http.py`, `test_backup_core.py` and `test_backup_http.py`. CI runs the rest. Fix what fails in a commit of its own.

---

### Task 12: Rule, baseline and documents

**Files:** modify `.claude/rules/grounding-and-privacy.md`, `.claude/rules/architecture.md`, `docs/v2/baseline.md`, `docs/v2/engine-costs.md`, `docs/v2/architecture-map.md`, `docs/development.md`, `docs/v2/parity.md`, `README.md`. No spec.

- [ ] **Step 1: The rules** (item 34). Under Evidence in `grounding-and-privacy.md`, add: a citation stays valid at the revision it was taken from, also when another engine reads the file differently; an export and a backup mark a current citation whose file is in the included index but whose text that index doesn't hold, and after an import it isn't current until a completed run or the lookup before a switch finds the text. In `architecture.md`, "never by `groundly models install` or an index job" becomes "never by `groundly models install` without a name or by an index job". Only if MinerU is offered, "adds research-only adapters (MinerU)" becomes "adds MinerU". Change nothing else in either file.
- [ ] **Step 2: The baseline.** A section `engine-choice`: machine, commit, both gates for each engine and for `default` beside their limits, the times of each preset's latest reading, item 30's counts from the latest run, and for an engine that isn't offered, why. Correct "The gates on `mineru` belong to `engine-choice` and were not run."
- [ ] **Step 3: `engine-costs.md`.** Fill the three rows from `git show --numstat`: citations (Tasks 2 to 5, and the page in Task 8), installing by name (Task 6), and offering, for each engine (Task 11). Add their tests to the last row, and remove the sentence that says rows are open.
- [ ] **Step 4: The rest.** `architecture-map.md`: the row and the card that describe offering engines. `parity.md`: the rows of `groundly models` and `models install`. `docs/development.md` line 75: which engines are offered. `README.md`: for each offered engine, how to install its model and build an index, next to the line about `--index fixed`.
- [ ] **Step 5:** Run `uv run --locked pytest tests/architecture -m "not slow" -q` and commit `docs: record what choosing an engine costs`.

---

### Task 13: Check it for real

On a built Groundly, on `apd` as item 24 demands, before the review.

**Files:** none. Don't set `GROUNDLY_RAG_ALL_PRESETS`: this also proves the offer. Use Granite if it is offered, else MinerU (install with `--extra research`). If no engine is offered, set the variable, copy Granite's model from the benchmark's cache in place of installing it, check in Step 1 that `granite` is refused as unknown, and say so in the report.

Use a temporary home and a free port, `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on every command, and `groundly status` before and after as in Global Constraints. Copy the three required models from the benchmark's cache into the home, not the engine's.

- [ ] **Step 1: Models.** On an empty home with a small generated course:
  - `groundly models` shows the engine as optional. `groundly models install nonsense` is refused with the offered names, so is `docling`, and `models/` is unchanged.
  - `groundly index <course> <folder> --index granite` fails with the command. `groundly indexes <course>` shows no new index.
  - `groundly models install granite` downloads only that model (about 0.6 GB; MinerU 2.3 GB). The same index command then succeeds.
- [ ] **Step 2: Switch on `apd`.** Copy the saved home `default-engine-choice` to a temporary home, never working in the saved one. Add the engine's extraction cache of `apd` from the engine's saved home, so that the index builds without reading again, except for files that failed. Add the three required models, start Groundly and install the engine's model by name. Send the reference map and questions with the helpers of `bench/topic_gate.py` and `bench/question_gate.py`, and take one test over the API. Save the map, questions, attempts and citations that the API returns. Build the engine's index, switch to it, and check **every** citation without a handle in the new index over the API:
  - it is current;
  - its link, `/s/<course>/materials/<source>/<path>`, answers 200 with the file. Groundly links only PDFs, so count citations of images apart: they have no link, before a switch as after it;
  - each question that rests on it is drawn by `GET /api/subjects/<course>/test` for its topic, with the longest test. A topic with more questions than that needs submitted tests to reach the rest: do that on a copy of the home, so that the course's own tests stay as they are.

  Report how many citations have no handle, and how many passed each check; the numbers must be equal, apart from images for the link (for questions, drawn of all that rest on one). Switch back and compare: everything equals what was saved.
- [ ] **Step 3: Bundle.** Switch to the engine again. Export with `groundly export`. It says how many citations it marked and, apart from those, how many come from files the engine failed on. Compare both with what the API says of the course. If no cited file failed, add a generated PDF that the engine can't read and that a topic cites, or report that the second count was 0 and is covered by Task 7. Share the same course on the page: it says the same two numbers beside the file name. Import the bundle under another name: the first number of citations read "changed", the second "removed", and the others as before. A search and both gates answer. Index the import with `default`: the marked ones become current. Export and import once more.
- [ ] **Step 4: Backup.** Back up the course into a temporary folder and restore it into another home. It succeeds with the same citations. A second backup says the course is unchanged. While the first one looks citations up, answer a question on the page: it is checked within a second.
- [ ] **Step 5: The page.** Open the address in a browser: the course, its map, a test and Material with both indexes show as before.
- [ ] **Step 6:** `groundly models uninstall -y` shows the new message. Stop the server, check that it is gone, and delete the temporary homes, the bundle and the backup.
- [ ] **Step 7:** Fix what failed, with a test, in a commit of its own. Report counts only, no course text and no file names.

**Run both gates again** for both engines (Task 10, Step 2) and correct the baseline after any later change to code that reads, splits, embeds, stores or searches passages, or to the gates. That covers a fix, a review's included, and a merge from `main`. After a merge from `main`, run `uv sync --locked --all-packages --extra research` before any gate or reading. If the change touched how an engine or Docling reads (`bench.prepared._check` refuses the home, or a locked version or a model's revision changed, as Task 10, Step 1 says), delete only that preset's `<preset>-engine-choice` home, read it again as in Task 1, prepare the ten pages again and ask Paul again. After a new reading or a change to splitting, also run Task 9, Step 3 again on current indexes, as Task 10, Step 1 says, and correct the counts in the baseline. After a new reading, correct the times in the baseline, in the help of `--index` and in its test. An engine that then fails, or gets a no, isn't offered any more.

**After the last merge from `main` and the last review fix, right before the merge:** the coordinator has an agent delete the prepared homes and `bench/results/engine-choice/`. Not earlier, because a merge from `main` can need them again. That covers the homes this plan made and the older ones in `bench/results/homes/` (`default`, `default-mineru-engine`, `granite`, `mineru`). Look at the folder first and delete only these. Files with results stay.

## Where each item is done

| Item | Task and check |
| --- | --- |
| 21 | 1 and 10: both gates on both engines, before Task 11's commits |
| 22, 23 | 6: `test_models.py`, `test_index_presets.py`; 13, Step 1 |
| 24 | 7: `test_switching_to_an_engine_and_back_changes_nothing`; 13, Step 2 on `apd`, every citation without a handle |
| 25 | 4, 7 (`test_a_course_on_an_engine_round_trips`) and 8; 13, Step 3 |
| 26 | 7: the run that clears a mark, the second round trip |
| 27 | 4: unmarked refused, older bundle imports, failed lookup |
| 28 | 7: `test_a_bundle_of_an_engine_that_cannot_run_here` |
| 29 | 2: `test_subject_db.py` over every earlier version |
| 30 | 9, recorded in 12 |
| 31 | 11: `test_the_help_of_index_states_each_offered_engines_cost` |
| 32 | 4 and 6: drift test; 8: the page and its build; 6 and 11: unchanged `S/static/`; 11: pinned MCP tools |
| 34 | 12, Step 1 |
| 42 | 10, Step 5, before Task 11 |

Items 35 to 37 go into the card's `later` issue when the PR opens.
