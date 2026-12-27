import { ensureWorkspace } from "../src/workspace.ts";
import { git as gitIn } from "../src/git.ts";
import { acquireClaim, withClaim } from "../src/claim.ts";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test, type TestContext } from "node:test";

import { ci, ready, review, type PullRequest } from "../src/github.ts";
import { land, update } from "../src/land.ts";
import { parsePlan } from "../src/plan.ts";
import { draftPlan, fix, load, note, pendingTask, recordSession, remember, round, save, start, status, task, type Finding, type Review, type Run } from "../src/run.ts";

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

type Files = Record<string, string>;
type Fixture = ReturnType<typeof fixture>;
type Change = (f: Fixture) => unknown;

// The record of a run the test has started.
function recorded(root: string): Run {
  const run = load(root);
  assert.ok(run);
  return run;
}
const nextStep = (root: string) => status(root)?.next;

function fixture(t: TestContext, plan = PLAN) {
  const base = realpathSync(mkdtempSync(join(tmpdir(), "groundly-deliver-")));
  t.after(() => rmSync(base, { force: true, recursive: true }));
  const root = join(base, "work");
  const run = (cwd: string, ...args: string[]) => execFileSync("git", args, { cwd, encoding: "utf8", stdio: "pipe" }).trim();
  const git = (...args: string[]) => run(root, ...args);
  const write = (path: string, text: string) => {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), text);
  };
  const commit = (message: string, files: Files = {}) => {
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
  git("config", "core.excludesFile", "/dev/null");
  git("remote", "add", "origin", join(base, "origin.git"));
  commit("Base", {
    "AGENTS.md": "agents\n",
    ".claude/agents/a.md": "agent\n",
    ".claude/rules/architecture.md": "rules\n",
    "factory/tool.ts": "tool\n",
    ...Object.fromEntries(ROLES.map((role) => [`.claude/agents/${role}.md`, "role\n"])),
    ".claude/agents/implementer.md": "not a reviewer\n",
  });
  git("push", "-u", "origin", "main");
  git("switch", "-c", "feature");
  commit("Plan", { [PLAN_PATH]: plan });
  const pushMain = (files: Files) => {
    git("switch", "main");
    commit("Main moves", files);
    git("push", "origin", "main");
    git("switch", "feature");
  };
  return { base, root, git, write, commit, pushMain, head: () => git("rev-parse", "HEAD"), gh: fakeGh(t, base) };
}

// Puts a `gh` first on PATH that answers from gh.json, keyed by its first two
// arguments, and logs every call. An unexpected call fails.
function fakeGh(t: TestContext, base: string) {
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
  const replies: Record<string, object> = {};
  const put = () => writeFileSync(join(base, "gh.json"), JSON.stringify(replies));
  put();
  writeFileSync(join(base, "gh.log"), "");
  return {
    reply: (call: string, value: unknown) => { replies[call] = { stdout: JSON.stringify(value) }; put(); },
    fail: (call: string, stderr: string) => { replies[call] = { stderr, code: 1 }; put(); },
    // Answers with nothing, then replaces other replies, as a write on GitHub would.
    write: (call: string, then: Record<string, unknown> = {}) => {
      replies[call] = { then: Object.fromEntries(
        Object.entries(then).map(([key, value]) => [key, { stdout: JSON.stringify(value) }])) };
      put();
    },
    calls: () => readFileSync(join(base, "gh.log"), "utf8").split("\n").filter(Boolean),
  };
}

