# v2 Phase 4 — Services on Demand Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Core starts RAG only when something needs it and stops it when idle, and the student can install, see, remove and unload the models, so Groundly works offline and gives memory back.

**Architecture:** A `Supervisor` in Core owns the one RAG child process: every RAG call goes through `supervisor.use()`. RAG owns the models: a `ModelStore` over `~/.groundly/models/`, filled only by a short-lived fetch process, the one process that uses the network. A new `system` module in Core holds status and the model operations; hosts and the CLI reach them through Mediary as everything else does.

**Tech Stack:** Python ≥3.11, FastAPI/uvicorn, Mediary, Dishka, httpx, psutil, SQLite, OpenTelemetry, Typer, MLX or FlagEmbedding, docling 2.115.0.

**Spec:** [Phase 4 spec](../specs/2026-12-13-v2-phase-4-services-on-demand-design.md). Read it first; the plan does not repeat its reasons.

## Global Constraints

- Work on `v2-phase-4` in the main checkout: no worktree, never `main`. Commit after each task; messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Run everything through uv from the repository root. "The suite" means `uv run --locked pytest -m "not slow" -q`. "The checks" means `uv run --locked lint-imports`, `uv run --locked pyrefly check`, `uv run --locked ruff check .` and `uv run --locked ruff format --check .`.
- Ruff line length 100. Comments state intent, never history. A hook removes unused imports after each edit: add the code first, the import last.
- Defaults: `services.rag.idle_seconds` 900, `models.idle.embedder_seconds` 600, `models.idle.reranker_seconds` 300. Whole seconds ≥ 0; 0 turns a timer off.
- `/api/status` stays under 4,096 bytes and answers within 2 s; it never starts RAG and never counts as a use.
- Search timeout stays 600 s; RAG start limit 60 s; forced stop after 5 s; CLI poll interval `POLL_SECONDS` 0.5.
- Pins: `bge-m3` `5617a9f61b028005a4858fdac845db406aefb181`, reranker `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `docling-layout-heron` `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`, `docling-models` `fc0f2d45e2218ea24bce5045f58a389aed16dc23`.
- No operation is replayed, reads included. No MCP tool is added, the page gains no view, and the `jobs.db` schema does not change.
- Spans never carry course text, queries, file names, paths or error messages.
- Hosts import only a module's package API. Core never imports torch, docling, mlx or `groundly_rag`.
- A contract change regenerates the API document and types in the same commit: `uv run --locked python -m tooling.export_openapi`, then `pnpm run gen:api` in `apps/web`.

## Review Focus

1. The first caller gives up while RAG is starting (a closed browser tab): the others waiting on that start still get their answers. → Task 2
2. `groundly stop` while RAG is starting: no process is left behind. → Task 2
3. `config.toml` is not valid TOML: the start stops naming the file and line, with no traceback. → Task 5
4. The connection drops in the middle of a 2 GB file, or the server ignores the resume request: the next fetch continues or starts over, and never stores a spliced file. → Task 7
5. `models/` is a symlink to another folder: uninstall refuses instead of deleting what it points at. → Task 9

## Settled Here (the spec left these to the builder)

- **Port and end-of-file pipes.** The child's stdout is the port pipe: it writes one line and then points stdout at stderr (the log). Its stdin stays open for Core's lifetime; end of file means Core is gone. Both work on Windows.
- **docling's models** sit in a private Hugging Face cache layout inside their installed folder, reached through `HF_HUB_CACHE` in offline mode. Checked on 2026-12-13 with the network denied: text and chunks of `scan-clock.png` and `01-processes.pdf` are byte-identical to today's. `artifacts_path` would move RapidOCR off its bundled models.
- **The fetch process uses `httpx`,** not `huggingface_hub`: it needs no token handling and no cache, and reads no credentials.
- **docling's folder also holds `tokenizer.json`** (17 MB, from the `bge-m3` pin), because the extraction worker opens it to chunk. The worker then depends on one folder.
- **Torch needs neither `sentencepiece.bpe.model` nor anything outside the lists in Task 7.** Checked: vectors, sparse weights and scores equal those from the full repositories.

## File Map

| File | Responsibility |
| --- | --- |
| `apps/server/…/infra/supervisor.py` (new) | One child process: start, count uses, idle, stop, crash cause. Replaces `infra/rag_process.py` |
| `apps/server/…/infra/workers.py` | Worker errors, split by cause |
| `apps/server/…/infra/memory.py` (new) | Memory a process really holds |
| `apps/server/…/modules/system/` (new) | `GetStatus`, the four model operations, `StopIdleWorker` |
| `apps/server/…/settings.py` | Adds `config.toml` |
| `services/rag/…/lifeline.py` (new) | Exit when the parent's pipe closes |
| `services/rag/…/models/catalog.py` (new) | What the three models are: files, sizes, checksums |
| `services/rag/…/models/fetch.py` (new) | The fetch process |
| `services/rag/…/models/store.py` (new) | What is installed, shared fetches, uninstall |
| `packages/telemetry/…/__init__.py`, `sqlite.py` | `traced()`, links, the attribute list, pruning, log ids |
| `bench/acceptance/` (new) | The offline run and the lifecycle numbers |

`…` stands for `src/groundly_server`, `src/groundly_rag` or `src/groundly_telemetry`.

---

## Increment 1 — RAG on demand

### Task 1: Refuse cross-site API requests

**Files:**
- Modify: `apps/server/src/groundly_server/hosts/perimeter.py`
- Test: `tests/security/test_perimeter.py`

**Interfaces:** Produces: `Perimeter` answers 403 `{"detail": "cross-site request"}` for any `/api/` request, whatever its method, whose `Sec-Fetch-Site` is present and is neither `same-origin` nor `none`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("site", ["cross-site", "same-site", "bogus"])
async def test_a_cross_site_api_get_is_refused(core, site):
    _app, client = core
    r = await client.get("/api/status", headers={"Sec-Fetch-Site": site})
    assert (r.status_code, r.json()["detail"]) == (403, "cross-site request")


@pytest.mark.parametrize("headers", [{}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}])
async def test_own_page_cli_and_relay_requests_pass(core, headers):
    _app, client = core
    assert (await client.get("/api/status", headers=headers)).status_code == 200
```

