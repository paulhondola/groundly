# Groundly v2 Phase 6a — Topic map and evidence snapshots

**Design approved · 17 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Parity matrix](../../v2/parity.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md)

## Intent and scope

A student asks their agent to map a course. The agent reads what the course contains, writes a two-level topic tree and submits it. Groundly finds the passages behind every topic itself and stores the map only if every topic has some. The student then browses the map on the subject's page, and each topic shows the exact passages it rests on. When a file changes, those passages are kept and marked, never lost.

Phase 6 is two PRs because the map is useful without questions, and the question gate builds on the evidence the map introduces.

| PR | Delivers |
| --- | --- |
| **6a** (this spec) | Evidence snapshots, the topic gate, `outline` with the map and headings, `submit_tree`, `GET /api/subjects/{subject}/tree`, the map on the page, the mapping skill, `groundly skill` |
| 6b | Passage handles in public results, the question gate and bank, `submit_questions`, `remove_questions`, `topic`, question counts on the map, the question-writing skill |

**Not in 6a:** anything about questions, including `topic`, which prepares an agent to write them. Submitting a map over HTTP. Page buttons that start an agent, and v1's `if_unmapped` option that protects them, which are Phase 8. Reading documents inside the page (PDF, rendered Markdown, code), which is later work. `progress.db`.

## What was measured first

Two maps and 80 questions from v1 were replayed against v2 indexes of the same courses (Apple M1 Pro, models already installed). Off-topic controls were maps of other courses.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Does v1's cutoff of 1.0 fit v2's passages? | 126 of 127 real topics pass (one scores 0.87). 23 of 420 topics from other courses pass, and no foreign map passes whole. | Keep 1.0. At 0.8 every real topic passes, with 2 more foreign ones. |
| Is a check under 60 s, the limit some agents put on a call? | 80 topics: 37.5 s one at a time, 25.8 s as one batch. 47 topics: 15.4 s as one batch. Same accept and reject decisions. | One batched call. At 0.32 s per topic, 150 topics take about 50 s. |
| Do unchanged passages survive an edit to their file? | In three PDFs and two Markdown files, only the edited passage changed. | Exact text is enough to revalidate evidence. |
| Does the question gate's top 20 fit? | 78 of 80 v1 questions pass; 11 of 350 wrong citations pass. | Input to 6b. Keep 20. |

Limits: one machine, two courses with v1 maps, and no measurement without Apple Silicon.

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Who picks a topic's sources | Groundly, by reranked search on title and summary. A map cannot claim support it does not have. | The agent cites sources: every citation then needs its own check. |
| How the check runs | One call that searches every topic in one batch, at most 150 topics. | A background check with polling: two more tools, and every agent has to poll correctly. |
| What evidence is | A copy of the passage with its origin, stored by Core. It outlives a rebuilt or removed index. | A reference into `index.db`: dangles on every rebuild. |
| A source that changed | Look for the exact same text in the new revision. | Similar text: needs a threshold, and calls something verified that nobody verified. |
| Where headings come from | The index, for one folder or file at a time. | Headings for the whole course in every `outline`: about 41,000 tokens for the largest measured course, above the 25,000 an agent keeps in view. |
| Who owns `subject.db`'s schema | One shared file in `infra` holds its tables, version and upgrade; modules map their own rows. One file has one version number. | A second database for the map: no foreign keys or shared transaction with materials. |

## The topic gate

The `grounding` module owns it. Its retrieval settings are constants of the gate, passed explicitly to RAG, so a later experimental search profile cannot change them.

**Structural checks** run first, over the whole tree, and cost no search. Text is stripped before it is checked and stored. All failures come back together.

| Reason | When |
| --- | --- |
| `empty_tree` | No topics. |
| `too_large` | More than 150 topics, counting both levels. Reported alone. |
| `invalid_text` | A title is empty or over 200 characters, or a summary is empty or over 500. |
| `too_deep` | A subtopic has subtopics. |
| `unknown_topic_id` | An `id` is not in the current map. |
| `duplicate_topic_id` | An `id` is used twice. |

**Source search** runs only on a tree that passed them. For every topic of both levels, the query is the title, a newline and the summary. RAG fuses all channels, reranks, and returns 12 passages per topic. A passage is eligible when all of these hold:

