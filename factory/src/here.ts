import { rmSync } from "node:fs";

import { acquireClaim, releaseClaim } from "./claim.ts";
import { branch, fetchMain, git, isAncestor, isClean, requireCondition } from "./git.ts";
import { load } from "./run.ts";
import { changeInventory, chooseBranch, commonGitDir, ensureHooks, findWorkspace, followRename, gitDir, metadata, parseName, phaseWorkspace,
  refuseArchivedPhase, register, requireSameBranch, type PhaseWorkspace } from "./workspace.ts";

// Makes this worktree the phase's own. A project thread can't write to any other worktree, so the
// phase's branch and plan come to the thread. The worktree they leave keeps its files.
export function openHere(root: string, value: string): PhaseWorkspace {
  const { phase, name: wanted } = parseName(value);
  requireCondition(gitDir(root) !== commonGitDir(root), "The main checkout can't become a phase's worktree");
  fetchMain(root);
  return changeInventory(root, phase, () => {
    refuseArchivedPhase(root, phase);
    const current = phaseWorkspace(root);
    requireCondition(!current || current.phase === phase, `This worktree already belongs to phase ${current?.phase}`);
    const found = findWorkspace(root, phase);
    const old = found?.root === root ? followRename(found) : found;
    if (old) requireSameBranch(old, wanted);
    if (old?.root === root) return register(old);
    requireCondition(isClean(root), "This worktree has uncommitted changes");
    requireCondition(isAncestor(root, "HEAD", "origin/main"), "This worktree has commits that aren't on main");
    ensureHooks(root);
    if (old) return move(old, root);
    const { name, exists } = chooseBranch(root, phase, wanted);
    if (exists) git(root, "switch", name);
    else git(root, "switch", "--no-track", "-c", name, "origin/main");
    return register({ phase, branch: name, root, gitDir: gitDir(root) });
  });
}

function move({ root: from, gitDir: directory, phase }: PhaseWorkspace, root: string): PhaseWorkspace {
  requireCondition(directory !== commonGitDir(from), `Phase ${phase} is open in the main checkout`);
  const claim = acquireClaim(from, "cleanup", `move ${phase}`);
  try {
    requireCondition(!load(from), `A delivery has already started in ${from}. Continue it there`);
    const old = findWorkspace(from, phase); // Its writer could still change it until the claim.
    requireCondition(old?.root === from && old.branch && branch(from) === old.branch, `${from} isn't on phase ${phase}'s branch`);
    requireCondition(isClean(from), `${from} has uncommitted changes`);
    // Git checks out a branch in one worktree only.
    git(from, "switch", "--detach");
    try {
      git(root, "switch", old.branch);
    } catch (error) {
      git(from, "switch", old.branch);
      throw error;
    }
    const moved = register({ ...old, root, gitDir: gitDir(root) });
    rmSync(metadata(from), { force: true });
    return moved;
  } finally {
    releaseClaim(from, claim.token);
  }
}
