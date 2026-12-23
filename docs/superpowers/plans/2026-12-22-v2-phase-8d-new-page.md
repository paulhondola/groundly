# Phase 8d — The new page Implementation Plan

Run with `/deliver`.

**Goal:** A student sees every course with what is happening in it from one sidebar, studies a course in three tabs, and sees Groundly's own state, in dark or in light.

**Architecture:** Core gains fields and one route in the modules that already own the data: file and run counts in `jobs`, failure causes and source modes in `subjects`, Study next and the standings of every course in `practice`, and how a service ended in `system`. The page gets one frame, `Sidebar`, in the root layout. Which line a course shows is one function without reads of its own. The home page, the files drawer and the breadcrumb go once every function they hold has its new place.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP, Mediary, Dishka, SQLAlchemy, SQLite, Pydantic, SvelteKit 3.5, Svelte 5, TanStack Query 6, Tailwind 4, bits-ui, pytest, Playwright for Python.

**Spec:** [Phase 8d design](../specs/2026-12-22-v2-phase-8d-new-page-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** none.

**Built on** `main` at `46a0ac2`, with Phases 8a and 9a. The decision changes the spec lists are committed with it.

Paul's check before the merge (spec acceptance 34) needs a real study session. It is not a task.

## Global Constraints

- Work from the repository root on this phase's branch. Read `AGENTS.md`, its three rule files and the spec first.
- Run Python only through `uv run --locked`. No task adds a Python or npm dependency.
- Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests use a temporary `GROUNDLY_HOME` and a free port. Never modify a linked file.
- No test starts a real agent or uses the network.
- `/s/<subject>`, "Test the whole course" and "Start test" keep their address and words, because the skills name them. `/s/<subject>/test` and `/s/<subject>/attempts/<id>` keep theirs.
- The page never asks `GET /api/runs/agents` unless a `RunButton` offers a run, and reads `GET /api/models` only while an index job is `running` with no file read. Both start services.
- One `EventSource` for each visible tab. The sidebar never reads `GET /api/jobs/{id}`.
- Nothing in the sidebar has the role `status` or `alert`. When Core is down the whole page has exactly one `role="alert"`.
- The page works when the browser refuses storage: every read and write of `localStorage` and `sessionStorage` is in a `try`.
- Course text, titles, causes and agent text are text nodes. No `{@html}`.
- Page words, exactly as in the spec's tables. A course is a "course" in the page's words and a `subject` in code.
- The MCP surface keeps its tools and parameters. The `outline` reply doesn't change. The `progress` reply gains `study_next`.
- `GET /api/status` stays under 4,096 bytes.
- Nothing from later phases: no agent choice or usage, no Share, backup or import form, no phone pairing, no activity log, no lab, no code questions.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it.
- A change under `apps/web` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`. `import/no-cycle` is an error there.
- Browser tests load the committed build, so build before running them.
- A test named in `docs/v2/parity.md` that is renamed or removed changes that file in the same commit. Its phase column takes a whole number, so this phase is `8`.
- Each task ends green on its own tests, on the tests named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the test and saw it fail for the stated reason.

## Review Focus

1. A run that waited ends after a job with a higher id, or a waiting run is cancelled after one failed. The failure still shows (Tasks 1 and 9).
2. A run ends between reading the live counts and reading the store. Its reply shows the stored counts, never null (Task 1).
3. One damaged database, in either all-courses read. The other courses still arrive, and no SQL reaches the page (Tasks 2 and 4).
4. A write run fails while the student takes a test of the same course. Its line shows, and its strip is on Map afterwards (Tasks 6 and 9).
5. Core stops during a test and returns. One alert, no lost answer, no reload (Task 10).

## File structure

`S/` is `apps/server/src/groundly_server/`, `W/` is `apps/web/src/`.

| Path | Holds |
| --- | --- |
| `packages/contracts/src/groundly_contracts/api.py` | The new fields and `Standings` |
| `S/modules/jobs/`, `subjects/`, `practice/`, `system/`, `S/infra/supervisor.py` | Core's additions |
| `W/app.css`, `W/app.html`, `apps/web/static/theme.js`, `W/lib/theme.svelte.ts` | Tokens and appearance |
| `W/lib/storage.ts` | Reading and writing the browser's storage without throwing |
| `W/lib/components/CopyField.svelte` | A command with a Copy button |
| `W/lib/courses/` | `standings.ts`, `seen.svelte.ts`, `download.svelte.ts`, `line.ts`, `Mark.svelte`, `CourseRow.svelte`, `Sidebar.svelte`, `AddCourse.svelte` |
| `W/lib/status/` | `queries.ts`, `StatusGroup.svelte`, `NotRunning.svelte`, `Problem.svelte` (every error text on the page) |
| `W/lib/course/` | `MapTab.svelte`, `PracticeTab.svelte`, `MaterialTab.svelte`, `StudyNext.svelte` |
| `W/lib/runs/RunStrip.svelte` | A run's state, taken out of `RunButton` |
| `W/routes/settings/+page.svelte` | Settings |
| `tests/browser/test_sidebar.py`, `test_status_group.py`, `test_course_tabs.py`, `test_settings.py`, `test_appearance.py` | The page's new tests |

---

### Task 1: Counts and the wider job list

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py` (`JobInfo`, the `RunInfo` docstring), `S/modules/jobs/ports.py`, `S/modules/jobs/adapters.py`, `S/modules/jobs/application.py`, `S/modules/jobs/__init__.py`, `S/hosts/api.py`, `S/container.py`, `tests/server/fakes.py` (its `JobStore`), `apps/cli/src/groundly_cli/app.py` (the comment about counts of a working run, and its wording for zero counts), `W/lib/jobs/JobsPanel.svelte`
- Test: `tests/server/test_job_runner.py` (`test_core_runs_jobs_through_the_mediator` reads `.job` from both replies), `tests/server/test_jobs_store.py`, `tests/server/test_run_lane.py`, `tests/integration/test_jobs_http.py`, `tests/integration/test_runs.py`

**Interfaces:**
- Produces in contracts:

```python
class FileCounts(_Strict):
    read: int
    failed: int

class JobInfo(_Strict):
    ...
    files: FileCounts | None = None  # index jobs, in the list and the detail
```

- Produces in `jobs/ports.py`, on `JobStore`:

```python
async def listed(self, limit: int) -> list[Job]: ...
async def file_counts(self, job_ids: Sequence[int]) -> dict[int, tuple[int, int]]: ...  # read, failed
```

- Produces on `JobRunner`: `live_counts(self) -> dict[int, dict[str, int]]`, the `gate_writes` so far of each working run by job id, from `_so_far`.
- `ListJobs` returns `list[ListedJob]` and `GetJob` returns `tuple[ListedJob, list[FileOutcome]]`, where `ListedJob` is a frozen dataclass with `job: Job` and `files: tuple[int, int] | None`.

**Behavior.**
- `listed(limit)` is the union, by id and in descending id order, of: the newest `limit` jobs; every job whose state isn't in `FINISHED`; and, for each group of subject, kind and flow, the job with the latest `finished_at`, then the higher id, among those `succeeded`, `failed` or `interrupted`. Use one statement with a `row_number()` window. `recent()` stays as it is, because `test_jobs_store.py` pins `recent(limit=1)`.
- `file_counts` is one grouped query on `job_items`: `read` counts `indexed`, `failed` counts `failed`. An index job without items has `(0, 0)`. Kinds other than index get None.
- The handlers call `live_counts()` before they read the store, and set `gate_writes` from it only on rows still `running` or `cancelling`. They build a changed copy with `dataclasses.replace` or a plain `Job`, never a mutation of a mapped object. `isolation` stays as stored.
- `_job_info` keeps dropping `cache_warnings` and `params`.
- `groundly jobs` and `JobsPanel` show no counts for a working run whose counts are all zero. Without that rule in this task, `countWords` would say "Stored no map" beside a working run.

- [ ] **Step 1: Write the failing tests**

In `test_jobs_store.py`: `test_the_list_keeps_unfinished_and_last_ended_jobs_beyond_the_limit`; `test_the_newest_ended_job_is_the_one_that_finished_last` (a run with id 1 that finishes after index job 2 and run 3); `test_a_cancelled_run_never_replaces_one_that_failed`; `test_file_counts_count_read_and_failed_only` (items indexed, unchanged, skipped, missing, failed). In `test_run_lane.py`: `test_live_counts_are_given_only_while_a_run_works`; `test_a_run_that_ends_during_the_read_shows_its_stored_counts` (a store whose read finishes the run first). In `test_jobs_http.py`: `test_the_list_counts_files_while_an_index_job_works`, with the `gated` fixture, before and after the end. In `tests/integration/test_runs.py`: `test_the_list_shows_what_a_working_run_has_stored`, with a script that submits a question and then sleeps.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_job_runner.py tests/server/test_jobs_store.py tests/server/test_run_lane.py tests/integration/test_jobs_http.py tests/integration/test_runs.py -q`. The new ones fail on the missing methods and field.

- [ ] **Step 3: Implement the store, the runner, the handlers and the route, regenerate the OpenAPI files, then change `JobsPanel` and build**

- [ ] **Step 4: Run the five files, `tests/browser/test_jobs_panel.py`, `tests/cli`, `tests/client`, `tests/contracts` and `tests/architecture` and see them pass**

Also change the exact `run` object in `test_jobs_http.py` only if its expected values changed.

- [ ] **Step 5: Commit**

`feat(jobs): count files and live run results in the job list`

### Task 2: Courses that can't hide each other, failed files and source modes

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py` (`SourceInfo`, `SubjectOutline`, new `FailedFile`), `S/modules/subjects/application.py`, `S/modules/subjects/domain.py`, `S/modules/subjects/ports.py`, `S/modules/subjects/__init__.py`, `S/modules/subjects/adapters/files.py`
- Test: `tests/server/test_subject_commands.py`, `tests/integration/test_core_paths.py`, `tests/integration/test_topic_map.py`

**Interfaces:**
- Produces in contracts:

```python
class FailedFile(_Strict):
    source: str
    path: str
    error: str | None

class SubjectOutline(_Strict):
    ...
    failed: list[FailedFile] = []

class SourceInfo(_Strict):
    ...
    mode: Literal["linked", "copied"] = "linked"
```

- Produces in `subjects/domain.py`: `failed_files(sources: Sequence[str], materials: Sequence[Material]) -> list[Material]`: status `failed`, the material's own `available` true, its source listed. In source order, then by path.
- Produces in `subjects/domain.py`, because a module's package may export functions only from its domain, and exported by the package: `UNREADABLE = "This course's data can't be read"` and `broken(name: str, error: Exception) -> BrokenSubject | None`, which Task 4 uses too. An error counts as named when its class is in one tuple beside it: `InvalidSubjectName`, `SourcesFileInvalid`, `StoreTooNew`.

**Behavior.**
- `broken()` returns None for `SubjectNotFound`. The named errors keep their text. Any other `Exception`, every other `ValueError` included, because JSON and Pydantic errors are `ValueError`s, is logged with its type name only, no message, and gives `UNREADABLE`. `asyncio.CancelledError` isn't an `Exception` and passes through.
- `ListSubjectsHandler` uses it for each course. Reading a removed course raises nothing: its files are missing and the reads return empty. So after each read, failed or not, the handler checks that the course's `manifest.json` is still there, and leaves the course out if it isn't.
- `FileRegistry` looks for a course's `manifest.json` with `os.stat`, in `manifest()`, in `manifests()` and in the check after a read, which is a new port method `present(subject: str) -> bool`, which takes the folder's name as it is and doesn't refuse one outside the charset. Only `FileNotFoundError` and `NotADirectoryError` mean that the course is gone. `Path.is_file()` can't be used: from Python 3.14 it also says False when permission is denied.
- In `manifests()` only, a manifest whose recorded name isn't text, or isn't its folder's name apart from case, or doesn't lead to that same folder (`os.path.samefile`; a missing path counts as another folder), becomes a `SourcesFileInvalid`. `manifest()` still returns it, because an import replaces such a course under its folder's own name.
- `FileRegistry.manifests()` turns any other `OSError` on one course's `manifest.json`, `sources.toml` or folder into an entry of its own, a frozen `Unreadable(name, error)`. The handler passes its error to `broken()`, so the reply says exactly `UNREADABLE` and holds neither the path nor the system's message. `SubjectCatalog.names()` still returns that course.
- `OutlineHandler` fills `failed`. The MCP tool `outline` builds its own reply and isn't changed. The test that compares the two drops the new key.
- `mode` comes from 9a's `Source.mode`.

- [ ] **Step 1: Write the failing tests**

`test_a_damaged_database_costs_only_its_own_course`, parametrized over a `subject.db` with a broken header and one with a broken body, asserting the other course is listed and the reply holds neither "SELECT" nor "sqlite"; `test_a_course_removed_during_the_list_is_left_out`; `test_an_unreadable_sources_file_costs_only_its_own_course` (make the read raise `PermissionError`, then `os.stat` on the manifest, and expect exactly `UNREADABLE` for both); `test_a_manifest_with_another_name_costs_only_its_own_course`, with a folder `apd copy` whose manifest names `apd` too; `test_a_value_error_without_a_name_keeps_its_text_out_of_the_reply`; `test_the_outline_names_failed_files_with_their_cause`; `test_a_deleted_failed_file_leaves_the_outline_and_one_on_an_unplugged_source_stays`; `test_sources_say_whether_they_are_linked_or_copied`; `test_the_mcp_outline_does_not_list_failures`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_subject_commands.py tests/integration/test_core_paths.py tests/integration/test_topic_map.py -q`

- [ ] **Step 3: Implement, then regenerate the OpenAPI files**

- [ ] **Step 4: Run the three files, `tests/server/test_subject_registry.py`, `tests/server/test_subject_catalog.py`, `tests/server/test_import.py`, `tests/integration/test_import_http.py`, `tests/cli`, `tests/contracts` and `tests/architecture` and see them pass**

- [ ] **Step 5: Commit**

`feat(subjects): isolate unreadable courses and name failed files`

### Task 3: How a service ended

**Files:**
- Modify: `S/modules/system/domain.py`, `S/modules/system/application.py`, `S/infra/supervisor.py`, `packages/contracts/src/groundly_contracts/api.py` (`RagStatus`, `ServiceStatus`)
- Test: `tests/server/test_supervisor.py`, `tests/server/test_system.py`, `tests/integration/test_core_process.py`

**Interfaces:**
- `Ended = Literal["asleep", "failed"]` in contracts. `WorkerState`, `RagStatus` and `ServiceStatus` gain `ended: Ended | None = None`, as the last field.

**Behavior.**
- The supervisor sets the cause and `ended` together through one helper. `asleep`: idle stop, unload, Core's own shutdown. `failed`: an exit noticed by `state`, by the next use, by the idle check or during a request, a failed spawn, and a failed start. None: never started, and once a start succeeded.
- A start that is cancelled leaves both as they were.
- `GetStatusHandler` carries `ended` for a stopped service and None in every other state. For the sandbox it sends None whenever `platform_support().cause` is set.
- It asks the three services with `asyncio.gather`. `Status` keeps its shape otherwise.
- `groundly status` prints what it prints today.

- [ ] **Step 1: Write the failing tests**

Extend the exact `WorkerState` comparisons in `test_supervisor.py` with the new value: crash and failed start `failed`, idle and unloaded `asleep`. In `test_system.py`: `test_status_says_how_a_service_ended`; `test_a_computer_without_a_sandbox_has_no_ending`; `test_three_silent_services_are_asked_together` (three `health()` that never answer; the reply comes in under 1.5 s); add `ended="failed"` to `test_status_fits_every_clients_probe`. In `test_core_process.py` (slow): the SIGKILL test also expects `failed`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_supervisor.py tests/server/test_system.py -q`

- [ ] **Step 3: Implement, then regenerate the OpenAPI files**

- [ ] **Step 4: Run both files, `tests/integration/test_core_process.py`, `tests/cli` and `tests/contracts` and see them pass**

- [ ] **Step 5: Commit**

`feat(system): say whether a stopped service is asleep or failed`

### Task 4: Study next and the standings

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `S/modules/practice/domain.py`, `application.py`, `ports.py`, `__init__.py`, `S/hosts/api.py`, `S/hosts/mcp.py` (the `progress` description only), `S/container.py`, `tests/server/practice_bank.py` (its fake `Files` gains `names()`)
- Test: `tests/server/test_practice_rules.py`, `tests/server/test_practice_results.py`, `tests/integration/test_practice_http.py`, `tests/integration/test_practice_tools.py`

**Interfaces:**
- Consumes `broken()` from `groundly_server.modules.subjects` (Task 2).
- Produces in contracts:

```python
class StudyNext(_Strict):
    id: int
    title: str
    last_practised_at: str | None

class SubjectProgress(_Strict):
    ...
    study_next: StudyNext | None = None

class Standing(_Strict):
    subject: str
    topics: int      # topics without subtopics; 0 means no map
    mastered: int
    awaiting_review: int

class Standings(_Strict):
    subjects: list[Standing]
    broken: list[BrokenSubject]
```

- Produces in `practice/domain.py`:

```python
def in_turn(leaves: Sequence[Topic], history: Sequence[Answer]) -> list[Topic]:
    """Never practised first, in map order, then practised longest ago."""

def study_next(topics: Sequence[Topic], history: Sequence[Answer], known: Mapping[int, Mastery]) -> Topic | None: ...
```

- Produces: query `GetStandings(Query[Standings])`, exported by the package, and `GET /api/progress`. No MCP tool. `Subjects.names() -> list[str]` in practice's port, which `SubjectCatalog` already implements.

**Behavior.**
- `draw` uses `in_turn` for its order and keeps its result for every input.
- `study_next` is the first leaf of `in_turn` with a usable question whose state isn't `mastered`.
- `last_practised_at` is the `submitted_at` of the last attempt, in stored order, that holds an answer with that `topic_id`. Never the maximum time, and never `reviewed_at`.
- `GetStandingsHandler` takes no admission. For each name it reads the bank's overview and the attempts and counts leaves, mastered leaves and awaiting answers by the same functions as `GetProgress`. It uses `broken()` for a failure, except that `ProgressUnreadable` keeps its text. It reads one course after another. A removed course's reads return empty and raise nothing, so the handler asks `names()` again at the end and leaves out every course that is gone.
- The tool's description gains one sentence: the reply names the topic to study next.

- [ ] **Step 1: Write the failing tests**

In `test_practice_rules.py`: `test_study_next_is_the_topic_a_whole_test_starts_with` (over several histories without a mastered topic); `test_study_next_skips_mastered_topics_and_topics_without_a_usable_question`; `test_study_next_is_none_when_nothing_is_left`. In `test_practice_results.py`: `test_last_practised_follows_attempts_not_clocks` (the later attempt has the earlier time); `test_standings_count_leaves_only`; `test_standings_need_no_admission` (hold the admission, and the read still answers). In `test_practice_http.py`: `test_a_broken_progress_file_costs_only_its_own_standing`; `test_a_damaged_subject_costs_only_its_own_standing`; `test_a_damaged_answer_keeps_its_error_text_out_of_the_reply`; `test_a_course_removed_during_the_standings_is_left_out`. In `test_practice_tools.py`: `test_the_tool_and_the_page_name_the_same_topic`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_practice_rules.py tests/server/test_practice_results.py tests/integration/test_practice_http.py tests/integration/test_practice_tools.py -q`

- [ ] **Step 3: Implement, then regenerate the OpenAPI files**

- [ ] **Step 4: Run the four files, `tests/architecture`, `tests/contracts` and `tests/security` and see them pass**

- [ ] **Step 5: Commit**

`feat(practice): name the topic to study next and give every course's standing`

### Task 5: Dark, light and Settings

**Files:**
- Create: `apps/web/static/theme.js`, `W/lib/theme.svelte.ts`, `W/lib/storage.ts`, `W/lib/components/CopyField.svelte`, `W/routes/settings/+page.svelte`, `tests/browser/test_appearance.py`, `tests/browser/test_settings.py`
- Modify: `W/app.css`, `W/app.html`, `W/routes/+layout.svelte`, `W/routes/+page.svelte` (a link to Settings; its `JobsPanel` goes), `W/lib/jobs/JobsPanel.svelte`, `W/lib/jobs/queries.ts`, every component with a hard-coded colour or a bare `border` class, `tests/browser/test_jobs_panel.py`

**Interfaces:**
- Produces `W/lib/storage.ts`: `read(key: string, area?: "local" | "session"): string | null`, `write(key, value, area?): void`, `remove(key, area?): void`. None of them throws.
- Produces `W/lib/theme.svelte.ts`: `type Mode = "system" | "dark" | "light"`, `theme.mode`, `theme.set(mode)`, `theme.follow(): () => void`.
- Produces `CopyField` with the props `text: string` and `label: string`. After a copy its button says "Copied" for two seconds. Where the clipboard is refused it selects the text and says "Selected, copy it".

**Behavior.**
- `app.css` binds the variant with `@custom-variant dark (&:where(.dark, .dark *));`, holds the spec's two token tables under `:root` and `.dark` with `color-scheme`, maps `sidebar`, `card`, `edge`, `track`, `accent` and `secondary` with their foregrounds, and gives bare `border` classes the border token.
- `static/theme.js` is a blocking script in the head, before the styles. It reads `groundly:theme` and the computer's setting, and sets the class `dark`. It works when storage is refused. `theme.follow()` keeps it true to a change of the computer's setting.
- The logo shows the light or the dark mark by the class.
- Settings has the three rows of the spec: Connect your agent with `groundly skill install`, Appearance with three choices as radio buttons, Activity with `JobsPanel`, whose region stays named "Jobs".
- `JobsPanel` offers Retry for every kind except `run`, and names an import job.
- All queries get `networkMode: "always"` as the client's default.

- [ ] **Step 1: Write the failing tests**

`test_appearance.py`: `test_a_stored_choice_beats_the_computers_setting`, for both directions, reading the class at `DOMContentLoaded`; `test_the_page_follows_the_computers_setting_live`; `test_refused_storage_still_gives_a_theme`; `test_every_token_pair_is_readable`, which reads the computed tokens of both themes and works out each contrast: `foreground`, `muted-foreground` and `destructive` on `background`, `sidebar`, `card`, `muted` and `border`, and `primary-foreground` on `primary`, all at least 4.5. `test_settings.py`: `test_settings_gives_the_command_to_connect_an_agent`; `test_a_refused_clipboard_selects_the_command`; `test_a_failed_import_can_be_retried_from_activity`. Point all 13 visits of the home page in `test_jobs_panel.py`, ten to `site.url` and three to `rc.url`, at `/settings`. Take the two assertions about materials out of `test_what_finished_while_the_stream_was_down_is_read_when_it_returns`: Task 7 tests them on Material.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_appearance.py tests/browser/test_settings.py tests/browser/test_jobs_panel.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser`, `tests/integration/test_page.py` and `tests/architecture` and see them pass**

- [ ] **Step 5: Commit**

`feat(web): add dark and light, and move jobs to Settings`

### Task 6: What was seen, and runs that can always be found

**Files:**
- Create: `W/lib/courses/seen.svelte.ts`, `W/lib/courses/line.ts` (its first part, `jobsOf`), `W/lib/runs/RunStrip.svelte`
- Modify: `W/lib/runs/RunButton.svelte`, `W/lib/map/TopicPanel.svelte`, `W/lib/runs/visit.svelte.ts`, `W/routes/+layout.svelte`, `W/routes/s/[subject]/+page.svelte`, `W/lib/events/stream.ts`
- Test: `tests/browser/test_runs.py`

**Interfaces:**
- Produces `W/lib/courses/seen.svelte.ts`:

```ts
/** The largest finish time Core reported for a course while its page was on screen. */
export function seenAt(subject: string): string | null;
/** Raises the kept time; never lowers it. */
export function markSeen(subject: string, finishedAt: string): void;
/** Called when `/s/<subject>` is shown: returns the time kept before this opening. */
export function openCourse(subject: string): string | null;
```

- Produces in `line.ts`: `jobsOf(name: string, names: string[], jobs: JobInfo[]): JobInfo[]`, where `names` are all courses of the list, the broken ones too. A job belongs to the course with exactly its name, or else to the one that differs only in case.
- Produces `RunStrip` with the props `subject: string`, `run: JobInfo` and `title?: string`. It shows the title if there is one, the state, the latest step, counts, summary, Remove or Stop, and in a live strip the job list's error. `RunButton` puts it inside the status region it has today, which stays on the page without a run too, so the first change is announced. A strip above the topics brings a region of its own, named the same way.
- Produces in `W/lib/runs/visit.svelte.ts`:

```ts
/** `opened` is what `openCourse` returned; undefined away from the course page. */
export function shows(run: JobInfo, opened: string | null | undefined): boolean;
/** The run whose strip stands for one chore and topic, or undefined. */
export function stripOf(runs: JobInfo[], opened: string | null | undefined): JobInfo | undefined;
```

- `RunButton` and `TopicPanel` gain the prop `opened?: string | null`. The course page passes it to both, and `TopicPanel` hands it to its own `RunButton`.

**Behavior.**
- The root layout calls `enter()` only when the path changes: `beforeNavigate(({ from, to }) => { if (from?.url.pathname !== to?.url.pathname) enter(); })`.
- The course page calls `openCourse` when it is shown, and `markSeen` with the largest `finished_at` of the course's jobs whenever the job list changes while it is shown. The test page and the result page do neither.
- `shows` is true for a live run and for one that finished since `enteredAt()`. It is also true for one that finished after `opened`. With `opened` null, because nothing was stored or storage is refused, it is true for a failed or interrupted run. With `opened` undefined, as on the result page, only the visit counts, as today.
- `stripOf` takes the first that exists: the live run; the run that ended last, cancelled ones left out, if it failed or was interrupted and `shows`; the run that finished last, cancelled ones included, if it `shows`. "Last" compares `finished_at`, then id. So a stopped run never hides an earlier failure.
- `RunButton` picks its run with `jobsOf` and `stripOf` in place of its own search in id order. `markSeen` and the strips above the topics use `jobsOf` too.
- `RunStrip` shows no counts for a live run whose counts are all zero.
- Times are compared as Core sent them, never with the browser's clock, except in the visit rule that exists today.
- Above the topics the course page shows a `RunStrip` for the `stripOf` of each topic with a write run, except the selected topic, whose strip is in the panel. Its title is the topic's, or "Removed topic" when the map no longer has it.
- `stream.ts` also rereads `["jobs"]` on a `run` event, through its existing once-a-second limit. When a job ends, it compares the job's course with the one in a query's key without regard to case.

- [ ] **Step 1: Write the failing tests**

`test_a_run_that_failed_during_a_test_is_found_on_the_map`, above the topics and, once its topic is selected, in the panel; `test_a_run_for_another_topic_shows_above_the_map`; `test_strips_above_the_map_name_their_topics`; `test_a_job_under_another_case_refreshes_the_map`; `test_an_ended_strip_goes_when_the_course_is_opened_again`; `test_a_change_of_query_string_keeps_an_ended_strip` (navigate with a link to the same path); `test_a_failure_shows_when_nothing_was_stored`, with refused storage too; `test_a_failed_map_run_is_found_after_a_test`; `test_a_removed_run_never_hides_a_failure`; `test_a_run_under_another_case_shows_and_is_seen`; `test_a_working_run_without_results_shows_no_counts`; `test_a_working_runs_counts_reach_the_list` (watch the replies of `/api/jobs` while the fake agent stores a question).

`test_an_ended_strip_survives_closing_and_reopening_the_topic_panel` now expects the strip above the topics once the panel closes, and exactly one strip once it is open again.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_runs.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser` and see it pass**

- [ ] **Step 5: Commit**

`feat(web): keep an ended run in sight until the course was opened`

### Task 7: The course's tabs

**Files:**
- Create: `W/lib/course/MapTab.svelte`, `PracticeTab.svelte`, `MaterialTab.svelte`, `W/lib/courses/download.svelte.ts`, `tests/browser/test_course_tabs.py`
- Modify: `W/lib/courses/line.ts`, `W/routes/s/[subject]/+page.svelte`, `W/lib/subjects/queries.ts` (gains `outlineQuery` and `searchQuery`), `W/lib/subjects/SourceTree.svelte`, `W/lib/subjects/SubjectList.svelte` (Re-index and Select go), `W/routes/+page.svelte` (the search form goes), `W/lib/map/TopicPanel.svelte`, `tests/browser/course.py`, `tests/browser/test_subject_page.py`, `tests/browser/test_map_practice.py`, `tests/browser/test_runs.py`, `tests/browser/test_jobs_panel.py` (one test reads the drawer), `tests/integration/test_page.py`, `docs/v2/parity.md` where it names a changed test
- Delete: `W/lib/subjects/FilesDrawer.svelte`

**Interfaces:**
- Consumes `RunStrip`, `stripOf`, `jobsOf` and `openCourse` (Task 6), `SubjectOutline.failed` and `SourceInfo.mode` (Task 2).
- Produces in `line.ts`: `jobWords(job: JobInfo, download: number | null): string`, the words of the spec's line table for a queued, running or cancelling job. Task 9 adds the rest to this file.
- Produces in `download.svelte.ts`: `modelsQuery(enabled: boolean)` with a `refetchInterval` of 3,000 ms, and `download(jobs: () => JobInfo[]): { percent(job: JobInfo): number | null }`. The query runs only while one of these index jobs is `running` with `files.read === 0`. The percentage is the sum of `downloaded` over the sum of `total`, over every model seen `downloading` since that job was first seen running. It is null unless the latest read has a model that is `downloading`, so the words go back to "Reading files" once the downloads end. What was seen is kept in the module by job id, so Material and the sidebar show the same number.
- Produces in `tests/browser/course.py`: `open_tab(page, name)`, which replaces `files_of`.

**Behavior.**
- The tabs are links: `/s/<subject>`, `?tab=practice`, `?tab=material`, in a `nav` named "Course", with `aria-current="page"` on the open one. An unknown `tab` shows Map. Only the open tab is mounted. `selectedId` stays in the page, so it survives a change of tab.
- The page keeps the reads, the refresh on focus and the errors. Each error shows on its own tab with Try again: tree and progress on Map, attempts and progress on Practice, and on Material the outline, the job list and the job's details that the failed files need. When the course list can't be read, Map offers no run and shows that error. Reads of one tab that fail with the same text show it once, with one Try again.
- Every job of the course on this page comes from `jobsOf`, never from a comparison of names.
- **Map:** the filter, the topics, the panel, Create topic map with its sentence, and the strips. When the course list was read and gives `indexed` false, and the tree was read and has no topic, it says that the files must be read first, with a link to Material, and offers neither a run nor a sentence for the agent. The strips stay. The panel stands beside the map when the content is at least 760 px wide, measured on the content's element and not on the window.
- **Practice:** the number of answers waiting, the tests that hold them from `score.awaiting`, a `RunButton` with `flow="grade"` and the sentence "grade my test", then `PastTests`. Before the first test: "Tests you take show up here."
- **Material:** the cause of a reading or import that ended badly; search with the course fixed, with today's hits, links and labels; files that couldn't be read; "Read the folder again" with the course's unfinished index job beside it: its `jobWords`, the download included, and Stop or Cancel; the tree, under a heading with the number of materials.
- "Ended badly" is the course's newest ended index or import job, by `finished_at` and then id, if it failed, or if it is an index job that was interrupted.
- The failed files join `outline.failed` with the failed items of the newest ended index job from `GET /api/jobs/{id}`, once for each source and path. The items are left out if an import of the course succeeded after that job.
- "Read the folder again" posts `{}` to `/api/subjects/{subject}/index`. A refusal shows Core's cause beside it.
- The tab Practice shows the number of answers waiting, and Material the number of failed files. A tab holding a run that failed or was interrupted, by `stripOf`, or a reading or import that ended badly, also shows a mark with the words "ended badly" for screen readers.
- In the tree, an unavailable copied source reads "Files not included".
- A course under `broken` shows its cause in place of the tabs. One in neither list shows "There is no course named <name>".

- [ ] **Step 1: Write the failing tests**

`test_the_open_tab_is_in_the_address` (Back and reload); `test_the_selected_topic_survives_a_change_of_tab`; `test_only_the_open_tab_asks_for_agents`; `test_search_stays_in_the_course` (hit, PDF link, no hits, refusal); `test_reading_again_shows_progress_and_cancel`, at 1280 and 375 px; `test_failed_files_are_named_with_their_cause`, with one the search service refused and one Core couldn't read; `test_failed_files_say_so_when_the_job_cannot_be_read`; `test_a_failed_grading_run_is_found_on_practice`, after a test; `test_a_reading_that_failed_shows_its_cause`; `test_a_download_shows_beside_read_again`; `test_a_course_without_files_says_what_comes_first`; `test_a_tab_marks_an_interrupted_run`; `test_material_is_read_again_when_the_stream_returns`; `test_practice_names_tests_with_answers_waiting`; `test_grade_now_starts_one_run_for_the_course`; `test_without_an_agent_map_and_practice_say_what_to_tell_it`; `test_a_broken_course_shows_its_cause`; `test_a_course_that_is_gone_says_so`; `test_the_panel_moves_below_when_the_content_is_narrow`. Rewrite the drawer tests and the past-tests tests of the two existing files for the tabs. `test_a_subject_with_nothing_indexed_keeps_its_no_map_box` in `test_runs.py` now expects the new words and no sentence for the agent. `test_a_failed_subject_list_takes_the_map_button_back` there now expects that error on Map. `test_try_again_loads_what_failed` in `test_map_practice.py` looks for the outline's error on `?tab=material`. Replace the `groundly:files:` assertion in `tests/integration/test_page.py` with `?tab=material`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_course_tabs.py tests/browser/test_subject_page.py tests/browser/test_map_practice.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser`, `tests/integration/test_page.py` and `tests/architecture` and see them pass**

- [ ] **Step 5: Commit**

`feat(web): split a course into Map, Practice and Material`

### Task 8: Study next and the unfinished test

**Files:**
- Create: `W/lib/course/StudyNext.svelte`
- Rename: `W/lib/practice/session.ts` to `session.svelte.ts`, with its imports
- Modify: `W/lib/course/MapTab.svelte`, `W/routes/s/[subject]/test/+page.svelte`
- Test: `tests/browser/test_course_tabs.py`, `tests/browser/test_taking_a_test.py`

**Interfaces:**
- Consumes `SubjectProgress.study_next` (Task 4).
- Produces in `session.svelte.ts`:

```ts
/** Open: text that isn't blank. Choice: a selection. */
export function isAnswered(kind: Drawn["kind"], answer: Answer | undefined): boolean;
export interface Unfinished { topic: number | null; n: number; answered: number; asked: number }
/** The course's test with at least one answer that was saved last. */
export function unfinished(subject: string): Unfinished | null;
```

- `StoredTest` gains `savedAt?: number`, set by `save`. One without it counts as the oldest.

**Behavior.**
- `unfinished` lists the keys `groundly:test:<subject>:*`, takes `n` from inside each value and passes it to `load`, so a damaged one counts as none. It returns null when storage is refused.
- The card shows "Unfinished test", "3 of 10 answered. Closing this tab ends it." and Continue, a link to `/test?n=<n>` with `&topic=<id>` where there is one. Otherwise it shows "Study next", the topic, "Last practised 9 days ago" or its number of questions with "not practised yet", and Start a test, a link to `/test?topic=<id>&n=10`. With neither it isn't shown.
- `unfinished` counts with `isAnswered`, and the test page's `answered(id, kind)` calls it in place of its own rule.
- A write to `sessionStorage` raises no event in its own tab. So `save` and `clear` raise a counter held in `$state`, which `unfinished()` reads, and whatever shows it follows at once.
- After a submission the test page invalidates `["subjects"]`, `["progress", subject]` and `["attempts", subject]`. The standings live under `["subjects", "standings"]`, so the first covers them.

- [ ] **Step 1: Write the failing tests**

`test_study_next_names_the_topic_the_tool_names`; `test_study_next_starts_a_test_on_that_topic`; `test_no_card_when_every_topic_is_mastered_or_has_no_question`; `test_continue_opens_the_stored_test`, with a length of 5 and a topic, answers in place; `test_a_test_without_an_answer_is_not_unfinished`; `test_the_test_saved_last_is_offered`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_course_tabs.py tests/browser/test_taking_a_test.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser` and see it pass**

- [ ] **Step 5: Commit**

`feat(web): suggest the topic to study next`

### Task 9: The sidebar

**Files:**
- Create: `W/lib/courses/standings.ts`, `Mark.svelte`, `CourseRow.svelte`, `Sidebar.svelte`, `AddCourse.svelte`, `tests/browser/test_sidebar.py`
- Modify: `W/lib/courses/line.ts`, `W/routes/+layout.svelte`, `W/routes/+page.svelte`, `W/routes/s/[subject]/+page.svelte` (its breadcrumb goes), `W/routes/settings/+page.svelte`, `W/lib/events/stream.ts`, `tests/browser/test_runs.py`, `tests/browser/test_subject_page.py`, `tests/integration/test_page.py`, `docs/v2/parity.md` where it names a changed test
- Delete: `W/lib/subjects/SubjectList.svelte`

**Interfaces:**
- Consumes `jobWords` and `download` (Task 7), `jobsOf`, `seenAt`, `markSeen` (Task 6), `unfinished` (Task 8), `GET /api/progress` (Task 4).
- Produces `standingsQuery()` with the key `["subjects", "standings"]`.
- Produces in `line.ts`:

```ts
export interface Facts {
  name: string;
  course: SubjectInfo | undefined;      // undefined for an import into a course that doesn't exist
  brokenCourse: boolean;
  standing: Standing | undefined;
  brokenStanding: boolean;
  ready: boolean;                       // the job list and the standings were each read once
  jobs: JobInfo[];                      // this course's, as listed
  seen: string | null;
  open: boolean;                        // its page is on screen
  unfinished: Unfinished | null;
  download: number | null;              // percent
}
export interface Line {
  text: string;
  tone: "calm" | "live" | "waiting" | "news" | "trouble";
  job?: JobInfo;                        // the job that Stop or Cancel acts on
}
export function lineOf(facts: Facts): Line | null;
```

**Behavior.**
- `lineOf` returns the first match of the spec's table and reads nothing itself. The failure lines are "2 files couldn't be read", "Reading stopped early" or "Import failed", and a failed run. They need a job that finished after `seen`, or any with `seen` null. While `open` is true they and "new questions" don't match.
- An interrupted import reads "Import failed" only while `course` is undefined and `brokenCourse` is false.
- A failed or interrupted run counts only if no later run of the same chore and topic has ended. "Later" and "newest" compare `finished_at`, then id.
- "8 new questions" adds `gate_writes.questions` of the write runs that finished after `seen`, whatever state they ended in. With no `seen` there is no such line.
- `Sidebar` is `<nav aria-label="Courses">` in the root layout, outside `{#key params.subject}`, so a change of course or a fold never remounts the page. A row's link is named by the title alone, and `aria-describedby` points at its line. Stop and Cancel are buttons beside the link, with the names in the spec, visible on hover, on focus within the row, and always under `@media (hover: none)`. A refusal shows under that row until the job list is read again.
- In the strip each mark shows the course's initials, and its link is named by the title and the line together. The strip has no Stop or Cancel.
- The open course has `aria-current="page"`, the border token as its fill and a 3 px bar in the foreground colour on its left edge.
- Folding: from 1100 px and outside a test it follows `groundly:sidebar`, open at first. Below 1100 px and on a test page it starts folded. Opening it there lays it over the page until the student leaves the page, presses Escape or clicks beside it, and stores nothing. The strip is 72 px wide. It handles no arrow or number keys, which the test page uses.
- Below 768 px the sidebar isn't rendered. `/` shows the same rows, the status group and Settings. A course and Settings get a "Courses" link at the top.
- `/` from 768 px reads the course list first, then goes to `groundly:last` if it can be opened, or else to the first course that can, with `replaceState`. With only broken courses it lists them with their causes. With none it shows `AddCourse`, which gives `groundly index <name> <folder>` to copy and one line on what it does. The plus opens the same component in a dialog.
- A course is stored as `groundly:last` when its page is shown.
- Once the course list has been read, each name that an import job has and that is in neither `subjects` nor `broken`, also apart from case, whatever other jobs carry it, gets one row that links to `/settings`. It gets all imports of that name, and `lineOf` picks the line. The row is there while one is queued, running or cancelling, or when the newest ended one failed or was interrupted and finished after `seenAt`. A cancelled or succeeded import alone gives no row. Showing Settings calls `markSeen` for such failed imports only.
- The root layout, at every width, refetches the course list, the standings and the jobs on window focus. `stream.ts` rereads `["subjects"]` once for each unfinished index job whose course the list doesn't hold.
- Marks: a ring for mastery, moving dots for work, a clock for waiting, a disc with "!" for trouble, a dot for news. They stand still with `prefers-reduced-motion`, and on a test page, where the strip also hides news and trouble.

- [ ] **Step 1: Write the failing tests**

`test_each_line_shows_under_its_condition_and_beats_those_below`, parametrized over the table, with `/api/subjects`, `/api/progress`, `/api/jobs` and `/api/models` stubbed by `page.route`, one case for each line and one for each pair of lines that can hold together, neighbours or not; `test_a_failure_shows_though_a_later_job_was_asked_for_first`; `test_a_stopped_job_never_hides_a_failure`; `test_a_course_with_the_same_name_in_another_case_keeps_its_own_job`; `test_a_working_runs_count_rises_without_a_reload`; `test_stop_on_a_row_stops_its_run`; `test_a_refused_stop_shows_its_cause`; `test_opening_a_course_clears_its_failure_for_good` (reload included); `test_a_failed_first_import_has_a_row_until_activity_was_opened`, for an interrupted one too, and with one row while a second try runs; `test_an_imported_course_that_was_removed_has_no_row`; `test_a_failed_import_over_a_removed_course_has_a_row`, with an older index job of that name; `test_a_folded_mark_has_initials_and_names_its_line`; `test_a_course_made_from_the_terminal_appears_while_it_is_read`; `test_submitting_a_test_updates_the_row`, where the standings come back unchanged too; `test_a_finished_download_does_not_move_the_percentage_back`, and "Reading files" after the last one; `test_the_sidebar_folds_below_1100_px_and_during_a_test`; `test_folding_during_a_check_loses_nothing`; `test_opening_it_in_a_narrow_window_is_not_kept`; `test_a_phone_gets_a_list_and_a_way_back`, at 375 px with a whole test and no sideways scrolling; `test_the_root_opens_the_last_course_or_the_first_that_opens`; `test_no_courses_shows_how_to_add_one`; `test_the_plus_gives_the_command`; `test_refused_storage_still_lists_courses`; `test_no_load_or_focus_starts_a_service` (watch requests: no `/api/runs/agents` and no `/api/models` at rest); `test_marks_stand_still_when_asked`; `test_states_differ_by_more_than_colour` (each mark has its own shape name or text, and the open course has its bar).

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_sidebar.py -q`

- [ ] **Step 3: Implement `line.ts` and the queries, then the rows, then the frame, and build**

- [ ] **Step 4: Point the tests of `test_runs.py` and `test_subject_page.py` that opened the home page at the course or the sidebar**

Create topic map is on the Map tab only.

- [ ] **Step 5: Run `tests/browser`, `tests/integration/test_page.py` and `tests/architecture` and see them pass**

- [ ] **Step 6: Commit**

`feat(web): put courses and their live work in a sidebar`

### Task 10: Groundly's status, and a Core that stops

**Files:**
- Create: `W/lib/status/queries.ts`, `StatusGroup.svelte`, `NotRunning.svelte`, `Problem.svelte`, `tests/browser/test_status_group.py`
- Modify: `W/lib/courses/Sidebar.svelte`, `W/routes/+layout.svelte`, `W/routes/+page.svelte`, `W/lib/events/stream.ts`, every component with `role="alert"` or that shows an error's text (`git grep -nE 'role="alert"|text-destructive' apps/web/src`), among them `CourseRow`, `RunButton`, `RunStrip`, `JobsPanel`, `Question`, the three tabs, the test page and the result page, `tests/worker.py` (`FixedWorker` and `FixedService` get a state that a test can set), `tests/browser/test_subject_page.py`, `tests/browser/test_jobs_panel.py` (`test_the_panel_recovers_after_core_restarts` and `test_core_gone_before_the_stream_first_opened_is_said` expect the panel's own alert, and now find the page's one alert), `tests/browser/test_runs.py` (`test_a_click_while_offline_says_so_and_queues_nothing_later`, the same)

**Interfaces:**
- Consumes `ended` (Task 3).
- Produces `statusQuery(open: boolean)` with the key `["status"]` and `refetchInterval: open ? 5000 : false`.
- Produces in `W/lib/status/queries.ts`: `down(status): boolean`, true when the last status read couldn't reach Core: `isError` with the message `UNREACHABLE`. An answer with an error status isn't that, so this read uses its own sentence for one. It looks at `isError` before `data`, because a failed refetch keeps the old data.
- Produces `Problem.svelte` with the props `text: string`, `alert?: boolean` (true by default) and an optional snippet for Try again. Every error on the page is shown through it.

**Behavior.**
- The rows, words and the folded problem are those of the spec's table. A row's memory is its own and its children's together. The sandbox's row reads "None on this computer", with the cause, whenever it has a `cause` and `ended` is null, in any state, and is then never a problem. While a service is asleep or never started, the group also says "Asleep parts start when needed."
- The group is a button with `aria-expanded` and the rows under it. Folded in the strip it is an icon named "Groundly: Running", or with the problem.
- `stream.ts` rereads `["status"]` on every error of the stream, also before the first stream opened, and when it opens. `["jobs"]` is still read once for each loss.
- `Problem` rereads `["status"]` once when its text comes to hold `UNREACHABLE`. So a failed action shows the page's one alert even while the stream still looks open. The root layout rereads it on window focus, at every width.
- `NotRunning` stands at the top of the page, below 768 px too. It is the only `role="alert"` while `down` is true: `Problem` then renders nothing if its text contains `UNREACHABLE`, as the result page's longer sentence does, and any other text without the role.
- When `down` ends, a `Problem` that held `UNREACHABLE` stays away until its text changes or Core goes down again. Reads that failed are asked again, a search included, and a test that couldn't be drawn is drawn again.
- Nothing is dimmed or made inert, and a test's text field keeps its focus and its text.

- [ ] **Step 1: Write the failing tests**

`test_the_group_shows_each_state`, parametrized over running, starting, asleep (with its sentence), never started, failed, not answering, and no sandbox in each of its states; `test_a_folded_group_does_not_poll` (no `/api/status` in 6 s); `test_an_open_group_polls_and_starts_nothing`; `test_a_hidden_tab_does_not_poll`; `test_a_stopped_core_shows_one_alert_with_the_command`, on a course, a loaded result and Settings; `test_the_page_carries_on_when_core_returns`, during a test, with a typed answer still there and no reload; `test_a_failed_action_is_forgotten_when_core_returns`, for a Stop on a row, reading the folder again and a search; `test_a_status_error_is_not_a_stopped_core`; `test_a_test_that_is_over_adds_no_second_alert`; `test_a_dropped_stream_alone_shows_no_alert` (use `drop_listeners`); `test_all_of_it_works_with_the_browser_offline` (`context.set_offline` would cut loopback too, so dispatch the `offline` event instead). Keep the one-alert test of `test_subject_page.py` and point it at the new words.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_status_group.py tests/browser/test_subject_page.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser` and see it pass**

- [ ] **Step 5: Commit**

`feat(web): show Groundly's own state and carry on after a restart`

### Task 11: Parity, documents and the whole suite

**Files:**
- Modify: `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (its table of merged phases), `README.md` where it describes the home page, `tests/architecture/test_parity_matrix.py`

**Behavior.**
- The parity rows the spec names get their status, their decision and the tests that prove them. The row for the pill is `redesigned`, phase `8`.
- The architecture spec moves 8d to the delivered phases with one row, as 8a's delivery did.

- [ ] **Step 1: Write the failing test**

`test_phase_eight_d_capabilities_name_v2_tests` in `test_parity_matrix.py`, after `test_phase_eight_a_capabilities_name_v2_tests`: the rows `/`, `/s/{subject}`, "Header status pill", `progress` and `GET /api/subjects` name tests of this phase. Run it and watch it fail.

- [ ] **Step 2: Update the documents and see it pass**

- [ ] **Step 3: Search for what is left of the old page**

`git grep -nE "FilesDrawer|SubjectList|groundly:files|Breadcrumb|home page" -- apps packages tests README.md docs/v2` finds nothing that describes the page as it is now.

- [ ] **Step 4: Check each acceptance item against its test in the table below, and run the whole suite once**

`uv run --locked pytest`, then the five checks in `AGENTS.md`, then lint, format, check and build in `apps/web` with no difference left in `git status`.

- [ ] **Step 5: Commit**

`docs(8d): record the new page as delivered`. The message lists each acceptance item with its test.

## Where each acceptance item is proved

| Items | Task |
| --- | --- |
| 1, 2, 3 | 1 |
| 4 | 2 |
| 5 | 2 and 4 |
| 6, 7, 8, 9 | 4 |
| 10, 11 | 3 |
| 12, 13, 14, 17, 18, 19, 20 | 9 |
| 15 | 6 and 9 |
| 16 | 7 |
| 21, 22, 23 | 10 |
| 24, 25 | 8 |
| 26 | 5, 7 and 9 |
| 27 | 6 |
| 28 | 5, 7 and 9 |
| 29 | 7 |
| 30, 31 | 5 |
| 32, 33 | 9 |
| 34 | Paul, before the merge |
