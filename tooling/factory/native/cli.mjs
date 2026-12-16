import { git } from "./git.mjs";
import { start } from "./run.mjs";

const USAGE = "Usage: node tooling/factory/native/cli.mjs start <plan> [--accept]";

const print = (value) => console.log(JSON.stringify(value, null, 2));
const args = process.argv.slice(2);
const flags = args.filter((arg) => arg.startsWith("--"));
const [command, value, ...extra] = args.filter((arg) => !arg.startsWith("--"));

try {
  const root = git(process.cwd(), "rev-parse", "--show-toplevel");
  const only = (...allowed) => flags.every((flag) => allowed.includes(flag)) && !extra.length;
  if (command === "start" && value && only("--accept")) {
    print(start(root, value, { accept: flags.includes("--accept") }));
  } else {
    throw new Error(USAGE);
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
