# `bundles-on-page` — Share and import a course from the page: Implementation Plan

> **For agentic workers:** steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time, test first. Each task stands alone; read **Global Constraints** and **Decisions** before any of them.

**Goal:** A student shares a course or imports one from the page, and follows an import into a new course in the sidebar.

**Architecture:** Core prepares a bundle with the existing export, keeps it in memory under an ID that can't be guessed, and sends it once. The page gets a Share dialog on the course page, an import form inside "Add a course", and a sidebar row for an import whose course doesn't exist yet. The import itself uses the routes that the CLI already uses.

**Tech Stack:** Python ≥3.11, FastAPI, Mediary, Dishka, Pydantic; Svelte 5, SvelteKit, TanStack Query, bits-ui, openapi-fetch; pytest and Playwright for Python. No new dependency and no database version change.

**Spec:** [Backup and sharing design](../specs/2026-12-26-v2-backup-and-sharing-design.md), the section "Sharing on the page": Must items 15 to 19 and 48, Paul's item 57

**Card:** bundles-on-page, #121

**Rule files changed:** `.claude/rules/architecture.md`

**Shared code:** with `replace-safety`: `apps/server/src/groundly_server/modules/sharing/application.py`, where it changes `_refuse_taken` and its callers; `packages/contracts/src/groundly_contracts/api.py`, where it changes the types of IDs; `apps/server/src/groundly_server/hosts/api.py`, where it changes the progress route. This card leaves those lines alone, so either can merge first. `replace-safety` also rewrites `recover()`, which this card relies on and doesn't edit: Task 1's restart test guards it.

**Lands after:** none

**Approved runs:** none

**Removed guards and accepted limits:**

- No guard, refusal or check is removed or weakened.
- **Limit:** a prepared bundle takes as much disk as the course until it is downloaded, for 10 minutes at most. Closing the dialog while it is being prepared starts no download, but Core finishes the bundle and keeps it for that time. Several unfetched ones add up. Nothing caps their number. Another site can't ask for one, but a program on this computer that sends the page's `Origin` can.
- **Limit:** a download that breaks off can't be resumed. The student presses Download again.
- **Limit:** the 10 minutes may not advance while the computer sleeps.
- **Limit:** Core's causes show word for word, and some name an option of the command line, such as `--parts` or `--as`.
- **Limit:** on a disk that ignores case, `apd` is taken by a course `APD`. The page then offers a replacement, and Core refuses it, naming `APD`. The student types that name or another one.
- **Limit:** the percentage counts the bytes that are unpacked, as in the CLI. It stays at 100% while the index is built.
- **Limit:** while an import works and a tab is visible, the page reads the job list once a second.
- **Limit:** if an import over a course failed or was interrupted, and that course was then removed before the student opened it, the import keeps a row until it is opened, like one into a new course. The job list doesn't say that it was to replace something. The page says only that there is no such course now, and Retry imports the bundle under that name.
- **Limit:** on a phone without courses, an import started elsewhere puts its row in the place of the form "Add a course". What was typed there is gone, and so is Core's refusal of an import just sent from it. The plus opens a new form.
- **Changed from 8d:** a refused Stop or Cancel in the sidebar stays until the action is repeated or that job ends. Until now it went at the next read of the job list, which would now be within about a second (Task 4).

**Paul's part:**

- After the merge: item 57, whether the Share dialog makes clear that the answers are in the file and the test history isn't. *Judgment.* Task 5 leaves screenshots for it.
- Nothing is due before the merge.

## Global Constraints

- Work from the repository root on `feat/bundles-on-page`. "Item N" is the spec's numbered acceptance item. `S/` is `apps/server/src/groundly_server/`, `U/` is `apps/ui/src/`.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. If `apps/ui/node_modules` is missing, run `pnpm install --frozen-lockfile` in `apps/ui`. If Chromium is missing, run `uv run --locked playwright install --only-shell chromium`.
- Never open, read or write `~/.groundly`. Never stop a server or process you did not start. Checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Edit neither the component spec nor the architecture spec. The only rule file you may edit is `.claude/rules/architecture.md`, in Task 1.
- `sharing` names no database file and holds no SQL (`tests/architecture/test_sharing_ownership.py`), also in comments. Nothing an export reaches reads the test history.
- Everything from a bundle or from Core is shown with Svelte's `{…}`. Never use `{@html}`.
- No path, file name, course text or bundle ID goes into a log line or a span.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- **The browser tests run on the committed build.** After each change in `apps/ui`, run this before them, and commit `S/static` with the source:

  ```sh
  (cd apps/ui && pnpm exec vp fmt --write && pnpm exec vp lint && pnpm run check && pnpm run build)
  ```

