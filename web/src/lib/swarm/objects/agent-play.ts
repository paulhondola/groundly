import { ease } from "#lib/maths.ts";

import {
  rnd,
  spread,
  ball,
  line,
  ring,
  fill,
  panel,
  type SwarmObject,
  type MovingDot,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { floor, min } = Math;

export const agentPlay: SwarmObject = {
  span: 1.32,
  name: "Play button",
  action: "Run the agent from Groundly",
  says: "One button on the page starts your own agent",
  pitch: 0.12,
  turn: 0.22,
  build: (n) => {
    // One cycle: the button is pressed, then the terminal writes four lines and clears.
    const C: Vec = [-0.12, 0.1, 0],
      w = 1.08,
      h = 0.78,
      P = panel(C, w, h, 0.1),
      B: Vec = [0.94, -0.62, 0.3],
      len = [1.32, 0.94, 1.5, 0.62];
    const press = (u: number): Vec => [
        0,
        0,
        -0.12 * (u < 0.06 ? ease(u / 0.06) : 1 - ease((u - 0.06) / 0.08)),
      ],
      pressed =
        (f: (i: number, m: number) => StillDot) =>
        (i: number, m: number): MovingDot => {
          const p = f(i, m);
          return {
            path: press,
            u: 0,
            speed: 0.1,
            off: [p[0], p[1], p[2]],
            light: p[3],
            size: p[4] || 1,
          };
        };
    const typed = (i: number): MovingDot => {
      const k = i % 4,
        own = rnd(),
        y = C[1] + h * 0.32 - k * 0.27;
      return {
        path: (u) => [
          C[0] -
            w * 0.64 +
            len[k] * min(own, ease((u - 0.14 - k * 0.15) / 0.15) * (1 - ease((u - 0.92) / 0.07))),
          y,
          0.03,
        ],
        u: 0,
        speed: 0.1,
        off: [0, spread(0.03), 0],
        light: 0.85,
        size: 1.05,
      };
    };
    const prompt = (i: number) => {
      const k = floor(i / 2) % 4,
        x = C[0] - w * 0.84,
        y = C[1] + h * 0.32 - k * 0.27;
      return line([x, y + (i % 2 ? 0.055 : -0.055), 0.03], [x + 0.075, y, 0.03], 1, 0.012)(i);
    };
    const triangle = (): StillDot => {
      let a = rnd(),
        b = rnd();
      if (a + b > 1) {
        a = 1 - a;
        b = 1 - b;
      }
      return [B[0] - 0.115 + 0.31 * a, B[1] + 0.18 - 0.18 * a - 0.36 * b, B[2] + 0.04, 1, 1.2];
    };
    return fill([
      [0.2, P.edge(0.05, 0.95)],
      [0.09, P.edge(-0.08, 0.35)],
      [0.08, line([C[0] - w, C[1] + h * 0.7, 0.05], [C[0] + w, C[1] + h * 0.7, 0.05], 0.55)],
      [
        0.05,
        (i) =>
          ball([C[0] - w * 0.86 + (i % 3) * 0.13, C[1] + h * 0.85, 0.05], 0.035)(
            floor(i / 3) % 40,
            40,
          ),
      ],
      [0.08, P.face(-0.02, 0.13)],
      [0.2, typed],
      [0.06, prompt],
      [0.1, pressed(triangle)],
      [
        0.12,
        pressed((i: number) => ring([B[0], B[1], B[2] + 0.04 * (i % 2)], 0.36, "z", 1, 0.02)()),
      ],
      [0.02, pressed(ring([B[0], B[1], B[2] - 0.06], 0.36, "z", 0.4))],
    ])(n);
  },
};