// Ticks the first `count` real boxes of PLAN.
function ticked(count: number) {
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

test("draftPlan checks a plan before it is committed", (t) => {
  const { root, write } = fixture(t);
  const path = "docs/superpowers/plans/draft.md";
  assert.throws(() => draftPlan(root, path), /no plan at/i);
  write(path, PLAN);
  assert.deepEqual(draftPlan(root, path), [
    { number: 1, title: "First", boxes: 2 },
    { number: 2, title: "Second", boxes: 1 },
  ]);
  write(path, ticked(1));
  assert.throws(() => draftPlan(root, path), /already ticked/i);
  write(path, "- [ ] x\n" + PLAN);
  assert.throws(() => draftPlan(root, path), /numbered task/i);
  assert.throws(() => draftPlan(root, "AGENTS.md"), /plan path/i);
  assert.equal(load(root), null);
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
  const refuses = (name: string, pattern: RegExp, change?: Change | null, { plan = PLAN, path = PLAN_PATH } = {}) =>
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

test("rule files may change only when the plan declares them", async (t) => {
  const declared = (line: string) => PLAN.replace("# Plan\n", `# Plan\n\n${line}\n`);
  for (const path of [".claude/rules/architecture.md", ".github/workflows/ci.yml"]) {
    const starts = (t: TestContext, plan: string) => {
      const f = fixture(t, plan);
      f.commit("Rule", { [path]: "changed\n" });
      return () => start(f.root, PLAN_PATH);
    };
    await t.test(path, (t) => {
      assert.throws(starts(t, PLAN), /rule file/i);
      assert.throws(starts(t, declared(`Read \`${path}\` first.`)), /rule file/i);
      assert.throws(starts(t, declared(`**Rule files changed:** \`${path}.bak\``)), /rule file/i);
      assert.throws(starts(t, `${PLAN}\n**Rule files changed:** \`${path}\`\n`), /rule file/i);
      assert.ok(starts(t, declared(`**Rule files changed:** \`AGENTS.md\`, \`${path}\``))());
    });
  }
});

test("start refuses changes to anything that controls a run", async (t) => {
  for (const path of [".claude/settings.local.json", ".claude/commands/a.md", ".mcp.json"]) {
    await t.test(path, (t) => {
      const f = fixture(t);
      f.commit("Control", { [path]: "x\n" });
      assert.throws(() => start(f.root, PLAN_PATH), /delivery file/i);
    });
  }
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
  const named = (error: Error) => error.message.includes(PLAN_PATH) && error.message.includes("feature");
  assert.throws(() => start(root, other), named);
  git("switch", "-c", "elsewhere");
  assert.throws(() => start(root, PLAN_PATH), named);
  git("switch", "feature");
  save(root, { ...recorded(root), done: true });
  assert.equal(start(root, other).plan, other);
});

test("a changed plan needs acceptance", (t) => {
  const { root, git, commit, head } = fixture(t);
  save(root, { ...start(root, PLAN_PATH), notes: ["kept"] });
  commit("Tick", { [PLAN_PATH]: ticked(1) });
  assert.ok(start(root, PLAN_PATH));
  commit("Edit", { [PLAN_PATH]: ticked(1) + "\nAlso do this.\n" });
  assert.throws(() => start(root, PLAN_PATH), (e: Error) => /plan changed/i.test(e.message) && e.message.includes("Also do this."));
  const run = start(root, PLAN_PATH, { accept: true });
  assert.equal(run.head, head());
  assert.equal(run.planBlob, git("rev-parse", `HEAD:${PLAN_PATH}`));
  assert.deepEqual(run.notes, ["kept"]);
  assert.deepEqual(start(root, PLAN_PATH), run);
});

test("merging another branch needs acceptance", (t) => {
  const { root, git, commit } = fixture(t);
  start(root, PLAN_PATH);
  git("switch", "-c", "side", "main");
  commit("Side", { "side.txt": "s\n" });
  git("switch", "feature");
  git("merge", "--no-edit", "side");
  assert.throws(() => start(root, PLAN_PATH), /merge/i);
  const run = start(root, PLAN_PATH, { accept: true });
  assert.equal(run.base, git("rev-parse", "origin/main"));
});

// Replaces PLAN's boxes in order with the given marks, one character per real box.
function marked(marks: string) {
  let i = 0;
  return PLAN.replace(/^- \[ \] (?!not)/gm, () => `- [${marks[i++]}] `);
}

function started(t: TestContext) {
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
  const refuses = (name: string, pattern: RegExp, change?: Change, number = 1) =>
    t.test(name, (t) => {
      const f = started(t);
      const before = load(f.root);
      change?.(f);
      assert.throws(() => task(f.root, number), pattern);
      assert.deepEqual(load(f.root), before);
    });
  const plan = (text: string) => ({ "a.py": "a\n", [PLAN_PATH]: text });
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
    f.commit("Done", { ...plan(marked("xx ")), "factory/tool.ts": "x\n" }));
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
function implemented(t: TestContext) {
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
  assert.throws(() => round(root, "other" as "ci"), /ci or review/i);
});

test("a session is recorded once", (t) => {
  const { root } = started(t);
  recordSession(root, recorded(root), "abc");
  recordSession(root, recorded(root), "abc");
  assert.deepEqual(recorded(root).sessions, [{ session: "abc", root }]);
  assert.throws(() => recordSession(root, recorded(root), " "), /session/i);
});

test("notes are kept in order", (t) => {
  const { root } = started(t);
  note(root, "first");
  note(root, "second");
  assert.deepEqual(recorded(root).notes, ["first", "second"]);
  assert.throws(() => note(root, "  "), /empty/i);
  assert.throws(() => note(root, "--help"), /starts with --/);
});

test("the history of a run outlives the next one", (t) => {
  const { root, commit } = fixture(t);
  const other = "docs/superpowers/plans/other.md";
  commit("Other plan", { [other]: PLAN });
  const cli = (...args: string[]) => spawnSync(process.execPath,
    [join(import.meta.dirname, "../src/cli.ts"), ...args], { cwd: root, encoding: "utf8" });
  const history = (plan: string) => readFileSync(join(root, `.git/groundly-delivery/${plan}.jsonl`), "utf8")
    .trim().split("\n").map((line) => JSON.parse(line));
  assert.equal(cli("task", "1").status, 1); // no run yet, so nowhere to keep it

  cli("start", PLAN_PATH);
  cli("note", "Paul: use the short name");
  cli("status");
  const refused = cli("task", "2");
  assert.equal(refused.status, 1);
  const first = history("feature");
  assert.deepEqual(first.map(({ command }) => command),
    [["start", PLAN_PATH], ["note", "Paul: use the short name"], ["task", "2"]]);
  assert.deepEqual(first.map(({ refused }) => refused), [undefined, undefined, refused.stderr.trim()]);
  assert.ok(first.every(({ at, head }) => !Number.isNaN(Date.parse(at)) && head === recorded(root).head));

  save(root, { ...recorded(root), done: true });
  assert.equal(cli("start", other).status, 0);
  assert.deepEqual(history("feature"), first);
  assert.deepEqual(history("other").map(({ command }) => command), [["start", other]]);
});

test("the history keeps each CI result and review", async (t) => {
  const f = await reviewed(t, [advice]);
  const { ci, review } = recorded(f.root);
  remember(f.root, ["review", "report.json"], {});
  const [entry] = readFileSync(join(f.root, ".git/groundly-delivery/feature.jsonl"), "utf8").trim().split("\n");
  assert.deepEqual(JSON.parse(entry ?? "").review, review);
  remember(f.root, ["ci"], {});
  const last = readFileSync(join(f.root, ".git/groundly-delivery/feature.jsonl"), "utf8").trim().split("\n").at(-1);
  assert.deepEqual(JSON.parse(last ?? "").ci, ci);
});

test("the history keeps an outcome that isn't recorded", async (t) => {
  const f = await reviewed(t);
  const outcome = { result: "review", runId: 5, attempt: 2 } as const;
  remember(f.root, ["ci"], { outcome });
  const last = readFileSync(join(f.root, ".git/groundly-delivery/feature.jsonl"), "utf8").trim().split("\n").at(-1);
  const entry = JSON.parse(last ?? "");
  assert.deepEqual(entry.outcome, outcome);
  assert.equal("ci" in entry, false);
});

const pr = (headRefOid: string, changes: Partial<PullRequest> = {}): PullRequest => ({
  number: 7, url: "https://github.com/o/r/pull/7", state: "OPEN", isDraft: true,
  isCrossRepository: false, baseRefName: "main", headRefOid, mergeable: "MERGEABLE", ...changes,
});

test("status without a run", (t) => {
  assert.equal(status(fixture(t).root), null);
});

test("task steps don't call GitHub", (t) => {
  const { root, commit, write, gh } = started(t);
  assert.deepEqual(nextStep(root), { step: "task", task: 1, title: "First" });
  assert.equal(status(root)?.dirty, false);
  write("left.txt", "x");
  assert.equal(status(root)?.dirty, true);
  commit("Done", { [PLAN_PATH]: marked("xx ") });
  assert.deepEqual(nextStep(root), { step: "check-task", task: 1, title: "First" });
  commit("Edit", { [PLAN_PATH]: marked("xx ") + "\nmore\n" });
  assert.equal(nextStep(root)?.step, "ask");
  assert.match(JSON.stringify(nextStep(root)), /plan changed/i);
  assert.deepEqual(gh.calls(), []);
});

test("status follows a finished implementation to ready", (t) => {
  const { root, commit, git, head, gh } = implemented(t);
  const step = () => nextStep(root)?.step;
  const record = (changes: Partial<Run>) => save(root, { ...recorded(root), ...changes });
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
  assert.deepEqual(nextStep(root), { step: "fix-ci", runId: 5, attempt: 1 });
  record({ ci: { head: head(), result: "passed", runId: 5, attempt: 2 } });
  assert.equal(step(), "review");
  const blocker: Finding = { severity: "blocker", role: "security-reviewer", where: "a.py:1", problem: "leak", breaks: ["security"] };
  record({ review: { head: head(), mergeBase: "", coverage: [], findings: [blocker] } });
  assert.deepEqual(nextStep(root), { step: "fix-review", blockers: [blocker] });
  record({ review: { head: head(), mergeBase: "", coverage: [], findings: [{ ...blocker, waived: "by design" }] } });
  assert.equal(step(), "ready");
  assert.equal(status(root)?.pr?.url, "https://github.com/o/r/pull/7");
  record({ done: true });
  assert.equal(step(), "done");
});

test("status asks when the PR can't be used", (t) => {
  const { root, head, gh } = implemented(t);
  const ask = (value: PullRequest[], pattern: RegExp) => {
    gh.reply("pr list", value);
    const next = nextStep(root);
    assert.ok(next?.step === "ask");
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
  assert.equal(nextStep(root)?.step, "publish");
});

test("resuming refuses a run whose own rules changed", (t) => {
  const { root, commit } = started(t);
  commit("Rules", { "factory/tool.ts": "weaker\n" });
  assert.throws(() => start(root, PLAN_PATH), /delivery file/i);
});

const ciRow = (status: string, conclusion = "", attempt = 1) => [{ databaseId: 5, status, conclusion, attempt }];

// An implemented run whose HEAD is on an open draft PR.
function published(t: TestContext) {
  const f = implemented(t);
  f.gh.reply("pr list", [pr(f.head())]);
  f.gh.reply("run view", { jobs: [] });
  return f;
}

const unfinished = (name: string, databaseId = 50) => ({ databaseId, name, status: "in_progress", conclusion: "" });
const finished = (name: string, conclusion = "success", databaseId = 50) => ({ databaseId, name, status: "completed", conclusion });
const slowJobs = ["workspace", "browser", "macos", "macos-models"].map((name) => unfinished(name));

// CI is under way with these jobs.
function running(f: Fixture, ...jobs: object[]) {
  f.gh.reply("run list", ciRow("in_progress"));
  f.gh.reply("run view", { jobs });
}
// Shows that `ci` returned nothing yet.
const waiting = { wait: async () => { throw new Error("still waiting"); } };

test("ci waits for the run of this commit", async (t) => {
  const { root, head, gh } = published(t);
  gh.reply("run list", []);
  const steps = [ciRow("in_progress"), ciRow("completed", "success")];
  let waits = 0;
  const result = await ci(root, { wait: async () => {
    gh.reply("run list", steps[waits++]);
    if (waits === 1) note(root, "added while waiting");
  } });
  assert.deepEqual(recorded(root).notes, ["added while waiting"]);
  assert.deepEqual(result, { result: "passed", runId: 5, attempt: 1 });
  assert.equal(waits, 2);
  assert.ok(gh.calls().some((call) => call.startsWith("run list") && call.includes(head())));
  assert.deepEqual(recorded(root).ci, { head: head(), result: "passed", runId: 5, attempt: 1 });
});

test("CI cannot record a result after the workspace writer is replaced", async (t) => {
  const { root, gh } = published(t);
  const old = acquireClaim(root, "deliver", "old");
  gh.reply("run list", ciRow("in_progress"));
  await assert.rejects(ci(root, {
    write: (operation) => withClaim(root, old.token, operation),
    wait: async () => {
      withClaim(root, old.token, () => note(root, "recorded while CI waited"));
      acquireClaim(root, "deliver", "replacement", old.owner);
      gh.reply("run list", ciRow("completed", "success"));
    },
  }), /session replacement/);
  assert.equal(recorded(root).ci, null);
  assert.deepEqual(recorded(root).notes, ["recorded while CI waited"]);
});

test("another phase can commit a plan while a delivery waits for CI", async (t) => {
  const { root, gh, base, head } = published(t);
  const a = acquireClaim(root, "deliver", "a");
  const original = recorded(root);
  gh.reply("run list", ciRow("in_progress"));
  const result = await ci(root, {
    write: (operation) => withClaim(root, a.token, operation),
    wait: async () => {
      const other = ensureWorkspace(root, "feat/parallel", join(base, "workspaces"));
      const b = acquireClaim(other.root, "phase", "b");
      const plan = join(other.root, PLAN_PATH);
      withClaim(other.root, b.token, () => {
        mkdirSync(dirname(plan), { recursive: true });
        writeFileSync(plan, PLAN);
        gitIn(other.root, "add", PLAN_PATH);
        gitIn(other.root, "commit", "-m", "Plan the parallel phase");
      });
      assert.notEqual(gitIn(other.root, "rev-parse", "HEAD"), head());
      assert.equal(load(other.root), null);
      assert.deepEqual(recorded(root), { ...original, pr: { url: pr(head()).url, number: pr(head()).number } });
      assert.equal(gitIn(root, "status", "--porcelain"), "");
      gh.reply("run list", ciRow("completed", "success"));
    },
  });
  assert.equal(result.result, "passed");
  assert.equal(recorded(root).head, original.head);
});

test("the first pending CI binds the PR and refuses a replacement", async (t) => {
  const { root, head, gh } = published(t);
  const first = pr(head());
  const replacement = pr(head(), { number: 8, url: "https://github.com/o/r/pull/8" });
  gh.reply("run list", ciRow("in_progress"));
  await assert.rejects(ci(root, { wait: async () => {
    assert.equal(recorded(root).pr?.url, first.url);
    gh.reply("pr list", [replacement]);
    gh.reply("run list", ciRow("completed", "success"));
  } }), /open PR first/);
  assert.equal(recorded(root).pr?.url, first.url);
  assert.equal(recorded(root).ci, null);
  assert.equal(nextStep(root)?.step, "ask");
});

test("older CI completion cannot replace a newer saved attempt", async (t) => {
  const { root, gh } = published(t);
  gh.reply("run list", ciRow("completed", "failure", 1));
  const result = await ci(root, { bind: (operation) => operation(), write: (operation) => {
    save(root, { ...recorded(root), ci: { head: recorded(root).head, result: "passed", runId: 5, attempt: 2 } });
    return operation();
  } });
  assert.equal(result.attempt, 2);
  assert.equal(recorded(root).ci?.result, "passed");
});

test("a missing bound PR does not trigger publication of another PR", async (t) => {
  const { root, gh } = published(t);
  gh.reply("run list", ciRow("completed", "success"));
  await ci(root);
  gh.reply("pr list", []);
  assert.equal(nextStep(root)?.step, "ask");
});

test("ci reports a failed run", async (t) => {
  const { root, gh } = published(t);
  for (const conclusion of ["failure", "cancelled"]) {
    gh.reply("run list", ciRow("completed", conclusion, 2));
    assert.deepEqual(await ci(root), { result: "failed", runId: 5, attempt: 2 });
    assert.equal(recorded(root).ci?.result, "failed");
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
  assert.equal(recorded(root).ci, null);
});

test("ci stops waiting", async (t) => {
  const { root, gh } = published(t);
  gh.reply("run list", ciRow("in_progress"));
  let waits = 0;
  assert.equal((await ci(root, { wait: async () => { waits++; } })).result, "pending");
  assert.equal(waits, 90);
  assert.equal(recorded(root).ci, null);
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

test("ci asks for the review once every short job has passed", async (t) => {
  const f = published(t);
  for (const jobs of [
    [finished("web"), unfinished("py (rag)"), ...slowJobs],
    [finished("web")],
    slowJobs,
    [finished("web"), ...slowJobs.slice(1)],
  ]) {
    running(f, ...jobs);
    await assert.rejects(ci(f.root, waiting), /still waiting/);
  }
  running(f, finished("web"), finished("py (rag)", "skipped"), ...slowJobs);
  assert.deepEqual(await ci(f.root, waiting), { result: "review", runId: 5, attempt: 1 });
  assert.equal(recorded(f.root).ci, null);
  assert.equal(nextStep(f.root)?.step, "ci");

  review(f.root, reviewReport(f));
  assert.equal(nextStep(f.root)?.step, "ci");
  await assert.rejects(ci(f.root, waiting), /still waiting/);
  f.gh.reply("run list", ciRow("completed", "success"));
  assert.equal((await ci(f.root)).result, "passed");
  assert.equal(nextStep(f.root)?.step, "ready");
});

test("a rerun that is under way replaces the recorded failure", async (t) => {
  const f = published(t);
  f.gh.reply("run list", ciRow("completed", "failure"));
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "fix-ci");
  running(f, finished("web"), ...slowJobs);
  f.gh.reply("run list", ciRow("in_progress", "", 2));
  assert.deepEqual(await ci(f.root, waiting), { result: "review", runId: 5, attempt: 2 });
  assert.equal(nextStep(f.root)?.step, "ci");
  review(f.root, reviewReport(f));
  assert.equal(nextStep(f.root)?.step, "ci");
});

test("a difference noted while CI runs holds the review back", async (t) => {
  const f = published(t);
  running(f, unfinished("web"), ...slowJobs);
  let waits = 0;
  await assert.rejects(ci(f.root, { wait: async () => {
    if (waits++) throw new Error("still waiting");
    note(f.root, "Task 1: Differs from the spec: the label is wrong. Breaks: none");
    running(f, finished("web"), ...slowJobs);
  } }), /still waiting/);
  assert.equal(waits, 2);
  assert.equal(nextStep(f.root)?.step, "ask");
});

test("an early review after a fix starts from the last one", async (t) => {
  const f = published(t);
  const since = f.head();
  review(f.root, reviewReport(f, { findings: [blocker] }));
  f.commit("Repair");
  fix(f.root);
  f.gh.reply("pr list", [pr(f.head())]);
  running(f, finished("web"), ...slowJobs);
  assert.deepEqual(await ci(f.root, waiting), { result: "review", runId: 5, attempt: 1, since });
});

test("ci names the first job that failed, before the review", async (t) => {
  const f = published(t);
  for (const [conclusion, attempt] of [["failure", 1], ["cancelled", 1], ["timed_out", 2]] as const) {
    running(f, finished("web"), finished("py (rag)", conclusion, 61), finished("workspace", "failure", 62), ...slowJobs.slice(1));
    f.gh.reply("run list", ciRow("in_progress", "", attempt));
    assert.deepEqual(await ci(f.root, waiting),
      { result: "failing", runId: 5, attempt, job: { id: 61, name: "py (rag)" } });
    assert.equal(recorded(f.root).ci, null);
    await assert.rejects(ci(f.root, { ...waiting, whole: true }), /still waiting/);
  }
});

test("the ci command keeps an early outcome, and --wait asks for the end of the run", (t) => {
  const f = published(t);
  const cli = (...args: string[]) => spawnSync(process.execPath,
    [join(import.meta.dirname, "../src/cli.ts"), ...args], { cwd: f.root, encoding: "utf8" });
  running(f, finished("web", "failure", 61), ...slowJobs);
  assert.equal(cli("ci").status, 1);
  running(f, finished("web"), ...slowJobs);
  assert.equal(cli("ci").status, 0);
  f.gh.reply("run list", ciRow("completed", "success"));
  assert.equal(cli("ci", "--wait").status, 0);
  assert.match(cli("ci", "--soon").stderr, /Usage/);
  const history = readFileSync(join(f.root, ".git/groundly-delivery/feature.jsonl"), "utf8")
    .trim().split("\n").map((line) => JSON.parse(line));
  assert.deepEqual(history.map((entry) => entry.outcome?.result ?? entry.ci?.result), ["failing", "review", "passed", undefined]);
});

test("a failed job brings the blockers of a review of the same commit", async (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [blocker, advice] }));
  running(f, finished("web", "failure", 61), ...slowJobs);
  assert.deepEqual(await ci(f.root, waiting),
    { result: "failing", runId: 5, attempt: 1, job: { id: 61, name: "web" }, blockers: [blocker] });
});

const blocker: Finding = { severity: "blocker", role: "security-reviewer", where: "a.py:1", problem: "leak", breaks: ["security"] };
const advice: Finding = { severity: "advice", role: "simplicity-reviewer", where: "a.py:2", problem: "shorter" };

function reviewReport(f: Fixture, changes: Partial<Review> = {}): Review {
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
  const refuses = (name: string, pattern: RegExp, change: (report: Review) => object) => t.test(name, () => {
    const report = reviewReport(f);
    assert.throws(() => review(f.root, { ...report, ...change(report) }), pattern);
    assert.equal(recorded(f.root).review, null);
  });
  const first = (changes: object) => ({ coverage }: Review) => ({ coverage: [{ ...coverage[0], ...changes }, ...coverage.slice(1)] });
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
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 } });
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [blocker, advice] })), { blockers: [blocker], advice: [advice] });
  assert.equal(nextStep(f.root)?.step, "fix-review");
  const waived = { ...blocker, waived: "Paul: by design" };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [waived, advice] })).blockers, []);
  assert.equal(nextStep(f.root)?.step, "ready");
});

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
});

