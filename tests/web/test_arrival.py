"""The dots of a page's story gather when it opens, out of the page before or out of a scatter."""

from math import dist

import pytest
from playwright.async_api import expect

from tests.web.scenes import DRAWN

STORY = ".story canvas"
# Notes what the page's first story draws: its first and its latest picture, as the middle of each dot
# in the window, its size and its light. The latest one outlives the page. A picture drawn before the
# story's scripts run, which clear the canvas for each of theirs, is noted apart as early.
RECORDER = (
    "(() => { const drawn = "
    + DRAWN
    + """;
  const { clearRect, drawImage } = CanvasRenderingContext2D.prototype;
  const isStory = (canvas) => canvas === document.querySelector(".story canvas");
  window.early = [];
  addEventListener("pagereveal", () => {
    window.atReveal = early.length;
    window.litAtReveal = drawn(document.querySelector(".story canvas"));
  });
  Object.assign(CanvasRenderingContext2D.prototype, {
    clearRect(...box) {
      if (isStory(this.canvas)) {
        window.latest = [];
        window.first ??= latest;
        window.corner = this.canvas.getBoundingClientRect();
      }
      clearRect.apply(this, box);
    },
    drawImage(image, x, y, width, height) {
      if (isStory(this.canvas)) {
        const { left, top } = window.corner ?? this.canvas.getBoundingClientRect();
        const dot = [x + width / 2 + left, y + height / 2 + top, width, this.globalAlpha];
        (window.latest ?? early).push(dot);
      }
      drawImage.call(this, image, x, y, width, height);
    },
  });
  addEventListener("pagehide", () => {
    if (window.latest) sessionStorage.setItem("test-last", JSON.stringify(latest));
  });
})()"""
)
TITLES = {"Study": "Pick up where", "Research": "Swap a stage", "Engineering": "Every request"}
ARRIVED = 2500  # ms: an arrival takes 1.3 s, and longer on a machine that drops frames


def apart(one, other):
    """The mean distance between the places of the same dots in two pictures, in px."""
    assert len(one) == len(other) == 3000
    return sum(dist(a[:2], b[:2]) for a, b in zip(one, other, strict=True)) / len(one)


def middle(picture):
    return [sum(dot[axis] for dot in picture) / len(picture) for axis in (0, 1)]


async def first(page):
    await page.wait_for_function("window.first?.length")
    return await page.evaluate("first")


async def last(page):
    """The latest picture of the page before this one."""
    return await page.evaluate("JSON.parse(sessionStorage.getItem('test-last'))")


async def follow(page, name):
    """Changes pages through the top bar, and returns the new page's first picture."""
    # By the mouse: a locator's click may scroll the page first, which moves the dots.
    box = await page.locator("header").get_by_role("link", name=name, exact=True).bounding_box()
    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    await expect(page.locator("h1")).to_contain_text(TITLES[name])
    return await first(page)


@pytest.fixture
async def recorded(open_page):
    page = await open_page()
    await page.add_init_script(RECORDER)
    return page


@pytest.fixture
def finished(open_page, site):
    """The first picture an address shows with reduced motion: the finished shape."""

    async def finished(address):
        page = await open_page(reduced_motion="reduce")
        await page.add_init_script(RECORDER)
        await page.goto(site + address)
        return await first(page)

    return finished


async def test_a_link_carries_the_dots_over(recorded, site):
    await recorded.goto(site + "index.html")
    for name in ("Research", "Engineering"):
        await recorded.wait_for_timeout(ARRIVED)
        opened = await follow(recorded, name)
        assert apart(opened, await last(recorded)) < 1


async def test_the_dots_are_there_when_the_page_first_shows(recorded, site):
    """Its scripts run later. Without the dots, the stage would be empty until then."""
    await recorded.goto(site + "index.html")
    assert await recorded.evaluate("atReveal") == 0
    for name in ("Research", "Engineering"):
        await recorded.wait_for_timeout(ARRIVED)
        opened = await follow(recorded, name)
        assert await recorded.evaluate("atReveal") == 3000
        assert await recorded.evaluate("litAtReveal")
        assert apart(await recorded.evaluate("early"), opened) < 0.01
    await recorded.reload()
    await first(recorded)
    assert await recorded.evaluate("atReveal") == 0


async def test_a_first_visit_starts_scattered(recorded, site, finished):
    shape = await finished("index.html")
    await recorded.goto(site + "index.html")
    assert apart(await first(recorded), shape) > 40
    await recorded.wait_for_timeout(ARRIVED)
    # The orb turns, so its dots can't be compared one by one, but its size can.
    centre = middle(shape)
    reach = max(dist(dot[:2], centre) for dot in shape)
    latest = await recorded.evaluate("latest")
    assert max(dist(dot[:2], centre) for dot in latest) < reach + 10


async def test_a_reload_starts_scattered(recorded, site):
    await recorded.goto(site + "index.html")
    await follow(recorded, "Research")
    await recorded.wait_for_timeout(ARRIVED)
    await recorded.reload()
    assert apart(await first(recorded), await last(recorded)) > 40


async def test_another_site_starts_scattered(recorded, site, subsite, finished):
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    await recorded.goto(subsite + "index.html")
    await recorded.evaluate("(address) => { location.href = address; }", site + "research.html")
    await recorded.wait_for_url(site + "research.html")
    opened = await first(recorded)
    assert await recorded.evaluate("atReveal") == 0
    assert apart(opened, await last(recorded)) > 40
    assert apart(opened, await finished("research.html")) > 40


