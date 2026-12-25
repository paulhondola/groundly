"""What each visitor's own settings must not break: small screens, text spacing, reduced motion, high
contrast, no scripts and screen readers."""

import base64

import pytest
from playwright.async_api import expect

from tests.web.test_study import PICTURE, STORY

PAGES = ["index.html", "research.html", "engineering.html"]
PHONES = [(390, 844), (320, 640), (768, 1024), (844, 390)]
# The text spacing a reader must be able to set (WCAG 1.4.12).
SPACED = "* { letter-spacing: 0.12em !important; word-spacing: 0.16em !important; line-height: 1.5 !important }"
CONTRAST = """(a, b) => {
  const light = ([r, g, b]) => [r, g, b]
    .map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0.05);
  const [x, y] = [light(a), light(b)];
  return Math.max(x, y) / Math.min(x, y);
}"""
# Whether the text of each element keeps clear of the edge that would cut it.
UNCUT = """(all) => all.filter((node) => {
  const text = document.createRange();
  text.selectNodeContents(node);
  const { left, right } = text.getBoundingClientRect();
  let clip = node.parentElement;
  while (clip && getComputedStyle(clip).overflowX === "visible") clip = clip.parentElement;
  const edge = (clip ?? document.documentElement).getBoundingClientRect();
  return left < Math.max(0, edge.left) - 0.5 || right > Math.min(innerWidth, edge.right) + 0.5;
}).map((node) => node.textContent)"""


async def opened(open_page, address, width, height, **options):
    page = await open_page(viewport={"width": width, "height": height}, **options)
    await page.goto(address)
    await page.evaluate("document.fonts.ready.then(() => true)")
    return page


@pytest.mark.parametrize("name", PAGES)
async def test_titles_fit_the_smallest_phones(open_page, site, name):
    page = await opened(open_page, site + name, 320, 640)
    titles = page.locator(".dune")
    lines = "(all) => all.map((title) => title.offsetHeight / parseFloat(getComputedStyle(title).lineHeight))"
    for width in (320, 360, 390, 901, 1024, 1440):
        await page.set_viewport_size({"width": width, "height": 640})
        assert await titles.evaluate_all(lines) == pytest.approx([2, 2], abs=0.05), width
        assert await titles.evaluate_all(UNCUT) == []
    await page.set_viewport_size({"width": 320, "height": 640})
    await page.add_style_tag(content=SPACED)
    assert await page.locator(".dune, #funnel text").evaluate_all(UNCUT) == []


async def test_a_story_heading_is_no_larger_than_the_others(open_page, site):
    page = await opened(open_page, site + "index.html", 1440, 900)
    size = "(node) => getComputedStyle(node).fontSize"
    story = await page.locator(".step h2").first.evaluate(size)
    assert story == await page.locator("#practice h2").evaluate(size)


async def test_small_text_keeps_a_readable_line(open_page, site):
    page = await opened(open_page, site + "research.html", 1440, 900)
    longest = await page.locator("main p.small, main p.src").evaluate_all(
        """(all) => Math.max(...all.map((p) => {
          const lines = p.getBoundingClientRect().height / parseFloat(getComputedStyle(p).lineHeight);
          const text = p.textContent.trim().replace(/\\s+/g, " ").length;
          return lines > 3.5 ? text / (lines - 0.5) : 0;
        }))"""
    )
    assert 60 < longest < 82


@pytest.mark.parametrize("width, height", PHONES)
async def test_story_text_never_has_dots_behind_it(open_page, site, width, height):
    page = await opened(open_page, site + "index.html", width, height)
    # What is behind the text: the page without it, and without what may pass in front of it.
    await page.add_style_tag(
        content=".copy * { color: transparent !important; -webkit-text-stroke: 0 !important }"
        ".top, .pause { visibility: hidden }"
    )
    reader = await page.context.new_page()
    for at in range(0, 5 * height, int(height * 0.35)):
        await page.evaluate("(top) => scrollTo({ top, behavior: 'instant' })", at)
        await page.wait_for_timeout(150)
        lines = await page.locator(".copy :is(h1, h2, .lead)").evaluate_all(
            """(all) => all.flatMap((node) => {
              const text = document.createRange();
              text.selectNodeContents(node);
              return [...text.getClientRects()].map(({ x, y, width, height }) => [x, y, width, height]);
            }).filter(([, y, width, height]) => width > 1 && y > 0 && y + height < innerHeight)"""
        )
        shot = base64.b64encode(await page.screenshot()).decode()
        worst = await reader.evaluate(
            f"""async ([shot, lines]) => {{
              const contrast = {CONTRAST};
              const image = new Image();
              image.src = "data:image/png;base64," + shot;
              await image.decode();
              const canvas = new OffscreenCanvas(image.width, image.height);
              const c = canvas.getContext("2d");
              c.drawImage(image, 0, 0);
              let worst = 21;
              for (const box of lines) {{
                const {{ data }} = c.getImageData(...box.map(Math.round));
                for (let i = 0; i < data.length; i += 4)
                  worst = Math.min(worst, contrast([166, 174, 186], data.slice(i, i + 3)));
              }}
              return worst;
            }}""",
            [shot, lines],
        )
        assert worst > 7, f"{at} px down"