test("a later review needs requirements, security and the roles with open blockers", (t) => {
  const f = published(t);
  const testing: Finding = { ...blocker, role: "testing-reviewer" };
  const only = (...roles: string[]) => {
    const report = reviewReport(f);
    return { ...report, coverage: report.coverage.filter(({ role }) => roles.includes(role)) };
  };
  review(f.root, reviewReport(f, { findings: [testing] }));
  repaired(f);
  const needed = ["requirements-reviewer", "security-reviewer", "testing-reviewer"];
  for (const role of needed) {
    assert.throws(() => review(f.root, only(...needed.filter((other) => other !== role))), new RegExp(role));
  }
  review(f.root, { ...only(...needed), findings: [testing] });
  // The same round recorded again with a waiver needs the same roles.
  const waived = { ...only(...needed), findings: [{ ...testing, waived: "Paul: by design" }] };
  assert.throws(() => review(f.root, { ...waived, coverage: waived.coverage.slice(1) }), /reviewer/);
  assert.deepEqual(review(f.root, waived).blockers, []);
});

test("recording the first review again still needs all ten roles", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [blocker] }));
  const report = reviewReport(f, { findings: [{ ...blocker, waived: "Paul: by design" }] });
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

test("a waived blocker reported again as advice keeps its waiver", (t) => {
  const f = published(t);
  const waived: Finding = { ...blocker, waived: "Paul: by design" };
  review(f.root, reviewReport(f, { findings: [waived] }));
  repaired(f);
  const softened: Finding = { ...blocker, severity: "advice" };
  review(f.root, reviewReport(f, { findings: [softened] }));
  assert.deepEqual(recorded(f.root).review?.findings, [softened, waived]);
});

