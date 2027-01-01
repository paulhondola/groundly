# `cleanup-page` — Clean up the page and its tests: Implementation Plan

> **For agentic workers:** run this plan with `/servo-deliver`. Steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time. Read **Global Constraints** before any of them.

**Goal:** The page holds no unused or repeated part, its feature folders depend on each other in one direction only, and CI's lint fails when that breaks. Its browser tests lose what another test already covers. Behavior stays the same, except that a refused stop or retry uses the same words everywhere on the page. The labels of the buttons stay as they are.

**Architecture:** Three pieces move to an earlier folder. `vp lint` then holds an ordered list of folders: each may import only itself and the ones before it, so no circle is possible. The `ui` job of `ci.yml` already runs that command, so CI needs no change. The page changes come first and run against today's tests, the fullest set. Only then are tests merged and deleted.

**Tech Stack:** SvelteKit, Svelte 5, TanStack Query, bits-ui, Vite+ (`vp lint`), pnpm, Playwright for Python. No dependency is added.

**Spec:** [Code cleanup](../specs/2027-01-01-code-cleanup-design.md), Must items 24 to 26 and A to D · [Findings](../specs/2027-01-01-code-cleanup-findings-page.md)

**Card:** cleanup-page, #255

**Rule files changed:** none.

**Shared code:**
- `feat/cleanup-agents` (#249, PR 266): one line added in `tests/browser/test_course_tabs.py`, in `test_failed_files_say_so_when_the_job_cannot_be_read`. This plan leaves that test alone. Keep the line.
- `feat/engine-choice` (#112, only a plan so far): `lib/course/ShareDialog.svelte`, `tests/browser/test_sharing.py`, `apps/ui/openapi.json`, `schema.d.ts` and the committed build. Tasks 3 and 6 change the dialog's counts and frame, Task 7 the test helpers. Whichever lands second rebuilds the page instead of merging built files.
- #130 `material-reader` and then #118 `run-progress` build on this card and have no page code yet. #130 finds `Passages` in `lib/subjects` and can use `DialogFrame`.

**Lands after:** none.

**Approved runs:** none. No task starts a real agent.

**Removed guards and accepted limits:**

- Guard: the state that `MaterialTab.svelte` and the course page keep per course, and three `{#key}` blocks around `ShareDialog`, `ImportState` and `RunButton`, Task 5. Today: each of them, and also the `{#key params.subject}` of `routes/s/[subject]/+layout.svelte`, keeps one course's refusal, download or run away from another. After this change: only the layout's key does, and Task 5 shows which tests fail without it. Spec: orders it, in finding UI-4.
- Guard: a link made with `Button` that is `disabled` loses its address and gets `aria-disabled`, Task 1. Today: the code exists and no link is ever disabled. After this change: `disabled` on a link button does nothing. Spec: orders it, in finding UI-1.
- Guard: `PastTests.svelte` shows nothing for an empty list, Task 1. Today: both it and `PracticeTab.svelte` check. After this change: only `PracticeTab` does. Spec: orders it, in the findings' short list.
- Limit: refusals without a cause from Core, Task 4. Today: Activity says "could not cancel job 3" and the other places "could not stop job 3". After this change: all say "could not stop job 3". Spec: orders it, under "What changes for a student".
- Limit: what is read again after a stop or a retry, Task 4. Today: the sidebar and an import's page read only the job list again. Activity, a strip and Material (there also after "Read the folder again" and a change of index) read the list, every job detail on screen and an open "Where time went". After this change: all five read only the list. Core announces each change of a reading, an import or a run, and the event stream then reads that job's detail again. Without a stream, a detail on screen stays as it was until the stream is back, which reads everything. An open "Where time went" isn't read again by a press. Spec: accepts it, in finding UI-2.
- Limit: when a refusal shows, Task 4. Today: Activity shows it before anything is read again; the sidebar and an import's page after the job list was read; a strip and Material after the list, every job detail on screen and an open "Where time went" were read. After this change: all five show it after the job list was read, and wait for nothing else. So it comes later in Activity, by that one read, at the same time in the sidebar and on an import's page, and no later on a strip and on Material. Showing it before the read would tie a strip's refusal to the run's old state and hide it. Spec: doesn't say.
- Limit: the labels of the buttons, Task 4. Today: for a running reading or import, Activity says "Cancel" and the other places say "Stop"; a waiting run has "Remove" in Activity and on its strip, and "Cancel" in the sidebar. After this change: the same. Task 4 makes only the words of a refusal the same. Spec: doesn't say whether "the same words everywhere on the page" covers the labels too.
- Limit: the header of "Add a course", Task 6. Today: title and Close are centered on each other. After this change: they are aligned at the top, as in Share, which moves Close by about 2 px. Spec: doesn't say; finding UI-7 orders one frame.
- Limit: the folder rule reads static imports and `export … from`, Task 2. Today: no folder rule exists. After this change: a dynamic `import()` across folders isn't noticed; the page has none. Spec: doesn't say.
- Limit: "all three browsers", Task 10. Today: CI runs all of `tests/browser` in Chromium and only the tests marked `critical` in Firefox and WebKit, as `.claude/rules/conventions.md` says. After this change: the same, and Task 10 also runs the focus tests once in Firefox and WebKit. Spec: doesn't say whether item 26 means every test.
- Guard: 10 browser tests and 3 parametrized cases that another test covers, Tasks 8 and 9. Today: a broken behavior fails two tests. After this change: one test fails for it, and each step names that test and shows it failing. Spec: orders it, in findings UI-20, UI-25, UI-27, UI-29, UI-30 and the short list under "Tests".

**Paul's part:** none.

## Findings checked again

Compared with `8401bd6e`, which holds #117 and #122, the two cards this one waited for. All still hold.

| Finding | Result |
| --- | --- |
| UI-1, UI-8, UI-11 | done, Task 1 |
| Short list under "Code" | done, Task 1 |
| UI-40 | done, Task 2. `vp lint` does read imports inside `.svelte` files, so no test of the import table is needed |
| UI-3, UI-9, UI-10 | done, Task 3 |
| UI-6 | changed, Task 3: the course page's tab counts stay, because the number and its words stand in separate elements. Other places that write such a count inline aren't in the finding and were there at the audit, so they stay too |
| UI-2 | done, Task 4, with `exact: true` for all five. The labels of the buttons stay, see above |
| UI-4 | done, Task 5 |
| UI-5 | dropped, Task 6, under Step 2's condition: the helper and its four calls came out at about 38 lines against 32 for the four copies (about 31 against 29 without imports and comments), so the four copies stay. The two places that had no test of their own have one now |
| UI-7 | done, Task 6 |
| UI-22 | changed, Task 7: one more copy in `test_course_tabs.py` (`how == "reloaded"`) and five in `test_agent_limit.py` (#117) join |
| UI-23 | changed, Task 7: the same helpers written inline in other files, and in `test_agent_limit.py` (#117), join |
| UI-24, UI-26, UI-41 | done, Task 7 |
| UI-20, and the third case at `test_runs.py:976` | done, Task 8 |
| UI-25, UI-27 to UI-31, and the two wrappers in `test_course_tabs.py` | done, Task 9 |
| Also fix | done, Task 9 |
| "Looks redundant, keep" | kept, all of it |

Item D adds the long lines to Task 7: nine in `tests/browser`. The comment of UI-41 is the only one in this card's files that tells history.

## Global Constraints

- Work from the repository root on `feat/cleanup-page`. Read `AGENTS.md`, its three rule files, and the spec's "How a card works" and "What holds for every card" first. `lib/` below is `apps/ui/src/lib/`, and `static/` with no other path is `apps/server/src/groundly_server/static/`, the committed build.
- Change only the files a task names, and the built files. Never change `.github/`, `.claude/`, `.servo/`, `AGENTS.md`, a spec, `apps/ui/openapi.json`, `lib/api/schema.d.ts`, `apps/ui/package.json`, a lockfile, or anything in `services/` and `packages/`. In `apps/server` only the build changes.
- Keep everything the findings list under "Looks redundant, keep".
- **Setup:** `uv sync --locked --all-packages` if `.venv` is missing. `pnpm install --frozen-lockfile` in `apps/ui` if `node_modules` is missing. Use pnpm only, never bun or npm. Run Python only through `uv run --locked`.
- **Rebuild:** the browser tests read the committed build. After every change in `apps/ui`, run `pnpm run build` in `apps/ui` before testing, and commit the changed files of `static/` with the source.
- **Break:** make the change, rebuild if it is in `apps/ui`, run the named test, see it fail for that reason, undo the change, rebuild, and check with `git diff` that neither the source nor `static/` still holds it. Write into the commit message what was broken and what failed. The PR lists these. If the named test doesn't fail, don't delete: move the missing assertion into it first, or keep the test and report it.
- One commit for each commit step, with the finding's ID in the subject. A deletion, a merge and an "Also fix" never share a commit. Add no co-author line.
- Tests: `uv run --locked pytest tests/browser/<file>.py -q -n 4 --dist worksteal`. Run one test without `-n` first, so that docling's models are in `~/.cache/groundly-tests`. Never run the full suite. Only Task 10 runs all of `tests/browser`.
- A test that fails on the unchanged code too is not this card's: compare with a worktree of `$(git merge-base HEAD origin/main)` outside this one, and report it.
- This repository is public. Name no course, and no file that Git ignores, in a commit or the PR.
- Comments state intent, never history. No Python line is longer than 100 characters. An edit hook removes unused imports after each Python edit: change the body first, add the import last.
- The **page checks**, in `apps/ui`: `pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check`, then `pnpm run build`.
- The **Python checks**:
  ```sh
  uv run --locked --all-packages ruff check tests
  uv run --locked ruff format --check .
  uv run --locked --all-packages pyrefly check
  uv run --locked --all-packages lint-imports --no-cache
  ```

---

### Task 1: Delete what the page doesn't use (UI-1, UI-8, UI-11, short list)

**UI:** yes

**Files:**
- Modify: `lib/components/ui/button/button.svelte`, `lib/components/ui/button/index.ts`, `lib/components/ui/input/input.svelte`, `lib/components/ui/input/index.ts`, `apps/ui/src/app.css`, `apps/ui/components.json`
- Modify: `lib/storage.ts`, `lib/courses/line.ts`, `lib/courses/seen.svelte.ts`, `lib/courses/Sidebar.svelte`, `lib/practice/PastTests.svelte`
- Modify: `apps/ui/src/routes/s/[subject]/+page.svelte`, `apps/ui/src/routes/s/[subject]/test/+page.svelte`
- Modify, comments only: `lib/runs/RunButton.svelte`, `lib/map/TopicPanel.svelte`, `lib/runs/visit.svelte.ts`
- Delete: `icon-192.png`, `icon-512.png`, `icon-maskable-512.png` in `apps/ui/static`

- [x] **Step 1: Search again.** Look for a user of each name below in `apps/`, `tests/`, `bench/` and `tooling/`, without the built files. If one is used now, keep it and report it.
- [x] **Step 2: Button and input (UI-1).**
  - `button.svelte`: remove the variants `secondary` and `link` and the sizes `lg` and `icon-lg`. On the `<a>`, `href` is passed as it is, and `aria-disabled`, `role` and `tabindex` go. The classes in the base string that start with `aria-disabled:` stay, because real buttons use them.
  - `input.svelte`: remove the `type="file"` branch, `files` and the `data-slot` prop.
  - Both `index.ts` files export only `Button` and only `Input`.
  - `app.css`: remove the tokens `--secondary` (light and dark), `--color-secondary`, `--color-secondary-foreground`, `--color-sidebar-foreground` and `--color-card-foreground`.
- [x] **Step 3: Fields and functions (UI-8, UI-11).**
  - `storage.ts`: remove `remove`. The `"session"` area stays.
  - `line.ts`: remove `name` and `brokenCourse` from `Facts`; where `brokenCourse` was read, use `!course`. `Sidebar.svelte` stops passing both.
  - `seen.svelte.ts`: remove `openCourse`. The course page calls `seenAt` in its place, still inside `untrack`, because `seenAt` follows every mark. Comments that name `openCourse` say "the time kept before this opening" instead.
- [x] **Step 4: Short list.**
  - Test page: `heading` is `scopeTitle`, so use that. `blank` takes no parameter.
  - Course page: remove the `{#if alerts.length > 0}` around the `{#each}`.
  - `PastTests.svelte`: remove the `{#if attempts.length > 0}`. Check first that `PracticeTab.svelte` renders it only for a list that isn't empty.
  - `components.json`: remove the alias `hooks`.
  - Delete the three icons. Keep `favicon.ico` and `apple-touch-icon.png`. After the build, `static/` must not hold the three either.
- [x] **Step 5: Run** the page checks, and `test_appearance.py`, `test_sidebar.py`, `test_subject_page.py`, `test_taking_a_test.py`, `test_course_tabs.py` and `test_map_practice.py` of `tests/browser`. All pass. `git diff --stat` shows nothing outside this task's files and `static/`. Commit: `refactor(ui): delete what the page doesn't use (UI-1, UI-8, UI-11)`.

### Task 2: One direction between the feature folders (UI-40)

Item 25. **UI:** yes, markup moves but doesn't change.

**Files:**
- Move: `lib/courses/Mark.svelte` → `lib/components/Mark.svelte`; `lib/map/Passages.svelte` → `lib/subjects/Passages.svelte`
- Modify: `lib/courses/line.ts`, `lib/courses/CourseRow.svelte`, `lib/status/StatusGroup.svelte`, `lib/map/TopicPanel.svelte`, `lib/practice/AnswerCard.svelte`, `lib/practice/Question.svelte`, `lib/events/stream.ts`, `lib/jobs/queries.ts`, `lib/jobs/JobsPanel.svelte`, `lib/runs/RunStrip.svelte`, `apps/ui/vite.config.ts`

- [x] **Step 1: Add the rule and see it fail.** In `vite.config.ts`, keep `"import/no-cycle": "error"` and add to `lint`:
  ```ts
  // Each folder of src/lib may import itself and the folders before it, so none form a circle.
  // A new folder is refused until it has its place here.
  const FOLDERS = [
    "api", "components", "status", "subjects", "activity", "jobs",
    "practice", "events", "courses", "runs", "map", "course",
  ];
  const only = (files: string, allowed: string[]) => ({
    files: [files],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["#lib/*/**", "../**", ...allowed.map((folder) => `!#lib/${folder}/**`)],
              message: "This folder may not import that one: see FOLDERS in vite.config.ts.",
            },
          ],
        },
      ],
    },
  });
  // in `lint`:
  overrides: [
    only("src/lib/**", []),
    ...FOLDERS.map((folder, i) => only(`src/lib/${folder}/**`, FOLDERS.slice(0, i + 1))),
  ],
  ```
  Run `pnpm exec vp lint` in `apps/ui`. Expected: exactly four files fail: `AnswerCard.svelte` and `Question.svelte` (`map/Passages`), `StatusGroup.svelte` (`courses/Mark`) and `JobsPanel.svelte` (`events/stream`). If others fail, code came to `main` since: report it before moving anything that isn't listed here.
- [x] **Step 2: Move the three pieces.**
  - `Mark.svelte` exports its own type from a module script, `export type Tone = "calm" | "live" | "waiting" | "news" | "trouble"`. `Line.tone` in `line.ts` uses it.
  - `Passages.svelte` keeps its content.
  - `STEP_WORDS` and `runWords` go to `lib/jobs/queries.ts` with their comment. `stream.ts` keeps nothing of them.
- [x] **Step 3: Run** the page checks. Expected: the lint passes.
- [x] **Step 4: Plant the violations.** One at a time, with `pnpm exec vp lint`, the command of CI. Each must exit with an error that names the file and says "This folder may not import that one", because `import/no-cycle` alone proves nothing about this rule. Each is undone before the next:

  | File | Planted import |
  | --- | --- |
  | `lib/status/StatusGroup.svelte` | `importLine` from `#lib/courses/line.js` |
  | `lib/practice/Question.svelte` | the type `TopicNode` from `#lib/map/filter.js` |
  | `lib/practice/AnswerCard.svelte` | the same type from `../map/filter.js` |
  | `lib/jobs/JobsPanel.svelte` | `followEvents` from `#lib/events/stream.js` |
  | `lib/planted/one.ts`, a new folder | `api` from `#lib/api/client.js` |

  Delete `lib/planted`. `git diff` shows none of them.
