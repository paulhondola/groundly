---
name: decision
description: Record or change a Groundly architecture decision in every place that states it. Use when Paul decides, changes or reverses a technology, scope or invariant, or wants to change a pinned dependency.
---

# Record a decision

The [v2 architecture spec](../../../docs/superpowers/specs/2026-12-09-v2-architecture-design.md) is the decision register. `docs/v1/` is history, so leave it as it is.

1. **Get the reason.** An entry needs the choice, the deciding reason, what it costs and the alternative it beat. If Paul gave no reason, ask: the architecture is a thesis result and has to be defended.
2. **Find every statement of the old decision.** Search the architecture spec, `.claude/rules/`, `AGENTS.md`, `docs/v2/parity.md`, `docs/v2/architecture-map.md`, and the specs of phases that aren't built yet. Specs of finished phases record what was true then, so leave them.
3. **Check what follows from it.** Consider privacy, the grounding and gate guarantees, import and export compatibility, packaging, and the acceptance criteria of unbuilt phases. A changed model or engine pin also means re-indexing.
4. **Update them all in one commit.** Never do this on the branch of a card whose component has several cards: the change lands first, in a PR for the component's spec, as [phase](../phase/SKILL.md) describes. A rule that only becomes true with a card's code is a **Must** item of that card. State the new decision as current fact. Put the old one only where the register keeps its alternatives.
5. **Report** the decision in one line, the files changed, and any code that no longer matches it. Changing that code is separate work.
