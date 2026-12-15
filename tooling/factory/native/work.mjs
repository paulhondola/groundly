import { branch, clean, git, head, requireCondition } from "./git.mjs";
import { boxes } from "./plan.mjs";
import { status, writeState } from "./state.mjs";

function activeRun(root, id) {
  const run = status(root);
  requireCondition(run?.id === id && run.scope.root === root, "Wrong delivery run or checkout");
  requireCondition(branch(root) === run.scope.branch, "Delivery branch changed");
  clean(root);
  return run;
}

function readPlan(root, revision, path) {
  return boxes(git(root, "show", revision + ":" + path));
}

export function beginTask(root, id) {
  const run = activeRun(root, id);
  requireCondition(run.phase === "admitted", "A task is already active or no implementation remains");
  requireCondition(head(root) === run.expectedHead, "Unexpected head before task");
  const pending = { ...run, phase: "task" };
  writeState(root, pending);
  return pending;
}

export function reconcileTask(root, id) {
  const run = activeRun(root, id);
  const current = head(root);
  if (current === run.expectedHead) return run;
  requireCondition(run.phase === "task", "Unexpected head outside a pending task");
  const parents = git(root, "show", "-s", "--format=%P", current).trim();
  requireCondition(parents === run.expectedHead, "Expected exactly one task commit without a merge");

  const { plan, start } = run.scope;
  const approved = readPlan(root, start, plan);
  const before = readPlan(root, run.expectedHead, plan);
  const after = readPlan(root, current, plan);
  requireCondition(approved.body === before.body && approved.body === after.body, "Plan requirements changed");
  requireCondition(before.marks.every((mark, i) => !mark || after.marks[i]), "Plan progress reverted");
  requireCondition(after.marks[before.marks.indexOf(false)], "Commit did not complete the next plan step");

  const paths = git(root, "diff", "--name-only", "-z", "--no-renames", run.expectedHead, current)
    .split("\0").filter(Boolean);
  requireCondition(paths.some((path) => path !== plan), "Checkbox-only task commit");
  requireCondition(!paths.some((path) => path === "AGENTS.md" || path === "CLAUDE.md" ||
    path.endsWith("/AGENTS.md") || path.endsWith("/CLAUDE.md") ||
    path.startsWith(".claude/") || path.startsWith(".agents/") ||
    path.startsWith("tooling/factory/native/") || path.startsWith("docs/agents/review/")),
  "Delivery controls changed during implementation");

  const completed = {
    ...run,
    expectedHead: current,
    phase: after.marks.every(Boolean) ? "checks" : "admitted",
  };
  writeState(root, completed);
  return completed;
}
