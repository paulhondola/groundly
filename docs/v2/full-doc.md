# Groundly v2 — architecture decisions from the Astra conversation

This record preserves the decisions and rationale needed to review the implementation skeleton. The [v2 architecture spec](../superpowers/specs/2026-12-09-v2-architecture-design.md) governs where the discussion was later refined. The [Phase 1](../superpowers/specs/2026-12-09-v2-phase-1-end-to-end-path-design.md) and [Phase 2](../superpowers/specs/2026-12-09-v2-phase-2-subjects-sources-jobs-design.md) specs define what the early skeleton is expected to demonstrate.

## 1. Why rebuild

The opening review found four useful signals in v1. Agent execution depended on HTTP schemas, which tied a reusable capability to one host. Extraction and chunking were coupled inside the extraction worker, constraining independent experiments. Embedding and reranking contracts were scattered across consumers and implementation modules. Web routing, run state, and transport reconciliation had accumulated in the same files.

The run attribution example showed a behavioral consequence. Astra replayed a Groundly tool-write record and an ACP event with identical names and payloads but no shared execution ID. Both arrival orders counted one write. When the ACP event arrived first, the code attached its call ID to the write. When the Groundly record arrived first, the call ID stayed unknown. The same evidence had produced two different attribution results. A matching payload can help reconcile counts. An authoritative association needs a shared identifier, and ambiguous attribution stays unknown.

The rebuild gives each capability an explicit owner and makes the guarantees observable through real use cases. The thesis extension test is concrete: a second OCR or fusion implementation should require an adapter and its registration, with the diff recorded as evidence. An architectural pattern earns its place by serving a running operation in its phase.

## 2. Packaging, runtime, and hosts

One uv workspace and lockfile support separate app, service, and library packages. The student installs one distribution with `uv tool install groundly`, with classic RAG included. Separate student installs or a launcher provisioning multiple environments would complicate setup and upgrades for the pipeline every student needs. Development and testing can still isolate workspace members. The `groundly[research]` extra carries the optional MinerU adapter. Future services with incompatible dependencies can use separate environments when needed.

`groundly start` explicitly starts Core. `groundly status` and `groundly stop` manage it. Core binds to loopback by default. Tailscale access is opt-in and retains the v1 per-socket perimeter when it returns in Phase 9. CLI business operations use the handwritten Python HTTP client. HTTP-capable MCP hosts use Core's `/mcp`, and stdio-only hosts use `groundly mcp`, a FastMCP relay that forwards to the same endpoint. The web UI is served by Core. When Core is unavailable, business operations report how to start it. The standalone CLI and MCP execution paths were dropped to give models, job ownership, cancellation, and writes a single coordinator. Explicit startup makes memory use predictable.

Core is a modular monolith. Classic RAG is a private FastAPI service on loopback with typed HTTP contracts and a Core-issued token. It shares the bundled Python environment but runs as a separate process, so it can exit and reclaim model memory. Core owns supervision and business state. RAG owns the compute pipeline and derived index. An in-process RAG adapter was considered for a cheaper first build. HTTP provides a process boundary without adding an external deployment to the student experience. A broker, gRPC, and remote compute are deferred. Tauri remains a possible future desktop shell for the same frontend and Core API.

```mermaid
flowchart LR
    Start["groundly start"] --> Core
    CLI["CLI"] -->|HTTP| Core
    Web["Static web UI"] -->|HTTP| Core
    Native["HTTP-capable MCP host"] -->|"/mcp"| Core
    Stdio["Stdio-only MCP host"] --> Relay["FastMCP stdio relay"]
    Relay -->|"Streamable HTTP /mcp"| Core
    Core["Groundly Core"] -->|Private authenticated HTTP| RAG["Classic RAG service"]
    RAG --> OCR["Extraction child process"]
    Core --> Business[("Core-owned data")]
    RAG --> Index[("Representation index")]
    Tauri["Future Tauri shell"] -.-> Web
```

