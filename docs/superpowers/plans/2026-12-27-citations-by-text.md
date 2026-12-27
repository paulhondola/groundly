# `citations-by-text` — Keep a citation while its text is in the file Implementation Plan

Run with `/deliver`.

**Goal:** After a file is edited, a citation stays current while its exact text is still in the file, in either index, and shows the handle of a passage that holds it.

**Architecture:** RAG gets one operation that rebuilds a file's pages from its stored passages and looks for the citations' texts in them. Core asks it at the end of each completed run and in an import, checks every answer, and stores the page as a confirmation and the handle in a new table, per citation and index. A handle counts only while its file's outcome is the one it was found under.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Mediary, Dishka, SQLAlchemy Core, SQLite, pytest. No new dependency.

**Spec:** [Several indexes design](../specs/2026-12-22-v2-phase-5b2-several-indexes-design.md), the parts marked `citations-by-text` · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `citations-by-text`, [#107](https://github.com/paulhondola/groundly/issues/107)

**Takes over:** [#77](https://github.com/paulhondola/groundly/issues/77), the crafted bundle whose evidence holds a real passage's handle, the unused `files` argument of `MapData.load`, and the uncut path in the import's citation refusal · [#139](https://github.com/paulhondola/groundly/issues/139), the placeholder in `FileState`

**Rule files changed:** `.claude/rules/grounding-and-privacy.md`

**Shared code:** `apps/server/src/groundly_server/container.py` `CoreProvider`, section 7 of the architecture spec and `docs/v2/architecture-map.md` with `agent-choice`; `citations-by-text` lands second · `services/rag/src/groundly_rag/app.py` `create_app`, `tests/integration/test_index_presets.py`, `tests/rag/test_presets.py` `test_both_presets_are_pinned`, section 7 and the map with `granite-engine`; `granite-engine` lands second

**Approved runs:** Task 9: Write questions, at most 2 runs

**Paul's part:** none.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec first. "Item N" is a Must item of the spec.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server or any process you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Course material is private. Counts, scores, times and settings may go in commits, notes and documents. Passages, file names, queries and topic titles may not. Never commit `bench/reference/` or `bench/results/`.
- Nothing of `index-switch`: no switch, no deletion, no second index beside an active one. A lookup before a switch is that card's.
- `subject.db` goes to the next version after `main`'s, once, in Task 4. No open phase changes it. If `main` moved its version meanwhile, take the next one and add its schema to the upgrade tests. `index.db` keeps its schema.
- MCP tools and their inputs don't change. Only the description of `topic` and the docstring of `TopicPassage` in its output schema do.
- A stored citation's key is never shown to an agent, logged, or sent to RAG. No text, file name, path or index name goes into a log line or a span.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/ui && pnpm run gen:api)`, and commits what they change. Task 6 runs the export because it edits a docstring, and expects no change.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests come from reading the code: if another one fails because it asserts what the spec replaces, change it too and say so in the task's note.
- Each task ends green on the tests its run step names, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the new tests with `--continue-on-collection-errors` and saw them fail for the stated reason.

## Review Focus

1. A page repeats one short line thousands of times and is asked about 500 citations. It answers within the request's 60 seconds, without a model (Task 1).
2. A citation's text holds characters with a meaning in patterns, such as `a[i]*(b+c)`, or only whitespace. It is matched as written, or not found, and never raises (Task 1).
3. RAG fails on one file of a lookup. The other files' citations are still stored, and the next completed run looks for the rest (Task 4).
4. Two sources hold a file with the same relative path. A citation of one is never confirmed from the other (Task 4).
5. An import is cancelled between two files of its citation check. It ends as cancelled and places nothing (Task 4).

## File map

`S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.

| Path | Holds |
| --- | --- |
| `R/citations.py` (new) | A page from its passages, and where a text stands in it |
| `R/index_store.py`, `R/app.py` | A file's stored passages at one revision; the route `/citations` |
| `C/rag.py` | The lookup's request and reply; the pattern of a handle |
| `S/infra/rag.py` | `find_citations` and the check of its reply |
| `S/infra/subject_db.py` | The table of handles, confirmations without one, the upgrade |
| `S/modules/grounding/adapters/citations.py` (new) | Which citations to look up, and storing what was found |
| `S/modules/grounding/application/citations.py` (new) | `CitationLookup`, used after a run and by an import |
| `S/modules/grounding/{domain,adapters,application,ports.py}` | Gates store handles, reads take them from the table, bundles carry none |
| `S/modules/{indexing,sharing}`, `S/container.py` | Who asks for a lookup |
| `S/hosts/mcp.py`, `C/api.py`, `C/skills/groundly-questions/SKILL.md`, `apps/cli/src/groundly_cli/app.py`, `.claude/rules/grounding-and-privacy.md` | Wording |
| `bench/retrieval/citations.py` (new) | Item 13 |

## Where each Must item is proven

| Item | Task | Test or check |
| --- | --- | --- |
| 8 | 1, 4 | `test_the_handle_is_identical_then_shortest_then_first`, `test_a_current_citation_keeps_its_page`, `test_edited_files_keep_their_citations` |
| 9 | 1, 4 | `test_a_short_text_must_fill_its_lines`, `test_edited_files_keep_their_citations` |
| 11 | 4 | `test_a_containing_passage_is_cited_as_itself`, `test_two_citations_in_one_passage_show_its_handle` |
| 12 | 1, 2 | `test_every_presets_pages_rebuild_exactly`, `test_spans_that_do_not_fit_fall_back`, `test_a_window_with_line_breaks_at_both_ends_fits`, `test_a_text_moves_across_the_edge_between_two_parts`; Task 4's `test_more_than_500_citations_are_all_answered` |
| 13 | 7 | `bench.retrieval.citations` |
| 17 | 4, 5 | `test_a_text_not_on_its_page_is_refused_and_a_long_path_is_cut`, `test_a_refused_answer_places_nothing`, `test_a_bundle_of_9a_imports_with_its_confirmations` |
| 38 | 4, 5 | `test_a_rebuilt_index_drops_the_handles_of_its_earlier_passages`, `test_a_course_with_rebuilt_settings_round_trips` |
| 39 | 4 | `test_one_run_repairs_a_changed_citation_without_an_edit` |
| 40 | 4 | `test_a_stopped_run_leaves_every_handle`, `test_a_late_answer_stores_nothing`, `test_a_gate_stores_no_handle_for_a_file_indexed_again` |
| 41 | 2 | `test_a_refused_citation_answer`, `test_a_revision_the_index_does_not_hold_finds_nothing` |
| 42 | 5 | `test_an_edited_course_survives_two_round_trips` |
| 43 | 5 | `test_a_bundle_that_takes_real_handles_blocks_nothing`, `test_two_identical_passages_of_a_page_are_stored` |
| 44 | 4 | `test_each_earlier_version_upgrades_and_reads_back_equal`, `test_the_upgrade_files_only_handles_the_index_holds`, `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable` |
| 45 | 6 | `test_a_passage_without_a_handle_is_explained_once`, the pinned tool surface, `tests/architecture/test_openapi_drift.py` |
| 46 | 3 | The diff: one leaf rule, one handle pattern, no placeholder |
| 47 | 6 | `test_the_help_states_both_limits`, the rule file's diff |

---

### Task 1: Find a text in a file's stored passages

**Files:**
- Create: `R/citations.py`, `tests/rag/test_citations.py`

**Interfaces:**
- Consumes: `SourceSpan(block_order, start, end, locator)` and `Locator(page, char_start, char_end)`, which exist.
- Produces, in `R/citations.py`:

```python
@dataclass(frozen=True, slots=True)
class StoredPassage:
    id: int                          # its order in the file
    handle: str
    page: int | None
    heading_path: str | None
    text: str
    spans: tuple[SourceSpan, ...]    # empty when the index has none

@dataclass(frozen=True, slots=True)
class Place:
    page: int | None
    passage: StoredPassage | None    # the one behind the handle; None when no single one holds the text

def rebuild(passages: Sequence[StoredPassage]) -> tuple[str, list[int]] | None: ...
def find(passages: Sequence[StoredPassage], citations: Sequence[RagCitation]) -> list[Place | None]: ...
```

`RagCitation` comes in Task 2. Until then `find` takes any object with `text: str`, `page: int | None` and `current: bool`: declare a `Protocol` named `Wanted` in this module with these three read-only properties and use it as the type for good.

- [x] **Step 1: Write the failing tests** in `tests/rag/test_citations.py`. Build passages with the real chunkers and `OfflineTokenizer`, not by hand, except for the misfits.
  - `test_every_presets_pages_rebuild_exactly`: for every entry of `PRESETS`, and for the same chunker classes with sizes small enough to split blocks (`size=8, overlap=0`, `10/2` and `30/5`), over seeded random pages, numbered and not: `rebuild(...)[0] == "\n".join(block.text for block in page.blocks)`, and each passage's text stands at its place.
  - `test_a_window_with_line_breaks_at_both_ends_fits`: a `FixedChunker` window whose text starts and ends with the break between two blocks is on a page that rebuilds.
  - `test_spans_that_do_not_fit_fall_back`: `rebuild` is None for: no spans; a span ending at 2**63 − 1; a gap inside a block; a missing block number; a span of another page; a passage that doesn't read what stands at its place; a file without page numbers whose span has a page. For each, `find` still finds a text of 100 characters or more inside a passage, and a shorter one only when it is a passage's whole text, also for a current citation.
  - `test_a_short_text_must_fill_its_lines`: `x = 1` is found in `"  x = 1  \n"` and not in `"max = 1"`. It is found when it is the whole text of a passage cut from the middle of a line. Texts of 99 and 100 characters inside a longer line: only the second is found.
  - `test_a_current_citation_keeps_its_page`: with the text also on an earlier page, only the named page is searched. A short text that stands only mid-line on that page is found there. A current citation whose page lacks the text is None, although another page has it.
  - `test_another_citation_tries_its_page_first_then_the_others_in_order`.
  - `test_the_handle_is_identical_then_shortest_then_first`: an identical passage wins over an earlier longer one, then the shortest that covers the place, then the first of equal length. A short text whose only line-filling place no passage covers has a page and no passage, although a passage holds it mid-line elsewhere.
  - `test_a_text_across_two_passages_has_a_page_and_no_passage`.
  - `test_overlapping_places_are_all_seen`: `"a\na"` on the page `"a\na\na"` where only the second place is covered by a passage.
  - `test_a_text_moves_across_the_edge_between_two_parts`: a file without page numbers of more than 1,000,000 characters, in two parts, each one block with order 0 and its own `char_start`: a text across the edge is found.
  - `test_patterns_and_whitespace_are_plain_text`: `a[i]*(b+c)`, `^$`, `é` in both forms (they differ), and a whitespace-only text, which is found only as a whole passage or, for a current citation, anywhere on its page.
  - `test_a_repetitive_page_answers_500_citations`: one page of 1,000,000 characters that repeats a short line, 500 different texts: under 60 seconds.
- [x] **Step 2: Watch them fail:** `uv run --locked pytest tests/rag/test_citations.py`. The module doesn't exist.
- [x] **Step 3: Implement `rebuild`.** This body rebuilt every page exactly in a trial on 1,500 random pages, each cut by both chunkers at the three small sizes of step 1:

```python
def rebuild(passages):
    """A page's text and where each passage starts in it, or None when anything doesn't fit.
    Nothing is sized to a number in a span: an imported index can hold any number there."""
    page = passages[0].page

    def key(s):
        return (s.block_order,) if page is not None else (s.locator.char_start, s.block_order)

    for p in passages:
        if not p.spans or any(
            s.locator.page != page or (page is None and s.locator.char_start is None)
            for s in p.spans
        ):
            return None
    order = sorted({key(s) for p in passages for s in p.spans})
    if page is not None and order != [(n,) for n in range(len(order))]:
        return None
    pieces = {k: [] for k in order}
    leads = []
    for p in passages:
        widths = [s.end - s.start for s in p.spans]
        extra = len(p.text) - sum(widths) - (len(widths) - 1)
        first = p.spans[0]
        # A break that could stand before or after counts as the one before.
        lead = int(
            extra > 0 and first.start == 0 and key(first) != order[0] and p.text[0] == "\n"
        )
        if min(widths) < 0 or extra - lead not in (0, 1) or (extra > lead and p.text[-1] != "\n"):
            return None
        at = lead
        for n, (span, width) in enumerate(zip(p.spans, widths, strict=True)):
            if n:
                if p.text[at] != "\n":
                    return None
                at += 1
            pieces[key(span)].append((span.start, p.text[at : at + width]))
            at += width
        leads.append(lead)
    parts, starts, size = [], {}, 0
    for k in order:
        gap = int(k != order[0]) if page is not None else k[0] - size
        if gap not in (0, 1):
            return None
        parts.append("\n" * gap)
        size += gap
        starts[k] = size
        done = 0
        for start, piece in sorted(pieces[k]):
            if start > done:
                return None  # characters are missing inside the block
            new = piece[done - start :]
            parts.append(new)
            done += len(new)
        size += done
    text = "".join(parts)
    places = [
        starts[key(p.spans[0])] + p.spans[0].start - lead
        for p, lead in zip(passages, leads, strict=True)
    ]
    if any(at < 0 or not text.startswith(p.text, at) for p, at in zip(passages, places, strict=True)):
        return None
    return text, places
```

- [x] **Step 4: Implement `find`.** Group the passages by page, in the order they come, pages without a number first and the others ascending. Rebuild a page when it is first asked about and keep the result for the call. On one page, for a text `t`:
  1. A passage whose whole text is `t`: found, and the first of them is the passage. This holds on a page that wasn't rebuilt too.
  2. `len(t) >= 100`: found if `t` is in the page's text. The passage is the first in the order (length, id) whose text contains `t`. On a page that wasn't rebuilt, found only if there is such a passage.
  3. Shorter, page rebuilt: found if `t` fills whole lines somewhere. The passage is the first in the order (length, id) that covers one of those places from end to end. If there is no such place and the citation is current: found if `t` is on the page, with the passage as in 2.
  4. Otherwise not found on this page.

  Check `t in page_text` before anything slower. The places where `t` fills whole lines, with `core = t.strip()`, `before` and `after` the whitespace around it in `t`, and none when `core` is empty:

```python
re.compile(
    rf"^[^\S\n]*(?<={esc(before)})(?={esc(core)}{esc(after)})(?={esc(core)}[^\S\n]*$)", re.M
)   # one match a line; each place is match.end() - len(before)
```

  A current citation is looked for on its own page only. Any other: its own page first, then the others in order, and the first page that has it wins.
- [x] **Step 5: Run** `uv run --locked pytest tests/rag/test_citations.py`. All pass.
- [x] **Step 6: Commit** `feat(rag): find a citation's text in a file's stored passages`.

---

### Task 2: Ask RAG for it, and check what it answers

**Files:**
- Modify: `C/rag.py`, `R/index_store.py`, `R/app.py`, `S/infra/rag.py`
- Test: `tests/rag/test_citations.py`, `tests/rag/test_app.py`, `tests/rag/test_presets.py` (`REQUESTS_ABOUT_ONE_INDEX`), `tests/contracts/test_http_rag.py`

**Interfaces:**
- Consumes: Task 1's `find`, `StoredPassage`, `Place`.
- Produces, in `C/rag.py`:

```python
class RagCitation(_Strict):
    """`current` is whether the text is known to stand on `page` in the revision asked about."""
    text: str = Field(min_length=1)
    page: int | None = Field(ge=1)
    current: bool

class RagCitationsRequest(_Strict):
    """`home` is a staged home, directly under `transfers/`; None is the course's own."""
    home: str | None = None
    subject: str
    representation: IndexName
    file: RagIndexedFile
    citations: list[RagCitation] = Field(max_length=500)

class RagCitationPlace(_Strict):
    """`passage` is None when no single passage holds the text where it was found."""
    page: int | None = Field(ge=1)
    passage: RagPassage | None

class RagCitationsResponse(_Strict):
    """In the request's order; None where the text isn't in that revision."""
    places: list[RagCitationPlace | None]
```

- `IndexStore.file_passages(source: str, relative_path: str, sha256: str) -> list[StoredPassage]`: in the order of page then id, empty when the index doesn't hold the file at that revision. One SELECT, so revision and passages are of one moment.
- `HttpRag.find_citations(request: RagCitationsRequest) -> list[RagCitationPlace | None]`.

`RagStagedPassagesRequest` and its route stay until Task 5.

- [x] **Step 1: Write the failing tests.**
  - `tests/rag/test_citations.py`: `test_the_route_answers_for_a_course_and_for_a_staged_home` (the same index in both places gives the same answer, and no model is loaded); `test_a_revision_the_index_does_not_hold_finds_nothing` (all None, also when the held revision has the texts); `test_more_than_500_citations_in_one_request_are_refused` (422).
  - `tests/rag/test_app.py`: the parametrized refusals of a staged folder outside `transfers/`, behind a link or not directly under it (around line 1852) also cover `/citations` with a `home`. A missing index is 404.
  - `tests/contracts/test_http_rag.py`: `test_find_citations_returns_the_places_in_order`, and `test_a_refused_citation_answer`, parametrized, each raising `RagFailed` whose message holds no text of the reply: another number of places than asked; a passage of another source, of another path, of another revision; a passage whose page differs from the place's; a passage that doesn't contain the citation's text; a place on another page than a current citation's. A 404 raises `IndexNotBuilt`, a timeout `RagFailed`.
- [x] **Step 2: Watch them fail.** The names don't exist.
- [x] **Step 3: Implement.** `POST /citations`, run in the thread pool, takes the home from `transfer_folder(home, req.home, direct=True)` when one is given and otherwise the service's own, and opens the index read only with `_open_readonly`, as `_staged_passages` does. It calls `file_passages`, then `find`. `find_citations` posts with a 60-second timeout and checks every point of the test above before it returns anything.
- [x] **Step 4: Run** `uv run --locked pytest tests/rag/test_citations.py tests/rag/test_app.py tests/rag/test_presets.py tests/rag/test_index_store.py tests/contracts/test_http_rag.py tests/contracts/test_dtos.py`. All pass.
- [x] **Step 5: Commit** `feat: ask the RAG service where citations' texts stand`.

---

### Task 3: One leaf rule, one handle pattern, no placeholder

No behavior changes, except the punctuation in step 3.

**Files:**
- Modify: `C/rag.py`, `S/modules/grounding/domain/{evidence,topics,questions}.py`, `S/modules/grounding/domain/__init__.py`, `S/modules/grounding/adapters/{evidence,topics,questions}.py`, `S/modules/grounding/application/{questions,transfer}.py`, `C/skills/groundly-questions/SKILL.md`
- Test: `tests/server/{test_topic_gate,test_question_gate,test_map_store,test_submit_tree,test_submit_questions,test_question_store}.py`

**Interfaces:**
- Produces:
  - `HANDLE_PATTERN: str = r"^[0-9a-f]{16}$"` in `C/rag.py`, used by `Handle` and by the two modules that compile their own today (`application/questions.py`, `application/transfer.py`).
  - `evidence_state(sha256: str, confirmed: str | None, present: str | None) -> EvidenceState`, where `present` is the file's revision and None for one the last scan didn't find.
  - `lost_questions(stored: Sequence[Topic], tree: Sequence[TopicDraft | PlannedTopic]) -> list[tuple[Topic, Literal["removed", "split"]]]` in `domain/topics.py`: each stored topic with questions that the tree leaves out, or gives subtopics.

- [x] **Step 1: Change the tests.** `test_evidence_state` calls the new signature with the same cases and results. Add `test_lost_questions_names_what_goes_and_what_is_split` to `test_topic_gate.py`: a kept leaf, a removed one, a split one, a removed subtopic, and a topic without questions. In `test_question_gate.py`, `test_submit_questions.py` and `test_question_store.py`, a `sources_outdated` detail starts with the file's path in quotes.
- [x] **Step 2: Watch them fail.**
- [x] **Step 3: Implement.** `structural_rejections` and `_replace` both use `lost_questions`, and `_loses_questions` goes. The two `topic_has_questions` rejections keep their order, path and text. `evidence_by_owner` and `read_questions` pass `row.file_sha256 if row.available else None`. In `outdated`, the detail becomes `f"{p.relative_path!r} {why}"`. In the skill's `sources_outdated` line, "`detail` names the file and says why" becomes "`detail` gives the file's name in quotes, then says why", and "Do what `detail` says" becomes "Do what it says after the name".
- [x] **Step 4: Check that each exists once:** `grep -rn "0-9a-f\]{16}" apps packages/contracts/src services` shows one line, and `grep -rn "FileState(" apps/server/src` only the one in `file_state`.
- [x] **Step 5: Run** the test files above and `tests/cli/test_skill.py`, `tests/server/test_bank_transfer.py`, `tests/server/test_bank_reader.py`. All pass.
- [x] **Step 6: Commit** `refactor(grounding): state the leaf rule, the handle pattern and the evidence state once`.

---

### Task 4: Handles of their own, and a lookup after each run

**Files:**
- Create: `S/modules/grounding/adapters/citations.py`, `S/modules/grounding/application/citations.py`, `tests/server/test_citation_lookup.py`, `tests/server/test_citation_store.py`, `tests/integration/test_citations.py`
- Modify: `S/infra/subject_db.py`, `S/modules/grounding/domain/evidence.py`, `S/modules/grounding/ports.py`, `S/modules/grounding/adapters/{__init__,evidence,topics,transfer}.py`, `S/modules/grounding/application/{__init__,evidence,questions,topics,transfer}.py`, `S/modules/grounding/__init__.py`, `S/modules/indexing/{application,ports}.py`, `S/modules/sharing/{application,ports}.py`, `S/container.py`
- Delete: `tests/server/test_revalidation.py`, once its cases stand in the new files
- Test: adjust `tests/server/{material_rows,fakes,test_subject_db,test_map_store,test_question_store,test_bank_transfer,test_bank_reader,test_submit_tree,test_submit_questions,test_handlers,test_import}.py`, `tests/integration/{test_topic_map,test_questions,test_index_presets,test_import_http}.py`, `tests/security/{test_bundle_import,test_linked_folders}.py`, `tests/rag/test_presets.py` (one message, step 8), `tests/architecture/test_progress_ownership.py` (add the new table's name to its list)

**Interfaces:**
- Consumes: Task 2's DTOs and `find_citations`; Task 3's `evidence_state`.
- Produces:

```python
# S/infra/subject_db.py
evidence_handles_table   # "evidence_handles": evidence_id FK evidence.id ON DELETE CASCADE,
                         # representation FK indexes.name ON DELETE CASCADE, handle, indexed_at;
                         # primary key (evidence_id, representation). No unique handle.
# evidence_confirmations_table loses the column `handle`.

# S/modules/grounding/domain/evidence.py   (Unconfirmed and Confirmation go)
class Passage: ...; indexed_at: str | None = None   # when its file's outcome was written, read before RAG was asked

@dataclass(frozen=True)
class LookupFile:
    source: str; relative_path: str; sha256: str; indexed_at: str

@dataclass(frozen=True)
class Wanted:
    id: int        # only pages through the rows, never names a citation
    key: str
    page: int | None   # where it stands now if current, else the snapshot's
    text: str
    current: bool

@dataclass(frozen=True)
class Found:
    key: str
    found: bool
    page: int | None
    handle: str | None

# S/modules/grounding/ports.py   (PassagePages, MapStore.unconfirmed and MapStore.confirm go)
class CitationStore(Protocol):
    def at(self, home: Path) -> "CitationStore": ...
    async def files(self, subject: str, index: str) -> list[LookupFile]: ...
    async def wanted(self, subject: str, index: str, file: LookupFile, after: int, limit: int) -> list[Wanted]: ...
    async def store(self, subject: str, index: str, file: LookupFile, answers: Sequence[Found]) -> None: ...

class CitationSearch(Protocol):
    async def find_citations(self, request: RagCitationsRequest) -> list[RagCitationPlace | None]: ...

# S/modules/grounding/application/citations.py
class CitationNotFound(ValueError):   # .source, .relative_path; its message names neither
class CitationLookup:
    def __init__(self, store: CitationStore, rag: CitationSearch) -> None: ...
    async def revalidate(self, subject: str, index: str) -> None: ...
    async def check_import(self, staged_home: Path, subject: str, index: str, check: Callable[[], None]) -> None: ...

# S/modules/grounding/application/evidence.py
def outcome_times(materials: list[Material]) -> dict[tuple[str, str], str]: ...  # searchable files only

# S/modules/indexing/ports.py
class EvidenceRevalidator: async def revalidate(self, subject: str, index: str) -> None: ...

# S/modules/sharing/ports.py
class CitationCheck(Protocol): async def check_import(...)   # as above
```

`MapStore.replace` and `QuestionStore.add` keep their signatures.

**What counts.** A handle counts while its citation is current, the file is available, its outcome in that index is `indexed` at the file's present revision, and that outcome's `indexed_at` equals the handle's. Write this once in `adapters/citations.py` or `adapters/evidence.py` as the join both `evidence_by_owner` and the lookup use.

- [x] **Step 1: Extend the test helpers.** In `material_rows.py`, `insert_material` records its index when `indexes` is empty, `insert_outcome` takes `indexed_at="t"`, and `change_material` accepts `indexed_at` and, when the revision or the status changes without one, writes a new value, because a re-index does. Passages built by the store tests get `indexed_at="t"`. `RecordingRevalidator` notes `(subject, index)`.
- [x] **Step 2: Write the failing storage tests.**
  - `test_subject_db.py`: add the schema of `main`'s version to `SCHEMAS` and to every list of versions. `test_each_earlier_version_upgrades_and_reads_back_equal` also compares the map, the questions, the citations and the handles shown, which for a file of `main`'s version whose recorded index is `fixed` belong to `fixed`. The keys of `evidence` are unchanged. `test_the_upgrade_files_only_handles_the_index_holds`: a citation confirmed at revision B, whose file a scan has since recorded back at A while the index still holds B, gets no handle for the confirmation, nor for its own revision; after the scan records B again it still has none until a lookup. A failed outcome, a file that wasn't found and a confirmation without a handle give none. The upgrade from `main`'s version keeps the recorded index and its activity: it doesn't add `default` again. So these assertions hold only for the versions before it: that `indexes` is exactly the row `default`, and that a halfway failure was seen at `INSERT INTO indexes`. For `main`'s version, expect its own index unchanged and a failure at the insert into `evidence_handles`. `JOINED` reads the outcomes of the file's own recorded index instead of `default`. The check that tables new after the upgrade are empty leaves out `evidence_handles`, whose rows are compared as the handles shown. The rows of `evidence_confirmations` are compared without `handle`, and the line that adds an empty one for version 2 goes.
  - `test_citation_store.py`: `test_only_citations_without_a_counting_handle_are_wanted` (changed and current ones, cited by a topic or a question; not for a waiting, failed, missing or ignored file); `test_a_moved_citation_is_wanted_where_it_stands_now`; `test_two_sources_with_one_path_stay_apart`; `test_wanted_pages_through_a_file`; `test_storing_confirms_only_another_revision`; `test_a_text_no_passage_holds_loses_its_handle`; `test_a_late_answer_stores_nothing`, parametrized: the file was indexed again at the same revision, changed, removed, or its index replaced; `test_a_citation_confirmed_meanwhile_keeps_its_page` (an answer for another page changes neither the page nor the handle); `test_an_answer_never_lands_on_the_snapshot_that_took_a_row_id`; `test_handles_go_with_their_citation_and_their_index`; `test_a_scan_deletes_no_handle`.
  - `test_map_store.py` and `test_question_store.py`: `test_a_gate_stores_the_handle_it_was_given`, `test_a_gate_stores_no_handle_for_a_file_indexed_again` (the passage's `indexed_at` differs from the outcome's, or is None: the citation is stored and current, without a handle), `test_a_reused_snapshot_gets_the_handle_of_the_new_outcome`, `test_two_citations_in_one_passage_show_its_handle`.
- [x] **Step 3: Write the failing lookup tests** in `test_citation_lookup.py`, over a fake store and a fake `find_citations` that records its requests.
  - One request names one file at the store's revision, and at most 500 citations: 501 of one file make two requests and 501 answers. `test_more_than_500_citations_are_all_answered`.
  - The requests hold texts, pages and `current`, and no key.
  - `RagFailed` for one file is logged by type only, without the subject's files, and the next file is asked. Nothing of the refused reply is stored.
  - No wanted citation makes no request.
  - `check_import` asks with the staged home, raises `CitationNotFound` when a current citation isn't found, lets `RagFailed` through, doesn't raise for one that isn't current, and calls `check` before every request.
- [x] **Step 4: Write the failing integration tests** in `tests/integration/test_citations.py`, on the `core` fixture, each for `default` and `fixed` unless it says otherwise. Read states, pages and handles through the `topic` tool.
  - `test_edited_files_keep_their_citations`: source code, notes and a PDF, edited elsewhere than in the cited text, are current after one run, with the page where the text is. Where a passage holds the text, the handle is one that `get_page` shows for it. A citation whose text was edited reads "changed". A short text that survives only inside a longer line reads "changed". A notes file of one short line that gets a second line stays current.
  - `test_a_containing_passage_is_cited_as_itself`: a question cites the handle of a passage that contains the topic's citation. The gate accepts it, and the stored snapshot has that passage's text.
  - `test_a_rebuilt_index_drops_the_handles_of_its_earlier_passages`: a second Core on the same home, whose test preset has the same name with other settings, runs once over unchanged files. No citation shows a handle that `/passages` doesn't know, and one whose whole text a new passage holds shows that passage's. Before the run ends, none shows an earlier handle of a file already rebuilt.
  - `test_one_run_repairs_a_changed_citation_without_an_edit`: delete the confirmations and handles of an edited course by SQL, as a course from before this card has none, then one plain run.
  - `test_a_stopped_run_leaves_every_handle`: a run that is cancelled and one that fails, plain and with `--copy`, leaves the handles of the unchanged files as they were. A plain run over unchanged files alone has nothing to cancel, so for that case add two new files, cancel while the first is indexed and assert that the job is `cancelled`: a stop is seen only before the next file. Hold the run and forward the stop with the helpers `tests/integration/test_current_files.py` has for this (`gate`, `stops`, `stopped_run`).
  - In `tests/server/test_import.py`: `test_a_text_not_on_its_page_is_refused_and_a_long_path_is_cut`: with a path of 1,000 characters, the message is the one of step 8, cut in the path and not in the cause, and nothing is placed. `test_a_refused_answer_places_nothing` (`RagFailed`). `test_a_cancel_between_two_files_places_nothing`: `check` raises at the second request, and the job ends cancelled with its staging folder gone.
  - In `tests/security/test_bundle_import.py`, the three faults "citation differs", "citation on another page" and "confirmed on another page" expect the message of step 8.
  - In `test_topic_map.py`, `test_evidence_follows_its_file` patches `HttpRag.find_citations` instead of `page`, and `test_an_old_confirmation_gets_its_handle_at_the_next_run` starts from a citation without a handle row.
- [x] **Step 5: Watch them fail.**
- [x] **Step 6: Implement the storage.** The upgrade, in the one transaction there is:
  1. Drop the step that adds `handle` for version 2. `metadata.create_all` adds the new table.
  2. The insert of the row `default` runs only for versions that had no table `indexes`, so not for `main`'s present one.
  3. Then, if `course_index(conn)` isn't None, insert one handle row for each citation whose file is available and has an `indexed` outcome of that index at its present revision: the confirmation's handle when the confirmation is at that revision and has one, else the citation's own key when the snapshot is at that revision, with the outcome's `indexed_at`. Versions 1 and 2 have no confirmed handle.
  4. Last, where the column exists, `ALTER TABLE evidence_confirmations DROP COLUMN handle`. The code already needs SQLite 3.35 for `RETURNING`.

  `store_evidence` adds, for every passage, a handle row for the index it used, under the condition that the file's outcome is `indexed` at the passage's revision with the passage's `indexed_at`. It replaces the row a reused snapshot has. If the condition fails, it leaves what is there.
- [x] **Step 7: Implement the lookup.** `CitationStore.store` opens with `BEGIN IMMEDIATE`, stores nothing unless the file is available, its present revision is `file.sha256`, and its outcome in that index is `indexed` at that revision with `file.indexed_at`. A scan that finds an edit keeps the old outcome, so the outcome alone doesn't show it. Then it takes each answer by the citation's key:
  - Not found: delete the handle row.
  - The citation is current by now, on another page than the answer's: change nothing.
  - Otherwise, if it isn't current, write the confirmation (revision and page). Then write the handle row with the file's `indexed_at`, or delete it when the answer has no handle.

  `CitationStore.files` returns an empty list for a course without a `subject.db` and doesn't create one, as `unconfirmed` does today; keep that in `test_a_subject_without_subject_db_is_an_empty_map`. Both methods of `CitationLookup` share one private loop: files, then pages of 500, then `find_citations`, then `store`. `SourceIndexer.run` calls `revalidate(subject, index)` with the run's own index where it calls it today. Both submit handlers put `outcome_times(course.materials)`, read before RAG is asked, on their passages.
- [x] **Step 8: Connect the import.** `RunImportJobHandler` takes a `CitationCheck`. After `stage_materials`, `_check_citations` calls it with `lambda: _check(cmd.cancel)` and turns `CitationNotFound` into `InvalidBundle(f"a citation of {quoted(f'{source}/{relative_path}')} holds a text the bundle's index doesn't have on the page it names")`, with `quoted` from `S/modules/sharing/domain.py`. `BankTransfer.citations`, `MapData.citations`, `Citation`, `evidence_after` and the port method `staged_passages` go. The unused `files` argument of `MapData.load` goes. In `tests/rag/test_presets.py`, the message of `test_both_presets_are_pinned` names what a changed preset still needs: "a changed preset needs bundles that say which settings built their index first". A confirmation always travels, as `{"sha256", "page", "handle": null}`, and `_load` accepts any value for that `handle` and ignores it. In `container.py`, one `CitationLookup` provides `EvidenceRevalidator` and `CitationCheck`, and `HttpRag` provides `CitationSearch` in place of `PassagePages`.
- [x] **Step 9: Run** `uv run --locked pytest tests/server/test_{subject_db,subjects_store,subject_catalog,subject_commands,citation_store,citation_lookup,map_store,question_store,bank_transfer,bank_reader,submit_tree,submit_questions,topic_gate,question_gate,handlers,scan,import,export,practice_tests,practice_reviews,practice_results}.py tests/architecture/test_{progress_ownership,storage_ownership,sharing_ownership,module_api,import_contracts,core_imports,ci_table}.py tests/rag/test_presets.py tests/security/test_bundle_import.py tests/security/test_linked_folders.py tests/integration/test_citations.py tests/integration/test_topic_map.py tests/integration/test_questions.py tests/integration/test_index_presets.py tests/integration/test_import_http.py tests/integration/test_current_files.py`. All pass.
- [x] **Step 10: Commit** `feat: keep a citation while its text is in the file`.

---

### Task 5: Bundles without handles

**Files:**
- Modify: `S/modules/grounding/application/transfer.py`, `R/app.py`, `S/infra/rag.py`, `C/rag.py`
- Test: `tests/server/test_bank_transfer.py`, `tests/integration/{test_citations,test_index_presets,test_import_http}.py`, `tests/security/test_bundle_import.py`, `tests/contracts/test_http_rag.py`, `tests/rag/{test_transfer,test_app,test_presets}.py`

**Interfaces:**
- Consumes: Task 4's `CitationCheck` and `CitationNotFound`.
- Produces: no new name. `RagStagedPassagesRequest`, `HttpRag.staged_passages` and the route `/transfer/passages` go.

- [x] **Step 1: Write the failing tests.**
  - `test_bank_transfer.py`: `test_every_loaded_citation_gets_a_fresh_key`: 16 lowercase hex characters, none of the bundle's, different in two loads of one bundle, and each topic and question still cites the right passages. `test_a_confirmation_travels_without_a_handle`: a dump writes null, also for a citation without a handle, and a load takes null, a handle and any other value.
  - `test_bundle_import.py`: `test_a_bundle_that_takes_real_handles_blocks_nothing`: a bundle whose citations carry the handles of the course's real passages, with other text on outdated revisions, imports. Then a map and a question that cite those passages are accepted, and `topic` shows each exactly as `search` and `get_page` give it: text, page, heading, source, path and handle. The same for a file that is added to the course only after the import. After an edit that changes their text, they read "changed".
  - `test_citations.py`, for `default` and `fixed`: `test_an_edited_course_survives_two_round_trips`: edited after its map was made, with a citation that is current without a handle and one with a short text from the middle of a line. Export, import, export, import: every citation that was current is current on the same page, no confirmation in either bundle has a handle, and a question citing handles from `topic` is accepted. `test_a_course_with_rebuilt_settings_round_trips`: after the rebuild of Task 4's test, the export imports. `test_two_identical_passages_of_a_page_are_stored`: one topic and one question that each cite two identical passages of one page.
  - `test_a_bundle_of_9a_imports_with_its_confirmations` in `test_import_http.py`: a bundle whose confirmation lines hold handles, as an export wrote them before this card. Take the exact line shape from `git show 0f060565:apps/server/src/groundly_server/modules/grounding/adapters/transfer.py`. The moved citation is current on its confirmed page.
- [x] **Step 2: Watch them fail.** Those that Task 4 already makes pass are named in the task's note.
- [x] **Step 3: Implement.** `_load` stores each evidence line under `secrets.token_hex(8)` and keeps the bundle's key only in its own map from key to row. The checks for a key that is listed twice or that nothing cites stay. Remove the old route, its DTO, its client method and their tests, after moving what `test_staged_passages_are_looked_up_by_handle` proves about staged homes to `/citations`, if Task 2 doesn't already prove it.
- [x] **Step 4: Run** the test files above and `tests/server/test_export.py`. All pass.
- [x] **Step 5: Commit** `feat: check a bundle's citations by their text`.

---

### Task 6: What the agent and the student read

**Files:**
- Modify: `S/hosts/mcp.py` (`topic`), `C/api.py` (`TopicPassage`), `C/skills/groundly-questions/SKILL.md`, `apps/cli/src/groundly_cli/app.py` (`--index`), `.claude/rules/grounding-and-privacy.md`
- Test: `tests/cli/{test_skill,test_cli}.py`, `tests/integration/test_topic_map.py`. No test pins the old sentences today

- [x] **Step 1: Write the failing tests.** `test_a_passage_without_a_handle_is_explained_once` in `tests/integration/test_topic_map.py`: the description of `topic` and the packaged skill, whitespace folded, both hold this sentence: "When a passage has a `uri` but its `handle` is null, no single passage of the index holds its text: `search` for it and cite the hit that holds the part you use." A passage without a `uri` is a changed or removed one, or its file isn't indexed now, so this cause isn't true of it. `test_the_help_states_both_limits` expects, for the second limit: "an edit to a file marks a citation changed only when its own window was edited".
- [x] **Step 2: Watch them fail.**
- [x] **Step 3: Write the texts.**
  - `topic`: the sentence replaces "A passage whose `handle` is null isn't in the index as stored: don't cite it.", followed by "A passage whose `uri` is null can't be cited: its file changed, was removed, or isn't indexed now."
  - The skill: the sentence replaces the bullet "A passage whose `handle` is null can't be cited. …" in step 7. The bullet before it already covers a null `uri`.
  - `TopicPassage` in `C/api.py`, whose docstring is in the tool's output schema: "`handle` is what `submit_questions` cites, or None when no passage of the index is known to hold this text now."
  - `--index`: "… so a map made from them is coarser, and an edit to a file marks a citation changed only when its own window was edited."
  - The rule file, under Evidence: "A changed source marks evidence historical until revalidated, which needs the exact same text in the new revision, however the index splits it, and never edits the snapshot; removing a representation never removes verified material." Under Privacy, in the line on import from 9a: "checks structure and that the text of every current citation stands on the page it names in the bundled index".
- [x] **Step 4: Check that nothing else moved:** run `uv run --locked python -m tooling.export_openapi`, then `uv run --locked pytest tests/architecture/test_openapi_drift.py` passes, and `git diff --stat origin/main...HEAD -- apps/ui apps/server/src/groundly_server/static packages/client` is empty.
- [x] **Step 5: Run** the test files above. All pass.
- [x] **Step 6: Commit** `docs: say what a passage without a handle means`.

---

### Task 7: Measure it on `apd`

Item 13. A later change to `R/citations.py`, `R/chunking.py`, `R/presets.py` or `R/index_store.py`, from this card or taken in from `main`, makes the figures old: then steps 3 and 4 are repeated before the next review or landing.

**Files:**
- Create: `bench/retrieval/citations.py`, `tests/bench/test_citation_survival.py`
- Modify: `docs/v2/baseline.md`

**Interfaces:**
- Consumes: `IndexStore.file_passages`, `citations.find`, `bench.retrieval.rebuild.rebuild`, and from `bench/retrieval/run.py` `_temporary_groundly_home`, `_groundly_executable`, `_start_and_prepare`, `_stop_server`, `_read_indexed_files`, `_index_facts`, `validate_corpus`, `RESULTS_DIR`.
- Produces: `survival(held: Path, other: Path) -> dict[str, int]` with the keys `passages`, `found`, `with_handle`, `identical`: every passage of the index.db `held` looked up as a current citation of its own page in `other`.

- [x] **Step 1: Write the failing test** `test_survival_counts_what_the_other_index_holds`: two small indexes of one text, built with `HashEmbedder`, where one passage spans two of the other index: it is counted as found and not as `with_handle`.
- [x] **Step 2: Implement** `survival` and `python -m bench.retrieval.citations`. It indexes `apd` with the preset `default` through Core in a temporary home, stops that server, and builds `fixed` beside it in RAG with `rebuild(...)`, the shared extraction cache and `HashEmbedder`, because vectors play no part here. It counts both directions, prints counts only, writes them to `RESULTS_DIR`, and exits 1 unless, for `default` in `fixed`, `found == passages` and `with_handle / passages >= 0.97`.
- [x] **Step 3: Run it.** If `bench/reference` isn't there, copy it, never link it: `cp -Rc "$(git rev-parse --path-format=absolute --git-common-dir)/../bench/reference" bench/reference`. `git status` must not show it. Nothing else may use the GPU: `pgrep -fl "bench\.|_probe\.py|groundly index"` must be empty. If it isn't, wait, and return `blocked` after an hour. Exit 0 is the pass. The earlier prototype gave 98.3% one way and 78.6% the other, all found. A much lower share is a bug in Task 1: find it, don't lower the limit.
- [x] **Step 4: Record it** in `docs/v2/baseline.md`, in a section `## v2: citations found by text (`citations-by-text`)` after the one on two presets: date, commit, machine, settings of both indexes, and a table with the four counts and the share for both directions.
- [x] **Step 5: Run** `uv run --locked pytest tests/bench/test_citation_survival.py`, and **commit** `bench: measure how many citations another index holds`.

---

### Task 8: Documents

**Files:** `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`

- [ ] **Step 1: Architecture spec.** Take `citations-by-text` out of the 5b2 row of the table of remaining work in section 7 and leave `index-switch`, with "Switch the active index." as its behavior. Add a row after `index-presets` in "Merged from Phase 5": "Keep a citation while its text is in the file" and, as delivered behavior: "Looked for each citation's exact text in its file's new revision however the index splits it, after each run and in an import, kept a handle for each citation and index that counts only under the outcome it was found with, and gave imported citations keys of their own." The sentences that begin "From `citations-by-text`" stay true: change them to the present only where they contrast with what no longer exists.
- [ ] **Step 2: Architecture map.** The parts table, the `subject.db` rows, the box `/transfer: export · build · passages` and the phase table: the lookup `/citations`, the table of citation handles, evidence found by text, and `index-switch` alone in the 5b2 row.
- [ ] **Step 3: Parity.** Run `grep -n "citations-by-text\|5b2" docs/v2/parity.md`. At planning time no row named this card. If one does now, settle it with its test.
- [ ] **Step 4: Check** that `grep -rn "citations-by-text" docs/v2 docs/superpowers/specs/2026-12-09-v2-architecture-design.md` shows nothing that calls it unbuilt. **Commit** all of it as `docs: move citations-by-text to the merged work`.

---

### Task 9: Check it for real

**Files:** none. A fault found here is fixed with a test in the files of the task that owns it.

- [ ] **Step 1: Prepare.** A new temporary home on a free port, with the models copied from `~/.cache/groundly-tests/models` to `<home>/models`, as `bench/retrieval/run.py` `_prepare_models` does. Copy `bench/reference/apd-materials` to a scratch folder, start Core from this branch and index the copy as `apd`. Submit the stored map from `bench/reference/topic-maps` through `submit_tree`, as `bench/topic_gate.py` does. No run of Claude is needed for that.
- [ ] **Step 2: Edit and index again.** Insert lines near the start of several `.c` files and notes, and change one cited passage. Run `groundly index apd`. *Look for:* through `topic`, every citation whose text is still in its file is current, the changed one reads "changed", each non-null handle is one `get_page` shows, and the link of a moved citation opens the page that has the text. Count how many current citations have no handle.
- [ ] **Step 3: A stop in the middle.** Edit again, start `groundly index apd` and run `groundly stop` while it works. Start and index once more. *Look for:* the same state as in step 2, and no error in `<home>/logs`.
- [ ] **Step 4: Export and import.** Export `apd` and import it under another name in the same home. *Look for:* the same citations current, on the same pages.
- [ ] **Step 5: The real Claude** (item 45). At most 2 runs, one needed. Choose a leaf topic that has current passages without a handle. If none has only such passages, edit the files its other passages come from until it does. Press Write questions on the page. *Look for:* the run ends with at least one accepted question. In `traces.db` the run called `search` after `topic`. Each stored question has `source_changed` false in `topic`, and every snapshot it cites in `subject.db` is a passage the index holds now, by its text and page. If the run cites nothing without a handle because the topic also had others, say so in the note.
- [ ] **Step 6: Clean up.** Stop the server you started, delete the temporary home and the scratch copy, and remove `bench/reference` from this worktree if a task here copied it. Put in the note what each step showed, in counts, and how many runs of Claude it used.
