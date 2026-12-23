# Verify parallel phase workspaces

## Repeatable checks

From the implementation checkout:

```sh
cd factory
pnpm install --frozen-lockfile
pnpm check
pnpm test
```

The tests use disposable local repositories to verify Git worktree isolation, ownership conflicts and stale CI results, merged-run lookup, archival and explicit removal. The GitHub interactions in these tests use local responses.

## Host rehearsal

Run the following scenario with the Claude Code surface used for delivery. Seed a disposable clone and its local bare `origin/main` with the implementation commit. From the clean implementation worktree, use:

```sh
fixture=$(mktemp -d /tmp/groundly-host-rehearsal.XXXXXX)
git clone --bare --no-local "$PWD" "$fixture/origin.git"
git --git-dir="$fixture/origin.git" branch -f main HEAD
git clone -b main "$fixture/origin.git" "$fixture/driver"
export GROUNDLY_WORKSPACE_HOME="$fixture/workspaces"
cd "$fixture/driver"
```

For host-level tests, put a disposable `gh` shim first on the host's PATH and verify it before starting delivery. Model it on `fakeGh` in [the delivery tests](test/deliver.test.ts). Have it log calls, separate PR state by branch and CI by accepted SHA, refuse unknown calls, and let the operator flip A's CI from pending to success. Do not change the live repository or use its remote for this fixture.

1. Launch two sessions from the respective checkout paths and use `/phase`, `/deliver`, and `/retro`. Test opening or attaching the generated workspace and test opening a fresh session directly at the printed path.
2. Start A with a two-task plan whose tasks change disposable fixture files. Let its implementers finish and stop at controlled pending CI. Record the agent's Git top-level path and current branch from inside the implementer. Capture A's head, Git status, status JSON, and the names of its delivery metadata files from the absolute Git directory.
3. Start B's planning while A waits. Commit B's separate plan. Verify the plan checker's actual Git root and branch, confirm that A's accepted head and run state have not advanced, and check that A never sees B's spec or plan in its checkout. B must retain its own draft and writes.
4. Close A during the wait. Try resuming before writer recovery and confirm the refusal identifies A's prior session. Stop that session and its agents, recover the claim, and resume the same plan. Flip CI to success. Check that completed tasks did not repeat and the same PR and accepted head were used. A delayed process carrying the old token must fail if it tries to record CI.
5. Advance and merge on the local origin and make the shim report the PR merged. Run the retrospective in A and verify the original delivery session locator. Confirm the retrospective branch began from current `origin/main`. Archive A, leave the checkout, remove it explicitly, and resolve the archive by PR. B must remain usable.
6. Record host/version, fixture commit, agent cwd/branch, whether attachment or the direct-open fallback worked, the claim refusal and recovery, and archive lookup. Distinguish the results of real host interaction from simulated GitHub responses.

## Wave rehearsal

This checks `/wave` before anyone relies on it. It uses the fixture above with two differences: `GROUNDLY_WORKSPACE_HOME` stays unset, so the worktrees sit in `.claude/worktrees/`, and the `gh` shim fails one CI run that the change caused and also answers the issue and label commands. Paul types the commands, because no agent can start `/wave`.

Three plans of two small tasks each:

- **One** changes a line of a shared file. Its CI fails once.
- **Two** has ``**Lands after:** `one` ``. Its first task changes the same line, and its last task waits at a gate for phase one. Its spec asks for an exact error message that its plan leaves out, so a review finds a blocker that breaks nothing.
- **Three** joins with a second `/wave` line after phase one has merged.

Record the version, what happened, and whether the design holds:

1. The leads work at the same time, each only in its own worktree, and the main checkout is unchanged.
2. A lead waits 20 minutes for CI and wakes when it ends.
3. A question from each lead reaches Paul, and each answer reaches the right lead.
4. Phase two waits at its gate, takes in `main` after phase one merges, and ends held because of the resolved conflict. After the merge is simulated, the coordinator notices and closes the run.
5. Phase three takes `main` in before it starts.
6. The lead sends its `ci-fixer` back to work after it reported the cause, so the same agent makes the fix.
7. The session is closed in the middle of a task and resumed with `/wave`, once in the same session and once in a new one, which has to recover the claims. No finished task is repeated.
8. In auto mode, a lead's push and PR commands aren't blocked. If they are, note what Paul has to allow.
9. `/retro` finds each phase's lead and workers.
10. The blocker that breaks nothing goes into the phase's issue with the label `later`. While the PR is held, Paul says that it can't wait, and it is fixed before the merge.

Also check that `/wave` starts nothing from a worktree or from a main checkout with an uncommitted file, that the leads ran on Opus with high effort and the workers on their own models, and that a plain `/deliver` still takes one plan from start to landing.

Steps 2, 3, 6 and 8 must pass. Otherwise each phase gets its own `/deliver` session. The fixture can't show a push to GitHub in auto mode, Auto-fix on two real PRs, or a usage limit. The first wave checks those.

### Results so far

On 24 December 2026 Paul decided to merge before the rehearsal was finished. Claude Code 2.1.353 in a terminal, auto mode, two of the three plans started. The leads ran on Opus 5.5 with high effort, because `opus` still meant 5.5 in that version. From 2.1.357 it means 5.6.

| Step | Result |
| --- | --- |
| 1 | Held for two leads: each wrote only in its own worktree, and the main checkout stayed as it was |
| 3 | Held for two leads: a season, a colour and two questions about the plan reached Paul, and the answers reached the right lead |
| 8 | A lead's push and its PR, label and issue commands weren't blocked. No merge yet |
| 10 | The issue for a Later item was created with its label. No review blocker was deferred yet |
| 2, 4, 5, 6, 7, 9 | Not reached |

Also not done: that `/wave` starts nothing from a worktree or an unclean main checkout, that the workers ran on their own models, and one `/deliver` from start to landing (acceptance 1, 2 and 4 of the design).

Until steps 2, 3, 6 and 8 have passed, here or in the first wave, treat `/wave` as unproven. `/deliver` in each phase's worktree is the fallback.

## Verification coverage

- **Claude Code:** the host rehearsal is pending Paul's usage limit reset. The automated test suite exercises factory behavior while this check is pending.
