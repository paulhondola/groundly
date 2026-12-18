# Groundly v2 Phase 6b — Question gate and question bank

**Design approved · 17 December 2026** · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 6a](2026-12-17-v2-phase-6a-topic-map-design.md) · [Parity matrix](../../v2/parity.md)

## Intent and scope

A student asks their agent for questions on a topic. The agent reads the topic and its passages, writes questions that cite passages by their handle, and submits them. Groundly checks each question on its own and stores the ones that pass, with their evidence. The map shows how many questions each topic holds.

6b also closes the points the 6a and PR 63 retrospectives left for this design.

| In 6b | Not in 6b |
| --- | --- |
| Handles in public results; `topic`, `submit_questions`, `remove_questions`; the question bank | Taking tests, grading, mastery, `progress`, `review_answers`: Phase 7 |
| Question counts on the map | Showing questions or answers on the page, which would spoil the tests |
| The `groundly-questions` skill | `groundly-grade`, and "test me" or "quiz me" as triggers: Phase 7 |
| Fixes to the topic gate, headings and the ranking lock | Page buttons that start an agent: Phase 8 |
| Browser tests of the subject page | Questions answered by writing code |

Until Phase 7 a student can have questions written but can't take a test. The skill says so.

## What was measured first

Apple M1 Pro, `apd` (200 files) with the real models.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Do v1's questions pass? (measured for 6a) | 78 of 80 pass. 11 of 350 wrong citations pass. | Keep v1's search: all channels fused, no reranking, top 20. |
| Do *new* questions pass? | A fresh agent wrote 20 on two topics: 20 pass, 19 of them in the top 5. | Top 20 has room. |
| Is a full call fast enough? | 50 questions: 1.1 s warm, 6.9 s at the longest allowed text. Batch and single searches find the same passages. | One batched call. |
| Does a map check block other searches? | Yes: a search waited 24 s during 80 topics and 44 s during 150. | Rerank in groups of 8 topics. The longest wait falls to 3.1 s, the 80-topic check grows from 24.3 s to 26.3 s, and no decision changes. |
| Can a browser test the built page? | Playwright for Python covered the drawer, a PDF link, an unplugged file, the narrow sheet and a stopped server in 5 s, after 13 s of setup. | Use it. |

Limits: one machine, one course for the new questions, one writer.

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| What an agent cites | The passage's handle. It names one passage of one revision, so an outdated citation is detected. | The `groundly://` uri: names a page, and the page may hold several passages. |
| Where a cited passage's text comes from | RAG looks handles up. Core stores what RAG returns, never what the agent sends. | Only passages the search returned: the other citations couldn't be stored or checked. |
| What fails a call | Each question passes or fails alone. | All or nothing, as for the map: one bad question would cost 49 good ones. |
| Questions whose passages changed | Keep and mark them, as topics are. | Delete them, as v1 did: fixing one slide costs good questions. |
| Re-mapping a topic that has questions | Refuse to delete or split it. | Delete its questions with it: breaks "a re-map never destroys questions silently". |
| Page tests | pytest and Playwright against the committed build and a real Core with stub models. | Component tests in the web project: they need Node and don't test the page students get. |

## Handles

Every passage in `search` hits, `get_page` and the `groundly://` resource carries `handle`, the 16 hex characters RAG already stores. The HTTP search and page replies carry it too. Passages marked `stale` keep theirs, but the gate refuses them.

A handle includes its file's revision, so editing a file gives every passage in it a new handle. Revalidation therefore also records the handle the exact text has in the new revision, beside the confirmed revision and page. A stored passage's **present handle** is:

| State | Present handle |
| --- | --- |
| `current`, file at the snapshot's revision | The snapshot's |
| `current`, confirmed in a later revision | The confirmation's. Null if it was confirmed before this version, until the next `groundly index` |
| `current`, but the file's last indexing failed or was skipped, so the index doesn't hold it | Null |
| `changed`, `removed` | Null |

## The question gate

The `grounding` module owns it. Its limits and search settings are constants of the gate.

**A question** has `kind`, `stem`, `handles`, and:

