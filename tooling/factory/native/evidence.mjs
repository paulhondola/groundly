import { repository, sha } from "./git.mjs";

export const requiredJobs = Object.freeze(["cli", "mcp", "server", "client", "contracts", "telemetry", "rag"]
  .map((name) => `py (${name})`).concat("workspace", "web", "macos"));

export function ciStatus(revision, pr, evidence) {
  if (!sha.test(revision) || pr?.headRefOid !== revision || !Array.isArray(evidence?.check_runs) ||
    evidence.total_count !== evidence.check_runs.length) return "unknown";
  const current = evidence.check_runs.filter((check) => check?.head_sha === revision);
  if (!requiredJobs.every((name) =>
    current.some((check) => check.name === name && check.app?.slug === "github-actions"))) return "missing";
  const rollup = pr.statusCheckRollup?.map((check) => check?.conclusion || check?.state);
  if (!rollup?.length) return "unknown";
  if (current.some((check) => ["failure", "timed_out"].includes(check.conclusion)) ||
    rollup.some((state) => ["FAILURE", "TIMED_OUT", "ERROR"].includes(state))) return "failed";
  if (current.some((check) => check.status !== "completed") ||
    rollup.some((state) => ["PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED"].includes(state))) return "pending";
  return current.every((check) => check.conclusion === "success") &&
    rollup.every((state) => state === "SUCCESS") ? "passing" : "unknown";
}

export const reviewRoles = Object.freeze([
  "correctness", "architecture", "security", "simplicity", "testing", "reliability",
  "performance", "grounding", "usability", "requirements",
].map((name) => name + "-reviewer"));

export function reviewPasses(scope, report) {
  if (!report || scope.repository !== repository || !Number.isSafeInteger(scope.pr) ||
    scope.pr < 1 || scope.target !== "main" || !sha.test(scope.head) || !sha.test(scope.mergeBase)) return false;
  return ["repository", "pr", "target", "head", "mergeBase"].every((key) => scope[key] === report[key]) &&
    ["Ready", "Ready with advice"].includes(report.verdict) &&
    Array.isArray(report.findings) && report.findings.every((finding) => finding?.severity === "advice") &&
    Array.isArray(report.coverage) && report.coverage.length === reviewRoles.length &&
    reviewRoles.every((role) => report.coverage.some((result) =>
      result?.role === role && result.head === scope.head &&
      ["reviewed", "no applicable change"].includes(result.status) &&
      typeof result.evidence === "string" && result.evidence.trim().length > 0));
}
