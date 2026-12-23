"""Records what the hand-written site draws and computes, into `website/recorded/`.

Run: uv run --locked python -m tests.website.record
"""

import json
import shutil
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from tests.website.old_site import ROOT, old_site
from tests.website.serve import serve

RECORDED = ROOT / "website" / "recorded"

# Keeps each pinned scene as the old page hands it over. `scenes.js` assigns the function with
# `Object.assign`, so only a setter can wrap it.
KEEP_SCENES = """
window.scenes = {};
let pinned;
Object.defineProperty(window, "pinnedScene", {
  get: () => pinned,
  set: (real) => (pinned = (section, scene) => {
    window.scenes[section.id] = scene;
    real(section, scene);
  }),
});
"""

ROUND = "const round = (value) => Math.round(value * 1e4) / 1e4;"

SHAPES = (
    "() => {"
    + ROUND
    + """
  const out = {};
  const order = Array.from({ length: 2600 }, (_, i) => i);
  for (const [id, object] of Object.entries(SWARM_OBJECTS))
    for (const who of object.agent ? Object.keys(SWARM_AGENTS) : ["orb"]) {
      const { pts } = Swarm.prototype.get.call({ cache: {}, count: 2600, order }, id, who);
      const moving = pts.filter((dot) => dot.path).length;
      const at = (moving ? [0, 1.7, 6.3] : [0]).map((t) => {
        const dots = pts.map((dot) => {
          if (!dot.path) return [dot[0], dot[1], dot[2], dot[3], dot[4] || 1];
          const c = dot.path((((dot.u + t * dot.speed) % 1) + 1) % 1);
          return [...c.map((v, k) => v + dot.off[k]), dot.b, dot.size || 1];
        });
        const sum = [0, 1, 2, 3, 4].map((k) =>
          round(dots.reduce((total, dot) => total + Math.abs(dot[k]), 0)));
        return { t, sum, dots: dots.filter((_, i) => i % 65 === 0).map((dot) => dot.map(round)) };
      });
      out[object.agent ? `${id}/${who}` : id] = { moving, at };
    }
  return JSON.stringify(out);
}"""
)

FRAMES = (
    "() => {"
    + ROUND
    + """
  const sizes = [
    [1440, 900, { x: 0.73, y: 0.52, w: 0.245, h: 0.36 }],
    [375, 812, { x: 0.5, y: 0.325, w: 0.44, h: 0.172 }],
  ];
  const morphs = [
    ["orb", "book", 0], ["orb", "book", 0.25], ["connect-plug", "agent-play", 0.5],
    ["map", "question", 0.8], ["rows", "memory", 1],
  ];
  const out = [];
  for (const [W, H, frame] of sizes)
    for (const [from, to, p] of morphs) {
      let drawn = [];
      const context = {
        globalAlpha: 1,
        setTransform() {},
        clearRect() {},
        drawImage(image, x, y, size) { drawn.push([x, y, size, this.globalAlpha]); },
      };
      const canvas = document.createElement("canvas");
      Object.defineProperties(canvas, {
        clientWidth: { value: W },
        clientHeight: { value: H },
        getContext: { value: () => context },
      });
      const swarm = new Swarm(canvas, { count: 700, still: true, frame: () => frame });
      swarm.scrub(from, to, p, "terminal");
      drawn = [];
      swarm.draw();
      const sum = [0, 1, 2, 3].map((k) =>
        round(drawn.reduce((total, dot) => total + Math.abs(dot[k]), 0)));
      const dots = drawn.filter((_, i) => i % 35 === 0).map((dot) => dot.map(round));
      out.push({ from, to, p, W, H, sum, dots });
      swarm.sizes.disconnect();
      swarm.sight.disconnect();
    }
  return JSON.stringify(out);
}"""
)

