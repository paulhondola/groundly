import { execFileSync } from "node:child_process";

function command(root, bin, args) {
  try {
    return execFileSync(bin, args, {
      cwd: root,
      stdio: ["ignore", "pipe", "pipe"],
      encoding: "utf8",
      timeout: 120_000,
      maxBuffer: 64 * 1024 * 1024,
      env: { ...process.env, GIT_TERMINAL_PROMPT: "0", GH_PROMPT_DISABLED: "1" },
    }).trim();
  } catch (error) {
    const cause = String(error.stderr || error.message).trim().split("\n")[0];
    throw new Error(`${bin} ${args.slice(0, 2).join(" ")} failed: ${cause}`);
  }
}

export const git = (root, ...args) => command(root, "git", args);
export const gh = (root, ...args) => command(root, "gh", args);

export const head = (root) => git(root, "rev-parse", "HEAD");
// Empty when HEAD is detached.
export const branch = (root) => git(root, "branch", "--show-current");
export const isClean = (root) => git(root, "status", "--porcelain", "--untracked-files=normal") === "";

export function isAncestor(root, older, newer) {
  try {
    git(root, "merge-base", "--is-ancestor", older, newer);
    return true;
  } catch {
    return false;
  }
}

export function requireCondition(condition, message) {
  if (!condition) throw new Error(message);
}
