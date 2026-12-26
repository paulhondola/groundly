# Groundly v2 Phase 9a — Bundles: export, import and managed copies

**Design approved · 21 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 7](2026-12-18-v2-phase-7-tests-and-mastery-design.md) · [v1 sharing](../../v1/use-cases/sharing.md) · [Parity matrix](../../v2/parity.md)

## Intent and scope

A student turns an indexed subject into one file, a bundle, and another Groundly turns that file back into a subject that searches at once, with its map and questions. One student indexes; the course imports. A subject can also keep its own copy of a folder's files instead of linking the folder.

Phase 9 is split into four separately delivered phases. This is the first.

| Phase | Contents | Beside Phase 8 |
| --- | --- | --- |
| **9a** | Export, import, `index --copy`, the bundle reader and writer | Yes |
| 9b | Backup and restore on the same reader and writer, the `progress` part, `groundly config`, the Share dialog and every page control for 9a and 9b | Yes, after 9a |
| 9c | Tailscale socket, pairing, `remote.db`, devices popover, request-body limit, security review | No: it gates Phase 8's routes |
| 9d | Activity log, trace view, header status pill | No: the pill shows runs |

| In 9a | Not in 9a |
| --- | --- |
| `groundly export`, `groundly import`, `groundly index --copy` | Any change to the page's source or its committed build. Only the generated OpenAPI document and types under `apps/web` are regenerated. |
| The bundle format and its parts | The `progress` part, backup, restore: 9b |
| Two export routes and two import routes | Adding a part to a subject that exists (a merge) |
| Managed copies under `materials/` | Re-embedding a bundle built on another embedding pin |
| Jobs of kind `import`, and job parameters | Reading a v1 bundle |

9a runs before 5b, which changes the order in the architecture spec. A bundle carries the one representation that serves search and names it, so 5b can add selection without a new format.

## What was checked first

| Doubt | Result | Consequence |
| --- | --- | --- |
| Do passages, vectors and sparse weights survive being written to data files and rebuilt through RAG's own writer? | Yes. On a copy of `apd` (2,187 passages, 201 files, Apple M1 Pro): every handle identical and in order, vectors byte-identical, and the top 20 of the dense, sparse and BM25 channels identical for 20 of 20 queries. | The bundle holds data, and import builds the index. |
| Is that fast enough? | `apd`: 0.7 s out, 1.6 s in, 14.5 MB of data. Synthetic 30,000 passages: 13 s out, 51 s in, 243 MB before compression. | Import is a job with progress. No faster path is built. |
| Does a handle depend on the subject's name? | No: source, path, revision, order in the file, page and text. | `--as` keeps every citation valid. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| What a bundle holds | Data files, inserted through Groundly's own writers. Groundly never opens a database it didn't write, and RAG never loads `vec0` over a stranger's tables. An index schema change (8 so far) leaves old bundles importable. | Copies of `subject.db` and `index.db`, shape-checked and adopted, as v1 did: least code, but every schema change orphans the bundles in circulation. |
| Whether the index travels | Yes. Search works right after import, with no extraction and no model. | Materials only, indexed again on import: minutes to hours per student. |
| How content is chosen | Parts, with one option. Each part rests on another, so every bundle is consistent. | One flag per exclusion: no rule says which combinations make sense. |
| Where test history may travel | Never in an export. 9b's backup adds a `progress` part through the same code. The protection is the verb, which the code enforces. | `export --parts progress`: uniform, but sending test history to a classmate becomes a default away. |
| The gates and imported content | Import checks structure and citations and runs no gate. | Running both gates on import: loads the models every time, and the topic gate re-chooses sources, so a map admitted on one machine could be refused on another. |
| Import as a job | A job of kind `import` in the index lane: progress, cancellation, crash handling and the subject's admission already exist there. | A request with its own state: a second exception to "long work runs as jobs", and nothing shows it on the page. |
| Export as a request | A streamed `GET`. It reads; nothing is left half-done if it stops. | A job: needs a place to keep finished bundles and a rule for deleting them. |
| Where a managed copy is made | Inside the index job that follows, from a folder the job remembers. | Inside the request: gigabytes copied with no progress and a client timeout. |

## The bundle

A bundle is a zip named `<subject>.groundly`. Format 1:

```text
bundle.json
materials/<source>/<relative-path>
index/passages.jsonl
index/vectors.f32
map/topics.jsonl
map/evidence.jsonl
questions/questions.jsonl
questions/evidence.jsonl
```

`bundle.json` holds:

- the format number, the Groundly version and the time it was written
- the subject's name and title
- the parts present
- **the file list**: the source, relative path, sha256, size and pages of every material that is indexed and that the last scan found
- with `index`: the embedding pin (model, revision, dimensions) and the representation's id and kind
- for every other entry in the zip, its sha256 and size
- the number of passages, topics and questions

### Parts

| Part | Holds | Rests on |
| --- | --- | --- |
| *(always)* | The file list | nothing |
| `materials` | The listed files, byte for byte | the file list |
| `index` | One line per passage in file order: its file, page, heading path, text, ranking text, source spans, token count and sparse weights. `vectors.f32` holds each passage's 1024 little-endian float32 values in the same order. | the file list |
| `map` | Topics with their ids, parents, positions, titles and summaries; the evidence they cite, with its confirmations; the highest topic id ever given | `index` |
| `questions` | Questions with their ids, topics, kinds, stems, code, options, keys and reference answers; the evidence only they cite; the highest question id ever given | `map` |

- `--parts` takes a comma-separated list and defaults to `materials,index,map,questions`. A part named without the one it rests on is refused, naming it.
- Ids travel, and so does the highest id ever given, because ids are never reused and 9b's `progress` part refers to them.
- Failed and skipped materials are in no part, and neither is a file the last scan no longer found. From 5b1 a file waiting to be indexed isn't either. Evidence that cites such a file travels, and reads as removed after the import.
- A bundle never holds `progress.db`, `remote.db`, `activity.db`, `jobs.db`, `traces.db`, an extraction cache, staging, an absolute path or a source's folder.

## Structure

A new module, `modules/sharing`, with the usual layers. Its package exports only messages, results, errors and domain values. Its domain owns the format: parts and what they rest on, the manifest, the limits and the path rules.

**What it needs from outside**, as its own narrow ports:

| Port | Gives | Implemented by |
| --- | --- | --- |
| Subject files | A subject's manifest, sources and indexed materials; writing a staged subject's manifest, sources and material rows; moving a staged subject into place | `subjects` |
| Map data | Reading topics, questions and evidence as rows in one consistent read; writing them into a staged `subject.db`, after the structural checks | `grounding` |
| Passages | Writing a representation's passages and vectors to a folder; building a staged index from such a folder; the passages for given handles | RAG, through `infra/rag.py` |
| Admissions | The subject's admission and its active job | `jobs` |

- Each owner reads and writes its own rows. `sharing` holds no SQL and never opens `subject.db`, `index.db` or `progress.db`.
- `grounding` runs the same structural checks its gates run first, by the same code. It runs no retrieval.
- RAG gains two operations in the worker contract, and a passage lookup that reads a staged index. All three take folders under `transfers/` and refuse any other path or a link. Core validates what they return.
- Nothing in 9a loads a model. RAG starts on demand for an export or import with the `index` part.

Staging lives in `~/.groundly/transfers/`, a folder of Core's own: one subfolder per import job and per export. It is apart from RAG's `staging/`, which RAG reaps itself. Core removes what a stopped server left there at the next start. It is never exported.

## Export

`GET /api/subjects/{subject}/export/info?parts=` returns the bundle's file name, the parts with their sizes and counts, and the sentence the CLI prints: "this bundle contains everything indexed in apd, including its topic map and its questions with their answers", shortened to the parts chosen.

`GET /api/subjects/{subject}/export?parts=` returns the bundle.

1. **Admission.** Holding the subject's admission, export is refused while the subject has a queued or running job, naming it.
2. **Freshness.** With `index` chosen, every file in the list must be held by the index at the revision `subject.db` records. Otherwise export is refused: "3 files changed since they were indexed — run `groundly index apd`", naming up to 10. From [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) it says "the index no longer holds 3 files of apd", because a change a scan recorded is left out of the list and reported, not refused. Without `index`, RAG is not started and this check is skipped: the materials step compares each file's digest.
3. **Data.** `grounding` and RAG write their rows into staging, each from one consistent read. RAG writes the passages of the listed files only. The manifest must pass the checks import applies: a subject with a file name those refuse, such as one with a backslash or two that differ only in case, is refused, naming the files. The admission is released.
4. **Materials**, when chosen. Each file is copied into the bundle while its sha256 is computed. A file that is missing, on an unplugged source, or no longer the listed revision refuses the export, naming up to 10, each with its cause, and pointing to `groundly index` or to `--parts` without `materials`.
5. **Reply.** The bundle is complete in staging before the first byte is sent, so a refusal is always a status and a cause. The staged file is deleted after the reply.

