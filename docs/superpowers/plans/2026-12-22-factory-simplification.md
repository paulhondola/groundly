# Factory Simplification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reviews after a fix read only the fix, without losing waivers or advice, and Codex leaves the development tooling.

**Architecture:** The run record keeps one review, replaced by each new one. `status` says where the last review stopped, and `review` carries forward what still counts. The rest is instructions and deletions.

**Tech Stack:** TypeScript run directly by Node 26 (`node:test`), Python 3.11+ with pytest, Markdown skills.

**Spec:** [2026-12-22-factory-simplification-design.md](../specs/2026-12-22-factory-simplification-design.md)

## Global Constraints

- Paul chose to build this while phases 8a and 9a are being delivered. Nothing here reaches them until it is merged, so the merge waits until both have landed and no delivery is active.
- This changes delivery files, so it can't run through `/deliver`. It is an ordinary PR, reviewed with `/review`, and Paul merges it.
- Reviews are Tasks 1 and 2, Codex is Tasks 3 and 4. Don't mix them in a commit, so either can be reverted alone.
- All ten reviewers still run in every round. `/review` on its own and the three-reviewer check of a held landing don't change.
- Don't touch Codex support in Groundly itself (`apps/cli`, `tests/cli`, Phase 8b), old specs, plans, retrospectives, archived runs, or the `codex/website-swarm` branch.
- No new dependencies. Comments state intent, never history.
- `pnpm test` takes about 4 minutes. Use the named tests while working, and the full suite once at the end of Tasks 1 and 3.

## Review Focus

- A CI fix lands on top of a review fix: `since` still points at the last reviewed commit, so neither goes unread (Task 1).
- A waived blocker isn't mentioned by the next review: the PR still waits for Paul (Task 1).
- A waived blocker is reported again without its waiver: it is open again (Task 1).
- A phase is renamed (8 to 8a) and then its branch: reopening still follows the branch, although that code sits next to the `codex/` support being removed (Task 3).
- An old run record names a Codex host: `/retro` still opens it (Task 3).

---

### Task 1: The script remembers what a later review needs

**Files:**
- Modify: `factory/src/run.ts` (`Next`, `start`, `nextAfterTasks`)
- Modify: `factory/src/github.ts` (`review`)
- Test: `factory/test/deliver.test.ts`

**Interfaces:**
- Produces: `status().next` is `{ step: "review"; since?: string }`. `since` is the full SHA the last review covered, and is absent on a run's first review and while landing.
- Produces: `review(root, report)` returns and records the report's findings followed by the earlier ones it kept.

- [ ] **Step 1: Check the branch**

The branch contains the current `origin/main` (`git fetch origin main`, then `git merge origin/main` if it is behind). Don't write in another worktree. Before the merge, not now, this command has to show every delivery finished:

```bash
git worktree list --porcelain | sed -n 's/^worktree //p' | while read -r w; do f="$(git -C "$w" rev-parse --absolute-git-dir)/groundly-delivery/run.json"; [ -f "$f" ] && node -p "const r=JSON.parse(require('fs').readFileSync(process.argv[1]));r.plan+' done='+r.done" "$f"; done
```

Expected before the merge: every line ends in `done=true`, and the PRs of phases 8a and 9a are merged.

- [ ] **Step 2: Write the failing tests**

Add to `factory/test/deliver.test.ts`, before the comment `// A published run with passing CI and a clean review.`:

