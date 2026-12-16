import { gh, isAncestor, requireCondition } from "./git.mjs";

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
