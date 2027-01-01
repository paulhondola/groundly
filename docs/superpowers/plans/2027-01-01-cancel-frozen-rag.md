# `cancel-frozen-rag`: a cancelled job ends when RAG freezes: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. Do one task at a time, test first. Read **Global Constraints** and **Decisions** before any task.

**Goal:** A cancelled import or index job ends also when RAG is frozen, and Core stops that RAG so that the next job gets a new one.

**Architecture:** The supervisor gets one operation that stops a working service and runs to its end. `HttpRag` passes it on, and also says whether a running RAG is silent and whether a request ran out of its own time. The import job puts a fixed limit on its RAG requests after a cancel. The index job watches RAG's health route from the cancel until its last request ends.

**Tech Stack:** Python ≥3.11, asyncio, httpx, psutil, pytest. No new dependency.

**Spec:** [A cancelled job ends when RAG freezes](../specs/2027-01-01-cancel-frozen-rag-design.md)

**Card:** cancel-frozen-rag, #182

**Rule files changed:** `.claude/rules/architecture.md`

The approved spec's own commits on this branch already hold that edit, with those of the architecture spec and the architecture map. No task edits any of the three again.

**Shared code:** with `feat/backup-restore` ([PR 244](https://github.com/paulhondola/groundly/pull/244)), which will probably land first. Likely text conflicts: `modules/sharing/application.py` (the imports, `RunImportJobHandler._index`, and `_check_citations`, whose call of `check_import` gets `mark_missing` there and is wrapped by Task 3 here), `modules/sharing/ports.py` (`Passages`, which gets `indexed` there and `stop_now` here), `tests/server/test_import.py` (`_Rig`) and the neighbouring lines on jobs in `.claude/rules/architecture.md`. It also changes other parts of `modules/grounding/application/citations.py` (`check_import` and `_look_up`, not `revalidate`), `tests/server/fakes.py` (`InMemoryJobStore`, not `RecordingRevalidator`) and `tests/contracts/test_http_rag.py`, which git should merge by itself. One conflict is not textual: its restore calls `self._passages.indexed(...)` in `_build`, a RAG request of an import job with a 60 s limit. Whichever branch lands second must send that call through `_cancellable` of Task 3 and turn a failure after the cancel into `_Stopped`, as `_index` does. Its `RunBackupJob` handler has a `_cancellable` of its own, which waits for a frozen RAG without a limit; the spec gives exports no new limit, so this card leaves it alone. `RunImportJobHandler`'s constructor, which it changes, `container.py` and `hosts/api.py` are not touched here. `usage-limit` and `semantic-chunking` are on `main` now and changed no function this plan names. The open pull requests 203 and 225 share none either; 225 changes only the export in `modules/sharing/application.py`.

**Lands after:** none

**Approved runs:** none. No task starts a real agent or uses the network.

**Removed guards and accepted limits:**

- Guard: `Supervisor` never stops a working service except when Core ends; `stop_now` (Task 1) does, for a cancelled import (Task 3) and a cancelled index job (Task 4). Today: `stop_if_idle` returns False and `unload` raises `WorkerBusy` while work is running, and nothing else stops RAG. After this change: both still refuse, and the two cancelled jobs may stop RAG through `stop_now`. Spec: orders it, in "Stopping RAG".
- Limit: a healthy import build that needs longer than 30 s after the cancel is cut off, Task 3. Today: the job waits until the build notices the cancel between two files, 32.7 s measured for a file of 20,000 passages. After this change: RAG is stopped at 30 s and the job ends as `cancelled`. Spec: accepts it.
- Limit: every other request that runs in RAG when it is stopped ends with it, and all but the switch in the next limit fail: an export, and a backup's once `backup-restore` is merged; a page or heading read; a gate's checks of an agent's questions or topic map; a cache clear; and the removal of a course or an index, Tasks 3 and 4. Today: a cancel never ends another request. After this change: each fails with the named cause below. It can be run again, and the same command finishes an interrupted removal. Spec: doesn't say; the owner accepted it on 1 January 2027.
- Limit: a switch of another course's active index goes through without the rest of its check that RAG can search the index and of its citation recheck, if RAG is stopped during them, Tasks 3 and 4. Today: a cancel never affects a switch. After this change: the switch succeeds, with one line in the log, because `CitationLookup.before_switch` lets only `IndexNotBuilt` and `IndexRefused` refuse it. That course's next index run makes up both. It asks RAG for the index before anything else: a missing or outdated one is built again, and one that RAG refuses, such as one a newer Groundly wrote, fails the job with the cause. After its files it rechecks the citations. Until then, if the index can't be searched, the student sees no warning at the switch. A search or a page read then fails with "<course> has no usable index yet — index it with `groundly index <course>`", or with RAG's cause for a refused index. Spec: doesn't say.
- Limit: a search or a model download that runs when RAG is stopped is cut off, and models load again, Tasks 3 and 4. Today: a cancel never ends another request. After this change: the search fails with "the RAG service stopped unexpectedly (SIGKILL) — try again", or the cause of however the process ended, and the download stops. Spec: accepts it.
- Limit: a cancel of an index job before the first file is sent no longer ends it at once when RAG is silent, Task 4. This holds during the copy, the scan and the wait for models. Today: the job ends at once and leaves the frozen RAG running. After this change: it ends at RAG's first answer since the cancel, which a healthy RAG gives at once, or after RAG was stopped, up to about 37 s later. A RAG that is starting or not running costs no wait. Spec: orders it, in Must item 6; the owner confirmed on 1 January 2027 that it also holds while no request is running.
- Limit: the real waits are a little longer than 30 s plus 5 s for the stop, Tasks 3 and 4. Today: there is no limit. After this change: an import takes up to 0.3 s more, about 35 s in all. An index job takes up to 1.5 s more, about 37 s in all, because one health question waits 0.5 s and the next follows after 1 s. These figures are worked out from the constants, not measured. Spec: doesn't say.
- Limit: an index job whose request ran into its own 60 s limit after the cancel doesn't stop RAG at once, Task 4. Today: such a job fails with "the RAG service did not answer within 60 s" and leaves RAG running. After this change: RAG gets about 5 more seconds, which is three or four more health questions, and is stopped only if it stays silent. With the stop that is about 10 s after the timeout, and never later than the 37 s above. The job ends as `cancelled` either way. Spec: doesn't say; its design text stops RAG at once, its Must item 7 forbids a stop after one missed answer, and the owner decided for item 7 on 1 January 2027.
- Limit: a cancelled index job whose recheck of stored citations ran out of time, or whose RAG was stopped during it, still ends as finished without a warning, Task 4. Today: the failure of each file's lookup is only logged, and the job ends the same way. After this change: the same, and the next run rechecks what is left. Spec: doesn't say.
- Guard: `CitationLookup.revalidate` swallows every `RagFailed`, Task 4. Today: a lookup that runs out of its 60 s is logged and the next file is asked, also after a cancel. After this change: after a cancel the first such timeout ends the recheck. A run nobody cancelled stays as it is: every file is asked, each failure is only logged, and nothing is raised. Spec: orders it, in "A cancelled index job", which ends the wait at a request's own limit until the job's last request.

## Global Constraints

- Work from the repository root on `fix/cancel-frozen-rag`. `S/` is `apps/server/src/groundly_server/`. "Item N" is the spec's Must item N.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`.
- The limits are constants in the code: no setting and no environment variable. Tests shorten them with `monkeypatch.setattr`.
- A job nobody cancelled, searches, exports and model operations get no new limit.
- Edit no file under `.claude/`, `.github/` or `docs/superpowers/specs/`, and not `docs/v2/architecture-map.md`.
- `domain` imports no other layer. A module reaches RAG only through its own port. Adapters are imported only by the composition root.
- Logs and job errors never hold course text, file names or paths. Log an exception by its type.
- Comments and docstrings state intent and invariants, never history.
- An edit hook runs `ruff --fix` after each Python edit and removes unused imports: change the body first, add the import last.
- Never open `~/.groundly`, and never signal a process that the test or check didn't start.
- Each task ends green on the tests it names and on the checks: `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check .`, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`. Never run the full suite.
- One commit per task, without a Co-Authored-By line. Never amend, and never use a bare `git stash`.

## Decisions

- **One name, `stop_now`, in every layer:** `Supervisor.stop_now() -> bool`, `HttpRag.stop_now() -> bool` and the ports `sharing.Passages` and `indexing.RagIndexer`. True means that the process running at the call has ended. False means that RAG is still starting and was left alone.
- **"Still starting" is decided before the first `await`** in `Supervisor.stop_now`, and `HttpRag.stop_now` only awaits it. So no other task runs between the decision and the caller's `task.cancel()`. Otherwise the start could finish in between, the build would be sent, and staging would be deleted under it.
- **The stop runs in a task of its own**, which the supervisor holds and the caller awaits through `asyncio.shield`. `_stop_locked` clears `_proc` before it kills, so a stop that was cut off would leave a process `shutdown()` can't find. The task holds `_lock`, for which `shutdown()` and `use()` already wait.
- **The stop is for the process seen at the call.** If another has taken its place when the lock is free, it is left alone.
- **A request that ran out of its own time** gets its own type, `RagTimedOut(RagFailed)`, because a module may not import httpx.
- **`silent()`** is True only when RAG's process is running and its health route gave no answer. A RAG that is starting, or isn't running, holds nothing up and is not silent. That keeps the 30 s from running during a start.
- **The index watch decides "cancelled", not the exception's type.** A RAG that crashes by itself after the cancel still fails the job.
- **A cancel while no request to RAG is running also stops a frozen RAG.** Decided by the owner on 1 January 2027, as Must item 6 says. Every exit of `SourceIndexer.run` on a cancel before the first file is sent waits until RAG has answered since the cancel or was stopped: after the copy, before the scan is recorded, before the models are fetched, and during and after that fetch. One wait in `run`, after the inner run returned, covers them all. `silent()` is False for a RAG that is healthy, starting or not running, so none of these waits longer than one health question, and none starts RAG.
- **One missed answer never stops RAG.** Decided by the owner on 1 January 2027: Must item 7 wins over the design text. When a request ran into its own limit after the cancel and RAG hasn't answered since, the watch keeps asking for `_LAST_CHANCE_SECONDS`, 5 s, and RAG is stopped only if it stays silent. This is for the index job only. A cancelled import keeps its fixed 30 s and its stop at the timeout.
- **The recheck learns of the cancel through the cancel event itself:** `revalidate(subject, index, cancel=None)`. Its one caller in the product is `SourceIndexer`.
- **The index watch goes on after its own stop,** because the recheck after a failed cleanup starts a new RAG.
- **The container doesn't change:** `HttpRag` already is `sharing.Passages` and `RagIndexer`.

| Item | Proved by |
| --- | --- |
| 1, 2, 3 | Task 5 `test_a_cancel_ends_an_import_whose_build_is_frozen`; Task 3 `test_staging_goes_only_after_the_stop` |
| 4 | Task 3 `test_a_build_that_answers_cancels_but_does_not_end_is_stopped`, `test_a_build_that_ends_within_the_limit_keeps_its_rag`; Task 5 `test_a_healthy_build_that_is_cancelled_keeps_its_process` |
| 5 | Task 3 `test_a_frozen_lookup_is_stopped`, `test_a_lookup_that_runs_out_of_its_own_time_is_stopped`; Task 5 `test_a_cancel_ends_an_import_whose_lookup_is_frozen` |
| 6 | Task 4, the tests of `indexed`, the fetch, the stream and the exits without a request; Task 5 `test_a_cancel_ends_an_index_job_and_the_next_one_finishes_it`, `test_a_cancel_before_the_first_file_ends_the_job` |
| 7 | Task 4 `test_a_rag_that_answers_is_never_stopped`, `test_one_missed_answer_stops_nothing`, `test_an_answer_after_a_timeout_stops_nothing` |
| 8 | Task 4 `test_a_frozen_cleanup_ends_the_job_as_finished`; Task 5 `test_a_cancel_in_a_frozen_cleanup_ends_the_job_as_finished` |
| 9 | Task 1 `test_a_stop_goes_on_when_its_caller_is_cancelled`; Task 5 `test_core_that_stops_during_the_stop_leaves_no_rag` |
| 10 | Task 1 `test_stop_now_leaves_a_starting_worker_alone`; Task 3 `test_a_starting_rag_is_left_alone_and_gets_no_build` |
| 11 | Task 1 `test_stop_now_ends_a_working_worker_and_says_so`; Task 5 `test_a_search_fails_by_name_and_the_next_one_works` |
| 12 | Task 1 `test_idle_and_unload_still_refuse_a_working_worker` and the existing tests of `tests/server/test_supervisor.py` |

---

### Task 1: Let the supervisor stop a working service

**Files:**
- Modify: `S/infra/supervisor.py`
- Test: `tests/server/test_supervisor.py`

**Interfaces:**
- Produces: `async def stop_now(self) -> bool` on `Supervisor`. Not on `ManagedService`: the bridge and the sandbox don't need it.

- [x] **Step 1: Write the failing tests** in `tests/server/test_supervisor.py`, with the file's `make` fixture and stub. Freeze a worker with `os.kill(pid, signal.SIGSTOP)`; mark those tests `skipif(not hasattr(signal, "SIGSTOP"))`. In the tests that wait for the kill, set `supervisor_mod._STOP_TIMEOUT` to 0.25.
  - `test_stop_now_ends_a_working_worker_and_says_so`: env `STUB_SPAWN_CHILD=1`, a use in flight on `/sleep?s=30`, the worker suspended. `stop_now()` returns True, the worker's and its child's PIDs are gone, the use fails with `RagCrashed` matching `SIGKILL`, and the state is `WorkerState("stopped", None, "did not stop in time", "failed")`. The next use gets another PID, and the state then has no cause.
  - `test_a_use_during_stop_now_waits_for_a_new_process`: as `test_a_use_that_arrives_during_a_stop_gets_a_new_process`, with `stop_now` on a suspended worker.
  - `test_a_stop_goes_on_when_its_caller_is_cancelled`: worker suspended, `stop_now()` in a task. Once the state is `stopped` and the PID still exists, cancel the task and await `sup.shutdown()`. The PID is gone.
  - `test_stop_now_leaves_a_starting_worker_alone`: env `STUB_START_DELAY=0.3`. While the state is `starting`, `stop_now()` returns False, and the use that started it then succeeds with the PID seen during the start.
  - `test_stop_now_without_a_process_does_nothing`: a new supervisor returns True and its state stays `WorkerState("stopped", None, None)`.
  - `test_stop_now_spares_a_process_that_took_its_place`: hold `sup._lock`, call `stop_now()` in a task, replace `sup._proc` with another object while the lock is held, release it. The call returns True and `_terminate_tree`, replaced by a recorder, was not called. Put the real `_proc` back before the test ends.
  - `test_idle_and_unload_still_refuse_a_working_worker`: with a use in flight, `stop_if_idle()` returns False and `unload()` raises `WorkerBusy`. The same without a use when `/work` reports work. The PID stays the same.
  - `test_a_crash_before_stop_now_keeps_its_cause`: hold `sup._lock`, call `stop_now()` in a task, kill the worker with `SIGKILL` and wait for its end, then release the lock. The state is `WorkerState("stopped", None, "SIGKILL", "failed")`.
- [x] **Step 2: See them fail.** Run `uv run --locked pytest tests/server/test_supervisor.py -q`. Expected: the new ones fail with `AttributeError: ... 'stop_now'`, and `test_idle_and_unload_still_refuse_a_working_worker` passes.
- [x] **Step 3: Write it.**
  - `_stop_locked` gets `ended: Ended = "asleep"` as a keyword and passes it to `_record`. Existing callers stay as they are.
  - Add `self._stop_task: asyncio.Task[None] | None = None`.

```python
    async def stop_now(self) -> bool:
        """Stop the worker although it is working. False when it is still starting, which is left
        alone; that is decided before anything is awaited. The stop runs to its end even when the
        caller is cancelled."""
        if self._start_task is not None and not self._start_task.done():
            return False
        task = self._stop_task = asyncio.create_task(self._stop_seen(self._proc))
        task.add_done_callback(_consume_task_exception)
        await asyncio.shield(task)
        return True

    async def _stop_seen(self, seen: subprocess.Popen[bytes] | None) -> None:
        async with self._lock:
            if seen is None or self._proc is not seen or seen.poll() is not None:
                return  # it ended by itself, which keeps its own cause
            self._cancel_timer()
            await self._stop_locked("did not stop in time", ended="failed")
```

- [x] **Step 4: See them pass:** the same command. Then the checks.
- [x] **Step 5: Commit** as `feat(server): let the supervisor stop a working service`.

### Task 2: Say that RAG is silent, that a request ran out of time, and stop it

**Files:**
- Modify: `S/infra/workers.py`, `S/infra/rag.py`
- Modify: `tests/worker.py` (`FixedWorker`)
- Test: `tests/contracts/test_http_rag.py`

**Interfaces:**
- Consumes: `Supervisor.stop_now() -> bool`.
- Produces: `class RagTimedOut(RagFailed)` in `infra/workers.py`; `HttpRag.stop_now() -> bool`; `HttpRag.silent() -> bool`.

- [x] **Step 1: Write the failing tests** in `tests/contracts/test_http_rag.py`.
  - `test_a_request_that_runs_out_of_time_has_its_own_type`: a `MockTransport` that raises `httpx.ReadTimeout`. `find_citations` and `indexed` raise `RagTimedOut` with "the RAG service did not answer within 60 s". A 500 answer raises a `RagFailed` that is not a `RagTimedOut`.
  - `test_only_a_running_rag_without_an_answer_is_silent`: a `FixedWorker` with `mute = True` and state `running` is silent; with `mute = False` it isn't; with `mute = True` and state `starting` or `stopped` it isn't. In none of them was the worker's `use` entered, which would start RAG.
  - `test_stop_now_reaches_the_worker`: `HttpRag(worker).stop_now()` returns what the worker returned, for True and for False, and the worker recorded one stop each.
- [x] **Step 2: See them fail.** Run `uv run --locked pytest tests/contracts/test_http_rag.py -q`.
- [x] **Step 3: Write it.**
  - `RagTimedOut` has the docstring "The RAG service gave no answer within the request's own limit." `HttpRag._request` raises it in place of `RagFailed`, with the same message and `__cause__`. `_post_search` keeps raising a plain `RagFailed` with its longer message.
  - `RagWorker` gets the `state` property and `async def stop_now(self) -> bool`; remove the now repeated `state` from `ManagedWorker`.
  - `HttpRag.stop_now` is `return await self._worker.stop_now()` and nothing else, so that it adds no point where another task can run.
  - `HttpRag.silent` returns `self._worker.state.state == "running" and await self._worker.health() is None`. Docstring: "Whether RAG is running and leaves its health route unanswered. Starts nothing, and doesn't keep RAG awake."
  - `FixedWorker` gets `self.stops = 0`, `self.stopped = True` and `async def stop_now`, which counts and returns `self.stopped`. `RecordingWorker` in `test_http_rag.py` gets the two members if pyrefly asks for them.
- [x] **Step 4: See them pass:** `uv run --locked pytest tests/contracts/test_http_rag.py tests/server/test_supervisor.py tests/server/test_citation_lookup.py -q`. Then the checks.
- [x] **Step 5: Commit** as `feat(server): tell a silent RAG and a timed-out request apart`.

### Task 3: End a cancelled import after 30 s

**Files:**
- Modify: `S/modules/sharing/ports.py` (`Passages`), `S/modules/sharing/application.py` (`_cancellable`, `_index`, `_check_citations`)
- Modify: `tests/server/test_import.py` (`_Rig` only: `stop_now`), `tests/server/stub_service.py` (`do_POST`)
- Create: `tests/server/test_frozen_import.py`

**Interfaces:**
- Consumes: `RagTimedOut`, `HttpRag.stop_now() -> bool`.
- Produces: `Passages.stop_now() -> bool`; `_CANCELLED_SECONDS = 30.0`; `RunImportJobHandler._cancellable(work, cancel, ask=None)`.

- [x] **Step 1: Prepare the doubles.** `_Rig.stop_now` counts in `self.stops` and returns True. The stub service gets a `do_POST` that checks the token as `do_GET` does, reads the whole body by its `Content-Length` (an unread body can reset the connection), prints `posted <path>` to stderr, which the supervisor writes to its log, and answers 404 with `{"detail": "not found"}`.
- [x] **Step 2: Write the failing tests** in `tests/server/test_frozen_import.py`, reusing `_Rig`, `_SlowBuild`, `_run`, `_placed`, `_Container` and `_ended` from `tests.server.test_import`. Set `application._CANCELLED_SECONDS` to 0.2 and `_CANCEL_AGAIN_SECONDS` to 0.05, and put `asyncio.wait_for(..., 10)` around each run.
  - `test_staging_goes_only_after_the_stop`: a build that ends with `RagCrashed("SIGKILL")` once `stop_now` is over. `stop_now` waits 0.1 s and notes `rig.staging()` at its end. The run returns True, staging was still there at the end of the stop, and it is gone afterwards. Nothing is placed.
  - `test_a_build_that_answers_cancels_but_does_not_end_is_stopped`: `_SlowBuild` with `deaf=10**6`, its `stop_now` ending the build. True, exactly one stop, more than one cancel sent, and none after the stop began.
  - `test_a_build_that_ends_within_the_limit_keeps_its_rag`: `_SlowBuild` with `deaf=1` and the limit at 5. True, and no stop.
  - `test_a_frozen_build_ends_the_job_as_cancelled`: through `JobRunner` and `DispatchingImporter`, as `test_a_cancel_rag_never_answers_still_ends_the_job_as_cancelled` does. The job is `cancelled` with no error.
  - `test_a_frozen_lookup_is_stopped`: `find_citations` waits until `stop_now` runs, then raises `RagCrashed("SIGKILL")`. True, one stop, no cancel sent during the lookup, nothing placed and no staging left.
  - `test_a_lookup_that_runs_out_of_its_own_time_is_stopped`: the limit at 30. `find_citations` waits for the cancel, then raises `RagTimedOut`. True within 5 s, one stop, and staging still there when the stop began.
  - `test_a_timeout_without_a_cancel_still_fails_the_import`: the same without a cancel raises `RagTimedOut`, and no stop.
  - `test_a_starting_rag_is_left_alone_and_gets_no_build`: a real `Supervisor` on `stub_service.py` with `STUB_START_DELAY=1.5`, wrapped in `HttpRag`, whose `build_index`, `cancel` and `stop_now` replace the rig's. Cancel while it is starting. True before the start is over, and staging is gone. Once the state is `running` its PID is the one seen during the start, and the log holds no `posted /transfer/build`. As a control, a direct `build_index` call then fails with `RagFailed` and the log holds that line. Shut the supervisor down in a `finally`.
  - `test_a_core_that_stops_during_the_stop_keeps_the_staging`: `stop_now` waits on an event. Cancel the task during it. `CancelledError`, staging is kept, and no cancel was sent after the stop began.
- [x] **Step 3: See them fail.** Run `uv run --locked pytest tests/server/test_frozen_import.py -q`.
- [x] **Step 4: Write it.** `Passages.stop_now` has the docstring "Stop RAG although it is working, and return once its process has ended. False when it is still starting, which is left alone." Next to `_CANCEL_AGAIN_SECONDS`, add `_CANCELLED_SECONDS = 30.0` with the comment "How long a cancelled import waits for RAG. Its result is thrown away, so RAG is then stopped." Add `_T = TypeVar("_T")`, as `infra/threads.py` has it. Replace `_cancellable`:

```python
    async def _cancellable(
        self,
        work: Coroutine[object, object, _T],
        cancel: asyncio.Event,
        ask: Callable[[], Awaitable[None]] | None = None,
    ) -> _T:
        """The result of `work`, which holds a request to RAG. After the cancel, `ask` is called
        again and again to have RAG end it. When the time is up, or the request ran out of its
        own, RAG is stopped and _Stopped raised. `work` is over on every way out."""
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(work)
        cancelled = asyncio.ensure_future(cancel.wait())
        stopping = False  # from then on nothing is asked of RAG: that would start a new one
        try:
            await asyncio.wait([task, cancelled], return_when=asyncio.FIRST_COMPLETED)
            limit = loop.time() + _CANCELLED_SECONDS
            while not task.done() and not stopping:
                if loop.time() >= limit:
                    stopping = True
                    if not await self._passages.stop_now():
                        task.cancel()  # RAG is still starting, so the request was never sent
                    await asyncio.wait([task])
                    break
                if ask is not None:
                    await ask()
                left = max(0.0, limit - loop.time())
                await asyncio.wait([task], timeout=min(_CANCEL_AGAIN_SECONDS, left))
            error = None if task.cancelled() else task.exception()
            if cancel.is_set() and not stopping and isinstance(error, RagTimedOut):
                stopping = True
                await self._passages.stop_now()
            if stopping:
                raise _Stopped
            return task.result()
        except asyncio.CancelledError:
            if ask is not None and not stopping:
                await ask()
            task.cancel()
            await asyncio.wait([task])
            raise
        finally:
            cancelled.cancel()
```

  - `_index` calls it with `self._passages.build_index(request)` and `lambda: self._stop_build(request.operation)`. Its `except` and its two checks after the build stay.
  - `_check_citations` passes `self._citations.check_import(...)` through it without `ask`. Its `except` clauses stay.
  - Keep the task uncancelled after a stop that returned True: RAG's death ends its request, and a cancel could cut a write to the staged database, whose thread would go on.
- [x] **Step 5: See them pass:** `uv run --locked pytest tests/server/test_frozen_import.py tests/server/test_import.py tests/server/test_supervisor.py -q`. Then the checks.
- [x] **Step 6: Commit** as `fix(import): end a cancelled import when RAG freezes (#182)`.

### Task 4: End a cancelled index job when RAG is silent

**Files:**
- Modify: `S/modules/indexing/ports.py` (`RagIndexer`, `EvidenceRevalidator`), `S/modules/indexing/application.py`
- Modify: `S/modules/grounding/application/citations.py` (`revalidate`)
- Modify: `tests/server/test_handlers.py` (`FakeRag`: `silent`, `stop_now`; the two local `Evidence` doubles: the new parameter), `tests/server/fakes.py` (`RecordingRevalidator`: the new parameter)
- Create: `tests/server/test_frozen_index.py`
- Test: `tests/server/test_citation_lookup.py`

**Interfaces:**
- Consumes: `RagTimedOut`, `HttpRag.silent() -> bool`, `HttpRag.stop_now() -> bool`.
- Produces: `RagIndexer.silent`, `RagIndexer.stop_now`; `EvidenceRevalidator.revalidate(subject, index, cancel: asyncio.Event | None = None)`; `_SILENT_SECONDS = 30.0`, `_ASK_AGAIN_SECONDS = 1.0`, `_LAST_CHANCE_SECONDS = 5.0`; the private class `_SilenceWatch`. `SourceIndexer`'s constructor and `run` keep their signatures.

- [ ] **Step 1: Prepare the doubles.** `FakeRag.silent` returns False. `FakeRag.stop_now` returns True. `RecordingRevalidator.revalidate` and the two `Evidence.revalidate` in `test_handlers.py` take `cancel=None`; what they record stays the same.
- [ ] **Step 2: Write the failing tests** in `tests/server/test_frozen_index.py`, reusing `FakeRag`, `World`, `_two_files`, `_indexed`, `_rows` and `_states` from `tests.server.test_handlers`. Set `_SILENT_SECONDS` to 0.3, `_ASK_AGAIN_SECONDS` to 0.02 and `_LAST_CHANCE_SECONDS` to 0.2, and put `asyncio.wait_for(..., 10)` around each run. A `FreezingRag(FakeRag)` freezes in one named call: that call sets `frozen`, waits until `stop_now` has run and raises `RagCrashed("SIGKILL")`. Until then `silent()` is True. It counts stops. A file whose outcome it gave is in its `held`, as in `FakeRag`.
  - `test_a_cancel_ends_a_run_frozen_in_a_file`: freezes in the stream after the first file's outcome. `stopped_on_cancel` is True, one stop, the first file's row is `indexed` and in the result, the second has no status. A later run with a sound `FakeRag` whose `held` is a copy of the first one's, so that it holds the first file, sends only the second. With an empty `held` the source would count as lost and both would be sent.
  - `test_a_cancel_before_the_first_file_ends_the_run`, for `indexed` and `prepare`: `stopped_on_cancel`, no files in the result, one stop, no index request.
  - `test_a_request_that_runs_out_of_its_own_time_ends_the_run`: `indexed` waits for the cancel, then raises `RagTimedOut`; the limit is 30. With `silent()` True: `stopped_on_cancel`, one stop, and at least three health questions before it. With `silent()` False and the timeout only after the first answer: `stopped_on_cancel` and no stop.
  - `test_an_answer_after_a_timeout_stops_nothing`: the limit is 30. `silent()` is True for the first question after the cancel, `indexed` raises `RagTimedOut` right after that question, and every later question gets False. `stopped_on_cancel` and no stop.
  - `test_a_cancel_without_a_request_ends_a_frozen_rag`, for each exit before the first file, with a RAG whose `silent()` is True from the cancel until `stop_now` has run, and whose `stop_now` takes 0.1 s. `copy`: the cancel comes at the second copied file, as in `test_a_cancel_during_the_mirror_keeps_the_previous_copy` of `tests/server/test_scan.py`, whose `Copied` and `_on_second_copy` can be reused with this RAG as its world's. `scan`: `indexed` sets the cancel and returns, for an index the course doesn't record yet. `before the fetch`: the same for an index the course records, with a file added to the folder after the index was recorded, as in `test_a_cancel_during_the_scan_of_a_recorded_second_index_records_it` of `tests/server/test_scan.py`. Without that file there is nothing to send, and the run skips this exit and ends as finished. `after the fetch`: `prepare` sets the cancel and returns, also with a file to send. Each: `stopped_on_cancel`, one stop, the run returns only after that stop is over, and no index request. `prepare` is called only in the last. Index requests and `prepare` calls are counted from the cancelled run only, because recording the index makes both too.
  - `test_a_cancel_without_a_request_does_not_wait_for_a_healthy_rag`: the same four exits, set up and counted the same way, with `silent()` False and the limit at 30. Each ends within 2 s without a stop.
  - `test_a_timeout_without_a_cancel_still_fails_the_run`: raises `RagTimedOut`, no stop.
  - `test_a_rag_that_answers_is_never_stopped`: `silent()` is False, and the stream stays on one file for three times the limit after the cancel. No stop, and the run ends by its own done line.
  - `test_one_missed_answer_stops_nothing`: `silent()` is True once, then False. The same expectations.
  - `test_a_healthy_fetch_ends_at_once_on_a_cancel`: `prepare` waits forever, `silent()` is False, the limit is 30. The run ends within 2 s, without a stop.
  - `test_a_frozen_cleanup_ends_the_job_as_finished`: freezes in `prune_cache`. `stopped_on_cancel` is False, `cache_warnings == ["prune_failed"]`, every file is `indexed`, one stop.
  - `test_a_recheck_that_runs_out_of_time_stops_a_silent_rag`: the evidence double gets the run's cancel event, waits for it and raises `RagTimedOut` while `silent()` is True; the limit is 30. Finished, no warning, one stop.
  - `test_a_recheck_that_runs_out_of_time_leaves_a_rag_that_answers`: the same with `silent()` False. Finished, no warning, no stop.
  - `test_a_rag_that_crashes_after_a_cancel_still_fails_the_run`: the stream raises `RagCrashed("SIGKILL")` after the cancel, without a stop. `RagCrashed` is raised.
  - `test_the_run_ends_only_after_the_stop`: `stop_now` fails the stream first and returns 0.1 s later. The run returns only after that.
  - `test_nothing_is_asked_without_a_cancel`: a normal run with a cancel event that is never set calls `silent` zero times.

  In `tests/server/test_citation_lookup.py`, with files a and b and RAG raising `RagTimedOut` for both:
  - `test_after_a_cancel_the_first_timeout_ends_the_recheck`: with the cancel event set, only a is asked and `RagTimedOut` is raised. With the event set during a's lookup, the same.
  - `test_without_a_cancel_every_file_is_asked_after_a_timeout`, for no event and for one that isn't set: both files are asked, two warnings are logged by type, and nothing is raised.
- [ ] **Step 3: See them fail.** Run `uv run --locked pytest tests/server/test_frozen_index.py tests/server/test_citation_lookup.py -q`.
- [ ] **Step 4: Write it.** The ports get the docstrings of `HttpRag.silent` and `Passages.stop_now`. `EvidenceRevalidator.revalidate` adds to its docstring: "Once `cancel` is set, the first lookup that runs out of time ends it and is raised." Comments of the three constants: "A cancelled run stops a RAG that has answered nothing for this long.", "How often a cancelled run asks RAG's health route." and "What a silent RAG still gets once a cancelled run's request ran out of its own time: one missed answer never stops it."

```python
class _SilenceWatch:
    """From the cancel on, stops a RAG that answers nothing, for as long as the run lasts."""

    def __init__(self, rag: RagIndexer, cancel: asyncio.Event | None) -> None:
        self._rag = rag
        self._cancel = cancel
        self._task: asyncio.Task[None] | None = None
        self._stop: asyncio.Task[bool] | None = None
        # Since the cancel, RAG has answered or was stopped, or holds nothing up.
        self._settled = asyncio.Event()

    async def __aenter__(self) -> "_SilenceWatch":
        if self._cancel is not None:
            self._task = asyncio.create_task(self._watch(self._cancel))
        return self

    async def __aexit__(self, kind: type[BaseException] | None, *_: object) -> None:
        # A stopping Core waits for the stop itself, not this run.
        if self._stop is not None and kind is not asyncio.CancelledError:
            await asyncio.wait([self._stop])
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])

    async def _watch(self, cancel: asyncio.Event) -> None:
        await cancel.wait()
        loop = asyncio.get_running_loop()
        heard = loop.time()
        while True:
            if not await self._rag.silent():
                heard = loop.time()
                self._settled.set()
            elif loop.time() - heard >= _SILENT_SECONDS:
                await self._stop_rag()
                heard = loop.time()
            await asyncio.sleep(_ASK_AGAIN_SECONDS)

    async def _stop_rag(self) -> None:
        if self._stop is None or self._stop.done():
            self._stop = asyncio.ensure_future(self._rag.stop_now())
        await asyncio.wait([self._stop])
        self._settled.set()

    async def settle(self) -> None:
        """After a cancel, wait until RAG has answered or was stopped. Starts nothing."""
        if self._cancel is not None and self._cancel.is_set():
            await self._settled.wait()

    async def ended(self, error: Exception) -> bool:
        """Whether `error` ended a request because the run was cancelled: RAG was stopped for it,
        or the request ran out of its own time. RAG is then stopped too, unless it has answered
        since the cancel or does so within a last few questions."""
        if self._stop is not None and await asyncio.shield(self._stop):
            return True
        if self._cancel is None or not self._cancel.is_set() or not isinstance(error, RagTimedOut):
            return False
        with suppress(TimeoutError):  # from contextlib
            async with asyncio.timeout(_LAST_CHANCE_SECONDS):
                await self._settled.wait()
        if not self._settled.is_set():
            await self._stop_rag()
        return True
```

  - `SourceIndexer.run` keeps its signature and docstring, opens the watch, awaits `self._run(..., watch)`, and when that run has `stopped_on_cancel`, awaits `watch.settle()` inside the watch before it returns it. That one wait covers every exit before the first file. Without a cancel `settle` returns at once, because RAG can also report a stop nobody here asked for. The present body becomes `_run`. Its docstring says that it is `run` under the watch.
  - Around `self._rag.indexed`: on `(RagFailed, RagUnavailable)`, when `await watch.ended(exc)`, return an `IndexRun` with no files and `stopped_on_cancel=True`, as the other early exits do; otherwise raise.
  - Around `_prepare` and `_index` in the `if sent:` block: on the same two, when `await watch.ended(exc)`, `stopped = True`; otherwise raise. What was committed stays in `outcomes`, and `unavailable_sources` is reported as today.
  - `_prepare` stays as it is: a cancel still ends its own wait at once, and `run` then waits in `settle`.
  - The `except` of `prune_cache` and the one of `revalidate` call `await watch.ended(exc)` and ignore the answer: the first then waits for the stop's end, and the second stops a silent RAG for a timeout. `run` passes its `cancel` to `revalidate`.
  - `CitationLookup.revalidate` takes `cancel: asyncio.Event | None = None`. In its `except RagFailed`, after the warning, it raises again when the error is a `RagTimedOut` and `cancel` is set. Nothing else changes. Say so in its docstring.
- [ ] **Step 5: See them pass:** `uv run --locked pytest tests/server/test_frozen_index.py tests/server/test_citation_lookup.py tests/server/test_handlers.py tests/server/test_scan.py tests/server/test_drives.py tests/security/test_linked_folders.py -q`. Then the checks.
- [ ] **Step 6: Commit** as `fix(index): end a cancelled index job when RAG freezes (#182)`.

### Task 5: Prove it on a real suspended RAG

**Files:**
- Create: `tests/integration/test_frozen_rag.py`

**Interfaces:**
- Consumes: the constants `_CANCELLED_SECONDS` (`S/modules/sharing/application.py`), `_SILENT_SECONDS`, `_ASK_AGAIN_SECONDS` and `_LAST_CHANCE_SECONDS` (`S/modules/indexing/application.py`) and `_STOP_TIMEOUT` (`S/infra/supervisor.py`).

- [ ] **Step 1: Write the fixture.** Mark the module `slow` and skip it where `signal.SIGSTOP` is missing. Core runs in the test's process, as in `tests/conftest.py`'s `core`, but with the real `rag_supervisor(settings)`: `GROUNDLY_RAG_EMBEDDER=hash` and `GROUNDLY_RAG_EXTRACTOR=<tests/rag/stub_worker.py>` in the environment, a home under `tmp_path`, and `no_agents()`. Await the supervisor's `shutdown()` in a `finally`. Set the import limit to 1 s, the silence limit to 2 s, the pause between questions to 0.1 s, the last chance to 1 s and `_STOP_TIMEOUT` to 0.5 s. A helper `freeze()` sends `SIGSTOP` to `supervisor.state.pid` and returns the PID. Every test's teardown sends `SIGCONT` to it if it still exists.
- [ ] **Step 2: Write a bundle with a long build.** Patch `TEXTS` in `tests.server.bundles` to its three texts and 3,000 generated ones, and `PAGES` to their number, then call `sound_bundle`. The build is under way once `home/staging/op-*/passages.db` exists: poll for it every 5 ms. Fail the test, naming the cause, if the job ends first.
- [ ] **Step 3: Write the tests.** A `wait_job` for a job that should be cancelled gets a timeout of 30 s, and one for a job that should succeed 120 s. Before a test freezes RAG at a job's first request, start RAG with `GET /api/subjects/<course>/search` or an earlier index job: without that there is no PID. Where a timeout of 60 becomes 1, the wrapper freezes RAG, cancels the job over HTTP and only then sends the request, so that the cancel always comes before the timeout.
  - `test_a_cancel_ends_an_import_whose_build_is_frozen`: index a course `demo` first. Import the long bundle as `apd`, freeze RAG during the build, and cancel. Wrap `application._remove` so that it notes whether the frozen PID still exists. The job is `cancelled` with no error, within the limit, the stop and 5 s of leeway; the PID was gone when staging was deleted; nothing is left of `transfers/import-*`; `subjects/apd` doesn't exist; and the hits of `demo` are as before. The same bundle then imports as `apd` with success, under another PID, and no folder of the killed build is left under `staging/`.
  - `test_a_healthy_build_that_is_cancelled_keeps_its_process`: the import limit at 30 s. Cancel during the long build. `cancelled`, the same PID, no staging left.
  - `test_a_cancel_ends_an_import_whose_lookup_is_frozen`, for the limit and for the request's own time: wrap `HttpRag.find_citations` to freeze RAG before the request. For the second case set the import limit to 30 s and wrap `HttpRag._request` so that a timeout of 60 becomes 1. `cancelled` with no error, the PID gone before staging was deleted, nothing placed.
  - `test_a_cancel_ends_an_index_job_and_the_next_one_finishes_it`: a course of four files `slowpages-<n>.txt`. Freeze after the first committed file, and cancel. `cancelled` with no error, and the PID is gone. The first file is found by a search, and the course lists the other files as waiting. A new index job succeeds under another PID, reads only the files that were not committed, and then all four are found.
  - `test_a_cancel_before_the_first_file_ends_the_job`, for a freeze in `indexed` under the silence limit, in `indexed` under its own time (60 becomes 1, the silence limit 30 s), in `prepare`, and right after `indexed` has answered, with the cancel sent before the scan goes on, so that no request is running: `cancelled` with no error, no item recorded, the PID gone.
  - `test_a_cancel_in_a_frozen_cleanup_ends_the_job_as_finished`: freeze before `prune_cache`, and cancel. `succeeded` with the `prune_failed` warning, every file indexed, the PID gone.
  - `test_a_search_fails_by_name_and_the_next_one_works`: a search waits on the frozen RAG while an index job is cancelled. The search fails with "stopped unexpectedly (SIGKILL)". `/api/status` then shows RAG as `stopped`, `failed` and "did not stop in time". The next search succeeds. Use the course of four files, and keep the last use before the status request that search, so that no new start clears the cause.
  - `test_core_that_stops_during_the_stop_leaves_no_rag`: `_STOP_TIMEOUT` at 3 s. Cancel a frozen import. Once the supervisor's state is `stopped` and the PID still exists, end the app's lifespan and await the supervisor's `shutdown()`, in the order of `groundly_server/__main__.py`. The PID is gone.
- [ ] **Step 4: Show that they catch the fault.** With `_CANCELLED_SECONDS` and `_SILENT_SECONDS` set to 3600 in the fixture for one run, see the first test of each job fail at `wait_job`. Set them back.
- [ ] **Step 5: Run** `uv run --locked pytest tests/integration/test_frozen_rag.py -q` three times, then `uv run --locked pytest tests/integration/test_import_http.py tests/integration/test_jobs_http.py tests/integration/test_core_process.py tests/architecture/test_ci_table.py -q` once. If `test_ci_table.py` names a missing path, extend `tooling/ci_jobs.py` as it says. Then the checks. Look for processes of these tests that are left, by their `GROUNDLY_HOME`: there are none.
- [ ] **Step 6: Commit** as `test: end cancelled jobs on a suspended RAG (#182)`.

### Task 6: Check it for real

**Files:** none. The results go into the PR. A fault found here is fixed in its task's files, test first, in a commit of its own.

- [ ] **Step 1: Set up.** A new temporary folder holds the home and a course of six files `slowpages-<n>.txt`. Pick a free port. Put `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port> GROUNDLY_RAG_EMBEDDER=hash GROUNDLY_RAG_EXTRACTOR=<repo>/tests/rag/stub_worker.py` in front of every `uv run --locked groundly` command itself. Run `start`, then `status`: it must show your port. If it doesn't, run no further `groundly` command and report it. Find RAG only as a child of the PID in `<home>`'s `start.json` whose command line holds `groundly_rag`.
- [ ] **Step 2: Index, with the real limits.** Start `groundly index demo <course>` in the background. After the first file is done, suspend RAG with `kill -STOP`, cancel with `groundly jobs cancel <id>`, and time it. Expected: `cancelled` after 30 to 40 s, the process gone, and `groundly status` shows "did not stop in time". Index again: it succeeds and reads only the rest.
- [ ] **Step 3: A healthy cancel.** Edit all six files, index again and cancel during the second file. Expected: it ends after that file, and RAG keeps its PID.
- [ ] **Step 4: Import, with the real limits.** Finish the index, export `demo` to the temporary folder, suspend the running RAG, start `groundly import <file> --as copy -y` in the background and cancel it once `<home>/transfers/import-*` exists and the job works on the build. Expected: `cancelled` after 30 to 40 s, no `import-*` left, no course `copy`. A job that ends sooner was cancelled before its build and proves nothing: repeat it. The same import then succeeds.
- [ ] **Step 5: Stop during the stop.** Run a search so that RAG runs, suspend it, import as `copy2`, cancel, wait until `groundly status` shows RAG as stopped while its process still exists, and run `groundly stop` at once. Expected: Groundly stops, and no process with this `GROUNDLY_HOME` is left.
- [ ] **Step 6: Clean up.** If Core still runs, check `groundly status` for your port and stop it. Send `SIGKILL` only to processes with this `GROUNDLY_HOME`. Delete the temporary folder.
- [ ] **Step 7: Compare the words.** Read what the spec's commits say in `.claude/rules/architecture.md`, `docs/v2/architecture-map.md` and the architecture spec against what was built. Edit none of them: report a difference to the coordinator.
- [ ] **Step 8: Report** the measured times and each result for the PR.