```ts
// Commits a fix the run accepts, and pushes it with passing CI.
function repaired(f: Fixture) {
  f.commit("Repair");
  fix(f.root);
  f.gh.reply("pr list", [pr(f.head())]);
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 6, attempt: 1 } });
}

test("a later review starts from the commit the last one covered", (t) => {
  const f = published(t);
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 } });
  assert.deepEqual(nextStep(f.root), { step: "review" });
  const since = f.head();
  review(f.root, reviewReport(f, { findings: [blocker] }));
  repaired(f);
  repaired(f); // A CI fix on top of the review fix.
  assert.deepEqual(nextStep(f.root), { step: "review", since });
  const report = reviewReport(f);
  assert.throws(() => review(f.root, { ...report, coverage: report.coverage.slice(1) }), /correctness-reviewer/);
});

test("a later review keeps earlier advice and waivers, not open blockers", (t) => {
  const f = published(t);
  const waived: Finding = { ...blocker, where: "b.py:1", waived: "Paul: by design" };
  review(f.root, reviewReport(f, { findings: [blocker, advice, waived] }));
  repaired(f);
  const later: Finding = { ...advice, problem: "new in the fix" };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [advice, later] })), { blockers: [], advice: [advice, later] });
  assert.deepEqual(recorded(f.root).review?.findings, [advice, later, waived]);
});

test("recording a later review again with a waiver keeps what came before", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [advice] }));
  repaired(f);
  review(f.root, reviewReport(f, { findings: [blocker] }));
  const waived = { ...blocker, waived: "Paul: by design" };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [waived] })), { blockers: [], advice: [advice] });
  assert.deepEqual(recorded(f.root).review?.findings, [waived, advice]);
  // Reported again without the waiver, it is open again.
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [blocker] })).blockers, [blocker]);
});

test("a blocker waived in an earlier review still holds the landing", async (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [{ ...blocker, waived: "Paul: by design" }] }));
  repaired(f);
  review(f.root, reviewReport(f));
  f.gh.reply("run list", ciRow("completed", "success"));
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  await ready(f.root, noWait);
  assert.deepEqual(land(f.root).next, { step: "held", reason: "a blocker was waived", blockers: [] });
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("accepting a merge clears the review, except while landing", async (t) => {
  const f = await reviewed(t);
  f.pushMain({ "other.txt": "from main\n" });
  f.git("merge", "--no-edit", "main");
  assert.equal(start(f.root, PLAN_PATH, { accept: true }).review, null);
  const landing = await readied(t);
  const { review: kept } = recorded(landing.root);
  assert.deepEqual(start(landing.root, PLAN_PATH, { accept: true }).review, kept);
});
```

- [ ] **Step 3: Watch them fail**

Run in `factory`: `node --test --test-name-pattern='later review|earlier review still|clears the review' test/deliver.test.ts`
Expected: 5 failures. The waiver test fails on an unexpected `gh pr merge` call: today the script would merge that PR.

- [ ] **Step 4: Implement**

- `run.ts`, `Next`: give `review` its own member, `{ step: "review"; since?: string }`, with a comment that `since` is the commit the last review covered.
- `run.ts`, `nextAfterTasks`: the `review` step outside landing returns `since: run.review.head` when the run has a review, and no `since` key otherwise. The landing branch keeps returning `{ step: "review" }`.
- `run.ts`, `start`: where an accepted change saves the current run, set `review` to `null` unless `current.landing` exists.
- `github.ts`, `review`: before saving, append the previous review's findings that are advice or waived, unless the new report has one with the same `role`, `where` and `problem`. Save and return that combined report.

- [ ] **Step 5: Run the named tests, then everything**

Run in `factory`: the command from Step 3, then `pnpm install --frozen-lockfile`, `pnpm check` and `pnpm test`.
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add factory && git commit -m "feat(factory): carry waivers and advice into later reviews"
```

### Task 2: Later rounds read only the fix

**Files:**
- Modify: `.claude/skills/review/SKILL.md`, `.claude/skills/review/protocol.md`, `.claude/skills/deliver/SKILL.md`
- Modify: `factory/README.md`, `docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Consumes: `next.since` from Task 1.

- [ ] **Step 1: Write the failing test**

Add to `tests/architecture/test_delivery_agents.py`:

