import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { parsePlan } from "../../tooling/factory/native/plan.mjs";
import { fix, load, note, pendingTask, round, save, start, task } from "../../tooling/factory/native/run.mjs";

const PLAN_PATH = "docs/superpowers/plans/feature.md";
const PLAN = `# Plan

### Task 1: First

- [ ] Write it
- [ ] Commit

### Task 2: Second

\`\`\`md
- [ ] not a real box
\`\`\`

- [ ] Write it
`;
const ROLES = [
  "correctness", "architecture", "security", "simplicity", "testing", "reliability",
  "performance", "grounding", "usability", "requirements",
].map((name) => `${name}-reviewer`);

function fixture(t, plan = PLAN) {
  const base = realpathSync(mkdtempSync(join(tmpdir(), "groundly-deliver-")));
  t.after(() => rmSync(base, { force: true, recursive: true }));
  const root = join(base, "work");
  const run = (cwd, ...args) => execFileSync("git", args, { cwd, encoding: "utf8", stdio: "pipe" }).trim();
  const git = (...args) => run(root, ...args);
  const write = (path, text) => {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), text);
  };
  const commit = (message, files = {}) => {
    for (const [path, text] of Object.entries(files)) write(path, text);
    git("add", "-A");
    git("commit", "--allow-empty", "-m", message);
    return git("rev-parse", "HEAD");
  };
  run(base, "init", "--bare", "-b", "main", "origin.git");
  run(base, "init", "-b", "main", "work");
  git("config", "user.name", "Integration test");
  git("config", "user.email", "test@example.invalid");
  git("config", "commit.gpgsign", "false");
  git("config", "core.hooksPath", join(base, "no-hooks"));
  git("remote", "add", "origin", join(base, "origin.git"));
  commit("Base", {
    "AGENTS.md": "agents\n",
    ".claude/agents/a.md": "agent\n",
    ".claude/rules/architecture.md": "rules\n",
    "tooling/factory/tool.mjs": "tool\n",
    ...Object.fromEntries(ROLES.map((role) => [`docs/agents/review/roles/${role}.md`, "role\n"])),
  });
  git("push", "-u", "origin", "main");
  git("switch", "-c", "feature");
  commit("Plan", { [PLAN_PATH]: plan });
  const pushMain = (files) => {
    git("switch", "main");
    commit("Main moves", files);
    git("push", "origin", "main");
    git("switch", "feature");
  };
  return { base, root, git, write, commit, pushMain, head: () => git("rev-parse", "HEAD") };
}

// Ticks the first `count` real boxes of PLAN.
function ticked(count) {
  let left = count;
  return PLAN.replace(/^- \[ \] (?!not)/gm, (box) => (left-- > 0 ? "- [x] " : box));
}

test("parsePlan reads tasks and ignores fenced boxes", () => {
  const { tasks, stray } = parsePlan(PLAN);
  assert.deepEqual(tasks.map((t) => [t.number, t.marks]), [[1, [false, false]], [2, [false]]]);
  assert.deepEqual(tasks.map((t) => t.title), ["First", "Second"]);
  assert.equal(stray, 0);
  assert.equal(parsePlan(ticked(3)).body, parsePlan(PLAN).body);
  assert.equal(parsePlan("- [ ] a\n### Task 1: A\n- [ ] b\n## After\n- [ ] c\n").stray, 2);
});

test("start records the approved plan", (t) => {
  const { root, git, head } = fixture(t);
  const run = start(root, PLAN_PATH);
  assert.equal(run.head, head());
  assert.equal(run.start, head());
  assert.equal(run.base, git("rev-parse", "origin/main"));
  assert.equal(run.planBlob, git("rev-parse", `HEAD:${PLAN_PATH}`));
  assert.equal(run.branch, "feature");
  assert.deepEqual(load(root), run);
  assert.equal(git("status", "--porcelain"), "");
});

