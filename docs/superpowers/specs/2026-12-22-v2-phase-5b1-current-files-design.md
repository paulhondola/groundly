# Groundly v2 Phase 5b1 — Search only current files

**Design approved · 22 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 5a](2026-12-14-v2-phase-5a-pipeline-design.md)

## Intent and scope

Search, page reads and both gates use only text that matches the file as Groundly last scanned it. Files still waiting to be indexed are left out and counted, so a student and an agent know what an answer may be missing. A student can also keep files out of a course with ignore rules.

Today, passages of changed and deleted files stay in the results with a `stale` or `unavailable` mark. A run that is cancelled leaves no trace of the files it never reached.

| In 5b1 | Not in 5b1 |
| --- | --- |
| Old, deleted and ignored text leaves every read | Several indexes, presets, switching: 5b2 |
| Waiting and failed files are counted in the CLI, on the page and for agents | Retrieval profiles: 5c |
| `.groundly/ignore` in a source folder | `.groundly/config.toml` and OCR languages: 5d. Until then the file isn't read. |
| Results stored per index in `subject.db` | A second index to store results for: 5b2 |

5b1 is built after Phases 8a and 9a merge. What it takes from 9a (`--copy`, bundles) is marked.

## What was checked first

Apple M1 Pro, a copy of `apd` (201 files, 2,187 passages), the pinned `sqlite-vec`.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Can each channel leave files out before it ranks? | Yes, on the read-only connection search uses. With 1 to 190 files left out, the median was 4–8 ms for dense, 1 ms for sparse and 1 ms for BM25, about the same as with no filter. No left-out passage came back. | Filter in SQL, in every channel. No index rebuild. |
| Does the form of the filter matter? | Yes, for BM25. `rowid IN (…files to keep…)` took 419 ms. `+rowid NOT IN (…files to leave out…)` took 1.4 ms. | Pass the files to leave out. |
| Does a library read ignore rules as Git does? | Nearly. `pathspec` 1.1.1 (pure Python, MPL-2.0), asked folder by folder as Git works, agreed with `git check-ignore` on 1,352 of 1,362 generated rule sets. That count leaves out three odd patterns it reads differently (`***`, `***/x`, and `[!0-9]` against a non-ASCII letter) and two it refuses. | Use it, folder by folder. Promise `.gitignore` syntax, not identical behavior. |
| What happens when they differ? | In 9 of the 10, Git ignored a file that `pathspec` kept. All 10 re-include a folder with `!` after another rule ignored something in it. | The file stays searchable, so the student sees it and can write a plainer rule. |
| What does `pathspec` refuse? | Of the 59 patterns tried, only a lone `!` and a lone `\`. | A refused pattern is reported with its line. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Files waiting to be indexed | Leave them out, and report how many. | Refuse the whole search, the rule until now: one changed PDF of 200 blocks the course until a run finishes, or for good if it is cancelled. |
| When a file's new revision is recorded | At the scan, for all files at once, before any is indexed. | When RAG answers for it, as today: a cancelled run leaves old text looking current. |
| How old text is kept out | Core names the files to leave out, RAG filters before ranking, and Core checks every hit again. | Delete the passages at the scan: a crash between the two databases leaves them disagreeing, and an index that is behind (5b2) would need the filter anyway. |
| Ignore rules | One `.groundly/ignore` at the top of each source. | A file in every folder, as Git allows: more places to look when a file is unexpectedly missing. |

## What a file's state means

A **scan** records, for each file it finds, the revision (sha256) on disk. An index holds an **outcome** for a file: indexed, failed or skipped, at one revision. A file is **searchable** when the last scan found it and its outcome is indexed at its present revision. It is **waiting** when the last scan found it and it has no outcome at its present revision.

| The file, after the last scan | Searchable | Counted as | Evidence that cites it | Outline | Its PDF link |
| --- | --- | --- | --- | --- | --- |
| Indexed at its present revision | yes | | current | `indexed` | opens |
| New, not indexed yet | no | waiting | | `waiting` | opens |
| Changed, not indexed yet | no | waiting | changed | `waiting` | opens |
| Lost by the index, for example after a rebuild | no | waiting | as it was, without a handle or link | `waiting` | opens |
| Extraction failed at its present revision | no | failed | changed if the revision is new, without a handle or link | `failed` | opens |
| Known, but the scan couldn't read it | no | failed | as it was, without a handle or link | `failed` | opens if it can |
| Of a type Groundly doesn't read | no | | | `skipped` | |
| Deleted, or now ignored | no | | removed | left out | 404 |
| On an unplugged source | as the last scan left it, marked unavailable | as the last scan left it | as it was | unavailable | 404 |

- "Last scan" is the last one that was recorded. Groundly doesn't watch folders: a file edited since is served as scanned until the next `groundly index`.
- A new file that can't be read has no revision, so it gets no row. The job reports it, as today.
- Files under a folder that can't be listed keep their state, as today.

## Scanning and indexing

A run goes through these steps:

1. **Check the ignore files** of every source the run will scan, including sources added because the index lost their files. [Any fault](#ignore-rules) fails the job. Nothing has changed at that point: no scan recorded, no copy replaced, no model loaded, no file sent. The rules read here are the ones the whole run uses.
2. **Mirror** a `--copy` source (9a).
3. **Scan**, as today, with the ignore rules applied.
4. **Record the scan** in one transaction, before any file is sent to RAG: every new row and revision, size and time, which files were found, and which weren't. The transaction also clears the outcome of any file the index no longer holds at that revision, so it counts as waiting. A known file that can't be read gets a failed outcome with the cause and keeps its old size and time, so the next run reads it again.
5. **Index** every waiting file in the scanned sources, whichever run left it waiting, and every file whose last outcome failed. Each outcome is saved with its revision as RAG answers, one transaction a file, as today.
6. **Clean up**, only when the run completed: RAG deletes the passages of files that are gone or ignored, along with their cached extractions. If that fails, the job carries a warning and the next completed run tries again. Evidence is then revalidated, as today.

A run that is cancelled, fails or crashes after step 4 leaves the unreached files waiting, and the next run over their source indexes them although nothing on disk changed. A run over named sources leaves the waiting files of the others waiting, and counted. A file that comes back after step 6 is extracted again.

**Evidence.** Because the revision is recorded at the scan, evidence in a changed file reads "changed" from then until a run completes and finds its text again. A question whose passages are all in such files isn't drawn for a test meanwhile. Today it stays usable until RAG answers, on text that may be gone.

## Reading

Core works out from `subject.db` which files aren't searchable, and applies it to every read.

| Read | Rule |
| --- | --- |
| `search`, and the searches inside both gates | Core sends the files to leave out. RAG leaves them out of each channel **before it picks candidates**. With none, the channels run the same SQL as before. |
| The question gate's lookup of cited handles | A passage of a file that isn't searchable is refused with `sources_outdated`, naming the file. |
| `get_page`, the MCP resource and the HTTP page read | A deleted, ignored or unknown file is not found. A waiting, failed or skipped one is refused with its cause: "notes/w3.pdf changed since it was indexed — run `groundly index apd`". Over HTTP that is a 409. It is never an empty list, which means "past the end". |
| Headings (`outline` with a path) | Only searchable files. Waiting, failed and skipped files are named in `not_indexed`, new ones included. |
| The PDF route | A file the last scan didn't find is a 404, also for a link saved earlier. It is the same 404 as today. |

- After RAG answers, Core reads `subject.db` again and drops any passage whose file is no longer searchable or whose revision differs. This covers a scan recorded during the search.
- An index that needs rebuilding for a new schema or embedding model is still refused by name.
- `stale` is removed from every contract. `available` stays, and is false only for an unplugged source.

**The gates.** Both keep their fixed searches and cutoffs, and accept a file on an unplugged source. The final check under the write lock stays: each cited file must still be searchable, at the passage's revision.

- When a topic finds no source and files are waiting, the reason is `index_incomplete`, not `below_relevance_cutoff`: its source may be among them. Failed files alone don't cause this, since indexing again may never help.
- The question gate gives the same reason for an unknown handle when files are waiting.
- The topic gate no longer returns `sources_outdated`, because outdated passages never reach it.

## Telling the student and the agent

`waiting` and `failed` are counts of files. They appear on search results and on each subject in the subject list.

| Where | What |
| --- | --- |
| CLI `search` | After the hits, when either count isn't 0: "12 files are waiting to be indexed and 1 failed. Their text is not in these results. Run `groundly index apd`." |
| CLI `subjects` | "12 waiting" and "1 failed" on the subject's line |
| CLI `index`, `jobs retry` | A file the rules newly leave out prints as `ignored`. A cancelled or failed job ends with the number of files still waiting. |
| Page, home | The counts on the subject's card, next to Re-index, and above the search results |
| Page, files drawer | `waiting` as a file's status, and the counts above the tree |
| MCP `search` | The reply becomes an object with `hits`, `waiting` and `failed`. A list has no place for a count. The description tells the agent to tell the student when either isn't 0. |
| MCP `list_subjects` | The counts, per subject |

- Files the last scan didn't find leave the outline and the count of materials.
- The descriptions of `search` and `outline` drop their sentences about `stale`, and `outline` no longer says that new files can be missing from `not_indexed`.
- The `groundly-map` and `groundly-questions` skills drop `stale`, treat `index_incomplete` as "index the waiting files first", and pass the counts on to the student. `groundly-map` drops `sources_outdated`.
- The README explains the ignore file and what "waiting" means.

## Ignore rules

A source may hold one file of rules, `.groundly/ignore`, at its top. The student writes it. Groundly only reads it.

- **Syntax:** as in `.gitignore`, with paths relative to the source. Matching is case-sensitive on every platform. Patterns and paths are compared in one Unicode form (NFC), because macOS can store `ă` as two characters. An ignored folder isn't entered, so nothing inside it can be re-included.
- **Fixed exclusions stay.** Hidden files and folders, `node_modules`, `venv`, `dist`, `build`, `__pycache__`, `target` and links are never read, and no rule brings them back.
- **Effect:** a file that becomes ignored is treated exactly like a deleted one. Removing the rule brings it back at the next run.
- **Faults:** the rules file is a link or lies behind one, isn't a regular file, can't be read, isn't UTF-8 or is over 64 KB, or holds a pattern the library refuses. The job's cause names up to 10 faults, each with its file, its line and what to change. A file that can't be read is a fault and never means "no rules".
- An unplugged source isn't checked and doesn't fail the run.
- Rules only choose files within their own source. They can't install, run or reach anything.

**With `--copy` (9a).** The original folder's rules are checked before the copy is replaced, and applied while copying. The rules file is copied too, so a later `groundly index` without a folder applies the same rules to the copy. A bundle doesn't carry the rules file, because it holds only indexed files.

## Storage

`subject.db` goes to its next schema version and is upgraded in place, in the transaction that opens it. Topics, questions and evidence aren't touched.

| Table | Holds |
| --- | --- |
| `materials` | What the scan knows: source, relative path, sha256, size, time, whether the last scan found it |
| `index_outcomes` | What one index did with one material: representation, sha256, status, pages, chunks, error, time. Keyed by material and representation, deleted with the material. |

- Existing results become outcomes of the representation `default` at the material's sha256. A subject that was fully indexed is fully searchable after the upgrade, with nothing indexed again.
- `infra/subject_db.py` stays the one schema owner. `grounding`'s adapter may now read `index_outcomes` as well as `materials`, in its own transaction and never to write.
- `index.db` doesn't change.
- **9a:** import writes an outcome with each material row. Export lists the searchable files, which is what its list already means.

## Acceptance

**States**

1. For each row of [the state table](#what-a-files-state-means), one test on real SQLite files checks search, page read, headings, evidence, outline, counts and PDF link.
2. A run cancelled after the scan, and one whose RAG service dies on the first file: each unreached new or changed file is waiting, its old text is in no reply, and the next run indexes it with nothing changed on disk and finds its evidence again. The same holds for files whose text the index lost.
3. When the files left out hold the best matches in every channel, a search still returns `k` hits. Dropping hits after ranking fails this test.
4. A scan recorded while a search is waiting for RAG: no passage of a file that stopped being searchable comes back.
5. An index rebuilt from empty reports its files as waiting until they are indexed.

**Every host**

6. A PDF link is saved, the file is ignored and the scan recorded. The link is a 404, and no passage of the file comes back through HTTP, the CLI, `/mcp`, the stdio relay or the MCP resource.
7. `get_page` on a waiting, a failed and a skipped file names the cause, and past the last page of an indexed file still returns an empty list.
8. No public contract, generated type, tool description, skill, page file, CLI line or benchmark mentions `stale`. The OpenAPI document, the types, the committed page build and the tool surface test match the code.

**Gates**

9. A topic whose only source is waiting is refused with `index_incomplete`. With no file waiting, a topic without a source is refused with `below_relevance_cutoff`.
10. A question that cites a passage of a changed file is refused with `sources_outdated`. When a file changes between the search and the commit, nothing is stored.
11. `bench.topic_gate` and `bench.question_gate` pass their existing bounds, with as many topics and questions accepted and rejected as in the runs of 17 December.

**Ignore rules**

12. A table of rules and paths, covering anchored, folder, `*`, `**`, `!`, escaped and non-ASCII patterns, the last also against a decomposed file name, gives the listed files. Fixed exclusions hold against `!`.
13. Each fault fails the job with its file and, for a pattern, its line. With two faulty sources, both are named. The scan, the outcomes, the copy and the index are unchanged, and no model was loaded.
14. A faulty source that the student didn't name, but the run adds because its text was lost, also fails the job.
15. `--copy` leaves ignored files out and keeps the rules file, and a faulty one leaves the previous copy in place.
16. After a completed run, no table of `index.db` and no cached extraction holds text of an ignored file.

**Upgrade and cost**

17. A `subject.db` of each earlier version, with a map, questions and evidence where that version had them, upgrades in place and reads back equal. An upgrade that fails halfway leaves the old file usable.
18. On `apd`, the APD queries return the same passages in the same order as before this phase. The median search time with 100 files left out is within 10% of the time with none.

**Page**

19. Browser tests cover the counts on the home page and above the results, the drawer's `waiting` status, and their disappearance after a run.

**Paul, before the merge**

20. On a copy of `apd`: edit a file, cancel the run, and read the notices in the CLI, on the page and in Claude Code. Then ignore a folder and see it leave.

## Risks accepted

- A student or agent can overlook the counts and miss a passage. The alternative blocks the whole course.
- A rule written too broadly takes files out without an error. The job names each known file it takes out. Undoing the rule brings them back, at the cost of extracting them again.
- `pathspec` differs from Git in rare combinations of rules, mostly by keeping a file.
- Until a run completes, questions whose passages are all in changed files can't be drawn.
- A search sends the names of all files that aren't searchable. For 190 files this cost nothing measurable. Thousands, as during a large first run, weren't measured.
- The measurements are from one machine and one course.

## Left for later, by name

- 5b2: a second index, presets, switching, deleting, finding saved citations by text, and which index a bundle carries ([what is settled](2026-12-14-v2-phase-5-extension-proofs-design.md#several-indexes-in-5b2)). `evidence_confirmations` holds one handle per passage. If 5b2 stores a handle per index, `subject.db` needs another small upgrade.
- 5d: `.groundly/config.toml` with OCR languages.

## Left to the builder

- Names of columns, messages, ports and functions, and where the pattern matching lives, within the module rules.
- The wording of notices, as long as they give the count and the next step.
- How the map of scanned files, which `grounding` builds in several places, becomes one helper, since this phase changes each of them.
