# Groundly v2 Phase 5b1 — Search only current files

**Design approved · 22 December 2026 · Revision approved · 24 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 5a](2026-12-14-v2-phase-5a-pipeline-design.md) · [Phase 8d](2026-12-22-v2-phase-8d-new-page-design.md)

## Intent and scope

Search, page reads and both gates use only text that matches the file as Groundly last scanned it. Files still waiting to be indexed are left out and counted, so a student and an agent know what an answer may be missing. A student can also keep files out of a course with ignore rules.

Today, passages of changed and deleted files stay in the results with a `stale` or `unavailable` mark. A run that is cancelled leaves no trace of the files it never reached.

| In 5b1 | Not in 5b1 |
| --- | --- |
| Old, deleted and ignored text leaves search, page reads and headings | Several indexes, presets, switching: 5b2 |
| Waiting and failed files are counted in the CLI, on the page and for agents | Retrieval profiles: 5c |
| `.groundly/ignore` in a source folder | `.groundly/config.toml` and OCR languages: 5d. Until then the file isn't read. |
| Results stored per index in `subject.db` | A second index to store results for: 5b2 |

8a and 9a are merged. The page is 8d's: 8d lands first, and what 5b1 shows stands on its Map and Material tabs. If 8d is late, the counts stand on the current page: on the subject's card, above the search results and above the drawer's tree.

## What was checked first