const minor: Finding = { ...blocker, breaks: ["none"], problem: "wrong case in a name" };
const deferred: Finding = { ...minor, deferred: "https://github.com/o/r/issues/9" };

test("a blocker says what it breaks, and only one that breaks nothing can be deferred", async (t) => {
  const refuses = (name: string, pattern: RegExp, finding: object) => t.test(name, (t) => {
    const f = published(t);
    assert.throws(() => review(f.root, reviewReport(f, { findings: [finding as Finding] })), pattern);
    assert.equal(recorded(f.root).review, null);
  });
  await refuses("nothing said", /what it breaks/, { ...blocker, breaks: undefined });
  await refuses("an empty list", /what it breaks/, { ...blocker, breaks: [] });
  await refuses("an unknown word", /what it breaks/, { ...blocker, breaks: ["speed"] });
  await refuses("none beside a break", /what it breaks/, { ...blocker, breaks: ["none", "privacy"] });
  await refuses("deferred without an issue", /issue/, { ...minor, deferred: "later" });
  await refuses("deferred to another repository", /issue/, { ...minor, deferred: "https://github.com/x/y/issues/9" });
  await refuses("deferred with a break", /can't wait/, { ...deferred, breaks: ["citations"] });
});

test("a deferred blocker needs no fix, stays in later reviews and doesn't hold the landing", async (t) => {
  const f = published(t);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [minor] })).blockers, [minor]);
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [deferred] })).blockers, []);
  assert.equal(nextStep(f.root)?.step, "ready");
  repaired(f);
  review(f.root, reviewReport(f));
  assert.deepEqual(recorded(f.root).review?.findings, [deferred]);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  assert.deepEqual((await ready(f.root, noWait)).deferred, [deferred]);
  merges(f);
  assert.equal(land(f.root).next.step, "done");
});

test("a review recorded before blockers said what they break still loads", (t) => {
  const f = published(t);
  const { breaks: _, ...old } = blocker;
  const waived = { ...old, problem: "noise", waived: "by design" };
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 },
    review: reviewReport(f, { findings: [old, waived] }) });
  assert.deepEqual(nextStep(f.root), { step: "fix-review", blockers: [old] });
  review(f.root, reviewReport(f));
  assert.deepEqual(recorded(f.root).review?.findings, [waived]);
});

test("a deferred blocker reported again with a break is open again", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [deferred] }));
  repaired(f);
  const again: Finding = { ...minor, breaks: ["study data"] };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [again] })).blockers, [again]);
  assert.deepEqual(recorded(f.root).review?.findings, [again]);
});

test("a waived blocker beside a deferred one still holds the landing", async (t) => {
  const f = await readied(t, [deferred, { ...blocker, waived: "Paul: by design" }]);
  assert.deepEqual(land(f.root).next, { step: "held", reason: "a blocker was waived", blockers: [] });
});

test("status lists what was deferred", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [deferred, advice] }));
  assert.deepEqual(status(f.root)?.deferred, [deferred]);
});

test("a difference fixed while landing, after main was taken in, leaves the merge to Paul", async (t) => {
  const f = await readied(t, [deferred]);
  f.pushMain({ "other.txt": "from main\n" });
  land(f.root);
  note(f.root, "Differs from the spec: the name must be right. Paul: it can't wait");
  repaired(f);
  note(f.root, "Decided 1: fixed");
  merges(f);
  assert.equal(land(f.root).next.step, "review");
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("an open blocker or difference recorded while landing stops the merge", async (t) => {
  const f = await readied(t, [deferred]);
  merges(f);
  note(f.root, "Differs from the spec: the name must be right. Paul: it can't wait");
  assert.equal(land(f.root).next.step, "ask");
  note(f.root, "Decided 1: fixed");
  review(f.root, reviewReport(f, { findings: [{ ...minor, breaks: ["main path"] }] }));
  assert.equal(land(f.root).next.step, "fix-review");
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("a waived blocker reported again as deferred keeps its waiver", async (t) => {
  const f = published(t);
  const waived: Finding = { ...minor, waived: "Paul: by design" };
  review(f.root, reviewReport(f, { findings: [waived] }));
  review(f.root, reviewReport(f, { findings: [deferred] }));
  assert.ok(recorded(f.root).review?.findings.some((finding) => finding.waived));
});

test("a reviewer with an open blocker can't skip the next review", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [blocker, { ...blocker, role: "testing-reviewer", waived: "Paul: by design" }] }));
  repaired(f);
  const skippedBy = (role: string) => {
    const report = reviewReport(f);
    return { ...report, coverage: report.coverage.map((result) =>
      result.role === role ? { ...result, status: "no applicable change" } : result) };
  };
  assert.throws(() => review(f.root, skippedBy("security-reviewer")), /security-reviewer has an open blocker/);
  assert.deepEqual(review(f.root, skippedBy("testing-reviewer")).blockers, []);
});

