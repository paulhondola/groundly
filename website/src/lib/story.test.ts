import { expect, test } from "vite-plus/test";

import { storyAt } from "./story.ts";

const six = (scrolled: number, still = false) => storyAt(-scrolled, 6000, 6, 6, still);

test("a story rests on an object, morphs, then rests on the next", () => {
  for (const [scrolled, index, progress] of [
    [0, 0, 0],
    [160, 0, 0],
    [470, 0, 0.5],
    [780, 0, 1],
    [1000, 1, 0],
    [5000, 4, 1],
    [9000, 4, 1],
  ] as const) {
    expect(six(scrolled).index).toBe(index);
    expect(six(scrolled).progress).toBeCloseTo(progress);
  }
});

test("with reduced motion it switches at the midpoint", () => {
  expect([six(490, true).progress, six(510, true).progress]).toEqual([0, 1]);
});

test("one more object than steps: the first morph plays while the story scrolls into view", () => {
  expect(storyAt(1000, 1000, 2, 1)).toEqual({ index: 0, progress: 0 });
  expect(storyAt(0, 1000, 2, 1)).toEqual({ index: 0, progress: 1 });
});
