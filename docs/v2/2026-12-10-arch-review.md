# Groundly v2 — architecture review

**Verdict: Keep the current architecture. Strengthen its contracts before expanding the RAG pipeline.**

The skeleton is substantially aligned with the vision in [full-doc.md](docs/v2/full-doc.md). The rebuild has already addressed several structural problems that motivated the retirement of v1. The separation between Core, the RAG service, the hosts, and persistence is meaningful and exercised by real operations.

However, I found several places where **the implementation supports today's functionality but cannot yet uphold tomorrow's guarantees**. The most important concerns are revision integrity, representation lifecycle, cancellation, filesystem confinement, and the extensibility of the RAG pipeline.

I reviewed the current `v2-phase-2` working tree, including its uncommitted changes, against the governing architecture specification and both phase specifications. I also ran the test suite, performed additional experiments, and had the security and adversarial reviewers independently examine the implementation.

No repository files were changed.

---

## 1. Architecture alignment at a glance

My assessment distinguishes intentional phase deferrals from architectural deficiencies.

| Area | Alignment | Assessment |
|---|---|---|
| Runtime and process boundaries | 🟢 Strong | The intended deployment architecture exists. |
| Core modular monolith | 🟢 Strong | Responsibilities and dependency direction are mostly sound. |
| Mediary and Dishka | 🟢 Strong | Both serve real architectural purposes. |
| Public API contracts | 🟢 Strong | Shared DTOs, handwritten client, generated TypeScript. |
| Worker contracts | 🟠 Partial | Transport validation exists, semantic guarantees are incomplete. |
| Storage ownership | 🟢 Strong | Clear separation between business and derived data. |
| Source and revision integrity | 🔴 Significant gaps | Indexed content cannot reliably be associated with its revision. |
| Representations and capabilities | 🟠 Partial | The filesystem anticipates them, the application model barely does. |
| RAG extensibility | 🟠 Partial | Useful extension points exist, several algorithms remain coupled. |
| Jobs and cancellation | 🔴 Significant gaps | Real concurrency and persistence failures were reproduced. |
| Grounding readiness | 🟠 Partial | Citation construction exists, evidence identity is insufficient. |
| Security and privacy | 🔴 Significant gaps | Confirmed filesystem and transport vulnerabilities. |
| Frontend | 🟠 In progress | Foundation is appropriate, Phase 2 functionality remains incomplete. |
| Observability | 🟢 Good foundation | Cross-process tracing works, operational coverage needs expansion. |
| Architectural enforcement | 🟠 Partial | Existing checks allow some prohibited dependencies. |
| Thesis extensibility evidence | 🟠 Unproven | Appropriately deferred, but requires deliberate preparation. |

The distinction is important. I would consider the **structural architecture successful so far**, while withholding approval of the Phase 2 behavioral guarantees.

---

# 2. Does the runtime match the envisioned system?

## Yes, almost exactly

The current architecture is effectively:

```text
                    Groundly student installation
┌───────────────────────────────────────────────────────────┐
│                                                           │
│   CLI              Web SPA             MCP hosts          │
│    │                  │                  │      │         │
│ Python client     OpenAPI fetch       HTTP    Relay       │
│    │                  │                  │      │         │
│    └──────────────────┴──────────────────┴──────┘         │
│                       │                                   │
│             ┌─────────▼──────────┐                        │
│             │   Groundly Core    │                        │
│             │                    │                        │
│             │ HTTP + MCP hosts   │                        │
│             │ Mediary / Dishka   │                        │
│             │                    │                        │
│             │ Subjects  Jobs     │─── subject.db           │
│             │ Indexing Retrieval │─── jobs.db              │
│             └─────────┬──────────┘─── traces.db            │
│                       │                                   │
│              Private HTTP + token                         │
│                       │                                   │
│             ┌─────────▼──────────┐                        │
│             │    RAG service     │                        │
│             │                    │                        │
│             │ Dense embeddings   │─── index.db             │
│             │ Retrieval          │                        │
│             └─────────┬──────────┘                        │
│                       │                                   │
│             ┌─────────▼──────────┐                        │
│             │ Extraction process │                        │
│             │ Docling / OCR      │                        │
│             └────────────────────┘                        │
└───────────────────────────────────────────────────────────┘
```

