import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";

import { acquireClaim, currentClaim, releaseClaim, withClaim, type Activity } from "./claim.ts";
import { git } from "./git.ts";
import { ci, ready, review, type CiOutcome } from "./github.ts";
import { openHere } from "./here.ts";
import { land, update } from "./land.ts";
import { archiveRetrospective, removePhaseWorkspace, resolveRetrospective } from "./retrospective.ts";
import { draftPlan, fix, note, recordSession, registerPhasePlan, remember, round, start, status, task, validateWorkspacePlan, type RoundKind } from "./run.ts";
import { requireSessionHere, typedDelivery } from "./session.ts";
import { defaultWorkspaceHome, ensureWorkspace, phaseWorkspace, renameWorkspace } from "./workspace.ts";

const factoryCli = fileURLToPath(import.meta.url);

// A finished run keeps its claim until the PR is merged. Its retrospective is the next writer.
function finishedDelivery(root: string): string | undefined {
  const current = currentClaim(root);
  if (current?.activity !== "deliver") return undefined;
  try {
    resolveRetrospective(root);
    return current.owner;
  } catch {
    return undefined; // Not merged, or GitHub can't say: the refusal names the writer to recover.
  }
}

async function main(args: string[]): Promise<unknown> {
  const root = git(process.cwd(), "rev-parse", "--show-toplevel");
  const token = process.env.GROUNDLY_FACTORY_CLAIM ?? "";
  const write = <T>(operation: () => T) => withClaim(root, token, operation);
  const [name, value, flag, home] = args;
  if (name === "retro") {
    if (value === "resolve" && args.length <= 3) return { ...resolveRetrospective(root, flag), factoryCli };
    if (value === "archive" && flag && args.length <= 4) return write(() => archiveRetrospective(root, flag, home));
    throw new Error("Usage: retro resolve [plan-or-pr] | retro archive <report-path> [PR]");
  }
  if (name === "workspace") {
    if (value === "current" && args.length === 2) return phaseWorkspace(root);
    if (value === "remove" && flag && args.length === 3) {
      removePhaseWorkspace(root, flag);
      return { removed: flag };
    }
    if (value === "plan" && flag && home && args.length === 4) {
      return write(() => { registerPhasePlan(root, flag, home); return { plan: flag }; });
    }
    if (value === "rename" && flag && args.length === 3) return write(() => renameWorkspace(root, flag));
    if (value && flag === "--here" && args.length === 3) return { ...openHere(root, value), factoryCli };
    if (value && (args.length === 2 || (args.length === 4 && flag === "--home" && home))) {
      return { ...ensureWorkspace(root, value, home ?? process.env.GROUNDLY_WORKSPACE_HOME ?? defaultWorkspaceHome(root)), factoryCli };
    }
    throw new Error("Usage: workspace [<kind>/]<phase> [--home <absolute-path> | --here] | workspace current | workspace plan <path> <checked-commit> | workspace rename <phase> | workspace remove <phase>");
  }
  if (name === "claim") {
    if (value === "release" && args.length === 2) {
      releaseClaim(root, token);
      return { released: true };
    }
    if (value === "acquire" && flag && home && args.length === 4 && flag !== "cleanup") {
      if (flag === "deliver") requireSessionHere(root);
      return acquireClaim(root, flag as Activity, home, flag === "retro" && !token ? finishedDelivery(root) : undefined, token);
    }
    if (value === "recover" && flag && home && args[4] && args.length === 5 && home !== "cleanup") {
      if (home === "deliver") requireSessionHere(root);
      return acquireClaim(root, home as Activity, args[4], flag);
    }
    throw new Error("Usage: claim acquire <activity> <session> | claim recover <owner> <activity> <session> | claim release");
  }
  if (name === "locate" && value && args.length === 2) {
    validateWorkspacePlan(root, value);
    return { root };
  }
  if (name === "status" && args.length === 1) return status(root);
  if (name === "plan" && value && args.length === 2) return draftPlan(root, value);
  if (name === "start" && value) validateWorkspacePlan(root, value);
  try {
    const whole = name === "ci" && value === "--wait";
    if ((name === "ci" || name === "ready") && args.length === (whole ? 2 : 1)) {
      write(() => undefined);
      let recorded = false;
      const saveResult = <T>(operation: () => T) => write(() => {
        const saved = operation();
        const outcome = saved as CiOutcome;
        remember(root, args, name === "ci" && !["passed", "failed"].includes(outcome.result) ? { outcome } : {});
        recorded = true;
        return saved;
      });
      const result = name === "ci" ? await ci(root, { write: saveResult, bind: write, whole }) : await ready(root, { write: saveResult });
      if (!recorded) write(() => remember(root, args, {}));
      if ("result" in result && !["passed", "review"].includes(result.result)) process.exitCode = 1;
      return result;
    }
    return write(() => {
      let result: unknown;
      if (value && args.length === 2 && name === "task") result = task(root, Number(value));
      else if (value && args.length === 2 && name === "note") result = note(root, value);
      else if (args.length === 1 && name === "fix") result = fix(root);
      else if (args.length === 1 && name === "land") result = land(root);
      else if (args.length === 1 && name === "update") result = update(root);
      else if (value && (args.length === 2 || (args.length === 3 && flag === "--extra")) && name === "round") {
        result = round(root, value as RoundKind, { extra: flag === "--extra" });
      } else if (value && (args.length === 2 || (args.length === 3 && flag === "--accept")) && name === "start") {
        validateWorkspacePlan(root, value);
        const run = start(root, value, { accept: flag === "--accept", typed: typedDelivery(value) });
        const session = process.env.GROUNDLY_FACTORY_SESSION;
        if (session) recordSession(root, run, session);
        result = status(root);
      } else if (value && args.length === 2 && name === "review") {
        result = review(root, JSON.parse(readFileSync(value, "utf8")));
      } else {
        throw new Error("Usage: plan | workspace | claim | retro | locate | start | status | task | fix | note | round | ci | review | ready | update | land");
      }
      remember(root, args, {});
      return result;
    });
  } catch (error) {
    try {
      write(() => remember(root, args, { refused: (error as Error).message }));
    } catch {
      // A replaced writer must leave no record in the new session's history.
    }
    throw error;
  }
}

try {
  console.log(JSON.stringify(await main(process.argv.slice(2)), null, 2));
} catch (error) {
  console.error((error as Error).message);
  process.exitCode = 1;
}