test("accepting a merge asks for a full review and keeps waivers, except while landing", async (t) => {
  const f = await reviewed(t);
  const waived: Finding = { ...blocker, waived: "Paul: by design" };
  review(f.root, reviewReport(f, { findings: [waived, advice] }));
  f.pushMain({ "other.txt": "from main\n" });
  f.git("merge", "--no-edit", "main");
  start(f.root, PLAN_PATH, { accept: true });
  f.git("push", "-q", "origin", "HEAD");
  f.gh.reply("pr list", [pr(f.head())]);
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 7, attempt: 1 } });
  assert.deepEqual(nextStep(f.root), { step: "review" });
  const full = reviewReport(f);
  assert.throws(() => review(f.root, { ...full, coverage: full.coverage.slice(1) }), /correctness-reviewer/);
  review(f.root, full);
  assert.deepEqual(recorded(f.root).review?.findings, [waived, advice]);
  const landing = await readied(t);
  const { review: kept } = recorded(landing.root);
  assert.deepEqual(start(landing.root, PLAN_PATH, { accept: true }).review, kept);
});

// A published run with passing CI and a clean review.
async function reviewed(t: TestContext, findings: Finding[] = [advice]) {
  const f = published(t);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  review(f.root, reviewReport(f, { findings }));
  return f;
}
const readyCalls = (gh: Fixture["gh"]) => gh.calls().filter((call) => call.startsWith("pr ready"));
const noWait = { wait: async () => {} };

// A run marked ready: its record stays open for landing.
async function readied(t: TestContext, findings: Finding[] = [advice]) {
  const f = await reviewed(t, findings);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  await ready(f.root, noWait);
  return f;
}

test("ready opens the landing and leaves the run open", async (t) => {
  const f = await readied(t);
  const run = recorded(f.root);
  assert.equal(run.done, false);
  assert.deepEqual(run.landing, { reviewed: f.head(), laps: 0, fixed: [] });
  assert.equal(nextStep(f.root)?.step, "land");
  assert.deepEqual(status(f.root)?.landing, run.landing);
  assert.equal(start(f.root, PLAN_PATH).landing?.reviewed, f.head());
});

test("ready marks the draft", async (t) => {
  const waived = { ...blocker, waived: "Paul: by design" };
  const f = await reviewed(t, [advice, waived]);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  const result = await ready(f.root, noWait);
  assert.deepEqual(readyCalls(f.gh), ["pr ready 7"]);
  assert.equal(result.url, "https://github.com/o/r/pull/7");
  assert.deepEqual(result.advice, [advice]);
  assert.deepEqual(result.waived, [waived]);
  assert.equal(recorded(f.root).landing?.reviewed, f.head());
});

test("ready refuses", async (t) => {
  const refuses = (name: string, pattern: RegExp, change?: Change | null, findings?: Finding[]) => t.test(name, async (t) => {
    const f = await reviewed(t, findings);
    await change?.(f);
    await assert.rejects(ready(f.root, noWait), pattern);
    assert.deepEqual(readyCalls(f.gh), []);
    assert.equal(recorded(f.root).done, false);
  });
  const reply = (changes: Partial<PullRequest>): Change => (f) => f.gh.reply("pr list", [pr(f.head(), changes)]);
  await refuses("no review", /review/i, (f) => save(f.root, { ...recorded(f.root), review: null }));
  await refuses("open blocker", /blocker/i, null, [blocker]);
  await refuses("older review", /review/i, (f) => {
    f.commit("Repair");
    fix(f.root);
    f.gh.reply("pr list", [pr(f.head())]);
  });
  await refuses("CI failed since", /CI/, (f) => f.gh.reply("run list", ciRow("completed", "failure", 2)));
  await refuses("CI running again", /CI/, (f) => f.gh.reply("run list", ciRow("in_progress", "", 2)));
  await refuses("PR behind", /push/i, (f) => f.gh.reply("pr list", [pr(f.git("rev-parse", "HEAD~1"))]));
  await refuses("other target", /main/, reply({ baseRefName: "other" }));
  await refuses("merge base changed", /merge base/i, (f) => f.git("push", "origin", "HEAD~1:main"));
  await refuses("dirty", /uncommitted/i, (f) => f.write("left.txt", "x"));
  await refuses("delivery file", /delivery file/i, (f) => {
    f.commit("Rules", { ".claude/agents/a.md": "x\n" });
    const head = f.head();
    const run = recorded(f.root);
    save(f.root, { ...run, head, review: { ...reviewReport(f), head } });
    f.gh.reply("pr list", [pr(head)]);
  });
});

test("a CI failure found at the end goes back to the CI fixer", async (t) => {
  const f = await reviewed(t);
  f.gh.reply("run list", ciRow("completed", "failure", 2));
  await assert.rejects(ready(f.root, noWait));
  assert.deepEqual(nextStep(f.root), { step: "fix-ci", runId: 5, attempt: 2 });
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
  assert.equal(recorded(f.root).landing?.reviewed, f.head());
});

test("ready restores the draft if the PR moved", async (t) => {
  const f = await reviewed(t);
  f.gh.write("pr ready", { "pr list": [pr("0".repeat(40), { isDraft: false })] });
  await assert.rejects(ready(f.root, noWait), /moved/i);
  assert.deepEqual(readyCalls(f.gh), ["pr ready 7", "pr ready 7 --undo"]);
  assert.equal(recorded(f.root).done, false);
});

test("ready accepts a PR that is already out of draft", async (t) => {
  const f = await reviewed(t);
  f.gh.reply("pr list", [pr(f.head(), { isDraft: false })]);
  await ready(f.root, noWait);
  assert.deepEqual(readyCalls(f.gh), []);
  assert.equal(recorded(f.root).landing?.reviewed, f.head());
});

const mergeCalls = (gh: Fixture["gh"]) => gh.calls().filter((call) => call.startsWith("pr merge"));
// What GitHub shows after the orchestrator pushes.
const pushed = (f: Fixture) => f.gh.reply("pr list", [pr(f.head(), { isDraft: false })]);
const merges = (f: Fixture) =>
  f.gh.write("pr merge", { "pr list": [pr(f.head(), { isDraft: false, state: "MERGED" })] });

test("land merges a ready PR that contains main", async (t) => {
  const f = await readied(t);
  merges(f);
  assert.equal(land(f.root).next.step, "done");
  assert.deepEqual(mergeCalls(f.gh), [`pr merge 7 --merge --match-head-commit ${f.head()}`]);
  assert.equal(recorded(f.root).done, true);
});

test("land takes main in, waits for CI and then merges", async (t) => {
  const f = await readied(t);
  const before = f.head();
  f.pushMain({ "other.txt": "from main\n" });
  assert.equal(land(f.root).next.step, "publish");
  const run = recorded(f.root);
  assert.equal(run.head, f.head());
  assert.equal(run.base, f.git("rev-parse", "origin/main"));
  assert.deepEqual(f.git("rev-list", "--parents", "-1", "HEAD").split(" ").slice(1), [before, run.base]);
  assert.deepEqual(run.landing, { reviewed: f.head(), laps: 1, fixed: [] });
  assert.deepEqual(mergeCalls(f.gh), []);
  pushed(f);
  assert.equal(nextStep(f.root)?.step, "ci");
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "land");
  merges(f);
  assert.equal(land(f.root).next.step, "done");
});

