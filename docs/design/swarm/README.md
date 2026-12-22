# Swarm objects

Every object the silver dots become on the website. Open [index.html](index.html) to see them all. The shapes and the renderer are in [swarm.js](swarm.js).

| Object | Id | Action | Status |
| --- | --- | --- | --- |
| Orb | `orb` | Start | Agreed |
| Book | `book` | Index | Agreed |
| Ranked rows | `rows` | Search | Proposed |
| Bridge | `connect-bridge` | Connect an agent | Bridge or plug, to decide |
| Plug | `connect-plug` | Connect an agent | Bridge or plug, to decide |
| Topic map | `map` | Map | Agreed |
| Question mark | `question` | Test | Agreed |
| Check mark | `check` | Master a topic | From the first prototype |
| Box | `sandbox-box` | Sandbox an agent | Box or dome, to decide |
| Dome | `sandbox-dome` | Sandbox an agent | Box or dome, to decide |

The connect and sandbox objects draw the agent as `orb`, `terminal` or `helper`.

```js
const swarm = new Swarm(canvas, {object: 'orb'})
swarm.show('connect-bridge', 'terminal')
```

To add an object, add an entry to `OBJECTS` in `swarm.js` whose `build` returns the points, then a row here.
