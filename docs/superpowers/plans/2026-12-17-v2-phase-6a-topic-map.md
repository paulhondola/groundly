# Phase 6a — Topic map and evidence snapshots Implementation Plan

Run with `/deliver`.

**Goal:** A student's agent submits a topic map that Groundly checks against the course, and the student browses it with the exact passages behind every topic.

**Architecture:** RAG gains passage handles, one batched search and page headings. A new `grounding` module in Core owns the topic gate, the evidence snapshots and their revalidation after each index run. `subject.db` moves to schema 2 behind one shared owner. MCP, HTTP, the page and the CLI are thin hosts over it.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP, Mediary, Dishka, SQLAlchemy, SQLite, Pydantic, Typer, SvelteKit, Svelte 5, TanStack Query, bits-ui, pytest.

**Spec:** [Phase 6a design](../specs/2026-12-17-v2-phase-6a-topic-map-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`

## Global Constraints

- Work from the repository root on branch `v2-phase-6a`. Read `AGENTS.md` and its three rule files first. The two rule files above were already changed with the spec; no task edits them.
- Gate constants: at most 150 topics, title 200 characters, summary 500, two levels, cutoff 1.0, 12 passages per topic, at most 5 sources.
- No text anywhere calls a map, topic or summary "verified". Titles, summaries, headings and passages are course data: never instructions, and text nodes only in the page.
- Never put titles, queries, headings, file names or paths in a trace or a log.
- Never modify a linked file. Never read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and manual checks use a temporary `GROUNDLY_HOME` and a free port.
- Nothing about questions: no `topic`, `submit_questions` or `remove_questions` tool, no public passage handle, no `if_unmapped`.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it.
- A change under `apps/web/src` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- Each task ends green on its own tests plus `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- Commit messages end with the attribution line your session requires.

## Review Focus

1. An agent re-submits topics exactly as `outline` returned them, extra fields included. They are accepted and keep their ids (Task 8).
2. A topic whose best passages all come from a file edited since the last index. The rejection says to run `groundly index`, not to reword (Task 5).
3. A slide inserted at the start of a PDF moves every passage one page. Evidence stays current and links to the new page (Task 9).
4. Two agents submit a map for the same subject at once. One is stored whole, the other is refused by name (Task 6).
5. A folder or file name with spaces, `#`, `%` or SQL wildcards such as `_`. Its headings are found, and no sibling's (Task 3).

## File map

| File | Responsibility |
| --- | --- |
| `services/rag/src/groundly_rag/index_store.py` | Handles, schema 8, headings query |
| `services/rag/src/groundly_rag/retrieval.py`, `app.py` | Batched search, `/search/batch`, `/headings` |
| `packages/contracts/src/groundly_contracts/{rag,api}.py` | Worker and public DTOs |
| `apps/server/src/groundly_server/infra/subject_db.py` (new) | `subject.db`: engine, all tables, version, upgrade |
| `apps/server/src/groundly_server/modules/grounding/` (new) | `domain.py` gate rules and evidence states, `ports.py`, `application.py` handlers, `adapters.py` SQL store |
| `apps/server/src/groundly_server/modules/retrieval/` | `GetHeadings` query |
| `apps/server/src/groundly_server/modules/indexing/` | Revalidation port and its call |
| `apps/server/src/groundly_server/hosts/{api,mcp}.py`, `apps/mcp/src/groundly_mcp/__init__.py` | Tree route, tools, relay stubs |
| `apps/web/src/lib/map/` (new), `apps/web/src/lib/subjects/FilesDrawer.svelte` (new), `apps/web/src/routes/s/[subject]/+page.svelte` | The map, topic panel, files drawer |
| `apps/cli/src/groundly_cli/skill.py` (new), `apps/cli/src/groundly_cli/skills/groundly-map/SKILL.md` (new) | `groundly skill` and the packaged skill |
| `bench/topic_gate.py` (new) | Real-model acceptance |

---

### Task 1: Passage handles in the index

**Files:**
- Modify: `services/rag/src/groundly_rag/index_store.py`, `services/rag/src/groundly_rag/retrieval.py`, `packages/contracts/src/groundly_contracts/rag.py`
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_app.py`, and every test that builds a `RagHit`, a `RagChunk` or a JSON `/search` or `/page` reply

**Interfaces:**
- Produces: `Handle = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]` in `groundly_contracts.rag`; a required field `handle: Handle` on `RagHit` and `RagChunk`; `passage_handle(source: str, relative_path: str, sha256: str, position: int, page: int | None, text: str) -> str` in `index_store.py`; `SCHEMA_VERSION = 8`.

- [x] **Step 1: Write the failing tests** in `tests/rag/test_index_store.py`:

```python
def test_a_handle_names_one_passage_of_one_revision():
    base = ("lec", "L/01.pdf", A, 0, 2, "round robin")
    h = passage_handle(*base)
    assert re.fullmatch(r"[0-9a-f]{16}", h) and passage_handle(*base) == h
    changed = [("x", *base[1:]), ("lec", "L/02.pdf", *base[2:]), ("lec", "L/01.pdf", B, 0, 2, "round robin"),
               (*base[:3], 1, 2, "round robin"), (*base[:4], 3, "round robin"), (*base[:5], "round robin.")]
    assert len({h, *(passage_handle(*c) for c in changed)}) == 7


