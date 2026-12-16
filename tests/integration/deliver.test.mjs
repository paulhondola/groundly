import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { ci, ready, review } from "../../tooling/factory/native/github.mjs";
import { parsePlan } from "../../tooling/factory/native/plan.mjs";
import { fix, load, note, pendingTask, round, save, start, status, task } from "../../tooling/factory/native/run.mjs";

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
  return { base, root, git, write, commit, pushMain, head: () => git("rev-parse", "HEAD"), gh: fakeGh(t, base) };
}

// Puts a `gh` first on PATH that answers from gh.json, keyed by its first two
// arguments, and logs every call. An unexpected call fails.
function fakeGh(t, base) {
  const bin = join(base, "bin");
  mkdirSync(bin);
  writeFileSync(join(bin, "gh"), `#!${process.execPath}
const fs = require("node:fs");
const args = process.argv.slice(2);
fs.appendFileSync(${JSON.stringify(join(base, "gh.log"))}, args.join(" ") + "\\n");
const file = ${JSON.stringify(join(base, "gh.json"))};
const replies = JSON.parse(fs.readFileSync(file, "utf8"));
const reply = replies[args.slice(0, 2).join(" ")];
if (reply?.then) fs.writeFileSync(file, JSON.stringify({ ...replies, ...reply.then }));
process.stdout.write(reply?.stdout ?? "");
process.stderr.write(reply?.stderr ?? (reply ? "" : "unexpected call"));
process.exitCode = reply ? (reply.code ?? 0) : 1;
`, { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${bin}:${path}`;
  t.after(() => { process.env.PATH = path; });
  const replies = {};
  const put = () => writeFileSync(join(base, "gh.json"), JSON.stringify(replies));
  put();
  writeFileSync(join(base, "gh.log"), "");
  return {
    reply: (call, value) => { replies[call] = { stdout: JSON.stringify(value) }; put(); },
    fail: (call, stderr) => { replies[call] = { stderr, code: 1 }; put(); },
    // Answers with nothing, then replaces other replies, as a write on GitHub would.
    write: (call, then = {}) => {
      replies[call] = { then: Object.fromEntries(
        Object.entries(then).map(([key, value]) => [key, { stdout: JSON.stringify(value) }])) };
      put();
    },
    calls: () => readFileSync(join(base, "gh.log"), "utf8").split("\n").filter(Boolean),
  };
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

const pr = (headRefOid, changes = {}) => ({
  number: 7, url: "https://github.com/o/r/pull/7", state: "OPEN", isDraft: true,
  isCrossRepository: false, baseRefName: "main", headRefOid, mergeable: "MERGEABLE", ...changes,
});

test("status without a run", (t) => {
  assert.equal(status(fixture(t).root), null);
});

test("task steps don't call GitHub", (t) => {
  const { root, commit, write, gh } = started(t);
  assert.deepEqual(status(root).next, { step: "task", task: 1, title: "First" });
  assert.equal(status(root).dirty, false);
  write("left.txt", "x");
  assert.equal(status(root).dirty, true);
  commit("Done", { [PLAN_PATH]: marked("xx ") });
  assert.deepEqual(status(root).next, { step: "check-task", task: 1, title: "First" });
  commit("Edit", { [PLAN_PATH]: marked("xx ") + "\nmore\n" });
  assert.equal(status(root).next.step, "ask");
  assert.match(status(root).next.reason, /plan changed/i);
  assert.deepEqual(gh.calls(), []);
});

test("status follows a finished implementation to ready", (t) => {
  const { root, commit, git, head, gh } = implemented(t);
  const step = () => status(root).next.step;
  const record = (changes) => save(root, { ...load(root), ...changes });
  commit("Repair");
  assert.equal(step(), "check-fix");
  fix(root);
  gh.reply("pr list", []);
  assert.equal(step(), "publish");
  gh.reply("pr list", [pr(git("rev-parse", "HEAD~1"))]);
  assert.equal(step(), "publish");
  gh.reply("pr list", [pr(head())]);
  assert.equal(step(), "ci");
  record({ ci: { head: "0".repeat(40), result: "passed", runId: 1, attempt: 1 } });
  assert.equal(step(), "ci");
  record({ ci: { head: head(), result: "failed", runId: 5, attempt: 1 } });
  assert.deepEqual(status(root).next, { step: "fix-ci", runId: 5, attempt: 1 });
  record({ ci: { head: head(), result: "passed", runId: 5, attempt: 2 } });
  assert.equal(step(), "review");
  const blocker = { severity: "blocker", role: "security-reviewer", where: "a.py:1", problem: "leak" };
  record({ review: { head: head(), findings: [blocker] } });
  assert.deepEqual(status(root).next, { step: "fix-review", blockers: [blocker] });
  record({ review: { head: head(), findings: [{ ...blocker, waived: "by design" }] } });
  assert.equal(step(), "ready");
  assert.equal(status(root).pr.url, "https://github.com/o/r/pull/7");
  record({ done: true });
  assert.equal(step(), "done");
});

test("status asks when the PR can't be used", (t) => {
  const { root, head, gh } = implemented(t);
  const ask = (value, pattern) => {
    gh.reply("pr list", value);
    const { next } = status(root);
    assert.equal(next.step, "ask");
    assert.match(next.reason, pattern);
  };
  ask([pr(head(), { state: "CLOSED" })], /closed/i);
  ask([pr(head(), { state: "MERGED" })], /merged/i);
  ask([pr(head(), { baseRefName: "other" })], /main/);
  gh.reply("pr list", [pr(head()), pr(head(), { number: 8 })]);
  assert.throws(() => status(root), /two open/i);
});

test("an older merged PR or a fork's PR is ignored", (t) => {
  const { root, git, head, gh } = implemented(t);
  gh.reply("pr list", [
    pr(git("rev-parse", "origin/main"), { state: "MERGED" }),
    pr(head(), { isCrossRepository: true }),
  ]);
  assert.equal(status(root).next.step, "publish");
});

test("resuming refuses a run whose own rules changed", (t) => {
  const { root, commit } = started(t);
  commit("Rules", { "tooling/factory/tool.mjs": "weaker\n" });
  assert.throws(() => start(root, PLAN_PATH), /delivery file/i);
});

const ciRow = (status, conclusion = "", attempt = 1) => [{ databaseId: 5, status, conclusion, attempt }];

// An implemented run whose HEAD is on an open draft PR.
function published(t) {
  const f = implemented(t);
  f.gh.reply("pr list", [pr(f.head())]);
  return f;
}

test("ci waits for the run of this commit", async (t) => {
  const { root, head, gh } = published(t);
  gh.reply("run list", []);
  const steps = [ciRow("in_progress"), ciRow("completed", "success")];
  let waits = 0;
  const result = await ci(root, { wait: async () => {
    gh.reply("run list", steps[waits++]);
    if (waits === 1) note(root, "added while waiting");
  } });
  assert.deepEqual(load(root).notes, ["added while waiting"]);
  assert.deepEqual(result, { result: "passed", runId: 5, attempt: 1 });
  assert.equal(waits, 2);
  assert.ok(gh.calls().some((call) => call.startsWith("run list") && call.includes(head())));
  assert.deepEqual(load(root).ci, { head: head(), result: "passed", runId: 5, attempt: 1 });
});

test("ci reports a failed run", async (t) => {
  const { root, gh } = published(t);
  for (const conclusion of ["failure", "cancelled"]) {
    gh.reply("run list", ciRow("completed", conclusion, 2));
    assert.deepEqual(await ci(root), { result: "failed", runId: 5, attempt: 2 });
    assert.equal(load(root).ci.result, "failed");
  }
});

test("ci separates a conflict from a missing run", async (t) => {
  const { root, head, gh } = published(t);
  gh.reply("run list", []);
  let waits = 0;
  const wait = async () => { waits++; };
  assert.equal((await ci(root, { wait })).result, "missing");
  assert.equal(waits, 6);
  gh.reply("pr list", [pr(head(), { mergeable: "CONFLICTING" })]);
  assert.equal((await ci(root, { wait })).result, "conflicted");
  assert.equal(load(root).ci, null);
});

test("ci stops waiting", async (t) => {
  const { root, gh } = published(t);
  gh.reply("run list", ciRow("in_progress"));
  let waits = 0;
  assert.equal((await ci(root, { wait: async () => { waits++; } })).result, "pending");
  assert.equal(waits, 90);
  assert.equal(load(root).ci, null);
});

test("ci reports a gh failure as itself", async (t) => {
  const { root, gh } = published(t);
  gh.fail("run list", "not logged in");
  await assert.rejects(ci(root), /not logged in/);
});

test("ci needs the pushed, checked commit", async (t) => {
  const { root, git, commit, gh } = published(t);
  gh.reply("pr list", [pr(git("rev-parse", "HEAD~1"))]);
  await assert.rejects(ci(root), /push/i);
  gh.reply("pr list", []);
  await assert.rejects(ci(root), /push/i);
  commit("Repair");
  await assert.rejects(ci(root), /check the new commits first/i);
});

const blocker = { severity: "blocker", role: "security-reviewer", where: "a.py:1", problem: "leak" };
const advice = { severity: "advice", role: "simplicity-reviewer", where: "a.py:2", problem: "shorter" };

function reviewReport(f, changes = {}) {
  const head = f.head();
  return {
    head,
    mergeBase: f.git("merge-base", "origin/main", "HEAD"),
    coverage: ROLES.map((role) => ({ role, head, status: "reviewed", evidence: "Read the pinned diff" })),
    findings: [],
    ...changes,
  };
}

test("review needs all ten roles on this commit", async (t) => {
  const f = published(t);
  const refuses = (name, pattern, change) => t.test(name, () => {
    const report = reviewReport(f);
    assert.throws(() => review(f.root, { ...report, ...change(report) }), pattern);
    assert.equal(load(f.root).review, null);
  });
  const first = (changes) => ({ coverage }) => ({ coverage: [{ ...coverage[0], ...changes }, ...coverage.slice(1)] });
  await refuses("missing role", /correctness-reviewer/, ({ coverage }) => ({ coverage: coverage.slice(1) }));
  await refuses("duplicate role", /correctness-reviewer/, first({ role: "security-reviewer" }));
  await refuses("partial", /correctness-reviewer/, first({ status: "partial" }));
  await refuses("failed", /correctness-reviewer/, first({ status: "failed" }));
  await refuses("no evidence", /correctness-reviewer/, first({ evidence: " " }));
  await refuses("role on another commit", /correctness-reviewer/, first({ head: "0".repeat(40) }));
  await refuses("stale report", /stale/i, () => ({ head: "0".repeat(40) }));
  await refuses("wrong merge base", /merge base/i, () => ({ mergeBase: "0".repeat(40) }));
  await refuses("unknown severity", /severity/i, () => ({ findings: [{ ...advice, severity: "major" }] }));
  await refuses("empty waiver", /waive/i, () => ({ findings: [{ ...blocker, waived: " " }] }));
  await refuses("not a report", /report/i, () => ({ findings: undefined }));
});

test("review separates blockers, advice and waived blockers", (t) => {
  const f = published(t);
  save(f.root, { ...load(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 } });
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [blocker, advice] })), { blockers: [blocker], advice: [advice] });
  assert.equal(status(f.root).next.step, "fix-review");
  const waived = { ...blocker, waived: "Paul: by design" };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [waived, advice] })).blockers, []);
  assert.equal(status(f.root).next.step, "ready");
});

// A published run with passing CI and a clean review.
async function reviewed(t, findings = [advice]) {
  const f = published(t);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  review(f.root, reviewReport(f, { findings }));
  return f;
}
const readyCalls = (gh) => gh.calls().filter((call) => call.startsWith("pr ready"));
const noWait = { wait: async () => {} };

test("ready marks the draft", async (t) => {
  const waived = { ...blocker, waived: "Paul: by design" };
  const f = await reviewed(t, [advice, waived]);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  const result = await ready(f.root, noWait);
  assert.deepEqual(readyCalls(f.gh), ["pr ready 7"]);
  assert.equal(result.url, "https://github.com/o/r/pull/7");
  assert.deepEqual(result.advice, [advice]);
  assert.deepEqual(result.waived, [waived]);
  assert.equal(load(f.root).done, true);
});

test("ready refuses", async (t) => {
  const refuses = (name, pattern, change, findings) => t.test(name, async (t) => {
    const f = await reviewed(t, findings);
    await change?.(f);
    await assert.rejects(ready(f.root, noWait), pattern);
    assert.deepEqual(readyCalls(f.gh), []);
    assert.equal(load(f.root).done, false);
  });
  const reply = (changes) => (f) => f.gh.reply("pr list", [pr(f.head(), changes)]);
  await refuses("no review", /review/i, (f) => save(f.root, { ...load(f.root), review: null }));
  await refuses("open blocker", /blocker/i, null, [blocker]);
  await refuses("older review", /review/i, (f) => {
    f.commit("Repair");
    fix(f.root);
    f.gh.reply("pr list", [pr(f.head())]);
  });
  await refuses("CI failed since", /CI/, (f) => f.gh.reply("run list", ciRow("completed", "failure", 2)));
  await refuses("CI running again", /CI/, (f) => f.gh.reply("run list", ciRow("in_progress", "", 2)));
  await refuses("PR behind", /push/i, (f) => f.gh.reply("pr list", [pr(f.git("rev-parse", "HEAD~1"))]));
  await refuses("conflict", /conflict/i, reply({ mergeable: "CONFLICTING" }));
  await refuses("other target", /main/, reply({ baseRefName: "other" }));
  await refuses("merge base changed", /merge base/i, (f) => f.git("push", "origin", "HEAD~1:main"));
  await refuses("dirty", /uncommitted/i, (f) => f.write("left.txt", "x"));
  await refuses("delivery file", /delivery file/i, (f) => {
    f.commit("Rules", { ".claude/agents/a.md": "x\n" });
    const head = f.head();
    const run = load(f.root);
    save(f.root, { ...run, head, review: { ...run.review, head } });
    f.gh.reply("pr list", [pr(head)]);
  });
});

test("a CI failure found at the end goes back to the CI fixer", async (t) => {
  const f = await reviewed(t);
  f.gh.reply("run list", ciRow("completed", "failure", 2));
  await assert.rejects(ready(f.root, noWait));
  assert.deepEqual(status(f.root).next, { step: "fix-ci", runId: 5, attempt: 2 });
});

test("ready waits while GitHub works out conflicts", async (t) => {
  const f = await reviewed(t);
  f.gh.reply("pr list", [pr(f.head(), { mergeable: "UNKNOWN" })]);
  let waits = 0;
  await assert.rejects(ready(f.root, { wait: async () => { waits++; } }), /conflicts/);
  assert.equal(waits, 6);
  assert.deepEqual(readyCalls(f.gh), []);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  await ready(f.root, { wait: async () => f.gh.reply("pr list", [pr(f.head())]) });
  assert.equal(load(f.root).done, true);
});

test("ready restores the draft if the PR moved", async (t) => {
  const f = await reviewed(t);
  f.gh.write("pr ready", { "pr list": [pr("0".repeat(40), { isDraft: false })] });
  await assert.rejects(ready(f.root, noWait), /moved/i);
  assert.deepEqual(readyCalls(f.gh), ["pr ready 7", "pr ready 7 --undo"]);
  assert.equal(load(f.root).done, false);
});

test("ready accepts a PR that is already out of draft", async (t) => {
  const f = await reviewed(t);
  f.gh.reply("pr list", [pr(f.head(), { isDraft: false })]);
  await ready(f.root, noWait);
  assert.deepEqual(readyCalls(f.gh), []);
  assert.equal(load(f.root).done, true);
});
