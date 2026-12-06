# Phase 2 · Local traces for every Groundly user

**Design draft · 6 December 2026 · baseline 91f1c44**

[Phase 1 · Architecture](2026-12-06-01-architecture-design.md) · [Phase 3 · Research](2026-12-06-03-research-design.md) · [Security policy](../../infrastructure/security.md)

## Decision to test

Give every local installation a useful trace view with no account, network dependency or research workspace. Start with a small Svelte timeline for Groundly operations and an OpenTelemetry-compatible representation. Compare it against existing viewers using the same synthetic traces before committing to a larger UI. The comparison below is a documentation and code review. No external viewer has been deployed or benchmarked.

A student should be able to answer “Why did my questions fail?”, “Did anything get written?” and “Can I safely try again?” A developer should be able to separate queueing, host startup, tool execution, local inference and verification. A full trace means every observable operation and its known gaps. A host's hidden reasoning, internal calls, token use and cost can remain unknowable.

## Relationship to the parallel host-agent proposal

The separate draft at commit `924a59a` on `feat/host-observability`, titled *Host-Agent Observability, Local traces.db & Universal Audit/Strict Policy*, covers page runs in more detail. It is a design input, not evidence of shipped behavior. Reuse its private `traces.db`, incremental capture, run-strip entry and Svelte waterfall concept. Use one inspector and one store across both scopes. A dialog can provide quick inspection with a route for history and refresh.

| Question to settle before implementation | Host-agent draft | Recommendation for this phase |
| --- | --- | --- |
| Scope | Page runs only, external MCP stays in activity | Begin with page runs, then extend structural tracing to independent MCP, indexing and retrieval. |
| Content | Prompt, emitted reasoning, messages and tool bodies, capped per field | Collect structured facts by default. Require a separate privacy decision before retaining raw content. |
| Retention | 14 days or 200 traces | Compare that limit with the time and size budget below on long indexing traces. Choose one policy before release. |
| Export | Environment-driven OTLP delivery | No implicit activation through inherited environment variables. Use synthetic viewer comparisons until an explicit transfer decision. |
| Isolation | Configurable policy, audit by default | Phase 1 owns qualification. A recorder reports the outcome even when enforcement stops a run. Recording failure must never disable enforcement. |

## What exists and what is missing

| Existing evidence | What to retain | Where it loses detail |
| --- | --- | --- |
| Runner and neutral events in `groundly/web/runs.py` and `driver.py` | Queue, process lifetime, audit actions and observed tool IDs | Launch can fail before a live snapshot. Steps and StreamTracker condense events. |
| SSE and `web/src/lib/run.svelte.ts` | Responsive live feedback and reconnect behavior | The UI keeps 50 steps and 2,000 stream characters. A page reload cannot reconstruct history. |
| `groundly/mcp/activity.py` and `activity.db` | Lightweight private status for hosts and indexing | A tool end does not prove acceptance. Client labels and session IDs do not identify individual calls. |
| `mcp/page_flow.py` and `web/acp_driver.py` | Authoritative scoped outcomes when ACP omits raw output | Temporary JSONL matches the first row with the same tool name. Two overlapping searches can be reversed. The file is removed at cleanup. |
| `mcp/forward.py` | One logical activity entry for forwarded work | Marker headers identify a route, never a trusted caller or unique operation. |
| `retrieval/vector.py` | Actual shared batch and stage work | Timing only search misses tree grounding and question verification. |

Capture before presentation truncation. Explicitly select safe facts at their source. Never persist the raw event stream or copy temporary outcome files into history.

## What the student sees

Add **View trace** to the existing RunStrip and StatusPanel when local evidence exists. Offer recent traces from the status panel so a CLI index or independent MCP call is discoverable after it finishes. Keep the subject page and its current progress display usable when recording is disabled. A dedicated same-origin route in `web/src/lib/router.ts` supports refresh and browser back. Closed and failed jobs remain accessible until retention expires.

Illustrative detail view for a completed host turn with a rejected submission. All timings are synthetic. The uncertain search is shown separately.

```text
Write questions                              No questions saved
Host completed · 3 rejected · 1 uncertain link       8.4 seconds

Elapsed time          0              4              8 s
Queue                 ▒
ACP startup            ███
Host turn                 ███████████████████████████
  Submit questions                           ███████
    Verify citations                         ██
    Retrieve evidence                          █████

Related activity · parent unknown
  Search A                         ███
  Search B                          ████

Selected step    Verify citations
Outcome          3 citations could not be resolved
Saved            0 questions
Evidence         Groundly gate
```

