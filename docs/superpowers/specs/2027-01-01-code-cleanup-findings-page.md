# Findings for `cleanup-page`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/255)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


"Searched" below means a whole-word search of `apps/ui/src`, and for files and routes the whole repository except `docs/`. Paths are short: `lib/` is `apps/ui/src/lib/`, `tests/` is the repository's.

`[#130]` marks what the card material-reader will use or rewrite. Its branch holds only a spec.

## Code

Searched in the open branches too: none uses a name that UI-1, UI-8 or UI-11 deletes, except a comment in `RunButton` that names `openCourse`.

**UI-1 delete — parts of the shadcn button and input that nothing uses.** `lib/components/ui/input/input.svelte:5-10, 16, 23-38`: the `type="file"` branch, `files` and `data-slot`. `button/button.svelte:15, 17, 22, 25`: variants `secondary` and `link`, sizes `lg` and `icon-lg`; and the three disabled-link attributes (`href`, `aria-disabled`, `role`/`tabindex`). `button/index.ts` and `input/index.ts`: every export but `Button` and `Input`. `app.css:32, 53, 72, 83, 84, 86`: tokens `secondary`, `secondary-foreground`, `sidebar-foreground`, `card-foreground`. Replacement: none. Net −60 lines. Risk: low, because adding a component again with the shadcn tool brings its own copy back. Evidence: every `variant=` and `size=` in `src` is `outline`, `ghost`, `destructive`, `sm`, `icon` or `icon-sm`; no `type="file"`; no link button gets `disabled`; the tokens have no user outside the button, and `test_appearance` does not name them.

**UI-2 merge — stopping or retrying a job, and the words of a refusal, are written five times.** `lib/courses/Sidebar.svelte:140-154`, `lib/runs/RunStrip.svelte:44-58`, `lib/jobs/JobsPanel.svelte:50-60`, `lib/course/ImportState.svelte:42-56`, `lib/course/MaterialTab.svelte:150-189`. Replacement: `act` (`MaterialTab.svelte:150-163`) already is the helper. Move it to `lib/jobs/queries.ts`, with a `stopJob`/`retryJob` on top; each place keeps only where it stores the text. Net −30 lines. Risk: low. Sidebar and ImportState reread the job list with `exact: true` and the others don't, so one choice means a few more or fewer reads of open job details; and "could not cancel" becomes "could not stop" when Core gives no cause. Evidence: read all five. Covered by `test_sidebar::test_a_refused_stop_shows_its_cause`, `test_jobs_panel::test_a_refusal_stays_at_its_job`, `test_course_tabs::test_a_refused_read_again_says_why_and_a_refused_stop_goes`, `test_status_group` (refusals forgotten).

**UI-3 merge — every read unpacks Core's answer by hand.** `if (error) throw new Error(message(error, …)); return data;` stands 18 times: `lib/subjects/queries.ts` ×5, `lib/practice/queries.ts` ×4, `lib/activity/queries.ts` ×3, `lib/jobs/queries.ts` ×2, `lib/courses/ImportCourse.svelte:73, 136`, `lib/courses/standings.ts:12`, `lib/runs/queries.ts:15`. Replacement: one `unwrap(answer, fallback)` in `lib/api/errors.ts`. The two practice reads that turn a 404 into `notFound` keep that line. Net −25 lines. Risk: low. `[recheck #117]` for `runs/queries.ts` only. Evidence: grep for `throw new Error(message`.

**UI-4 delete — state kept per course, though the page is rebuilt for each course.** `routes/s/[subject]/+layout.svelte:8` wraps the page in `{#key params.subject}`, so these never see a second course: `MaterialTab.svelte:73-79` (a `SvelteSet` of courses and an effect that resets) and the `subject === target` comparisons at 136 and 141; `s/[subject]/+page.svelte:43, 59-66` (`knownIndex.subject`), 90-97 (`name`, `shown`), the `{#key}` at 235 and 252; the `{#key}` in `attempts/[id]/+page.svelte:90`. Replacement: a plain boolean and a plain string. Two things must stay: `const target = subject` in `choose`, because after the wait the student may be on another course and the reread of the indexes must go to the first; and `opened` must be read once when the page is built, not again when only the query string changes. Net −18 lines. Risk: low. Evidence: read the layout and each use. Covered by `test_index_choice::test_navigating_between_material_tabs_clears_switch_refusal`, `test_sharing::test_closing_share_while_it_prepares_downloads_nothing[course]`.

