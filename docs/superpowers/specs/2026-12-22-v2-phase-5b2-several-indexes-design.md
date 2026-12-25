# Groundly v2 Phase 5b2 — Several indexes per subject

**Design approved · 22 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 5b1](2026-12-22-v2-phase-5b1-current-files-design.md)

## Intent and scope

A subject can hold more than one index of the same files, each built a different way. One is active and serves everything. A student can try another and switch back without losing the map, the questions or the test history. This is the base that 5d and 5e add to. 5c works on whichever index is active.

| In 5b2 | Not in 5b2 |
| --- | --- |
| Two built-in presets, `default` and `fixed`, which differ in how they split text | Presets a user defines or edits |
| Building, listing, switching and deleting indexes | Comparing indexes side by side for a student |
| Saved citations found by their text in any index | Retrieval profiles: 5c |
| Both gates, exports and imports on the active index | Other OCR engines, and making the extraction step replaceable: 5d |

5b2 is built after 5b1 merges. It uses 5b1's outcomes per index and its definitions of **searchable**, **waiting** and **failed**. In the code an index is a *representation*.

## What was checked first

Apple M1 Pro, `apd` (201 files) and `passc` (15 files), real models. The fixed-size chunker uses 512 tokens with an overlap of 64.

**Do the gates' cutoffs hold on a fixed-size index?** Yes, so both keep them.

| Accepted | Structural (17 December) | Fixed-size |
| --- | --- | --- |
| Real topics | 126 of 127 | 126 of 127 |
| Topics of the other course | 4 of 127 | 1 of 127 |
| Real questions | 78 of 80 | 78 of 80 |
| New questions | 20 of 20 | 20 of 20 |
| Wrong citations | 8 of 350 | 7 of 350 |

**Can a citation saved from one index be found in another?** Yes, by its text.

| `apd`, looked up in the other index | Structural in fixed-size | Fixed-size in structural |
| --- | --- | --- |
| Passages | 2,187 | 1,213 |
| The text is on the same page | 100% | 100% |
| One passage holds the whole text, by the rule for short texts below | 98% | 79% |
| An identical passage exists | 43% | 78% |

| Other doubts | Result | Consequence |
| --- | --- | --- |
| Can RAG rebuild a page's text from the index alone? | Yes. All 964 pages of a real `index.db` equal the extracted text, using the stored passages and their spans. | No second copy of the text is stored. |
| Is the lookup fast? | 1,213 lookups took 77 ms in all, 2.4 ms for the slowest file. | Look up after a run and on a switch, without a job of its own. |
| Does a short text match by accident? | With its page deleted, a structural passage's text was still found elsewhere in its file for 89 of 1,027 passages. An identical passage was found for 45. Making texts under 100 characters fill whole lines lowers the 89 to 67. Every text is still found on its own page, and as many passages hold it. | Use that rule. |
| What does a second index cost? | `apd` in 56 s, against 257 s for a first index, because the extractions are cached (measured in 5a). Each index of `apd` is about 20 MB. | Building stays an explicit choice. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Number of indexes | At most one per preset, named after it. | Any number with free names: more to manage, and nothing a student needs. |
| What the gates use | The active index. | Always `default`: a student using another index would have to keep both up to date to write questions. |
| Saved citations | Valid by text, whichever index is active. | Valid by passage: when a file is edited while another index is active, two thirds of its untouched citations would read "changed" (1,155 of 1,752 on `apd`). |
| Handle after a switch | From any passage that holds the whole text. The gate checks and stores the passage that was cited. | Only from an identical passage: agents would search again for 57% of citations. |
| Updating an index that isn't active | It scans the folders, and says when that leaves the active index behind. | Update both: more work than was asked for. |

## Presets

A preset is a name, a title, a chunker and the chunker's settings, registered in RAG.

| Name | Title | Splits text |
| --- | --- | --- |
| `default` | Standard | By structure: headings, paragraphs, lists |
| `fixed` | Fixed-size | Into windows of 512 tokens that overlap by 64 |

