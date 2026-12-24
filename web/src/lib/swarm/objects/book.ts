import { rnd, spread, fill, leaf, type SwarmObject } from "../dots.ts";

const { floor } = Math;

export const book: SwarmObject = {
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
};