| Kind | Options | Answer key |
| --- | --- | --- |
| `single` | 2–6 | Exactly one correct |
| `multiple` | 3–8 | At least two correct and at least one wrong |
| `open` | None | `reference_answer` |

A `single` or `multiple` question may carry `code`, a block to ask about. `reference_answer` on those kinds is refused as `invalid_text`, and so is `code` or options on an `open` one.

Limits in characters: stem 500, code 2,000, option 300, reference answer 1,000. Text is stripped before it is checked and stored; code loses only blank lines at its start and end, because its indentation matters. An empty optional text counts as not given. Two stems or two options are the same when they match ignoring case and surrounding space.

**The call.** These faults reject the whole call before anything else, with `index` null:

| Reason | When |
| --- | --- |
| `unknown_topic_id` | The topic isn't in the map. |
| `not_a_leaf_topic` | The topic has subtopics. Questions belong on those. |
| `no_questions` | The list is empty. |
| `too_large` | More than 50 questions. |

**Each question** is then checked in this order, and its first fault is reported:

| Reason | When |
| --- | --- |
| `code_questions_unsupported` | `kind` is `code`. |
| `unknown_kind` | `kind` is none of the three. |
| `invalid_text` | A text is missing, empty, too long or not allowed for the kind. |
| `wrong_answer_key` | The number of options or of correct ones doesn't fit the kind. |
| `duplicate_option` | Two options are the same. |
| `wrong_citation_count` | No handle, or more than 5 different ones. Repeated handles count once. |
| `duplicate_question` | The topic already has this stem, or an accepted question earlier in the call does. |
| `bank_full` | The topic holds 200 questions, counting those accepted earlier in the call. |
| `index_incomplete` | A handle isn't in the index, and [the index is incomplete](#an-incomplete-index). Connect any unplugged source and finish indexing. |
| `unknown_passage` | A handle isn't in the index: mistyped, or its file was indexed again since. Search for its text. |
| `sources_outdated` | A cited passage's file changed or was deleted since it was indexed, or Core doesn't know it. Run `groundly index`. |
| `not_answerable_from_sources` | The search returned none of the cited passages. |

The rows down to `bank_full` are the structural checks. They need no model and no RAG call, so a call in which every question fails them never starts RAG. Of two questions in one call with the same stem, the second is a duplicate only if the first is accepted.

**The search** uses the stem, the code, and the correct options or the reference answer, joined by newlines. RAG fuses all channels without reranking and returns 20 passages. One cited passage must be among them. All questions of a call are searched in one batch. A file on an unplugged source is accepted, as in 6a. A subject whose index is missing or from an older version fails the tool, once a check needs the index, with today's message, which says to index it.

Every cited passage must exist and be current, and all of them are stored as evidence, although only one had to be found again. The gate shows that a question is well formed and about the passages it cites. It never shows that the answer key is right, and no text may say so.

**Storing.** As for the map: the search holds no transaction and no lock, and the commit runs under the subject's admission and takes SQLite's write lock before it reads. It then checks again:

- The topic is gone or has gained subtopics → the tool fails and nothing is stored: "topic 12 was removed or given subtopics while its questions were being checked — nothing was stored, call outline".
- A question has become a duplicate, or the topic is full → that question is rejected, with the same reasons.
- A cited file changed → the questions citing it are rejected as `sources_outdated`.
- The subject was removed → the tool fails naming it, and nothing is recreated.

The rest are stored in one transaction. Cancelling before the commit stores nothing.

The reply lists `accepted` (`index` in the call, new `id`) and `rejected` (`index`, `reason`, `detail` in plain words), each in call order. Rejections are a normal result, not a tool error. A call whose arguments have the wrong types, such as text for a list, or an option without `correct`, is a tool error and stores nothing.

## Questions and their evidence

Questions use 6a's evidence snapshots. Identical evidence is stored once, whichever gate stored it first. A snapshot is deleted only when neither a topic nor a question references it.

A question is marked **source changed** when none of its passages is current. It stays in the bank. Phase 7 decides whether tests use it. Revalidation covers passages that only questions cite.

If RAG ever returns a stored handle with another source, path, revision, page or text, the commit of either gate fails and stores nothing: "the index returned different text for a saved passage — nothing was stored".

## Changes to the topic gate

