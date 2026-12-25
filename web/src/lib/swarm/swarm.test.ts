import { afterEach, beforeEach, expect, test, vi } from "vite-plus/test";

import recorded from "../../../recorded/swarm.json";
import { OBJECTS } from "./catalogue.ts";
import { Swarm } from "./swarm.ts";

let drawn: number[][];
let pending: Map<number, FrameRequestCallback>;
let requested: number;
let sight: (entries: { isIntersecting: boolean }[]) => void;
let disconnects: string[];

const context = {
  globalAlpha: 1,
  setTransform() {},
  clearRect() {},
  drawImage(_image: unknown, x: number, y: number, size: number) {
    drawn.push([x, y, size, this.globalAlpha]);
  },
};

function canvas(W: number, H: number, top = 0) {
  return {
    clientWidth: W,
    clientHeight: H,
    width: 0,
    height: 0,
    getContext: () => context,
    getBoundingClientRect: () => ({ left: 0, top }),
  } as unknown as HTMLCanvasElement;
}

/** Runs the frames asked for so far; whatever they ask for stays pending. */
function tick(now = 1000) {
  const due = [...pending.values()];
  pending.clear();
  for (const frame of due) frame(now);
}

beforeEach(() => {
  drawn = [];
  pending = new Map();
  requested = 0;
  disconnects = [];
  vi.stubGlobal("devicePixelRatio", 1);
  vi.stubGlobal("document", {
    createElement: () => ({ getContext: () => ({ arc() {}, fill() {} }) }),
  });
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "#e7eaee" }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {
        disconnects.push("size");
      }
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: typeof sight) {
        sight = callback;
      }
      observe() {}
      disconnect() {
        disconnects.push("sight");
      }
    },
  );
  vi.stubGlobal("requestAnimationFrame", (frame: FrameRequestCallback) => {
    pending.set(++requested, frame);
    return requested;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => pending.delete(id));
});

afterEach(() => vi.unstubAllGlobals());

test("draws every recorded frame", () => {
  const frames = {
    1440: { x: 0.73, y: 0.52, w: 0.245, h: 0.36 },
    375: { x: 0.5, y: 0.325, w: 0.44, h: 0.172 },
  };
  expect(recorded.frames.length).toBe(10);
  for (const { from, to, p, W, H, sum, dots } of recorded.frames) {
    const swarm = new Swarm(canvas(W, H), {
      object: OBJECTS.orb,
      count: 700,
      still: true,
      frame: () => frames[W as keyof typeof frames],
    });
    swarm.scrub(OBJECTS[from], OBJECTS[to], p, "terminal");
    drawn = [];
    swarm.draw();
    expect(drawn.length).toBe(700);
    sum.forEach((total, k) =>
      expect(drawn.reduce((all, dot) => all + Math.abs(dot[k]), 0)).toBeCloseTo(total, 3),
    );
    const sample = drawn.filter((_, i) => i % 35 === 0);
    dots.forEach((dot, i) => dot.forEach((v, k) => expect(sample[i][k]).toBeCloseTo(v, 3)));
    swarm.destroy();
  }
});

test("a swarm out of sight asks for no frame, and wakes when it comes back", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: false });
  swarm.pause(false);
  expect(pending.size).toBe(1);
  sight([{ isIntersecting: false }]);
  tick();
  expect(pending.size).toBe(0);
  swarm.pause(false);
  expect(pending.size).toBe(0);
  sight([{ isIntersecting: true }]);
  expect(pending.size).toBe(1);
});

test("destroy stops everything", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: false });
  swarm.pause(false);
  const late = [...pending.values()][0];
  swarm.destroy();
  expect(pending.size).toBe(0);
  expect(disconnects.sort()).toEqual(["sight", "size"]);
  const before = requested;
  late(2000);
  swarm.show(OBJECTS.book);
  swarm.scrub(OBJECTS.orb, OBJECTS.book, 0.5);
  swarm.pause(false);
  sight([{ isIntersecting: true }]);
  expect(drawn).toEqual([]);
  expect(requested).toBe(before);
});

/** Runs a frame every 60th of a second from the given time, and says which of them drew. */
function play(from: number, frames: number) {
  return Array.from({ length: frames }, (_, i) => {
    drawn = [];
    tick(from + (i * 1000) / 60);
    return drawn.length > 0;
  });
}

