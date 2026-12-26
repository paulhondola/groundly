import { fetchMain, gh, git, head, isAncestor, isClean, ownMerge, requireCondition } from "./git.ts";
import { findPr } from "./github.ts";
import { approvedPlan, checkFiles, loadActive, mergedMain, openBlockers, openDifferences, pendingTask, save, status, type Landing, type Run, type Status } from "./run.ts";
import { requireRenumbered, schemaClashes } from "./schema.ts";

const LAPS = 5;
type LandingRun = Run & { landing: Landing };

// `merge-tree --write-tree` and `--remerge-diff` need Git 2.38.
function requireGit(root: string): void {
  const version = git(root, "--version");
  const [, major = "0", minor = "0"] = /(\d+)\.(\d+)/.exec(version) ?? [];
  requireCondition(Number(major) > 2 || (Number(major) === 2 && Number(minor) >= 38),
    `Git 2.38 or later is needed to land (found ${version})`);
}

type Conflict = { target: string; conflicts: string[] };

// The run's head and base after the merge of main at HEAD. A resolver merges the recorded target.
// Any other merge must be exactly Git's own, so it adds nothing a reviewer hasn't read.
function checkMerge(root: string, run: Run, fetched: string, resolving?: Conflict): { head: string; base: string } {
  const target = resolving?.target ?? fetched;
  const parents = git(root, "rev-list", "--parents", "-1", "HEAD").split(" ").slice(1);
  requireCondition(parents.length === 2 && parents[0] === run.head && parents[1] === target,
    "The commit isn't the expected merge of main onto this run's head");
  requireCondition(resolving || ownMerge(root, run.head, target) === git(root, "rev-parse", "HEAD^{tree}"),
    "The merge differs from Git's own merge of main");
  if (resolving) requireRenumbered(root, run.head, target);
  else requireCondition(!schemaClashes(root, run.head, target).length, "The merge needs a new SCHEMA_VERSION");
  checkFiles(root, target, approvedPlan(root, run).body);
  return { head: head(root), base: target };
}

// Merges main, or leaves the checkout at the run's head and returns the paths a resolver has to settle.
function mergeMain(root: string, run: Run, target: string): string[] | null {
  const clashes = schemaClashes(root, run.head, target);
  if (clashes.length && ownMerge(root, run.head, target)) return clashes;
  try {
    git(root, "merge", "-m", "Merge main", target);
    return null;
  } catch (error) {
    const conflicts = git(root, "diff", "--name-only", "--diff-filter=U", "-z").split("\0").filter(Boolean);
    // The checkout returns to the run's head either way. A resolver redoes the merge itself.
    try {
      git(root, "merge", "--abort");
    } catch {
      // The merge never started.
    }
    if (!conflicts.length) throw error;
    return [...new Set([...conflicts, ...clashes])];
  }
}

// Takes main in before landing.
export function update(root: string): Status {
  requireGit(root);
  const run = loadActive(root);
  requireCondition(!run.landing, "The PR is landing. Use `deliver land`");
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  const report = () => status(root) as Status;
  fetchMain(root);
  const target = git(root, "rev-parse", "origin/main");
  if (head(root) === run.head) {
    if (run.update || isAncestor(root, target, "HEAD")) return report();
    const conflicts = mergeMain(root, run, target);
    if (conflicts) {
      save(root, { ...run, update: { target, conflicts } });
      return report();
    }
  }
  const { update: resolving, ...rest } = run;
  // Main can have moved since this merge was made. The next update takes the rest.
  const merged = checkMerge(root, run, mergedMain(root, run) ?? target, resolving);
  const plan = (revision: string) => git(root, "rev-parse", `${revision}:${run.plan}`);
  requireCondition(plan(run.head) === plan("HEAD"), "The merge changes the plan or its boxes");
  save(root, {
    ...rest, ...merged,
    ...(resolving ? { resolved: [...run.resolved ?? [], merged.head] } : {}),
    // The next review reads the whole PR. The findings stay, because a waiver must still hold it.
    review: run.review && { ...run.review, head: "" },
  });
  return report();
}

// Moves a landing run to the merge of main at HEAD. A resolver's merge holds the run.
function acceptMerge(root: string, run: LandingRun, fetched: string): Run {
  const { resolving, ...landing } = run.landing;
  // Main can have moved since this merge was made. The next lap takes the rest.
  const merged = checkMerge(root, run, mergedMain(root, run) ?? fetched, resolving);
  const hold = resolving ? landing.hold ?? "conflict resolved by an agent" : landing.hold;
  const reviewed = !resolving && landing.reviewed === run.head ? merged.head : landing.reviewed;
  return save(root, {
    ...run, ...merged,
    landing: { ...landing, laps: landing.laps + 1, fixed: [], reviewed, ...(hold ? { hold } : {}) },
  });
}

// Makes one landing decision and reports what comes next.
export function land(root: string): Status {
  requireGit(root);
  const run = loadActive(root);
  const { landing } = run;
  requireCondition(landing, "Mark the PR ready first");
  requireCondition(!pendingTask(root, run), "Finish every task first");
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  const report = () => status(root) as Status;
  const landingRun: LandingRun = { ...run, landing };

  const pr = findPr(root, run);
  if (pr?.state === "MERGED") {
    save(root, { ...run, done: true });
    return report();
  }
  fetchMain(root);
  const target = git(root, "rev-parse", "origin/main");
  if (head(root) !== run.head) {
    acceptMerge(root, landingRun, target);
    return report();
  }
  const waived = run.review?.findings.some((finding) => finding.waived);
  if (!landing.hold && (waived || (run.review && openBlockers(run.review).length))) {
    save(root, { ...run, landing: { ...landing, hold: waived ? "a blocker was waived" : "a blocker was found while landing" } });
    return report();
  }
  if (!isAncestor(root, target, "HEAD")) {
    requireCondition(landing.laps < LAPS, `No landing laps left (${LAPS} used)`);
    const conflicts = mergeMain(root, run, target);
    if (conflicts) {
      save(root, { ...run, landing: { ...landing, resolving: { target, conflicts } } });
      return report();
    }
    acceptMerge(root, landingRun, target);
    return report();
  }
  const mergeable = !run.untyped && !landing.hold && !openDifferences(run).length && landing.reviewed === run.head && run.ci?.head === run.head && run.ci.result === "passed"
    && pr?.state === "OPEN" && pr.headRefOid === run.head && pr.baseRefName === "main";
  if (!mergeable) return report();
  gh(root, "pr", "merge", String(pr.number), "--merge", "--match-head-commit", run.head);
  const after = findPr(root, { ...run, pr: { url: pr.url, number: pr.number } });
  requireCondition(after?.state === "MERGED", `GitHub did not merge PR ${pr.number}`);
  save(root, { ...run, done: true });
  return report();
}
