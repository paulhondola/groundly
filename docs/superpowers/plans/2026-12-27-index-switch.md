# `index-switch` — Keep several indexes and switch the active one Implementation Plan

Run with `/deliver`.

**Goal:** A course can hold several indexes side by side. The student switches between them, and deletes one, from the terminal or, for the switch, on Material. The map, questions, tests and citations stay as they are.

**Architecture:** The tables already allow several indexes, so nothing in a schema changes. The refusal of a second index goes. The `subjects` module gets two commands: a switch, which first has grounding look up the citations in the new index, and a deletion in three steps that can be repeated. Every read that asks RAG and both gates notice an index that was deleted meanwhile, through one shared rule.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Mediary, Dishka, SQLAlchemy Core, SQLite, Typer, pytest, SvelteKit, Svelte 5, TanStack Query, Playwright for Python. No new dependency.

**Spec:** [Several indexes design](../specs/2026-12-22-v2-phase-5b2-several-indexes-design.md), the parts marked `index-switch` · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `index-switch`, [#108](https://github.com/paulhondola/groundly/issues/108)

**Takes over:** [#139](https://github.com/paulhondola/groundly/issues/139), the sidebar line about files that aren't read yet

**Shared code:** `services/rag/src/groundly_rag/app.py` `create_app`, `tests/integration/test_index_presets.py`, section 7 of the architecture spec and `docs/v2/architecture-map.md` with `granite-engine`; `index-switch` lands second

**Approved runs:** Task 12: Write questions, at most 2 runs

**Paul's part:** item 23, whether the choice of index on Material reads well and makes clear what a switch does. It is a judgment, made on the finished PR, and no task waits for it.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec first. "Item N" is an acceptance item of the spec.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. No task adds a dependency.
- Never open, read or write `~/.groundly`, and never stop a Groundly server or any process you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- Course material is private. Counts, times and settings may go in commits, notes and documents. Passages, file names, queries and topic titles may not. Never commit `bench/reference/` or `bench/results/`.
- No schema changes: `subject.db`, `index.db` and `jobs.db` keep their versions.
- Nothing of item 66: `groundly indexes <course>` doesn't list the presets that could still be built. The refusal of an unknown `--index` lists them, as today.
- MCP tools and their inputs don't change, none takes an index, and `list_subjects` tells agents nothing about indexes.
- No file outside RAG and tests names a third chunker's preset. Outside RAG, tests and the examples in help and `README.md`, no code depends on the name `fixed`.
- No text, file name, path or index name goes into a log line or a span.
- A change to a public DTO or route also runs `uv run --locked python -m tooling.export_openapi` and `(cd apps/ui && pnpm run gen:api)`, and commits what they change.
- A change under `apps/ui` also runs `(cd apps/ui && pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check && pnpm run build)` and commits the build in `apps/server/src/groundly_server/static`. If `node_modules` is missing, run `(cd apps/ui && pnpm install --frozen-lockfile)` first. Never merge the build by hand: regenerate it.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests come from reading the code: if another one fails because it asserts what the spec replaces, change it too and say so in the task's note.
- Each task ends green on the tests its run step names, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the new tests with `--continue-on-collection-errors` and saw them fail for the stated reason. A new test that describes what today's code already does passes at once: break the line it guards, see it fail, restore the line, and name it in the note.

## Review Focus

1. A course replaced by an import, or removed and made again, between a switch's lookup and its write is never switched (Task 4).
2. RAG answers the first lookup of a switch and then stops. The switch still happens after that one failure, not after one failure per file (Task 4).
3. A deletion stops after its first step while a gate check is under way. The gate stores nothing and reports the deletion, not a changed file or an ordinary rejection (Task 6).
4. The student chooses a second index while the first switch is still under way, or a refusal arrives after the page noticed another switch. The control always ends on the index that is active (Task 9).
5. The active index holds no outcome, because the course was imported without its files. It isn't mistaken for a deleted one, also after a switch, and its map stays usable (Tasks 1 and 6).

## File map

`S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.

| Path | Holds |
| --- | --- |
| `S/infra/subject_db.py` | `index_lost`, `clear_index`: the rule for a deleted index, and dropping what belongs to one |
| `S/infra/workers.py`, `S/infra/rag.py` | `IndexRefused`; `drop_index` |
| `S/modules/subjects/{domain,ports,application,__init__}.py`, `adapters/sql.py` | The switch, the deletion, `reread`, `index_kept` and their errors |
| `S/modules/jobs/{domain,application,__init__}.py` | Which index a request takes, and the refusal beside a queued job |
| `S/modules/indexing/{application,ports}.py` | A run beside another index, and its cleanup |
| `S/modules/grounding/application/{citations,questions,topics}.py`, `adapters/{questions,topics}.py` | The lookup before a switch; both gates when their index is deleted |
| `S/modules/retrieval/{application,ports}.py` | Search, page and headings when their index is deleted |
| `S/hosts/{api,mcp}.py`, `S/container.py` | Two routes, a job's index, status codes, wiring |
| `R/app.py`, `C/rag.py`, `C/api.py` | The route that deletes one index; `JobInfo.index` |
| `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py` | `use_index`, `delete_index`; the group `groundly indexes`, the closing lines |
| `apps/ui/src/lib/subjects/queries.ts`, `apps/ui/src/lib/course/MaterialTab.svelte`, `apps/ui/src/lib/courses/line.ts`, `JobsPanel.svelte`, the course's `+page.svelte` | The choice of index, the search asked again, the sidebar line, job lines |

## Where each Must item is proven

| Item | Task | Item | Task |
| --- | --- | --- | --- |
| 1 | 10, 12 | 54 | 10 |
| 4 | 1, 2, 4, 5, 10 | 55 | 4, 10 |
| 5 | 6, 10 | 56 | 6, 10 |
| 10 | 10 | 57 | 10 |
| 21 | 9 | 58 | 10 |
| 48 | 3, 10 | 59 | 8 |
| 49 | 3 | 60 | 9 |
| 50 | 3, 9 | 61 | 7, 8, 9 |
| 51 | 2, 4 | 62 | 8 |
| 52 | 1, 6 | 63 | 7, 9 |
| 53 | 1, 3, 10 | 64 | 12 |

---

### Task 1: Store several indexes

Items 4, 52 and 53, the part in `subject.db`.

**Files:**
- Modify: `S/infra/subject_db.py`, `S/modules/subjects/{domain,ports,application,__init__}.py`, `S/modules/subjects/adapters/sql.py`, `tests/server/fakes.py`
- Test: `tests/server/{test_subject_db,test_subjects_store,test_subject_catalog}.py`

**Interfaces:**
- Consumes: `indexes_table`, `index_outcomes_table`, `evidence_handles_table`, `_read`, `run_unit_of_work`.
- Produces, in `S/infra/subject_db.py`:

```python
def index_lost(conn: Connection, index: str) -> bool:
    """`index` isn't active and holds no outcome: it was deleted, a deletion of it has begun, or it
    never held anything. Only a reader that got something from it before can tell which."""
    columns, outcomes = indexes_table.c, index_outcomes_table.c
    active = select(columns.name).where(columns.name == index, columns.active)
    held = select(outcomes.material_id).where(outcomes.representation == index)
    return not conn.scalar(select(or_(active.exists(), held.exists())))


def clear_index(conn: Connection, index: str) -> None:
    """Drops what every module stored for `index`. Its row stays."""
```

- Produces, in `subjects/domain.py`: `CourseFiles` gets a last field `recorded: bool = False`, "the index had a row when this was read", and these errors:

```python
class IndexNotFound(LookupError):
    def __init__(self, subject: str, index: str, present: list[str]) -> None:
        has = f" — it has {', '.join(f'`{name}`' for name in present)}" if present else ""
        super().__init__(f"{subject} has no index `{index}`{has}")


class NothingSearchable(RuntimeError):
    def __init__(self, subject: str, index: str) -> None:
        super().__init__(
            f"the index `{index}` of {subject} has no file that can be searched — run "
            f"`groundly index {subject} --index {index}`"
        )


class IndexIsActive(RuntimeError):
    def __init__(self, title: str) -> None:
        super().__init__(f"{title} is active — switch to another index first")


class IndexChanged(RuntimeError):
    def __init__(self, subject: str) -> None:
        super().__init__(f"the index of {subject} changed meanwhile — try again")
```

- Produces, on `SubjectStore` and `SqlSubjectStore`:

```python
async def reread(self, subject: str, course: CourseFiles) -> list[Material]:
    """`materials` of the course's index, in one transaction with the check that it is still
    there. Raises IndexChanged when its row was there and is gone, or when it had an outcome and is
    `index_lost` now, which means that its deletion has begun. A plain switch never raises it."""

async def switch(self, subject: str, index: str) -> tuple[CourseIndex, list[Material]]:
    """One transaction: `index` becomes the active one. Raises IndexNotFound or NothingSearchable."""

async def begin_delete(self, subject: str, index: str) -> None:
    """One transaction: drops the outcomes and handles of `index`, so nothing can switch to it.
    Raises IndexNotFound or IndexIsActive. Repeating it is harmless."""

async def finish_delete(self, subject: str, index: str) -> None:
    """Removes the row of an index that isn't active."""

async def drop_removed(self, subject: str, removed: Collection[tuple[str, str]]) -> None:
    """One transaction: deletes the `indexed` outcomes of these (source, relative path) in every
    index."""
```

  `SubjectCatalog` passes `reread` and `drop_removed` through, and gets `async def records(self, subject: str, index: str) -> bool`, true when the course has a row for that index. All five and `records` also go into `InMemorySubjectStore` of `tests/server/fakes.py` as far as its users need them: it needs `reread` and `drop_removed`, where `reread` returns `materials`.

- [x] **Step 1: Write the failing tests.** In `test_subjects_store.py`, on a real `subject.db`:
  - `test_a_switch_leaves_one_active_index`: `default` active and `by-line` built; after `switch` only `by-line` is active and `course()` reads its files; switching back gives the first `course()` again, equal in every field.
  - `test_a_switch_is_refused_and_changes_nothing`, for a missing index (the message names the present ones), one with only failed files, one with only an outcome of an earlier revision, and one whose deletion has begun.
  - `test_a_deletion_can_stop_after_any_step`: after `begin_delete` the index is listed, holds nothing searchable and no handle of it is left, and `switch` raises `NothingSearchable`; `begin_delete` and `finish_delete` again remove the row; the other index's outcomes and handles, `evidence` and `evidence_confirmations` are equal to before.
  - `test_the_active_index_is_never_deleted`: `begin_delete` raises `IndexIsActive` with the title, and `finish_delete` leaves the row.
  - `test_removed_files_lose_their_outcome_in_every_index`: two indexes hold two files; `drop_removed` of one leaves the other file's outcomes and a `failed` outcome of the removed one. When the file is available again at the same revision it is waiting in both.
  - `test_reread_tells_a_deletion_from_a_switch`: with `course` read while `default` was active: after a switch `reread` returns its files; after `begin_delete` and after `finish_delete` it raises `IndexChanged`. For an active index without any outcome, as after an import without files, it returns the files, also after a switch to another index. For a course that never had an index it returns them too. For a subject without a `subject.db` it returns `[]`.
- [x] **Step 2: Watch them fail,** because the methods don't exist.
- [x] **Step 3: Implement.** `course()` sets `recorded` in its own transaction. Whether the index had an outcome is read from `course.materials`: a status, or `changed`. `switch` and `begin_delete` run `conn.exec_driver_sql("BEGIN IMMEDIATE")` before they read. The switch sets the active row to false first and then the new one to true, because the partial unique index allows only one:

```python
def work(check) -> tuple[CourseIndex, list[Material]]:
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        row = _index_row(conn, subject, index)  # raises IndexNotFound
        materials = _read(conn, index)
        if not any(m.searchable for m in materials):
            raise NothingSearchable(subject, index)
        conn.execute(update(indexes_table).where(columns.active).values(active=False))
        conn.execute(update(indexes_table).where(columns.name == index).values(active=True))
        check()
        return CourseIndex(row.name, row.title, True), materials
```

  A subject without a `subject.db` raises `IndexNotFound` with no present names, and no file is created. Change `activate`'s docstring: "An active index is never changed here: only a switch does that."
- [x] **Step 4: Run** `uv run --locked pytest tests/server/test_subject_db.py tests/server/test_subjects_store.py tests/server/test_subject_catalog.py tests/architecture/test_storage_ownership.py`. All pass.
- [x] **Step 5: Commit** `feat: store which of several indexes is active`.

---

### Task 2: Delete one index in RAG

Items 4 and 51, the part in RAG.

**Files:**
- Modify: `R/app.py`, `C/rag.py`, `S/infra/workers.py`, `S/infra/rag.py`
- Test: `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Consumes: `_index_path`, `_reserve_maintenance`, `is_link`, `RagDropResponse`, `SubjectBeingIndexed`.
- Produces: `POST /subjects/{subject}/representations/{representation}/drop` on RAG, answering `RagIndexDropResponse(subject: str, representation: str)`, a new model beside `RagDropResponse` in `C/rag.py`. `HttpRag.drop_index(subject: str, index: str) -> None`. In `S/infra/workers.py`:

```python
class IndexRefused(RagFailed):
    """The RAG service can't open this index: a newer Groundly wrote it, or it isn't the one its
    folder names."""
```

- [x] **Step 1: Write the failing tests.**
  - `tests/rag/test_app.py`, with the existing helpers `_two_indexes`, `_two_index_app`, `_index_folder` and `_held`: `test_one_index_is_deleted_alone` (the folder is gone, the other index answers a search with the same hits, and the extraction cache is unchanged); `test_deleting_a_missing_index_succeeds`; `test_an_index_that_cannot_be_searched_is_deleted` for an outdated one, one of a newer schema and one with a foreign manifest; `test_deleting_an_index_is_refused_while_the_course_is_indexed` (409 with the text of `SubjectBeingIndexed`); `test_deleting_an_index_follows_no_link`, with a link at `representations` and at the index's own folder, whose target keeps its files; an invalid name is a 422.
  - `tests/contracts/test_http_rag.py`: `drop_index` maps that 409 to `SubjectBeingIndexed`, another refusal to `RagFailed` with its cause, and refuses a reply that names another index. `find_citations` raises `IndexRefused` on a 409, with RAG's cause as its message, and `IndexNotBuilt` on a 404, also for a request without citations.
- [x] **Step 2: Watch them fail.**
- [x] **Step 3: Implement.** The route runs in the thread pool as `/subjects/{subject}/drop` does:

```python
def _drop_index(subject: str, representation: str) -> RagIndexDropResponse:
    with _reserve_maintenance([subject], "removing an index"):
        folder = _index_path(home, subject, representation).parent  # refuses names and links
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass  # an earlier deletion got this far
        except OSError as exc:
            raise HTTPException(500, f"could not delete an index of {subject} — {exc}") from exc
    return RagIndexDropResponse(subject=subject, representation=representation)
```

  `rmtree` raises `FileNotFoundError` for the folder itself only when nothing else deletes in it, which the reservation ensures. The timeout of `drop_index` is 60 s, as for `drop`.
- [x] **Step 4: Run** `uv run --locked pytest tests/rag/test_app.py tests/contracts/test_http_rag.py`. All pass.
- [x] **Step 5: Commit** `feat: delete one index of a course in RAG`.

---

### Task 3: Build a second index beside the active one

Items 48, 49, 50 and 53.

**Files:**
- Modify: `S/modules/jobs/{domain,application,__init__}.py`, `S/modules/indexing/{application,ports}.py`, `S/hosts/api.py`
- Test: `tests/server/{test_job_runner,test_scan}.py`, `tests/integration/test_index_presets.py`

**Interfaces:**
- Consumes: `SubjectCatalog.records` and `drop_removed` from Task 1.
- Produces: `SecondIndexUnsupported` is gone, from the code, `jobs.__all__` and `_STATUS`. In its place, with status 409:

```python
class OtherIndexQueued(RuntimeError):
    def __init__(self, job_id: int, subject: str, index: str, retry_of: int | None = None) -> None:
        then = "try again" if retry_of is None else f"retry job {retry_of}"
        super().__init__(
            f"job {job_id} is already queued for the index `{index}` of {subject} — {then} once "
            "it finishes"
        )
```

  `JobRunner.queued_index(subject: str) -> tuple[int, str] | None` gives the queued index job's id and index. `choose_index(runner, subjects, subject, asked, retry_of=None)` keeps its other parameters.

- [x] **Step 1: Write the failing tests** in `test_job_runner.py`. They replace `test_another_index_is_refused`, `test_another_index_is_refused_beside_a_working_run`, `test_two_first_requests_at_once_leave_one_index` and `test_no_order_of_requests_leaves_two_indexes`, with the constant `SECOND`:
  - `test_another_index_is_queued_beside_a_working_job`, for a request and a retry, while a job for `by-line` is running and cancelling, while `by-line` is active, and beside a working agent run: the new job names `default`.
  - `test_another_index_is_refused_while_one_is_queued`, for `--index`, for a plain request on a course whose active index is another one ("Read the folder again" after a switch) and for a retry: the message names the queued job and its index, a retry's says to retry the old job once it finishes, and nothing is linked, copied or queued.
  - `test_a_retry_beside_a_queued_job_of_its_index_is_refused_as_before`: `RetryRefused`.
  - `test_a_plain_request_takes_the_queued_index_before_the_running_one`: no index is active, `by-line` is running and `default` is queued; the request joins the queued one.
  - `test_two_first_requests_at_once_queue_one_index`: exactly one raises `OtherIndexQueued`, one job, one linked folder.
  - `test_no_order_of_requests_changes_the_active_index`, over the same four orders: once an index is active it stays the only active one, every job keeps the index it was requested with, a joined job never changes its index, and a refusal changes nothing.
- [x] **Step 2: Write the failing tests** in `test_scan.py`, with the fakes and with the real store where outcomes matter:
  - `test_a_run_of_one_index_leaves_the_other_waiting`: a file is edited and `default` is run. `by-line` keeps its outcome of the old revision, so the file counts as waiting there and no outcome of `by-line` was written.
  - `test_a_second_build_never_changes_the_active_index`, for a run that succeeds, fails and is cancelled, also when the active one has nothing searchable.
  - `test_a_cancel_during_the_scan_of_a_recorded_second_index_records_it`: `by-line` is recorded and not active. Cancelled during its scan, the run records what it found. For an index the course has no row for, it records nothing, as today.
  - `test_the_cleanup_drops_outcomes_before_passages`: the fake RAG notes, when `prune_cache` is called, that no index has an `indexed` outcome of the removed file any more. When `prune_cache` fails, the outcomes stay dropped.
- [x] **Step 3: Watch them fail.**
- [x] **Step 4: Implement.**
  - `pending_index` looks at the queued job first. It reads `self._current` only after the queued job was read, because a job can start in between:

```python
if (queued := await self.queued_index(subject)) is not None:
    return queued[1]
current = self._current
if (
    current is not None
    and current.kind == "index"
    and current.subject.casefold() == subject.casefold()
    and current.state in _ACTIVE
):
    return index_of(current)
return None
```

  - `choose_index` keeps its order of reads and its comment on it:

```python
pending = await runner.pending_index(subject)
recorded = await subjects.course_index(subject)
active = recorded.name if recorded is not None and recorded.active else None
index = asked or active or pending or (recorded.name if recorded else DEFAULT_INDEX)
queued = await runner.queued_index(subject)
if queued is not None and queued[1] != index:
    raise OtherIndexQueued(queued[0], subject, index=queued[1], retry_of=retry_of)
return index
```

    The retry passes `cmd.job_id`. The comment in `_enqueue` about the index stays true: a queued job for another index is refused here, under the same admission.
  - In `SourceIndexer.run`, `chosen_before = await self._catalog.records(subject, index)`. `SourceCatalog` gets `records` and `drop_removed` in place of `course_index`, which nothing else in the module uses.
  - After `_reconciliation_targets`, before `prune_cache`: `await self._catalog.drop_removed(subject, [(f.source, f.relative_path) for f in removed])`. The comment says why it comes first: a cleanup that fails afterwards leaves the file waiting, never searchable without its text.
- [x] **Step 5: Adapt the pinned tests** in `tests/integration/test_index_presets.py` that assert one index after any order: `test_imports_between_requests_leave_one_index`, `test_a_first_job_cancelled_before_a_file_leaves_the_choice_open` and `test_a_cancel_during_another_indexs_scan_keeps_the_recorded_one`. Change only the assertions that expect the old refusal.
- [x] **Step 6: Run** `uv run --locked pytest tests/server/test_job_runner.py tests/server/test_scan.py tests/integration/test_index_presets.py tests/integration/test_current_files.py tests/integration/test_jobs_http.py`. All pass, and `grep -rn "SecondIndexUnsupported" apps packages tests` finds nothing.
- [x] **Step 7: Commit** `feat: build a second index beside the active one`.

---

### Task 4: Switch the active index

Items 4, 5, 51 and 55, the parts in Core.

**Files:**
- Modify: `S/modules/subjects/{domain,ports,application,__init__}.py`, `S/modules/grounding/application/citations.py`, `S/container.py`
- Test: `tests/server/{test_subject_commands,test_citation_lookup,test_citation_store}.py`

**Interfaces:**
- Consumes: `SubjectStore.switch` and the errors from Task 1, `IndexRefused` from Task 2, `JobRunner.refuse_busy(subject, "index")`, which refuses beside a queued or running import and lets every other job of the same course name pass.
- Produces, in `subjects/application.py`: `SwitchIndex(subject: str, index: str)`, a `Command[IndexInfo]`, with its handler, and `_index_info(index: CourseIndex, materials: list[Material]) -> IndexInfo`, which `ListIndexesHandler` uses too. In `subjects/ports.py`: `ActiveJobs` gets `async def refuse_busy(self, subject: str, kind: str) -> None`, and:

```python
class SwitchLookup(Protocol):
    async def before_switch(self, subject: str, index: str, file: RagIndexedFile) -> None:
        """Looks up the citations without a handle that counts in `index`, one of whose searchable
        files is `file`. Raises IndexNotBuilt or IndexRefused when RAG can't search the index, and
        nothing else."""
        ...
```

  In `subjects/domain.py`:

```python
class IndexNotSearchable(RuntimeError):
    """RAG can't search the index. `cause` is what it named, when building alone can't help."""

    def __init__(self, subject: str, index: str, cause: str | None, active: bool) -> None:
        build = f"`groundly index {subject} --index {index}`"
        if cause is None:
            then = f"build it again with {build}"
        elif active:  # it can't be deleted
            then = cause
        else:
            then = (
                f"{cause}. To build it again, run `groundly indexes delete {subject} {index}` "
                f"and then {build}"
            )
        super().__init__(f"the index `{index}` of {subject} can't be searched — {then}")
```

- [x] **Step 1: Write the failing tests.**
  - `test_subject_commands.py`, with a real store and a recording lookup: `test_a_switch_asks_rag_also_without_citations` (one call, with a searchable file of the new index at its revision); `test_a_switch_works_beside_an_index_job_and_an_agent_run`; `test_a_switch_is_refused_beside_an_import`, one queued before the lookup, so that RAG isn't asked, and one queued during it, so that the check under the admission refuses, both naming the job; `test_an_index_rag_cannot_search_is_not_switched_to`, for `IndexNotBuilt` and `IndexRefused`, naming the command; `test_a_course_replaced_during_the_lookup_is_not_switched` (`IndexChanged`), and one removed during it, before a later file is looked up (`SubjectNotFound`, and the course's folder isn't made again); `test_an_index_deleted_during_the_lookup_is_not_switched_to`; `test_switching_to_the_active_index_is_checked_too`: it succeeds without a change, and is refused when that index has no searchable file or RAG can't search it, without advice to delete it; `test_a_switch_keeps_to_the_course_it_was_asked_for`, with a manifest edited to hold another course's name; the reply counts the files that wait.
  - `test_citation_lookup.py`: `test_a_switch_goes_on_when_the_lookup_fails`: for `RagUnavailable`, `RagFailed` and an unexpected error, at the probe and at the second file, `before_switch` returns, asks nothing more and logs the type only. `IndexNotBuilt` and `IndexRefused` are raised from the probe and from a later file.
  - `test_citation_store.py`: `test_two_lookups_at_once_agree`: one lookup for each of two indexes reads the same changed citation, and they answer with different pages. The first to store sets the page. The second changes neither the page nor stores a handle from its own page. With equal pages both handles are stored, each under its index.
- [x] **Step 2: Watch them fail.**
- [x] **Step 3: Implement.** The handler:

```python
async def handle(self, cmd: SwitchIndex) -> IndexInfo:
    """RAG is asked before the admission, because starting it takes long. What it was asked
    about is checked again under the admission, which a removal, an import's placing, an export's
    reading and a deletion hold too."""
    manifest = await asyncio.to_thread(_manifest, self._registry, cmd.subject)
    subject = own_spelling(cmd.subject, manifest.name)
    await self._jobs.refuse_busy(subject, "index")
    listed = {i.name: (i, files) for i, files in await self._store.indexes(subject)}
    if cmd.index not in listed:
        raise IndexNotFound(subject, cmd.index, sorted(listed))
    index, materials = listed[cmd.index]
    file = next((m for m in materials if m.searchable), None)
    if file is None:
        raise NothingSearchable(subject, index.name)
    asked = RagIndexedFile(
        source=file.source, relative_path=file.relative_path, sha256=file.sha256
    )
    try:
        await self._lookup.before_switch(subject, index.name, asked)
    except IndexNotBuilt as exc:
        raise IndexNotSearchable(subject, index.name, None, index.active) from exc
    except IndexRefused as exc:
        raise IndexNotSearchable(subject, index.name, str(exc), index.active) from exc
    async with self._jobs.admission(subject):
        await self._jobs.refuse_busy(subject, "index")
        now = await asyncio.to_thread(_manifest, self._registry, subject)
        if now.created_at != manifest.created_at:
            raise IndexChanged(subject)
        return _index_info(*await self._store.switch(subject, index.name))
```

  `CitationLookup.before_switch` sends a `RagCitationsRequest` for `file` with an empty list of citations first, and then runs `_look_up` for each of `store.files(subject, index)`. Any other failure ends it with a warning, as in `revalidate`: the first one, because each further file could take RAG's whole 60 s to fail again. The command an `IndexNotSearchable` names is itself refused when the index's preset is no longer offered. That is accepted: its refusal names the offered ones. Never use RAG's `/indexed` as the probe: it refuses a preset that is no longer offered and answers an empty list for outdated settings, and both must stay switchable.

  In `container.py`, `citation_lookup` also provides `SwitchLookup`, and `_register` registers the command. `IndexChanged`, `IndexNotFound`, `IndexNotSearchable`, `IndexIsActive`, `NothingSearchable` and `SwitchIndex` go into `subjects.__all__`.
- [x] **Step 4: Run** `uv run --locked pytest tests/server/test_subject_commands.py tests/server/test_citation_lookup.py tests/server/test_citation_store.py tests/server/test_handlers.py tests/architecture/test_import_contracts.py tests/architecture/test_module_api.py tests/architecture/test_core_imports.py tests/architecture/test_storage_ownership.py`. All pass.
- [x] **Step 5: Commit** `feat: switch a course to another of its indexes`.

---

### Task 5: Delete an index

Item 4, the deletion.

**Files:**
- Modify: `S/modules/subjects/{ports,application,__init__}.py`, `S/container.py`
- Test: `tests/server/test_subject_commands.py`

**Interfaces:**
- Consumes: `begin_delete`, `finish_delete` from Task 1, `HttpRag.drop_index` from Task 2.
- Produces: `DeleteIndex(subject: str, index: str)`, a `Command[IndexList]` that returns the indexes that are left, with its handler. `RagAdmin` gets `async def drop_index(self, subject: str, index: str) -> None`.

- [x] **Step 1: Write the failing tests:** `test_deleting_an_index_goes_through_three_steps` (a recording RAG sees an index without outcomes whose row is still there); `test_a_failed_deletion_is_finished_by_repeating_it`, for RAG failing, for RAG being unreachable, and for the row's step failing; `test_an_index_is_not_deleted_beside_a_job`, for an index job, an import and an agent run, queued and working, with nothing changed and the job named; `test_the_active_index_is_not_deleted`; `test_a_deletion_keeps_to_the_course_it_was_asked_for`, with a manifest edited to hold another course's name, whose index stays; `test_no_job_starts_during_a_deletion` (an index request made while RAG deletes is queued only after the row is gone); `test_a_switch_and_a_deletion_of_one_index_race`: with the switch held in its lookup, the deletion wins and the switch is refused; with the switch done first, the deletion is refused.
- [x] **Step 2: Watch them fail.**
- [x] **Step 3: Implement,** after `RemoveSubjectHandler`:

```python
async def handle(self, cmd: DeleteIndex) -> IndexList:
    """The admission is held through all three steps, so no job starts and no switch lands
    between them. Stopped after any of them, the index holds nothing searchable, and the same
    command finishes the work."""
    manifest = await asyncio.to_thread(_manifest, self._registry, cmd.subject)
    subject = own_spelling(cmd.subject, manifest.name)
    async with self._jobs.admission(subject):
        if (active := self._jobs.active(subject)) is not None:
            raise SubjectBusy(*active)
        await asyncio.to_thread(_manifest, self._registry, subject)  # removed while it waited
        await self._store.begin_delete(subject, cmd.index)
        await self._rag.drop_index(subject, cmd.index)
        await self._store.finish_delete(subject, cmd.index)
        left = await self._store.indexes(subject)
    return IndexList(items=[_index_info(index, files) for index, files in left])
```

  The name that reaches RAG is one the table holds, because `begin_delete` refuses any other.
- [x] **Step 4: Run** `uv run --locked pytest tests/server/test_subject_commands.py tests/architecture/test_import_contracts.py tests/architecture/test_module_api.py`. All pass.
- [x] **Step 5: Commit** `feat: delete an index that isn't active`.

---

### Task 6: Notice an index that was deleted meanwhile

Items 5, 52 and 56.

**Files:**
- Modify: `S/modules/subjects/{ports,application,__init__}.py`, `S/modules/retrieval/{application,ports}.py`, `S/modules/grounding/application/{questions,topics}.py`, `S/modules/grounding/ports.py`, `S/modules/grounding/adapters/{questions,topics}.py`, `S/hosts/{api,mcp}.py`, `C/skills/groundly-questions/SKILL.md`, `S/modules/runs/domain.py`
- Test: `tests/server/{test_runs_domain,test_handlers,test_headings,test_submit_questions,test_submit_tree,test_question_store,test_map_store}.py`, `tests/cli/test_skill.py`

**Interfaces:**
- Consumes: `reread`, `index_lost`, `IndexChanged`, `CourseFiles.recorded` from Task 1.
- Produces, exported by `subjects`:

```python
@asynccontextmanager
async def index_kept(catalog: Rereads, subject: str, course: CourseFiles) -> AsyncIterator[None]:
    """Around a request to RAG about `course.index`. What RAG says of an index that was deleted
    meanwhile, such as that none is built, would mislead: IndexChanged is raised in its place."""
    try:
        yield
    except (IndexNotBuilt, RagFailed):
        await catalog.reread(subject, course)
        raise
```

  `Rereads` is a protocol in `subjects/ports.py` with `reread` alone. `MaterialCatalog` and grounding's `CourseFiles` port get `reread`, and lose `materials` where nothing else uses it.

- [ ] **Step 1: Write the failing tests.** For each of search, page, headings, the question gate and the topic gate, `test_..._whose_index_is_deleted_says_so`, over the moments a deletion can be at when RAG is asked, with a real store and a fake RAG that runs the deletion's steps: after step 1 with RAG still answering in full, after step 2 with RAG raising `IndexNotBuilt`, during step 2 with RAG raising `RagFailed`, and after step 3. Each raises `IndexChanged`, stores nothing, and its message doesn't contain "index it with". Also:
  - The question gate, with the deletion after its lookup and with one between its last search and its write, the second also when every cited handle is unknown. The tree gate, with one between its last read and its write.
  - `test_a_switch_meanwhile_changes_nothing_for_a_reader`: each of the five finishes on its index and gives the result it gives without the switch, and the gates store a handle for that index only.
  - `test_other_failures_keep_their_cause`: without a deletion, `IndexNotBuilt`, `RagFailed` and `RagUnavailable` come through as they are.
  - `test_a_replaced_course_is_still_reported_as_replaced`: an import with another index name placed during the search gives `TopicChanged` and `MapChanged` as before, not `IndexChanged`.
  - `test_question_store.py` and `test_map_store.py`: `add` and `replace` on an index whose deletion has begun with passages raise `IndexChanged` before any other check, and the database is unchanged. A question with a malformed handle, on a course imported with a map and without its index, is still refused with `unknown_passage`.
  - `test_skill.py` and `test_submit_questions.py`: both details and both bullets of the skill say that the course's index may have changed and to call `topic` again.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement the readers.** In `retrieval/application.py` each request to RAG runs inside `async with index_kept(self._catalog, subject, course):`, and each second read of the files becomes `await self._catalog.reread(subject, course)`. `GetHeadingsHandler` rereads only when it asked RAG, as today.
- [ ] **Step 4: Implement the gates.** All three requests to RAG run inside `index_kept`, and the reads after them are `reread`. The check that the course is still the same one comes before each `reread` that follows an answer, so that a replaced course is reported as such: `_check_same` moves up one line in `SubmitTreeHandler`, and `SubmitQuestionsHandler` gets the same small method, which `handle` also uses under the admission. After it, still under the admission and before `add`, `handle` calls `reread` once more: a deletion holds the same admission, so from there on none can begin, and a refusal of unknown handles can't hide one. In `_add` and `_replace`, the first check of the transaction is `if passages and index_lost(conn, index): raise IndexChanged(subject)`, so `passages` is worked out before it. Passages prove that the index held something. Without any, every question already has its fault, such as a malformed handle on a course that was imported without files, and keeps it. Existing store tests that store passages without an outcome first record one.
- [ ] **Step 5: Implement the texts.** `IndexChanged` gets status 409 in `_STATUS` and joins `_DOMAIN_ERRORS` in `S/hosts/mcp.py`. The two details:

```python
_NOT_INDEXED = (
    "not in this course's index: {handles} — the course's index may have changed: call `topic` "
    "again for its handles, or search for the passage's text and copy the handle of the result"
)
_INCOMPLETE = (
    "some of this course's files are waiting to be indexed, or the course's index may have "
    "changed — call `topic` again for its handles. If that doesn't help, connect any unplugged "
    "source, run `groundly index {subject}` and let it finish, then submit again"
)
```

  In the skill, the bullets on `unknown_passage` and `index_incomplete` get the same sentence: "The course's index may have changed since you read the handle: call `topic` again."

  A page run's prompt tells the agent to leave out a question refused with `index_incomplete`. After a switch during a run that would drop questions which new handles would save, so the sentence for writing questions becomes: "If `submit_questions` refuses a question with `index_incomplete`, call `topic` again, submit it once more with the handles it gives, and leave it out if it is refused again", followed by the present rest from "submit the" on. The prompt stays a fixed template. `test_runs_domain.py` pins it and changes with it. The map's prompt cites no handle and stays.
- [ ] **Step 6: Run** the test files above, `tests/integration/test_questions.py`, `tests/integration/test_topic_map.py` and `tests/server/test_runs_domain.py`. All pass.
- [ ] **Step 7: Commit** `feat: say when a search's or gate's index was deleted`.

---

### Task 7: The HTTP API and the client

Items 61 and 63.

**Files:**
- Modify: `C/api.py`, `S/hosts/api.py`, `packages/client/src/groundly_client/__init__.py`, and the generated OpenAPI document and types
- Test: `tests/integration/{test_jobs_http,test_index_presets}.py`, `tests/security/test_perimeter.py`, `tests/client/test_client.py`, `tests/contracts/test_dtos.py`

**Interfaces:**
- Consumes: `SwitchIndex`, `DeleteIndex` and their errors.
- Produces: `POST /api/subjects/{subject}/indexes/{index}/use` with the body `Empty`, answering `IndexInfo`, and `POST /api/subjects/{subject}/indexes/{index}/delete` with `Empty`, answering the `IndexList` that is left. `JobInfo.index: str | None = None`, "the index an index job works on; None for an import or a run", also in `JobDetail`. On the client `use_index(subject: str, index: str) -> IndexInfo` without a timeout, because a switch may start RAG and look up many files, and `delete_index(subject: str, index: str) -> IndexList` with 180 s. `index_of` is exported by `S/modules/jobs`.

- [ ] **Step 1: Write the failing tests.** Through Core: a switch and a deletion over HTTP, the status of each refusal (404 for an unknown course or index, 409 for the rest), and that a refused one leaves `GET .../indexes` as it was. `test_the_index_routes_refuse_foreign_requests`: both routes refuse a foreign `Host`, a foreign `Origin` and a body that isn't JSON, and the index table and the index's folder are unchanged afterwards. A job's `index` is its name in the list, the detail and the reply that queues it, `default` for a stored index job without one, and None for an import and a run. The existing test that pins the MCP tools and their inputs stays unchanged and passes.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement.** `_job_data` sets `index` with `index_of(job) if job.kind == "index" else None` before it drops `params`. `_STATUS`: `IndexNotFound` 404; `NothingSearchable`, `IndexNotSearchable` and `IndexIsActive` 409. The routes follow `POST /subjects/{subject}/remove`: the CLI sends no `Origin`, so a missing one is accepted.
- [ ] **Step 4: Regenerate** the OpenAPI document, the types and, because the types changed, check the page with `(cd apps/ui && pnpm run check)`.
- [ ] **Step 5: Run** the test files above and `tests/architecture/test_openapi_drift.py`. All pass.
- [ ] **Step 6: Commit** `feat: switch and delete indexes over the API`.

---

### Task 8: The command line

Items 59, 61 and 62.

**Files:**
- Modify: `apps/cli/src/groundly_cli/app.py`, `README.md`
- Test: `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: `Client.indexes`, `use_index`, `delete_index`, `JobInfo.index`.
- Produces: the group `groundly indexes`, in the form of `groundly cache`: `groundly indexes <course>` or `groundly indexes --subject <course>`, `groundly indexes use <course> <index>`, `groundly indexes delete <course> <index> [-y]`. `_CacheGroup` is renamed to `_SubjectGroup` and serves both.

- [ ] **Step 1: Write the failing tests.**
  - The list prints as today, also through `--subject use` and `--subject delete`. `groundly indexes` without a course says to name one.
  - `use` prints "Fixed-size now answers searches." and, when files wait, "3 files wait. Run `groundly index apd`." A refusal prints Core's cause and exits 1.
  - `delete` asks "Delete the fixed-size index of apd? Building it again takes a new indexing run. The map, questions and tests stay." A no deletes nothing, `-y` skips the question, and an unknown index is refused before it, with and without `-y`. For an index the list shows as active, the CLI prints "Standard is active — switch to another index first", exits 1 and sends nothing: a switch may have happened since, and Core would then delete it without the question. With `-y` it is sent, and Core's refusal is printed.
  - `groundly indexes passc delete apd fixed -y` and `groundly indexes --subject passc delete apd fixed -y` exit with an error and call neither `delete_index` nor anything else.
  - `groundly jobs` names an index job's index when it isn't `default`, and nothing otherwise.
  - After a job for an index that isn't active: if it succeeded, "Standard still answers searches — run `groundly indexes use apd fixed` to use Fixed-size", and, however it ended, if the active one has waiting files, "Standard now has 3 files waiting — run `groundly index apd`" ("has 1 file waiting" for one). Both also after `groundly jobs retry`. Neither after a job for the active index, or when no index is active. When the built index has no searchable file, the first is only "Standard still answers searches.", because a switch to it would be refused.
  - After a cancelled or failed job: "2 files still wait in Fixed-size. Run `groundly index apd --index fixed`." The count is that of the job's own index, and the command has no `--index` when that index is the active one. This changes the pinned `test_a_stopped_job_says_how_many_files_wait`, whose two lines get "in By line". An index that isn't in the list gives no such line. For an index that isn't active, the line on the active one's waiting files follows it.
  - A failed read of the list prints neither line and changes no exit code.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement.** The group's parser lets `groundly indexes passc delete ...` reach the callback with a course and a subcommand. There it must be refused:

```python
if ctx.invoked_subcommand is not None:
    if target is not None or subject is not None:
        raise _fail("put `use` or `delete` first: `groundly indexes delete <course> <index>`")
    return
```

  Check by running it that the parser gives `invoked_subcommand` in this case. If Typer reads the words after the course as something else, the refusal may come from it, as long as nothing is called and the exit code isn't 0. `_still_waiting` becomes `_after_reading(client, job) -> list[str]`, which reads the list once and returns the closing lines of either kind.
- [ ] **Step 4: Update `README.md`:** the paragraph on waiting files says "lists the course's indexes with these counts", and a short section after it explains a second index: build one with `--index fixed`, switch with `groundly indexes use`, that plain indexing updates only the active one, and `groundly indexes delete`.
- [ ] **Step 5: Run** `uv run --locked pytest tests/cli/test_cli.py`. All pass.
- [ ] **Step 6: Commit** `feat: switch and delete indexes in the terminal`.

---

### Task 9: The choice of index on Material

Items 21, 50, 60, 61 and 63.

**Files:**
- Modify: `apps/ui/src/lib/subjects/queries.ts`, `apps/ui/src/lib/course/MaterialTab.svelte`, the course's `+page.svelte` under `apps/ui/src/routes`, `apps/ui/src/lib/courses/line.ts`, `JobsPanel.svelte`, and the committed build
- Test: `tests/browser/test_index_choice.py` (new), `tests/browser/{test_sidebar,test_jobs_panel,test_subject_page}.py`

**Interfaces:**
- Consumes: the routes and `JobInfo.index` from Task 7.
- Produces: `indexesQuery(subject: string)` with the key `["indexes", subject]`, which the stream's reread after a finished job already covers.

- [ ] **Step 1: Write the failing tests** in `test_index_choice.py`, on `site`, whose second index is `fixed`, built through the client:
  - One index: Material shows no choice. Two: Files starts with a control named "Index" whose options are the titles, each with its waiting files, and the active one is chosen.
  - A switch updates the statuses, the waiting count on Material and the sidebar's line, and an open search is asked again exactly once, counted by the requests the page sends to `/search`. It shows a passage of the new index.
  - The same after `client.use_index` and a focus event on the window, also when another tab of the course was open. Reading the list for the first time asks no search, and neither does a focus without a switch.
  - A refused switch: the earlier index is shown as chosen, the cause is in an element with the role `alert`, and the control has the focus. Once with an import of the course queued, so that two indexes stay listed, and once with the index deleted through the client before the page notices, so that one is left: the control and the cause stay until the student leaves Material.
  - When only the list of indexes can't be read, Material shows the cause and no choice, and the rest works.
  - Two quick choices: the control ends on the index that Core says is active.
  - The control works with the keyboard alone. At 375 px nothing overflows sideways, with a long title too.
  - "Read the folder again" after a switch, while a job for the other index is queued, shows Core's refusal.
  - Opening the page and Material starts no service, read from `groundly status` or the fake worker's start count, as the existing tests do.
  - "Reading stopped early" names the index of a job that isn't the course's index, and doesn't when it is, also for a first `--index fixed` that failed before its scan was recorded, which shows `fixed`, and for a failed first run of `default` on a course without an index. The job list names one that isn't `default`.
  - `test_sidebar.py`: "12 files not read yet" and "1 file not read yet" in the trouble tone, after "Folder not connected" and before "No topic map yet", and not when none wait. If a case there or in `test_waiting_files.py` expects another line for a course with waiting files, it changes with it.
- [ ] **Step 2: Watch them fail.**
- [ ] **Step 3: Implement the list and what follows from it.** The query lives in the course's `+page.svelte`, so every tab follows a switch: `refresh()`, which runs on focus, also refetches it, and an effect invalidates what depends on the active index when its name changes from one known name to another:

```ts
const active = $derived(indexes.data?.items.find((i) => i.active)?.name);
let known: string | undefined;
$effect(() => {
  const now = active;
  if (now === undefined) return;
  // The first name read isn't a change.
  if (known !== undefined && now !== known) untrack(rereadCourse);
  known = now;
});
```

  `rereadCourse` invalidates `["subjects"]` and every key of this course except the search, the list itself and the jobs. A page for another course starts anew: check whether the route's component is kept when only the course in the address changes, and reset `known` if it is.
- [ ] **Step 4: Implement the search.** In `MaterialTab`, `since` gets a companion `sinceIndex`, the active index the search was last asked with, set in `search()` and in the one existing effect. That effect asks again once if either is newer. An index that isn't known yet, or none being active, is never a change.
- [ ] **Step 5: Implement the control.** A native `<select>` with a visible label, first in the Files section, shown with more than one index or while a refusal of a switch is shown, and with `value={active}`, and one line under it: "Searches, statuses and new questions use this index." It isn't disabled during the request, because that would drop the focus:

```ts
let choosing = $state(false);
async function choose(event: Event & { currentTarget: HTMLSelectElement }) {
  const control = event.currentTarget;
  const index = control.value;
  if (!choosing) {
    choosing = true;
    switchRefused = null;
    switchRefused = await act(
      () => api.POST("/api/subjects/{subject}/indexes/{index}/use", {
        params: { path: { subject, index } }, body: {},
      }),
      `could not switch the index of ${subject}`,
    );
    await client.invalidateQueries({ queryKey: indexesQuery(subject).queryKey });
    choosing = false;
  }
  // The browser keeps what was chosen: put back what is active. `active` may not have followed
  // the reread yet, so it is taken from what the reread stored.
  const list = client.getQueryData<Schemas["IndexList"]>(indexesQuery(subject).queryKey);
  control.value = list?.items.find((i) => i.active)?.name ?? "";
}
```

  A second choice during the request is put back at once, and the control is `aria-busy` meanwhile. Titles are text, never HTML. A failed read of the list goes where the page shows a failed outline.
- [ ] **Step 6: Implement the lines.** In `lineOf`, after "Folder not connected": `if (course?.waiting) return { text: `${some(course.waiting, "file", "files")} not read yet`, tone: "trouble" };`. `JobsPanel` adds ` · {j.index}` after the course for an index job that isn't of `default`. "Reading stopped early" adds "This was the index {title}." when the job's index isn't the course's: the active one, else the listed one, else `default`. The title is the one in the list, or else the job's index name: a first run of a second index can fail before the course records it. While the list is loading or can't be read it adds nothing.
- [ ] **Step 7: Build and check** the page as the constraints say, then **run** `uv run --locked pytest tests/browser/test_index_choice.py tests/browser/test_sidebar.py tests/browser/test_jobs_panel.py tests/browser/test_subject_page.py tests/browser/test_course_tabs.py tests/browser/test_waiting_files.py tests/browser/test_one_alert.py`. All pass.
- [ ] **Step 8: Commit** `feat: choose the index of a course on Material`.

---

### Task 10: Two indexes through Core and RAG

Items 1, 4, 5, 10, 48, 53, 54, 55, 56, 57 and 58, with the real RAG application and stub models.

**Files:**
- Create: `tests/integration/test_index_switch.py`
- Modify: `tests/integration/test_index_presets.py` (the test of the third chunker)

**Interfaces:**
- Consumes: `presets_core`, `GatedRag`, `course`, `_mapped_course`, `_question`, `_call` from `test_index_presets.py`, and `BY_LINE` from `tests/presets.py`. `granite-engine` adds tests to that file: put new ones in the new file, so that the merge stays small.

- [ ] **Step 1: Write the tests.** They cover what earlier tasks built, so they may pass at once. For each, break the code it guards once and see it fail, and say in the note which line you broke.
  - `test_switching_there_and_back_restores_everything` (item 1), on a course with a map, a question and a finished test: `by-line` is built with an extractor that fails if it is started; until the switch the search answer and the topic's handles are equal to before; after it every hit is a passage of `by-line`; after switching back the search answer, handles, map, questions and test history are equal to the start.
  - `test_work_under_way_finishes_on_its_index` (item 5): a search, a question submission and an index job, each held in RAG while the switch happens.
  - `test_a_switch_waits_for_an_export` (item 5): held while it reads, the export makes the switch wait. The bundle names one index, and its passages, map and handles belong to it.
  - `test_a_switch_during_a_replacing_import_is_refused` (item 5), with nothing written to either course.
  - `test_a_switch_to_an_index_that_is_behind` (items 10, 48): a file is edited and only `default` is run, so that its citation is confirmed at the new revision. After switching to `by-line` the file waits, none of its old text is found by search, page or headings, the citation is current without a handle or link, and its question can still be drawn in a test.
  - `test_a_removed_file_is_gone_from_both` and `test_an_undone_edit_keeps_its_citations` (item 53), the first also with the file back unchanged and only one index run: it waits in the other.
  - `test_an_index_with_outdated_settings_stays_usable` (item 54): the preset of `by-line` changes its settings, `default` is run to its end, and `by-line` can be switched to, searched, and gives handles.
  - `test_an_index_that_is_no_longer_offered_is_switched_to_and_deleted` (item 51), as `test_an_index_whose_preset_is_no_longer_offered_still_exports` takes the preset away.
  - `test_citations_after_a_switch` (item 55): each current one has a handle exactly when one passage of the new index holds its text on that page.
  - `test_an_old_handle_after_a_switch` (item 56): `unknown_passage`, and `index_incomplete` while a file waits, over MCP. `topic` called again gives handles that the gate accepts.
  - `test_a_bundle_with_citations_of_another_index` (item 57): citations saved from `default`, `by-line` active, exported, deleted `default`, and imported under a new name and in place of the course.
  - `test_a_deletion_leaves_the_course_whole` (item 4): the folder is gone, and the map, questions, test history and every citation, also one saved from the deleted index, read back equal. The extraction cache is still there.
  - The third chunker's test (item 58) also builds its index beside `default` and switches to it.
- [ ] **Step 2: Run** `uv run --locked pytest tests/integration/test_index_switch.py tests/integration/test_index_presets.py`. All pass.
- [ ] **Step 3: Commit** `test: two indexes of a course through Core and RAG`.

---

### Task 11: Documents

**Files:** `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `docs/v2/architecture-map.md`, `docs/v2/parity.md`

- [ ] **Step 1: Architecture spec.** In section 7, take the 5b2 row out of the table of remaining work and add a row after `citations-by-text` in "Merged from Phase 5": "Keep several indexes and switch between them" and, as delivered behavior: "Built a second index beside the active one, switched the active one from the terminal and on Material after looking up its citations, deleted an inactive one in steps that can be repeated, and had searches and gates say when their index was deleted." Below the table, remove the sentence that gives `index-switch` the next free page slot, and in **Cost** change "5b2 will have to add" to "5b2 had to add" and what follows to the past. In section 5, line 104 and any other sentence that begins "From `index-switch`" or calls the switch unbuilt, change to the present.
- [ ] **Step 2: Architecture map.** The row "Several representations at once, and switching the active one" names `index-switch` in place of 5b2, linked like its neighbours. The two routes, the RAG route that deletes one index and the lookup before a switch go where their neighbours stand, and the 5b2 row of the phase table becomes a row of `index-switch`.
- [ ] **Step 3: Parity.** Run `grep -n "index-switch\|5b2" docs/v2/parity.md`. At planning time no row named this card. If one does now, settle it with its test.
- [ ] **Step 4: Check** that `grep -rn "index-switch\|5b2" docs/v2 docs/superpowers/specs/2026-12-09-v2-architecture-design.md .claude/rules` shows nothing that calls it unbuilt. **Run** `uv run --locked pytest tests/architecture/test_parity_matrix.py`. **Commit** all of it as `docs: move index-switch to the merged work`.

---

### Task 12: Check it for real

Items 1 and 64, and what surrounds item 23. **Files:** none. A fault found here is fixed with a test in the files of the task that owns it.

- [ ] **Step 1: Prepare.** If `bench/reference` isn't there, copy it, never link it: `cp -Rc "$(git rev-parse --path-format=absolute --git-common-dir)/../bench/reference" bench/reference`. `git status` must not show it. Nothing else may use the GPU: `pgrep -fl "bench\.|_probe\.py|groundly index"` must be empty. If it isn't, wait, and return `blocked` after an hour. Make a temporary home on a free port, with the models copied from `~/.cache/groundly-tests/models` to `<home>/models`, as `bench/retrieval/run.py` `_prepare_models` does. Copy `bench/reference/apd-materials` to a scratch folder, start Core from this branch and index the copy as `apd`. Submit the stored map from `bench/reference/topic-maps` through `submit_tree`, as `bench/topic_gate.py` does, so that no run of Claude is needed for it. Submit one question citing a handle from `topic`, and take a test with it on the page. Save the answers of `topic` for every leaf, three searches and the test history.
- [ ] **Step 2: Build `fixed`** with `groundly index apd --index fixed`. *Look for:* no file is extracted, which the job's cache counts show as hits only; the closing line names `groundly indexes use apd fixed`; the saved searches and `topic` answers are unchanged.
- [ ] **Step 3: Switch on the page** with a search open. *Look for:* the search is asked again once and its passages come from `fixed`; the counts follow; no error in `<home>/logs`. Record how long the switch took. Take a screenshot of Material at desktop width and at 375 px for Paul's item 23.
- [ ] **Step 4: The real Claude.** At most 2 runs, one needed. On a leaf topic mapped before the switch, press Write questions. *Look for:* the run ends with at least one accepted question; each stored question has `source_changed` false in `topic`, and every snapshot it cites in `subject.db` is a passage `fixed` holds, by its text and page.
- [ ] **Step 5: Switch back in the terminal** and give the page focus. *Look for:* the open search is asked again once; the saved searches, the handles of the topics' passages, the map and the test history equal those of step 1; the new questions are still there and their citations current.
- [ ] **Step 6: Delete `fixed`.** First stop Core with `groundly stop` in the middle of a deletion, or, if it is too quick for that, right after it. Start it, and delete again if the index is still listed. *Look for:* the index and its folder are gone, and the map, questions and history are unchanged.
- [ ] **Step 7: Clean up.** Stop the server you started, delete the temporary home and the scratch copy, and remove `bench/reference` from this worktree if a task here copied it. Put in the note what each step showed, in counts and times, and how many runs of Claude it used.
