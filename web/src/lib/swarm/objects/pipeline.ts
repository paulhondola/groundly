import { ease } from "#lib/maths.ts";

import {
  rnd,
  spread,
  ball,
  line,
  ring,
  fill,
  type SwarmObject,
  type MovingDot,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { floor, min } = Math;

export const pipeline: SwarmObject = {
  span: 2.12,
  name: "Pipeline",
  action: "Swap one stage",
  says: "Read, split, combine, rerank",
  pitch: 0.1,
  turn: 0.08,
  build: (n) => {
    // Four stages in a row. The first and third slide out so a spare can take their place, then slide back.
    const X = (k: number) => (k - 1.5) * 1.06,
      h = 0.36,
      S = [-1, 1],
      gap = 1.02,
      edges: [Vec, Vec][] = [];
    S.forEach((a) =>
      S.forEach((b) =>
        edges.push(
          [
            [-1, a, b],
            [1, a, b],
          ],
          [
            [a, -1, b],
            [a, 1, b],
          ],
          [
            [a, b, -1],
            [a, b, 1],
          ],
        ),
      ),
    );
    const v3 = (i: number) => (edges[i % 12].some((v) => v[2] < 0) ? 0.5 : 1),
      cube = (x: number, y: number, l: number) => (i: number, m: number) => {
        const [a, b] = edges[i % 12],
          at = (v: Vec): Vec => [x + v[0] * h, y + v[1] * h, v[2] * 0.15];
        return line(at(a), at(b), v3(i) * l, 0.012, 1.1)(i, m);
      };
    const bars =
      (x: number, y: number, w: number[], l = 1) =>
      (i: number): StillDot => {
        const k = i % w.length;
        return [
          x - 0.2 + rnd() * 0.4 * w[k],
          y + 0.19 - (k * 0.38) / (w.length - 1) + spread(0.02),
          spread(0.02),
          l,
        ];
      };
    const slide = (at: number, u: number) =>
        -gap * (ease((u - at) / 0.09) - ease((u - at - 0.42) / 0.09)),
      column =
        (at: number, f: (i: number, m: number) => StillDot) =>
        (i: number, m: number): MovingDot => {
          const p = f(i, m);
          return {
            path: (u) => [0, slide(at, u), 0],
            u: 0,
            speed: 0.085,
            off: [p[0], p[1], p[2]],
            light: p[3],
            size: p[4] || 1,
          };
        };
    const merge = (x: number, y: number) => (i: number) =>
      line([x - 0.2, y + ((i % 3) - 1) * 0.18, 0], [x + 0.02, y, 0], 0.85, 0.012)(i);
    const flow = (i: number): MovingDot => {
      const k = i % 10,
        j = floor(i / 10) % 12;
      return {
        path: (u) => {
          const g = min(4, floor(u * 5)),
            v = u * 5 - g;
          return [
            (g ? X(g - 1) + h : X(0) - h - 0.32) + v * (g && g < 4 ? 1.06 - 2 * h : 0.32),
            0,
            0,
          ];
        },
        u: k / 10,
        speed: 0.07,
        off: [((j % 3) - 1) * 0.024, (floor(j / 3) - 1.5) * 0.034, 0],
        light: 1,
        size: 1,
      };
    };
    return fill([
      [0.12, column(0.06, cube(X(0), 0, 0.95))],
      [0.12, column(0.06, cube(X(0), gap, 0.95))],
      [0.12, cube(X(1), 0, 0.8)],
      [0.12, column(0.5, cube(X(2), 0, 0.95))],
      [0.12, column(0.5, cube(X(2), gap, 0.95))],
      [0.12, cube(X(3), 0, 0.8)],
      [0.035, column(0.06, bars(X(0), 0, [1, 0.8, 1, 0.6]))],
      [0.045, column(0.06, ball([X(0), gap, 0], 0.18))],
      [
        0.04,
        (i) => {
          const k = i % 3,
            y = (rnd() - 0.5) * 0.38,
            z = spread(0.02);
          return [X(1) + (k - 1) * 0.16 + spread(0.07), y, z, 1];
        },
      ],
      [0.03, column(0.5, merge(X(2), 0))],
      [0.02, column(0.5, ball([X(2) + 0.1, 0, 0], 0.08))],
      [0.04, column(0.5, ring([X(2), gap, 0], 0.17, "z", 1, 0.03))],
      [0.035, bars(X(3), 0, [1, 0.74, 0.5, 0.28])],
      [0.06, flow],
    ])(n);
  },
};