- [ ] **Step 2: Run it** — `uv run --locked pytest tests/security/test_perimeter.py -q`. Expected: 3 FAIL with 200.
- [ ] **Step 3: Implement** it as another branch of the refusal chain, after the Origin check and before the JSON check.
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat(server): refuse cross-site API requests`

### Task 2: The supervisor

Built and tested alone here; nothing uses it until Task 3.

**Files:**
- Create: `apps/server/src/groundly_server/infra/supervisor.py`
- Create: `apps/server/src/groundly_server/modules/system/{__init__,domain}.py`
- Modify: `apps/server/src/groundly_server/infra/workers.py`, `packages/contracts/src/groundly_contracts/rag.py`, `apps/server/pyproject.toml` (`psutil>=7`), `uv.lock`
- Test: `tests/server/test_supervisor.py` (new), `tests/server/stub_service.py` (new)

**Interfaces:**
- Produces (`contracts/rag.py`): `WorkerHealth(_Strict)`: `working: list[str]`, `loaded: list[str]`. Every worker's `/health` reply.
- Produces (`modules/system/domain.py`, exported by the package): `WorkerState`, frozen dataclass: `state: Literal["stopped", "starting", "running"]`, `pid: int | None`, `cause: str | None` (why it last stopped; None while running and before a first start).
- Produces (`infra/workers.py`):
  - `RagUnavailable(message: str = <today's text>)`; `RagUnavailable()` keeps meaning "alive but not answering".
  - `RagCrashed(RagUnavailable)`, built with `(cause: str)`: `the RAG service stopped unexpectedly ({cause}) — try again`
  - `RagStartFailed(RagUnavailable)`, built with `(cause: str, log_path: Path)`: `the RAG service did not start ({cause}) — see {log_path}`
  - `WorkerBusy(RuntimeError)`, built with `(work: list[str])`: `RAG is working ({", ".join(work)}) — try again when it has finished`
- Produces (`infra/supervisor.py`):

```python
class Supervisor:
    def __init__(self, *, argv: list[str], env: dict[str, str], log_path: Path,
                 idle_seconds: int = 900, start_timeout: float = 60,
                 call_later: Callable[[float, Callable[[], None]], asyncio.TimerHandle] | None = None) -> None: ...
    on_idle: Callable[[], Awaitable[None]] | None   # set by the composition root (Task 6)
    def use(self, work: str) -> AbstractAsyncContextManager[httpx.AsyncClient]: ...
    @property
    def state(self) -> WorkerState: ...             # takes no lock; notices a dead process
    async def health(self) -> WorkerHealth | None: ...  # 0.5 s limit; None: not running or no answer; not a use
    async def stop_if_idle(self) -> bool: ...
    async def unload(self) -> bool: ...             # False when already stopped
    async def shutdown(self) -> None: ...
```

**Child protocol,** which `stub_service.py` speaks and RAG speaks from Task 3: bind `127.0.0.1:0` and listen, write `<port>\n` to stdout, answer `/health` with `WorkerHealth`, exit when stdin reaches end of file. The token arrives in `GROUNDLY_RAG_TOKEN`. The stub is stdlib-only (`ThreadingHTTPServer`). Extra routes: `/pid`, `/sleep?s=`, `/die` (`os._exit(7)`), `/work?label=` (adds to `working`; empty clears), `/mute` (stops answering `/health`). `STUB_FAIL=1` makes it exit 3 before reporting a port.

**Rules the tests do not show:**
- A use is counted on arrival, before the start, under the lock. Nothing can then stop RAG between a start and the callers waiting for it.
- The start runs in a task of its own. Every caller that arrives meanwhile awaits that task shielded, so they share its outcome and none can cancel it. A finished start task is never reused.
- A transport error inside `use()` is translated there, against the process that call was using, not the current one: wait up to 1 s for that process to exit; `RagCrashed` if it did, `RagUnavailable()` if it lives. `httpx.TimeoutException` passes through, because the caller names its own limit.
- Cause text: `exit code 7`, or the signal's name (`SIGKILL`).
- Stopping lists the process's descendants with psutil first, sends SIGTERM, waits 5 s, then kills every survivor of the process and that list. The lock is held throughout, so a use that arrives waits and then starts a new process.
- `unload` raises `WorkerBusy` with the labels of current uses, else those from `/health`; with no `/health` answer it raises `RagUnavailable()`. Cause after it: `unloaded`.
- `stop_if_idle` returns False and re-arms the timer when a use began, RAG reports work or RAG does not answer. Cause: `idle for 15 minutes`, or `idle for 90 seconds` when not whole minutes.
- `idle_seconds=0` never arms the timer. `shutdown` also cancels a start in progress and kills its child.

- [ ] **Step 1: Write the failing tests.** Fixture `make(**kw)` builds a `Supervisor` over the stub and shuts it down afterwards. `FakeTimer` records `(delay, callback)` and fires on demand. `pid_of(sup)` is `sup.state.pid`.

```python
async def test_concurrent_first_uses_start_one_process(make):
    sup = make()
    assert sup.state == WorkerState("stopped", None, None)

    async def pid():
        async with sup.use("a search") as client:
            return (await client.get("/pid")).json()

    assert len(set(await asyncio.gather(*(pid() for _ in range(5))))) == 1


async def test_a_failed_start_gives_every_waiter_the_cause_and_the_next_use_tries_again(make): ...
    # STUB_FAIL=1, 3 concurrent uses -> 3 RagStartFailed matching "exit code 3", one process started
    # clear STUB_FAIL -> the next use succeeds


async def test_a_caller_that_gives_up_does_not_cancel_the_start(make): ...
    # cancel the first of two waiting uses -> the second gets its client


async def test_a_crash_fails_the_call_by_name_and_the_next_use_starts_again(make): ...
    # GET /die -> RagCrashed, "exit code 7"; state.cause == "exit code 7"; new pid on the next use
    # SIGKILL during /sleep -> "SIGKILL" in str(error)


async def test_a_worker_that_only_drops_a_connection_is_not_called_a_crash(make): ...
    # httpx.ReadError raised inside use() while the process lives -> type(error) is RagUnavailable


async def test_idle_stops_only_after_the_last_use_and_names_the_time(make): ...
    # two overlapping uses; no timer until both end; delay == 900
    # fire -> on_idle called once; stop_if_idle() is True; state.cause == "idle for 15 minutes"


async def test_idle_leaves_a_worker_that_says_it_is_busy_or_says_nothing(make): ...
    # /work?label=a search -> stop_if_idle() False, same pid, timer armed again; /mute -> the same


async def test_unload_is_refused_by_name_and_is_a_success_when_stopped(make): ...
    # never started -> False
    # inside use("indexing os") -> WorkerBusy matching "indexing os"
    # no use, /work?label=a search -> WorkerBusy matching "a search"
    # /mute -> RagUnavailable matching "groundly stop"; otherwise True, the process is gone


async def test_a_use_that_arrives_during_a_stop_gets_a_new_process(make): ...
async def test_health_and_state_never_start_the_worker(make): ...
async def test_shutdown_during_a_start_leaves_no_process(make): ...
async def test_zero_turns_the_idle_timer_off(make): ...
async def test_each_start_has_its_own_token_and_neither_token_nor_port_is_in_argv(make): ...
```

- [ ] **Step 2: Run them** — `uv run --locked pytest tests/server/test_supervisor.py -q`. Expected: FAIL at import.
- [ ] **Step 3: Implement.** Move `worker_client` here from `rag_process.py`. Add `psutil` to the server's dependencies, then `uv lock`.
- [ ] **Step 4: Run them 5 times** (`for i in 1 2 3 4 5; do … || break; done`). Expected: PASS each time. Then run the checks.
- [ ] **Step 5: Commit** — `feat(server): a supervisor for one on-demand worker process`

### Task 3: Run RAG under the supervisor

**Files:**
- Create: `services/rag/src/groundly_rag/lifeline.py`, `tests/worker.py`
- Delete: `apps/server/src/groundly_server/infra/rag_process.py`
- Modify: `services/rag/src/groundly_rag/{__main__,app}.py`, `services/rag/pyproject.toml` (`psutil>=7`), `apps/server/src/groundly_server/{__main__,app,container}.py`, `apps/server/src/groundly_server/infra/rag.py`, `pyproject.toml` (the linter contract naming `infra.rag_process` now names `infra.supervisor`), `tooling/export_openapi.py`
- Test: `tests/integration/{test_core_process,test_rag_orphan}.py`; every test that calls `build_app` or `HttpRag`

**Interfaces:**
- Consumes: Task 2.
- Produces (`lifeline.py`): `exit_at_eof(stream: BinaryIO, grace: float = 5) -> None` starts a daemon thread. At end of file it sends this process SIGTERM, waits `grace`, then kills its descendants with psutil and calls `os._exit(1)`. The fetch process uses it too, with `grace=0`.
- Produces: `rag_supervisor(settings: Settings) -> Supervisor` in `infra/supervisor.py`: argv `[sys.executable, "-m", "groundly_rag"]`, env `GROUNDLY_HOME`, log `logs/rag.log`. `build_app(settings: Settings, worker: Supervisor) -> FastAPI`. `HttpRag(worker)`.
- Produces (`tests/worker.py`): `FixedWorker(client: httpx.AsyncClient)`: `use(work)` yields the client and turns a transport error into `RagUnavailable()`; `state` is running; `health()` asks the client; `stop_if_idle()` and `unload()` return False.
- `HttpRag` labels: `indexing {subject}`, `a search`, `reading a page`, `planning an index run`, `removing a subject`. Cancelling a run uses `stopping an index run`.
- `Status` keeps its shape until Task 10: `rag` is `ready` when `worker.health()` answers, else `down`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/integration/test_core_process.py — in the first test, after start:
assert httpx.get(f"{info.url}/api/status").json()["rag"] == "down"  # start leaves RAG stopped


def test_killing_rag_fails_one_search_and_the_next_one_works(slow_core): ...
    # index one file, SIGKILL the RAG child of info.pid (found with psutil) while a search waits
    # on it (hold RAG with SIGSTOP first) -> that search: GroundlyError matching "SIGKILL"
    # the next search returns hits


def test_killing_core_during_extraction_leaves_no_process(slow_core): ...
    # index a "pagehang.txt" file, list Core's descendants with psutil (RAG and the stub worker),
    # SIGKILL Core -> all of them are gone within 12 s


# tests/integration/test_rag_orphan.py — the stand-in parent spawns RAG with stdin=PIPE and
# stdout=PIPE, reads the port, prints RAG's pid and waits. The assertions stay as they are.
```

- [ ] **Step 2: Run them** — `uv run --locked pytest tests/integration/test_core_process.py tests/integration/test_rag_orphan.py -q`. Expected: FAIL.
- [ ] **Step 3: RAG side.** `__main__`: first `out = os.dup(1); os.dup2(2, 1)`; bind and listen on port 0; write the port line to `out` and close it; call `exit_at_eof(sys.stdin.buffer)`; serve with `uvicorn.Server(config).run(sockets=[sock])`. Remove `GROUNDLY_RAG_PORT`, `_exit_with_parent` and the getppid loop. `/health` answers `WorkerHealth(working=[], loaded=[])` for now.
- [ ] **Step 4: Core side.** `HttpRag` wraps each call in `async with self._worker.use(label)`, catches `TimeoutException` as today and no longer catches `TransportError`. `index()` holds its use until the stream ends. `_serve` builds the supervisor, starts nothing, and calls `shutdown()` in its `finally`.
- [ ] **Step 5: Move the tests over.** Wrap clients in `FixedWorker(...)` in `tests/conftest.py`, `tests/cli/test_cli.py`, `tests/contracts/test_http_rag.py`, `tests/integration/{test_jobs_http,test_core_paths}.py`, `tests/security/{test_linked_folders,test_loopback_proxy}.py` and `tests/server/test_subject_catalog.py`. `tests/architecture/test_core_imports.py` runs in a bare subprocess, so it defines the same few lines inline.
- [ ] **Step 6: Run the suite, `uv run --locked pytest tests/integration -q` with slow tests, and the checks.** Expected: PASS.
- [ ] **Step 7: Commit** — `feat: start the RAG service on first use`

### Task 4: The job runner dispatches `RunIndexJob`

**Files:**
- Modify: `apps/server/src/groundly_server/modules/indexing/application.py`, `apps/server/src/groundly_server/container.py`
- Test: `tests/server/test_mediation.py`, `tests/architecture/test_module_api.py`

**Interfaces:**
- Produces (`indexing/application.py`): `RunIndexJob(Command[IndexRun])` with `subject: str`, `sources: tuple[str, ...] | None`, `on_outcome: OnOutcome | None`, `cancel: asyncio.Event | None`; `RunIndexJobHandler(indexer: SourceIndexer)`. Not exported from the package, so hosts cannot import it.
- Produces (`container.py`): `DispatchingExecutor(container: AsyncContainer)` implements `IndexExecutor` by opening a request scope and sending `RunIndexJob`. It replaces `SourceIndexer` as the `IndexExecutor`. `JobRunner` does not change.

- [ ] **Step 1: Write the failing tests**

```python
async def test_a_job_runs_inside_a_mediary_dispatch(core, tmp_path): ...
    # trace to a temp db, index a folder with one .md file, shutdown_tracing()
    # exactly one span named "RunIndexJob", status not ERROR; the job succeeded


def test_internal_commands_are_not_offered_to_hosts():
    import groundly_server.modules.indexing as indexing

    assert not hasattr(indexing, "RunIndexJob")
```

- [ ] **Step 2: Run them.** Expected: the first FAILS, no such span.
- [ ] **Step 3: Implement.** A cancelled worker task must still cancel the dispatch on shutdown.
- [ ] **Step 4: Run the suite and the checks.** Expected: PASS, `tests/server/test_job_runner.py` untouched.
- [ ] **Step 5: Commit** — `feat(server): jobs dispatch RunIndexJob through the mediator`

---

## Increment 2 — Idle and unload

### Task 5: `config.toml` and separate model timers

**Files:**
- Modify: `apps/server/src/groundly_server/{settings,__main__}.py`, `apps/server/src/groundly_server/infra/supervisor.py` (`rag_supervisor`), `services/rag/src/groundly_rag/{__main__,app,embedder,reranker}.py`, `services/rag/src/groundly_rag/embedding/embeddings.py`
- Test: `tests/server/test_settings.py` (new), `tests/rag/{test_engine,test_reranker,test_app}.py`

**Interfaces:**
- Produces: `Settings` gains `rag_idle_seconds: int = 900`, `embedder_idle_seconds: int = 600`, `reranker_idle_seconds: int = 300`; `Settings.load(home: Path, port: int = 8765) -> Settings` reads `home/config.toml` and raises `ConfigError(ValueError)`; `from_env()` calls it.
- Produces: env `GROUNDLY_RAG_EMBEDDER_IDLE` and `GROUNDLY_RAG_RERANKER_IDLE`, set by `rag_supervisor`, read by RAG's `__main__`, passed as `create_app(..., embedder_idle: int = 600, reranker_idle: int = 300)`.
- Produces: `LazyModel(idle_seconds: float = 600)`, where 0 never arms a timer, and `LazyModel.loaded: bool` (takes no lock). `create_app` builds one `BgeM3(idle_seconds)` and one `BgeReranker(idle_seconds)`. Delete `shared_embedder`, `shared_reranker`, `_DefaultReranker`, `IDLE_UNLOAD_SECONDS` and the four tests of the singletons.

- [ ] **Step 1: Write the failing tests**

```python
def load(home, text):
    (home / "config.toml").write_text(text)
    return Settings.load(home)


def test_every_key_is_optional_and_other_sections_are_ignored(tmp_path):
    assert Settings.load(tmp_path).rag_idle_seconds == 900  # no file
    s = load(tmp_path, '[web]\nport = "x"\n[services.rag]\nidle_seconds = 0\n[models.idle]\nreranker_seconds = 5\n')
    assert (s.rag_idle_seconds, s.embedder_idle_seconds, s.reranker_idle_seconds) == (0, 600, 5)


@pytest.mark.parametrize(("text", "named"), [
    ("[services.rag]\nidle_seconds = -1\n", "services.rag.idle_seconds"),
    ("[services.rag]\nidle_seconds = true\n", "services.rag.idle_seconds"),
    ("[services.rag]\nidle_seconds = 1.5\n", "services.rag.idle_seconds"),
    ("[models.idle]\nembeder_seconds = 1\n", "models.idle.embeder_seconds"),
    ("[services]\nrag = 3\n", "services.rag"),
    ("[services.rag\n", "line 1"),
])
def test_a_bad_value_names_its_key(tmp_path, text, named):
    with pytest.raises(ConfigError, match=re.escape(named)) as info:
        load(tmp_path, text)
    assert "config.toml" in str(info.value) and "\n" not in str(info.value)


# tests/rag/test_engine.py
def test_a_zero_window_never_unloads(): ...      # _use() once -> model._timer is None, loaded is True
# tests/rag/test_app.py
def test_each_model_gets_its_own_window(tmp_path): ...  # create_app(embedder_idle=1, reranker_idle=2)
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** with `tomllib`. `main()` turns `ConfigError` into `sys.exit(str(exc))` before binding the port, so `groundly start` prints it as the log's last line.
- [ ] **Step 4: Run the suite and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: idle timers from config.toml`

### Task 6: The `system` module: idle stop and `models unload`

**Files:**
- Create: `apps/server/src/groundly_server/modules/system/{application,ports}.py`
- Modify: `apps/server/src/groundly_server/modules/system/__init__.py`; `…/modules/retrieval/{__init__,application,ports}.py` (`GetStatus` and `RagSearcher.health` leave); `…/modules/jobs/application.py`, `…/container.py`, `…/app.py`, `…/hosts/api.py`, `pyproject.toml` (import contracts), `packages/contracts/src/groundly_contracts/api.py`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, `services/rag/src/groundly_rag/app.py`, the API document and types
- Test: `tests/server/test_system.py` (new), `tests/rag/test_app.py`, `tests/cli/test_cli.py`, `tests/architecture/{test_module_api,test_import_contracts}.py` (add `system` to both lists)

**Interfaces:**
- Produces (`system/ports.py`): `WorkerControl(Protocol)` with Task 2's `state`, `health`, `stop_if_idle`, `unload`; `JobActivity(Protocol)` with `running() -> tuple[int, str] | None` (job id, subject) and `queued() -> int`. `JobRunner` implements the second.
- Produces: `UnloadModels(Command[bool])`, exported; `StopIdleWorker(Command[None])`, not exported. `GetStatus` moves here unchanged.
- Produces (API): `Unloaded(_Strict)`: `stopped: bool`; `POST /api/models/unload` with an `Empty` body; `WorkerBusy` maps to 409; `Client.unload_models() -> Unloaded`.
- Produces (CLI): the `groundly models` group with `unload`, printing `RAG stopped — its memory is free` or `RAG is not running`.
- Produces (RAG `/health`): `working` holds `indexing {subject}` per running index and `a search` per running search; `loaded` the names of loaded models (`bge-m3`, `bge-reranker-v2-m3`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/server/test_system.py — handlers over a fake WorkerControl and JobActivity
async def test_unload_during_a_job_names_the_job_even_between_rag_calls(): ...
    # running() == (7, "os"), worker idle -> WorkerBusy matching "job 7 is indexing os"; worker not stopped
async def test_unload_passes_the_supervisors_answer_through(): ...  # True, False, WorkerBusy
async def test_the_idle_timer_stops_rag_through_the_mediator(tmp_path): ...
    # build_app over a Supervisor on tests/server/stub_service.py with FakeTimer; one use; fire the timer
    # -> a span "StopIdleWorker", state.state == "stopped", cause "idle for 15 minutes"

# tests/rag/test_app.py
async def test_health_names_the_work_in_progress_and_the_loaded_models(tmp_path): ...
    # embedder blocked on an event: during /search working == ["a search"], during /index ["indexing demo"];
    # both empty afterwards, also after a search that raised
async def test_a_search_its_caller_gave_up_on_still_counts_as_work(tmp_path): ...
    # cancel the client's request while the embedder is blocked -> working == ["a search"]

# tests/cli/test_cli.py
def test_models_unload_prints_what_happened_or_the_refusal(fake): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `build_app`'s lifespan sets `worker.on_idle` to open a request scope and send `StopIdleWorker`. RAG tracks searches next to `in_flight`, under the same lock, released in a `finally` inside the worker thread.
- [ ] **Step 4: Regenerate the API document and types; run the suite and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: stop RAG when idle and on models unload`

---

## Increment 3 — Models

### Task 7: The catalog and the fetch process

**Files:**
- Create: `services/rag/src/groundly_rag/models/{__init__,catalog,fetch}.py`
- Modify: `services/rag/src/groundly_rag/embedding/convert.py` (keep `main` and `main_reranker`; delete the rest), `services/rag/src/groundly_rag/pins.py`, `services/rag/pyproject.toml` (`httpx>=0.28`), `uv.lock`, the Phase 4 spec (docling's row: plus `tokenizer.json`)
- Test: `tests/rag/test_fetch.py` (new), `tests/rag/test_reranker.py`

**Interfaces:**
- Produces (`catalog.py`):

```python
@dataclass(frozen=True)
class ModelFile:
    repo: str
    revision: str
    path: str
    size: int
    sha256: str
    dest: str  # path inside the downloaded folder

@dataclass(frozen=True)
class ModelSpec:
    name: str
    files: tuple[ModelFile, ...]
    finish: Callable[[Path, Path], None]  # (downloaded, out): write exactly what runtime reads
    form: str = ""                        # "mlx", "torch", or "" when it is the same everywhere
    scratch: int = 0                      # bytes the conversion writes: half the weights' size on MLX, else 0
    @property
    def revision(self) -> str: ...        # first 12 characters of each distinct commit, joined by "-"
    @property
    def folder(self) -> str: ...          # f"{revision}-{form}", or revision without a form
    @property
    def total(self) -> int: ...           # sum of sizes

def catalog(*, mlx: bool) -> dict[str, ModelSpec]: ...  # bge-m3, bge-reranker-v2-m3, docling, in this order
```

- Produces (`fetch.py`): `class FetchFailed(RuntimeError)`; `staging_dir(root: Path, spec: ModelSpec) -> Path` = `root/<name>/.<folder>.staging`; `fetch(spec: ModelSpec, root: Path, endpoint: str = "https://huggingface.co") -> Path`; `main()` for `python -m groundly_rag.models.fetch --engine mlx|torch <name> <root>`. It calls `exit_at_eof(sys.stdin.buffer, grace=0)`, reads `HF_ENDPOINT` when set, exits 0 on success, and on failure exits 1 with the reason as stderr's last line.

**The files** (size, sha256). `bge-m3` from `BAAI/bge-m3`; MLX downloads only the three marked ●:

| File | Size | sha256 |
| --- | --- | --- |
| `pytorch_model.bin` ● | 2271145830 | `b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38` |
| `sparse_linear.pt` ● | 3516 | `45c93804d2142b8f6d7ec6914ae23a1eee9c6a1d27d83d908a20d2afb3595ad9` |
| `tokenizer.json` ● | 17098108 | `21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08` |
| `colbert_linear.pt` | 2100674 | `19bfbae397c2b7524158c919d0e9b19393c5639d098f0a66932c91ed8f5f9abb` |
| `config.json` | 687 | `26159e7ad065073448460117eb24b7a4572f6f4e78eadff65dc0a11c052449fa` |
| `tokenizer_config.json` | 444 | `a62b2b6784f990259fddef5f16388693a8043be4f69179e6a5257eeb3f9abac4` |
| `special_tokens_map.json` | 964 | `8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835` |

`bge-reranker-v2-m3` from `BAAI/bge-reranker-v2-m3`; MLX downloads only ●:

| File | Size | sha256 |
| --- | --- | --- |
| `model.safetensors` ● | 2271071852 | `d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286` |
| `tokenizer.json` ● | 17098273 | `69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15` |
| `config.json` | 795 | `13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a` |
| `tokenizer_config.json` | 1173 | `7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4` |
| `special_tokens_map.json` | 964 | `8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835` |

`docling`: `tokenizer.json` (the `bge-m3` entry, at the folder's root), three files from `docling-project/docling-layout-heron` and two from `docling-project/docling-models`, the last two under `model_artifacts/tableformer/accurate/`. Their `dest` is `models--docling-project--<repo>/snapshots/<commit>/<path>`. `finish` moves them and writes `refs/main` (layout) and `refs/v2.3.0` (tables), each holding its commit, because docling asks for those two names:

| File | Size | sha256 |
| --- | --- | --- |
| `model.safetensors` | 171658996 | `00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c` |
| `config.json` | 3268 | `fdea30805ce2f5666b147fca941dcdd27ad468e27d6ed21902207d3da056a97d` |
| `preprocessor_config.json` | 444 | `cd38cd59999e7a95d68e487fbe5132df3d4e5c32a0836add57e6126ba0c4eaf1` |
| `tableformer_accurate.safetensors` | 212758388 | `2a7d6c924b3cd12fb99a09280ca9c33a89c5d60b93253617d2e088c1a40374d9` |
| `tm_config.json` | 7060 | `984e122ceb8ccf84d84c9d2882f6f2302a44b4f1e577babd6289892c36f3cffd` |

**`fetch`, in order:** return the final folder if it exists; check free space against what is still to download plus `scratch`; for each file `GET {endpoint}/{repo}/resolve/{revision}/{path}`, following redirects, into `staging/source/<dest>`; run `finish(source, out)`; `os.replace(out, final)`; delete everything else under `root/<name>/`.

**Resuming a file:** a whole file with the right checksum is kept. A shorter one is hashed and continued with `Range: bytes=N-`; a 200 answer instead of 206 starts it over. A file with the wrong size or checksum is deleted before failing.

**Reasons:** `no network — cannot reach huggingface.co`; `not enough disk space — needs 3.5 GB, 1.2 GB free`; `pytorch_model.bin failed its check — try again`; `huggingface.co answered HTTP 404 for <file>`; `conversion failed — <exception class>`.

- [ ] **Step 1: Write the failing tests** over a local `http.server` with tiny files and a `ModelSpec` made for them. The server fixture can cut a response short, ignore `Range`, and record each request's path and headers.

```python
def test_a_fetched_model_is_a_folder_holding_only_what_finish_wrote(server, tmp_path): ...
    # final == tmp_path/"tiny"/spec.folder, listing == finish's output, no staging left
    # and an older revision's folder under tiny/ is gone
def test_a_wrong_checksum_installs_nothing_and_the_next_fetch_succeeds(server, tmp_path): ...
    # FetchFailed "failed its check"; final absent; serve the right bytes -> installed
def test_a_cut_download_resumes_and_is_verified_whole(server, tmp_path): ...
    # first fetch fails; second sends "Range: bytes=N-"; installed bytes equal the original
def test_a_server_that_ignores_range_starts_the_file_over(server, tmp_path): ...
def test_a_failed_finish_installs_nothing(server, tmp_path): ...            # "conversion failed"
def test_too_little_disk_is_named_before_any_request(server, tmp_path, monkeypatch): ...  # no request made
def test_no_network_is_named(tmp_path): ...                                  # a closed local port
def test_no_request_carries_credentials(server, tmp_path, monkeypatch): ...  # HF_TOKEN set -> no Authorization
def test_the_catalog_pins_full_commits_and_hashes():
    for mlx in (True, False):
        for spec in catalog(mlx=mlx).values():
            assert all(re.fullmatch(r"[0-9a-f]{40}", f.revision) for f in spec.files)
            assert all(re.fullmatch(r"[0-9a-f]{64}", f.sha256) and f.size > 0 for f in spec.files)
    assert list(catalog(mlx=True)) == ["bge-m3", "bge-reranker-v2-m3", "docling"]
```

- [ ] **Step 2: Run them.** Expected: FAIL at import.
- [ ] **Step 3: Implement.** Conversions run inside the fetch process; MLX's `finish` also copies `tokenizer.json`. Rewrite the conversion test against `main_reranker` alone.
- [ ] **Step 4: Run the suite and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat(rag): a pinned model catalog and a process that fetches it`

### Task 8: Load every model from Groundly's folder

**Files:**
- Create: `services/rag/src/groundly_rag/models/store.py`, `tests/rag/conftest.py`, `tests/rag/stub_fetcher.py`
- Modify: `services/rag/src/groundly_rag/{app,__main__,embedder,reranker}.py`, `services/rag/src/groundly_rag/embedding/{embeddings,mlx_xlmr}.py`, `services/rag/src/groundly_rag/extraction/{extract,extract_worker}.py`, `apps/server/src/groundly_server/infra/supervisor.py` (`rag_supervisor`), `.github/workflows/ci.yml`, `tests/conftest.py`
- Test: `tests/rag/{test_store (new),test_engine,test_reranker,test_extract_session}.py`

**Interfaces:**
- Consumes: Task 7.
- Produces:

```python
class ModelFetchError(RuntimeError): ...   # f"could not install {name}: {reason}"
class ModelMissing(RuntimeError): ...      # f"{name} is not installed — run `groundly models install`"

class ModelStore:
    def __init__(self, root: Path, specs: dict[str, ModelSpec], fetcher: list[str]) -> None: ...
    def path(self, name: str) -> Path: ...            # raises ModelMissing
    def ensure(self, names: Iterable[str]) -> None: ...  # blocks; fetches what is missing at the same time
    def fetching(self) -> list[str]: ...
```

- The store runs `[*fetcher, name, str(root)]`. `default_store(home: Path) -> ModelStore` (in `store.py`) decides the engine with `mlx_available()`, once, and builds the matching catalog and fetcher command. `create_app(..., models: ModelStore | None = None)` uses it by default. `BgeM3(models, idle_seconds)`, `BgeReranker(models, idle_seconds)`, `SubprocessExtractor(..., docling: Path | None = None)`.
- Test-only environment, next to `GROUNDLY_RAG_EMBEDDER`: `GROUNDLY_MODELS_DIR` replaces `home/models`; `GROUNDLY_RAG_FETCHER=<script>` replaces the fetch process; `GROUNDLY_RAG_ENGINE=torch` makes `mlx_available()` false.
- Produces (`tests/conftest.py`): sets `GROUNDLY_MODELS_DIR` to `~/.cache/groundly-tests/models` unless set, so tests never touch the student's folder; session fixture `docling_models` installs docling there. `tests/rag/conftest.py` requests it automatically; fixtures and tests elsewhere that extract for real (`core` among them) request it by name.
- Until Task 9, indexing on a home without models fails by name instead of fetching them. That is expected between these two commits.

**Rules:**
- One fetch per model: a dict of futures under the store's own lock; the fetch runs on a daemon thread to its end, whoever waits. A finished fetch leaves the dict, so a failure is never remembered.
- The fetch process gets an allow-listed environment: `PATH`, `HOME`, `USERPROFILE`, `SYSTEMROOT`, `TMPDIR`, `TEMP`, `TMP`, `LANG`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `HF_ENDPOINT`, and `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` in both cases. A killed one is reported as `the download process ended (SIGKILL)`.
- `_search` calls `models.ensure` before taking any model: `bge-m3`, plus the reranker when `req.rerank`. A model replaced by a stub is never ensured. `_build()` only calls `path()`, so no wait happens under the `LazyModel` lock. Delete `ensure_downloaded`, `cached_snapshot` and `remove_cached`.
- `rag_supervisor` adds `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` to RAG's environment. The extraction worker also gets `HF_HUB_CACHE` and `GROUNDLY_DOCLING` set to docling's folder, and opens `tokenizer.json` there.
- `working` in `/health` gains `downloading {name}` per fetch.

- [ ] **Step 1: Write the failing tests**

```python
# tests/rag/test_store.py — over tests/rag/stub_fetcher.py, which logs its argv and environment
# and then installs, fails, sleeps or is killed, by model name
def test_two_callers_cause_one_fetch_and_share_its_result(tmp_path): ...   # success, then failure
def test_different_models_are_fetched_at_the_same_time(tmp_path): ...
def test_a_failed_fetch_is_named_and_the_next_call_tries_again(tmp_path): ...  # "could not install bad: boom"
def test_a_killed_fetch_installs_nothing(tmp_path): ...                     # "SIGKILL"; path() raises ModelMissing
def test_the_fetch_process_gets_no_token_and_no_credentials(tmp_path, monkeypatch): ...
    # GROUNDLY_RAG_TOKEN, HF_TOKEN, HUGGING_FACE_HUB_TOKEN, GROUNDLY_HOME set -> none logged; HTTPS_PROXY is
def test_waiting_for_a_fetch_does_not_block_another_models_load(tmp_path): ...
    # the reranker's fetch sleeps; a LazyModel loads and unloads meanwhile

# tests/rag/test_extract_session.py
def test_the_scan_reads_the_same_from_groundlys_folder(docling_models):
    with SubprocessExtractor(docling=docling_models) as extractor:
        [chunk] = extractor.extract(CORPUS / "Labs/scan-clock.png").chunks
    assert chunk.text == "The clock algorithm approximates LRU page replacement."
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The slow parity tests in `test_engine.py` take the MLX form from the shared folder and the torch form from a second store at `~/.cache/groundly-tests/models-torch`, since installing one form removes the other.
- [ ] **Step 4: CI.** The macOS job caches `~/.cache/groundly-tests` instead of the Hugging Face cache and `~/.groundly/models`, with `hashFiles('services/rag/src/groundly_rag/models/catalog.py')` as key; drop the step that reads the pins.
- [ ] **Step 5: Run the suite, `uv run --locked pytest -m slow tests/rag -q` and the checks.** Expected: PASS. The first run downloads about 10 GB.
- [ ] **Step 6: Commit** — `feat(rag): load every model by path from Groundly's own folder`

### Task 9: Index fetches first; `groundly models`, `install`, `uninstall`

**Files:**
- Modify: `packages/contracts/src/groundly_contracts/{api,rag}.py`, `services/rag/src/groundly_rag/{app,models/store}.py`, `apps/server/src/groundly_server/infra/rag.py`, `apps/server/src/groundly_server/modules/indexing/{application,ports}.py`, `apps/server/src/groundly_server/modules/system/{__init__,application,ports}.py`, `apps/server/src/groundly_server/{container.py,hosts/api.py}`, `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py`, the API document and types
- Test: `tests/server/{test_handlers,test_system}.py`, `tests/rag/{test_store,test_app}.py`, `tests/cli/test_cli.py`, `tests/integration/test_models.py` (new)

**Interfaces:**
- Produces (`api.py`): `ModelInfo`: `name: str`, `revision: str`, `state: Literal["installed", "missing", "downloading"]`, `size: int` (bytes on disk), `downloaded: int`, `total: int`. `ModelList`: `models: list[ModelInfo]`, `disk: int` (every byte under `models/`). `Uninstalled`: `freed: int`.
- Produces (`rag.py`): `RagInstallRequest`: `purpose: Literal["all", "index"]`. `RagUninstallResponse`: `freed: int`, `working: list[str]` (not empty means refused).
- RAG routes: `GET /models` → `ModelList`; `POST /models/install` → `ModelList`, or 502 naming the model and reason; `POST /models/uninstall`. `index` means `bge-m3` and docling, less any replaced by a stub; `all` is always all three.
- Core: `RagIndexer.prepare() -> None` (installs for `index`); `ModelAdmin(Protocol)` in `system/ports.py` with `models() -> ModelList`, `install() -> ModelList`, `uninstall() -> int`, all implemented by `HttpRag`; messages `ListModels`, `InstallModels`, `UninstallModels`; routes `GET /api/models`, `POST /api/models/install`, `POST /api/models/uninstall`.
- `ModelStore.listing() -> ModelList`; `ModelStore.uninstall() -> int`, which raises `OSError` naming the folder when the root is a symlink.
- Client: `models()`, `install_models()` (no timeout), `uninstall_models()`.

**Rules:**
- `SourceIndexer` awaits `prepare()` only when `sent` is not empty and before `_index`, raced against `cancel`. If cancel wins, the run ends stopped on cancel with no outcome for the files it did not send.
- `downloaded` is the size of the declared files present in staging, capped at `total`; no progress channel is needed.
- RAG uninstalls under the lock that admits index runs and searches: refuse when anything is in progress, unload both models, then delete. Core first refuses for a running job, as unload does.
- The search timeout message becomes ``the RAG service did not answer within 600 s — a model may still be downloading, see `groundly models` ``.

**CLI output:**

```text
bge-m3              5617a9f61b02  installed    1.2 GB
bge-reranker-v2-m3  953dc6f6f85a  downloading  41% of 2.3 GB
docling             8f39ad3c0b4c  missing
```

`install` sends its request from a daemon thread and polls the list every `POLL_SECONDS`, printing a line when a model's state changes or it passes another 10%. Nothing missing: `all models are installed`. Ctrl-C: ``still downloading — see `groundly models` ``, exit 130. `uninstall` shows the list and `disk`, then asks; afterwards `deleted 2.8 GB — the next index or search downloads the models again`. Nothing there: `no models are installed`, exit 0.

- [ ] **Step 1: Write the failing tests**

```python
# tests/server/test_handlers.py
async def test_models_are_fetched_once_before_any_file_and_only_when_needed(): ...
    # two files -> prepare() once, before index(); an unchanged folder -> never
async def test_a_failed_fetch_fails_the_run_before_any_file(): ...   # RagFailed propagates; no outcome
async def test_cancelling_during_the_fetch_stops_with_no_outcomes(): ...  # stopped_on_cancel; index() not called

# tests/rag/test_app.py
async def test_uninstall_is_refused_by_name_while_rag_works(tmp_path): ...  # search, index, download
async def test_a_search_without_reranking_does_not_fetch_the_reranker(tmp_path): ...

# tests/rag/test_store.py
def test_uninstall_deletes_everything_under_models_and_nothing_else(tmp_path): ...
    # both models, a staging folder and an unknown folder go; a sibling subjects/ and a decoy HF cache stay
def test_uninstall_refuses_a_symlinked_models_folder(tmp_path): ...  # OSError; the target is intact
def test_a_download_in_progress_shows_its_bytes(tmp_path): ...       # downloading, 0 < downloaded < total

# tests/integration/test_models.py — a real Core, stub engines and the stub fetcher
def test_install_then_list_then_uninstall(models_core): ...
def test_ctrl_c_leaves_the_download_running(models_core): ...
    # SIGINT to `groundly models install` -> exit 130; the models become installed anyway
def test_cancelling_a_job_during_its_fetch_leaves_the_fetch_running(models_core): ...
def test_a_failed_install_names_the_model_and_exits_1(models_core): ...

# tests/cli/test_cli.py
def test_models_prints_one_line_per_model(fake): ...          # exactly the block above
def test_uninstall_asks_and_minus_y_does_not(fake): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** RAG, then Core, then client and CLI.
- [ ] **Step 4: Regenerate the API document and types; run the suite, `uv run --locked pytest -m slow tests/integration tests/e2e -q` and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: groundly models, install and uninstall`

---

## Increment 4 — Status and traces

### Task 10: Status that says what is running

**Files:**
- Create: `apps/server/src/groundly_server/infra/memory.py`
- Modify: `packages/contracts/src/groundly_contracts/api.py`, `apps/server/src/groundly_server/modules/system/{application,ports}.py`, `apps/server/src/groundly_server/container.py`, `apps/cli/src/groundly_cli/app.py`, the API document and types
- Test: `tests/server/{test_memory (new),test_system}.py`, `tests/integration/test_core_process.py`, `tests/cli/test_cli.py`, `tests/security/test_loopback_proxy.py` and `tests/client/test_client.py` (new shape)

**Interfaces:**
- Produces (`memory.py`): `memory_mb(pid: int) -> int | None`, None when the process is gone or unreadable; `children_mb(pid: int) -> int | None`, the sum over descendants, None without any. macOS reads the physical footprint:

```python
_lib = ctypes.CDLL("/usr/lib/libproc.dylib")
info = (ctypes.c_uint64 * 64)()  # rusage_info_v4: a 16-byte uuid, then uint64 fields
if _lib.proc_pid_rusage(pid, 4, ctypes.byref(info)) != 0:
    return None
footprint = info[9]  # ri_phys_footprint
```

- Produces (`api.py`): `Status`: `version: str`, `core: CoreStatus`, `rag: RagStatus`, `jobs: JobCounts`. `CoreStatus`: `memory_mb: int | None`. `RagStatus`: `state: Literal["stopped", "starting", "running", "not_answering"]`, `cause: str | None` (at most 200 characters), `memory_mb: int | None`, `children_mb: int | None`, `models: list[str]`. `JobCounts`: `running: int`, `queued: int`.
- CLI, as in the spec. Running: `RAG    running   1180 MB, worker processes 812 MB, bge-m3 loaded`. Not answering: ``RAG    not answering — run `groundly stop`, then `groundly start` ``. Never started: `RAG    stopped`.

- [ ] **Step 1: Write the failing tests**

```python
def test_memory_sees_what_a_process_holds(): ...
    # a child holding 200 MB of written bytes -> 200 <= memory_mb(child.pid) <= 400; after it exits -> None
@pytest.mark.parametrize("state", ["stopped", "starting", "running", "not_answering"])
async def test_status_reports_each_rag_state_without_a_use(state): ...
async def test_status_fits_every_clients_probe(): ...
    # longest cause, both models, large numbers -> len(Status(...).model_dump_json()) < 4096
def test_status_never_starts_rag_and_names_a_crash(slow_core): ...
    # before first use: stopped, cause None; during an index: running, models, jobs.running == 1;
    # after SIGKILL of RAG: stopped, cause "SIGKILL"; its pid never comes back from status alone
def test_status_still_answers_while_rag_is_frozen(slow_core): ...
    # SIGSTOP RAG -> read_start() is not None and state == "not_answering"; then SIGCONT
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Read memory in `asyncio.to_thread`; ask `/health` only when the state is `running`.
- [ ] **Step 4: Regenerate the API document and types; run the suite, the slow integration tests and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: status shows processes, memory, models and jobs`

### Task 11: Telemetry: links, the attribute list, pruning, log ids

**Files:**
- Modify: `packages/telemetry/src/groundly_telemetry/{__init__,sqlite}.py`, `apps/server/src/groundly_server/{app,__main__}.py`, `apps/server/src/groundly_server/infra/mediation.py`, `services/rag/src/groundly_rag/__main__.py`
- Test: `tests/telemetry/test_tracing.py`, `tests/server/test_mediation.py`

**Interfaces:**
- Produces: `traced(name: str, *, links: Sequence[SpanContext] = (), root: bool = False, **attributes: str | int | None)`, a context manager yielding the span. It writes attributes as `groundly.<key>`, drops None, records no exception, and marks an error with the exception's class name only. `TracingBehavior` uses it.
- Produces: `ATTRIBUTES: frozenset[str]` = `http.request.method`, `http.response.status_code`, and `groundly.` + `job_id`, `retry_of`, `subject`, `file`, `pages`, `chunks`, `count`, `outcome`, `engine`, `model`. The exporter drops any other key, so the list is enforced in one place.
- Produces: table `spans` gains `links TEXT` (a JSON list of `trace_id:span_id`) and an index on `start_ns`; an existing `traces.db` gets the column added. `prune_spans(db_path: Path, days: int = 7) -> int`.
- Produces: `setup_logging() -> None`, the root handler on stderr with the format `%(asctime)s %(levelname)s %(name)s trace=%(trace_id)s span=%(span_id)s %(message)s`, `-` when there is no span. Both processes call it, and uvicorn gets `log_config=None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_links_are_stored(tmp_path): ...
def test_an_attribute_outside_the_list_is_dropped(tmp_path): ...  # traced("x", query="SECRET") -> not in the dump
def test_a_traces_db_from_phase_3_gains_the_links_column(tmp_path): ...  # its old rows stay
def test_prune_deletes_only_spans_older_than_seven_days(tmp_path): ...   # returns 1 of 2
def test_a_log_line_carries_the_current_trace(capfd): ...
async def test_core_prunes_at_startup_and_survives_an_unusable_traces_db(tmp_path): ...
    # traces.db is a directory -> the app starts, a request answers 200, one warning is logged
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Core's lifespan runs one task: prune in a thread, then sleep 3,600 s, repeat; errors are logged by class name.
- [ ] **Step 4: Run the suite and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat(telemetry): links, a fixed attribute list, pruning and log ids`

### Task 12: Follow one job from its request to its last file

**Files:**
- Modify: `apps/server/src/groundly_server/modules/jobs/application.py`, `apps/server/src/groundly_server/infra/supervisor.py`, `services/rag/src/groundly_rag/{app,retrieval}.py`, `services/rag/src/groundly_rag/models/store.py`, `services/rag/src/groundly_rag/embedding/embeddings.py`
- Test: `tests/integration/test_traces.py` (new), `tests/security/test_trace_privacy.py`

**Interfaces:** Consumes Task 11's `traced`. Produces these span names, with their attributes besides the outcome:

| Span | Where | Attributes |
| --- | --- | --- |
| `job` | `JobRunner._run`, root, linked to the request | `job_id`, `subject`, `retry_of` |
| `rag start`, `rag stop` | supervisor | — |
| `model fetch` | `ModelStore` | `model` |
| `model load`, `model unload` | `LazyModel` | `model`, `engine` |
| `file` › `extract`, `embed`, `store` | `_index_one` | `file` (ordinal), `pages`, `chunks` |
| `encode query`, `channel dense`, `channel sparse`, `channel bm25` (each channel's `name`), `fuse`, `rerank` | `retrieval` | `count` |

- The runner keeps `dict[int, SpanContext]` from job id to the span that queued it, in memory, dropped when the job leaves the queue. Every enqueue, merges included, sets `groundly.job_id` on the current span; a retry also sets `groundly.retry_of`.
- The index and fetch threads start with `contextvars.copy_context().run`, otherwise their spans have no parent.

- [ ] **Step 1: Write the failing tests**

```python
async def test_a_job_is_followed_from_its_request_to_its_last_file(core, tmp_path): ...
    # two .md files: the `job` span links to the EnqueueIndex span; RunIndexJob, POST /index and two `file`
    # spans are in the job's trace; file ordinals {1, 2}; each file has extract, embed and store children
async def test_a_merged_request_records_the_job_it_joined_and_a_retry_its_origin(gated, tmp_path): ...
async def test_a_search_shows_where_its_time_went(core, tmp_path): ...

# tests/security/test_trace_privacy.py
async def test_no_private_string_reaches_a_trace(core, tmp_path): ...
    # SECRET markers in the folder name, a file name, its text, its heading, the query and a file that fails
    # -> index, search, retry; "SECRET" is nowhere in traces.db
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the suite and the checks.** Expected: PASS.
- [ ] **Step 5: Commit** — `feat: job, model, file and search spans`

---

## Increment 5 — Acceptance

### Task 13: Offline run, numbers, parity, review

Steps 3 to 5 need the development Mac, the network for the first install, about 12 GB of free disk, and `bench/reference/apd-materials`.

**Files:**
- Create: `bench/acceptance/__init__.py`, `bench/acceptance/offline.py`, `bench/acceptance/lifecycle.py`
- Modify: `bench/retrieval/run.py` (sample peak footprint next to peak RSS), `docs/v2/parity.md` (rows `groundly models`, `models install`, `models uninstall`, `idle model unload`), the Phase 4 spec (results), `tests/e2e/test_acceptance.py` (RAG is stopped after `start`)
- Test: `tests/bench/test_retrieval_metrics.py`

**Interfaces:**
- `uv run --locked python -m bench.acceptance.offline [--engine torch]`: on an empty temporary home, with `GROUNDLY_MODELS_DIR` unset, `start` and `models install`; stop; start again under `sandbox-exec` and go through acceptance item 5. It prints each step and exits 1 at the first failure. Sandbox profile (checked: loopback works, an outside address gives EPERM, names do not resolve):

```text
(version 1)(allow default)
(deny network-outbound)
(allow network-outbound (remote ip "localhost:*") (remote unix-socket))
(deny network-outbound (literal "/private/var/run/mDNSResponder"))
```

- "No external connection attempted" needs a witness, because macOS does not log these denials. The sandboxed run gets `HTTP_PROXY` and `HTTPS_PROXY` pointing at a proxy on localhost, inside the script, that refuses and records every request. The record must be empty up to the last step. The last step deletes docling's folder and indexes a new file: the job's error names `docling`, and the record now holds `huggingface.co:443`, which proves the witness works.
- `uv run --locked python -m bench.acceptance.lifecycle`: prints the Markdown table of acceptance item 6, with memory from `memory_mb` 5 s after each unload. It shortens the idle windows through `config.toml` and reports that it did.

- [ ] **Step 1: Write the failing test** for the sampler's footprint (tree sum, peak kept), run it, implement it, run it again. Expected: FAIL, then PASS.
- [ ] **Step 2: Write both scripts;** run `uv run --locked python -m bench.acceptance.offline`. Expected: every step `ok`, exit 0.
- [ ] **Step 3: Run it with `--engine torch`.** Expected: the same. Delete its temporary home afterwards.
- [ ] **Step 4: Run the lifecycle script** and paste its table into the spec under acceptance item 6.
- [ ] **Step 5: Run the bench** — `uv run --locked python -m bench.retrieval.run --label phase-4`. Expected: exactly 0.940, 0.980 and 0.835. Record indexing time next to 234.9 s, and peak memory as RSS (next to 4,272 MB) and as footprint. A different score is a defect: stop and find it; do not record it as a result.
- [ ] **Step 6: Check acceptance item 1** row by row against `tests/server/test_supervisor.py` and `tests/integration/test_core_process.py`, and items 2 to 4 against Tasks 6, 8, 9 and 12. Add any missing test.
- [ ] **Step 7: Update the parity rows** to `redesigned`, naming their v2 tests, after reading v1's intent: `git show d4cc0fb:tests/cli/test_cli_models.py` and the idle tests in `d4cc0fb:tests/llm/test_llm_embeddings.py`.
- [ ] **Step 8: Run the whole suite, slow tests included, and the checks.** Expected: PASS.
- [ ] **Step 9: Review** the branch with the `security-reviewer` and `adversarial-reviewer` agents; fix what they confirm.
- [ ] **Step 10: Commit** — `docs(v2): Phase 4 acceptance results`
