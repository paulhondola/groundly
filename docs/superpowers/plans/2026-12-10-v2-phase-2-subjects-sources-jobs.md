# v2 Phase 2 — subjects, linked sources and jobs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Subjects made of named, linked folders whose files are cited as `groundly://<subject>/<source>/<relative-path>#page=N`, re-indexed incrementally by a persistent, cancellable job reachable from the CLI, `/mcp` and the page.

**Architecture:** Step 1 (Tasks 1–9) makes indexing source-aware and keeps it synchronous: a file registry (`manifest.json`, `sources.toml`) and `subject.db` in the `subjects` module, a pure scan planner in `indexing`, source-keyed chunks in the RAG service. Step 2 (Tasks 10–16) adds the `jobs` module (`jobs.db`, an `asyncio` queue, cancel, retry, crash reconciliation), streams per-file outcomes from the RAG service, and moves `POST …/index` onto jobs.

**Tech Stack:** Python ≥3.11, FastAPI, Mediary 0.4.0, Dishka 1.10.1, SQLAlchemy 2 (imperative mapping), FastMCP, httpx, Typer, SvelteKit + Svelte 5 + TanStack Query + openapi-fetch, pytest (asyncio auto mode, `tests/conftest.py::core` fixture).

**Spec:** [docs/superpowers/specs/2026-12-09-v2-phase-2-subjects-sources-jobs-design.md](../specs/2026-12-09-v2-phase-2-subjects-sources-jobs-design.md) — read it first; this plan argues from it.

## Global Constraints

- Work on branch `v2-phase-2`. Checks from the repo root after every task: `uv run --locked pytest -m "not slow" -q`, `uv run --locked --all-packages lint-imports --no-cache`, `uv run --locked --all-packages pyrefly check`, `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`.
- No new dependencies. TOML is read with stdlib `tomllib`; `sources.toml` is written by hand (strings via `json.dumps(..., ensure_ascii=False)`, which yields valid TOML basic strings).
- Citation: `groundly://<subject>/<source>/<relative-path>#page=N`; no fragment when there is no page; the path part is `quote(..., safe="/")` as today.
- Subject and source names: `^[A-Za-z0-9][A-Za-z0-9_-]*$`. A source is never renamed.
- Hosts (`hosts/api.py`, `hosts/mcp.py`) dispatch Mediary messages only; adapters are imported only by `container.py` / `app.py`. New module `jobs` joins the "Core module layers" import-linter contract.
- Every SQLite connection goes through `infra/db.py::sqlite_engine` (WAL, `busy_timeout`). One unit of work per command or per file outcome; never across a RAG call.
- Linked folders are never written to, moved or deleted. Course text never enters span attributes or job errors beyond file paths and Groundly's own messages.
- Write routes are `POST` with a JSON body (the perimeter rejects anything else on `/api/`). Failure messages name the specific cause.
- MCP tool descriptions lead with when to call the tool; the server instructions are unchanged; the relay's offline tool list mirrors the server's (pinned by `tests/relay/test_relay.py`).
- After any change to `/api` DTOs or routes: `uv run --locked python -m tooling.export_openapi`, then in `apps/web`: `pnpm run gen:api && pnpm run build`, and commit `apps/web/openapi.json`, `src/lib/api/schema.d.ts` and `apps/server/src/groundly_server/static/`.
- Comments state intent and invariants, never history. Mark deliberate simplifications with `# ponytail:` naming the ceiling.

## Review Focus

1. **A source folder renamed or unmounted between two scans** — expect "source unavailable", knowledge kept, no file marked missing one by one (Task 3 test `test_a_missing_source_folder_marks_nothing_missing`, Task 6 test `test_hits_from_an_unplugged_source_are_unavailable`).
2. **A file whose size and mtime are unchanged but which was failed last time** — expect it retried, not skipped by the fast path (Task 3 test `test_a_failed_file_is_retried_even_on_the_fast_path`).
3. **Linking the same folder twice, or through a symlinked path** — expect the second link to resolve to the existing source and re-index it, not create `corpus-2` (Task 5 test `test_linking_the_same_folder_through_a_symlink_reuses_the_source`).
4. **Cancel pressed twice, or on a job that just finished** — expect the second cancel to return the job unchanged and a finished job never to change state (Task 13 test `test_cancel_is_idempotent_and_never_touches_a_finished_job`).
5. **`sources.toml` with an unknown key or a relative path, hand-edited** — expect every subject operation to refuse with the entry and the fault named, and listing other subjects to keep working (Task 1 test `test_a_malformed_sources_file_names_the_entry`, Task 7 test `test_one_broken_subject_does_not_hide_the_others`).

---

## Step 1 — subjects and sources (synchronous indexing)

### Task 1: Subject registry — names, sources, manifest

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/domain.py`
- Modify: `apps/server/src/groundly_server/modules/subjects/ports.py`
- Modify: `apps/server/src/groundly_server/modules/subjects/__init__.py`
- Create: `apps/server/src/groundly_server/modules/subjects/adapters/__init__.py` (re-exports `SqlSubjectStore`, `FileRegistry`)
- Move: `modules/subjects/adapters.py` → `modules/subjects/adapters/sql.py` (unchanged in this task)
- Create: `apps/server/src/groundly_server/modules/subjects/adapters/files.py`
- Test: `tests/server/test_subject_registry.py`

**Interfaces:**
- Produces (domain): `SourceName.parse(raw: str) -> str`; `SourceName.derive(folder: Path) -> str`; `@dataclass(frozen=True) Source(name: str, path: Path, mode: Literal["linked"] = "linked")`; `@dataclass Manifest(name: str, title: str | None, created_at: str, format: int = 1)`; `check_link(existing: list[Source], folder: Path, name: str) -> None`; errors `InvalidSourceName(name)`, `SourceNameTaken(subject, name)`, `SourceNested(folder: Path, other: Source)`, `NotAFolder(path: Path, subject: str)`, `LeftoverSubjectData(folder: Path)`, `SourcesFileInvalid(path: Path, entry: str, fault: str)`.
- Produces (port, `ports.py`): `class SubjectRegistry(Protocol)`: `def manifest(self, subject: str) -> Manifest | None`, `def write_manifest(self, manifest: Manifest) -> None`, `def manifests(self) -> list[Manifest | SourcesFileInvalid]` (sorted by name; a broken subject comes back as its error), `def sources(self, subject: str) -> list[Source]` (raises `SourcesFileInvalid`), `def write_sources(self, subject: str, sources: list[Source]) -> None`, `def leftover(self, subject: str) -> bool` (folder exists, no manifest), `def remove(self, subject: str) -> None`.
- Produces (adapter): `FileRegistry(home: Path)` implementing it; files under `home / "subjects" / <name>`.

- [ ] **Step 1: Write the failing tests**

```python
def test_source_names_derive_from_the_folder(tmp_path):
    assert SourceName.derive(Path("/x/Operating Systems")) == "Operating-Systems"
    assert SourceName.derive(Path("/x/__Labs (2026)__")) == "Labs-2026"
    assert SourceName.derive(Path("/x/ăîș")) == "source"
    with pytest.raises(InvalidSourceName):
        SourceName.parse("-bad")

