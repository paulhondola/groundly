import { DatabaseSync } from "node:sqlite";
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { registerPhasePlan, validateWorkspacePlan } from "../src/run.ts";
import { git } from "../src/git.ts";
import { commonGitDir, ensureWorkspace, findWorkspace, renameWorkspace } from "../src/workspace.ts";

test("phases share Git objects while keeping drafts and run directories separate", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory worktrees "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  const planBody = "### Task 1: Task\n\n- [ ] Work\n";
  const inherited = "docs/superpowers/plans/inherited.md";
  mkdirSync(join(root, "docs/superpowers/plans"), { recursive: true });
  writeFileSync(join(root, inherited), planBody);
  git(root, "add", inherited);
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "base");
  git(root, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(root, "origin"));
  git(root, "push", "origin", "main");
  writeFileSync(join(root, "draft"), "primary");
  const home = join(root, "worktree home");
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const command = () => promisify(execFile)(process.execPath, [cli, "workspace", "6b", "--home", home], { cwd: root });
  const [first, second] = await Promise.all([command(), command()]);
  const a = JSON.parse(first.stdout);
  assert.deepEqual(a, JSON.parse(second.stdout));
  assert.equal(a.branch, "v2-phase-6b");
  assert.equal(a.root, realpathSync(join(home, "6b")));
  const stalled = new DatabaseSync(join(commonGitDir(root), "groundly-delivery", "phase-locks", "6b.sqlite"));
  stalled.exec("BEGIN IMMEDIATE");
  const b = (() => {
    try {
      return ensureWorkspace(root, "6c", home);
    } finally {
      stalled.close();
    }
  })();
  assert.notEqual(a.gitDir, b.gitDir);
  assert.equal(commonGitDir(a.root), commonGitDir(b.root));
  assert.equal(ensureWorkspace(root, "6b", home).root, a.root);
  writeFileSync(join(a.root, "draft"), "phase");
  assert.throws(() => renameWorkspace(a.root, "6c"), /6c/);
  assert.equal(renameWorkspace(a.root, "6b-first").root, a.root);
  assert.equal(findWorkspace(b.root, "6b-first")?.root, a.root);
  assert.equal(findWorkspace(root, "6b"), null);
  assert.equal(readFileSync(join(root, "draft"), "utf8"), "primary");
  assert.equal(readFileSync(join(a.root, "draft"), "utf8"), "phase");
  assert.equal(git(root, "branch", "--show-current"), "main");
  const plan = "docs/superpowers/plans/test.md";
  for (const checkout of [root, a.root]) {
    mkdirSync(join(checkout, "docs/superpowers/plans"), { recursive: true });
    writeFileSync(join(checkout, plan), planBody);
  }
  git(a.root, "add", plan);
  git(a.root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "Phase plan");
  assert.throws(() => validateWorkspacePlan(a.root, inherited), /Finish the \/phase handoff/);
  assert.throws(() => registerPhasePlan(a.root, inherited), /added or edited/);
  registerPhasePlan(a.root, plan);
  assert.doesNotThrow(() => validateWorkspacePlan(a.root, plan));
  assert.throws(() => validateWorkspacePlan(a.root, inherited), /registered for/);
  assert.throws(() => validateWorkspacePlan(root, plan), /Open this plan in its phase workspace/);
});
