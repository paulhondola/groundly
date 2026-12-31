# `replace-safety` — Owned set-asides and IDs tied to their course: Implementation Plan

> **For agentic workers:** steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time, test first. Each task stands alone; read **Global Constraints** and **Decisions** before any of them.

**Goal:** Whatever a replace sets aside goes back only to the course it came from, and an ID an agent read from an earlier course can never act on the present one.

**Architecture:** `FileRegistry` moves an old course or an old copy into its own folder under `transfers/` with an owner file, and `recover` decides by owner instead of by name. MCP IDs become `CourseId` texts, a number and a tag worked out from the course's marker. The gates check the tag before the work and again in the transaction that stores the result, a removal of questions checks it in its transaction, and a review while it holds the course.

**Tech Stack:** Python ≥3.11, FastAPI, FastMCP, Mediary, SQLAlchemy Core on SQLite, Pydantic, pytest. No new dependency and no database version change.

**Spec:** [Backup and sharing design](../specs/2026-12-26-v2-backup-and-sharing-design.md), the section "Replaced courses": Must items 8 to 14

**Card:** replace-safety, #120

**Rule files changed:** `.claude/rules/grounding-and-privacy.md`

**Shared code:** `tests/fake_agent.py` `FakeAgent._call` and the module's docstring, `tooling/real_run.py` `Core.prepare` (that card keeps `run` callable with its three arguments) and `tests/integration/test_runs.py`, where it adds a run of each flow that uses the tools' IDs, with `codex-runs`; whichever lands second takes `main` in and adapts its own change

**Lands after:** none

**Approved runs:** Task 7: one map, one set of questions and one graded test with the real Claude, at most 2 runs each, 6 in all, 3 needed. No other task starts a live agent. The runs use Paul's Claude account, so approving this plan approves them.

**Removed guards and accepted limits:**

- **Guard:** `files.py` `_replace_finished`: "the course at the name came from an import" proves that a replace finished. Task 1 stops using it for new set-asides. Instead, the course at the name must record the marker of the course it replaced. The old check stays for what an earlier Groundly set aside without an owner.
- **Guard:** `files.py` `place` and `_clear_set_aside` delete set-aside copies by the course's name. Task 2 stops that for new set-asides. Instead, the owner file must name this course by its marker. Entries without an owner are treated as before.
- **Guard:** `TopicChanged(replaced=True)`, the refusal of questions checked against a replaced course. Task 4 removes the parameter. Instead, `OutdatedId` refuses at the same places, and also inside the write transaction. `MapChanged(replaced=True)` stays for a map without any ID.
- **Limit:** two courses of one name have the same tag about once in 1,048,576 (32⁴). An old ID would then be accepted. The spec accepts this.
- **Limit:** an agent that still holds a plain number from before this change is refused once and has to read the course again.
- **Limit:** an earlier Groundly started on this home afterwards reports a manifest with `replaced` as invalid, and its start deletes the new set-aside folders. Downgrading isn't supported.
- **Limit:** a kept course uses disk space until its name is free. If several courses wait for one name, the most recently set aside comes back first, by this computer's clock.
- **Limit:** a set-aside course whose owner file can't be read stays until someone repairs or deletes it by hand. As long as it is there, set-aside copies of any name whose course is nowhere stay too, because it could be theirs.

**Paul's part:** approve the runs above. The spec leaves no check to a person for this card.

## Global Constraints

- Work from the repository root on `feat/replace-safety`. "Item N" is the spec's numbered acceptance item. `S/` is `apps/server/src/groundly_server/`, `C/` is `packages/contracts/src/groundly_contracts/`.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`.
- Never open, read or write `~/.groundly`. Never stop a server or process you did not start. Checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Edit neither the component spec nor the architecture spec (its text already describes the tagged IDs). The only rule file you may edit is `.claude/rules/grounding-and-privacy.md`, in Task 6.
- No schema or version of `subject.db`, `progress.db` or `jobs.db` changes. HTTP routes, their DTOs, the OpenAPI document and `apps/ui` don't change.
- Logs and spans never hold a course's text, names or paths. In the registry, log through the existing `_log(what, error)`, which writes the error's type only.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- `domain` imports no other layer and no framework. A module reaches another only through its package API. Hosts send messages; they touch no store.
- Keep the names of tests that `docs/v2/parity.md` lists, or update its row in the same commit.
- If `tests/architecture/test_ci_table.py` fails on a new path, extend `tooling/ci_jobs.py` as it says.
- Each task ends green on the tests it names and on `uv run --locked --all-packages ruff check src apps packages services tests bench tooling`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- One commit per task, with a clear message and no Co-Authored-By line. Never amend, and never use a bare `git stash`.
- Later, not here: item 55 (docstrings about a failed put-back). It goes into the card's `later` issue when the PR opens.

## Decisions