For later ACP page runs, Core issues a run-scoped token that binds the subject and allowed tools. The agent calls the same MCP server. Run teardown revokes the token, and host support determines whether it travels by HTTP header or the stdio relay environment. The Phase 8 spec will settle the remaining transport details.

## 3. Core module boundaries and dispatch

| Boundary | Decision |
| --- | --- |
| Domain | Entities, value objects, and business rules in plain Python. |
| Application | Typed commands and queries, their handlers, and explicit orchestration. |
| Ports | The provider owns its inbound public contract. The consumer owns its outbound dependencies. |
| Adapters | The feature owns concrete implementations. Infrastructure shares technical primitives such as session factories, HTTP clients, and tracing. |
| Public API | Each business module exposes its supported interface through `__init__.py`. Small layers start as files and grow into packages as needed. |
| Composition | The composition root selects implementations. Dishka handles dependency resolution and resource scopes. |

Core's HTTP and MCP adapters dispatch typed operations through Mediary. Mediary centralizes cross-cutting behavior such as an OpenTelemetry span per operation and future run authorization. A host reaches the mediator and contracts, with repositories available through application ports. Direct handlers offered simpler wiring for a small app. Typed CQRS with Mediary was chosen to keep application operations consistent across hosts and put tracing and authorization in one dispatch path. Dishka was chosen over manual assembly for scoped dependencies as the number of implementations grows.

```mermaid
flowchart LR
    Host["Core HTTP routes and MCP tools"] --> Mediator["Mediary"]
    Mediator --> Command["Command handler"]
    Mediator --> Query["Query handler"]
    Command --> Domain["Domain rules"]
    Command --> Port["Consumer-owned port"]
    Query --> Port
    Adapter["Feature adapter"] -->|Implements| Port
    Adapter --> Infra["Shared technical infrastructure"]
    Composition["Composition root and Dishka"] -->|Wires| Adapter
    Composition -->|Supplies dependencies| Command
    Composition -->|Supplies dependencies| Query
```

Use app-scoped settings and managers, operation-scoped units of work, and independent lifetimes for background jobs and runs. A request can return a job ID while the job still needs repositories and a worker handle. Closing the request scope must leave the job able to complete or cancel. Inject repositories or factories and create thread-bound database connections at the point of use. Managers remain responsible for process and model lifecycles.

Keep correctness-critical changes explicit in handlers. In-process Mediary notifications are for optional reactions and refresh. Subscribers reconcile from authoritative state, and their failure does not alter a committed command's result. Long-running handlers explicitly own cancellation and check it before committing. A cancelled mediator dispatch alone cannot stop a handler already running in a thread.

## 4. Jobs, cancellation, and resource lifecycle

Core owns scheduling and persistent job history in `jobs.db`. Specialized executors share a lifecycle without sharing an implementation. Phase 2 starts with one FIFO index queue across subjects, one running index job globally, and at most one waiting index job per subject. Repeat submissions can merge sources into the waiting job. The [Phase 4 design](../superpowers/specs/2026-12-13-v2-phase-4-services-on-demand-design.md) keeps model installation out of the queue: it is a request that can be run again. Workers emit per-item outcomes and stop cooperatively. Clients can read durable state when reconnecting.

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Running
    Queued --> Cancelled: cancel before start
    Queued --> Interrupted: Core stops or crashes
    Running --> Succeeded: reached the end
    Running --> Failed: could not continue
    Running --> Interrupted: Core stops or crashes
    Running --> Cancelling: cancel requested
    Cancelling --> Cancelled: worker stopped
    Cancelling --> Succeeded: completion won the race
    Cancelling --> Failed: execution failed
    Cancelling --> Interrupted: Core stops or crashes