def test_nested_or_containing_folders_and_taken_names_are_refused(tmp_path):
    a = Source("corpus", tmp_path / "corpus")
    with pytest.raises(SourceNested, match="inside source corpus"):
        check_link([a], tmp_path / "corpus" / "Labs", "Labs")
    with pytest.raises(SourceNested, match="contains source corpus"):
        check_link([a], tmp_path, "root")
    with pytest.raises(SourceNameTaken, match="--name"):
        check_link([a], tmp_path / "other", "corpus")

def test_manifest_and_sources_round_trip_atomically(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", "Operating Systems", "2026-12-10T00:00:00+00:00"))
    reg.write_sources("os", [Source("lab \"1\"", tmp_path / "a b")])  # a name check is not this layer's job
    assert reg.manifest("os").title == "Operating Systems"
    assert reg.sources("os") == [Source('lab "1"', tmp_path / "a b")]
    assert not list((tmp_path / "subjects" / "os").glob("*.tmp"))

def test_a_malformed_sources_file_names_the_entry(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    (tmp_path / "subjects/os/sources.toml").write_text(
        '[[sources]]\nname = "a"\nmode = "linked"\npath = "rel/x"\ncolour = "red"\n'
    )
    with pytest.raises(SourcesFileInvalid, match=r"source a: unknown key 'colour'"):
        reg.sources("os")

def test_a_folder_without_a_manifest_is_leftover_not_a_subject(tmp_path):
    (tmp_path / "subjects/old").mkdir(parents=True)
    reg = FileRegistry(tmp_path)
    assert reg.leftover("old") and reg.manifest("old") is None and reg.manifests() == []
```

Also cover in the same file: relative path, duplicate name, nested entries and a bad `mode` each raise `SourcesFileInvalid` naming the entry; `remove` deletes the subject folder and nothing outside it.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/server/test_subject_registry.py -q`
Expected: FAIL (ImportError on `SourceName`).

- [ ] **Step 3: Implement the domain names and checks**

`SourceName.derive`: replace each character outside `[A-Za-z0-9_-]` with `-`, collapse runs of `-`, strip leading/trailing `-` and `_`, empty → `"source"`. `check_link` compares resolved paths with `Path.is_relative_to` both ways; the taken-name message: `source name {name} is taken in {subject} — pass --name <other>`. `NotAFolder` message: `{path} is a file — link its folder: groundly index {subject} {path.parent}`. `LeftoverSubjectData`: `{folder} holds data from an earlier development build of Groundly — remove that folder first`.

- [ ] **Step 4: Implement `FileRegistry`**

`manifest.json` is JSON of the `Manifest` fields. `sources.toml` is `[[sources]]` tables with exactly the keys `name`, `mode`, `path`; validation on load: allowed keys only, strict name, `mode == "linked"`, absolute `path`, unique names, no entry inside another. Writes go to `<file>.tmp` then `os.replace`.

- [ ] **Step 5: Run the tests and the import contracts**

Run: `uv run --locked pytest tests/server/test_subject_registry.py -q && uv run --locked --all-packages lint-imports --no-cache`
Expected: PASS; contracts kept.

- [ ] **Step 6: Commit**

```bash
git add apps/server/src/groundly_server/modules/subjects tests/server/test_subject_registry.py
git commit -m "feat(subjects): source names, manifest and sources.toml registry"
```

### Task 2: `subject.db` clean baseline keyed by source

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/domain.py` (`Material`)
- Modify: `apps/server/src/groundly_server/modules/subjects/ports.py` (`SubjectStore`)
- Modify: `apps/server/src/groundly_server/modules/subjects/adapters/sql.py`
- Modify: `tests/server/fakes.py` (`InMemorySubjectStore`)
- Test: rewrite `tests/server/test_subjects_store.py`

**Interfaces:**
- Produces: `@dataclass Material(source: str, relative_path: str, sha256: str, size: int, mtime_ns: int, status: Literal["indexed","failed","skipped"], available: bool, pages: int | None, chunks: int, error: str | None, indexed_at: str, id: int | None = None)`.
- Produces: `class SubjectStore(Protocol)`: `async def materials(self, subject: str) -> list[Material]` (empty for a subject with no `subject.db`), `async def save(self, subject: str, materials: list[Material]) -> None` (upsert on `(source, relative_path)`, one unit of work, creates the db on first use), `async def set_available(self, subject: str, keys: list[tuple[str, str]], available: bool) -> None`. `exists` and `sources` are removed (the manifest is the discovery record).
- `SCHEMA_VERSION = 1`; tables `subject(name, created_at)` and `materials` with `UNIQUE(source, relative_path)` and `CHECK(status IN ('indexed','failed','skipped'))`. The version-1 → 2 upgrade branch is deleted.

- [ ] **Step 1: Write the failing tests**

```python
async def test_materials_are_keyed_by_source_and_path(tmp_path):
    store = SqlSubjectStore(tmp_path)
    await store.save("os", [_m("a", "README.md"), _m("b", "README.md")])
    await store.save("os", [_m("a", "README.md", sha256="new")])
    rows = {(m.source, m.relative_path): m for m in await store.materials("os")}
    assert rows[("a", "README.md")].sha256 == "new" and rows[("b", "README.md")].sha256 == "s"

async def test_availability_flips_without_touching_outcomes(tmp_path):
    store = SqlSubjectStore(tmp_path)
    await store.save("os", [_m("a", "x.pdf")])
    await store.set_available("os", [("a", "x.pdf")], False)
    (m,) = await store.materials("os")
    assert not m.available and m.status == "indexed"

async def test_a_newer_schema_is_named(tmp_path):
    # create subjects/os/subject.db with PRAGMA user_version = 2
    with pytest.raises(StoreTooNew, match="schema 2"):
        await SqlSubjectStore(tmp_path).materials("os")
```

(`_m(source, path, sha256="s")` is a test helper building an indexed, available `Material`.)

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --locked pytest tests/server/test_subjects_store.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement the schema, the store and the in-memory fake to the interface above.**

- [ ] **Step 4: Run** `uv run --locked pytest tests/server -q` — Expected: `test_subjects_store.py` PASS; `test_handlers.py` failures are expected until Task 5 (note them, do not fix here).

- [ ] **Step 5: Commit**

```bash
git add apps/server/src/groundly_server/modules/subjects tests/server/fakes.py tests/server/test_subjects_store.py
git commit -m "feat(subjects): subject.db schema 1 keyed by source and path"
```

### Task 3: The scan planner

**Files:**
- Create: `apps/server/src/groundly_server/modules/indexing/domain.py`
- Modify: `apps/server/src/groundly_server/modules/indexing/application.py` (`walk_source`, `digest`; file-system work stays in the application layer and runs through `asyncio.to_thread`, as in Phase 1)
- Test: `tests/server/test_scan.py`

**Interfaces:**
- Produces (domain): `@dataclass(frozen=True) DiskFile(relative_path: str, path: Path, size: int, mtime_ns: int)`; `@dataclass(frozen=True) Recorded(sha256: str, size: int, mtime_ns: int, status: str, available: bool)`; `class FileClass(StrEnum)`: `NEW, MODIFIED, UNCHANGED, RETRY, MISSING, RETURNED, UNREADABLE`; `@dataclass(frozen=True) PlannedFile(source: str, relative_path: str, cls: FileClass, path: Path | None, sha256: str | None, size: int, mtime_ns: int, error: str | None = None)`; `@dataclass(frozen=True) SourcePlan(source: str, available: bool, files: list[PlannedFile])` with `def to_index(self) -> list[PlannedFile]` (NEW, MODIFIED, RETRY); `def plan_source(source: str, disk: Mapping[str, DiskFile] | None, recorded: Mapping[str, Recorded], digest: Callable[[DiskFile], str]) -> SourcePlan`.
- Produces (application): `@dataclass(frozen=True) Walk(files: dict[str, DiskFile], symlinks: list[str], outside: list[str])`; `def walk_source(root: Path) -> Walk | None` (None when `root` is not a directory); `def digest(f: DiskFile) -> str` (sha256; raises `OSError`).

Classification algorithm (the domain's whole job):

```text
disk is None                         -> SourcePlan(available=False, files=[])
for rel, f in disk:
    r = recorded.get(rel)
    sha = r.sha256 if r and (f.size, f.mtime_ns) == (r.size, r.mtime_ns) else digest(f)  # OSError -> UNREADABLE
    r is None                        -> NEW
    sha != r.sha256                  -> MODIFIED
    r.status == "failed"             -> RETRY
    not r.available                  -> RETURNED
    else                             -> UNCHANGED   (carries the new size/mtime so the row can be refreshed)
for rel, r in recorded not on disk and r.available -> MISSING
files sorted by relative_path
```

`walk_source` keeps Phase 1's rules (`IGNORED_DIRS`, hidden names, `os.walk(followlinks=False)`), lists symlinked files and folders in `symlinks`, and lists in `outside` any file whose resolved path is not inside `root.resolve()` (defense in depth).

- [ ] **Step 1: Write the failing tests**

```python
def test_classification_after_edits_additions_and_deletions(): ...
    # recorded: a(sha=1), b(sha=2), c(sha=3); disk: a unchanged stat, b new stat+content, d new; c gone
    # assert classes == {"a": UNCHANGED, "b": MODIFIED, "c": MISSING, "d": NEW}

def test_the_fast_path_never_reads_an_unchanged_file():
    def digest(_f): raise AssertionError("read")
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, {"a": Recorded("x", 5, 9, "indexed", True)}, digest)
    assert plan.files[0].cls is FileClass.UNCHANGED

def test_a_failed_file_is_retried_even_on_the_fast_path():
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, {"a": Recorded("x", 5, 9, "failed", True)}, _no_read)
    assert plan.files[0].cls is FileClass.RETRY