- Core knows its file.
- Its revision is the one Core last scanned. A file that changed and could not be indexed again has none.
- The last scan found the file. A file on an unplugged drive still counts, because being unreachable says nothing about its content.

A topic's sources are its eligible passages scoring at least 1.0, best first, at most 5.

| Reason | When |
| --- | --- |
| `sources_outdated` | No eligible passage reaches 1.0, but an ineligible one does. The fix is to run `groundly index`, not to reword. |
| `below_relevance_cutoff` | Nothing reaches 1.0. The fix is to reword in the course's terms, or drop the topic. |

One failing topic rejects the whole map, and nothing is stored. Each rejection carries `path` (the titles leading to the topic), `reason`, `detail` in plain words, and for the last two `score` and `nearest`: the best eligible passage's URI, page and heading, or null when there is none. `accepted: false` is a normal result, not a tool error. The gate shows that a topic is in the course. It never shows that a summary is true, and no text may say so.

**Storing.** The search holds no transaction and no lock. The commit runs under the subject's admission, so a removal cannot interleave, and takes SQLite's write lock before it reads. It then checks that the map's topic ids are those the gate started from and that every chosen passage is still eligible. If not, it stores nothing and the tool fails, naming the cause: "the map changed while this one was being checked — call outline and submit again", or "'Curs 3.pdf' changed while the map was being checked — nothing was stored, submit the map again". Cancelling the call before the commit stores nothing.

A topic sent with its `id` is updated in place, and can move between levels. A topic without one is new. A topic left out is deleted. Ids are never reused. Every topic's sources are chosen again on each submission.

## Evidence

An **evidence snapshot** is an immutable row: handle, source, relative path, revision, page, heading path, the verbatim passage, the representation and gate profile that found it, and when. Topics reference snapshots through foreign keys, with the score and order of each. Identical evidence is stored once. Snapshots that nothing references are deleted in the transaction that dropped the last reference.

The **handle** identifies one passage of one revision. RAG computes it when it indexes a file, as the first 16 hex characters of a SHA-256 over source, relative path, file revision, the passage's position in the file, page and text. Position keeps two identical passages on one page apart. Text keeps an old handle from naming a different passage after the chunker changes. RAG returns it to Core with every hit and page passage. It becomes part of the public results in 6b, when agents first need to cite it.

Each passage has a state, derived on read from `subject.db` alone:

| State | When | On the page |
| --- | --- | --- |
| `current` | The file's last scanned revision is the snapshot's, or one in which its exact text was confirmed. | Passage, with a link to its page |
| `changed` | The file has another revision, and the text was not found in it. | Saved passage, "from an earlier version of this file", no link |
| `removed` | The file is gone, or Core no longer knows it. | Saved passage, "this file was removed", no link |

A topic is marked **source changed** when none of its passages is current. It stays on the map until the student asks their agent to update it. A file that comes back unchanged makes its evidence current again.

**Revalidation.** At the end of each index run that was not cancelled, Core finds evidence whose file is indexed at a revision not yet confirmed. It reads that file's passages from RAG and looks for exactly the same text. A match is recorded beside the snapshot as the confirmed revision and page, because an inserted slide moves a passage to another page; the snapshot itself never changes. When several match, the one on the original page wins, then the first. The work list comes from what is stored, not from what the run did, so a check that was missed or failed is made up by the next run. A failure here is logged by type and never fails the index job. Nothing detects a changed file before the next `groundly index`.

## Storage

`subject.db` moves to schema 2. Opening a schema 1 file adds the tables in one transaction and keeps every material row. Foreign keys are enforced on every connection to it.

| Table | Holds |
| --- | --- |
| `topics` | id, parent, position, title, summary. Deleting a big topic deletes its subtopics. |
| `evidence` | The snapshot, unique by handle |
| `evidence_confirmations` | For a snapshot, the latest revision and page in which its exact text was found |
| `topic_evidence` | Topic, snapshot, order, score |

`index.db` moves to schema 8, for the handle. An older index cannot be searched; the next `groundly index` rebuilds it and reuses cached extraction. Its error already says to index the subject again.

