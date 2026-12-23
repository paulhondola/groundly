import { ease } from "#lib/maths.ts";

import { rnd, spread, fill, panel, type SwarmObject, type MovingDot } from "../dots.ts";

const { floor } = Math;

export const scan: SwarmObject = {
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
      Y = (k: number) => 0.72 - k * 0.165;
    const bar = (u: number) => h * (1 - 2 * (ease((u - 0.04) / 0.56) - ease((u - 0.88) / 0.1))),
      beam = (): MovingDot => ({
        path: (u) => [0, bar(u), 0.1],
        u: 0,
        speed: 0.09,
        off: [spread(2 * w + 0.3), spread(0.022), spread(0.02)],
        light: 1,
        size: 1.15,
      });
    const text = (): MovingDot => {
      let k;
      do k = floor(rnd() * rows.length);
      while (!rows[k]);
      const y = Y(k),
        x = -w * 0.82 + rnd() * rows[k] * w * 1.64,
        a = [spread(0.13), spread(0.19)],
        t = spread(k ? 0.026 : 0.06);
      return {
        path: (u) => {
          const f = ease((y - bar(u)) / 0.12);
          return [x + a[0] * (1 - f), y + t + a[1] * (1 - f), 0.02];
        },
        u: 0,
        speed: 0.09,
        off: [0, 0, 0],
        light: k ? 0.8 : 1,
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
};
