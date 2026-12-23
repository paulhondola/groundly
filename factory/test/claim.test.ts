import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { test } from "node:test";
import { git } from "../src/git.ts";
import { acquireClaim, releaseClaim, withClaim } from "../src/claim.ts";
import { requireSessionHere } from "../src/session.ts";

test("a claim excludes another writer and replacement invalidates the old token", (t) => {
  const root = mkdtempSync(`${tmpdir()}/factory-claim-`);
  t.after(() => rmSync(root, { force: true, recursive: true }));
  git(root, "init");
  const a = acquireClaim(root, "deliver", "a");
  assert.throws(() => acquireClaim(root, "phase", "b"), /session a/);
  assert.throws(() => acquireClaim(root, "deliver", "b", "wrong"), /changed/);
  const b = acquireClaim(root, "deliver", "b", a.owner);
  assert.throws(() => withClaim(root, a.token, () => assert.fail()), /session b/);
  assert.equal(withClaim(root, b.token, () => 42), 42);
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const acquire = (activity: string) => execFileSync(process.execPath, [cli, "claim", "acquire", activity, "b"],
    { cwd: root, env: { ...process.env, GROUNDLY_FACTORY_CLAIM: b.token }, encoding: "utf8", stdio: "pipe" });
  assert.deepEqual(JSON.parse(acquire("deliver")), b);
  assert.throws(() => acquire("retro"), /claim is for deliver/);
  releaseClaim(root, b.token);
  assert.throws(() => releaseClaim(root, a.token), /no longer owns/);
});

test("a delivery refuses a session started in another worktree", (t) => {
  const base = realpathSync(mkdtempSync(`${tmpdir()}/factory-session-`));
  t.after(() => rmSync(base, { force: true, recursive: true }));
  const main = `${base}/main`;
  const [phase, other] = [`${main}/.claude/worktrees/8`, `${main}/.claude/worktrees/other`];
  mkdirSync(main);
  git(main, "init", "-b", "main");
  git(main, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Base");
  for (const path of [phase, other]) git(main, "worktree", "add", "--detach", path);
  const projects = `${base}/config/projects`;
  mkdirSync(`${projects}/one`, { recursive: true });
  // The last folder counts, except for a session that started in the main checkout. A line still being written is skipped.
  const session = (id: string, ...folders: string[]) => writeFileSync(`${projects}/one/${id}.jsonl`,
    folders.map((cwd) => JSON.stringify({ cwd }) + "\n").join("") + "{\"cwd\":");
  session("wrong", phase, `${other}/apps`);
  session("right", other, `${phase}/apps`);
  session("main", main);
  session("coordinator", main, `${other}/apps`);
  assert.throws(() => requireSessionHere(phase, "wrong", projects), (error: Error) => error.message.includes(other) && error.message.includes(phase));
  for (const id of ["right", "main", "coordinator", "unknown", ""]) requireSessionHere(phase, id, projects);

  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const acquire = (activity: string, id: string) => execFileSync(process.execPath, [cli, "claim", "acquire", activity, id],
    { cwd: phase, env: { ...process.env, CLAUDE_CONFIG_DIR: `${base}/config`, CLAUDE_CODE_SESSION_ID: id, GROUNDLY_FACTORY_CLAIM: "" }, encoding: "utf8", stdio: "pipe" });
  assert.throws(() => acquire("deliver", "wrong"), /started in/);
  assert.equal(JSON.parse(acquire("deliver", "right")).activity, "deliver");
});
