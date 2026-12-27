# Groundly v2 Indexes — Several indexes per course

**Design approved · 22 December 2026 · Split by card and revised · approved 26 December 2026** · [Component](https://github.com/paulhondola/groundly/issues/97) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 5b1](2026-12-22-v2-phase-5b1-current-files-design.md)

## Intent and scope

A course can hold more than one index of the same files, each built a different way. One is active and serves everything. A student can try another and switch back without losing the map, the questions or the test history. This is the base that the OCR engines and semantic chunking add to. It was planned as phase 5b2 and is built as three cards, in this order:

| Card | What it brings |
| --- | --- |
| [`index-presets`](https://github.com/paulhondola/groundly/issues/106) | Two built-in presets, `default` and `fixed`, which differ in how they split text. A course is built with either, and still has one index. |
| [`citations-by-text`](https://github.com/paulhondola/groundly/issues/107) | A saved citation holds as long as its exact text is in its file, however an index splits it. |
| [`index-switch`](https://github.com/paulhondola/groundly/issues/108) | A second index beside the first, switching, deleting, and the choice on the page. |

Not in this component: presets a user defines or edits, comparing indexes side by side for a student, retrieval profiles (`search-fusion`), other OCR engines (`granite-engine`, `mineru-engine`), and choosing an engine (`engine-choice`).

`index-presets` lands after [`search-fusion`](https://github.com/paulhondola/groundly/issues/109), which changes the same search requests and the same benchmarks, and after `safe-files`, the fixes to export, copies and scans from [#77](https://github.com/paulhondola/groundly/issues/77) and [#139](https://github.com/paulhondola/groundly/issues/139), which changes the same indexing code. 5b1's definitions of **searchable**, **waiting** and **failed** hold for each index by itself. In the code a course is a *subject* and an index is a *representation*.

A part of the design that only some cards build names them. [What holds between the cards](#what-holds-between-the-cards) says what happens until the others land.

## What was checked first

Apple M1 Pro with 16 GB, real models, `apd` (200 files) and `passc` (15 files). The fixed-size chunker uses windows of 512 tokens that overlap by 64, with the [heading rule](#presets) below. Measured on 25 December unless a line says otherwise.

**Do the gates' cutoffs hold on a fixed-size index?** Yes, so both keep them.

| Accepted | Limit | Standard (17 December) | Fixed-size |
| --- | --- | --- | --- |
| Topics of `apd` | at least 79 of 80 | 79 | 79 |
| Topics of `passc` | at least 47 of 47 | 47 | 47 |
| Topics of the other course | the map is refused | 4 of 127, refused | 1 of 127, refused |
| Real questions | at least 78 of 80 | 78 | 78 |
| New questions | at least 19 of 20 | 20 | 20 |
| Wrong citations | at most 18 of 350 | 8 | 8 |

**Is a map check on it fast enough?** Not with today's groups of 8 topics. Its passages are longer, so a group takes longer to rank, and another search waits until the group is done.

| The 80 topics of `apd` | Limit | Standard, by 8 (17 December) | Standard, by 6 | Fixed-size, by 8 | Fixed-size, by 6 |
| --- | --- | --- | --- | --- | --- |
| Longest wait of another search | at most 5.0 s | 4.3 s | 3.2 s | **5.1 s** | 4.0 s |
| Check, warm | under 40 s | 33.9 s | 28.5 s | 35.5 s | 36.0 s |

So both rank 6 topics at a time. The table of cutoffs above is the same with 6 as with 8, and on Fixed-size the one rejected topic of `apd` has the same score. In four more runs on Fixed-size with groups of 8, on an otherwise quiet machine, the longest wait was 5.1 to 5.5 s. In two with groups of 6 it was 4.7 and 4.95 s, with the machine heavily loaded (load average above 90).

**Can a citation saved from one index be found in another?** Yes, by its text.

| Looked up in the other index | Standard in Fixed-size, `apd` / `passc` | Fixed-size in Standard, `apd` / `passc` |
| --- | --- | --- |
| Passages | 2,186 / 562 | 1,212 / 413 |
| The text is on the same page | all | all |
| One passage holds the whole text | 98.3% / 99.8% | 78.6% / 77.0% |
| An identical passage exists | 43% / 57% | 78% / 77% |

**What does an edit to a file without pages leave?** One line was added a tenth of the way into each such file of `apd`.

| Passages of the edited files | An identical one exists, which is what counts today | The text is still in the file | One new passage holds it |
| --- | --- | --- | --- |
| Notes, Standard | 739 of 769 | 748 | 748 |
| Notes, Fixed-size | 0 of 50 | 19 | 10 |
| Source code and text, Standard | 2 of 364 | 232 | 84 |
| Source code and text, Fixed-size | 3 of 362 | 230 | 83 |

| Other doubts | Result | Consequence |
| --- | --- | --- |
| Can RAG rebuild a page's text from the index alone? | Yes. All 1,373 pages of both courses equal the extracted text, from either index, by the [rule below](#finding-a-text). | No second copy of the text is stored. |
| Is the lookup fast? (22 December) | 1,213 lookups took 77 ms in all, 2.4 ms for the slowest file. | Look up after a run and on a switch, without a job of its own. |
| Does a short text match by accident? (22 December) | With its page deleted, a Standard passage's text was still found elsewhere in its file for 89 of 1,027 passages. Making texts under 100 characters fill whole lines lowers that to 67. | Use that rule. |
| Does a course hold the same passage twice? | Yes: 44 times in `apd` on Standard. | A saved citation is never recognised by its content. |
| Do the untouched pages of a lecture keep their text when it gets a new page? | Yes. A page was inserted into three lectures, and all 156 old pages and 206 passages were found again, with a handle. 2 passages were matched on another page that holds the same text. | The match stays exact. A real new edition, with other printed page numbers, wasn't tested. |
| Does Fixed-size find as much? | On the 50 `apd` queries: exact page 94% against 96%, a page within one 98% against 100%, MRR 0.852 against 0.840. | It can be offered. |
| Does it keep the headings a map is made from? | On files with pages, 605 of 644 in `apd` and 330 of 361 in `passc`. In notes, 48 of 184 and 3 of 5, because one window covers several sections and carries one heading. | A stated limit. One real map is made on it before the card merges. |
| Can an agent find a text that no single passage holds? | A search for it returned a passage with at least half of it for 36 of 50 texts, and one that shares a line for 49. | Search for the text and cite the hit that holds the part that is used. |
| Does the reranker read a whole window? | Less well at its end. Of 40 full windows, a query made from the start scored at or above the topic gate's cutoff for 12, one made from the end for 3. | An accepted risk for long prose. |
| What does a second index cost? (22 December) | `apd` in 56 s, against 257 s for a first index (measured in 5a), because the extractions are cached. An index of `apd` is about 20 MB on Standard and 15 MB on Fixed-size. | Building stays an explicit choice. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Number of indexes | At most one per preset, named after it. | Any number with free names: more to manage, and nothing a student needs. |
| What the gates use | The active index. | Always `default`: a student using another index would have to keep both up to date to write questions. |
| Saved citations | Valid by text, whichever index is active. | Valid by passage: when a file is edited while another index is active, two thirds of its untouched citations would read "changed" (1,155 of 1,752 on `apd`, 22 December). |
| Handle after a switch | From any passage that holds the whole text. The gate checks and stores the passage that was cited. | Only from an identical passage: agents would search again for 57% of `apd`'s citations. |
| How long a handle counts | As long as the file's outcome it was found under. | Delete handles when an outcome is written: every scan writes outcomes, so a cancelled run would leave agents nothing to cite. |
| Imported citations | Each is a row of its own, under a fresh key. | Keep the bundle's handle as the key: a bundle could then hold the place of a real passage. Recognise a citation by its content: two identical passages of one page would become one row, and the submission that cites both would fail. |
| Updating an index that isn't active | It scans the folders, and says when that leaves the active index behind. | Update both: more work than was asked for. |
| The search wait on Fixed-size | Rank 6 topics at a time. | Raise the limit of 5 s: every search beside a map check would get slower. Smaller windows: another chunker, to be measured again. |

## Presets

*`index-presets`.* A preset is a name, a title, a chunker and the chunker's settings, registered in RAG.

| Name | Title | Splits text |
| --- | --- | --- |
| `default` | Standard | By structure: headings, paragraphs, lists |
| `fixed` | Fixed-size | Into windows of 512 tokens that overlap by 64 |

- **Who knows the names.** Only RAG has the list. Core asks for it when a request names an index, refuses a name that isn't on it, and otherwise treats names as opaque. It knows only `default`, which a new course gets. Every request to RAG about one index names it and has no default for it. The cleanup names none. A search request names its index apart from its profile or search settings.
- **A new chunker changes RAG only.** A preset is registered with a factory that gets the tokenizer and the shared embedder. Only splitting a page may call the embedder. The app accepts extra presets, for tests.
- **A preset is offered to students only after both gate benchmarks pass on it.** RAG lists and accepts only offered presets, in requests and in bundles. An environment variable for benchmarks, read when Groundly starts, adds the others. A benchmark can also build an index with exact settings in RAG, under a name no preset has.
- **An index whose preset is no longer offered** still answers searches, page reads, lookups, both gates and export, and can be switched to and deleted. A run on it fails before its scan is recorded and names the preset. It never falls back to `default`.
- **Heading of a window.** `fixed` takes the heading path of the first block that ends after the window's start and isn't a heading itself, or the last heading's own if there is none. So a slide with a title and bullets has its title as heading.
- **Groups of 6.** The topic gate ranks 6 topics at a time instead of 8, on every index, so that another search waits at most 5 s.

**Settings.** Each index records its chunker, the chunker's settings and its version in its folder's `manifest.json`. An import records those of the preset the bundle names. An index that records none was built with structural, 512, 64, version 1. A setting that a record doesn't name has the value every index had before that setting existed.

**When a later Groundly changes what a preset means,** the index built before is outdated, and only its own next run rebuilds it:

- Until then it stays searchable, can be switched to, and answers lookups. This differs from an index of another schema or embedding model, which can't be searched.
- When its own run starts, RAG reports that it holds no file. All its files then count as waiting and are indexed again from the cached extractions. Files on an unplugged source wait until the source is connected.
- Neither preset changes its chunker, settings or version before `citations-by-text` has landed. A test pins them and names what has to exist first.

**Limits of `fixed`,** stated in the help of `--index` too: it keeps few of the headings of notes, so a map made from them is coarser, and, until `citations-by-text`, an edit to a file without pages marks most of its citations "changed".

## The course's index

*`index-presets`.* One definition serves statuses, counts, evidence, both gates, export, plain indexing and the CLI: the active index, else the recorded one, else `default`. An operation reads the name together with the state of the files and keeps it to its last check, also under the write lock of a gate.

- **Recorded.** An index job works on the index it was requested with, from start to end, and touches only that index's outcomes. Its scan records the index in the same transaction. While no index is active, this replaces any other recorded index and its outcomes, which are only failed or skipped files. A job that ends before its scan, or finds nothing to record, records no index. A scan that finds no file, and only marks files missing, has found nothing to record. An import that brings a file or a map with at least one topic records the index its bundle names.
- **Active.** A recorded index is active once the course holds an outcome `indexed` of it, at any revision, or any stored evidence. One test decides this where a first outcome is stored, at the end of an import and in the upgrade. No later build changes the active index. So stored evidence always means that there is an active index.
- **No index.** A course without a recorded index, or that isn't listed, reads as an empty list of indexes. The read creates no file.

**Which index a request takes.** With `--index`, the one named. Without it, the active index, else the one that an unfinished index job of the course names, else the recorded one, else `default`. From `index-switch` on, a queued job's index comes before a running one's. A retry keeps its job's index, and a job stored without one counts as `default`.

An **unfinished index job** is one that the running server holds as queued, running or cancelling. The job runner says so, not the states stored in `jobs.db`. Agent runs and imports don't count. Core reads these jobs before the course's index, under the course's admission and before a folder is linked.

## Building

| Command | Effect |
| --- | --- |
| `groundly index apd [folder]` | Updates the course's index, and only that one. So does "Read the folder again" on Material. |
| `groundly index apd [folder] --index fixed` | Builds or updates `fixed`. An active index stays active. |
| `groundly indexes apd` | Lists the course's indexes: name, title, which one is active, and how many files are searchable, waiting and failed. It starts no service. |
| `groundly indexes use apd fixed` | `index-switch`. Makes `fixed` active. |
| `groundly indexes delete apd fixed` | `index-switch`. Deletes it after asking. `-y` skips the question. |

- **Refusals come first.** `--index` with a name that isn't offered is refused, listing the offered ones. Core asks RAG for the list before it takes the course's admission. If RAG can't start, the request is refused with that cause. Nothing is linked, created or queued. A request without `--index` starts no service before its job runs.
- **One queued job.** A request joins the course's queued index job only if both name the same index. It then keeps that job's other parameters, such as the folders to copy. Otherwise it is refused and names the queued job and its index. A retry never joins one: beside a queued index job it is refused, as today. If that job is for another index, the refusal names the job and its index and says to retry once it finishes.
- The job runs as [5b1 describes](2026-12-22-v2-phase-5b1-current-files-design.md#scanning-and-indexing), for its own index. The scan belongs to the course, so files it finds changed become waiting in every other index too.
- **The cleanup** after a completed run removes the files that [5b1's cleanup](2026-12-22-v2-phase-5b1-current-files-design.md#scanning-and-indexing) removes from **every** index folder of the course, and spares the ones it spares. It never rebuilds an index. One with outdated settings loses only those files. One this Groundly can't search is deleted, so a search on it says that it isn't built. One that a newer Groundly wrote, or that belongs to another owner, is left alone with a warning.
- **The end of a job.** The CLI uses `ignored` for a file that a rule newly leaves out, where it said `missing`. After a cancelled or failed index job it says how many files still wait.

*`index-switch` adds, once a course can have two:*

- When the index just built isn't the active one, the CLI ends with "Standard still answers searches — run `groundly indexes use apd fixed` to use Fixed-size". When the index just built has no searchable file, the line is only "Standard still answers searches.", because a switch to it would be refused. If the active index has files waiting after the run, also after a cancelled or failed one, it says "Standard now has 3 files waiting — run `groundly index apd`".
- Job lines name an index that isn't `default`, in `groundly jobs` and in the page's list of jobs. Material names it in "Reading stopped early" when it isn't the [course's index](#the-courses-index).
- After a cancelled or failed index job, the count of files that still wait is that of the job's own index, and the line names the index.

## Switching and deleting

*`index-switch`.*

**Switching**

- Core first [looks up](#saved-citations) the citations that have no handle in the new index. RAG is asked even if there are none, because it alone knows whether it can search that index.
- Then, under the course's admission, it checks that the course is still the same one and that the index still has a searchable file, and switches in one transaction. An export holds the admission while it reads the index and the map, so a switch waits for that part. Copying the files comes after it and needs no wait. While an import of the course is queued or running, a switch is refused and names that job, before the lookup and again under the admission.
- It works while an index job or an agent run is under way, and when the index is behind. The reply says how many files wait.
- It is refused when the index doesn't exist, when it has no searchable file, and when RAG says that it can't search it. The last one names the command that builds it again. If that index's preset is no longer offered, the command is refused in turn and lists the offered ones. When the index is already the active one, the same checks run and nothing changes. If RAG can't be reached, or the lookup fails in any other way, the switch still happens, and those citations get their handles at the next completed run.
- A search or gate check already under way finishes on the index it started with, and what it stores is valid.

**Deleting**

- The active index can't be deleted: "Standard is active — switch to another index first". Neither can any index while the course has a queued or running job.
- The course's admission is held through all three steps. One transaction checks that the index isn't active and deletes its outcomes and handles. RAG then deletes its files. Last, its row goes.
- From the first step on, the index has nothing searchable, so a switch to it is refused. If RAG fails or the server stops, the index stays listed that way, and deleting it again finishes the work.
- The question says what is lost: "Delete the fixed-size index of apd? Building it again takes a new indexing run. The map, questions and tests stay." An index that doesn't exist is refused before the question.
- A search or gate check whose index is deleted meanwhile fails, says that the course's index changed and to try again, and stores nothing. It isn't repeated by itself.
- `groundly indexes` refuses a course that stands before `use` or `delete`. A course with one of these names is given with `--subject`.

Before RAG deletes the passages of removed files, one transaction drops their `indexed` outcomes in every index. So a file that comes back unchanged is waiting in an index that lost it, never searchable.

## Saved citations

*`citations-by-text`.* A citation keeps its immutable snapshot, as before. What changes is how Groundly tells whether it still holds.

| Its file | State | Link | Handle |
| --- | --- | --- | --- |
| wasn't found by the last scan | removed | no | no |
| is at the snapshot's revision, or at that of its confirmation | current | if the file is searchable in the active index | if one counts there |
| is at any other revision | changed | no | no |

Which index is active doesn't change the state. The link opens the page where the text was found. A test may draw a question while at least one of its citations is current.

### Handles

A handle belongs to a citation and an index. It is stored with the time at which the file's outcome in that index was written, and counts while the citation is current and the file is searchable there through that same outcome. No scan deletes handles. They go with their citation or their index. So an index rebuilt with other settings never answers with the handles of its earlier passages, although the files are unchanged.

A gate stores a passage under the passage's own handle and reuses the row that has it, as today, and records that handle for the index it used. Two identical passages stay two rows. The check stays that such a row still has the same source, path, revision, page and text.

The key of a stored citation is only a key. Nothing shows it to an agent or asks RAG for it.

### The lookup

It covers every citation without a handle that counts, of files searchable in the index. It runs at the end of each completed run, for that run's index, and before a switch, for the new one. It replaces today's revalidation by passage and import's check by handle.

It is one operation of RAG, for a course and for a staged import. A request names one file at one revision and at most 500 citations, each with its text, its page and whether it is current there. RAG answers from that revision only: for each the page and the passage behind the handle, or that the text isn't there.

**Core checks the answer.** Each passage must belong to that file, revision and page and hold the exact text. Otherwise Core stores nothing from the reply.

**Storing it.** The page is stored as a confirmation, only for a revision other than the snapshot's own. The handle is stored with it, or removed if no passage holds the text. Both happen in one transaction that takes the write lock before it reads, and only if the file is still searchable in that index through the outcome read before asking RAG. A citation that became current meanwhile keeps its page, and a handle from another page isn't stored. The answer names a citation by its key, never by its row id. When nothing is stored, the next completed run looks again.

A gate stores handles under the same condition. If the file was indexed again at the same revision meanwhile, the citation is stored without a handle. If the file changed, the gate refuses as today.

### Finding a text

It is matched exactly, character for character.

- With 100 characters or more, it may stand anywhere on a page.
- A shorter one must fill whole lines: only whitespace may stand between its first and last visible characters and the line breaks or page ends around them. It also counts where it is the whole text of a passage.
- A current citation keeps its page. Only that page is searched, and a short text for which neither holds may stand anywhere on it.
- For any other citation, its own page is tried first, then the others in order.

**The handle** is that of a passage whose place on the page covers a place where the text was accepted: an identical passage first, then the shortest, then the first.

**Rebuilding a page.** RAG puts a page together from its stored passages. Passages without a page number form one page.

- Every span names its passage's page. The spans cover the passage's text in order, each taking end minus start characters, with one line break between two of them.
- One more line break may stand before the first span, if that span starts a block that isn't the page's first, and one may stand after the last. A break that could be either counts as the one before.
- On a numbered page the blocks are 0, 1, 2 and so on, none missing, with one line break between them. In a file without page numbers they follow their position in the file: a block that starts where the text so far ends is joined directly, and one that starts one character later gets a line break.
- No character may be missing inside a block. At the end, every passage must read exactly what stands at its place.
- If anything doesn't fit, the page isn't rebuilt. Nothing is padded or sized to a number in a span, because an imported index can hold any number there. On such a page a text of 100 characters or more is searched inside each passage, a shorter one must be the whole text of a passage, and the handle comes from a passage the text was found in.

## The page and the agent

**MCP.** No tool is added and none takes an index. Agents always work on the active one, and `list_subjects` tells them nothing about indexes.

*`citations-by-text`:* the `topic` description and the `groundly-questions` skill say the same about a passage that has a `uri` but no handle: no single passage holds its text, so search for it and cite the hit that holds the part you use.

*`index-switch`:*

- **An agent's handle after a switch.** It may be unknown. The question gate then answers `unknown_passage`, or `index_incomplete` while files wait, as in 5b1. The details and the skill say that the course's index may have changed and to call `topic` again. The prompt of a page run that writes questions says the same about `index_incomplete`: call `topic` again, submit the question once more, and leave it out only if it is refused again. A handle never means a different passage in another index, because it is a digest of the file, revision, position, page and text.
- **Material:** once a second index exists, Files starts with a choice of index: each one's title, with its waiting files. Choosing one switches. After a refusal the earlier index is shown as chosen, the cause is announced and the focus stays. With a single index, nothing is shown, except while a refused switch is shown: the chosen index may have been deleted in the terminal, and the choice and the cause then stay until the student leaves Material. If the list can't be read, Material shows the cause and no choice. The list comes from `subject.db`, so showing it starts no service.
- Statuses, counts and search results follow the active index. An open search is asked again once when the active index changes, also when the page notices on focus that it was changed in the terminal. Reading the list for the first time isn't a change. No event is added.
- **Sidebar:** "12 files not read yet" when files are waiting in the course's index, after "Folder not connected" and before "No topic map yet", in the trouble tone.

**API.** `index-presets` adds the list of a course's indexes, from `subject.db`. The list of presets, from RAG, comes with the Later items 65 and 66, and only the CLI uses it. `index-switch` adds the switch, the deletion and a job's index. The write routes follow the existing rules for `Host`, `Origin` and JSON bodies.

## Bundles

*`index-presets`:*

- An export carries the course's index, and its manifest names the preset. A bundle without the index part names none, and its course has no index until its first job.
- An import accepts any preset this Groundly offers. Core checks only the form of the name, by the strict charset of a course's name, because it becomes a folder. RAG refuses a preset it doesn't offer, naming it and the offered ones, and gives the title, which is never taken from the bundle.
- Imported evidence records the index it arrived in.
- **No settings in the bundle.** One without them was built with its preset's first settings. The first change to what a preset means has to add them.

*`citations-by-text`:*

- The import's citation check becomes the lookup in the staged index: every citation that is current at its file's listed revision must be found on the page it names. The handles come from that lookup, never from the bundle.
- Every imported citation gets a fresh random key of the same form as a handle. The bundle's own only link its lines while it is loaded. So a passage that a gate accepts later is stored and shown exactly as the index gives it, whatever citations a bundle holds.
- An export always writes a confirmation with an empty handle, and an import ignores the value. The format number stays, and a bundle written by 9a still imports.
- The import is refused when such a text isn't on its page, and when Core refuses RAG's answer. The message shortens a long path.

## Storage

`subject.db` goes to the version after `main`'s twice, once in `index-presets` and once in `citations-by-text`, upgraded in place.

| Data | Change | Card |
| --- | --- | --- |
| Indexes of a course | New: name, title, time created, and which one is active. The database allows at most one active index, not at most one index. | `index-presets` |
| Confirmations | Hold only the revision and page where a citation's text was found. | `citations-by-text` |
| Citation handles | New: for each citation and index, the handle and the time of the outcome it was found under. | `citations-by-text` |

- **The first upgrade** gives every existing `subject.db` the index `default`, titled Standard. The test above decides whether it is active. It needs no service.
- **The second** files the handles shown today under the course's index: for each citation the one at its file's present revision, where the file's outcome is `indexed` at that revision. It leaves the keys of stored citations alone.
- `index_outcomes` gets no foreign key to the table of indexes. Grounding reads that table to know the course's index, and never writes it. A gate's last check keeps the name the gate started with.
- A job keeps its index among its stored parameters, so `jobs.db` doesn't change.
- An index's folder stays `representations/<name>/`. `index.db` keeps its schema, so nothing is embedded again.
- `evidence` keeps recording the index its snapshot came from, as a name only. Deleting that index doesn't touch the snapshot.

## What holds between the cards

**Until `citations-by-text`**

- A citation becomes current again after an edit only where an identical passage exists. In source code that is almost never, on either preset. In notes it is the rule on `default` and never on `fixed`. Questions that cite only such passages aren't drawn. No changed text ever reads as current, and one completed run after the card lands repairs these citations without another edit.
- Import asks for each current citation's own passage with the same text on the same page, for either preset. An export leaves out a confirmation without a handle.
- A bundle can block a passage from being cited ([#77](https://github.com/paulhondola/groundly/issues/77)). The gate then refuses the submission and stores nothing.

**Until `index-switch`**

- A course has at most one index. `--index` and the retry of an index job are refused while another index is active or an unfinished index job names another one. The cause names the course's index and says that a second one isn't supported yet. `--index` with the course's own index works like plain indexing.
- A first `--index fixed` that is cancelled after its scan was recorded and before a file was indexed leaves the choice open: a plain run continues `fixed`, and `--index default` is accepted. Cancelled earlier, it records no index, so on a new course a plain run builds `default`.
- The page doesn't say which index a course has. `groundly indexes` does.

## Acceptance: Must

**Indexes**

1. `index-switch`: On a course with a map, questions and a test, `fixed` is built from the cached extractions alone, with no extraction started. Until the switch, searches and handles are unchanged. After it, every passage returned comes from `fixed`. After switching back, search results and handles are what they were, and the map, questions and test history haven't changed.
2. `index-presets`: Plain indexing and "Read the folder again" update the course's own index, for either preset. `groundly index apd ~/labs --index fixed`, followed at once by `groundly index apd`, builds only `fixed`. No order of requests, cancels, retries and imports leaves a course with two indexes.
3. `index-presets`: The first index becomes active with its first indexed file, for either preset. A scan of `default`, then of `fixed`, then of `default` again, each without a file read, leaves `default` as the course's index. When every file fails, they read as failed with their cause, not as waiting. A job that stops before its scan is recorded, or finds nothing to record, leaves no index.
4. `index-switch`: Refused with their cause, changing nothing: a switch to an index that is missing or has nothing searchable, deleting the active index, and deleting while the course has a queued or running job. A deletion that stops after any of its steps leaves an index nobody can switch to, and repeating it finishes the work. When a switch and a deletion of the same index race, one of them is refused. No job starts between a deletion's check and its end. After a deletion, the index and its folder are gone, and the map, the questions, the test history and every citation, also one saved from the deleted index, are unchanged.
5. `index-switch`: A switch while a search, a gate check and an index job are under way: each finishes on the index it started with, and nothing stored mixes two indexes. A switch while an export reads the index and the map waits for that part, and one during a replacing import is refused. The bundle holds one index, and nothing is written to the course that is being replaced.
6. `index-presets`: After a completed run, no index folder of the course holds text of a file that 5b1's cleanup removes, tested in RAG with two folders. The cleanup rebuilds no index. One this Groundly can't search is deleted, and a search on it says that it isn't built. One written by a newer Groundly, or that belongs to another owner, is left alone, with a warning.
7. `index-presets`: An index whose recorded settings differ from its preset's still answers searches, page reads, headings and both gates. Its next run rebuilds it without extracting anything again. An index that records no settings isn't rebuilt. A test pins the chunker, settings and version of both presets.

**Citations**

8. `citations-by-text`: After a completed run, for either preset, a citation whose exact text is in its file is current, with the page where the text is. It has a handle exactly when one passage of the index holds the text where it was found on that page: an identical one first, then the shortest, then the first. A citation that was already current keeps its page.
9. `citations-by-text`: After an edit and a completed run, citations whose text survives become current again, and those whose text changed read "changed". A short text that survives only inside a longer line reads "changed", unless it is the whole text of a passage. A short passage from the middle of a line stays current after an edit elsewhere in its file, if the new index holds a passage with exactly that text. A notes file of one short line that gets a second line keeps its citation current.
10. `index-switch`: A citation confirmed through one index stays valid after switching to one that is behind, without a handle or link there, and its question can still be drawn.
11. `citations-by-text`: A question citing a handle that came from a containing passage passes the gate, and the stored snapshot is the cited passage. Two citations held by one passage both show its handle.
12. `citations-by-text`: An index with spans that don't fit its passages answers lookups without an error or a false match: a span that ends at 2^63−1, spans with a gap, a missing block, and a passage that doesn't read what stands at its place. A window of `fixed` with a line break outside its spans at both ends counts as fitting. For the chunker of every preset, a rebuilt page equals its extracted text. In a text file of more than 1,000,000 characters, a text is found also after an edit moves it across the edge between two parts. A file with more than 500 citations gets an answer for each.
13. `citations-by-text`: On `apd`, the share of Standard passages with a handle in `fixed` is at least 97%, and all are found by text. The second index is built in RAG by the benchmark.

**Gates and benchmarks**

14. `index-presets`: Both gate benchmarks take a preset and pass their existing limits on `default` and on `fixed`. They run on the final chunker, after the last update from `main` that changes code they run, and before the commit that offers `fixed`. If such an update comes after the offer, the offer is withdrawn until they pass again. If a limit fails, no limit is changed, `fixed` stays for benchmarks only, and the delivery stops and tells Paul. `docs/v2/baseline.md` gets the counts per course, and the raw results of items 14 and 15 are copied to `bench/results` of the main checkout.
15. `index-presets`: The 50 APD queries run on both presets, each in a home of its own. `docs/v2/baseline.md` gets the retrieval scores, build time and size of each, with the settings read from the index's own manifest, the models and the hardware. Build times are compared only between equal cache states. `default`'s order of results hasn't changed.

**Bundles**

16. `index-presets`: A course built with `fixed`, with a map and questions, survives an export and an import, as a new course and in place of a `default` one. The imported index is `fixed` and active, the citations are current, both gates work, and imported evidence records `fixed`. After an import without materials, `groundly index` leaves search answering. An imported course with a map whose index lists no file has that index active. A bundle without the index part gives a course without an index, which can then be built with `--index fixed`.
17. `citations-by-text`: A bundle is refused, with nothing placed, when the text of a current citation isn't on the page it names, and when Core refuses RAG's answer. The message shortens a long path. A bundle written by 9a imports, with its confirmations.

**Extension**

18. `index-presets`: A test registers a third chunker, which calls the shared embedder, as a preset in RAG. It builds its index through Core by name and searches it. No file outside RAG and the tests names it.
19. `index-presets`: The commit that registers `fixed`, after the registry and the heading rule, touches only RAG and tests. `docs/v2/baseline.md` records its diff beside the lines the chunker itself took in 5a (`22348579`), with tests and benchmarks counted apart.

**Upgrade, page and hosts**

20. `index-presets`: A `subject.db` of each earlier version, the present one included, upgrades in place, with its map, questions, citations and handles reading back equal. Each has the index `default`. It is active where a file was indexed or evidence is stored, also in a course with evidence and no outcome. A failed upgrade leaves the old file usable.
21. `index-switch`: Browser tests: no choice with one index, the choice with two, and a switch that updates statuses and counts and asks an open search again exactly once. The same happens for a switch made in the terminal once the page has focus again. After a refused switch the earlier index is shown as chosen, the cause is announced and the focus stays on the control. The choice works by keyboard, and Material works at 375 px. Opening the page starts no service.
22. `index-presets`: The OpenAPI document, the types and the client match, and the committed page build doesn't change. The MCP tools and their inputs are unchanged, and `list_subjects` gives agents no index data.

**`index-presets`, added with the split**

24. `index-presets`: `--index` with a preset that isn't offered is refused and lists the offered ones. When RAG can't start, it is refused with that cause. Neither links a folder, creates a course or queues a job. A request without `--index` starts no service before its job runs. With the benchmark variable set, a preset that isn't offered can be built.
25. `index-presets`: `--index` and a retry that name another index are refused while a job for the course's index is queued, running or cancelling, also beside a working agent run, and once that index is active. Nothing is linked or queued, and the cause is the one [above](#what-holds-between-the-cards).
26. `index-presets`: A job keeps the index it was requested with. A queued `fixed` job that a `--copy` request joins keeps its index and the folder to copy, and a retry works on the same index. A stored job without an index counts as `default`.
27. `index-presets`: On a course that has only `fixed`, search, page reads, headings, counts, both gates, the check of saved citations after a run, and export all use `fixed`, and stored evidence records it. Evidence uses only an outcome at the file's present revision. The gates' rule for a file's state exists once, and a file that was waiting and fails during a gate's search still counts as before.
28. `index-presets`: With `fixed`, the passage of a slide with a title and bullets has the title as its heading, in the outline and on a search hit. A window that starts inside a paragraph has that paragraph's heading, also when another section follows in the window. This comes in a commit before the one that registers `fixed`.
29. `index-presets`: The topic gate ranks 6 topics at a time, in a commit before the one that registers `fixed`. On `default`, both gate benchmarks give every topic and question the decision they gave with 8.
30. `index-presets`: When an index's preset is no longer offered, search, page reads, both gates and export keep working on it. A run fails before its scan is recorded and names the preset.
31. `index-presets`: `groundly indexes <course>` lists the course's index with its name, title, whether it is active, and how many files are searchable, waiting and failed. It starts no service. For a course without an index it says so and creates no file.
32. `index-presets`: Refused, with nothing placed: a bundle that names a preset this Groundly doesn't offer, naming it and the offered ones, and one whose preset name has no valid form.
33. `index-presets`: The help of `--index` states both [limits of `fixed`](#presets).
34. `index-presets`: `ignored` is its own word in a job's output and summary, and `README.md` says so.
35. `index-presets`: After a cancelled or failed index job, the CLI says how many files still wait, if any do.
36. `index-presets`: In a temporary home, the real Claude maps `apd` built with `fixed`, from the materials in `bench/reference`. The gate accepts the map, and its topics cover the notes as well as the slides. What the missing headings cost it is recorded in `docs/v2/baseline.md`, whatever it is.
37. `index-presets`: `.claude/rules/architecture.md` lets grounding read the table of indexes, which the storage ownership test covers, and names this card where it says 5b2. So does the line on offered presets in `.claude/rules/grounding-and-privacy.md`.

**`citations-by-text`, added with the split**

38. `citations-by-text`: After an index was rebuilt with other settings at the same file revisions, no citation has a handle of an earlier passage. One whose whole text a new passage holds has that passage's handle, and the course's bundle imports.
39. `citations-by-text`: Citations that read "changed" although their text is in the file are current after one completed run without another edit.
40. `citations-by-text`: A cancelled or failed run over unchanged files, also with `--copy`, leaves every handle as it was. An answer that arrives after the file was indexed again, changed or removed stores nothing. A gate whose file is indexed again at the same revision meanwhile stores its citation without a handle.
41. `citations-by-text`: Core refuses an answer that names a passage of another file, revision or page, or one that doesn't hold the citation's text, and stores nothing from it. Asked about a revision its index doesn't hold, RAG finds none of the texts, also when the revision it holds has them.
42. `citations-by-text`: A course whose files were edited since its map was made survives an export and an import, and so does an export of the imported course. Every citation that was current is current, also one without a handle, and one with a short text from the middle of a line. The bundle carries no handle for a confirmation. After the import, `topic` gives handles that the question gate accepts.
43. `citations-by-text`: A bundle whose citations reuse handles of the course's real passages imports. A map and a question then accept those passages, and each is stored and shown exactly as the index gives it, in every field, also when the file is added only later. After an edit that changes their text, they read "changed". A topic and a question that cite two identical passages of one page are stored.
44. `citations-by-text`: A `subject.db` of each earlier version, the one from `index-presets` included, upgrades in place. Map, questions, citations and the handles shown before the upgrade read back equal. Each handle belongs to the course's index, also when that is `fixed`. After an upgrade between an undone edit's scan and the next completed run, no citation has a handle the index doesn't hold, also when the edit is made again and a run completes. A failed upgrade leaves the old file usable.
45. `citations-by-text`: The `topic` description and the `groundly-questions` skill say [the same](#the-page-and-the-agent) about a passage without a handle. The MCP tools and their inputs are unchanged. The OpenAPI document, the types, the client and the committed page build match.
46. `citations-by-text`: The three cleanups that Phase 7 left: the leaf rule and the pattern of a handle each exist once, and evidence is worked out without a placeholder for a file's state.
47. `citations-by-text`: The help of `--index` says what an edit costs from then on: a citation reads "changed" when its own window was edited. `.claude/rules/grounding-and-privacy.md` says that a changed source's evidence holds when its exact text is in the new revision, and that import checks the text of every current citation in the bundled index.

**`index-switch`, added with the split**

48. `index-switch`: With two indexes, plain indexing updates only the active one. The other then reports the changed files as waiting, and none of their old text is returned after switching to it.
49. `index-switch`: A second build that succeeds, fails or is cancelled never changes the active index, also when the active one has nothing searchable.
50. `index-switch`: The refusal of a second index is gone, for `--index` and for a retry. While an index job of the course is queued, a request or a retry for another index is refused and names that job and its index. The same goes for "Read the folder again" after a switch.
51. `index-switch`: A switch to an index that RAG can't search is refused, also on a course without citations, and names the command that builds it again. When RAG can't be reached, or the lookup fails in any other way, the switch happens, and citations without a handle get theirs at the next completed run. An index whose preset is no longer offered can be switched to and deleted.
52. `index-switch`: A search or gate check whose index is deleted meanwhile, at any step of the deletion, fails, says that the course's index changed and to try again, and stores nothing. It never says to index the course and never returns an empty result.
53. `index-switch`: With two indexes built through Core, a completed run of one leaves no text of a removed file in either. When that file comes back unchanged and only one index is updated, it counts as waiting in the other. An edit that is undone after the other index was run leaves its citations current, with a handle.
54. `index-switch`: A completed run of another index leaves an index with outdated settings searchable. It can be switched to, and it answers lookups.
55. `index-switch`: After a switch, a citation whose text is in the file is current, with the page it is on. It has a handle exactly when one passage of the active index holds the text there. Two lookups at once, one per index, leave a citation's page and handles in agreement.
56. `index-switch`: An agent that cites a handle it read before a switch gets `unknown_passage`, or `index_incomplete` while files wait. The detail and the `groundly-questions` skill say that the course's index may have changed and to call `topic` again.
57. `index-switch`: A course with `fixed` active and citations saved from `default` survives an export and an import: the imported index is active, the citations are current, and both gates work.
58. `index-switch`: The test of the third chunker also builds its index beside `default` and switches to it. No file outside RAG and the tests names it.
59. `index-switch`: `groundly indexes delete apd fixed` asks first, names the index, and says what is lost and what stays. An unknown index is refused before the question, and `-y` skips it. `groundly indexes passc delete apd fixed -y` is refused and deletes nothing. A course called `use` or `delete` is named with `--subject`.
60. `index-switch`: The sidebar shows "12 files not read yet" under its condition, after "Folder not connected" and before "No topic map yet".
61. `index-switch`: Job lines name an index that isn't `default`, in `groundly jobs` and in the page's list of jobs, and Material names it in "Reading stopped early" when it isn't the course's index.
62. `index-switch`: `groundly index` ends with the line on the active index when it built another one, and with the line on waiting files when the active index has some after that run, also a cancelled or failed one. When the index built has no searchable file, the first line names no command. After a cancelled or failed index job, the count of files that still wait is that of the job's own index, and the line names the index.
63. `index-switch`: The OpenAPI document, the types, the client and the committed page build match. The MCP tools and their inputs are unchanged. The switch and the deletion refuse a foreign `Host`, a foreign `Origin` and a body that isn't JSON, and change nothing.
64. `index-switch`: In a temporary home, with `apd` from `bench/reference`: map the course under `default`, build `fixed`, switch on the page, have the real Claude write questions on a topic mapped before the switch, then switch back. The questions are stored, their citations are current, and the map, tests and handles are as before.

## Acceptance: Later

These go into the card's `later` issue when its PR opens.

65. `index-presets`: The size of each index in `groundly indexes <course>`, and the list of offered presets in `groundly indexes` without a course. Until then the list has no size, the command without a course asks for one, and the refusal of an unknown `--index` lists the names.
66. `index-switch`: The presets that could still be built, in `groundly indexes <course>`. Until then the refusal of an unknown `--index` lists them.

## Acceptance: Paul

23. `index-switch`: Whether the choice of index on Material reads well and makes clear what a switch does. *Judgment.* An agent checks everything around it that can be observed: the layout, the keyboard, a refused switch and the counts.

Agents run everything else, one benchmark at a time with nothing else using the GPU. The course material is in the main checkout, and no check uses the student's own data.

## Risks accepted

- An index that isn't active falls behind until it is updated by name.
- 1.7% of `apd`'s Standard passages have no handle in `fixed`, and 21.4% the other way round. After an edit to source code it is most of those whose text survives, on either preset. Agents search for those. Every switch looks them up again, which starts the RAG service if it isn't running.
- A map check takes longer on `fixed`, because its passages are longer. On the test Mac it took 0.45 s per topic of `apd`, against 0.36 s on `default`. So a map of more than about 130 topics can take longer than the 60 s that some agents allow. On `default` one of 150 takes 53 to 64 s, going by the runs of 25 and 17 December. The setup that Groundly prints avoids that limit for Claude Code and Codex.
- `fixed` keeps few headings of notes, so a map made from them is coarser.
- The reranker reads the end of a full window less well than its start, so on long prose the topic gate may refuse a topic whose text stands at the end of a window. `passc` is mostly slides, and `apd` holds slides, short notes and source code, so neither shows it.
- A text that is repeated elsewhere in its file keeps a citation valid after its own page is deleted: 6.5% of `apd`'s Standard passages on files with pages (22 December).
- **The same file read differently.** A citation counts as valid at the revision it was taken at. If a Groundly update changes how files are read, its text may be missing from an index built afterwards. It then has no handle, and import refuses that course's export. `engine-choice` has to settle what valid means then.
- A passage that a gate accepts after an import can be stored a second time, beside the imported one. A Groundly from before `citations-by-text` refuses the export of an imported course, and one that holds a confirmation. None was released.
- A course imported before `citations-by-text` keeps its rows, and with them what #77 describes. Importing the bundle again removes it.
- A run is interrupted while a file is being stored, the edit is undone, and only the other index is run. The first index then counts the file as searchable although it holds the other revision. Its next run repairs this.
- Changing what a preset means costs a rebuild, and files on an unplugged source stay out of search until it is connected. A course imported without its files has to be imported again.
- After a build of an index that isn't active, the sidebar can say that files couldn't be read although Material, which follows the active index, doesn't list them. Item 16 of [8d](2026-12-22-v2-phase-8d-new-page-design.md) doesn't hold there.
- With two windows of the page side by side, the second shows the old index until it gets focus.
- The measurements are from one machine and two courses.

## Left for later, by name

- `granite-engine`: making the extraction step replaceable, and letting the model check before a job name the index, in commits of their own before the first new engine, so each engine's cost can be counted alone.
- `engine-choice`: what valid means when two engines read a file differently. If that changes Core, it is counted against the extension claim.
- When a preset's meaning first changes: a bundle has to say which settings built its index.
- `bundle-fixes`: a length limit for an imported heading, and the uncut path in the bundle reader's own refusal.

## Left to the builder

- Names of tables, columns, routes, messages, functions and the benchmark variable, within the module rules.
- Whether the lookup and the page read share the code that rebuilds a page.
- The control used on Material, as long as it has a label and works by keyboard. Bind it to the pending choice first and to the active index otherwise, because the pattern in Settings doesn't reset itself after a refusal.
- A new request field gets no default other than null in the OpenAPI document, so that the page's empty request still compiles.