- [x] **Step 5: Run** `test_sidebar.py`, `test_status_group.py`, `test_jobs_panel.py`, `test_runs.py`, `test_result_page.py`, `test_taking_a_test.py` and `test_subject_page.py`. Commit: `refactor(ui): feature folders depend in one direction, and the lint holds it (UI-40)`, with the five plants in the message.

### Task 3: One function for what is written again and again (UI-3, UI-6, UI-9, UI-10)

**UI:** yes

**Files:**
- Modify: `lib/api/errors.ts`, `lib/utils.ts`
- Create: `lib/activity/failure.svelte.ts`
- Delete: `lib/map/questions.ts`
- Modify: the users named below

- [x] **Step 1: `unwrap` (UI-3).** In `lib/api/errors.ts`: `unwrap<T>(answer: { data?: T; error?: unknown }, fallback: string)`. It throws `new Error(message(answer.error, fallback))` when there is an error, and returns the data otherwise, typed as today without `undefined`. Use it for every `if (error) throw new Error(message(error, …)); return data;`, 18 in all: `subjects/queries.ts` (5), `practice/queries.ts` (4), `activity/queries.ts` (3), `jobs/queries.ts` (2), `courses/ImportCourse.svelte` (2), `courses/standings.ts`, and `agentsQuery` in `runs/queries.ts`. Each keeps its fallback text. The lines that turn a 404 into `notFound` or `gone` stay before it. `startRun` stays as it is, because its error carries a code.
  Afterwards `grep -rn "throw new Error(message" apps/ui/src` finds only `unwrap`. Run the page checks, then `test_one_alert.py`, `test_activity.py` and `test_sharing.py`. Commit: `refactor(ui): unpack Core's answers in one place (UI-3)`.
