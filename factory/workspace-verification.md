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

Run the following scenario once with Codex and once with the Claude Code surface used for delivery. Seed a disposable clone and its local bare `origin/main` with the implementation commit. From the clean implementation worktree, use:

```sh
fixture=$(mktemp -d /tmp/groundly-host-rehearsal.XXXXXX)
git clone --bare --no-local "$PWD" "$fixture/origin.git"
git --git-dir="$fixture/origin.git" branch -f main HEAD
git clone -b main "$fixture/origin.git" "$fixture/driver"
export GROUNDLY_WORKSPACE_HOME="$fixture/workspaces"
cd "$fixture/driver"
```

For host-level tests, put a disposable `gh` shim first on the host's PATH and verify it before starting delivery. Model it on `fakeGh` in [the delivery tests](test/deliver.test.ts). Have it log calls, separate PR state by branch and CI by accepted SHA, refuse unknown calls, and let the operator flip A's CI from pending to success. Do not change the live repository or use its remote for this fixture.

1. In Codex open two sessions rooted in the fixture. Use `$phase`, `$deliver`, and `$retro`. In Claude Code launch two sessions from the respective checkout paths and use `/phase`, `/deliver`, and `/retro`. In each host, test opening or attaching the generated workspace and test opening a fresh session directly at the printed path.
2. Start A with a two-task plan whose tasks change disposable fixture files. Let its implementers finish and stop at controlled pending CI. Record the agent's Git top-level path and current branch from inside the implementer. Capture A's head, Git status, status JSON, and the names of its delivery metadata files from the absolute Git directory.
3. Start B's planning while A waits. Commit B's separate plan. Verify the plan checker's actual Git root and branch, confirm that A's accepted head and run state have not advanced, and check that A never sees B's spec or plan in its checkout. B must retain its own draft and writes.
4. Close A during the wait. Try resuming before writer recovery and confirm the refusal identifies A's prior session. Stop that session and its agents, recover the claim, and resume the same plan. Flip CI to success. Check that completed tasks did not repeat and the same PR and accepted head were used. A delayed process carrying the old token must fail if it tries to record CI.
5. Advance and merge on the local origin and make the shim report the PR merged. Run the retrospective in A and verify the original delivery session locator. Confirm the retrospective branch began from current `origin/main`. Archive A, leave the checkout, remove it explicitly, and resolve the archive by PR. B must remain usable.
6. Record host/version, fixture commit, agent cwd/branch, whether attachment or the direct-open fallback worked, the claim refusal and recovery, and archive lookup. Distinguish the results of real host interaction from simulated GitHub responses.

## Verification coverage

- **Codex CLI 0.178.0:** two simultaneous read-only `codex exec --sandbox read-only --json -C <workspace>` sessions in a disposable local clone ran Git root, branch, and factory status commands. They independently reported `smoke-a/groundly` on `codex/v2-phase-smoke-a` and `smoke-b/groundly` on `codex/v2-phase-smoke-b`. A second pair of concurrent sessions invoked the project `$deliver` skill without a plan. Both resolved the skill and ran its read-only status command successfully from their own checkout. This checks direct opening, skill discovery and command placement. Agent dispatch, desktop attachment and the complete delivery-through-retrospective host rehearsal remain open.
- **Claude Code:** the host rehearsal is pending Paul's usage limit reset. The automated test suite exercises factory behavior while this check is pending.
