# Website Dot Arrival Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a page of the website opens, its dots gather into the first shape, starting from the previous page's dots or from a scatter.

**Architecture:** `Swarm` gets one extra step at the end of `draw()`, which moves each dot part of the way back to where it started, with its own progress. `handover.ts` carries the drawn dots between two page loads in `sessionStorage`. `ScrollStory` is the only caller of both.

**Tech Stack:** SvelteKit, Svelte 5, TypeScript, Canvas 2D; unit tests with `vite-plus/test`, browser tests with Playwright for Python. No new dependency.

**Spec:** [2026-12-25-website-dot-arrival-design.md](../specs/2026-12-25-website-dot-arrival-design.md)

## Global Constraints

- Branch `website-dot-arrival`, one PR. Merging publishes the site, so nobody merges without Paul's word.
- Every link still loads the whole page. No client-side routing.
- The arrival lasts 1.3 s. With reduced motion there is none; Pause ends it at once.
- Only a scroll story's swarm takes part. The practice badge, `/swarm` and the pinned scenes don't change.
- Existing tests are not loosened, and `web/recorded/` does not change.
- Comments state intent, never history.
- Run `pnpm install` once in `web/`. Before each commit, in `web/`: `pnpm run lint && pnpm exec vp fmt --check && pnpm run check && pnpm run test`.

## Review Focus

- A second link clicked while the dots are still in the air: the next page starts from where they are, not from the finished shape (Task 1).
- The window resized or the phone turned during the arrival: the dots land on the new layout (Task 1).
- The tab in the background during the arrival: it goes on from where it was, with no jump (Task 1).
- The story partly scrolled away when the visitor leaves: the dots keep their place in the window (Task 1).
- Damaged saved dots: the page opens from the scatter, with no error (Task 2).

---

### Task 1: The arrival in the renderer

**Files:**
- Modify: `web/src/lib/swarm/swarm.ts`
- Test: `web/src/lib/swarm/swarm.test.ts`

**Interfaces:**
- Produces, exported from `swarm.ts`:

```ts
/** Every dot as it was last drawn: x, y, size and light for each in turn, in the window's px. t is the swarm's clock. */
export type Spots = { t: number; dots: ArrayLike<number> };

// on Swarm
/** Where the dots were last drawn, or undefined before the first picture. */
where(): Spots | undefined;
/** Lets the dots gather into whatever is being drawn, from the given places or from a scatter around it. */
arrive(spots?: Spots): void;
```

**Decisions**

- x and y are a dot's centre. `draw()` notes them in canvas px, in one `Float32Array` kept between frames. `where()` adds the canvas's `getBoundingClientRect()` and `arrive()` subtracts it.
- `arrive` does nothing while `still` is on. With spots, it also takes over their `t`.
- The scatter fills a disc evenly, centred on `frame()`, with a radius of `1.25 * Math.min(H * f.h, W * f.w)`, size 1.5 and light 0.25. It uses `seeded(7)` from `maths.ts`. This radius ends about where the story text starts at 1000, 1280 and 1440 px.
- The last step for each dot, after its normal place is known. `s` is its start, `a` the arrival's progress from 0 to 1:

```ts
const h = ease(a * 1.4 - this.delay[i] * 0.4), // staggered like a morph
  bend = 0.15 * Math.sin(Math.PI * h), // a curved path that is nothing for a dot already in place
  dx = x - sx,
  dy = y - sy;
// x: sx + dx * h - dy * bend    y: sy + dy * h + dx * bend    size and light: mix(start, normal, h)
```

- `next()` draws first and then adds `dt / 1.3` to `a`, so the first picture is exactly the start. While the arrival runs, and for the one frame after it, `due` stays true. At 1 the arrival is dropped, so `draw()` is back to its normal path.
- `arrive` wakes the swarm. `pause(true)`, `calm(true)` and the canvas going out of sight drop the arrival, so it can't play later over the scroll morph. `scrub` and `show` leave it alone.

- [ ] **Step 1: Write the failing tests**