test("a delivery nobody typed is held for Paul, and a conflict still gives its own reason", async (t) => {
  const f = await readied(t);
  save(f.root, { ...recorded(f.root), untyped: true });
  assert.equal(nextStep(f.root)?.step, "held");
  assert.equal(land(f.root).next.step, "held");
  f.pushMain({ "other.txt": "from main\n" });
  assert.equal(land(f.root).next.step, "publish");
  pushed(f);
  await ci(f.root);
  assert.equal(land(f.root).next.step, "held");
  save(f.root, { ...recorded(f.root), landing: { ...recorded(f.root).landing!, hold: "conflict resolved by an agent" } });
  assert.match(JSON.stringify(nextStep(f.root)), /conflict resolved by an agent/);
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("landing waits for the whole run", async (t) => {
  const f = await readied(t);
  f.pushMain({ "other.txt": "from main\n" });
  land(f.root);
  pushed(f);
  for (const web of ["failure", "success"]) {
    running(f, finished("web", web), ...slowJobs);
    await assert.rejects(ci(f.root, waiting), /still waiting/);
  }
  note(f.root, "Differs from the spec: found while landing");
  assert.equal(nextStep(f.root)?.step, "ci");
});

test("land runs another lap when main moves, and refuses a sixth", async (t) => {
  const f = await readied(t);
  for (let lap = 1; lap <= 5; lap++) {
    f.pushMain({ [`main-${lap}.txt`]: "x\n" });
    assert.equal(land(f.root).next.step, "publish");
    assert.equal(recorded(f.root).landing?.laps, lap);
  }
  f.pushMain({ "main-6.txt": "x\n" });
  assert.throws(() => land(f.root), /No landing laps left \(5 used\)/);
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("land refuses a merge that differs from Git's own", async (t) => {
  const f = await readied(t);
  f.pushMain({ "other.txt": "from main\n" });
  f.git("merge", "--no-commit", "origin/main");
  f.commit("Merge with an extra change", { "extra.txt": "from neither side\n" });
  assert.equal(nextStep(f.root)?.step, "land");
  assert.throws(() => land(f.root), /differs from Git's own merge/);
  assert.equal(recorded(f.root).landing?.laps, 0);
});

test("land accepts its own merge after an interrupted call", async (t) => {
  const f = await readied(t);
  f.pushMain({ "other.txt": "from main\n" });
  f.git("merge", "--no-edit", "origin/main");
  assert.equal(nextStep(f.root)?.step, "land");
  assert.equal(land(f.root).next.step, "publish");
  assert.equal(recorded(f.root).landing?.hold, undefined);
});

test("an interrupted landing continues although main moved again", async (t) => {
  const f = await readied(t);
  f.pushMain({ "a.txt": "1\n" });
  const target = f.git("rev-parse", "origin/main");
  f.git("merge", "--no-edit", "origin/main");
  f.pushMain({ "b.txt": "1\n" });
  land(f.root);
  assert.equal(recorded(f.root).base, target);
});

test("delivery files that arrive from main pass the file guard", async (t) => {
  const f = await readied(t);
  f.pushMain({ "factory/tool.ts": "changed on main\n", ".claude/agents/a.md": "changed on main\n" });
  assert.equal(land(f.root).next.step, "publish");
  assert.doesNotThrow(() => start(f.root, PLAN_PATH));
});

test("land reports GitHub's refusal and leaves the run open", async (t) => {
  const f = await readied(t);
  f.gh.fail("pr merge", "Pull request is not mergeable");
  assert.throws(() => land(f.root), /not mergeable/);
  assert.equal(recorded(f.root).done, false);
});

test("land refuses before the PR is ready", async (t) => {
  const f = await reviewed(t);
  assert.throws(() => land(f.root), /Mark the PR ready first/);
});

// A ready run whose branch added a file that main then adds too.
async function conflicting(t: TestContext, { early = false } = {}) {
  const f = started(t);
  f.commit("First", { [PLAN_PATH]: marked("xx "), "shared file.txt": "branch\n" });
  task(f.root, 1);
  f.commit("Second", { [PLAN_PATH]: marked("xxx") });
  task(f.root, 2);
  f.gh.reply("pr list", [pr(f.head())]);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  review(f.root, reviewReport(f));
  const clash = () => f.pushMain({ "shared file.txt": "main\n" });
  if (early) {
    clash();
    f.gh.reply("pr list", [pr(f.head(), { mergeable: "CONFLICTING" })]);
  }
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  await ready(f.root, noWait);
  if (!early) clash();
  return f;
}
// What a merge-resolver leaves: a merge of `ref` with the conflict settled.
function resolve(f: Fixture, ref = "origin/main") {
  spawnSync("git", ["merge", ref], { cwd: f.root });
  return f.commit("Merge main", { "shared file.txt": "both\n" });
}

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
  assert.deepEqual(status(f.root)?.resolved, [f.head()]);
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

test("a database clash settled in a second commit still leaves the merge to Paul", async (t) => {
  for (const landing of [false, true]) {
    const f = await migrated(t);
    if (landing) await ready(f.root, noWait);
    f.pushMain({ [DB]: schema(4, "b") });
    const step = () => (landing ? land(f.root) : update(f.root));
    assert.equal(step().next.step, "resolve");
    f.git("merge", "--no-edit", "origin/main");
    const merge = f.head();
    f.commit("Renumber", { [DB]: schema(5, "b") });
    assert.throws(step, /isn't the expected merge/);
    start(f.root, PLAN_PATH, { accept: true });
    const run = recorded(f.root);
    assert.deepEqual(run.resolved, [merge]);
    assert.equal(run.landing?.resolving, undefined);
    assert.equal(run.landing?.hold, landing ? "conflict resolved by an agent" : undefined);
  }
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

// An update or landing killed inside a conflicting merge, which a new resolver then finishes.
function finishedByHand(f: Fixture) {
  spawnSync("git", ["merge", "--no-edit", "origin/main"], { cwd: f.root });
  f.commit("Merge main", { "shared file.txt": "both\n" });
}

test("a conflict resolved outside the script still leaves the merge to Paul", (t) => {
  const f = midway(t);
  finishedByHand(f);
  assert.throws(() => update(f.root), /differs from Git's own merge/);
  start(f.root, PLAN_PATH, { accept: true });
  assert.deepEqual(recorded(f.root).resolved, [f.head()]);
});

test("a conflict resolved before the run starts needs Paul's yes", (t) => {
  const f = fixture(t);
  f.commit("Notes", { "shared file.txt": "branch\n" });
  f.pushMain({ "shared file.txt": "main\n" });
  finishedByHand(f);
  assert.throws(() => start(f.root, PLAN_PATH), /resolved a conflict with main.*remerge-diff/s);
  assert.equal(load(f.root), null);
  assert.equal(start(f.root, PLAN_PATH, { accept: true }).resolved, undefined);
});

test("accepting Git's own merge doesn't count as a resolved conflict", (t) => {
  const f = started(t);
  f.pushMain({ "other.txt": "from main\n" });
  f.git("merge", "--no-edit", "origin/main");
  start(f.root, PLAN_PATH, { accept: true });
  assert.equal(recorded(f.root).resolved, undefined);
});

test("a conflict another phase resolved on main doesn't count as this branch's", (t) => {
  const f = started(t);
  const branch = f.git("branch", "--show-current");
  f.pushMain({ "theirs.txt": "main\n" });
  f.git("switch", "-qc", "other", `${f.git("merge-base", "HEAD", "origin/main")}`);
  f.commit("Theirs", { "theirs.txt": "other\n" });
  spawnSync("git", ["merge", "--no-edit", "origin/main"], { cwd: f.root });
  f.commit("Merge main", { "theirs.txt": "both\n" });
  f.git("push", "-q", "origin", "HEAD:main");
  f.git("switch", "-q", branch);
  f.git("fetch", "-q", "origin", "main");
  f.git("merge", "--no-edit", "origin/main");
  start(f.root, PLAN_PATH, { accept: true });
  assert.equal(recorded(f.root).resolved, undefined);
});

test("a conflict resolved on a side branch still leaves the merge to Paul", (t) => {
  const f = midway(t);
  const branch = f.git("branch", "--show-current");
  f.git("switch", "-qc", "side");
  finishedByHand(f);
  const resolved = f.head();
  f.git("switch", "-q", branch);
  f.git("merge", "--no-ff", "--no-edit", "side");
  start(f.root, PLAN_PATH, { accept: true });
  assert.deepEqual(recorded(f.root).resolved, [resolved]);
});

test("a merge accepted by Paul while landing ends the resolver's step and holds the PR", async (t) => {
  for (const resolving of [true, false]) {
    const f = await conflicting(t);
    if (resolving) land(f.root);
    finishedByHand(f);
    f.commit("A second commit", { "x.txt": "x\n" });
    start(f.root, PLAN_PATH, { accept: true });
    const { landing } = recorded(f.root);
    assert.equal(landing?.resolving, undefined);
    assert.equal(landing?.hold, "conflict resolved by an agent");
    f.gh.reply("pr list", [pr(f.head(), { isDraft: false })]);
    f.gh.reply("run list", ciRow("completed", "success"));
    await ci(f.root);
    assert.equal(nextStep(f.root)?.step, "review");
  }
});

// The first matching git call goes to `script`, every other one to Git itself.
function gitOnce(t: TestContext, f: Fixture, call: string, script: string) {
  const bin = join(f.base, "git-once");
  mkdirSync(bin);
  const real = execFileSync("which", ["git"], { encoding: "utf8" }).trim();
  writeFileSync(join(bin, "git"), `#!/bin/sh
if [ "$1 $2 $3" = "${call}" ] && mkdir '${bin}/used' 2>/dev/null; then ${script}; fi
exec '${real}' "$@"
`, { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${bin}:${path}`;
  t.after(() => { process.env.PATH = path; });
}

test("an update merges the commit it checked, though another phase fetched a newer one", async (t) => {
  const f = await migrated(t);
  f.pushMain({ "a.txt": "1\n" });
  const target = f.git("rev-parse", "origin/main");
  f.pushMain({ [DB]: schema(4, "b") });
  gitOnce(t, f, "rev-parse origin/main ", `echo ${target}; exit 0`);
  assert.equal(update(f.root).next.step, "publish");
  assert.equal(recorded(f.root).base, target);
});

test("a fetch that meets another phase's lock is tried again", (t) => {
  const f = started(t);
  f.pushMain({ "a.txt": "1\n" });
  gitOnce(t, f, "fetch origin main", "echo 'error: cannot lock ref' >&2; exit 1");
  assert.equal(update(f.root).next.step, "task");
  assert.equal(recorded(f.root).base, f.git("rev-parse", "origin/main"));
});

const HOLD_ROLES = ["correctness-reviewer", "requirements-reviewer", "testing-reviewer"];
const holdReport = (f: Fixture, findings: Finding[] = []) => reviewReport(f, {
  findings,
  coverage: HOLD_ROLES.map((role) => ({ role, head: f.head(), status: "reviewed", evidence: "Read the resolution" })),
});

test("a conflict goes to a resolver and the run is held", async (t) => {
  const f = await conflicting(t);
  const before = f.head();
  const target = f.git("rev-parse", "origin/main");
  assert.deepEqual(land(f.root).next, { step: "resolve", target, conflicts: ["shared file.txt"] });
  assert.equal(f.head(), before);
  assert.equal(f.git("status", "--porcelain"), "");
  resolve(f);
  assert.equal(nextStep(f.root)?.step, "land");
  assert.equal(land(f.root).next.step, "publish");
  const { landing } = recorded(f.root);
  assert.equal(landing?.hold, "conflict resolved by an agent");
  assert.equal(landing?.reviewed, before);
  assert.equal(landing?.resolving, undefined);
  pushed(f);
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "review");
  review(f.root, holdReport(f));
  assert.deepEqual(nextStep(f.root), { step: "held", reason: "conflict resolved by an agent", blockers: [] });
  assert.equal(land(f.root).next.step, "held");
  assert.deepEqual(mergeCalls(f.gh), []);
});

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

test("a resolver's commit must merge the recorded target onto the run's head", async (t) => {
  const f = await conflicting(t);
  land(f.root);
  f.pushMain({ "later.txt": "x\n" });
  resolve(f);
  assert.throws(() => land(f.root), /isn't the expected merge of main/);
});

test("main moving while a resolver works costs one more lap", async (t) => {
  const f = await conflicting(t);
  const target = f.git("rev-parse", "origin/main");
  land(f.root);
  f.pushMain({ "later.txt": "x\n" });
  resolve(f, target);
  assert.equal(land(f.root).next.step, "publish");
  assert.equal(land(f.root).next.step, "publish");
  assert.equal(recorded(f.root).landing?.laps, 2);
  assert.equal(recorded(f.root).landing?.hold, "conflict resolved by an agent");
});

test("the hold review needs its three reviewers", async (t) => {
  const f = await conflicting(t);
  land(f.root);
  resolve(f);
  land(f.root);
  pushed(f);
  await ci(f.root);
  const report = holdReport(f);
  assert.throws(() => review(f.root, { ...report, coverage: report.coverage.slice(1) }), /correctness-reviewer/);
});

test("a blocker in the hold review is fixed once, then shown to Paul", async (t) => {
  const f = await conflicting(t);
  land(f.root);
  resolve(f);
  land(f.root);
  pushed(f);
  await ci(f.root);
  review(f.root, holdReport(f, [blocker]));
  assert.equal(nextStep(f.root)?.step, "fix-review");
  f.commit("Repair");
  fix(f.root);
  assert.deepEqual(recorded(f.root).landing?.fixed, ["review"]);
  pushed(f);
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "review");
  review(f.root, holdReport(f, [blocker]));
  assert.deepEqual(nextStep(f.root), { step: "held", reason: "conflict resolved by an agent", blockers: [blocker] });
});

test("a fix after taking main in holds the run, and a second CI failure asks Paul", async (t) => {
  const f = await readied(t);
  f.pushMain({ "other.txt": "from main\n" });
  land(f.root);
  pushed(f);
  f.gh.reply("run list", ciRow("completed", "failure"));
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "fix-ci");
  f.commit("Repair");
  fix(f.root);
  assert.equal(recorded(f.root).landing?.hold, "fixed after merging main");
  assert.deepEqual(recorded(f.root).landing?.fixed, ["ci"]);
  pushed(f);
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "ask");
});

test("a waived blocker holds the run before any update", async (t) => {
  const f = await readied(t, [{ ...blocker, waived: "Paul: by design" }]);
  f.pushMain({ "other.txt": "from main\n" });
  const before = f.head();
  assert.deepEqual(land(f.root).next, { step: "held", reason: "a blocker was waived", blockers: [] });
  assert.equal(f.head(), before);
});

test("a held run takes main in again and stays held", async (t) => {
  const f = await readied(t, [{ ...blocker, waived: "Paul: by design" }]);
  land(f.root);
  f.pushMain({ "other.txt": "from main\n" });
  assert.equal(land(f.root).next.step, "publish");
  pushed(f);
  await ci(f.root);
  assert.equal(nextStep(f.root)?.step, "held");
  assert.equal(land(f.root).next.step, "held");
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("land closes a held run that Paul merged", async (t) => {
  const f = await readied(t, [{ ...blocker, waived: "Paul: by design" }]);
  land(f.root);
  f.gh.reply("pr list", [pr(f.head(), { isDraft: false, state: "MERGED" })]);
  assert.equal(nextStep(f.root)?.step, "land");
  assert.equal(land(f.root).next.step, "done");
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("a commit made after the review is never merged unread", async (t) => {
  const f = await readied(t);
  f.commit("Repair");
  fix(f.root);
  pushed(f);
  await ci(f.root);
  assert.equal(land(f.root).next.step, "review");
  assert.deepEqual(mergeCalls(f.gh), []);
  assert.equal(recorded(f.root).done, false);
});

test("ready can't restart a landing and clear its hold", async (t) => {
  const f = await conflicting(t);
  land(f.root);
  resolve(f);
  land(f.root);
  pushed(f);
  await ci(f.root);
  review(f.root, holdReport(f));
  await assert.rejects(ready(f.root, noWait), /already landing/);
  assert.equal(recorded(f.root).landing?.hold, "conflict resolved by an agent");
  assert.equal(land(f.root).next.step, "held");
  assert.deepEqual(mergeCalls(f.gh), []);
});

test("a merge that fails without a conflict leaves the checkout clean", async (t) => {
  const f = await readied(t);
  f.pushMain({ "other.txt": "from main\n" });
  mkdirSync(join(f.base, "no-hooks"));
  writeFileSync(join(f.base, "no-hooks", "pre-merge-commit"), "#!/bin/sh\necho refused by hook >&2\nexit 1\n", { mode: 0o755 });
  const before = f.head();
  assert.throws(() => land(f.root), /git merge/);
  assert.equal(f.head(), before);
  assert.equal(f.git("status", "--porcelain"), "");
  assert.equal(recorded(f.root).landing?.laps, 0);
});

test("a difference from the spec waits for Paul's decision before the review", async (t) => {
  const f = published(t);
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 } });
  note(f.root, "Task 1: the helper is called x");
  note(f.root, "Task 2: Differs from the spec: a child can outlive the kill (31)");
  const next = nextStep(f.root);
  assert.equal(next?.step, "ask");
  assert.match(next?.step === "ask" ? next.reason : "", /^2: Task 2: .*\(31\)$/m);
  assert.throws(() => note(f.root, "Decided 1: fine"), /no open difference/);
  note(f.root, "Decided 2: accepted. Differs from the spec: yes, on purpose");
  assert.throws(() => note(f.root, "Decided 2: again"), /no open difference/);
  assert.equal(nextStep(f.root)?.step, "review");
});

test("a difference from the spec is asked while CI runs", (t) => {
  const f = published(t);
  note(f.root, "Task 1: Differs from the spec: the label is wrong. Breaks: none");
  assert.equal(nextStep(f.root)?.step, "ask");
  note(f.root, "Decided 1: accepted");
  assert.equal(nextStep(f.root)?.step, "ci");
});

test("a failed run brings the blockers of a review of the same commit", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [blocker, advice] }));
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "failed", runId: 5, attempt: 1 } });
  assert.deepEqual(nextStep(f.root), { step: "fix-ci", runId: 5, attempt: 1, blockers: [blocker] });
  round(f.root, "ci");
  round(f.root, "review");
  f.commit("Repair both");
  fix(f.root);
  assert.equal(nextStep(f.root)?.step, "publish");
  f.gh.reply("pr list", [pr(f.head())]);
  assert.equal(nextStep(f.root)?.step, "ci");
});

test("only a difference that breaks nothing can be deferred", (t) => {
  const f = published(t);
  save(f.root, { ...recorded(f.root), ci: { head: f.head(), result: "passed", runId: 5, attempt: 1 } });
  note(f.root, "Task 1: Differs from the spec: the Host check is missing. Breaks: security");
  note(f.root, "Task 1: Differs from the spec: the label is wrong. Breaks: none");
  const issue = "deferred, https://github.com/o/r/issues/9";
  assert.throws(() => note(f.root, `Decided 1: ${issue}`), /doesn't end with "Breaks: none"/);
  note(f.root, `Decided 2: ${issue}`);
  const next = nextStep(f.root);
  assert.match(next?.step === "ask" ? next.reason : "", /^1: Task 1: .*security$/m);
});

test("ready refuses an undecided difference from the spec", async (t) => {
  const f = await reviewed(t);
  note(f.root, "Differs from the spec: found after the review");
  await assert.rejects(ready(f.root, noWait), /difference from the spec/);
  assert.deepEqual(readyCalls(f.gh), []);
});

const DB = "apps/server/jobs.py";
const schema = (version: number, columns = "a") => `COLUMNS = "${columns}"\n\n\n\n\n\nSCHEMA_VERSION = ${version}\n`;

// A reviewed run that took a database from version 3 to 4.
async function migrated(t: TestContext) {
  const f = fixture(t);
  f.pushMain({ [DB]: schema(3) });
  f.git("merge", "--no-edit", "main");
  start(f.root, PLAN_PATH);
  f.commit("First", { [PLAN_PATH]: marked("xx "), [DB]: schema(4) });
  task(f.root, 1);
  f.commit("Second", { [PLAN_PATH]: marked("xxx") });
  task(f.root, 2);
  f.gh.reply("pr list", [pr(f.head())]);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  review(f.root, reviewReport(f));
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  return f;
}

test("ready leaves a database version main also changed to landing", async (t) => {
  const f = await migrated(t);
  f.pushMain({ [DB]: schema(4) });
  await ready(f.root, noWait);
  assert.deepEqual(land(f.root).next, { step: "resolve", target: f.git("rev-parse", "origin/main"), conflicts: [DB] });
});

test("ready names an open phase that changed the same database", async (t) => {
  const f = await migrated(t);
  const other = (name: string, files: Files) => {
    f.git("switch", "-c", name, "main");
    f.commit(name, files);
    f.git("switch", "feature");
  };
  other("v2-phase-9a", { [DB]: schema(5) });
  other("v2-phase-9b", { "other.txt": "x\n" });
  other("feat/model-choice", { [DB]: schema(5) });
  other("idea", { [DB]: schema(4) });
  f.git("branch", "v2-phase-8", "main"); // Already in main.
  assert.deepEqual((await ready(f.root, noWait)).schemaClashes,
    [{ branch: "feat/model-choice", path: DB }, { branch: "v2-phase-9a", path: DB }]);
});

test("a database version main also changed goes to a resolver, though Git merges it cleanly", async (t) => {
  const f = await migrated(t);
  await ready(f.root, noWait);
  const before = f.head();
  f.pushMain({ [DB]: schema(4, "b") });
  const target = f.git("rev-parse", "origin/main");
  assert.deepEqual(land(f.root).next, { step: "resolve", target, conflicts: [DB] });
  assert.equal(f.head(), before);
  f.git("merge", "--no-edit", "origin/main");
  assert.throws(() => land(f.root), /needs a SCHEMA_VERSION above main's/);
  f.git("reset", "-q", "--hard", before);
  f.git("merge", "--no-commit", "origin/main");
  f.commit("Merge main", { [DB]: schema(5, "b") });
  assert.equal(land(f.root).next.step, "publish");
  assert.equal(recorded(f.root).landing?.hold, "conflict resolved by an agent");
  // Settled once, it is no clash the next time main moves.
  f.pushMain({ "later.txt": "x\n" });
  assert.equal(land(f.root).next.step, "publish");
});

test("land refuses its own merge when it hides a database clash", async (t) => {
  const f = await migrated(t);
  await ready(f.root, noWait);
  f.pushMain({ [DB]: schema(4, "b") });
  f.git("merge", "--no-edit", "origin/main");
  assert.throws(() => land(f.root), /new SCHEMA_VERSION/);
});

test("a merge of main accepted before landing needs its own database version", async (t) => {
  const f = await migrated(t);
  const before = f.head();
  f.pushMain({ [DB]: schema(4, "b") });
  f.git("merge", "--no-edit", "main");
  assert.throws(() => start(f.root, PLAN_PATH, { accept: true }), /needs a SCHEMA_VERSION above main's/);
  f.git("reset", "-q", "--hard", before);
  f.git("merge", "--no-commit", "main");
  f.commit("Merge main", { [DB]: schema(5, "b") });
  assert.equal(start(f.root, PLAN_PATH, { accept: true }).head, f.head());
});

test("declaring a rule file keeps the review, and any other plan change needs a full one", async (t) => {
  const f = await reviewed(t);
  const { review: kept } = recorded(f.root);
  const declares = marked("xxx").replace("# Plan\n", "# Plan\n\n**Rule files changed:** `AGENTS.md`\n");
  f.commit("Declare", { [PLAN_PATH]: declares });
  assert.deepEqual(start(f.root, PLAN_PATH, { accept: true }).review, kept);
  f.commit("Change", { [PLAN_PATH]: declares.replace("First", "Another") });
  assert.equal(start(f.root, PLAN_PATH, { accept: true }).review?.head, "");
});

test("a rule file declared together with other work needs a full review", async (t) => {
  const f = await reviewed(t);
  f.commit("Declare and more", { [PLAN_PATH]: marked("xxx").replace("# Plan\n", "# Plan\n\n**Rule files changed:** `AGENTS.md`\n"), "more.txt": "x\n" });
  assert.equal(start(f.root, PLAN_PATH, { accept: true }).review?.head, "");
});
