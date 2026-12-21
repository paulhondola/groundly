import { gh, git, head, isAncestor, isClean, requireCondition } from "./git.ts";
import { findPr } from "./github.ts";
import { approvedPlan, checkFiles, loadActive, pendingTask, save, status, type Landing, type Run, type Status } from "./run.ts";

const LAPS = 5;
type LandingRun = Run & { landing: Landing };

// `merge-tree --write-tree` and `--remerge-diff` need Git 2.38.
function requireGit(root: string): void {
  const version = git(root, "--version");
  const [, major = "0", minor = "0"] = /(\d+)\.(\d+)/.exec(version) ?? [];
  requireCondition(Number(major) > 2 || (Number(major) === 2 && Number(minor) >= 38),
    `Git 2.38 or later is needed to land (found ${version})`);
}

// The tree Git produces by merging the two commits itself, or null when they conflict.
function ownMerge(root: string, ours: string, theirs: string): string | null {
  try {
    return git(root, "merge-tree", "--write-tree", ours, theirs);
  } catch {
    return null;
  }
}

// Moves the run to the merge of `target` at HEAD. Unless a resolver made it, the merge must be
// exactly Git's own, so it adds nothing a reviewer hasn't read.
function acceptMerge(root: string, run: LandingRun, target: string): Run {
  const parents = git(root, "rev-list", "--parents", "-1", "HEAD").split(" ").slice(1);
  requireCondition(parents.length === 2 && parents[0] === run.head && parents[1] === target,
    "The commit isn't the expected merge of main onto this run's head");
  requireCondition(ownMerge(root, run.head, target) === git(root, "rev-parse", "HEAD^{tree}"),
    "The merge differs from Git's own merge of main");
  checkFiles(root, target, approvedPlan(root, run).body);
  const { landing } = run;
  const merged = head(root);
  return save(root, {
    ...run, head: merged, base: target,
    landing: { ...landing, laps: landing.laps + 1, fixed: [], reviewed: landing.reviewed === run.head ? merged : landing.reviewed },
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
  git(root, "fetch", "origin", "main");
  const target = git(root, "rev-parse", "origin/main");
  if (head(root) !== run.head) {
    acceptMerge(root, landingRun, target);
    return report();
  }
  if (!landing.hold && run.review?.findings.some((finding) => finding.waived)) {
    save(root, { ...run, landing: { ...landing, hold: "a blocker was waived" } });
    return report();
  }
  if (!isAncestor(root, target, "HEAD")) {
    requireCondition(landing.laps < LAPS, `No landing laps left (${LAPS} used)`);
    git(root, "merge", "--no-edit", "origin/main");
    acceptMerge(root, landingRun, target);
    return report();
  }
  const mergeable = !landing.hold && run.ci?.head === run.head && run.ci.result === "passed"
    && pr?.state === "OPEN" && pr.headRefOid === run.head && pr.baseRefName === "main";
  if (!mergeable) return report();
  gh(root, "pr", "merge", String(pr.number), "--merge", "--match-head-commit", run.head);
  const after = findPr(root, { ...run, pr: { url: pr.url, number: pr.number } });
  requireCondition(after?.state === "MERGED", `GitHub did not merge PR ${pr.number}`);
  save(root, { ...run, done: true });
  return report();
}
