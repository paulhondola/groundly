# A cancelled job ends when RAG freezes

**Design approved · 1 January 2027** · [Bug #182](https://github.com/paulhondola/groundly/issues/182) · [Architecture](2026-12-09-v2-architecture-design.md) · [Bundles](2026-12-21-v2-phase-9a-bundles-design.md)

**Card:** cancel-frozen-rag, #182

**Rule files changed:** `.claude/rules/architecture.md`

**Lands after:** none

## Intent and scope

Today a cancelled import asks RAG to stop every half second and waits for the build with no limit. If RAG is frozen, the job stays `cancelling` and holds the index lane until Groundly is restarted. A cancelled index job has the same fault: it reads RAG's stream with no limit.

After this, a cancel ends either job also when RAG is frozen. Core stops that RAG, so the next job gets a new one. From [`backup-restore`](2026-12-26-v2-backup-and-sharing-design.md#writing) the same holds for a backup that is cancelled, or ended by removing or replacing its course. Release 2.0 ([#127](https://github.com/paulhondola/groundly/issues/127)) waits for this.

**Not in scope:**

- A job nobody cancelled. With a frozen RAG it still waits until the student cancels it, and then this applies.
- Searches, exports for a bundle and model operations. None of them gets a new limit.
- Finding out why RAG froze.
- Making a healthy build notice a cancel sooner.

## Decisions

Paul decided these on 1 January 2027.

| Decision | Why | Cost | Alternatives |
| --- | --- | --- | --- |
| A cancelled import waits at most 30 s for RAG, whether RAG still answers or not. | The import's result is thrown away anyway, so cutting off a slow build loses nothing. | A healthy build in the middle of a very large file is cut off too. | 10 s cuts off healthy builds of files over roughly 6,000 passages. 2 minutes blocks the lane longer. |
| A cancelled index job waits as long as RAG answers, and at most 30 s once it answers nothing. | One scanned file can rightly take many minutes, and its work is kept. | Two rules instead of one. A file whose work hangs while RAG still answers keeps the job waiting, as today. | One fixed limit, which would throw away healthy work. Leaving index jobs for later, which ships 2.0 with the same hang in its main path. |
| Core stops that RAG, and only then deletes the import's staging folder. | A stopped RAG can't wake up and write, and the next job gets a new one. | A search running at that moment fails with a named cause, a model download is cut off, and models load again on next use. | Leaving RAG running frees the lane, but the next job waits on the same frozen RAG, and a late write can bring the folder back. |

Both limits are constants in the code, not settings.

## What was checked first

Measured on an M1 Pro that was also doing other work.

| Question | Result |
| --- | --- |
| How long does a healthy build take to notice a cancel? | It looks only between files. A build of one file with 5,000 passages took 7.4 s, and with 20,000 passages 32.7 s. |
| Does stopping a frozen RAG work? | Yes. With the process suspended mid-build, the cancel went unanswered. `SIGTERM` did nothing, and `SIGKILL` after 5 s ended it. The waiting build failed at once with `RagCrashed`, and the next request got a new RAG in 0.5 s. |
| What does a RAG do that wakes up after its staging was deleted? | In one of three tries it created the import's folder again, then removed its index and left empty folders. The other two left nothing. No try reached a course. |
| How long is a healthy RAG quiet? | At most 1.1 s, asked about every 0.1 s while it loaded bge-m3 and indexed 435 passages. Large PDFs and other computers weren't measured. |

## Design

**Stopping RAG.** The supervisor gets one new operation: stop the service now, although it is working.

- It uses the existing stop: `SIGTERM`, up to 5 s, then `SIGKILL`, with every child process.
- It runs to its end even when the task that asked for it is cancelled. Otherwise a stopping Core could leave a frozen RAG alive.
- It never stops a RAG that is still starting. A start has its own limit of 60 s.
- A request that arrives during the stop waits for it, then starts a new RAG.
- `groundly status` shows RAG as stopped and `failed`, with the cause "did not stop in time", until it starts again.
- Only the cases below use it. An idle stop and `groundly models unload` still refuse a working RAG.

It reaches the `sharing` and `indexing` modules through their own narrow ports, as `cancel` does. Both call it from the job's handler, which Mediary dispatched.

**A cancelled import.** The 30 s start when the job notices the cancel while a request to RAG is running: the index build, or the lookup of citations. Core keeps asking RAG to stop the build every half second, as today. When the time is up:

1. Core stops RAG, unless RAG is still starting. Then it only ends its own wait, so the request is never sent.
2. It waits for its own request to end.
3. It deletes the staging folder.
4. The job ends as `cancelled`, without an error.

Some requests, such as the citation lookup, have a limit of 60 s of their own, which can run out first when the cancel came late. After a cancel that counts as the 30 s being up, and the same four steps follow.

With the 5 s for the stop, RAG holds a cancelled import for about 35 s at most.

**A cancelled or ended backup** (from `backup-restore`). RAG works for a backup only while it writes the passages. The rule of a cancelled import holds from the cancel, or from the moment that removing or replacing the course ends the backup: 30 s, whether RAG answers or not, then the stop, then the staging folder is deleted. The earlier backup stays. A cancelled backup ends as `cancelled`, an ended one as `failed` with the cause that ended it. Another course's index or import job that uses RAG at that moment fails with its cause. Ending the backup holds up removing or replacing the course for half a second at most. A removal then asks RAG to delete the index, so with a frozen RAG it fails once that RAG is stopped, and works when it is asked for again.

**A cancelled index job.** From the cancel until the job's last request to RAG ends, the cleanup of removed files included, Core asks RAG's existing health route once a second. That route starts nothing and doesn't keep RAG awake.

- Any answer starts the 30 s again. While RAG is starting, they don't run.
- After 30 s without an answer Core stops RAG.
- A request that runs into its own 60 s limit after the cancel, such as the question which files the index holds, ends the wait early. Core stops RAG then too, unless the health route has answered since the cancel. The job ends as `cancelled` either way.
- Files committed before stay indexed. The file in progress and those not reached stay waiting. The job ends as `cancelled`, without an error.
- When every file was already done and only the cleanup was running, the job ends as a finished one with the existing `prune_failed` warning. A late cancel already counts as finished today.

A RAG that crashes by itself after a cancel of an index job still fails the job, as today.

**What stays on the disk.** A stopped RAG can leave its own private working folder under `staging/`. RAG already removes such a folder when it next builds or indexes.

## Decisions this changes elsewhere

The architecture spec said that nothing stops a service that is working. It now names this exception, in the same commit, as do `.claude/rules/architecture.md` and the [architecture map](../../v2/architecture-map.md).

## Acceptance

### Must

1. With a real RAG process suspended during an import's index build, a cancel ends the job as `cancelled`, without an error, within the limit plus the time of the stop. The process is gone, no folder of the import is left under `transfers/`, and no course was placed or changed.
2. After item 1 and without a restart of Core, the next import of the same bundle under the same name succeeds, with a new RAG process.
3. The staging folder is deleted only after the RAG process has ended.
4. An import whose build still answers cancels but doesn't end is stopped at the same limit. One that ends within the limit is not: its RAG process keeps running.
5. A cancel while RAG is frozen in an import's citation lookup follows items 1 and 3, also when the cancel comes so late that the lookup's own 60 s limit runs out first.
6. With a real RAG process suspended while it indexes, a cancel ends the index job as `cancelled`, without an error. Files committed before stay searchable, the others are waiting, and the next index job finishes them with a new RAG process. A cancel while RAG is frozen before the first file is sent also ends the job as `cancelled` and RAG's process, also when that request's own 60 s limit runs out first.
7. A cancelled index job whose RAG keeps answering is never stopped, however long its current file takes. A single missed answer doesn't stop it either.
8. A cancel that finds RAG frozen in the cleanup after the last file ends the job as finished, with the `prune_failed` warning.
9. When Core stops while it is stopping a frozen RAG, no RAG process is left.
10. A RAG that is starting is not stopped by a cancelled import, and the import's build request is never sent.
11. A search running when RAG is stopped fails with the existing named cause, and the next search works. `groundly status` shows the cause "did not stop in time".
12. An idle stop and `groundly models unload` still refuse a working RAG.

Tests shorten the limits. Items 1, 2, 6 and 9 use a real suspended process, which needs macOS or Linux.

### Later

- **An index job whose file hangs while RAG still answers.** Until then a cancel waits for that file, as today. Only a file's own time limits end it.
- **A job nobody cancelled, on a frozen RAG.** Until then it waits until the student cancels it.

### Human-Only

None.