```

A job can succeed with individual file failures if it reached the end. Cancellation preserves committed work. In Phase 2, the RAG service finishes the current file when asked to cancel, and Core records each outcome as it arrives. If Core exits between worker commit and Core's record, the next scan can replace that file's chunks idempotently. Startup marks unfinished jobs interrupted. An explicit retry creates a new job linked to the prior attempt and scans the sources again. Job history remains independent of diagnostic trace retention.

Initial supervision proves process spawn, health, private authentication, and shutdown. Idle exit, restart after a crash, and manual unload are Phase 4. Heavy resources load lazily. The configurable Phase 4 idle defaults are 15 minutes for the RAG service, 10 for embeddings, and 5 for reranking. OCR resources release after the indexing job. Unload releases memory while retaining downloaded weights. Core reads the global settings on startup. RAG owns the models in Groundly's private folder, where a model counts as installed only when its folder is complete. Installing them prepares indexing and search for offline use. First use fetches what is missing, in a separate process that is the only one to use the network.

## 5. Sources, storage, and evidence

Linked source folders are indexed in place and remain read-only to Groundly. A subject's `sources.toml` stores local folder mappings. Scans skip symlinks and refuse paths that resolve outside the source root. Folder configuration is limited to ignore patterns (5b1). Invalid settings abort the selected job before scans take effect. The source tree follows the filesystem. The topic tree represents concepts. A citation connects them while keeping both navigable.

Material identity is immutable source name plus POSIX relative path. The content revision is a SHA-256 digest. Phase 2 adds the source name to Phase 1's `groundly://<subject>/<relative-path>#page=N`, giving `groundly://<subject>/<source>/<relative-path>#page=N`. Explicit scans classify new, changed, unchanged, failed, missing, and returning files. An unavailable source retains its indexed knowledge. Move detection and automatic watching are deferred. V2 bundles preserve the relative folder tree and omit machine-local paths. The v2 schema starts from a clean baseline and accepts v2 bundles and reindexed original sources.

| Data | Owner and lifetime |
| --- | --- |
| Sources, revisions, representations, topics, questions, evidence | Core, in the subject catalog and `subject.db`. |
| Validated extraction streams from 5a | RAG, shared by compatible builds in a single subject. Disposable, excluded from exports and backups. |
| Indexed text, chunks, vectors, lexical indexes | RAG, in a per-representation `index.db`. Rebuildable derived data. |
| Attempts, grades, progress | Core, in `progress.db`. Student private. Included only in a backup to a student-chosen location. |
| Jobs, traces, remote access | Separate operational stores with their own retention. Excluded from subject exports. |
| Original files | Student-owned linked folders. Managed copies are a later import and packaging feature. |

```mermaid
flowchart LR
    Files["Linked source folders"] --> Scan["Core scan and revision plan"]
    Scan -->|Send file and revision| RAG["RAG service"]
    RAG -->|Owns and replaces| Index[("Derived index.db")]
    RAG -->|Per-file outcomes and candidate passages| Core["Core"]
    Core -->|Records material state| Subject[("subject.db")]
    Core -->|After verification| Evidence["Immutable evidence snapshot"]
    Question["Question or topic"] -->|SQLite foreign key| Evidence
    Evidence -->|Stored in| Subject
```

Core stores the exact verified passage, source identity and revision, relative path, locator, and representation and profile provenance in a bounded immutable snapshot. Identical accepted evidence can be reused. Foreign keys within `subject.db` guarantee that questions and topics reference existing evidence. Source changes make old evidence historical until revalidated. Removing or rebuilding an index preserves accepted evidence. References alone would tie reviewability to a reachable file or index. Retaining full extraction in Core would duplicate the service's responsibility.

Use plain dataclasses for domain entities, SQLAlchemy imperative mapping for transactional writes, SQLAlchemy Core or SQL for read projections, and specialized adapters for vector and lexical indexes. SQLite connections use WAL and `busy_timeout`. Each atomic operation has one explicit module-specific unit of work. Transactions end before extraction, embedding, or an agent run. Across Core and RAG, reconcile durable per-file outcomes with idempotent replacement rather than relying on a cross-service transaction.

