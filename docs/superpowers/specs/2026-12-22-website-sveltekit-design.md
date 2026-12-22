# Study page on SvelteKit

Status: draft, waiting for Paul's approval.

Move the public website's study page from hand-written JavaScript to SvelteKit, TypeScript and Tailwind, with the same look, copy and dot swarm.

## Why

Paul builds in TypeScript and Svelte, and the product page (`apps/web`) already does. The website should use the same stack, so that both are worked on in the same way. Speed is not a reason: the current swarm draws a frame in about 3 ms on an M1 Pro.

Two more pages, Research and Engineering, will follow. The header, footer, scroll stories and command block should be written once and shared.

## Goals

- The study page is a SvelteKit page that looks and behaves as it does today.
- The swarm is typed, with its shapes kept separate from the code that draws them, so that Three.js can later replace only the drawing.
- The site is checked in CI: lint, format, types, shapes, page behaviour and build.
- The page can be read without JavaScript: its text, the first practice question, the slide's text (hidden, as it is before an answer) and the commands are in the built HTML. The other two questions and the explanations appear only through use.

## Not in this work

- The Research and Engineering pages.
- Three.js, or any new swarm effect.
- Choosing a host, a domain or a deployment job.
- New copy or a redesign. `docs/website.md` asks for planned features to carry a status label. That check belongs to publication, not to this port.

**This would be a failure even if it works:** the page looks "almost" the same, the dots move differently, or the marketing page ends up inside the student install.

## Approaches

1. **Port the swarm as it is, on a 2D canvas (picked).** The dots stay identical, nothing is added to the download, and every ported shape can be compared with the original by machine. Large dot counts stay out of reach: 12,000 dots take 23 ms a frame.
2. **Redraw the swarm in Three.js.** A spike drew 40,000 dots with depth blur and glow in 2.5 ms, using the original shapes unchanged. It adds about 135 KB compressed, and at today's 3,000 dots without effects it looks the same. Paul chose to do this later, if at all.
3. **Add the page to `apps/web`.** Ruled out. That build is committed into the server package, so it would ship with every install, and it is a client-rendered app whose HTML is empty.
4. **Svelte without SvelteKit.** Ruled out. Pre-rendering and routing would have to be built by hand for the pages that follow.

## Where it lives

The project replaces the contents of `website/`. It is a standalone pnpm package with its own lockfile, as `apps/web` and `factory` are. It copies the toolchain and versions of `apps/web`: Vite+ (`vp`), SvelteKit with its settings inside `vite.config.ts`, `adapter-static`, Svelte 5, Tailwind 4, strict TypeScript, and the same lint and format rules, including the ban on import cycles.

It shares no code with `apps/web`. It has its own dark theme.

| Path | Holds |
| --- | --- |
| `src/lib/swarm/` | Shapes, the object catalogue and the canvas renderer |
| `src/lib/components/` | Top bar, footer, scroll story, swarm canvas, command block |
| `src/lib/study/` | Practice question, slide, mastery row and their data |
| `src/routes/+page.svelte` | The study page |
| `src/routes/swarm/` | The object catalogue, for us |
| `static/` | Mark, and the font licences |

Every route is pre-rendered. The build goes to `website/build` and is not committed, because nobody installs it. A `BASE_PATH` environment variable sets the base path, so that the site also works under a sub-folder such as GitHub Pages uses. All internal links and assets respect it. A `404.html` is built.

## The swarm

**Shapes.** All 20 objects and three agent drawings move over with their numbers unchanged. A shape is still a function from a dot count and an agent to a list of dots. A dot is either still (position, brightness, size) or moving (a path function, a starting point, a speed, an offset, brightness, size). These two become a TypeScript union. The random seed is still reset before each object is built, so a shape is always the same. Shape code uses no browser API.

**Renderer.** The `Swarm` class keeps its behaviour: `show`, `scrub` and `pause`, the morph timing, the resize and visibility observers, and drawing only while visible. It gains `destroy()`, which stops the frame loop and disconnects both observers. It is created only in the browser. There is no renderer interface: the module boundary is enough until a second renderer exists.

**In Svelte.** One component owns a canvas and its `Swarm`, and destroys it on unmount. Dots, scroll position and frame state never enter Svelte's reactive state. The scroll handler calls `scrub` directly.

