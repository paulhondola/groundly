import { readFileSync, realpathSync } from "node:fs";
import { join } from "node:path";
import { isDeepStrictEqual } from "node:util";

import { branch, clean, git, head, repository, requireCondition, sha } from "./git.mjs";
import { boxes } from "./plan.mjs";
import { claim } from "./state.mjs";

const origins = new Set([`https://github.com/${repository}`, `git@github.com:${repository}`]);
const routes = Object.freeze({ implementation: "sonnet-advisor", ci: "sonnet", review: "opus", remediation: "sonnet-advisor" });
const reviewProtocol = "docs/agents/review/protocol.md";

function remoteTarget(root) {
  const output = git(root, "ls-remote", "--exit-code", "origin", "refs/heads/main").trim();
  const [revision, ref, extra] = output.split(/\s+/);
  requireCondition(ref === "refs/heads/main" && extra === undefined, "Unclear target revision");
  return revision;
}

export function preview(root, planPath, target = remoteTarget) {
  requireCondition(realpathSync(root) === root && git(root, "rev-parse", "--show-toplevel").trim() === root,
    "Use the canonical project root");
  const workBranch = branch(root);
  requireCondition(workBranch !== "main" && /^[a-zA-Z0-9][\w./-]*$/.test(workBranch), "Invalid work branch");
  requireCondition(/^docs\/superpowers\/plans\/[\w.-]+\.md$/.test(planPath), "Invalid plan path");
  clean(root);
  for (const flags of [[], ["--push"]]) {
    const origin = git(root, "remote", "get-url", ...flags, "--all", "origin").trim().replace(/\.git$/, "");
    requireCondition(origins.has(origin), "Unexpected origin remote");
  }
  const base = target(root);
  requireCondition(sha.test(base), "Invalid target commit");
  try {
    git(root, "cat-file", "-e", base + "^{commit}");
  } catch {
    throw new Error("Target commit is unavailable locally. Fetch origin/main and retry.");
  }
  git(root, "merge-base", "--is-ancestor", base, "HEAD");
  let protocol;
  try {
    protocol = git(root, "rev-parse", "--verify", base + ":" + reviewProtocol).trim();
  } catch {
    throw new Error("Target lacks Groundly's trusted review protocol");
  }
  const start = head(root);
  const path = join(root, planPath);
  requireCondition(realpathSync(path) === path, "Plan must not be a symlink");
  const planBlob = git(root, "rev-parse", "--verify", start + ":" + planPath).trim();
  const committed = git(root, "cat-file", "blob", planBlob);
  requireCondition(readFileSync(path, "utf8") === committed && boxes(committed).marks.includes(false),
    "Plan must match the committed file and contain unchecked work");
  return { repository, root, branch: workBranch, start, base, plan: planPath, planBlob, protocol, routes };
}

export function admit(root, approved, evidence, target = remoteTarget) {
  requireCondition(evidence?.includedOnly === true, "Confirm Claude Max included usage");
  requireCondition(typeof evidence.profile === "string" && /^[\w.-]+$/.test(evidence.profile) &&
    evidence.profile !== "default" && Object.entries(routes).every(([key, route]) => evidence[key] === route),
    "Verify the isolated Claude profile and effective routes");
  const verify = () => requireCondition(isDeepStrictEqual(approved, preview(root, approved.plan, target)),
    "Delivery preview changed. Review the current scope before starting.");
  verify();
  return claim(root, approved, evidence.profile, verify);
}
