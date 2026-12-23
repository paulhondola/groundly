/* What a shape is made of, and the parts that shapes share. No browser code. */
import { mix, seeded } from "#lib/maths.ts";

export type Vec = readonly [x: number, y: number, z: number];
export type StillDot = readonly [x: number, y: number, z: number, light: number, size?: number];
export type MovingDot = {
  path: (u: number) => Vec;
  u: number;
  speed: number;
  off: Vec;
  light: number;
  size: number;
};
export type Dot = StillDot | MovingDot;
export type AgentId = "orb" | "terminal" | "helper";
export type SwarmObject = {
  name: string;
  action: string;
  says: string;
  pitch: number;
  span?: number;
  turn?: number;
  spin?: boolean;
  agent?: boolean; // it draws one, so build uses the argument
  build: (count: number, agent: AgentId) => Dot[];
};
/** Makes dot i of the n in one part of a shape. */
export type Part = (i: number, n: number) => Dot;
type Still = (i: number, n: number) => StillDot;
/** A part that needs neither number, though callers may pass them. */
type Free = (i?: number, n?: number) => StillDot;

let next = seeded(7);

/** An object's dots, the same every time. */
export function buildDots(object: SwarmObject, count: number, agent: AgentId): Dot[] {
  next = seeded(7);
  return object.build(count, agent);
}

export function dotAt(
  dot: Dot,
  t: number,
): readonly [x: number, y: number, z: number, light: number, size: number] {
  if (!("path" in dot)) return [dot[0], dot[1], dot[2], dot[3], dot[4] || 1];
  const c = dot.path((((dot.u + t * dot.speed) % 1) + 1) % 1);
  return [c[0] + dot.off[0], c[1] + dot.off[1], c[2] + dot.off[2], dot.light, dot.size || 1];
}

const { sin, cos, sqrt, floor, max, min, sign, PI } = Math;
export const TAU = 2 * PI;

export const rnd = () => next();
export const spread = (v: number) => (rnd() - 0.5) * v;
export const pick = <T>(a: readonly T[]) => a[floor(rnd() * a.length)];
export const mixVec = (a: Vec, b: Vec, f: number): Vec => [
  mix(a[0], b[0], f),
  mix(a[1], b[1], f),
  mix(a[2], b[2], f),
];

const LIGHT = [-0.45, 0.62, 0.64];
export const lit = (n: Vec, low = 0.1) =>
  max(low, 0.16 + 0.92 * (n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2]));
export const dir = (i: number, n: number): Vec => {
  const y = 1 - (2 * (i + 0.5)) / n,
    a = i * 2.39996323,
    r = sqrt(max(0, 1 - y * y));
  return [r * cos(a), y, r * sin(a)];
};
export const ball =
  (c: Vec, r: number): Still =>
  (i, n) => {
    const d = dir(i, n);
    return [c[0] + r * d[0], c[1] + r * d[1], c[2] + r * d[2], lit(d) * (d[2] < -0.3 ? 0.55 : 1)];
  };
export const line =
  (a: Vec, b: Vec, l = 0.9, w = 0.012, s = 1): Free =>
  () => {
    const p = mixVec(a, b, rnd());
    return [p[0] + spread(w), p[1] + spread(w), p[2] + spread(w), l, s];
  };
export const ring =
  (c: Vec, r: number, axis: "x" | "y" | "z", l = 0.95, w = 0.014): Free =>
  () => {
    const a = rnd() * TAU,
      u = r * cos(a) + spread(w),
      v = r * sin(a) + spread(w);
    return axis === "x"
      ? [c[0] + spread(w), c[1] + u, c[2] + v, l]
      : axis === "y"
        ? [c[0] + u, c[1] + spread(w), c[2] + v, l]
        : [c[0] + u, c[1] + v, c[2] + spread(w), l];
  };
export const loop = (pts: Vec[], l?: number, w?: number, s?: number): Still => {
  const f = pts.map((p, k) => line(p, pts[(k + 1) % pts.length], l, w, s));
  return (i, n) => f[i % f.length](i, n);
};
/** Fills n dots from weighted parts; the last part takes the remainder. */
export const fill = (parts: [weight: number, part: Part][]) => (n: number) => {
  const total = parts.reduce((s, p) => s + p[0], 0),
    out: Dot[] = [];
  parts.forEach(([w, f], k) => {
    const m = k === parts.length - 1 ? n - out.length : floor((n * w) / total);
    for (let i = 0; i < m; i++) out.push(f(i, m));
  });
  return out;
};

/* Streams. Passages travel as small sheets of dots, questions as small round clusters. */
type Path = (u: number) => Vec;
export const sheets =
  (path: Path, count: number, speed: number) =>
  (i: number): MovingDot => {
    const k = i % count,
      r = floor(i / count) % 20;
    return {
      path,
      u: k / count,
      speed,
      off: [((r % 5) - 2) * 0.024, (floor(r / 5) - 1.5) * 0.034, 0],
      light: r < 5 ? 1 : 0.72,
      size: 1,
    };
  };
export const beads =
  (path: Path, count: number, speed: number) =>
  (i: number): MovingDot => {
    const k = i % count,
      d = dir(floor(i / count) % 18, 18);
    return {
      path,
      u: k / count,
      speed,
      off: [d[0] * 0.042, d[1] * 0.042, d[2] * 0.042],
      light: 0.55 + 0.45 * max(0, d[1]),
      size: 1,
    };
  };