- [x] **Step 2: `counted` (UI-6).** In `lib/utils.ts`: `counted(n: number, one: string, many = `${one}s`): string` gives "1 file" or "2 files". It replaces:
  - the local helpers in `course/ShareDialog.svelte`, `courses/ImportCourse.svelte`, `activity/words.ts` (`many`), `jobs/queries.ts` (`count`) and `courses/line.ts` (`some`), and `questionCount` of `map/questions.ts`, which goes (users: `course/StudyNext.svelte`, `map/TopicMap.svelte`, `map/TopicPanel.svelte`);
  - the same written out in `course/waiting.ts`, which keeps its sentences.

  `line.ts` has a local `counted` inside `jobWords` with another meaning: rename that one to `progress`. The tab counts of the course page stay. Every sentence reads as before, spaces included. Run the page checks, then `test_sharing.py`, `test_activity.py`, `test_waiting_files.py`, `test_map_practice.py`, `test_runs.py`, `test_sidebar.py` and `test_subject_page.py`. Commit: `refactor(ui): write a count in one place (UI-6)`.
- [x] **Step 3: The result page (UI-9).** `attempts/[id]/+page.svelte` imports `scope` and `when` from `#lib/practice/PastTests.svelte` and drops its own. Widen the parameter of `scope` to `Pick<Summary, "scope_title" | "scope_topic_id">`. Both fields are required in both types, so `null` is the only empty value.
- [x] **Step 4: A failure that stays (UI-10).** `lib/activity/failure.svelte.ts` exports `lastFailure(read: () => Failed & { isError: boolean; isSuccess: boolean }): { readonly current: Failed | null }`. It holds the `$state.raw` and the `$effect` that `AgentCalls.svelte` and `TimeTree.svelte` each have today, with their comment. Inside the effect it reads all four fields before it branches, because TanStack follows only fields that were read. Both components use it.
  **Break:** never set the failure. `test_activity.py` must fail in a test for each of the two components; name them.