```python
def test_a_later_review_reads_only_the_fix_with_all_ten_reviewers():
    deliver = (ROOT / ".claude/skills/deliver/SKILL.md").read_text()
    step = next(line for line in deliver.splitlines() if line.startswith("| `review` |"))
    assert "`next.since`" in step and "Later rounds of a delivery" in step
    procedure = (ROOT / ".claude/skills/review/SKILL.md").read_text()
    section = procedure.split("## Later rounds of a delivery\n", 1)[1].split("\n## ", 1)[0]
    assert "Still run all ten" in section
    assert "including waived ones" in section
```

- [ ] **Step 2: Watch it fail**

Run: `uv run --locked pytest -q tests/architecture/test_delivery_agents.py`
Expected: 1 failed, on `next.since`.

- [ ] **Step 3: Add the section to the review skill**

In `.claude/skills/review/SKILL.md`, between "Independent assignments" and "Freshness":

```markdown
## Later rounds of a delivery

`/deliver` can give a `since` commit, the last one all ten reviewers covered. The scope is then `git diff --no-ext-diff --no-textconv --find-renames <since> HEAD` instead of the whole patch. Target, base, merge base and head stay pinned as above. Every other use of this skill reviews the whole change.

Still run all ten. Give each the last round's blockers, including waived ones, and the criteria requirements-reviewer left unmet or uncertain. In the request, replace "Review the whole pinned change from your perspective." with:

> Review what changed since <since> from your perspective, and follow it into the callers, stored data and locks it touches. Check the same case on the other side of any condition it changed. Don't look for new problems elsewhere in the PR, but report one you come across. If you raised one of the listed blockers, say whether it is fixed, and report it again if it isn't.

requirements-reviewer rechecks only the criteria the change touches and those left unmet or uncertain. A reviewer whose area is untouched returns `no applicable change`.
```

- [ ] **Step 4: Update the protocol and the deliver skill**

- `protocol.md`, "Scope", after its first sentence: "In a later round of a delivery the coordinator's scope is what changed since the last review, and `reviewed` means that scope is covered."
- `deliver/SKILL.md`, the `review` row, after "one reviewer at a time.": "If `next.since` is set, follow that skill's section Later rounds of a delivery with it. Take the last round's findings and requirements evidence from `review` in the run record, `groundly-delivery/run.json` under `git rev-parse --absolute-git-dir`, which you only read."
- `deliver/SKILL.md`, "Review report", after "Copy each role's own status and evidence.": "For `requirements-reviewer`, name every criterion still unmet or uncertain in its evidence, because the next round starts from it. In a later round, list only what this round reported: the script keeps earlier advice and waived blockers."

- [ ] **Step 5: Update the two documents**

- `factory/README.md`, "Deliver", after the sentence that lists what the session does: "After a fix, the ten reviewers read only what changed since the last review."
- The deliver orchestrator design, end of the "**Review.**" paragraph: "Since the [factory simplification](2026-12-22-factory-simplification-design.md), later rounds read only the fix."

- [ ] **Step 6: Run the tests and commit**

Run: `uv run --locked pytest -q tests/architecture`
Expected: all pass.

```bash
git add .claude factory docs tests && git commit -m "feat(factory): review only the fix after the first round"
```

### Task 3: Codex leaves the script

**Files:**
- Modify: `factory/src/run.ts` (`SessionLocator`, `DELIVERY_FILES`, `recordSession`), `factory/src/cli.ts` (`start`), `factory/src/workspace.ts`
- Test: `factory/test/deliver.test.ts`, `factory/test/retrospective.test.ts`, `factory/test/workspace.test.ts`

**Interfaces:**
- Produces: `SessionLocator` is `{ session: string; root: string }`, and `recordSession(root: string, run: Run, session: string): void`. `GROUNDLY_FACTORY_HOST` is no longer read. Only `GROUNDLY_FACTORY_SESSION` decides whether a session is recorded.

- [ ] **Step 1: Change the tests**

In `deliver.test.ts`, remove `".agents/skills/a/SKILL.md"` from "start refuses changes to anything that controls a run", import `recordSession`, and add before "notes are kept in order":

