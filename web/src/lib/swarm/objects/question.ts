import { ball, fill, hook, tube, type SwarmObject } from "../dots.ts";

export const question: SwarmObject = {
  name: "Question mark",
  action: "Test",
  says: "“Write questions on the schedule clause”",
  pitch: 0.05,
  build: fill([
    [0.84, tube(hook, 0.125)],
    [0.16, ball([0, -0.82, 0], 0.16)],
  ]),
};