**UI-5 merge — "the focus stays when its button goes" is written four times.** `ImportState.svelte:32-40`, `CourseRow.svelte:44-52`, `RunButton.svelte:110-118`, `RunStrip.svelte:60-69`. Replacement: one helper taking what to watch, where to look and what to focus. The behavior stays: it is an accessibility basic. Net −10 lines. Risk: medium, because two copies react to any focus inside and two only to the button's. `[recheck #117]` (RunButton) `[recheck #122]` (CourseRow). Covered by `test_runs::test_stop_and_remove_work_by_keyboard` and `test_the_strip_keeps_the_focus_in_a_phone_sheet`.

**UI-6 merge — "1 file / 2 files" is written eight times.** `ShareDialog.svelte:35` and `ImportCourse.svelte:168` (the same line), `lib/activity/words.ts:5`, `lib/jobs/queries.ts:51`, `lib/courses/line.ts:107`, `lib/course/waiting.ts`, `routes/s/[subject]/+page.svelte:186-189`, and the whole of `lib/map/questions.ts`. Replacement: one `counted(n, one, many = one + "s")` in `lib/utils.ts`; `questions.ts` goes. `waiting.ts` keeps its sentence. Net −10 lines. Risk: none. Evidence: read each.

**UI-7 merge — the same dialog frame twice.** `Sidebar.svelte:268-283` and `ShareDialog.svelte:85-95`: overlay, box with an identical class string, title, Close. Replacement: one component in `lib/components`. Net −8 lines. Risk: low. `[#130]` needs a dialog in this style, so that card can use it; do this first or inside it.

**UI-11 yagni — fields and a function that say what another already says.** `lib/courses/line.ts:77` `Facts.name` is never read; `:80` `brokenCourse` is always `!course` (`Sidebar.svelte:104-106`); `lib/courses/seen.svelte.ts:24-27` `openCourse` is `seenAt`, and its one caller already wraps it in `untrack`. Net −8 lines. Risk: none. Evidence: searched `facts.name`, `openCourse`, `Facts`.

**UI-8 delete — `remove` in `lib/storage.ts:23-29`.** No caller. Net −7 lines. Risk: none. Evidence: searched. The `"session"` area also has no caller today, but `[#130]` keeps its passage in session storage: leave it.

**UI-9 merge — `when` and the name of a test's scope.** `attempts/[id]/+page.svelte:38-43` repeats `lib/practice/PastTests.svelte:6-13`. Replacement: import them. Net −6 lines. Risk: none (`null` and a missing value are handled alike once the data is there).

**UI-10 merge — "a failure stays while it is read again".** `lib/activity/AgentCalls.svelte:24-30` and `TimeTree.svelte:27-33` are the same effect. Replacement: one function in `lib/activity/`. Net −5 lines. Risk: low.

Under 5 lines, one line per file:
- `routes/s/[subject]/test/+page.svelte`: `heading` (342) has two empty branches, so it is `scopeTitle`; `blank(id)` (192) ignores its parameter.
- `routes/s/[subject]/+page.svelte:285`: the `{#if}` around an `{#each}` of the same list.
- `lib/practice/PastTests.svelte:20`: `PracticeTab.svelte` already decides this.
- `components.json`: the alias `hooks` names a folder that doesn't exist.
- No lines, but 65 KB twice (source and committed build): `static/icon-192.png`, `icon-512.png`, `icon-maskable-512.png`. They were for a v1 web manifest that is gone. Nothing outside `docs/` names them. Keep `favicon.ico` and `apple-touch-icon.png`: browsers ask for those by name.

Every npm dependency has a user.

## Tests

**UI-20 delete — seven tests of `tests/browser/test_runs.py` that another test contains.** Net −79 lines. Risk: low. `[recheck #117]` for the second: that branch adds to the picker.