test("idle dots are drawn every other frame, and anything that happens in the next one", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: false });
  swarm.pause(false);
  expect(play(1000, 6)).toEqual([true, false, true, false, true, false]);
  const happens = [
    () => swarm.scrub(OBJECTS.orb, OBJECTS.book, 0.5),
    () => swarm.pause(false),
    () => sight([{ isIntersecting: true }]),
  ];
  for (const [i, happen] of happens.entries()) {
    expect(play(2000 + i * 1000, 1)).toEqual([true]);
    happen();
    expect(play(2010 + i * 1000, 2)).toEqual([true, false]);
  }
  swarm.show(OBJECTS.map);
  expect(play(6000, 6)).toEqual(Array(6).fill(true));
});

test("pausing after a skipped frame draws the picture last shown", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: false });
  swarm.pause(false);
  tick(1000);
  const shown = drawn;
  drawn = [];
  tick(1016);
  expect(drawn).toEqual([]);
  swarm.pause(true);
  tick(1033);
  expect(drawn).toEqual(shown);
});

test("reduced motion ends a change of object at once", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: true });
  swarm.show(OBJECTS.book);
  drawn = [];
  tick(1000);
  const book = drawn;
  drawn = [];
  swarm.calm(false);
  swarm.show(OBJECTS.orb);
  tick(1100);
  swarm.show(OBJECTS.book);
  drawn = [];
  swarm.calm(true);
  tick(1200);
  expect(drawn).toEqual(book);
  expect(pending.size).toBe(0);
});

/* The arrival. Fifty dots on a canvas of 400 by 300, where the orb's radius is about 111 px. */
const START = 1000;
/** The dots as last drawn: the middle, size and light of each. */
const centres = () => drawn.map(([x, y, size, light]) => [x + size / 2, y + size / 2, size, light]);
/** The furthest any dot is from its place in the other picture, in px. */
const furthest = (one: number[][], other: number[][]) =>
  Math.max(...one.map(([x, y], i) => Math.hypot(x - other[i][0], y - other[i][1])));
/** Two pictures may be a frame of the dots' own motion apart, because idle frames are skipped. */
const LANDED = 3;
/** Fifty dots in the window's top left corner, with the clock a new swarm starts at. */
const corner = { t: 2, dots: Array.from({ length: 50 }, () => [10, 20, 2, 0.5]).flat() };
const swarmOn = (on = canvas(400, 300)) =>
  new Swarm(on, { object: OBJECTS.orb, count: 50, still: false });

/** The picture the next frame draws, as frame number i. */
function frame(i: number) {
  drawn = [];
  tick(START + (i * 1000) / 60);
  expect(drawn.length).toBe(50); // an empty picture would pass every comparison
  return centres();
}

/** Runs that many frames and returns the last picture. */
function run(swarm: Swarm, frames: number) {
  play(START, frames - 1);
  swarm.pause(false); // so that the last frame isn't one an idle swarm skips
  return frame(frames - 1);
}

/** What a swarm without an arrival draws after as many frames. */
function plain(frames: number, on = canvas(400, 300), morph = 0) {
  const swarm = swarmOn(on);
  swarm.scrub(OBJECTS.orb, OBJECTS.book, morph);
  swarm.pause(false);
  const picture = run(swarm, frames);
  swarm.destroy();
  return picture;
}

test("the first picture is the dots handed over", () => {
  swarmOn().arrive(corner);
  for (const dot of frame(0)) [10, 20, 2, 0.5].forEach((v, k) => expect(dot[k]).toBeCloseTo(v, 3));
});

test("the dots arrive in 1.3 s", () => {
  for (const [frames, landed] of [
    [60, false],
    [90, true],
  ] as const) {
    const swarm = swarmOn();
    swarm.arrive(corner);
    const picture = run(swarm, frames);
    // Once they have landed, idle frames are skipped again.
    expect(play(START + 5000, 4).every(Boolean)).toBe(!landed);
    swarm.destroy();
    const away = furthest(picture, plain(frames));
    if (landed) expect(away).toBeLessThan(LANDED);
    else expect(away).toBeGreaterThan(20);
  }
});

