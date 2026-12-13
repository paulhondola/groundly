# v2 Phase 4 — services on demand and the model lifecycle

**Design for review · 2026-12-13, second draft (scope cut).** Parent: [v2 architecture](2026-12-09-v2-architecture-design.md). Depends on: [Phase 3](2026-12-11-v2-phase-3-hybrid-retrieval-design.md). Capabilities: [parity matrix](../../v2/parity.md).

## Why

Core starts the RAG service at startup and keeps it until `groundly stop`, so Groundly holds memory while nobody studies. The models arrive on first use, in the shared Hugging Face cache, with no way to fetch them beforehand, see them or remove them. Phase 4 gives the student two things: **memory back when Groundly is idle, and a laptop that can be prepared for offline study.** It gives the developer the cause when a worker stops, and numbers for what the process boundary buys.

What the code does today that this phase changes:

- `RagProcess` probes a free port, releases it, and the child binds it later: a race.
- The whole `bge-m3` repository is downloaded (4.3 GB, 2.3 GB of it ONNX files nothing reads), and the full-size weights stay after the MLX conversion. With the reranker that is about 8.6 GB on a Mac, of which about 2.3 GB is used at runtime.
- docling fetches its layout model at `main`, so an upstream push can change extraction without a Groundly change.
- One lock covers every `LazyModel` and is held while a model downloads, so one download stalls every other model.

## Goals, non-goals, anti-goals

**Goals**
- `groundly start` starts Core alone. RAG starts when something needs it and stops when idle.
- A crashed worker fails what it was doing, by name, and the next use starts a new one.
- `groundly models install` fetches everything indexing and search need; after it, they work with no network.
- `groundly status` shows what is running, how much memory it holds and why it last stopped.

**Non-goals.** Per-model install, uninstall or unload. `--force`. Install jobs. An installation manifest. An offline setting. Model selection or versions. OCR languages, profiles and other engines (Phase 5). General configuration commands and a trace view (Phase 9). A second supervised service (Phase 8). A shared memory permit.

**Anti-goals**
- Asking for status starts RAG or keeps it alive.
- Unload or idle stop kills work in progress.
- A half-finished download is used as a model.
- A model operation touches a subject, a linked folder or another program's cache.
- A failed operation is replayed, reads included.

## Approaches

| | A. Small model manager | B. Lifecycle only | C. The first draft, simpler inside |
|---|---|---|---|
| Commands | list, install, uninstall and unload, for the whole set | unload | all of them, per model, with `--force` |
| Install | a request the CLI follows | Phase 9 | a job in its own lane |
| Cost | repair means uninstall, then install | oversized, unmanaged downloads until Phase 9; offline study unproven | shared cancellation, live replacement and a `jobs.db` change |

