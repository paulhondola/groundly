# Architecture Overview

Expands [`groundly-spec.md`](../groundly-spec.md) §4. Companions: [`data-model.md`](data-model.md), [`retrieval.md`](retrieval.md), [`agents.md`](agents.md), [`../infrastructure/distribution.md`](../infrastructure/distribution.md).

## Shape: one package, core with thin clients

There is no server to deploy. The product is a local **core library** with three clients over it (CLI, MCP server, local page). In MCP's stdio transport the "server" is a subcommand *spawned by the host agent* — there is no daemon for the student to manage.

```
groundly/
├── cli/         # typer verbs: index, list, title, remove, drop, search, import, export,
│             #   backup, restore, config, models, skill, mcp (stdio, or --http), serve, start
├── mcp/         # FastMCP tool definitions over the core (stdio + streamable HTTP)
├── web/         # FastAPI app, strict Pydantic schemas, live SSE runner + committed Svelte 5 SPA (`page.{js,css}`): the topic-tree and test page
├── agents/      # the gates — the topic gate (submit_tree) and the question gate (submit_questions); nothing unchecked enters store.db
├── retrieval/   # dense + sparse + BM25, RRF fusion, cross-encoder rerank
├── ingestion/   # one warm docling worker per run (PDFs and images read page by page) → HybridChunker → embed → stores
├── llm/         # local models: bge-m3 embedder + reranker, lazy-loaded (no LLM client);
│             #   MLX on Apple Silicon, torch elsewhere (decision 48)
└── core/        # store access (SQLite WAL), manifest, subject registry, settings;
                 #   bundle export/import (.zip)
```

### Module dependency rules

