import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { acquireClaim, releaseClaim } from "./claim.ts";
import { branch, gh, git, head, isAncestor, isClean, requireCondition } from "./git.ts";
import { branchPrs, type PullRequest } from "./github.ts";
import { load, type Run } from "./run.ts";
import { archiveDirectory, commonGitDir, findWorkspace, phaseWorkspace, stateDirectory, workspaceRoots } from "./workspace.ts";

export interface Archive {
  repository: string;
  phase: string | null;
  pr: { url: string; number: number };
  run: Run;
  history: string;
  report: { path: string; commit: string };
  mergedBeforeReady?: boolean;
}

export type RetroSource =
  | { kind: "live"; root: string; run: Run; pr: PullRequest; historyPath: string; mergedBeforeReady: boolean }
  | { kind: "archive"; archive: Archive }
  | { kind: "pr"; pr: PullRequest };

const historyPath = (root: string, run: Run) => join(stateDirectory(root), `${basename(run.plan, ".md")}.jsonl`);
const pathMatches = (run: Run, selector: string) =>
  run.plan === selector || basename(run.plan) === selector || basename(run.plan, ".md") === selector;

function prIdentity(pr: Pick<PullRequest, "url" | "number">): string {
  const match = /^https:\/\/([^/]+)\/([\w.-]+)\/([\w.-]+)\/pull\/(\d+)$/.exec(pr.url);
  requireCondition(match && Number(match[4]) === pr.number, `Invalid PR identity: ${pr.url}`);
  return match.slice(1, 4).join("/").toLowerCase();
}

function archives(root: string): Archive[] {
  const directory = archiveDirectory(root);
  return existsSync(directory) ? readdirSync(directory).filter((entry) => entry.endsWith(".json"))
    .map((entry) => JSON.parse(readFileSync(join(directory, entry), "utf8")) as Archive) : [];
}

function viewPr(root: string, selector: string): PullRequest {
  return JSON.parse(gh(root, "pr", "view", selector, "--json",
    "number,url,state,isDraft,isCrossRepository,baseRefName,headRefOid,mergeable"));
}