- [x] **Step 5: Run** the page checks, `test_activity.py`, `test_jobs_panel.py` and `test_result_page.py`. Commit: `refactor(ui): share the test's scope and the lasting failure (UI-9, UI-10)`.

### Task 4: Stop and retry a job in one way (UI-2)

**UI:** yes

**Files:**
- Modify: `lib/jobs/queries.ts`, `lib/jobs/JobsPanel.svelte`, `lib/courses/Sidebar.svelte`, `lib/runs/RunStrip.svelte`, `lib/course/ImportState.svelte`, `lib/course/MaterialTab.svelte`
- Test: `tests/browser/test_jobs_panel.py`

- [x] **Step 1: Write the failing test.** `test_a_refused_stop_without_a_cause_says_stop(site, page)` in `test_jobs_panel.py`: with `serve_jobs`, one running job 3; the route `**/api/jobs/3/cancel` answers status 500 with the body `boom`. Open `/settings` and press its button `Cancel`. The job's `alert` has the text `could not stop job 3`. Run it. Expected: it fails with "could not cancel job 3".
- [x] **Step 2: Move the helper.** From `MaterialTab.svelte` to `lib/jobs/queries.ts`, with its comment:
  - `act(client: QueryClient, request: () => Promise<{ error?: unknown }>, fallback: string): Promise<string | null>`. It gives Core's refusal, `UNREACHABLE` if the request never arrived, or null. Before it returns it waits for `invalidateQueries({ queryKey: ["jobs"], exact: true })`. Without `exact` the key also matches each job's detail and its "Where time went", and the refusal would wait for those too. The event stream reads the detail of a changed reading, import or run by itself.
  - `stopJob(client, id)` with the fallback `could not stop job ${id}`, and `retryJob(client, id)` with `could not retry job ${id}`. Both give what `act` gives.
- [x] **Step 3: Use it in the five places.** Each clears its old refusal before the call and stores the text after it, where it stores it today. The labels of the buttons don't change:
  - `Sidebar.stop`: `refusals[id]`.
  - `RunStrip.stop`: `failed`, with the `stamp` of the moment after the call. Before it, a refusal of a run that just ended would be hidden.
  - `JobsPanel`: `refused[id]` with its `action`, which still decides when the message goes.
  - `ImportState`: `refusal` with `id` and `retry`, both taken before the call.
  - `MaterialTab`: `stop` and `retry` use the two functions; `read` and `choose` use `act`.
- [x] **Step 4: Run** the page checks, and `test_jobs_panel.py`, `test_sidebar.py`, `test_status_group.py`, `test_course_tabs.py`, `test_index_choice.py`, `test_runs.py`, `test_settings.py` and `test_low_window.py`. Expected: the new test passes, and `grep -rn "could not cancel" apps/ui/src tests` finds nothing. Commit: `refactor(ui): stop and retry a job in one way (UI-2)`.

### Task 5: Leave the course to the layout's key (UI-4)

**UI:** yes

**Files:**
- Modify: `lib/course/MaterialTab.svelte`, `apps/ui/src/routes/s/[subject]/+page.svelte`, `apps/ui/src/routes/s/[subject]/attempts/[id]/+page.svelte`
- Break only: `apps/ui/src/routes/s/[subject]/+layout.svelte`

- [x] **Step 1: Simplify.** The layout's `{#key params.subject}` builds the page anew for each course.
  - `MaterialTab.svelte`: `choosing` is a plain `$state(false)`. The `SvelteSet`, its import, the effect that resets `switchRefused` and `sinceIndex`, and the two comparisons of `subject` with `target` go. `const target = subject` stays, and so does the reread of `indexesQuery(target)`: after the wait the student may be on another course. Writing to the select of a page that is gone does no harm.
  - Course page: `knownIndex` is `let knownIndex: string | undefined`. `name` and `shown` go; use `params.subject`. `opened` is read once when the page is built: `const opened = untrack(() => seenAt(params.subject))`. The line `void opened` goes, because that read now always comes before the effects. Its comment says that the time is the one kept before this opening, and that marks and a change of the query string don't move it.
  - Remove the `{#key}` around `ShareDialog`, with its comment, and around `ImportState`; and the `{#key subject}` around `RunButton` on the result page.
