# Architecture rules

Source of truth: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (§5 groups 1–3, 6). Violating these is a bug even if tests pass.

## Runtime and hosts

- One Core server, started only by `groundly start` (background; `status`, `stop`). No daemon, no auto-start; nothing else starts a server.
- Every host reaches that server: HTTP hosts at `http://127.0.0.1:8765/mcp`, stdio hosts through `groundly mcp` (a relay that loads no model and holds no data). With no server, the CLI and the relay fail with "Groundly isn't running — run `groundly start`".
- The CLI is an HTTP client of Core through `packages/client`. ACP page runs reach Core's `/mcp` through the ACP bridge, which holds the per-run token scoped to subject and flow; the agent never holds it. The token lives in memory only: never in `jobs.db`, a log or a trace. The bridge speaks ACP v2 only.
- Local exposure: the server binds 127.0.0.1 only by default, never `0.0.0.0` or `::`. Every route checks its socket's Host allowlist; write routes also refuse a foreign Origin and require a JSON body. Routes only the page uses (answer checks, test submission, starting a run and preparing a bundle to download) refuse a missing Origin too; the CLI sends none, so its routes accept that. Tailscale is opt-in, keeping v1's per-socket perimeter (cookie-gated routes, `/mcp`, backup, restore, agent calls and traces `404` on the Tailscale socket).
- Services (RAG; ACP bridge and Sandbox from Phase 8; later MeMo, AST) are private child processes of Core on loopback ports with a token, started on demand. No host talks to them. Core contacts a service only from a handler Mediary dispatched; Core's own triggers send internal commands no host can send.
- Every Python process Groundly starts gets `-P` or the stricter `-I`, so Python doesn't put the folder it was started in on the module path.

## Modules

- Each business module in `apps/server` has `domain`, `application`, `ports`, `adapters` (files until they need packages); its `__init__.py` is its public API.
- `domain` imports nothing from the other layers or any framework. Adapters are imported only by the composition root.
- Hosts (HTTP routes, MCP tools, SSE) dispatch Mediary commands and queries only; they never touch repositories or adapters.
- Inbound contracts belong to the provider, outbound ports to the consumer. Dishka stays out of domain code; inject repositories and factories, never live connections.
- A module reaches another only through its package API; what it needs from another module is its own narrow port, implemented by the provider and wired in the composition root. The one exception is grounding's storage adapter, which reads (never writes) the `materials` table, from 5b1 `index_outcomes` and from `index-presets` the table of indexes, so a gate's last check and its commit share a transaction. Shared worker exception types live in `infra/workers.py` (pure exceptions, not adapters) and are reachable by modules and hosts.
- Mediary: Groundly's own tracing behavior (no automatic exception capture), failure-isolated notifications, explicit cancellation checks before a commit, no automatic replay of operations after worker failure, including queries. Never automatically retry mutations.

## Compute and storage

- Core never imports torch, docling or an embedder. The RAG service owns extraction (docling in a child process), chunking, embeddings, reranking, `index.db` and retrieval. On Apple Silicon no long-running process imports torch.
- `bge-m3` with its `hf_revision` is pinned; the engine stays within the recorded tolerance.
- Models load lazily and unload after idle timeouts or on `groundly models unload`, which is refused while RAG is working. Probes never start a service or extend idle time. RAG owns the models under Groundly's private `models/`; a model is installed only when its folder exists. Of the model work, only the fetch process uses the network; RAG and extraction load by path.
- Long work runs as jobs (`jobs.db`): queued, running, succeeded, failed, interrupted, cancelling, cancelled. A Core crash leaves unfinished jobs interrupted. From `safe-files`, `groundly stop` cuts work off as a crash does: whatever Core writes must survive being cut at any point, and the next start, or the same command again, finishes or undoes it. A worker crash fails affected jobs. Neither replays work automatically. The one exception is a model installation, which is a request.
- The index lane runs index and, from 9a, import jobs, one at a time; runs are jobs in their own lane (5 running, 10 waiting); a subject has one running job across lanes, index first. No shared memory permit.
- SQLite everywhere with WAL and `busy_timeout`. `subject.db` has one schema owner, `infra/subject_db.py`, enforces foreign keys and is upgraded in place, never rebuilt. `progress.db` has its own, `infra/progress_db.py`, used only by the `practice` module. Units of work are explicit and never span extraction, embedding or an agent run.
- Linked source files are never modified or deleted by Groundly. From 9a a source is linked or copied: a copied source's files live under the subject's `materials/`, and the folder they came from is never modified.
- From Phase 5a, extraction reads a verified private snapshot on a cache miss. RAG owns the disposable subject-local extraction cache and chunks bounded page batches outside the parser. Cache hits still require revision checks.
- From Phase 5b1, a scan records every file's revision before anything is indexed, and outcomes are stored per representation. From `index-presets`, ordinary indexing updates the active representation, and only that one serves search, the gates and exports.
- From `granite-engine`, a build preset names the engine that reads PDFs and images; every other file is read by docling. A page an engine doesn't finish fails its file. An engine's model is optional: it is fetched only when asked for by name, never by `groundly models install` or an index job.
- Agents run inside the Sandbox service: home and temp folders closed, nothing of this computer's network reachable, no inherited environment; the Groundly home and linked folders can never be opened. On macOS: no loopback, no outbound IPv6, no listening; a profile opens only the agent's own install and what staying signed in takes: for Claude the files it writes for that, for Codex its sign-in file, read-only. On Linux (8c; Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL): a network of the run's own, where it may listen but nothing outside can connect, and only the profile's hosts are reached, through the service's proxy; a unix socket inside an opened folder stays reachable; a profile opens only the agent's own install and its sign-in file, all read-only. Codex's profile opens its adapter's package, the Node.js that runs it, its sign-in file and Groundly's settings for it, all read-only, and no other file of the student's Codex. Its home is a private one in the run's folder, with links to the last two, and its renewal address is a dead one. Codex runs on macOS only: on Linux it is unavailable until a real run has passed there. Without a working sandbox, page runs are unavailable.
- The bridge starts no agent for a run itself. Outside the sandbox it starts, on Linux, `claude auth status`, which renews Claude's login before a run, and `node --version`; and on macOS, before each run and reading with Codex, Codex's own server, which renews its sign-in: without a prompt, a Groundly token or the student's settings, in a private folder, for at most 20 seconds. Groundly never reads the sign-in file.
- A Codex or an adapter of a version Groundly wasn't tested with is unavailable. A new version is accepted only after `tests/bridge/test_real_codex.py` passes on it.

## Packaging

- uv workspace, one lockfile; one bundled student install. `groundly[research]` adds research-only adapters (MinerU).
