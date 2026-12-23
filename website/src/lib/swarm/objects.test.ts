import { describe, expect, test } from "vite-plus/test";

import recorded from "../../../recorded/swarm.json";
import { OBJECTS } from "./catalogue.ts";
import { buildDots, dotAt, type AgentId } from "./dots.ts";

describe("every recorded shape", () => {
  test.each(Object.entries(recorded.shapes))("%s", (key, shape) => {
    const [id, agent = "orb"] = key.split("/");
    const dots = buildDots(OBJECTS[id], 2600, agent as AgentId);
    expect(dots.filter((dot) => "path" in dot).length).toBe(shape.moving);
    for (const { t, sum, dots: every } of shape.at) {
      const now = dots.map((dot) => dotAt(dot, t));
      sum.forEach((total, k) =>
        expect(now.reduce((all, dot) => all + Math.abs(dot[k]), 0)).toBeCloseTo(total, 3),
      );
      const sample = now.filter((_, i) => i % 65 === 0);
      expect(sample.length).toBe(every.length);
      every.forEach((dot, i) => dot.forEach((v, k) => expect(sample[i][k]).toBeCloseTo(v, 3)));
    }
  });
});

test("the catalogue holds the twenty objects in their old order", () => {
  expect(Object.keys(OBJECTS)).toEqual([
    "orb",
    "book",
    "rows",
    "connect-bridge",
    "connect-plug",
    "map",
    "question",
    "check",
    "sandbox-box",
    "sandbox-dome",
    "boxes",
    "agent-play",
    "agent-talk",
    "phone-screen",
    "phone-link",
    "share-plane",
    "share-copies",
    "pipeline",
    "scan",
    "memory",
  ]);
});
