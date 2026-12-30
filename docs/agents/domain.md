# Domain Docs

How the engineering skills should consume this repo's domain documentation.

This repo does not use the generic `CONTEXT.md` / `docs/adr/` convention. Read these instead:

- **`docs/superpowers/specs/2026-12-09-v2-architecture-design.md`** — the v2 architecture and decision register, by group. The canonical source for "why is it built this way."
- **`docs/superpowers/specs/<date>-<component, card or idea>-design.md`** (older ones have `v2-` or `v2-phase-` after the date) — scope and acceptance criteria per phase, and for unbuilt work per component. "Done" = these pass, and for a card its own items.
- **`docs/v2/parity.md`** — every v1 capability and the v2 phase that ports, redesigns or retires it. A pending row names the card that builds it.
- **`.claude/rules/`** — binding rules, auto-loaded every Claude Code session.
- **`docs/v1/`** — v1 reference only.

## Recording a new decision

Update the architecture spec's group section in the same change set. For a component with several cards, that is the PR for its spec, never a card's PR. Don't create ad-hoc ADR files.

## Use the spec's vocabulary

Name domain concepts as the architecture spec does (subject, source, material, representation, evidence snapshot, job). Don't drift to synonyms.

## Flag doc conflicts

If your output contradicts a decision, say so explicitly rather than silently overriding it.
