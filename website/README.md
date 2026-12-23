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

| Folder                 | What it holds                                                                                                                                                                                                                                   |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/app.css`          | The theme, element rules and the classes components share                                                                                                                                                                                       |
| `src/routes/`          | The pages: `/`, `/research`, `/engineering` and `/swarm`                                                                                                                                                                                        |
| `src/lib/study/`       | The practice question and its slide                                                                                                                                                                                                             |
| `src/lib/research/`    | The research page's scroll scene, demos, charts and measured numbers                                                                                                                                                                            |
| `src/lib/engineering/` | The engineering page's two scroll scenes                                                                                                                                                                                                        |
| `src/lib/components/`  | What the pages share: the top bar, scroll stories, pinned scenes and the command block                                                                                                                                                          |
| `src/lib/swarm/`       | The dot swarm. Its objects are catalogued in [docs/design/swarm](../docs/design/swarm/README.md)                                                                                                                                                |
| `static/`              | Copied into the build as it is: `grain.png`, `mark.svg` and `fonts/`, which holds Geist and Geist Mono, and Dune Rise for the name and the opening and closing titles. All are under the SIL Open Font License, with a licence file beside them |

The course, slide and past answers in the practice question are invented, and so are the slide and the ranked pages in the research demos.
