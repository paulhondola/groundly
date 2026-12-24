# Website on SvelteKit

Status: approved on 2026-12-22, for all three pages.

Move the public website's three pages, Study, Research and Engineering, from hand-written JavaScript to SvelteKit, TypeScript and Tailwind, with the same look, copy and dot swarm.

## Why

Paul builds in TypeScript and Svelte, and the product page (`apps/web`) already does. The website should use the same stack, so that both are worked on in the same way. Speed is not a reason: the current swarm draws a frame in about 3 ms on an M1 Pro.

All three pages exist in `website/` as plain HTML, CSS and JavaScript. Their header, footer and command block are repeated in each file. They should be written once and shared, as the scroll stories and pinned scenes already are.

## Goals

- Study, Research and Engineering are SvelteKit pages that look and behave as they do today.
- All three pages, and the links between them, work at every step of the move.
- The swarm is typed, with its shapes kept separate from the code that draws them, so that Three.js can later replace only the drawing.
- The site is checked in CI: lint, format, types, shapes, page behaviour and build.
- Every page can be read without JavaScript: its text, tables, measured numbers and commands are in the built HTML. On Study that includes the first practice question and the slide's text (hidden, as it is before an answer). The other two questions and the explanations appear only through use. On Research and Engineering it includes every line of the pinned scenes, which today exist only in the scripts.

## Not in this work

- Three.js, or any new swarm effect.
- Choosing a host, a domain or a deployment job.
- A limit on the size of the scripts. Paul set none.
- New copy or a redesign. The OCR results, the second ranking method and the paper link are added when Paul has them, not by this port. `docs/website.md` asks for planned features to carry a status label. That check belongs to publication, not to this port.

**This would be a failure even if it works:** a page looks "almost" the same, the dots move differently, a page or its link disappears part-way, or the marketing site ends up inside the student install.

## Approaches

1. **Port the swarm as it is, on a 2D canvas (picked).** The dots stay identical, nothing is added to the download, and every ported shape can be compared with the original by machine. Large dot counts stay out of reach: 12,000 dots take 23 ms a frame.
2. **Redraw the swarm in Three.js.** A spike drew 40,000 dots with depth blur and glow in 2.5 ms, using the original shapes unchanged. It adds about 135 KB compressed, and at today's 3,000 dots without effects it looks the same. Paul chose to do this later, if at all.
3. **Add the page to `apps/web`.** Ruled out. That build is committed into the server package, so it would ship with every install, and it is a client-rendered app whose HTML is empty.
4. **Svelte without SvelteKit.** Ruled out. Pre-rendering and routing would have to be built by hand for three pages.

## Where it lives

The project replaces the contents of `website/`. It is a standalone pnpm package with its own lockfile, as `apps/web` and `factory` are. It copies the toolchain and versions of `apps/web`: Vite+ (`vp`), SvelteKit with its settings inside `vite.config.ts`, `adapter-static`, Svelte 5, Tailwind 4, strict TypeScript, and the same lint and format rules, including the ban on import cycles.

It shares no code with `apps/web`. It has its own dark theme.

| Path | Holds |
| --- | --- |
| `src/lib/swarm/` | Shapes, the object catalogue and the canvas renderer |
| `src/lib/components/` | Top bar, footer, scroll story, pinned scene, swarm canvas, command block |
| `src/lib/study/` | Practice question, slide, mastery row and their data |
| `src/lib/research/` | The page's sections, the rewind scene, OCR scoring demo, ranking demo, result charts and their data |
| `src/lib/engineering/` | The two pinned scenes: requests through the core, and a sandboxed agent run. Also the section on Core's modules |
| `src/routes/+page.svelte` | The study page |
| `src/routes/research/`, `src/routes/engineering/` | The other two pages |
| `src/routes/swarm/` | The object catalogue, for us |
| `static/` | Mark, grain, the home-screen icon, the picture for shared links, `sitemap.xml`, `llms.txt`, the fonts with their licences and, until they are ported, the old pages |

Every route is pre-rendered. The build goes to `website/build` and is not committed, because nobody installs it. A `BASE_PATH` environment variable sets the base path, so that the site also works under a sub-folder such as GitHub Pages uses. All internal links and assets respect it. A `404.html` is built. It says that the page wasn't found and links to Study. It also does so without JavaScript.

## Order of the move

One page at a time: Study first, because it sets up everything shared, then Research, then Engineering.

- **An old page stays until its replacement is ready.** When the SvelteKit project is set up, `research.html`, `engineering.html` and the old files they load move unchanged into `static/`. They use relative links, so they keep working there and under a sub-folder. Lint and format skip them.
- **Addresses stay the same.** The pages remain `index.html`, `research.html` and `engineering.html` in the build, and the links between them keep those names for good. Every link loads the whole page, as today, so the site works on any static host. SvelteKit's own routing between pages is not used, because it can show the wrong page after Back when an address ends in `.html`.
- **Each port deletes its old page in the same commit**, along with any old file that nothing else loads. `site.css`, `swarm.js`, `story.js`, `scenes.js` and `commands.js` therefore go last, with Engineering.
- **Content has one home at a time.** A change to a page goes into the old file until its port starts, and into the new one from then on.