## 6. Representations, RAG strategies, and grounding

A subject can hold multiple representations of the same materials while sharing its topic tree, question bank, and progress. A provider declares its capabilities: `RepresentationBuilder`, `EvidenceSearcher`, `KnowledgeRecaller`, `CitationResolver`, `IncrementalUpdater`, and `RepresentationInspector`. Classic RAG implements the evidence and inspection path. Later MeMo would implement recall, exposed separately from `search`. From 5b2 only the active evidence representation supplies cited source passages, and plain indexing updates it. From 5b1 search leaves out files that aren't indexed at their last scanned revision and reports how many. MeMo's possible generated answers would carry independently retrieved support or an explicit indication that no supporting evidence was found. MeMo, AST indexing, shared extraction across providers, and sandbox execution are future work.

Classic RAG owns extraction and OCR, chunking, embeddings, dense/sparse/BM25 channels, fusion, and reranking. Typed strategies are explicitly registered and composed from named, built-in choices. Initialization is lazy. A **representation** identifies the built index and its compatibility choices. A **retrieval profile** configures how that index is queried. A profile's channels, depth, fusion method and rerank pool can change on a compatible index, and so can the result count and reranking, which are options of each search. Changing OCR, chunking, or embedding identity requires reprocessing. Preserve the pinned BGE-M3 revision and embedding interchange tolerance across MLX and non-Apple backends. Phase 1 proves the dense path. Later phases add the other channels and RRF. The agreed OCR set is Docling + RapidOCR by default, Granite-Docling as the second bundled adapter, and MinerU2.5 in the research extra. The [Phase 5 overview](../superpowers/specs/2026-12-14-v2-phase-5-extension-proofs-design.md) separates extraction reuse, representation selection, fusion, OCR adapters and experimental semantic chunking into six PRs.

```mermaid
flowchart LR
    Source["Source and revision"] --> OCR["Reader and OCR"] --> Chunk["Chunking"] --> Encode["Embedding and lexical indexing"]
    Encode --> Index[("Representation index")]
    Profile["Compatible retrieval profile"] --> Channels["Dense, sparse, and BM25"]
    Index --> Channels
    Channels --> Fusion["Fusion"] --> Rerank["Optional reranking"] --> Hits["Cited evidence"]
```

Each gate names its own fixed search settings. For questions, Core checks structure, re-retrieves the item's text, and requires one of the proposed cited passages to return. For topics, Core selects sources from each node's title and summary and rejects the whole tree if a node lacks support. A citation makes the source passage inspectable. The gate's claim is limited to evidence support or topicality. Answer correctness and the truth of generated summaries are outside that claim.

```mermaid
flowchart LR
    Source["Original sources"] --> Evidence["Evidence index"]
    Evidence --> Search["Cited search"] --> Agent["External agent"]
    Recall["Future MeMo recall"] -.->|Generation input| Agent
    Agent -->|Proposed question and citations| Gate["Core question gate"]
    Evidence -->|Fixed gate settings| Gate
    Gate -->|Pass| Saved["Question and evidence snapshot"]
    Gate -->|Fail| Rejected["Machine-readable reason"]
```

System rules outrank task parameters. Course text, imported content, and user input enter as inert data, quoted and delimited for agents and rendered as text nodes in the page. Page runs use fixed templates with validated identifiers and receive course text only through tools. Import and restore validate the bundle schema and confine archive paths before extraction, including refusal of symlinks. Groundly uses no API key or remote model. The future local-model allowance is scoped to the representation worker when MeMo lands. Programming assessments remain gated until an isolated runner can enforce the execution boundary.

## 7. Contracts and frontend