| Cut | Lines | Still covered by |
| --- | --- | --- |
| `test_a_run_that_stored_nothing_says_so` | 799-807 | `test_every_chore_that_stored_nothing_says_so[write]`, same steps and words |
| `test_the_button_fits_a_phone` | 680-687 | `test_agent_picker::test_the_picker_fits_a_small_phone`, all of the run place at 320 px |
| `test_create_topic_map_runs_and_the_map_appears_without_a_reload` | 573-582 | `test_the_end_of_a_map_run_stays_beside_the_new_map`; move the `window.loaded` check there |
| `test_the_result_page_says_why_a_grade_run_cant_start` | 942-951 | `test_agent_picker::test_every_place_says_why_no_run_can_start` and `test_result_page::test_a_provisional_score_says_what_to_tell_the_agent`; move "no Grade now button" there |
| `test_a_subject_with_nothing_indexed_keeps_its_no_map_box` | 954-964 | `test_course_tabs::test_a_course_without_files_says_what_comes_first`; move the 1.5 s wait there |
| `test_a_refused_stop_shows_on_a_strip_above_the_map` | 276-286 | `test_status_group::test_a_failed_stop_on_a_strip_is_forgotten_once_the_run_finished[above the topics]`; move the `alert` role there |
| `test_a_change_of_query_string_keeps_an_ended_strip` | 316-329 | merge into `test_a_stopped_run_keeps_its_strip_on_this_visit` (466): the same start and stop, then both the focus and the query string |

**UI-22 merge — "hold this request until I say" is written again in each test.** Nine pure copies: `test_agent_picker.py:252, 324, 355, 388`, `test_runs.py:837`, `test_sharing.py:771`, `test_sidebar.py:958`, `test_map_practice.py:81`, `test_taking_a_test.py:628`. Replacement: `held_prepare` (`test_sharing.py:80-89`) with the address as a parameter, in `course.py`. Net −40 lines. Risk: none. `[recheck #117]`: it edits the agent picker's tests, and its new `test_agent_limit.py` has about five more copies. Holds that also change the answer or count calls stay.

**UI-23 merge — small helpers written again per file, or imported from another test file.** `focus` three times (`test_status_group:79`, `test_course_tabs:102`, `test_sidebar:143`). The request recorder three times (`test_status_group:83` `reads`, `test_course_tabs:87` `searches`, `test_runs:62` `asked`). "No sideways scrolling" as `test_activity:94`, `test_sharing:92` and inline in `test_course_tabs:218, 267`, `test_index_choice:284`, `test_subject_page:185`, `test_result_page:227`, `test_map_practice:296`. Replacement: one of each in `course.py`, and the fixture `gate` in `conftest.py`, which ends `__all__ = ["gate"]` in six files. Net −36 lines. Risk: none.

**UI-24 merge — the payload of an attempt and the way to Submit.** `test_result_page.py:98-108, 199-209` repeat `_submit_drawn` (140-150). `test_taking_a_test.py:178-182, 216-222, 243-245` repeat `_to_submit` (251-257). Replacement: one function that sends the answers it is given, and one that goes to the last question. The first and second copies in `test_taking_a_test` share only that second step, since they look at the dialog before they confirm. Net −22 lines. Risk: none, no case goes.

**UI-25 delete — `test_subject_page.py:139-158` `test_a_stopped_core_leaves_one_alert` (Map, Material).** Net −21 lines. Risk: none. Covered by `test_one_alert::test_an_open_page_shows_one_alert[map]` and `[material]`, and the command by `test_status_group::test_a_stopped_core_shows_the_alert_with_the_command`.

**UI-26 merge — two factories for a job of the list.** `test_jobs_panel.py:360-380` (`moment`, `listed_job`) and `test_course_tabs.py:111-127` (`index_job`, with `now` from `test_runs`). Replacement: one in `course.py`. Net −20 lines. Risk: none.

**UI-27 delete — two tests of `test_jobs_panel.py`.** `test_a_job_started_from_the_cli_appears` (140-147): `test_the_panel_follows_an_index_job_without_polling` (118) starts a job the same way. It waits only for the end, so move the check that the row shows within 3 s there. `test_a_failed_import_job_offers_retry` (207-212): `test_settings::test_a_failed_import_can_be_retried_from_activity[failed]` presses that button. Net −17 lines. Risk: low.

