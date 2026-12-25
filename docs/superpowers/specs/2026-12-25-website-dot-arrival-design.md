# Website: the dots arrive

Status: approved on 2026-12-25.

When a page opens, its dots gather into the first shape. When a visitor moves between pages, the dots of the shape they were looking at become the new page's shape.

## Why

Today the first shape is already complete when a page opens, and a page switch is only a fade. Paul wants both: an arrival, and a visible connection between the pages.

This adds a dot effect, which the [SvelteKit port](2026-12-22-website-sveltekit-design.md) excluded from its own scope. Nothing else in that spec changes: every link still loads the whole page.

## Goals

- **First visit:** the dots start scattered and gather into the shape in about 1.3 s.
- **Page switch:** they start exactly where they were on the page before.
- Scrolling during the arrival bends it, with no jump.

**Not included:** the pinned scenes (they aren't dots), the practice badge, `/swarm`, new shapes, client-side routing.

**It fails even if it works when** text is harder to read during the arrival, a visitor has to wait for it, or a page shows dots left over from an earlier visit.

## Approaches

1. **Hand the dots over between full page loads (picked by Paul).** The old page saves its dots and the new page starts from them. Links, Back and the static build stay as they are. The new page has no dots until its scripts run.
2. **Switch pages without reloading, with one shared canvas.** Seamless, but the stories would have to share a canvas outside the pages, and SvelteKit's routing can show the wrong page after Back when addresses end in `.html`.
3. **Let the browser blend the pages.** Dropped: it fades between two pictures, and the dots don't move.

**The gap in approach 1 showed, and a script closes it.** The gap runs from the new page's first picture to its first dots. Before the work, 24 page switches on the published site took a median of 28 ms (1440 px) and 25 ms (375 px) in Chromium. The work without that script was measured on a local build of the site, 12 switches each:

| Browser | 1440 px, median (longest) | 375 px, median (longest) |
| --- | --- | --- |
| Chromium | 41 ms (98) | 37 ms (90) |
| WebKit | 63 ms (152) | 64 ms (104) |
| Chromium, processor slowed 4 times | 147 ms (369) | 150 ms (305) |

The site without this work has about the same gap on the slowed processor (medians of 107 to 138 ms, against 117 to 144 ms in the same runs). But on film the old page's dots fade out before the new page's appear: for one 40 ms picture in Chromium and WebKit, and for about 240 ms on the slowed processor, which is longer than the fade. Playwright's WebKit is close to Safari but isn't Safari. Firefox was not measured.

So a short script at the end of `app.html` draws the saved dots before the page first shows, and a `rel="expect"` link in its head makes the browser wait for that. The fade then runs between two pictures with the same dots. On film the empty pictures are gone in both browsers. On the slowed processor one 40 ms picture is dimmer than the rest. The dots were there in time in 24 of 24 switches in Chromium and in WebKit. On a slow phone connection (1.6 Mbit/s, 150 ms) the wait cost a first visit nothing on Research and 44 ms on Study.

A page switch pays for it too, because the new page shows once its dots are drawn. From Study to Research at 1440 px in Chromium, 10 switches each, the new page first showed after a median of 118 ms, against 101 ms without this work. On the slowed processor it was 378 ms against 293 ms.

One stage can still look empty. On a phone, the text's band is opaque. If a visitor leaves while a shape is low on the screen, its dots start behind the next page's band and take 0.6 to 0.9 s to rise into view. The text stays readable. Starting from the scatter there would avoid it, but would give up starting where the dots were.

## Design

**One extra step in the renderer.** `Swarm.draw()` works out where each dot belongs, as now, then moves it part of the way back towards its starting place. This arrival has its own progress, separate from the scroll morph's, because a story calls `scrub` at once and on every scroll. The target is always the live scroll position, so scrolling needs no special case. Frames run at full rate until it ends. Dots leave at staggered times, as in a morph, but any swirl scales with the distance a dot travels, so that a dot already in place doesn't move.

**The handover.** On `pagehide`, the story on screen saves to `sessionStorage` each dot's position in the window, size and brightness, and the swarm's clock. The clock comes too, so that a turning shape keeps its angle. On every page, the script in `app.html` is the only one that reads them: it deletes them, decides whether this page may have them, draws them and leaves them in memory for the story on screen to take. It draws the dots as `Swarm` does, so a change to how a dot looks, or to the kind of canvas, changes both.

**When the dots start scattered instead:** a first visit, a reload, arriving from another site or a typed address, a page left with no story on screen, a different number of dots, or storage that is empty or blocked. Saved dots are used only when the browser reports an ordinary navigation, from the page that saved them, less than 10 s before.

**Only a story's swarm takes part,** by asking for it. A story that is off screen when the page opens skips its arrival, so that it can't play later over the scroll morph.

| Case | What happens |
| --- | --- |
| Top of Study to top of Engineering | The orb becomes the two boxes, which are complete at the top of Engineering |
| Reload part-way down a story | The dots gather into the shape that belongs there |
| Back, page kept in memory | The page returns as it was left, with no arrival |
| Pause pressed during the arrival | It ends at once, on the finished shape |
| Reduced motion, from the start or switched on | The finished shape, at once |

**Claude's calls, for Paul to check:** the 1.3 s, which is the timed morph's length today; the scatter staying loosely around the shape's own area, so that it doesn't cover the story text; and the cases in the table.

**Left to the builder:** names, the saved format, and the exact scatter and easing.

## Checks

- **Unit (`web/src/lib/swarm/swarm.test.ts`):** the first frame matches the saved dots; the last matches the normal drawing; a scroll during the arrival causes no jump; orb to orb stays in place; pause and reduced motion end it. The recorded drawings still match unchanged.
- **Browser (`tests/web/`):** clicking a real link carries the dots over; a reload, and a return from another site, start scattered; reduced motion shows the finished shape at once; blocked storage causes no error.
- **Existing tests** that compare canvas pictures or measure scroll easing wait for the arrival to end. They are not loosened.
- **By eye:** both effects at 1440 and 375 px, in Chromium and Safari, with the text readable throughout. If the gap shows, stop and bring it back to Paul.
