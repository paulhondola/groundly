import { lstatSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { branch, git, head, isAncestor, isClean, requireCondition } from "./git.mjs";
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
const approvedPlan = (root, run) => parsePlan(git(root, "cat-file", "blob", run.planBlob));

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
