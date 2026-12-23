import { ball, fill, type SwarmObject } from "../dots.ts";

export const orb: SwarmObject = {
  name: "Orb",
  action: "Start",
  says: "groundly start",
  spin: true,
  pitch: 0.15,
  build: fill([[1, ball([0, 0, 0], 1)]]),
};