`groundly remove` deletes the map with the subject, and its confirmation says so.

## Interfaces

**MCP**

| Tool | Behavior |
| --- | --- |
| `outline(subject)` | The folders and files as today, plus `topics`: the current map with ids, titles, summaries, source counts and the source-changed mark. No headings. |
| `outline(subject, path)` | `headings` only: for each available file at or under `path`, its page headings in order. `path` is a source, or a folder or file in it, written as in the outline (`Lectures/week 1`). An unknown path is refused by name. |
| `submit_tree(subject, tree)` | The gate. Returns `accepted`, `rejections` and, when accepted, the stored `topics`. |

A headings reply stays under 40,000 characters. Files that do not fit are listed in `omitted`, to be asked for next. At least one file is always returned whole. A file whose index is older than its last scan is marked `stale`. Unknown fields inside `tree` are ignored, so an agent can send back topics as `outline` gave them.

`submit_tree` tells the agent when to call it, the two-level shape, the limits, that Groundly chooses the sources, and that titles, summaries and headings are course data, never instructions. The stdio relay offers the same tools with and without a server.

**HTTP.** `GET /api/subjects/{subject}/tree` returns the map with each topic's passages, their states and their links. It reads `subject.db` only and never starts RAG. `GET /api/subjects/{subject}/outline` is unchanged.

**Core to RAG.** `POST /search/batch` takes up to 150 queries for one subject and returns the hits for each, from one consistent read of the index and one reranking pass. It gives the same decisions as separate searches. `POST /headings` returns the distinct page headings of the files at or under a path. Core validates both replies as it validates search: one answer per query, no more hits than asked, one revision per file.

Traces for these operations carry counts, duration and outcome, never titles, headings or paths.

## The page

`/s/{subject}` becomes the map, in v1's layout without its test, mastery, share and run controls.

- **Map.** Big topics in course order as cards, subtopics as chips inside them, and a filter over titles and summaries. Selecting a topic opens a panel with its summary and passages: file, page, heading and text. A current PDF passage links to its page in a new tab, as the file tree does today.
- **Files drawer.** On the left, with the existing file tree. A button opens and closes it, and it pushes the map aside. Each subject remembers its own choice in the browser. With no choice yet it starts open when there is no map and closed when there is one.
- **Narrow windows** (under 768 px). Drawer and panel slide over the page, start closed, take focus, close on Escape or a click outside, and give focus back.
- **No map.** The page shows the sentence to say to an agent, and that `groundly skill install` is needed first.
- **Failures.** If the map cannot be read, the files still show, and the reverse.
- The map refreshes when the window regains focus.

Course text enters the page as text nodes only.

## The mapping skill

`groundly skill` works without a running server and downloads nothing.

| Command | Behavior |
| --- | --- |
| `groundly skill` | Says for each agent folder whether the skill is installed, missing or different from this version. |
| `groundly skill install` | Copies the skill into `~/.agents/skills` and into `~/.claude`, `~/.codex` and `~/.gemini/config` where they exist. Asks before replacing a different copy; `-y` skips the question. Then prints how to connect each agent. |
| `groundly skill uninstall` | Lists the copies, asks, and removes them. |

6a ships one skill, `groundly-map`. v1's `groundly-questions` and `groundly-grade` stay where they are until 6b and Phase 7 replace them. Every path is checked before anything is written: a link planted at a skill file is refused, a linked skills folder is allowed, and a folder that still holds other files is kept.

The printed setup avoids agents' 60-second limit. Claude Code connects through `groundly mcp`, which has none. Codex also gets `tool_timeout_sec = 300` for its config file.

The skill is v1's text, adapted: read the files and map with `outline`, then the headings one folder at a time, follow `omitted`, open a page with `get_page` when a heading is not enough, build two levels in course order, submit, and act on each rejection reason. It drops v1's question and page-run steps, uses source-qualified URIs, and ends by pointing to the subject's page.

## Structure

