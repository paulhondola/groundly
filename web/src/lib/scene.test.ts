import { expect, test } from "vite-plus/test";

import { beatAt } from "./scene.ts";

test("a scene shows the last line that has started", () => {
  const beats = [
    [0, "a"],
    [0.5, "b"],
  ] as const;
  expect([0, 0.49, 0.5, 1].map((t) => beatAt(beats, t))).toEqual([0, 0, 1, 1]);
});
