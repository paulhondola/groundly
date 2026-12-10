# v2 Phase 2 — subjects, linked sources and jobs

Parent: [v2 architecture](2026-12-09-v2-architecture-design.md). Depends on: [Phase 1](2026-12-09-v2-phase-1-end-to-end-path-design.md).

## Why

Phase 1 indexes a file into an implicit subject, synchronously. Phase 2 gives subjects their real shape (named, titled, made of linked folders that keep their tree) and moves indexing into a persistent, cancellable job, which every later long operation (OCR comparisons, ACP runs, export) reuses.

## Scope

### Subjects
- Commands and queries: create, list, set title, remove. The name is the ID, from v1's strict character set (decision 42); the title is a label shown beside it and never accepted in its place.
- `~/.groundly/subjects/<name>/manifest.json` is the discovery record; Core lists subjects by reading manifests, with no registry database.
- Removing a subject deletes only Groundly-owned data (`subject.db`, `progress.db`, representations, managed copies) after confirmation (`-y` skips it), never linked files.

### Sources
- `groundly index <subject> <folder>` links the folder as a source (default) and indexes it; `--copy` makes a managed copy under `materials/`; `groundly index <subject>` re-indexes all registered sources.
- `sources.toml` lists sources: id, name, mode (`linked`/`managed`), absolute path for linked ones. Absolute paths are local only and never exported.
- Optional `<folder>/.groundly/config.toml` (versioned; include/exclude globs; `respect_gitignore`) and `<folder>/.groundly/ignore` (gitignore syntax). Validated before use; unknown keys are rejected with the key named; it cannot reference paths outside its folder, install models or run anything. Defaults exclude `.git/`, `node_modules/`, `.venv/`, build outputs.
- Material identity: source id + relative path (POSIX separators). Revision: sha256 of content. Paths that escape the source root (symlinks out, `..`) are refused.

### Scanning and indexing plan
- A scan compares the folder with `subject.db` and classifies each file: new, modified, unchanged, missing.
- New and modified files are sent to the RAG service; unchanged are skipped; missing files are marked unavailable (their index entries stay; affected evidence is flagged in Phase 6). A missing source folder keeps all knowledge and is reported as unavailable.
- The plan is computed separately from its execution, so a watcher or scheduler can produce plans later without touching the pipeline.

### Job manager
- Module `jobs` in Core; history in `~/.groundly/jobs.db` (SQLAlchemy, its own unit of work).
- States: queued, running, succeeded, failed, interrupted, cancelling, cancelled. Each job records kind, subject, created/started/finished times, per-item progress, outcome summary and, for a retry, the job it retries.
- Queues: indexing (one at a time), plus one shared permit for memory-heavy work that later queues will also take. `asyncio` queues and semaphores; no job framework.
- Cancellation: a request marks the job cancelling and tells the RAG service to stop after the current file; work committed before the stop stays and is reported. A cancel that loses the race to completion records succeeded.
- Startup reconciliation: jobs left running by a crash become interrupted; nothing restarts on its own; `retry` creates a linked job.
- Progress reaches hosts as domain events (Mediary notifications, failure-isolated) relayed over SSE (`GET /api/jobs/{id}/events`) and polled by the CLI.
- Indexing runs in the job, not in the request: `POST /api/subjects/{subject}/index` returns the job id.

### RAG service additions
- `POST /index` accepts a list of (material id, relative path, absolute path, revision) and streams per-file outcomes, honoring a cancel call between files.
- Chunk metadata carries the source id and relative path, so the folder tree is available as retrieval metadata (used for filters in Phase 3).

### Hosts
- CLI: `groundly subjects`, `groundly title <subject> "<title>"`, `groundly remove <subject>`, `groundly index …` (follows the job's progress per file and exits with its outcome), `groundly jobs`, `groundly jobs cancel <id>`, `groundly jobs retry <id>`.
- MCP: `list_subjects` (name, title, materials count), `outline` limited to the source tree (sources → folders → files with page counts); the topic part of `outline` comes in Phase 6.
- Page: subject list with titles; a subject's source tree (read-only explorer); a jobs panel with live per-file progress and cancel.

## Tests (high-risk first)

- Cancellation race: cancel arriving after a file's commit keeps that file and reports it; cancel losing to completion records succeeded.
- Crash reconciliation: a running job in `jobs.db` at startup becomes interrupted and is not restarted.
- Path safety: symlink escaping the source, `..` segments, `.groundly/config.toml` pointing outside the folder are refused with specific messages.
- Scan classification over the fixture tree after edits, additions and deletions.
- Subject removal never touches a linked folder (checked by hashing the fixture folder before and after).
- Concurrent CLI and page index requests on the same subject produce one running job and one queued.

## Acceptance

1. Indexing the fixture tree (`Lectures/`, `Labs/`) links it, keeps its folder structure in `outline`, and search hits cite `groundly://<subject>/Lectures/<file>#page=N`.
2. Editing one fixture file and re-running `groundly index <subject>` reprocesses only that file.
3. Deleting a fixture file marks it unavailable; its existing hits stay searchable and are reported as unavailable.
4. A job survives a page refresh, can be cancelled from the CLI while the page shows it, and after `kill -9` of Core shows as interrupted on the next `groundly start`.
5. `groundly remove <subject>` leaves the linked folder byte-identical.

## Not in this phase

Filesystem watching, multiple representations per subject (one `default` representation only), knowledge-only versus self-contained export, sparse/BM25/fusion, ACP queues.