Unknown subject: `404`. Busy, stale, or no usable index for a chosen `index` part: `409`. A malformed `parts`: `422`.

`groundly export <subject> [--to PATH] [--parts LIST] [-y]` prints the sentence and the parts with their sizes, writes to `PATH` or `./<subject>.groundly` under a temporary name, then renames it. A `PATH` that is a folder gets the bundle inside it. An existing file is replaced only after a yes; `-y` skips the question. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), a file that appears there while the bundle is written is left alone and the export fails, and a `PATH` that ends in a slash always names a folder.

## Import

`POST /api/import/info` with `{path, name?}` reads only the manifest. It returns the bundle's subject, title, parts, counts, time and version, the target name, and whether that subject exists and with how many questions. The CLI prints it and asks its question from it, so the CLI never opens a bundle.

`POST /api/import` with `{path, name?, replace?}`, where `path` is an absolute path on this computer. Nothing is uploaded.

**At the request:**

1. The file exists, is a zip and holds a `bundle.json` that passes the manifest checks below. Only the manifest is read.
2. The target name is `name`, or the bundle's own.
3. If the subject exists and `replace` is false, the request is refused: "apd already exists — import it under another name with `--as`, or replace it with `--replace`". A folder left at that name without a manifest refuses it too, as it refuses a link. A target that differs from an existing subject only in case, and is not itself a subject, is refused even with `replace`, at the request, in the job and at placing, on every disk.
4. If the subject has a queued or running job, the request is refused, naming it.
5. A job of kind `import` is queued for the target name. The reply is `202` with the job.

**In the job.** It holds the subject's admission while it checks again and while it places, so a gate commit or a test never lands between the two renames:

1. The manifest is checked again, and so is step 3, because the request and the job are apart in time.
2. **Extraction** into staging, entry by entry. Each entry is read up to its declared size, and its size and sha256 must match the manifest. Materials are checked against the file list.
3. **Manifest and sources.** The staged subject gets the target name, the bundle's title, a creation time of now, and a note that it was imported, with the bundle's time and version. Every source is recorded as `copied`.
4. **Map and questions.** `grounding` writes them into a staged `subject.db`. Their numbers must be the manifest's.
5. **Index.** RAG builds the staged representation from the passage files, one file at a time, through the writer indexing uses. It computes every handle itself. The number of passages must be the manifest's. `subjects` then writes the material rows from the file list, each indexed, with the passages RAG counted.
6. **Citations.** For every evidence row whose revision is the listed one, Core asks RAG for the passage with that handle in the staged index. It must exist with the same text, on the same page, in the same file at the same revision.
7. **Placing.** The staged folder is renamed to the subject's folder. With `replace`, the existing subject is first moved aside, and is put back if the rename fails. Then it is deleted; if that deletion fails, the import still succeeded and the next start finishes it. If the server stops between the two renames, the next start puts it back. If the put-back fails too, the old subject stays under `transfers/`: the next start puts it back, or keeps it there when another subject was made at its name meanwhile, and removing that subject does not delete it. Once placing has begun it runs to its end, even when the server is stopping. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), a stop cuts it as a crash does, and the next start leaves the old subject or the new one, whole.

- An imported subject has no `progress.db`. Its new creation time is a new bank marker, so a test drawn from a replaced subject is refused as in Phase 7.
- Any failed check fails the job with its cause. Nothing is placed and an existing subject is untouched. A failure of the file system or of a database is reported by its kind, never with a name or text from the bundle. The one exception: when a replaced subject can't be put back (step 7), the job says it is set aside, names the kind of failure, and says to run `groundly stop`, then `groundly start` before importing or indexing at that name again.
- A cancel is noticed between entries during extraction and before each later step. Nothing is placed.
- A server stopped before placing begins places nothing. One stopped during placing finishes it; the job still reads interrupted, and a retry is then refused because the subject exists. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), it is cut instead, and a retry is refused only when the new subject is in place.
- A retry is a new job from the same path. It is refused while the subject exists; for a job with `replace` the refusal names `groundly import <file> --replace`, which asks first. With no subject there, it imports.
- The job records one item per file of the file list once the index is built: indexed, with its pages and passages. For a bundle without `index`, each is recorded as skipped.
- A bundle without `index` places no material rows. Import ends: "run `groundly index apd` to index its 12 files".
- A bundle without `materials` creates no `materials/` folder. Its sources read as unavailable, exactly like an unplugged folder: search, the map and tests work, a citation has no link, and both gates accept its passages.

