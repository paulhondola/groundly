import { agent } from "../agents.ts";
import {
  TAU,
  rnd,
  spread,
  pick,
  lit,
  ball,
  ring,
  fill,
  sheets,
  beads,
  barrel,
  arc,
  tube,
  type SwarmObject,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { sin, cos, max, PI } = Math;

export const sandboxDome: SwarmObject = {
  span: 2.05,
  name: "Dome",
  action: "Sandbox an agent",
  says: "The agent runs sealed off, with one door to Groundly",
  pitch: 0.22,
  turn: -0.42,
  agent: true,
  build: (n, who) => {
    const C: Vec = [0.72, -0.14, 0],
      R = 0.86,
      y0 = -0.62,
      X = C[0] - R,
      H = 1.32;
    const shell = (i: number): StillDot => {
      const a = rnd() * TAU,
        v = i % 5 < 2 ? pick([0.2, 0.4, 0.6, 0.8]) : rnd(),
        w = cos((v * PI) / 2),
        d: Vec = [w * cos(a), sin((v * PI) / 2), w * sin(a)],
        rib = i % 5 < 2;
      return [
        C[0] + R * d[0],
        y0 + H * d[1],
        R * d[2],
        (rib ? 0.42 : 0.14) + 0.75 * max(0, lit(d, 0) - 0.55),
      ];
    };
    const door = (): StillDot => {
      const u = rnd() * 2.6;
      const [z, y] =
        u < 0.8
          ? [-0.2, y0 + (0.4 * u) / 0.8]
          : u > 1.8
            ? [0.2, y0 + (0.4 * (u - 1.8)) / 0.8]
            : [-0.2 * cos((u - 0.8) * PI), y0 + 0.4 + 0.2 * sin((u - 0.8) * PI)];
      return [X + 0.03 + spread(0.02), y + spread(0.02), z, 1, 1.2];
    };
    const cable = arc([-0.7, -0.2, 0], [0.36, -0.2, 0], -0.2),
      wire = tube((u) => cable(u), 0.022); // the same plug, its cable running in through the door
    return fill([
      [0.2, ball([-1.5, -0.2, 0], 0.46)],
      ...agent(who, C, 0.34, 0.27),
      [0.24, shell],
      [0.09, ring([C[0], y0, 0], R, "y", 0.9)],
      [0.05, ring([C[0], y0 - 0.06, 0], R + 0.05, "y", 0.5)],
      [0.05, door],
      [0.06, barrel([-1.03, -0.2, 0])],
      [0.04, wire],
      [0.03, sheets(cable, 3, 0.1)],
      [0.02, beads((u) => cable(1 - u), 3, 0.1)],
    ])(n);
  },
};
