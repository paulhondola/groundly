# Page run queue

Amends decision 46 (and 55, 57); to be recorded with `/decision`. Status: approved by Paul, 2026-12-04.

## Intent

Batch course setup: a student indexes several courses, then wants every one mapped without babysitting each run. Today the page holds one run at a time across every kind and provider (`Runner` in `groundly/web/runs.py`); a second click gets `409 run_in_progress` and every run button greys out while anything works. With a queue, the student clicks **Create topic map** on each unmapped subject and walks away; the page works through them one after another. Paul chose that every kind queues — **Write questions** and **Grade now** join the same line — rather than maps only.

Measured cost of waiting: a Codex map took 132 s on `passc` (2026-12-04 smoke run), so five courses take about ten minutes end to end.

## Goals, non-goals, anti-goals

- **Goal:** any run button stays live while a run works; a click either starts the run (nothing working) or adds it to the queue. The page works the queue in click order without the student returning.
- **Goal:** the student can see what is working, what waits, and how each finished run ended, and can take a waiting item off the queue.
- **Non-goal:** two agent processes at once (approach B below); a "map all" button; priorities or reordering; a queue that survives a page-server restart.
- **Anti-goal:** a queued item that starts without passing the same checks a click passes today (map already exists, nothing to map/write/grade, unknown topic). Conditions can change while it waits — the student may map a course from chat — so the checks run again when it reaches the front.
- **Anti-goal:** a queue a page request can grow without bound, or that piles up duplicates of the same chore on the student's plan.
- **Anti-goal:** anything about the run itself changing — prompt (ids only), isolation, per-flow tools, timeout, Codex gate. The queue only decides *when* a run starts.

## Approaches considered

- **A. FIFO queue, one run working at a time (chosen, Paul).** Keeps the one-process guard, memory (one stdio `groundly mcp` with bge-m3 + reranker under `serve`), the single-run stop/stream model and both agent drivers untouched.
- **B. Parallel map runs, capped at 2–3.** About 2× faster for batch setup, but under `serve` each map's stdio server loads its own bge-m3 and reranker (N copies in RAM on a student laptop), and the runner, stop, stream and page all become multi-run. Roughly 3× the change. Can be built later on top of A by letting the queue run N at a time.
- **Dropped: one agent session mapping several subjects.** The private map session is scoped to one subject on purpose, and the first-map check is per subject; widening it weakens isolation for no gain.

Scope of what queues (Paul): every kind, one shared line. Considered and not chosen: maps only (write/grade greyed while the queue works), and maps queue with write/grade jumping ahead between maps.

## Design

### Queue rules

