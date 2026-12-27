import { branch, git, isAncestor, requireCondition } from "./git.ts";
import { BRANCH_KINDS } from "./workspace.ts";

// Every database version the Python code declares at a revision, by file.
function versions(root: string, revision: string): Map<string, number> {
  let found = "";
  try {
    found = git(root, "grep", "--no-color", "-E", "^SCHEMA_VERSION = [0-9]+$", revision, "--", "*.py");
  } catch {
    // Git exits with 1 when nothing matches.
  }
  return new Map([...found.matchAll(/^[^:]+:(.+):SCHEMA_VERSION = (\d+)$/gm)]
    .map(([, path = "", version]) => [path, Number(version)]));
}

// The databases both sides changed since they parted. Git merges two equal version lines without a
// conflict, and an install upgraded by one side would then never get the other side's columns.
export function schemaClashes(root: string, ours: string, theirs: string): string[] {
  const before = versions(root, git(root, "merge-base", ours, theirs));
  const [mine, other] = [versions(root, ours), versions(root, theirs)];
  return [...mine].filter(([path, version]) =>
    version !== before.get(path) && other.has(path) && other.get(path) !== before.get(path)).map(([path]) => path);
}

// A merge that settled a clash has to give this branch's change a version of its own.
export function requireRenumbered(root: string, ours: string, target: string): void {
  const [settled, theirs] = [versions(root, "HEAD"), versions(root, target)];
  const low = schemaClashes(root, ours, target).find((path) => (settled.get(path) ?? Infinity) <= (theirs.get(path) ?? 0));
  requireCondition(!low, `${low} needs a SCHEMA_VERSION above main's, because both sides changed that database`);
}

// Open phase branches, here or on GitHub, that changed a database this branch changed too.
export function openPhaseClashes(root: string): { branch: string; path: string }[] {
  const own = branch(root);
  const patterns = ["v2-phase-*", ...BRANCH_KINDS].flatMap((name) => [`refs/heads/${name}`, `refs/remotes/origin/${name}`]);
  return git(root, "for-each-ref", "--format=%(refname:short)", ...patterns)
    .split("\n").filter((name) => name && name.replace(/^origin\//, "") !== own && !isAncestor(root, name, "origin/main"))
    .flatMap((name) => schemaClashes(root, "HEAD", name).map((path) => ({ branch: name, path })));
}
