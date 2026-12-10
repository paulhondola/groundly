# Use Cases: Study Modes

Detail for [`groundly-spec.md`](../groundly-spec.md) §3. Actor: a **host agent** (MCP tools) conversing with the student. A learning session stays in the host plus Groundly's local page (decision 38).

## Topic tree (sub-project 2)

**Actor:** host agent (`outline`, `submit_tree`) building the map; student (`groundly serve`) reading it. Decision 41.
**Preconditions:** the subject is indexed under the current schema; for building, the host (Claude Code, Codex, Antigravity or another `.agents`-aware host) has the Groundly server connected and the skills installed (decision 47).

A roadmap-style map of a subject: big topics in course order, subtopics under each (exactly two levels), and for every node a short summary and the slides behind it. It lives in `store.db`, so it travels with bundles. No graph, no extra model (decision 37).

**Main flow**

1. **Set up, once.** Connect the server in your host (`claude mcp add --scope user groundly -- groundly mcp` in Claude Code, `codex mcp add groundly -- groundly mcp` in Codex, or `~/.gemini/config/mcp_config.json` in Antigravity); `groundly skill install` copies the three packaged skills (`groundly-map`, `groundly-questions` and `groundly-grade`) to `~/.agents/skills/` and to whichever of `~/.claude/skills/`, `~/.codex/skills/` and `~/.gemini/config/skills/` exist on your machine, and retires an old `~/.claude/skills/groundly/` copy after a prompt. Connecting stays a separate step because `skill install` never edits another tool's config. Bare `groundly skill` shows not installed / installed / out of date for each skill; `skill install` and `skill uninstall` prompt before replacing or removing unless `-y/--yes`.
2. **Trigger.** The student asks the host to map the course. If the tools are missing, the `groundly-map` skill gives the connect command and says to restart the host; if the subject is not indexed, it runs `groundly index`.
3. **Read.** The host calls `outline(subject)`: each indexed material with its page count, its pages' headings and how many of its chunks the current tree cites, plus the current tree with topic ids. No chunk text and no chunk ids.
4. **Think.** The host merges overlapping lectures, drops noise, orders big topics by course order and writes a summary (at most 500 characters) per node. Groundly does not filter headings.
5. **Submit.** The host calls `submit_tree(subject, tree)` with `[{id?, title, summary, subtopics: [{id?, title, summary}]}]`; list order is course order. The host cites nothing: Groundly retrieves on `title + "\n" + summary` with the reranker always on, and the hits at or above `TOPIC_RELEVANCE_CUTOFF` (1.0, up to 5) become the node's sources. The whole tree is accepted or rejected, in one transaction.
6. **Fix.** A rejection lists every failing node at once with a machine-readable reason (`empty_tree`, `invalid_text`, `unknown_topic_id`, `duplicate_topic_id`, `too_deep`, `too_large`, `below_relevance_cutoff`). A `below_relevance_cutoff` entry carries the top score and the nearest hit's filename, page and heading, so the host rewords in the course's terms. Structural failures are reported without running the search.
7. **Read the map.** `groundly serve [--port N]` (default 8765) prints the URL, opens the browser and serves every subject from one process on 127.0.0.1. A node opens a side panel (a sheet over the tree on a phone) with its title, "Not started", its summary and its sources (`file.pdf · p.17`). A PDF source whose file is stored opens it at that page, once per page; any other source, including a PDF exported without its materials, shows the cited chunk text. Re-running the flow is the same: the host sends back the ids it keeps, so topic ids survive.

**Alternate / error flows**

- **A1 — No tree yet:** the page shows the sentence to say to the host and notes that the skills must be installed.
- **A2 — A cited material was removed:** its citations go with it, the node stays and shows "sources removed — ask your agent to update the map". The next accepted submit restores or removes it.
- **A3 — Subject indexed before the tree tables:** search still works. Tree calls and the page report SQLite's own "no such table" message; no guard or migration is added (decision 41), and the fix is `groundly drop` then re-index once.
- **A4 — Imported bundle:** the tree arrives with `store.db`. Import refuses a bundle with no tree tables (exported by an older Groundly) or with dangling references or a tree deeper than two levels. Titles, summaries and chunk text are layer-3 data.

