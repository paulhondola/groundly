import { execFileSync } from "node:child_process";

export const repository = "paulhondola/groundly";
export const sha = /^[a-f0-9]{40}$/;

export function git(root, ...args) {
  try {
    return execFileSync("git", args, {
      cwd: root,
      stdio: ["ignore", "pipe", "pipe"],
      encoding: "utf8",
      timeout: 60_000,
      env: { ...process.env, GIT_TERMINAL_PROMPT: "0", GIT_OPTIONAL_LOCKS: "0" },
    });
  } catch {
    throw new Error(`git ${args[0]} failed. Inspect the checkout before retrying.`);
  }
}

export function requireCondition(condition, message) {
  if (!condition) throw new Error(message);
}

export function clean(root) {
  requireCondition(
    git(root, "status", "--porcelain", "--untracked-files=normal").length === 0,
    "Working tree is dirty",
  );
}

export function head(root) {
  return git(root, "rev-parse", "HEAD").trim();
}

export function branch(root) {
  return git(root, "symbolic-ref", "--short", "HEAD").trim();
}
