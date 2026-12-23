import { rnd, pick, mixVec, dir, ball, fill, type SwarmObject, type Vec } from "../dots.ts";

const { floor } = Math;

const hubs = Array.from({ length: 9 }, (_, i): Vec => {
  const [x, y, z] = dir(i, 9);
  return [x * 1.18, y * 0.86, z * 0.86];
});

export const map: SwarmObject = {
  span: 1.4,
  name: "Topic map",
  action: "Map",
  says: "“Map the topics in apd”",
  spin: true,
  pitch: 0.12,
  build: fill([
    [
      1,
      (i) => {
        const h = hubs[i % 9],
          k = rnd(),
          d = dir(floor(rnd() * 5), 5),
          l: Vec = [h[0] + d[0] * 0.34, h[1] + d[1] * 0.34, h[2] + d[2] * 0.34];
        if (k < 0.34) return ball(h, 0.12)(floor(rnd() * 110), 110);
        if (k < 0.66) return ball(l, 0.048)(floor(rnd() * 30), 30);
        const own = k < 0.86;
        return [...mixVec(h, own ? l : hubs[(i + pick([1, 2])) % 9], rnd()), own ? 0.5 : 0.28];
      },
    ],
  ]),
};
