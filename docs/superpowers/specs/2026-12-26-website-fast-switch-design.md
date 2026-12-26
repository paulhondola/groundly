# Website: fast page switches, and a phone that forms

Status: approved on 2026-12-26.

Two small changes to the public site in `web/`. Switching between Study, Research and Engineering shows the new page's text almost at once. On Study, the phone forms out of dots as it scrolls in.

## Why

**The switch.** Paul finds the time between a click and the new page, text included, too long. The dots are not the problem. Every link loads a whole page and nothing is fetched ahead, so the old page stays until two waits in a row are over: one for the page, then one for its styles. On the live site, text showed 0.3 to 1.1 s after the click in Chromium. Most plain downloads of one page took 0.2 to 0.7 s, but some took 2 s or more.

**The phone.** It is the only large swarm shape that is already complete when it scrolls into view.

## Goals

- Once the site's copy is saved, a switch needs no network, and the text shows within about 0.2 s on a laptop.
- The question mark, the last shape before the phone, becomes the phone as it scrolls in, and turns back on the way up.

**Not included:** the dotted diagrams, the practice badge, the 1.3 s the dots take to settle, and a visitor's very first page.

**It fails even if it works when** a visitor is stuck on an old version, or the dots no longer carry over between pages.

## Approaches for the switch

Measured on a local copy with 150 ms of delay per request, click to first text:

| Approach | Chromium | WebKit | Trade-off |
| --- | --- | --- | --- |
| Today | 408–615 ms | 384–505 ms | |
| **A. Keep a copy of the site in the browser** | 93–221 ms | 41–164 ms | After a publish, a visitor can see the old version once |
| B. Fetch the other pages ahead | 88–326 ms | 370–967 ms | Least code, but no gain in WebKit, and the copy expires after 10 minutes |
| C. Switch without reloading | not measured | not measured | Rebuilds how pages share the swarm, and Back can show the wrong page |

**A was Claude's pick, and Paul approved it.** It is the only measured one that is fast in both browsers. Links still load whole pages, as the [SvelteKit port](2026-12-22-website-sveltekit-design.md) decided.

## Design

**The phone.** `AWAY` in `web/src/routes/+page.svelte` becomes `[question, phoneLink, shareCopies]`. With one more object than steps, a story already plays its first morph while it scrolls into view, as the memory section on Research does. A trial build showed it working at 1440 and 375 px.

**The copy.** A service worker in `web/src/service-worker/`. SvelteKit builds and registers it, and lists the site's files for it.

- **Saves** the three pages and the scripts, styles, fonts and images they use, about 270 KB compressed. It leaves out `/swarm`, `share.png`, `llms.txt` and `sitemap.xml`.
- **Answers** from the copy first, and from the network for anything not in it. The site's root address and `index.html` are the same page.
- **Updates** as a whole. Each build has its own copy, downloaded past the browser's 10-minute cache so that two versions never mix. A page from another build fails the update. The new copy takes over when it is complete. The one before it stays for one more publish, so that a page still loading gets its scripts and styles; older ones are deleted. If a download fails, the new copy is deleted and the old one stays. Each page also asks for a new build itself, because a busy browser can put that off.

| Case | What happens |
| --- | --- |
| A click before the copy is complete | The page loads from the network, as today |
| The first page opened after a publish | It can be the old version. The next one is new, once the new copy is complete |
| Offline, with a complete copy | All three pages open |
| Workers unsupported or blocked, or storage full or failing | As today |
| The worker itself is broken | Publishing a worker that deletes its copy and unregisters itself brings visitors back to the network |

## Checks

- **Unit:** none new. The story's timing with one extra object is already tested.
- **Browser (`tests/web/`), phone:** as it enters the window it is not yet the phone; once its section fills the window it is. With reduced motion it is never shown part-way.
- **Browser, switch:** with the copy complete, all three pages open with the network off, at the root and under `/groundly/`. A second build replaces the first, and a third removes the first one's copy. A page still loading during an update gets its files. A failed update keeps the old copy only.
- **Browser, dots:** with the worker in charge, they carry over. In quick switches, Chromium sometimes reveals the page a moment before they are drawn. That also happens without the worker, in 4 of 18 switches against 6 of 18 with it, and never in 18 in WebKit. So this work leaves it alone.
- **Existing tests** run with workers blocked, so that they keep testing the pages as served.
- **Live, after publishing:** the switch times are measured again, in Chromium and WebKit.

**Left to the builder:** names, and how the file list is filtered.