- [x] **Step 2: Run** the page checks, and `test_index_choice.py`, `test_sharing.py`, `test_course_tabs.py`, `test_runs.py`, `test_sidebar.py` and `test_result_page.py`. All pass.
- [x] **Step 3: Break the one guard that is left.** Replace the layout's `{#key}` block with its content. These must fail:
  - `test_index_choice.py::test_navigating_between_material_tabs_clears_switch_refusal`
  - `test_sharing.py::test_closing_share_while_it_prepares_downloads_nothing[course]`
  - `test_index_choice.py::test_navigating_to_another_course_triggers_no_spurious_outline_reread`

  If one passes, the guard it stands for is unproven: add an assertion that fails without the key before you commit, in that test. **Break** `opened` too: make it a `$derived.by` that reads `page.url.search` and then `untrack(() => seenAt(…))`. `test_course_tabs.py::test_a_tab_marks_an_interrupted_run` must fail: its run ended before the page opened, and only the query string changes after that.
- [x] **Step 4: Commit:** `refactor(ui): leave the change of course to the layout (UI-4)`.

### Task 6: One way to keep the focus, one dialog frame (UI-5, UI-7)

**UI:** yes. Item 26: keyboard focus and announcements are as before.

**Files:**
- Create: `lib/focus.svelte.ts`, `lib/components/DialogFrame.svelte`
- Modify: `lib/course/ImportState.svelte`, `lib/courses/CourseRow.svelte`, `lib/runs/RunButton.svelte`, `lib/runs/RunStrip.svelte`, `lib/courses/Sidebar.svelte`, `lib/course/ShareDialog.svelte`
- Test: `tests/browser/test_sidebar.py`, `tests/browser/test_runs.py`

- [x] **Step 1: Pin the two places without a test**, on today's page.
  - `test_sidebar.py::test_stop_on_a_row_stops_its_run`: after the job is cancelled, `stop` has count 0 and `row(page)`, the course's link, is focused.
  - New in `test_runs.py`, `test_a_strip_above_the_topics_keeps_the_focus(run_site, page)`: `_mapped`, then `listed(page, job(9, topic=topic_id, state="running"))`. The route `**/api/jobs/9/cancel` calls `listed` again with the same job `cancelling`, then answers with that job. Open the map, focus `Stop run` and press Enter. The button has count 0, and `strip(page, "Question")` is focused.

  Both must pass before the page changes. **Break** each once: remove the `$effect.pre` of `CourseRow.svelte`, then that of `RunStrip.svelte`, and see its test fail. Commit: `test(browser): pin the focus of a row and of a strip above the topics (UI-5)`.
- [x] **Step 2: Write the helper.** `lib/focus.svelte.ts`, which imports no feature folder:
  ```ts
  /** Keeps the focus near a button that goes away. When what `watch` reads changes while `held`
   * says the focus is there, `target` gets it, unless it has gone elsewhere by itself. */
  export function keepFocus(
    watch: () => unknown,
    held: () => boolean | undefined,
    target: () => HTMLElement | null | undefined,
  ): void
  ```
  In one `$effect.pre`: call `watch`; return unless `held()`; call `target()` before `tick()`, because a strip can be gone after it; after `tick()`, focus it only if `document.activeElement === document.body`.

  | Place | `watch` | `held` | `target` |
  | --- | --- | --- | --- |
  | `ImportState` | `action` | its `button` matches `:focus` | `root` |
  | `CourseRow` | `action?.id` | its `button` matches `:focus` | the row's `a` |
  | `RunButton` | `run?.id`, `run?.state`, `available`, `offer` | `host` contains the active element | `host` |
  | `RunStrip` | `run.id`, `run.state` | `root` contains the active element | `root.closest("[data-run-host]")` |

  Each place keeps its own comment. If the helper and its four calls are longer than the four copies they replace, drop UI-5: keep the copies and the tests of Step 1, and say so in the PR.
- [x] **Step 3: Prove each place.** Run the page checks and the five tests below; then remove the call in one place at a time, and its test must fail: **Dropped** under Step 2's condition: the helper and its four calls came out at about 38 lines against 32 for the four copies (about 31 against 29 without imports and comments), so the four copies stay and there is no call to prove.

  | Place | Test |
  | --- | --- |
  | `ImportState` | `test_sidebar.py::test_the_focus_stays_on_the_page_when_stopping_takes_the_button` |
  | `CourseRow` | `test_sidebar.py::test_stop_on_a_row_stops_its_run` |
  | `RunButton` | `test_runs.py::test_stop_and_remove_work_by_keyboard` |
  | `RunStrip` | `test_runs.py::test_a_strip_above_the_topics_keeps_the_focus` |

  `test_runs.py::test_the_strip_keeps_the_focus_in_a_phone_sheet` passes too. Commit: `refactor(ui): keep the focus in one way (UI-5)`.
- [x] **Step 4: One dialog frame (UI-7).** `DialogFrame.svelte` takes `title: string` and `children`. It holds `Dialog.Portal`, the overlay, `Dialog.Content` with the class string both have today, and the header with `Dialog.Title` and `Dialog.Close`. The header is Share's: `items-start`, `min-w-0` on the title and `shrink-0` on Close, which a long title needs. `Dialog.Root` and the trigger stay where they are, and so does Share's `onOpenChange`.
  Run the page checks, `test_sharing.py`, `test_sidebar.py`, `test_settings.py` and `test_low_window.py`. Commit: `refactor(ui): one frame for both dialogs (UI-7)`.

### Task 7: Share the helpers of the browser tests (UI-22, UI-23, UI-24, UI-26, UI-41, item D)

No case, input or assertion goes in this task, and no file of the page changes.

**Files:**
- Modify: `tests/browser/course.py`, `tests/browser/conftest.py`, and the test files named below

- [ ] **Step 1: "Hold this request" (UI-22).** In `course.py`: `async def held(page: Page, path: str) -> asyncio.Event`, the body of `held_prepare` in `test_sharing.py` with the address as a parameter. It replaces `held_prepare` and each local route handler whose whole body is `await <event>.wait()` and `await route.continue_()`:
  - `test_agent_picker.py`: 4, near lines 252, 324, 355 and 388
  - `test_agent_limit.py`: 5, near lines 253, 339, 359, 380 and 531
  - one each in `test_course_tabs.py` (`how == "reloaded"`, near 896), `test_map_practice.py` (81), `test_runs.py` (837), `test_sharing.py` (773), `test_sidebar.py` (958) and `test_taking_a_test.py` (628)

  A handler that also counts, answers, refuses or sets another event stays. Run the eight files. Commit: `test(browser): hold a request in one way (UI-22)`.
