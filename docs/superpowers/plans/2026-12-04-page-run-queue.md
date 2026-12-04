# Page Run Queue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A page run click while another run works joins a FIFO queue instead of being refused; the page works the queue one run at a time and shows what waits and how each run ended.

**Architecture:** `Runner` (`groundly/web/runs.py`) gains a queue of waiting items, each holding a `prepare()` callable that re-runs the route's checks and builds the prompt, plus a bounded list of recent outcomes. The start route hands `Runner.submit` that callable; the runner calls it at click and again when the item reaches the front. The SSE stream stays open while the queue is non-empty and announces queue changes; the page follows each run in turn.

**Tech Stack:** Python 3.11, FastAPI + Pydantic v2, pytest; Svelte 5 + TypeScript, Vite+ (`vp`), vitest, pnpm.

**Spec:** `docs/superpowers/specs/2026-12-04-page-run-queue-design.md`

## Global Constraints

- One agent process at a time, always: the next item starts only after the previous process has exited (`_live_locked` is false).
- `QUEUE_MAX = 10` waiting items; the 11th click → `409 queue_full`.
- Duplicate `(kind, subject, topic_id)` among runs with status `running` or `queued` → `409 already_queued`. A settled run whose process is still exiting is not a duplicate.
- `RECENT_MAX = 10` settled outcomes kept, newest first, with `thought` = `""` and `steps` = `[]`.
- The prompt is still built only by `runs.build_prompt(kind, subject, topic_id, big)` — ids only. Isolation, per-flow tools, `RUN_TIMEOUT_S`, the Codex gate: unchanged.
- First click with nothing working keeps today's synchronous errors (`no_host`, `host_start_failed`, the check errors) and records nothing.
- Queue and recent outcomes live in memory only. Page shutdown drops the queue, then stops the working run; nothing more spawns.
- Write routes keep `_require_page_json` (page `Origin` + JSON body) and strict Pydantic models.
- Comments state intent and invariants; no history. Never commit on `main`.

## Review Focus

