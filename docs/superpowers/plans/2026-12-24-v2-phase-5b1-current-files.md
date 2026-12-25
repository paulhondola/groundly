# Phase 5b1 — Search only current files Implementation Plan

Run with `/deliver`.

**Goal:** Search, page reads and both gates use only text that matches each file as last scanned, everything left out is counted, and a student can keep files out of a course with ignore rules.

**Architecture:** A scan records every file's revision in `materials` before anything is indexed, and what the index did with it goes to its own table, `index_outcomes`. Core works out from the two which files are searchable, names the others to RAG, which leaves them out of each channel before it ranks, and checks every reply against `subject.db` again. Rules in `.groundly/ignore` are read once, before a run changes anything, by a small matcher of our own.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, FastMCP, Mediary, SQLAlchemy, SQLite with FTS5 and sqlite-vec, Pydantic, Typer, SvelteKit, Svelte 5, TanStack Query, pytest, Playwright for Python. No new dependency.

**Spec:** [Phase 5b1 design](../specs/2026-12-22-v2-phase-5b1-current-files-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Lands after:** `8d`

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

**Paul's part:** a real Claude run at the gate that opens Task 12 (spec acceptance 25), and the check on a copy of `apd` before the merge (26), which is not a task.

## Global Constraints

- Work from the repository root on this phase's branch. Read `AGENTS.md`, its three rule files and the spec first. The two files under `.claude/rules/` and the architecture spec were already changed with the spec. No task edits them.
- Run Python only through `uv run --locked`. No task adds a Python or npm dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and manual checks use a temporary `GROUNDLY_HOME` and a free port. Never modify or delete a linked file.
- No test starts a real agent or uses the network.
- **Tasks 1 to 8 don't touch** `packages/contracts/src/groundly_contracts/api.py`, `apps/web`, the committed build, `S/hosts` (except the two error tables in Task 8) or the skills. 8d changes the same files, and Task 9 takes it in first.
- The words of the code: a file is **searchable**, **waiting** or **failed** as the spec's state table defines them. The column `materials.available` keeps its name and means "the last recorded scan found the file".
- `representation` is `"default"` everywhere. Nothing from 5b2: no second index, no choice, no preset.
- Nothing from the spec's Later list: no `ignored` status or word, no waiting count at the end of a stopped job, no sidebar line. A file a rule newly leaves out is reported as `missing`.
- `stale` in `RagTransferExport`, `SubjectStale`, `StaleCopyRetry` and TanStack's own names mean something else and stay.
- Walking, hashing, reading rules and matching them run inside `asyncio.to_thread`, never on the event loop.
- Never put a path, a file name or course text in a trace or a log. The cause stored for a file of a course never holds an absolute path. A job's cause does name a faulty rules file by its full path (Task 4).
- A line in the CLI goes through `_echo`, which strips control characters. Course text on the page is a text node.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/web && pnpm run gen:api)`, and commits `apps/web/openapi.json` and `apps/web/src/lib/api/schema.d.ts` with it. If `node_modules` is missing, run `(cd apps/web && pnpm install --frozen-lockfile)`.
- A change under `apps/web` also runs `(cd apps/web && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. Browser tests load that build.
- A test named in `docs/v2/parity.md` that is renamed or removed changes that file in the same commit.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests below come from reading the code: if another one fails because it asserts the old behavior the spec replaces, change it too, and say so in the task's note.
- Each task ends green on its own tests, on the tests named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Core-level tests use the `core` fixture of `tests/conftest.py`: Core with the real RAG app in process and stub models. Run `tests/integration/test_models.py` in the foreground only.
- Tick "watch it fail" only after you ran the test and saw it fail for the stated reason.

## Review Focus

1. A file is edited, the run is cancelled, and the student undoes the edit. The next scan makes it searchable again at once, from the outcome it kept, and nothing is sent to RAG (Task 5).
2. The ignore file is edited or deleted while a run is working. The run finishes with the rules it checked, and a copy gets the checked bytes (Task 6).
3. Two searches of one course run at the same time, one with files left out and one without. Neither sees the other's list (Task 2).
4. Clean-up finds no `index.db`, or one it can't write to. It creates none, the job succeeds, and in the second case it carries a warning (Task 3).
5. A waiting or failed file is touched without a change of content, or its source is unplugged and returns. It stays waiting or failed until RAG answers for it, and is sent (Task 5).

## File map

`S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`, `W/` is `apps/web/src/`.

| Path | Holds |
| --- | --- |
| `S/infra/subject_db.py` | The two tables, their upgrade, and what "the outcome at the present revision" means |
| `S/modules/subjects/` | `Material` as the read model, the scan's record, the counts, the cause of an unreadable file, the PDF route's rule |
| `S/modules/indexing/domain.py` | The ignore matcher, the planner |
| `S/modules/indexing/application.py` | Reading the rules, the run |
| `S/modules/grounding/` | Which passages both gates accept |
| `S/modules/retrieval/` | What a search, a page and headings may return |
| `S/modules/runs/domain.py` | The two prompts |
| `R/channels.py`, `R/retrieval.py`, `R/index_store.py`, `R/app.py` | The filter, and the deletion of passages |
| `C/rag.py` | `leave_out`, and the index a clean-up is for |
| `C/api.py`, `S/hosts/`, `apps/mcp`, `apps/cli`, `C/skills/` | The counts and the words, on every host |
| `W/lib/course/waiting.ts` (new) | The page's sentences about the counts |
| `tests/server/test_ignore_rules.py`, `tests/integration/test_current_files.py`, `tests/browser/test_waiting_files.py` (new) | The rules, the state table on every host, the page |
| `bench/acceptance/current_files.py` (new) | Criterion 23 |

## Where each Must criterion is proven

| Criterion | Task | Criterion | Task | Criterion | Task |
| --- | --- | --- | --- | --- | --- |
| 1 | 11 | 10 | 9, 10, 11 | 19 | 6 |
| 2 | 5, 11 | 11 | 9 | 20 | 6 |
| 3 | 2 | 12 | 10 | 21 | 3, 6 |
| 4 | 8, 9 | 13 | 7 | 22 | 1 |
| 5 | 5, 11 | 14 | 7 | 23 | 13 |
| 6 | 5 | 15 | 13 | 24 | 12 |
| 7 | 5 | 16 | 7 | 25 | gate of 12 |
| 8 | 8, 11 | 17 | 4 | 26 | Paul, before the merge |
| 9 | 8, 11 | 18 | 4, 6 | | |

---

### Task 1: What the scan knows and what the index did, apart

**Files:**
- Modify: `S/infra/subject_db.py`, `S/modules/subjects/domain.py` (`Material`), `S/modules/subjects/adapters/sql.py`, `S/modules/grounding/adapters/evidence.py`, `S/modules/grounding/adapters/topics.py`, `S/modules/grounding/adapters/questions.py`, `S/modules/indexing/domain.py` (`Recorded.status` may be None: the type only), `bench/retrieval/run.py` (`_read_indexed_files`)
- Test: `tests/server/test_subject_db.py`, `tests/server/test_subjects_store.py`, `tests/architecture/test_storage_ownership.py`, `tests/architecture/test_progress_ownership.py` (`SUBJECT_TABLES` gains `index_outcomes`), and the tests that write `materials` rows by hand: `tests/server/{practice_bank,test_map_store,test_question_store,test_bank_reader,test_bank_transfer,test_submit_tree,test_submit_questions,test_import}.py`

**Interfaces:**
- Produces in `S/infra/subject_db.py`: `materials_table` with `id, source, relative_path, sha256, size, mtime_ns, available` and the unique `(source, relative_path)`; `index_outcomes_table` with `material_id` (foreign key to `materials.id`, `ON DELETE CASCADE`) and `representation` as its primary key, `sha256`, `status` (check: `indexed`, `failed`, `skipped`), `pages`, `chunks`, `error`, `indexed_at`; and two join conditions:

```python
REPRESENTATION = "default"
OUTCOME = and_(
    index_outcomes_table.c.material_id == materials_table.c.id,
    index_outcomes_table.c.representation == REPRESENTATION,
)
CURRENT_OUTCOME = and_(OUTCOME, index_outcomes_table.c.sha256 == materials_table.c.sha256)
```

- Produces in `subjects/domain.py`, on `Material` (its field order stays, one field is added at the end):

```python
status: Literal["indexed", "failed", "skipped"] | None  # None: no outcome at `sha256`
indexed_at: str | None
id: int | None = None
changed: bool = False  # status is None and an outcome exists at another revision

@property
def searchable(self) -> bool: ...  # available and status == "indexed"
@property
def waiting(self) -> bool: ...     # available and status is None
@property
def failed(self) -> bool: ...      # available and status == "failed"
```

- `SubjectStore.save(subject, materials)` keeps its signature. For each material it upserts the row. With a status it also replaces the `default` outcome, at the material's `sha256`. With `status=None` it leaves the stored outcome as it is.

**Behavior.**
- `SCHEMA_VERSION` goes to the next version after `main`'s (4 today, so 5). No open phase changes `subject.db` before this one: 8c and 8d don't, and 5b2 comes later. If `main` moved meanwhile, take the next number and keep its steps.
- The upgrade runs inside today's `BEGIN IMMEDIATE`. The order matters: SQLite can't drop a column that a check names, and outcomes stored before the rename would be deleted by the final `DROP TABLE`.
  1. Version 2: add the `handle` column, as today.
  2. Any version above 0: `ALTER TABLE materials RENAME TO materials_old`.
  3. `metadata.create_all(conn)`, then version 3's index, as today.
  4. Any version above 0: copy each row of `materials_old` into `materials` with its id, and its result into `index_outcomes` as `'default'` at the row's `sha256`. Then `DROP TABLE materials_old`.
  5. Version 0: the `subject` row, as today. Then `user_version`.
- The adapter reads `materials` outer-joined on `OUTCOME` and works out `status` and `changed` by comparing the two revisions. `chunks` is 0 without an outcome. The imperative mapping and `_OUTCOME_FIELDS` go. `save` of an empty list still creates `subject.db`, as today.
- In grounding's adapters `evidence_by_owner` outer-joins on `CURRENT_OUTCOME` and `unconfirmed` inner-joins on it with status `indexed`. The representation belongs in the `ON` clause: in a `WHERE` it would drop the evidence of waiting files. `check_files` and `questions._add` keep their behavior until Task 7.
- `_read_indexed_files` in the bench joins `index_outcomes` the same way in its SQL text.
- `test_storage_ownership.py` covers both tables: `is_materials` accepts `index_outcomes_table`, `RAW_WRITE` matches `index_outcomes`, and `test_the_check_sees_every_way_to_write` gains one case of each.

- [x] **Step 1: Write the failing tests**

In `test_subject_db.py`, freeze literal DDL for versions 3 and 4 (today's `_schema_3` builds its file with the current code, which stops working here). Take version 4's from `sqlite_master` of a file that the unchanged code creates; version 3's is the same without `ix_question_evidence_evidence_id`. Then: `test_each_earlier_version_upgrades_and_reads_back_equal`, parametrized over 1 to 4, with an indexed, a failed, a skipped, an unavailable and an `mtime_ns=-1` row, plus a map, evidence, confirmations and questions where the version had them. It asserts that the two tables joined give exactly the old rows with their ids, that every other table is equal, that `PRAGMA foreign_key_check` and `integrity_check` are clean, and that the DDL of both new tables equals a fresh file's. `test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable`, for 1 to 4: make each statement of the upgrade fail in turn, compare the file's schema, rows and version with before, then upgrade it. `test_two_processes_can_open_an_old_file_at_once` gains version 4. `test_deleting_a_material_deletes_its_outcomes`.

In `test_subjects_store.py`: `test_a_changed_revision_keeps_the_old_outcome` (save indexed at `a`, save the same file at `b` with `status=None`, read: `waiting`, `changed`; save it back at `a` with `status=None`, read: `searchable`, not `changed`); `test_a_new_file_waits_without_being_changed`; `test_a_result_replaces_the_one_before`; `test_saving_keeps_a_materials_id`. The version there is 5, and "too new" is 6.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_subject_db.py tests/server/test_subjects_store.py tests/architecture/test_storage_ownership.py -q`

- [x] **Step 3: Implement, and move the hand-written rows of the other tests to the two tables**

- [x] **Step 4: Run `tests/server`, `tests/architecture`, `tests/bench`, `tests/integration/test_topic_map.py`, `tests/integration/test_questions.py`, `tests/integration/test_export_http.py` and `tests/integration/test_import_http.py` and see them pass**

- [x] **Step 5: Commit**

`feat(subjects): store what an index did apart from what the scan found`

### Task 2: RAG leaves files out before it ranks

**Files:**
- Modify: `C/rag.py`, `R/channels.py`, `R/retrieval.py`, `R/app.py` (`_search`, `_search_batch`)
- Test: `tests/rag/test_retrieval.py`, `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`; the stand-ins that take `search(conn, query, k)` in `tests/rag/test_retrieval.py` and `tests/rag/test_index_store.py`

**Interfaces:**
- Produces in `C/rag.py`: `leave_out: list[RelativeFile] = Field(default_factory=list)` on `RagSearchRequest` and `RagBatchSearchRequest`. `RelativeFile` moves above them.
- Produces in `R/channels.py`: `Channel.search(self, conn, query, k, filtered: bool = False) -> list[int]`. With `filtered`, the passages in `temp.left_out(chunk_id)` never appear.
- Produces in `R/retrieval.py`: `leave_out: Sequence[RelativeFile] = ()` as a keyword of `search` and `search_many`.

**Behavior.**
- Inside the snapshot that `search` and `search_many` already open, and once for a batch, the named files' passages are found and stored. One bound JSON value holds all names: one value per name fails above about 16,400.

```sql
CREATE TEMP TABLE IF NOT EXISTS left_out(chunk_id INTEGER PRIMARY KEY);
DELETE FROM temp.left_out;
INSERT OR IGNORE INTO temp.left_out
SELECT c.id FROM json_each(?) AS j CROSS JOIN chunks AS c
  ON c.source = j.value ->> 0 AND c.relative_path = j.value ->> 1;
```

- When that inserts no row, the channels run today's SQL, unchanged. Otherwise each has its own form, and no other is right:

| Channel | Added |
| --- | --- |
| Dense | `AND chunk_id IN (SELECT id FROM chunks WHERE id NOT IN (SELECT chunk_id FROM temp.left_out))` |
| Sparse, the `VALUES` and the `json_each` query | `WHERE st.chunk_id NOT IN (SELECT chunk_id FROM temp.left_out)`, before `GROUP BY` |
| BM25 | `AND +rowid NOT IN (SELECT chunk_id FROM temp.left_out)` |

  Dense with a plain `NOT IN` picks its nearest `k` first and drops afterwards, without an error. BM25 with a list to keep takes 400 ms. Say both in a comment beside the SQL.
- The temporary table belongs to the connection, and each request opens its own.

- [x] **Step 1: Write the failing tests**

In `test_retrieval.py`, on a store of 80 files of one passage where the 60 best matches in every channel belong to the files left out: `test_each_channel_ranks_as_if_the_files_were_not_there`, parametrized over dense, sparse with few query terms, sparse with 451 terms or more (the other SQL branch) and BM25: the result with `k=10` equals the unfiltered full ranking without the left-out passages, cut to 10. `test_a_search_still_returns_k_hits`. `test_a_batch_leaves_the_same_files_out`. `test_names_the_index_does_not_hold_change_nothing` (a trace callback on the connection sees the same channel SQL as without names). `test_names_match_exactly`: quotes, a backslash, an emoji, a tab, `null`, and composed against decomposed `ă` as two files. `test_20000_names_are_accepted`. `test_searches_at_the_same_time_do_not_share_their_lists`: two threads through `/search` in `test_app.py`, 20 rounds, one naming a file and one not.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/rag/test_retrieval.py tests/rag/test_app.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/rag` and `tests/contracts` and see them pass**

- [x] **Step 5: Commit**

`feat(rag): leave files out of every channel before ranking`

### Task 3: RAG deletes the passages of files that are gone

**Files:**
- Modify: `C/rag.py` (`RagCachePruneRequest`), `R/index_store.py`, `R/app.py` (`_prune_cache`), `R/extraction/formats.py` (`skip_reason`), `S/infra/rag.py` (`prune_cache`), `S/modules/indexing/ports.py` (its docstring)
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`, `tests/security/test_linked_folders.py` (line 472 expects the text "not a regular file" for a pipe: it becomes an `OSError` with that `strerror`), `tests/e2e/test_acceptance.py`

**Interfaces:**
- Produces in `C/rag.py`: `representation: str = "default"` on `RagCachePruneRequest`.
- Produces in `R/index_store.py`: `IndexStore.remove_files(files: Iterable[tuple[str, str]]) -> None`, one transaction: the passages, every channel's rows and the `files` row of each file, then `INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')`, whenever `files` isn't empty. Without that statement the words stay in the full-text index. It also runs when no passage was left to delete: the pipeline deletes the passages of a file that failed or was skipped without it, and that file may be removed later.

**Behavior.**
- `POST /cache/prune` first deletes the passages of `removed`, then prunes the cache. Both happen under today's reservation. The first step doesn't depend on `cache.available`.
- With `removed` empty or no `index.db` on disk it opens no index and creates none. An index of an earlier schema or model is opened for writing like any other, which rebuilds it from empty: nothing could read it, and the next indexing run would do the same.
- If the deletion fails for any reason, a refused open included, the reply carries `prune_failed` once and the cache is still pruned. Log the exception's type only.
- Core calls it without a timeout: deleting 900 files took 12 s.
- `skip_reason` raises the `OSError` for every file it can't open or read, whatever its type and the cause, its later read of a plain-text file included, so the pipeline's existing branch records `failed` and "cannot read the file — No such file or directory". Today a file that vanished is `skipped` and never tried again. A folder, a pipe or a device in its place means the file is gone, so that raises `OSError(errno.EINVAL, "not a regular file", str(path))`, as `_sha256` in `pipeline.py` does. The scan sends regular files only, so nothing else reaches that branch.

- [x] **Step 1: Write the failing tests**

`test_removed_files_leave_no_word_behind`: after `remove_files`, `chunks`, `files`, `vectors` and `sparse_terms` hold nothing of the file, no `block` of `chunks_fts_data` holds a word only that file had, and another file's search results are unchanged. Read the raw blocks: an `fts5vocab` table no longer lists the word even without `optimize`. FTS5 shortens words that share a beginning, so look for the bytes of the word without its first letter, and assert that they are there before the removal. Run it also for a file that was indexed, then failed (`replace_file(..., None, [], [])`), then removed. `test_a_search_that_is_reading_keeps_its_snapshot`. In `test_app.py`: `test_prune_deletes_passages_of_removed_files`; `test_prune_without_an_index_creates_none`; `test_prune_works_when_the_cache_is_unavailable`; `test_a_failed_deletion_is_a_warning_and_the_cache_is_still_pruned` (hold a write lock on `index.db`, and once with a manifest of another representation); `test_a_file_gone_before_rag_opens_it_fails`, for `.pdf` and `.txt`, one without read permission, a text file that opens but whose read raises `OSError`, and one with a folder in its place. In `test_http_rag.py`: `test_the_cleanup_waits_as_long_as_it_takes` reads the timeout of the request it receives. Core already sends every missing file as `removed`, so in `tests/e2e/test_acceptance.py` `test_4_a_deleted_file_is_unavailable_but_searchable` becomes `test_4_a_deleted_file_leaves_search`: no hit names the deleted PDF.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/rag/test_index_store.py tests/rag/test_app.py tests/contracts/test_http_rag.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/rag`, `tests/contracts`, `tests/security/test_linked_folders.py`, `tests/integration/test_jobs_http.py` and `tests/e2e/test_acceptance.py` and see them pass**

- [x] **Step 5: Commit**

`feat(rag): delete the passages of files that are gone`

### Task 4: Ignore rules, read and matched

**Files:**
- Create: `tests/server/test_ignore_rules.py`
- Modify: `S/modules/indexing/domain.py`, `S/modules/indexing/application.py`, `S/modules/indexing/__init__.py`, `S/modules/jobs/application.py` (`_NAMED_FAILURES`), `.github/workflows/ci.yml` (the Windows job's list gains `tests/server/test_ignore_rules.py`)

**Interfaces:**
- Produces in `indexing/domain.py`: `IgnoreRules` with `raw: bytes`, `ignores(relative_path, folder) -> bool` and `covers(relative_path) -> bool`; `parse_rules(raw: bytes) -> tuple[IgnoreRules | None, list[str]]`; and

```python
class IgnoreRulesFaulty(RuntimeError):
    def __init__(self, faults: Sequence[str]) -> None: ...  # joined by "; ", at most 10, then "and N more"
```

  exported by the package and added to `_NAMED_FAILURES`.
- Produces in `indexing/application.py`:

```python
def read_rules(root: Path) -> tuple[IgnoreRules | None, list[str]]:
    """The rules of a source's folder, or None without a file. The second item is what is wrong
    with the file, each entry with its path."""

def check_rules(folders: Mapping[str, Path]) -> dict[str, IgnoreRules | None]:
    """By source, the rules of each folder that can be reached: one that can't is left out.
    Raises IgnoreRulesFaulty with the faults of all of them."""
```

**Behavior.** This matcher gave the same answer as `git check-ignore` on every generated rule set it accepted, about 20,000 in all. Copy it as it stands into `domain.py`, its imports joined with those already there:

```python
import codecs
import re
import unicodedata
from dataclasses import dataclass

MAX_RULES_BYTES = 64 * 1024


class _BadPattern(ValueError):
    """What is wrong with a pattern, and how to correct it."""


@dataclass(frozen=True)
class IgnorePattern:
    ignores: bool
    folders_only: bool
    whole_path: bool
    regex: re.Pattern[str]


@dataclass(frozen=True)
class IgnoreRules:
    """The rules of one source, as in .gitignore: the last pattern that matches decides."""

    raw: bytes  # the file as it was checked
    patterns: tuple[IgnorePattern, ...]

    def ignores(self, relative_path: str, folder: bool) -> bool:
        """For an entry whose folders are not ignored."""
        path = unicodedata.normalize("NFC", relative_path)
        name = path.rpartition("/")[2]
        for p in reversed(self.patterns):
            if (folder or not p.folders_only) and p.regex.fullmatch(path if p.whole_path else name):
                return p.ignores
        return False

    def covers(self, relative_path: str) -> bool:
        """For a file known only by its path: itself or a folder above it is ignored."""
        parts = relative_path.split("/")
        folders = ("/".join(parts[:n]) for n in range(1, len(parts)))
        return any(self.ignores(f, True) for f in folders) or self.ignores(relative_path, False)


def _bracket(glob: str, i: int) -> tuple[str, int]:
    """The regex of the bracket expression that opens at `i`, and the index after it."""
    negated = glob[i + 1 : i + 2] in ("!", "^")
    i = first = i + 1 + negated
    out = ""
    while (c := glob[i : i + 1]) != "]" or i == first:
        if glob.startswith("[:", i):
            raise _BadPattern("classes such as [:digit:] don't work here — write [0-9]")
        i += c == "\\"
        low = high = glob[i : i + 1]
        i += 1
        if glob[i : i + 1] == "-" and glob[i + 1 : i + 2] != "]":
            i += 1 + (glob[i + 1 : i + 2] == "\\")
            high = glob[i : i + 1]
            i += 1
        if not low or not high:
            raise _BadPattern("a [ is never closed — add ], or write \\[ for the character itself")
        if high < low:
            raise _BadPattern("a range in [ ] runs backwards — swap its two ends")
        out += f"{re.escape(low)}-{re.escape(high)}"
    return (f"[^/{out}]" if negated else f"(?!/)[{out}]"), i + 1


def _segment(glob: str) -> str:
    """The regex of one name. Between two `*` the leftmost match is always enough, so an atomic
    group keeps a pattern with many `*` from backtracking for minutes."""
    pieces, i = [""], 0
    while i < len(glob):
        c = glob[i]
        i += 1
        if c == "*":
            pieces.append("")
        elif c == "?":
            pieces[-1] += "[^/]"
        elif c == "[":
            piece, i = _bracket(glob, i - 1)
            pieces[-1] += piece
        elif c == "\\":
            if i == len(glob):
                raise _BadPattern("it ends with a \\ — remove it, or write \\\\")
            pieces[-1] += re.escape(glob[i])
            i += 1
        else:
            pieces[-1] += re.escape(c)
    first, *rest = pieces
    if not rest:
        return first
    return first + "".join(f"(?>[^/]*?{p})" for p in rest[:-1]) + f"[^/]*{rest[-1]}"


def _path(glob: str) -> str:
    """The regex of a pattern with a `/` in it. `**` stands for any number of folders."""
    blocks: list[list[str]] = [[]]
    for name in glob.split("/"):
        if len(name) > 1 and not name.strip("*"):
            blocks.append([])
        else:
            blocks[-1].append(_segment(name))
    first, *rest = ["/".join(b) for b in blocks]
    if not rest:
        return first
    middle = "".join(f"(?>(?:[^/]+/)*?{b}/)" for b in rest[:-1] if b)
    return (first and first + "/") + middle + (f"(?:[^/]+/)*{rest[-1]}" if rest[-1] else ".+")


def _pattern(line: str) -> IgnorePattern | None:
    """The pattern on one line; None for a blank line or a comment."""
    body = line.rstrip(" ")
    if body != line and (len(body) - len(body.rstrip("\\"))) % 2:
        body += " "  # `\ ` keeps one trailing space
    if not body or body.startswith("#"):
        return None
    ignores = not body.startswith("!")
    glob = body if ignores else body[1:]
    if "//" in glob:
        raise _BadPattern("it holds // — write a single /")
    folders_only = glob.endswith("/")
    glob = glob.removesuffix("/")
    if not glob:
        raise _BadPattern("it names nothing — remove it")
    whole_path = "/" in glob
    regex = _path(glob.removeprefix("/")) if whole_path else _segment(glob)
    return IgnorePattern(ignores, folders_only, whole_path, re.compile(regex, re.DOTALL))


def parse_rules(raw: bytes) -> tuple[IgnoreRules | None, list[str]]:
    """The rules, or None and what is wrong with the file, each fault with its line."""
    if len(raw) > MAX_RULES_BYTES:
        return None, ["is over 64 KB — shorten it"]
    body = raw.removeprefix(codecs.BOM_UTF8)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = body.count(b"\n", 0, exc.start) + 1
        return None, [f"line {line}: not UTF-8 — save the file as UTF-8"]
    patterns: list[IgnorePattern] = []
    faults: list[str] = []
    for number, line in enumerate(text.split("\n"), 1):
        try:
            pattern = _pattern(unicodedata.normalize("NFC", line.removesuffix("\r")))
        except _BadPattern as exc:
            faults.append(f"line {number}: {exc}")
            continue
        if pattern is not None:
            patterns.append(pattern)
    return (None, faults) if faults else (IgnoreRules(raw, tuple(patterns)), [])
```

- A folder can be reached when it is a directory, resolves to itself, and can be listed and entered: what `walk_source` asks of a root. Use one function for both.
- `read_rules` looks at `.groundly` and then at `.groundly/ignore` with `lstat`, before it opens anything, so a pipe or device is never opened. It opens with `O_NOFOLLOW`, `O_NONBLOCK` and `O_BINARY` where they exist, checks with `fstat` that it holds a regular file, and reads at most 64 KB and one byte. A Windows junction (`st_reparse_tag` 0xA0000003) counts as a link. Only `FileNotFoundError` means "no rules". Each of these is a fault that starts with the full path of what is wrong:

| Found | Says |
| --- | --- |
| `.groundly` is a link | `is a link — replace it with a folder` |
| `.groundly` isn't a folder | `is not a folder — rename or remove it` |
| `ignore` is a link | `is a link — replace it with a file` |
| `ignore` isn't a regular file | `is not a text file — replace it with one` |
| It can't be opened or read | `cannot be read: <strerror> — check its permissions` |
| `parse_rules` found faults | `<path>, line 3: …`, or `<path> is over 64 KB — shorten it` |

- No message quotes a line of the file.

- [x] **Step 1: Write the failing tests**

`test_rules_decide_as_git_does`: a table of rules, a path and whether it is left out, through `covers`. It holds at least: `*.pdf`; `/a.pdf` against `a.pdf` and `b/a.pdf`; `lab/` against a file and a folder of that name; `lab/notes` anchored; `**/tmp`, `a/**`, `a/**/b` with none and with two folders between; `*` with `!*/` and `!*.pdf` (every PDF stays, in subfolders too); `a/**` with `!a/a.pdf`; `lab[!1]` and `lab[^1]`; `[a-c]?.txt`; `\#x`, `\!x`, a trailing `\ `; a comment and a blank line; a pattern whose folder is ignored and a `!` for a file inside it, which stays out; `*.PDF` against `a.pdf`; `cărți/` and `ș*.pdf` against composed and decomposed names; a file with a byte order mark and CRLF lines.

`test_a_hostile_pattern_answers_within_a_second`: `*a*a*a*a*a*a*b` and `**/a/**/a/**/a/**/a/**/a/x` against a name of 200 letters and a path of 100 folders. `test_each_pattern_fault_names_its_line_and_the_fix`: `[[:digit:]]`, `a[b`, `[z-a]`, `a//b`, `a\`, `!`, `/`, on line 2 of a file whose first line is good. The text holds `line 2` and none of the pattern's other words. `test_each_file_fault_names_the_file`: every row of the table above, exactly 64 KB (accepted) and one byte more, UTF-16. Skip the link, pipe and permission cases where the platform can't make them, and don't call `os.geteuid` at import: the file runs on Windows. `test_no_file_means_no_rules`. `test_an_unreadable_file_never_means_no_rules`. `test_faults_of_all_sources_are_in_one_line`: two sources, 12 faults: 10 named, `and 2 more`, no newline. `test_a_folder_that_cannot_be_reached_is_left_out`.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_ignore_rules.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run them with `tests/server/test_job_runner.py`, `tests/server/test_scan.py` and `tests/architecture` and see them pass**

- [x] **Step 5: Commit**

`feat(indexing): read .groundly/ignore as Git would`

### Task 5: The scan is recorded before anything is indexed

**Files:**
- Modify: `S/modules/indexing/domain.py` (`Recorded`, `plan_source`, `SourcePlan`), `S/modules/indexing/application.py` (`SourceIndexer.run`, `_reconciliation_targets`), `S/modules/indexing/ports.py`, `S/modules/subjects/ports.py`, `S/modules/subjects/application.py` (`SubjectCatalog`), `S/modules/subjects/adapters/sql.py`, `tests/server/fakes.py`
- Test: `tests/server/test_handlers.py`, `tests/server/test_scan.py`, `tests/server/test_subjects_store.py`, `tests/server/test_subject_catalog.py`, `tests/integration/test_jobs_http.py`

**Interfaces:**
- Consumes: `Material.searchable`, `.waiting`, `.failed`, `save` with `status=None` (Task 1), a `prune_cache` that also deletes passages (Task 3).
- Produces on `SubjectStore`, `SubjectCatalog` and the port `SourceCatalog`:

```python
async def record_scan(
    self, subject: str, materials: list[Material], held: Collection[tuple[str, str, str]]
) -> None:
    """One transaction: `save`, then delete every `indexed` outcome of the subject, of any source,
    whose (source, relative path, the outcome's own sha256) isn't in `held`."""
```

- `set_available` goes from both ports, the catalog, the adapter and the fakes.

**Behavior.** `run` keeps its order up to the scan, and then:
1. **Which sources.** `lost` counts a file only when its row is `available`. Otherwise every source with a deleted file would join every later run.
2. **What the scan records.** One `record_scan`, before any outcome is reported and before RAG is called, also when `cancel` was set meanwhile. `held` is what `rag.indexed` returned. `materials` holds:

| The plan says | Row saved |
| --- | --- |
| new, modified | the revision, size and time found, `available=True`, `status=None` |
| unchanged, returned, retry | the row with the size and time found and `available=True` |
| missing | the row with `available=False` |
| can't be read, known | the row as it was, `available=True`, with status `failed`, the cause, no pages, 0 chunks and the time now. Its size and time stay, so the next run reads it again. |
| can't be read, new | no row |
| any row of a source that `sources.toml` no longer lists | the row with `available=False` |

   A subject with neither rows nor files gets no call, so no `subject.db` is made.
3. **What is sent.** Read the materials again. A file goes to RAG when the plan found it, could read it, and its row is now `waiting` or `failed`. The class the planner gave doesn't decide: a file that was edited and put back is `modified` against its row and searchable again through the outcome it kept. A new, modified or retried file that isn't sent is reported as `unchanged`. `SourcePlan.to_index` goes if nothing uses it.
4. The planner gives `retry` to a file whose recorded status is None or `failed`, or that the index lacks. That test stays before `returned`.
5. **Clean-up,** only after a run that wasn't stopped or cancelled. `_reconciliation_targets(plans, rows)` takes the materials as they are after indexing. `current` holds the plan's found files whose row is searchable. `removed` holds its found files whose row is `skipped`, and every row of the plan's source with `available=False` that isn't under an unlisted folder. When the plan found no file at all, `removed` stays empty: an unplugged drive can leave an empty folder behind.
- The cause of a file the scan can't read is `cannot read: <strerror>`, without the path. It is stored now and reaches agents and the page.
- The save of `mtime_ns=-1` before a mirror stays. It must not change an outcome.
- `InMemorySubjectStore` keeps outcomes apart from rows, as the real store does. One set of store tests runs against both.

- [x] **Step 1: Write the failing tests**

`FakeRag.prune_cache` in `test_handlers.py` now deletes `removed` from `held`, as the service does.

In `test_subjects_store.py`, parametrized over `SqlSubjectStore` and `InMemorySubjectStore`: Task 1's outcome tests, `test_a_scan_clears_only_indexed_outcomes_the_index_lost` (an indexed one that is held, one held at another revision, one gone, a failed and a skipped one, and one of a changed file whose old revision is gone), and for the real store `test_a_scan_is_recorded_whole_or_not_at_all`.

In `test_handlers.py`, on `SqlSubjectStore`: `test_the_scan_is_recorded_before_anything_is_sent` (the fake reads the rows when `index` is called); `test_a_run_that_dies_on_its_first_file_leaves_the_rest_waiting`, once with `RagUnavailable` and once with a cancel, for a new, a changed and a lost file; the next run sends exactly those and rechecks the evidence; `test_an_edit_that_was_undone_is_searchable_without_being_sent`; `test_a_touched_waiting_file_is_still_sent`, and a failed one; `test_a_waiting_file_of_a_source_that_returns_is_sent`; `test_a_known_file_that_cannot_be_read_fails_and_is_read_again`, its stored cause without the folder's path (edit the file, then lock it: locking alone changes neither size nor time, so the scan never opens it); `test_a_new_file_that_cannot_be_read_gets_no_row`; `test_a_lost_index_leaves_every_file_waiting`, a source on an unplugged drive included, while failed and skipped files keep their outcome; `test_an_empty_folder_deletes_no_passages`: the source's folder is swapped for an empty one and a run completes, another source is run, the files come back, and the last run reports `returned` and sends nothing; `test_a_deleted_file_does_not_bring_its_source_into_other_runs`; `test_files_of_a_source_removed_from_the_list_are_not_found`; `test_a_failed_cleanup_is_tried_again_by_the_next_run`.

Change what now differs: `test_a_cancelled_run_reports_only_the_files_it_processed`, `test_a_cancel_during_the_scan_stops_before_the_rag_run` and the cancel tests near them find waiting rows where there were none; `test_a_committed_but_unrecorded_file_is_reprocessed_next_time` fails a later save, because the first is the scan's; `test_a_deleted_file_is_missing_and_kept_then_returns` sees the file indexed again after a clean-up.

In `test_jobs_http.py`: `test_a_deleted_files_words_leave_the_index`, through a real run and then `index.db`. The end of `test_prune_warning_survives_empty_job_restart` changes: a scan that finds no file deletes nothing, so add a second file before the last run, and assert that the entries on disk before it are gone after it.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_handlers.py tests/server/test_subjects_store.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/server`, `tests/integration/test_jobs_http.py`, `tests/integration/test_topic_map.py`, `tests/integration/test_questions.py`, `tests/integration/test_core_paths.py`, `tests/e2e/test_acceptance.py` and `tests/security` and see them pass**

- [x] **Step 5: Commit**

`feat(indexing): record every revision at the scan`

### Task 6: Ignore rules in a run and in a copy

**Files:**
- Modify: `S/modules/indexing/domain.py` (`plan_source`), `S/modules/indexing/application.py` (`Walk`, `walk_source`, `_scan`, `SourceIndexer.run`, `_mirror`, `_reconciliation_targets`)
- Test: `tests/server/test_scan.py`, `tests/server/test_handlers.py`, `tests/integration/test_jobs_http.py`

**Interfaces:**
- Consumes: `check_rules`, `IgnoreRules.ignores`, `.covers`, `.raw` (Task 4); the run of Task 5.
- Produces: `walk_source(root, rules: IgnoreRules | None = None)`; `plan_source(..., ignored: Callable[[str], bool] = lambda _: False)`; `_reconciliation_targets(plans, rows, rules)`.

**Behavior.**
- `run` calls `check_rules` in a thread once `chosen` is known and before the mirror's first save, with every chosen source: the folder to mirror for a copied source that has one, else `source.path`. Sources added because the index lost their files are in `chosen`, so a fault in one fails the job too. After a fault nothing has changed: no row, outcome, copy or passage, and `prepare` wasn't called.
- The rules returned there are used for the whole run. No later step reads the file again.
- A source missing from the result couldn't be reached. Its plan is unavailable, also if the folder is back when the scan starts. When it is to be mirrored, the mirror fails with today's "cannot reach …" text.
- In `walk_source` a rule is asked after the fixed exclusions and before the link test. An ignored folder isn't entered or reported, also when it can't be listed, and an ignored link isn't reported. The caller of `ignores` passes `folder=True` only for a real folder, never for a link to one.
- `plan_source` marks a recorded file missing when it isn't on disk and either isn't under an unlisted folder or is `ignored`.
- In `_reconciliation_targets` a row under an unlisted folder is removed when its rules cover it, and so are covered rows of a source whose scan found no file.
- `_mirror(subject, source, folder, cancel, rules)` walks with the rules. When that finds no file, it walks the folder once more without rules. If that walk finds none either, or returns None, today's guard applies, and a copy that holds files is kept. Otherwise the rules left out every file, and the copy is emptied. An ignored folder that is itself empty therefore doesn't count as a rule having caused it. This is the one time an ignored folder is entered. When there are rules, it writes `rules.raw` to `staged/.groundly/ignore`, also when no file is copied.

- [x] **Step 1: Write the failing tests**

In `test_scan.py`: `test_an_ignored_folder_is_not_entered` (one that can't be listed included, which `unlisted` then doesn't name); `test_no_rule_brings_back_a_fixed_exclusion` (`!node_modules/`, `!.hidden/`, `!.a.pdf`); `test_a_known_file_under_an_unlisted_folder_is_missing_once_a_rule_covers_it`; in the class of mirror tests: `test_the_mirror_applies_the_originals_rules_and_keeps_them`, `test_a_copy_without_rules_drops_the_old_ones`, `test_rules_that_ignore_everything_empty_the_copy`, `test_an_empty_original_still_fails`, once with rules and an ignored folder that holds no file, `test_the_copy_gets_the_bytes_that_were_checked` (the original's file changes while the first file is copied).

In `test_handlers.py`: `test_a_faulty_rules_file_changes_nothing`, comparing rows, outcomes, the copy's files, the fake's `held` and its count of `prepare` calls before and after, once with two faulty sources that are both named and once for a `--copy`; `test_a_faulty_source_nobody_named_fails_the_run` (its text was lost); `test_an_unplugged_source_with_faulty_rules_does_not`; `test_a_source_back_after_the_check_waits_for_the_next_run`; `test_a_faulty_file_in_the_copy_does_not_stop_the_copy_that_replaces_it`; `test_a_rule_added_later_takes_a_file_out_and_its_removal_brings_it_back` (reported `missing`, then sent again); `test_the_rules_of_a_run_are_the_ones_it_checked` (the file is deleted when `index` is called: the clean-up still removes the ignored file); `test_an_ignored_file_is_removed_even_when_the_scan_found_nothing`.

In `test_jobs_http.py`, on the real RAG app: `test_an_ignored_file_leaves_the_index_and_the_cache`, for a file in a plain folder and for one in a folder that can't be listed. No table of `index.db` and no file under `extraction-cache` holds its marker word, the raw blocks of `chunks_fts_data` included, read as in Task 3. `test_a_faulty_rules_file_is_the_jobs_cause`.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_scan.py tests/server/test_handlers.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/server`, `tests/integration/test_jobs_http.py` and `tests/security` and see them pass**

- [x] **Step 5: Commit**

`feat(indexing): apply ignore rules to a scan and a copy`

### Task 7: Both gates use only searchable files

**Files:**
- Modify: `S/modules/subjects/domain.py`, `S/modules/subjects/__init__.py`, `S/modules/grounding/domain/{evidence,topics,questions}.py`, `S/modules/grounding/application/{evidence,topics,questions}.py`, `S/modules/grounding/adapters/{evidence,questions}.py`, `S/modules/grounding/ports.py`, `S/modules/runs/domain.py`, `S/container.py` (the `HeldFiles` entries, `CoreSubjectFacts.indexed`)
- Test: `tests/server/{test_topic_gate,test_question_gate,test_submit_tree,test_submit_questions,test_map_store,test_question_store,test_runs_domain,test_run_handlers,test_subject_commands}.py`, `tests/integration/{test_topic_map,test_questions}.py`

**Interfaces:**
- Consumes: `RagSearchRequest.leave_out`, `RagBatchSearchRequest.leave_out` (Task 2), `Material`'s properties (Task 1), the join conditions (Task 1).
- Produces in `subjects/domain.py`, exported by the package:

```python
@dataclass(frozen=True)
class Coverage:
    waiting: int
    failed: int

def coverage(now: Iterable[Material], before: Iterable[Material] | None = None) -> Coverage:
    """How many files a read left out. `before` is what was read before RAG was asked."""

def unread_cause(subject: str, status: str | None, changed: bool, error: str | None) -> str:
    """Why a found file that isn't searchable has no text to read, to follow the file's name."""
```

- Produces in `grounding/domain/evidence.py`: `FileState(sha256: str, present: bool, indexed: bool, cause: str | None)`, where `cause` is None for a searchable or absent file, and `usable(passage: Passage, files: Files) -> bool`: the file is present, indexed, and at the passage's revision.
- Produces `file_states(subject, materials) -> Files` in `grounding/application/evidence.py` and `read_files(conn, subject) -> Files` in `grounding/adapters/evidence.py`. Together they replace every place that builds that map.
- The port `HeldFiles`, both handlers' `held` argument and the reason `sources_outdated` of the topic gate go. `RagIndexer.indexed` stays: a run uses it.

**Behavior.**
- `coverage`: a file that isn't `available` or is `skipped` in `now` isn't counted, a `failed` one counts as failed, and any other counts as waiting unless it is searchable. With `before`, it must also have been searchable there at the same revision.
- `unread_cause`:

| File | Text |
| --- | --- |
| No outcome, `changed` | ``changed since it was indexed — connect its source if it is unplugged, then run `groundly index apd` `` |
| No outcome | ``isn't indexed yet — connect its source if it is unplugged, then run `groundly index apd` `` |
| `failed` | `couldn't be read: <error>` |
| `skipped` | `isn't read: <error>` |

- `evidence_state` still looks only at the revision and at whether the scan found the file. The evidence of a failed, lost or skipped file has no handle and no link, because `evidence_by_owner` works that out from the outcome. It reads "changed" when the revision is new, and otherwise as it was.
- **Topic gate.** Read the materials before the search and send every one that isn't searchable as `leave_out`. Read them again after it. `plan` judges the hits by the second read, and a hit that isn't `usable` counts for nothing, `nearest` included. A topic without a source is refused with `index_incomplete` when files are waiting, else with `below_relevance_cutoff`.
- **Question gate.** Read the materials before the lookup of handles and again after it. `outdated` refuses a passage that isn't `usable` with `sources_outdated`, naming the file and why: its cause; that it is no longer in the course's folders; or, for a searchable file at another revision than the passage, "changed during this check — search again and cite a passage from the new results". `settle` uses the same three texts. An unknown handle gives `index_incomplete` when files are waiting, else `unknown_passage`. The rule that a malformed handle is always `unknown_passage` stays. The second read's files are the search's `leave_out`.
- "Files are waiting" is one helper for both gates: a file waiting in either read, or `coverage(after, before).waiting` above 0. The gates never ask RAG what it holds.
- **Under the write lock,** `check_files` raises `MaterialChanged`, with today's text, for a passage that isn't `usable`: a map agent sends no citations, and step 15 of `groundly-map` quotes that text. `settle` refuses only the questions that cite one.
- `CoreSubjectFacts.indexed` is true when a file is searchable, so a map run is refused when none is.
- The text of `index_incomplete` says in both gates that some of the course's files are waiting to be indexed, and what to do.
- **Prompts** (`runs/domain.py`; `_ENDING` stays). `_MAP` gains, before its last sentence: "Files may still be waiting to be indexed, and this run can't index them. If submit_tree refuses topics with `index_incomplete`, leave those topics out, submit the rest, and tell the student which topics are missing. If no topic is left, stop and say so." `_WRITE_LEAF` and `_WRITE_BIG` gain, after `_SCOPED`: " If `submit_questions` refuses a question with `index_incomplete`, leave it out, submit the rest, and tell the student what is missing."

- [x] **Step 1: Write the failing tests**

`test_coverage_counts_each_state_once`, a table over `now` alone and over `before` and `now`: became indexed meanwhile (waiting), changed revision meanwhile (waiting), failed meanwhile (failed), skipped, deleted, new. `test_the_cause_of_each_state`.

In `test_submit_tree.py`: `test_files_that_are_not_searchable_are_named_to_the_search` (the fake records `leave_out`: waiting, failed, skipped and gone files, not the one on an unplugged source); `test_a_topic_whose_only_source_waits_is_index_incomplete`, also when the file finishes indexing during the search; `test_failed_files_alone_leave_the_topic_below_the_cutoff`; `test_a_file_changed_before_the_commit_stores_nothing`; `test_an_unplugged_source_is_accepted`. In `test_submit_questions.py`: `test_a_passage_of_a_changed_file_is_outdated_and_names_it`, and one of a file the scan couldn't read; `test_an_unknown_handle_with_files_waiting_is_index_incomplete` and without, `unknown_passage`, a failed file present; `test_only_questions_citing_the_changed_file_are_refused_at_the_commit`, once with the file waiting and once already indexed at its new revision, each with its own text. In `test_map_store.py` and `test_question_store.py`: evidence of a waiting, lost, failed and removed file reads as the spec's state table says. In `test_run_handlers.py`: `test_a_map_run_needs_a_searchable_file` (every file deleted, or every file waiting). `test_runs_domain.py` pins the new prompts whole.

Replace the tests that reached `index_incomplete` through `/indexed`, and the topic gate's `sources_outdated` cases. `test_a_material_that_changes_during_the_search_is_named` in `test_submit_tree.py` now gets `index_incomplete`, because the second read sees the change.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/server`, `tests/integration/test_topic_map.py`, `tests/integration/test_questions.py`, `tests/integration/test_run_scope.py`, `tests/integration/test_practice_tools.py` and `tests/architecture` and see them pass**

- [x] **Step 5: Commit**

`feat(grounding): accept passages of searchable files only`

### Task 8: Search, pages, headings and PDF links read only current files

**Files:**
- Modify: `S/modules/retrieval/application.py`, `S/modules/retrieval/ports.py`, `S/modules/retrieval/__init__.py`, `S/modules/subjects/application.py` (`OpenMaterialHandler`), `S/hosts/api.py` (`_STATUS` only), `S/hosts/mcp.py` (`_DOMAIN_ERRORS` only)
- Test: `tests/server/test_handlers.py`, `tests/server/test_headings.py`, `tests/integration/test_core_paths.py`, `tests/security/test_material_route.py`

**Interfaces:**
- Consumes: `leave_out` (Task 2), `unread_cause` (Task 7).
- Produces in `retrieval/ports.py`, exported by the package:

```python
class NotSearchable(RuntimeError):
    """A file of the course whose text can't be read now; the message says why."""
    def __init__(self, source: str, relative_path: str, cause: str) -> None: ...
```

  It isn't a subclass of `UnknownMaterial`, because the HTTP table takes the first class that matches and that one is a 404.

**Behavior.**
- **Search:** read the materials, send every one that isn't searchable as `leave_out`, ask RAG, read the materials again. Drop a hit whose file isn't searchable any more or whose revision differs from the row's, before its `explain` entry is added. `available` is whether its source is connected.
- **Page:** a file with no row, or that the last scan didn't find, is `UnknownMaterial`. One that isn't searchable is `NotSearchable` with `unread_cause`. Check both before RAG is asked and again after, also when RAG returned nothing. If the revision moved between the two reads, or a passage has another one, it is `NotSearchable` with the cause "changed". Past the last page of a searchable file the reply is an empty list.
- **Headings:** a path that holds no found file is `UnknownPath`, a source's own name included. A file is listed when it is searchable in the second read, at the revision its headings have. `not_indexed` names every other found file at or under the path that `omitted` doesn't name. When the first read shows no searchable file there, don't ask RAG, and name them all in `not_indexed`: after a first run that was cancelled early there may be no index to ask.
- **PDF:** `OpenMaterialHandler` refuses a file the last scan didn't find like an unknown one.
- `NotSearchable` is 409 over HTTP, and in `_DOMAIN_ERRORS`, which serves the tool and the resource.
- An index that doesn't exist yet, or needs rebuilding, is still refused by name, as today, by search and by both gates.
- The three `stale` fields stay in the contract until Task 9. Pass `False`.

- [x] **Step 1: Write the failing tests**

In `test_handlers.py`, with a fake RAG that runs a callback before it answers: `test_a_search_names_the_files_to_leave_out`; `test_a_hit_whose_file_changed_during_the_search_is_dropped`, with `explain` still aligned; `test_a_page_read_is_refused_with_its_cause` for a changed, a new, a failed and a skipped file, after which RAG wasn't asked; `test_a_page_read_is_refused_when_the_scan_moved_meanwhile`, with passages returned and with none; `test_a_deleted_files_page_is_unknown`; `test_past_the_last_page_is_empty`. In `test_headings.py`: `test_found_files_without_text_are_named`, a new one included; `test_a_path_whose_files_all_wait_never_asks_rag`; `test_headings_of_a_file_that_changed_meanwhile_are_not_returned`; `test_a_path_without_a_found_file_is_unknown`.

In `test_core_paths.py`: `test_a_refused_page_says_why_on_every_host` (409, the tool and the resource give the same text). The test that writes a wrong revision by SQL and expects `stale: true` now expects no hit. In `test_material_route.py`, `test_known_pdf_is_served_regardless_of_status_or_availability` becomes `test_a_pdf_is_served_while_the_last_scan_found_it`: waiting, failed and indexed are 200, a file not found is 404.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/server/test_handlers.py tests/server/test_headings.py tests/security/test_material_route.py -q`

- [x] **Step 3: Implement**

- [x] **Step 4: Run `tests/server`, `tests/integration/test_core_paths.py`, `tests/integration/test_topic_map.py`, `tests/security`, `tests/relay` and `tests/architecture` and see them pass**

- [x] **Step 5: Commit**

`feat(retrieval): read only files that match their last scan`

### Task 9: The counts, over HTTP and MCP

> **Gate: Phase 8d must be merged into `main`.** Stop here until it is, then take `main` in. Both phases changed `S/modules/subjects/{domain,application}.py`, `S/container.py`, `tests/server/fakes.py`, `tests/server/test_subject_commands.py`, `tests/integration/test_core_paths.py` and `tests/integration/test_topic_map.py`: keep both sides. Don't merge `apps/web/openapi.json`, `schema.d.ts` or `static/` by hand: take either side and regenerate them. If Paul decides not to wait for 8d, Tasks 9 and 12 need a new plan for the current page.

**Files:**
- Modify: `C/api.py`, `S/modules/retrieval/application.py`, `S/modules/subjects/application.py` (`_info`), `S/modules/subjects/domain.py` (`build_outline`), `S/hosts/mcp.py`, `apps/mcp/src/groundly_mcp/__init__.py`, `apps/cli/src/groundly_cli/app.py` (the `[stale]` mark), `W/lib/course/MaterialTab.svelte` (the `stale` label), `bench/topic_gate.py` (`_separate`), the generated files
- Test: `tests/integration/{test_core_paths,test_runs,test_run_scope,test_topic_map}.py`, `tests/relay/test_relay.py`, `tests/server/{test_handlers,test_headings,test_subject_commands}.py`, `tests/contracts/test_dtos.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`, `tests/e2e/test_acceptance.py`

**Interfaces:**
- Consumes: `coverage` (Task 7).
- Produces in `C/api.py`:

```python
class SearchResult(_Strict):
    ...
    waiting: int  # files whose text is not in this result yet
    failed: int   # files whose text could not be read

class CourseHits(_Strict):  # what the MCP tool `search` returns
    hits: list[SearchHit]
    waiting: int
    failed: int

class SubjectInfo(_Strict):
    ...
    waiting: int
    failed: int
```

- `stale` goes from `SearchHit`, `PageChunk` and `FileHeadings`, and `sources_outdated` from `RejectionReason`. `QuestionReason` keeps it.

**Behavior.**
- `SearchHandler` fills the counts from `coverage(after, before)`, and `_info` from `coverage(materials)`. In `_info`, `materials` counts the files the last scan found and `indexed` is true when one is searchable.
- `build_outline` leaves out files the last scan didn't find, and gives a file without an outcome the status `waiting`.
- The MCP tool `search` returns `CourseHits`. So does the relay's own copy of it, whose return type becomes `dict`: it stands in while Core is off, and a host keeps the description it listed first. For the same reason its docstring also says what `waiting` and `failed` count, and to tell the student when either isn't 0.
- Descriptions: `search` drops the sentence about `stale` and says that `waiting` and `failed` count files whose text is not in the results, and to tell the student when either isn't 0. `list_subjects` names the two counts. `outline` drops `stale` and the remark that new files can be missing from `not_indexed`, and says that `waiting` marks a file not indexed yet. The field descriptions in `C/api.py` that speak of older revisions change with them.

- [x] **Step 1: Write the failing tests**

`test_a_search_counts_the_files_it_left_out`, over HTTP and as a tool, with a file waiting and one failed; `test_a_file_that_finished_indexing_during_the_search_is_still_counted`; `test_the_course_list_counts_waiting_and_failed_files`; `test_a_course_whose_files_all_wait_is_not_indexed`; `test_the_outline_shows_waiting_files_and_drops_deleted_ones`; `test_no_contract_or_description_mentions_stale`: every field name in the OpenAPI document and every tool's description, input and output schema. In `test_relay.py`: `test_search_works_for_an_agent_that_listed_the_tools_before_groundly_started`: list the tools through the relay with Core off, check that `search`'s description names both counts, validate the later reply against the output schema of that listing, start Core, search.

Readers of the tool's reply move from `["result"]` to `["hits"]`, for `search` only: `get_page` stays a list. The literals that build `SearchResult`, `SubjectInfo` and `SearchHit` follow. A test for `sources_outdated` in the map skill changes in Task 10.

- [x] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/integration/test_core_paths.py tests/relay/test_relay.py tests/server/test_subject_commands.py -q`

- [x] **Step 3: Implement, regenerate the OpenAPI files and build the page**

- [x] **Step 4: Run `tests/server`, `tests/integration`, `tests/relay`, `tests/contracts`, `tests/client`, `tests/cli`, `tests/architecture` and `tests/browser` and see them pass**

- [x] **Step 5: Commit**

`feat: count the files a search leaves out`

### Task 10: The CLI, exports and skills say it

**Files:**
- Modify: `apps/cli/src/groundly_cli/app.py`, `C/api.py` (`ExportInfo`), `S/modules/sharing/domain.py` (`ExportSummary`, `SubjectStale`), `S/modules/sharing/application.py`, `C/skills/groundly-map/SKILL.md`, `C/skills/groundly-questions/SKILL.md`, the generated files
- Test: `tests/cli/test_cli.py`, `tests/cli/test_skill.py`, `tests/server/test_export.py`, `tests/integration/test_export_http.py`, `tests/client/test_client.py`, `tests/e2e/test_acceptance.py`

**Interfaces:**
- Consumes: `coverage`, `Material.searchable`, the counts on `SearchResult` and `SubjectInfo`.
- Produces: `waiting: int` and `failed: int` on `ExportSummary` and `ExportInfo`; in the CLI `_left_out(waiting: int, failed: int) -> str | None`, the one place that words the counts.

**Behavior.**
- `_left_out`: both counts give "12 files are waiting to be indexed and 1 failed.", waiting alone "1 file is waiting to be indexed.", failed alone "2 files failed to be indexed.", none None.
- `search`, after the hits and also after none: that sentence, then "Their text is not in these results. Run `groundly index apd`."
- `subjects`: "12 waiting" and "1 failed" at the end of the line, each only when it isn't 0.
- `export`, after the parts and before any question, also with `-y` (every bundle holds materials or the index, because the other parts rest on the index): that sentence, then "They are not in this bundle. Run `groundly index apd`."
- An export lists the searchable files. `SubjectStale` now means that the index lost files since the last scan: "the index no longer holds 3 files of apd — run `groundly index apd`: …", or "1 file". A file edited since the scan is still refused by today's check when `materials` is chosen.
- **`groundly-map`:** step 2 reads `waiting` and `failed` from `list_subjects`, tells the student the counts, and has the waiting files indexed before mapping. Step 4 drops the sentence about `stale`. In step 13, a topic marked `source_changed` may only be waiting for its file: have the waiting files indexed and look again before you reword or drop it. `index_incomplete` says that files are waiting: have the student connect any unplugged source and run `groundly index <subject>`, then submit the same tree. `sources_outdated` goes.
- **`groundly-questions`:** step 2 as above. The bullet about `stale` goes. `index_incomplete` as above, then call `topic` again. `sources_outdated` says to do what `detail` says: run `groundly index <subject>` only when it asks for that, and otherwise search or call `topic` again for a passage to cite. Both skills say to pass on the counts a `search` returns when either isn't 0. Neither gains the word "verified", and both keep the form of their "If the … tools are not available" sentence, because tests read them.

- [ ] **Step 1: Write the failing tests**

`test_the_counts_read_as_a_sentence`, a table of 0, 1 and 12 for both; `test_search_says_what_its_results_lack`, with hits and without; `test_subjects_shows_waiting_and_failed`; `test_export_says_what_the_bundle_lacks`, with a question and with `-y`; `test_no_command_mentions_stale` (the help of every command and the source of the CLI's messages). In `test_export.py`: `test_a_bundle_lists_only_searchable_files`; `test_a_passage_of_an_ignored_file_travels_with_the_map`; `test_an_index_that_lost_files_is_named`. In `test_skill.py`, both skills name `waiting` and `index_incomplete` and hold neither `stale` nor, in the map skill, `sources_outdated`. In the questions skill the entry for `sources_outdated` names `detail`.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/cli tests/server/test_export.py -q`

- [ ] **Step 3: Implement and regenerate the OpenAPI files**

- [ ] **Step 4: Run `tests/cli`, `tests/client`, `tests/contracts`, `tests/server`, `tests/integration/test_export_http.py`, `tests/integration/test_import_http.py`, `tests/architecture` and `tests/e2e` and see them pass**

- [ ] **Step 5: Commit**

`feat(cli): say which files a search or a bundle lacks`

### Task 11: Every state on every host

**Files:**
- Create: `tests/integration/test_current_files.py`
- Modify: product code only where one of these tests finds a defect

**Interfaces:**
- Consumes: the `core` fixture and helpers of `tests/conftest.py`, the relay helpers of `tests/relay/test_relay.py`, everything above.

**Behavior.** One course on real files, the real RAG app and the stub models, brought into each state by what a student would do (edit, delete, ignore, edit and then lock, unplug by renaming the folder, stop a run), never by writing rows. Locking alone changes neither size nor time, so the scan wouldn't open the file. A run is stopped by holding `HashEmbedder.encode`, as `tests/browser/test_jobs_panel.py` does, cancelling the job and letting go. The file held there is still indexed, because RAG looks for a stop only before each file. So every stopped run also has a changed file whose name sorts first, and the files under test come after it.

- [ ] **Step 1: Write the tests**

`test_each_state_reads_as_the_spec_says`, one case for each row of the spec's state table. Each case checks search, `get_page`, `outline` with and without the path, both counts, the cited topic's state, handle and link, and the PDF link. The lost case deletes `index.db` and stops a run after its scan. In the case of a type Groundly doesn't read, the student overwrites a cited `.txt` file with bytes that hold a NUL: `skipped`, not counted, its evidence "changed" without a handle or a link.

`test_a_stopped_run_never_serves_old_text`: a changed and a new file, the run cancelled after the scan. No search, page or heading returns the changed file's old marker, the next run indexes both with nothing changed on disk, and the topic that cites the changed file is `current` again. The same for a source that is unplugged after the scan and returns.

`test_a_rebuilt_index_counts_its_files_as_waiting`, those on an unplugged source too.

`test_an_ignored_file_is_gone_everywhere`: keep a PDF link and a citation, ignore the file, index. The link is a 404. No search, page, resource or heading returns its marker word over HTTP, `/mcp` or the relay, or through the CLI's client. A topic that cites it still shows the stored passage, as `removed` and without a link.

`test_every_refused_page_names_its_cause`: changed, new, failed and skipped, over HTTP (409), as a tool and as a resource, and an empty list past the last page of an indexed file.

- [ ] **Step 2: Run them**

`uv run --locked pytest tests/integration/test_current_files.py -q`. They cover finished work, so they may pass at once. For each defect they find, fix the cause in the module that owns it and say so in the note. For three of them, one per host, break the rule they check, see them fail, and put it back.

- [ ] **Step 3: Run `tests/integration`, `tests/security` and `tests/relay` and see them pass**

- [ ] **Step 4: Commit**

`test: check every file state on every host`

### Task 12: The page shows what is waiting

> **Gate: a real Create topic map run, with Paul.** It uses their Claude account, so stop and ask. Prepare it first, on macOS, in a temporary `GROUNDLY_HOME` on a free port:
> 1. Copy the models from `~/.cache/groundly-tests/models` to `<home>/models`, and ten files of `bench/reference/passc-materials` in the main checkout to a temporary folder. Start Groundly from this checkout and index the folder as `passc`.
> 2. Copy the other five files in, run `groundly index passc`, and cancel the job with `groundly jobs cancel <id>` as soon as it works on its first file. `groundly subjects` must show at least four waiting.
> 3. Give Paul the course's address and ask them to press Create topic map.
>
> Look for: the agent leaves out topics refused with `index_incomplete`, stores the rest, and its closing words name what is missing. The job shows one map stored. If it stops without a map, or rewords the same topics again and again, correct the prompt in `S/modules/runs/domain.py` and its test, and repeat the run. Stop the server afterwards.

**Files:**
- Create: `W/lib/course/waiting.ts`, `tests/browser/test_waiting_files.py`
- Modify: `W/lib/course/MaterialTab.svelte`, `W/lib/course/MapTab.svelte`, `W/lib/course/failed.ts`, the committed build

**Interfaces:**
- Consumes from 8d: `MaterialTab` with the search, the Files heading and the tree; `MapTab` with Create topic map; `failedFiles(outline, jobs, details)` in `failed.ts`; `open_tab(page, name)` in `tests/browser/course.py`. From Task 9: `waiting` and `failed` on `SearchResult` and `SubjectInfo`.
- Produces in `waiting.ts`: `leftOut(waiting: number, failed: number): string | null`, the same sentences as the CLI's `_left_out`.

**Behavior.**
- **Material,** above the results and also above "no hits": `leftOut`, then "Their text is not in these results. Read the folder again to include them." By the Files heading, when the course has waiting files: "12 waiting to be indexed". The tree prints `waiting` as it prints every status. The number of failed files isn't repeated at the heading, because 8d lists them.
- **Map,** beside Create topic map, when files wait: "12 files are waiting to be indexed. Topics found only in them will be missing. Read the folder again on Material first to include them.", with "Material" as a link to that tab, and "1 file is waiting …, found only in it …" for one. The button stays usable.
- `failedFiles` leaves out a file that the outline's tree shows with another status than `failed`. A file the tree doesn't show stays, because a new file that can't be read has no row.
- The notes are plain text, without the role `status` or `alert`. The counts are read again when a job ends or the window gets focus, as the queries behind them already are.

- [ ] **Step 1: Write the failing tests**

With a run stopped as in `tests/browser/test_jobs_panel.py`, where the file held at the embedder is still indexed, so another changed file must sort before the ones under test: `test_the_results_say_which_files_they_lack`, with hits and without; `test_material_counts_and_marks_waiting_files`; `test_the_map_tab_says_what_a_first_map_would_miss`, and Create topic map can still be pressed; `test_the_notes_go_after_a_complete_run`, without a reload; `test_a_replaced_file_reads_as_waiting_and_not_as_failed`: a file fails, is replaced, and the run is stopped after its scan; `test_the_page_never_says_stale`, over the text of each tab.

- [ ] **Step 2: Run them and watch them fail**

`uv run --locked pytest tests/browser/test_waiting_files.py -q`

- [ ] **Step 3: Implement and build**

- [ ] **Step 4: Run `tests/browser`, `tests/integration/test_page.py` and `tests/architecture` and see them pass**

- [ ] **Step 5: Commit**

`feat(web): show which files are waiting`

### Task 13: Measurements, documents and the whole suite

**Files:**
- Create: `bench/acceptance/current_files.py`
- Modify: `README.md`, `docs/v2/parity.md`, `docs/v2/architecture-map.md`, `docs/v2/baseline.md`, the spec's "What was checked first" if a measurement contradicts it

**Behavior.**
- **Preparation.** `cp -Rc` the main checkout's `bench/reference` to this worktree's `bench/reference`. It must be a real folder: a linked source's folder must resolve to itself. Git ignores it. Never commit it or anything from `bench/results`. Run the measurements when nothing else is using the machine, one after the other. A measurement that misses its bound is reported with its numbers, and no bound changes.
- **Same passages, same order (criterion 23).** `current_files.py record --out FILE --url URL` sends the 50 queries of `bench/retrieval/queries/apd.json` to a running server with plain `httpx`, `k=8`, as `search` ships, and stores each query's handles and scores in order. `compare --base FILE --url URL` does the same and exits 1 at the first difference in the handles or their order. The base is `main` before this phase: `git archive d89539b5` into the scratch folder, with its own `uv sync --locked`. Start it on a temporary home with the cached models, index `bench/reference/apd-materials`, record, and stop it. Then start this checkout **on the same home**, which also upgrades a real `subject.db`, and compare. Nothing is indexed again in between.
- **Time with files left out.** `current_files.py timing --home HOME` makes a second subject from the same folder, stops the server, deletes the outcomes of 100 of its indexed files from its `subject.db`, starts the server again and checks that the subject list says 100 waiting. It then sends the 50 queries to both subjects in alternating rounds, five rounds after one that isn't counted, and prints both medians. The one with files left out is at most 10% slower.
- **Gates (criterion 15).** `uv run --locked python -m bench.topic_gate` and `-m bench.question_gate` exit 0, with the counts of 17 December: topics 79 of 80 and 47 of 47, foreign maps refused with 77 and 46 topics, real questions 78 of 80, new questions 20 of 20, wrong citations 8 of 350 accepted.
- **Documents.** The README gains "Keeping files out of a course": where `.groundly/ignore` goes, that its syntax is `.gitignore`'s with one example, what "waiting" means and what to run, that ignoring a file doesn't remove passages the map or questions already cite, and that with `--copy` the rules belong in the original folder, because each copy replaces them. In `architecture-map.md` §9 and §10: `index_outcomes`, and searchable, waiting and failed in place of the `stale` flag. In `parity.md`: `search` becomes `redesigned` with "5b1 spec: an object with `hits`, `waiting` and `failed`"; the rows of `list_subjects`, `get_page`, `outline`, `groundly index`, `groundly search`, `groundly list`, `/` and `/s/{subject}` gain 5b1's decision and tests where it changed them. `baseline.md` gains the two medians.

- [ ] **Step 1: Write `current_files.py`, and run the comparison and the timing**

- [ ] **Step 2: Run both gate benches and compare their counts with those above**

- [ ] **Step 3: Update the documents, and check that `git grep -n -i stale -- apps packages docs/v2 bench ':!apps/server/src/groundly_server/static'` finds only the meanings the constraints keep, words with another sense (a leftover copy, a timer, a file the index lost), and history: the two dated reviews and the v1 test name in `parity.md`**

- [ ] **Step 4: Run the whole suite and every check listed in `AGENTS.md`, `git diff --check`, and confirm that regenerating the OpenAPI files, the types and the build changes nothing**

- [ ] **Step 5: Commit**

`docs(5b1): record the measurements and explain ignore rules`

Put the numbers of Steps 1 and 2 in the task's note, for the PR.