test("start refuses unfit input", async (t) => {
  const refuses = (name, pattern, change, { plan = PLAN, path = PLAN_PATH } = {}) =>
    t.test(name, (t) => {
      const f = fixture(t, plan);
      change?.(f);
      assert.throws(() => start(f.root, path), pattern);
      assert.equal(load(f.root), null);
    });
  await refuses("main", /work branch/i, (f) => f.git("switch", "main"));
  await refuses("dirty", /uncommitted/i, (f) => f.write("new.txt", "x"));
  await refuses("behind main", /origin\/main/i, (f) => f.pushMain({ "a.txt": "a" }));
  await refuses("outside plans", /plan path/i, null, { path: "AGENTS.md" });
  await refuses("symlink", /plan path/i, (f) => {
    symlinkSync("feature.md", join(f.root, "docs/superpowers/plans/link.md"));
    f.commit("Link");
  }, { path: "docs/superpowers/plans/link.md" });
  await refuses("missing plan", /committed/i, null, { path: "docs/superpowers/plans/other.md" });
  await refuses("no tasks", /numbered task/i, null, { plan: "# Plan\n" });
  await refuses("task without boxes", /numbered task/i, null, { plan: "### Task 1: A\n\ntext\n" });
  await refuses("stray box", /numbered task/i, null, { plan: "- [ ] x\n" + PLAN });
  await refuses("duplicate", /Task 1 appears twice/, null, { plan: PLAN.replace("Task 2", "Task 1") });
  await refuses("all ticked", /nothing left/i, null, { plan: ticked(3) });
  await refuses("delivery file", /delivery file/i, (f) => f.commit("Agent", { ".claude/agents/a.md": "x\n" }));
});

test("rule files may change only when the plan names them", (t) => {
  const rules = ".claude/rules/architecture.md";
  const one = fixture(t);
  one.commit("Rule", { [rules]: "changed\n" });
  assert.throws(() => start(one.root, PLAN_PATH), /rule file/i);
  const two = fixture(t, PLAN.replace("# Plan\n", `# Plan\n\nUpdates \`${rules}\`.\n`));
  two.commit("Rule", { [rules]: "changed\n" });
  assert.ok(start(two.root, PLAN_PATH));
});

test("start resumes the same run", (t) => {
  const { root, write, pushMain } = fixture(t);
  const run = start(root, PLAN_PATH);
  pushMain({ "a.txt": "a" });
  write("half-done.txt", "x");
  assert.deepEqual(start(root, PLAN_PATH), run);
});

test("an unfinished run blocks another plan or branch", (t) => {
  const { root, git, commit } = fixture(t);
  const other = "docs/superpowers/plans/other.md";
  commit("Other plan", { [other]: PLAN });
  start(root, PLAN_PATH);
  const named = (error) => error.message.includes(PLAN_PATH) && error.message.includes("feature");
  assert.throws(() => start(root, other), named);
  git("switch", "-c", "elsewhere");
  assert.throws(() => start(root, PLAN_PATH), named);
  git("switch", "feature");
  save(root, { ...load(root), done: true });
  assert.equal(start(root, other).plan, other);
});

test("a changed plan needs acceptance", (t) => {
  const { root, git, commit, head } = fixture(t);
  save(root, { ...start(root, PLAN_PATH), notes: ["kept"] });
  commit("Tick", { [PLAN_PATH]: ticked(1) });
  assert.ok(start(root, PLAN_PATH));
  commit("Edit", { [PLAN_PATH]: ticked(1) + "\nAlso do this.\n" });
  assert.throws(() => start(root, PLAN_PATH), (e) => /plan changed/i.test(e.message) && e.message.includes("Also do this."));
  const run = start(root, PLAN_PATH, { accept: true });
  assert.equal(run.head, head());
  assert.equal(run.planBlob, git("rev-parse", `HEAD:${PLAN_PATH}`));
  assert.deepEqual(run.notes, ["kept"]);
  assert.deepEqual(start(root, PLAN_PATH), run);
});

test("merging main needs acceptance", (t) => {
  const { root, git, pushMain } = fixture(t);
  start(root, PLAN_PATH);
  pushMain({ ".claude/agents/a.md": "from main\n" });
  git("merge", "--no-edit", "main");
  assert.throws(() => start(root, PLAN_PATH), /merge/i);
  const run = start(root, PLAN_PATH, { accept: true });
  assert.equal(run.base, git("rev-parse", "origin/main"));
});

// Replaces PLAN's boxes in order with the given marks, one character per real box.
function marked(marks) {
  let i = 0;
  return PLAN.replace(/^- \[ \] (?!not)/gm, () => `- [${marks[i++]}] `);
}

function started(t) {
  const f = fixture(t);
  start(f.root, PLAN_PATH);
  return f;
}

test("task accepts several commits", (t) => {
  const { root, commit, head } = started(t);
  commit("Code", { "a.py": "a\n" });
  commit("Finish", { [PLAN_PATH]: marked("xx ") });
  const run = task(root, 1);
  assert.equal(run.head, head());
  assert.deepEqual(pendingTask(root, run), { number: 2, title: "Second" });
});