Apple M1 Pro. The filters ran on a copy of `apd` (201 files, 2,187 passages) and on a synthetic index of the same size, with the pinned `sqlite-vec`. The ignore rules ran against `git check-ignore`. The first round was on 22 December, the second on 24 December against the merged code.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Can each channel leave files out before it ranks? | Yes, on the read-only connection search uses. With 1 to 190 files left out, the median was 4–8 ms for dense, 1 ms for sparse and 1 ms for BM25, about the same as with no filter. | Filter in SQL, in every channel. No index rebuild. |
| Does the form of the filter matter? | Yes, and it differs by channel. BM25 took 419 ms with a list of files to keep and 1.4 ms with `+rowid NOT IN`. Dense with `NOT IN` picks its 50 nearest first and drops the left-out ones afterwards: with 100 files out it returned about half of its candidates, without an error. | Each channel has its own form ([Reading](#reading)). Each is tested alone, because the fused result hides a broken dense filter. |
| Can the list of files get too long? | 5,000 names are 469 KB and cost 7.5 ms, 20,000 names 1.9 MB and about 60 ms. One bound value per name fails above about 16,400 files. | One JSON value holds the whole list. |
| Does `pathspec` read ignore rules as Git does? | Not well enough. Its own answer drops files Git keeps under common rules: `*`, `!*/`, `!*.pdf` loses every PDF in a subfolder. A 200-letter name against a rule with five `*` took 90 s, during which all of Core stands still. | Don't use it. |
| Can a small matcher of our own do it? | Yes. 113 lines gave Git's answer on every one of the generated rule sets it accepted: about 12,000 sets in one test and 5,350 in another. The patterns that froze `pathspec` took under 1 ms. | Use it. It refuses what it can't read, by line. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Files waiting to be indexed | Leave them out, and report how many. | Refuse the whole search, the rule until now: one changed PDF of 200 blocks the course until a run finishes, or for good if it is cancelled. |
| When a file's new revision is recorded | At the scan, for all files at once, before any is indexed. | When RAG answers for it, as today: a cancelled run leaves old text looking current. |
| How old text is kept out | Core names the files to leave out, RAG filters before ranking, and Core checks every hit again. | Delete the passages at the scan: a crash between the two databases leaves them disagreeing, and an index that is behind (5b2) would need the filter anyway. |
| Ignore rules | One `.groundly/ignore` at the top of each source. | A file in every folder, as Git allows: more places to look when a file is unexpectedly missing. |
| Reading the rules | Our own matcher, no new dependency. | `pathspec`: files Git keeps go missing, and a rules file from someone else can block Core. |
| Export while files wait | Export, and say what isn't in the bundle. | Refuse: one waiting file on an unplugged drive blocks every export. |
| Create topic map while files wait | Allow it, with the number of waiting files beside the button. | Block the button: a file that crashes every run would block it for good. |

## What a file's state means

A **scan** records, for each file it finds, the revision (sha256) on disk. An index holds an **outcome** for a file: indexed, failed or skipped, at one revision. A file is **searchable** when the last scan found it and its outcome is indexed at its present revision. It is **waiting** when the last scan found it and it has no outcome at its present revision. A file whose source is no longer in `sources.toml` counts as not found from the next recorded scan.

| The file, after the last scan | Searchable | Counted as | Evidence that cites it | Outline | Its PDF link |
| --- | --- | --- | --- | --- | --- |
| Indexed at its present revision | yes | | current, or changed until a completed run finds its text in this revision | `indexed` | opens |
| New, not indexed yet | no | waiting | | `waiting` | opens |
| Changed, not indexed yet | no | waiting | changed | `waiting` | opens |
| Lost by the index, for example after a rebuild | no | waiting | as it was, without a handle or `groundly://` link | `waiting` | opens |
| Extraction failed at its present revision | no | failed | changed if the revision is new, without a handle or `groundly://` link | `failed` | opens |
| Known, but the scan couldn't read it | no | failed | as it was, without a handle or `groundly://` link | `failed` | opens if it can |
| Of a type Groundly doesn't read | no | | changed if the revision is new, without a handle or `groundly://` link | `skipped` | |
| Deleted, now ignored, or of a source no longer listed | no | | removed | left out | 404 |
| On an unplugged source | as the last scan left it, marked unavailable | as the last scan left it, or waiting if the index lost it | as it was | unavailable | 404 |

- "Last scan" is the last one that was recorded. Groundly doesn't watch folders: a file edited since is served as scanned until the next `groundly index`.
- A new file that can't be read has no revision, so it gets no row. The job reports it, as today.
- Files under a folder that can't be listed keep their state, as today, unless a rule leaves them out.
- A subject counts as indexed when at least one of its files is searchable.
- **Stored citations keep their text.** A topic or question that cites a passage still shows it in every state, as "changed" or "removed". It also travels in a bundle that holds the map or the questions, for an ignored file too.

## Scanning and indexing

A run goes through these steps:

1. **Check the ignore files** of every source the run will scan, including sources added because the index lost their files. [Any fault](#ignore-rules) fails the job. Nothing has changed at that point: no scan recorded, no copy replaced, no model loaded, no file sent. The rules read here are the ones the whole run uses.
2. **Mirror** a `--copy` source (9a). An original that couldn't be reached in step 1 fails the copy, even if it is back by now.
3. **Scan**, as today, with the ignore rules applied. A source that couldn't be reached in step 1 stays unavailable for this run, even if it is back by now, because its rules weren't read. So does a source whose folder, once its files are hashed, is gone, can't be listed or entered, or is no longer the folder the scan started on: a drive unplugged during a scan loses no file. Until [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), that holds only for a drive unplugged while its own folder is scanned. From then on it holds from the reading of the rules on, for the drive the course folder itself is on, unless that drive is [back before the next look](2026-12-25-v2-phase-safe-files-design.md#risks-accepted). [What happens to a drive mounted inside it](2026-12-25-v2-phase-safe-files-design.md#when-a-drive-goes) depends on the moment.
4. **Record the scan** in one transaction, before any file is sent to RAG: every new row and revision, size and time, which files were found, and which weren't.
   - The transaction also clears outcomes the index has lost, for every source of the subject, unplugged ones included. An outcome is lost when it is `indexed` and the index doesn't hold that file at the outcome's own revision. Failed and skipped outcomes stay, because the index never holds those files.
   - It also marks the files of a source no longer in `sources.toml` as not found.
   - A changed file keeps the outcome of its old revision. That is how Groundly can say "changed" and not "isn't indexed yet".
   - A known file that can't be read gets a failed outcome with the cause, at the revision it had. It keeps its old size and time, so the next run reads it again.
5. **Index** every file this scan found and didn't fail to read, if it is waiting, whichever run left it so, or if its last outcome failed. Each outcome is saved with its revision as RAG answers, one transaction a file, as today. A file that is gone or can't be read when RAG opens it gets a failed outcome. Today it is skipped, and would never be tried again.
6. **Clean up**, only when the run completed: RAG deletes the passages of files that are gone or ignored in the sources this run scanned, along with their cached extractions. Afterwards no table of `index.db` holds their words, the full-text index included. If that fails, the job carries a warning and the next completed run over that source tries again. Evidence is then revalidated, as today.

**An unplugged drive can leave an empty folder behind.** When the scan of a source finds no file at all, step 6 deletes only the passages and cached extractions of files a rule leaves out. The others are out of every read anyway, and are searchable again without extraction when the drive returns.

A run that is cancelled, fails or crashes after step 4 leaves the unreached files waiting, and the next run over their source indexes them although nothing on disk changed. A run over named sources leaves the waiting files of the others waiting, and counted. A file that comes back after step 6 is extracted again.

A source is added to a run because the index lost its files only if one of those files was found by the last scan. Otherwise every source with a deleted file would join every later run.

**Evidence.** Because the revision is recorded at the scan, evidence in a changed file reads "changed" from then until a run completes and finds its text again. A question whose passages are all in such files isn't drawn for a test meanwhile. Today it stays usable until RAG answers, on text that may be gone.

## Reading

Core works out from `subject.db` which files aren't searchable, and applies it to every read.

| Read | Rule |
| --- | --- |
| `search`, and the searches inside both gates | Core sends the files to leave out. RAG leaves them out of each channel **before it picks candidates**. When the index holds passages of none of them, the channels run the same SQL as before. |
| The question gate's lookup of cited handles | A passage of a file that isn't searchable is refused with `sources_outdated`, naming the file. |
| `get_page`, the MCP resource and the HTTP page read | A deleted, ignored or unknown file is not found. A waiting, failed or skipped one is refused with its cause, over HTTP with a 409. It is never an empty list, which means "past the end". |
| Headings (`outline` with a path) | Only searchable files. Every found file under the path that the reply neither lists nor names in `omitted` is named in `not_indexed`, new ones included. A path that holds no found file is unknown. |
| The PDF route | A file the last scan didn't find is a 404, also for a link saved earlier. Today such a file is still served. |

The filter, for each channel, with `left_out` the passages of the files Core named, found once in the snapshot the search reads:

| Channel | Condition |
| --- | --- |
| Dense | `chunk_id IN (SELECT id FROM chunks WHERE id NOT IN left_out)` |
| Sparse, both of its queries | `chunk_id NOT IN left_out`, before grouping |
| BM25 | `+rowid NOT IN left_out` |

- **Causes for a refused page.** A file with an outcome at another revision "changed since it was indexed". One without an outcome "isn't indexed yet". Both end with "connect its source if it is unplugged, then run `groundly index apd`". A failed or skipped file gives its stored cause. The question gate uses the same words.
- **Core reads `subject.db` again after RAG answers.** Search and headings drop a passage whose file is no longer searchable or whose revision differs. A page read is refused instead, also when RAG returned nothing. This covers a scan recorded during the read.
- **Counts cover both reads.** By the second read, a failed file counts as failed, a skipped one isn't counted, and any other file that was found counts as waiting unless it was searchable at the same revision in both reads. Otherwise a file that finished indexing during a search would be neither searched nor counted.
- An index that doesn't exist yet, or needs rebuilding for a new schema or embedding model, is still refused by name, by search and by both gates.
- `stale` is removed from every public contract. `available` stays, and is false only for an unplugged source. The private reply that lets RAG refuse an export keeps its `stale` list, which means something else.

**The gates.** Both keep their fixed searches and cutoffs, and accept a file on an unplugged source. The final check under the write lock stays: each cited file must still be searchable, at the passage's revision.

- When a topic finds no source and files are waiting, the reason is `index_incomplete`, not `below_relevance_cutoff`: its source may be among them. Failed files alone don't cause this, since indexing again may never help.
- The question gate gives the same reason for an unknown handle when files are waiting. Otherwise it is `unknown_passage`, also for a file whose extraction failed, because its old passages are gone and nothing says which file the handle meant.
- The topic gate no longer returns `sources_outdated`, because outdated passages never reach it.
- Waiting files are counted from `subject.db` alone, before RAG is asked and again after it answers. A file waiting at either moment counts. The gates no longer ask RAG what it holds.

## Page runs while files wait

Create topic map and Write questions work while files are waiting.

- The Map tab shows beside Create topic map: "12 files are waiting to be indexed. Topics found only in them will be missing. Read the folder again on Material first to include them."
- One refused topic refuses the whole tree, and a page run can't index. So the map prompt says: leave out each topic refused with `index_incomplete`, submit the rest, and tell the student which topics are missing.
- The write prompt says the same for a question refused with `index_incomplete`.
- The page makes only the first map. What a partial map lacks is added later through the student's own agent.

## Telling the student and the agent

`waiting` and `failed` are counts of files. They appear on search results and on each subject in the subject list, from one function.

| Where | What |
| --- | --- |
| CLI `search` | After the hits, when either count isn't 0: "12 files are waiting to be indexed and 1 failed. Their text is not in these results. Run `groundly index apd`." |
| CLI `subjects` | "12 waiting" and "1 failed" on the subject's line |
| CLI `export` | After the parts, when the bundle holds materials or the index and either count isn't 0, also with `-y`: "12 files are waiting to be indexed and 1 failed. They are not in this bundle. Run `groundly index apd`." |
| Page, Material | Both counts above the search results. The waiting count by the Files heading, and `waiting` as a file's status in the tree. Failed files are already listed there by 8d. |
| Page, Map | The waiting count beside Create topic map |
| MCP `search` | The reply becomes an object with `hits`, `waiting` and `failed`. A list has no place for a count. The description tells the agent to tell the student when either isn't 0. |
| MCP `list_subjects` | The counts, per subject |

- The stdio relay's own description of `search`, used while Core is off, changes with it. Otherwise an agent that started before Groundly fails on its first search.
- Files the last scan didn't find leave the outline and the count of materials.
- 8d joins the outline's failed files with those of the last job. A file the tree shows with another status than `failed` leaves that list, or a replaced file would read as failed and waiting at once.
- The descriptions of `search` and `outline` drop their sentences about `stale`, and `outline` no longer says that new files can be missing from `not_indexed`.
- The `groundly-map` and `groundly-questions` skills drop `stale`, treat `index_incomplete` as "index the waiting files first", and pass the counts on to the student. `groundly-map` drops `sources_outdated`, and says to have waiting files indexed before rewording or dropping a topic marked `source_changed`, because that mark can go away.
- The README explains the ignore file and what "waiting" means. It says that ignoring a file doesn't remove passages the map or questions already cite, and that with `--copy` the rules belong in the original folder, because each copy replaces them.

## Ignore rules

A source may hold one file of rules, `.groundly/ignore`, at its top. The student writes it. Groundly only reads it.

- **Syntax:** as in `.gitignore`, with paths relative to the source. The last rule that matches decides. Matching is case-sensitive on every platform. Patterns and paths are compared in one Unicode form (NFC), because macOS can store `ă` as two characters. An ignored folder isn't entered, so nothing inside it can be re-included.
- **Fixed exclusions stay.** Hidden files and folders, `node_modules`, `venv`, `dist`, `build`, `__pycache__`, `target` and links are never read, and no rule brings them back.
- **Effect:** a file that becomes ignored is treated exactly like a deleted one. Whether a known file is ignored is decided from its path and its folders, not from what the scan met. Removing the rule brings the file back at the next run.
- **Faults in the file:** it is a link or lies behind one, `.groundly` isn't a folder, it isn't a regular file, can't be read, isn't UTF-8 or is over 64 KB. A file that can't be read is a fault and never means "no rules".
- **Faults in a pattern:** a class such as `[:digit:]`, a `[` that isn't closed, a range that runs backwards, `//`, a `\` at the end, or a pattern that names nothing. Git accepts some of these and matches nothing. A student would then find files searchable that they meant to leave out.
- **The report:** the job's cause is one line that names up to 10 faults across all sources, each with its file, its line where there is one, and what to change. It doesn't quote the line.
- An unplugged source isn't checked and doesn't fail the run. Unplugged means here what it means to the scan: the folder is gone, leads elsewhere, or can't be listed or entered.
- Rules only choose files within their own source. They can't install, run or reach anything, and no pattern can hold up a scan.

**With `--copy` (9a).** The original folder's rules are checked before the copy is replaced, and applied while copying. The copy's own rules aren't checked in such a run, since it replaces them. The rules file is written into the copy from the bytes that were checked, so a later `groundly index` without a folder applies the same rules. Without a rules file in the original, the copy has none. Rules that leave out every file empty the copy. An original that is empty without rules having caused it still fails, as today, but only while the copy holds files. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), a first copy of one is refused too. A bundle doesn't carry the rules file, because it holds only indexed files.

## Storage

`subject.db` goes to its next schema version and is upgraded in place, in the transaction that opens it. Topics, questions and evidence aren't touched.

| Table | Holds |
| --- | --- |
| `materials` | What the scan knows: source, relative path, sha256, size, time, whether the last scan found it |
| `index_outcomes` | What one index did with one material: representation, sha256, status, pages, chunks, error, time. Keyed by material and representation, deleted with the material. |

- Existing results become outcomes of the representation `default` at the material's sha256. A subject that was fully indexed is fully searchable after the upgrade, with nothing indexed again.
- `infra/subject_db.py` stays the one schema owner. `grounding`'s adapter may now read `index_outcomes` as well as `materials`, in its own transaction and never to write.
- `index.db` doesn't change.
- **9a:** import writes an outcome with each material row. Export lists the searchable files, which is what its list already means. A change recorded by a scan is therefore left out and reported, no longer refused. A change made since that scan is still refused with `materials` chosen. When the index lacks a listed file, the refusal now says "the index no longer holds 3 files of apd", because nothing changed.

## Acceptance: Must

**States**

1. For each row of [the state table](#what-a-files-state-means), one test on real SQLite files checks search, page read, headings, evidence, outline, counts and PDF link.
2. A run cancelled after the scan, and one whose RAG service dies on the first file: each unreached new or changed file is waiting, no search, page read or heading returns its old text, and the next run indexes it with nothing changed on disk and finds its evidence again. The same holds for files whose text the index lost. A source unplugged after the scan is indexed completely by the next run once it is back.
3. When the files left out hold the best matches in every channel, a search still returns `k` hits. Each channel alone, both sparse queries included, returns its full ranking without the left-out files, cut to its size.
4. A scan recorded while a search, a page read or a heading read waits for RAG: no passage of a file that stopped being searchable comes back, and the page read is refused, not empty. A file left out of a search that finishes indexing meanwhile is still counted as waiting.
5. An index rebuilt from empty reports its files as waiting until they are indexed, those on an unplugged source too. A failed and a skipped file keep their outcome.
6. A linked folder is replaced by an empty one and a run completes. No read returns its files. A run over another source follows. When the files return, they are searchable after a run that sends none of them to RAG.
7. After a file was deleted and its passages cleaned up, a run over another source doesn't scan its source.

**Every host**

8. A PDF link is saved, the file is ignored and the scan recorded. The link is a 404, and no search, page read, resource or heading returns text of the file through HTTP, the CLI, `/mcp` or the stdio relay. A topic that cites it still shows its stored passage, as removed and without a link.
9. `get_page` on a changed, a new, a failed and a skipped file names the cause, over HTTP, as a tool and as a resource. Past the last page of an indexed file it still returns an empty list.
10. The OpenAPI document, the MCP tools, the skills, the page's text and the CLI don't mention `stale`. The OpenAPI document, the types, the committed page build and the tool surface test match the code.
11. An agent lists the relay's tools while Core is off, Core starts, and `search` works.
12. `groundly export` with files waiting prints the notice, also with `-y`, and the bundle holds the searchable files only.

**Gates and page runs**

13. A topic whose only source is waiting is refused with `index_incomplete`, also when that file finishes indexing during the gate's search. With no file waiting, a topic without a source is refused with `below_relevance_cutoff`.
14. A question that cites a passage of a changed file, or of one the scan couldn't read, is refused with `sources_outdated`. When a file changes between the search and the commit, a map stores nothing, and of several questions only those that cite the file are refused. An unknown handle is refused with `index_incomplete` while files wait, and otherwise with `unknown_passage`.
15. `bench.topic_gate` and `bench.question_gate` pass their existing bounds, with as many topics and questions accepted and rejected as in the runs of 17 December.
16. The prompts of a map run and a write run carry the rule for `index_incomplete`, and a map run is refused when no file is searchable.

**Ignore rules**

17. A table of rules and paths, covering anchored, folder, `*`, `**`, `!`, bracket, escaped and non-ASCII patterns, the last also against a decomposed file name, gives the listed files. It holds `*` with `!*/` and `!*.pdf`, `a/**` with `!a/a.pdf`, and `lab[!1]`. Fixed exclusions hold against `!`. A pattern of many `*` against a name of 200 letters answers within a second.
18. Each fault fails the job with its file and, for a pattern, its line. With two faulty sources, both are named. The scan, the outcomes, the copy and the index are unchanged, and no model was loaded.
19. A faulty source that the student didn't name, but the run adds because its text was lost, also fails the job. An unplugged one doesn't.
20. `--copy` leaves ignored files out and writes the checked rules, and a faulty rules file leaves the previous copy in place. A faulty rules file in the copy doesn't stop the `--copy` that replaces it. Rules that ignore everything empty the copy, and an empty original without them is refused.
21. After a completed run, no table of `index.db` and no cached extraction holds text of an ignored file, one under a folder that can't be listed included.

**Upgrade and cost**

22. A `subject.db` of each earlier version, with a map, questions and evidence where that version had them, upgrades in place and reads back equal. An upgrade that fails halfway leaves the old file usable.
23. On `apd`, the APD queries return the same passages in the same order as before this phase. The median time of `search` as it ships, with reranking, is within 10% with 100 files left out of the time with none, measured in alternating rounds on one server.

**Page**

24. Browser tests cover the counts above the results, by the Files heading and beside Create topic map, the `waiting` status in the tree, their disappearance after a run, and a replaced file that reads as waiting and not as failed.

**Paul, during the build**

25. Once the counts, the gates and the prompts work: on a small course with some files waiting, start Create topic map. The agent leaves out the topics it can't source, stores the rest and says what is missing.

**Paul, before the merge**

26. On a copy of `apd`: edit a file, cancel the run, and read the notices in the CLI, on the page and in Claude Code. Then ignore a folder and see it leave.

## Acceptance: Later

These go into the issue "Phase 5b1: later" when the PR opens.

| Later | Until then |
| --- | --- |
| `ignored` as its own word in a job's output and summary | A file a rule newly leaves out prints and counts as `missing`. |
| The number of files still waiting, at the end of a cancelled or failed index job | `groundly subjects`, `search` and Material show it. |
| The sidebar line "12 files not read yet", after "Folder not connected" and before "No topic map yet", in the trouble tone | The sidebar shows its next line. Material and Map show the count. |

## Risks accepted

- A student or agent can overlook the counts and miss a passage. The alternative blocks the whole course.
- A rule written too broadly takes files out without an error. The job names each known file it takes out. Undoing the rule brings them back, at the cost of extracting them again.
- Ignoring a file doesn't withdraw passages the map or questions already cite. They stay visible there and travel in a bundle with the map. `--parts materials,index` leaves them out.
- A linked folder that a student really emptied keeps its passages in `index.db` until it holds a file again. No read returns them.
- The matcher was compared with Git on generated rules, not proven equal. Rules it can't read are refused.
- Until a run completes, questions whose passages are all in changed files can't be drawn.
- When a file that failed is deleted or ignored and the next run is cancelled, Material still lists it under "couldn't be read" until a later run ends without being cancelled. Fixing that needs a new field in the API.
- During a long run the page shows the counts as last read. It reads them again when the job ends or the window gets focus. Open search results change only when a job ends.
- The measurements are from one machine and one course.

## Left for later, by name

- 5b2: a second index, presets, switching, deleting, finding saved citations by text, and which index a bundle carries ([design](2026-12-22-v2-phase-5b2-several-indexes-design.md)). `evidence_confirmations` holds one handle per passage. 5b2 stores one per index, so `subject.db` is upgraded once more.
- 5d: `.groundly/config.toml` with OCR languages.
- [`safe-files`](2026-12-25-v2-phase-safe-files-design.md): a first `--copy` that fails says "the copy is unchanged".
- 9b: when a later folder of a copy job fails, the earlier copies aren't scanned until the next run ([issue 77](https://github.com/paulhondola/groundly/issues/77)).

## Left to the builder

- Names of columns, messages, ports and functions, and where the pattern matching lives, within the module rules.
- The wording of notices, as long as they give the count and the next step.
- How the map of scanned files, which `grounding` builds in several places, becomes one helper, since this phase changes each of them.
