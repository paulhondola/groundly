import { expect, test } from "vite-plus/test";

import recorded from "../../../recorded/research.json";
import { traceScene } from "../../../recorded/trace.js";
import { rewind } from "./rewind.ts";

// A recording has no -0.
const stored = (value: unknown) => JSON.parse(JSON.stringify(value));

test("the rewind tells the old lines at the old moments", () => {
  expect(rewind.still).toBe(recorded.pipeline.still);
  expect(stored(rewind.beats)).toEqual(recorded.pipeline.beats);
});

test("the rewind draws every recorded frame", () => {
  expect(recorded.pipeline.frames.length).toBe(24);
  for (const frame of recorded.pipeline.frames)
    expect(stored(traceScene(rewind.draw, frame.W, frame.H, frame.t))).toEqual(frame);
});
