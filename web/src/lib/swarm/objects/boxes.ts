import {
  TAU,
  ball,
  line,
  ring,
  fill,
  sheets,
  beads,
  arc,
  tube,
  type SwarmObject,
  type Vec,
} from "../dots.ts";

const { sin, cos, floor } = Math;

// The server box holds Core and its seven modules. The model box holds the reader, the embedder and the reranker.
export const boxes: SwarmObject = {
  span: 1.95,
  name: "Joined boxes",
  action: "Architecture",
  says: "One server, one model process, one private link",
  pitch: 0.24,
  turn: 0.3,
  build: (n) => {
    const A: Vec = [-1.08, 0, 0],
      B: Vec = [1.08, 0, 0],
      h = 0.62,
      S = [-1, 1],
      frame = (C: Vec) => {
        const V = (x: number, y: number, z: number): Vec => [C[0] + x * h, y * h, z * h],
          e: [Vec, Vec][] = [];
        S.forEach((a) =>
          S.forEach((b) =>
            e.push([V(-1, a, b), V(1, a, b)], [V(a, -1, b), V(a, 1, b)], [V(a, b, -1), V(a, b, 1)]),
          ),
        );
        return (i: number, m: number) => line(...e[i % 12], 0.92, 0.012)(i, m);
      };
    const seven = (i: number, m: number) => {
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
};
