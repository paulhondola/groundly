import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { git, requireCondition } from "./git.mjs";

function directory(root) {
  return join(git(root, "rev-parse", "--absolute-git-dir").trim(), "groundly-delivery");
}

export function status(root) {
  const parent = directory(root);
  let owner;
  try {
    owner = readFileSync(join(parent, "owner"), "utf8").trim();
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  let run;
  try {
    run = JSON.parse(readFileSync(join(parent, "run.json"), "utf8"));
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    if (owner !== undefined) throw new Error("Checkout has an owner but no run record. Reconcile ownership before retrying.");
    return null;
  }
  requireCondition(run?.version === 1 && typeof run.id === "string", "Unknown delivery state");
  requireCondition(run.id === owner, "Delivery ownership does not match the run record");
  return run;
}

export function writeState(root, run) {
  const parent = directory(root);
  const tempfile = join(parent, `run-${randomUUID()}.tmp`);
  writeFileSync(tempfile, JSON.stringify(run) + "\n", { flag: "wx", mode: 0o600, flush: true });
  renameSync(tempfile, join(parent, "run.json"));
}

export function claim(root, scope, profile, verify) {
  const directoryPath = directory(root);
  mkdirSync(directoryPath, { recursive: true, mode: 0o700 });
  const id = randomUUID();
  try {
    writeFileSync(join(directoryPath, "owner"), id + "\n", { flag: "wx", mode: 0o600, flush: true });
  } catch (error) {
    if (error.code === "EEXIST") throw new Error("Checkout is already owned by a delivery run");
    throw error;
  }
  // An interruption here preserves the lease for explicit reconciliation.
  verify();
  const run = { version: 1, id, scope, profile, expectedHead: scope.start, phase: "admitted" };
  writeState(root, run);
  return run;
}
