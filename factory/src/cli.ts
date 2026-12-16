import { readFileSync } from "node:fs";

import { git } from "./git.ts";
import { ci, ready, review } from "./github.ts";
import { draftPlan, fix, note, round, start, status, task, type RoundKind } from "./run.ts";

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
  const command = name && Object.hasOwn(COMMANDS, name) ? COMMANDS[name] : undefined;
  const flagged = Boolean(command?.flag) && args.at(-1) === command?.flag;
  const values = flagged ? args.slice(0, -1) : args;
  if (!command || values.length !== command.values) throw new Error(USAGE);
  const root = git(process.cwd(), "rev-parse", "--show-toplevel");
  console.log(JSON.stringify(await command.run(root, values[0] ?? "", flagged), null, 2));
} catch (error) {
  console.error((error as Error).message);
  process.exitCode = 1;
}
