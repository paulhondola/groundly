import { spread, ball, line, fill, panel, answers, type SwarmObject } from "../dots.ts";

export const phoneScreen: SwarmObject = {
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
        () => {
          const [x, y, , light, size] = P.edge(0, 0.35)();
          return [x, y, spread(0.14), light, size];
        },
      ],
      [0.06, S.edge(0.075, 0.4)],
      [0.02, line([-0.12, 0.92, 0.08], [0.12, 0.92, 0.08], 1, 0.03, 1.1)],
      [0.07, S.face(0.06, 0.12)],
      [
        0.27,
        (i, m) => {
          const [x, y, z, light] = ball([0, 0.4, 0], 0.33)(i, m);
          return [x, y, 0.1 + z * 0.35, light];
        },
      ],
      [0.18, answers([0, -0.2, 0.09], 0.36, 0.2)],
    ])(n);
  },
};
