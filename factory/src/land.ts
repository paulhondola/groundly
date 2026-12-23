import { gh, git, head, isAncestor, isClean, requireCondition } from "./git.ts";
import { findPr } from "./github.ts";
import { approvedPlan, checkFiles, loadActive, pendingTask, save, status, type Landing, type Run, type Status } from "./run.ts";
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

// The tree Git produces by merging the two commits itself, or null when they conflict.
function ownMerge(root: string, ours: string, theirs: string): string | null {
  try {
    return git(root, "merge-tree", "--write-tree", ours, theirs);
  } catch {
    return null;
  }
}

// Moves the run to the merge of main at HEAD. A resolver's merge holds the run. Any other must be
// exactly Git's own, so it adds nothing a reviewer hasn't read.
function acceptMerge(root: string, run: LandingRun, fetched: string): Run {
  const { resolving, ...landing } = run.landing;
  const target = resolving?.target ?? fetched;
  const parents = git(root, "rev-list", "--parents", "-1", "HEAD").split(" ").slice(1);
  requireCondition(parents.length === 2 && parents[0] === run.head && parents[1] === target,
    "The commit isn't the expected merge of main onto this run's head");
  requireCondition(resolving || ownMerge(root, run.head, target) === git(root, "rev-parse", "HEAD^{tree}"),
    "The merge differs from Git's own merge of main");
  if (resolving) requireRenumbered(root, run.head, target);
  else requireCondition(!schemaClashes(root, run.head, target).length, "The merge needs a new SCHEMA_VERSION");
  checkFiles(root, target, approvedPlan(root, run).body);
  const merged = head(root);
  const hold = resolving ? landing.hold ?? "conflict resolved by an agent" : landing.hold;
  const reviewed = !resolving && landing.reviewed === run.head ? merged : landing.reviewed;
  return save(root, {
    ...run, head: merged, base: target,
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
    const clashes = schemaClashes(root, run.head, target);
    const resolve = (conflicts: string[]) => {
      save(root, { ...run, landing: { ...landing, resolving: { target, conflicts } } });
      return report();
    };
    if (clashes.length && ownMerge(root, run.head, target)) return resolve(clashes);
    try {
      git(root, "merge", "--no-edit", "origin/main");
    } catch (error) {
      const conflicts = git(root, "diff", "--name-only", "--diff-filter=U", "-z").split("\0").filter(Boolean);
      // The checkout returns to the run's head either way. A resolver redoes the merge itself.
      try {
        git(root, "merge", "--abort");
      } catch {
        // The merge never started.
      }
      if (!conflicts.length) throw error;
      return resolve([...new Set([...conflicts, ...clashes])]);
    }
    acceptMerge(root, landingRun, target);
    return report();
  }
  const mergeable = !landing.hold && landing.reviewed === run.head && run.ci?.head === run.head && run.ci.result === "passed"
    && pr?.state === "OPEN" && pr.headRefOid === run.head && pr.baseRefName === "main";
  if (!mergeable) return report();
  gh(root, "pr", "merge", String(pr.number), "--merge", "--match-head-commit", run.head);
  const after = findPr(root, { ...run, pr: { url: pr.url, number: pr.number } });
  requireCondition(after?.state === "MERGED", `GitHub did not merge PR ${pr.number}`);
  save(root, { ...run, done: true });
  return report();
}
