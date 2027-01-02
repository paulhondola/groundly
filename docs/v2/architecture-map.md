# Groundly v2 — architecture map

The architecture as decided, one diagram per concern, each part marked with the phase that builds it. After a phase merges, update the marks here and the Planned labels on the [website](https://github.com/paulhondola/groundly-web); the [architecture spec](../superpowers/specs/2026-12-09-v2-architecture-design.md) stays the source of truth for decisions and their reasons.

**Legend.** Green marks features built through Phase 8a, in 8c, in 8d, in 9a, by `activity` and by `backup-restore`. Grey dashed outlines mark planned features. The table under each diagram identifies when each behavior arrives.

**Principle.** Core holds the business state and rules and routes every operation through Mediary. Everything that computes, loads a model or runs an untrusted process is an isolated service: a child process of Core on loopback with its own token, started on demand, reached only from a handler Mediary dispatched.

---

## 1. System

```mermaid
flowchart TB
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    CLI[CLI]:::built --> REST
    UI[SvelteKit page]:::built --> REST
    MCPH[MCP hosts]:::built --> MA
    RELAY[stdio relay]:::built --> MA
    REMOTE[Remote device]:::planned --> REST

    subgraph Core["Groundly Core"]
        REST[HTTP adapter]:::built
        MA[MCP adapter]:::built
        REST --> MED[Mediary]:::built
        MA --> MED
        MED --> H[Handlers]:::built
        H --> D[Domain rules]:::built
        H --> DB[(Business storage)]:::built
        H --> P[Service ports]:::built
        SUP[Supervisor]:::built
    end

    P --> RAG[RAG service]:::built
    SUP -. supervises .-> RAG
    P --> ACP[ACP bridge]:::built
    P --> SB[Sandbox service]:::built
    P --> MEM[MeMo service]:::planned
    P --> AST[AST service]:::planned
    ACP --> SB
    SB --> AGENT[Agent CLI]:::built
    AGENT -. Linux .-> PROXY[Egress proxy in the Sandbox service]:::built
    RAG --> EXT[Extraction child]:::built
```

| Part | Phase |
| --- | --- |
| CLI, page, MCP hosts, stdio relay, HTTP and MCP adapters | 1 (page views grow each phase) |
| Mediary, handlers, domain, business storage | 1–2 |
| RAG service, extraction child | 1; started on demand from 4 |
| Supervisor (on-demand start, idle stop, restart on next use after a crash, unload) | 4 |
| Remote device over Tailscale | 9c |
| ACP bridge, Sandbox service, agent runs | 8a–[8c](../superpowers/specs/2026-12-24-v2-phase-8c-linux-sandbox-design.md) (Linux) |
| MeMo service, AST service | future |

`recall` is MeMo's own tool, separate from `search`. Open: whether a combined-context pipeline is added; if so, the host agent combines the two, and Core never merges generated text into `search`.

## 2. Core modules

```mermaid
flowchart TB
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    MED[Mediary]:::built --> SUB & RET & IDX & JOB & SYS & GRD & PRA & RUN & SHR

    subgraph Modules["modules: reached only through their package API"]
        SUB[subjects]:::built
        RET[retrieval]:::built
        IDX[indexing]:::built
        JOB[jobs]:::built
        SYS[system]:::built
        GRD[grounding]:::built
        PRA[practice]:::built
        RUN[runs]:::built
        SHR[sharing]:::built
    end

    RET --> MC[MaterialCatalog]:::built
    IDX --> SC[SourceCatalog]:::built
    JOB --> SG[SubjectGate]:::built
    SUB -. implements .-> MC & SC & SG
    IDX -. implements .-> IE[IndexExecutor]:::built
    JOB -. implements .-> AJ[ActiveJobs]:::built
    JOB --> IE
    SUB --> AJ
    PRA --> QB[QuestionBank]:::built
    PRA --> SJ[Subjects]:::built
    PRA --> AD[Admissions]:::built
    GRD -. implements .-> QB
    SUB -. implements .-> SJ
    JOB -. implements .-> AD
    JOB --> IMP[ImportExecutor]:::built
    SHR -. implements .-> IMP
    SHR --> SF[SubjectFiles]:::built
    SHR --> MD[MapData]:::built
    SHR --> PS[Passages]:::built
    SHR --> CC[CitationCheck]:::built
    SHR --> SA["Admissions (sharing)"]:::built
    SHR --> HD[HistoryData]:::built
    JOB --> BE[BackupExecutor]:::built
    SHR -. implements .-> BE
    PRA -. implements .-> HD
    SUB -. implements .-> SF
    GRD -. implements .-> MD
    GRD -. implements .-> CC
    RC[RAG client in infra]:::built -. implements .-> PS
    JOB -. implements .-> SA
```

| Part | Phase |
| --- | --- |
| subjects, retrieval, indexing, jobs | 1–2 |
| Narrow consumer-owned ports (`MaterialCatalog`, `SourceCatalog`, `SubjectGate`), import contracts that hold for every module, worker error types moved to infra | 3, with `get_page` (increment 1), whose new catalog reads need them |
| `system` (status, model operations, idle stop) | 4 |
| `grounding` (evidence, topic gate and map) | 6a |
| `grounding` questions (question gate and bank) | 6b |
| `grounding` citation lookup, after each completed run (for `indexing`), before a switch (for `subjects`) and in an import (for `sharing`) | [`citations-by-text`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md), [`index-switch`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |
| `practice` (tests, attempts, mastery, reviews; reads the bank through `QuestionBank`, the subject's existence through `Subjects` and holds a subject's admission through `Admissions`) | 7 |
| The test history written and read as rows, for `sharing` (`HistoryData`) | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| `sharing` (the bundle format, export and import; holds no SQL: `subjects`, `grounding` and RAG read and write their own rows as data files, and its own zip adapter reads and writes the file) | 9a |
| `sharing` backups and restores: its own adapter writes and reads the backup folder; `jobs` runs a backup through `BackupExecutor` | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| runs | 8 |

A module reaches another only through its `__init__` (messages, results, errors, domain values). What it needs from another module it declares as its own port; the provider implements it structurally and the composition root wires it.

## 3. Mediary dispatch

```mermaid
sequenceDiagram
    participant C as Client
    participant M as Mediary
    participant H as Handler
    participant J as JobRunner
    participant S as Service

    C->>M: Search (endpoint)
    M->>H: span · handle
    H->>S: POST /search + traceparent + token
    S-->>C: hits

    C->>M: EnqueueIndex (endpoint)
    M-->>C: job id
    J->>M: RunIndexJob (internal)
    M->>H: job span, linked to EnqueueIndex
    H->>S: POST /index (streamed)
    C->>M: CancelJob (endpoint)
    M-->>H: cancel, forwarded to the service
```

| Part | Phase |
| --- | --- |
| Endpoint dispatch, tracing behavior, isolated notifications | 1 |
| `RunIndexJob` (internal command, linked spans), `StopIdleWorker`, `UnloadModels` | 4, where on-demand services need every call inside a dispatch |
| `RunImportJob` (internal command of an import job) | 9a |
| `RunBackupJob` (internal command of a backup job) | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| `StartRun` (internal), run-authorization behavior, notifications feeding SSE | 8a |

Rule: Core contacts a service only from a handler Mediary dispatched. An endpoint starts a dispatch; Core's own triggers (job runner, idle timer) send internal commands that no host can send because they are not exported. Only Core's own process lifetime is outside Mediary; services die with Core.

## 4. Service lifecycle

```mermaid
stateDiagram-v2
    [*] --> Stopped
    Stopped --> Starting: ensure() in a handler
    Starting --> Ready: health ok
    Starting --> Stopped: start failed
    Ready --> Stopping: idle, or unload while nothing runs
    Stopping --> Stopped: child reaped
    Ready --> Crashed: unexpected exit
    Crashed --> Starting: next demand
```

| Part | Phase |
| --- | --- |
| Spawn with token, health wait, stop with Core | 1 (eager, at Core startup) |
| On-demand `ensure()`, idle stop, unload, restart on next use | 4 |

Core shutdown ends all services in every state. A worker crash fails affected calls without replay. Unload is refused while RAG is working. From `cancel-frozen-rag` Core stops a RAG that holds up a cancelled import or index job, and from `backup-restore` a cancelled or ended backup ([design](../superpowers/specs/2027-01-01-cancel-frozen-rag-design.md)). A use that arrives during a stop waits, then starts a new process. RAG owns the per-model timers. See [Phase 4](../superpowers/specs/2026-12-13-v2-phase-4-services-on-demand-design.md).

## 5. Status

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    ST[groundly status]:::built --> GS[GetStatus]:::built
    SG[status group on the page]:::built --> GS
    GS --> SYS[system module]:::built
    SYS --> RAG[RAG]:::built
    RAG --> KIDS[extraction · models]:::built
    SYS --> JOBS[jobs]:::built
    SYS --> TEL[telemetry]:::planned
    SYS --> SVC[bridge · sandbox]:::built
    SYS --> MEMO[MeMo]:::planned
    SYS --> REM[remote]:::planned
```

| Part | Phase |
| --- | --- |
| `GetStatus` (version, RAG ready or down) | 1 |
| Status tree with component state, cause, process memory, loaded models and job counts | 4 (bridge and sandbox 8a, remote 9, MeMo future) |
| Status group in the page's sidebar; how a stopped service ended, `asleep` or `failed`; the three services asked at once | 8d |

A probe never starts anything: a stopped service reports stopped. A running service reports its own children through `/health`. Memory is the physical footprint on macOS, where resident size misses MLX weights, and resident size through `psutil` elsewhere.

## 6. RAG service

```mermaid
flowchart TB
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    subgraph API["private HTTP"]
        I["/index · cancel · drop"]:::built
        S["/search"]:::built
        G["/page"]:::built
        T["/transfer: export · build"]:::built
        C["/citations"]:::built
    end

    I --> RUN[Index run]:::built
    RUN --> EXT[Extraction child]:::built
    RUN --> EMB[Embedder]:::built
    EMB --> CH

    S --> CH[Channels]:::built
    CH --> DEN[dense]:::built
    CH --> SPA[sparse]:::built
    CH --> BM[BM25]:::built
    DEN & SPA & BM --> FUS[Fusion method]:::built
    FUS --> RR[Reranker]:::built
    RR --> HITS[Hits]:::built

    DEN & SPA & BM --> IDB[(index.db)]:::built
    G --> IDB
    T --> IDB
    C --> IDB
```

| Part | Phase |
| --- | --- |
| Index run, extraction child (extracts and chunks), embedder protocol, dense vectors | 1–2 |
| Channel protocol, sparse, BM25, RRF, reranker, `explain`, `/page` | 3 |
| Health with loaded models and work in progress, the fetch process, model list, install and uninstall | 4 |
| Verified snapshots, RAG-owned chunking, cache and index orchestration outside `app.py` | 5a |
| Passages and vectors as data files: export of the listed files, build of a staged index through the indexing writer; folders under `transfers/` only | 9a |
| A backup's export of passages carries an operation id: it can be cancelled by it and gives way, so other work on the course stops it instead of being refused; an export for a bundle still refuses that work | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| Files left out of each channel before ranking | 5b1 |
| Named presets and the active index | [`index-presets`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |
| `/citations`: a file's pages rebuilt from its stored passages, and each citation's text found in them, in the course's index or a staged one | [`citations-by-text`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |
| Several representations at once, switching the active one, and deleting one index (`POST /subjects/{subject}/representations/{representation}/drop`) | [`index-switch`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |
| Retrieval profiles, fusion methods `rrf` and `score-sum`, scores from each channel | [`search-fusion`](../superpowers/specs/2026-12-25-v2-search-fusion-design.md) |
| Engine table for PDFs and images, Granite-Docling adapter, optional models and job refusals | [`granite-engine`](../superpowers/specs/2026-12-27-v2-extraction-design.md) |
| MinerU2.5 adapter behind `groundly[research]`, offered to students as experimental from `engine-choice` | [`mineru-engine`](../superpowers/specs/2026-12-27-v2-extraction-design.md) |
| Semantic chunker, for benchmarks only | [`semantic-chunking`](../superpowers/specs/2027-01-01-semantic-chunking-design.md) |
| Offering engines to students: MinerU as experimental, Granite not; one model installed by name | [`engine-choice`](../superpowers/specs/2026-12-27-v2-extraction-design.md) |

A lean pipeline: no Mediary, no layers. Extension lives in protocols (embedder, channel, reranker, fusion, chunker, extractor) and registries by name in Phase 5; fusion methods are registered by name, engines in the engine table, and chunkers and engines as presets.

## 7. Agent runs

```mermaid
sequenceDiagram
    participant P as Page
    participant C as Core
    participant B as ACP bridge
    participant X as Sandbox service
    participant A as Agent CLI

    P->>C: POST /api/subjects/{subject}/runs (queued job)
    C->>C: the run lane sends StartRun
    C->>B: POST /runs + run token
    B->>B: Renew the sign-in outside the sandbox: Codex's server, and on Linux claude auth status
    B->>X: launch agent, confined
    X->>A: spawn (no ~/.groundly, nothing of this computer's network)
    A->>X: Linux: the provider, through the egress proxy
    A->>B: MCP over the run's socket
    B->>C: /mcp + run token
    B-->>C: events
    C-->>P: /api/events
    B-->>C: ended
    C->>C: revoke token
```

| Part | Phase |
| --- | --- |
| ACP bridge, speaking ACP v2 (Claude profile, binary checks, permission seam, the run's socket, neutral events) | 8a |
| Each agent's models and efforts, set before the prompt | 8b |
| Codex's profile (macOS), its sign-in renewal and the links in the run's folder | 8b |
| The limit | 8b |
| Sandbox service on macOS (Seatbelt; home and temp folders closed) | 8a |
| Sandbox service on Linux (bubblewrap, egress proxy): Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL | [8c](../superpowers/specs/2026-12-24-v2-phase-8c-linux-sandbox-design.md) |
| Code runs through the sandbox (code questions stay refused until then) | future |
| Runs on Windows | unavailable until a Windows sandbox exists |
| Runs on WSL | refused with its cause |

Bridge endpoints: `GET /providers`, `POST /runs`, `GET /runs/{id}/events`, `POST /runs/{id}/stop`, `POST /providers/{id}/options` and `POST /providers/{id}/usage`. Runs with Codex are on macOS, and need a sign-in with ChatGPT kept in a file. Core imports no ACP SDK. The agent never holds the run token: the bridge adds it outside the sandbox. Core attributes every gate write to its run from the token, so bridge tool events are display only. The bridge writes its own spans; it receives none from agents.

## 8. Jobs

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Running
    Queued --> Cancelled
    Queued --> Interrupted
    Running --> Succeeded
    Running --> Failed
    Running --> Cancelling
    Running --> Interrupted
    Cancelling --> Cancelled
    Cancelling --> Succeeded
    Cancelling --> Failed
    Cancelling --> Interrupted
```

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    EI[EnqueueIndex]:::built --> IL[Index lane]:::built
    EM[EnqueueImport]:::built --> IL
    IL --> IMP[sharing]:::built
    EB[BackUp]:::built --> BL[Backup lane]:::built
    RS[Restore]:::built --> IL
    BL --> IMP
    BL --> RAG
    BL --> JDB
    SR[StartRun]:::built --> RL[Run lane]:::built
    IL --> RAG[RAG]:::built
    RL --> ACP[ACP bridge]:::built
    IL & RL --> JDB[(jobs.db)]:::built
```

| Part | Phase |
| --- | --- |
| Job states, index lane (1 running, 1 waiting per subject, sources merge), retry links attempts | 2 |
| Kinds `index` and `import` share the index lane; parameters (the bundle's path and `replace`, or the folders to mirror) in `jobs.db`. An import never merges, and an index request for a subject with an import queued or running is refused. | 9a |
| Model installation is a request, not a job. No shared memory permit. | 4 |
| Run lane: kind `run`, 5 running, 10 waiting, a blocked head is skipped, 20-minute limit (v1 ran one at a time) | 8a |
| The agent's limit checked at the click and before each start | 8b |
| One running job per subject across index and run lanes; a queued index job goes first | 8a |
| Backup lane: kind `backup`, one at a time, oldest first, beside a course's other job; removing or replacing a course first ends its backup. A restore is an `import` job, with the digest of the list that was shown | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |

A Core crash leaves unfinished jobs interrupted. A worker crash fails affected jobs. No attempt restarts automatically. A run records its outcome, gate writes and isolation result; streamed text goes to the page only, never to `jobs.db`.

## 9. Storage

```mermaid
flowchart TB
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    subgraph Home["~/.groundly"]
        RT[start.json · jobs.db · traces.db]:::built
        CFG[config.toml]:::built
        OPS[remote.db]:::planned
        MOD[models]:::built
        TR[transfers]:::built
        subgraph Subject["subjects/name"]
            MAN[manifest.json · sources.toml]:::built
            SDB[(subject.db)]:::built
            PDB[(progress.db)]:::built
            IDB[(representations/id/index.db)]:::built
            CACHE[extraction-cache]:::built
            COPY[materials, the copies]:::built
            NOTE[backups.json]:::built
        end
    end
    LINK[Linked folders]:::built
    BK["Backup folder: groundly-backup.json, course/bundle.json, course/files/sha256"]:::built

    CORE[Core] --> RT & MAN & SDB & TR & COPY
    CORE --> CFG
    CORE --> NOTE & BK
    RAGS[RAG] --> IDB & MOD
    RAGS -.-> CACHE
    RAGS -. reads .-> LINK
    RAGS -. reads .-> COPY
    RAGS --> TR
```

| Part | Phase |
| --- | --- |
| `start.json`, `jobs.db`, `traces.db`, `manifest.json`, `sources.toml`, `subject.db` (materials), `index.db`, `models/` | 1–2 |
| Idle settings in `config.toml`, complete models in `models/<model>/<revision>/` | 4 |
| Subject-local extraction cache shared across RAG builds | 5a |
| Per-file outcomes for each representation in `subject.db` | 5b1 |
| Representation catalog (the table of indexes in `subject.db`) and the active one | `index-presets` |
| Evidence and topics in `subject.db` (schema 2, upgraded in place) | 6a |
| Questions in `subject.db` | 6b |
| The table of citation handles, `evidence_handles`, one per citation and index, and confirmations without a handle, in `subject.db` (schema 7) | [`citations-by-text`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |
| Marks, `evidence_marks`: the revision at which a citation's text wasn't found, in `subject.db` (schema 8). Every bundle carries them, no backup does | [`engine-choice`](../superpowers/specs/2026-12-27-v2-extraction-design.md) |
| `progress.db` (attempts and answers, owned by `infra/progress_db.py`, used only by `practice`) | 7 |
| Copied sources under the subject's `materials/`, staging for bundles and copies under `transfers/`, where a bundle prepared for the page waits until it is downloaded, 10 minutes at most (cleared at the next start; what a stopped replace set aside is put back first; a set-aside course whose name was taken again is deleted only when the course there records that it replaced it, and one an earlier Groundly set aside only when an import took it) | 9a |
| General configuration commands | 9b |
| A backup folder the student chose, outside the home: `groundly-backup.json` marks it, and each course has `bundle.json`, its list, and `files/<sha256>`. `backups.json` in a course's folder notes the lists the course wrote or was restored from; no export or backup holds it. Backup and restore stage under `transfers/` | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| `remote.db` | 9c |

The index stays in the home, never in a linked folder: an unplugged source stays searchable, SQLite never runs on a synced or network filesystem, and Groundly never writes into a linked folder. A backup writes data files, never a database, into the folder the student chose for it. A source is linked or copied: a linked folder is indexed in place; `--copy` and import give the subject its own files under `materials/`, and never modify the folder they came from. v2 assumes a v2-only home (no users of v1 data).

```mermaid
erDiagram
    MATERIALS ||--o{ INDEX_OUTCOMES : "P5b1"
    MATERIALS ||--o{ EVIDENCE : "P6"
    EVIDENCE }o--o{ QUESTIONS : "P6"
    EVIDENCE }o--o{ TOPICS : "P6"
    FILES ||--o{ CHUNKS : "P1"
    CHUNKS ||--|| VECTORS : "P1"
    CHUNKS ||--o{ SPARSE_TERMS : "P3"
    CHUNKS ||--|| CHUNKS_FTS : "P3"
    MATERIALS {
        text source
        text relative_path
        text sha256
        bool available
    }
    INDEX_OUTCOMES {
        text representation
        text sha256
        text status
    }
    FILES {
        text source
        text relative_path
        text sha256
    }
```

`MATERIALS`, `INDEX_OUTCOMES`, `EVIDENCE`, `QUESTIONS` and `TOPICS` live in `subject.db` (Core); the rest in `index.db` (RAG). The file tree is `(source, relative_path)`; no folder table. Both sides record the revision: `materials` holds what the last scan found, `index_outcomes` what an index did with each file and at which revision, and RAG what the chunks came from. A file is searchable when the last scan found it and its outcome is indexed at its present revision, waiting when it has no outcome at that revision, and failed when the outcome there is a failure. Only searchable files are searched or read.

`vectors` carries no partition column: from 5b1 search leaves files out by passage id, without a rebuild. A knowledge-only bundle holds the `index` part without `materials` ([9a](../superpowers/specs/2026-12-21-v2-phase-9a-bundles-design.md#parts)).

## 10. Source to evidence

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    F[Linked or copied file]:::built --> SCAN[Scan plan]:::built
    SCAN --> IDX[Index per revision]:::built
    IDX --> HIT[Hit + revision]:::built
    HIT --> FLAG[searchable · available]:::built
    FLAG --> URI[groundly:// URI]:::built
    URI --> PAGE[get_page]:::built
    FLAG --> TG[Topic gate]:::built
    FLAG --> PH[Passage handle]:::built
    PH --> GATE[Question gate]:::built
    TG & GATE --> EV[(Evidence snapshot)]:::built
    EV -. file changes .-> HIST[Historical]:::built
    HIST -. same text found .-> EV
```

| Part | Phase |
| --- | --- |
| Scan (new, modified, unchanged, retry, missing, returned, unreadable), per-revision index, available flag, URI | 2 |
| `get_page` and the `groundly://` resource | 3 |
| Searchable, waiting and failed files, the counts of the last two, `.groundly/ignore` | 5b1 |
| Passage handle (digest of source, path, revision, position, page, text) in the index, topic gate, evidence snapshot, historical evidence, revalidation by exact text | 6a |
| Handle in public results, question gate | 6b |
| Evidence found by text however an index splits its file, with a handle for each index | [`citations-by-text`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) |

Search, page reads, headings and both gates use only searchable files: a changed, deleted or ignored file's old text leaves them at the scan that sees it. All of them accept a file on an unplugged source.

## 11. Contracts and frontend

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    subgraph Contracts["packages/contracts"]
        API[api]:::built
        MCPC[mcp]:::built
        RAGC[rag]:::built
        ACPC[acp · sandbox]:::built
    end
    API --> OA[OpenAPI]:::built --> TS[TS types]:::built --> WEB[Page]:::built
    API --> PY[Python client]:::built --> CLI[CLI]:::built
    MCPC --> TOOLS[MCP tools]:::built
    RAGC --> RAG[RAG]:::built
    ACPC --> BR[Bridge · Sandbox]:::built
    EV["/api/events"]:::built --> WEB
```

| Part | Phase |
| --- | --- |
| Contracts, OpenAPI drift check, generated types, handwritten client, pinned MCP surface, RAG contract; the page polls jobs | 1–2 |
| `acp` and `sandbox` contracts | 8a |
| One multiplexed `GET /api/events` SSE stream, fed by Mediary notifications; clients open the stream, then read the state each time it opens | 8 |

One stream on HTTP/1.1, not a stream per job: a browser opens at most 6 connections per origin, and HTTP/2 would need TLS on loopback.

## 12. Security

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    PG[Page]:::built --> PER[Perimeter]:::built
    LOC[Local processes]:::built --> PER
    PER --> CORE[Core]:::built
    DEV[Remote device]:::planned --> TSS[Tailscale socket]:::planned --> CORE
    CORE --> SVC[Services: token, loopback]:::built
    subgraph Sandbox["Sandbox service"]
        AG[Agent]:::built
        LS[Linux sandbox: bubblewrap]:::built
        EP[Egress proxy, Linux]:::built
        LS --> AG
        AG --> EP
        CODE[Code run]:::planned
    end
    SVC --> Sandbox
    IMP[Import]:::built --> CORE
    RST[Restore]:::built --> CORE
```

| Part | Phase |
| --- | --- |
| Perimeter (Host allowlist, foreign Origin refused, JSON on API writes), service tokens, `trust_env=False`, symlink refusal, course text as data | 1–2 |
| Run token, permission seam, sandbox | 8a |
| Linux sandbox and egress proxy | 8c |
| Import trust boundary | 9a |
| Restore trust boundary | [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) |
| Tailscale socket | 9c |

Local processes running as the student are trusted. The sandbox is what keeps an agent out of that zone; the run token scopes it and attributes its writes.

## 13. Observability

```mermaid
flowchart LR
    classDef built fill:#dcfce7,stroke:#16a34a
    classDef planned fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3

    CORE[Core spans]:::built --> TDB[(traces.db)]:::built
    JOB[Job spans]:::built --> TDB
    RAG[RAG spans]:::built --> TDB
    SVC[Bridge · sandbox spans]:::built --> TDB
    PRUNE[7-day prune]:::built -.-> TDB
    TDB --> VIEW[Trace view]:::built
```

| Part | Phase |
| --- | --- |
| Span per request, per Mediary operation and per service endpoint, `traceparent` across processes, batched SQLite writes | 1 |
| Lifecycle and pipeline spans, job spans linked to the original admitting operation, 7-day retention (at startup and hourly), bounded attributes (job id, subject, file ordinal, pages, chunks, outcome, engine, timings), trace ids in logs | 4 |
| A span per agent call, the list of calls and the tree of times in Settings | `activity` |

Traces serve debugging. Every process writes its own spans to the one file; no collector service. No course text, file names or paths in spans.

---

## What this changes in the phases

The [board](https://github.com/users/paulhondola/projects/6) has the delivery status.

| Phase | Added by these decisions |
| --- | --- |
| 3 | Increment 1 (`get_page`) also brings the narrow ports, per-module import contracts and worker errors in infra. |
| 4 | On-demand services, idle settings, `groundly models`, offline use once installed, status tree, linked job spans, trace retention and lifecycle measurements. |
| [5a](../superpowers/specs/2026-12-14-v2-phase-5a-pipeline-design.md) | Verified snapshots, shared extraction cache, `groundly cache`, structural chunking and fixed-size benchmark windows. |
| [5b1](../superpowers/specs/2026-12-22-v2-phase-5b1-current-files-design.md) | Search only files at their last scanned revision, count the files left out, and read ignore rules. |
| [`index-presets`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) | Choose the chunker of a course's index by preset. |
| [`citations-by-text`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) | Keep a citation while its exact text is in its file, however an index splits it. |
| [`granite-engine`](../superpowers/specs/2026-12-27-v2-extraction-design.md) | Read PDFs and images with a preset's engine, add Granite-Docling with an optional model for benchmarks, and measure it against docling. |
| [`mineru-engine`](../superpowers/specs/2026-12-27-v2-extraction-design.md) | Add MinerU2.5 behind `groundly[research]` as a further engine, measured by benchmarks before it was offered. |
| [`index-switch`](../superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md) | Keep several indexes, switch the active one (`POST /api/subjects/{subject}/indexes/{index}/use`) after looking up its citations, and delete an inactive one (`POST /api/subjects/{subject}/indexes/{index}/delete`). |
| [`search-fusion`](../superpowers/specs/2026-12-25-v2-search-fusion-design.md) | Select and explain an alternative to RRF on a compatible index. |
| [`engine-choice`](../superpowers/specs/2026-12-27-v2-extraction-design.md) | Install an engine's model by name, offer MinerU as experimental, and keep citations through a switch, an export and an import when engines read a file differently. |
| [`semantic-chunking`](../superpowers/specs/2027-01-01-semantic-chunking-design.md) | Add a chunker that cuts where neighbouring sentences are least alike, for benchmarks only, and compare it with structural and fixed-size chunks. |
| 5f | The research lab, a page that compares experiments in one table. |
| [6a](../superpowers/specs/2026-12-17-v2-phase-6a-topic-map-design.md) | `grounding` module, evidence snapshots and revalidation, topic gate with batched search, one owner for `subject.db`, map on the page. |
| 6b | Question gate on passage handles, question bank. |
| [7](../superpowers/specs/2026-12-18-v2-phase-7-tests-and-mastery-design.md) | `practice` module and `progress.db`: tests on the page, attempts, mastery, `progress`, `answers_to_review` and `review_answers`, the `groundly-grade` skill. |
| [8a](../superpowers/specs/2026-12-21-v2-phase-8a-agent-runs-design.md) | ACP bridge (ACP v2, Claude) and Sandbox service (macOS), with v1's permission seam and its isolation tests kept inside the sandbox; the run token held by the bridge, never the agent; runs as jobs; one running job per subject; `/api/events`; runs unavailable on Linux until 8c and on Windows, recorded as a deliberate parity change. |
| [8d](../superpowers/specs/2026-12-22-v2-phase-8d-new-page-design.md) | Delivered: a sidebar of courses with a live line each, three tabs for a course, the topic to study next, Groundly's state on the page, Settings, dark and light; `GET /api/progress` for every course's mastery. |
| [8b](../superpowers/specs/2026-12-27-v2-agents-design.md) | Delivered: the pick of agent, model and effort before a run, Codex on macOS, and the agent's limit, shown in the picker and checked before a run. Still to build: Codex on Linux; Antigravity when it speaks ACP v2. |
| [8c](../superpowers/specs/2026-12-24-v2-phase-8c-linux-sandbox-design.md) | The Linux sandbox. |
| [9a](../superpowers/specs/2026-12-21-v2-phase-9a-bundles-design.md) | Delivered: `sharing` module, bundles of data files in parts, export and import, import as a job, copied sources with `index --copy`. No page change. |
| [`backup-restore`](../superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md) | Delivered: `groundly backup` writes every course, its test history included, into a folder, and `groundly restore` brings the courses back; backups have a lane of their own. |
| [safe-files](../superpowers/specs/2026-12-25-v2-phase-safe-files-design.md) | Delivered: a run compares each folder's drive before and after reading it; Core holds its port until its process is gone and ends hard, so whatever it writes survives a cut; `groundly remove` goes through `transfers/`. |
