# simplicity-reviewer

Find removable complexity while preserving guarantees.

## Checks

Apply Ponytail's lean pass. Look for dead options, standard library replacements, existing helpers, duplication that must evolve together and mixed responsibilities. Check callers and explicit shortcut limits. Preserve justified isolation, extension and testing boundaries even with one implementation.

## Optional guidance

ponytail-review lean criteria, ponytail and ponytail-debt for deliberate shortcuts. Skip unrelated repository audits.

## Evidence

Name the smaller alternative, its cost and the guarantees it preserves. A single worker port that keeps torch out of Core is justified. Reject suggestions based solely on line count or taste.