**UI-28 merge — `test_sidebar.py:434-473`, a failure and new questions cleared "for good".** One parametrized test. Net −15 lines. Risk: none, both cases stay.

**UI-29 delete — `test_activity.py:310-321` `test_long_names_wrap_on_a_phone`.** Net −13 lines. Risk: none. `test_a_tree_and_the_calls_fit_a_phone` (491) has the same two names at the same width.

**UI-30 delete — cases `row` and `material` of `test_status_group.py:574-601`.** Keep `activity`, without the branches. Net −11 lines. Risk: low. Covered by `test_sidebar::test_a_refused_stop_shows_its_cause` and `test_course_tabs::test_a_refused_read_again_says_why_and_a_refused_stop_goes`, which answer the job list themselves where this one ends a real job.

**UI-31 merge — `test_sidebar.py:850-855` `test_an_imported_course_that_was_removed_has_no_row`.** One more job and name in `test_a_cancelled_import_leaves_no_row` (685). Net −6 lines. Risk: none.

Under 5 lines: `test_course_tabs.py:578-583`, two wrappers of one helper, one parametrized test. `test_runs.py:976`, the third case repeats `test_a_missing_adapter_is_named_with_its_install_command` (1015).

## Broken rules

**UI-40 rule — the page's features have no import boundaries.** `apps/ui/vite.config.ts` (`lint`). Rules: architecture spec line 164, "web lint import restrictions with cycle detection"; line 156, "organized by feature with enforced boundaries"; `.claude/rules/conventions.md`, "web import rules with cycle detection". Only `import/no-cycle` is set, which sees files and not folders. Three pairs of folders need each other:
- `courses` and `status`: `StatusGroup.svelte:6` takes `courses/Mark.svelte`.
- `map` and `practice`: two files of `practice` take `map/Passages.svelte`.
- `jobs` and `events`: `JobsPanel.svelte:8` takes `runWords` from `events/stream.ts`.

Replacement: move `Mark` to `lib/components` (its `tone` type, now in `courses/line.ts`, moves with it), `Passages` to `lib/subjects` beside `material.ts` and `SourceTree`, and `runWords` to `lib/jobs`. By the table of imports no folder cycle is left. Then add import restrictions between the folders to the lint. First find out whether `vp lint` reads imports inside `.svelte` files; if it doesn't, a small test of the import table does it. Net 0 lines, a few more with the lint rule. Risk: low. `[#130]` rewrites `Passages`, and it lands after this card. CI runs `vp lint` (`ci.yml:174`).

**UI-41 rule — a comment tells history.** `tests/browser/test_jobs_panel.py:136`, "longer than the old idle poll". Rule: "Comments and docstrings state intent and invariants, never history." Say "long enough for a poll to show". Net 0. Risk: none.

## Looks redundant, keep

- `lib/practice/session.svelte.ts:47-198`, about 135 lines that check the stored test. Only this page writes it, so it looks like too much. But what it lets through is sent to `progress.db`, and twelve damaged cases pin it (`test_taking_a_test.py:505, 549`). Making it smaller is a decision about behavior, not a cleanup.
- The three window `onfocus` handlers. TanStack's focus manager could replace them, but would also reread the agents and job details, which can start services.
- `static/theme.js` beside `theme.svelte.ts`: it sets the theme before the first paint.
- `RunButton`'s `starting` beside `isPending`: it stops a double click. Tested.
- `clsx`, `tailwind-variants`, `bits-ui`: the shadcn foundation the spec chose.
- The three material links (`MaterialTab:230`, `Passages:18`, `SourceTree:53`): `[#130]` rewrites them.
- `test_the_page_never_says_stale`: acceptance item 10 of the 5b1 spec, and the only check of the page's text.
- `test_material_is_read_again_when_the_stream_returns` beside `test_jobs_panel:215`: different reads.
- `test_the_chosen_browser_runs_the_page`: shows that CI's browser choice works.
- The three "Refresh" tests of the agent picker: each starts from another state.
- Every test that shows markup as text.
- The Impeccable block in `apps/ui/.gitignore`: a tool writes it.

## Also fix

- `test_sidebar.py:972` looks for "Correct" or "Not correct", while the page says "Right" or "Wrong". It passes only through "Correct answer".
