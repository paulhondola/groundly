import { expect, test } from "vite-plus/test";

import recorded from "../../../recorded/engineering.json";
import { traceScene } from "../../../recorded/trace.js";
import { board } from "./board.ts";
import { run } from "./run.ts";

// A recording has no -0.
const stored = (value: unknown) => JSON.parse(JSON.stringify(value));

const scenes = [
  ["board", board, recorded.board, 28],
  ["run", run, recorded.run, 42],
] as const;

test.each(scenes)("%s tells the old lines at the old moments", (_, scene, old) => {
  expect(scene.still).toBe(old.still);
  expect(stored(scene.beats)).toEqual(old.beats);
});

test.each(scenes)("%s draws every recorded frame", (_, scene, old, frames) => {
  expect(old.frames.length).toBe(frames);
  for (const frame of old.frames)
    expect(stored(traceScene(scene.draw, frame.W, frame.H, frame.t))).toEqual(frame);
});