def test_a_returned_file_is_marked_available_without_reprocessing(): ...  # RETURNED, not in to_index()

def test_a_missing_source_folder_marks_nothing_missing():
    plan = plan_source("s", None, {"a": Recorded("x", 1, 1, "indexed", True)}, _no_read)
    assert plan == SourcePlan("s", available=False, files=[])

def test_an_unreadable_file_is_named(): ...  # digest raises PermissionError -> UNREADABLE, error "cannot read: …"

def test_the_walk_skips_tooling_and_reports_symlinks(tmp_path):
    # real tmp tree: node_modules/x, .git/y, a.pdf, link -> /etc/hosts, linkdir -> tmp_path.parent
    walk = walk_source(tmp_path)
    assert list(walk.files) == ["a.pdf"] and sorted(walk.symlinks) == ["link", "linkdir"]
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_scan.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement `domain.py` and `walk_source` / `digest`.** `_files` and `_sha256` from Phase 1 are replaced by these.
- [ ] **Step 4: Run** `uv run --locked pytest tests/server/test_scan.py -q && uv run --locked --all-packages lint-imports --no-cache` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/server/src/groundly_server/modules/indexing tests/server/test_scan.py
git commit -m "feat(indexing): scan planner over size, mtime and sha256"
```

### Task 4: RAG service keys chunks by source and drops subjects

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`
- Modify: `services/rag/src/groundly_rag/index_store.py`
- Modify: `services/rag/src/groundly_rag/app.py`
- Test: `tests/rag/test_index_store.py`, `tests/rag/test_app.py`, `tests/contracts/test_dtos.py`

**Interfaces:**
- Produces (contracts): `RagFile(source: str, relative_path: str, path: str)`; `RagFileOutcome(source: str, relative_path: str, status, pages, chunks, error)`; `RagHit(source: str, relative_path: str, page, heading_path, text, score)`; `RagDropResponse(subject: str, removed: bool)`.
- Produces (service): `IndexStore.replace_file(source: str, relative_path: str, chunks, vectors)`; chunks table gains `source TEXT NOT NULL` with index on `(source, relative_path)`; `SCHEMA_VERSION` stays 1 (clean baseline; Core refuses Phase 1 leftovers before any call). `POST /subjects/{subject}/drop` removes `home/subjects/<subject>/representations/` and returns `RagDropResponse`; `409` with `subject {s} is being indexed` while an `/index` call for that subject is in flight.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_sources_with_the_same_path_keep_separate_chunks(tmp_path):
    store = IndexStore(tmp_path / "index.db")
    store.replace_file("a", "README.md", [_chunk("alpha")], [_vec(1)])
    store.replace_file("b", "README.md", [_chunk("beta")], [_vec(2)])
    store.replace_file("a", "README.md", [], [])
    assert {h.source for h in store.search(_vec(2), 8)} == {"b"}

async def test_drop_removes_only_that_subjects_representations(rag_client, tmp_path): ...
    # index into "os" and "ml"; POST /subjects/os/drop -> {"subject": "os", "removed": true}
    # subjects/os/representations gone; subjects/ml/representations intact; second drop -> removed false
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/rag tests/contracts -q` — Expected: FAIL.
- [ ] **Step 3: Implement the contract fields, the column and the drop route** (in-flight subjects tracked in a `set[str]` guarded by a `threading.Lock`).
- [ ] **Step 4: Run** `uv run --locked pytest tests/rag tests/contracts -q` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add packages/contracts services/rag tests/rag tests/contracts
git commit -m "feat(rag): chunks keyed by source and path; drop a subject's representations"
```

### Task 5: Link sources and index them synchronously

