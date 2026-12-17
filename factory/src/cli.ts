import { homedir } from "node:os";
import { join } from "node:path";
import { readFileSync } from "node:fs";

import { ensureWorkspace, renameWorkspace } from "./workspace.ts";
import { git } from "./git.ts";
import { ci, ready, review } from "./github.ts";
import { draftPlan, fix, note, remember, round, start, status, task, type RoundKind } from "./run.ts";

const USAGE = `Usage: node factory/src/cli.ts <command>
  plan <plan>
  start <plan> [--accept]
  status
  task <number>
  fix
  note <text>
  round ci|review [--extra]
  ci
  review <report.json>
  ready`;

interface Command {
  values: 0 | 1;
  flag?: string;
  run: (root: string, value: string, flagged: boolean) => unknown;
}

const COMMANDS: Record<string, Command> = {
  plan: { values: 1, run: (root, path) => draftPlan(root, path) },
  start: { values: 1, flag: "--accept", run: (root, plan, accept) => {
    start(root, plan, { accept });
    return status(root);
  } },
  status: { values: 0, run: (root) => status(root) },
  task: { values: 1, run: (root, number) => task(root, Number(number)) },
  fix: { values: 0, run: (root) => fix(root) },
  note: { values: 1, run: (root, text) => note(root, text) },
  round: { values: 1, flag: "--extra", run: (root, kind, extra) => round(root, kind as RoundKind, { extra }) },
  ci: { values: 0, run: async (root) => {
    const outcome = await ci(root);
    if (outcome.result !== "passed") process.exitCode = 1;
    return outcome;
  } },
  review: { values: 1, run: (root, path) => review(root, JSON.parse(readFileSync(path, "utf8"))) },
  ready: { values: 0, run: (root) => ready(root) },
};

try {
  const [name, ...args] = process.argv.slice(2);
  if (name === "workspace") {
    const root = git(process.cwd(), "rev-parse", "--show-toplevel");
    const [phase, flag, home] = args;
    if (phase === "rename" && flag && !home) {
      console.log(JSON.stringify(renameWorkspace(root, flag), null, 2));
    } else {
      if (!phase || (args.length !== 1 && (args.length !== 3 || flag !== "--home" || !home))) {
        throw new Error("Usage: workspace <phase> [--home <absolute-path>] | workspace rename <phase>");
      }
      console.log(JSON.stringify(ensureWorkspace(root, phase, home ?? process.env.GROUNDLY_WORKSPACE_HOME ?? join(homedir(), ".codex", "worktrees")), null, 2));
    }
  } else {
  const command = name && Object.hasOwn(COMMANDS, name) ? COMMANDS[name] : undefined;
  const flagged = Boolean(command?.flag) && args.at(-1) === command?.flag;
  const values = flagged ? args.slice(0, -1) : args;
  if (!command || values.length !== command.values) throw new Error(USAGE);
  const root = git(process.cwd(), "rev-parse", "--show-toplevel");
  // `plan` and `status` change nothing, so the history leaves them out.
  const keep = (outcome: { refused?: string }) => {
    if (name !== "plan" && name !== "status") remember(root, process.argv.slice(2), outcome);
  };
  try {
    const result = await command.run(root, values[0] ?? "", flagged);
    keep({});
    console.log(JSON.stringify(result, null, 2));
  } catch (error) {
    keep({ refused: (error as Error).message });
    throw error;
  }
  }
} catch (error) {
  console.error((error as Error).message);
  process.exitCode = 1;
}
