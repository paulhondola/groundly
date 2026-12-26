import { rmSync } from "node:fs";

import { acquireClaim, releaseClaim } from "./claim.ts";
import { branch, fetchMain, git, isAncestor, isClean, requireCondition } from "./git.ts";
import { load } from "./run.ts";
import { changeInventory, commonGitDir, ensureHooks, findWorkspace, gitDir, metadata, phaseBranch, phaseWorkspace,
  refuseArchivedPhase, register, type PhaseWorkspace } from "./workspace.ts";

// Makes this worktree the phase's own. A project thread can't write to any other worktree, so the
// phase's branch and plan come to the thread. The worktree they leave keeps its files.
export function openHere(root: string, phase: string): PhaseWorkspace {
  requireCondition(gitDir(root) !== commonGitDir(root), "The main checkout can't become a phase's worktree");
  findWorkspace(root, phase); // Refuses an invalid ID before anything is fetched or locked.
  fetchMain(root);
  return changeInventory(root, phase, () => {
    refuseArchivedPhase(root, phase);
    const current = phaseWorkspace(root);
    requireCondition(!current || current.phase === phase, `This worktree already belongs to phase ${current?.phase}`);
    if (current) return current;
    const old = findWorkspace(root, phase);
    if (old?.root === root) return register({ ...old, here: true });
    requireCondition(isClean(root), "This worktree has uncommitted changes");
    requireCondition(isAncestor(root, "HEAD", "origin/main"), "This worktree has commits that aren't on main");
    ensureHooks(root);
    const name = old?.branch ?? phaseBranch(phase);
    const take = () => {
      if (git(root, "for-each-ref", `refs/heads/${name}`)) git(root, "switch", name);
      else git(root, "switch", "--no-track", "-c", name, "origin/main");
    };
    if (old) leave(old, take);
    else take();
    return register({ phase, branch: name, root, gitDir: gitDir(root), ...(old?.plan ? { plan: old.plan } : {}), here: true });
  });
}

// Frees the phase's branch, because Git checks out a branch in one worktree only.
function leave(old: PhaseWorkspace, take: () => void): void {
  requireCondition(old.gitDir !== commonGitDir(old.root), `Phase ${old.phase} is open in the main checkout`);
  const claim = acquireClaim(old.root, "cleanup", `move ${old.phase}`);
  try {
    requireCondition(!load(old.root), `A delivery has already started in ${old.root}. Continue it there`);
    requireCondition(branch(old.root) === old.branch, `${old.root} isn't on ${old.branch}`);
    requireCondition(isClean(old.root), `${old.root} has uncommitted changes`);
    git(old.root, "switch", "--detach");
    try {
      take();
    } catch (error) {
      git(old.root, "switch", old.branch);
      throw error;
    }
    rmSync(metadata(old.root), { force: true });
  } finally {
    releaseClaim(old.root, claim.token);
  }
}