## The swarm

**Shapes.** All 20 objects and three agent drawings move over with their numbers unchanged. Five of them were [deleted later](#layout-and-css). A shape is still a function from a dot count and an agent to a list of dots. A dot is either still (position, brightness, size) or moving (a path function, a starting point, a speed, an offset, brightness, size). These two become a TypeScript union. The random seed is still reset before each object is built, so a shape is always the same. Shape code uses no browser API. All of them move with Study, including those only Research and Engineering use.

**Renderer.** The `Swarm` class keeps its behaviour: `show`, `scrub` and `pause`, the morph timing, the resize and visibility observers, and drawing only while visible. While nothing happens but the dots' own motion, it draws about 30 times a second. It gains `destroy()`, which stops the frame loop and disconnects both observers. It is created only in the browser. There is no renderer interface: the module boundary is enough until a second renderer exists.

**In Svelte.** One component owns a canvas and its `Swarm`, and destroys it on unmount. Dots, scroll position and frame state never enter Svelte's reactive state. The scroll handler calls `scrub` directly.

**Scroll stories.** A story takes its list of objects and its steps. The rule for a story with one more object than steps, the easing, the 900 px switch between layouts, and the dot counts (3,000 wide, 2,200 narrow) stay as they are. "Pause motion" pauses both stories and the mastery badge together. A paused badge still changes shape when an answer masters the topic.

**The catalogue.** `docs/design/swarm/index.html` loads the old `swarm.js`, so it moves to the `/swarm` route with everything it does now. Its comparisons were [deleted later](#layout-and-css). No page links to it, and it is marked `noindex`. `docs/design/swarm/README.md` stays the written list, with its links and its "add an object" steps corrected.

**Pinned scenes.** Research has one and Engineering has two: a canvas stays in place while scrolling plays a drawing, with one line of text at a time. They are not part of the swarm. One component replaces `scenes.js`. It takes the lines, the drawing function and the moment to show when nothing moves. With reduced motion, or on a screen too low or narrow for the drawing, nothing is pinned: one still drawing, with every line listed. A pinned scene shows which line it has reached and a link past its end. The drawing functions depend only on what they are given: the canvas, its size, the ink and background colours, and the time from 0 to 1.

## The pages

### Shared

- **Markup and copy** move over word for word from the branch as it stands when the work starts.
- **Styling.** Tailwind holds the colours, fonts, spacing and layout. The stage glow and masks, the grain, the icon dot animation and the Dune Rise titles stay as CSS, scoped to their component where they belong to one. [Layout and CSS](#layout-and-css) says which file that CSS is in.
- **Command block.** The commands are in the built HTML. Copy keeps its fallback, which selects the text when the clipboard is refused.
- **Scrolling.** Links inside a page still glide, and a reload, or Back from another page, still returns to the same place at once. Safari is the exception: on a reload it waits for the scripts, as today, and at an address that names a section it can show that section for a moment first. One more thing changes: opening an address that names a section, such as `research.html#results`, lands there at once instead of gliding down the whole page.
- **Navigation.** The top bar and footer keep all their links and page icons. The current page is marked, as it is today.
- **Fonts.** Geist, Geist Mono and Dune Rise are served from the site, with their licences published beside them.

### Study

- **Practice question.** Questions become typed data, and answers, submission and mastery become Svelte state. No HTML is built from strings. Behaviour is unchanged: three question types, one check at a time, the slide hidden until an answer is given, written answers shown as waiting for review, and mastery at nine of the last ten.
- **Slide drawing.** The thread diagram keeps its sizes and its narrow layout.

### Research

- **Ranking demo.** The searches, their order and the reranker's scores become typed data, and the switches become Svelte state. At least one search always stays on.
- **OCR scoring demo.** The scoring stays a pure function that counts as Groundly's benchmark does.
- **Results.** The measured numbers become one typed data file, each with its source link. The charts and the text beside them read from it, so a new measurement is entered once. A sentence that spells a number as a word stands beside its data in that file.
- **Paper link.** It stays hidden until there is a paper.

### Engineering

- **Tables and code excerpt** move over as markup. The page has no interactive demo beyond its scroll scenes.

### Accessibility

Accessibility stays at least as good as today: keyboard use of the question, the tabs and the Research demos, visible focus, status messages announced, the decorative canvases hidden from screen readers. With reduced motion, the dots hold still, each scene switches at its midpoint, and the pause buttons are hidden. The dots follow the setting while the page is open.

## Layout and CSS

Decided on 2026-12-24, after the port, for [issue 86](https://github.com/paulhondola/groundly/issues/86). The folders above stay. Visitors see no difference. The colours, the CSS files and both page splits are done.

- **A long page is split by section.** Each section of Research becomes a component in `src/lib/research/sections/`, and the page keeps its scroll stories, its pinned scene and the order of its sections. On Engineering only "Nine modules" moves, because it holds most of that page's CSS. Study's page stays in one file.
- **A component's CSS is in a file beside it.** `Versions.svelte` loads `Versions.css` with `<style src="./Versions.css"></style>`, and the CSS still applies to that component only, except inside `:global`. Svelte ignores `src`, so a small preprocess step in `vite.config.ts` reads the file. Pages have no CSS file: what they share is in `src/app.css`.
- **The type check fails on warnings,** so that a rule nothing uses, such as one left by a misspelt class, is noticed.
- **Colours have names.** A colour used in more than one place is in the theme in `src/app.css`, named for what it is for. Canvas drawings and charts read the same names. A colour used once may stay where it is used.
- **Shared data has one home:** the list of pages in one file, and the address and commit of the linked source in another. `sitemap.xml`, `llms.txt` and the lists in the tests stay separate, because the tests compare them.
- **The recorded drawings stay.** They caught wrong drawings that the browser tests missed.
- **Rejected dot objects go.** Five objects that were never used on a page are deleted, with the comparisons on `/swarm` that showed them. The dome in the [object list](../../design/swarm/README.md) is marked "Agreed" but is on no page except `/swarm`, so whether it stays is still open.

Three layouts were compared with leaving Research as it was, by adding the same second comparison card to each: sections as components, the same with CSS modules, and everything beside the route. The change took about as many new lines in all four, so the split is for finding things, not for smaller changes.

| Option | Why not |
| --- | --- |
| Everything for one page beside its route | Moves 16 more files, and Study, at the root of `src/routes/`, has no folder of its own |
| Research in one file | 924 lines, 265 of them CSS that doesn't show which section it belongs to, and it grows with every comparison |
| Sections with `<style>` blocks | The fallback if the preprocess step is ever dropped. It needs no build step, but the CSS stays in the `.svelte` files, where it is most of `Practice` and `Versions` |
| CSS modules | Nothing reports a misspelt class, rules on plain elements apply to the whole page, and tests can't select by class |
| Tailwind for everything | Tried on `Versions`: fewer lines, but mostly one-off values in brackets, a heavier page, and misspelt classes go unnoticed |

The combination was tried on a copy before it was chosen: every element kept its size, text and style at 1440, 768 and 375 px, and all tests passed. If the preprocess step ever stops working, the build and the type check still pass, but the browser tests fail.

The work goes in this order, one pull request each: colours, the CSS files of every component there is now (with the preprocess step and the stricter type check), the Research split, the Engineering split, then the shared data and the rejected dot objects.

## Checks

- **Shapes:** before the old file is deleted, a one-off script records sample dots from it, for every object and every agent it can be drawn with, including moving dots at several moments. The recorded file is committed, and a test compares the new shapes with it within a small tolerance.
- **Drawing:** the same recording holds the dot positions, sizes and brightness the old renderer draws for several morphs, part-way and complete. The new renderer must match.
- **Pinned scenes:** the same script records what each old scene draws at several moments, wide and narrow, before its page is ported. The new scene must match. A later, deliberate change to a scene updates its recording in the same commit.
- **OCR scores and ranks:** unit tests hold the scores of the five mistakes and the order for every combination of switches, taken from the old page.
- **Behaviour:** `tests/website/` runs Playwright for Python on the built site, as `tests/browser` does for the product page. It covers the practice question, the tabs, copy, pause, reduced motion, each page's text with JavaScript off, every link between pages in both the finished build and each step on the way, the Research demos, and no console errors. Without a build, these tests skip on a developer's machine and fail in CI.
- **CI:** a `website` job runs install, lint, format, types, unit tests and build, then `tests/website`.
- **Looks:** as each page is ported, old and new are compared by screenshot at 1440, 768 and 375 px, at every scene and section, with motion paused at the same moment. Differences beyond anti-aliasing are fixed.

## Done when

1. `website/` builds to static files that work at the root and under a sub-folder.
2. All three pages are ported, no old page, script or stylesheet remains in `website/` or `website/static/`, and nothing links to them.
3. Every check above passes, locally and in CI.
4. The swarm's script time per frame is no more than a fifth above the old one's, on the same machine.
5. Leaving a page stops its swarm's frame loop and removes its pinned scenes' listeners.
6. The student install is unchanged: nothing from `website/` is in any Python package.
7. `website/README.md`, `AGENTS.md` (workspace table), the frontend rule in `.claude/rules/conventions.md` and the frontend entry in the v2 architecture spec describe the website, in the same pull request. `docs/website.md` links to the three pages in `website/` instead of the prototype.

## Before starting

- The port starts from the tip of `codex/website-swarm`, which has all three pages since `5a7bd0d`.
- `main` is merged into the branch, which is more than 40 commits behind. `main` may change again when 8a and 9a land. Both edit the architecture spec, so this work changes only the frontend entry there.
- `docs/prototypes/website/` stays as a record. Nothing is ported from it.

## Left to the builder

File names and component splits inside the folders above, which CSS becomes utilities, how the sample recordings are stored, and the order of the work within each page.
