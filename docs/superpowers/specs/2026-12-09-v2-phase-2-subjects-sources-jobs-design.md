# v2 Phase 2 — subjects, linked sources and jobs

Parent: [v2 architecture](2026-12-09-v2-architecture-design.md). Depends on: [Phase 1](2026-12-09-v2-phase-1-end-to-end-path-design.md). Scope settled in the 2026-12-10 review session.

## Why

Phase 1 indexes a file or folder into an implicit subject, synchronously, keyed by a relative path that cannot tell two folders apart. Phase 2 gives subjects their real shape (named, titled, made of linked folders that keep their tree) and moves indexing into a persistent, cancellable job, which every later long operation reuses.

Like Phase 1, it is an end-to-end path, not a feature for students yet: it proves source identity and the job manager through every host (CLI, `/mcp`, page). A piece no Phase 2 path uses moves to the phase that does.

## Goals, non-goals, anti-goals

**Goals**
- A subject made of one or more linked folders, each with a stable name, whose files are cited as `groundly://<subject>/<source>/<relative-path>#page=N`.
- Re-indexing processes only what changed, and says what it skipped, reprocessed and found missing.
- Indexing runs as a job that survives a page refresh, can be cancelled from any host, and is recorded truthfully across cancels, stops and crashes.

**Non-goals (moved, see the table at the end)** — managed copies, per-folder `.groundly/` configuration, the shared memory permit, live SSE progress, the page's source-tree explorer, unlink and relink.

**Anti-goals**
- A citation that two files can share.
- A job record that claims something other than what happened (a cancel that lost the race recorded as cancelled, committed files unreported).
- Groundly writing to, moving or deleting anything inside a linked folder.

## Approaches

**Build order.** Three were considered:

