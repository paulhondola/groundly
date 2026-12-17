import { DatabaseSync } from "node:sqlite";
import { existsSync, mkdirSync, realpathSync, readFileSync, writeFileSync, renameSync } from "node:fs";
import { dirname, isAbsolute, join } from "node:path";
import { branch, git, requireCondition } from "./git.ts";

export type PhaseWorkspace = { phase: string; branch: string; root: string; gitDir: string };
export const gitDir = (root: string) => git(root, "rev-parse", "--absolute-git-dir");
export const commonGitDir = (root: string) => git(root, "rev-parse", "--path-format=absolute", "--git-common-dir");
export const stateDirectory = (root: string) => join(gitDir(root), "groundly-delivery");
const metadata = (root: string) => join(stateDirectory(root), "phase.json");

export function workspaceRoots(root: string): string[] {
  return git(root, "worktree", "list", "--porcelain", "-z").split("\0")
    .filter((entry) => entry.startsWith("worktree ")).map((entry) => entry.slice(9));
}

export function phaseWorkspace(root: string): PhaseWorkspace | null {
  const path = metadata(root);
  if (!existsSync(path)) return null;
  const { phase, branch: original }: Pick<PhaseWorkspace, "phase" | "branch"> = JSON.parse(readFileSync(path, "utf8"));
  return { phase, branch: original, root, gitDir: gitDir(root) };
}

const validate = (phase: string) => requireCondition(/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(phase) && phase.length <= 64,
  "Use a phase ID or a lowercase idea slug of up to 64 characters");

export function findWorkspace(root: string, phase: string): PhaseWorkspace | null {
  validate(phase);
  const matches = workspaceRoots(root).filter(existsSync).flatMap((path) => {
    const registered = phaseWorkspace(path);
    if (registered) return registered.phase === phase ? [registered] : [];
    const current = branch(path);
    return [`v2-phase-${phase}`, `codex/v2-phase-${phase}`].includes(current)
      ? [{ phase, branch: current, root: path, gitDir: gitDir(path) }] : [];
  });
  requireCondition(matches.length < 2, `Phase ${phase} matches multiple worktrees: ${matches.map((item) => item.root).join(", ")}`);
  return matches[0] ?? null;
}

function register(workspace: PhaseWorkspace): PhaseWorkspace {
  const path = metadata(workspace.root);
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.tmp`;
  writeFileSync(temp, JSON.stringify({ phase: workspace.phase, branch: workspace.branch }) + "\n");
  renameSync(temp, path);
  return workspace;
}

// Reserve phase identities across worktrees while changing the Git inventory.
function changeInventory<T>(root: string, operation: () => T): T {
  const db = new DatabaseSync(join(commonGitDir(root), "groundly-workspaces.sqlite"));
  try {
    db.exec("PRAGMA busy_timeout = 15000; BEGIN IMMEDIATE; CREATE TABLE IF NOT EXISTS inventory_lock (id INTEGER)");
    const result = operation();
    db.exec("COMMIT");
    return result;
  } finally {
    db.close();
  }
}

export function ensureWorkspace(root: string, phase: string, workspaceHome: string): PhaseWorkspace {
  requireCondition(isAbsolute(workspaceHome), "Use an absolute workspace home");
  const existing = findWorkspace(root, phase);
  if (existing) return existing;
  const target = join(workspaceHome, phase, "groundly");
  const name = `codex/v2-phase-${phase}`;
  git(root, "fetch", "origin", "main");
  return changeInventory(root, () => {
    const winner = findWorkspace(root, phase);
    if (winner) return winner;
    mkdirSync(dirname(target), { recursive: true });
    requireCondition(!existsSync(target), `Workspace destination exists: ${target}`);
    const branches = git(root, "for-each-ref", "--format=%(refname:short)", `refs/heads/${name}`, `refs/heads/v2-phase-${phase}`).split("\n");
    const legacy = branches.includes(`v2-phase-${phase}`) ? `v2-phase-${phase}` : null;
    requireCondition(!legacy || !branches.includes(name), `Two local branches match phase ${phase}`);
    if (legacy || branches.includes(name)) git(root, "worktree", "add", target, legacy ?? name);
    else git(root, "worktree", "add", "-b", name, target, "origin/main");
    return register({ phase, branch: branch(target), root: realpathSync(target), gitDir: gitDir(target) });
  });
}

export function renameWorkspace(root: string, phase: string): PhaseWorkspace {
  validate(phase);
  return changeInventory(root, () => {
    const current = phaseWorkspace(root);
    requireCondition(current, "This checkout has no registered phase");
    if (current.phase === phase) return current;
    requireCondition(!existsSync(join(stateDirectory(root), "run.json")), "Delivery already started in this workspace");
    requireCondition(!findWorkspace(root, phase), `Phase ${phase} already has a workspace`);
    return register({ ...current, phase });
  });
}
