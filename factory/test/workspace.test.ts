import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { validateWorkspacePlan } from "../src/run.ts";
import { git } from "../src/git.ts";
import { commonGitDir, ensureWorkspace, findWorkspace, renameWorkspace } from "../src/workspace.ts";

test("phases share Git objects while keeping drafts and run directories separate", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory worktrees "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-m", "base");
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
  const b = ensureWorkspace(root, "6c", home);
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
    writeFileSync(join(checkout, plan), "test");
  }
  git(a.root, "add", plan);
  git(a.root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "Phase plan");
  assert.doesNotThrow(() => validateWorkspacePlan(a.root, plan));
  assert.throws(() => validateWorkspacePlan(root, plan), /Open this plan in its phase workspace/);
});