| | Order | Trade-off |
|---|---|---|
| A | Jobs first (wrap today's indexing), then sources | Races built first; the index command, CLI output and jobs panel are reshaped twice |
| **B** | **Sources first (indexing stays synchronous), then jobs** | The citation change lands while little depends on it; the job manager wraps one stable command; races second, but their tests use a fake RAG port either way |
| C | Both in parallel sessions | Faster elapsed time; both tracks meet in the index command and the contracts, where the cancel guarantees live |

**Chosen: B** (the student's pick). Step 1 ends with synchronous source-aware indexing working through every host; step 2 wraps it in the job manager.

**Citation form.** Three were considered: (A) the source name as the first path segment; (B) one merged tree with clashing paths refused, as Phase 1 does; (C) an opaque source id. **Chosen: A** (the student's pick). B makes two repositories with a root `README.md` unlinkable to one subject; C is unreadable for students and agents.

## Step 1 — subjects and sources

### Subjects
- The name is the ID, from the strict character set (decision 42); the title is a label, never accepted in its place. A subject is created by its first `index`; there is no separate create command.
- `~/.groundly/subjects/<name>/manifest.json` (name, title, created time, format version) is the discovery record. Core lists subjects by reading manifests; there is no registry database. A folder under `subjects/` without a manifest is not a subject: indexing into that name is refused with a message naming the folder (this catches Phase 1 development data).
- `manifest.json` and `sources.toml` are written atomically (temporary file, then rename).
- Commands and queries: list, set title, remove. Remove asks for confirmation (`-y` skips it), is refused while the subject has a job running or queued (the message names the job), asks the RAG service to drop the subject's representations (the service owns `index.db`), then deletes the rest of `subjects/<name>/` (from [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), by moving it to `transfers/` first, so a stop leaves nothing half removed). Linked folders are never touched. Job history for the subject stays.

### Sources
- Linking is done by the request, before any job exists: the folder checks, name and nesting refusals answer immediately (HTTP 4xx, CLI error), and `manifest.json` and `sources.toml` are written then. A link whose job is later cancelled stays linked; the next `index` indexes it.
- `groundly index <subject> <folder>` links the folder if it is new and indexes it; if the folder is already a source of that subject, it re-indexes that source only. `groundly index <subject>` re-indexes every source. A file path (not a folder) is refused with a message saying to link its folder.
- The folder path is resolved once at link time (symlinks in the given path resolved) and stored absolute.
- **Source name**: defaults to the folder's basename with every character outside `[A-Za-z0-9_-]` replaced by `-` (runs collapsed, leading/trailing `-` dropped; empty becomes `source`); printed at link time; `--name` overrides. A name already used in the subject is refused with a message suggesting `--name`. A source is never renamed: its name is part of every citation.
- Within a subject, a folder inside an already-linked source, or containing one, is refused, so no file belongs to two sources. Other subjects are not consulted: the same folder may be a source of two subjects. Folders are compared by file identity (device and inode), so a case variant on a case-insensitive disk or a symlinked alias is the same folder. A folder that contains Groundly's home folder, or lies inside it, is refused.
- `sources.toml` lists sources: name, mode (`linked` only in this phase), absolute path. It is the only record of which sources exist and where; `subject.db` has no sources table, and its materials carry their source's name. It is validated on load (strict names, unique, absolute paths, no nesting), and a malformed file refuses the subject's operations with the faulty entry named. Absolute paths are local only and never exported.
- Editing a path in `sources.toml` by hand is not a supported command, but it is safe: the next scan compares content, so an unrelated folder shows up as missing and new or modified files, never as the old files. Materials whose source is no longer listed are reported as belonging to an unavailable source; their knowledge stays.

### Material identity and the scan
- Material identity: source name + relative path (POSIX separators). Revision: sha256 of content.
- The walk keeps Phase 1's rules: hidden files and folders and the built-in list (`node_modules`, `venv`, `dist`, `build`, `__pycache__`, `target`) are not entered; symlinks are never followed and are reported as skipped with that reason. Relative paths come from the walk itself, so `..` never appears; a path that would resolve outside the source root is refused with a specific message (defense in depth).
- A scan compares the folder with `subject.db` and classifies each file:

| Class | Rule | Action |
|---|---|---|
| new | not in `subject.db` | index |
| modified | sha256 differs | index (the RAG service replaces the file's chunks) |
| unchanged | same sha256, last outcome indexed or skipped | skip |
| retry | same sha256, last outcome failed | index |
| missing | in `subject.db`, not on disk | mark unavailable; chunks stay |
| returned | was unavailable, back with the same sha256 | mark available; no reprocessing |

- Hashing is skipped when a file's size and modification time (nanoseconds) match the row: it counts as unchanged without being read, as git does. A tool that rewrites content while preserving both is not detected; that is the accepted ceiling.
- A moved or renamed file is one missing plus one new file (re-extracted).
- A source whose folder is gone (an unplugged drive) is reported unavailable and skipped; its files are not marked missing one by one, and its knowledge stays.
- The scan produces an indexing plan, computed separately from its execution, so a watcher or scheduler can produce plans later without touching the pipeline. The classification is plain domain logic.

### Storage
- `subject.db` restarts at schema version 1 (clean baseline): `subject`, `materials` (source name, relative path, sha256, size, modification time in nanoseconds, outcome status `indexed`/`failed`/`skipped`, `available` flag, pages, chunks, error, indexed time; unique on source + relative path). Phase 1's upgrade step is removed.
- The RAG service keys chunks by source name + relative path; chunk metadata carries both, so the folder tree is available as retrieval metadata (filters later; see the Phase 3 spec). `index.db` moves to schema version 2 for this; a version 1 `index.db` is refused by name.

### Search
- Hits carry the source in their URI and an `available` flag: true only when the material row is available and its source is listed in `sources.toml` with its folder present (checked at query time, one check per source). Unavailable hits stay searchable and are reported as unavailable; `list_subjects` and `outline` report availability by the same rule.
- Search keeps working while a job indexes the same subject.

### Hosts (step 1)
- CLI: `groundly subjects`, `groundly title <subject> "<title>"`, `groundly remove <subject> [-y]`, `groundly index …` (synchronous, per-file results).
- MCP: `list_subjects` (name, title, materials count, sources with availability); `outline` limited to the source tree (sources → folders → files with page counts, outcome and availability). The topic part of `outline` comes in Phase 6. No indexing tool: indexing stays with the student.
- Page: subject list with titles, materials count and source availability; search hits show unavailability.
- Write routes keep Phase 1's perimeter (Host allowlist, page Origin, JSON body).

## Step 2 — the job manager

### Jobs
- Module `jobs` in Core; history in `~/.groundly/jobs.db` (SQLAlchemy, its own unit of work, WAL and `busy_timeout`).
- Each job records id, kind (`index` in this phase), subject, the request (sources to index), state, created/started/finished times, per-file items (material, outcome, error, time), an outcome summary derived from those items (never stored), an error for a failed job, the reason for an interrupted one, and for a retry the job it retries.
- States: queued, running, succeeded, failed, interrupted, cancelling, cancelled.
  - **succeeded**: ran to the end, even if some files failed (they are listed in the summary).
  - **failed**: could not run or continue (RAG service unreachable or exited, store error); the error names the cause.
  - **interrupted**: Core stopped or crashed while the job was queued, running or cancelling.
- History is kept in full; retention comes later.

### Queue
- One indexing queue for all subjects, one job at a time, FIFO, built on `asyncio`; no job framework.
- At most one queued job per subject, so one job can run and one can wait per subject. An index request for a subject that already has a queued job adds its sources to that job (the stored request becomes the union, which is what will run) and returns that job's id.
- `retry` of a job whose subject already has a queued job is refused, naming the queued job, which will pick up the same changes.
- `POST /api/subjects/{subject}/index` enqueues and returns the job id; the work runs in the job, never in the request.

### RAG streaming and cancellation
- `POST /index` takes an operation id and a list of (source name, relative path, absolute path), and streams one outcome per file as it commits. The revision stays in Core: the sha256 recorded in `subject.db`. A file edited between hashing and extraction is redone on the next scan, which sees its size or modification time change. Carrying the revision to the RAG service is deferred to Phase 6 evidence snapshots.
- Cancel a queued job: it becomes cancelled at once. Cancel a running job: it becomes cancelling; Core asks the RAG service to stop that operation as soon as the service has accepted the run (its response headers), so a cancel during the first file stops before the second; the service finishes and commits the current file, ends the stream, and Core records every outcome it received. A cancel that loses the race to the last file records succeeded. A closed connection (Core gone) stops the operation the same way.
- Core records each file's outcome in `subject.db` as it arrives (one unit of work per file outcome), so an interruption keeps every committed file.
- If Core dies after the RAG service committed a file but before Core recorded it, the next scan sees a revision mismatch and reprocesses that file; replacing a file's chunks is idempotent.

### Stop, crash and retry
- `groundly stop` does not wait for the current file. Core marks its running, cancelling and queued jobs interrupted (reason: server stopped), then exits; committed files stay. From [`safe-files`](2026-12-25-v2-phase-safe-files-design.md), the command returns once Core and its services have ended, and other work is cut off as in a crash.
- Startup reconciliation: a job left queued, running or cancelling by a crash (`kill -9`) becomes interrupted (reason: Core exited unexpectedly). Nothing restarts on its own.
- `retry` is allowed for failed, interrupted and cancelled jobs; it creates a new job linked to the old one and scans again (it does not replay the old file list).

### Hosts (step 2)
- HTTP: list jobs, read one job with its items, cancel, retry.
- CLI: `groundly index …` enqueues, then follows the job by polling and prints each file as it completes; it exits 0 when the job succeeded with no failed files, non-zero otherwise. Ctrl-C stops following, leaves the job running and prints `groundly jobs cancel <id>`. `groundly jobs`, `groundly jobs cancel <id>`, `groundly jobs retry <id>`.
- Page: a re-index button per subject (all its sources; linking a new folder stays with the CLI, since a browser cannot supply a folder path) and a jobs panel with per-file progress, cancel and retry, polling about once a second while a job is queued, running or cancelling (TanStack Query refetch interval). No SSE in this phase.
- Job progress lives in `jobs.db`; hosts read state, so no notification consumer is added. Phase 1's failure-isolated publish strategy stays as built.

## Tests (high-risk first)

- Cancellation race: a cancel arriving after a file's commit keeps that file and reports it; a cancel losing to completion records succeeded; a queued job's cancel never reaches the RAG service.
- Crash and stop: a queued, running or cancelling job in `jobs.db` at startup becomes interrupted and is not restarted; `groundly stop` during a job records interrupted with the server-stopped reason; retry links to the old job and rescans.
- Committed-but-unrecorded file: simulated by dropping Core's record of a committed outcome; the next scan reprocesses it.
- Path safety: symlinks are not followed; a nested or containing folder is refused; a malformed `sources.toml` is refused with the faulty entry named; all with specific messages.
- Scan classification over a copy of the fixture tree after edits, additions, deletions, a returned file, a previously failed file, and a missing source folder.
- Citations: two sources that each contain `README.md` produce two distinct URIs; a source name clash is refused; default name derivation.
- Subject removal never touches a linked folder (hash the folder before and after) and is refused while a job is queued or running.
- Concurrent CLI and page index requests on the same subject produce one running job and one queued; a third request returns the queued job.
- v1's `test_concurrent_failure_race_does_not_abort_run` intent (parity matrix): one file's failure never aborts the job.

## Acceptance

1. `groundly index demo <copy of tests/fixtures/corpus>` links it as source `corpus`; `outline` shows `corpus` → `Lectures/`, `Labs/`; a search hit cites `groundly://demo/corpus/Lectures/<file>#page=N` with the right page.
2. Linking a second folder that also holds a `README.md` makes both searchable under distinct URIs.
3. Editing one file and re-running `groundly index demo` reprocesses only that file; the job's items say which were unchanged.
4. Deleting a file marks it unavailable; its existing hits stay searchable and are reported as unavailable.
5. A job survives a page refresh, can be cancelled from the CLI while the page shows it, and after `kill -9` of Core shows as interrupted on the next `groundly start`; `groundly jobs retry` finishes it.
6. `groundly remove demo -y` leaves the linked folders byte-identical.

## Moved out of this phase

| Piece | To | Why |
|---|---|---|
| `--copy` managed copies under `materials/` | 9 | Only import bundles need managed storage |
| `<folder>/.groundly/config.toml` and `.groundly/ignore` | 5 | A trust boundary needing its own tests; no feature needs it yet; lands with the OCR adapters (moved from 3 by the Phase 3 spec) |
| Shared memory-heavy permit | 5 | With one queue there is nothing to share |
| SSE progress and job notifications | 8 | Per-file progress changes every few seconds; run streams first need a stream |
| Page source-tree explorer (`/s/{subject}`) | 3 | Lands with the material view and `get_page` |
| Unlink one source, relink a moved folder | later | Nothing needs them yet |
| Detecting moves by content hash | later | A move costs one re-extraction |

Also not in this phase: filesystem watching, multiple representations per subject (one `default` only), sparse/BM25/fusion, ACP queues, thesis measurements (the edit-one-file re-index can be measured with `bench/` later).

## Left to the builder

- Exact HTTP routes and DTO field names, within the contracts rules.
- The RAG cancel call's shape and the stream's framing (NDJSON or similar).
- `jobs.db` table layout and the per-file item granularity in storage.
- The CLI's polling interval and output format.