test("dots already in place stay there", () => {
  const before = swarmOn();
  before.pause(false);
  let last = run(before, 300); // long enough for the orb to have turned away from where a new one starts
  const spots = before.where();
  before.destroy();
  const swarm = swarmOn();
  swarm.arrive(spots);
  for (let i = 0; i < 90; i++) {
    swarm.pause(false);
    const next = frame(i);
    expect(furthest(next, last)).toBeLessThan(LANDED);
    last = next;
  }
  swarm.destroy();
  expect(furthest(last, plain(390))).toBeLessThan(LANDED);
});

test("scrolling during the arrival causes no jump", () => {
  const swarm = swarmOn();
  swarm.scrub(OBJECTS.orb, OBJECTS.book, 0);
  swarm.arrive(corner);
  const last = run(swarm, 30);
  swarm.scrub(OBJECTS.orb, OBJECTS.book, 0.01);
  const next = frame(30);
  swarm.destroy();
  expect(furthest(next, last)).toBeLessThan(25);
  expect(furthest(next, plain(31, canvas(400, 300), 0.01))).toBeGreaterThan(25);
});

test("without places the dots start scattered around the shape", () => {
  const swarm = swarmOn();
  swarm.arrive();
  const scattered = frame(0);
  swarm.destroy();
  for (const [x, y, , light] of scattered) {
    expect(Math.hypot(x - 200, y - 150)).toBeLessThanOrEqual(1.25 * 111 + 0.01);
    expect(light).toBeCloseTo(0.25, 3);
  }
  expect(furthest(scattered, plain(1))).toBeGreaterThan(50);
});

test("pausing or reduced motion ends the arrival", () => {
  for (const way of ["pause", "calm"] as const) {
    const swarm = swarmOn();
    swarm.arrive(corner);
    run(swarm, 10);
    swarm[way](true);
    const next = frame(10);
    if (way === "pause") expect(pending.size).toBe(0);
    swarm.destroy();
    expect(furthest(next, plain(11))).toBeLessThan(LANDED);
  }
});

test("an arrival out of sight doesn't play later", () => {
  const swarm = swarmOn();
  swarm.arrive(corner);
  run(swarm, 10);
  sight([{ isIntersecting: false }]);
  tick(START + 10_000 / 60);
  expect(pending.size).toBe(0);
  sight([{ isIntersecting: true }]);
  const next = frame(11);
  swarm.destroy();
  expect(furthest(next, plain(12))).toBeLessThan(LANDED);
});

test("reduced motion has no arrival", () => {
  const swarm = new Swarm(canvas(400, 300), { object: OBJECTS.orb, count: 50, still: true });
  swarm.draw();
  const before = drawn;
  drawn = [];
  swarm.arrive(corner);
  swarm.draw();
  expect(before.length).toBe(50);
  expect(drawn).toEqual(before);
});

test("where gives the dots in the air", () => {
  const swarm = swarmOn();
  expect(swarm.where()).toBeUndefined();
  swarm.arrive(corner);
  const picture = run(swarm, 20);
  const { t, dots } = swarm.where()!;
  expect(t).toBeGreaterThan(2);
  expect(dots.length).toBe(200);
  picture.flat().forEach((v, i) => expect(dots[i]).toBeCloseTo(v, 3));
});

test("places are the window's, not the canvas's", () => {
  const swarm = swarmOn(canvas(400, 300, -300));
  swarm.arrive(corner);
  expect(frame(0)[0][1]).toBeCloseTo(320, 3);
  expect(swarm.where()!.dots[1]).toBeCloseTo(20, 3);
});

test("resizing during the arrival lands on the new layout", () => {
  const on = canvas(400, 300);
  const swarm = swarmOn(on);
  swarm.arrive(corner);
  play(START, 20);
  Object.assign(on, { clientWidth: 200 });
  const picture = run(swarm, 110);
  swarm.destroy();
  expect(furthest(picture, plain(110, canvas(200, 300)))).toBeLessThan(LANDED);
});

test("a hidden tab goes on where it was", () => {
  const swarm = swarmOn();
  swarm.arrive(corner);
  const last = run(swarm, 20);
  const next = frame(620);
  swarm.destroy();
  expect(furthest(next, last)).toBeLessThan(60);
  expect(furthest(next, plain(21))).toBeGreaterThan(60);
});