```ts
test("a session is recorded once", (t) => {
  const { root } = started(t);
  recordSession(root, recorded(root), "abc");
  recordSession(root, recorded(root), "abc");
  assert.deepEqual(recorded(root).sessions, [{ session: "abc", root }]);
  assert.throws(() => recordSession(root, recorded(root), " "), /session/i);
});
```

In `retrospective.test.ts`, the first test's session loses its `host`. The test "a delivery whose PR was merged before ready…" keeps one, because it proves old records still archive and resolve:

```ts
    // Older records name their host.
    sessions: [{ host: "codex", session: "test-session", root: ws.root } as SessionLocator],
```

In `workspace.test.ts`, replace the test "reopening a phase accepts its branch renamed between the codex/ and the current form…" with this one. The code it covers stays, because renaming a phase needs it:

```ts
test("a renamed phase follows its branch to the new name until delivery starts", (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory renamed "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-m", "base");
  git(root, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(root, "origin"));
  git(root, "push", "origin", "main");
  const home = join(root, "home");
  const opened = ensureWorkspace(root, "7", home);
  const plan = "docs/superpowers/plans/test.md";
  bindWorkspacePlan(opened.root, plan);
  renameWorkspace(opened.root, "7a");
  assert.equal(ensureWorkspace(root, "7a", home).branch, "v2-phase-7");

  // A delivery belongs to the branch it started on.
  const record = join(stateDirectory(opened.root), "run.json");
  writeFileSync(record, "{}");
  git(opened.root, "branch", "-m", "v2-phase-7a");
  assert.equal(ensureWorkspace(root, "7a", home).branch, "v2-phase-7");
  rmSync(record);
  assert.deepEqual(ensureWorkspace(root, "7a", home), { ...opened, phase: "7a", branch: "v2-phase-7a", plan });
  assert.equal(phaseWorkspace(opened.root)?.branch, "v2-phase-7a");

  // A retrospective's branch is not the phase's branch.
  git(opened.root, "switch", "-c", "retro-phase-7a");
  assert.equal(ensureWorkspace(root, "7a", home).branch, "v2-phase-7a");
});
```

- [ ] **Step 2: Run the new tests**

Run in `factory`: `node --test --test-name-pattern='session is recorded|renamed phase' test/deliver.test.ts test/workspace.test.ts`
Expected: the session test fails. The workspace test passes already: it guards behavior the next step must keep.

- [ ] **Step 3: Implement**

- `run.ts`: drop `host` from `SessionLocator` and `recordSession`, and `.agents` and `.codex` from `DELIVERY_FILES`. A blank session is refused with "A delivery session is required".
- `cli.ts`: call `recordSession(root, run, session)` when `GROUNDLY_FACTORY_SESSION` is set.
- `workspace.ts`: replace `phaseBranches` with `phaseBranch(phase: string): string`, returning `v2-phase-<phase>`, and use it wherever the name is built or compared. In `ensureWorkspace`, add the worktree from the local branch if it exists, else create it from `origin/main`. Remove the `legacy` handling and its refusal. Keep the `renamed` logic and reword its comment: "Until a delivery starts, a renamed phase follows its branch to the new name."

- [ ] **Step 4: Run everything**

Run in `factory`: `pnpm check` and `pnpm test`, then `grep -rniE 'codex|\.agents' src test`
Expected: all pass, and the only match is the old record in `retrospective.test.ts`.

- [ ] **Step 5: Commit**

```bash
git add factory && git commit -m "refactor(factory): drop Codex hosts and branches"
```

### Task 4: Codex leaves the repository's tooling

**Files:**
- Delete: `.codex/`, `.agents/`
- Modify: `AGENTS.md`, `.claude/agents/{implementer,ci-fixer,review-fixer,merge-resolver}.md`, `.claude/skills/{phase,deliver,retro}/SKILL.md`, `.claude/skills/review/smoke.md`, `factory/README.md`, `factory/workspace-verification.md`
- Test: `tests/architecture/test_review_suite.py`

- [ ] **Step 1: Change the test**

