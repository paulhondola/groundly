/* Groundly dot swarm: every object the dots can become, and the renderer that morphs between them.
   Usage: const s = new Swarm(canvas, {object: 'orb'}); s.show('connect-plug', 'terminal') */
(() => {
  const { sin, cos, abs, sqrt, floor, min, max, sign, PI } = Math,
    TAU = 2 * PI;
  let seed = 1;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const spread = (v) => (rnd() - 0.5) * v;
  const pick = (a) => a[floor(rnd() * a.length)];
  const mix = (a, b, f) => a.map((v, k) => v + (b[k] - v) * f);

  /* A point is [x, y, z, brightness, size]. A moving point is {path, u, speed, off, b, size}. */
  const LIGHT = [-0.45, 0.62, 0.64];
  const lit = (n, low = 0.1) =>
    max(low, 0.16 + 0.92 * (n[0] * LIGHT[0] + n[1] * LIGHT[1] + n[2] * LIGHT[2]));
  const dir = (i, n) => {
    const y = 1 - (2 * (i + 0.5)) / n,
      a = i * 2.39996323,
      r = sqrt(max(0, 1 - y * y));
    return [r * cos(a), y, r * sin(a)];
  };
  const ball = (c, r) => (i, n) => {
    const d = dir(i, n);
    return [c[0] + r * d[0], c[1] + r * d[1], c[2] + r * d[2], lit(d) * (d[2] < -0.3 ? 0.55 : 1)];
  };
  const line =
    (a, b, l = 0.9, w = 0.012, s = 1) =>
    () => {
      const p = mix(a, b, rnd());
      return [p[0] + spread(w), p[1] + spread(w), p[2] + spread(w), l, s];
    };
  const ring =
    (c, r, axis, l = 0.95, w = 0.014) =>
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
  const loop = (pts, l, w, s) => {
    const f = pts.map((p, k) => line(p, pts[(k + 1) % pts.length], l, w, s));
    return (i, n) => f[i % f.length](i, n);
  };
  /* Fill n points from weighted parts; the last part takes the remainder. */
  const fill = (parts) => (n) => {
    const total = parts.reduce((s, p) => s + p[0], 0),
      out = [];
    parts.forEach(([w, f], k) => {
      const m = k === parts.length - 1 ? n - out.length : floor((n * w) / total);
      for (let i = 0; i < m; i++) out.push(f(i, m));
    });
    return out;
  };

  /* Streams. Passages travel as small sheets of dots, questions as small round clusters. */
  const sheets = (path, count, speed) => (i) => {
    const k = i % count,
      r = floor(i / count) % 20;
    return {
      path,
      u: k / count,
      speed,
      off: [((r % 5) - 2) * 0.024, (floor(r / 5) - 1.5) * 0.034, 0],
      b: r < 5 ? 1 : 0.72,
      size: 1,
    };
  };
  const beads = (path, count, speed) => (i) => {
    const k = i % count,
      d = dir(floor(i / count) % 18, 18);
    return {
      path,
      u: k / count,
      speed,
      off: d.map((v) => v * 0.042),
      b: 0.55 + 0.45 * max(0, d[1]),
      size: 1,
    };
  };
  const sheet = (j) => [((j % 5) - 2) * 0.024, ((floor(j / 5) % 4) - 1.5) * 0.034, 0.03];
  const bead = (j) => dir(j % 18, 18).map((v) => v * 0.045);
  const soft = (f) => {
    f = max(0, min(1, f));
    return f * f * (3 - 2 * f);
  };
  const barrel = (c) => (i) => {
    const a = rnd() * TAU,
      x = rnd(),
      e = i % 4 === 0,
      N = [0, cos(a), sin(a)],
      r = 0.2 - 0.05 * x * x;
    return [
      c[0] + (e ? pick([0, 0.1, 0.2, 0.32]) : 0.32 * x),
      c[1] + r * N[1],
      c[2] + r * N[2],
      e ? 0.95 : lit(N) * 0.8,
    ];
  };
  const arc = (a, b, h) => (u) => [
    a[0] + (b[0] - a[0]) * u,
    a[1] + (b[1] - a[1]) * u + h * sin(PI * u),
    a[2] + (b[2] - a[2]) * u,
  ];

  /* Agents: whoever the student connects. Each one is a list of parts around a centre, about r in size. */
  const AGENTS = {
    orb: (c, r) => [[1, ball(c, r)]],
    terminal: (c, r) => {
      const w = r * 1.12,
        h = r * 0.82,
        P = (x, y, z = 0.06) => [c[0] + x, c[1] + y, c[2] + (z * r) / 0.4],
        frame = (z) =>
          loop([P(-w, -h, z), P(w, -h, z), P(w, h, z), P(-w, h, z)], z > 0 ? 0.95 : 0.35);
      const back = () => [...P(spread(2 * w), spread(2 * h), 0.05), 0.13];
      const chev = [P(-w * 0.68, h * 0.3), P(-w * 0.3, -h * 0.06), P(-w * 0.68, -h * 0.42)];
      return [
        [0.3, frame(0.06)],
        [0.1, frame(-0.06)],
        [0.09, line(P(-w, h * 0.64), P(w, h * 0.64), 0.6)],
        [
          0.07,
          (i, n) =>
            ball(P(-w * 0.84 + (i % 3) * r * 0.16, h * 0.82), r * 0.042)(floor(i / 3), n / 3),
        ],
        [0.17, (i, n) => line(chev[i % 2], chev[(i % 2) + 1], 1, 0.035, 1.15)(i, n)],
        [0.09, line(P(-w * 0.1, -h * 0.42), P(w * 0.34, -h * 0.42), 1, 0.035, 1.15)],
        [0.2, back],
      ];
    },
    helper: (c, r) => {
      // our own small robot: a capsule head with a visor, floating over a bell-shaped body
      const head = (i, n) => {
        const d = dir(i, n),
          q = 3.2,
          a = [1.02, 0.68, 0.66],
          k = (abs(d[0] / a[0]) ** q + abs(d[1] / a[1]) ** q + abs(d[2] / a[2]) ** q) ** (-1 / q),
          p = d.map((v) => v * k * r);
        const visor = d[2] > 0.15 && abs(p[1]) < r * 0.3 && abs(p[0]) < r * 0.76;
        return [
          c[0] + p[0],
          c[1] + r * 0.28 + p[1],
          c[2] + p[2],
          visor ? 0.03 : lit(d) * (d[2] < -0.2 ? 0.4 : 1),
        ];
      };
      const rim = () => {
        const a = rnd() * TAU,
          q = 0.45,
          x = sign(cos(a)) * abs(cos(a)) ** q * r * 0.78,
          y = sign(sin(a)) * abs(sin(a)) ** q * r * 0.31;
        return [c[0] + x, c[1] + r * 0.28 + y, c[2] + r * 0.68, 0.8];
      };
      const eye = (i, n) => {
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
      const body = (i, n) => {
        const v = i / n,
          a = i * 2.39996,
          w = r * (0.24 + 0.36 * sin(v * PI * 0.62)),
          d = [cos(a), 0.2, sin(a)];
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
  const agent = (kind, c, r, weight) => {
    const parts = AGENTS[kind](c, r),
      t = parts.reduce((s, p) => s + p[0], 0);
    return parts.map(([w, f]) => [(w / t) * weight, f]);
  };

  /* Objects */
  const leaf = (s, u, v, l = 0) => [
    s * (0.03 + 1.02 * u),
    0.2 * sin(PI * u ** 0.72) + 0.05 * u - 0.05 * l,
    (v - 0.5) * 1.42,
  ];
  const hubs = Array.from({ length: 9 }, (_, i) => dir(i, 9).map((v, k) => v * (k ? 0.86 : 1.18)));
  const hook = (u) => {
    if (u < 0.7) {
      const a = ((172 - (228 * u) / 0.7) * PI) / 180;
      return [0.42 * cos(a), 0.42 + 0.42 * sin(a)];
    }
    const f = (u - 0.7) / 0.3,
      g = 1 - f;
    return [g * g * 0.235 + 0.04 * g * f, g * g * 0.07 - 0.12 * g * f - 0.4 * f * f];
  };
  const tube = (at, r) => () => {
    const u = rnd(),
      a = rnd() * TAU,
      [x, y] = at(u),
      [p, q] = at(min(1, u + 0.01)),
      [m, n] = at(max(0, u - 0.01)),
      t = Math.atan2(q - n, p - m),
      N = [-cos(a) * sin(t), cos(a) * cos(t), sin(a)];
    return [x + r * N[0], y + r * N[1], r * N[2], lit(N) * (N[2] < -0.3 ? 0.5 : 1)];
  };

  /* A flat panel with round corners: at(t) walks its edge, edge and face fill it with dots. */
  const panel = (c, w, h, r) => {
    const a = 2 * (w - r),
      b = 2 * (h - r),
      q = (PI * r) / 2,
      L = 2 * (a + b) + 4 * q;
    const at = (t) => {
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
        (z, l, s = 1) =>
        () => {
          const [x, y] = at(rnd());
          return [
            c[0] + x + spread(0.014),
            c[1] + y + spread(0.014),
            c[2] + z + spread(0.014),
            l,
            s,
          ];
        },
      face: (z, l) => () => [c[0] + spread(2 * w - r), c[1] + spread(2 * h - r), c[2] + z, l],
    };
  };
  const smallBook = (c, k) => (i) => {
    const s = i % 2 ? 1 : -1,
      e = i % 5;
    let p, l;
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
  const answers = (c, w, gap) => (i) => {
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

  const OBJECTS = {
    orb: {
      name: "Orb",
      action: "Start",
      says: "groundly start",
      spin: 1,
      pitch: 0.15,
      build: fill([[1, ball([0, 0, 0], 1)]]),
    },
    book: {
      span: 1.38,
      name: "Book",
      action: "Index",
      says: "groundly index apd ~/Courses/parallel-algorithms",
      pitch: 0.82,
      build: fill([
        [
          0.62,
          (i) => {
            const s = i % 2 ? 1 : -1,
              l = floor(rnd() * 13);
            let u = 0.12 + rnd() * (l ? (l % 5 === 4 ? 0.44 : 0.76) : 0.42);
            if (s < 0) u = 0.98 - u;
            return [...leaf(s, u, 0.1 + l * 0.066 + spread(l ? 0.012 : 0.024)), l ? 0.78 : 1];
          },
        ],
        [0.14, (i) => [...leaf(i % 2 ? 1 : -1, rnd(), rnd()), 0.16]],
        [
          0.24,
          (i) => {
            const s = i % 2 ? 1 : -1,
              l = floor(rnd() * 5),
              e = rnd();
            return [
              ...(e < 0.45
                ? leaf(s, rnd(), 1, l)
                : e < 0.62
                  ? leaf(s, rnd(), 0, l)
                  : leaf(s, 1, rnd(), l)),
              0.8 - 0.1 * l,
            ];
          },
        ],
      ]),
    },
    rows: {
      span: 1.1,
      name: "Ranked rows",
      action: "Search",
      says: "“Who gets the next chunk of work?”",
      pitch: 0.1,
      build: fill([
        [
          1,
          () => {
            const w = [2.1, 1.62, 1.28, 0.92, 0.6],
              k = pick([0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 3, 4]),
              a = rnd() * TAU,
              r = 0.105,
              N = [0, cos(a), sin(a)];
            return [
              -1.05 + rnd() * w[k],
              0.78 - k * 0.39 + r * N[1],
              r * N[2],
              lit(N, 0.16) * (k ? 0.95 : 1.3),
              k ? 1.05 : 1.2,
            ];
          },
        ],
      ]),
    },
    "connect-bridge": {
      span: 1.85,
      name: "Bridge",
      action: "Connect an agent",
      says: "claude mcp add --scope user groundly -- groundly mcp",
      pitch: 0.12,
      agent: 1,
      build: (n, who) => {
        const L = [-1.12, 0, 0],
          A = [1.2, 0, 0],
          r = who === "orb" ? 0.44 : 0.5,
          a = [-0.5, 0.1, 0],
          b = [0.7, 0.1, 0];
        return fill([
          [0.38, ball(L, 0.66)],
          ...agent(who, A, r, 0.34),
          [0.15, sheets(arc(a, b, 0.24), 9, 0.11)],
          [0.09, beads(arc([0.7, -0.1, 0], [-0.5, -0.1, 0], -0.24), 8, 0.11)],
          [0.02, ring([-0.45, 0, 0], 0.2, "x", 0.9)],
          [0.02, ring([0.68, 0, 0], 0.2, "x", 0.9)],
        ])(n);
      },
    },
    "connect-plug": {
      span: 1.85,
      name: "Plug",
      action: "Connect an agent",
      says: "claude mcp add --scope user groundly -- groundly mcp",
      pitch: 0.16,
      agent: 1,
      build: (n, who) => {
        // One cycle: the plug draws back, slides home, then passages run out along the cable and questions run back.
        const slide = (u) =>
            -0.24 * (u < 0.1 ? 1 - soft(u / 0.1) : u < 0.26 ? 0 : soft((u - 0.26) / 0.1)),
          moving = (f) => (i, m) => {
            const p = f(i, m);
            return {
              path: (u) => [slide(u), 0, 0],
              u: 0,
              speed: 0.07,
              off: p.slice(0, 3),
              b: p[3],
              size: 1,
            };
          };
        const cable = (v, u) => {
            const x = 0.12 + slide(u);
            return [x + ((who === "orb" ? 0.84 : 0.71) - x) * v, -0.34 * sin(PI * v), 0];
          },
          wire = () => {
            const v = rnd(),
              a = rnd() * TAU;
            return {
              path: (u) => cable(v, u),
              u: 0,
              speed: 0.07,
              off: [0, 0.024 * cos(a), 0.024 * sin(a)],
              b: 0.5 + 0.35 * cos(a),
              size: 1,
            };
          };
        const signal = (dots, start, back) => (i) => {
          const k = i % 4,
            d = dots(floor(i / 4));
          return {
            path: (u) => {
              const v = max(0, min(1, (u - start - k * 0.035) / 0.2));
              return cable(back ? 1 - v : v, u);
            },
            u: 0,
            speed: 0.07,
            off: d,
            b: 1,
            size: 1.15,
          };
        };
        return fill([
          [0.37, ball([-1.16, 0, 0], 0.66)],
          ...agent(who, [1.24, 0, 0], who === "orb" ? 0.42 : 0.48, 0.34),
          [0.03, ring([-0.52, 0, 0], 0.24, "x", 1)],
          [
            0.05,
            moving((i) => {
              const s = i % 2 ? 0.085 : -0.085;
              return [-0.42 + rnd() * 0.22, s + spread(0.034), spread(0.034), 1];
            }),
          ],
          [0.14, moving(barrel([-0.2, 0, 0]))],
          [0.05, wire],
          [0.03, signal(sheet, 0.4)],
          [0.03, signal(bead, 0.7, 1)],
        ])(n);
      },
    },
    map: {
      span: 1.4,
      name: "Topic map",
      action: "Map",
      says: "“Map the topics in apd”",
      spin: 1,
      pitch: 0.12,
      build: fill([
        [
          1,
          (i) => {
            const h = hubs[i % 9],
              k = rnd(),
              d = dir(floor(rnd() * 5), 5),
              l = h.map((v, j) => v + d[j] * 0.34);
            if (k < 0.34) return ball(h, 0.12)(floor(rnd() * 110), 110);
            if (k < 0.66) return ball(l, 0.048)(floor(rnd() * 30), 30);
            const own = k < 0.86;
            return [...mix(h, own ? l : hubs[(i + pick([1, 2])) % 9], rnd()), own ? 0.5 : 0.28];
          },
        ],
      ]),
    },
    question: {
      name: "Question mark",
      action: "Test",
      says: "“Write questions on the schedule clause”",
      pitch: 0.05,
      build: fill([
        [0.84, tube(hook, 0.125)],
        [0.16, ball([0, -0.82, 0], 0.16)],
      ]),
    },
    check: {
      name: "Check mark",
      action: "Master a topic",
      says: "9 of the last 10 answers correct",
      pitch: 0.06,
      build: fill([
        [
          0.52,
          (i, n) => {
            const a = rnd() * TAU,
              b = rnd() * TAU,
              N = [cos(b) * cos(a), cos(b) * sin(a), sin(b)],
              r = 0.055;
            return [0.92 * cos(a) + r * N[0], 0.92 * sin(a) + r * N[1], r * N[2], lit(N) * 0.75];
          },
        ],
        [
          0.48,
          tube(
            (u) =>
              u < 0.36
                ? [-0.44 + (0.3 / 0.36) * u, -0.02 - (0.32 / 0.36) * u]
                : [-0.14 + (0.6 * (u - 0.36)) / 0.64, -0.34 + (0.72 * (u - 0.36)) / 0.64],
            0.095,
          ),
        ],
      ]),
    },
    "sandbox-box": {
      span: 2.05,
      name: "Box",
      action: "Sandbox an agent",
      says: "The agent runs sealed off, with one door to Groundly",
      pitch: 0.24,
      turn: -0.42,
      agent: 1,
      build: (n, who) => {
        const C = [0.72, 0, 0],
          h = 0.74,
          X = C[0] - h,
          V = (x, y, z) => [C[0] + x * h, y * h, z * h],
          S = [-1, 1],
          edges = [];
        S.forEach((a) =>
          S.forEach((b) =>
            edges.push(
              [V(-1, a, b), V(1, a, b)],
              [V(a, -1, b), V(a, 1, b)],
              [V(a, b, -1), V(a, b, 1)],
            ),
          ),
        );
        const wall = (i) => {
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
          stray = (i) => {
            const d = dir(i % 14, 14),
              to = V(...d.map((v) => max(-1, min(1, v * 1.5))));
            return {
              path: (u) => mix(C, to, 0.45 + 0.52 * abs(1 - 2 * u)),
              u: (i % 14) / 14,
              speed: 0.16,
              off: [spread(0.03), spread(0.03), spread(0.03)],
              b: 0.5,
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
    },
    "sandbox-dome": {
      span: 2.05,
      name: "Dome",
      action: "Sandbox an agent",
      says: "The agent runs sealed off, with one door to Groundly",
      pitch: 0.22,
      turn: -0.42,
      agent: 1,
      build: (n, who) => {
        const C = [0.72, -0.14, 0],
          R = 0.86,
          y0 = -0.62,
          X = C[0] - R,
          H = 1.32;
        const shell = (i) => {
          const a = rnd() * TAU,
            v = i % 5 < 2 ? pick([0.2, 0.4, 0.6, 0.8]) : rnd(),
            w = cos((v * PI) / 2),
            d = [w * cos(a), sin((v * PI) / 2), w * sin(a)],
            rib = i % 5 < 2;
          return [
            C[0] + R * d[0],
            y0 + H * d[1],
            R * d[2],
            (rib ? 0.42 : 0.14) + 0.75 * max(0, lit(d, 0) - 0.55),
          ];
        };
        const door = (i) => {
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
    },
    // The server box holds Core and its seven modules. The model box holds the reader, the embedder and the reranker.
    boxes: {
      span: 1.95,
      name: "Joined boxes",
      action: "Architecture",
      says: "One server, one model process, one private link",
      pitch: 0.24,
      turn: 0.3,
      build: (n) => {
        const A = [-1.08, 0, 0],
          B = [1.08, 0, 0],
          h = 0.62,
          S = [-1, 1],
          frame = (C) => {
            const V = (x, y, z) => [C[0] + x * h, y * h, z * h],
              e = [];
            S.forEach((a) =>
              S.forEach((b) =>
                e.push(
                  [V(-1, a, b), V(1, a, b)],
                  [V(a, -1, b), V(a, 1, b)],
                  [V(a, b, -1), V(a, b, 1)],
                ),
              ),
            );
            return (i, m) => line(...e[i % 12], 0.92, 0.012)(i, m);
          };
        const seven = (i, m) => {
            const a = ((i % 7) / 7) * TAU + 0.3;
            return ball([A[0] + 0.42 * cos(a), 0.42 * sin(a), 0], 0.075)(
              floor(i / 7),
              Math.ceil(m / 7),
            );
          },
          link = arc([A[0] + h, 0, 0], [B[0] - h, 0, 0], 0);
        return fill([
          [0.2, frame(A)],
          [0.2, frame(B)],
          [0.13, ball(A, 0.23)],
          [0.13, seven],
          [0.09, ball([B[0], 0.24, 0.1], 0.2)],
          [0.09, ball([B[0] - 0.26, -0.2, 0], 0.2)],
          [0.09, ball([B[0] + 0.26, -0.2, 0], 0.2)],
          [0.03, tube(link, 0.02)],
          [0.015, ring([A[0] + h, 0, 0], 0.12, "x", 1)],
          [0.015, ring([B[0] - h, 0, 0], 0.12, "x", 1)],
          [0.03, sheets(link, 3, 0.14)],
          [0.02, beads((u) => link(1 - u), 3, 0.14)],
        ])(n);
      },
    },
    "agent-play": {
      span: 1.32,
      name: "Play button",
      action: "Run the agent from Groundly",
      says: "One button on the page starts your own agent",
      pitch: 0.12,
      turn: 0.22,
      build: (n) => {
        // One cycle: the button is pressed, then the terminal writes four lines and clears.
        const C = [-0.12, 0.1, 0],
          w = 1.08,
          h = 0.78,
          P = panel(C, w, h, 0.1),
          B = [0.94, -0.62, 0.3],
          len = [1.32, 0.94, 1.5, 0.62];
        const press = (u) => [
            0,
            0,
            -0.12 * (u < 0.06 ? soft(u / 0.06) : 1 - soft((u - 0.06) / 0.08)),
          ],
          pressed = (f) => (i, m) => {
            const p = f(i, m);
            return { path: press, u: 0, speed: 0.1, off: p.slice(0, 3), b: p[3], size: p[4] || 1 };
          };
        const typed = (i) => {
          const k = i % 4,
            own = rnd(),
            y = C[1] + h * 0.32 - k * 0.27;
          return {
            path: (u) => [
              C[0] -
                w * 0.64 +
                len[k] *
                  min(own, soft((u - 0.14 - k * 0.15) / 0.15) * (1 - soft((u - 0.92) / 0.07))),
              y,
              0.03,
            ],
            u: 0,
            speed: 0.1,
            off: [0, spread(0.03), 0],
            b: 0.85,
            size: 1.05,
          };
        };
        const prompt = (i) => {
          const k = floor(i / 2) % 4,
            x = C[0] - w * 0.84,
            y = C[1] + h * 0.32 - k * 0.27;
          return line([x, y + (i % 2 ? 0.055 : -0.055), 0.03], [x + 0.075, y, 0.03], 1, 0.012)(i);
        };
        const triangle = () => {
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
          [0.12, pressed((i) => ring([B[0], B[1], B[2] + 0.04 * (i % 2)], 0.36, "z", 1, 0.02)())],
          [0.02, pressed(ring([B[0], B[1], B[2] - 0.06], 0.36, "z", 0.4))],
        ])(n);
      },
    },
    "agent-talk": {
      span: 1.32,
      name: "Speech bubbles",
      action: "Run the agent from Groundly",
      says: "One button on the page starts your own agent",
      pitch: 0.1,
      turn: -0.16,
      build: (n) => {
        // The orb asks from the back bubble. The agent answers from the front one.
        const A = [-0.3, 0.5, -0.16],
          B = [0.32, -0.42, 0.2],
          a = panel(A, 0.92, 0.4, 0.2),
          b = panel(B, 0.92, 0.4, 0.2);
        const tail = (c, s) => {
          const y = c[1] - 0.4,
            z = c[2] + 0.04;
          return (i, m) =>
            i % 2
              ? line([c[0] + s * 0.56, y, z], [c[0] + s * 0.78, y - 0.24, z], 0.95)(i, m)
              : line([c[0] + s * 0.78, y - 0.24, z], [c[0] + s * 0.34, y, z], 0.95)(i, m);
        };
        const text = (i) => {
          const k = i % 2;
          return [
            A[0] - 0.2 + rnd() * (k ? 0.62 : 0.92),
            A[1] + (k ? -0.1 : 0.1) + spread(0.026),
            A[2] + 0.05,
            0.8,
          ];
        };
        const x = B[0] - 0.62,
          chev = (i) =>
            line(
              [x, B[1] + (i % 2 ? 0.13 : -0.13), B[2] + 0.06],
              [x + 0.17, B[1], B[2] + 0.06],
              1,
              0.03,
              1.15,
            )(i);
        const dots = (i) => {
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
            off: d.map((v) => v * 0.075),
            b: lit(d) + 0.15,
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
    },
    "phone-screen": {
      span: 0.92,
      name: "Phone",
      action: "Study from your phone",
      says: "Pair a phone once, over your own private network",
      pitch: 0.06,
      turn: -0.42,
      build: (n) => {
        const P = panel([0, 0, 0], 0.56, 1.08, 0.15),
          S = panel([0, 0, 0], 0.49, 1.01, 0.1);
        return fill([
          [0.2, P.edge(0.07, 1)],
          [0.13, P.edge(-0.07, 0.5)],
          [
            0.07,
            (i) => {
              const p = P.edge(0, 0.35)();
              p[2] = spread(0.14);
              return p;
            },
          ],
          [0.06, S.edge(0.075, 0.4)],
          [0.02, line([-0.12, 0.92, 0.08], [0.12, 0.92, 0.08], 1, 0.03, 1.1)],
          [0.07, S.face(0.06, 0.12)],
          [
            0.27,
            (i, m) => {
              const p = ball([0, 0.4, 0], 0.33)(i, m);
              p[2] = 0.1 + p[2] * 0.35;
              return p;
            },
          ],
          [0.18, answers([0, -0.2, 0.09], 0.36, 0.2)],
        ])(n);
      },
    },
    "phone-link": {
      span: 1.75,
      name: "Phone and orb",
      action: "Study from your phone",
      says: "Pair a phone once, over your own private network",
      pitch: 0.12,
      turn: -0.2,
      build: (n) => {
        // Ripples leave the orb, and each finished answer travels back to it.
        const O = [-1.02, 0, 0],
          F = [1.12, 0, 0],
          P = panel(F, 0.44, 0.84, 0.12);
        const wave = (i) => {
          const a = ((rnd() * 2 - 1) * 34 * PI) / 180;
          return {
            path: (u) => {
              const r = 0.86 + 0.72 * u;
              return [O[0] + r * cos(a), r * sin(a) + 0.06, 0];
            },
            u: (i % 3) / 3,
            speed: 0.16,
            off: [spread(0.012), spread(0.012), spread(0.02)],
            b: 0.75,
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
            (i) =>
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
    },
    "share-plane": {
      span: 1.3,
      name: "Paper plane",
      action: "Share a course",
      says: "groundly export apd",
      pitch: 0.5,
      turn: -0.3,
      build: (n) => {
        // Folded from a ruled page: two wings and a keel, with a dotted trail behind.
        const tip = (26 * PI) / 180,
          V = ([x, y, z]) => [
            x * cos(tip) - y * sin(tip) + 0.16,
            x * sin(tip) + y * cos(tip) + 0.1,
            z,
          ];
        const nose = V([1.12, 0, 0]),
          wing = (s) => V([-0.8, 0.16, s * 0.84]),
          fold = (s) => V([-0.74, 0.03, s * 0.15]),
          keel = V([-0.6, -0.34, 0]);
        const sheet3 = (a, b, c, l) => () => {
          const ruled = rnd() < 0.8,
            v = ruled ? (floor(rnd() * 11) + 0.5) / 11 : rnd(),
            u = 1 - rnd() * 0.97,
            p = mix(b, c, v);
          return [...mix(a, p, u ** 0.6), l * (ruled ? 1 : 0.4)];
        }; // rules run from the nose to the back edge
        const trail = (u) => {
          const g = u * 1.25;
          return [-0.66 - 0.75 * g, -0.44 - 0.28 * g + 0.16 * sin(g * 4.6), 0.22 * sin(g * 3)];
        };
        const f = [wing(1), wing(-1), fold(1), fold(-1)];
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
                off: dir(floor(i / 14) % 16, 16).map((v) => v * 0.024),
                b: 0.7,
                size: 0.95,
              };
            },
          ],
        ])(n);
      },
    },
    "share-copies": {
      span: 1.7,
      name: "One book, many",
      action: "Share a course",
      says: "groundly export apd",
      pitch: 0.12,
      turn: -0.1,
      build: (n) => {
        const A = [-0.86, 0, 0],
          to = [
            [1.02, 0.82, -0.1],
            [1.24, 0, 0.1],
            [1.02, -0.82, -0.1],
          ];
        return fill([
          [0.42, smallBook(A, 0.78)],
          ...to.map((c) => [0.145, smallBook(c, 0.34)]),
          [
            0.12,
            (i, m) =>
              sheets(
                arc([-0.1, to[i % 3][1] * 0.12, 0.1], [to[i % 3][0] - 0.42, to[i % 3][1], 0], 0.1),
                4,
                0.13,
              )(floor(i / 3), m),
          ],
        ])(n);
      },
    },
    pipeline: {
      span: 2.12,
      name: "Pipeline",
      action: "Swap one stage",
      says: "Read, split, combine, rerank",
      pitch: 0.1,
      turn: 0.08,
      build: (n) => {
        // Four stages in a row. The first and third slide out so a spare can take their place, then slide back.
        const X = (k) => (k - 1.5) * 1.06,
          h = 0.36,
          S = [-1, 1],
          gap = 1.02,
          edges = [];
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
        const v3 = (i) => (edges[i % 12].some((v) => v[2] < 0) ? 0.5 : 1),
          cube = (x, y, l) => (i, m) =>
            line(
              ...edges[i % 12].map((v) => [x + v[0] * h, y + v[1] * h, v[2] * 0.15]),
              v3(i) * l,
              0.012,
              1.1,
            )(i, m);
        const bars =
          (x, y, w, l = 1) =>
          (i) => {
            const k = i % w.length;
            return [
              x - 0.2 + rnd() * 0.4 * w[k],
              y + 0.19 - (k * 0.38) / (w.length - 1) + spread(0.02),
              spread(0.02),
              l,
            ];
          };
        const slide = (at, u) => -gap * (soft((u - at) / 0.09) - soft((u - at - 0.42) / 0.09)),
          column = (at, f) => (i, m) => {
            const p = f(i, m);
            return {
              path: (u) => [0, slide(at, u), 0],
              u: 0,
              speed: 0.085,
              off: p.slice(0, 3),
              b: p[3],
              size: p[4] || 1,
            };
          };
        const merge = (x, y) => (i) =>
          line([x - 0.2, y + ((i % 3) - 1) * 0.18, 0], [x + 0.02, y, 0], 0.85, 0.012)(i);
        const flow = (i) => {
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
            b: 1,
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
                p = [X(1) + (k - 1) * 0.16, (rnd() - 0.5) * 0.38, spread(0.02), 1];
              p[0] += spread(0.07);
              return p;
            },
          ],
          [0.03, column(0.5, merge(X(2), 0))],
          [0.02, column(0.5, ball([X(2) + 0.1, 0, 0], 0.08))],
          [0.04, column(0.5, ring([X(2), gap, 0], 0.17, "z", 1, 0.03))],
          [0.035, bars(X(3), 0, [1, 0.74, 0.5, 0.28])],
          [0.06, flow],
        ])(n);
      },
    },
    scan: {
      span: 1.22,
      name: "Scanned page",
      action: "Read a scan",
      says: "A picture of a page becomes text",
      pitch: 0.1,
      turn: -0.3,
      build: (n) => {
        // Each line is scattered until the bright bar has passed it.
        const w = 0.74,
          h = 1.02,
          P = panel([0, 0, 0], w, h, 0.06),
          rows = [0.62, 0.9, 0.84, 0.96, 0.7, 0, 0.92, 0.86, 0.98, 0.5],
          Y = (k) => 0.72 - k * 0.165;
        const bar = (u) => h * (1 - 2 * (soft((u - 0.04) / 0.56) - soft((u - 0.88) / 0.1))),
          beam = (i) => ({
            path: (u) => [0, bar(u), 0.1],
            u: 0,
            speed: 0.09,
            off: [spread(2 * w + 0.3), spread(0.022), spread(0.02)],
            b: 1,
            size: 1.15,
          });
        const text = () => {
          let k;
          do k = floor(rnd() * rows.length);
          while (!rows[k]);
          const y = Y(k),
            x = -w * 0.82 + rnd() * rows[k] * w * 1.64,
            a = [spread(0.13), spread(0.19)],
            t = spread(k ? 0.026 : 0.06);
          return {
            path: (u) => {
              const f = soft((y - bar(u)) / 0.12);
              return [x + a[0] * (1 - f), y + t + a[1] * (1 - f), 0.02];
            },
            u: 0,
            speed: 0.09,
            off: [0, 0, 0],
            b: k ? 0.8 : 1,
            size: 1,
          };
        };
        return fill([
          [0.2, P.edge(0.03, 1)],
          [0.08, P.edge(-0.04, 0.4)],
          [0.07, P.face(0, 0.12)],
          [0.54, text],
          [0.11, beam],
        ])(n);
      },
    },
    memory: {
      span: 1.72,
      name: "Memory",
      action: "Learn a course",
      says: "A model trained on the course, beside search",
      pitch: 0.14,
      turn: -0.3,
      build: (n) => {
        // Pages from the book are absorbed by a folded, brain-like shape.
        const C = [0.72, 0.06, 0],
          fold = (i, m) => {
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
              max(0.05, (0.12 + 0.95 * soft(g * 1.5 + 0.5)) * (0.45 + 0.7 * max(0, lit(d, 0)))) *
                (d[2] < -0.25 ? 0.4 : 1),
              g > 0.2 ? 1.12 : 0.9,
            ];
          };
        const stem = (i) => {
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
    },
  };

  const DOT = "#e7eaee";
  class Swarm {
    constructor(
      canvas,
      {
        object = "orb",
        agent = "orb",
        count = 2600,
        frame = () => ({ x: 0.5, y: 0.5, w: 0.44, h: 0.37 }),
        still = matchMedia("(prefers-reduced-motion: reduce)").matches,
      } = {},
    ) {
      Object.assign(this, {
        canvas,
        ctx: canvas.getContext("2d"),
        count,
        frame,
        still,
        t: 2,
        p: 1,
        last: 0,
        busy: false,
        seen: true,
        paused: still,
        cache: {},
      });
      this.delay = Array.from({ length: count }, (_, i) => (i * 0.6180339) % 1);
      this.order = Array.from({ length: count }, (_, i) => i).sort(
        (a, b) => ((a * 0.7548776) % 1) - ((b * 0.7548776) % 1),
      );
      this.dot = document.createElement("canvas");
      this.dot.width = this.dot.height = 16;
      const d = this.dot.getContext("2d");
      d.fillStyle = DOT;
      d.arc(8, 8, 7, 0, TAU);
      d.fill();
      this.from = this.to = this.get(object, agent);
      this.sizes = new ResizeObserver(() => this.wake());
      this.sizes.observe(canvas);
      this.sight = new IntersectionObserver((e) => {
        this.seen = e[e.length - 1].isIntersecting;
        if (this.seen) this.wake();
      });
      this.sight.observe(canvas);
    }
    get(id, who) {
      const o = OBJECTS[id],
        key = o.agent ? id + who : id;
      if (!this.cache[key]) {
        seed = 7;
        const pts = o.build(this.count, who);
        this.cache[key] = { o, pts: this.order.map((i) => pts[i]) };
      }
      return this.cache[key];
    }
    show(id, who = "orb") {
      this.held = false;
      this.from = this.p < 0.5 ? this.from : this.to;
      this.to = this.get(id, who);
      this.p = this.still ? 1 : 0;
      this.wake();
    }
    /* Morph under someone else's control, such as scrolling. */
    scrub(a, b, p, who = "orb") {
      this.from = this.get(a, who);
      this.to = this.get(b, who);
      this.p = p;
      this.held = true;
      this.wake();
    }
    pause(on) {
      this.paused = on;
      this.wake();
    }
    place({ o, pts }, i) {
      let q = pts[i];
      if (q.path) {
        const u = (((q.u + this.t * q.speed) % 1) + 1) % 1,
          c = q.path(u);
        q = [c[0] + q.off[0], c[1] + q.off[1], c[2] + q.off[2], q.b, q.size];
      }
      const y = o.spin ? this.t * 0.12 : 0.2 * sin(this.t * 0.45) + (o.turn || 0),
        P = o.pitch,
        X = q[0] * cos(y) + q[2] * sin(y),
        Z = q[2] * cos(y) - q[0] * sin(y);
      return [X, q[1] * cos(P) - Z * sin(P), q[1] * sin(P) + Z * cos(P), q[3], q[4] || 1];
    }
    draw() {
      const { canvas, ctx, from, to, p } = this,
        W = canvas.clientWidth,
        H = canvas.clientHeight,
        dpr = min(2, devicePixelRatio || 1);
      if (!W) return;
      if (canvas.width !== floor(W * dpr) || canvas.height !== floor(H * dpr)) {
        canvas.width = floor(W * dpr);
        canvas.height = floor(H * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const f = this.frame(),
        size = ({ o }) => min(H * f.h, (W * f.w) / (o.span || 1)),
        k = size(from) + (size(to) - size(from)) * p,
        base = max(1.25, min(2.5, k / 62)) * sqrt(2600 / this.count) ** 0.5;
      for (let i = 0; i < this.count; i++) {
        let g = max(0, min(1, p * 1.4 - this.delay[i] * 0.4));
        g = g * g * (3 - 2 * g);
        let q = g < 1 ? this.place(from, i) : this.place(to, i);
        if (g > 0 && g < 1) {
          const b = this.place(to, i),
            w = sin(PI * g) * 0.24,
            h = this.delay[i] * TAU + g * 3;
          q = mix(q, b, g);
          q[0] += w * cos(h);
          q[1] += w * sin(h);
        }
        const s = 1 / (1 - 0.2 * q[2]),
          d = base * s * s * q[4];
        ctx.globalAlpha = max(0.02, min(1, q[3]));
        ctx.drawImage(
          this.dot,
          W * f.x + q[0] * k * s - d / 2,
          H * f.y - q[1] * k * s - d / 2,
          d,
          d,
        );
      }
      ctx.globalAlpha = 1;
    }
    wake() {
      if (!this.busy && this.seen) {
        this.busy = true;
        requestAnimationFrame((n) => {
          this.busy = false;
          const dt = min(0.05, (n - this.last) / 1000);
          this.last = n;
          if (!this.paused) this.t += dt;
          const morph = !this.held && this.p < 1;
          if (morph) this.p = min(1, this.p + dt / 1.3);
          this.draw();
          if (!this.paused || morph) this.wake();
        });
      }
    }
  }
  Object.assign(window, {
    Swarm,
    SWARM_OBJECTS: OBJECTS,
    SWARM_AGENTS: { orb: "Orb", terminal: "Terminal", helper: "Helper" },
  });
})();