**Chosen: A** (the student's pick). It delivers both things the student gets and none of the machinery around them. The first draft (commit `a9b88dc`) had nine increments; this one has five.

## The RAG service on demand

**One supervisor** replaces `RagProcess`. It knows how to run one child process; what RAG needs (its module, environment and health reply) is passed in. Every RAG call goes through it:

```python
async with supervisor.use() as client:   # starts RAG if needed; counts as activity until exit
    ...
```

| Situation | What happens |
|---|---|
| Not running, something needs it | One start. Callers that arrive meanwhile share its result, success or failure. |
| Start fails | The process is cleaned up and every waiting caller gets the cause. Nothing retries in the background. |
| Last use ends | The idle window begins (15 minutes). A new use cancels it. |
| Idle window passes | The internal `StopIdleWorker` command stops RAG, unless a use began in the meantime or RAG says it is still working. |
| `groundly models unload` | Stops RAG at once when nothing uses it. Otherwise refused, naming what is running. Already stopped is a success. |
| RAG dies while in use | Each call in flight fails with the cause (exit code or signal). Files already committed stay. A running job becomes `failed`. The next use starts a new process. |
| RAG lives but does not answer | Reported as not answering, never as a crash. Core cannot tell slow from stuck, so idle stop leaves it and unload is refused. `groundly stop` ends it, by force after 5 seconds as today, and the messages say so. |
| Core stops | RAG and its extraction worker stop, as in Phase 2. |

- **Starting, stopping and counting share one lock**, so a use that arrives during a stop waits for it and then starts a new process.
- **RAG has the last word on being busy.** A search can time out in Core while RAG still works on it, so `/health` reports whether anything is in progress, and both idle stop and unload ask before stopping.
- **The child chooses its port** by binding port 0, and reports it to Core over a private pipe, never by a file or argv. Each start has a new token, passed as today.
- **No orphans on any platform,** Windows included, when Core dies without cleaning up. Today's check reads the parent pid, which does not work on Windows. Holding the child's stdin open and exiting at end of file works everywhere and is the suggested way.
- **Any RAG call starts it,** including those that load no model: reading a page, removing a subject, planning an index run. That costs a process start, not model memory.
- **The job runner dispatches.** It sends the internal `RunIndexJob` command instead of calling the indexer, so every RAG call happens inside a Mediary dispatch. Job states, the queue and subject admission do not change.
- `RagUnavailable` splits by cause. After a crash it names the exit and says to try again. When RAG lives but does not answer it says to run `groundly stop`, then `groundly start`: a job stuck on it holds the index lane until then.

**Cross-site requests.** A GET can now start a process and load a model, and a browser sends no `Origin` on a simple cross-site GET. The perimeter therefore refuses any `/api/` request whose `Sec-Fetch-Site` is present and is neither `same-origin` nor `none`. Clients that send no such header (CLI, relay) are unaffected. v1 did the same on its export route.

## Idle timers and configuration

Core reads `~/.groundly/config.toml` once, before it listens. The file and every key are optional:

```toml
[services.rag]
idle_seconds = 900

[models.idle]
embedder_seconds = 600
reranker_seconds = 300
```

- Values are whole seconds, 0 or more; 0 turns that timer off. A wrong type, a negative value or an unknown key in these two sections stops the start with a message naming the key. Other sections are ignored; they belong to later phases.
- Core passes the model timers to RAG when it starts it. Changing the file takes effect at the next `groundly start`.
- The embedder and the reranker each unload after their own last use. `LazyModel` already does this; it gains the configurable window and separate values. Health checks are not a use.
- The extraction worker (docling and OCR) ends with each index run, as today.

## Models

### What is installed

Three models, always as a set. RAG owns the list, the files and the folder.

| Model | Kept on Apple Silicon | Kept elsewhere |
|---|---|---|
| `bge-m3` | f16 weights, sparse head, `tokenizer.json` (1.2 GB) | `pytorch_model.bin`, the `.pt` heads, config and tokenizer files (2.3 GB) |
| `bge-reranker-v2-m3` | f16 weights, `tokenizer.json` (1.2 GB) | `model.safetensors`, config and tokenizer files (2.3 GB) |
| docling | layout model, accurate table model and `tokenizer.json` (0.4 GB) | the same |

- **Declared files only.** Each model lists its repository, commit, and every file with its size and sha256. Nothing else is fetched, and a file that does not match is refused. Exact lists are for the builder to derive from what the engines open.
- **Every revision is a commit.** `bge-m3` and the reranker keep their pins. docling's two repositories get ours: `docling-layout-heron` at `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8` and `docling-models` at `fc0f2d45e2218ea24bce5045f58a389aed16dc23` (its `v2.3.0` tag), the revisions in the cache of the machine that ran the Phase 3 bench.
- **OCR needs no download.** The RapidOCR models v2 uses ship inside the `rapidocr` package. Pointing docling at our folder must not change which OCR models it loads: the scanned fixture's text stays identical.

### Where, and when it counts as installed

Everything is under `~/.groundly/models/<model>/<revision>/`, with the platform's form (MLX or torch) part of the folder name. **A model is installed exactly when its final folder exists.** A fetch works in a sibling staging folder and renames it into place as its last step, which is how the MLX conversion already works. There is no manifest to keep in step.

- The installed folder holds only what runtime reads. On Apple Silicon the full-size weights are deleted once converted.
- After a model is installed, its other revisions and any abandoned staging folders for them are deleted.
- The Hugging Face cache is neither read nor written. Models already there are downloaded again, once.

### Fetching

**A short-lived child process downloads and converts one model, and it is the only process that may use the network.** RAG and the extraction worker run with the Hugging Face libraries in offline mode and load models by path. The child receives no RAG token, no course data and no Hugging Face credentials, and sends no library telemetry. Proxy settings from the environment apply to it. It checks free disk space first and fails by name when there is too little.

- **One fetch per model at a time.** A second caller waits for it and shares its result. Different models can be fetched at once. Waiting never holds the lock that loading and unloading use.
- **Once started, a fetch runs to its end.** Closing the CLI or cancelling a job stops the waiting, not the download. `groundly stop` ends it. An interrupted fetch leaves its staging folder, which a later fetch may resume if the library supports that.
- **Who fetches:**
  - `groundly models install` fetches all three.
  - An index job with at least one file to process first fetches `bge-m3` and docling if missing. If that fails, the job fails once, with that cause, before any file is touched. Cancelling during the wait ends the job `cancelled` with no outcome for the unprocessed files.
  - A search fetches what it needs if missing (normally the reranker, as indexing brought `bge-m3`). With `--no-rerank` the reranker is not needed. Phase 3's 600-second limit stays; its message now says a model may still be downloading and points to `groundly models`.
- **Failures name the model and the reason:** no network, not enough disk space, a file that failed its check, a failed conversion. Nothing is remembered; the next use tries again.

### Commands

| Command | Effect |
|---|---|
| `groundly models` | Each model with its revision, its state (installed, missing, downloading with progress) and its size on disk. Starts RAG if needed; loads no model. |
| `groundly models install` | Fetches what is missing, showing progress, and exits 0 when all three are installed. With nothing missing it says so. |
| `groundly models uninstall [-y]` | Shows what will be deleted and its size, asks, then deletes everything under `models/`. Refused while RAG is working, naming the work. Loaded models are unloaded first. Nothing installed is a success. Says that the next index or search will download again. |
| `groundly models unload` | Stops RAG to free its memory. Files on disk stay. |

**Install is a request, not a job.** The CLI sends one request that lasts until the install ends, and reads progress from the model list meanwhile, at the interval it already uses for jobs. The request finishes in Core even when the CLI is gone, so Ctrl-C leaves the download running and says so. This is an exception to "long work runs as jobs": an install has no subject, no per-item history worth keeping, and running it again is the retry.

The API gains the four operations as typed DTOs, JSON POST for the three that change something. The client, the OpenAPI document and the generated types change together. No MCP tool is added and the page gains no view.

## Status

```text
Groundly 2.0.0 at http://127.0.0.1:8765
Core   running   124 MB
RAG    stopped   idle for 15 minutes
Jobs   0 running, 0 queued
```

While RAG runs, its line shows its memory, its extraction worker's memory, and which models are loaded. After a crash it shows the cause until the next start; that cause lives in memory only.

**Memory is what the process really holds.** On macOS that is the physical footprint, the number Activity Monitor shows, because resident size does not see MLX weights. Measured on 2026-12-13 on the development Mac, with `bge-m3` loaded and then unloaded:

| | Resident size | Footprint |
|---|---|---|
| Loaded | 1,117 MB | 1,053 MB |
| 2 s after unload | 433 MB | 153 MB |
| 1 GB MLX array alone | 36 MB | 1,095 MB |

Core reads it through the system's `proc_pid_rusage` call, and resident size through `psutil` on other platforms. `psutil` becomes a direct dependency of the server and also finds the child processes.

- `GetStatus` moves from `retrieval` to a new `system` module, which also owns the four model operations and `StopIdleWorker`.
- Status asks RAG only when it is running, and does not count as a use. If RAG does not answer quickly, status says so and still replies.
- **The reply stays small and fast.** Every client decides whether Groundly is running by reading at most 4,096 bytes of `/api/status` within 2 seconds (`runtime.py`), so a slow or large status would make the CLI and the relay say Groundly is stopped.

## Traces

- **Job spans link to the request that queued the job.** A request merged into a queued job records that job's id on its own span. A retry links to its own request and records the earlier job's id.
- **New spans:** RAG start and stop, model fetch, model load and unload, and per file: extraction, embedding, storing. Per search: query encoding, each channel, fusion, reranking.
- **Attributes come from a fixed list:** job id, subject, file ordinal, pages, chunks, counts, outcome, engine, model name, durations. Never course text, queries, file names, paths or error messages.
- Core deletes spans older than 7 days at startup and every hour. Log lines carry the trace and span id. A tracing failure never changes a result.

## Increments

| # | Scope | Shown before moving on |
|---|---|---|
| 1 | Supervisor, `RunIndexJob`, cross-site refusal | `start` leaves RAG stopped. Two first searches at once start one process. Killing it mid-search fails that search once, by name; the next one works. Killing Core leaves no process behind. |
| 2 | `config.toml`, idle timers, `models unload` | With a fake clock, each model and the service go idle on their own. Unload during an index job is refused and names the job. |
| 3 | Model folder, fetch process, `models`, `install`, `uninstall` | On an empty home, `install` then indexing and searching with the network blocked. |
| 4 | Status and traces | Status before first use, while indexing, after idle stop and after a crash, none of which starts RAG. One job followed from its request to its last file in `traces.db`. |
| 5 | Acceptance | The list below. |

## Acceptance

CI uses stub models, a controllable clock, real SQLite files and real child processes for anything about processes. Items 5 to 7 run on the student's machine.

1. Every row of the supervisor table has a test, including a use that arrives during a stop, a failed start with several callers waiting, a search that timed out in Core but still runs in RAG, and Core killed during extraction.
2. A stored job from Phase 2 still lists, and cancel, retry and interruption behave as before. Cancelling during a model fetch leaves the job `cancelled`, and the fetch completes.
3. Two callers needing one model cause one fetch. A fetch that fails, is killed, or produces a wrong checksum leaves nothing that counts as installed, and the next use tries again. Uninstall is refused while a fetch, search or index run is in progress, and leaves subjects and a decoy Hugging Face cache untouched.
4. A cross-site `/api/` GET starts nothing. The fetch process receives no token and no credentials. Spans from a run over synthetic private strings contain none of them.
5. **Offline.** In an empty home, `models install`, then block external network for the whole process tree: index the fixture set including the scan, search with reranking, read a page, unload, and repeat after a restart, with no external connection attempted. Delete one model folder: the failure names it. Once on MLX and once on torch.

   Verified on 2026-12-14 via `uv run --locked python -m bench.acceptance.offline` (MLX) and `uv run --locked python -m bench.acceptance.offline --engine torch` (torch) under macOS `sandbox-exec` with a localhost witness proxy (`0` external attempts across both passes; deleting `docling` fails the index job with `could not install docling: no network — cannot reach huggingface.co` and records `huggingface.co:443` in the witness).

6. **Lifecycle numbers,** recorded in this spec without pass marks: Core start time and idle memory; memory after indexing, after each model unloads and after RAG stops; first search with RAG stopped and models installed; warm search p50 and p95; disk used by `models/`. Memory is read 5 seconds after each unload, since the system takes a moment to reclaim it.

   Measured on 2026-12-14 via `uv run --locked python -m bench.acceptance.lifecycle` with shortened idle windows in `config.toml` (`services.rag.idle_seconds = 25`, `models.idle.embedder_seconds = 12`, `models.idle.reranker_seconds = 3`); memory read via `memory_mb` 5 s after each unload.

   | Measurement | Value |
   |---|---|
   | Core start time (RAG stopped) | 1.27 s |
   | Core idle memory (RAG stopped) | 126 MB |
   | Memory after indexing (`bge-m3` loaded) | Core 129 MB, RAG 1196 MB (total 1325 MB) |
   | Memory 5 s after `bge-m3` unloads (post-index) | Core 129 MB, RAG 160 MB (total 289 MB) |
   | Memory 5 s after RAG stops (post-index) | Core 129 MB, RAG 0 MB (stopped) (total 129 MB) |
   | First search (RAG stopped, models installed) | 1.22 s |
   | Warm search p50 / p95 (20 queries) | 72.1 ms / 91.4 ms |
   | Memory 5 s after `bge-reranker-v2-m3` unloads (`bge-m3` still loaded) | Core 130 MB, RAG 1073 MB (total 1203 MB) |
   | Memory 5 s after `bge-m3` unloads (0 models loaded) | Core 130 MB, RAG 197 MB (total 327 MB) |
   | Memory 5 s after RAG stops (post-search) | Core 130 MB, RAG 0 MB (stopped) (total 130 MB) |
   | Disk used by `models/` | 2.71 GB (2581 MiB) |

7. **Quality unchanged.** The 50 apd queries give exactly Phase 3's `hit_exact@8` 0.940, `hit_within1@8` 0.980 and `mrr_within1@8` 0.835. Indexing time is recorded next to Phase 3's 234.9 s. Peak memory is recorded twice: as resident size, to compare with Phase 3's 4,272 MB, and as footprint.

   Measured on 2026-12-14 via `uv run --locked python -m bench.retrieval.run --label phase-4` (with `models install` run before timing indexing):

   | Metric | Phase 4 | Phase 3 | v1 baseline (`d4cc0fb`) |
   |---|---|---|---|
   | `hit_exact@8` | 0.940 | 0.940 | 0.940 |
   | `hit_within1@8` | 0.980 | 0.980 | 0.980 |
   | `mrr_within1@8` | 0.835 | 0.835 | 0.835 |
   | Search p50 / p95 (ms) | 651.2 / 933.4 | 623.6 / 875.5 | 920.0 / 1304.0 |
   | Indexing time (s) | 240.7 | 234.9 | 259.5 |
   | Peak RSS (MB) | 4,668 | 4,272 | 3,649 |
   | Peak physical footprint (MB) | 8,930 | — | — |

8. The four Phase 4 rows of the parity matrix name their v2 tests. v1's intent comes from `tests/cli/test_cli_models.py` and the idle tests in `tests/llm/test_llm_embeddings.py` at `d4cc0fb`.

## What the first draft had and this one does not

| Cut | Instead | Comes back when |
|---|---|---|
| Install job lane | One request the CLI follows | Installs need history or a queue |
| Installation manifest and bundled catalog in Core | The folder exists only when complete; RAG answers `groundly models` | The page must show models while RAG is stopped |
| Draining on unload | Refused while busy | Students report having to wait to unload |
| `--force`, live replacement | Uninstall, then install; v1's `--force` is retired | Reinstalling one model becomes common |
| Per-model commands | The whole set | Phase 5 adds an optional engine |
| Offline setting | Installed models never use the network | A student wants downloads refused rather than attempted |
| Cancelling a shared download | It runs to its end | — |

## Calls made here

The student chose the smaller model manager. These follow from it and can be changed:

- Install survives Ctrl-C. The choice was presented as "closing the terminal stops an install"; letting the request finish turned out simpler and kinder.
- `groundly models` may start RAG. It is something the student asked for, unlike status, which programs poll.
- The network is confined to a separate fetch process, so "nothing is sent during study" is structural, not a setting.
- A RAG that stops answering is ended only by `groundly stop`. Forcing it from unload would sometimes kill work that was only slow.
- Search during an install of models it does not need is unaffected; they only share bandwidth.
- Index jobs fetch docling even for a folder with no PDF. One rule is simpler than a per-format one, at a cost of 0.4 GB.

## Left to the builder

Routes and DTO names, how the port and end-of-file pipes are arranged, the staging folder's name, whether docling gets its models through `artifacts_path` or a private cache folder, the exact file lists, the log format, and how the network is blocked in acceptance 5.