async def test_back_starts_scattered(recorded, site):
    """The page it left is the one it was first opened from, so only the way it opened tells them apart."""
    await recorded.goto(site + "index.html")
    for name in ("Research", "Study"):
        await follow(recorded, name)
        await recorded.wait_for_timeout(ARRIVED)
    await recorded.go_back()
    await expect(recorded.locator("h1")).to_contain_text(TITLES["Research"])
    assert apart(await first(recorded), await last(recorded)) > 40
    assert await recorded.evaluate("atReveal") == 0


async def test_dots_from_a_while_ago_are_not_used(recorded, site):
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    await recorded.add_init_script("{ const now = Date.now; Date.now = () => now() + 10_000; }")
    assert apart(await follow(recorded, "Research"), await last(recorded)) > 40
    assert await recorded.evaluate("atReveal") == 0


@pytest.mark.parametrize("widths", [(1180, 820), (820, 1180)])
async def test_a_page_with_another_number_of_dots_starts_scattered(recorded, site, widths):
    """As when a tablet is turned: a page decides its number of dots once, by its width."""
    before, after = widths
    await recorded.set_viewport_size({"width": before, "height": 900})
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    await recorded.set_viewport_size({"width": after, "height": 900})
    await recorded.wait_for_timeout(500)
    opened = await follow(recorded, "Research")
    assert len(opened) != len(await last(recorded))
    assert await recorded.evaluate("atReveal") == 0


async def test_dots_no_story_took_are_not_used_later(recorded, site):
    """Two pages in between open and close with their stories off screen."""
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    left = await recorded.evaluate("latest")
    for address in ("research.html#results", "index.html#start"):
        await recorded.evaluate("(address) => { location.href = address; }", site + address)
        await recorded.wait_for_url(site + address)
        await first(recorded)
        await recorded.wait_for_timeout(500)  # clicks do nothing until the fade ends
    assert apart(await follow(recorded, "Research"), left) > 40
    assert await recorded.evaluate("atReveal") == 0


@pytest.mark.parametrize("showing", [0, 50])
async def test_leaving_without_the_shape_on_screen_starts_scattered(
    recorded, site, finished, showing
):
    """Halfway between the two stories, or with the last px of the first one still showing."""
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    boxes = await recorded.evaluate(
        """(showing) => {
          const boxes = () => [...document.querySelectorAll(".story")].map((story) => story.getBoundingClientRect());
          const [one, two] = boxes();
          const between = scrollY + (one.bottom + two.top - innerHeight) / 2;
          const top = showing ? scrollY + one.bottom - showing : between;
          scrollTo({ top, behavior: "instant" });
          return boxes().map(({ top, bottom }) => [top, bottom]);
        }""",
        showing,
    )
    assert boxes[0][1] == pytest.approx(showing, abs=1) if showing else boxes[0][1] < 0
    assert boxes[1][0] > 900
    await recorded.wait_for_timeout(500)
    opened = await follow(recorded, "Research")
    assert apart(opened, await last(recorded)) > 40
    assert apart(opened, await finished("research.html")) > 40


async def test_dots_saved_before_back_are_not_used(recorded, site, finished):
    """Back can restore a page from memory. This browser never does, so the events are sent by hand."""
    await recorded.goto(site + "index.html")
    await recorded.wait_for_timeout(ARRIVED)
    left = await recorded.evaluate(
        """() => {
          const dots = [...latest];
          dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
          dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
          const [one, two] = [...document.querySelectorAll(".story")].map((story) => story.getBoundingClientRect());
          scrollTo({ top: scrollY + (one.bottom + two.top - innerHeight) / 2, behavior: "instant" });
          return dots;
        }"""
    )
    await recorded.wait_for_timeout(500)
    opened = await follow(recorded, "Research")
    assert apart(opened, left) > 40
    assert apart(opened, await finished("research.html")) > 40


async def test_a_story_off_screen_does_not_arrive(recorded, site, finished):
    await recorded.goto(site + "research.html#results")
    pictures = [await first(recorded), await finished("research.html#results")]
    # With reduced motion the page is shorter, so its story is elsewhere: compare the shapes alone.
    one, other = [
        [(x - middle(each)[0], y - middle(each)[1]) for x, y, *_ in each] for each in pictures
    ]
    assert apart(one, other) < 15


async def test_reduced_motion_has_no_arrival(open_page, site, finished):
    page = await open_page(reduced_motion="reduce")
    await page.add_init_script(RECORDER)
    await page.goto(site + "index.html")
    await first(page)
    assert apart(await follow(page, "Research"), await finished("research.html")) < 0.01
    assert await page.evaluate("atReveal") == 0


async def test_blocked_storage_is_no_error(page, site):
    """No recorder here, because it needs storage itself."""
    await page.add_init_script(
        """Object.defineProperty(window, "sessionStorage", {
          get() { throw new DOMException("blocked", "SecurityError"); },
        });"""
    )
    await page.goto(site + "index.html")
    await page.wait_for_function(DRAWN, arg=await page.query_selector(STORY))
    await page.locator("header").get_by_role("link", name="Research", exact=True).click()
    await expect(page.locator("h1")).to_contain_text(TITLES["Research"])
    await page.wait_for_function(DRAWN, arg=await page.query_selector(STORY))
