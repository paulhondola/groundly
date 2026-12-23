import {
  TAU,
  rnd,
  spread,
  lit,
  dir,
  ball,
  line,
  fill,
  panel,
  type SwarmObject,
  type MovingDot,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { sin, floor, max } = Math;

export const agentTalk: SwarmObject = {
  span: 1.32,
  name: "Speech bubbles",
  action: "Run the agent from Groundly",
  says: "One button on the page starts your own agent",
  pitch: 0.1,
  turn: -0.16,
  build: (n) => {
    // The orb asks from the back bubble. The agent answers from the front one.
    const A: Vec = [-0.3, 0.5, -0.16],
      B: Vec = [0.32, -0.42, 0.2],
      a = panel(A, 0.92, 0.4, 0.2),
      b = panel(B, 0.92, 0.4, 0.2);
    const tail = (c: Vec, s: number) => {
      const y = c[1] - 0.4,
        z = c[2] + 0.04;
      return (i: number, m: number) =>
        i % 2
          ? line([c[0] + s * 0.56, y, z], [c[0] + s * 0.78, y - 0.24, z], 0.95)(i, m)
          : line([c[0] + s * 0.78, y - 0.24, z], [c[0] + s * 0.34, y, z], 0.95)(i, m);
    };
    const text = (i: number): StillDot => {
      const k = i % 2;
      return [
        A[0] - 0.2 + rnd() * (k ? 0.62 : 0.92),
        A[1] + (k ? -0.1 : 0.1) + spread(0.026),
        A[2] + 0.05,
        0.8,
      ];
    };
    const x = B[0] - 0.62,
      chev = (i: number) =>
        line(
          [x, B[1] + (i % 2 ? 0.13 : -0.13), B[2] + 0.06],
          [x + 0.17, B[1], B[2] + 0.06],
          1,
          0.03,
          1.15,
        )(i);
    const dots = (i: number): MovingDot => {
      const k = i % 3,
        d = dir(floor(i / 3) % 46, 46);
      return {
        path: (u) => [
          B[0] - 0.08 + k * 0.27,
          B[1] + 0.1 * max(0, sin(TAU * (u - k * 0.13))),
          B[2] + 0.06,
        ],
        u: 0,
        speed: 0.55,
        off: [d[0] * 0.075, d[1] * 0.075, d[2] * 0.075],
        light: lit(d) + 0.15,
        size: 1.05,
      };
    };
    return fill([
      [0.19, a.edge(0.04, 0.85)],
      [0.07, a.edge(-0.08, 0.3)],
      [0.06, a.face(-0.02, 0.13)],
      [0.04, tail(A, -1)],
      [0.1, ball([A[0] - 0.58, A[1], A[2] + 0.06], 0.2)],
      [0.08, text],
      [0.22, b.edge(0.04, 1)],
      [0.08, b.edge(-0.08, 0.35)],
      [0.05, tail(B, 1)],
      [0.05, chev],
      [0.06, dots],
    ])(n);
  },
};