**Out of scope for this release:** progress (every node read "Not started" until tests on the page added mastery, decision 44), a generate-quiz button and deep links into the host, Claude Desktop setup, and any work at index time. The gate shows a topic is in the course; it never shows a summary is true, and nothing may call a summary verified.

**Acceptance criteria**

1. `outline` returns materials, pages, headings and the current tree, loads no model, and its reply reaches the host whole on a subject the size of apd.
2. A tree with a real topic is accepted, each node has 1–5 sources, and every source resolves to a document and page.
3. An off-topic node (e.g. "French Revolution") rejects the whole tree with `below_relevance_cutoff`, its score and nearest heading, and nothing is written.
4. Several bad nodes are all reported in one rejection.
5. Unknown and duplicate ids, a title over 200 or a summary over 500 characters, more than 1000 topics, and more than two levels are all refused.
6. Re-submitting with ids keeps those ids; a new node gets a new id; a deleted id is never reused.
7. Removing a cited material keeps the node, flagged, and the next submit restores its sources.
8. `store.db` carries the tree through export and import, `progress.db` is not in the bundle, and import refuses a bundle whose citations do not resolve.
9. `serve` binds 127.0.0.1, rejects a foreign Host header, loads no model and writes no rows to `store.db`. Each page path works: subject list, tree, empty state, flagged node, PDF at a page, chunk text for a non-PDF.
10. A title containing `<script>` in an imported bundle renders as text.
11. `groundly skill install`, `uninstall` and the bare status all work for each of the three skills, a replaced copy prompts unless `-y`, and a "no" skips only that file. **End to end on Claude Code:** with the server connected and the skills installed, "map my course" alone leads to an accepted tree. With the server not connected, the skill gives the connect command.
12. **Human review:** on a fully re-indexed apd, the skill builds a tree Paul recognises as the course against the issue's seven big nodes (Intro, POSIX Threads, Synchronization, Performance, OpenMP, MPI, Sockets & Distributed). The review is recorded with the criteria.
13. **Cutoff check before release:** Claude Code-written trees on apd and `passc` pass without wrongly rejected nodes piling up. Change the constant if they do.

**Recorded 2026-11-01 (Paul, Claude Code):** apd (14 big topics, 66 subtopics) and `passc` (9 big topics, 38 subtopics) were both mapped and accepted, every node with sources, and Paul reviewed the maps and reports they look right. The apd map goes beyond the seven big nodes where the course does: dense matrix, OpenMP tasking, Java threads, Raft, GPU. One apd node was rejected on the first submit and passed after rewording, and no pile-up of wrong rejections was reported, so the cutoff stays at 1.0. With the server not connected, the skill gave the connect command. Submit duration was not timed.

Criteria 1, 12, 13 and the end-to-end half of 11 are manual and recorded above. The rest have tests; criterion 10 is checked as "the page has no HTML-inserting sink", not by rendering a hostile bundle.

## Tests on the local page (sub-project 3, in progress)

**Actor:** host agent (`submit_questions`, `remove_questions`, `review_answers`, `progress`) writing and reviewing; student (`groundly serve`) taking the test. Decision 44; full design in [`2026-11-16-tests-on-the-page-design.md`](../superpowers/specs/2026-11-16-tests-on-the-page-design.md).
**Preconditions:** the subject has a topic tree.

**Main flow**

