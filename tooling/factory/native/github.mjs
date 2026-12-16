import { readdirSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { gh, git, head, isAncestor, isClean, requireCondition } from "./git.mjs";
import { approvedPlan, checkFiles, loadActive, openBlockers, pendingTask, save } from "./run.mjs";

const PR_FIELDS = "number,url,state,isDraft,isCrossRepository,baseRefName,headRefOid,mergeable";

// The PR this run uses. A closed or merged PR counts only if it contains the
// run's own work, so one left over from a reused branch is ignored.
export function findPr(root, run) {
  const found = JSON.parse(gh(root, "pr", "list", "--head", run.branch, "--state", "all", "--json", PR_FIELDS))
    .filter((pr) => !pr.isCrossRepository);
  const open = found.filter((pr) => pr.state === "OPEN");
  requireCondition(open.length < 2, "The branch has two open PRs");
  return open[0] ?? found.find((pr) => isAncestor(root, run.start, pr.headRefOid)) ?? null;
}

export function ciRun(root, revision) {
  const [latest] = JSON.parse(gh(root, "run", "list", "--workflow", "ci.yml", "--commit", revision,
    "--event", "pull_request", "--limit", "1", "--json", "databaseId,status,conclusion,attempt"));
  return latest ?? null;
}

const ciRecord = (revision, { databaseId, conclusion, attempt }) =>
  ({ head: revision, result: conclusion === "success" ? "passed" : "failed", runId: databaseId, attempt });

// The run at a commit it has accepted, with every task finished and the PR showing that commit.
function publishedRun(root) {
  const run = loadActive(root);
  requireCondition(run.head === head(root), "Check the new commits first");
  requireCondition(!pendingTask(root, run), "Finish every task first");
  const pr = findPr(root, run);
  requireCondition(pr?.state === "OPEN" && pr.headRefOid === run.head, "Push this commit to an open PR first");
  return { run, pr };
}

// Looks every 30 seconds: up to 3 minutes for a run to appear, 45 minutes in all.
export async function ci(root, { wait = sleep } = {}) {
  const { run } = publishedRun(root);
  for (let waits = 0; ; waits++) {
    const found = ciRun(root, run.head);
    if (found?.status === "completed") {
      const record = ciRecord(run.head, found);
      // Reload: notes may have been added during the wait.
      save(root, { ...loadActive(root), ci: record });
      return { result: record.result, runId: record.runId, attempt: record.attempt };
    }
    if (!found && waits === 6) {
      // GitHub runs no PR checks on a branch that conflicts with its target.
      const conflicted = findPr(root, run)?.mergeable === "CONFLICTING";
      return { result: conflicted ? "conflicted" : "missing", runId: null, attempt: null };
    }
    if (waits === 90) return { result: "pending", runId: found?.databaseId ?? null, attempt: found?.attempt ?? null };
    await wait(30_000);
  }
}

function mergeBase(root) {
  git(root, "fetch", "origin", "main");
  return git(root, "merge-base", "--all", "origin/main", "HEAD");
}

const isText = (value) => typeof value === "string" && value.trim() !== "";

// Records the ten-role review of the current commit.
export function review(root, report) {
  const { run } = publishedRun(root);
  requireCondition(Array.isArray(report?.coverage) && Array.isArray(report?.findings), "Not a review report");
  requireCondition(report.head === run.head, "The review is stale: it covers another commit");
  requireCondition(report.mergeBase === mergeBase(root), "The review used another merge base");
  for (const file of readdirSync(join(root, "docs/agents/review/roles"))) {
    const role = file.replace(/\.md$/, "");
    requireCondition(report.coverage.some((result) => result?.role === role && result.head === run.head &&
      ["reviewed", "no applicable change"].includes(result.status) && isText(result.evidence)),
    `The review is missing a complete result from ${role}`);
  }
  for (const finding of report.findings) {
    requireCondition(["blocker", "advice"].includes(finding?.severity), "A finding's severity is blocker or advice");
    requireCondition(finding.waived === undefined || isText(finding.waived), "A waived blocker needs Paul's reason");
  }
  save(root, { ...run, review: report });
  return { blockers: openBlockers(report), advice: adviceIn(report) };
}

const adviceIn = (report) => report.findings.filter((finding) => finding.severity === "advice");

// Rechecks everything against GitHub, then takes the PR out of draft.
export async function ready(root, { wait = sleep } = {}) {
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  let { run, pr } = publishedRun(root);
  requireCondition(pr.baseRefName === "main", "The PR doesn't target main");
  requireCondition(run.review?.head === run.head, "This commit has no review");
  requireCondition(run.review.mergeBase === mergeBase(root), "The merge base changed since the review");
  requireCondition(!openBlockers(run.review).length, "The review has open blockers");
  checkFiles(root, run.base, approvedPlan(root, run).body);

  const found = ciRun(root, run.head);
  if (found?.status !== "completed" || found.conclusion !== "success") {
    save(root, { ...run, ci: found?.status === "completed" ? ciRecord(run.head, found) : null });
    throw new Error("CI hasn't passed for this commit");
  }
  for (let waits = 0; pr.mergeable === "UNKNOWN" && waits < 6; waits++) {
    await wait(10_000);
    ({ run, pr } = publishedRun(root));
  }
  requireCondition(pr.mergeable === "MERGEABLE", pr.mergeable === "UNKNOWN"
    ? "GitHub hasn't worked out whether the PR conflicts with main"
    : "The PR conflicts with main");

  if (pr.isDraft) {
    gh(root, "pr", "ready", String(pr.number));
    const after = findPr(root, run);
    if (after?.headRefOid !== run.head) {
      gh(root, "pr", "ready", String(pr.number), "--undo");
      throw new Error("The PR moved to another commit while it was being marked ready, so it is a draft again");
    }
  }
  save(root, { ...run, done: true });
  return {
    number: pr.number,
    url: pr.url,
    advice: adviceIn(run.review),
    waived: run.review.findings.filter((finding) => finding.waived),
    rounds: run.rounds,
    notes: run.notes,
  };
}
