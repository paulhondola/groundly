"""Scrolling through a pinned scene, as Research and Engineering have them."""

FRAMES = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))"
SPAN = """(id) => {
  const scene = document.getElementById(id);
  const from = scene.getBoundingClientRect().top + scrollY;
  return [from, from + scene.offsetHeight - innerHeight];
}"""


async def lines_while_scrolling(page, scene_id: str) -> list[str]:
    """Scrolls through a pinned scene in small steps and returns each new line it shows."""
    start, end = await page.evaluate(SPAN, scene_id)
    line = page.locator(f"#{scene_id} .beat")
    lines: list[str] = []
    for y in [*range(int(start), int(end), 100), int(end) + 1]:
        await page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", y)
        await page.evaluate(FRAMES)
        said = await line.text_content()
        if said and said not in lines:
            lines.append(said)
    return lines


# Whether a canvas shows something light. A canvas that finds no colour in the theme draws in black.
DRAWN = """(canvas) => {
  const { width, height } = canvas;
  const pixels = canvas.getContext("2d").getImageData(0, 0, width, height).data;
  return pixels.some((red, i) => i % 4 === 0 && red > 200 && pixels[i + 3] > 200);
}"""
# Notes each word a canvas draws since it was last cleared: its box in CSS pixels and its opacity.
NOTE_LABELS = """(() => {
  const { clearRect, fillText } = CanvasRenderingContext2D.prototype;
  Object.assign(CanvasRenderingContext2D.prototype, {
    clearRect(...box) {
      this.canvas.labels = [];
      clearRect.apply(this, box);
    },
    fillText(text, x, y) {
      const { a, d, e, f } = this.getTransform();
      const scale = this.canvas.width / this.canvas.clientWidth;
      const size = this.measureText(text);
      (this.canvas.labels ??= []).push({
        text,
        alpha: this.globalAlpha,
        left: (a * (x - size.actualBoundingBoxLeft) + e) / scale,
        right: (a * (x + size.actualBoundingBoxRight) + e) / scale,
        top: (d * (y - size.actualBoundingBoxAscent) + f) / scale,
        bottom: (d * (y + size.actualBoundingBoxDescent) + f) / scale,
      });
      fillText.call(this, text, x, y);
    },
  });
})()"""


async def labels_while_scrolling(page, scene_id: str) -> list[dict]:
    """Every label at 41 moments of a scene. The page needs NOTE_LABELS from its start."""
    start, end = await page.evaluate(SPAN, scene_id)
    canvas = page.locator(f"#{scene_id} canvas")
    frames = []
    for step in range(41):
        # The board's last beat zooms in on two parts and leaves the others behind on purpose.
        if scene_id == "board" and step > 36:
            break
        y = start + (end - start) * step / 40
        await page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", y)
        await page.evaluate(FRAMES)
        frames.append(
            await canvas.evaluate(
                "(c) => ({ width: c.clientWidth, height: c.clientHeight, labels: c.labels })"
            )
        )
    return frames