Give the fake canvas in `swarm.test.ts` a box: `canvas(W, H, top = 0)` gets `getBoundingClientRect: () => ({ left: 0, top })`. Add these helpers and tests:

```ts
const START = 1000;
const centres = () => drawn.map(([x, y, size, light]) => [x + size / 2, y + size / 2, size, light]);
/** The furthest any dot is from where the other picture has it, in px. */
const furthest = (one: number[][], other: number[][]) =>
  Math.max(...one.map(([x, y], i) => Math.hypot(x - other[i][0], y - other[i][1])));
/** Runs frames up to the given number, 60 a second, and returns the last picture. */
function run(frames: number, from = START) {
  play(from, frames);
  drawn = [];
  tick(from + (frames * 1000) / 60);
  expect(drawn.length).toBe(50); // an empty picture would pass every comparison
  return centres();
}
const swarmAt = (top = 0) =>
  new Swarm(canvas(400, 300, top), { object: OBJECTS.orb, count: 50, still: false });
/** Fifty dots in the window's top left corner, with the clock a new swarm starts at. */
const corner = { t: 2, dots: Array.from({ length: 50 }, () => [10, 20, 2, 0.5]).flat() };
```

"Plain" is a swarm without an arrival, woken with `pause(false)` and run for the same frames. The frame after them may be one it skips, so wake it again before the last. Swarms in one test share `drawn` and `pending`: destroy one before running the next. Its clock can be a frame behind, because it skips idle frames, so "lands on" means `furthest` < 3 px.

