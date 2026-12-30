#!/usr/bin/env bun
import { readFileSync } from "node:fs";

interface HookContext {
  root: string;
  branch: string;
  head: string;
  ours?: string;
  target?: string;
  base?: string;
  resolving?: boolean;
}

interface HookResult {
  ok: boolean;
  warnings?: string[];
  conflicts?: string[];
  reason?: string;
}

const SCHEMA_PATTERN = "^SCHEMA_VERSION = [0-9]+$";
const LINE_PATTERN = /^(.+):SCHEMA_VERSION = ([0-9]+)$/;

function emit(result: HookResult, code: number): void {
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exitCode = code;
}

function readVersions(root: string, rev: string): Map<string, number> {
  const result = Bun.spawnSync(
    [
      "git",
      "-c",
      "grep.lineNumber=false",
      "-c",
      "grep.column=false",
      "grep",
      "--no-color",
      "--full-name",
      "-E",
      SCHEMA_PATTERN,
      rev,
      "--",
      "*.py",
    ],
    { cwd: root, stdout: "pipe", stderr: "pipe" },
  );
  if (result.exitCode === 1) {
    return new Map();
  }
  if (result.exitCode !== 0) {
    throw new Error(
      (
        result.stderr.toString("utf8") ||
        result.stdout.toString("utf8") ||
        "git grep failed"
      ).trim(),
    );
  }

  const prefix = `${rev}:`;
  const versions = new Map<string, number>();
  for (const rawLine of result.stdout.toString("utf8").split(/\r?\n/)) {
    if (!rawLine) {
      continue;
    }
    const stripped = rawLine.startsWith(prefix) ? rawLine.slice(prefix.length) : rawLine;
    const match = LINE_PATTERN.exec(stripped);
    if (!match) {
      continue;
    }
    const filePath = match[1]!;
    const version = Number(match[2]!);
    const previous = versions.get(filePath);
    if (previous === undefined || version > previous) {
      versions.set(filePath, version);
    }
  }
  return versions;
}

function mergeBase(root: string, oursRef: string, target: string): string {
  const result = Bun.spawnSync(["git", "merge-base", oursRef, target], {
    cwd: root,
    stdout: "pipe",
    stderr: "pipe",
  });
  if (result.exitCode !== 0) {
    throw new Error(
      (
        result.stderr.toString("utf8") ||
        result.stdout.toString("utf8") ||
        "git merge-base failed"
      ).trim(),
    );
  }
  return result.stdout.toString("utf8").trim();
}

function main(): void {
  const raw = readFileSync(0, "utf8");
  const context = JSON.parse(raw) as HookContext;
  if (!context.target) {
    emit({ ok: true }, 0);
    return;
  }

  const oursRef = context.ours ?? context.head;
  const baseSha = mergeBase(context.root, oursRef, context.target);
  const baseVersions = readVersions(context.root, baseSha);
  const oursVersions = readVersions(context.root, oursRef);
  const targetVersions = readVersions(context.root, context.target);

  const files = new Set([...oursVersions.keys(), ...targetVersions.keys()]);
  const clashes: string[] = [];
  for (const file of files) {
    const baseVer = baseVersions.get(file);
    const oursVer = oursVersions.get(file);
    const targetVer = targetVersions.get(file);
    if (
      oursVer !== undefined &&
      targetVer !== undefined &&
      oursVer !== baseVer &&
      targetVer !== baseVer
    ) {
      clashes.push(file);
    }
  }
  clashes.sort();

  if (clashes.length === 0) {
    emit({ ok: true }, 0);
    return;
  }

  if (context.resolving === true) {
    const headVersions = readVersions(context.root, context.head);
    const unrenumbered = clashes.filter((file) => {
      const headVer = headVersions.get(file);
      const targetVer = targetVersions.get(file);
      return headVer === undefined || targetVer === undefined || headVer <= targetVer;
    });
    if (unrenumbered.length === 0) {
      emit({ ok: true }, 0);
      return;
    }
    emit(
      {
        ok: false,
        conflicts: unrenumbered,
        reason: `Merge did not renumber SCHEMA_VERSION above target in: ${unrenumbered.join(", ")}.`,
      },
      1,
    );
    return;
  }

  emit(
    {
      ok: false,
      conflicts: clashes,
      reason: `Both sides changed SCHEMA_VERSION in: ${clashes.join(", ")}.`,
    },
    1,
  );
}

try {
  main();
} catch (error) {
  const reason = error instanceof Error ? error.message : String(error);
  emit({ ok: false, reason }, 1);
}
