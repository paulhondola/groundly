# Factory landing

**Status:** approved by Paul on 21 December 2026.

> The [factory waves design](2026-12-23-factory-wave-design.md) of 23 December reverses the decision below against a coordinator session. It also adds `deliver update`, which takes `main` in before landing, and holds a PR with a conflict resolved earlier.

`/deliver` continues past "ready" and merges its own PR when that is provably safe. It supersedes "Paul merges" in the [deliver orchestrator design](2026-12-16-deliver-orchestrator-design.md) for those PRs only.

## Why

Paul writes and approves several specs and plans, then starts one `/deliver` session per phase. From there he wants each phase to reach `main` without him, so his attention goes to the research tasks, the UI, the website and the thesis text. Claude is the only host from now on.

Today a run stops at a ready PR. Paul merges it, and after each merge every other open PR is behind `main`. Bringing one up to date is manual: a merge commit needs his `--accept`, CI runs again, and the review is stale. Every conflict is an "ask Paul" step. With three phases in flight, that is most of the remaining hand work.

## Scope

**Goals**

- A ready PR whose update from `main` needed no conflict resolution, whose CI is green and whose review has no waived blocker merges itself.
- A conflict is resolved by an agent, checked, and then waits for Paul.
- Several deliveries can land in any order without corrupting each other.
- Phase worktrees live in `.claude/worktrees/<id>` inside the main checkout.

**Non-goals**

- Starting sessions for Paul. He opens one per phase and types `/deliver`, as today.
- A coordinator session, or a queue that orders landings.
- Updating a branch from `main` before it is ready. Conflicts surface at landing.
- Narrowing follow-up review rounds (Phase 7 retrospective, lesson 4). Still Paul's separate decision.
- Removing the Codex files. They stay registered and their tests keep passing.
- GitHub's own auto-merge setting. It stays off.

**Anti-goal**

A line written by an agent reaches `main` without a reviewer or Paul having read it. A clean merge adds no such line. A resolved conflict and an integration fix do, so they never merge themselves.

## Approaches

1. **One background session per phase, each lands itself.** A launcher starts every approved plan with `claude --bg`. Frees the most attention, but unattended sessions need a status view for questions, and background permissions and prompts are unproven.
2. **One coordinator session drives every run.** One place for questions, but one usage limit stalls every phase, and `/deliver` would be rewritten around parallel agents and shared claims.
3. **Landing only.** Each `/deliver` session carries on from ready to merged. Paul still starts the sessions.

Paul chose 3. He writes the specs and plans before starting any session, so starting them costs him little. What was missing is a session that goes all the way to the merge once the plan is approved. The launcher of approach 1 can be added later on top of the same landing step.

## How landing goes

After `ready` succeeds, `status` reports `land` instead of `done`. The orchestrator runs `deliver land` and does what it returns, the same way it handles every other step.

1. **Hold check.** If the recorded review has a waived blocker, the run is held with that reason. Go to "Held".
2. **Compare with `main`.** The script fetches `origin/main`. If the branch already contains it, go to step 5.
3. **Update.** The script itself runs `git merge origin/main`.
   - **Clean:** the script proves it before accepting it. The merge commit's tree must equal `git merge-tree --write-tree <last accepted head> origin/main`. It then moves the run's accepted head to the merge commit and its base to the new `origin/main`. The orchestrator pushes, as in `publish`.
   - **Conflict:** the script aborts the merge and returns `resolve`. See "A conflict".
4. **CI on the new head**, with the existing `deliver ci`. A failure the change didn't cause is rerun once, as today. A real failure is an integration fix. See "An integration fix".
5. **Merge.** The script fetches again. If `origin/main` moved, it returns to step 3, at most five times, then asks Paul. Otherwise it runs `gh pr merge <n> --merge --match-head-commit <head>`, confirms the PR is `MERGED`, marks the run landed and releases the claim.

`status` then reports `done`. The orchestrator reports the PR, the laps used and the notes. `/retro` follows as today.

The review recorded at `ready` stays the run's review. A clean merge doesn't make it stale, because the tree check proves that nothing but `main` was added.

### A conflict

The orchestrator starts one `merge-resolver` agent with the phase root, the branch, both plan and spec paths it can find for the conflicting files, and the conflicted paths. The agent merges `origin/main`, resolves, runs the checks for the files it touched and commits the merge.

The script accepts the result only if it is one merge commit whose second parent is the fetched `origin/main` and the checkout is clean. It records the hold reason `conflict resolved by an agent`, then: push, CI, and a review of the resolution by `correctness-reviewer`, `requirements-reviewer` and `testing-reviewer`. Their scope is `git show --remerge-diff <merge>`, which shows exactly what the resolver changed relative to Git's own merge, plus any regenerated file. Blockers go to `review-fixer` once. Then "Held".

### An integration fix

Both PRs passed CI alone and fail together. The `ci-fixer` finds the cause and fixes it, as in the `fix-ci` step. The script records the hold reason `fixed after merging main`. The same three reviewers read the fix commits. Then "Held".

### Held

A held run never merges itself. `status` reports `held` with the reason. The orchestrator tells Paul the reason and shows the resolution or fix diff and the three reviewers' findings. It turns on Auto-fix as the `done` step does today. Paul merges.

A held run stays open until its PR is merged or closed. If `main` moves again first, `/deliver <plan>` takes it through the update and CI steps again and returns it to `held`.

## The script

