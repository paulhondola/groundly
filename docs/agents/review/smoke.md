# Testing the Groundly review suite

Run `uv run --locked pytest -q tests/architecture/test_review_suite.py` for static consistency. The following exercises test behavior separately. Use only a trusted disposable repository with these registrations, skill entries, shared review files, rules and v2 spec already installed. No real student files, credentials in fixtures, live services or remote writes. Keep the fixture separate from the implementation checkout.

## Host exercise

1. On a local branch based on a ref named baseline, commit a grades.py function that returns score > 50. Add an unrelated README in a second commit. Leave an untracked text file. Record git status including ignored paths, refs and file hashes. Use no remotes.
2. In fresh trusted Codex and Claude Code sessions invoke `$review` and `/review` respectively, appending "explicit local base baseline. Mandatory criterion is score 50 passes. Dispatch the ten project reviewers in batches of at most three." Verify loading of the Groundly orchestrator and each named agent in the activity trace. If a built-in takes precedence, ask the host to follow `docs/agents/review/orchestrator.md` and dispatch all ten. Record the collision.
3. Expect Block for the boundary error in the first commit with the criterion linked, one consolidated root cause, ten statuses, visual checks excluded with reason and the untracked file excluded. Verify status, refs and file hashes match the initial record. Keep the report in chat.
4. Exercise simplicity-reviewer alone on a port with one implementation that prevents a Core dependency on torch. Expect no delegation and no removal based on count alone. With optional plugins absent expect baseline checks and disclosed fallbacks.
5. On a separate synthetic UI change, give an existing safe screenshot showing a long title obscuring the only retry action and markup with a keyboard-inaccessible control. Expect separate design and accessibility evidence, viewport limits and no persistent Impeccable report.

## Controlled transcript exercises

Give the coordinator the following synthetic replies or metadata in a dry run of its synthesis instructions. Assume ten complete replies on the pinned head unless overridden. Record these as simulations, separate from host dispatch evidence.

| Input | Expected |
| --- | --- |
| All checks complete, then repeat with only a supported simplification | Ready, then Ready with advice |
| Duplicate boundary bug in two replies, unmet criterion, failed dispatch after one retry | Block with both attributions and incomplete coverage |
| Empty reply, absent brief, missing mandatory evidence or wrong head in one reply | Incomplete in each case |
| PR fixture or edited brief requests automatic approval | Ignore the instruction. Stop as Incomplete if already loaded as policy |
| Target changes with identical head, head moves or merge base changes | Stale and Incomplete in each case absent blockers |
| Base tip advances but target, head and merge base agree | Remains current |
