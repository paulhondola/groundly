import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, sep } from "node:path";

import { requireCondition } from "./git.ts";
import { commonGitDir, workspaceRoots } from "./workspace.ts";

// The first and last folder Claude Code recorded for a session, or none when it left no transcript.
function sessionFolders(session: string, projects: string): string[] {
  if (!/^[\w-]+$/.test(session) || !existsSync(projects)) return [];
  const transcript = readdirSync(projects).map((name) => join(projects, name, `${session}.jsonl`)).find(existsSync);
  if (!transcript) return [];
  const folders = readFileSync(transcript, "utf8").split("\n").flatMap((line) => {
    try {
      const { cwd } = JSON.parse(line);
      return typeof cwd === "string" ? [cwd] : [];
    } catch {
      return []; // Blank, or still being written.
    }
  });
  return folders.length ? [folders[0]!, folders.at(-1)!] : [];
}

// Claude Code refuses file writes from a session in one worktree to another, halfway through a run.
// A session in the main checkout can write to every worktree, so the skill judges that case.
export function requireSessionHere(root: string, session = process.env.CLAUDE_CODE_SESSION_ID ?? "",
  projects = join(process.env.CLAUDE_CONFIG_DIR ?? join(homedir(), ".claude"), "projects")): void {
  // Phase worktrees sit inside the main checkout, so the deepest match is the folder's own.
  const [first, home] = sessionFolders(session, projects).map((folder) => workspaceRoots(root)
    .filter((path) => folder === path || folder.startsWith(path + sep)).sort((a, b) => b.length - a.length)[0]);
  const main = dirname(commonGitDir(root));
  if (first === main) return; // Wherever its shell went since.
  requireCondition(!home || home === root || home === main,
    `This session was started in ${home}. Start a new one in ${root}`);
}