In `test_review_suite.py`, delete `test_codex_skills_are_links_to_claude_skills`, the `import tomllib` line and the `.codex` assertion in `test_retired_reviewer_names`. Replace `test_review_registrations` with:

```python
def test_review_registrations():
    for role in ROLES:
        _, meta, body = (AGENTS / f"{role}.md").read_text().split("---", 2)
        assert f"name: {role}" in meta.splitlines()
        # Without a model of its own, a reviewer runs on whatever the session uses.
        assert "model: opus" in meta.splitlines(), role
        assert ".claude/skills/review/protocol.md" in body
```

- [ ] **Step 2: Delete the folders**

```bash
git rm -r -q .codex .agents
```

Everything in them is tracked. If a file stays behind, look at it and ask Paul before removing it.

- [ ] **Step 3: Edit the instructions**

| File | Change |
| --- | --- |
| `AGENTS.md`, working rules | "once (Codex `$review`, Claude Code `/review`)" becomes "once (`/review`)". Keep the sentence about dispatching all ten: a test reads it |
| `AGENTS.md`, "Skills and agents" | The paragraph becomes "Skills and agents live in `.claude/`." |
| The four agents | "`.mcp.json`, `.agents`, `.codex` or `factory`" becomes "`.mcp.json` or `factory`" |
| `phase/SKILL.md`, opening | Delete the sentence starting "In Codex, attach". The next one becomes "If you can't launch a session or scope an agent to that checkout, give Paul the exact path and `/phase <id>` to resume from it." |
| `phase/SKILL.md`, "Hand over" | "the exact `/deliver <plan>` or `$deliver <plan>` line" becomes "the exact `/deliver <plan>` line" |
| `deliver/SKILL.md` | "Set `GROUNDLY_FACTORY_HOST` to `codex` or `claude-code` and `GROUNDLY_FACTORY_SESSION` to the host session ID" becomes "Set `GROUNDLY_FACTORY_SESSION` to the session ID" |
| `retro/SKILL.md`, "Transcripts" | "Use the recorded host, original delivery root and session locators. For Claude Code, find" becomes "Use the recorded delivery root and session locators. Find". Delete the sentence starting "For Codex" |
| `review/smoke.md`, step 2 | "In fresh trusted Codex and Claude Code sessions invoke `$review` and `/review` respectively, appending" becomes "In a fresh trusted session invoke `/review`, appending" |
| `factory/README.md`, "Start" | "Run `/phase <id>`." and "Launch Claude Code from that directory and type `/deliver docs/superpowers/plans/<plan>.md`." replace the two-host sentences. The rename sentence becomes "If you rename its branch to `v2-phase-<id>` before delivery starts, run `/phase <id>` again so the factory records the new name." The list of files that control a run ends "`.mcp.json` and `factory`" |
| `factory/README.md`, "After a run" | "`/retro` or `$retro`" becomes "`/retro`" |
| `workspace-verification.md` | "once with Codex and once with the Claude Code surface" becomes "with the Claude Code surface". Step 1 keeps only its Claude Code instructions, and "In each host, test" becomes "Test". Delete the "Codex CLI 0.178.0" result |

- [ ] **Step 4: Check that nothing is left**

```bash
git grep -niE 'codex|\.agents/|\$(phase|deliver|review|retro)\b' -- AGENTS.md CLAUDE.md .claude factory tests/architecture ':!factory/retros'
```

Expected: only the old record in `factory/test/retrospective.test.ts`.

Run: `uv run --locked pytest -q tests/architecture tests/cli/test_skill.py`
Expected: all pass. `test_skill.py` shows Groundly's own Codex support is untouched.

- [ ] **Step 5: Commit**

```bash
git add AGENTS.md .claude factory tests && git commit -m "chore: remove Codex from the development tooling"
```

## After the tasks

Ask Paul before pushing and opening the PR. Then run `/review` on it. Paul merges once the check in Task 1, Step 1 passes. Acceptance 10 of the spec is checked by the next `/retro` of a run that needed a second review.
