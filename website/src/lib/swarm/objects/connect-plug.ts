import { ease } from "#lib/maths.ts";

import { agent } from "../agents.ts";
import {
  TAU,
  rnd,
  spread,
  ball,
  ring,
  fill,
  sheet,
  bead,
  barrel,
  type SwarmObject,
  type MovingDot,
  type StillDot,
  type Vec,
} from "../dots.ts";

const { sin, cos, floor, min, max, PI } = Math;

export const connectPlug: SwarmObject = {
  span: 1.85,
  name: "Plug",
  action: "Connect an agent",
  says: "claude mcp add --scope user groundly -- groundly mcp",
  pitch: 0.16,
  agent: true,
  build: (n, who) => {
    // One cycle: the plug draws back, slides home, then passages run out along the cable and questions run back.
    const slide = (u: number) =>
        -0.24 * (u < 0.1 ? 1 - ease(u / 0.1) : u < 0.26 ? 0 : ease((u - 0.26) / 0.1)),
      moving =
        (f: (i: number, m: number) => StillDot) =>
        (i: number, m: number): MovingDot => {
          const p = f(i, m);
          return {
            path: (u) => [slide(u), 0, 0],
            u: 0,
            speed: 0.07,
            off: [p[0], p[1], p[2]],
            light: p[3],
            size: 1,
          };
        };
    const cable = (v: number, u: number): Vec => {
        const x = 0.12 + slide(u);
        return [x + ((who === "orb" ? 0.84 : 0.71) - x) * v, -0.34 * sin(PI * v), 0];
      },
      wire = (): MovingDot => {
        const v = rnd(),
          a = rnd() * TAU;
        return {
          path: (u) => cable(v, u),
          u: 0,
          speed: 0.07,
          off: [0, 0.024 * cos(a), 0.024 * sin(a)],
          light: 0.5 + 0.35 * cos(a),
          size: 1,
        };
      };
    const signal =
      (dots: (j: number) => Vec, start: number, back?: boolean) =>
      (i: number): MovingDot => {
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
          light: 1,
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
      [0.03, signal(bead, 0.7, true)],
    ])(n);
  },
};