- **`topic_has_questions`**, a structural reason: the tree leaves out a topic that has questions, or gives it subtopics. `detail` gives the number of questions and says to keep the topic under its `id`, or to remove the questions first. `path` is the topic's stored titles when it was left out, and its path in the submitted tree otherwise. Renaming or moving the topic keeps its questions.
- **At the commit** the same rule is checked again, for questions stored during the search. A breach fails the tool as "the map changed while this one was being checked".
- **That error now covers any change to the stored map during the check**: ids, order, parents, titles and summaries. Before, only added and deleted topics counted, so one of two agents rewording the same map lost its work. A map written from an older `outline` but submitted later still replaces the newer one.
- **`index_incomplete`** replaces `below_relevance_cutoff` when nothing eligible reaches 1.0 and the index is incomplete. `sources_outdated` still comes first.
- **`score` and `nearest`** always describe the best *eligible* passage. Both are null when there is none, for every reason.
- **Ranking** runs in groups of 8 topics, so other searches get a turn between groups.

## An incomplete index

The index is incomplete when Core records a file as available and indexed, and the index doesn't hold that file at that revision. It happens while an index is rebuilt and after a rebuild was interrupted. Files that failed or were skipped don't count, because another run wouldn't add them. Core asks RAG which files it holds, and only when a question or topic is about to be rejected for `unknown_passage` or `below_relevance_cutoff`. The next `groundly index` completes it, once every source is connected: a rebuild can't read files on an unplugged one, so the message says to connect it first.

## Storage

`subject.db` moves to schema 3, upgraded in place from 1 or 2 in one transaction. Every material, topic, snapshot and confirmation is kept.

| Table | Holds |
| --- | --- |
| `questions` | id, topic, kind, stem, code, reference answer. Ids are never reused: Phase 7's answers will refer to them. |
| `question_options` | Question, order, text, correct |
| `question_evidence` | Question, snapshot, order. A snapshot in use can't be deleted. |
| `evidence_confirmations` | Gains the confirmed handle, null for rows from schema 2. The next index run fills it in, even when the file didn't change again. |

A topic that has questions can't be deleted: the foreign key refuses it, behind the gate's own check. `index.db` doesn't change, so nothing is indexed again.

`groundly remove` says that the questions are deleted too.

## Interfaces

**MCP**

| Tool | Behavior |
| --- | --- |
| `topic(subject, topic_id)` | What an agent reads before writing. Read-only, from `subject.db` alone, and never starts RAG. |
| `submit_questions(subject, topic_id, questions)` | The gate. |
| `remove_questions(subject, question_ids)` | Removes all of them or none, and returns the removed ids. An unknown id fails the tool and is named. An empty list is refused. Repeated ids count once. Marked destructive. Its description says to confirm with the student first, because a removal can't be undone. |
| `outline` | Adds question counts to `topics`, and `not_indexed` and `truncated` to headings. |

`topic` returns the title, summary, source-changed mark, parent (id and title), subtopics (id, title and counts), passages and questions. Each passage has its present handle, uri, source, path, page, heading, text, state and availability. Each question has its id, kind, stem and source-changed mark, never its options, code or answer. An unknown topic fails the tool: "topic 12 is not in apd's map — call outline for topic ids".

**Counts.** Each topic in `outline` and in the tree API has `question_count` and `changed_question_count`. A topic with subtopics has the sum of theirs.

**A uri is given only while it resolves to the stored text.** A stored passage's `uri` is null unless its state is `current` and its file's last indexing succeeded, in `topic` and in the tree API. While an index is incomplete a uri may not open yet. On the page, only a current PDF on a connected source is a link. This settles 6a's state table, which promised a link for every current passage.

**Headings.** `outline(subject, path)` adds `not_indexed`: files at or under `path` that Core found at the last scan but the index doesn't hold, because indexing failed, was skipped or hasn't finished. Core records a new file once it has been processed, so new files that an interrupted run never reached aren't listed, and the tool says so. The whole reply stays under 40,000 characters: up to 30,000 for `headings`, with at least one file always whole, even if that file alone is larger, and up to 10,000 for `omitted` and `not_indexed` together, `omitted` first. `truncated` is true when some of those paths didn't fit; the tool then says to ask for one folder at a time.

