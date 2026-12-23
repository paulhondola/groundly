# Website on SvelteKit Implementation Plan

Run with `/deliver`.

**Goal:** Study, Research and Engineering become one typed, tested SvelteKit site in `website/` that looks and behaves as the hand-written pages do today.

**Architecture:** A standalone, pre-rendered SvelteKit project. The old pages keep working from `website/static/` until each one is replaced. Everything the old scripts draw or compute is recorded first, so each ported piece is compared with the original by machine, and each ported page is compared with its old one by screenshot.

**Tech Stack:** SvelteKit 3 with `adapter-static`, Svelte 5, Tailwind 4, strict TypeScript, Vite+ (`vp`), pnpm 12.26.0. pytest and Playwright for Python for behavior.

**Spec:** [Website on SvelteKit](../specs/2026-12-22-website-sveltekit-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Rule files changed:** `AGENTS.md`, `.claude/rules/conventions.md`, `.github/workflows/ci.yml`

## Before the run starts

1. No other session is changing the website: `git log --oneline a21feea.. -- website docs/design/swarm` prints nothing. If it prints commits, the newest of them replaces `a21feea` everywhere below.
2. `main` is merged into `groundly-landing-page`. No conflicts are expected.

## Global Constraints

- Work from the repository root on branch `groundly-landing-page`. Read `AGENTS.md`, its three rule files and the spec first.
- **This is a port.** Text, order, numbers, sizes and colors stay exactly as they are. Nothing is redesigned or reworded. Use the Impeccable skill only for its accessibility checks.
- **"The old site" is commit `a21feea`.** `git show a21feea:website/<file>` prints any of its files, also after a task has deleted it.
- **Packages:** only these, at the versions in `apps/web/package.json`: `@sveltejs/adapter-static`, `@sveltejs/kit`, `@sveltejs/vite-plugin-svelte`, `@tailwindcss/vite`, `svelte`, `svelte-check`, `tailwindcss`, `typescript`, `vite` (the `vite-plus-core` alias), `vite-plus`. No code is shared with `apps/web`.
- **Links between the three pages** are the relative names `index.html`, `research.html` and `engineering.html`, with `rel="external"`. Every page change is a full page load, as today. This works on any static host, and it avoids SvelteKit's own routing, which can show the wrong page after Back when an address ends in `.html`.
- **Every `id` of the old markup stays**, except `rewind` on a scene's canvas, as do the classes `story`, `step`, `rewind`, `pause` and `beats`. Links and checks use them.
- **Styles:** Tailwind's own classes in the markup for layout, spacing, color and type. In `app.css`, plain elements in `@layer base` and classes used by more than one component as `@utility`. Everything else in the component's `<style>`. An element never gets the same property from a utility and from a `<style>`: the `<style>` is in no layer, so it always wins.
- **Width rules** use the variants `to-1000`, `to-900`, `to-700`, `to-600` and `to-480` from Task 1, or the same `max-width` in a `<style>`. Tailwind's `max-[900px]:` leaves out exactly 900 px, where the scripts already use the narrow layout.
- Dots, scroll positions and frame times never go into `$state`. No `{@html}` and no HTML built from strings. No renderer interface or other layer for a future Three.js.
- `src/lib/maths.ts` and everything in `src/lib/swarm/` must also run in plain Node: import with the `.ts` ending (`#lib/maths.ts`), and use no enums and no parameter properties.
- Components listen to the window through `<svelte:window>`, which stops listening when they go. Whatever else they start, an attachment or effect stops.
- Where Svelte warns about a role the old markup has, such as `role="img"` on a canvas, keep the role and add `svelte-ignore` with the reason.
- Code blocks here fix the content, not the layout: run `pnpm run fmt` and `uv run --locked ruff format tests/website` before the checks. An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- **Each task ends green on:** in `website/`, `pnpm run lint && pnpm exec vp fmt --check && pnpm run check && pnpm run test && pnpm run build:test` (`test` from Task 3 on); from the root, `uv run --locked pytest tests/website tests/architecture -q`, `uv run --locked ruff check .` and `uv run --locked ruff format --check .`.

## Review Focus

1. **A slow phone: someone picks an answer before the script has loaded.** The answer stays, and "Check answer" works as soon as the page is ready (Task 5).
2. **Someone reloads, or comes back with the Back button, part-way down a page.** They are back in place at once, even before the scripts have loaded, and the page doesn't start at the top or glide down. Whoever scrolls on meanwhile, also up to the top, is left alone. Safari is the exception. A reload waits for the scripts there, as it does today. At an address with a `#`, a reload, or a Back that loads the page again, can show the section for a moment and then returns to the saved place, also when the visitor has scrolled on (Tasks 4 and 5).
3. **The browser refuses the clipboard, or has none, as on a plain HTTP address.** Copy selects the command and says "Selected" (Task 5).
4. **A tablet is turned, or a window crosses 900 px, in the middle of a page.** The dots move to the other layout and charts redraw at the new width (Tasks 5 and 7).
5. **Someone opens a link straight to a section, such as `research.html#results`.** The section is at the top of the window once the charts have drawn (Task 7).

## File map

| File | Responsibility |
| --- | --- |
| `website/static/` | Fonts and licenses, `grain.png`, `mark.svg` and, until ported, the old pages |
| `website/src/app.css` | Theme, fonts, element rules, shared utilities |
| `website/src/lib/maths.ts`, `story.ts`, `scene.ts` | Small shared functions; where a story is; what a pinned scene is |
| `website/src/lib/swarm/` | `dots.ts` (types, shape helpers), `agents.ts`, `objects/*.ts` (one object each), `catalogue.ts` (all 20), `swarm.ts` (renderer) |
| `website/src/lib/components/` | `SitePage`, `TopBar`, `Footer`, `Start`, `Commands`, `ScrollStory`, `Step`, `SwarmCanvas`, `PinnedScene` |
| `website/src/lib/study/` | `practice.ts`, `lanes.ts`, `Practice.svelte`, `Slide.svelte` |
| `website/src/lib/research/` | `rewind.ts`, `ocr.ts`, `ranking.ts`, `results.ts`, the two demos and one component per chart |
| `website/src/lib/engineering/` | `pen.ts`, `board.ts`, `run.ts` |
| `website/src/routes/` | `/`, `/research`, `/engineering`, and `/swarm` for us |
| `website/src/hooks.client.ts`, `hooks.ts` | Leaves the place on the page to the browser; opens the pages' `.html` links under `pnpm run dev` |
| `website/recorded/` | What the old site drew and computed, and `trace.js`, which sums up a scene drawing |
| `tests/website/` | Behavior tests, their static host and, until Task 9, the recorder and the comparison |

One file per object, so that a page loads only the objects it shows: the bundler puts a whole module in a shared file as soon as two pages use part of it.

---

### Task 1: A SvelteKit project around the old pages

**Files:**
- Move, unchanged: `website/*.html`, `website/*.css`, `website/*.js`, `website/fonts/`, `website/grain.png`, `website/mark.svg` to `website/static/`
- Create: `website/{package.json,pnpm-lock.yaml,pnpm-workspace.yaml,tsconfig.json,vite.config.ts,.gitignore}`, `website/src/{app.html,app.css}`, `website/src/routes/{+layout.ts,+layout.svelte}`, `tests/website/{__init__,serve,conftest,test_links}.py`
- Modify: `.github/workflows/ci.yml`, `website/README.md`, `docs/design/swarm/{index.html,README.md}`, `AGENTS.md`, `.claude/rules/conventions.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`

**Interfaces:**
- Produces scripts in `website/`: `dev`, `build`, `lint`, `fmt` and `check` as in `apps/web`, `test` (`vp test`), and `build:test` (`BASE_PATH=/groundly vp build && rm -rf build-sub && mv build build-sub && vp build`), which leaves `build/` for the root and `build-sub/` for a sub-folder.
- Produces `serve(folder: Path, prefix: str = "") -> Iterator[str]`, a context manager: a static host on 127.0.0.1 and a free port that yields the folder's address, ending in `/`. It serves files by their exact name only, and `index.html` at the folder's own address, and answers anything else with `404.html` and status 404, as the simplest hosts do.
- Produces fixtures `site` and `subsite` (addresses of `build/`, and of `build-sub/` under `/groundly/`), `open_page(**context_options) -> Page` (1440×900 unless told otherwise) and `page` (`await open_page()`), in Playwright's async API as in `tests/browser/conftest.py`. Fixture `problems` is the list those pages fill with console errors, thrown errors, requests that fail and answers of 400 or more. A test fails afterwards if the list isn't empty; one that expects a problem clears it. A request that fails with `net::ERR_ABORTED` doesn't count: the browser drops those when a page changes. Nor does one that fails with `csp`: with JavaScript off, Chromium refuses the pages' `modulepreload` links.

- [x] **Step 1: Write the failing link tests** in `test_links.py`, with `serve.py` and `conftest.py`. Without a build, tests skip with `no website build — run: pnpm run build:test in website/`; when `CI` is set they fail with it. A missing browser is handled as in `tests/browser/conftest.py`.

```python
PAGES = {"index.html": "Pick up where", "research.html": "Swap a stage", "engineering.html": "Every request"}


@pytest.mark.parametrize("host", ["site", "subsite"])
async def test_every_link_inside_the_site_works(request, page, host):
    base = request.getfixturevalue(host)
    for start in PAGES:
        await page.goto(base + start)
        links = set(await page.eval_on_selector_all("a[href]", "all => all.map((a) => a.href)"))
        inside = {link for link in links if link.startswith(base)}
        assert not {link for link in links - inside if "127.0.0.1" in link}
        assert {base + name for name in PAGES if name != start} <= {link.split("#")[0] for link in inside}
        for link in sorted(inside):
            name, _, target = link.removeprefix(base).partition("#")
            await page.goto(base + name)
            await expect(page.locator("h1")).to_contain_text(PAGES[name])
            if target:
                await expect(page.locator(f"#{target}")).to_have_count(1)


@pytest.mark.parametrize("bar", ["header", "footer"])
async def test_the_top_bar_and_the_footer_change_pages(page, site, bar):
    await page.goto(site + "index.html")
    for label, name in (("Research", "research.html"), ("Engineering", "engineering.html"), ("Study", "index.html")):
        await page.locator(bar).get_by_role("link", name=label, exact=True).click()
        await expect(page.locator("h1")).to_contain_text(PAGES[name])
```

- [x] **Step 2: Run** `uv run --locked pytest tests/website -q`. Expected: all skipped with that message. With `CI=1` in front: all fail with it.
- [x] **Step 3: Move the old site:** `mkdir website/static && git mv website/*.html website/*.css website/*.js website/fonts website/grain.png website/mark.svg website/static/`. In `docs/design/swarm/index.html` and `README.md`, `website/swarm.js` becomes `website/static/swarm.js`.
- [x] **Step 4: Create the project.**
  - `package.json`: name `groundly-website`, private, `type: module`, the same `imports` and `packageManager` as `apps/web`. `tsconfig.json` and `pnpm-workspace.yaml`: copies of `apps/web`'s. `.gitignore`: `node_modules/`, `/build/`, `/build-sub/`, `/looks/`.
  - `src/routes/+layout.ts`: `export const prerender = true;`. `+layout.svelte` imports `app.css` and renders its children. There are no pages yet; the build passes without any.
  - `src/app.html`: `apps/web`'s, with `viewport-fit=cover` added to the viewport, `color-scheme` `dark`, `theme-color` `#0b0d10`, the icon `%sveltekit.assets%/mark.svg` and a preload of `%sveltekit.assets%/fonts/geist-latin.woff2` (`as="font"`, `crossorigin`). No `<title>`, because each page sets its own. No `data-sveltekit-preload-data`.
  - `vite.config.ts` and the head of `app.css`, exactly:

```ts
export default defineConfig(({ mode }) => ({
  plugins: [
    tailwindcss(),
    sveltekit({
      adapter: adapter({ fallback: "404.html" }),
      paths: { base: (loadEnv(mode, ".", "BASE_").BASE_PATH ?? "") as "" | `/${string}` },
    }),
  ],
  lint: {
    plugins: ["import"],
    rules: { "import/no-cycle": "error" },
    ignorePatterns: [".svelte-kit/**", "build*/**", "static/**"],
  },
  fmt: {
    printWidth: 100,
    singleQuote: false,
    semi: true,
    trailingComma: "all",
    ignorePatterns: [".svelte-kit/**", "build*/**", "static/**", "recorded/*.json", "pnpm-lock.yaml"],
  },
})); // defineConfig and loadEnv come from "vite-plus"
```

```css
/* Tailwind without its reset, which would undo the element rules below. */
@layer theme, base, components, utilities;
@import "tailwindcss/theme.css" layer(theme);
@import "tailwindcss/utilities.css" layer(utilities);

/* static: components read these variables where Tailwind can't see it */
@theme static {
  --breakpoint-*: initial;
  --color-*: initial;
  --color-bg: #0b0d10;
  --color-panel: #12151a;
  --color-raise: #1a1e25;
  --color-line: #2a313b;
  --color-ink: #e7eaee;
  --color-mute: #a6aeba;
  --color-dim: #5f6977;
  --font-sans: "Geist", ui-sans-serif, system-ui, sans-serif;
  --font-mono: "Geist Mono", ui-monospace, Menlo, monospace;
}
@custom-variant to-1000 (@media (max-width: 1000px));
/* to-900, to-700, to-600 and to-480 in the same way */
```

  - Then the four `@font-face` rules of the old `site.css` with `url(/fonts/…)`, and the `html` and `body` rules in `@layer base`. The build turns `url(/…)` into relative addresses, so they also work under a sub-folder.
- [x] **Step 5: Build and test.** `cd website && pnpm install && pnpm run build:test`, then `cmp website/build/index.html website/static/index.html` and `ls website/build/404.html`. Expected: `cmp` prints nothing, the file exists, and `uv run --locked pytest tests/website -q` passes.
- [x] **Step 6: Add the CI job `website`.** As `web`, with `working-directory: website` and its own lockfile: install, `vp lint`, `vp fmt --check`, `check`, `build:test`. Then, from the repository root as in `browser`: setup-uv, `uv sync --locked`, install Chromium, `uv run --locked pytest tests/website -q`. The text `tests/website` may appear only once in the file; `tests/architecture/test_ci_matrix.py` counts it.
- [x] **Step 7: Update the documents.** `website/README.md`: how to install, run, build and test, what each folder holds, and its last sentence about invented data. The other three get exactly this:
  - `AGENTS.md`, after the `apps/web` row: ``| `website` | Public website: a standalone, pre-rendered SvelteKit project, never part of the install |``
  - `conventions.md`, a third bullet under Frontend: ``- `website/` is the public website: a standalone, pre-rendered SvelteKit project on the same toolchain, with its own theme and lockfile. It shares no code with `apps/web`, its build is not committed, and nothing from it ships in a Python package.``
  - Architecture spec, at the end of Group 7's **Frontend** entry: ``The public website (`website/`) is a standalone, pre-rendered SvelteKit project on the same toolchain. It shares no code with the page, and nothing from it reaches the student install.``
- [x] **Step 8: Run the checks and commit** `feat(website): put the site inside a SvelteKit project`.

### Task 2: Record the old site

**Files:**
- Create: `website/recorded/{trace.js,swarm.json,research.json,engineering.json}`, `tests/website/{old_site,record,looks}.py`

**Interfaces:**
- Produces `OLD = "a21feea"` and `old_site(folder: Path) -> Path` in `old_site.py`: unpacks `git archive OLD website` into `folder` and returns its `website/`.
- Produces `traceScene(draw, W, H, t)` in `trace.js`. The recorder runs it in the browser on the old drawings, and unit tests run it in Node on the new ones.
- Produces the three recordings. Numbers are rounded to 4 decimals, except `still`, the starts in `beats` and a scene frame's `t`: tests feed those back into the drawing, so they stay exact.

```ts
type RecordedScene = { still: number; beats: [number, string][]; frames: ReturnType<typeof traceScene>[] };
type SwarmJson = {
  // "book", or "connect-plug/terminal" for an object that draws an agent. 2,600 dots in build order.
  // A dot is [x, y, z, light, size]. sum: the five absolute sums over all dots. dots: every 65th.
  shapes: Record<string, { moving: number; at: { t: number; sum: number[]; dots: number[][] }[] }>;
  // What draw() passes to drawImage, as [x, y, size, globalAlpha]. sum over all, dots: every 35th.
  frames: { from: string; to: string; p: number; W: number; H: number; sum: number[]; dots: number[][] }[];
};
type ResearchJson = {
  pipeline: RecordedScene;
  ocr: { name: string; scores: string[]; page: string[]; got: string[]; why: string }[]; // page, got: marked words
  ranks: {
    searches: boolean[]; rerank: boolean; order: [page: number, value: string][];
    won: string; why: string; chart: string; locked: boolean[]; // chart: its aria-label. locked: disabled buttons
  }[];
};
type EngineeringJson = { board: RecordedScene; run: RecordedScene };
```

- [x] **Step 1: Write `trace.js`,** exactly, with JSDoc types so that strict TypeScript can import it:

```js
const round = (value) => (typeof value === "number" ? Math.round(value * 1e4) / 1e4 : value);

/** Runs one scene drawing on a stand-in canvas and sums up everything it asked for. */
export function traceScene(draw, W, H, t) {
  const calls = {}, texts = [], every = [], state = { globalAlpha: 1 };
  let count = 0;
  const note = (name, args) => {
    const entry = (calls[name] ??= [0, 0]);
    entry[0]++;
    for (const value of args) if (typeof value === "number") entry[1] += Math.abs(value);
    if (name === "fillText") texts.push(args[0]);
    if (count++ % 200 === 0) every.push([name, ...args.map(round)]);
  };
  const c = new Proxy(state, {
    get: (_, key) => (key in state ? state[key] : (...args) => note(String(key), args)),
    set: (_, key, value) => ((state[key] = value), note(`=${String(key)}`, [value]), true),
  });
  draw({ c, W, H, small: W < 700, t });
  for (const entry of Object.values(calls)) entry[1] = round(entry[1]);
  return { W, H, t, calls, texts, every };
}
```

- [x] **Step 2: Write `record.py`,** run as `uv run --locked python -m tests.website.record`. It serves `old_site()`, opens the old Research and Engineering pages in Chromium at 1440×900 and records from there:
  - **Shapes:** every object, and each of `orb`, `terminal`, `helper` for objects with `agent`, built through `Swarm.prototype.get` with an identity `order`. `t` is 0, and also 1.7 and 6.3 when the shape has moving dots.
  - **Frames:** a `Swarm` with 700 dots, `still: true` and a context that only keeps `drawImage` calls, after `scrub(from, to, p, "terminal")` and `draw()`. Morphs: `orb`→`book` at 0 and 0.25, `connect-plug`→`agent-play` at 0.5, `map`→`question` at 0.8, `rows`→`memory` at 1. Each at 1440×900 and 375×812 with the matching frame from the old `story.js`.
  - **Scenes:** an init script replaces `window.pinnedScene` with one that also keeps the scene. Each is traced at 1240×560 and 343×430, at 0, 1, `still` and 0.03 after each beat's start. Also trace `run` at .06, .44, .62, .74, .82, .86 and .91, and `board` at .2 and .86: some things are drawn only between the other moments.
  - **Demos:** click every mistake button; click the switches through all 14 combinations of at least one search and the reranker.
- [x] **Step 3: Record twice.** Expected: 28 shapes, 10 frames, 9 beats in `pipeline` and `board`, 11 in `run`, 5 mistakes and 14 orders, in about 100, 35 and 70 KB. The second run changes no byte.
- [x] **Step 4: Write `looks.py`,** run as `uv run --locked python -m tests.website.looks index [research] [engineering]`. It compares the page in `website/build` with the old one and exits with 1 on any difference.
  - **Sizes:** 1440×900, 1280×600 (the old CSS has a rule for low windows), 900×1000 (the exact switch), 768×1024 and 375×812, each with normal and reduced motion. With reduced motion only: 950×900, 667×375 and 540×900, so that one size lies between every two width switches.
  - **Steady pictures:** `clock.install(time=0)`, `clock.pause_at(1000)`, `goto`, wait for `document.fonts.ready` and 250 ms, hide `#badge` (it ignores the pause button; leave it visible with reduced motion), click the first `.pause` from a script, `clock.run_for(100)`. At each place: scroll there with `behavior: "instant"`, wait 60 ms, `clock.run_for(100)`, wait 30 ms, `screenshot(animations="disabled")`.
  - **Places,** measured on the old page only: the top and middle of every `.step`; the fractions 0, .08, .2, .33, .46, .6, .75, .9 and 1 of every `.rewind`; every 0.9 window heights of all other sections and the footer.
  - **States:** Study after a right answer, and its written question. Research with mistakes 1, 3 and 5, and with Meaning and Rerank off. Find the controls by their visible text.
  - **Compared:** the title, the `description` and the `og:` tags; the page's height; the text of `header`, `main` and `footer` in order, with each element's `href`, `alt`, `role`, `title`, `placeholder`, `tabindex`, `data-l` and `aria-*`; and the pictures, where a pixel differs when any channel is off by more than 4: the site's dark colors lie close together. Compare text and attributes at the start and again in each state. Leave out whatever is inside `display: none`, because the old page fills the hidden slide's chart only when it shows. Remove all whitespace first: Svelte trims and splits text nodes in other places, and a missing space shows in the pictures.
  - It prints one line per size and mode (`research@768 calm: 39 places, 0 differ`) and what differs, and saves differing pictures side by side in `website/looks/`. Run five sizes at a time in processes; one page should take about a minute.
- [x] **Step 5: Run it on all three pages.** The build still holds the old pages, so the expected result is 0 differ everywhere. Then change `--mute` in `website/static/site.css`, build, and run it on `index`: it must exit with 1. Undo the change.
- [x] **Step 6: Run the checks and commit** `test(website): record what the hand-written site draws`.

### Task 3: The swarm, typed, and its catalogue

**Files:**
- Create: `website/src/lib/maths.ts`, `website/src/lib/swarm/{dots,agents,catalogue,swarm}.ts`, `website/src/lib/swarm/objects/*.ts` (20 files), `website/src/lib/components/SwarmCanvas.svelte`, `website/src/routes/swarm/+page.svelte`, `website/recorded/frame-time.mjs`
- Modify: `docs/design/swarm/README.md`, `.github/workflows/ci.yml` (add `pnpm run test` after `check`)
- Delete: `docs/design/swarm/index.html`
- Test: `website/src/lib/swarm/{objects,swarm}.test.ts`, `tests/website/test_swarm_page.py`

**Interfaces:**

```ts
// maths.ts
export function clamp(x: number, low = 0, high = 1): number;
export function ease(x: number): number; // clamps to 0..1, then x²(3 − 2x)
export function mix(a: number, b: number, f: number): number;
export function seeded(seed: number): () => number; // seed = (seed * 16807) % 2147483647, over 2147483647

// swarm/dots.ts
export type Vec = readonly [x: number, y: number, z: number];
export type StillDot = readonly [x: number, y: number, z: number, light: number, size?: number];
export type MovingDot = { path: (u: number) => Vec; u: number; speed: number; off: Vec; light: number; size: number };
export type Dot = StillDot | MovingDot;
export type AgentId = "orb" | "terminal" | "helper";
export type SwarmObject = {
  name: string; action: string; says: string; pitch: number;
  span?: number; turn?: number; spin?: boolean; agent?: boolean; // agent: it draws one, so build uses the argument
  build: (count: number, agent: AgentId) => Dot[];
};
export function buildDots(object: SwarmObject, count: number, agent: AgentId): Dot[]; // resets the seed to 7 first
export function dotAt(dot: Dot, t: number): readonly [x: number, y: number, z: number, light: number, size: number];

// swarm/catalogue.ts: only /swarm and tests import it
export const OBJECTS: Record<string, SwarmObject>; // the old ids, in the old order
export const AGENTS: Record<AgentId, string>; // "Orb", "Terminal", "Helper"

// swarm/swarm.ts
export type Frame = { x: number; y: number; w: number; h: number };
export type SwarmOptions = { object: SwarmObject; agent?: AgentId; count?: number; frame?: () => Frame; still?: boolean };
export class Swarm {
  constructor(canvas: HTMLCanvasElement, options: SwarmOptions);
  show(object: SwarmObject, agent?: AgentId): void;
  scrub(from: SwarmObject, to: SwarmObject, progress: number, agent?: AgentId): void;
  pause(on: boolean): void;
  draw(): void;
  destroy(): void;
}

// SwarmCanvas.svelte
type Props = {
  object: SwarmObject; agent?: AgentId; count?: number; frame?: () => Frame;
  paused?: boolean; // acted on only when it changes, so reduced motion decides at first
  label?: string; // without one the canvas is hidden from screen readers
  swarm?: Swarm; // bindable: a story scrubs it directly
} & HTMLCanvasAttributes;
```

- Object files: `orb`, `book`, `rows`, `connect-bridge`, `connect-plug`, `map`, `question`, `check`, `sandbox-box`, `sandbox-dome`, `boxes`, `agent-play`, `agent-talk`, `phone-screen`, `phone-link`, `share-plane`, `share-copies`, `pipeline`, `scan`, `memory`. Each exports its object under the camel-case name.

- [x] **Step 1: Write the failing unit tests** against `recorded/swarm.json`.
  - `objects.test.ts`: one test per recorded shape. `buildDots(OBJECTS[id], 2600, agent)` has the recorded number of moving dots, and at each recorded `t` the sums and every 65th `dotAt` agree to 3 decimals (`toBeCloseTo(…, 3)`). Another test: the keys of `OBJECTS` are the 20 ids above, in that order.
  - `swarm.test.ts`, with `vi.stubGlobal` stand-ins for the canvas, `document.createElement`, both observers and `requestAnimationFrame`: `draws every recorded frame`; `a swarm out of sight asks for no frame, and wakes when it comes back`; and `destroy stops everything`: with a frame pending it cancels that frame, disconnects both observers, and neither the late callback nor a later `show`, `scrub` or `pause` draws or asks for a frame.
- [x] **Step 2: Run** `pnpm run test`. Expected: both files fail to import.
- [x] **Step 3: Move the code** from the old `swarm.js`, numbers unchanged. Defaults stay: `agent` `"orb"`, `count` 2600, `frame` `{x: .5, y: .5, w: .44, h: .37}`, `still` from `prefers-reduced-motion`; time starts at 2, a frame adds at most 0.05 s, a morph takes 1.3 s. Its `soft` is `ease`. No shape file may draw a random number while it loads.
- [x] **Step 4: Run** `pnpm run test`. Expected: pass.
- [x] **Step 5: Compare the frame time.** `node recorded/frame-time.mjs` runs the old file (`git show a21feea:website/swarm.js`, in `node:vm`) and `src/lib/swarm/swarm.ts` with the same empty canvas: 3,000 dots, the five morphs between Study's first six objects at 0.5, old and new taking turns for five rounds. It prints both medians and their ratio and exits with 1 above 1.2. Put the numbers in your note.
- [x] **Step 6: Write `SwarmCanvas.svelte`.** An attachment creates the swarm and returns `destroy`. It reads its props with `untrack`, because an attachment runs again when state it read changes. Two effects act on later changes: a new `object` or `agent` calls `show`, a new `paused` calls `pause`.
- [x] **Step 7: Move the catalogue page** to `/swarm`, with everything `docs/design/swarm/index.html` does now, the site's own Geist instead of Google's, and `<meta name="robots" content="noindex">`. The stage gets `agent` only while its object draws one (`agent={object.agent ? agent : undefined}`), because the old page redraws it only then. Pressing the object or agent that is already pressed plays the change again, as now: the click then calls `show` itself. Test it first in `test_swarm_page.py`, on `swarm.html`:
  - `test_every_object_can_be_picked`: 20 buttons in catalogue order; "Orb" is pressed at first; pressing "Book" presses only it and shows "Index: book" and the object's `says`.
  - `test_the_agent_can_be_changed`: "Helper" is pressed in both agent groups after one click, and the canvas of the plug changes.
  - `test_reduced_motion_starts_paused`: the button says "Play motion" and the stage's `toDataURL()` stays the same for 300 ms. After a click it says "Pause motion" and the picture changes.
  - `test_search_engines_are_told_to_skip_it`: the `noindex` tag is there.
- [x] **Step 8: Correct `docs/design/swarm/README.md`:** the catalogue is at `/swarm` when the site runs, shapes are in `website/src/lib/swarm/objects/`, the example passes objects instead of names, and a new object needs a file, a line in `catalogue.ts` and a row here.
- [x] **Step 9: Run the checks and commit** `feat(website): type the swarm and move its catalogue into the site`.

### Task 4: What the pages share

**Files:**
- Create: `website/src/lib/story.ts`, `website/src/lib/components/{SitePage,TopBar,Footer,Start,Commands,ScrollStory,Step}.svelte`, `website/src/hooks.client.ts`
- Modify: `website/src/app.css`, `website/src/routes/+layout.svelte`, `website/src/app.html`
- Test: `website/src/lib/story.test.ts`, `website/src/lib/components/shared.test.ts`

**Interfaces:**

```ts
// story.ts: which two objects a story is between. top and height are the story's, in px.
export function storyAt(top: number, height: number, objects: number, steps: number, still = false):
  { index: number; progress: number };

// SitePage.svelte: head tags, TopBar, <main>, Footer. Study's <main> has id="top".
type Props = {
  current: "study" | "research" | "engineering"; title: string; description: string;
  social?: string; // og:description, where it isn't the description: only Study's differs
  children: Snippet;
};
// Start.svelte: the section #start that closes a page. The uv note and Commands are always the same.
type Props = { title: readonly [string, string]; lead: string; flush?: boolean }; // flush: no padding above
// ScrollStory.svelte: its children are Steps. It counts them once, when it mounts.
type Props = { objects: readonly SwarmObject[]; paused: boolean /* bindable */; id?: string; children: Snippet };
// Step.svelte
type Props = { id?: string; children: Snippet };
```

- [x] **Step 1: Write the failing unit tests.**

```ts
const six = (scrolled: number, still = false) => storyAt(-scrolled, 6000, 6, 6, still);

test("a story rests on an object, morphs, then rests on the next", () => {
  for (const [scrolled, index, progress] of [
    [0, 0, 0], [160, 0, 0], [470, 0, 0.5], [780, 0, 1], [1000, 1, 0], [5000, 4, 1], [9000, 4, 1],
  ] as const) {
    expect(six(scrolled).index).toBe(index);
    expect(six(scrolled).progress).toBeCloseTo(progress);
  }
});
test("with reduced motion it switches at the midpoint", () => {
  expect([six(490, true).progress, six(510, true).progress]).toEqual([0, 1]);
});
test("one more object than steps: the first morph plays while the story scrolls into view", () => {
  expect(storyAt(1000, 1000, 2, 1)).toEqual({ index: 0, progress: 0 });
  expect(storyAt(0, 1000, 2, 1)).toEqual({ index: 0, progress: 1 });
});
```

  `shared.test.ts` renders components with `render` from `svelte/server`:
  - `SitePage` has these links, and `aria-current="page"` on the current one only. Every `.html` link has `rel="external"`. The head holds the title, `description`, `og:type` `website`, `og:title` and `og:description`, which is `social` when that is given.

| `current` | Brand link | Study | Research | Engineering | Footer |
| --- | --- | --- | --- | --- | --- |
| `study` | `#top`, "Groundly, top of page" | `#top` | `research.html` | `engineering.html` | Research, Engineering, GitHub |
| `research` | `index.html`, "Groundly home" | `index.html` | `research.html` | `engineering.html` | Study, Engineering, GitHub |
| `engineering` | `index.html`, "Groundly home" | `index.html` | `research.html` | `engineering.html` | Study, Research, GitHub |

  - `Start` holds all five commands of the old `commands.js` as text, each with a button labelled `Copy: <command>`.
- [x] **Step 2: Run** `pnpm run test`. Expected: both files fail to import.
- [x] **Step 3: Finish `app.css`** from the old `site.css`: element rules (also `[hidden] { display: none !important; }`), and shared classes such as `band`, `in`, `lead`, `btn`, `dune`, `says`, `stack`, `sub` and `src` as utilities. `.light` redefines `--color-mute`, `--color-line` and `--color-raise`. Smooth scrolling moves from `html` to `html.settled`:

```svelte
<script lang="ts">
  // +layout.svelte. A reload or Back puts the page in place first. Scrolling is smooth only after that.
  onMount(() => document.documentElement.classList.add("settled"));
</script>
```

  On a reload or Back, the browser itself keeps the visitor's place, as it does today. SvelteKit would take that over, so `src/hooks.client.ts` keeps it out:

```ts
import type { ClientInit } from "@sveltejs/kit/hooks";

/** The browser keeps the visitor's place on the page. SvelteKit would switch that off and scroll there itself, but only once its scripts run, when the visitor may have scrolled on. */
export const init: ClientInit = async () => {
  Object.defineProperty(history, "scrollRestoration", { get: () => "auto", set() {} });
  if (!history.state) return; // through this entry, SvelteKit finds the place it saved
  if (location.hash && navigator.vendor.startsWith("Apple")) {
    // Safari reloads such an address at its section, and holds the page there until everything has loaded. Then SvelteKit may return to the visitor's place.
    if (document.readyState !== "complete")
      await new Promise((loaded) => addEventListener("load", loaded, { once: true }));
    await new Promise((next) => setTimeout(next));
  } else history.replaceState(null, "");
};
```

  Do both only here: `init` runs before SvelteKit does either. Handing the setting back at some moments instead, such as `pagehide`, misses entries of the history, and Back then ends at the wrong place. Under `pnpm run dev`, SvelteKit warns about the second call once after a reload (`history_api_conflict`); leave it.

  The part for Safari repairs an ordinary case: follow "Try a question", read on, reload. Without it, Safari ends at the section again. Checking the page's place instead of the browser, or not waiting for `load`, works only some of the time. The tests run in Chromium and can't show this, so keep the part as it is.

  At the end of `<body>` in `src/app.html`, after the div with `%sveltekit.body%`:

```html
<script>
  scrollY; // Lays the page out, so the browser returns to the saved place before it follows a # in the address.
</script>
```

- [x] **Step 4: Write the components** from the old header, footer, closing section, `commands.js` and `story.js`.
  - `ScrollStory` creates its swarm with 3,000 dots above 900 px and 2,200 otherwise, decided once. `frame` reads the width each time: `{x: .73, y: .52, w: .245, h: .36}` above 900 px, else `{x: .5, y: .325, w: .44, h: .172}`. When it mounts, on scroll and on resize it calls `scrub` with `storyAt`'s result and the agent `terminal`. Without the first call, Engineering would open on the orb instead of the boxes.
  - Its button reads "Pause motion" or "Play motion" and flips `paused`. The page owns `paused` and binds it to all its stories, so they pause together. With reduced motion the button is hidden.
  - Copy shows "Copied", or "Selected" after selecting the command when writing to the clipboard throws or there is no clipboard, and "Copy" again after 1.6 s.
- [x] **Step 5: Run the checks and commit** `feat(website): share the shell, the stories and the command block`.

### Task 5: The Study page

**Files:**
- Create: `website/src/lib/study/{practice,lanes}.ts`, `website/src/lib/study/{Practice,Slide}.svelte`, `website/src/routes/{+page,+error}.svelte`, `website/src/hooks.ts`
- Modify: `tests/website/test_links.py`
- Delete, in the commit that adds the route: `website/static/{index.html,study.css,study.js}`
- Test: `website/src/lib/study/practice.test.ts`, `tests/website/test_study.py`

**Interfaces:**

```ts
// practice.ts
export type Text = readonly (string | { code: string })[]; // {code} becomes <code>
export type Choice = { tab: string; type: "radio" | "checkbox"; text: Text; options: readonly string[]; right: readonly number[]; why: string };
export type Written = { tab: string; type: "written"; text: Text; why: string };
export const QUESTIONS: readonly (Choice | Written)[];
export const PAST: readonly boolean[]; // the last ten, oldest first: wrong, eight right, wrong
export function isRight(question: Choice, chosen: readonly number[]): boolean; // in any order
export function isMastered(lastTen: readonly boolean[]): boolean; // at least 9 right
export function masteryLine(lastTen: readonly boolean[]): string;
// lanes.ts: each chunk goes to the thread that is free first, the lowest number on a tie
export function assign(costs: readonly number[], threads: number): { thread: number; start: number }[];
```

- [x] **Step 1: Write the failing unit tests.** `isRight` of the second question: true for `[1, 3]` and `[3, 1]`, false for `[1]` and `[0, 1, 3]`. `masteryLine(PAST)` is "8 of the last 10 correct. Mastered at 9."; for `[...PAST.slice(1), true]` it is "Mastered: 9 of the last 10 correct". `assign([5, 2, 3, 8, 2, 3, 4, 2, 3, 2, 4, 3], 4)` gives threads `[0, 1, 2, 3, 1, 2, 1, 0, 2, 0, 1, 3]`.
- [x] **Step 2: Write the failing browser tests** in `test_study.py`, on `index.html`:
  - `test_a_right_answer_masters_the_topic`: "Check answer" is disabled until an option is chosen, and the slide is hidden. The second option gives "✓ Correct." with the question's `why`, "✓ Right answer" on that row only, "Mastered: 9 of the last 10 correct", ten marks labelled "Last ten answers, oldest first: 9 correct", the slide with "p. 35", and "Try again". That button hides the slide, clears the choice and the message, and focuses the first option.
  - `test_a_wrong_answer_shows_the_right_one`: "✕ Not quite.", the mark on the second row, still "8 of the last 10 correct. Mastered at 9."
  - `test_multi_select_needs_both`: options 2 and 4 are right; option 2 alone isn't.
  - `test_a_written_answer_waits_for_review`: the button reads "Submit answer" and stays disabled for spaces. The message starts "Waiting for your agent’s review." and continues "It won’t count towards mastery until then. Reference answer: …". The mastery line doesn't change.
  - `test_a_tab_starts_its_question_over`: after choosing, and again after checking, pressing another tab, or the current one, leaves nothing chosen, no message and no slide.
  - `test_the_question_works_from_the_keyboard`: Tab, arrow keys, Space and Enter are enough to change the type, answer and try again. The focused button, or the row of the focused option, has a visible outline.
  - `test_an_answer_given_before_the_script_loads_counts`: open the page with `wait_until="commit"` while a route handler holds every `.js` request, choose the second option, then let the requests go. The option is still chosen and "Check answer" is enabled.
  - `test_copy_falls_back_to_selecting`: with permission, the clipboard holds the command and the button says "Copied", then "Copy". With `writeText` rejecting, and again with `navigator.clipboard` undefined, it says "Selected" and the selected text is the command.
  - `test_pause_stops_the_stories_but_not_the_badge`: one click changes both buttons to "Play motion". Each story's `toDataURL()` then stays the same for 300 ms while `#badge`'s changes.
  - `test_reduced_motion_holds_the_dots_still`: no picture changes in 300 ms and no pause button shows. At 49% between the first two steps the story's picture equals the one at 0%, and at 51% the one at 100%.
  - `test_the_first_picture_fits_the_place`: with reduced motion, open `index.html#index` directly. The story's picture isn't the one `index.html` opens with, and it stays the same after a `scroll` event is sent.
  - `test_crossing_900_px_moves_the_dots`: resizing from 1000 to 800 px wide on the second step moves the middle of the lit pixels from about 73% to about 50% of the canvas's width.
  - `test_the_page_reads_without_javascript`: the first question and its options, the five commands and the data table are visible, and the hidden slide holds its text.

  In `test_links.py`, `test_reload_and_back_keep_the_place`. An init script keeps every `scrollY` the page has, frame by frame. "Held" means that a route handler holds every `.js` request until 600 ms after the last step.

| On `index.html` | Steps | Expected |
| --- | --- | --- |
| at 3,000 px | Reload, held. Then the same with the Research link and Back | At 3,000 before the requests go, and at the end. No value lies between 0 and 3,000 |
| at 3,000 px | Both again, held, turning the wheel by 500 | Ends at 3,500 |
| at 3,000 px | Reload, held, turning the wheel up to the top | Ends at 0 |
| at `#practice`, scrolled to 4,000 px once the page has stopped gliding | Reload, not held. Then Research and Back | Ends at 4,000. The place where it had stopped gliding is never among the values |
| at 3,000 px, opened afresh | "Try a question", wait until the page has stopped gliding, Back | Ends at 3,000 |
| at 3,000 px, opened afresh | "Try a question", Research, then Back twice, held | Ends at 3,000 |

  - Follow links with a script (`link.click()`), because Playwright's own click scrolls the page first.
  - A glide can start late. It is over once the page stands at another place than before and stays there for 200 ms.
  - After every `go_back`, wait for the exact address it leads to before the next step, with `wait_until="commit"` while requests are held. Once Research is ported, `go_back` can return while Research is still showing.
  - Values above 3,000 don't count in the first row: a route handler turns the browser's cache off, and Chromium can then show another place until the fonts are there.

  Also there, `test_the_main_buttons_answer_the_mouse`: a mouse click on "Try a question", "See the results" and "Follow a request" ends at `index.html#practice`, `research.html#results` and `engineering.html#board`. The canvas of a scroll story must not lie over them.

  Also there, `test_a_wrong_address_leads_to_the_study_page`, at both hosts, for `nothing` and `no/such/page.html`: the status is 404, the title is "Groundly: page not found", and the link "Go to the study page" opens Study. Clear `problems` after the 404, which the browser logs.

- [x] **Step 3: Run both.** Expected: the unit tests fail to import. Of the browser tests, only three fail: `test_the_page_reads_without_javascript` and `test_an_answer_given_before_the_script_loads_counts`, because the old page builds its question in a script, and `test_a_wrong_address_leads_to_the_study_page`. The others describe today's behavior and pass on the old page, except that `test_reload_and_back_keep_the_place` now and then fails there: without a cache, Chromium can leave the old page at the other place.
- [x] **Step 4: Build the page** from the old `index.html`, `study.js` and `study.css`. Stories: `orb book connect-plug agent-play map question` (`#story`) and `phone-link share-copies`. The badge has 700 dots, the frame `{x: .5, y: .5, w: .44, h: .42}`, and shows `check` while the topic is mastered, else `question`.
  - Bind the inputs with `bind:group` and `bind:value`, which keep what was entered before the script loaded. Every press of a tab starts its question over, also the current tab's.
  - Charts here and on Research keep a width of 640 until they can measure themselves, so the built HTML holds them. A hidden one measures 0, which must not be used: `bind:clientWidth={null, (now) => now && (width = now)}`.
  - Add `src/hooks.ts`. Without it the dev server answers 404 to the pages' own links. Check that `/index.html` opens under `pnpm run dev`.

```ts
import type { Reroute } from "@sveltejs/kit/hooks";

/** The pages link to each other as research.html. A build has that file, the dev server only has /research. */
export const reroute: Reroute = ({ url }) => url.pathname.replace(/(\/index)?\.html$/, "") || "/";
```

  - Add `src/routes/+error.svelte`, which `404.html` shows: the title from the test, the heading "Page not found" and the link, to `resolve("/")` from `$app/paths` with `rel="external"`. A relative link would miss from a nested address.

- [x] **Step 5: Build, then compare** with `uv run --locked python -m tests.website.looks index`. Expected: 0 differ on every line. Fix the port, never the tool.
- [x] **Step 6: Run the checks and commit** `feat(website): port the study page`.

### Task 6: Research's scene, scores, ranks and numbers

**Files:**
- Create: `website/src/lib/scene.ts`, `website/src/lib/components/PinnedScene.svelte`, `website/src/lib/research/{rewind,ocr,ranking,results}.ts`
- Test: `website/src/lib/scene.test.ts`, `website/src/lib/research/{rewind,ocr,ranking}.test.ts`

**Interfaces:**

```ts
// scene.ts
export type SceneView = { c: CanvasRenderingContext2D; W: number; H: number; small: boolean; t: number }; // small: W < 700
export type Scene = { beats: readonly (readonly [start: number, text: string])[]; still: number; draw: (view: SceneView) => void };
export function lineAt(beats: Scene["beats"], t: number): string; // the last line that has started
// PinnedScene.svelte. Heights in vh above and at most 900 px wide; basis: the canvas's preferred height in px.
type Props = { id: string; title: string; label: string; scene: Scene; tall: number; narrow: number; basis: number };

// research/rewind.ts
export const rewind: Scene;
// research/ocr.ts
export const PAGE: string;
export const MISTAKES: readonly { name: string; reading: string; why: string }[];
export function score(page: string, reading: string): { recall: number; precision: number; words: number; pairs: number }; // words, pairs: F1
export function marked(text: string, other: string): { text: string; missing: boolean }[];
// research/ranking.ts
export const TARGET = 35;
export const TITLES: Readonly<Record<number, string>>;
export type Column = { name: string; short?: string; order: readonly number[] };
export const SEARCHES: readonly Column[]; // Keywords, Meaning, Weighted terms
export type Ranking = { active: readonly Column[]; rerank: boolean; score: Readonly<Record<number, number>>; combined: readonly number[]; final: readonly number[] };
export function rank(enabled: readonly boolean[], rerank: boolean): Ranking;
export function columns(ranking: Ranking): Column[]; // the active searches, Combined and, if on, Reranked
export function headline(ranking: Ranking): string;
export function explain(ranking: Ranking): string;
export function worth(ranking: Ranking, page: number): string; // reranker score, or "1/61 + 1/62 = 0.03252"
// research/results.ts
export type Source = { label: string; href: string };
export const SOURCES: Readonly<Record<string, Source>>;
export const QUERIES = 50, FILES = 200;
export const VERSIONS: readonly { name: string; hits: number; mrr: number; ms: number; note?: string; source: Source }[];
export const SPLITTER: { moves: readonly { query: number; before: number | null; after: number | null }[]; near: readonly [number, number]; seconds: readonly [number, number]; change: { low: number; middle: number; high: number }; source: Source };
export const REBUILD: { seconds: number; source: Source };
export const GATES: Readonly<Record<"questions" | "topics", { total: number; passed: number; real: number; realPassed: number; source: Source }>>;
export const CENSUS: { picture: number; mixed: number; text: number; blank: number; pages: number; files: number; source: Source };
export const TRIAL: { least: number; most: number; source: Source };
```

- [x] **Step 1: Write the failing unit tests** against `recorded/research.json`.
  - `rewind.test.ts`: `rewind.beats` and `still` equal the recording, and for every recorded frame `traceScene(rewind.draw, W, H, t)` equals it.
  - `ocr.test.ts`: for each mistake, the four scores to 2 decimals, and the missing words of `marked(PAGE, reading)` and `marked(reading, PAGE)`.
  - `ranking.test.ts`: for all 14 combinations, `final` with `worth`, `headline`, `explain`, and the chart's label made from `columns`: each as "Keywords: p. 33, p. 35, …", joined by ". ".
  - `scene.test.ts`: `lineAt([[0, "a"], [0.5, "b"]], t)` is "a" at 0 and 0.49, "b" at 0.5 and 1.
- [x] **Step 2: Run** `pnpm run test`. Expected: the four files fail to import.
- [x] **Step 3: Move the code** from the old `rewind.js`, `ocr-score.js`, `ranking.js` and `results.js`, numbers and order of drawing unchanged.
  - `results.ts` is the only place a measured number is written. The better, worse and unchanged counts, percentages and repeated values follow from it, and the scene's last line takes its 200, 56 and 257 from it. A sentence that spells a number out in words, such as the label of the moves chart, is a constant beside the data it describes.
  - Sources: rows 1 to 4 of `VERSIONS` are the Phase 3 record. Row 5, `SPLITTER` and `REBUILD` are the Phase 5a record (its spec's "Acceptance and fallback" has them all). `CENSUS`: page census. `TRIAL`: early trial. `GATES`: measurements and limits. The addresses are in the old `research.html`.
- [x] **Step 4: Write `PinnedScene.svelte`** from the old `scenes.js` and the `.rewind`, `.pin`, `.beat` and `.beats` rules.
  - It paints with fill and stroke `#e7eaee` and at most 2 device pixels per pixel: on scroll, once per frame and only within 50 px of the window, when the canvas changes size, and when the fonts are ready. `t` is the scrolled fraction from 0 to 1, or `still` with reduced motion. It asks for that setting at each paint, so it always agrees with the CSS.
  - The built HTML holds the first line and the full list of lines. The list is visually hidden, except with reduced motion: then the canvas is 520 px high whatever `basis` says, nothing is pinned, and the list replaces the single line. With `(scripting: none)` it is the same, and the empty canvas is hidden. Use media queries, not a class on `<html>`.
- [x] **Step 5: Run the checks and commit** `feat(website): type the research scene, scores, ranks and results`.

### Task 7: The Research page

**Files:**
- Create: `website/src/routes/research/+page.svelte`, `website/src/lib/research/*.svelte` (the OCR demo, the ranking demo and one component per chart: funnel, versions, moves, interval, gate, census)
- Delete, in the commit that adds the route: `website/static/{research.html,research.css,rewind.js,ocr-score.js,ranking.js,results.js}`
- Test: `tests/website/{scenes,test_research}.py`

**Interfaces:**
- Consumes: Task 4's components, Task 6's modules, the chart width rule from Task 5.
- Produces `lines_while_scrolling(page, scene_id: str) -> list[str]` in `scenes.py`: scrolls through a pinned scene in small steps and returns each new line it shows.

- [x] **Step 1: Write the failing browser tests** in `test_research.py`, on `research.html`. Expected values come from `recorded/research.json`.
  - `test_each_mistake_shows_its_scores`: five buttons, "Misread letters" pressed at first. Each shows its four scores, its marked words on both sides and its explanation.
  - `test_every_combination_of_searches`: all 14, by clicking. Heading, explanation and list match, and the only search left on is disabled.
  - `test_a_page_can_be_followed`: choosing p. 33 in the list presses it and keeps the focus on it. Clicking p. 12 in the chart presses p. 12 in the list. The switches, the list and the mistakes also work from the keyboard.
  - `test_the_scene_tells_its_nine_lines`: `lines_while_scrolling(page, "pipeline")` equals the recorded lines.
  - `test_reduced_motion_lists_the_scene`: all nine lines are visible and nothing is pinned.
  - `test_the_page_reads_without_javascript`: the nine lines, the setups table, "0.840", "11 of 350 passed", the 6, 37 and 7, and the five commands are visible.
  - `test_charts_follow_the_window`: after resizing from 1000 to 800 px wide, the `viewBox` of `#chart`, `#funnel`, `#moves` and `#interval` is as wide as the element.
  - `test_a_link_to_a_section_lands_on_it`: `research.html#results` opened directly, at 1440 and 375 px wide. After the fonts have loaded and 500 ms, the section's top is within 4 px of 84.
  - `test_the_paper_link_is_hidden`.
- [x] **Step 2: Run them.** Expected: only `test_the_page_reads_without_javascript` and `test_a_link_to_a_section_lands_on_it` fail. The old page writes its scene lines from a script, and it is still gliding down after 500 ms. The others describe today's behavior and pass on it.
- [x] **Step 3: Build the page** from the old `research.html`, `research.css` and the drawing code of the old scripts. Stories: `pipeline scan rows` (`#story`) and `rows memory`. Scene: `<PinnedScene id="pipeline" tall={560} narrow={480} basis={520}>`. Both demos start as today: the second mistake, and every search and the reranker on, following page 35. The ranking chart also measures its height, so its default is the height the CSS gives it. The funnel's height depends on its width, and it stands above other sections, so give it in CSS instead of from a script: `calc(min(13px, round(100cqw, 1px) / 40) * 10 + 62px)` inside a `container-type: inline-size` box. It rounds because the old script read `clientWidth`, which is rounded. The two gate charts also change height with their width, and the last story, `#start` and the footer stand below them. Each card (`.gates > div`) gets `container-type: inline-size`, and the chart gets, with `--dots` as its number of dots: `--wide: round(100cqw, 1px); --row: clamp(18, round(down, tan(atan2(var(--wide), 14px)) + 0.001, 1), 35); height: calc(round(up, var(--dots) / var(--row) - 0.001, 1) * var(--wide) / var(--row));`. Both 0.001 absorb rounding errors, which would make rows a dot short or add an empty row (Firefox does at 950 px). Nothing above `#results` then moves when the script starts.
- [x] **Step 4: Check that numbers are entered once.** `grep -rnE '0\.[0-9]{2}|\b(257|321|350|420|4,?224|624|579)\b' website/src/routes/research website/src/lib/research --include='*.svelte'` prints only drawing sizes, the scale from 0.6 to 0.9, BM25's `b = 0.75`, "at least 0.05 higher" and the invented sums of the "How a page earns its place" section. Those stay.
- [x] **Step 5: Build, then compare** with `uv run --locked python -m tests.website.looks research`. Expected: 0 differ on every line.
- [x] **Step 6: Run the checks and commit** `feat(website): port the research page`.

### Task 8: The Engineering page

**Files:**
- Create: `website/src/lib/engineering/{pen,board,run}.ts`, `website/src/routes/engineering/+page.svelte`
- Delete, in the commit that adds the route: `website/static/{engineering.html,engineering.css,engineering.js,site.css,swarm.js,story.js,scenes.js,commands.js}`
- Test: `website/src/lib/engineering/scenes.test.ts`, `tests/website/test_engineering.py`

**Interfaces:**
- Consumes: `Scene`, `SceneView` and `PinnedScene` (Task 6), `lines_while_scrolling` (Task 7).
- Produces: `pen(view: SceneView)` in `pen.ts`, and `board: Scene` and `run: Scene`.

- [ ] **Step 1: Write the failing tests.** `scenes.test.ts` compares `board` and `run` with `recorded/engineering.json` as `rewind.test.ts` does. `test_engineering.py`, on `engineering.html`:
  - `test_both_scenes_tell_their_lines`: 9 lines in `board` and 11 in `run`, as recorded.
  - `test_reduced_motion_lists_both_scenes` and `test_the_page_reads_without_javascript`: all 20 lines, the nine modules, the code excerpt and both tables are visible.
  - `test_the_code_excerpt_can_be_scrolled_from_the_keyboard`: it can take the focus.
- [ ] **Step 2: Run both.** Expected: the unit test fails to import, and the test without JavaScript fails on the old page.
- [ ] **Step 3: Move the scenes** from the old `engineering.js`, numbers and order of drawing unchanged. Its helpers share `c`, `W`, `H`, `small` and `fade` through the file. They become what `pen(view)` returns for one paint, with `fade` starting at 1 and round line caps and joins set, so two canvases never share state.
- [ ] **Step 4: Build the page** from the old `engineering.html` and `engineering.css`. Story: `orb boxes`, one step. Scenes: `board` with `tall={760} narrow={660}`, `run` with `tall={900} narrow={780}`, both `basis={560}`.
- [ ] **Step 5: Build, then compare** with `uv run --locked python -m tests.website.looks engineering`. Expected: 0 differ on every line, at the reduced-motion heights too.
- [ ] **Step 6: Check that the old site is gone.** `git ls-files website/static` lists only `fonts/`, `grain.png` and `mark.svg`. `git grep -nE '(site|study|research|engineering)\.css|(swarm|story|scenes|commands|study|rewind|ocr-score|ranking|results|engineering)\.js([^a-z]|$)' -- ':!docs/superpowers' ':!docs/prototypes' ':!tests/website/record.py' ':!website/recorded/frame-time.mjs'` prints nothing; correct any document it finds.
- [ ] **Step 7: Run the checks and commit** `feat(website): port the engineering page`.

### Task 9: Final checks and documents

**Files:**
- Modify: `website/README.md`, `docs/website.md`
- Delete: `tests/website/{old_site,record,looks}.py`, `website/recorded/frame-time.mjs`

- [ ] **Step 1: Compare all three pages once more:** `pnpm run build:test`, then `uv run --locked python -m tests.website.looks index research engineering`. Expected: 0 differ on every line.
- [ ] **Step 2: Measure once more:** `node recorded/frame-time.mjs` in `website/`. Expected: a ratio of at most 1.2. Put it in your note.
- [ ] **Step 3: Check the student install.** `uv build --all-packages --out-dir <a temporary folder>`, then list every wheel and archive in it. Expected: no path contains `website/`.
- [ ] **Step 4: Delete the four files above.** They need the old site and have done their work. The recordings and `trace.js` stay, because unit tests read them.
- [ ] **Step 5: Update the documents.** `docs/website.md`: its introduction and table link to `../website/src/routes/+page.svelte`, `../website/src/routes/research/+page.svelte` and `../website/src/routes/engineering/+page.svelte` instead of the prototype. `website/README.md`: the final folders, where to change a question, a measured number, a command or an object, and that `recorded/` holds what the hand-written site at `a21feea` drew.
- [ ] **Step 6: Run the checks and commit** `docs(website): describe the finished site`.
