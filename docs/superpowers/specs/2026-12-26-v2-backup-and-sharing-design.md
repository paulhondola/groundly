# Groundly v2 Backup and sharing — Courses leave and come back whole

**Design approved · 26 December 2026** · [Component](https://github.com/paulhondola/groundly/issues/102) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 9a, bundles](2026-12-21-v2-phase-9a-bundles-design.md) · [Phase 7, tests](2026-12-18-v2-phase-7-tests-and-mastery-design.md) · [Parity matrix](../../v2/parity.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

## Intent and scope

A student shares a course with a classmate as one file, without their test history. The same student backs up every course with its test history to a folder, and picks up on another computer where they left off. The two never blur: sharing is `export` and Share, a backup has its own verb, its own folder and its own screen.

9a built export, import and copied folders in the terminal. This component is five cards:

| Card | What it brings |
| --- | --- |
| [`bundle-fixes`](https://github.com/paulhondola/groundly/issues/119) | Export and import are quicker, show how far they are and name the real cause of a failure. |
| [`replace-safety`](https://github.com/paulhondola/groundly/issues/120) | A course that was set aside belongs to a recorded owner, and an agent can't use an ID it read before a course was replaced. |
| [`bundles-on-page`](https://github.com/paulhondola/groundly/issues/121) | Share and import on the page. |
| [`backup-restore`](https://github.com/paulhondola/groundly/issues/122) | `groundly backup --to <folder>` and `groundly restore <folder>`. |
| [`backup-hourly-page`](https://github.com/paulhondola/groundly/issues/123) | A backup every hour, Backup in Settings, and `groundly config`. |

**Order.** All five land after `safe-files`, which changes export, copies, `remove` and what a stop leaves. `bundle-fixes` blocks `bundles-on-page` and `backup-restore`, because all three change the same reader, checks and export routes. `replace-safety` blocks `backup-restore`. `backup-hourly-page` waits for `backup-restore` and for `bundles-on-page`, whose dialog and sidebar row it uses. No card changes the version of a database.

**Not in this component:** merging two courses, backing up to a service over the network, encryption, keeping several versions of a backup, and what a paired device may reach (`remote-pairing`).

**Words.** The **list** is the `bundle.json` of a bundle or of one course in a backup. A file is **searchable**, **waiting** or **failed** as [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) defines it. In the code a course is a *subject*.

## What was checked first

Throwaway scripts on an M1 Pro, on 26 December unless a line says otherwise.

| Doubt | Result | Consequence |
| --- | --- | --- |
| How long does a backup hold up answers and tests in a course? | Reading 150 topics, 1,000 questions and 200 tests of 20 answers takes 0.07 s. With 5,000 questions and 1,000 tests it takes 0.27 s, on a busy machine. The passages are the slow part: 13 s for 30,000 (21 December). | Only the rows are read while the course is held. The passages are read before that, and only when the index changed. |
| Can a backup that is cut at any moment always be restored? | A prototype writer was killed 340 times, 300 on APFS and 40 on exFAT. Every time the earlier or the new backup was there whole. | Files named after their content, and the list replaced last. |
| Is a half-synced backup noticed? | 200 of 200 copies with files missing or cut short. | Restore checks every file against the list. |
| Does anything else write into the folder? | On exFAT macOS puts a `._` file beside each file, and it can disappear by itself. An early prototype stopped on one. | A backup deletes only names it made, and a file that is already gone is no error. After a full run nothing else was left over. |
| Can `config.toml` be changed without losing the student's comments? | Yes, with `tomlkit` 0.15.3 (MIT, no dependencies): comments and the other settings survived in six forms of the file. Python's own `tomllib` can't write. | `tomlkit` becomes a dependency of the server. |

No drive's own app was tried: none is installed on that Mac. It is one of [Paul's checks](#acceptance-paul).

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Form of a backup | A folder for each course, in the unzipped form of a bundle. An hour's change uploads only what changed. | A zip for each course: one answered question uploads gigabytes again. |
| File names in it | The sha256 of the content. No file is ever rewritten, so a cut leaves the earlier backup whole, and a renamed file isn't uploaded again. | The course's own names: the student can open them there, but a cut can leave a course that doesn't restore. |
| Linked folders | Their files are copied into the backup and come back as copies, as in an import. | Only the index: citations open no page on the new computer. Saving the folder's path and linking again: a second way to restore, and local paths in a synced folder. |
| Files that can't be copied | Left out and named. The rest of the course is backed up. | Refuse the course, as export does: one unplugged stick would stop its backups for weeks. |
| Removed courses | Stay in the backup until the student deletes their folder there. | Delete them at the next backup: within the hour, a mistaken `groundly remove` would take the last copy too. |
| What a backup may overwrite | Only what this course last wrote there, or was restored from. | One owner for the whole folder: it doesn't protect a removed course from a new one with its name. |
| Jobs | One for each course. Progress, cancel and "one failure doesn't stop the others" exist. | One for all courses: a job without a course, a new `jobs.db` version, and a change in every place that reads a job. |
| Where backups run | In a lane of their own. A backup changes nothing in the course but its own note of what it wrote. | In the index lane: a slow drive would hold up reading files, and an agent run would hold up the lane for up to 20 minutes. |
| Zips from a drive's website | Not read. The student unzips the parts into one folder. | Read them, as v1 did: a second reader of untrusted zips, for a case the drive's app covers. |
| IDs that agents see | Each carries a short tag of its course. | A marker beside plain IDs on the tools that write: an agent can pair the new marker with an old ID. |
| A download from the page | Prepared first, then downloaded. | A plain link: a refusal would open as raw text, and the page couldn't say that it is preparing. |

## Bundles

*`bundle-fixes`.* What a bundle holds stays as in 9a, and so does when an export is refused, except for a long heading path (below).

**Export**

- The info request reads only the course's rows. It gives the counts, the size of the files, and the waiting and failed files, and it refuses what those rows show: a busy or unknown course and a file name that import refuses. It prepares nothing and starts no RAG service, so the size of the index, map and questions is no longer given. An index that no longer holds a file is found by the export itself.
- A heading path over 1,000 characters is refused, because import would refuse that bundle.
- Course files are stored in the zip as they are. Only the data files are compressed.
- The CLI says that it is preparing the bundle, then how much of it has arrived.

**Import**

- The lines of the map, the questions and their evidence are checked by strict Pydantic models, one for each kind of line. A line with a missing, unknown or wrongly typed field is refused, naming the file and the line, never its content.
- An imported heading path has the limit of 1,000 characters. A longer one is refused.
- The job's items are recorded in batches, and a cancel is noticed between them.
- Staging is deleted outside Core's event loop.
- Every refusal shortens a path or a name from the bundle.

**How far a job is.** A working import gives `progress`: bytes done and in all, or null while that isn't known. Core keeps it in memory only, and a job's reply carries it. `groundly import` shows it. Backups use the same field.

**Copies** ([later](#acceptance-later)). When a later folder of a job with several folders to copy can't be copied, the folders copied before it are still scanned and indexed. The job then fails with the cause.

## Replaced courses

*`replace-safety`.*

**An owner for everything that is set aside.** A replace moves the old course, or the old copy of a folder, into a new folder of its own under `transfers/`. A small file beside it says whose it is: the course's name and marker, and for a copy the source. The marker is the creation time in `subject.db`, as in Phase 7. A course placed by an import records the marker of the course it replaced.

At the next start:

| Found under `transfers/` | What happens |
| --- | --- |
| A course that was being removed (`safe-files`) | Deleted |
| A course, and its name is free | Put back |
| A course, and the one at its name records that it replaced this one | Deleted: the replace had finished |
| A course, and any other one is at its name | Kept, as today |
| A copy, and its course is there without that copy | Put back |
| A copy, and its course is there with that copy | Deleted |
| A copy, and its course is itself set aside | Stays with it |
| A copy, and another course is at the name | Kept, never given to that course |
| Something set aside without an owner, from an earlier Groundly | As today |

`groundly remove` deletes what belongs to the course it removes, by the same marker. If the course that this one records as replaced is still under `transfers/`, `remove` deletes it too, with its copies: that replace had finished, and once the name is free the next start would put the replaced course back. It deletes nothing else. One function decides whether a name is taken, for the request, the job and the placing.

**IDs that agents see.** Every topic, question and answer ID in the MCP tools becomes a text such as `42-k7f3`: the number, and four characters worked out from the course's marker. Agents copy it whole, like a handle.

- It holds in `outline`, `topic`, `submit_tree`, `submit_questions`, `remove_questions`, `progress`, `answers_to_review` and `review_answers`, in what they take and what they return, and in the topic ID of a page run's prompt.
- An ID with another tag is refused before anything is stored: "42-k7f3 doesn't belong to the present apd — read the course again". One without a tag is refused as malformed.
- The tag is compared again where the result is stored: by a gate in its transaction, by a review while it holds the course, as Submit does. So a course replaced meanwhile gets nothing. For the gates this writes down what they already do.
- HTTP, the page and the databases keep plain numbers. The page has the bank's marker.
- The `topic` tool says that its passages came with the map, chosen by Groundly when the map was checked, here or where the course was exported.

## Sharing on the page

*`bundles-on-page`.*

**Share.** A button on each course opens a dialog: the counts of files, passages, topics and questions, "with their answers", the size of the files, and the files left out because they are waiting or failed. One checkbox, "Include the course files", is ticked. It says that test history is never included. Download prepares the bundle, shows that it is preparing, and then hands it to the browser. A refusal shows its cause in the dialog.

- `POST /api/subjects/{subject}/export` prepares a bundle and returns its ID, name and size. `GET /api/exports/{id}` sends it once. A prepared bundle that nobody fetched within 10 minutes is deleted, and so is one that a stop left. The ID can't be guessed. Only the page uses these two, so preparing refuses a missing `Origin` too. The route for the CLI stays.

**Import.** "Add a course" gains "Import a course": a field for the file's path, with one line on how to copy a path in Finder. Groundly then shows what the bundle holds. If the name is taken, the student gives another name, or ticks a replacement that says what is deleted and is confirmed once more. Nothing is uploaded, as in 9a.

**In the sidebar.** An import into a course that doesn't exist yet has a row of its own: waiting, importing with a percentage, or failed. A failed one stays until the student opens it, and then shows its cause and Retry. This takes over the row from 8d's Later list ([#87](https://github.com/paulhondola/groundly/issues/87)). Everything from a bundle is shown as text.

## The backup

*`backup-restore`.*

### The folder

```text
<folder>/
  groundly-backup.json          marks the folder as a backup, with a format number
  apd/
    bundle.json                 the list, replaced last
    files/<sha256>              each course file and each data file
```

The list is a bundle's, with these differences:

- A part `progress`, which rests on `questions`: the tests and answers as they are stored, with their ids, the token that keeps a test from being stored twice, reviews and comments, and the highest ids ever given. The list also holds the number of tests.
- The course's files include waiting and failed ones, marked as not indexed. No passage travels for them.
- Key and credentials files are left out, also while they wait to be read, and the summary names them. They are known by name alone: those ending in `.key`, `.pem` or `.env`, and those named `id_rsa`, `id_dsa`, `id_ecdsa` or `id_ed25519`.
- Files that indexing skipped for another reason are left out and named with it: a generated type, text over 10 MB, binary content. Until such a file has been read once, it is waiting, so it travels. A link in a source is never followed, and a backup doesn't name it.
- A file whose bytes couldn't be copied is marked as missing, with the reason.
- It holds the course's index as an export does: one, the active one.

Never in it: a database, a key or credentials file, `remote.db`, `jobs.db`, `traces.db`, settings, models, the extraction cache, a source's folder path. No settings travel, because each one belongs to one computer.

**Two readers, one format.** `groundly import` refuses anything with a `progress` part or a missing file, and says that only `groundly restore` takes a backup. `groundly export --parts progress` stays refused. Nothing that an export reaches reads `progress.db`.

`practice` reads and writes the history rows through a port of `sharing`, as `grounding` does for the map. `sharing` still holds no SQL and opens no database.

### Which folder

- It is empty, or already a Groundly backup. Hidden files don't count. If it doesn't exist, its parent must, and it is created.
- It isn't inside Groundly's own folder or a linked course folder, and contains neither. Linking or copying a folder that overlaps the student's chosen backup folder is refused too (*from `backup-hourly-page`*, which stores that choice).
- An agent in a page run couldn't open it (*from `backup-hourly-page`*, which [says which folders those are](#every-hour-and-settings)).
- Nothing is read or written through a link inside it.

### Writing

A backup takes each course by itself:

1. **What changed?** Holding the course, Core reads its rows: files, map, questions, tests. It never touches the backup folder or a source while it holds a course. The course is **unchanged**, and gets no job, if those rows give the list in the folder, apart from its time, every file it names is there with its size, and no missing file can be tried again. Core reads only the lists there, never the files, because reading one can make a drive's app download it.

   The list says why a file is missing. One that was **unplugged** or **gone** is tried again when it is there. One that was **unreadable**, because opening or reading it failed, is read to its end by each later backup until that works, and then copied. One that had **changed** is tried again only when a scan has given it another revision, so an edit that nobody indexed costs nothing every hour.
2. **A job** of kind `backup` does the rest. It first deletes the half-written files that a cut left in the course's folder, so that they can't fill the drive. It does so only if no list is there, or one that it [may overwrite](#what-a-backup-may-overwrite). If the index changed since the last backup, RAG first writes its passages into `transfers/`. Then Core reads the rows again while holding the course. If the course was removed, replaced or read again meanwhile, or its search index was switched, the job ends with that cause and the earlier backup stays.
3. **New files** are written under a temporary name, checked against their sha256 while they are copied, flushed to the disk and renamed. A course file already there under its sha256 is not read again. One that is gone, unplugged, unreadable or no longer the scanned revision is marked as missing, with that reason, and the rest of the course is saved. Its earlier copy counts if it is still the right revision, because the name is the same. If the backup folder itself can't be reached, the job ends and says so.
4. **The list** is written the same way and replaced last.
5. **Old files** are deleted: those that neither the new list nor the one it replaced names. So a drive that uploads the deletions first still holds one whole backup. Only names that a backup makes are ever deleted.

- **A busy course** is skipped by name and keeps its last backup. Busy means that it is being read or imported, or is waiting for that. An agent run doesn't count, because it stores each result whole.
- **Backups have a lane of their own**, one at a time. They wait for no other job and hold none up. Removing or replacing a course first ends its backup and waits until that has let go of the course's files, a second at most. Asking again for a course whose backup to that folder is waiting or working returns that job.
- **One course that can't be backed up** doesn't stop the others, a broken course included.
- **A test on a topic that the map never gave** is refused at Submit, because no restore would take it. A course that already holds one fails its backup, and the cause names the test.
- **A citation** whose text the active index no longer holds doesn't stop a backup. [Restoring](#restoring) says what becomes of it.
- **Cancelling** a backup keeps the earlier one, like any other cut.
- **At the end** `groundly backup` names each course as backed up, unchanged, skipped or failed, the files that couldn't be copied or were left out, each with its reason, the sources that were never read, and the courses that are in the folder but no longer in Groundly: "os is still in the backup — delete its folder there if you don't want it".
- **Cut off,** by a stop, a crash or a pulled drive, the earlier backup or the new one is whole. The next backup cleans up: half-written files before it copies anything, whole files that no list names once its own list is in place.

### What a backup may overwrite

A course's folder in the backup is overwritten only if its list is one that this very course wrote, or the one it was restored from. Groundly keeps the digests of the last 100 such lists in a file of their own in the course's folder, which no export or backup holds. It notes a new one before it writes it, so a cut doesn't lose it.

| Case | What happens |
| --- | --- |
| The course was removed, and a new one has its name | Asks. The old one stays until then. |
| The course was replaced by an import | Asks once. |
| The course was restored on a new computer, and nobody wrote to the folder since | The first backup there goes through. From then on the old computer is asked. |
| The same, but the old computer backed up after the restore | The new computer is asked. |
| Two computers back up copies of the same course to one folder | Whoever writes second is asked. |

`groundly backup` asks for each such course, naming when the other copy was written and how many questions and tests it holds. `-y` says yes. The yes covers the list that was shown: it names that list's digest, and the job looks at the list in the folder again right before it replaces it. If a drive has brought in another one meanwhile, the job ends and says so, and the copy there stays. The hourly backup never overwrites one: it leaves the course out and says so.

### Restoring

`groundly restore <folder>` lists every course in the backup: when it was written, its size, its tests, files missing from it, and whether it is new or already here. A course whose list can't be read is named with its cause. After one yes the new courses are restored, each as a job. `groundly restore <folder> apd passc` takes only those.

- **A course that is already here** is skipped and named. With `--replace` the CLI asks for each one, and says that its questions, test history and copied files on this computer are deleted. `-y` skips every question, but replaces only with `--replace`.
- **A course that is here only in another spelling,** `APD` for `apd`, is listed as failed with that cause, also with `--replace`.
- The request names the digest of each list that was shown. If the backup changed meanwhile, that course is refused, and the student lists it again.
- **A zip** is refused: "unzip it first — if the drive gave you several, unzip them all into one folder".

A restore job is an import job that reads the folder instead of a zip, so 9a holds: the same staging, checks and placing, and nothing is placed if a check fails. One check has another result:

- **A current citation whose text isn't on the page it names in the backup's index** makes an import refuse the bundle. A restore brings the whole course back and marks only that citation as changed, also when its file is at the same revision. A question with no other current citation is then left out of tests until the text is found again. While the file is at the citation's own revision, that has to be on the citation's own page. A quotation that someone edited in the backup is treated the same way. As in an import, only citations of files that the backup's index holds are compared. A backup doesn't carry the mark, because the next restore compares again. So a marked citation comes back unmarked if its file is no longer in the index by then.

In addition:

- Every file is copied into staging and checked there against its sha256 and size. If one is absent or differs: "3 files of this backup are missing or incomplete — wait until the drive has synced, then try again".
- The history lines are checked like the others: strict types, known kinds, ids once and not above the highest ever given, tokens once, and at most 100,000 tests. A test has at least one answer and at most as many as were submitted, in positions without a gap, because Submit leaves out the answers to questions that were gone by then. An answer may belong to a question that was removed since.
- The course gets a new creation time, so a test that was open before the restore is refused at Check and Submit, as in Phase 7. Its test history keeps its order, times, results and comments.
- Every source comes back as a copy. A course that was linked follows later edits only through `groundly index apd <folder> --copy --name <source>`.
- Files that weren't indexed come back as waiting. A file marked as missing keeps its passages until the next `groundly index`, and its citations open no page. The restore names such files and that command.
- No model is loaded.

### Interfaces

| Route | Returns |
| --- | --- |
| `POST /api/backup` with the folder, and the digest of each list that may be overwritten | For each course: its job, or unchanged, busy, holds another course, or failed with the cause; and what was left out, with the reasons |
| `POST /api/restore/info` with the folder | The courses in the backup, as above |
| `POST /api/restore` with the folder, the courses, their digests and which to replace | `202` and a job for each |

All three take JSON and refuse a foreign `Origin`, like import. No MCP tool backs up or restores. A paired device will never reach them.

`groundly jobs` shows backups. Until `backup-hourly-page`, the page's list of jobs and its events leave them out, so nothing on the page takes one for an import. In no version do they count among the 50 newest jobs that the list returns.

Traces carry counts, sizes and outcomes, never a path.

## Every hour, and settings

*`backup-hourly-page`.*

**Every hour.** While Groundly runs, with the switch on and a folder set, Core backs up when the last attempt is more than an hour old by the clock. So one starts within a minute after a start or after the computer wakes. It sends an internal command, as Core's other timers do. An hour without a change makes no job and writes nothing. A failure never stops Core, and the next hour tries again. The result of the last attempt, with its time, is kept in one small file in Groundly's folder.

**Settings.** `config.toml` gains `[backup]` with `dir` and `auto`. `groundly backup` without `--to` uses `dir`. Without either it names both ways to give one.

- `groundly config` prints every setting with its value and what it means. `groundly config set backup.auto true` changes one. Both ask Core, through `GET` and `POST /api/config`.
- One function in Core writes the file, for the CLI and the page. It checks the new content by the rules Core starts with, keeps comments, and replaces the file whole. If the file was broken by hand meanwhile, nothing is written and the cause is named.
- The backup settings hold at once. The idle times hold after the next start, and the reply says so.
- A broken `config.toml` still stops Core from starting. The message names the file and the setting, and says that deleting the file brings the defaults back.

**On the page.** Settings gets a section Backup:

- The folder, typed or pasted, with Save. The refusals above show beside it.
- The switch for every hour, off until the student turns it on.
- The last backup: when, how many courses, which courses are in the folder but no longer in Groundly, and what was left out and why: files that couldn't be copied, key files, files that indexing skips, sources that were never read, busy courses, courses whose name belongs to another copy, or the cause of a failure. While one runs, how far it is.
- Back up now. It asks before it overwrites another course's copy.
- Restore, which takes a folder and lists its courses with checkboxes. New ones are ticked, those already here aren't. Ticking one of those says what is deleted, and restoring asks once more.
- "Holds your courses, their files and your test history. It isn't encrypted: anyone who can open the folder can read it, answers included."

"Restore from a backup" also stands in "Add a course" and on the empty first page. The Settings link in the sidebar carries the trouble mark while the last hourly backup failed or left a course out for its name. A course's row shows a restore as "Restoring". It never shows a backup. The list of jobs in Settings shows both.

**What a restore marked.** A restore that marked citations as changed says how many, in the terminal and on the page, and that questions with no other current citation are left out of tests. For a citation whose file is at the same revision, the page no longer says that the source changed: not at the citation, not on the map and not in the topic panel.

**Folders that agents could open.** Groundly refuses to back up into a folder that lies in what the sandbox opens whatever the launch asks, in Settings and with `--to`. On macOS that is every folder outside the home folder, external drives, the shared folder and the temp folders. On Linux it is the system's own folders, such as `/usr`, and the install of the Python that starts the agent.

- The places come from the sandbox's own policy, so the two can't drift apart.
- The refusal names the cause and says which places work. Nothing is written.
- Restoring from such a folder still works. A backup made there earlier stays readable to agents until the student deletes it, and the refusal says so if the folder holds one.

## What holds between the cards

- **Until `replace-safety`,** set-aside courses and agents' IDs work as today. `backup-restore` waits for it.
- **Until `bundles-on-page`,** sharing and importing work in the terminal only.
- **Until `backup-hourly-page`,** `groundly backup` needs `--to`, a restore reads as "Importing" on the page, and backups show only in the terminal. An agent in a page run can read a backup in a [folder that the sandbox opens to every run](#every-hour-and-settings), on macOS and on Linux.
- **[`citations-by-text`](https://github.com/paulhondola/groundly/issues/107)** changes the same check of citations. Whichever lands second keeps both: its lookup by text, and the strict models here. It alone settles #77's point about a bundle that blocks a passage.
- **`remote-pairing`** answers 404 on its socket for every route here that names a folder or a file on the computer, for the prepared downloads, and for the settings.

## Acceptance: Must

**Bundles**

1. `bundle-fixes`: The info request of a course with an index starts no RAG service and writes nothing to `transfers/`. One export reads the map and the passages once.
2. `bundle-fixes`: PDFs and images are stored in the zip uncompressed. A bundle written by 9a still imports.
3. `bundle-fixes`: For each kind of line, a missing, an unknown and a wrongly typed field are refused, naming the file and line and quoting none of the content. Every fault that 9a's criterion 10 lists is still refused.
4. `bundle-fixes`: A heading path of 1,001 characters is refused, by import and by export. A refusal that quotes a path of 5,000 characters stays under 500.
5. `bundle-fixes`: A cancel while an import records its items places nothing, and the job reads cancelled. While the staging of 20,000 files is deleted, Core answers a status request within 0.2 s.
6. `bundle-fixes`: `groundly import` shows how far it is while files are extracted, and `groundly export` says that it is preparing and then shows the download. The `progress` of a job never falls, and it is null once the job has ended.
7. `bundle-fixes`: Tests cover four gaps of #77: a failed import job keeps the named sentence of each refusal, a cancel that RAG doesn't answer still ends the job as cancelled, and a named pipe in place of a bundle or of a course file is refused.

**Replaced courses**

8. `replace-safety`: Every row of the [table of what is set aside](#replaced-courses) has a test, with a rename made to fail and with a stop between two renames. In none does a file of one course end up in another, and an unfinished replace never loses the old course.
9. `replace-safety`: `groundly remove` on a new course leaves what was set aside for an earlier one of its name, unless the new course records that it replaced that one. Then the earlier course and its copies are deleted, and the next start doesn't put them back. What an earlier Groundly set aside without an owner is treated as before this card.
10. `replace-safety`: After a course is replaced, each of `topic`, `submit_tree`, `submit_questions`, `remove_questions` and `review_answers` refuses an ID read before, with the message above, and stores nothing. The same holds for a course that was removed and made again, and for a course replaced between a gate's check and its commit.
11. `replace-safety`: Every ID that one MCP tool returns is accepted by every tool that takes that kind of ID. A page run of each chore works with the IDs in its prompt. The pinned tool surface changes only in the type of IDs and in the texts that explain them, and HTTP doesn't change.
12. `replace-safety`: The three skills and the tool descriptions say to copy an ID whole. `topic` no longer says that this Groundly chose the passages of an imported map.
13. `replace-safety`: With the real Claude, one map, one set of questions and one graded test succeed through the tools with the new IDs.
14. `replace-safety`: `.claude/rules/grounding-and-privacy.md` says that an ID given to an agent carries its course's tag and that both gates and reviews refuse one from an earlier course.

**On the page**

15. `bundles-on-page`: A course shared from the page imports like one from `groundly export`, with and without the course files. The file never holds test history.
16. `bundles-on-page`: A refused export shows its cause in the dialog and downloads nothing. A prepared bundle is sent once, is gone after 10 minutes and after a restart, and is refused to another site and to an unknown ID. Preparing one is refused with a foreign or a missing `Origin`.
17. `bundles-on-page`: Importing by path shows what the bundle holds. A taken name needs another name, or a replacement confirmed after reading what is deleted. Without that nothing changes.
18. `bundles-on-page`: An import into a new course has a row while it waits and works, and when it failed, with its cause and Retry. The row becomes the course's when it exists. Two such imports have two rows.
19. `bundles-on-page`: Markup in a title, a name and a cause from a bundle shows as text. Both dialogs work by keyboard and at 375 px.

**Writing a backup**

20. `backup-restore`: A backup of courses with a map, questions, tests, reviewed and waiting answers, a linked, a copied and an unplugged source, restored into an empty home, gives the same map, questions, tests, results, comments, mastery and Study next. Search returns the same passages, and a citation opens its page. No model is loaded and nothing is extracted.
21. `backup-restore`: The folder holds only what [The folder](#the-folder) lists: no database, no path of this computer, no setting.
22. `backup-restore`: A second backup without a change makes no job, writes no file and starts no RAG service. After one answered test, only the list and the history file are new. After a title, a map, a question, a review or a file changes, the next backup has it.
23. `backup-restore`: Killed at 200 random moments, on APFS and on exFAT, while it writes and deletes, every course in the folder restores as its earlier or its new state. A full run afterwards leaves no file that neither of the last two lists names. Half-written files are deleted before anything is copied, if the list there is absent, the course's own or confirmed.
24. `backup-restore`: A file that is unplugged, deleted, unreadable or changed since the last scan is marked as missing and named, and the course is backed up. If the folder still has the right revision from an earlier backup, the file isn't missing. When the source is back, or the file can be read again, the next backup copies the file. A backup folder that can't be reached ends the job with that cause. A file that was edited and not indexed again makes one job, and the next backup finds the course unchanged without reading the file.
25. `backup-restore`: Waiting and failed files travel, and are waiting after the restore. `groundly index` then indexes them. A key or credentials file never reaches the folder, also while it waits, and neither does a file that indexing skipped. Both are named, links aside.
26. `backup-restore`: A course that is being read or imported is skipped by name, and its earlier backup is unchanged. One with a working agent run is backed up, and a question stored meanwhile is whole in the backup or not in it. A course that is replaced, removed or read again during its backup, or whose search index is switched, leaves the earlier backup as it was, and the cause names what happened. `groundly remove` and a replacing import during a backup succeed and wait for it a second at most. While RAG is frozen a removal can fail, and works when it is asked for again ([#234](https://github.com/paulhondola/groundly/issues/234)).
27. `backup-restore`: During a backup to a folder that writes slowly, another course is indexed, an agent run starts, and Check and Submit in the course itself answer within 1 s.
28. `backup-restore`: A course that is removed stays in the backup and is named as still there, and one that can't be read stays too. A new course under that name doesn't overwrite it without a yes. Each row of the [table of what is overwritten](#what-a-backup-may-overwrite) has a test. When another list appears in the folder after the yes, or while a job waits or copies, it isn't overwritten. A cut between noting a digest and writing its list leads to no question at the next backup.
29. `backup-restore`: Refused, with nothing written: a folder with other files, a file, a folder in or around Groundly's own or a linked one, also through a link or another spelling, and one whose parent doesn't exist. A link inside the backup folder is never followed or deleted through.
30. `backup-restore`: No file is deleted that a backup didn't name itself: `._` files, a drive's own files and a student's file in a course's folder stay.

**Restoring**

31. `backup-restore`: A course already here is skipped without `--replace`, also with `-y`. With it each one is asked for. One that fails doesn't stop the others, and the summary names each course that was restored, skipped or failed. A course that is here only in another spelling is listed as failed with its cause.
32. `backup-restore`: A backup with a file missing, cut short or changed is refused for that course with the message above, and nothing is placed. A course listed before the backup changed is refused.
33. `backup-restore`: Every hostile bundle that 9a refuses is refused as a folder too, where a folder can express it: a wrong digest, a larger file, a path that escapes, a link, a name used twice. So is a hostile history: a wrong type, an unknown kind, an id or a token used twice, an id above the highest given, a test without answers or with more than were submitted. A real test that lost a question between the draw and Submit restores. An existing course stays byte for byte as it was, and the other courses restore. Only a current citation whose file the backup's index holds and whose text it lacks, an edited quotation included, doesn't refuse the course: it comes back marked as changed, and a question with no other current citation is left out of tests. An import still refuses it.
34. `backup-restore`: `groundly import` refuses a backup's folder and a zip with a `progress` part, and `groundly restore` refuses a zip. `export --parts progress` is refused, and 9a's tests that no export reads `progress.db` still pass.
35. `backup-restore`: A test drawn and not submitted before a restore is refused at Check and Submit. After it, answers that waited for review can be reviewed, and a new test, topic or question gets an ID that was never given before. Submit refuses a test on a topic that the map never gave, and a course that holds one fails its backup with the cause.
36. `backup-restore`: A stop at any moment of a restore leaves the old course or the restored one, whole. A retry of a restore that would replace a course is refused, naming the command that asks.
37. `backup-restore`: The routes refuse a foreign `Host`, a foreign `Origin` and a body that isn't JSON. Text from a backup is printed inert. No path, name of a file or text of a course reaches a trace or `server.log`. The page's list of jobs and its events hold no backup.
38. `backup-restore`: `.claude/rules/grounding-and-privacy.md` says that the test history leaves only as rows in a backup, that a backup overwrites only what its own course wrote, that import refuses it, that no key file is in it, and how a restore marks a citation it doesn't find. `.claude/rules/architecture.md` names the lane for backups, one at a time, which run beside a course's other job and write only their own note into its folder, and says that Core stops a RAG that holds up a cancelled or ended one.

**Every hour, and settings**

39. `backup-hourly-page`: With a clock under test: a backup runs within a minute after a start whose last attempt is over an hour old, then every hour, and after a sleep. None runs with the switch off or without a folder. A missing or full folder is recorded with its cause, Core keeps working, and the next hour tries again.
40. `backup-hourly-page`: The hourly backup never overwrites another copy of a course. It leaves the course out, says so in Settings, and the mark shows in the sidebar until Back up now settled it.
41. `backup-hourly-page`: `groundly config set` and the page change a setting through the same function. Comments and other settings stay. An unknown setting, a wrong type and a refused folder change nothing. A cut while writing leaves the old or the new file. After a change of the folder or the switch, the next backup follows it without a restart.
42. `backup-hourly-page`: A broken `config.toml` stops the start with a message that names the file and the setting and says what to do.
43. `backup-hourly-page`: Settings shows the folder, the switch, the last result with everything left out, and progress. Back up now and Restore work from the page, with the questions above. All of it works by keyboard and at 375 px, and every name and cause shows as text.
44. `backup-hourly-page`: The page never says "Import failed" or "Importing" for a backup or a restore. A failed backup shows no line on a course and hides no earlier failure.
45. `backup-hourly-page`: Linking or copying a folder that overlaps the backup folder is refused, naming it.
46. `backup-hourly-page`: In a temporary home with a real Core: back up `apd`, answer a test, back up again on the hour, restore into a second home from the page, and find the test there.

**Every card**

47. `bundle-fixes`: The OpenAPI document, the types and the client match, and the parity rows of `groundly export`, `groundly import` and the info route name their tests.
48. `bundles-on-page`: The same, with the committed page build and the parity row of the Share dialog.
49. `backup-restore`: The same for the OpenAPI document, the types and the client, and the parity rows of `groundly backup`, `groundly restore` and the three routes above. The three v1 tests on restore in the matrix have counterparts, except where a zip is the subject.
50. `backup-hourly-page`: The same, with the committed page build, the parity rows of `groundly config`, `groundly config set`, `GET /api/backup`, `POST /api/backup/settings`, `GET /api/restore` and the backup settings on the page.

**What `backup-restore` left open**

61. `backup-hourly-page`: A backup folder that lies in what the sandbox opens whatever the launch asks is refused in Settings and with `--to`, on macOS and on Linux, and nothing is written there. The places come from the sandbox's own policy. The refusal names the cause and the places that work, and if the folder already holds a backup, that agents can read it until it is deleted. Restoring from it still works. On each system a test shows from inside the sandbox that an accepted folder can't be read and that a refused one could be. `.claude/rules/architecture.md` says that such a folder is refused.
62. `backup-hourly-page`: A restore that marked citations as changed says how many, in the terminal and on the page, and that questions with no other current citation are left out of tests. One that marked none says nothing of it.
63. `backup-hourly-page`: For a citation that is marked as changed while its file is at the same revision, the page doesn't say "from an earlier version of this file", nor "source changed" on the map or "from changed sources" in the topic panel.

## Acceptance: Later

These go into the card's `later` issue when its PR opens.

51. `bundle-fixes`: When a later folder of a copy job fails, the folders copied before it are scanned in the same job. Until then they are scanned by the next `groundly index`.
52. `bundle-fixes`: An import of files only ends by naming how many it skipped. Until then its summary counts zeros.
53. `bundle-fixes`: CI's Windows job runs the bundle tests. Until then they run on Linux only.
54. `bundle-fixes`: Three cleanups from #77: `MapData.load` without the argument it never uses, an importer that is always given, and prepared data that is hashed once. Nothing changes for a student.
55. `replace-safety`: The docstrings of the two ports for placing say what happens when a put-back fails. Until then the code does it and the text doesn't say so.
56. `backup-hourly-page`: If the computer has a drive app's folder, the page suggests a folder inside it. Until then the student types the path.

## Acceptance: Paul

57. `bundles-on-page`: Whether the Share dialog makes clear that the answers are in the file and the test history isn't. *Judgment.*
58. `backup-restore`: A real backup to a folder that a drive's app syncs, restored into an empty home from the synced copy. *Access: the drive needs an account.*
59. `backup-hourly-page`: A day of hourly backups to that folder, with the drive's app uploading only what changed. *Access, as above.*
60. `backup-hourly-page`: Whether Backup in Settings reads well, and the warning that it isn't encrypted is plain. *Judgment.*

Agents run everything else, on temporary homes and never on the student's own data.

## Risks accepted

- **A backup isn't encrypted.** Whoever can open the folder, a drive's provider included, can read the course files, the answers and the test history.
- **Key files are known by name alone.** A secret in a file of another name is copied.
- **A backup in some places can be read by agents** in page runs, on macOS and on Linux. Until `backup-hourly-page` Groundly accepts such a [folder](#every-hour-and-settings). A backup made there before stays readable until the student deletes it.
- **A backup is one state, not a history.** A question deleted by mistake is gone from the next backup too.
- **It takes space.** Every course file is stored once more, and changed files stay until the backup after next. A new map or a rebuilt index writes its data files anew: 243 MB before compression for 30,000 passages.
- **The student can't open files in the backup folder,** because their names say nothing.
- **A damaged file in the folder** with the right name and size isn't noticed until a restore, because backups don't read the folder. The restore refuses that course.
- **A drive app that empties files to save space** makes a restore download them, which can take long.
- **Removed courses stay in the backup** and are listed at a restore until the student deletes their folder there.
- **A linked course comes back as copies.** On the same computer too, later edits need the `--copy` command.
- **Two courses share a tag** by chance about once in a million. The ID of the one would then be taken for the other's, if the number exists in both.
- **An agent that kept plain IDs** from before `replace-safety` is refused once and has to read the course again.
- **The measurements** are from one Mac. Killing a process isn't a power cut; the files are flushed before the list for that case, which wasn't tested.

## Changes to other documents

With this spec:

- **Architecture spec:** §3, how the test history leaves; group 3, the lane for backups; group 4, the tagged IDs; group 5, the backup's form and which folders are refused; §6 and §7, the order of the cards and the link to this spec. Each says "From `<key>`".
- **9a:** what `bundle-fixes` and `replace-safety` change in it.
- **Feature cards:** `bundle-fixes` blocks `bundles-on-page` and `backup-restore`, and all wait for `safe-files`.
- **Parity:** a restore takes a folder, not a drive's zips.

With the code: each card's rule changes are its own items above.

## Left to the builder

- Names of tables, fields, routes' bodies, messages not quoted here, functions and files, within the module rules.
- How the four characters of a tag are worked out, as long as the marker alone decides them.
- How Core notices that an index changed since the last backup, as long as a change is never missed.
- How Core learns from the sandbox's policy which places are open to every run.
- Where the digests of a course's lists are kept, as long as they go with the course.
- The layout of the dialogs and the section, within the page's existing style.