**Files:**
- Create: `apps/server/src/groundly_server/modules/subjects/application.py` (`LinkSource`)
- Modify: `apps/server/src/groundly_server/modules/indexing/application.py` (`IndexSources`, `SourceIndexer`)
- Modify: `apps/server/src/groundly_server/modules/indexing/__init__.py`, `modules/subjects/__init__.py`
- Modify: `packages/contracts/src/groundly_contracts/api.py`
- Modify: `apps/server/src/groundly_server/container.py`, `hosts/api.py`
- Modify: `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/server/test_handlers.py` (rewrite the index tests), `tests/integration/test_core_paths.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Consumes: Task 1 `SubjectRegistry`, `check_link`, `SourceName`; Task 2 `SubjectStore`; Task 3 `plan_source`, `walk_source`, `digest`; Task 4 `RagFile`, `RagFileOutcome`.
- Produces (contracts `api.py`): `IndexBody(path: str | None = None, name: str | None = None)`; `FileOutcome(source: str, relative_path: str, status: Literal["indexed","failed","skipped","unchanged","missing","returned"], pages: int | None, chunks: int, error: str | None)`; `IndexResult(subject: str, linked: str | None, files: list[FileOutcome], unavailable_sources: list[str])`.
- Produces (subjects): `@command LinkSource(Command[LinkResult])(subject: str, folder: str, name: str | None = None)`; `@dataclass(frozen=True) LinkResult(source: str, created: bool)`. Creates the manifest on first link (refuses `LeftoverSubjectData`), resolves the folder, returns the existing source with `created=False` when that resolved path is already linked (ignoring `name`), else validates the name (`name` or `SourceName.derive`) and runs `check_link`.
- Produces (indexing): `class SourceIndexer(registry: SubjectRegistry, store: SubjectStore, rag: RagIndexer)` with `async def run(self, subject: str, sources: list[str] | None) -> IndexResult` (in this step: plan every requested source, one `rag.index` call with every file to index across sources, `store.save` the outcomes, `set_available(False)` for MISSING, save refreshed rows for UNCHANGED and RETURNED, report UNREADABLE, symlinks and outside paths as `failed`/`skipped` outcomes with their reasons); `@command IndexSources(Command[IndexResult])(subject: str, sources: tuple[str, ...] | None = None)` whose handler calls `run`. `IndexMaterials` is deleted. An unknown source name → `UnknownSource(subject, name)` (indexing domain) listing the subject's sources.
- Produces (route): `POST /api/subjects/{subject}/index` with `IndexBody`: if `path`, send `LinkSource` then `IndexSources(subject, (source,))`, else `IndexSources(subject)`; return `IndexResult` with `linked` set when `created`. New errors mapped: `InvalidSourceName`/`SourceNameTaken`/`SourceNested`/`NotAFolder` → 422, `LeftoverSubjectData`/`SourcesFileInvalid` → 409, `UnknownSource` → 404. A subject with no manifest and no `path` → `SubjectNotFound`.
- Produces (client): `Client.index(subject: str, path: Path | None = None, name: str | None = None) -> IndexResult`. CLI: `groundly index SUBJECT [FOLDER] [--name NAME]`; prints `linked {name} → {path}` when linked; one line per outcome as today, plus `unchanged` lines only when `-v`; a summary line `N indexed, N unchanged, N missing, N failed`; exit 1 when any file failed.

- [ ] **Step 1: Write the failing tests** (handlers against fakes; `FakeRag.index` echoes `source` on each outcome)

```python
async def test_reindex_sends_only_new_modified_and_failed_files(tmp_path): ...
    # link tmp tree a.md, b.md; run; edit b.md (content + mtime); run again
    # assert [f.relative_path for f in rag.requests[1].files] == ["b.md"]
    # and result.files statuses == {"a.md": "unchanged", "b.md": "indexed"}

async def test_a_deleted_file_is_missing_and_kept(tmp_path): ...  # status "missing"; row available False; not sent

async def test_a_file_path_is_refused_with_its_folder_named(tmp_path):
    with pytest.raises(NotAFolder, match=f"groundly index os {tmp_path}"): ...

async def test_linking_the_same_folder_through_a_symlink_reuses_the_source(tmp_path):
    # link corpus; link a symlink pointing at corpus -> LinkResult("corpus", created=False); one entry in sources.toml

async def test_two_sources_with_a_readme_each_are_both_indexed(tmp_path): ...

async def test_leftover_phase_1_data_is_refused(tmp_path): ...  # subjects/os/subject.db without manifest.json -> LeftoverSubjectData
```

Integration (`tests/integration/test_core_paths.py`): replace the single-PDF calls with a folder holding `Lectures/01-processes.pdf`; the first test asserts `hits[0]["uri"] == "groundly://demo/<folder name>/Lectures/01-processes.pdf#page=3"` (folder created as `tmp_path / "corpus"` so the name is `corpus`). Delete `test_a_second_file_with_a_taken_relative_path_is_refused` (superseded by sources); keep the unreadable-file and tooling-folder test against a linked folder.

- [ ] **Step 2: Run** `uv run --locked pytest tests/server tests/integration tests/client tests/cli -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `LinkSource`, `SourceIndexer`, `IndexSources`, the route, the error map, the container registrations (`FileRegistry` as `SubjectRegistry`), the client and the CLI.
- [ ] **Step 4: Run** the same command — Expected: PASS (search URI assertions in other tests move in Task 6; mark nothing skipped).
- [ ] **Step 5: Commit**

```bash
git add apps packages tests
git commit -m "feat: link folders as named sources and index only what changed"
```

### Task 6: Search cites the source and reports availability

**Files:**
- Modify: `apps/server/src/groundly_server/modules/retrieval/domain.py`, `application.py`
- Modify: `packages/contracts/src/groundly_contracts/api.py` (`SearchHit`)
- Modify: `apps/cli/src/groundly_cli/app.py` (`search` prints `[unavailable]`)
- Test: `tests/server/test_handlers.py`, `tests/integration/test_core_paths.py`, `tests/relay/test_relay.py`

**Interfaces:**
- Produces: `citation_uri(subject: str, source: str, relative_path: str, page: int | None) -> str`; `SearchHit(uri, source, relative_path, page, heading_path, text, score, available: bool)`. `SearchHandler(registry: SubjectRegistry, store: SubjectStore, rag: RagSearcher)`: unknown subject = no manifest → `SubjectNotFound`; `available` is true only when the material row is available, the source is listed in `sources.toml` and `Path(source.path).is_dir()` (one check per source per query, in `asyncio.to_thread`).

- [ ] **Step 1: Write the failing tests**

