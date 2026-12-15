import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { preview, admit } from "../../tooling/factory/native/admission.mjs";
import { status } from "../../tooling/factory/native/state.mjs";

const origin = "https://github.com/paulhondola/groundly.git";
const plan = "docs/superpowers/plans/feature.md";
const protocol = "docs/agents/review/protocol.md";

function fixture(t) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "groundly-native-")));
  t.after(() => rmSync(root, { force: true, recursive: true }));
  const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8", stdio: "pipe" }).trim();
  git("init", "-b", "main");
  git("config", "user.name", "Integration test");
  git("config", "user.email", "test@example.invalid");
  git("config", "commit.gpgsign", "false");
  git("remote", "add", "origin", origin);
  mkdirSync(join(root, "docs/agents/review"), { recursive: true });
  writeFileSync(join(root, protocol), "# Trusted protocol\n");
  git("add", protocol);
  git("commit", "-m", "Establish trusted controls");
  const base = git("rev-parse", "HEAD");
  git("switch", "-c", "feature");
  mkdirSync(join(root, "docs/superpowers/plans"), { recursive: true });
  writeFileSync(join(root, plan), "# Plan\n\n- [ ] Change behavior\n");
  git("add", plan);
  git("commit", "-m", "Approve plan");
  return { root, git, target: () => base, base };
}

test("preview and status are read-only", (t) => {
  const { root, target, git, base } = fixture(t);
  const scope = preview(root, plan, target);
  assert.equal(scope.base, base);
  assert.equal(scope.start, git("rev-parse", "HEAD"));
  assert.equal(scope.planBlob, git("rev-parse", "HEAD:" + plan));
  assert.equal(status(root), null);
  assert.equal(existsSync(join(root, ".git/groundly-delivery")), false);
});

test("admission rejects changed plans, unverified routes and duplicate owners", (t) => {
  const { root, target, git } = fixture(t);
  const before = preview(root, plan, target);
  const evidence = { includedOnly: true, implementation: "sonnet-advisor", ci: "sonnet", review: "opus", remediation: "sonnet-advisor", profile: "isolated" };
  assert.throws(() => admit(root, before, {}, target), /included usage/i);
  writeFileSync(join(root, plan), "# Revised\n\n- [ ] Another change\n");
  assert.throws(() => admit(root, before, evidence, target), /dirty/i);
  git("commit", "-am", "Change plan");
  assert.throws(() => admit(root, before, evidence, target), /preview changed/i);
  const approved = preview(root, plan, target);
  const run = admit(root, approved, evidence, target);
  assert.equal(status(root).id, run.id);
  assert.throws(() => admit(root, approved, evidence, target), /already owned/i);
});

test("preview rejects escaped plans, wrong remotes, main, and unavailable target controls", (t) => {
  const { root, target, git } = fixture(t);
  assert.throws(() => preview(root, "../feature.md", target), /plan path/i);
  assert.throws(() => preview(root, plan, () => "0".repeat(40)), /target commit/i);
  git("remote", "set-url", "--push", "origin", "https://github.com/elsewhere/elsewhere");
  assert.throws(() => preview(root, plan, target), /unexpected origin/i);
  git("remote", "set-url", "--push", "origin", origin);
  git("switch", "main");
  assert.throws(() => preview(root, plan, target), /work branch/i);
});

test("adopts completed pending work once and refuses dirty or unrelated commits", async (t) => {
  const { root, target, git } = fixture(t);
  const scope = preview(root, plan, target);
  const evidence = { includedOnly: true, ...scope.routes, profile: "isolated" };
  const run = admit(root, scope, evidence, target);
  const { beginTask, reconcileTask } = await import("../../tooling/factory/native/work.mjs");
  beginTask(root, run.id);
  writeFileSync(join(root, "implementation.txt"), "behavior\n");
  assert.throws(() => reconcileTask(root, run.id), /dirty/i);
  writeFileSync(join(root, plan), "# Plan\n\n- [x] Change behavior\n");
  git("add", plan, "implementation.txt");
  git("commit", "-m", "Complete task");
  const completed = reconcileTask(root, run.id);
  assert.equal(completed.expectedHead, git("rev-parse", "HEAD"));
  assert.equal(completed.phase, "checks");
  assert.deepEqual(reconcileTask(root, run.id), completed);
  git("commit", "--allow-empty", "-m", "Foreign commit");
  assert.throws(() => reconcileTask(root, run.id), /unexpected head/i);
});

