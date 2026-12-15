import { realpathSync } from "node:fs";

import { preview } from "./admission.mjs";
import { status } from "./state.mjs";

const [action, plan, ...extra] = process.argv.slice(2);
try {
  const root = realpathSync(process.cwd());
  if (action === "preview" && plan && !extra.length) {
    console.log(JSON.stringify(preview(root, plan), null, 2));
  } else if (action === "status" && plan === undefined) {
    console.log(JSON.stringify(status(root), null, 2));
  } else {
    throw new Error("Usage: node tooling/factory/native/cli.mjs status | preview <plan>");
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
