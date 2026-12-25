import { afterEach, beforeEach, expect, test, vi } from "vite-plus/test";

import { drop, keep, take } from "./handover.ts";

// Whether a page may have the saved dots is decided in src/app.html: tests/web/test_arrival.py covers that.
const spots = { t: 3.5, dots: [10.04, 20.26, 1.234, 0.5004, -5, 900, 2, 1] };
const rounded = { t: 3.5, dots: [10, 20.3, 1.23, 0.5, -5, 900, 2, 1] };

let stored: Map<string, string>;

beforeEach(() => {
  stored = new Map();
  vi.spyOn(Date, "now").mockReturnValue(1_000_000);
  vi.stubGlobal("location", new URL("https://x.test/groundly/index.html?a=b#map"));
  vi.stubGlobal("carriedDots", undefined);
  vi.stubGlobal("sessionStorage", {
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("the dots are saved with the page, as a referrer names it, and the time", () => {
  keep(spots);
  expect([...stored.values()].map((value) => JSON.parse(value))).toEqual([
    { page: "https://x.test/groundly/index.html?a=b", at: 1_000_000, ...rounded },
  ]);
});

test("a page that comes back drops what it saved", () => {
  keep(spots);
  drop();
  expect(stored.size).toBe(0);
});

test("the dots are given once", () => {
  globalThis.carriedDots = rounded;
  expect(take(2)).toEqual(rounded);
  expect(take(2)).toBeUndefined();
});

test("damaged dots, or another number of them, are ignored", () => {
  for (const value of [
    { ...rounded, dots: [null, ...rounded.dots.slice(1)] },
    { ...rounded, dots: "12345678" },
    { ...rounded, dots: rounded.dots.slice(4) },
    { ...rounded, t: null },
    {},
  ]) {
    globalThis.carriedDots = value as typeof rounded;
    expect(take(2)).toBeUndefined();
  }
});

test("blocked storage is no error", () => {
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    get() {
      throw new DOMException("blocked", "SecurityError");
    },
  });
  expect(() => keep(spots)).not.toThrow();
  expect(drop).not.toThrow();
});
