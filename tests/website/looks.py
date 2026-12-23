"""Compares pages of the built site with the hand-written ones: head, text, height and pictures.

Run after `pnpm run build:test`: uv run --locked python -m tests.website.looks index research
"""

import json
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from itertools import repeat
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import Page, sync_playwright

from tests.website.old_site import ROOT, old_site
from tests.website.serve import serve

BUILD = ROOT / "website" / "build"
LOOKS = ROOT / "website" / "looks"

# (width, height, calm): calm is reduced motion. The last three only run calm, so that one size
# lies between every two width switches.
BOTH = [(1440, 900), (1280, 600), (900, 1000), (768, 1024), (375, 812)]
SIZES = [(w, h, calm) for w, h in BOTH for calm in (False, True)]
SIZES += [(950, 900, True), (667, 375, True), (540, 900, True)]

# Each state is the controls clicked, found by their visible text, and the section they change.
# States follow one another on the same page.
STATES: dict[str, list[tuple[str, list[str], str]]] = {
    "index": [
        ("right", ["Handed out four at a time to whichever thread is free next", "Check answer"],
         "#practice"),
        ("written", ["Written"], "#practice"),
    ],
    "research": [
        ("mistake-1", ["No mistakes"], "#ocr"),
        ("mistake-3", ["Invented sentence"], "#ocr"),
        ("mistake-5", ["Mixed-up columns"], "#ocr"),
        ("switched-off", ["Meaning (dense)", "Rerank"], "#ranking"),
    ],
    "engineering": [],
}  # fmt: skip

HEAD_AND_TEXT = """() => {
  const listed = /^(href|alt|role|title|placeholder|tabindex|data-l|aria-.*)$/;
  const out = [document.title, ...[...document.querySelectorAll(
    'meta[name="description"], meta[property^="og:"]')]
    .map((meta) => `<${meta.getAttribute("name") ?? meta.getAttribute("property")}=${meta.content}>`)
    .sort()];
  const walk = (node) => {
    if (node.nodeType === Node.TEXT_NODE) out.push(node.data);
    if (node.nodeType !== Node.ELEMENT_NODE || getComputedStyle(node).display === "none") return;
    for (const { name, value } of [...node.attributes].sort((a, b) => a.name.localeCompare(b.name)))
      if (listed.test(name)) out.push(`<${name}=${value}>`);
    node.childNodes.forEach(walk);
  };
  const parts = [...document.querySelectorAll("header, main, footer")];
  parts.filter((part) => !parts.some((other) => other !== part && other.contains(part)))
    .forEach(walk);
  return out.join("").replace(/\\s+/g, "");
}"""

PLACES = """(scope) => {
  const view = innerHeight;
  const end = document.documentElement.scrollHeight - view;
  const inside = (selector) => [...document.querySelectorAll(selector)]
    .filter((node) => !scope || node.closest(scope));
  const top = (node) => node.getBoundingClientRect().top + scrollY;
  const at = [];
  for (const step of inside(".step")) at.push(top(step), top(step) + step.offsetHeight / 2);
  for (const scene of inside(".rewind"))
    for (const f of [0, 0.08, 0.2, 0.33, 0.46, 0.6, 0.75, 0.9, 1])
      at.push(top(scene) + f * Math.max(0, scene.offsetHeight - view));
  for (const part of inside("section:not(.step, .rewind), footer"))
    for (let y = 0; y < part.offsetHeight; y += 0.9 * view) at.push(top(part) + y);
  return [...new Set(at.map((y) => Math.round(Math.max(0, Math.min(end, y)))))]
    .sort((a, b) => a - b);
}"""

CLICK = """(label) => {
  const found = [...document.querySelectorAll("button, label")]
    .find((node) => node.innerText.trim() === label);
  if (!found) throw new Error(`no control says: ${label}`);
  found.click();
}"""


def settle(page: Page) -> None:
    """Give observers real time, then the page's frozen clock a tenth of a second."""
    time.sleep(0.06)
    page.clock.run_for(100)