**HTTP.** The tree API gains the counts. No route submits, reads or removes questions.

**Core to RAG.** `POST /passages` takes up to 250 handles of one subject and returns the passages it holds, with their files and revisions. Core refuses a reply with a handle it didn't ask for, the same handle twice, or two revisions of one file. The gate's search uses the existing batch route. A question with a malformed handle is an `unknown_passage`, whatever the state of the index, and that handle never reaches RAG.

Traces carry at most counts, durations and outcomes, never a stem, option, answer, code, title or path.

Stems, options, answers and code are course data for every agent that reads them, and the tool descriptions say so.

## The page

- **Map.** A topic shows its count ("12 questions", "1 question"), and nothing at zero.
- **Panel.** It shows "12 questions, 2 from changed sources", without the second part at zero. With none it shows "No questions yet".

Nothing else about questions is on the page or in its API.

## Skills

`groundly skill` now handles `groundly-map` and `groundly-questions`. A v1 copy of `groundly-questions` counts as a different copy, so `install` asks before replacing it. `groundly-grade` is never touched. `install` ends by naming both things to say to the agent: map the course, then write questions on a topic.

`groundly-questions` is v1's text, adapted:

- It picks topics by `outline`'s counts, prefers those with few, and brings each to 10 questions unless the student names a number. A subject with no map is mapped first.
- It cites `handle`s, from `topic`, `search` or `get_page`. A passage in `topic` without a handle isn't cited: search for its text again.
- It acts on each rejection reason.
- It ends with how many questions were stored and dropped, says that tests aren't available yet, and that the check doesn't show the answer key is right.
- Its description doesn't claim "test me" or "quiz me", and it has no page-run steps.

`groundly-map` learns `topic_has_questions`, `index_incomplete`, `not_indexed` and `truncated`.

## Browser tests

`tests/browser` runs the committed page in Chromium, with Playwright for Python, against a real Core on a free port with stub models. `playwright` joins the root `dev` dependency group, so a student's install doesn't change.

The browser is a separate download (`uv run playwright install --only-shell chromium`, about 100 MB). Without it these tests skip locally, naming that command, and fail in CI. CI runs them in a job of their own. Firefox and WebKit join in Phase 10.

## Structure

- Questions live in `modules/grounding`, beside the map they share evidence with. Their rules are in `domain`, and their store has its own narrow port.
- Grounding keeps reading the `materials` table directly, instead of through the subjects module. Its checks and its commit must share one transaction. This is the one exception to module-owned rows, and it is read-only.
- Both gates pass `k` and `rerank` explicitly. When 5b adds search profiles, the gates must also fix channels, fusion and candidate depth. This is recorded among the points to settle before 5b.

## Acceptance

1. **Real questions.** On the same machine, the 80 saved v1 questions go through the shipped gate over MCP, on the saved maps without their rejected topics. At least 78 pass, and the only rejections are `not_answerable_from_sources`. The 20 new ones pass, all but at most one. Of 350 `apd` submissions carrying another topic's citations, at most 18 are accepted. A warm call of 50 questions takes under 10 s. The script is committed, the questions are not, and the results are recorded here.
   **Result, 17 December 2026, Apple M1 Pro with 16 GB, real models, `uv run --locked python -m bench.question_gate`:** one map rejected for `apd` (79 of its 80 topics kept) and none for `passc`, and both were accepted after the drop. 78 of 80 real questions passed (68 of 70 for `apd`, 10 of 10 for `passc`), and the 2 rejections were `not_answerable_from_sources`. 20 of 20 new questions passed. 8 of 350 wrong citations passed (2, 0, 1, 3 and 2 in the five rounds). The timed call of 50 questions took 1.1 s. Search waits are under item 2.
2. **Real map check.** The 6a acceptance script still passes, and during the `apd` check no search waits more than 5 s.
   **Result, same day and machine, `uv run --locked python -m bench.topic_gate`:** `apd` passed 79 of 80 topics (all rejections `below_relevance_cutoff`) and `passc` 47 of 47. The map of `apd` took 33.9 s to check warm. Batched and separate decisions agreed on all 80 topics, and neither foreign map was accepted. During the `apd` check, 13 searches ran one after another and the longest waited 4.3 s.