@pytest.mark.parametrize("width, height", [*PHONES, (320, 256), (1440, 900)])
async def test_pause_can_always_be_pressed(open_page, site, width, height):
    page = await opened(open_page, site + "index.html", width, height)
    blocked = await page.evaluate(
        """async () => {
          const [pause] = document.querySelectorAll(".pause");
          const story = document.querySelector("#story");
          const blocked = [];
          for (let top = 0; top < story.offsetHeight - innerHeight; top += 60) {
            scrollTo({ top, behavior: "instant" });
            await new Promise(requestAnimationFrame);
            const { x, y, width, height } = pause.getBoundingClientRect();
            if (document.elementFromPoint(x + width / 2, y + height / 2) !== pause) blocked.push(top);
          }
          return blocked;
        }"""
    )
    assert blocked == []
    # With a step at rest, its heading is clear of the top bar and the button.
    covered = await page.evaluate(
        """async () => {
          const covered = [];
          for (const step of document.querySelectorAll("#story .step")) {
            scrollTo({ top: step.getBoundingClientRect().top + scrollY, behavior: "instant" });
            await new Promise(requestAnimationFrame);
            const text = document.createRange();
            text.selectNodeContents(step.querySelector("h1, h2"));
            for (const over of document.querySelectorAll(".top, #story .pause")) {
              const box = over.getBoundingClientRect();
              for (const line of text.getClientRects())
                if (line.left < box.right && line.right > box.left && line.top < box.bottom && line.bottom > box.top)
                  covered.push([over.className, line.top, box.bottom]);
            }
          }
          return covered;
        }"""
    )
    assert covered == []
    assert await page.evaluate(
        """() => {
          const [pause, link] = [".pause", "#story .copy a"].map((each) => document.querySelector(each));
          return !!(pause.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING);
        }"""
    )


async def still(page, canvas):
    await page.wait_for_timeout(200)
    before = await canvas.evaluate(PICTURE)
    await page.wait_for_timeout(300)
    return await canvas.evaluate(PICTURE) == before


async def test_reduced_motion_can_be_switched_while_the_page_is_open(open_page, site):
    page = await opened(open_page, site + "index.html", 1440, 900)
    story, badge = page.locator(STORY).first, page.locator("#badge")
    await page.evaluate("scrollTo({ top: innerHeight * 0.45, behavior: 'instant' })")
    await page.wait_for_timeout(2500)  # until the dots have arrived
    assert not await still(page, story)
    await page.emulate_media(reduced_motion="reduce")
    assert await still(page, story)
    # The change from one object to the next is over too: a scroll event has nothing left to do.
    before = await story.evaluate(PICTURE)
    await page.evaluate("dispatchEvent(new Event('scroll'))")
    await page.wait_for_timeout(200)
    assert await story.evaluate(PICTURE) == before
    await badge.scroll_into_view_if_needed()
    assert await still(page, badge)
    await page.emulate_media(reduced_motion="no-preference")
    assert not await still(page, badge)
    # Off, it goes back to what Pause says.
    await page.evaluate("scrollTo({ top: 0, behavior: 'instant' })")
    assert not await still(page, story)
    await page.locator(".pause").first.click()
    await page.emulate_media(reduced_motion="reduce")
    await page.emulate_media(reduced_motion="no-preference")
    assert await still(page, story)


async def test_the_catalogue_follows_reduced_motion_too(open_page, site):
    page = await opened(open_page, site + "swarm.html", 1440, 900)
    stage = page.locator("#stage")
    assert not await still(page, stage)
    await page.emulate_media(reduced_motion="reduce")
    assert await still(page, stage)


@pytest.mark.parametrize("width", [1440, 390])
async def test_the_versions_are_a_table(open_page, site, width):
    page = await opened(open_page, site + "research.html", width, 900)
    table = page.locator("#steps")
    await expect(table).to_have_role("table")
    await expect(table.get_by_role("columnheader")).to_have_text(
        ["Version", "Exact page in the top 8", "MRR", "Median search"]
    )
    await expect(table.get_by_role("row")).to_have_count(6)
    last = table.get_by_role("row").last
    await expect(last.get_by_role("rowheader")).to_contain_text("+ split by structure")
    await expect(last.get_by_role("cell")).to_have_text(["48 of 50", "0.840", "579 ms"])