| Test name | Assertions |
| --- | --- |
| `the first picture is the dots handed over` | After `arrive(corner)` and one tick, every centre is `[10, 20, 2, 0.5]` (`toBeCloseTo`, 3 digits) |
| `the dots arrive in 1.3 s` | After `arrive(corner)`, 60 frames leave `furthest` from plain > 20; 90 frames land on plain |
| `dots already in place stay there` | Run a swarm 10 frames, pass its `where()` to a new swarm's `arrive`; in each of the next 90 frames no dot moves more than 3 px from the frame before |
| `scrolling during the arrival causes no jump` | `scrub(orb, book, 0)`, `arrive(corner)`, 30 frames, then `scrub(orb, book, 0.01)`: the next frame is within 25 px of the last, and more than 25 px from a swarm at the same scrub without an arrival |
| `without places the dots start scattered around the shape` | After `arrive()` and one tick, every centre is within `1.25 * 111` px of (200, 150), light is 0.25, and `furthest` from a swarm without an arrival is > 50 |
| `pausing or reduced motion ends the arrival` | For `pause(true)` and `calm(true)` after 10 frames: the next picture lands on plain. After `pause(true)`, `pending.size` is then 0. (`calm` alone doesn't pause; `SwarmCanvas` does that) |
| `an arrival out of sight doesn't play later` | 10 frames, `sight` false, then `sight` true: the next picture lands on plain |
| `reduced motion has no arrival` | With `still: true`, an explicit `draw()` gives the same picture before and after `arrive(corner)` |
| `where gives the dots in the air` | `where()` is undefined before the first picture. 20 frames into an arrival, `where().dots` equals the drawn centres (3 digits) |
| `places are the window's, not the canvas's` | `swarmAt(-300)`: after `arrive(corner)` and one tick, y is drawn at 320 and `where()` gives 20 |
| `resizing during the arrival lands on the new layout` | Change the fake's `clientWidth` to 200 after 20 frames; after 90 more it lands on a plain swarm 200 px wide |
| `a hidden tab goes on where it was` | 20 frames, then a tick 10 s later: `furthest` from the picture before is < 60 |

- [ ] **Step 2: Run them.** `pnpm run test src/lib/swarm/swarm.test.ts` in `web/`. Expected: the new tests fail with `arrive is not a function`; the old ones pass.
- [ ] **Step 3: Implement** `Spots`, `where` and `arrive` in `swarm.ts` as decided above.
- [ ] **Step 4: Run them again.** Expected: all pass, `draws every recorded frame` included. If a px limit above turns out wrong for a correct drawing, measure it, and change it only if it still fails with the arrival step removed.
- [ ] **Step 5: Commit** `feat(web): let the dots arrive from given places`.

### Task 2: Carrying the dots between pages

**Files:**
- Create: `web/src/lib/swarm/handover.ts`
- Test: `web/src/lib/swarm/handover.test.ts`

**Interfaces:**
- Consumes: `Spots` from `./swarm.ts`.
- Produces:

```ts
/** Saves the dots for the page that opens next. */
export function keep(spots: Spots): void;
/** The dots the page before saved, once, if this page was opened from it just now and draws as many. */
export function take(count: number): Spots | undefined;
```

**Decisions**

- The key is `groundly-dots`. The value is JSON: `{ page, at, t, dots }`. `page` is `location.origin + location.pathname + location.search` and `at` is `Date.now()`. Positions are rounded to 0.1 px, sizes to 0.01 and light to 0.001, which keeps 3,000 dots under about 80 KB.
- `take` always removes the entry, then returns it only if all of these hold: the navigation entry's `type` is `"navigate"`; `page === document.referrer`; it is less than 10 s old; `t` is a finite number; `dots` is an array of `count * 4` finite numbers.
- Comparing the whole referrer, not only its origin, matters: other projects share `paulhondola.github.io`.
- Both functions catch everything. Storage can be blocked, full or hold something else, and the scatter is always a good answer.

- [ ] **Step 1: Write the failing tests.** Stub `sessionStorage` (a `Map`), `location`, `document.referrer`, `Date.now` and `performance.getEntriesByType` with `vi.stubGlobal` and `vi.spyOn`. The base case keeps two dots on `https://x.test/groundly/index.html` and takes them on `research.html` with that referrer.

| Test name | Assertions |
| --- | --- |
| `the next page gets the dots` | `take(2)` returns `t` and the eight numbers, rounded as decided |
| `they are given once` | A second `take(2)` is undefined |
| `they are only for the page opened from there` | Undefined, one change at a time: type `"reload"`, type `"back_forward"`, referrer `""`, referrer `https://x.test/other/`, 10 s later, `take(3)` |
| `an address with a section still matches` | Kept with `location.hash` `"#map"`: returned |
| `damaged dots are ignored` | Stored `"{"`, `"null"`, and a dot of `null`: undefined, nothing thrown |
| `blocked storage is no error` | A `sessionStorage` getter that throws: `keep` and `take(2)` don't throw |

- [ ] **Step 2: Run them.** `pnpm run test src/lib/swarm/handover.test.ts`. Expected: FAIL, no such module.
- [ ] **Step 3: Implement** `handover.ts`.
- [ ] **Step 4: Run them again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): carry the dots from one page to the next`.

### Task 3: The stories use both

**Files:**
- Modify: `web/src/lib/components/ScrollStory.svelte`, `web/README.md` (the `src/lib/swarm/` row: add "and how a page hands its dots to the next")
- Modify: `tests/web/test_study.py` (`test_the_dots_ease_to_the_scrolled_place`)
- Test: `tests/web/test_arrival.py`

**Interfaces:**
- Consumes: `swarm.where()`, `swarm.arrive(spots?)`, `keep(spots)`, `take(count)`.

**Decisions**

- `onScreen()`: the middle of the shape is in the window. That is the top of the canvas's stage plus `view().y` of its height, between 0 and `innerHeight`. A sliver of the story doesn't count: its dots are above the window, and the next page would open empty.
- A new `$effect` that reads only `swarm`, placed after the one that calls `follow`: when there is a swarm and `onScreen()`, call `swarm.arrive(take(count))`, inside `untrack`. It runs once, before the first picture.
- `onpagehide` on the existing `<svelte:window>`: if `onScreen()` and `swarm?.where()` gives spots, `keep` them.
- `SwarmCanvas.svelte` does not change.

- [ ] **Step 1: Write the browser tests** in `tests/web/test_arrival.py`. An init script wraps `clearRect` and `drawImage` for the page's first `.story canvas`. It keeps the first and the latest complete frame as lists of `[x, y, size, light]` (centres, in window px), and on `pagehide` stores the latest under its own `sessionStorage` key, `test-last`. A Python helper `apart(one, other)` gives the mean distance between dots of the same index. "Calm" below is the first frame of the same address opened with `reduced_motion="reduce"`: the finished shape.

| Test name | Assertions |
| --- | --- |
| `test_a_link_carries_the_dots_over` | On Study, wait 2 s and click Research in the header. Its first frame and `test-last` are < 1 px apart. Do the same from Research to Engineering |
| `test_a_first_visit_starts_scattered` | The first frame is > 40 px from calm. After 2.5 s no dot is more than 10 px further from calm's middle than calm's furthest dot is. (The orb turns, so dots can't be compared one by one) |
| `test_a_reload_starts_scattered` | After Study, Research by link, then a reload: > 40 px from `test-last` |
| `test_another_site_starts_scattered` | Study on `site`, then `subsite`'s Study (another port, so another origin), then `location.href` back to `site`'s Research: > 40 px from both `test-last` and calm |
| `test_leaving_with_no_dots_on_screen_starts_scattered` | On Study, scroll to halfway between the two stories, check that no `.story` is on screen, and click Research in the top bar: > 40 px from both `test-last` and calm |
| `test_leaving_with_a_sliver_of_the_story_starts_scattered` | The same with the last 50 px of the first story still showing |
| `test_a_story_off_screen_does_not_arrive` | `research.html#results`: the first frame of the first story is < 15 px from calm |
| `test_reduced_motion_has_no_arrival` | With reduced motion, Study to Research by link: the first frame equals calm, < 0.01 px |
| `test_blocked_storage_is_no_error` | Without the recorder, which needs storage itself. An init script makes `sessionStorage` throw; Study to Research by link shows its `h1` and draws (`DRAWN`), and the `problems` fixture stays empty |