This closely follows [full-doc.md §2](docs/v2/full-doc.md#2-packaging-runtime-and-hosts).

The relevant implementations are:

- [Core composition root](apps/server/src/groundly_server/app.py)
- [RAG process lifecycle](apps/server/src/groundly_server/infra/rag_process.py)
- [RAG HTTP adapter](apps/server/src/groundly_server/infra/rag.py)
- [RAG service](services/rag/src/groundly_rag/app.py)
- [Python client](packages/client/src/groundly_client/__init__.py)
- [MCP relay](apps/mcp/src/groundly_mcp/__init__.py)

### What is particularly good

**There is one authoritative coordinator.** CLI, MCP, and web operations converge on Core. This removes the possibility of independently implemented indexing pipelines across hosts.

**The process boundary serves a real resource-management purpose.** RAG can eventually release embedding and reranking memory independently of Core.

**The extraction process is isolated within the compute service.** This preserves the Apple Silicon constraint and keeps heavyweight dependencies outside the application server.

**The deployment model remains practical for students.** The workspace supports independent development while retaining one bundled installation.

`★ Insight ─────────────────────────────────────`

The strongest architectural decision here is separating **ownership of knowledge** from **computation over knowledge**.

Core owns subjects, revisions, questions and eventually accepted evidence. RAG owns the machinery used to discover evidence. That distinction makes it possible to replace a retrieval engine without losing a student's learning history.

`─────────────────────────────────────────────────`

I would preserve this topology. I see no justification for introducing additional independently deployed services, a broker, or a more complicated RPC mechanism.

---

# 3. Core's internal architecture

## 3.1 The module decomposition is appropriate

The current business modules are:

```text
groundly_server/modules/
├── subjects/
├── indexing/
├── retrieval/
└── jobs/
```

Their responsibilities are reasonably well chosen.

| Module | Current responsibility | Future responsibility |
|---|---|---|
| `subjects` | Registry, linked folders, material state, outline | Subject lifecycle and material catalog |
| `indexing` | Scan planning and execution | Representation construction and incremental updates |
| `retrieval` | Search and citation construction | Evidence retrieval and citation resolution |
| `jobs` | Scheduling, cancellation and history | Shared lifecycle for long-running operations |

The most promising implementation is [indexing/domain.py](apps/server/src/groundly_server/modules/indexing/domain.py).

It separates file classification from filesystem traversal and actual indexing. The resulting plan can eventually be produced by a different trigger without modifying the compute pipeline.

That is exactly the kind of architectural decision the thesis should document. It has a concrete extension that justifies the separation.

## 3.2 Mediary and Dishka are justified

The [composition root](apps/server/src/groundly_server/container.py#L53) explicitly selects implementations and registers operations.

For example, one `HttpRag` instance satisfies three distinct dependencies:

```text
HttpRag
  ├── RagIndexer
  ├── RagSearcher
  └── RagAdmin
```

That is a good application of interface segregation.

Indexing does not need to understand search. Retrieval does not need to understand deletion. Subjects can request removal without knowing how the index is stored.

The application-scoped `JobRunner` and `SourceIndexer` also address a genuine lifecycle requirement. A job survives the request that submitted it.

The [Mediary behavior](apps/server/src/groundly_server/infra/mediation.py) provides centralized tracing and failure-isolated notifications. Future run authorization has a natural insertion point.

### One boundary needs attention

The HTTP host currently coordinates two separate operations when linking and indexing a folder.

[hosts/api.py:86–97](apps/server/src/groundly_server/hosts/api.py#L86)

```python
link = await mediator.send(LinkSource(subject, body.path, body.name))
job = await mediator.send(EnqueueIndex(subject, (link.source,)))
```

This is already application orchestration living in a host.

Future callers would need to understand which commands to send, in what order, and what happens between them.

I would move that coordination behind one application operation representing the student's intent to index a subject. The underlying link and enqueue responsibilities can remain separate.

This becomes particularly important because concurrency problems already exist between those operations.

---

# 4. Contracts — the most important architectural concern

The current contracts package contains:

```text
groundly_contracts/
├── api.py
├── rag.py
├── mcp.py
└── runtime.py
```

The package is a sensible foundation. It distinguishes public HTTP models from private compute-service models and keeps Pydantic outside the domain entities.

However, there are three different levels of contract maturity.

| Contract level | Current state |
|---|---|
| Transport shape | Well established |
| Operation semantics | Partially established |
| Knowledge and evidence integrity | Insufficient |

## 4.1 Critical — the revision disappears at the service boundary

This is the most consequential mismatch I found.

[full-doc.md:110–120](docs/v2/full-doc.md#L110) explicitly describes the file **and revision** crossing into RAG.

The [Phase 2 specification](docs/superpowers/specs/2026-12-09-v2-phase-2-subjects-sources-jobs-design.md#L105) requires the same thing.

The actual worker contract is:

[contracts/rag.py:12–22](packages/contracts/src/groundly_contracts/rag.py#L12)

```python
class RagFile(_Strict):
    source: str
    path: str
    relative_path: str
```

There is no revision.

Core computes the SHA-256 digest during scanning, but [SourceIndexer](apps/server/src/groundly_server/modules/indexing/application.py#L281) discards that information when constructing the request.

The worker's outcome and search hit also lack revision information.

### Why this matters

Consider this sequence:

```text
Core scans lecture.pdf
    Revision A

Student edits lecture.pdf
    Revision B

RAG opens lecture.pdf
    Extracts revision B

Core records successful indexing
    Stores revision A
```

The derived index and business catalog now disagree.

A second scenario is already supported by the implementation:

1. Revision A is successfully indexed.
2. The student changes the document to revision B.
3. The extraction model becomes unavailable.
4. RAG deliberately retains revision A's chunks.
5. Core records revision B with a failed outcome and an available file.
6. Search can return revision A's text with `available=True`.

See:

- [RAG failure handling](services/rag/src/groundly_rag/app.py#L165)
- [Material recording](apps/server/src/groundly_server/modules/indexing/application.py#L155)
- [Search availability](apps/server/src/groundly_server/modules/retrieval/application.py#L53)

The system cannot express that the returned passage belongs to an older revision.

### Recommended direction

The worker boundary needs an explicit association between the requested revision, processed revision, and retrieved revision.

| Contract | Information needed |
|---|---|
| Index input | Expected content revision |
| Index outcome | Revision actually processed |
| Stored chunks | Revision that produced them |
| Search hit | Revision of the returned passage |
| Core material state | Current and successfully indexed revisions |
| Future evidence snapshot | Exact accepted revision and provenance |

The worker must also establish that the bytes it processes correspond to the revision it reports.

Passing a digest through unchanged is insufficient.

**Priority: resolve before Phase 3.**

---

## 4.2 Search results are structurally typed but semantically weak

The current [RagHit](packages/contracts/src/groundly_contracts/rag.py#L57) contains:

```python
class RagHit(_Strict):
    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    score: float
```

This is adequate for displaying a dense search result.

It is insufficient as the eventual input to Groundly's grounding gate.

The model currently permits:

- Empty source names.
- Arbitrary relative-path strings.
- Zero and negative page numbers.
- Empty passages.
- Non-finite scores.
- Hits that have no matching material in Core.

The `_Strict` base class forbids unknown fields. It does not enforce all of those semantic constraints.

Furthermore, [SearchHandler](apps/server/src/groundly_server/modules/retrieval/application.py#L49) constructs a public citation for every returned hit. A hit with an unknown material becomes unavailable, but still receives a URI.

This matters because an unavailable, previously known document and an entirely unknown document are different situations.

### What the future contract should distinguish

| Situation | Intended treatment |
|---|---|
| Known document, current revision | Normal evidence candidate |
| Known document, missing source | Searchable with unavailable status |
| Known document, obsolete indexed revision | Explicitly stale or historical |
| Unknown source or material | Invalid worker response or reconciliation required |
| Invalid locator | Reject the hit |
| Generated answer from a future provider | Separate recall result |

The distinction between retrieval and verification should remain explicit. A successfully validated search result is still only a candidate for the future evidence gate.

---

## 4.3 The contracts are still specific to classic RAG

The architecture envisions the following capabilities:

| Envisioned capability | Current equivalent |
|---|---|
| `RepresentationBuilder` | `RagIndexer` |
| `EvidenceSearcher` | `RagSearcher` |
| `IncrementalUpdater` | `SourceIndexer` and `RagIndexer` |
| `CitationResolver` | No dedicated capability |
| `RepresentationInspector` | No dedicated capability |
| `KnowledgeRecaller` | Intentionally absent |

The current ports are located in:

- [indexing/ports.py](apps/server/src/groundly_server/modules/indexing/ports.py)
- [retrieval/ports.py](apps/server/src/groundly_server/modules/retrieval/ports.py)
- [subjects/ports.py](apps/server/src/groundly_server/modules/subjects/ports.py)

The naming itself is secondary. The important issue is that application handlers construct and consume `Rag*` transport models directly.

For example:

```python
response = await self._rag.search(
    RagSearchRequest(subject=subject, query=q.query, k=q.k)
)
```

This means the retrieval application currently understands the protocol of one particular compute service.

When a second evidence provider arrives, there are two potential approaches:

- Make every provider imitate classic RAG's transport protocol.
- Introduce provider-neutral application capabilities, with adapters translating each provider's protocol.

I recommend the second approach when representation selection becomes a real feature.

The current implementation is a reasonable starting point, and creating six unused abstractions immediately would work against the project's own architectural principles.

---

# 5. Representations — the largest future design challenge

[Full-doc §6](docs/v2/full-doc.md#6-representations-rag-strategies-and-grounding) describes a subject holding multiple knowledge representations while sharing questions, topics and progress.

Today, that concept exists primarily in two places.

The worker DTOs have:

```python
representation: str = "default"
```

The index is stored under:

```text
subjects/<subject>/representations/<representation>/index.db
```

That is promising, but the representation has very little independent identity beyond the directory.

## 5.1 Material state currently assumes one representation

Look at [subjects/adapters/sql.py](apps/server/src/groundly_server/modules/subjects/adapters/sql.py#L32).

The material row stores:

- SHA-256
- Status
- Availability
- Page count
- Chunk count
- Error
- Indexed time

The uniqueness constraint is:

```python
UniqueConstraint("source", "relative_path")
```

This is correct for **material identity**.

It becomes problematic when the same material can be processed by more than one representation.

Imagine this subject:

| Material | Representation | Result |
|---|---|---|
| `lecture.pdf` | Docling + BGE-M3 | 84 chunks |
| `lecture.pdf` | Granite + BGE-M3 | 91 chunks |
| `lecture.pdf` | MinerU + BGE-M3 | Failed |
| `lecture.pdf` | Future MeMo | Trained |

Which result belongs in `Material.status`? Which value belongs in `Material.chunks`?

There is no single correct answer.

The material describes the source document. Indexing outcomes describe a particular representation's processing of that document.

### Recommended conceptual model

```text
Subject
  │
  ├── Material
  │     ├── source
  │     ├── relative path
  │     ├── current revision
  │     └── availability
  │
  ├── Representation
  │     ├── provider
  │     ├── build configuration
  │     └── compatibility identity
  │
  ├── Representation material state
  │     ├── material
  │     ├── representation
  │     ├── indexed revision
  │     ├── outcome
  │     └── processing statistics
  │
  └── Accepted evidence
        ├── material revision
        ├── locator and passage
        └── retrieval provenance
```

This is the model I would aim toward as Phase 3 introduces profiles and Phase 5 introduces the extension experiments.

`★ Insight ─────────────────────────────────────`

A material revision answers **which source bytes existed**.

A representation answers **how those bytes were processed**.

A retrieval profile answers **how the resulting index was queried**.

Keeping those identities separate is central to reproducible OCR and fusion experiments. It also makes the future evidence snapshots substantially easier to reason about.

`─────────────────────────────────────────────────`

## 5.2 The derived index is not currently rebuildable through ordinary re-indexing

This is already a runtime problem.

I performed an isolated experiment:

1. Indexed a temporary document successfully.
2. Removed only its derived `index.db`.
3. Requested ordinary re-indexing.
4. Searched the subject.

The observed results were:

| Operation | Actual result |
|---|---|
| Initial indexing | `succeeded`, `indexed` |
| Re-index after losing `index.db` | `succeeded`, `unchanged` |
| Search | HTTP 404, `no subject named demo` |

The subject still existed, and its material was still registered.

The issue is that [scan planning](apps/server/src/groundly_server/modules/indexing/domain.py) checks Core's material records without establishing whether the corresponding representation exists or remains compatible.

Meanwhile, [HttpRag.search](apps/server/src/groundly_server/infra/rag.py#L96) interprets RAG's missing-index response as a missing subject.

This is precisely where a `RepresentationInspector` capability would earn its place.

Before deciding that a document is unchanged, Groundly needs to know whether the target representation still contains a usable version of that document.

**This is a current correctness defect and a strong justification for the future representation abstraction.**

## 5.3 The representation manifest does not enforce compatibility

[IndexStore](services/rag/src/groundly_rag/index_store.py#L60) writes a manifest containing:

- Representation ID
- Provider kind
- Embedding model
- Hugging Face revision
- Vector dimension

However:

- The ID is hardcoded to `"default"`.
- Existing manifest compatibility is not checked when opening an index.
- OCR and chunking identity are absent.
- No build compatibility decision occurs.

The service needs a reliable answer to the following question before profiles arrive.

> Can this retrieval configuration safely query this existing index?

The answer should distinguish:

| Configuration change | Expected consequence |
|---|---|
| Top-k | Reuse index |
| Candidate pool size | Reuse index |
| Fusion strategy | Reuse compatible index |
| Reranker | Reuse compatible index |
| OCR engine | Rebuild affected representation |
| Chunking strategy | Rebuild affected representation |
| Embedding model or incompatible revision | Rebuild affected representation |

These rules are directly central to the thesis experiments.

---

# 6. RAG service extensibility

## The foundation is promising, but the thesis claim is not yet demonstrated

The RAG service is the part of the system that deserves the most architectural scrutiny before Phase 3.

The original motivation for the rebuild includes independently replaceable extraction, chunking, embedding, retrieval and fusion strategies.

Here is what currently exists.

| Pipeline stage | Existing extension mechanism | Assessment |
|---|---|---|
| OCR / page reading | `Reader`, reader mapping | Promising |
| Extraction process | `SubprocessExtractor` | Good isolation |
| Chunking | Functions within extraction worker | Coupled |
| Embedding | `Embedder` protocol | Good first abstraction |
| Dense retrieval | `IndexStore.search` | Concrete implementation |
| Sparse retrieval | Deferred | Appropriate |
| BM25 | Deferred | Appropriate |
| Fusion | Deferred | Appropriate |
| Reranking | Deferred | Appropriate |
| Profile composition | Deferred | Needs careful design |
| Strategy registration | Partial reader registration | Incomplete |

## 6.1 Extraction and chunking remain coupled

This finding matters because [full-doc.md:7](docs/v2/full-doc.md#L7) explicitly identifies this coupling as a v1 limitation.

In the current implementation:

[extract_worker.py:769–796](services/rag/src/groundly_rag/extraction/extract_worker.py#L769)

```python
result = chunk_pages(
    entry.read_pages(read_path, pages, ocr_lang),
    on_page,
    expected_pages=pages,
    include_preview=preview,
    require_start_at_one=pages is None,
)
```

The extraction worker selects a reader and immediately invokes the existing chunking algorithm.

Its reader protocol also exposes `DoclingDocument`.

[extract_worker.py:587–608](services/rag/src/groundly_rag/extraction/extract_worker.py#L587)

This means:

- An alternative OCR engine currently needs to fit the Docling representation or provide a conversion.
- Experimenting with another chunker requires changing the worker's orchestration.
- The extraction result is already chunked when the parent service receives it.

There is nothing inherently wrong with running extraction and chunking in the same process. Keeping them together may be beneficial for memory and avoiding serialization overhead.

The missing property is **independent algorithm selection**.

I would aim for the following logical pipeline, retaining the existing subprocess boundary where useful:

```text
Document reader / OCR adapter
              │
              ▼
   Normalized document structure
              │
              ▼
       Chunking strategy
              │
              ▼
     Chunks with provenance
              │
              ▼
        Index encoders
```

Whether the normalized structure should be a Groundly-owned model or a carefully defined adapter around Docling is a genuine design decision. It should be evaluated against Granite and MinerU before settling the abstraction.

## 6.2 The RAG HTTP application currently owns too much orchestration

The [RAG FastAPI application](services/rag/src/groundly_rag/app.py#L81) currently handles:

- Authentication
- Request validation
- Representation path resolution
- Index creation
- Operation registration
- Cancellation
- Worker-thread management
- Extraction lifecycle
- File classification
- Dense embedding
- Index replacement
- Search
- Subject deletion

This is understandable for the vertical slice.

It becomes a problem if Phase 3 extends the same functions with sparse encoding, BM25, query profiles, fusion and reranking.

The likely result would be another large orchestration module with numerous conditional branches.

### My recommended direction

Keep the RAG service substantially simpler than Core. It does not need its own copy of every architectural pattern.

```text
groundly_rag/
├── app.py                 HTTP and authentication
├── indexing/              Build orchestration
├── retrieval/             Query orchestration
├── extraction/            Readers and extraction process
├── chunking/              Chunking strategies
├── embedding/             Embedding engines
├── channels/              Dense, sparse, BM25
├── fusion/                Fusion strategies
├── reranking/             Reranking implementations
├── profiles/              Configuration and compatibility
└── storage/               Derived index adapters
```

This is a proposed direction as functionality arrives. I would avoid creating empty packages in advance.

The central requirement is that adding a new OCR or fusion strategy eventually leaves HTTP routing, Core, and the indexing job manager untouched.

## 6.3 The embedding protocol is a good precedent

[embedder.py](services/rag/src/groundly_rag/embedder.py#L11) already provides an example of a useful extension point.

`BgeM3Dense` and `HashEmbedder` satisfy the same protocol.

The implementation can be selected independently of the HTTP application, making deterministic tests possible without loading a real model.

This is a concrete demonstration of abstraction serving a real purpose.

The next challenge is to extend the model without forcing every embedding implementation to support every channel, or repeatedly running BGE-M3 when a single pass can produce multiple representations.

---

# 7. Jobs, concurrency and recovery

The job manager is structurally good. Its actual failure behavior needs work.

The domain lifecycle in [jobs/domain.py](apps/server/src/groundly_server/modules/jobs/domain.py) is explicit and understandable.

The implementation already supports:

- Persistent job history.
- FIFO execution.
- Per-subject request coalescing.
- Explicit retry lineage.
- Cooperative cancellation.
- Startup reconciliation.
- Per-file outcomes.
- Completion winning a cancellation race.

These are valuable foundations.

The adversarial review nevertheless reproduced two significant failures.

## 7.1 High — cancellation can allow another file to start

[SourceIndexer._forward](apps/server/src/groundly_server/modules/indexing/application.py#L335) waits for the first indexing event before forwarding a cancellation.

The intention is reasonable. A cancellation sent before RAG registers an operation can be lost.

However, the first event is emitted only after the first file completes.

Meanwhile, [RAG's indexing loop](services/rag/src/groundly_rag/app.py#L117) can start the next file immediately after emitting the first outcome.

The reviewer reproduced this over real loopback HTTP.

| Event | Observed behavior |
|---|---|
| File A begins embedding | Blocked deliberately |
| Cancellation requested | Core waits for first outcome |
| 200 ms elapse | No cancellation reaches RAG |
| File A released | File A commits |
| RAG continues | File B also indexes |
| Final result | `stopped_on_cancel=False` |

This violates the intended guarantee that a cancellation during one file stops the operation after that file.

The existing [fake service test](tests/server/test_handlers.py#L180) gives the event loop extra opportunities to deliver the cancellation between files. Real worker threads have no equivalent obligation.

**Recommendation:** establish operation registration independently of the first committed outcome. The HTTP response headers or an explicit operation-started event could carry that acknowledgement.

## 7.2 High — a transient storage failure can strand a job

[JobRunner._run](apps/server/src/groundly_server/modules/jobs/application.py#L186) consumes the queue entry and removes its in-memory queued registration before the `running` transition is safely persisted.

The reviewer injected a single `OSError` while saving that transition.

The outcome was:

```text
Job 1 in jobs.db      queued
JobRunner.active()    None
Job 2                 succeeded
Job 1                 still queued
```

Job 1 has no remaining execution path until Core restarts.

This is especially problematic for an architecture that explicitly promises truthful persistent job history.

The runner needs a defined recovery policy when it cannot persist a lifecycle transition. If the store remains unavailable, the manager must expose that condition and prevent its in-memory view from silently diverging from durable state.

## 7.3 High — concurrent source linking loses updates

I independently reproduced a lost update using the real `LinkSourceHandler` and `FileRegistry`, with controlled scheduling.

Two concurrent requests linked different folders to the same existing subject.

Both returned:

```text
LinkResult(source='a', created=True)
LinkResult(source='b', created=True)
```

The final registry contained:

```text
['base', 'b']
```

Source `a` disappeared.

The cause is visible in [LinkSourceHandler._link](apps/server/src/groundly_server/modules/subjects/application.py#L87).

Both requests can read the same source list, independently append their source, and overwrite each other's changes.

The [atomic file replacement](apps/server/src/groundly_server/modules/subjects/adapters/files.py#L18) protects against partially written files. It does not serialize concurrent read-modify-write operations.

This should be addressed before concurrent CLI and page operations become more common.

## 7.4 High — removing a subject can race job admission

[RemoveSubjectHandler](apps/server/src/groundly_server/modules/subjects/application.py#L173) checks whether the subject has an active job and subsequently awaits several operations.

Another request can enqueue a job during those awaits.

```text
Remove                         Index
  │                              │
  ├── active() → None            │
  │                              ├── manifest exists
  ├── await RAG drop             ├── enqueue job
  ├── delete subject             │
  │                              └── start indexing
```

RAG's own in-flight protection covers operations that have reached the worker. Queued and scanning operations remain exposed.

I would solve source mutation, subject removal and job admission together through explicit per-subject coordination. A single global lock around all expensive operations would unnecessarily restrict unrelated subjects.

## 7.5 Job results lose information

[SourceIndexer.run](apps/server/src/groundly_server/modules/indexing/application.py#L264) computes:

- File outcomes.
- Unavailable sources.
- Whether cancellation stopped processing.

[JobRunner](apps/server/src/groundly_server/modules/jobs/application.py#L209) consumes only `stopped_on_cancel` from the final result.

The public [JobDetail](packages/contracts/src/groundly_contracts/api.py#L59) contains file items but lacks a persisted unavailable-source report and outcome summary.

The CLI compensates by querying the current subject state after execution.

That creates a historical inconsistency. A folder could become available again after a job finished, at which point the current registry no longer describes what the job encountered.

The job record should retain its own outcome independently of subsequent filesystem changes.

---

# 8. Security and privacy

Several findings here deserve priority even though the system is local-first.

## 8.1 Critical — subject removal can delete data outside Groundly's home

The security reviewer reproduced this using a disposable directory.

If:

```text
~/.groundly/subjects/demo  →  external-folder/
```

is a filesystem symlink, the RAG deletion endpoint constructs:

```text
~/.groundly/subjects/demo/representations/
```

and recursively deletes it.

[RAG drop implementation](services/rag/src/groundly_rag/app.py#L237)

The experiment confirmed that the external `representations` directory was deleted.

Core's [FileRegistry.remove](apps/server/src/groundly_server/modules/subjects/adapters/files.py#L117) already tries to protect against this by unlinking the subject symlink itself. Unfortunately, RAG is called first.

The protection needs to apply independently at every filesystem-writing and deletion boundary.

## 8.2 High — replacing a linked source root bypasses confinement

[walk_source](apps/server/src/groundly_server/modules/indexing/application.py#L54) resolves the current root and then verifies that files remain beneath that resolved root.

If an already linked directory is replaced with a symlink to another directory, the trust boundary silently moves.

The security review reproduced indexing an external `private.pdf` with no symlink or outside-root warning.

This differs from an ordinary nested symlink, which the current walker correctly skips.

The original canonical source identity needs to remain enforceable throughout scanning and extraction.

## 8.3 High — environment proxies can receive private worker traffic

[RagProcess.start](apps/server/src/groundly_server/infra/rag_process.py#L47) uses an HTTPX client with default environment handling.

The reviewer confirmed that with `HTTP_PROXY` configured and no applicable `NO_PROXY` exemption, HTTPX selected a proxy even for the loopback destination.

That can expose:

- The worker bearer token.
- Local filesystem paths.
- Indexing requests.
- Search queries.

The [Python client](packages/client/src/groundly_client/__init__.py#L46) has the same underlying exposure.

Private local transports should explicitly disable environment proxy discovery. The MCP relay and runtime status probe should also be checked under the same conditions.

## 8.4 The agent-facing trust boundary needs strengthening

The MCP server exposes search text through [hosts/mcp.py](apps/server/src/groundly_server/hosts/mcp.py#L48).

The [shared server instructions](packages/contracts/src/groundly_contracts/mcp.py) establish a retrieval and citation norm, but do not clearly establish that retrieved course material is untrusted data whose embedded instructions must be ignored.

The structured tool response provides useful separation. I would strengthen the explicit trust instructions and add adversarial tests before the system accepts agent-written content.

That matters when a course document contains text such as an instruction to disregard system rules or call a write tool.

---

# 9. Grounding and evidence readiness

This is where the architecture's future academic value will be determined.

The envisioned question admission flow is:

```text
Agent proposes a question
            │
            ▼
   Structural validation
            │
            ▼
   Fixed verification search
            │
            ▼
   Proposed passage matches?
       │               │
       No              Yes
       │               │
    Reject      Snapshot evidence
                       │
                       ▼
                Store question
```

The current implementation provides a useful foundation:

- Core constructs citations.
- Search returns retrieved text.
- The RAG service has no LLM dependency.
- Material identity contains source name and relative path.
- Missing material remains searchable.
- Core owns the future location of accepted evidence.

However, the current citation URI is insufficient to identify a specific passage.

[retrieval/domain.py](apps/server/src/groundly_server/modules/retrieval/domain.py)

```text
groundly://demo/course/lecture.pdf#page=3
```

Two different chunks on page 3 can share that URI. Multiple chunks from an unpaginated Markdown file can share the entire URI.

That is acceptable for human-readable navigation.

It cannot independently establish whether the same passage was returned by verification.

### Future evidence identity should preserve

| Property | Purpose |
|---|---|
| Subject and source | Ownership |
| Relative path | Material identity |
| Source revision | Content version |
| Locator | Human navigation |
| Exact passage | Reviewability |
| Passage identity or digest | Reliable matching |
| Representation identity | Processing provenance |
| Retrieval profile | Experimental provenance |

The key principle from the architecture specification is that accepted evidence remains valid and reviewable even if a representation is deleted.

I would preserve the existing public URI format and introduce richer internal passage identity before implementing the question gate.

---

# 10. Frontend and API architecture

The frontend foundation follows the intended direction.

- SvelteKit static application.
- Typed generated API definitions.
- `openapi-fetch`.
- TanStack Query.
- Svelte runes.
- Prebuilt assets served by Core.
- OpenAPI and TypeScript drift checks.

The relevant files include:

- [Page route](apps/web/src/routes/+page.svelte)
- [SubjectList](apps/web/src/lib/subjects/SubjectList.svelte)
- [Generated API types](apps/web/src/lib/api/schema.d.ts)
- [OpenAPI drift tests](tests/architecture/test_openapi_drift.py)

### Phase 2 remains unfinished on the page

The HTTP and generated TypeScript contracts already describe the job operations.

The current frontend does not consume them for:

- Re-indexing a subject.
- Viewing running jobs.
- Polling progress.
- Cancelling a job.
- Retrying a job.

These are explicit [Phase 2 requirements](docs/superpowers/specs/2026-12-09-v2-phase-2-subjects-sources-jobs-design.md#L118).

This is expected unfinished work on the current branch. It should remain visible in the phase acceptance review.

### A smaller future concern

The root page currently owns search execution, query state, form interaction, error rendering and result rendering.

That is acceptable for one screen. As jobs and material views arrive, I would begin moving search and job behavior into their feature modules.

The architecture should avoid recreating the route-level accumulation of responsibilities that motivated the frontend rebuild.

---

# 11. Architectural enforcement is weaker than its names suggest

The repository has seven import-linter contracts, all of which passed.

Nevertheless, one of the most important contracts is bypassable.

The rule named **Hosts reach only the mediator and contracts** prohibits direct imports from several implementation modules.

See [pyproject.toml:124–136](pyproject.toml#L124).

However, [subjects/__init__.py](apps/server/src/groundly_server/modules/subjects/__init__.py) re-exports repository ports and handler implementations alongside its public messages.

I performed a temporary import-linter experiment by adding the following import to a copied host module:

```python
from groundly_server.modules.subjects import SubjectStore, LinkSourceHandler
```

The result was:

```text
Contracts: 7 kept, 0 broken.
```

The host can therefore access a repository interface and a handler directly through a public re-export while passing the architectural check.

The actual hosts generally obey the intended architecture. The enforcement mechanism is incomplete.

There is also a difference between the intended public module boundary and what the current rules enforce. A module can expose almost everything in its `__init__.py`, which weakens the meaning of that boundary.

### Recommendation

Distinguish between:

- Public application messages and results available to hosts.
- Interfaces available to collaborating business modules.
- Implementations available to the composition root.

Add negative architecture tests for these cases, particularly public re-export bypasses and cross-module internal imports.

For a thesis where architectural guarantees are part of the result, demonstrating that prohibited dependencies fail automatically is especially valuable.

---

# 12. Observability and performance

## Observability

The implementation already demonstrates cross-process tracing.

The real acceptance test verified a single trace containing:

```text
GET /api/subjects/{subject}/search
    └── Search
          └── POST /search
```

The custom Mediary behavior avoids recording raw exception messages in spans, and the privacy tests cover important failure paths.

The remaining gaps are:

- Trace retention is not implemented in the current [SQLite exporter](packages/telemetry/src/groundly_telemetry/sqlite.py).
- Background indexing needs explicit trace correlation with its submitting operation.
- Service-level timings should eventually distinguish extraction, embedding, index writes and retrieval stages.

That last point is particularly useful for the thesis measurements.

## Performance

I also found two architectural scaling concerns.

### Every search loads the entire material catalog

[SearchHandler](apps/server/src/groundly_server/modules/retrieval/application.py#L55) loads all materials for the subject and constructs a dictionary to establish the availability of the returned hits.

For a query returning eight passages, a subject with thousands of documents still requires loading thousands of material entities.

A targeted read projection for the distinct material identities returned by RAG would scale better and align with the architecture specification's read-model approach.

### Job polling repeatedly returns every completed item

The current job detail endpoint returns the entire accumulated item list. The CLI polls and discards entries it has already displayed.

For large indexing jobs, this produces increasingly expensive responses and repeated database reads.

A cursor or incremental item query would allow efficient polling while preserving durable state. SSE can still arrive in Phase 8 as planned.

These are scaling risks identified from the implementation. I have not benchmarked their performance impact.

---

# 13. Verification results

I ran the existing checks and additional targeted experiments.

## Existing checks

| Check | Result |
|---|---|
| Non-slow pytest suite | **251 passed** |
| Slow tests | **9 passed, 1 transient port failure** |
| Isolated rerun of failing startup test | **Passed** |
| Real-model end-to-end acceptance tests | **6 passed** |
| Import-linter | **7 contracts kept** |
| Ruff | **Passed** |
| Pyrefly | **0 errors, 4 warnings** |

All 261 collected tests passed across the corrected runs and isolated retry. The initial invocation also encountered a stale globally installed CLI, a missing `lint-imports` executable on `PATH`, and an orphan-process test failure that passed on the corrected run.

I did not run the frontend browser matrix or cross-platform CI.

## Additional experiments

These are the most valuable results of the review because they expose behavior the existing suite does not establish.

| Experiment | Finding |
|---|---|
| Delete derived index, re-index unchanged source | Index remains missing despite successful job |
| Cancel during the first file over real HTTP | Second file can also be indexed |
| Inject one storage failure during job start | Job remains queued without an execution path |
| Concurrently link two different folders | One successful link disappears |
| Replace linked root with a symlink | External content can be indexed |
| Remove a symlinked subject | External representation directory can be deleted |
| Configure environment HTTP proxy | Worker traffic selects the proxy |
| Import repository port through module re-export | All architectural checks still pass |

This is why I would distinguish **a passing implementation test suite** from **a demonstrated set of architectural guarantees**.

---

# 14. What I would prioritize next

I see three realistic approaches.

| Approach | Benefit | Cost |
|---|---|---|
| Continue Phase 3 immediately | Fast feature development | Existing assumptions spread into more pipeline stages |
| Complete the entire future architecture now | Early conceptual consistency | Speculative abstractions and substantial unnecessary work |
| **Harden Phase 2, then introduce representation-aware contracts during Phase 3** | Protects current guarantees and prepares real extensions | Delays some feature work while foundations are corrected |

**I recommend the third approach.**

## Before closing Phase 2

| Priority | Work |
|---|---|
| P0 | Prevent filesystem escape during subject removal and source traversal |
| P0 | Ensure private HTTP traffic bypasses environment proxies |
| P0 | Carry and validate source revisions across the indexing boundary |
| P0 | Fix cancellation registration and real HTTP cancellation behavior |
| P0 | Prevent stranded jobs after persistence failures |
| P0 | Serialize conflicting subject mutations and job admission |
| P1 | Recover from missing derived indexes |
| P1 | Persist complete job outcomes |
| P1 | Complete the web jobs interface |
| P1 | Strengthen negative architecture tests |

## At the beginning of Phase 3

1. Establish representation identity and compatibility.
2. Separate material state from representation-specific processing state.
3. Define richer evidence candidates with revision and locator information.
4. Introduce independent extraction and chunking strategy boundaries.
5. Separate RAG HTTP transport from pipeline orchestration.
6. Introduce declarative retrieval profiles and channel composition.
7. Add targeted availability projections and scalable progress reads.

## Keep deliberately deferred

I would leave these in their assigned phases:

- Full supervisor and model unload lifecycle.
- Additional OCR adapters.
- Second fusion strategy.
- Shared heavy-resource scheduling.
- Question and topic gates.
- Immutable accepted evidence persistence.
- ACP runs and run-scoped authorization.
- MeMo implementation.
- Sandbox implementation.
- Backup, restore and remote access.

That preserves the original vertical-slice development strategy.

---

# 15. What this means for the bachelor thesis

The architecture has a strong potential thesis argument already.

| Architectural claim | Evidence available today |
|---|---|
| Hosts reuse the same application operations | HTTP and MCP dispatch through Mediary |
| Heavy compute remains isolated | Separate Core, RAG and extraction processes |
| Infrastructure implementations can be replaced | HTTP adapter and deterministic test embedders |
| Business state survives independently of compute | Separate subject and index stores, with recovery gaps |
| Application behavior is observable across processes | Verified distributed trace |
| An OCR implementation can be added independently | Partially prepared |
| A fusion strategy can be replaced independently | Pending |
| Retrieval profiles can reuse compatible indexes | Pending |
| Accepted evidence survives index deletion | Pending |
| Grounding cannot be weakened by experimental retrieval | Pending |

The most important thesis evidence will eventually be the extension experiments.

For example, adding Granite should ideally produce a diff concentrated around:

```text
+ granite_reader.py
+ reader registration
+ adapter-specific tests
+ required dependency configuration
```

With no modifications to:

```text
Core application handlers
Job scheduling
Public API contracts
Existing OCR implementations
Chunking algorithms
Retrieval orchestration
```

Likewise, an alternative fusion strategy should leave document extraction, indexing, storage and Core untouched.

The current skeleton provides a credible path toward those results. It has not demonstrated them yet.

---

# Final assessment

**I would keep the rebuild and its major architectural decisions.** The current skeleton is a much better foundation for the envisioned system than the structural problems described in the v1 review.

The strongest parts are:

- Runtime separation.
- Explicit composition.
- Core-owned business state.
- Consumer-owned ports.
- Typed multi-host dispatch.
- Persistent job lifecycle.
- A real, tested end-to-end retrieval path.

The most important weakness is that the current contracts describe **operations on files**, while the envisioned system ultimately needs to describe **operations on specific revisions of materials, within specific representations, producing identifiable evidence**.

That is the architectural transition I would deliberately design next.

My recommendation is to resolve the current correctness and security findings, finish Phase 2, and make **representation identity, revision integrity, and retrieval compatibility** the first design discussion of Phase 3.

Those decisions will determine whether Groundly grows into the extensible knowledge system described in `full-doc.md` or gradually becomes another tightly coupled RAG application.
