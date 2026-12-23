import {
  rnd,
  spread,
  ball,
  fill,
  beads,
  arc,
  hook,
  tube,
  panel,
  answers,
  type SwarmObject,
  type MovingDot,
  type Vec,
} from "../dots.ts";

const { sin, cos, PI } = Math;

export const phoneLink: SwarmObject = {
  span: 1.75,
  name: "Phone and orb",
  action: "Study from your phone",
  says: "Pair a phone once, over your own private network",
  pitch: 0.12,
  turn: -0.2,
  build: (n) => {
    // Ripples leave the orb, and each finished answer travels back to it.
    const O: Vec = [-1.02, 0, 0],
      F: Vec = [1.12, 0, 0],
      P = panel(F, 0.44, 0.84, 0.12);
    const wave = (i: number): MovingDot => {
      const a = ((rnd() * 2 - 1) * 34 * PI) / 180;
      return {
        path: (u) => {
          const r = 0.86 + 0.72 * u;
          return [O[0] + r * cos(a), r * sin(a) + 0.06, 0];
        },
        u: (i % 3) / 3,
        speed: 0.16,
        off: [spread(0.012), spread(0.012), spread(0.02)],
        light: 0.75,
        size: 1,
      };
    };
    return fill([
      [0.36, ball(O, 0.72)],
      [0.17, P.edge(0.05, 1)],
      [0.09, P.edge(-0.07, 0.45)],
      [0.04, P.face(0, 0.13)],
      [
        0.09,
        () =>
          tube((u) => {
            const [x, y] = hook(u);
            return [F[0] + x * 0.34, 0.4 + y * 0.34];
          }, 0.045)(),
      ],
      [0.015, ball([F[0], 0.12, 0], 0.05)],
      [0.1, answers([F[0], -0.12, 0.06], 0.28, 0.16)],
      [0.1, wave],
      [0.035, beads(arc([0.66, -0.28, 0.05], [-0.42, -0.3, 0.05], -0.22), 3, 0.13)],
    ])(n);
  },
};
