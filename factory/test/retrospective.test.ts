import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { acquireClaim, releaseClaim, withClaim } from "../src/claim.ts";
import { git } from "../src/git.ts";
import { archiveRetrospective, removePhaseWorkspace, resolveRetrospective } from "../src/retrospective.ts";
import { remember, save, type Run, type SessionLocator } from "../src/run.ts";
import { ensureWorkspace } from "../src/workspace.ts";

test("the merged phase can retire without losing its retrospective or affecting another phase", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "factory-retro-"));
  const oldPath = process.env.PATH;
  t.after(() => { process.env.PATH = oldPath; rmSync(dir, { force: true, recursive: true }); });
  const primary = join(dir, "primary");
  mkdirSync(primary);
  git(primary, "init", "-b", "main");
  git(primary, "config", "user.email", "test@example.invalid");
  git(primary, "config", "user.name", "Factory test");
  git(primary, "config", "commit.gpgsign", "false");
  mkdirSync(join(primary, "factory", "retros"), { recursive: true });
  writeFileSync(join(primary, "factory", "retros", "older.md"), "# Older report\n");
  writeFileSync(join(primary, ".gitignore"), ".local-fixture\n");
  git(primary, "add", "factory", ".gitignore");
  git(primary, "commit", "-m", "Base");
  git(dir, "init", "--bare", "origin");
  git(primary, "remote", "add", "origin", join(dir, "origin"));
  git(primary, "push", "origin", "main");
  const a = ensureWorkspace(primary, "feat/6a", join(dir, "worktrees"));
  const b = ensureWorkspace(primary, "feat/6b", join(dir, "worktrees"));
  const url = "https://github.com/example/groundly/pull/42";
  const revision = git(a.root, "rev-parse", "HEAD");
  const run: Run = {
    plan: "docs/superpowers/plans/6a.md", branch: a.branch, base: revision, start: revision, head: revision,
    planBlob: revision, rounds: { ci: { heads: [], limit: 3 }, review: { heads: [], limit: 2 } },
    notes: [], ci: null, review: null, done: true, pr: { number: 42, url },
    sessions: [{ session: "test-session", root: a.root }],
  };
  save(a.root, run);
  remember(a.root, ["ready"], {});
  function reply(state: string) {
    const data = JSON.stringify({ number: 42, url, state, isDraft: false, baseRefName: "main", headRefOid: revision });
    writeFileSync(join(dir, "gh"), `#!${process.execPath}\nconsole.log(${JSON.stringify(data)});\n`, { mode: 0o755 });
  }
  process.env.PATH = `${dir}:${oldPath}`;
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  const acquireRetro = () => JSON.parse(execFileSync(process.execPath, [cli, "claim", "acquire", "retro", "retro-session"],
    { cwd: a.root, env: { ...process.env, GROUNDLY_FACTORY_CLAIM: "" }, encoding: "utf8", stdio: "pipe" }));
  const delivery = acquireClaim(a.root, "deliver", "delivery-session");
  reply("OPEN");
  assert.throws(() => resolveRetrospective(a.root), /finished and merged/);
  assert.throws(acquireRetro, new RegExp(`${delivery.owner} is running deliver`));
  reply("MERGED");
  const retro = acquireRetro();
  assert.equal(retro.activity, "retro");
  assert.throws(() => withClaim(a.root, delivery.token, () => assert.fail()), /retro-session/);
  assert.throws(acquireRetro, /is running retro/);
  releaseClaim(a.root, retro.token);
  assert.equal(resolveRetrospective(a.root).kind, "live");
  const second = { number: 43, url: "https://github.com/example/groundly/pull/43", state: "MERGED", baseRefName: "main", headRefOid: revision };
  const first = { ...second, number: 42, url };
  save(a.root, { ...run, pr: undefined });
  writeFileSync(join(dir, "gh"), `#!${process.execPath}\nconsole.log(JSON.stringify(process.argv[3] === "list" ? ${JSON.stringify([first, second])} : ${JSON.stringify(first)}));\n`, { mode: 0o755 });
  assert.throws(() => resolveRetrospective(a.root), /Several deliveries match/);
  const selected = resolveRetrospective(a.root, url);
  assert.equal(selected.kind, "live");
  assert.equal(selected.kind === "live" && selected.pr.number, 42);
  assert.throws(() => removePhaseWorkspace(primary, "6a"), /Archive/);
  git(a.root, "switch", "-c", "retrospective-6a", "origin/main");
  assert.throws(() => archiveRetrospective(a.root, "factory/retros/older.md", url), /new report/);
  const link = "factory/retros/symlink.md";
  symlinkSync("older.md", join(a.root, link));
  git(a.root, "add", link);
  git(a.root, "commit", "-m", "Symlink report");
  assert.throws(() => archiveRetrospective(a.root, link, url), /regular Markdown file/);
  const report = "factory/retros/6a.md";
  mkdirSync(dirname(join(a.root, report)), { recursive: true });
  writeFileSync(join(a.root, report), "# Report\n");
  git(a.root, "add", report);
  git(a.root, "commit", "-m", "Retrospective");
  const archived = archiveRetrospective(a.root, report, url);
  assert.deepEqual(archiveRetrospective(a.root, report, url), archived);
  assert.deepEqual(resolveRetrospective(a.root), { kind: "archive", archive: archived });
  writeFileSync(join(a.root, ".local-fixture"), "ignored data");
  assert.throws(() => removePhaseWorkspace(primary, "6a"), /contains ignored files/);
  assert.equal(existsSync(join(a.root, ".local-fixture")), true);
  rmSync(join(a.root, ".local-fixture"));
  writeFileSync(join(a.root, "draft.md"), "unsaved");
  assert.throws(() => removePhaseWorkspace(primary, "6a"), /uncommitted/);
  rmSync(join(a.root, "draft.md"));
  removePhaseWorkspace(primary, "6a");
  assert.equal(existsSync(a.root), false);
  assert.equal(existsSync(b.root), true);
  assert.throws(() => ensureWorkspace(primary, "feat/6a", join(dir, "worktrees")), /is complete/);
  assert.deepEqual(resolveRetrospective(primary, url), { kind: "archive", archive: archived });
  assert.equal(git(primary, "show", `${archived.report.commit}:${report}`), "# Report");
});

