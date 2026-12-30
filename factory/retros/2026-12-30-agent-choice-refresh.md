# Retro: `fix/agent-choice-refresh` (PR #177)

First live end-to-end `servo` autonomous delivery on Groundly via the persistent `Servo` Orca Bot (`--fast` mode, local TTY Green Flag).

## Numbers

- **PR:** https://github.com/paulhondola/groundly/pull/177 (`0a11c2a8`, merged into `main`)
- **Mode / Outcome:** `fast` / `auto_merged` (guarded auto-merge by `servo`, zero human intervention required after Green Flag)
- **Tasks:** 2 (`c5083419` `OptionLists` install-scoped in-flight reads, `2c256f9a` `AgentPicker.svelte` live `role="status"` refresh feedback + rebuilt static SPA bundle)
- **Rounds:** plan `0`, CI `0`, review `0`, landing laps `0`
- **Blockers:** `0` total (`0` waived, `0` deferred)
- **Review advice:** `4` (`simplicity`: 1, `testing`: 2, `usability`: 1)
- **Failovers:** `1` prior session cooldown (`claude` → `antigravity` until `2026-12-30T16:00:00Z`; all 12 delivery workers routed seamlessly to `antigravity` at 0 retry-round cost)
- **Post-merge fixes:** `0`
- **Later fallout:** `0` (both `#170` checklist items ticked automatically by `servo issue takeover`)
- **Dispatches recorded:** `12/12` (`2` implementers + `10` reviewers)
- **Human check-in ("What was annoying or needed your hand?"):** _"I was never asked for anything and the merge went through, so that was great."_

## What Worked

- **Zero-touch autonomous delivery:** Local TTY `servo greenflag --fast` → `Servo` Bot bound an Orca Bot Item, acquired `deliver` claim + `ports` lease, ran both tasks sequentially with real tests + live Chromium checks (1280×800 and 320×640, 0px layout shift, 0 console errors), passed all 3 Layer 4 hooks (`ponytail-debt.ts`, `ui-anti-slop.ts`, `schema-clash.ts`), ran all 10 reviewers in parallel batches, slept at zero tokens on `watch-pr`, auto-merged PR #177, ticked both `#170` bullets, and released all claims/leases cleanly.
- **Zero-cost quota failover:** With Claude rate-limited until `16:00Z`, `servo failover` routed all 12 workers cleanly to `antigravity` without consuming any retry rounds, and `servo failover set` immediately wrote to `telemetry.sqlite`.
- **High-signal review panel:** All 10 reviewers completed on first pass with 0 false alarms; `simplicity`, `testing`, and `usability` surfaced 4 concrete, actionable advice items backed by file/line evidence.
- **100% required skill compliance:** Once Layer 3 transcript auditing resolved Orca's 50-message tail cap via `orca search <dispatchId>`, all 18 actual skill reads across all 8 skill-bearing dispatches verified cleanly (`18` verified, `0` unverified claims, `0` missed required).

## What Didn't

