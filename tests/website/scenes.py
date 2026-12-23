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