- **Layout:** `transfers/set-aside-<uuid>/` holds `owner.json` and the moved folder under a fixed name, `course` or `copy`. A fixed name keeps long course and source names out of the path.
- **The owner is written before the rename.** A cut can therefore leave a set-aside folder without a payload, which is garbage, but never a payload without an owner.
- **The marker** is `created_at` in `subject.db`. A course without a readable `subject.db` (linked but never indexed, or a bundle with materials only) uses its manifest's `created_at`; the spec doesn't cover this case. A present course is the owner if the recorded marker equals either of its two times, so a database that appears later doesn't break the match.
- **Reading a marker never uses `mode=ro`.** On a WAL database that leaves `-shm` and `-wal` files behind. Use `sqlite_engine(path, existing=True)` and dispose of it before any rename.
- **Doubt keeps.** An unreadable owner or manifest never leads to the deletion of a course or a copy. A set-aside folder without either holds nothing and is deleted.
- **`remove`** deletes the removed course's own set-aside copies, and also the course that it records as replaced, with that course's copies. Paul decided this on 31 December 2026. The spec on `main` says so since [PR 196](https://github.com/paulhondola/groundly/pull/196), in "Replaced courses" and item 9. The leftover goes **before** the name becomes free, so no stop in between lets the next start put the replaced course back. Any other earlier course of the name stays.
- **A set-aside copy whose course is nowhere** is deleted when the name is free, as today, but only if no set-aside course of that name is left and none whose owner can't be read. Such a course could be the copy's.
- **`CourseId` lives in `packages/contracts`,** because the relay, benchmarks, tooling and tests need it too, and no module's `domain` may import another module.
- **Tag:** the first four characters of the lowercase base32 of `sha256(marker)`, alphabet `a-z2-7`.
- **A wrong or malformed ID is a tool error,** never a new rejection reason.
- **MCP parameters are plain `str`.** Pydantic then refuses a bare number, and the relay's offline tools keep the same schema as Core's.
- **The MCP host sends no additional message.** A message outside the run scope's list would end a page run. Typed IDs travel in the messages that exist.
- **Marker and map come from one read.** `BankStore.overview(subject)` returns both from one transaction. A marker read separately could belong to another course.

## Coverage

| Item | Tasks |
| --- | --- |
| 8 | 1 (courses), 2 (copies) |
| 9 | 2 |
| 10 | 4 (`topic`, `submit_tree`, `submit_questions`), 5 (`remove_questions`, `review_answers`) |
| 11 | 4, 5, 7 |
| 12 | 6 |
| 13 | 7 |
| 14 | 6 |
| "One function decides whether a name is taken" | 3 |

The rows of the spec's table. "Cut" means a stop between two renames, "failed" means a rename that raises. Unless noted, the tests are in `tests/server/test_subject_registry.py`. The three tests for "kept" and "stays" run for both ways into that state: `failed`, where the second rename and the put-back fail, and `cut`, a stop after the first rename.

| Row | Tests |
| --- | --- |
| A course being removed: deleted | `test_a_removal_that_is_cut_off_is_finished_by_the_next_start` (exists), `test_a_removal_whose_rename_fails_keeps_the_course` |
| A course, name free: put back | `test_a_replace_cut_between_its_renames_is_put_back`, `test_a_put_back_that_failed_is_done_by_the_next_start` |
| A course, replaced by the one there: deleted | `test_a_replace_cut_after_its_renames_is_finished`, `test_a_finished_replace_whose_retire_failed_is_finished` |
| A course, any other one there: kept | `test_a_set_aside_course_is_kept_while_another_is_at_its_name` |
| A copy, course there without it: put back | `test_a_copy_swap_cut_between_its_renames_is_put_back`, `test_a_copy_whose_put_back_failed_comes_back` |
| A copy, course there with it: deleted | `test_a_copy_swap_cut_after_its_renames_is_finished`, `test_a_finished_swap_whose_retire_failed_is_finished` |
| A copy, course set aside: stays | `test_a_copy_stays_with_its_set_aside_course`, `test_a_copy_waits_while_a_set_aside_course_has_no_readable_owner`, `test_a_copy_waits_when_its_course_was_set_aside_under_another_marker` |
| A copy, another course there: kept | `test_a_copy_is_never_given_to_another_course` |
| Without an owner: as today | the existing tests on `replaced/` and `replaced-copies/`, unchanged |

## Review Focus

- `recover`, `place`, `place_copy` and `remove` in `files.py`: no path deletes the only copy of a course, and none gives files to another course.
- Every place that compares a tag: the gates before the work and again in the transaction that stores the result, a removal of questions in its transaction, and a review while it holds the course.
- The MCP surface: only ID types and texts differ, and HTTP doesn't change at all.

---

### Task 1: Give a set-aside course an owner

**Files:**

- Modify: `S/infra/subject_db.py`, `S/modules/subjects/domain.py` (`Manifest`), `S/modules/subjects/adapters/files.py`, `S/modules/subjects/ports.py` (docstrings of `place` and `recover`)
- Test: `tests/server/test_subject_registry.py`, `tests/server/test_import.py`, `tests/integration/test_import_http.py`

**Interfaces produced:**

- `subject_db.marker_at(folder: Path) -> str | None`: `created_at` of `folder/subject.db`. None when the file is missing or can't be read as a subject database. It creates and upgrades nothing and closes its engine.
- `Manifest.replaced: str | None = None`: the marker of the course that this one replaced. `write_manifest` leaves it out of the JSON when it is None, as it does with `imported`.
- In `files.py`, used again by Task 2:
  - `_Owner(subject: str, marker: str, source: str | None, at: str)`, a frozen dataclass, stored as `owner.json`; `at` is the UTC ISO time.
  - `FileRegistry._markers(folder: Path, manifest: Manifest) -> set[str]`: the database's marker if there is one, and `str(manifest.created_at)`.
  - `FileRegistry._marker(folder, manifest) -> str`: the database's marker, else `str(manifest.created_at)`.
  - `FileRegistry._put_aside(path: Path, owner: _Owner) -> Path`: makes `transfer("set-aside")`, writes `owner.json` with `_atomic_write`, renames `path` into it as `course` (or `copy` when `owner.source` is set) and returns the new folder. If the write or the rename fails it deletes the new folder, best effort, and raises.
  - `FileRegistry._owned() -> list[tuple[Path, _Owner]]`: every `transfers/set-aside-*` folder with a readable owner and its payload, newest `at` first.

**What must hold:**

- `owner.json` is input from disk. The names go through `SubjectName.parse` and `SourceName.parse`, and every field must be a string (`source` may be missing). Anything else is an unreadable owner: the folder is kept and logged.
- `place`, under `REGISTRY_WRITE` as today, in this order:
  1. The name checks as today.
  2. When a course is at the name: discard the set-aside course that its manifest names in `replaced`, matched by name and marker. That replace had finished. A failure is only logged.
  3. Move a legacy `replaced/<name>` to its `.kept-` name, as today.
  4. When a course is at the name: write its marker as `replaced` into the **staged** manifest, before any rename.
  5. `_put_aside` the present course, clear an unclaimed target, rename the staged course into place.
  6. If that fails, clear an unclaimed target, rename the payload back and delete the empty set-aside folder. If the put-back fails too, raise `ReplacedSubjectSetAside`, as today, and leave the set-aside folder.
  7. On success, `_discard` the whole set-aside folder: one rename takes owner and payload together. The clearing of legacy `replaced-copies/<name>` stays.
- The sequence of `os.rename` calls for a plain replace stays: present course aside, staged course in, then put-back or discard. `test_import.py` counts them.
- `recover`, for each owned course, before the legacy entries:
  - The name is free when `present(name)` is False and `other_case(name)` is None. A place that can't be reached counts as taken.
  - Free: clear an unclaimed target, rename the payload to the name, delete the set-aside folder.
  - Taken by a course whose readable manifest has `replaced == owner.marker`, under this name: `_discard` the folder.
  - Otherwise: keep it.
- `recover` deletes every `set-aside-*` folder that surely has no payload, neither `course` nor `copy`, whether or not its owner can be read. That covers an empty folder and one with only a temp file of `owner.json`. It keeps a folder with a payload and an unreadable owner, and one that can't be listed. A link named `set-aside-*`, or a payload that is a link, is deleted as a link and never followed. The loop that clears the rest of `transfers/` leaves every other `set-aside-*` folder alone.
- An error on one entry is logged and the next one is handled. `recover` never raises.
- `transfers/replaced/` and `transfers/replaced-copies/` keep today's code and behavior in `recover`.
- In `ports.py`, correct only what this makes false: the present course waits in a folder of its own under `transfers/`, no longer in `transfers/replaced/<subject>`.

**Steps:**

- [x] **Step 1: Write the failing tests.** Reuse `_stage`, `_old`, `_renames`, `_tree`, `_Cut` and `_done`. Let `_set_aside` also list `set-aside-*` folders. Raise `_Cut` through `_renames(after={n: …})` to stop after the nth rename. Give `_old` an optional marker that writes a real `subject.db` through `SubjectDatabase`, so both kinds of marker are used.
  - `test_a_removal_whose_rename_fails_keeps_the_course`: the rename in `remove` fails. It raises, the course's tree is unchanged, and `recover` clears the empty folder. This may already pass.
  - `test_a_marker_is_read_without_leaving_a_file`: after `marker_at` the folder's list of files is unchanged. The result is None for a missing file, for a file that isn't a database, and for a database without the table.
  - `test_a_replace_records_whom_it_replaced`: after `place`, `manifest("os").replaced` is the old course's marker, once from `subject.db` and once from a manifest without a database. A first placing has no `replaced` key in its JSON.
  - `test_the_owner_is_written_before_the_course_moves`: cut `os.rename` before the first move. `owner.json` is readable, the course is untouched, and after `recover` `transfers/` holds no set-aside folder.
  - `test_a_cut_before_the_owner_is_in_place_leaves_nothing`: cut once directly after the folder is made, and once at the `os.replace` that puts `owner.json` in place. The course is untouched, and after `recover` no `set-aside-*` folder is left.
  - `test_a_replace_cut_between_its_renames_is_put_back`: cut after rename 1. A new registry's `recover` restores the exact old tree and leaves nothing set aside.
  - `test_a_replace_cut_after_its_renames_is_finished`: cut after rename 2. After `recover` the new course is there and the old one is gone.
  - `test_a_finished_replace_whose_retire_failed_is_finished`: rename 3, the discard, fails. `place` succeeds, and `recover` deletes the old one.
  - `test_a_put_back_that_failed_is_done_by_the_next_start`: renames 2 and 3 fail. `ReplacedSubjectSetAside` is raised, and `recover` restores the exact old tree.
  - `test_a_failed_put_back_at_start_is_tried_again`: the rename in `recover` fails once. The course stays set aside, nothing is raised, and the next `recover` restores it.
  - `test_a_set_aside_course_is_kept_while_another_is_at_its_name`, with the set-aside made by a real `place`, once `failed` (renames 2 and 3) and once `cut` (after rename 1), and for three courses put at the name afterwards: one made by `write_manifest`, one with an `imported` note and no `replaced`, and one whose `replaced` is another marker. All three keep the set-aside unchanged. When the name is free again, `recover` puts it back.
  - `test_the_newest_set_aside_course_comes_back_first`: two owners of one name. The newer returns and the older is kept; if the newer one's `replaced` names the older, the older is deleted.
  - `test_a_second_replace_takes_what_the_first_left`: the first replace's discard fails, then a second replace succeeds. Nothing is set aside.
  - `test_a_set_aside_folder_without_a_readable_owner_is_kept`, each time **with a payload**, for broken JSON, a name of `../x`, a number as marker, and no `owner.json`. The payload is unchanged. The log holds neither a path nor a name.
  - `test_recover_never_follows_a_linked_set_aside`: a linked folder and a linked payload. What they point to is unchanged.
  - `test_a_name_that_cannot_be_reached_is_not_free`: `present` meets an `OSError`. The set-aside is kept.
- [x] **Step 2:** Run `uv run --locked pytest tests/server/test_subject_registry.py -q`. The new tests fail.
- [x] **Step 3:** Build it as described above.
- [x] **Step 4:** Update the tests that compare whole trees after a replace, such as `test_a_replace_removes_everything_the_old_subject_had`: compare every file but `manifest.json`, and check that the manifest differs only in `replaced`. In `tests/integration/test_import_http.py`, the last line of `test_replace_replaces_and_drops_the_old_history` (line 325) looks in `transfers/replaced`, where nothing goes any more: assert instead that `transfers/` holds no `set-aside-*` folder. Change no other expectation.
- [x] **Step 5:** Run `uv run --locked pytest tests/server/test_subject_registry.py tests/server/test_import.py tests/server/test_subject_catalog.py tests/integration/test_import_http.py tests/security/test_bundle_import.py -q -m "not slow"` and the checks. Commit: `feat(subjects): give a set-aside course an owner`.

### Task 2: Give a set-aside copy an owner, and let `remove` go by it

**Files:**

- Modify: `S/modules/subjects/adapters/files.py`, `S/modules/subjects/ports.py` (docstring of `place_copy`)
- Test: `tests/server/test_subject_registry.py`, `tests/server/test_scan.py`

**Interfaces consumed** (Task 1, in `files.py`): `_Owner`, `_markers`, `_marker`, `_put_aside`, `_owned`, `_discard`, `_retire`. A copy's payload is named `copy`, and its owner has a `source`.

**What must hold:**

- `place_copy(subject, source, staged)` sets the present copy aside with `_put_aside` and the course's marker. Its order of renames, its put-back and `ReplacedCopySetAside` stay as today, and `staged` is still gone on return. After a successful swap it discards the folder it made, older set-asides of the same course (name and marker) and source, and the legacy `replaced-copies/<subject>/<source>`.
- When the subject's manifest is missing, `place_copy` works as today for a first copy. If there is a present copy but no readable manifest, it raises the manifest's own error before any rename, or `SubjectNotFound` when there is none.
- `recover` handles copies after all courses, new and legacy. For each owned copy, in this order:
  1. A course with this name and marker is still set aside: keep the copy.
  2. The course at the name has this marker in `_markers`: if the source's folder is missing, put the copy back, making its parent folder first; if it is there, `_discard` the copy.
  3. The name is taken, by another course or by one that can't be read: keep it.
  4. The name is free: `_discard` it, but only when after the course pass no set-aside course of this name is left, whatever its marker, and no `set-aside-*` folder with a `course` whose owner can't be read. Names are compared without regard to case. Otherwise keep it.
- When `place` or `recover` discards a set-aside course because its replace had finished, the copies with that course's name and any marker in `_markers` of its set-aside `course` go with it. If the manifest in there can't be read, only the owner's marker counts. `place` also discards the replaced course's own set-aside copies after it succeeds.
- **Copies go before their course,** in `place`, `recover` and `remove`. If the course went first and Groundly were cut, its copies would belong to a course that is nowhere, and would be kept for as long as another course has the name.
- `remove(subject)`, before it moves the course:
  - An unreadable manifest: nothing set aside is touched, as today.
  - Otherwise `_retire` each owned copy whose name matches (without regard to case) and whose marker is in the course's `_markers`. Then find the owned course whose marker equals the manifest's `replaced`. `_retire` each owned copy with its name and any marker in `_markers` of its set-aside `course`, as above, and last that course. A copy can carry the manifest's time while the course carries the database's.
  - All of this is done before the rename that frees the name. A stop anywhere in between leaves the removed course at its name, so the next start can't put the replaced one back.
  - A failed move raises and the course stays, as today. Every other owned folder stays.
  - The treatment of legacy entries stays exactly as it is.

**Steps:**

- [ ] **Step 1: Write the failing tests.**
  - `test_a_copy_swap_cut_between_its_renames_is_put_back` and `test_a_copy_swap_cut_after_its_renames_is_finished`: cut after rename 1 and after rename 2. Compare the source's exact tree after `recover`.
  - `test_a_copy_whose_put_back_failed_comes_back`: renames 2 and 3 fail. `ReplacedCopySetAside` is raised, and `recover` restores the copy.
  - `test_a_finished_swap_whose_retire_failed_is_finished`: the discard's rename fails. The new copy stays and `recover` deletes the old one.
  - `test_a_copy_stays_with_its_set_aside_course`, `failed` and `cut`: a real `place_copy` and then a real `place` stop that way, so a course and its copy are set aside. Another course is then put at the name. Both are kept unchanged. Once the name is free, one `recover` restores the course and the copy inside it.
  - `test_a_copy_is_never_given_to_another_course`, with the copy set aside by a real `place_copy`, `failed` and `cut`, and the other course lacking that source, having it, and having an unreadable manifest. The copy and the present course keep their exact trees.
  - `test_a_copy_waits_while_a_set_aside_course_has_no_readable_owner`: a course and its copy are set aside, the course's `owner.json` is broken, and the name is free. `recover` keeps both unchanged. With the owner restored, the next `recover` puts both back.
  - `test_a_copy_waits_when_its_course_was_set_aside_under_another_marker`: the copy was set aside with the manifest's time and the course later with the database's. The course's put-back fails in the first `recover`, which keeps the copy. The next one restores the course and the copy.
  - `test_a_copy_finds_its_course_after_its_database_appears`: set aside while the course had only a manifest; `subject.db` exists at `recover`. The copy goes back.
  - `test_remove_takes_its_own_set_asides_and_no_others`: on disk are a copy of the present course, a copy of an earlier course of the name, an earlier course that the present one doesn't record, and the course it records as replaced, with two copies: one under its database's marker and one under its manifest's time. After `remove`, exactly the second and the third remain. `recover` then brings back the earlier course, with its copy.
  - `test_a_cut_remove_never_brings_the_replaced_course_back`: the course at the name records a set-aside course with a copy as replaced. Cut `remove` before the first rename, after each rename that takes a leftover, and after the rename that frees the name. Run `recover` each time. As long as the name isn't free, the present course is there unchanged. The replaced course is never at the name, and at the end neither it nor its copy is set aside.
  - `test_remove_keeps_the_course_when_a_set_aside_cannot_be_moved`: `OSError`, and the course is still there.
  - `test_remove_touches_no_owned_set_aside_when_the_manifest_cannot_be_read`.
  - `test_a_cut_between_a_copy_and_its_course_leaves_nothing_for_good`: a finished replace left a course and its copy, and the next `recover`, `place` or `remove` is cut after the first of the two discards. The following `recover` clears both.
  - `test_a_replace_takes_the_old_courses_copies`: nothing owned by the old course is left, and a copy owned by another marker stays.
- [ ] **Step 2:** Run `uv run --locked pytest tests/server/test_subject_registry.py -q`. The new tests fail.
- [ ] **Step 3:** Build it. In `ports.py`, correct only the location that `place_copy`'s docstring names.
- [ ] **Step 4:** Adapt `test_a_copy_with_a_long_source_name_leaves_nothing_set_aside` and the checks in `test_scan.py` around lines 303 and 329 to the new location. They must still assert that nothing is left.
- [ ] **Step 5:** Run `uv run --locked pytest tests/server/test_subject_registry.py tests/server/test_scan.py tests/server/test_import.py tests/server/test_subject_catalog.py -q` and the checks. Commit: `feat(subjects): give a set-aside copy an owner`.

### Task 3: One rule for a taken name

**Files:**

- Modify: `S/modules/subjects/application.py`, `S/modules/subjects/ports.py`, `S/modules/subjects/__init__.py`, `S/modules/subjects/adapters/files.py` (`place`), `S/modules/sharing/application.py` (`_refuse_taken` and its callers)
- Test: `tests/server/test_import.py`, `tests/server/test_subject_registry.py`

**Interfaces produced:**

- `ports.CourseNames`, a `Protocol` with `leftover(subject) -> Path | None`, `other_case(subject) -> str | None` and `manifest(subject) -> Manifest | None`. Sharing's `SubjectFiles` and `FileRegistry` already have these methods.
- `application.refuse_taken(names: CourseNames, subject: str, replace: bool) -> Manifest | None`, exported by the package together with `CourseNames`. It returns the manifest of the course to be replaced, or None when the name is free.

**The rule,** which is today's in both places:

1. A folder without a manifest: `LeftoverSubjectData(folder)`.
2. A course that differs only in case: `SubjectExists(other, subject)`.
3. A course at the name: `SubjectExists(own_spelling(subject, manifest.name), subject)` unless `replace` is set and that spelling equals `subject`.

**Steps:**

- [ ] **Step 1: Write the failing test** `test_the_request_the_job_and_the_placing_refuse_a_name_alike` in `test_import.py`. For a leftover folder, a course in another case (use `CaseTellingRegistry` from `tests/server/bundles.py`), and a course at the name without `replace`: the request, the running job and `FileRegistry.place` give the same exception type and message. For the job and the placing, put the course there after the earlier step passed; `rig.hooks` does this.
- [ ] **Step 2:** Run `uv run --locked pytest tests/server/test_import.py -q -k refuse_a_name_alike`. The test may already pass, because it pins the behavior that both copies share. If it does, note that and go on.
- [ ] **Step 3:** Move the rule into `refuse_taken`. Delete sharing's `_refuse_taken` and the copy in `place`, which now uses the returned manifest as "a course is at the name". `place` still calls it under `REGISTRY_WRITE`.
- [ ] **Step 4:** Check that one definition is left: `grep -rn "LeftoverSubjectData(" apps/server/src` shows only `refuse_taken`, besides the class and any caller that isn't about an import's name.
- [ ] **Step 5:** Run `uv run --locked pytest tests/server/test_import.py tests/server/test_subject_registry.py tests/integration/test_import_http.py tests/architecture -q -m "not slow"` and the checks. Commit: `refactor(subjects): decide a taken name in one place`.

### Task 4: Topic IDs carry their course's tag

**Files:**

- Create: `C/ids.py`, `tests/ids.py`, `tests/contracts/test_ids.py`
- Modify, contracts: `C/api.py`, `C/mcp.py`
- Modify, server: `S/modules/subjects/{domain,__init__}.py`, `S/modules/grounding/{ports.py,domain/topics.py,domain/questions.py,application/topics.py,application/questions.py,adapters/topics.py,adapters/questions.py}`, `S/modules/practice/{application,__init__}.py`, `S/modules/runs/{domain,application}.py`, `S/hosts/{mcp,api}.py`, `S/container.py`
- Modify, callers: `apps/mcp/src/groundly_mcp/__init__.py`, `tooling/real_run.py`, `bench/question_gate.py`
- Test: listed in the steps

**Interfaces produced:**

- `groundly_contracts.ids`:
  - `CourseId(number: int, tag: str)`, a frozen dataclass. `str()` gives `42-k7f3`.
  - `CourseId.of(number: int, marker: str) -> CourseId`: the tag is `base64.b32encode(sha256(marker.encode()).digest())[:4]` in lowercase ASCII.
  - `CourseId.parse(raw: str) -> CourseId`: `re.fullmatch(r"[1-9][0-9]{0,17}-[a-z2-7]{4}", raw)`, else `MalformedId(raw)`.
  - `MalformedId(ValueError)`, message `f"{raw[:40]!r} is not an ID — copy it whole, as in 42-k7f3"`.
- `modules/subjects` (domain, exported):
  - `OutdatedId(LookupError)`, built from the ID and the subject, message exactly `f"{id} doesn't belong to the present {short_name(subject)} — read the course again"`.
  - `refuse_other_course(subject: str, marker: str | None, ids: Iterable[CourseId]) -> None`: raises `OutdatedId` for the first ID whose tag isn't the marker's. Without a marker every ID is refused.
- Changed messages: `GetTopic(subject, topic: CourseId)`, `SubmitQuestions(subject, topic: CourseId, questions)`. `TopicDraft.id` and `PlannedTopic.id` are `CourseId | None`.
- Changed stores: `MapStore.replace` takes topics with `CourseId`; `QuestionStore.add(subject, index, topic: CourseId, checked)` still returns numbers.
- `GetProgress` returns `CourseProgress(marker: str | None, progress: SubjectProgress)`, a frozen dataclass in `practice`, exported.
- `RunTopic` gains `id: str`, the text for the prompt. `prompt(flow, subject, topic_id: str | None, big)`.
- `tests/ids.py`: `number(text: str) -> int` and `tagged(number: int, marker: str) -> str`, both through `CourseId`.

**DTOs:**

- In place in `C/api.py`, to `str`: `TopicSummary.id`, `TopicRef.id` (so `SubtopicRef.id`), `TopicDetail.id`. `TopicInput.id` becomes `str | None`. Only MCP uses these. If the check in Step 6 shows a difference in the OpenAPI document, use a twin as below instead.
- `SubjectProgress`, `TopicProgress` and `StudyNext` stay as they are for HTTP. `C/mcp.py` gets subclasses with the **same three class names** and `id: str`, so the tool's schema differs only in the ID types. Pydantic takes a model's description from the class's own docstring and doesn't inherit it. So the twins of `TopicProgress` and `StudyNext` repeat their parents' docstrings word for word, and the twin of `SubjectProgress` gets none, because its parent has none. Say why in a comment, not in a docstring. pyrefly needs `# pyrefly: ignore [bad-override-mutable-attribute]`, as elsewhere in the contracts.

**What must hold:**

- `GetTopics`, `GetTopic`, `SubmitTree` and `SubmitQuestions` read marker and map with `BankStore.overview(subject)` instead of `MapStore.read`. `SubmitTree` keeps `MapStore.replace`. After storing, it reads `overview` again for the reply.
- The tag check comes first, before `unknown_topic_id`, before every structural check and before RAG is asked. For `submit_tree` it covers every ID at every depth. A `first_map` call is refused with `map_already_exists` as before if a map is stored.
- Under the lock: `SqlMapStore.replace` and `SqlQuestionStore.add` call `refuse_other_course(subject, created_at(conn), ids)` directly after `BEGIN IMMEDIATE`, before any other read.
- `_check_same` in `questions.py` raises `OutdatedId(topic, subject)` when the course was replaced. In `topics.py` it raises `OutdatedId` for the first ID of the tree, or `MapChanged(replaced=True)` for a tree without one. `SubjectNotFound` stays. Remove the parameter `replaced` of `TopicChanged`.
- A replaced course also has to be named when the RAG call itself fails because of it. Today `index_kept` lets `IndexChanged`, `IndexNotBuilt` or `RagFailed` out before `_check_same` runs. In both gates, catch these three around everything between the first read and the admission, call `_check_same`, and raise the original error if the course is the same one.
- Stored IDs stay `int`. `structural_rejections`, `plan`, `lost_questions`, `_replace` in the map's store, `_find`, `_locate` and `_add` compare and write `.number`. Between an `int` and a `CourseId`, `==` and `in` are silently false.
- Texts show whole IDs: `UnknownTopic`, `TopicChanged`, and in `structural_rejections` "id … is not in the current map", "id … is used more than once" and "keep it with id …". The last names a stored topic that wasn't sent, so the function takes the marker as well.
- `hosts/mcp.py`: tools take `topic_id: str`. Parsing happens in the host through one helper that turns `MalformedId` into `ToolError(str(exc)) from exc`. `OutdatedId` joins `_DOMAIN_ERRORS`. `progress` builds the MCP twin from `CourseProgress`. `hosts/api.py` returns `.progress`.
- `CoreSubjectFacts.topic` reads marker and topics from its bank's `overview`, one read, and fills `RunTopic.id`. `usable` is counted as today: questions whose sources haven't changed, per leaf. `_check_course` returns the `RunTopic`, or None for a run without a topic, in place of the bool. `StartRun` takes `big` and the ID for the prompt from it; nothing formats an ID in a second place. `jobs.db`, `RunInfo`, `RequestRun` and HTTP keep the number.
- The relay's twins take `topic_id: str`.
- `tooling/real_run.py` sends `CourseId.parse(topic_id).number` to `POST /runs`, and the text to the tools. `bench/question_gate.py`: type hints only.

**Steps:**

- [ ] **Step 1: Write the failing unit tests.**
  - `tests/contracts/test_ids.py`: a round trip; one fixed marker with its tag written out as a constant, so the rule can't change unnoticed; two markers give two tags. `parse` refuses `42`, `42-`, `-k7f3`, `042-k7f3`, `0-k7f3`, `42-K7F3`, `42-k7f1`, `42-k7f33`, ` 42-k7f3`, `42-k7f3\n`, `٤٢-k7f3`, 19 digits and the empty string. The message for a 300-character text holds at most 40 of its characters.
  - `tests/contracts/test_dtos.py`, `test_the_progress_twins_differ_only_in_their_ids`: the JSON schema (mode `serialization`) of `mcp.SubjectProgress` equals that of `api.SubjectProgress` once the type of `TopicProgress.id` and `StudyNext.id` is set to `integer`. Descriptions are compared too.
  - `tests/server/test_submit_tree.py`: an outdated ID on a big topic and on a subtopic raises `OutdatedId` with the exact message; RAG was asked nothing and the map is unchanged. An outdated ID wins over a structural fault in the same tree. A course replaced between the check and the commit raises `OutdatedId` for a tree with an ID, and keeps "the subject was replaced" for one without.
  - `tests/server/test_submit_questions.py`: the same for an outdated topic. The two tests that expect `TopicChanged` for a replaced course now expect `OutdatedId` with the exact message.
  - `test_submit_tree.py` and `test_submit_questions.py`: the course is replaced during the search, and during the lookup for questions, and the call then raises `IndexNotBuilt` or `RagFailed`. The result is `OutdatedId`, and nothing is stored. With the same course still there, the original error stays.
  - `tests/server/test_map_store.py` and `test_question_store.py`: call `replace` and `add` directly with another marker's ID whose number exists. `OutdatedId`, and every table has the rows it had.
  - `tests/server/test_run_handlers.py` and `test_runs_domain.py`: the write prompt contains `topic id 7-<tag>` with the present marker's tag; both templates for `write` do.
- [ ] **Step 2: Write the failing tool tests.**
  - `tests/integration/test_topic_map.py`, `test_every_topic_id_is_taken_by_every_tool`: IDs from `outline`, `topic` (parent, subtopics, own), `submit_tree` and `progress` (topics, subtopics, `study_next`) are equal texts for one topic, and `topic`, `submit_tree` and `submit_questions` take them.
  - `tests/integration/test_topic_map.py`, `test_an_id_from_a_replaced_course_is_refused`, for a course replaced by an import and for one removed and made again, each time with a topic of the same number present: `topic`, `submit_tree` and `submit_questions` fail with the exact message, and `subject.db` holds the rows it had.
  - The same file: `42`, `"42"` and `"42-K7F3"` as `topic_id` are refused, and nothing is stored.
  - `tests/security/test_trace_privacy.py` and `tests/integration/test_agent_calls.py`: a malformed ID holding a secret word leaves no trace of the word in `traces.db`.
- [ ] **Step 3:** Run both groups. They fail for the expected reasons.
- [ ] **Step 4:** Build it: contracts, subjects, grounding, practice, runs, hosts, container, relay, tooling.
- [ ] **Step 5: Adapt the callers in tests** with `tests/ids.py`. Where a test takes an ID from a tool and uses it over HTTP, or the other way round, convert it with `number` or `tagged`.
  - Server: `test_submit_tree.py`, `test_submit_questions.py`, `test_question_store.py`, `test_map_store.py`, `test_topic_gate.py`, `test_bank_reader.py`, `test_citation_store.py`, `test_bank_transfer.py` (these three call `QuestionStore.add` directly, and the last also sends stored IDs to `MapStore.replace`), `practice_bank.py`, `test_practice_tests.py`, `test_practice_results.py`, `test_run_handlers.py`, `test_runs_domain.py`, `test_run_tokens.py`.
  - Integration: `test_topic_map.py`, `test_questions.py`, `test_practice_http.py` (`_course`), `test_practice_tools.py`, `test_runs.py` (`_mapped`), `test_run_choice.py`, `test_run_scope.py`, `test_agent_calls.py`, `test_import_http.py`, `test_export_http.py`, `test_index_presets.py`, `test_index_switch.py`, `test_citations_by_text.py`, `test_current_files.py`, `test_activity_http.py`.
  - Others: `tests/security/test_bundle_import.py`, `tests/security/test_perimeter.py`, `tests/browser/course.py` (`ask`: its `topic_id` is an HTTP number; the marker is `bank` of `GET /api/subjects/{subject}/test`) and the browser tests that import `_mapped`, `tests/e2e/{test_acceptance,test_confined_run,test_linux_run}.py`, `tests/relay/test_relay.py`, `tests/bench/test_question_gate.py`, `tests/contracts/test_dtos.py`.
  - **Three tests use one course's ID in another:** `test_index_presets.py:400-435`, `test_index_switch.py:503-541`, `test_import_http.py:100-107` and `:198-227`. Read each course's own ID there; don't rewrite the tag.
- [ ] **Step 6: Check HTTP.** `uv run --locked pytest tests/architecture/test_openapi_drift.py -q` passes, and `git diff --exit-code $(git merge-base origin/main HEAD) -- apps/ui` shows nothing. The TypeScript types are generated from that same `openapi.json`.
- [ ] **Step 7:** Run the test files named in this task, except those marked `slow` or `models`, and `uv run --locked pytest tests/browser -q -n 4`, because `ask` in `course.py` serves most of those files. Run `tests/architecture` with `-m "not slow"`, and the checks. Commit: `feat(mcp): tie topic IDs to their course`.

### Task 5: Question and answer IDs carry it too

**Files:**

- Modify: `C/api.py`, `S/modules/grounding/{ports.py,domain/questions.py,application/topics.py,application/questions.py,adapters/questions.py}`, `S/modules/practice/{domain,application,adapters}.py`, `S/hosts/mcp.py`, `apps/mcp/src/groundly_mcp/__init__.py`
- Modify, tests' fake: `tests/fake_agent.py`
- Test: `tests/relay/test_fake_agent.py`, and those listed in the steps

**Interfaces consumed** (Task 4): `CourseId.of/.parse` and `MalformedId` from `groundly_contracts.ids`; `OutdatedId` and `refuse_other_course(subject, marker, ids)` from `modules/subjects`; `BankStore.overview(subject) -> (marker, topics)`; the host's helper that parses an ID or raises `ToolError`; `number` and `tagged` in `tests/ids.py`.

**Interfaces produced:**

- `RemoveQuestions(subject, question_ids: tuple[CourseId, ...])`, `QuestionStore.remove(subject, ids: Sequence[CourseId])`, `Review.answer_id: CourseId`.
- To `str` in `C/api.py`: `TopicQuestion.id`, `AcceptedQuestion.id`, `QuestionsRemoved.ids`, `AwaitingAnswer.answer_id` and `.question_id`, `ReviewsRecorded.ids`, `ReviewInput.answer_id`.

- `tests/fake_agent.py`: in a `call` step, an argument whose value is `{"from_prompt": "<regex>"}` is replaced by the first group that the expression finds in the last prompt the agent received. This happens at the start of `_call`, before anything is reported, so that the Codex form of `codex-runs`, which reports the arguments, shows the real ID too. Only top-level arguments are looked at. If nothing is found, it raises `ValueError`, which ends the agent as any failed turn does. Describe it in the module's docstring.

**What must hold:**

- Every returned ID is formatted with the marker of the read it came from. `submit_questions` uses the topic's own tag, which the store has just checked. `answers_to_review` uses `overview.marker`. `remove_questions` and `review_answers` return the IDs they were given.
- `SqlQuestionStore.remove` checks the tags against `created_at(conn)` directly after `BEGIN IMMEDIATE`, before it looks for unknown questions. All or nothing, as today.
- `ReviewAnswersHandler` checks the tags with `overview.marker` while it holds the course's admission, before `review_faults`. All or nothing.
- `review_faults` compares numbers, and the faults carry `CourseId`. `AttemptStore.record` writes `.number`. `UnknownQuestions` and `ReviewRefused` show whole IDs.
- The relay and Core take `question_ids: list[str]`, still with at least one entry.

**Steps:**

- [ ] **Step 1: Write the failing tests.**
  - `tests/server/test_question_store.py`: `remove` with one good and one outdated ID, both numbers present: `OutdatedId`, and every question is still there.
  - `tests/server/test_practice_reviews.py`: an outdated answer ID beside a good one gives the exact message and records nothing. It wins over `already_reviewed`. A course replaced before the admission is taken is refused the same way. A refusal shows whole IDs.
  - `tests/integration/test_questions.py`, `test_every_question_id_is_taken_by_every_tool`: the ID from `submit_questions`, from `topic` and as `question_id` in `answers_to_review` is one text, and `remove_questions` takes it.
  - `tests/integration/test_questions.py`, `test_a_question_id_from_a_replaced_course_is_refused`, and `tests/integration/test_practice_tools.py`, `test_an_answer_id_from_a_replaced_course_is_refused`: each for an import with replace and for a removal and a new course, with the same number present. The exact message, and the bank and the history are unchanged.
  - `test_a_review_id_must_be_an_integer` becomes `test_a_review_id_must_be_a_whole_id`: `3`, `"3"`, `true` and `"3-K7F3"` are refused and nothing is recorded.
  - `tests/integration/test_runs.py`, `test_each_chore_works_with_the_ids_of_its_prompt`, with the fake agent: `map` stores a map; `write` sends `{"from_prompt": "topic id ([^ :]+)"}` as `topic_id` to `topic` and `submit_questions`, and stores a question; `grade` reviews an answer with an ID that the test read from `answers_to_review` before the run, because the prompt for `grade` holds none. Every run succeeds. The test never writes the ID for `write` into the script.
  - `tests/relay/test_fake_agent.py`, `test_it_fills_an_argument_from_its_prompt`: the tool receives the matched text, and other arguments stay as they are. A prompt without a match ends the agent, and no call is made.
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Build it.
- [ ] **Step 4: Adapt the callers in tests:** `test_practice_reviews.py` (its `Review(...)` calls), `test_progress_db.py`, `test_practice_results.py`, `test_practice_http.py`, `test_practice_tools.py`, `test_questions.py`, `test_runs.py` (`_answered`, `_submit_questions`), `test_agent_calls.py`, `test_trace_privacy.py`, `test_index_presets.py`, `test_index_switch.py`, `test_import_http.py`, `test_bank_transfer.py` (its `QuestionStore.remove`), `tests/browser/course.py` (`ask` returns numbers for HTTP; `remove_questions` sends texts), `tests/e2e`, `tests/relay/test_relay.py`, `tests/contracts/test_dtos.py`.
- [ ] **Step 5:** Search for what was missed: `grep -nE "(topic_id|question_id|answer_id|ids?): (list\[)?int" packages/contracts/src/groundly_contracts/*.py apps/mcp/src/groundly_mcp/__init__.py` shows only models that HTTP uses.
- [ ] **Step 6:** Check HTTP: `uv run --locked pytest tests/architecture/test_openapi_drift.py -q` passes, and `git diff --exit-code $(git merge-base origin/main HEAD) -- apps/ui` shows nothing.
- [ ] **Step 7:** Run the test files named in this task, except `slow` and `models`, `uv run --locked pytest tests/browser -q -n 4`, `tests/architecture` with `-m "not slow"`, and the checks. Commit: `feat(mcp): tie question and answer IDs to their course`.

### Task 6: Tool texts, skills and the rule

**Files:**

- Modify: `S/hosts/mcp.py` (docstrings), `apps/mcp/src/groundly_mcp/__init__.py` (docstrings of the offline tools), `C/skills/groundly-{map,questions,grade}/SKILL.md`, `.claude/rules/grounding-and-privacy.md`
- Test: `tests/cli/test_skill.py`, `tests/relay/test_relay.py`, and, for the eight tools' descriptions, `tests/integration/{test_topic_map,test_questions,test_practice_tools}.py`

**Texts, with their meaning fixed and the wording free:**

- `outline`, `submit_tree`, `topic`, `submit_questions`, `remove_questions`, `progress`, `answers_to_review`, `review_answers`: an ID is a text such as `42-k7f3`; copy it whole. Say it once per tool.
- The relay's offline tools keep their own short texts, "Groundly isn't running, so this names how to start it" included. The same eight gain one sentence: an ID is copied whole, as in `42-k7f3`. They don't become Core's texts. With a server running, the relay passes Core's on by itself.
- `topic`: "the passages Groundly chose for it" becomes: the passages that came with the map, chosen by Groundly when the map was checked, here or where the course was exported.
- `submit_tree` still says that Groundly chooses each topic's passages itself. That stays true.
- Skills: copy every ID whole. On "doesn't belong to the present … — read the course again", the course was replaced: read it again and start from the new IDs. In `groundly-map` that means `outline`; in `groundly-questions` `outline` and `topic`; in `groundly-grade` `answers_to_review`. Never put a new tag on an old number.
- `groundly-grade`, step 14: name the question's whole `question_id`, not its "number".
- `.claude/rules/grounding-and-privacy.md`, one bullet under **Gates**: "An ID given to an agent carries a tag of its course, and one from an earlier course of the name is refused. The gates check it before the work and again in the transaction that stores the result, a removal of questions in its transaction, and a review while it holds the course."

**Steps:**

- [ ] **Step 1: Write the failing tests.** In `tests/cli/test_skill.py`: each of the three skills holds "whole" and "doesn't belong to the present". In the three integration files, where the tool descriptions are tested today: each of the eight tools holds "whole" and `42-k7f3`; `topic` holds "exported" and not "Groundly chose for it". In `tests/relay/test_relay.py`, `test_the_offline_tools_say_to_copy_an_id_whole`: listed without a server, the same eight tools hold "whole", `42-k7f3` and "isn't running".
- [ ] **Step 2:** Run them. They fail.
- [ ] **Step 3:** Write the texts. Respect the needed and forbidden words in `tests/cli/test_skill.py`.
- [ ] **Step 4:** Run `uv run --locked pytest tests/cli/test_skill.py tests/relay tests/integration/test_topic_map.py tests/integration/test_questions.py tests/integration/test_practice_tools.py tests/architecture -q -m "not slow"` and the checks. Commit: `docs(mcp): tell agents to copy an ID whole`.

### Task 7: Check it for real

**Files:** none, unless a check finds a fault. A fault gets a failing test in the file of the task it belongs to, then the fix, as a commit of its own. Put the results into the task's report: counts, states and messages, no course text and no paths.

Steps 1 to 3 run in a folder made with `mktemp -d`, called `$W` here, with `GROUNDLY_HOME=$W/home`, a free `GROUNDLY_PORT`, `GROUNDLY_RAG_EMBEDDER=hash` and `GROUNDLY_RAG_EXTRACTOR=<repository>/tests/rag/stub_worker.py`. The stub worker reads files whose name starts with `echo`. Stop every server you started at the end of the step that started it, and delete the folders at the end. Step 4 has folders and servers of its own.

- [ ] **Step 1: The tool surface** (item 11). Make `$W/base`, unpack the base there with `git archive $(git merge-base origin/main HEAD) | tar -x -C $W/base`, and sync it there. List the tools of both versions through `/mcp`, each with its own home and port, as sorted JSON of name, input schema, output schema and description. *Look for:* the same tool names and parameters, and differences only in ID types and in texts. `apps/ui/openapi.json` is unchanged since the base.
- [ ] **Step 2: Old IDs against a replaced course** (item 10). With real processes and through `groundly mcp`, the stdio relay: index a course, submit a map and one written question, submit a test over HTTP, and note a topic, a question and an answer ID. Export the course and import it over itself with `--replace`. *Look for:* `topic`, `submit_tree`, `submit_questions`, `remove_questions` and `review_answers` each fail with "… doesn't belong to the present … — read the course again" on the old IDs; the counts of topics, questions and reviews don't change; the IDs of a new `outline` work.
- [ ] **Step 3: A cut replace** (item 8). Stop the server and check that it is gone. In Python, use `FileRegistry` on `$W/home` with an `os.rename` that ends the process with `os._exit(1)` directly after the course was set aside. Start Groundly. *Look for:* the old course is back, with its map and test history, and `transfers/` holds no `set-aside-*`. Stop the server and repeat with the exit after the staged course was moved in: the new course is there, the old one is gone. Stop the server at the end of this step.
- [ ] **Step 4: The real Claude** (item 13). At most 2 runs of each flow, 3 needed in all. `tooling/real_run.py` refuses to run as a script outside Linux, so on this Mac use its parts from the repository root: `uv run --locked python -c "…"` that imports `Core` and `run` from `tooling.real_run`, makes a new folder with `mktemp -d`, never `$W`, starts one `Core` in it (`core.groundly("start")` must return 0), calls `run(core, flow, False)` for `map`, `write` and `grade`, and stops it in a `finally`. Check first that `claude auth status` reports a login; if it doesn't, stop and report that. *Look for:* each run succeeds, and none of its steps failed on an ID. `map` and `write` have at least one gate write. After `grade`, `answers_to_review` is empty. If a run fails, note the reason before the second try. A second try of a flow needs another new folder and a new `Core`, because `prepare` makes the course's folder and stops if it exists.
- [ ] **Step 5:** Run the checks once more. `git status --short` is empty, and `git diff --stat $(git merge-base origin/main HEAD) -- docs/superpowers/specs apps/ui AGENTS.md CLAUDE.md .github` is empty. Report each step with what was seen and the number of Claude runs used.