SCENE = """async ([id, extra]) => {
  const { traceScene } = await import("./trace.js");
  const { still, beats, draw } = window.scenes[id];
  const times = [...new Set([0, 1, still, ...beats.map(([start]) => start + 0.03), ...extra])]
    .sort((a, b) => a - b);
  const frames = [[1240, 560], [343, 430]].flatMap(([W, H]) =>
    times.map((t) => traceScene(draw, W, H, t)));
  return JSON.stringify({ still, beats, frames });
}"""

OCR = """() => {
  const texts = (selector) =>
    [...document.querySelectorAll(selector)].map((node) => node.textContent);
  return JSON.stringify([...document.querySelectorAll("#faults button")].map((button) => {
    button.click();
    return {
      name: button.textContent,
      scores: texts("#scores .met b"),
      page: texts("#page mark"),
      got: texts("#got mark"),
      why: document.querySelector("#verdict").textContent,
    };
  }));
}"""

RANKS = """() => {
  const searches = [...document.querySelectorAll("[data-search]")];
  const reranker = document.querySelector("#rerank");
  const pressed = (button) => button.getAttribute("aria-pressed") === "true";
  const text = (selector) => document.querySelector(selector).textContent;
  const out = [];
  for (const rerank of [true, false])
    for (let mask = 1; mask < 8; mask++) {
      const want = searches.map((_, i) => Boolean(mask & (1 << i)));
      // Switching on first: the last search left can't be switched off.
      for (const on of [true, false])
        searches.forEach((button, i) => {
          if (want[i] === on && pressed(button) !== on) button.click();
        });
      if (pressed(reranker) !== rerank) reranker.click();
      if (searches.some((button, i) => pressed(button) !== want[i]) || pressed(reranker) !== rerank)
        throw new Error("a switch did not follow");
      out.push({
        searches: want,
        rerank,
        order: [...document.querySelectorAll("#order li button")].map((row) =>
          [Number(row.dataset.page), row.lastElementChild.textContent]),
        won: text("#won"),
        why: text("#why"),
        chart: document.querySelector("#chart").getAttribute("aria-label"),
        locked: searches.map((button) => button.disabled),
      });
    }
  return JSON.stringify(out);
}"""


def open_old(page: Page, url: str) -> None:
    page.goto(url)
    page.evaluate("document.fonts.ready.then(() => true)")


def write(name: str, parts: dict[str, str]) -> None:
    body = ",".join(f"{json.dumps(key)}:{value}" for key, value in parts.items())
    (RECORDED / name).write_text(f"{{{body}}}\n", encoding="utf-8")


def main() -> None:
    with tempfile.TemporaryDirectory() as temp:
        old = old_site(Path(temp))
        shutil.copy(RECORDED / "trace.js", old)
        with serve(old) as url, sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.add_init_script(KEEP_SCENES)

            open_old(page, url + "research.html")
            shapes, frames = page.evaluate(SHAPES), page.evaluate(FRAMES)
            pipeline = page.evaluate(SCENE, ["pipeline", []])
            ocr, ranks = page.evaluate(OCR), page.evaluate(RANKS)

            open_old(page, url + "engineering.html")
            board = page.evaluate(SCENE, ["board", [0.2, 0.86]])
            run = page.evaluate(SCENE, ["run", [0.06, 0.44, 0.62, 0.74, 0.82, 0.86, 0.91]])
            browser.close()

    scenes = [json.loads(scene) for scene in (pipeline, board, run)]
    counts = [
        len(json.loads(shapes)),
        len(json.loads(frames)),
        *(len(scene["beats"]) for scene in scenes),
        len(json.loads(ocr)),
        len(json.loads(ranks)),
    ]
    assert counts == [28, 10, 9, 9, 11, 5, 14], counts

    write("swarm.json", {"shapes": shapes, "frames": frames})
    write("research.json", {"pipeline": pipeline, "ocr": ocr, "ranks": ranks})
    write("engineering.json", {"board": board, "run": run})


if __name__ == "__main__":
    main()