- **clients → services → foundations**, one direction: `cli`/`mcp`/`web` call `agents`/`retrieval`/`ingestion`/`core` (`web` reads through `core` and writes an attempt through `agents/quiz.py`); those call only `llm`/`core`. **Nothing imports the client layer** except `groundly/__main__.py`, the `python -m groundly` entry point (a page run's stdio Groundly), placed above it in its own layer. Enforced by the import-linter `layers` contract in `pyproject.toml` (`lint-imports`, run in CI).
- Model loading lives **only** in `llm/`. Groundly constructs no LLM client anywhere (decision 37).
- `agents` calls `retrieval` (the question gate re-retrieves). `retrieval` never calls `agents`.
- Three writers touch `store.db`: `ingestion` (materials, chunks, vectors), the topic gate in `agents` (the tree, reached from `submit_tree`) and the question gate in `agents` (the question bank, written through the gate from `submit_questions`; `remove_questions` takes questions out). `ingestion` never serves queries; `web` writes no rows to `store.db` (a page run writes through the MCP gates in its own process, decisions 46, 57); a restore it starts places whole checked course folders, written by `core/restore.py` (decision 60). It marks each source `pdf` only when the stored file resolves inside the materials dir, so the page never links a PDF an export left out.

## System context

```mermaid
flowchart LR
    student[Student / CLI operator]
    host[Host AI agent / MCP client]
    models[Local bge-m3 and reranker models]

    subgraph Groundly[Groundly local process]
        cli[CLI]
        mcp[MCP server\nstdio or loopback HTTP]
        web[Topic-tree and test page\nloopback or paired Tailscale]
        services[Ingestion, retrieval, gates]
        cli --> services
        mcp --> services
    end

    subgraph Subject[Per-subject local directory]
        materials[materials/]
        store[(store.db\nportable)]
        progress[(progress.db\nprivate)]
    end

    student --> cli
    student --> web
    host --> mcp
    services --> materials
    services --> store
    web -->|read only| store
    web -->|submitted attempts, via agents/quiz| progress
    mcp -->|review_answers verdicts, via agents/quiz| progress
    web -->|PDFs| materials
    web -->|starts claude -p or codex app-server, decisions 46, 57| host
    services --> models
    bundle[.groundly export] --> store
    bundle --> materials
```

Everything needs only the local models: no path of Groundly's reaches a provider, and none needs a key (decision 37). A page run is the student's own Claude Code or Codex, started by the page; it reaches the student's provider on the student's login, and Groundly only through MCP (decisions 46, 57).

## Runtime modes & concurrency

| Mode | Process | Lifecycle |
|---|---|---|
| CLI verbs | `groundly index/search/import/export/...` | one-shot, core in-process, exits |
| MCP stdio | `groundly mcp` | **spawned and killed by the host agent**; sends `search`, `submit_tree` and `submit_questions` to a running `groundly start` (found through `start.json`) and serves them itself when there is none (decision 54) |
| Optional HTTP | `groundly mcp --http` | user-run; MCP over Streamable HTTP; binds **127.0.0.1 only**; exists so multiple hosts share one bge-m3 load |
| Page + HTTP MCP | `groundly start` | user-run; one process on port 8765 by default. The page and `/mcp` listen on loopback. When Tailscale is enabled, paired devices can also open the page on its Tailscale IPv4 address. MCP stays on loopback and host sessions share one model load (decisions 45, 52) |
| Topic-tree page | `groundly serve` | user-run; FastAPI on uvicorn (`docs_url=None`), loopback by default with an optional paired Tailscale listener (decision 52), all subjects from one process, reads per request, serving the committed Svelte 5 SPA (`groundly/web/static/page.{js,css}`); **loads no model and writes no rows to `store.db`**; it saves submitted attempts to `progress.db` through `agents/quiz.py` and manages device sessions in the private, machine-wide `remote.db`; it may start and stream one page run (below); it backs up to the student's folder (**Back up now** and an hourly timer) and restores whole courses from it (decision 60) |
| Page run | the student's supported local CLI, Claude Code or Codex, spawned by `serve` or `start` | One run works at a time for Create topic map, Write questions, or Grade now; further clicks wait in a queue of up to 10, in click order, kept in memory only. The page remembers the submitted provider, model and effort in browser storage and streams progress through `GET /api/runs/stream`. Stop, timeout after 20 minutes, and process shutdown end the CLI. Write and grade reach Groundly tools through `/mcp` under `start` or stdio under `serve`. Mapping uses a subject-scoped stdio session on both paths. A Codex run goes through `codex app-server` with the boundary enforced during the run (decisions 46, 50, 55, 57, 58). |

MCP processes (stdio and `/mcp`) and `groundly index` append what they are doing to the machine-wide `activity.db`, best-effort; the page reads it through `GET /api/activity` for the header's status pill, the orb and indexing progress (decisions 53, 59). It is private local state, never exported.

Multiple processes may open the same `store.db` (an `index` run while a host-spawned MCP process answers). Rules: **WAL + busy_timeout** on every connection; **lazy model loading** (never at MCP spawn — hosts expect fast handshakes), one shared embedder and one shared reranker per process, each unloaded after 10 minutes unused (`IDLE_UNLOAD_SECONDS`) so a long-lived `groundly start` or host-spawned server does not keep GBs of weights between sessions.

## Cross-cutting rules

- **Citations are structural**: retrieval returns chunk ids; the core resolves them to document/page (+ heading path). 
- **Subject scoping is filesystem layout** — a query physically cannot cross subjects.
- **The privacy boundary is a file**: `store.db` exports; `progress.db`, `remote.db` and `activity.db` never do. `progress.db` leaves only in a backup, to a folder the student chose; `remote.db` and `activity.db` never do (decision 60).
- **A gate checks every write of host-generated content**: the topic gate for the tree, the question gate for questions, whoever generated it.
- **The page shows; it never decides.** Grading and mastery are `agents/quiz.py`'s, never the browser's, and a drawn test carries no key. Titles, summaries, questions and chunk text are layer 3 and are inserted as text only.
- **The host composes answers.** Groundly returns cited chunks and verifies what comes back; it runs no answer-generation loop of its own (decision 33).
- **The page may start the host, never be it.** A Write questions or Grade now click spawns the student's own Claude Code (init event checked fail-closed) or Codex (every approval request answered by Groundly, anything outside the flow's tools ending the run `isolation_failed`) with Groundly's tools only; Groundly passes it no key and no layer-3 text, and the run writes through the same gates as a chat session (decisions 46, 57).
