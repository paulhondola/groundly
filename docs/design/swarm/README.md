# Swarm objects

Every object the silver dots become on the website. Open [index.html](index.html) to see them all. The shapes and the renderer are in [swarm.js](swarm.js).

| Object | Id | Action | Status |
| --- | --- | --- | --- |
| Orb | `orb` | Start | Agreed |
| Book | `book` | Index | Agreed |
| Ranked rows | `rows` | Search | Proposed |
| Plug | `connect-plug` | Connect an agent | Agreed |
| Topic map | `map` | Map | Agreed |
| Question mark | `question` | Test | Agreed |
| Check mark | `check` | Master a topic | From the first prototype |
| Dome | `sandbox-dome` | Sandbox an agent | Agreed |
| Joined boxes | `boxes` | Architecture, opens Engineering | Proposed |
| Bridge | `connect-bridge` | Connect an agent | Not used, kept for reference |
| Box | `sandbox-box` | Sandbox an agent | Not used, kept for reference |

The website draws the agent as `terminal`. The connect and sandbox objects can also draw it as `orb` or `helper`.

```js
const swarm = new Swarm(canvas, {object: 'orb'})
swarm.show('connect-plug', 'terminal')
swarm.scrub('book', 'connect-plug', .4, 'terminal') // hold a morph 40% of the way, for scrolling
```

To add an object, add an entry to `OBJECTS` in `swarm.js` whose `build` returns the points, then a row here.
