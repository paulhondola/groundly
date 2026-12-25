import {
  TAU,
  rnd,
  spread,
  lit,
  dir,
  ball,
  line,
  loop,
  type AgentId,
  type Part,
  type Vec,
  type StillDot,
} from "./dots.ts";

const { sin, cos, abs, floor, sign, PI } = Math;

/* Agents: whoever the student connects. Each one is a list of parts around a centre, about r in size. */
const DRAWINGS: Record<AgentId, (c: Vec, r: number) => [number, Part][]> = {
  orb: (c, r) => [[1, ball(c, r)]],
  terminal: (c, r) => {
    const w = r * 1.12,
      h = r * 0.82,
      P = (x: number, y: number, z = 0.06): Vec => [c[0] + x, c[1] + y, c[2] + (z * r) / 0.4],
      frame = (z: number) =>
        loop([P(-w, -h, z), P(w, -h, z), P(w, h, z), P(-w, h, z)], z > 0 ? 0.95 : 0.35);
    const back = (): StillDot => [...P(spread(2 * w), spread(2 * h), 0.05), 0.13];
    const chev = [P(-w * 0.68, h * 0.3), P(-w * 0.3, -h * 0.06), P(-w * 0.68, -h * 0.42)];
    return [
      [0.3, frame(0.06)],
      [0.1, frame(-0.06)],
      [0.09, line(P(-w, h * 0.64), P(w, h * 0.64), 0.6)],
      [
        0.07,
        (i: number, n: number) =>
          ball(P(-w * 0.84 + (i % 3) * r * 0.16, h * 0.82), r * 0.042)(floor(i / 3), n / 3),
      ],
      [0.17, (i, n) => line(chev[i % 2], chev[(i % 2) + 1], 1, 0.035, 1.15)(i, n)],
      [0.09, line(P(-w * 0.1, -h * 0.42), P(w * 0.34, -h * 0.42), 1, 0.035, 1.15)],
      [0.2, back],
    ];
  },
  helper: (c, r) => {
    // our own small robot: a capsule head with a visor, floating over a bell-shaped body
    const head = (i: number, n: number): StillDot => {
      const d = dir(i, n),
        q = 3.2,
        a = [1.02, 0.68, 0.66],
        k = (abs(d[0] / a[0]) ** q + abs(d[1] / a[1]) ** q + abs(d[2] / a[2]) ** q) ** (-1 / q),
        p = [d[0] * k * r, d[1] * k * r, d[2] * k * r];
      const visor = d[2] > 0.15 && abs(p[1]) < r * 0.3 && abs(p[0]) < r * 0.76;
      return [
        c[0] + p[0],
        c[1] + r * 0.28 + p[1],
        c[2] + p[2],
        visor ? 0.03 : lit(d) * (d[2] < -0.2 ? 0.4 : 1),
      ];
    };
    const rim = (): StillDot => {
      const a = rnd() * TAU,
        q = 0.45,
        x = sign(cos(a)) * abs(cos(a)) ** q * r * 0.78,
        y = sign(sin(a)) * abs(sin(a)) ** q * r * 0.31;
      return [c[0] + x, c[1] + r * 0.28 + y, c[2] + r * 0.68, 0.8];
    };
    const eye = (i: number, n: number): StillDot => {
      const s = i % 2 ? 1 : -1,
        d = dir(floor(i / 2), n / 2);
      return [
        c[0] + s * r * 0.34 + d[0] * r * 0.1,
        c[1] + r * 0.28 + d[1] * r * 0.15,
        c[2] + r * 0.7 + d[2] * r * 0.05,
        1,
        1.1,
      ];
    };
    const body = (i: number, n: number): StillDot => {
      const v = i / n,
        a = i * 2.39996,
        w = r * (0.24 + 0.36 * sin(v * PI * 0.62)),
        d: Vec = [cos(a), 0.2, sin(a)];
      return [
        c[0] + w * d[0],
        c[1] - r * (0.55 + 0.55 * v),
        c[2] + w * d[2],
        lit(d) * (d[2] < -0.2 ? 0.4 : 1),
      ];
    };
    return [
      [0.46, head],
      [0.1, rim],
      [0.12, eye],
      [0.04, line([c[0], c[1] + r * 0.96, c[2]], [c[0], c[1] + r * 1.2, c[2]], 0.8)],
      [0.05, ball([c[0], c[1] + r * 1.28, c[2]], r * 0.09)],
      [0.23, body],
    ];
  },
};
/** The parts of one agent, sharing `weight` of a shape's dots. */
export const agent = (kind: AgentId, c: Vec, r: number, weight: number): [number, Part][] => {
  const parts = DRAWINGS[kind](c, r),
    t = parts.reduce((s, p) => s + p[0], 0);
  return parts.map(([w, f]) => [(w / t) * weight, f]);
};
