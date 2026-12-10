# Architecture rules

Source of truth: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (§5 groups 1–3, 6). Violating these is a bug even if tests pass.

## Runtime and hosts

- One Core server, started only by `groundly start` (background; `status`, `stop`). No daemon, no auto-start; nothing else starts a server.
- Every host reaches that server: HTTP hosts at `http://127.0.0.1:8765/mcp`, stdio hosts through `groundly mcp` (a relay that loads no model and holds no data). With no server, the CLI and the relay fail with "Groundly isn't running — run `groundly start`".
- The CLI is an HTTP client of Core through `packages/client`. ACP page runs get Core's `/mcp` with a per-run token scoped to subject and flow.
- Local exposure: the server binds 127.0.0.1 only by default, never `0.0.0.0` or `::`. Every route checks its socket's Host allowlist; write routes also require the page's own Origin and a JSON body. Tailscale is opt-in, keeping v1's per-socket perimeter (cookie-gated routes, `/mcp`, backup and restore `404` on the Tailscale socket).
- Workers (the RAG service, later MeMo) are private child processes of Core on loopback ports with a token. No host talks to them.

## Modules

- Each business module in `apps/server` has `domain`, `application`, `ports`, `adapters` (files until they need packages); its `__init__.py` is its public API.
- `domain` imports nothing from the other layers or any framework. Adapters are imported only by the composition root.
- Hosts (HTTP routes, MCP tools, SSE) dispatch Mediary commands and queries only; they never touch repositories or adapters.
- Inbound contracts belong to the provider, outbound ports to the consumer. Dishka stays out of domain code; inject repositories and factories, never live connections.
- Mediary: Groundly's own tracing behavior (no automatic exception capture), failure-isolated notifications, explicit cancellation checks before a commit, no automatic retries of state-changing operations.

## Compute and storage

- Core never imports torch, docling or an embedder. The RAG service owns extraction (docling in a child process), chunking, embeddings, reranking, `index.db` and retrieval. On Apple Silicon no long-running process imports torch.
- `bge-m3` with its `hf_revision` is pinned; the engine stays within the recorded tolerance.
- Models load lazily and unload after idle timeouts or on `groundly models unload`.
- Long work runs as jobs (`jobs.db`): queued, running, succeeded, failed, interrupted, cancelling, cancelled. Record what actually happened; a crash leaves jobs interrupted; nothing restarts automatically.
- One memory-heavy job at a time (shared permit).
- SQLite everywhere with WAL and `busy_timeout`. Units of work are explicit and never span extraction, embedding or an agent run.
- Linked source files are never modified or deleted by Groundly.

## Packaging

- uv workspace, one lockfile; one bundled student install. `groundly[research]` adds research-only adapters (MinerU).