- [ ] **Step 2: Run them.** In `web/`: `pnpm run build:test`. From the root: `uv run --locked pytest tests/web/test_arrival.py -q`. Expected: the first six fail and the last three pass already.
- [ ] **Step 3: Implement** the change to `ScrollStory.svelte` and the README row.
- [ ] **Step 4: Make the easing test wait for the arrival.** Before its first `scrollOn`, click `pause`, wait three frames, click it again and wait three more. Pausing ends the arrival, so the test measures only the easing. Its assertions stay as they are.
- [ ] **Step 5: Build again and run the whole folder.** `uv run --locked pytest tests/web -q`. Expected: all pass, no skips. Then run `test_arrival.py` five times; all must pass.
- [ ] **Step 6: Commit** `feat(web): gather the dots when a page opens`.

### Task 4: Look at it

**Files:**
- Modify: `docs/superpowers/specs/2026-12-25-website-dot-arrival-design.md` (the measured gap for WebKit)

- [ ] **Step 1: Measure the gap** in Chromium and WebKit (`uv run playwright install webkit`) on the built `/groundly` site, at 1440 × 900 and 375 × 812, 12 page switches each: the time from `pagereveal` to the first `drawImage` on a `.stage` canvas. Also run Chromium with the CPU slowed 4 times (CDP `Emulation.setCPUThrottlingRate`). Expected: medians under 150 ms, the length of the fade.
- [ ] **Step 2: Take pictures** at 0, 0.3, 0.7 and 1.4 s after opening, in both browsers and at both sizes, for a first visit to Study, Study to Research, and leaving Study on the question mark. Look at each: text readable, no dots over the story text at 1440 px, no empty stage after the fade, a clean landing.
- [ ] **Step 3: If the gap shows or passes 150 ms, stop** and bring the numbers and pictures to Paul. Don't build a workaround.
- [ ] **Step 4: Add the numbers to the spec and commit** `docs: record the dots' gap in WebKit`. Show Paul the pictures. Playwright's WebKit is close to Safari but isn't Safari, so say so.
