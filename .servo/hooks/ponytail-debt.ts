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

interface AddedLine {
  file: string;
  line: number;
  text: string;
}

const HUNK_HEADER = /^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
const SHORTCUT_PATTERN = /\b(?:shortcut|ponytail)\s*:(.*)$/i;
const UNTRACKED_MARKER_PATTERN = /\b(?:TODO|FIXME|HACK|XXX)\b/;
const ISSUE_REF_PATTERN = /#\d+/;
const SUPPRESSION_PATTERN = /(@ts-ignore|@ts-nocheck|eslint-disable(?:-next-line|-line)?)\b(.*)$/;
const SUPPRESSION_REASON_PATTERN = /(?:--|\/\/)\s*(.+)$/;
const MIN_SHORTCUT_CHARS = 12;
const MIN_SUPPRESSION_REASON_CHARS = 8;

function emit(result: HookResult, code: number): void {
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exitCode = code;
}

function mergeBase(root: string, baseRef: string, headRef: string): string {
  const result = Bun.spawnSync(["git", "merge-base", baseRef, headRef], {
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

function parseAddedLines(root: string, mergeBaseSha: string, headRef: string): AddedLine[] {
  const result = Bun.spawnSync(
    [
      "git",
      "-c",
      "core.quotepath=false",
      "diff",
      "--unified=0",
      "--no-color",
      "--no-renames",
      `${mergeBaseSha}..${headRef}`,
      "--",
    ],
    { cwd: root, stdout: "pipe", stderr: "pipe" },
  );
  if (result.exitCode !== 0) {
    throw new Error(
      (
        result.stderr.toString("utf8") ||
        result.stdout.toString("utf8") ||
        "git diff failed"
      ).trim(),
    );
  }

  const added: AddedLine[] = [];
  let currentFile: string | null = null;
  let inHunk = false;
  let remainingOld = 0;
  let remainingNew = 0;
  let nextLine = 0;

  for (const rawLine of result.stdout.toString("utf8").split(/\r?\n/)) {
    if (inHunk) {
      if (rawLine.startsWith("\\")) {
        continue;
      }
      if (rawLine.startsWith("+") && remainingNew > 0) {
        if (currentFile !== null) {
          added.push({ file: currentFile, line: nextLine, text: rawLine.slice(1) });
        }
        nextLine += 1;
        remainingNew -= 1;
        if (remainingNew === 0 && remainingOld === 0) {
          inHunk = false;
        }
        continue;
      }
      if (rawLine.startsWith("-") && remainingOld > 0) {
        remainingOld -= 1;
        if (remainingNew === 0 && remainingOld === 0) {
          inHunk = false;
        }
        continue;
      }
    }

    if (rawLine.startsWith("diff --git ")) {
      currentFile = null;
      inHunk = false;
      remainingOld = 0;
      remainingNew = 0;
      continue;
    }

    if (rawLine.startsWith("+++ ")) {
      const target = rawLine.slice(4);
      if (target === "/dev/null") {
        currentFile = null;
      } else if (target.startsWith("b/")) {
        currentFile = target.slice(2);
      } else if (target.startsWith('"b/') && target.endsWith('"')) {
        currentFile = target.slice(3, -1);
      } else {
        currentFile = target;
      }
      continue;
    }

    const hunk = HUNK_HEADER.exec(rawLine);
    if (hunk) {
      remainingOld = hunk[1] === undefined ? 1 : Number(hunk[1]);
      nextLine = Number(hunk[2]!);
      remainingNew = hunk[3] === undefined ? 1 : Number(hunk[3]);
      inHunk = remainingOld > 0 || remainingNew > 0;
    }
  }

  return added;
}

function shouldSkipFile(filePath: string): boolean {
  const lower = filePath.toLowerCase();
  if (lower.endsWith(".md") || lower.startsWith("docs/")) {
    return true;
  }
  if (/(?:^|\/)tests?\//.test(lower)) {
    return true;
  }
  return /\.(?:test|spec)\.[^/]+$/.test(lower);
}

function stripCommentCloser(text: string): string {
  return text.replace(/(?:\*\/|-->)\s*$/g, "").trim();
}

const DASH_COMMENT_EXTENSIONS = [".sql", ".lua", ".hs", ".elm"];

function isDashCommentFile(filePath: string): boolean {
  const lower = filePath.toLowerCase();
  return DASH_COMMENT_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function extractCommentText(line: string, filePath: string): string | null {
  const fullLine = /^\s*(?:\/\/|\/\*+|\*(?!\/)|<!--|#(?![0-9a-fA-F]{3,8}\b))(.*)$/.exec(line);
  if (fullLine) {
    return stripCommentCloser(fullLine[1]!);
  }
  if (isDashCommentFile(filePath)) {
    const dashLine = /^\s*--(?:\s|$)(.*)$/.exec(line);
    if (dashLine) {
      return stripCommentCloser(dashLine[1]!);
    }
  }
  const inlineSlash = /(?<!:)\/\/(.*)$/.exec(line);
  if (inlineSlash) {
    return stripCommentCloser(inlineSlash[1]!);
  }
  const inlineBlock = /\/\*(.*)$/.exec(line);
  if (inlineBlock) {
    return stripCommentCloser(inlineBlock[1]!);
  }
  const inlineHtml = /<!--(.*)$/.exec(line);
  if (inlineHtml) {
    return stripCommentCloser(inlineHtml[1]!);
  }
  const inlineHash = /\s#(?![0-9a-fA-F]{3,8}\b)(.*)$/.exec(line);
  if (inlineHash) {
    return stripCommentCloser(inlineHash[1]!);
  }
  return null;
}

function main(): void {
  const raw = readFileSync(0, "utf8");
  const context = JSON.parse(raw) as HookContext;
  const baseRef = context.base ?? context.target;
  if (!baseRef) {
    emit({ ok: false, reason: "Missing base or target ref in hook context." }, 1);
    return;
  }

  const baseSha = mergeBase(context.root, baseRef, context.head);
  const addedLines = parseAddedLines(context.root, baseSha, context.head);
  const warnings: string[] = [];
  const conflicts: string[] = [];

  for (const entry of addedLines) {
    if (shouldSkipFile(entry.file)) {
      continue;
    }
    const comment = extractCommentText(entry.text, entry.file);
    if (comment === null) {
      continue;
    }

    const shortcutMatch = SHORTCUT_PATTERN.exec(comment);
    let hasValidShortcut = false;
    if (shortcutMatch) {
      const rationaleChars = shortcutMatch[1]!.replace(/\s+/g, "").length;
      if (rationaleChars >= MIN_SHORTCUT_CHARS) {
        hasValidShortcut = true;
        warnings.push(`${entry.file}:${entry.line}: ${entry.text.trim()}`);
      } else {
        conflicts.push(
          `${entry.file}:${entry.line}: bare or short shortcut:/ponytail: comment (need >= ${MIN_SHORTCUT_CHARS} non-whitespace chars after ':')`,
        );
      }
    }

    const markerMatch = UNTRACKED_MARKER_PATTERN.exec(comment);
    if (markerMatch && !ISSUE_REF_PATTERN.test(comment) && !hasValidShortcut) {
      conflicts.push(
        `${entry.file}:${entry.line}: untracked ${markerMatch[0]} comment (add #<issue> reference or shortcut: rationale)`,
      );
    }

    const suppressionMatch = SUPPRESSION_PATTERN.exec(comment);
    if (suppressionMatch) {
      const directive = suppressionMatch[1]!;
      const remainder = suppressionMatch[2]!;
      const reasonMatch = SUPPRESSION_REASON_PATTERN.exec(remainder);
      const reasonText = reasonMatch ? reasonMatch[1]!.trim() : "";
      if (reasonText.length < MIN_SUPPRESSION_REASON_CHARS) {
        conflicts.push(
          `${entry.file}:${entry.line}: unexplained ${directive} (add '-- <reason>' or '// <reason>' with >= ${MIN_SUPPRESSION_REASON_CHARS} chars)`,
        );
      }
    }
  }

  if (conflicts.length > 0) {
    emit(
      {
        ok: false,
        ...(warnings.length > 0 ? { warnings } : {}),
        conflicts,
        reason: `Found ${conflicts.length} debt/suppression violation(s).`,
      },
      1,
    );
    return;
  }

  emit({ ok: true, ...(warnings.length > 0 ? { warnings } : {}) }, 0);
}

try {
  main();
} catch (error) {
  const reason = error instanceof Error ? error.message : String(error);
  emit({ ok: false, reason }, 1);
}
