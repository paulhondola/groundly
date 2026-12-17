import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { test } from "node:test";
import { git } from "../src/git.ts";
import { acquireClaim, releaseClaim, withClaim } from "../src/claim.ts";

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