- [ ] **Step 2: Small helpers (UI-23).** In `course.py`:
  - `async def focus(page) -> None` sends the window's `focus` event. It replaces the three copies in `test_status_group.py`, `test_course_tabs.py` and `test_sidebar.py`, and the same line written out in `test_map_practice.py`, `test_result_page.py` and `test_runs.py`.
  - `def asked(page, path: str) -> list[str]` gives the addresses of all requests from now on whose path, without the query, ends with `path`. It replaces `asked` in `test_runs.py`, `reads` in `test_status_group.py` and `searches` in `test_course_tabs.py`, and the same written out in `test_agent_limit.py` (`/usage` three times, `/codex/usage`), `test_agent_picker.py` (`/options`), `test_index_choice.py` (`/api/subjects/b/outline`), `test_jobs_panel.py` (`/trace`) and `test_sidebar.py` (`/search`). Every caller names its path. `job_reads` in `test_jobs_panel.py` and recorders that also hold or answer stay.
  - `async def no_sideways_scrolling(page) -> None` asserts that the document's `scrollWidth` is at most its `clientWidth`. It replaces the helpers in `test_activity.py` and `test_sharing.py`, and the same check written out in `test_course_tabs.py`, `test_index_choice.py`, `test_jobs_panel.py`, `test_map_practice.py`, `test_result_page.py`, `test_subject_page.py` and `test_taking_a_test.py`. Where the old form returned a value, its `assert` goes, and the call is awaited. Checks against a fixed number, or of one element, stay.

  Update every importer: `test_activity.py` takes `reads`, `test_one_alert.py` takes `focus`, and `test_index_choice.py` and `test_sidebar.py` take several. Afterwards a search for each old name and its old module finds nothing.

  The fixture `gate` moves from `test_jobs_panel.py` to `tests/browser/conftest.py`. Its imports and `__all__ = ["gate"]` go from `test_course_tabs.py`, `test_index_choice.py`, `test_one_alert.py`, `test_runs.py`, `test_sidebar.py` and `test_status_group.py`. `test_waiting_files.py` keeps its own import of another `gate`, and its `__all__`.
- [ ] **Step 3: Run** every file this step changed, plus `test_waiting_files.py` and `test_low_window.py`. The number of collected tests (`--collect-only -q`) in `tests/browser` is the same as before the task. Commit: `test(browser): share the small helpers (UI-23)`.
- [ ] **Step 4: Attempts and the way to Submit (UI-24).**
  - `test_result_page.py`: `_submit_drawn(site, drawn, answers) -> int` sends the given answers, asserts status 200 and returns the attempt's id. `test_an_unanswered_question_says_so`, `test_answers_and_comments_are_shown_as_text` and `test_a_question_removed_before_submitting_is_mentioned` use it, each with the answers it builds today. The last one takes the id from it instead of from the list of attempts.
  - `test_taking_a_test.py`: split `_to_submit`. `_to_last(page)` presses ArrowRight until `Submit` shows, and `_to_submit(page)` calls it and then presses Submit, and "Submit anyway" if asked. The three loops in `test_unanswered_questions_are_asked_about_first` and `test_a_failed_submit_keeps_every_answer` become `_to_last`. What these tests press and check afterwards stays, because they look at the dialog first. `test_low_window.py` imports `_to_submit` and doesn't change.
- [ ] **Step 5: A job of the list (UI-26).** `now(seconds: int = 0)` from `test_runs.py` and `index_job(job_id, state, **fields)` from `test_course_tabs.py` move to `course.py`. `moment` and `listed_job` of `test_jobs_panel.py` go: `listed_job` is `index_job`, and `moment(timedelta(seconds=5))` is `now(-5)`. Mind the sign: `now` adds and `moment` took away. Update the imports in `test_index_choice.py`, `test_low_window.py`, `test_runs.py`, `test_sharing.py` if it has one, and `test_sidebar.py`.
- [ ] **Step 6: Comment and lines (UI-41, D).** `test_jobs_panel.py`: "longer than the old idle poll" becomes "long enough for a poll to show". Shorten the lines over 100 characters without changing what a test sends or expects: `conftest.py:1`, `course.py:104`, `test_agent_picker.py` (3), `test_index_choice.py` (1), `test_moved_site.py` (1) and `test_taking_a_test.py` (2). Then this prints nothing:
  ```sh
  git ls-files 'tests/browser/*.py' | xargs awk 'length($0) > 100 { print FILENAME ":" FNR }'
  ```
- [ ] **Step 7: Run** the changed files, `test_low_window.py`, `test_moved_site.py` and the Python checks; the number of collected tests is still the same. Two commits: `test(browser): one way to submit and one job of the list (UI-24, UI-26)` and `style: tidy the browser tests' lines and a comment (UI-41)`.

### Task 8: Delete what `test_runs.py` tests twice (UI-20)

**Files:**
- Modify: `tests/browser/test_runs.py`, `tests/browser/test_agent_picker.py`, `tests/browser/test_course_tabs.py`, `tests/browser/test_status_group.py`
- Break only: `apps/ui/src`

- [ ] **Step 1: Move the assertions first.**
  - `test_the_end_of_a_map_run_stays_beside_the_new_map`: set `window.loaded = true` on `page` after its `goto`. After the topic's button shows, `window.loaded` is still `True`.
  - `test_agent_picker.py::test_every_place_says_why_no_run_can_start`: after the last `says_why()`, on the result page, `button(page, "Grade now")` has count 0.
  - `test_course_tabs.py::test_a_course_without_files_says_what_comes_first`: before the click on "Go to Material", wait 1.5 s. Then "this test has no sandbox" has count 0 and no request for the agents was made. The check at the end stays.
  - `test_status_group.py::test_a_failed_stop_on_a_strip_is_forgotten_once_the_run_finished`: for both places, the strip's `alert` has the text `REFUSAL` before it is forgotten.
  - Merge `test_a_change_of_query_string_keeps_an_ended_strip` into `test_a_stopped_run_keeps_its_strip_on_this_visit`. After "Stopped": wait 200 ms, `go(page, "/s/demo?from=here")`, wait 500 ms, still "Stopped". Keep the comment that the run shows by the visit alone, with no time kept before this opening. Then `marked(…)`, `focus(page)` from `tests/browser/course.py`, wait 500 ms, still "Stopped". This order keeps the first case's start, where no wait for a kept time came before. The first of the two tests goes with this merge.

  Run the four files. Commit: `test(browser): move the checks of repeated run tests (UI-20)`.
