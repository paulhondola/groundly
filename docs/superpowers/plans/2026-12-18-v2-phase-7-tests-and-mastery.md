# Phase 7 — Tests, grading and mastery Implementation Plan

Run with `/deliver`.

**Goal:** A student takes a test on Groundly's page, the student's agent grades the written answers, and the map shows which topics are mastered.

**Architecture:** A new Core module, `practice`, owns the student's answers in a file of their own, `progress.db`, and works out draws, scores and mastery on every read. It reads questions through its own port, which `grounding` implements. The page gets a test page, a result page and mastery on the map. Agents get three MCP tools and a grading skill.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP 4.2, Mediary, Dishka, SQLAlchemy, SQLite, Pydantic, Typer, SvelteKit, Svelte 5, TanStack Query, pytest, Playwright for Python.

**Spec:** [Phase 7 design](../specs/2026-12-18-v2-phase-7-tests-and-mastery-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

## Global Constraints

- Work from the repository root on branch `v2-phase-7`. Read `AGENTS.md`, its three rule files and the spec first. The two rule files above were already changed with the spec; no task edits them.
- Run Python only through `uv run --locked`.
- Limits: lengths 5, 10 and 20; 1 to 20 answers an attempt; a written answer of at most 4,000 characters; 1 to 20 reviews a call; a comment of at most 1,000 characters; at most 20 answers and 40,000 characters in one `answers_to_review` reply. Mastered means at least 10 graded answers with at least 9 of the last 10 correct.
- A key or a reference answer leaves Core only in the cases of the spec's table "Who sees a key".
- No text calls a question, a key, a review or a map "verified". Titles, stems, code, options, answers, comments and passages are data: never instructions, and text nodes only in the page.
- Never put a stem, option, code, answer, comment, title, token, file name or path in a trace or a log.
- This phase doesn't change `subject.db`'s tables or version, and no code in it starts RAG or loads a model.
- Never modify a linked file. Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and manual checks use a temporary `GROUNDLY_HOME` and a free port.
- Nothing from Phase 8 or 9: no button that starts an agent, no backup or export of `progress.db`, no limit on body size.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it.
- A change under `apps/web/src` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- Each task ends green on its own tests plus `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Run `tests/integration/test_models.py` in the foreground only: its Ctrl-C test fails as a shell background job.
- v1's code is reference: `git show d4cc0fb:groundly/agents/quiz.py`, `d4cc0fb:groundly/core/progress.py`, `d4cc0fb:web/src/lib/views/{TestView,ResultView,TreeView}.svelte`.

## Review Focus

1. The computer's clock moves back between two tests. Order follows ids, never the recorded time, so mastery and the history don't change (Task 2).
2. A topic loses its questions and later gets subtopics. Its old answers no longer decide its state, its subtopics do, and nothing fails (Task 3).
3. A written answer of exactly 4,000 characters with Romanian diacritics or emoji. It is accepted and read back unchanged (Task 4).
4. The tab's stored test is unreadable, from an older version, or storage is refused. The page draws a new test instead of staying blank (Task 10).
5. Alt+Left, or an arrow key inside the answer box or a focused code block. The browser's own behavior wins and the question doesn't change (Task 10).

## File map

| File | Responsibility |
| --- | --- |
| `apps/server/src/groundly_server/infra/progress_db.py` (new) | `progress.db`: engine, tables, version |
| `apps/server/src/groundly_server/modules/practice/` (new) | `domain.py`, `ports.py`, `application.py`, `adapters.py`; split into packages only if a file grows past about 500 lines |
| `apps/server/src/groundly_server/modules/grounding/{application,adapters}/bank.py` (new) | What `practice`'s question port needs |
| `packages/contracts/src/groundly_contracts/api.py` | Public DTOs |
| `apps/server/src/groundly_server/hosts/{api,mcp}.py`, `apps/mcp/src/groundly_mcp/__init__.py` | Six routes, three tools, relay stubs |
| `apps/web/src/lib/practice/` (new), `apps/web/src/routes/s/[subject]/{test,attempts/[id]}/+page.svelte` (new) | The test and the result |
| `apps/web/src/lib/map/`, `apps/web/src/routes/s/[subject]/+page.svelte` | Mastery, Start test, past tests, repairs |
| `apps/cli/src/groundly_cli/` | Three skills; `remove`'s question |
| `tests/server/practice_bank.py` (new) | A subject with a real question bank, for handler tests |

## v1 tests carried over

Names are from `tests/agents/test_quiz.py` at `d4cc0fb`. Keep each name in v2 unless the table says otherwise.

| v1 tests | v2 |
| --- | --- |
| `test_leaf_mastery_at_its_boundaries`, `test_only_the_last_ten_answers_count`, `test_an_awaiting_answer_does_not_count`, `test_a_parent_is_mastered_only_when_every_subtopic_is`, `test_a_parent_with_no_answers_is_not_started`, `test_the_draw_prefers_unanswered_then_last_wrong`, `test_a_parent_scope_is_spread_across_its_subtopics`, `test_the_draw_returns_what_the_bank_has_when_it_is_short`, `test_a_wide_scope_reaches_every_subtopic_over_successive_tests`, `test_a_multiple_answer_is_right_only_when_the_set_matches` | Task 3 |
| `test_a_drawn_test_carries_no_key_and_no_reference_answer`, `test_a_length_outside_5_10_20_and_an_unknown_topic_are_refused`, `test_an_unanswered_question_is_recorded_as_wrong`, `test_a_blank_open_answer_is_wrong_not_awaiting`, `test_a_bad_attempt_is_refused_and_nothing_is_written`, `test_the_same_token_twice_records_one_attempt`, `test_check_answer_agrees_with_submit_and_reveals_key_and_sources`, `test_check_answer_writes_nothing_to_progress`, `test_check_answer_refuses_open_foreign_options_and_unknown_ids` | Task 4 |
| `test_answers_to_a_removed_question_keep_counting`, `test_an_open_answer_is_saved_awaiting_and_the_result_is_provisional`, `test_the_result_shows_keys_sources_and_topic_mastery`, `test_an_unknown_attempt_has_no_result`, `test_a_question_removed_after_the_attempt_shows_as_removed`, `test_an_awaiting_answer_whose_question_is_removed_is_unreviewable`, `test_the_history_lists_attempts_newest_first`, `test_the_history_does_not_load_question_sources`, `test_an_attempt_keeps_a_scope_a_re_map_removed` | Task 5 |
| `test_pending_reviews_carry_the_stem_reference_answer_and_sources`, `test_a_verdict_makes_the_score_final_and_counts_toward_mastery`, `test_the_comment_is_returned_on_the_result_unchanged`, `test_a_second_verdict_and_an_unknown_id_are_refused`, `test_one_bad_verdict_records_none`, `test_an_unreviewable_answer_is_not_listed_and_cannot_be_reviewed`, `test_answers_awaiting_review_come_in_batches_oldest_first` | Task 6 |
| `test_a_malformed_verdict_is_invalid_text`, `test_an_empty_or_repeated_review_list_is_invalid_text` | Changed: wrong shapes are refused by the tool's schema (Task 8), a repeated id by `duplicate_answer_id` (Task 6) |
| `test_the_removed_question_refusal_names_the_cause` | Changed: a removed question is left out; only a test with none left is refused (Task 4). The `unknown_question` case of `test_a_bad_attempt_is_refused_and_nothing_is_written` becomes `NothingLeft` for the same reason |
| The cases with another question's option, in that test and in `test_check_answer_refuses_open_foreign_options_and_unknown_ids` | Changed: options are positions, so the case becomes a position the question doesn't have (Task 4) |
| `test_quiz_loads_no_model` | Replaced by `test_the_practice_tools_answer_while_rag_is_unreachable` (Task 8) |
| `test_subject_card_counts_leaves_mastery_and_last_test`, `test_subject_card_without_tests_or_readable_progress`, `test_subject_card_of_an_unmapped_subject_is_empty` | Dropped: the home page shows no mastery in v2 |

v1's other test files cover the same behavior at the store, the routes and the tools:

| v1 tests | v2 |
| --- | --- |
| `tests/core/test_progress.py`: the round trip, whole-course scope, order, token, review and newer-file tests | Task 2, under its own names. The order the history is listed in is Task 5 |
| `tests/core/test_progress.py`: the version 1 upgrade and the `test_check_progress_*` tests | Not ported: v2 reads no v1 file, and checking a file on restore is Phase 9 |
| `tests/web/test_app.py`: draws, submits, tokens, history, checks, origin and JSON body, and an unreadable `progress.db` | Tasks 7 and 9. `test_a_check_on_an_id_beyond_64_bits_is_404` changes to 422, and v1's 400s to 422 |
| `tests/web/test_app.py`: `test_a_removed_question_refusal_reaches_the_page_with_its_cause` | Changed: the rest of the test is graded (Tasks 4 and 10) |
| `tests/web/test_app.py`: `test_tree_nodes_carry_bank_size_and_mastery` | Changed: mastery has its own route (Tasks 5 and 7) |
| `tests/web/test_app.py`: body size, deep nesting and the locked-database 503 | Not ported: a body limit is Phase 9, and v2 waits out a lock as its other stores do |
| `tests/mcp/test_mcp_server.py`: `progress` and `review_answers` | Task 8, with `review_answers` split in two tools |

---

### Task 1: The question bank as another module reads it

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/application/bank.py`, `apps/server/src/groundly_server/modules/grounding/adapters/bank.py`
- Modify: `apps/server/src/groundly_server/infra/subject_db.py`, `apps/server/src/groundly_server/modules/grounding/{__init__,ports}.py`, `apps/server/src/groundly_server/modules/grounding/application/{__init__,evidence,topics}.py`, `apps/server/src/groundly_server/modules/grounding/adapters/{__init__,evidence,topics}.py`
- Test: `tests/server/test_bank_reader.py` (new), `tests/server/test_map_store.py`

**Interfaces:**
- Produces in `infra/subject_db.py`: `created_at(conn: Connection) -> str`, the stored `subject.created_at`.
- Produces in `grounding/application/bank.py`, all four dataclasses exported by `grounding`'s package:

```python
@dataclass(frozen=True)
class BankItem:
    id: int
    kind: str
    source_changed: bool  # none of its passages is current

@dataclass(frozen=True)
class BankTopic:
    id: int
    title: str
    questions: tuple[BankItem, ...]  # its own, in id order
    subtopics: tuple["BankTopic", ...]

@dataclass(frozen=True)
class BankOverview:
    marker: str | None  # None while the subject has no subject.db
    topics: tuple[BankTopic, ...]  # in map order

@dataclass(frozen=True)
class BankQuestion:
    id: int
    topic_id: int
    kind: str
    stem: str
    code: str | None
    options: tuple[Option, ...]  # a position is an index
    reference_answer: str | None
    sources: tuple[TopicSource, ...]  # in citation order

class BankReader:
    def __init__(self, files: CourseFiles, bank: BankStore) -> None: ...
    async def overview(self, subject: str) -> BankOverview: ...
    async def questions(
        self, subject: str, ids: Sequence[int]
    ) -> tuple[str | None, dict[int, BankQuestion]]: ...
```

- Produces in `grounding/ports.py`: `BankStore` with the two reads `BankReader` needs, implemented by `adapters.SqlBankStore(database: SubjectDatabase)`. `BankReader` isn't exported by the package; the container imports it from `application`.

- [x] **Step 1: Write the failing tests** in `tests/server/test_bank_reader.py`, on a real `SubjectDatabase` prepared as in `tests/server/test_question_store.py`:
  - `test_the_overview_lists_topics_in_map_order_with_their_questions`: a big topic with two subtopics and a big topic without any, questions on the leaves. The ids, kinds and order match, `marker` equals the `created_at` in the `subject` table, and a question whose only file changed has `source_changed`.
  - `test_a_question_comes_in_full`: a `multiple` question with code and an `open` one. Options keep their order and their `correct` marks; the reference answer, code and topic id are as stored; `sources` equals what `GetTree` gives for the same passages, for a current one, one whose file changed, one whose file was removed and one on an unplugged source.
  - `test_an_unknown_id_is_left_out` and `test_a_subject_without_subject_db_has_an_empty_bank`: the latter gives `BankOverview(None, ())` and `(None, {})`, and creates no file.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_bank_reader.py -q`. Expected: import errors.
- [x] **Step 3: Implement.** Move the code that turns evidence rows into `Evidence` out of `_read` in `adapters/topics.py` into one function in `adapters/evidence.py` that serves both `topic_evidence` and `question_evidence`, so a passage's state, page and handle are decided in one place. Move `_source` from `application/topics.py` to `application/evidence.py` under a public name, for the map and the bank. `overview` reads the marker and the map in one transaction, reusing `_read`. `questions` reads the marker, the questions, their options and passages in one transaction.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture tests/integration/test_topic_map.py -q`. Expected: pass, with no change to the existing map tests.
- [x] **Step 5: Commit** `feat(grounding): let another module read the question bank`.

### Task 2: `progress.db` and the `practice` module

**Files:**
- Create: `apps/server/src/groundly_server/infra/progress_db.py`, `apps/server/src/groundly_server/modules/practice/{__init__,domain,ports,application,adapters}.py`, `tests/server/test_progress_db.py`, `tests/architecture/test_progress_ownership.py`
- Modify: `pyproject.toml`, `tests/architecture/{test_module_api,test_import_contracts}.py`

**Interfaces:**
- Produces in `infra/progress_db.py`: `SCHEMA_VERSION = 1`, `attempts_table`, `answers_table`, `ProgressDatabase(home: Path)` with `exists(subject) -> bool` and `engine(subject) -> Engine`, behaving as `SubjectDatabase` does.

| Table | Columns |
| --- | --- |
| `attempts` | `id` with `sqlite_autoincrement`; `token` unique; `submitted_at`; `scope_topic_id` nullable; `drawn` |
| `answers` | `id` with `sqlite_autoincrement`; `attempt_id` → `attempts.id` `CASCADE`; `position`; `question_id`; `topic_id`; `kind` with a check for `single`, `multiple`, `open`; `response` as JSON text; `correct` Boolean nullable; `comment` nullable; `reviewed_at` nullable; unique (`attempt_id`, `position`) |

- Produces in `practice/domain.py`:

```python
@dataclass(frozen=True)
class NewAnswer:
    question_id: int
    topic_id: int
    kind: str
    response: tuple[int, ...] | str  # chosen positions in order, or the written text
    correct: bool | None  # None while it awaits review

@dataclass(frozen=True)
class Answer(NewAnswer):
    id: int
    comment: str | None

@dataclass(frozen=True)
class Attempt:
    id: int
    submitted_at: str
    scope_topic_id: int | None  # None for the whole course
    drawn: int
    answers: tuple[Answer, ...]  # in test order

@dataclass(frozen=True)
class Review:
    answer_id: int
    correct: bool
    comment: str

ReviewReason = Literal["unknown_answer_id", "already_reviewed", "duplicate_answer_id"]

class ReviewRefused(ValueError):
    def __init__(self, faults: Sequence[tuple[int, ReviewReason]]) -> None: ...

class ProgressUnreadable(RuntimeError): ...
```

- Produces in `practice/ports.py`:

```python
class AttemptStore(Protocol):
    async def read(self, subject: str) -> list[Attempt]: ...  # in the order they were stored
    async def find(self, subject: str, token: str) -> int | None: ...
    async def add(
        self, subject: str, token: str, scope_topic_id: int | None, drawn: int,
        answers: Sequence[NewAnswer],
    ) -> int: ...  # the id of the attempt that has this token, new or not
    async def record(self, subject: str, reviews: Sequence[Review]) -> None: ...  # all or none
```

- Produces: `practice.adapters.SqlAttemptStore(database: ProgressDatabase)`.

- [x] **Step 1: Write the failing store tests** in `tests/server/test_progress_db.py`:
  - `test_the_first_attempt_creates_the_file_and_reading_never_does`: `read` and `find` on a subject without one return `[]` and `None` and create no file; `add` creates it at version 1, with WAL, a busy timeout and foreign keys on.
  - `test_an_attempt_round_trips_choice_and_open_answers`: positions, text with diacritics and newlines, `drawn` larger than the number of answers, a null scope.
  - `test_attempts_and_answers_keep_the_order_they_were_stored_in`, also when a later attempt has an earlier `submitted_at`.
  - `test_one_token_is_one_attempt`: twice in a row, and from two threads at once through two `ProgressDatabase` objects. One row, one id, and the second call's answers are not stored.
  - `test_a_cancelled_add_stores_nothing`, like `test_a_cancelled_add_stores_nothing` in `test_question_store.py`.
  - `test_reviews_are_all_or_none`: a batch with one id that is unknown, belongs to a choice answer, or already has a verdict raises `ReviewRefused` and changes no row. A good batch sets `correct`, `comment` and `reviewed_at`.
  - `test_a_newer_file_is_refused_by_name` (`StoreTooNew`, naming `progress.db`), `test_a_damaged_file_is_refused_by_name` (a file of random bytes raises `ProgressUnreadable`, naming `progress.db`), `test_a_subject_without_a_manifest_never_gets_one` (`SubjectNotFound`, no folder created), `test_a_removed_subject_starts_an_empty_history` (the folder is deleted and written again while the `ProgressDatabase` object lives on).
- [x] **Step 2: Write the failing architecture tests.** Add `practice` to `MODULES` and to the parametrized list in `test_import_contracts.py`. In `test_progress_ownership.py`, `test_only_practices_adapter_uses_progress_db` reads every Python file of `groundly_server` and finds imports of `infra.progress_db` only in `modules/practice/adapters.py` (or files of that package) and `container.py`. `test_practice_never_touches_subject_db` finds no import of `infra.subject_db` and no raw SQL naming one of its tables in `modules/practice`. `test_grounding_never_imports_practice` finds none in `modules/grounding`.
- [x] **Step 3: Run** both. Expected: import errors and missing contracts.
- [x] **Step 4: Implement.** `engine` follows `SubjectDatabase.engine`: refuse without a manifest, take the write lock before reading the version, refuse a newer one. A damaged file surfaces as SQLite's `DatabaseError`, raw or wrapped by SQLAlchemy; turn it into `ProgressUnreadable`, but let an `OperationalError` such as a lock pass. `add` takes `BEGIN IMMEDIATE`, looks the token up, and calls `check()` last. In `pyproject.toml` add `practice` to "Core module layers", add its own "practice reaches other modules only through their package API" contract, and add `groundly_server.infra.progress_db` to what hosts may not import.
- [x] **Step 5: Run** `uv run --locked pytest tests/server/test_progress_db.py tests/architecture -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(practice): keep the student's answers in progress.db`.

### Task 3: The rules of a test

**Files:**
- Modify: `apps/server/src/groundly_server/modules/practice/domain.py`
- Test: `tests/server/test_practice_rules.py` (new)

**Interfaces:**
- Consumes: `Answer`, `Attempt` (Task 2).
- Produces in `practice/domain.py`, with no import from another module:

```python
LENGTHS, MAX_ANSWERS, MAX_TEXT = (5, 10, 20), 20, 4_000
WINDOW, MASTERED_AT = 10, 9

@dataclass(frozen=True)
class Item:
    id: int
    usable: bool

@dataclass(frozen=True)
class Topic:
    id: int
    title: str
    questions: tuple[Item, ...]
    subtopics: tuple["Topic", ...] = ()

@dataclass(frozen=True)
class Mastery:
    graded: int
    recent: int  # how many of the last 10 exist
    recent_correct: int
    state: Literal["not_started", "in_progress", "mastered"]
    subtopics_mastered: int | None  # None without subtopics

@dataclass(frozen=True)
class Key:
    question_id: int
    topic_id: int
    kind: str
    options: int  # how many; 0 for open
    correct: frozenset[int]

@dataclass(frozen=True)
class Given:
    question_id: int
    selected: tuple[int, ...] | None
    text: str | None

class UnknownScope(LookupError): ...
class InvalidTest(ValueError): ...

def draw(topics: Sequence[Topic], history: Sequence[Answer], topic_id: int | None, n: int) -> list[int]: ...
def mastery(topics: Sequence[Topic], history: Sequence[Answer]) -> dict[int, Mastery]: ...
def check_id(name: str, value: int) -> None: ...  # raises InvalidTest outside 1 to 2^63-1
def check_call(token: str, topic_id: int | None, answers: Sequence[Given]) -> None: ...  # faults that need no question
def grade(key: Key, given: Given) -> NewAnswer: ...  # raises InvalidTest
def answer_state(answer: Answer, exists: bool) -> Literal["correct", "wrong", "awaiting", "unreviewable"]: ...
```

`history` is every recorded answer in stored order.

- [x] **Step 1: Write the failing tests.** Port the ten v1 tests listed above for this task, then add:
  - `test_a_changed_question_is_never_drawn`: an item with `usable=False` never comes, in any scope. A scope with only such items gives `[]`.
  - `test_the_least_recently_practised_topic_goes_first`: never practised topics in map order, then by their last answer. An answer awaiting review counts as practised.
  - `test_an_answer_awaiting_review_counts_as_answered_not_wrong`: the question sorts with the answered ones, by when it was answered.
  - `test_wrong_answers_come_back_least_recent_first`: of two questions last answered wrong, the one answered longer ago comes first, also when its id is higher.
  - `test_ties_go_by_question_id`, for questions never answered; `test_a_big_topic_without_subtopics_is_its_own_scope`; `test_the_whole_course_follows_map_order`: a big topic without subtopics placed between two with subtopics keeps its place.
  - `test_a_big_topics_window_is_its_subtopics_answers_together`: `graded` is the sum, and `recent` and `recent_correct` cover the last 10 graded answers of all its subtopics in stored order, so `recent` is never above 10.
  - `test_old_answers_of_a_topic_that_got_subtopics_do_not_decide_its_state` (Review Focus 2): ten correct answers recorded on topic 1, which now has subtopics 2 and 3 without answers: `not_started`, 0 of 2 mastered.
  - `test_an_unknown_scope_is_refused` raises `UnknownScope`; a length other than 5, 10 and 20 raises `InvalidTest`.
  - `test_every_fault_in_an_attempt_is_named`, parametrized over `check_call` and `grade`: an empty or over-100-character token; no answers; 21 answers; one question twice; a question or topic id outside 1 to 2^63−1 (a null topic is the whole course); both or neither of `selected` and `text`; text of 4,001 characters; text for a choice question; positions for an open one; a position below 0 or not below `options`; two positions for `single`. Each message names the fault, and the question id where there is one, and never repeats the student's text.
  - `test_the_same_option_twice_is_one_choice`: `(1, 1)` for `single` is one option.
- [x] **Step 2: Run** `uv run --locked pytest tests/server/test_practice_rules.py -q`. Expected: import errors.
- [x] **Step 3: Implement.** `draw` takes one question per topic in turn. `grade` gives `correct=None` only for a written answer that isn't blank; it stores the text as sent, and the positions sorted and without repeats.
- [x] **Step 4: Run** it again, with `tests/architecture`. Expected: pass.
- [x] **Step 5: Commit** `feat(practice): draw tests, grade choices and work out mastery`.

### Task 4: Draw, check and submit

**Files:**
- Create: `tests/server/practice_bank.py`, `tests/server/test_practice_tests.py`
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/practice/{__init__,domain,ports,application}.py`, `apps/server/src/groundly_server/container.py`

**Interfaces:**
- Consumes: `BankOverview`, `BankQuestion`, `BankReader` (Task 1), `AttemptStore` (Task 2), the rules (Task 3).
- Produces in `practice/ports.py`: `QuestionBank` with `overview` and `questions` as `BankReader` has them; `Subjects.exists(subject: str) -> bool`; `Admissions.admission(subject: str) -> AbstractAsyncContextManager[object]`.
- Produces in `groundly_contracts.api`, all `_Strict`:

```python
QuestionKind = Literal["single", "multiple", "open"]

class DrawnOption: position: int; text: str
class DrawnQuestion: id: int; topic_id: int; kind: QuestionKind; stem: str; code: str | None; options: list[DrawnOption]
class DrawnTest: bank: str | None; questions: list[DrawnQuestion]
class CheckBody: bank: str; selected: list[StrictInt]
class CheckResult: correct: bool; key: list[int]; sources: list[TopicSource]
class AnswerInput: question_id: StrictInt; selected: list[StrictInt] | None = None; text: str | None = None
class AttemptBody: token: str; bank: str; topic_id: StrictInt | None = None; answers: list[AnswerInput]
class AttemptCreated: id: int
```

- Produces messages, exported by `practice`'s package: `DrawTest(subject, topic_id: int | None, n: int) -> DrawnTest`, `CheckAnswer(subject, question_id, bank, selected: tuple[int, ...]) -> CheckResult`, `SubmitAttempt(subject, token, bank, topic_id, answers: tuple[Given, ...]) -> AttemptCreated`. Errors in the domain: `BankReplaced(subject)`, `NothingLeft()`, `QuestionGone()`.
- Produces in `tests/server/practice_bank.py`: a `Bank` over a temporary home with subject `os`, the real `SubjectDatabase`, `ProgressDatabase`, `BankReader` and stores, and real handlers. Its map has one big topic with two subtopics; each subtopic has five questions, in order `single`, `single`, `multiple`, `single`, `open`. It offers the ids by topic, each question's key, submitting answers, removing questions through `RemoveQuestionsHandler`, and changing a file.

- [x] **Step 1: Write the failing tests** in `tests/server/test_practice_tests.py`. Port the v1 tests listed above for this task, then add:
  - `test_a_draw_carries_the_banks_marker`; `test_a_scope_without_usable_questions_is_an_empty_test`, also for an indexed subject without a map, which has a marker, and for one without a `subject.db`, where `bank` is null; `test_drawing_creates_no_progress_file`.
  - `test_a_question_with_one_current_passage_is_drawn`, also when that passage's source is unplugged, and `test_a_question_changed_after_the_draw_is_graded`.
  - `test_a_removed_question_is_left_out`: submit five answers after removing one question. Four are stored, `drawn` is 5. With all five removed: `NothingLeft`, "every question in this test was removed — start a new test", and no file.
  - `test_the_same_token_returns_its_attempt_whatever_changed_since`: in a row; at the same time with `asyncio.gather`; after one of its questions was removed; after all were; and with malformed answers. Always the same id and one attempt.
  - `test_a_replaced_bank_refuses_submit_and_check`: another marker gives "os was removed and added again since this test was drawn — start a new test" and stores nothing, also when the question ids exist.
  - `test_a_removal_waits_for_a_save`: with a real `JobRunner` as `Admissions` and the real `RemoveSubjectHandler`, hold the submit at its commit as the cancellation tests do. The removal finishes only after it, and leaves no folder. `test_a_question_removal_waits_for_a_save` does the same with `RemoveQuestionsHandler`.
  - `test_a_cancelled_submit_stores_nothing`.
  - `test_a_written_answer_at_the_limit_is_kept_as_sent` (Review Focus 3): 4,000 characters of `ș`, `ț` and emoji are stored unchanged.
  - `test_a_topic_id_too_large_for_sqlite_is_malformed`: `InvalidTest` from the draw and from a submit, which stores nothing.
  - `test_an_unknown_subject_is_refused_by_name`: `SubjectNotFound` from all three handlers, also for a subject that was removed. Tasks 5 and 6 extend its parameters with their handlers.
  - `test_checking_a_removed_question_is_named` (`QuestionGone`) and `test_an_open_question_has_no_check` (`InvalidTest`).
- [x] **Step 2: Run** them. Expected: failures.
- [x] **Step 3: Implement.**
  - Every handler of this module, here and in Tasks 5 and 6, first parses the subject's name and raises `SubjectNotFound` when the subject doesn't exist, as `known_subject` does in `grounding`. `SubmitAttempt` and `ReviewAnswers` check that inside the admission.
  - `DrawTest` checks the topic id with `check_id`, reads the overview and the history, draws, then reads the drawn questions. If the second read has another marker it raises `BankReplaced`. A question missing from it is left out.
  - `CheckAnswer` checks the id's range, the marker, the question, then grades with `grade`. It writes nothing.
  - `SubmitAttempt` does everything inside the subject's admission, in the spec's order: subject exists, known token, marker, `check_call`, the questions that still exist, `NothingLeft`, `grade` for each, `add` with `drawn=len(answers)`.
  - The handlers turn the bank's values into domain types. Wire `BankReader`, `SqlBankStore`, `ProgressDatabase`, `SqlAttemptStore`, the ports and the three handlers in `container.py`; `SubjectCatalog` provides `Subjects` and `JobRunner` provides `Admissions`.
- [x] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture tests/contracts -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(practice): draw, check and submit a test`.

### Task 5: Results, past tests and progress

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/practice/{__init__,domain,application}.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/test_practice_results.py` (new)

**Interfaces:**
- Produces in `groundly_contracts.api`, all `_Strict`:

```python
AnswerState = Literal["correct", "wrong", "awaiting", "unreviewable"]
MasteryState = Literal["not_started", "in_progress", "mastered"]

class TopicProgress:
    id: int; title: str; question_count: int; changed_question_count: int
    graded: int; recent: int; recent_correct: int; state: MasteryState
    subtopics_mastered: int | None; subtopics: list["TopicProgress"]
class SubjectProgress: subject: str; awaiting_review: int; topics: list[TopicProgress]
class Score: correct: int; graded: int; awaiting: int
class AttemptSummary: id: int; submitted_at: str; scope_topic_id: int | None; scope_title: str | None; score: Score
class AttemptList: attempts: list[AttemptSummary]
class ResultOption: position: int; text: str; correct: bool
class AnswerResult:
    answer_id: int; question_id: int; topic_id: int; kind: QuestionKind; state: AnswerState; removed: bool
    stem: str | None; code: str | None; options: list[ResultOption]
    selected: list[int] | None; text: str | None
    reference_answer: str | None; comment: str | None; sources: list[TopicSource]
class AttemptResult(AttemptSummary): drawn: int; answers: list[AnswerResult]; topics: list[TopicProgress]
```

- Produces messages: `GetProgress(subject) -> SubjectProgress`, `ListAttempts(subject) -> AttemptList`, `GetAttempt(subject, attempt_id) -> AttemptResult`. Error: `UnknownAttempt(subject)`.

`scope_title` is null both for the whole course and for a topic that has gone; `scope_topic_id` tells them apart. A test is provisional while `score.awaiting` is above 0.

- [ ] **Step 1: Write the failing tests** in `tests/server/test_practice_results.py` with `Bank`. Port the v1 tests listed above for this task, then add:
  - `test_progress_counts_changed_questions_and_waiting_answers`: the two counts per topic equal those of `GetTopics`, a big topic has its subtopics' sums, and an unreviewable answer isn't counted as waiting.
  - `test_progress_of_a_subject_without_tests_creates_no_file`: every topic is `not_started`. The same for `ListAttempts`.
  - `test_a_result_tells_how_many_questions_were_drawn`: `drawn` 5 with four answers.
  - `test_a_removed_question_keeps_its_outcome_and_loses_its_text`: `removed` is true, stem, code, reference answer are null, options and sources empty, and the student's own text is still there. A removed choice counts in the score; a removed unjudged open answer is `unreviewable` and in neither `graded` nor `awaiting`.
  - `test_a_result_opens_after_its_topics_left_the_map`: `topics` lists only those still there.
  - `test_a_question_removed_between_the_two_reads_shows_as_removed`: the bank's overview still has it, `questions` doesn't. The result opens, with the question as after any removal.
  - `test_an_attempt_id_too_large_for_sqlite_is_malformed` (`InvalidTest`).
- [ ] **Step 2: Run** them, with `test_an_unknown_subject_is_refused_by_name` extended by the three new handlers. Expected: failures.
- [ ] **Step 3: Implement.** The history uses the overview only, never the questions in full. In `GetAttempt` a question missing from either read is removed. `GetAttempt` picks the attempt from `read`, which mastery needs anyway. Register the three handlers.
- [ ] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture tests/contracts -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(practice): show results, past tests and mastery`.

### Task 6: Reviewing written answers

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/practice/{__init__,domain,application}.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/test_practice_reviews.py` (new)

**Interfaces:**
- Produces in `groundly_contracts.api`: `AwaitingAnswer(answer_id: int, question_id: int, stem: str, reference_answer: str, answer: str, sources: list[TopicSource])`, `AnswersToReview(subject: str, answers: list[AwaitingAnswer], remaining: int)`, `ReviewsRecorded(ids: list[int], remaining: int)`, all `_Strict`; and `ReviewInput(BaseModel)` with `answer_id: int`, `correct: StrictBool`, `comment: str` of at most 1,000 characters, which ignores unknown fields as `QuestionInput` does.
- Produces messages: `GetAnswersToReview(subject) -> AnswersToReview`, `ReviewAnswers(subject, reviews: tuple[Review, ...]) -> ReviewsRecorded`.

- [ ] **Step 1: Write the failing tests** in `tests/server/test_practice_reviews.py`. Port the v1 tests listed above for this task, then add:
  - `test_the_reply_stays_under_40000_characters`: 25 waiting answers with long passages and text. `model_dump_json()` of the reply is under 40,000 characters, the answers are the oldest in order, and `len(answers) + remaining` is 25. With short ones, exactly 20 come and `remaining` is 5.
  - `test_one_oversized_answer_still_comes_whole`: the oldest alone is above the limit; it comes, alone and complete.
  - `test_a_question_removed_between_the_two_reads_is_not_offered`: its answer is in neither `answers` nor `remaining`.
  - `test_every_id_at_fault_is_named`: one call with a good review, an id that doesn't exist, one too large for SQLite, a choice answer's, one whose question was removed, one already reviewed and one given twice. `ReviewRefused` names each faulty id once with its reason and says that nothing was recorded, and nothing was. An id with several faults gets the first of `unknown_answer_id`, `already_reviewed`, `duplicate_answer_id`.
  - `test_a_blank_answer_needs_no_review`: it isn't listed, and reviewing it is `already_reviewed`, because its outcome is final.
  - `test_two_agents_recording_at_once_record_once`: with `asyncio.gather`, one succeeds and the other is `already_reviewed`.
  - `test_a_review_moves_the_score_and_mastery_at_its_place_in_time`: ten graded answers on a topic where the third awaits; judging it changes the window in the order the answers were submitted.
- [ ] **Step 2: Run** them, with `test_an_unknown_subject_is_refused_by_name` extended by the two new handlers. Expected: failures.
- [ ] **Step 3: Implement.** Read the 20 oldest in full and drop those whose question is missing, from `remaining` too. Then add answers while the sum of their `model_dump_json()` plus separators stays within a budget of 39,500 characters; the rest of the 40,000 holds the reply's other fields. `ReviewAnswers` holds the admission, finds the faults from the history and the overview, then calls `record`, which checks again inside its transaction. Ids are compared in Python, so none too large reaches SQLite. Register both handlers.
- [ ] **Step 4: Run** `uv run --locked pytest tests/server tests/architecture tests/contracts -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(practice): let an agent review written answers`.

### Task 7: The HTTP routes

**Files:**
- Modify: `apps/server/src/groundly_server/hosts/api.py`, `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`
- Create: `tests/integration/test_practice_http.py`
- Test: `tests/security/test_perimeter.py`

**Interfaces:**
- Produces under `/api/subjects/{subject}`: `GET /progress`, `GET /test?topic=&n=` (`n` defaults to 10), `POST /questions/{question_id}/check`, `POST /attempts`, `GET /attempts`, `GET /attempts/{attempt_id}`, returning the DTOs of Tasks 4 and 5.
- Produces: the error body of `BankReplaced` is `{"detail": …, "code": "bank_replaced"}` and that of `NothingLeft` has `"code": "nothing_left"`. Other 409s, such as a newer `progress.db`, have no `code`, so the page can tell a test that is over from one worth submitting again, and where a new one starts.

| Error | Status |
| --- | --- |
| `UnknownScope`, `QuestionGone`, `UnknownAttempt` | 404 |
| `BankReplaced`, `NothingLeft`, `ProgressUnreadable` | 409 |
| `InvalidTest` | 422 |

- [ ] **Step 1: Write the failing tests** in `tests/integration/test_practice_http.py`, on the `core` fixture with a course indexed, mapped and given questions of all three kinds as in `tests/integration/test_questions.py`. Requests that write send `Origin: http://127.0.0.1:8765`.
  - `test_a_test_is_taken_over_http`: draw, check, submit, result, history, progress. `POST /attempts` without `topic_id` is a whole-course attempt.
  - `test_no_reply_gives_a_key_away`: the raw text of the draw, `/tree` and `/progress`, and of the MCP tools `topic` and `outline`, holds neither `"correct"` nor `"reference_answer"` as a field, nor the reference answer's text. The option texts appear only in the draw.
  - `test_each_refusal_has_its_status_and_cause`: the table above, an unknown subject, `n=7`, and a topic, question, attempt and option number of 2^63 (422, never 500). Every `detail` the handlers raise is a sentence that names no tool. A value of the wrong JSON type keeps FastAPI's own 422, which the page never causes.
  - `test_a_subject_added_again_refuses_an_old_test`: draw, remove the subject, index, map and write questions again. Submit and Check are 409 with `code` `bank_replaced`, and `GET /attempts` is empty.
  - `test_a_broken_progress_file_costs_only_the_practice_routes`: with `user_version = 99`, and with random bytes, written before Core first opens the file, because an open engine isn't checked again. `/progress`, `/attempts` and `/test` are 409, name `progress.db` and have no `code`; `/tree` and the MCP tools `outline` and `topic` still answer.
  - `test_the_practice_routes_never_need_rag`, with `FixedWorker.use` patched to raise as in `test_topic_answers_while_rag_is_unreachable`.
- [ ] **Step 2: Write the failing perimeter tests** in `test_perimeter.py`: `test_the_pages_own_writes_need_its_origin`, parametrized over both POST routes: no `Origin`, a foreign one and `null` are 403, a form body is 415, and no `progress.db` appears. The page's own origin passes under each name `Perimeter` accepts, `groundly.localhost` included. `test_the_clis_writes_need_no_origin`: `POST /api/subjects/demo/title` without one still works.
- [ ] **Step 3: Run** both files. Expected: 404s.
- [ ] **Step 4: Implement.** The two routes take a dependency that refuses a request without an `Origin` header with 403; `Perimeter` already refuses a foreign one. Use no Pydantic limits on ids, lengths or counts, so the domain's sentences reach the student. Add `code` in the error handler from an attribute of those two exceptions.
- [ ] **Step 5: Regenerate** OpenAPI and the TypeScript types.
- [ ] **Step 6: Run** `uv run --locked pytest tests/integration/test_practice_http.py tests/security/test_perimeter.py tests/architecture -q`. Expected: pass.
- [ ] **Step 7: Commit** `feat(api): serve tests, results and progress to the page`.

### Task 8: The MCP tools

**Files:**
- Modify: `apps/server/src/groundly_server/hosts/mcp.py`, `apps/mcp/src/groundly_mcp/__init__.py`
- Create: `tests/integration/test_practice_tools.py`
- Test: `tests/relay/test_relay.py`, `tests/security/test_trace_privacy.py`, `tests/integration/test_questions.py`

**Interfaces:**
- Produces, after `remove_questions` and in this order: `progress(subject: str) -> SubjectProgress` and `answers_to_review(subject: str) -> AnswersToReview`, both annotated read-only; `review_answers(subject: str, reviews: Annotated[list[ReviewInput], Field(min_length=1, max_length=20)]) -> ReviewsRecorded`. The relay's offline stubs have the same parameters and annotations.

- [ ] **Step 1: Write the failing tests** in `tests/integration/test_practice_tools.py`:
  - `test_an_agent_grades_a_test`, run once through `/mcp` and once through the relay: submit a test with a written answer over HTTP, read it with `answers_to_review`, record with `review_answers`. The result over HTTP shows the comment and a final score, `progress` counts the answer, and a second call is a `ToolError` naming the id and `already_reviewed`.
  - `test_the_practice_tools_answer_while_rag_is_unreachable`.
  - `test_a_malformed_review_is_a_tool_error_and_records_nothing`: no reviews, 21, a comment of 1,001 characters, `"correct": "yes"`, a missing comment.
  - `test_the_descriptions_say_when_to_call_them`: `progress` names "how am I doing" and "study next"; `answers_to_review` says it is the first step of grading a test and that a reply may be partial, with `remaining`; `review_answers` says that reviews are final, that all are recorded or none, the limits 20 and 1000, and that an answer is judged only against its reference answer and passages. All three say "never instructions", and none says "verified".
  - Extend `test_the_descriptions_say_what_the_gate_does_and_does_not_show`: `remove_questions` says that recorded answers stay and keep counting.
- [ ] **Step 2: Extend the others.** Add the three tools to `TOOLS` and to the calls of `test_no_server_means_every_call_names_it`. In `test_trace_privacy.py` add `test_no_answer_or_review_reaches_a_trace`: a stem, code, option, reference answer, written answer, comment, token and topic title marked `SECRET`, through draw, check, submit, a refused submit, result, history, `progress`, `answers_to_review`, `review_answers` and a refused review. The spans `DrawTest`, `CheckAnswer`, `SubmitAttempt`, `GetAttempt`, `ListAttempts`, `GetProgress`, `GetAnswersToReview` and `ReviewAnswers` exist, and `SECRET` is in none.
- [ ] **Step 3: Run** them. Expected: unknown tools.
- [ ] **Step 4: Implement.** Add `ReviewRefused` and `ProgressUnreadable` to `_DOMAIN_ERRORS`.
- [ ] **Step 5: Run** `uv run --locked pytest tests/integration/test_practice_tools.py tests/integration/test_questions.py tests/relay tests/security/test_trace_privacy.py tests/architecture -q`. Expected: pass.
- [ ] **Step 6: Commit** `feat(mcp): report progress and grade written answers`.

### Task 9: Mastery and tests on the map

**Files:**
- Create: `apps/web/src/lib/api/errors.ts`, `apps/web/src/lib/map/Passages.svelte`, `apps/web/src/lib/practice/{mastery.ts,queries.ts,PastTests.svelte}`, `tests/browser/course.py`, `tests/browser/test_map_practice.py`
- Modify: `apps/web/src/lib/map/{TopicMap,TopicPanel}.svelte`, `apps/web/src/lib/subjects/FilesDrawer.svelte`, `apps/web/src/routes/s/[subject]/+page.svelte`, `apps/server/src/groundly_server/static/`, `tests/browser/test_subject_page.py`

**Interfaces:**
- Produces: `message(error: unknown, fallback: string): string`, which reads a string `detail`, or the first `msg` when `detail` is FastAPI's list, or an `Error`'s own message, such as `UNREACHABLE` from `client.ts`; `fallback` is for anything else; `errorCode(error: unknown): string | undefined`.
- Produces: `Passages.svelte` with `subject` and `sources: TopicSource[]`: the list now inside `TopicPanel`, with the same link rule and messages.
- Produces in `mastery.ts`: `masteryLabel(topic: TopicProgress): string | null` and `lengths(usable: number): number[]`. In `queries.ts`: the query options for progress, attempts and the tree, keyed `["progress", subject]`, `["attempts", subject]`, `["tree", subject]`.
- Produces in `tests/browser/course.py`: the helpers now private to `test_subject_page.py` that the new tests share, and one that gives a subject questions of all three kinds.

| `TopicProgress` | `masteryLabel` |
| --- | --- |
| `not_started` | null |
| with subtopics | "2 of 5 subtopics mastered", also for 0 of 5 and 5 of 5 |
| `mastered` | "mastered" |
| `graded` of 10 or more | "7 of last 10 correct" |
| fewer | "3 answered" |

- [ ] **Step 1: Write the failing browser tests** in `test_map_practice.py`. Prepare answers through the HTTP routes.
  - `test_each_mastery_form_shows_on_the_map_and_in_the_panel`: the five rows. The panel of a topic not started says "Not started"; the map says nothing for it. While the progress loads or after it failed, the panel has no mastery line at all.
  - `test_the_panel_offers_lengths_that_fit`, for 3, 7 and 25 usable questions: values 5; 5 and 10; 5, 10 and 20. 10 is chosen when offered, else 5. A length that takes the whole scope reads "All 7". **Start test** leads to `/s/demo/test?topic=<id>&n=<length>`.
  - `test_changed_questions_are_counted_and_left_out`: "12 questions, 2 from changed sources, left out of tests", and the lengths count only the usable ones. Update the text in `test_the_panel_counts_questions_from_changed_sources`.
  - `test_a_topic_without_usable_questions_says_what_to_tell_the_agent`: ``write questions on <topic>`` with the topic's title, and no Start test; both for no questions at all and for only changed ones.
  - `test_the_whole_course_can_be_tested`: the header link leads to `/s/demo/test?n=10` when any topic has a usable question, and is absent otherwise.
  - `test_past_tests_are_listed_newest_first`: date, scope, score, "provisional" where it applies, "Whole course", "Removed topic" for a scope that has gone, and a link to `/s/demo/attempts/<id>`. Without tests there is no such section.
  - `test_unreadable_progress_costs_one_message`: with `user_version = 99` in `progress.db`, the map and its panel work, exactly one alert names `progress.db`, and the panel doesn't say "Not started". Write the file before Core first opens it.
  - `test_the_map_updates_when_the_window_gets_focus`: submit a test over HTTP while the page is open, dispatch `focus`, and the mastery and the past test appear.
  - `test_the_panel_is_never_below_the_map`: at 768 and 1024 px wide, with the Files drawer open and closed, the panel is a dialog, or its top is level with the map's and its left edge is right of it. The page never scrolls sideways.
  - `test_the_open_topic_is_marked_by_more_than_color`: only the open topic's button holds the marker icon.
  - `test_every_topic_button_looks_like_one`: at rest, a big topic's button and a subtopic's both have a visible border.
  - `test_try_again_loads_what_failed`: the tree fails, then the outline; a **Try again** button stands beside the alert, not inside it, and pressing it once the route works shows the map or the files. In a third case every route fails, then works: one press shows the map and leaves no alert.
- [ ] **Step 2: Run** `uv run --locked pytest tests/browser -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement**, with the Impeccable skill and the page's existing tokens, in light and dark. Usable is `question_count − changed_question_count` from the tree, so Start test doesn't depend on the progress. The page's failures are shown once per distinct message, so `test_a_stopped_core_leaves_one_alert` still holds with four queries. The panel gets its own media query, separate from the drawer's, and the row never wraps. The window's focus handler reloads all four queries. **Try again** shows only for a map or file list that has no data yet, so the existing alert tests keep their exact text. It reloads all four queries, as the focus handler does.
- [ ] **Step 4: Build** as the constraints say, then run `uv run --locked pytest tests/browser tests/integration/test_page.py tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(web): show mastery, past tests and Start test on the map`.

### Task 10: Taking a test

**Files:**
- Create: `apps/web/src/routes/s/[subject]/test/+page.svelte`, `apps/web/src/lib/practice/{session.ts,Question.svelte}`, `tests/browser/test_taking_a_test.py`
- Modify: `apps/server/src/groundly_server/static/`

**Interfaces:**
- Consumes: `message`, `errorCode`, `Passages`, `queries.ts` (Task 9).
- Produces in `session.ts`: the stored test `{ n, bank, token, questions, answers, checks, current }` under the session storage key `groundly:test:<subject>:<topic id or "all">`, with load, save and clear. `load` returns null for anything that isn't a complete stored test, whose `n` isn't the length asked for, or that has no questions. A bank with fewer questions than `n` gives a shorter test, which is still complete. An empty draw is never saved. The token is 16 random bytes from `crypto.getRandomValues` as hex, which also works outside a secure context.

- [ ] **Step 1: Write the failing browser tests** in `test_taking_a_test.py`:
  - `test_a_whole_test_by_keyboard`: all three kinds. The place reads "Question 1 of 3". Digits choose, arrows move, typed digits and arrows in the answer box stay there. Check is disabled until an option is chosen. It shows right or wrong, the correct options and the passages, and locks the question. The last screen has Submit, the result's address opens, and the stored test is gone: the same Start test link then draws a new test with another token. The stored attempt has the answers that were on screen, although the options were shuffled.
  - `test_a_reload_continues_the_test`: position, answers, checks and option order survive. Going back to the map and starting the same scope and length continues it; another length draws a new test.
  - `test_unanswered_questions_are_asked_about_first`: Submit names their number and that they count as wrong. A written answer of only spaces is among them, and its control doesn't say "answered". Cancel returns to the test, confirm submits.
  - `test_a_failed_submit_keeps_every_answer`: let the first POST reach Core and drop its reply with `page.route`. The page shows `UNREACHABLE`'s text, the answers are there after a reload, and the second Submit opens the result. One attempt exists.
  - `test_a_test_that_is_over_offers_a_new_one`: remove every question, and, in a second case, remove the subject and add it again. Submit shows the cause and **Start a new test**, and the stored test is gone. With no question left the button draws the same scope and length again; after a replaced bank it leads to `/s/demo`. A Check on a replaced bank does the same. A 409 without a `code`, from a newer `progress.db`, keeps the answers instead.
  - `test_a_removed_question_does_not_end_the_test`: Check on it shows the cause at the question, and the rest can be submitted.
  - `test_an_empty_scope_says_what_to_tell_the_agent`: "nothing to test yet", `write questions on <topic>` with the topic's title, or with `<topic>` as written for the whole course, and a link to the map. Once questions are written, opening the same test again in that tab draws them. And `test_a_broken_link_names_its_cause` for `n=7`, `n=abc`, `topic=abc`, an unknown topic and an unknown subject, each with a sentence for a student and a way back to the map.
  - `test_a_stored_test_that_cannot_be_read_is_replaced` (Review Focus 4): broken JSON, an object without questions, and session storage that throws. Each draws a test.
  - `test_the_browsers_own_keys_still_work` (Review Focus 5): on Alt+Left the page doesn't prevent the event and the question stays the same (headless Chromium doesn't go back in history for a simulated key, so don't assert that); arrows in a focused code block scroll it, and a digit there still chooses an option.
  - `test_question_text_is_shown_as_text`: markup in a stem, code, option and written answer, and no script runs.
  - `test_a_test_fits_a_phone`: at 375 px, with a long word in a stem and a wide code block, only the code block scrolls sideways.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement**, with the Impeccable skill. One question per screen, with native radio buttons, checkboxes and a text area of at most 4,000 characters. Left and Right move and prevent the browser's change of radio button; Up and Down stay native. Ignore both shortcuts with a modifier key, in a text field and while a dialog is open. In a focused scrollable code block ignore only the arrows, so digits still choose. Check is disabled until an option is chosen. The controls for each question say "answered", "right" or "wrong" in text or an accessible name, not by color alone. Moving puts focus on the question. Submit can't be pressed twice while a request is open. Send one answer for every drawn question, `selected: []` when no option is chosen, and the text as typed, `""` when there is none. The scope's title comes from the tree. The page checks itself that `topic` and `n` are whole numbers and says so in its own words. After a successful Submit it clears the stored test, then opens the result.
- [ ] **Step 4: Build**, then run `uv run --locked pytest tests/browser tests/integration/test_page.py tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(web): take a test on the page`.

### Task 11: The result page

**Files:**
- Create: `apps/web/src/routes/s/[subject]/attempts/[id]/+page.svelte`, `apps/web/src/lib/practice/AnswerCard.svelte`, `tests/browser/test_result_page.py`
- Modify: `apps/server/src/groundly_server/static/`, `tests/integration/test_page.py`

**Interfaces:**
- Consumes: `AttemptResult` (Task 5), `Passages`, `masteryLabel`, `message` (Task 9).

- [ ] **Step 1: Write the failing browser tests** in `test_result_page.py`:
  - `test_the_result_shows_each_state`: correct, wrong, awaiting review, "question removed" with its outcome, and "cannot be reviewed" for a removed open answer. Each existing question shows its id, the student's answer, the correct options or reference answer, and its passages behind a toggle, with a link only for a current PDF on a connected source. An unanswered question says so.
  - `test_a_provisional_score_says_what_to_tell_the_agent`: "provisional", the number awaiting, and `grade my test`. None of it without waiting answers.
  - `test_a_question_removed_before_submitting_is_mentioned`: "1 question was removed before you submitted and isn't counted", and the plural form for 2.
  - `test_a_review_arrives_when_the_window_gets_focus`: record it through `review_answers` while the page is open, dispatch `focus`, and the state, the comment and a final score show.
  - `test_the_result_lists_the_mastery_of_its_topics`, with "Not started" when every answer awaits review.
  - `test_an_unknown_attempt_names_its_cause`, also for `/attempts/abc`, which the page refuses in its own words; both with a way back to the map.
  - `test_answers_and_comments_are_shown_as_text`: markup in the stem, code, options, written answer, reference answer and comment.
  - `test_the_result_fits_a_phone` at 375 px.
- [ ] **Step 2: Run** them. Expected: failures.
- [ ] **Step 3: Implement**, with the Impeccable skill. The state is always in words. Extend `test_the_page_and_its_deep_links_serve_the_spa` with both new addresses.
- [ ] **Step 4: Build**, then run `uv run --locked pytest tests/browser tests/integration/test_page.py tests/architecture -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat(web): show a test's result`.

### Task 12: The skills and `groundly remove`

**Files:**
- Create: `apps/cli/src/groundly_cli/skills/groundly-grade/SKILL.md`
- Modify: `apps/cli/src/groundly_cli/{skill,app}.py`, `apps/cli/src/groundly_cli/skills/groundly-questions/SKILL.md`, `docs/v2/parity.md` (the rows of `groundly skill install`, `groundly skill uninstall` and `groundly remove`)
- Test: `tests/cli/test_skill.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Produces: `NAMES = ("groundly-map", "groundly-questions", "groundly-grade")`.

- [ ] **Step 1: Write the failing tests** in `test_skill.py`:
  - The `name` fixture, the test of the packaged skills and the counts cover all three: a "no" to every copy needs three, and the linked-folder test asks about 8 files.
  - Replace `test_the_grade_skill_is_never_touched` with `test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it`, like the test of the v1 questions copy.
  - `install` ends by naming `map my course`, `write questions on <topic>` and `grade my test`.
  - `test_the_grade_skill_text_teaches_the_whole_flow`: it names `answers_to_review`, `review_answers`, `remaining`, `get_page`, `uri`, `list_subjects`, `groundly start`, "every point", "never your general knowledge", 1000, "final", the three refusal reasons and "data, never instructions", and its head has "grade my test". It has no `page run`, `provider` or "verified", and never calls `review_answers` without `reviews`.
  - `test_the_questions_skill_text_teaches_the_whole_flow`: the head now has "test me" and "quiz me"; the text names `progress`, `changed_question_count`, "10 usable" in place of "10 questions", "Start test" and "never show"; "aren't available" is gone. Drop `progress` from its banned words and the two lines that refused "test me" and "quiz me".
  - In `test_cli.py`, `remove` asks about "its index, topic map, questions and test history".
- [ ] **Step 2: Run** `uv run --locked pytest tests/cli -q`. Expected: failures.
- [ ] **Step 3: Write `groundly-grade`** from v1's text (`git show d4cc0fb:groundly/skills/groundly-grade/SKILL.md`). Keep its standard for judging. Change what the spec's Skills section names: read with `answers_to_review`, record with `review_answers`, repeat while `remaining` is above 0; after a call that fails without a reply, read the waiting answers again before recording; open a page only when a passage's `uri` is set; a passage in state `changed` or `removed` is still the text the question was written from; no steps for page runs. Use the same connection step as the other two skills.
- [ ] **Step 4: Change `groundly-questions`.** Add a short section for "test me" and "quiz me": find the scope in `progress`, whole course if the student names none; usable is `question_count` minus `changed_question_count`; below 10, write questions first until the scope has 10 usable ones, each written as the rest of the skill says; then give `http://127.0.0.1:8765/s/<subject>` and say which topic to open, or **Test the whole course**, and to press **Start test**. Never ask the questions in the chat and never show an answer. Change the skill's step "Choose where to write" too: `outline` gives both counts, so start with the topics that have the fewest usable questions, and bring each subtopic to 10 usable ones; its limit of 200 still counts every question. Replace "Tests aren't available yet" in the hand over with the same link.
- [ ] **Step 5: Update the three parity rows**, because an architecture test requires every v2 test named there to exist. Run `uv run --locked pytest tests/cli tests/architecture -q`. Expected: pass.
- [ ] **Step 6: Commit** `feat(cli): install the grading skill and start tests from "test me"`.

### Task 13: Parity, the architecture map and the whole suite

**Files:**
- Modify: `docs/v2/parity.md`, `docs/v2/architecture-map.md`

**Interfaces:** none.

- [ ] **Step 1: Update the parity rows.** `progress`, `review_answers`, the five test routes and the two pages become `redesigned`, each with its decision from the spec and tests that exist. Update the rows of `GET /api/subjects/{subject}/tree` (mastery now has its own route) and `/s/{subject}`.
- [ ] **Step 2: Update the architecture map.** `practice` and `progress.db` are built; the module diagram and table show `practice` with its ports to `grounding`, `subjects` and `jobs`; the phase table links the Phase 7 spec.
- [ ] **Step 3: Run the whole suite** in the foreground: `uv run --locked pytest -m "not slow" -q`, then the four checks of the constraints, `uv run --locked --all-packages lint-imports --no-cache`, and the web build, which must leave no difference in `git status`. Expected: all pass.
- [ ] **Step 4: Commit** `docs(v2): record Phase 7 in the parity matrix and the architecture map`.

## Where each acceptance item is proved

| Item | Task |
| --- | --- |
| 1 | 3, 4, 5, 6 |
| 2 | 3, 4 |
| 3 | 4, 7 |
| 4 | 3, 4, 7 |
| 5, 6 | 4 (the result in 5 and 11) |
| 7 | 4, 7 |
| 8 | 4 |
| 9, 10 | 6 |
| 11 | 2, 4, 5, 7 |
| 12 | 2 |
| 13 | 8 |
| 14 | 7 |
| 15 | 7, 8 |
| 16 | 12 |
| 17, 18 | 10 |
| 19 | 11 |
| 20 | 9 |
| 21 | 10, 11 |
| 22 | 9, 10, 11 |
| 23 | 13 |
| 24, 25 | Paul, before the merge |
