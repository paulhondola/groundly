import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";

import { acquireClaim, currentClaim, releaseClaim } from "../src/claim.ts";
import { git } from "../src/git.ts";
import { openHere } from "../src/here.ts";
import { validateWorkspacePlan } from "../src/run.ts";
import { requireSessionHere } from "../src/session.ts";
import { bindWorkspacePlan, ensureWorkspace, findWorkspace, phaseWorkspace, stateDirectory } from "../src/workspace.ts";

const PLAN = "docs/superpowers/plans/test.md";

function fixture(t: TestContext) {
  const base = realpathSync(mkdtempSync(join(tmpdir(), "factory-here-")));
  t.after(() => rmSync(base, { recursive: true, force: true }));
  const main = join(base, "main");
  mkdirSync(main);
  git(main, "init", "-b", "main");
  git(main, "config", "user.name", "Test");
  git(main, "config", "user.email", "t@example.invalid");
  git(main, "config", "commit.gpgsign", "false");
  git(main, "commit", "--allow-empty", "-m", "base");
  git(base, "init", "--bare", "origin");
  git(main, "remote", "add", "origin", join(base, "origin"));
  git(main, "push", "origin", "main");
  const thread = join(base, "thread");
  git(main, "worktree", "add", "-b", "claude/thread", thread);
  const planned = () => {
    const old = ensureWorkspace(main, "8", join(base, "home"));
    mkdirSync(join(old.root, PLAN, ".."), { recursive: true });
    writeFileSync(join(old.root, PLAN), "### Task 1: Task\n\n- [ ] Work\n");
    git(old.root, "add", ".");
    git(old.root, "commit", "-m", "Plan");
    bindWorkspacePlan(old.root, PLAN);
    return old;
  };
  return { base, main, thread, planned };
}

test("a new phase starts on its own branch in the thread's worktree", (t) => {
  const { main, thread } = fixture(t);
  assert.throws(() => openHere(main, "8"), /main checkout/);
  const opened = openHere(thread, "8");
  assert.equal(opened.root, thread);
  assert.equal(git(thread, "branch", "--show-current"), "v2-phase-8");
  assert.equal(phaseWorkspace(thread)?.here, true);
  assert.deepEqual(openHere(thread, "8").branch, opened.branch);
  assert.throws(() => openHere(thread, "9"), /already belongs to phase 8/);
  // Binding the plan keeps the mark that holds the merge for Paul.
  assert.equal(bindWorkspacePlan(thread, PLAN).here, true);
  assert.equal(phaseWorkspace(thread)?.here, true);
});

test("an approved plan moves to the thread, and only the thread's session can deliver it", (t) => {
  const { base, thread, planned } = fixture(t);
  const old = planned();
  const projects = join(base, "projects");
  mkdirSync(join(projects, "one"), { recursive: true });
  for (const [id, cwd] of [["thread", thread], ["old", old.root]]) {
    writeFileSync(join(projects, "one", `${id}.jsonl`), JSON.stringify({ cwd }) + "\n");
  }
  writeFileSync(join(stateDirectory(old.root), "kept"), "");
  assert.throws(() => requireSessionHere(old.root, "thread", projects), /started in/);

  openHere(thread, "8");
  assert.equal(findWorkspace(old.root, "8")?.root, thread);
  assert.equal(phaseWorkspace(old.root), null);
  assert.equal(git(old.root, "branch", "--show-current"), "");
  assert.equal(currentClaim(old.root), undefined);
  assert.doesNotThrow(() => validateWorkspacePlan(thread, PLAN));
  requireSessionHere(thread, "thread", projects);
  assert.throws(() => requireSessionHere(thread, "old", projects), /started in/);
});

test("a plan someone is working on doesn't move, and nothing changes", (t) => {
  const { thread, planned } = fixture(t);
  const old = planned();
  const refused = (reason: RegExp) => {
    assert.throws(() => openHere(thread, "8"), reason);
    assert.equal(git(old.root, "branch", "--show-current"), "v2-phase-8");
    assert.equal(git(thread, "branch", "--show-current"), "claude/thread");
    assert.equal(phaseWorkspace(old.root)?.plan, PLAN);
    assert.equal(phaseWorkspace(thread), null);
  };
  const claim = acquireClaim(old.root, "phase", "someone");
  refused(/session someone/);
  releaseClaim(old.root, claim.token);

  const draft = join(old.root, "draft");
  writeFileSync(draft, "");
  refused(/uncommitted changes/);
  rmSync(draft);

  const run = join(stateDirectory(old.root), "run.json");
  writeFileSync(run, "{}");
  refused(/already started/);
  rmSync(run);

  writeFileSync(join(thread, "draft"), "");
  refused(/This worktree has uncommitted changes/);
  git(thread, "add", ".");
  git(thread, "commit", "-m", "Other work");
  refused(/commits that aren't on main/);
});
