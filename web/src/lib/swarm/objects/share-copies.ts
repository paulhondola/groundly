import { fill, sheets, arc, smallBook, type SwarmObject, type Part, type Vec } from "../dots.ts";

const { floor } = Math;

export const shareCopies: SwarmObject = {
  span: 1.7,
  name: "One book, many",
  action: "Share a course",
  says: "groundly export apd",
  pitch: 0.12,
  turn: -0.1,
  build: (n) => {
    const A: Vec = [-0.86, 0, 0],
      to: Vec[] = [
        [1.02, 0.82, -0.1],
        [1.24, 0, 0.1],
        [1.02, -0.82, -0.1],
      ];
    return fill([
      [0.42, smallBook(A, 0.78)],
      ...to.map((c): [number, Part] => [0.145, smallBook(c, 0.34)]),
      [
        0.12,
        (i) =>
          sheets(
            arc([-0.1, to[i % 3][1] * 0.12, 0.1], [to[i % 3][0] - 0.42, to[i % 3][1], 0], 0.1),
            4,
            0.13,
          )(floor(i / 3)),
      ],
    ])(n);
  },
};