1. **Write.** The student asks the host for questions on a topic. The host searches the topic and writes single-answer, multiple-answer, code-reading (a choice question with a code block) or open questions, each citing 1 to 5 chunk ids.
2. **Gate.** `submit_questions(subject, topic_id, questions)` checks each question on its own: structure first, then that the cited ids resolve and that re-retrieving the question's own text finds one of them. Passing questions are stored; the rest come back with a machine-readable reason. Only a topic without subtopics takes questions.
3. **Take.** On the page the student picks a subtopic, a big topic or the whole course and a length of 5, 10 or 20. Groundly draws from the bank, unanswered and last-wrong questions first, and shows one question per screen with no answer key in the browser. On a choice question the student may **Check** one answer before submitting: `POST /api/subjects/{subject}/questions/{id}/check` returns whether it is right, the key and the question's cited sources, and records nothing; the page then locks that answer (decision 53, a lock kept by the page, not the server).
4. **Submit.** One request grades the choice questions and saves the attempt to `progress.db`; a check before it graded nothing that counts. The result shows the score, each right answer and its source page. An open answer waits for review.
5. **Review.** The student says "grade my test" (or presses **Grade now** on the result, below). The host reads the answers awaiting review with `review_answers`, judges each against its reference answer and cited chunks, and records a verdict and a comment that the result then shows.
6. **Mastery.** A topic is mastered at 9 or more correct of its last 10 graded answers, with at least 10. A big topic is mastered when all its subtopics are. The map shows each node's state.

**Alternate / error flows**

- **A1 — No questions in scope:** the page shows the sentence to say to the host, or, with a qualified ACP host, a **Write questions** button (below).
- **A2 — A cited material is removed:** a question left without citations is deleted; one that still cites another material stays.
- **A3 — A re-map would drop or subdivide a topic holding questions:** `submit_tree` rejects it with `topic_has_questions`; the host keeps the topic or removes its questions first.
- **A4 — A wrong question:** the result shows each question's number; the host removes it with `remove_questions`. Recorded answers stay.
- **A5 — A question removed while an open answer awaits review:** the answer becomes "cannot be reviewed" and counts nowhere.
- **A6 — Subject indexed before the question tables:** opening its `store.db` adds the empty tables in place.

**Out of scope:** live coding (code questions the student answers by writing code are refused at the door), a quiz asked in the chat, fixed tests written by the host, timers, partial credit. The gate shows a question is well formed and about its cited chunks; it never shows an answer key is right, and nothing may call a key verified.

**Acceptance criteria** (1–12, 5a, 5b and 14–16 met; 13 and 17 await Paul)

1. A well-formed question of each kind citing real chunks is stored; each structural fault is rejected with its reason and nothing is stored for that item.
2. A question citing an unknown chunk, or whose text does not retrieve any cited chunk, is rejected with `not_answerable_from_chunks`.
3. A batch with good and bad items stores the good ones and reports the bad ones.
4. A `code` kind is refused; a question on a parent topic is refused.
5. Removing a material removes each question whose only citations were in it and keeps a question that still cites another material.
5a. A version-1 `store.db` with a tree opens, gains the empty question tables, and keeps its materials, chunks and tree unchanged; the map page still shows it.
5b. A `submit_tree` that drops or subdivides a topic holding questions is rejected with `topic_has_questions` and its count, and nothing is written; after `remove_questions` the same tree is accepted.
6. The bank survives export and import; import refuses a bundle with dangling question references or a malformed question; `progress.db` is not in the bundle.
7. A drawn test contains no key and no reference answer anywhere in the response.
8. Submitting grades single and multiple answers correctly, including a multiple answer that is right only when the set matches exactly, and writes one attempt in one transaction.
9. A `POST` with a foreign or missing `Origin`, a non-JSON body, an unknown question id or an option from another question is refused and writes nothing.
10. The draw prefers unanswered, then last-wrong questions, and spreads across subtopics.
11. Mastery holds at its boundaries: 9 graded answers, 10 with 8 correct, 10 with 9 correct, a parent with one subtopic not mastered.
12. The page still loads no model and writes no rows to `store.db`; a stem, option or code block containing `<script>` renders as text.
13. **Human review:** Paul sits a 10-question test on apd in a desktop and a phone-width window and reports it reads well.
14. An open answer is saved as awaiting review, is excluded from the score and from mastery, and the result is marked provisional.
15. A recorded verdict appears on the result with its comment as text, the score stops being provisional, and mastery now counts the answer.
16. A second verdict for the same answer and an unknown answer id are refused, and a call with one bad verdict records none.
17. **End to end on Claude Code:** "write me ten questions on OpenMP reductions", then a test on the page, then "grade my test", with no other instruction.