test("rejects checkbox-only changes and edited requirements during recovery", async (t) => {
  const { root, target, git } = fixture(t);
  const scope = preview(root, plan, target);
  const run = admit(root, scope, { includedOnly: true, ...scope.routes, profile: "isolated" }, target);
  const { beginTask, reconcileTask } = await import("../../tooling/factory/native/work.mjs");
  beginTask(root, run.id);
  writeFileSync(join(root, plan), "# Plan\n\n- [x] Change behavior\n");
  git("commit", "-am", "Tick without implementing");
  assert.throws(() => reconcileTask(root, run.id), /checkbox-only/i);
  writeFileSync(join(root, "implementation.txt"), "behavior\n");
  writeFileSync(join(root, plan), "# Plan\n\n- [x] Different behavior\n");
  git("add", plan, "implementation.txt");
  git("commit", "--amend", "--no-edit");
  assert.throws(() => reconcileTask(root, run.id), /plan requirements changed/i);
});

test("CI refuses missing, truncated, stale and non-GitHub Actions evidence", async () => {
  const { ciStatus, requiredJobs } = await import("../../tooling/factory/native/evidence.mjs");
  const head = "f".repeat(40);
  const runs = requiredJobs.map((name) => ({
    name, head_sha: head, status: "completed", conclusion: "success",
    app: { slug: "github-actions" },
  }));
  function inspect(checkRuns, total = checkRuns.length, rollup = [{ conclusion: "SUCCESS" }]) {
    return ciStatus(head, { headRefOid: head, statusCheckRollup: rollup },
      { total_count: total, check_runs: checkRuns });
  }
  assert.equal(inspect(runs), "passing");
  assert.equal(inspect(runs, runs.length + 1), "unknown");
  assert.equal(inspect(runs.slice(1)), "missing");
  assert.equal(inspect(runs.map((run) => ({ ...run, head_sha: "a".repeat(40) }))), "missing");
  assert.equal(inspect(runs.map((run) => ({ ...run, app: { slug: "third-party" } }))), "missing");
  assert.equal(inspect(runs, runs.length, [{ conclusion: "FAILURE" }]), "failed");
});

test("readiness requires matching scope and ten distinct results for the current candidate", async () => {
  const { reviewRoles, reviewPasses } = await import("../../tooling/factory/native/evidence.mjs");
  const scope = {
    repository: "paulhondola/groundly", pr: 7, target: "main",
    head: "f".repeat(40), mergeBase: "a".repeat(40),
  };
  const coverage = reviewRoles.map((role) => ({
    role, head: scope.head, status: "reviewed", evidence: "Read the pinned diff.",
  }));
  const report = { ...scope, verdict: "Ready", coverage, findings: [] };
  assert.equal(reviewPasses(scope, report), true);
  assert.equal(reviewPasses({ ...scope, pr: 8 }, report), false);
  assert.equal(reviewPasses({ ...scope, mergeBase: "b".repeat(40) }, report), false);
  assert.equal(reviewPasses(scope, { ...report, coverage: coverage.slice(1) }), false);
  assert.equal(reviewPasses(scope, { ...report, coverage: [...coverage.slice(1), coverage[1]] }), false);
  assert.equal(reviewPasses(scope, { ...report, findings: [{ severity: "blocker" }] }), false);
});

test("owner without a matching record requires reconciliation", (t) => {
  const { root } = fixture(t);
  const stateDir = join(root, ".git", "groundly-delivery");
  mkdirSync(stateDir);
  writeFileSync(join(stateDir, "owner"), "interrupted\n");
  assert.throws(() => status(root), /owner but no run record/i);
  writeFileSync(join(stateDir, "run.json"), JSON.stringify({ version: 1, id: "another" }));
  assert.throws(() => status(root), /ownership does not match/i);
});