test("a delivery whose PR was merged before ready still resolves, takes over the claim and archives", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "factory-retro-early-"));
  const oldPath = process.env.PATH;
  t.after(() => { process.env.PATH = oldPath; rmSync(dir, { force: true, recursive: true }); });
  const primary = join(dir, "primary");
  mkdirSync(primary);
  git(primary, "init", "-b", "main");
  git(primary, "config", "user.email", "test@example.invalid");
  git(primary, "config", "user.name", "Factory test");
  git(primary, "config", "commit.gpgsign", "false");
  writeFileSync(join(primary, "README.md"), "# Groundly\n");
  git(primary, "add", "README.md");
  git(primary, "commit", "-m", "Base");
  git(dir, "init", "--bare", "origin");
  git(primary, "remote", "add", "origin", join(dir, "origin"));
  git(primary, "push", "origin", "main");
  const ws = ensureWorkspace(primary, "feat/7", join(dir, "worktrees"));
  const url = "https://github.com/example/groundly/pull/69";
  const revision = git(ws.root, "rev-parse", "HEAD");
  const run: Run = {
    plan: "docs/superpowers/plans/7.md", branch: ws.branch, base: revision, start: revision, head: revision,
    planBlob: revision, rounds: { ci: { heads: [], limit: 3 }, review: { heads: [], limit: 3 } },
    notes: [], ci: null, review: null, done: false, pr: { number: 69, url },
    // Older records name their host.
    sessions: [{ host: "codex", session: "test-session", root: ws.root } as SessionLocator],
  };
  save(ws.root, run);
  remember(ws.root, ["fix"], {});
  const data = JSON.stringify({ number: 69, url, state: "MERGED", isDraft: false, baseRefName: "main", headRefOid: revision });
  writeFileSync(join(dir, "gh"), `#!${process.execPath}\nconsole.log(${JSON.stringify(data)});\n`, { mode: 0o755 });
  process.env.PATH = `${dir}:${oldPath}`;
  const cli = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
  acquireClaim(ws.root, "deliver", "delivery-session");
  const resolved = resolveRetrospective(primary, "69");
  assert.equal(resolved.kind, "live");
  assert.equal(resolved.kind === "live" && resolved.mergedBeforeReady, true);
  const retro = JSON.parse(execFileSync(process.execPath, [cli, "claim", "acquire", "retro", "retro-session"],
    { cwd: ws.root, env: { ...process.env, GROUNDLY_FACTORY_CLAIM: "" }, encoding: "utf8", stdio: "pipe" }));
  assert.equal(retro.activity, "retro");
  releaseClaim(ws.root, retro.token);
  git(ws.root, "switch", "-c", "retro/phase-7", "origin/main");
  const report = "factory/retros/7.md";
  mkdirSync(dirname(join(ws.root, report)), { recursive: true });
  writeFileSync(join(ws.root, report), "# Phase 7\n");
  git(ws.root, "add", report);
  git(ws.root, "commit", "-m", "Retrospective");
  const archived = archiveRetrospective(ws.root, report, url);
  assert.equal(archived.mergedBeforeReady, true);
  assert.deepEqual(resolveRetrospective(primary, url), { kind: "archive", archive: archived });
});

test("a ready run whose PR is merged resolves as finished", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "factory-retro-ready-"));
  const oldPath = process.env.PATH;
  t.after(() => { process.env.PATH = oldPath; rmSync(dir, { force: true, recursive: true }); });
  const primary = join(dir, "primary");
  mkdirSync(primary);
  git(primary, "init", "-b", "main");
  git(primary, "config", "user.email", "test@example.invalid");
  git(primary, "config", "user.name", "Factory test");
  git(primary, "config", "commit.gpgsign", "false");
  writeFileSync(join(primary, "README.md"), "# Groundly\n");
  git(primary, "add", "README.md");
  git(primary, "commit", "-m", "Base");
  git(dir, "init", "--bare", "origin");
  git(primary, "remote", "add", "origin", join(dir, "origin"));
  git(primary, "push", "origin", "main");
  const ws = ensureWorkspace(primary, "feat/7", join(dir, "worktrees"));
  const url = "https://github.com/example/groundly/pull/69";
  const revision = git(ws.root, "rev-parse", "HEAD");
  const run: Run = {
    plan: "docs/superpowers/plans/7.md", branch: ws.branch, base: revision, start: revision, head: revision,
    planBlob: revision, rounds: { ci: { heads: [], limit: 3 }, review: { heads: [], limit: 3 } },
    notes: [], ci: null, review: null, done: false, pr: { number: 69, url },
    landing: { reviewed: revision, laps: 0, fixed: [] },
  };
  save(ws.root, run);
  const data = JSON.stringify({ number: 69, url, state: "MERGED", isDraft: false, baseRefName: "main", headRefOid: revision });
  writeFileSync(join(dir, "gh"), `#!${process.execPath}\nconsole.log(${JSON.stringify(data)});\n`, { mode: 0o755 });
  process.env.PATH = `${dir}:${oldPath}`;
  const source = resolveRetrospective(ws.root);
  assert.equal(source.kind, "live");
  assert.equal(source.kind === "live" && source.mergedBeforeReady, false);
});