- **One line, FIFO, one working.** A click while a run works (or its process has not yet exited — today's `_live_locked` rule) appends an item. When the working run's process has exited, the front item starts. Failure, timeout or Stop of one run does not halt the queue.
- **Cap: 10 waiting.** An 11th click is refused, `409 queue_full`. This plus the one-working rule replaces "one run at a time" as the guard against page requests spending the student's plan.
- **No duplicates.** A click matching a run with status `running` or `queued` on `(kind, subject, topic_id)` is refused, `409 already_queued`. A map or grade is per subject; a write is per topic. A run that has settled but whose process is still exiting does not count: retrying straight after a failure queues, and starts once that process is gone. (Builder check; Claude's call.)
- **Checks at click and at start.** The route's existing checks (`map_already_exists`, `nothing_to_map`, `nothing_to_write`, `nothing_to_grade`, unknown subject/topic, provider available) run on click, so a doomed click is refused straight away. They run again when the item reaches the front; an item that no longer passes settles as `failed` with that same reason and detail, without spawning anything, and the queue moves on. The prompt (including the write run's "big topic" flag) is built at start, from the tree as it is then.
- **Selection captured at click.** Provider, model and effort are stored with the item; the provider is resolved again at start (a vanished binary fails that item with today's `no_host` / `host_start_failed`).
- **Ids.** A waiting item takes its run id at click from the existing counter, and keeps it when it starts, so the page can follow one id from click to outcome.
- **Memory only.** The queue lives in the `Runner`, like run state today. Page shutdown drops the queue, then stops the working run as today. Nothing is written to disk.
- **An item that fails before spawning** (start-time re-check, `no_host`, `host_start_failed`) goes to `recent` only: it never becomes the strip's run, sends no `done` frame, and the runner tries the next item at once, so starting the next item has two entry points (a run's process reaped, and a pre-spawn failure). A map skipped with `map_already_exists` is not shown as a failure on the subjects list — the subject is mapped, which is what the student wanted. (Builder check; Claude's call.)
- **First click, nothing working, spawn fails:** the route keeps today's synchronous `503 host_start_failed` / `no_host` and records nothing. Only queued items fail into `recent`. (Builder check; Claude's call.)
- **Remove.** A waiting item can be removed by id, including while its start checks are in progress. Stop targets the run displayed when clicked. The next item starts when that run exits.

### Recent outcomes

Today the runner keeps only the most recent run. After a batch, the student needs to see how each one ended — which map failed, and why. The runner keeps the settled snapshots of the last 10 runs (thought/steps dropped; kind, subject, topic, status, summary, error kept), in memory only. The subjects list shows a failed map's reason on that subject; a topic panel shows its last write outcome as today.

### API

- `POST /api/subjects/{subject}/runs` (same guards: page `Origin`, JSON body, strict model) returns `202` with the item: a `RunSnapshot` whose `status` is `running` or the new `queued`. New refusals `queue_full`, `already_queued`; `run_in_progress` goes away.
- `GET /api/runs` adds `queue: list[RunSnapshot]` (status `queued`, in order) and `recent: list[RunSnapshot]` (settled, newest first). `run` stays the working (or last) run.
- `POST /api/runs/stop` takes `{"id": int, "started_at": str}` with the same page guards. If the displayed run has been replaced, the response is `{"run": null}` and leaves the successor running.
- `POST /api/runs/queue/remove` with `{"id": int}` — page `Origin`, JSON body. `404 unknown_run` if the id is not waiting.
- `GET /api/runs/stream` opens with a `snapshot` and a `queue` frame from one state read. When one run settles and the next starts, open pages follow without reloading, including paired phones. A visible idle page periodically checks the stream for new runs.
- `web/openapi.json` and `web/src/lib/api/schema.d.ts` regenerated.

### Page

- Run buttons are live while a run works. A button whose chore is working or waiting shows that state ("Working…" / "Waiting · 3rd") instead of being clickable.
- Subjects list: a subject waiting for its map shows "Waiting" next to the existing "Mapping" orb; a subject whose last map failed shows the reason.
- Run strip: the working run as today, plus "N waiting" that opens the list of waiting items (kind, subject or topic title, agent) with a Remove control each.
- The agent switcher's last-used selection still applies to the next click; changing it never changes items already waiting.

### Docs (`/decision`)

- Decision 46: "One run at a time" → one run working at a time, up to 10 waiting in click order, no duplicates, checks at click and at start, memory only. Its "Rejected" list keeps "a whole-course button" and drops "queue"; note the parallel option (B) and why it waits.
- `docs/infrastructure/security.md` page-runs guard: one working process + bounded, de-duplicated queue, replacing `run_in_progress`.
- `docs/architecture/overview.md` page-run row, `docs/guides/mcp-hosts.md` "One run at a time" line, `docs/infrastructure/cost-model.md` if wording changes, and the decision-57 Codex spec's mention if any.

### Tests (behaviour to pin)

- A click while working queues; the queue drains in order after each settle (done, failed, timeout, stopped).
- Cap and duplicate refusals; remove; remove of a non-waiting id.
- Start-time re-check: a map queued, then a map stored from elsewhere → item fails `map_already_exists`, nothing spawned, next item starts.
- Next item never starts while the previous process is alive.
- Shutdown with a queue spawns nothing more.
- Page: buttons live while busy; waiting state; strip list + remove; follows the next run without reload.

## Builder's calls

- SSE wire shape for following the queue (a `queue` event, keeping the stream open across runs, or ending it and having the page re-attach) — as long as the page follows without reload and the existing per-run frames stay as they are.
- Where the dequeue hook lives in `Runner` (the end of `_read` after the process is reaped is the natural spot, since that is where "process has exited" is known).
- Running the start-time checks off the event loop with the subject's stores, as the route does today via `_quiz`.
- Exact copy for waiting states and the strip list.

## Branch

PR #41 (Codex page runs) merged 2026-12-04; spec on `docs/page-run-queue` off `main`.
