# Factory Waves Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One session delivers up to three approved plans at once: a coordinator, one lead agent per phase, and today's workers under each lead.

**Architecture:** The delivery script stays the judge and learns to take `main` in before landing (`deliver update`), reusing the landing's merge check. Everything else is instructions: a new `/wave` skill, a new `phase-lead` agent that follows the existing deliver skill, and small edits to the skills and agents around it.

**Tech Stack:** TypeScript run directly by Node 26 (`node:test`), Python 3.11+ with pytest, Markdown skills.

**Spec:** [2026-12-23-factory-wave-design.md](../specs/2026-12-23-factory-wave-design.md)

## Global Constraints

- Build on [PR 79](https://github.com/paulhondola/groundly/pull/79), merged as `76bea87a`, and on the plan for [work that can wait](2026-12-23-factory-later.md), which is built first on this branch and edits the same files. Names here were read at `f7d991de`. Tasks 1 to 3 were tried in a throwaway copy of it on 23 December, where every test here passed.
- This changes delivery files, so it can't run through `/deliver`. It is one ordinary branch, `factory-wave`, and one PR for both plans, reviewed with `/review`. Paul merges it, with no delivery running.
- Script changes (Tasks 1 to 3) and instructions (Tasks 4 to 6) go in separate commits. Tasks 1 to 3 also help a single `/deliver`.
- `/deliver <plan>` typed in a phase worktree must keep working without a wave.
- No new dependencies and no new source file in `factory/src`. Run records written before this must still load.
- Comments state intent, never history.
- `pnpm test` in `factory` takes about 4 minutes. Use `node --test --test-name-pattern "<name>" test/deliver.test.ts` while working, and the full suite once at the end of each script task.

## Review Focus

- `main` moves again while a resolver works: the recorded merge is accepted, and the next `update` takes the rest (Task 2).
- `main` changed this phase's own plan: Paul is asked, and nothing continues on the changed plan (Task 2).
- The session ends between Git's merge and the script accepting it, and that merge brought new factory files: `start` resumes instead of refusing (Task 2).
- A blocker was waived before `main` was taken in: the PR still waits for Paul (Task 2).
- Paul types `/deliver` in the main checkout while no wave runs: it still stops and names the right folder (Task 4).

---

### Task 1: The session check judges where a session started

**Files:**
- Modify: `factory/src/session.ts` (`sessionFolder`, `requireSessionHere`)
- Test: `factory/test/claim.test.ts` ("a delivery refuses a session started in another worktree")

**Interfaces:**
- Produces: `requireSessionHere(root, session?, projects?)`, signature unchanged. It accepts a session whose first recorded folder is in the main checkout. Otherwise it judges the last recorded folder, as before.

- [ ] **Step 1: Prepare the branch**

The other plan's tasks are committed. Merge `origin/main` if it moved. Compare what changed since this plan was written (`git diff f7d991de HEAD -- factory/src .claude/skills .claude/agents`) and correct the plan first where it no longer fits.

- [ ] **Step 2: Write the failing test**

In that test, after `session("main", main);` add the coordinator, whose shell went into another phase, and include it in the accepted list:

```ts
  session("coordinator", main, `${other}/apps`);
```
```ts
  for (const id of ["right", "main", "coordinator", "unknown", ""]) requireSessionHere(phase, id, projects);
```

`"wrong"` (started in `phase`, now in `other`) must still be refused. Correct the comment above `session`: the last folder counts, except for a session that started in the main checkout.

- [ ] **Step 3: Run it.** `node --test test/claim.test.ts` in `factory`. Expected: FAIL with "This session was started in …/other".

- [ ] **Step 4: Implement.** Return the first and the last recorded `cwd` from the transcript, skipping lines that don't parse. Map each to its worktree with the existing deepest-match rule. A folder in no registered worktree still passes.

- [ ] **Step 5: Run it again.** Expected: PASS. Then `pnpm check`.

- [ ] **Step 6: Commit** as `fix(factory): judge a session in the main checkout by where it started`.

### Task 2: `deliver update` takes `main` in before landing

**Files:**
- Modify: `factory/src/run.ts` (`Run`, `Next`, `needsAcceptance`, `start`, `status`)
- Modify: `factory/src/land.ts` (split `acceptMerge` and the merge attempt in `land`, add `update`)
- Modify: `factory/src/cli.ts` (command and usage line)
- Test: `factory/test/deliver.test.ts`

**Interfaces:**
- Produces: `update(root: string): Status` in `land.ts`, run as `deliver update` under the writing claim.
- Produces: on `Run`, `update?: { target: string; conflicts: string[] }` while a resolver works, and `resolved?: string[]`, the accepted merge commits whose conflict an agent resolved. `Status` shows `resolved` too. Task 3 reads it.
- Produces: `status().next` can be `{ step: "update" }`, and `{ step: "resolve", target, conflicts }` now also appears before landing.

**Behavior**

| State, with no `landing` | `status` | `update` |
| --- | --- | --- |
| Clean, at the run's head, `main` contained | As today | Changes nothing, returns the status |
| Clean, at the run's head, `main` ahead, clean merge without a database clash | As today | Merges, proves the tree is Git's own, accepts |
| The same with a conflict or a database clash | As today | Restores the checkout, saves `update`, returns `resolve` |
| `update` saved, still at the run's head | `resolve` | Returns the same `resolve` |
| `HEAD` merges a commit of `origin/main` onto the run's head | `update` | Accepts or refuses it by the landing's rules, and refuses a merge that changes the plan or its boxes |
| Any other new merge | `ask`, as today | Refuses |

- [ ] **Step 1: Write the failing tests**

After `resolve` and before the landing's conflict tests, add a helper and these tests. Import `update` from `../src/land.ts`. `resolve(f, ref)`, `migrated`, `reviewed`, `readied`, `schema` and `DB` exist.

```ts
// A run between its two tasks, whose first task added a file that main then adds too.
function midway(t: TestContext) {
  const f = started(t);
  f.commit("First", { [PLAN_PATH]: marked("xx "), "shared file.txt": "branch\n" });
  task(f.root, 1);
  f.pushMain({ "shared file.txt": "main\n" });
  return f;
}
const second = { step: "task", task: 2, title: "Second" };

test("update takes main in between tasks", (t) => {
  const f = started(t);
  f.commit("First", { [PLAN_PATH]: marked("xx ") });
  task(f.root, 1);
  const before = f.head();
  f.pushMain({ "factory/tool.ts": "changed on main\n" });
  assert.deepEqual(update(f.root).next, second);
  const run = recorded(f.root);
  assert.equal(run.head, f.head());
  assert.equal(run.base, f.git("rev-parse", "origin/main"));
  assert.deepEqual(f.git("rev-list", "--parents", "-1", "HEAD").split(" ").slice(1), [before, run.base]);
  assert.equal(run.resolved, undefined);
  assert.deepEqual(update(f.root).next, second); // Nothing left to take in.
  assert.equal(recorded(f.root).head, run.head);
});

test("a conflict before landing goes to a resolver, also in a new session", (t) => {
  const f = midway(t);
  const before = f.head();
  const step = { step: "resolve", target: f.git("rev-parse", "origin/main"), conflicts: ["shared file.txt"] };
  assert.deepEqual(update(f.root).next, step);
  assert.equal(f.head(), before);
  assert.equal(f.git("status", "--porcelain"), "");
  start(f.root, PLAN_PATH);
  assert.deepEqual(nextStep(f.root), step);
  resolve(f);
  assert.deepEqual(nextStep(f.root), { step: "update" });
  assert.deepEqual(update(f.root).next, second);
  assert.equal(recorded(f.root).update, undefined);
  assert.deepEqual(recorded(f.root).resolved, [f.head()]);
});

test("main moving while a resolver works before landing needs one more update", (t) => {
  const f = midway(t);
  const target = f.git("rev-parse", "origin/main");
  update(f.root);
  f.pushMain({ "later.txt": "x\n" });
  resolve(f, target);
  assert.deepEqual(update(f.root).next, second);
  assert.equal(recorded(f.root).base, target);
  update(f.root);
  assert.equal(recorded(f.root).base, f.git("rev-parse", "origin/main"));
});

test("an update interrupted after Git's merge continues", (t) => {
  const f = started(t);
  f.pushMain({ "factory/tool.ts": "changed on main\n" });
  f.git("merge", "--no-edit", "origin/main");
  start(f.root, PLAN_PATH);
  assert.deepEqual(nextStep(f.root), { step: "update" });
  assert.equal(update(f.root).next.step, "task");
});

test("an interrupted update continues although main moved again", (t) => {
  const f = started(t);
  f.pushMain({ "a.txt": "x\n" });
  const target = f.git("rev-parse", "origin/main");
  f.git("merge", "--no-edit", "origin/main");
  f.pushMain({ "later.txt": "x\n" });
  assert.equal(update(f.root).next.step, "task");
  assert.equal(recorded(f.root).base, target);
  update(f.root);
  assert.equal(recorded(f.root).base, f.git("rev-parse", "origin/main"));
});

test("a plan that main changed goes to Paul", (t) => {
  const f = started(t);
  f.pushMain({ [PLAN_PATH]: "# Other\n" });
  assert.equal(update(f.root).next.step, "resolve");
  spawnSync("git", ["merge", "origin/main"], { cwd: f.root });
  f.commit("Merge main", { [PLAN_PATH]: PLAN.replace("Second", "Other") });
  assert.equal(nextStep(f.root)?.step, "ask");
});

test("an update asks for a full review and keeps waivers", async (t) => {
  const f = await reviewed(t);
  const waived: Finding = { ...blocker, waived: "Paul: by design" };
  review(f.root, reviewReport(f, { findings: [waived, advice] }));
  f.pushMain({ "other.txt": "from main\n" });
  assert.equal(update(f.root).next.step, "publish");
  const run = recorded(f.root);
  assert.equal(run.review?.head, "");
  assert.deepEqual(run.review?.findings, [waived, advice]);
  assert.deepEqual(run.rounds.review.heads, []);
});

test("a database version main also changed goes to a resolver before landing", async (t) => {
  const f = await migrated(t);
  const before = f.head();
  f.pushMain({ [DB]: schema(4, "b") });
  const target = f.git("rev-parse", "origin/main");
  assert.deepEqual(update(f.root).next, { step: "resolve", target, conflicts: [DB] });
  f.git("merge", "--no-edit", "origin/main");
  assert.throws(() => update(f.root), /needs a SCHEMA_VERSION above main's/);
  f.git("reset", "-q", "--hard", before);
  f.git("merge", "--no-commit", "origin/main");
  f.commit("Merge main", { [DB]: schema(5, "b") });
  assert.equal(update(f.root).next.step, "publish");
});

test("update refuses", async (t) => {
  const refuses = (name: string, pattern: RegExp, make: (t: TestContext) => Fixture | Promise<Fixture>) =>
    t.test(name, async (t) => {
      const f = await make(t);
      const before = recorded(f.root);
      assert.throws(() => update(f.root), pattern);
      assert.deepEqual(recorded(f.root), before);
    });
  await refuses("while landing", /landing/i, (t) => readied(t));
  await refuses("uncommitted changes", /uncommitted/i, (t) => { const f = started(t); f.write("left.txt", "x"); return f; });
  await refuses("unaccepted commits", /isn't the expected merge of main/, (t) => { const f = started(t); f.commit("Code", { "a.py": "a\n" }); return f; });
  await refuses("a merge that isn't Git's own", /differs from Git's own merge/, (t) => {
    const f = started(t);
    f.pushMain({ "other.txt": "from main\n" });
    f.git("merge", "--no-commit", "origin/main");
    f.commit("Merge with an extra change", { "extra.txt": "from neither side\n" });
    return f;
  });
  await refuses("a resolver that merged another commit", /isn't the expected merge of main/, (t) => {
    const f = midway(t);
    update(f.root);
    f.pushMain({ "later.txt": "x\n" });
    resolve(f);
    return f;
  });
  await refuses("a resolver that ticked a task", /changes the plan or its boxes/, (t) => {
    const f = midway(t);
    update(f.root);
    spawnSync("git", ["merge", "origin/main"], { cwd: f.root });
    f.commit("Merge main", { "shared file.txt": "both\n", [PLAN_PATH]: marked("xxx") });
    return f;
  });
});
```

Change the existing test "merging main needs acceptance" to the new rule. It merges a side branch instead of `main` (`git switch -c side main`, one commit, back, `git merge --no-edit side`) and keeps its assertions that `start` refuses with `/merge/i` and that `--accept` works. Rename it "merging another branch needs acceptance".

- [ ] **Step 2: Run them.** `node --test test/deliver.test.ts`. Expected: FAIL, `update` isn't exported.

- [ ] **Step 3: Implement in `run.ts`**

- One exported helper returns the commit of `origin/main` that `HEAD` merges onto the run's head (exactly two parents), or null.
- `needsAcceptance` compares the plan first, as today, then ignores such a merge.
- `start` without `--accept` skips `checkFiles` for such a merge, because the old base would blame the branch for `main`'s files. `update` and `land` check it against the new base.
- `status`, with no `landing` and after `needsAcceptance`: such a merge gives `update`, and a saved `update` at the run's head gives `resolve`. Both come before the task steps.
- `start --accept` clears a saved `update`. If one was saved and the accepted commits include a merge, it adds that merge to `resolved`.

- [ ] **Step 4: Implement in `land.ts` and `cli.ts`**

- Split what `land` has, without changing its behavior or messages: one function checks the merge at `HEAD` against a given target and returns the new `head` and `base`. `land` passes `resolving` or the fetched commit. `update` passes its saved target, or else the commit `HEAD` merges, or else the fetched commit. Another tries the merge and returns the conflicted paths, or null after a clean one.
- `update` uses both. On acceptance it saves the new `head` and `base`, removes `update`, adds the merge to `resolved` if an agent resolved a conflict, and sets an existing review's `head` to `""`, the mark `start --accept` uses for "full review due".
- The refusal while landing says to use `deliver land`.

- [ ] **Step 5: Run the tests.** The new tests and every landing test pass, the latter unchanged. Then `pnpm check` and `pnpm test`.

- [ ] **Step 6: Commit** as `feat(factory): take main in before landing`.

### Task 3: `ready` leaves conflicts to landing

**Files:**
- Modify: `factory/src/github.ts` (`ready`)
- Test: `factory/test/deliver.test.ts`

**Interfaces:**
- Consumes: `run.resolved` from Task 2.
- Produces: `ready` accepts `mergeable` `MERGEABLE` and `CONFLICTING`, and still refuses `UNKNOWN`. With a non-empty `run.resolved` the new `landing` has `hold: "conflict resolved by an agent"`.

- [ ] **Step 1: Write the failing tests**

- In "ready refuses", remove the row `"conflict"`.
- Replace "ready refuses a database version main also changed" with "ready leaves a database version main also changed to landing": the same setup, then `await ready(f.root, noWait)` and `assert.deepEqual(land(f.root).next, { step: "resolve", target: f.git("rev-parse", "origin/main"), conflicts: [DB] })`.
- Give `conflicting` an option `{ early = false }` that calls `pushMain` before `ready` and answers `pr list` with `mergeable: "CONFLICTING"`.

```ts
test("a conflict that appears after the review is settled while landing", async (t) => {
  const f = await conflicting(t, { early: true });
  assert.equal(recorded(f.root).landing?.reviewed, f.head());
  assert.deepEqual(land(f.root).next,
    { step: "resolve", target: f.git("rev-parse", "origin/main"), conflicts: ["shared file.txt"] });
});

test("a conflict an agent resolved before landing leaves the merge to Paul", async (t) => {
  const f = midway(t);
  update(f.root);
  resolve(f);
  update(f.root);
  f.commit("Second", { [PLAN_PATH]: marked("xxx") });
  task(f.root, 2);
  f.gh.reply("pr list", [pr(f.head())]);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  review(f.root, reviewReport(f));
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  await ready(f.root, noWait);
  const held = { step: "held", reason: "conflict resolved by an agent", blockers: [] };
  assert.deepEqual(nextStep(f.root), held);
  assert.deepEqual(land(f.root).next, held);
  assert.deepEqual(mergeCalls(f.gh), []);
});
```

- [ ] **Step 2: Run them.** Expected: FAIL with "The PR conflicts with main", "main also changed the database", and `land` instead of `held`.

- [ ] **Step 3: Implement.** Refuse only `UNKNOWN`, with its message. Set `hold` when `run.resolved` has entries. Remove the refusal for a clash with `main` and its unused import. `openPhaseClashes` stays.

- [ ] **Step 4: Run** `pnpm check` and `pnpm test`. Expected: PASS.

- [ ] **Step 5: Commit** as `feat(factory): let landing settle a conflict that appears after the review`.

### Task 4: The existing instructions know about waves

**Files:**
- Modify: `.claude/skills/deliver/SKILL.md`, `.claude/skills/phase/SKILL.md`, `.claude/skills/retro/SKILL.md`
- Modify: `.claude/agents/merge-resolver.md`, `.claude/agents/plan-checker.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Consumes: the steps `update` and `resolve` from Task 2.
- Produces: the plan header line ``**Lands after:** `<phase>`, `<phase>` ``, which Task 5's coordinator reads.

- [ ] **Step 1: Write the failing tests.** Add `"update"` to `STEPS`. Add:

```python
def test_taking_main_in_before_landing_is_the_scripts_step():
    deliver = (ROOT / ".claude/skills/deliver/SKILL.md").read_text()
    rows = {line.split("`")[1]: line for line in deliver.splitlines() if line.startswith("| `")}
    assert "`conflicted`" in rows["ci"] and "`deliver update`" in rows["ci"]
    assert "`deliver update`" in rows["resolve"] and "`deliver land`" in rows["resolve"]
    # Typing /deliver in the main checkout still stops. Only a wave's lead works from there.
    assert "yours to catch" in deliver and "`phase-lead`" in deliver


def test_a_plan_can_name_the_phases_it_lands_after():
    phase = (ROOT / ".claude/skills/phase/SKILL.md").read_text()
    assert "**Lands after:**" in phase
    assert "`/wave <plan>`" in phase
```

- [ ] **Step 2: Run** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: FAIL.

- [ ] **Step 3: Edit the deliver skill**

- After "A session started in the main checkout is yours to catch": the one exception is a `phase-lead` agent that a `/wave` started. It works from there and follows its own file where the two differ.
- `ci` row: on `conflicted`, run `deliver update`, or `deliver land` when `status` shows a `landing`. `missing` and `pending` still go to Paul.
- `resolve` row: after the resolver, run `deliver land`, or `deliver update` when `status` shows no `landing`.
- New `update` row: run `deliver update`. If it refuses, ask Paul.
- `held` row: for each merge in `resolved`, also show `git show --remerge-diff <merge>`.
- New short section, "Taking `main` in": fix open blockers first, because an update needs a full review again. `deliver update` is used at a plan gate that names another phase, and on `conflicted`. While tasks are left, a `plan-checker` then compares the remaining tasks with the merged code, and any problem goes to Paul before the next task. An agreed plan change is committed alone, read by one `plan-checker` and accepted with `deliver start <plan> --accept`.
- Late rounds: they apply once `rounds.review.heads` in `status` has two entries, instead of "from the third review on". A full review caused by taking `main` in doesn't count.
- The rule "Never edit … the plan beyond that one line" also allows a plan change Paul agreed to there.

- [ ] **Step 4: Edit the others**

- `phase`: the header line and its meaning. A task that needs another phase's code comes last, behind a gate that names the phase and says that `main` is taken in there. That phase is also on the header line. The handover offers `/wave <plan>`, typed in the main checkout, beside `/deliver <plan>`.
- `merge-resolver`: it may be started before landing, and before a run begins with a `target` and no conflicts. It then merges and commits in the same way. If `MERGE_HEAD` already is `target`, it skips the merge command and finishes that merge. If it is another commit, it returns `blocked`.
- `plan-checker`: when it gets a commit and a first open task, it checks only the remaining tasks against the code at that commit.
- `retro`: in a wave the recorded session is shared. Open `~/.claude/projects/*/<session>/subagents/`, take the agents whose `.meta.json` has `agentType` `phase-lead` and the description `Deliver <phase>`, then those whose `parentAgentId` is one of these. A phase can have had several leads. The phase's lead and workers must have stopped, not the whole session. Report the coordinator's own tokens once, for the wave.

- [ ] **Step 5: Run the architecture tests.** `uv run --locked pytest tests/architecture -q`. Expected: PASS.

- [ ] **Step 6: Commit** as `docs(factory): prepare the delivery instructions for waves`.

### Task 5: The coordinator and the lead

**Files:**
- Create: `.claude/skills/wave/SKILL.md`
- Create: `.claude/agents/phase-lead.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Consumes: `deliver locate`, `status`, `update`, `land`, and the `**Lands after:**` line.
- Produces: the returns `question`, `waiting`, `ready-to-land`, `held`, `done`, `stopped`, spelled the same in both files.

- [ ] **Step 1: Write the failing test**

```python
RETURNS = ("question", "waiting", "ready-to-land", "held", "done", "stopped")


def test_a_wave_is_started_by_a_person_and_its_leads_run_on_opus():
    _, meta, wave = (ROOT / ".claude/skills/wave/SKILL.md").read_text().split("---", 2)
    assert "disable-model-invocation: true" in meta.splitlines()
    assert "model: opus" in meta.splitlines()
    _, meta, lead = (ROOT / ".claude/agents/phase-lead.md").read_text().split("---", 2)
    assert {"name: phase-lead", "model: opus", "effort: high"} <= set(meta.splitlines())
    # A lead starts the workers, so it is the one delivery agent that keeps the Agent tool.
    assert "disallowedTools" not in meta
    for word in RETURNS:
        assert f"`{word}`" in wave and f"`{word}`" in lead, word
    assert ".claude/skills/deliver/SKILL.md" in lead
    assert "git push origin <branch>" in lead
```

- [ ] **Step 2: Run it.** Expected: FAIL, the files don't exist.

- [ ] **Step 3: Write `phase-lead.md`** from the spec's sections "The lead", "What a lead returns", "Taking `main` in before landing" and "Tests". Also state:

- Its input: plan, absolute phase root, branch, main checkout path, and any answers already given.
- It runs the script as `cd <phase root> && node <main checkout>/factory/src/cli.ts <command>`, so an older phase branch works and every lead uses the same version.
- First steps: check the root and branch, claim, run `deliver status`.
  - **A run exists:** `deliver start <plan>` and follow `status`. Never merge outside the script's steps.
  - **No run yet:** if the branch lacks `origin/main`, a `merge-resolver` takes it in and a `plan-checker` compares the plan with the merged code. A resolved conflict or a plan problem is a `question`. Then `deliver start <plan>`. Answers given before the start are saved with `deliver note` right after it.
- On a refused claim it returns `stopped` with the owner. It uses `claim recover` only when the coordinator allows it.
- A `git merge` in progress in the checkout (`MERGE_HEAD` exists) belongs to a resolver that stopped. A new `merge-resolver` finishes it.
- One return per reply, first line `<phase>: <word>`. Waiting for its own background command is not a return.

- [ ] **Step 4: Write the `/wave` skill** from the spec's sections "`/wave`", "What a lead returns", "Held phases", "Updates", "Order" and "When something goes wrong". Also state:

- Every command for a phase runs in a subshell, `(cd <phase root> && …)`, so the coordinator's own folder never moves.
- The workspaces come from `git worktree list --porcelain`. The phase's own name is in `workspace current`.
- The model check of the deliver skill, before the first step and after every resume.
- The wait for a held PR: one background command per PR, `until [ "$(gh pr view <n> --json state -q .state)" != OPEN ]; do sleep 300; done`. A failed `gh` call must not end it as merged: the coordinator reads the state again when it wakes.
- After each return, the main checkout is still on the noted commit and clean.
- Every return ends that lead's turn to land.

- [ ] **Step 5: Run the architecture tests.** Expected: PASS.

- [ ] **Step 6: Commit** as `feat(factory): coordinate several deliveries from one session`.

### Task 6: Documentation

**Files:**
- Modify: `factory/README.md`, `AGENTS.md`, `factory/workspace-verification.md`
- Modify: `docs/superpowers/specs/2026-12-21-factory-landing-design.md`, `docs/superpowers/specs/2026-12-16-deliver-orchestrator-design.md`

- [ ] **Step 1: Edit.** README: a `/wave <plan> [<plan> ...]` row, a short "Several phases at once" section (start it in the main checkout, leave that checkout alone meanwhile, `/deliver` is the fallback), and `deliver update` under "During a run" and in the `src/land.ts` row. `AGENTS.md`: `/wave` in the `factory` row. The two designs: one line each that points to the wave design, and in the landing design that it reverses the decision against a coordinator. Runbook: a "Wave rehearsal" section with the fixture, the three plans and the nine steps from the spec.
- [ ] **Step 2: Run** `uv run --locked pytest tests/architecture -q` and `uv run --locked ruff format --check .`. Expected: PASS.
- [ ] **Step 3: Commit** as `docs(factory): describe waves`.

### Task 7: Rehearsal

**Gate:** Paul starts this, because only they can type `/wave`. It uses their Claude quota.

- [ ] **Step 1: Prepare** the fixture from the runbook, with `GROUNDLY_WORKSPACE_HOME` unset, the `gh` stand-in, and three plans of two small tasks each, registered with `workspace plan`. The second has ``**Lands after:**`` the first, changes the same lines in its first task, and has a gated last task. One plan's change fails CI once in the stand-in. Give Paul the folder and two lines: `/wave` with the first two plans, and `/wave` with the third for after the first has merged.
- [ ] **Step 2: Record** the spec's nine steps in the runbook: the version, what happened, and whether the design holds. Also try `/wave` from a worktree and from a main checkout with an uncommitted file (acceptance 1), run one plan with a plain `/deliver` on the same fixture (acceptance 4), and resume the wave once in a new session, so the old claims have to be recovered.
- [ ] **Step 3: Decide.** Steps 2, 3, 6 and 8 must pass. If one fails without a small fix, the commits of Tasks 4 to 6 are reverted, and waves run as one `/deliver` session per phase. The rest still merges.
- [ ] **Step 4: Commit** the record as `docs(factory): record the wave rehearsal`, then open the PR and run `/review` on it.
