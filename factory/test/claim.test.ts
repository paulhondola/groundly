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
  releaseClaim(root, b.token);
  assert.throws(() => releaseClaim(root, a.token), /no longer owns/);
});