- [ ] **Step 2: Break and delete.** For each test, the remaining one must fail on the break:

  | Delete from `test_runs.py` | Break in the page | Must fail |
  | --- | --- | --- |
  | `test_a_run_that_stored_nothing_says_so` | `countWords` gives null for a write run | `test_runs.py::test_every_chore_that_stored_nothing_says_so[write-…]` |
  | `test_the_button_fits_a_phone` | `min-w-[40rem]` on the start button in `RunButton.svelte` | `test_agent_picker.py::test_the_picker_fits_a_small_phone` |
  | `test_create_topic_map_runs_and_the_map_appears_without_a_reload` | first, `onJob` in `events/stream.ts` rereads nothing of a finished job's course; then, it calls `location.reload()` instead | `test_runs.py::test_the_end_of_a_map_run_stays_beside_the_new_map`, both times |
  | `test_the_result_page_says_why_a_grade_run_cant_start` | first, the start button in `RunButton.svelte` shows without `available`, beside the cause; then, the result page passes no `sentence` | `test_agent_picker.py::test_every_place_says_why_no_run_can_start`; then `test_result_page.py::test_a_provisional_score_says_what_to_tell_the_agent` |
  | `test_a_subject_with_nothing_indexed_keeps_its_no_map_box` | `offer` in `MapTab.svelte` without `indexed === true` | `test_course_tabs.py::test_a_course_without_files_says_what_comes_first` |
  | `test_a_refused_stop_shows_on_a_strip_above_the_map` | no `role="alert"` in `RunStrip.svelte` | `test_status_group.py::test_a_failed_stop_on_a_strip_is_forgotten_once_the_run_finished[above the topics]` |
  | the third case of `test_the_cause_comes_from_the_agents_answer` | no `install_command` in the cause of `RunButton.svelte` | `test_runs.py::test_a_missing_adapter_is_named_with_its_install_command` |

  For the merged test, `beforeNavigate` in `apps/ui/src/routes/+layout.svelte` calls `enter()` at every navigation: `test_runs.py::test_a_stopped_run_keeps_its_strip_on_this_visit` must fail after the change of the query string.
- [ ] **Step 3: Run** the five files, `uv run --locked pytest tests/architecture/test_parity_matrix.py -q` and the Python checks. `git diff` shows nothing in `apps/`. None of the deleted names stands in `docs/v2/parity.md`. Commit: `test(browser): delete run tests that another contains (UI-20)`, with each break.

### Task 9: The other repeated tests (UI-25, UI-27 to UI-31, Also fix)

**Files:**
- Modify: `tests/browser/test_subject_page.py`, `test_jobs_panel.py`, `test_sidebar.py`, `test_activity.py`, `test_status_group.py`, `test_course_tabs.py`
- Break only: `apps/ui/src`

- [ ] **Step 1: Merge.**
  - `test_jobs_panel.py::test_the_panel_follows_an_index_job_without_polling` (UI-27): wait for `listeners(site.app, 1)` before it starts to record reads. After the start, the row of `demo` shows within 3,000 ms, before the wait for `succeeded`.
  - `test_activity.py::test_a_tree_and_the_calls_fit_a_phone` (UI-29): before the row is opened, `rows(page)` contains the 64-character course, `agents(page)` the 64-character agent, and nothing scrolls sideways.
  - `test_sidebar.py` (UI-28): `test_opening_a_course_clears_its_failure_for_good` and `test_opening_a_course_clears_its_new_questions_for_good` become `test_opening_a_course_clears_its_news_for_good`, with the ids `failure` and `questions`. Each case keeps its job, its line, and its start: `questions` seeds `groundly:seen:demo` with `PAST` and reloads. Both check `aria-current`, that the line is gone on the open page, that the kept time changed from what the case started with, and the line "No topic map yet" after Settings and after a reload. `leave_for_settings` already does the way to Settings.
  - `test_sidebar.py::test_a_cancelled_import_leaves_no_row` (UI-31): one more job, `import_job(7, "succeeded", "gone")`, and `gone` first in the list of names without a row, so that the break below reaches it. `test_an_imported_course_that_was_removed_has_no_row` goes with it.
  - `test_course_tabs.py`: `test_a_tab_marks_a_run_that_stored_nothing` and `test_a_tab_marks_an_interrupted_run` become `test_a_tab_marks_a_run_that_ended_badly`, parametrized over `succeeded` (id `stored nothing`) and `interrupted`, with the body of `marked_on_map_alone`.

  **Break** for UI-31: `newImports` in `lib/courses/line.ts` keeps succeeded imports; the merged test must fail on `gone`. Run the four files and `uv run --locked pytest tests/architecture/test_parity_matrix.py -q`. Commit: `test(browser): merge repeated cases (UI-27, UI-28, UI-29, UI-31)`.