export const sheet = (j: number): Vec => [
  ((j % 5) - 2) * 0.024,
  ((floor(j / 5) % 4) - 1.5) * 0.034,
  0.03,
];
export const bead = (j: number): Vec => {
  const d = dir(j % 18, 18);
  return [d[0] * 0.045, d[1] * 0.045, d[2] * 0.045];
};
export const barrel =
  (c: Vec): Still =>
  (i) => {
    const a = rnd() * TAU,
      x = rnd(),
      e = i % 4 === 0,
      N: Vec = [0, cos(a), sin(a)],
      r = 0.2 - 0.05 * x * x;
    return [
      c[0] + (e ? pick([0, 0.1, 0.2, 0.32]) : 0.32 * x),
      c[1] + r * N[1],
      c[2] + r * N[2],
      e ? 0.95 : lit(N) * 0.8,
    ];
  };
export const arc =
  (a: Vec, b: Vec, h: number): Path =>
  (u) => [
    a[0] + (b[0] - a[0]) * u,
    a[1] + (b[1] - a[1]) * u + h * sin(PI * u),
    a[2] + (b[2] - a[2]) * u,
  ];

/* A leaf of an open book: s is its side, u runs out from the spine, v down the page, l stacks leaves. */
export const leaf = (s: number, u: number, v: number, l = 0): Vec => [
  s * (0.03 + 1.02 * u),
  0.2 * sin(PI * u ** 0.72) + 0.05 * u - 0.05 * l,
  (v - 0.5) * 1.42,
];
/** The question mark's centre line, u from its tip to its foot. */
export const hook = (u: number): [x: number, y: number] => {
  if (u < 0.7) {
    const a = ((172 - (228 * u) / 0.7) * PI) / 180;
    return [0.42 * cos(a), 0.42 + 0.42 * sin(a)];
  }
  const f = (u - 0.7) / 0.3,
    g = 1 - f;
  return [g * g * 0.235 + 0.04 * g * f, g * g * 0.07 - 0.12 * g * f - 0.4 * f * f];
};
export const tube =
  (at: (u: number) => readonly [number, number, number?], r: number) => (): StillDot => {
    const u = rnd(),
      a = rnd() * TAU,
      [x, y] = at(u),
      [p, q] = at(min(1, u + 0.01)),
      [m, n] = at(max(0, u - 0.01)),
      t = Math.atan2(q - n, p - m),
      N: Vec = [-cos(a) * sin(t), cos(a) * cos(t), sin(a)];
    return [x + r * N[0], y + r * N[1], r * N[2], lit(N) * (N[2] < -0.3 ? 0.5 : 1)];
  };
/* A flat panel with round corners: at(t) walks its edge, edge and face fill it with dots. */
export const panel = (c: Vec, w: number, h: number, r: number) => {
  const a = 2 * (w - r),
    b = 2 * (h - r),
    q = (PI * r) / 2,
    L = 2 * (a + b) + 4 * q;
  const at = (t: number): [x: number, y: number] => {
    let d = (t % 1) * L;
    for (const [k, x, y] of [
      [0, w, h],
      [1, -w, h],
      [2, -w, -h],
      [3, w, -h],
    ]) {
      // each side is one corner, then the straight run after it
      const run = k % 2 ? b : a,
        X = x - sign(x) * r,
        Y = y - sign(y) * r;
      if (d < q) {
        const g = (k * PI) / 2 + d / r;
        return [X + r * cos(g), Y + r * sin(g)];
      }
      d -= q;
      if (d < run) {
        const g = ((k + 1) * PI) / 2;
        return [X + r * cos(g) - sin(g) * d, Y + r * sin(g) + cos(g) * d];
      }
      d -= run;
    }
    return [w, h - r];
  };
  return {
    edge:
      (z: number, l: number, s = 1) =>
      (): StillDot => {
        const [x, y] = at(rnd());
        return [c[0] + x + spread(0.014), c[1] + y + spread(0.014), c[2] + z + spread(0.014), l, s];
      },
    face: (z: number, l: number) => (): StillDot => [
      c[0] + spread(2 * w - r),
      c[1] + spread(2 * h - r),
      c[2] + z,
      l,
    ],
  };
};
export const smallBook =
  (c: Vec, k: number) =>
  (i: number): StillDot => {
    const s = i % 2 ? 1 : -1,
      e = i % 5;
    let p: Vec, l: number;
    if (e < 3) {
      const row = floor(rnd() * 8);
      p = leaf(s, 0.14 + rnd() * 0.72, 0.14 + row * 0.1);
      l = 0.7;
    } else {
      const m = rnd();
      p = m < 0.4 ? leaf(s, rnd(), 1) : m < 0.7 ? leaf(s, rnd(), 0) : leaf(s, 1, rnd());
      l = 1;
    }
    const t = 0.72;
    return [
      c[0] + k * p[0],
      c[1] + k * (p[1] * cos(t) - p[2] * sin(t)),
      c[2] + k * (p[1] * sin(t) + p[2] * cos(t)),
      l,
    ];
  };
/* Four answers on a phone screen, the second one chosen. */
export const answers =
  (c: Vec, w: number, gap: number) =>
  (i: number): StillDot => {
    const k = i % 4,
      on = k === 1,
      y = c[1] - k * gap;
    if (i % 3 === 0) {
      const a = rnd() * TAU,
        r = gap * 0.24 * (on ? sqrt(rnd()) : 1);
      return [c[0] - w + r * cos(a), y + r * sin(a), c[2], on ? 1 : 0.8, on ? 1.15 : 1];
    }
    return [
      c[0] - w + gap * 0.55 + rnd() * (w * 2 - gap * 0.55) * [0.82, 1, 0.66, 0.9][k],
      y + spread(0.022),
      c[2],
      on ? 1 : 0.42,
    ];
  };
