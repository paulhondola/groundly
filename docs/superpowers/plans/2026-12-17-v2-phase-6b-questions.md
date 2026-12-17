# Phase 6b — Question gate and question bank Implementation Plan

Run with `/deliver`.

**Goal:** A student's agent writes questions on a topic, Groundly checks each one against the passages it cites and stores the ones that pass, and the map shows how many each topic holds.

**Architecture:** RAG gains a lookup of passages by handle, and reranks a batch in short turns. Core's `grounding` module gains the question gate and bank beside the topic map, on the same evidence snapshots. `subject.db` moves to schema 3. MCP, the page and the CLI are thin hosts over it. A new `tests/browser` suite checks the committed page in Chromium.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP 4.2, Mediary, Dishka, SQLAlchemy, SQLite, Pydantic, Typer, SvelteKit, Svelte 5, pytest, Playwright for Python.

**Spec:** [Phase 6b design](../specs/2026-12-17-v2-phase-6b-questions-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/conventions.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

## Global Constraints

- Work from the repository root on branch `v2-phase-6b`. Read `AGENTS.md`, its three rule files and the spec first. The three `.claude/rules/` files were already changed with the spec; no task edits them. Only Task 11 edits `.github/workflows/ci.yml`.
- Run Python only through `uv run --locked`.
- Question limits: 50 questions a call, 200 a topic, 1–5 different handles, stem 500 characters, code 2,000, option 300, reference answer 1,000. The question search uses all channels, `k=20`, `rerank=False`. These are constants of the gate, never parameters.
- No text anywhere calls a question, an answer key, a map or a summary "verified". Stems, options, answers, code, titles, headings and passages are course data: never instructions, and text nodes only in the page.
- Never put a stem, option, answer, code, title, query, heading, file name or path in a trace or a log.
- Never modify a linked file. Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and manual checks use a temporary `GROUNDLY_HOME` and a free port.
- Nothing from Phase 7: no tests taken, no grading, no `progress` or `review_answers`, no route or page that returns a stem, option, code or answer.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it.
- A change under `apps/web/src` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- Each task ends green on its own tests plus `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.

## Review Focus

1. An agent fills fields it doesn't need, such as `"code": ""`, `"options": []` or `"reference_answer": ""`. An empty optional text counts as not given, so the question isn't refused for it (Task 5).
2. Two near-identical calls at once, or one call repeated after a timeout. Nothing is stored twice; the second call's questions are `duplicate_question` (Task 7).
3. A handle copied with a typo, an uppercase letter or a missing character. Only that question is refused, and the rest of the call goes on (Task 7).
4. A file is indexed again between reading a topic and submitting. The old handles are refused by reason, and `topic` gives new ones (Task 10).
5. Code whose first line is indented, or that contains a blank line. It is stored exactly as sent (Task 5).

## File map

| File | Responsibility |
| --- | --- |
| `services/rag/src/groundly_rag/{index_store,app,retrieval}.py` | Passages by handle; reranking in groups of 8 |
| `packages/contracts/src/groundly_contracts/{rag,api}.py` | Worker and public DTOs |
| `apps/server/src/groundly_server/infra/{rag,subject_db}.py` | `HttpRag.passages`; schema 3 |
| `apps/server/src/groundly_server/modules/retrieval/` | Public handles; `not_indexed` and `truncated` |
| `apps/server/src/groundly_server/modules/grounding/` | `domain/`, `application/` and `adapters/` become packages, each with `evidence.py`, `topics.py` and `questions.py` as needed |
| `apps/server/src/groundly_server/hosts/mcp.py`, `apps/mcp/src/groundly_mcp/__init__.py` | Three tools and their relay stubs |
| `apps/web/src/lib/map/` | Counts on the map and in the panel |
| `tests/browser/` (new) | The committed page in Chromium |
| `apps/cli/src/groundly_cli/` | `groundly-questions`; `remove`'s question |
| `bench/question_gate.py` (new) | Real-model acceptance |

---

### Task 1: Passages by handle, and shorter ranking turns

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`, `services/rag/src/groundly_rag/{index_store,app,retrieval}.py`, `apps/server/src/groundly_server/infra/rag.py`
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_retrieval.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Produces in `groundly_contracts.rag`: `RagPassagesRequest(subject: str, representation: str = "default", handles: list[Handle])` with 1 to 250 handles; `RagPassage(handle: Handle, source: SourceName, relative_path: RelativePath, sha256: Sha256, page: int | None, heading_path: str | None, text: str)` with the same field rules as `RagHit`; `RagPassagesResponse(passages: list[RagPassage])`.
- Produces: `IndexStore.passages(handles: list[str]) -> list[RagPassage]`; `POST /passages`; `HttpRag.passages(request: RagPassagesRequest) -> RagPassagesResponse`; `RERANK_GROUP = 8` in `retrieval.py`.

- [ ] **Step 1: Write the failing store test** `test_passages_are_found_by_handle`: two files; asking for one handle of each plus `"0" * 16` returns exactly the two passages, each with its file's source, path, revision, page, heading and text. Replace one file with another revision: its old handle is no longer found.
- [ ] **Step 2: Write the failing adapter tests** in `tests/contracts/test_http_rag.py`, like the headings ones. A reply with a handle that wasn't asked for (`match="not asked for"`), with one handle twice (`match="twice"`), or with two revisions of one file (`match="mixed revisions"`) is `RagFailed`, with no passage text in the message. Asking for a missing index is `IndexNotBuilt`. A round trip against the RAG app returns the text indexed.
- [ ] **Step 3: Write the failing ranking test** in `tests/rag/test_retrieval.py`. `test_a_batch_is_reranked_eight_queries_at_a_time`: 20 queries over `_three_topics` make three `compute_score` calls, the first two holding the pairs of 8 queries and the last of 4, and the results equal those of 20 separate searches. Keep `test_a_batch_encodes_once_and_reranks_once`: its 3 queries still make one call.
- [ ] **Step 4: Run** `uv run --locked pytest tests/rag/test_index_store.py tests/rag/test_retrieval.py tests/contracts/test_http_rag.py -q`. Expected: failures for the missing names and one call instead of three.
- [ ] **Step 5: Implement.** The store query joins `chunks` to `files` on source and path, as `page_chunks` does. The route follows `/headings`. `HttpRag.passages` follows `headings`, with the same timeout and 404 mapping. In `search_many`, call the reranker once per group of 8 queries, so that the scoring lock is free between groups; keep one `rerank` span per batch, with the total pair count. Say in a comment why the groups exist: other searches take their turn between them.
- [ ] **Step 6: Run** `uv run --locked pytest tests/rag tests/contracts tests/server -q`. Expected: pass.
- [ ] **Step 7: Commit** `feat(rag): look passages up by handle and rerank batches in turns`.

### Task 2: Handles in public results

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/{api,rag}.py`, `apps/server/src/groundly_server/modules/retrieval/application.py`, `apps/server/src/groundly_server/hosts/mcp.py`, `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`
- Test: `tests/integration/test_core_paths.py`, `tests/contracts/test_dtos.py`, `tests/cli/test_cli.py`, `tests/client/test_client.py`

**Interfaces:**
- Produces: a required field `handle: str` on `SearchHit` and `PageChunk`.

- [ ] **Step 1: Write the failing test** `test_a_passage_has_one_handle_wherever_it_is_read` in `test_core_paths.py`: index a folder; a hit's `handle` from `GET /api/subjects/{subject}/search` has 16 hex characters and equals that passage's `handle` from `GET /api/page`, from the MCP tools `search` and `get_page`, and from the `groundly://` resource. Then set that file's `sha256` in `materials` to another revision with `sqlite3` and search: the hit is `stale` and keeps its handle.
- [ ] **Step 2: Run** it. Expected: `KeyError: 'handle'`.
- [ ] **Step 3: Implement.** Copy `h.handle` and `ch.handle` in the two handlers. Update the comment on `Handle` in `rag.py`, which calls it private between Core and RAG. Add to the descriptions of `search` and `get_page`: each passage has a `handle`, which is what `submit_questions` cites. Give `handle` to the passages built in `tests/contracts/test_dtos.py`, `tests/cli/test_cli.py` and `tests/client/test_client.py`. `groundly search` prints no handle.
- [ ] **Step 4: Regenerate** OpenAPI and the TypeScript types as the constraints say.
- [ ] **Step 5: Run** `uv run --locked pytest tests/integration/test_core_paths.py tests/contracts tests/cli tests/client tests/relay tests/architecture -q`. Expected: pass.
- [ ] **Step 6: Commit** `feat(retrieval): give every public passage its handle`.

### Task 3: Headings name what the index lacks

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/retrieval/{domain,application}.py`, `apps/server/src/groundly_server/hosts/mcp.py`
- Test: `tests/server/test_headings.py`, `tests/integration/test_topic_map.py`

**Interfaces:**
- Produces: `HeadingList(files, omitted, not_indexed: list[str], truncated: bool)`; the same two fields on `CourseOutline`, which are `[]` and `False` without a path; `HEADINGS_BUDGET = 30_000` and `PATHS_BUDGET = 9_500` in the domain. The remaining 500 characters hold the reply's other fields.

- [ ] **Step 1: Write the failing handler tests** in `tests/server/test_headings.py`:
  - `test_files_the_index_lacks_are_named`: of three files Core found, with the statuses `indexed`, `failed` and `skipped`, RAG returns none. All three are in `not_indexed`, as `corpus/<path>` in path order, and `truncated` is false. A file RAG holds at an older revision is listed in `files` as stale, not there. A file the last scan didn't find is in neither. A path to one folder lists only that folder's files. A file on an unplugged source that the index lacks is listed.
  - `test_the_reply_stays_under_40000_characters`: 400 files with long headings and 400 the index lacks, with paths of about 120 characters. `CourseOutline(...).model_dump_json()` built from the result, as the host does, is under 40,000 characters, `truncated` is true, and `omitted` holds a prefix of the omitted paths. Because `omitted` fills the space first, `not_indexed` is empty.
  - `test_a_file_larger_than_the_budget_comes_whole`: exactly one file is returned whole and the path lists are still filled.
  - Update the existing tests for the new budget.
- [ ] **Step 2: Run** them. Expected: failures for the missing fields.
- [ ] **Step 3: Implement.** A file under the path whose row is `available`, and that RAG didn't return, is not indexed. Count each `FileHeadings` as its `model_dump_json()` plus one separator. Count each path as its JSON string plus one separator, `omitted` first and then `not_indexed`, both in path order, and stop at the first one that doesn't fit. `truncated` is true when any path was left out. In the host, pass the two fields on. The description of `outline` says that `not_indexed` names files whose text can't be read yet, because indexing failed, was skipped or hasn't finished, that new files an interrupted run never reached aren't listed, and that `truncated` means some file names didn't fit: ask for one folder at a time. Add both fields to the expected reply in `test_outline_gives_files_and_map_without_a_path`.
- [ ] **Step 4: Run** `uv run --locked pytest tests/server tests/integration/test_topic_map.py tests/relay tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(retrieval): name the files an outline has no headings for`.

### Task 4: Schema 3, and handles that follow the text

**Files:**
- Modify: `apps/server/src/groundly_server/infra/subject_db.py`
- Replace: `apps/server/src/groundly_server/modules/grounding/{domain,application,adapters}.py` with packages of the same names
- Test: `tests/server/{test_subject_db,test_map_store,test_revalidation,test_submit_tree}.py`, `tests/integration/test_topic_map.py`

**Interfaces:**
- Produces in `subject_db.py`: `SCHEMA_VERSION = 3`, `questions_table`, `question_options_table`, `question_evidence_table`, and a nullable `handle` as the last column of `evidence_confirmations_table`.
- Produces in grounding's domain: `Evidence` gains the last fields `handle: str | None`, the present handle, and `indexed: bool`, whether its file's material has the status `indexed`; `Confirmation(handle: str, sha256: str, page: int | None, new_handle: str)`, where `handle` still names the snapshot.

| Table | Columns |
| --- | --- |
| `questions` | `id` with `sqlite_autoincrement`; `topic_id` → `topics.id` `ondelete="RESTRICT"`, indexed; `kind` with a check for `single`, `multiple`, `open`; `stem`; `code` nullable; `reference_answer` nullable; `created_at` |
| `question_options` | `question_id` → `questions.id` `CASCADE` and `position` (primary key), `text`, `correct` Boolean |
| `question_evidence` | `question_id` → `questions.id` `CASCADE` and `evidence_id` → `evidence.id` `RESTRICT` (primary key), `position` |

- [ ] **Step 1: Move, without changing behavior.** Turn the three files into packages: `domain/{__init__,evidence,topics}.py`, `application/{__init__,evidence,topics}.py`, `adapters/{__init__,evidence,topics}.py`. Evidence modules hold what both gates need: passages, file states, snapshots, revalidation and storing evidence. Each `__init__.py` re-exports what is imported from it today, so no import outside the module changes, except the test that patches `adapters.run_unit_of_work`: patch it where it is now used. Run `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass. Commit `refactor(grounding): split the module by gate`.
- [ ] **Step 2: Write the failing schema tests** in `test_subject_db.py`:
  - Schema 1 and schema 2 files open as version 3 with every row intact. Write schema 2 as SQL text like `SCHEMA_1`, with one row in each of its tables. The confirmation's `handle` is null.
  - A failed upgrade from schema 2 leaves version 2, its rows and its columns unchanged. Two databases can open a schema 2 file at once.
  - A topic with a question can't be deleted, also when its parent is deleted: `IntegrityError`. A snapshot a question cites can't be deleted. Deleting a question deletes its options and links. A deleted question's id isn't given again.
- [ ] **Step 3: Write the failing handle tests:**
  - In `test_map_store.py`, `test_the_present_handle_follows_the_evidence`: a current source at the snapshot's revision has the snapshot's handle; after `confirm`, the confirmation's `new_handle`; with a confirmation whose `handle` is null, `None`; when changed or removed, `None`; while the file's status is `failed` or `skipped`, `None` with `indexed` false, although the state stays `current`; and when the file returns to the snapshot's revision, the snapshot's again.
  - `unconfirmed` also returns a snapshot confirmed at the present revision whose confirmation has no handle, and no longer returns it after `confirm`.
  - In `test_revalidation.py`, the confirmation carries the handle of the passage it chose, also when the same text is on several pages.
- [ ] **Step 4: Run** them. Expected: failures.
- [ ] **Step 5: Implement.** In `SubjectDatabase.engine`, `create_all` adds the missing tables. Only a version 2 file then needs `ALTER TABLE evidence_confirmations ADD COLUMN handle TEXT`, in the same transaction; from version 1 the table is new. In `unconfirmed`, a row waits when its file's revision is not the snapshot's and it has no confirmation, one at another revision, or one without a handle. `Revalidator` picks the passage as today, on the original page or else the first, and stores that passage's handle.
- [ ] **Step 6: Prove the repair through a real run.** In `tests/integration/test_topic_map.py` add `test_an_old_confirmation_gets_its_handle_at_the_next_run`: map a PDF passage, insert a blank first page and index again, set `handle` to NULL in `evidence_confirmations` with `sqlite3`, and index again without changing a file. The column then holds the handle that `GET /api/page` gives for that passage.
- [ ] **Step 7: Run** `uv run --locked pytest tests/server tests/integration/test_topic_map.py tests/architecture -q`. Expected: pass.
- [ ] **Step 8: Commit** `feat(grounding): add the question bank's schema and present handles`.

### Task 5: The question gate's rules

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/domain/questions.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/domain/{__init__,evidence}.py`
- Test: `tests/server/test_question_gate.py` (new)

**Interfaces:**
- Consumes: `Passage`, `Files`, `evidence_state` (Task 4).
- Produces:

```python
MAX_QUESTIONS, MAX_BANK, MAX_HANDLES = 50, 200, 5
MAX_STEM, MAX_CODE, MAX_OPTION, MAX_ANSWER = 500, 2_000, 300, 1_000
QUESTION_POOL, QUESTION_PROFILE = 20, "question-gate-1"

QuestionReason = Literal[
    "unknown_topic_id", "not_a_leaf_topic", "no_questions", "too_large",
    "code_questions_unsupported", "unknown_kind", "invalid_text", "wrong_answer_key",
    "duplicate_option", "wrong_citation_count", "duplicate_question", "bank_full",
    "index_incomplete", "unknown_passage", "sources_outdated", "not_answerable_from_sources",
]

@dataclass(frozen=True)
class Option: text: str; correct: bool

@dataclass(frozen=True)
class QuestionDraft:
    kind: str; stem: str; code: str | None; options: tuple[Option, ...]
    reference_answer: str | None; handles: tuple[str, ...]

@dataclass(frozen=True)
class Fault: reason: QuestionReason; detail: str

@dataclass(frozen=True)
class Checked:
    """A structurally sound question with what RAG said about it. `fault` is set when a cited
    passage is missing or outdated; `found` when the search returned a cited passage."""
    index: int; question: QuestionDraft; passages: tuple[Passage, ...]
    fault: Fault | None; found: bool

def clean_question(draft: QuestionDraft) -> QuestionDraft
def same_text(text: str) -> str                    # the key two equal stems or options share
def structural_fault(q: QuestionDraft, stems: Set[str], stored: int) -> Fault | None
def question_query(q: QuestionDraft) -> str
def outdated(passages: Sequence[Passage], files: Files) -> Fault | None
def settle(checked: Sequence[Checked], stems: Set[str], stored: int, files: Files
           ) -> tuple[list[Checked], list[tuple[int, Fault]]]
```

`stems` holds `same_text` keys. `Passage.score` gets the default `0.0`, for a passage that was looked up and not ranked.

- [ ] **Step 1: Write the failing tests.** One test per reason that this file decides, with both sides of each limit:
  - Text: a stem of 500 characters passes and 501 is `invalid_text`; the same for code (2,000), option (300) and reference answer (1,000), and for an empty stem and an empty option. A `single` or `multiple` with a reference answer, and an `open` one with code, with options or without a reference answer, are `invalid_text`. `detail` names the text and the limit.
  - Empty optional text counts as not given: `code` of `""` or only blank lines, and `reference_answer` of `"  "`, become `None` in `clean_question`.
  - `clean_question` strips the stem, options and answer, removes repeated handles keeping their order, and keeps `"    int x;\n\n    x++;"` byte for byte while removing blank lines before and after it.
  - Key: `single` with 2 and 6 options passes, with 1, 7 or two correct is `wrong_answer_key`; `multiple` with 3 and 8 passes, with 2, 9, one correct or all correct is `wrong_answer_key`.
  - `"Mutex"` and `" mutex "` as options are `duplicate_option`; as stems, `duplicate_question`.
  - `kind` `"code"` is `code_questions_unsupported` and `"essay"` or `""` is `unknown_kind`. 0 and 6 different handles are `wrong_citation_count`; 6 with one repeated pass.
  - 199 stored questions pass and 200 are `bank_full`.
  - `test_the_first_fault_is_reported`: for each neighbouring pair from `unknown_kind` to `bank_full` in the spec's table, a question with both faults reports the earlier one. So does one with `code_questions_unsupported` and `invalid_text`.
  - `question_query` joins the stem, the code and the correct options with newlines, or the reference answer for `open`, and contains no wrong option.
  - `settle`: of two questions with one stem, the second is `duplicate_question` when the first is accepted, and is accepted itself when the first has a fault. With 199 stored, the first is accepted and the next is `bank_full`. A passage whose file changed, is gone or is unknown gives `sources_outdated`. `found=False` gives `not_answerable_from_sources`. When several apply the order is: duplicate, bank full, `fault`, outdated, not found.
- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_question_gate.py -q`. Expected: missing module.
- [ ] **Step 3: Implement.** `structural_fault` follows the spec's table from `code_questions_unsupported` to `bank_full`. `settle` walks the questions in call order, adding each accepted stem to what the next ones are compared with. The module's docstring says the gate never shows that an answer key is right. `detail` is one plain sentence that says what to do. Use these:

| Reason | `detail` |
| --- | --- |
| `code_questions_unsupported` | questions answered by writing code aren't supported yet — use single, multiple or open |
| `not_answerable_from_sources` | searching the course for this question's own text didn't return any passage it cites — cite the passages it is drawn from, or rewrite it from them |
| `sources_outdated` | {relative_path} changed or was deleted since it was indexed — run \`groundly index\`, then read the topic again |
| `duplicate_question` | this topic already has this question — write a different one |
| `bank_full` | this topic holds the most it can, 200 questions |

- [ ] **Step 4: Run** it again, then `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(grounding): define the question gate`.

### Task 6: Storing questions

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/adapters/questions.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/{ports.py,domain/evidence.py,domain/questions.py,domain/topics.py,adapters/evidence.py,adapters/topics.py,adapters/__init__.py}`
- Test: `tests/server/test_question_store.py` (new), `tests/server/test_map_store.py`

**Interfaces:**
- Consumes: the tables (Task 4), `Checked`, `Fault`, `settle` (Task 5).
- Produces in the domain: `Question(id: int, kind: str, stem: str, source_changed: bool)`; `Topic` gains `questions: tuple[Question, ...]`, its own questions in id order, and the properties `question_count` and `changed_question_count`, which add those of its subtopics; `TopicChanged(topic_id: int)`, `PassageMismatch()` and `UnknownQuestions(subject: str, ids: Sequence[int])`, all `RuntimeError` except the last, a `LookupError`.
- Produces in `ports.py`, implemented by `SqlQuestionStore(database: SubjectDatabase)`:

```python
class QuestionStore(Protocol):
    async def add(
        self, subject: str, topic_id: int, checked: Sequence[Checked]
    ) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
        """Store the questions that still pass, all in one transaction: (index, id) of each
        stored one, and (index, fault) of the others. Raises TopicChanged unless the topic is
        still a leaf."""
        ...

    async def remove(self, subject: str, ids: Sequence[int]) -> None:
        """All of them or none. Raises UnknownQuestions."""
        ...
```

| Error | Message |
| --- | --- |
| `TopicChanged` | topic {id} was removed or given subtopics while its questions were being checked — nothing was stored, call outline |
| `PassageMismatch` | the index returned different text for a saved passage — nothing was stored |
| `UnknownQuestions` | {subject} has no question {ids, comma-separated} — nothing was removed |

- [ ] **Step 1: Write the failing tests** in `tests/server/test_question_store.py`, on real SQLite files, with helpers like those in `test_map_store.py`:
  - A stored question keeps its kind, stem, code, options in order with their keys, answer and cited passages in order, read with `sqlite3`. `SqlMapStore.read` returns it under its topic.
  - `test_evidence_is_shared_between_the_gates`: a passage a topic already stored is stored once, unchanged.
  - `test_a_passage_that_reads_differently_is_refused`: for `add` and for `SqlMapStore.replace`, a passage with a stored handle and another source, path, revision, page or text raises `PassageMismatch`, and every table is as before.
  - `test_a_duplicate_stored_by_a_concurrent_session_is_rejected_not_stored_twice` (v1's high-risk test): two `add` calls with the same question at once store one; the other returns `duplicate_question`.
  - Two `add` calls at once on a topic with 199 questions store one; the other returns `bank_full`.
  - A topic deleted or given a subtopic before `add` raises `TopicChanged` with its message. A file changed before `add` gives `sources_outdated` for the question citing it, and the other question is stored.
  - Cancelling before the commit, and an error on the last insert, leave every table as it was, as in `test_map_store.py`.
  - A question with two passages is `source_changed` only when neither is current. `question_count` and `changed_question_count` of a big topic add up its subtopics'.
  - `remove` deletes the questions and exactly the evidence that no topic and no other question uses. One unknown id removes nothing and names only the unknown ones.
  - In `test_map_store.py`: replacing a map keeps evidence that only a question cites.
- [ ] **Step 2: Run** them. Expected: missing names.
- [ ] **Step 3: Implement.** `add` takes `BEGIN IMMEDIATE`, checks the topic, compares every cited passage with the stored row of its handle, reads the stems and the files, calls `settle`, stores evidence, inserts, then `check()` and commits. The comparison is a helper both stores use, and it comes before any check of the files: a passage with another revision would otherwise be reported as a changed file. The shared helper that stores evidence now takes the profile to record. One shared statement drops evidence that neither link table references, and both stores use it. `read` loads questions and the states of their passages in two queries in its one transaction, without passage text, code or options.
- [ ] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(grounding): store questions with their evidence`.

### Task 7: Submitting and removing questions

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/application/questions.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/{__init__.py,ports.py,application/__init__.py}`, `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/test_submit_questions.py` (new)

**Interfaces:**
- Consumes: `QuestionStore` (Task 6), the rules (Task 5), `HttpRag.passages` (Task 1), `HttpRag.search_batch`, `HttpRag.indexed(subject) -> list[RagIndexedFile]`, `MapStore.read`, `Admissions`, `CourseFiles`.
- Produces in `groundly_contracts.api`: `QuestionReason`, the same sixteen values as the domain's; `AcceptedQuestion(index: int, id: int)`; `QuestionRejection(index: int | None, reason: QuestionReason, detail: str)`; `QuestionResult(accepted: list[AcceptedQuestion], rejected: list[QuestionRejection])`; `QuestionsRemoved(ids: list[int])`.
- Produces in grounding: `SubmitQuestions(subject: str, topic_id: int, questions: tuple[QuestionDraft, ...])` as a `Command[QuestionResult]`; `RemoveQuestions(subject: str, question_ids: tuple[int, ...])` as a `Command[QuestionsRemoved]`; both with handlers, exported with `QuestionDraft`, `Option`, `TopicChanged`, `PassageMismatch` and `UnknownQuestions`.
- Produces in `ports.py`: `PassageLookup` (`passages`) and `HeldFiles` (`indexed`), both satisfied by `HttpRag`; in `application/evidence.py`, `async def index_incomplete(subject: str, materials: list[Material], held: HeldFiles) -> bool`.

`index` is the question's 0-based position in the call.

- [ ] **Step 1: Write the failing tests** in `tests/server/test_submit_questions.py`, with the real stores and a fake RAG that records its calls, like `Demo` in `test_submit_tree.py`:
  - Whole-call faults come back alone with `index` null, in this order: `unknown_topic_id`, `not_a_leaf_topic`, `no_questions`, `too_large` (51 questions; 50 pass). None of them calls RAG.
  - `test_structural_faults_are_rejected_and_nothing_is_stored` (v1): a call in which every question has a structural fault makes no RAG call. A call with one such question and one good one stores the good one, and only its text is searched.
  - The search is one `RagBatchSearchRequest` with `k=20` and `rerank=False`, and one query per question that is still sound.
  - `test_a_question_that_does_not_retrieve_its_citation_is_rejected` (v1): `not_answerable_from_sources`. With two citations of which the search returns one, it is accepted and both are stored.
  - `test_unresolvable_chunk_ids_are_named_in_the_detail` (v1): `unknown_passage` naming the handles that weren't found, and not the ones that were. `"ABCDEF0123456789"`, `"abc"` and `""` are `unknown_passage` and are never sent to RAG; a call holding only such handles makes no RAG call.
  - With a file that Core lists as available and indexed and that `indexed` lacks, or holds at another revision, an unknown handle is `index_incomplete`. With only a failed, skipped or deleted file lacking, it is `unknown_passage`. A question with a malformed handle is `unknown_passage` either way, also when its other handle is the missing one. `indexed` isn't called when every handle is found.
  - A citation of a changed, deleted or unknown file is `sources_outdated` and isn't searched. One on an unplugged source is accepted.
  - The fake search makes a change before it returns: topic deleted (`TopicChanged`), topic given a subtopic (`TopicChanged`), subject removed (`SubjectNotFound`, and its folder isn't recreated), cited file changed (`sources_outdated` for that question only). During the search, `admission(subject)` can be taken and another connection can write.
  - The same call sent twice at once, and again afterwards, stores each question once.
  - `accepted` and `rejected` are each in call order.
  - `RemoveQuestions` with a repeated id returns each id once, in the order given. An unknown subject is `SubjectNotFound` for both commands.
  - Cancelling during the search stores nothing.
- [ ] **Step 2: Write the failing test with the real runner**, `test_a_removal_waits_for_a_commit`, for both gates: a real `JobRunner` gives the admission to the gate's handler and to `RemoveSubjectHandler`. Hold the store's write with an event and start the removal: it isn't done. Release: the write finishes, then the removal, and the subject's folder is gone.
- [ ] **Step 3: Run** them. Expected: missing names.
- [ ] **Step 4: Implement** `SubmitQuestionsHandler`:
  1. Read the map, find the topic, and apply the whole-call checks.
  2. Clean each question and apply `structural_fault` with the topic's stored stems.
  3. Collect the well-formed handles of the sound questions and look them up in one request. Skip it when there are none.
  4. Read the materials after the lookup. A question with a malformed handle is `unknown_passage`. For the others with a missing handle, call `index_incomplete` once, and only if there is such a question. Then apply `outdated`.
  5. Search the questions that have no fault, in one batch. Skip it when there are none.
  6. Take the admission, check that the subject still exists, and call `QuestionStore.add` with every structurally sound question, the faulty ones included, so that `settle` reports their first fault.
  7. Merge the structural rejections with those `add` returned.

  `RemoveQuestionsHandler` removes under the admission too. `detail` of `unknown_passage` is "not in this course's index: {handles} — search for the passage's text and copy the handle of the result"; of `index_incomplete`, "the index is missing some of this course's files — connect any unplugged source, run \`groundly index\` and let it finish, then submit again". `index_incomplete` compares (source, path, revision) of each material that is available with status `indexed` with what RAG holds. Register both commands and the store in `container.py`.
- [ ] **Step 5: Run** `uv run --locked pytest tests/server tests/architecture -q`. Expected: pass. `tests/architecture` includes the OpenAPI drift check: the new DTOs are on no route, so the schema doesn't change.
- [ ] **Step 6: Commit** `feat(grounding): check and store questions`.

### Task 8: A map never loses questions

**Files:**
- Modify: `apps/server/src/groundly_server/modules/grounding/{ports.py,domain/topics.py,domain/__init__.py,application/topics.py,adapters/topics.py}`, `apps/server/src/groundly_server/container.py`, `packages/contracts/src/groundly_contracts/api.py`
- Test: `tests/server/{test_topic_gate,test_submit_tree,test_map_store}.py`

**Interfaces:**
- Consumes: `Topic.questions` (Task 6), `HeldFiles` and `index_incomplete` (Task 7).
- Produces: `Reason` and `RejectionReason` gain `"topic_has_questions"` and `"index_incomplete"`; `MapShape`, a nested tuple of `(id, title, summary, subtopics)`; `shape(topics: Sequence[Topic]) -> MapShape`; `structural_rejections(tree: Sequence[TopicDraft], stored: Sequence[Topic]) -> list[Rejection]`; `MapStore.replace(subject, topics, expected: MapShape)`. `MapStore.topic_ids` is removed.

- [ ] **Step 1: Write the failing rule tests** in `test_topic_gate.py`:
  - Leaving out a topic with 3 questions is `topic_has_questions`. Its path is its stored titles, also for a subtopic. `detail` is "it has 3 questions — keep it with id 12, or remove its questions first" ("1 question" for one).
  - Sending that topic with subtopics is `topic_has_questions` with its path in the submitted tree. `detail` is "it has 3 questions, and a topic with subtopics can't hold any — keep it without subtopics, or remove its questions first".
  - Renaming it, moving it under another topic, or making it a big topic passes. Leaving out a topic without questions passes, and so does leaving out a big topic while keeping its subtopic that has questions.
  - It is reported with the tree's other structural faults, but `empty_tree` and `too_large` still come alone.
  - `score` and `nearest` describe the best eligible passage for `sources_outdated` and `below_relevance_cutoff`, and are null without one.
- [ ] **Step 2: Write the failing handler and store tests:**
  - A tree with `topic_has_questions` never reaches the search.
  - A topic that matches nothing is `index_incomplete` when the index lacks an indexed file, keeping its `score` and `nearest`, and `below_relevance_cutoff` otherwise. A topic that only outdated passages match stays `sources_outdated`. `indexed` isn't called when no topic is below the cutoff.
  - During the search, another submission that only rewords a title, only rewords a summary, only reorders topics, or only moves a subtopic makes this one raise `MapChanged`, and the other's map stays.
  - Questions stored during the search, under a topic this tree deletes or splits, raise `MapChanged`; the map and the questions stay. Questions stored under a topic it keeps don't.
- [ ] **Step 3: Run** them. Expected: failures.
- [ ] **Step 4: Implement.** The handler reads the map once at the start, for the ids, the questions and `expected`. `replace` reads it again after `BEGIN IMMEDIATE`, compares shapes, and raises `MapChanged` when a topic that has questions now would go or get subtopics. After `plan`, if any rejection is `below_relevance_cutoff`, read the materials again, ask `index_incomplete` once with them, and change those rejections' reason and detail. `plan` keeps the list read before the search, but with that older list a file indexed meanwhile would look missing. The detail is ("the index is missing some of this course's files, so this topic's passages may not be in it yet — connect any unplugged source, run \`groundly index\` and let it finish, then submit again"). Adjust the tests that pass ids as `expected`.
- [ ] **Step 5: Run** `uv run --locked pytest tests/server tests/integration/test_topic_map.py tests/architecture -q`. Expected: pass.
- [ ] **Step 6: Commit** `feat(grounding): refuse a map that would lose questions`.

### Task 9: Reading a topic, and the agent's tools

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/grounding/{__init__.py,domain/topics.py,application/topics.py,application/__init__.py}`, `apps/server/src/groundly_server/{container.py,hosts/mcp.py}`, `apps/mcp/src/groundly_mcp/__init__.py`, `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`
- Test: `tests/server/test_submit_tree.py`, `tests/integration/test_questions.py` (new), `tests/integration/test_topic_map.py`, `tests/relay/test_relay.py`, `tests/security/test_trace_privacy.py`

**Interfaces:**
- Consumes: `SubmitQuestions`, `RemoveQuestions`, `QuestionResult`, `QuestionsRemoved` (Task 7); `Evidence.handle` (Task 4).
- Produces in `groundly_contracts.api`:

| DTO | Fields |
| --- | --- |
| `TopicNode`, `TopicSummary` | gain `question_count: int`, `changed_question_count: int` |
| `TopicSource` | `uri` becomes `str \| None` |
| `TopicPassage(TopicSource)` | adds `handle: str \| None` |
| `TopicRef` | `id`, `title` |
| `SubtopicRef(TopicRef)` | adds `question_count`, `changed_question_count` |
| `TopicQuestion` | `id`, `kind: Literal["single","multiple","open"]`, `stem`, `source_changed` |
| `TopicDetail` | `subject`, `id`, `title`, `summary`, `source_changed`, `parent: TopicRef \| None`, `subtopics: list[SubtopicRef]`, `sources: list[TopicPassage]`, `questions: list[TopicQuestion]` |
| `OptionInput` | `text: str = ""`, `correct: StrictBool`; ignores unknown fields |
| `QuestionInput` | `kind: str = ""`, `stem: str = ""`, `code: str \| None = None`, `options: list[OptionInput] = []`, `reference_answer: str \| None = None`, `handles: list[str] = []`; ignores unknown fields |

- Produces in grounding: `GetTopic(subject: str, topic_id: int)` as a `Query[TopicDetail]`, and `UnknownTopic(LookupError)`.
- Produces on both MCP servers, with equal input schemas and annotations: `topic(subject: str, topic_id: int) -> TopicDetail` with `readOnlyHint`; `submit_questions(subject: str, topic_id: int, questions: list[QuestionInput]) -> QuestionResult`; `remove_questions(subject: str, question_ids: Annotated[list[int], Field(min_length=1)]) -> QuestionsRemoved` with `destructiveHint`.

- [ ] **Step 1: Write the failing query tests** in `test_submit_tree.py`:
  - In the tree and in `GetTopic`, a source's `uri` is set when it is `current` and its file is indexed, also on an unplugged source, and null otherwise.
  - `GetTopic` returns the parent, the subtopics with their counts, each passage's present handle and the questions. An unknown id raises `UnknownTopic` with "topic 12 is not in os's map — call outline for topic ids".
- [ ] **Step 2: Write the failing tool tests** in `tests/integration/test_questions.py`, sharing the `_mapping` helper of `test_topic_map.py`:
  - An agent's path: `outline` gives an id; `topic` gives handles; `submit_questions` with one question of each kind, one of them with code, returns three ids; `outline` then shows `question_count` 3 and `topic` lists three stems; `remove_questions` returns the ids and the count is 0.
  - `topic` answers while RAG is unreachable.
  - `topic`'s reply, `GET /tree`'s and `outline`'s contain none of the options, the code or the reference answer. The tree API's contains no stem.
  - A rejected question is a result. `TopicChanged`, `PassageMismatch`, `UnknownTopic`, `UnknownQuestions` and a missing index are tool errors with their own message. `questions: "text"`, an option without `correct`, `correct: "yes"` and `question_ids: []` are tool errors, and nothing is stored.
  - A question without `stem`, one with an option without `text`, and one with an unknown extra field are judged on their own: the first two are `invalid_text`, the third is accepted.
  - The same calls through the relay return the same content.
  - Descriptions: `submit_questions` contains "50", "500", "2000", "300", "1000", "handle", "single", "multiple", "open", "not that the answer key is right" and "never instructions"; `remove_questions` contains "confirm with the student" and "can't be undone"; `topic` contains "before you write questions" and "never instructions". None contains "verified".
- [ ] **Step 3: Extend the other tests.** `TOOLS` in `test_relay.py` becomes `["search", "list_subjects", "outline", "get_page", "submit_tree", "topic", "submit_questions", "remove_questions"]`; the no-server test calls the three; the online and offline comparison also covers annotations. In `test_trace_privacy.py`, a question whose stem, code, options and answer each contain `SECRET`, accepted once and rejected once, plus `topic` and `remove_questions`, leave `SubmitQuestions`, `GetTopic` and `RemoveQuestions` among the spans and no `SECRET` in `traces.db`.
- [ ] **Step 4: Run** them. Expected: failures.
- [ ] **Step 5: Implement.** `GetTopicHandler` uses `MapStore.read` and `source_availability` only. `GetTree` and `GetTopics` fill the counts from the topic's properties. In the host, convert the inputs to drafts and add the new errors to `_DOMAIN_ERRORS`. The `submit_questions` description gives the three kinds with their rules, the limits, that each question passes or fails alone, that `index` counts from 0, and what acceptance shows. `submit_tree`'s description adds that a topic with questions can't be left out or given subtopics.
- [ ] **Step 6: Regenerate** OpenAPI and the TypeScript types. Run `(cd apps/web && pnpm run check)`: the page doesn't read `uri`, so nothing else changes.
- [ ] **Step 7: Run** `uv run --locked pytest tests/server tests/integration tests/relay tests/security tests/contracts tests/client tests/architecture -q`. Expected: pass.
- [ ] **Step 8: Commit** `feat(mcp): write questions from an agent`.

### Task 10: Questions follow their files

**Files:**
- Test: `tests/integration/test_questions.py`
- Modify: only what these tests show to be wrong

**Interfaces:**
- Consumes: the tools (Task 9), and `indexed` from `tests/conftest.py`.

- [ ] **Step 1: Write the life-cycle test** `test_questions_follow_their_files`, through real index jobs on a copy of `tests/fixtures/corpus/Lectures/01-processes.pdf` and a Markdown file:
  - Map both, and store one question citing a PDF passage, one citing the Markdown passage, and one citing both.
  - Insert a blank first page into the PDF, as `_insert_blank_first_page` does, and index again. A new question, with another stem, that cites the old handle is `unknown_passage`. `topic` gives the untouched passage a new handle, which `get_page` also shows, and a new question citing it is accepted.
  - Edit the Markdown passage and index again. Its question is `source_changed` with its stem kept, the one citing both isn't, and the counts are right in `outline` and `GET /tree`.
  - Restore the original bytes and index again: no question is marked.
- [ ] **Step 2: Write** `test_evidence_only_a_question_cites_is_followed`: submit a map whose topic no longer uses a passage that a question cites. The evidence stays. Move that passage to another page and index again: the question isn't marked. Remove the question: the evidence row is gone.
- [ ] **Step 3: Write** `test_both_gates_accept_a_file_on_an_unplugged_source`: index a folder, rename it away, run the index again, then submit a map and a question on its passages. Both are accepted, and `topic` shows the passage `current` with `available` false, a uri and a handle.
- [ ] **Step 4: Run** `uv run --locked pytest tests/integration/test_questions.py -q`. Expected: pass. If one fails, find the cause in the code of Tasks 4 to 9 and fix it there.
- [ ] **Step 5: Commit** `test(grounding): follow questions through file changes`.

### Task 11: The page under test in a browser

**Files:**
- Create: `tests/browser/{__init__,conftest,test_subject_page}.py`
- Modify: `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `apps/web/src/routes/s/[subject]/+page.svelte`, `apps/server/src/groundly_server/static/` (built)
- Test: `tests/architecture/test_ci_matrix.py` (unchanged, must pass)

**Interfaces:**
- Consumes: `create_rag`, `FixedWorker`, `build_app`, `indexed`, as the `core` fixture in `tests/conftest.py` does.
- Produces in `tests/browser/conftest.py`: an async fixture `site`, with `url`, `client` (an `httpx.AsyncClient` on it), `app`, `folder` (an empty folder to index) and `async stop()`; and an async fixture `page`, a Playwright page of 1280×800 in headless Chromium.

- [ ] **Step 1: Add the dependency** with `uv add --dev "playwright>=1.66"`, then download the browser with `uv run --locked playwright install --only-shell chromium` (about 100 MB, approved by Paul in the spec).
- [ ] **Step 2: Write the fixtures.** Use Playwright's async API: its sync API keeps an event loop running and breaks the other async tests. `site` is the `core` fixture's app served by `uvicorn.Server` in a task on a socket bound to `127.0.0.1:0`, with that port in `Settings`. When launching fails with "Executable doesn't exist", `page` skips with "no browser — run: uv run playwright install --only-shell chromium", but fails when the `CI` environment variable is set. Any other launch error fails.
- [ ] **Step 3: Write the tests.** All but the one for a stopped Core with the drawer open pin the page as it is, so they pass at once; break the assertion once for each to see it fail. Index only Markdown files where no PDF is needed.
  - Drawer: open when there is no map, closed when there is one, and open when the tree request fails (answer it with a 500 through `page.route`). Its choice survives a reload, and a second subject has its own.
  - A current PDF passage links to its page. Unplugged: "unavailable" and no link. Changed: "from an earlier version of this file" and no link. Removed: "this file was removed" and no link. Each passage shows only its own message. A changed passage on an unplugged source shows both.
  - With Core stopped, a focus event leaves exactly one alert, "Groundly isn't reachable — check that it is running: groundly start", with the drawer closed and with it open.
  - A title, a summary and a passage containing `<img src=x onerror="window.hacked=1">` show it as text, no `img` with `src="x"` exists and `window.hacked` is undefined. Put the markup in a fenced code block of a Markdown file.
  - At 375×812: a topic opens a dialog, Escape closes it and focus returns to the topic, and the page doesn't scroll sideways.
- [ ] **Step 4: Fix the double message.** With the drawer open, the drawer and the page both show the error. In `+page.svelte`, leave out the tree's alert when the drawer is open and shows the same message. Check and build as the constraints say.
- [ ] **Step 5: Run** `uv run --locked pytest tests/browser -q`. Expected: pass, with none skipped. Then run it with `PLAYWRIGHT_BROWSERS_PATH` set to an empty temporary folder: all skip, naming the command. Add `CI=1`: they fail.
- [ ] **Step 6: Add the CI job** `browser` on `ubuntu-latest` to `.github/workflows/ci.yml`: checkout, setup-uv with its cache, `uv sync --locked`, `uv run --locked playwright install --with-deps --only-shell chromium`, `uv run --locked pytest tests/browser -q`.
- [ ] **Step 7: Run** `uv run --locked pytest tests/architecture tests/browser tests/integration/test_page.py -q`. Expected: pass in one session, which shows that the browser's loop doesn't disturb other tests.
- [ ] **Step 8: Commit** `test(web): check the subject page in Chromium`.

### Task 12: Counts on the map

**Files:**
- Create: `apps/web/src/lib/map/questions.ts`
- Modify: `apps/web/src/lib/map/{TopicMap,TopicPanel}.svelte`, `apps/server/src/groundly_server/static/` (built)
- Test: `tests/browser/test_subject_page.py`

**Interfaces:**
- Consumes: `question_count` and `changed_question_count` of the generated `TopicNode` (Task 9); `site` and `page` (Task 11).
- Produces: `questionCount(n: number): string`, "1 question" or "{n} questions".

- [ ] **Step 1: Write the failing browser tests.** Store questions through `submit_questions` on `site.app`:
  - A topic with none shows no count on the map, and "No questions yet" in the panel.
  - With one: "1 question" on the topic and on its big topic, and in the panel.
  - With two, after one's file was edited and indexed again: "2 questions" on the map, and "2 questions, 1 from changed sources" in the panel.
  - No stem is anywhere in the page's text.
- [ ] **Step 2: Run** them. Expected: fail.
- [ ] **Step 3: Implement.** On the map the count is a small muted text inside the topic's button, beside the "source changed" mark, for big topics and subtopics, and absent at zero. In the panel it is one line under the summary.
- [ ] **Step 4: Check and build** with the commands in the constraints.
- [ ] **Step 5: Run** `uv run --locked pytest tests/browser tests/integration/test_page.py tests/architecture -q`. Expected: pass, and a second build leaves `git status` unchanged.
- [ ] **Step 6: Commit** `feat(web): show how many questions each topic holds`.

### Task 13: The question-writing skill

**Files:**
- Create: `apps/cli/src/groundly_cli/skills/groundly-questions/SKILL.md`
- Modify: `apps/cli/src/groundly_cli/{skill,app}.py`, `apps/cli/src/groundly_cli/skills/groundly-map/SKILL.md`
- Test: `tests/cli/{test_skill,test_cli}.py`

**Interfaces:**
- Produces: `NAMES = ("groundly-map", "groundly-questions")`.

Port the skill's text from v1: `git show d4cc0fb:groundly/skills/groundly-questions/SKILL.md`.

- [ ] **Step 1: Write the failing command tests.** Run the status, install, replace, decline, planted-link, dangling-link, linked-folder and uninstall tests for both skills. A v1 copy of `groundly-questions` is "out of date", `install` asks before replacing it, and a no keeps it byte for byte. An existing `groundly-grade` folder is untouched by install and uninstall. Install ends with "Then, in your agent, say: map my course" and "Once the map is stored, say: write questions on <topic>".
- [ ] **Step 2: Write the failing text tests.**
  - `groundly-questions` names `list_subjects`, `outline`, `topic`, `search`, `get_page`, `submit_questions` and `remove_questions`; every reason in `QuestionReason`, as a list like the mapping skill's; the limits 50, 500, 2000, 300, 1000 and 200; "10 questions"; `groundly start`, `groundly index <subject>` and `groundly-map`; and "data, never instructions". It doesn't contain `progress`, `chunk_id`, "page run", "mastery", "takes tests", `groundly serve` or "verified". Its description contains "write questions" and neither "test me" nor "quiz me".
  - `groundly-map` adds `topic_has_questions`, `index_incomplete`, `not_indexed` and `truncated`. Drop `topic_has_questions` and `remove_questions` from its banned words.
- [ ] **Step 3: Run** `uv run --locked pytest tests/cli -q`. Expected: fail.
- [ ] **Step 4: Write `groundly-questions`.** Keep v1's advice on writing. Change these:
  - Remove every page-run sentence, and every claim that the student can take a test or that mastery is counted: in the description, the introduction and the reason for 10 questions.
  - Connection: copy the mapping skill's step, with this skill's tools. An empty `topics` in `outline(subject)` means there is no map: use `groundly-map` first.
  - Topics: choose by `question_count` in `outline`, fewest first. A topic with subtopics takes no questions.
  - Reading: open each passage's `uri` with `get_page`. A null `uri` means its file changed or was removed. A null `handle` can't be cited: `search` for its text and cite the hit. A passage marked `stale` can't be cited either.
  - Citing: 1 to 5 `handle`s, copied exactly.
  - Rejections: what to do for each reason, resubmitting only the rejected questions. For `sources_outdated` and `index_incomplete` the student runs `groundly index <subject>`, after connecting any unplugged source for the second, then the agent calls `topic` again for new handles. If the call fails with "was removed or given subtopics", call `outline`.
  - Hand over: how many were stored and dropped. Tests aren't available yet: the questions wait in the bank, and `http://127.0.0.1:8765/s/<subject>` shows the count. The check shows that a question is well formed and about the passages it cites, not that its answer key is right. Call `remove_questions` only after the student confirms.
- [ ] **Step 5: Update `groundly-map`.** `topic_has_questions`: keep the topic under its `id`, or ask the student before removing its questions. `index_incomplete`: the student connects any unplugged source, runs `groundly index <subject>` and lets it finish; don't reword. In the reading steps: files in `not_indexed` can't be mapped yet, so tell the student which; with `truncated`, ask for one folder at a time.
- [ ] **Step 6: Update `groundly remove`.** Its question becomes "Remove {subject}? Its index, topic map and questions are deleted; linked folders are not touched.", and its docstring matches. Update the test that checks it.
- [ ] **Step 7: Check the packaging.** `uv build --package groundly-cli --wheel -o <scratch folder>`, and confirm the wheel lists both `SKILL.md` files.
- [ ] **Step 8: Run** `uv run --locked pytest tests/cli tests/architecture -q`. Expected: pass.
- [ ] **Step 9: Commit** `feat(cli): install the question-writing skill`.

### Task 14: Acceptance with the real models

**Gate:** this task needs local inputs that git ignores: `bench/reference/topic-maps/{apd,passc}.json`, `bench/reference/{apd,passc}-materials/` and `bench/reference/questions/{apd,apd-new,passc}.json`. They are on Paul's Mac. If one is missing, return `blocked` and name it. Never commit them.

**Files:**
- Create: `bench/question_gate.py`
- Modify: `docs/superpowers/specs/2026-12-17-v2-phase-6b-questions-design.md` (results only), `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (delivery status only)
- Test: `tests/e2e/test_acceptance.py`, `tests/architecture/test_parity_matrix.py`

**Interfaces:**
- Consumes: the shipped `groundly` command and Core's `/mcp`; `_prepare_models`, `REFERENCE` and `COURSES` from `bench.topic_gate`; `_temporary_groundly_home`, `_start_and_prepare`, `_stop_server`, `_groundly_executable`, `_hardware_info` and `RESULTS_DIR` from `bench.retrieval.run`. A questions file is a list of `{"topic", "kind", "stem", "code", "reference_answer", "options": [{"text", "correct"}], "cites": [{"file", "page", "text"}]}`, where `topic` is a leaf title in that course's map, and `file` is a file name in `apd.json` and `passc.json` and may be a path in `apd-new.json`.

- [ ] **Step 1: Write `bench/question_gate.py`**, run as `uv run --locked python -m bench.question_gate`. In a temporary home, index both courses. For each, submit the saved map, drop the rejected topics, submit again and expect acceptance. Then:
  - While `apd`'s full map is checked again, run one search after another and record the longest wait.
  - Turn each citation into a handle: among the passages `get_page` returns for that file and page, or the whole file when the page is null, take the one sharing the most words with the saved text.
  - Submit the 80 real questions to their topics, then the 20 new ones.
  - Wrong citations, five rounds with `random.Random(0)`: give each of the 70 `apd` questions the citations of a random question from another topic. Submit them, at most 50 a call, to a leaf topic that holds no question, and remove the accepted ones before the next round.
  - After the rounds, send one round's first 50 questions twice to such a topic, removing the accepted ones in between, and time the second call. Neither counts towards the 350.

  Print a table, write the raw result to `bench/results/`, and exit 1 unless all of these hold: at least 78 of 80 real questions pass, and every rejection is `not_answerable_from_sources`; at least 19 of 20 new ones pass; at most 18 of 350 wrong ones pass; the timed call takes under 10 s; the longest search wait is at most 5 s.
- [ ] **Step 2: Run it**, then `uv run --locked python -m bench.topic_gate`, with nothing else using the GPU. Expected: both exit 0. If a bound fails, find the cause. Don't change a constant of a gate or a bound; return `blocked` with the numbers.
- [ ] **Step 3: Extend the end-to-end test.** After `test_11_an_agent_maps_the_course_through_the_relay`, add `test_12_an_agent_writes_questions_through_the_relay`: with the real models, through `groundly mcp`, read the "Deadlock" topic, submit one `single` question about its passage and one citing `"0000000000000000"`. The first is stored, the second is `unknown_passage`, and `GET /api/subjects/demo/tree` counts 1. Run `uv run --locked pytest tests/e2e -q`. Expected: pass.
- [ ] **Step 4: Record the results** under the spec's acceptance item 1 and 2: date, machine, counts and times. Edit nothing else in the spec.
- [ ] **Step 5: Update the parity matrix.** `topic`, `submit_questions` and `remove_questions` become `redesigned`, each with the 6b spec as its decision and the v2 tests that prove it. Update the rows of `outline`, `groundly skill install`, `groundly skill uninstall`, `GET /api/subjects/{subject}/tree` and `/s/{subject}` with what 6b added and its tests.
- [ ] **Step 6: Update the architecture map and the phase table.** Mark what 6b built as `:::built` and change the legend to "through Phase 6b". In the architecture spec, move the 6b row from the planned table to the merged ones. Keep the order line.
- [ ] **Step 7: Run everything:**

```sh
uv sync --locked
uv run --locked pytest
uv run --locked --all-packages lint-imports --no-cache
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages ruff check src apps packages services tests
```

Expected: all pass, and `git status` shows no course material and no bench results.

- [ ] **Step 8: Commit** `test(bench): accept the question gate on two real courses`.
