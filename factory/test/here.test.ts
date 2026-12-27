import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { fileURLToPath } from "node:url";

import { acquireClaim, currentClaim, releaseClaim } from "../src/claim.ts";
import { git } from "../src/git.ts";
import { openHere } from "../src/here.ts";
import { load, validateWorkspacePlan } from "../src/run.ts";
import { requireSessionHere, typedDelivery } from "../src/session.ts";
import { bindWorkspacePlan, ensureWorkspace, findWorkspace, gitDir, phaseWorkspace, stateDirectory } from "../src/workspace.ts";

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
    const old = ensureWorkspace(main, "feat/8", join(base, "home"));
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
  const { base, main, thread } = fixture(t);
  assert.throws(() => openHere(main, "8"), /main checkout/);
  assert.throws(() => openHere(thread, "../8"), /Start the branch name with one of/);
  assert.throws(() => openHere(thread, "claude/8"), /Start the branch name with one of/);
  assert.throws(() => openHere(thread, "feat/a/b"), /Use a phase ID/);
  assert.throws(() => openHere(thread, "8"), /Phase 8 is new/);
  assert.equal(git(thread, "branch", "--show-current"), "claude/thread");
  // Main moves on GitHub after the thread opened.
  const other = join(base, "other");
  git(base, "clone", "-b", "main", join(base, "origin"), other);
  git(other, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "newer");
  git(other, "push", "origin", "main");
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const opened = JSON.parse(execFileSync(process.execPath, [cli, "workspace", "feat/8", "--here"], { cwd: thread, encoding: "utf8" }));
  assert.equal(opened.root, thread);
  assert.equal(git(thread, "rev-parse", "HEAD"), git(other, "rev-parse", "HEAD"));
  assert.equal(git(thread, "branch", "--show-current"), "feat/8");
  assert.deepEqual(openHere(thread, "8").branch, opened.branch);
  git(thread, "branch", "-m", "fix/8");
  assert.equal(openHere(thread, "fix/8").branch, "fix/8");
  assert.equal(phaseWorkspace(thread)?.branch, "fix/8");
  assert.throws(() => openHere(thread, "feat/8"), /Phase 8 is on branch fix\/8/);
  assert.throws(() => openHere(thread, "feat/9"), /already belongs to phase 8/);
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
  assert.ok(existsSync(join(stateDirectory(old.root), "kept")));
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
    assert.equal(git(old.root, "branch", "--show-current"), "feat/8");
    assert.equal(git(thread, "branch", "--show-current"), "claude/thread");
    assert.equal(phaseWorkspace(old.root)?.plan, PLAN);
    assert.equal(phaseWorkspace(thread), null);
  };
  const claim = acquireClaim(old.root, "phase", "someone");
  refused(new RegExp(`session someone, in ${old.root}`));
  releaseClaim(old.root, claim.token);

  const draft = join(old.root, "draft");
  writeFileSync(draft, "");
  refused(/uncommitted changes/);
  rmSync(draft);

  const run = join(stateDirectory(old.root), "run.json");
  writeFileSync(run, "{}");
  refused(/already started/);
  rmSync(run);

  // Git fails after the old worktree gave the branch up.
  const lock = join(gitDir(thread), "index.lock");
  writeFileSync(lock, "");
  refused(/switch/);
  rmSync(lock);

  writeFileSync(join(thread, "draft"), "");
  refused(/This worktree has uncommitted changes/);
  git(thread, "add", ".");
  git(thread, "commit", "-m", "Other work");
  refused(/commits that aren't on main/);
});

test("a phase open in the main checkout stays there", (t) => {
  const { main, thread } = fixture(t);
  git(main, "switch", "-c", "v2-phase-8");
  assert.throws(() => openHere(thread, "8"), /open in the main checkout/);
  assert.equal(git(main, "branch", "--show-current"), "v2-phase-8");
});

test("only a command a person typed with this plan lets the script merge", (t) => {
  const { base, thread, planned } = fixture(t);
  planned();
  openHere(thread, "8");
  const config = join(base, "config");
  const projects = join(config, "projects");
  mkdirSync(join(projects, "one"), { recursive: true });
  const command = (name: string, args: string) =>
    `<command-message>${name}</command-message>\n<command-name>/${name}</command-name>\n<command-args>${args}</command-args>`;
  const human = { kind: "human" };
  const session = (id: string, content: unknown, origin: object | undefined = human, type = "user", flags = {}) =>
    writeFileSync(join(projects, "one", `${id}.jsonl`), JSON.stringify({ type, cwd: thread, origin, ...flags, message: { content } }) + "\n{\"cwd\":");
  session("typed", command("deliver", PLAN));
  session("wave", command("wave", `other.md ${PLAN}`));
  session("other-plan", command("deliver", "docs/superpowers/plans/other.md"));
  session("phase", command("phase", PLAN));
  session("quoted", `Paul typed ${command("deliver", PLAN)}`);
  session("words", "yes, build it");
  session("agent", command("deliver", PLAN), { kind: "peer" });
  session("tool", [{ type: "tool_result", content: command("deliver", PLAN) }]);
  session("assistant", command("deliver", PLAN), human, "assistant");
  session("automatic", command("deliver", PLAN), human, "user", { textNotTyped: true });
  for (const id of ["typed", "wave"]) assert.equal(typedDelivery(PLAN, id, projects), true, id);
  for (const id of ["other-plan", "phase", "quoted", "words", "agent", "tool", "assistant", "automatic", "unknown", ""]) {
    assert.equal(typedDelivery(PLAN, id, projects), false, id);
  }

  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const run = (id: string) => {
    const token = acquireClaim(thread, "deliver", id).token;
    execFileSync(process.execPath, [cli, "start", PLAN], { cwd: thread, stdio: "pipe",
      env: { ...process.env, CLAUDE_CONFIG_DIR: config, CLAUDE_CODE_SESSION_ID: id, GROUNDLY_FACTORY_CLAIM: token } });
    const started = load(thread);
    releaseClaim(thread, token);
    rmSync(join(stateDirectory(thread), "run.json"));
    return started;
  };
  assert.equal(run("typed")?.untyped, undefined);
  assert.equal(run("words")?.untyped, true);
});