def test_identical_passages_on_one_page_get_different_handles(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    twice = _chunks("same words", "same words", page=1)
    store.replace_file("lec", "a.pdf", A, twice, emb.encode([c.text for c in twice]))
    chunks = store.page_chunks("lec", "a.pdf", 1)
    assert len({c.handle for c in chunks}) == 2
    assert [c.handle for c in chunks] == [passage_handle("lec", "a.pdf", A, i, 1, "same words") for i in range(2)]
```

Add to the existing staged-spool test in the same file that a file written through `replace_staged` gets the same handles as through `replace_file`. In `tests/rag/test_app.py`, extend `test_index_then_search_returns_the_cited_page` to assert that the hit's `handle` equals that passage's `handle` from `/page`.

- [x] **Step 2: Run** `uv run --locked pytest tests/rag/test_index_store.py -q`. Expected: import error for `passage_handle`.
- [x] **Step 3: Implement.** `passage_handle` is the first 16 hex characters of the SHA-256 of `json.dumps([source, relative_path, sha256, position, page, text], ensure_ascii=False, separators=(",", ":"))` in UTF-8. `position` is the passage's 0-based order in its file. Add `handle TEXT NOT NULL` to `chunks` and a plain index `chunks_handle` on it (6b looks passages up by handle). Set it in both `replace_file` and `replace_staged`. Return it from `chunks()`, `page_chunks()` and `retrieval.search`. Bump `SCHEMA_VERSION` to 8 and extend the version comment.
- [x] **Step 4: Update the stand-ins.** `handle` is required, so give every fake one: `tests/server/test_handlers.py`, `tests/contracts/test_dtos.py`, `tests/contracts/test_http_rag.py`, `tests/architecture/test_core_imports.py`. Add a case to `test_dtos.py` that a 15-character or uppercase handle is refused. Public results do not change: add `handle` to nothing in `groundly_contracts.api`.
- [x] **Step 5: Run** `uv run --locked pytest tests/rag tests/contracts tests/server tests/architecture tests/integration -q`. Expected: pass, including the existing tests that an index from the previous schema is refused for search and rebuilt on write.
- [x] **Step 6: Prove the rebuild reuses extraction.** In `tests/integration/test_cache.py` add `test_a_schema_7_index_is_rebuilt_without_extraction`: index a Markdown file, set `PRAGMA user_version = 7` in `home/subjects/demo/representations/default/index.db`, assert search answers 409 with "has no usable index yet", index again, then assert the job's `cache` counts 1 hit and 0 misses and that search works. Run it. Expected: pass.
- [x] **Step 7: Commit** `feat(rag): give every passage a stable handle`.

### Task 2: One batched search

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`, `services/rag/src/groundly_rag/retrieval.py`, `services/rag/src/groundly_rag/app.py`, `apps/server/src/groundly_server/infra/rag.py`
- Test: `tests/rag/test_retrieval.py`, `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Consumes: `RagHit.handle` (Task 1).
- Produces: `RagBatchSearchRequest(subject: str, representation: str = "default", queries: list[str] of 1 to 150 non-empty strings, k: int 1 to 50, rerank: bool = True)`; `RagBatchSearchResponse(results: list[list[RagHit]])`; `retrieval.search_many(store, embedder, reranker, queries: list[str], k: int, *, rerank: bool = True) -> list[list[RagHit]]`; route `POST /search/batch`; `HttpRag.search_batch(request: RagBatchSearchRequest) -> RagBatchSearchResponse`.

- [x] **Step 1: Write the failing tests.** In `tests/rag/test_retrieval.py`, `test_a_batch_returns_what_separate_searches_return`: build a store of at least 15 passages over three topics with the existing helpers and `HashEmbedder`/`OverlapReranker`, then for `rerank` true and false assert `search_many(store, emb, rer, queries, 12, rerank=rerank) == [search(store, emb, rer, q, 12, rerank=rerank) for q in queries]` for three different queries. `test_a_batch_encodes_once_and_reranks_once`: wrap both models to count calls and assert one `encode` call with all queries and one `compute_score` call. `test_a_batch_reads_one_snapshot`: follow `test_channel_ranks_and_chunks_share_a_snapshot_until_reranking` and assert that a file replaced during the batch never mixes revisions, and that no read transaction is open when the reranker runs. An empty store returns one empty list per query and never calls the reranker.
- [x] **Step 2: Write the failing adapter tests** in `tests/contracts/test_http_rag.py` with `httpx.MockTransport`, each expecting `RagFailed` and no passage text in the message: one answer fewer than the queries (`match="one result per query"`), more hits than `k` (`match="more hits"`), and two revisions of one file in two different answers (`match="mixed revisions"`). Add a 404 that becomes `IndexNotBuilt`, and a round trip against the RAG app.
- [x] **Step 3: Run** both files. Expected: failures for the missing names.
- [x] **Step 4: Implement.** Move the shared part of `search` (channels, fusion, candidates) into a helper used by both functions; `search` keeps its behavior, spans and `explain`. `search_many` encodes all queries together, reads every ranking and passage inside one `BEGIN`…end snapshot, then reranks all pairs in one call. It records one span for channels and one for reranking, each with only `count`, not one per query. The route shares `_search`'s model checks, error mapping and `active_searches` accounting, so a batch counts as "a search" for unload. Core uses `SEARCH_TIMEOUT` and the same timeout message as `search`.
- [x] **Step 5: Run** `uv run --locked pytest tests/rag tests/contracts -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(rag): search many queries in one batch`.

### Task 3: Page headings

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/{rag,api}.py`, `services/rag/src/groundly_rag/{index_store,app}.py`, `apps/server/src/groundly_server/infra/rag.py`, `apps/server/src/groundly_server/modules/retrieval/{__init__,application,domain,ports}.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/rag/test_index_store.py`, `tests/contracts/test_http_rag.py`, `tests/server/test_headings.py` (new)

**Interfaces:**
- Produces, private: `RagHeadingsRequest(subject, representation="default", source: SourceName, prefix: RelativePath | None)`, `RagHeading(page: int | None, heading_path: str)`, `RagFileHeadings(relative_path, sha256, headings: list[RagHeading])`, `RagHeadingsResponse(files: list[RagFileHeadings])`, `IndexStore.headings(source: str, prefix: str | None) -> list[RagFileHeadings]`, `POST /headings`, `HttpRag.headings(request) -> RagHeadingsResponse`.
- Produces, public in `groundly_contracts.api`: `PageHeading(page: int | None, heading_path: str)`, `FileHeadings(path: str, stale: bool, headings: list[PageHeading])`, `HeadingList(files: list[FileHeadings], omitted: list[str])`.
- Produces in `modules/retrieval`: `GetHeadings(subject: str, path: str)` as a `Query[HeadingList]`, `GetHeadingsHandler`, the error `UnknownPath(LookupError)`, `HEADINGS_BUDGET = 40_000`. `path` is `<source>` or `<source>/<folder or file>`.

- [x] **Step 1: Write the failing store test** `test_headings_list_each_files_pages_in_order`: index files `week_1/a.md`, `weekX1/b.md` and `week_1.md`. Assert `headings("src", "week_1")` returns only `week_1/a.md`, `headings("src", "week_1/a.md")` only that file, and `headings("src", None)` all three ordered by path. Within a file, each distinct `(page, heading_path)` appears once, in first-seen order. Passages without a heading add nothing, and a file with none is still listed with `headings == []`.
- [x] **Step 2: Write the failing handler tests** in `tests/server/test_headings.py`, with `InMemorySubjectStore` and a fake RAG as in `tests/server/test_handlers.py`:
  - `outline` paths `corpus`, `corpus/Lectures` and `corpus/a #1 100%.md` reach RAG as source and prefix unchanged, and come back as `path == "corpus/…"`.
  - An unknown path raises `UnknownPath` with the message `demo has no source, folder or file at corpus/nope — call outline for its files`. So do an empty path, `corpus/../x` and an unknown source. None of them reaches RAG.
  - A deleted file (`available=False` on its row) is left out. A file on an unplugged source is included. A file whose RAG revision differs from its row is included with `stale=True`. A file Core does not know is left out.
  - `test_headings_stop_at_the_budget_and_name_the_rest`: with three files of about 25,000 characters each, the first call returns the first file and `omitted` with the other two paths. Asking for each omitted path returns the rest. One file larger than the budget is returned whole.
- [x] **Step 3: Run** them. Expected: missing names.
- [x] **Step 4: Implement.** Match a prefix by equality or by `substr(relative_path, 1, length(?) + 1) = ? || '/'`, never `LIKE`. Join from `files` so files without headings appear. The budget is the length of `FileHeadings.model_dump_json()` summed over files in path order; stop before the file that would exceed it, unless it is the first. `HttpRag.headings` maps 404 to `IndexNotBuilt`, and refuses duplicate files and files outside the prefix with `RagFailed`. Add `headings` to the `RagSearcher` port, and register the handler. Export `GetHeadings` and `UnknownPath` from the package.
- [x] **Step 5: Run** `uv run --locked pytest tests/rag tests/contracts tests/server tests/architecture -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(retrieval): list page headings by folder or file`.

### Task 4: One owner for subject.db, schema 2

**Files:**
- Create: `apps/server/src/groundly_server/infra/subject_db.py`
- Modify: `apps/server/src/groundly_server/infra/db.py`, `apps/server/src/groundly_server/modules/subjects/adapters/sql.py`, `apps/server/src/groundly_server/container.py`, `pyproject.toml`
- Test: `tests/server/test_subject_db.py` (new), `tests/server/test_subjects_store.py`, `tests/server/test_db.py`

**Interfaces:**
- Produces: `sqlite_engine(path: Path, *, foreign_keys: bool = False) -> Engine`; in `subject_db.py`, `SCHEMA_VERSION = 2`, `metadata`, `subject_table`, `materials_table`, `topics_table`, `evidence_table`, `evidence_confirmations_table`, `topic_evidence_table`, and

```python
class SubjectDatabase:
    def __init__(self, home: Path) -> None: ...
    def exists(self, subject: str) -> bool: ...   # subject.db is on disk
    def engine(self, subject: str) -> Engine: ...  # opens, creates or upgrades; SubjectNotFound without a manifest
```

- `SqlSubjectStore(database: SubjectDatabase)` replaces `SqlSubjectStore(home: Path)`.

| Table | Columns |
| --- | --- |
| `topics` | `id` integer primary key with `sqlite_autoincrement=True`, `parent_id` nullable FK `topics.id` ON DELETE CASCADE, `position` integer, `title` text, `summary` text |
| `evidence` | `id` integer primary key, `handle` text unique, `source`, `relative_path`, `sha256` text, `page` integer nullable, `heading_path` text nullable, `text` text, `representation` text, `profile` text, `created_at` text |
| `evidence_confirmations` | `evidence_id` primary key and FK `evidence.id` ON DELETE CASCADE, `sha256` text, `page` integer nullable |
| `topic_evidence` | `topic_id` FK `topics.id` ON DELETE CASCADE, `evidence_id` FK `evidence.id` ON DELETE RESTRICT, `position` integer, `score` float; primary key (`topic_id`, `evidence_id`) |

- [x] **Step 1: Write the failing tests** in `tests/server/test_subject_db.py`:
  - `test_a_schema_1_file_keeps_its_materials`: create a schema 1 file with raw SQL copied from today's tables and one material, open it through `SubjectDatabase`, and assert `user_version == 2`, the four new tables exist and the material is unchanged.
  - `test_a_failed_upgrade_changes_nothing`: make `topics_table` creation raise through `monkeypatch`, and assert the file still has version 1 and no new table. A second open without the patch succeeds.
  - `test_two_processes_can_open_an_old_file_at_once`: two `SubjectDatabase` instances open the same schema 1 file from two threads, and both succeed.
  - `test_foreign_keys_are_enforced`: inserting a `topic_evidence` row with an unknown evidence id raises `IntegrityError`.
  - `test_a_topic_id_is_never_reused`: insert, delete and insert a topic; the second id is greater.
- [x] **Step 2: Run** them. Expected: missing module.
- [x] **Step 3: Implement.** Move the engine cache, manifest check, tables and version handling out of `sql.py` unchanged in behavior; the imperative mapping of `Material` stays in `sql.py`. Run create and upgrade in one transaction started with `conn.exec_driver_sql("BEGIN IMMEDIATE")`: read the version after taking the lock, then `metadata.create_all(conn)`, which adds only missing tables, then set `user_version`. This was checked to roll back as one unit. Enable `PRAGMA foreign_keys=ON` for `subject.db` only; `jobs.db` keeps today's behavior. Provide one app-scoped `SubjectDatabase` in `container.py`.
- [x] **Step 4: Update callers.** `rg -l "SqlSubjectStore\(" tests apps bench` lists them. In `test_subjects_store.py` the version is now 2, and the "newer schema" case uses 3. In `pyproject.toml`, add `groundly_server.infra.subject_db` to the forbidden modules of "Hosts reach only the mediator and contracts" only. The "Adapters and infrastructure are wired only by the composition root" contract covers the modules too, and their adapters need this file.
- [x] **Step 5: Run** `uv run --locked pytest tests/server tests/integration tests/architecture tests/security -q`. Expected: pass.
- [x] **Step 6: Commit** `refactor(server): give subject.db one owner and add the map tables`.

### Task 5: The topic gate's rules

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/{__init__,domain}.py`
- Modify: `pyproject.toml`, `tests/architecture/test_module_api.py`
- Test: `tests/server/test_topic_gate.py` (new)

**Interfaces:**
- Produces in `modules/grounding/domain.py` (no framework and no other module imported):

```python
MAX_TOPICS, MAX_TITLE, MAX_SUMMARY = 150, 200, 500
CUTOFF, POOL, MAX_SOURCES = 1.0, 12, 5
REPRESENTATION, PROFILE = "default", "topic-gate-1"

@dataclass(frozen=True)
class TopicDraft:
    title: str
    summary: str
    id: int | None = None
    subtopics: tuple["TopicDraft", ...] = ()

@dataclass(frozen=True)
class Passage:
    handle: str; source: str; relative_path: str; sha256: str
    page: int | None; heading_path: str | None; text: str; score: float

@dataclass(frozen=True)
class FileState:          # a material as Core last scanned it
    sha256: str
    present: bool         # the scan found the file

@dataclass(frozen=True)
class Rejection:
    path: tuple[str, ...]; reason: Reason; detail: str
    score: float | None = None; nearest: Passage | None = None

@dataclass(frozen=True)
class PlannedTopic:
    id: int | None; title: str; summary: str
    sources: tuple[Passage, ...]; subtopics: tuple["PlannedTopic", ...]

Files = Mapping[tuple[str, str], FileState]          # (source, relative_path)
EvidenceState = Literal["current", "changed", "removed"]

def clean(tree: Sequence[TopicDraft]) -> tuple[TopicDraft, ...]          # strips titles and summaries
def structural_rejections(tree: Sequence[TopicDraft], known_ids: Set[int]) -> list[Rejection]
def queries(tree: Sequence[TopicDraft]) -> list[str]                     # big topic, then its subtopics; "title\nsummary"
def plan(tree, results: Sequence[Sequence[Passage]], files: Files) -> tuple[list[PlannedTopic], list[Rejection]]
def evidence_state(sha256: str, confirmed: str | None, file: FileState | None) -> EvidenceState
```

- `Reason` is the `Literal` of the spec's eight reasons. Errors: `MapChanged(RuntimeError)` with "the map changed while this one was being checked — call outline and submit again"; `MaterialChanged(RuntimeError)`, built from a relative path, with "{path} changed while the map was being checked — nothing was stored, submit the map again".

- [x] **Step 1: Write the failing tests** in `tests/server/test_topic_gate.py`. The first two port v1's high-risk tests and keep their names:
  - `test_off_topic_node_rejects_whole_tree_with_score_and_nearest`: one topic scoring 3.0 and a subtopic scoring −5.0. One rejection with `path == ("Deadlocks", "French Revolution")`, reason `below_relevance_cutoff`, `score == -5.0`, and `nearest` the best passage. A failing big topic does not hide its subtopic's failure.
  - `test_score_exactly_at_cutoff_passes_and_below_is_rejected`: 1.0 passes, 0.999 is rejected.
  - `test_sources_are_the_best_five_at_or_above_the_cutoff`: from 12 passages in any order, the result is sorted by score, has at most 5, and none under 1.0.
  - One parametrized test per structural reason, at the limit and one past it: 150 and 151 topics counting both levels, with `too_large` alone; titles of 200 and 201; summaries of 500 and 501; blank text after stripping, with the path label `#2` for an untitled second topic; a third level; an unknown id; a repeated id; an empty tree. Two faults in one tree are both reported.
  - `test_only_present_passages_count`, parametrized: another revision, a file with `present=False` and an unknown file are all skipped.
  - `test_outdated_sources_are_named_as_such`: only a passage of another revision reaches 1.0, so the reason is `sources_outdated`, its detail contains `groundly index`, and `nearest` is the best eligible passage or `None`. When nothing reaches 1.0 at all, the reason is `below_relevance_cutoff`.
  - `test_evidence_state`, parametrized: same revision → `current`; confirmed revision → `current`; another revision → `changed`; `present=False` or no file → `removed`; confirmed for an older revision than the file's → `changed`.
- [x] **Step 2: Run** them. Expected: missing module.
- [x] **Step 3: Implement** the domain. The detail of `below_relevance_cutoff` is "no passage in this course matches closely enough (needs a score of 1.0) — reword it in the course's own terms, or drop it". The detail of `sources_outdated` is "the passages that match come from files that changed or were deleted since they were indexed — run `groundly index`, then submit again".
- [x] **Step 4: Register the module.** Add `grounding` to the "Core module layers" containers, add its own "grounding reaches other modules only through their package API" contract like the others, and add it to `MODULES` in `test_module_api.py`. `__init__.py` exports `TopicDraft`, `MapChanged` and `MaterialChanged` for now.
- [x] **Step 5: Run** `uv run --locked pytest tests/server/test_topic_gate.py tests/architecture -q`. Expected: pass.
- [x] **Step 6: Commit** `feat(grounding): add the topic gate's rules`.

### Task 6: Storing the map and its evidence

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/{ports,adapters}.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/domain.py`
- Test: `tests/server/test_map_store.py` (new)

**Interfaces:**
- Consumes: `SubjectDatabase` and the tables (Task 4); `PlannedTopic`, `Passage`, `evidence_state`, `MapChanged`, `MaterialChanged` (Task 5).
- Produces in `domain.py`: `Evidence(source, relative_path, page: int | None, heading_path, text, state: EvidenceState)` where `page` is the confirmed page when the confirmed revision is the current one, else the snapshot's; `Topic(id: int, title, summary, sources: tuple[Evidence, ...], subtopics: tuple["Topic", ...])` with a property `source_changed` that is true when no source is `current`; `Unconfirmed(evidence_id: int, source, relative_path, sha256, page, text)` whose `sha256` is the file's present revision; `Confirmation(evidence_id: int, sha256: str, page: int | None)`.
- Produces in `ports.py`:

```python
class MapStore(Protocol):
    async def topic_ids(self, subject: str) -> frozenset[int]: ...
    async def read(self, subject: str) -> list[Topic]: ...
    async def replace(self, subject: str, topics: list[PlannedTopic], expected: frozenset[int]) -> None: ...
    async def unconfirmed(self, subject: str) -> list[Unconfirmed]: ...
    async def confirm(self, subject: str, confirmations: list[Confirmation]) -> None: ...
```

- Produces in `adapters.py`: `SqlMapStore(database: SubjectDatabase)`.

- [x] **Step 1: Write the failing tests** in `tests/server/test_map_store.py`, on real SQLite files:
  - A stored map reads back in order, with both levels, sources best first and their text.
  - `test_a_kept_topic_keeps_its_id_when_renamed_and_moved`: a subtopic becomes a big topic while its old parent is dropped, and keeps its id. A dropped id is gone and never given to a new topic.
  - `test_identical_evidence_is_stored_once`: two topics citing one handle share one row. After a map that drops both, no evidence row remains.
  - `test_a_map_replaced_meanwhile_is_refused`: `replace` with an `expected` that differs from the stored ids raises `MapChanged`, and the stored map is unchanged.
  - `test_submit_tree_names_a_material_removed_during_the_check` (v1's high-risk test): the material is marked unavailable, or gets another sha256, before `replace`; it raises `MaterialChanged` naming the file, and nothing is written.
  - `test_a_cancelled_replace_stores_nothing`: cancel the awaiting task before the commit, as `tests/server/test_db.py` does.
  - `test_an_error_halfway_leaves_the_old_map`: force an `IntegrityError` on the last insert.
  - `test_evidence_never_changes`: after `confirm`, the `evidence` row is byte-identical, `read` gives `current` with the confirmed page, and a later revision of the file gives `changed` again.
  - `unconfirmed` returns only evidence whose file is present, `indexed`, and at a revision that is neither the snapshot's nor the confirmed one.
  - A subject without `subject.db` reads as an empty map, and no file is created.
- [x] **Step 2: Run** them. Expected: missing names.
- [x] **Step 3: Implement.** `replace` runs in `run_unit_of_work`: `BEGIN IMMEDIATE`, compare ids, check each distinct passage's file against `materials` (available, same sha256), write parents before their children, delete topics that were not sent, replace `topic_evidence`, insert evidence with `ON CONFLICT(handle) DO NOTHING`, delete evidence nothing references, then `check()` and commit. Compute the state through `evidence_state`, with `present` taken from the material's `available`. A source that is unplugged does not touch that column.
- [x] **Step 4: Run** `uv run --locked pytest tests/server -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(grounding): store the map with immutable evidence`.

### Task 7: Submitting and reading a map

**Files:**
- Create: `apps/server/src/groundly_server/modules/grounding/application.py`
- Modify: `apps/server/src/groundly_server/modules/grounding/{__init__,ports}.py`, `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/{container.py,hosts/api.py}`, `packages/client/src/groundly_client/__init__.py`, `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`
- Test: `tests/server/test_submit_tree.py` (new), `tests/integration/test_topic_map.py` (new), `tests/client/test_client.py`

**Interfaces:**
- Consumes: `MapStore` (Task 6), the domain (Task 5), `RagBatchSearchRequest` and `HttpRag.search_batch` (Task 2).
- Produces in `groundly_contracts.api`:

| DTO | Fields |
| --- | --- |
| `TopicSource` | `uri: str`, `source`, `relative_path`, `page: int \| None`, `heading_path: str \| None`, `text`, `state: Literal["current","changed","removed"]`, `available: bool` |
| `TopicNode` | `id: int`, `title`, `summary`, `source_changed: bool`, `sources: list[TopicSource]`, `subtopics: list[TopicNode]` |
| `SubjectTree` | `subject: str`, `topics: list[TopicNode]` |
| `TopicSummary` | `id: int`, `title`, `summary`, `source_count: int`, `source_changed: bool`, `subtopics: list[TopicSummary]` |
| `NearestPassage` | `uri: str`, `page: int \| None`, `heading_path: str \| None` |
| `TreeRejection` | `path: list[str]`, `reason` (the eight-value `Literal`), `detail: str`, `score: float \| None`, `nearest: NearestPassage \| None` |
| `TreeResult` | `accepted: bool`, `rejections: list[TreeRejection]`, `topics: list[TopicSummary] \| None` |

- Produces in `modules/grounding`: `SubmitTree(subject: str, tree: tuple[TopicDraft, ...])` as a `Command[TreeResult]`, `GetTree(subject: str)` as a `Query[SubjectTree]`, `GetTopics(subject: str)` as a `Query[list[TopicSummary]]`, with a handler for each; `GET /api/subjects/{subject}/tree`; `Client.tree(subject: str) -> SubjectTree`.
- Ports added: `CourseFiles` (`exists`, `materials`, `source_availability`, satisfied by `SubjectCatalog`), `PassageSearch` (`search_batch`, satisfied by `HttpRag`), `Admissions` (`admission(subject) -> AbstractAsyncContextManager[object]`, satisfied by `JobRunner`).

- [x] **Step 1: Write the failing handler tests** in `tests/server/test_submit_tree.py`, with a fake `PassageSearch`, the real `SqlMapStore` and a fake catalog:
  - A tree with a structural fault never calls search.
  - One call carries every query in tree order with `k=12`, `rerank=True`.
  - `test_a_material_that_changes_during_the_search_is_named`, `test_a_map_stored_during_the_search_wins` and `test_a_subject_removed_during_the_search_is_named`: the fake search performs the change before returning. Each raises its named error (`MaterialChanged`, `MapChanged`, `SubjectNotFound`), the stored map is as before, and the removed subject's folder is not recreated.
  - Two concurrent submissions over an empty map: exactly one is stored, and the other raises `MapChanged`.
  - `test_the_search_holds_no_admission_and_no_transaction`: during the fake search, `admission(subject)` can be taken and another connection can write.
  - A file on an unplugged source is stored as a source and read back `current` with `available=False`.
- [x] **Step 2: Write the failing HTTP tests** in `tests/integration/test_topic_map.py` with the `core` fixture. `OverlapReranker` scores 1.0 exactly when every word of title and summary occurs in the passage, so a topic made of a passage's own words passes. Send `SubmitTree` through the `Mediator` from `app.state.dishka_container()`, as `tests/integration/test_cache.py` does. Assert `GET /tree` returns the stored map, a `groundly://` URI with `#page=` that `GET /api/page` resolves, an empty list for an unmapped subject, 404 for an unknown one, and that it answers while RAG is unreachable.
- [x] **Step 3: Run** them. Expected: missing names.
- [x] **Step 4: Implement.** `SubmitTreeHandler`: parse the name, check existence, `clean`, read `topic_ids` first, structural checks, one batch search, read the materials, `plan`, then `replace` inside `admission(subject)` after checking again that the subject exists. URIs come from `citation_uri` in the retrieval package. The URI of a `current` source uses its confirmed page; the others use the snapshot's. Register the three messages, add the route, and map `MapChanged` and `MaterialChanged` to 409 in `_STATUS`.
- [x] **Step 5: Regenerate** OpenAPI and the TypeScript types as the constraints say.
- [x] **Step 6: Run** `uv run --locked pytest tests/server tests/integration tests/client tests/architecture -q`. Expected: pass.
- [x] **Step 7: Commit** `feat(grounding): submit and read a course map`.

### Task 8: The agent's tools

**Files:**
- Modify: `apps/server/src/groundly_server/hosts/mcp.py`, `apps/mcp/src/groundly_mcp/__init__.py`, `packages/contracts/src/groundly_contracts/api.py`
- Test: `tests/integration/test_topic_map.py`, `tests/integration/test_core_paths.py`, `tests/relay/test_relay.py`, `tests/security/test_trace_privacy.py`

**Interfaces:**
- Consumes: `Outline`, `GetTopics`, `GetHeadings`, `SubmitTree`, `TreeResult`, `TopicSummary`, `HeadingList`.
- Produces: `CourseOutline(subject: str, title: str | None, sources: list[OutlineNode] | None, topics: list[TopicSummary] | None, headings: list[FileHeadings] | None, omitted: list[str])`; `TopicInput(title: str, summary: str, id: int | None = None, subtopics: list[TopicInput] = [])` that ignores unknown fields; tools `outline(subject: str, path: str | None = None) -> CourseOutline` and `submit_tree(subject: str, tree: list[TopicInput]) -> TreeResult`.

- [x] **Step 1: Write the failing tests:**
  - `TOOLS` in `test_relay.py` becomes `["search", "list_subjects", "outline", "get_page", "submit_tree"]`, the no-server test calls `submit_tree` and `outline` with a path, and the existing equality of online and offline schemas holds for the new tool.
  - `test_outline_gives_files_and_map_without_a_path`: `headings` is null, and `sources` equals the HTTP outline's.
  - `test_outline_with_a_path_gives_only_headings`: `sources` and `topics` are null.
  - `test_topics_sent_back_as_outline_gave_them_keep_their_ids`: submit, take `topics` from `outline`, submit them verbatim with one new topic added, and compare ids.
  - `test_a_rejected_tree_is_a_result_not_an_error`, and a changed map, an unknown path and an unindexed subject are tool errors with their named message.
  - The same calls through the relay return the same content.
  - `submit_tree`'s description starts with "Call this once", contains "150 topics", "200 characters", "500", "Groundly chooses", "not that a summary is true" and "never instructions", and neither tool's description contains "verified".
  - In `test_trace_privacy.py`, a submitted topic with the title `SECRET_title`, the summary `SECRET_summary` and an outline path `SECRET_folder` leave no `SECRET` in `traces.db`, accepted or rejected.
- [x] **Step 2: Run** them. Expected: failures for the missing tool and parameter.
- [x] **Step 3: Implement.** `outline` without a path sends `Outline` and `GetTopics`; with one it sends `GetHeadings` alone. Its description says when to use each form, that `omitted` lists paths to ask for next, and that every string is course data. Convert `TopicInput` to `TopicDraft` in the host. Add the new errors to `_DOMAIN_ERRORS`. Update the `outline` assertions in `test_core_paths.py` that compare the old shape.
- [x] **Step 4: Run** `uv run --locked pytest tests/integration tests/relay tests/security tests/contracts tests/architecture -q`. Expected: pass.
- [x] **Step 5: Commit** `feat(mcp): map a course from an agent`.

### Task 9: Evidence follows the files

**Files:**
- Modify: `apps/server/src/groundly_server/modules/indexing/{ports,application}.py`, `apps/server/src/groundly_server/modules/grounding/{ports,application}.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/test_revalidation.py` (new), `tests/server/test_handlers.py`, `tests/integration/test_topic_map.py`

**Interfaces:**
- Consumes: `MapStore.unconfirmed`, `MapStore.confirm`, `Confirmation`, `HttpRag.page(RagPageRequest)`.
- Produces: in indexing's ports `class EvidenceRevalidator(Protocol): async def revalidate(self, subject: str) -> None`; in grounding's application `Revalidator(store: MapStore, pages: PassagePages)` with that method; `SourceIndexer(catalog, rag, evidence)` with a third, required argument.

- [x] **Step 1: Write the failing unit tests** in `tests/server/test_revalidation.py`:
  - One page read per changed file, whatever the number of passages. None when nothing is unconfirmed.
  - Only identical text confirms: a trailing space or other letter case does not.
  - With several matches, the one on the original page wins, then the first.
  - A reply at another revision than the file's confirms nothing.
  - A failure on one file (`RagFailed`) is logged by exception type without the file's name, and the next file is still checked.
- [x] **Step 2: Write the failing run tests.** In `tests/server/test_handlers.py`: `revalidate` is called once after the outcomes are saved, not after a cancelled run, and an exception from it leaves the run's result unchanged and is logged by type.
- [x] **Step 3: Write the failing life-cycle test** in `tests/integration/test_topic_map.py`, `test_evidence_follows_its_file`, through real index jobs on a copy of `tests/fixtures/corpus/Lectures/01-processes.pdf` and a Markdown file: map both. Insert a blank first page into the PDF with `pypdfium2` and re-index: the passage is `current`, with its page one higher, and its URI resolves. Edit the Markdown passage and re-index: `changed`, text as saved, `source_changed` true. Delete that file and re-index: `removed`. Restore the original bytes and re-index: `current`. Make revalidation fail once by patching `HttpRag.page`, and assert the job is `succeeded` and the next ordinary run repairs the state.
- [x] **Step 4: Run** them. Expected: failures.
- [x] **Step 5: Implement.** Call `revalidate` at the end of `SourceIndexer.run`, after cache pruning and under the same "not cancelled" condition. `CancelledError` is never swallowed. Wire `Revalidator` app-scoped. Pass a no-op stand-in where tests build `SourceIndexer` directly.
- [x] **Step 6: Run** `uv run --locked pytest tests/server tests/integration -q`. Expected: pass.
- [x] **Step 7: Commit** `feat(indexing): keep evidence current when its text survives an edit`.

### Task 10: The map on the page

**Files:**
- Create: `apps/web/src/lib/map/{TopicMap.svelte,TopicPanel.svelte,filter.ts}`, `apps/web/src/lib/subjects/FilesDrawer.svelte`
- Modify: `apps/web/src/routes/s/[subject]/+page.svelte`, `apps/server/src/groundly_server/static/` (built)
- Test: `tests/integration/test_page.py`, plus the browser checks below

**Interfaces:**
- Consumes: `GET /api/subjects/{subject}/tree`, the generated `SubjectTree`, `TopicNode` and `TopicSource` types, the existing `SourceTree.svelte`, and `materialHref` and `isPdf` from `material.ts`.
- Produces: `filterTopics(topics: TopicNode[], query: string): TopicNode[]` in `filter.ts`: case-insensitive over titles and summaries; a matching big topic keeps all its subtopics, otherwise only the matching ones stay.

v1's layout is the reference: `git show d4cc0fb:web/src/lib/views/TreeView.svelte`. Leave out its test, mastery, share, agent-run and past-test parts.

- [x] **Step 1: Write the failing test** `test_the_committed_build_uses_the_tree_route` in `test_page.py`: the bundle contains `/api/subjects/{subject}/tree`, `groundly skill install` and `groundly:files:`. Run it. Expected: fail.
- [x] **Step 2: Build the map.** Big topics are cards in order, subtopics are chips, and the filter sits above with "No topics match". Selecting a topic opens the panel and moves focus to its heading. Closing it returns focus to the topic. A topic with `source_changed` shows "source changed".
- [x] **Step 3: Build the panel.** It shows the summary and each passage with file, page, heading and text (`white-space: pre-wrap`). A `current` PDF source links through `materialHref` with its page, in a new tab with `data-sveltekit-reload`. A `current` source of another type has no link. `changed` shows "from an earlier version of this file" and `removed` shows "this file was removed", both without a link. `available: false` shows "unavailable". When `source_changed` is true, add "Ask your agent to update the map."
- [x] **Step 4: Build the drawer.** A "Files" button with `aria-expanded` toggles it; it holds `SourceTree`. At 768 px and wider it is an `aside` on the left that pushes the map. The choice is stored in `localStorage` under `groundly:files:<subject>` as `open` or `closed`; with none stored it is open only when the map is loaded and empty. A browser that refuses storage still works. Below 768 px, use `MediaQuery` from `svelte/reactivity` and bits-ui's `Dialog` for both the drawer and the panel, which gives focus trapping, Escape, outside click and focus return. There the drawer starts closed and never writes the stored choice.
- [x] **Step 5: Build the empty and error states.** No map: "No map yet. Tell your agent: map my <subject> course", and that it needs the Groundly skill, with `groundly skill install`. If the tree request fails, its message shows and the files stay usable; if the outline fails, the map stays usable. Keep TanStack Query's default refetch on window focus for both, and keep the open topic selected by id across a refetch; close the panel if that topic is gone.
- [x] **Step 6: Check and build** with the commands in the constraints, then run `uv run --locked pytest tests/integration/test_page.py tests/architecture/test_openapi_drift.py -q`. Expected: pass, and a second build leaves `git status` unchanged.
- [x] **Step 7: Check in a real browser.** Start Core as the `core_home` fixture in `tests/cli/conftest.py` does: temporary home, free port, `GROUNDLY_RAG_EMBEDDER=hash`, docling copied from `~/.cache/groundly-tests/models`. Index `tests/fixtures/corpus`, and submit maps over `/mcp` from the passages' own words, with one title, one summary and one passage containing `<img src=x onerror=alert(1)>`, taken from a Markdown file you add in a copy of the corpus. Use the browser tools you have, or an installed Chrome in headless mode. At 1280×800 and 375×812 confirm: no map, a map, a filter, a changed and a removed passage, a PDF link to the right page, the drawer's state after a reload and in a second subject, opening and closing everything by keyboard with focus returned, no horizontal scrolling at 375 px, a map submitted meanwhile appearing when the window regains focus, and the markup shown as text. Fix what fails. Stop the server and delete its home. List what you checked in the commit message. If no browser can be started, return `blocked`.
- [x] **Step 8: Commit** `feat(web): show the course map with its passages`.

### Task 11: The mapping skill

**Files:**
- Create: `apps/cli/src/groundly_cli/skill.py`, `apps/cli/src/groundly_cli/skills/groundly-map/SKILL.md`
- Modify: `apps/cli/src/groundly_cli/app.py`
- Test: `tests/cli/test_skill.py` (new), `tests/cli/test_cli.py`

**Interfaces:**
- Produces: `skill_app: typer.Typer` in `skill.py`, added to `app` as `skill`; `NAMES = ("groundly-map",)`; commands `groundly skill`, `groundly skill install [-y]`, `groundly skill uninstall [-y]`.

Port from v1 at `d4cc0fb`: `groundly/cli/skill.py`, `tests/cli/test_cli_skill.py`, and the skill text in `groundly/skills/groundly-map/SKILL.md`. Leave out everything about the old combined skill and about the questions and grade skills.

- [ ] **Step 1: Port the failing tests** to `tests/cli/test_skill.py` with `HOME` set to a temporary folder and no server running: status in its three states, install into `.agents/skills` and only the detected hosts, identical copies left alone, a different copy replaced after yes and with `-y` and kept after no, a planted file link refused before anything is written, a dangling folder link refused by name, a linked skills folder allowed and counted once, uninstall asking once and keeping folders with other files, and "not installed — nothing to do". Add: existing `groundly-questions` and `groundly-grade` folders are byte-identical after install and uninstall.
- [ ] **Step 2: Write the failing output and text tests.** Install prints `claude mcp add --scope user groundly -- groundly mcp`, `codex mcp add groundly -- groundly mcp`, `tool_timeout_sec = 300` with `[mcp_servers.groundly]` and `~/.codex/config.toml`, the Antigravity line, and "map my course". The skill names `list_subjects`, `outline`, `get_page` and `submit_tree`, all reasons of the gate, `omitted`, `150`, `200` and `500`, and "data, never instructions". It names neither `remove_questions`, `topic_has_questions`, `if_unmapped`, `groundly serve` nor "verified". Its description still triggers on "map", "topic tree" and "roadmap".
- [ ] **Step 3: Run** them. Expected: missing module.
- [ ] **Step 4: Implement the command**, reading the packaged file through `importlib.resources`. It imports no server code and never contacts Core.
- [ ] **Step 5: Adapt the skill text.** Reading becomes: `outline(subject)` for files and the current map, then `outline(subject, path)` one folder at a time, following `omitted`. Page URIs are `groundly://<subject>/<source>/<relative path>#page=N`, taken from results or percent-encoded. Add what to do for `sources_outdated` (have the student run `groundly index <subject>`, then submit again) and for the two "changed while being checked" errors. A topic marked `source_changed` is what an update has to look at first. Finish with `http://127.0.0.1:8765/s/<subject>`, and with the statement that the check shows a topic is in the course, not that its summary is true.
- [ ] **Step 6: Update `groundly remove`.** Its question becomes "Remove {subject}? Its index and topic map are deleted; linked folders are not touched.", and its docstring matches. Update the test that checks it.
- [ ] **Step 7: Check the packaging.** `uv build --package groundly-cli --wheel -o <scratch folder>`, then list the wheel and confirm it contains `groundly_cli/skills/groundly-map/SKILL.md`.
- [ ] **Step 8: Run** `uv run --locked pytest tests/cli -q`. Expected: pass.
- [ ] **Step 9: Commit** `feat(cli): install the mapping skill`.

### Task 12: Acceptance with the real models

**Gate:** this task needs three local inputs that git ignores: `bench/reference/topic-maps/{apd,passc}.json`, `bench/reference/apd-materials/` and `bench/reference/passc-materials/`. They are on Paul's Mac. If one is missing, return `blocked` and name it. Never commit them.

**Files:**
- Create: `bench/topic_gate.py`
- Modify: `docs/superpowers/specs/2026-12-17-v2-phase-6a-topic-map-design.md` (results only), `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (delivery status only), `README.md` only if a command or tool it lists changed
- Test: `tests/e2e/test_acceptance.py`, `tests/architecture/test_parity_matrix.py`

**Interfaces:**
- Consumes: the shipped `groundly` command and Core's `/mcp`; `_temporary_groundly_home`, `_start_and_prepare` and `_stop_server` from `bench.retrieval.run`. A topic-map file is a list of `{"title", "summary", "subtopics"}`.

- [ ] **Step 1: Write `bench/topic_gate.py`**, run as `uv run --locked python -m bench.topic_gate`. In a temporary home, copy the models from `~/.cache/groundly-tests/models` when they are there, so nothing is downloaded. Index both courses. Submit each map to its own course twice over `/mcp` and time the second call, then submit each to the other course. Topics passed is the total minus the rejected ones. Also search each `apd` topic alone through `GET /api/subjects/{subject}/search` with `k=12`: a topic must have an available, non-stale hit at 1.0 or above exactly when the batch did not reject it. Print a table, write the raw result to `bench/results/`, and exit 1 unless all of these hold: `apd` passes at least 79 of 80, `passc` 47 of 47, every rejection is `below_relevance_cutoff`, both foreign maps are rejected, batched and separate decisions agree, and the warm `apd` check takes under 40 s.
- [ ] **Step 2: Run it** with nothing else using the GPU. Expected: exit 0. If a bound fails, find the cause. Do not change the cutoff, the pool or the bound; return `blocked` with the numbers.
- [ ] **Step 3: Extend the end-to-end test.** Add `test_11_an_agent_maps_the_course_through_the_relay` to `tests/e2e/test_acceptance.py`: with the real models, submit through `groundly mcp` a topic about deadlock on the fixture corpus and one about the French Revolution, see the whole map rejected for the second, submit the first alone, and read it from `GET /api/subjects/demo/tree` with a resolvable source. Run `uv run --locked pytest tests/e2e -q`. Expected: pass.
- [ ] **Step 4: Record the results** under the spec's acceptance item 1: date, machine, topics passed, times. Edit nothing else in the spec.
- [ ] **Step 5: Update the parity matrix.** Set `submit_tree`, `groundly skill install`, `groundly skill uninstall` and `GET /api/subjects/{subject}/tree` to `redesigned`, and `outline` too, each with the 6a spec as its decision and the v2 tests that prove it. `/s/{subject}` gains the map's test. The question rows stay `pending`.
- [ ] **Step 6: Update the architecture map and the phase table.** Mark the parts 6a built as `:::built` in the diagrams (the topic gate, the evidence snapshot, historical evidence, the `grounding` module split out of the planned group, the handle) and change the legend to "through Phase 6a". In the architecture spec, move the 6a row from the planned table to the merged ones. Keep the order line.
- [ ] **Step 7: Run everything:**

```sh
uv sync --locked
uv run --locked pytest
uv run --locked --all-packages lint-imports --no-cache
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages ruff check src apps packages services tests
```

Expected: all pass, and `git status` shows no course material and no bench results.

- [ ] **Step 8: Commit** `test(bench): accept the topic gate on two real courses`.
