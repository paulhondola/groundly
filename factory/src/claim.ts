import { randomUUID } from "node:crypto";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { requireCondition } from "./git.ts";
import { phaseWorkspace, stateDirectory } from "./workspace.ts";

export type Activity = "phase" | "deliver" | "retro" | "cleanup";
export type Claim = { owner: string; token: string; activity: Activity; session: string };

function transaction<T>(root: string, operation: (db: DatabaseSync, current: Claim | undefined) => T): T {
  const dir = stateDirectory(root);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const db = new DatabaseSync(join(dir, "writer.sqlite"));
  try {
    db.exec("PRAGMA busy_timeout = 5000; CREATE TABLE IF NOT EXISTS writer (slot INTEGER PRIMARY KEY CHECK (slot = 1), owner TEXT NOT NULL, token TEXT NOT NULL, activity TEXT NOT NULL, session TEXT NOT NULL); BEGIN IMMEDIATE");
    const current = db.prepare("SELECT owner, token, activity, session FROM writer WHERE slot = 1").get() as Claim | undefined;
    const result = operation(db, current);
    db.exec("COMMIT");
    return result;
  } finally {
    db.close();
  }
}

const busy = (root: string, claim: Claim) => `Workspace writer ${claim.owner} is running ${claim.activity} in session ${claim.session}, in ${root}`;

export function acquireClaim(root: string, activity: Activity, session: string, replace?: string, token?: string): Claim {
  requireCondition(["phase", "deliver", "retro", "cleanup"].includes(activity) && session.trim(), "A valid activity and session are required");
  return transaction(root, (db, current) => {
    if (replace !== undefined) requireCondition(current?.owner === replace, "The workspace writer changed before recovery");
    else if (token) {
      requireCondition(current?.token === token, "This session no longer owns the workspace");
      requireCondition(current.activity === activity, `This claim is for ${current.activity}, not ${activity}`);
      return current;
    } else if (current) throw new Error(busy(root, current));
    const claim = { owner: randomUUID(), token: randomUUID(), activity, session };
    db.prepare("INSERT OR REPLACE INTO writer VALUES (1, ?, ?, ?, ?)").run(claim.owner, claim.token, activity, session);
    return claim;
  });
}

export const currentClaim = (root: string) => transaction(root, (_db, current) => current);

export function releaseClaim(root: string, token: string): void {
  transaction(root, (db, current) => {
    requireCondition(token && current?.token === token, "This session no longer owns the workspace");
    db.exec("DELETE FROM writer WHERE slot = 1");
  });
}

export function withClaim<T>(root: string, token: string, operation: () => T): T {
  return transaction(root, (_db, current) => {
    if (current?.token === token && token) return operation();
    if (!current && !token && !phaseWorkspace(root)) return operation();
    throw new Error(current ? busy(root, current) : "Acquire a writing claim in this phase workspace first");
  });
}

export type WriteGuard = <T>(operation: () => T) => T;
export const unguarded: WriteGuard = (operation) => operation();
