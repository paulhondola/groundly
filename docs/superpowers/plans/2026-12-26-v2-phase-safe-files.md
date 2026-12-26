# `safe-files` — Nothing lost when a drive goes or Groundly stops Implementation Plan

Run with `/deliver`.

**Goal:** Apart from the risks the spec accepts, a pulled drive never makes Groundly forget a file, `--copy` and `export` never report a success that didn't happen or overwrite a file they weren't asked to, and `groundly stop` returns once Groundly has really ended.

**Architecture:** A run notes the drive of every folder it will read before it starts, and asks again after reading. What it can't look at keeps its record. Export takes the target's name before it moves the bundle there. Core keeps its port until its process is gone and then ends hard, so `stop` waits for the port, and a removal first moves the course out of the way.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, uvicorn, Mediary, Dishka, Typer, httpx, pytest, psutil (tests). No new dependency.

**Spec:** [`safe-files` design](../specs/2026-12-25-v2-phase-safe-files-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Takes over:** [#77](https://github.com/paulhondola/groundly/issues/77), "`groundly export` overwrites a file that appears at the target while the bundle is built" · [#77](https://github.com/paulhondola/groundly/issues/77), "`groundly export --to backups/` writes a file named `backups` when that folder doesn't exist" · [#77](https://github.com/paulhondola/groundly/issues/77), "A first `index --copy` that fails says "the copy is unchanged" when nothing was copied" · [#77](https://github.com/paulhondola/groundly/issues/77), "An export keeps writing after `groundly stop`" · [#139](https://github.com/paulhondola/groundly/issues/139), the items on drives and first copies: a drive mounted inside a course folder, a course folder made unreadable in the middle of a scan, a first `--copy` whose drive is unplugged, a course folder unplugged while an earlier one is scanned, an error while a file is looked at, and the two about the 5b1 spec's wording · [#137](https://github.com/paulhondola/groundly/issues/137), "groundly stop returns before Groundly has exited"

**After the merge:** the `done` step also takes what this phase built out of the text of [#119](https://github.com/paulhondola/groundly/issues/119) (`bundle-fixes`). The sentence "Export never overwrites a file that appeared while it worked." goes, and "Export stops when Core stops, prepares its data once and doesn't compress compressed files again." becomes "Export prepares its data once and doesn't compress compressed files again."

**Rule files changed:** `.claude/rules/architecture.md`, `.github/workflows/ci.yml`

**Shared code:** `apps/server/src/groundly_server/hosts/api.py` `_STATUS` with `activity` and `search-fusion`, and `apps/server/src/groundly_server/container.py` `CoreProvider` with `activity`; `safe-files` lands last

**Approved runs:** none. No task runs the real Claude.

**Paul's part:** nothing.

## Global Constraints

- Work from the repository root on this phase's branch. Read `AGENTS.md`, its three rule files and the spec first. `.claude/rules/architecture.md` and the decisions in the other specs were already changed with the spec. No task edits the rules.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`, never 8765.
- No database, contract model, MCP tool or page changes. `apps/ui` isn't touched, and the OpenAPI file stays as it is.
- Nothing from the spec's Later list. What the spec says happens until then stays: `status` after a stop that ran out of time says that Groundly isn't running, a first copy that fails in the job leaves its source listed as unavailable, and so on.
- Never compare inode numbers (`st_ino`, `os.path.samestat`). FAT, exFAT and sshfs give a healthy folder a new one.
- The messages in the spec's "What the student reads" are exact. `—` is an em dash.
- On Python 3.14 `Path.is_file()`, `is_dir()` and `exists()` swallow every error, and before that they raise some. New code uses `os.path.isdir`, `os.path.isfile`, `os.path.lexists`, or one `os.lstat` with the error in hand.
- A comment says what the code guarantees or why, never what it used to do.
- A test named in `docs/v2/parity.md` that is renamed or removed changes that file in the same commit.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests below come from a prototype that ran them: if another one fails because it asserts the old behavior the spec replaces, change it too, and say so in the task's note.
- Each task ends green on its own tests, on the tests named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the test and saw it fail for the stated reason. A new test that passes before the change is no fault: say so in the task's note and go on. The lists of such tests below were measured on macOS with Python 3.14.

## Review Focus

1. A file that can't be looked at, beside a deleted one with a longer name (`a.md` and `a.md.txt`). The deleted one still counts as missing (Task 1).
2. A new file that can't be looked at the first time. It is reported, no row is written for it, and the next run indexes it (Task 1).
3. `--copy` with a path that is a file, is missing or is relative. The answer is the same as without `--copy`, never "holds no file" (Task 2).
4. A folder whose only files lie in a subfolder that can't be listed. `--copy` is accepted, the job fails naming that subfolder, and the same command works once it can be listed (Task 2).
5. `groundly stop && groundly start` while the page is open. The start succeeds at once (Task 4).

## File map

`S/` is `apps/server/src/groundly_server/`.

| Path | Holds |
| --- | --- |
| `S/modules/indexing/domain.py` | `under`, and what a plan leaves out because it couldn't be looked at |
| `S/modules/indexing/application.py` | The check for a pulled drive, the walk, the scan, the copy and the check for an empty folder |
| `S/modules/jobs/ports.py`, `S/modules/jobs/application.py`, `S/container.py`, `S/hosts/api.py` | The port `CopyCheck`, its use at the request, its wiring and its status code |
| `S/modules/subjects/application.py` | Looks at folders the same way on every Python version |
| `S/modules/subjects/adapters/files.py` | Removing a course in one step |
| `S/__main__.py` | Holding the port, and ending hard |
| `packages/contracts/src/groundly_contracts/runtime.py` | `stopped`: whether a Core has ended |
| `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py` | Export without overwriting, and `stop` |
| `tests/server/test_drives.py` (new) | Drives that go while a run reads them |
| `.github/workflows/ci.yml` | The drive and export tests on Windows |

## Where each Must criterion is proven

| Criterion | Task | Criterion | Task | Criterion | Task |
| --- | --- | --- | --- | --- | --- |
| 1 | 1, 8 | 9 | 2 | 17 | 4 |
| 2 | 1 | 10 | 3 | 18 | 4 |
| 3 | 1 | 11 | 3 | 19 | 5, 8 |
| 4 | 1 | 12 | 3 | 20 | 8 |
| 5 | 1, 2, 8 | 13 | 3 | 21 | 8 |
| 6 | 1, 3 | 14 | 4, 8 | 22 | 6 |
| 7 | 2 | 15 | 4, 8 | | |
| 8 | 2, 8 | 16 | 4 | | |

### Task 1: A drive that goes during a run loses nothing

**Files:**
- Create: `tests/server/test_drives.py`
- Modify: `S/modules/indexing/domain.py`, `S/modules/indexing/application.py`, `S/modules/subjects/application.py`
- Test: also `tests/server/test_scan.py`, `tests/server/test_ignore_rules.py`, `tests/server/test_handlers.py`

**Interfaces:**
- `domain.under(relative_path: str, unlisted: Collection[str]) -> bool`: whether the path is one of `unlisted` or lies below one, compared by path parts.
- `domain.SourcePlan.unlisted: frozenset[str]`, and `plan_source(..., unlisted: Collection[str] = frozenset(), ...)`.
- `application.Walk.unlisted: dict[str, str]`: each folder that can't be listed and each file that can't be looked at, with its cause, sorted by path. `application.Walk.folders: dict[Path, os.stat_result | None]`: `_folder` of the root and of each folder it entered, from before each was listed.
- `application._BLOCK_DEVICES = Path("/sys/dev/block")`, `_plugged(st: os.stat_result) -> bool`, `_same_drive(folder: Path, before: os.stat_result | None) -> bool`, `_stayed(root: Path, before: os.stat_result | None) -> bool`. `_folder(root)` exists and stays the only way these functions look at a folder, because the tests replace it.
- `application.walk_source(root: Path, rules: IgnoreRules | None = None, before: os.stat_result | None = None) -> Walk | None`. `before` is what the root was when the run began. Without it, the walk looks at the root itself.
- `application._scan(sources, recorded, indexed, checked, folders: Mapping[str, os.stat_result | None])`.
- `application.check_rules(folders: Mapping[str, Path], before: Mapping[str, os.stat_result | None] | None = None)`. Without `before` it looks at the folders itself when it begins, so the calls in `test_ignore_rules.py` stay as they are.

**Behavior.**
- `_plugged`: True when `_BLOCK_DEVICES` is no folder or `os.major(st.st_dev)` is 0 (a network folder or Btrfs). Otherwise whether `<_BLOCK_DEVICES>/<major>:<minor>` exists. Ask for the folder first: Windows has no `os.major`.
- `_same_drive`: `_folder(folder)` and `before` are both there, their `st_dev` is equal, and `_plugged` says yes to the new one.
- `_stayed`: `_reachable(root)` first, then `_same_drive(root, before)`. The device is asked about last, because Linux can answer a listing just before it notices the pull.
- `walk_source` compares the root with `before`, or without one with `_folder` of it from just before the walk. It notes `_folder` of each subfolder it will enter while it handles the folder above. After `os.walk` has listed a folder, one that can't be entered or isn't on the `_same_drive` goes into `unlisted` with "cannot list folder — check its permissions, or whether its drive is plugged in", and nothing in it is read. The root in `unlisted` still gives None.
- Each file gets one `os.lstat`, after the hidden and ignored names are left out. A link goes to `symlinks`. A regular file goes to `files`, or to `outside` when it resolves outside the root. Anything else is left out, as today. If the look fails: a `FileNotFoundError` while the file's folder `_stayed` means that the file was deleted, so it is left out. Everything else puts it into `unlisted` with `cannot look at the file: <strerror>`.
- `check_rules` keeps a folder's rules, and its faults, only if the folder still `_stayed` after they were read. It asks only `_reachable` there today, so an error while the drive goes would fail the whole job, and an empty folder left behind would count as a folder without rules.
- `plan_source` and `_reconciliation_targets` use `under` where they compare with `u + "/"` today, so a file that is itself in `unlisted` keeps its record too.
- `_scan` passes `folders[source.name]` to `walk_source` as `before`: a drive that is out only while its folder is listed leaves an empty folder, which would pass for the course if the walk compared it with a look of its own. It compares each source with `folders[source.name]` instead of a look of its own, and reports every entry of `walk.unlisted` as `failed` with its cause. It asks `os.path.isdir(source.path)` where it asks `source.path.is_dir()` today.
- `_scan` gives `plan_source` a function around `digest`. If `digest` raises an `OSError` and the file's folder has not `_stayed` what it was in `walk.folders`, the file goes into `walk.unlisted` with `cannot read: <strerror>`. Such a file is left out of the plan's `files` and is in its `unlisted`, so its row and passages stay and it is reported once. A file that can't be read while its folder stayed is `UNREADABLE`, as today.
- `SourceIndexer.run` collects the folder that each chosen source will read, which is the mirrored one for a mirror, notes `_folder` of all of them off the event loop, and only then calls `check_rules`, which gets them as `before`. After a mirror was put in place, `folders[source.name]` becomes `_folder(source.path)`, the new copy.
- In `S/modules/subjects/application.py`, `_source_presence` and `link_source` ask `os.path.isdir` and `os.path.isfile`.

**The stand-in.** No test can pull a drive. `test_drives.py` gets a class `Drive(at, monkeypatch, leaves_folder=True)` whose `pull()` renames the folder `at` to a hidden sibling and, with `leaves_folder`, makes an empty folder at its place. It replaces `application._folder`, so that while the drive is out the folder at `at` reports `st_dev + 1`, as a mount point does on macOS. `plug_in()` undoes it. Helpers call a function at one moment: right after `os.walk` yielded a given folder, just before `os.lstat` of a given file, or just before `application.digest` of a given file, whose time is changed first so that the scan reads it. Use `World`, `_statuses` from `tests/server/test_handlers.py`, and compare `catalog.materials("os")` and `rag.held` before and after for "nothing is lost".

- [ ] **Step 1: Write the failing tests** in `tests/server/test_drives.py`:
  - `test_a_course_folder_unplugged_during_a_run_loses_nothing`, for each of the moments "another is hashed" (a file of a source scanned earlier), "rules" (right after `application.read_rules` read them), "faulty rules" (the same, and `read_rules` gives a fault, as an error during the read does), "listed", "looked at" and "hashed", each with and without a folder left behind. The course is in `unavailable_sources`, the other source's file is `unchanged`, the course's rows and all passages are as before. After `plug_in()`, a run says `unchanged` for every file and sends nothing to RAG.
  - `test_rules_read_while_the_drive_was_out_are_not_used`: the course ignores `draft.md`. Its drive goes while an earlier source's rules are read and is back just before `application._scan`. The course is unavailable, and `draft.md` isn't indexed.
  - `test_a_course_folder_locked_during_a_scan_loses_nothing` (not as root, not on Windows): the course gets mode 0 right after it was listed. It is unavailable, nothing is lost, and once unlocked everything is `unchanged` and nothing is sent.
  - `test_a_folder_that_only_gets_a_new_inode_number_is_scanned`: `application._folder` gives another `st_ino` at each call. Every file is `indexed`.
  - `test_a_folder_whose_device_is_gone_is_unavailable` (not on Windows): `os.major` gives 8, because a temporary folder can be on tmpfs or Btrfs, and `_BLOCK_DEVICES` points to a temporary folder that holds the course's `8:<minor>`. Right after the course was listed, that entry goes and one file is deleted without an error. The source is unavailable and nothing is lost. Then, with `os.major` giving 0, a run without the entry scans the folder and says `missing` for the deleted file.
  - `test_a_file_that_cannot_be_looked_at_keeps_what_is_known_of_it`, for `EIO`, `EACCES` and `ENXIO`: that file is `failed` with `cannot look at the file: <os.strerror(code)>`, the other `unchanged`, rows and passages as before, and the next run says `unchanged` for both.
  - `test_a_file_gone_with_its_folder_is_not_deleted_but_one_gone_alone_is`: the folder `A` is renamed just before `A/a.md` is looked at, and the file is `failed` and kept. Later only the file goes at that moment, and it is `missing`.
  - `test_a_drive_inside_a_course_loses_nothing_once_the_scan_saw_it`, with the folders `0` and `usb` in the course: `usb` is a `Drive` that goes right after `usb` was listed, or right after `0` was. Statuses are `0/o.md` `unchanged` and `usb` `failed`, nothing is lost, and with the drive back everything is `unchanged`.
  - `test_a_drive_that_was_out_for_the_walk_alone_loses_nothing`: the course holds `a.md`, `draft.md` and rules that ignore `draft.md`. `walk_source` is replaced by a function that, on its first call, calls `pull()`, the real one and `plug_in()`, and after that only the real one. The course is unavailable and nothing is lost.
  - `test_files_hashed_while_their_drive_was_out_keep_their_records`, for a drive at `usb` in the course that goes just before `usb/a.md` is hashed and stays out, and for the course's own drive that goes then and is back just before `usb/r.md` is hashed. `usb/a.md` is `failed`, `0.md` and `usb/r.md` are `unchanged`, the row of `usb/a.md` and all passages are as before, and the next run with the drive back says `unchanged` for all and sends nothing.
  - `test_a_file_hashed_after_its_folder_was_locked_keeps_its_record` (not as root, not on Windows): the folder `A` gets mode 0 just before `A/a.md` is hashed. That file is `failed`, `r.md` is `unchanged`, rows and passages are as before, and once unlocked everything is `unchanged` and nothing is sent.
  - `test_a_folder_below_a_locked_one_is_unavailable` (not as root, not on Windows): a course below a folder with mode 0, and another folder in the same course. `source_availability` says False and True, the run indexes the other folder and lists the first as unavailable, and `link_source` of it raises `FolderNotFound`.
  - `test_a_new_file_that_cannot_be_looked_at_is_reported_and_indexed_later` (Review Focus 2): `failed` in the first run and no row for it, `indexed` in the second.
  - In `tests/server/test_scan.py`, `test_a_file_that_cannot_be_looked_at_shields_no_other_name` (Review Focus 1): `plan_source` with nothing on disk, records of `a.md`, `a.md.txt` and `b/c.md`, and `unlisted=["a.md", "b"]` plans only `a.md.txt`, as `MISSING`.
  - In `tests/server/test_ignore_rules.py`, `test_a_file_that_cannot_be_looked_at_keeps_its_evidence`: `os.lstat` of `corpus/b.txt`, which the topic of `_mapped` cites, raises `EIO`. `b.txt` is `failed`, the other two are `unchanged`, and `_kept` gives the same as before, the evidence still `current`.
- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_drives.py tests/server/test_scan.py tests/server/test_ignore_rules.py -q`. On `main` files are lost, or the job fails, or a file that can't be looked at reads `unchanged`, or a name is missing from `application`. Some pass already, because 5b1 covers part of this: `test_a_course_folder_locked_during_a_scan_loses_nothing`, `test_a_folder_below_a_locked_one_is_unavailable` on 3.14, and in `test_a_course_folder_unplugged_during_a_run_loses_nothing` every case without a folder left behind and the cases "listed", "looked at" and "hashed" with one.
- [ ] **Step 3: Implement.** Domain first, then the walk, the scan and the run. `_mirror` keeps its message for now and takes the first key of `walk.unlisted`.
- [ ] **Step 4: Change the tests that pin the old shape:** in `test_scan.py`, `test_the_walk_reports_a_folder_it_cannot_list` compares `list(walk.unlisted)` and `test_an_ignored_folder_is_not_entered` compares with `{}`. In `test_handlers.py`, `test_symlinks_unreadable_files_and_unlisted_folders_are_reported` expects the new sentence for the folder, and the stand-in for `check_rules` in `test_a_source_back_after_the_check_waits_for_the_next_run` takes and passes on `before`. In `test_ignore_rules.py`, `test_a_source_unplugged_during_a_scan_loses_nothing` makes `application._folder` report another device for the empty folder that it leaves, because only the device tells the two apart now, and its comment on the case "stat" says "after the walk looked at the file".
- [ ] **Step 5: Run** `uv run --locked pytest tests/server/test_drives.py tests/server/test_scan.py tests/server/test_ignore_rules.py tests/server/test_handlers.py tests/server/test_subject_commands.py -q`. All pass.
- [ ] **Step 6: Run the two files on Python 3.11,** in an environment of its own in your scratchpad: `UV_PROJECT_ENVIRONMENT=<scratchpad>/py311 uv run --locked --python 3.11 pytest tests/server/test_drives.py tests/server/test_scan.py -q`. All pass. Only these files: some extraction cache tests can't run on macOS with uv's Python 3.11.
- [ ] **Step 7: Commit** as `fix(indexing): keep what is known of files a pulled drive hides`.

### Task 2: A copy is whole or isn't made

**Files:**
- Modify: `S/modules/indexing/application.py`, `S/modules/jobs/ports.py`, `S/modules/jobs/application.py`, `S/container.py`, `S/hosts/api.py`
- Test: `tests/server/test_drives.py`, `tests/server/test_scan.py`, `tests/server/test_job_runner.py`, `tests/integration/test_jobs_http.py`, `tests/security/test_trace_privacy.py`

**Interfaces:**
- Consumes: `_stayed`, `Walk.unlisted` and the `folders` of `SourceIndexer.run` from Task 1.
- `application.holds_a_file(root: Path) -> bool`, and `SourceIndexer.refuse_empty(self, folder: Path) -> None` (async), which raises `CopyFailed(f"{folder} holds no file to index — nothing was copied")`.
- `jobs.ports.CopyCheck`, a `Protocol` with `async def refuse_empty(self, folder: Path) -> None`. `EnqueueIndexHandler(runner, subjects, copies: CopyCheck)`.
- `SourceIndexer._mirror(self, subject, source, folder, before: os.stat_result | None, cancel, rules)`.

**Behavior.**
- `holds_a_file` walks without following links, leaves out hidden names, `IGNORED_DIRS` and links, and stops at the first regular file. Ignore rules don't count. If it finds none but a folder couldn't be listed or a file couldn't be looked at, it says True: the job names the cause.
- `EnqueueIndexHandler` calls `refuse_empty` before `link`, under the same admission, when the command copies and its folder is absolute and `os.path.isdir`. Any other path goes to `link`, which names what is wrong with it.
- `container.py` provides `SourceIndexer` as `AnyOf[SourceIndexer, CopyCheck]`. `_STATUS` gains `CopyFailed: 422`.
- What a failed copy says at its end: "the copy is unchanged" when the source's copy is there, else "nothing was copied". It holds for every message of `_mirror`, for `_unreachable` and for the full disk.
- `_mirror` checks in this order. The walk is None or the folder didn't stay: `cannot reach <folder> — is its drive plugged in? <kept>`. Something is unlisted: `<folder>/<path>: <cause>; <kept>`, for the first one. There is no file, and not because the rules left them all out: `<folder> holds no file to index — <kept>`, whether or not a copy exists. If the walk without the rules, which tells whether they left every file out, finds no file but has something unlisted, that is named instead, as above. Both walks get `before`. After the second the first check is made again: None, or a folder that didn't stay, is `cannot reach …`. An `OSError` while files are copied: the full disk as today, else `cannot reach …` when the folder didn't stay, else `could not copy …` as today.

- [ ] **Step 1: Write the failing tests.**
  - `test_drives.py::test_a_drive_that_goes_during_a_copy_leaves_the_copy_as_it_was`, when the folder was listed, when a file is looked at and when one is copied (`application._copy`), each with and without an earlier copy. `Copied` and `_snapshot` are in `tests/server/test_scan.py`. The message is exactly `cannot reach <folder> — is its drive plugged in? the copy is unchanged`, or `… nothing was copied`. No staging folder stays. The earlier copy has the same bytes and times, or there is none.
  - `test_drives.py::test_a_copy_names_a_locked_folder_that_its_rules_leave_out` (not as root, not on Windows): the only file is `locked/a.md`, the rules are `locked/`, and `locked` has mode 0. The mirror raises `CopyFailed` with `<folder>/locked: cannot list folder — check its permissions, or whether its drive is plugged in; nothing was copied`. Unlocked, it succeeds without files.
  - `test_drives.py::test_a_drive_that_was_out_for_the_walk_alone_loses_nothing` gains the parameter `copy`. With it the run is a mirror over an earlier copy. It raises `CopyFailed` matching `cannot reach .* the copy is unchanged`, and the copy is as before. Without the comparison, the copy would be replaced by one that holds only the rules.
  - `test_drives.py::test_a_drive_that_goes_while_the_rules_are_doubted_is_named`: the only file is `a.md` and the rules are `*.md`. The drive goes when `walk_source` is called without rules. The mirror raises `cannot reach <folder> — is its drive plugged in? nothing was copied`.
  - `test_drives.py::test_a_copy_that_had_read_every_file_is_complete`: the drive goes right after `application._copy` copied the last file, `r.md`. The mirror succeeds and the copy holds both files.
  - `test_drives.py::test_a_drive_inside_a_course_loses_nothing_once_the_scan_saw_it` gains the parameter `copy`. With it the run is a mirror: it raises `CopyFailed` matching `usb.*the copy is unchanged`, the copy is as before, and with the drive back a mirror succeeds with everything `unchanged`.
  - `test_jobs_http.py::test_a_copy_of_a_folder_without_a_file_is_refused_and_writes_nothing`, for an empty folder, hidden files (`.notes.md` and `.git/a.md`), a link to a file, and `node_modules/a.md`: 422, the detail is the message, no `subjects/demo`, no job.
  - `test_jobs_http.py::test_a_copy_through_a_link_or_of_ignored_files_is_not_refused`: the path is a link to a folder whose rules ignore `*.md` and whose only file is `deep/er/a.md`. The first copy succeeds without items, and the copy holds only `.groundly/ignore`.
  - `test_jobs_http.py::test_a_copy_that_exists_stays_when_its_folder_is_emptied`: 422, the copied file is still there, and there is one job.
  - `test_jobs_http.py::test_a_copy_of_no_folder_names_that_instead` (Review Focus 3), for a file, a missing path and `course`: the answers with `"copy": true` and `"copy": false` have the same status, not 202, and the same body, without "holds no file".
  - `test_jobs_http.py::test_a_copy_whose_only_files_cannot_be_listed_names_their_folder` (Review Focus 4, not as root, not on Windows): the job fails with `<folder>/locked: cannot list folder — check its permissions, or whether its drive is plugged in; nothing was copied`. With the folder unlocked, the same request succeeds and the copy holds the file.
- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_drives.py tests/integration/test_jobs_http.py -q -k "copy or drive_inside or doubted or walk_alone"`. The refusals come back as 202, and the messages end in "the copy is unchanged". These pass already after Task 1 and hold down what must stay: the cases without `copy` of the two tests that gain it, `test_a_drive_inside_a_course_loses_nothing_once_the_scan_saw_it` with `copy`, `test_a_drive_that_goes_during_a_copy_leaves_the_copy_as_it_was` for "listed" with an earlier copy, `test_a_copy_that_had_read_every_file_is_complete`, `test_a_copy_of_no_folder_names_that_instead` and `test_a_copy_through_a_link_or_of_ignored_files_is_not_refused`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Change the tests that pin the old behavior.** In `test_scan.py`, `test_an_empty_folder_fails_while_the_copy_holds_files` becomes `test_an_empty_folder_is_never_copied`: the first mirror of an empty folder raises `CopyFailed` with "nothing was copied" and leaves no copy and no staging, and the rest stays. This is also criterion 9. In `test_job_runner.py`, the five places that build `EnqueueIndexHandler` pass a small fake whose `refuse_empty` accepts every folder. In `test_trace_privacy.py::test_export_and_import_spans_carry_no_path_name_or_text`, the failed job comes from a file with mode 0 instead of an emptied folder. After the file is deleted, the same request is refused with 422 and `SECRET_folder` in its text, and the retry is of the job that failed. Its spans still hold no marker.
- [ ] **Step 5: Run** `uv run --locked pytest tests/server/test_drives.py tests/server/test_scan.py tests/server/test_job_runner.py tests/server/test_ignore_rules.py tests/integration/test_jobs_http.py tests/integration/test_current_files.py tests/security/test_trace_privacy.py tests/architecture/test_import_contracts.py tests/architecture/test_module_api.py -q`. All pass. Repeat Task 1's step 6.
- [ ] **Step 6: Commit** as `fix(indexing): refuse a copy without files, and keep the copy when a drive goes`.

### Task 3: Export leaves alone what it didn't make

**Files:**
- Modify: `packages/client/src/groundly_client/__init__.py` (`Client.export`), `apps/cli/src/groundly_cli/app.py` (`export`)
- Test: `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- `Client.export(self, subject: str, to: Path, parts: str | None = None, replace: bool = False) -> None`.
- The CLI's `to` option becomes `str | None`, because `Path` drops the ending of `backups/` and `backups/.`.

**Behavior.**
- The bundle is still written under a temporary name beside the target. The last step is, with `replace`, `os.replace`. Without it, on Windows, `os.rename`, which refuses a name that is taken. Without it elsewhere, `to.open("xb").close()` and then `os.replace`. A hard link or an exclusive rename isn't an alternative: exFAT and FAT32 have neither.
- A `FileExistsError` becomes `GroundlyError`: `<target> appeared while the bundle was written, and was left alone — export again, or choose another place with --to`. The `finally` that deletes the temporary file stays, and nothing else is ever deleted.
- In the CLI: when `--to` is no folder, the folder that must exist is the path itself if `os.path.basename(to)` is `""` or `"."`, else its parent. If it isn't `os.path.isdir`, the command fails with `no folder at <folder> — check the path` before it asks Core anything. The target counts as there when `os.path.lexists` says so, so a broken link is asked about. `replace` is true with `-y`, whether or not something was there, and after a yes. It is false only when nothing was there and there was no `-y`.

- [ ] **Step 1: Write the failing tests.**
  - `test_client.py::test_an_export_leaves_alone_what_appeared_meanwhile`, for a file, a folder and a broken link that a chunk of the response puts at the target: the exact message, only the target's name in the folder, its content or link as it was, and nothing written through the link.
  - `test_client.py::test_a_yes_covers_a_file_that_appeared_meanwhile`: with `replace=True` the only file holds the bundle.
  - `test_client.py::test_an_export_whose_last_move_fails_deletes_only_its_own_file` (not on Windows): `os.replace` writes `theirs` to the target and raises `PermissionError`. "could not write" is raised, and the only file holds `theirs`.
  - `test_cli.py::test_to_a_folder_that_is_not_there_is_refused`, for `backups/`, `backups/.` and `gone/apd.groundly`: exit code 1, no call of the exporter, nothing written, `no folder at backups — check the path` (and `gone`).
  - `test_cli.py::test_a_target_below_a_locked_folder_is_refused` (criterion 6, not as root, not on Windows): `<locked>/in/apd.groundly` gives `no folder at <locked>/in — check the path`.
  - `test_cli.py::test_a_broken_link_at_the_target_is_asked_about`: the answer `n` gives exit code 1 and no export.
- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/client/test_client.py tests/cli/test_cli.py -q -k "export or folder or target or yes_covers"`. The file is overwritten, `replace` is unknown, and `backups/` writes a file. These pass already: `test_an_export_whose_last_move_fails_deletes_only_its_own_file`, `test_a_target_below_a_locked_folder_is_refused` on 3.14, and the case `gone/apd.groundly` of `test_to_a_folder_that_is_not_there_is_refused`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Change** `FakeExporter.export` in `test_cli.py` to take and record `replace`, and the two comparisons with `exporter.calls` that hold a tuple, in `test_export_prints_what_the_bundle_holds_and_writes_it_here` and `test_to_a_folder_writes_the_bundle_inside_it`: their fourth value is `False`. `test_an_existing_file_is_replaced_only_after_a_yes` also asserts that the fourth value is `True` after the answer `y`, after `-y`, and after `-y` with nothing at the target.
- [ ] **Step 5: Run** `uv run --locked pytest tests/client/test_client.py tests/cli/test_cli.py -m "not slow" -q`. All pass. Run the new tests of `test_client.py` and `test_cli.py` on Python 3.11 too, as in Task 1's step 6.
- [ ] **Step 6: Commit** as `fix(export): never overwrite a file that appeared meanwhile`.

### Task 4: `groundly stop` returns when Groundly has ended

**Files:**
- Modify: `S/__main__.py`, `packages/contracts/src/groundly_contracts/runtime.py`, `apps/cli/src/groundly_cli/app.py` (`stop`)
- Test: `tests/contracts/test_runtime.py`, `tests/server/test_bind.py`, `tests/integration/test_core_process.py`

**Interfaces:**
- `runtime.stopped(info: StartInfo) -> bool`: whether the Core that `info` names has ended.
- `groundly_cli.app._STOP_SECONDS = 30`. Core's own longest end is about 21 s: 5 s for open requests, then up to 5 s for each of three services.

**Behavior.**
- **The port.** `_bind` also calls `sock.listen()`, inside the `try` that holds `bind`: Linux lets two programs bind and refuses the second one there. `SO_REUSEADDR` is set only where `os.name` isn't `nt`, as asyncio does, because on Windows it lets two programs hold one port. `_serve` gives uvicorn `sock.dup()`, because uvicorn closes what it gets, and `sock` stays open until the process is gone. `main` says `port <N> is in use — another program holds it, or Groundly is still stopping`.
- **The end of `main`.** The coroutine runs as `asyncio.Runner().run(...)` on a runner that is never closed: `asyncio.run` and closing it both wait for the threads. The exit code starts at 1. It is what `_serve` returns after a normal end, and 0 after `KeyboardInterrupt`. A `RuntimeError` prints its text to stderr, as today. Any other `BaseException` is logged. After all of them, in this order: `shutdown_tracing()`, `remove_start()`, `os._exit(code)`. `_serve` no longer calls `remove_start()`. The refusals before Core serves (`ConfigError`, already running, port in use) stay `sys.exit`.
- **When uvicorn gives up.** uvicorn ends a failed start with `sys.exit(3)`. A `SystemExit` in a task leaves the event loop at once, and since the runner is never closed, `_serve`'s `finally` wouldn't run and the services would stay for a moment. So the task that serves is a small coroutine of its own that catches `SystemExit` around `server.serve(...)` and returns its code, or 1 if that is no number. Otherwise it returns 0, and `_serve` returns what it returned. Nothing is logged for it, because uvicorn has said why: the last line of the log, which `groundly start` shows, stays "Application startup failed. Exiting."
- **`stopped`.** If the file names another Core, True: a later one has started. On Windows, False while `read_start()` finds a Core. Otherwise True, after deleting the file if it still names `info`, because the signal ends Core outright there and it never deletes the file itself. Elsewhere it connects to `127.0.0.1:<info.port>` with a timeout of 1 s: only `ConnectionRefusedError` means True. A connection, a timeout or any other `OSError` means that the port is held, so False. It never deletes the file there.
- **`stop`** sends the signal as today, then asks `stopped(info)` every 0.2 s. After `_STOP_SECONDS` it fails with `Groundly did not stop within 30 s — process <pid> is still ending. Wait before you start it again.` and leaves `start.json`. The 30 is the value of `_STOP_SECONDS`. It no longer deletes the file itself.

- [ ] **Step 1: Write the failing tests** of the parts:
  - `test_runtime.py::test_a_core_has_stopped_once_its_port_is_free`: not while the fixture `answering` serves, and stopped for a `StartInfo` with this test's own live process ID and a free port, which stands for a dead process that nobody has collected.
  - `test_runtime.py::test_a_core_that_takes_no_connection_has_not_stopped`: a socket with `listen(1)` whose queue 16 non-blocking clients fill. The test first shows that a plain connection to it runs into a `TimeoutError`.
  - `test_runtime.py::test_a_later_cores_file_is_left_alone`: `stopped` of an older `StartInfo` is True and the bytes of `start.json` don't change.
  - `test_bind.py::test_a_port_is_held_from_the_moment_it_is_bound`: after `_bind(port)`, and after closing a `dup()` of its socket, a plain connection to the port succeeds and a second `_bind(port)` gives None. The connection shows that the socket listens. macOS refuses the second bind even without that.
- [ ] **Step 2: Write the failing tests with a real Core** in `tests/integration/test_core_process.py`, which is marked `slow` as a whole. A helper `_stop_ends_everything(groundly)` notes Core and all its children, runs `groundly stop`, and asserts exit code 0 with the output `Groundly stopped`, that none of the processes is alive, that no file in the home changes its size or time during the next second, and that `start.json` is gone.
  - `test_stopping_core_leaves_no_service` uses that helper in place of its own stop and wait. This is the idle case.
  - `test_a_stop_ends_core_while_it_hashes_a_large_file`: a sparse `lecture.md` of 60 GB (`truncate`), stopped 1 s after its job runs. After the next start the job is `interrupted` with the reason `server stopped` and has no items.
  - `test_a_stop_during_a_copy_leaves_no_part_of_it`: 4,000 small files with `copy=True`, stopped when the first one is in `transfers/copy-*`. After the next start the job is `interrupted`, no `copy-*` is left, and the copy is missing or has 4,000 files. A retry gives all 4,000.
  - `test_a_stop_during_an_export_cuts_it_off`: Core runs from `python -c` with `groundly_server.modules.sharing.adapters._copy` replaced by a sleep of 120 s. The home holds a course `apd` with one indexed file, written as `test_a_client_gone_before_the_first_byte_leaves_no_staging_folder` does; move that seeding into a helper that both use. `groundly export apd --to <folder> --parts materials` runs in a thread, and the stop comes when the bundle is in `transfers/export-*/`. The CLI ends with exit code 1 and "Groundly isn't running", the target folder is empty, and after the next start `transfers/` is empty.
  - `test_a_start_during_a_stop_is_refused_and_two_starts_give_one_core`: all three services run, RAG through an index job and the other two through `GET /api/runs/agents`, and are suspended (`psutil`). Core then waits 5 s for each, long after it stopped serving. `groundly stop` runs in a thread. Once `/api/status` no longer answers, a `groundly start` fails with "Groundly is still stopping" while the first Core is still alive. The stop succeeds. Then two starts at the same moment leave exactly one `groundly_server` process with this `GROUNDLY_HOME`, the one in `start.json`. Don't suspend Core itself: `stop` asks it first, and would find that nothing runs.
  - `test_a_stop_that_runs_out_of_time_names_the_process`: through `CliRunner` with `_STOP_SECONDS` set to 1. Core is stopped with `SIGSTOP` just before it gets the signal. Exit code 1, the message with "within 1 s" and the process ID, and `start.json` stays. At the end, also when an assertion failed, the test resumes Core (`SIGCONT`) and waits until it has ended from the signal it got. psutil uses `os.kill` too, so patch the CLI's `os.kill` only around the command.
  - `test_a_core_that_fails_while_it_serves_ends_and_cleans_up`, for `RuntimeError`, `OSError` and `SystemExit`: Core runs from `python -c` with `uvicorn.Server.main_loop` replaced by one that waits for a file `fail` in the home, starts a thread that sleeps 120 s and raises. The test starts the bridge and the sandbox with `GET /api/runs/agents`, notes Core's children and writes the file. Core ends within 60 s with an exit code other than 0. At that moment none of the children is alive and `start.json` is gone.
  - `test_a_core_that_cannot_start_says_why_and_leaves_no_file`: `FileRegistry.recover` raises `OSError`. The exit code is 3, stderr ends with "Application startup failed. Exiting.", and there is no `start.json`. This holds today and must stay.
  - `test_stop_is_not_held_up_by_an_open_event_stream` also runs `groundly start` right after the stop, while the stream is still open. It succeeds (Review Focus 5).
- [ ] **Step 3: Watch them fail.** `uv run --locked pytest tests/contracts/test_runtime.py tests/server/test_bind.py -q`, and the real ones one after the other with `uv run --locked pytest tests/integration/test_core_process.py -q -k "stop or start or fails"`. Run the second in the background or with a limit of 10 minutes: before the change several tests wait until they run out of time. `stopped` doesn't exist, Core is alive after the stop, and a second Core starts beside the first. The cases "open event stream" and "cannot start" pass already.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** `uv run --locked pytest tests/contracts/test_runtime.py tests/server/test_bind.py tests/cli/test_cli.py tests/bench/test_retrieval_metrics.py -q` and `uv run --locked pytest tests/integration/test_core_process.py -q` as two commands side by side. All pass, and `test_a_taken_port_is_named_and_leaves_no_start_json` passes unchanged.
- [ ] **Step 6: Commit** as `fix(core): end at once on a stop, and let stop wait for it`.

### Task 5: Removing a course survives a stop

**Files:**
- Modify: `S/modules/subjects/adapters/files.py` (`FileRegistry.remove`)
- Test: `tests/server/test_subject_registry.py`, `tests/integration/test_core_paths.py`

**Behavior.** `remove` still deletes the set-aside folders first, and still only unlinks a course folder that is itself a link. A real folder is renamed into a new `self.transfer("removed")` under its own name, and that transfer folder is then deleted. `recover()` already deletes unknown entries of `transfers/` at the next start, so nothing else changes. If the rename fails, the course is still whole, and the error is reported as today.

- [ ] **Step 1: Write the failing tests.**
  - `test_subject_registry.py::test_a_removal_that_is_cut_off_is_finished_by_the_next_start`: `files.shutil.rmtree` raises a `BaseException` of the test's own. The course is in no list and `leftover` finds nothing. A new course of the same name can be written. `recover()` then keeps the new course, empties `transfers/`, and the old course's linked folder is byte for byte as before: compare paths, bytes and times with `_snapshot` from `tests/server/test_scan.py`.
  - `test_subject_registry.py::test_a_failed_delete_is_reported_and_the_course_is_gone`: `rmtree` raises `PermissionError`, which reaches the caller. The course is in no list, and `recover()` empties `transfers/`.
  - `test_core_paths.py::test_a_removal_cut_before_the_folder_moves_is_ended_by_the_next_command`, for `index` and `remove`. An indexed course; `FileRegistry.remove` raises once, after the index is dropped. The course is still listed. Then either `index` without a path indexes the file again and a search finds it, or a second remove answers 200 and the course is gone from the list and from `subjects/`. In both the linked folder is byte for byte as before: compare paths, bytes and times.
- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/server/test_subject_registry.py tests/integration/test_core_paths.py -q -k "removal_that_is_cut or failed_delete or removal_cut"`. The first two fail, because the course is still in the list. The third passes already: it holds down what the spec promises of the first half.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run --locked pytest tests/server/test_subject_registry.py tests/server/test_subject_commands.py tests/integration/test_core_paths.py tests/security/test_linked_folders.py -q`. All pass, `test_remove_reports_a_failed_delete` unchanged.
- [ ] **Step 5: Commit** as `fix(subjects): remove a course in one step`.

### Task 6: The same tests on Windows

**Files:**
- Modify: `.github/workflows/ci.yml` (job `windows`), `tests/server/test_scan.py`

- [ ] **Step 1: Let the tests load there.** Windows has no `os.geteuid`. In `test_scan.py`, the two `skipif` marks that call it while the file is imported become `os.name != "nt" and os.geteuid() == 0`. Every mark in `test_drives.py`, `test_client.py` and `test_cli.py` that calls it asks `os.name == "nt"` first. Nothing else those test files import may need a module that Windows lacks, such as `fcntl` or `resource`.
- [ ] **Step 2: Add to the pytest command of the job `windows`:** `tests/server/test_drives.py`; from `tests/client/test_client.py` the tests `test_export_writes_under_a_temporary_name_then_renames`, `test_an_export_leaves_alone_what_appeared_meanwhile`, `test_a_yes_covers_a_file_that_appeared_meanwhile`, `test_a_refused_export_leaves_no_file`, `test_a_cut_off_export_leaves_the_old_file_and_is_not_named_a_missing_server` and `test_an_export_to_a_folder_that_is_not_there_is_named`; from `tests/cli/test_cli.py` the tests `test_to_a_folder_that_is_not_there_is_refused`, `test_an_existing_file_is_replaced_only_after_a_yes` and `test_a_broken_link_at_the_target_is_asked_about`. The other two new ones, about the last move and a locked folder, can't happen there. Each as `file::test`. Name no folder, because `tests/architecture/test_ci_matrix.py` allows one job per folder. The step's name becomes "Test staging, the cache, drives and export".
- [ ] **Step 3: Check it here** with the job's whole command and `--collect-only -q`: every name is found. Then `uv run --locked pytest tests/server/test_scan.py tests/architecture/test_ci_matrix.py -q`. No Windows computer is at hand, so the first real run is the PR's CI, and a failure there goes to the run's `fix-ci` step. A test that can't work on Windows for a reason of the system, such as links without the right to make them, gets a `skipif` with that reason, never a weaker assertion.
- [ ] **Step 4: Commit** as `ci: run the drive and export tests on Windows`.

### Task 7: The documents say it is built

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (section 7), `docs/v2/architecture-map.md`, `docs/v2/parity.md`

- [ ] **Step 1: Section 7.** In "Merged from Phase 9", add above the row `9a`: `| [safe-files](2026-12-25-v2-phase-safe-files-design.md) | Lose nothing when a drive goes or Groundly stops | A course folder's drive that goes and stays out during a scan or a copy costs no record and no earlier copy, a copy without files is refused, export leaves alone a file that appeared meanwhile, `groundly stop` returns once Core has ended, and a removal survives a stop. |`. Above, because `activity` adds its row below `9a`, and two rows at the same place would conflict. The table of remaining work never named this phase, so it stays.
- [ ] **Step 2: The architecture map.** In the last table, below `9a`: `| [safe-files](../superpowers/specs/2026-12-25-v2-phase-safe-files-design.md) | Delivered: a run compares each folder's drive before and after reading it; Core holds its port until its process is gone and ends hard, so whatever it writes survives a cut; `groundly remove` goes through `transfers/`. |`.
- [ ] **Step 3: Parity.** Add to the decision and the tests of four rows, and keep what is there:
  - `groundly index`: "`safe-files` spec: a course folder's drive that goes and stays out during a run costs no record, and `--copy` refuses a folder without a file", with `tests/server/test_drives.py::test_a_course_folder_unplugged_during_a_run_loses_nothing` and `tests/integration/test_jobs_http.py::test_a_copy_of_a_folder_without_a_file_is_refused_and_writes_nothing`.
  - `groundly start`: "`safe-files` spec: `stop` returns once Core has ended", with `tests/integration/test_core_process.py::test_stopping_core_leaves_no_service` and `tests/integration/test_core_process.py::test_a_start_during_a_stop_is_refused_and_two_starts_give_one_core`.
  - `groundly remove`: "`safe-files` spec: a stop during a removal leaves nothing half removed", with `tests/server/test_subject_registry.py::test_a_removal_that_is_cut_off_is_finished_by_the_next_start`.
  - `groundly export`: "`safe-files` spec: a file that appears meanwhile is left alone", with `tests/client/test_client.py::test_an_export_leaves_alone_what_appeared_meanwhile`.
- [ ] **Step 4: Run** `uv run --locked pytest tests/architecture/test_parity_matrix.py -q`. All pass, and every link you added opens a file that exists.
- [ ] **Step 5: Commit** as `docs: settle safe-files in the roadmap and the parity matrix`.

### Task 8: Check it for real

**Files:** none. A fault found here is fixed with a test in the file of the task that owns it. Scripts and data stay in your scratchpad and are deleted at the end. This task needs a Mac.

- [ ] **Step 1: Prepare the drives.** Two disk images of 50 MB in your scratchpad: `hdiutil create -size 50m -fs APFS -volname sf-apfs <file>` and the same with `-fs ExFAT -volname sf-exfat`. Attach with `hdiutil attach -plist -nobrowse [-mountpoint <folder>] <image>` and keep the whole-disk device from the output. The pull is `hdiutil detach -force <that device>`. Detach only devices that you attached. If `hdiutil create` hangs for a minute, end that process and repeat it. Put a course on each: `A/a.md`, `B/b.md`, `r.md`.
- [ ] **Step 2: Pull them** (criterion 20). A script runs `SourceIndexer` as `World` and `_sql_world` in `tests/server/test_handlers.py` do, with a real `subject.db` in a new temporary home, and calls the pull at one moment through the helpers of `test_drives.py`, without its `Drive`. For APFS and exFAT each:
  - Criterion 1: the course folder is the drive. Pull it while an earlier source is hashed, and after the course is listed, when its last file is looked at and when that file is hashed. *Look for:* the source is unavailable, its rows and passages are the same as before, and the next run with the drive back says `unchanged` for every file and sends nothing.
  - Criterion 5: the drive is mounted at `usb` inside a course on the Mac's own disk, after a first run. Pull it after `usb` was listed and after a folder before it was. *Look for:* no record lost, and with `--copy` a failed job and the earlier copy the same byte for byte.
  - Criterion 8: a copy from the drive, pulled after the listing, at a look and at the first copied file, without and with an earlier copy. *Look for:* one of the spec's messages, nothing in `transfers/`, and no copy or the earlier one unchanged.
  - Ten runs over the healthy drive. *Look for:* never unavailable.
- [ ] **Step 3: Stop a real Core** (criteria 14, 15 and 19), in a new home on a free port, with `GROUNDLY_RAG_EMBEDDER=hash` and `GROUNDLY_RAG_EXTRACTOR=<absolute path of tests/rag/stub_worker.py>`, so it needs no models. Stop it with `groundly stop` in each case, and then check that Core and its services are gone, that no file in the home changes for a second, and that the next `groundly start` works and leaves no file in `transfers/`.
  - Three times while idle.
  - While it exports a course with a file of 1.5 GB of random bytes, seeded as in `test_a_stop_during_an_export_cuts_it_off`, once more than 50 MB are in `transfers/`. *Look for:* the target folder is empty and the CLI says that Groundly isn't running. Do it again with a `groundly start` one second after the stop: it is refused, or it returns once the first Core is gone.
  - While `groundly remove <course> -y` deletes a copied course of 200,000 empty files, 2 s in. Make that course with `FileRegistry` and files written straight under its `materials/`, not with `index --copy`. *Look for:* the course is in no list while and after, `transfers/` is empty after the start, and its name can be used again.
  - During an index job of `slowpages-1.txt` to `slowpages-6.txt`. *Look for:* the job reads interrupted.
- [ ] **Step 4: Time a scan** (criterion 21). 200 folders of 100 small files. One script, given a checkout's path, imports `groundly_server` from it, checks `application.__file__` to be sure, indexes the folder once with `_sql_world` and then times five runs in which all 20,000 files are `unchanged`. Compare this branch with `git archive origin/main` in your scratchpad, which has its own `uv sync --locked`. Run the two in turns, with nothing else busy. *Look for:* this branch's median is at most 10% above that of `main`. If something else used the machine meanwhile, the measurement doesn't count and is taken again.
- [ ] **Step 5: Leave nothing behind.** Detach what you attached, stop what you started and delete the images and the data. Put into the task's note and the commit message: the number of pulls and what each showed, how long each stop took, and both medians.
