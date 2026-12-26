import { appendFileSync, existsSync, lstatSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { bindWorkspacePlan, phaseWorkspace, stateDirectory, workspaceRoots } from "./workspace.ts";
import { basename, dirname, join } from "node:path";

import { branch, fetchMain, git, head, isAncestor, isClean, ownMerge, requireCondition } from "./git.ts";
import { findPr, type CiOutcome, type PullRequest } from "./github.ts";
import { parsePlan, type Plan } from "./plan.ts";
import { requireRenumbered, schemaClashes } from "./schema.ts";

export interface CiRecord {
  head: string;
  result: "passed" | "failed";
  runId: number;
  attempt: number;
}

// What never waits. A blocker that breaks none of these can go into an issue.
export const BREAKS = ["main path", "study data", "citations", "privacy", "security"];

export interface Finding {
  severity: "blocker" | "advice";
  role: string;
  where: string;
  problem: string;
  // Paul's reason for accepting a blocker.
  waived?: string;
  // Words from BREAKS, or only "none".
  breaks?: string[];
  // The issue a blocker that breaks nothing was moved to.
  deferred?: string;
}

export interface Review {
  // Empty when a full review is due and only the findings still count.
  head: string;
  mergeBase: string;
  coverage: { role: string; head: string; status: string; evidence: string }[];
  findings: Finding[];
}

export type RoundKind = "ci" | "review";

// What happens to a PR after it is marked ready, until it is merged.
export interface Landing {
  // The newest head whose agent-written lines have all been reviewed. A clean merge of main keeps it current.
  reviewed: string;
  // Merges of main accepted so far.
  laps: number;
  // Fixes accepted since the last merge of main.
  fixed: ("ci" | "review")[];
  // Why Paul merges this PR. A held run never merges itself.
  hold?: string;
  // The conflict a merge-resolver is working on.
  resolving?: { target: string; conflicts: string[] };
}

// `head` is the last commit the script accepted. `planBlob` is the approved plan.
export interface SessionLocator {
  session: string;
  root: string;
}

export interface Run {
  sessions?: SessionLocator[];
  pr?: { url: string; number: number };
  plan: string;
  branch: string;
  base: string;
  start: string;
  head: string;
  planBlob: string;
  rounds: Record<RoundKind, { heads: string[]; limit: number }>;
  notes: string[];
  ci: CiRecord | null;
  review: Review | null;
  done: boolean;
  // Nothing shows that a person typed the command, as in a project thread. Paul merges.
  untyped?: boolean;
  readyPending?: boolean;
  landing?: Landing;
  // The conflict with main a merge-resolver is working on before landing.
  update?: { target: string; conflicts: string[] };
  // The merges before landing whose conflict an agent resolved. With any, Paul merges.
  resolved?: string[];
}

export type Next =
  | { step: "task" | "check-task"; task: number; title: string }
  // `blockers` are what a review of the same commit left open.
  | { step: "fix-ci"; runId: number; attempt: number; blockers?: Finding[] }
  | { step: "fix-review"; blockers: Finding[] }
  | { step: "ask"; reason: string }
  | { step: "resolve"; target: string; conflicts: string[] }
  | { step: "held"; reason: string; blockers: Finding[] }
  // `since` is the commit the last review covered.
  | { step: "review"; since?: string }
  | { step: "check-fix" | "update" | "publish" | "ci" | "ready" | "land" | "done" };

export interface Status {
  plan: string;
  branch: string;
  head: string;
  dirty: boolean;
  next: Next;
  rounds: Run["rounds"];
  notes: string[];
  pr: PullRequest | null;
  landing?: Landing;
  resolved?: string[];
  deferred?: Finding[];
}

// Files that control a run. A run must not rewrite its own rules.
const DELIVERY_FILES = [".claude", ":(exclude).claude/rules", ".mcp.json", "factory"];
const RULE_FILES = ["AGENTS.md", "CLAUDE.md", ".claude/rules", ".github"];

const recordPath = (root: string) =>
  join(stateDirectory(root), "run.json");

export function load(root: string): Run | null {
  try {
    return JSON.parse(readFileSync(recordPath(root), "utf8"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}

export function save(root: string, run: Run): Run {
  const path = recordPath(root);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path + ".tmp", JSON.stringify(run, null, 2) + "\n", { flush: true });
  renameSync(path + ".tmp", path);
  return run;
}

// Adds a command to its run's history, which later runs never overwrite.
// `outcome` is what `ci` returned without recording it.
export function remember(root: string, command: string[], { refused, outcome }: { refused?: string; outcome?: CiOutcome }): void {
  const run = load(root);
  if (!run) return;
  const [name = ""] = command;
  const result = outcome ? { outcome } : !refused && (name === "ci" || name === "review") ? { [name]: run[name] } : {};
  const entry = { at: new Date().toISOString(), head: run.head, command, refused, ...result };
  appendFileSync(join(dirname(recordPath(root)), `${basename(run.plan, ".md")}.jsonl`), JSON.stringify(entry) + "\n");
}

const planAt = (root: string, revision: string, path: string) => parsePlan(git(root, "show", `${revision}:${path}`));
export const approvedPlan = (root: string, run: Run) => parsePlan(git(root, "cat-file", "blob", run.planBlob));

// The paths on the plan header's "**Rule files changed:**" line. Mentioning a
// rule file anywhere else doesn't permit changing it.
function declaredRuleFiles(planBody: string): string[] {
  const [header = ""] = planBody.split(/^### Task /m);
  const line = header.match(/^\*\*Rule files changed:\*\*(.*)$/m)?.[1] ?? "";
  return [...line.matchAll(/`([^`]+)`/g)].map(([, path = ""]) => path);
}

export function checkFiles(root: string, base: string, planBody: string): void {
  const changed = (paths: string[]) =>
    git(root, "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--", ...paths)
      .split("\0").filter(Boolean);
  const [delivery] = changed(DELIVERY_FILES);
  requireCondition(!delivery, `The branch changes a delivery file: ${delivery}`);
  const declared = declaredRuleFiles(planBody);
  const rule = changed(RULE_FILES).find((path) => !declared.includes(path));
  requireCondition(!rule, `The branch changes a rule file the plan doesn't declare: ${rule}`);
}

function checkPlan({ tasks, stray }: Plan): void {
  requireCondition(tasks.length && !stray && tasks.every((task) => task.marks.length),
    "Every box must sit under a numbered task, and every task needs a box");
  const twice = tasks.find((task, i) => tasks.findIndex((other) => other.number === task.number) !== i);
  requireCondition(!twice, `Task ${twice?.number} appears twice`);
}

function checkPlanPath(path: string): void {
  requireCondition(/^docs\/superpowers\/plans\/[\w.-]+\.md$/.test(path), `Invalid plan path: ${path}`);
}

// Checks a plan in the checkout, before it is committed or approved.
export function draftPlan(root: string, path: string): { number: number; title: string; boxes: number }[] {
  checkPlanPath(path);
  requireCondition(existsSync(join(root, path)), `There is no plan at ${path}`);
  const plan = parsePlan(readFileSync(join(root, path), "utf8"));
  checkPlan(plan);
  const started = plan.tasks.find((task) => task.marks.includes(true));
  requireCondition(!started, `Task ${started?.number} has boxes already ticked`);
  return plan.tasks.map(({ number, title, marks }) => ({ number, title, boxes: marks.length }));
}

function readCommittedPlan(root: string, path: string): Plan {
  try {
    return planAt(root, "HEAD", path);
  } catch {
    throw new Error(`The plan isn't committed on this branch: ${path}`);
  }
}

// The commit of main that HEAD merges onto the run's head, or null. `update` accepts or refuses it.
export function mergedMain(root: string, run: Run): string | null {
  const [ours, theirs, ...more] = git(root, "rev-list", "--parents", "-1", "HEAD").split(" ").slice(1);
  return ours === run.head && theirs && !more.length && isAncestor(root, theirs, "origin/main") ? theirs : null;
}

// Why Paul has to accept the committed work before the run continues, or null.
function needsAcceptance(root: string, run: Run): string | null {
  if (planAt(root, "HEAD", run.plan).body !== approvedPlan(root, run).body) {
    return "The plan changed since it was approved:\n" +
      git(root, "diff", run.planBlob, `HEAD:${run.plan}`);
  }
  // During landing, `land` checks every merge itself. Before it, `update` checks a merge of main.
  if (!run.landing && git(root, "rev-list", "--merges", `${run.head}..HEAD`) && !mergedMain(root, run)) {
    return "The branch has a merge commit this run hasn't accepted";
  }
  return null;
}

export function validateWorkspacePlan(root: string, path: string): void {
  checkPlanPath(path);
  const local = phaseWorkspace(root);
  if (local) requireCondition(branch(root) === local.branch, `The phase's delivery branch is ${local.branch}`);
  if (local?.plan === path || (local && !local.plan && load(root)?.plan === path)) {
    readCommittedPlan(root, path);
    return;
  }
  const owners = workspaceRoots(root).filter((other) => {
    if (other === root || !existsSync(other)) return false;
    const candidate = phaseWorkspace(other);
    if (!candidate || branch(other) !== candidate.branch) return false;
    if (candidate.plan) return candidate.plan === path;
    if (load(other)?.plan === path) return true;
    if (!existsSync(join(other, path))) return false;
    const base = git(other, "merge-base", "origin/main", "HEAD");
    return Boolean(git(other, "diff", "--diff-filter=A", "--name-only", base, "HEAD", "--", path));
  });
  if (owners.length) {
    throw new Error(`Open this plan in its phase workspace: ${owners.join(", ")}`);
  }
  if (local) {
    requireCondition(local.plan === path || (!local.plan && load(root)?.plan === path),
      `This workspace is registered for ${local.plan ?? "no plan yet"}. Finish the /phase handoff here first.`);
  }
  readCommittedPlan(root, path);
}

// `checked` is the commit the last plan-checker read. A plan, spec or rule edited since then is unchecked.
export function registerPhasePlan(root: string, path: string, checked: string): void {
  checkPlanPath(path);
  const workspace = phaseWorkspace(root);
  requireCondition(workspace, "Open a registered phase workspace");
  const current = load(root);
  requireCondition(!current || current.plan === path, "The delivery already belongs to another plan");
  const plan = readCommittedPlan(root, path);
  checkPlan(plan);
  const base = git(root, "merge-base", "origin/main", "HEAD");
  requireCondition(current?.plan === path || Boolean(git(root, "diff", "--diff-filter=AM", "--name-only", base, "HEAD", "--", path)),
    "The plan must be added or edited on this phase branch");
  const [edited] = git(root, "diff", "--name-only", "--no-renames", "-z", checked, "HEAD", "--",
    path, "docs/superpowers/specs", ".claude/rules").split("\0").filter(Boolean);
  requireCondition(!edited, `${edited} changed after the plan check at ${checked}. Run a plan-checker on the current commit first.`);
  bindWorkspacePlan(root, path);
}

export function recordSession(root: string, run: Run, session: string): void {
  requireCondition(session.trim(), "A delivery session is required");
  const sessions = run.sessions ?? [];
  if (!sessions.some((entry) => entry.session === session && entry.root === root)) {
    save(root, { ...run, sessions: [...sessions, { session, root }] });
  }
}

// True when all that changed since a commit is the plan's line of declared rule files.
function onlyDeclaresRules(root: string, since: string, planPath: string): boolean {
  if (git(root, "rev-list", "--merges", `${since}..HEAD`)) return false;
  if (git(root, "diff", "--name-only", "--no-renames", since, "HEAD") !== planPath) return false;
  const rest = (revision: string) => git(root, "show", `${revision}:${planPath}`).split("\n")
    .filter((line) => line.trim() && !line.startsWith("**Rule files changed:**")).join("\n");
  return rest(since) === rest("HEAD");
}

// This branch's merges since a commit that someone had to settle: Git's own merge would differ, or
// would have kept two versions of one database under the same number.
function resolvedMerges(root: string, from: string): string[] {
  return git(root, "rev-list", "--merges", `${from}..HEAD`, "^origin/main").split("\n").filter(Boolean)
    .filter((merge) => ownMerge(root, `${merge}^1`, `${merge}^2`) !== git(root, "rev-parse", `${merge}^{tree}`)
      || schemaClashes(root, `${merge}^1`, `${merge}^2`).length > 0);
}

export function start(root: string, planPath: string, { accept = false, typed = true } = {}): Run {
  const current = load(root);
  const workBranch = branch(root);
  if (current?.done && current.plan === planPath && current.branch === workBranch) {
    requireCondition(planAt(root, "HEAD", planPath).body === approvedPlan(root, current).body,
      "The completed delivery's approved plan has changed");
    return current;
  }
  if (current && !current.done) {
    requireCondition(current.plan === planPath && current.branch === workBranch,
      `A run is unfinished for ${current.plan} on branch ${current.branch}`);
    if (!accept) {
      const reason = needsAcceptance(root, current);
      if (reason) throw new Error(reason);
      // The old base would blame the branch for main's files. The merge is checked against the new one.
      if (!mergedMain(root, current)) checkFiles(root, current.base, approvedPlan(root, current).body);
      return current;
    }
  }

  requireCondition(workBranch && workBranch !== "main", "Switch to the plan's work branch first");
  checkPlanPath(planPath);
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  const plan = readCommittedPlan(root, planPath);
  requireCondition(lstatSync(join(root, planPath)).isFile(), `Invalid plan path: ${planPath} is a symlink`);
  checkPlan(plan);
  fetchMain(root);
  const planBlob = git(root, "rev-parse", `HEAD:${planPath}`);

  if (current && !current.done) {
    const base = git(root, "merge-base", "origin/main", "HEAD");
    checkFiles(root, base, plan.body);
    if (base !== current.base) requireRenumbered(root, current.head, base);
    // What Paul accepted changes more than a fix does, so the next review reads the whole PR.
    // Declaring a rule file changes nothing a reviewer has read.
    // The findings stay, because a waiver must still hold the PR.
    const review = current.landing || onlyDeclaresRules(root, current.head, planPath) ? current.review : current.review && { ...current.review, head: "" };
    const { update, landing: before, ...rest } = current;
    const settled = resolvedMerges(root, current.head);
    const landing = before && settled.length
      ? { ...before, resolving: undefined, hold: before.hold ?? "conflict resolved by an agent" } : before;
    return save(root, { ...rest, base, planBlob, head: head(root), review, ...(landing ? { landing } : {}),
      ...(settled.length ? { resolved: [...current.resolved ?? [], ...settled] } : {}) });
  }

  requireCondition(plan.tasks.some((task) => task.marks.includes(false)), "The plan has nothing left to do");
  const base = git(root, "rev-parse", "origin/main");
  requireCondition(isAncestor(root, base, "HEAD"), "The branch doesn't contain the current origin/main");
  const resolved = accept ? [] : resolvedMerges(root, base);
  requireCondition(!resolved.length, `Someone resolved a conflict with main before this run. Paul reads it first: ${
    resolved.map((merge) => `git show --remerge-diff ${merge}`).join(", ")}`);
  checkFiles(root, base, plan.body);
  return save(root, {
    plan: planPath,
    branch: workBranch,
    base,
    start: head(root),
    head: head(root),
    planBlob,
    rounds: { ci: { heads: [], limit: 3 }, review: { heads: [], limit: 2 } },
    notes: [],
    ci: null,
    review: null,
    done: false,
    ...(typed ? {} : { untyped: true }),
  });
}

export function loadActive(root: string): Run {
  const run = load(root);
  requireCondition(run && !run.done, "No delivery run is in progress");
  requireCondition(branch(root) === run.branch, `The run belongs to branch ${run.branch}`);
  return run;
}

const DIFFERS = /\bDiffers from the spec:/;
const DECIDED = /^Decided (\d+):/;

// Numbers of the notes, from 1, that name a difference from the spec Paul hasn't decided on.
export function openDifferences(run: Run): number[] {
  const decided = run.notes.map((text) => Number(DECIDED.exec(text)?.[1]));
  return run.notes.flatMap((text, i) => DIFFERS.test(text) && !DECIDED.test(text) && !decided.includes(i + 1) ? [i + 1] : []);
}

// The first task that isn't finished at the last accepted commit.
export function pendingTask(root: string, run: Run): { number: number; title: string } | null {
  const task = planAt(root, run.head, run.plan).tasks.find(({ marks }) => marks.includes(false));
  return task ? { number: task.number, title: task.title } : null;
}

// Moves the run to HEAD once every commit since the last accepted one is proven
// to belong to it. `number` is the finished task, or null for a fix.
function acceptCommits(root: string, run: Run, number: number | null): Run {
  requireCondition(isClean(root), "The checkout has uncommitted changes");
  requireCondition(isAncestor(root, run.head, "HEAD"), "The branch history was rewritten during the run");
  requireCondition(head(root) !== run.head, "There are no new commits");
  requireCondition(!git(root, "rev-list", "--merges", `${run.head}..HEAD`), "The new commits include a merge");
  const before = planAt(root, run.head, run.plan);
  const after = planAt(root, "HEAD", run.plan);
  requireCondition(after.body === approvedPlan(root, run).body, "The plan changed since it was approved");
  checkFiles(root, run.base, after.body);
  after.tasks.forEach((task, i) => {
    if (task.number === number) {
      requireCondition(task.marks.every(Boolean), `Task ${number} has unticked boxes`);
    } else {
      requireCondition(task.marks.every((mark, j) => mark === before.tasks[i]?.marks[j]),
        `The commits changed other boxes, in Task ${task.number}`);
    }
  });
  return save(root, { ...run, head: head(root) });
}

export function task(root: string, number: number): Run {
  const run = loadActive(root);
  const next = pendingTask(root, run);
  requireCondition(next, "Every task is already finished");
  requireCondition(next.number === number, `Task ${next.number} is next`);
  return acceptCommits(root, run, number);
}

export function fix(root: string): Run {
  const run = loadActive(root);
  const next = pendingTask(root, run);
  requireCondition(!next, `Task ${next?.number} is next`);
  const accepted = acceptCommits(root, run, null);
  const { landing } = run;
  if (!landing) return accepted;
  // No reviewer has read a fix made after the review, so Paul merges.
  const kind = run.ci?.head === run.head && run.ci.result === "failed" ? "ci" : "review";
  return save(root, {
    ...accepted,
    landing: { ...landing, hold: landing.hold ?? "fixed after merging main", fixed: [...landing.fixed, kind] },
  });
}

export function note(root: string, text: string): Run {
  requireCondition(text.trim(), "The note is empty");
  requireCondition(!text.trim().startsWith("--"), `A note can't be an option: ${text.trim()} starts with --`);
  const run = loadActive(root);
  const decided = DECIDED.exec(text.trim())?.[1];
  requireCondition(!decided || openDifferences(run).includes(Number(decided)), `Note ${decided} has no open difference from the spec`);
  requireCondition(!/^Decided \d+:\s*deferred\b/i.test(text.trim()) || /\bBreaks: none\.?$/.test(run.notes[Number(decided) - 1] ?? ""),
    `Note ${decided} doesn't end with "Breaks: none", so Paul decides it`);
  return save(root, { ...run, notes: [...run.notes, text.trim()] });
}

export function round(root: string, kind: RoundKind, { extra = false } = {}): Run {
  requireCondition(["ci", "review"].includes(kind), "A round is ci or review");
  const run = loadActive(root);
  const { heads, limit } = run.rounds[kind];
  if (heads.includes(head(root))) return run;
  const allowed = limit + (extra ? 1 : 0);
  requireCondition(heads.length < allowed, `No ${kind} rounds left (${limit} used)`);
  const rounds = { ...run.rounds, [kind]: { heads: [...heads, head(root)], limit: allowed } };
  return save(root, { ...run, rounds });
}

export const openBlockers = (review: Review) =>
  review.findings.filter((finding) => finding.severity === "blocker" && !finding.waived && !finding.deferred);

// The open blockers of a review of the run's current commit.
export const knownBlockers = (run: Run): Finding[] =>
  run.review?.head === run.head ? openBlockers(run.review) : [];

function nextAfterTasks(root: string, run: Run, pr: PullRequest | null, revision: string): Next {
  if (!pr && run.pr) return { step: "ask", reason: `The delivery's PR could not be found: ${run.pr.url}` };
  // `land` closes the record of a PR that was merged after it was ready.
  if (pr?.state === "MERGED" && run.landing) return { step: "land" };
  if (pr && pr.state !== "OPEN") return { step: "ask", reason: `PR ${pr.url} was ${pr.state.toLowerCase()} during the run` };
  if (pr && pr.baseRefName !== "main") return { step: "ask", reason: `PR ${pr.url} doesn't target main` };
  if (pr && !run.pr && !isAncestor(root, run.start, pr.headRefOid)) {
    return { step: "ask", reason: `The open PR does not contain this delivery's starting commit: ${pr.url}` };
  }
  const { landing } = run;
  if (landing?.resolving) return { step: "resolve", ...landing.resolving };
  if (pr?.headRefOid !== revision) return { step: "publish" };
  const open = openDifferences(run);
  const undecided: Next | null = open.length ? { step: "ask", reason: "Paul hasn't decided on these differences from the spec:\n" +
    open.map((number) => `${number}: ${run.notes[number - 1]}`).join("\n") } : null;
  // Before landing, CI runs during the question.
  if (undecided && !landing) return undecided;
  if (run.ci?.head !== revision) return { step: "ci" };
  if (run.ci.result === "failed") {
    if (landing?.fixed.includes("ci")) return { step: "ask", reason: "CI failed again after a fix made while landing" };
    const blockers = landing ? [] : knownBlockers(run);
    return { step: "fix-ci", runId: run.ci.runId, attempt: run.ci.attempt, ...(blockers.length ? { blockers } : {}) };
  }
  if (undecided) return undecided;
  if (landing) {
    if (!landing.hold) {
      if (run.untyped && landing.reviewed === revision) return { step: "held", reason: "nobody typed the command that started this delivery", blockers: [] };
      return landing.reviewed === revision ? { step: "land" }
        : { step: "ask", reason: "The branch has changes no reviewer has read" };
    }
    if (landing.reviewed !== revision) return { step: "review" };
    const blockers = run.review ? openBlockers(run.review) : [];
    if (blockers.length && !landing.fixed.includes("review")) return { step: "fix-review", blockers };
    return { step: "held", reason: landing.hold, blockers };
  }
  if (run.review?.head !== revision) return { step: "review", ...(run.review?.head ? { since: run.review.head } : {}) };
  const blockers = openBlockers(run.review);
  return blockers.length ? { step: "fix-review", blockers } : { step: "ready" };
}

export function status(root: string): Status | null {
  const run = load(root);
  if (!run) return null;
  const deferred = run.review?.findings.filter((finding) => finding.deferred) ?? [];
  const report = (next: Next, pr: PullRequest | null = null): Status => ({
    plan: run.plan, branch: run.branch, head: run.head, dirty: !isClean(root), next,
    rounds: run.rounds, notes: run.notes, pr, ...(run.landing ? { landing: run.landing } : {}), ...(run.resolved ? { resolved: run.resolved } : {}),
    ...(deferred.length ? { deferred } : {}),
  });
  if (run.done) return report({ step: "done" }, run.pr ? findPr(root, run) : null);
  loadActive(root);
  const reason = needsAcceptance(root, run);
  if (reason) return report({ step: "ask", reason });
  if (!run.landing && mergedMain(root, run)) return report({ step: "update" });
  const pending = pendingTask(root, run);
  const revision = head(root);
  if (!run.landing && run.update && revision === run.head) return report({ step: "resolve", ...run.update });
  if (revision !== run.head) {
    // A merge during landing is `land`'s to accept or refuse.
    const merge = git(root, "rev-list", "--parents", "-1", "HEAD").split(" ").length === 3;
    if (run.landing && merge) return report({ step: "land" });
    return report(pending ? { step: "check-task", task: pending.number, title: pending.title } : { step: "check-fix" });
  }
  if (pending) return report({ step: "task", task: pending.number, title: pending.title });
  const pr = findPr(root, run);
  return report(nextAfterTasks(root, run, pr, revision), pr);
}