- In the page's source, no `div` or `span` takes clicks without a role, no `outline: none` stands without a visible focus style, and heights use `dvh`, not `100vh`: a hook checks this before the PR is ready.
- Each Python change ends green on the tests its task names and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- If `tests/architecture/test_ci_table.py` fails on a new path, extend `tooling/ci_jobs.py` as it says.
- One commit per task, with a clear message and no Co-Authored-By line. Never amend, and never use a bare `git stash`.
- The spec has no Later item for this card.

## Decisions

- **Share stands in the header of the course page,** on every tab. The sidebar isn't there on a phone, and its rows already hold Stop and Cancel.
- **The dialog asks for the info once, for all parts.** The checkbox only decides what is prepared: every part when ticked, `index,map,questions` when not.
- **Opening a failed import's row goes to `/s/<name>`.** That page shows the import's state, cause and Retry, and becomes the course's page when the course exists. The row stays while that page is open and is gone afterwards; Settings still lists the job.
- **"Failed" includes an import that a stop or a crash interrupted.** One the student cancelled leaves no row, as in the lines of 8d.
- **The percentage comes from reading the job list again.** Core announces no progress, and the callback that sets it runs in another thread. `followEvents` already limits those reads to one a second, so it repeats them while an import works. One place does this, not each query, because every open query would run a timer of its own.
- **The import follows the CLI's rule:** Core gets the name that was shown, and `replace` only if that name was shown as taken and the replacement was confirmed.
- **The Python client doesn't change** (item 48). Only the page uses the two new routes, and the client serves the CLI.
- **The architecture rule** lists the routes that only the page uses. It gains this one. The architecture spec has the same list and stays as it is, because a card doesn't edit it.

## Coverage

| Item | Tasks |
| --- | --- |
| 15 | 1 (no test history in the file), 2 (with and without the course files), 5 |
| 16 | 1 (the routes), 2 (the dialog) |
| 17 | 3 |
| 18 | 4 |
| 19 | 2 (Share), 3 (import), 4 (the failed import) |
| 48 | 1 (OpenAPI document and types), 2 to 4 (build), 2 (parity row) |

---

### Task 1: Prepare a bundle, and send it once

Items 15, 16 and 48. The two routes that only the page uses.

**Files:**

- Modify: `packages/contracts/src/groundly_contracts/api.py`, `S/modules/sharing/domain.py`, `S/modules/sharing/application.py`, `S/modules/sharing/__init__.py`, `S/container.py`, `S/hosts/api.py`
- Modify, generated: `apps/ui/openapi.json`, `U/lib/api/schema.d.ts`
- Modify, documents: `.claude/rules/architecture.md`, `docs/v2/architecture-map.md`
- Test: `tests/server/test_export.py`, `tests/integration/test_export_http.py`, `tests/security/test_perimeter.py`

**Interfaces:**

- Consumes: `ExportBundleHandler.handle(ExportBundle(subject, parts)) -> Exported(path, file_name, size, close)`; `_BundleResponse(exported)`, which deletes the staging once the reply is over; `_needs_origin`; `FileRegistry.recover()`, which deletes `transfers/export-*` at a start.
- Produces: `POST /api/subjects/{subject}/export` with `ExportBody {parts: str | null = null}` returns `PreparedExport {id: str, file_name: str, size: int}`. `GET /api/exports/{export_id}` returns the zip.

**What to build:**

- `domain.py`: a frozen dataclass `Prepared(id: str, file_name: str, size: int)`, and `ExportGone(LookupError)` with the message `this download is no longer there — share the course again`. Export both from the package, together with the two new messages. Don't export `PreparedExports` or a handler: `tests/architecture/test_module_api.py` refuses them.
- `application.py`: `KEEP_SECONDS = 600.0`, and the commands `PrepareExport(subject: str, parts: str | None)` and `TakeExport(id: str)`.
- `class PreparedExports`, in memory only:
  - `keep(exported: Exported) -> Prepared` stores it under `secrets.token_urlsafe(32)` and starts `loop.call_later(KEEP_SECONDS, …)`. It reads the constant at the call, so a test can change it. When the time is over, it removes the entry and calls `exported.close()`.
  - `take(id: str) -> Exported` removes the entry and cancels its timer, with no `await` in between, so two requests can't both get it and the timer can't delete a bundle that is being sent. An unknown ID raises `ExportGone`.
- `PrepareExportHandler(export: ExportBundleHandler, prepared: PreparedExports)` runs the present export and keeps its result. Dishka provides registered handlers, so it can take one. `TakeExportHandler(prepared: PreparedExports)` returns `prepared.take(id)`.
- `container.py`: provide one `PreparedExports` for the app's life, through a `@provide` method. Handlers are made anew for each message, so the map can't live in one. Register both commands.
- `hosts/api.py`: the `POST` has `dependencies=[Depends(_needs_origin)]`. The `GET` answers with `_BundleResponse`, and is declared with `response_class=FileResponse` and `application/zip` like the present export route. `_STATUS[ExportGone] = 404`. Both stand above the catch-all route. The CLI's two routes stay as they are.
- `.claude/rules/architecture.md`: "(answer checks, test submission and starting a run)" becomes "(answer checks, test submission, starting a run and preparing a bundle to download)". Change nothing else there.
- `docs/v2/architecture-map.md`: the row on `transfers/` says that a bundle prepared for the page waits there until it is downloaded, 10 minutes at most.