- Core asks RAG for the list and treats the names as opaque. It knows only `default`, which a new subject gets. Adding a preset with a new chunker changes RAG only: the chunker and its registration.
- **A preset is offered to students only after both gate benchmarks pass on it.** One that doesn't pass can still be used by the benchmarks. The benchmarks can also build an index with exact settings, under a name no preset has.
- Each index records the chunker, its settings and its version. An index from before 5b2 records none and counts as `default` with today's settings, so it isn't rebuilt.
- **When a later Groundly changes what a preset means,** the index built before is outdated, and only its own next run rebuilds it:
  - Until then it stays searchable, can be switched to, and answers lookups. This differs from an index of another schema or embedding model, which can't be searched.
  - The cleanup after another index's run removes the same files from it and changes nothing else.
  - When its own run starts, RAG reports that it holds no file. All its files then count as waiting and are indexed again from the cached extractions. Files on an unplugged source wait until the source is connected.

## Building, switching, deleting

| Command | Effect |
| --- | --- |
| `groundly index apd [folder]` | Updates the active index, and only that one. So does "Read the folder again" on Material. A subject without an active index gets `default`. |
| `groundly index apd [folder] --index fixed` | Builds or updates `fixed`. The active index stays active. |
| `groundly indexes apd` | Lists the subject's indexes: name, title, which one is active, files searchable, waiting and failed, size. Then the presets it could still build. A subject called `use` or `delete` is named with `--subject`, as in `groundly cache`. |
| `groundly indexes use apd fixed` | Makes `fixed` active. |
| `groundly indexes delete apd fixed` | Deletes it after asking. `-y` skips the question. |

**Building**