```python
async def test_search_builds_the_citation_from_source_and_path():
    assert result.hits[0].uri == "groundly://demo/corpus/Lectures/01%20processes.pdf#page=3"

async def test_hits_from_a_missing_file_are_unavailable(): ...       # row available False -> hit.available False

async def test_hits_from_an_unplugged_source_are_unavailable(tmp_path): ...  # rows available, folder deleted -> False

async def test_hits_from_an_unlisted_source_are_unavailable(): ...   # source removed from sources.toml by hand -> False
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_handlers.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run --locked pytest tests/server tests/integration tests/relay tests/cli -q` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps packages tests
git commit -m "feat(retrieval): citations name the source; hits say whether they are available"
```

### Task 7: Subjects over every host — list, title, remove, outline

**Files:**
- Modify: `apps/server/src/groundly_server/modules/subjects/application.py` (`ListSubjects`, `SetTitle`, `RemoveSubject`, `Outline`), `domain.py` (`build_outline`), `ports.py` (`RagAdmin`)
- Modify: `apps/server/src/groundly_server/infra/rag.py` (`HttpRag.drop`)
- Modify: `packages/contracts/src/groundly_contracts/api.py`
- Modify: `apps/server/src/groundly_server/hosts/api.py`, `hosts/mcp.py`, `container.py`
- Modify: `apps/mcp/src/groundly_mcp/__init__.py` (offline `list_subjects`, `outline`)
- Modify: `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/server/test_subject_commands.py`, `tests/integration/test_core_paths.py`, `tests/relay/test_relay.py`, `tests/cli/test_cli.py`, `tests/client/test_client.py`, `tests/security/test_linked_folders.py`

**Interfaces:**
- Produces (contracts): `SourceInfo(name: str, available: bool)`; `SubjectInfo(name: str, title: str | None, materials: int, sources: list[SourceInfo])`; `BrokenSubject(name: str, error: str)`; `SubjectList(subjects: list[SubjectInfo], broken: list[BrokenSubject])`; `TitleBody(title: str)` (stripped, 1–200 chars); `Empty()`; `Removed(subject: str)`; `OutlineNode(name: str, kind: Literal["source","folder","file"], available: bool, pages: int | None = None, status: str | None = None, children: list["OutlineNode"] = [])`; `SubjectOutline(subject: str, title: str | None, sources: list[OutlineNode])`.
- Produces (subjects): `@query ListSubjects(Query[SubjectList])()`; `@command SetTitle(Command[SubjectInfo])(subject: str, title: str)`; `@command RemoveSubject(Command[Removed])(subject: str)`; `@query Outline(Query[SubjectOutline])(subject: str)`; `class RagAdmin(Protocol): async def drop(self, subject: str) -> None`; domain `build_outline(sources: list[tuple[str, bool]], materials: list[Material]) -> list[TreeNode]` with `@dataclass TreeNode(name, kind, available, pages=None, status=None, children=[])`, folders before files, each sorted by name. Availability uses the same rule as Task 6 (extract one helper in subjects application: `async def source_availability(registry, subject) -> dict[str, bool]`, reused by `SearchHandler`).
- `RemoveSubject`: `rag.drop(subject)` then `registry.remove(subject)`; never resolves or opens a source path.
- Routes: `GET /api/subjects` → `SubjectList`; `POST /api/subjects/{subject}/title` (`TitleBody`) → `SubjectInfo`; `POST /api/subjects/{subject}/remove` (`Empty`) → `Removed`; `GET /api/subjects/{subject}/outline` → `SubjectOutline`.
- MCP tools (server and relay offline, same parameters): `list_subjects() -> SubjectList`, `outline(subject: str) -> SubjectOutline`. Descriptions lead with when to call: `list_subjects` — "Call first when you don't know the exact subject name, or the student refers to a course by its title…"; `outline` — "Call when you need to know which files a course has or where a document sits in its folders…".
- Client: `subjects() -> SubjectList`, `title(subject, title) -> SubjectInfo`, `remove(subject) -> Removed`, `outline(subject) -> SubjectOutline`. CLI: `groundly subjects` (one line per subject: name, title, materials, unavailable sources; broken subjects to stderr with their error); `groundly title SUBJECT TITLE`; `groundly remove SUBJECT [-y]` (prompt `Remove {subject}? Its index, questions and progress are deleted; linked folders are not touched. [y/N]`).

- [ ] **Step 1: Write the failing tests**

```python
async def test_one_broken_subject_does_not_hide_the_others(core, tmp_path): ...
    # two subjects; corrupt one's sources.toml -> GET /api/subjects lists the other and names the broken one

async def test_outline_keeps_the_folder_tree(core, tmp_path): ...
    # corpus -> [Labs/(README.md, scan-clock.png), Lectures/(01-processes.pdf, 02-memory.pdf)] with pages

async def test_title_is_a_label_never_an_id(core): ...  # search by title -> 404 naming the subject form

async def test_remove_leaves_the_linked_folder_byte_identical(core, tmp_path):  # tests/security
    before = _tree_digest(corpus); remove; assert _tree_digest(corpus) == before
    assert not (home / "subjects/demo").exists()

async def test_the_relay_lists_the_servers_tools(core): ...
    # names == ["search", "list_subjects", "outline"] online and offline, same input schemas

def test_subjects_lists_titles_and_unavailable_sources(cli_env): ...  # tests/cli: title shown; deleted source folder -> "unavailable: corpus"
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server tests/integration tests/relay tests/cli tests/client tests/security -q` — Expected: FAIL.
- [ ] **Step 3: Implement** commands, queries, routes, tools, relay offline tools, client and CLI.
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps packages tests
git commit -m "feat(subjects): list, title, remove and outline over HTTP, MCP and the CLI"
```

### Task 8: Page — subject list and unavailable hits

**Files:**
- Create: `apps/web/src/lib/subjects/SubjectList.svelte`
- Modify: `apps/web/src/routes/+page.svelte`
- Regenerate: `apps/web/openapi.json`, `apps/web/src/lib/api/schema.d.ts`, `apps/server/src/groundly_server/static/`
- Test: `tests/integration/test_page.py`, `tests/architecture/test_openapi_drift.py` (existing, must pass)

**Interfaces:**
- Consumes: `GET /api/subjects` (`SubjectList`), `SearchHit.available`, `SearchHit.source`.
- `SubjectList.svelte` (props: `onpick: (name: string) => void`): TanStack query `["subjects"]`; each row shows name, title, materials count and a "source unavailable" note per unavailable source; broken subjects show their error; clicking a row calls `onpick`, which fills the search form's subject. Hits render an `unavailable` badge when `available` is false. All text through Svelte text interpolation (no `{@html}`).

- [ ] **Step 1: Extend `tests/integration/test_page.py`**: `test_the_committed_build_lists_subjects_route` asserting the built JS references `/api/subjects` (the existing page test reads `static/`).
- [ ] **Step 2: Run** `uv run --locked pytest tests/integration/test_page.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement the component; regenerate OpenAPI, types and the build** (Global Constraints commands); `pnpm exec vp lint && pnpm exec vp fmt --check && pnpm run check` in `apps/web`.
- [ ] **Step 4: Run** `uv run --locked pytest tests/integration/test_page.py tests/architecture -q` — Expected: PASS. Open the page against `groundly start` in the browser pane: index the fixture copy, see the subject, search, pick a hit.
- [ ] **Step 5: Commit**

```bash
git add apps/web apps/server/src/groundly_server/static tests/integration/test_page.py
git commit -m "feat(web): subject list and unavailable hits on the page"
```

### Task 9: Step 1 acceptance and parity

**Files:**
- Modify: `tests/e2e/test_acceptance.py`
- Modify: `docs/v2/parity.md`
- Test: `tests/e2e/test_acceptance.py` (slow)

**Interfaces:**
- Consumes: everything above. The e2e fixture copies `tests/fixtures/corpus` to `tmp / "corpus"` once per module.

- [ ] **Step 1: Rewrite the slow tests** to Phase 2's acceptance 1–4 and 6 (5 comes in Task 16): `test_1_index_links_the_tree_and_cites_the_source` (`groundly index demo <copy>` prints `linked corpus`; `outline` over the relay shows `corpus → Labs, Lectures`; first search hit starts with `1. groundly://demo/corpus/Lectures/01-processes.pdf#page=3`); `test_2_a_second_readme_gets_its_own_uri`; `test_3_editing_one_file_reprocesses_only_it` (append a line to `Labs/README.md`; the second index prints exactly one `indexed` line); `test_4_a_deleted_file_is_unavailable_but_searchable`; `test_6_remove_leaves_the_folders_identical`. Keep the trace test (`test_4_one_trace_spans_core_and_rag`, renumber to `test_7_…`).
- [ ] **Step 2: Run** `uv run --locked pytest -m slow -q` — Expected: PASS (real bge-m3; minutes).
- [ ] **Step 3: Update `docs/v2/parity.md`**: `list_subjects` → `ported` with `tests/integration/test_core_paths.py::test_one_broken_subject_does_not_hide_the_others`; `groundly list` → `redesigned` (test `tests/cli/test_cli.py::test_subjects_lists_titles_and_unavailable_sources`); `groundly title` → `ported`; `groundly remove` and `groundly drop` → `redesigned` with `tests/security/test_linked_folders.py::test_remove_leaves_the_linked_folder_byte_identical`; `GET /api/subjects` → `ported`. Use the exact test names you wrote. Run `uv run --locked pytest tests/architecture/test_parity_matrix.py -q` — PASS.
- [ ] **Step 4: Run every check in Global Constraints** — Expected: all clean.
- [ ] **Step 5: Commit**

