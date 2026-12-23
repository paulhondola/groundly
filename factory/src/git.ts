import { execFileSync } from "node:child_process";

function command(root: string, bin: string, args: string[]): string {
  try {
    return execFileSync(bin, args, {
      cwd: root,
      stdio: ["ignore", "pipe", "pipe"],
      encoding: "utf8",
      timeout: 120_000,
      maxBuffer: 64 * 1024 * 1024,
      env: { ...process.env, GIT_TERMINAL_PROMPT: "0", GIT_OPTIONAL_LOCKS: "0", GH_PROMPT_DISABLED: "1" },
    }).trim();
  } catch (error) {
    const { stderr, message } = error as Error & { stderr?: string };
    const cause = (stderr || message).trim().split("\n")[0];
    throw new Error(`${bin} ${args.slice(0, 2).join(" ")} failed: ${cause}`);
  }
}

export const git = (root: string, ...args: string[]) => command(root, "git", args);
export const gh = (root: string, ...args: string[]) => command(root, "gh", args);

// Worktrees share origin/main, so a fetch in another phase can hold its lock for a moment.
export function fetchMain(root: string): void {
  try {
    git(root, "fetch", "origin", "main");
  } catch {
    git(root, "fetch", "origin", "main");
  }
}

// The tree Git produces by merging the two commits itself, or null when they conflict.
export function ownMerge(root: string, ours: string, theirs: string): string | null {
  try {
    return git(root, "merge-tree", "--write-tree", ours, theirs);
  } catch {
    return null;
  }
}

export const head = (root: string) => git(root, "rev-parse", "HEAD");
// Empty when HEAD is detached.
export const branch = (root: string) => git(root, "branch", "--show-current");
export const isClean = (root: string) => git(root, "status", "--porcelain", "--untracked-files=normal") === "";

export function isAncestor(root: string, older: string, newer: string): boolean {
  try {
    git(root, "merge-base", "--is-ancestor", older, newer);
    return true;
  } catch {
    return false;
  }
}

export function requireCondition(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}
