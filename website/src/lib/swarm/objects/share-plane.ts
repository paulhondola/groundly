import {
  rnd,
  mixVec,
  dir,
  line,
  loop,
  fill,
  type SwarmObject,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { sin, cos, floor, PI } = Math;

export const sharePlane: SwarmObject = {
  span: 1.3,
  name: "Paper plane",
  action: "Share a course",
  says: "groundly export apd",
  pitch: 0.5,
  turn: -0.3,
  build: (n) => {
    // Folded from a ruled page: two wings and a keel, with a dotted trail behind.
    const tip = (26 * PI) / 180,
      V = ([x, y, z]: Vec): Vec => [
        x * cos(tip) - y * sin(tip) + 0.16,
        x * sin(tip) + y * cos(tip) + 0.1,
        z,
      ];
    const nose = V([1.12, 0, 0]),
      wing = (s: number) => V([-0.8, 0.16, s * 0.84]),
      fold = (s: number) => V([-0.74, 0.03, s * 0.15]),
      keel = V([-0.6, -0.34, 0]);
    const sheet3 = (a: Vec, b: Vec, c: Vec, l: number) => (): StillDot => {
      const ruled = rnd() < 0.8,
        v = ruled ? (floor(rnd() * 11) + 0.5) / 11 : rnd(),
        u = 1 - rnd() * 0.97,
        p = mixVec(b, c, v);
      return [...mixVec(a, p, u ** 0.6), l * (ruled ? 1 : 0.4)];
    }; // rules run from the nose to the back edge
    const trail = (u: number): Vec => {
      const g = u * 1.25;
      return [-0.66 - 0.75 * g, -0.44 - 0.28 * g + 0.16 * sin(g * 4.6), 0.22 * sin(g * 3)];
    };
    const f = [wing(1), wing(-1), fold(1), fold(-1)];
    const bit = (j: number): Vec => {
      const d = dir(j, 16);
      return [d[0] * 0.024, d[1] * 0.024, d[2] * 0.024];
    };
    return fill([
      [0.21, sheet3(nose, f[0], f[2], 0.78)],
      [0.21, sheet3(nose, f[1], f[3], 0.5)],
      [0.09, sheet3(nose, f[2], keel, 0.34)],
      [0.14, loop([nose, f[0], f[2]], 1, 0.012)],
      [0.14, loop([nose, f[1], f[3]], 0.95, 0.012)],
      [0.08, line(nose, keel, 1)],
      [0.04, line(keel, f[2], 0.9)],
      [
        0.09,
        (i) => {
          const k = i % 14;
          return {
            path: trail,
            u: k / 14,
            speed: -0.05,
            off: bit(floor(i / 14) % 16),
            light: 0.7,
            size: 0.95,
          };
        },
      ],
    ])(n);
  },
};