- The index a job works on is settled when the job is requested, and a retry keeps it. An unknown name is refused before anything is queued, listing the known ones. Job lines name the index once a subject has two.
- The index is recorded together with the job's scan. A job that fails before that leaves no index behind.
- The job runs as [5b1 describes](2026-12-22-v2-phase-5b1-current-files-design.md#scanning-and-indexing), for its own index. The scan belongs to the subject, so files it finds changed become waiting in every other index too. If the active index has files waiting afterwards, the CLI says so: "the active index (Standard) now has 3 files waiting — run `groundly index apd`".
- The cleanup after a completed run removes the files that [5b1's cleanup](2026-12-22-v2-phase-5b1-current-files-design.md#scanning-and-indexing) removes from **every** index of the subject, and spares the ones it spares.
- While a subject has no active index, the first file that becomes searchable makes its index active, in the same transaction. No later build changes the active one. A failed or cancelled build leaves the active index as it was.

**Switching**

- It is one transaction, and it works while a job runs. A search or gate check already under way finishes on the index it started with, and a question or topic stored that way is valid. Its handles in the new index are looked up at the next completed run.
- It is allowed when the index is behind, and the reply says how many files wait. It is refused when the index has no searchable file, and when it doesn't exist.
- Before it commits, handles are [looked up](#saved-citations) for citations that have none in the new index. If RAG can't do that, the switch still happens, and those citations get their handles at the next completed run.

**Deleting**

- The active index can't be deleted: "Standard is active — switch to another index first". Neither can any index while the subject has a queued or running job. A search or gate check that started on an index deleted meanwhile fails with that cause and stores nothing.
- It takes three steps. One transaction checks that the index isn't active and that the subject has no job, and deletes its outcomes and handles. RAG then deletes its files. Last, its row goes.
- From the first step on, the index has nothing searchable, so a switch to it is refused. If RAG fails or the server stops, the index stays listed that way, and deleting it again finishes the work.
- The question says what is lost: "Delete the fixed-size index of apd? Building it again takes a new indexing run. The map, questions and tests stay."

## Saved citations

A citation keeps its immutable snapshot, as before. What changes is how Groundly tells whether it still holds.

- **Valid:** the snapshot was taken at the file's present revision, or its exact text was found in that revision by any index of the subject. Switching never changes this. A test may draw a question whose citations are valid.
- **Handle:** the file is searchable in the active index, and one passage there holds the whole text on that page. An identical passage is preferred, then the shortest, then the first.
- **Link:** the file is searchable in the active index, as in 5b1. It opens the page where the text was found.

**The lookup** is a RAG operation. Core sends a file, and for each citation its text and page. RAG rebuilds the pages from its stored passages and answers with the page and the handle, or that the text isn't there.

- The match is exact. A text of 100 characters or more may start and end anywhere on a page. A shorter one must fill whole lines. The same rule applies inside a passage.
- The citation's own page is tried first, then the others in order.
- Where stored spans don't fit their passage, only the passages' own texts are searched. An imported index can hold such spans.
- The reply carries the passage behind each handle. Core checks that it belongs to that file and revision and holds the text, and refuses the reply otherwise.

It runs at the end of each completed run, for every valid or changed citation without a handle in that run's index whose file is searchable there, and on a switch. It replaces today's revalidation by passage. A gate records the handles of what it stores.

Writing a file's outcome deletes the handles of that file in that index. A handle found by a lookup or a gate is stored only if that outcome is still the one read before asking RAG. So an index rebuilt with other settings never answers with the handles of its earlier passages, although the files are unchanged.

A handle an agent read before a switch may be unknown afterwards. The question gate then answers `unknown_passage`, or `index_incomplete` while files are waiting, as in 5b1, and its detail says that the course's index may have changed. A handle never means a different passage in another index, because it is a digest of the file, revision, position, page and text.

## The page and the agent

- **Material tab:** once a second index exists, Files starts with a choice of index: each one's title, with its waiting files. Choosing one switches. A refusal shows its cause and leaves the choice as it was. With a single index, nothing is shown.
- The choice comes from `subject.db`, so showing it starts no service.
- The file statuses, counts and search results on the page follow the active index.
- **MCP:** no tool is added and none takes an index. Agents always work on the active one.
- Two passages of a topic can have the same handle, when one window holds both. The `groundly-questions` skill says to cite such a handle once. It also says to cite the hit that holds a passage's text, where it now asks for a hit with the same text.
- `/api` gains the list of indexes, the list of presets, the switch and the deletion. The write routes follow the existing rules for `Host`, `Origin` and JSON bodies.

## Bundles

- An export carries the active index, and its manifest names the preset.
- An import accepts any preset this Groundly knows and makes that index active. An unknown one is refused by name.
- The import's citation check becomes a lookup: every citation that is current at its file's listed revision must be found by text in the staged index. The handles for the imported index come from that lookup, never from the bundle.
- A snapshot keeps its own handle, which the bundle gives. If the staged index holds a passage with that handle, its file, revision, page and text must equal the snapshot's, or the import is refused. This covers every snapshot, also one that isn't current. Otherwise a crafted bundle could block a real passage from ever being cited.
- 9a leaves out a confirmation without a handle, so its citation would read "changed" after the import. Now the handle may be empty and the confirmation is kept. The format number stays, and a bundle written by 9a still imports. A Groundly from before 5b2 refuses a bundle that names `fixed` or has such a confirmation.

## Storage

`subject.db` goes to its next schema version, upgraded in place.

| Data | Change |
| --- | --- |
| Indexes of a subject | New: name, title, time created, and which one is active. At most one is, enforced by the database. |
| Confirmations | Hold only the revision and page where a citation's text was found. |
| Citation handles | New: for each citation and index, the revision and the handle. Deleted with either, and when the file's outcome in that index is written. Several citations may have the same handle. |

- A subject with outcomes gets the index `default`, active if any file is indexed. A citation's handle in `default` is the one for its file's present revision: the snapshot's own, or its confirmation's. A citation with neither gets none.
- An index's folder stays `representations/<name>/`. `index.db` keeps its schema, so nothing is embedded again. The new settings go into the folder's `manifest.json`.
- `evidence` keeps recording the index its snapshot came from, as a name only. Deleting that index doesn't touch the snapshot.

## Acceptance

**Indexes**

1. On a subject with a map, questions and a test, `fixed` is built from the cached extractions alone, with no extraction started. Until the switch, searches and handles are unchanged. After it, every passage returned comes from `fixed`. After switching back, search results and handles are what they were.
2. Plain indexing updates only the active index, for either preset. The other one then reports the changed files as waiting, and none of their old text is returned after switching to it.
3. The first index becomes active with its first searchable file, for either preset. A second build that succeeds, fails or is cancelled never changes the active index.
4. Refused with their cause, changing nothing: an unknown preset, a switch to an index that is missing or has nothing searchable, deleting the active index, and deleting during a job. A deletion that stops after any of its steps leaves an index nobody can switch to, and repeating it finishes the work. When a switch and a deletion of the same index race, one of them is refused.
5. A switch while a search, a gate check and an index job are under way: each finishes on the index it started with, and nothing stored mixes two indexes.
6. After a completed run, no index of the subject holds text of a file that 5b1's cleanup removes.
7. An index whose recorded settings differ from its preset's stays searchable until its next run, which rebuilds it without extracting anything again. Afterwards no citation has a handle of an earlier passage. A completed run of another index leaves it searchable. An index from before 5b2 isn't rebuilt.

**Citations**

8. After a switch, a citation whose text is in the file is current, with the page it is on. It has a handle exactly when one passage of the active index holds the whole text.
9. A file is edited while `fixed` is active: citations whose text survives become current again, and those whose text changed read "changed". A short text that survives only inside a longer line reads "changed".
10. A citation confirmed through one index stays valid after switching to one that is behind, without a handle or link there, and its question can still be drawn.
11. A question citing a handle that came from a containing passage passes the gate, and the stored snapshot is the cited passage. Two citations held by one passage both show its handle.
12. An index with spans that don't fit its passages answers lookups without an error or a false match.
13. On `apd`, the share of structural passages with a handle in `fixed` is at least 97%, and all are found by text.

**Gates and benchmarks**

14. Both gate benchmarks take a preset and pass their existing bounds on `default` and `fixed`.
15. The 50 APD queries run on both indexes. The retrieval scores, build time and size of each are recorded, and `default`'s order of results hasn't changed.

**Bundles**

16. A subject with `fixed` active and citations saved from `default` survives an export and import: the imported index is active, the citations are current, and both gates work.
17. Each refused, with nothing placed: an unknown preset, a current citation whose text isn't in the bundled index, and a snapshot, current or not, that carries the handle of a different passage. A bundle written by 9a imports.

**Extension**

18. A test registers a third chunker as a preset in RAG and builds, switches to and searches its index. No file outside RAG names it.
19. The commit that adds the `fixed` preset, once the registry exists, touches only RAG and tests. Its diff is recorded for the thesis.

**Upgrade, page and hosts**

20. A `subject.db` of each earlier version upgrades in place, with its map, questions, citations and handles reading back equal. A failed upgrade leaves the old file usable.
21. Browser tests: no choice with one index, the choice with two, a switch that updates statuses and counts, a refused switch, and keyboard use. Material works at 375 px.
22. The OpenAPI document, the types, the client and the committed page build match. The MCP tools and their inputs are unchanged.

**Paul, before the merge**

23. On a copy of `apd`: build `fixed`, switch on the page, ask Claude Code for questions on a topic mapped under `default`, then switch back.

## Risks accepted

- An index that isn't active falls behind until it is updated by name.
- 2% of structural passages have no handle in `fixed`, and 21% the other way round. Agents search for those. Every switch looks them up again, which starts the RAG service if it isn't running.
- A text that is repeated elsewhere in its file keeps a citation valid after its own page is deleted: 6.5% of `apd`'s structural passages on files with pages, against 4.4% today.
- Changing what a preset means costs a rebuild, and files on an unplugged source stay out of search until it is connected. A subject imported without its files has to be imported again.
- The measurements are from one machine and two courses, and both use slides more than long prose.

## Left for later, by name

- 5c: retrieval profiles. The gates' own search settings then have to name channels, fusion and depth, which only have one value today.
- 5d: making the extraction step replaceable, in commits of its own before the first new engine, so each engine's cost can be counted alone.
- 5d: a citation counts as valid while its file's revision is the one it was taken at. With a second OCR engine, its text may be missing from the active index although the file is unchanged, and import would refuse such a bundle. 5d has to decide what valid means then. If that changes Core, it is counted against the extension claim.
- When a preset's meaning first changes: a bundle has to say which settings built its index.

## Left to the builder

- Names of tables, columns, routes, messages and functions, within the module rules.
- Whether the lookup and the page read share the code that rebuilds a page.
- The control used on Material, as long as it has a label and works by keyboard.