- [x] **Step 1: Write the failing tests.**

  `tests/server/test_export.py`, with the `_Course` fake:
  - `test_a_prepared_bundle_is_taken_once`: `keep` then `take` gives the same `Exported`; a second `take` and an unknown ID raise `ExportGone`.
  - `test_a_prepared_bundle_nobody_took_is_deleted`: with `KEEP_SECONDS` set to 0.05, the staging is gone soon after and `take` raises `ExportGone`.
  - `test_a_taken_bundle_outlives_its_time`: taken, then 0.2 s later with `KEEP_SECONDS` 0.05, its file is still there until `close()`.

  `tests/integration/test_export_http.py`, with `_course` and `ORIGIN`:
  - `test_a_prepared_bundle_is_sent_once_and_imports`: `POST` with `{}` gives 200, `file_name` is `demo.groundly` and `size` is the length of the download. The `GET` gives `application/zip` with that name, and `transfers/` is empty afterwards. A second `GET` is 404 with the message above. The file imports under another name, and the job succeeds.
  - `test_a_prepared_bundle_never_holds_test_history`: first submit an attempt whose written answer is `my private answer`. No entry's name holds `progress`, and no entry's content holds that answer or `progress.db`.
  - `test_a_prepared_bundle_of_some_parts`: `{"parts": "index,map,questions"}` gives a zip without `materials/` entries.
  - `test_a_refused_preparation_names_its_cause_and_leaves_nothing`: with a course file deleted from the linked folder, 409 with that file's cause, and `transfers/` is empty.
  - `test_a_prepared_bundle_does_not_survive_a_restart`: prepare with one Core, end it, start a second one on the same home, as `test_a_cancelled_a_failed_and_an_interrupted_import_place_nothing_and_a_retry_imports` does. The `GET` is 404 and `transfers/` holds no `export-*`.
  - `test_the_id_of_a_prepared_bundle_reaches_no_trace`: with tracing set up as in `test_an_export_traces_counts_sizes_and_the_outcome_only`, no span holds the ID.

  `tests/security/test_perimeter.py`:
  - `test_preparing_an_export_needs_the_pages_origin`: no `Origin` gives 403 `this route is for the page`; `http://evil.example` and `null` give 403 `foreign origin`; a form body with the page's origin gives 415. After each one, `transfers/` holds nothing. The page's own origin gives 200.
  - `test_another_site_cannot_take_a_prepared_export`: a `GET` with `Sec-Fetch-Site: cross-site`, one with a foreign `Origin` and one with a foreign `Host` are refused, and the page's own `GET` afterwards still gives the bundle.

- [x] **Step 2: See them fail.** `uv run --locked pytest tests/server/test_export.py tests/integration/test_export_http.py tests/security/test_perimeter.py -q -n 4`. The new tests fail for the missing names and routes, and the others pass.
- [x] **Step 3: Build it** as described above.
- [x] **Step 4: Regenerate the contract.** `uv run --locked python -m tooling.export_openapi`, then `(cd apps/ui && pnpm run gen:api)`.
- [x] **Step 5: Check.** The three files of Step 2, `tests/architecture/test_openapi_drift.py`, `tests/architecture/test_module_api.py`, `tests/architecture/test_sharing_ownership.py` and the four Python checks pass.
- [x] **Step 6: Commit** `feat(sharing): prepare a bundle and send it once`.

---

### Task 2: Share on the course page

Items 15, 16, 19 and 48.

**UI:** yes

**Files:**

- Create: `U/lib/course/ShareDialog.svelte`, `tests/browser/test_sharing.py`
- Modify: `U/routes/s/[subject]/+page.svelte` (header), `U/lib/subjects/queries.ts`, `U/lib/utils.ts`, `docs/v2/parity.md`, and the build in `S/static`

**Interfaces:**