## Page chores (decisions 46, 55, 57, 58, 62)

**Actor:** A student using the local or paired Groundly page. The serving machine runs the student's supported local CLI with its existing login. On macOS and Linux the page uses a registered ACP profile. The criteria below describe the Phase 1 target.

**Main flow**

1. In the subject list, select **Create topic map** for a course whose materials are indexed. In the topic panel, select **Write questions** when the topic or one of its subtopics has fewer than ten questions. On a provisional test result, select **Grade now**.
2. On the first run, the page shows provider, model, and effort and waits for **Run**. The adjacent switcher always shows the selection. An accepted start remembers the provider and its model and effort in this browser. Subsequent actions use the displayed settings immediately. A practice test is drawn from stored questions.
3. The page shows steps derived from tool events, a **Stop** action, and the terminal outcome. Reloading reconnects to the active run. The course card moves to the ready list once its map exists and offers **Open topic map** after the run.
4. Every map, question, and verdict still goes through the respective MCP gate. Map creation accepts only an indexed subject with no tree. The private map session scopes the four tools to that subject and forces the first-map transaction to preserve an existing winner.

**Alternate flows**

- An absent or incompatible CLI leaves the manual host prompt available. A stale provider, model, or effort requires a new selection. The page identifies a sign-in or startup failure and keeps the original provider unless the student changes it.
- If a web run is working, a further click queues behind it, up to 10 waiting, in click order; the header's status pill lists the waiting runs with **Remove** (decision 59), and a subject waiting for its map shows **Waiting** with a **Remove from queue** button. A click matching a working or waiting chore is refused (`already_queued`), an 11th waiting run too (`queue_full`). Each queued run re-checks at start and spawns nothing if it no longer applies. Stop and timeout preserve completed writes. A failed map with no accepted tree remains eligible to retry. A course with an outline beyond the host's limit can still be mapped from the host chat using **Copy prompt**.
- A subject without indexed chunks must be indexed before the map action is offered. An existing tree, a full question scope, or the absence of pending reviews refuses the corresponding run.

**Acceptance criteria**

1. An available supported CLI appears from the serving process's PATH independently of connected MCP clients. The paired page uses the serving machine's inventory. Unsupported selections, hosts, and request bodies spawn nothing.
2. First-use confirmation, keyboard operation, narrow screens, reduced motion, and exact reuse after reload work. Browser storage failure still allows launching. Switching providers restores separate saved settings.
3. On a course the size of apd, a real page run creates a two-level map. A concurrent external write during topic retrieval is preserved. Scoped tools cannot access another subject or overwrite the winning map. The page refreshes for a committed map even when Stop arrives first.
4. A real **Write questions** run can populate a thin topic. A drawn test with a written answer can be submitted and reviewed via **Grade now**. The page refreshes the question count and verdicts from storage.
5. The runner stays ephemeral, passes only validated options, and fails closed at its tool boundary. The page opens no direct model connection. Groundly stores no provider credentials and writes no course rows from its REST views.
6. A click while a run works queues it; up to 10 wait and start in click order, one at a time. A click matching a working or waiting chore is refused `already_queued` and an 11th waiting run `queue_full`. A waiting run re-checks at start and spawns nothing if it no longer applies, failing with that reason into the recent outcomes. The page, a paired phone's included, follows the next run without a reload, and **Remove** takes a waiting run off the queue.
7. Discovery, queueing and dispatch use one trusted registry. An unqualified profile cannot launch a protected chore. The student can still use a manual prompt. A new profile with existing capabilities works without editing the picker.
8. An isolation violation fails the run independently of any already committed result. A reported unasked action disqualifies the tested configuration. A provider label or signed-in CLI alone never proves enforcement.

See the [Phase 1 qualification and regression checks](../superpowers/specs/2026-12-06-01-architecture-design.md) and [original switcher design](../superpowers/specs/2026-11-27-web-agent-switcher-design.md).

## Ideas, not planned

- **Coding challenges** — code questions checked by running a reference solution in a subprocess runner (timeout, tempdir, argv exec). Most tractable for Python courses. Until a runner exists, no code question may enter `store.db`.