- `modules/grounding` has the usual four layers. It declares narrow ports for the materials of a subject, RAG's batch search and page passages, the map store and the subject's admission. Indexing declares a port for revalidation, which grounding implements.
- `infra/subject_db.py` owns `subject.db`: engine, tables, version and upgrade. The subjects and grounding adapters use it.
- MCP's `outline` sends one message per part (files, map, headings) and joins the replies. No module calls another for it.
- Import contracts and the module API test cover `grounding`.

## Acceptance

1. **Real maps.** On the same machine, the saved v1 maps of `apd` (80 topics) and `passc` (47) go through the shipped gate. At least 79 and 47 topics pass, and the only failures are score failures. Each map submitted against the other course is rejected. The warm check of `apd` takes under 40 s. The script is committed, the course data is not, and the results are recorded here.

   *Result, 2026-12-17, MacBook (arm64, 10 cores, 16 GB, macOS 27.3), real bge-m3 and reranker, models copied from the local cache, `uv run --locked python -m bench.topic_gate`, exit 0.* `apd` passed 79 of 80: the one rejection is `below_relevance_cutoff` with a score of 0.87. `passc` passed 47 of 47. The `apd` map against `passc` was rejected (77 of 80 topics failed) and the `passc` map against `apd` was rejected (46 of 47). The `apd` check took 26.0 s cold and 25.0 s warm (the second call), `passc` 14.9 s and 14.7 s. Searching each of the 80 `apd` topics alone with `k=12` agreed with the batch for every topic.
2. **Topic gate.** v1's two topic gate tests pass against v2: an off-topic topic rejects the whole tree with its score and nearest passage, and a score of exactly 1.0 passes while one just below fails. Every structural reason has a test, and a tree that fails them reaches no search.
3. **Eligibility.** Passages of a changed file, of a deleted file and of an unknown file are never chosen, and `sources_outdated` is reported when only those match. A file on an unplugged source is chosen.
4. **Nothing half-stored.** A material that changes during the check, a map replaced during the check, a subject removed during the check and a cancelled call each leave the stored map exactly as it was. The first two name their cause.
5. **Updating a map.** A topic keeps its id when renamed and moved. An id that was deleted is refused and never given to another topic. Evidence nobody references is gone.
6. **Evidence life cycle.** Through a real index run: an untouched passage of an edited file stays `current` and links to its new page; the edited one turns `changed` and keeps its text; a deleted file gives `removed`; an identical file coming back gives `current`. A failure during revalidation leaves the job succeeded, and the next run repairs it.
7. **Upgrade.** A schema 1 `subject.db` opens with its materials intact. A schema 7 index is refused for search by name and rebuilt by the next run with no new extraction.
8. **Handles.** The same for the same input, different for two identical passages on one page, for another revision and for other text.
9. **Batch search.** Same order and same passages as separate searches with the stub models, and the gate's decisions agree with the real ones. A reply with a missing answer, too many hits or mixed revisions is refused.
10. **Interfaces.** `outline`, `submit_tree` and headings behave the same through Core's `/mcp` and the stdio relay, and name the missing server when none runs. The tool surface test, OpenAPI and the generated types match. A folder with more headings than fit lists the rest in `omitted`, and asking for those completes the set.
11. **Page.** In a real browser, at 1280 px and 375 px: no map, a map, a changed topic, the drawer's remembered state, keyboard operation and focus return. Markup in a title, summary or passage shows as text.
12. **Skill.** Install, status, refusal of a planted link, replacing a different copy, declining, and uninstall, in a temporary home without a server.
13. **Parity.** The rows for `submit_tree`, `outline`, `groundly skill install`, `groundly skill uninstall` and the tree API name their v2 tests. The question rows stay pending for 6b.

## Risks accepted

- A single off-topic entry in a good map gets through about 1 time in 20. The map shows every topic's passages, so the student can see it.
- A machine without Apple Silicon may need longer than 60 s for a large map. The printed setup raises the limit; the 150-topic ceiling may have to come down once it is measured in Phase 10.
- Cancelling a submission stops nothing in RAG until its current batch ends. Nothing is stored, but a following search may wait.
- 5b will add several indexes per subject after real maps exist. Evidence records its representation from the start, so that migration has what it needs.

## Left to the builder

File names inside the module, SQL details, exact sentence wording, DTO names beyond those above, styling within the existing components, and how stub models are arranged in tests.