- [ ] **Step 2: Break and delete.**

  | Delete | Break in the page | Must fail |
  | --- | --- | --- |
  | `test_subject_page.py::test_a_stopped_core_leaves_one_alert` (UI-25) | first, `said` in `lib/status/queries.ts` gives the message also while Core is gone; then, another command in `NotRunning.svelte` | `test_one_alert.py::test_an_open_page_shows_one_alert[map]` and `[material]`; then `test_status_group.py::test_a_stopped_core_shows_the_alert_with_the_command` |
  | `test_jobs_panel.py::test_a_job_started_from_the_cli_appears` (UI-27) | `onJob` in `events/stream.ts` doesn't read the job list | `test_jobs_panel.py::test_the_panel_follows_an_index_job_without_polling` |
  | `test_jobs_panel.py::test_a_failed_import_job_offers_retry` (UI-27) | `RETRYABLE` in `JobsPanel.svelte` without `failed` | `test_settings.py::test_a_failed_import_can_be_retried_from_activity[failed]` |
  | `test_activity.py::test_long_names_wrap_on_a_phone` (UI-29) | the calls and the agents in `AgentCalls.svelte` don't wrap, one after the other | `test_activity.py::test_a_tree_and_the_calls_fit_a_phone`, both times |
  | cases `row` and `material` of `test_status_group.py::test_a_failed_stop_of_a_reading_is_forgotten_once_it_finished` (UI-30) | first, `refusedOf` in `Sidebar.svelte` ignores that a job finished; then, a refused stop in `MaterialTab.svelte` stays | `test_sidebar.py::test_a_refused_stop_shows_its_cause`; then `test_course_tabs.py::test_a_refused_read_again_says_why_and_a_refused_stop_goes` |

  The remaining case `activity` of UI-30 has no parameter and no branches. Remove helpers and imports that only the deleted tests used. Run the changed files, `test_one_alert.py`, `test_settings.py`, `tests/architecture/test_parity_matrix.py` and the Python checks. `git diff` shows nothing in `apps/`. Commit: `test(browser): delete tests that another contains (UI-25, UI-27, UI-29, UI-30)`, with each break.
- [ ] **Step 3: Also fix.** In `test_sidebar.py::test_folding_during_a_check_loses_nothing` the expression `^(Correct|Not correct)` becomes `^(Right|Wrong)\.`, the words of `lib/practice/Question.svelte`. **Break:** the page writes "Done." in place of both; the test must fail, although "Correct answer" still shows. Run it. Commit: `test(browser): look for the words the page says`.

### Task 10: All three browsers, and check it for real

Items 24 and 26. **Surfaces:** browser

**Files:** none. A fault found here gets a failing test and a fix in the files of the task it belongs to, as a commit of its own.

- [ ] **Step 1: The build is the source's.** In `apps/ui`, `pnpm run gen:api`, then the page checks and the build. `git status --short` is empty.
- [ ] **Step 2: Chromium, everything, once.** `uv run --locked pytest tests/browser -q -n 4 --dist worksteal`. All pass.
- [ ] **Step 3: Firefox and WebKit.** If one is missing, `uv run --locked playwright install firefox webkit`; a skipped test is not a passed one. With `GROUNDLY_TEST_BROWSER=firefox` and then `webkit` in front of each command, run `uv run --locked pytest tests/browser -q -m critical`, and these focus tests:
  ```sh
  uv run --locked pytest -q \
    tests/browser/test_runs.py::test_stop_and_remove_work_by_keyboard \
    tests/browser/test_runs.py::test_the_strip_keeps_the_focus_in_a_phone_sheet \
    tests/browser/test_runs.py::test_a_strip_above_the_topics_keeps_the_focus \
    tests/browser/test_sidebar.py::test_stop_on_a_row_stops_its_run \
    tests/browser/test_sidebar.py::test_the_focus_stays_on_the_page_when_stopping_takes_the_button \
    tests/browser/test_sharing.py::test_share_works_by_keyboard_on_a_phone
  ```
  CI doesn't run these six there today. If one fails, run it in that browser on the merge base too. If it fails there as well, report it with both results: it is not this card's. WebKit may not stop at links or buttons with Tab.
- [ ] **Step 4: Start a Groundly of its own.** In a folder from `mktemp -d` outside the repository, write a throwaway script that puts the repository root on `sys.path` and uses `Core` from `tooling/real_run.py`. `Core(Path(<folder>))` chooses a home in that folder and a free port, and its `groundly(verb)` passes both on every command, with the stub extractor and the hash embedder, so nothing is downloaded.
  - Run the script as `PATH=<repository>/.venv/bin:/usr/bin:/bin <full path of uv> run --locked python <script>`, so that the page finds no agent. Press no button that starts one.
  - `start`, then `status` must show that port. If it doesn't, run no further `groundly` command and ask.
  - `prepare("grade")` makes `real-grade`, a course with a map, a question and a submitted test. `prepare("map")` makes `real-map`, a course without a map.
  - For a reading to stop, add a file named `hang-1.md` to the folder of `real-map` and index it again: the stub waits 60 s at it.
- [ ] **Step 5: Look at it in Chromium,** at 1280 px and 375 px, in light and in dark. Take the same pictures of the merge base, from a worktree outside this one on a home of its own, and compare:
  - sidebar with its marks; Map, Practice and Material of both courses; a topic's panel with its passages; the test page; the result; Settings with Activity; both dialogs. *Look for:* nothing differs except "Add a course", whose Close stands about 2 px higher.
  - By keyboard only, stop the reading of `real-map` from its row in the sidebar: the focus goes to the row's link. Start it again, and stop it on Material and then in Activity.
  - Open and close both dialogs by keyboard: Escape closes, and the focus returns to the button that opened them.
  - Open Material of the first course, press the second in the sidebar, open Share on its Map, and press the browser's Back: the first course shows with no dialog. Press Forward: the second shows with no dialog. Share's overlay covers the sidebar, so don't try to change course there while it is open.
  - Search on Material of the second course, press the first in the sidebar and open its Material: no search or refusal of the second is left.
  - In the accessibility tree of both versions, the roles and names of `status` and `alert` are the same.
- [ ] **Step 6: Clean up.** `status` must show your port again, then `stop`, for both servers. Delete the folder and the worktree. `git status --short` is empty.
- [ ] **Step 7: What didn't change (item B).** `git diff --stat "$(git merge-base HEAD origin/main)" -- apps/ui/openapi.json apps/ui/src/lib/api/schema.d.ts apps/ui/package.json apps/ui/pnpm-lock.yaml uv.lock apps/cli apps/mcp packages services docs/superpowers/specs docs/v2 AGENTS.md CLAUDE.md .claude .github .servo` is empty. Under `apps/server` only `static/` changed.
- [ ] **Step 8: Write down for the PR:** the table under "Findings checked again" with what really happened; each deleted test with the test that failed on its break, and what was broken (item A); the five planted imports (item 25); the runs of Steps 2 and 3 with their counts; and that no test which `docs/v2/parity.md` names went (item C).