```bash
git add tests/e2e docs/v2/parity.md
git commit -m "test: prove Phase 2 step 1 end to end and record it in the parity matrix"
```

---

## Step 2 — the job manager

### Task 10: Jobs domain and `jobs.db`

**Files:**
- Create: `apps/server/src/groundly_server/modules/jobs/{__init__,domain,ports,adapters,application}.py` (`application.py` empty until Task 13)
- Modify: `pyproject.toml` (import-linter "Core module layers" containers += `groundly_server.modules.jobs`)
- Test: `tests/server/test_jobs_domain.py`, `tests/server/test_jobs_store.py`

**Interfaces:**
- Produces (domain): `JobState = Literal["queued","running","succeeded","failed","interrupted","cancelling","cancelled"]`; `FINISHED = frozenset({"succeeded","failed","interrupted","cancelled"})`; `SERVER_STOPPED = "server stopped"`; `CORE_EXITED = "Core exited unexpectedly"`; `@dataclass Job(kind: Literal["index"], subject: str, sources: list[str] | None, state: JobState = "queued", created_at: str = "", started_at: str | None = None, finished_at: str | None = None, retry_of: int | None = None, error: str | None = None, reason: str | None = None, id: int | None = None)` with methods `start(now)`, `request_cancel(now) -> bool` (queued → cancelled and returns False; running → cancelling and returns True; cancelling or finished → unchanged, False), `finish(now, *, stopped_on_cancel: bool)` (running/cancelling → succeeded, or cancelled when `stopped_on_cancel`), `fail(now, error)`, `interrupt(now, reason)` (queued/running/cancelling → interrupted); any other transition raises `InvalidTransition(job_id, state, action)`; `merge_sources(a: list[str] | None, b: list[str] | None) -> list[str] | None` (None means all sources and wins; otherwise sorted union); errors `JobNotFound(job_id)`, `NotRetryable(job_id, state)` ("job {id} is {state} — only failed, interrupted or cancelled jobs can be retried"), `RetryRefused(job_id, queued_id, subject)` ("job {queued} is already queued for {subject} — it will pick up the same changes").
- Produces (port): `class JobStore(Protocol)`: `async def add(self, job: Job) -> Job`, `async def save(self, job: Job) -> None`, `async def get(self, job_id: int) -> Job | None`, `async def recent(self, limit: int = 50) -> list[Job]` (newest first), `async def unfinished(self) -> list[Job]`, `async def add_item(self, job_id: int, outcome: FileOutcome, at: str) -> None`, `async def items(self, job_id: int) -> list[FileOutcome]`.
- Produces (adapter): `SqlJobStore(path: Path)` on `home / "jobs.db"`, schema version 1: `jobs` (columns as `Job`, `sources` as JSON text or NULL) and `job_items(job_id, seq, source, relative_path, status, pages, chunks, error, at)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_lifecycle_records_what_happened():
    job = Job("index", "os", None); job.start("t1"); assert job.request_cancel("t2") is True
    job.finish("t3", stopped_on_cancel=False); assert job.state == "succeeded"   # cancel lost the race

def test_a_queued_cancel_never_reaches_the_service():
    job = Job("index", "os", None); assert job.request_cancel("t") is False and job.state == "cancelled"

def test_finished_jobs_never_change(): ...  # every action on each FINISHED state raises InvalidTransition except request_cancel (returns False, unchanged)

def test_merge_sources(): assert merge_sources(["b"], ["a", "b"]) == ["a", "b"] and merge_sources(["a"], None) is None

async def test_store_round_trip_and_unfinished(tmp_path): ...  # add, save, items order, unfinished() returns queued/running/cancelling only
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_jobs_domain.py tests/server/test_jobs_store.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests and `lint-imports` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/server/src/groundly_server/modules/jobs pyproject.toml tests/server/test_jobs_*.py
git commit -m "feat(jobs): job lifecycle and jobs.db history"
```

### Task 11: RAG `/index` streams outcomes and honours cancel

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/rag.py`
- Modify: `services/rag/src/groundly_rag/app.py`
- Modify: `apps/server/src/groundly_server/infra/rag.py`
- Modify: `apps/server/src/groundly_server/modules/indexing/ports.py`
- Test: `tests/rag/test_app.py`, `tests/contracts/test_http_rag.py`

**Interfaces:**
- Produces (contracts): `RagIndexRequest(subject, representation="default", operation: str, files: list[RagFile])` (`operation` matches `^[A-Za-z0-9-]{8,64}$`); `RagIndexDone(done: Literal[True], cancelled: bool)`; `RagIndexEvent = RagFileOutcome | RagIndexDone` (a `TypeAdapter` named `RAG_INDEX_EVENT` in `rag.py`); `RagCancelResponse(found: bool)`.
- Produces (service): `POST /index` → `StreamingResponse(media_type="application/x-ndjson")`, one `RagFileOutcome` JSON line per file after its commit, then one `RagIndexDone` line. A per-operation `threading.Event` is checked before each file; `cancelled` is true only when files were left unprocessed. A closed client connection sets the event. `POST /index/{operation}/cancel` → `RagCancelResponse`. A second `/index` with a running `operation` id → 409.
- Produces (Core port `RagIndexer`): `def index(self, request: RagIndexRequest) -> AsyncIterator[RagFileOutcome | RagIndexDone]`; `async def cancel(self, operation: str) -> None`. `HttpRag.index` uses `client.stream`, validates each line with `RAG_INDEX_EVENT`, and raises `RagFailed("the RAG service stopped before finishing the run")` when the stream ends without a `RagIndexDone`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_outcomes_stream_one_per_file_then_done(rag_client): ...
    # 3 stub files -> 3 outcome lines then {"done": true, "cancelled": false}

async def test_cancel_after_a_commit_keeps_that_file(rag_client): ...
    # stub extractor blocks on file 1 until the test cancels, then releases
    # -> lines: outcome(file1, indexed), done(cancelled=true); file1's chunks searchable; file2 absent

async def test_a_cancel_after_the_last_file_reports_not_cancelled(rag_client): ...

async def test_core_names_a_stream_that_ends_early(): ...  # MockTransport returning one outcome line, no done -> RagFailed
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/rag tests/contracts -q` — Expected: FAIL.
- [ ] **Step 3: Implement** (the extraction loop stays on a worker thread and hands lines to the response through an `asyncio.Queue` via `loop.call_soon_threadsafe`). `SourceIndexer` from Task 5 is adapted to consume the stream (collecting outcomes as before) so step 1 behavior and tests stay green.
- [ ] **Step 4: Run** `uv run --locked pytest -m "not slow" -q` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add packages/contracts services/rag apps/server tests
git commit -m "feat(rag): stream per-file outcomes and stop after the current file on cancel"
```

### Task 12: `SourceIndexer` reports each outcome and passes cancel through

**Files:**
- Modify: `apps/server/src/groundly_server/modules/indexing/application.py`
- Test: `tests/server/test_handlers.py`

**Interfaces:**
- Consumes: Task 11 `RagIndexer.index` stream and `cancel`.
- Produces: `@dataclass(frozen=True) IndexRun(result: IndexResult, stopped_on_cancel: bool)`, exported from `groundly_server.modules.indexing`; `SourceIndexer.run(self, subject: str, sources: list[str] | None, on_outcome: Callable[[FileOutcome], Awaitable[None]] | None = None, cancel: asyncio.Event | None = None) -> IndexRun` (replacing Task 5's `-> IndexResult`); `IndexSources` returns `run(...).result`. Order per file: `store.save` of that file's material (its own unit of work) **then** `on_outcome`. Unchanged/missing/returned outcomes are saved and reported before the RAG call. One `operation` id (`uuid4().hex`) per run. When `cancel` is set, a watcher task calls `rag.cancel(operation)` once and the stream is read to its end.
- This structurally satisfies the jobs port `IndexExecutor` defined in Task 13.

- [ ] **Step 1: Write the failing tests**

```python
async def test_each_outcome_is_saved_before_it_is_reported(tmp_path): ...
    # on_outcome asserts store already holds that material

