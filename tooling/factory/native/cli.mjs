import { readFileSync } from "node:fs";

import { git } from "./git.mjs";
import { ci, ready, review } from "./github.mjs";
import { fix, note, round, start, status, task } from "./run.mjs";

const USAGE = `Usage: node tooling/factory/native/cli.mjs <command>
  start <plan> [--accept]
  status
  task <number>
  fix
  note <text>
  round ci|review [--extra]
  ci
  review <report.json>
  ready`;

const COMMANDS = {
  start: { values: 1, flag: "--accept", run: (root, plan, accept) => {
    start(root, plan, { accept });
    return status(root);
  } },
  status: { values: 0, run: (root) => status(root) },
  task: { values: 1, run: (root, number) => task(root, Number(number)) },
  fix: { values: 0, run: (root) => fix(root) },
  note: { values: 1, run: (root, text) => note(root, text) },
  round: { values: 1, flag: "--extra", run: (root, kind, extra) => round(root, kind, { extra }) },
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
  const command = Object.hasOwn(COMMANDS, name ?? "") ? COMMANDS[name] : null;
  const flagged = Boolean(command?.flag) && args.at(-1) === command.flag;
  const values = flagged ? args.slice(0, -1) : args;
  if (!command || values.length !== command.values) throw new Error(USAGE);
  const root = git(process.cwd(), "rev-parse", "--show-toplevel");
  console.log(JSON.stringify(await command.run(root, ...values, flagged), null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
