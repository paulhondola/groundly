import { execFileSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { existsSync, mkdirSync, realpathSync, readFileSync, readdirSync, writeFileSync, renameSync } from "node:fs";
import { dirname, isAbsolute, join } from "node:path";
import { branch, git, requireCondition } from "./git.ts";

export type PhaseWorkspace = { phase: string; branch: string; root: string; gitDir: string; plan?: string };
export const gitDir = (root: string) => git(root, "rev-parse", "--absolute-git-dir");
export const commonGitDir = (root: string) => git(root, "rev-parse", "--path-format=absolute", "--git-common-dir");
export const stateDirectory = (root: string) => join(gitDir(root), "groundly-delivery");
export const archiveDirectory = (root: string) => join(commonGitDir(root), "groundly-delivery", "archive");
const metadata = (root: string) => join(stateDirectory(root), "phase.json");
// New phases open inside the main checkout, wherever the command runs from.
export const defaultWorkspaceHome = (root: string) => join(dirname(commonGitDir(root)), ".claude", "worktrees");

export function workspaceRoots(root: string): string[] {
  const common = commonGitDir(root);
  const registered = git(root, "worktree", "list", "--porcelain", "-z").split("\0")
    .filter((entry) => entry.startsWith("worktree ")).map((entry) => entry.slice(9));
  return registered.filter(existsSync).map((path) => {
    let candidate: string;
    try {
      candidate = git(path, "rev-parse", "--show-toplevel");
      requireCondition(candidate === realpathSync(path) && commonGitDir(candidate) === common, "Different repository");
      const directory = gitDir(candidate);
      if (directory !== common) {
        const backlink = readFileSync(join(directory, "gitdir"), "utf8").replace(/\r?\n$/, "");
        requireCondition(realpathSync(backlink) === realpathSync(join(candidate, ".git")), "Different worktree");
      }
    } catch {
      throw new Error(`Registered worktree does not belong to this repository: ${path}`);
    }
    return candidate;
  });
}

export function phaseWorkspace(root: string): PhaseWorkspace | null {
  const path = metadata(root);
  if (!existsSync(path)) return null;
  const { phase, branch: original, plan }: Pick<PhaseWorkspace, "phase" | "branch" | "plan"> = JSON.parse(readFileSync(path, "utf8"));
  return { phase, branch: original, root, gitDir: gitDir(root), ...(plan ? { plan } : {}) };
}

const validate = (phase: string) => requireCondition(/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(phase) && phase.length <= 64,
  "Use a phase ID or a lowercase idea slug of up to 64 characters");

// Phases opened before the default moved have a codex/ branch.
const phaseBranches = (phase: string) => [`v2-phase-${phase}`, `codex/v2-phase-${phase}`];

export function findWorkspace(root: string, phase: string): PhaseWorkspace | null {
  validate(phase);
  const matches = workspaceRoots(root).filter(existsSync).flatMap((path) => {
    const registered = phaseWorkspace(path);
    if (registered) return registered.phase === phase ? [registered] : [];
    const current = branch(path);
    return phaseBranches(phase).includes(current)
      ? [{ phase, branch: current, root: path, gitDir: gitDir(path) }] : [];
  });
  requireCondition(matches.length < 2, `Phase ${phase} matches multiple worktrees: ${matches.map((item) => item.root).join(", ")}`);
  return matches[0] ?? null;
}

function register(workspace: PhaseWorkspace): PhaseWorkspace {
  const path = metadata(workspace.root);
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.tmp`;
  writeFileSync(temp, JSON.stringify({ phase: workspace.phase, branch: workspace.branch, plan: workspace.plan }) + "\n");
  renameSync(temp, path);
  return workspace;
}

// Reserve this identity while Git populates its checkout. Other phases have their own reservations.
function changeInventory<T>(root: string, phase: string, operation: () => T): T {
  const directory = join(commonGitDir(root), "groundly-delivery", "phase-locks");
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  const db = new DatabaseSync(join(directory, `${phase}.sqlite`));
  try {
    db.exec("PRAGMA busy_timeout = 15000; BEGIN IMMEDIATE; CREATE TABLE IF NOT EXISTS inventory_lock (id INTEGER)");
    const result = operation();
    db.exec("COMMIT");
    return result;
  } finally {
    db.close();
  }
}

function refuseArchivedPhase(root: string, phase: string): void {
  const directory = archiveDirectory(root);
  if (!existsSync(directory)) return;
  for (const entry of readdirSync(directory).filter((name) => name.endsWith(".json"))) {
    const archived = JSON.parse(readFileSync(join(directory, entry), "utf8"));
    if (archived.phase === phase || phaseBranches(phase).includes(archived.run.branch)) {
      throw new Error(`Phase ${phase} is complete. Resolve its retrospective using ${archived.pr.url}`);
    }
  }
}

function ensureHooks(root: string): void {
  if (!existsSync(join(root, "lefthook.yml"))) return;
  const hook = join(commonGitDir(root), "hooks", "pre-commit");
  if (existsSync(hook) && readFileSync(hook, "utf8").includes("lefthook")) return;
  try {
    execFileSync("lefthook", ["install"], { cwd: root, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
  } catch (error) {
    const { message } = error as Error;
    throw new Error(`Install lefthook hooks before starting a phase: ${message}`);
  }
}

export function ensureWorkspace(root: string, phase: string, workspaceHome: string): PhaseWorkspace {
  requireCondition(isAbsolute(workspaceHome), "Use an absolute workspace home");
  validate(phase);
  const reuse = () => {
    refuseArchivedPhase(root, phase);
    const existing = findWorkspace(root, phase);
    if (!existing) return null;
    const current = phaseWorkspace(existing.root);
    if (!current) {
      ensureHooks(existing.root);
      return register(existing);
    }
    requireCondition(current.phase === phase, `Workspace now belongs to phase ${current.phase}; reopen it by that ID`);
    // Until a delivery starts, the phase follows its branch from one form of the name to the other.
    const actual = branch(existing.root);
    const renamed = actual !== current.branch && phaseBranches(phase).includes(actual)
      && !existsSync(join(stateDirectory(existing.root), "run.json"));
    ensureHooks(existing.root);
    return renamed ? register({ ...current, branch: actual }) : current;
  };
  const registered = changeInventory(root, phase, reuse);
  if (registered) return registered;
  git(root, "fetch", "origin", "main");
  return changeInventory(root, phase, () => {
    const existing = reuse();
    if (existing) return existing;
    const target = join(workspaceHome, phase);
    const name = `v2-phase-${phase}`;
    mkdirSync(dirname(target), { recursive: true });
    requireCondition(!existsSync(target), `Workspace destination exists: ${target}`);
    // Phases opened before the default moved keep their codex/ branch.
    const branches = git(root, "for-each-ref", "--format=%(refname:short)", `refs/heads/${name}`, `refs/heads/codex/${name}`).split("\n");
    const legacy = branches.includes(`codex/${name}`) ? `codex/${name}` : null;
    requireCondition(!legacy || !branches.includes(name), `Two local branches match phase ${phase}`);
    if (legacy || branches.includes(name)) git(root, "worktree", "add", target, legacy ?? name);
    else git(root, "worktree", "add", "-b", name, target, "origin/main");
    const resolved = realpathSync(target);
    ensureHooks(resolved);
    return register({ phase, branch: branch(target), root: resolved, gitDir: gitDir(target) });
  });
}

export function renameWorkspace(root: string, phase: string): PhaseWorkspace {
  validate(phase);
  return changeInventory(root, phase, () => {
    const current = phaseWorkspace(root);
    requireCondition(current, "This checkout has no registered phase");
    if (current.phase === phase) return current;
    requireCondition(!existsSync(join(stateDirectory(root), "run.json")), "Delivery already started in this workspace");
    refuseArchivedPhase(root, phase);
    requireCondition(!findWorkspace(root, phase), `Phase ${phase} already has a workspace`);
    return register({ ...current, phase });
  });
}

export function bindWorkspacePlan(root: string, plan: string): PhaseWorkspace {
  const workspace = phaseWorkspace(root);
  requireCondition(workspace && branch(root) === workspace.branch, "Open the phase branch before binding its plan");
  return register({ ...workspace, plan });
}
