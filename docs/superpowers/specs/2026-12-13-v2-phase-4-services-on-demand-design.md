# v2 Phase 4 — services on demand and the model lifecycle

**Design for review · 2026-12-13.** Implementation and acceptance are pending.
Parent [v2 architecture](2026-12-09-v2-architecture-design.md) · prerequisite [Phase 3](2026-12-11-v2-phase-3-hybrid-retrieval-design.md) · [parity matrix](../../v2/parity.md).

## 1. Intent and scope

A student can start Groundly without allocating a model, prepare a laptop for offline study, use the same local pipeline from every host and reclaim memory without losing work. A developer can tell why a worker stopped and measure what the process boundary buys.

[PR #58](https://github.com/paulhondola/groundly/pull/58) matched v1 retrieval quality. It also exposed the cost of first use. Some search timeouts are now 600 seconds. Core starts RAG eagerly, even though the models already load lazily and have idle timers. The [Phase 3 review](../../v2/2026-12-13-phase-3-architecture-review.md) identified a port allocation race. This phase closes that race and separates process lifetime, model residency in RAM and installation on disk.

**Goals.** One supervised RAG process, independent resource lifetimes, complete offline preparation of the default pipeline, durable explicit installation, passive diagnostics and measured recovery. Preserve the existing citation, ranking, privacy and job guarantees.

**Non-goals.** Additional engines, extraction/chunking separation, source-local settings, profiles and representation selection stay in Phase 5. Verified extraction bytes and immutable evidence remain separate obligations before the Phase 6 gates. Agent services and SSE wait for Phase 8. General configuration commands, trace UI and external export wait for Phase 9. No pause/resume, resource scheduler, model version chooser, rollback command, plugin discovery, metrics dashboard or automatic replay.

**Failure conditions.** A probe warms a worker, an unload silently cancels work, a model operation changes student data or another application's cache, an incomplete download appears ready, or an offline run attempts a network fetch. A model download must never send course data. Inference stays local and key-free.

## 2. Approaches

The design session selected one spec with nine independently demonstrable increments. Splitting supervision and models into separate phases would separate the admission and shutdown rules from the operations that exercise them.

| Decision | Chosen approach and trade-off | Alternatives considered |
| --- | --- | --- |
| Supervision | A small reusable process supervisor plus RAG-specific integration. Only RAG exercises it today. | RAG-only code would repeat process mechanics later. A generic orchestration framework would speculate about Phase 8. |
| Ownership | Groundly owns all managed artifacts. Extra disk use buys predictable removal and offline operation. | Shared or borrowed caches save downloads but leave ownership ambiguous. |
| Preparation | Default automatic acquisition across hosts, explicit offline policy and a durable install command. | Mandatory installation adds setup friction. Interactive first-use prompts cannot serve an unattended MCP call. |
| Scheduling | Independent FIFO lanes, one index and one install running at most. Accept transient memory overlap. | One queue blocks unrelated downloads. A shared permit adds coordination and deadlock risk for infrequent installations. |
| Failure | Fail affected calls, restart on next demand. Keep completed artifacts. | A transparent query retry could start another download and hide a crash. Global rollback discards useful work. |
| Inspection | Bundled catalog plus RAG-published installation manifest. Reports can be stale until reconciliation. | Waking RAG defeats passive inspection. Teaching Core cache internals couples it to adapters. |

## 3. Ownership and contracts

- **Core** reads settings once, coordinates admission, keeps durable jobs and exposes typed operations. The new `system` module owns `GetStatus` (moved from retrieval), whole-service unload and internal idle shutdown. The `models` module owns inspection and model commands. The jobs module owns scheduling, cancellation and history. Each consumer declares narrow ports. Dishka wires implementations and the app-scoped supervisor. Keep module public APIs, import rules and the subject admission lock intact.
- **Dispatch.** CLI → handwritten Python client → Core HTTP → Mediary. Web consumes generated OpenAPI types. MCP continues to dispatch the existing operations directly. No new MCP management tools. The runner and timers dispatch private `RunIndexJob`, `RunInstallJob` and `StopIdleWorker` commands through Mediary. Each execution has its own scope, independent of the admitting request. Only Core's process lifetime sits outside dispatch. No transaction spans a worker call.
- **RAG** owns the registry, fetches, conversion, artifact validation, installation manifest, resource use and eviction. Its extraction child consumes prepared local assets. It owns no Core job state. Core never imports RAG implementations, model libraries or an embedding backend. RAG remains a lean pipeline without Mediary.
- **Transport.** Core owns strict public and private DTOs in `packages/contracts`. Extend existing status and job APIs, add model inspection and install, uninstall and unload operations. Model and status inspection are passive. Reject foreign browser origins and cross-site Fetch Metadata before dispatch on compute-triggering GETs such as search. Preserve legitimate non-browser clients and the MCP Origin guard. Mutations use JSON POST with existing Host and Origin protections. Private calls carry a fresh worker credential. Validate model IDs, outcomes, operation identity, progress, state, sizes and failures at the boundary. Report safe causes, never raw validation inputs. Update Python client, OpenAPI, generated types, CLI, page header and job consumers together. Keep the existing polling model.

## 4. Configuration and service lifetime

Core reads `~/.groundly/config.toml` (under `GROUNDLY_HOME` when set) before publishing readiness. Missing file or keys use these defaults.

```toml
[models]
offline = false

[models.idle]
embedder_seconds = 600
reranker_seconds = 300

[services.rag]
idle_seconds = 900
```

Require a boolean and nonnegative integer seconds respectively. Reject booleans as integers, fractions, negatives and malformed settings with the offending key and expected form. Zero disables that timer only. No ordering constraint. Process exit always releases its models. The extraction child releases OCR resources after every index job, including failure and cancellation. Core passes the same validated snapshot on every spawn until restart. No watcher or subject override. Offline mode forbids model network access, including metadata checks, redirects to online fallback and forced downloads. Loopback communication remains available.

### Supervisor contract

`groundly start` starts Core alone. A dispatched operation needing RAG acquires access through `ensure()`. One caller starts the worker, concurrent callers share its readiness result. Use a listener bound on private loopback throughout handoff, or let the child bind port zero and report it through a private startup channel. Never release a probed port and bind it later. Authenticate readiness before sending business data, bypass environment proxies, bound startup and cleanup, keep secrets out of logs, command lines and extraction children. Retire the old client and token on every exit. Core shutdown and abrupt parent death must leave no orphan workers or descendants.

| State or event | Result |
| --- | --- |
| Stopped or crashed, new demand | Start a fresh generation. A failed start cleans up and fails all waiters with a cause. No background restart. |
| Ready | Admit work atomically with activity tracking. Count a logical index or install job across all stages, including waits and gaps between calls. |
| Last use ends | Start the service idle window. Each model separately times from its own last completed use. Probes and progress polls never reset timers. |
| Idle timer fires | Internal command rechecks generation, deadline and activity before stopping. A new admission that wins the race keeps the worker. |
| Whole unload | Close admission, drain existing users, stop and reap the process. Repeated requests coalesce. A stopped service stays stopped. |
| Draining or stopping | Permit completion, cancellation and passive status. Reject new interactive compute with a retryable cause. Accept new jobs durably, defer their execution until stopped. Core-only operations continue. |
| Stopped after drain | Queued work can immediately start a fresh process. Unload has no pause semantics. |
| Unexpected exit | Fail every affected call and running job with a bounded worker cause. Preserve committed work. A later independent request or queued job may start RAG. Never replay the failed operation, including reads. |

An accepted whole unload reports whether shutdown is pending or complete. Do not kill busy work to meet an unload deadline. A client timeout or disconnect alone does not establish worker completion. Track actual execution through cancellation acknowledgement, terminal outcome or confirmed process death. Distinguish slow, unreachable and crashed workers. Keep Phase 3 cold-search timeouts and named failures. Core shutdown retains Phase 2 interruption semantics.

### Command behavior

| CLI operation | Effect |
| --- | --- |
| `groundly models` | List available resources, role, installed revision/state, loaded state, default pipeline readiness and any acquisition progress. Never start RAG. |
| `groundly models install [id] [--force]` | Enqueue one global job for the named resource and dependencies, or the complete default pipeline for this platform. Report ID and follow progress. |
| `groundly models uninstall [id] [-y/--yes]` | Preview removals, retained shared artifacts, readiness impact and potential automatic reacquisition. Confirm unless skipped. Reject busy targets immediately. Absence succeeds. |
| `groundly models unload [id]` | Without ID, drain and stop RAG. With ID, evict only that idle model, keeping RAG alive. Busy target fails immediately. Already unloaded succeeds. Preserve all downloaded files. |
| `groundly status` | Print the component tree and lane summary by default. Never start RAG. |

Unknown IDs fail by name. No paths, model URLs, executable configuration or arbitrary revisions from clients. Uninstall of an idle loaded target first evicts it. Active use includes dependency reservations, downloading and conversion. Check and reserve the full affected set together before mutation, including after confirmation. A competing operation cannot slip between a busy check and deletion. Warn about queued work that can download a removed model again. Never remove subjects, source files, indexes, evidence or progress. A new use can reload an evicted resource.

## 5. Installation and offline guarantees

### Discovery and ownership

One set of RAG declarations supplies a packaged, data-only catalog readable by Core through a typed contract, even on a fresh machine. Include stable ID, display name, role, pin or artifact version, dependencies, default membership, platform and optional requirements. Validate uniqueness and dependency closure. Keep model-specific names and cache logic out of Core. A new adapter supplies its declarations through registration.

A **model** is a manageable resource. An **artifact** is a versioned file set or conversion that resources may share. The default pipeline requires the pinned BGE-M3 weights and tokenizer, BGE reranker, Docling layout and extraction assets, RapidOCR assets for the default configuration, and applicable platform conversions. Include transitive requirements. Preserve MLX/torch interchange tolerance, and keep torch out of long-lived Apple Silicon processes. Optional future engines require separate selection.

RAG confines downloads, staging, conversions and third-party caches to Groundly's private `models/` tree. Use dedicated locations such as `huggingface/` and `converted/`. Neither consult nor clean global user caches. Keep the [download policy](../../v1/infrastructure/security.md) for Hugging Face pins and SHA-256-pinned RapidOCR assets from modelscope.cn. Forbid undeclared fallbacks, ambient credentials, telemetry and remote code. Configure third-party libraries and subprocesses accordingly. Reject escaping or symlinked storage paths and untrusted deletion targets. Derive mutations from owned identities and validated locations. Verify completeness and integrity before publication. Keep the RAG credential and student data away from download requests.

RAG is the single writer of `models/manifest.json`. Serialize the short publication step across all resources. Merge each change into the latest committed state, atomically publish it and coordinate dependency cleanup with reservations. Independent downloads and conversions can overlap outside this step. It records confirmed installed identities, revisions, platform conversions and consumer requirements. Core reads validated metadata only. Compare against the bundled catalog to distinguish missing, installed and outdated. Missing initial manifest means no confirmed installs. Unreadable or invalid state means unknown with a diagnostic. Label passive readiness as last confirmed. Reconcile against actual files on RAG startup and before use, repairing stale metadata after interrupted publication or external deletion. Startup reconciliation performs no downloads or automatic removal of old revisions.

### Acquisition and replacement

1. Resolve the requested dependency closure. Normal acquisition skips valid artifacts and prepares missing conversions from local files first. Online first use is automatic for CLI, web and MCP. Offline missing resources identify the exact requirement and how to prepare it online. A disabled reranker is unnecessary for that search.
2. Share one in-flight acquisition for each artifact identity, pin and platform target. Share progress, result and named failure across jobs and requests. A consumer's cancellation detaches it. Stop the underlying operation cooperatively only when the last consumer withdraws. Never publish partial work or assume non-interruptible conversion has stopped. A later call can try again.
3. Stage and verify privately, then publish atomically. Keep the working installation intact until replacement is ready. An ordinary install fails at the first failed resource, retaining earlier committed resources. An explicit retry reconciles disk state and skips valid completed work. Use library-supported resumption only.
4. `--force` requires fresh downloads and fresh applicable conversions at the same catalog pins, even on a cache hit. Reject offline or busy replacement. Keep the prior working resource intact on failure. On successful replacement, invalidate every affected resident instance before releasing reservations or waiters, even with idle eviction disabled. The next use loads the new generation. A normal cache hit cannot satisfy a force request. Record forced replacements already completed within a failed job so a linked retry resumes remaining work.
5. On a catalog update, report outdated revisions. Replace on explicit install or actual demand. Reclaim superseded artifacts only after successful replacement and once no installed resource or active operation requires them. Compute retention from declarations and installed requirements, without persistent reference counters. Preserve shared tokenizer files while another consumer requires them.
6. Reinstalling the same pin preserves index compatibility. Embedding changes follow existing representation checks and rebuild on the next appropriate index operation. Reranker changes leave indexes compatible. Phase 5 supplies extraction identity. The model manager never rebuilds an index.

Success of the default install means a fresh process can index supported materials including scanned PDFs, retrieve and rerank, unload, restart and repeat with external networking blocked. A tokenizer-only snapshot is insufficient. Report per-resource stage and available progress through existing polling and status, including acquisitions attached to interactive requests.

## 6. Job execution and diagnostics

### Two independent lanes

| Lane | Admission and execution |
| --- | --- |
| Index | Keep Phase 2's global FIFO, one running, at most one waiting per subject with source merging. Subject admission still serializes linking, retry and removal. |
| Install | Global FIFO, one running, independent of subject locks. Explicit submissions have their own job IDs. No fabricated subject. |
| Interactive | Search and page reads remain requests. Automatic acquisition belongs to the caller, including when it joins an explicit install. |

No shared memory permit. Both lanes may compute at once. Preserve file outcomes and add typed resource outcomes to `jobs.db`. Evolve existing v2 storage and public contracts without losing job history. Existing clients and the page must handle global jobs without treating them as subject jobs. Phase 2's queued, running, cancelling and terminal states apply to both lanes. Keep cancellation cooperative, record the actual winner of a completion race and preserve committed results. Closing the admission request never cancels a durable job. Core restart marks unfinished jobs interrupted. Only an explicit retry creates a linked attempt. Job history survives trace pruning.

### Index cancellation and missing dependencies

Preserve the [Phase 2 file boundary](2026-12-09-v2-phase-2-subjects-sources-jobs-design.md). Acquire and reserve known requirements before starting extraction for a file. Cancellation while waiting detaches that consumer and leaves the unstarted file without an outcome. Once file processing begins, finish the file, report its committed outcome and stop before the next. If a lazy dependency emerges within the current file, retain that consumer until the file outcome. A cancellation that loses to completion records success.

A missing requirement specific to some files (for example OCR) fails those files by name and preserves older chunks. Continue with unaffected files and reuse the same failure for that requirement within this run. If the run cannot proceed at all because a common prerequisite is missing, fail the job once with that cause. Keep earlier commits. No acquisition for an empty plan or an unchanged file. Test missing OCR in a mixed folder, a missing common embedder and cancellation before and after the file boundary.

### Status and tracing

A passive `GetStatus` reports Core version and address, process state, safe reason for last termination, resident memory per live process, RAG's extraction child and loaded models, plus running and queued counts by lane. Use `psutil` as a direct dependency. No estimated per-model RSS. Query live children through bounded authenticated health checks. If probing fails, report unavailable details without confusing a slow worker with a confirmed crash. Keep last termination in memory only. For example, after a whole unload with an empty queue, the expected shape is

```text
Core     Running   124 MB
└─ RAG   Stopped   Manual unload
Jobs     Index 0 running, 0 queued   Install 0 running, 0 queued
```

Link each background execution span to its original admitting operation. Later requests merged into a waiting index job record the existing job ID on their own spans. A retry links to its new admission and records the prior job ID. Propagate trace context to RAG. Include trace and span IDs in logs. Each process batches its own local spans. Core prunes `traces.db` at startup and hourly to seven days. A tracing failure cannot change a committed result.

Trace worker starts, exits, resource download, conversion, loading and eviction, scan, extraction, chunking, embedding, persistence, retrieval channels, fusion, reranking and job transitions. Bound attributes to approved values such as job ID, subject ID, ordinal, counts, engine, durations and safe outcomes. Exclude course text, filenames, paths, queries, credentials, raw errors and payloads. No spans per polling tick, token, vector, download chunk or candidate. Keep polling and status free of activity side effects.

## 7. Nine increments and their exit checks

Each increment ends with a working demonstration and tests. Introduce private dispatch, instrumentation and contract changes alongside the first dependent behavior. The final increments complete coverage. Keep the public install operation job-backed from its first release.

| # | Scope | Demonstration required before moving on |
| --- | --- | --- |
| 1 | Supervisor foundation | Start Core without RAG. Race the first callers and see one authenticated worker. Kill it during a request, observe failure once and restart on new demand. |
| 2 | Configuration and resource lifetime | Show deterministic independent eviction, zero timers, draining with active work and manual unload. Cover stale timers and Core teardown. |
| 3 | Catalog and dedicated storage | List supported models without starting RAG. Reconcile stale installation state and preserve an unrelated shared cache. |
| 4 | Acquisition | Index and search with missing weights. Demonstrate one shared acquisition, cancellation by one or all callers, failure recovery and offline refusal. |
| 5 | Management operations | Exercise RAG's typed install and replacement operations through the private contract. Demonstrate targeted unload, confirmed uninstall, retained dependencies, clean forced replacement and obsolete revision cleanup. |
| 6 | Persistent installation | Expose CLI and HTTP install through the independent lane. Follow, reconnect, cancel, interrupt and explicitly retry. Run indexing in parallel. |
| 7 | System status | Show the component tree, lane summaries and last exit cause in all service states. Poll without waking or extending worker lifetime. |
| 8 | Observability | Follow both internal job commands from admission across processes. Check merged requests, trace hygiene, retention and log correlation. |
| 9 | Acceptance and parity | Run the offline exercise, lifecycle bench and retrieval comparison below. Record measured evidence and close only proven parity rows. |

## 8. Acceptance evidence

Use deterministic clocks, stub models, real temporary SQLite and in-process HTTP for routine cases. Use real subprocesses for supervision and isolation. Run heavyweight tests separately with isolated homes. Preserve Phases 1–3 acceptance behavior except the explicitly changed readiness and lifecycle expectations.

1. Exercise every transition in §4, including cold concurrent admission, failed startup, stale callbacks, crashes during search and mutation, and shutdown with an active extractor. No replay or orphan processes. Verify fresh credentials, loopback isolation, rejection of malformed worker reports and no extraction child token leakage. A cross-site search must cause zero starts or downloads. Check destination, credential and telemetry restrictions during online preparation.
2. Hold an index job between files, request unload twice, submit another job, reject an interactive request, cancel or finish the first job and observe drain followed by queued demand. Race an uninstall with acquisition. Prove busy rejection and no accidental deletion. Verify invalid config, restart-only updates and zero timers.
3. Prove §5 with partial caches, missing conversions, shared tokenizer, converted-only removal, prompt rejection, `-y`, forced replacement failure, interrupted publication, tampered manifests, path confinement and an unrelated cache sentinel. Confirm neither subject data nor index identity changes on same-pin reinstall.
4. Exercise both lanes simultaneously. Preserve prior v2 jobs, completed items, retry links, reconnectable progress, cancellation races and interruption on restart. Verify cross-host deduplication including an install joined by a search. Cancel each consumer in turn. Finish two distinct resource acquisitions concurrently and verify both manifest entries survive. Force replacement with model and service timers at zero and prove the next use loads the new weights.
5. Check passive inspection before first use, after idle exit and after crash. Verify retention across startup and an hourly tick, linked spans and redaction using synthetic private strings. Verify architecture boundaries, generated contracts, the existing MCP surface, CLI and web consumers.
6. **Offline exercise.** In an empty, isolated home install the default pipeline online. Restart with offline mode enabled, no ambient model cache and external connections denied and monitored for the process tree. Index the supported fixture set including a scanned PDF, perform cited hybrid retrieval with reranking, read a page, unload, restart and repeat. Require zero attempted external fetches. Remove a required asset and prove a named offline failure. Run on MLX and non-Apple backends.
7. **Real lifecycle benchmark.** Drive the bundled product via its public hosts. Record commit, machine, backend, pins, timers, cache conditions and sample interval. Measure Core-only startup latency and idle RSS, indexing wall time and peak process-tree RSS, a cold search on an existing index with installed weights, warm p50/p95, before/after RSS at each model eviction and service exit, remaining Core RSS and next-use latency. Repeat unload and activation cycles, tracking child PIDs and residual memory. Report concurrent install/index peaks separately. Distinguish download time from a cold model load. Check worker exit and successful reuse directly, since allocator behavior affects RSS.
8. **Retrieval and parity.** Use the [baseline](../../v2/baseline.md) digest and Phase 3's 50 apd queries. Require unchanged reranked quality at recorded precision (exact@8 0.940, within-one@8 0.980, MRR within-one@8 0.835). Compare with Phase 3's 623.6/875.5 ms search p50/p95, 234.9 s indexing and 4,272 MB peak RSS. Record measurements without arbitrary latency or RSS cutoffs. Commit a summary here only after execution. Keep raw results and course materials out of git.

Use v1 at `d4cc0fb` as a behavioral reference. Port the intent of `tests/cli/test_cli_models.py` (bare inspection, cache hit/miss, force, conversion, named failure, confirmation, absent and converted-only removal) and `tests/llm/test_llm_embeddings.py` (last-use timing, active iterator and reload). The four Phase 4 entries in the parity matrix stay pending until named v2 tests prove them. Manual unload and supervision are new.

## 9. Design calls to check during review

The following details fill gaps in the discussion and can be revised independently.

- Apply the file cancellation and dependency failure policy in §6 to implicit acquisition. It keeps the Phase 2 outcome rules while allowing cancellation before a file starts.
- Bare uninstall targets the default pipeline. Explicitly selected optional resources survive. Revalidate the preview at commit and ask again if destructive targets expand. A stopped service may start for a confirmed disk mutation. Passive preview and memory-only unload never start it.
- Treat unload during startup as a drain of already admitted work. Count active work against its original process generation so late completions cannot release a replacement's reservations. During draining, an active job can still acquire its remaining dependencies.
- Bundle a data projection of the RAG declarations with a drift check. Reject unknown keys in the Phase 4 settings sections. Use the same private cache on every launch within a home. No migration or deletion of old external caches.
- For a force operation already in progress, new consumers of the same target join the acquisition. They see its success or failure together. A subsequent call can use the preserved prior installation after failure. Test this ordering and the reverse, where an active user prevents force.
- Publish a complete replacement resource and its conversions together. Force applies to the selected closure, and busy checks include shared artifacts. Keep externally visible state on the last good generation until the switch. Clean abandoned private staging safely during reconciliation.
- Leave precise routes, DTO names, listener handoff choice, storage migration details, atomic filesystem primitives, polling intervals and benchmark repetition counts to the builder. Keep those decisions within the guarantees above.