1. **Orca 1.4.327 `worker-read` nested envelope & blocks (`origin: servo` — fixed in `servo` PR #7).**
   - *Evidence:* Live probe (`ctx_cc8139179625`) returned `result.transcript.messages` with `blocks` arrays and tail-cursor EOF semantics; `readOrcaWorkerTranscript()` previously only inspected top-level `result.rows|messages|entries|items` and returned `0` entries.
2. **Orca 1.4.327 `worker-read` 50-message server-side tail cap (`origin: servo` — fixed in `servo` PR #7).**
   - *Evidence:* Task 2 implementer (`ctx_ac1d61343c64`, 98 messages) and Usability reviewer (`ctx_14a8d132de80`, 78 messages) were clipped to their last 50 messages by Orca even with `--limit 1000`, dropping the opening turns where all 5 + 3 `SKILL.md` files were read and initially causing 7 false `unverified_claim` verdicts. Fixed in `servo` PR #7 by decoding `owr1_` cursor totals to detect head truncation, resolving full local session JSONL via `orca search <dispatchId>` (with symlink + ownership verification), and falling back to `transcript_unavailable` rather than `unverified_claim` when truncated.
3. **Prior retro check-in (`factory/retros/2026-12-23-phase-8a.md`):**
   - Zero late blockers, real browser verification ran before first review, zero fix rounds, zero manual human waits during delivery, and zero claim recovery needed.

## Reviewer Scorecard

| Role | Confirmed | False Alarm | Missed | Unchecked | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `correctness` | 0 | 0 | 0 | 0 | Traced all `OptionLists` race paths and `AgentPicker` states; ran 80 server tests + ruff/pyrefly/lint-imports. |
| `architecture` | 0 | 0 | 0 | 0 | Verified module boundaries and static SPA build packaging. |
| `security` | 0 | 0 | 0 | 0 | Verified no untrusted input leakage or secret exception logging. |
| `simplicity` | 1 | 0 | 0 | 0 | Flagged duplicated status template literal in `AgentPicker.svelte:81-89`. |
| `testing` | 2 | 0 | 0 | 0 | Flagged untested unavailable-agent refresh branch and abandoned superseded `_tasks` failure/GC path. |
| `reliability` | 0 | 0 | 0 | 0 | Verified task cleanup and cancellation isolation in `OptionLists`. |
| `performance` | 0 | 0 | 0 | 0 | Verified single in-flight read per install and bounded concurrency. |
| `requirements` | 0 | 0 | 0 | 0 | Verified all `#170` criteria and plan tasks met. |
| `grounding` | 0 | 0 | 0 | 0 | Confirmed no retrieval/citation/gate impact. |
| `usability` | 1 | 0 | 0 | 0 | Ran live Chromium contrast/zoom/320px checks; flagged conditional `role="status"` mount for VoiceOver. |

## Layer 3 Skill Audit

- **Summary (`retro-audit.json` after PR #7 head-truncation fallback):** `8` dispatches audited, **`18` verified**, `0` `unverified_claim`, `0` `missed_required`, `0` `not_applicable_claimed`, `0` `transcript_unavailable`, `0` warnings.
- **Non-`verified` entries:**
  - `ctx_b49b5e3bdbee` (`correctness`): `superpowers:systematic-debugging` → `missed_recommended` (optional recommended skill; no failure to debug during read-only review).

## Proposed Two-Tier Changes

- **Tier 1 (`~/Developer/servo` — severe telemetry reliability fix, already opened in PR #7):**
  - *Lever:* Deterministic adapter + audit logic + hermetic unit tests.
  - *Change:* Merge [servo PR #7](https://github.com/paulhondola/servo/pull/7) (Orca 1.4.327 nested `result.transcript.messages` + `blocks` parser, 50-message tail-cap detection + `orca search` local JSONL fallback, honest `transcript_unavailable` on truncated heads, `worker-stop` before failover in `bot/SOUL.md`, and `README.md` Bot setup alignment) and re-run `servo setup` from `main`.
- **Tier 2 (`groundly`):**
  - *None required from this run.* All 3 Layer 4 hooks (`ponytail-debt.ts`, `ui-anti-slop.ts`, `schema-clash.ts`), `.servo/config.toml`, and extra briefs (`grounding.md`, `usability.md`) ran cleanly with zero friction.

## Watch / Check Next Time

- `servo watch add "Check whether persistent role=status live regions (mounted while open) are needed across Svelte pickers/panels for VoiceOver reliability" --repo groundly --area apps/ui` (singleton from usability advice; graduate only if seen again).
- `servo watch add "Verify Claude Code (non-Antigravity) local JSONL transcript fallback on a >50-message worker once Claude quota resets" --repo servo --area src/adapters/orca.ts` (live run used Antigravity failover; Claude JSONL fallback is unit-tested but not yet exercised live).

## Open Review Advice Triage

1. **`AgentPicker.svelte:81-89` duplicated template string (`simplicity`)** → `skip` (cosmetic 3-line cleanup; not worth a standalone static-bundle rebuild PR).
2. **`test_agent_picker.py` unavailable-agent refresh status assertion (`testing`)** → `next-phase` (add alongside the next `AgentPicker` / `agent-choice` change).
3. **`test_run_options.py` abandoned superseded `_tasks` GC/failure test (`testing`)** → `next-phase` (add alongside the next `runs/application.py` change).
4. **`AgentPicker.svelte:202-204` persistent `role="status"` live region for VoiceOver (`usability`)** → `next-phase` (update alongside the next UI accessibility/picker pass, updating the 5 existing `to_have_count(0)` Playwright assertions).
