import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, sep } from "node:path";

import { requireCondition } from "./git.ts";
import { commonGitDir, workspaceRoots } from "./workspace.ts";

// The folder Claude Code last recorded for a session, or null when it left no transcript.
function sessionFolder(session: string, projects: string): string | null {
  if (!/^[\w-]+$/.test(session) || !existsSync(projects)) return null;
  const transcript = readdirSync(projects).map((name) => join(projects, name, `${session}.jsonl`)).find(existsSync);
  if (!transcript) return null;
  for (const line of readFileSync(transcript, "utf8").split("\n").reverse()) {
    try {
      const { cwd } = JSON.parse(line);
      if (typeof cwd === "string") return cwd;
    } catch {
      // Blank, or still being written.
    }
  }
  return null;
}

// Claude Code refuses file writes from a session in one worktree to another, halfway through a run.
// A session in the main checkout can write to every worktree, so the skill judges that case.
export function requireSessionHere(root: string, session = process.env.CLAUDE_CODE_SESSION_ID ?? "",
  projects = join(process.env.CLAUDE_CONFIG_DIR ?? join(homedir(), ".claude"), "projects")): void {
  const folder = sessionFolder(session, projects);
  if (!folder) return;
  // Phase worktrees sit inside the main checkout, so the deepest match is the session's own.
  const [home] = workspaceRoots(root).filter((path) => folder === path || folder.startsWith(path + sep))
    .sort((a, b) => b.length - a.length);
  requireCondition(!home || home === root || home === dirname(commonGitDir(root)),
    `This session was started in ${home}. Start a new one in ${root}`);
}