1. **Two clicks racing for an empty runner** (double-click, page + phone): exactly one spawns, the other queues — never two processes. Test in Task 1 (`test_concurrent_submits_spawn_one_process`).
2. **A run whose process lingers after its result** (Claude's normal exit lag): the next item waits for the exit, it does not start beside it. Test in Task 1 (`test_the_next_item_waits_for_the_last_process_to_exit`).
3. **Every waiting item fails its re-check** (student mapped all courses from chat): the queue drains to empty without spawning and the stream closes. Test in Task 1 (`test_a_queue_of_items_that_all_fail_their_recheck_drains_without_spawning`).
4. **Remove racing the start of that same item**: removing an item that has just started returns `404 unknown_run` and leaves the run alone. Test in Task 2 (`test_removing_a_started_item_is_404`).
5. **A page with no stream open while a phone enqueues**: it learns of the queue on its next `attach()` (focus/visibility), as it does today for runs started elsewhere. Test in Task 3 (`attach shows a queue started elsewhere`).

---

### Task 1: The runner queues, re-checks at the front, and keeps recent outcomes

**Files:**
- Modify: `groundly/web/runs.py` (`Runner`: `start` → `submit`, new `remove`, `queue_view`, `recent_view`, `_advance`; `_settle_locked` records recent; `subscribe` / settle keep subscribers while the queue is non-empty; `shutdown` drops the queue)
- Modify: `groundly/web/schemas.py` (`RunSnapshot.status` adds `"queued"`)
- Test: `tests/web/test_runs.py`

**Interfaces:**
- Produces:
  - `QUEUE_MAX = 10`, `RECENT_MAX = 10` in `runs.py`.
  - `Runner.submit(kind: str, subject: str, topic_id: int | None, prepare: Callable[[], str], *, selection: RunSelection = _DEFAULT_SELECTION) -> dict` — calls `resolve_provider(selection)` and `prepare()` outside the lock (either may raise `RunError`, so a click with no agent is refused even when it would queue); then, under the lock: nothing live and queue empty → spawn now and return the `running` snapshot (spawn errors raise `RunError` as today, nothing recorded); else duplicate → `RunError("already_queued", …, 409)`; queue full → `RunError("queue_full", …, 409)`; else append and return the `queued` snapshot. The id comes from `_next_id` at click and is kept when the item starts.
  - `Runner.remove(run_id: int) -> bool` — True if a waiting item was removed.
  - `Runner.queue_view() -> list[dict]` (waiting snapshots in order), `Runner.recent_view() -> list[dict]` (newest first).
  - SSE event `queue` with data `{"queue": [...], "recent": [...]}`, published on every add, remove, start and pre-spawn failure. When a queued item starts, a `snapshot` event carries its `running` snapshot. The `None` sentinel is published only when a run settles with the queue empty, or on shutdown.
  - `subscribe()` registers a queue when a run is running **or** the queue is non-empty.
- Consumes: existing `RunError`, `resolve_provider`, `_spawn` logic now inside `start`.

- [ ] **Step 1: Update the helper and write the failing tests**

`_start(runner, kind="write")` becomes `runner.submit(kind, "PDSS", 7, lambda: "the prompt")`. Replace `test_a_second_start_while_running_raises_run_in_progress` and `test_a_start_is_refused_while_the_last_claude_is_still_exiting` with:

```python
def test_a_click_while_working_queues_and_starts_after_the_run_ends(fake_claude):
    # script: FAKE_INIT, "SLEEP"; record_pids
    first = _start(runner)                      # running
    second = runner.submit("grade", "PDSS", None, lambda: "grade prompt")
    assert second["status"] == "queued" and second["id"] == first["id"] + 1
    assert [q["id"] for q in runner.queue_view()] == [second["id"]]
    runner.stop()
    started = _wait_until(runner.view, lambda r: r["id"] == second["id"] and r["status"] == "running")
    assert runner.queue_view() == []
    assert [c["argv"][c["argv"].index("-p") + 1] for c in fake_claude.calls()] == ["the prompt", "grade prompt"]
    assert runner.recent_view()[0]["id"] == first["id"] and runner.recent_view()[0]["status"] == "stopped"
    assert runner.recent_view()[0]["steps"] == [] and runner.recent_view()[0]["thought"] == ""

def test_the_queue_drains_in_click_order_through_failure_timeout_and_stop(...)  # 3 items; prompts start in order
def test_duplicates_are_refused_but_a_retry_after_settling_queues(fake_claude)
    # same ("write","PDSS",7) while running → RunError already_queued 409; same while queued → 409;
    # script FAKE_INIT, success(), "SLEEP" (lingers): after it settles, the same submit → "queued", not refused
def test_the_eleventh_waiting_item_is_refused_queue_full(fake_claude)   # distinct topic ids 1..11
def test_the_next_item_waits_for_the_last_process_to_exit(fake_claude)
    # script FAKE_INIT, success(), "SLEEP": first settles "done" but lingers; queued item stays "queued"
    # and len(fake_claude.calls()) == 1 until the first pid is gone (runner.stop() / kill), then it starts
def test_an_item_that_fails_its_recheck_goes_to_recent_and_the_next_starts(fake_claude)
    # prepare for item 2 raises RunError("map_already_exists", "this subject already has a map", 409) on its 2nd call
    # → recent_view()[0] == failed with error {"reason": "map_already_exists", ...}; item 3 runs; calls() has 2 entries
def test_a_queue_of_items_that_all_fail_their_recheck_drains_without_spawning(fake_claude)
def test_a_vanished_agent_fails_the_queued_item_into_recent(fake_claude, monkeypatch)
    # after queueing, shutil.which → None: item ends failed "no_host" in recent, not in view()
def test_prepare_is_called_at_click_and_again_at_start(fake_claude)   # counter == 2 for a queued item, 1 for an immediate one
def test_first_click_errors_stay_synchronous_and_record_nothing(monkeypatch)
    # no claude → RunError no_host 503; recent_view() == [] and view() is None
def test_remove_takes_a_waiting_item_off_and_nothing_else(fake_claude)
    # remove(queued id) is True and it never spawns; remove(running id) and remove(999) are False
def test_concurrent_submits_spawn_one_process(fake_claude)
    # 8 threads submit distinct topics at once on an idle runner → exactly 1 "running", 7 "queued", 1 call
def test_shutdown_drops_the_queue_and_spawns_nothing_more(fake_claude)
def test_recent_keeps_the_last_ten_newest_first(fake_claude)
```

In the async section, add:

```python
async def test_the_stream_stays_open_across_the_queue_and_announces_changes(fake_claude)
    # subscribe while run 1 works and run 2 waits; stop run 1 → frames include "done" (run 1),
    # a "queue" event whose queue is [], a "snapshot" of run 2 running, and no None sentinel yet;
    # stop run 2 with the queue empty → "done" then the sentinel
async def test_subscribe_with_only_a_queue_registers(fake_claude)  # run settled-but-lingering + 1 waiting → queue is not None
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/web/test_runs.py -q`
Expected: the new tests FAIL (`AttributeError: 'Runner' object has no attribute 'submit'`).

- [ ] **Step 3: Implement the queue in `Runner`**

Keep waiting items as dicts holding their `queued` snapshot plus `prepare` and `selection`, in a `collections.deque`; recent outcomes in `deque(maxlen=RECENT_MAX)` appended (as a trimmed snapshot) in `_settle_locked` and on pre-spawn failure. Move today's spawn body out of `start` into `_spawn_locked(run_id, kind, subject, topic_id, prompt, provider) -> dict` (caller holds the lock; `provider` is the resolved one — `resolve_provider` can start a login shell, so it never runs under the lock). `_advance()` runs at the very end of `_read` (after the process is reaped and `_kill`) and loops: pop the front under the lock (stop if `_closed` or still live), call `resolve_provider(item selection)` and `prepare()` outside the lock, then spawn under the lock (re-checking `_closed`); a `RunError` from either step records a failed snapshot to recent, publishes `queue`, and continues. `shutdown()` sets `_closed`, clears the queue, then stops. Under `_settle_locked`, publish the sentinel and clear subscribers only when the queue is empty.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/web/test_runs.py tests/web/test_codex_run.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add groundly/web/runs.py groundly/web/schemas.py tests/web/test_runs.py
git commit -m "feat(web): page runs queue behind the working run"
```

---

### Task 2: The routes queue, re-check through the runner, and expose the queue

**Files:**
- Modify: `groundly/web/app.py` (start route → `runner.submit` with a `prepare` closure; `GET /api/runs` adds `queue`, `recent`; new `POST /api/runs/queue/remove`; the stream passes `queue` events through)
- Modify: `groundly/web/schemas.py` (`RunsInfoResponse.queue: list[RunSnapshot]`, `.recent: list[RunSnapshot]`; `RemoveQueuedRequest {id: SqliteId}` strict, `extra="forbid"`; `RemoveQueuedResponse {queue: list[RunSnapshot]}`)
- Modify: `web/openapi.json`, `web/src/lib/api/schema.d.ts` (regenerated)
- Test: `tests/web/test_app.py`

**Interfaces:**
- Consumes: `Runner.submit`, `Runner.remove`, `Runner.queue_view`, `Runner.recent_view` (Task 1).
- Produces:
  - `_run_prepare(subject: str, kind: str, topic_id: int | None) -> Callable[[], str]` in `app.py`: the returned callable opens the subject's stores, runs today's checks (`unknown_subject` 404, `unknown_topic`, `nothing_to_write`, `map_already_exists` 409, `nothing_to_map`, `nothing_to_grade`), computes `big`, and returns `runs.build_prompt(...)`; every failure raises `runs.RunError(reason, detail, status)` with the same reason/detail/status the route returns today (store busy → `busy` 503, other store errors → `store_error` 500).
  - `POST /api/subjects/{subject}/runs` → 202 `RunSnapshot` (`running` or `queued`); refusals as today plus `already_queued` / `queue_full` 409; `run_in_progress` no longer exists.
  - `GET /api/runs` → `{available, providers, reason, target, run, queue, recent}`.
  - `POST /api/runs/queue/remove` `{"id": int}` → 200 `{"queue": [...]}`, or 404 `unknown_run` "that run is not waiting"; operation id `removeQueuedRun`.

- [ ] **Step 1: Write the failing tests** (replace `test_a_second_start_while_running_is_409`)

```python
def test_a_second_start_while_running_is_queued(client, seeded, fake_claude)
    # 202, status "queued"; GET /api/runs → queue == [that snapshot], recent == []
def test_a_duplicate_click_is_409_already_queued(client, seeded, fake_claude)
def test_a_queued_map_whose_subject_got_mapped_fails_into_recent(client, seeded, fake_claude)
    # queue a map on an unmapped seeded subject, store a tree directly, stop the working run →
    # recent[0] == failed {"reason": "map_already_exists"} and only one fake_claude call
def test_remove_route_needs_the_page_origin_and_a_json_body(client, seeded, fake_claude)  # 403 / 415 / 400 on {"id": "1"}
def test_removing_a_started_item_is_404(client, seeded, fake_claude)  # 404 unknown_run, run still running
def test_remove_route_returns_the_remaining_queue(client, seeded, fake_claude)
def test_runs_stream_follows_the_next_queued_run(client, seeded, fake_claude)
    # stream body contains "event: queue" and a "snapshot" whose id is the queued run's
```

Update `test_runs_reports_availability_and_no_run` to assert `queue == [] and recent == []`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/web/test_app.py -q -k "queue or queued or remove or availability"`
Expected: FAIL.

- [ ] **Step 3: Implement the routes and schemas**

The start route validates the body as today, builds `prepare = _run_prepare(subject, payload.kind, payload.topic_id)`, and calls `runner.submit(..., prepare, selection=payload.selection)` in the threadpool, mapping `RunError` to `_error(e.reason, e.detail, e.status)`. Delete the inline checks the closure now owns.

- [ ] **Step 4: Regenerate the API schema**

Run: `uv run python -m groundly.web.openapi && (cd web && pnpm run gen:api)`
Then: `uv run python -m groundly.web.openapi --check` → exit 0.

- [ ] **Step 5: Run the backend suite**

Run: `uv run pytest -q && uv run lint-imports && uv run pyrefly check`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add groundly/web/app.py groundly/web/schemas.py web/openapi.json web/src/lib/api/schema.d.ts tests/web/test_app.py
git commit -m "feat(web): run routes queue, re-check at start, and list waiting and recent runs"
```

---

### Task 3: The page queues clicks, shows waiting runs, and follows the queue

**Files:**
- Modify: `web/src/lib/run.svelte.ts` (state `queue`, `recent`; `working` = a run is `running`; `start` no longer short-circuits on busy; `remove(id)`; stream `queue` event; a `snapshot` of a new running id switches `watched` to it)
- Modify: `web/src/lib/components/RunAction.svelte` (button live while working; disabled with "Working…" / "Waiting · Nth" when its own chore is running/queued)
- Modify: `web/src/lib/components/RunStrip.svelte` ("N waiting" disclosure listing kind, subject (topic for writes), agent label, and a Remove button each)
- Modify: `web/src/lib/views/SubjectsView.svelte` ("Waiting" for subjects with a queued map; the reason of a subject's latest failed map in `recent`, unless that reason is `map_already_exists`)
- Modify: `groundly/web/static/page.js`, `groundly/web/static/page.css` (rebuilt)
- Test: `web/src/lib/__tests__/run.test.ts`

**Interfaces:**
- Consumes: `GET /api/runs` `queue`/`recent`, `POST /api/runs/queue/remove`, SSE `queue` event (Tasks 1–2).
- Produces on the run store: `queue: RunSnapshot[]`, `recent: RunSnapshot[]`, `working: boolean`, `chorePosition(kind, subject, topicId): "running" | number | null` (1-based queue position), `remove(id: number): Promise<void>`. `busy` is removed; its callers use `chorePosition`/`working`.

- [ ] **Step 1: Write the failing tests** in `run.test.ts`

```ts
it("a start while working returns the queued snapshot and keeps watching the working run")
it("a queue event replaces queue and recent")
it("a snapshot of a new running id after done switches watched to it and keeps the stream open")
it("chorePosition reports running, the 1-based queue position, or null")
it("remove posts the id and applies the returned queue")
it("attach shows a queue started elsewhere")   // GET /api/runs with queue only → queue set, no stream error message
```

- [ ] **Step 2: Run to verify failure**

Run: `cd web && pnpm exec vp test run src/lib/__tests__/run.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement the store and components**

Strings are inserted as text only (no `{@html}`); subject and topic titles are layer 3. The strip's Remove buttons are `<Button size="sm" variant="outline">` with `aria-label="Remove <kind words> · <subject> from the queue"`.

- [ ] **Step 4: Check, test, build**

Run: `cd web && pnpm run check && pnpm run test && pnpm run build`
Expected: all pass; `groundly/web/static/page.{js,css}` updated.

- [ ] **Step 5: Look at it**

Start `groundly serve` against a scratch `GROUNDLY_HOME` with three unmapped subjects and a fake or real agent; click **Create topic map** on all three; confirm "Waiting" on two, the strip's "2 waiting" list, Remove on one, and that the page follows the second run without a reload.

- [ ] **Step 6: Commit**

```bash
git add web/src groundly/web/static/page.js groundly/web/static/page.css
git commit -m "feat(web): page run buttons queue and the strip lists waiting runs"
```

---

### Task 4: Record the decision

**Files:**
- Modify via `/decision`: `docs/groundly-spec.md` (decision 46 amendment + register entry), `docs/infrastructure/security.md` (page-runs guard), `docs/architecture/overview.md` (page-run row), `docs/guides/mcp-hosts.md` ("One run at a time" line), `docs/infrastructure/cost-model.md` if its wording names one run, `.claude/rules/architecture.md` only if a line there contradicts the queue.

- [ ] **Step 1: Run `/decision`** with: "Page runs queue (amends 46): one run working at a time, up to 10 waiting in click order, no duplicate (kind, subject, topic), checks at click and again at start, recent outcomes and queue in memory only. Decision 46's rejected list keeps 'a whole-course button' and drops 'queue'. Parallel runs (capped) considered and deferred: under `serve` each map's stdio server loads its own bge-m3 + reranker. Spec: docs/superpowers/specs/2026-12-04-page-run-queue-design.md."

- [ ] **Step 2: Verify no doc still says the old rule**

Run: `grep -rn "run_in_progress\|One run at a time\|one run at a time" docs groundly web/src .claude/rules`
Expected: no hits that describe current behaviour (historical plans under `docs/superpowers/plans/` may keep theirs).

- [ ] **Step 3: Commit**

```bash
git add docs .claude/rules
git commit -m "docs: page runs queue (decision 46 amended)"
```
