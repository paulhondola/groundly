import { lstatSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { branch, git, head, isAncestor, isClean, requireCondition } from "./git.mjs";
import { findPr } from "./github.mjs";
import { parsePlan } from "./plan.mjs";

// Files that control a run. A run must not rewrite its own rules.
const DELIVERY_FILES = [
  ".claude/agents", ".claude/skills", ".claude/hooks", ".claude/settings.json",
  ".agents", ".codex", "docs/agents/review", "tooling/factory",
];
const RULE_FILES = ["AGENTS.md", "CLAUDE.md", ".claude/rules"];

const recordPath = (root) =>
  join(git(root, "rev-parse", "--absolute-git-dir"), "groundly-delivery", "run.json");

export function load(root) {
  try {
    return JSON.parse(readFileSync(recordPath(root), "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

export function save(root, run) {
  const path = recordPath(root);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path + ".tmp", JSON.stringify(run, null, 2) + "\n", { flush: true });
  renameSync(path + ".tmp", path);
  return run;
}

const planAt = (root, revision, path) => parsePlan(git(root, "show", `${revision}:${path}`));
export const approvedPlan = (root, run) => parsePlan(git(root, "cat-file", "blob", run.planBlob));

export function checkFiles(root, base, planBody) {
  const changed = (paths) =>
    git(root, "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--", ...paths)
      .split("\0").filter(Boolean);
  const [delivery] = changed(DELIVERY_FILES);
  requireCondition(!delivery, `The branch changes a delivery file: ${delivery}`);
  const rule = changed(RULE_FILES).find((path) => !planBody.includes(path));
  requireCondition(!rule, `The branch changes a rule file the plan doesn't name: ${rule}`);
}

function checkPlan({ tasks, stray }) {
  requireCondition(tasks.length && !stray && tasks.every((task) => task.marks.length),
    "Every box must sit under a numbered task, and every task needs a box");
  const twice = tasks.find((task, i) => tasks.findIndex((other) => other.number === task.number) !== i);
  requireCondition(!twice, `Task ${twice?.number} appears twice`);
}

function readCommittedPlan(root, path) {
  try {
    return planAt(root, "HEAD", path);
  } catch {
    throw new Error(`The plan isn't committed on this branch: ${path}`);
  }
}

// Why Paul has to accept the committed work before the run continues, or null.
function needsAcceptance(root, run) {
  if (planAt(root, "HEAD", run.plan).body !== approvedPlan(root, run).body) {
    return "The plan changed since it was approved:\n" +
      git(root, "diff", run.planBlob, `HEAD:${run.plan}`);
  }
  if (git(root, "rev-list", "--merges", `${run.head}..HEAD`)) {
    return "The branch has a merge commit this run hasn't accepted";
  }
  return null;
}

export function start(root, planPath, { accept = false } = {}) {
  const current = load(root);
  const workBranch = branch(root);
  if (current && !current.done) {
    requireCondition(current.plan === planPath && current.branch === workBranch,
      `A run is unfinished for ${current.plan} on branch ${current.branch}`);
    if (!accept) {
      const reason = needsAcceptance(root, current);
      requireCondition(!reason, reason);
      checkFiles(root, current.base, approvedPlan(root, current).body);
      return current;
    }
  }

  requireCondition(workBranch && workBranch !== "main", "Switch to the plan's work branch first");
  requireCondition(/^docs\/superpowers\/plans\/[\w.-]+\.md$/.test(planPath), `Invalid plan path: ${planPath}`);
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  const plan = readCommittedPlan(root, planPath);
  requireCondition(lstatSync(join(root, planPath)).isFile(), `Invalid plan path: ${planPath} is a symlink`);
  checkPlan(plan);
  git(root, "fetch", "origin", "main");
  const planBlob = git(root, "rev-parse", `HEAD:${planPath}`);

  if (current && !current.done) {
    const base = git(root, "merge-base", "origin/main", "HEAD");
    checkFiles(root, base, plan.body);
    return save(root, { ...current, base, planBlob, head: head(root) });
  }

  requireCondition(plan.tasks.some((task) => task.marks.includes(false)), "The plan has nothing left to do");
  const base = git(root, "rev-parse", "origin/main");
  requireCondition(isAncestor(root, base, "HEAD"), "The branch doesn't contain the current origin/main");
  checkFiles(root, base, plan.body);
  return save(root, {
    plan: planPath,
    branch: workBranch,
    base,
    start: head(root),
    head: head(root),
    planBlob,
    rounds: { ci: { heads: [], limit: 3 }, review: { heads: [], limit: 2 } },
    notes: [],
    ci: null,
    review: null,
    done: false,
  });
}

export function loadActive(root) {
  const run = load(root);
  requireCondition(run && !run.done, "No delivery run is in progress");
  requireCondition(branch(root) === run.branch, `The run belongs to branch ${run.branch}`);
  return run;
}

// The first task that isn't finished at the last accepted commit.
export function pendingTask(root, run) {
  const task = planAt(root, run.head, run.plan).tasks.find(({ marks }) => marks.includes(false));
  return task ? { number: task.number, title: task.title } : null;
}

// Moves the run to HEAD once every commit since the last accepted one is proven
// to belong to it. `number` is the finished task, or null for a fix.
function acceptCommits(root, run, number) {
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  requireCondition(isAncestor(root, run.head, "HEAD"), "The branch history was rewritten during the run");
  requireCondition(head(root) !== run.head, "There are no new commits");
  requireCondition(!git(root, "rev-list", "--merges", `${run.head}..HEAD`), "The new commits include a merge");
  const before = planAt(root, run.head, run.plan);
  const after = planAt(root, "HEAD", run.plan);
  requireCondition(after.body === approvedPlan(root, run).body, "The plan changed since it was approved");
  checkFiles(root, run.base, after.body);
  after.tasks.forEach((task, i) => {
    if (task.number === number) {
      requireCondition(task.marks.every(Boolean), `Task ${number} has unticked boxes`);
    } else {
      requireCondition(task.marks.every((mark, j) => mark === before.tasks[i].marks[j]),
        `The commits changed other boxes, in Task ${task.number}`);
    }
  });
  return save(root, { ...run, head: head(root) });
}

export function task(root, number) {
  const run = loadActive(root);
  const next = pendingTask(root, run);
  requireCondition(next, "Every task is already finished");
  requireCondition(next.number === number, `Task ${next.number} is next`);
  return acceptCommits(root, run, number);
}

export function fix(root) {
  const run = loadActive(root);
  const next = pendingTask(root, run);
  requireCondition(!next, `Task ${next?.number} is next`);
  return acceptCommits(root, run, null);
}

export function note(root, text) {
  requireCondition(text?.trim(), "The note is empty");
  const run = loadActive(root);
  return save(root, { ...run, notes: [...run.notes, text.trim()] });
}

export function round(root, kind, { extra = false } = {}) {
  requireCondition(["ci", "review"].includes(kind), "A round is ci or review");
  const run = loadActive(root);
  const { heads, limit } = run.rounds[kind];
  if (heads.includes(head(root))) return run;
  const allowed = limit + (extra ? 1 : 0);
  requireCondition(heads.length < allowed, `No ${kind} rounds left (${limit} used)`);
  const rounds = { ...run.rounds, [kind]: { heads: [...heads, head(root)], limit: allowed } };
  return save(root, { ...run, rounds });
}

export const openBlockers = (review) =>
  review.findings.filter((finding) => finding.severity === "blocker" && !finding.waived);

function nextAfterTasks(run, pr, revision) {
  if (pr && pr.state !== "OPEN") return { step: "ask", reason: `PR ${pr.url} was ${pr.state.toLowerCase()} during the run` };
  if (pr && pr.baseRefName !== "main") return { step: "ask", reason: `PR ${pr.url} doesn't target main` };
  if (pr?.headRefOid !== revision) return { step: "publish" };
  if (run.ci?.head !== revision) return { step: "ci" };
  if (run.ci.result === "failed") return { step: "fix-ci", runId: run.ci.runId, attempt: run.ci.attempt };
  if (run.review?.head !== revision) return { step: "review" };
  const blockers = openBlockers(run.review);
  return blockers.length ? { step: "fix-review", blockers } : { step: "ready" };
}

export function status(root) {
  const run = load(root);
  if (!run) return null;
  const report = (next, pr = null) => ({
    plan: run.plan, branch: run.branch, head: run.head, dirty: !isClean(root), next,
    rounds: run.rounds, notes: run.notes, pr,
  });
  if (run.done) return report({ step: "done" });
  loadActive(root);
  const reason = needsAcceptance(root, run);
  if (reason) return report({ step: "ask", reason });
  const pending = pendingTask(root, run);
  const named = pending && { task: pending.number, title: pending.title };
  const revision = head(root);
  if (revision !== run.head) return report(pending ? { step: "check-task", ...named } : { step: "check-fix" });
  if (pending) return report({ step: "task", ...named });
  const pr = findPr(root, run);
  return report(nextAfterTasks(run, pr, revision), pr);
}
