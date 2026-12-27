import { execFileSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { existsSync, mkdirSync, realpathSync, readFileSync, readdirSync, writeFileSync, renameSync } from "node:fs";
import { dirname, isAbsolute, join } from "node:path";
import { branch, fetchMain, git, requireCondition } from "./git.ts";

export type PhaseWorkspace = { phase: string; branch: string; root: string; gitDir: string; plan?: string };
export const gitDir = (root: string) => git(root, "rev-parse", "--absolute-git-dir");
export const commonGitDir = (root: string) => git(root, "rev-parse", "--path-format=absolute", "--git-common-dir");
export const stateDirectory = (root: string) => join(gitDir(root), "groundly-delivery");
export const archiveDirectory = (root: string) => join(commonGitDir(root), "groundly-delivery", "archive");
export const metadata = (root: string) => join(stateDirectory(root), "phase.json");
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

// A new branch is `<kind>/<phase>`. Its worktree and records are named after the phase alone.
export const BRANCH_KINDS = ["feat", "fix", "bug", "docs", "design", "web", "ci", "test", "chore"];

const isPhaseBranch = (name: string, phase: string) =>
  name === `v2-phase-${phase}` || BRANCH_KINDS.some((kind) => name === `${kind}/${phase}`);

// Splits `feat/model-choice` into its phase and branch. A phase that exists needs no kind.
export function parseName(value: string): { phase: string; name?: string } {
  const slash = value.indexOf("/");
  const phase = value.slice(slash + 1);
  validate(phase);
  if (slash < 0) return { phase };
  requireCondition(BRANCH_KINDS.includes(value.slice(0, slash)), `Start the branch name with one of: ${BRANCH_KINDS.join(", ")}`);
  return { phase, name: value };
}

// A kind that differs from the phase's own is a mistake. An old v2-phase branch has none to differ from.
export function requireSameBranch({ phase, branch: name }: Pick<PhaseWorkspace, "phase" | "branch">, wanted?: string): void {
  requireCondition(!wanted || name === wanted || name === `v2-phase-${phase}`,
    `Phase ${phase} is on branch ${name}. Open it as ${phase}, or rename that branch first`);
}

// The phase's local branch, or the name to create it with. An existing branch keeps its name.
export function chooseBranch(root: string, phase: string, name?: string): { name: string; exists: boolean } {
  const existing = git(root, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads")
    .split("\n").filter((other) => isPhaseBranch(other, phase));
  if (name && existing.includes(name)) return { name, exists: true };
  requireCondition(existing.length < 2, `Phase ${phase} has several branches: ${existing.join(", ")}. Name one`);
  if (existing[0]) {
    requireSameBranch({ phase, branch: existing[0] }, name);
    return { name: existing[0], exists: true };
  }
  requireCondition(name, `Phase ${phase} is new. Name its branch as <kind>/${phase}, with one of: ${BRANCH_KINDS.join(", ")}`);
  return { name, exists: false };
}

export function findWorkspace(root: string, phase: string): PhaseWorkspace | null {
  validate(phase);
  const roots = workspaceRoots(root).filter(existsSync);
  const registered = roots.flatMap((path) => phaseWorkspace(path) ?? []).filter((item) => item.phase === phase);
  // A branch name alone counts only while no worktree is registered for the phase.
  const matches = registered.length ? registered : roots.filter((path) => !phaseWorkspace(path)).flatMap((path) => {
    const current = branch(path);
    return isPhaseBranch(current, phase)
      ? [{ phase, branch: current, root: path, gitDir: gitDir(path) }] : [];
  });
  requireCondition(matches.length < 2, `Phase ${phase} matches multiple worktrees: ${matches.map((item) => item.root).join(", ")}`);
  return matches[0] ?? null;
}

export function register(workspace: PhaseWorkspace): PhaseWorkspace {
  const path = metadata(workspace.root);
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.tmp`;
  writeFileSync(temp, JSON.stringify({ phase: workspace.phase, branch: workspace.branch, plan: workspace.plan }) + "\n");
  renameSync(temp, path);
  return workspace;
}

// Reserve this identity while Git populates its checkout. Other phases have their own reservations.
export function changeInventory<T>(root: string, phase: string, operation: () => T): T {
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

export function refuseArchivedPhase(root: string, phase: string): void {
  const directory = archiveDirectory(root);
  if (!existsSync(directory)) return;
  for (const entry of readdirSync(directory).filter((name) => name.endsWith(".json"))) {
    const archived = JSON.parse(readFileSync(join(directory, entry), "utf8"));
    if (archived.phase === phase || isPhaseBranch(archived.run.branch, phase)) {
      throw new Error(`Phase ${phase} is complete. Resolve its retrospective using ${archived.pr.url}`);
    }
  }
}

export function ensureHooks(root: string): void {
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

// Until a delivery starts, a phase follows its branch to a new name.
export function followRename(workspace: PhaseWorkspace): PhaseWorkspace {
  const actual = branch(workspace.root);
  const renamed = actual !== workspace.branch && isPhaseBranch(actual, workspace.phase)
    && !existsSync(join(stateDirectory(workspace.root), "run.json"));
  return renamed ? register({ ...workspace, branch: actual }) : workspace;
}

export function ensureWorkspace(root: string, value: string, workspaceHome: string): PhaseWorkspace {
  requireCondition(isAbsolute(workspaceHome), "Use an absolute workspace home");
  const { phase, name: wanted } = parseName(value);
  const reuse = () => {
    refuseArchivedPhase(root, phase);
    const existing = findWorkspace(root, phase);
    if (!existing) return null;
    const current = phaseWorkspace(existing.root);
    if (!current) {
      requireSameBranch(existing, wanted);
      ensureHooks(existing.root);
      return register(existing);
    }
    requireCondition(current.phase === phase, `Workspace now belongs to phase ${current.phase}; reopen it by that ID`);
    ensureHooks(existing.root);
    const followed = followRename(current);
    requireSameBranch(followed, wanted);
    return followed;
  };
  const registered = changeInventory(root, phase, reuse);
  if (registered) return registered;
  fetchMain(root);
  return changeInventory(root, phase, () => {
    const existing = reuse();
    if (existing) return existing;
    const target = join(workspaceHome, phase);
    const { name, exists } = chooseBranch(root, phase, wanted);
    mkdirSync(dirname(target), { recursive: true });
    requireCondition(!existsSync(target), `Workspace destination exists: ${target}`);
    if (exists) git(root, "worktree", "add", target, name);
    else git(root, "worktree", "add", "--no-track", "-b", name, target, "origin/main");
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