Use an expandable ordered list with CSS timing bars, outcome text, source and duration. Give each row a keyboard-operable disclosure. Provide a text-only reading order, focus restoration, accessible status labels and narrow-screen rows without horizontal dependence. Do not rely on color. Selecting a failed step shows a safe explanation and whether a write is confirmed, rejected or uncertain. An expired trace displays a clear empty state. Never offer automatic retry for an uncertain write.

## What to record

A trace groups one operation. A span records one timed part of it. Use random trace and span IDs compatible with [OpenTelemetry's trace model](https://opentelemetry.io/docs/specs/otel/trace/api/). A parent expresses known containment. Links express known relationships outside that tree. Unknown matches stay unpaired. An OpenTelemetry SDK or collector is optional.

| Entrypoint | Root and children | Key outcomes |
| --- | --- | --- |
| Page map, write or grade | Enqueue → resolve → launch → ACP handshake → turn → tool observations → cleanup | Requested and confirmed model settings, queue wait, stop, timeout, host result, isolation result, gate results |
| Independent MCP request | One root per call unless reliably correlated. Forwarding and execution are distinct steps | Local or warm execution, failed dispatch, tool result, acceptance and write certainty |
| CLI or page indexing | Run → file ordinal → extraction → chunking → embedding batches → store | Counts, cache reuse, worker replacement, timeout, rollback, skipped source |
| Retrieval from any caller | Batch → encoding → dense, sparse and BM25 → fusion → details → optional reranking | Caller kind, effective pool, batch sizes, channel counts, score kind and hit count |
| Verification | Gate → citation resolution and evidence retrieval → decision | Accepted, rejected and recorded counts with bounded reason codes |

Record start time for display and monotonic elapsed time per process. Preserve local sequence and producer identity. Never subtract unrelated monotonic clocks. Display overlap and incomplete spans explicitly. Count shared batch work once. A missing duration or usage value is unknown. A host turn includes its child tools, so summing their durations double-counts work.

Use a small, versioned allowlist of attributes per operation. Store bounded, validated implementation identifiers and revisions, never raw settings objects. Distinguish operational failure, gate rejection and policy violation. A successful process exit alone establishes none of the latter outcomes.

### Correlation under failure

```mermaid
sequenceDiagram
  participant R as Runner
  participant A as ACP host
  participant M as Scoped MCP
  participant W as Warm start
  R->>A: Launch with run context
  A->>M: Tool request
  M->>M: Assign local execution ID
  M->>W: Forward with child context when eligible
  W-->>M: Gate result or transport error
  M-->>A: Return tool result
  A-->>R: Observed tool update if emitted
  R->>R: Settle host and policy outcomes
```

1. Allocate the root before launch. Propagate run context explicitly across queue threads, ACP setup and scoped MCP configuration. Use per-request context for warm extraction workers. Never put a user's trace identity in a global shared model instance.
2. Generate a unique execution ID at the MCP entry point. Carry it with the private outcome and the forwarded child. Preserve existing activity deduplication and first-map acceptance. Treat incoming context as untrusted metadata. Reject malformed IDs, prevent cross-workspace joins and never use trace context for authorization.
3. ACP call IDs and MCP request IDs may belong to different namespaces. Only join when an adapter can prove a mapping. A new local ID alone cannot establish it. Otherwise show both observations under their known run, count writes from the gate once and expose missing links. Test two searches completing in reverse order, one without raw output.
4. A failed pre-send connection may fall back locally. After dispatch, preserve unknown write status until authoritative evidence arrives. Never repeat the write to improve trace completeness. A late gate result can update observed facts without rewriting the recorded cancellation.
5. Independent agents may expose only Groundly tool calls. Never invent a parent conversation from host name, timing or subject. A benchmark comparing native and ACP launchers requires a separately controlled reference and equivalent capture. Production stays ACP-only.

## Storage and privacy proposal

Use a disposable, workspace-local trace database separate from activity, progress and subject stores. Proposed starting limits are seven days and 64 MiB of retained trace records per workspace. Validate the budget under indexing load and account for SQLite WAL overhead separately. Prune oldest completed traces first. Cap per-trace detail and mark omissions during long runs. Preserve root outcomes preferentially. Store owner-only under the selected Groundly home with SQLite WAL and busy_timeout on every connection, bounded writes and PRAGMA user_version checks on open. Refuse unknown newer versions without interrupting the operation being traced. Clearing trace history must leave activity and learning data alone.

Recording should be best effort. Bound queues, count dropped observations and avoid holding the Runner lock or a subject transaction during trace writes. Never stall a chore waiting for a viewer. An interrupted producer leaves an incomplete span. Lock contention, full disk or a broken recorder cannot change gate decisions, tool results or indexing rollback. Explicit disable and clear controls must work without a viewer.

Exclude prompts, generated text, reasoning, query strings, arguments, raw results, answers, chunk text, file paths, filenames, environment variables, credentials, stderr and free-form exceptions. Use file ordinals and bounded error categories. A local detail view can resolve authorized source labels separately when necessary. Exclude trace files from bundles, imports, backups and restore. Test deletion and retention. No browser telemetry, cloud collector, export button or external endpoint by default.

**Policy review before release.** Decisions 52–54 and 60 and the security document constrain private activity, remote sessions, forwarding and backups. Persistent structural trace data is a new private artifact. Document its contents, retention and exclusions before enabling capture. Restrict list, detail, live updates and clear to the loopback listener, including on a dual-socket server. Apply the existing same-origin JSON write guard to clear. Treat every displayed value as untrusted text. Never render host-provided markup. Paired remote users retain existing status. Extending full traces to remote sessions requires a deliberate permission and revocation design. All ordinary local users get tracing without research mode.

## Build or integrate a viewer?

| Option | Integration and strengths | Costs and constraints | Proposed use |
| --- | --- | --- | --- |
| Small native Svelte view | Reuse RunStrip, StatusPanel, route handling and typed web client. Render a nested list from the local store. Directly explain gate decisions, missing evidence and cancellations. | Groundly owns keyboard access, layout, live updates and large-list performance. | Default candidate for every installation. Limit scope to recent list, timeline and detail. |
| [Jaeger](https://www.jaegertracing.io/docs/latest/deployment/frontend-ui/) | Standard trace waterfall. Supports a trace page with `uiEmbed=v0`. A deep link is simpler than a frame. [Local setup](https://www.jaegertracing.io/docs/latest/getting-started/) can receive OTLP. | Needs an additional local process and ingestion path. Its retention and access controls are independent. Generic traces need Groundly outcome labels. | First external comparison for developers. Try a local link with synthetic data before embedding. |
| [Perfetto](https://perfetto.dev/docs/visualization/embedding-the-ui) | Embedded timeline with programmatic trace handoff. Useful for overlap, long indexing runs and worker scheduling. | Requires format conversion and a trusted UI origin. Bundling or self-hosting needs offline and asset review. Users must learn a performance-oriented UI. | Evaluate if the native timeline struggles with long or overlapping work. |
| [Self-hosted Langfuse](https://langfuse.com/self-hosting/deployment/docker-compose) | [Direct trace URLs](https://langfuse.com/docs/observability/features/url) support drill-down. Useful when comparing agent runs with evaluation data. | Compose involves multiple stores and processes. Authentication, credentials, deletion, outbound traffic and storage need review. Missing host internals stay missing. | Optional investigation for thesis evaluation. Avoid making it a student prerequisite. |

The current HTML policy in `groundly/web/app.py` uses `default-src 'none'` without a frame source and limits connections to self. A separate viewer therefore cannot simply be put in an iframe. An embedded integration would require a narrowly scoped frame policy, compatible viewer framing headers and exact origin checks for messages. Groundly's own `frame-ancestors 'none'` governs who can embed Groundly. Keep it. A loopback URL opened on a paired phone points to the phone. Never construct viewer URLs from host output or enable public sharing.

The no-telemetry and no-third-party-trace-storage rule remains binding. Even another local process creates a second retention domain. Test external viewers with synthetic fixtures only until the security decision covers any real transfer, credentials and deletion. Keep trace collection independent of all four viewers.

## Evaluation and release checks

1. Build one deterministic fixture set with a queued failure, two overlapping tools, a late write, a rejected submission, a worker crash and a long index. Include missing ends, an interrupted stream, 10,000 observations and hostile labels. Use no student data.
2. Try the native view and a local Jaeger link first. Give both the same facts. Record setup steps, offline behavior, cold start, resident memory, bytes stored, time to first useful detail and responsiveness on a narrow screen. Document which facts disappear in translation.
3. Ask a user to find the slowest observed step, distinguish refusal from unasked execution, determine how many questions were saved, and explain an unknown write. Require correct answers without reading raw logs. Prefer the smallest option meeting the tasks offline. Escalate to Perfetto for scale or Langfuse for agent evaluation only if the first two leave a demonstrated gap.
4. Run with recording on and off. Compare retrieval order, citation outcomes, process cleanup and transaction results. Measure added latency and memory with cold and warm models separately. Exercise dropped writes, restart, cancellation, trace deletion and SSE reconnect without a browser attached.
5. Seed canary secrets and course text in tool errors, model updates and filenames. Inspect the database, WAL, browser responses, backups, bundles and network requests. Verify no sensitive payloads or unexpected egress. Reject remote trace access. Check that disabling traces leaves normal status usable.

**Exit.** Ship the local viewer only after the privacy review and the above checks. Record evidence for any external integration separately. Phase 3 may reference a trace by ID but must still work after that trace expires.