**Scroll stories.** A story takes its list of objects and its steps. The rule for a story with one more object than steps, the easing, the 900 px switch between layouts, and the dot counts (3,000 wide, 2,200 narrow) stay as they are. "Pause motion" still pauses both stories together, and leaves the mastery badge alone.

**The catalogue.** `docs/design/swarm/index.html` loads the old `swarm.js`, so it moves to the `/swarm` route with everything it does now. No page links to it, and it is marked `noindex`. `docs/design/swarm/README.md` stays the written list, with its links and its "add an object" steps corrected.

## The page

- **Markup and copy** move over word for word from the branch as it stands when the work starts.
- **Styling.** Tailwind holds the colours, fonts, spacing and layout. The stage glow and masks, the grain, the icon dot animation and the Dune Rise titles stay as CSS, scoped to their component where they belong to one.
- **Practice question.** Questions become typed data, and answers, submission and mastery become Svelte state. No HTML is built from strings. Behaviour is unchanged: three question types, one check at a time, the slide hidden until an answer is given, written answers shown as waiting for review, and mastery at nine of the last ten.
- **Slide drawing.** The thread diagram keeps its sizes and its narrow layout.
- **Command block.** The commands are in the built HTML. Copy keeps its fallback, which selects the text when the clipboard is refused.
- **Navigation.** The Research and Engineering links are removed from the top bar and footer until those pages exist. The top bar keeps Study and GitHub, and the footer keeps GitHub. The two pages' icons go too, and can be taken from Git history when the pages arrive.
- **Fonts.** Geist, Geist Mono and Dune Rise are served from the site, with their licences published beside them.

Accessibility stays at least as good as today: keyboard use of the question and the tabs, visible focus, status messages announced, the decorative canvases hidden from screen readers. With reduced motion, the dots hold still, each scene switches at its midpoint, and the pause buttons are hidden.

## Checks

- **Shapes:** before the old file is deleted, a one-off script records sample dots from it, for every object and every agent it can be drawn with, including moving dots at several moments. The recorded file is committed, and a test compares the new shapes with it within a small tolerance.
- **Drawing:** the same recording holds the dot positions, sizes and brightness the old renderer draws for several morphs, part-way and complete. The new renderer must match.
- **Behaviour:** `tests/website/` runs Playwright for Python on the built site, as `tests/browser` does for the product page. It covers the practice question, the tabs, copy, pause, reduced motion, the page text with JavaScript off, and no console errors. Without a build, these tests skip on a developer's machine and fail in CI.
- **CI:** a `website` job runs install, lint, format, types, unit tests and build, then `tests/website`.
- **Looks:** once, at the end of the work, old and new pages are compared by screenshot at 1440, 768 and 375 px, at every scene and section, with motion paused at the same moment. Differences beyond anti-aliasing are fixed. The removed links are the only accepted change.

## Done when

1. `website/` builds to static files that work at the root and under a sub-folder.
2. No old `website/*.js`, `*.css` or `index.html` remains, and nothing links to them.
3. Every check above passes, locally and in CI.
4. The study page's JavaScript is at most 60 KB compressed.
5. The swarm's script time per frame is no more than a fifth above the old one's, on the same machine.
6. Leaving a page with a swarm stops its frame loop.
7. The student install is unchanged: nothing from `website/` is in any Python package.
8. `website/README.md`, `AGENTS.md` (workspace table), the frontend rule in `.claude/rules/conventions.md` and the frontend entry in the v2 architecture spec describe the website, in the same pull request. `docs/website.md`, which says to keep Research and Engineering in the header, says instead that each link arrives with its page.

## Before starting

- The session now working on `codex/website-swarm` finishes first. The port starts from that branch's tip, and later edits to the old files would have to be ported by hand.
- `main` is merged into the branch, which is more than 40 commits behind. `main` may change again when 8a and 9a land. Both edit the architecture spec, so this work changes only the frontend entry there.
- `docs/prototypes/website/` stays. Research and Engineering will be built from it.

## Left to the builder

File names and component splits inside the folders above, which CSS becomes utilities, how the sample recording is stored, and the order of the work.