`groundly import <file> [--as NAME] [--replace] [-y]` sends the request and follows the job like `groundly index`. `--replace` asks first, naming what is deleted: "replace apd? Its 42 questions, its test history and any copied files on this computer are deleted". `-y` skips the question. The request names the subject the question named, not the bundle read again, and asks for a replace only if that subject existed, so a bundle that changes meanwhile cannot replace another one.

### The checks

**The manifest.** A known format; a bundle from Groundly 1 is refused by name: "made by Groundly 1 — index its files again instead". Known parts, each with the one it rests on. A part this Groundly does not know is refused by name. A valid subject name and valid source names. Every path relative, in POSIX form, with no empty, `.` or `..` segment, no NUL and no backslash, and none twice. No hidden segment, no folder the scan ignores, no segment longer than 255 bytes, no path of more than 64 segments, and no path that is both a file and a folder of another, compared without regard to case or Unicode form. A title of 1 to 200 characters, or none. With `index`, the representation `default` of kind `classic-rag`, the only one this Groundly serves; 5b widens this. The time is an ISO-8601 time, and the version, the pin and the representation are short strings of at most 100 characters without control characters. `bundle.json` is read up to 64 MiB.

**The embedding pin**, with `index`, is checked in the job by RAG, which alone knows it: "built with bge-m3 at revision X; this Groundly uses revision Y".

**The zip.** Every entry is named by the manifest and every manifest entry is in the zip. No links, no duplicates, no encrypted entries, nothing outside the part folders. At most 100,000 entries and a directory of at most 64 MiB, both read from the zip's end record before the directory is loaded. The declared sizes must fit the free space with 1 GB to spare. Extraction never follows a link and never writes outside staging.

**The data.** Every line is one JSON object of the expected shape; a value of the wrong type refuses the bundle, and so does a line longer than 4 MiB. Two material paths that differ only in case or Unicode form, their source names included, refuse it too, because they would be one file on macOS. So do two source names that differ only in case, and a page count below 1 or above 1,000,000.

| Rows | Checks |
| --- | --- |
| Passages | A file in the list, at its revision; a page of at least 1 or none; text that isn't empty; 1024 finite vector values; valid sparse weights. At most 200,000 passages and 100,000 characters per text. |
| Topics | None is accepted: a subject may be unmapped. Otherwise the topic gate's structural checks: at most 150, two levels, title and summary within their limits, at least one and at most 5 pieces of evidence each. |
| Questions | The question gate's structural checks: kinds, options, keys, lengths, 1 to 5 pieces of evidence, at most 200 per topic. Its topic exists and has no subtopics. |
| Evidence | A valid source name and path, a sha256, text that isn't empty, a well-formed handle, each handle once. A confirmation carries a handle; export leaves out one stored without. Every row is cited by a topic or a question. Evidence for a file that isn't in the list is accepted and reads as removed. Topic and question ids are between 1 and 2^31 − 1; the highest id ever given is 0 when none was. |

### What import shows and does not show

An imported map and bank were admitted by another Groundly. This install checks their structure, and that every current citation names an imported passage with the same text. It runs neither gate. No text says this install's gates admitted them, and none calls them verified.

## Managed copies

`groundly index <subject> <folder> --copy [--name NAME]` gives the subject its own copy of the folder's files.

