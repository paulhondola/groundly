# Groundly website

Plain HTML, CSS and JavaScript, with no build step. Any static host can serve this folder.

```bash
python3 -m http.server 8000 -d website
```

Then open <http://localhost:8000>.

| File                                  | What it holds                                                                                                                                                 |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `index.html`, `study.css`, `study.js` | The study page and its practice question                                                                                                                      |
| `site.css`                            | Type, colour, the top bar and everything pages share                                                                                                          |
| `story.js`                            | Scroll stories: each `.story` lists its objects in `data-scenes`                                                                                              |
| `swarm.js`                            | The dot swarm. Its objects are catalogued in [docs/design/swarm](../docs/design/swarm/README.md)                                                              |
| `commands.js`                         | The command block that ends every page                                                                                                                        |
| `fonts/`                              | Geist and Geist Mono, and Dune Rise for the name and the opening and closing titles. All are under the SIL Open Font License, with a licence file beside them |

The course, slide and past answers in the practice question are invented.
