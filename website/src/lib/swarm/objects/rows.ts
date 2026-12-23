import { TAU, rnd, pick, lit, fill, type SwarmObject, type Vec } from "../dots.ts";

const { sin, cos } = Math;

export const rows: SwarmObject = {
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
          N: Vec = [0, cos(a), sin(a)];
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
};
