/** Records the pinned scenes as they are drawn now, at the same sizes and moments: node recorded/update.js */
import { readFileSync, writeFileSync } from "node:fs";

import { board } from "../src/lib/engineering/board.ts";
import { run } from "../src/lib/engineering/run.ts";
import { rewind } from "../src/lib/research/rewind.ts";
import { traceScene } from "./trace.js";

for (const [name, scenes] of Object.entries({
  engineering: { board, run },
  research: { pipeline: rewind },
})) {
  const file = new URL(`${name}.json`, import.meta.url);
  const recorded = JSON.parse(readFileSync(file, "utf8"));
  for (const [id, { still, beats, draw }] of Object.entries(scenes)) {
    const frames = recorded[id].frames.map((/** @type {{ W: number, H: number, t: number }} */ f) =>
      traceScene(draw, f.W, f.H, f.t),
    );
    Object.assign(recorded[id], { still, beats, frames });
  }
  writeFileSync(file, JSON.stringify(recorded) + "\n");
}