Core owns the public API and worker capability contracts. Shared Pydantic DTOs in `packages/contracts` validate transport, while domain entities stay independent. Worker output is validated before it reaches the grounding gate. The Python client is handwritten and typed, with dedicated handling for event streams and binary transfers. OpenAPI produces the TypeScript definitions consumed through `openapi-fetch`; CI checks both the API artifact and generated types for drift. MCP tools inside Core dispatch the same application operations.

```mermaid
flowchart LR
    DTO["Core-owned Pydantic DTOs"] --> API["FastAPI and OpenAPI"]
    DTO --> Python["Handwritten Python client"] --> CLI["CLI"]
    DTO --> Worker["Typed worker HTTP contracts"]
    API --> Types["Generated TypeScript types"] --> Fetch["openapi-fetch"] --> UI["SvelteKit static SPA"]
    API --> SSE["Dedicated SSE adapters"]
    SSE --> UI
    SSE --> Python
```

The frontend uses SvelteKit and Svelte 5 as a static SPA served by Core. The built assets ship with the server, so installing Groundly needs no Node runtime. Feature modules have explicit public entry points. Routes compose features, shared components are domain-neutral, and import restrictions protect those boundaries. TanStack Query owns server state and runes own local interaction state. Tailwind and shadcn-svelte provide the primitives. Editors, graphs, and other specialized libraries enter with the features that need them. Schema-generated configuration forms are deferred.

## 8. Observability, enforcement, and review evidence

OpenTelemetry traces follow Core operations across HTTP into RAG. Groundly emits a span per Mediary operation with bounded failure categories and no automatic exception capture. Course content and raw exception text stay out of default spans. Local batches go to `traces.db` with retention limits, logs carry trace and span IDs, and nothing exports them. The conversation explored a combined metrics, logs, and trace dashboard. The v2 spec scopes early work to traces, with metrics later and a tree of times for one call or job in the `activity` card.

Static checks enforce package and module dependencies, cycle restrictions, typing, formatting, and API drift. Contract and behavioral tests prove what import rules cannot: storage ownership, worker isolation and authentication, transactions, cancellation, evidence integrity, grounding, and import/export trust boundaries. Use deterministic fakes, real temporary SQLite, and in-process HTTP for routine tests. Run real OCR, embeddings, retrieval evaluation, and performance separately on versioned fixtures or controlled thesis datasets. Coverage prioritizes risks over a global percentage.

The initial rebuild landed on `main`. Each subsequent main phase merges directly into `main` from its phase branch. One fixture PDF is indexed synchronously and searched through the real contracts, RAG service, and all active hosts. Phase 2 adds linked subjects, source revisions, and persistent jobs, with clients polling for progress. Later phases add full RAG, the supervisor and extension proofs, grounding gates and assessments, ACP runs and SSE job progress, then sharing and operations.

| Review area | Evidence to look for in the skeleton |
| --- | --- |
| Runtime | Starting Core, indexed search from CLI, web, and MCP, and a clear failure for business operations when Core is stopped. |
| Internal boundaries | A CLI search produces one trace across Core's Mediary dispatch and RAG `/search`. Import checks reject host-to-storage and cross-module shortcuts. Core imports no Torch, Docling, or embedder. |
| Sources and jobs | Relative paths and source identity survive indexing and search. Changed files reindex, hits for missing files stay searchable with unavailable status, and cancellation or process death preserves committed file outcomes. |
| Compute and extension | The first path uses the RAG HTTP contract. Later extension proofs show a second adapter registered without changing Core, and compatible query profiles reuse the same index. |
| Verification and privacy | When the gates arrive, an experimental profile cannot relax verification. Evidence survives representation deletion, and traces and subject exports preserve their privacy boundaries. |

Use the [phase specs](../superpowers/specs/2026-12-09-v2-architecture-design.md#7-phases) for phase obligations, the [v1 parity matrix](parity.md) for deliberate behavior changes, and the [performance baseline](baseline.md) for measurements.