async def test_cancel_is_forwarded_once_and_committed_files_are_kept(tmp_path): ...
    # FakeRag streams file1, waits until cancel(op) is called, then done(cancelled=True)
    # -> run.stopped_on_cancel True; file1 saved; rag.cancelled == [op]

async def test_a_committed_but_unrecorded_file_is_reprocessed_next_time(tmp_path): ...
    # make store.save raise once after FakeRag "commits" file1 -> next run plans file1 as NEW/MODIFIED
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_handlers.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run --locked pytest tests/server -q` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/server tests/server
git commit -m "feat(indexing): record and report each file as it commits; forward cancel"
```

### Task 13: `JobRunner` — queue, coalescing, cancel, retry, reconciliation

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/application.py`, `ports.py`, `__init__.py`
- Modify: `apps/server/src/groundly_server/container.py`, `app.py`
- Test: `tests/server/test_job_runner.py`

**Interfaces:**
- Consumes: Task 10 `Job`, `JobStore`, errors; Task 12 `SourceIndexer.run` (as `IndexExecutor`).
- Produces (port): `class IndexExecutor(Protocol): async def run(self, subject: str, sources: list[str] | None, on_outcome: Callable[[FileOutcome], Awaitable[None]] | None = None, cancel: asyncio.Event | None = None) -> IndexRun` — `IndexRun` is imported from `groundly_server.modules.indexing` (public API).
- Produces: `class JobRunner(store: JobStore, executor: IndexExecutor, now: Callable[[], str] = _utc_now)`:
  - `async def start(self) -> None` — every `store.unfinished()` job → `interrupt(now, CORE_EXITED)`; then starts one worker task.
  - `async def enqueue_index(self, subject: str, sources: list[str] | None, retry_of: int | None = None) -> Job` — if the subject has a queued job: `merge_sources`, save, return it; else add a job and put its id on the `asyncio.Queue`.
  - `async def cancel(self, job_id: int) -> Job` — `request_cancel`; True → set the running job's `asyncio.Event`; idempotent.
  - `async def retry(self, job_id: int) -> Job` — `NotRetryable` unless failed/interrupted/cancelled; `RetryRefused` if the subject has a queued job; else `enqueue_index(subject, job.sources, retry_of=job_id)`.
  - `def active(self, subject: str) -> tuple[int, str] | None` — the running or queued job's id and state.
  - `async def shutdown(self, reason: str = SERVER_STOPPED) -> None` — interrupt every queued, running and cancelling job with `reason`, cancel the worker task without awaiting the current file.
  - Worker: `start` → `executor.run(..., on_outcome=store.add_item wrapper, cancel=event)` → `finish(stopped_on_cancel=run.stopped_on_cancel)`; a raised domain or RAG error → `fail(now, str(exc))`; `asyncio.CancelledError` → re-raised (shutdown already recorded the job).
- Mediary messages (in `application.py`): `@command EnqueueIndex(Command[Job])(subject, sources: tuple[str, ...] | None)`, `@command CancelJob(Command[Job])(job_id)`, `@command RetryJob(Command[Job])(job_id)`, `@query ListJobs(Query[list[Job]])(limit: int = 50)`, `@query GetJob(Query[tuple[Job, list[FileOutcome]]])(job_id)`; handlers delegate to `JobRunner` / `JobStore`.
- Composition: `CoreProvider` provides `SqlJobStore(home / "jobs.db")` as `JobStore`, `SourceIndexer` as `IndexExecutor`, and `JobRunner` (APP scope). `app.py` lifespan: `runner = await container.get(JobRunner)`; `await runner.start()` before yield; `await runner.shutdown()` after.

- [ ] **Step 1: Write the failing tests** (in-memory `JobStore` fake in `tests/server/fakes.py`; a scripted executor whose `run` waits on events the test controls)

```python
async def test_one_running_one_queued_and_a_third_request_joins_the_queue(): ...
    # enqueue os(["a"]) -> running; enqueue os(["b"]) -> queued id Q; enqueue os(None) -> returns Q with sources None

async def test_cancel_after_a_commit_keeps_it_and_records_cancelled(): ...

async def test_cancel_losing_to_completion_records_succeeded(): ...

async def test_cancel_is_idempotent_and_never_touches_a_finished_job(): ...

async def test_unfinished_jobs_at_start_become_interrupted_and_do_not_run(): ...
    # store has queued + running + cancelling jobs; start(); all interrupted, reason CORE_EXITED; executor never called

async def test_shutdown_interrupts_without_waiting_for_the_current_file(): ...
    # executor blocks forever; shutdown() returns within 1 s; job interrupted, reason SERVER_STOPPED

async def test_retry_links_rescans_and_is_refused_behind_a_queued_job(): ...

async def test_a_rag_failure_fails_the_job_with_its_cause(): ...  # executor raises RagUnavailable -> state failed, error names it

async def test_one_files_failure_never_aborts_the_job(): ...  # parity: v1 test_concurrent_failure_race_does_not_abort_run
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/server/test_job_runner.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** the runner, messages and composition.
- [ ] **Step 4: Run** `uv run --locked pytest -m "not slow" -q && uv run --locked --all-packages lint-imports --no-cache` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps/server tests/server
git commit -m "feat(jobs): queue with coalescing, cancel, retry and crash reconciliation"
```

### Task 14: Jobs over HTTP, the client and the CLI; remove waits for jobs

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/api.py`
- Modify: `apps/server/src/groundly_server/hosts/api.py`, `container.py`
- Modify: `apps/server/src/groundly_server/modules/subjects/application.py`, `ports.py`, `domain.py` (`SubjectBusy`, `ActiveJobs`)
- Modify: `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`
- Test: `tests/integration/test_jobs_http.py`, `tests/client/test_client.py`, `tests/cli/test_cli.py`, `tests/server/test_subject_commands.py`

