import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, sep } from "node:path";

import { requireCondition } from "./git.ts";
import { commonGitDir, workspaceRoots } from "./workspace.ts";

const projectsHome = () => join(process.env.CLAUDE_CONFIG_DIR ?? join(homedir(), ".claude"), "projects");
type Entry = { type?: string; cwd?: unknown; origin?: { kind?: string }; message?: { content?: unknown };
  textNotTyped?: boolean; hostSaysNotTyped?: boolean; mayNotBeTyped?: boolean };

// What Claude Code recorded for a session, or nothing when it left no transcript.
function transcriptEntries(session: string, projects: string): Entry[] {
  if (!/^[\w-]+$/.test(session) || !existsSync(projects)) return [];
  const transcript = readdirSync(projects).map((name) => join(projects, name, `${session}.jsonl`)).find(existsSync);
  if (!transcript) return [];
  return readFileSync(transcript, "utf8").split("\n").flatMap((line) => {
    try {
      return [JSON.parse(line)];
    } catch {
      return []; // Blank, or still being written.
    }
  });
}

// The first and last folder a session worked in.
function sessionFolders(session: string, projects: string): string[] {
  const folders = transcriptEntries(session, projects).flatMap(({ cwd }) => typeof cwd === "string" ? [cwd] : []);
  return folders.length ? [folders[0]!, folders.at(-1)!] : [];
}

// Whether a person typed /deliver or /wave with this plan in the session. Only the start of a message
// a person sent counts, so quoted text doesn't. Without proof the answer is no, and Paul merges.
export function typedDelivery(plan: string, session = process.env.CLAUDE_CODE_SESSION_ID ?? "", projects = projectsHome()): boolean {
  return transcriptEntries(session, projects).some(({ type, origin, message, textNotTyped, hostSaysNotTyped, mayNotBeTyped }) => {
    if (textNotTyped || hostSaysNotTyped || mayNotBeTyped) return false; // An automatic message can carry a person's origin.
    if (type !== "user" || origin?.kind !== "human" || typeof message?.content !== "string") return false;
    const typed = /^<command-message>(deliver|wave)<\/command-message>\s*<command-name>\/\1<\/command-name>\s*<command-args>([^<]*)<\/command-args>/.exec(message.content);
    return Boolean(typed?.[2]?.split(/\s+/).includes(plan));
  });
}

// Claude Code refuses file writes from a session in one worktree to another, halfway through a run.
// A session in the main checkout can write to every worktree, so the skill judges that case.
export function requireSessionHere(root: string, session = process.env.CLAUDE_CODE_SESSION_ID ?? "",
  projects = projectsHome()): void {
  // Phase worktrees sit inside the main checkout, so the deepest match is the folder's own.
  const [first, home] = sessionFolders(session, projects).map((folder) => workspaceRoots(root)
    .filter((path) => folder === path || folder.startsWith(path + sep)).sort((a, b) => b.length - a.length)[0]);
  const main = dirname(commonGitDir(root));
  if (first === main) return; // Wherever its shell went since.
  requireCondition(!home || home === root || home === main,
    `This session was started in ${home}. Start a new one in ${root}`);
}
