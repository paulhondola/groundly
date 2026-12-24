/* The practice questions and the mastery rule. The course and the past answers are invented. */

export type Text = readonly (string | { code: string })[]; // {code} becomes <code>
export type Choice = {
  tab: string;
  type: "radio" | "checkbox";
  text: Text;
  options: readonly string[];
  right: readonly number[];
  why: string;
};
export type Written = { tab: string; type: "written"; text: Text; why: string };

export const QUESTIONS: readonly (Choice | Written)[] = [
  {
    tab: "Single choice",
    type: "radio",
    text: [
      "With ",
      { code: "schedule(dynamic, 4)" },
      ", how are loop iterations given to threads?",
    ],
    options: [
      "Split into equal blocks, one per thread, before the loop starts",
      "Handed out four at a time to whichever thread is free next",
      "Dealt four at a time in a fixed rotation",
      "Chosen at run time from an environment variable",
    ],
    right: [1],
    why: "A thread asks for four more iterations each time it finishes. A fixed rotation would be static scheduling with a chunk size of four.",
  },
  {
    tab: "Multi-select",
    type: "checkbox",
    text: ["Which two are true of ", { code: "schedule(dynamic, 4)" }, "?"],
    options: [
      "Every thread runs the same number of chunks",
      "A full chunk has four iterations",
      "The assignment is fixed before the loop starts",
      "A thread can take another chunk once it finishes one",
    ],
    right: [1, 3],
    why: "Four sets the chunk size. Threads that finish early take more chunks, so totals differ from thread to thread.",
  },
  {
    tab: "Written",
    type: "written",
    text: ["Why does dynamic scheduling help when some iterations take much longer than others?"],
    why: "A thread that finishes early can take more work while the others are still busy, so less time is spent waiting at the end of the loop.",
  },
];

const NEEDED = 9;

/** The last ten answers, oldest first. The oldest is a miss, so one right answer masters. */
export const PAST: readonly boolean[] = [
  false,
  true,
  true,
  true,
  true,
  true,
  true,
  true,
  true,
  false,
];

export function isRight(question: Choice, chosen: readonly number[]): boolean {
  return chosen.length === question.right.length && question.right.every((i) => chosen.includes(i));
}

const correct = (lastTen: readonly boolean[]) => lastTen.filter(Boolean).length;

export function isMastered(lastTen: readonly boolean[]): boolean {
  return correct(lastTen) >= NEEDED;
}

export function masteryLine(lastTen: readonly boolean[]): string {
  return isMastered(lastTen)
    ? `Mastered: ${correct(lastTen)} of the last 10 correct`
    : `${correct(lastTen)} of the last 10 correct. Mastered at ${NEEDED}.`;
}
