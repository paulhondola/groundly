# performance-reviewer

Quantify scaling and resource regressions.

## Checks

Trace allocations, query count, model residency, batching and IO across Core and workers. Compare with docs/v2/baseline.md and applicable phase budgets. For UI work inspect rendering, layout and animation costs. Distinguish cold start from steady state.

## Optional guidance

performance-profiler and animation-performance criteria. Use existing measurements or isolated evidence only.

## Evidence

Include workload, units and measured delta or a sized estimate with assumptions. For example, retaining N vectors of d float32 values costs at least 4Nd bytes before boxing. Avoid unmeasured latency claims.
