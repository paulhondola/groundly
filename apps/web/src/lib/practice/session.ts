import type { components } from "#lib/api/schema.js";

export type Drawn = components["schemas"]["DrawnQuestion"];
export type Sources = components["schemas"]["TopicSource"][];

export interface Answer {
  selected: number[];
  text: string;
}

export interface Check {
  correct: boolean;
  key: number[];
  sources: Sources;
}

/** A test in progress, kept in the tab's session storage. Options are stored already shuffled. */
export type Submission = components["schemas"]["AttemptBody"];

export interface StoredTest {
  n: number;
  bank: string;
  token: string;
  questions: Drawn[];
  answers: Record<string, Answer>;
  checks: Record<string, Check>;
  current: number;
  submission?: Submission;
}

export const MAX_TEXT = 4000;

export const storageKey = (subject: string, topic: number | null) =>
  `groundly:test:${subject}:${topic ?? "all"}`;

/** A written answer's length in characters, as Core counts them (not UTF-16 units). */
export const chars = (text: string) => [...text].length;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const numbers = (v: unknown): v is number[] =>
  Array.isArray(v) && v.every((x) => typeof x === "number");

function validQuestion(q: unknown): boolean {
  return (
    isRecord(q) &&
    typeof q.id === "number" &&
    typeof q.stem === "string" &&
    (q.code === null || typeof q.code === "string") &&
    (q.kind === "single" || q.kind === "multiple" || q.kind === "open") &&
    Array.isArray(q.options) &&
    q.options.every(
      (o) => isRecord(o) && typeof o.position === "number" && typeof o.text === "string",
    )
  );
}

function validSubmission(value: unknown, token: unknown, bank: unknown): boolean {
  return (
    isRecord(value) &&
    value.token === token &&
    value.bank === bank &&
    (value.topic_id == null || typeof value.topic_id === "number") &&
    Array.isArray(value.answers) &&
    value.answers.every(
      (a) =>
        isRecord(a) &&
        typeof a.question_id === "number" &&
        (numbers(a.selected) || typeof a.text === "string"),
    )
  );
}

function validTest(t: unknown, n: number): t is StoredTest {
  if (!isRecord(t) || t.n !== n) return false;
  const { questions, answers, checks, current, submission } = t;
  return (
    typeof t.bank === "string" &&
    typeof t.token === "string" &&
    Array.isArray(questions) &&
    questions.length > 0 &&
    questions.every(validQuestion) &&
    isRecord(answers) &&
    Object.values(answers).every(
      (a) => isRecord(a) && numbers(a.selected) && typeof a.text === "string",
    ) &&
    isRecord(checks) &&
    Object.values(checks).every(
      (c) =>
        isRecord(c) && typeof c.correct === "boolean" && numbers(c.key) && Array.isArray(c.sources),
    ) &&
    (submission === undefined || validSubmission(submission, t.token, t.bank)) &&
    Number.isInteger(current) &&
    (current as number) >= 0 &&
    (current as number) < questions.length
  );
}

/** The stored test, or null when there is none, it is not whole, or storage is refused. */
export function load(key: string, n: number): StoredTest | null {
  try {
    const raw = sessionStorage.getItem(key);
    if (raw === null) return null;
    const found: unknown = JSON.parse(raw);
    return validTest(found, n) ? found : null;
  } catch {
    return null;
  }
}

export function save(key: string, test: StoredTest): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(test));
  } catch {
    // Storage is refused: the test goes on in memory and a reload draws a new one.
  }
}

export function clear(key: string): void {
  try {
    sessionStorage.removeItem(key);
  } catch {
    // Nothing stored that could be removed.
  }
}

/** 16 random bytes as hex; getRandomValues works outside a secure context, randomUUID doesn't. */
export function newToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function shuffled<T>(items: T[]): T[] {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j]!, out[i]!];
  }
  return out;
}
