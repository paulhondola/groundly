# Groundly v2 — architecture and rebuild design

Status: approved in discussion 2026-12-09, pending review of this document.
Sources: the Codex planning transcript (`docs/refactoring-draft.md` in the v1 checkout, never committed) and the 2026-12-09 review session that settled its open points. The v1 reference is `d4cc0fb`.
Map: [architecture-map.md](../../v2/architecture-map.md) draws these decisions with each part's phase.

## 1. Intent

The initial rebuild replaced v1 on `main`. Subsequent main phases merge directly into `main` from phase branches. The target is full study-loop parity before thesis submission (defense June/July 2027, `docs/v1/groundly-spec.md` §12).

Two things drive it:

1. **Extensibility is the research subject.** The thesis compares OCR engines and fusion strategies inside one RAG pipeline, and Groundly must accept a new engine or strategy without Core changes. MeMo and other knowledge systems must have a place to plug in later (doctorate scope), without being built now.
2. **The architecture is a graded thesis result.** Every pattern adopted here must be defensible by a concrete extension or guarantee it carries, and the thesis must be able to show that evidence.

## 2. Goals, non-goals, anti-goals

**Goals**
- Full v1 study loop on the new architecture: index, search, topic map, question gate, tests and grading on the page, page runs in the student's own agent, export/import.
- Two real implementations behind each thesis extension point: OCR (docling+RapidOCR and granite in the product, MinerU behind `groundly[research]`) and fusion (RRF and at least one more).
- Measured extensibility: adding the second implementation of an extension point changes only its adapter and its registration line. The diff is recorded as thesis evidence (the *extensibility check*).
- One server, started explicitly, that every host reaches.

**Non-goals (before the thesis)**
- Building MeMo or the `recall` tool, or running code questions. Nothing implements them, and no interface for them is in the code. (The Sandbox service is built in Phase 8 for agent runs; code runs may reuse it later.)
- Automatic change detection or filesystem watching (indexing stays explicit).
- Cross-subject index deduplication.
- Dynamic configuration forms (JSON Schema renderers).
- A message broker, gRPC, or remote workers.
- Third-party plugin discovery (entry points). Implementations are preinstalled and registered explicitly.

**Anti-goals** (would make v2 a failure even if it runs)
- Losing a v1 behavior by accident. Every v1 capability is either ported or retired on purpose in the parity matrix.
- Weakening a grounding, privacy or trust guarantee to fit a framework.
- A pattern that no running feature uses. Infrastructure is built only as far as a working path needs it.
- An extensibility claim that cannot be shown in a diff.

## 3. Constraints carried from v1

These v1 invariants stay binding; their wording at `d4cc0fb` (`.claude/rules/`, now `docs/v1/architecture/`) applies unless this document changes it.

- **Grounding.** Every `search` hit carries a citation (source, page or locator, heading path). Every stored question cites evidence that resolves. The question gate checks structure, then re-retrieves the item's text and requires one of its cited passages back. The topic gate chooses a node's sources itself and shows topicality only. Never call an answer key or a summary verified.
- **Trust layers.** Chunk text, imported content and user input are layer-3 data: delimited, quoted, inert. They enter the DOM as text nodes only.
- **Privacy.** `progress.db` is never exported and leaves only in a backup to a student-chosen folder. No telemetry, and the extraction process turns off ONNX Runtime's own. Traces never leave this computer: nothing exports them, no backup holds them, and no paired device reads them.
- **No key, no remote model (decision 37).** Unchanged until MeMo is built (see §5, group 4).
- **Embeddings pin.** `bge-m3` with `hf_revision` is the interchange contract. The engine (MLX on Apple Silicon, FlagEmbedding/torch elsewhere) stays within the recorded tolerance. On Apple Silicon no long-running process imports torch; docling extraction runs in a child process. With a CUDA device, both models run in fp16, and OCR runs on the GPU when the installed ONNX Runtime offers it. A page the GPU fails on fails its file; it is never indexed as blank.
- **Local exposure.** The server binds 127.0.0.1 by default; Tailscale is opt-in with v1's per-socket perimeter. Write routes refuse a foreign Origin and a body that isn't JSON. The routes only the page uses (answer checks and test submission from Phase 7, starting a run from Phase 8a) also refuse a missing Origin. The CLI's routes accept one, because the CLI sends none.
- **SQLite.** WAL and `busy_timeout` on every connection.
- **Failure messages** name the cause specifically.

## 4. Approaches considered for the rebuild