3. **Structure.** Every reason in both tables has a test, with each limit at its edge. Questions that fail structural checks reach no RAG call. v1's tests `test_structural_faults_are_rejected_and_nothing_is_stored`, `test_a_question_that_does_not_retrieve_its_citation_is_rejected` and `test_unresolvable_chunk_ids_are_named_in_the_detail` pass against v2; the last names the unknown handles.
4. **Present evidence.** Citing a passage of a changed, deleted or unknown file is `sources_outdated`. A file on an unplugged source is accepted, after a real index run that found the source missing, for both gates.
5. **Concurrency.** v1's `test_a_duplicate_stored_by_a_concurrent_session_is_rejected_not_stored_twice` passes. A topic deleted or split, a subject removed, a file changed and a call cancelled during the check each have the outcome above. For both gates, a removal waits for a commit that holds the subject's admission, tested with the real job runner.
6. **Re-mapping.** Leaving out or splitting a topic with questions is rejected, also when the questions arrive during the check. Renaming and moving it keeps them. A map reworded during another's check makes that one fail.
7. **Evidence life cycle.** Through real index runs: after an edit elsewhere in the file, `topic` gives the untouched passage's new handle and a question citing it is accepted. A question whose passages all changed is marked and counted, and its text is kept. Removing a question deletes only the evidence nothing else uses. Re-mapping keeps evidence that only questions use.
8. **Upgrade.** Schema 1 and 2 files open with every row intact. A confirmation from schema 2 gives a null handle, and the next index run fills it in without any file changing.
9. **Incomplete index.** With an indexed file missing from the index, an unknown handle and an unmatched topic are `index_incomplete`. With only a failed file missing they are not.
10. **Headings.** A failed file is listed in `not_indexed`. A folder whose headings and paths both overflow gives a reply under 40,000 characters with `truncated` set.
11. **Interfaces.** The three tools behave the same through `/mcp` and the stdio relay, and name the missing server when none runs. The tool surface test, OpenAPI and generated types match. `topic` never returns an option, code or answer, and no HTTP route does. No question text reaches a trace.
12. **Page, in the browser tests.** The files drawer with no map, with a map, when the map fails, and its remembered choice. A current PDF is linked; an unplugged, changed or removed one isn't, and each shows only its own message. A changed passage on an unplugged source shows both. Groundly stopped shows one message. Counts at zero, one, several and with changed sources. Markup in a title, summary or passage shows as text. At 375 px the panel opens, closes on Escape and returns focus.
13. **Skills.** The install, status, replace, decline, planted-link and uninstall tests cover both skills. `groundly-grade` is untouched.
14. **Parity.** The rows for `topic`, `submit_questions` and `remove_questions`, and the skill and tree rows, name their v2 tests.

## Risks accepted

- In a subject with 20 passages or fewer the search returns all of them, so it rejects no question. The other checks still apply. Real courses hold hundreds or thousands.
- About 3 in 100 wrong citations pass, as in v1. The student sees a question's passages only from Phase 7.
- The gate doesn't check that a question belongs to the topic it was submitted to.
- Duplicates are found by exact text, within one topic.
- A chunker change gives unchanged files new handles. Stored evidence stays valid, but `topic` would give handles the index no longer holds, and the gate would answer `unknown_passage`. No chunker change is planned before 5b.
- A topic holding 200 long questions makes a `topic` reply of up to about 100,000 characters. The largest bank today has 10 questions of about 110 characters.
- Between two groups of topics a waiting search usually, but not always, gets its turn first.

## Left for later, by name

From the 6a review: repeated rechecks of files whose text is gone, a revalidation that ignores cancelling and reports no failure, `outline` reading every passage to count them, refetching the tree on each focus, a retry control after a failed map, the prerequisites in the empty state, the topic buttons' pressed state and affordance, the panel's place at 768 px, and the drawer's border. The one-time rebuild for schema 8 already happened.

## Left to the builder

File names inside the module, SQL details, exact wording not quoted above, DTO names, styling within the existing components, and how the browser tests prepare their data.
