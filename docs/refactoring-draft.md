# Review architecture and file targets

> [$superpowers:brainstorming](~/.codex/plugins/cache/claude-plugins-official/superpowers/7.0.2/skills/brainstorming/SKILL.md) analyze the current branch compared to the architecture design in codex/architecture-design-specs. perform an architecture review, then we'll discuss on how to clean up the remaining files, in order to separate the interfaces from the main implementations and clean up the web code. target the files with many LOC or other important files that should be dedicated interfaces

<details><summary>4 previous messages</summary>

> I’m using the brainstorming skill to compare the branch with the design specs, trace where interfaces still depend on implementations, and rank the web cleanup targets. I’ll keep this review read-only.
>
> I couldn’t resolve `codex/architecture-design-specs` locally or on origin. I found the Phase 1 design in this branch’s history and the parallel draft branch. The import check passes, but I found a potential run-accounting bug that the layer check can’t catch. I’ll verify it before ranking the cleanup work.
>
> `★ Insight ─────────────────────────────────────`
> The runner sees a write through two channels, the host event and Groundly’s own record. Matching identical results can prevent double counting, but only a shared execution ID proves which call produced a write. I’ll check whether reversing the arrival order changes that attribution.
> `─────────────────────────────────────────────────`
>
> `★ Insight ─────────────────────────────────────`
> The probe counted one write in both orders. When the host event arrived first, the runner attached a call ID without a shared identifier. When Groundly’s record arrived first, it left the call ID unknown. That gives us a concrete regression test for separating outcome tracking from the runner.
> `─────────────────────────────────────────────────`
</details>

# Architecture review — Phase 1 modular monolith

**My assessment is that the branch has established most of the intended architectural boundaries, but several implementations still own too many responsibilities.** The next cleanup should concentrate on making those boundaries explicit, particularly around agent execution, ingestion, retrieval and the web application.

I would keep the modular monolith and the single Python distribution.

## 1. Comparison with the architecture design

I reviewed `feat/phase-1-modular-monolith` at `bb8ac49` against the [Phase 1 architecture specification](docs/superpowers/specs/2026-12-06-01-architecture-design.md), its earlier revision at `47e8e4f`, and the parallel `codex/architecture-phase-drafts` branch.

The exact `codex/architecture-design-specs` branch was unavailable locally and on origin. The earlier specification revision and the parallel draft have identical architecture spec content.

| Architectural objective | Assessment | Remaining work |
|---|---|---|
| Single modular monolith | 🟢 Good | Preserve existing package structure |
| Dependency direction | 🟢 Good | Strengthen enforcement within modules |
| Replaceable agent drivers | 🟡 Partial | Separate ACP internals and qualification |
| Neutral execution contract | 🟡 Partial | Decouple execution types from web schemas |
| Replaceable document readers | 🟡 Partial | Separate reader contracts from worker execution |
| Replaceable embedding and reranking | 🟡 Partial | Promote private protocols into dedicated contracts |
| Composable retrieval | 🟢 Good | Narrow storage dependencies |
| Storage encapsulation | 🟡 Partial | Separate persistence responsibilities |
| Web backend | 🟠 Needs cleanup | Split route registration and orchestration |
| Web frontend | 🟠 Needs cleanup | Separate state, transport and presentation |
| Observability readiness | 🟡 Partial | Stabilize event and outcome contracts |

The import-linter check passed across **62 files and 179 dependencies**, with zero broken contracts. Its current single contract covers broad architectural layers. It does not enforce separation inside those layers.

## 2. Highest-priority findings

### P0 — Run outcomes have an attribution bug

[runs.py:421](groundly/web/runs.py#L421) contains reconciliation logic that falls back to matching the tool name and canonical payload when execution IDs cannot be matched.

I reproduced an inconsistency using identical inputs with reversed arrival order.

| Arrival order | Execution ID | Associated call ID |
|---|---|---|
| Groundly record first | `local-1` | `None` |
| ACP event first | `local-1` | `host-A` |

Both counted one write. Only the second claimed a specific cross-protocol association, despite having no additional evidence.

This conflicts with the specification's requirement to preserve unknown associations when attribution is ambiguous.

**Recommendation:** Give outcome reconciliation its own module and contract, with regression tests covering both arrival orders, repeated payloads and conflicting IDs. Resolve this before Phase 2 tracing depends on it.

### P1 — The agent abstraction is still coupled to HTTP schemas

[driver.py:8](groundly/web/driver.py#L8) imports `ProviderId`, `ProviderInfo` and `RunSelection` from `web/schemas.py`.

The driver already has a useful neutral interface through `AgentDriver`, `RunHandle`, `RunSpec` and `RunEvent`. However, its fundamental types depend on the module that defines the HTTP API.

That means a future CLI execution client or research harness would inherit web-specific dependencies.

**Recommendation:** Move execution and selection contracts into a dedicated execution module. Let the HTTP schemas consume or adapt those contracts.

### P1 — Model interfaces exist, but consumers own them independently

The existing branch already uses structural typing in several places.

- [`_QueryEmbedder`](groundly/retrieval/vector.py#L130)
- [`_PairReranker`](groundly/retrieval/vector.py#L136)
- [`_StreamEmbedder`](groundly/ingestion/pipeline.py#L249)

Meanwhile, the reranker depends on `embeddings.py` for shared model infrastructure, and validation is distributed between implementation modules.

**Recommendation:** Establish public, capability-specific model contracts. Keep query encoding, streaming encoding and scoring independently injectable.

### P1 — Extraction and chunking remain physically intertwined

[extract_worker.py](groundly/ingestion/extract_worker.py) contains reader registration, Docling conversion, tokenization, chunking, page processing, request validation and worker communication.

Additionally, [pipeline.py:290](groundly/ingestion/pipeline.py#L290) accepts the concrete `SubprocessExtractor`, with runtime compatibility handling through `getattr` further down.

This is a particularly good candidate for interface extraction because the design explicitly requires interchangeable readers and independent chunking.

---

## 3. Files to target by size and responsibility

These are production source lines, excluding generated TypeScript schemas, compiled assets and tests.

| Priority | File | LOC | Recommended separation |
|---|---|---:|---|
| 🔴 1 | [acp_driver.py](groundly/web/acp_driver.py) | 1,913 | Profiles, qualification, transport, client, lifecycle |
| 🔴 2 | [runs.py](groundly/web/runs.py) | 1,376 | Outcomes, events, prompts, queue, execution |
| 🔴 3 | [app.py](groundly/web/app.py) | 1,223 | Application composition, dependencies, routers |
| 🟠 4 | [store.py](groundly/core/store.py) | 971 | Schema, connections, search, materials, question bank |
| 🟠 5 | [extract_worker.py](groundly/ingestion/extract_worker.py) | 909 | Readers, chunking, worker protocol |
| 🟠 6 | [run.svelte.ts](web/src/lib/run.svelte.ts) | 717 | Stream connection, reconciliation, commands, state |
| 🟠 7 | [schemas.py](groundly/web/schemas.py) | 650 | Feature-specific API schemas |
| 🟠 8 | [TestView.svelte](web/src/lib/views/TestView.svelte) | 641 | Test session logic, navigation, answer components |
| 🟡 9 | [bundle.py](groundly/core/bundle.py) | 553 | Inspect archive validation and interchange responsibilities |
| 🟡 10 | [extract.py](groundly/ingestion/extract.py) | 531 | Extraction contracts and subprocess implementation |
| 🟡 11 | [restore.py](groundly/core/restore.py) | 521 | Preserve restore transaction ownership |
| 🟡 12 | [remote.py](groundly/web/remote.py) | 507 | Authentication, persistence, remote access |
| 🟡 13 | [pipeline.py](groundly/ingestion/pipeline.py) | 495 | Inject explicit extraction and embedding contracts |
| 🟡 14 | [TreeView.svelte](web/src/lib/views/TreeView.svelte) | 491 | Topic panel and tree presentation |
| 🟡 15 | [vector.py](groundly/retrieval/vector.py) | 442 | Search contracts, strategy, channel execution |
| 🟡 16 | [embeddings.py](groundly/llm/embeddings.py) | 421 | Model lifecycle, validation, concrete encoder |

The three largest web backend files alone contain **4,512 lines**.

The Phase 1 changes added a net 766 lines to `acp_driver.py` and 449 to `runs.py`. These are where much of the new architectural complexity accumulated.

## 4. Where dedicated interfaces make sense

Some smaller files deserve attention before larger ones because of their architectural importance.

| Proposed contract | Current location | Purpose |
|---|---|---|
| `AgentDriver` | `web/driver.py` | Execute any supported agent |
| `RunHandle` | `web/driver.py` | Stream events and cancel execution |
| `RunEvent` | `web/driver.py` | Neutral execution events |
| `RunSelection` | `web/schemas.py` | Validated execution preferences |
| `Extractor` | Concrete dependency in `pipeline.py` | Extract documents and manage lifetime |
| `PageReader` | `extract_worker.py` | Produce normalized pages |
| `QueryEmbedder` | Private in `vector.py` | Encode search queries |
| `StreamEmbedder` | Private in `pipeline.py` | Stream indexing embeddings |
| `PairReranker` | Private in `vector.py` | Score query–candidate pairs |
| `SearchStore` | Implicit in `vector.py` | Execute search channels and resolve citations |
| `RetrievalBatchResult` | `vector.py` | Return hits and observations |
| Gate outcome records | `runs.py`, `schemas.py` | Preserve authoritative write information |

I would favor Python `Protocol`, immutable dataclasses and existing Pydantic types where validation is required. A project-wide hierarchy of abstract base classes would add little here.

## 5. Proposed backend structure

This is the direction I would recommend discussing. Names are provisional.

```text
groundly/
├── core/
│   ├── store/
│   │   ├── connection.py
│   │   ├── schema.py
│   │   ├── materials.py
│   │   ├── search.py
│   │   ├── questions.py
│   │   └── topics.py
│   └── ...
│
├── llm/
│   ├── contracts.py
│   ├── lifecycle.py
│   ├── validation.py
│   ├── embeddings.py
│   ├── rerank.py
│   └── mlx_xlmr.py
│
├── ingestion/
│   ├── contracts.py
│   ├── readers/
│   │   └── docling.py
│   ├── chunking.py
│   ├── extract.py
│   ├── extract_worker.py
│   └── pipeline.py
│
├── retrieval/
│   ├── contracts.py
│   ├── strategy.py
│   ├── hits.py
│   └── vector.py
│
├── execution/
│   ├── contracts.py
│   ├── providers.py
│   ├── flows.py
│   ├── prompts.py
│   ├── outcomes.py
│   ├── events.py
│   ├── runner.py
│   └── acp/
│       ├── profiles.py
│       ├── qualification.py
│       ├── transport.py
│       ├── client.py
│       └── driver.py
│
├── agents/
├── mcp/
├── cli/
└── web/
    ├── app.py
    ├── dependencies.py
    ├── routes/
    ├── schemas/
    └── ...
```

The most significant decision here is introducing **`groundly/execution/`**.

Agent execution has grown into a domain of its own. Moving it out of `web/` would allow the web page, future research harnesses and other clients to use the same execution machinery.

It would also resolve an existing dependency where [MCP page-flow enforcement](groundly/mcp/page_flow.py#L16) imports its flow definitions from the web package.

### What I would preserve

- One distribution and installation.
- Existing synchronous and asynchronous execution boundaries.
- Shared lazy model instances.
- The warm extraction subprocess.
- `SubjectStore` as a public entry point while splitting its internals.
- Existing wire formats and generated clients.
- Gate-owned retrieval settings and thresholds.
- Existing transaction and cancellation guarantees.

## 6. Web backend cleanup

### `app.py` should become the composition root

Currently, `create_app()` registers routes covering almost every feature and contains significant endpoint-specific behavior.

A natural separation already exists in the file.

| Proposed router | Existing responsibility |
|---|---|
| `pages.py` | SPA entry points and material serving |
| `subjects.py` | Subject listing and topic trees |
| `quizzes.py` | Draw, check, submit, history and results |
| `exports.py` | Export information and downloads |
| `runs.py` | Discovery, launch, cancellation and queue management |
| `streams.py` | SSE connection lifecycle |
| `remote.py` | Pairing, authentication and device management |
| `backup.py` | Backup and restore operations |

FastAPI's existing `APIRouter` and dependency injection are sufficient.

The application factory should retain startup, shutdown, middleware, common error handling, shared service creation and router registration.

### `schemas.py` should follow feature ownership

```text
web/schemas/
├── common.py
├── subjects.py
├── quizzes.py
├── runs.py
├── remote.py
└── backup.py
```

Preserve the generated OpenAPI contract throughout the refactor. The existing schema and TypeScript generation checks are valuable protection against accidental API changes.

## 7. Web frontend cleanup

The frontend already has useful foundations through typed REST clients, TanStack Query and Svelte stores. I would build on those.

### `run.svelte.ts` — highest frontend priority

This file currently handles:

- Reactive run state.
- SSE subscription management.
- Incoming event processing.
- Reconnection and reconciliation.
- Queue management.
- Start, stop and removal commands.
- Browser visibility and wake handling.
- Query invalidation.

The existing [sse.ts](web/src/lib/api/sse.ts) already defines the transport interface and injectable event-stream factory.

I would extend that separation into a feature directory.

```text
web/src/lib/features/runs/
├── state.svelte.ts
├── stream.ts
├── reconcile.ts
├── commands.ts
└── components/
```

Keep a single public store for consumers. Internally, make reconciliation independently testable without a browser or Svelte component.

### `TestView.svelte`

The first 366 lines are script logic, including answer persistence, navigation, checking, submission and keyboard handling.

Extract the test session behavior first.

```text
features/testing/
├── session.svelte.ts
├── persistence.ts
├── Question.svelte
├── AnswerOptions.svelte
└── TestNavigation.svelte
```

### `TreeView.svelte`

The existing tree helpers already provide a useful start. The topic detail panel, chooser and keyboard focus management are the clearest remaining component boundaries.

I would defer cosmetic redesign. These changes should preserve the existing student experience.

## 8. Recommended cleanup order

| Phase | Focus | Reason |
|---|---|---|
| 1 | Outcome attribution and characterization tests | Establish trustworthy behavior before moving code |
| 2 | Execution contracts and ACP decomposition | Largest concentration of new complexity |
| 3 | FastAPI routers and schemas | Reduce web coupling |
| 4 | Model, extraction and retrieval contracts | Complete replaceability objectives |
| 5 | Svelte run store and large views | Separate transport, state and presentation |
| 6 | Storage internals | Highest dependency count and transaction risk |
| 7 | Architecture enforcement | Prevent responsibilities from accumulating again |

The dependency graph identifies `SubjectStore` as the most connected abstraction, with 209 edges, followed by `Subject` with 178 and `Runner` with 139. That is why I would leave storage restructuring until the narrower consumer interfaces are established.

## 9. The architectural decision I'd discuss first

There are three viable approaches.

| Approach | Benefits | Cost |
|---|---|---|
| **A. Split large files in place** | Smallest migration, minimal import changes | Execution remains coupled to web |
| **B. Dedicated domain contracts and implementations** | Clear ownership, reusable execution, supports Phase 2 and 3 | Moderate import and test migration |
| **C. Full ports-and-adapters architecture** | Maximum isolation and substitution | Considerable additional structure for a local thesis application |

**I recommend B.** It fits the modular-monolith decision and provides meaningful isolation without introducing unnecessary infrastructure.

The first question I would settle is **should agent execution become a first-class `groundly/execution/` module, independent of the web application, or should it remain under `groundly/web/` with its internals reorganized?**

That decision will shape most of the subsequent cleanup.

---

**Verification:** Import-linter passed, and the outcome attribution inconsistency was reproduced independently. No repository files were changed.
**Limitations:** I did not run the full regression suite or qualify real hosts. The requested branch name was unavailable, so I used the matching historical design and its subsequent locked specification.

> lets discuss what C could switch in our system, taking into consideration the future OTeL traces db + small UI inspector, future code sandbox (leetcode style), etc

<details><summary>1 previous message</summary>

> I’ll check the tracing and research designs, then walk through what approach C would change for the inspector, sandbox, and existing Groundly features.
</details>

Given the future direction of Groundly, **I would reconsider option C.** Full ports and adapters becomes considerably more attractive once Groundly grows beyond course indexing and agent-assisted studying.

You're potentially building several independent subsystems that share the same application.

- Course ingestion and knowledge management.
- Retrieval and verification.
- Agent execution.
- Learning and assessment.
- Local observability and trace inspection.
- Research and experimentation.
- Programming exercises and isolated code execution.

The architectural question becomes how independently these systems can evolve.

## 1. What option C would fundamentally change

Today, Groundly is primarily organized around technical responsibilities.

```text
CLI / MCP / Web
       ↓
Agents / Ingestion / Retrieval
       ↓
Core / LLM
```

With ports and adapters, we organize around **application capabilities**, with explicit contracts defining how the outside world interacts with them.

```text
           CLI       MCP       Web       Research
            │         │         │           │
            └─────────┴────┬────┴───────────┘
                           │
                    Inbound ports
                           │
              ┌────────────┴────────────┐
              │     Application         │
              │                         │
              │  Index course           │
              │  Search materials       │
              │  Verify questions       │
              │  Execute agent          │
              │  Judge submission       │
              │  Inspect traces         │
              └────────────┬────────────┘
                           │
                    Outbound ports
                           │
       ┌──────────┬────────┼─────────┬──────────┐
       ↓          ↓        ↓         ↓          ↓
    SQLite     Docling    ACP       MLX      Sandbox
```

The important change is **dependency inversion**. Application logic defines what it needs, and implementations satisfy those requirements.

For example, retrieval would define what it expects from a search index. SQLite would implement that contract.

## 2. What could become interchangeable

This is where C starts paying for itself.

| Capability | Port | Current or proposed adapter | Possible alternative |
|---|---|---|---|
| Document reading | `PageReader` | Docling | PyMuPDF, alternative OCR |
| Chunking | `Chunker` | Heading-aware chunking | Experimental strategies |
| Embedding | `Embedder` | BGE-M3 | Research models |
| Reranking | `Reranker` | BGE reranker | Alternative scorers |
| Search storage | `SearchIndex` | SQLite + sqlite-vec | Experimental index |
| Question persistence | `QuestionRepository` | SQLite | In-memory test implementation |
| Agent execution | `AgentDriver` | ACP | Deterministic fixture driver |
| Trace recording | `TraceRecorder` | Local SQLite | In-memory, disabled, OTel SDK |
| Trace inspection | `TraceReader` | Local trace database | Research trace reader |
| Code execution | `CodeSandbox` | Local isolated runtime | MicroVM, external judge |
| Judging | `Judge` | Deterministic test cases | Custom checkers |
| Learning history | `ProgressRepository` | SQLite | Isolated research workspace |

Importantly, we would only implement the adapters we actually need.

The architecture would make future substitutions possible without committing Groundly to supporting all of them today.

---

## 3. How observability changes the equation

I've read the [Phase 2 observability design](docs/superpowers/specs/2026-12-06-02-observability-design.md) and the Phase 2 draft implementation plan.

Your existing direction is particularly compatible with ports and adapters.

### Observability becomes a shared capability

```text
 Ingestion    Retrieval    Agent runs    Sandbox
     │            │            │            │
     └────────────┴─────┬──────┴────────────┘
                        ↓
                  TraceRecorder
                        │
              ┌─────────┴──────────┐
              ↓                    ↓
        SQLite recorder       No-op recorder
              │
          traces.db
              │
          TraceReader
              │
         FastAPI routes
              │
        Svelte inspector
```

I would separate three concerns.

| Component | Responsibility |
|---|---|
| Trace contracts | Trace context, spans, links, attributes and outcomes |
| Recording | Buffering, persistence, retention and failure handling |
| Inspection | Reading, filtering and presenting recorded operations |

This means the Svelte inspector can evolve independently from the instrumentation.

### What this would enable

Imagine inspecting an indexing operation.

```text
Index course                              18.42s
├── Discover materials                     0.04s
├── Check compatibility                    0.02s
├── Extract document                        8.21s
│   ├── Read pages                          6.80s
│   ├── OCR                                 1.02s
│   └── Chunk                               0.39s
├── Embed                                   9.82s
└── Commit                                  0.33s
```

Later, the same inspector could display a programming submission.

```text
Judge submission                           1.84s
├── Prepare environment                    0.31s
├── Compile                                0.42s
├── Execute tests                          1.08s
│   ├── Test 1                        Accepted
│   ├── Test 2                        Accepted
│   └── Test 3                    Wrong answer
└── Record verdict                         0.03s
```

Both use the same trace model, database and inspector.

The inspector needs no knowledge of how Docling works or which sandbox runtime executes a submission.

### One distinction I would enforce

**Groundly's operational records and its telemetry must remain independent.**

| Operational records | Telemetry |
|---|---|
| Accepted questions | Verification duration |
| Student progress | Database latency |
| Submission verdict | Compilation duration |
| Confirmed gate writes | Tool execution spans |
| Authoritative | Best effort |
| Durable | Disposable |

Deleting `traces.db` must never affect a student's progress. A broken recorder must never cause a submission to fail.

The existing Phase 2 design already establishes these guarantees. Ports make them easier to enforce and test.

I would also preserve its OpenTelemetry-compatible representation while keeping the SDK and any collector optional.

---

## 4. How a LeetCode-style sandbox would fit

The sandbox was explicitly removed from the current master specification under decision 33. I'm treating its return as a future architectural consideration.

This is probably the strongest argument for C.

A programming exercise introduces a fundamentally different execution environment. It needs to run untrusted student code under controlled conditions.

I would give it an independent domain.

```text
programming/
├── models.py
├── ports.py
├── exercises.py
├── submissions.py
└── judging.py
```

Its application logic would manage:

- Programming exercises.
- Supported languages.
- Public and hidden test cases.
- Student submissions.
- Execution limits.
- Verdicts and feedback.
- Submission history.

Its infrastructure would own the actual execution environment.

```text
              Submit solution
                     │
                     ↓
              SubmissionService
                     │
                     ↓
                   Judge
                 /       \
                ↓         ↓
          CodeSandbox   TestChecker
                │
                ↓
          Isolated runtime
```

The distinction between `Judge` and `CodeSandbox` matters.

- **The sandbox** executes code under enforced resource and isolation limits.
- **The judge** determines whether the result satisfies the exercise.
- **The application service** coordinates submission history, progress and feedback.

That separation allows you to change the execution technology without rewriting the assessment system.

It also creates a genuine security boundary. Python interfaces alone cannot provide isolation. The eventual runtime needs enforced process, filesystem, network and resource restrictions.

### Integration with existing Groundly capabilities

A programming exercise could reuse:

| Existing capability | Programming application |
|---|---|
| Subject | Course containing exercises |
| Topic tree | Exercise categorization |
| Retrieval | Relevant lecture references |
| Citation verification | Grounding generated exercises |
| Agent execution | Exercise generation and explanations |
| Progress tracking | Solved exercises and attempts |
| Observability | Compilation and execution traces |

I would keep agent execution and student code execution separate. They share some lifecycle concepts, but their permissions, trust models and failure semantics differ substantially.

---

## 5. What the repository could become

I would favor a **modular monolith with hexagonal boundaries inside each major capability**.

```text
groundly/
│
├── knowledge/
│   ├── models.py
│   ├── ports.py
│   ├── subjects.py
│   └── materials.py
│
├── ingestion/
│   ├── models.py
│   ├── ports.py
│   ├── pipeline.py
│   └── chunking.py
│
├── retrieval/
│   ├── models.py
│   ├── ports.py
│   ├── strategy.py
│   └── search.py
│
├── assessment/
│   ├── models.py
│   ├── ports.py
│   ├── topics.py
│   ├── verifier.py
│   └── quiz.py
│
├── execution/
│   ├── models.py
│   ├── ports.py
│   ├── events.py
│   ├── outcomes.py
│   └── runner.py
│
├── observability/
│   ├── models.py
│   ├── ports.py
│   ├── context.py
│   └── inspection.py
│
├── programming/                 # Future
│   ├── models.py
│   ├── ports.py
│   ├── submissions.py
│   └── judging.py
│
├── adapters/
│   ├── sqlite/
│   ├── docling/
│   ├── models/
│   ├── acp/
│   ├── tracing/
│   └── sandbox/                # Future
│
├── cli/
├── mcp/
├── web/
│   ├── routes/
│   ├── schemas/
│   └── dependencies.py
│
└── bootstrap/
    ├── services.py
    └── settings.py
```

This is a conceptual destination. I would avoid creating empty directories or moving everything at once.

### The role of `bootstrap`

One significant change would be introducing an explicit composition root.

Today, classes such as `VectorRetriever`, `IngestionPipeline` and `Runner` can resolve some of their own production dependencies.

With C, the application startup code would decide which implementations are used.

| Environment | Embedder | Storage | Tracing | Agent |
|---|---|---|---|---|
| Production | Shared BGE | SQLite | Local recorder | ACP |
| Unit tests | Fake | In-memory | In-memory | Fake |
| Research | Selected compatible model | Research database | Research recorder | Controlled driver |
| Offline diagnostics | Shared BGE | SQLite | Disabled | Unavailable |

This is particularly useful for your [Phase 3 research workspace](docs/superpowers/specs/2026-12-06-03-research-design.md).

It also makes experiments reproducible because the selected implementations can be explicitly recorded.

## 6. How this affects the web frontend

I would apply the same principles selectively to Svelte, with less ceremony.

```text
web/src/lib/
├── api/
│   ├── client.ts
│   ├── schema.d.ts
│   └── sse.ts
│
├── features/
│   ├── subjects/
│   ├── topics/
│   ├── testing/
│   ├── runs/
│   ├── traces/
│   ├── programming/
│   └── settings/
│
├── components/
│   └── ui/
│
└── shared/
    ├── auth/
    ├── theme/
    └── formatting/
```

Each substantial feature could own its presentation, state, queries and feature-specific components.

For example:

```text
features/traces/
├── TraceInspector.svelte
├── TraceTimeline.svelte
├── SpanDetails.svelte
├── queries.ts
├── timeline.ts
└── types.ts
```

A future programming workspace could have its own editor state, submission lifecycle and results panel without expanding the existing test view or agent run store.

I would retain the existing generated TypeScript client as the HTTP contract. Duplicating every backend interface in handwritten TypeScript would create unnecessary maintenance.

---

## 7. The cost of choosing C

There are genuine disadvantages.

| Concern | B — Dedicated contracts | C — Ports and adapters |
|---|---|---|
| Initial migration | Moderate | High |
| Number of files | Moderate | Higher |
| Dependency injection | Selective | Systematic |
| Domain isolation | Good | Strong |
| Research substitutions | Good | Excellent |
| Independent testing | Good | Excellent |
| New execution environments | Requires some restructuring | Natural extension |
| Navigation overhead | Lower | Higher |
| Risk of overengineering | Low | Considerable |

The biggest risk is spending several weeks moving code around while delivering no additional student functionality.

I would avoid:

- Generic repository frameworks.
- A dependency injection library.
- An internal event bus for ordinary function calls.
- Separate packages for every domain.
- Interfaces for every class.
- Abstract factories wrapping simple constructors.
- Microservices.
- A universal execution engine shared by agents, indexing and sandbox submissions.

Python already provides most of what we need through `Protocol`, dataclasses, ordinary constructors and context managers.

## 8. My revised recommendation

I would choose **C with selective ports**, retaining the single modular monolith.

Apply full dependency inversion where there is a meaningful external dependency, trust boundary, alternative implementation or research requirement.

| Module | Recommended treatment |
|---|---|
| Agent execution | Full ports and adapters |
| Model inference | Full ports and adapters |
| Extraction | Full ports and adapters |
| Retrieval | Full ports and adapters |
| Observability | Full ports and adapters |
| Programming sandbox | Full ports and adapters |
| Persistence | Narrow, capability-specific ports |
| Verification rules | Pure domain logic |
| Quiz logic | Pure domain logic |
| FastAPI | Inbound adapter |
| Svelte | Feature-based organization |
| Configuration | Simple typed configuration |

I would introduce this as **Phase 1.5 — Architectural separation**, before integrating Phase 2 tracing extensively. Otherwise, we'll instrument the existing large implementations and subsequently have to move that instrumentation during restructuring.

---

## The first design decision

There are two reasonable ways to organize the adapters themselves.

**A. Centralized adapters**

```text
groundly/
├── ingestion/
│   └── ports.py
├── retrieval/
│   └── ports.py
└── adapters/
    ├── docling/
    ├── sqlite/
    └── bge/
```

Makes infrastructure dependencies immediately visible and works well when implementations serve multiple domains.

**B. Feature-owned adapters**

```text
groundly/
├── ingestion/
│   ├── ports.py
│   ├── pipeline.py
│   └── adapters/
│       └── docling.py
├── execution/
│   ├── ports.py
│   ├── runner.py
│   └── adapters/
│       └── acp/
└── observability/
    ├── ports.py
    └── adapters/
        └── sqlite.py
```

Keeps each capability largely self-contained and makes it easier to understand or replace an entire subsystem.

**I'd lean toward B, with shared infrastructure for SQLite connections and model lifecycle.** It fits Groundly's relatively independent capabilities and keeps future sandbox and observability code together.

Which organization would you prefer — centralized infrastructure adapters or feature-owned adapters?

*This is an architectural proposal. No files were changed, and sandbox runtime choices remain unevaluated.*

> before choosing A or B, are there any frameworks / libraries that would help our use case?

<details><summary>1 previous message</summary>

> I’ll check Groundly’s installed stack and the current library docs, focusing on what would help with dependency wiring, local tracing, and sandbox isolation before we choose an adapter layout.
</details>

Yes. After looking at Groundly's existing dependencies and the available libraries, I think there are several worth considering **before committing to an architecture layout**.

In particular, there are tools that could enforce architectural boundaries, manage dependency lifecycles, standardize observability and significantly reduce the amount of infrastructure code we maintain ourselves.

I would avoid adopting a single framework that dictates the entire application architecture.

# 1. Recommended technology shortlist

| Library | Purpose | Recommendation |
|---|---|---|
| [Tach](https://docs.gauge.sh/) | Enforce module boundaries and public interfaces | ⭐ Evaluate now |
| [Dishka](https://dishka.readthedocs.io/en/stable/) | Dependency injection and resource lifecycles | ⭐ Evaluate now |
| [OpenTelemetry Python](https://opentelemetry-python.readthedocs.io/) | Distributed tracing and instrumentation | ⭐ Phase 2 |
| [FastAPI](https://fastapi.tiangolo.com/) | Modular HTTP API and dependency injection | Already installed |
| [Pydantic](https://docs.pydantic.dev/) | Validated data contracts | Already installed |
| [Import Linter](https://import-linter.readthedocs.io/) | Architectural dependency enforcement | Already installed |
| [TanStack Virtual](https://tanstack.com/virtual/latest) | Large trace timelines and lists | When needed |
| [Perfetto](https://perfetto.dev/) | Advanced trace visualization | Evaluate against native UI |
| [Wasmtime](https://wasmtime.dev/) | Isolated WebAssembly execution | Future sandbox candidate |
| [Judge0](https://judge0.com/) | Multi-language code execution | Future sandbox candidate |

The first three are particularly relevant to our architectural discussion.

---

# 2. Tach — enforcing modular architecture

**This is probably the most interesting discovery for Groundly.**

[Tach](https://docs.gauge.sh/) is a Python architecture tool that allows modules to declare their dependencies and define public interfaces. It detects imports that bypass those interfaces. [Interface documentation](https://docs.gauge.sh/usage/interfaces/)

Groundly already uses Import Linter, but our current configuration primarily enforces broad layers.

```text
clients
   ↓
agents
   ↓
retrieval | ingestion
   ↓
llm
   ↓
core
```

That still permits considerable coupling inside each layer.

With Tach, we could enforce boundaries such as:

```text
execution/
├── __init__.py       ← Public API
├── contracts.py      ← Public contracts
├── runner.py         ← Internal
├── outcomes.py       ← Internal
└── adapters/
    └── acp/          ← Internal
```

Other modules could consume the public execution API.

```python
from groundly.execution import Runner, RunSelection
```

But CI could reject an import that reaches through the boundary.

```python
from groundly.execution.adapters.acp.client import _AcpClient
```

### Why this matters

Six months after a refactor, someone adding a feature will inevitably discover that importing an internal helper is convenient.

Tach would make that architectural violation visible immediately.

### Tach vs our existing Import Linter

| Capability | Import Linter | Tach |
|---|---|---|
| Dependency layers | Yes | Yes |
| Forbidden imports | Yes | Yes |
| Protected modules | Yes | Yes |
| Explicit module dependencies | Configurable | Central concept |
| Public interface enforcement | Through contracts | First-class feature |
| Runtime dependency | None | None |
| Existing Groundly integration | Yes | No |

Import Linter already provides [protected contracts](https://import-linter.readthedocs.io/en/stable/contract_types/protected/), so we could also strengthen our current configuration without introducing another dependency.

**My recommendation:** Evaluate Tach on the execution module and compare the resulting configuration against an equivalent Import Linter configuration. Keep one architecture enforcement tool.

---

# 3. Dishka — dependency injection and lifecycle management

[Dishka](https://dishka.readthedocs.io/en/stable/) is particularly relevant because Groundly has dependencies with very different lifetimes.

Consider what we already manage.

| Resource | Appropriate lifetime |
|---|---|
| Embedding model | Process |
| Reranker | Process |
| Agent registry | Application |
| Trace recorder | Workspace/application |
| Subject store | Subject operation |
| SQLite connection | Transaction or operation |
| Extraction worker | Indexing session |
| Agent process | Individual run |
| Sandbox environment | Individual submission |

Currently, lifetime management is distributed across shared factories, context managers, lazy initialization and application startup.

Dishka provides scoped dependency containers with synchronous and asynchronous support, along with [FastAPI integration](https://dishka.readthedocs.io/en/stable/integrations/fastapi.html).

### What this could look like

The retrieval service would declare its dependencies.

```python
class RetrievalService:
    def __init__(
        self,
        index: SearchIndex,
        embedder: QueryEmbedder,
        reranker: Reranker,
    ):
        self.index = index
        self.embedder = embedder
        self.reranker = reranker
```

A provider would determine the implementations.

```python
class ModelProvider(Provider):
    scope = Scope.APP

    @provide
    def embedder(self) -> QueryEmbedder:
        return shared_embedder()

    @provide
    def reranker(self) -> Reranker:
        return shared_reranker()
```

Those examples illustrate the proposed wiring.

The service no longer needs to know where the models come from.

### Why it becomes interesting for research

We could compose different environments.

```text
Production
├── BgeM3Embedder
├── BgeReranker
├── SQLiteSearchIndex
└── LocalTraceRecorder

Research
├── ExperimentalEmbedder
├── ExperimentalReranker
├── ResearchSearchIndex
└── ExperimentTraceRecorder

Tests
├── FakeEmbedder
├── FakeReranker
├── InMemorySearchIndex
└── InMemoryTraceRecorder
```

The same application services could operate in all three environments.

### Should we adopt it immediately?

I'm slightly cautious.

Groundly has CLI, MCP, FastAPI, subprocesses, background threads and shared model instances. We need to ensure the container handles these lifetimes cleanly and preserves lazy loading.

A dependency injection framework also introduces an additional layer of indirection when debugging.

| Approach | Complexity | Best use |
|---|---|---|
| Manual constructor injection | Low | Small dependency graphs |
| FastAPI `Depends` | Low | HTTP-specific dependencies |
| Dishka | Medium | Shared application services and multiple lifetimes |

**My recommendation:** Establish constructor injection first and evaluate Dishka for the composition root. Keep domain classes unaware of the container.

That way, we can remove Dishka later without rewriting application logic.

---

# 4. OpenTelemetry — avoid rebuilding tracing infrastructure

I would seriously consider using the official OpenTelemetry SDK for Phase 2.

The current [observability specification](docs/superpowers/specs/2026-12-06-02-observability-design.md) leaves the SDK optional.

OpenTelemetry already provides:

- Trace and span identity.
- Parent-child relationships.
- Span links.
- Context propagation.
- Timing.
- Events and attributes.
- Exporter interfaces.
- Batched processing.

The Python SDK exposes a [SpanExporter interface and BatchSpanProcessor](https://opentelemetry-python.readthedocs.io/en/stable/sdk/trace.export.html) that could support Groundly's local persistence model.

### Proposed architecture

```text
Groundly operations
         │
         ↓
Groundly instrumentation
         │
         ↓
OpenTelemetry API + SDK
         │
         ↓
Local SQLite SpanExporter
         │
         ↓
      traces.db
         │
         ↓
    TraceReader
         │
         ↓
   FastAPI + Svelte
```

No external collector would be required.

No Grafana installation.

No cloud account.

No network dependency.

### What Groundly would still own

| OpenTelemetry | Groundly |
|---|---|
| Span IDs | Operation semantics |
| Trace IDs | Privacy rules |
| Timing | SQLite persistence |
| Context propagation primitives | ACP/MCP correlation rules |
| Span links | Retention and deletion |
| Exporter contract | Local inspector |
| Batch processing | Workspace isolation |

There are some important caveats.

The standard batch exporter primarily processes completed spans. Groundly wants incremental visibility into active operations, including processes that might crash.

We would therefore need to evaluate a custom span processor or complementary start-event recording.

I would also avoid unrestricted automatic instrumentation. OpenTelemetry's Python [automatic instrumentation](https://opentelemetry.io/docs/zero-code/python/) can instrument third-party libraries, and its tracing API supports automatic exception recording. Groundly must prevent course text, prompts, exception details and other private information from reaching the trace database.

**Recommendation:** Use OpenTelemetry primitives behind a small Groundly-owned, privacy-conscious instrumentation interface.

---

# 5. Trace inspector — build or integrate?

There are two options I would seriously consider.

## Option 1 — Native Svelte inspector

Use the existing stack.

- Svelte 5.
- TanStack Query.
- FastAPI.
- SQLite.
- CSS or SVG for timeline bars.
- TanStack Virtual for large traces if needed.

[TanStack Virtual](https://tanstack.com/virtual/latest/docs/introduction) provides headless virtualization with Svelte support.

A native inspector could remain relatively small.

```text
┌──────────────────────────────────────────────────────┐
│ Index course                         18.42s    ✓     │
├──────────────────────────────────────────────────────┤
│                                                      │
│ Extraction     ████████████████                      │
│   Reading      █████████████                         │
│   OCR                       ██                       │
│ Embedding                      ██████████████████    │
│ Storage                                          ██  │
│                                                      │
├──────────────────────────────────────────────────────┤
│ Embedding                                            │
│ 128 chunks · 4 batches · MLX · 9.82 seconds          │
└──────────────────────────────────────────────────────┘
```

This would integrate naturally with the existing student interface.

## Option 2 — Perfetto

[Perfetto](https://perfetto.dev/docs/visualization/embedding-the-ui) supports embedding its trace viewer inside another application and passing trace data programmatically.

It offers a much richer visualization environment for detailed performance analysis.

However, we would need a local integration, format conversion and careful privacy review. Loading a hosted viewer by default would conflict with Groundly's offline experience.

| Requirement | Native Svelte | Perfetto |
|---|---|---|
| Small student-facing inspector | Excellent | More complex |
| Existing Groundly design | Excellent | Separate visual language |
| Detailed performance analysis | Requires development | Strong |
| Offline integration | Straightforward | Requires packaging |
| Domain-specific labels | Straightforward | Requires mapping |
| Research diagnostics | Moderate | Strong |

**I'd build the small Svelte inspector and evaluate Perfetto as a separate research diagnostic tool.**

---

# 6. Code sandbox — existing execution engines

This is where I would be particularly reluctant to build infrastructure ourselves.

## Wasmtime

[Wasmtime](https://docs.wasmtime.dev/security.html) is a WebAssembly runtime designed to execute untrusted code within a sandbox. Its WASI filesystem access follows a capability-based model.

Potential advantages for Groundly:

- Local execution.
- Cross-platform potential.
- Explicit resource access.
- No mandatory external service.
- Suitable for supported WebAssembly compilation targets.

Limitations include language compatibility, compiler distribution and differences between WebAssembly and native execution.

This could be attractive for a deliberately constrained exercise environment.

## Judge0

[Judge0](https://ce.judge0.com/docs) provides an existing HTTP API for sandboxed compilation, execution, resource limits and multi-language submissions.

It aligns closely with the LeetCode-style experience.

However, its self-hosted deployment introduces substantial infrastructure, and its [deployment documentation](https://github.com/judge0/judge0/releases) specifies Linux support constraints.

That matters for Groundly's current macOS, Windows and Linux distribution model.

| Requirement | Wasmtime | Judge0 |
|---|---|---|
| Embedded local execution | Strong | Limited |
| Multi-language support | Depends on toolchains | Strong |
| Simple student installation | Potentially | More difficult |
| Existing judging API | Requires implementation | Yes |
| Offline operation | Possible | Possible when self-hosted |
| Deployment overhead | Lower potential | Higher |

I would leave both behind the same application-owned execution contract until we define the supported programming languages and installation requirements.

Neither should be considered qualified for Groundly's security requirements without a dedicated evaluation.

---

# 7. Libraries I would avoid introducing right now

| Library or pattern | Reason |
|---|---|
| SQLAlchemy ORM | Groundly already has specialized SQLite, FTS and sqlite-vec operations |
| Celery / Redis | Additional infrastructure for a local application |
| Kafka | No current distributed messaging requirement |
| LangChain / LlamaIndex | Groundly already owns its retrieval and verification semantics |
| Full CQRS framework | Unnecessary separation for current workloads |
| Kubernetes | Incompatible with the intended installation experience |
| Generic event bus | Makes existing control flow and failure handling harder to follow |
| Large observability platform | Excessive operational footprint for students |

We can use architectural patterns from these ecosystems without adopting their infrastructure.

# 8. How these tools influence A versus B

The combination of Tach and Dishka makes **feature-owned adapters** particularly interesting.

```text
groundly/
├── execution/
│   ├── __init__.py
│   ├── contracts.py
│   ├── service.py
│   ├── providers.py
│   └── adapters/
│       └── acp/
│
├── ingestion/
│   ├── __init__.py
│   ├── contracts.py
│   ├── pipeline.py
│   ├── providers.py
│   └── adapters/
│       └── docling/
│
├── observability/
│   ├── __init__.py
│   ├── contracts.py
│   ├── providers.py
│   └── adapters/
│       ├── otel.py
│       └── sqlite.py
│
└── bootstrap/
    └── container.py
```

Each feature would own its contracts, application logic and implementations.

- **Tach** enforces which interfaces other modules can import.
- **Dishka** assembles implementations and manages their lifetimes.
- **OpenTelemetry** standardizes instrumentation.
- **FastAPI** exposes application capabilities.
- **Svelte** presents those capabilities.

We would retain control over the architecture while delegating recurring infrastructure problems to maintained libraries.

# 9. My recommendation for Groundly

| Decision | Recommendation |
|---|---|
| Architecture | Modular monolith with selective hexagonal boundaries |
| Interface definition | Python `Protocol` and typed dataclasses |
| Dependency enforcement | Evaluate Tach against Import Linter |
| Dependency injection | Evaluate Dishka against manual composition |
| Validation | Keep Pydantic |
| Persistence | Keep SQLite and existing specialized SQL |
| Observability | OpenTelemetry SDK with local persistence |
| Inspector | Native Svelte |
| Sandbox | Evaluate independently behind a port |

**The two libraries I would investigate before finalizing the repository structure are Tach and Dishka.** They directly affect how we organize modules, expose interfaces and construct dependencies.

My next question is about dependency injection, since it has the greatest influence on the implementation.

Would you prefer Groundly to have **a framework-managed dependency container like Dishka**, where dependencies and lifetimes are declared centrally, or **explicit Python composition**, where we construct services ourselves and can follow every dependency directly through the code?

I lean toward evaluating Dishka with a small, disposable implementation of the retrieval and model lifecycle before committing to it.

*I reviewed the current dependency configuration and official library documentation. No dependencies were installed, and compatibility, startup overhead and memory usage remain unbenchmarked.*

> talking about that CQRS framework, what did you have in mind? maybe it may be useful for the future if the UI will be extended

<details><summary>1 previous message</summary>

> I’ll check which Python CQRS libraries fit Groundly and use the run queue and trace inspector to show what an expanded UI would gain from them.
</details>

I was thinking about the **MediatR-style CQRS frameworks**, particularly [python-cqrs](https://github.com/pypatterns/python-cqrs) and [Mediary](https://pypi.org/project/mediary/).

After considering the extended UI, observability inspector, programming exercises and research workspace, I think CQRS deserves more serious consideration than I initially gave it.

Especially if we combine it with hexagonal architecture.

# 1. What CQRS would bring to Groundly

CQRS stands for **Command Query Responsibility Segregation**.

The idea is to separate operations that change application state from operations that retrieve information.

| Commands — change something | Queries — retrieve something |
|---|---|
| `IndexMaterials` | `GetSubjectOverview` |
| `StartAgentRun` | `GetRunStatus` |
| `CancelAgentRun` | `GetRunHistory` |
| `SubmitQuestions` | `GetQuestionBank` |
| `SubmitAnswers` | `GetLearningProgress` |
| `SubmitCode` | `GetSubmissionHistory` |
| `ClearTraces` | `GetTraceTimeline` |
| `RunExperiment` | `CompareExperimentResults` |

Each operation can have a dedicated handler, input contract and result type.

Crucially, CQRS can use **the same SQLite database for both reads and writes**. Separate databases, event sourcing and message brokers are optional architectural extensions. [Microsoft's CQRS architecture guidance](https://learn.microsoft.com/en-us/azure/architecture/patterns/cqrs)

That makes it compatible with Groundly's local-first architecture.

# 2. How the architecture would look

```text
          Svelte UI       CLI       MCP
              │            │         │
              └────────────┼─────────┘
                           ↓
                     Application API
                           │
                       Mediator
                     /          \
                    ↓            ↓
                Commands       Queries
                    │            │
                    ↓            ↓
              Write handlers  Read handlers
                    │            │
                    ↓            ↓
               Domain logic   Read models
                    │            │
                    └─────┬──────┘
                          ↓
                  SQLite / Adapters
```

The mediator dispatches each operation to its registered handler.

This complements hexagonal architecture:

- **Hexagonal architecture** defines dependency boundaries.
- **CQRS** organizes application operations.
- **Dependency injection** supplies their implementations.
- **OpenTelemetry** observes their execution.

They solve different problems and can coexist.

# 3. A concrete example from our current code

Consider [groundly/web/app.py](groundly/web/app.py#L760).

The current `GET /api/runs` endpoint performs provider discovery, checks availability, obtains runner state and assembles the response.

The start endpoint validates input, prepares the run, manages admission ordering, submits work and translates errors.

As the UI grows, those routes will accumulate more responsibilities.

With CQRS, the route could conceptually become:

```python
@router.post("/runs")
async def start_run(body: StartRunRequest):
    return await mediator.send(
        StartAgentRun(
            subject=body.subject,
            kind=body.kind,
            selection=body.selection,
        )
    )
```

The command is a typed application operation.

```python
@dataclass(frozen=True)
class StartAgentRun:
    subject: str
    kind: RunKind
    selection: RunSelection
```

A dedicated handler coordinates the operation.

```python
class StartAgentRunHandler:
    def __init__(self, runner: AgentRunner):
        self.runner = runner

    async def handle(self, command: StartAgentRun):
        return await self.runner.submit(command)
```

The corresponding query has a different responsibility.

```python
@dataclass(frozen=True)
class GetRunHistory:
    subject: str
    limit: int = 20
```

These are illustrative interfaces. The existing authentication, admission ordering, cancellation and validation guarantees would still need explicit owners.

The important advantage is that the same application operation can be called from multiple interfaces.

```text
FastAPI ────────┐
CLI ────────────┼──→ StartAgentRunHandler
Research UI ────┘
```

# 4. Why CQRS becomes useful as the UI grows

Imagine Groundly eventually has the following pages.

| Page | Information required |
|---|---|
| Dashboard | Subject statistics, recent activity, progress |
| Subject | Materials, topics, mastery, active runs |
| Question bank | Filters, question counts, difficulty |
| Test history | Attempts, grades, trends |
| Agent activity | Queue, running operations, outcomes |
| Trace inspector | Timeline, spans, errors, durations |
| Programming exercises | Difficulty, completion, language |
| Submission history | Verdicts, execution time, memory |
| Research workspace | Experiments, datasets, comparisons |

A conventional service layer might gradually accumulate methods like:

```python
class SubjectService:
    get_subject()
    get_subject_with_progress()
    get_subject_with_materials()
    get_subject_dashboard()
    get_subject_statistics()
    get_subject_history()
    get_subject_activity()
```

CQRS allows those views to have independent read models.

```text
queries/
├── subject_overview.py
├── learning_dashboard.py
├── recent_activity.py
├── mastery_statistics.py
└── material_statistics.py
```

Each query can retrieve exactly the information its consumer needs.

### For example, a future dashboard

```text
┌──────────────────────────────────────────────┐
│ Data Structures                              │
│                                              │
│  24 materials     82 topics     348 questions│
│                                              │
│  Mastery          ███████████░░░░░  68%      │
│                                              │
│  Programming      12 / 25 solved             │
│  Last attempt     8 / 10                     │
│  Active agents    1                          │
│  Last indexed     2 hours ago                │
└──────────────────────────────────────────────┘
```

A `GetSubjectDashboard` query could aggregate the relevant read-only information.

It wouldn't need to instantiate an embedding model, construct an ACP driver or execute the validation logic used to submit questions.

That separation is valuable for both frontend development and performance.

# 5. CQRS and OpenTelemetry together

This is one of the strongest arguments for a mediator framework.

Many mediator libraries support middleware around handler execution.

```text
Incoming command or query
           │
           ↓
    Authorization checks
           │
           ↓
        Validation
           │
           ↓
     Trace middleware
           │
           ↓
         Handler
           │
           ↓
      Typed result
```

Every registered operation could automatically receive an application-level span.

```text
StartAgentRun
├── ValidateSelection
├── ResolveAgent
├── CheckSubject
└── EnqueueRun

ExecuteAgentRun
├── LaunchACP
├── InitializeSession
├── ExecuteTool
│   └── SearchMaterials
│       ├── EmbedQuery
│       ├── DenseSearch
│       ├── SparseSearch
│       └── Rerank
└── SettleRun
```

The mediator provides a consistent instrumentation point. Internal operations still need their own spans, and queued execution needs explicit context propagation.

We could also capture metrics such as:

- Command execution duration.
- Query latency.
- Handler failure categories.
- Number of operations per feature.
- Queue waiting time.

The middleware would record approved structural metadata only. Command payloads can contain student answers, course materials and source code, so generic request logging would be inappropriate.

# 6. CQRS and real-time UI updates

CQRS becomes even more interesting when combined with **domain events**.

Groundly already has an early form of this through run events, SSE and TanStack Query invalidation.

For instance, [run.svelte.ts](web/src/lib/run.svelte.ts#L102) explicitly invalidates subject queries after a run finishes.

We could eventually have a more consistent model.

```text
SubmitQuestions
       │
       ↓
Verify and commit questions
       │
       ↓
QuestionsAccepted
       │
       ├──→ Notify connected UI
       ├──→ Refresh relevant summaries
       └──→ Record operational observation
```

Possible events include:

| Event | Potential consumers |
|---|---|
| `MaterialsIndexed` | Subject page, dashboard |
| `TopicTreeCreated` | Topic tree, dashboard |
| `QuestionsAccepted` | Question bank, topic progress |
| `AttemptCompleted` | History, mastery |
| `AgentRunSettled` | Activity panel, run queue |
| `SubmissionJudged` | Programming editor, submission history |
| `ExperimentCompleted` | Research workspace |

The frontend could receive small SSE notifications and invalidate the relevant TanStack Query keys.

```text
Backend event
      ↓
SSE notification
      ↓
TanStack Query invalidation
      ↓
Updated UI
```

The authoritative state would remain in Groundly's stores. Reconnecting clients would retrieve current state even when notifications were missed.

I would keep existing live token streaming separate from these higher-level notifications.

---

# 7. Which Python CQRS frameworks are worth examining?

## A. python-cqrs

[GitHub](https://github.com/pypatterns/python-cqrs) · [Documentation](https://mkdocs.python-cqrs.dev/latest/)

This is the most comprehensive candidate I found.

It supports:

- Command and query handlers.
- Request mediators.
- Event mediators.
- Streaming mediators.
- Middleware.
- Dependency injection integration, including Dishka.
- Event persistence and outbox patterns.
- Saga orchestration.

The framework can be used with dataclasses and without requiring SQLAlchemy.

**Advantages for Groundly**

- Covers much of the potential future architecture.
- Integrates with dependency injection.
- Supports independently testable handlers.
- Provides infrastructure for more complex workflows.

**Disadvantages**

- Considerable functionality we may never need.
- Greater framework coupling.
- More concepts for contributors to understand.

I would evaluate only its request mediator, event mediator and middleware initially.

## B. Mediary

[PyPI](https://pypi.org/project/mediary/)

This is closer to what I originally had in mind when referring to a MediatR-style framework.

Its documented features include:

- Typed requests and responses.
- Handler discovery.
- Pipeline behaviors.
- Notifications.
- FastAPI and Dishka integrations.
- Optional OpenTelemetry tracing.
- Testing helpers.

It looks particularly aligned with Groundly's existing stack.

The main concern is its relative youth. I would investigate maintenance, implementation quality and compatibility before adopting it as foundational infrastructure.

Its automatic package discovery would also deserve scrutiny because Groundly deliberately avoids importing heavy model implementations during startup.

## C. Diator

[PyPI](https://pypi.org/project/diator/)

Another Python implementation of the mediator and CQRS patterns.

It is worth including in a technical comparison, although I would prioritize the other two for our specific requirements.

## D. Framework-free CQRS

We can also adopt the pattern using ordinary Python classes and functions.

```python
class GetSubjectOverview:
    def __init__(self, store: SubjectReader):
        self.store = store

    def execute(self, subject: str) -> SubjectOverview:
        return self.store.overview(subject)
```

And call it directly.

```python
overview = get_subject_overview.execute(subject)
```

We would still benefit from separate read models, write handlers and explicit contracts.

The main functionality we would give up is standardized dispatch, handler registration and middleware pipelines.

### Comparison

| Capability | python-cqrs | Mediary | Framework-free |
|---|---|---|---|
| Command/query separation | Yes | Yes | Yes |
| Typed handlers | Yes | Yes | Yes |
| Central mediator | Built in | Built in | Optional |
| Middleware pipelines | Built in | Built in | Manual |
| Domain notifications | Yes | Yes | Manual |
| Dishka integration | Yes | Yes | Direct |
| OpenTelemetry integration | Middleware | Optional integration | Manual |
| Streaming mediator | Yes | Needs evaluation | Manual |
| Outbox and sagas | Yes | Needs evaluation | Manual |
| Framework coupling | Higher | Moderate | Minimal |
| Implementation transparency | Moderate | Moderate | High |

---

# 8. What Groundly could look like with CQRS and hexagonal architecture

I would organize it by feature.

```text
groundly/
├── execution/
│   ├── contracts.py
│   ├── events.py
│   ├── runner.py
│   ├── commands/
│   │   ├── start_run.py
│   │   ├── cancel_run.py
│   │   └── remove_queued_run.py
│   ├── queries/
│   │   ├── get_run_status.py
│   │   └── list_providers.py
│   └── adapters/
│       └── acp/
│
├── assessment/
│   ├── commands/
│   │   ├── submit_questions.py
│   │   ├── submit_answers.py
│   │   └── record_grades.py
│   ├── queries/
│   │   ├── get_mastery.py
│   │   └── get_attempt_history.py
│   └── adapters/
│
├── observability/
│   ├── commands/
│   │   └── clear_traces.py
│   ├── queries/
│   │   ├── list_traces.py
│   │   └── get_timeline.py
│   └── adapters/
│       ├── sqlite.py
│       └── otel.py
│
├── programming/
│   ├── commands/
│   │   ├── run_code.py
│   │   └── submit_solution.py
│   ├── queries/
│   │   ├── get_exercise.py
│   │   └── list_submissions.py
│   └── adapters/
│       └── sandbox/
│
├── bootstrap/
│   ├── providers.py
│   ├── mediator.py
│   └── middleware.py
│
├── web/
├── cli/
└── mcp/
```

For smaller features, a single `commands.py` and `queries.py` would be sufficient. I would avoid requiring one file per operation.

# 9. What I would deliberately avoid

CQRS often gets bundled with several other architectural patterns. We should evaluate them independently.

| Pattern | Groundly |
|---|---|
| Command/query separation | **Yes** |
| Dedicated read models | **Yes** |
| Typed application handlers | **Yes** |
| In-process mediator | **Evaluate** |
| Cross-cutting middleware | **Yes, where useful** |
| Domain events | **Selective** |
| Materialized read projections | Only when measured performance warrants them |
| Separate read/write databases | No |
| Event sourcing | No |
| Distributed message broker | No |
| Distributed sagas | No |
| Microservices | No |

In particular, I would avoid turning `traces.db` into an event-sourcing database. Operational history, authoritative learning records and disposable telemetry have different consistency and retention requirements.

# 10. My revised architectural recommendation

Given the direction you're taking Groundly, I would now seriously consider this combination.

| Architectural concern | Proposed solution |
|---|---|
| Overall structure | Modular monolith |
| Module organization | Feature-oriented |
| Dependency boundaries | Hexagonal architecture |
| Application operations | Lightweight CQRS |
| Application dispatch | Mediary or python-cqrs, subject to evaluation |
| Dependency injection | Dishka or explicit composition |
| Architecture enforcement | Tach or Import Linter |
| Persistence | SQLite |
| Observability | OpenTelemetry with local exporter |
| HTTP | FastAPI |
| Frontend | Svelte + TanStack Query |
| Real-time updates | SSE |
| Future sandbox | Dedicated isolated execution adapter |

This could give Groundly substantial room to grow while retaining a single local installation.

**The decision I would make next is how extensively we want to apply CQRS.**

- **A — Web-focused CQRS.** Dedicated commands and queries for operations exposed through the UI. Internal ingestion, retrieval and agent services continue using direct calls.
- **B — Application-wide CQRS.** CLI, MCP, web and research clients all dispatch shared application commands and queries. Internal domain algorithms remain ordinary Python calls.
- **C — Full event-driven CQRS.** Application-wide dispatch, event handlers, persistent projections and asynchronous coordination.

**I'd choose B.** It would give every Groundly interface access to the same application operations and provide a consistent place for observability, without introducing distributed infrastructure.

Would you want the CLI, MCP and web interface to share this same command/query layer from the beginning?

*The framework comparison is documentation-based. I haven't installed or benchmarked the candidates, and their interaction with Groundly's threading, lazy model loading and subprocess lifecycle still needs verification.*

> lets discuss all of our hosts (MCP, CLI, UI), all of our primary modules (ACP bridges, RAG pipeline, OCR, eventual code sandbox, observability, storage). lets analyze in depth potential architectural patterns, pros and cons, and what would fit our use case going forward with this project. the goal is eventual extension for multiple types of OCR, testing classic RAG (RRF vs hybrid vs etc) vs Memory as a Model paper (MeMo), code sandbox and other types of tests for the students that use it. lets take it slowly, analyzing each way of bundling our app with the minimal friction going into the future

<details><summary>1 previous message</summary>

> I’ll start with how Groundly is packaged and what actually runs for CLI, MCP, and UI users. I’ll also check the MeMo paper so we can distinguish an experiment that swaps a retrieval stage from one that changes how a course is represented.
</details>

I think we should take a step back from choosing individual frameworks and look at **what Groundly is becoming as a platform**.

The original architecture was designed around indexing courses, serving knowledge through MCP and verifying generated questions. We're now considering a system that supports multiple knowledge representations, execution environments, assessment methods and research experiments.

That changes which architectural decisions will be expensive to reverse.

I'd like us to approach this as a series of architecture discussions, making one significant decision at a time.

# Our architectural discussion roadmap

| # | Discussion | Questions we'll resolve |
|---|---|---|
| **1** | **Application packaging and deployment** | Monolith, modular monolith, workspaces, plugins or services? |
| 2 | Hosts and entry points | How should CLI, MCP and UI share application functionality? |
| 3 | Internal application architecture | Hexagonal, Clean Architecture, vertical slices, CQRS or a combination? |
| 4 | Dependency management | Explicit composition, Dishka, registries and module isolation |
| 5 | Agent execution | ACP bridges, host discovery, capabilities, orchestration |
| 6 | Ingestion and OCR | Multiple readers, interchangeable OCR engines, chunking, caching |
| 7 | Knowledge representation | Classic RAG, MeMo, alternative memory systems |
| 8 | Retrieval | Dense, sparse, BM25, hybrid search, RRF, reranking |
| 9 | Assessment | Multiple-choice, open-ended, programming and future question types |
| 10 | Code execution | Sandbox isolation, language runtimes, judging |
| 11 | Persistence | SQLite, repositories, migrations, interchange, research artifacts |
| 12 | Observability | OpenTelemetry, local storage, inspector, evaluation |
| 13 | Frontend architecture | Feature organization, state, API contracts, extensibility |
| 14 | Research and experimentation | Reproducibility, comparisons, benchmarks and isolation |

We'll use each decision to inform the next one. We don't need to settle all of these today.

---

# First, what are we actually designing?

I went through our current architecture and the MeMo paper you mentioned.

I see four distinct areas of functionality emerging.

## A. Knowledge systems

Everything concerned with transforming course materials into usable knowledge.

- Document extraction.
- OCR and document understanding.
- Normalization and chunking.
- Embeddings.
- Search and retrieval.
- Learned memory.
- Citation resolution.
- Knowledge verification.

## B. Learning and assessment

Everything concerned with the student's experience.

- Subjects and topics.
- Question generation.
- Multiple-choice assessments.
- Open-ended assessments.
- Programming exercises.
- Grading.
- Mastery.
- Learning history.

## C. Execution and integrations

Everything concerned with running external or computationally expensive operations.

- ACP agent adapters.
- MCP tools.
- Extraction workers.
- Local model inference.
- Code sandboxes.
- Background operations.

## D. Research and observability

Everything concerned with understanding how Groundly behaves and comparing alternative implementations.

- OpenTelemetry traces.
- Local trace inspection.
- Benchmarking.
- Experiment profiles.
- Dataset management.
- Evaluation metrics.

These areas have different requirements, but they should remain usable together.

## An important finding about MeMo

I read [MeMo: Memory as a Model](https://arxiv.org/abs/2605.15156), including its training and inference methodology.

MeMo introduces a much larger architectural change than switching retrieval strategies.

| Aspect | Classic Groundly RAG | MeMo |
|---|---|---|
| Knowledge representation | Chunks and search indexes | Trained memory model |
| Preparation | Extraction and embedding | Dataset generation and training |
| Knowledge lookup | Search over indexed content | Memory model inference |
| Adding documents | Incremental indexing | Training or model integration |
| Source attribution | Direct chunk references | Requires additional grounding work |
| Persistent artifacts | SQLite and vectors | Model weights and training artifacts |
| Computational requirements | Primarily inference | Training and inference |

The [paper's methodology](https://arxiv.org/html/2605.15156v1) uses a generator model to construct a training dataset and trains a dedicated memory model from that dataset.

This also raises a question about our existing no-LLM rule, decision 37. We could evaluate MeMo inside a separate research environment while preserving that invariant for the student application.

There is another useful distinction for our future experiments. Hybrid search describes combining retrieval channels, while RRF is one way of combining their ranked results. We should be able to vary these independently.

```text
Knowledge representation
├── Indexed knowledge
│   ├── Retrieval channels
│   │   ├── Dense
│   │   ├── Sparse
│   │   └── BM25
│   ├── Fusion
│   │   ├── RRF
│   │   └── Weighted fusion
│   └── Reranking
│       ├── Disabled
│       └── Cross-encoder
│
└── Learned knowledge
    └── MeMo
```

This is why I would avoid designing Groundly's highest-level knowledge abstraction around `VectorRetriever` or even embeddings.

We'll return to that in detail later.

---

# Discussion 1 — How should we bundle Groundly?

This is the first decision because it affects almost everything else.

There are actually **four independent architectural dimensions** that are easy to conflate.

| Dimension | Determines |
|---|---|
| Distribution | What the student installs |
| Package organization | How developers organize and depend on code |
| Process architecture | What runs together and what runs separately |
| Workspace organization | What data and configuration are isolated |

We could have one installation, ten internal modules, several subprocesses and multiple independent workspaces.

These decisions don't have to move together.

## Where Groundly stands today

Currently, we distribute one Python package.

```bash
uv tool install groundly
```

That package supports several entry points.

```text
groundly index
groundly search
groundly mcp
groundly start
groundly serve
groundly export
groundly backup
```

We already have a more sophisticated runtime architecture than a traditional single-process monolith.

```text
Student machine
│
├── Groundly CLI
│   └── Extraction subprocess
│
├── Groundly Start
│   ├── FastAPI
│   ├── Svelte application
│   ├── Shared local models
│   └── Agent runner
│       └── External ACP host
│           └── Scoped MCP process
│
└── Independent MCP hosts
    └── Groundly MCP
        └── Optional forwarding to Start
```

The existing warm forwarding implementation in [forward.py](groundly/mcp/forward.py) already allows multiple MCP sessions to reuse loaded models while retaining standalone operation.

That's a useful property worth preserving.

Now let's examine the alternatives.

---

# Option 1 — Single package, conventional monolith

Essentially our current distribution model with limited additional internal structure.

```text
groundly/
├── cli/
├── mcp/
├── web/
├── core/
├── agents/
├── ingestion/
├── retrieval/
└── llm/
```

### Advantages

- Simplest installation.
- Single dependency resolution.
- Single release version.
- Straightforward debugging.
- Easy cross-module refactoring.
- Minimal development tooling.

### Disadvantages

- Dependencies accumulate in the same environment.
- Optional features can increase installation size dramatically.
- Internal implementation details become easy to import.
- Experimental dependencies can interfere with production.
- Adding MeMo training dependencies could destabilize existing ML dependencies.

### Groundly fit

Good for the original product. Increasingly limiting as we introduce substantially different computational requirements.

I would move away from this organizational model.

---

# Option 2 — Single-distribution modular monolith

One installation with independently organized capabilities.

```text
groundly/
├── knowledge/
├── ingestion/
├── retrieval/
├── assessment/
├── execution/
├── programming/
├── observability/
├── infrastructure/
├── cli/
├── mcp/
└── web/
```

Each module owns its contracts, application logic and implementation details.

Architectural tests enforce which modules can depend on one another.

The student still runs:

```bash
uv tool install groundly
```

### Advantages

- Preserves the student installation experience.
- One release and compatibility version.
- Allows hexagonal architecture and CQRS.
- Supports independent module testing.
- Relatively straightforward migration from our current branch.
- No network communication required between ordinary modules.

### Disadvantages

- Python packages still share the same dependency environment.
- Conflicting versions of ML libraries remain a problem.
- An installed dependency can affect the entire application.
- Boundaries depend on enforcement and development discipline.

### Groundly fit

Excellent for the main application.

However, I don't think this alone resolves our long-term research dependency problem.

---

# Option 3 — Modular monolith with optional dependencies

Extend option 2 by making additional capabilities installable.

For example, the following would be hypothetical future installation choices.

```bash
uv tool install groundly
```

```bash
uv tool install 'groundly[ocr-extra]'
```

```bash
uv tool install 'groundly[programming]'
```

```bash
uv tool install 'groundly[research]'
```

The repository could declare additional dependencies through `pyproject.toml`.

| Installation | Included capabilities |
|---|---|
| `groundly` | Current student application |
| `groundly[ocr-extra]` | Alternative extraction engines |
| `groundly[programming]` | Programming exercise integrations |
| `groundly[research]` | Experiment and evaluation tooling |
| `groundly[observability]` | Optional advanced diagnostics |

I'd keep the basic local trace inspector in the default installation, consistent with the Phase 2 design.

### Advantages

- Students install only the capabilities they need.
- Researchers can install additional functionality.
- One codebase and version.
- Low packaging overhead.
- Good integration with Python tooling.

### Disadvantages

- Optional dependencies still have to coexist when installed together.
- More installation combinations to test.
- Missing capabilities require clear UI handling.
- Dependency resolution can become difficult for competing ML stacks.

### Groundly fit

Very good for compatible optional functionality.

For example, an alternative PDF reader with a small independent dependency is an excellent candidate.

A MeMo training environment with incompatible versions of PyTorch or Transformers is a poor candidate.

---

# Option 4 — Monorepo with multiple Python packages

Groundly could become a repository containing multiple distributions managed through a workspace.

```text
groundly/
├── pyproject.toml
├── uv.lock
│
├── packages/
│   ├── groundly-core/
│   ├── groundly-ingestion/
│   ├── groundly-retrieval/
│   ├── groundly-assessment/
│   ├── groundly-execution/
│   ├── groundly-observability/
│   ├── groundly-programming/
│   └── groundly-research/
│
├── apps/
│   ├── groundly/
│   └── web/
│
└── tests/
```

The student-facing package could still be `groundly`, with dependencies on the internal packages.

### Advantages

- Explicit package-level dependencies.
- Packages can expose carefully defined public APIs.
- Easier to reuse functionality outside Groundly.
- Independent packaging is possible.
- Clear separation for contributors.

### Disadvantages

- More packaging configuration.
- More complex releases.
- Additional version compatibility concerns.
- More elaborate CI.
- A normal shared uv workspace still has a shared dependency resolution, so package separation alone doesn't provide independent ML environments.

That last point is important. Our existing [Phase 1 specification](docs/superpowers/specs/2026-12-06-01-architecture-design.md) already considered this trade-off.

### Groundly fit

Potentially useful if we eventually want to publish a standalone retrieval library, OCR library or research SDK.

I don't currently see a compelling reason to package every internal capability independently.

---

# Option 5 — Core application with installable plugins

Groundly could expose extension contracts that other packages implement.

```text
groundly
├── Built-in capabilities
│   ├── Docling
│   ├── BGE-M3
│   ├── ACP
│   └── SQLite
│
└── Extensions
    ├── groundly-ocr-alternative
    ├── groundly-memory-memo
    ├── groundly-sandbox-wasm
    └── groundly-research
```

A capability registry would identify supported implementations.

Potentially, we could support extensions for:

- OCR engines.
- Chunking strategies.
- Embedding models.
- Rerankers.
- Knowledge systems.
- Exercise types.
- Sandbox runtimes.
- Agent adapters.

### Advantages

- Excellent extensibility.
- Suitable for external contributors and researchers.
- Optional features can evolve independently.
- Encourages stable contracts.

### Disadvantages

- Plugin API versioning becomes a long-term commitment.
- Plugins execute code with application privileges unless separately isolated.
- Automatic discovery complicates security and reproducibility.
- In-process plugins still share dependencies.
- Imported course bundles must never be able to select or install executable extensions.

### Groundly fit

I like **explicitly registered implementations** for Groundly.

I would be much more cautious about automatic third-party plugin discovery. That would also require revisiting our current security and architecture decisions.

We can obtain most of the extensibility benefits through an internal registry.

---

# Option 6 — Modular monolith with isolated workers

This is the option I find most compelling for Groundly's future.

We keep one primary student application with independently executable environments for capabilities that need them.

```text
Groundly application
│
├── CLI
├── MCP
├── Web
├── Application services
├── Assessment
├── Storage
├── Observability
│
├── Extraction worker
│   ├── Docling
│   └── Alternative OCR
│
├── Research worker
│   ├── Experimental retrieval
│   └── MeMo training/inference
│
└── Sandbox adapter
    └── Isolated execution runtime
```

The application interacts with those workers through defined contracts.

A worker can have its own Python environment, dependencies and lifetime when necessary.

### Why this matters for us

Imagine a future dependency conflict.

| Component | Hypothetical requirement |
|---|---|
| Groundly production | Existing pinned Transformers version |
| Alternative OCR | Different Transformers version |
| MeMo training | Specific PyTorch and accelerator stack |
| Code sandbox | Native compiler and isolated runtime |
| Research evaluation | Additional scientific libraries |

We could isolate the incompatible workloads instead of forcing all dependencies into one environment.

There are several independent reasons to introduce process boundaries.

| Reason | Groundly example |
|---|---|
| Dependency isolation | Experimental OCR |
| Memory reclamation | Document extraction |
| Crash isolation | Native document processing |
| Computational isolation | MeMo training |
| Security isolation | Student code execution |
| Independent cancellation | Long-running research operations |

A normal subprocess provides process separation, but it does not provide a sufficient security sandbox for untrusted student code.

### Advantages

- Preserves the simple default installation.
- Allows incompatible dependencies.
- Supports expensive experimental workloads.
- Builds on our existing extraction worker.
- Can support offline operation.
- Allows different failure and resource-management strategies.

### Disadvantages

- Requires versioned communication contracts.
- Worker installation and discovery become application concerns.
- More complex cancellation and error handling.
- Trace context must cross process boundaries.
- Data serialization and model loading can introduce overhead.

### Groundly fit

Excellent, provided we introduce workers selectively.

Simple operations such as calculating mastery or reading a question bank should remain ordinary Python calls.

---

# Option 7 — Independent local services

At the other extreme, Groundly could run separate services.

```text
Groundly UI
     │
     ↓
API Gateway
     │
     ├── Knowledge service
     ├── Retrieval service
     ├── OCR service
     ├── Assessment service
     ├── Agent service
     ├── Sandbox service
     └── Observability service
```

These might communicate through HTTP, gRPC or another transport.

### Advantages

- Independent deployment.
- Strong dependency isolation when deployed separately.
- Independent scaling.
- Potential future remote execution.
- Different implementation languages.

### Disadvantages

- Service discovery and lifecycle management.
- Additional memory overhead.
- More local ports and authentication requirements.
- Distributed failure handling.
- More complicated installation.
- Difficult offline troubleshooting.
- Significant additional infrastructure.

### Groundly fit

Poor for the current student-facing application.

A separately managed sandbox runtime or dedicated research machine might eventually justify this approach for an individual capability.

I would avoid making it the default architecture.

---

# Comparing all seven approaches

| Architecture | Installation simplicity | Extensibility | Dependency isolation | Development overhead |
|---|---|---|---|---|
| Conventional monolith | Excellent | Low | Low | Low |
| Modular monolith | Excellent | High | Low | Low |
| Optional dependencies | Very good | High | Low | Low–medium |
| Multi-package workspace | Good | High | Low by default | Medium |
| Plugin architecture | Good | Very high | Low in-process | High |
| **Modular + isolated workers** | **Very good** | **Very high** | **High where needed** | **Medium** |
| Independent services | Low | Very high | High | Very high |

# My preliminary recommendation

I would combine **options 2, 3 and 6**, with explicit implementation registries from option 5.

That would mean:

- One primary Groundly distribution.
- Internally enforced feature modules.
- Optional dependencies for compatible extensions.
- Independently provisioned workers for conflicting computational stacks.
- A genuine sandbox boundary for untrusted code.
- Separate student and research workspaces.
- No mandatory infrastructure services.

For the existing and future modules, my preliminary placement would be:

| Capability | Default execution location |
|---|---|
| CLI | Main application |
| MCP | Existing standalone or forwarded process |
| Web UI | Existing FastAPI application |
| ACP orchestration | Main application |
| ACP hosts | External processes |
| Classic retrieval | Main application |
| Shared embedding and reranking | Existing lazy model infrastructure |
| Document extraction | Existing warm worker |
| Alternative OCR | Worker, separate environment when required |
| MeMo training | Independent research environment |
| MeMo inference | Research worker initially |
| Assessment logic | Main application |
| Code judging | Main application |
| Student code | Isolated sandbox runtime |
| Trace recording | Local instrumentation and bounded persistence |
| Trace inspector | Main application |
| Storage | Local SQLite databases |

This gives us a direction without prematurely committing to a specific DI framework, CQRS library, communication protocol or directory layout.

---

# Our first architectural decision

Before moving on to MCP, CLI and UI architecture, I want to understand how you envision the product being delivered to students compared with its use for your own research.

**What should a student's installation experience look like when Groundly eventually supports all these capabilities?**

Would you want students to have access to alternative OCR, MeMo and programming environments directly from their ordinary Groundly installation, with additional capabilities installed on demand, or do you envision a more distinct separation between the student product and the research platform?

Your answer will influence where we draw package boundaries, how we manage dependencies and how much extension infrastructure is justified.

*This remains an architectural exploration. I haven't changed the repository or validated the runtime costs of the proposed worker arrangements.*

> i want studens to have access to the alternative environments directly, no separation yet

That changes the direction quite significantly. We're designing **one extensible student application**, where alternative implementations are first-class capabilities available to everyone.

A student could eventually:

- Choose an OCR engine when indexing a course.
- Compare retrieval strategies.
- Select a different knowledge representation.
- Install support for programming exercises.
- Inspect the execution trace of an operation.
- Experiment with different models and agent providers.

Research becomes a way of using Groundly's capabilities, potentially with additional evaluation tools.

# 1. Revised direction — one application, multiple capabilities

I would preserve one installation.

```bash
uv tool install groundly
```

Additional capabilities could be managed directly through Groundly.

For example, these are hypothetical future commands:

```bash
groundly models list
groundly models install bge-m3

groundly readers list
groundly readers install alternative-ocr

groundly environments list
groundly environments install memo
groundly environments install programming
```

The same operations would be available through the UI.

Underneath, Groundly could manage independent environments when required. Students wouldn't need to understand Python dependency resolution or manually maintain virtual environments.

## 2. Separate the user experience from the execution environment

This distinction becomes important.

| Capability | Available in the same UI | Shares Python environment |
|---|---|---|
| Default OCR | Yes | Currently yes |
| Alternative OCR | Yes | When compatible |
| Classic RAG | Yes | Yes |
| MeMo | Yes | Potentially separate |
| ACP agents | Yes | External executables |
| Programming exercises | Yes | Isolated runtime |
| Observability | Yes | Yes |
| Experiment comparison | Yes | Yes, for orchestration |

**One application doesn't require one runtime.**

We can preserve a consistent experience while using process and dependency isolation internally.

# 3. A capability registry becomes important

We already have the beginnings of this architecture through our ACP provider registry and reader registration.

I would explore extending this concept across the application.

```text
Groundly
│
├── Document readers
│   ├── Docling
│   ├── Alternative OCR
│   └── Native PDF
│
├── Knowledge systems
│   ├── Classic RAG
│   └── MeMo
│
├── Retrieval strategies
│   ├── Dense
│   ├── Sparse
│   ├── BM25
│   └── Hybrid
│
├── Agent providers
│   ├── Claude
│   ├── Codex
│   └── Other qualified ACP providers
│
├── Assessment types
│   ├── Single choice
│   ├── Multiple choice
│   ├── Open-ended
│   └── Programming
│
└── Execution runtimes
    ├── Python
    ├── C++
    └── Other supported languages
```

Each implementation would describe its own requirements and capabilities.

| Property | Example |
|---|---|
| Identifier | `memo` |
| Display name | MeMo |
| Version | Implementation revision |
| Availability | Installed, unavailable, incompatible |
| Requirements | Runtime, dependencies, hardware |
| Configuration | Supported typed settings |
| Storage requirements | Estimated disk consumption |
| Compatibility | Existing subject representation |
| Execution mode | In-process or worker |

We should have separate typed registries for different capability families. A document reader and a code sandbox have fundamentally different contracts.

# 4. The next architectural challenge is the subject itself

Currently, a Groundly subject essentially owns one indexed representation of its materials.

Once students can experiment directly, that assumption deserves reconsideration.

Imagine a student studying Data Structures who wants to compare:

- Docling with another OCR engine.
- Dense retrieval with hybrid retrieval.
- RRF with weighted fusion.
- Classic RAG with MeMo.

There are three ways we could support this.

### A. One active configuration per subject

```text
Data Structures
├── Materials
├── Current index
├── Questions
└── Progress
```

Changing incompatible settings requires rebuilding the index.

**Advantages**
- Simplest implementation.
- Lowest storage requirements.
- Easy to explain.

**Disadvantages**
- Expensive experimentation.
- Difficult comparisons.
- Rebuilding can invalidate citations and dependencies.

### B. Multiple knowledge representations per subject

```text
Data Structures
├── Materials
├── Representations
│   ├── Docling + BGE-M3
│   ├── Alternative OCR + BGE-M3
│   └── MeMo
├── Questions
└── Progress
```

Students can switch between previously prepared representations.

**Advantages**
- Natural experimentation.
- Preserves previous indexing work.
- Enables comparisons.
- Supports fundamentally different knowledge systems.

**Disadvantages**
- Additional storage.
- More complicated citation identity.
- Questions and topics need representation provenance.
- More complex backup and sharing semantics.

### C. Reusable, versioned processing artifacts

```text
Data Structures
├── Source materials
│
├── Extractions
│   ├── Docling
│   └── Alternative OCR
│
├── Chunk sets
│   ├── Heading-aware
│   └── Fixed-size
│
├── Knowledge representations
│   ├── BGE-M3 index
│   └── MeMo model
│
├── Retrieval profiles
│   ├── Hybrid + RRF
│   ├── Dense only
│   └── Hybrid + reranking
│
├── Questions
└── Progress
```

Each stage produces an identifiable artifact that downstream stages can reuse.

For instance:

| Student changes | Work required |
|---|---|
| Top K | Query again |
| RRF parameters | Repeat fusion and downstream stages |
| Reranker | Repeat reranking if candidates are retained |
| Embedding model | Re-embed compatible chunks |
| Chunking strategy | Re-chunk and re-embed |
| OCR engine | Re-extract and rebuild dependent artifacts |
| Knowledge system | Build its required representation |

This is the most flexible architecture and has the greatest implementation cost.

It also moves beyond the existing Phase 1 decision to keep one index per subject, which we would need to revisit explicitly.

# 5. What this means for our packaging decision

I think we can tentatively establish these principles.

| Decision | Direction |
|---|---|
| Student application | One |
| Research application | No separate product for now |
| Distribution | Single primary installation |
| Additional capabilities | Available directly to students |
| Dependency isolation | Internal implementation detail |
| Computational workers | Introduced where justified |
| Extension discovery | Explicit trusted registrations |
| Configuration | Shared between CLI and UI |
| Existing student data | Preserved across experimentation |

There can still be dedicated benchmarking commands and advanced inspection tools. They would operate within the same product.

---

## My next question

When a student changes their OCR engine, embedding model or knowledge system, **do you want them to be able to switch back and forth between previously built representations without recomputing them?**

I'm leaning towards **B as the initial implementation, designed to evolve towards C**.

That decision will shape our storage architecture, ingestion contracts, interface boundaries and how much complexity we actually need from the beginning.

*No repository changes made. Multiple representations and student-accessible MeMo remain proposed extensions requiring a revision of existing architecture decisions.*

> lets go with B for now

Agreed. **B — multiple knowledge representations per subject**, within a single student-facing application.

We'll keep the possibility of reusable intermediate processing artifacts open for later, without designing that infrastructure prematurely.

## Decision 1 — Application and subject organization

```text
Groundly
└── Data Structures
    ├── Materials
    │   ├── Lecture 01.pdf
    │   └── Lecture 02.pdf
    │
    ├── Knowledge representations
    │   ├── Default RAG
    │   │   └── Docling + BGE-M3
    │   ├── Alternative RAG
    │   │   └── Alternative OCR + BGE-M3
    │   └── MeMo
    │
    ├── Topic tree
    ├── Question bank
    ├── Programming exercises
    └── Learning progress
```

I'd propose the following ownership rules as a starting point.

| Resource | Ownership |
|---|---|
| Original materials | Subject |
| Extracted content | Representation |
| Chunks and vectors | Representation |
| Learned memory weights | Representation |
| Retrieval settings | Configurable per compatible representation |
| Topic tree | Subject |
| Questions | Subject, with generation provenance |
| Student progress | Subject |
| Traces | Workspace, referencing subject and representation |

Changing retrieval parameters such as RRF, top K or reranking shouldn't require a new representation when the underlying index is compatible.

Changing OCR or embedding models would generally require one.

We'll revisit citation identity, deletion, sharing and provenance during the storage discussion.

---

# Discussion 2 — Hosts and entry points

Now we can decide how the three primary interfaces interact with this application.

| Host | Primary purpose |
|---|---|
| **CLI** | Direct control, automation, configuration, scripting |
| **MCP** | Allow external AI agents to interact with Groundly |
| **Web UI** | Student-facing learning, management and inspection |

There's also ACP, which occupies a different architectural position.

MCP allows external agents to call Groundly. ACP allows Groundly to launch and coordinate external agents.

```text
External AI agent
        │
       MCP
        ↓
     Groundly
        │
       ACP
        ↓
External AI agent
```

That distinction should remain explicit in our architecture.

## Option A — Independent clients calling shared services

Each interface directly calls application services.

```text
 CLI          MCP          Web
  │            │            │
  └────────────┼────────────┘
               ↓
       Application services
               ↓
          Infrastructure
```

For example:

```python
retrieval.search(...)
ingestion.index(...)
assessment.submit(...)
```

### Advantages

- Simple execution paths.
- Excellent debugging experience.
- Minimal infrastructure.
- Close to our existing architecture.
- No framework dependency.

### Disadvantages

- Clients can gradually assemble different workflows.
- Validation and orchestration can become duplicated.
- Instrumentation needs consistent placement.
- Service classes can accumulate unrelated responsibilities.

This remains a reasonable architecture for Groundly.

---

## Option B — Shared application use cases with lightweight CQRS

Every interface invokes explicitly defined application operations.

```text
 CLI          MCP          Web
  │            │            │
  └────────────┼────────────┘
               ↓
       Application use cases
         │             │
      Commands       Queries
         │             │
         └──────┬──────┘
                ↓
         Domain modules
                ↓
           Adapters
```

Examples:

| Operation | CLI | MCP | UI |
|---|:---:|:---:|:---:|
| `ListSubjects` | ✓ | ✓ | ✓ |
| `GetSubjectOverview` | ✓ | ✓ | ✓ |
| `SearchMaterials` | ✓ | ✓ | ✓ |
| `IndexMaterials` | ✓ | Restricted | ✓ |
| `CreateRepresentation` | ✓ | Restricted | ✓ |
| `SubmitQuestions` | Optional | ✓ | Through agent |
| `StartAgentRun` | ✓ | Restricted | ✓ |
| `SubmitCode` | ✓ | Restricted | ✓ |
| `GetTraceTimeline` | ✓ | Restricted | ✓ |

These are proposed capabilities and exposure rules.

An operation being available internally doesn't automatically make it accessible through every host.

### Advantages

- Consistent application behavior.
- Shared validation and orchestration.
- Clear testable operations.
- Natural OpenTelemetry integration.
- Easier to introduce new interfaces.
- Dedicated read models for the expanding UI.

### Disadvantages

- More application-level types.
- Requires clear separation between operations and domain logic.
- A mediator framework may introduce additional indirection.

This is my preferred logical architecture.

---

## Option C — Central local application server

All interfaces communicate through a running Groundly backend.

```text
 CLI          MCP          Browser
  │            │              │
  └────────────┼──────────────┘
               ↓
       Groundly local server
               │
       Application use cases
               │
       Models and storage
```

A student starts Groundly once.

```bash
groundly start
```

The CLI becomes a client of that running application. MCP forwards calls to it. The browser uses its HTTP API.

### Advantages

- One shared model instance per server process.
- Centralized background jobs.
- Centralized cancellation.
- Easier global activity tracking.
- Consistent access to active representations.
- One place to manage installed capabilities.
- Simpler coordination of concurrent indexing and experimentation.

### Disadvantages

- The server becomes a dependency for all operations.
- Additional startup and lifecycle management.
- CLI commands incur communication overhead.
- Requires local authentication and API compatibility.
- A server crash affects all connected hosts.

This resembles how many local desktop applications with background engines operate.

---

## Option D — Shared application layer with an optional warm runtime

This combines B and C and extends our existing forwarding architecture.

```text
                 CLI / MCP
                     │
              Runtime selection
               /            \
              /              \
    Running Groundly?      Standalone
            │                  │
            ↓                  ↓
     Warm application     Local execution
            │                  │
            └────────┬─────────┘
                     ↓
             Shared use cases
                     ↓
               Domain modules
```

The UI continues to run through the local server.

CLI and MCP operations can execute independently when appropriate. Expensive operations can use the warm runtime when available.

| Operation | Standalone | Warm runtime |
|---|---|---|
| List subjects | Local | Local or shared |
| Read configuration | Local | Local |
| Search materials | Local | Shared models |
| Index documents | Local | Coordinated job |
| Run OCR | Worker | Managed worker |
| Launch agent | Available if supported | Managed execution |
| Inspect active jobs | Limited | Full |
| View historical traces | Local | Available |
| Run programming submission | Sandbox adapter | Managed submission |

### Advantages

- Preserves standalone CLI usability.
- Preserves current MCP registration.
- Shares expensive resources.
- Supports long-running operations.
- Allows gradual migration.
- Avoids requiring a permanent daemon.

### Disadvantages

- Two execution paths need consistent semantics.
- Requires explicit ownership of jobs and resources.
- More complicated failure handling.
- Must prevent duplicate writes during forwarding failures.
- Requires compatible runtime and workspace discovery.

Groundly already handles part of this through [MCP forwarding](groundly/mcp/forward.py).

---

# My recommendation

I would combine **B for application organization and D for runtime behavior**.

These are independent decisions.

| Concern | Choice |
|---|---|
| Application operations | Shared command/query handlers |
| Internal business logic | Ordinary Python services and functions |
| CLI | Standalone capable |
| MCP | Standalone capable |
| Web UI | Local HTTP server |
| Expensive operations | Prefer compatible warm runtime |
| Long-running jobs | Explicit ownership and cancellation |
| Agent execution | ACP adapters |
| Observability | Shared instrumentation contracts |

However, there's a significant product decision here concerning background execution.

**Should Groundly behave like a persistent local application that starts automatically and remains available in the background, or should it retain the current explicit `groundly start` model with standalone CLI and MCP operation?**

I lean toward preserving explicit startup initially, with an optional background service later. That keeps resource consumption predictable, particularly when students are running large models on laptops.

*No implementation changes yet. The runtime options are proposals, and the previously agreed multiple-representation direction still needs to be recorded in the architecture specification.*

> keep it as explicit startup as memory costs are great. maybe a future minimal packaged version installable with tauri? but for now lets keep it as groundly start

Agreed. **Explicit startup remains the default.** A lightweight Tauri desktop application is an interesting future distribution option, and we can preserve compatibility with that direction without introducing it now.

## Decisions established so far

| Concern | Decision |
|---|---|
| Product | One application for students and experimentation |
| Distribution | Single primary installation |
| Knowledge | Multiple representations per subject |
| Startup | Explicit `groundly start` |
| Background daemon | None |
| CLI | Standalone operation preserved |
| MCP | Standalone operation and existing warm forwarding preserved |
| Web UI | Locally served application |
| Desktop application | Potential future Tauri packaging |
| Resource consumption | Lazy initialization and release of unused resources |

### Future Tauri compatibility

I'd keep the frontend independent of its delivery mechanism.

```text
Today                         Potential future

Browser                       Tauri window
   │                               │
Svelte application            Svelte application
   │                               │
Local FastAPI                 Local FastAPI
   │                               │
Groundly runtime              Groundly runtime
```

A desktop application could eventually manage the backend lifecycle, provide installation and update controls, and expose native file selection.

The Python runtime and ML dependencies would remain the primary installation-size and memory considerations. Tauri alone wouldn't solve those.

For now, we should keep the application fully functional through the browser.

---

# Discussion 3 — Internal application architecture

This is where I think we should spend the most time before touching the existing implementation.

We have several architectural patterns available, and some can be combined.

| Pattern | Primary responsibility |
|---|---|
| Layered architecture | Organize technical responsibilities |
| Hexagonal architecture | Isolate business logic from implementations |
| Clean Architecture | Control dependency direction |
| Vertical Slice Architecture | Organize code around individual use cases |
| CQRS | Separate reads and writes |
| Event-driven architecture | Communicate completed operations |
| Plugin architecture | Introduce interchangeable implementations |

The question is how we combine them without creating unnecessary complexity.

## 1. Traditional layered architecture

This is closest to our current implementation.

```text
groundly/
├── presentation/
│   ├── cli/
│   ├── mcp/
│   └── web/
├── services/
├── domain/
├── repositories/
└── infrastructure/
```

Consider adding support for programming exercises.

We would potentially modify:

```text
domain/exercise.py
repositories/exercises.py
services/exercise_service.py
services/judge_service.py
infrastructure/sandbox.py
presentation/web/exercises.py
presentation/cli/exercises.py
```

**Strengths**

- Familiar and easy to understand.
- Shared infrastructure is straightforward.
- Relatively little abstraction.

**Weaknesses**

- A single feature is distributed throughout the repository.
- Services can grow into enormous classes.
- Feature ownership becomes difficult.
- Replacing a subsystem requires understanding several layers.

This is essentially the problem we're beginning to encounter with `store.py`, `runs.py` and `app.py`.

## 2. Hexagonal architecture

Each application capability defines the interfaces it requires.

```text
                  Inbound adapters
                  CLI / MCP / Web
                         │
                         ↓
                    Input ports
                         │
                  Application logic
                         │
                    Output ports
                         ↓
                 External adapters
              SQLite / OCR / ACP / ML
```

For document ingestion:

```text
ingestion/
├── contracts.py
├── models.py
├── pipeline.py
└── adapters/
    ├── docling.py
    ├── alternative_ocr.py
    └── subprocess.py
```

The pipeline depends on contracts such as:

- `DocumentReader`
- `Chunker`
- `StreamEmbedder`
- `MaterialWriter`

**Strengths**

- Excellent implementation interchangeability.
- Isolated testing.
- Natural fit for multiple OCR and knowledge environments.
- Clear third-party dependency boundaries.

**Weaknesses**

- Additional interfaces and wiring.
- Can become unnecessarily abstract.
- Does not prescribe how to organize a growing number of application operations.

This is a strong foundation for our computational modules.

## 3. Clean Architecture

Clean Architecture formalizes dependency direction further.

```text
Frameworks and drivers
          ↓
Interface adapters
          ↓
Application use cases
          ↓
Domain entities and rules
```

An assessment module might look like:

```text
assessment/
├── domain/
│   ├── question.py
│   ├── attempt.py
│   ├── grading.py
│   └── mastery.py
├── application/
│   ├── submit_answers.py
│   ├── draw_test.py
│   └── record_grade.py
├── ports/
│   ├── questions.py
│   └── progress.py
└── adapters/
    ├── sqlite_questions.py
    └── sqlite_progress.py
```

The mastery calculation should have no knowledge of SQLite, FastAPI, MCP or ACP.

**Strengths**

- Excellent protection of business rules.
- Highly testable domain logic.
- Long-term maintainability.
- Clear distinction between policy and implementation.

**Weaknesses**

- Considerable folder and mapping overhead.
- Easy to introduce duplicate data models.
- Excessive structure for simple capabilities.

I particularly like this approach for assessment, verification, compatibility rules and judging.

## 4. Vertical Slice Architecture

This organizes code around what the student or agent wants to accomplish.

```text
assessment/
├── draw_test/
│   ├── handler.py
│   └── models.py
├── submit_answers/
│   ├── handler.py
│   └── models.py
├── grade_attempt/
│   ├── handler.py
│   └── models.py
└── get_statistics/
    ├── handler.py
    └── models.py
```

Each slice contains the logic specific to one operation.

Adding a new functionality, such as comparing two attempts, introduces a new slice.

**Strengths**

- Easy to locate feature-specific code.
- Excellent for extending UI functionality.
- Smaller individual files.
- Easier independent development.
- Naturally compatible with CQRS.

**Weaknesses**

- Risk of duplicating common domain logic.
- Requires discipline around shared invariants.
- Can produce excessive numbers of small files.

This would be particularly useful for our web backend and future research operations.

## 5. CQRS

CQRS adds a distinction between operations that change state and those that retrieve information.

```text
assessment/
├── commands/
│   ├── submit_answers.py
│   ├── record_grade.py
│   └── create_exercise.py
├── queries/
│   ├── get_attempt.py
│   ├── get_history.py
│   └── get_mastery.py
├── domain/
└── adapters/
```

I would use lightweight CQRS wherever read and write requirements differ significantly.

For example, the trace inspector needs optimized read operations while the recorder needs inexpensive, bounded writes.

However, an internal `chunk_pages()` operation has little to gain from becoming a command dispatched through a mediator.

## 6. Event-driven architecture

Several Groundly operations have consequences across features.

```text
MaterialsIndexed
├── Update activity
├── Notify connected UI
└── Record observation

QuestionsAccepted
├── Notify connected UI
├── Refresh question counts
└── Record observation

SubmissionJudged
├── Notify connected UI
└── Record observation
```

This can reduce coupling between independent consumers.

I would establish a clear rule here. Anything required for the correctness of an operation stays directly within that operation's transaction or controlled workflow. Optional reactions can consume events after successful completion.

We should never lose a student's grade because an event consumer failed.

---

# How I would combine these patterns for Groundly

We don't need one identical internal structure for every module.

| Module | Primary pattern | Additional patterns |
|---|---|---|
| Ingestion | Hexagonal | Pipeline, Strategy |
| OCR | Ports and adapters | Registry |
| Retrieval | Hexagonal | Strategy, Pipeline |
| Knowledge representations | Hexagonal | Registry, compatibility rules |
| Assessment | Clean Architecture | CQRS, vertical slices |
| Verification | Pure domain rules | Ports and adapters |
| ACP execution | Hexagonal | State machine, adapters |
| Programming | Hexagonal | CQRS, Strategy |
| Observability | Ports and adapters | Events, CQRS |
| Storage | Capability-specific repositories | Transactions |
| Web backend | Vertical slices | CQRS |
| Web frontend | Feature-oriented | Reactive state |
| CLI | Thin adapters | Shared use cases |
| MCP | Thin adapters | Shared use cases, scoped authorization |

## My proposed overall structure

**Feature-oriented modular monolith, with hexagonal boundaries and lightweight CQRS.**

```text
groundly/
├── subjects/
├── ingestion/
├── knowledge/
├── retrieval/
├── assessment/
├── verification/
├── execution/
├── programming/
├── observability/
│
├── infrastructure/
│   ├── database/
│   ├── models/
│   ├── workers/
│   └── filesystem/
│
├── cli/
├── mcp/
├── web/
└── bootstrap/
```

A substantial feature might internally look like:

```text
assessment/
├── __init__.py
├── contracts.py
├── models.py
├── events.py
│
├── domain/
│   ├── mastery.py
│   └── grading.py
│
├── commands/
│   ├── submit_answers.py
│   └── record_grade.py
│
├── queries/
│   ├── get_history.py
│   └── get_statistics.py
│
└── adapters/
    └── sqlite.py
```

A smaller feature could remain much simpler.

```text
retrieval/
├── contracts.py
├── models.py
├── strategy.py
├── fusion.py
└── search.py
```

The architecture should accommodate both.

---

# The next decision — how strictly should we standardize modules?

There are three reasonable approaches.

### A. Strict uniform architecture

Every feature follows the same prescribed structure.

```text
feature/
├── domain/
├── application/
├── ports/
├── adapters/
├── commands/
└── queries/
```

Very predictable, but potentially excessive for smaller features.

### B. Consistent boundaries, flexible internals

Every feature exposes an explicit public interface, owns its implementation, respects dependency direction and provides typed contracts.

Its internal organization depends on its complexity.

This allows retrieval to remain a computational pipeline while assessment uses CQRS and domain rules.

### C. Fully vertical slices

Organize primarily around individual operations, with shared domain modules introduced as needed.

Excellent for adding student-facing features, although computational subsystems may become harder to navigate.

**I recommend B.** Standardize how modules communicate and allow their implementations to reflect their actual responsibilities.

Which direction appeals to you more — a strict, predictable structure across every module, or consistent public boundaries with flexible internal organization?

*We're still exploring the design. No code or specification changes have been made, and framework selection remains open.*

> lets see how A would affect our system with what we currently have

<details><summary>1 previous message</summary>

> I’ll map the current files and call paths onto option A, then show where a uniform structure would simplify Groundly and where it would add work.
</details>

Let's take option A seriously and apply it to the Groundly we have today, at `bb8ac49`, before considering future functionality.

The interesting question is whether strict architectural consistency would reduce the complexity we're currently experiencing or simply redistribute it across more files.

# 1. What we currently have

I measured the existing Python packages.

| Package | Files | LOC | Current responsibility |
|---|---:|---:|---|
| `web` | 13 | 6,508 | HTTP, ACP, execution, remote access, backup |
| `core` | 13 | 3,789 | Persistence, subjects, configuration, interchange |
| `ingestion` | 6 | 2,050 | Extraction, OCR, chunking, indexing |
| `cli` | 10 | 1,494 | Commands, startup, installation |
| `agents` | 4 | 993 | Assessment, topics, verification |
| `llm` | 5 | 955 | Local inference, model management |
| `mcp` | 6 | 817 | Tools, forwarding, activity, isolation |
| `retrieval` | 3 | 462 | Hybrid retrieval, fusion, reranking |
| **Total** | **60** | **17,068** | |

Excludes the two root Python files, frontend, tests and benchmarks.

One particularly revealing observation is that **38% of our Python implementation lives inside `web/`**, even though much of it has little inherent connection to HTTP.

Another is that our current `agents/` package primarily contains assessment and verification logic, while actual agent execution lives inside `web/`.

Our existing package names have gradually diverged from their responsibilities.

---

# 2. Defining option A precisely

Under a strict architecture, every business capability follows the same internal organization.

```text
feature/
├── __init__.py
├── domain/
│   ├── models.py
│   ├── rules.py
│   ├── events.py
│   └── errors.py
├── application/
│   ├── commands/
│   └── queries/
├── ports/
│   ├── inbound.py
│   └── outbound.py
└── adapters/
    └── ...
```

I would place commands and queries inside `application/`, since they are application operations.

Each directory has a prescribed responsibility.

| Layer | Responsibility | Can depend on |
|---|---|---|
| `domain` | Business rules, values, invariants | Standard library and shared value types |
| `ports` | Interfaces and capability contracts | Domain types |
| `application` | Use cases and orchestration | Domain and ports |
| `adapters` | Concrete implementations | Domain, ports, external libraries |
| `__init__.py` | Public module API | Selected public contracts |
| `bootstrap` | Construct and connect implementations | All required modules |

Dependency direction would be enforced through architectural tests.

A domain module could never import FastAPI, SQLite, Docling, ACP or a concrete model implementation.

# 3. The complete Groundly structure under option A

Using our existing functionality, I would initially identify these business modules.

```text
groundly/
│
├── subjects/
├── ingestion/
├── retrieval/
├── models/
├── assessment/
├── verification/
├── execution/
├── sharing/
├── backup/
├── activity/
│
├── infrastructure/
│   ├── database/
│   ├── filesystem/
│   ├── configuration/
│   └── processes/
│
├── hosts/
│   ├── cli/
│   ├── mcp/
│   └── web/
│
├── bootstrap/
│   ├── container.py
│   ├── providers.py
│   └── runtime.py
│
├── __init__.py
└── __main__.py
```

Future additions would follow the exact same structure.

```text
├── knowledge/
├── observability/
├── programming/
└── experiments/
```

Let's examine how the current code would actually be redistributed.

---

# 4. Execution module

**This is where strict architecture would have the greatest immediate benefit.**

Currently:

| File | LOC |
|---|---:|
| [acp_driver.py](groundly/web/acp_driver.py) | 1,913 |
| [runs.py](groundly/web/runs.py) | 1,376 |
| [driver.py](groundly/web/driver.py) | ~130 |
| [run_providers.py](groundly/web/run_providers.py) | ~140 |
| [run_flows.py](groundly/web/run_flows.py) | ~40 |

Under option A:

```text
execution/
├── __init__.py
│
├── domain/
│   ├── models.py
│   ├── selection.py
│   ├── events.py
│   ├── outcomes.py
│   ├── policies.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   │   ├── start_run.py
│   │   ├── cancel_run.py
│   │   └── remove_queued.py
│   ├── queries/
│   │   ├── get_run.py
│   │   ├── get_queue.py
│   │   └── list_providers.py
│   ├── runner.py
│   ├── queue.py
│   └── prompts.py
│
├── ports/
│   ├── inbound.py
│   ├── driver.py
│   ├── provider.py
│   └── outcomes.py
│
└── adapters/
    ├── acp/
    │   ├── driver.py
    │   ├── profiles.py
    │   ├── qualification.py
    │   ├── catalog.py
    │   ├── transport.py
    │   ├── client.py
    │   ├── process.py
    │   └── handle.py
    └── outcome_file.py
```

### Mapping existing implementations

| Current implementation | Destination |
|---|---|
| `AgentDriver` | `ports/driver.py` |
| `RunHandle` | `ports/driver.py` |
| `RunSpec` | `domain/models.py` |
| `RunSelection` | `domain/selection.py` |
| `ToolStart`, `ToolEnd`, `RunDone` | `domain/events.py` |
| `FLOW_TOOLS` | `domain/policies.py` |
| `_RunOutcomeTracker` | Outcome reconciliation rules and file adapter |
| `build_prompt()` | `application/prompts.py` |
| `Runner` | `application/runner.py` |
| `AcpProfile` | `adapters/acp/profiles.py` |
| `_verify_binary()` | `adapters/acp/qualification.py` |
| `_StrictStdioTransport` | `adapters/acp/transport.py` |
| `_AcpClient` | `adapters/acp/client.py` |
| `AcpRunHandle` | `adapters/acp/handle.py` |

### What changes architecturally?

Currently, [MCP page-flow enforcement](groundly/mcp/page_flow.py#L16) imports:

```python
from groundly.web.run_flows import FLOW_TOOLS, Flow
```

Under the proposed structure:

```python
from groundly.execution.domain.policies import FLOW_TOOLS, Flow
```

Or through the public execution API if we enforce module-level encapsulation.

The driver contract also stops depending on HTTP-specific schemas.

Adding a new qualified agent adapter would involve implementing the existing ports, registering it and exercising the contract tests.

### Assessment

**Excellent fit.** There are enough distinct responsibilities here to justify a relatively strict structure.

One caution is that splitting `Runner` requires preserving its locking, queue ordering, cancellation and single-settlement behavior. Those concerns should retain a clear owner throughout the refactor.

---

# 5. Ingestion and OCR

Currently:

```text
ingestion/
├── extract.py
├── extract_worker.py
├── formats.py
├── pipeline.py
└── results.py
```

Under option A:

```text
ingestion/
├── domain/
│   ├── document.py
│   ├── page.py
│   ├── chunk.py
│   ├── compatibility.py
│   ├── formats.py
│   ├── events.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   │   ├── index_materials.py
│   │   └── retry_failed.py
│   ├── queries/
│   │   └── preview_extraction.py
│   ├── pipeline.py
│   └── chunking.py
│
├── ports/
│   ├── inbound.py
│   ├── extractor.py
│   ├── reader.py
│   ├── tokenizer.py
│   ├── embedder.py
│   └── material_writer.py
│
└── adapters/
    ├── readers/
    │   └── docling.py
    ├── tokenizers/
    │   └── bge.py
    ├── worker/
    │   ├── client.py
    │   ├── server.py
    │   └── protocol.py
    └── sqlite/
        └── materials.py
```

### What happens to `extract_worker.py`?

The current [909-line worker](groundly/ingestion/extract_worker.py) contains several responsibilities that can be separated naturally.

| Responsibility | Proposed location |
|---|---|
| Input request parsing | `worker/protocol.py` |
| Worker request loop | `worker/server.py` |
| Reader registration | Worker composition |
| Docling conversion | `readers/docling.py` |
| BGE tokenization | `tokenizers/bge.py` |
| Page chunking | `application/chunking.py` |
| Page records | `domain/page.py` |
| Chunk records | `domain/chunk.py` |
| Reader contract | `ports/reader.py` |

### Extending OCR

This is where the structure begins to pay for itself.

```text
ports/
└── reader.py

adapters/readers/
├── docling.py
├── native_pdf.py
├── alternative_ocr.py
└── experimental_reader.py
```

All readers would produce a common representation of the document.

```text
PDF
 │
 ↓
DocumentReader
 │
 ↓
Normalized pages
 │
 ↓
Chunking
 │
 ↓
Embedding
 │
 ↓
Persistence
```

Eventually, we may want separate `DocumentReader` and `OcrEngine` contracts, since document layout extraction and optical character recognition are independent concepts. Some implementations combine both.

The distinction will matter when comparing OCR quality while keeping chunking and retrieval constant.

### Assessment

**Excellent fit**, especially considering our intended OCR experiments.

---

# 6. Retrieval

Our retrieval implementation is already relatively compact.

```text
retrieval/
├── hits.py
└── vector.py
```

The current [vector.py](groundly/retrieval/vector.py) contains 442 lines, including strategy configuration, validation, protocols, observation records, channel execution, fusion, reranking and public search.

A strict structure could produce:

```text
retrieval/
├── domain/
│   ├── hit.py
│   ├── strategy.py
│   ├── observation.py
│   ├── fusion.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   ├── queries/
│   │   └── search.py
│   └── pipeline.py
│
├── ports/
│   ├── inbound.py
│   ├── index.py
│   ├── embedder.py
│   └── reranker.py
│
└── adapters/
    └── sqlite/
        └── search.py
```

### Existing code mapping

| Current symbol | Destination |
|---|---|
| `Hit` | `domain/hit.py` |
| `SearchStrategy` | `domain/strategy.py` |
| `RetrievalObservation` | `domain/observation.py` |
| `RetrievalBatchResult` | `domain/observation.py` |
| `rrf()` | `domain/fusion.py` |
| `_QueryEmbedder` | `ports/embedder.py` |
| `_PairReranker` | `ports/reranker.py` |
| `VectorRetriever` | `application/pipeline.py` |
| `search()` | `application/queries/search.py` |

### What would improve?

The current search implementation has a concrete dependency on `SubjectStore`. It requires only a small subset of its capabilities.

```text
SearchIndex
├── dense_search()
├── sparse_search()
├── bm25_search()
└── chunk_details()
```

Defining that contract would allow retrieval to operate independently of most of the storage implementation, provided we also preserve its scoped connection lifecycle.

### What becomes excessive?

The `commands/` directory would initially have no meaningful responsibility. Retrieval reads information. Index construction belongs to ingestion.

We would expand approximately 460 lines across more than ten implementation files.

That is the first concrete weakness of strict uniformity.

### Assessment

**Strong architectural fit, questionable directory overhead.**

The ports are valuable. Requiring every directory to exist would add unnecessary structure.

---

# 7. Local models

Currently:

```text
llm/
├── convert.py
├── embeddings.py
├── mlx_xlmr.py
└── rerank.py
```

This module performs local inference and manages model availability and lifetimes.

Under option A:

```text
models/
├── domain/
│   ├── identity.py
│   ├── capabilities.py
│   ├── validation.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   │   ├── install_model.py
│   │   └── remove_model.py
│   ├── queries/
│   │   └── list_models.py
│   └── lifecycle.py
│
├── ports/
│   ├── inbound.py
│   ├── embedder.py
│   ├── reranker.py
│   └── model_cache.py
│
└── adapters/
    ├── bge/
    │   ├── embeddings.py
    │   └── reranker.py
    ├── mlx/
    │   ├── conversion.py
    │   └── xlmr.py
    └── huggingface/
        └── cache.py
```

This would allow us to extract `LazyModel` from [embeddings.py](groundly/llm/embeddings.py#L266) and remove the current dependency of the reranker on the embedding implementation for shared infrastructure.

### An important complication

We now have an interface ownership question.

Should `QueryEmbedder` be defined in:

```text
retrieval/ports/embedder.py
```

Or:

```text
models/ports/embedder.py
```

Strict hexagonal architecture favors the consumer defining the contract it requires.

Retrieval needs query encoding. Ingestion needs streaming document encoding. Both can be satisfied by the same BGE implementation.

```text
Ingestion                       Retrieval
    │                               │
StreamEmbedder                 QueryEmbedder
    │                               │
    └─────────────┬─────────────────┘
                  ↓
            BgeM3Embedder
```

Python structural typing makes this practical without requiring a central inheritance hierarchy.

We should avoid duplicating the same contract across modules when their requirements are genuinely identical.

### Assessment

**Good fit**, provided we establish clear ownership rules for shared interfaces and avoid loading model libraries when importing contracts.

---

# 8. Assessment

This is perhaps the clearest example of Clean Architecture improving our current domain organization.

The existing [quiz.py](groundly/agents/quiz.py) contains:

- Mastery calculation.
- Subject card creation.
- Topic scope selection.
- Test drawing.
- Answer checking.
- Answer grading.
- Attempt submission.
- Attempt history.
- Progress reporting.
- Pending answer reviews.
- Review recording.

These are already identifiable application operations.

```text
assessment/
├── domain/
│   ├── question.py
│   ├── answer.py
│   ├── attempt.py
│   ├── grading.py
│   ├── mastery.py
│   ├── selection.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   │   ├── submit_attempt.py
│   │   └── record_reviews.py
│   └── queries/
│       ├── draw_test.py
│       ├── check_answer.py
│       ├── get_attempt.py
│       ├── get_history.py
│       ├── get_progress.py
│       └── pending_reviews.py
│
├── ports/
│   ├── inbound.py
│   ├── question_bank.py
│   └── progress.py
│
└── adapters/
    └── sqlite/
        ├── questions.py
        └── progress.py
```

### A real example of CQRS already existing implicitly

Look at [MCP review_answers](groundly/mcp/server.py#L204).

Calling it without reviews retrieves pending answers. Calling it with reviews records verdicts and returns the remaining pending answers.

Currently, that one MCP tool coordinates two distinct operations.

Under option A:

```text
MCP review_answers()
         │
         ├── RecordReviews command
         │       └── Validate and persist verdicts
         │
         └── GetPendingReviews query
                 └── Return remaining answers
```

The MCP tool keeps its existing public contract. Internally, the application can share the query and command with other clients.

### Future assessment types

This also gives us a place to introduce student exercise alternatives.

```text
assessment/
├── domain/
│   ├── exercises/
│   │   ├── single_choice.py
│   │   ├── multiple_choice.py
│   │   ├── open_answer.py
│   │   └── programming.py
│   └── grading/
│       ├── deterministic.py
│       ├── agent_review.py
│       └── code_judge.py
```

The actual programming runtime would live behind a separate execution adapter.

An important distinction is that question format and grading strategy should be independently modeled where possible. An open answer and a programming submission have different validation needs, even if both eventually receive agent-generated feedback.

### Assessment

**Excellent fit.** This is one of the first modules I would restructure.

---

# 9. Verification

Currently, the verification logic is distributed through:

- [topics.py](groundly/agents/topics.py)
- [verifier.py](groundly/agents/verifier.py)
- [store.py](groundly/core/store.py)

Under option A:

```text
verification/
├── domain/
│   ├── citations.py
│   ├── evidence.py
│   ├── acceptance.py
│   ├── policies.py
│   └── rejection.py
│
├── application/
│   ├── commands/
│   │   ├── submit_tree.py
│   │   └── submit_questions.py
│   └── queries/
│       └── ...
│
├── ports/
│   ├── inbound.py
│   ├── evidence_reader.py
│   ├── retriever.py
│   └── accepted_item_writer.py
│
└── adapters/
    ├── retrieval.py
    └── sqlite.py
```

This is a particularly important boundary for future MeMo support.

We should independently model:

```text
Knowledge system used to generate a proposal
                       │
                       ↓
            Proposed question
                       │
                       ↓
            Verification policy
                       │
                       ↓
          Authoritative source evidence
                       │
                       ↓
              Accept or reject
```

An experimental knowledge system shouldn't implicitly change what constitutes an acceptable citation or inherit thresholds calibrated for the existing reranker.

The current fixed verification settings should remain owned by verification.

### Assessment

**Excellent for protecting Groundly's core guarantees.** The number of actual files could stay relatively small.

---

# 10. Storage — the biggest architectural transformation

Currently, `core/` acts as the foundation for almost everything.

The most connected component in the dependency graph is `SubjectStore`, with 209 graph edges.

The [971-line implementation](groundly/core/store.py) owns several independent capabilities.

| Existing responsibility | Potential owner |
|---|---|
| Database schema and connections | Infrastructure |
| Material persistence | Ingestion / subjects |
| Dense search | Retrieval |
| Sparse search | Retrieval |
| BM25 search | Retrieval |
| Citation resolution | Knowledge / subjects |
| Topic storage | Subjects |
| Question storage | Assessment |
| Question conflict checks | Assessment / verification |
| Atomic topic replacement | Topic persistence |

With strict hexagonal architecture, we could have narrow interfaces for each consumer.

```text
                SQLite database
                       │
              Shared database access
                       │
       ┌───────────────┼───────────────┐
       ↓               ↓               ↓
MaterialRepository  SearchIndex   QuestionRepository
       │               │               │
   Ingestion       Retrieval       Assessment
```

The physical database can remain exactly as it is.

We don't need separate databases for every module.

### What I would be careful about

Some operations span several logical responsibilities.

For example:

- Indexing a material and its chunks.
- Replacing a topic tree.
- Checking question conflicts before insertion.
- Recording all reviews atomically.
- Validating an imported subject.

Splitting repositories must preserve those transaction boundaries.

I would retain shared SQLite connection and transaction infrastructure and give each atomic write a single owner.

### Assessment

**High long-term benefit, highest migration risk.**

I would introduce narrow consumer-facing ports before physically breaking apart `SubjectStore`.

---

# 11. What happens to the hosts?

Under option A, the hosts become dedicated inbound adapters.

## CLI

```text
hosts/cli/
├── app.py
├── subjects.py
├── ingestion.py
├── retrieval.py
├── assessment.py
├── models.py
├── execution.py
├── backup.py
├── sharing.py
└── serve.py
```

Responsibilities:

- Parse arguments.
- Select the runtime.
- Construct commands or queries.
- Display progress and results.
- Translate failures into exit codes.

## MCP

```text
hosts/mcp/
├── server.py
├── tools/
│   ├── subjects.py
│   ├── retrieval.py
│   ├── assessment.py
│   └── verification.py
├── middleware/
│   ├── activity.py
│   ├── forwarding.py
│   └── page_scope.py
└── citations.py
```

Responsibilities:

- Expose approved tools.
- Enforce flow and subject scope.
- Translate MCP inputs.
- Format citations.
- Preserve forwarding guarantees.
- Return structured results.

## Web

```text
hosts/web/
├── app.py
├── dependencies.py
├── middleware/
│   ├── authentication.py
│   └── remote.py
├── routes/
│   ├── subjects.py
│   ├── assessment.py
│   ├── execution.py
│   ├── activity.py
│   ├── backup.py
│   └── sharing.py
├── schemas/
│   ├── subjects.py
│   ├── assessment.py
│   ├── execution.py
│   └── backup.py
└── streams/
    └── runs.py
```

The current [1,223-line app.py](groundly/web/app.py) would primarily become application composition, lifespan management, middleware registration and router registration.

The HTTP layer would retain responsibility for authentication, HTTP-specific input validation and response serialization.

I would keep the existing top-level `cli/`, `mcp/` and `web/` paths during migration if moving them beneath `hosts/` only introduced import churn.

---

# 12. How the same operation would flow through the system

Let's take a real existing operation, submitting a test.

### Today

```text
TestView.svelte
       ↓
FastAPI _submit
       ↓
Open subject and stores
       ↓
quiz.submit_attempt()
       ↓
Validate answers
       ↓
Grade choices
       ↓
ProgressStore.add_attempt()
       ↓
SQLite
```

### Strict architecture

```text
TestView.svelte
       ↓
HTTP adapter
       ↓
SubmitAttempt command
       ↓
SubmitAttemptHandler
       │
       ├── QuestionBank port
       │       └── SQLite implementation
       │
       ├── Domain grading rules
       │
       └── ProgressWriter port
               └── SQLite implementation
       ↓
SubmitAttemptResult
       ↓
HTTP response
```

We gain independently testable boundaries and reusable application behavior.

We also introduce a command type, a handler, port definitions and potentially a result type.

That is the real trade-off.

# 13. Estimated architectural footprint

Based on the current production code, I would expect something approximately like this.

These are design estimates, not generated file counts.

| Area | Current Python files | Strict architecture estimate |
|---|---:|---:|
| Execution | ~5 | 22–30 |
| Ingestion | 6 | 17–24 |
| Retrieval | 3 | 10–15 |
| Models | 5 | 12–18 |
| Assessment and verification | 4 | 25–35 |
| Core, subjects, storage, sharing | 13 | 30–45 |
| Application hosts and remaining infrastructure | ~24 | 35–50 |
| **Total** | **60** | **151–217** |

This excludes most empty package markers and future modules.

We could potentially triple the number of Python files while retaining similar functional complexity.

That isn't inherently bad. The question is how much of that additional structure makes the application easier to reason about.

# 14. Where A succeeds and where it struggles

| Module | Strict architecture fit | Reason |
|---|---|---|
| ACP execution | 🟢 Excellent | Many independent implementations and policies |
| Ingestion | 🟢 Excellent | Multiple execution stages and readers |
| Assessment | 🟢 Excellent | Clear use cases and business rules |
| Verification | 🟢 Excellent | Strong correctness boundaries |
| Programming | 🟢 Excellent | Isolation, judging, persistence |
| Retrieval | 🟡 Good | Small implementation, valuable interfaces |
| Models | 🟡 Good | Lifecycle and implementation separation |
| Storage | 🟡 Good | Valuable separation, difficult transactions |
| Observability | 🟡 Good | Different recording and inspection responsibilities |
| Backup and restore | 🟡 Moderate | Complex workflows but few implementations |
| Configuration | 🔴 Excessive | Primarily typed settings and persistence |
| Activity | 🔴 Potentially excessive | Limited domain behavior |

---

# 15. Why I am more open to A after looking at the current code

I initially recommended B because I wanted to avoid unnecessary abstractions.

However, Groundly already has enough genuine business capabilities to justify a fairly standardized architecture.

We have:

- Three application entry points.
- Multiple inference backends.
- Multiple agent providers.
- Multiple persistence concerns.
- Several independent verification rules.
- Computational pipelines.
- Background execution.
- Cross-process communication.
- Future interchangeable knowledge systems.
- Future assessment extensions.

Consistency would be especially valuable when maintaining this project over several years or when working with coding agents. An agent implementing a new use case would have predictable locations for contracts, rules, handlers, implementations and tests.

I would therefore consider a slightly refined version of A.

## A1 — Strict physical structure

Every feature has the same directories, regardless of its size.

## A2 — Strict architectural responsibilities

Every feature follows the same dependency rules and naming conventions, but directories are introduced when their responsibilities exist.

A small module could start as:

```text
retrieval/
├── domain.py
├── ports.py
├── application.py
└── adapters.py
```

And grow naturally into:

```text
retrieval/
├── domain/
├── ports/
├── application/
│   ├── commands/
│   └── queries/
└── adapters/
```

The architectural contract remains identical throughout its growth.

| | A1 | A2 | Previous B |
|---|---|---|---|
| Uniform dependency rules | Yes | Yes | Yes |
| Uniform layer responsibilities | Yes | Yes | Optional |
| Uniform naming conventions | Yes | Yes | Optional |
| Identical directory structure | Yes | When applicable | No |
| Empty architectural layers | Possible | Avoided | Avoided |
| Predictability | Very high | Very high | Moderate |
| Boilerplate | High | Moderate | Low |

**My preference is now A2.** It gives us the architectural consistency of A while avoiding a dozen files for a small computational module.

The next thing I'd like us to decide is whether we want to enforce the same architectural layers for **every business module**, including retrieval and ingestion, or reserve that structure for modules with more substantial business workflows.

That will determine how we approach interface ownership and shared infrastructure next.

*This was a read-only architecture assessment of the current branch. The proposed layouts and file-count estimates are conceptual. No code, dependencies or specifications were changed.*

> it should be enforced for every business module

Agreed. **A2 with mandatory architectural layers for every business module.**

We'll standardize responsibilities, dependency direction, naming conventions and public interfaces across Groundly. A layer can start as a single Python file and become a package as it grows.

# Decision 3 — Uniform modular architecture

Every business module follows this structure.

```text
feature/
├── __init__.py
├── domain/
├── application/
│   ├── commands/
│   └── queries/
├── ports/
└── adapters/
```

| Layer | Mandatory responsibility |
|---|---|
| `domain` | Business rules, entities, value objects, invariants |
| `application` | Use cases, orchestration, commands and queries |
| `ports` | Typed interfaces defining required capabilities |
| `adapters` | Concrete implementations and external integrations |
| `__init__.py` | Explicit public API |

Small modules can use `domain.py`, `application.py`, `ports.py` and `adapters.py` until further decomposition becomes useful.

### Dependency rules

```text
              Hosts
                │
                ↓
           Application
            /       \
           ↓         ↓
        Domain     Ports ← Adapters
                     │        │
                     ↓        ↓
                   Domain  Infrastructure
```

These rules should eventually be enforced in CI.

- Domain logic remains independent of infrastructure.
- Application logic depends on contracts.
- Adapters implement contracts.
- Hosts consume public application operations.
- Business modules cannot reach into another module's private implementation.
- Concrete implementation selection happens during application composition.
- Commands and queries remain logically separate.

This applies equally to computational modules such as retrieval and OCR, and student-facing modules such as assessment.

## Updated decision register

| Decision | Selection |
|---|---|
| Product | One student-facing application |
| Distribution | Single primary installation |
| Startup | Explicit `groundly start` |
| Knowledge representation | Multiple representations per subject |
| Architecture | Modular monolith |
| Dependency inversion | Hexagonal architecture |
| Internal organization | Mandatory uniform architectural layers |
| Physical organization | Files graduating into packages |
| Application operations | Lightweight CQRS proposed |
| Desktop packaging | Potential future Tauri application |
| Dependency injection | Undecided |
| Interface ownership | Undecided |
| Architecture enforcement tooling | Undecided |

---

# Discussion 4 — Interface ownership

This is the next important decision because it directly affects the refactoring that originally motivated this conversation.

Consider our existing `BgeM3Embedder`.

It currently serves two consumers with different requirements.

```text
Ingestion                    Retrieval
    │                            │
encode_stream()              encode()
    │                            │
    └─────────────┬──────────────┘
                  ↓
            BgeM3Embedder
```

Where should the interfaces live?

There are three established approaches.

## A. Provider-owned interfaces

The models module defines the interfaces it provides.

```text
models/
├── domain/
├── application/
├── ports/
│   ├── embedder.py
│   └── reranker.py
└── adapters/
    ├── bge.py
    └── mlx.py
```

Consumers import those interfaces.

```python
from groundly.models.ports import Embedder
```

**Advantages**
- One authoritative interface.
- Easy discoverability.
- Minimal duplication.
- Consistent types across consumers.

**Disadvantages**
- Consumers depend on the provider's module.
- Interfaces can accumulate methods needed by unrelated consumers.
- Changes to shared interfaces can affect multiple modules.

## B. Consumer-owned interfaces

Each business module defines exactly what it requires.

```text
ingestion/
└── ports/
    └── stream_embedder.py

retrieval/
└── ports/
    ├── query_embedder.py
    └── reranker.py

models/
└── adapters/
    └── bge.py
```

Ingestion defines:

```python
class StreamEmbedder(Protocol):
    def encode_stream(self, texts): ...
```

Retrieval defines:

```python
class QueryEmbedder(Protocol):
    def encode(self, texts): ...
```

The same implementation satisfies both contracts through Python structural typing.

**Advantages**
- Strong dependency inversion.
- Consumers remain independently testable.
- Interfaces stay narrow.
- Alternative implementations can satisfy individual capabilities.

**Disadvantages**
- Potential duplication.
- More contracts to maintain.
- Shared input and output types require careful ownership.

Groundly already partially follows this approach through its private `_QueryEmbedder`, `_PairReranker` and `_StreamEmbedder` protocols.

## C. Dedicated shared contracts package

All cross-module interfaces live in one place.

```text
groundly/
├── contracts/
│   ├── embedding.py
│   ├── extraction.py
│   ├── retrieval.py
│   ├── execution.py
│   ├── storage.py
│   └── tracing.py
│
├── ingestion/
├── retrieval/
├── models/
└── execution/
```

**Advantages**
- Extremely discoverable.
- Easy to inspect the system's interfaces.
- Potential foundation for a future extension SDK.
- No direct dependency between business modules for shared contracts.

**Disadvantages**
- Can become a large, highly coupled shared package.
- Ownership becomes less obvious.
- Developers may introduce broad contracts for convenience.
- Changes can have a wide impact.

## How these alternatives affect Groundly

| Interface | A — Provider | B — Consumer | C — Shared |
|---|---|---|---|
| Query embedding | Models | Retrieval | Contracts |
| Streaming embedding | Models | Ingestion | Contracts |
| OCR engine | OCR | Ingestion | Contracts |
| Search index | Storage | Retrieval | Contracts |
| Evidence retrieval | Retrieval | Verification | Contracts |
| Question persistence | Storage | Assessment | Contracts |
| Agent driver | Execution | Execution | Contracts |
| Code sandbox | Runtime | Programming | Contracts |
| Trace recording | Observability | Each instrumented module | Contracts |

## My recommendation

**B — Consumer-owned interfaces, with a small shared kernel for genuinely universal types.**

For example:

```text
groundly/
├── shared/
│   ├── identity.py
│   └── tracing.py
│
├── ingestion/
│   └── ports/
│       ├── reader.py
│       ├── embedder.py
│       └── material_writer.py
│
├── retrieval/
│   └── ports/
│       ├── embedder.py
│       ├── reranker.py
│       └── search_index.py
│
└── verification/
    └── ports/
        ├── evidence.py
        └── question_writer.py
```

This would let us introduce different retrieval backends, OCR engines and knowledge systems without forcing all consumers to understand their implementation details.

It also aligns well with your original goal of separating interfaces from implementations.

**Which ownership model do you prefer — A, B or C?** I'm particularly interested in whether you value having one centralized location where you can inspect every interface in Groundly, or having each module independently declare its requirements.

*Decisions remain in our design discussion. No repository files have been modified yet.*

> lets analyze the current interfaces needed and decide whether to go with A or B

<details><summary>1 previous message</summary>

> I’ll trace the current interfaces from both sides, including which methods each caller uses and which guarantees the implementation owns. That should tell us where A or B would reduce coupling.
</details>

After tracing the existing implementations and their consumers, **I would choose B — consumer-owned interfaces**, with one important distinction between interfaces that a module **provides** and interfaces that it **requires**.

Groundly already has examples where each approach makes sense. Let's examine those individually before establishing the rule.

# 1. Inventory of our current interfaces

Groundly has seven explicit Python `Protocol` definitions today, alongside callable contracts and several implicit interfaces hidden behind concrete dependencies.

| Existing interface | Location | Current ownership |
|---|---|---|
| `AgentDriver` | [driver.py](groundly/web/driver.py#L117) | Execution |
| `RunHandle` | [driver.py](groundly/web/driver.py#L107) | Execution |
| `_StreamEmbedder` | [pipeline.py](groundly/ingestion/pipeline.py#L249) | Consumer |
| `_QueryEmbedder` | [vector.py](groundly/retrieval/vector.py#L130) | Consumer |
| `_PairReranker` | [vector.py](groundly/retrieval/vector.py#L136) | Consumer |
| `_Closeable` | [pipeline.py](groundly/ingestion/pipeline.py#L245) | Consumer |
| `_DenseVector` | [store.py](groundly/core/store.py#L410) | Consumer |
| `PageReader` | [extract_worker.py](groundly/ingestion/extract_worker.py#L587) | Ingestion |
| `Resolver` | [runs.py](groundly/web/runs.py#L58) | Execution |

The following important boundaries currently rely on concrete implementations or implicit contracts.

| Needed interface | Current dependency |
|---|---|
| Document extraction | `SubprocessExtractor` |
| Search index | `SubjectStore` |
| Material persistence | `SubjectStore` |
| Question bank | `SubjectStore` |
| Topic persistence | `SubjectStore` |
| Progress persistence | `ProgressStore` |
| Verification retrieval | `VectorRetriever` |
| Agent discovery | `run_providers` |
| Outcome recording | JSONL files |
| Embedding during restore | Untyped embedder |
| Model management | Concrete BGE modules |

We should distinguish between interfaces that genuinely enable substitution and implementation details that don't need to become public contracts.

---

# 2. Embeddings — the strongest argument for B

Our existing `BgeM3Embedder` has three distinct consumers.

| Consumer | Required method | Requirement |
|---|---|---|
| Ingestion | `encode_stream()` | Memory-bounded streaming |
| Retrieval | `encode()` | Ordered query batches |
| Bundle restoration | `encode()` | Rebuild compatible stored vectors |

The existing model implementation also handles downloading, backend selection, MLX conversion, caching and idle unloading.

None of those internal responsibilities should be exposed to these consumers.

## Option A — Provider-owned

```text
models/
└── ports/
    └── embedder.py
```

```python
class Embedder(Protocol):
    def encode(self, texts: list[str]) -> Batch: ...

    def encode_stream(self, texts: list[str]) -> Iterator[Embedding]: ...
```

Both ingestion and retrieval receive an `Embedder`.

A future query-only implementation would be expected to support streaming document ingestion, even if retrieval never calls it.

We could solve that through multiple provider-owned protocols, although the models module would then need to understand every consumer's requirements.

## Option B — Consumer-owned

```text
ingestion/
└── ports/
    └── stream_embedder.py

retrieval/
└── ports/
    └── query_embedder.py
```

```python
class StreamEmbedder(Protocol):
    def encode_stream(self, texts: list[str]) -> Iterator[Embedding]: ...
```

```python
class QueryEmbedder(Protocol):
    def encode(self, texts: list[str]) -> Batch: ...
```

The actual implementation remains independent.

```text
ingestion.StreamEmbedder       retrieval.QueryEmbedder
          ↑                              ↑
          └──────── BgeM3Embedder ───────┘
```

Python's structural typing means `BgeM3Embedder` doesn't need to inherit from either interface.

### Future benefits

Suppose we introduce an asymmetric embedding model that uses different methods for document and query encoding.

Under B, we can provide different adapters for ingestion and retrieval while preserving both application workflows.

Our tests already demonstrate this separation. The retrieval fixtures implement query encoding, while ingestion fixtures exercise streaming behavior.

**Verdict: B.**

---

# 3. Reranking — B

Currently, the retriever needs one operation.

```python
class PairReranker(Protocol):
    def compute_score(
        self,
        pairs: list[tuple[str, str]],
    ) -> Sequence[float]: ...
```

This exists today as `_PairReranker`.

The concrete implementation owns:

- Tokenization.
- Model loading.
- Backend selection.
- Thread synchronization.
- Batching.
- Inference.

Retrieval owns the requirement that every candidate pair receives one finite score in the original order.

```text
retrieval/
├── ports/
│   └── reranker.py
└── application/
    └── pipeline.py

models/
└── adapters/
    ├── bge_reranker.py
    └── alternative_reranker.py
```

A future ranking implementation may have a completely different internal architecture.

The interface should express what retrieval requires from it.

**Verdict: B.**

---

# 4. Storage — the most compelling argument for B

Our [SubjectStore](groundly/core/store.py#L417) currently exposes more than twenty operations across materially different responsibilities.

```text
SubjectStore
├── list_materials()
├── hash_status()
├── find_materials()
├── add_indexed()
├── remove_material()
├── dense_search()
├── sparse_search()
├── bm25_search()
├── chunk_details()
├── page_chunks()
├── material_chunks()
├── topic_ids()
├── leaf_topic_ids()
├── question_ids()
├── question_ids_by_topic()
├── question_stems()
├── add_questions()
├── remove_questions()
├── questions()
├── material_headings()
├── cited_chunk_counts()
├── topic_sources()
├── tree()
└── replace_tree()
```

Under provider ownership, we might create one `SubjectRepository` interface representing this entire implementation.

That would preserve much of the existing coupling.

Under consumer ownership, we can independently identify the operations each module needs.

## Retrieval

The existing [channel execution](groundly/retrieval/vector.py#L237) requires:

```text
retrieval.ports.SearchIndex
├── dense_search()
├── sparse_search()
├── bm25_search()
└── chunk_details()
```

It also needs a scoped read session to preserve connection reuse across channels.

## Ingestion

```text
ingestion.ports.MaterialWriter
├── hash_status()
├── add_indexed()
├── add_extraction_failed()
└── remove_material()
```

The exact methods would follow the existing transaction and retry semantics.

## Assessment

```text
assessment.ports.QuestionReader
├── questions()
├── question_ids()
└── question_ids_by_topic()

assessment.ports.ProgressStore
├── add_attempt()
├── attempts()
├── attempt()
├── answers()
└── record_reviews()
```

## Verification

```text
verification.ports.QuestionBank
├── question_stems()
├── leaf_topic_ids()
├── chunk_details()
└── add_questions()
```

## Topics

```text
topics.ports.TopicStore
├── tree()
├── topic_ids()
├── topic_sources()
└── replace_tree()
```

All of these interfaces could initially be satisfied by our existing SQLite implementations.

```text
SearchIndex ───────────┐
MaterialWriter ────────┤
QuestionReader ────────┼──→ SubjectStore
QuestionBank ──────────┤
TopicStore ────────────┘

ProgressStore ────────────→ SQLite progress implementation
```

**We can introduce the interfaces before splitting `store.py`.**

That gives us a relatively safe migration strategy. We first reduce the dependencies visible to consumers, then reorganize the internal persistence implementation independently.

This also follows the Interface Segregation Principle from SOLID.

**Verdict: B, strongly.**

---

# 5. Ingestion and OCR — B with an important correction

The current `PageReader` contract is defined approximately as:

```python
PageReader = Callable[
    [Path, list[int] | None, str | None],
    Iterable[tuple[int, DoclingDocument]],
]
```

There is an architectural problem here.

**Our interchangeable reader interface still exposes `DoclingDocument`.**

That means an alternative OCR engine must produce Docling-compatible objects, or we need an adapter translating its output into Docling's representation.

The coupling continues through heading extraction, Markdown conversion, page processing and chunking inside [extract_worker.py](groundly/ingestion/extract_worker.py).

If we genuinely want multiple independent OCR and document processing environments, I would eventually introduce a Groundly-owned document representation.

```text
ingestion/
├── domain/
│   ├── document.py
│   ├── page.py
│   └── block.py
├── ports/
│   ├── document_reader.py
│   ├── text_recognizer.py
│   └── extractor.py
└── adapters/
    ├── docling/
    └── alternative_reader/
```

Conceptually:

```python
class DocumentReader(Protocol):
    def read(
        self,
        request: ReadRequest,
    ) -> Iterator[Page]: ...
```

```text
Docling ────────────┐
Native PDF ─────────┤
Alternative OCR ────┼──→ Groundly Page
Future reader ──────┘          │
                               ↓
                            Chunking
```

We would need to establish which structural information `Page` preserves before replacing Docling's existing document representation. Flattening everything into plain text could lose headings, tables and layout information.

The ingestion pipeline should own that requirement.

**Verdict: B.**

---

# 6. Agent execution and ACP — B

This is already one of our best examples of consumer-owned interfaces.

```python
class AgentDriver(Protocol):
    id: ProviderId
    label: str

    def discover(self, path_env: str) -> ProviderInfo: ...

    def launch(self, spec: RunSpec) -> RunHandle: ...
```

The runner defines what it needs from an agent implementation.

Current responsibilities divide naturally into:

```text
Agent discovery
├── id
├── label
└── discover()

Agent execution
└── launch()

Run lifecycle
├── events()
├── stop()
├── alive()
├── wait()
└── stderr_tail()
```

I would keep these contracts within execution.

```text
execution/
├── domain/
│   ├── selection.py
│   ├── profiles.py
│   └── events.py
├── ports/
│   ├── agent_driver.py
│   └── run_handle.py
└── adapters/
    └── acp/
```

The `acp/` adapter implements what Groundly's execution system requires.

One correction to the current implementation would be moving the neutral selection and provider types out of [web/schemas.py](groundly/web/schemas.py#L305).

ACP transport mechanisms, JSON-RPC messages and host-specific qualification rules remain private adapter concerns.

**Verdict: B.**

---

# 7. Retrieval consumed by verification — where ownership becomes interesting

Both topic verification and question verification currently instantiate `VectorRetriever`.

However, they use different policies.

| Consumer | Retrieval behavior |
|---|---|
| CLI search | Configurable general search |
| MCP search | General search with external limits |
| Topic verification | Reranking enabled, fixed pool and threshold |
| Question verification | Reranking disabled, fixed result count |

See [topics.py](groundly/agents/topics.py#L228) and [verifier.py](groundly/agents/verifier.py#L231).

A generic provider-owned retrieval interface might look like:

```python
class Retriever(Protocol):
    def retrieve_many(
        self,
        queries: list[str],
        strategy: SearchStrategy,
    ) -> list[list[Hit]]: ...
```

But verification has stronger requirements than general retrieval.

It needs trustworthy evidence under a specific policy, including comparable score semantics where a threshold applies.

I would give verification its own contract.

```text
verification/
└── ports/
    └── evidence_retriever.py
```

```python
class EvidenceRetriever(Protocol):
    def retrieve_many(
        self,
        queries: list[str],
    ) -> list[list[EvidenceHit]]: ...
```

The adapter would configure the appropriate retrieval implementation according to the verification policy.

```text
General search
     │
     ↓
Configurable retrieval

Verification
     │
     ↓
EvidenceRetriever
     │
     ↓
Policy-controlled retrieval
```

This matters enormously for MeMo.

A student could experiment with a learned memory system while Groundly continues to verify submitted questions against authoritative source material.

General knowledge access and evidence verification serve different purposes.

**Verdict: B.**

---

# 8. Where A makes more sense — public application interfaces

Now consider CLI and MCP search.

Both currently import the same public search function from `retrieval.vector`.

If we applied consumer ownership indiscriminately, we could end up with:

```text
cli/ports/search.py
mcp/ports/search.py
web/ports/search.py
```

Each would describe essentially the same application operation.

That would introduce unnecessary duplication.

Instead, the retrieval module should own its public application interface.

```text
retrieval/
├── application/
│   └── queries/
│       └── search.py
├── ports/
│   ├── inbound.py
│   ├── search_index.py
│   ├── embedder.py
│   └── reranker.py
└── domain/
    └── hit.py
```

All hosts can consume the same public search operation.

```text
CLI ─────┐
MCP ─────┼──→ SearchMaterials
Web ─────┘           │
                     ↓
             Retrieval pipeline
```

The retrieval module defines what search means. CLI, MCP and HTTP define how their respective users invoke it.

This is where the distinction between **inbound ports and outbound ports** becomes useful.

---

# 9. Inbound vs outbound interfaces

This is the architectural rule I think resolves our A/B discussion.

## Inbound ports — provider-owned

An inbound port describes functionality a module offers to the rest of Groundly.

Examples:

| Module | Provides |
|---|---|
| Ingestion | `IndexMaterials`, `PreviewExtraction` |
| Retrieval | `SearchMaterials` |
| Assessment | `SubmitAttempt`, `GetHistory` |
| Verification | `SubmitQuestions`, `SubmitTree` |
| Execution | `StartRun`, `CancelRun`, `ListProviders` |
| Subjects | `CreateSubject`, `ListSubjects` |
| Backup | `CreateBackup`, `RestoreBackup` |

These should be owned by the module implementing the use case.

They can be functions, typed handlers or explicit protocols where multiple implementations are required.

## Outbound ports — consumer-owned

An outbound port describes functionality a module needs from the outside world.

| Module | Requires |
|---|---|
| Ingestion | `DocumentReader`, `StreamEmbedder`, `MaterialWriter` |
| Retrieval | `QueryEmbedder`, `PairReranker`, `SearchIndex` |
| Assessment | `QuestionReader`, `ProgressWriter` |
| Verification | `EvidenceRetriever`, `QuestionWriter` |
| Execution | `AgentDriver`, `RunHandle` |
| Programming | `CodeSandbox`, `SubmissionStore` |
| Observability | `TraceStore` |

These should be owned by the module consuming the functionality.

### Together

```text
                 CLI / MCP / Web
                        │
                        ↓
┌──────────────────────────────────────────┐
│               RETRIEVAL                  │
│                                          │
│  Inbound ports                           │
│  └── SearchMaterials                     │
│            │                             │
│            ↓                             │
│  Application                             │
│  └── Retrieval pipeline                  │
│            │                             │
│            ↓                             │
│  Domain                                  │
│  ├── Hit                                 │
│  ├── SearchStrategy                      │
│  └── Fusion                              │
│                                          │
│  Outbound ports                          │
│  ├── QueryEmbedder                        │
│  ├── PairReranker                         │
│  └── SearchIndex                          │
└──────────┬───────────┬───────────┬───────┘
           ↓           ↓           ↓
          BGE      Reranker      SQLite
```

Notice that all of these interfaces belong to retrieval.

The module defines both its public functionality and the capabilities it needs to provide that functionality.

That is the central principle I'd enforce across Groundly.

---

# 10. Proposed interface inventory for Groundly

Based on the current system and planned extensions:

| Business module | Inbound contracts | Outbound contracts |
|---|---|---|
| Subjects | Create, list, inspect, remove | Subject repository, material catalog |
| Ingestion | Index, retry, preview | Extractor, document reader, stream embedder, material writer |
| Retrieval | Search, batch search | Query embedder, reranker, search index |
| Models | Install, inspect, remove | Model cache, conversion backend |
| Assessment | Draw test, check answer, submit, history | Question reader, progress persistence |
| Topics | Outline, inspect topic | Topic repository, material reader |
| Verification | Submit questions, submit tree | Evidence retrieval, citation reader, atomic writers |
| Execution | Start, cancel, discover, inspect | Agent driver, run handle, outcome source |
| Sharing | Export, import | Archive access, compatible re-embedding |
| Backup | Create, inspect, restore | Snapshot access, backup destination |
| Observability¹ | List traces, inspect, clear | Trace persistence |
| Knowledge¹ | Create and select representation | Representation builder, knowledge backend |
| Programming¹ | Run code, submit, inspect verdict | Sandbox, checker, submission persistence |

¹ Future modules or functionality.

These are candidate responsibilities. Some can remain simple functions or concrete implementations until a genuine dependency boundary exists.

---

# 11. What about shared interfaces?

There are a few cross-cutting concepts that almost every module may eventually reference.

For example:

- `SubjectId`
- `RepresentationId`
- `TraceContext`
- `TraceId`
- `SpanId`

I would allow a small shared kernel for genuinely universal value types.

For observability, I would also consider a common instrumentation API. Defining a separate, identical `TraceRecorder` protocol in every business module offers little benefit.

```text
groundly/
├── shared/
│   └── identity.py
├── observability/
│   └── api.py
├── retrieval/
├── ingestion/
└── ...
```

We should keep that surface deliberately small so it doesn't gradually become another oversized `core/` package.

---

# 12. How this changes our standardized module structure

I would refine our previous A2 decision to explicitly distinguish inbound and outbound contracts.

```text
feature/
├── __init__.py
│
├── domain/
│   ├── models.py
│   ├── rules.py
│   ├── events.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   └── queries/
│
├── ports/
│   ├── inbound.py
│   └── outbound.py
│
└── adapters/
    └── ...
```

As the number of contracts grows:

```text
retrieval/
├── domain/
├── application/
├── ports/
│   ├── inbound/
│   │   └── search.py
│   └── outbound/
│       ├── embedder.py
│       ├── reranker.py
│       └── index.py
└── adapters/
```

I would avoid requiring an abstract inbound protocol when a typed public use-case function already expresses the complete contract.

# My recommendation

**Choose B for dependencies and A for public application operations.** This is the conventional division of responsibility in hexagonal architecture.

| Decision | Ownership |
|---|---|
| Public application operations | Provider |
| Required external capabilities | Consumer |
| Business rules | Business module |
| Implementation details | Adapter |
| Universal value types | Small shared kernel |
| Dependency assembly | Composition root |
| HTTP request and response schemas | Web host |
| MCP tool definitions | MCP host |
| CLI arguments | CLI host |

This gives every business module control over its own boundaries while preserving a consistent public API for all hosts.

The next decision would be **where concrete adapters should live**, which we postponed earlier.

For example, should `SQLiteSearchIndex` live inside `retrieval/adapters/sqlite.py`, or should all SQLite implementations live together inside `infrastructure/sqlite/`?

Given our existing 971-line `SubjectStore`, shared transactions, model lifecycles and future multiple representations, that decision deserves its own analysis.

*I inspected the current protocols, concrete implementations, consumers and test doubles. No files were modified. The proposed interfaces still need detailed signature and lifecycle validation before implementation.*

> sounds perfect, lets continue

<details><summary>1 previous message</summary>

> I’ll compare feature-owned and centralized adapters against Groundly’s actual transaction boundaries, model lifetimes, and worker processes, starting with `SubjectStore`.
</details>

# Discussion 5 — Where should concrete adapters live?

We've established that each business module owns its inbound and outbound interfaces. Now we need to decide who owns their implementations.

This decision will have a significant impact on how we restructure `store.py`, the model implementations, the ACP bridge and future extensions.

There are three viable approaches.

- **A. Centralized infrastructure adapters**
- **B. Feature-owned adapters**
- **C. Feature-owned adapters with shared infrastructure**

Let's apply each to our current system.

---

# 1. What adapters do we actually have?

After examining the existing implementations, I would classify them as follows.

| Adapter | Current implementation | Consumers |
|---|---|---|
| SQLite search | `core/store.py` | Retrieval |
| SQLite materials | `core/store.py` | Ingestion, subjects |
| SQLite question bank | `core/store.py` | Assessment, verification |
| SQLite topics | `core/store.py` | Topics, verification |
| SQLite progress | `core/progress.py` | Assessment |
| SQLite activity | `core/activity.py` | Activity |
| SQLite remote devices | `web/remote.py` | Remote access |
| BGE embedding | `llm/embeddings.py` | Ingestion, retrieval, restore |
| BGE reranking | `llm/rerank.py` | Retrieval |
| MLX inference | `llm/mlx_xlmr.py` | Model implementations |
| Docling | `ingestion/extract_worker.py` | Ingestion |
| Extraction subprocess | `ingestion/extract.py` | Ingestion |
| ACP | `web/acp_driver.py` | Execution |
| Outcome file | `web/runs.py` | Execution |
| Archive handling | `core/bundle.py` | Sharing |
| Tailscale | `web/tailscale.py` | Remote access |

The important observation is that **some adapters are exclusive to one business capability, while others serve several capabilities**.

That makes a uniform placement decision interesting.

---

# 2. Option A — Centralized infrastructure

All external technology implementations live in one location.

```text
groundly/
├── ingestion/
│   ├── domain/
│   ├── application/
│   └── ports/
├── retrieval/
├── assessment/
├── execution/
├── verification/
│
└── infrastructure/
    ├── sqlite/
    │   ├── connection.py
    │   ├── migrations.py
    │   ├── materials.py
    │   ├── search.py
    │   ├── questions.py
    │   ├── topics.py
    │   └── progress.py
    ├── models/
    │   ├── bge.py
    │   ├── mlx.py
    │   └── reranker.py
    ├── ocr/
    │   └── docling.py
    ├── agents/
    │   └── acp/
    ├── telemetry/
    │   └── opentelemetry.py
    └── sandbox/
        └── wasmtime.py
```

Everything involving external technology is visible in one place.

### What adding an alternative OCR engine looks like

```text
infrastructure/
└── ocr/
    ├── docling.py
    ├── paddleocr.py
    └── tesseract.py
```

The developer implements the ingestion-owned `DocumentReader` interface and registers the implementation.

### What adding another storage backend looks like

```text
infrastructure/
├── sqlite/
│   ├── search.py
│   └── questions.py
└── alternative_database/
    ├── search.py
    └── questions.py
```

### Advantages

- All infrastructure dependencies are easy to discover.
- Shared connection and resource management is straightforward.
- Technology-specific changes are localized.
- Easy to identify third-party dependencies.
- Business modules remain completely isolated from implementation details.

### Disadvantages

- Working on one feature requires navigating multiple unrelated directories.
- Infrastructure can grow into another enormous `core/` package.
- Developers must understand several business modules when maintaining infrastructure.
- Feature-specific implementation details become separated from their consumers.
- Removing a feature requires finding its infrastructure implementations.

### Groundly assessment

This works particularly well for SQLite and shared model management. It's less attractive for ACP and document readers because those implementations are closely tied to their individual features.

---

# 3. Option B — Feature-owned adapters

Every business module owns all implementations of its outbound ports.

```text
groundly/
├── ingestion/
│   ├── domain/
│   ├── application/
│   ├── ports/
│   └── adapters/
│       ├── docling.py
│       ├── subprocess.py
│       ├── bge.py
│       └── sqlite.py
│
├── retrieval/
│   ├── domain/
│   ├── application/
│   ├── ports/
│   └── adapters/
│       ├── sqlite.py
│       ├── bge.py
│       └── reranker.py
│
├── assessment/
│   └── adapters/
│       ├── questions.py
│       └── progress.py
│
└── execution/
    └── adapters/
        ├── acp/
        └── outcome_file.py
```

A developer working on retrieval can understand the complete feature by opening `retrieval/`.

### Advantages

- Strong feature cohesion.
- Easy navigation.
- Clear ownership.
- Independent feature development.
- Naturally supports experimentation.
- Easier removal or replacement of individual features.

### Disadvantages

The main concern is shared implementations.

Take BGE-M3. We currently have a single process-wide implementation serving ingestion and retrieval.

Under strict feature ownership, where should that implementation live?

```text
ingestion/adapters/bge.py
retrieval/adapters/bge.py
sharing/adapters/bge.py
```

We would either duplicate implementation details, introduce dependencies between feature adapters, or extract shared functionality somewhere else.

The same problem exists with SQLite connections, transactions, migrations and subprocess management.

### Groundly assessment

Excellent for feature-exclusive integrations. Insufficient on its own for resources with shared lifetimes.

---

# 4. Option C — Feature-owned adapters with shared infrastructure

This is the approach I would favor for Groundly.

We distinguish **technology management** from **the feature-specific use of that technology**.

```text
groundly/
├── retrieval/
│   ├── domain/
│   ├── application/
│   ├── ports/
│   └── adapters/
│       └── sqlite_search.py
│
├── ingestion/
│   ├── domain/
│   ├── application/
│   ├── ports/
│   └── adapters/
│       ├── docling/
│       ├── extraction_worker/
│       └── sqlite_materials.py
│
├── assessment/
│   └── adapters/
│       ├── sqlite_questions.py
│       └── sqlite_progress.py
│
├── execution/
│   └── adapters/
│       ├── acp/
│       └── outcome_file.py
│
├── models/
│   ├── domain/
│   ├── application/
│   ├── ports/
│   └── adapters/
│       ├── bge/
│       └── mlx/
│
└── infrastructure/
    ├── database/
    ├── filesystem/
    └── processes/
```

The responsibility split would be:

| Shared infrastructure | Feature adapters |
|---|---|
| Open SQLite connections | Execute search queries |
| Configure WAL and timeouts | Persist student attempts |
| Manage database schemas | Insert indexed materials |
| Provide transaction primitives | Enforce atomic question writes |
| Manage process resources | Communicate using ACP |
| Provide filesystem primitives | Read course archives |

Let's examine what this would mean for our most important existing resources.

---

# 5. SQLite — the decisive example

Our [SubjectStore](groundly/core/store.py#L417) currently manages both the physical database and the feature-specific operations.

I would separate these responsibilities.

## Shared SQLite infrastructure

```text
infrastructure/
└── database/
    ├── connection.py
    ├── transactions.py
    ├── subject_schema.py
    ├── progress_schema.py
    └── migrations.py
```

Responsible for:

- Opening and closing connections.
- Loading sqlite-vec.
- Connection configuration.
- Foreign key enforcement.
- Reentrant connection reuse.
- Transaction primitives.
- Physical schema creation and upgrades.

## Feature-specific database adapters

```text
retrieval/adapters/
└── sqlite_search.py

ingestion/adapters/
└── sqlite_materials.py

assessment/adapters/
├── sqlite_questions.py
└── sqlite_progress.py

topics/adapters/
└── sqlite_topics.py
```

Each adapter owns the queries implementing its assigned capabilities.

```text
                     store.db
                        │
             SQLite infrastructure
                        │
       ┌────────────────┼────────────────┐
       ↓                ↓                ↓
 SQLiteSearch     SQLiteMaterials   SQLiteQuestions
       │                │                │
   Retrieval        Ingestion        Assessment
```

### The critical constraint — transaction ownership

Our current implementation contains several important guarantees that must survive this restructuring.

| Existing operation | Guarantee |
|---|---|
| [add_indexed()](groundly/core/store.py#L630) | Material, chunks and streamed vectors commit together |
| [add_questions()](groundly/core/store.py#L715) | Recheck topic validity, duplicates and limits under the write lock |
| [replace_tree()](groundly/core/store.py#L918) | Preserve existing questions and topic integrity atomically |
| [record_reviews()](groundly/core/progress.py#L278) | Validate every review before committing any |
| [open()](groundly/core/store.py#L429) | Reuse the same connection during nested operations on a thread |

These operations should retain single transaction owners.

For example, I would avoid decomposing indexing into independently committed operations.

```text
Insert material     → commit
Insert chunks       → commit
Insert vectors      → commit
```

A failure during embedding could leave a partially indexed document.

Instead, the ingestion port should expose one atomic operation.

```python
class MaterialWriter(Protocol):
    def add_indexed(
        self,
        material: IndexedMaterial,
        vectors: Iterable[Embedding],
    ) -> MaterialId: ...
```

The corresponding SQLite implementation owns the complete transaction, including consumption of the lazy vector stream.

**We should organize adapters around atomic capabilities, even when they touch multiple tables.**

This will become particularly important when we introduce multiple knowledge representations per subject.

---

# 6. Models — shared implementations without duplication

Model inference deserves its own business module because Groundly already exposes model installation, availability, conversion, removal and resource management.

```text
models/
├── domain/
│   ├── identity.py
│   ├── capabilities.py
│   └── errors.py
├── application/
│   ├── commands/
│   │   ├── install.py
│   │   └── remove.py
│   ├── queries/
│   │   └── list_models.py
│   └── lifecycle.py
├── ports/
│   └── model_cache.py
└── adapters/
    ├── bge/
    │   ├── embedder.py
    │   └── reranker.py
    ├── mlx/
    │   ├── conversion.py
    │   └── xlmr.py
    └── huggingface.py
```

The concrete implementation can satisfy multiple consumer-owned interfaces.

```text
Ingestion                  Retrieval
    │                          │
StreamEmbedder            QueryEmbedder
    │                          │
    └────────────┬─────────────┘
                 ↓
           BgeM3Embedder
                 │
        Shared model lifecycle
            /          \
          MLX       FlagEmbedding
```

The composition root supplies the appropriate instance to each consumer.

We don't need individual wrapper adapters for every feature when the implementation already satisfies its required protocol.

This is particularly important given your concern about memory consumption.

Our existing tests already establish important behavior:

- One shared embedder per process.
- One shared reranker per process.
- Synchronization during concurrent cold starts.
- Serialized reranking where required.
- Injected experimental models cannot replace production defaults.

Those guarantees should remain centralized in the models module.

---

# 7. ACP — entirely feature-owned

The ACP implementation is closely tied to agent execution.

I would keep almost the entire adapter within that feature.

```text
execution/
└── adapters/
    └── acp/
        ├── driver.py
        ├── client.py
        ├── transport.py
        ├── catalog.py
        ├── qualification.py
        ├── process.py
        ├── handle.py
        └── profiles.py
```

The following belong specifically to ACP:

- JSON-RPC communication.
- Capability discovery.
- Agent-specific configuration.
- Binary qualification.
- Permission handling.
- Tool event translation.
- MCP configuration supplied to the host.
- Agent session lifecycle.

Generic process management could later move into shared infrastructure if another consumer needs the same guarantees.

I wouldn't extract it preemptively. The requirements for terminating an ACP host, managing an extraction subprocess and isolating student code differ substantially.

---

# 8. OCR — feature-owned, independently extensible

```text
ingestion/
├── domain/
│   ├── document.py
│   ├── page.py
│   └── chunk.py
├── application/
│   └── pipeline.py
├── ports/
│   ├── reader.py
│   ├── extractor.py
│   └── tokenizer.py
└── adapters/
    ├── readers/
    │   ├── docling/
    │   ├── native_pdf/
    │   └── alternative_ocr/
    └── worker/
        ├── client.py
        ├── server.py
        └── protocol.py
```

A new reader implementation would be added alongside the existing reader implementations.

This also leaves room for separately provisioned execution environments.

```text
Ingestion pipeline
        │
   Extractor port
        │
   Worker adapter
        │
        ├── Default environment
        │   └── Docling
        │
        └── Alternative environment
            └── Additional OCR engine
```

The application owns the extraction contract regardless of which Python environment runs the reader.

---

# 9. Future knowledge systems — RAG and MeMo

This approach also helps us avoid combining every knowledge representation into the retrieval module.

A possible future arrangement would be:

```text
knowledge/
├── domain/
│   ├── representation.py
│   ├── compatibility.py
│   └── capabilities.py
├── application/
│   ├── commands/
│   │   ├── build_representation.py
│   │   └── remove_representation.py
│   └── queries/
│       └── list_representations.py
├── ports/
│   ├── representation_builder.py
│   └── knowledge_access.py
└── adapters/
    ├── indexed_rag.py
    └── memo.py
```

The actual retrieval pipeline could remain independently organized.

```text
Knowledge representation
        │
        ├── Indexed RAG
        │      ├── Ingestion
        │      ├── Retrieval
        │      └── Models
        │
        └── MeMo
               ├── Dataset preparation
               ├── Training
               └── Memory inference
```

The knowledge module would coordinate access to representations and expose their capabilities.

The implementation of MeMo may eventually justify an entire business module of its own. That decision can wait until we understand its training, inference and grounding requirements.

---

# 10. Future observability

Observability is another example where shared contracts and feature-owned adapters work well together.

```text
observability/
├── domain/
│   ├── trace.py
│   ├── span.py
│   └── retention.py
├── application/
│   ├── commands/
│   │   └── clear_traces.py
│   └── queries/
│       ├── list_traces.py
│       └── inspect_trace.py
├── ports/
│   ├── recorder.py
│   └── trace_store.py
└── adapters/
    ├── opentelemetry.py
    ├── sqlite.py
    └── noop.py
```

The instrumentation API would be accessible to other modules through a small public contract.

```text
Ingestion ───────┐
Retrieval ───────┤
Execution ───────┼──→ Instrumentation API
Assessment ──────┤           │
Programming ─────┘           ↓
                       OTel adapter
                             │
                         traces.db
```

No individual business module would need to depend directly on the OpenTelemetry SDK.

The trace store would reuse appropriate SQLite infrastructure while retaining its own privacy, retention and failure policies.

---

# 11. Side-by-side comparison

| Concern | A — Centralized | B — Feature-owned | C — Combined |
|---|---|---|---|
| Feature cohesion | Medium | Excellent | Excellent |
| Infrastructure discoverability | Excellent | Medium | Good |
| Shared model lifecycle | Excellent | Difficult | Excellent |
| SQLite transaction management | Excellent | Requires coordination | Excellent |
| Adding OCR engines | Good | Excellent | Excellent |
| Adding ACP providers | Good | Excellent | Excellent |
| Multiple knowledge systems | Good | Excellent | Excellent |
| Risk of infrastructure becoming oversized | High | Low | Medium |
| Risk of duplicated infrastructure | Low | High | Low |
| Independent feature testing | Good | Excellent | Excellent |
| Migration from current code | Moderate | Difficult | Gradual |
| Maintainability | Good | Good | Very good |

# 12. Proposed ownership rules

If we choose C, I would establish five rules.

1. **A feature owns its implementation-specific adapters.** Docling belongs to ingestion, ACP belongs to execution, and sandbox runtimes belong to programming.

2. **Reusable technical primitives belong to shared infrastructure.** SQLite connection management and physical schema migrations are examples.

3. **Shared business capabilities deserve their own modules.** Model management has its own policies, lifecycle and operations, so it deserves more than a generic infrastructure directory.

4. **Every atomic write has one owner.** An operation may touch multiple tables without requiring multiple repositories or commits.

5. **Only the composition root selects concrete implementations across modules.** Application and domain code remain independent of concrete adapters.

This also gives us a straightforward migration path. We can keep the current implementations operational while introducing consumer-owned interfaces, then reorganize each concrete adapter independently.

---

## My recommendation

**C — Feature-owned adapters with shared infrastructure.**

This complements our previous decisions particularly well.

| Architectural concern | Direction |
|---|---|
| Overall architecture | Modular monolith |
| Business module structure | Mandatory uniform layers |
| Inbound interfaces | Provider-owned |
| Outbound interfaces | Consumer-owned |
| Concrete adapters | Feature-owned |
| Shared technical resources | Centralized infrastructure |
| Shared business capabilities | Dedicated business modules |
| Implementation selection | Composition root |
| Resource lifetime | Explicitly managed |

The next discussion would then be **dependency injection and application composition**, where we can finally evaluate Dishka against manual wiring using concrete Groundly examples.

Before moving there, do you agree with C, particularly with keeping SQLite's connection and schema management centralized while distributing feature-specific SQL among the owning business modules?

*I verified the current storage transaction boundaries and inspected the existing model lifecycle tests. I haven't executed those tests or modified any repository files. The proposed module layout remains a design candidate.*

> i agree with C

<details><summary>1 previous message</summary>

> I’ll carry C forward and compare manual wiring with Dishka using Groundly’s actual startup paths, especially where a request ends before an agent run or indexing job finishes.
</details>

Agreed. **C — feature-owned adapters with shared infrastructure.**

That settles the organization of our business modules and their implementations.

## Architecture decisions so far

| Concern | Decision |
|---|---|
| Product | Single student-facing application |
| Distribution | Single primary installation |
| Runtime | Explicit `groundly start` |
| Knowledge systems | Multiple representations per subject |
| Architecture | Modular monolith |
| Module structure | Mandatory uniform architectural layers |
| Inbound ports | Provider-owned |
| Outbound ports | Consumer-owned |
| Adapters | Feature-owned |
| Technical infrastructure | Centralized shared primitives |
| Shared business capabilities | Dedicated business modules |
| Transaction ownership | One owner per atomic operation |
| Dependency assembly | Composition root |

---

# Discussion 6 — Dependency injection and application composition

Now that we know where everything belongs, we need to decide **how everything gets connected and how long each resource lives**.

This is particularly important for Groundly because of our memory requirements, multiple entry points and future interchangeable environments.

## 1. How Groundly currently constructs dependencies

I inspected the existing implementations. We already use several dependency injection approaches simultaneously.

| Component | Current approach |
|---|---|
| `BgeM3Embedder` | Process-wide singleton with lazy loading |
| `BgeReranker` | Process-wide singleton with lazy loading |
| `VectorRetriever` | Optional constructor injection with production defaults |
| `IngestionPipeline` | Partial constructor injection |
| `SubprocessExtractor` | Created internally or injected |
| `SubjectStore` | Constructed directly by consumers |
| `ProgressStore` | Constructed directly by consumers |
| `Runner` | Application-owned instance |
| Agent resolver | Optional callable injection |
| `BackupService` | Application-owned instance |
| FastAPI services | `app.state` |
| Settings | Loaded directly throughout application |

For example, [IngestionPipeline](groundly/ingestion/pipeline.py#L290) currently performs dependency selection internally.

```python
self.store = SubjectStore(subject.store_db_path)

self.extractor = extractor or SubprocessExtractor(
    load_settings().ingestion,
    reader=reader,
)

self.embedder = embedder if embedder is not None else shared_embedder()
```

It also tracks whether it owns the extractor so it can decide whether to close it.

That means the pipeline currently has four responsibilities:

- Coordinating ingestion.
- Selecting implementations.
- Constructing dependencies.
- Managing resource ownership.

With our agreed architecture, we would separate those responsibilities.

## 2. What are our actual resource lifetimes?

This is more important than which dependency injection library we select.

| Lifetime | Resources |
|---|---|
| **Process** | Shared embedding and reranking model managers |
| **Application** | Agent registry, runner, backup scheduler, trace recorder |
| **Workspace** | Configuration, storage locations, representation catalog |
| **Subject operation** | Subject repositories, active representation |
| **Request** | Authentication context, request metadata |
| **Job** | Extraction worker, agent execution, sandbox submission |
| **Transaction** | SQLite transaction and associated writes |
| **Inference** | Active model usage lease |

These resources have different ownership and cleanup requirements.

For example:

```text
groundly start
│
├── Application lifetime
│   ├── Runner
│   ├── Backup scheduler
│   ├── Model managers
│   └── Trace recorder
│
├── HTTP request #1
│   └── Start indexing job
│
├── Indexing job
│   ├── Extraction worker
│   ├── Embedding inference
│   └── Material transactions
│
└── HTTP request #2
    └── Inspect indexing progress
```

The indexing job can continue after the first HTTP request finishes.

This is why relying exclusively on FastAPI's dependency injection would be insufficient.

The same applies to agent execution, future MeMo training and programming submissions.

---

# 3. Option A — Manual dependency injection

Use ordinary Python constructors, factories and context managers.

```text
groundly/
└── bootstrap/
    ├── application.py
    ├── models.py
    ├── ingestion.py
    ├── retrieval.py
    └── execution.py
```

The following examples illustrate the proposed design.

### Application service

```python
class RetrievalService:
    def __init__(
        self,
        index: SearchIndex,
        embedder: QueryEmbedder,
        reranker: PairReranker,
    ):
        self.index = index
        self.embedder = embedder
        self.reranker = reranker
```

### Composition

```python
def build_retrieval(subject: Subject) -> RetrievalService:
    return RetrievalService(
        index=SQLiteSearchIndex(subject.store_db_path),
        embedder=shared_embedder(),
        reranker=shared_reranker(),
    )
```

### Testing

```python
service = RetrievalService(
    index=FakeSearchIndex(),
    embedder=FakeEmbedder(),
    reranker=FakeReranker(),
)
```

Resource ownership can be managed explicitly with context managers.

### Advantages

- No additional dependency.
- Straightforward navigation and debugging.
- Excellent static typing.
- Complete control over lazy initialization.
- Easy to understand model ownership.
- Minimal startup overhead.

### Disadvantages

- Factories grow alongside the application.
- Shared dependencies require deliberate lifecycle management.
- Each host needs appropriate runtime construction.
- Cleanup orchestration becomes more complex.
- Multiple configurations can produce repetitive wiring.

### Groundly fit

Excellent today. The question is how manageable it remains when we have several knowledge implementations, experimental models, alternative readers and background jobs.

---

# 4. Option B — Dishka dependency injection

[Dishka](https://dishka.readthedocs.io/en/stable/) manages dependency construction through providers and scoped containers.

Its scope management model is particularly relevant to Groundly.

Instead of manually constructing every dependency tree, we declare how each type is supplied.

```text
groundly/
└── bootstrap/
    ├── container.py
    ├── scopes.py
    └── providers/
        ├── database.py
        ├── models.py
        ├── ingestion.py
        ├── retrieval.py
        ├── execution.py
        └── observability.py
```

### Example provider

```python
class ModelProvider(Provider):
    scope = Scope.APP

    @provide
    def embedder(self) -> QueryEmbedder:
        return shared_embedder()

    @provide
    def reranker(self) -> PairReranker:
        return shared_reranker()
```

The application service itself remains unchanged.

```python
class RetrievalService:
    def __init__(
        self,
        index: SearchIndex,
        embedder: QueryEmbedder,
        reranker: PairReranker,
    ): ...
```

Dishka resolves the dependencies using registered providers.

### What Dishka could manage

| Scope | Potential Groundly use |
|---|---|
| Application | Shared model managers, provider registry |
| Session | Longer-lived client sessions |
| Request | HTTP or MCP request dependencies |
| Custom job scope | Indexing and agent execution |
| Custom operation scope | Subject-specific resources |

Dishka supports [custom scopes](https://dishka.readthedocs.io/en/stable/advanced/scopes.html), resource cleanup and [FastAPI integration](https://dishka.readthedocs.io/en/stable/integrations/fastapi.html).

### Advantages

- Declarative dependency construction.
- Explicit resource scopes.
- Less repetitive wiring.
- Dependency graph validation.
- Easier replacement of complete provider groups.
- Support for synchronous and asynchronous composition.

### Disadvantages

- Additional framework knowledge.
- Indirect dependency resolution.
- More difficult debugging in some cases.
- Custom scope design requires care.
- Framework upgrades become an architectural consideration.

There is also an important Groundly-specific concern. Dishka's [container documentation](https://dishka.readthedocs.io/en/stable/container/index.html) describes concurrency protection for shared scopes and distinguishes threading locks from async locks.

Our runtime uses both worker threads and asyncio. We would need to validate that combination before relying on Dishka for shared resource ownership.

---

# 5. Option C — Hybrid composition

Use Dishka for assembling application dependencies while retaining explicit lifecycle ownership for expensive and security-sensitive resources.

```text
Dishka container
│
├── Application services
├── Repositories
├── Command handlers
├── Query handlers
├── Configuration
├── Capability registries
│
└── Resource managers
    ├── ModelManager
    ├── ExtractionSessionFactory
    ├── AgentRunner
    └── SandboxManager
```

Dishka would provide the resource managers. The managers would control the actual resources.

For example:

| Dependency | Constructed by | Lifetime controlled by |
|---|---|---|
| Retrieval service | Dishka | Operation scope |
| Search repository | Dishka | Operation scope |
| Model manager | Dishka | Application |
| Loaded model weights | Model manager | Existing lazy lifecycle |
| Extraction session factory | Dishka | Application |
| Extraction subprocess | Session factory | Indexing job |
| Agent runner | Dishka | Application |
| ACP subprocess | Runner | Agent execution |
| Sandbox manager | Dishka | Application |
| Student execution environment | Sandbox manager | Submission |

This distinction matters for memory.

A dependency container can cache a lightweight model manager for the application lifetime while the manager loads and unloads several gigabytes of model weights according to usage.

We should preserve the functionality already provided by `LazyModel`, including active-user tracking and idle unloading.

---

# 6. How multiple knowledge representations affect DI

This is one of our most important future requirements.

Imagine the student has three representations of the same course.

```text
Data Structures
├── Default RAG
│   ├── Docling
│   └── BGE-M3
├── Experimental RAG
│   ├── Alternative OCR
│   └── Alternative embedding model
└── MeMo
    └── Learned memory
```

A simple dependency registration like:

```python
QueryEmbedder → BgeM3Embedder
```

would be insufficient.

The correct implementation depends on the selected representation.

We need runtime selection.

```text
Search request
      │
      ↓
Resolve representation
      │
      ↓
Validate compatibility
      │
      ↓
Resolve knowledge backend
      │
      ├── Indexed RAG
      └── MeMo
```

This introduces an important distinction between **dependency injection and implementation selection**.

| Dependency injection | Capability registry |
|---|---|
| Constructs application services | Selects supported implementations |
| Provides dependencies | Resolves selected configuration |
| Manages resource scopes | Checks availability |
| Connects modules | Checks compatibility |
| Primarily structural | Primarily runtime-driven |

Even if we adopt Dishka, we will still need explicit registries or factories for runtime-selectable implementations.

I would avoid creating a separate global dependency container for every knowledge representation.

---

# 7. Comparison for our actual requirements

| Requirement | Manual DI | Dishka | Hybrid |
|---|---|---|---|
| Simple CLI startup | Excellent | Good | Good |
| Standalone MCP | Excellent | Good | Good |
| FastAPI integration | Good | Excellent | Excellent |
| Lazy model loading | Excellent | Requires deliberate design | Excellent |
| Idle model unloading | Explicit | Custom management | Explicit |
| Background jobs | Explicit | Custom scopes | Explicit |
| Multiple representations | Factories | Registries required | Registries required |
| Alternative OCR environments | Good | Good | Excellent |
| Testing | Excellent | Excellent | Excellent |
| Debugging | Excellent | Moderate | Good |
| Dependency count | Minimal | Additional | Additional |
| Large application wiring | More manual | Excellent | Excellent |
| Migration effort | Low | Higher | Moderate |

# 8. My recommendation

I would start with **A — manual constructor injection and explicit composition**, while designing the application so that we could adopt C later without changing business modules.

The reason is specific to Groundly.

Our most difficult dependency problems involve model memory, worker processes, dynamic representation selection, SQLite transactions and cancellation. These require explicit application-level ownership regardless of whether we install a dependency injection framework.

A DI container becomes more valuable when the number of ordinary services and handlers grows substantially.

We can establish a framework-independent composition structure first.

```text
bootstrap/
├── runtime.py
├── configuration.py
├── models.py
├── subjects.py
├── ingestion.py
├── retrieval.py
├── assessment.py
├── execution.py
└── observability.py
```

The module-level rule would be straightforward.

**Business modules declare their dependencies through constructors. Only bootstrap knows which concrete implementations to supply across modules.**

Replacing manual factories with Dishka providers later would primarily affect `bootstrap/`.

---

## Your decision

I see two strong options for us going forward.

- **A — Manual composition first.** Keep dependencies explicit, introduce no framework, and evaluate Dishka when the application wiring becomes difficult to maintain.
- **C — Hybrid Dishka from the beginning.** Establish a DI container during the architectural refactor, with explicit managers retaining ownership of models, workers and subprocesses.

I'm leaning toward **A**, although C becomes more attractive if we're also planning to introduce a CQRS mediator with many independently registered handlers.

Which would you prefer?

*I've checked the existing initialization paths and Dishka's current documentation. I haven't installed Dishka or measured its startup, concurrency or memory characteristics. All architectural decisions remain in our discussion until the design is finalized.*

> lets see about that CQRS and how it would impact our system, maybe we'll decide later if dishka is needed

<details><summary>1 previous message</summary>

> I’ll trace a few current operations through CLI, MCP, and the web UI to see what CQRS would simplify, where it could add risk, and whether a mediator would earn its place. We’ll leave Dishka open.
</details>

Let's put Dishka on hold. CQRS is a more fundamental architectural decision, and how extensively we adopt it will influence whether a dependency injection framework is worthwhile.

After examining our current operations, I think **Groundly is already closer to CQRS than it might appear**. We have several natural command/query boundaries, but they're distributed throughout our services, HTTP routes and MCP tools.

# Discussion 6 — CQRS in Groundly

## 1. What problem would CQRS actually solve?

Currently, our application is organized primarily around services and technical components.

```text
SubjectStore
IngestionPipeline
VectorRetriever
Runner
BackupService
ProgressStore
```

CQRS would introduce an application layer organized around things users can accomplish.

```text
IndexMaterials
SearchMaterials
SubmitAttempt
GetAttemptHistory
StartAgentRun
CancelAgentRun
GetRunStatus
CreateBackup
```

Each operation has an explicit input, responsibility and result.

This becomes particularly useful when three different hosts interact with the same business capabilities.

```text
                CLI       MCP       Web
                 │         │         │
                 └─────────┼─────────┘
                           ↓
                 Application operations
                    /             \
              Commands           Queries
                  │                 │
              Change state      Read state
                  │                 │
                  └────────┬────────┘
                           ↓
                   Domain and ports
                           ↓
                        Adapters
```

CQRS would complement the architecture we've already agreed upon.

| Pattern | Responsibility |
|---|---|
| Modular monolith | Organizes business capabilities |
| Hexagonal architecture | Defines dependency boundaries |
| CQRS | Organizes application operations |
| Dependency injection | Connects implementations |
| OpenTelemetry | Observes execution |
| Domain events | Communicate completed changes |

---

# 2. Identifying Groundly's existing commands and queries

Let's classify our existing functionality first.

## Subjects and materials

| Commands | Queries |
|---|---|
| `CreateSubject` | `ListSubjects` |
| `IndexMaterials` | `GetSubjectOverview` |
| `RemoveMaterial` | `ListMaterials` |
| `RemoveSubject` | `GetMaterial` |
| `RetryFailedMaterials` | `PreviewExtraction` |

## Retrieval and knowledge

| Commands | Queries |
|---|---|
| `InstallModel` | `SearchMaterials` |
| `RemoveModel` | `GetPage` |
| | `GetDocument` |
| | `ListModels` |

Future multiple-representation functionality would introduce operations such as `BuildRepresentation`, `RemoveRepresentation` and `ListRepresentations`.

## Topics and verification

| Commands | Queries |
|---|---|
| `SubmitTopicTree` | `GetOutline` |
| `SubmitQuestions` | `GetTopic` |
| `RemoveQuestions` | `GetTopicSources` |

## Assessment

| Commands | Queries |
|---|---|
| `SubmitAttempt` | `DrawTest` |
| `RecordReviews` | `CheckAnswer` |
| | `GetAttempt` |
| | `GetAttemptHistory` |
| | `GetProgress` |
| | `GetPendingReviews` |

## Agent execution

| Commands | Queries |
|---|---|
| `StartRun` | `GetRunStatus` |
| `CancelRun` | `GetRunQueue` |
| `RemoveQueuedRun` | `ListProviders` |
| | `GetRecentRuns` |

## Sharing, backup and remote access

| Commands | Queries |
|---|---|
| `ImportSubject` | `GetExportInfo` |
| `ExportSubject` | `GetBackupInfo` |
| `CreateBackup` | `InspectRestore` |
| `RestoreBackup` | `GetRestoreStatus` |
| `PairDevice` | `ListDevices` |
| `RevokeDevice` | `GetRemoteStatus` |

This is a proposed classification of existing operations, rather than a list of new APIs we need to implement.

We already have enough distinct use cases for separating commands and queries to provide meaningful organization.

`ExportSubject` illustrates a nuance. It reads the subject but creates an external artifact, so I would classify an export-to-file operation as a command and its metadata preview as a query.

---

# 3. A practical example — submitting a test

Let's examine a real operation directly from our codebase.

## Current implementation

The student submits answers from [TestView.svelte](web/src/lib/views/TestView.svelte#L115).

The request reaches [app.py](groundly/web/app.py#L601), which calls [quiz.submit_attempt()](groundly/agents/quiz.py#L231), which ultimately persists the result through [ProgressStore.add_attempt()](groundly/core/progress.py#L209).

```text
TestView.svelte
       ↓
POST /attempts
       ↓
Validate HTTP request
       ↓
Open subject and stores
       ↓
quiz.submit_attempt()
       ↓
Validate questions
       ↓
Grade answers
       ↓
ProgressStore.add_attempt()
       ↓
Return attempt ID
```

Our frontend subsequently navigates to the attempt result page and retrieves its display data.

**This is already very close to CQRS.**

## Proposed CQRS implementation

```text
assessment/
├── domain/
│   ├── grading.py
│   ├── attempt.py
│   └── errors.py
├── application/
│   ├── commands/
│   │   └── submit_attempt.py
│   └── queries/
│       └── get_attempt.py
├── ports/
│   ├── question_reader.py
│   └── progress_writer.py
└── adapters/
    └── sqlite_progress.py
```

The following snippets illustrate the design.

### Command

```python
@dataclass(frozen=True)
class SubmitAttempt:
    subject: str
    token: str
    topic_id: int | None
    answers: tuple[SubmittedAnswer, ...]
```

### Command handler

```python
class SubmitAttemptHandler:
    def __init__(
        self,
        questions: QuestionReader,
        progress: ProgressWriter,
    ):
        self.questions = questions
        self.progress = progress

    def handle(self, command: SubmitAttempt) -> AttemptId:
        questions = self.questions.for_answers(command.answers)
        graded = grade_answers(questions, command.answers)

        return self.progress.add_attempt(
            command.token,
            command.topic_id,
            graded,
        )
```

### Query

```python
@dataclass(frozen=True)
class GetAttempt:
    subject: str
    attempt_id: int
```

### Query handler

```python
class GetAttemptHandler:
    def __init__(self, attempts: AttemptReader):
        self.attempts = attempts

    def handle(self, query: GetAttempt) -> AttemptView:
        return self.attempts.get_result(query.attempt_id)
```

The command owns the submission workflow. The query owns the information required to display the result.

### Important existing guarantees

Our current implementation uses an attempt token to prevent duplicate submissions.

If a student's request succeeds but the browser loses the response, retrying with the same token returns the existing attempt.

CQRS would need to preserve this behavior, along with validation, subject binding and atomic persistence. A mediator cannot automatically provide those guarantees.

---

# 4. A more interesting example — MCP review operations

Our current [review_answers MCP tool](groundly/mcp/server.py#L204) performs two responsibilities.

Calling it without reviews retrieves pending answers. Calling it with reviews records grading decisions and returns the remaining pending answers.

```text
review_answers()
       │
       ├── No reviews supplied
       │       └── Read pending answers
       │
       └── Reviews supplied
               ├── Record reviews
               └── Read pending answers
```

Under CQRS, the MCP adapter could compose two application operations.

```text
MCP review_answers
        │
        ├── RecordReviews
        │       └── Command handler
        │
        └── GetPendingReviews
                └── Query handler
```

This would allow us to reuse the same operations in a future UI.

For example:

- A student views answers awaiting grading.
- An agent grades answers through MCP.
- The page receives an update.
- The frontend refreshes pending reviews.

The public MCP tool contract can remain unchanged.

However, we must preserve the distinction between a successful write and a failed subsequent read. If the grades were committed and refreshing the pending list failed, the host must avoid repeating the write.

---

# 5. How CQRS would improve the web application

This is where I see the most immediate value.

## Current problem — read operations with excessive responsibilities

Consider [GET /api/runs](groundly/web/app.py#L760).

It currently:

1. Checks request origin.
2. Discovers agent providers.
3. Determines availability.
4. Reads the active run.
5. Reads the queue.
6. Retrieves recent runs.
7. Assembles the response.

Provider discovery can involve probing installed executables.

Meanwhile, the frontend calls this endpoint during attachment and reconnection in [run.svelte.ts](web/src/lib/run.svelte.ts#L298).

These operations have different costs and freshness requirements.

### Under CQRS

We could separate:

```text
ListProviders
GetRunStatus
GetRunQueue
GetRecentRuns
```

The HTTP API can still aggregate them into a single response where appropriate.

The UI could subsequently refresh run state without unnecessarily triggering provider discovery.

That doesn't imply caching security-sensitive launch checks. Queued execution must still revalidate the selected provider immediately before launching.

## Another example — the subject dashboard

Currently, subject and progress information is assembled through several functions.

A future dashboard might require:

```text
Data Structures
├── Material counts
├── Active knowledge representation
├── Mastery
├── Question bank statistics
├── Pending reviews
├── Programming exercise progress
├── Recent agent runs
└── Last indexing status
```

We could introduce one dedicated application query.

```python
@dataclass(frozen=True)
class GetSubjectDashboard:
    subject: str
```

Its result could be a dedicated read model.

```python
@dataclass(frozen=True)
class SubjectDashboard:
    name: str
    materials: int
    topics: int
    questions: int
    mastery: float | None
    pending_reviews: int
    representations: tuple[RepresentationSummary, ...]
```

The query can aggregate information across repositories without constructing the entire domain object graph.

The HTTP adapter would serialize that result.

### Why read models matter

A database model, business model and UI model frequently have different requirements.

| Model | Purpose |
|---|---|
| Persistence model | Efficient durable storage |
| Domain model | Enforce business invariants |
| Read model | Return information needed by a consumer |
| HTTP schema | Define the external API contract |

We should reuse compatible types wherever possible. Introducing four representations of every object would create considerable maintenance overhead.

---

# 6. How CQRS would affect the frontend

We're already using TanStack Query, which fits this direction well.

The proposed correspondence would be:

| Backend | Frontend |
|---|---|
| Query | TanStack Query |
| Command | TanStack Mutation |
| Read model | Typed response |
| Operation notification | Query invalidation |
| Long-running operation | Job status and SSE |
| Domain error | Typed API error |

For example:

```text
SubmitAttempt
      ↓
POST /attempts
      ↓
Command handler
      ↓
Attempt committed
      ↓
Return attempt ID
      ↓
Invalidate progress queries
      ↓
GetAttempt
      ↓
Display results
```

We already perform much of this in the current frontend.

CQRS would give us consistent conventions across future features.

### Future frontend organization

```text
web/src/lib/features/
├── assessment/
│   ├── queries.ts
│   ├── mutations.ts
│   ├── session.svelte.ts
│   └── components/
├── execution/
│   ├── queries.ts
│   ├── mutations.ts
│   ├── stream.ts
│   └── components/
├── knowledge/
│   ├── queries.ts
│   ├── mutations.ts
│   └── components/
└── observability/
    ├── queries.ts
    ├── mutations.ts
    └── components/
```

I would keep our generated OpenAPI client and avoid introducing a separate frontend command bus.

---

# 7. CQRS and long-running operations

This is especially important for Groundly.

Many commands can take seconds, minutes or potentially hours.

| Command | Expected lifetime |
|---|---|
| Submit attempt | Short transaction |
| Remove question | Short transaction |
| Cancel run | Short control operation |
| Start agent run | Background execution |
| Index materials | Long-running |
| Install model | Long-running |
| Build MeMo representation | Potentially very long-running |
| Run programming submission | Bounded execution |
| Run experiment | Potentially very long-running |

We need to distinguish **accepting a command from completing its work**.

For example:

```text
BuildRepresentation
         │
         ↓
Validate configuration
         │
         ↓
Create and schedule job
         │
         ↓
Return JobId
```

The execution continues independently.

```text
Representation job
├── Extract materials
├── Build representation
├── Validate artifacts
├── Commit representation
└── Report completion
```

The frontend can use:

```text
GetJobStatus
GetJobHistory
CancelJob
```

And subscribe to progress through SSE.

This raises a future architectural opportunity for shared job management.

Currently, we already have:

- The agent run queue.
- Backup and restore jobs.
- Indexing progress.
- Model installation progress.

Eventually, we could unify their externally observable lifecycle while preserving their individual execution implementations.

```text
Job
├── ID
├── Kind
├── Status
├── Started at
├── Finished at
├── Progress
├── Cancellation capability
├── Outcome
└── Trace ID
```

I would keep the specialized schedulers and resource policies independent initially.

CQRS can provide consistent control and inspection operations without forcing every workload through one universal queue.

---

# 8. CQRS and events

There are three concepts I would distinguish explicitly.

| Concept | Meaning | Example |
|---|---|---|
| Command | Request a change | `SubmitQuestions` |
| Query | Request information | `GetQuestionBank` |
| Event | Report something that happened | `QuestionsAccepted` |

A command has one responsible handler.

An event can have zero or multiple interested consumers.

### Example

```text
SubmitQuestions
       │
       ↓
Verification
       │
       ↓
Atomic database commit
       │
       ↓
QuestionsAccepted
       │
       ├── Activity notification
       ├── UI refresh
       └── Operational observation
```

This could simplify some of our existing UI synchronization logic.

However, three event families should remain distinguishable.

| Event family | Purpose |
|---|---|
| Domain events | Questions accepted, attempt recorded |
| Execution events | Agent started, tool called, output received |
| Telemetry events | Span started, model inference completed |

We already have execution events in [driver.py](groundly/web/driver.py).

I would avoid combining all three into a single unrestricted event bus. Their reliability, ordering, privacy and retention requirements differ.

For example, losing a telemetry event is acceptable. Losing the only record of a committed grade isn't.

---

# 9. CQRS and OpenTelemetry

CQRS provides a useful place to instrument application operations consistently.

If we eventually introduce a mediator, its middleware could surround each operation.

```text
Command or query
        │
        ↓
Trace middleware
        │
        ↓
Operation handler
        │
        ├── Domain processing
        ├── Model inference
        └── Storage
```

A future trace inspector could display:

```text
SubmitQuestions                         842 ms
├── ValidateStructure                     2 ms
├── CheckDuplicates                       4 ms
├── RetrieveEvidence                    758 ms
│   ├── EncodeQueries                   218 ms
│   ├── DenseSearch                      32 ms
│   ├── SparseSearch                     41 ms
│   ├── BM25Search                        9 ms
│   └── Fusion                            3 ms
└── PersistQuestions                     12 ms
```

These are illustrative timings.

Commands and queries provide consistent root operation names. Internal instrumentation still needs to capture the computational stages.

Groundly's privacy constraints would remain applicable. The instrumentation should never automatically record serialized command payloads, answers, course text or source code.

---

# 10. CQRS in computational pipelines

We need to be particularly careful here.

Consider classic retrieval.

```text
SearchMaterials
       ↓
Encode query
       ↓
Execute channels
       ↓
Fuse results
       ↓
Rerank
       ↓
Return cited hits
```

We could turn every step into a mediated operation.

```python
await mediator.send(EncodeQuery(...))
await mediator.send(DenseSearch(...))
await mediator.send(SparseSearch(...))
await mediator.send(FuseResults(...))
await mediator.send(RerankResults(...))
```

I would strongly discourage this.

It introduces unnecessary dispatch overhead, makes batching more complicated and obscures the algorithm.

Instead, introduce one application query.

```python
class SearchMaterialsHandler:
    def handle(self, query: SearchMaterials):
        return self.pipeline.search(
            query.text,
            query.strategy,
        )
```

The computational pipeline remains ordinary Python.

The same applies to:

- OCR processing.
- Chunking.
- Embedding.
- Model inference.
- Verification rules.
- Sandbox execution.
- Mastery calculation.

**CQRS should organize application use cases. Domain algorithms should remain directly callable.**

---

# 11. The different levels of CQRS we could adopt

There are several substantially different implementation choices.

## Level 1 — Logical CQRS

Organize operations into commands and queries using ordinary Python functions.

```text
assessment/
└── application/
    ├── commands.py
    └── queries.py
```

```python
submit_attempt(...)
record_reviews(...)

get_history(...)
get_progress(...)
```

### Advantages

- Minimal migration.
- No framework.
- Easy debugging.
- Straightforward tests.

### Disadvantages

- Less standardized input contracts.
- Cross-cutting instrumentation requires deliberate organization.
- Operation discovery relies on naming conventions.

---

## Level 2 — Typed CQRS with direct handlers

Give application operations explicit types and handlers where they add value.

```text
assessment/
└── application/
    ├── commands/
    │   ├── submit_attempt.py
    │   └── record_reviews.py
    └── queries/
        ├── get_history.py
        └── get_progress.py
```

Invocation:

```python
result = submit_attempt.handle(
    SubmitAttempt(
        subject=subject,
        token=token,
        answers=answers,
    )
)
```

### Advantages

- Explicit contracts.
- Predictable module structure.
- Easy host reuse.
- Clear dependencies.
- Framework-independent.
- Straightforward testing.

### Disadvantages

- More classes and files.
- Some repetitive construction.
- Common middleware requires additional organization.

---

## Level 3 — Typed CQRS with a mediator

Operations are dispatched through a mediator.

```python
result = await mediator.send(
    SubmitAttempt(
        subject=subject,
        token=token,
        answers=answers,
    )
)
```

The mediator resolves and invokes the corresponding handler.

```text
Mediator
├── SubmitAttempt → SubmitAttemptHandler
├── GetHistory → GetHistoryHandler
├── IndexMaterials → IndexMaterialsHandler
├── SearchMaterials → SearchMaterialsHandler
└── StartRun → StartRunHandler
```

Possible frameworks include [python-cqrs](https://github.com/pypatterns/python-cqrs) and [Mediary](https://pypi.org/project/mediary/).

### Advantages

- Standard dispatch mechanism.
- Central middleware.
- Consistent tracing opportunities.
- Reduced handler construction in hosts.
- Integration with dependency injection containers.

### Disadvantages

- Less direct call graphs.
- Additional registration.
- Framework lifecycle requirements.
- Potential import-time overhead.
- More complicated synchronous and asynchronous interoperability.

A particularly important consideration for us is that the CLI and computational modules currently use substantial synchronous code. We shouldn't introduce async wrappers throughout the application merely to accommodate a mediator.

---

## Level 4 — CQRS with persistent read projections

Introduce dedicated query-optimized tables or views maintained as the application changes.

For example:

```text
Write tables
├── questions
├── attempts
└── answers

Read projections
├── subject_dashboard
├── topic_mastery_summary
└── assessment_statistics
```

This could improve performance if large subjects make dashboard queries expensive.

It also introduces synchronization, rebuilding and stale-data concerns.

I would defer this until we measure an actual problem. Ordinary SQLite queries and views may be sufficient.

---

## Level 5 — CQRS with event sourcing

State changes are represented through a persistent event history.

```text
SubjectCreated
MaterialsIndexed
TopicTreeCreated
QuestionsAccepted
AttemptSubmitted
AnswerReviewed
```

Application state can be reconstructed from those events.

This would fundamentally change our storage, backup, restoration, migration and privacy architecture.

I see little justification for it in Groundly today.

---

# 12. Comparing the options

| Capability | Level 1 | Level 2 | Level 3 | Level 4 | Level 5 |
|---|---|---|---|---|---|
| Separate commands and queries | ✓ | ✓ | ✓ | ✓ | ✓ |
| Explicit operation types | Optional | ✓ | ✓ | Optional | Optional |
| Dedicated handlers | Optional | ✓ | ✓ | Optional | Optional |
| Mediator | — | — | ✓ | Optional | Optional |
| Central middleware | Manual | Manual | ✓ | Optional | Optional |
| Dedicated read storage | — | — | — | ✓ | Optional |
| Event-based source of truth | — | — | — | — | ✓ |
| Migration complexity | Low | Medium | Medium–high | High | Very high |
| Groundly fit today | Good | Excellent | Promising | Limited | Poor |

Levels 4 and 5 are independent architectural extensions. We could introduce projections later without adopting a mediator or event sourcing.

# 13. My recommendation for Groundly

I would adopt **Level 2 — typed CQRS with direct handlers** as our application architecture.

I'd establish the following rules across every business module.

1. Commands express intentional state changes.
2. Queries retrieve information without changing authoritative business state.
3. Application operations expose typed inputs and results where useful.
4. Each operation has one responsible handler.
5. Hosts share application operations while retaining their own authentication and exposure rules.
6. Internal domain algorithms remain ordinary Python functions and services.
7. Atomic writes retain one transaction owner.
8. Long-running commands can return job identifiers or execution receipts.
9. Domain events are introduced selectively for independent reactions.
10. The existing SQLite storage remains authoritative.

We could adopt a mediator later while retaining the same command and query types.

## What adopting Level 2 would mean for our standardized architecture

```text
feature/
├── __init__.py
├── domain/
│   ├── models.py
│   ├── rules.py
│   ├── events.py
│   └── errors.py
├── application/
│   ├── commands/
│   │   └── operation.py
│   └── queries/
│       └── operation.py
├── ports/
│   ├── inbound.py
│   └── outbound.py
└── adapters/
```

The command and query types themselves can serve as part of the inbound contract, avoiding redundant interface definitions.

This gives us a consistent architecture without requiring a CQRS framework or Dishka immediately.

---

# The decision I'd like us to examine next

The most consequential remaining choice is **Level 2 versus Level 3**.

Consider the difference in host implementation.

### Level 2 — Direct handlers

```python
result = handler.handle(SearchMaterials(...))
```

### Level 3 — Mediator

```python
result = await mediator.send(SearchMaterials(...))
```

The second approach becomes attractive when we want consistent OpenTelemetry instrumentation, operation metrics, validation and event dispatch across dozens of application operations.

The first preserves explicit dependencies and straightforward execution paths, which are particularly useful in Groundly's mixed CLI, MCP and web runtime.

**Would you prefer to standardize on direct typed handlers, or should we investigate a mediator-based architecture in more depth before deciding?**

I'd keep Dishka undecided until we settle this. A mediator could materially change the value of introducing a dependency injection container.

*This assessment is based on the current implementation and existing contracts. No code was changed, and the mediator frameworks haven't been benchmarked against Groundly's runtime.*

> the issue is that the system is not inherently high concurrency as there is a single tenant, its not high performance (except for the indexing which is the most taxing). so maintainability and extensibility are the main targets right now. does level 3 or even cqrs add something to our system that helps with the future extension of it? like decoupling?

That's a good distinction, and it changes how I would evaluate CQRS for Groundly.

**We should evaluate CQRS primarily as a maintainability pattern, independently of its scalability benefits.**

Groundly is a single-user, local-first application. Our architectural challenges are predominantly:

- Adding new capabilities without modifying existing ones.
- Supporting interchangeable implementations.
- Keeping CLI, MCP and UI behavior consistent.
- Maintaining understandable execution paths.
- Preventing implementation details from leaking across modules.
- Making experimentation inexpensive.
- Avoiding large, increasingly interconnected files.

Let's examine what CQRS actually contributes to those goals.

# 1. What kind of decoupling does each pattern provide?

We've discussed multiple architectural patterns that solve different coupling problems.

| Pattern | What it decouples | Value for Groundly |
|---|---|---|
| Modular monolith | Business capabilities from each other | Very high |
| Hexagonal architecture | Business logic from implementations | Very high |
| Dependency injection | Dependency construction from usage | Very high |
| Strategy pattern | Algorithms from their selection | Very high |
| CQRS | Read workflows from write workflows | Medium |
| Mediator | Callers from operation handlers | Medium–high |
| Domain events | Producers from interested consumers | High, selectively |
| Event sourcing | Current state from its historical reconstruction | Low |

The important distinction is that **CQRS and the mediator pattern are independent**.

We can adopt a mediator without CQRS. We can adopt CQRS without a mediator. We can also use typed application operations without either.

# 2. What CQRS would genuinely improve

## A. Independent evolution of application workflows

Consider our existing `quiz.py`.

```text
quiz.py
├── mastery()
├── subject_card()
├── draw()
├── check_answer()
├── submit_attempt()
├── attempt_result()
├── attempt_history()
├── progress_report()
├── pending_reviews()
└── record_reviews()
```

Imagine extending Groundly with:

- Programming exercises.
- Exam simulations.
- Timed assessments.
- Adaptive tests.
- Detailed performance statistics.
- Historical mastery charts.
- Exercise recommendations.

We could eventually have a 2,000-line assessment service.

CQRS encourages independent application operations.

```text
assessment/
├── application/
│   ├── commands/
│   │   ├── submit_attempt.py
│   │   ├── record_reviews.py
│   │   ├── submit_solution.py
│   │   └── finish_exam.py
│   └── queries/
│       ├── draw_test.py
│       ├── get_attempt.py
│       ├── get_history.py
│       ├── get_mastery.py
│       └── get_statistics.py
```

Adding statistics would generally involve adding a new query without changing the submission workflow.

That's a maintainability benefit even with a single student.

**However, vertical slice architecture already provides much of this benefit.**

CQRS adds the explicit distinction between reads and writes.

## B. Independent UI evolution

Suppose we want to build an extensive analytics page.

The UI needs:

- Average score by topic.
- Improvement over time.
- Frequently missed questions.
- Time spent studying.
- Comparison between knowledge representations.
- Programming exercise success rates.

These are fundamentally different concerns from grading answers.

With CQRS, a developer can create specialized read models without modifying the domain objects responsible for grading.

This is especially useful as our Svelte UI grows.

## C. Explicit side effects

When reading a piece of code, I would like to know immediately whether it:

- Retrieves information.
- Changes student data.
- Starts an expensive operation.
- Triggers an external agent.
- Installs a model.

Consider:

```python
assessment.review_answers(...)
```

Compared with:

```python
GetPendingReviews(...)
RecordReviews(...)
```

This is a small but meaningful improvement in discoverability.

It also helps us reason about MCP permissions and which operations can be safely retried.

A query can still be computationally expensive or initiate model loading, so the classification alone doesn't establish that retrying it is appropriate.

---

# 3. What CQRS would contribute very little to

Let's consider adding a new OCR engine.

With our existing proposed hexagonal architecture:

```text
ingestion/
├── ports/
│   └── document_reader.py
└── adapters/
    └── readers/
        ├── docling.py
        └── new_reader.py
```

We implement the reader, register it and test it.

CQRS contributes very little to this particular extension.

The same applies to many of our primary future capabilities.

| Future extension | Most useful pattern | CQRS contribution |
|---|---|---|
| Alternative OCR | Ports and adapters | Low |
| New embedding model | Strategy + dependency injection | Low |
| Alternative reranker | Strategy | Low |
| Weighted fusion | Strategy | Low |
| MeMo | Capability abstraction | Medium |
| New ACP provider | Adapter + registry | Low |
| Additional programming language | Adapter + registry | Low |
| New question type | Domain modeling + Strategy | Medium |
| New dashboard | Dedicated read models | High |
| New assessment workflow | Vertical slices | High |
| Trace inspector | Dedicated read models | High |
| Experiment comparison | Queries and read models | High |

This is why I wouldn't consider CQRS the primary pattern responsible for Groundly's extensibility.

That responsibility belongs mostly to our module boundaries, interfaces and implementation strategies.

---

# 4. What Level 3 actually adds — the mediator pattern

This is arguably the more interesting discussion for our application.

A mediator changes how application operations are invoked.

## Without a mediator

A host directly receives its dependencies.

```python
class AssessmentController:
    def __init__(
        self,
        submit_attempt: SubmitAttemptHandler,
        get_history: GetHistoryHandler,
        get_attempt: GetAttemptHandler,
        get_progress: GetProgressHandler,
    ): ...
```

It then invokes a specific handler.

```python
result = self.get_history.handle(query)
```

## With a mediator

The host receives a single dispatching dependency.

```python
class AssessmentController:
    def __init__(self, mediator: Mediator):
        self.mediator = mediator
```

It dispatches operations.

```python
result = await self.mediator.send(GetHistory(subject="algorithms"))
```

The mediator resolves the handler.

```text
                 Mediator
                    │
    ┌───────────────┼────────────────┐
    ↓               ↓                ↓
GetHistory     SubmitAttempt    GetProgress
    ↓               ↓                ↓
 Handler         Handler          Handler
```

The host knows the application contract without needing to know which handler executes it.

### But how much decoupling is that really?

The host still depends on:

- The operation's input type.
- Its result type.
- Its error semantics.
- The meaning of the operation.

It loses the direct dependency on the handler implementation and its construction.

A well-designed public application interface already achieves much of that.

There is also a disadvantage. A handler dependency is visible in a function signature, while calls routed through a mediator require navigating the registration mechanism.

For developers and AI coding agents, explicit dependencies can make the codebase significantly easier to understand.

---

# 5. Where a mediator becomes genuinely powerful

I see three meaningful opportunities for Groundly.

## A. Cross-cutting behavior

Imagine we want every application operation to support:

- OpenTelemetry instrumentation.
- Duration measurement.
- Structured error classification.
- Cancellation context.
- Operation identification.
- Sanitized diagnostic metadata.

Without a common dispatch mechanism, we might repeat instrumentation across handlers.

```python
def submit_attempt(command):
    with tracer.operation("submit_attempt"):
        ...
```

```python
def index_materials(command):
    with tracer.operation("index_materials"):
        ...
```

```python
def search_materials(query):
    with tracer.operation("search_materials"):
        ...
```

With mediator middleware:

```text
Incoming operation
        ↓
Tracing middleware
        ↓
Error classification
        ↓
Handler
```

Adding new operations automatically gives them common instrumentation.

This is a real extension benefit.

For example, Phase 2 could instrument application operations centrally while individual domain modules provide more detailed computational spans.

Although decorators can achieve similar results without introducing a mediator.

## B. A consistent application API across hosts

Groundly is somewhat unusual because we have three primary interfaces.

```text
CLI ──────┐
MCP ──────┼──→ Application operations
Web ──────┘
```

A mediator could become a consistent internal application API.

For example:

```python
SearchMaterials(
    subject="algorithms",
    query="Dijkstra",
    top_k=8,
)
```

Any authorized host could dispatch that operation through the same mechanism.

A future Tauri application, automated benchmark or experiment runner could also use the same application API through its appropriate integration.

This becomes interesting if the number of shared operations grows substantially.

However, we should preserve host-specific authorization. Having a registered command must never mean it is automatically exposed through MCP or the web API.

## C. Adding reactions without modifying the original workflow

This is where I see the greatest potential for decoupling.

Consider what happens when a student completes an assessment.

Today, the primary operation is saving the attempt and returning its ID.

In the future, we might want to:

- Refresh mastery statistics.
- Update a study streak.
- Update an achievement.
- Record a learning activity.
- Notify connected pages.
- Schedule a review suggestion.

Without independent notifications, we could end up with:

```python
def submit_attempt(...):
    attempt = save_attempt(...)
    update_mastery(attempt)
    update_streak(attempt)
    update_achievements(attempt)
    notify_ui(attempt)
    update_recommendations(attempt)
    return attempt
```

Every new functionality requires modifying the submission handler.

With domain events:

```python
def submit_attempt(...):
    attempt = save_attempt(...)
    events.publish(AttemptSubmitted(attempt.id))
    return attempt
```

Other features independently react.

```text
                   AttemptSubmitted
                          │
        ┌─────────┬───────┴────────┬──────────┐
        ↓         ↓                ↓          ↓
    Activity    Streaks       Achievements   UI
```

This follows the Open/Closed Principle particularly well.

Adding a future achievements feature could require adding an event subscriber without modifying the assessment workflow.

But we'll need to distinguish optional reactions from required durable state. Essential learning records and grading decisions need transactional guarantees. Derived information can often be recomputed from authoritative records.

**This benefit comes primarily from domain events, independently of CQRS.**

---

# 6. Testing future extensions against the architecture

Let's simulate several real changes we might make over the next year.

## Scenario 1 — Add a new OCR engine

Required changes:

```text
+ ingestion/adapters/readers/new_reader.py
+ reader registration
+ configuration
+ contract tests
```

| Pattern | Benefit |
|---|---|
| Hexagonal | Very high |
| Registry | Very high |
| CQRS | Minimal |
| Mediator | Minimal |
| Events | Minimal |

## Scenario 2 — Add a programming assessment

Required changes:

```text
+ programming/
+ programming/application/submit_solution.py
+ programming/application/get_submission.py
+ programming/ports/sandbox.py
+ programming/adapters/...
+ assessment integration
+ UI components
```

| Pattern | Benefit |
|---|---|
| Hexagonal | Very high |
| Vertical slices | Very high |
| CQRS | High |
| Mediator | Medium |
| Events | High |

## Scenario 3 — Add a new knowledge representation

Required changes:

```text
+ New knowledge backend
+ Representation construction
+ Representation configuration
+ Persistence of new artifacts
+ Capability registration
+ Compatibility validation
```

| Pattern | Benefit |
|---|---|
| Hexagonal | Very high |
| Strategy | Very high |
| Registry | Very high |
| CQRS | Medium |
| Mediator | Low |
| Events | Medium |

## Scenario 4 — Add an analytics dashboard

Required changes:

```text
+ GetLearningAnalytics
+ GetTopicPerformance
+ GetHistoricalMastery
+ Dashboard read models
+ UI views
```

| Pattern | Benefit |
|---|---|
| CQRS | Very high |
| Vertical slices | High |
| Mediator | Medium |
| Events | Optional |
| Strategy | Minimal |

## Scenario 5 — Add local observability

| Pattern | Benefit |
|---|---|
| Hexagonal | High |
| CQRS | Medium |
| Mediator middleware | High |
| Domain events | Medium |
| Explicit instrumentation | Very high |

This illustrates that no single pattern solves our entire extension problem.

---

# 7. Another approach — use-case-oriented architecture

I think there is an alternative between traditional services and a formal CQRS framework that deserves consideration.

We can organize Groundly around **explicit application use cases**, with lightweight command/query separation.

```text
assessment/
├── domain/
│   ├── grading.py
│   └── mastery.py
├── application/
│   ├── submit_attempt.py
│   ├── record_reviews.py
│   ├── get_history.py
│   ├── get_progress.py
│   └── draw_test.py
├── ports/
│   ├── questions.py
│   └── progress.py
└── adapters/
    └── sqlite.py
```

Each use case is independently understandable.

```python
class SubmitAttempt:
    def __init__(
        self,
        questions: QuestionReader,
        progress: ProgressWriter,
    ):
        self.questions = questions
        self.progress = progress

    def execute(self, request: SubmitAttemptRequest) -> AttemptId: ...
```

The host invokes it directly.

```python
attempt_id = submit_attempt.execute(request)
```

We gain:

- Explicit application operations.
- Narrow dependencies.
- Independent extension points.
- Straightforward tests.
- Discoverable call paths.
- Simple cross-host reuse.
- No mediator requirement.

We can still classify use cases as commands and queries and organize them into separate directories.

This is essentially adopting the beneficial parts of CQRS without making dispatch infrastructure central to the system.

---

# 8. Comparing our realistic options

| Quality | Traditional services | Typed use cases | CQRS + mediator |
|---|---|---|---|
| Ease of understanding | High | Very high | Medium |
| Feature extensibility | Medium | Very high | Very high |
| Implementation replacement | Depends on ports | Excellent | Excellent |
| Explicit dependencies | High | Very high | Medium |
| Cross-host reuse | High | Excellent | Excellent |
| Central instrumentation | Manual | Decorators | Middleware |
| Debugging | Easy | Easy | More indirect |
| Boilerplate | Low | Medium | Medium–high |
| AI-assisted navigation | Good | Excellent | Depends on registration |
| Framework dependence | None | None | Likely |
| Suitability for Groundly | Good | Excellent | Good |

# 9. My revised recommendation

Given that maintainability and extensibility are your primary goals, I would prioritize the following.

| Pattern | Decision |
|---|---|
| Hexagonal architecture | Adopt |
| Uniform module structure | Adopt |
| Consumer-owned outbound interfaces | Adopt |
| Typed application use cases | Adopt |
| Logical command/query separation | Adopt |
| Dedicated read models | Adopt where useful |
| Strategy pattern | Adopt for interchangeable algorithms |
| Explicit capability registries | Adopt |
| Domain events | Adopt selectively |
| Mediator | Defer |
| Dedicated CQRS framework | Defer |
| Event sourcing | Skip |
| Separate read/write databases | Skip |

I'd keep the following module structure.

```text
feature/
├── domain/
│   ├── models.py
│   ├── rules.py
│   ├── events.py
│   └── errors.py
├── application/
│   ├── commands/
│   └── queries/
├── ports/
│   ├── inbound.py
│   └── outbound.py
└── adapters/
```

The application operations would remain directly callable. We won't need a separate command class, handler class, result class and abstract interface for every trivial function.

A future mediator could be introduced around those operations if common middleware requirements justify it.

---

## My biggest takeaway for Groundly

I think our most valuable architectural investment for future extension is the combination of these three patterns:

```text
Ports and adapters
    → Replace implementations

Vertical application use cases
    → Add functionality independently

Domain events
    → Add reactions independently
```

Together, they address most of the decoupling we actually need.

CQRS gives us an additional organizational convention. A mediator gives us a standardized dispatch and middleware mechanism.

Neither is necessary to achieve those three fundamental benefits.

**I would proceed with lightweight CQRS through typed, directly callable use cases, and investigate domain events next.** I suspect selective domain events will give Groundly considerably more extensibility than introducing a mediator framework at this stage.

Do you agree with that direction, or is the automatic middleware and centralized dispatch offered by Level 3 something you'd particularly like to retain?

*This is an architectural assessment based on the existing code and planned extensions. No implementation changes or framework installations were made.*

> lets go with said mediator and cqrs, if we are going full on refactoring at least lets make it good

<details><summary>1 previous message</summary>

> I’ll take typed CQRS with a mediator as decided and check how the candidate libraries handle Groundly’s synchronous CLI and MCP tools alongside the async web runtime. Dishka can stay open.
</details>

Agreed. **We'll adopt Level 3 — typed CQRS with an in-process mediator.**

Given that we're undertaking a substantial refactor, we can establish a consistent application architecture that future functionality follows from the beginning.

The main justification is maintainability, extensibility and centralized application behavior. Groundly's concurrency requirements remain modest.

# Updated architecture

```text
        CLI            MCP             Web UI
         │              │                │
         └──────────────┼────────────────┘
                        ↓
                 Application API
                        │
                    Mediator
                        │
              ┌─────────────────────┐
              │ Operation context   │
              │ Validation          │
              │ OpenTelemetry       │
              │ Error classification│
              └─────────────────────┘
                        │
                ┌───────┴───────┐
                ↓               ↓
             Commands         Queries
                │               │
                └───────┬───────┘
                        ↓
                Business modules
                        │
                  Outbound ports
                        │
                     Adapters
                        │
                  Infrastructure
```

## 1. Rules for our CQRS implementation

I would establish these architectural conventions.

| Rule | Decision |
|---|---|
| Public application operations | Typed commands and queries |
| Dispatch | Shared in-process mediator |
| Command handlers | One responsible handler per command |
| Query handlers | One responsible handler per query |
| Notifications | Zero or more subscribers |
| Internal algorithms | Direct Python calls |
| Transactions | Explicitly owned by atomic operations |
| Long-running operations | Dedicated execution lifecycle |
| Read models | Specialized where beneficial |
| Persistence | Existing SQLite architecture |
| Event sourcing | Excluded |
| External message brokers | Excluded |
| Automatic retries | No blanket retries for commands |

Host-specific authentication, MCP permissions and HTTP validation remain outside the mediator where appropriate.

## 2. Standardized business module structure

We can now refine our agreed structure.

```text
assessment/
├── __init__.py
│
├── domain/
│   ├── models.py
│   ├── grading.py
│   ├── mastery.py
│   ├── events.py
│   └── errors.py
│
├── application/
│   ├── commands/
│   │   ├── submit_attempt.py
│   │   └── record_reviews.py
│   ├── queries/
│   │   ├── draw_test.py
│   │   ├── get_attempt.py
│   │   ├── get_history.py
│   │   └── get_progress.py
│   └── handlers/
│       └── notifications.py
│
├── ports/
│   ├── questions.py
│   └── progress.py
│
└── adapters/
    ├── sqlite_questions.py
    └── sqlite_progress.py
```

Each command or query file would contain its input contract, handler and operation-specific result where required.

This keeps related code together and avoids navigating three separate directories to understand one operation.

The command and query contracts themselves form the public inbound interface.

## 3. Where the mediator lives

```text
groundly/
├── application/
│   ├── mediator.py
│   ├── context.py
│   └── middleware/
│       ├── tracing.py
│       ├── validation.py
│       └── errors.py
│
├── bootstrap/
│   ├── runtime.py
│   ├── providers.py
│   └── registration.py
│
├── ingestion/
├── retrieval/
├── assessment/
├── verification/
├── execution/
└── ...
```

One important constraint I'd introduce is keeping the mediator framework behind a small integration boundary.

Business rules shouldn't depend on which mediator package we selected. This preserves our ability to replace the framework later.

## 4. What this enables

Imagine adding a new operation in the future.

```python
@dataclass(frozen=True)
class CompareRepresentations:
    subject: str
    representation_ids: tuple[str, ...]
    dataset_id: str
```

Once its handler is registered, authorized hosts can invoke the operation through the same application API.

```python
result = await mediator.send(
    CompareRepresentations(
        subject="algorithms",
        representation_ids=("rag-default", "memo"),
        dataset_id="exam-questions",
    )
)
```

It could automatically participate in:

- Application tracing.
- Operation identification.
- Standard error classification.
- Validation.
- Cancellation context.
- Diagnostic measurements.

That consistency is the primary benefit we're choosing Level 3 for.

# 5. Our next decision — mediator implementation

I would now evaluate three candidates before deciding on Dishka.

| | [python-cqrs](https://github.com/pypatterns/python-cqrs) | [Mediary](https://pypi.org/project/mediary/) | Internal mediator |
|---|---|---|---|
| Typed dispatch | Yes | Yes | Implemented locally |
| Middleware | Built in | Built in | Implemented locally |
| Notifications | Built in | Built in | Implemented locally |
| Dependency injection | Integrations | Integrations | Our choice |
| Streaming | Supported | Supported | Optional |
| Framework complexity | Higher | Lower | Initially low |
| Maintenance responsibility | External | External | Groundly |
| Control over execution | Moderate | Moderate | Complete |

There's one significant compatibility consideration.

**Our current CLI, MCP tools and computational services are predominantly synchronous.** Both external libraries emphasize asynchronous dispatch in their documentation. We need to examine their actual support for synchronous handlers, thread execution, lazy imports and event-loop integration.

We should also consider whether an internal mediator would be sufficiently small and transparent for our needs.

---

# Architecture decision register

| Decision | Status |
|---|---|
| Single student-facing application | ✅ Agreed |
| Explicit startup | ✅ Agreed |
| Multiple representations per subject | ✅ Agreed |
| Modular monolith | ✅ Agreed |
| Uniform architectural layers | ✅ Agreed |
| Hexagonal architecture | ✅ Agreed |
| Provider-owned inbound contracts | ✅ Agreed |
| Consumer-owned outbound contracts | ✅ Agreed |
| Feature adapters + shared infrastructure | ✅ Agreed |
| Typed CQRS | ✅ Agreed |
| In-process mediator | ✅ Agreed |
| Mediator implementation | Next |
| Dependency injection framework | Pending |
| Domain event architecture | Pending |
| Architecture enforcement | Pending |

**I suggest we compare python-cqrs, Mediary and a small internal mediator next**, including what implementing the same existing Groundly operation would look like in each approach. That should give us enough evidence to decide whether an external framework and Dishka are justified.

*The architecture is agreed in our discussion. No repository changes or dependency installations have been made. Framework compatibility remains to be validated.*

> lets compare them python-cqrs and mediary, leave the small internal mediator

<details><summary>1 previous message</summary>

> I’ll compare only `python-cqrs` and `Mediary`, using Groundly’s synchronous CLI and MCP tools, async web routes, and tracing requirements as the deciding cases. I’ll check the published packages as well as the docs.
</details>

I've compared both frameworks against our current architecture, including inspecting their published Python distributions and implementation source.

**My initial preference is Mediary.** It aligns particularly well with our existing synchronous Python code, lightweight architecture and planned OpenTelemetry integration. However, python-cqrs has some meaningful advantages in maturity and advanced workflow support.

Let's examine them properly.

# 1. Framework overview

| | [python-cqrs](https://github.com/pypatterns/python-cqrs) | [Mediary](https://github.com/codeonym-oss/mediary) |
|---|---|---|
| Current published version | 5.6.0 | 0.4.0 |
| Minimum Python | 3.10 | 3.11 |
| Published releases | 75 | 6 |
| Required runtime dependencies | 4 | **0** |
| Typed requests | Yes | Yes |
| Explicit CQRS vocabulary | Request-based | Commands, queries, events |
| Synchronous handlers | Requires adaptation | Native support |
| Asynchronous handlers | Yes | Yes |
| Middleware | Yes | Yes |
| Notifications | Yes | Yes |
| Streaming | Yes | Yes |
| Dishka integration | Yes | Yes |
| OpenTelemetry integration | Custom middleware | Built-in optional extension |
| Event outbox | Yes | No equivalent built-in subsystem identified |
| Sagas | Yes | No equivalent built-in subsystem identified |
| Testing utilities | Yes | Yes |
| API maturity | Higher | Early-stage |

Sources: [python-cqrs 5.6.0](https://pypi.org/project/python-cqrs/5.6.0/), [Mediary 0.4.0](https://pypi.org/project/mediary/0.4.0/), published package metadata and source.

Both support our project's Python version requirements.

---

# 2. Their architectural philosophies

## python-cqrs

A comprehensive event-driven application framework.

```text
python-cqrs
├── Request mediator
├── Streaming mediator
├── Event mediator
├── Saga mediator
├── Middleware
├── Dependency injection
├── Event processing
├── Outbox
├── Inbox
├── Message brokers
├── Circuit breakers
└── Testing utilities
```

It provides infrastructure for applications that might eventually need distributed event processing, persistent notifications and complex multi-step workflows.

[Official documentation](https://mkdocs.python-cqrs.dev/latest/)

## Mediary

A more focused mediator library.

```text
Mediary
├── Requests
├── Commands
├── Queries
├── Events
├── Streams
├── Handlers
├── Pipeline behaviors
├── Dependency resolution
├── Integrations
└── Testing utilities
```

Its focus is typed request dispatch, extensible handler pipelines and notifications.

[Official documentation](https://docs.codeonym.work/projects/mediary/)

### How this relates to Groundly

We have already decided against:

- Distributed services by default.
- External message brokers.
- Event sourcing.
- Separate read and write databases.
- Persistent background daemons.

That reduces the immediate value of several advanced python-cqrs capabilities.

---

# 3. Defining commands and queries

Let's implement the same conceptual Groundly operation in both frameworks.

These are illustrative examples based on their published APIs.

## python-cqrs

```python
from dataclasses import dataclass

from cqrs import Request, RequestHandler


@dataclass(frozen=True)
class SearchMaterials(Request[list[Hit]]):
    subject: str
    query: str
    top_k: int


class SearchMaterialsHandler(RequestHandler[SearchMaterials]):
    def __init__(self, retrieval: RetrievalService):
        self.retrieval = retrieval

    async def handle(self, request: SearchMaterials):
        return await asyncio.to_thread(
            self.retrieval.search,
            request.subject,
            request.query,
            request.top_k,
        )
```

Invocation:

```python
hits = await mediator.send(SearchMaterials("Algorithms", "Dijkstra", 8))
```

Commands and queries use the same underlying request mechanism. Their distinction can be expressed through our own conventions.

## Mediary

```python
from dataclasses import dataclass

from mediary.cqrs import Query


@dataclass(frozen=True)
class SearchMaterials(Query[list[Hit]]):
    subject: str
    query: str
    top_k: int


class SearchMaterialsHandler:
    def __init__(self, retrieval: RetrievalService):
        self.retrieval = retrieval

    def handle(self, request: SearchMaterials) -> list[Hit]:
        return self.retrieval.search(
            request.subject,
            request.query,
            request.top_k,
        )
```

Invocation:

```python
hits = await mediator.send(SearchMaterials("Algorithms", "Dijkstra", 8))
```

Mediary also provides explicit CQRS decorators and function-based handlers.

### The difference

Mediary allows us to express the operational distinction directly.

```text
Command[AttemptId]
Query[list[Hit]]
Event
StreamQuery[...]
```

That provides a useful vocabulary for the standardized architecture we've chosen.

**Winner for Groundly: Mediary.**

---

# 4. Synchronous and asynchronous execution

This is one of the most consequential differences.

Groundly currently has a mixed runtime.

| Existing component | Execution model |
|---|---|
| CLI commands | Synchronous |
| MCP tools | Predominantly synchronous |
| SQLite | Synchronous |
| Retrieval | Synchronous |
| Embedding | Synchronous |
| OCR | Synchronous worker |
| FastAPI | Mixed |
| Agent runner | Threads and async integration |
| ACP communication | Asynchronous |
| SSE | Asynchronous |

## python-cqrs

I inspected its published request dispatcher. Its core execution path awaits the handler.

```python
response = await wrapped_handle(request)
```

Its standard request handler contract is asynchronous.

For our computational operations, we would need to deliberately move blocking execution onto an appropriate worker thread.

```python
async def handle(self, request):
    return await asyncio.to_thread(
        self.pipeline.run,
        request.paths,
    )
```

This is manageable, but it becomes a recurring integration concern.

## Mediary

Mediary explicitly supports regular `def` handlers.

Its published implementation identifies synchronous handlers and executes them through its thread execution helper.

The default implementation uses `asyncio.to_thread()`, with an optional AnyIO integration.

[Documented synchronous handler support](https://pypi.org/project/mediary/0.4.0/)

This would allow us to retain our existing synchronous domain and application logic.

### One important caveat

**Both mediators expose asynchronous dispatch.**

Even with Mediary, a synchronous CLI command needs an appropriate event-loop boundary. FastMCP and FastAPI integration also need careful handling to avoid redundant thread switching.

Automatic thread execution introduces another consideration for SQLite. We should acquire thread-bound resources within the appropriate execution context, preserving Groundly's existing connection guarantees.

Mediary reduces adaptation work, but we still need to validate its runtime behavior.

**Winner: Mediary.**

---

# 5. Dependency injection

This is where both frameworks become interesting for our postponed Dishka decision.

## python-cqrs

The latest version provides `SimpleContainer` by default.

It can instantiate handlers with no constructor arguments or accept manually registered instances.

Conceptually:

```python
container = SimpleContainer()

container.register(
    SearchMaterialsHandler,
    SearchMaterialsHandler(retrieval),
)
```

More sophisticated dependency resolution is available through optional integrations.

- Dishka
- dependency-injector
- di

Its published implementation also supports scope strategies around dispatch and handler execution when used with compatible containers.

One consideration is that manually registered instances are reused. Stateful handlers must avoid retaining events or request-specific state between calls.

## Mediary

Mediary uses a smaller resolver abstraction.

A dependency resolver supplies an instance for a requested type.

```python
class GroundlyResolver:
    def resolve(self, dependency_type): ...
```

The framework supports both synchronous and asynchronous dependency resolution.

It also provides optional integrations for:

- Dishka.
- FastAPI.
- AnyIO.
- OpenTelemetry.

This means we could initially use explicit constructor injection and later introduce Dishka.

### Comparison

| Concern | python-cqrs | Mediary |
|---|---|---|
| Manual composition | Yes | Yes |
| Framework-provided container | Basic | Basic resolver |
| Advanced dependency injection | Optional | Optional |
| Dependency abstraction | Container | Resolver |
| Dishka compatibility | Yes | Yes |
| Avoiding container dependence | Good | Very good |

**Winner: Slight advantage to Mediary** for simplicity. Python-cqrs has more explicit dispatch scope capabilities.

---

# 6. Handler registration and discoverability

There are two principal approaches.

## Explicit registration

```python
mediator.register(SearchMaterials, SearchMaterialsHandler)
mediator.register(SubmitAttempt, SubmitAttemptHandler)
mediator.register(GetHistory, GetHistoryHandler)
```

## Automatic discovery

```python
mediator.scan("groundly.assessment")
mediator.scan("groundly.retrieval")
```

Mediary supports both approaches. Python-cqrs uses explicit request maps and binding functions.

### What I recommend for Groundly

Regardless of the framework, **use explicit registration**.

Automatic scanning is convenient, but Groundly has particular startup requirements.

We want to avoid:

- Importing model backends during CLI startup.
- Loading optional OCR dependencies unnecessarily.
- Discovering arbitrary third-party code.
- Importing research dependencies that students haven't installed.
- Making framework registration difficult to audit.

I would structure registration per business module.

```text
retrieval/
├── domain/
├── application/
├── ports/
├── adapters/
└── registration.py

assessment/
├── domain/
├── application/
├── ports/
├── adapters/
└── registration.py
```

The bootstrap layer composes those explicitly.

```python
register_retrieval(mediator)
register_assessment(mediator)
register_ingestion(mediator)
register_execution(mediator)
```

This also makes it easier to inspect which application capabilities exist.

The hosts would separately determine which operations they expose.

**Winner: Tie**, given our preference for explicit registrations.

---

# 7. Middleware and OpenTelemetry

Both frameworks support wrapping handlers with common behaviors.

Mediary calls these *behaviors*.

```text
Incoming operation
        ↓
Operation context
        ↓
Tracing behavior
        ↓
Validation behavior
        ↓
Handler
        ↓
Result
```

Mediary includes optional behaviors for common concerns such as logging, retry, timeout and tracing.

## OpenTelemetry support

Mediary provides an optional integration.

```python
from mediary.ext.otel import TracingBehavior

mediator.use(TracingBehavior(), order=-1000)
```

Its tracing behavior covers dispatched requests, notifications and streams.

[Tracing implementation](https://github.com/codeonym-oss/mediary/blob/main/src/mediary/ext/otel.py)

This is particularly relevant to our Phase 2 architecture.

However, I found an important compatibility issue while inspecting the implementation.

### Groundly's privacy requirements

Our observability design excludes:

- Student answers.
- Course text.
- Queries.
- Generated content.
- Source code.
- Filesystem paths.
- Free-form exception messages.

Mediary's tracing extension uses OpenTelemetry's standard span context behavior, which can automatically record exceptions.

That could conflict with our privacy requirements if exceptions contain sensitive information.

Consequently, I would implement a Groundly-specific tracing behavior even if we choose Mediary.

```text
GroundlyTracingBehavior
├── Operation name
├── Trace context
├── Duration
├── Approved metadata
├── Sanitized error category
└── Completion status
```

Python-cqrs can implement the same functionality through custom middleware.

| Feature | python-cqrs | Mediary |
|---|---|---|
| Custom middleware | Yes | Yes |
| Optional OTel integration | Custom | Built in |
| Groundly-specific privacy behavior | Required | Required |
| Selective middleware targeting | Supported through configuration | Explicit behavior targeting |
| Automatic instrumentation potential | High | High |

**Winner: Mediary**, although its advantage is smaller once we account for Groundly's privacy requirements.

---

# 8. Domain events and notifications

Consider a future event.

```python
@dataclass(frozen=True)
class AttemptSubmitted:
    subject_id: str
    attempt_id: int
```

Potential subscribers:

```text
AttemptSubmitted
├── Learning activity
├── UI notification
├── Achievement tracking
└── Recommendation updates
```

## python-cqrs

Provides event handlers, request-generated events, notification processing and optional infrastructure for persistent delivery.

It can process associated events after a request handler completes.

This is useful for applications that want integrated command and event dispatch.

## Mediary

Provides explicit notification publication.

```python
await mediator.publish(
    AttemptSubmitted(
        subject_id="algorithms",
        attempt_id=42,
    )
)
```

Subscribers can execute sequentially or concurrently through the supported publishing strategies.

This is a relatively simple model for an in-process application.

### Groundly-specific concern

There is an important distinction between a successful business operation and successful notification delivery.

Imagine:

1. A student's assessment is committed.
2. An activity notification fails.
3. The API reports submission failure.
4. The student submits again.

We must ensure that optional subscribers cannot turn a successful submission into an apparent failure.

Both frameworks require deliberate handling of this distinction.

For our use case, I would initially use events for recoverable reactions such as UI refreshes. Durable learning state remains part of the authoritative operation.

**Winner: python-cqrs** for advanced event-processing capabilities.

**Better fit for our immediate needs: Mediary.**

---

# 9. Streaming and long-running operations

Our future application will have several types of streaming activity.

| Stream | Examples |
|---|---|
| Agent execution | Tool calls, text deltas, phases |
| Ingestion | Files, pages, chunks |
| Model management | Download progress |
| Programming | Compilation and test progress |
| Research | Experiment trials |
| Observability | Active spans |

Both frameworks support asynchronous streaming handlers.

Mediary provides stream requests and CQRS stream queries.

Python-cqrs provides a dedicated streaming mediator.

However, we should distinguish between an application stream and a persistent job.

```text
StartIndexing command
        ↓
      Job ID
        ↓
Independent background job
        │
        ├── GetJobStatus query
        ├── CancelJob command
        └── WatchJob stream
```

A browser disconnecting from an SSE stream should not automatically cancel a long-running indexing operation.

Similarly, reconnecting should not restart the operation.

I would keep our execution lifecycle independent of the mediator's streaming abstraction.

**Winner: Tie for Groundly.**

---

# 10. Testing

Both provide testing utilities that could complement our existing pytest suite.

## Tests without a mediator

We should retain independent handler testing.

```python
handler = SearchMaterialsHandler(fake_retrieval)

result = handler.handle(SearchMaterials("Algorithms", "Dijkstra", 8))

assert len(result) == 2
```

## Tests through a mediator

We could additionally test:

- Correct registration.
- Exactly one responsible handler.
- Operation dispatch.
- Middleware execution.
- Event publication.
- Dependency resolution.
- Error propagation.
- Trace sanitization.

Mediary provides a testing mediator, stubbing and recording utilities.

Python-cqrs provides more extensive testing infrastructure for its event-driven capabilities.

I would avoid making every existing unit test construct a mediator. Most of our business logic should remain directly testable.

**Winner: Tie.**

---

# 11. Dependency footprint

I inspected the current Python wheel metadata for both frameworks.

## python-cqrs 5.6.0

Required dependencies:

```text
dataclass-wizard
orjson
python-dotenv
typing-extensions
```

Additional infrastructure is available through optional extras.

## Mediary 0.4.0

Required dependencies:

```text
None
```

Optional extras:

```text
mediary[anyio]
mediary[dishka]
mediary[fastapi]
mediary[otel]
```

This is an attractive characteristic for Groundly.

Our dependency tree is already quite substantial because of Docling, Transformers, PyTorch and the local model stack.

The difference in absolute installation size between these mediator libraries is unlikely to matter relative to our model dependencies. Dependency compatibility, startup behavior and maintenance are more relevant.

**Winner: Mediary.**

---

# 12. Maturity and project risk

This is Mediary's biggest disadvantage.

| | python-cqrs | Mediary |
|---|---|---|
| Published version | 5.6.0 | 0.4.0 |
| Release history | 75 releases | 6 releases |
| Framework scope | Broad | Focused |
| API stability risk | Lower relative risk | Higher |
| External integration surface | Larger | Smaller |
| Potential migration burden | Higher with advanced features | Lower if kept isolated |

Release counts alone don't establish project quality. However, a pre-1.0 package introduces a meaningful risk when it's placed at the center of an application's architecture.

We should account for that explicitly.

My proposed mitigation would be:

- Pin the selected version.
- Keep framework-specific imports out of domain logic.
- Prefer plain dataclasses for application payloads wherever practical.
- Keep handlers independently callable.
- Register handlers explicitly.
- Maintain dispatch contract tests.
- Keep framework integrations localized to application boundaries and bootstrap.

This would allow us to migrate between libraries if necessary without rewriting retrieval, ingestion, assessment or verification.

**Winner: python-cqrs.**

---

# 13. Weighted comparison for Groundly

These are my architectural judgment scores, based on our priorities. They are not benchmark results.

| Criterion | Weight | python-cqrs | Mediary |
|---|---:|---:|---:|
| Maintainability | 25% | 8 | 9 |
| Extensibility | 20% | 9 | 9 |
| Existing code compatibility | 15% | 7 | 9 |
| Simplicity | 15% | 6 | 9 |
| Observability integration | 10% | 8 | 9 |
| Maturity | 10% | 9 | 6 |
| Dependency footprint | 5% | 7 | 10 |
| **Weighted score** | **100%** | **7.80** | **8.75** |

# 14. My recommendation — Mediary

For Groundly, I would provisionally select **Mediary**.

The reasons, in order of importance:

1. Existing synchronous computational handlers can remain synchronous.
2. Explicit command, query and event semantics match our standardized architecture.
3. Its smaller scope aligns with our single-user local application.
4. It supports the middleware and notification functionality we want.
5. Explicit registration avoids mandatory package scanning.
6. It allows us to postpone the Dishka decision.
7. It introduces no mandatory runtime dependencies.

Python-cqrs would become more attractive if we needed durable event delivery, distributed orchestration, sophisticated failure recovery or message brokers.

## What I would verify before adopting Mediary

Given its maturity, I would want a small disposable technical spike covering real Groundly operations.

| Check | Purpose |
|---|---|
| CLI `SearchMaterials` | Synchronous entry-point integration |
| MCP `SearchMaterials` | FastMCP compatibility |
| HTTP `SubmitAttempt` | FastAPI integration and transaction behavior |
| Explicit handler registration | No eager model imports |
| Fake embedding injection | Test isolation |
| Concurrent requests | Shared model and SQLite safety |
| Notification failure | Preserve committed operations |
| Cancellation | Prevent orphaned work |
| OpenTelemetry behavior | Privacy and trace propagation |
| Pyrefly | Static typing compatibility |

This would let us distinguish documentation-level compatibility from actual suitability for Groundly.

---

## One particularly important design choice

Mediary supports both function-based and class-based handlers.

**Function-based**

```python
def search_materials(
    query: SearchMaterials,
    retrieval: RetrievalService,
) -> list[Hit]:
    return retrieval.search(query.text)
```

**Class-based**

```python
class SearchMaterialsHandler:
    def __init__(self, retrieval: RetrievalService):
        self.retrieval = retrieval

    def handle(self, query: SearchMaterials) -> list[Hit]:
        return self.retrieval.search(query.text)
```

I lean toward class-based handlers for operations with injected dependencies, and simple functions for dependency-free operations.

Before deciding on that convention or Dishka, **are you comfortable adopting Mediary as our preferred candidate despite its pre-1.0 maturity, subject to a successful compatibility spike?**

*I inspected the official documentation and both published package implementations. Neither framework was installed into Groundly, and runtime behavior, typing compatibility and performance remain untested.*

> yes, proceed

<details><summary>4 previous messages</summary>

> I’ll run the Mediary 0.4.0 spike in a disposable environment against Groundly’s current code. I’ll use temporary subjects and fake models, and keep the repository and its dependencies unchanged.
>
> `★ Insight ─────────────────────────────────────`
> Mediary runs synchronous handlers on worker threads. Cancelling the caller can leave that thread running, so I’ll test whether a write can still commit after cancellation. I’ll also check whether its default tracing records private exception text.
> `─────────────────────────────────────────────────`
>
> CLI and MCP returned identical ranked hits, and four concurrent HTTP submissions with the same token produced one graded attempt. I also reproduced a late commit after cancellation. I’ll now test a cooperative stop check and compare Mediary’s default tracing with a privacy-safe alternative.
>
> `★ Insight ─────────────────────────────────────`
> Mediary’s default tracing captured the synthetic private path embedded in an exception. The custom behavior kept the error status and omitted the path. Pyrefly also caught an intentionally wrong result type, confirming that the mediator preserved the command’s return type.
> `─────────────────────────────────────────────────`
</details>

# Mediary compatibility spike — results

**I recommend adopting Mediary 0.4.0 for Groundly**, with three integration safeguards identified during testing.

I tested it against our actual branch, using real Groundly application code, temporary SQLite databases and injected fake models.

**9 tests passed in 3.41 seconds.**

## 1. Compatibility results

| Test | Result | Observation |
|---|---|---|
| Cold startup | ✅ Pass | No heavy ML libraries imported |
| CLI and MCP search | ✅ Pass | Identical ranked results and valid citation URIs |
| Concurrent retrieval | ✅ Pass | 12 concurrent searches returned consistent results |
| FastAPI integration | ✅ Pass | Real HTTP submission and grading worked |
| Duplicate submissions | ✅ Pass | Four concurrent submissions produced one attempt |
| Notification failure | ✅ Pass | Committed assessment survived subscriber failure |
| Cancellation | ⚠️ Confirmed limitation | Cancelling dispatch allowed a subsequent write |
| Cooperative cancellation | ✅ Pass | Explicit cancellation prevented the write |
| Default OpenTelemetry | ⚠️ Confirmed limitation | Exception content entered the trace |
| Custom OpenTelemetry | ✅ Pass | Sensitive content excluded |
| Pyrefly | ✅ Pass | Correct result types inferred |

The test count includes grouped checks. The two limitations were deliberately reproduced by passing characterization tests.

## 2. Actual integration with Groundly

The spike exercised three existing entry points.

```text
Groundly CLI ─────┐
                  ├──→ Mediary → SearchMaterials
FastMCP Client ───┘                    │
                                       ↓
                                VectorRetriever
                                       │
                                    SQLite

FastAPI TestClient
        │
        ↓
     Mediary
        │
        ↓
   SubmitAttempt
        │
        ↓
  Existing grading logic
        │
        ↓
    ProgressStore
```

The spike temporarily redirected existing application calls through Mediary without modifying repository files.

### Typed operations

The following pattern worked successfully with the installed version.

```python
@query
@dataclass(frozen=True)
class SearchMaterials(Query[list[Hit]]):
    subject: str
    text: str
    k: int | None = None
```

```python
@command
@dataclass(frozen=True)
class SubmitAttempt(Command[int]): ...
```

Explicit handler registration also worked without automatic package scanning.

```python
mediator = Mediator()

mediator.register(SearchMaterials, SearchMaterialsHandler)
mediator.register(SubmitAttempt, submit_attempt)
```

Both class-based and function-based synchronous handlers worked.

## 3. Pyrefly compatibility

This is particularly encouraging for maintainability.

I checked operation result inference using our current Pyrefly configuration.

```python
assert_type(await mediator.send(search), list[Hit])
assert_type(await mediator.send(submit), int)
```

**Zero errors.**

I then deliberately introduced an incorrect assertion.

```python
assert_type(await mediator.send(submit), str)
```

Pyrefly correctly rejected it.

```text
ERROR assert_type(int, str) failed [assert-type]
```

This means developers can retain typed results when dispatching operations through Mediary.

---

# 4. Three safeguards we need

## A. Explicit cancellation ownership

This was the most important runtime finding.

Mediary executes synchronous handlers through worker threads. Cancelling the awaiting coroutine doesn't necessarily terminate work already executing in that thread.

I reproduced this sequence:

```text
SubmitAttempt starts
        ↓
Handler waits before writing
        ↓
Mediator dispatch cancelled
        ↓
Caller receives CancelledError
        ↓
Handler resumes
        ↓
SQLite transaction commits
```

I also tested explicit cooperative cancellation before committing, which successfully prevented the write.

### Architectural decision

Mediary should own dispatch. Groundly should retain ownership of computational execution and cancellation.

```text
Mediator
    │
    ↓
StartIndexingHandler
    │
    ↓
Indexing job
├── Cancellation state
├── Worker lifetime
├── Transaction
└── Completion state
```

This applies particularly to indexing, ACP execution, model installation and future programming submissions.

Cancellation after a commit must preserve the authoritative outcome.

## B. Groundly-owned tracing middleware

I tested Mediary's built-in tracing extension with an exception containing a synthetic private filesystem path.

| Tracing implementation | Exception content captured | Error status preserved |
|---|---|---|
| Mediary default | Yes | Yes |
| Custom Groundly behavior | No | Yes |

The custom behavior explicitly disabled automatic exception capture and recorded a bounded failure category.

This confirms our earlier concern regarding the [Phase 2 privacy requirements](docs/superpowers/specs/2026-12-06-02-observability-design.md).

We should use Mediary's middleware mechanism with our own OpenTelemetry behavior.

## C. Notification failure isolation

I deliberately registered a subscriber that raised an exception after an assessment was committed.

The assessment remained stored, and retrying with its existing submission token returned the original attempt.

However, Mediary propagated the subscriber exception.

Therefore, optional notifications need explicit failure isolation so the student receives an accurate result from the original command.

---

# 5. Do we need Dishka now?

The spike completed successfully using:

- Mediary.
- Explicit registrations.
- Constructor and function injection.
- Existing Groundly resource management.
- No dependency injection container.

This provides concrete evidence that **Dishka is optional for our initial refactor**.

It could still help with a larger dependency graph, but we can now evaluate it exclusively on its contribution to composition and resource management.

# 6. Recommended architecture

```text
groundly/
├── application/
│   ├── mediator.py
│   ├── context.py
│   └── middleware/
│       ├── tracing.py
│       └── errors.py
│
├── bootstrap/
│   ├── runtime.py
│   ├── registration.py
│   └── providers.py
│
├── assessment/
├── ingestion/
├── retrieval/
├── execution/
└── ...
```

### Mediary adoption rules

- Pin the tested version initially.
- Register handlers explicitly.
- Use typed commands, queries and events.
- Keep domain logic independent of Mediary.
- Retain directly testable handlers.
- Keep resource lifetimes and cancellation under Groundly's control.
- Implement privacy-safe tracing middleware.
- Isolate optional notification failures.
- Avoid automatic retries for state-changing operations.

## Updated decision register

| Decision | Status |
|---|---|
| Modular monolith | ✅ Agreed |
| Uniform architectural layers | ✅ Agreed |
| Hexagonal architecture | ✅ Agreed |
| Consumer-owned outbound ports | ✅ Agreed |
| Feature-owned adapters with shared infrastructure | ✅ Agreed |
| Typed CQRS | ✅ Agreed |
| In-process mediator | ✅ Agreed |
| Mediary 0.4.0 | ✅ Compatibility spike passed with safeguards |
| Dependency injection | Next discussion |
| Domain events | Pending |
| Architecture enforcement | Pending |

**I'd revisit Dishka next, now that we have working Mediary integration evidence.** We can compare manual composition and Dishka using the same application operations we just tested.

The disposable [spike source](/tmp/groundly-mediary.wFzEDO/ops.py) and [compatibility tests](/tmp/groundly-mediary.wFzEDO/test_spike.py) remain outside the repository for inspection.

*Groundly's working tree and installed dependencies remain unchanged. Testing used Python 3.14.6, fake inference models and in-process host clients. Real model workloads, external agent execution, other Python versions and production cancellation races remain unqualified.*

> lets look at what dishka simplifies in our system via di

<details><summary>1 previous message</summary>

> I’ll compare manual wiring with Dishka for search, assessment submission, and background jobs. I’ll also check how Mediary’s Dishka integration handles the worker threads we saw in the spike.
</details>

Now that we've selected Mediary, Dishka becomes a more interesting proposition. The two libraries address complementary responsibilities.

- **Mediary** determines which handler executes an operation.
- **Dishka** determines how that handler and its dependencies are constructed.

The question is how much code and architectural complexity Dishka would remove from Groundly.

I went through our current dependency construction sites and inspected Mediary's actual Dishka integration.

# 1. The dependency problem we currently have

Let's take a realistic example from our existing application.

When a student submits questions through MCP, the dependency graph looks approximately like this:

```text
SubmitQuestions
│
├── Subject
├── SubjectStore
│   ├── SQLite connection
│   └── sqlite-vec
│
├── Verification
│   ├── Citation validation
│   ├── Duplicate detection
│   └── VectorRetriever
│       ├── SubjectStore
│       ├── QueryEmbedder
│       │   └── BgeM3Embedder
│       │       ├── Model cache
│       │       └── MLX / FlagEmbedding
│       └── SearchStrategy
│
└── Activity recording
```

With our proposed architecture, we would introduce narrower contracts and additional application handlers.

That improves separation, but someone still needs to assemble these objects.

Currently, just across `web/app.py`, `mcp/server.py`, `ingestion/pipeline.py` and `retrieval/vector.py`, I found **19 lines constructing `SubjectStore` or `ProgressStore` instances**.

For example:

```python
store = SubjectStore(subject.store_db_path)
progress = ProgressStore(subject.progress_db_path)
```

This construction happens repeatedly throughout the application.

Once we split `SubjectStore` into specialized adapters, a more complex operation could require:

```python
connection = SubjectDatabase(subject.store_db_path)

questions = SQLiteQuestionReader(connection)
topics = SQLiteTopicReader(connection)
citations = SQLiteCitationReader(connection)
writer = SQLiteQuestionWriter(connection)

retriever = VectorRetriever(
    index=SQLiteSearchIndex(connection),
    embedder=shared_embedder(),
    reranker=shared_reranker(),
)

handler = SubmitQuestionsHandler(
    questions=questions,
    topics=topics,
    citations=citations,
    writer=writer,
    retriever=retriever,
)
```

This is illustrative of the future architecture. We would naturally centralize this construction, even without Dishka.

The issue is how to maintain that wiring as the number of modules and handlers increases.

---

# 2. What Mediary looks like without Dishka

Suppose we have three application handlers.

```python
class SubmitAttemptHandler:
    def __init__(
        self,
        questions: QuestionReader,
        progress: ProgressWriter,
    ):
        self.questions = questions
        self.progress = progress
```

```python
class GetHistoryHandler:
    def __init__(
        self,
        questions: QuestionReader,
        progress: ProgressReader,
    ):
        self.questions = questions
        self.progress = progress
```

```python
class GetMasteryHandler:
    def __init__(
        self,
        topics: TopicReader,
        questions: QuestionReader,
        progress: ProgressReader,
    ):
        self.topics = topics
        self.questions = questions
        self.progress = progress
```

Our handlers are clean and independently testable.

With manual composition, we need to supply those dependencies ourselves.

One possible implementation would be:

```python
def build_assessment_handlers(subject: Subject):
    store = SubjectStore(subject.store_db_path)
    progress = ProgressStore(subject.progress_db_path)

    return {
        SubmitAttemptHandler: SubmitAttemptHandler(store, progress),
        GetHistoryHandler: GetHistoryHandler(store, progress),
        GetMasteryHandler: GetMasteryHandler(store, store, progress),
    }
```

Then we'd need to connect those instances to Mediary's resolver and ensure their lifetimes correspond to the selected subject.

As we add handlers, we maintain more construction code.

We could improve this with shared factories, but we'd still be maintaining the dependency graph manually.

# 3. What changes with Dishka

Dishka allows us to declare how individual dependencies are constructed.

It can then resolve the dependency graph automatically from constructor annotations.

```text
GetMasteryHandler
       │
       ├── TopicReader
       ├── QuestionReader
       └── ProgressReader
                │
                ↓
         Dishka providers
                │
                ↓
        SQLite implementations
```

For example, a provider could declare:

```python
class StorageProvider(Provider):
    scope = Scope.REQUEST

    subject = from_context(Subject)

    @provide
    def store(self, subject: Subject) -> SubjectStore:
        return SubjectStore(subject.store_db_path)

    @provide
    def progress(self, subject: Subject) -> ProgressStore:
        return ProgressStore(subject.progress_db_path)
```

We would also bind our consumer-owned protocols to their concrete implementations.

The handler constructors remain unchanged.

When Mediary receives a `GetMastery` query, Dishka can construct its handler with the corresponding dependencies.

**The responsibility of maintaining individual handler construction moves into a reusable dependency graph.**

[Dishka's provider documentation](https://dishka.readthedocs.io/en/stable/provider/index.html) and [context data documentation](https://dishka.readthedocs.io/en/stable/advanced/context.html) cover these mechanisms.

---

# 4. The particularly useful part — Mediary already integrates with Dishka

I inspected the adapter bundled with the Mediary 0.4.0 distribution used in our spike.

It provides two integration mechanisms:

| Integration | Responsibility |
|---|---|
| `DishkaResolver` | Resolve requested types through a Dishka container |
| `MediaryProvider` | Register handler and middleware classes with Dishka and provide scoped mediators |

The second one is especially useful for us.

Conceptually, our bootstrap becomes:

```python
mediator = Mediator()

mediator.register(SubmitAttempt, SubmitAttemptHandler)
mediator.register(GetHistory, GetHistoryHandler)
mediator.register(GetMastery, GetMasteryHandler)

container = make_async_container(
    StorageProvider(),
    ModelProvider(),
    ExecutionProvider(),
    MediaryProvider(mediator),
)
```

Mediary's provider automatically makes the registered handler classes available to Dishka.

We wouldn't need to separately register a factory for every class-based handler.

At invocation time:

```python
async with container(context={Subject: subject}) as scope:
    mediator = await scope.get(Mediator)
    result = await mediator.send(GetHistory())
```

The subject would already have been resolved and authorized by the appropriate host boundary.

The integration also exposes narrower sender types, such as `CommandSender` and `QuerySender`. These could let read-only application components declare that they only require query dispatch.

The relevant implementation is available in the [Mediary Dishka integration](https://github.com/codeonym-oss/mediary/blob/main/src/mediary/ext/dishka.py).

---

# 5. What adding a future feature looks like

This is where I think we should evaluate Dishka through the lens of extensibility.

Suppose we want to add an operation comparing two completed exam attempts.

## Without Dishka

We would:

1. Define `CompareAttempts`.
2. Implement `CompareAttemptsHandler`.
3. Identify its repository dependencies.
4. Construct the handler through our composition code.
5. Register the handler with Mediary.
6. Expose the operation through the UI.
7. Add tests.

## With Dishka

Assuming the required repositories already have providers:

1. Define `CompareAttempts`.
2. Implement `CompareAttemptsHandler`.
3. Register the handler with Mediary.
4. Expose the operation through the UI.
5. Add tests.

The handler declares its dependencies.

```python
class CompareAttemptsHandler:
    def __init__(
        self,
        progress: ProgressReader,
        questions: QuestionReader,
    ):
        self.progress = progress
        self.questions = questions
```

Existing providers supply them.

Now suppose we add an additional dependency later:

```python
class CompareAttemptsHandler:
    def __init__(
        self,
        progress: ProgressReader,
        questions: QuestionReader,
        topics: TopicReader,
    ): ...
```

With Dishka, assuming `TopicReader` is already registered, that change doesn't require updating a separate constructor call.

With manual composition, we would update the corresponding factory as well.

This becomes increasingly useful when we have dozens of application operations with overlapping dependencies.

---

# 6. How it affects each Groundly module

## Assessment — very high benefit

Assessment has many use cases that share similar dependencies.

| Handler | Dependencies |
|---|---|
| `DrawTest` | Questions, progress, topics |
| `SubmitAttempt` | Questions, progress |
| `GetHistory` | Questions, progress |
| `GetMastery` | Questions, topics, progress |
| `GetPendingReviews` | Questions, progress |
| `RecordReviews` | Questions, progress |
| `GetAttempt` | Questions, progress, citations |

Dishka would allow those dependencies to be defined and bound once.

This is probably our strongest immediate use case.

## Verification — high benefit

Verification combines multiple capabilities.

```text
SubmitQuestionsHandler
├── QuestionReader
├── QuestionWriter
├── TopicReader
├── CitationReader
└── EvidenceRetriever
    ├── SearchIndex
    └── QueryEmbedder
```

Dishka can assemble the graph recursively.

The verification module still owns all acceptance rules, thresholds, evidence requirements and transaction semantics.

## Retrieval — medium benefit

```text
SearchMaterialsHandler
└── RetrievalPipeline
    ├── SearchIndex
    ├── QueryEmbedder
    └── PairReranker
```

This graph is simple enough to wire manually.

The benefit increases when multiple consumers require slightly different retrieval configurations.

However, we would still need to preserve lazy reranker loading. Constructing an unused model manager must remain cheap.

## Ingestion — high benefit

Currently, [IngestionPipeline](groundly/ingestion/pipeline.py#L284) constructs dependencies and tracks ownership of its extractor.

Dishka could move some of that lifecycle management into a job-scoped provider.

Conceptually:

```python
@provide(scope=Scope.REQUEST)
def extractor(
    self,
    settings: IngestionSettings,
) -> Iterator[Extractor]:
    worker = SubprocessExtractor(settings)

    try:
        yield worker
    finally:
        worker.close()
```

For production, the scope would correspond to an indexing job so an HTTP request ending cannot destroy a running worker.

The ingestion pipeline could concentrate on orchestration.

```python
class IngestionPipeline:
    def __init__(
        self,
        extractor: Extractor,
        embedder: StreamEmbedder,
        writer: MaterialWriter,
    ): ...
```

We could remove initialization decisions such as:

```python
self._owns_extractor = extractor is None
```

Resource ownership would be established by the composition layer.

## Execution and ACP — medium benefit

Dishka could construct:

- Agent registry.
- Provider discovery.
- Runner.
- Outcome recording dependencies.
- Prompt builders.
- Configuration.
- Trace instrumentation.

The runner should retain ownership of individual ACP processes, cancellation and settlement.

## Observability — high benefit

Dishka could provide a consistent instrumentation dependency and shared trace recorder across the application.

```text
Application scope
└── TraceRecorder

Operation scope
├── TraceContext
├── Operation identity
└── Approved observation metadata
```

When tracing is disabled, our composition layer could select a no-op implementation.

Trace contexts would still need explicit propagation across MCP, ACP and extraction subprocess boundaries.

## Future programming sandbox — high benefit

```text
SubmitSolutionHandler
├── ExerciseReader
├── SubmissionWriter
├── LanguageRegistry
├── Judge
│   ├── SandboxFactory
│   └── TestChecker
└── OperationContext
```

This is another good example of a growing dependency graph.

Dishka could assemble the graph while the sandbox manager controls actual isolation and resource limits.

---

# 7. Resource lifetimes — the second major advantage

Dishka supports scoped dependencies.

A dependency can be constructed once within its declared scope and automatically cleaned up when that scope ends.

[Dishka scope management](https://dishka.readthedocs.io/en/stable/advanced/scopes.html)

For Groundly, I would initially consider the following conceptual lifetimes.

```text
Runtime
│
├── Shared model managers
├── Configuration
├── Capability registries
├── Trace recorder
│
├── Application
│   ├── Agent runner
│   ├── Backup scheduler
│   └── Active job registry
│
├── Operation
│   ├── Selected subject
│   ├── Selected representation
│   ├── Repository adapters
│   └── Operation context
│
└── Job
    ├── Worker session
    ├── Job context
    └── Job-specific dependencies
```

We might implement operation and job lifetimes using separately entered scopes with different context data. We don't necessarily need a custom Dishka scope for every conceptual lifetime.

### How this relates to memory

Consider our existing `BgeM3Embedder`.

```text
Runtime container
└── Model manager
    ├── Embedder resource
    │   └── Loaded when required
    └── Reranker resource
        └── Loaded when required
```

Dishka can preserve the identity of the manager across operations.

Our existing model lifecycle mechanism continues to control:

- Actual weight loading.
- Active inference leases.
- Idle unloading.
- Cold-start locking.
- Backend-specific synchronization.

**Dishka shouldn't own the lifetime of loaded model weights directly.**

Otherwise, an application-scoped model could remain resident for the entire duration of `groundly start`, defeating our memory optimization.

---

# 8. Multiple representations — what Dishka can't solve alone

This is particularly relevant to our earlier decision.

Suppose the student has:

```text
Data Structures
├── Default RAG
├── Alternative RAG
└── MeMo
```

Each representation may require different models, extraction settings or retrieval implementations.

One way to organize this is:

```text
Select representation
         ↓
Resolve representation settings
         ↓
Enter operation scope
         ↓
Resolve knowledge backend
         ↓
Execute operation
```

Dishka supports passing runtime information through [context data](https://dishka.readthedocs.io/en/stable/advanced/context.html).

For example:

```python
async with container(
    context={
        Subject: subject,
        Representation: representation,
    }
) as scope:
    mediator = await scope.get(Mediator)
    result = await mediator.send(query)
```

The implementation selection would still belong to a registry or factory.

```text
Dishka
    └── KnowledgeBackendFactory
              │
              ├── RAG
              └── MeMo
```

The responsibilities remain distinct.

| Responsibility | Owner |
|---|---|
| Construct dependencies | Dishka |
| Select a knowledge implementation | Capability registry |
| Validate representation compatibility | Knowledge domain |
| Manage loaded models | Model manager |
| Dispatch application operations | Mediary |
| Authorize subject access | Host and application policy |
| Control persistence | Storage adapters |

This avoids turning the dependency injection container into a second configuration system.

---

# 9. Testing and alternative implementations

Dishka could simplify integration testing by allowing us to replace providers for an entire test environment.

```text
Production providers
├── SQLite storage
├── BGE embedding
├── ACP agents
├── Docling extraction
└── SQLite tracing

Test providers
├── Temporary SQLite storage
├── Deterministic embedding
├── Fake agent driver
├── Stub extraction
└── In-memory tracing
```

This could gradually reduce reliance on monkeypatching concrete implementations throughout our tests.

For example, our existing MCP tests replace `BgeM3Embedder` and `BgeReranker` implementations through monkeypatching.

With explicit DI, we can supply those implementations while constructing the test environment.

Unit tests should continue constructing handlers directly.

```python
handler = SubmitAttemptHandler(
    questions=fake_questions,
    progress=fake_progress,
)
```

That preserves their simplicity and independence from both frameworks.

---

# 10. What concerns me about Dishka

There are three Groundly-specific issues I would investigate before adopting it.

## A. Thread boundaries

I inspected the actual handler invocation path in Mediary.

For synchronous class handlers, it effectively does the following:

```python
handler = await resolver.resolve(Handler)
result = await run_in_worker_thread(handler.handle, request)
```

This means **dependencies are resolved before entering the worker thread**.

If Dishka creates a SQLite connection while resolving the handler, that connection could subsequently be accessed on a different thread.

Our existing [SubjectStore](groundly/core/store.py#L417) uses thread-local connection handling, which is a useful foundation.

I would inject lightweight repositories and connection factories, with connections opened inside the executing operation.

## B. Scope teardown and cancellation

Our Mediary spike established that cancelling a coroutine doesn't necessarily terminate a synchronous handler.

Imagine the following:

```text
Request begins
    ↓
Dishka opens operation scope
    ↓
Mediary starts worker thread
    ↓
Request cancelled
    ↓
Dishka closes operation scope
    ↓
Worker thread continues using resource
```

That is a potentially serious lifecycle problem.

We would need to establish that job-owned resources remain alive until the actual work terminates.

## C. Implicit construction costs

Dishka's async container can call synchronous providers directly without offloading them to a thread. Its documentation explicitly warns about expensive synchronous operations in those providers. [Container documentation](https://dishka.readthedocs.io/en/stable/container/index.html)

Consequently, constructors and providers should remain lightweight.

We shouldn't perform the following during dependency resolution:

- Download models.
- Load model weights.
- Probe ACP executables.
- Start extraction processes unnecessarily.
- Run expensive database operations.

Our existing lazy initialization strategy should remain intact.

---

# 11. How much does Dishka simplify?

| Concern | Manual DI | Dishka |
|---|---|---|
| Handler construction | Explicit factories | Automatic constructor resolution |
| Shared dependencies | Manually passed | Scoped resolution |
| New handlers | Register and construct | Register when dependencies exist |
| Adding a dependency | Update constructor and factories | Update constructor when provider exists |
| Resource cleanup | Context managers | Scoped providers |
| Missing dependencies | Tests, typing or runtime | Graph validation where declared |
| CLI integration | Straightforward | Container initialization |
| FastAPI integration | Manual dependency functions | Available integration |
| Test environments | Manual composition | Alternative providers |
| Debugging | Direct | Additional resolution layer |
| Model lifecycle | Explicit | Still explicit |
| Worker cancellation | Explicit | Still explicit |
| Runtime selection | Explicit registry | Still explicit registry |
| Framework dependencies | Mediary | Mediary + Dishka |

# 12. What our repository could look like

If we adopt Dishka, I would avoid a single enormous `providers.py`.

Instead:

```text
groundly/
├── bootstrap/
│   ├── container.py
│   ├── runtime.py
│   ├── registration.py
│   └── providers/
│       ├── storage.py
│       ├── models.py
│       ├── ingestion.py
│       ├── retrieval.py
│       ├── assessment.py
│       ├── execution.py
│       └── observability.py
│
├── application/
│   ├── context.py
│   └── middleware/
│
├── assessment/
├── ingestion/
├── retrieval/
├── execution/
├── verification/
└── ...
```

The framework dependency rules would be:

| Layer | Mediary imports | Dishka imports |
|---|:---:|:---:|
| Domain | ❌ | ❌ |
| Ports | ❌ | ❌ |
| Commands and queries | ✅ | ❌ |
| Application handlers | When required | ❌ |
| Adapters | Generally no | ❌ |
| Bootstrap | ✅ | ✅ |
| Host integration | ✅ | ✅ |

This would keep Dishka replaceable.

# 13. My revised recommendation

After inspecting Mediary's existing integration and considering our agreed full architectural refactor, **I am leaning towards adopting Dishka alongside Mediary**.

The biggest reason is that Mediary's `MediaryProvider` already handles automatic registration of handler classes with Dishka. We can eliminate much of the repetitive handler construction code that our future architecture would otherwise introduce.

Our combined stack would be:

| Library | Responsibility |
|---|---|
| Python `Protocol` | Interfaces |
| Dataclasses | Domain and application contracts |
| Pydantic | External validation |
| Mediary | CQRS dispatch and notifications |
| Dishka | Dependency construction and scoped lifetimes |
| OpenTelemetry | Instrumentation |
| FastAPI | HTTP integration |
| FastMCP | MCP integration |
| Typer | CLI integration |

I would still want to qualify Dishka using a second disposable spike before treating it as an architectural decision.

Specifically, we should test:

1. Automatic resolution of our existing Mediary handlers.
2. Subject-specific dependency isolation.
3. Shared model manager identity.
4. Lazy model initialization.
5. SQLite thread compatibility.
6. Resource cleanup on success and failure.
7. Cancellation while synchronous handlers are still running.
8. Switching representation-specific dependencies.
9. Alternative providers in tests.
10. Startup overhead and Pyrefly compatibility.

**Shall we run that Dishka + Mediary compatibility spike next?** We can extend the previous disposable experiment and directly compare manual wiring against Dishka using identical Groundly operations.

*I inspected Dishka's documentation, Mediary's bundled integration and Groundly's current dependency construction paths. Dishka has not yet been installed or tested against Groundly. No repository files were changed.*

> proceed

<details><summary>4 previous messages</summary>

> I’ll run the Dishka spike alongside the manual Mediary setup, using the same Groundly operations. I’ll check all ten items, with particular attention to SQLite thread ownership and cleanup after cancellation.
>
> `★ Insight ─────────────────────────────────────`
> The first spike passed store objects inside `Submit`. This time I’ll keep the command data-only and inject the stores into the handler. Both manual wiring and Dishka will use the same handlers, so we can see exactly what the container adds.
> `─────────────────────────────────────────────────`
>
> Dishka resolved both handlers and kept 12 concurrent searches isolated across two subjects while sharing one lazy model manager. It added about 56 ms to median startup in the two-handler benchmark. I’ll now test whether the container closes a resource while a cancelled worker still needs it.
>
> `★ Insight ─────────────────────────────────────`
> The cancellation test reproduced a resource closing before the worker finished using it. When a separate job owned the scope, cancelling the waiting request left the resource open until the worker finished. That distinction matters more for Groundly than the container’s startup cost.
> `─────────────────────────────────────────────────`
</details>

# Dishka + Mediary compatibility spike

**I recommend adopting Dishka alongside Mediary, with explicit ownership of long-running resources.**

The combination simplifies application wiring, supports our proposed module architecture and preserves existing Groundly functionality in the tested scenarios.

I tested **Dishka 1.10.1 with Mediary 0.4.0** against our current branch, using the same application handlers for manual and injected composition.

**12 tests passed in 1.80 seconds.**

## 1. Results

| Check | Result | Observation |
|---|---|---|
| Automatic handler resolution | ✅ Pass | Constructor dependencies resolved automatically |
| Subject isolation | ✅ Pass | 12 concurrent searches across two subjects |
| Shared model identity | ✅ Pass | One model manager across all operations |
| Lazy initialization | ✅ Pass | Model initialized exactly once, on first use |
| SQLite compatibility | ✅ Pass | Repository injection preserved thread-local access |
| Successful resource cleanup | ✅ Pass | Resources closed exactly once |
| Exceptional resource cleanup | ✅ Pass | Resources released after handler failure |
| Cancellation | ⚠️ Confirmed hazard | Request cancellation can close resources prematurely |
| Job-owned lifecycle | ✅ Pass | Resources remained available until execution finished |
| Representation switching | ✅ Pass | Alternative fake model profiles produced different rankings |
| Provider overrides | ✅ Pass | Test implementation replaced the default provider |
| Missing dependencies | ✅ Pass | Detected during container construction |
| CLI and MCP integration | ✅ Pass | Identical search results |
| FastAPI integration | ✅ Pass | Duplicate submissions persisted one attempt |
| Pyrefly | ✅ Pass | Zero errors in the composition and handler files |

Some checks were grouped within individual tests. The cancellation and SQLite hazard tests deliberately reproduced the unsafe behavior and verified the safer alternatives.

---

# 2. What Dishka actually simplified

This is the most useful result of the experiment.

I implemented two composition approaches around the same search and assessment handlers.

## Manual composition

With manual composition, we explicitly resolve each handler.

```python
class Resolver:
    def resolve(self, cls: type, /):
        if cls is SearchHandler:
            return SearchHandler(target, store, model)

        if cls is SubmitHandler:
            return SubmitHandler(
                store,
                ProgressStore(subject.progress_db_path),
            )

        raise LookupError(cls)
```

The manual approach is perfectly reasonable with two handlers.

However, each new handler with a different dependency combination requires additional construction logic or a more general resolver.

## Dishka composition

With Dishka, we declare the dependencies themselves.

The following is from the working spike.

```python
class Resources(Provider):
    scope = Scope.REQUEST

    target = from_context(
        provides=Target,
        scope=Scope.REQUEST,
    )

    @provide(scope=Scope.APP)
    def model(self) -> Model:
        return Model()

    @provide
    def subject(self, target: Target) -> Subject:
        return Subject(target.subject)

    @provide
    def store(self, s: Subject) -> SubjectStore:
        return SubjectStore(s.store_db_path)

    @provide
    def progress(self, s: Subject) -> ProgressStore:
        return ProgressStore(s.progress_db_path)
```

The container is assembled through Mediary's existing integration.

```python
def build(*extra: Provider) -> AsyncContainer:
    return make_async_container(
        Resources(),
        MediaryProvider(registry()),
        *extra,
    )
```

That's the entire dependency construction mechanism for our spike.

The handlers simply declare what they need.

```python
@dataclass
class SubmitHandler:
    store: SubjectStore
    progress: ProgressStore

    def handle(self, cmd: Attempt) -> int:
        return submit_attempt(
            self.store,
            self.progress,
            cmd.token,
            cmd.topic_id,
            cmd.answers,
        )
```

The handler contains zero Dishka imports.

In the final architecture, the concrete store annotations would become our consumer-owned ports.

### What happens when we add a new use case?

Suppose we introduce `GetHistoryHandler`.

```python
@dataclass
class GetHistoryHandler:
    store: SubjectStore
    progress: ProgressStore
```

We register it with Mediary.

```python
mediator.register(GetHistory, GetHistoryHandler)
```

Dishka already knows how to supply both dependencies.

**No additional construction code is necessary.**

That is the maintenance benefit we're looking for.

---

# 3. Commands are now cleaner

The previous Mediary spike passed database repositories inside the command, which was convenient for experimentation but architecturally undesirable.

### Previous spike

```python
class Submit(Command[int]):
    store: SubjectStore
    progress: ProgressStore
    token: str
    topic_id: int | None
    answers: list[dict]
```

### Dishka spike

```python
class Attempt(Command[int]):
    token: str
    topic_id: int | None
    answers: list[dict]
```

The repositories are injected into the handler.

The subject is supplied through the operation context.

This gives us a useful separation.

| Component | Contains |
|---|---|
| Command | What the user wants to accomplish |
| Operation context | Which subject and representation are active |
| Handler | How the operation is performed |
| Dependencies | What the handler requires |
| Providers | How implementations are constructed |

This becomes particularly valuable once multiple knowledge representations are introduced.

---

# 4. Multiple subject and representation support

I created two temporary subjects and executed twelve concurrent searches, alternating between them.

```text
Application container
│
├── Shared model manager
│
├── Operation 1
│   ├── Subject TEST
│   ├── SubjectStore TEST
│   └── SearchHandler
│
├── Operation 2
│   ├── Subject OTHER
│   ├── SubjectStore OTHER
│   └── SearchHandler
│
└── ... ten additional operations
```

The observed results were:

| Resource | Instances |
|---|---:|
| Application container | 1 |
| Model manager | 1 |
| Model initializations | 1 |
| Subject store objects | 12 |
| Cross-subject result leaks | 0 |

I also tested an alternative provider selecting between two deterministic embedding implementations.

```text
Representation A → First embedding behavior
Representation B → Second embedding behavior
Representation A → First embedding behavior
```

The top-ranked pages were:

| Profile | Top result |
|---|---:|
| A | Page 1 |
| B | Page 2 |
| A | Page 1 |

The first model instance was reused when switching back.

This demonstrates that our proposed representation selection mechanism can work alongside Dishka's scoped dependency resolution.

The test used simulated representation profiles against one compatible test index. Actual multiple-index persistence and MeMo integration remain future work.

---

# 5. Memory and lazy model initialization

This was a particularly important check given your concerns about memory consumption.

I used Groundly's existing `LazyModel` implementation with a deterministic fake inference backend.

The experiment verified that:

- Container construction didn't load model weights.
- Resolving a handler didn't load model weights.
- The first retrieval initialized the model.
- Concurrent retrieval reused the same manager.
- No heavy ML libraries were imported during the bootstrap benchmark.

The following architecture therefore remains viable.

```text
Dishka application scope
          │
          ↓
    Shared model manager
          │
    ┌─────┴─────┐
    ↓           ↓
 Unloaded     Loaded
    ↑           │
    └── Idle ───┘
```

Dishka manages the identity of the resource manager. Groundly retains control of model loading, inference synchronization and idle unloading.

We can preserve our existing model lifecycle infrastructure.

---

# 6. Startup overhead — measured

I benchmarked both composition approaches across 15 measured fresh Python processes each, alternating their execution order after warm-up.

Both loaded the same application operations and registered the same two handlers.

| Measurement | Manual DI | Dishka | Difference |
|---|---:|---:|---:|
| Median bootstrap | 137.03 ms | 193.12 ms | +56.09 ms |
| Minimum bootstrap | 128.91 ms | 180.92 ms | +52.01 ms |
| Maximum bootstrap | 143.01 ms | 230.42 ms | +87.41 ms |
| Median total process | 208.70 ms | 270.04 ms | +61.34 ms |

These are measurements of the disposable bootstrap implementation, including imports and construction. They aren't whole-application startup measurements.

### Practical interpretation

| Use case | Impact |
|---|---|
| `groundly start` | Small one-time cost |
| Long-running MCP session | Small one-time cost |
| Indexing a course | Negligible relative to computational work |
| Agent execution | Negligible relative to host startup |
| Short CLI commands | Potentially noticeable |

I would avoid initializing the entire application dependency graph for commands such as:

```bash
groundly --version
groundly --help
```

We should preserve lightweight CLI imports and construct the application runtime only when an operation requires it.

Given our maintainability goals, I consider the measured overhead acceptable.

---

# 7. The most important finding — cancellation

We suspected a potential resource lifetime issue during the previous discussion.

**I reproduced it.**

Dishka provides automatic cleanup when a scope exits. Mediary moves synchronous handlers onto worker threads. Cancelling the awaiting coroutine can close the scope while that worker is still running.

## Experiment A — request-owned resource

Observed event order:

```text
1. Resource opened
2. Handler started
3. Resource closed
4. Handler accessed closed resource
5. Handler finished
```

This is unsafe for resources such as:

- Extraction subprocesses.
- Active model inference sessions.
- Database connections.
- Sandbox environments.
- Temporary work directories.

## Experiment B — job-owned resource

I repeated the experiment with an independently owned background task whose execution was protected from cancellation of its waiting request.

Observed event order:

```text
1. Resource opened
2. Handler started
3. Handler accessed open resource
4. Handler finished
5. Resource closed
```

This worked correctly under the tested cancellation scenario.

### Architectural consequence

We should distinguish the lifetime of a request from the lifetime of the work it initiates.

```text
HTTP request
    │
    ↓
StartIndexing command
    │
    ↓
Job manager ───────────────┐
    │                      │
 Return JobId              ↓
                    Independent job scope
                           │
                    Extraction worker
                           │
                    Indexing pipeline
                           │
                    Cleanup on completion
```

A request disappearing must never implicitly invalidate resources still used by a running job.

The tested solution covers cancellation of the waiting request. Explicit job cancellation and application shutdown will still require coordinated termination.

---

# 8. SQLite thread compatibility

I deliberately tested both a raw SQLite connection and Groundly's existing repository implementation.

| Injection approach | Result |
|---|---|
| Inject an already-open SQLite connection into a worker-thread handler | ❌ Thread ownership error |
| Inject `SubjectStore` and open its connection inside execution | ✅ Passed |

This validates our earlier architectural decision regarding shared infrastructure.

We should inject:

- Repository adapters.
- Connection factories.
- Database configuration.
- Lightweight database handles.

We should avoid injecting thread-bound live connections into handlers that may execute on another thread.

Our current thread-local connection approach in [store.py](groundly/core/store.py#L417) is valuable and should be preserved throughout the refactor.

---

# 9. Missing dependencies and architecture enforcement

One particularly useful feature I verified is Dishka's graph validation.

I deliberately constructed the container without registering the required storage and model providers.

Dishka rejected the dependency graph during construction with `GraphMissingFactoryError`.

This means that if someone introduces a new handler:

```python
@dataclass
class GetStatisticsHandler:
    statistics: StatisticsReader
```

and forgets to provide `StatisticsReader`, a container construction test can catch the missing dependency before a student invokes that feature.

Combined with our intended architecture enforcement, we would have several complementary checks.

| Tool | Responsibility |
|---|---|
| Pyrefly | Type compatibility |
| Import Linter or Tach | Module dependency boundaries |
| Dishka | Dependency graph completeness |
| Mediary | Handler registration and dispatch |
| pytest | Behavioral and lifecycle guarantees |

This is particularly helpful for future development with AI coding agents.

---

# 10. Proposed DI architecture

Based on the experiment, I would adopt the following combination.

```text
groundly/
├── bootstrap/
│   ├── container.py
│   ├── runtime.py
│   ├── registration.py
│   └── providers/
│       ├── configuration.py
│       ├── storage.py
│       ├── models.py
│       ├── ingestion.py
│       ├── retrieval.py
│       ├── assessment.py
│       ├── execution.py
│       └── observability.py
│
├── application/
│   ├── context.py
│   └── middleware/
│       ├── tracing.py
│       └── errors.py
│
├── ingestion/
├── retrieval/
├── assessment/
├── verification/
├── execution/
└── ...
```

### Dependency lifetime ownership

| Resource | Dishka responsibility | Groundly responsibility |
|---|---|---|
| Application services | Construct and reuse | Business behavior |
| Handlers | Resolve per dispatch | Execute operation |
| Repositories | Construct per operation | Transactions |
| Model managers | Share across application | Load and unload weights |
| Agent runner | Application lifetime | Queue and cancellation |
| Extraction workers | Supply factories or job-scoped resources | Worker execution |
| Sandbox environments | Supply runtime managers | Isolation and termination |
| Trace recorder | Shared dependency | Privacy, retention, buffering |
| Knowledge representations | Supply contextual dependencies | Selection and compatibility |

### Framework import rules

| Module layer | Mediary | Dishka |
|---|:---:|:---:|
| Domain | ❌ | ❌ |
| Ports | ❌ | ❌ |
| Commands and queries | ✅ | ❌ |
| Handlers | If needed | ❌ |
| Adapters | Generally no | ❌ |
| Bootstrap | ✅ | ✅ |
| Host integration | ✅ | ✅ |

This keeps the dependency injection framework localized and replaceable.

---

# 11. Final recommendation

I would adopt:

| Technology | Version | Purpose |
|---|---|---|
| **Mediary** | `0.4.0` | Typed CQRS, dispatch, notifications and middleware |
| **Dishka** | `1.10.1` | Dependency resolution, application composition and scoped resources |

With four architectural safeguards:

1. Keep Dishka outside business logic.
2. Preserve explicit model and worker lifecycle managers.
3. Give long-running jobs independent resource scopes.
4. Inject repositories and factories instead of live thread-bound connections.

I believe this combination is justified by Groundly's planned number of interchangeable implementations and application operations.

## Spike artifacts

You can inspect the disposable experiment directly:

- [Shared operation handlers](/tmp/groundly-mediary.wFzEDO/shared_ops.py)
- [Manual dependency injection](/tmp/groundly-mediary.wFzEDO/manual.py)
- [Dishka implementation](/tmp/groundly-mediary.wFzEDO/wired.py)
- [Compatibility tests](/tmp/groundly-mediary.wFzEDO/test_di.py)
- [Test results](/tmp/groundly-mediary.wFzEDO/di_result)
- [Startup benchmark](/tmp/groundly-mediary.wFzEDO/timing.py)

---

**Are you happy to lock in Dishka alongside Mediary?**

If so, I suggest our next discussion covers **domain events and background job architecture**. The cancellation experiment demonstrated why we should establish those boundaries before designing the final module structure.

*The repository remains clean. Dependencies were installed exclusively into temporary directories. Tests used Python 3.14.6, temporary databases, fake inference backends and in-process host integrations. Real model memory consumption, production shutdown races and other supported platforms remain untested.*

> proceed

<details><summary>1 previous message</summary>

> I’ll take Dishka and Mediary as agreed and move on to domain events and background jobs. I’ll trace how Groundly currently handles completion, cancellation, and reconnects so we can decide what’s worth sharing across workloads.
</details>

Let's lock in **Mediary + Dishka**, with the lifecycle safeguards established during our compatibility spikes.

# Discussion 7 — Domain events and background jobs

I think this is one of the most important remaining architectural decisions. It affects how independently we can extend Groundly's functionality, how responsive the UI feels, and how safely we manage expensive operations.

I'd separate this discussion into two related concerns:

1. **Domain events** — how modules communicate when something happens.
2. **Background jobs** — how we execute and manage long-running work.

Both benefit from our mediator architecture, but they have different reliability requirements.

---

# 1. What Groundly already has

We already have several independent mechanisms for executing operations and communicating changes.

| Existing mechanism | Implementation | Purpose |
|---|---|---|
| Agent run queue | [runs.py](groundly/web/runs.py) | FIFO execution, cancellation, settlement |
| Agent events | [driver.py](groundly/web/driver.py) | Agent lifecycle and tool updates |
| SSE subscriptions | [app.py](groundly/web/app.py#L774) | Live frontend updates |
| Backup workers | [backup.py](groundly/web/backup.py) | Background backup and restore |
| Extraction subprocess | [extract.py](groundly/ingestion/extract.py) | Document processing |
| Indexing callbacks | [pipeline.py](groundly/ingestion/pipeline.py) | File-level progress |
| Activity database | [activity.py](groundly/core/activity.py) | Cross-process activity reporting |
| Query invalidation | [run.svelte.ts](web/src/lib/run.svelte.ts) | Refresh frontend state |

These were introduced independently as features were added.

The opportunity is to establish common conventions before introducing additional mechanisms for MeMo, programming exercises, alternative OCR, model installation and experimentation.

# 2. Domain events

## What is a domain event?

A domain event represents a meaningful fact about something that has already happened.

| Command | Resulting domain event |
|---|---|
| `CreateSubject` | `SubjectCreated` |
| `IndexMaterials` | `MaterialIndexed` |
| `SubmitTopicTree` | `TopicTreeUpdated` |
| `SubmitQuestions` | `QuestionsAccepted` |
| `SubmitAttempt` | `AttemptSubmitted` |
| `RecordReviews` | `AnswersReviewed` |
| `BuildRepresentation` | `RepresentationBuilt` |
| `SubmitSolution` | `SubmissionJudged` |

The difference between commands, queries and events becomes:

```text
Command     → Please do something
Query       → Tell me something
Event       → Something happened
```

Mediary already supports all three concepts.

## Why domain events help extensibility

Suppose a student finishes an assessment.

Today, the relevant operation might resemble:

```python
def submit_attempt(...):
    graded = grade_answers(...)
    return progress.add_attempt(..., graded)
```

Eventually, we might introduce:

- Learning streaks.
- Achievements.
- Study recommendations.
- Spaced repetition.
- Updated dashboard statistics.
- A recent activity feed.
- Notifications to connected devices.

Without events, the submission handler risks accumulating these responsibilities.

```python
def submit_attempt(...):
    attempt = save_attempt(...)

    update_streak(attempt)
    update_achievements(attempt)
    refresh_statistics(attempt)
    update_recommendations(attempt)
    notify_devices(attempt)

    return attempt
```

Every new feature requires revisiting an existing workflow.

With domain events:

```text
                  SubmitAttempt
                        │
                        ↓
                Persist assessment
                        │
                        ↓
                AttemptSubmitted
                        │
       ┌────────┬───────┼────────┬─────────┐
       ↓        ↓       ↓        ↓         ↓
    Activity  Streaks  UI    Statistics  Recommendations
```

The assessment module can remain independent of future features that react to completed assessments.

This is a genuine maintainability advantage for Groundly.

---

# 3. What would domain events look like?

Each feature would own the facts it publishes.

```text
assessment/
├── domain/
│   ├── models.py
│   ├── grading.py
│   ├── mastery.py
│   └── events.py
├── application/
├── ports/
└── adapters/
```

For example:

```python
@dataclass(frozen=True)
class AttemptSubmitted:
    subject_id: str
    attempt_id: int
    question_count: int
```

```python
@dataclass(frozen=True)
class AnswersReviewed:
    subject_id: str
    answer_ids: tuple[int, ...]
```

The events contain sufficient identifiers for interested subscribers to retrieve the information they need.

We should avoid embedding entire questions, answers, documents or database entities in event messages.

A future activity module might subscribe to `AttemptSubmitted`.

```python
class RecordAttemptActivity:
    def __init__(self, activity: ActivityWriter):
        self.activity = activity

    async def handle(self, event: AttemptSubmitted):
        self.activity.record_attempt(
            event.subject_id,
            event.attempt_id,
        )
```

The application integration would register the event type and subscriber with Mediary, keeping framework-specific decorators out of the domain if we retain our agreed dependency rules.

## Who owns an event?

The module publishing the fact owns its definition. The module reacting to it owns the subscriber.

```text
assessment/
└── domain/
    └── events.py
        └── AttemptSubmitted

activity/
└── application/
    └── subscribers/
        └── record_attempt.py

recommendations/
└── application/
    └── subscribers/
        └── update_recommendations.py
```

This prevents us from creating a centralized `events.py` containing every event in the application.

---

# 4. We need several distinct kinds of events

I would avoid treating every notification as a domain event.

Groundly has at least four different categories.

| Category | Example | Purpose |
|---|---|---|
| Domain event | `AttemptSubmitted` | A business fact |
| Job event | `IndexingProgress` | Execution status |
| Agent event | `ToolStart` | External agent activity |
| Telemetry event | `SpanStarted` | Diagnostics and performance |

These have different requirements.

| Property | Domain | Job | Agent | Telemetry |
|---|---|---|---|---|
| Frequency | Low | Medium | Potentially high | Potentially very high |
| Ordering | Sometimes critical | Important | Important | Context-dependent |
| Contains business facts | Yes | Sometimes | Sometimes | Limited |
| Suitable for Mediary publication | Yes | Selectively | Selectively | Generally no |
| Suitable for live UI | Yes | Yes | Yes | Inspector only |

For example, every token emitted by an ACP host shouldn't be published through the application's domain event mechanism.

We already have an efficient specialized stream for that.

Similarly, every embedding batch shouldn't trigger several generic event subscribers when direct instrumentation is sufficient.

## Proposed communication model

```text
Business operations
      │
      └── Domain events ──────→ Mediary subscribers

Long-running operations
      │
      └── Job progress ───────→ Job observers / SSE

Agent execution
      │
      └── Agent events ───────→ Runner / live stream

All operations
      │
      └── Instrumentation ────→ OpenTelemetry
```

Each mechanism has a clear responsibility.

---

# 5. Event delivery — how reliable should events be?

This is the first important design choice.

## Option A — In-process notifications

After completing an operation, publish an event through Mediary.

```text
Commit assessment
        ↓
Publish AttemptSubmitted
        ↓
Execute subscribers
```

### Advantages

- Simple implementation.
- No additional database tables.
- No external infrastructure.
- Excellent for live UI notifications.
- Easy to extend with new subscribers.

### Disadvantages

- A process crash can lose an event.
- Slow subscribers may delay a response.
- Separate Groundly processes don't automatically receive the event.
- Subscriber exceptions require isolation.

### Groundly fit

Excellent for optional notifications and recoverable reactions.

## Option B — Persistent event outbox

Store an event alongside the business change in the same database transaction.

```text
SQLite transaction
├── Insert attempt
├── Insert answers
└── Insert outbox event
        │
        ↓
      Commit
        │
        ↓
Process pending events
```

If the application crashes before processing a notification, the event remains available for later delivery.

### Advantages

- Durable event delivery.
- Recovery after interruptions.
- Can support communication across processes.
- Useful for reactions that must eventually happen.

### Disadvantages

- Additional schema and migrations.
- Requires event retention and cleanup.
- Subscribers must handle duplicate delivery.
- More complicated backup, interchange and privacy rules.
- Groundly has multiple database files with separate transaction boundaries.

### Groundly fit

Potentially valuable later, especially if we introduce durable secondary workflows. I wouldn't introduce it for every event today.

## Option C — In-process events with authoritative state reconciliation

Use Mediary notifications for immediate reactions while retaining authoritative state in existing stores.

```text
Persist assessment
        │
        ├── Publish event
        │       └── Notify connected UI
        │
        └── Authoritative database
                └── Recover state on refresh
```

If a notification is missed, the UI retrieves the correct state when reconnecting.

Derived information can be recomputed from authoritative records.

For cross-process visibility, we can retain and evolve our existing activity reporting mechanism.

### Groundly fit

**This is my recommendation.**

We already own most of the necessary infrastructure.

---

# 6. Groundly's cross-process complication

Our architecture differs from a conventional single-process web application.

A student may have:

```text
Groundly Start
├── Web UI
├── Shared models
└── Agent runner

Independent terminal
└── groundly index

Codex
└── groundly mcp

Claude
└── groundly mcp
```

Each process has its own Mediary instance and Dishka container.

An event published by `groundly index` won't automatically appear in the mediator running inside `groundly start`.

Groundly already addresses part of this through [activity.db](groundly/core/activity.py).

MCP and indexing processes write best-effort activity records. The page reads snapshots.

I would preserve this distinction.

```text
Process-local communication
└── Mediary domain events

Cross-process activity visibility
└── activity.db

Authoritative subject information
├── store.db
├── progress.db
└── manifest.json

Diagnostic information
└── traces.db
```

The browser can subsequently refresh affected queries when a meaningful external activity is observed.

We should avoid turning `activity.db` into a critical message broker. Its current best-effort guarantee is useful.

---

# 7. Background job architecture

Now let's consider the operations that take significant time.

| Operation | Duration | Resource concerns |
|---|---|---|
| Search | Usually short | Model inference |
| Generate questions | Seconds to minutes | External agent, verification |
| Index materials | Seconds to hours | OCR, RAM, CPU, disk |
| Install models | Minutes | Network, disk |
| Build MeMo representation | Potentially hours | Accelerator, memory |
| Create backup | Seconds to minutes | Disk |
| Restore backup | Seconds to minutes | Storage consistency |
| Execute programming tests | Seconds | Isolation, CPU, memory |
| Run experiments | Minutes to hours | Multiple resource types |

Currently, some are synchronous, some use threads, some use subprocesses and some have their own queue.

We need to decide how much of their lifecycle to unify.

## Option A — Independent job implementations

Continue managing each workload within its module.

```text
execution/
└── Runner

ingestion/
└── IngestionPipeline

backup/
└── BackupService

programming/
└── SubmissionRunner

knowledge/
└── RepresentationBuilder
```

### Advantages

- Each implementation matches its specific workload.
- Straightforward ownership.
- Minimal migration.
- No generic scheduler abstraction.

### Disadvantages

- Repeated cancellation logic.
- Multiple status representations.
- Separate UI monitoring implementations.
- Harder to coordinate memory-intensive workloads.
- Repeated queue and cleanup mechanisms.

This is effectively our current direction.

---

## Option B — One universal job engine

Every background operation executes through the same manager.

```text
                    JobManager
                        │
          ┌─────────────┼─────────────┐
          ↓             ↓             ↓
       Agent job    Indexing job   Backup job
          │             │             │
       Executor      Executor      Executor
```

The manager owns scheduling, execution, cancellation, progress and cleanup.

### Advantages

- Consistent application behavior.
- Centralized job history.
- One monitoring UI.
- Shared cancellation mechanism.
- Easier resource coordination.

### Disadvantages

These workloads have dramatically different semantics.

An ACP process may commit verified questions while cancellation occurs. A backup restore may require an uninterrupted atomic operation. An OCR worker may crash and need replacement. A student submission needs enforced sandbox termination.

A single generic engine could become an enormous abstraction containing exceptions for every workload.

---

## Option C — Shared job lifecycle with specialized executors

This would be my preferred approach.

```text
                   Job coordination
                          │
          ┌───────────────┼──────────────┐
          │               │              │
      Job registry    Job status     Cancellation
          │               │              │
          └───────────────┼──────────────┘
                          │
          ┌───────────────┼──────────────┐
          ↓               ↓              ↓
     AgentRunner    IndexingRunner   BackupRunner
          │               │              │
     ACP adapter    OCR workers      Filesystem
```

The shared layer defines how jobs are identified, observed and controlled.

Each executor retains responsibility for its own execution, stopping and cleanup guarantees.

This aligns well with our earlier adapter ownership decision.

---

# 8. What a common job interface could look like

I would start with a small shared lifecycle.

```text
Queued
   │
   ↓
Running ────────────→ Succeeded
   │
   ├───────────────→ Failed
   │
   ↓
Cancelling
   │
   ↓
Cancelled
```

And include an interrupted state for jobs whose worker or owning process disappears unexpectedly.

A cancellation request may still end in success or failure if completion wins the race.

### Proposed common fields

| Field | Purpose |
|---|---|
| `job_id` | Stable execution identity |
| `kind` | Indexing, agent execution, backup, etc. |
| `subject_id` | Optional subject scope |
| `representation_id` | Optional representation scope |
| `status` | Current lifecycle state |
| `created_at` | Submission time |
| `started_at` | Execution start |
| `finished_at` | Completion time |
| `progress` | Optional structured progress |
| `can_cancel` | Current cancellation capability |
| `trace_id` | Optional diagnostic reference |
| `error` | Typed failure category |

Specialized results would remain owned by each feature.

For example:

| Job | Specialized result |
|---|---|
| Indexing | Indexed, skipped and failed materials |
| Agent run | Host outcome, isolation result and confirmed writes |
| Backup | Archive identity and completion details |
| Programming | Verdicts, execution time and resource usage |
| MeMo | Produced model artifact and compatibility identity |

We shouldn't reduce every operation to a percentage and a success boolean.

---

# 9. Integration with CQRS and Dishka

The proposed architecture fits what we've already selected.

```text
                 StartIndexing
                       │
                    Mediary
                       │
               Command handler
                       │
               Job coordinator
                       │
                  Return JobId
                       │
              Independent job scope
                       │
                     Dishka
                       │
               IngestionPipeline
                       │
              Specialized resources
```

The externally accessible application operations could be:

### Commands

```text
StartIndexing
StartAgentRun
CreateBackup
BuildRepresentation
SubmitSolution
CancelJob
```

### Queries

```text
GetJob
ListActiveJobs
GetJobHistory
```

### Streams

```text
WatchJob
WatchActiveJobs
```

Each host could consume the same operations according to its permissions.

The CLI could wait for completion and show terminal progress. The web interface could observe a job asynchronously. MCP could expose specifically authorized operations.

We could retain standalone CLI execution without requiring a running server.

---

# 10. Memory-aware execution

Given your concern about memory consumption, I would also consider resource coordination an eventual responsibility of the job layer.

A single student can still accidentally initiate several expensive operations simultaneously.

For example:

```text
Index 1,000-page textbook
        +
Build alternative knowledge representation
        +
Run embedding comparison
        +
Generate questions using an ACP host
```

A lightweight execution policy could eventually prevent multiple heavy workloads from unnecessarily competing for memory.

| Resource category | Example workloads |
|---|---|
| Document processing | OCR, PDF conversion |
| Local inference | Embedding and reranking |
| Training | MeMo or experimental models |
| External agent | ACP execution |
| Storage maintenance | Backup and restore |
| Isolated execution | Programming submissions |

I wouldn't introduce a generalized resource scheduler yet.

We can preserve existing workload-specific policies and introduce coordination when we have measurements for actual competing workloads.

---

# 11. The important remaining decision — job persistence

There is one major decision that affects how we design the entire job system.

Currently, Groundly's agent queue is intentionally held in memory. Closing the page server drops queued work and stops the active run.

We previously agreed that Groundly should retain explicit startup and avoid permanent background services.

That still allows several approaches.

| | A. In-memory jobs | B. Persistent job history | C. Resumable persistent jobs |
|---|---|---|---|
| Survives browser refresh | Yes | Yes | Yes |
| Survives server restart as history | No | Yes | Yes |
| Automatically resumes work | No | No | Where supported |
| Shows interrupted operations | Limited | Yes | Yes |
| Persistent job database | No | Yes | Yes |
| Recovery complexity | Low | Medium | High |
| Suitable for long experiments | Limited | Good | Excellent |

**I would recommend B initially.**

Persist job metadata and terminal outcomes, mark interrupted jobs accurately when their execution owner disappears, and require explicit user action to restart unfinished work.

We can later introduce resumability selectively for indexing and expensive knowledge representation builds.

A persistent job history would be independent of OpenTelemetry traces, since traces are disposable and may expire or be disabled.

---

## My proposed direction

| Concern | Recommendation |
|---|---|
| Domain events | Mediary in-process notifications |
| Event reliability | Authoritative persistence with reconciliation |
| Cross-process visibility | Existing activity infrastructure |
| Job architecture | Shared lifecycle, specialized executors |
| Resource lifetime | Independent Dishka job scopes |
| Execution control | CQRS commands and queries |
| Live updates | SSE |
| Diagnostics | OpenTelemetry |
| Job persistence | Persistent history, explicit restart |
| Automatic job resumption | Deferred |

**How would you like Groundly to behave when the student closes the server during an expensive operation?**

My preference is to retain the completed work and persistent job history, mark the interrupted operation appropriately, and allow the student to resume or restart it explicitly where supported. That keeps Groundly predictable and avoids unexpected resource consumption on the next `groundly start`.

*This remains architectural exploration. No repository files were changed. Persistent job history would revise our existing in-memory queue decision and should be recorded explicitly in the eventual specification.*

> lets go with B

Agreed. **B — persistent job history with explicit restart.**

Groundly will retain execution history across application restarts without automatically restarting expensive operations.

# Decision 7 — Background jobs

## Job lifecycle

```text
Queued
   │
   ↓
Running ─────────────────→ Succeeded
   │
   ├────────────────────→ Failed
   │
   ├────────────────────→ Interrupted
   │
   ↓
Cancelling
   │
   ↓
Cancelled
```

Cancellation and completion races must preserve the actual outcome, including any already committed changes.

## Persistence behavior

| Scenario | Expected behavior |
|---|---|
| Browser refresh | Job continues |
| Browser closed | Job continues while its owning process runs |
| Explicit cancellation | Request termination and preserve committed work |
| Server shutdown | Shut down owned work safely and record its outcome |
| Unexpected crash | Reconcile unfinished jobs as interrupted |
| Next `groundly start` | Display history without automatically restarting work |
| Explicit retry | Create a new execution linked to the previous job |

Executions owned by independent CLI processes should remain unaffected by shutting down the web server.

## Separating operational data

This gives us four distinct categories of persisted information.

| Database | Responsibility | Retention |
|---|---|---|
| `store.db` | Course knowledge and question bank | Subject lifetime |
| `progress.db` | Student attempts and grading | Student-controlled |
| `activity.db` | Cross-process activity visibility | Short-lived |
| `jobs.db`¹ | Execution history and outcomes | Configurable |
| `traces.db`¹ | Diagnostic spans and performance | Disposable |

¹ Proposed future databases. We should evaluate whether job history deserves a separate physical database during the persistence discussion.

A trace expiring must never remove a job's recorded outcome. Clearing job history must never delete indexed materials or student progress.

---

# Updated architecture decisions

| Concern | Decision |
|---|---|
| Product | Single student-facing application |
| Distribution | Single primary installation |
| Startup | Explicit `groundly start` |
| Knowledge | Multiple representations per subject |
| Architecture | Modular monolith |
| Module organization | Uniform architectural layers |
| Interfaces | Provider-owned inbound, consumer-owned outbound |
| Adapters | Feature-owned with shared infrastructure |
| Application operations | Typed CQRS |
| Mediator | Mediary |
| Dependency injection | Dishka |
| Domain events | In-process notifications with state reconciliation |
| Background execution | Shared lifecycle, specialized executors |
| Job persistence | Persistent history, explicit restart |

---

# Next discussion — Knowledge architecture

I think we're now ready to tackle the most important architectural question specific to Groundly.

**How should we represent knowledge so that classic RAG, MeMo and future approaches can coexist without redesigning the application each time?**

Before diving into individual OCR engines, retrieval algorithms and model implementations, we should establish what an interchangeable knowledge system actually provides.

Today, Groundly's architecture largely assumes:

```text
Materials
    ↓
Extraction
    ↓
Chunking
    ↓
Embedding
    ↓
Vector + lexical storage
    ↓
Retrieval
    ↓
Cited chunks
```

That works well for classic RAG.

MeMo introduces a different lifecycle.

```text
Materials
    ↓
Extraction
    ↓
Training dataset generation
    ↓
Memory model training
    ↓
Model weights
    ↓
Memory inference
    ↓
Generated knowledge
```

Future approaches might include:

- Graph-based retrieval.
- Hierarchical document retrieval.
- Multimodal retrieval.
- Learned memory combined with traditional retrieval.
- Late-interaction retrieval models.
- Alternative document representations.

Some of these share processing stages. Others have fundamentally different outputs.

## The fundamental architectural decision

I see three possible approaches.

### A. Universal retrieval interface

Every knowledge system must return cited chunks through the same interface.

```python
class KnowledgeBackend(Protocol):
    def search(self, query: str) -> list[Hit]: ...
```

Simple, consistent and compatible with existing verification guarantees.

However, generative memory systems may be unable to provide authentic source chunks directly.

### B. Capability-based knowledge systems

Every knowledge system declares the capabilities it supports.

```text
Knowledge system
├── Build representation
├── Search evidence         Optional
├── Recall knowledge       Optional
├── Resolve citations      Optional
├── Generate context       Optional
└── Incremental updates    Optional
```

| Capability | Classic RAG | MeMo | Hybrid MeMo + RAG |
|---|:---:|:---:|:---:|
| Search original chunks | ✓ | — | ✓ |
| Recall learned knowledge | — | ✓ | ✓ |
| Direct citations | ✓ | Not guaranteed | Possible through retrieval |
| Incremental indexing | ✓ | Strategy-dependent | Strategy-dependent |
| Independent evidence verification | ✓ | Requires complementary evidence | ✓ |

The application selects operations according to available capabilities.

### C. Composable knowledge pipelines

Instead of selecting one backend, students can construct combinations of interchangeable processing stages.

```text
                     Materials
                         │
                     Extraction
                         │
              ┌──────────┴──────────┐
              ↓                     ↓
         RAG indexing          MeMo training
              │                     │
              ↓                     ↓
         Evidence search       Memory recall
              │                     │
              └──────────┬──────────┘
                         ↓
                  Context assembly
                         ↓
                    Verification
```

This provides considerably more experimental flexibility, with additional complexity around compatibility, provenance and resource management.

## My initial recommendation

**B as the primary architecture, with C available through explicitly implemented composite backends.**

For example, Groundly could offer:

```text
Data Structures
├── Classic RAG
├── Alternative RAG
├── MeMo
└── MeMo + RAG
```

Students could select and compare these representations without having to configure an arbitrary computational pipeline.

Each implementation could internally compose its own processing stages.

The most important question before we go further is **whether you want MeMo and other future knowledge systems to be usable independently for student-facing question generation and studying, or whether every generated assessment must continue to be verified against original source material regardless of the selected knowledge system.**

That decision affects our core grounding guarantees, the knowledge interfaces and what we can legitimately claim when comparing the different approaches.

*No implementation changes yet. The knowledge backend alternatives remain proposals, and MeMo's practical hardware requirements and citation capabilities still need evaluation.*

> B

Agreed. **B — capability-based knowledge systems.**

This gives Groundly the flexibility to support fundamentally different knowledge representations without forcing them into a universal retrieval interface.

# Decision 8 — Knowledge architecture

Each subject can contain multiple knowledge representations. Each representation declares its supported capabilities.

```text
Subject
├── Materials
├── Knowledge representations
│   ├── Classic RAG
│   ├── Alternative RAG
│   ├── MeMo
│   └── Future implementations
├── Topic tree
├── Assessments
└── Student progress
```

## Proposed capability contracts

| Interface | Responsibility |
|---|---|
| `RepresentationBuilder` | Construct a knowledge representation |
| `EvidenceSearcher` | Retrieve original source passages |
| `KnowledgeRecaller` | Recall knowledge from learned representations |
| `CitationResolver` | Resolve references to original materials |
| `IncrementalUpdater` | Incorporate additional materials |
| `RepresentationInspector` | Report metadata, compatibility and statistics |

An implementation satisfies only the interfaces corresponding to its capabilities.

```text
Classic RAG
├── RepresentationBuilder
├── EvidenceSearcher
├── CitationResolver
├── IncrementalUpdater
└── RepresentationInspector

MeMo
├── RepresentationBuilder
├── KnowledgeRecaller
└── RepresentationInspector
```

Future composite implementations could combine both sets of capabilities.

## One decision we should settle separately

Your selection establishes the knowledge architecture. We still need to establish the **grounding policy** for alternative knowledge systems.

Consider a student who builds a MeMo representation and asks Groundly to generate exam questions.

### A. Representation-dependent verification

Each representation determines how its generated knowledge is verified. MeMo could operate independently without original source citations.

- Greater experimental freedom.
- Different trust guarantees across representations.
- Potential for unsupported questions entering the question bank.

### B. Universal source-grounded verification

Every representation can contribute knowledge to question generation, but accepted assessment content must pass verification against original course materials.

```text
Classic RAG ────┐
                ├──→ Agent generates questions
MeMo ───────────┘              │
                               ↓
                    Independent verification
                               │
                       Original materials
                               │
                               ↓
                        Question bank
```

- Preserves Groundly's existing grounding guarantees.
- Allows fair evaluation of alternative knowledge systems.
- Requires an independent evidence retrieval capability for representations that cannot supply citations.

### C. Configurable verification policies

Students can explicitly choose between grounded and experimental assessments, with provenance and trust status preserved separately.

- Maximum flexibility.
- More complicated question-bank semantics.
- Requires communicating verification status throughout the UI, exports and grading workflows.

**I recommend B.** Groundly's ability to verify generated assessments against course materials is one of its strongest architectural properties. We can still evaluate MeMo's independent performance through experiments and knowledge-recall operations.

Which grounding policy should we adopt?

*The capability-based architecture is agreed in our discussion. No repository changes have been made, and the verification policy remains open.*

> B

Agreed. **Universal source-grounded verification**, regardless of the selected knowledge representation.

This establishes an important architectural invariant for Groundly.

# Decision 9 — Knowledge and verification independence

Knowledge systems can provide different forms of information. Verification remains independently responsible for determining whether generated assessments are supported by the original course materials.

```text
                Original materials
                        │
            ┌───────────┴───────────┐
            ↓                       ↓
   Knowledge representation    Evidence index
            │                       │
     ┌──────┴──────┐                │
     ↓             ↓                │
 Classic RAG     MeMo               │
     │             │                │
     └──────┬──────┘                │
            ↓                       │
      External agent                │
            │                       │
     Proposed assessment            │
            │                       │
            └───────────┬───────────┘
                        ↓
                  Verification
                        │
                  Accept / Reject
                        │
                        ↓
                  Question bank
```

### Implications

- Every knowledge representation can contribute to assessment generation.
- Generated knowledge is insufficient proof of correctness.
- Accepted assessment content requires verifiable original-source evidence.
- Experimental retrieval settings cannot silently change verification thresholds.
- Questions retain their generation provenance and authoritative citations.
- MeMo can be evaluated independently without weakening the assessment guarantees.

We can also reuse a compatible existing RAG index for verification, avoiding unnecessary duplicate indexing.

---

# Discussion 10 — Ingestion and OCR architecture

Now that we've established what knowledge representations consume and how verification works, we can move upstream.

Our current ingestion pipeline is approximately:

```text
Source file
    ↓
Format detection
    ↓
Docling extraction
    ↓
RapidOCR when required
    ↓
DoclingDocument
    ↓
Heading-aware chunking
    ↓
BGE-M3 embeddings
    ↓
SQLite
```

The main limitation is that several of these stages are coupled to Docling and the existing embedding model.

If we want to experiment with alternative OCR engines, document parsers and knowledge representations, we should decide how independently these stages can vary.

## 1. Distinguishing document processing responsibilities

| Stage | Responsibility |
|---|---|
| Format detection | Identify supported source formats |
| Page classification | Determine native text, scanned or mixed content |
| Rendering | Produce page images where needed |
| OCR | Recognize text from images |
| Layout analysis | Identify headings, paragraphs, tables and figures |
| Normalization | Produce a common document representation |
| Chunking | Divide content into meaningful units |
| Tokenization | Measure model-compatible input lengths |
| Representation building | Produce vectors, learned memory or other artifacts |

Different libraries combine several of these responsibilities.

Our architecture should accommodate both integrated document processors and individually replaceable components.

## 2. Three possible architectures

### A. Interchangeable complete document readers

Each reader owns the entire extraction process.

```text
DocumentReader
├── DoclingReader
├── AlternativeReader
└── NativePDFReader
         │
         ↓
   NormalizedDocument
```

**Advantages**
- Simple integration.
- Readers can exploit their native capabilities.
- Relatively small migration.
- Improved independence from Docling.

**Disadvantages**
- Difficult to compare OCR engines while holding layout processing constant.
- Potential duplication between readers.
- Less granular experimentation.

### B. Fully composable extraction pipeline

Every processing stage has its own interface.

```text
Document
    ↓
PageRenderer
    ↓
PageClassifier
    ↓
OcrEngine
    ↓
LayoutAnalyzer
    ↓
DocumentNormalizer
    ↓
NormalizedDocument
```

**Advantages**
- Excellent experimental control.
- Individual components can be benchmarked independently.
- Maximum implementation interchangeability.

**Disadvantages**
- Some document processors have inseparable internal stages.
- Many interfaces and intermediate data contracts.
- Potentially expensive conversion between representations.
- More difficult to preserve native extraction quality.

### C. Modular readers with replaceable internal stages

Expose one common document reader interface. Allow individual readers to support configurable internal components.

```text
DocumentReader
│
├── DoclingReader
│   ├── Native text extraction
│   ├── Layout analysis
│   └── Configurable OCR
│       ├── RapidOCR
│       ├── Tesseract
│       └── Other supported engines
│
├── NativePDFReader
│
└── AlternativeReader
    └── Integrated document processing
              │
              ↓
       NormalizedDocument
```

Each reader declares which options and interchangeable components it supports.

For example, a hypothetical student configuration could be:

| Setting | Selection |
|---|---|
| Document reader | Docling |
| OCR engine | RapidOCR |
| OCR language | Romanian |
| Page classification | Automatic |
| Chunking | Heading-aware |
| Knowledge system | Classic RAG |

Another reader might expose fewer settings because it performs layout recognition and OCR internally.

## 3. My recommendation

**C — Modular readers with replaceable internal stages.**

It follows the capability-based architecture we've already selected for knowledge systems.

It would also allow us to independently extend the existing [extract_worker.py](groundly/ingestion/extract_worker.py) implementation without introducing an overly generic document processing framework.

The key architectural improvement would be introducing a Groundly-owned normalized document contract. Today, even our `PageReader` interface returns `DoclingDocument`, which couples downstream processing to a specific implementation.

We should eventually design that contract carefully enough to preserve:

- Original page numbering.
- Blank pages.
- Verbatim text.
- Heading hierarchy.
- Reading order.
- Tables.
- Code blocks.
- Mathematical expressions where available.
- Source provenance.

**Which extraction architecture would you prefer — A, B or C?**

I'd lean strongly toward C, particularly because you want to compare OCR technologies and extend the application incrementally.

*No repository changes yet. The proposed OCR combinations are architectural examples, and individual engine compatibility still needs validation.*

> lets go with C then for the full testing suite. also lets keep in mind that another type of indexing could be implemented in the future: an AST analyzer like codegraph and graphify and make host agents create code schematics and diagrams. so the composability

Agreed. **C — modular readers with replaceable internal stages.** We'll design this to support the full testing and comparison suite.

Your AST indexing example introduces an important architectural consideration. We've been thinking primarily in terms of document ingestion, but Groundly could eventually support several fundamentally different types of source material.

A computer science student might index:

- Lecture slides and textbooks.
- Laboratory assignments.
- Source code repositories.
- Algorithm implementations.
- Database schemas.
- Technical documentation.
- Existing architectural diagrams.

The ability to combine these could become one of Groundly's most interesting capabilities.

# Decision 10 — Composable ingestion

I would generalize our architecture from document ingestion to **source analysis and representation building**.

```text
                    Source materials
                           │
          ┌────────────────┼────────────────┐
          ↓                ↓                ↓
       Documents       Source code       Other sources
          │                │                │
     DocumentReader    CodeAnalyzer    Future analyzer
          │                │                │
          ↓                ↓                ↓
     Document IR        Code IR        Specialized IR
          │                │                │
          └────────────────┼────────────────┘
                           ↓
                 Representation builders
```

IR stands for Intermediate Representation. It's a structured, implementation-independent description of what an analyzer extracted.

A document and a source code repository don't need to share the same internal structure.

They should share common provenance and source identity conventions.

---

# 1. Introducing source analyzers

Our ingestion module could eventually support several families of analyzers.

```text
ingestion/
├── domain/
│   ├── source.py
│   ├── provenance.py
│   ├── document.py
│   └── code.py
├── application/
├── ports/
│   ├── source_analyzer.py
│   ├── document_reader.py
│   ├── code_analyzer.py
│   └── ocr_engine.py
└── adapters/
    ├── documents/
    │   ├── docling/
    │   └── native_pdf/
    └── code/
        ├── tree_sitter/
        └── ...
```

These are proposed future implementation locations. We wouldn't create unused adapters during the initial refactor.

## Document analysis

```text
PDF / PPTX / DOCX
       ↓
Document reader
       ↓
OCR and layout processing
       ↓
Pages, headings, paragraphs, tables
```

## Source code analysis

```text
Source files / Repository
       ↓
Language detection
       ↓
AST parsing
       ↓
Symbol extraction
       ↓
Relationship resolution
       ↓
Functions, classes, imports, calls, dependencies
```

## Future database analysis

```text
SQL schema / DDL
       ↓
SQL parser
       ↓
Schema analysis
       ↓
Tables, columns, constraints, relationships
```

Each analyzer can expose its own typed output while retaining common source references.

---

# 2. Separating analysis from indexing

This is the fundamental distinction I would introduce.

**An analyzer understands the source. A representation builder determines how that information becomes searchable or usable.**

For example, analyzing a Python repository could produce a structured representation from which we build several indexes.

```text
                  Python repository
                          │
                     AST analyzer
                          │
                  Structured code IR
                          │
           ┌──────────────┼──────────────┐
           ↓              ↓              ↓
      Symbol index   Dependency graph   Code chunks
           │              │              │
      Exact lookup    Graph traversal   Vector search
```

We could then reuse existing RAG functionality for source code without losing its structural information.

| Representation | What it enables |
|---|---|
| Vector index | Semantic code search |
| Lexical index | Exact identifier and text searches |
| Symbol index | Find definitions and references |
| Call graph | Identify callers and callees |
| Dependency graph | Understand module relationships |
| Knowledge graph | Connect concepts across materials |
| Learned memory | Experimental knowledge recall |

This also allows us to compare different representation builders using the same source analysis.

We don't need to persist every intermediate artifact initially. Our existing decision to support multiple representations per subject remains sufficient.

---

# 3. Extending Groundly's knowledge capabilities

Previously, we identified capabilities such as `EvidenceSearcher` and `KnowledgeRecaller`.

We can extend that concept naturally.

| Capability | Purpose |
|---|---|
| `EvidenceSearcher` | Retrieve original source passages |
| `KnowledgeRecaller` | Recall learned information |
| `CitationResolver` | Locate authoritative source evidence |
| `SymbolResolver` | Locate functions, classes and definitions |
| `ReferenceFinder` | Find symbol usages |
| `GraphTraverser` | Explore relationships |
| `StructureInspector` | Inspect a document or repository's hierarchy |
| `RepresentationBuilder` | Construct the corresponding representation |

A future code intelligence backend might implement:

```text
Code intelligence
├── RepresentationBuilder
├── SymbolResolver
├── ReferenceFinder
├── GraphTraverser
├── StructureInspector
└── CitationResolver
```

Classic RAG would continue implementing its existing capabilities independently.

This is precisely why our capability-based decision is useful.

---

# 4. Host-generated schematics and diagrams

This would fit particularly well with Groundly's existing no-LLM architecture.

Groundly could provide structured repository knowledge to the external host, which would generate explanations and diagrams.

```text
Student request
"Explain how authentication works"
          │
          ↓
     External agent
          │
          ↓
      Groundly MCP
          │
          ├── Find symbols
          ├── Inspect dependencies
          ├── Retrieve callers
          ├── Retrieve source evidence
          └── Search lecture materials
          │
          ↓
     External agent
          │
          ↓
    Generated schematic
```

Potential outputs include:

- Mermaid diagrams.
- UML class diagrams.
- Sequence diagrams.
- Architecture diagrams.
- Dependency graphs.
- Algorithm flowcharts.
- Annotated code explanations.
- Database entity-relationship diagrams.

These would be new agent workflows, alongside the existing map, write and grade workflows.

## Potential MCP tools

| Tool | Purpose |
|---|---|
| `find_symbol` | Locate a definition |
| `get_symbol` | Retrieve a symbol and its source |
| `find_references` | Locate usages |
| `get_callers` | Inspect incoming calls |
| `get_callees` | Inspect outgoing calls |
| `get_dependencies` | Inspect module dependencies |
| `get_subgraph` | Retrieve a bounded structural graph |
| `get_source_range` | Retrieve cited source lines |

These are hypothetical extensions requiring their own exposure and validation decisions.

Groundly could also render deterministic diagrams directly from verified graph data. Agent-generated diagrams could provide higher-level explanations and select relevant relationships.

---

# 5. A particularly interesting educational use case

Imagine a student indexes a Data Structures course.

```text
Data Structures
├── Materials
│   ├── Lecture 1.pdf
│   ├── Binary Trees.pdf
│   ├── Graph Algorithms.pdf
│   └── Laboratory repository/
│       ├── binary_tree.cpp
│       ├── dijkstra.cpp
│       └── graph.hpp
│
├── Knowledge representations
│   ├── Lecture RAG
│   ├── Code semantic index
│   ├── AST dependency graph
│   └── MeMo
│
├── Assessments
│   ├── Multiple choice
│   ├── Open answers
│   └── Programming exercises
│
└── Generated artifacts
    ├── Topic map
    ├── Algorithm flowcharts
    └── Code architecture diagrams
```

A student could ask:

> Compare my implementation of Dijkstra's algorithm with the implementation presented in Lecture 6. Generate a flowchart and explain where their complexity differs.

The host could combine:

1. Lecture retrieval through RAG.
2. Symbol resolution through the code index.
3. Structural analysis through the AST graph.
4. Source citations from both representations.
5. Diagram generation.
6. Potential execution through the programming sandbox.

This would connect several of our future modules without requiring them to depend directly on one another.

---

# 6. How this affects citations

Our existing citation model is primarily document-oriented.

[Hit](groundly/retrieval/hits.py) currently contains:

```python
chunk_id: int
text: str
filename: str
page: int | None
heading_path: str | None
score: float
```

This works well for documents.

Source code introduces different location requirements.

| Source type | Citation location |
|---|---|
| PDF | Page and heading |
| Markdown | Heading and line range |
| Source code | File, symbol and line range |
| Repository | Revision, file and line range |
| Database schema | Table, column or constraint |
| Diagram | Identifiable node or relationship |

I would plan for a future typed source-reference abstraction.

```text
SourceReference
├── DocumentReference
├── CodeReference
├── SchemaReference
└── Other specialized references
```

For code, preserving the indexed source revision or content digest is especially important. A line number alone can become invalid after the student modifies their implementation.

Our universal grounding policy should extend to code as well.

A generated exercise about a function must be verifiable against the original indexed source. Static relationships that are uncertain because of dynamic dispatch should remain explicitly uncertain.

---

# 7. How this affects the testing and research suite

With composability, we can compare multiple independent dimensions.

| Experiment | Variable | Held constant |
|---|---|---|
| OCR quality | OCR engine | Documents and evaluation references |
| Extraction quality | Document reader | Source materials |
| Chunking quality | Chunking strategy | Extracted document |
| Embedding quality | Embedding model | Chunks and queries |
| Retrieval quality | Search channels | Index and queries |
| Fusion quality | RRF vs weighted fusion | Channel rankings |
| Reranking quality | Reranker | Candidate set |
| Knowledge quality | RAG vs MeMo | Source corpus and evaluation questions |
| Code understanding | AST analyzer | Repository revision |
| Code retrieval | Semantic vs structural search | Repository and queries |
| Diagram accuracy | Generation workflow | Verified graph and source revision |
| Programming assessment | Judge implementation | Exercises and submissions |

This also introduces the possibility of evaluating composite approaches:

- Vector retrieval plus AST traversal.
- Lecture retrieval plus source code analysis.
- MeMo plus original-source evidence.
- Graph-assisted question generation.
- Programming exercises grounded in laboratory code.

The composability should exist in production modules so the evaluation suite exercises the same implementations students use.

---

# 8. One architectural refinement regarding composability

We now have two levels of composition to consider.

## A. Explicit composition through registered implementations

Groundly developers define supported combinations.

```text
Classic RAG
    = DocumentReader + Chunker + Embedder + Retriever

Code Intelligence
    = ASTAnalyzer + SymbolIndex + DependencyGraph

Code RAG
    = ASTAnalyzer + CodeChunker + Embedder + Retriever
```

Students select from validated configurations.

**Advantages**
- Predictable behavior.
- Straightforward compatibility validation.
- Easier reproduction.
- Simpler configuration and UI.
- Safer execution boundaries.

## B. Fully configurable processing graph

Students or researchers compose arbitrary compatible stages.

```text
Source → Analyzer → Transformation → Index → Retrieval
                         │
                         └──────────→ Graph
```

Potentially through a visual pipeline editor.

**Advantages**
- Maximum experimentation.
- Custom processing workflows.
- Flexible combinations.

**Disadvantages**
- Requires a pipeline execution framework.
- More complicated dependency planning.
- Stage versioning and compatibility management.
- Considerable UI and validation work.

## C. Typed composability with validated configuration

Developers define interchangeable stages through explicit ports. Students can configure supported combinations based on declared capabilities.

```text
Source type:       Python repository
Analyzer:          AST parser
Representation:    Symbol graph + semantic index
Chunking:          Function boundaries
Embedding:         Compatible installed model
Retrieval:         Semantic + graph traversal
```

Groundly determines which combinations are compatible.

No arbitrary executable plugins, user-written processing code or visual pipeline language are required.

**I recommend C again.**

It gives us programmable composability internally and understandable configuration externally.

It also allows us to start with the current document pipeline and extend it incrementally when AST indexing becomes an active feature.

---

# Updated architectural principles

| Concern | Direction |
|---|---|
| Source analysis | Capability-based analyzers |
| Document processing | Modular readers with replaceable stages |
| Intermediate representations | Typed, source-specific structures |
| Knowledge representations | Multiple per subject |
| Knowledge access | Capability-based |
| Verification | Independent original-source grounding |
| Future code indexing | AST, symbol and graph capabilities |
| Diagram generation | External host workflows and deterministic rendering |
| Research evaluation | Reuse production implementations |
| Composability | Typed stages with validated combinations, proposed |

**My next question is whether you envision a subject being able to combine several active representations simultaneously.**

For example, should an agent automatically have access to both the lecture RAG index and the laboratory AST graph during the same request, or should students explicitly select one active representation at a time?

I'm leaning strongly toward simultaneous access, with explicit scope and capability selection. That would make mixed document and code analysis a natural extension of Groundly.

*No repository changes yet. AST indexing, generalized citations and diagram generation are future architectural considerations. Specific parser libraries and graph storage technologies remain unevaluated.*

> considering half of the subjects contain both pdfs and code, im thinking whether we could target specific directories for a specific type of indexing. also for code repos where there is a lot of documentation its also an issue

I think this is the right direction. In fact, it exposes a limitation in our current proposal of multiple representations per subject.

**We should separate which materials are indexed from how those materials are indexed.**

A subject is a logical collection of knowledge. Its contents can be heterogeneous, and individual directories can have different processing requirements.

# 1. Consider a realistic university course

```text
Operating Systems/
├── Lectures/
│   ├── 01-processes.pdf
│   ├── 02-threads.pdf
│   └── 03-memory-management.pdf
├── Laboratories/
│   ├── lab01/
│   │   ├── README.md
│   │   ├── instructions.pdf
│   │   ├── main.c
│   │   └── Makefile
│   └── lab02/
│       ├── README.md
│       ├── scheduler.c
│       └── scheduler.h
├── Exams/
│   ├── 2024.pdf
│   └── 2025.pdf
└── Project/
    ├── docs/
    ├── src/
    ├── tests/
    ├── build/
    └── README.md
```

One student might want:

| Directory | Processing |
|---|---|
| `Lectures/` | PDF extraction, OCR, classic RAG |
| `Laboratories/` | Document retrieval and code analysis |
| `Exams/` | Document retrieval with exam-specific metadata |
| `Project/docs/` | Markdown retrieval |
| `Project/src/` | AST analysis and semantic code retrieval |
| `Project/tests/` | AST analysis |
| `Project/build/` | Excluded |

A subject-wide indexing configuration would be too coarse for this.

Directory-level configuration alone also falls short because laboratory directories contain both code and documents.

# 2. Three possible approaches

## A. Directory-based indexing

Students explicitly associate directories with indexing profiles.

```text
Lectures/       → Document RAG
Exams/          → Document RAG
Project/src/    → Code intelligence
Project/docs/   → Documentation RAG
```

### Advantages

- Easy to understand.
- Straightforward UI.
- Predictable indexing behavior.
- Clear directory ownership.

### Disadvantages

- Mixed-content directories remain problematic.
- Students may need to reorganize existing materials.
- Repository documentation scattered throughout source directories becomes difficult to manage.

I'd support directory selection, but we need more flexibility.

## B. Automatic file-type routing

Groundly examines each supported file and selects an appropriate processing pipeline.

```text
.pdf            → Document extraction
.pptx           → Presentation extraction
.md             → Markdown analysis
.py             → Python AST analysis
.cpp            → C++ AST analysis
.sql            → SQL analysis
```

A student could simply index the entire course directory.

### Advantages

- Minimal configuration.
- Handles mixed-content directories.
- Convenient defaults for students.

### Disadvantages

File extensions alone don't communicate intent.

For example:

- A Markdown file might contain lecture notes, repository documentation or generated reports.
- A Python file might be a laboratory exercise, a solution or a vendored dependency.
- A PDF might contain course content, an exam or unrelated dependency documentation.

We also need repository-level context to resolve relationships between source files.

## C. Source collections with configurable indexing rules

This is what I would recommend.

Introduce a **source collection** as a logical grouping of materials within a subject.

Each collection defines:

- Which directories or files it includes.
- Which files it excludes.
- Which analyzers are applicable.
- Which representations should be built.
- What role the materials serve.

```text
Subject
├── Collection: Lectures
├── Collection: Laboratories
├── Collection: Exams
└── Collection: Semester project
```

A collection can contain multiple source types and produce multiple representations.

```text
Laboratories
│
├── README.md ───────────→ Documentation analyzer
├── instructions.pdf ────→ Document reader
├── main.c ──────────────→ AST analyzer
└── scheduler.h ─────────→ AST analyzer
```

This combines user intent with automatic routing.

---

# 3. Introducing indexing profiles

To avoid forcing students to configure every individual analyzer, we could offer reusable indexing profiles.

| Profile | Intended contents | Processing |
|---|---|---|
| **Automatic** | Mixed university materials | Detect supported content |
| **Course materials** | Slides, textbooks, notes | Document extraction and RAG |
| **Source code** | Programming projects | AST and semantic code indexing |
| **Documentation** | Markdown, technical documentation | Structure-aware text indexing |
| **Repository** | Complete software repositories | Code, documentation and relationships |
| **Laboratory** | Instructions, exercises and code | Mixed document and code analysis |
| **Exams** | Previous assessments | Document extraction with exam metadata |
| **Custom** | Advanced use cases | User-selected compatible stages |

These profiles would be presets over the same underlying capabilities. We wouldn't implement a completely independent ingestion pipeline for each profile.

For instance:

```text
Repository profile
├── Code analyzer
├── Markdown analyzer
├── Document reader
├── Symbol indexing
├── Dependency graph
├── Semantic retrieval
└── Repository exclusion rules
```

Students could start with a preset and adjust individual settings.

---

# 4. Your repository documentation problem

Consider indexing Groundly itself.

```text
groundly/
├── groundly/
├── web/
│   └── src/
├── docs/
│   ├── architecture/
│   ├── use-cases/
│   └── superpowers/
├── tests/
├── bench/
├── README.md
├── AGENTS.md
├── graphify-out/
├── .codegraph/
├── .venv/
└── node_modules/
```

There are several different kinds of knowledge here.

| Content | Useful for |
|---|---|
| Python source | Implementation analysis |
| Svelte and TypeScript | Frontend analysis |
| Architecture documents | Design intent |
| Use cases | Expected behavior |
| Historical design proposals | Architectural evolution |
| Tests | Behavioral evidence |
| Benchmarks | Performance analysis |
| README | Product overview |
| Generated graphs | Potentially redundant derived information |
| Dependencies | Usually irrelevant for course-level analysis |

A single undifferentiated semantic index could produce noisy results.

For example, a search about the current ACP implementation might retrieve an old design proposal that describes an abandoned approach.

Groundly should preserve the distinction between implementation, documentation, historical proposals and tests.

## Proposed repository indexing

```text
Repository
│
├── Source code
│   ├── AST
│   ├── Symbol index
│   ├── Dependency graph
│   └── Semantic index
│
├── Documentation
│   ├── Heading structure
│   ├── Semantic index
│   └── Document links
│
├── Tests
│   ├── Test symbol index
│   └── Implementation references
│
└── Metadata
    ├── Dependency manifests
    └── Repository revision
```

All these representations could be accessible through the same subject while remaining independently searchable.

Generated files, dependency directories, credentials and build outputs should be excluded by default, with appropriate safeguards for untrusted repositories.

---

# 5. Directory rules and file rules together

Internally, an indexing configuration could resemble the following.

This is an illustrative configuration, not a proposed final file format.

```toml
[[collections]]
name = "Lectures"
path = "Lectures"
profile = "documents"

[[collections]]
name = "Laboratories"
path = "Laboratories"
profile = "mixed"

[[collections]]
name = "Semester project"
path = "Project"
profile = "repository"

exclude = [
    "build/**",
    "node_modules/**",
    "vendor/**",
    ".venv/**",
]

[[collections.rules]]
include = ["docs/**", "**/*.md"]
analyzer = "documentation"

[[collections.rules]]
include = ["src/**/*.c", "src/**/*.h"]
analyzer = "code"

[[collections.rules]]
include = ["tests/**"]
role = "tests"
```

I'd support three levels of configuration.

| Level | Purpose |
|---|---|
| Subject defaults | Default indexing preferences |
| Collection profile | Behavior for a directory or group of materials |
| File matching rules | Specific overrides and exclusions |

The student shouldn't need to write TOML. The CLI and UI would manage the same validated configuration.

### Important distinction

A file should be able to participate in multiple compatible indexes.

For example:

```text
scheduler.c
    ├── AST symbol index
    ├── Dependency graph
    └── Semantic code index
```

```text
README.md
    ├── Documentation retrieval
    └── Repository relationship analysis
```

Groundly should track one source identity and its derived artifacts to avoid unnecessary duplication.

---

# 6. Revising our subject architecture

Previously, we agreed on:

```text
Subject
├── Materials
├── Representations
├── Questions
└── Progress
```

I would refine it into the following conceptual model.

```text
Subject
│
├── Sources
│   ├── Lectures/
│   ├── Laboratories/
│   └── Project/
│
├── Collections
│   ├── Lecture materials
│   ├── Laboratory instructions
│   ├── Project implementation
│   └── Project documentation
│
├── Knowledge representations
│   ├── Course RAG
│   ├── Documentation RAG
│   ├── Code semantic index
│   ├── AST dependency graph
│   └── MeMo
│
├── Topic tree
├── Question bank
├── Programming exercises
└── Progress
```

The relationships would be:

```text
Sources
   │
   ↓
Collections
   │
   ↓
Indexing profiles
   │
   ↓
Knowledge representations
   │
   ↓
Knowledge access
```

A representation could consume multiple collections.

| Representation | Input collections |
|---|---|
| General course RAG | Lectures, laboratory instructions, exams |
| Repository documentation RAG | Project documentation |
| Code graph | Project source, laboratory code |
| Code semantic index | Project source, laboratory code |
| Experimental MeMo | Selected lecture materials |

This preserves our multiple-representation decision while giving us considerably more flexibility.

---

# 7. What this enables at retrieval time

We should also allow the agent or student to specify the scope of a request.

For example, hypothetical CLI operations:

```bash
groundly search OS "deadlocks"
```

```bash
groundly search OS "deadlocks" --collection lectures
```

```bash
groundly search OS "scheduler" --collection project
```

```bash
groundly search OS "mutex" --source-type code
```

The MCP interface could expose corresponding structured filters.

This would allow an agent to distinguish requests such as:

> Explain mutexes according to my professor's lectures.

> Find where I use mutexes in my implementation.

> Compare my laboratory implementation with the lecture material.

> Generate a sequence diagram showing how my scheduler handles synchronization.

Each request requires a different combination of knowledge capabilities.

### A particularly important point for RAG

We should preserve collection membership as retrieval metadata.

Filtering should happen within the search operation wherever supported, so irrelevant collections don't consume the candidate pool before filtering.

This builds naturally on our existing material-level retrieval filtering.

---

# 8. Repository-level versus file-level analysis

There is another architectural implication we should account for now.

Document extraction generally operates on individual files.

Code analysis frequently operates across an entire repository.

```text
Document analysis

lecture.pdf → Pages → Chunks
```

```text
Repository analysis

main.cpp ───────┐
scheduler.cpp ──┤
scheduler.h ────┼──→ Symbol resolution → Dependency graph
utils.cpp ──────┘
```

Our future analyzer interface should accommodate different execution scopes.

| Analysis scope | Examples |
|---|---|
| Page | OCR |
| File | Document extraction, syntax parsing |
| Collection | Repository-wide symbol resolution |
| Multiple collections | Cross-document and code knowledge integration |
| Corpus | Learned memory training |

We shouldn't force every analyzer into a single-file `extract(path)` interface.

This is worth considering before we refactor the current ingestion worker.

---

# 9. Incremental indexing becomes more interesting

Consider the following changes:

| Change | Work that may be necessary |
|---|---|
| Edit a lecture PDF | Reprocess that document and affected representations |
| Add a Markdown file | Update documentation indexes |
| Change a function body | Update code chunks and affected analysis |
| Rename a function | Update symbols and dependent references |
| Change an import | Recompute affected graph edges |
| Add an exclusion rule | Remove affected membership and derived entries |
| Change OCR engine | Reprocess affected document collections |
| Change RRF parameters | No source reindexing |
| Change embedding model | Re-embed compatible extracted content |

This introduces the need for dependency-aware invalidation.

I would initially implement conservative collection-level rebuilding for analyzers that require global context. We could optimize incremental AST graph updates later, once we have an actual implementation to measure.

---

# 10. The remaining design decision

I think we should adopt **C — source collections with configurable indexing profiles and typed file-matching rules**.

The next question is how Groundly should manage the original source directories.

## A. Managed copies

Groundly copies everything into its own subject directory.

```text
~/.groundly/subjects/OS/materials/
```

This is closest to our current behavior.

**Advantages**
- Stable citations.
- Reliable backups and exports.
- Materials remain available if the original directory moves.

**Disadvantages**
- Duplicates storage.
- Code repositories become stale when edited externally.
- Requires explicit synchronization.

## B. Referenced directories

Groundly indexes the original directory in place.

```text
~/University/OS/Lectures/
~/Developer/OS-project/
```

**Advantages**
- Avoids unnecessary duplication.
- Suitable for actively developed repositories.
- Natural incremental reindexing.

**Disadvantages**
- Files can move or disappear.
- Citations may become stale.
- Sharing and backup become more complicated.

## C. Both, configurable per source collection

```text
Operating Systems
├── Lectures          Managed copy
├── Exams             Managed copy
├── Laboratory code   Linked directory
└── Semester project  Linked Git repository
```

This is my recommendation.

A student could preserve immutable course documents while keeping their actively developed project connected to Groundly. Linked repositories would still require versioned indexing metadata and evidence preservation to maintain our grounding guarantees.

**Would you prefer C here as well, allowing students to choose between importing a directory and linking it in place?**

I think this distinction will be essential if Groundly eventually serves as both a university learning platform and a knowledge system for actively developed codebases.

*No implementation changes yet. Collection routing, source linking and repository-wide analysis are proposed extensions. Their storage, security and citation implications still need to be designed.*

> C works, also where would the .groundly file be positioned? how would the groundly server see all the .groundly files? im thinking of dotfiles inside every repo like specified with a symlink to the home dotfile. got better ideas?

<details><summary>1 previous message</summary>

> I’ll check how Groundly currently discovers subjects and uses `.groundly` files, then compare your symlink idea with a few alternatives for linked repositories and managed copies.
</details>

I like the idea of repository-local dotfiles. It would make Groundly feel natural to developers while remaining accessible to students who primarily use the UI.

I'd borrow some concepts from Git, project-level configuration files and IDE workspaces.

**My recommendation is a repository-local `.groundly/` directory combined with centralized discovery through `~/.groundly/`, without requiring symlinks.**

Let's explore the alternatives.

# 1. How Groundly works currently

Our current layout is:

```text
~/.groundly/
├── config.toml
├── activity.db
├── remote.db
├── models/
├── OperatingSystems/
│   ├── manifest.json
│   ├── store.db
│   ├── progress.db
│   └── materials/
└── Algorithms/
    ├── manifest.json
    ├── store.db
    ├── progress.db
    └── materials/
```

Discovery is extremely simple. In [paths.py](groundly/core/paths.py#L46):

```python
def discover_subjects() -> list[str]:
    return sorted(p.parent.name for p in groundly_home().glob("*/manifest.json"))
```

The CLI, MCP server, web application and backup system all use this mechanism.

There is currently no central registry database.

One terminology distinction worth preserving is that `Algorithms.groundly` is already our portable export bundle. I'd reserve `.groundly/` for local configuration and workspace metadata.

# 2. Option A — Your symlink approach

Each repository contains its own Groundly workspace.

```text
~/Developer/my-project/
├── src/
├── docs/
├── tests/
├── .git/
└── .groundly/
    ├── config.toml
    ├── manifest.json
    ├── store.db
    └── progress.db
```

The central Groundly home contains symlinks pointing to those workspaces.

```text
~/.groundly/
├── config.toml
├── models/
├── OperatingSystems/
├── Algorithms/
└── my-project → ~/Developer/my-project/.groundly/
```

This direction of symlinking would allow centralized discovery.

### Advantages

- Very simple mental model.
- Minimal changes to existing subject discovery.
- Repository knowledge travels alongside the repository when the directory is moved as a unit.
- No additional registry database.
- Easy to inspect manually.

### Disadvantages

- Moving or deleting a repository breaks its symlink.
- Windows symlink support introduces installation friction.
- One repository may belong to multiple subjects.
- Generated databases and model artifacts could accidentally enter Git.
- Read-only repositories become problematic.
- Backup, deletion and restore operations need careful symlink handling.

Our existing [backup implementation](groundly/core/backup.py#L264) already contains explicit protections against writing through symlinks.

I'd avoid making symlink traversal fundamental to Groundly's storage architecture.

---

# 3. Option B — Central workspace registry

Every repository stores a lightweight configuration file.

```text
~/Developer/my-project/
├── src/
├── docs/
├── tests/
├── .git/
└── .groundly.toml
```

Groundly maintains a central registry.

```text
~/.groundly/
├── config.toml
├── registry.db
├── models/
└── workspaces/
    ├── a81c2d/
    │   ├── manifest.json
    │   ├── store.db
    │   └── progress.db
    └── f42e91/
        ├── manifest.json
        ├── store.db
        └── progress.db
```

A conceptual registry entry:

| Workspace | Source directory | Profile | Status |
|---|---|---|---|
| Operating Systems | `~/University/OS` | Mixed | Available |
| Groundly | `~/Developer/groundly` | Repository | Available |
| Algorithms | `~/University/Algorithms` | Documents | Available |

When Groundly starts, it reads the registry and validates registered locations.

It never needs to scan the entire machine.

### Advantages

- Cross-platform.
- Straightforward discovery.
- Centralized data management.
- Supports multiple linked directories per subject.
- Supports sources shared between subjects.
- Avoids storing personal progress inside repositories.

### Disadvantages

- Another database to maintain.
- Registry entries can become stale.
- Workspace registration and actual storage may become inconsistent.
- Introduces registry migration and recovery requirements.

Given our current architecture, we can achieve much of this without introducing another database yet.

---

# 4. Option C — Central subject manifests with repository-local configuration

**This is my preferred approach.**

Keep the current subject discovery mechanism and extend subjects to reference external sources.

```text
~/.groundly/
├── config.toml
├── activity.db
├── jobs.db
├── traces.db
├── models/
│
├── OperatingSystems/
│   ├── manifest.json
│   ├── sources.toml
│   ├── store.db
│   ├── progress.db
│   ├── materials/
│   └── representations/
│
└── Groundly/
    ├── manifest.json
    ├── sources.toml
    ├── store.db
    ├── progress.db
    └── representations/
```

Each linked repository can optionally contain its own `.groundly/` directory.

```text
~/Developer/groundly/
├── groundly/
├── web/
├── docs/
├── tests/
├── .git/
└── .groundly/
    ├── config.toml
    └── ignore
```

The central subject configuration knows where the external repositories are.

The repository configuration describes how its contents should be analyzed.

```text
               ~/.groundly/
                    │
          Discover subject manifests
                    │
            OperatingSystems
                    │
             Read sources.toml
                    │
        ┌───────────┼──────────────┐
        ↓           ↓              ↓
    Lectures    Lab repository    Project
    Managed       Linked          Linked
                     │              │
                .groundly/     .groundly/
```

No symlinks. No global filesystem scan. No mandatory registry database.

## What the central configuration could contain

For example, `~/.groundly/OperatingSystems/sources.toml`:

```toml
[[sources]]
id = "lectures"
name = "Lectures"
mode = "managed"
profile = "documents"

[[sources]]
id = "laboratories"
name = "Laboratory exercises"
mode = "linked"
path = "/Users/paul/University/OS/Labs"
profile = "mixed"

[[sources]]
id = "project"
name = "Semester project"
mode = "linked"
path = "/Users/paul/Developer/os-project"
profile = "repository"
```

The absolute paths belong to the local installation and should be excluded from portable course exports.

## What repository configuration could contain

For example, `~/Developer/os-project/.groundly/config.toml`:

```toml
version = 1
profile = "repository"

[indexing]
respect_gitignore = true

[[collections]]
name = "Implementation"
include = ["src/**", "include/**"]
analyzers = ["ast", "semantic"]

[[collections]]
name = "Documentation"
include = ["docs/**", "README.md"]
analyzers = ["markdown"]

[[collections]]
name = "Tests"
include = ["tests/**"]
analyzers = ["ast"]
role = "tests"
```

And `.groundly/ignore`:

```gitignore
build/
dist/
node_modules/
.venv/
coverage/
generated/
```

These are illustrative formats. We'd establish the exact configuration contract later.

Repository configuration should be declarative and validated. Cloning a repository must never allow it to install arbitrary models, execute scripts or silently grant access outside its authorized directory.

---

# 5. Option D — Hybrid portable project workspaces

There is an extension to C that I think is particularly interesting for Groundly.

We could support both:

- **Subject-oriented workspaces**, such as a university course.
- **Repository-oriented workspaces**, such as a software project.

Both use the same underlying architecture.

## University course

```text
Operating Systems
├── Lectures
├── Exams
├── Laboratory repository
└── Semester project
```

## Software project

```text
Groundly
├── Implementation
├── Architecture documentation
├── Tests
├── Benchmarks
└── Design specifications
```

From Groundly's perspective, each is a knowledge workspace containing source collections, representations and generated artifacts.

A university subject is one specialization of that workspace.

This could eventually allow Groundly to serve developers without compromising its student-oriented experience.

I wouldn't introduce a second product or rename the existing subject concept yet. I'd simply avoid making the internal data model unnecessarily course-specific.

---

# 6. How registration would work

I would make repository registration explicit, with automatic local configuration discovery.

### Initializing a repository

Hypothetical CLI:

```bash
cd ~/Developer/os-project

groundly init
```

Groundly could:

1. Create `.groundly/config.toml`.
2. Detect supported source types.
3. Suggest an indexing profile.
4. Register the directory in the local Groundly home.
5. Leave expensive indexing for explicit execution.

```bash
groundly index .
```

### Adding an existing repository to a subject

```bash
groundly link OS ~/Developer/os-project
```

If the repository already contains a `.groundly/` configuration, Groundly can present its proposed settings for validation.

If it doesn't, the student can still link the directory without modifying it.

### Working from a nested directory

```bash
cd ~/Developer/os-project/src/scheduler

groundly search "process scheduling"
```

Groundly could walk upwards to locate the nearest `.groundly/` configuration and resolve it against registered sources.

This gives us a convenient Git-like experience.

If one repository belongs to multiple subjects, the command should require explicit subject selection when the context is ambiguous.

### Starting the server

```bash
groundly start
```

Discovery would remain centralized.

```text
Read Groundly home
        ↓
Discover subject manifests
        ↓
Read registered source locations
        ↓
Resolve available local configurations
        ↓
Expose subjects through CLI, MCP and UI
```

The server wouldn't recursively search `~/Developer`, `~/Documents` or the user's home directory.

---

# 7. What happens when directories move?

This is an important consideration for linked repositories.

Suppose the user moves:

```text
~/Developer/os-project
```

to:

```text
~/Archive/os-project
```

The registered source becomes unavailable.

Groundly could display:

| Source | Status |
|---|---|
| Lectures | Available |
| Laboratories | Available |
| Semester project | Missing directory |

The associated indexed knowledge, progress and assessments should remain intact.

The student could reconnect the source.

```bash
groundly relink OS project ~/Archive/os-project
```

Groundly could verify the source using stored file identities, repository metadata and content digests before accepting the reconnection.

We should avoid silently associating an unrelated directory with existing citations simply because it has the same name.

---

# 8. Should `.groundly/` be committed to Git?

I would separate **shareable indexing configuration** from **private generated state**.

| Data | Repository | Groundly home |
|---|:---:|:---:|
| Indexing profiles | ✓ | Optional overrides |
| Directory inclusion rules | ✓ | Optional overrides |
| Exclusion patterns | ✓ | Optional overrides |
| Source roles | ✓ | ✓ |
| Absolute local paths | | ✓ |
| Embeddings | | ✓ |
| AST indexes | | ✓ |
| Model weights | | ✓ |
| Student progress | | ✓ |
| Agent history | | ✓ |
| Traces | | ✓ |
| Credentials | | Outside repository |

Imagine someone cloning Groundly with a committed `.groundly/config.toml`.

They would immediately have access to the project's recommended indexing configuration without downloading your personal indexes or learning history.

They would still explicitly authorize registration and processing on their machine.

This could be useful for professors distributing laboratory repositories with recommended Groundly configurations.

---

# 9. How this supports multiple repositories

A university course might contain multiple Git repositories, each maintained independently.

```text
~/.groundly/OperatingSystems/
│
├── Managed lectures
│
├── Linked laboratory repository
│   └── ~/Developer/os-labs/
│
├── Linked semester project
│   └── ~/Developer/os-project/
│
└── Linked professor examples
    └── ~/Developer/os-examples/
```

Each repository can have independent indexing rules.

Groundly could then support a combined course representation.

```text
Question:
"Explain how synchronization is implemented across
the laboratory exercises and my semester project."

                  Operating Systems
                         │
             ┌───────────┼───────────┐
             ↓           ↓           ↓
          Lectures    Lab graph   Project graph
             │           │           │
             └───────────┼───────────┘
                         ↓
                   External agent
```

This makes simultaneous access to multiple representations especially compelling.

---

# 10. Comparing the storage approaches

| Property | Symlinks | Registry DB | Central manifests + local config |
|---|---|---|---|
| Simple discovery | Excellent | Excellent | Excellent |
| Cross-platform | Moderate | Excellent | Excellent |
| Multiple repositories per subject | Awkward | Excellent | Excellent |
| Read-only repositories | Limited | Yes | Yes |
| Repository-specific configuration | Yes | Yes | Yes |
| Shareable Git configuration | Possible | Yes | Yes |
| Additional database | No | Yes | No |
| Existing architecture compatibility | Moderate | Moderate | Excellent |
| Backup safety | More complex | Good | Good |
| Separation of private data | Moderate | Excellent | Excellent |

# My recommendation

Adopt **C — centralized subject storage with optional repository-local `.groundly/` configuration**.

```text
~/.groundly/                  Global application home
~/.groundly/<subject>/        Subject workspace
~/.groundly/<subject>/sources.toml
                              Registered local sources

<repository>/.groundly/       Shareable indexing configuration

<subject>.groundly            Portable export bundle
```

We can retain the simplicity of our current discovery mechanism and gain most of the benefits of repository-local dotfiles.

One additional decision I'd like us to make is **whether repositories should be independently usable as Groundly projects**.

For example, should running `groundly init` inside a software repository automatically create a standalone knowledge workspace that can later be linked to university subjects, or should every repository belong to an explicitly created subject from the beginning?

I lean toward allowing standalone repositories. It would make Groundly useful for codebase exploration, technical documentation and software architecture analysis while sharing the same underlying system.

*No implementation changes yet. I verified the current subject discovery, storage layout, export naming and backup symlink protections. Repository registration, linking and local configuration remain proposed extensions.*

> the idea was to not duplicate the files, how does that help us?

You're right to bring this back to the original objective. The main goal of linking directories is to **avoid duplicating source materials while retaining centralized discovery and indexing**.

My proposed C supports that, but I should clarify what actually gets stored where.

# 1. Current behavior vs linked directories

Today, importing a course produces something like:

```text
~/University/OperatingSystems/
├── lecture01.pdf             50 MB
├── lecture02.pdf             40 MB
└── textbook.pdf             300 MB

~/.groundly/OS/
├── materials/
│   ├── lecture01.pdf         50 MB
│   ├── lecture02.pdf         40 MB
│   └── textbook.pdf         300 MB
├── store.db
└── progress.db
```

We have duplicated 390 MB of original materials.

With linked directories:

```text
~/University/OperatingSystems/
├── .groundly/
│   └── config.toml
├── lecture01.pdf             50 MB
├── lecture02.pdf             40 MB
└── textbook.pdf             300 MB

~/.groundly/OS/
├── sources.toml
├── store.db
└── progress.db
```

The original files exist exactly once.

`sources.toml` contains the directory reference. Groundly reads the original files directly during indexing.

We still need storage for extracted chunks, embeddings and indexes, but the original PDFs and source files aren't copied.

# 2. Your symlink idea revisited

Actually, I think there are two different things we could achieve with your symlink approach.

### A. Keep generated indexes inside the repository

```text
~/Developer/project/
├── src/
├── docs/
└── .groundly/
    ├── config.toml
    ├── manifest.json
    ├── store.db
    └── graph.db

~/.groundly/
└── projects/
    └── project → ~/Developer/project/.groundly/
```

### B. Keep generated indexes centralized

```text
~/Developer/project/
├── src/
├── docs/
└── .groundly/
    └── config.toml

~/.groundly/
└── project/
    ├── manifest.json
    ├── store.db
    ├── graph.db
    └── sources.toml
```

Both avoid duplicating original files.

The difference is where **derived knowledge** lives.

| Concern | Repository-local indexes | Centralized indexes |
|---|---|---|
| Original file duplication | None | None |
| Repository footprint | Larger | Minimal |
| Moving a repository | Index moves with it | Requires relinking |
| Deleting a repository | Deletes its local index | Index remains available |
| Git cleanliness | Requires exclusions | Cleaner |
| Read-only source directories | Problematic | Supported |
| Centralized storage management | Harder | Easier |

# 3. There's another duplication problem

Suppose you have:

```text
~/Developer/groundly/
```

And you want to use that same repository for:

- Your bachelor thesis.
- A software architecture course.
- A programming course.
- Independent codebase exploration.

If each subject builds its own identical index, we have avoided duplicating the source files but still duplicated the embeddings, extracted content and AST graphs.

That suggests an architectural refinement.

## Separate indexed sources from subjects

```text
~/.groundly/
├── sources/
│   ├── source-a/
│   │   ├── manifest.json
│   │   ├── store.db
│   │   └── graph.db
│   └── source-b/
│       ├── manifest.json
│       └── store.db
│
└── subjects/
    ├── thesis/
    │   ├── manifest.json
    │   └── progress.db
    └── architecture/
        ├── manifest.json
        └── progress.db
```

```text
              ~/Developer/groundly/
                       │
                   Index once
                       │
                       ↓
                Shared source
                ├── Embeddings
                ├── AST graph
                └── Chunks
                       │
              ┌────────┴────────┐
              ↓                 ↓
           Thesis          Architecture
          subject             subject
```

Each subject references the same compatible indexed source.

Each retains its own:

- Topic tree.
- Question bank.
- Learning progress.
- Generated artifacts.
- Assessment history.

Different indexing configurations could produce additional representations only when necessary.

# 4. Storage comparison

Using hypothetical numbers for a repository shared across three subjects:

| Architecture | Originals | Additional copies | Derived indexes | Total |
|---|---:|---:|---:|---:|
| Current managed copies | 500 MB | 1,500 MB | 600 MB | 2,600 MB |
| Linked sources per subject | 500 MB | 0 MB | 600 MB | 1,100 MB |
| Shared indexed sources | 500 MB | 0 MB | 200 MB | **700 MB** |

This assumes identical indexing settings and excludes subject-specific learning data.

# 5. My revised recommendation

I would distinguish three independent concepts:

| Concept | Responsibility |
|---|---|
| **Source** | Original directory, repository or imported materials |
| **Representation** | Derived searchable knowledge built from sources |
| **Subject** | Learning workspace referencing sources and representations |

A repository-local `.groundly/` directory would describe how its contents should be indexed. The centralized home would maintain registration, derived indexes and subject-specific state.

The original files stay where they are.

One important consequence is that editing or deleting linked files can invalidate existing citations. We'd need source digests, revision tracking and an explicit policy for preserving historical evidence without silently copying entire repositories.

**The question is whether you want to avoid duplicating only original files, or also avoid duplicating compatible derived indexes across subjects.**

I'd favor both, provided we handle shared ownership, deletion and representation compatibility carefully. That would also make Groundly considerably more storage-efficient as it grows.

> the derived indexes are not an issue for the moment, so lets focus on the additional copies issue

Then let's keep it simple. **Subjects own their indexes, while original materials can remain in their existing locations.** We'll defer cross-subject index deduplication.

# Proposed storage architecture

```text
~/University/OperatingSystems/
├── .groundly/
│   └── config.toml
├── Lectures/
│   ├── lecture01.pdf
│   └── lecture02.pdf
└── Labs/
    ├── README.md
    └── scheduler.c

~/Developer/os-project/
├── .groundly/
│   └── config.toml
├── src/
└── docs/

~/.groundly/
├── config.toml
├── models/
├── activity.db
├── jobs.db
├── traces.db
└── OperatingSystems/
    ├── manifest.json
    ├── sources.toml
    ├── store.db
    ├── progress.db
    └── representations/
```

Neither linked directory gets copied into Groundly's home.

## How discovery works

The central `sources.toml` contains references to the original directories.

```toml
[[sources]]
name = "Course materials"
path = "/Users/paul/University/OperatingSystems"
mode = "linked"

[[sources]]
name = "Semester project"
path = "/Users/paul/Developer/os-project"
mode = "linked"
```

The server discovers subjects through our existing manifest mechanism, then resolves their linked directories.

This achieves the same discovery objective as your symlink idea while preserving cross-platform compatibility.

## Source management modes

I'd make linking the default for existing local directories.

| Behavior | Linked | Managed |
|---|---|---|
| Copies original files | No | Yes |
| Reads original location | Yes | No, after import |
| Supports active development | Excellent | Limited |
| Survives original deletion | Index only | Yes |
| Repository-local configuration | Optional | Optional |
| Recommended for | Existing folders and repositories | Imported bundles and uploaded files |

Managed storage remains useful when someone receives a `.groundly` bundle containing materials.

## Proposed CLI experience

```bash
# Create a subject
groundly init OS

# Index an existing directory in place
groundly index OS ~/University/OperatingSystems

# Link and index another directory
groundly index OS ~/Developer/os-project

# Explicitly request managed copies
groundly index OS ~/Downloads/Lectures --copy

# Re-index registered sources
groundly index OS
```

These are proposed command semantics. Existing users would need a compatible migration path.

## What happens when files change?

| Situation | Proposed behavior |
|---|---|
| File modified | Detect through content digest and reindex |
| File added | Index according to collection rules |
| File removed | Mark source unavailable and flag affected citations |
| Directory moved | Allow explicit relinking |
| External drive disconnected | Keep derived knowledge available |
| Subject deleted | Remove Groundly-owned data only |
| Collection unlinked | Never delete original files |
| Repository configuration changed | Evaluate which representations require rebuilding |

Groundly should never modify or delete linked source files as part of indexing or subject removal.

## What `.groundly` means going forward

| Location | Purpose |
|---|---|
| `~/.groundly/` | Central application state and derived indexes |
| `<directory>/.groundly/` | Optional local indexing configuration |
| `<subject>.groundly` | Portable export bundle |

There's no need for symlinks or a new registry database at this point.

---

## One remaining consideration — exports

When a student shares a subject containing linked directories, I would retain two export options:

- **Knowledge-only export** — includes indexes, extracted content, topics and questions.
- **Self-contained export** — additionally includes copies of the selected original materials inside the exported bundle.

Absolute local paths would never be transferred to another student's installation.

This allows zero additional original-file copies during normal usage, while retaining portability when explicitly requested.

**I'd adopt linked directories by default, managed copies on request, and optional repository-local `.groundly/` configuration.**

Does that match your intended behavior, including making linked indexing the default?

*Shared derived indexes remain deferred. No repository changes have been made.*

> yes, linked indexing by default (but how would the repo structure look like if exported then imported? would it be flattened into files or maintain its folder tree?)

<details><summary>1 previous message</summary>

> I’ll check how Groundly currently packages and restores files, then show what a round trip would look like for a repository with nested folders and duplicate filenames.
</details>

**I would preserve the original folder tree during export and import.** This becomes essential once we're supporting source code, repositories and mixed-content subjects.

Currently, Groundly flattens materials during ingestion. I've verified that [pipeline.py](groundly/ingestion/pipeline.py#L106) copies files using their basename and appends a shortened hash when different files have the same name.

We should change that behavior as part of the new source architecture.

# 1. Proposed export structure

Suppose a student has two linked directories:

```text
~/University/OS/
├── Lectures/
│   ├── 01-introduction.pdf
│   └── 02-processes.pdf
└── Exams/
    └── 2025.pdf

~/Developer/os-project/
├── README.md
├── src/
│   ├── main.c
│   └── scheduler.c
├── tests/
│   └── scheduler.c
└── docs/
    └── architecture.md
```

When exporting a self-contained subject, the `.groundly` archive would preserve the relative paths.

```text
OperatingSystems.groundly
├── manifest.json
├── store.db
├── representations/
└── materials/
    ├── course/
    │   ├── Lectures/
    │   │   ├── 01-introduction.pdf
    │   │   └── 02-processes.pdf
    │   └── Exams/
    │       └── 2025.pdf
    └── os-project/
        ├── README.md
        ├── src/
        │   ├── main.c
        │   └── scheduler.c
        ├── tests/
        │   └── scheduler.c
        └── docs/
            └── architecture.md
```

Each registered source has its own archive root.

This preserves:

- Directory hierarchy.
- Relative imports and references between included files.
- Duplicate filenames in different directories.
- Documentation links.
- Source-code relationships.
- Collection membership.
- Citation locations.

The archive contains only explicitly included materials. It doesn't automatically include `.git/`, dependencies, credentials, build artifacts or excluded files.

# 2. What happens during import?

The receiving student runs:

```bash
groundly import OperatingSystems.groundly
```

Their local installation becomes:

```text
~/.groundly/OperatingSystems/
├── manifest.json
├── sources.toml
├── store.db
├── progress.db
├── representations/
└── materials/
    ├── course/
    │   ├── Lectures/
    │   └── Exams/
    └── os-project/
        ├── README.md
        ├── src/
        ├── tests/
        └── docs/
```

The imported sources become **managed sources** by default because the recipient doesn't have access to the sender's original directories.

The recipient gets their own empty progress database, preserving our existing sharing guarantees.

| Property | Sender | Recipient |
|---|---|---|
| Source mode | Linked | Managed |
| Folder hierarchy | Original | Preserved |
| Absolute filesystem paths | Local | Newly assigned |
| Relative paths | Original | Preserved |
| Indexes | Existing | Imported, subject to compatibility |
| Questions | Existing | Imported |
| Student progress | Private | Starts fresh |

# 3. The key architectural change — portable source identity

Currently, Groundly identifies materials largely through filenames and content hashes.

I'd introduce three separate concepts.

| Property | Example | Purpose |
|---|---|---|
| Source ID | `os-project` | Identifies the registered source |
| Relative path | `src/scheduler.c` | Identifies the location within that source |
| Content digest | `sha256:…` | Identifies the indexed content revision |

A material reference would conceptually contain:

```json
{
  "source_id": "os-project",
  "relative_path": "src/scheduler.c",
  "sha256": "..."
}
```

Groundly resolves the physical location depending on the local source configuration.

```text
Sender
os-project + src/scheduler.c
    ↓
~/Developer/os-project/src/scheduler.c

Recipient
os-project + src/scheduler.c
    ↓
~/.groundly/OperatingSystems/materials/os-project/src/scheduler.c
```

The logical identity remains the same.

This also solves a problem with identical files. Two files with identical contents might occupy different meaningful locations in a repository. We should preserve both logical paths even if we optimize their underlying content storage later.

# 4. Citations become portable

For documents, a future citation could look like:

```text
groundly://OperatingSystems/course/Lectures/02-processes.pdf?page=17
```

For code:

```text
groundly://OperatingSystems/os-project/src/scheduler.c?lines=42-78
```

The same citation can resolve on both machines because it doesn't depend on an absolute local filesystem path.

The actual URI format would need to account for subject renaming, encoding, revisions and backward compatibility.

# 5. What if the recipient already has the repository?

This is another opportunity to avoid unnecessary duplication.

We could eventually support three import behaviors.

| Import mode | Behavior |
|---|---|
| **Managed import** | Extract the included original files into Groundly's home |
| **Link existing sources** | Match included source identities against explicitly selected local directories |
| **Knowledge-only import** | Import derived knowledge without original files |

For example, a professor distributes a Groundly bundle for a laboratory repository that students have already cloned.

The student could choose:

```text
Import Operating Systems

Course materials
  ● Extract included files

Laboratory repository
  ○ Extract included files
  ● Link existing directory
    ~/Developer/os-labs/
```

Groundly would verify the corresponding files against the indexed content digests before associating them.

Changed files would require reconciliation or reindexing. We wouldn't silently claim that modified source code matches the exported citations.

I'd implement managed import first and leave existing-source matching as a subsequent extension.

# 6. Should we preserve the entire repository?

There is an important distinction between preserving the folder hierarchy and exporting a complete repository.

Consider:

```text
project/
├── .git/
├── .env
├── node_modules/
├── src/
├── docs/
├── tests/
├── package.json
└── README.md
```

I would export the selected, validated source snapshot.

```text
project/
├── src/
├── docs/
├── tests/
├── package.json
└── README.md
```

Whether configuration files such as `package.json` are included depends on the source profile and export selection.

This is a **portable knowledge snapshot**. It doesn't guarantee a complete, executable Git checkout.

Imported repository configuration should also remain inert until validated and explicitly authorized. Importing a `.groundly` file must never execute its contents.

# 7. Updated storage decisions

| Decision | Direction |
|---|---|
| Default indexing | Linked, without copying originals |
| Managed indexing | Explicit opt-in |
| Repository-local configuration | Optional `.groundly/` |
| Central discovery | Subject manifests |
| Derived indexes | Subject-owned |
| Source identity | Source ID + relative path |
| Content revision | Content digest |
| Self-contained export | Preserve directory hierarchy |
| Imported sources | Managed by default |
| Knowledge-only export | Supported |
| Existing-source matching | Future extension |
| Absolute paths in exports | Excluded |

We should introduce this as a versioned interchange-format change and preserve support for existing flat `.groundly` bundles.

---

There is one related decision I'd make before moving forward with ingestion architecture.

**Should Groundly preserve the directory structure as organizational context for the AI agent as well?**

For example, when an agent maps a subject, it could understand that:

```text
Lectures/       → Theoretical material
Laboratories/   → Practical exercises
Exams/          → Previous examination questions
Project/src/    → Implementation
Project/tests/  → Behavioral evidence
```

I'd strongly favor this. Directory structure is valuable educational context that our current flattened storage discards. We could expose it through MCP alongside the existing topic tree, while keeping the two independently navigable.

*No implementation changes yet. I verified the current flattening behavior and archive handling. Preserving nested source identities requires changes to ingestion, storage, citations, backup and interchange validation.*

> it should, for the moment all the files are flattened into one directory, but keeping the folder structure gives insight to agents

Agreed. **Directory structure becomes first-class knowledge metadata**, preserved throughout ingestion, retrieval, MCP access, export and import.

This is particularly valuable for university materials because professors frequently encode the course organization through their folder structure.

# Decision 11 — Hierarchical source organization

Groundly should maintain two complementary hierarchies.

| Hierarchy | Origin | Purpose |
|---|---|---|
| **Source tree** | Original filesystem | Physical organization and contextual evidence |
| **Topic tree** | Agent-generated and verified | Conceptual organization of knowledge |

They remain independently navigable and interconnected through citations.

## 1. Source tree vs topic tree

Consider this actual type of course organization:

```text
Operating Systems/
├── Week 01 - Introduction/
│   ├── lecture.pdf
│   └── exercises.pdf
├── Week 02 - Processes/
│   ├── lecture.pdf
│   ├── laboratory/
│   │   ├── README.md
│   │   └── fork.c
│   └── solutions/
│       └── fork.c
├── Week 03 - Synchronization/
│   ├── lecture.pdf
│   └── mutex.c
└── Exams/
    ├── 2024/
    └── 2025/
```

An agent can infer useful context before reading a single document:

- The intended course progression.
- Which exercises correspond to which lectures.
- Which files contain solutions.
- Which materials originate from previous examinations.
- The relationship between theoretical and practical content.

The generated topic tree might instead be:

```text
Operating Systems
├── Process management
│   ├── Process creation
│   ├── Process lifecycle
│   └── Scheduling
├── Synchronization
│   ├── Mutual exclusion
│   └── Race conditions
└── Examination preparation
```

A topic can draw evidence from several directories. A directory can contribute to several topics.

This is a many-to-many relationship.

# 2. How agents would access the source hierarchy

I'd extend our MCP capabilities to support source exploration.

| Proposed tool | Responsibility |
|---|---|
| `list_sources` | Discover registered sources and collections |
| `source_tree` | Retrieve a bounded directory hierarchy |
| `list_materials` | List materials under a specified directory |
| `search` | Search globally or within a selected scope |
| `get_page` | Resolve original document evidence |
| `get_source_range` | Retrieve source code or text lines |
| `outline` | Provide course structure and mapping context |

For example, an agent could request:

```json
{
  "subject": "OS",
  "source": "course",
  "path": "Week 02 - Processes",
  "depth": 2
}
```

And receive:

```text
Week 02 - Processes/
├── lecture.pdf                 42 pages
├── laboratory/
│   ├── README.md
│   └── fork.c
└── solutions/
    └── fork.c
```

For large repositories, the agent could navigate incrementally using depth limits and pagination, avoiding unnecessary context consumption.

All access would remain restricted to authorized indexed sources. Agents wouldn't receive unrestricted filesystem access.

# 3. Retrieval should preserve path context

A current search result might look like:

```json
{
  "filename": "lecture.pdf",
  "page": 12,
  "text": "A process is created using..."
}
```

A future result could include:

```json
{
  "source": "course",
  "path": "Week 02 - Processes/lecture.pdf",
  "filename": "lecture.pdf",
  "page": 12,
  "heading_path": "Processes > Creation",
  "role": "lecture",
  "text": "A process is created using..."
}
```

This gives the agent three complementary forms of context:

- **Filesystem context** — where the material belongs.
- **Document context** — where the passage appears inside the material.
- **Semantic context** — what the passage actually discusses.

I'd preserve these as separate metadata fields, keeping the original extracted text verbatim.

Later, we can experimentally evaluate whether incorporating directory and heading context into embeddings improves retrieval.

# 4. Directory structure as a retrieval experiment

This also gives us interesting research opportunities for the thesis.

| Experiment | Information used |
|---|---|
| Baseline retrieval | Chunk text |
| Heading-aware retrieval | Chunk text + heading hierarchy |
| Path-aware retrieval | Chunk text + directory hierarchy |
| Combined contextual retrieval | Text + headings + directory context |
| Metadata-filtered retrieval | Restrict candidate sources |
| Metadata-weighted retrieval | Adjust ranking using source roles |

We could evaluate these against the same corpus without modifying the original source evidence.

Directory names would be contextual hints, with verification continuing to rely on actual material content.

# 5. How this affects our storage architecture

We now have a clearer conceptual data model.

```text
Subject
├── Sources
│   ├── Source identity
│   ├── Local directory reference
│   └── Storage mode
│
├── Collections
│   ├── Inclusion rules
│   ├── Exclusion rules
│   ├── Material roles
│   └── Indexing profiles
│
├── Materials
│   ├── Source identity
│   ├── Relative path
│   ├── Content digest
│   └── Document metadata
│
├── Knowledge representations
│   ├── Classic RAG
│   ├── Code graph
│   └── Learned memory
│
├── Topic tree
├── Assessments
└── Progress
```

Initially, we can reconstruct the source tree from indexed relative paths. A separate persistent directory-tree data structure is unnecessary unless we later need folder-specific metadata or more advanced navigation.

# 6. Updated ingestion decisions

| Concern | Decision |
|---|---|
| Linked indexing | Default |
| Managed copies | Optional |
| Directory configuration | Repository-local `.groundly/` |
| Central discovery | Groundly home |
| Folder hierarchy | Preserved |
| Export hierarchy | Preserved |
| Source tree | Agent-accessible |
| Topic tree | Independent semantic hierarchy |
| Directory context | Available as retrieval metadata |
| Grounding | Original source evidence |
| Derived index deduplication | Deferred |

---

# Next discussion — Indexing lifecycle and change detection

Now that materials remain in their original directories, we need to decide how Groundly detects changes.

This is particularly relevant for actively developed code repositories.

I see three approaches.

### A. Explicit reindexing

The student runs:

```bash
groundly index OS
```

Groundly scans registered sources, identifies changes and updates affected representations.

Simple, predictable and resource-efficient.

### B. Automatic filesystem watching

While `groundly start` is running, Groundly watches linked directories and automatically schedules indexing when changes occur.

Convenient for active repositories, but potentially expensive during development, branch switching or large file operations.

### C. Automatic change detection with configurable reindexing

Groundly detects modifications and marks affected knowledge as outdated. Students decide whether expensive indexing happens automatically.

| Source | Example policy |
|---|---|
| Lecture PDFs | Detect changes, reindex manually |
| Markdown documentation | Automatic incremental indexing |
| Source code AST | Automatic incremental indexing |
| Semantic embeddings | Manual or deferred |
| MeMo | Explicit rebuild only |

**I'd recommend C**, with manual reindexing as the default for expensive operations. This respects our existing decision to keep resource consumption under the student's control.

Would you prefer automatic change detection while `groundly start` is running, or should Groundly initially perform all change detection explicitly on demand?

*No repository files have been modified. The source hierarchy is agreed conceptually. Filesystem watching and incremental indexing policies remain open.*

> preferably C, most simple A, id keep as future work

Agreed. **A for the initial implementation, C as future work.**

We'll keep indexing explicit and design the change-detection logic so automatic monitoring can be introduced later.

# Decision 12 — Indexing lifecycle

## Initial implementation

```bash
groundly index OS
```

Groundly would:

1. Scan registered source directories.
2. Apply inclusion and exclusion rules.
3. Identify new, modified, missing and unchanged files.
4. Determine which representations are affected.
5. Process the necessary changes.
6. Update indexing metadata and report results.

| Change | Behavior |
|---|---|
| New file | Index using its applicable profile |
| Modified file | Reprocess affected content |
| Unchanged file | Skip |
| Missing file | Mark unavailable and flag affected citations |
| Missing directory | Preserve existing knowledge and report unavailable source |
| Incompatible configuration | Report required rebuild |
| Changed retrieval parameters | Reuse compatible indexes |

No filesystem watchers, automatic model loading or background reindexing at startup.

## Future extensibility

We can separate change detection from indexing execution.

```text
Manual command ───────┐
                      │
Future file watcher ──┼──→ Change detection
                      │          ↓
Future scheduler ─────┘    Indexing plan
                                 ↓
                           Indexing pipeline
```

This allows us to introduce automatic monitoring later without replacing the ingestion pipeline.

---

# Where we are in the architecture discussion

We've now established a substantial portion of the target design.

| Area | Status |
|---|---|
| Application packaging | ✅ Decided |
| Startup and runtime | ✅ Decided |
| Module boundaries | ✅ Decided |
| Interface ownership | ✅ Decided |
| Adapter placement | ✅ Decided |
| CQRS and mediator | ✅ Decided and tested |
| Dependency injection | ✅ Decided and tested |
| Domain events | ✅ Decided |
| Background jobs | ✅ Decided |
| Knowledge representations | ✅ Decided |
| Grounding policy | ✅ Decided |
| Source analysis and OCR | ✅ Decided |
| Source storage and linking | ✅ Decided |
| Directory hierarchy | ✅ Decided |
| Indexing lifecycle | ✅ Decided |
| Retrieval pipeline | Next |
| Storage and persistence | Pending |
| Frontend architecture | Pending |
| Architecture enforcement | Pending |
| Migration strategy | Pending |

# Discussion 13 — Retrieval pipeline architecture

I'd like to examine retrieval next because this is one of the most important parts of Groundly's experimental capabilities.

Our existing [vector.py](groundly/retrieval/vector.py) already implements a configurable retrieval pipeline.

```text
Query
  ↓
BGE-M3 encoding
  ↓
  ├── Dense search
  ├── Learned sparse search
  └── BM25
  ↓
Reciprocal Rank Fusion
  ↓
Candidate selection
  ↓
Optional reranking
  ↓
Cited results
```

We've already introduced `SearchStrategy` and `RetrievalObservation` in the current branch.

The next decision is how independently replaceable these stages should become.

## A. Configurable predefined strategies

```text
Dense
Sparse
BM25
Hybrid
Hybrid + RRF
Hybrid + RRF + Reranking
```

Each strategy represents a predefined configuration within the existing implementation.

Simple to maintain, although every fundamentally new algorithm may require modifying the main pipeline.

## B. Fully composable retrieval stages

```text
Query processor
       ↓
Retrieval channels
       ↓
Fusion strategy
       ↓
Candidate selection
       ↓
Reranking strategy
       ↓
Filtering
       ↓
Results
```

Each stage has its own interface.

| Stage | Potential implementations |
|---|---|
| Query encoding | BGE-M3, alternative embedding models |
| Channels | Dense, sparse, BM25, graph |
| Fusion | RRF, weighted score fusion |
| Candidate selection | Top-N, diversity-aware selection |
| Reranking | Cross-encoder, disabled |
| Filtering | Source, collection, material, metadata |
| Results | Cited passages, structured references |

This allows us to independently evaluate individual components.

## C. Composable stages with registered retrieval profiles

Internally, the flexibility of B. Externally, validated presets and configurable parameters.

```text
Default
├── Dense + Sparse + BM25
├── RRF
└── BGE reranking

Fast
├── BM25
└── No reranking

Semantic
├── Dense
└── BGE reranking

Experimental
├── Selected channels
├── Selected fusion
└── Selected reranker
```

Profiles could be selected through the CLI and UI, shared by the evaluation suite, and recorded alongside experiment results.

Verification would retain its independently controlled retrieval policy.

**I recommend C**, with an important constraint. We should initially extract interfaces only for the stages we already have and the alternatives we genuinely intend to evaluate. We don't need to implement speculative algorithms during the architectural refactor.

Would you like retrieval to follow this composable profile-based approach, including the ability for students to configure individual stages through an advanced UI?

*No files changed. Automatic filesystem monitoring remains deferred. Retrieval profiles and the proposed additional stages are still under discussion.*

> C

Agreed. **C — composable retrieval stages with registered profiles**, accessible through the CLI and an advanced UI.

# Decision 13 — Retrieval architecture

```text
Retrieval profile
       │
       ↓
Query processing
       │
       ├── Dense retrieval
       ├── Sparse retrieval
       ├── BM25
       └── Future channels
       │
       ↓
Fusion strategy
       ↓
Candidate selection
       ↓
Optional reranking
       ↓
Cited results
```

Source and collection filters should apply during candidate retrieval wherever supported.

## Proposed module structure

```text
retrieval/
├── domain/
│   ├── hit.py
│   ├── strategy.py
│   ├── profile.py
│   ├── observation.py
│   └── fusion.py
├── application/
│   ├── queries/
│   │   ├── search.py
│   │   └── batch_search.py
│   └── pipeline.py
├── ports/
│   ├── channel.py
│   ├── embedder.py
│   ├── fusion.py
│   ├── reranker.py
│   └── search_index.py
└── adapters/
    └── sqlite/
        ├── dense.py
        ├── sparse.py
        └── bm25.py
```

Our existing RRF implementation, retrieval observations and strategy validation would be preserved.

## Representation vs retrieval profile

This is an important distinction for storage and experimentation.

| Setting | Requires rebuilding representation? |
|---|---|
| OCR engine | Yes, for affected documents |
| Chunking strategy | Yes |
| Embedding model | Yes |
| Retrieval channels | No, if already indexed |
| Fusion algorithm | No |
| RRF parameters | No |
| Candidate pool size | No |
| Reranker | No, if compatible |
| Top K | No |
| Collection filter | No |

A student could compare ten retrieval profiles against one compatible representation without indexing the course ten times.

Verification continues to use its independently controlled profile.

---

# Discussion 14 — Storage and persistence architecture

This is probably the most consequential remaining design decision for the refactor.

We currently have SQLite, sqlite-vec, FTS5, filesystem-based manifests and several independent databases.

Our future requirements include:

- Multiple knowledge representations.
- Linked and managed source directories.
- Preserved directory hierarchies.
- Multiple embedding models.
- AST and graph indexes.
- MeMo artifacts.
- Persistent job history.
- Local OpenTelemetry traces.
- Programming submissions.
- Experimental results.
- Portable, versioned exports.

We should decide how to organize these physically.

## 1. Current architecture

```text
~/.groundly/
├── config.toml
├── activity.db
├── remote.db
├── models/
└── Algorithms/
    ├── manifest.json
    ├── store.db
    ├── progress.db
    └── materials/
```

The existing `store.db` combines materials, chunks, vectors, sparse weights, lexical indexes, topics, questions and citations.

This worked well with one representation per subject.

Multiple representations introduce new requirements.

---

# Option A — One unified subject database

Extend `store.db` with representation-aware tables.

```text
Algorithms/
├── manifest.json
├── sources.toml
├── store.db
├── progress.db
├── materials/
└── artifacts/
```

Conceptually:

```text
store.db
├── sources
├── collections
├── materials
├── representations
├── chunks
├── vectors
├── sparse_terms
├── symbols
├── graph_edges
├── topics
├── questions
└── citations
```

Most representation-specific records reference a `representation_id`.

### Advantages

- Straightforward relational queries.
- Strong transactional consistency.
- Easier foreign-key enforcement.
- Fewer database connections.
- Relatively simple backups.

### Disadvantages

- Different embedding dimensions complicate vector storage.
- Experimental schemas affect the main database.
- Large representations increase the size of shared backups.
- SQLite writer contention across unrelated representations.
- Removing or rebuilding one representation requires careful coordination.

---

# Option B — Separate database per knowledge representation

Keep subject-level information centralized while giving each representation independent storage.

```text
Algorithms/
├── manifest.json
├── sources.toml
├── subject.db
├── progress.db
├── materials/
└── representations/
    ├── default-rag/
    │   ├── manifest.json
    │   └── index.db
    ├── experimental-rag/
    │   ├── manifest.json
    │   └── index.db
    ├── code-graph/
    │   ├── manifest.json
    │   └── graph.db
    └── memo/
        ├── manifest.json
        └── weights/
```

### Subject database

| Data | Responsibility |
|---|---|
| Sources | Registered source identities |
| Collections | Material grouping |
| Materials | Relative paths and content identity |
| Representations | Catalog and status |
| Topics | Course structure |
| Questions | Question bank |
| Citations | Stable evidence references |

### Representation storage

| Representation | Data |
|---|---|
| Classic RAG | Chunks, vectors, sparse terms, FTS |
| Alternative RAG | Its own compatible index |
| AST graph | Symbols, relationships, references |
| MeMo | Weights and representation metadata |

### Advantages

- Independent representation lifecycles.
- Different embedding dimensions and schemas.
- Easier experimentation.
- Individual representations can be rebuilt or removed.
- Supports future storage technologies.
- Large experimental indexes can be excluded from exports.

### Disadvantages

- Cross-database consistency requires explicit coordination.
- Citations cannot rely exclusively on representation-local chunk IDs.
- More complex backup and restoration.
- Additional database connections and migrations.

An important requirement would be preserving authoritative evidence when a representation is removed or rebuilt.

---

# Option C — Subject database with versioned artifact storage

Extend B by separating reusable processing outputs from final representations.

```text
Algorithms/
├── manifest.json
├── subject.db
├── progress.db
├── materials/
├── artifacts/
│   ├── extracted-pages/
│   ├── normalized-documents/
│   ├── chunk-sets/
│   └── syntax-trees/
└── representations/
    ├── default-rag/
    ├── alternative-rag/
    ├── code-graph/
    └── memo/
```

Several representations could reuse compatible intermediate artifacts.

```text
              Original PDF
                   ↓
            Extracted pages
                   ↓
              Chunk set
             /         \
            ↓           ↓
        BGE-M3      Alternative
         index        index
```

### Advantages

- Avoid repeated expensive extraction.
- Better experimental reproducibility.
- Fine-grained invalidation.
- Efficient comparison of alternative pipelines.

### Disadvantages

- Artifact identity and dependency tracking.
- Garbage collection.
- More complicated storage ownership.
- Additional migration and recovery requirements.
- More implementation work before delivering student functionality.

We've previously agreed to defer derived artifact deduplication, so I'd retain this as a future evolution.

---

# 2. Global application storage

Independently of the subject database decision, I'd propose the following global layout.

```text
~/.groundly/
├── config.toml
├── activity.db
├── jobs.db
├── traces.db
├── remote.db
├── models/
├── environments/
└── subjects/
    ├── Algorithms/
    ├── OperatingSystems/
    └── Databases/
```

| Storage | Purpose | Portable subject export |
|---|---|:---:|
| `subject.db` | Course knowledge and assessment content | Yes |
| `progress.db` | Private learning history | No |
| Representation storage | Selected indexes and artifacts | Configurable |
| `activity.db` | Recent activity | No |
| `jobs.db` | Operational history | No |
| `traces.db` | Diagnostics | No |
| `remote.db` | Device authentication | No |
| `models/` | Shared model weights | No |
| `environments/` | Optional execution environments | No |

Moving existing subjects beneath `subjects/` would require a compatible migration. We can retain the current home-level subject layout if the extra directory offers insufficient benefit.

# 3. Comparison

| Concern | A — Unified DB | B — Per representation | C — Artifact storage |
|---|---|---|---|
| Implementation simplicity | High | Medium | Low |
| Multiple embedding models | Medium | Excellent | Excellent |
| RAG experimentation | Good | Excellent | Excellent |
| AST indexing | Possible | Excellent | Excellent |
| MeMo support | Moderate | Excellent | Excellent |
| Transaction simplicity | Excellent | Medium | Medium–low |
| Independent rebuilding | Moderate | Excellent | Excellent |
| Intermediate artifact reuse | Limited | Limited | Excellent |
| Maintainability for our scope | Good | Very good | Prematurely complex |

## My recommendation

**B — independent representation storage with a shared subject database.**

Keep SQLite as the default persistence technology and allow individual representation implementations to determine their internal artifact format.

This aligns well with our capability-based knowledge architecture and avoids forcing every future indexing technology into the current vector database schema.

It would also allow us to retain much of our existing SQLite retrieval implementation inside the classic RAG representation.

**Would you prefer B for storage, keeping C as a future optimization?**

Once we settle that, I'd like to examine another important technology choice — whether we retain raw SQLite, introduce a query builder such as SQLAlchemy Core, or adopt an ORM, and how we should handle schema migrations as Groundly grows.

*No repository changes yet. The physical storage layout, migration strategy and cross-representation citation model remain proposals.*

> B for now, C for future optimization if need be. shared embeddings are not a priority now

<details><summary>1 previous message</summary>

> I’ll carry forward independent storage per representation and defer shared embeddings. I’ll check how Groundly handles SQL and schema upgrades today before comparing raw SQLite, SQLAlchemy Core, and an ORM.
</details>

Agreed. **Independent storage per knowledge representation, with reusable intermediate artifacts deferred until there's a demonstrated need.**

We won't prioritize sharing embeddings between representations or subjects. This keeps representation ownership, rebuilding and deletion considerably simpler.

# Decision 14 — Persistence architecture

```text
~/.groundly/
├── config.toml
├── activity.db
├── jobs.db
├── traces.db
├── remote.db
├── models/
├── environments/
└── subjects/
    └── OperatingSystems/
        ├── manifest.json
        ├── sources.toml
        ├── subject.db
        ├── progress.db
        ├── materials/
        └── representations/
            ├── default-rag/
            │   ├── manifest.json
            │   └── index.db
            ├── experimental-rag/
            │   ├── manifest.json
            │   └── index.db
            ├── code-graph/
            │   ├── manifest.json
            │   └── graph.db
            └── memo/
                ├── manifest.json
                └── weights/
```

The exact folder names remain provisional.

| Storage | Owns |
|---|---|
| `subject.db` | Sources, materials, collections, topics, questions, citations and representation catalog |
| `progress.db` | Private learning history |
| `index.db` | Representation-specific chunks, embeddings, lexical indexes |
| `graph.db` | Structural code information and relationships |
| `weights/` | Learned memory artifacts |
| `materials/` | Managed copies only |

This lets us introduce an entirely different representation technology without changing the subject database schema for every implementation.

---

# Discussion 15 — Database access and migrations

We should now decide how we interact with these databases.

I've revisited our current storage implementation, particularly [store.py](groundly/core/store.py), [progress.py](groundly/core/progress.py) and [bundle.py](groundly/core/bundle.py).

We currently have several SQLite-specific requirements:

- sqlite-vec virtual tables.
- FTS5 full-text search.
- Sparse retrieval tables.
- WAL mode.
- Thread-local connection reuse.
- Explicit write locks.
- Transactional schema upgrades.
- Portable SQLite databases.
- Validation of imported databases.
- Streaming vector insertion.

These should influence our choice of database abstraction.

## Option A — Raw SQLite with structured repositories

Retain Python's standard `sqlite3` library and reorganize our SQL into dedicated adapters.

```text
infrastructure/
└── database/
    ├── connection.py
    ├── transactions.py
    ├── migrations.py
    └── schemas/
        ├── subject.py
        ├── progress.py
        └── rag.py

assessment/
└── adapters/
    ├── sqlite_questions.py
    └── sqlite_progress.py

retrieval/
└── adapters/
    ├── sqlite_dense.py
    ├── sqlite_sparse.py
    └── sqlite_bm25.py
```

An adapter might look like:

```python
class SQLiteQuestionReader:
    def __init__(self, database: SubjectDatabase):
        self.database = database

    def question_ids(self, topic_id: int) -> list[int]:
        with self.database.open() as conn:
            rows = conn.execute(
                "SELECT id FROM questions WHERE topic_id = ?",
                (topic_id,),
            )
            return [row["id"] for row in rows]
```

### Advantages

- No new dependencies.
- Complete control over SQL and transactions.
- Excellent compatibility with sqlite-vec and FTS5.
- Predictable execution.
- Straightforward debugging.
- Smallest migration from the current implementation.

### Disadvantages

- Manual row mapping.
- SQL statements lack comprehensive static type checking.
- Complex dynamic filtering requires careful construction.
- We maintain our own migration infrastructure.
- Potential for repetitive CRUD code.

### Groundly fit

Excellent for retrieval, ingestion, evidence persistence and other specialized storage operations.

The current maintainability problem is largely that too many SQL responsibilities live in a single file.

---

## Option B — SQLAlchemy Core

[SQLAlchemy Core](https://docs.sqlalchemy.org/en/20/tutorial/index.html) provides a programmatic SQL expression API, connection management and schema definitions without requiring ORM-managed business entities.

A query would look approximately like:

```python
statement = select(questions.c.id).where(questions.c.topic_id == topic_id).order_by(questions.c.id)
```

Execution:

```python
with engine.connect() as conn:
    return list(conn.execute(statement).scalars())
```

### Where this becomes useful

Consider a future question-bank browser with filters for:

- Topic.
- Question type.
- Difficulty.
- Representation.
- Source collection.
- Previous attempts.
- Mastery.
- Creation date.

SQLAlchemy Core makes building optional query conditions convenient.

```python
statement = select(questions)

if topic_id is not None:
    statement = statement.where(questions.c.topic_id == topic_id)

if kind is not None:
    statement = statement.where(questions.c.kind == kind)
```

### Advantages

- Composable SQL queries.
- Centralized table metadata.
- Established transaction and connection abstractions.
- Integration with Alembic migrations.
- Useful for complex dashboard queries.

### Disadvantages

- Additional dependency and concepts.
- Existing SQLite-specific queries still require specialized handling.
- We must configure connection behavior carefully.
- Some duplication between SQLAlchemy metadata and domain models.
- Migration cost across existing storage adapters.

### Groundly fit

Potentially useful for the growing application-oriented databases, especially assessment, jobs and analytics.

Its value is smaller for vector retrieval and specialized index construction.

---

## Option C — SQLAlchemy ORM

The ORM maps database tables to Python classes and manages persistent objects through sessions.

```python
class Question(Base):
    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int]
    stem: Mapped[str]
    kind: Mapped[str]
```

A repository could retrieve objects through the ORM.

```python
statement = select(Question).where(Question.topic_id == topic_id)

return session.scalars(statement).all()
```

### Advantages

- Convenient relationship management.
- Less repetitive CRUD code.
- Useful for complex relational business applications.
- Established tooling and migration ecosystem.

### Disadvantages

- Session lifecycle management.
- Additional persistence models.
- Potentially implicit database queries.
- Object construction and tracking overhead.
- More complicated bulk indexing.
- Risk of persistence concerns entering domain logic.

### Groundly fit

I wouldn't adopt a full ORM across Groundly.

Our domain includes relational business data, but the most technically demanding persistence operations involve search indexes, vector ingestion, evidence resolution and artifact validation.

An ORM offers limited benefits for those workflows.

---

## Option D — SQLAlchemy Core for business data, raw SQLite for specialized indexes

This becomes possible precisely because we've chosen independent representation storage.

| Database | Access technology |
|---|---|
| `subject.db` | SQLAlchemy Core |
| `progress.db` | SQLAlchemy Core |
| `jobs.db` | SQLAlchemy Core |
| `remote.db` | SQLAlchemy Core or existing SQLite |
| `activity.db` | Existing SQLite |
| `traces.db` | Raw SQLite |
| RAG `index.db` | Raw SQLite + sqlite-vec |
| AST `graph.db` | Representation-specific storage |
| MeMo artifacts | Filesystem and model runtime |

Our application architecture would remain independent of these implementation choices.

```text
Assessment ports
       ↓
SQLAlchemy Core adapters
       ↓
subject.db / progress.db

Retrieval ports
       ↓
Raw SQLite adapters
       ↓
sqlite-vec / FTS5
```

### Advantages

- Better query composition for complex business data.
- Retains specialized indexing control.
- Allows each representation to choose its own storage technology.

### Disadvantages

- Two database access conventions.
- More developer knowledge required.
- Different migration approaches may emerge.
- Additional maintenance without guaranteed immediate benefits.

---

# 2. Database access comparison

| Criterion | Raw SQLite | SQLAlchemy Core | ORM | Hybrid |
|---|---|---|---|---|
| Simplicity | Excellent | Good | Moderate | Moderate |
| Existing compatibility | Excellent | Good | Moderate | Good |
| Dynamic queries | Moderate | Excellent | Excellent | Excellent |
| Vector retrieval | Excellent | Specialized SQL | Specialized SQL | Excellent |
| Transaction control | Excellent | Excellent | Good | Excellent |
| Dependency footprint | Excellent | Moderate | Moderate | Moderate |
| Domain isolation | Excellent | Excellent | Requires discipline | Excellent |
| Migration effort | Low | Medium | High | Medium |
| Consistency | Excellent | Excellent | Excellent | Moderate |

My preference is **A — raw SQLite with dedicated typed repositories and centralized database infrastructure.**

We've already introduced substantial architectural improvements through Mediary, Dishka, ports and adapters. We should be selective about introducing another framework.

---

# 3. Schema migrations deserve their own decision

Regardless of the database access approach, I would improve our current migration organization.

Today, [store.py](groundly/core/store.py#L302) handles schema upgrades through sequential version checks.

Conceptually:

```python
if version == 1:
    create_question_tables()

if version < 3:
    rebuild_vectors()

if version < 4:
    rebuild_sparse_terms()
```

This works, and it already includes important safeguards against concurrent upgrades.

As we introduce more databases, maintaining every migration inside the connection modules will become increasingly difficult.

## Option A — Explicit versioned migration files

```text
infrastructure/database/
├── migration_runner.py
└── migrations/
    ├── subject/
    │   ├── v001_initial.py
    │   ├── v002_collections.py
    │   └── v003_representations.py
    ├── progress/
    │   └── v001_initial.py
    ├── jobs/
    │   └── v001_initial.py
    └── traces/
        └── v001_initial.py
```

Each migration contains an explicit upgrade function.

```python
def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE materials ADD COLUMN source_id TEXT")
```

A shared runner handles:

- Reading `PRAGMA user_version`.
- Refusing unsupported newer schemas.
- Acquiring the appropriate write lock.
- Rechecking the version after acquiring the lock.
- Executing required migrations in order.
- Rolling back failed transactional upgrades.
- Recording the completed schema version.

This preserves the best parts of our existing implementation.

## Option B — Alembic

[Alembic](https://alembic.sqlalchemy.org/en/latest/) provides an established migration framework.

It supports revision histories, upgrade operations, schema comparison and SQLite table recreation through [batch migrations](https://alembic.sqlalchemy.org/en/latest/batch.html).

It becomes attractive if we adopt SQLAlchemy Core or ORM.

However, independently versioned representation databases, virtual tables and specialized rebuild procedures would still require explicit migration logic.

My preference is again **A — a small shared migration runner with individually versioned migrations.**

---

# 4. A critical consequence of our storage decision — citations

Before we completely settle persistence, there's an important issue in our current implementation.

Currently, questions and topics reference chunks directly through foreign keys.

For example, our existing schema contains relationships equivalent to:

```sql
chunk_id INTEGER NOT NULL
    REFERENCES chunks(id)
    ON DELETE CASCADE
```

See [store.py](groundly/core/store.py#L172).

Once we separate `subject.db` from representation-specific `index.db` files, this relationship cannot remain an ordinary SQLite foreign key.

```text
subject.db                       index.db
┌───────────────────┐           ┌──────────────┐
│ Questions         │           │ Chunks       │
│ Topic citations   │ ────────→ │ Embeddings   │
│ Question citations│           │ Search index │
└───────────────────┘           └──────────────┘
```

We need an independent evidence identity.

Consider a student who:

1. Indexes a course.
2. Generates 200 verified questions.
3. Changes the chunking algorithm.
4. Removes the original representation.

The questions and their supporting evidence must remain intelligible.

## Three possible citation strategies

| Strategy | Behavior |
|---|---|
| **A. Representation-bound citations** | Prevent deletion of a representation while questions depend on it |
| **B. Source-bound citations** | Store source identity, revision and location independently of chunks |
| **C. Source-bound citations with evidence snapshots** | Additionally preserve the exact supporting passage accepted during verification |

I'd recommend C here.

For example:

```json
{
  "source_id": "lectures",
  "relative_path": "Week 02/Processes.pdf",
  "source_digest": "sha256:...",
  "page": 12,
  "heading": "Process creation",
  "evidence_text": "The original supporting passage...",
  "representation_id": "rag-default",
  "chunk_id": 421
}
```

The representation and chunk identify the provenance of retrieval. The source reference and bounded evidence snapshot preserve what was actually verified.

This would let students experiment with different knowledge systems without losing existing learning material.

Historical evidence would remain distinguishable from evidence verified against the current source revision.

---

# My proposed persistence stack

| Concern | Recommendation |
|---|---|
| Database engine | SQLite |
| Database access | Standard `sqlite3` |
| Domain interfaces | Typed consumer-owned ports |
| Concrete SQL | Feature-owned adapters |
| Connection management | Shared infrastructure |
| Schema migrations | Explicit versioned migration files |
| Database versioning | `PRAGMA user_version` |
| Representation storage | Independent |
| Citation identity | Source-bound |
| Evidence preservation | Bounded immutable snapshots |
| Shared intermediate artifacts | Deferred |

I would settle the database technology first, then discuss citation persistence in greater depth.

**Are you happy to retain raw SQLite with structured repositories and explicit versioned migrations, or would you like to investigate SQLAlchemy Core before committing to that direction?**

*No code or database changes have been made. The existing upgrade logic and chunk foreign keys were inspected directly. Splitting the existing database will require a separately designed, recoverable migration that preserves student data and citations.*

> as we have no users, current breaking changes / migrations are a non issue, so lets take that into account

That significantly simplifies our refactoring strategy. We can design the target architecture directly, without carrying forward compatibility constraints from the existing implementation.

I'd treat this as a **pre-release architectural reset**, with our current branch serving as a behavioral reference.

# Revised refactoring principles

| Concern | Decision |
|---|---|
| Existing database schemas | Can be replaced |
| Existing `.groundly` bundle format | Can introduce a new incompatible format |
| Existing configuration format | Can be redesigned |
| Internal Python APIs | Can be replaced |
| CLI command structure | Can be reorganized |
| MCP tool contracts | Can be redesigned |
| REST API | Can be redesigned |
| Generated TypeScript client | Regenerate against new API |
| Legacy migration scripts | Unnecessary for the reset |
| Compatibility wrappers | Unnecessary |
| Existing tests | Preserve meaningful behavioral coverage |
| Security and grounding guarantees | Preserve |

We should still avoid silently deleting existing local data. An incompatible database can be rejected with instructions to reindex or explicitly reset it.

# 1. Database design implications

This removes one of the largest disadvantages of adopting SQLAlchemy Core or another persistence framework.

We can also redesign our database schemas from scratch around the decisions we've already made.

```text
subject.db
├── sources
├── collections
├── materials
├── material_revisions
├── representations
├── topics
├── questions
├── question_options
├── evidence
├── topic_citations
└── question_citations
```

```text
progress.db
├── attempts
├── answers
└── reviews
```

```text
representations/<id>/index.db
├── chunks
├── vectors
├── sparse_terms
└── chunks_fts
```

We can remove legacy schema assumptions and design stable source identities, nested paths and representation provenance from the beginning.

## Migrations going forward

I would establish a fresh schema baseline for each database.

```text
database/
├── connection.py
├── schema.py
└── schemas/
    ├── subject.sql
    ├── progress.sql
    ├── jobs.sql
    └── traces.sql
```

Each database gets an independent schema version starting at `1`.

We can defer a dedicated migration runner until we actually need to support upgrades for existing users.

# 2. Reconsidering the database technology

Without migration costs, I would revise my earlier comparison slightly.

| Criterion | Raw SQLite | SQLAlchemy Core | SQLAlchemy ORM |
|---|---|---|---|
| Implementation simplicity | Excellent | Good | Moderate |
| Maintainability for relational data | Good | Excellent | Excellent |
| Dynamic query composition | Moderate | Excellent | Excellent |
| Specialized vector operations | Excellent | Good | Limited |
| Schema discoverability | Good | Excellent | Excellent |
| Architectural overhead | Low | Medium | Higher |
| Migration cost today | Irrelevant | Irrelevant | Irrelevant |

I would now seriously consider a hybrid approach.

| Database | Proposed technology |
|---|---|
| Subject | SQLAlchemy Core |
| Progress | SQLAlchemy Core |
| Jobs | SQLAlchemy Core |
| Remote devices | SQLAlchemy Core |
| Vector indexes | Raw SQLite |
| Graph indexes | Backend-specific |
| Traces | Raw SQLite |
| Activity | Raw SQLite |

SQLAlchemy Core could simplify future relational queries and dashboard development, while raw SQLite retains direct control over indexing.

However, adopting two database access conventions introduces its own maintenance cost. I'd like to evaluate that trade-off through a small spike, as we did with Mediary and Dishka.

# 3. Refactoring implications beyond storage

This also means we can be considerably more ambitious with our architecture.

We can directly replace:

- `SubjectStore` with specialized repositories.
- `web/runs.py` with the execution module.
- `web/acp_driver.py` with dedicated ACP adapters.
- `agents/quiz.py` with assessment use cases.
- `ingestion/extract_worker.py` with independent extraction stages.
- `retrieval/vector.py` with composable retrieval stages.
- The existing API organization with feature-specific routes.
- Flattened materials with hierarchical source references.

We won't need temporary compatibility layers or duplicate implementations to support previous versions.

I'd still perform the refactor in independently testable stages, preserving the existing branch as a recovery and behavior reference.

---

# My revised recommendation

Let's optimize for the architecture we intend to maintain over the next several years.

We have a good opportunity to establish:

- Clean database schemas.
- Stable domain identities.
- Consistent application contracts.
- Explicit module boundaries.
- Simplified initialization.
- A fresh interchange format.
- No legacy compatibility debt.

**I'd propose a disposable SQLite vs SQLAlchemy Core comparison next**, using realistic Groundly operations such as:

- Filtering questions across topics, sources and representations.
- Recording an assessment atomically.
- Building a learning dashboard.
- Managing representation metadata.
- Resolving citations.
- Comparing schema definition and repository implementation complexity.

That will let us evaluate the technologies primarily on maintainability and extensibility, without the migration argument influencing the result.

*No files or databases have been modified. I've treated breaking compatibility as acceptable for this architectural reset, without assuming permission to delete existing local data.*

> lets see how a full sqlalchemy orm would work for every use case of ours, then we'll decide

<details><summary>1 previous message</summary>

> I’ll map Groundly’s current and planned use cases to a full SQLAlchemy ORM design, then check where SQLite-specific operations still need direct SQL. I’ll keep this as a design review and leave the repository unchanged.
</details>

Given that we're free to redesign the schema and prioritize maintainability and extensibility, I think **a full SQLAlchemy ORM architecture deserves serious consideration**.

I would particularly reconsider my earlier reluctance to introduce an ORM. Groundly is evolving into a fairly substantial relational application, alongside its specialized retrieval and indexing functionality.

Let's examine how the entire system would work with SQLAlchemy 2.x ORM, including the areas where it might become inconvenient.

# 1. What adopting SQLAlchemy ORM would mean

SQLAlchemy provides three levels of database interaction that can coexist within the same application.

| Level | Purpose | Groundly example |
|---|---|---|
| ORM | Mapped entities and relationships | Questions, topics, attempts |
| SQLAlchemy Core | Programmatic SQL expressions | Statistics, filtering, bulk operations |
| Driver-level SQL | Database-specific functionality | sqlite-vec, FTS5, specialized pragmas |

These are complementary parts of SQLAlchemy's architecture. We can use an ORM-managed session and still execute specialized SQL when necessary. [SQLAlchemy Unified Tutorial](https://docs.sqlalchemy.org/en/20/tutorial/index.html)

Consequently, a full SQLAlchemy adoption doesn't require translating every SQL statement into ORM object manipulation.

We could standardize database management on SQLAlchemy throughout Groundly while selecting an appropriate query mechanism for each operation.

```text
Application handlers
         │
    Outbound ports
         │
    Repository adapters
         │
   SQLAlchemy Session
         │
    ┌────┼───────────┐
    ↓    ↓           ↓
   ORM  Core     Native SQL
    │    │           │
    └────┼───────────┘
         ↓
       SQLite
```

This is the architecture I would evaluate.

---

# 2. Proposed database organization

Our previously agreed independent representation storage remains unchanged.

```text
~/.groundly/
├── config.toml
├── activity.db
├── jobs.db
├── traces.db
├── remote.db
├── models/
└── subjects/
    └── OperatingSystems/
        ├── manifest.json
        ├── sources.toml
        ├── subject.db
        ├── progress.db
        ├── materials/
        └── representations/
            ├── default-rag/
            │   └── index.db
            ├── experimental-rag/
            │   └── index.db
            ├── code-graph/
            │   └── graph.db
            └── memo/
                └── weights/
```

Each database would have its own SQLAlchemy metadata and schema identity.

| Database | ORM entities |
|---|---|
| `subject.db` | Sources, collections, materials, representations, topics, questions, evidence |
| `progress.db` | Attempts, answers, reviews, student submissions |
| `index.db` | Indexed materials, chunks, sparse terms |
| `graph.db` | Files, symbols, references, relationships |
| `jobs.db` | Jobs, execution attempts, outcomes |
| `activity.db` | Activity records |
| `traces.db` | Traces, spans, links |
| `remote.db` | Device sessions and authorization metadata |

Learned model weights, original documents and other large binary artifacts would remain filesystem-managed.

---

# 3. Where ORM models belong in our architecture

This is an important architectural decision.

We previously agreed that domain logic should remain independent of external frameworks.

Therefore, I would place SQLAlchemy mappings inside persistence adapters.

```text
assessment/
├── domain/
│   ├── question.py
│   ├── attempt.py
│   ├── grading.py
│   └── mastery.py
│
├── application/
│   ├── commands/
│   └── queries/
│
├── ports/
│   ├── question_bank.py
│   └── progress.py
│
└── adapters/
    └── sqlalchemy/
        ├── models.py
        ├── questions.py
        ├── attempts.py
        └── queries.py
```

Shared technical infrastructure would contain:

```text
infrastructure/
└── database/
    ├── engines.py
    ├── sessions.py
    ├── transactions.py
    ├── metadata.py
    ├── sqlite.py
    └── migrations/
```

The dependency flow would remain:

```text
SubmitAttemptHandler
         ↓
   QuestionReader
         ↓
SQLAlchemyQuestionReader
         ↓
     QuestionRow
         ↓
      SQLite
```

The domain wouldn't import SQLAlchemy.

This is important for preserving our agreed hexagonal architecture.

---

# 4. Use case — Subjects and source collections

**ORM suitability: Excellent**

Our new source hierarchy is naturally relational.

```text
Source
  ├── Collections
  └── Materials
         ├── Revisions
         └── Collection memberships
```

SQLAlchemy's typed declarative mappings would let us describe these relationships directly.

Illustrative models:

```python
class SourceRow(SubjectBase):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    mode: Mapped[str]

    materials: Mapped[list["MaterialRow"]] = relationship(
        back_populates="source",
    )
```

```python
class MaterialRow(SubjectBase):
    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))

    relative_path: Mapped[str]
    media_type: Mapped[str]

    source: Mapped[SourceRow] = relationship(
        back_populates="materials",
    )

    __table_args__ = (UniqueConstraint("source_id", "relative_path"),)
```

Absolute linked filesystem paths would remain in local-only configuration. The portable database would contain logical source identities and relative paths.

### Finding all PDFs within a collection

```python
statement = (
    select(MaterialRow)
    .join(MaterialRow.collections)
    .where(CollectionRow.name == "Lectures")
    .where(MaterialRow.media_type == "application/pdf")
    .order_by(MaterialRow.relative_path)
)

materials = session.scalars(statement).all()
```

### Future extension

Suppose we want to support:

- Material tags.
- Repository revision metadata.
- Collection roles.
- Different source analyzers.
- File-specific indexing configuration.
- Material revision history.

These become relatively straightforward relational extensions.

**This is an area where I would prefer SQLAlchemy ORM over our current handwritten SQL.**

---

# 5. Use case — Multiple knowledge representations

**ORM suitability: Excellent for representation metadata**

The representation catalog could be modeled like this:

```python
class RepresentationRow(SubjectBase):
    __tablename__ = "representations"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    kind: Mapped[str]
    status: Mapped[str]

    configuration: Mapped[dict] = mapped_column(JSON)

    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
```

Additional relationships could identify:

- Included collections.
- Source revisions.
- Active artifacts.
- Model identities.
- Last successful builds.
- Compatibility metadata.

The JSON configuration would be validated through typed configuration models before use. Imported settings would never authorize arbitrary executable implementations.

### Example operations

```python
statement = select(RepresentationRow).where(
    RepresentationRow.kind == "rag",
    RepresentationRow.status == "ready",
)
```

```python
representation.status = "outdated"
```

```python
representation.name = "Romanian OCR experiment"
```

This is considerably easier to navigate than maintaining separate SQL strings for every variation of representation management.

However, building a representation involves more than creating a database record.

An appropriate workflow would be:

```text
Create representation metadata
             ↓
       Status: Building
             ↓
Build independent storage artifacts
             ↓
      Validate artifacts
             ↓
Publish active artifact revision
             ↓
        Status: Ready
```

SQLAlchemy would manage the catalog. The representation builder would manage artifact creation and recovery.

---

# 6. Use case — Document ingestion and OCR

**ORM suitability: Good for orchestration metadata, mixed for bulk indexing**

Consider our current indexing process:

```text
Discover files
      ↓
Identify modifications
      ↓
Extract documents
      ↓
Generate chunks
      ↓
Generate embeddings
      ↓
Persist index
```

SQLAlchemy ORM would work well for:

- Material identity.
- Extraction status.
- Reader configuration.
- Page metadata.
- Failure categories.
- Compatibility metadata.
- Representation status.

For example:

```python
material = session.scalar(
    select(MaterialRow).where(
        MaterialRow.source_id == source_id,
        MaterialRow.relative_path == relative_path,
    )
)
```

The application can subsequently determine whether the material has changed.

## The expensive part — inserting chunks and vectors

A naive ORM implementation might construct thousands of mapped objects.

```python
for chunk in chunks:
    session.add(
        ChunkRow(
            text=chunk.text,
            page=chunk.page,
            heading_path=chunk.heading_path,
        )
    )
```

This introduces:

- Python object allocations.
- ORM identity tracking.
- Unit-of-work bookkeeping.
- Attribute instrumentation.
- Potentially larger memory consumption.

Given that indexing is our most resource-intensive workload, I would avoid that approach.

### SQLAlchemy ORM bulk insertion

SQLAlchemy supports direct bulk insertion against mapped classes. [ORM-enabled DML documentation](https://docs.sqlalchemy.org/en/20/orm/queryguide/dml.html)

```python
session.execute(
    insert(ChunkRow),
    [
        {
            "material_id": material_id,
            "page": chunk.page,
            "text": chunk.text,
            "heading_path": chunk.heading_path,
        }
        for chunk in batch
    ],
)
```

We could retain bounded batches and stream vectors without materializing the complete document's embeddings.

The challenge is preserving the correspondence between generated chunk IDs, dense vectors and sparse terms. SQLAlchemy provides ordered `RETURNING` support, although this can reduce batching efficiency on SQLite.

We should compare that with assigning stable chunk identifiers before persistence.

### My proposed indexing architecture

```text
One indexing transaction
│
├── Create indexed material
├── Stream bounded batches
│   ├── Bulk insert chunks
│   ├── Insert dense vectors
│   └── Bulk insert sparse terms
├── Maintain FTS index
└── Commit
```

This retains the existing guarantees of [SubjectStore.add_indexed()](groundly/core/store.py#L630).

**SQLAlchemy is viable here, but this operation deserves a dedicated performance benchmark.**

---

# 7. Use case — Classic RAG retrieval

**ORM suitability: Mixed**

Let's analyze each retrieval channel separately.

## Dense vector search

Our existing implementation uses sqlite-vec's `vec0` virtual tables.

A representative query is:

```sql
SELECT rowid, distance
FROM vectors
WHERE embedding MATCH :embedding
  AND k = :k
ORDER BY distance
```

SQLAlchemy can execute this through a session.

```python
rows = session.execute(
    text(
        """
        SELECT rowid, distance
        FROM vectors
        WHERE embedding MATCH :embedding
          AND k = :k
        ORDER BY distance
        """
    ),
    {
        "embedding": serialized_vector,
        "k": k,
    },
)
```

We could also model portions of the virtual table manually, but using native SQL for sqlite-vec-specific operations is clearer.

SQLAlchemy would still provide connection management, transaction handling and parameter binding.

## Sparse retrieval

Our current sparse retrieval computes weighted token matches.

Some of this could be expressed through SQLAlchemy's expression API, particularly filtering, joins and aggregation.

```python
statement = (
    select(
        SparseTermRow.chunk_id,
        func.sum(SparseTermRow.weight * query_terms.c.weight).label("score"),
    )
    .join(
        query_terms,
        SparseTermRow.token_id == query_terms.c.token_id,
    )
    .group_by(SparseTermRow.chunk_id)
)
```

The actual implementation would need to retain our existing handling for large query-weight collections and SQLite parameter limits.

## BM25 and FTS5

Groundly's existing [BM25 implementation](groundly/core/store.py#L561) deliberately escapes individual query terms to prevent unintended FTS query syntax.

We would preserve that logic.

```python
statement = text(
    """
    SELECT rowid
    FROM chunks_fts
    WHERE chunks_fts MATCH :expression
    ORDER BY bm25(chunks_fts)
    LIMIT :k
    """
)
```

Using an ORM doesn't automatically make full-text query syntax safe. Parameter binding and FTS expression escaping solve different problems.

## Retrieving final candidates

This is where ORM mapping becomes convenient.

```python
statement = select(ChunkRow).where(ChunkRow.id.in_(candidate_ids))

chunks = session.scalars(statement).all()
```

The retrieval pipeline subsequently restores the ranked order, performs reranking and constructs domain `Hit` values.

### Retrieval assessment

| Retrieval operation | Preferred SQLAlchemy mechanism |
|---|---|
| Dense KNN | Native SQL |
| Sparse retrieval | Core expressions or native SQL |
| BM25 | Native SQL |
| Collection filtering | Core expressions or ORM |
| Material filtering | Core expressions or native channel SQL |
| Chunk resolution | ORM or column projections |
| Score fusion | Ordinary Python |
| Reranking | Model adapter |

A complete SQLAlchemy adoption is still feasible. It simply wouldn't eliminate all handwritten SQL.

---

# 8. Use case — Topic trees

**ORM suitability: Excellent**

Topic hierarchies are a natural fit for ORM relationships.

```python
class TopicRow(SubjectBase):
    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    summary: Mapped[str]
    position: Mapped[int]

    parent_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"))

    children: Mapped[list["TopicRow"]] = relationship(
        back_populates="parent",
        order_by="TopicRow.position",
    )

    parent: Mapped["TopicRow | None"] = relationship(
        back_populates="children",
        remote_side=[id],
    )
```

SQLAlchemy supports this through its [self-referential relationship pattern](https://docs.sqlalchemy.org/en/20/orm/self_referential.html).

Retrieving the current two-level topic tree could become:

```python
statement = (
    select(TopicRow)
    .where(TopicRow.parent_id.is_(None))
    .options(selectinload(TopicRow.children))
    .order_by(TopicRow.position)
)
```

### What becomes easier

- Parent-child relationships.
- Ordered topic retrieval.
- Question associations.
- Citation associations.
- Renaming topics.
- Expanding topic depth in the future.

### What remains explicit

Our existing [replace_tree()](groundly/core/store.py#L918) handles important concurrency and integrity rules.

Replacing a tree must preserve:

- Existing question references.
- Moved subtopics.
- Valid topic IDs.
- Protection against simultaneous initial mapping.
- Atomic replacement.

An ORM won't automatically enforce Groundly's business invariants.

We would retain a dedicated atomic tree replacement operation and control flush ordering carefully.

---

# 9. Use case — Question bank and verification

**ORM suitability: Excellent**

This is where I see some of the largest maintainability benefits.

```text
Topic
  └── Question
      ├── QuestionOption
      ├── QuestionCitation
      │   └── Evidence
      └── GenerationProvenance
```

A question mapping could resemble:

```python
class QuestionRow(SubjectBase):
    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))

    kind: Mapped[str]
    stem: Mapped[str]
    code: Mapped[str | None]
    reference_answer: Mapped[str | None]

    options: Mapped[list["OptionRow"]] = relationship(
        cascade="all, delete-orphan",
        order_by="OptionRow.position",
    )

    citations: Mapped[list["CitationRow"]] = relationship(
        cascade="all, delete-orphan",
    )
```

### Creating a question

A repository could construct and persist the entire question aggregate.

```python
question = QuestionRow(
    topic_id=topic_id,
    kind="single",
    stem="Which scheduling policy...",
    options=[
        OptionRow(position=0, text="FIFO", correct=True),
        OptionRow(position=1, text="SJF", correct=False),
    ],
)

session.add(question)
```

This simplifies a significant amount of repetitive insertion and relationship management.

### Verification workflow

```text
Agent proposes questions
          ↓
Domain validation
          ↓
Independent evidence retrieval
          ↓
Citation verification
          ↓
Begin atomic database write
          ↓
Recheck conflicts and topic validity
          ↓
Persist accepted question aggregates
          ↓
Commit
```

The expensive retrieval operation should continue outside the final write lock.

The persistence adapter would deliberately recheck the necessary invariants within the transaction, preserving the guarantees in [add_questions()](groundly/core/store.py#L715).

### Future question types

SQLAlchemy could accommodate several approaches:

| Approach | Description |
|---|---|
| Single question table | Common fields with optional type-specific columns |
| Type-specific detail tables | Shared question identity plus specialized records |
| ORM inheritance | Polymorphic question persistence |
| Validated JSON configuration | Flexible type-specific settings |

For Groundly, I would initially favor common relational fields with specialized detail tables where required.

We can decide on programming exercise persistence separately.

---

# 10. Use case — Student progress and assessment history

**ORM suitability: Excellent**

```text
Attempt
├── Answer
│   └── Review
└── Submission metadata
```

These are conventional relational entities.

```python
class AttemptRow(ProgressBase):
    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime]

    answers: Mapped[list["AnswerRow"]] = relationship(
        cascade="all, delete-orphan",
        order_by="AnswerRow.position",
    )
```

### Recording an attempt

```python
with session_factory.begin() as session:
    session.add(attempt)
    session.flush()
    attempt_id = attempt.id
```

The actual adapter would retain our existing idempotency behavior, returning the previous attempt ID if the same submission token arrives again.

### Fetching assessment history

```python
statement = (
    select(AttemptRow)
    .options(selectinload(AttemptRow.answers))
    .order_by(AttemptRow.created_at.desc())
    .limit(20)
)
```

### Future analytics

SQLAlchemy becomes particularly attractive when building dynamic filters and aggregations.

```python
statement = (
    select(
        AnswerRow.topic_id,
        func.count().label("attempted"),
        func.sum(case((AnswerRow.correct.is_(True), 1), else_=0)).label("correct"),
    )
    .where(AnswerRow.correct.is_not(None))
    .group_by(AnswerRow.topic_id)
)
```

This could support:

- Topic performance.
- Success rates.
- Learning trends.
- Most frequently missed questions.
- Historical mastery.
- Programming language statistics.
- Exam simulation results.

The existing mastery algorithm would remain independently testable domain logic.

---

# 11. Use case — Agent runs and persistent jobs

**ORM suitability: Excellent for history and metadata**

An ORM would work naturally with our new persistent job architecture.

```python
class JobRow(JobsBase):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]
    status: Mapped[str]

    subject_id: Mapped[str | None]
    representation_id: Mapped[str | None]

    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    trace_id: Mapped[str | None]
```

Additional tables could store typed outcome information.

```text
Job
├── ExecutionAttempt
├── AgentOutcome
├── IndexingOutcome
├── BackupOutcome
└── SubmissionOutcome
```

### Marking interrupted jobs

```python
statement = (
    update(JobRow)
    .where(JobRow.status == "running")
    .where(JobRow.owner_id == expired_owner)
    .values(status="interrupted")
)
```

This is useful for reconciliation when a process unexpectedly exits, provided ownership has been established reliably.

We would still keep live ACP handles, subprocesses, threading locks and event queues in memory.

The ORM handles persistent job history. Runtime managers own actual execution.

---

# 12. Use case — OpenTelemetry and the trace inspector

**ORM suitability: Good for inspection, limited for recording**

A possible relational structure:

```text
Trace
├── Span
│   ├── SpanEvent
│   └── SpanLink
└── Operation metadata
```

### Trace inspection

```python
statement = select(SpanRow).where(SpanRow.trace_id == trace_id).order_by(SpanRow.started_at)
```

Searching and filtering traces would be straightforward.

```python
statement = select(TraceRow)

if operation:
    statement = statement.where(TraceRow.operation == operation)

if failed_only:
    statement = statement.where(TraceRow.status == "error")
```

This would expose a clean query interface to the Svelte inspector.

### Trace recording

For the recording path, I'd use bulk insertion.

```python
session.execute(insert(SpanRow), sanitized_batch)
```

We should avoid constructing an ORM object graph for every instrumentation event.

Additional requirements remain:

- Bounded queues.
- Batched writes.
- Retention.
- Dropped-event accounting.
- Privacy-safe attributes.
- Isolation from business transactions.
- Incomplete trace handling.

We would also need to prevent database instrumentation from recursively tracing writes to the trace database.

---

# 13. Use case — AST indexing and code intelligence

**ORM suitability: Good for graph metadata, mixed for graph traversal**

A code representation could contain:

```text
RepositoryFile
├── Symbol
│   ├── Definition
│   └── SourceLocation
└── Relationship
    ├── Caller
    ├── Callee
    └── Relationship kind
```

For example:

```python
class SymbolRow(GraphBase):
    __tablename__ = "symbols"

    id: Mapped[int] = mapped_column(primary_key=True)

    qualified_name: Mapped[str]
    kind: Mapped[str]
    file_id: Mapped[int]
    start_line: Mapped[int]
    end_line: Mapped[int]
```

```python
class EdgeRow(GraphBase):
    __tablename__ = "edges"

    source_id: Mapped[int] = mapped_column(
        ForeignKey("symbols.id"),
        primary_key=True,
    )

    target_id: Mapped[int] = mapped_column(
        ForeignKey("symbols.id"),
        primary_key=True,
    )

    kind: Mapped[str] = mapped_column(primary_key=True)
```

Straightforward operations include:

- Find a symbol.
- Find immediate callers.
- Find files containing definitions.
- Retrieve source ranges.
- Filter by language.
- Find imports.

For deeper graph traversal, SQLAlchemy Core supports recursive common table expressions, while specialized native SQL or graph-oriented storage might eventually be more appropriate.

We shouldn't couple the code intelligence architecture to ORM relationships in a way that requires loading an entire graph into memory.

---

# 14. Use case — Programming exercises and sandbox

**ORM suitability: Excellent for application data**

```text
ProgrammingExercise
├── LanguageConfiguration
├── TestCase
├── ResourceLimits
└── ReferenceSolution
```

Private student data:

```text
Submission
├── Source code
├── Language
├── Verdict
├── ExecutionDuration
└── TestCaseResult
```

The ORM could manage:

- Exercise creation.
- Supported languages.
- Assessment associations.
- Test case definitions.
- Submission history.
- Verdicts.
- Performance statistics.
- Student progress.

The sandbox runtime itself remains behind an independent adapter.

```text
SubmitSolutionHandler
        │
        ├── ExerciseReader
        ├── CodeSandbox
        ├── Judge
        └── SubmissionWriter
```

The execution operation shouldn't hold an open database transaction while waiting for compilation or execution.

We would also need to preserve the separation between portable exercise content, private submissions and any restricted test material.

---

# 15. Use case — MeMo and research experiments

**ORM suitability: Excellent for metadata and results**

```text
Experiment
├── DatasetRevision
├── ExperimentProfile
├── Trial
│   ├── Measurement
│   ├── RepresentationReference
│   └── TraceReference
└── EvaluationResult
```

The ORM would handle:

- Frozen configurations.
- Model metadata.
- Dataset identities.
- Experimental parameters.
- Evaluation questions.
- Trial outcomes.
- Timing measurements.
- Quality scores.

Model weights and large evaluation artifacts would remain external.

Comparing retrieval strategies could eventually use queries such as:

```python
statement = (
    select(
        TrialRow.profile_id,
        func.avg(TrialRow.recall_at_k),
        func.avg(TrialRow.duration_ms),
    )
    .where(TrialRow.experiment_id == experiment_id)
    .group_by(TrialRow.profile_id)
)
```

This is especially appealing for our future testing suite because of the number of potential filtering and comparison dimensions.

---

# 16. Use case — Export, import, backup and restore

**ORM suitability: Limited**

This is where I would retain significant existing infrastructure.

Groundly exports portable database files. It also validates potentially untrusted imported databases.

We need to:

- Inspect physical database schemas.
- Verify indexes, virtual tables and triggers.
- Validate row counts and relationships.
- Check artifact integrity.
- Reject unsupported schemas.
- Perform SQLite-consistent backups.
- Preserve atomic replacement.
- Exclude private student information.

ORM mappings are insufficient to establish that an imported database is trustworthy.

Our existing [bundle validation](groundly/core/bundle.py#L171) and [backup implementation](groundly/core/backup.py#L295) address responsibilities outside the ORM's usual role.

SQLAlchemy can provide access to the underlying driver connection for SQLite-specific operations. [Connection documentation](https://docs.sqlalchemy.org/en/20/core/connections.html)

I'd keep these operations behind dedicated infrastructure adapters and ensure ordinary ORM access occurs only after import validation succeeds.

---

# 17. The biggest risk — ORM relationships across separate databases

Our selected storage model introduces an important constraint.

```text
subject.db
├── Questions
├── Topics
└── Evidence

progress.db
├── Attempts
└── Answers

index.db
├── Chunks
└── Vectors
```

A question exists in `subject.db`.

An answer referencing that question exists in `progress.db`.

A supporting chunk exists in `index.db`.

We cannot treat these as ordinary relational foreign keys across the independent files.

SQLAlchemy can route operations to multiple engines, but that doesn't introduce cross-database referential integrity or guarantee atomic commits across SQLite databases.

SQLite itself documents limitations on atomic transactions involving multiple attached databases when WAL is enabled. [SQLite ATTACH documentation](https://www.sqlite.org/lang_attach.html)

I would establish the following rule:

| Relationship | Implementation |
|---|---|
| Question → options | ORM relationship |
| Question → evidence | ORM relationship |
| Attempt → answers | ORM relationship |
| Source → materials | ORM relationship |
| Trace → spans | ORM relationship |
| Answer → question | Stable logical identifier |
| Citation → representation chunk | Logical provenance reference |
| Job → trace | Optional logical reference |

Relationships between physical databases should be resolved through explicit application operations.

This preserves independent representation storage and private progress databases.

---

# 18. SQLAlchemy with Dishka and Mediary

The resulting runtime architecture could look like this:

```text
CLI / MCP / FastAPI
         ↓
       Mediary
         ↓
    Dishka resolution
         ↓
  Application handler
         ↓
     Repository port
         ↓
 SQLAlchemy repository
         ↓
    Session factory
         ↓
       Engine
         ↓
       SQLite
```

## Resource lifetime

| Resource | Lifetime |
|---|---|
| Database engine manager | Application |
| Database configuration | Application |
| Engine for a selected database | Managed and bounded |
| Session factory | Associated with engine |
| Repository | Operation |
| ORM session | Executing thread or transaction |
| Transaction | Atomic business operation |
| ORM entities | Repository operation |

Our Dishka compatibility spike already identified the dangers of resolving live SQLite connections before dispatching synchronous handlers onto worker threads.

SQLAlchemy has a similar requirement. Its documented concurrency model is one synchronous session per thread and one asynchronous session per task. [Session lifecycle documentation](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)

I would therefore inject session factories into repository adapters.

```python
class SQLAlchemyQuestionReader:
    def __init__(
        self,
        sessions: sessionmaker[Session],
    ):
        self.sessions = sessions

    def get(self, question_id: int) -> Question:
        with self.sessions() as session:
            row = session.get(QuestionRow, question_id)

            if row is None:
                raise QuestionNotFound(question_id)

            return to_domain(row)
```

This ensures the session is created within the actual execution thread.

For transactions involving multiple repository operations, we could introduce a feature-specific unit of work.

---

# 19. ORM pitfalls specific to Groundly

## A. Lazy loading and N+1 queries

Imagine retrieving 200 questions.

```python
questions = session.scalars(select(QuestionRow)).all()

for question in questions:
    print(question.options)
```

Depending on mapping configuration, this could issue one additional query per question.

We should use explicit loading strategies.

```python
statement = select(QuestionRow).options(
    selectinload(QuestionRow.options),
    selectinload(QuestionRow.citations),
)
```

SQLAlchemy also supports `raiseload` to detect unintended lazy access. [Relationship loading documentation](https://docs.sqlalchemy.org/en/20/orm/queryguide/relationships.html)

I would favor explicitly declared loading plans for Groundly's application queries.

## B. Memory consumption during indexing

Avoid putting thousands of chunks, sparse terms, graph edges or trace spans into a session as tracked ORM objects.

Use bounded bulk operations and measure peak memory consumption.

## C. SQLite transaction semantics

We currently rely on explicit `BEGIN IMMEDIATE`, WAL and revalidation under write locks.

SQLAlchemy's SQLite dialect documents differences in transaction behavior across Python driver versions. [SQLite dialect documentation](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html)

We would need deliberate engine configuration and transaction tests. ORM defaults alone won't establish the current consistency guarantees.

## D. Database engine proliferation

One subject could have ten representations.

Fifty subjects could therefore produce hundreds of database files.

We should avoid creating a permanently resident engine and connection pool for every representation.

I'd initially evaluate lazy engine construction, bounded engine retention and SQLAlchemy's `NullPool` for infrequently accessed databases.

## E. Duplicate models

A naive architecture could produce:

```text
QuestionRow
Question
QuestionDTO
QuestionResponse
QuestionView
QuestionSchema
```

We should avoid unnecessary mappings through deliberate model ownership.

| Type | When needed |
|---|---|
| ORM entity | Persistent relational structure |
| Domain type | Business behavior or invariants |
| Read model | Specialized query result |
| Pydantic schema | External validation or serialization |

Simple read operations can directly project selected columns into typed application results.

---

# 20. Proposed ORM-based repository structure

```text
groundly/
├── infrastructure/
│   └── database/
│       ├── engines.py
│       ├── sessions.py
│       ├── transactions.py
│       ├── metadata.py
│       ├── sqlite.py
│       └── initialization.py
│
├── subjects/
│   └── adapters/sqlalchemy/
│       ├── models.py
│       ├── sources.py
│       └── materials.py
│
├── knowledge/
│   └── adapters/sqlalchemy/
│       ├── models.py
│       └── representations.py
│
├── ingestion/
│   └── adapters/sqlalchemy/
│       └── index_writer.py
│
├── retrieval/
│   └── adapters/sqlalchemy/
│       ├── models.py
│       ├── dense.py
│       ├── sparse.py
│       └── bm25.py
│
├── assessment/
│   └── adapters/sqlalchemy/
│       ├── models.py
│       ├── questions.py
│       ├── attempts.py
│       └── analytics.py
│
├── verification/
│   └── adapters/sqlalchemy/
│       ├── evidence.py
│       └── accepted_items.py
│
├── execution/
│   └── adapters/sqlalchemy/
│       └── jobs.py
│
├── observability/
│   └── adapters/sqlalchemy/
│       ├── models.py
│       ├── recorder.py
│       └── inspector.py
│
└── bootstrap/
    └── providers/
        └── database.py
```

Each table mapping would have a single owner. Shared metadata would allow relationships and schema creation within the same physical database.

We should avoid defining competing ORM models for the same table in different feature modules.

---

# 21. Overall suitability by use case

| Use case | Strict ORM object operations | SQLAlchemy ORM + Core/native SQL |
|---|:---:|:---:|
| Subject management | Excellent | Excellent |
| Linked sources | Excellent | Excellent |
| Collections | Excellent | Excellent |
| Representation catalog | Excellent | Excellent |
| OCR metadata | Excellent | Excellent |
| Bulk chunk insertion | Fair | Excellent potential |
| Dense vector search | Poor | Excellent |
| Sparse retrieval | Fair | Good |
| BM25 | Poor | Excellent |
| Topic trees | Excellent | Excellent |
| Question bank | Excellent | Excellent |
| Citation management | Excellent | Excellent |
| Verification writes | Good | Excellent |
| Student progress | Excellent | Excellent |
| Analytics | Good | Excellent |
| Agent job history | Excellent | Excellent |
| Backup and restore | Poor | Good |
| Bundle validation | Poor | Good |
| Trace recording | Fair | Good |
| Trace inspection | Excellent | Excellent |
| AST indexing | Fair | Good |
| Graph traversal | Fair | Good |
| Programming exercises | Excellent | Excellent |
| Experiment tracking | Excellent | Excellent |

These are architectural assessments, not measured performance results.

# 22. My revised recommendation

After examining all these use cases, **I would now seriously favor SQLAlchemy 2.x as the unified database infrastructure for Groundly.**

I'd adopt the ORM for relational models, with Core and native SQL available inside specialized adapters.

| Concern | Recommended technology |
|---|---|
| Database engine | SQLite |
| Persistence framework | SQLAlchemy 2.x |
| Relational entities | SQLAlchemy ORM |
| Dynamic queries | SQLAlchemy expressions |
| Bulk operations | ORM-enabled bulk DML / Core |
| sqlite-vec | Native SQL through SQLAlchemy |
| FTS5 | Native SQL through SQLAlchemy |
| Schema initialization | SQLAlchemy metadata + specialized DDL |
| Application-level transactions | Explicit units of work where needed |
| Migrations | Fresh baseline, evaluate Alembic later |
| Dependency injection | Dishka |
| Application dispatch | Mediary |

This would give us a consistent database abstraction across the application without sacrificing the specialized capabilities Groundly depends on.

---

# 23. What I'd validate before committing

Given our previous successful framework spikes, I would run one more disposable experiment comparing three implementations.

1. Existing raw `sqlite3`.
2. SQLAlchemy ORM with ordinary mapped objects.
3. SQLAlchemy ORM with optimized bulk operations and native vector queries.

Using the same synthetic course dataset and operations:

| Benchmark | Why it matters |
|---|---|
| Insert 10,000 chunks with vectors | Primary indexing bottleneck |
| Peak memory during insertion | Laptop resource constraints |
| Dense, sparse and BM25 retrieval | Specialized SQLite compatibility |
| Combined retrieval result parity | Grounding correctness |
| Load 1,000 questions and options | ORM relationship efficiency |
| Record attempts and reviews | Transaction correctness |
| Aggregate mastery statistics | Future dashboard performance |
| Concurrent reads and writes | MCP and UI coexistence |
| Mid-index rollback | Data integrity |
| Database startup | CLI responsiveness |
| Dishka + Mediary integration | Architectural compatibility |
| Pyrefly validation | Maintainability |

This would let us make the decision using actual measurements from your machine instead of generic ORM performance assumptions.

**I'd suggest proceeding with this comparison before choosing the final persistence framework.**

*No repository changes or SQLAlchemy installations were made. The ORM layouts are proposed designs. Specialized query compatibility, transaction behavior and performance still need empirical validation.*

> proceed

<details><summary>6 previous messages</summary>

> I’ll run the three-way comparison in a temporary directory, using the same data and correctness checks for each implementation. I’ll measure indexing time and memory separately from retrieval and assessment queries, then use the results to recommend a persistence approach.
>
> `★ Insight ─────────────────────────────────────`
> Groundly’s chunk IDs tie citations, vectors and sparse terms together. The benchmark will check those links after both successful and interrupted writes. It will also measure first-query latency separately, since a short CLI command pays startup costs that a running server can reuse.
> `─────────────────────────────────────────────────`
>
> The first bulk insert exposed a schema detail. SQLAlchemy read the SQLite primary key as nullable and rejected ordered ID returns. I’ve made that constraint explicit in the temporary mapping and restarted the comparison. The production schema is unchanged.
>
> The first runs put plain SQLite at about 2.5 seconds, bulk SQLAlchemy at 3.7 seconds and ordinary ORM writes at 5.5 seconds for 10,000 chunks. I’m checking whether the same pattern holds for question loading and mastery, where the shape of the query may matter more.
>
> All three paths returned the same rankings and citations across 12 queries. The optimized mastery query was about twice as fast as Groundly’s current implementation, so I’m testing the same two-column read in plain SQLite to isolate where that gain comes from.
>
> `★ Insight ─────────────────────────────────────`
> Reading only topic IDs and grades cut mastery computation from 29.1 ms to 8.0 ms in plain SQLite. That gives us a concrete use for CQRS here. A dashboard query can ask for exactly the data it needs while the attempt history still returns full answers and comments.
> `─────────────────────────────────────────────────`
</details>

## SQLAlchemy benchmark results

I ran all three implementations against Groundly’s actual SQLite schema on your M1 Pro, using SQLAlchemy 2.0.59 and Python 3.14.6.

**My recommendation is to adopt SQLAlchemy selectively, with ORM for business entities and specialized persistence for indexing and retrieval.**

The results make a fairly compelling case for the CQRS architecture we've been discussing.

### 1. Performance comparison

The synthetic course contained 10,000 chunks, 1,024-dimensional embeddings, 120,000 sparse terms, 1,000 questions, 4,000 options and 10,002 recorded answers.

| Operation | Current sqlite3 | Full ORM | Optimized SQLAlchemy |
|---|---:|---:|---:|
| Index 10,000 chunks | **2.46 s** | 5.47 s | 3.71 s |
| Peak process memory | **67 MiB** | 100 MiB | 104 MiB |
| Dense retrieval | 11.82 ms | 11.04 ms | 11.46 ms |
| Sparse retrieval | 2.05 ms | 1.82 ms | 2.05 ms |
| BM25 retrieval | 2.26 ms | 2.07 ms | 2.36 ms |
| Combined RRF retrieval | 12.75 ms | 12.20 ms | 13.28 ms |
| Load 1,000 questions | **6.95 ms** | 36.24 ms | 11.14 ms |
| Calculate mastery | 29.13 ms | 49.45 ms | **14.35 ms** |
| Database startup | **112 ms** | 225 ms | 225 ms |

Indexing results are medians of three independent processes. Read results are medians of nine warm measurements.

The retrieval implementations all reuse Groundly's native SQLite search operations. Their small timing differences are insignificant for this architectural decision.

### 2. Correctness and compatibility

| Test | sqlite3 | ORM | Optimized ORM |
|---|:---:|:---:|:---:|
| Identical stored chunks and embeddings | ✅ | ✅ | ✅ |
| Identical sparse terms | ✅ | ✅ | ✅ |
| Identical rankings and citations | ✅ | ✅ | ✅ |
| Duplicate attempt protection | ✅ | ✅ | ✅ |
| Atomic review submission | ✅ | ✅ | ✅ |
| Mastery result parity | ✅ | ✅ | ✅ |
| Concurrent reader during indexing | ✅ | ✅ | ✅ |
| Rollback after 5,000 chunks | ✅ | ✅ | ✅ |

I also verified the proposed framework combination separately.

| Integration | Result |
|---|---|
| SQLAlchemy + Dishka | ✅ |
| SQLAlchemy + Mediary | ✅ |
| Request-scoped resolution | ✅ |
| Typed ORM query handler | ✅ |
| Pyrefly validation of the typed integration | ✅ Zero errors |

There is no immediate technical incompatibility preventing us from adopting this stack.

---

## 3. What the results tell us

### Indexing deserves its own persistence strategy

Ordinary ORM indexing took **2.23× as long** as the current implementation. Bulk SQLAlchemy reduced that to 1.51×.

Groundly's indexing pipeline already has characteristics that make ordinary ORM persistence less attractive.

- Streaming embeddings in bounded batches.
- Maintaining correspondence between chunk IDs and vectors.
- Updating FTS5 through database triggers.
- Inserting potentially millions of sparse terms.
- Rolling back an entire material when processing fails.

Future AST indexing introduces similar workloads with nodes, edges, references and symbol relationships.

I would keep these operations behind dedicated indexing interfaces, allowing each indexing implementation to choose its optimal storage mechanism.

### Business entities are a much better ORM fit

Loading 1,000 questions through ORM relationships took 36 ms. That's five times slower than the current implementation, but still perfectly reasonable for a local application.

For Groundly, the maintainability benefits could justify that cost.

Consider the future relationships between entities.

```text
Subject
 ├── SourceRoot
 │    └── IndexingRule
 ├── Material
 │    └── IndexRepresentation
 ├── Topic
 │    └── Question
 │         ├── Option
 │         ├── Citation
 │         └── TestCase
 └── Assessment
      └── Attempt
           ├── Answer
           ├── Review
           └── ExecutionResult
```

SQLAlchemy would simplify relationship management, persistence mapping, transaction handling and schema evolution for these entities.

These relationships would still respect module ownership and separate database boundaries.

### CQRS has a measurable benefit

The most interesting result came from an additional control experiment.

Groundly currently loads complete answer records to calculate mastery, including JSON responses, comments and other fields that the calculation doesn't consume.

I tested a dedicated query that retrieves only `topic_id` and `correct`.

| Mastery implementation | Time |
|---|---:|
| ORM entities | 49.45 ms |
| Current implementation | 29.13 ms |
| SQLAlchemy projection | 14.35 ms |
| SQLite projection | **7.96 ms** |

The dedicated SQLite query was **3.66× faster** than our existing implementation, with identical mastery results.

This is precisely where CQRS becomes valuable for Groundly. Our commands can work with rich business entities while dashboard queries retrieve purpose-specific data.

---

## 4. How I would distribute persistence across Groundly

| Business module | Preferred persistence | Reason |
|---|---|---|
| Subject registry | ORM | Source roots, linked directories, configuration |
| Material management | ORM | Lifecycle, identity, metadata |
| Indexing configuration | ORM | Rules, strategies, representations |
| Document indexing | Native SQL / bulk operations | Streaming and high-volume writes |
| OCR | ORM metadata + filesystem | Extraction records and generated artifacts |
| Classic RAG | Native SQL | sqlite-vec, FTS5, sparse retrieval |
| MeMo | Dedicated adapter | Experimental representation and storage requirements |
| AST and code graph | Dedicated adapter | Graph construction and traversal |
| Knowledge maps | ORM | Hierarchies and citations |
| Question bank | ORM | Relationships and validation |
| Assessments | ORM | Transactional business operations |
| Student progress | ORM + projections | Writes and dashboard queries |
| Code sandbox | ORM + filesystem | Exercises, submissions, execution artifacts |
| ACP bridges | ORM where persistence is needed | Sessions and execution history |
| OTel traces | Bulk SQL + projections | Append-heavy span storage and inspector queries |
| Import/export | Dedicated adapter | Portable bundles and trust-boundary validation |

The important architectural rule would be that **each business module owns its persistence interfaces and implementation**.

SQLAlchemy would be an infrastructure dependency.

## 5. How it fits with the architecture we've chosen

```mermaid
flowchart TD
    CLI[CLI] --> M
    MCP[MCP] --> M
    UI[Web UI] --> M

    M[Mediary] --> C[Command handlers]
    M --> Q[Query handlers]

    C --> D[Domain logic]
    D --> R[Repository interfaces]
    Q --> P[Read interfaces]

    R --> ORM[SQLAlchemy ORM]
    R --> IDX[Specialized index writers]

    P --> CORE[SQLAlchemy projections]
    P --> SQL[Native search queries]

    ORM --> DB[(SQLite)]
    IDX --> DB
    CORE --> DB
    SQL --> DB

    DI[Dishka] -.-> C
    DI -.-> Q
    DI -.-> ORM
    DI -.-> IDX
```

For example, the assessment module could look like this.

```text
assessments/
├── domain/
│   ├── attempt.py
│   ├── answer.py
│   └── grading.py
├── application/
│   ├── commands/
│   │   ├── submit_attempt.py
│   │   └── record_review.py
│   ├── queries/
│   │   ├── get_mastery.py
│   │   └── get_history.py
│   └── ports/
│       ├── attempts.py
│       └── progress_reader.py
└── infrastructure/
    └── sqlalchemy/
        ├── models.py
        ├── attempts.py
        └── progress_reader.py
```

Dishka supplies the implementations. Mediary dispatches the operations. The application layer remains independent of SQLAlchemy.

That also means a future change in how MeMo or code graphs are persisted would have little impact on assessments.

## 6. Our three realistic choices

| | A — sqlite3 | B — SQLAlchemy everywhere | C — Selective SQLAlchemy |
|---|---|---|---|
| Relational maintainability | Moderate | Excellent | Excellent |
| Indexing efficiency | Excellent | Moderate | Excellent with native writers |
| Specialized storage flexibility | Excellent | Moderate | Excellent |
| Relationship management | Manual | Automatic | Automatic where useful |
| Dependency footprint | Smallest | Larger | Larger |
| Persistence consistency | High | Highest | Moderate |
| Future extensibility | Good | Good | Excellent |
| Implementation complexity | Low initially | Moderate | Moderate |

### My recommendation — C

Adopt the following combination.

- **SQLAlchemy ORM** for relational business entities.
- **SQLAlchemy Core** for projections and suitable bulk operations.
- **Native SQLite** for specialized indexing and retrieval.
- **Alembic** for future schema evolution, starting with a clean baseline when useful.
- **Dishka** for dependency and resource lifetimes.
- **Mediary** for commands and queries.

I would avoid generic repositories, a custom ORM abstraction and mandatory ORM mappings for every table.

Given that we have no existing users, this is a particularly good opportunity to redesign the schema around module ownership without carrying forward legacy compatibility requirements.

---

## 7. The next architectural decision

Before settling on C, there is one question worth discussing because it directly affects how much complexity the ORM introduces.

**Should our domain entities also be SQLAlchemy models?**

| | A — Separate models | B — Shared ORM entities | C — Imperative mapping |
|---|---|---|---|
| Domain independence | Complete | Limited | Complete |
| Duplicate definitions | Higher | Minimal | Moderate |
| Mapping complexity | Moderate | Low | Higher |
| ORM convenience | High | Highest | High |
| Unit testing without DB | Excellent | Good | Excellent |

I'm leaning toward investigating **C — imperative mapping**, because SQLAlchemy can map ordinary Python dataclasses without requiring the domain layer to import SQLAlchemy. That could fit our enforced business module boundaries particularly well.

I'd compare all three using Groundly's actual `Attempt`, `Question` and `Material` entities before deciding.

[Download the benchmark scripts and measurements](/tmp/groundly-sql.whzYNo/comparison.zip)

*No repository files or project dependencies were changed. The benchmark used synthetic data and excluded OCR, neural inference, reranking and full CLI startup. Concurrent access testing covered reader isolation during an interrupted write, not sustained contention.*

> lets go with C

<details><summary>1 previous message</summary>

> I’ll take C to mean imperative mapping within the selective SQLAlchemy approach. I’ll use the brainstorming skill to check how that fits Groundly’s actual entities before we settle the details.
</details>

Let's settle on **C — imperative mapping**, alongside selective SQLAlchemy adoption.

This gives us a consistent persistence architecture across every business module.

## 1. Domain entities

Our domain remains ordinary Python.

```python
@dataclass
class Attempt:
    id: int | None
    token: str
    question_count: int
    answers: list[Answer]

    def pending_reviews(self) -> list[Answer]:
        return [answer for answer in self.answers if answer.correct is None]
```

No SQLAlchemy imports, database sessions or persistence methods.

## 2. Infrastructure mapping

Infrastructure teaches SQLAlchemy how to persist those entities.

```python
mapper_registry.map_imperatively(
    Attempt,
    attempts_table,
    properties={
        "answers": relationship(
            Answer,
            cascade="all, delete-orphan",
            lazy="raise",
        ),
    },
)
```

The `lazy="raise"` setting prevents accidental database queries when accessing unloaded relationships.

One important qualification is that SQLAlchemy still instruments mapped classes at runtime. Domain independence is therefore at the source-code and dependency level. [SQLAlchemy mapping documentation](https://docs.sqlalchemy.org/en/20/orm/mapping_styles.html)

## 3. Our resulting architecture

```text
assessments/
├── domain/
│   ├── attempt.py
│   ├── answer.py
│   └── grading.py
├── application/
│   ├── commands/
│   ├── queries/
│   └── ports/
│       ├── attempt_repository.py
│       └── progress_reader.py
├── infrastructure/
│   └── persistence/
│       ├── tables.py
│       ├── mappings.py
│       ├── attempt_repository.py
│       └── progress_reader.py
├── contracts/
└── provider.py
```

Each business module follows the same dependency rules, creating only the files it needs.

## 4. Decisions consolidated

| Concern | Decision |
|---|---|
| Architecture | Modular monolith |
| Startup | Explicit `groundly start` |
| Application dispatch | Mediary |
| Dependency injection | Dishka |
| Application pattern | CQRS |
| Domain entities | Plain Python dataclasses |
| ORM | SQLAlchemy imperative mapping |
| Read projections | SQLAlchemy Core or native SQL |
| Specialized indexing | Dedicated persistence adapters |
| Database | SQLite |
| Source materials | Linked by default |
| Index representations | Independently stored |
| Schema compatibility | Clean baseline, breaking changes accepted |

## 5. Next decision — transaction ownership

This is particularly relevant now that we have Mediary, Dishka and SQLAlchemy.

We have three approaches.

| | A — Repository | B — Handler | C — Mediator middleware |
|---|---|---|---|
| Transaction owner | Individual repository | Explicit unit of work | Command pipeline |
| Multiple repository writes | Difficult | Easy | Easy within one database |
| Visibility | High | High | Implicit |
| Boilerplate | Low | Moderate | Low |
| Long-running indexing | Good | Excellent | Requires exceptions |
| Sandbox execution | Good | Excellent | Requires exceptions |
| Multiple databases | Explicit | Explicit | More complicated |

**I lean toward B — explicit units of work**, with simple repositories managing their own transactions for isolated operations.

Groundly has several workflows where a command's lifetime is significantly longer than its database transaction.

```text
IndexMaterial
    ├── Extract document
    ├── Perform OCR
    ├── Generate embeddings
    ├── Begin transaction
    ├── Persist representation
    └── Commit
```

Similarly, sandbox execution could take several seconds, and an ACP interaction could take minutes. We should avoid holding database transactions throughout those operations.

Would you prefer **B**, or should we explore how C could accommodate these workflows through selective transactional middleware?

*These are architectural decisions only. The previous benchmark validated imperative mapping for storage operations, but the proposed domain dataclass mapping still needs dedicated validation. No production files were changed.*

> lets look at how C would work, but if its too much of a hassle, we should keep B

<details><summary>1 previous message</summary>

> I’ll check how Mediary middleware actually wraps handlers and trace where Groundly opens transactions today. The deciding question is whether C simplifies ordinary commands without complicating indexing, grading or sandbox runs.
</details>

## C — Transactional middleware

I've checked how Mediary implements its pipeline behaviors, how Dishka resolves dependencies and how Groundly currently manages transactions.

**C is feasible, but there's a complication specific to our stack that makes me lean toward B.**

Let's walk through it.

## 1. How C would work

Mediary supports pipeline behaviors that wrap command execution. We could introduce a `TransactionBehavior` that automatically manages database transactions for selected commands.

```mermaid
flowchart TD
    A[CLI / MCP / UI] --> B[Mediary]
    B --> C[Tracing behavior]
    C --> D[Validation behavior]
    D --> E{Transactional command?}
    E -->|Yes| F[Begin transaction]
    E -->|No| G[Execute handler]
    F --> H[Execute handler]
    H --> I{Successful?}
    I -->|Yes| J[Commit]
    I -->|No| K[Rollback]
    J --> L[Return result]
    G --> L
    K --> M[Propagate exception]
```

Commands could explicitly declare their transactional requirements.

```python
@command
@dataclass(frozen=True)
class RecordReviews(Command[None]):
    reviews: list[Review]

    transaction = Database.PROGRESS
```

The handler becomes particularly clean.

```python
@dataclass
class RecordReviewsHandler:
    repository: ReviewRepository

    def handle(self, command: RecordReviews) -> None:
        self.repository.record(command.reviews)
```

The middleware owns the transaction lifecycle.

Conceptually, it would look like this.

```python
class TransactionBehavior:
    async def handle(self, command, next):
        database = getattr(command, "transaction", None)

        if database is None:
            return await next()

        async with self.transactions.begin(database):
            return await next()
```

This is attractive because transaction handling becomes consistent across modules.

## 2. How much of Groundly would benefit?

| Command | Automatic transaction | Database |
|---|---|---|
| RenameSubject | Yes | Registry |
| UpdateIndexingRules | Yes | Registry |
| SubmitQuestions | Yes, after verification | Subject |
| SubmitTopicTree | Yes, after verification | Subject |
| RecordReviews | Yes | Progress |
| SubmitAttempt | Partial | Subject + progress |
| UpdateExercise | Yes | Subject |
| SaveSandboxResult | Yes | Progress |
| IndexDirectory | No | Multiple operations |
| IndexMaterial | Custom | Subject |
| ImportSubject | Custom | Filesystem + databases |
| ExportSubject | No | Read operation |
| ExecuteSubmission | No | External execution |
| RunAgent | No | External execution |
| GenerateEmbeddings | No | Model execution |
| RecordTraceBatch | Custom | Observability |

We could increase C's coverage by decomposing workflows into smaller commands.

For example, a future sandbox execution could become:

```text
ExecuteSubmission
    ├── CreateExecution        [transactional]
    ├── StartSandbox
    ├── ExecuteTestCases
    ├── CollectResults
    └── SaveExecutionResults   [transactional]
```

That decomposition is useful when those operations represent independently meaningful state transitions. Otherwise, we're introducing additional commands and handlers to accommodate the middleware.

## 3. Where C becomes complicated

### Problem 1 — Mediary's threading model

This is the most significant finding.

I checked the installed Mediary implementation we used in our earlier spike.

- Pipeline behaviors execute asynchronously.
- Synchronous handlers execute on worker threads.
- Dishka resolves handlers and behaviors through its scoped container.

SQLAlchemy recommends one synchronous session per thread or one asynchronous session per task. [SQLAlchemy session concurrency documentation](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)

A naive implementation would produce this execution flow.

```text
Event-loop thread
    TransactionBehavior
        Create session
        Begin transaction

        Worker thread
            CommandHandler
                Use session

        Commit transaction
        Close session
```

That crosses execution boundaries and requires careful session ownership, particularly during cancellation.

We have three ways to address it.

| Solution | Cost |
|---|---|
| Adopt AsyncSession and aiosqlite | Async persistence throughout participating modules |
| Execute the entire transactional pipeline in one worker | Additional execution infrastructure |
| Move transaction ownership into the synchronous handler | Essentially B |

For a single-user application with synchronous SQLite, the third option is compelling.

### Problem 2 — Multiple databases

Groundly already separates subject knowledge from student progress.

Consider [submit_attempt](./groundly/agents/quiz.py#L231).

```text
SubmitAttempt
    ├── Validate submission
    ├── Read questions from store.db
    ├── Grade answers
    └── Write attempt to progress.db
```

Only the final operation needs a progress write transaction.

Middleware wrapping the entire command needs to understand which database participates, when to acquire the write lock and whether the operation spans multiple databases.

An explicit unit of work expresses this naturally.

### Problem 3 — Indexing has special transaction semantics

One correction to our earlier discussion is important here.

Groundly currently **streams embeddings inside the per-material transaction**, as implemented in [pipeline.py](./groundly/ingestion/pipeline.py#L438) and [store.py](./groundly/core/store.py#L630).

```text
Extract document
Begin transaction
    Insert material
    Generate embedding batch
    Persist batch
    Generate embedding batch
    Persist batch
    ...
Commit
```

This allows bounded memory consumption and complete rollback on embedding failure.

We verified that rollback behavior in our previous benchmark.

Automatically wrapping the entire indexing command could extend that transaction across extraction, OCR and filesystem operations unnecessarily.

Future AST and MeMo implementations may require entirely different transaction boundaries.

### Problem 4 — SQLite locking semantics

Groundly's [ProgressStore](./groundly/core/progress.py#L187) explicitly uses `BEGIN IMMEDIATE`.

That protects operations such as:

- Checking whether an attempt token already exists.
- Preventing duplicate submissions.
- Validating that an answer has not already been reviewed.
- Applying an entire review batch atomically.

A generic transaction middleware would need to preserve these semantics through configurable transaction policies.

At this point, our middleware would need to understand:

```text
TransactionPolicy
    ├── Target database
    ├── Locking mode
    ├── Session lifetime
    ├── Execution thread
    ├── Nested transaction behavior
    └── Cancellation behavior
```

That's considerable infrastructure for our use case.

---

## 4. What B would actually look like

I think B becomes much more attractive once we see how little boilerplate it requires.

### Application interface

```python
class AssessmentUnitOfWork(Protocol):
    attempts: AttemptRepository
    reviews: ReviewRepository

    def __enter__(self) -> Self: ...

    def __exit__(self, exc_type, exc, tb) -> None: ...

    def commit(self) -> None: ...
```

### Command handler

```python
@dataclass
class SubmitAttemptHandler:
    questions: QuestionReader
    uow_factory: AssessmentUnitOfWorkFactory

    def handle(self, command: SubmitAttempt) -> int:
        questions = self.questions.get(command.question_ids)

        attempt = grade_attempt(
            questions,
            command.answers,
        )

        with self.uow_factory() as uow:
            attempt_id = uow.attempts.save_once(
                command.token,
                attempt,
            )
            uow.commit()

        return attempt_id
```

The infrastructure implementation handles rollback, connection cleanup, SQLite locking and SQLAlchemy session creation.

Dishka injects the factory. The handler creates the unit of work on its executing thread.

### A simple command

```python
@dataclass
class RecordReviewsHandler:
    uow_factory: AssessmentUnitOfWorkFactory

    def handle(self, command: RecordReviews) -> None:
        with self.uow_factory() as uow:
            uow.reviews.record(command.reviews)
            uow.commit()
```

The difference between B and C for this handler is effectively two lines.

### A complex command

```python
@dataclass
class ExecuteSubmissionHandler:
    sandbox: Sandbox
    uow_factory: AssessmentUnitOfWorkFactory

    def handle(self, command: ExecuteSubmission):
        with self.uow_factory() as uow:
            execution_id = uow.executions.create(command)
            uow.commit()

        result = self.sandbox.execute(command.code)

        with self.uow_factory() as uow:
            uow.executions.complete(execution_id, result)
            uow.commit()

        return result
```

Here B makes the intended transaction boundaries immediately visible. A production implementation would also persist failure and cancellation states.

---

## 5. We should still use Mediary middleware

Choosing B doesn't reduce the usefulness of Mediary's pipeline capabilities.

I would reserve middleware for genuinely cross-cutting concerns.

| Behavior | Recommendation |
|---|---|
| OpenTelemetry tracing | ✅ |
| Correlation IDs | ✅ |
| Structured logging | ✅ |
| Execution duration | ✅ |
| Input validation | ✅ Where shared |
| Exception instrumentation | ✅ |
| Automatic transactions | ❌ |
| Automatic retries | Only explicitly retryable operations |
| Automatic caching | Defer |
| Authorization | Defer |

Our eventual trace inspector could display these boundaries naturally.

```text
SubmitAttempt                         14.2 ms
├── ValidateSubmission                 0.3 ms
├── LoadQuestions                      4.1 ms
├── GradeAnswers                       0.8 ms
└── ProgressTransaction                9.0 ms
    ├── CheckSubmissionToken           1.2 ms
    ├── InsertAttempt                  1.5 ms
    ├── InsertAnswers                  2.2 ms
    └── Commit                         4.1 ms
```

*Illustrative trace, with hypothetical timings.*

## 6. Final comparison

| Criterion | B — Explicit UoW | C — Middleware |
|---|---|---|
| Handler boilerplate | Slightly higher | Minimal |
| Transaction visibility | Excellent | Implicit |
| Synchronous SQLite | Natural | Additional coordination |
| Dishka integration | Simple | More involved |
| Multiple databases | Straightforward explicit boundaries | Additional policies |
| Long-running workflows | Excellent | Selective exceptions |
| Unit testing | Simple fake UoW | Requires pipeline tests for transaction behavior |
| Future indexing strategies | Excellent | Requires accommodation |
| Debugging | Straightforward | More indirect |
| Maintenance cost | **Low** | Medium–high |

## My recommendation

**Keep B — explicit, module-specific units of work.**

I'd establish five architectural rules.

1. Application handlers determine transaction boundaries.
2. Infrastructure owns transaction implementation and session lifecycle.
3. Repositories participating in a unit of work never commit independently.
4. Queries use dedicated read interfaces with short-lived connections.
5. Mediary middleware handles cross-cutting concerns, including observability.

This preserves the benefits of CQRS, Dishka, imperative mapping and Mediary without introducing another framework within Groundly.

We could introduce transactional middleware later for a well-defined subset of commands if repetitive transaction management becomes a measurable maintenance problem.

*I inspected the installed Mediary implementation and existing Groundly transaction paths. I haven't built a transactional middleware prototype or tested cancellation across threads. No production files were changed.*

> great, lets keep B

<details><summary>1 previous message</summary>

> I’ll carry B forward and check the draft for any earlier decisions that affect how we define the unit of work.
</details>

Agreed. **B — explicit, module-specific units of work** is our architectural decision.

### Transaction ownership

| Responsibility | Owner |
|---|---|
| Transaction boundaries | Command handler |
| Session creation and cleanup | Infrastructure |
| Commit decision | Command handler |
| Automatic rollback on failure | Unit of work |
| Database locking strategy | Persistence adapter |
| Dependency resolution | Dishka |
| Tracing and instrumentation | Mediary middleware |

We'll use one transaction owner per atomic operation, with specialized transaction boundaries for indexing, imports and long-running workflows.

## Where we stand

Our architecture is now taking a fairly definitive shape.

| Area | Decision |
|---|---|
| Architecture | Modular monolith |
| Application pattern | CQRS |
| Mediator | Mediary |
| Dependency injection | Dishka |
| Domain models | Plain dataclasses |
| ORM | SQLAlchemy imperative mapping |
| Transactions | Explicit units of work |
| Read models | Dedicated projections |
| Specialized storage | Native adapters |
| Observability | OpenTelemetry |
| Startup | Explicit `groundly start` |

## Next topic — inter-module communication

This is an important remaining decision for composability.

Consider what should happen when a student removes a material.

- Remove its document chunks and vectors.
- Remove its AST representation, if present.
- Invalidate affected citations.
- Update indexing status.
- Preserve historical assessment records.
- Notify the UI.

We have three approaches.

| | A — Direct interfaces | B — Mediator orchestration | C — Domain events |
|---|---|---|---|
| Coupling | Explicit | Moderate | Low |
| Execution flow | Visible | Centralized | Distributed |
| Adding new consumers | Modify caller | Modify orchestrator | Register handler |
| Failure handling | Simple | Centralized | More involved |
| Extensibility | Moderate | High | Very high |

I'm leaning toward **a combination of B and C**, using explicit orchestration for operations that must succeed together and domain events for independent reactions.

This is particularly relevant to future OCR engines, AST indexing, MeMo, sandbox execution and the trace inspector.

I'd suggest we explore how that combination would work across Groundly's actual workflows, including failure handling and consistency guarantees.

*Decisions remain in the design discussion. No repository changes have been made.*

> would domain events be more streamlined via an event bus?

<details><summary>1 previous message</summary>

> I’ll check what Mediary already provides for events and how it handles subscriber failures. That will tell us whether Groundly needs a separate bus.
</details>

Yes, and **Mediary already provides an in-process event bus**. We can use it without introducing another library, background service or message broker.

This is actually one of the stronger arguments for our earlier Mediary decision.

## 1. Commands, queries and events

We would have three complementary communication mechanisms.

| | Command | Query | Event |
|---|---|---|---|
| Purpose | Perform an action | Retrieve information | Announce something that happened |
| Handlers | Exactly one | Exactly one | Zero or more |
| Returns | Optional result | Result | Nothing |
| Example | `IndexMaterial` | `GetMaterial` | `MaterialIndexed` |
| Mediary operation | `send()` | `send()` | `publish()` |

All three use the same underlying infrastructure. [Mediary documentation](https://pypi.org/project/mediary/0.4.0/)

```mermaid
flowchart TD
    CLI[CLI] --> M
    MCP[MCP] --> M
    UI[Web UI] --> M

    M[Mediary] --> C[Command Bus]
    M --> Q[Query Bus]
    M --> E[Event Bus]

    C --> CH[Command handler]
    Q --> QH[Query handler]

    CH --> U[Unit of Work]
    U --> DB[(SQLite)]
    CH -->|After commit| E

    E --> H1[Event handler A]
    E --> H2[Event handler B]
    E --> H3[Event handler C]
```

These are logical responsibilities within the same Mediary instance.

## 2. How this improves Groundly's extensibility

Consider our future multi-representation indexing system.

A student links a directory containing PDFs, Markdown documentation and Python source code.

```text
algorithms/
├── lectures/
│   ├── sorting.pdf
│   └── graphs.pdf
├── documentation/
│   └── complexity.md
└── exercises/
    ├── mergesort.py
    └── dijkstra.py
```

After indexing a material, we could publish an event.

```python
@event
@dataclass(frozen=True)
class MaterialIndexed(Event):
    subject_id: UUID
    material_id: UUID
    representation: str
    chunk_count: int
```

Multiple modules could subscribe independently.

```mermaid
flowchart LR
    I[Indexing] --> E((MaterialIndexed))

    E --> UI[UI notification]
    E --> S[Statistics refresh]
    E --> C[Cache invalidation]
    E --> K[Knowledge map freshness]
    E --> X[Experimental comparison]
```

When we introduce an experimental retrieval evaluation module, we register another handler. The indexing module's implementation remains unchanged.

That's the kind of composability we've been aiming for.

## 3. Potential Groundly events

I'd initially organize events by the module that owns the fact being announced.

| Module | Potential events |
|---|---|
| Subjects | `SubjectCreated`, `SubjectRemoved`, `SourceRootLinked` |
| Materials | `MaterialAdded`, `MaterialRemoved`, `MaterialChanged` |
| Indexing | `MaterialIndexed`, `IndexingCompleted`, `IndexingFailed` |
| OCR | `ExtractionCompleted`, `ExtractionFailed` |
| Knowledge maps | `TopicTreeUpdated`, `TopicRemoved` |
| Questions | `QuestionsAccepted`, `QuestionsRemoved` |
| Assessments | `AttemptSubmitted`, `AnswerReviewed` |
| Sandbox | `ExecutionCompleted`, `ExecutionFailed` |
| ACP | `AgentRunCompleted`, `AgentRunFailed` |
| Configuration | `IndexingRulesChanged` |

These are candidates. I'd introduce each event when it has a concrete consumer.

### Example — student submits an assessment

```mermaid
sequenceDiagram
    participant UI
    participant M as Mediary
    participant A as Assessments
    participant DB as Progress DB
    participant E as Event Bus
    participant D as Dashboard
    participant R as Recommendations

    UI->>M: SubmitAttempt
    M->>A: Handle command
    A->>A: Grade answers
    A->>DB: Save attempt and commit
    A->>E: AttemptSubmitted
    E->>D: Invalidate progress view
    E->>R: Refresh recommendations
    A-->>M: Attempt ID
    M-->>UI: Result
```

Later, we could introduce spaced repetition, achievements or adaptive testing through additional subscribers.

## 4. How it fits with our interfaces

I'd put externally consumable events in each module's contracts package.

```text
groundly/
├── assessments/
│   ├── contracts/
│   │   ├── commands.py
│   │   ├── queries.py
│   │   ├── events.py
│   │   └── dto.py
│   ├── domain/
│   ├── application/
│   │   ├── commands/
│   │   ├── queries/
│   │   └── handlers/
│   └── infrastructure/
│
├── recommendations/
│   ├── application/
│   │   └── handlers/
│   │       └── attempt_submitted.py
│   └── infrastructure/
│
└── bootstrap/
    ├── mediator.py
    └── providers.py
```

The dependency is straightforward.

```text
recommendations.application
        │
        ▼
assessments.contracts.events
```

The recommendation module never imports assessment repositories, ORM mappings or internal services.

We can enforce this through the same module boundary checks we've discussed.

For strict domain independence, pure domain events can remain ordinary dataclasses, with their Mediary integration handled at the application boundary.

## 5. The important distinction — required work versus reactions

This is where event-driven architectures can become unnecessarily complicated.

Consider deleting a material. Groundly currently removes vectors, chunks and the material within [one transaction](./groundly/core/store.py#L475). SQLite triggers and foreign keys handle additional cleanup.

We should preserve that guarantee.

| Operation | Mechanism |
|---|---|
| Remove material record | Explicit transaction |
| Remove vectors | Explicit transaction |
| Remove chunks | Explicit transaction |
| Invalidate affected citations | Database constraints or explicit transaction |
| Prevent obsolete representations from being queried | Explicit consistency guarantee |
| Refresh UI | Event |
| Refresh dashboard | Event |
| Invalidate disposable caches | Event |
| Record optional analytics | Event |

My proposed rule:

> If the command would be incorrect without an operation succeeding, that operation belongs to the command's explicit consistency boundary.

Events are ideal for independent reactions.

This also prevents an event chain from becoming the hidden implementation of our business workflows.

## 6. How should the event bus execute handlers?

Mediary supports three relevant strategies.

### A — Sequential

```text
AttemptSubmitted
    ├── Handler A    3 ms
    ├── Handler B    5 ms
    └── Handler C    2 ms

Total               10 ms
```

- Simple execution.
- Predictable resource consumption.
- Default Mediary behavior.
- The first exception stops subsequent handlers.

### B — Concurrent

```text
AttemptSubmitted
    ├── Handler A    3 ms
    ├── Handler B    5 ms
    └── Handler C    2 ms

Total              ~5 ms
```

- Independent handlers can execute concurrently.
- Mediary supports bounded concurrency.
- Errors are collected into an `ExceptionGroup`.
- Requires independent database sessions for concurrent work.

### C — Sequential with failure isolation

```text
AttemptSubmitted
    ├── Handler A    ✓
    ├── Handler B    ✗ → Log and trace
    └── Handler C    ✓
```

Mediary allows custom publication strategies through its `PublishStrategy` interface.

For our use case, this could be implemented in a small infrastructure component.

**I recommend C for optional, post-commit events.**

Consider an assessment that has already been saved successfully. A failed dashboard notification shouldn't cause the student to receive an error claiming their submission failed.

We should capture the subscriber failure through observability and continue processing other subscribers.

Cancellation should still propagate.

## 7. Do we need a dedicated event broker?

We have several architectural levels available.

| | In-process bus | SQLite outbox | External broker |
|---|---|---|---|
| Technology | Mediary | Mediary + SQLite | RabbitMQ, NATS, Redis |
| Additional service | None | None | Usually yes |
| Survives application crash | No | Yes, for persisted events | Configuration-dependent |
| Retry support | Custom | Persistent | Broker-dependent |
| Memory overhead | Minimal | Small | Additional runtime |
| Implementation complexity | Low | Medium | High |
| Groundly suitability | **Excellent** | Future option | Poor currently |

An in-process event bus also fits our explicit `groundly start` model.

The server owns the bus. CLI, MCP and UI requests routed through that server participate in the same event system. Separate processes cannot share an in-memory bus directly.

### Future transactional outbox

If we eventually require guaranteed event delivery, we could introduce a SQLite outbox.

```mermaid
flowchart LR
    C[Command] --> T[Transaction]
    T --> D[(Business data)]
    T --> O[(Outbox table)]
    O --> P[Dispatcher]
    P --> E[Mediary Event Bus]
    E --> H[Subscribers]
```

The business data and pending event would be committed atomically in the same database.

A dispatcher could retry undelivered events after restarting Groundly. Subscribers would need to tolerate duplicate deliveries.

I would defer this until we have a business requirement for durable delivery.

## 8. Domain events and OpenTelemetry

These work particularly well together, while serving different purposes.

| Domain event | OpenTelemetry span |
|---|---|
| `MaterialIndexed` | Indexing duration |
| `AttemptSubmitted` | Grading duration |
| `ExecutionCompleted` | Sandbox resource usage |
| `ExtractionFailed` | OCR exception and stack trace |
| `TopicTreeUpdated` | Database transaction duration |

I would instrument event publication through Mediary behaviors, allowing the future trace inspector to visualize subscriber execution.

```text
SubmitAttempt
├── Validate
├── Grade
├── CommitProgress
└── Publish AttemptSubmitted
    ├── InvalidateDashboard
    ├── RefreshRecommendations
    └── NotifyUI
```

That would make event-driven execution considerably easier to debug, especially as we introduce experimental modules.

I would also keep high-frequency progress updates, model token streams and individual chunk processing outside the domain event bus. They have different throughput and delivery requirements.

---

## My recommendation for Groundly

Adopt **Mediary as our in-process command, query and event bus**.

| Architectural decision | Recommendation |
|---|---|
| Event transport | Mediary |
| Event ownership | Publishing module |
| Public event definitions | Module contracts |
| Event payloads | Immutable, typed dataclasses |
| Publication | After successful commit |
| Default execution | Sequential with failure isolation |
| Mandatory business operations | Explicit orchestration |
| Observability | OTel instrumentation |
| Persistent delivery | Deferred |
| External broker | Unnecessary |

This gives us event-driven extensibility within our modular monolith, without additional runtime infrastructure.

### One remaining design choice

There are three ways we could **produce** these events.

- **A — Handler publication.** The command handler explicitly publishes events after committing.
- **B — Domain event collection.** Domain entities collect events internally, and the application publishes them after the unit of work commits.
- **C — Hybrid.** Domain entities produce meaningful business events, while application handlers produce workflow events such as indexing completion and sandbox execution.

I'm leaning toward **C**, particularly because Groundly combines traditional business entities with computational pipelines that have very different lifecycles.

*I verified Mediary's event publication APIs and failure strategies against the installed package. The proposed event architecture hasn't been implemented or runtime-tested.*

> guaranteed delivery is a non issue for a local app, so lets focus on maximum simplicity and extensibility

Then I'd simplify our approach and go with **A — explicit event publication from application handlers**, using Mediary's existing event bus.

Domain event collection would introduce unnecessary machinery for Groundly at this stage.

## 1. The entire event architecture

```mermaid
flowchart LR
    H[Command handler] --> U[Unit of Work]
    U --> D[(SQLite)]
    H -->|After commit| E[Mediary Event Bus]
    E --> A[Subscriber A]
    E --> B[Subscriber B]
    E --> C[Subscriber C]
```

That's all we need.

- No outbox tables.
- No persistent event queue.
- No background dispatcher.
- No event sourcing.
- No domain event collection infrastructure.
- No additional dependencies.

## 2. Publishing an event

An application handler explicitly announces that an operation succeeded.

```python
@event
@dataclass(frozen=True)
class AttemptSubmitted(Event):
    subject_id: UUID
    attempt_id: int
```

The handler receives Mediary's existing `EventPublisher` interface through Dishka.

```python
@dataclass
class SubmitAttemptHandler:
    assessments: AssessmentService
    events: EventPublisher

    async def handle(self, command: SubmitAttempt) -> int:
        attempt_id = await self.assessments.submit(command)

        await self.events.publish(AttemptSubmitted(command.subject_id, attempt_id))

        return attempt_id
```

The synchronous database operation would execute within its own worker, completing its transaction before publication.

## 3. Extending the system

Suppose we later introduce spaced repetition.

We add a subscriber inside the new module.

```python
@dataclass
class ScheduleReviewHandler:
    scheduler: ReviewScheduler

    async def handle(self, event: AttemptSubmitted) -> None:
        await self.scheduler.refresh(
            event.subject_id,
            event.attempt_id,
        )
```

Register it with Mediary, and the integration is complete.

The assessment module remains untouched.

The same applies to future experimental features.

| Existing event | Future subscriber |
|---|---|
| `MaterialIndexed` | Retrieval evaluation |
| `MaterialIndexed` | Code schematic generation |
| `AttemptSubmitted` | Spaced repetition |
| `AttemptSubmitted` | Adaptive testing |
| `ExecutionCompleted` | Student performance analytics |
| `TopicTreeUpdated` | Learning recommendations |
| `SourceRootChanged` | Index freshness checks |

## 4. Keep event handling predictable

I'd establish just four rules.

1. **Publish after successful completion.** Never announce uncommitted changes.
2. **Publish immutable facts.** Pass identifiers and relevant values, never ORM entities or database sessions.
3. **Isolate subscriber failures.** Log and trace ordinary exceptions, then continue with remaining subscribers.
4. **Keep mandatory operations explicit.** Business correctness must survive a missed event.

Long-running subscribers should schedule work through the existing job infrastructure where available. Awaited event publication otherwise adds directly to command latency.

## 5. Final communication model

| Mechanism | Responsibility |
|---|---|
| Commands | Request a business operation |
| Queries | Retrieve information |
| Events | Announce completed operations |
| Direct interfaces | Required collaboration between components |
| Streaming | Live progress, tokens and execution output |
| OpenTelemetry | Diagnostics and performance |

All hosted within our existing application process.

**The architectural principle I'd retain is explicit orchestration for correctness and events for extensibility.**

This gives us a clean way to introduce future modules without making Groundly a distributed system in miniature.

I'd consider inter-module communication settled with this approach. The next architectural topic worth addressing is **background jobs and long-running operations**, since indexing, OCR, ACP bridges, experimental retrieval evaluation and sandbox execution all share requirements around scheduling, progress, cancellation and memory management.

*No implementation changes made. In-process events can be lost on shutdown, which we're explicitly accepting for optional reactions.*

> lets proceed

<details><summary>1 previous message</summary>

> I’ll trace how Groundly runs, reports and cancels work today, then compare the simplest ways to share that machinery across indexing, ACP and future sandbox runs.
</details>

## Background jobs — scheduling and resource management

Looking back through our [architecture draft](./docs/refactoring-draft.md), we've already settled several important decisions.

| Concern | Decision |
|---|---|
| Job architecture | Shared lifecycle, specialized executors |
| Job history | Persistent SQLite storage |
| Restart behavior | Explicit retry |
| Resource lifetime | Independent Dishka job scopes |
| Progress | Dedicated streams |
| Notifications | In-process Mediary events |

The remaining question is **how Groundly should coordinate computationally expensive operations without becoming a general-purpose job scheduling framework.**

## 1. What we're managing

Our workloads have substantially different characteristics.

| Workload | CPU | Memory | Accelerator | Execution |
|---|---|---|---|---|
| PDF extraction | High | High | Optional | Worker process |
| OCR | High | High | Optional | Worker process |
| Embedding | High | High | Yes | Model runtime |
| AST analysis | Medium | Medium | No | Worker |
| MeMo training | High | Very high | Yes | Dedicated process |
| RAG retrieval | Low–medium | Model-dependent | Optional | Shared runtime |
| ACP execution | Variable | Variable | External | Subprocess |
| Code sandbox | Variable | Bounded | No | Isolated runtime |
| Assessment grading | Low | Low | No | Inline |
| Trace collection | Low | Low | No | Batched writes |

Groundly's current implementation already has two useful foundations.

- [runs.py](./groundly/web/runs.py#L566) manages one active ACP run, up to ten waiting runs, cancellation and streaming.
- [pipeline.py](./groundly/ingestion/pipeline.py#L309) manages extraction workers, streaming embeddings and resource cleanup.

We should preserve their specialized execution logic while extracting common lifecycle management.

## 2. Three scheduling approaches

### A — One global queue

Every background operation executes sequentially.

```text
Running    Index algorithms
Waiting    Generate questions
Waiting    Execute student submission
Waiting    Index databases
Waiting    Run retrieval experiment
```

**Advantages**
- Minimal implementation.
- Predictable resource consumption.
- Straightforward cancellation and cleanup.

**Disadvantages**
- A two-hour experiment could block a two-second programming submission.
- Independent workloads cannot overlap.
- Poor experience when studying during indexing.

This is too restrictive for our future use cases.

### B — Independent execution queues

Each workload category receives its own concurrency limit.

```mermaid
flowchart TD
    J[Job Manager] --> I[Indexing queue]
    J --> A[ACP queue]
    J --> S[Sandbox queue]
    J --> E[Experiment queue]

    I --> IW[1 active]
    A --> AW[1 active]
    S --> SW[1 active]
    E --> EW[1 active]
```

**Advantages**
- Simple implementation.
- Independent module ownership.
- Good responsiveness.
- Easy to extend.

**Disadvantages**
- Indexing and MeMo training could compete for memory.
- Separate queues cannot independently determine overall resource pressure.
- Adding another computational module may increase peak memory unexpectedly.

This would work well today, with some risk as we expand.

### C — Independent queues with shared resource limits

Keep specialized execution queues, but allow expensive operations to acquire a shared execution permit.

```mermaid
flowchart TD
    J[Job Manager]

    J --> I[Indexing]
    J --> A[ACP]
    J --> S[Sandbox]
    J --> E[Experiments]

    I --> H[Heavy workload permit]
    E --> H

    H --> OCR[OCR]
    H --> EMB[Embedding]
    H --> MEM[MeMo training]

    A --> AG[Agent process]
    S --> SB[Isolated execution]
```

Initially, this could be implemented with a single bounded semaphore for memory-intensive background operations.

No dynamic memory estimation, priority algorithms or resource monitoring service.

For example:

| Scenario | Allowed concurrently? |
|---|---|
| Indexing + answering questions | Yes |
| Indexing + browsing materials | Yes |
| Indexing + ACP session | Yes, subject to model availability |
| Indexing + sandbox submission | Yes, within sandbox limits |
| Indexing + another indexing job | No |
| Indexing + MeMo training | No |
| MeMo training + another training run | No |

Interactive retrieval needs separate consideration because it may share an embedding runtime with indexing. We'd preserve model-level synchronization and avoid loading duplicate models.

## 3. What the implementation would look like

I would introduce a small shared jobs package.

```text
groundly/
├── jobs/
│   ├── contracts/
│   │   ├── commands.py
│   │   ├── queries.py
│   │   ├── events.py
│   │   └── models.py
│   ├── application/
│   │   ├── manager.py
│   │   ├── cancellation.py
│   │   └── resources.py
│   └── infrastructure/
│       └── history.py
│
├── indexing/
│   └── application/
│       └── indexing_job.py
├── agents/
│   └── application/
│       └── agent_job.py
├── sandbox/
│   └── application/
│       └── execution_job.py
└── experiments/
    └── application/
        └── experiment_job.py
```

Each module supplies its own executor through a common interface.

```python
class JobExecutor(Protocol):
    async def execute(self, context: JobContext) -> JobResult: ...
```

The shared context provides only what every executor needs.

```python
@dataclass
class JobContext:
    job_id: UUID
    cancellation: CancellationToken
    progress: ProgressReporter
```

The indexing executor still understands extraction, embeddings and per-material rollback. The ACP executor still understands process groups, tool calls and agent streams.

The job manager doesn't need to understand either.

## 4. Cancellation

I'd keep cancellation cooperative and explicit.

| Executor | Cancellation behavior |
|---|---|
| Indexing | Stop at a safe checkpoint, preserve committed materials |
| OCR | Stop or terminate the owned extraction worker safely |
| Embedding | Stop between batches and roll back incomplete material |
| ACP | Request cancellation, then clean up owned processes |
| Sandbox | Terminate isolated execution |
| MeMo | Stop training at a supported checkpoint |
| Import | Respect atomic installation boundaries |

The shared lifecycle remains:

```text
Queued ────────────────→ Cancelled
   │
   ▼
Running ───────────────→ Succeeded
   │  ├────────────────→ Failed
   │  └────────────────→ Interrupted
   ▼
Cancelling ────────────→ Cancelled
```

A cancellation request can still end in success or failure if completion wins the race.

## 5. Integration with all three hosts

```mermaid
flowchart TD
    CLI[CLI] --> CQRS[Mediary]
    MCP[MCP] --> CQRS
    UI[Web UI] --> CQRS

    CQRS --> START[StartIndexing]
    CQRS --> CANCEL[CancelJob]
    CQRS --> STATUS[GetJob]
    CQRS --> LIST[ListJobs]

    START --> JM[Job Manager]
    CANCEL --> JM

    JM --> DB[(jobs.db)]
    STATUS --> DB
    LIST --> DB

    JM --> STREAM[Progress stream]
    JM --> EVENTS[Completion events]
    JM --> EXEC[Specialized executors]
```

| Host | Experience |
|---|---|
| CLI | Terminal progress, Ctrl+C, explicit retry |
| MCP | Job identifier, status queries, authorized cancellation |
| UI | Background activity, progress, history, cancellation |
| Future Tauri | Reuse the same local API |

One important caveat is that an in-process semaphore only coordinates work owned by that process. Independent CLI executions would need either server delegation or a cross-process locking mechanism to respect a machine-wide limit.

## 6. Do we need a job framework?

At this stage, I wouldn't introduce one.

We already have:

- `asyncio.Queue` for waiting work.
- `asyncio.Semaphore` for concurrency limits.
- `asyncio.TaskGroup` for structured asynchronous work.
- Existing subprocess management for specialized workers.
- SQLAlchemy Core for job history.
- Dishka for resource scopes.
- Mediary for commands, queries and notifications.
- OpenTelemetry for instrumentation.

A small job manager coordinating these components should cover our requirements.

---

## My recommendation

**C — independent execution queues with a minimal shared resource limit.**

Start with the following conservative defaults, subject to measurement.

| Resource | Initial concurrency |
|---|---:|
| Memory-intensive background work | 1 |
| ACP runs | 1 |
| Sandbox submissions | 1 |
| Ordinary application queries | Existing request handling |
| Trace writes | Batched |

We can increase individual limits later without redesigning job execution.

I'd avoid implementing dynamic scheduling until actual measurements justify it.

### The next decision

The more consequential question is **where long-running jobs should execute when initiated from the CLI**.

| | A — Always standalone | B — Server preferred | C — Server required |
|---|---|---|---|
| Works without `groundly start` | Yes | Yes | No |
| Shared model when server running | No | Yes | Yes |
| Centralized resource coordination | No | Partial | Yes |
| Implementation complexity | Low | Higher | Lowest execution-path duplication |
| Cross-host job control | Limited | Partial | Full |

Given your earlier preference for explicit startup and minimizing memory usage, I'd lean toward **C for computationally expensive operations**, while retaining standalone administrative CLI commands.

That would give us one owner for expensive models, queues, cancellation and resource limits.

*These are proposed scheduling policies. I haven't measured simultaneous workload memory usage or implemented the job manager. The existing standalone CLI behavior would change under option C.*

> the server should be required

Agreed. **The Groundly server will be required for computational and business operations across all hosts.**

This simplifies our architecture considerably.

## 1. Single execution runtime

```mermaid
flowchart TD
    CLI[CLI] --> API
    MCP[MCP] --> API
    UI[Web UI] --> API
    TAURI[Future Tauri] -.-> API

    subgraph Groundly Server
        API[Application entry points]
        API --> M[Mediary]
        M --> J[Job Manager]
        M --> Q[Query Handlers]
        M --> C[Command Handlers]

        J --> R[Shared Resource Manager]
        R --> E[Specialized Executors]

        E --> ML[Model Runtime]
        E --> OCR[OCR Workers]
        E --> ACP[ACP Bridges]
        E --> SB[Sandbox]

        Q --> DB[(Storage)]
        C --> DB
        E --> DB
    end
```

The server becomes the sole owner of:

- Model loading and eviction.
- Computational resource limits.
- Background job execution.
- Database writes.
- Cancellation and progress.
- Event publication.
- Observability.

Specialized worker processes remain possible under server ownership.

## 2. CLI behavior

```bash
groundly start
```

Explicitly starts the application runtime.

```bash
groundly index algorithms ./lectures
groundly search algorithms "binary trees"
groundly jobs list
groundly jobs cancel 42
```

These become client operations against the running server.

If the server is unavailable:

```text
Groundly server is not running.

Start it with:
    groundly start
```

No automatic startup or fallback execution.

A small set of administrative commands could remain standalone.

| Command | Server required |
|---|---|
| `start` | No |
| `status` | No |
| `--help` | No |
| `--version` | No |
| `doctor` | No, for local diagnostics |
| `index` | Yes |
| `search` | Yes |
| `import` / `export` | Yes |
| `backup` / `restore` | Yes |
| `jobs` | Yes |
| Assessment operations | Yes |

## 3. Architectural simplifications

This decision eliminates several potential sources of complexity.

| Concern | Simplification |
|---|---|
| Model sharing | One server-owned runtime |
| Job scheduling | One central scheduler |
| Resource coordination | In-process limits |
| Cross-process job cancellation | Centralized API |
| Domain events | One in-process event bus |
| Database concurrency | Centralized application ownership |
| Progress reporting | Shared streaming infrastructure |
| Dependency injection | One application composition root |
| Observability | Centralized instrumentation |

It also strengthens the case for our previous decision to use an in-process event bus.

## 4. Job management decision

We can now comfortably adopt **C — independent execution queues with shared resource limits**.

The server owns those limits for every host, eliminating the standalone CLI coordination problem.

## 5. Next architectural decision — host communication

We now need to decide how the CLI, MCP and UI communicate with this server.

### A — REST everywhere applicable

```text
CLI ───────── HTTP ──────┐
UI ────────── HTTP ──────┤
                         ├── Groundly Server
MCP ───────── MCP HTTP ──┘
```

Shared REST endpoints for CLI and UI, native MCP endpoints for agents.

### B — REST + internal RPC

```text
CLI ───────── RPC ───────┐
UI ────────── REST ──────┤
                         ├── Groundly Server
MCP ───────── MCP HTTP ──┘
```

Dedicated typed RPC transport for programmatic clients.

### C — Shared typed application API

```text
CLI ───────── Generated Python client ──┐
UI ────────── Generated TS client ──────┤
                                        ├── FastAPI
MCP ───────── Native MCP adapter ────────┘
                                            │
                                         Mediary
```

One OpenAPI contract for CLI and UI, with MCP retaining its native protocol and invoking the same application operations directly inside the server.

**I'm leaning toward C**, especially given our existing FastAPI and TypeScript infrastructure. It could also simplify the eventual Tauri packaging and web refactoring considerably.

I'd like to explore how C would affect our existing endpoints, generated types, streaming infrastructure and MCP host compatibility before committing to it.

*No implementation changes made. Requiring the server is a deliberate breaking change to the current standalone CLI and MCP execution model.*

> if we were headed towards and http route (possible grpc), maybe future split of the architecture into microservices would be possible, lets brainstorm that

<details><summary>1 previous message</summary>

> I’ll use the brainstorming skill to compare HTTP and gRPC against Groundly’s current host boundaries, then walk through what it would take to move one workload into a separate service.
</details>

Absolutely. Requiring `groundly start` opens up an interesting architectural direction that wasn't as practical when every host executed its own business logic.

We can design Groundly as a **modular monolith with independently extractable modules**, preserving the possibility of microservices without paying their operational costs today.

The interesting question is how far we should prepare for that transition.

# 1. Three possible architectural evolutions

## A — Modular monolith

Our current proposed direction.

```mermaid
flowchart TD
    CLI --> API
    UI --> API
    MCP --> API

    subgraph Groundly Server
        API --> M[Mediary]
        M --> K[Knowledge]
        M --> R[Retrieval]
        M --> A[Assessments]
        M --> O[OCR]
        M --> S[Sandbox]
        M --> AC[ACP]
        M --> OB[Observability]
    end

    K --> DB[(SQLite)]
    R --> DB
    A --> DB
```

Modules communicate through Python interfaces, commands, queries and events.

**Advantages**

- Minimal installation complexity.
- Low memory overhead.
- Straightforward debugging.
- Simple transactions.
- Particularly suitable for a local student application.

**Limitations**

- Python dependency conflicts between experimental implementations.
- Some failures affect the entire application.
- Independent deployment requires additional work.
- Alternative implementation languages require adapters.

## B — Modular monolith with extractable computational services

This is where I see considerable potential for Groundly.

```mermaid
flowchart TD
    CLI --> API
    UI --> API
    MCP --> API

    subgraph Groundly Core
        API --> M[Mediary]
        M --> K[Knowledge]
        M --> R[Retrieval]
        M --> A[Assessments]
        M --> J[Job Manager]
        M --> AC[ACP]
        M --> E[Event Bus]
    end

    J --> OCR[OCR Worker]
    J --> EMB[Embedding Worker]
    J --> MEM[MeMo Worker]
    J --> SB[Sandbox Worker]
    J --> AST[AST Worker]

    K --> DB[(SQLite)]
    R --> DB
    A --> DB
```

The workers could initially be ordinary Python implementations or subprocesses. Individual workers could later become independently deployed services.

For example, Groundly already has the beginnings of this pattern in [extract.py](./groundly/ingestion/extract.py), which manages a warm extraction subprocess, protocol messages, timeouts and worker replacement.

We could formalize this pattern across computational modules.

**Advantages**

- Independent dependency environments.
- Better isolation of memory-intensive workloads.
- Ability to use different programming languages.
- Optional remote GPU execution in the future.
- Same installation experience for students.
- Centralized ownership of business data.

**Disadvantages**

- Worker lifecycle management.
- Serialization overhead.
- Additional communication failure modes.
- More integration testing.

## C — Full microservices

```mermaid
flowchart TD
    CLI --> G[API Gateway]
    UI --> G
    MCP --> G

    G --> K[Knowledge Service]
    G --> R[Retrieval Service]
    G --> A[Assessment Service]
    G --> S[Sandbox Service]
    G --> AG[Agent Service]

    K --> KD[(Knowledge DB)]
    R --> RD[(Index DB)]
    A --> AD[(Progress DB)]
    S --> SD[(Execution DB)]

    K <--> E[Message Broker]
    R <--> E
    A <--> E
    S <--> E
    AG <--> E
```

Each service owns its data, deployment, runtime and API.

This becomes attractive if Groundly eventually evolves into a university-hosted platform serving many students or a distributed research environment.

For our current application, it introduces substantial complexity.

- Distributed consistency.
- Service discovery.
- Authentication between services.
- Network failure handling.
- Independent schema migrations.
- Multiple running processes.
- More complicated offline distribution.
- Distributed tracing and debugging.

It would also reopen several decisions we just settled regarding transactions and event delivery.

---

# 2. HTTP versus gRPC

An important distinction is that **choosing HTTP today does not constrain us to a monolith tomorrow**. gRPC is itself commonly transported over HTTP/2.

We can choose different communication protocols at different architectural boundaries.

| Feature | REST + OpenAPI | gRPC | In-process Python |
|---|---|---|---|
| Browser integration | Excellent | Requires additional tooling | N/A |
| Python client generation | Yes | Yes | Native |
| TypeScript client generation | Yes | Yes | N/A |
| Binary serialization | Optional | Protobuf | Native objects |
| Bidirectional streaming | Additional protocol | Native | Native |
| Debugging | Easy | Requires tooling | Easy |
| Large numerical payloads | Requires care | Good fit | Excellent |
| Independent deployment | Yes | Yes | No |
| Packaging complexity | Low | Moderate | Minimal |
| Cross-language implementations | Yes | Yes | Limited |

gRPC supports unary, client-streaming, server-streaming and bidirectional operations. Browser integration through gRPC-Web has additional constraints and typically requires a compatible proxy. [gRPC core concepts](https://grpc.io/docs/what-is-grpc/core-concepts/) · [gRPC-Web](https://github.com/grpc/grpc-web)

### Where I'd use each protocol

| Communication | Preferred transport |
|---|---|
| Web UI → Groundly | REST + SSE |
| CLI → Groundly | REST + SSE |
| Tauri → Groundly | REST + SSE |
| MCP host → Groundly | MCP Streamable HTTP |
| Internal business modules | Mediary / Python interfaces |
| Groundly → local OCR worker | Existing subprocess protocol |
| Groundly → future remote OCR | gRPC candidate |
| Groundly → embedding service | gRPC candidate |
| Groundly → sandbox runtime | Dedicated execution protocol |
| Groundly → external observability collector | OTLP |

We already have an excellent starting point for HTTP clients.

- [openapi.py](./groundly/web/openapi.py) exports the FastAPI contract.
- [client.ts](./web/src/lib/api/client.ts) uses `openapi-fetch`.
- The frontend generates TypeScript definitions through `openapi-typescript`.
- [sse.ts](./web/src/lib/api/sse.ts) provides streaming infrastructure.

I'd retain these investments.

# 3. Which Groundly modules make good microservice candidates?

This is where our specific use case becomes interesting.

| Module | Extraction potential | Reason |
|---|---|---|
| OCR | **Very high** | Heavy dependencies, multiple engines |
| Embeddings | **Very high** | Model sharing, GPU execution |
| MeMo | **Very high** | Specialized training environment |
| Code sandbox | **Very high** | Execution isolation and language runtimes |
| AST analysis | High | Alternative implementations and languages |
| Reranking | High | Independent model lifecycle |
| Experimental evaluation | High | Independent computational workloads |
| Observability | High | Existing standard protocols |
| ACP bridges | Medium | Host-specific dependencies |
| Retrieval orchestration | Medium | Closely coupled to knowledge representations |
| Knowledge management | Low | Strong transactional relationships |
| Assessments | Low | Simple relational business logic |
| Student progress | Low | Local, private data |
| Subject registry | Very low | Core application responsibility |

There is a clear pattern here.

**Our computational capabilities benefit most from extraction. Our business modules benefit most from remaining together.**

# 4. Designing an extractable module today

Let's take OCR as an example.

The application depends on a capability interface.

```python
class DocumentExtractor(Protocol):
    def extract(
        self,
        request: ExtractionRequest,
    ) -> AsyncIterator[ExtractionEvent]: ...
```

We could eventually have several implementations.

```text
extraction/
├── contracts/
│   ├── requests.py
│   ├── results.py
│   └── events.py
├── application/
│   └── ports/
│       └── extractor.py
└── infrastructure/
    ├── docling/
    │   └── extractor.py
    ├── tesseract/
    │   └── extractor.py
    ├── subprocess/
    │   └── extractor.py
    └── grpc/
        └── extractor.py
```

Dishka determines which implementation satisfies the interface.

```mermaid
flowchart TD
    I[Indexing Pipeline] --> P[DocumentExtractor]

    P --> L[Local implementation]
    P --> W[Subprocess adapter]
    P --> G[gRPC adapter]

    G --> R[Remote extraction service]
```

The indexing pipeline doesn't need to know where extraction executes.

However, we'd need to design the interface carefully. An interface accepting only a local `Path` would make remote extraction difficult. A remote adapter needs a way to transfer content or resolve an explicitly authorized artifact reference.

That is exactly the kind of architectural decision worth making now.

# 5. A particularly interesting use case — student environments

Imagine a student with a laptop that has limited available memory.

Today:

```text
Student laptop
├── Groundly Core
├── SQLite
├── OCR
├── Embedding model
├── Reranker
└── MeMo
```

A future optional configuration could look like this:

```mermaid
flowchart LR
    subgraph Student Laptop
        UI[Groundly UI]
        CORE[Groundly Core]
        DB[(Local knowledge and progress)]
        UI --> CORE
        CORE --> DB
    end

    subgraph Optional Compute Server
        OCR[OCR]
        EMB[Embeddings]
        MEM[MeMo]
        RR[Reranker]
    end

    CORE --> OCR
    CORE --> EMB
    CORE --> MEM
    CORE --> RR
```

A university could provide shared computational resources while students retain their own Groundly installation, knowledge bases and progress.

Remote computation would require explicit opt-in, authenticated communication and clear privacy controls because course content would leave the student's device.

This could also become particularly useful for your thesis experiments, where you may want to compare computationally expensive alternatives without repeatedly changing the core application.

# 6. How much should we prepare now?

I'd adopt the following architectural constraints from the beginning.

| Rule | Purpose |
|---|---|
| Every business module has explicit contracts | Enables independent evolution |
| No ORM entities across module boundaries | Avoids persistence coupling |
| No importing another module's infrastructure | Preserves implementation independence |
| Coarse-grained capability interfaces | Avoids excessive future network calls |
| Explicit cancellation and timeouts | Supports external execution |
| Stable identifiers across modules | Enables independent storage |
| Serializable external capability contracts | Simplifies future transport adapters |
| Module-owned persistence | Allows eventual data separation |
| Structured errors | Allows mapping across transports |

And explicitly defer:

- Internal HTTP calls between ordinary business modules.
- Universal Protobuf definitions.
- Service discovery.
- Message brokers.
- Kubernetes.
- Distributed transactions.
- Separate database servers.
- Independent deployments for every module.

We would introduce those only when a specific extraction requires them.

# 7. A potential evolution roadmap

| Stage | Architecture | Trigger |
|---|---|---|
| **1 — Current refactor** | Modular monolith, required server | Maintainability |
| **2 — Isolated workers** | Specialized subprocesses | Dependency and memory isolation |
| **3 — Optional services** | Replaceable local or gRPC adapters | Remote computation or independent runtimes |
| **4 — Distributed platform** | Independently deployed services | University hosting or multi-user requirements |

Each stage should remain a viable final product. There's no obligation to reach stage four.

---

# My recommendation

**B — modular monolith with extractable computational services.**

I would retain a single application, a single startup command, a single primary installation and a single composition root.

We design the interfaces so that a computational module can move from an ordinary Python implementation to a subprocess and eventually to a remote gRPC service without changing its consumers.

This is effectively a ports-and-adapters architecture with selective process isolation.

## The next decision

There are three levels of preparation we could adopt for these future services.

| | A — Python contracts | B — Transport-neutral contracts | C — Protobuf-first contracts |
|---|---|---|---|
| Domain interfaces | Python Protocols | Python Protocols | Generated interfaces/adapters |
| DTOs | Dataclasses | Explicit serializable models | Protobuf messages |
| Remote extraction effort | Higher | Moderate | Lower |
| Development friction | Minimal | Low | Higher |
| Code generation | None | Optional | Required |
| Current maintainability | Excellent | Excellent | Moderate |

**I'd lean toward B**, using transport-neutral contracts for computational capabilities, while keeping ordinary domain logic in pure Python.

However, given your interest in gRPC and future microservices, I think it's worth exploring **Protobuf-first versus Pydantic-first versus plain dataclass contracts**, particularly how each would affect our existing FastAPI, Mediary, Dishka, Pyrefly and TypeScript stack.

*This is an architectural proposal. No services or transport dependencies have been introduced, and the relative performance of HTTP, gRPC and local subprocess communication has not been benchmarked.*

> lets explore simpler http microservices (or standalone workers). that way we could keep a logic core of our server while delegating work via the event bus (or dedicated rabbitmq) to edge services (sandbox, ocr, RAG)

<details><summary>1 previous message</summary>

> I’ll compare server-managed workers, standalone HTTP services and RabbitMQ using OCR, RAG and sandbox jobs. I’ll focus on who owns the work, what crosses the boundary and how much setup a student would need.
</details>

I think this is a particularly promising direction for Groundly. We could retain a **lightweight application core surrounded by interchangeable computational workers**, with students installing or enabling the capabilities they need.

This would also address something that has been present throughout our architecture discussion — the increasing number of heavyweight dependencies required by OCR engines, embedding models, MeMo, code analysis and sandbox runtimes.

The core could remain relatively small even as Groundly's capabilities grow.

# 1. Proposed architecture

```mermaid
flowchart TB
    CLI[CLI] --> API
    UI[Web UI] --> API
    MCP[MCP] --> API

    subgraph Core["Groundly Core"]
        API[API Adapters]
        API --> M[Mediary]
        M --> B[Business Modules]
        M --> J[Job Manager]
        B --> DB[(SQLite)]
        J --> W[Worker Dispatcher]
        B --> E[Event Bus]
        J --> E
    end

    W --> OCR[OCR Worker]
    W --> RAG[RAG Worker]
    W --> MEM[MeMo Worker]
    W --> AST[AST Worker]
    W --> SB[Sandbox Worker]

    E --> OBS[Observability]
    E --> N[UI Notifications]
```

The core owns application state, business decisions and orchestration. Workers provide computational capabilities.

## Groundly Core

| Responsibility | Ownership |
|---|---|
| REST API and MCP | Core |
| Subject management | Core |
| Source linking and directory rules | Core |
| Knowledge representation registry | Core |
| Question verification | Core |
| Assessment grading | Core |
| Student progress | Core |
| Job scheduling | Core |
| Storage and transactions | Core initially |
| Worker selection | Core |
| Activity and observability | Core |

## Computational workers

| Worker | Responsibility |
|---|---|
| OCR | Extract structured document content |
| Embedding | Generate dense and sparse representations |
| Reranking | Score query-document pairs |
| MeMo | Train and query experimental memory representations |
| AST | Analyze source code and produce graph representations |
| Sandbox | Execute student submissions in an isolated runtime |
| Evaluation | Run experimental comparisons |

Workers could have completely independent dependencies, Python versions and implementation languages.

---

# 2. Three ways to communicate with workers

## A — Direct HTTP services

Every computational worker exposes a small HTTP API.

```mermaid
flowchart LR
    C[Groundly Core]

    C -->|HTTP| O[OCR Service]
    C -->|HTTP| R[RAG Service]
    C -->|HTTP| S[Sandbox Service]
    C -->|HTTP| M[MeMo Service]
```

For illustration, the OCR service might expose these endpoints.

```http
GET    /health
GET    /capabilities
POST   /extractions
GET    /extractions/{id}
DELETE /extractions/{id}
```

The embedding service could be simpler.

```http
GET  /health
GET  /capabilities
POST /embed
POST /rerank
```

The sandbox could expose:

```http
POST   /executions
GET    /executions/{id}
DELETE /executions/{id}
GET    /executions/{id}/events
```

Long-running operations return an execution identifier. Short operations return their result directly.

### Advantages

- Easy to implement with our existing FastAPI stack.
- OpenAPI contracts and generated clients.
- Independent testing.
- Straightforward debugging.
- Language-independent.
- Naturally supports remote execution.
- No message broker required.

### Disadvantages

- Additional listening endpoints and access controls.
- Worker startup and shutdown coordination.
- Request timeouts and cancellation semantics.
- Potential serialization overhead.
- Workers could duplicate some job-management responsibilities.

The last point is particularly important. I'd keep the core as the authoritative owner of job history and scheduling.

Workers only need to track their active executions.

---

## B — Standalone workers communicating over pipes

Workers are executable programs managed by the Groundly server.

```mermaid
flowchart LR
    C[Groundly Core]

    C <-->|stdin / stdout| O[OCR Process]
    C <-->|stdin / stdout| R[Embedding Process]
    C <-->|stdin / stdout| A[AST Process]
    C <-->|stdin / stdout| M[MeMo Process]
```

This is already close to how Groundly's [extraction worker](./groundly/ingestion/extract.py) operates.

The server launches a worker when needed and communicates through a structured protocol.

```json
{
  "id": "job-42",
  "operation": "extract",
  "input": {
    "document": "artifact-17",
    "language": "eng"
  }
}
```

The worker streams responses.

```json
{"id":"job-42","type":"progress","page":1}
{"id":"job-42","type":"progress","page":2}
{"id":"job-42","type":"completed","pages":2}
```

### Advantages

- No extra network ports.
- No separate server installation.
- Straightforward process ownership.
- Independent Python environments.
- Workers can be terminated to reclaim memory.
- Good fit for eventual desktop packaging.
- Works entirely offline.

### Disadvantages

- Requires protocol framing and validation.
- More manual lifecycle management.
- Harder to share a worker across machines.
- Remote execution requires another transport adapter.

For a local-first student application, this remains a very strong option.

---

## C — Message broker with RabbitMQ

The core submits computational tasks to queues. Workers consume them and communicate results back.

```mermaid
flowchart TD
    C[Groundly Core] --> Q

    subgraph RabbitMQ
        Q[Task Exchange]
        Q --> OQ[OCR Queue]
        Q --> RQ[RAG Queue]
        Q --> SQ[Sandbox Queue]
        Q --> MQ[MeMo Queue]
        RES[Results Queue]
    end

    OQ --> O[OCR Worker]
    RQ --> R[RAG Worker]
    SQ --> S[Sandbox Worker]
    MQ --> M[MeMo Worker]

    O --> RES
    R --> RES
    S --> RES
    M --> RES

    RES --> C
```

RabbitMQ supports work queues, consumer acknowledgements, workload distribution and request-response patterns. [RabbitMQ work queues](https://www.rabbitmq.com/tutorials/tutorial-two-python)

### Advantages

- Workers can join and leave independently.
- Natural distribution of tasks across multiple machines.
- Queue-based backpressure.
- Consumer availability management.
- Potential horizontal scaling.
- Independent consumers written in different languages.

### Disadvantages

- Another runtime dependency for students.
- Additional installation and configuration.
- Broker memory consumption.
- Message serialization.
- Result correlation.
- More complicated cancellation.
- Duplicate execution handling.
- More difficult debugging.

Interestingly, even if we disregard guaranteed delivery, RabbitMQ still offers useful scheduling and distribution capabilities.

However, we'd be introducing a broker primarily to manage work that our proposed job manager already coordinates.

---

# 3. Event bus versus work queue

I would make a deliberate distinction between these two.

| | Event bus | Work queue |
|---|---|---|
| Meaning | Something happened | Something needs executing |
| Consumers | Zero or more | One executor per task attempt |
| Result required | Usually no | Usually yes |
| Example | `MaterialIndexed` | `ExtractDocument` |
| Failure | Often tolerable | Must reach job manager |
| Groundly implementation | Mediary | Worker dispatcher |

Consider indexing a PDF.

We need extraction to complete before chunking. We need embeddings before storing the representation.

That makes extraction and embedding required operations with explicit results.

```mermaid
sequenceDiagram
    participant H as Host
    participant C as Core
    participant O as OCR Worker
    participant R as Embedding Worker
    participant D as Database
    participant E as Event Bus

    H->>C: IndexMaterial
    C->>O: ExtractDocument
    O-->>C: Extracted content
    C->>C: Chunk content
    C->>R: EmbedChunks
    R-->>C: Embeddings
    C->>D: Persist representation
    D-->>C: Commit
    C->>E: MaterialIndexed
    C-->>H: Completed
```

The same Mediary infrastructure could still initiate these operations through commands. A dedicated adapter would handle communication with the external worker.

This preserves explicit business flow and keeps the event bus simple.

# 4. A fourth option — HTTP workers pulling jobs

There is another approach worth considering before introducing RabbitMQ.

What if **Groundly itself exposed a small worker API**, and computational workers connected to it?

```mermaid
flowchart TB
    subgraph Core["Groundly Server"]
        J[Job Manager]
        Q[In-memory work queues]
        W[Worker API]
        J --> Q
        Q --> W
    end

    O[OCR Worker] -->|Request work| W
    R[RAG Worker] -->|Request work| W
    S[Sandbox Worker] -->|Request work| W
    M[MeMo Worker] -->|Request work| W

    O -->|Submit result| W
    R -->|Submit result| W
    S -->|Submit result| W
    M -->|Submit result| W
```

A worker registers its capabilities and requests work using HTTP long polling or a persistent connection.

Illustrative endpoints:

```http
POST /internal/workers/register
POST /internal/workers/{id}/claim
POST /internal/tasks/{id}/progress
POST /internal/tasks/{id}/complete
POST /internal/tasks/{id}/fail
```

A worker might announce:

```json
{
  "name": "groundly-docling",
  "version": "1.0",
  "capabilities": [
    "extract.pdf",
    "extract.image",
    "ocr"
  ],
  "concurrency": 1
}
```

This has some appealing properties.

- A single server listening endpoint.
- No independently exposed worker APIs.
- No RabbitMQ installation.
- Centralized scheduling.
- Workers could eventually run on other machines.
- Students could install additional computational capabilities independently.

The difficulty is that we'd gradually find ourselves implementing parts of a message broker.

We would need to manage:

- Worker registration.
- Heartbeats.
- Task claims.
- Lost workers.
- Cancellation.
- Result correlation.
- Stale results.
- Execution ownership.

Even without delivery guarantees, the core must detect a worker disappearing and settle its job correctly.

I wouldn't start here unless independently connecting workers become an explicit requirement.

---

# 5. Should RAG become a separate service?

This deserves special attention because RAG differs considerably from OCR and sandbox execution.

Our current [VectorRetriever](./groundly/retrieval/vector.py) combines several responsibilities.

```text
Query
  ↓
Generate query embeddings
  ↓
Dense search
Sparse search
BM25 search
  ↓
RRF / alternative fusion
  ↓
Resolve citation targets
  ↓
Reranking
  ↓
Grounded results
```

There are three possible boundaries.

### A — Extract model inference only

```mermaid
flowchart LR
    subgraph Core
        Q[Query]
        DB[(SQLite)]
        F[Fusion]
        C[Citations]
    end

    subgraph Worker
        E[Embedding]
        R[Reranking]
    end

    Q --> E
    E --> DB
    DB --> F
    F --> R
    R --> C
```

The core retains search strategies, SQLite access, citation handling and grounding.

This minimizes disruption to our current architecture.

### B — Extract the entire retrieval implementation

```text
Groundly Core
    │
    ├── SearchRequest
    │
    ▼
RAG Service
    ├── Embeddings
    ├── Vector storage
    ├── Sparse storage
    ├── Fusion
    ├── Reranking
    └── Search results
```

Each retrieval implementation could own its derived indexes.

This is particularly interesting for our experimental direction.

### C — Independent knowledge representation workers

```mermaid
flowchart TD
    C[Groundly Core] --> K[Knowledge Interface]

    K --> R[Classic RAG]
    K --> M[MeMo]
    K --> A[AST / Graph]
    K --> F[Future representations]

    R --> RD[(RAG Index)]
    M --> MD[(Memory Model)]
    A --> AD[(Code Graph)]
```

Each representation exposes lifecycle operations appropriate to its capabilities.

| Operation | RAG | MeMo | AST |
|---|:---:|:---:|:---:|
| Build | ✅ | ✅ | ✅ |
| Update | ✅ | Implementation-dependent | ✅ |
| Retrieve evidence | ✅ | Implementation-dependent | ✅ |
| Semantic search | ✅ | Implementation-dependent | Optional |
| Graph traversal | — | — | ✅ |
| Generate representation-specific results | ✅ | ✅ | ✅ |
| Delete representation | ✅ | ✅ | ✅ |

The core retains authoritative source identity, citation validation, verification and the distinction between grounded evidence and experimental outputs.

Given your research goals, **C is probably the most interesting long-term boundary**, but we could begin with A and evolve toward C when implementing alternative representations.

---

# 6. Worker packaging

This architecture could also simplify Groundly's distribution.

Imagine the following conceptual packages.

```text
groundly
groundly-worker-docling
groundly-worker-tesseract
groundly-worker-bge
groundly-worker-memo
groundly-worker-codegraph
groundly-worker-sandbox
```

A possible future installation experience:

```bash
groundly workers install docling
groundly workers install bge
groundly workers install memo

groundly start
```

Each worker could have its own isolated environment.

```text
~/.groundly/
├── config.toml
├── registry.db
├── jobs.db
├── traces.db
├── subjects/
├── models/
└── workers/
    ├── docling/
    │   ├── environment/
    │   └── manifest.toml
    ├── bge/
    │   ├── environment/
    │   └── manifest.toml
    └── memo/
        ├── environment/
        └── manifest.toml
```

This is especially appealing for an eventual minimal Tauri distribution.

The student could install the lightweight application and add capabilities when needed. A standard installation could still bundle the default RAG and document extraction capabilities.

The sandbox would additionally require a genuine execution isolation mechanism. A Python environment or an HTTP process boundary alone cannot safely isolate arbitrary student code.

# 7. Memory management

Worker isolation could become a significant advantage for Groundly.

```text
groundly start
    ├── Start core
    ├── Initialize SQLite
    ├── Initialize APIs
    └── Wait for requests

First indexing request
    ├── Start OCR worker
    ├── Start embedding worker
    ├── Process documents
    └── Release idle OCR worker

First search
    └── Reuse embedding worker

Extended inactivity
    └── Stop idle model workers
```

Terminating a dedicated worker also provides a straightforward way to reclaim its process memory, subject to operating-system cleanup.

We could eventually configure worker lifetimes.

| Policy | Example |
|---|---|
| Per operation | Sandbox |
| Per job | OCR |
| Idle timeout | Embedding and reranking |
| Explicit session | MeMo |
| Application lifetime | Lightweight core services |

This aligns well with your preference for explicit startup and controlled memory consumption.

---

# 8. Overall comparison

| Criterion | HTTP services | Subprocess workers | RabbitMQ | HTTP pull workers |
|---|---|---|---|---|
| Installation simplicity | Good | Excellent | Low | Good |
| Local memory overhead | Low–medium | Low | Higher | Low–medium |
| Independent environments | ✅ | ✅ | ✅ | ✅ |
| Independent deployment | ✅ | Limited | ✅ | ✅ |
| Remote execution | ✅ | Requires adapter | ✅ | ✅ |
| Central cancellation | Moderate | Excellent | Complex | Moderate |
| Streaming | Good | Good | Additional design | Additional design |
| Horizontal scaling | Moderate | Limited | Excellent | Good |
| Operational simplicity | Good | Excellent | Low | Moderate |
| Tauri compatibility | Good | Excellent | Poor | Good |
| Implementation complexity | Moderate | Low–moderate | High | Moderate–high |

# 9. My recommendation

I would seriously consider **a lightweight core with managed computational workers and replaceable transport adapters**.

```text
Application
    ↓
Capability interface
    ↓
 ┌──────────────┬──────────────┬──────────────┐
 │ In-process   │ Subprocess   │ HTTP         │
 │ adapter      │ adapter      │ adapter      │
 └──────────────┴──────────────┴──────────────┘
```

- Mediary handles application orchestration and domain events.
- Dishka selects the appropriate implementation.
- The job manager controls execution and resource limits.
- Workers own computational dependencies.
- The core owns business consistency.
- RabbitMQ remains an option if we eventually need distributed worker pools.

We wouldn't need to implement every transport for every capability.

## The decision I'd make next

There are three particularly viable directions.

**A — Subprocess-first**

Every heavyweight worker is a separately executable program. HTTP becomes an optional future adapter.

**B — HTTP-first**

Every heavyweight worker is a small standalone HTTP service. Groundly launches and manages local instances automatically. The same service can eventually run remotely.

**C — Capability-specific transport**

OCR uses subprocesses, embedding uses a shared model worker, sandbox uses an isolated execution service, and remote experimental representations use HTTP. Everything shares application-level interfaces.

I'm particularly interested in **B** given your interest in future microservices. A uniform HTTP worker contract could simplify independent development, testing, dependency isolation and experimentation considerably, while retaining one-command startup.

C offers more flexibility, but potentially more infrastructure to maintain.

*This remains an architectural exploration. The worker packages, APIs and installation commands are illustrative. No new dependencies or services have been introduced, and transport overhead has not been measured.*

> lets see how C differs from B

The fundamental difference between **B — HTTP-first** and **C — capability-specific transport** is where we enforce uniformity.

- **B** standardizes how computational workers communicate.
- **C** standardizes what computational workers provide, allowing different communication mechanisms.

Both support a lightweight core, independent dependencies, future microservices and a single `groundly start` command.

Let's examine how each would actually affect Groundly.

# 1. Architecture comparison

## B — HTTP-first

Every computational worker is an independently executable HTTP service.

```mermaid
flowchart TD
    subgraph Core["Groundly Core"]
        M[Mediary] --> J[Job Manager]
        J --> C[HTTP Worker Client]
        W[Worker Supervisor]
    end

    C -->|HTTP| OCR[OCR Service]
    C -->|HTTP| RAG[RAG Service]
    C -->|HTTP| MEM[MeMo Service]
    C -->|HTTP| AST[AST Service]
    C -->|HTTP| SB[Sandbox Service]

    W -.-> OCR
    W -.-> RAG
    W -.-> MEM
    W -.-> AST
    W -.-> SB
```

Every worker follows a common operational contract.

```http
GET    /health
GET    /capabilities
POST   /executions
GET    /executions/{id}
DELETE /executions/{id}
GET    /executions/{id}/events
```

Individual workers additionally expose capability-specific operations.

Groundly handles startup, discovery, health checks and shutdown.

### The appeal

We build the HTTP communication infrastructure once. Every subsequent worker benefits from it.

A student developing an alternative OCR engine or MeMo implementation could build a standalone FastAPI application, implement the contract and register it with Groundly.

## C — Capability-specific transport

Each capability exposes a Python interface within the core, backed by an appropriate adapter.

```mermaid
flowchart TD
    subgraph Core["Groundly Core"]
        M[Mediary] --> J[Job Manager]
        J --> O[DocumentExtractor]
        J --> R[EmbeddingProvider]
        J --> K[KnowledgeProvider]
        J --> A[CodeAnalyzer]
        J --> S[CodeExecutor]
    end

    O -->|Subprocess| OCR[OCR Worker]
    R -->|Local calls| EMB[Embedding Runtime]
    K -->|HTTP| MEM[MeMo Service]
    A -->|Subprocess| AST[AST Worker]
    S -->|HTTP| SB[Sandbox Service]
```

The application doesn't know which transport is used.

### The appeal

We can optimize each workload independently and preserve existing implementations where they already work well.

---

# 2. What the codebase would look like

## B — HTTP-first

```text
groundly/
├── application/
├── modules/
│   ├── indexing/
│   ├── retrieval/
│   └── assessments/
├── infrastructure/
│   └── workers/
│       ├── http_client.py
│       ├── supervisor.py
│       ├── registry.py
│       ├── health.py
│       └── streaming.py
└── bootstrap/

workers/
├── docling/
│   ├── pyproject.toml
│   ├── api.py
│   └── extractor.py
├── bge/
│   ├── pyproject.toml
│   ├── api.py
│   └── embedder.py
├── memo/
├── codegraph/
└── sandbox/

contracts/
├── worker/
├── extraction/
├── embeddings/
└── execution/
```

One transport infrastructure, multiple independently packaged services.

## C — Capability-specific

```text
groundly/
├── modules/
│   ├── indexing/
│   │   ├── application/
│   │   │   └── ports/
│   │   │       └── extractor.py
│   │   └── infrastructure/
│   │       ├── docling_process.py
│   │       └── remote_extractor.py
│   ├── retrieval/
│   │   ├── application/
│   │   │   └── ports/
│   │   │       └── embedder.py
│   │   └── infrastructure/
│   │       ├── local_bge.py
│   │       └── remote_embedder.py
│   └── sandbox/
│       └── infrastructure/
│           └── http_executor.py
├── infrastructure/
│   ├── processes/
│   └── http/
└── bootstrap/

workers/
├── docling/
├── memo/
└── sandbox/
```

Shared technical infrastructure exists for each supported transport. Modules select the adapters they require.

| Maintenance concern | B | C |
|---|---|---|
| Communication protocols | One | Multiple |
| HTTP infrastructure | Universal | Selective |
| Process supervision | Required | Required for managed processes |
| Worker API boilerplate | Every worker | HTTP workers only |
| Adapter implementations | One per remote capability | One per supported capability/transport combination |
| Existing implementation reuse | Lower | Higher |
| Independent deployment | Uniform | Depends on adapter |
| Protocol testing | Centralized | Per transport |

# 3. Concrete example — OCR

Groundly already uses a warm subprocess for document extraction.

### B implementation

```text
Groundly
    │
    ├── Launch Docling HTTP server
    ├── Wait for health check
    ├── POST /extractions
    ├── Receive progress through SSE
    ├── Receive extracted content
    └── Shut down idle service
```

Possible contract:

```python
class ExtractionRequest(BaseModel):
    document_id: UUID
    language: str
    enable_ocr: bool
```

An alternative OCR engine could implement the exact same API.

```text
Extraction API
    ├── Docling
    ├── Tesseract
    ├── PaddleOCR
    └── Future experimental OCR
```

We get excellent independent development and deployment capabilities.

### C implementation

We preserve the existing subprocess architecture in [extract.py](./groundly/ingestion/extract.py), extracting its interface.

```python
class DocumentExtractor(Protocol):
    def extract(
        self,
        request: ExtractionRequest,
    ) -> AsyncIterator[ExtractionEvent]: ...
```

Implementations could include:

```text
DocumentExtractor
    ├── DoclingProcessExtractor
    ├── TesseractProcessExtractor
    ├── PaddleHttpExtractor
    └── RemoteHttpExtractor
```

The application sees the same contract.

### Verdict for OCR

**C initially wins on implementation effort. B wins on uniformity across independently developed OCR engines.**

Our existing extraction worker already handles timeouts, worker crashes, bounded responses and process cleanup. B would require us to reproduce those guarantees around HTTP.

# 4. Concrete example — embeddings and RAG

This is where transport choices become particularly relevant.

Groundly uses 1,024-dimensional embeddings.

| Number of embeddings | Raw float32 payload |
|---|---:|
| 1 | 4 KiB |
| 32 | 128 KiB |
| 128 | 512 KiB |
| 1,000 | 3.91 MiB |
| 10,000 | 39.06 MiB |
| 100,000 | 390.63 MiB |

These figures exclude sparse representations, input text and protocol overhead.

## B — HTTP embedding service

```mermaid
sequenceDiagram
    participant C as Core
    participant E as Embedding Service
    participant D as SQLite

    loop Batch of 128 chunks
        C->>E: POST /embed
        E->>E: Model inference
        E-->>C: Dense and sparse embeddings
        C->>D: Persist batch
    end
```

We would want binary float32 payloads and bounded batches. Encoding every embedding as a JSON list would create unnecessary serialization and allocation overhead.

Possible formats include raw binary buffers with metadata, MessagePack, Protobuf or Apache Arrow IPC.

HTTP supports binary responses, so this is entirely feasible.

## C — Local embedding implementation

```mermaid
sequenceDiagram
    participant C as Core
    participant E as Local embedding runtime
    participant D as SQLite

    loop Batch of 128 chunks
        C->>E: encode(batch)
        E-->>C: NumPy arrays
        C->>D: Persist batch
    end
```

No network serialization is needed. A dedicated subprocess could also exchange binary data through IPC if memory isolation becomes necessary.

However, keeping the model in-process complicates dependency isolation and reliable memory reclamation.

### An interesting alternative for B

We could move the **entire RAG representation** behind the HTTP boundary.

```mermaid
flowchart LR
    subgraph Core
        K[Knowledge Management]
        V[Verification]
        S[Source Registry]
    end

    subgraph RAG["RAG Service"]
        E[Embedding]
        D[(Derived Index)]
        R[Retrieval]
        F[Fusion]
        RR[Reranking]

        E --> D
        D --> R
        R --> F
        F --> RR
    end

    K -->|Index source| E
    K -->|Search query| R
    RR -->|Cited evidence| V
```

The vectors never need to cross the HTTP boundary.

The core sends source content or authorized references and receives indexed status or retrieval results.

This aligns well with your earlier requirement for interchangeable knowledge representations.

```text
Knowledge representation API
    ├── Classic RAG
    ├── MeMo
    ├── AST graph
    └── Future experimental representation
```

The trade-off is that each representation now owns its derived storage and lifecycle. We would need explicit contracts for source removal, staleness, provenance and index rebuilding.

### Verdict for RAG

- **C** is attractive for extracting individual computational capabilities.
- **B** becomes particularly attractive when extracting complete knowledge representations.

The placement of the service boundary could have a greater performance impact than the choice of protocol.

# 5. Concrete example — code sandbox

Here I would favor an independently executable service under either design.

```mermaid
flowchart LR
    C[Groundly Core] -->|Execution request| S[Sandbox Service]
    S --> I[Isolated Runtime]
    I --> P[Python]
    I --> J[Java]
    I --> CPP[C++]
    S -->|Verdicts and metrics| C
```

The sandbox needs to manage:

- Language-specific environments.
- Compilation and execution.
- Resource limits.
- Test case evaluation.
- Execution cancellation.
- Isolation of student submissions.

An HTTP interface is appropriate here because the requests and results are relatively coarse-grained.

```python
class ExecutionRequest(BaseModel):
    language: str
    source: str
    test_suite_id: UUID
```

```python
class ExecutionResult(BaseModel):
    verdict: Verdict
    duration_ms: int
    peak_memory_bytes: int
    cases: list[TestResult]
```

The sandbox service should independently enforce execution isolation. An HTTP boundary provides architectural separation but cannot provide that security guarantee alone.

### Verdict for sandbox

**B and C converge on the same implementation.**

# 6. How they affect student installation

## B — HTTP-first

```text
groundly start
    ├── Start Groundly Core
    ├── Register available worker definitions
    └── Wait for requests

First indexing request
    ├── Launch OCR HTTP service
    ├── Launch RAG HTTP service
    ├── Perform indexing
    └── Stop idle OCR service
```

A possible configuration:

```toml
[workers.ocr]
provider = "docling"
mode = "managed"
idle_timeout = 60

[workers.rag]
provider = "bge"
mode = "managed"
idle_timeout = 300

[workers.memo]
provider = "memo"
mode = "remote"
endpoint = "https://compute.example.edu"
```

Every worker is conceptually replaceable with a remote endpoint.

## C — Capability-specific

```toml
[extraction]
provider = "docling"
transport = "subprocess"

[retrieval]
provider = "bge"
transport = "local"

[memo]
provider = "memo"
transport = "http"
endpoint = "https://compute.example.edu"
```

Students could see an identical settings interface under either design. Transport selection could be an advanced configuration that normally defaults to the provider's recommended implementation.

Neither approach requires students to manually start multiple services.

# 7. Adding a new experimental implementation

Suppose another student wants to implement a graph-based retrieval system for their thesis.

## B — HTTP-first

They would:

1. Download the worker API specification.
2. Create an independent project.
3. Implement the supported endpoints.
4. Run Groundly's contract tests.
5. Register the service endpoint.
6. Select the new representation in Groundly.

They could use Python, Rust, Java or another language.

Groundly could support this implementation without modifying its core, provided the existing capability contract covers its needs.

## C — Capability-specific

They would:

1. Implement the capability interface or an existing worker protocol.
2. Package the implementation.
3. Register the provider.
4. Implement a new adapter if an existing transport does not fit.
5. Run the corresponding contract tests.

This is equally extensible when the existing protocol is sufficient. It introduces more choices for external developers.

### This is an important distinction for your project

If you envision Groundly eventually becoming a **platform for students to experiment with alternative knowledge systems**, the uniform HTTP contract becomes significantly more valuable.

It gives contributors an independent development boundary, even when they have limited familiarity with Groundly's Python internals.

# 8. Testing implications

| Test category | B — HTTP-first | C — Capability-specific |
|---|---|---|
| Domain unit tests | Identical | Identical |
| Application unit tests | Fake interfaces | Fake interfaces |
| Worker contract tests | Shared HTTP suite | Capability and transport suites |
| Integration tests | HTTP processes | Local, IPC and HTTP |
| Worker crash tests | Required | Required for separate processes |
| Protocol compatibility | OpenAPI validation | Multiple formats |
| External implementation testing | Straightforward | Depends on adapter |
| In-process debugging | More indirect | Easier for local adapters |

A significant advantage of B is that we could eventually distribute a standalone worker validation tool.

```bash
groundly workers validate http://localhost:9001
```

It could test capabilities, request validation, cancellation, error responses and representative outputs before allowing a provider to be enabled.

That's an interesting extension for a research-oriented platform.

# 9. Where the architectural complexity lives

This is probably the most important comparison.

| Responsibility | B | C |
|---|---|---|
| Shared HTTP infrastructure | Required | Optional per capability |
| Shared subprocess protocol | Unnecessary for worker data | Required |
| Process supervisor | Required | Required |
| Worker discovery | Uniform | Adapter-specific |
| Health checks | Uniform | Adapter-specific |
| Authentication | All HTTP workers | HTTP workers |
| Binary serialization | Required for large payloads | Selective |
| Dependency isolation | Excellent | Configurable |
| Model memory reclamation | Process termination | Depends on adapter |
| Independent development | Excellent | Good |
| Existing code reuse | Moderate | Excellent |
| Remote deployment | Straightforward | Requires suitable adapter |
| Initial refactoring effort | Higher | Lower |
| Long-term transport consistency | Higher | Lower |

B introduces more infrastructure up front but potentially less variation as the ecosystem grows.

C reduces the immediate refactoring effort and lets us optimize individual workloads, at the cost of maintaining heterogeneous communication mechanisms.

# 10. A refinement of B worth considering

We don't necessarily need every small capability to become an HTTP service.

We could standardize HTTP at the boundary of **independently deployable computational modules**, while retaining their internal Python interfaces.

```mermaid
flowchart TB
    subgraph Core["Groundly Core"]
        API[API and MCP]
        MED[Mediary]
        JOB[Job Manager]
        DB[(Business Data)]
        API --> MED
        MED --> JOB
        MED --> DB
    end

    subgraph OCR["Document Service"]
        DO[Docling]
        TE[Tesseract]
        PA[PaddleOCR]
    end

    subgraph RAG["Classic RAG Service"]
        CH[Chunking]
        EM[Embeddings]
        RET[Retrieval]
        RR[Reranking]
        IDX[(Derived Index)]
    end

    subgraph MEM["MeMo Service"]
        TR[Training]
        INF[Inference]
    end

    subgraph CODE["Code Analysis Service"]
        AST[AST]
        GR[Graph]
    end

    subgraph SAN["Sandbox Service"]
        RT[Language Runtimes]
    end

    JOB -->|HTTP| OCR
    JOB -->|HTTP| RAG
    JOB -->|HTTP| MEM
    JOB -->|HTTP| CODE
    JOB -->|HTTP| SAN
```

This gives us a relatively small number of coarse-grained service boundaries.

Each service can internally choose its own architecture, dependencies, storage and computational optimizations.

We avoid an HTTP call for every chunk, SQL operation or fusion step.

# 11. My recommendation for Groundly

Given your priorities, I'm increasingly inclined toward **B with coarse-grained service boundaries**, provided we can demonstrate acceptable packaging, memory and startup overhead.

Your project has several characteristics that justify considering it.

- Multiple experimental implementations.
- Potentially incompatible Python dependencies.
- Heavyweight machine learning runtimes.
- Future code execution environments.
- Student-developed extensions.
- Possible remote computational resources.
- A desire for a lightweight core application.
- No existing users requiring backward compatibility.

However, I would retain capability interfaces inside the core even under B. That preserves the option of using local implementations where benchmarks justify them.

We would effectively have:

| Concern | Decision |
|---|---|
| Business architecture | Modular monolith |
| Computational architecture | Managed HTTP services |
| Internal communication | Mediary |
| External worker communication | HTTP |
| Worker contracts | Versioned OpenAPI |
| Scheduling | Groundly Core |
| Worker lifecycle | Groundly Core |
| Business persistence | Groundly Core |
| Derived representation storage | Representation-owned |
| Installation experience | Single `groundly start` |
| Message broker | Unnecessary initially |

---

## The next question I'd investigate

Before choosing between B and C, I'd look deeper into **worker granularity**, because it affects almost every other architectural decision.

There are three possibilities.

| | A — Capability workers | B — Complete representation services | C — Hybrid |
|---|---|---|---|
| OCR | Independent | Bundled per representation | Independent |
| Chunking | Independent capability | Inside RAG | Inside RAG |
| Embeddings | Independent | Inside RAG | Configurable |
| Reranking | Independent | Inside RAG | Inside RAG |
| Vector storage | Core | RAG service | RAG service |
| MeMo | Independent | Independent | Independent |
| AST | Independent | Independent | Independent |
| Sandbox | Independent | Independent | Independent |
| Computational reuse | Highest | Lowest | High |
| Network traffic | Highest | Lowest | Moderate |
| Implementation autonomy | Moderate | Highest | High |

I'm leaning toward **C here — shared extraction capabilities with independently deployable knowledge representations**.

This would let us extract a PDF once and use its structured content for classic RAG, MeMo experimentation and other document-based representations, while allowing each representation to manage its own indexing and retrieval strategy.

*No architecture changes have been implemented. The performance and memory differences between managed HTTP services and subprocess workers remain hypotheses until benchmarked. The embedding payload sizes above are calculated from the existing 1,024-dimensional float32 representation.*

> lets go with the http-first, maybe we could refactor it later if need be, but for a promising start it sounds great

Agreed. **HTTP-first computational services with a modular monolith at the core.**

We'll standardize communication across independently deployable computational components while preserving the flexibility to introduce alternative transports later through adapters.

# Updated Groundly architecture

```mermaid
flowchart TB
    CLI[CLI] --> API
    UI[Web UI] --> API
    TAURI[Future Tauri] -.-> API
    MCP[MCP] --> MED

    subgraph Core["Groundly Core"]
        API[FastAPI] --> MED[Mediary]
        MED --> BM[Business Modules]
        MED --> JM[Job Manager]
        MED --> EB[Event Bus]
        BM --> DB[(SQLite)]
        JM --> WS[Worker Supervisor]
        JM --> WC[HTTP Clients]
    end

    WC --> OCR[Extraction Service]
    WC --> RAG[Classic RAG Service]
    WC --> MEM[MeMo Service]
    WC --> AST[Code Analysis Service]
    WC --> SB[Sandbox Service]

    WS -.-> OCR
    WS -.-> RAG
    WS -.-> MEM
    WS -.-> AST
    WS -.-> SB
```

## Architectural decisions

| Concern | Decision |
|---|---|
| Application architecture | Modular monolith |
| Computational architecture | HTTP-first services |
| Startup | Explicit `groundly start` |
| Worker startup | Server-managed, on demand |
| Public API | FastAPI + OpenAPI |
| Worker communication | HTTP with typed contracts |
| Live progress | SSE |
| Application dispatch | Mediary |
| Internal events | Mediary event bus |
| Dependency injection | Dishka |
| Persistence | Selective SQLAlchemy |
| ORM mapping | Imperative |
| Transactions | Explicit units of work |
| Scheduling | Centralized job manager |
| Job history | Persistent, explicit retry |
| Observability | OpenTelemetry |
| Message broker | Deferred |
| gRPC | Future optimization if justified |

I'd retain the following principles throughout the refactor.

- Students only need to start Groundly once.
- Workers can have independent dependency environments.
- Heavy services start lazily and can release memory when idle.
- Business modules depend on capability interfaces.
- HTTP details stay inside infrastructure adapters.
- Local workers remain private to the application.
- Remote computation requires explicit configuration and consent.
- Workers can be developed and tested independently.

This also gives us an attractive future distribution model where a minimal Groundly installation can acquire additional computational capabilities progressively.

---

# Next discussion — service boundaries

Before choosing HTTP libraries, client generation, worker discovery or packaging, we should determine **what deserves to become an independent service**.

This is especially important for our experimental knowledge representations.

## A — Fine-grained computational services

```text
Groundly Core
├── Extraction service
├── Chunking service
├── Embedding service
├── Reranking service
├── Vector search service
├── MeMo service
├── AST service
└── Sandbox service
```

Maximum individual component interchangeability, with considerable orchestration overhead.

## B — Self-contained knowledge services

```text
Groundly Core
├── Classic RAG service
│   ├── Extraction
│   ├── Chunking
│   ├── Embedding
│   ├── Storage
│   └── Retrieval
├── MeMo service
├── Code graph service
└── Sandbox service
```

Maximum implementation autonomy, with potential duplication of extraction and computational dependencies.

## C — Shared extraction and independent knowledge services

```text
Groundly Core
├── Extraction services
│   ├── Docling
│   ├── Tesseract
│   └── Alternative OCR
├── Knowledge services
│   ├── Classic RAG
│   ├── MeMo
│   └── Code graph
└── Execution services
    └── Code sandbox
```

A document can be extracted once and consumed by several knowledge representations. Each representation owns its derived artifacts and computational strategy.

**My preference is C**, particularly because it gives us a common experimental input when comparing classic RAG against MeMo.

I'd explore this next in depth, including ownership of extracted content, derived indexes, source citations, representation storage and how the different services compose when a subject contains both documents and code.

*HTTP-first is now our design direction. Service granularity remains open. No repository changes or performance benchmarks have been made for this architecture yet.*

> C sounds good as a future implementation but for now B sounds like a sensible choice

Agreed. **B now, with a deliberate evolution path toward C.**

We'll start with self-contained computational services and extract shared capabilities when there's a demonstrated need for reuse.

# Initial architecture

```mermaid
flowchart TB
    CLI --> CORE
    UI --> CORE
    MCP --> CORE

    subgraph CORE["Groundly Core"]
        API[Application API]
        MED[Mediary]
        JOB[Job Manager]
        REG[Representation Registry]
        DB[(Business Data)]
    end

    CORE -->|HTTP| RAG
    CORE -->|HTTP| MEM
    CORE -->|HTTP| AST
    CORE -->|HTTP| SB

    subgraph RAG["Classic RAG Service"]
        OCR[Extraction and OCR]
        CH[Chunking]
        EMB[Embedding]
        RET[Retrieval and Reranking]
        IDX[(Derived Index)]
        OCR --> CH --> EMB --> IDX
        IDX --> RET
    end

    MEM[Future MeMo Service]
    AST[Future Code Graph Service]
    SB[Future Sandbox Service]
```

Initially, we only need **Groundly Core and the Classic RAG service**.

## Ownership boundaries

| Responsibility | Owner |
|---|---|
| Subjects and linked sources | Core |
| Directory indexing rules | Core |
| Knowledge representation registry | Core |
| Question bank and verification | Core |
| Assessments and progress | Core |
| ACP bridges | Core |
| Job scheduling and history | Core |
| Extraction and OCR | RAG service |
| Chunking | RAG service |
| Embeddings | RAG service |
| Vector and lexical indexes | RAG service |
| Retrieval strategies and fusion | RAG service |
| Reranking | RAG service |
| Citation validation | Core, using representation evidence contracts |

## Preserving the evolution toward C

Inside the RAG service, we still enforce dedicated interfaces.

```text
services/rag/
├── domain/
├── application/
│   ├── indexing/
│   ├── retrieval/
│   └── ports/
│       ├── extractor.py
│       ├── chunker.py
│       ├── embedder.py
│       ├── reranker.py
│       └── index_store.py
├── infrastructure/
│   ├── extraction/
│   ├── embeddings/
│   └── persistence/
├── api/
└── bootstrap/
```

When MeMo eventually needs the same extraction capabilities, we can introduce a shared extraction service and replace the local extractor adapter with an HTTP adapter.

The indexing application logic remains intact.

---

# Next decision — repository and packaging structure

Now that we're introducing independently executable HTTP services, we should discuss how to organize the repository itself.

## A — Single Python package

```text
groundly/
├── core/
├── services/
│   └── rag/
├── cli/
├── mcp/
└── web/

pyproject.toml
```

Simplest packaging, but limited dependency isolation.

## B — Python monorepo with a uv workspace

```text
groundly/
├── apps/
│   ├── server/
│   ├── cli/
│   └── web/
├── services/
│   ├── rag/
│   ├── memo/
│   └── sandbox/
├── packages/
│   ├── contracts/
│   ├── client/
│   └── observability/
├── pyproject.toml
└── uv.lock
```

Independent Python packages, centralized development tooling and a shared dependency resolution.

## C — Monorepo with independent service environments

```text
groundly/
├── apps/
│   ├── server/
│   ├── cli/
│   └── web/
├── services/
│   ├── rag/
│   │   ├── pyproject.toml
│   │   └── uv.lock
│   ├── memo/
│   │   ├── pyproject.toml
│   │   └── uv.lock
│   └── sandbox/
├── packages/
│   └── contracts/
└── tooling/
```

Independent dependency resolution, Python versions and release capabilities.

I'm leaning toward investigating **B versus C carefully**, especially because one of our motivations for separating computational services is avoiding conflicts between heavyweight machine learning dependencies.

A shared workspace may simplify development significantly while undermining some of the isolation we're trying to achieve.

*The current decision establishes service ownership. Packaging, dependency isolation and physical database boundaries remain open. No repository changes have been made.*

> lets investigate, although B looks like the version im more interested in

<details><summary>3 previous messages</summary>

> I’ll check Groundly’s dependency groups and release workflow against uv’s workspace rules, then test whether B can give the server and RAG worker separate installs while keeping one lockfile.
>
> `★ Insight ─────────────────────────────────────`
> A uv workspace shares dependency resolution. We can still install different subsets into separate environments. I’ll test both properties using Groundly’s actual dependency pins, including what happens when two services require incompatible versions.
> `─────────────────────────────────────────────────`
>
> `★ Insight ─────────────────────────────────────`
> Both environments installed successfully from one lockfile. Core had 68 packages and no Torch or Docling. RAG had 132 packages and no FastMCP. An incompatible Pydantic pin still blocked the shared lock, which gives us a practical rule for when a service should get its own.
> `─────────────────────────────────────────────────`
</details>

# B vs C — uv workspace or independent environments?

I've tested both approaches using Groundly's existing dependency declarations and lockfile, including our pinned ML and OCR dependencies.

**I'd recommend B — a uv workspace, with separate runtime environments for Core and RAG.**

We can get substantially more isolation from a uv workspace than a single shared `.venv` would suggest.

## 1. What I tested

I created a disposable workspace containing two projects, splitting the dependencies from our existing [pyproject.toml](./pyproject.toml).

```text
groundly/
├── pyproject.toml
├── uv.lock
└── services/
    └── rag/
        └── pyproject.toml
```

I then installed each project's dependencies into its own virtual environment using the same lockfile.

### Actual results

| Dependency | Groundly Core | RAG service |
|---|:---:|:---:|
| FastAPI | ✅ | ✅ |
| Pydantic | ✅ | ✅ |
| Uvicorn | ✅ | ✅ |
| FastMCP | ✅ | — |
| ACP | ✅ | — |
| Typer | ✅ | — |
| Torch | — | ✅ |
| Docling | — | ✅ |
| FlagEmbedding | — | ✅ |
| MLX | — | ✅ |
| ONNX Runtime | — | ✅ |
| sqlite-vec | — | ✅ |
| **Installed packages** | **68** | **132** |
| Dependency compatibility check | ✅ | ✅ |

The workspace resolved 227 packages across its complete dependency graph, including development dependencies. The two runtime installations shared 32 package versions.

This demonstrates that we can maintain one lockfile while keeping heavyweight dependencies out of the core installation.

There is an important distinction, though.

**Dependency installation isolation and dependency resolution isolation are different things.**

## 2. How uv workspaces actually work

A uv workspace provides:

- One repository.
- One lockfile.
- Multiple Python packages.
- Individual dependency declarations.
- Shared dependency resolution.
- Package-specific installation and execution.

[Official uv workspace documentation](https://docs.astral.sh/uv/concepts/projects/workspaces/)

```mermaid
flowchart TD
    W[uv Workspace] --> L[uv.lock]

    L --> C[Groundly Core]
    L --> R[Groundly RAG]
    L --> S[Groundly Sandbox]
    L --> M[Groundly MeMo]

    C --> CE[Core environment]
    R --> RE[RAG environment]
    S --> SE[Sandbox environment]
    M --> ME[MeMo environment]
```

By default, workspace members share a virtual environment. However, uv allows us to override the environment location using `UV_PROJECT_ENVIRONMENT`. [uv project environment configuration](https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path)

These are effectively the commands I tested.

```bash
UV_PROJECT_ENVIRONMENT=.venv-core \
    uv sync --locked --package groundly
```

```bash
UV_PROJECT_ENVIRONMENT=.venv-rag \
    uv sync --locked --package groundly-rag
```

Both installations succeeded using the same lockfile.

We should encapsulate these commands in development tooling so developers don't have to manage environment variables manually.

### Why separate environments matter

I also simulated syncing RAG into the existing Core environment.

uv reported:

```text
Would uninstall 36 packages
Would install 100 packages
```

A shared development environment could therefore hide undeclared dependencies or change underneath another service when syncing individual members.

Separate environments give us a useful architectural enforcement mechanism.

If someone accidentally imports `torch` inside Groundly Core, the isolated Core tests should immediately expose the problem.

---

# 3. Where B falls short

I tested incompatible dependency declarations.

Imagine our Core requires:

```toml
pydantic>=2.7
```

While a future experimental service requires:

```toml
pydantic<2
```

The shared workspace resolution failed, even though the services were intended to run in separate environments.

```text
No solution found when resolving dependencies
```

The same limitation applies to incompatible mandatory versions of Torch, Transformers or other dependencies under matching platform conditions.

### Python version compatibility

I also tested a minimal workspace with different Python requirements.

| Member | Required Python |
|---|---|
| Core | `>=3.11,<3.15` |
| RAG | `>=3.12,<3.15` |
| Effective workspace | `>=3.12,<3.15` |

uv computes the intersection of workspace members' Python requirements.

This becomes relevant if MeMo eventually depends on a research implementation supporting only Python 3.10, or if a particular ML library requires a different Python generation.

| Capability | B — Workspace | C — Independent |
|---|:---:|:---:|
| Separate processes | ✅ | ✅ |
| Separate virtual environments | ✅ | ✅ |
| Separate dependency declarations | ✅ | ✅ |
| Separate installable packages | ✅ | ✅ |
| Single lockfile | ✅ | — |
| Incompatible mandatory dependency versions | Limited | ✅ |
| Independent Python requirements | Limited | ✅ |
| Centralized dependency upgrades | ✅ | More work |
| Independent service release cycles | Possible | Easier |
| Shared development tooling | Excellent | Good |

---

# 4. Proposed Groundly monorepo

I would organize the repository around deployable applications, computational services and genuinely shared packages.

```text
groundly/
├── pyproject.toml
├── uv.lock
├── README.md
│
├── apps/
│   ├── server/
│   │   ├── pyproject.toml
│   │   ├── src/groundly_server/
│   │   │   ├── bootstrap/
│   │   │   ├── modules/
│   │   │   ├── infrastructure/
│   │   │   └── hosts/
│   │   │       ├── http/
│   │   │       └── mcp/
│   │   └── tests/
│   │
│   ├── cli/
│   │   ├── pyproject.toml
│   │   ├── src/groundly_cli/
│   │   └── tests/
│   │
│   └── web/
│       ├── package.json
│       └── src/
│
├── services/
│   ├── rag/
│   │   ├── pyproject.toml
│   │   ├── src/groundly_rag/
│   │   └── tests/
│   ├── memo/                 # Future
│   ├── codegraph/            # Future
│   └── sandbox/              # Future
│
├── packages/
│   ├── contracts/
│   │   ├── pyproject.toml
│   │   └── src/groundly_contracts/
│   └── client/
│       ├── pyproject.toml
│       └── src/groundly_client/
│
├── tests/
│   ├── architecture/
│   ├── contracts/
│   └── integration/
│
├── bench/
├── docs/
└── tooling/
```

I would create only the packages needed by the initial refactor. Future services don't need empty scaffolding.

The web application remains in its JavaScript package ecosystem.

## Root workspace configuration

An illustrative root configuration:

```toml
[tool.uv.workspace]
members = [
    "apps/server",
    "apps/cli",
    "services/rag",
    "packages/*",
]

[dependency-groups]
dev = [
    "pytest",
    "pytest-asyncio",
    "ruff",
    "pyrefly",
    "import-linter",
]
```

The root can remain a non-packaged development project.

## Server package

```toml
[project]
name = "groundly-server"
version = "0.1.0"
requires-python = ">=3.11,<3.15"

dependencies = [
    "fastapi",
    "fastmcp",
    "uvicorn",
    "sqlalchemy",
    "dishka",
    "mediary",
    "groundly-contracts",
]

[tool.uv.sources]
groundly-contracts = { workspace = true }
```

## RAG package

```toml
[project]
name = "groundly-rag"
version = "0.1.0"
requires-python = ">=3.11,<3.15"

dependencies = [
    "fastapi",
    "uvicorn",
    "sqlite-vec",
    "sentence-transformers==6.2.0",
    "FlagEmbedding==1.4.2",
    "docling==2.115.0",
    "rapidocr==3.10.0",
    "groundly-contracts",
]

[tool.uv.sources]
groundly-contracts = { workspace = true }
```

These are abbreviated examples. We'd preserve the remaining platform markers, dependency pins and build configuration during implementation.

---

# 5. Package dependency rules

This is where B becomes particularly valuable for enforcing architecture.

```mermaid
flowchart TD
    CLI[groundly-cli] --> CLIENT[groundly-client]
    CLIENT --> CONTRACTS[groundly-contracts]

    SERVER[groundly-server] --> CONTRACTS
    RAG[groundly-rag] --> CONTRACTS
    MEM[groundly-memo] --> CONTRACTS
    SB[groundly-sandbox] --> CONTRACTS

    SERVER -. HTTP .-> RAG
    SERVER -. HTTP .-> MEM
    SERVER -. HTTP .-> SB
```

I'd enforce the following rules.

| Package | Allowed dependencies | Forbidden dependencies |
|---|---|---|
| CLI | Client, contracts | Server internals, RAG |
| Server | Contracts, infrastructure libraries | RAG implementations |
| RAG | Contracts, ML libraries | Server internals |
| Client | Contracts, HTTP libraries | Server implementations |
| Contracts | Minimal validation dependencies | ORM, ML, application logic |

The CLI launcher for `groundly start` would locate and launch the installed server executable, keeping operational startup separate from business imports.

We would enforce these boundaries through:

- Package metadata.
- Isolated installation tests.
- Import-linter.
- Pyrefly.
- Architecture tests.
- HTTP contract tests.

### Existing violations we'd need to address

The current codebase already exposes some concrete separation work.

| Current file | Coupling to remove |
|---|---|
| [store.py](./groundly/core/store.py) | Direct dependency on sqlite-vec and vector schema |
| [bundle.py](./groundly/core/bundle.py) | Direct dependency on sqlite-vec |
| [verifier.py](./groundly/agents/verifier.py) | Direct dependency on `VectorRetriever` |
| [topics.py](./groundly/agents/topics.py) | Direct dependency on `VectorRetriever` |

These are exactly the boundaries that motivated our original architecture review.

The workspace gives us a practical way to verify that we're genuinely removing them.

---

# 6. What happens when MeMo introduces conflicting dependencies?

This is the most compelling reason to keep C available.

Suppose Groundly grows into:

```text
groundly/
├── apps/
│   ├── server/
│   └── cli/
├── services/
│   ├── rag/
│   ├── sandbox/
│   ├── codegraph/
│   └── memo/
├── packages/
└── uv.lock
```

Five packages resolve successfully together, but MeMo requires an incompatible ML environment.

We could remove only MeMo from the shared workspace.

```toml
[tool.uv.workspace]
members = [
    "apps/server",
    "apps/cli",
    "services/*",
    "packages/*",
]

exclude = [
    "services/memo",
]
```

MeMo then receives its own lockfile.

```text
groundly/
├── uv.lock
├── apps/
├── packages/
└── services/
    ├── rag/
    ├── sandbox/
    └── memo/
        ├── pyproject.toml
        └── uv.lock
```

The service can consume a published version of the contracts package, a path dependency where compatible, or generated HTTP contracts.

Groundly Core continues communicating through HTTP. Its application logic remains unchanged.

**We can adopt C selectively for exceptional services without reorganizing the entire repository.**

That's a useful escape hatch.

---

# 7. Development experience

We could standardize development commands through a small task runner or repository scripts.

| Command concept | Purpose |
|---|---|
| `dev setup` | Synchronize required environments |
| `dev start` | Start Core and managed services |
| `dev test` | Run all test suites |
| `dev test rag` | Test RAG independently |
| `dev check` | Lint, type-check and validate boundaries |
| `dev contracts` | Regenerate and validate API contracts |
| `dev build` | Build required distributions |

Developers would rarely need to manage `uv` arguments directly.

Our existing [CI workflow](./.github/workflows/ci.yml) could evolve into isolated jobs.

```text
CI
├── Workspace lock validation
├── Formatting and linting
├── Architecture enforcement
├── Contracts validation
├── Core tests
├── CLI tests
├── RAG tests
├── Web tests
├── Cross-service integration tests
└── Distribution smoke tests
```

This also allows lightweight Core changes to be tested without installing the complete machine learning stack in every CI job.

---

# 8. Student distribution is a separate decision

This is the main remaining complication.

A uv workspace determines how **we develop Groundly**. It doesn't automatically determine how **students install Groundly**.

Today, our [distribution design](./docs/infrastructure/distribution.md) uses:

```bash
uv tool install groundly
```

We want to preserve a similarly simple experience.

There are three approaches.

### A — One bundled Python installation

```bash
uv tool install groundly
groundly start
```

A distribution package depends on both Core and RAG. They execute in separate processes using the same Python environment.

- Simplest release and installation.
- Preserves process-level memory isolation.
- All dependencies installed together.
- Limited dependency isolation.

### B — Lightweight launcher with managed service environments

```bash
uv tool install groundly
groundly setup
groundly start
```

The launcher provisions the required service environments.

```text
~/.groundly/
├── services/
│   ├── server/
│   └── rag/
├── models/
├── subjects/
└── config.toml
```

- Independent runtime environments.
- Explicit installation of heavyweight capabilities.
- Good foundation for future Tauri packaging.
- Requires installation, upgrade and recovery logic.

### C — Independent package installation

```bash
uv tool install groundly
uv tool install groundly-rag
groundly start
```

- Leverages existing package management.
- Minimal custom installer infrastructure.
- Students need to manage multiple installed tools.
- Requires service discovery and version compatibility checks.

---

# My recommendation

For repository organization, I would adopt **B — uv workspace with separate runtime environments and selective workspace exclusion**.

| Decision | Recommendation |
|---|---|
| Repository | Single monorepo |
| Python tooling | uv workspace |
| Lockfile | Shared by default |
| Runtime environments | Separate per deployable application or service |
| Dependency declarations | Package-owned |
| Developer tooling | Centralized |
| Type checking | Package-aware |
| Architecture enforcement | Mandatory |
| Conflicting research dependencies | Independent excluded project |
| Frontend | Existing TypeScript tooling |
| Initial computational service | `groundly-rag` |

This gives us centralized development with a practical path toward independently deployed research services.

**The next decision I'd investigate is student distribution**, particularly whether B's managed environments justify the additional installer complexity over A's bundled Python installation.

I'd also consider whether existing uv capabilities can handle most of B's provisioning without us building our own package manager.

---

*I tested dependency resolution, actual isolated installations, compatibility checks and deliberate version conflicts using uv 0.13.13 and Python 3.14.6 on your M1 Pro. The prototype used temporary package manifests derived from Groundly's dependencies. It did not build or execute the refactored application. No repository files or existing environments were modified.*

> lets go with A for the moment, since the main feature of this project is the rag pipeline

Agreed. **A — one bundled Python installation**, with the uv workspace retained for development.

Since RAG is Groundly's primary feature, every standard installation should include it. Students shouldn't need to configure computational services before indexing their first subject.

## Development versus distribution

| Concern | Decision |
|---|---|
| Repository | uv workspace monorepo |
| Development | Separate packages and isolated testing |
| Dependency resolution | Shared `uv.lock` |
| Student installation | Single bundled distribution |
| Runtime | Separate managed processes |
| RAG | Included by default |
| Future experimental services | Optional installations |
| Dependency conflicts | Independent environments when necessary |

## Student experience

```bash
uv tool install groundly
groundly start
```

That's it.

```mermaid
flowchart TD
    A[Groundly Installation] --> B[CLI]
    A --> C[Core Server]
    A --> D[Classic RAG Service]
    A --> E[Web UI]

    B -->|HTTP| C
    E -->|HTTP| C
    C -->|Managed HTTP| D

    C -.-> F[Future MeMo Service]
    C -.-> G[Future Code Graph Service]
    C -.-> H[Future Sandbox Service]
```

Core and RAG share an installed Python environment but execute in separate processes.

This preserves lazy model loading, process-level memory reclamation, independent service lifecycles and HTTP boundaries.

The cost is that every standard installation includes the ML dependency stack, which is reasonable given Groundly's purpose.

---

## Next discussion — physical storage boundaries

Our packaging and service decisions bring us to an important architectural question.

**How should Groundly Core and the RAG service share knowledge and persistence?**

We have three approaches.

| | A — Shared database | B — Service-owned databases | C — Core-owned sources and service-owned indexes |
|---|---|---|---|
| Material metadata | Shared | Service-specific | Core |
| Extracted content | Shared | RAG | RAG |
| Embeddings | Shared | RAG | RAG |
| Questions and topics | Shared | Core | Core |
| Citation identity | Database foreign keys | Cross-service references | Stable evidence references |
| Service independence | Low | High | High |
| Future representations | More difficult | Good | Excellent |

I'm leaning toward **C**, particularly given our earlier decisions regarding linked source files, preserved directory hierarchies, multiple knowledge representations and independent derived indexes.

This is also where we need to revisit our existing `store.db`, export format, grounding guarantees and citation lifecycle. Moving RAG behind HTTP fundamentally changes how those pieces interact.

*The bundled installation is a design decision. Packaging, service startup and distribution smoke tests remain to be implemented.*

> lets look at C

<details><summary>1 previous message</summary>

> I’ll trace how Groundly stores citations, removes materials and exports subjects today. Then I’ll walk through C using a linked PDF and a code repository, including what happens when a source changes or a service is offline.
</details>

# C — Core-owned sources and service-owned indexes

I think this is the most natural storage architecture for Groundly, especially given our decisions around HTTP services, linked source directories and experimental knowledge representations.

The fundamental principle is:

**Groundly Core owns what the student knows and studies. Computational services own how that knowledge is processed and retrieved.**

This allows us to replace an entire RAG implementation without losing question banks, topic maps, assessment history or verified citations.

---

# 1. Physical storage layout

Consider a student studying Algorithms.

Their original course materials remain in their existing directories.

```text
~/University/Algorithms/
├── lectures/
│   ├── 01-introduction.pdf
│   └── 02-sorting.pdf
├── laboratories/
│   ├── lab01/
│   │   ├── README.md
│   │   └── mergesort.py
│   └── lab02/
│       └── quicksort.py
└── exams/
    └── 2025-final.pdf
```

Groundly maintains its own application data.

```text
~/.groundly/
├── config.toml
├── registry.db
├── jobs.db
├── activity.db
├── traces.db
│
├── models/
│   ├── bge-m3/
│   └── bge-reranker/
│
└── subjects/
    └── algorithms/
        ├── subject.db
        ├── progress.db
        │
        └── representations/
            ├── rag-default/
            │   ├── manifest.json
            │   └── index.db
            │
            ├── rag-experimental/
            │   ├── manifest.json
            │   └── index.db
            │
            ├── memo/
            │   ├── manifest.json
            │   └── checkpoints/
            │
            └── codegraph/
                ├── manifest.json
                └── graph.db
```

Only `rag-default` needs to exist initially. The others demonstrate future extensibility.

Original source files remain linked, as previously agreed.

## Database ownership

| Database | Owner | Contents | Rebuildable |
|---|---|---|:---:|
| `registry.db` | Core | Subject discovery and local bindings | Partially |
| `subject.db` | Core | Materials, representations, questions, topics, evidence | No |
| `progress.db` | Core | Attempts, answers, reviews | No |
| `jobs.db` | Core | Execution history | Disposable |
| `activity.db` | Core | Recent activity | Yes |
| `traces.db` | Observability | OTel spans | Disposable |
| `index.db` | RAG | Chunks, embeddings, sparse terms, FTS | Yes, from available sources |
| `graph.db` | AST | Symbols, edges, references | Yes, from available sources |
| Checkpoints | MeMo | Trained representations | Computationally expensive to rebuild |

The core should never directly access a service's internal database during normal application operations.

---

# 2. Logical data ownership

```mermaid
flowchart TB
    subgraph Core["Groundly Core"]
        S[Subject]
        SR[Source Roots]
        M[Materials]
        REV[Source Revisions]
        REG[Representation Registry]
        EV[Evidence]
        T[Topics]
        Q[Questions]
        P[Student Progress]

        S --> SR --> M --> REV
        S --> REG
        REV --> EV
        T --> EV
        Q --> EV
        P --> Q
    end

    subgraph RAG["Classic RAG Service"]
        CH[Chunks]
        EMB[Embeddings]
        FTS[Full-text Index]
        SP[Sparse Index]

        CH --> EMB
        CH --> FTS
        CH --> SP
    end

    subgraph AST["Code Graph Service"]
        SY[Symbols]
        ED[Edges]
        SY --> ED
    end

    subgraph MeMo["MeMo Service"]
        DS[Training Dataset]
        MM[Memory Model]
        DS --> MM
    end

    REG -.-> RAG
    REG -.-> AST
    REG -.-> MeMo

    REV -.-> CH
    REV -.-> SY
    REV -.-> DS
```

Solid lines represent logical relationships within an ownership boundary. Dashed lines represent references across services.

There are no cross-service database foreign keys.

---

# 3. Source identity

Our current implementation identifies materials through a filename and a unique content digest.

With multiple representations and linked directories, we need richer identity.

## Source root

Represents a directory associated with a subject.

```python
@dataclass
class SourceRoot:
    id: UUID
    subject_id: UUID
    name: str
```

A corresponding local binding stores its absolute path separately.

## Material

Represents a logical source file.

```python
@dataclass
class Material:
    id: UUID
    source_root_id: UUID
    relative_path: str
    current_revision_id: UUID | None
```

## Material revision

Represents a particular version of its contents.

```python
@dataclass
class MaterialRevision:
    id: UUID
    material_id: UUID
    sha256: str
    size_bytes: int
    observed_at: datetime
```

For example:

| Material | Revision | Relative path | SHA-256 |
|---|---|---|---|
| M1 | R1 | `lectures/02-sorting.pdf` | `a91c…` |
| M2 | R2 | `laboratories/lab01/mergesort.py` | `b872…` |
| M3 | R3 | `laboratories/lab01/README.md` | `73da…` |

If the student modifies `mergesort.py`, the material retains its identity and receives a new revision.

```text
Material M2
├── Revision R2 — b872… (historical)
└── Revision R4 — c451… (current)
```

We retain revision metadata without automatically retaining additional copies of the original source files.

This also allows two identical files in different directories to preserve their distinct contextual identities.

---

# 4. Representation registry

The core tracks which representations exist and what they're supposed to cover.

```python
@dataclass
class KnowledgeRepresentation:
    id: UUID
    subject_id: UUID
    provider: str
    name: str
    configuration: dict
    status: RepresentationStatus
```

A subject could contain:

| Representation | Provider | Purpose |
|---|---|---|
| `rag-default` | Classic RAG | Normal study |
| `rag-dense` | Classic RAG | Dense retrieval experiment |
| `rag-rrf` | Classic RAG | Fusion experiment |
| `memo` | MeMo | Experimental memory retrieval |
| `codegraph` | AST | Code navigation |

This arrangement supports multiple instances of the same provider with different configurations.

However, we'd distinguish **index configurations from query configurations**.

Changing RRF parameters or reranking behavior should generally reuse an existing compatible index. Changing the embedding model or chunking strategy will usually require rebuilding it.

That avoids unnecessary indexing without introducing shared embedding infrastructure.

## Coverage tracking

A representation requires a relationship with material revisions.

| Representation | Material | Indexed revision | Current revision | State |
|---|---|---|---|---|
| RAG | Sorting PDF | R1 | R1 | Ready |
| RAG | README | R3 | R3 | Ready |
| RAG | Merge sort | R2 | R4 | Stale |
| AST | Merge sort | R4 | R4 | Ready |
| MeMo | Sorting PDF | — | R1 | Pending |

This lets Groundly answer questions such as:

- Which documents are available for retrieval?
- Which representations require rebuilding?
- Has the source changed since processing?
- Which provider failed to index a file?
- Can an experiment compare equivalent source revisions?

The core owns the desired coverage and last confirmed state. The service owns the actual derived artifacts.

---

# 5. Indexing flow

Consider the student executing:

```bash
groundly index algorithms
```

```mermaid
sequenceDiagram
    participant CLI
    participant Core
    participant DB as Subject DB
    participant RAG as RAG Service
    participant IDX as RAG Index

    CLI->>Core: Index algorithms
    Core->>Core: Discover linked files
    Core->>Core: Resolve directory rules
    Core->>DB: Register source revisions
    Core->>DB: Mark coverage pending
    Core->>RAG: Index material revision
    RAG->>RAG: Extract and chunk
    RAG->>RAG: Generate embeddings
    RAG->>IDX: Commit representation
    RAG-->>Core: Return indexing result
    Core->>DB: Confirm indexed revision
    Core-->>CLI: Completed
```

The HTTP request could carry a contract resembling:

```json
{
  "operation_id": "job-42-material-17",
  "representation_id": "rag-default",
  "material_id": "material-17",
  "revision_id": "revision-8",
  "relative_path": "lectures/02-sorting.pdf",
  "sha256": "a91c...",
  "source": {
    "type": "local_reference",
    "reference": "source-access-42"
  }
}
```

The local worker could receive access to the authorized source without copying it into another permanent directory.

The worker must verify that the processed content matches the expected revision, including when a linked file changes during indexing.

The response contains metadata.

```json
{
  "representation_id": "rag-default",
  "material_id": "material-17",
  "revision_id": "revision-8",
  "generation": "generation-23",
  "pages": 48,
  "chunks": 193,
  "status": "ready"
}
```

Embeddings, sparse terms and chunks remain inside the RAG service.

This is a significant advantage of our coarse-grained HTTP service decision.

---

# 6. The most important change — citation ownership

This is where our current architecture needs the most careful redesign.

Today Groundly effectively has:

```text
Question
    └── QuestionCitation
            └── Chunk
                    └── Material
```

The current [store.py](./groundly/core/store.py#L207) even contains a database trigger that removes a question when its last citation disappears.

That works while questions and chunks live together.

With independently replaceable knowledge representations, it creates a serious problem.

Imagine:

1. A student indexes a subject.
2. An agent generates 200 verified questions.
3. The student experiments with a different chunking strategy.
4. The original RAG index is rebuilt.
5. The original chunk identifiers disappear.

We cannot allow an indexing experiment to destroy verified educational material or silently redirect citations to different content.

## Proposed solution — Core-owned evidence

```mermaid
flowchart LR
    Q[Question] --> C[Citation]
    C --> E[Evidence Record]
    E --> R[Material Revision]
    R --> M[Material]

    E -. Retrieval provenance .-> CH[Original RAG Chunk]
    E -. Retrieval provenance .-> SY[Original AST Symbol]
```

An evidence record could contain:

```json
{
  "id": "evidence-418",
  "material_id": "material-17",
  "revision_id": "revision-8",
  "locator": {
    "type": "document_page",
    "page": 12,
    "heading": "Merge Sort"
  },
  "text": "Merge sort divides the input into two halves...",
  "provenance": {
    "representation_id": "rag-default",
    "generation": "generation-23",
    "reference": "chunk-421"
  }
}
```

The supporting passage is preserved when a question or topic is accepted.

We would store bounded evidence snapshots for **accepted citations only**. We wouldn't duplicate every retrieved chunk in the core.

### Supporting different knowledge representations

| Source type | Evidence locator |
|---|---|
| PDF | Page, heading, optional bounding box |
| Markdown | Heading, line range |
| Source code | File, symbol, line range |
| Presentation | Slide number |
| Notebook | Cell identifier |
| Graph | Underlying source references |
| MeMo | Independently resolved source evidence |

MeMo-generated output alone would still require grounding against actual source material before entering the verified question bank.

This preserves our earlier universal grounding decision.

---

# 7. What happens when something changes?

I'd establish separate semantics for removing a representation, modifying a source and deleting a material.

| Operation | Representation | Verified evidence | Student progress |
|---|---|---|---|
| Change retrieval strategy | Reuse compatible index | Preserved | Preserved |
| Rebuild RAG index | Replaced | Preserved | Preserved |
| Delete RAG representation | Removed | Preserved | Preserved |
| Add MeMo representation | Created | Preserved | Preserved |
| Modify linked PDF | Stale | Historical until revalidated | Preserved |
| Temporarily disconnect source | Availability flagged | Snapshot available | Preserved |
| Explicitly remove material | Remove derived coverage | Apply explicit removal policy | Preserve history |
| RAG service offline | Temporarily unavailable | Snapshot available | Preserved |

This gives us a particularly useful property:

**Groundly's learning functionality can remain available even when its computational services are offline.**

Students could continue answering existing questions, reviewing assessments and inspecting saved evidence without loading the embedding model.

Fresh retrieval, reindexing and verification operations would require their corresponding services.

---

# 8. The distributed transaction problem

Splitting storage across HTTP services introduces one important complication.

We cannot atomically commit the Core and RAG databases through a normal SQLAlchemy unit of work.

Consider this failure:

```text
1. Core requests indexing.
2. RAG successfully commits its index.
3. Groundly Core crashes before recording completion.
```

The RAG index exists, but Core still considers it pending.

Fortunately, we don't need distributed transactions or RabbitMQ to address this.

## State reconciliation

Every indexing operation receives a stable operation ID.

```text
operation_id
representation_id
material_id
revision_id
configuration_digest
```

The RAG service records the result of that operation alongside its committed data.

On startup or explicit reconciliation, the core can inspect the service's manifest.

```http
GET /representations/{id}/manifest
```

The core compares the confirmed service state against its desired state.

| Core state | Service state | Resolution |
|---|---|---|
| Pending | Ready for expected revision | Confirm ready |
| Ready | Missing | Mark rebuild required |
| Ready | Different revision | Mark stale |
| Removed | Still present | Schedule cleanup |
| Pending | Service unavailable | Mark unavailable or interrupted |

Reconciliation updates status and identifies unfinished work. Expensive operations still require explicit restart, in line with our earlier decision.

Service operations should also be idempotent where practical so retrying the same request cannot create duplicate representations.

This is different from guaranteed event delivery. Our optional domain events can remain entirely in memory.

---

# 9. Export and import

Our current [bundle format](./docs/architecture/data-model.md#L83) exports a single `store.db` and optional original materials.

Under C, the bundle could evolve into:

```text
Algorithms.groundly
├── manifest.json
├── subject.db
├── sources/
│   ├── lectures/
│   │   ├── 01-introduction.pdf
│   │   └── 02-sorting.pdf
│   └── laboratories/
│       ├── lab01/
│       │   ├── README.md
│       │   └── mergesort.py
│       └── lab02/
│           └── quicksort.py
│
└── representations/
    └── rag-default/
        ├── manifest.json
        └── index.db
```

The source hierarchy is preserved as previously agreed. With multiple source roots, each receives its own portable namespace.

The core coordinates export. Each service produces its own validated, consistent export artifact.

### Possible export modes

| Mode | Sources | Evidence | Derived indexes |
|---|:---:|:---:|:---:|
| Study only | — | ✅ | — |
| Portable course | ✅ | ✅ | — |
| Ready-to-search | ✅ | ✅ | ✅ |

The existing privacy guarantee remains in place. Student progress, execution history, traces, credentials and machine-specific absolute paths are excluded from shared course bundles.

Imported service artifacts would require format-specific validation before activation.

---

# 10. Comparison against the alternatives

| Concern | A — Shared DB | B — Independent service data | C — Core sources + derived indexes |
|---|---|---|---|
| Implementation simplicity | Excellent | Moderate | Moderate |
| Service independence | Low | Excellent | Excellent |
| Central source identity | Excellent | More difficult | Excellent |
| Multiple representations | Moderate | Excellent | Excellent |
| Citation stability | Coupled to index | Requires coordination | Excellent with evidence snapshots |
| Source duplication | Avoidable | Possible | Avoidable |
| Rebuild derived data | More coupled | Independent | Independent |
| Export/import | Simple initially | Complex | Structured |
| Cross-service consistency | Simple locally | Distributed | Reconciliation |
| Offline study | Possible | Provider-dependent | Excellent |

# My recommendation

**C — Core-owned source identity, service-owned derived representations and Core-owned verified evidence.**

I would establish three storage categories across Groundly.

| Category | Examples | Policy |
|---|---|---|
| Authoritative educational data | Subjects, material identities, topics, questions, evidence | Preserve |
| Derived computational data | Embeddings, indexes, graphs, model checkpoints | Independently replaceable |
| Personal and operational data | Progress, attempts, jobs, traces | Private lifecycle |

This gives us a foundation for experimentation without tying a student's educational history to one retrieval implementation.

---

## The next decision — evidence persistence

Before we settle C completely, I think we should decide exactly how much evidence Core retains.

| | A — References only | B — Evidence snapshots | C — Shared extracted content |
|---|---|---|---|
| Source identity | ✅ | ✅ | ✅ |
| Page and line locators | ✅ | ✅ | ✅ |
| Exact verified passage | — | ✅ | ✅ |
| Full extracted documents | — | — | ✅ |
| Survives index deletion | Partially | ✅ | ✅ |
| Offline citation inspection | Requires original source | ✅ | ✅ |
| Extraction reuse across services | — | Limited | ✅ |
| Additional storage | Minimal | Low | Higher |
| Implementation complexity | Low | Moderate | Higher |

I'm leaning toward **B — bounded, immutable evidence snapshots**.

It preserves the exact grounding accepted by the verifier, supports offline studying, and avoids bringing extraction ownership back into the core prematurely.

C could become relevant when we eventually introduce shared extraction services for multiple knowledge representations.

*This is a proposed storage architecture. It requires replacing the current chunk-based citation relationships, introducing reconciliation and revising the bundle format. No database or repository changes have been made.*

> how would A compare to B? keep it short

| | A — References only | B — Evidence snapshots |
|---|---|---|
| Stored data | Source ID, revision, location | Same + verified passage |
| Storage overhead | Minimal | Low |
| Original file unavailable | Citation cannot be inspected without another copy | Passage remains available |
| Source modified | Requires revalidation | Historical evidence preserved |
| RAG index deleted | Requires source resolution | Evidence remains available |
| Implementation | Simpler | Slightly more complex |
| Offline studying | Limited | Fully supports saved evidence |

**Example:** A question references page 12 of a PDF.

- **A:** Stores `sorting.pdf`, its hash and page 12.
- **B:** Additionally stores the exact paragraph supporting the answer.

For 1,000 questions with three 1 KB evidence passages each, B adds approximately **3 MB** before database overhead.

**I'd choose B.** The storage cost is negligible compared with embeddings, and students retain their verified learning material independently of future indexing experiments.

> ok, lets go with B

Agreed. **B — bounded, immutable evidence snapshots.**

Core will retain:

- Source identity and revision hash.
- Original relative path.
- Page, heading, symbol or line-range locator.
- Exact verified supporting passage.
- Retrieval provenance, including representation and generation identifiers.

Only accepted citations produce snapshots. Identical evidence can be reused across multiple questions.

## Storage architecture settled

| Data | Owner |
|---|---|
| Source identity and revisions | Core |
| Topic maps and questions | Core |
| Verified evidence snapshots | Core |
| Student progress | Core |
| Extracted documents | RAG service |
| Embeddings and indexes | RAG service |
| Future graphs and checkpoints | Respective services |

Rebuilding or removing a representation preserves verified learning material. Changed sources mark existing evidence as historical until revalidated.

## Next decision — RAG service architecture

We should now examine how to structure the RAG service internally, particularly for comparing different retrieval approaches.

I'd explore three patterns:

- **A — Strategy pattern.** Independently replaceable extraction, chunking, embedding, retrieval and reranking implementations.
- **B — Composable pipeline.** Declarative configurations defining stages and their connections.
- **C — Hybrid.** Typed strategy interfaces with configurable pipeline composition and predefined presets.

I'm leaning toward **C**, especially given your thesis experiments involving RRF, hybrid retrieval, alternative OCR engines and future knowledge representations.

*Design decision only. No repository changes made.*

> agreed, how should C function?

<details><summary>1 previous message</summary>

> I’ll check how Groundly combines retrieval channels today, then show how a preset would flow through the RAG service and when changing it would require reindexing.
</details>

# C — Typed strategies with composable pipeline profiles

I'd design the RAG service around **two configurable pipelines** that operate independently.

1. **Indexing pipeline** — determines how knowledge is represented and stored.
2. **Retrieval pipeline** — determines how existing knowledge is searched and ranked.

This distinction is particularly important for your thesis. Students should be able to run twenty retrieval experiments against the same indexed course without generating twenty copies of its embeddings.

Groundly already has the beginnings of this approach in [vector.py](./groundly/retrieval/vector.py), through `SearchStrategy`, configurable channels, RRF parameters and optional reranking.

We would generalize that implementation.

---

# 1. Indexing pipeline

```mermaid
flowchart TD
    S[Source material] --> E

    subgraph E[Extraction strategy]
        D[Docling]
        T[Tesseract]
        P[Alternative OCR]
        MD[Markdown reader]
    end

    E --> N[Normalization]
    N --> C

    subgraph C[Chunking strategy]
        H[Hybrid chunker]
        F[Fixed size]
        SEM[Semantic]
        STR[Structure aware]
    end

    C --> EM

    subgraph EM[Embedding strategy]
        B[BGE-M3]
        ALT[Alternative model]
    end

    EM --> V[Dense index]
    EM --> SP[Sparse index]
    C --> BM[BM25 index]
```

Each stage has a typed interface with interchangeable implementations.

| Stage | Interface | Initial implementation |
|---|---|---|
| Extraction | `DocumentExtractor` | Existing Docling worker |
| Normalization | `DocumentNormalizer` | Existing normalization rules |
| Chunking | `Chunker` | HybridChunker |
| Embedding | `EmbeddingProvider` | BGE-M3 |
| Index persistence | `IndexWriter` | SQLite |
| Index inspection | `IndexReader` | SQLite |

These interfaces should represent meaningful computational boundaries. Simple transformations can remain ordinary functions.

## Example indexing profiles

```yaml
name: default

extraction:
  provider: docling
  ocr:
    enabled: true
    language: eng

chunking:
  provider: hybrid

embedding:
  provider: bge-m3

indexes:
  - dense
  - sparse
  - bm25
```

An experimental profile might look like this:

```yaml
name: fixed-chunks

extraction:
  provider: docling
  ocr:
    enabled: true
    language: eng

chunking:
  provider: fixed
  size: 512
  overlap: 64

embedding:
  provider: bge-m3

indexes:
  - dense
  - sparse
  - bm25
```

These are illustrative configurations. We can retain TOML for Groundly's configuration format.

Both profiles could operate against the same linked source files while producing independent derived representations.

---

# 2. Retrieval pipeline

This is where I'd introduce the greatest configurability.

```mermaid
flowchart TD
    Q[Search query] --> PRE[Query processing]

    PRE --> D[Dense retrieval]
    PRE --> S[Sparse retrieval]
    PRE --> B[BM25 retrieval]

    D --> F
    S --> F
    B --> F

    subgraph F[Fusion strategy]
        RRF[Reciprocal Rank Fusion]
        W[Weighted score fusion]
        WR[Weighted RRF]
    end

    F --> SEL[Candidate selection]
    SEL --> R{Reranking enabled?}

    R -->|Yes| CE[Cross-encoder]
    R -->|No| TOP[Top K]
    CE --> TOP

    TOP --> H[Cited evidence]
```

The pipeline structure remains predictable. Its individual stages are configurable.

One terminology distinction for our experiments is that **hybrid retrieval and RRF are complementary concepts**. Hybrid retrieval combines multiple search channels, while RRF is one algorithm for combining their rankings.

We could therefore compare:

- Dense retrieval.
- Sparse retrieval.
- BM25.
- Hybrid retrieval with RRF.
- Hybrid retrieval with weighted score fusion.
- Hybrid retrieval with RRF and reranking.

## Example retrieval profiles

### Profile 1 — Dense only

```yaml
name: dense-only

channels:
  - provider: dense
    depth: 50

fusion: none
reranker: none
top_k: 5
```

### Profile 2 — Current Groundly baseline

```yaml
name: hybrid-rrf

channels:
  - provider: dense
    depth: 50
  - provider: sparse
    depth: 50
  - provider: bm25
    depth: 50

fusion:
  provider: rrf
  k: 60

reranker:
  provider: bge-reranker
  pool: 12

top_k: 5
```

The channel depth, RRF constant and reranking pool reflect our current implementation.

### Profile 3 — Experimental weighted fusion

```yaml
name: weighted-hybrid

channels:
  - provider: dense
    depth: 50
    weight: 0.6
  - provider: sparse
    depth: 50
    weight: 0.25
  - provider: bm25
    depth: 50
    weight: 0.15

fusion:
  provider: weighted-sum
  normalization: min-max

reranker: none
top_k: 5
```

Weighted score fusion would require channels to expose raw scores and their score direction. Our current retrieval channels primarily return ranked identifiers, so that interface would need extending.

---

# 3. How strategy interfaces would work

I'd use Python `Protocol` interfaces, consistent with our proposed application architecture.

## Retrieval channel

```python
class RetrievalChannel(Protocol):
    def retrieve(
        self,
        query: PreparedQuery,
        scope: SearchScope,
        limit: int,
    ) -> list[Candidate]: ...
```

Implementations:

```text
DenseChannel
SparseChannel
BM25Channel
```

## Fusion strategy

```python
class FusionStrategy(Protocol):
    def fuse(
        self,
        rankings: Sequence[ChannelRanking],
    ) -> list[RankedCandidate]: ...
```

Implementations:

```text
ReciprocalRankFusion
WeightedRankFusion
WeightedScoreFusion
```

## Reranking strategy

```python
class Reranker(Protocol):
    def rerank(
        self,
        query: str,
        candidates: Sequence[Candidate],
    ) -> list[RankedCandidate]: ...
```

Implementations:

```text
BGEReranker
AlternativeCrossEncoder
```

The pipeline itself would depend exclusively on these interfaces.

Conceptually:

```python
class RetrievalPipeline:
    def search(self, request: SearchRequest) -> list[Hit]:
        query = self.prepare(request.query)

        rankings = [
            channel.retrieve(query, request.scope, depth) for channel, depth in self.channels
        ]

        candidates = self.fusion.fuse(rankings)
        candidates = self.selector.select(candidates)

        if self.reranker:
            candidates = self.reranker.rerank(
                request.query,
                candidates,
            )

        return self.resolve_hits(candidates, request.top_k)
```

The actual implementation would preserve batch retrieval, scoped filtering, deterministic tie-breaking, score validation and citation resolution.

Adding a fusion implementation would require no changes to the retrieval pipeline itself.

---

# 4. How profiles become executable pipelines

We need three components.

```mermaid
flowchart LR
    P[Profile configuration] --> V[Profile validator]
    V --> F[Pipeline factory]
    R[Strategy registry] --> F
    D[Dishka dependencies] --> F
    F --> E[Executable pipeline]
```

### Strategy registry

Knows which implementations are installed and available.

```text
extractors
├── docling
└── markdown

chunkers
└── hybrid

channels
├── dense
├── sparse
└── bm25

fusion
└── rrf

rerankers
└── bge-reranker
```

### Profile validator

Rejects invalid configurations before execution.

Examples:

| Configuration | Behavior |
|---|---|
| Dense retrieval without dense index | Reject |
| BM25-only retrieval without embedding model | Allow |
| Weighted fusion with missing scores | Reject |
| Reranking pool smaller than requested results | Reject or explicitly expand |
| Unknown strategy | Reject |
| Embedding model incompatible with index | Require compatible representation |
| Duplicate channels | Reject |
| Arbitrary Python import path | Reject |

### Pipeline factory

Resolves registered implementations and constructs the pipeline.

Dishka supplies infrastructure dependencies, shared model instances and database factories.

The pipeline factory handles runtime strategy selection.

This distinction prevents our DI container from becoming a configuration engine.

---

# 5. Representations versus profiles

This is the most important relationship for avoiding unnecessary computation.

```mermaid
flowchart TD
    S[Algorithms subject]

    S --> R1[RAG representation A]
    S --> R2[RAG representation B]

    R1 --> I1[Hybrid chunks + BGE-M3]
    R2 --> I2[Fixed chunks + BGE-M3]

    I1 --> P1[Dense only]
    I1 --> P2[BM25 only]
    I1 --> P3[Hybrid RRF]
    I1 --> P4[Hybrid RRF + reranking]

    I2 --> P5[Dense only]
    I2 --> P6[Hybrid RRF]
```

Two indexes support six retrieval configurations.

| Change | Reindex required? |
|---|:---:|
| OCR engine | Yes, affected sources |
| OCR language | Yes, affected sources |
| Chunking algorithm | Yes |
| Chunk size | Yes |
| Embedding model | Yes |
| Embedding model revision | Yes, unless explicitly compatible |
| Enable a missing index channel | Build missing index |
| Disable an existing retrieval channel | No |
| RRF constant | No |
| Channel weights | No |
| Retrieval depth | No |
| Reranking model | No |
| Reranking pool | No |
| Top K | No |

The RAG service should compute a stable fingerprint of all index-affecting configuration and implementation versions.

This also gives us reproducible experiments.

---

# 6. What students would see

Students should have direct access to alternative configurations, as we agreed earlier.

I would expose two levels of configuration in the same application.

### Preset selection

```text
┌──────────────────────────────────────────────┐
│ Algorithms                                   │
│                                              │
│ Knowledge representation                     │
│ [ Classic RAG — BGE-M3                  ▾ ]  │
│                                              │
│ Retrieval profile                            │
│ [ Hybrid RRF + Reranking                ▾ ]  │
│                                              │
│ ○ Dense only                                 │
│ ○ BM25 only                                  │
│ ○ Sparse only                                │
│ ○ Hybrid RRF                                 │
│ ● Hybrid RRF + Reranking                     │
│ ○ Custom                                     │
│                                              │
│ [ Configure ]             [ Compare ]        │
└──────────────────────────────────────────────┘
```

### Advanced configuration

```text
┌──────────────────────────────────────────────┐
│ Retrieval configuration                      │
│                                              │
│ Channels                       Candidates    │
│ ☑ Dense                        [ 50 ]        │
│ ☑ Sparse                       [ 50 ]        │
│ ☑ BM25                         [ 50 ]        │
│                                              │
│ Fusion                                       │
│ [ Reciprocal Rank Fusion                ▾ ]  │
│ RRF K                          [ 60 ]        │
│                                              │
│ ☑ Cross-encoder reranking                     │
│ Model                 [ BGE Reranker    ▾ ]  │
│ Candidate pool                 [ 12 ]        │
│                                              │
│ Results                        [  5 ]        │
│                                              │
│ [ Reset ]   [ Save as profile ]   [ Apply ]  │
└──────────────────────────────────────────────┘
```

The CLI and MCP could expose the same registered profiles.

```bash
groundly search algorithms "merge sort" \
    --profile dense-only
```

```bash
groundly search algorithms "merge sort" \
    --profile hybrid-rrf
```

Changing retrieval profiles shouldn't restart an entire service or reload a model that's already available.

---

# 7. Experimental comparison

This approach would also simplify our benchmarking infrastructure considerably.

A future comparison operation could execute:

```text
Dataset: Algorithms
Representation: rag-default
Queries: 100

Profiles:
    dense-only
    bm25-only
    sparse-only
    hybrid-rrf
    hybrid-rrf-reranked
```

An illustrative results table:

| Profile | Recall@5 | MRR@10 | nDCG@10 | P50 latency |
|---|---:|---:|---:|---:|
| Dense | 0.71 | 0.64 | 0.68 | 32 ms |
| BM25 | 0.62 | 0.55 | 0.59 | 8 ms |
| Sparse | 0.69 | 0.61 | 0.65 | 21 ms |
| Hybrid RRF | 0.81 | 0.73 | 0.77 | 45 ms |
| Hybrid + reranking | 0.87 | 0.82 | 0.85 | 126 ms |

*Illustrative values only.*

Each experiment should record:

- Dataset and source revision identifiers.
- Representation fingerprint.
- Complete resolved retrieval profile.
- Model revisions.
- Ground-truth dataset version.
- Runtime and hardware information.
- Retrieval metrics.
- Memory usage and latency.

This would let us reproduce experiments directly from the application.

## OpenTelemetry integration

Our future trace inspector could display individual pipeline stages.

```text
Search: "Explain merge sort"
│
├── PrepareQuery
├── EncodeQuery
│   ├── DenseEmbedding
│   └── SparseEmbedding
├── Retrieve
│   ├── DenseSearch
│   ├── SparseSearch
│   └── BM25Search
├── ReciprocalRankFusion
├── SelectCandidates
├── CrossEncoderReranking
└── ResolveEvidence
```

We could inspect stage duration, candidate counts, rank changes and model-loading costs without adding instrumentation to every host.

---

# 8. Proposed RAG service structure

```text
services/rag/
└── src/groundly_rag/
    ├── bootstrap/
    │   ├── providers.py
    │   └── registry.py
    │
    ├── api/
    │   ├── indexing.py
    │   ├── retrieval.py
    │   └── capabilities.py
    │
    ├── indexing/
    │   ├── domain/
    │   │   ├── document.py
    │   │   ├── chunk.py
    │   │   └── profile.py
    │   ├── application/
    │   │   ├── pipeline.py
    │   │   ├── factory.py
    │   │   └── ports/
    │   │       ├── extractor.py
    │   │       ├── chunker.py
    │   │       ├── embedder.py
    │   │       └── index_writer.py
    │   └── infrastructure/
    │       ├── docling/
    │       └── chunking/
    │
    ├── retrieval/
    │   ├── domain/
    │   │   ├── candidate.py
    │   │   ├── hit.py
    │   │   ├── profile.py
    │   │   └── fusion.py
    │   ├── application/
    │   │   ├── pipeline.py
    │   │   ├── factory.py
    │   │   └── ports/
    │   │       ├── channel.py
    │   │       ├── reranker.py
    │   │       └── index_reader.py
    │   └── infrastructure/
    │       └── channels/
    │           ├── dense.py
    │           ├── sparse.py
    │           └── bm25.py
    │
    ├── models/
    │   ├── runtime.py
    │   ├── embeddings/
    │   └── reranking/
    │
    └── storage/
        └── sqlite/
            ├── schema.py
            ├── chunks.py
            ├── vectors.py
            └── sparse.py
```

We would split some of today's largest files across these responsibilities.

| Existing implementation | Future responsibility |
|---|---|
| [pipeline.py](./groundly/ingestion/pipeline.py) | Indexing orchestration and strategies |
| [extract.py](./groundly/ingestion/extract.py) | Extraction adapter and worker supervision |
| [extract_worker.py](./groundly/ingestion/extract_worker.py) | Docling-specific implementation |
| [vector.py](./groundly/retrieval/vector.py) | Channels, fusion, profiles and retrieval pipeline |
| [store.py](./groundly/core/store.py) | Core persistence and separate RAG index storage |
| [embeddings.py](./groundly/llm/embeddings.py) | Model runtime and embedding implementation |

---

# 9. What I would deliberately avoid

For our current requirements, I wouldn't introduce a generic workflow engine or arbitrary directed acyclic graph execution framework.

We have three levels of composability available.

| | A — Fixed stages | B — Arbitrary pipeline graph | C — Configurable stages and branches |
|---|---|---|---|
| Replace individual implementations | ✅ | ✅ | ✅ |
| Enable and disable stages | Limited | ✅ | ✅ |
| Multiple retrieval channels | Fixed | ✅ | ✅ |
| Configurable fusion | ✅ | ✅ | ✅ |
| Arbitrary stage ordering | — | ✅ | Limited |
| Static typing | Excellent | Difficult | Excellent |
| Configuration validation | Simple | Complex | Manageable |
| Debugging | Simple | More difficult | Predictable |
| Implementation overhead | Low | High | Moderate |

**I'd choose C again here.** Define the valid pipeline structure in Python, and expose its strategies, branches and parameters through validated profiles.

That gives students meaningful experimentation capabilities while preserving reliable execution and grounding guarantees.

## One important architectural constraint

The retrieval profile selected by a student should affect ordinary search and experimentation.

**Verification should retain an independently controlled profile.**

A student experimenting with weak retrieval configurations shouldn't accidentally weaken the verification gate for generated questions or knowledge maps.

---

## Next decision — strategy registration

There is one remaining choice that will significantly affect future extensions.

| | A — Static registry | B — Python entry-point plugins | C — Hybrid |
|---|---|---|---|
| Built-in strategies | ✅ | ✅ | ✅ |
| External strategy packages | — | ✅ | ✅ |
| Third-party experimentation | Requires source changes | Independent installation | Independent installation |
| Runtime discovery | Explicit | Automatic | Controlled |
| Complexity | Low | Moderate | Moderate |
| Trust management | Simple | Additional work | Additional work |

Given your interest in students implementing alternative OCR engines, retrieval algorithms and experimental approaches, I'd explore whether **C — built-in strategies with optional external plugins** provides enough value to justify introducing it now.

We should also consider whether our independently deployable HTTP services already provide sufficient extensibility, making an additional Python plugin system unnecessary.

*This is a proposed design based on the existing retrieval implementation. No pipeline stages, profiles or alternative algorithms have been implemented or benchmarked.*

> for ease of use i think they should all be installed up front, then spawned and composed

Agreed. I'd go with **preinstalled strategies, explicit registration, and lazy runtime initialization**.

Students should be able to experiment immediately without managing plugins, Python packages or service installations.

## 1. Three distinct lifecycles

| Stage | When | What happens |
|---|---|---|
| Installation | `uv tool install groundly` | Install bundled implementations and dependencies |
| Startup | `groundly start` | Register available capabilities and profiles |
| Execution | On demand | Spawn services, load models and compose pipelines |

Installing a strategy doesn't mean loading it into memory.

```mermaid
flowchart TD
    A[Groundly Installation] --> B[Capability Registry]

    B --> OCR[Extraction strategies]
    B --> CH[Chunking strategies]
    B --> EMB[Embedding strategies]
    B --> RET[Retrieval strategies]
    B --> RR[Reranking strategies]

    P[Selected Profile] --> F[Pipeline Factory]
    B --> F
    F --> E[Executable Pipeline]
```

## 2. Static capability registry

For each service, we maintain an explicit registry of supported implementations.

```python
EXTRACTORS = {
    "docling": DoclingExtractor,
    "markdown": MarkdownExtractor,
}

FUSION_STRATEGIES = {
    "rrf": ReciprocalRankFusion,
    "weighted": WeightedScoreFusion,
}

RETRIEVAL_CHANNELS = {
    "dense": DenseChannel,
    "sparse": SparseChannel,
    "bm25": BM25Channel,
}
```

The production registry would use lazy factories for heavyweight implementations, avoiding expensive imports during startup.

Adding another strategy means implementing its interface, registering it and passing its contract tests.

No external plugin discovery infrastructure is necessary.

## 3. Runtime composition

Suppose a student switches between these profiles during a session.

| Profile | Resources required |
|---|---|
| BM25 | SQLite |
| Dense | SQLite + embedding model |
| Hybrid RRF | SQLite + embedding model |
| Hybrid RRF + reranking | SQLite + embedding model + reranker |
| Alternative weighted fusion | Existing models + different fusion strategy |

The pipeline factory reconstructs the lightweight pipeline configuration while reusing compatible, already-loaded resources.

## 4. Model weights

I'd distinguish installed software from downloaded model weights, given our existing models occupy several gigabytes.

| Resource | Availability |
|---|---|
| Strategy implementations | Installed upfront |
| Computational service code | Installed upfront |
| Python dependencies | Installed upfront |
| Default model weights | Downloaded on first use or explicitly prefetched |
| Alternative model weights | Downloaded when selected |
| Running services | Spawned on demand |
| Loaded models | Reused and evicted when idle |

Students could still prepare everything for offline usage through an explicit model installation command.

## 5. Resulting architecture

| Concern | Decision |
|---|---|
| Strategy registration | Static |
| External plugin system | Deferred |
| Installation | Bundled |
| Pipeline composition | Runtime, profile-driven |
| Service initialization | Lazy |
| Model initialization | Lazy |
| Resource sharing | Within compatible service runtimes |
| Student access | All bundled strategies directly available |

This keeps extension straightforward for us as developers and usage straightforward for students.

---

## Next topic — model and service lifecycle

With everything bundled upfront, memory management becomes increasingly important.

We should decide how aggressively Groundly releases computational resources.

| | A — Per operation | B — Idle timeout | C — Memory-aware eviction |
|---|---|---|---|
| Model reuse | Low | High | High |
| Predictable memory release | High | High | Variable |
| Repeated execution latency | High | Low | Low |
| Implementation complexity | Low | Low | Higher |
| Suitability for experimentation | Moderate | Excellent | Excellent |

I'd lean toward **B initially**, with configurable idle timeouts per service and an explicit manual unload operation. Memory-aware eviction can follow once we have measurements through our observability infrastructure.

*Design only. Bundling future strategies remains subject to dependency compatibility and distribution licensing.*

> B with maybe an optional command for unloading the weights

Agreed. **B — configurable idle timeouts with explicit manual unloading.**

## Resource lifecycle

| Resource | Proposed default |
|---|---|
| Groundly Core | Until explicit shutdown |
| RAG service | 15 minutes idle |
| Embedding model | 10 minutes idle |
| Reranker | 5 minutes idle |
| OCR worker | Release after indexing job |
| MeMo model | 10 minutes idle |
| Sandbox execution | Release after execution |

These defaults are provisional and should be tuned through measurements.

## CLI commands

```bash
groundly models list
groundly models status

groundly models load bge-m3
groundly models unload bge-m3
groundly models unload --all
```

We should clearly distinguish three operations:

| Command | Effect |
|---|---|
| `install` | Download weights to disk |
| `unload` | Release weights from memory, retain downloaded files |
| `uninstall` | Remove downloaded weights from disk |

Unloading an actively used model should defer until its current operations complete. Subsequent requests can reload it automatically.

The UI should expose the same controls through a resource management panel.

## Configuration

```toml
[resources]
service_idle_timeout = 900
model_idle_timeout = 600

[resources.models.bge-reranker]
idle_timeout = 300
```

No memory-pressure monitoring or automatic eviction algorithms initially. Service termination remains available when releasing individual models doesn't reclaim sufficient process memory.

---

## Next discussion — observability

We've now established the computational architecture. I'd move on to the **OpenTelemetry implementation and local trace inspector**, since they'll provide the measurements needed to validate these decisions.

There are three promising approaches.

| | A — Embedded SQLite | B — Local OTel Collector | C — External backend |
|---|---|---|---|
| Additional installation | None beyond bundled dependencies | Collector executable | Separate service |
| Local trace inspector | Custom | Custom | Existing UI |
| Offline operation | Excellent | Excellent | Depends on backend |
| Memory overhead | Low | Moderate | Higher |
| Cross-service tracing | Supported | Native | Native |
| Packaging simplicity | Excellent | Moderate | Lower |

I'm leaning toward **A — OpenTelemetry SDK instrumentation, a local SQLite trace backend and a lightweight integrated inspector**, while retaining optional OTLP export for developers who already use Jaeger, Grafana Tempo or another backend.

This would let students inspect retrieval stages, indexing performance, model loading, HTTP service calls and sandbox executions directly inside Groundly.

*Lifecycle policies are design decisions. Timeout values and actual memory reclamation still require runtime measurements.*

> A best

Agreed. **A — embedded OpenTelemetry with SQLite persistence and an integrated trace inspector.**

No additional services or student configuration required.

## Observability architecture

```mermaid
flowchart TD
    CLI[CLI] --> CORE
    UI[Web UI] --> CORE
    MCP[MCP] --> CORE

    CORE[Groundly Core] --> RAG[RAG Service]
    CORE --> SB[Sandbox Service]
    CORE --> MEM[MeMo Service]

    CORE --> SDK[OTel SDK]
    RAG -->|OTLP HTTP| REC[Embedded OTLP Receiver]
    SB -->|OTLP HTTP| REC
    MEM -->|OTLP HTTP| REC

    SDK --> W[Buffered Trace Writer]
    REC --> W
    W --> DB[(traces.db)]

    DB --> Q[Trace Queries]
    Q --> INS[Integrated Inspector]
```

Core owns `traces.db`. Computational services propagate trace context over HTTP and submit spans to the embedded receiver.

## What we instrument

| Module | Measurements |
|---|---|
| Mediary | Command, query and event duration |
| HTTP | Request latency, status and service calls |
| Indexing | Per-file processing, throughput, failures |
| OCR | Extraction duration and page counts |
| Embeddings | Batch size, inference duration |
| Retrieval | Channel latency, candidate counts, fusion |
| Reranking | Candidate pool and scoring duration |
| Models | Loading, unloading and memory measurements |
| ACP | Agent execution and tool calls |
| Sandbox | Execution duration and resource consumption |

## Integrated trace inspector

An illustrative trace for a search operation:

```text
Search                                      184 ms
├── Validate request                          1 ms
├── RAG HTTP request                        178 ms
│   ├── Encode query                         34 ms
│   ├── Dense retrieval                      12 ms
│   ├── Sparse retrieval                      3 ms
│   ├── BM25 retrieval                        2 ms
│   ├── Reciprocal rank fusion                1 ms
│   ├── Reranking                           119 ms
│   └── Resolve evidence                      4 ms
└── Format response                           5 ms
```

*Illustrative timings.*

Initially, the inspector should support:

- Trace timeline and waterfall.
- Filtering by subject, service, operation and status.
- Span attributes and errors.
- Model loading and unloading events.
- Links between jobs and traces.
- Clearing trace history.

## Operational policies

- Buffered, batched SQLite writes.
- Bounded retention by age and disk usage.
- Telemetry failures never interrupt business operations.
- No document contents, prompts, student answers or source code recorded by default.
- Traces excluded from subject exports.
- Optional external OTLP export for future use.

---

## Next decision — observability depth

Given the research aspect of Groundly, we should consider how far to take instrumentation.

| | A — Traces | B — Traces + metrics | C — Traces + metrics + structured logs |
|---|---|---|---|
| Request waterfall | ✅ | ✅ | ✅ |
| Retrieval stage timings | ✅ | ✅ | ✅ |
| Memory history | Limited | ✅ | ✅ |
| Throughput trends | Derived | ✅ | ✅ |
| Resource utilization | Limited | ✅ | ✅ |
| Correlated diagnostic logs | — | — | ✅ |
| Storage complexity | Low | Moderate | Higher |

**I'd recommend B**, retaining standard Python structured logging with trace and span identifiers for correlation.

This gives us the measurements needed for comparing RAG implementations, memory consumption and indexing performance without building an entire local logging platform.

*Architecture decision only. No instrumentation or trace storage has been implemented yet.*

> what do structured logs offer extra?

Structured logs provide **detailed, searchable records of what happened inside an operation**, complementing traces and metrics.

| Signal | Question it answers |
|---|---|
| Traces | Where was time spent? |
| Metrics | How is performance changing over time? |
| Structured logs | What happened, and why? |

## Example — indexing a PDF

### Trace

```text
IndexMaterial                         8.42 s
├── ExtractDocument                   6.10 s
├── ChunkDocument                     0.12 s
├── GenerateEmbeddings                2.01 s
└── PersistIndex                      0.19 s
```

### Metrics

```text
Peak memory:          2.4 GB
Pages processed:      48
Chunks generated:     193
Embedding throughput: 96 chunks/s
```

### Structured logs

```json
{
  "level": "warning",
  "event": "ocr_fallback",
  "material_id": "material-17",
  "page": 12,
  "reason": "insufficient_text_layer",
  "engine": "rapidocr",
  "trace_id": "abc123"
}
```

```json
{
  "level": "info",
  "event": "embedding_batch_reduced",
  "previous_size": 32,
  "new_size": 16,
  "reason": "memory_pressure",
  "trace_id": "abc123"
}
```

*Illustrative events.*

The trace reveals that extraction took six seconds. The logs explain that OCR fallback occurred and why.

## Where Groundly would benefit

| Scenario | Additional information from logs |
|---|---|
| OCR | Why particular pages required fallback |
| RAG | Why a candidate was excluded |
| Verification | Which validation rule rejected a question |
| ACP | Why a tool invocation failed |
| Sandbox | Why execution was terminated |
| Indexing | Why a file was skipped |
| Worker management | Why a service restarted |
| Model lifecycle | Why a model was unloaded |

Structured fields also allow filtering across unrelated executions, such as finding every OCR fallback across a semester's materials.

## What C adds over B

We can already produce structured logs under B. The difference is whether we integrate them into the observability platform.

| Feature | B — Standard structured logging | C — Integrated OTel logs |
|---|:---:|:---:|
| Structured log records | ✅ | ✅ |
| Trace ID correlation | ✅ | ✅ |
| Terminal and file output | ✅ | ✅ |
| Searchable logs inside Groundly | — | ✅ |
| Logs alongside trace waterfall | — | ✅ |
| Cross-service log aggregation | Manual | ✅ |
| Unified retention controls | — | ✅ |
| Additional database storage | Minimal | Higher |

## My recommendation

Given that we're already building a custom inspector and SQLite backend, **C becomes quite attractive**.

I'd keep it lightweight:

- Python standard `logging` with structured attributes.
- OTel correlation across services.
- Persist `INFO`, `WARNING` and `ERROR` records.
- Enable `DEBUG` selectively.
- Display correlated logs inside the trace inspector.
- Use bounded retention and redact sensitive content.

We could also use **OTel span events** for important decisions made during an operation, reducing the need to persist verbose logs.

For a thesis project, being able to inspect *why* two pipelines produced different behavior alongside their performance measurements could be particularly valuable.

> lets go with C then

Agreed. **C — traces, metrics and structured logs integrated into Groundly's local observability platform.**

## Final observability architecture

```mermaid
flowchart TD
    CORE[Groundly Core] --> SDK[OpenTelemetry SDK]
    RAG[RAG Service] --> OTLP[Embedded OTLP Receiver]
    MEM[MeMo Service] --> OTLP
    SB[Sandbox Service] --> OTLP

    SDK --> W[Buffered Writer]
    OTLP --> W

    W --> DB[(observability.db)]

    DB --> T[Trace Inspector]
    DB --> M[Metrics Dashboard]
    DB --> L[Log Explorer]
```

I'd rename `traces.db` to `observability.db` to reflect its expanded responsibility.

| Signal | Purpose |
|---|---|
| Traces | Execution flow and latency |
| Metrics | Resource utilization and performance trends |
| Structured logs | Diagnostic details and decision reasoning |
| Span events | Significant moments within an operation |

### Implementation decisions

- OpenTelemetry SDK across services.
- Embedded OTLP HTTP receiver.
- Standard Python logging with OTel integration.
- SQLite with batched writes.
- Cross-service trace and span correlation.
- Configurable retention and storage limits.
- Debug logging enabled on demand.
- Sensitive content excluded by default.
- Optional external OTLP export.
- No separate observability infrastructure.

The integrated inspector can eventually become a useful research tool for students comparing knowledge representations.

---

## Architecture progress

We've now covered most of the backend architecture.

| Area | Status |
|---|---|
| Application architecture | ✅ Decided |
| Module boundaries and interfaces | ✅ Decided |
| CQRS and Mediary | ✅ Decided |
| Dishka dependency injection | ✅ Decided |
| Persistence and transactions | ✅ Decided |
| Domain events | ✅ Decided |
| Background jobs | ✅ Decided |
| HTTP computational services | ✅ Decided |
| Packaging and installation | ✅ Decided |
| Source and representation ownership | ✅ Decided |
| Evidence persistence | ✅ Decided |
| Composable RAG pipelines | ✅ Decided |
| Model lifecycle | ✅ Decided |
| Observability | ✅ Decided |
| Frontend architecture | Next |
| Architecture enforcement | Pending |
| Testing and migration strategy | Pending |

## Next topic — frontend architecture

I'd like to return to the original motivation behind this discussion, particularly cleaning up our web implementation.

With the expanded scope, our student-facing application will eventually contain:

- Subject management and source explorer.
- Knowledge representation management.
- Topic maps and question banks.
- Assessments and student progress.
- ACP agent sessions.
- Code sandbox and programming exercises.
- Retrieval playground and experiment comparisons.
- Background job management.
- Observability inspector.
- Model and service management.

We should examine whether our current Svelte 5 architecture can accommodate these features cleanly, how to separate feature modules, and whether we should introduce a more formal approach to frontend state management, routing, API generation and component organization.

I'd start with an architecture review of the existing frontend before evaluating alternatives.

*All decisions remain at the design stage. No production files have been modified.*

> lets start, keep in mind, im open to a lot of other alternatives, with a focus on extensibility and overall simplicity

<details><summary>2 previous messages</summary>

> I’ll start with the current Svelte app and trace how navigation, data and live updates fit together. Then I’ll compare a few alternatives using the same feature, so we can see which ones would actually make Groundly simpler to extend.
>
> The checkout is now on `feat/provider-usage-quota`. I reviewed that branch and left the local schema changes untouched. All 157 frontend tests passed, though jsdom reported gaps around browser navigation and canvas rendering. The main issue I found is how much work a few views and stores own.
</details>

# Frontend architecture review

I'd approach this with a relatively open mind. Groundly's frontend is evolving from a course browser into a local learning platform with experimentation, programming exercises, knowledge management and developer-oriented tooling.

We should evaluate the architecture against that future scope.

My initial impression is that **our current Svelte stack is capable of supporting that evolution, but our frontend organization needs substantial improvement.** There are also some compelling alternatives worth investigating before committing to it.

---

# 1. Current implementation

We're currently using:

| Concern | Technology |
|---|---|
| Framework | Svelte 5 |
| Language | TypeScript |
| Build tooling | Vite+ |
| Routing | sv-router |
| Server state | TanStack Svelte Query |
| Client state | Svelte runes |
| API contracts | OpenAPI-generated TypeScript |
| HTTP client | openapi-fetch |
| Streaming | Native EventSource / SSE |
| Styling | Tailwind CSS 4 |
| UI primitives | Bits UI |
| Icons | Lucide |
| Testing | Vitest + jsdom |

I reviewed the current `feat/provider-usage-quota` checkout and ran the frontend test suite.

| Measurement | Result |
|---|---:|
| Application source, excluding tests and generated schema | 6,412 LOC |
| Test suites | 18 |
| Tests | 157 passed |
| Existing compiled JS | 433 KB |
| Existing compiled CSS | 43 KB |

The project is still small enough that changing frameworks is a realistic option.

## Current structure

```text
web/src/
├── App.svelte
├── main.ts
├── app.css
└── lib/
    ├── api/
    ├── components/
    ├── routes/
    ├── views/
    ├── activity.svelte.ts
    ├── auth.svelte.ts
    ├── run.svelte.ts
    ├── run-selection.svelte.ts
    ├── router.ts
    ├── theme.svelte.ts
    └── time.ts
```

This structure works well for a small application. Its main weakness is that it organizes most code by technical category.

As we introduce more functionality, each feature becomes distributed across several unrelated directories.

---

# 2. Current architectural problems

## A. Files owning too many responsibilities

These are the most important refactoring targets.

| File | LOC | Responsibilities |
|---|---:|---|
| [run.svelte.ts](web/src/lib/run.svelte.ts) | 717 | SSE, reconnection, queue, cancellation, lifecycle, cache invalidation |
| [TestView.svelte](web/src/lib/views/TestView.svelte) | 641 | Assessment session, persistence, navigation, validation, submission, rendering |
| [TreeView.svelte](web/src/lib/views/TreeView.svelte) | 493 | Topic tree, progress, selection, panel behavior, agent integration |
| [RunAction.svelte](web/src/lib/components/RunAction.svelte) | 314 | Provider selection, availability, execution, keyboard interaction |
| [SubjectsView.svelte](web/src/lib/views/SubjectsView.svelte) | 296 | Subject listing and management |
| [ResultView.svelte](web/src/lib/views/ResultView.svelte) | 263 | Results, review and agent actions |
| [RestoreDialog.svelte](web/src/lib/components/RestoreDialog.svelte) | 220 | Restore workflow and presentation |
| [run-selection.svelte.ts](web/src/lib/run-selection.svelte.ts) | 196 | Provider and profile selection |
| [router.ts](web/src/lib/router.ts) | 192 | Routing, URL validation, navigation interception |
| [DevicesCard.svelte](web/src/lib/components/DevicesCard.svelte) | 189 | Device management |

The three largest files account for approximately **29% of the application source**.

LOC is a useful indicator here because those files also contain several independently changing responsibilities.

### Example — assessment functionality

```mermaid
flowchart TD
    T[TestView.svelte] --> F[Fetch questions]
    T --> P[Persist session]
    T --> A[Manage answers]
    T --> V[Validate answers]
    T --> N[Question navigation]
    T --> K[Keyboard shortcuts]
    T --> S[Submit assessment]
    T --> C[Invalidate cache]
    T --> R[Render interface]
```

Now imagine adding:

- Programming questions.
- Timed assessments.
- Matching exercises.
- Multiple exercise environments.
- Adaptive testing.
- Saved programming submissions.
- Different grading and feedback mechanisms.

Extending `TestView.svelte` directly would quickly become difficult.

---

## B. Routing is more complicated than it should be

Our [router.ts](web/src/lib/router.ts) currently handles:

- Route registration.
- Parameter validation.
- Malformed URL encoding.
- Redirects.
- Navigation interception.
- Material download exceptions.
- Browser click interception.

There is also a circular dependency involving the router, assessment route and assessment view.

```text
router.ts
    ↓
SubjectTestRoute.svelte
    ↓
TestView.svelte
    ↓
router.ts
```

Additionally, [App.svelte](web/src/App.svelte) manually determines breadcrumbs based on the active route.

FastAPI separately declares the supported frontend page paths in [app.py](groundly/web/app.py).

Consequently, introducing a new page can involve changes across the frontend router, application shell and Python server.

I'd prefer an architecture where adding a page primarily requires implementing and registering that page.

---

## C. Server state and application state overlap

We already have TanStack Query, which is an excellent foundation.

However, we also have custom stores coordinating server state, event streams, network requests and cache invalidation.

The most obvious example is `run.svelte.ts`.

For the proposed background job architecture, we should explicitly distinguish:

| State category | Example | Preferred owner |
|---|---|---|
| Server state | Subjects, attempts, jobs | TanStack Query |
| Navigation state | Subject, active tab, filters | URL |
| Local component state | Dropdown, modal, focus | Framework reactivity |
| Feature state | Active assessment session | Feature-specific controller |
| Streaming state | Agent tokens, job progress | Dedicated stream adapter |
| Persistent preferences | Theme, selected profile | Preference storage |
| Application session | Authentication, pairing | Application-level context |

This could eliminate the need for a heavyweight global state management library.

---

## D. Components are becoming business-aware

Our generic `components/` directory contains both genuine reusable UI elements and components with significant knowledge of application behavior.

For example, `RunAction.svelte` knows about agent providers, execution availability, profile selection and launching runs.

I'd distinguish three categories.

```text
Shared UI
    Button
    Card
    Dialog
    Dropdown
    DataTable

Feature components
    ProviderSelector
    QuestionEditor
    RetrievalProfileSelector
    MaterialBrowser

Pages
    SubjectPage
    AssessmentPage
    RetrievalPlaygroundPage
    TraceInspectorPage
```

Shared UI should have no dependency on Groundly's business modules or HTTP API.

---

## E. The current build assumes a small application

Our [vite.config.ts](web/vite.config.ts) currently generates a single JavaScript IIFE and a single CSS bundle.

That is convenient for distribution today.

Future features could introduce substantial frontend dependencies:

| Feature | Potential dependency |
|---|---|
| Code sandbox | CodeMirror or Monaco |
| Knowledge graph | Cytoscape, Sigma or similar |
| Trace waterfall | Visualization library |
| Experiment comparison | Charting library |
| Source explorer | Virtualized tree |
| RAG configuration | Complex forms |
| Document viewer | PDF.js |

Students opening a simple quiz shouldn't have to download and initialize all of these capabilities.

**Route-level lazy loading and feature-level code splitting should become architectural requirements.**

That implies revisiting how FastAPI serves the generated frontend assets.

---

# 3. What our future frontend needs to support

I'd organize the anticipated product into these feature areas.

```mermaid
flowchart TD
    APP[Groundly Application]

    APP --> KNOW[Knowledge]
    APP --> STUDY[Study]
    APP --> EXP[Experimentation]
    APP --> SYS[System]

    KNOW --> SUB[Subjects]
    KNOW --> SRC[Source Explorer]
    KNOW --> REP[Representations]
    KNOW --> MAP[Topic Maps]

    STUDY --> QB[Question Bank]
    STUDY --> TEST[Assessments]
    STUDY --> PROG[Progress]
    STUDY --> CODE[Programming Exercises]

    EXP --> RAG[Retrieval Playground]
    EXP --> COMP[Experiment Comparison]
    EXP --> GRAPH[Code Graph]

    SYS --> ACP[Agent Sessions]
    SYS --> JOB[Background Jobs]
    SYS --> OBS[Observability]
    SYS --> MOD[Model Management]
    SYS --> SET[Settings]
```

These are conceptual feature areas. We don't necessarily need each to become a separate navigation destination.

The key is that each should be independently developable.

---

# 4. Framework alternatives

I would seriously consider four approaches.

## A — Svelte 5 SPA with feature-based architecture

Keep our current framework and most existing dependencies.

```text
Svelte 5
├── Vite+
├── Client-side router
├── TanStack Query
├── Bits UI
├── Tailwind
└── OpenAPI client
```

### Advantages

- Maximum reuse of existing code.
- Concise components.
- Built-in reactive primitives.
- Excellent fit for a locally hosted SPA.
- Straightforward Python distribution.
- No additional frontend server.

### Disadvantages

- We establish our own application conventions.
- Routing and layouts require deliberate organization.
- A smaller selection of some specialized UI libraries compared with React.

Svelte's runes also allow reactive logic to be extracted into ordinary `.svelte.ts` modules, which fits our controller-oriented refactoring. [Svelte state documentation](https://svelte.dev/docs/svelte/stores)

**Groundly fit:** Very good.

---

## B — SvelteKit with static SPA output

Keep Svelte while adopting its application framework.

```text
SvelteKit
├── File-based routing
├── Nested layouts
├── Static adapter
├── TanStack Query
├── Bits UI
├── Tailwind
└── OpenAPI client
```

The application would still compile to static assets served by FastAPI.

A hypothetical route structure:

```text
src/routes/
├── +layout.svelte
├── +page.svelte
├── subjects/
│   └── [subject]/
│       ├── +layout.svelte
│       ├── +page.svelte
│       ├── sources/
│       │   └── +page.svelte
│       ├── assessments/
│       │   └── +page.svelte
│       └── experiments/
│           └── +page.svelte
├── jobs/
│   └── +page.svelte
├── observability/
│   └── +page.svelte
└── settings/
    └── +page.svelte
```

### Advantages

- Standardized routing conventions.
- Nested layouts.
- Route-level code splitting.
- Navigation lifecycle management.
- Error boundaries and route loading conventions.
- Reuse of existing Svelte components.
- Static deployment remains possible.

### Disadvantages

- More framework conventions.
- Some SvelteKit capabilities would remain unused.
- Requires adapting static asset serving and fallback routing.
- Potential overlap between SvelteKit data loading and TanStack Query.

SvelteKit explicitly supports client-rendered SPAs through its static adapter and fallback-page configuration. [SvelteKit SPA documentation](https://svelte.dev/docs/kit/single-page-apps)

**Groundly fit:** Excellent, and probably my initial favorite.

---

## C — Vue 3 with Vue Router

A serious alternative if we're open to a frontend rewrite.

```text
Vue 3
├── Vite
├── Vue Router
├── TanStack Vue Query
├── Optional Pinia
├── Reka UI
├── Tailwind
└── OpenAPI client
```

### Advantages

- Composition API maps naturally to feature-specific controllers.
- Official routing solution.
- Established application organization patterns.
- Straightforward reactive state.
- Extensive component ecosystem.
- Static SPA deployment.

Vue Router provides explicit support for lazy-loaded routes. [Vue Router documentation](https://router.vuejs.org/guide/advanced/lazy-loading.html)

### Disadvantages

- Rewrite existing Svelte components.
- Rewrite framework-specific tests.
- Replace Bits UI integrations.
- Introduce another learning and maintenance burden.
- Limited immediate benefit for our existing codebase.

**Groundly fit:** Excellent for a greenfield application. Less compelling given the existing implementation.

---

## D — React with TanStack Router

The most ecosystem-oriented alternative.

```text
React
├── Vite
├── TanStack Router
├── TanStack Query
├── Optional Zustand
├── shadcn/ui
├── Tailwind
└── OpenAPI client
```

### Advantages

- Extensive ecosystem for advanced interfaces.
- Strong routing and URL-state capabilities.
- Good fit for complex dashboards and experimentation tools.
- Broad ecosystem for code editors, graphs, tables and visualizations.
- TanStack Router and Query integration.

Typed search parameters are particularly attractive for reproducible experiment configurations. [TanStack Router search parameters](https://tanstack.com/router/latest/docs/guide/search-params)

### Disadvantages

- Full component rewrite.
- More decisions around state, effects and rendering.
- Greater opportunity to accumulate dependencies.
- Requires discipline to maintain simplicity.

**Groundly fit:** Particularly attractive if Groundly becomes heavily focused on interactive developer tooling and research dashboards.

---

# 5. Preliminary comparison

These are qualitative assessments based on Groundly's requirements.

| Criterion | Svelte SPA | SvelteKit | Vue 3 | React + TanStack |
|---|---|---|---|---|
| Existing code reuse | Excellent | Excellent | Low | Low |
| Component simplicity | Excellent | Excellent | Excellent | Good |
| Routing conventions | Good | Excellent | Excellent | Excellent |
| Feature extensibility | Excellent | Excellent | Excellent | Excellent |
| Typed URL state | Moderate | Good | Good | Excellent |
| Advanced UI ecosystem | Good | Good | Very good | Excellent |
| Static Python distribution | Excellent | Very good | Excellent | Excellent |
| Future Tauri integration | Excellent | Very good | Excellent | Excellent |
| Initial refactoring effort | Low | Moderate | High | High |
| Architectural conventions | Self-defined | Strong | Strong | Configurable |
| Dependency simplicity | Excellent | Very good | Very good | Good |

I wouldn't introduce Next.js, Nuxt's server runtime, Angular or a microfrontend architecture at this stage. Groundly already has a dedicated Python server, and the frontend doesn't currently require server-side rendering or independent frontend deployments.

---

# 6. The architecture I'd adopt regardless of framework

I think this decision is actually more important than the framework choice.

**A feature-based modular frontend with a small shared infrastructure layer.**

```text
web/src/
├── app/
│   ├── shell/
│   ├── navigation/
│   ├── providers/
│   └── session/
│
├── features/
│   ├── subjects/
│   ├── sources/
│   ├── knowledge/
│   ├── assessments/
│   ├── progress/
│   ├── agents/
│   ├── jobs/
│   ├── retrieval/
│   ├── experiments/
│   ├── sandbox/
│   ├── observability/
│   └── settings/
│
├── shared/
│   ├── api/
│   ├── streaming/
│   ├── ui/
│   ├── formatting/
│   └── utilities/
│
└── routes/
```

We would create features as needed.

An individual feature might look like this:

```text
features/assessments/
├── api/
│   ├── queries.ts
│   └── mutations.ts
├── model/
│   ├── session.svelte.ts
│   ├── answers.ts
│   └── persistence.ts
├── components/
│   ├── QuestionCard.svelte
│   ├── AnswerOptions.svelte
│   ├── OpenAnswer.svelte
│   ├── QuestionNavigator.svelte
│   └── SubmitDialog.svelte
├── AssessmentPage.svelte
└── index.ts
```

The current 641-line `TestView.svelte` could be decomposed naturally into those responsibilities.

### Dependency direction

```mermaid
flowchart TD
    R[Routes and App Shell] --> F[Feature Modules]
    F --> API[Shared API Client]
    F --> UI[Shared UI Primitives]
    F --> ST[Streaming Infrastructure]
    API --> GEN[Generated Contracts]
```

Features expose small public interfaces. Internal implementation details remain within their respective features.

I would enforce these boundaries automatically through linting and architecture checks, much like our backend.

However, I wouldn't replicate the full backend domain/application/infrastructure layering in every frontend feature. That would add significant friction for relatively simple UI functionality.

---

# 7. A concrete extensibility test

Suppose we want to introduce the future observability inspector.

Ideally, implementing it should involve:

```text
features/observability/
├── api/
│   ├── traces.ts
│   ├── metrics.ts
│   └── logs.ts
├── model/
│   └── filters.ts
├── components/
│   ├── TraceWaterfall.svelte
│   ├── SpanDetails.svelte
│   ├── MetricsChart.svelte
│   └── LogExplorer.svelte
└── ObservabilityPage.svelte
```

Plus:

- Register its route.
- Add a navigation entry.
- Regenerate the API types.
- Add its tests.

It shouldn't require modifying assessment logic, agent session stores or subject management.

The visualization dependencies should load when the inspector is opened.

That's the kind of extensibility I'd optimize for.

---

# My initial recommendation

I'd shortlist three options for deeper evaluation.

| Option | Direction |
|---|---|
| **A** | Retain Svelte 5 SPA, reorganize features and improve routing |
| **B** | Adopt SvelteKit static SPA with feature-based modules |
| **C** | Move to React with TanStack Router and Query for its broader ecosystem |

Vue remains a credible option, although its benefits would need to justify replacing our existing Svelte implementation.

**I'm currently leaning toward B — SvelteKit**, because it could give us standardized application structure while retaining much of our current code.

However, I'd investigate A versus B particularly carefully. Our existing router already supports lazy imports, and a well-organized Svelte SPA might achieve nearly everything we need with fewer conventions and dependencies.

The next comparison should examine how each handles:

- Adding new feature modules.
- Nested subject layouts.
- URL-based experiment configurations.
- Persistent assessment sessions.
- Background job streaming.
- Generated API clients.
- Lazy-loaded code editors and visualizations.
- FastAPI static distribution and future Tauri packaging.

That should tell us whether adopting a larger frontend framework actually reduces complexity.

*Review only. All 157 frontend tests passed, with jsdom warnings for unsupported navigation and canvas behavior. I haven't run browser-level tests or benchmarked alternative frameworks. No source files were changed.*

> id keep svelte for its simple reactivity, so sveltekit would be an upgrade even if we dont use all its features

<details><summary>1 previous message</summary>

> I’ll check how SvelteKit’s static build would fit Groundly’s FastAPI routes, pairing flow and Python package, then sketch the smallest setup that gives us the routing benefits.
</details>

Agreed. **SvelteKit with Svelte 5, deployed as a static SPA**, is a sensible upgrade for Groundly.

We retain Svelte's simple reactivity and gain an application framework that handles routing, layouts, navigation and code splitting.

# 1. SvelteKit's role in Groundly

```mermaid
flowchart TB
    subgraph Frontend["SvelteKit SPA"]
        R[File-based routing]
        L[Nested layouts]
        F[Feature modules]
        Q[TanStack Query]
        S[Svelte 5 reactivity]
        A[Generated API client]

        R --> L --> F
        F --> Q --> A
        F --> S
    end

    A -->|HTTP + SSE| API[FastAPI]
    API --> M[Mediary]
    M --> B[Business modules]
```

FastAPI remains our only application server. SvelteKit produces static assets during the build.

Students won't need a Node.js runtime to use Groundly. [SvelteKit static SPA documentation](https://svelte.dev/docs/kit/single-page-apps)

## Features we'll use

| SvelteKit feature | Decision |
|---|---|
| File-based routing | ✅ |
| Nested layouts | ✅ |
| Route-level code splitting | ✅ |
| Navigation lifecycle | ✅ |
| URL parameters | ✅ |
| Error boundaries | ✅ |
| Static adapter | ✅ |
| Server-side rendering | Disabled |
| Server endpoints | Unnecessary |
| Server form actions | Unnecessary |
| Node.js application server | Unnecessary |

For data fetching, I'd initially retain TanStack Query, keeping SvelteKit responsible for navigation and page composition.

---

# 2. Proposed routing structure

```text
src/routes/
├── +layout.svelte
├── +layout.ts
├── +error.svelte
├── +page.svelte
│
├── pair/
│   └── +page.svelte
│
├── s/[subject]/
│   ├── +layout.svelte
│   ├── +page.svelte
│   ├── sources/
│   │   └── +page.svelte
│   ├── representations/
│   │   └── +page.svelte
│   ├── questions/
│   │   └── +page.svelte
│   ├── test/
│   │   └── +page.svelte
│   ├── attempts/[id]/
│   │   └── +page.svelte
│   ├── progress/
│   │   └── +page.svelte
│   ├── playground/
│   │   └── +page.svelte
│   └── exercises/
│       └── [id]/
│           └── +page.svelte
│
├── jobs/
│   └── +page.svelte
├── observability/
│   ├── +layout.svelte
│   ├── traces/
│   ├── metrics/
│   └── logs/
└── settings/
    ├── +layout.svelte
    ├── models/
    ├── agents/
    └── devices/
```

This also preserves the existing `/s/...` URL structure.

Nested layouts are particularly useful here.

```text
Application layout
├── Authentication
├── Global navigation
├── Theme
├── Background activity
└── Subject layout
    ├── Subject identity
    ├── Subject navigation
    ├── Active representation
    └── Individual feature page
```

The subject layout can persist while navigating between the topic map, assessments, sources and experimentation tools.

---

# 3. What disappears from our existing code

| Current implementation | Replacement |
|---|---|
| `sv-router` | SvelteKit router |
| Custom route registration | Filesystem routes |
| Route wrapper components | `+page.svelte` |
| Manual SPA mounting | SvelteKit bootstrap |
| Custom navigation interception | SvelteKit navigation APIs |
| Single JS bundle configuration | Framework-managed chunks |
| Route-specific breadcrumb conditions | Nested layouts and page metadata |

Some application-specific behavior still needs preserving, particularly pairing, malformed URLs, material downloads and subject-aware 404 responses.

We also need to accommodate SvelteKit's generated bootstrap scripts within Groundly's existing [Content Security Policy](groundly/web/app.py#L128), without weakening it.

---

# 4. Updated frontend stack

| Concern | Technology |
|---|---|
| Framework | Svelte 5 |
| Application framework | SvelteKit |
| Deployment | Static SPA |
| Language | TypeScript |
| Server state | TanStack Svelte Query |
| Reactive state | Svelte runes |
| API contract | OpenAPI |
| API client | openapi-fetch |
| Streaming | SSE |
| Styling | Tailwind CSS |
| Accessible primitives | Bits UI |
| Icons | Lucide |
| Build tooling | Vite-compatible tooling |
| Backend | FastAPI |

---

# 5. Next decision — frontend module architecture

Now that we've chosen SvelteKit, I'd like to compare three ways of organizing the application.

## A — Route-centric architecture

Keep functionality close to its corresponding route.

```text
routes/s/[subject]/test/
├── +page.svelte
├── QuestionCard.svelte
├── AnswerOptions.svelte
├── session.svelte.ts
└── queries.ts
```

Very simple, but sharing functionality between routes becomes less natural.

## B — Feature-based architecture

Routes compose independently organized features.

```text
routes/
└── s/[subject]/test/
    └── +page.svelte

lib/
├── features/
│   └── assessments/
│       ├── api/
│       ├── model/
│       ├── components/
│       └── index.ts
└── shared/
    ├── api/
    └── ui/
```

Good separation and straightforward extensibility.

## C — Feature-Sliced Design (FSD)

A more formal frontend architecture with prescribed dependency layers.

```text
lib/
├── app/
├── pages/
├── widgets/
├── features/
├── entities/
└── shared/
```

Potentially useful for enforcing boundaries across a larger application, although it introduces additional architectural concepts.

| Criterion | A | B | C |
|---|---|---|---|
| Simplicity | Excellent | Very good | Moderate |
| Extensibility | Moderate | Excellent | Excellent |
| Reusability | Moderate | Excellent | Excellent |
| Boundary enforcement | Limited | Good | Strong |
| Boilerplate | Minimal | Low | Higher |
| Learning curve | Low | Low | Higher |

**I'm leaning toward B**, potentially borrowing selected conventions from Feature-Sliced Design.

Given our backend emphasis on enforced module boundaries, I'd like to explore how far we should take the same philosophy on the frontend while retaining Svelte's simplicity.

*The SvelteKit decision is architectural. No migration has been performed. Static packaging, CSP compatibility and existing browser navigation behavior still require validation.*

> lets go with B

Agreed. **B — feature-based frontend architecture with thin SvelteKit routes and enforced module boundaries.**

## 1. Target structure

```text
apps/web/src/
├── routes/                     # Navigation and page composition
│   ├── +layout.svelte
│   ├── +page.svelte
│   ├── s/[subject]/
│   ├── jobs/
│   ├── observability/
│   └── settings/
│
└── lib/
    ├── app/                    # Application-wide concerns
    │   ├── shell/
    │   ├── navigation/
    │   ├── session/
    │   └── providers/
    │
    ├── features/
    │   ├── subjects/
    │   ├── sources/
    │   ├── knowledge/
    │   ├── assessments/
    │   ├── progress/
    │   ├── agents/
    │   ├── jobs/
    │   ├── retrieval/
    │   ├── experiments/
    │   ├── sandbox/
    │   └── observability/
    │
    └── shared/
        ├── api/
        ├── ui/
        ├── streaming/
        ├── formatting/
        └── utilities/
```

Each feature contains only the directories it needs.

## 2. Feature anatomy

Using assessments as an example:

```text
assessments/
├── api/
│   ├── queries.ts
│   └── mutations.ts
├── model/
│   ├── session.svelte.ts
│   ├── answers.ts
│   └── persistence.ts
├── components/
│   ├── QuestionCard.svelte
│   ├── AnswerOptions.svelte
│   ├── OpenAnswer.svelte
│   └── QuestionNavigator.svelte
├── AssessmentPage.svelte
├── index.ts
└── __tests__/
```

Its `index.ts` defines the public interface available to other features and routes.

## 3. Architectural rules

| Rule | Enforcement |
|---|---|
| Routes handle navigation and composition | Convention and review |
| Features own their application logic | Module boundaries |
| Cross-feature imports use public interfaces | Static analysis |
| Shared UI contains no business logic | Import restrictions |
| HTTP calls live in feature API modules | Import restrictions |
| Shared infrastructure cannot depend on features | Static analysis |
| Circular dependencies are prohibited | CI checks |

This gives us architectural consistency with the Python backend without reproducing all its layers.

---

# Next decision — frontend state management

This is where I'd focus next, particularly given the complexity of our existing 717-line `run.svelte.ts` and 641-line `TestView.svelte`.

We have three interesting approaches.

### A — Native Svelte reactivity

Use `$state`, `$derived`, `$effect` and reactive `.svelte.ts` modules for everything, including server data.

### B — TanStack Query + Svelte runes

Separate state according to ownership.

| State | Owner |
|---|---|
| Subjects, questions, progress | TanStack Query |
| Jobs and service status | TanStack Query |
| Live streaming | Dedicated SSE adapters |
| Assessment session | Reactive feature controller |
| Selected filters and tabs | URL |
| Dialogs and temporary interactions | Component runes |
| Authentication and theme | Application context |

### C — TanStack Query + Svelte runes + state machines

Introduce an explicit state machine library such as XState for complex workflows.

Potential candidates include:

- Assessment sessions.
- Agent execution and reconnection.
- Indexing workflows.
- Programming submissions.
- Import and restore operations.
- Multi-stage experimental configuration.

| Criterion | A | B | C |
|---|---|---|---|
| Simplicity | High initially | High | Moderate |
| Server synchronization | Manual | Built-in | Built-in |
| Complex workflow management | Manual | Explicit controllers | Formal state machines |
| Testing transitions | Moderate | Good | Excellent |
| Additional dependencies | None | Already installed | XState |
| Extensibility | Moderate | High | High |

**I'd initially favor B**, but I think investigating state machines is worthwhile before deciding. Our agent execution and assessment workflows already exhibit enough lifecycle complexity that explicit state transitions could simplify their implementation considerably.

*The frontend organization is settled at the design level. No migration or source changes have been performed.*

> lets stay on B

Agreed. **B — TanStack Query + Svelte 5 runes**, without an additional state management library.

## State ownership

| State | Owner |
|---|---|
| Server data and caching | TanStack Query |
| Server mutations | TanStack Query |
| Live events and progress | SSE adapters |
| Feature-specific workflows | Reactive `.svelte.ts` controllers |
| Component interactions | `$state` and `$derived` |
| Navigation, filters and selections | SvelteKit URL state |
| Authentication and session | Application context |
| Persistent preferences | Dedicated storage adapters |

For complex workflows, we'll use explicit TypeScript discriminated unions where appropriate.

```typescript
type AssessmentState =
  | { status: "loading" }
  | { status: "answering"; session: Session }
  | { status: "submitting"; session: Session }
  | { status: "completed"; attemptId: number }
  | { status: "failed"; error: string };
```

This gives us type-safe transitions without introducing XState.

## Frontend decisions so far

| Concern | Decision |
|---|---|
| Framework | Svelte 5 |
| Application framework | SvelteKit |
| Deployment | Static SPA |
| Architecture | Feature-based |
| Boundaries | Enforced |
| Server state | TanStack Query |
| Client state | Svelte runes |
| API contracts | OpenAPI |
| Streaming | SSE |

---

## Next decision — component library and design system

We're currently using Tailwind CSS, Bits UI, Lucide and custom components.

Given the future requirements for data tables, trace timelines, code editors, graphs, configuration forms and experiment dashboards, I'd investigate four approaches.

| | Approach | Main advantage |
|---|---|---|
| **A** | Tailwind + Bits UI + custom components | Maximum design control |
| **B** | shadcn-svelte | Extensive source-owned component collection |
| **C** | Complete component library such as Skeleton | Faster initial development |
| **D** | Hybrid — shadcn-svelte foundation with custom domain components | Extensibility and consistency |

I'm leaning toward **D**. We could retain Groundly's visual identity while reducing the amount of time spent maintaining generic controls, dialogs, tables and accessibility behavior.

I'd also investigate which specialized libraries would complement it for:
- Code editing and syntax highlighting.
- Knowledge graph visualization.
- Experiment charts.
- Trace waterfalls.
- Virtualized source trees.
- Advanced data tables.

The goal would be a cohesive frontend with minimal overlapping dependencies and lazy loading for heavyweight features.

*Design decisions only. No additional libraries have been installed.*

> lets go with D

Agreed. **D — shadcn-svelte foundation with custom Groundly components.**

We'll retain Tailwind CSS, Bits UI and Lucide where appropriate, adopting shadcn-svelte components selectively while preserving Groundly's visual identity.

## Component architecture

```text
lib/
├── shared/
│   └── ui/
│       ├── button/
│       ├── dialog/
│       ├── dropdown-menu/
│       ├── input/
│       ├── tabs/
│       ├── tooltip/
│       └── data-table/
│
└── features/
    ├── assessments/components/
    │   ├── QuestionCard.svelte
    │   └── AnswerNavigator.svelte
    ├── retrieval/components/
    │   ├── PipelineEditor.svelte
    │   └── RankingComparison.svelte
    └── observability/components/
        ├── TraceWaterfall.svelte
        └── SpanInspector.svelte
```

### Design system principles

- Source-owned UI components.
- Centralized design tokens and theme variables.
- Consistent accessibility and keyboard navigation.
- Shared components independent of business logic.
- Feature-owned domain components.
- Lazy loading for heavyweight visualizations.
- Install components as needed.

---

## Next discussion — specialized frontend libraries

Before finalizing the frontend architecture, I'd investigate the following categories.

| Capability | Candidates |
|---|---|
| Code editor | CodeMirror 6, Monaco |
| Syntax highlighting | Shiki, highlight.js |
| Charts and experiments | LayerChart, Apache ECharts, uPlot |
| Knowledge graphs | Cytoscape.js, Sigma.js, Svelte Flow |
| Interactive pipeline diagrams | Svelte Flow |
| Advanced tables | TanStack Table |
| Virtualization | TanStack Virtual |
| Forms and validation | Zod, Valibot, Superforms |
| PDF viewer | PDF.js |
| Trace waterfall | Custom SVG, Canvas, specialized visualization library |

I'd evaluate each against our priorities of **simplicity, extensibility, Svelte 5 compatibility, offline operation, bundle size and future Tauri compatibility**.

We shouldn't necessarily select a library for every category immediately. Some decisions can remain deferred until their respective features are implemented.

After that, we can move into architecture enforcement, testing and consolidating the entire design into a formal specification.

*Architecture decision only. No components have been installed or migrated.*

> proceed with the evaluation

<details><summary>4 previous messages</summary>

> I’ll check the candidates against Groundly’s actual UI needs and current SvelteKit support, then separate what’s worth adopting now from what should wait for a specific feature.
>
> Groundly already renders code snippets as plain text and opens PDFs at a cited page. I’ll use those as the baseline and measure representative production bundles in a temporary project, so we can see what each upgrade would cost.
>
> `★ Insight ─────────────────────────────────────`
> A lazy-loaded editor adds to the installed application even if a student never opens it. I’ll count the generated JavaScript and CSS, including worker files where configured, and keep that separate from the cost of opening an ordinary quiz.
> `─────────────────────────────────────────────────`
>
> `★ Insight ─────────────────────────────────────`
> The Python editor builds added 148 KiB gzip for CodeMirror and 805 KiB for Monaco. The table and virtualization adapters each added about 10 KiB. That makes editor choice worth settling early, while virtualization can wait until we see a slow list.
> `─────────────────────────────────────────────────`
</details>

# Specialized frontend libraries — evaluation

I've evaluated the candidates against our chosen architecture and performed isolated production builds using **Svelte 5.59.1 and Vite 8.4.2**, measuring the additional bundle size of representative integrations.

My recommendation is to keep Groundly's frontend relatively small, with specialized capabilities loaded alongside their respective features.

## 1. Benchmark results

These are incremental bundle sizes after subtracting a minimal Svelte application.

| Category | Library | Minified | Gzip | Recommendation |
|---|---|---:|---:|---|
| Code editor | **CodeMirror 6** | 452 KiB | 148 KiB | ✅ |
| Code editor | Monaco | 3,163 KiB | 805 KiB | Defer |
| Highlighting | **Highlight.js** | 24 KiB | 9 KiB | ✅ |
| Highlighting | Shiki | 259 KiB | 70 KiB | Alternative |
| Charts | **LayerChart** | 591 KiB | 185 KiB | ✅ |
| Charts | Apache ECharts | 504 KiB | 169 KiB | Alternative |
| Charts | uPlot | 52 KiB | 22 KiB | Specialized |
| Node editor | **Svelte Flow** | 205 KiB | 64 KiB | ✅ Future |
| Graph visualization | **Cytoscape.js** | 431 KiB | 135 KiB | ✅ Future |
| Graph visualization | Sigma.js | 427 KiB | 105 KiB | Alternative |
| Virtualization | **TanStack Virtual** | 38 KiB | 10 KiB | ✅ |
| Data tables | **TanStack Table** | 36 KiB | 10 KiB | ✅ |
| Validation | **Valibot** | 3 KiB | 1 KiB | ✅ |
| Validation | Zod | 82 KiB | 23 KiB | Alternative |
| Validation | Zod Mini | 13 KiB | 4 KiB | Alternative |
| PDF rendering | PDF.js | 1,675 KiB | 500 KiB | Defer |

These figures represent specific feature configurations, including Python language support for the editors, selected chart types and basic validation schemas. They're useful for relative comparison rather than universal library sizes.

[Download the benchmark scripts, dependency lockfile and results](/tmp/groundly-ui.hvcBjb/frontend-evaluation.zip)

---

# 2. Code editor — CodeMirror vs Monaco

This is particularly relevant to the future LeetCode-style programming environment.

| Capability | CodeMirror 6 | Monaco |
|---|---|---|
| Bundle footprint | Smaller | Larger |
| Modular extensions | Excellent | Good |
| IDE-like experience | Configurable | Excellent |
| Multiple languages | Yes | Yes |
| Custom keyboard shortcuts | Yes | Yes |
| Diagnostics | Extension-based | Built-in infrastructure |
| Mobile suitability | Better candidate | Limited |
| Worker management | Simpler | More involved |
| Visual customization | Excellent | Excellent |

[CodeMirror extensions](https://codemirror.net/docs/extensions/) · [Monaco documentation](https://github.com/microsoft/monaco-editor)

### What Groundly actually needs

Our programming exercise environment will likely require:

- Syntax highlighting.
- Line numbers.
- Automatic indentation.
- Bracket matching.
- Read-only starter code.
- Editable student submissions.
- Error diagnostics.
- Keyboard shortcuts.
- Light and dark themes.
- Integration with sandbox execution results.

CodeMirror can provide these capabilities through its extension architecture.

```text
ProgrammingExercise
├── ExerciseDescription
├── LanguageSelector
├── CodeEditor
│   ├── Syntax highlighting
│   ├── Diagnostics
│   ├── Keybindings
│   └── Theme
├── ExecutionControls
└── TestResults
```

We can add language-server integration later if students need richer completion or navigation.

**Recommendation: CodeMirror 6.**

Monaco becomes more compelling if Groundly evolves into a complete browser-based development environment.

---

# 3. Syntax highlighting — Highlight.js vs Shiki

Groundly already displays read-only code inside [TestView.svelte](web/src/lib/views/TestView.svelte) and [ResultView.svelte](web/src/lib/views/ResultView.svelte).

These currently render plain `<pre>` elements.

| Capability | Highlight.js | Shiki |
|---|---|---|
| Measured gzip footprint | 9 KiB | 70 KiB |
| Language selection | Modular | Modular |
| VS Code-compatible grammars | No | Yes |
| Highlighting fidelity | Good | Excellent |
| Integration complexity | Low | Moderate |
| Offline support | Yes | Yes |

Shiki supports fine-grained bundles and an optional JavaScript regex engine. [Shiki bundle documentation](https://shiki.style/guide/bundles)

For Groundly, most read-only snippets will be relatively short. Highlight.js should be sufficient.

```svelte
<CodeBlock
  language="python"
  code={question.code}
  showLineNumbers
/>
```

A shared `CodeBlock` component would own highlighting, copying and presentation. It should safely render untrusted course and agent-generated content.

**Recommendation: Highlight.js**, with explicitly registered languages.

We could also reuse CodeMirror's language parsers for highlighting if the overlap eventually justifies consolidating dependencies.

---

# 4. Charts — LayerChart vs ECharts vs uPlot

Groundly has several different visualization requirements.

| Feature | Visualization |
|---|---|
| Student progress | Line charts, bar charts |
| Topic mastery | Progress indicators, distributions |
| RAG comparisons | Grouped bars, scatter plots |
| Model performance | Latency distributions |
| Memory consumption | Time series |
| Retrieval analysis | Score distributions |
| Observability | Throughput and resource utilization |

## A — LayerChart

LayerChart is particularly attractive because shadcn-svelte already uses it for chart components. [shadcn-svelte charts](https://www.shadcn-svelte.com/docs/components/chart)

Advantages:

- Native Svelte composition.
- Integration with our design system.
- Reusable tooltips and legends.
- Custom rendering.
- Declarative component structure.

Its primary disadvantage is the measured bundle footprint.

## B — Apache ECharts

Excellent for complex analytical visualizations.

- Heatmaps.
- Scatter plots.
- Large datasets.
- Linked charts.
- Data zoom.
- Statistical dashboards.

It also supports selective imports and configurable renderers. [ECharts modular imports](https://echarts.apache.org/handbook/en/basics/import/)

Its configuration-driven approach requires additional integration with Svelte's reactive lifecycle.

## C — uPlot

Specialized in efficient time-series rendering.

Its small footprint makes it attractive for real-time memory and resource monitoring.

[uPlot repository](https://github.com/leeoniya/uPlot)

The trade-off is that more elaborate visualizations and interactions require additional implementation.

### Recommendation

Start with **LayerChart**, given our shadcn-svelte decision.

I'd avoid introducing all three charting libraries.

If our observability inspector eventually struggles with large time-series datasets, we can benchmark uPlot against that specific workload.

| Use case | Initial implementation |
|---|---|
| General charts | LayerChart |
| RAG comparisons | LayerChart |
| Progress dashboards | LayerChart |
| Resource monitoring | LayerChart with bounded data |
| High-frequency metrics | uPlot if necessary |
| Advanced analytical dashboards | ECharts if necessary |

Simple sparklines and progress indicators can remain CSS or SVG components.

---

# 5. Graph visualization — three different use cases

This is an area where we should distinguish between **visualizing relationships and editing workflows**.

## A — Svelte Flow

Designed for interactive node-based interfaces. [Svelte Flow](https://svelteflow.dev/)

Ideal for a future visual retrieval pipeline editor.

```mermaid
flowchart LR
    Q[Query] --> D[Dense]
    Q --> S[Sparse]
    Q --> B[BM25]

    D --> R[RRF]
    S --> R
    B --> R

    R --> CE[Reranking]
    CE --> H[Results]
```

Students could eventually:

- Enable and disable retrieval channels.
- Edit parameters directly on nodes.
- Compare alternative branches.
- Inspect intermediate candidate lists.
- View execution duration per stage.

The visual graph would reflect the validated pipeline structure we previously agreed upon.

We wouldn't need to introduce an arbitrary backend workflow engine.

## B — Cytoscape.js

Designed for interactive graph visualization and analysis, including graph traversal and layout algorithms. [Cytoscape.js documentation](https://js.cytoscape.org/)

Ideal for:

- AST-derived knowledge graphs.
- Class relationships.
- Function call graphs.
- Source dependencies.
- Topic relationships.
- Code navigation.

For example:

```mermaid
flowchart TD
    G[Graph] --> BFS[BreadthFirstSearch]
    G --> DFS[DepthFirstSearch]
    BFS --> Q[Queue]
    DFS --> S[Stack]
    BFS --> V[Vertex]
    DFS --> V
    V --> E[Edge]
```

Students could select a node and inspect its source location, callers, dependencies and related course materials.

## C — Sigma.js

Sigma.js uses WebGL and integrates with Graphology. [Sigma.js documentation](https://www.sigmajs.org/)

It becomes especially interesting for large code repositories and graphs containing thousands of interconnected nodes.

The additional WebGL dependency introduces considerations for older machines and desktop webviews.

### Recommendation

| Feature | Library |
|---|---|
| Interactive pipeline composition | Svelte Flow |
| Topic hierarchy | Existing tree components |
| AST and dependency graphs | Cytoscape.js |
| Very large graph visualization | Evaluate Sigma.js later |
| Static agent-generated schematics | Evaluate Mermaid separately |

I wouldn't install graph libraries until we begin implementing their respective features.

---

# 6. Data tables — TanStack Table

**This is one of the clearest recommendations.**

Groundly's future UI will contain numerous structured datasets.

- Source files.
- Indexing coverage.
- Question banks.
- Assessment attempts.
- Experiment results.
- Trace lists.
- Structured logs.
- Model inventories.
- Background jobs.

TanStack Table provides a headless approach, allowing us to retain complete control over presentation.

The current Svelte adapter supports Svelte 5, and the isolated production build succeeded with TanStack Table 9.3.2.

[Official Svelte quick start](https://tanstack.com/table/latest/docs/framework/svelte/quick-start)

I'd combine it with shadcn-svelte's table primitives.

```text
shared/ui/data-table/
├── DataTable.svelte
├── ColumnHeader.svelte
├── Pagination.svelte
├── ColumnVisibility.svelte
└── types.ts
```

Feature-specific columns remain within their respective modules.

```text
features/experiments/
├── components/
│   └── ExperimentResults.svelte
└── model/
    └── result-columns.ts
```

### Important constraint

We shouldn't turn the shared table into a universal configuration-heavy component.

Start with basic sorting, filtering, pagination and selection. Add capabilities when another feature actually needs them.

**Recommendation: TanStack Table + shadcn-svelte.**

---

# 7. Virtualization — TanStack Virtual

Groundly has several plausible large-list workloads.

| Feature | Potential scale |
|---|---|
| Source explorer | Thousands of files |
| Question bank | Thousands of questions |
| Trace inspector | Tens of thousands of spans |
| Log explorer | Hundreds of thousands of records |
| Chunk inspector | Hundreds of thousands of chunks |

TanStack Virtual renders only the visible subset of a collection.

```text
10,000 records
      ↓
Current viewport
      ↓
Approximately 30–50 rendered rows
```

The Svelte adapter is available directly from TanStack. [TanStack Virtual Svelte documentation](https://tanstack.com/virtual/latest/docs/framework/svelte/svelte-virtual)

Our measured additional footprint was approximately 10 KiB compressed.

**Recommendation: TanStack Virtual**, introduced when a feature requires it.

Large database-backed collections should also use server-side filtering and pagination. Virtualization alone doesn't solve the memory cost of downloading hundreds of thousands of records.

---

# 8. Form validation — Valibot, Zod and Superforms

Our expanded application will introduce increasingly complex configuration forms.

- OCR settings.
- Indexing rules.
- Retrieval profiles.
- Experiment configurations.
- Model settings.
- Sandbox environment definitions.

## Comparison

| Capability | Valibot | Zod | Zod Mini |
|---|---|---|---|
| Measured basic validation footprint | 1.1 KiB | 22.8 KiB | 4.2 KiB |
| Type inference | Yes | Yes | Yes |
| Modular API | Excellent | Moderate | Excellent |
| Readability | Good | Excellent | Good |
| Ecosystem | Growing | Extensive | Extensive |

[Valibot documentation](https://valibot.dev/guides/introduction/) · [Zod Mini documentation](https://zod.dev/packages/mini)

### What about Superforms?

Superforms offers useful functionality for:

- Validation.
- Error handling.
- Touched fields.
- Nested form data.
- Submission state.
- Reset behavior.

It supports [SPA mode](https://superforms.rocks/concepts/spa), so our FastAPI backend doesn't inherently prevent its use.

However, we already have:

- Svelte runes.
- TanStack Query mutations.
- Generated OpenAPI types.
- Backend Pydantic validation.

Introducing Superforms immediately would overlap with several existing responsibilities.

### Recommendation

**Valibot for complex client-side validation, with ordinary Svelte forms for simple interactions.**

Pydantic remains authoritative for business validation.

I'd also investigate generating compatible runtime validation schemas from our OpenAPI contract before manually reproducing backend constraints across the frontend.

---

# 9. PDF viewer — retain native rendering initially

Groundly already supports direct material navigation with page fragments through [client.ts](web/src/lib/api/client.ts).

```text
/s/algorithms/materials/17#page=12
```

For the current product, that is sufficient where supported by the browser.

PDF.js becomes valuable when we want:

- Embedded document inspection.
- Consistent page navigation.
- Highlighted citation passages.
- OCR bounding boxes.
- Side-by-side document and question views.
- A document extraction debugging interface.

[PDF.js documentation](https://mozilla.github.io/pdf.js/getting_started/)

The measured PDF.js build added approximately **500 KiB compressed**, including its worker, before a complete viewer interface and optional supporting assets.

**Recommendation: Retain native PDF navigation and introduce PDF.js when implementing the integrated evidence viewer.**

We should preserve a `DocumentViewer` component boundary so the implementation can evolve independently.

---

# 10. Trace waterfall — custom implementation

For our observability inspector, I'd initially avoid an additional tracing visualization framework.

A trace waterfall has a relatively straightforward data model.

```text
Search                           ██████████████████████████
  Query encoding                 ██████
  Dense retrieval                      ███
  Sparse retrieval                     ██
  BM25                                 ██
  Fusion                                  █
  Reranking                                ███████████████
  Evidence resolution                                     █
```

The horizontal position of a span is:

\[
x = \frac{start - traceStart}{traceDuration}
\]

Its width is:

\[
width = \frac{spanDuration}{traceDuration}
\]

We could implement the first version using CSS-positioned bars or SVG.

```text
features/observability/
├── components/
│   ├── TraceWaterfall.svelte
│   ├── SpanRow.svelte
│   ├── TimelineAxis.svelte
│   ├── SpanDetails.svelte
│   └── TraceFilters.svelte
└── model/
    ├── span-tree.ts
    └── timeline.ts
```

TanStack Virtual could handle large span collections, while LayerChart handles aggregated metrics.

This would give us a trace inspector specifically designed around Groundly's jobs, retrieval stages and model operations.

**Recommendation: Custom CSS/SVG waterfall initially.**

---

# 11. Offline operation and Tauri compatibility

All selected libraries should be bundled locally. We'll avoid CDN-loaded scripts, remote fonts, dynamically downloaded syntax grammars and runtime dependencies on external services.

For Tauri, we should account for the differences between WebView2 on Windows and WebKit-based environments on macOS and Linux. [Tauri webview documentation](https://v2.tauri.app/reference/webview-versions/)

| Capability | Compatibility concern |
|---|---|
| CodeMirror | Keyboard behavior, focus and IME |
| Monaco | Worker loading and browser support |
| LayerChart | SVG rendering and responsive layout |
| Svelte Flow | Pointer events and zoom |
| Cytoscape.js | Canvas performance |
| Sigma.js | WebGL availability |
| PDF.js | Worker paths and supporting assets |
| Virtualization | Scroll behavior and dynamic row heights |

The future desktop application should reuse the same feature modules, with browser-specific capabilities isolated where necessary.

---

# 12. Proposed dependency strategy

I would establish three adoption stages.

## Stage 1 — Frontend architectural refactor

| Library | Purpose |
|---|---|
| SvelteKit | Routing and layouts |
| shadcn-svelte | Shared UI foundation |
| TanStack Query | Server state |
| Tailwind CSS | Styling |
| Lucide | Icons |
| openapi-fetch | Typed HTTP requests |
| Highlight.js | Existing code snippets |

## Stage 2 — Management and experimentation features

| Library | Purpose |
|---|---|
| TanStack Table | Structured datasets |
| TanStack Virtual | Large collections |
| Valibot | Advanced configuration validation |
| LayerChart | Metrics and comparisons |
| Custom SVG/CSS | Trace waterfall |

## Stage 3 — Specialized learning environments

| Library | Purpose |
|---|---|
| CodeMirror 6 | Programming exercises |
| Svelte Flow | Interactive pipeline configuration |
| Cytoscape.js | Knowledge and code graphs |
| PDF.js | Integrated document inspection |

Each specialized dependency should be installed when its feature enters implementation and loaded through the corresponding route or interaction.

```mermaid
flowchart TD
    APP[Groundly App Shell]

    APP --> A[Assessment route]
    APP --> B[Experiment route]
    APP --> C[Observability route]
    APP --> D[Programming route]
    APP --> E[Graph route]
    APP --> F[Evidence route]

    A --> HL[Highlight.js]
    B --> LC[LayerChart]
    B --> SF[Svelte Flow]
    C --> LC
    C --> TV[TanStack Virtual]
    D --> CM[CodeMirror]
    E --> CY[Cytoscape.js]
    F --> PDF[PDF.js]
```

# Final recommendation

| Concern | Selected technology |
|---|---|
| Framework | SvelteKit + Svelte 5 |
| Component foundation | shadcn-svelte |
| Styling | Tailwind CSS |
| State | TanStack Query + Svelte runes |
| API | OpenAPI + openapi-fetch |
| Validation | Valibot |
| Tables | TanStack Table |
| Virtualization | TanStack Virtual |
| Charts | LayerChart |
| Code editing | CodeMirror 6 |
| Syntax highlighting | Highlight.js |
| Pipeline editor | Svelte Flow |
| Graph exploration | Cytoscape.js |
| Document viewer | Native initially, PDF.js later |
| Trace waterfall | Custom CSS/SVG |
| Additional state management | None |
| General form framework | Deferred |

I think this strikes a good balance between extensibility, source ownership and simplicity.

---

## Next architectural discussion

Before moving into architecture enforcement and the final design specification, there's one remaining frontend topic I would investigate carefully — **API generation and contract sharing**.

With our new architecture, we have several consumers of typed contracts.

```text
Groundly Core
├── SvelteKit frontend
├── Python CLI
├── RAG service
├── Future MeMo service
└── Future sandbox service
```

We could approach this through:

- **A — Pydantic-first.** Python contract packages generate OpenAPI and TypeScript definitions.
- **B — OpenAPI-first.** Independently maintained specifications generate Python and TypeScript clients.
- **C — Hybrid.** Provider-owned Pydantic contracts, generated OpenAPI clients, and explicit compatibility checks.

I'm leaning toward C, particularly because it could reduce duplicated validation definitions, improve service independence and prevent frontend/backend contract drift.

*The library evaluation used isolated production builds. I haven't measured rendering performance, memory consumption, accessibility or actual Tauri compatibility. No Groundly dependencies or repository files were changed.*

> the core should be the main enforcer of the API, so lets think this through in depth

<details><summary>1 previous message</summary>

> I’ll trace how Core, the web client and MCP enforce contracts today, then test the design against two cases where ownership matters most — adding a retrieval strategy and accepting evidence from a worker.
</details>

I agree with that direction. I'd take it a step further and make **Groundly Core the authority for application contracts, business rules and interoperability between all computational services**.

This changes how I'd approach API generation. Our previous hybrid proposal left considerable ownership with individual services. We can make that more deliberate.

The architecture I have in mind is closer to an **API-first application core with replaceable computational providers**.

# 1. What does Core enforcing the API mean?

There are three separate responsibilities to consider.

| Responsibility | Example | Authority |
|---|---|---|
| Contract definition | What constitutes a valid search request? | Core |
| Business validation | Can this student search this subject using this representation? | Core |
| Computational execution | How are dense and sparse rankings combined? | RAG service |

The distinction is important because generating consistent types across packages only addresses part of the problem.

We also need to enforce what an operation means.

```mermaid
flowchart TB
    CLI[CLI] --> REST
    UI[SvelteKit] --> REST
    MCP[MCP] --> MA

    subgraph Core["Groundly Core"]
        REST[HTTP Adapter]
        MA[MCP Adapter]
        REST --> MED[Mediary]
        MA --> MED

        MED --> V[Application Validation]
        V --> H[Command and Query Handlers]

        H --> D[Domain Rules]
        H --> DB[(Business Storage)]
        H --> P[Capability Interfaces]
    end

    P --> RAG[RAG Service]
    P --> MEM[MeMo Service]
    P --> AST[AST Service]
    P --> SB[Sandbox Service]
```

Every host goes through Core. Every computational provider operates under a contract accepted by Core.

A computational service should never independently decide that a question belongs in the question bank, that an assessment is complete or that a citation is trustworthy.

---

# 2. Three approaches to contract ownership

## A — Service-owned contracts

Each service defines its own API and generates its own OpenAPI specification.

```text
RAG Service
    └── rag-openapi.json
            └── Generated client consumed by Core

MeMo Service
    └── memo-openapi.json
            └── Generated client consumed by Core

Core
    └── public-openapi.json
            ├── TypeScript client
            └── Python client
```

### Advantages

- Independent service evolution.
- Services can introduce specialized functionality freely.
- Straightforward integration with existing third-party services.

### Disadvantages

- Core must accommodate different representations of similar concepts.
- Provider-specific semantics can leak into business logic.
- More difficult to guarantee consistent error handling.
- Each new implementation can require a custom adapter.

Imagine three alternative OCR services returning:

```text
Docling     → pages, blocks, headings
Tesseract   → text, bounding boxes, confidence
Alternative → sections, paragraphs, metadata
```

Core would eventually become responsible for translating an increasing number of provider-specific responses.

I would avoid this as our primary approach.

---

## B — Centralized shared contract package

A shared Python package defines all request and response models.

```text
groundly-contracts/
├── subjects.py
├── assessments.py
├── retrieval.py
├── indexing.py
├── extraction.py
├── sandbox.py
├── jobs.py
├── events.py
└── errors.py
```

Every Python application imports these definitions.

```mermaid
flowchart TB
    C[groundly-contracts]

    C --> CORE[Groundly Core]
    C --> RAG[RAG]
    C --> MEM[MeMo]
    C --> AST[AST]
    C --> SB[Sandbox]
    C --> CLI[CLI]
```

### Advantages

- Very little duplication.
- Strong Python typing.
- Straightforward Pydantic validation.
- Convenient with our uv workspace.
- Easy to refactor across the entire repository.

### Disadvantages

- The shared package can become excessively large.
- Services may import unrelated business definitions.
- Internal application models can leak into transport contracts.
- Independent service upgrades become more difficult.
- Non-Python implementations still need generated specifications.

This is attractive for our current scale but requires strict dependency rules.

---

## C — Core-owned public API and capability contracts

This is my recommendation.

Core defines two distinct contract surfaces.

1. **Public application contracts** consumed by students, the CLI and the web application.
2. **Computational capability contracts** implemented by RAG, MeMo, AST and sandbox services.

```mermaid
flowchart TB
    subgraph Consumers
        UI[SvelteKit]
        CLI[Python CLI]
        MCP[MCP Hosts]
    end

    subgraph Core["Groundly Core"]
        PUB[Public API Contracts]
        APP[Application Operations]
        CAP[Capability Contracts]

        PUB --> APP --> CAP
    end

    UI --> PUB
    CLI --> PUB
    MCP --> APP

    CAP --> RAG[Classic RAG]
    CAP --> MEM[MeMo]
    CAP --> AST[Code Graph]
    CAP --> SB[Sandbox]
```

Core defines the minimum capabilities a provider must implement to participate in Groundly.

The service can remain completely independent internally.

This resembles how a platform defines an extension specification.

---

# 3. Public API versus computational API

I'd explicitly distinguish these two surfaces.

## Public API

Represents operations available to students and hosts.

```http
GET    /api/v1/subjects
POST   /api/v1/subjects

GET    /api/v1/subjects/{id}/materials
POST   /api/v1/subjects/{id}/index

POST   /api/v1/subjects/{id}/search

GET    /api/v1/subjects/{id}/topics
POST   /api/v1/subjects/{id}/questions

POST   /api/v1/subjects/{id}/attempts
GET    /api/v1/subjects/{id}/progress

GET    /api/v1/jobs
POST   /api/v1/jobs/{id}/cancel
```

These are illustrative redesigned endpoints.

## Computational API

Represents capabilities requested by Core.

```http
GET    /v1/health
GET    /v1/capabilities

POST   /v1/representations
DELETE /v1/representations/{id}

POST   /v1/representations/{id}/index
POST   /v1/representations/{id}/search

GET    /v1/representations/{id}/manifest
POST   /v1/executions/{id}/cancel
```

The computational API doesn't expose student assessments, account operations or authorization management.

A RAG implementation doesn't need to understand what a student, assessment or question bank is.

It needs to understand representations, source revisions, retrieval requests and evidence.

## Why this matters

Suppose a student searches for:

> Explain Dijkstra's algorithm.

The public request might be:

```json
{
  "query": "Explain Dijkstra's algorithm",
  "representation": "rag-default",
  "profile": "hybrid-rrf",
  "top_k": 5
}
```

Core resolves the selected subject, installed representation, permitted source scope and validated retrieval profile.

The internal request might become:

```json
{
  "representation_id": "representation-42",
  "generation": "generation-8",
  "query": "Explain Dijkstra's algorithm",
  "scope": {
    "collection_ids": ["lectures", "laboratories"]
  },
  "profile": {
    "channels": ["dense", "sparse", "bm25"],
    "fusion": {
      "strategy": "rrf",
      "k": 60
    },
    "rerank": true
  },
  "top_k": 5
}
```

The student-facing API remains straightforward while the internal contract can support detailed computational configuration.

---

# 4. How Core should enforce extensibility

This is where we should be careful.

If Core must know every possible OCR engine, embedding model, fusion algorithm and experimental implementation, it becomes a bottleneck for extension.

Consider:

```python
class FusionStrategy(StrEnum):
    RRF = "rrf"
    WEIGHTED_SUM = "weighted_sum"
    WEIGHTED_RRF = "weighted_rrf"
```

Every new strategy would require modifying Core, regenerating clients and potentially redeploying the application.

Instead, I would separate **stable capability semantics from configurable provider functionality**.

## Stable concepts owned by Core

- Subjects.
- Materials.
- Source revisions.
- Knowledge representations.
- Evidence.
- Citations.
- Indexing operations.
- Retrieval operations.
- Execution outcomes.
- Assessments.
- Job lifecycle.
- Error semantics.

## Extensible concepts declared by providers

- Supported OCR engines.
- Embedding models.
- Chunking algorithms.
- Retrieval channels.
- Fusion strategies.
- Rerankers.
- Supported programming languages.
- Provider-specific configuration.

A worker could advertise its available capabilities through a manifest.

```json
{
  "provider": "groundly-rag",
  "contract_version": "1.0",
  "capabilities": [
    "index",
    "search",
    "resolve_evidence"
  ],
  "strategies": {
    "channels": [
      "dense",
      "sparse",
      "bm25"
    ],
    "fusion": [
      "rrf",
      "weighted_sum"
    ],
    "rerankers": [
      "bge-reranker"
    ]
  }
}
```

Core validates the manifest against its own contract before registering the service.

The UI retrieves the approved capabilities through Core.

```mermaid
sequenceDiagram
    participant UI
    participant Core
    participant Registry
    participant RAG

    Core->>RAG: Start managed service
    Core->>RAG: GET /v1/capabilities
    RAG-->>Core: Capability manifest
    Core->>Core: Validate contract and compatibility
    Core->>Registry: Register capabilities
    UI->>Core: GET available capabilities
    Core-->>UI: Approved strategies
    UI->>UI: Populate configuration controls
```

For lazily started services, the bundled installation can include static capability manifests. Core can confirm runtime availability when the worker starts.

That avoids loading a multi-gigabyte model merely to display the available options.

### Adding a new fusion algorithm

A developer implements a new strategy in the RAG service.

```text
1. Implement FusionStrategy.
2. Register implementation explicitly.
3. Declare supported parameters.
4. Pass provider contract tests.
5. Expose through capability manifest.
```

If the parameters fit our existing configuration vocabulary, the frontend can expose them without a Core code change.

Core still controls allowed parameter types, bounds, resource limits and which operations may use experimental strategies.

This preserves our static registration decision while enabling runtime discovery of installed capabilities.

---

# 5. Contract enforcement should happen at several layers

A common mistake with OpenAPI architectures is treating the transport schema as the entire application contract.

Groundly needs stronger guarantees.

| Enforcement layer | Responsibility |
|---|---|
| Transport | Request format, required fields and basic bounds |
| Access policy | Session, host permissions and subject access |
| Application | Representation availability and operation eligibility |
| Domain | Business invariants and grounding guarantees |
| Persistence | Uniqueness, relationships and atomicity |
| Provider boundary | Response validity, scope, revision and compatibility |

Take question submission as an example.

Our existing [verifier.py](groundly/agents/verifier.py#L167) already performs substantial business validation.

It checks:

- Topic existence.
- Leaf-topic eligibility.
- Batch size.
- Question structure.
- Duplicate questions.
- Citation resolution.
- Independent retrieval.
- Question bank limits.

Some checks are repeated under the database write lock to preserve consistency.

These guarantees need to survive the architectural refactor.

## Example — submitting generated questions

```mermaid
sequenceDiagram
    participant Host as MCP or UI
    participant Core
    participant Verifier
    participant RAG
    participant DB

    Host->>Core: SubmitQuestions
    Core->>Core: Validate request and access
    Core->>Verifier: Verify candidates
    Verifier->>Verifier: Structural checks
    Verifier->>RAG: Resolve cited evidence
    RAG-->>Verifier: Evidence and provenance
    Verifier->>RAG: Independent verification search
    RAG-->>Verifier: Ranked evidence
    Verifier->>Verifier: Apply grounding policy
    Verifier->>DB: Store accepted questions and snapshots
    DB-->>Core: Committed result
    Core-->>Host: Accepted and rejected items
```

The RAG service provides evidence and retrieval results.

**Core decides whether a question passes verification.**

The worker must never return a simple `verified: true` that bypasses Core's policy.

We must also preserve our existing distinction that retrieval-based verification establishes grounding in course evidence. It does not prove that the generated answer key is factually correct.

---

# 6. How API contracts relate to domain models

We've already agreed to use plain Python domain entities with imperative SQLAlchemy mapping.

I would retain that separation for the API.

There are three distinct representations of data.

| Model | Technology | Purpose |
|---|---|---|
| Domain entity | Python dataclass | Business behavior |
| Application message | Typed CQRS command/query | Application operation |
| Transport DTO | Pydantic | External communication |

For example:

### Transport request

```python
class SubmitAttemptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    answers: list[AnswerRequest]
```

### Application command

```python
@command
@dataclass(frozen=True)
class SubmitAttempt(Command[AttemptResult]):
    subject_id: UUID
    token: str
    answers: tuple[SubmittedAnswer, ...]
```

### Domain entity

```python
@dataclass
class Attempt:
    id: UUID
    answers: list[Answer]
    submitted_at: datetime
```

The HTTP adapter translates incoming data into the application command.

The MCP adapter can construct the same command directly.

```mermaid
flowchart LR
    HTTP[HTTP Request DTO] --> CMD[SubmitAttempt]
    MCP[MCP Tool Arguments] --> CMD
    CMD --> H[Handler]
    H --> D[Attempt Domain Entity]
    D --> DB[Persistence]
```

There is some duplication here. I'd accept it where it protects different responsibilities.

For simple read-only operations, we can reuse immutable result types or compose response schemas without introducing a mapper class for every endpoint.

We should avoid excessive DTO layers when the data has no meaningful transformation.

---

# 7. Repository organization

Given our uv workspace decision, I'd refine the shared contract structure.

```text
groundly/
├── apps/
│   ├── server/
│   │   └── src/groundly_server/
│   │       ├── modules/
│   │       │   ├── knowledge/
│   │       │   ├── assessments/
│   │       │   └── jobs/
│   │       ├── hosts/
│   │       │   ├── http/
│   │       │   │   ├── subjects/
│   │       │   │   ├── assessments/
│   │       │   │   ├── retrieval/
│   │       │   │   └── jobs/
│   │       │   └── mcp/
│   │       └── bootstrap/
│   │
│   ├── cli/
│   └── web/
│
├── packages/
│   ├── contracts/
│   │   └── src/groundly_contracts/
│   │       ├── common/
│   │       │   ├── identifiers.py
│   │       │   ├── errors.py
│   │       │   └── provenance.py
│   │       ├── workers/
│   │       │   ├── capabilities.py
│   │       │   ├── execution.py
│   │       │   └── health.py
│   │       ├── knowledge/
│   │       │   ├── indexing.py
│   │       │   ├── retrieval.py
│   │       │   └── evidence.py
│   │       └── sandbox/
│   │
│   └── client/
│
├── services/
│   └── rag/
│
└── contracts/
    ├── public.openapi.json
    ├── knowledge.openapi.json
    └── events/
```

The `groundly-contracts` package is a physical distribution boundary. Core retains architectural ownership of its contents.

I would keep public HTTP DTOs close to their respective Core host adapters. External workers only need the computational contracts.

### Dependency direction

```mermaid
flowchart TD
    WEB[Web application] --> TS[Generated TypeScript types]
    CLI[CLI] --> PY[Python API client]

    TS -. generated from .-> OPEN[Public OpenAPI]
    PY -. generated from .-> OPEN

    CORE[Groundly Core] --> CONTRACTS[groundly-contracts]
    CORE -. exports .-> OPEN

    RAG[RAG Service] --> CONTRACTS
    MEM[MeMo Service] --> CONTRACTS
    AST[AST Service] --> CONTRACTS
    SB[Sandbox Service] --> CONTRACTS
```

The contracts package should have minimal dependencies.

I'd explicitly prohibit it from depending on:

- SQLAlchemy.
- Mediary.
- Dishka.
- FastAPI application instances.
- Groundly domain implementations.
- Computational libraries.

Pydantic and standard library types should cover the majority of its requirements.

---

# 8. API generation

Our current implementation already provides a strong starting point.

[openapi.py](groundly/web/openapi.py) exports the FastAPI schema offline. The frontend generates TypeScript definitions, and [CI](.github/workflows/ci.yml#L66) checks that the generated definitions are current.

We should extend that mechanism.

```mermaid
flowchart TB
    P[Pydantic Transport Models]
    E[FastAPI Endpoints]

    P --> O[OpenAPI Generation]
    E --> O

    O --> SPEC[Canonical OpenAPI Contract]

    SPEC --> TS[TypeScript Types]
    SPEC --> PY[Python Client]
    SPEC --> DOC[API Documentation]
    SPEC --> TEST[Contract Tests]
    SPEC --> DIFF[Compatibility Checks]
```

## Proposed generation responsibilities

| Artifact | Source |
|---|---|
| Public API specification | Core FastAPI endpoints and Pydantic models |
| TypeScript definitions | Public OpenAPI |
| Python CLI client | Public OpenAPI |
| Worker data models | Core-owned Pydantic contracts |
| Worker API specification | Core-owned capability specification |
| Streaming payload definitions | Core-owned event models |
| Documentation | Generated specifications and business examples |

One important detail concerns worker specifications.

Pydantic defines payload structures, but we also need to define expected endpoint paths, methods, status codes and behavior.

I'd initially provide a small reference API definition for each capability family, with contract tests that any worker implementation must satisfy.

This is especially important when we eventually implement a non-Python service.

---

# 9. Streaming contracts

There is a gap in our existing architecture that I'd address during the refactor.

Our REST client uses generated types, while [sse.ts](web/src/lib/api/sse.ts) manually defines interfaces such as:

- `SSEPhaseEvent`
- `SSEDeltaEvent`
- `SSEStepEvent`

These definitions can drift independently of the Python implementation.

I'd introduce explicit transport event contracts.

For example:

```json
{
  "type": "job.progress",
  "version": 1,
  "job_id": "job-42",
  "sequence": 18,
  "data": {
    "completed": 12,
    "total": 48,
    "unit": "pages"
  }
}
```

Events could include:

```text
job.queued
job.started
job.progress
job.completed
job.failed
job.cancelled

agent.phase
agent.delta
agent.tool_started
agent.tool_completed

model.loading
model.loaded
model.unloaded
```

Core defines the event payloads, and we generate the corresponding TypeScript discriminated unions.

```typescript
type JobEvent =
  | JobQueued
  | JobStarted
  | JobProgress
  | JobCompleted
  | JobFailed
  | JobCancelled;
```

The frontend should retrieve current state after reconnection rather than assuming it received every event.

This also preserves the existing session revocation behavior on Groundly's live streams.

### Three distinct event types

| Event category | Purpose |
|---|---|
| Domain event | Internal business notification through Mediary |
| Worker event | Computational progress reported to Core |
| Public stream event | Approved information delivered to the UI or CLI |

Core translates between these boundaries.

We should avoid forwarding arbitrary worker events directly to students.

---

# 10. Standardized errors

Today, [schemas.py](groundly/web/schemas.py) already provides an `ErrorResponse` with an error code and optional detail.

I would extend that into a consistent public error contract.

```json
{
  "code": "representation_unavailable",
  "message": "The selected representation is unavailable.",
  "details": {
    "representation_id": "rag-default"
  },
  "retryable": true,
  "trace_id": "c1b6a872..."
}
```

Error codes should be stable enough for clients to implement appropriate behavior.

| Error code | Expected frontend behavior |
|---|---|
| `subject_not_found` | Show unavailable subject |
| `source_revision_changed` | Offer reindexing |
| `representation_stale` | Display outdated coverage |
| `worker_unavailable` | Offer retry |
| `model_not_installed` | Offer installation |
| `invalid_profile` | Highlight configuration errors |
| `verification_rejected` | Display rejection reasons |
| `job_not_cancellable` | Refresh job status |

Workers can have more detailed internal error codes.

Core maps these into the public error vocabulary, retaining diagnostic information in structured logs and traces.

This prevents Python exceptions, absolute filesystem paths and implementation-specific failures from leaking into the public interface.

---

# 11. API versioning

Even though we currently have no users, I'd establish a straightforward versioning policy before introducing independent services.

| Contract | Versioning strategy |
|---|---|
| Public HTTP API | `/api/v1/` |
| Worker protocols | Major protocol version |
| Capability manifests | Explicit schema version |
| SSE payloads | Event schema version |
| OpenAPI artifacts | Generated and committed |
| Database schema | Independent storage versions |
| Export bundle | Independent bundle format version |

The application release number and protocol versions should evolve independently.

For example:

```text
Groundly release       1.8.0
Public API             v1
Knowledge protocol     v2
Sandbox protocol       v1
Bundle format          v3
```

I'd avoid maintaining several API versions simultaneously while the project remains pre-release.

Instead, incompatible managed services should fail compatibility checks with actionable diagnostics.

---

# 12. How we enforce this through testing

This is where Core ownership becomes meaningful in practice.

## Level 1 — Schema drift

Already partially implemented.

- Generate the OpenAPI specification.
- Compare it to the committed artifact.
- Generate TypeScript and Python clients.
- Fail CI if generated artifacts are outdated.

## Level 2 — Provider conformance

Every knowledge provider must pass the same applicable contract suite.

```text
tests/contracts/knowledge/
├── test_capabilities.py
├── test_indexing.py
├── test_search.py
├── test_evidence.py
├── test_revision_identity.py
├── test_cancellation.py
└── test_errors.py
```

A provider that doesn't support a particular optional capability declares that explicitly.

## Level 3 — Business invariants

Test the same application operations through every authorized host.

| Operation | CLI | REST | MCP |
|---|:---:|:---:|:---:|
| Search | ✅ | ✅ | ✅ |
| Citation resolution | ✅ | ✅ | ✅ |
| Question verification | Where exposed | Where exposed | ✅ |
| Assessment submission | Where exposed | ✅ | Where exposed |
| Job cancellation | ✅ | ✅ | Where authorized |

Equivalent operations should preserve business semantics regardless of their entry point. Hosts may intentionally expose different permissions and capabilities.

## Level 4 — Invalid provider behavior

Test responses such as:

- Evidence belonging to a different subject.
- Evidence referencing an obsolete source revision.
- Invalid citation locations.
- Unexpected embedding dimensions.
- Missing required capabilities.
- Results arriving after cancellation.
- A provider claiming an incompatible protocol version.

Core must reject invalid responses before they can corrupt educational data.

This is particularly valuable once students can develop experimental providers.

---

# 13. Should all contracts be generated from one source?

There are three realistic ways to implement our Core-owned direction.

| | A — Pydantic-first | B — OpenAPI-first | C — Hybrid |
|---|---|---|---|
| Primary authoring format | Python | YAML/JSON | Python + explicit protocol definitions |
| FastAPI integration | Excellent | Requires generation or adapters | Excellent |
| Python type checking | Excellent | Generated | Excellent |
| External language support | Good | Excellent | Excellent |
| Worker independence | Good | Excellent | Excellent |
| Developer friction | Low | Higher | Moderate |
| Duplicate definitions | Low | Low if generated | Low with strict ownership |
| Existing Groundly reuse | Excellent | Moderate | Excellent |

### My recommendation — C, with Pydantic as the default

- Core owns the public FastAPI endpoints.
- Core owns computational capability specifications.
- Pydantic is the default authoring format for wire data.
- OpenAPI and JSON Schema are generated interoperability artifacts.
- TypeScript and Python clients consume generated contracts.
- Providers implement the required capability contracts.
- Core validates incoming requests and outgoing provider results.
- Domain rules remain inside their respective business modules.
- CI enforces contract compatibility and behavioral guarantees.

I would avoid manually maintaining equivalent Pydantic models, OpenAPI documents and TypeScript interfaces.

---

# 14. How this affects the earlier architectural decisions

One of the strongest aspects of this approach is that it reinforces our existing decisions.

| Existing decision | Integration |
|---|---|
| Modular monolith | Business authority remains centralized |
| HTTP computational services | Workers implement Core-defined capabilities |
| Mediary | Hosts dispatch the same application operations |
| Dishka | Resolves appropriate provider adapters |
| Imperative SQLAlchemy mapping | Persistence stays isolated from transport models |
| Core-owned evidence | Provider results pass the grounding gate |
| Composable retrieval | Providers advertise validated strategies |
| SvelteKit | Consumes the public contract |
| TanStack Query | Operates on generated API types |
| OpenTelemetry | Correlates operations across service boundaries |
| uv workspace | Distributes shared Python contracts |

This would give us a genuinely extensible system while keeping the main application in control.

---

## The remaining architectural question

There is one particularly interesting decision I'd like to explore before settling the exact contract implementation.

**How much of a provider's configuration should Core understand?**

Consider adding a new MeMo implementation with parameters that didn't exist when Core was released.

### A — Core defines every configuration schema

Every new computational strategy requires Core to know its configuration.

- Maximum static typing.
- Consistent validation.
- More tightly coupled releases.

### B — Providers supply arbitrary JSON Schema

Core receives a configuration schema from the provider, validates submitted configurations against it and renders forms dynamically.

- Highly extensible.
- Independent provider development.
- More complex validation and UI rendering.
- Greater trust-boundary considerations.

### C — Core defines a constrained configuration vocabulary

Core defines supported parameter types and presentation rules.

```text
Integer
Float
Boolean
Text
Enum
Multi-select
Model reference
Source reference
Parameter group
```

Providers declare which parameters they support using that vocabulary.

For example:

```json
{
  "id": "rrf_k",
  "label": "RRF constant",
  "type": "integer",
  "default": 60,
  "minimum": 1,
  "maximum": 1000
}
```

The frontend can automatically render an appropriate numeric control. Core validates the value and enforces its own resource and application policies.

**I'm leaning strongly toward C here.** It would let students install and experiment with new computational implementations without requiring us to build a custom settings page for every algorithm, while keeping Groundly Core firmly in control of the API.

*This review is grounded in the existing OpenAPI exporter, CI checks, MCP adapter, SSE definitions and verification gates. The proposed public and worker contracts have not been implemented. No repository files were changed.*

> how does C compare to plain pydantic that generates the openapi schemas?

They're actually complementary. **We can implement C entirely using Pydantic and generate OpenAPI schemas from it.**

The real distinction is whether Pydantic describes the **actual configuration** or the **vocabulary used to describe configurations**.

## A — Plain Pydantic configuration models

Each strategy has its own Pydantic model.

```python
class RRFConfig(BaseModel):
    strategy: Literal["rrf"] = "rrf"
    k: int = Field(default=60, ge=1, le=1000)
```

```python
class WeightedFusionConfig(BaseModel):
    strategy: Literal["weighted"] = "weighted"
    dense_weight: float = Field(ge=0, le=1)
    sparse_weight: float = Field(ge=0, le=1)
```

Pydantic generates JSON Schema, FastAPI incorporates it into OpenAPI, and we generate TypeScript types.

```typescript
type FusionConfig = RRFConfig | WeightedFusionConfig;
```

Adding a new strategy requires defining its model, including it in the contract and regenerating the clients.

### Advantages
- Excellent static typing.
- Native Pydantic validation.
- Straightforward Pyrefly support.
- Minimal custom infrastructure.
- Good integration with generated clients.

## C — Pydantic-based configuration vocabulary

Instead, Pydantic defines the supported parameter descriptions.

```python
class IntegerParameter(BaseModel):
    type: Literal["integer"] = "integer"
    name: str
    label: str
    default: int
    minimum: int | None = None
    maximum: int | None = None
```

A provider registers its configuration dynamically.

```python
RRF_PARAMETERS = [
    IntegerParameter(
        name="k",
        label="RRF constant",
        default=60,
        minimum=1,
        maximum=1000,
    )
]
```

The frontend receives these descriptors and renders the corresponding controls.

Adding another strategy using existing parameter types requires no frontend regeneration.

However, we'd have to implement additional runtime validation and parameter interpretation.

## D — Pydantic models with generated JSON Schema for dynamic forms

There's a simpler hybrid that I now prefer for Groundly.

We retain ordinary Pydantic configuration models and enrich them with presentation metadata.

```python
class RRFConfig(BaseModel):
    k: int = Field(
        default=60,
        ge=1,
        le=1000,
        title="RRF constant",
        description="Controls the influence of rank positions.",
        json_schema_extra={
            "x-ui-widget": "slider",
            "x-ui-step": 1,
        },
    )
```

Pydantic generates the equivalent schema.

```json
{
  "type": "object",
  "properties": {
    "k": {
      "type": "integer",
      "title": "RRF constant",
      "default": 60,
      "minimum": 1,
      "maximum": 1000,
      "x-ui-widget": "slider",
      "x-ui-step": 1
    }
  }
}
```

The frontend implements a small renderer supporting an approved subset of JSON Schema.

```text
Pydantic configuration model
            │
            ├── Runtime validation
            ├── JSON Schema
            ├── OpenAPI
            ├── Generated TypeScript types
            └── Dynamic configuration forms
```

One model serves multiple purposes.

[Pydantic JSON Schema documentation](https://docs.pydantic.dev/latest/concepts/json_schema/)

## Comparison

| Capability | A — Plain Pydantic | C — Custom vocabulary | D — Pydantic + UI metadata |
|---|---|---|---|
| Static Python typing | Excellent | Partial for values | Excellent |
| Native validation | ✅ | Additional logic | ✅ |
| Generated OpenAPI | ✅ | ✅ | ✅ |
| Dynamic forms | Possible | ✅ | ✅ |
| Custom widgets | Limited by default | ✅ | ✅ |
| Cross-field validation | Native | Custom | Native |
| New strategies without UI changes | Possible | ✅ | ✅ Within supported schema |
| Implementation complexity | Low | Higher | Low–moderate |
| Maintenance burden | Low | Higher | Low–moderate |

## My recommendation

Given our preference for simplicity and bundled implementations, **I'd choose D**.

- Ordinary Pydantic models define configurations.
- Core owns the public API and supported configuration schema rules.
- Pydantic generates JSON Schema and OpenAPI.
- Optional `x-ui-*` metadata provides presentation hints.
- Svelte dynamically renders supported configuration fields.
- Specialized forms can override generic rendering when necessary.
- Backend validation remains authoritative.

We should avoid creating our own configuration language when Pydantic already provides most of the functionality.

The only real limitation is that dynamically discovered provider configurations won't automatically have compile-time TypeScript types unless we regenerate the client. For bundled providers, our existing build process can handle that.

**This could also reduce our need for Valibot**, since generated schemas can supply much of the frontend's configuration validation. We'd still need to decide how to execute that validation in TypeScript.

> lets go with D then

Agreed. **D — Pydantic-first contracts with generated OpenAPI, JSON Schema and optional UI metadata.**

## Contract architecture

```mermaid
flowchart TD
    P[Core-owned Pydantic models]
    P --> V[Backend validation]
    P --> O[OpenAPI specifications]
    P --> J[JSON Schema]

    O --> TS[Generated TypeScript types]
    O --> PY[Python API client]

    J --> F[Dynamic form renderer]
    J --> CV[Client-side validation]

    TS --> UI[SvelteKit]
    F --> UI
    CV --> UI
```

## Agreed principles

- Core owns public API and computational capability contracts.
- Pydantic is the default source of truth for transport schemas.
- Domain entities remain independent Python dataclasses.
- Providers conform to Core-defined contracts.
- Configuration models use optional `x-ui-*` presentation metadata.
- The frontend renders a restricted set of supported schema features.
- Backend validation remains authoritative.
- CI detects contract and generated-client drift.
- No custom configuration language.

## One adjustment to our frontend stack

I'd reconsider our earlier Valibot selection now that we've settled on JSON Schema.

| Library | Approach | Groundly fit |
|---|---|---|
| Valibot | TypeScript-authored validation schemas | Custom frontend-only validation |
| Ajv | Runtime JSON Schema validation | Generated Pydantic schemas |
| JSON Forms | Schema-driven form rendering and validation | More comprehensive framework |
| Custom Svelte renderer | JSON Schema mapped to shadcn-svelte | Maximum UI consistency |

My initial preference is **Ajv + a lightweight Svelte form renderer**, reusing our shadcn-svelte components.

We should investigate that alongside Python client generation before finalizing the contract tooling.

## Remaining architecture discussions

| Area | Status |
|---|---|
| Backend architecture | ✅ Decided |
| Computational services | ✅ Decided |
| Persistence | ✅ Decided |
| RAG composition | ✅ Decided |
| Observability | ✅ Decided |
| Frontend architecture | ✅ Decided |
| Component ecosystem | ✅ Evaluated |
| Contract ownership | ✅ Decided |
| Contract generation and validation tooling | Next |
| Architecture enforcement | Pending |
| Testing strategy | Pending |
| Refactoring and migration sequence | Pending |
| Consolidated architecture specification | Pending |

*Design decision only. No dependencies or source files have been changed.*

> before proceeding with such forms, where are they actually used? inside the testing environments? maybe JSON Forms would be an easier dev experience

<details><summary>1 previous message</summary>

> I’ll separate the forms Groundly actually needs from the ones we’ve imagined, then check whether JSON Forms would save work with Svelte 5 and shadcn-svelte.
</details>

I think we should first distinguish between **student-facing interactive forms and dynamically generated configuration forms**.

Most of Groundly's frontend doesn't actually need a schema-driven form framework. Its primary value would be in our experimental environments.

# 1. Where would we actually use generated forms?

| Feature | Form type | Schema-generated? |
|---|---|:---:|
| Subject creation | Name, directories, metadata | No |
| Device pairing | Pairing code | No |
| Backup settings | Directory and preferences | No |
| Source linking | Directory selection | No |
| Multiple-choice tests | Interactive question components | No |
| Open-answer tests | Text editor | No |
| Programming exercises | CodeMirror and execution controls | No |
| Agent configuration | Provider-specific parameters | Potentially |
| OCR configuration | Engine-specific parameters | **Yes** |
| Chunking configuration | Strategy-specific parameters | **Yes** |
| Embedding configuration | Model-specific parameters | **Yes** |
| Retrieval playground | Fusion and reranking parameters | **Yes** |
| MeMo experiments | Training and inference parameters | **Yes** |
| Sandbox configuration | Runtime and execution settings | **Yes** |
| Experiment comparisons | Parameter combinations | **Yes** |
| Observability settings | Retention and sampling | Potentially |

So yes, primarily inside the **experimental and configuration environments**, rather than the student assessment experience.

# 2. Concrete example — retrieval playground

Imagine the student selects a retrieval strategy.

```text
┌───────────────────────────────────────────────┐
│ Retrieval Playground                          │
│                                               │
│ Subject         [ Algorithms             ▾ ]  │
│ Representation  [ Classic RAG            ▾ ]  │
│                                               │
│ Fusion strategy [ Reciprocal Rank Fusion ▾ ]  │
│                                               │
│ ┌─ Strategy parameters ─────────────────────┐ │
│ │                                           │ │
│ │ RRF constant       ─────●────────   60    │ │
│ │ Candidate depth    [ 50             ]    │ │
│ │ ☑ Enable reranking                       │ │
│ │ Reranking pool     [ 12             ]    │ │
│ │                                           │ │
│ └───────────────────────────────────────────┘ │
│                                               │
│ [ Save profile ]          [ Run experiment ]  │
└───────────────────────────────────────────────┘
```

The surrounding page is handcrafted Svelte.

Only the **strategy parameters** section is dynamically generated.

When the student switches to weighted fusion, that section changes automatically.

```text
┌─ Strategy parameters ─────────────────────────┐
│                                              │
│ Dense weight          ───────●────    0.60   │
│ Sparse weight         ───●────────    0.25   │
│ BM25 weight           ──●─────────    0.15   │
│ Normalization         [ Min-max         ▾ ]  │
│                                              │
└──────────────────────────────────────────────┘
```

We could implement a new algorithm with its Pydantic configuration model and immediately expose its parameters to students.

That is the main development benefit.

# 3. Could it also support assessment environments?

There are actually two different aspects to assessment environments.

### Assessment configuration

Generated forms would work well here.

```text
Programming exercise
├── Language
├── Execution timeout
├── Memory limit
├── Allowed libraries
├── Test case visibility
└── Scoring strategy
```

Different execution providers could expose different configuration schemas, subject to Core's enforced safety limits.

### Assessment execution

I'd keep this fully custom.

```text
Programming exercise
├── Problem description
├── Code editor
├── Example inputs
├── Execution controls
├── Test results
└── Submission feedback
```

The same applies to future matching exercises, interactive diagrams, mathematical answers and timed assessments.

These experiences require specialized interaction behavior that generic form generation would constrain.

---

# 4. JSON Forms — is it actually easier?

Potentially, yes. It provides considerably more than Ajv alone.

Ajv handles validation. JSON Forms handles validation, rendering, layout, conditional visibility and form state.

[JSON Forms architecture](https://jsonforms.io/docs/architecture/) · [UI Schema](https://jsonforms.io/docs/uischema/)

```mermaid
flowchart LR
    P[Pydantic Model] --> J[JSON Schema]
    U[Optional UI Schema] --> F[JSON Forms]
    J --> F
    F --> V[Validation]
    F --> R[Component Renderers]
    F --> S[Form State]
    R --> UI[Generated Configuration Panel]
```

For example, the configuration schema could define:

```json
{
  "type": "object",
  "properties": {
    "rerank": {
      "type": "boolean",
      "default": true
    },
    "rerank_pool": {
      "type": "integer",
      "minimum": 1,
      "maximum": 200,
      "default": 12
    }
  }
}
```

The optional UI schema could express conditional visibility.

```json
{
  "type": "Control",
  "scope": "#/properties/rerank_pool",
  "rule": {
    "effect": "SHOW",
    "condition": {
      "scope": "#/properties/rerank",
      "schema": { "const": true }
    }
  }
}
```

The reranking pool appears only when reranking is enabled.

With our own implementation, we'd have to build that functionality ourselves.

# 5. JSON Forms and Svelte compatibility

I investigated the available implementations, and there are two particularly interesting alternatives.

## A — Eclipse JSON Forms with Svelte renderers

The official JSON Forms project primarily maintains React, Angular and Vue integrations.

However, there is now a community-maintained Svelte 5 implementation supporting shadcn-svelte directly.

- [jsonforms-svelte](https://github.com/kchobantonov/jsonforms-svelte)
- `@chobantonov/jsonforms-svelte`
- `@chobantonov/jsonforms-svelte-shadcn`
- `@chobantonov/jsonforms-svelte-shadcn-extended`

These integrate with the existing JSON Forms core.

### Advantages

- Established JSON Forms architecture.
- Separate UI schemas.
- Conditional rendering rules.
- Extensible renderer registry.
- Existing shadcn-svelte integration.
- Less custom form infrastructure.

### Disadvantages

- Community-maintained Svelte integration.
- Additional abstraction around Svelte reactivity.
- Separate UI schema vocabulary to maintain when customizing layouts.
- Ajv compatibility considerations with our security policy.

## B — Svelte JSONSchema Form (SJSF)

This is another option I discovered during the investigation, and potentially a closer fit for Groundly.

[Svelte JSONSchema Form documentation](https://x0k.dev/svelte-jsonschema-form/) · [GitHub](https://github.com/x0k/svelte-jsonschema-form)

It's specifically designed for Svelte 5.

It provides:

- Schema-driven forms.
- Native Svelte components.
- Custom widgets.
- Validation adapters.
- Customizable UI schemas.
- shadcn-svelte integration.
- Multiple theme implementations.

The current packages include:

```text
@sjsf/form
@sjsf/shadcn4-theme
```

Its Svelte version requirements are compatible with our installed Svelte 5.59.1.

The main caveat is JSON Schema compatibility. SJSF primarily targets Draft-07 and provides a converter for Draft 2020-12, which Pydantic generates. We'd need to validate our supported schema subset against that conversion. [SJSF schema documentation](https://x0k.dev/svelte-jsonschema-form/form/schema/)

## C — Lightweight custom renderer

Our original idea.

```text
SchemaForm.svelte
├── StringField.svelte
├── NumberField.svelte
├── BooleanField.svelte
├── EnumField.svelte
├── ArrayField.svelte
└── ObjectField.svelte
```

This looks straightforward until we introduce:

- Nested configurations.
- Discriminated unions.
- Conditional fields.
- Arrays of objects.
- Cross-field validation.
- Default values.
- Optional parameters.
- Error path mapping.
- Schema references.
- Accessibility.

I'd prefer avoiding ownership of that complexity if an existing library meets our requirements.

---

# 6. Comparison

| Capability | JSON Forms | SJSF | Custom renderer |
|---|---|---|---|
| Svelte 5 | Community adapter | Native | Native |
| shadcn-svelte | Available | Available | Direct |
| JSON Schema rendering | ✅ | ✅ | Implement ourselves |
| Nested objects | ✅ | ✅ | Implement ourselves |
| Conditional behavior | Built-in rules | Schema and UI customization | Implement ourselves |
| Custom widgets | ✅ | ✅ | ✅ |
| Validation flexibility | Ajv-oriented | Multiple adapters | Our choice |
| Pydantic compatibility | Requires verification | Draft conversion | Controlled subset |
| Initial development effort | Low–moderate | Low–moderate | Low initially |
| Long-term maintenance | External dependencies | External dependencies | Internal responsibility |
| Framework alignment | Good | Excellent | Excellent |

## 7. One important finding — Content Security Policy

There's a technical constraint specific to Groundly that affects this choice.

Our existing [Content Security Policy](groundly/web/app.py#L128) restricts JavaScript execution to scripts served by Groundly itself.

Ajv normally compiles validation functions dynamically, which requires `unsafe-eval` when running in a browser. Its documentation recommends precompiled standalone validation code for restrictive CSP environments. [Ajv security documentation](https://ajv.js.org/security.html#content-security-policy)

JSON Forms uses Ajv by default. [JSON Forms validation](https://jsonforms.io/docs/validation/)

We shouldn't weaken Groundly's existing security policy to accommodate a form library.

Fortunately, our earlier decision to bundle all supported strategies upfront gives us several options.

- Precompile validation functions during the frontend build.
- Choose a CSP-compatible validation adapter.
- Use schema-based rendering with backend-authoritative validation.
- Provide lightweight client-side constraints for immediate feedback.

This is something I'd explicitly test before selecting either framework.

---

# 8. Proposed Groundly integration

Regardless of the underlying library, I'd expose a single application-owned component.

```svelte
<ConfigurationForm
  schema={strategy.schema}
  uiSchema={strategy.uiSchema}
  bind:value={parameters}
  errors={validationErrors}
/>
```

The rest of the application wouldn't depend directly on JSON Forms or SJSF.

```text
shared/
└── configuration/
    ├── ConfigurationForm.svelte
    ├── schema.ts
    ├── validation.ts
    └── widgets/
        ├── ModelSelector.svelte
        ├── WeightSlider.svelte
        └── RepresentationSelector.svelte
```

This would allow us to replace the underlying renderer later.

I'd introduce custom widgets only for Groundly-specific functionality. Generic inputs would remain library-provided.

## How a developer adds an algorithm

```mermaid
flowchart TD
    A[Implement new strategy] --> B[Define Pydantic config]
    B --> C[Register strategy]
    C --> D[Generate configuration schema]
    D --> E[Core validates capabilities]
    E --> F[Frontend discovers strategy]
    F --> G[Render configuration form]
    G --> H[Student runs experiment]
```

For standard parameter types, no additional frontend work should be necessary.

That would be a meaningful improvement to developer experience and extensibility.

---

# My recommendation

I'd refine our decision to:

| Concern | Recommendation |
|---|---|
| Ordinary application forms | Native Svelte + shadcn-svelte |
| Assessment interfaces | Custom feature components |
| Dynamic configuration forms | Existing JSON Schema form library |
| Configuration source | Pydantic |
| Presentation metadata | Optional schema annotations |
| Business validation | Groundly Core |
| Generic standalone form framework | Unnecessary |
| Valibot | Defer until validation approach is established |

**I'd investigate SJSF and JSON Forms through a small comparative prototype before choosing between them.** SJSF currently looks like the more natural fit for our frontend, while JSON Forms has an appealing declarative rules system.

We could test both with one realistic configuration containing:

- OCR engine selection.
- Conditional OCR language settings.
- Chunking strategy selection.
- Nested retrieval channels.
- Fusion weights.
- Optional reranking.
- Pydantic-generated schemas.
- shadcn-svelte rendering.
- Groundly's existing CSP.

That would let us compare actual developer effort, visual consistency, bundle size, validation behavior and extensibility before committing to either.

*I verified the available packages, documentation and peer dependency requirements. Neither renderer has been integrated or tested against Groundly yet. No repository files were changed.*

> lets leave this out for now and continue on

<details><summary>3 previous messages</summary>

> I’ll park dynamic forms and move on to the Python CLI client. I’ll compare generation with a small handwritten client against Groundly’s actual OpenAPI schema, including errors and streaming.
>
> `★ Insight ─────────────────────────────────────`
> The current schema describes 27 operations, but search and indexing still run directly in the CLI. It also labels the run stream as JSON even though FastAPI sends SSE. I’ll generate a disposable client to see how those gaps affect the result.
> `─────────────────────────────────────────────────`
>
> `★ Insight ─────────────────────────────────────`
> The generated client called `response.json()` on the live stream and omitted the successful ZIP response. Both findings point to the same design choice. Core should describe those responses accurately, and the CLI should handle streaming and file downloads explicitly.
> `─────────────────────────────────────────────────`
</details>

Agreed. We'll defer schema-generated forms until we implement the experimental configuration environments. Ordinary Svelte components will suffice for now.

# Next — API client generation

Given our decision that Core owns the API, we need to establish how the other applications consume its contracts.

I tested Python client generation against Groundly's existing OpenAPI specification.

## 1. Current API generation results

Using `openapi-python-client` 0.30.0:

| Measurement | Result |
|---|---:|
| OpenAPI version | 3.1.0 |
| Existing operations | 27 |
| Existing schemas | 55 |
| Generated Python files | 122 |
| Generated LOC | 13,025 |

Two compatibility issues appeared:

- **SSE streaming:** Our specification describes the run stream as JSON, causing the generated client to attempt JSON decoding.
- **Bundle downloads:** The generator omitted the successful `application/zip` response because it didn't support the declared content type.

These are solvable, but they influence which approach I'd recommend.

## 2. Three approaches

### A — Fully generated clients

```mermaid
flowchart TD
    C[Core FastAPI] --> O[OpenAPI]
    O --> PY[Generated Python SDK]
    O --> TS[Generated TypeScript client]
    PY --> CLI
    TS --> UI
```

Both applications consume generated clients.

**Advantages**
- Minimal handwritten endpoint definitions.
- Automated contract synchronization.
- Independent client distribution.
- Suitable for an eventual public SDK.

**Disadvantages**
- Considerable generated code.
- Generator-specific conventions.
- Special handling for streaming and binary operations.
- Generated Python models duplicate existing Pydantic definitions.

### B — Shared Pydantic models with handwritten Python client

The Python CLI already belongs to our monorepo. We could reuse our transport models directly.

```text
groundly-contracts
    ├── SearchRequest
    ├── SearchResponse
    ├── JobStatus
    └── ErrorResponse
```

An illustrative Python client:

```python
class GroundlyClient:
    def search(self, request: SearchRequest) -> SearchResponse:
        response = self.http.post(
            "/api/v1/search",
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        return SearchResponse.model_validate(response.json())
```

The frontend continues using generated TypeScript types.

**Advantages**
- Minimal tooling.
- Reuse of Pydantic validation.
- Straightforward debugging.
- Explicit streaming and download behavior.
- Smaller Python client implementation.

**Disadvantages**
- Endpoint paths and methods are maintained manually.
- Potential drift between HTTP routes and client implementation.
- Requires contract tests.

### C — Generated clients with handwritten public interfaces

```mermaid
flowchart TD
    O[Core OpenAPI] --> G[Generated transport client]
    G --> F[GroundlyClient facade]
    S[SSE adapter] --> F
    D[Download adapter] --> F
    F --> CLI
```

The application uses a small, handwritten client interface. Generated code is an internal implementation detail.

```python
client.subjects.list()
client.subjects.index(...)
client.retrieval.search(...)
client.jobs.cancel(...)
client.jobs.observe(...)
```

The underlying generated implementation can change without affecting CLI commands.

**Advantages**
- Automated endpoint synchronization.
- Clean developer-facing interface.
- Explicit support for exceptional transport requirements.
- Good foundation for an external Python SDK.

**Disadvantages**
- Another abstraction layer.
- Both generated and handwritten code need maintenance.
- More complicated generation and testing pipeline.

## 3. Comparison

| Concern | A — Generated | B — Handwritten | C — Hybrid |
|---|---|---|---|
| Initial simplicity | High | High | Moderate |
| Developer experience | Moderate | Excellent | Excellent |
| Pydantic reuse | Limited with tested generator | Excellent | Partial |
| Automatic synchronization | Excellent | Requires tests | Excellent |
| Streaming support | Limited | Excellent | Excellent |
| Debugging | Moderate | Excellent | Good |
| Public SDK potential | Good | Good | Excellent |
| Maintenance infrastructure | Moderate | Low | Higher |

## 4. My recommendation for Groundly

I'd actually lean toward **B for the Python ecosystem**, while retaining automatic generation for TypeScript.

Our languages have different requirements. There's little benefit in generating Python classes from an OpenAPI specification that we originally generated from Python classes.

```mermaid
flowchart TB
    P[Core-owned Pydantic contracts]

    P --> API[FastAPI]
    P --> PC[Python client]
    P --> W[Computational services]

    API --> O[OpenAPI]
    O --> TS[Generated TypeScript types]

    PC --> CLI[CLI]
    TS --> UI[SvelteKit]
```

| Consumer | Contract mechanism |
|---|---|
| Core HTTP API | Pydantic |
| CLI | Shared public Pydantic DTOs + typed HTTP client |
| SvelteKit | Generated OpenAPI types + openapi-fetch |
| RAG service | Shared capability DTOs + typed HTTP adapter |
| Future Python services | Shared capability DTOs |
| Future non-Python services | OpenAPI-generated contracts |
| MCP | Typed application commands and queries |

We'd keep shared public DTOs and worker contracts in separate namespaces, with no business implementation dependencies.

The Python client would also have dedicated support for:

- Server discovery.
- Connection failures.
- Typed errors.
- SSE subscriptions.
- Cancellation.
- Streaming file transfers.
- Request timeouts.

Contract tests would validate that its paths, methods, responses and error handling remain consistent with Core.

**Given our emphasis on simplicity and a single bundled installation, I don't think a fully generated Python SDK earns its complexity yet.**

If we later decide to distribute an independent SDK for students, we can revisit C.

*I generated the Python client in a temporary directory and inspected its output. I haven't executed the generated client against a running server. No repository files or project dependencies were changed.*

> lets keep it handwritten, so B

Agreed. **B — handwritten, typed Python clients using shared Pydantic contracts.**

## Final API tooling decisions

| Concern | Decision |
|---|---|
| Contract ownership | Groundly Core |
| Python transport models | Shared Pydantic DTOs |
| Python HTTP client | Handwritten, typed |
| TypeScript definitions | Generated from OpenAPI |
| Frontend HTTP client | openapi-fetch |
| MCP integration | Direct CQRS dispatch |
| Worker communication | Typed HTTP adapters |
| Streaming | Dedicated SSE adapters |
| Binary transfers | Dedicated streaming methods |
| Contract synchronization | Automated CI checks |
| Dynamic forms | Deferred |

## Next topic — architecture enforcement

We've made several architectural decisions that should be automatically enforced as the project grows.

I'd investigate the following enforcement mechanisms across our monorepo.

| Boundary | Potential tooling |
|---|---|
| Python package dependencies | uv workspace + isolated installations |
| Python module layering | Import Linter |
| Cross-module public interfaces | Import Linter + custom architecture tests |
| Python type safety | Pyrefly |
| Frontend feature boundaries | ESLint or Oxlint import restrictions |
| Circular dependencies | Static dependency analysis |
| API contract drift | OpenAPI comparison and generation checks |
| Database ownership | Architecture and integration tests |
| Service independence | Isolated service tests |
| File complexity | Ruff, complexity metrics and targeted limits |

I would distinguish between three enforcement levels:

- **A — Structural:** package dependencies, imports, layering and circular dependencies.
- **B — Structural + contractual:** additionally enforce public interfaces, API compatibility, service contracts and storage ownership.
- **C — Comprehensive:** additionally enforce architectural conventions, complexity limits, dependency restrictions and module-specific implementation rules.

I'm leaning toward **B with selected rules from C**, particularly around grounding guarantees, interface ownership and keeping infrastructure dependencies out of domain modules.

We should examine which tools can enforce these rules reliably without accumulating large amounts of custom linting infrastructure.

*Decisions remain at the architecture stage. No production files have been modified.*

> lets take a look

<details><summary>9 previous messages</summary>

> I’ll check what Groundly already enforces, run the existing checks, and test a few deliberate boundary violations in a temporary copy. That should show where the current tools are enough and where we’d need custom rules.
>
> <details><summary>Ran 6 commands, searched the web</summary>
>
> - Ran `test -d .codegraph && codegraph explore "test_architecture importlinter test_openapi" | head -8; git status -sb; git rev-parse --short HEAD; sed -n '75,151p' pyproject.toml; cat .github/workflows/ci.yml | head -97; ls -a web | grep -E 'lint|config'; git ls-files tests | grep -Ei 'arch|bound|layer|contract|import|no_llm|openapi|invariant'; ls .venv/bin/{lint-imports,pyrefly,ruff}; head -12 graphify-out/GRAPH_REPORT.md; test ! -f graphify-out/wiki/index.md || head graphify-out/wiki/index.md`
>
> - Ran `mktemp -d /tmp/groundly-enforcement.XXXXXX`
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; git archive HEAD groundly web pyproject.toml | tar -xf - -C "$D"; ln -s "$R/web/node_modules" "$D/web/node_modules"; function check(){ label=$1;shift; "$@" >"$D/$label.log" 2>&1; echo "$label $?"; tail -3 "$D/$label.log" | cut -c1-160; }; check imports lint-imports --no-cache; check ruff ruff check --no-cache .; check format ruff format --check --no-cache .; check types pyrefly check; check api python -m groundly.web.openapi --check; check tests python -m pytest -q -p no:cacheprovider;`
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; head -5 "$D/format.log"; cd "$D/web"; function check(){ label=$1;shift; "$@" >"$D/$label.log" 2>&1; echo "$label $?"; tail -3 "$D/$label.log" | cut -c1-160; }; export PATH=$PWD/node_modules/.bin:$PATH; check lint vp lint; check webfmt vp fmt --check; check generate sh -c 'openapi-typescript ./openapi.json -o ./src/lib/api/schema.d.ts && vp fmt --write ./src/lib/api/schema.d.ts && cmp src/lib/api/schema.d.ts "$R/web/src/lib/api/schema.d.ts"'; check webtypes svelte-check --tsconfig ./tsconfig.json; check webtests vp test run; check build sh -c 'vp build && diff -qr ../groundly/web/static "$R/groundly/web/static"';`
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; ruff format --check --no-cache $(git ls-files '*.py' '*.pyi' '*.md' | grep -v '^web/') 2>&1 | tail -3; lint-imports --version; python -c 'import importlinter, pathlib; print(list(x.name for x in (pathlib.Path(importlinter.__file__).parent/"contracts").glob("*.py")))'; cd "$D"; python -c 'import groundly;print(groundly.__file__)'; head -5 types.log; head -5 api.log; tail -2 tests.log; head -3 lint.log; head -6 webfmt.log; ls groundly/core | head; cd "$R"; git status -sb | head; ls -a .codex/rules 2>/dev/null | head`
>
> Searched the web for `https://import-linter.readthedocs.io/en/stable/contract_types/`
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; ls *.log; tail -2 tests.log; tail -5 webtests.log; tail -5 build.log; head -5 generate.log; head -4 webtypes.log; cd web; node_modules/.bin/vp lint --help | grep -Ei 'config|plugin|import|svelte' | head -15`
>
> </details>
>
> The existing Python layer check passed, but there’s only one contract. I’ll test whether it catches a host reaching directly into storage and whether the web linter catches a cycle that crosses from TypeScript into a Svelte component.
>
> `★ Insight ─────────────────────────────────────`
> Groundly’s layer rule allows imports from higher layers into lower ones. A CLI command can follow that rule and still bypass the application handler. That distinction matters now that Core is meant to enforce the same policy for every host.
> `─────────────────────────────────────────────────`
>
> <details><summary>Ran 4 commands</summary>
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; cp pyproject.toml base.toml; probe(){ echo "$2" >"groundly/$1/enforcement_probe.py"; lint-imports --no-cache >probe.log 2>&1; echo "$1 $2 -> $?"; tail -2 probe.log; rm "groundly/$1/enforcement_probe.py"; }; probe core 'import groundly.web.app'; probe cli 'import groundly.core.store'; probe agents 'import sqlite3'; probe ingestion 'import groundly.retrieval.vector'; cat >>pyproject.toml <<'EOF'
>
> [[tool.importlinter.contracts]]
> name = "Only Core accesses store internals"
> type = "protected"
> protected_modules = ["groundly.core.store"]
> allowed_importers = ["groundly.core.*"]
> EOF
> lint-imports --no-cache >protected.log 2>&1; head -42 protected.log | tail -25; cp base.toml pyproject.toml; cd web; tail -8 ../webtests.log; tail -6 ../build.log; node_modules/.bin/vp lint --import-plugin -D import/no-cycle src > ../cycle.log 2>&1; head -8 ../cycle.log | cut -c1-160`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; grep '^- ' protected.log; tail -7 cycle.log | cut -c1-150; grep 'error import(no-cycle)' cycle.log | cut -d: -f1 | sort | uniq -c; tail -4 tests.log | cut -c1-135; tail -5 webtests.log; tail -4 lint.log; cd "$R"; ruff check --no-cache --select C901 --statistics groundly; rg '^(from|import) (groundly.core.store|sqlite3|groundly.retrieval)' groundly/{web,mcp,cli} -n | head -10; ls -l "$D"/web/node_modules | head; ps -Ao pid,etime,command | grep -E 'pytest -q|vp test run' | grep -v grep | cut -c1-135 | head`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; grep 'error import(no-cycle)' "$D/cycle.log" | cut -d: -f1 | sort | uniq -c; head -25 web/src/lib/auth.svelte.ts; rg -n 'import.*(run|auth)|runStore' web/src/lib/{auth.svelte.ts,api/client.ts,run.svelte.ts,run-selection.svelte.ts}; ruff check --no-cache --select C901 --output-format concise groundly | sort -t'(' -k2 -rn | head -10; head -5 "$D/build.log"; git status -sb | head -6; tail -2 "$D/tests.log"`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; sed -i '' '/^root_package =/a\
> include_external_packages = true
> ' pyproject.toml; cat >> pyproject.toml <<'EOF'
>
> [[tool.importlinter.contracts]]
> name = "Agents pure"
> type = "forbidden"
> source_modules = ["groundly.agents"]
> forbidden_modules = ["sqlite3"]
> allow_indirect_imports = true
> EOF
> lint-imports --no-cache | tail -7; echo 'import sqlite3' > groundly/agents/illegal.py; lint-imports --no-cache | tail -12; rm groundly/agents/illegal.py; cp base.toml pyproject.toml; cd web; mkdir -p src/lib/features/{jobs,assessments}; echo 'export const secret = 42;' >src/lib/features/jobs/internal.ts; echo '<script lang="ts">import {secret} from "../jobs/internal";</script><div>{secret}</div>' >src/lib/features/assessments/Probe.svelte; sed -i '' '/^  lint: {/a\
>     overrides: [{files:["src/lib/features/assessments/**"],rules:{"no-restricted-imports":["error", {patterns:["../jobs/*"]}]}}],
> ' vite.config.ts; node_modules/.bin/vp lint src/lib/features/assessments/Probe.svelte 2>&1 | head -8; tail -2 ../tests.log; git -C "$R" status --short`
>
> </details>
>
> The probes caught two gaps. The current Python rule allowed a CLI import of `core.store`, and the default web lint passed despite a cycle between authentication and run tracking. Stricter settings in the existing tools caught both, so we can address those without adding another linter.
>
> <details><summary>Ran 6 commands</summary>
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; rg -n 'import.*auth|authStore\.' web/src/lib/run.svelte.ts | head -10; tail -10 web/src/lib/auth.svelte.ts; head -10 web/src/lib/views/NotFoundView.svelte; tail -3 tests.log; cd "$R"; ls -a | grep -Ei 'rules|codex'; ls tests; ls -1 tests/{agents,core,web} | grep -E 'verif|bundle|progress|restore|remote|openapi|run|mcp' | head -35; git ls-files '*.py' | grep '^groundly/' | xargs wc -l | sort -rn | head -12; rg -n 'def test_.*(rollback|concurrent|race|dedup|replay|stale|secret)' tests/{core,agents,web} | head -8`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; python - <<'PY'
> from importlinter.contracts import protected,acyclic_siblings,layers
> for m in [protected,acyclic_siblings,layers]:
>  print(m.__file__)
> PY
> ls .codex; rg -n 'containers|wildcard|independent|recursive|protected_modules' .venv/lib/python*/site-packages/importlinter/contracts/{acyclic_siblings,protected,layers}.py | head -15 | cut -c75-210; tail -2 "$D/tests.log"; git status -sb`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; head -43 .venv/lib/python*/site-packages/importlinter/contracts/acyclic_siblings.py; cd "$D"; cat >>pyproject.toml <<'EOF'
>
> [[tool.importlinter.contracts]]
> name = "No sibling cycles"
> type = "acyclic_siblings"
> ancestors = ["groundly"]
> EOF
> lint-imports --no-cache >acyclic.log 2>&1; tail -30 acyclic.log; cp base.toml pyproject.toml; tail -2 tests.log`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; rg -n 'from groundly.web.(provider_usage|acp_driver|run_providers|schemas)|from groundly.llm.(convert|rerank|embeddings)' groundly/web/{provider_usage,acp_driver,schemas,run_providers}.py groundly/llm/{convert,rerank,embeddings}.py; rg -n 'TYPE_CHECKING|import .* as' groundly/web/{provider_usage,schemas,run_providers}.py | head -10; tail -2 "$D/tests.log"; git status -sb`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; cd "$D"; sed -i '' '/^root_package =/a\
> exclude_type_checking_imports = true
> ' pyproject.toml; cat >>pyproject.toml <<'EOF'
>
> [[tool.importlinter.contracts]]
> name = "No sibling cycles"
> type = "acyclic_siblings"
> ancestors = ["groundly"]
> EOF
> lint-imports --no-cache | tail -15; cp base.toml pyproject.toml; tail -2 tests.log; sed -n '464,481p' groundly/web/schemas.py; cat web/src/lib/components/__tests__/brand.test.ts | sed -n '24,32p'; rg 'WARNING|ERROR|FAILED' tests.log | head`
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; rg -n 'exclude_type_checking|exclude_type|TYPE_CHECKING' .venv/lib/python*/site-packages/importlinter | head -8; tail -3 "$D/tests.log"; cat "$D/build.log" | tail -12; ls -a .github/workflows`
>
> </details>
>
> The stricter checks found nine modules importing `core.store` directly and cycle warnings in both `groundly.web` and `groundly.llm`. One flagged import is type-only, so I’d separate those findings from runtime cycles. All 163 web tests passed, and the regenerated types and production bundle matched the committed files. The Python suite is still running.
>
> <details><summary>Ran a command</summary>
>
> - Ran `export D=/tmp/groundly-enforcement.FpNvKV R=$PWD PATH=$PWD/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1; ls groundly/web/static/fonts | head; tail -2 "$D/tests.log"; git status -sb; git ls-files 'groundly/**/*.py' | wc -l; cat "$D/cycle.log" | grep -c 'error import(no-cycle)'`
>
> </details>
>
> System error
>
> You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit https://chatgpt.com/settings/usage to purchase more credits or try again at 8:05 PM.
</details>

> continue

<details><summary>3 previous messages</summary>

> I’ll check how the Python run ended and separate the rules we can enforce immediately from those that depend on the refactor.
>
> The checkout moved to `main` while the suite ran. The earlier run finished with 1,680 Python tests passing. The merge changed ACP and provider code, so I’m rerunning those tests and the architecture probes on `main`. The frontend files are identical across the two commits.
>
> `★ Insight ─────────────────────────────────────`
> The stricter checks still reproduce on `main`. I’d block new imports that bypass Core, but keep complexity scores advisory. Ruff flagged 42 functions at its default threshold, and the highest score belongs to `create_app`, which contains many nested route handlers. Splitting by responsibility gives us a clearer target than a fixed line count.
> `─────────────────────────────────────────────────`
</details>

# Architecture enforcement review

After testing Groundly's existing architecture checks and deliberately introducing violations in a temporary copy, I'd recommend **B — structural and contractual enforcement, with selected rules from C**.

The encouraging finding is that our existing tooling already supports most of what we need. We don't need to introduce a large architecture-testing framework.

## 1. Current health of the repository

I ran the existing checks and revisited the affected tests after the latest merge to `main`.

| Check | Result |
|---|---|
| Ruff lint | ✅ Passed |
| Ruff formatting — tracked files checked | ✅ Passed |
| Import Linter | ✅ Passed |
| Pyrefly | ✅ Zero errors |
| OpenAPI schema consistency | ✅ Passed |
| Generated TypeScript consistency | ✅ Passed |
| Svelte type checking | ✅ Passed |
| Frontend tests | ✅ 163 passed |
| Frontend production build | ✅ Matches committed assets |
| Python tests — pre-merge branch | ✅ 1,680 passed |
| Affected Python tests — current `main` | ✅ 134 passed |

The existing test infrastructure gives us a good foundation for the refactor.

However, passing these checks doesn't establish that our proposed architectural boundaries are being followed.

---

# 2. What the current enforcement actually catches

Groundly currently has one architecture contract in [pyproject.toml](pyproject.toml).

```text
__main__
    ↓
CLI / MCP / Web
    ↓
Agents
    ↓
Retrieval / Ingestion
    ↓
LLM
    ↓
Core
```

This enforces directional dependencies and prevents certain sibling imports.

I tested deliberate violations against that configuration.

| Deliberate violation | Current enforcement | Stricter configuration |
|---|---|---|
| Core imports Web | ✅ Rejected | ✅ Rejected |
| Ingestion imports Retrieval | ✅ Rejected | ✅ Rejected |
| CLI imports database implementation | ❌ Allowed | ✅ Rejected |
| Agents import `sqlite3` directly | ❌ Allowed | ✅ Rejected |
| Frontend circular imports | ❌ Allowed | ✅ Rejected |
| Feature imports another feature's internals | ❌ Allowed | ✅ Rejected for tested pattern |

The stricter configuration used Import Linter and our existing frontend lint tooling.

**No new linting dependencies were required for these experiments.**

This is particularly valuable given our decision that every host must go through Groundly Core's application operations.

---

# 3. Existing architectural findings

## A. Database implementation coupling

I introduced a temporary Import Linter contract protecting `groundly.core.store`.

It detected nine modules importing it directly.

| Module | Future direction |
|---|---|
| `agents.quiz` | Assessment repository interfaces |
| `agents.topics` | Knowledge interfaces |
| `agents.verifier` | Evidence and verification interfaces |
| `cli.app` | HTTP client |
| `cli.subjects` | HTTP client |
| `ingestion.pipeline` | Index writer interface |
| `mcp.server` | CQRS handlers |
| `retrieval.vector` | Search index interface |
| `web.app` | CQRS handlers |

These imports are legal under today's architecture. They conflict with our proposed architecture.

This gives us a concrete checklist for the storage refactor.

## B. Python circular dependencies

An additional `acyclic_siblings` contract identified dependency cycles inside two packages.

### Model infrastructure

```text
convert.py
    ↓
rerank.py
    ↓
embeddings.py
    ↓
convert.py
```

Model conversion currently reaches into implementation modules for definitions such as model revisions and exceptions.

I'd extract those shared definitions into dedicated model configuration and error modules.

### Web infrastructure

```text
schemas.py
    ↓
run_providers.py
    ↓
schemas.py
```

[schemas.py](groundly/web/schemas.py#L472) reaches into the provider implementation to retrieve a default selection.

The provider module imports the schemas it needs to construct responses.

I'd move default selection into the agent application layer and leave HTTP schemas responsible for transport validation.

The stricter check also identified a dependency involving `provider_usage.py` and `acp_driver.py`. One of those imports is guarded by `TYPE_CHECKING`, so it deserves separate treatment from runtime cycles.

## C. Frontend circular dependencies

Enabling the existing Oxlint `import/no-cycle` rule produced **15 diagnostics across eight files**.

Two important examples:

```text
auth.svelte.ts
    ↓
run.svelte.ts
    ↓
auth.svelte.ts
```

And:

```text
router.ts
    ↓
SubjectTestRoute.svelte
    ↓
TestView.svelte
    ↓
router.ts
```

The SvelteKit migration should remove much of the second problem.

For the first, I'd make the application shell responsible for coordinating authentication and active streams.

```mermaid
flowchart TD
    APP[Application Session] --> AUTH[Authentication]
    APP --> RUN[Run Controller]
    APP --> STREAM[Stream Manager]
```

Authentication should expose session state. The application session coordinates what happens when authorization changes.

---

# 4. Python architecture enforcement

I'd retain **Import Linter** as our primary structural enforcement tool.

It already supports forbidden imports, protected modules, layers, independence and sibling-cycle detection. [Import Linter contract documentation](https://import-linter.readthedocs.io/en/stable/contract_types/)

## Rule 1 — Enforce internal module layering

Every business module follows the same dependency structure.

```mermaid
flowchart TD
    B[Bootstrap] --> I[Infrastructure]
    B --> H[Host adapters]
    H --> A[Application]
    I --> A
    A --> D[Domain]
    A --> C[Contracts]
    I --> D
```

| Layer | Allowed responsibilities |
|---|---|
| Domain | Entities, value objects, business rules |
| Application | Commands, queries, handlers, outbound interfaces |
| Contracts | Public operation and interoperability definitions |
| Infrastructure | Persistence, HTTP clients, external libraries |
| Hosts | HTTP, MCP and CLI adapters |
| Bootstrap | Dependency registration and composition |

The exact Import Linter rules would follow the finalized package structure.

## Rule 2 — Protect domain purity

Domain modules should never directly depend on:

- SQLAlchemy.
- SQLite.
- FastAPI.
- Dishka.
- Mediary.
- HTTP clients.
- OpenTelemetry SDK.
- Torch or other computational implementations.
- Host-specific modules.

An illustrative contract:

```toml
[[tool.importlinter.contracts]]
name = "Assessment domain remains independent"
type = "forbidden"

source_modules = [
    "groundly_server.modules.assessments.domain",
]

forbidden_modules = [
    "sqlalchemy",
    "sqlite3",
    "fastapi",
    "dishka",
    "mediary",
    "httpx",
]
```

We can enable external package analysis and extend these contracts across business modules.

## Rule 3 — Protect module internals

Suppose assessments needs information from the knowledge module.

Allowed:

```python
from groundly_server.modules.knowledge.contracts import (
    EvidenceReference,
)
```

Forbidden:

```python
from groundly_server.modules.knowledge.infrastructure.persistence import (
    EvidenceRepository,
)
```

A business module exposes an explicit public interface.

Its persistence implementations, private domain services and internal handlers remain implementation details.

## Rule 4 — Protect service independence

```mermaid
flowchart TD
    CLI[CLI] --> CLIENT[Python Client]
    CLIENT --> C[Contracts]

    CORE[Groundly Core] --> C
    RAG[RAG Service] --> C
    MEM[MeMo Service] --> C
    SB[Sandbox Service] --> C
```

Forbidden package dependencies would include:

| Package | Forbidden imports |
|---|---|
| `groundly_cli` | Server implementations, RAG implementations |
| `groundly_server` | RAG implementations, Docling, Torch |
| `groundly_rag` | Server business modules |
| `groundly_contracts` | ORM, server implementations, computational libraries |
| `groundly_client` | Server internals, service implementations |

We'll also test isolated package installations, building on the uv workspace experiment.

That catches undeclared dependencies which might otherwise be accidentally available in a developer's shared environment.

---

# 5. Frontend architecture enforcement

We already have Vite+ and Oxlint.

I'd use their existing capabilities before considering an additional ESLint configuration.

I verified that the installed tooling detects imports crossing `.ts` and `.svelte` boundaries.

[Oxlint circular dependency rule](https://oxc.rs/docs/guide/usage/linter/rules/import/no-cycle.html) · [Restricted imports](https://oxc.rs/docs/guide/usage/linter/rules/eslint/no-restricted-imports.html)

## Proposed dependency rules

```mermaid
flowchart TD
    R[Routes] --> APP[Application shell]
    R --> F[Features]
    APP --> F
    F --> UI[Shared UI]
    F --> API[Shared API]
    F --> S[Shared streaming]
    API --> G[Generated types]
```

| Source | Restriction |
|---|---|
| `shared/ui` | Cannot import features, routes or application services |
| `shared/api` | Cannot import feature implementations |
| `features/*` | Cannot import route implementations |
| `features/assessments` | Cannot import another feature's private modules |
| Feature components | Should use feature API functions |
| Generated API types | Never edited manually |
| All application modules | No unintended runtime cycles |

For example:

```typescript
// Allowed
import { QuestionCard } from "$lib/features/assessments";
```

```typescript
// Forbidden across feature boundaries
import QuestionCard from
  "$lib/features/assessments/components/QuestionCard.svelte";
```

We should cover aliases, relative imports and re-exports when implementing these restrictions. The disposable experiment verified a representative relative-import pattern.

### Public feature interfaces

Each feature exposes its intended reusable functionality.

```typescript
// features/assessments/index.ts

export { default as QuestionCard }
  from "./components/QuestionCard.svelte";

export type { AssessmentSession }
  from "./model/session";
```

Other features shouldn't need to understand how assessment state is represented internally.

I'd avoid exporting every internal component through `index.ts`.

---

# 6. Contract and behavioral enforcement

Import restrictions can establish dependency direction. They cannot establish whether the application behaves correctly.

For Groundly, these behavioral guarantees are particularly important.

## A. Public API contracts

| Check | Enforcement |
|---|---|
| OpenAPI matches Core | Existing drift test |
| Generated TypeScript matches OpenAPI | Existing CI generation |
| Handwritten Python client matches Core | Contract tests |
| Error response consistency | Integration tests |
| SSE events match their schemas | Generated event types and fixtures |
| Binary transfers preserve contents | Streaming integration tests |
| Unauthorized operations rejected | Security tests |

## B. Computational service contracts

Every provider must pass the applicable Core-owned conformance suite.

```text
tests/contracts/
├── knowledge/
│   ├── test_capabilities.py
│   ├── test_indexing.py
│   ├── test_retrieval.py
│   ├── test_evidence.py
│   └── test_revision_identity.py
├── execution/
│   ├── test_cancellation.py
│   ├── test_timeout.py
│   └── test_results.py
└── common/
    ├── test_errors.py
    └── test_versioning.py
```

A future MeMo implementation should be able to run the same applicable knowledge contract tests as Classic RAG.

This makes adding an alternative provider much more predictable.

## C. Grounding and verification

These are non-negotiable architectural guarantees.

- Hosts cannot bypass verification.
- Experimental retrieval configurations cannot weaken verification policy.
- Providers cannot independently approve questions.
- Evidence must resolve to the correct subject and source revision.
- Rebuilding derived indexes cannot silently change existing citations.
- Historical evidence remains distinguishable from current evidence.
- Verification preserves the existing distinction between grounding and factual correctness.
- Groundly's core remains independent of hosted LLM credentials.

The current [verification tests](tests/agents/test_verifier.py) already provide useful behavior to preserve here.

## D. Data ownership

I'd enforce the following through a combination of import restrictions and integration tests.

| Invariant | Verification |
|---|---|
| Core cannot directly query a RAG index | Package restrictions and isolated runtime |
| Workers cannot modify business data | Restricted filesystem access and integration tests |
| Personal progress stays private | Export allowlist tests |
| Job history remains independent of traces | Retention tests |
| Transactions preserve committed work | Failure injection |
| Evidence survives representation rebuilding | Lifecycle tests |
| Linked sources aren't silently duplicated | Filesystem tests |

---

# 7. File size and complexity enforcement

This relates directly to our original goal of cleaning up large files.

I ran Ruff's optional cyclomatic complexity rule, `C901`, against the current Python package.

**42 diagnostics were reported using the default threshold of 10.**

Some important targets:

| Function | Complexity |
|---|---:|
| [create_app](groundly/web/app.py#L436) | 141 |
| [_run_async](groundly/web/acp_driver.py#L1727) | 27 |
| [snapshot](groundly/core/activity.py#L187) | 25 |
| [_stream_runs](groundly/web/app.py#L814) | 24 |
| [_read](groundly/web/runs.py#L1208) | 20 |
| [_question_problem](groundly/core/bundle.py#L470) | 20 |
| [submit_questions](groundly/agents/verifier.py#L167) | 19 |

`create_app` is particularly high because it also contains many nested endpoint implementations.

This reinforces the need to extract feature-owned routers and handlers.

## Should we enforce hard LOC limits?

I wouldn't.

A 500-line declarative schema file may be considerably easier to maintain than a 150-line asynchronous state machine.

Instead, I'd establish review thresholds.

| Metric | Review threshold | Enforcement |
|---|---:|---|
| Python implementation file | 400 LOC | Advisory |
| Svelte component | 250 LOC | Advisory |
| TypeScript controller | 300 LOC | Advisory |
| Function length | 60 LOC | Advisory |
| Cyclomatic complexity | 10 | Advisory |
| Cyclomatic complexity | 20 | Mandatory review for new code |
| Circular imports | 0 unintended runtime cycles | Blocking |
| Forbidden dependencies | 0 | Blocking |

These are proposed maintainability guidelines, with generated files and declarative definitions treated separately.

I'd prefer reviewing why a file is growing before splitting it merely to satisfy a numerical limit.

---

# 8. Should we introduce additional architecture tools?

There are several available approaches.

| Tool | Purpose | Recommendation |
|---|---|---|
| Import Linter | Python dependency boundaries | Keep and expand |
| Ruff | Python quality and complexity | Keep and expand |
| Pyrefly | Static typing | Keep |
| Oxlint | Frontend dependency boundaries | Keep and expand |
| Svelte Check | Component typing | Keep |
| Pytest | Behavioral and architecture tests | Keep |
| Vitest | Frontend behavior | Keep |
| Playwright | Browser-level integration | Introduce |
| Dependency Cruiser | Advanced frontend graph enforcement | Defer |
| Custom Python AST linter | Project-specific structural rules | Defer |
| SonarQube | Centralized quality dashboard | Unnecessary currently |

I'd particularly recommend Playwright eventually because our existing frontend tests rely on jsdom, which doesn't fully implement browser navigation or canvas rendering.

Those limitations become increasingly relevant with SvelteKit, graph visualization, CodeMirror and the trace inspector.

---

# 9. Proposed CI architecture

I'd organize checks into clearly separated jobs.

```mermaid
flowchart TD
    PR[Pull Request]

    PR --> A[Static Quality]
    PR --> B[Architecture]
    PR --> C[Contracts]
    PR --> D[Unit Tests]

    A --> A1[Ruff and Pyrefly]
    A --> A2[Oxlint and Svelte Check]

    B --> B1[Python boundaries]
    B --> B2[Frontend boundaries]
    B --> B3[Package isolation]

    C --> C1[OpenAPI drift]
    C --> C2[Provider conformance]
    C --> C3[Client compatibility]

    D --> D1[Backend]
    D --> D2[Frontend]
    D --> D3[Computational services]

    B --> I[Integration tests]
    C --> I
    D --> I

    I --> E[Browser smoke tests]
    I --> P[Packaging smoke tests]
```

### Pull requests

- Formatting and linting.
- Type checking.
- Architecture boundaries.
- Contract generation and drift.
- Fast unit tests.
- Integration tests with lightweight fake providers.
- Browser smoke tests.

### Release or dedicated validation

- Actual OCR execution.
- Real embedding model tests.
- Memory benchmarks.
- Retrieval regression evaluation.
- Cross-platform installation tests.
- Service startup and shutdown verification.
- Distribution artifact validation.

This lets ordinary development stay relatively fast while retaining meaningful integration coverage.

---

# 10. Introducing enforcement during the refactor

We shouldn't enable every proposed rule against the current repository simultaneously and leave CI broken.

I'd introduce enforcement alongside each architectural boundary.

| Refactoring phase | Enforcement added |
|---|---|
| Workspace extraction | Package dependency rules |
| Business module extraction | Layer and domain purity rules |
| Public interfaces | Protected module contracts |
| HTTP service extraction | Provider conformance and isolation |
| Storage separation | Database ownership tests |
| SvelteKit migration | Route and feature boundaries |
| Frontend feature extraction | Restricted imports and cycle detection |
| Final cleanup | Complexity review and removal of temporary exceptions |

Because we're accepting breaking changes, we can make each newly extracted module comply immediately.

Existing behavior tests remain our safety net throughout the transition.

---

# My recommendation

**B — structural and contractual enforcement, with selected additional quality rules.**

### Blocking rules

- Module and package boundaries.
- Domain independence.
- Public interface restrictions.
- Runtime circular dependencies.
- Static type errors.
- API contract drift.
- Provider conformance.
- Grounding and privacy guarantees.
- Data ownership and transaction correctness.

### Advisory rules

- File length.
- Function length.
- Complexity.
- Dependency counts.
- Bundle size.
- Performance trends until reliable baselines exist.

This gives us strong architectural guarantees without turning every implementation decision into a fight with the tooling.

---

## Next discussion — testing strategy

I think the next decision should address how we test Groundly across its new HTTP and computational service boundaries.

There are three interesting approaches.

| | A — Mock-heavy | B — Real infrastructure | C — Hybrid |
|---|---|---|---|
| Domain tests | Pure functions | Real dependencies | Pure functions |
| Application tests | Mock repositories | SQLite | Fakes and SQLite |
| HTTP contract tests | Mock clients | Running services | In-process HTTP tests |
| Retrieval tests | Fake models | Real models | Both |
| OCR tests | Mock workers | Actual documents | Both |
| Browser tests | Limited | Full integration | Critical workflows |
| Speed | Excellent | Slow | Balanced |
| Confidence | Moderate | High | High |

I'm leaning toward **C**, with reusable test providers that satisfy the same contracts as production services. That would make it possible to test complete application workflows without loading several gigabytes of models on every CI run.

I'd also like to examine how we should handle regression datasets, experimental benchmarks, coverage requirements and cross-platform testing before consolidating the architecture specification.

---

*All enforcement experiments were performed in temporary copies. No repository files were modified. The complete default Python run passed on `ff2a146` with five skipped and 42 deselected tests. After the checkout changed to `main` at `d4cc0fb`, I reran the affected 134 Python tests and architecture checks successfully. Repository-wide formatting also flags the existing untracked `docs/refactoring-draft.md`; the tracked files checked were clean. The proposed stricter architecture rules remain uncommitted.*

> C

Agreed. **C — hybrid testing strategy**, combining lightweight test implementations with real infrastructure and dedicated computational validation.

# 1. Testing architecture

| Test layer | Dependencies | Execution |
|---|---|---|
| Domain | Pure Python | Every PR |
| Application | Fake ports and repositories | Every PR |
| Persistence | Real temporary SQLite databases | Every PR |
| API contracts | In-process HTTP clients | Every PR |
| Service integration | Lightweight computational providers | Every PR |
| Frontend | Vitest + Svelte components | Every PR |
| End-to-end | Playwright | Every PR, critical flows |
| Model integration | Real OCR and embedding models | Dedicated runs |
| Retrieval evaluation | Versioned evaluation datasets | Dedicated runs |
| Performance | Real workloads and memory measurements | Release validation |

## 2. Interchangeable test providers

Our interface-driven architecture makes this particularly straightforward.

```mermaid
flowchart TD
    A[Application Handler] --> P[KnowledgeProvider]

    P --> F[Deterministic Fake]
    P --> L[Lightweight Test HTTP Service]
    P --> R[Production RAG Service]

    F --> U[Unit Tests]
    L --> I[Integration Tests]
    R --> E[Computational Evaluation]
```

Dishka supplies the appropriate implementation for each test environment.

Every provider must pass the applicable shared contract suite.

## 3. Test organization

```text
apps/server/tests/
├── unit/
├── application/
├── persistence/
└── integration/

services/rag/tests/
├── unit/
├── integration/
└── models/

apps/web/
├── src/
│   └── features/
│       └── assessments/__tests__/
└── e2e/

tests/
├── architecture/
├── contracts/
├── system/
├── security/
└── fixtures/

bench/
├── indexing/
├── retrieval/
├── extraction/
└── resources/
```

I'd keep experimental benchmarking independent from correctness testing. An experimental retrieval algorithm should be allowed to perform worse than the baseline without failing ordinary CI.

---

# 4. Remaining testing decisions

Before consolidating our architecture, there are three areas I'd settle.

### Coverage policy

| | A — Global threshold | B — Per-module thresholds | C — Risk-based coverage |
|---|---|---|---|
| Simplicity | High | Moderate | Moderate |
| Critical-path protection | Moderate | High | Excellent |
| Maintenance overhead | Low | Moderate | Moderate |
| Meaningful guarantees | Limited | Good | Excellent |

I'd recommend **C**, with mandatory behavioral tests for verification, evidence persistence, authorization, transactions, import/export and worker isolation. Coverage reports would identify gaps without encouraging artificial tests.

### Cross-platform support

Given our target audience, I'd propose:

- **Linux:** primary CI environment.
- **macOS:** Apple Silicon and MLX validation.
- **Windows:** installation, service lifecycle, filesystem and CPU inference validation.
- **Browsers:** Chromium, Firefox and WebKit for critical workflows.

### Regression datasets

I'd maintain small, version-controlled synthetic fixtures for ordinary tests, alongside separately managed realistic datasets for thesis evaluation.

This would let us measure retrieval quality, extraction accuracy, indexing throughput and resource consumption reproducibly.

---

We're now approaching the point where we can consolidate the architecture into a formal specification.

The remaining major discussion is **how to execute the refactor itself** — repository restructuring, extraction order, preserving behavioral guarantees, and whether to rebuild vertically by feature or horizontally by architectural layer.

*Testing strategy agreed at the design level. Coverage policy and cross-platform validation remain proposals. No production changes made.*

> C

Agreed. **C — risk-based test coverage.**

We'll prioritize behavioral guarantees over arbitrary global coverage percentages.

| Risk level | Areas | Enforcement |
|---|---|---|
| Critical | Verification, authorization, privacy, sandbox isolation, import/export | Mandatory positive and negative tests |
| High | Transactions, evidence integrity, indexing rollback, cancellation | Mandatory integration tests |
| Medium | Retrieval strategies, configuration, API clients, application handlers | Unit and contract tests |
| Low | Presentation components, formatting utilities | Targeted regression tests |
| Experimental | MeMo, alternative algorithms, performance | Reproducible evaluation suites |

Coverage reports remain advisory, with critical invariants explicitly tested in CI.

---

# Next discussion — refactoring strategy

We've now established the target architecture. The next significant decision is how to reach it.

Given that Groundly has no existing users, we have considerable freedom to introduce breaking changes.

I see three approaches.

## A — Horizontal refactoring

Rebuild one architectural layer across the entire application at a time.

```text
Workspace structure
    ↓
Domain models
    ↓
Interfaces and contracts
    ↓
Persistence
    ↓
Application handlers
    ↓
HTTP services
    ↓
Frontend
```

**Advantages:** Consistent foundations and clean architectural boundaries.

**Disadvantages:** Long periods with incomplete application functionality and delayed integration feedback.

## B — Vertical refactoring

Rebuild one complete feature at a time.

```text
Subject management
    ↓
Source management
    ↓
Indexing and retrieval
    ↓
Knowledge maps
    ↓
Assessments
    ↓
Agent execution
```

Each feature includes its domain, persistence, handlers, API, frontend and tests.

**Advantages:** Continuously testable functionality and earlier feedback.

**Disadvantages:** Shared infrastructure may require repeated redesign as new features emerge.

## C — Foundation first, then vertical slices

Establish the minimum architectural infrastructure first, then rebuild complete features incrementally.

```mermaid
flowchart TD
    F[Workspace and tooling] --> A[Architecture enforcement]
    A --> C[Contracts and composition root]
    C --> R[Runtime and service infrastructure]

    R --> S[Subjects and sources]
    S --> I[Indexing and retrieval]
    I --> K[Knowledge maps and evidence]
    K --> Q[Questions and assessments]
    Q --> AG[ACP and agent workflows]

    R --> UI[SvelteKit application shell]
    UI --> S

    AG --> P[Packaging and release validation]
```

| Criterion | A | B | C |
|---|---|---|---|
| Architectural consistency | Excellent | Moderate | Excellent |
| Early integration feedback | Low | Excellent | Good |
| Rework risk | Moderate | Higher | Lower |
| Incremental testing | Difficult | Excellent | Excellent |
| Parallel development | Limited initially | Good | Excellent |
| Refactoring predictability | Moderate | Moderate | High |

**I'd strongly recommend C.**

It allows us to establish the uv workspace, contracts, DI, CQRS, HTTP infrastructure and architecture checks before rebuilding features. Each subsequent feature then validates those decisions against real application behavior.

I'd also separate **restoring existing functionality** from **introducing future capabilities**. The initial refactor should establish extension points for MeMo, AST analysis and sandbox execution without requiring their implementation.

Once we agree on the approach, we can investigate the exact migration sequence, branch strategy, phase boundaries and acceptance criteria before writing the consolidated architecture specification.

*No repository changes made. The refactoring sequence remains a proposal.*

> we could also start from scratch with the skeleton in another repo then import gradually from the current repo, then transfer the remote to the new one

<details><summary>1 previous message</summary>

> I’ll compare a fresh repository with a clean rewrite branch and a separate checkout. The key question is how to get an empty starting point while keeping Groundly’s history, releases and GitHub project intact.
</details>

I actually think a **clean-slate rebuild with selective migration** deserves serious consideration for Groundly.

We've made enough fundamental architectural changes that incrementally restructuring the existing repository might require more effort than establishing the new architecture independently.

Consider everything we're changing:

- Single Python package → uv workspace monorepo.
- Standalone CLI → HTTP client.
- In-process RAG → managed HTTP service.
- Shared database → Core-owned data and service-owned indexes.
- Raw SQLite → selective SQLAlchemy.
- Direct function calls → CQRS and Mediary.
- Manual dependency construction → Dishka.
- Svelte SPA → SvelteKit.
- Chunk-bound citations → immutable evidence snapshots.
- Flat materials directory → linked hierarchical sources.

This is effectively a **Groundly v2 architecture**.

# 1. Three ways to approach the rebuild

## A — Completely independent repository

```text
groundly/                    groundly-v2/
├── groundly/                ├── apps/
├── web/                     ├── services/
├── tests/                   ├── packages/
└── docs/                    └── tests/
```

Develop independently, import existing functionality gradually, then replace the original repository's default codebase.

### Advantages
- Completely clean starting point.
- No legacy dependencies.
- Independent tooling and configuration.
- No pressure to maintain intermediate compatibility.
- Original implementation remains available as a reference.

### Disadvantages
- Unrelated Git histories.
- More complicated final integration.
- Potential fragmentation of development history.
- Additional GitHub configuration if using a second remote.

## B — Orphan branch with a separate worktree

Git supports creating a branch with no previous commit ancestry.

```text
Original history
───────────────────────────── main

New history
    └── Skeleton ── Core ── RAG ── UI ── v2
```

Both branches can exist in the same repository while being checked out in separate directories.

This gives us a clean filesystem and independent commit history while retaining the existing GitHub repository.

The downside is that integrating unrelated histories is less straightforward.

## C — Clean rebuild branch with a separate worktree

This would be my recommendation.

Create a new branch from the current `main`, check it out in a separate directory, then establish the new skeleton in that branch.

```mermaid
gitGraph
    commit id: "Existing Groundly"
    commit id: "v1.9.0"
    commit id: "Current main"
    branch codex/v2-rebuild
    checkout codex/v2-rebuild
    commit id: "Architecture specification"
    commit id: "Clean workspace skeleton"
    commit id: "Core infrastructure"
    commit id: "Subjects and sources"
    commit id: "RAG service"
    checkout main
    commit id: "Optional v1 fixes"
    checkout codex/v2-rebuild
    commit id: "Assessments and UI"
    commit id: "Feature parity"
    checkout main
    merge codex/v2-rebuild
    commit id: "Groundly v2"
```

The original checkout remains untouched and fully operational.

The new checkout starts with a clean application structure but retains Git ancestry.

Git worktrees explicitly support having multiple branches checked out simultaneously. [Git worktree documentation](https://git-scm.com/docs/git-worktree)

## Comparison

| Concern | A — New repository | B — Orphan branch | C — Clean rebuild branch |
|---|---|---|---|
| Clean application structure | ✅ | ✅ | ✅ |
| Separate working directory | ✅ | ✅ | ✅ |
| Independent development | ✅ | ✅ | ✅ |
| Continuous Git history | ❌ | ❌ | ✅ |
| Existing GitHub infrastructure | Requires planning | ✅ | ✅ |
| Normal PR integration | Complicated | Complicated | ✅ |
| Existing release tags | Separate initially | Available | Available |
| Final cutover | More involved | More involved | Straightforward |
| Rollback simplicity | Moderate | Good | Excellent |

---

# 2. Why I'd preserve the existing remote

I checked the existing repository.

| Property | Current state |
|---|---|
| Repository | `paulhondola/groundly` |
| Current branch | `main` |
| Current commit | `d4cc0fb` |
| Commits reachable from HEAD | 457 |
| Latest listed release tag | `v1.9.0` |
| Versioning | hatch-vcs |
| Publishing | GitHub Actions → PyPI |

We also have an existing `codex/architecture-phase-drafts` worktree.

There is value in preserving:

- Git history and authorship.
- GitHub issues and pull requests.
- Release tags.
- PyPI publishing configuration.
- Existing repository URLs.
- Thesis experiment references.
- CI and repository settings.

Changing a local Git remote only changes where Git fetches and pushes. It doesn't automatically transfer GitHub metadata between repositories. [Git remote documentation](https://git-scm.com/docs/git-remote)

We can achieve your proposed clean development experience while keeping the existing remote throughout.

# 3. What the new skeleton would contain

I'd establish a genuinely minimal foundation.

```text
groundly/
├── AGENTS.md
├── README.md
├── LICENSE
├── pyproject.toml
├── uv.lock
│
├── apps/
│   ├── server/
│   │   ├── pyproject.toml
│   │   ├── src/groundly_server/
│   │   └── tests/
│   │
│   ├── cli/
│   │   ├── pyproject.toml
│   │   ├── src/groundly_cli/
│   │   └── tests/
│   │
│   └── web/
│       ├── package.json
│       ├── src/
│       └── tests/
│
├── services/
│   └── rag/
│       ├── pyproject.toml
│       ├── src/groundly_rag/
│       └── tests/
│
├── packages/
│   ├── contracts/
│   └── client/
│
├── tests/
│   ├── architecture/
│   ├── contracts/
│   ├── integration/
│   └── security/
│
├── bench/
├── docs/
├── tooling/
└── .github/
    └── workflows/
```

No legacy implementation would live alongside the new implementation in the v2 application tree.

The original checkout remains the reference implementation.

## What I would carry over immediately

- License and attribution.
- Relevant project documentation.
- Existing architectural decisions that remain applicable.
- Grounding and privacy requirements.
- Test fixtures and evaluation datasets where appropriate.
- Branding assets.
- Relevant development conventions.
- Versioning history.

## What I would recreate

- Workspace configuration.
- Package dependency declarations.
- Application entry points.
- Composition roots.
- Module boundaries.
- Database schemas.
- API contracts.
- Dependency injection.
- CI enforcement.
- Frontend routing and organization.

---

# 4. Selective migration instead of wholesale copying

I'd classify existing functionality into four categories.

| Classification | Meaning |
|---|---|
| **Preserve** | Existing implementation is already suitable |
| **Extract** | Good logic currently embedded in oversized modules |
| **Adapt** | Useful implementation requiring new interfaces |
| **Rewrite** | Existing structure conflicts substantially with the target architecture |

A preliminary classification:

| Existing implementation | Approach |
|---|---|
| RRF algorithm | Preserve |
| Embedding output validation | Preserve |
| Citation grounding rules | Preserve |
| Assessment grading rules | Preserve |
| Topic validation | Extract |
| Question verification | Extract |
| Embedding runtime | Adapt |
| Docling extraction worker | Adapt |
| Retrieval pipeline | Adapt |
| ACP protocol handling | Extract and adapt |
| Agent lifecycle management | Rewrite around jobs |
| `SubjectStore` | Rewrite persistence boundaries |
| Database schema | Rewrite |
| HTTP application | Rewrite |
| CLI implementation | Rewrite as client |
| Svelte UI primitives | Preserve |
| Assessment views | Extract and adapt |
| Frontend routing | Rewrite |
| Existing behavior tests | Preserve intent and adapt fixtures |

This would let us retain years of useful implementation knowledge without importing the same architectural problems.

---

# 5. Migration phases

I'd organize the rebuild around independently verifiable milestones.

## Phase 0 — Specification and baseline

Before touching implementation:

- Consolidate all our architectural decisions.
- Inventory existing capabilities.
- Establish behavioral acceptance criteria.
- Record existing performance measurements.
- Identify preserved algorithms and fixtures.
- Establish the reference commit.
- Create a feature parity matrix.

## Phase 1 — Empty but operational application

Establish:

- uv workspace.
- Server, CLI and RAG packages.
- SvelteKit application.
- Core-owned contracts.
- Mediary and Dishka.
- HTTP client infrastructure.
- Managed service lifecycle.
- Architecture enforcement.
- Basic CI.

The first milestone should already support:

```bash
groundly start
groundly status
```

And a browser-accessible application shell.

## Phase 2 — Subjects and source ownership

- Subject registry.
- SQLAlchemy infrastructure.
- Linked source directories.
- Directory rules.
- Material identity and revisions.
- Source explorer.
- Representation registry.

## Phase 3 — Computational foundation

- Background job manager.
- Worker supervision.
- Cancellation.
- Model lifecycle.
- Resource limits.
- OpenTelemetry instrumentation foundation.

## Phase 4 — Classic RAG

- Extraction.
- OCR.
- Chunking.
- Embeddings.
- SQLite indexes.
- Retrieval channels.
- Fusion and reranking.
- Profile composition.
- Cited search results.

This would be the first major product milestone: students can index and search their actual subjects.

## Phase 5 — Grounded knowledge

- Topic trees.
- Evidence resolution.
- Immutable snapshots.
- Question verification.
- MCP tools.
- Grounding guarantees.

## Phase 6 — Assessments

- Question bank.
- Test sessions.
- Grading.
- Reviews.
- Progress.
- Mastery calculations.

## Phase 7 — Agent integration

- ACP bridges.
- Provider discovery.
- Provider usage.
- Agent execution workflows.
- Streaming.
- Cross-host activity.

## Phase 8 — Operational features

- Export and import.
- Backup and restore.
- Remote device pairing.
- Observability inspector.
- Model management.
- Settings.

## Phase 9 — Release readiness

- Functional parity review.
- Security review.
- Performance regression testing.
- Architecture validation.
- Cross-platform packaging.
- Installation smoke tests.
- Documentation.
- Release preparation.

Future MeMo, AST and sandbox implementations can follow the refactor as independent extensions.

---

# 6. Avoiding the biggest risk of a clean rewrite

The danger is losing existing behavior that we've forgotten exists.

Groundly already has over 1,600 passing Python tests in the audited baseline. A substantial amount of functionality is encoded in those tests, especially around edge cases.

For example:

- Cancellation races after committed writes.
- Concurrent duplicate question submissions.
- Invalid citation references.
- Interrupted indexing rollback.
- Idempotent assessment submission.
- Malformed source files.
- Host process cleanup.
- Device revocation during streaming.
- Private data exclusion from exports.
- Hostile bundle validation.

These need to become explicit migration requirements.

I'd maintain a parity matrix throughout development.

| Capability | Existing reference | v2 implementation | Behavioral tests |
|---|---|---|---|
| Create subject | Available | Pending | Pending |
| Index PDFs | Available | Pending | Pending |
| Search RRF | Available | Pending | Pending |
| Verify questions | Available | Pending | Pending |
| Submit attempts | Available | Pending | Pending |
| Export bundle | Available | Pending | Pending |
| ACP execution | Available | Pending | Pending |

A behavior can be deliberately redesigned or retired, but shouldn't disappear accidentally.

This is particularly important because we have already accepted breaking changes. Breaking compatibility and losing useful functionality are separate decisions.

---

# 7. Development workflow

I'd use an integration branch for v2 and smaller feature branches for individual phases.

```text
main
│
└── codex/v2-rebuild
    ├── codex/v2-workspace
    ├── codex/v2-contracts
    ├── codex/v2-runtime
    ├── codex/v2-subjects
    ├── codex/v2-rag
    ├── codex/v2-assessments
    └── codex/v2-frontend
```

Each completed feature would be reviewed and merged into `codex/v2-rebuild`.

Once the acceptance criteria are satisfied, we merge the integration branch into `main` and publish the new major release.

This gives us smaller, reviewable changes throughout the rebuild instead of relying on one enormous final review.

We'd also retain the existing v1 release line as a historical reference.

---

# 8. My recommendation

**I'd adopt your clean-slate rebuild idea, using C — a new branch in a dedicated worktree with preserved Git ancestry.**

| Decision | Recommendation |
|---|---|
| Development approach | Clean-slate rebuild |
| Application skeleton | Created from scratch |
| Repository | Existing Groundly repository |
| Working directory | Dedicated worktree |
| Integration branch | `codex/v2-rebuild` |
| Existing implementation | Read-only behavioral reference |
| Migration | Selective extraction and adaptation |
| Compatibility | Breaking changes permitted |
| Existing functionality | Explicit parity tracking |
| Release | Groundly 2.0 |
| Git history | Preserved |
| Remote replacement | Unnecessary |

This would also be an excellent opportunity to rewrite our project-level `AGENTS.md`, architecture rules and development skills around the new structure from day one.

**Before proceeding, I'd like to settle one distinction:** do you specifically want an independent Git repository with a clean commit history, or is your main objective a completely clean application directory where we can develop v2 independently?

If it's the latter, the dedicated worktree approach gives us essentially everything we're looking for without the complications of transferring remotes.

*I inspected the current Git history, existing worktrees and publishing configuration. No branches, repositories, worktrees, tags or remotes have been created or modified.*

> lets name the branch as v2-rebuild. also i dont care about the commit history, just a simple enough implementation

<details><summary>1 previous message</summary>

> I’ll create `v2-rebuild` in a separate worktree from `main`. That gives us an independent directory without a second repository, a remote transfer or any changes to your current checkout.
</details>

Created [v2-rebuild](~/.codex/worktrees/v2-rebuild/groundly) in a dedicated worktree.

- **Branch:** `v2-rebuild`
- **Starting commit:** `d4cc0fb`
- **Original checkout:** Untouched
- **Remote:** Existing Groundly repository

We'll keep the Git workflow simple and develop directly on `v2-rebuild`, using `main` as our reference implementation.

The next step is consolidating our architectural decisions into a formal specification, followed by establishing the clean v2 skeleton.

No application files have been modified yet.
