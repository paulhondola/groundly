# Swarm objects

Every object the silver dots become on the website. Open [index.html](index.html) to see them all. The shapes and the renderer are in [website/static/swarm.js](../../../website/static/swarm.js).

| Object | Id | Action | Status |
| --- | --- | --- | --- |
| Orb | `orb` | Start | Agreed |
| Book | `book` | Index | Agreed |
| Ranked rows | `rows` | Search | On Research |
| Plug | `connect-plug` | Connect an agent | Agreed |
| Topic map | `map` | Map | Agreed |
| Question mark | `question` | Test | Agreed |
| Check mark | `check` | Master a topic | From the first prototype |
| Dome | `sandbox-dome` | Sandbox an agent | Agreed |
| Play button | `agent-play` | Run the agent from Groundly | Agreed |
| Phone and orb | `phone-link` | Study from a phone | Agreed |
| One book, many | `share-copies` | Share a course | Agreed |
| Pipeline | `pipeline` | Swap one stage, opens Research | On Research |
| Scanned page | `scan` | Read a scan | On Research |
| Memory | `memory` | Learn a course (MeMo) | On Research |
| Joined boxes | `boxes` | Architecture, opens Engineering | Proposed |
| Bridge | `connect-bridge` | Connect an agent | Not used, kept for reference |
| Box | `sandbox-box` | Sandbox an agent | Not used, kept for reference |
| Speech bubbles | `agent-talk` | Run the agent from Groundly | Not used, kept for reference |
| Phone | `phone-screen` | Study from a phone | Not used, kept for reference |
| Paper plane | `share-plane` | Share a course | Not used, kept for reference |

The website draws the agent as `terminal`. The connect and sandbox objects can also draw it as `orb` or `helper`.

```js
const swarm = new Swarm(canvas, {object: 'orb'})
swarm.show('connect-plug', 'terminal')
swarm.scrub('book', 'connect-plug', .4, 'terminal') // hold a morph 40% of the way, for scrolling
```

To add an object, add an entry to `OBJECTS` in `website/static/swarm.js` whose `build` returns the points, then a row here.
