# Swarm objects

Every object the silver dots become on the website. Run the site and open `/swarm` to see them all. The shapes are in [website/src/lib/swarm/objects/](../../../website/src/lib/swarm/objects/), one file each, and the renderer is in [swarm.ts](../../../website/src/lib/swarm/swarm.ts). The hand-written pages still load their own copy, [website/static/swarm.js](../../../website/static/swarm.js).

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
const swarm = new Swarm(canvas, {object: orb})
swarm.show(connectPlug, 'terminal')
swarm.scrub(book, connectPlug, .4, 'terminal') // hold a morph 40% of the way, for scrolling
```

To add an object, add a file to `website/src/lib/swarm/objects/` that exports it, with a `build` that returns the dots, a line in `website/src/lib/swarm/catalogue.ts`, and a row here.