- A source's mode is `linked` or `copied`. A copied source has no path in `sources.toml`: its files are in `materials/<source>/` under the subject.
- The request records the source and queues an index job that remembers the folder. Before scanning, the job mirrors the folder into staging and swaps it into `materials/<source>/`. The scan that follows reports each file, as for a linked folder.
- Only files the scan would read are copied: hidden files, ignored folders and links are left out, as when a linked folder is scanned.
- If the folder cannot be reached when the job runs, holds no file the scan would read while the copy holds some, or has a folder that cannot be listed or a file that cannot be read, the job fails naming the cause and the copy stays. An unplugged drive often leaves an empty folder behind. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), a folder without a file is refused for a first copy too, at the request, and if the drive the folder itself is on goes at any moment of the mirror, the job fails, unless every file was read by then or the drive is [back before the next look](2026-12-25-v2-phase-safe-files-design.md#risks-accepted). [What happens to a drive mounted inside the folder](2026-12-25-v2-phase-safe-files-design.md#when-a-drive-goes) depends on the moment. When the swap fails and the old copy can't be put back either, the job says the copy is set aside and how the next start brings it back. From [5b1](2026-12-22-v2-phase-5b1-current-files-design.md#ignore-rules), rules that leave out every file empty the copy instead of failing the job, and the folder's `.groundly/ignore` is written into the copy.
- Running the command again for the same source mirrors again, so added, changed and removed files follow. Without a folder, `groundly index <subject>` scans the copy as it is. A mirrored source's files are compared by content at the next scan.
- Without `--name`, `--copy` refreshes an existing copy only from the folder it was last mirrored from, which Groundly reads from `jobs.db`, counting this subject's jobs created since it was (on a disk that ignores case, under any spelling of its name): every folder asked for since the last job that succeeded, that job's included, must be this one, because a job that failed or was stopped may have swapped its folder in first. From another folder, or with no such record, as for an imported copy, it is refused before anything is written or queued, offering the copy's `--name` to replace it and another `--name` to keep both. With `--name`, the named copy is mirrored from whatever folder is given.
- A retry of a job with a folder to mirror is refused when the job is older than the subject, or a later job of the subject asked another folder for one of the same sources, whatever its state. The refusal names the command to run instead.
- Two sources whose names differ only in case cannot both be copies: their folders would be one on macOS.
- A source never changes mode. `--copy` naming a linked source, or a plain link naming a copied one, is refused.
- The original folder is never written to. The job's record of the folder stays in `jobs.db`, which is never exported.
- From `replace-safety` everything under `transfers/` that was set aside records whose it is, and that record decides what the next start and `groundly remove` do with it, as the [backup and sharing design](2026-12-26-v2-backup-and-sharing-design.md#replaced-courses) says. Until then:
- `groundly remove` deletes the copies with the subject and says so. Linked files stay untouched, as before. It also deletes what a finished replace of that subject set aside under `transfers/`, so the next start cannot bring it back. A replace is finished when the subject now at the name came from an import, the test the next start applies too. A subject set aside by an unfinished replace, with the source copies set aside for it, and a `.kept-` folder are left, because they may be the only copy, so the next start can still bring them back. When the subject's manifest cannot be read, no set-aside folder is deleted. A set-aside folder that cannot be deleted whole is never restored, and the next start tries again.
- The material route, the outline and the gates treat a copied source like a linked one whose folder is `materials/<source>/`.

## Jobs

- A job's kind is `index` or `import`.
- A job carries optional parameters, stored as one JSON column in `jobs.db`: the bundle path and `replace` for an import; the folders to mirror, by source, for an index job. They never appear in a reply. A failed job's cause may name the bundle's path or the folder, as an index job's cause already names a folder.
- The runner picks the executor by kind. Both kinds share the index lane, so one runs at a time.
- An import job is never merged with another request. While a subject has a queued or running import job, an index request for it is refused, naming the job.
- Index requests still merge into the subject's queued index job, and their folders to mirror merge with them.
- A subject's admission and its active job ignore the case of its name. While a subject has a queued or running job, a request under another spelling is refused, naming the job and the subject as the job names it; an import is refused for its name first, as step 3 under "At the request" says.
- `jobs.db` is upgraded in place. The jobs reply and `groundly jobs` show the kind.

Phase 8 adds kind `run` and its own lane to the same module. The two changes meet in the job's fields and its table. Whichever lands second takes the other in.

## Interfaces

**HTTP.**

| Route | Returns |
| --- | --- |
| `GET /api/subjects/{subject}/export/info?parts=` | File name, parts, sizes, counts, the sentence |
| `GET /api/subjects/{subject}/export?parts=` | The bundle, as `application/zip` with its length and file name |
| `POST /api/import/info` | What the bundle holds and what it would replace |
| `POST /api/import` | `202` and the job |
| `POST /api/subjects/{subject}/index` | Gains `copy` beside the folder |

The import routes take a JSON body and refuse a foreign `Origin`, like the CLI's other write routes. The export routes are `GET`s and are refused cross-site by the existing perimeter. 9c decides what the Tailscale socket serves; until it exists there is only loopback.

**CLI.** `export`, `import`, and `--copy` on `index`, as above. Text from a bundle, such as a title or a refusal that quotes a name, is printed inert.

**MCP.** No tool changes. The tool surface test stays as it is.

**Traces.** Export and import carry counts, sizes, durations and outcomes, never a path, a file name, a title or any text from a bundle. The subject's name, a validated identifier, is on the job's span as for every job.

## Acceptance

**Round trip**

1. A subject with a map and questions, exported and imported under another name on the same home: search returns the same passages with the same handles, a citation opens the copied PDF at its page, the map and the bank read back equal, and `topic` and a drawn test work. RAG reports no model loaded during the import.
2. The exported subject's `subject.db` and `index.db` are unchanged by the export, and a second export of an unchanged subject has the same data entries, byte for byte.
3. A bundle with `--parts index,map` imports as a subject with unavailable sources, a map and an empty bank. Search and the topic gate work on it, and no `materials/` folder exists.
4. A bundle with `--parts materials` imports as copies only, ends by naming `groundly index`, and that command then indexes it.
5. Topic and question ids after import equal those exported, and a new topic or question gets an id above the highest ever given.

**Parts and refusals**

6. `--parts questions` and `--parts map` without what they rest on are refused, naming it. So is an unknown part.
7. Export is refused, with its cause, for an unknown subject, a subject with a queued or running job, a file changed since it was indexed (from 5b1: since the last scan, with `materials` chosen), a missing file and an unplugged source with `materials` chosen. The last three name the files.
8. An export that is refused or cut off leaves nothing in staging. A stopped server's leftovers are gone after the next start.

**Trust boundary**

9. A bundle with an entry that escapes, an absolute path, a link, a duplicate, an unlisted entry, a missing entry, an entry larger than declared, or a wrong digest is refused before anything is placed. Each has its own test.
10. A bundle is refused for each data fault in [the checks](#the-checks), including a non-finite vector value, a passage for an unlisted file, a third map level, a question on a topic with subtopics, a question failing a structural check, and a current citation whose passage is missing or differs.
11. A hostile import leaves an existing subject byte for byte as it was, with and without `--replace`.
12. A bundle from another embedding pin, a Groundly 1 bundle and a bundle with an unknown part are each refused by name.
13. Markup in an imported title, summary, stem or passage reaches the HTTP replies as text, and the CLI prints it inert.
14. The architecture tests show that `sharing` holds no SQL and names no database file, that nothing reachable from export reads `progress.db`, and that the module checks and import contracts cover `sharing`.

**Import as a job**

15. An existing name is refused at the request and again in the job, naming both ways out. `--as` imports beside it. `--replace` replaces it only after a yes, and the replaced subject's `progress.db` is gone.
16. A cancelled import, a failed one and a server stopped before placing begins each place nothing. The job reads cancelled, failed or interrupted, and a retry imports.
17. While an import is queued or running for a subject, an index request for it is refused, naming the job. An import for a subject with a queued or running job is refused.
18. A replace whose final rename fails puts the old subject back, tested with a rename made to fail. A server stopped between the two renames starts with the old subject in place.
19. A test drawn before a subject was replaced by an import is refused at Check and Submit.

**Managed copies**

20. `index --copy` copies the scanned files, indexes them, and citations open the copy. The original folder is byte for byte unchanged, and deleting it afterwards changes nothing.
21. Running it again after a file is added, changed and removed follows all three. `groundly index <subject>` without a folder scans the copy.
22. A mode change is refused both ways. `groundly remove` deletes the copies and leaves a linked folder of the same subject untouched.
23. A job with a folder to mirror that is cancelled or interrupted during the mirror, or whose folder is unreachable or empty, leaves the previous copy in place.

**Jobs, interfaces, parity**

24. A `jobs.db` from before this phase is upgraded in place and keeps its history. Index requests still merge, and their folders to mirror merge.
25. The OpenAPI document, the generated types and the client match. The tool surface test is unchanged. Under `apps/web` only `openapi.json` and `src/lib/api/schema.d.ts` change, and the committed build does not.
26. No path, file name, title or bundle text reaches a trace.
27. The parity rows for `groundly export`, `groundly import`, the two export routes and `groundly index` name existing v2 tests, and the v1 tests `test_hostile_import_leaves_existing_subject_untouched`, `test_export_never_reads_progress_db_and_bundle_module_never_names_it` and `test_export_import_roundtrip_preserves_data_and_resets_progress` have v2 counterparts named in the plan.

**Paul, before the merge**

28. Paul exports `apd`, imports it as `apd2`, searches both, opens a citation in `apd2` and takes a test there.

## Risks accepted

- A crafted bundle can hold questions and a map that no gate admitted. A citation of a listed file at its listed revision names one of the bundle's passages with the same text; a citation of a file or revision outside the bundle is unchecked, and reads as current if that exact file is indexed later.
- Imported passages and their ranking text are taken from the bundle and not checked against its files.
- Anyone who unzips a bundle can read the answer keys and reference answers.
- A bundle built with MLX is searched with torch query vectors on another platform, and the reverse. The recorded engine tolerance covers it; it is not measured here.
- A handle is 64 bits. Import also compares the text, so a collision cannot attach a citation to other text.
- A bundle's data files are larger than the databases they came from before compression: 243 MB for 30,000 passages.
- An index request for a subject being replaced by an import is refused instead of queued.
- What is written to a subject while an import is replacing it, such as a question submitted in that minute, is replaced with it.
- A subject removed and created again under the same name while the `--replace` question is open is replaced by the yes.
- Whichever of 8 and 9a lands second resolves the jobs module by hand and regenerates the OpenAPI document and its types, and its landing is held.
- A citation stays current while its file's revision does, even if the file was split into passages differently since. No such change exists today: the chunker and the extraction are pinned. Once 5b changes them, a subject indexed again without its evidence being revalidated would export a bundle that import refuses, for a citation whose passage is missing.
- The measurements are from one machine.

## Decision changes recorded with this spec

**Architecture spec.**

- §5 group 5: sources are `linked` or `copied`; the bundle is data files in parts; staging for bundles; `export` never writes test history.
- §5 group 3: job kinds `index` and `import`, and job parameters.
- §6: export and import in 9a; backup in 9b; Tailscale in 9c; activity, traces and the status pill in 9d; provider quota belongs to Phase 8 alone.
- §7: the order becomes 6a, 6b, 7, 8 beside 9a, then 9b, 5b–5e, 9c, 9d, 10; the Phase 9 row becomes four.

**`.claude/rules/grounding-and-privacy.md`.**

- "A bundle holds data files, never a database. Import inserts them through Groundly's own writers, checks structure and that every current citation names an imported passage with the same text, and runs no gate; never say this install's gates admitted imported content."
- "`export` never writes test history. Only a backup does."

**`.claude/rules/architecture.md`.**

- "A source is linked or copied. A copied source's files live under the subject's `materials/`; the folder they came from is never modified."
- "The index lane runs index and import jobs, one at a time."

## Left for later, by name

- 9b: the `progress` part, backup to a folder in the unzipped form of this format, restore, a folder as an import source, the Share dialog and an import control on the page. The [backup and sharing design](2026-12-26-v2-backup-and-sharing-design.md) covers these. It also changes this one: from `bundle-fixes` the info request prepares nothing and gives no sizes of the index, map and questions, and course files are stored in the zip uncompressed. Not said above: both gates store nothing when the subject was replaced while they checked.
- 9c: which of these routes the Tailscale socket serves. The import routes take a local path and must not be among them.
- 5b: choosing which representation a bundle carries, and revalidating evidence when a file is split into passages differently at the same revision.
- With the next embedding pin change: re-embedding a bundle from its passage text.
- Phase 8 or whichever phase next edits the persistence decision: the architecture spec's "imperative mapping for writes" wording, which the Phase 7 review found out of date.

## Left to the builder

File names inside the module, the names of the ports' methods and of the two RAG operations, DTO names, the JSON field names inside the data files, how a job item describes an imported or copied file within the existing contract, exact wording not quoted above, and how the tests build their bundles.