- Consumes: `GET /api/subjects/{subject}/export/info` returns `ExportInfo {file_name, subject, parts: [{name, size, count}], sentence, waiting, failed}`, with the parts `materials` (its `size` is the files' bytes), `index`, `map` and `questions`. `POST /api/subjects/{subject}/export` takes `{parts: string | null}`, returns `{id, file_name, size}`, and is refused with `{detail}`. `GET /api/exports/{id}` sends the file once. `leftOut(waiting, failed)` from `#lib/course/waiting.js`. `message()` and `UNREACHABLE` for failures.
- Produces: `ShareDialog` with the props `subject: string` and `title: string | null | undefined`; `exportInfoQuery(subject: string, open: boolean)`; `fileSize(bytes: number): string` in `utils.ts`, with the units and rounding of `_format_bytes` in `apps/cli/src/groundly_cli/app.py`. Task 3 adds tests to `tests/browser/test_sharing.py`.

**What to build:**

- `ShareDialog` holds its own button, "Share" (`variant="outline"`, `size="sm"`), and a bits-ui `Dialog` in the style of the one in `Sidebar.svelte`. Its content gets `max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere]`.
- The page header shows it when the course is listed and neither `broken` nor `gone`, on every tab, beside "Test the whole course" when that is there. Both wrap at 375 px.
- `exportInfoQuery` has the key `["export-info", subject]`, `enabled: open`, `staleTime: 0` and `gcTime: 0`. With the course's name second in the key, a finished job of the course reads it again, so a refusal for a busy course goes away by itself.
- What the dialog says:
  - Title: `Share <title or name>`.
  - A list: `<n> files, <size>`, `<n> passages`, `<n> topics`, `<n> questions, with their answers`. One of a thing is singular.
  - If files are left out: `leftOut(waiting, failed)` followed by ` They are not in the bundle.`
  - A checkbox "Include the course files", ticked. When it isn't ticked: `Without them, citations show their text but open no page.`
  - `Your test history is never included.`
  - A button "Download".
- Download posts the parts: `null` when ticked, `"index,map,questions"` when not. Meanwhile the button and the checkbox are disabled, and a `role="status"` says `Preparing the bundle. A large course can take a while.`
- When it is ready, a temporary `<a href="/api/exports/<id>" download="<file_name>">` is clicked, and the status says `Your browser is downloading <file_name>.`
- A refusal of the info or of the preparation shows its cause as `role="alert"`, and nothing is downloaded. After a refused info there is no Download. A refused preparation keeps the button, and its message goes at the next press or when the checkbox changes.
- **Leaving means no download.** Closing the dialog, or leaving the course's page while the bundle is prepared, raises a counter that each request compares with its own number. A reply to an older request starts no download and shows nothing. Don't abort the request: the error handler in `U/lib/api/client.ts` would take that for a lost Core, and Core finishes the bundle anyway.
- While the info is read, the dialog says `Loading…`. It can take seconds, because the info waits while an export gathers the same course.

- [ ] **Step 1: Write the failing tests** in `tests/browser/test_sharing.py`, on the `site` and `page` fixtures and the helpers of `tests/browser/course.py`:
  - `test_a_shared_course_imports_like_an_exported_one`, for ticked and not ticked: a course with a map, a question and a taken test. The dialog shows its counts, `with their answers` and `Your test history is never included.` Download gives `demo.groundly` (`page.expect_download()`). The zip has the same entry names as `GET /api/subjects/demo/export` with the same parts, `materials/` only when ticked, and no entry with `progress` in its name. It imports under another name over HTTP, and the job succeeds.
  - `test_share_names_the_files_it_leaves_out`: with an info reply of 2 waiting and 1 failed file, `2 files are waiting to be indexed and 1 failed. They are not in the bundle.`
  - `test_share_says_it_is_preparing`: with a held `POST` reply, the status shows and Download is disabled. After the release, the download starts.
  - `test_a_refused_share_shows_its_cause_and_downloads_nothing`: delete a course file from the linked folder. Its cause shows in the dialog, and no request to `/api/exports/` was made. Then untick the box: the message goes, and Download works.
  - `test_a_busy_course_says_so_until_its_job_ends`: the info reply is 409 with a cause. The cause shows, and there is no Download. A finished job event of the course reads the info again, and Download appears.
  - `test_closing_share_while_it_prepares_downloads_nothing`: close it while the `POST` is held, then release. No request to `/api/exports/` follows, and the page doesn't say that Groundly isn't running. The same after going to another course and after the browser's Back.
  - `test_share_works_by_keyboard_on_a_phone`: at 375×600, focus Share, press Enter, untick the box with Space, press Download with Enter and close with Escape. The focus returns to Share, the document is never wider than 375 px, and every control can be scrolled into view.
  - `test_markup_in_a_title_and_a_cause_shows_as_text`: a course title and a refusal's `detail` that hold `MARKUP` show it as text, and `window.hacked` stays undefined.
  - `test_a_course_that_cannot_be_opened_has_no_share`: for a broken and for an unknown course.
- [ ] **Step 2: See them fail** for the missing button: `uv run --locked pytest tests/browser/test_sharing.py -q -n 4`.
- [ ] **Step 3: Build it,** then format, lint, check and build as in the Global Constraints.
- [ ] **Step 4: Parity.** The row "Share dialog" becomes `redesigned`, with `bundles-on-page: a button on the course's page; one checkbox leaves the course files out; the bundle is prepared first and sent once`. It names the first, fourth and seventh test above, `tests/integration/test_export_http.py::test_a_prepared_bundle_is_sent_once_and_imports`, `tests/integration/test_export_http.py::test_a_prepared_bundle_never_holds_test_history` and `tests/security/test_perimeter.py::test_preparing_an_export_needs_the_pages_origin`.
- [ ] **Step 5: Check.** `tests/browser/test_sharing.py`, `tests/browser/test_subject_page.py`, `tests/browser/test_course_tabs.py`, `tests/browser/test_map_practice.py`, `tests/browser/test_runs.py`, `tests/browser/test_agent_picker.py`, `tests/integration/test_page.py`, `tests/architecture/test_openapi_drift.py` and the Python checks pass. A second build changes nothing in `S/static`.
- [ ] **Step 6: Commit** `feat(ui): share a course from its page`.

---

### Task 3: Import a course by its file's path

Items 17, 19 and 48.

**UI:** yes

**Files:**

- Create: `U/lib/courses/ImportCourse.svelte`
- Modify: `U/lib/courses/AddCourse.svelte`, `U/lib/courses/Sidebar.svelte` (the dialog), the build in `S/static`
- Test: `tests/browser/test_sharing.py`

**Interfaces:**

- Consumes: `POST /api/import/info` with `{path, name: string | null}` returns `ImportInfo {subject, title, target, parts, files, passages, topics, questions, written_at, groundly_version, exists, existing_questions}`, where `target` is the name it would get and `exists` says that this name is taken. `POST /api/import` with `{path, name, replace}` returns 202 and a `JobInfo`. Both refuse with `{detail}`. `when(iso)` from `#lib/activity/words.js`.
- Produces: `ImportCourse` and `AddCourse`, each with an optional prop `onqueued?: (name: string) => void`, which gets the name that was sent as `target`.

**What to build:**

- `AddCourse` keeps the command it shows now, under a heading "From a folder", and gains the section "Import a course" with `ImportCourse`. It stands in three places: the sidebar's dialog, the phone's empty list and the empty page at `/`. All three get the import. In the dialog, `onqueued` closes only the opening that sent the import: `Sidebar.svelte` counts the openings, and the function it passes is made for one number and does nothing once the dialog was opened again. The dialog's content gets `max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere]`.
- **Look.** A form with the field "Path of the bundle" and the line `In Finder, select the file and press Option-Command-C to copy its path.` Its button "Show what it holds" asks for the info with the trimmed path and no name. An empty field asks nothing. Nothing is uploaded, and there is no file picker.
- **A refused look** shows its cause and also the field "Name on this computer", empty. When it is filled, "Show what it holds" sends it as `name`. Core reads the course that has the bundle's own name, so a course that can't be read refuses the look, and only another name gets past it.
- **What it holds:** the title and name of the course; files, passages, topics and questions; whether the course files are in it (`materials` in `parts`), and otherwise `Without the course files, citations open no page.`; when it was written and by which Groundly. If `index` isn't in `parts`: `It holds only files. After the import, read the folder again on the course's Material tab.`
- **The name:** a field "Name on this computer", filled with `target`. A name counts as taken only while the field holds the name that was asked about, so typing another one enables Import. Pressing it then first asks for the info with that name. If that name is taken, it shows this and imports nothing.
- **A taken name:** `<target> is already here. Give another name, or replace it.` Below it stands a checkbox "Replace `<target>`", not ticked, described by `Its index, topic map, <n> questions, test history and copied files on this computer are deleted. Linked folders are not touched.` Import is disabled while the name is taken and the box isn't ticked.
- **Once more:** with the box ticked, Import doesn't send anything yet. In its place come `Delete the present <target> and import? This can't be undone.` and the buttons "Delete and import" and "Keep it". The focus goes to "Keep it", which returns to the step before.
- A changed path clears everything that was found, and the name field with it. A changed name clears the tick and the confirmation. Only the answer to the newest question is shown.
- **Send** `{path, name: target, replace}`. `replace` is true only if this `target` was shown as taken, ticked and confirmed. On 202, call `onqueued` with `target`, then clear the form and read `["jobs"]` again. Take `onqueued` before the request, and call that one even if the form was removed meanwhile: the phone's list needs the late call (Task 4), and the dialog's function ignores one from an earlier opening. Without `onqueued`, a `role="status"` says `<target> is waiting to be imported.` That is for the empty page at `/` in a wide window.
- **In the phone's empty list** the import's row is the feedback, not the status: `Sidebar.svelte` shows the form only while there are no rows. The row and the focus on its link come with Task 4, so this task tests only the job there.
- A refusal at any step shows its cause as `role="alert"` and keeps what was typed. After a refused import, the info is asked for again, so a name that was taken meanwhile shows as taken.
- While a request is under way, its button is disabled, so a second press sends nothing.

- [ ] **Step 1: Write the failing tests** in `tests/browser/test_sharing.py`, with bundles from `sound_bundle` in `tests/server/bundles.py` (course `apd`, title `Parallel algorithms`, one file, three passages, two topics, one question):
  - `test_importing_by_path_shows_what_the_bundle_holds_first`: the title, name, counts and date show, and `/api/jobs` is still empty. Import closes the dialog, the job succeeds, and `apd` is in the sidebar.
  - `test_a_late_reply_leaves_a_dialog_opened_again`: answer `POST /api/import` with a stubbed 202 that is held. Send, close the dialog, open it again, type a path, then release. Wait for the read of `/api/jobs` that follows the reply: the dialog is still open and the path still in its field.
  - `test_a_taken_name_needs_another_name`: with `apd` there, Import is disabled. After the name `apd-2`, it imports beside `apd`, whose `created_at` is unchanged.
  - `test_a_name_held_by_a_course_that_cannot_be_read_needs_another_name`: import `apd`, then write `{` to its `manifest.json`. The look shows Core's refusal and the empty name field. With the name `apd-2`, the look shows what the bundle holds, and Import makes `apd-2`. The damaged file is unchanged.
  - `test_another_taken_name_is_shown_and_nothing_is_imported`: with `apd` and `other` there, typing `other` and pressing Import shows `other is already here` with the count of `other`'s questions. The tick is off, and no job was made.
  - `test_a_replacement_is_confirmed_after_reading_what_is_deleted`: ticking shows what is deleted. Import sends nothing until "Delete and import", and "Keep it" goes back with nothing sent. After the confirmation the job succeeds, and the course's `created_at` is new.
  - `test_a_changed_name_drops_the_tick`: tick, type another name, type the first one again. The box isn't ticked, and nothing was sent with `replace` true.
  - `test_a_bad_path_or_bundle_says_why`: for a path without a file, a relative path and a text file, Core's cause shows as an alert and no job is made.
  - `test_import_stands_wherever_a_course_can_be_added`: the dialog, the empty page at 1280 px and the empty list at 375 px. On the empty page, hold the import as `_held_build` in `tests/integration/test_import_http.py` does, because that page goes away once the course exists. Assert the status, then release and wait until the job succeeded. In the phone's list, assert only that the job was queued with the right name, not the status text: Task 4's row removes the form.
  - `test_import_works_by_keyboard_on_a_phone`: at 375×600 in the dialog, the whole replacement by Tab, Space and Enter, then Escape. The document is never wider than 375 px.
  - `test_markup_in_a_bundle_shows_as_text`: `MARKUP` in the bundle's title, and in the name and the cause of a stubbed reply, shows as text, and `window.hacked` stays undefined.
- [ ] **Step 2: See them fail:** `uv run --locked pytest tests/browser/test_sharing.py -q -n 4`.
- [ ] **Step 3: Build it,** then format, lint, check and build.
- [ ] **Step 4: Check.** `tests/browser/test_sharing.py`, `tests/browser/test_sidebar.py`, `tests/integration/test_page.py` and the Python checks pass. A second build changes nothing in `S/static`.
- [ ] **Step 5: Commit** `feat(ui): import a course by its file's path`.

---

### Task 4: A row for an import into a new course

Items 18, 19 and 48. This takes over the row on #87's list.

**UI:** yes

**Files:**

- Create: `U/lib/course/ImportState.svelte`
- Modify: `U/lib/courses/line.ts`, `U/lib/courses/Sidebar.svelte`, `U/routes/s/[subject]/+page.svelte`, `U/lib/events/stream.ts`, the build in `S/static`
- Test: `tests/browser/test_sidebar.py`

**Interfaces:**

- Consumes, all in `line.ts`: `unfinishedJob(jobs)`, `newestReading(jobs)` (the newest ended job that is neither a run nor cancelled) and `jobWords(job)`. `seenAt(name)` and `markSeen(name, finishedAt)`. `JobInfo.progress: {done, total} | null`. `POST /api/jobs/{job_id}/retry` and `/cancel`.
- Produces, in `line.ts`:
  - `importOf(name: string, list: SubjectList | undefined, jobs: JobInfo[], readAt: number): JobInfo | null`
  - `newImports(list: SubjectList | undefined, jobs: JobInfo[], readAt: number): JobInfo[]`, one for each name, ignoring case
  - `importLine(job: JobInfo): Line`

**What to build:**

- **`importOf`** gives the import to show for a name without a course. `readAt` is the course list's `dataUpdatedAt`. In this order:
  1. The list is unread, or a listed or broken course has the name, ignoring case: null.
  2. Of the jobs with that name, ignoring case, one is unfinished: that job if it is an import, or else null.
  3. The newest ended reading isn't an import, or there is none: null.
  4. It failed or was interrupted: that job.
  5. It succeeded: that job if it finished after `readAt`, or else null. So the row stays until the list that holds the course arrives, and a course removed since has none.
- **`importLine`:** an unfinished job has `jobWords`, the tone `waiting` or `live`, and the job for Stop or Cancel. A failed one says `Import failed` and an interrupted one `Import stopped early`, both with the tone `trouble`. One that succeeded says `Importing`, with the tone `live` and no job.
- **`jobWords`** adds the percentage to a working import: `Importing, 42%`, rounded down. Without `progress`, or with a `total` of 0, it stays `Importing`. This holds for a replacing import too.
- **Sidebar:** after the courses, one `CourseRow` for each of `newImports`, with the job's `subject` as its name and no title. A failed or interrupted one is left out if `seenAt(name)` isn't before its `finished_at` and its page isn't open. Rows keep the name as their key, so the row becomes the course's. The phone's list counts these rows, so the first one takes the place of the form "Add a course".
- **After an import sent from the phone's form,** its row is the feedback. `Sidebar.svelte` gives that form an `onqueued` that keeps the name. As soon as a row with that name stands in the list, its link takes the focus, once, and only if the focus is in the form or on nothing (`document.body`). The row may appear before the reply does, so check on both. An import started elsewhere sets no name, so it never moves the focus, and a half-filled form is gone, as the header says.
- **A refused Stop or Cancel** is kept in `Sidebar.svelte` by job ID, no longer by the time the list was read. A row shows it while that job is unfinished and belongs to the row. Repeating the action clears it first. One row's refusal doesn't clear another's.
- **`stream.ts`:** when a read of exactly `["jobs"]` succeeds, the page holds a stream and a listed import is `running`, call the present `read(["jobs"])`. That function already waits until a second has passed since the last read. In a hidden tab, with Core gone and after the import's end, the reads stop by themselves.
- **Course page:** when no course has the name but `importOf` gives a job, `ImportState` stands where "There is no course named …" would be. While the job list was never read and didn't fail, it says `Loading…` instead of that sentence. The page marks an ended import as seen, as it does for a course's jobs.
- **`ImportState`** takes `job: JobInfo`:
  - Unfinished: `importLine(job).text` and a Stop or Cancel button, by the same rule as the row's.
  - Failed or interrupted: the line's text as heading, the cause (`job.error`, or else `job.reason`, or else `Groundly stopped before this finished.`), `There is no course named <name> now. Retry imports the bundle under that name.` and a Retry button. Never say that no course was made: the import may have been over a course that was removed since.
  - Succeeded, while the course list doesn't have the course yet: `importLine(job).text`, with no button and no cause.
  - A refused Stop, Cancel or Retry shows its cause as `role="alert"`, and goes when the action is repeated or another job is shown. That of a Stop or Cancel also goes when the job ends. Either way `["jobs"]` is read again, so the state follows the new job.

- [ ] **Step 1: Write the failing tests** in `tests/browser/test_sidebar.py`, with `World` and `index_job` unless a line says "real". `test_a_first_import_shows_in_activity_until_its_course_exists` states the opposite of item 18, so the first test replaces it. `test_an_imported_course_that_was_removed_has_no_row` stays as it is.
  - `test_an_import_into_a_new_course_has_a_row_until_the_course_exists`: queued shows `Waiting to import`; running with 42 of 100 shows `Importing, 42%`, and without progress `Importing`. A succeeded one that finished after the list was read keeps its row. Once the list has the course, there is one row with the course's own line. Read it folded too.
  - `test_the_percentage_rises_by_itself`: change only `World.jobs` from 10 of 100 to 60 of 100, without focus, reload or event. The line follows. After the job ended, no further read of `/api/jobs` happens within 2.5 s.
  - `test_a_failed_import_stays_until_it_is_opened`, for `failed` and `interrupted`: the row stays over a reload. Opening it shows the cause, `There is no course named incoming now. Retry imports the bundle under that name.` and Retry. After going to Settings, the row is gone, also after a reload, and the job is still listed there.
  - `test_a_course_removed_after_a_failed_import_over_it_keeps_the_row_until_opened`, for `failed` and `interrupted`: on Settings, `demo` is listed and the import over it ended badly. Then take `demo` out of the course list. Its row stays with the import's line. Opening it shows the cause and the same two sentences with `demo`, and nothing says that no course was made. After going to Settings, the row is gone.
  - `test_an_import_that_just_succeeded_shows_as_importing`: on `/s/incoming` with a working import, hold back the next reads of the course list and let the job list give it as succeeded. The page says `Importing`, with no Stop, Cancel or Retry, no cause and no "There is no course named". After the release with the course in the list, the page is the course's.
  - `test_retry_on_a_failed_import_makes_the_course`, real, without `World`: add a failed import `Job` for `apd` to the store, as `add_job` in `tests/browser/test_settings.py` does, whose `path` is where `sound_bundle` then writes a sound file. Open the row and press Retry by keyboard. The page becomes the course's without a reload.
  - `test_a_refused_retry_says_why`: a 409 with a cause shows as an alert, and the row stays.
  - `test_two_new_imports_have_two_rows`: one running and one queued. Cancel on the second leaves the first.
  - `test_a_cancelled_import_leaves_no_row`, and none for a failed import that a later successful import or reading of that name followed, before that course was removed.
  - `test_an_import_beside_a_course_of_the_same_name_in_another_case_has_no_row_of_its_own`.
  - `test_a_failed_import_on_a_phone`: at 375 px, the row in the list at `/`, then its page with Retry, never wider than 375 px. With no course at all, the list shows the row and not the way to add a course.
  - `test_an_import_sent_from_the_phones_form_focuses_its_row`, real, at 375 px without a course: hold the import as `_held_build` in `tests/integration/test_import_http.py` does, and send it from the form by keyboard. The form is gone, and the row stands there with its link focused. Move the focus to Settings: later reads don't take it back.
  - `test_an_import_from_elsewhere_takes_no_focus`: at 375 px without a course, type a path, then let the job list give an import. The row replaces the form, and its link isn't focused.
  - `test_a_refused_stop_shows_its_cause`, which exists: add the case of a running import, `Stop importing in demo`. Its last step becomes: after the focus event and 2.5 s, in which the list was read again, the cause still shows. Pressing again with the reply held clears it. After a second refusal, a list in which the job has ended clears it.
  - `test_a_refusal_on_one_row_stays_when_another_is_stopped`: two courses with a working job each. Both causes show.
  - `test_markup_in_an_imports_cause_shows_as_text`: `MARKUP` in `error` shows as text, and `window.hacked` stays undefined.
- [ ] **Step 2: See them fail:** `uv run --locked pytest tests/browser/test_sidebar.py -q -n 4`.
- [ ] **Step 3: Build it,** then format, lint, check and build.
- [ ] **Step 4: Check.** `tests/browser/test_sidebar.py`, `tests/browser/test_sharing.py`, `tests/browser/test_course_tabs.py`, `tests/browser/test_jobs_panel.py`, `tests/browser/test_status_group.py`, `tests/browser/test_one_alert.py`, `tests/browser/test_settings.py`, `tests/browser/test_subject_page.py`, `tests/browser/test_map_practice.py`, `tests/browser/test_runs.py`, `tests/browser/test_agent_picker.py`, `tests/browser/test_waiting_files.py`, `tests/browser/test_index_choice.py`, `tests/integration/test_page.py` and the Python checks pass. A second build changes nothing in `S/static`.
- [ ] **Step 5: Commit** `feat(ui): show an import into a new course in the sidebar`.

---

### Task 5: Check it for real

Items 15 to 19 on a running Core with the real models, in a real browser.

**Surfaces:** browser

**Files:** none. A fault found here is fixed, with a test, in the files of the task that owns it.

**Every command must reach only the Core this task starts.** Shell variables don't last from one call to the next, and without them `groundly` acts on `~/.groundly` and the student's own server. So keep `GROUNDLY_HOME` and `GROUNDLY_PORT` in a file in the scratch folder, and start each command with `. <that file> || exit 1`.

- [ ] **Step 1: Prepare.** Make a scratch folder outside the repository, with an empty home and a free port. Copy `~/.cache/groundly-tests/models` to the home's `models/`, or run `groundly models install` with this home if it is missing. Start Core with `uv run --locked groundly start`. Index `tests/fixtures/corpus/Lectures` as `demo`. For a course with a map and a question, import a bundle made with `sound_bundle` from `tests/server/bundles.py` as `apd`, and take one test of it on the page.
- [ ] **Step 2: Share.** In Chromium, download `demo` and `apd`, each with the files and without them. Compare each file's entry names with those of `groundly export` with the same parts. No entry's name holds `progress`. Import both under new names from the page, search in the copies of `demo`, and open a citation in the one with files. `apd` holds stub vectors, so don't judge its search.
- [ ] **Step 3: Refusals.** Move a course file away: Share names it, and nothing is downloaded. Put it back. Prepare a bundle with `curl` and the page's `Origin`, run `groundly stop` and `groundly start`, and fetch its ID: 404, and the home's `transfers/` holds no `export-*`. Prepare another without fetching it, and look again after 10 minutes, while the next steps run: 404, and its folder is gone.
- [ ] **Step 4: Import.** Import a large bundle, for example a course with four copies of a fixture PDF padded to 60 MB each, and watch the percentage rise without touching the page. Queue a second import beside it: two rows. Import over a taken name with the replacement confirmed. Import a bundle whose last file has a wrong digest: open the failed row, read the cause, put the sound bundle at that path and press Retry.
- [ ] **Step 5: By keyboard and on a phone.** Steps 2 and 4 once more, briefly, by keyboard only, and at 375 px, in dark and in light. Save screenshots of the Share dialog, in both, in the scratch folder for item 57, and name their full paths in the report.
- [ ] **Step 6: Clean up.** Run `groundly stop` for this Core only. `git status --short` is empty. `git diff --stat "$(git merge-base HEAD origin/main)" -- docs/superpowers/specs AGENTS.md CLAUDE.md .github` is empty, and against the same commit only `architecture.md` changed under `.claude/rules`. The merge base leaves out what came from `main`, if it was merged into the branch. Report each step with what was seen.
