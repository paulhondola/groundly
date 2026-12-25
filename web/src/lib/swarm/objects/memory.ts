import { ease } from "#lib/maths.ts";

import {
  TAU,
  rnd,
  lit,
  dir,
  ball,
  fill,
  sheets,
  arc,
  smallBook,
  type SwarmObject,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { sin, cos, max } = Math;

export const memory: SwarmObject = {
  span: 1.72,
  name: "Memory",
  action: "Learn a course",
  says: "A model trained on the course, beside search",
  pitch: 0.14,
  turn: -0.3,
  build: (n) => {
    // Pages from the book are absorbed by a folded, brain-like shape.
    const C: Vec = [0.72, 0.06, 0],
      fold = (i: number, m: number): StillDot => {
        const d = dir(i, m),
          s = d[2] < 0 ? -1 : 1,
          g =
            sin(9 * d[0] + 2.6 * sin(5 * d[1] + s) + 1.7 * sin(6 * d[2])) * 0.5 +
            sin(8 * d[1] + 2.2 * sin(6 * d[0] + 2)) * 0.5,
          r = 1 + 0.05 * g - 0.16 * Math.exp(-((d[2] / 0.11) ** 2)) * max(0, d[1] + 0.3),
          flat = d[1] < -0.35 ? 0.82 : 1;
        return [
          C[0] + 0.88 * r * d[0],
          C[1] + 0.66 * r * d[1] * flat,
          0.64 * r * d[2],
          max(0.05, (0.12 + 0.95 * ease(g * 1.5 + 0.5)) * (0.45 + 0.7 * max(0, lit(d, 0)))) *
            (d[2] < -0.25 ? 0.4 : 1),
          g > 0.2 ? 1.12 : 0.9,
        ];
      };
    const stem = (): StillDot => {
      const u = rnd(),
        a = rnd() * TAU,
        r = 0.13 - 0.05 * u;
      return [
        C[0] - 0.16 - 0.1 * u + r * cos(a),
        C[1] - 0.52 - 0.36 * u,
        r * sin(a),
        0.3 + 0.4 * max(0, sin(a)),
      ];
    };
    return fill([
      [0.2, smallBook([-1.12, -0.1, 0], 0.5)],
      [0.6, fold],
      [0.07, ball([C[0] - 0.5, C[1] - 0.5, 0], 0.22)],
      [0.04, stem],
      [0.09, sheets(arc([-0.72, 0.04, 0.06], [-0.02, 0.1, 0.2], 0.2), 5, 0.12)],
    ])(n);
  },
};
