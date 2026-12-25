import { afterEach, beforeEach, expect, test, vi } from "vite-plus/test";

import { keep, take } from "./handover.ts";

const KEY = "groundly-dots";
const HERE = "https://x.test/groundly/index.html";
const spots = { t: 3.5, dots: [10.04, 20.26, 1.234, 0.5004, -5, 900, 2, 1] };
const rounded = { t: 3.5, dots: [10, 20.3, 1.23, 0.5, -5, 900, 2, 1] };

let stored: Map<string, string>;
let clock: number;

/** Opens a page: its address, the page it was opened from and how. */
function open(address: string, referrer: string, type = "navigate") {
  vi.stubGlobal("location", new URL(address));
  vi.stubGlobal("document", { referrer });
  vi.spyOn(performance, "getEntriesByType").mockReturnValue([
    { type },
  ] as unknown as PerformanceEntry[]);
}

/** Leaves the study page with two dots on it. */
function leave(address = HERE) {
  open(address, "");
  keep(spots);
}

beforeEach(() => {
  stored = new Map();
  clock = 1_000_000;
  vi.spyOn(Date, "now").mockImplementation(() => clock);
  vi.stubGlobal("sessionStorage", {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const RESEARCH = "https://x.test/groundly/research.html";

test("the next page gets the dots", () => {
  leave();
  open(RESEARCH, HERE);
  expect(take(2)).toEqual(rounded);
});

test("they are given once", () => {
  leave();
  open(RESEARCH, HERE);
  take(2);
  expect(take(2)).toBeUndefined();
});

test("they are only for the page opened from there", () => {
  for (const [referrer, type, later, count] of [
    [HERE, "reload", 0, 2],
    [HERE, "back_forward", 0, 2],
    ["", "navigate", 0, 2],
    ["https://x.test/other/", "navigate", 0, 2],
    [HERE, "navigate", 10_000, 2],
    [HERE, "navigate", 0, 3],
  ] as const) {
    leave();
    clock += later;
    open(RESEARCH, referrer, type);
    expect(take(count)).toBeUndefined();
    expect(stored.size).toBe(0);
  }
});

test("an address with a section still matches", () => {
  leave(HERE + "#map");
  open(RESEARCH, HERE);
  expect(take(2)).toEqual(rounded);
});

test("damaged dots are ignored", () => {
  leave();
  const good = JSON.parse(stored.get(KEY)!);
  open(RESEARCH, HERE);
  for (const value of [
    "{",
    "null",
    JSON.stringify({ ...good, dots: [null, ...good.dots.slice(1)] }),
    JSON.stringify({ ...good, dots: "12345678" }),
    JSON.stringify({ ...good, t: null }),
  ]) {
    stored.set(KEY, value);
    expect(take(2)).toBeUndefined();
    expect(stored.size).toBe(0);
  }
});

test("blocked storage is no error", () => {
  leave();
  open(RESEARCH, HERE);
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    get() {
      throw new DOMException("blocked", "SecurityError");
    },
  });
  expect(() => keep(spots)).not.toThrow();
  expect(take(2)).toBeUndefined();
});
