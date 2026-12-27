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
import { bindWorkspacePlan, commonGitDir, defaultWorkspaceHome, ensureWorkspace, findWorkspace, phaseWorkspace, renameWorkspace, stateDirectory } from "../src/workspace.ts";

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
  const command = () => promisify(execFile)(process.execPath, [cli, "workspace", "feat/6b", "--home", home], { cwd: root });
  const [first, second] = await Promise.all([command(), command()]);
  const a = JSON.parse(first.stdout);
  assert.deepEqual(a, JSON.parse(second.stdout));
  assert.equal(a.branch, "feat/6b");
  assert.equal(a.root, realpathSync(join(home, "6b")));
  const stalled = new DatabaseSync(join(commonGitDir(root), "groundly-delivery", "phase-locks", "6b.sqlite"));
  stalled.exec("BEGIN IMMEDIATE");
  const b = (() => {
    try {
      return ensureWorkspace(root, "feat/6c", home);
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
  const checked = git(a.root, "rev-parse", "HEAD");
  assert.throws(() => registerPhasePlan(a.root, inherited, checked), /added or edited/);
  const spec = "docs/superpowers/specs/test-design.md";
  const edit = (path: string, body: string) => {
    mkdirSync(join(a.root, path, ".."), { recursive: true });
    writeFileSync(join(a.root, path), body);
    git(a.root, "add", path);
    git(a.root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", `Edit ${path}`);
    return git(a.root, "rev-parse", "HEAD");
  };
  const specChanged = edit(spec, "# Design\n");
  assert.throws(() => registerPhasePlan(a.root, plan, checked), /test-design\.md changed after the plan check/);
  const planChanged = edit(plan, `${planBody}\nA late fix.\n`);
  assert.throws(() => registerPhasePlan(a.root, plan, specChanged), /test\.md changed after the plan check/);
  assert.throws(() => registerPhasePlan(a.root, plan, "no-such-commit"), /no-such-commit/);
  edit("notes.md", "Unrelated\n");
  registerPhasePlan(a.root, plan, planChanged);
  assert.doesNotThrow(() => validateWorkspacePlan(a.root, plan));
  assert.throws(() => validateWorkspacePlan(a.root, inherited), /registered for/);
  assert.throws(() => validateWorkspacePlan(root, plan), /Open this plan in its phase workspace/);
});

test("a renamed phase follows its branch to the new name until delivery starts", (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory renamed "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-m", "base");
  git(root, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(root, "origin"));
  git(root, "push", "origin", "main");
  git(root, "branch", "v2-phase-7"); // A phase opens on its branch when it already exists.
  const home = join(root, "home");
  const opened = ensureWorkspace(root, "feat/7", home);
  assert.equal(opened.branch, "v2-phase-7");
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

  git(opened.root, "branch", "-m", "feat/7a");
  assert.equal(ensureWorkspace(root, "7a", home).branch, "feat/7a");
  assert.throws(() => ensureWorkspace(root, "fix/7a", home), /Phase 7a is on branch feat\/7a/);

  // A retrospective's branch is not the phase's branch.
  git(opened.root, "switch", "-c", "retro-phase-7a");
  assert.equal(ensureWorkspace(root, "7a", home).branch, "feat/7a");
});

test("opening a phase installs lefthook hooks when lefthook.yml is present", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "factory-lefthook-"));
  const oldPath = process.env.PATH;
  t.after(() => { process.env.PATH = oldPath; rmSync(dir, { recursive: true, force: true }); });
  const root = join(dir, "repo");
  mkdirSync(root);
  git(root, "init", "-b", "main");
  writeFileSync(join(root, "lefthook.yml"), "pre-commit:\n  jobs:\n    - name: staged-diff\n      run: git diff --cached --check\n");
  git(root, "add", "lefthook.yml");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "base");
  git(dir, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(dir, "origin"));
  git(root, "push", "origin", "main");
  const bin = join(dir, "bin");
  mkdirSync(bin);
  const hook = join(commonGitDir(root), "hooks", "pre-commit");
  writeFileSync(join(bin, "lefthook"), `#!${process.execPath}
const fs = require("node:fs");
if (process.argv[2] !== "install") process.exit(1);
fs.mkdirSync(${JSON.stringify(join(commonGitDir(root), "hooks"))}, { recursive: true });
fs.writeFileSync(${JSON.stringify(hook)}, "#!/bin/sh\\n# lefthook\\n", { mode: 0o755 });
`, { mode: 0o755 });
  process.env.PATH = `${bin}:${oldPath}`;
  const home = join(dir, "worktrees");
  const ws = ensureWorkspace(root, "feat/8", home);
  assert.equal(readFileSync(hook, "utf8").includes("lefthook"), true);
  // Once installed, reopening succeeds without calling lefthook again.
  rmSync(join(bin, "lefthook"));
  assert.equal(ensureWorkspace(root, "8", home).root, ws.root);
  // Removing the hook when lefthook fails refuses clearly.
  rmSync(hook);
  writeFileSync(join(bin, "lefthook"), `#!${process.execPath}\nprocess.exit(1);\n`, { mode: 0o755 });
  assert.throws(() => ensureWorkspace(root, "8", home), /Install lefthook hooks/);
});

