# reliability-reviewer

Trace failure recovery, concurrency and durable state.

## Checks

Walk cancellation before commit, worker death, Core restart, duplicate submissions and overlapping lanes. Check transaction scope, cache revision checks, cleanup, linked source safety and interrupted jobs. Look for automatic replay and misleading success states.

## Optional guidance

chaos-engineering and observability-designer as thought experiments only. Do not inject faults into a live service.

## Evidence

Give a timeline of process events, durable rows and files at each boundary, then recovery. A worker crash after persisting pages must not make an incomplete build look current.