| | Approach | Trade-off |
|---|---|---|
| A | Foundation first, then vertical features (the transcript's plan) | Consistent infrastructure from day one; frameworks meet real behavior a phase late |
| **B** | **Thin end-to-end path first, then widen** | Every framework carries a real request in Phase 1; some infrastructure is revisited as features need more |
| C | Layer by layer | Nothing runs end to end until the end |

**Chosen: B.** For a thesis about the architecture, the strongest early evidence is that every adopted pattern carried a real Groundly operation. The transcript's Mediary and Dishka spikes ran in `/tmp` with fake models; Phase 1 tests them for real.

Also considered and rejected for the RAG boundary: RAG in-process behind a port (cheaper by about one phase). Rejected because an HTTP service lets an idle RAG process exit and free all model memory, and the incremental cost is mainly a supervisor (§5, group 3).

## 5. Decisions, by group

### Group 1 — Runtime and hosts

- **One server, started explicitly.** `groundly start` starts Core in the background and is the only thing that starts it. `groundly status` and `groundly stop` manage it. No login daemon, no auto-start.
- **Every host reaches that one server.** HTTP-capable hosts register `http://127.0.0.1:8765/mcp`. Stdio-only hosts register `groundly mcp`, a stdio relay (`apps/mcp`) built on FastMCP's `create_proxy` over a `StreamableHttpTransport`; it loads no model and holds no data.
- **No server running** → the relay's tools and every CLI verb fail with "Groundly isn't running — run `groundly start`".
- **The CLI is an HTTP client** of the server, using the handwritten Python client (`packages/client`). This deliberately breaks v1's standalone CLI.
- **ACP page runs use the same server, through two services (Phase 8).** The ACP bridge service launches the agent through the Sandbox service and holds the per-run token, which pins the subject and the flow's allowed tools and is revoked when the run ends. The agent never holds the token: it reaches Groundly through a `groundly mcp` stdio relay over a unix socket in the run's folder, on which the bridge listens and forwards to `/mcp` adding the token. The token lives in Core's memory only.
- **Core is the router; services are isolated.** Core holds the business state and rules and routes every operation through Mediary. Everything that computes, loads a model or runs an untrusted process is a service: the RAG service, the ACP bridge and the Sandbox service (Phase 8), later MeMo and an AST service. Each is a child process of Core on a private loopback port with its own token, started on demand. No host sees them.
- Desktop packaging (Tauri) stays possible: the frontend does not depend on how it is delivered.

### Group 2 — Internal architecture

- **Modular monolith** in `apps/server`. Every business module has the same layers: `domain` (rules, entities, value objects), `application` (commands, queries, handlers), `ports` (interfaces it needs), `adapters` (implementations). Small modules use single files (`domain.py`…) until they need packages. A module's `__init__.py` is its public API.
- **Interface ownership.** Inbound contracts are owned by the providing module; outbound ports by the consuming module. Adapters belong to their feature; technical primitives (DB session factory, HTTP client, tracing) are shared infrastructure. Implementations are chosen only in the composition root. A module reaches another only through its package API (messages, results, errors, domain values); what it needs from another module it declares as its own narrow port, which the provider implements structurally and the composition root wires (from Phase 3). One exception: grounding's storage adapter reads the `materials` table, from 5b1 `index_outcomes`, and from `index-presets` the table of a subject's indexes, directly, never writing them, because a gate's last check of a file and its commit must share one transaction, and the subject's index must be read together with the state of its files.
- **Typed CQRS through Mediary.** Hosts (HTTP routes, MCP tools, SSE) dispatch commands and queries and never call repositories. The Mediary pipeline carries the cross-cutting steps: an OTel span per operation and, from Phase 8, the per-run token check. Core contacts a service only from a handler Mediary dispatched. An endpoint starts a dispatch; Core's own triggers (the job runner, the idle timer) send internal commands (`RunIndexJob`, `RunImportJob`, `StartRun`, `StopIdleWorker`) that no host can send because no package exports them. Only Core's own process lifetime is outside Mediary; services die with Core.
- **Dishka** owns object lifetimes: app scope (settings, model and worker handles), request scope (units of work). Run tokens need no scope of their own: an app-scope registry issues them and revokes them when the run ends. Managers that own processes keep their own lifecycle; Dishka hands them out.
- **Domain events** go through Mediary's notifications, in-process. Consumers reconcile from state rather than trusting delivery (a missed event never corrupts state).
- **Each pattern must trace to a job.** If a pattern carries no running operation by the end of its phase, it is removed rather than kept "for later".

### Group 3 — Compute and jobs

- **The RAG service is an HTTP service from the start** (`services/rag`, FastAPI). It owns extraction (the docling worker becomes its child process), chunking, embeddings, reranking, its `index.db` and retrieval. Core never loads a model.
- **Supervisor (Phase 4).** Core starts alone. One supervisor runs a child process on demand: it starts on first use, callers that arrive together share that start, the child binds its own loopback port and reports it privately, and it stops when idle, on `groundly models unload` and with the server. Nothing stops a service that is working: an unload is refused, naming the work, and there is no draining state. A crash fails the affected operations, reads included, and only a later use starts a replacement. `groundly status` shows state, cause, process memory, loaded models and job counts; a probe never starts a service or keeps it alive.
- **Model lifecycle (Phase 4).** Core reads the global `config.toml` once at startup. RAG, embedder and reranker idle defaults are 900, 600 and 300 seconds; zero turns a timer off. The extraction worker, with OCR, ends with each index run.
- **Model distribution (Phase 4).** RAG owns the models under Groundly's private `models/`: a declared file list per model, each pinned to a commit and checked by digest. A model is installed exactly when its folder exists; there is no installation manifest. A short-lived fetch process downloads and converts, and is the only part of model work that uses the network; RAG and extraction load by path in offline mode. `groundly models` lists, installs, uninstalls and unloads the whole set; index jobs and searches fetch what is missing. No model operation touches a subject or another program's cache.
- **ACP bridge and Sandbox services (Phase 8).** The bridge owns agent profiles, binary checks, the permission seam and a neutral event stream (`GET /providers`, `POST /runs`, `GET /runs/{id}/events`, `POST /runs/{id}/stop`), and from 8b model catalogs and quota probes (`GET /providers/{id}/usage`); Core imports no ACP SDK. The Sandbox service confines each agent (Seatbelt on macOS from 8a, bubblewrap on Linux with an egress proxy in 8c). It closes the home folder and the temp folders, refuses writes outside what a launch opens, loopback, listening and foreign unix sockets (on macOS also all outbound IPv6, because Seatbelt does not recognise an IPv4-mapped spelling of a local address, so a run probably cannot reach its provider on an IPv6-only network), lets nothing outside it act for the agent (system services beyond the few that signing in takes, other programs, preferences, signals and other processes), and passes no inherited environment; an agent profile opens only the agent's own install and, for writing, what staying signed in takes, never the student's agent settings (Claude runs with a config folder of the run's own), and the Groundly home and linked folders can never be opened. On Linux (8c) the same promise is kept another way. Supported are Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL. The sandbox starts empty and holds only the system's own files, the Python that starts the agent and what a launch names, nothing of the student's is writable, a run has a network of its own where it may listen but nothing outside can connect, and it reaches only the hosts its profile names, through a proxy in the Sandbox service. A system-call filter closes what namespaces leave open. A unix socket inside an opened folder stays reachable there. The sign-in file is opened read-only, so before each run the bridge renews the login by starting the student's own `claude auth status` outside the sandbox; that and `node --version` are the only commands the bridge starts itself. *Not in 8c:* a second login for runs, which would be a second sign-in to explain. *Rejected:* containers, which hold neither the student's agent nor their login. v1's permission seam stays inside the sandbox. Without a sandbox (Windows, WSL, or a Linux computer where bubblewrap can't start), page runs are unavailable and status names the cause; one that only a trial launch finds is named while the service runs.
- **The bridge speaks ACP v2 only (8a).** v2 is a Preview, not frozen, and the bridge uses the Python SDK's release candidate, pinned exactly. *Why:* the Claude and Codex adapters speak it, and its turn model (the system prompt as a session field, modes as config options, a turn ending with a state update) replaces three per-agent workarounds of v1. *Cost:* a schema change before v2 is stable lands in the bridge, and Antigravity, which answers v1 only, is added when it speaks v2. *Alternative:* v1 for every agent, which is stable but means writing the bridge again when v1 is retired.
- **Job manager** in Core: persistent history in `jobs.db`; states queued → running → succeeded / failed / interrupted, or cancelling → cancelled. Cancellation and completion races record what actually happened, including committed work. After a Core crash the next start marks unfinished jobs interrupted. A worker crash fails affected jobs while Core stays available. Neither replays work automatically. Explicit retry creates a new linked job. From 9a a retry of a copy job is refused once the subject was made or replaced after it, or a later job asked another folder for the same copy, and a retry of a replacing import is refused while the subject exists. From 9a a job's kind can also be `import`; an `index` or `import` job carries optional parameters (a bundle's path, the folders to mirror), and the two share the index lane; an import job never merges with another request, and an index or run request for a subject with an import queued or running is refused, and so is an import for a subject with any job, a waiting run included. Index admission is per subject: linking a folder and queueing it (one operation), retrying a job and removing the subject each hold the subject's admission, so a removal never interleaves with a job being admitted. A finished job keeps the sources it could not reach, as it found them. A job whose start cannot be recorded stays queued in `jobs.db` and in memory and is taken up again.
- **Scheduling:** an ACP run is a job of kind `run`. The index lane runs one job at a time; the run lane runs up to 5 at once with 10 waiting, skips a head whose subject is busy, checks quota before each start (from 8b) and stops a run at 20 minutes. A subject has one running job across the index and run lanes, and its queued index job goes first. From 9a a subject's admission and its active job ignore the case of its name. Built on `asyncio` queues; no job framework. A model installation is a request, not a job: it has no subject and no history worth keeping, and running it again is the retry. No shared memory permit is planned. A run records its outcome, gate writes and isolation result; streamed text goes to the page only.

### Group 4 — Knowledge and retrieval

- **A subject can hold several representations.** Each declares capabilities: `RepresentationBuilder`, `EvidenceSearcher`, `KnowledgeRecaller`, `CitationResolver`, `IncrementalUpdater`, `RepresentationInspector`. Classic RAG provides all but `KnowledgeRecaller`. These are planned names: the code has none of these interfaces yet.
- **Revisions cross the worker boundary.** Core sends each file with the sha256 it scanned; the RAG service indexes it only while its bytes still have that digest, stores that revision with its chunks and returns it on every outcome and hit. Before planning a run Core asks which revision the representation holds for each file (classic RAG's `RepresentationInspector`) and indexes again any file it lacks, so a lost index is rebuilt by an ordinary run. A writable open of an index from an earlier schema or another embedding model or `hf_revision` starts it again from empty; searching one is refused by name. From [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) the scan records every revision before anything is indexed, and only files the active representation holds at their last scanned revision are searched. Waiting and failed files are left out and counted. *Why:* refusing the whole search, as first decided, let one changed file block a course. Until 5b1 a hit from an older revision is marked `stale`. In all phases, a hit for a file Core does not know is never returned. The worker contract rejects hits with no source, an escaping path, a page below 1, empty text or a non-finite score. A run that finds a source's indexed files missing from the representation (an index rebuilt for a new schema or model) indexes that source too, whichever sources were chosen.
- **Representation ownership and read consistency.** The classic RAG worker refuses a manifest that identifies a different representation ID or provider, including on writable opens. For a representation it owns, schema and embedding compatibility determine whether to rebuild. From `index-presets` its own next run also rebuilds one whose recorded chunker, settings or version differ from its preset's, and until then it stays searchable. A search reads channel rankings and the corresponding passages in one SQLite snapshot, released before reranking. Core checks that each file in a response has a single revision, that pages are ordered and match the requested page, and that reported scores agree with the requested ranking mode when explanations are requested.
- **Inline material reads.** Core checks the material against the subject catalog, checks eligibility even for previously issued URLs from 5b1, and walks the canonical path from the filesystem root without following symlinks. When the platform cannot enforce this, the material route returns the same 404 as any unreadable file and the rest of Core remains available.
- **MCP surface by capability.** `search` always returns cited evidence from the subject's active evidence representation, which the student chooses on the page.
- **Build and search selection (5b1, 5b2).** A subject stores per-representation processing outcomes (5b1) and one active selection (5b2). The first usable build activates automatically. Later switches are explicit and atomic, and allowed to an index that is behind. Only the active representation serves search, both gates and exports. Ordinary indexing updates the active representation; another is built or updated by name. A subject has at most one per built-in preset, and a preset is offered to students only after both gate benchmarks pass on it. A saved citation is valid while its exact text is in its file at the present revision, however a representation splits it. It gets a handle where one passage of the active representation holds that text. Global retrieval profiles are live across subjects (5c). Files that aren't searchable are excluded before candidate selection in every channel. See the [5b2 design](2026-12-22-v2-phase-5b2-several-indexes-design.md).
- **The RAG pipeline is composable:** typed strategy interfaces (extraction, chunking, channels, fusion, reranking) composed by declarative profiles with named presets. Profile changes that keep the index compatible (channels already indexed, fusion, RRF parameters, candidate pool, reranker, top-k, filters) never require reindexing; changes to OCR, chunking or the embedding model do.
- **Strategies are preinstalled and registered explicitly** in a registry, and initialized lazily.
- **The RAG service is a lean pipeline.** It uses neither Mediary nor Core’s module layers. Protocols cover embedder, channel and reranker, then extractor and chunker in 5a and fusion in 5c. In [5a](2026-12-14-v2-phase-5a-pipeline-design.md) the isolated child parses a verified private snapshot on cache misses. RAG consumes validated, page-oriented records in bounded batches and owns structural and fixed-size chunking. Verbatim evidence stays page-local and separate from embedding context. Keep the existing chunker if the replacement misses its acceptance gate. Experimental semantic chunking in 5e reuses the local embedder.
- **Verification is independent.** Both gates use their own fixed retrieval profiles, so an experimental profile cannot loosen them. The topic gate searches title and summary for every topic in one batch, reranks 12 passages each, and keeps up to 5 scoring at least 1.0. A map has at most 150 topics, so a check fits in the 60 seconds some agents allow a call ([measured in 6a](2026-12-17-v2-phase-6a-topic-map-design.md#what-was-measured-first)). Topics are reranked in groups of 8, so a map check never holds back other searches for long. The question gate looks up every cited handle, then searches all channels without reranking for the stem, code and right answer, and one cited passage must be in the top 20 ([measured in 6a and 6b](2026-12-17-v2-phase-6b-questions-design.md#what-was-measured-first)). Each question passes or fails alone. Knowledge systems may help write questions; only original-source evidence admits one.
- **OCR adapters:** docling+RapidOCR (default) and granite-docling ship in the student install; MinerU2.5 is an adapter in the same workspace behind the `groundly[research]` extra and registers the same way. The extra is for install size, not licensing: the adapter uses `mineru-vl-utils` (Apache-2.0) and the `MinerU2.5-Pro` weights (Apache-2.0 model card), never the `mineru` package, whose MinerU Open Source License adds scale thresholds and an attribution duty for online services (checked 2026-12-09). Phase 5 rechecks the licenses of `mlx-vlm` and the non-Apple backend before shipping.
- **Fusion:** RRF (ported from v1) plus at least one more strategy (choice left to Phase 5).
- **Decided for when MeMo lands, not built now:** decision 37 becomes "no key, no remote model; local models may run inside a representation's worker" (covers dataset generation, training and recall); MeMo recall is a separate `recall` tool returning generated text never presented as citations, and Groundly runs an evidence search on each answer and attaches what it finds, marked "supported" or "no supporting evidence found".
- **Groups of 6 in the topic gate (from `index-presets`).** It ranks 6 topics at a time instead of 8, on every index, so that a search beside a map check waits at most 5 s also on Fixed-size, whose passages are longer. *Cost:* checking 80 topics takes 36.0 s there instead of 35.5 s. No count in either gate benchmark changes. At that speed a map of more than about 130 topics can exceed 60 seconds on Fixed-size. On Standard one of 150 takes 53 to 64 seconds. From then on this replaces the groups of 8, and the claim that a check of 150 topics fits in 60 seconds, under "Verification is independent" above. *Alternative:* a higher limit, which slows every search beside a map check. See the [design](2026-12-22-v2-phase-5b2-several-indexes-design.md#what-was-checked-first).

### Group 5 — Sources and storage

- **Linked indexing by default.** A subject's sources are folders indexed in place. From [9a](2026-12-21-v2-phase-9a-bundles-design.md) a source is `linked` or `copied`: `--copy` mirrors a folder's scanned files into the subject's `materials/`, inside the index job, and import places a bundle's files there. A source never changes mode. Without `--name`, a copy is refreshed only from the folder it last came from, and is otherwise refused. Groundly never modifies or deletes linked files, or the folder a copy was made from.
- **A bundle is data, in parts (9a).** `groundly export` writes a zip of data files: the file list always, and the parts `materials`, `index` (passages, vectors, sparse weights), `map` and `questions`. `materials` and `index` rest on the file list, `map` on `index`, and `questions` on `map`. Import inserts them through Core's and RAG's own writers, so Groundly never opens a database it did not write and an index schema change leaves old bundles importable. Import checks structure and that every current citation names an imported passage with the same text on the same page; it runs no gate and loads no model. From `citations-by-text` it looks for the citation's text on that page instead, however the bundled index splits it, and gives every imported citation a key of its own. It always creates or replaces a whole subject, with a new creation time and no `progress.db`. `export` never writes test history: 9b's backup adds a `progress` part through the same reader and writer.
- **Configuration:** `~/.groundly/subjects/<name>/sources.toml` lists the subject's sources (local absolute paths, never exported). A source folder may contain an optional, validated `.groundly/ignore` (5b1), and nothing else is configurable there. It can never install models, run scripts or reach outside its folder. Collect all selected configuration errors and abort the entire job before applying scans or processing materials. Ignore patterns follow `.gitignore` and are read by Groundly's own matcher: `pathspec` drops files Git keeps, and a short pattern can block Core for minutes.
- **Folder hierarchy is first-class.** Source identity is the source's name + relative path; a source's name is strict (the subject-name charset), unique in its subject and never renamed, and citations carry it: `groundly://<subject>/<source>/<relative-path>#page=N`; content revision is a sha256 digest. The source tree is preserved through ingestion, retrieval metadata, MCP access, export and import, and is independent of the topic tree.
- **Layout:**

```text
~/.groundly/
├── config.toml   jobs.db   traces.db   remote.db
├── models/<model>/<revision>/      # complete models only; fetches are staged beside them
├── transfers/                      # bundles being written or imported (9a); at start, a subject an unfinished replace set aside is put back, or kept if its name was taken; finished leftovers are deleted
└── subjects/<name>/
    ├── manifest.json   sources.toml   subject.db   progress.db
    ├── materials/                      # managed copies only
    ├── extraction-cache/               # RAG, shared within this subject from 5a
    └── representations/<id>/{manifest.json, index.db}
```

- `subject.db` (Core): materials, revisions, topics, questions, evidence snapshots, representation catalog. A subject's sources live in `sources.toml`, never in `subject.db`; a copied source has no path there. `index.db` (RAG service): extracted text, chunks, vectors, lexical index.
- **Extraction reuse (5a).** The local RAG cache keys compressed JSON Lines by source identity, revision, extraction settings, engine and schema versions. It is disposable and shared across compatible RAG builds. Evict obsolete revisions and explicit removals, retain current variants across representation deletion, and offer inspection and clearing through `groundly cache`. Exclude cache and staging from exports and backups. An optional cache failure cannot invalidate usable evidence.
- **The index stays in the home,** never in a linked folder: an unplugged source stays searchable, SQLite never runs on a synced or network filesystem, and Groundly never writes into the student's folders.
- **Evidence snapshots replace chunk foreign keys.** An accepted citation stores source identity and revision, relative path, locator (page and heading; line ranges when a reader needs them), the exact verified passage and retrieval provenance (representation, profile). Identical evidence is shared. From `citations-by-text` only the evidence the gates store is; an imported snapshot is a row of its own, so that no bundle can hold the place of a passage a gate accepts later. *Cost:* a passage accepted again after an import is stored twice. Questions and topics reference snapshots through SQLite foreign keys inside `subject.db`, so "no dangling citation" stays a database guarantee. A changed source marks its evidence historical until revalidated: after each index run Core looks for the exact same text in the file's new revision, and records a match beside the snapshot, which never changes. Historical evidence keeps its saved passage and stays on its topic, marked. Removing a representation never removes verified material. From 6a RAG gives every passage a handle, a digest of source, relative path, revision, position, page and text. From 6b search results carry it, agents cite it and the question gate matches it; a handle from an earlier revision is refused. Because an edit gives every passage of a file a new handle, a confirmation also records the handle the text has in the new revision. From `citations-by-text` the text is looked for on the file's pages, however a representation splits them, handles are kept per representation, and a confirmation holds only the revision and page. A question whose passages all changed stays in the bank, marked, as a topic stays on the map. A map that would delete a topic with questions, or split it, is refused.
- **Both gates accept only present evidence (Phase 6).** A passage counts when its revision is the one last scanned and that scan found the file. Passages of changed files not yet indexed again and of deleted files are refused. A file on an unplugged source is accepted: being unreachable says nothing about its content.
- **One owner for `subject.db`.** Its tables, version and upgrade live in one shared infrastructure file, and each module maps its own rows. From schema 2 an earlier file is upgraded in place, because it holds a student's map and questions and cannot be rebuilt from the sources.
- **One owner for `progress.db` (Phase 7).** The student's tests and answers live in a file of their own, because the privacy boundary is a file: export never opens it. Its tables, version and in-place upgrade have one owner in shared infrastructure, and only the `practice` module uses them. It refers to questions and topics by plain ids and copies none of their text. It is the only study data the page writes. Mastery is worked out on read, never stored.
- **No `vec0` partition column.** `vectors` keeps `(chunk_id, embedding)`. From 5b1 search leaves files out by passage id on the existing tables, in every channel and before it picks candidates, so filtering needs no schema change and no rebuild.
- **Persistence:** plain-dataclass domain entities; SQLAlchemy Core for writes and read projections, with imperative mapping only where a module stores a whole entity (`jobs`); dedicated adapters for vector and lexical indexes; explicit, module-specific units of work, never a transaction held across extraction, embedding or an agent run.
- **Schema:** clean baseline (`v2` starts at version 1). v1 is retired, so v2 reads no v1 store, home layout or bundle; subjects come into v2 by indexing their sources or importing a v2 bundle.

### Group 6 — Packaging

- **uv workspace** with one lockfile: `apps/{server,cli,mcp,web}`, `services/{rag,bridge,sandbox}`, `packages/{contracts,client}`. Each member installs and tests in its own environment.
- **One bundled student install** (`uv tool install groundly`) that includes the RAG, ACP bridge and Sandbox services. `groundly[research]` adds the MinerU adapter. A future `services/memo` carries MeMo's dependencies.

### Group 7 — Contracts and frontend

- **Core owns the API.** Shared Pydantic DTOs in `packages/contracts`; workers implement Core-defined capability contracts; Core validates everything a worker returns before it touches the grounding gate.
- **Python client** handwritten and typed (`packages/client`). **TypeScript types** generated from the OpenAPI document, consumed with `openapi-fetch`. **Live progress** is one multiplexed `GET /api/events` SSE stream (Phase 8) fed by Mediary notifications, tagged by job; clients open the stream, then read the state each time it opens, so no change falls between the two. One stream, because a browser opens at most 6 HTTP/1.1 connections per origin and HTTP/2 would need TLS on loopback. Each visible page window holds one, so five work and a sixth stalls ordinary requests; a hidden tab closes its own. CI fails when the committed OpenAPI or generated types drift.
- **MCP tools** dispatch Mediary operations directly inside the server.
- **Frontend:** SvelteKit + Svelte 5 as a static SPA served by Core, organized by feature with enforced boundaries; TanStack Query for server state, runes for client state; Tailwind + shadcn-svelte foundation with custom domain components. Specialized libraries are added only with the feature that needs them (TanStack Table/Virtual, LayerChart, CodeMirror 6, Highlight.js, Svelte Flow, Cytoscape.js, PDF.js later). No additional state library; no form framework. The public website (`web/`) is a standalone, pre-rendered SvelteKit project on the same toolchain, published to GitHub Pages from `main`. It shares no code with the page, and nothing from it reaches the student install.
- **The page is a sidebar of courses, three tabs for a course, and Settings** ([8d](2026-12-22-v2-phase-8d-new-page-design.md)). Each course has one line that says what is happening in it, and a folded group shows what `groundly status` reports. A course opens on Map, with Practice and Material beside it. *Why:* a subject has one running job at a time, so one line can say it, and work in another course stays in view while the student studies. *Cost:* a line shows one fact at a time, and every open page reads each course's mastery. *Alternative:* a home page with a block for activity, as in v1, where every look at another course leaves the current one.

### Group 8 — Observability, enforcement, testing

- **OpenTelemetry** traces (Phase 1) and metrics (later) across Core and workers, trace context propagated over HTTP, written in batches to a local SQLite `traces.db`, which Core prunes to 7 days at startup and hourly (Phase 4); standard logging with trace and span ids. Phase 4 links background spans to job admission and traces lifecycle and pipeline stages. Spans carry bounded attributes (job id, subject, file ordinal, pages, chunks, outcome, engine, timings) and never course text, file names or paths. Every process writes its own spans, with no collector, and records every one, whatever sampling a caller or the environment asks for. Traces serve debugging, and the page shows them as a tree of times for one call or one job ([`activity`](2026-12-25-v2-activity-design.md)).
- **An agent's call is a span (`activity`).** Each MCP tool call has a span with the tool, the agent's own name for itself (cut to 64 characters), the course when the call succeeded, counts and the kind of error. Settings lists the newest. *Why:* pruning, background writes that can't fail a call and the filter on what may be stored exist already, and a call opens its own trace. *Cost:* a crash loses the last seconds, and Core can say when an agent last called but never that it is connected. *Alternative:* `activity.db`, as in v1: a second store with its own schema, owner and prune for the same facts.
- **No OTLP export (`activity`).** *Why:* the filter that keeps course text out of traces is inside the SQLite writer, so a second exporter would bypass it, and nothing uses one. *Cost:* looking at traces in another tool means reading `traces.db`. *Alternative:* an opt-in exporter: a dependency, settings, set-up in four processes and a filter in front of both exporters.
- **Enforcement level:** structural plus contractual, with selected conventions — import-linter layer contracts (packages and module layers; hosts reach only the mediator: they may not import a module's `application`, `ports`, `domain` or `adapters`, and a module's package exports only messages, their results, errors and domain values, which an architecture test checks), pyrefly, ruff, isolated per-package installs, OpenAPI drift checks, web lint import restrictions with cycle detection, architecture tests for storage ownership and grounding rules.
- **Testing:** risk-based coverage. Mandatory behavioral tests for verification, evidence persistence, authorization, transactions, import/export and worker isolation. A security control is tested by its effect where it is received, and fakes record what they are sent. Small synthetic fixtures in git; realistic thesis datasets managed separately (`bench/`). CI on Linux; macOS for MLX; Windows for install, lifecycle, filesystem and CPU inference; Chromium, Firefox and WebKit for critical page flows: from 6b Playwright for Python runs the committed page against a real Core with stub models, in Chromium on every PR, and Phase 10 adds the other two. The alternative, component tests in the web project, needs Node and doesn't test the page students get.

## 6. Scope

| v1 feature | v2 |
|---|---|
| Index, `search`, `get_page`, `outline`, topic map and gate, question gate, tests on the page, grading | Keep — core loop |
| Page runs in the student's agent (Claude, Codex via ACP) and the run queue | Keep (Phase 8: Claude in 8a, Codex in 8b, Antigravity when it speaks ACP v2) |
| Export/import bundle | Keep, new format of data files in parts, preserving the folder tree (9a) |
| `groundly skill` installs | Keep; each phase ships the skill whose tools it adds |
| In-app reader for PDFs, rendered Markdown and code (new) | Later, not scheduled; until then a PDF opens in a new tab |
| Backup/restore | Keep, on the bundle's reader and writer (9b) |
| Tailscale pairing | Keep (`remote-pairing`), better after every other page card. `release-2-0` reviews the security of the final routes |
| Provider quota display | Keep (8b, with the bridge's quota probes) |
| Header status pill | Replaced in 8d by a line under each course and a group with Groundly's own state |
| Devices popover | Keep, as a row in Settings (9c) |
| Activity log | Keep, as the list of agent calls in Settings, from `traces.db` (`activity`) |
| Trace inspector (new) | Traces stored from Phase 1; a tree of times for one call or job (`activity`) |
| Agent sandbox (new) | Phase 8, the Sandbox service: macOS built in 8a, Linux built in 8c; page runs unavailable on Windows until a Windows sandbox exists, and on WSL, which is refused with its cause |
| Code runs, MeMo (new) | Not built, and no interface is in the code |

## 7. Phases

Each phase leaves a running system. Check each increment end to end against v1 where a counterpart exists. The [parity matrix](../../v2/parity.md) links migrated capabilities to tests. The tables distinguish merged features from later targets.

### Merged: Phases 0 to 4

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [0](2026-12-09-v2-phase-0-baseline-design.md) | v1 parity inventory and APD benchmark | Record the v1 capability matrix, high-risk tests, indexing time, memory, retrieval quality and latency. Establish v2 agent rules. |
| [1](2026-12-09-v2-phase-1-end-to-end-path-design.md) | Index a PDF and search it from every host | Start and stop one Core server. Return the same cited dense-search hits through HTTP, CLI, MCP, the stdio relay and the page. Trace the request into RAG. |
| [2](2026-12-09-v2-phase-2-subjects-sources-jobs-design.md) | Link folders and manage incremental indexing jobs | List, title and remove subjects. Track source-relative paths and file revisions, retain unavailable hits and skip unchanged files. Persist jobs across refresh, cancel, interruption and explicit retry. |
| [3](2026-12-11-v2-phase-3-hybrid-retrieval-design.md) | Rank hybrid search results and open cited pages | Fuse dense, learned sparse and BM25 rankings with RRF. Rerank by default, expose `--explain` and `--no-rerank`, resolve `get_page` and `groundly://`, and browse the source tree and PDFs. Check MLX/torch agreement and APD quality. |
| [4](2026-12-13-v2-phase-4-services-on-demand-design.md) | Install offline models and release idle RAG memory | Start RAG on first use. Configure idle timers, install, list, uninstall and unload models, and inspect process memory and job counts. Link request and job traces, retain them for seven days and measure offline operation and memory release. |

### Merged from Phase 5

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [5a](2026-12-14-v2-phase-5a-pipeline-design.md) | Reuse verified extraction across chunkers | Stage verified input bytes. Cache structured pages per subject. Inspect and clear the cache with `groundly cache`. Structural chunking passed its quality and cost gate and is the default. Fixed-size windows run through tests and benchmarks. |
| [5b1](2026-12-22-v2-phase-5b1-current-files-design.md) | Search only current files | Left changed, deleted and ignored files out of search, page reads and headings, counted waiting and failed files for the student and the agent, and read `.groundly/ignore`. |

### Merged from Phase 6

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [6a](2026-12-17-v2-phase-6a-topic-map-design.md) | Map a course into topics with evidence | Added `submit_tree` behind the topic gate, the map and page headings in `outline`, the topic tree API, evidence snapshots with revalidation, the map on the subject page with a file drawer, the mapping skill and `groundly skill install/uninstall`. |
| [6b](2026-12-17-v2-phase-6b-questions-design.md) | Admit evidence-backed questions | Added passage handles to public results, `topic`, `submit_questions` and `remove_questions` behind the question gate, the question bank, question counts on the map, the question-writing skill and Playwright tests of the page. |

### Merged from Phase 7

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [7](2026-12-18-v2-phase-7-tests-and-mastery-design.md) | Take tests, review attempts and track mastery | Added tests, answer checks, results and past tests on the page, grading of written answers through `answers_to_review` and `review_answers`, mastery through `progress`, and the grading skill. |

### Merged from Phase 8

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [8a](2026-12-21-v2-phase-8a-agent-runs-design.md) | Run one sandboxed agent from the page | Added runs as jobs in their own lane, with stop and remove, the run token and the tools each chore may use, the Sandbox service on macOS, the ACP v2 bridge with the Claude profile, `GET /api/events` with the jobs panel on it, and the page's three run buttons. Tested with a fake agent; the real Claude is checked by hand (acceptance 44 and 45). |
| [8c](2026-12-24-v2-phase-8c-linux-sandbox-design.md) | Run agents on Linux | Added the Linux sandbox (bubblewrap, a system-call filter and an egress proxy), the trial launch that names what is missing and the command that fixes it, Claude's profile on Linux, and the sign-in check that renews the login before a run. Tested with a fake agent on Ubuntu 24.04 and 26.04 in CI, on x86-64 and arm64; Debian 12 and 13 and the real Claude are checked by hand (acceptance 30 to 33). |
| [8d](2026-12-22-v2-phase-8d-new-page-design.md) | Study from a new page | Replaced the home page with a sidebar of courses with a live line each, split a course into Map, Practice and Material, added Study next on the page and in `progress`, `GET /api/progress`, Groundly's state on the page, and Settings with dark and light. Tested with a fake agent; a run of the real Claude and a study session are checked by hand (acceptance 40 and 41). |

### Merged from Phase 9

| Phase | Feature | Delivered behavior |
| --- | --- | --- |
| [9a](2026-12-21-v2-phase-9a-bundles-design.md) | Share subjects as bundles and keep managed copies | Added export and import of bundles of data files in parts, import as a job, and indexing of managed copies with `--copy`. No page change. |
| [9d](2026-12-25-v2-activity-design.md) | See what agents did and where time went | Added a span for each MCP tool call, the agent's own name through the relay, the list of calls in Settings and a tree of times for a call or a job. Dropped `activity.db` and the OTLP export. While Groundly isn't running, the page says it once. |

### Order of the remaining work

Phase numbers name what has merged. Unbuilt work has card names instead: a card is one PR, and a component is a group of cards that share one approved spec. Both are on the [board](https://github.com/users/paulhondola/projects/6), whose "blocked by" links say what a card waits for.

| Old phase | Cards, in order | Planned behavior |
| --- | --- | --- |
| [5b2](2026-12-22-v2-phase-5b2-several-indexes-design.md) | [`index-presets`](https://github.com/paulhondola/groundly/issues/106), [`citations-by-text`](https://github.com/paulhondola/groundly/issues/107), [`index-switch`](https://github.com/paulhondola/groundly/issues/108) | Build from named presets that choose the chunker, switch the active index, and match saved citations by text. |
| 5c | [`search-fusion`](https://github.com/paulhondola/groundly/issues/109) | Make fusion selectable, retain RRF, add a second algorithm and explain how each ranks the same candidates. Add retrieval profiles, with both gates fixing their own channels, fusion and depth. |
| 5d | [`granite-engine`](https://github.com/paulhondola/groundly/issues/110), [`mineru-engine`](https://github.com/paulhondola/groundly/issues/111), [`engine-choice`](https://github.com/paulhondola/groundly/issues/112) | Add both OCR adapters, offline model management and platform checks. Keep Docling + RapidOCR as default. Package MinerU in `groundly[research]`. |
| 5e | [`semantic-chunking`](https://github.com/paulhondola/groundly/issues/113) (optional) | Add experimental semantic chunking and compare its boundaries, cost and retrieval quality with structural and fixed-size chunking on identical extractions. |
| 5f | [`research-lab`](https://github.com/paulhondola/groundly/issues/129) (parked) | Add the research lab: every build and search choice above one table of results, each run compared with the others. Hidden until it is turned on in Settings. |
| 5 | [`thesis-results`](https://github.com/paulhondola/groundly/issues/114) | One record of all measurements and extension diffs, with the same numbers on the website. |
| 8b | [`agent-choice`](https://github.com/paulhondola/groundly/issues/115), [`codex-runs`](https://github.com/paulhondola/groundly/issues/116), [`usage-limit`](https://github.com/paulhondola/groundly/issues/117), [`run-progress`](https://github.com/paulhondola/groundly/issues/118), [`antigravity-runs`](https://github.com/paulhondola/groundly/issues/128) (parked) | Add Codex, the agent switcher with model and effort, usage, the quota check before each start and live agent text. Add Antigravity when it speaks ACP v2. |
| 8a, 8c | [`sandbox-leftovers`](https://github.com/paulhondola/groundly/issues/78) | Stop always ends a run and removes its files, and a run on Linux tries every address of its provider. |
| 9b | [`bundle-fixes`](https://github.com/paulhondola/groundly/issues/119), [`replace-safety`](https://github.com/paulhondola/groundly/issues/120), [`bundles-on-page`](https://github.com/paulhondola/groundly/issues/121), [`backup-restore`](https://github.com/paulhondola/groundly/issues/122), [`backup-hourly-page`](https://github.com/paulhondola/groundly/issues/123) | Back up every subject with its test history to a folder, on a timer, and restore, on the bundle's reader and writer. Add `groundly config`, the Share dialog and the page controls for bundles and backups. |
| 9c | [`remote-pairing`](https://github.com/paulhondola/groundly/issues/124) | Serve the page on the Tailscale socket to paired devices, pair and revoke them, limit request bodies there, and check the security of that socket. |
| 10 | [`install-any-platform`](https://github.com/paulhondola/groundly/issues/126), [`release-2-0`](https://github.com/paulhondola/groundly/issues/127) | Close the parity matrix, review the security of the final routes and tools, compare performance against Phase 0, smoke-test supported platform installs and publish release documentation. Every item in a `later` issue is fixed or dropped by Paul. |
| none | [`material-reader`](https://github.com/paulhondola/groundly/issues/130) (parked) | Read course files inside Groundly. |

The cards of Indexes, Search, Extraction and Chunking start on **1 March 2027 at the latest**, and never wait for Agents, Backup and sharing or Remote devices. From that date `index-switch` takes the next free page slot before any other page card.

- **Why.** One index with standard Docling and its default settings is enough for the study loop. Finishing the page, the map, tests and agent runs first gives the thesis a complete system to show, and the experiments a system to run in. The date protects the experiments, which are the research result.
- **Cost.** 5b2 will have to add several indexes to subjects that already hold maps and questions. Evidence records its representation from 6a, so that migration has what it needs.
- **Alternative.** 5b–5e before 6, as first planned. It delays everything a student sees for options that only the experiments need.
- **Phase 8 in parts.** 8a carries every new pattern with one agent on one platform, so the page's loop is whole on macOS before the date. 8d rebuilds the page around the sidebar. 8b adds agents, and 8c adds Linux. The cost was that 8a's page runs did not reach Linux; 8c brought them. The alternative, one Phase 8 with both sandboxes and every agent, puts the least certain part (bubblewrap and an egress proxy) in front of the experiments.

The [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) covers 5a to 5e. Each records the adapter and registration diffs for a new strategy and runs benchmarks through the product pipeline. Every component gets one design, and every card its own plan and acceptance items.

## 8. Calls made while writing this down

- **v1 is retired.** Nothing runs it, so v2 uses `~/.groundly` and port 8765 from Phase 1 (`GROUNDLY_HOME` overrides the home for tests) and needs no compatibility with v1 data. v1 stays the behavioral reference at `d4cc0fb`.
- **The page ships prebuilt.** The SvelteKit static build is committed into the server package's static folder, as v1 does with `page.{js,css}`, so installing and testing need no Node.

## 9. Left to the builder

- Module names inside `apps/server` beyond those named in the phase specs.
- Exact HTTP routes and DTO field names, within the contracts rules above.
- Which second fusion strategy (`search-fusion`).
- Future tuning of the Phase 4 idle defaults using lifecycle measurements.
