# Groundly v2 Phase 8d — The new page

**Approved · 24 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 7](2026-12-18-v2-phase-7-tests-and-mastery-design.md) · [Phase 8a](2026-12-21-v2-phase-8a-agent-runs-design.md) · [Phase 9a](2026-12-21-v2-phase-9a-bundles-design.md) · [Approved draft](https://claude.ai/artifact/1stksosfTsrQZoBqPzfSJJ) · [Sketches](https://claude.ai/artifact/KQzZuXfRx4LaeKhPFX5jCU) · [Parity matrix](../../v2/parity.md)

Paul approved the design in the draft on 22 December, and on 24 December the details listed under [Filled in while writing this spec](#filled-in-while-writing-this-spec). They approved what was [added or postponed on 24 December](#added-or-postponed-on-24-december) the same day.

8a and 9a are both on `main`, and this phase builds on them. It changes no database.

## Intent and scope

A student opens Groundly and sees every course with what is happening in it, without leaving the course they study. The home page goes away. Courses move into a sidebar with one live line each, a course gets three tabs, and Groundly's own state gets a group of its own.

| In Phase 8d | Not in Phase 8d |
| --- | --- |
| The sidebar, its strip and the phone's course list | The agent, its model and its usage limit: 8b |
| Groundly's status in the sidebar | Which agents are connected, the activity log, traces: 9d |
| The tabs Map, Practice and Material | Share, import and backup controls: 9b |
| Study next, on the page and in the `progress` tool | A phone reaching the page, and its Settings row: 9c |
| Settings: connect your agent, appearance, activity | The research lab: 5f |
| Dark, light and the computer's setting | Files kept out of a course: 5b1. Which index answers searches: 5b2 |
| The draft's five additions to Core, and three more listed under [Filled in](#filled-in-while-writing-this-spec) | Code in a test question: after the thesis |

## What was checked first

Read from the code of 8a and 9a. The cost of mastery was measured on Linux, 4 cores, with ten synthetic courses of 150 topics, 750 passages, 800 questions and 2,000 answers each. The cost of the course list was measured on Paul's Mac with one such course.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Can file counts be read without a new column? | Yes. `job_items` holds one row per file, keyed by job. | One grouped query, no schema change. |
| Can a working run's counts be read? | Yes, from memory. `JobRunner` already works them out for a shutdown. | They are read when the list is asked for. No event carries counts. |
| What does a read of every course's mastery cost? | About 37 ms a course. | It is its own request, and the lighter history read from the Phase 7 retrospective waits until someone notices the cost. |
| Can the page tell sleep from a crash? | Only from the wording of the cause. | Core states it in a field. |
| What does the course list cost, now that focus reads it again? | About 10 ms a course, because it reads the whole map to say whether there is one. | Left as it is. |
| Does one damaged course hide the others today? | Yes. A damaged `subject.db`, a course removed during the read and an unreadable `sources.toml` each break the whole list. | The list isolates each course. |
| Does reading `GET /api/models` start the search service? | Yes. | The page never reads it, so a model download shows no percentage. |
| Does a change of tab count as leaving the page? | Yes, in SvelteKit 3.5.2 a change of the query string fires `beforeNavigate`. | The root layout compares paths before it forgets an ended run. |
| What does an agent get in a run? | Course text in every run. A write run can also read the student's progress, and a grading run reads their answers. | The sentence beside each run button says so. |
| Do `dark:` classes follow a choice on the page? | No. Today they follow the operating system. | The variant is bound to a class. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Where the courses are listed | A sidebar that stays while the student moves between courses. Live work in another course stays in view. | A home page: every look at another course leaves the current one. |
| Live activity | One line under each course. Each course runs one job at a time, so one line can say it. | A block of its own: a working course appears twice. |
| Where Groundly's state is shown | A folded group in the sidebar that reads what `groundly status` reads. | v1's status pill in a header: it mixed runs, queue, hosts and history. |
| Course page | Three tabs. | One page: the map, files, past tests and buttons compete, and a failure in one part appears beside another. |
| Mastery of every course | Its own read in `practice`. | A field in `GET /api/subjects`: private study data in the course list and in the agents' `list_subjects`, and a broken `progress.db` would hide courses. |
| The next topic | Core names it, for the page and the `progress` tool. | The page works it out: the agent and the page can disagree. |
| How counts reach the page | In the job list, read again when an event says something changed. | Counts in the events: two sources of the same number, and none after a reconnect. |

## Structure

No module is added. Each addition stays where its data is owned.

| Addition | Module | How |
| --- | --- | --- |
| File counts, live run counts, the wider job list | `jobs` | A count query and a last-jobs query on its own store; live counts from its runner |
| Failure causes in a course's files, `mode` of a source, isolation of broken courses | `subjects` | From the `materials` rows it already reads |
| Study next, standings of every course | `practice` | Its rules in `domain`, its bank and attempts ports; `names()` joins its Subjects port |
| `ended` for each service | `system`, `infra/supervisor.py` | Recorded where the cause is recorded |

- `practice` stays the only user of `progress.db`.
- The all-courses reads take no admission. An export can hold one for many seconds, and one busy course must not freeze every line. A course replaced during the read can give mixed counts once. The next read corrects them.
- Nothing this phase adds starts a service. As today, a place that offers a run asks for the agents, which starts the bridge and the sandbox.

## What Core adds

### Jobs

- `JobInfo` gains `files: {read, failed} | null`, set for index jobs in `GET /api/jobs` and `GET /api/jobs/{id}`, and null in every other reply. `read` counts items with status `indexed`. `failed` counts items with status `failed`, which includes a folder that couldn't be listed.
- While a run works, `run.gate_writes` holds its counts so far. The handler takes the live counts before it reads the store and uses them only for rows still `running` or `cancelling`, so a run that ends in between shows its stored counts. A run left by a crashed Core keeps null, which means unknown.
- `run.isolation` stays null until the run ends.
- `GET /api/jobs` returns, newest first and each job once: the 50 newest jobs, every unfinished job, and each subject's newest ended import job, run of each chore, and index job of each set of sources. A job has *ended* when it finished in any way but cancelled, so a job the student stopped never hides an earlier failure. *Newest ended* means the latest `finished_at`, then the higher id, here and on the page: a run that waited can end after a job asked for later. The list itself stays in id order.
- A failed write to `jobs.db` leaves no file or folder name in a log. The database's errors carry no values, as those of `progress.db` already do.
- An index job's unexpected error is stored and logged by its kind only, as an import's already is, because Material shows the cause. Named causes keep their text.

### Subjects

- `SubjectOutline` gains `failed: [{source, path, error}]`, one entry for each material of a listed source with status `failed` that its source's last scan still found. A file deleted since leaves the list at the next reading, and a file on an unplugged source stays. The tree's nodes don't change, and the MCP tool `outline` doesn't return the list.
- `SourceInfo` gains `mode: linked | copied`.
- `SubjectInfo` gains `created_at`, from the course's manifest. The page needs it to tell a course from an earlier one of the same name. The tool `list_subjects` returns the same reply, so it gains both fields.
- `GET /api/subjects` puts a course it can't read under `broken` and returns the rest. Named causes keep their text. Any other error is logged by its type and reported as "This course's data can't be read". The reply never holds the text of an unexpected error, because a database error quotes SQL. A `manifest.json` that names another course is a fault of its own. A course removed during the read is left out.

### Practice

- **Study next.** `SubjectProgress` gains `study_next: {id, title, last_practised_at} | null`. It is the first topic without subtopics, in the order a whole-course test draws from, that has a usable question and isn't mastered: never practised first, in map order, then practised longest ago. The test draw and Study next share one function for the order.
- `last_practised_at` is when the last attempt holding an answer on that topic was submitted, chosen by attempt id, never by the clock. It is null for a topic never practised.
- The `progress` tool returns the same reply, and its description says so in one sentence.
- **Standings.** `GET /api/progress` returns `{subjects: [{subject, topics, mastered, awaiting_review, bank}], broken: [{name, error}]}`. `topics` counts topics without subtopics. `bank` is the marker that Core already gives with a drawn test and compares when it is answered. The page needs it to tell a test of an earlier course from one of this course. The reply isolates each course as the course list does. No MCP tool offers it.

### Status

- `RagStatus` and `ServiceStatus` gain `ended: asleep | failed | null`. `asleep`: stopped when idle, or unloaded by the student. `failed`: it exited on its own or couldn't start. Null: never started, starting, running, or no sandbox exists on this computer, also when that service itself stopped.
- `GET /api/status` asks the three services at the same time, so three silent ones can't push the reply past the two seconds the CLI allows.
- The reply stays under 4,096 bytes in its worst case.

## The page

### Addresses

| Address | Shows |
| --- | --- |
| `/` | From 768 px: goes to the course opened last if it can be opened, or else to the first one that can, and replaces the history entry. If none can, it lists each with its cause. Below 768 px: the list of courses. With no course: how to add one. While the course list was never read because its read fails: that error with Try again, and never how to add a course. |
| `/s/<subject>` | The course on Map. `?tab=practice` and `?tab=material` open the others. |
| `/s/<subject>/test`, `/s/<subject>/attempts/<id>` | As in Phase 7, except that the test page never opens a stored test of an earlier course with the same name. It draws a new one. If the standings can't be read or don't hold the course, nobody can tell, and a stored test counts as this course's, so no answers are lost. |
| `/settings` | Settings. |

The selected topic, the filter and the test length stay out of the address, as today. The selected topic survives a change of tab. Only the open tab is mounted, because a hidden run button would start the bridge and the sandbox by asking for agents.

### The sidebar

It is a `<nav>` named "Courses". From top to bottom: Groundly's mark and name with a button to fold it, the heading Courses with a plus, one row for each course, the Groundly group, and Settings.

- **A row** holds a mark, the course's title and its line. The link's name is the title alone, and the line describes it.
- **The mark** is a ring that fills with mastery. Working, waiting and trouble each have their own shape.
- **The open course** has `aria-current="page"`, a fill and a bar on its left edge.
- **Stop or Cancel** for the job the line names appears when the row is pointed at or holds keyboard focus, and always on a touch screen. The names say what stops: "Stop reading files in Databases", "Stop your agent in Databases", "Cancel reading files in Databases".
- **Folded**, it is a 72 px strip of marks with initials. Each mark's name is the title and the line. It has no room for Stop or Cancel, so those need the open sidebar. Every line that names a failure, a run that stored nothing, or something that can't be opened or read shows the trouble mark. Answers to grade and new questions add a badge. The other lines that aren't working or waiting show the plain ring. Groundly and Settings stay as icons. Groundly's icon is named with its state, shows trouble when there is a problem, and opens the sidebar over the page with the group open. Below 1100 px and during a test it always starts folded. The student can open it there for the moment, over the page, and that isn't kept. From 1100 px and outside a test it follows the student's last choice, open at first. Folding never remounts the page, because a test keeps a check in progress in memory.
- **During a test** the marks don't move and carry no badge.
- **Below 768 px** there is no strip. `/` lists the courses with the Groundly group and Settings under them, and a course and Settings have a Courses link at the top. A test and a result keep their link back to the course.
- **The plus** opens "Add a course": the command `groundly index <name> <folder>` to copy, and one line on what it does.

No part of the sidebar has the role `status` or `alert`. A line that changes on its own isn't announced. When Stop or Cancel on a row is refused, Core's cause stands under that row until the job list is read again.

### The line under a course

The first match wins. A job belongs to the course with exactly its name, or else to the one that differs only in case. A job that finished before the course was created belongs to an earlier course of that name. It counts nowhere on this one: not for its line, its strips, its tab marks, new questions or Material. Activity still lists it.

| Line | Condition |
| --- | --- |
| Can't be opened | The course is under `broken` in the course list. |
| Reading files, 41 read | Its index job is running. Without a number until the first file is read, also while models download. |
| Making the map / Writing questions, 8 stored / Grading answers, 2 graded | Its run is running. Without a number until the first is stored. |
| Importing | Its import is running. |
| Stopping | Its job is cancelling. |
| Waiting to read files / to make the map / to write questions / to grade answers / to import | Its jobs are queued and none is working. With several, the one that starts first: the reading or import, or else the oldest run. |
| 2 files couldn't be read | Its newest ended index or import job is an index job that succeeded, with failed files. |
| Reading stopped early / Import failed / Import stopped early | Its newest ended index or import job is a reading that failed or was interrupted, an import that failed, or an import that was interrupted before it changed anything. The last is one asked for after the course was created. An interrupted import that 9a finished placing made the course anew, so it was asked for before that and shows no line. |
| Making the map failed / Writing questions failed / Grading answers failed; or Made no map / Wrote no questions / Graded no answers | A run [ended badly](#runs), and no later run of the same chore and topic has ended. The second form is for one that stored nothing. With several, the one that ended last. |
| Unfinished test, 3 of 10 | This browser tab holds a test of the course with at least one answer: answered of asked. With several, the one saved last, which is also the one on Map. A test of an earlier course with the same name doesn't count, here or on Map, unless the standings can't tell. |
| 3 answers not graded yet | `awaiting_review` in its standing. |
| 8 new questions | Write runs that finished since the course was last opened stored this many. |
| Folder not connected | A linked source is unavailable. A copied source never causes this line. |
| No topic map yet | `mapped` is false in the course list. |
| Progress can't be read | The course is under `broken` in the standings only. |
| 7 of 16 mastered | None of the above, and the standings hold topics for it. |

- **Since last opened.** The browser keeps, for each course, the largest `finished_at` Core has reported for it while `/s/<subject>` was on screen, on any tab. Its test and result pages don't count, so a run that fails during a test still shows its line afterwards. The failure lines (files that couldn't be read, a reading or import that ended badly, and a run that ended badly) and "new questions" need a job that finished after that. Without a stored value the failure lines show and "new questions" doesn't. Core's times are compared only with each other.
- **Nothing read yet.** Until the job list and the standings have each been read once, a row without a match shows no line. After a failed read the last values stay. If the course list was never read, the sidebar shows the error with Try again in place of the rows.
- **An import into a course that doesn't exist yet** has no row until the course exists. The terminal that started it follows it, and Activity shows it, with its cause and Retry if it failed or was interrupted.
- **"New questions" is a hint.** Questions removed since aren't subtracted, and a run left by a crashed Core counts as nothing.

### When the sidebar reads again

- The course list and the standings: at load, when a job finishes, once for each unfinished index job whose course is in neither `subjects` nor `broken`, when a test is submitted, and when the window gets focus. Focus matters because nothing announces what an agent changes from its own chat, a removed course or a new title.
- The job list: on each `job` event and, new in this phase, on each `run` event, at most once a second. The sidebar never reads a job's details.
- The page keeps one event stream for each visible tab.

### Groundly's status

A button named Groundly between the courses and Settings opens the group in place.

| Row | Shows |
| --- | --- |
| Groundly | The version, and Running, the problem ("Agent bridge stopped", or "2 problems") or Not running |
| Core | Memory |
| Reading and search, Agent bridge, Agent sandbox | Memory with that of its children while it runs, Starting, Asleep, Stopped with the cause, or Not answering with what to do: run `groundly stop`, then `groundly start` |
| Jobs | "2 running, 1 waiting", or None |

- A service that never started also reads Asleep. While one is asleep, a line says "Asleep parts start when needed."
- Where no sandbox exists, its row says "None on this computer" and shows the cause. The page knows it by a cause with `ended` null.
- A problem is a service with `ended: failed` or one that isn't answering.
- The group reads `GET /api/status` at load, on window focus, when the event stream drops or returns, and every five seconds while it is open and the tab is visible. A folded group can miss a crash until one of these.
- Until the first status read is answered or fails, the group shows its name alone, without a state or a mark.
- While Groundly isn't running, the group shows only its own row: the last known version and Not running. If Groundly answers a status read with an error, the group shows that error in place of the rows. Folded it then reads "Groundly: Not running" or "Groundly: Status can't be read", each with the trouble mark.
- Loaded models stay in the terminal.

### When Groundly isn't running

- One alert at the top of the page: "Groundly isn't running. Start it in a terminal, and this page carries on by itself.", with `groundly start` to copy.
- It shows when a status read can't reach Core. A dropped event stream alone doesn't show it. Status is read on every error of the stream, also before it first opened, when it returns, and when any other request can't reach Core.
- A place whose own request failed keeps its message beside the alert. A read's message goes when it is read again, and an action's when the action is repeated or the job it was about finishes. On a sidebar row it goes when the job list is read again.
- What was read stays readable, and a student can keep typing in a test. The page is neither dimmed nor blocked.
- When Core returns, the stream reopens and everything is read again. The alert goes without a reload, and a test that couldn't be drawn is drawn again. That also holds after a restart so quick that the alert never showed.
- All of this also works without an internet connection. Groundly is on this computer, so no request waits for the browser to be online.

### Map

- **Study next** is a card above the topics: the topic, when it was last practised or how many questions wait, and Start a test, which draws from that topic with the usual length.
- **An unfinished test** with at least one answer takes its place: how many are answered, and Continue, which opens the stored test with its own length and topic.
- **With no topic to suggest** the card isn't shown.
- The topics, the filter, the mastery label, the question count, "source changed" and the topic panel stay as they are. So do the test length, the links to PDF pages and Write questions.
- The panel stands beside the map when the content, not the window, is at least 760 px wide. Otherwise it is a sheet from the bottom.
- **Create topic map** is on this tab only. With no file read yet and no topic, the tab says what comes first. When the course list can't be read, it shows that error and offers no run.
- **Strips.** Each chore and topic has at most one: its live run; or else its newest ended run, if that ended badly and may show; or else the run that finished last, a stopped one included, if it may show. A run *may show* if it finished after the time kept before this opening, or on this visit. With no time kept, a run that ended badly may show, and any other only if it finished on this visit. A change of tab keeps a strip.
- A run for a topic that isn't selected shows its strip above the topics, with the topic's name, or "Removed topic" if the map no longer has it. Until the map has been read, the strip has no title. So a failure named in the sidebar can always be found.

### Practice

- Written answers waiting for a grade: their number, the tests they belong to, and Grade now. Where no agent can start, the cause and "Tell your agent: grade my test" stand there, as on the result page.
- A grading run shows its strip here, by the same rule as on Map, also when no answer waits.
- Past tests, newest first, as today.
- Before the first test, one sentence on what will appear.

### Material

- **A reading that ended badly.** If the course's newest ended index or import job is one the sidebar calls "Reading stopped early", "Import failed" or "Import stopped early", its cause stands at the top as plain text. A reading has Retry beside it, which repeats that job as Activity does, because reading a copied source again reads only Groundly's copy. For an import that stopped early, the page says that the course is as it was before. The cause stays until a newer such job ends, also after the sidebar's line has gone.
- **Search in this course**: today's search with the course fixed. The query isn't kept. A search runs when the student asks for it, and again when a reading or import of that course finishes, a stopped one too. From `index-switch` it also runs again when the course's active index changes. If that happened while the tab was hidden or disconnected, it runs once on return. One that failed because Groundly wasn't running is asked again when Core returns. Nothing else repeats it, such as focus, a return to the tab or the end of a run, because a search starts a service.
- **Files that couldn't be read**, each with its cause as plain text, and "Read the folder again", which also tries them again. The list joins the outline's `failed` with failed items of its index jobs, once for each source and path. For each source the course still has, they come from the newest ended index job in the job list that covered it: one that recorded an item for it, or that was asked to read it, succeeded and could reach it. They hold what the outline can't: folders that couldn't be listed, files outside the folder, and files that couldn't be opened.
- **Files**: today's tree, always open, under a heading with the number of materials. The drawer and its remembered choice go. An unavailable copied source reads "Files not included".
- "Read the folder again" is the Re-index button from the home page, for the whole course. For a copied source it reads Groundly's copy, not the folder it came from. While an index job of the course waits, works or stops, its line, or that of the working one if another waits, from the table above stands beside the button, with Stop or Cancel. A refused request shows Core's cause there.

### Header and failures

- The header shows the course's title, its short name and Test the whole course.
- A failure stays on the tab it belongs to, with a way to try again. Practice shows the number of answers waiting, and Material the number of files that couldn't be read. Each tab carries a mark while it shows the strip of a run that ended badly, or the cause of a reading or import.
- If the course can't be opened, the page shows the cause from the course list in place of the tabs. A course the list doesn't hold shows "There is no course named <name>".

### Runs

- **Ended badly** means that a run failed, was interrupted, or succeeded and stored nothing for its chore: no map, no question or no review, whatever was rejected. A succeeded run without counts isn't one, because nobody knows. The sidebar's line, the strips and the marks on the tabs all use this one rule. A stopped run is never one.
- A run that succeeded and stored nothing says "Finished, but stored nothing" in its strip in place of "Done", with its counts, and never as a success.
- A run's summary stands under the words "Your agent wrote:", in its strip and in Activity.
- **Beside each button that starts a run** a sentence says what it uses and sends, with the agent's name from Core. It is shown with the button and read out with it.

| Button | Sentence |
| --- | --- |
| Create topic map | This uses your Claude account and sends course text to Claude. |
| Write questions | This uses your Claude account and sends course text and your progress to Claude. |
| Grade now | This uses your Claude account and sends course text and your answers to Claude. |

### Settings

| Row | Shows |
| --- | --- |
| Connect your agent | `groundly skill install` to copy: it adds Groundly's skills and prints how to connect Claude Code, Codex and Antigravity |
| Appearance | Computer's setting (the default), Dark or Light |
| Activity | The jobs panel from the home page, with its region still named Jobs |

Activity also offers Retry for a failed import, which Core already accepts, and shows Core's refusal when there is one. A working run that has stored nothing yet shows no counts.

### Appearance

- One set of tokens for dark and one for light, with the values below. The choice is a class on the root element. `color-scheme` follows it, and so do the `dark:` classes.
- The choice is kept in the browser under `groundly:theme` and applied before the first paint. A change of the computer's setting applies at once.
- Every text pair reaches WCAG AA. No state is shown by colour alone. Marks stand still when the computer asks for less motion.
- Error text stays red, always with words beside it.

| Token | Dark | Light | Used for |
| --- | --- | --- | --- |
| background | `#0b0d10` | `#f6f7f9` | Page |
| sidebar | `#0e1014` | `#eef0f3` | Sidebar and strip |
| card | `#12151a` | `#ffffff` | Cards, lists, inputs |
| muted, accent, secondary | `#1a1e25` | `#eef0f3` | Raised fills, hover |
| border | `#1f242c` | `#dfe3e9` | Dividers, card borders, the open course's fill |
| edge | `#343c48` | `#c3c9d3` | Borders of outline buttons |
| ring track | `#6b7482` | `#747d8b` | Empty part of a ring, hollow dots |
| input | `#5f6469` | `#7f8794` | Input borders |
| ring | `#8b93a1` | `#5a6270` | Focus and selection |
| muted-foreground | `#a6adba` | `#565e6b` | Secondary text |
| foreground, primary | `#e7eaee` | `#14171c` | Text, main buttons |
| primary-foreground | `#101318` | `#ffffff` | Text on main buttons |
| destructive | `#f5a88e` | `#b42318` | Error text |

### What the browser keeps

| Key | Where | Holds |
| --- | --- | --- |
| `groundly:last` | local | The course opened last |
| `groundly:seen:<subject>` | local | The largest finish time seen while it was open |
| `groundly:sidebar` | local | Folded or open, as chosen from 1100 px and outside a test |
| `groundly:theme` | local | Appearance |
| `groundly:test:<subject>:<topic or all>` | session | A started test, as in Phase 7, and when it was last saved |

The page works without any of them when the browser refuses storage.

## Acceptance: Must

**Core**

1. While an index job works, `GET /api/jobs` gives the files read and failed so far, and the same numbers after it ends.
2. While a run works, `GET /api/jobs` gives what it has stored and had rejected so far. A run that ends during the read never shows null.
3. With more than 50 newer jobs, `GET /api/jobs` still holds every unfinished job and each subject's newest ended import job, run of each chore, and index job of each set of sources, each once. A waiting run cancelled later doesn't replace one that failed.
4. The outline route names each failed file with its cause, and drops it once a scan no longer finds it. The MCP `outline` reply is unchanged.
5. A damaged `subject.db`, an unreadable `sources.toml`, a damaged `progress.db` and a course removed during the read each cost only their own course, in the course list and in the standings. No reply holds SQL or the text of an unexpected error. A named cause, such as the fault in `sources.toml`, keeps its text.
6. `study_next` is the topic of the first question a whole-course draw returns when no topic is mastered. It skips mastered topics and topics without a usable question, and is null when none is left.
7. `last_practised_at` follows the attempt's id when two attempts' clocks disagree.
8. The `progress` tool and the route give the same `study_next`.
9. The standings answer while another request holds a course's admission.
10. After an idle stop and after `groundly models unload`, `ended` is `asleep`. After a kill and after a failed start it is `failed`. Where no sandbox exists it is null.
11. The status reply stays under 4,096 bytes in its worst case and answers within two seconds with all three services frozen.

**Sidebar**

12. Each line of the table appears under its condition, and beats each lower line whose condition can hold at the same time. Tested in the browser with Core's replies stubbed.
13. A working run's count rises on its row without a reload. Stop on the row stops it.
14. A course made from the terminal gets its row while its first reading works. A first import shows in Activity, and its course gets a row when it exists.
15. A failure line and "new questions" go when the course is opened, and don't come back after a reload. A run that fails during a test of its course, or while another tab is open, can still be found on its tab.
16. The files named by "couldn't be read" are all listed in Material with a cause, also after another folder of the course was read. A reading job that failed as a whole shows its cause there, also after the course was opened.
17. Submitting a test updates the course's line at once.
18. The sidebar folds at 1099 px and during a test. Folding during a check loses nothing.
19. At 375 px, `/` lists the courses, a course leads back to it, and a whole test works without sideways scrolling.
20. While no run is offered, no page load, no focus and no open status group starts a service or resets its idle time, also while an index job runs and with search results on screen. From `index-switch`, a search on screen whose index was changed elsewhere is the exception.

21. From 768 px, `/` opens the course opened last, or the first that can be opened when that one is gone, broken or not remembered, and Back doesn't return to `/`. When none can be opened it lists each with its cause, and with no course it says how to add one. When the list can't be read it shows that error with Try again.
22. A course that was removed and made again, or replaced by an import, shows no failure, strip, failed file, unfinished test or "new questions" of the earlier one. An import that stopped before it changed anything says so in the line and on Material, and one that was placed doesn't.

**Status and recovery**

23. The group shows the states `GET /api/status` gives, for asleep, failed, not answering and no sandbox.
24. A folded group makes no repeated request.
25. Stopping Groundly shows one alert at the top of the page, with the command. Starting it again brings the page back without a reload: the alert and the messages of failed reads go, a test's answers are in place, and a test that couldn't be drawn is drawn, also after a restart too quick for the alert. A dropped event stream alone shows no alert, and all of it works with the browser offline.

**Course**

26. Study next and the `progress` tool name the same topic.
27. Continue opens the stored test with its answers, also for a length other than ten.
28. Search, re-index with its progress and Cancel (also at 375 px), retry, cancel, broken courses, the number of materials and the job list work from their new places, each with a browser test. A search on screen runs again once after a reading or import of its course finished, also when the tab was hidden meanwhile.
29. A finished run's strip, a stopped one's too, survives a change of tab and goes when the course is left and opened again. A run that ended badly has its strip on the first opening in a new browser, and none once a later run of the same chore and topic ended well. No strip says "Removed topic" before the map was read.
30. The plus and Settings each give their command to copy. Practice names the tests with answers waiting, and Grade now starts one run for the course.
31. `/s/<subject>` opens Map with Test the whole course and Start test, as the skills say. Where no agent can start, Map and Practice each show the cause and the sentence for the agent.

**Appearance**

32. A stored choice applies before the first paint and beats the computer's setting in both directions.
33. Every text and background pair of the tokens reaches 4.5:1, checked by a test.
34. With less motion asked for, no mark moves.
35. Each mark, the open course, each status row, each file state and each error differs by shape or words, not only by colour.

**Runs and logs**

36. A run that succeeds and stores nothing says so in its strip, in its course's line and on its tab, also when everything it submitted was rejected. One without counts doesn't.
37. A run's summary is named as the agent's words wherever it shows.
38. Each button that starts a run has its sentence, and a screen reader reads it with the button. Where no run can start, there is no sentence.
39. A failed write to `jobs.db`, and an unexpected error of an index job, leave no file or folder name in the log or in the job's cause, and no SQL in the cause. Tested on what the log and the reply receive.

**Paul, during the build**

40. Once the sidebar works: start a real run in one course and study another. The line counts up, Stop on a row stops a run, and an ended run's strip is on its tab.

**Paul, before the merge**

41. Use the page for one real study session with a run in another course, in dark and in light.

## Acceptance: Later

These go into the issue "Phase 8d: later" when the PR opens.

| Later | Until then |
| --- | --- |
| A row in the sidebar for an import into a course that doesn't exist yet | The terminal and Activity show the import, and the row appears when the course exists. 9b adds the page's import controls. |
| The percentage of a model download | The line says "Reading files", and `groundly models` shows the progress. |
| One message instead of several while Groundly isn't running | The alert at the top gives the command, and a place whose own request failed keeps its message beside it. |

## Risks accepted

- **A file read during a reading that was then stopped** stays under "couldn't be read" until the next reading ends.
- **"8 new questions" can be wrong** after removals or a crash, as described above.
- **A course replaced during a read** can show mixed counts until the next one.
- **An unplugged network drive can hang a folder check.** The course list already has this, and focus asks for it more often. The standings touch no folder, so mastery still arrives.
- **A crash while the group is folded** shows only at the next read.
- **A failed Write questions run can leave the job list** before the student opens the course, if a run for another topic ended after it and 50 newer jobs followed.
- **Six visible windows still stall the page**, as in 8a.
- **The page's look changes at once.** There is no switch back to the old one.

## Filled in while writing this spec

The draft left these open. Each can be changed before the build starts.

| Choice | Chosen | Why |
| --- | --- | --- |
| The open tab | In the address | Back, reload and links work. |
| Study next and topics without questions | Skipped | They can't be practised, so the first one would stay for ever. |
| "Unfinished test" | From the first answer | A test only looked at would hide everything else until the tab closes, because only submitting removes it. |
| Whether a source is linked or copied | A new field in the course list | An imported course would say "Folder not connected" for ever. |
| The job list | Also every unfinished job, and each course's newest ended job of each kind | With 50 newer jobs, a course's failure or live run would vanish from its row. Activity gets a few more rows. |
| Asking the three services for their state | At the same time | Three silent ones could make the terminal say Groundly isn't running. |
| Retry for a failed import | In Activity already, before 9b's other import controls | 9a's jobs panel has it. |
| Lines for the map, grading and waiting imports | Worded like the approved ones | The draft named only reading and writing. |
| v1's filter for the course list | Dropped | A sidebar of about ten courses doesn't need one. |
| "Reading stopped early" | For failed and interrupted jobs. A stopped job gives no line | The student knows they pressed Stop. |
| A course whose `progress.db` can't be read | A line of its own | The course still opens, so "Can't be opened" would be wrong. |
| A copied source without files | No line in the sidebar | It is normal for a course imported without its files, and would never go away. |
| Create topic map | On Map only | A button in each row would start two services at every page load. |
| Connect your agent | One command that prints the rest | The connection texts stay in one place. |
| While Groundly is down | The page isn't dimmed, unlike the sketch | At half strength the text is too faint to read, and a student may be typing. |
| Errors in red | Kept, with new values | The sketches have no colour. Today's red is too faint on the new backgrounds. |
| Default appearance | The computer's setting | As in v1. |
| The name in the sidebar | Set in Geist, not in the website's title font | That font isn't in the repository, and nobody has checked that its licence allows shipping it. |

## Added or postponed on 24 December

Paul's answers to the open points of the 8a and 9a retrospectives, and to what can wait.

| Point | Decision |
| --- | --- |
| Three parts of the page | Postponed: see [Later](#acceptance-later). The folded sidebar stays. |
| A run that stored nothing said "Done" | Says that nothing was stored |
| A run's summary looked like Groundly's words | Named as the agent's |
| Nothing said what a run uses and sends | A sentence beside each button |
| A failed `jobs.db` write could put paths in `server.log` | Fixed here, because this phase changes that code |
| The other open points about runs and agents | 8b |
| The rest of [issue 77](https://github.com/paulhondola/groundly/issues/77) | 9b |

Filled in while writing these down:

| Choice | Chosen | Why |
| --- | --- | --- |
| Where a run that stored nothing shows | Everywhere a failed run does | Otherwise its line would never say it. |
| Several runs that ended badly | The line names the one that ended last | It is the news. The others keep their strips. |
| What Write questions sends | Also the student's progress | The agent may read it to choose the questions. |
| Jobs of an earlier course with the same name | Don't count. The course list gives each course's creation time | Removing or replacing a course keeps its old jobs, so the new course would show old failures under the wrong topics. |
| An import that Groundly's stop cut short | "Import stopped early", unless it was placed | The draft assumed that 9a always finishes it. Otherwise the student studies the old course and believes it was replaced. |
| Trying a failed reading again | Retry of that job, not "Read the folder again" | After a failed copy, reading again would succeed on the old copy and hide the failure. |
| A search on screen | Isn't repeated on focus or when a run ends, unless the course's index changed (from `index-switch`) | It would wake the search service. |
| An index job's unexpected error | Only its kind is stored and logged | It can quote SQL with file names, and Material now shows it. |
| "Account", not "plan" | "Your Claude account" | Claude can also be signed in without a subscription. |

Paul's answers to what the plan checkers found undecided:

| Case | Decision |
| --- | --- |
| An unfinished test of an earlier course with the same name | Isn't offered or opened, because Core would refuse its answers. A new test is drawn instead. When the standings can't tell, it stays |
| A reading that finishes while the tab is hidden or disconnected | The search on screen runs once on return |
| The course list was never read | Its error with Try again, never "add a course" |
| A strip while the map isn't read | Has no title |
| A restart that the page didn't notice | A test that couldn't be drawn is drawn as soon as Core answers |
| One reading works and another waits | Material shows the working one |
| The status group while Groundly isn't running, or can't give its status | Only its own row, or the error, with the trouble mark when folded. Before the first answer, no state |

## Decision changes recorded with this spec

**Architecture spec**

- §5 group 7: the page is a sidebar of courses with a live line each, three tabs for a course, and Settings, with its reason, cost and alternative.
- §6: the header status pill becomes the live lines and the status group, in 8d. The devices popover becomes a Settings row, in 9c. The activity log stays in 9d.
- §7: 5f, the research lab, gets a row and comes when time allows, after 5b2 and 8d. 8d's row links this spec, and the pill leaves row 9d. The waves and their order stay as they are.

**Other documents**

- The approved 5b1 and 5b2 designs name the home page and the files drawer, which go. There they mean Material: 5b1's counts stand by the Files heading and above the search results, its `waiting` status in the Files tree, and 5b2's choice of index at the top of Files.
- `docs/v2/parity.md`: the pill and popover row becomes two. The pill is phase 8. v1's course filter gets a row, retired, and its appearance choice gets one in phase 8. The rows for the pill, the appearance, `/`, `/s/{subject}`, Run queue, `progress` and `GET /api/subjects` get their new decisions with their tests, when those exist.
- `docs/v2/architecture-map.md`: the rows for 8d and 5f, and the status group.

Phase 9a's spec keeps its table of later parts, because a finished phase's spec records what was true then. The architecture spec holds the current scope of 9c and 9d.

No rule in `.claude/rules/` changes.

**What this phase supersedes in finished specs**, which stay as they are: the home page (Phases 1 and 2), the files drawer (6a), past tests under the map and the header (7), and the places of the run buttons and the jobs panel (8a).

## Left for later, by name

- 5f: the research lab. Its design is in the approved draft and gets its own spec after 5b2.
- The lighter history read in `practice`, if ten large courses take more than half a second.
- A Content-Security-Policy, the web manifest and touch icons: 9c's security review.
- One event stream shared across tabs.
- Updating a map from the page.

## Left to the builder

- Component names and how the sidebar is divided into files, within the import rules.
- How the last-opened values and the job list are combined, as long as the rule is one function with no reads of its own.
- The exact shapes of the marks, close to the sketches.
- The wording of causes and empty states.
