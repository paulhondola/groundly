/* Carries the dots from one page to the next. Every link loads a whole page, so they wait in the tab's
   storage. Whenever that fails, the next page has none and its dots start scattered, so nothing here throws.
   A script in src/app.html reads them too, to draw them before this one can run. */
import type { Spots } from "./swarm.ts";

const KEY = "groundly-dots";
const FRESH = 10_000; // ms in which a page has to open for the dots to be the ones just seen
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

/** The dots the page before saved, once, if this page was opened from it just now and draws as many. */
export function take(count: number): Spots | undefined {
  try {
    const saved = sessionStorage.getItem(KEY)!;
    sessionStorage.removeItem(KEY);
    const { page, at, t, dots } = JSON.parse(saved);
    const [visit] = performance.getEntriesByType("navigation") as PerformanceNavigationTiming[];
    if (
      visit.type === "navigate" &&
      page === document.referrer && // the whole address: other sites can share this one's origin
      Date.now() - at < FRESH &&
      Number.isFinite(t) &&
      Array.isArray(dots) &&
      dots.length === count * 4 &&
      dots.every(Number.isFinite)
    )
      return { t, dots };
  } catch {
    // Storage is blocked, empty or holds something else.
  }
}
