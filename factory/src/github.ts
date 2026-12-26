import { unguarded, type WriteGuard } from "./claim.ts";
import { readdirSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { fetchMain, gh, git, head, isAncestor, isClean, requireCondition } from "./git.ts";
import { approvedPlan, BREAKS, checkFiles, knownBlockers, loadActive, openBlockers, openDifferences, pendingTask, save, type CiRecord, type Finding, type Review, type Run } from "./run.ts";
import { openPhaseClashes } from "./schema.ts";
import { phaseWorkspace } from "./workspace.ts";

export interface PullRequest {
  number: number;
  url: string;
  state: "OPEN" | "CLOSED" | "MERGED";
  isDraft: boolean;
  isCrossRepository: boolean;
  baseRefName: string;
  headRefOid: string;
  mergeable: "MERGEABLE" | "CONFLICTING" | "UNKNOWN";
}

interface WorkflowRun {
  databaseId: number;
  status: string;
  conclusion: string;
  attempt: number;
}

interface Job {
  databaseId: number;
  name: string;
  status: string;
  conclusion: string;
}

export interface CiOutcome {
  // `failing` and `review` come while the run goes on, and aren't recorded.
  result: "passed" | "failed" | "missing" | "conflicted" | "pending" | "failing" | "review";
  runId: number | null;
  attempt: number | null;
  // With `failing`: the job that failed, and the open blockers of a review of this commit.
  job?: { id: number; name: string };
  blockers?: Finding[];
  // With `review`: the commit the last review covered.
  since?: string;
}

// The review doesn't wait for these. Any other job counts as short.
export const SLOW_JOBS = ["workspace", "browser", "macos"];

type Wait = (ms: number) => Promise<unknown>;

const PR_FIELDS = "number,url,state,isDraft,isCrossRepository,baseRefName,headRefOid,mergeable";

export function branchPrs(root: string, branch: string): PullRequest[] {
  const all: PullRequest[] = JSON.parse(
    gh(root, "pr", "list", "--head", branch, "--state", "all", "--json", PR_FIELDS));
  return all.filter((pr) => !pr.isCrossRepository);
}

// A closed or merged PR counts only if it contains the run's own work.
export function findPr(root: string, run: Run): PullRequest | null {
  const all = branchPrs(root, run.branch);
  if (run.pr) return all.find((pr) => pr.url === run.pr?.url) ?? null;
  const open = all.filter((pr) => pr.state === "OPEN");
  requireCondition(open.length < 2, "The branch has two open PRs");
  return open[0] ?? all.find((pr) => isAncestor(root, run.start, pr.headRefOid)) ?? null;
}

export function ciRun(root: string, revision: string): WorkflowRun | null {
  const [latest]: WorkflowRun[] = JSON.parse(gh(root, "run", "list", "--workflow", "ci.yml", "--commit", revision,
    "--event", "pull_request", "--limit", "1", "--json", "databaseId,status,conclusion,attempt"));
  return latest ?? null;
}

const ciRecord = (revision: string, { databaseId, conclusion, attempt }: WorkflowRun): CiRecord =>
  ({ head: revision, result: conclusion === "success" ? "passed" : "failed", runId: databaseId, attempt });

// The run at a commit it has accepted, with every task finished and the PR showing that commit.
function publishedRun(root: string): { run: Run; pr: PullRequest } {
  const run = loadActive(root);
  requireCondition(run.head === head(root), "Check the new commits first");
  requireCondition(!pendingTask(root, run), "Finish every task first");
  const pr = findPr(root, run);
  requireCondition(pr?.state === "OPEN" && pr.headRefOid === run.head, "Push this commit to an open PR first");
  return { run, pr };
}

// What can start before an unfinished run ends, or null.
function early(root: string, run: Run, { databaseId: runId, attempt }: WorkflowRun): CiOutcome | null {
  const { jobs }: { jobs: Job[] } = JSON.parse(gh(root, "run", "view", String(runId), "--json", "jobs"));
  const failed = jobs.find((job) => job.status === "completed" && !["success", "skipped", "neutral"].includes(job.conclusion));
  if (failed) {
    const blockers = knownBlockers(run);
    return { result: "failing", runId, attempt, job: { id: failed.databaseId, name: failed.name }, ...(blockers.length ? { blockers } : {}) };
  }
  if (run.review?.head === run.head || openDifferences(run).length) return null;
  // GitHub lists a new run before all its jobs.
  const short = jobs.filter((job) => !SLOW_JOBS.includes(job.name));
  const listed = short.length && SLOW_JOBS.every((name) => jobs.some((job) => job.name === name));
  if (!listed || short.some((job) => job.status !== "completed")) return null;
  return { result: "review", runId, attempt, ...(run.review?.head ? { since: run.review.head } : {}) };
}

// Looks every 30 seconds: up to 3 minutes for a run to appear, 45 minutes in all.
// Before landing it returns as soon as there is something to do, unless `whole` asks for the end of the run.
export async function ci(root: string, { wait = sleep, write = unguarded, bind = write, whole = false }:
  { wait?: Wait; write?: WriteGuard; bind?: WriteGuard; whole?: boolean } = {}): Promise<CiOutcome> {
  const { run, pr } = publishedRun(root);
  requireCondition(pr.baseRefName === "main", "The PR doesn't target main");
  const currentRun = () => {
    const current = loadActive(root);
    requireCondition(current.start === run.start && current.plan === run.plan
      && current.head === run.head && head(root) === run.head && (!current.pr || current.pr.url === pr.url),
      "The delivery or PR changed while CI was running");
    return current;
  };
  if (!run.pr) {
    bind(() => {
      const current = currentRun();
      if (!current.pr) save(root, { ...current, pr: { url: pr.url, number: pr.number } });
    });
  }

  for (let waits = 0; ; waits++) {
    const found = ciRun(root, run.head);
    if (found?.status === "completed") {
      const published = publishedRun(root);
      requireCondition(published.pr.url === pr.url && published.pr.baseRefName === "main",
        "The PR changed while CI was running");
      const latest = ciRun(root, run.head);
      requireCondition(latest?.status === "completed", "CI changed while the result was being recorded");
      return write(() => {
        const current = currentRun();
        const observed = ciRecord(current.head, latest);
        const saved = current.ci;
        const newerSaved = saved?.head === current.head && (saved.runId > observed.runId
          || (saved.runId === observed.runId && saved.attempt > observed.attempt));
        const accepted = newerSaved ? saved : observed;
        if (!newerSaved) save(root, { ...current, ci: accepted });
        return { result: accepted.result, runId: accepted.runId, attempt: accepted.attempt };
      });
    }
    const outcome = found && !whole && !run.landing ? early(root, currentRun(), found) : null;
    if (outcome) {
      return write(() => {
        const current = currentRun();
        // A result recorded for this commit is from before the run was started again.
        if (current.ci?.head === current.head) save(root, { ...current, ci: null });
        return outcome;
      });
    }
    if (!found && waits === 6) {
      // GitHub runs no PR checks on a branch that conflicts with its target.
      const conflicted = findPr(root, { ...run, pr: { url: pr.url, number: pr.number } })?.mergeable === "CONFLICTING";
      return write(() => {
        currentRun();
        return { result: conflicted ? "conflicted" : "missing", runId: null, attempt: null };
      });
    }
    if (waits === 90) {
      return write(() => {
        currentRun();
        return { result: "pending", runId: found?.databaseId ?? null, attempt: found?.attempt ?? null };
      });
    }
    await wait(30_000);
  }
}

function mergeBase(root: string): string {
  fetchMain(root);
  return git(root, "merge-base", "--all", "origin/main", "HEAD");
}

const HOLD_ROLES = ["correctness-reviewer", "requirements-reviewer", "testing-reviewer"];
// A round after a fix always has these two, and every role with an open blocker.
const FOLLOW_UP_ROLES = ["requirements-reviewer", "security-reviewer"];
const isText = (value: unknown) => typeof value === "string" && value.trim() !== "";

// The roles a report must cover, or null for all ten. Which others a fix touches is the orchestrator's call.
function requiredRoles(run: Run, open: Set<string>): string[] | null {
  // A held landing is read by three reviewers, who see only what changed since the full review.
  if (run.landing?.hold) return HOLD_ROLES;
  if (!run.review?.head) return null;
  // The same commit reported again, with a waiver added, needs the roles it had.
  if (run.review.head === run.head) return run.review.coverage.map((result) => result.role);
  return [...FOLLOW_UP_ROLES, ...open];
}

// Records the review of the current commit.
export function review(root: string, report: Review) {
  const { run, pr } = publishedRun(root);
  requireCondition(Array.isArray(report?.coverage) && Array.isArray(report?.findings), "Not a review report");
  requireCondition(report.head === run.head, "The review is stale: it covers another commit");
  requireCondition(report.mergeBase === mergeBase(root), "The review used another merge base");
  const held = Boolean(run.landing?.hold);
  const open = new Set(run.review ? openBlockers(run.review).map((finding) => finding.role) : []);
  const required = requiredRoles(run, open);
  for (const file of readdirSync(join(root, ".claude/agents"))) {
    const role = file.replace(/\.md$/, "");
    if (!role.endsWith("-reviewer") || (required && !required.includes(role))) continue;
    requireCondition(report.coverage.some((result) => result?.role === role && result.head === run.head &&
      ["reviewed", "no applicable change"].includes(result.status) && isText(result.evidence)),
    `The review is missing a complete result from ${role}`);
    requireCondition(!open.has(role) || !report.coverage.some((result) => result.role === role && result.status === "no applicable change"),
      `${role} has an open blocker from the last review, so it must review whether that is fixed`);
  }
  for (const finding of report.findings) {
    requireCondition(["blocker", "advice"].includes(finding?.severity), "A finding's severity is blocker or advice");
    requireCondition(finding.waived === undefined || isText(finding.waived), "A waived blocker needs Paul's reason");
    if (finding.severity !== "blocker") continue;
    const breaks = finding.breaks ?? [];
    const nothing = breaks.length === 1 && breaks[0] === "none";
    requireCondition(nothing || (breaks.length && breaks.every((word) => BREAKS.includes(word))),
      `A blocker says what it breaks: ${BREAKS.join(", ")} or none`);
    if (finding.deferred === undefined) continue;
    const issues = pr.url.replace(/pull\/\d+$/, "issues/");
    requireCondition(finding.deferred.startsWith(issues) && /^\d+$/.test(finding.deferred.slice(issues.length)),
      `A deferred blocker needs the URL of its issue: ${issues}<number>`);
    requireCondition(nothing, `Only a blocker that breaks nothing can be deferred: ${breaks.join(", ")} can't wait`);
  }
  // A later review reads only the fix, so earlier advice and waivers it doesn't mention still count.
  // Only an open blocker replaces a waiver: the same finding as advice, or deferred, would let the PR merge without Paul.
  const kept = (run.review?.findings ?? []).filter((old) => (old.severity === "advice" || old.waived || old.deferred)
    && !report.findings.some((found) => found.role === old.role && found.where === old.where && found.problem === old.problem
      && (old.severity === "advice" || (found.severity === "blocker" && !(old.waived && found.deferred && !found.waived)))));
  const combined = { ...report, findings: [...report.findings, ...kept] };
  save(root, { ...run, review: combined, ...(run.landing && held ? { landing: { ...run.landing, reviewed: run.head } } : {}) });
  return { blockers: openBlockers(combined), advice: adviceIn(combined) };
}

const adviceIn = (report: Review) => report.findings.filter((finding) => finding.severity === "advice");

// Rechecks everything against GitHub, then takes the PR out of draft.
export async function ready(root: string, { wait = sleep, write = unguarded }: { wait?: Wait; write?: WriteGuard } = {}) {
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  let { run, pr } = publishedRun(root);
  // A second `ready` would start the landing over and drop its hold.
  requireCondition(!run.landing, "The PR is already landing");
  requireCondition(pr.baseRefName === "main", "The PR doesn't target main");
  const report = run.review;
  requireCondition(report?.head === run.head, "This commit has no review");
  requireCondition(report.mergeBase === mergeBase(root), "The merge base changed since the review");
  requireCondition(!openBlockers(report).length, "The review has open blockers");
  requireCondition(!openDifferences(run).length, "Paul hasn't decided on every difference from the spec");
  const phaseClashes = openPhaseClashes(root);
  checkFiles(root, run.base, approvedPlan(root, run).body);

  const checked = run;
  const checkedPr = pr.url;
  for (let waits = 0; pr.mergeable === "UNKNOWN" && waits < 6; waits++) {
    await wait(10_000);
    ({ run, pr } = publishedRun(root));
    requireCondition(run.start === checked.start && run.head === checked.head, "The delivery changed while waiting for GitHub");
  }
  return write(() => {
    ({ run, pr } = publishedRun(root));
    requireCondition(!run.landing, "The PR is already landing");
    requireCondition(run.start === checked.start && run.head === checked.head && pr.url === checkedPr && isClean(root), "The delivery changed while waiting for GitHub");
    requireCondition(pr.baseRefName === "main" && run.review?.head === run.head
      && run.review.mergeBase === mergeBase(root) && !openBlockers(run.review).length,
      "The review or PR changed while waiting for GitHub");
    const finalReport = run.review;
    const found = ciRun(root, run.head);
    if (found?.status !== "completed" || found.conclusion !== "success") {
      save(root, { ...run, ci: found?.status === "completed" ? ciRecord(run.head, found) : null });
      throw new Error("CI hasn't passed for this commit");
    }
    // Landing settles a conflict with main.
    requireCondition(pr.mergeable !== "UNKNOWN", "GitHub hasn't worked out whether the PR conflicts with main");

    const binding = { url: pr.url, number: pr.number };
    if (pr.isDraft) {
      save(root, { ...run, pr: binding, readyPending: true });
      gh(root, "pr", "ready", String(pr.number));
      const after = findPr(root, { ...run, pr: { url: pr.url, number: pr.number } });
      if (after?.headRefOid !== run.head) {
        gh(root, "pr", "ready", String(pr.number), "--undo");
        save(root, { ...run, pr: binding, readyPending: false });
        throw new Error("The PR moved to another commit while it was being marked ready, so it is a draft again");
      }
    }
    const hold = run.resolved?.length ? "conflict resolved by an agent"
      : phaseWorkspace(root)?.here ? "delivered from a project thread" : undefined;
    save(root, { ...run, landing: { reviewed: run.head, laps: 0, fixed: [], ...(hold ? { hold } : {}) }, pr: binding, readyPending: false });
    return {
      number: pr.number,
      url: pr.url,
      advice: adviceIn(finalReport),
      waived: finalReport.findings.filter((finding) => finding.waived),
      deferred: finalReport.findings.filter((finding) => finding.deferred),
      rounds: run.rounds,
      notes: run.notes,
      schemaClashes: phaseClashes,
    };
  });
}
