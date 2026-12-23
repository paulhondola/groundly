// The old renderer's time per frame against the new one's: node recorded/frame-time.mjs
import { execFileSync } from "node:child_process";
import vm from "node:vm";

import { agentPlay } from "../src/lib/swarm/objects/agent-play.ts";
import { book } from "../src/lib/swarm/objects/book.ts";
import { connectPlug } from "../src/lib/swarm/objects/connect-plug.ts";
import { map } from "../src/lib/swarm/objects/map.ts";
import { orb } from "../src/lib/swarm/objects/orb.ts";
import { question } from "../src/lib/swarm/objects/question.ts";
import { Swarm } from "../src/lib/swarm/swarm.ts";

// Study's first story.
const ids = ["orb", "book", "connect-plug", "agent-play", "map", "question"];
const objects = [orb, book, connectPlug, agentPlay, map, question];
const count = 3000;
const context = { globalAlpha: 1, setTransform() {}, clearRect() {}, drawImage() {} };
const canvas = () => ({
  clientWidth: 1440,
  clientHeight: 900,
  width: 0,
  height: 0,
  getContext: () => context,
});
const browser = {
  devicePixelRatio: 1,
  document: { createElement: () => ({ getContext: () => ({ arc() {}, fill() {} }) }) },
  ResizeObserver: class {
    observe() {}
  },
  IntersectionObserver: class {
    observe() {}
  },
  requestAnimationFrame: () => 1,
};
Object.assign(globalThis, browser);

const source = execFileSync("git", ["show", "a21feea:website/swarm.js"], { encoding: "utf8" });
const old = { ...browser };
old.window = old;
vm.runInContext(source, vm.createContext(old));

/** One swarm held half-way through each morph; times draw() alone. */
function morphs(Renderer, shapes) {
  const swarm = new Renderer(canvas(), { object: shapes[0], count, still: true });
  const pairs = shapes.slice(1).map((to, i) => [shapes[i], to]);
  for (const [from, to] of pairs) swarm.scrub(from, to, 0.5, "terminal"); // builds every shape
  return (times) => {
    const taken = [];
    for (let n = 0; n < times; n++) {
      swarm.scrub(...pairs[n % pairs.length], 0.5, "terminal");
      const start = performance.now();
      swarm.draw();
      taken.push(performance.now() - start);
    }
    return taken;
  };
}

const run = { old: morphs(old.Swarm, ids), new: morphs(Swarm, objects) };
const taken = { old: [], new: [] };
for (const measure of Object.values(run)) measure(100); // warm up
for (let round = 0; round < 5; round++)
  for (const [name, measure] of Object.entries(run)) taken[name].push(...measure(100));

const median = (all) => all.sort((a, b) => a - b)[all.length >> 1];
const [before, after] = [median(taken.old), median(taken.new)];
const ratio = after / before;
console.log(
  `old ${before.toFixed(3)} ms, new ${after.toFixed(3)} ms per frame, ratio ${ratio.toFixed(2)}`,
);
process.exit(ratio > 1.2 ? 1 : 0);