function resolve(root: string, selector: string | undefined, includeArchive: boolean): RetroSource {
  const localRun = selector ? null : load(root);
  const isPr = selector !== undefined && (/^#?\d+$/.test(selector) || /^https:\/\//.test(selector));
  const stored = includeArchive ? archives(root) : [];
  const exactArchive = stored.find((item) => item.pr.url === selector);
  if (exactArchive) return { kind: "archive", archive: exactArchive };
  const selectedPr = isPr ? viewPr(root, (selector ?? "").replace(/^#/, "")) : undefined;
  const results = new Map<string, RetroSource>();
  for (const archive of stored) {
    const matches = selector
      ? (selectedPr ? archive.pr.url === selectedPr.url : pathMatches(archive.run, selector))
      : localRun && archive.run.start === localRun.start && archive.run.plan === localRun.plan
        && archive.run.branch === localRun.branch;
    if (matches) results.set(archive.pr.url, { kind: "archive", archive });
  }
  if (!selector && results.size === 1) return results.values().next().value!;
  for (const checkout of selector ? workspaceRoots(root) : [root]) {
    if (!existsSync(checkout)) continue;
    const run = load(checkout);
    if (!run || (selector && (selectedPr ? run.pr && run.pr.url !== selectedPr.url : !pathMatches(run, selector)))) continue;
    if (run.pr && results.has(run.pr.url)) continue;
    const prs = run.pr ? [selectedPr ?? viewPr(checkout, run.pr.url)] : branchPrs(checkout, run.branch)
      .filter((pr) => pr.state === "MERGED" && pr.baseRefName === "main" && isAncestor(checkout, run.head, pr.headRefOid));
    for (const pr of prs) {
      if (selectedPr && pr.url !== selectedPr.url) continue;
      if (!results.has(pr.url)) results.set(pr.url, { kind: "live", root: checkout, run, pr, historyPath: historyPath(checkout, run), mergedBeforeReady: false });
    }
  }
  requireCondition(results.size < 2, `Several deliveries match: ${[...results.keys()].join(", ")}`);
  const result = results.values().next().value;
  if (result?.kind === "live") {
    const { run, pr } = result;
    const finished = run.done || Boolean(run.landing) || (run.readyPending && run.pr?.url === pr.url && pr.headRefOid === run.head);
    requireCondition(pr.state === "MERGED" && pr.baseRefName === "main", `Delivery for PR ${pr.number} must be finished and merged`);
    result.mergedBeforeReady = !finished;
  }
  if (result) return result;
  if (selectedPr) {
    requireCondition(selectedPr.state === "MERGED", `PR ${selectedPr.number} must be merged`);
    return { kind: "pr", pr: selectedPr };
  }
  throw new Error("No matching finished delivery. Give a plan or merged PR, or open the phase worktree.");
}

export function resolveRetrospective(root: string, selector?: string): RetroSource {
  return resolve(root, selector, true);
}

export function archiveRetrospective(root: string, reportPath: string, selector?: string): Archive {
  requireCondition(/^factory\/retros\/[\w.-]+\.md$/.test(reportPath), "Use a committed retrospective under factory/retros");
  const source = resolve(root, selector, false);
  requireCondition(source.kind === "live" && source.root === root, "Open the original phase worktree to archive its delivery");
  const entry = git(root, "ls-tree", "HEAD", "--", reportPath);
  requireCondition(/^100(?:644|755) blob /.test(entry), "Commit the retrospective as a regular Markdown file");
  const { run, pr } = source;
  const reportBranch = branch(root);
  requireCondition(reportBranch && reportBranch !== "main" && reportBranch !== run.branch, "Commit the retrospective on a separate branch from main");
  const archive: Archive = {
    repository: prIdentity(pr),
    phase: phaseWorkspace(root)?.phase ?? null,
    pr: { url: pr.url, number: pr.number },
    run,
    history: readFileSync(source.historyPath, "utf8"),
    report: { path: reportPath, commit: head(root) },
    ...(source.mergedBeforeReady ? { mergedBeforeReady: true } : {}),
  };
  const dir = archiveDirectory(root);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const path = join(dir, `${encodeURIComponent(archive.repository)}-${pr.number}.json`);
  const contents = JSON.stringify(archive, null, 2) + "\n";
  if (existsSync(path)) {
    const saved: Archive = JSON.parse(readFileSync(path, "utf8"));
    requireCondition(saved.run.start === run.start && saved.report.path === reportPath && saved.report.commit === archive.report.commit, "A different retrospective already uses this archive key");
    return saved;
  }
  const base = git(root, "merge-base", "origin/main", "HEAD");
  requireCondition(git(root, "diff", "--diff-filter=A", "--name-only", base, "HEAD", "--", reportPath) === reportPath,
    "The retrospective must be a new report on this branch");
  const temp = `${path}.${process.pid}.tmp`;
  writeFileSync(temp, contents, { flush: true, mode: 0o600 });
  renameSync(temp, path);
  return archive;
}

export function removePhaseWorkspace(fromRoot: string, phase: string): void {
  const workspace = findWorkspace(fromRoot, phase);
  requireCondition(workspace && workspace.root !== fromRoot, "Run cleanup from another checkout");
  requireCondition(workspace.gitDir !== commonGitDir(fromRoot), "The primary checkout cannot be removed");
  const claim = acquireClaim(workspace.root, "cleanup", `cleanup ${phase}`);
  try {
    const run = load(workspace.root);
    const archive = run && archives(fromRoot).find((item) => item.phase === phase && item.run.start === run.start
      && item.run.plan === run.plan);
    requireCondition(archive, "Archive this phase's retrospective before removal");
    requireCondition(isClean(workspace.root), "The phase worktree has uncommitted changes");
    requireCondition(!git(workspace.root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory"),
      "The phase worktree contains ignored files. Move or remove them explicitly before cleanup.");
    requireCondition(git(fromRoot, "for-each-ref", "--contains", archive.report.commit, "refs/heads", "refs/tags"),
      "Keep a branch or tag that contains the retrospective commit before removal");
    requireCondition(git(fromRoot, "for-each-ref", "--contains", head(workspace.root), "refs/heads", "refs/tags"),
      "The current worktree commit has no surviving branch or tag");
    git(fromRoot, "worktree", "remove", workspace.root);
  } catch (error) {
    releaseClaim(workspace.root, claim.token);
    throw error;
  }
}
