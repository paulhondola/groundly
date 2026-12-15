import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import {
  realpathSync,
  mkdtempSync,
  writeFileSync,
  rmSync,
  symlinkSync,
  readFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const schema = () => ({});
globalThis.Schema = new Proxy({}, { get: () => schema });
globalThis.Effect = { fn: (fn) => fn, try: (x) => x };
globalThis.T3 = { workflow: (name, options, run) => ({ name, options, run }) };
const d = await import("../../tooling/factory/deliver.ts");
function repo(t) {
  const root = mkdtempSync(join(realpathSync(tmpdir()), "groundly-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const git = (...args) => execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
  const put = (path, text) => writeFileSync(join(root, path), text);
  git("init", "-q", "-b", "main");
  git("config", "user.name", "Test");
  git("config", "user.email", "test@example.org");
  git("config", "commit.gpgsign", "false");
  git("config", "core.hooksPath", "/dev/null");
  git("remote", "add", "origin", "https://github.com/paulhondola/groundly.git");
  put("README", "start");
  git("add", ".");
  git("commit", "-qm", "base");
  const base = git("rev-parse", "HEAD");
  git("update-ref", "refs/remotes/origin/main", base);
  git("switch", "-qc", "feature");
  const plan = "- [ ] first\n- [ ] second\n";
  put("plan.md", plan);
  git("add", ".");
  git("commit", "-qm", "plan");
  return { root, put, git, plan, item: { branch: "feature", plan: "plan.md", base } };
}
test("preflight: clean and pinned, no main, dirty or escaped plans", (t) => {
  const { root, put, git, item } = repo(t);
  const check = (patch = {}) => d.preflight(root, { ...item, ...patch });
  assert.equal(check().start, git("rev-parse", "HEAD"));
  for (const patch of [
    { branch: "main" },
    { branch: "other" },
    { plan: "../plan.md" },
    { plan: "README" },
    { base: "main" },
  ])
    assert.throws(() => check(patch));
  put("junk", "x");
  assert.throws(() => check());
  git("add", "junk");
  assert.throws(() => check());
  symlinkSync("../x", join(root, "link.md"));
  git("add", ".");
  git("commit", "-qm", "links");
  assert.throws(() => check({ plan: "link.md" }));
  put("plan.md", "- [x] all");
  assert.throws(() => check());
  git("commit", "-qam", "done");
  assert.throws(() => check());
});
test("route: isolated advisor and explicit Claude choices only", () => {
  assert.throws(() => d.route("sonnet-advisor", {}));
  assert.throws(() =>
    d.route("sonnet-advisor", { advisorInstance: "claudeAgent", advisorVerified: true }),
  );
  assert.throws(() => d.route("codex", {}));
  assert.equal(d.route("sonnet", {}).model, "claude-sonnet-5-5");
  assert.equal(
    d.route("sonnet-advisor", { advisorInstance: "isolated", advisorVerified: true }).instanceId,
    "isolated",
  );
  assert.ok(d.opus("Advisor: Opus 5.5\nUsage: ..."));
  assert.ok(!d.opus("Advisor: off\nUsage: /advisor opus"));
});
test("route: only confirmed future reset, no duplicate wakeup", () => {
  const now = Date.parse("2026-12-15T00:00:00Z");
  const when = "2026-12-16T00:00:00Z";
  assert.equal(d.delay(when, now, 0), 86400000);
  for (const x of [undefined, "tomorrow", when]) assert.equal(d.delay(x, now, now + 86400000), 0);
  assert.equal(d.delay(when, now + 86400001, 0), 0);
});
function task(r, plan, work = true) {
  r.put("plan.md", plan);
  if (work) r.put("README", plan);
  r.git("commit", "-qam", "task");
  return r.git("rev-parse", "HEAD");
}
test("work: resume after first commit and reject foreign changes", (t) => {
  const r = repo(t),
    b = d.preflight(r.root, r.item);
  const commits = [task(r, r.plan.replace("[ ]", "[x]"))];
  const work = { status: "done", summary: "ok", commits };
  assert.throws(() => d.verifyWork(b, work), /unfinished/);
  commits.push(task(r, r.plan.replaceAll("[ ]", "[x]")));
  assert.equal(d.verifyWork(b, work).head, commits[1]);
  assert.throws(() => d.verifyWork(b, { ...work, commits: commits.slice(1) }));
  assert.throws(() => d.verifyWork(b, { ...work, status: "blocked" }));
});
test("work: reject edited requirements, fake completion or reverted ticks", (t) => {
  for (const change of ["different", "removed", "empty", "reverted"]) {
    const r = repo(t),
      b = d.preflight(r.root, r.item);
    const commits = [task(r, r.plan.replace("[ ]", "[x]"))];
    let text = r.plan.replaceAll("[ ]", "[x]");
    if (change === "different") text += "new rule";
    if (change === "removed") text = text.split("\n")[0];
    if (change === "reverted") text = r.plan;
    commits.push(task(r, text, change !== "empty"));
    assert.throws(() => d.verifyWork(b, { commits, status: "done", summary: "ok" }));
  }
});
test("delivery: reconcile interrupted pushes and creates without duplicates", () => {
  const sha = "a".repeat(40);
  const b = { branch: "feature" };
  let remote = null,
    prs = [],
    writes = [];
  const port = {
    remote: () => remote,
    list: () => prs,
    push: () => {
      writes.push("push");
      remote = sha;
      throw Error("interrupted");
    },
    create: () => {
      writes.push("create");
      prs = [
        {
          number: 8,
          headRefOid: sha,
          isDraft: true,
          baseRefName: "main",
          headRefName: "feature",
          isCrossRepository: false,
        },
      ];
      throw Error("interrupted");
    },
  };
  assert.equal(d.publish(b, { head: sha }, port), 8);
  prs.push(prs[0]);
  assert.throws(() => d.publish(b, { head: sha }, port));
  port.list = () => {
    throw Error("offline");
  };
  assert.throws(() => d.publish(b, { head: sha }, port));
  assert.deepEqual(writes, ["push", "create"]);
});
test("delivery: missing, stale and incomplete CI cannot turn green", () => {
  const jobs = ["cli", "mcp", "server", "client", "contracts", "telemetry", "rag"]
    .map((x) => "py (" + x + ")")
    .concat("workspace", "web", "macos");
  const checks = jobs.map((name) => ({
    name,
    status: "completed",
    conclusion: "success",
    head_sha: "current",
    app: { slug: "github-actions" },
  }));
  assert.equal(d.ci([], "current"), "missing");
  assert.equal(d.ci(checks, "old"), "missing");
  assert.equal(d.ci(checks.slice(1), "current"), "missing");
  assert.equal(d.ci(checks, "current"), "passing");
  checks[0].status = "queued";
  assert.equal(d.ci(checks, "current"), "pending");
  checks[0].status = "completed";
  checks[0].conclusion = "failure";
  assert.equal(d.ci(checks, "current"), "failed");
});
test("delivery: timeout and two-round budget then explicit extension", () => {
  assert.equal(d.expired("missing", 300000), true);
  assert.equal(d.expired("pending", 3599999), false);
  assert.equal(d.expired("pending", 3600000), true);
  assert.equal(d.budget(1, 0), true);
  assert.equal(d.budget(2, 0), false);
  assert.equal(d.budget(2, 1), true);
  assert.equal(d.budget(3, 1), false);
});
function reviewed() {
  const scope = { head: "a", target: "main", mergeBase: "b" };
  const roles = [
    "correctness",
    "architecture",
    "security",
    "simplicity",
    "testing",
    "reliability",
    "performance",
    "grounding",
    "usability",
    "requirements",
  ];
  const report = {
    ...scope,
    verdict: "Ready",
    findings: [],
    coverage: roles.map((role) => ({
      role: role + "-reviewer",
      status: "reviewed",
      head: "a",
      evidence: "verified",
    })),
  };
  return { scope, report };
}
test("review: only ten distinct completed roles with fresh evidence can pass", () => {
  const { scope, report } = reviewed();
  assert.ok(d.canReady(scope, report));
  for (const patch of [{ target: "other" }, { mergeBase: "c" }, { head: "b" }])
    assert.ok(!d.canReady({ ...scope, ...patch }, report));
  for (const patch of [
    { coverage: report.coverage.slice(1) },
    { verdict: "Incomplete" },
    { verdict: "Block" },
    { findings: [{ severity: "blocker" }] },
  ])
    assert.ok(!d.canReady(scope, { ...report, ...patch }));
  for (const patch of [
    { status: "failed" },
    { role: "testing-reviewer" },
    { head: "b" },
    { evidence: "" },
  ]) {
    const copy = structuredClone(report);
    Object.assign(copy.coverage[0], patch);
    assert.ok(!d.canReady(scope, copy));
  }
});
test("finish: reject conflicts and stale revisions, adopt ready and undo a race", () => {
  const { scope, report } = reviewed();
  let draft = true,
    actions = [],
    changed = false;
  const port = {
    inspect: () => ({ scope, passing: true, mergeable: "MERGEABLE", draft }),
    setDraft: (v) => {
      actions.push(v);
      draft = v;
    },
  };
  for (const mergeable of ["UNKNOWN", "CONFLICTING"])
    assert.equal(
      d.ready(report, { ...port, inspect: () => ({ ...port.inspect(), mergeable }) }),
      false,
    );
  assert.ok(d.ready(report, port));
  assert.ok(d.ready(report, port));
  assert.deepEqual(actions, [false]);
  draft = true;
  const racing = { ...port, inspect: () => ({ ...port.inspect(), passing: draft }) };
  assert.equal(d.ready(report, racing), false);
  assert.deepEqual(actions, [false, false, true]);
});
test("finish: queue rejects repeated branches and bad approval references", () => {
  const item = { branch: "one", base: "a".repeat(40), plan: "one.md", start: "b".repeat(40) };
  assert.throws(() =>
    d.items({ items: [item, item], includedOnly: true, implement: "sonnet", remediate: "sonnet" }),
  );
  assert.throws(() => d.items({ items: [item] }));
  assert.throws(() =>
    d.items({
      items: [{ ...item, start: "HEAD" }],
      includedOnly: true,
      implement: "sonnet",
      remediate: "sonnet",
    }),
  );
  assert.equal(
    d.items({ items: [item], includedOnly: true, implement: "sonnet", remediate: "sonnet" }).length,
    1,
  );
});
import cp from "node:child_process";
import { syncBuiltinESMExports } from "node:module";

// Real disposable Git branches, with the network and paid turns replaced at the edges.
function rehearsal(t, mode) {
  const r = repo(t);
  const { git, root, plan, item } = r;
  const start = git("rev-parse", "HEAD");
  const names = ["feature", "two", "three", "four"];
  for (const name of names.slice(1)) git("branch", name);
  const input = {
    project: root,
    includedOnly: true,
    advisorVerified: true,
    advisorInstance: "isolated",
    items: names.map((branch, i) => ({ ...item, branch, start, requires: i === 2 ? [1] : [] })),
  };
  const pushed = {},
    prs = [],
    seen = new Set(),
    calls = [];
  let active = "",
    failOnce = mode === "ci",
    reset = false,
    polls = 0;
  const raw = cp.execFileSync;
  const original = globalThis.T3;
  t.after(() => {
    cp.execFileSync = raw;
    syncBuiltinESMExports();
    globalThis.T3 = original;
  });
  cp.execFileSync = (cmd, args, opts) => {
    if (cmd === "git") {
      if (args[0] === "fetch" || (args[0] === "cat-file" && args[2].endsWith("orchestrator.md")))
        return "";
      if (args[0] === "ls-remote") {
        const name = args[3].slice("refs/heads/".length);
        return name === "main" ? item.base : (pushed[name] ?? "");
      }
      if (args[0] === "push") {
        pushed[active] = git("rev-parse", "HEAD");
        if (mode === "ambiguous") throw Error("lost push response");
        return "";
      }
      return raw(cmd, args, opts);
    }
    if (cmd === "t3")
      return JSON.stringify({
        thread: { status: "failed", usageLimitResetAt: new Date(Date.now() + 3000).toISOString() },
        error: "weekly limit",
      });
    if (cmd !== "gh") throw Error("unexpected command");
    if (args[0] === "api") {
      const jobs = ["cli", "mcp", "server", "client", "contracts", "telemetry", "rag"]
        .map((x) => "py (" + x + ")")
        .concat("workspace", "web", "macos");
      const failed = failOnce || (mode === "rerun" && polls > 0);
      failOnce = false;
      polls++;
      return JSON.stringify({
        total_count: 10,
        check_runs: jobs.map((name) => ({
          name,
          app: { slug: "github-actions" },
          head_sha: pushed[active],
          status: "completed",
          conclusion: failed ? "failure" : "success",
        })),
      });
    }
    if (args[1] === "list") return JSON.stringify(prs.filter((p) => p.headRefName === active));
    if (args[1] === "create") {
      prs.push({
        state: "OPEN",
        number: prs.length + 1,
        headRefName: active,
        baseRefName: "main",
        baseRefOid: item.base,
        isCrossRepository: false,
        isDraft: true,
        headRefOid: pushed[active],
        mergeable: "MERGEABLE",
        statusCheckRollup: [{ conclusion: "SUCCESS" }],
      });
      if (mode === "ambiguous") throw Error("lost create response");
      return "";
    }
    const pr = prs[Number(args[2]) - 1];
    if (args[1] === "view") return JSON.stringify({ ...pr, headRefOid: pushed[pr.headRefName] });
    if (args[1] === "ready") {
      pr.isDraft = args.includes("--undo");
      return "";
    }
    throw Error("unexpected gh write");
  };
  syncBuiltinESMExports();
  const once = (k) => {
    assert.ok(!seen.has(k), k);
    seen.add(k);
  };
  globalThis.T3 = {
    step: {
      *try(k, opts, fn) {
        once(k);
        if (mode === "stale" && k.endsWith("-ready")) {
          prs[0].isDraft = false;
          pushed[active] = "0".repeat(40);
        }
        return { outcome: "done", value: fn.try() };
      },
    },
    *sleep(k) {
      once(k);
      reset = true;
    },
    *stop(reason) {
      throw Error(reason);
    },
    *ask(k) {
      throw Error("asked: " + k);
    },
    agent: {
      *try(k, opts) {
        once(k);
        calls.push(k);
        active = git("branch", "--show-current");
        const done = (value) => ({
          outcome: "done",
          value,
          thread:
            mode === "lost"
              ? undefined
              : mode === "replaced"
                ? { threadId: k }
                : (opts.thread ?? { threadId: k }),
        });
        if (opts.brief === "/advisor") return done("Advisor: Opus 5.5");
        if (k.includes("implement")) {
          if (mode === "quota" && !reset)
            return { outcome: "failed", reason: "weekly limit", thread: { threadId: "limited" } };
          if (active === "two") {
            if (mode === "dirty") r.put("leftover", "keep");
            return done({ status: "blocked", question: "needs a decision", commits: [] });
          }
          const commits = [
            task(r, plan.replace("[ ]", "[x]")),
            task(r, plan.replaceAll("[ ]", "[x]")),
          ];
          return done({ status: "done", summary: "implemented", commits });
        }
        if (k.includes("-fix-") || k.includes("-remediate-")) {
          r.put("README", "fixed");
          git("commit", "-qam", "fix");
          return done({ status: "done", commits: [git("rev-parse", "HEAD")] });
        }
        if (k.endsWith("recheck")) return done({ summary: "checked" });
        const { report } = reviewed();
        report.status = "done";
        report.head = pushed[active];
        report.mergeBase = item.base;
        for (const c of report.coverage) c.head = report.head;
        if (mode === "block" && active === "feature") {
          report.verdict = "Block";
          report.findings = [{ severity: "blocker", detail: "bug" }];
        }
        return done(report);
      },
    },
  };
  if (mode === "quota") input.workflowOwnsResume = true;
  return {
    input,
    root,
    prs,
    calls,
    wake: () => {
      reset = true;
    },
    run: () => d.default.run(input).next().value,
  };
}
test("finish: independent queue releases clean blocks and skips pending dependencies", (t) => {
  const lab = rehearsal(t, "ci");
  const { results } = lab.run();
  assert.deepEqual(
    results.map((r) => r.status),
    ["ready", "deferred", "deferred", "ready"],
  );
  assert.equal(results[0].rounds.ci, 1);
  assert.equal(lab.prs.length, 2);
});
test("finish: dirty blocked task never switches", (t) => {
  const lab = rehearsal(t, "dirty");
  assert.throws(lab.run, /dirty/);
  assert.equal(readFileSync(join(lab.root, "leftover"), "utf8"), "keep");
});
test("finish: fixes invalidate previous verdict and hold draft", (t) => {
  const lab = rehearsal(t, "block");
  const { results } = lab.run();
  assert.equal(results[0].status, "draft");
  assert.equal(results[0].rounds.review, 1);
  assert.ok(lab.prs[0].isDraft);
});
test("route: quota wait rechecks the same profile before resuming, no retry spend", (t) => {
  const lab = rehearsal(t, "quota");
  lab.input.items.length = 1;
  const original = Date.now;
  let clock = original();
  Date.now = () => clock;
  t.after(() => {
    Date.now = original;
  });
  let waits = 0;
  T3.sleep = function* (key, duration) {
    assert.match(key, /-reset$/);
    clock += parseInt(duration);
    waits++;
    lab.wake();
  };
  const result = lab.run();
  assert.equal(result.results[0].status, "ready");
  assert.equal(result.results[0].rounds.ci, 0);
  assert.equal(waits, 1);
  assert.equal(lab.calls.filter((k) => k.endsWith("-advisor")).length, 2);
});
test("finish: existing ready PR with stale evidence returns to draft", () => {
  const { report, scope } = reviewed();
  let draft = false;
  assert.equal(
    d.ready(report, {
      inspect: () => ({
        draft,
        passing: true,
        mergeable: "MERGEABLE",
        scope: { ...scope, head: "changed" },
      }),
      setDraft: (v) => (draft = v),
    }),
    false,
  );
  assert.ok(draft);
});
test("route: invalid model defaults and billing are refused before queue execution", () => {
  const req = {
    branch: "x",
    start: "a".repeat(40),
    base: "b".repeat(40),
    plan: "p.md",
    includedOnly: true,
  };
  assert.throws(() => d.items({ ...req, review: "astra" }));
  assert.throws(() =>
    d.items({
      ...req,
      implement: "sonnet-advisor",
      advisorInstance: "claudeAgent",
      advisorVerified: true,
    }),
  );
});
test("finish: replay of settled steps never dispatches a second agent or PR", (t) => {
  const lab = rehearsal(t, "normal");
  const results = new Map();
  for (const method of [T3.step, T3.agent]) {
    const original = method.try;
    method.try = function* (key, ...args) {
      if (!results.has(key)) results.set(key, structuredClone(yield* original(key, ...args)));
      return structuredClone(results.get(key));
    };
  }
  const first = lab.run(),
    calls = lab.calls.slice();
  assert.deepEqual(lab.run(), first);
  assert.deepEqual(lab.calls, calls);
  assert.equal(lab.prs.length, 2);
});
test("finish: single run cannot merge and withdrawal leaves ready PR alone", (t) => {
  const lab = rehearsal(t, "normal");
  Object.assign(lab.input, lab.input.items[0]);
  delete lab.input.items;
  globalThis.Option = { isNone: (x) => x == null };
  T3.ask = function* () {
    return null;
  };
  assert.throws(lab.run, /Stopped at/);
  assert.equal(lab.prs[0].isDraft, false);
});
test("delivery: missing advisor cannot start paid work", (t) => {
  const lab = rehearsal(t, "normal");
  lab.input.items.length = 1;
  const original = T3.agent.try;
  T3.agent.try = function* (key, ...args) {
    if (key.endsWith("-advisor")) return { outcome: "done", value: "Advisor: off" };
    return yield* original(key, ...args);
  };
  assert.throws(lab.run, /unverified/);
  assert.equal(lab.prs.length, 0);
});
for (const mode of ["lost", "replaced"])
  test("regression: " + mode + " Advisor thread cannot publish", (t) => {
    const lab = rehearsal(t, mode);
    lab.input.items.length = 1;
    assert.throws(lab.run, /thread/i);
    assert.equal(lab.prs.length, 0);
  });
test("regression: a failing rerun after green prevents review", (t) => {
  const lab = rehearsal(t, "rerun");
  lab.input.items.length = 1;
  try {
    lab.run();
  } catch (e) {
    assert.match(e.message, /CI/);
  }
  assert.ok(!lab.calls.some((k) => k.includes("review")));
});
test("regression: ready write replay with changed remote HEAD restores draft", (t) => {
  const lab = rehearsal(t, "stale");
  lab.input.items.length = 1;
  assert.throws(lab.run, /stale|uncertain/i);
  assert.ok(lab.prs[0].isDraft);
});
test("regression: lost push and create replies reconcile within the durable step", (t) => {
  const lab = rehearsal(t, "ambiguous");
  lab.input.items.length = 1;
  assert.equal(lab.run().results[0].status, "ready");
  assert.equal(lab.prs.length, 1);
});