test("a phase opens under the main checkout's .claude/worktrees, from any worktree", (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory default home "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  writeFileSync(join(root, "README.md"), "# Groundly\n");
  git(root, "add", "README.md");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "base");
  git(root, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(root, "origin"));
  git(root, "push", "origin", "main");
  const a = ensureWorkspace(root, "feat/8", defaultWorkspaceHome(root));
  assert.equal(a.root, realpathSync(join(root, ".claude", "worktrees", "8")));
  const b = ensureWorkspace(a.root, "docs/9", defaultWorkspaceHome(a.root));
  assert.equal(b.root, realpathSync(join(root, ".claude", "worktrees", "9")));
});

test("a phase on an old v2-phase branch keeps it, also halfway through a delivery", (t) => {
  const root = mkdtempSync(join(tmpdir(), "factory old names "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  git(root, "init", "-b", "main");
  git(root, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-m", "base");
  git(root, "init", "--bare", "origin");
  git(root, "remote", "add", "origin", join(root, "origin"));
  git(root, "push", "origin", "main");
  const home = join(root, "home");
  // A worktree nobody registered, on an old branch and in a folder with a generated name.
  const old = join(root, "vigilant-gould");
  git(root, "worktree", "add", "-b", "v2-phase-model-choice", old);
  const opened = ensureWorkspace(root, "model-choice", home);
  assert.equal(opened.root, realpathSync(old));
  const plan = "docs/superpowers/plans/2026-12-27-v2-model-choice.md";
  mkdirSync(join(old, plan, ".."), { recursive: true });
  writeFileSync(join(old, plan), "### Task 1: Task\n\n- [ ] Work\n");
  git(old, "add", ".");
  git(old, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "Plan");
  bindWorkspacePlan(opened.root, plan);
  writeFileSync(join(stateDirectory(old), "run.json"), "{}");
  for (const name of ["model-choice", "feat/model-choice"]) {
    assert.deepEqual(ensureWorkspace(root, name, home), { ...opened, plan });
  }
  assert.doesNotThrow(() => validateWorkspacePlan(opened.root, plan));

  // Two branches for one phase: the script doesn't guess.
  git(root, "branch", "docs/agents");
  git(root, "branch", "feat/agents");
  assert.throws(() => ensureWorkspace(root, "agents", home), /several branches: docs\/agents, feat\/agents/);
  assert.equal(ensureWorkspace(root, "docs/agents", home).branch, "docs/agents");
  assert.throws(() => ensureWorkspace(root, "feat/agents", home), /Phase agents is on branch docs\/agents/);

  // Another session's branch with the same name doesn't get in a registered phase's way.
  const other = join(root, "other");
  git(root, "worktree", "add", "-b", "docs/model-choice", other);
  assert.equal(ensureWorkspace(root, "model-choice", home).root, opened.root);
});