**Interfaces:**
- Produces (contracts): `JobState` (its own `Literal` of the seven states; contracts never import Core); `JobInfo(id: int, kind: Literal["index"], subject: str, sources: list[str] | None, state: JobState, created_at: str, started_at: str | None, finished_at: str | None, retry_of: int | None, error: str | None, reason: str | None, linked: str | None = None)`; `JobDetail(JobInfo)` with `items: list[FileOutcome]`; `JobList(jobs: list[JobInfo])`.
- Routes: `POST /api/subjects/{subject}/index` (`IndexBody`) → `202` `JobInfo` (`LinkSource` when `path`, then `EnqueueIndex`; `linked` set when the source was created; link errors stay 4xx); `GET /api/jobs` → `JobList`; `GET /api/jobs/{job_id}` → `JobDetail`; `POST /api/jobs/{job_id}/cancel` (`Empty`) → `JobInfo`; `POST /api/jobs/{job_id}/retry` (`Empty`) → `JobInfo`. Errors: `JobNotFound` 404, `NotRetryable`/`RetryRefused`/`SubjectBusy` 409. `IndexSources` and its handler are deleted.
- Produces (subjects): `class ActiveJobs(Protocol): def active(self, subject: str) -> tuple[int, str] | None` (satisfied by `JobRunner`); `SubjectBusy(subject, job_id, state)` — "{subject} has job {id} {state} — wait for it or run `groundly jobs cancel {id}`"; `RemoveSubject` checks it first.
- Client: `index(...) -> JobInfo`, `jobs() -> JobList`, `job(job_id: int) -> JobDetail`, `cancel_job(job_id: int) -> JobInfo`, `retry_job(job_id: int) -> JobInfo` (the client treats 202 as success).
- CLI: `groundly index` prints `job {id} queued` (and `linked …`), then polls `job(id)` every 0.5 s printing each new item as Task 5 prints outcomes, until the state is finished; prints the summary line and the final state (with `error` or `reason`); exits 0 only for `succeeded` with no failed item. Ctrl-C prints `still running — groundly jobs cancel {id}` and exits 130. `groundly jobs` (newest 20: id, subject, state, counts); `groundly jobs cancel ID`; `groundly jobs retry ID` (follows the new job like `index`).

- [ ] **Step 1: Write the failing tests**

```python
async def test_index_returns_a_job_and_it_finishes(core, corpus): ...
    # POST -> 202 {"state": "queued"|"running", "linked": "corpus"}; poll GET /api/jobs/{id} -> succeeded; items list the files

async def test_concurrent_index_requests_make_one_running_and_one_queued(core, corpus): ...
    # gate the RAG stub; two POSTs (page Origin and none) -> distinct states running/queued; third -> same id as the queued

async def test_remove_is_refused_while_a_job_runs(core, corpus): ...  # 409 naming the job

def test_index_follows_the_job_and_exits_with_its_outcome(cli_env): ...   # tests/cli, client against an in-process Core
def test_ctrl_c_stops_following_and_names_the_cancel_command(cli_env): ...
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/integration tests/client tests/cli tests/server -q` — Expected: FAIL.
- [ ] **Step 3: Implement.** Update Task 5's integration and e2e callers to wait for the job (helper `wait_job(client, job_id)` in `tests/conftest.py`).
- [ ] **Step 4: Run** `uv run --locked pytest -m "not slow" -q` — Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add apps packages tests
git commit -m "feat: indexing runs as a job; jobs over HTTP, the client and the CLI"
```

### Task 15: Page — jobs panel and re-index

**Files:**
- Create: `apps/web/src/lib/jobs/JobsPanel.svelte`
- Modify: `apps/web/src/lib/subjects/SubjectList.svelte` (re-index button), `apps/web/src/routes/+page.svelte`
- Regenerate: OpenAPI, types, static build (Global Constraints)
- Test: `tests/integration/test_page.py`

**Interfaces:**
- Consumes: Task 14 routes.
- `JobsPanel.svelte`: query `["jobs"]` on `GET /api/jobs` with `refetchInterval: (q) => q.state.data?.jobs.some(j => !FINISHED.has(j.state)) ? 1000 : false`; each job shows subject, state, `reason`/`error`, and expands to `GET /api/jobs/{id}` items (same interval rule) with per-file status; Cancel on queued/running jobs, Retry on failed/interrupted/cancelled; both `POST` with `{}` and invalidate `["jobs"]`. Re-index in `SubjectList` posts `{}` to `…/index` and invalidates `["jobs"]`. Refreshing the page shows the same jobs (state lives on the server).

- [ ] **Step 1: Extend `tests/integration/test_page.py`** with `test_the_committed_build_uses_the_jobs_routes` (built JS references `/api/jobs`).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement; regenerate; run `vp lint`, `vp fmt --check`, `pnpm run check`.**
- [ ] **Step 4: Run** `uv run --locked pytest tests/integration/test_page.py tests/architecture -q` — Expected: PASS. In the browser pane against `groundly start`: re-index the fixture copy, watch per-file progress, refresh mid-job, cancel from the CLI and see the page show cancelling → cancelled.
- [ ] **Step 5: Commit**

```bash
git add apps/web apps/server/src/groundly_server/static tests/integration/test_page.py
git commit -m "feat(web): jobs panel with live progress, cancel, retry and re-index"
```

### Task 16: Stop, crash and Phase 2 acceptance

**Files:**
- Modify: `apps/server/src/groundly_server/__main__.py` (only if the lifespan shutdown does not run on SIGTERM before `remove_start`)
- Modify: `tests/e2e/test_acceptance.py`, `tests/integration/test_core_process.py`
- Modify: `docs/v2/parity.md`
- Test: `tests/integration/test_core_process.py`, `tests/e2e/test_acceptance.py`

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the failing tests**

```python
def test_stop_during_a_job_records_interrupted_server_stopped(core_process, slow_corpus): ...
    # real Core process with the hash embedder and a stub extractor that sleeps per file
    # start index; groundly stop returns; next start: job interrupted, reason "server stopped"; committed files kept

def test_kill_9_during_a_job_is_interrupted_on_the_next_start(core_process, slow_corpus): ...
    # os.kill(pid, SIGKILL); groundly start; job interrupted, reason "Core exited unexpectedly"; not restarted
    # groundly jobs retry <id> -> succeeded; the second run sends only the files the first did not commit
```

Slow e2e: `test_5_a_job_survives_refresh_cancel_and_kill_9` covering acceptance 5 with the real model (cancel from the CLI while polling `GET /api/jobs/{id}` stands in for the page).

- [ ] **Step 2: Run** `uv run --locked pytest tests/integration/test_core_process.py -q` — Expected: FAIL.
- [ ] **Step 3: Make them pass** (the lifespan already calls `runner.shutdown()`; fix ordering in `__main__.py` only if the test shows the job left `running`).
- [ ] **Step 4: Run** `uv run --locked pytest -q` (slow included) and every check in Global Constraints — Expected: all PASS.
- [ ] **Step 5: Update `docs/v2/parity.md`**: high-risk row `tests/ingestion/test_pipeline.py::test_concurrent_failure_race_does_not_abort_run` keeps phase 2; `groundly index` row's tests add `tests/e2e/test_acceptance.py::test_5_a_job_survives_refresh_cancel_and_kill_9`. Run `tests/architecture/test_parity_matrix.py` — PASS.
- [ ] **Step 6: Commit**

```bash
git add apps/server tests docs/v2/parity.md
git commit -m "test: prove Phase 2 jobs across stop, kill -9 and retry"
```

- [ ] **Step 7: Review** the whole branch with the `security-reviewer` and `adversarial-reviewer` agents (AGENTS.md working rules); fix what they confirm.
