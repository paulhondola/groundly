/* Carries the dots from one page to the next. Every link loads a whole page, so they wait in the tab's
   storage. A script in src/app.html is the only one that reads them there: it removes them, decides whether
   this page may have them, draws them before the page first shows and leaves them in carriedDots. Whenever
   that fails, this page has none and its dots start scattered, so nothing here throws. */
import type { Spots } from "./swarm.ts";

declare global {
  var carriedDots: Spots | undefined;
}

const KEY = "groundly-dots";
const DIGITS = [10, 10, 100, 1000]; // tenths of a px, hundredths for a size, thousandths for light

/** Saves the dots for the page that opens next. */
export function keep(spots: Spots): void {
  const dots = Array.from(spots.dots, (v, i) => Math.round(v * DIGITS[i % 4]) / DIGITS[i % 4]);
  const { origin, pathname, search } = location;
  try {
    sessionStorage.setItem(
      KEY,
      JSON.stringify({ page: origin + pathname + search, at: Date.now(), t: spots.t, dots }),
    );
  } catch {
    // Storage is blocked or full.
  }
}

/** Drops the dots this page saved, when it comes back instead of another one opening. */
export function drop(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Storage is blocked.
  }
}

/** The dots the page before left for this one, once, if they are count sound ones. */
export function take(count: number): Spots | undefined {
  const spots = globalThis.carriedDots;
  globalThis.carriedDots = undefined;
  if (
    spots &&
    Number.isFinite(spots.t) &&
    Array.isArray(spots.dots) &&
    spots.dots.length === count * 4 &&
    spots.dots.every(Number.isFinite)
  )
    return spots;
}