def open_still(page: Page, url: str, calm: bool) -> None:
    page.clock.install(time=0)
    page.clock.pause_at(1000)
    page.goto(url)
    page.evaluate("document.fonts.ready.then(() => true)")
    time.sleep(0.25)
    if not calm:  # the mastery badge ignores the pause button
        page.evaluate("document.querySelector('#badge')?.style.setProperty('visibility', 'hidden')")
    page.evaluate("document.querySelector('.pause')?.click()")
    page.clock.run_for(100)


def picture(page: Page, y: int) -> Image.Image:
    # A scroll the page began by itself can still be running and carry this one away.
    for _ in range(10):
        page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", y)
        settle(page)
        time.sleep(0.03)
        if page.evaluate("scrollY") == y:
            break
    return Image.open(BytesIO(page.screenshot(animations="disabled"))).convert("RGB")


def differs(a: Image.Image, b: Image.Image) -> bool:
    """Whether any channel of any pixel is off by more than 4: the dark colors lie close."""
    if a.size != b.size:
        return True
    bands = ImageChops.difference(a, b).split()
    return any(band.point(lambda value: 255 if value > 4 else 0).getbbox() for band in bands)


def keep_both(old: Image.Image, new: Image.Image, name: str) -> Path:
    both = Image.new("RGB", (old.width + new.width + 8, max(old.height, new.height)), "red")
    both.paste(old, (0, 0))
    both.paste(new, (old.width + 8, 0))
    LOOKS.mkdir(exist_ok=True)
    both.save(LOOKS / f"{name}.png")
    return LOOKS / f"{name}.png"


def compare_content(old: Page, new: Page, state: str) -> list[str]:
    found = []
    before, after = (page.evaluate(HEAD_AND_TEXT) for page in (old, new))
    if before != after:
        pairs = enumerate(zip(before, after, strict=False))
        at = next((i for i, (a, b) in pairs if a != b), min(len(before), len(after)))
        cut = slice(max(0, at - 40), at + 60)
        found.append(f"{state} text: old {json.dumps(before[cut])} new {json.dumps(after[cut])}")
    heights = [page.evaluate("document.documentElement.scrollHeight") for page in (old, new)]
    if heights[0] != heights[1]:
        found.append(f"{state} height: old {heights[0]} new {heights[1]}")
    return found


def compare(job: tuple[str, int, int, bool], old_url: str, new_url: str) -> tuple[str, list[str]]:
    name, width, height, calm = job
    label = f"{name}@{width} {'calm' if calm else 'motion'}"
    found: list[str] = []
    places = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        pages = []
        for url in (old_url, new_url):
            context = browser.new_context(
                viewport={"width": width, "height": height},
                reduced_motion="reduce" if calm else "no-preference",
            )
            pages.append(context.new_page())
            # Two pages that fail to load alike would compare as equal.
            pages[-1].on("requestfailed", lambda r: found.append(f"{r.url}: {r.failure}"))
            pages[-1].on("pageerror", lambda error: found.append(f"page error: {error}"))
            open_still(pages[-1], f"{url}{name}.html", calm)
        old, new = pages

        for state, controls, scope in [("start", [], ""), *STATES[name]]:
            for page in pages:
                for control in controls:
                    page.evaluate(CLICK, control)
                    settle(page)
            found += compare_content(old, new, state)
            for y in old.evaluate(PLACES, scope):
                places += 1
                before, after = picture(old, y), picture(new, y)
                if differs(before, after):
                    saved = keep_both(
                        before, after, f"{label.replace(' ', '-')}x{height}-{state}-{y}"
                    )
                    found.append(f"{state} picture at {y}: {saved}")
        browser.close()
    return f"{label}: {places} places, {len(found)} differ", found


def main(names: list[str]) -> int:
    if not names or set(names) - set(STATES):
        print(f"name pages out of: {' '.join(STATES)}")
        return 1
    if not (BUILD / "index.html").is_file():
        print("no website build — run: pnpm run build:test in website/")
        return 1
    jobs = [(name, *size) for name in names for size in SIZES]
    differ = False
    with (
        tempfile.TemporaryDirectory() as temp,
        serve(old_site(Path(temp))) as old_url,
        serve(BUILD) as new_url,
        ProcessPoolExecutor(5) as pool,
    ):
        for line, found in pool.map(compare, jobs, repeat(old_url), repeat(new_url)):
            print(line, *found, sep="\n  ", flush=True)
            differ = differ or bool(found)
    return int(differ)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
