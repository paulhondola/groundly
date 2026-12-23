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

function canvas(W: number, H: number) {
  return {
    clientWidth: W,
    clientHeight: H,
    width: 0,
    height: 0,
    getContext: () => context,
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
