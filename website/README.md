# Groundly website

A standalone, pre-rendered SvelteKit project that builds to static files any static host can serve. It needs Node and pnpm; the tests also need uv.

In `website/`:

```bash
pnpm install
pnpm run dev          # then open http://localhost:5173/index.html
pnpm run build        # static files in build/; BASE_PATH=/name for a sub-folder
pnpm run lint && pnpm exec vp fmt --check && pnpm run check
pnpm run build:test   # build/ for the root and build-sub/ for /groundly/
```

The behavior tests use those two builds. From the repository root:

```bash
uv run --locked playwright install --only-shell chromium
uv run --locked pytest tests/website -q
```

| Folder    | What it holds                                                                                                |
| --------- | ------------------------------------------------------------------------------------------------------------ |
| `src/`    | The SvelteKit project: the theme in `app.css`, the routes                                                    |
| `static/` | Copied into the build as it is: fonts and their licences, `grain.png`, `mark.svg` and the hand-written pages |

The files of the hand-written pages, all in `static/`:

| File                                                    | What it holds                                                                                                                                                 |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `index.html`, `study.css`, `study.js`                   | The study page and its practice question                                                                                                                      |
| `research.html`, `research.css`                         | The research page. Its numbers are written in the HTML, each beside a link to its source                                                                      |
| `rewind.js`, `ocr-score.js`, `ranking.js`, `results.js` | The research page's scroll scene, OCR scoring demo, ranking demo and result charts                                                                            |
| `engineering.html`, `engineering.css`, `engineering.js` | The engineering page and its two scroll scenes                                                                                                                |
| `site.css`                                              | Type, colour, the top bar and everything pages share                                                                                                          |
| `story.js`                                              | Scroll stories told by the swarm: each `.story` lists its objects in `data-scenes`                                                                            |
| `scenes.js`                                             | Pinned scroll scenes drawn on a canvas, with a still version for reduced motion                                                                               |
| `swarm.js`                                              | The dot swarm. Its objects are catalogued in [docs/design/swarm](../docs/design/swarm/README.md)                                                              |
| `commands.js`                                           | The command block that ends every page                                                                                                                        |
| `fonts/`                                                | Geist and Geist Mono, and Dune Rise for the name and the opening and closing titles. All are under the SIL Open Font License, with a licence file beside them |

The course, slide and past answers in the practice question are invented, and so are the slide and the ranked pages in the research demos.
