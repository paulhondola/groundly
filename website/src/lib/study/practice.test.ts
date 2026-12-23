import { expect, test } from "vite-plus/test";

import { assign } from "./lanes.ts";
import { isMastered, isRight, masteryLine, PAST, QUESTIONS, type Choice } from "./practice.ts";

test("a multi-select answer is right in any order, and only when whole", () => {
  const second = QUESTIONS[1] as Choice;
  expect(isRight(second, [1, 3])).toBe(true);
  expect(isRight(second, [3, 1])).toBe(true);
  expect(isRight(second, [1])).toBe(false);
  expect(isRight(second, [0, 1, 3])).toBe(false);
});

test("mastery takes nine of the last ten", () => {
  expect(isMastered(PAST)).toBe(false);
  expect(masteryLine(PAST)).toBe("8 of the last 10 correct. Mastered at 9.");
  const after = [...PAST.slice(1), true];
  expect(isMastered(after)).toBe(true);
  expect(masteryLine(after)).toBe("Mastered: 9 of the last 10 correct");
});

test("each chunk goes to the thread that is free first", () => {
  const given = assign([5, 2, 3, 8, 2, 3, 4, 2, 3, 2, 4, 3], 4);
  expect(given.map((chunk) => chunk.thread)).toEqual([0, 1, 2, 3, 1, 2, 1, 0, 2, 0, 1, 3]);
  expect(given.slice(4, 6)).toEqual([
    { thread: 1, start: 2 },
    { thread: 2, start: 3 },
  ]);
});
