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
const UI_EXTENSIONS = [".svelte", ".tsx", ".jsx", ".vue", ".html", ".css", ".scss"];
const OUTLINE_NONE_PATTERN = /(?<![a-zA-Z-])outline\s*:\s*(?:none|0(?![.\d]))\b/i;
const FOCUS_EXEMPTION_PATTERN = /(?:focus-visible|box-shadow|(?<![a-zA-Z0-9_-])ring\b)/i;
const TRANSITION_ALL_PATTERN = /(?:\btransition\s*:\s*all\b|\btransition-all\b)/i;
const VIEWPORT_100VH_PATTERN = /(?<![a-zA-Z-])(?:min-)?height\s*:\s*100vh\b/i;
const SAFE_VH_PATTERN = /(?:dvh|svh)\b/i;
const CLICKABLE_OPEN_TAG = /<(?:div|span)\b/gi;
const CLICK_HANDLER_PATTERN = /(?:^|\s)(?:onClick|on:click|@click)\s*=/;
const ROLE_ATTR_PATTERN = /(?:^|\s)role\s*=/;
const OPT_OUT_PATTERN = /servo-ui-ok\s*:\s*(.+)$/i;
const MIN_OPT_OUT_CHARS = 8;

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

function isUiFile(filePath: string): boolean {
  const lower = filePath.toLowerCase();
  if (!UI_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
    return false;
  }
  if (/(?:^|\/)(?:tests?|__tests__|fixtures?|__fixtures__|stories)\//.test(lower)) {
    return false;
  }
  if (/\.(?:test|spec|fixture|stories|story)\.[^/]+$/.test(lower)) {
    return false;
  }
  return true;
}

/** Extract opening tag slices for `<div>`/`<span>`, tracking quotes and `{...}` braces so `=>` does not truncate the tag. */
function findUnlabeledClickableTags(line: string): string[] {
  const findings: string[] = [];
  CLICKABLE_OPEN_TAG.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = CLICKABLE_OPEN_TAG.exec(line)) !== null) {
    const start = match.index;
    let i = start + match[0].length;
    let quote: string | null = null;
    let braceDepth = 0;
    while (i < line.length) {
      const ch = line[i]!;
      if (quote !== null) {
        if (ch === "\\" && i + 1 < line.length) {
          i += 2;
          continue;
        }
        if (ch === quote) {
          quote = null;
        }
        i += 1;
        continue;
      }
      if (ch === '"' || ch === "'" || ch === "`") {
        quote = ch;
        i += 1;
        continue;
      }
      if (ch === "{") {
        braceDepth += 1;
        i += 1;
        continue;
      }
      if (ch === "}" && braceDepth > 0) {
        braceDepth -= 1;
        i += 1;
        continue;
      }
      if (ch === ">" && braceDepth === 0) {
        break;
      }
      i += 1;
    }
    const attrs = line.slice(start + match[0].length, i);
    if (CLICK_HANDLER_PATTERN.test(attrs) && !ROLE_ATTR_PATTERN.test(attrs)) {
      findings.push(
        `clickable ${match[0].toLowerCase()}> element without role= (use <button> or add role=)`,
      );
    }
  }
  return findings;
}

function extractOptOutReason(text: string): string | null {
  const match = OPT_OUT_PATTERN.exec(text);
  if (!match) {
    return null;
  }
  const cleaned = match[1]!.replace(/(?:\*\/\}?|\*\/|-->)\s*$/g, "").trim();
  return cleaned.replace(/\s+/g, "").length >= MIN_OPT_OUT_CHARS ? cleaned : null;
}

function stripComments(line: string): string {
  return line
    .replace(/\/\*.*?\*\//g, " ")
    .replace(/<!--.*?-->/g, " ")
    .replace(/(?<!:)\/\/.*$/, " ");
}

function checkLineViolations(line: string): string[] {
  const code = stripComments(line);
  const messages: string[] = [];

  if (OUTLINE_NONE_PATTERN.test(code) && !FOCUS_EXEMPTION_PATTERN.test(code)) {
    messages.push("outline: none/0 removes focus ring without focus-visible/box-shadow/ring");
  }
  if (TRANSITION_ALL_PATTERN.test(code)) {
    messages.push("transition: all / transition-all animates layout/paint properties");
  }
  messages.push(...findUnlabeledClickableTags(code));
  if (VIEWPORT_100VH_PATTERN.test(code) && !SAFE_VH_PATTERN.test(code)) {
    messages.push("raw 100vh viewport height without dvh/svh fallback");
  }

  return messages;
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
  const uiLines = parseAddedLines(context.root, baseSha, context.head).filter((entry) =>
    isUiFile(entry.file),
  );
  if (uiLines.length === 0) {
    emit({ ok: true }, 0);
    return;
  }

  const warnings: string[] = [];
  const conflicts: string[] = [];
  let previous: AddedLine | null = null;

  for (const entry of uiLines) {
    const violations = checkLineViolations(entry.text);
    if (violations.length > 0) {
      const optOut =
        extractOptOutReason(entry.text) ??
        (previous !== null && previous.file === entry.file && previous.line === entry.line - 1
          ? extractOptOutReason(previous.text)
          : null);

      for (const message of violations) {
        if (optOut !== null) {
          warnings.push(`${entry.file}:${entry.line}: [servo-ui-ok] ${message} (${optOut})`);
        } else {
          conflicts.push(`${entry.file}:${entry.line}: ${message}`);
        }
      }
    }
    previous = entry;
  }

  if (conflicts.length > 0) {
    emit(
      {
        ok: false,
        ...(warnings.length > 0 ? { warnings } : {}),
        conflicts,
        reason: `Found ${conflicts.length} UI anti-slop violation(s).`,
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