- `Next` gains `land`, `resolve` and `held`. `done` means the PR is merged or closed, by the script or by Paul.
- `ready` no longer closes the run. The record keeps "ready" apart from "done", and gains `hold` (the reason) and `laps`.
- `/retro` and its claim takeover treat a run that was ready and is now merged as finished. Only a PR merged before `ready` is flagged as merged early, as today.
- Needs Git 2.38 or later for `merge-tree --write-tree` and `--remerge-diff`. The script refuses an older Git by name.
- `deliver land` is one guarded, re-runnable command. Each call makes one decision from the steps above and returns the next action. An interrupted landing resumes from the record and from Git and GitHub's actual state.
- The file guards use the base moved in step 3. Without that, `factory/` and `.claude/` changes that arrived from `main` would look like the branch's own and be refused.
- The history file records every `land` call and refusal, as for other commands.
- Nothing locks landings against each other. `--match-head-commit` and the fetch in step 5 make a race lose safely. The loser runs one more lap.

## The agents

- **`merge-resolver`** (new, Sonnet, no `Agent` tool). Resolves one merge of `origin/main`. It reads both sides' plans and specs before choosing. It regenerates generated files with the project's own commands and never merges them by hand: the committed web build, `uv.lock` and the generated TypeScript types. It may not change anything outside the conflicted files and what regenerating requires. It returns `blocked` when the two specs disagree. It doesn't push.
- **Orchestrator.** "Never merge" becomes "merge only through `deliver land`".
- The other agents are unchanged.

## Worktrees

A new phase worktree defaults to `<main checkout>/.claude/worktrees/<id>`, which `.gitignore` already excludes. The main checkout is the parent of the common Git directory. `GROUNDLY_WORKSPACE_HOME` and `--home` still override it, and the tests and the rehearsal fixture rely on that.

Phase 8's worktree has no commits. Move it with `git worktree move` and rebuild its `.venv`.

Check before relying on it, and report what was found:

- `ruff`, `pytest`, `pyrefly`, `lint-imports`, CodeGraph and graphify run from the main checkout don't pick up the nested copy.
- A Claude Code session opened in the nested worktree loads that worktree's `CLAUDE.md` and rules, not the main checkout's as well.

If either fails and has no small fix, the default stays where it is and the spec is corrected.

## When something goes wrong

| Case | What happens |
| --- | --- |
| `merge-resolver` returns `blocked`, or its commit is refused twice | Ask Paul |
| CI fails twice after an update | Ask Paul |
| The resolution review still has blockers after one fix | Held, with the blockers shown |
| `gh pr merge` is refused | Report GitHub's reason and ask Paul. Never use `--admin` |
| The PR was merged or closed by someone else | Report its state, release the claim |
| Five laps without merging | Ask Paul |
| The session ends during landing | Resume with `/deliver <plan>`. Finished steps aren't repeated |

## What the checks can't do

- A clean merge is checked only by CI. Two phases that each pass and are wrong together in a way no test covers will reach `main`.
- Agents use Paul's GitHub login. The script's refusals are instructions with checks, not a lock.

## What changes in the repository

- `factory/src`: the landing step, its state and command; the worktree default.
- `factory/test`: the cases under Acceptance.
- `.claude/agents/merge-resolver.md`, and its Codex registration if the agent tests require one.
- `.claude/skills/deliver/SKILL.md`: the `land` and `resolve` steps, the merge rule, Auto-fix only when held.
- `factory/README.md`: the diagram, the default path, landing.
- `AGENTS.md`, working rules: a delivery merges its own PR when the update was clean, CI is green and nothing was waived. Otherwise Paul merges. From 26 December 2026 it also needs the session's transcript to show that a person typed `/deliver` or `/wave` with that plan. A delivery started from a project thread has no such proof, so Paul merges it.
- The deliver orchestrator design: one line pointing here.

These are delivery files, so this change can't run through `/deliver`. It is an ordinary branch and PR, reviewed with `/review`, made while no run is active.

## Acceptance

Factory tests, with local repositories and the fake `gh`:

1. A ready PR that contains `main` is merged with `--match-head-commit`, and the run is landed.
2. A PR behind `main` with a clean merge is updated, waits for CI and is merged. Its base has moved.
3. `main` moving during CI causes a second lap, and a sixth lap is refused.
4. A conflict returns `resolve`. The script never merges that PR.
5. A commit presented as clean whose tree differs from Git's own merge is refused.
6. A resolver commit that isn't a merge of the fetched `origin/main` is refused.
7. A waived blocker holds the run before any update.
8. A fix commit after the update holds the run.
9. `gh pr merge` failing leaves the run unlanded and reports the reason.
10. Changes to `factory/` that arrive from `main` in the update don't trip the file guard.
11. A new workspace is created under `.claude/worktrees/<id>` of the main checkout.

Then:

12. `pnpm check` and `pnpm test` pass in `factory`, and the repository's architecture tests pass.
13. One rehearsal in Claude Code on the disposable fixture from the [verification runbook](../../../factory/workspace-verification.md): two phases, one landing clean and one conflicting. This also completes the Claude Code rehearsal that runbook still lists as pending. It needs two live sessions, so Paul starts them. It is a gate before the PR merges, not a task an agent can finish alone.

## Left to the builder

- The exact shape of the record fields and of `deliver land`'s output.
- Whether `ready` and `land` share code.
- How the resolution review's three results are recorded.
- The wording of the skill, the README and the agent brief.
