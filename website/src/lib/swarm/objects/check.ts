import { TAU, rnd, lit, fill, tube, type SwarmObject, type Vec } from "../dots.ts";

const { sin, cos } = Math;

export const check: SwarmObject = {
  name: "Check mark",
  action: "Master a topic",
  says: "9 of the last 10 answers correct",
  pitch: 0.06,
  build: fill([
    [
      0.52,
      () => {
        const a = rnd() * TAU,
          b = rnd() * TAU,
          N: Vec = [cos(b) * cos(a), cos(b) * sin(a), sin(b)],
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
};
