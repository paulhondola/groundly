import { agent } from "../agents.ts";
import {
  rnd,
  spread,
  mixVec,
  dir,
  ball,
  line,
  loop,
  fill,
  sheets,
  beads,
  arc,
  type SwarmObject,
  type MovingDot,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { abs, floor, min, max } = Math;

export const sandboxBox: SwarmObject = {
  span: 2.05,
  name: "Box",
  action: "Sandbox an agent",
  says: "The agent runs sealed off, with one door to Groundly",
  pitch: 0.24,
  turn: -0.42,
  agent: true,
  build: (n, who) => {
    const C: Vec = [0.72, 0, 0],
      h = 0.74,
      X = C[0] - h,
      V = (x: number, y: number, z: number): Vec => [C[0] + x * h, y * h, z * h],
      S = [-1, 1],
      edges: [Vec, Vec][] = [];
    S.forEach((a) =>
      S.forEach((b) =>
        edges.push([V(-1, a, b), V(1, a, b)], [V(a, -1, b), V(a, 1, b)], [V(a, b, -1), V(a, b, 1)]),
      ),
    );
    const wall = (i: number): StillDot => {
      const g = 9,
        u = -1 + (2 * floor(rnd() * g)) / (g - 1),
        v = -1 + (2 * floor(rnd() * g)) / (g - 1),
        f = i % 3;
      return [...(f === 0 ? V(1, u, v) : f === 1 ? V(u, -1, v) : V(u, v, -1)), 0.2];
    };
    const door = loop(
        [
          [X, -0.24, -0.2],
          [X, -0.24, 0.2],
          [X, 0.24, 0.2],
          [X, 0.24, -0.2],
        ],
        1,
        0.02,
        1.2,
      ),
      stray = (i: number): MovingDot => {
        const d = dir(i % 14, 14),
          to = V(
            max(-1, min(1, d[0] * 1.5)),
            max(-1, min(1, d[1] * 1.5)),
            max(-1, min(1, d[2] * 1.5)),
          );
        return {
          path: (u) => mixVec(C, to, 0.45 + 0.52 * abs(1 - 2 * u)),
          u: (i % 14) / 14,
          speed: 0.16,
          off: [spread(0.03), spread(0.03), spread(0.03)],
          light: 0.5,
          size: 0.9,
        };
      };
    return fill([
      [0.2, ball([-1.5, 0, 0], 0.46)],
      ...agent(who, C, 0.36, 0.27),
      [0.24, (i, m) => line(...edges[i % 12], 0.92, 0.012)(i, m)],
      [0.08, wall],
      [0.05, door],
      [0.09, sheets(arc([-1.06, 0.07, 0], [0.34, 0.07, 0], 0.03), 9, 0.1)],
      [0.05, beads(arc([0.34, -0.1, 0], [-1.06, -0.1, 0], -0.03), 8, 0.1)],
      [0.02, stray],
    ])(n);
  },
};