async def test_quiet_marks_can_be_seen(open_page, site):
    page = await opened(open_page, site + "research.html", 1440, 900)
    faint = await page.evaluate(
        f"""() => {{
          const contrast = {CONTRAST};
          const rgb = (colour) => colour.match(/[\\d.]+/g).map(Number);
          const [page, panel] = [[11, 13, 16], [18, 21, 26]];
          const marks = [
            ["#chart g path:nth-of-type(2)", "stroke", panel],
            ["#chart g circle[r='16']", "stroke", panel],
            ["#census circle", "fill", page],
            ["#census circle[fill=none]", "stroke", page],
            [".gates circle", "fill", page],
            [".key .c", "backgroundColor", page],
          ];
          return marks.flatMap(([mark, part, behind]) =>
            [...document.querySelectorAll(mark)]
              .map((node) => getComputedStyle(node)[part])
              .filter((colour) => colour !== "none" && contrast(rgb(colour), behind) < 3)
              .map((colour) => `${{mark}} ${{colour}}`),
          );
        }}"""
    )
    assert faint == []


@pytest.mark.parametrize("scheme", ["dark", "light"])
async def test_high_contrast_themes_keep_states_and_data(open_page, site, scheme):
    options = {"forced_colors": "active", "color_scheme": scheme}
    page = await opened(open_page, site + "research.html", 1440, 900, **options)
    paint = "(all, part) => all.map((node) => getComputedStyle(node, part)).map((s) => s.backgroundColor)"

    async def painted(selector, part=None):
        colours = await page.locator(selector).evaluate_all(paint, part)
        assert len(set(colours)) == 1, selector
        return colours[0]

    canvas = await painted("body")
    border = "(all) => all.map((link) => getComputedStyle(link).borderBottomColor)"
    [current] = await page.locator('nav [aria-current="page"]').evaluate_all(border)
    assert current != canvas
    others = await page.locator("nav a:not([aria-current])").evaluate_all(border)
    assert set(others) == {canvas}
    marked = await painted('#faults [aria-pressed="true"]')
    assert marked != canvas
    assert await painted('#faults [aria-pressed="false"]') != marked
    assert await painted('#order [aria-pressed="true"]') == marked
    for data in (".hits i:not(.o)", ".mrr i"):
        assert await painted(data) not in (canvas, "rgba(0, 0, 0, 0)")
    assert await painted(".met i", "::before") != canvas
    words = await page.locator("#page mark").first.evaluate(
        "(mark) => getComputedStyle(mark).color"
    )
    assert words != canvas
    assert await painted("#got mark") != canvas
    for drawing in ("#census", ".key", "#chart", "#pipeline canvas"):
        assert await painted(drawing) == "rgb(11, 13, 16)"

    await page.goto(site + "index.html")
    assert await painted('#tabs [aria-pressed="true"]') == marked
    assert await painted('#tabs [aria-pressed="false"]') != marked


async def test_a_score_stays_with_its_title_on_a_phone(open_page, site):
    page = await opened(open_page, site + "research.html", 390, 844)
    boxes = """(all) => all.map((button) => [2, 3].map((i) => {
      const text = document.createRange();
      text.selectNodeContents(button.querySelector(`span:nth-child(${i})`));
      const { left, right, top, bottom } = text.getBoundingClientRect();
      return { left, right, top, bottom };
    }))"""
    rows = page.locator("#order button")
    for title, score in await rows.evaluate_all(boxes):
        assert score["left"] > title["right"]
        assert score["top"] < title["bottom"]
    await page.locator("#rerank").click()
    for title, score in await rows.evaluate_all(boxes):
        assert score["left"] == pytest.approx(title["left"], abs=1)
        assert score["top"] >= title["bottom"] - 1


@pytest.mark.parametrize("name", ["index.html", "research.html"])
async def test_pause_is_hidden_without_javascript(open_page, site, name):
    page = await open_page(java_script_enabled=False)
    await page.goto(site + name)
    for pause in await page.locator(".pause").all():
        await expect(pause).to_be_hidden()
    assert "Page not found" not in await page.content()


@pytest.mark.parametrize("scripts", [True, False])
@pytest.mark.parametrize("host", ["site", "subsite"])
@pytest.mark.parametrize("address", ["nothing", "no/such/page.html"])
async def test_a_wrong_address_says_so_once(request, open_page, problems, host, address, scripts):
    base = request.getfixturevalue(host)
    page = await open_page(java_script_enabled=scripts)
    await page.goto(base + address)
    await expect(page).to_have_title("Groundly: page not found")
    await expect(page.locator("title")).to_have_count(1)
    await expect(page.get_by_role("heading")).to_have_text(["Page not found"])
    await expect(page.get_by_role("link", name="Go to the study page")).to_have_count(1)
    problems.clear()  # the browser logs the 404
    await page.get_by_role("link", name="Go to the study page").click()
    await expect(page).to_have_url(base)