test("task refuses incomplete or foreign work", async (t) => {
  const refuses = (name, pattern, change, number = 1) =>
    t.test(name, (t) => {
      const f = started(t);
      const before = load(f.root);
      change?.(f);
      assert.throws(() => task(f.root, number), pattern);
      assert.deepEqual(load(f.root), before);
    });
  const plan = (text) => ({ "a.py": "a\n", [PLAN_PATH]: text });
  await refuses("no commit", /no new commits/i);
  await refuses("dirty", /uncommitted/i, (f) => {
    f.commit("Done", plan(marked("xx ")));
    f.write("left.txt", "x");
  });
  await refuses("box open", /Task 1 has unticked boxes/, (f) => f.commit("Part", plan(marked("x  "))));
  await refuses("other task ticked", /other boxes/i, (f) => f.commit("All", plan(marked("xxx"))));
  await refuses("plan edited", /plan changed/i, (f) => f.commit("Edit", plan(marked("xx ") + "\nmore\n")));
  await refuses("merge", /merge/i, (f) => {
    f.git("switch", "-c", "side");
    f.commit("Side", { "side.txt": "s\n" });
    f.git("switch", "feature");
    f.commit("Done", plan(marked("xx ")));
    f.git("merge", "--no-edit", "side");
  });
  await refuses("rewritten history", /history/i, (f) => {
    f.git("reset", "--hard", "HEAD~1");
    f.commit("Again", plan(marked("xx ")));
  });
  await refuses("other branch", /branch/i, (f) => f.git("switch", "-c", "elsewhere"));
  await refuses("delivery file", /delivery file/i, (f) =>
    f.commit("Done", { ...plan(marked("xx ")), "tooling/factory/tool.mjs": "x\n" }));
  await refuses("wrong task", /Task 1 is next/, (f) => f.commit("Done", plan(marked("xx "))), 2);
});

test("task refuses a box that was unticked again", (t) => {
  const { root, commit } = started(t);
  commit("First", { [PLAN_PATH]: marked("xx ") });
  const run = task(root, 1);
  commit("Second", { [PLAN_PATH]: marked(" xx") });
  assert.throws(() => task(root, 2), /other boxes/i);
  assert.deepEqual(load(root), run);
});

test("a failed check can be completed by a later commit", (t) => {
  const { root, commit, head } = started(t);
  commit("Part", { [PLAN_PATH]: marked("x  ") });
  assert.throws(() => task(root, 1));
  commit("Rest", { [PLAN_PATH]: marked("xx ") });
  assert.equal(task(root, 1).head, head());
});

// Accepts both tasks, so the run is past implementation.
function implemented(t) {
  const f = started(t);
  f.commit("First", { [PLAN_PATH]: marked("xx ") });
  task(f.root, 1);
  f.commit("Second", { [PLAN_PATH]: marked("xxx") });
  task(f.root, 2);
  return f;
}

test("fix accepts commits without box changes", (t) => {
  const { root, commit, head } = implemented(t);
  commit("Repair", { "a.py": "fixed\n" });
  assert.equal(fix(root).head, head());
  commit("Untick", { [PLAN_PATH]: marked("xx ") });
  assert.throws(() => fix(root), /boxes/i);
  const early = started(t);
  early.commit("Repair", { "a.py": "x\n" });
  assert.throws(() => fix(early.root), /Task 1 is next/);
});

test("rounds are charged once per commit and stop at the limit", (t) => {
  const { root, commit } = implemented(t);
  const next = () => {
    commit("Repair");
    fix(root);
  };
  round(root, "ci");
  assert.equal(round(root, "ci").rounds.ci.heads.length, 1);
  next();
  round(root, "ci");
  next();
  assert.equal(round(root, "ci").rounds.ci.heads.length, 3);
  next();
  assert.throws(() => round(root, "ci"), /no ci rounds left/i);
  assert.equal(round(root, "ci", { extra: true }).rounds.ci.limit, 4);
  round(root, "review");
  next();
  round(root, "review");
  next();
  assert.throws(() => round(root, "review"), /no review rounds left/i);
  assert.throws(() => round(root, "other"), /ci or review/i);
});

test("notes are kept in order", (t) => {
  const { root } = started(t);
  note(root, "first");
  note(root, "second");
  assert.deepEqual(load(root).notes, ["first", "second"]);
  assert.throws(() => note(root, "  "), /empty/i);
});
