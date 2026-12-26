"""Every link between the three pages, at the root and under a sub-folder."""

import asyncio
import itertools
import re

import pytest
from playwright.async_api import expect

from tests.web.conftest import WEBSITE

PAGES = {
    "index.html": "Pick up where",
    "research.html": "Swap a stage",
    "engineering.html": "Every request",
}


@pytest.mark.parametrize("host", ["site", "subsite"])
async def test_every_link_inside_the_site_works(request, page, host):
    base = request.getfixturevalue(host)
    for start in PAGES:
        await page.goto(base + start)
        links = set(await page.eval_on_selector_all("a[href]", "all => all.map((a) => a.href)"))
        inside = {link for link in links if link.startswith(base)}
        assert not {link for link in links - inside if "127.0.0.1" in link}
        assert {base + name for name in PAGES if name != start} <= {
            link.split("#")[0] for link in inside
        }
        for link in sorted(inside):
            name, _, target = link.removeprefix(base).partition("#")
            await page.goto(base + name)
            await expect(page.locator("h1")).to_contain_text(PAGES[name])
            if target:
                await expect(page.locator(f"#{target}")).to_have_count(1)


@pytest.mark.parametrize("bar", ["header", "footer"])
async def test_the_top_bar_and_the_footer_change_pages(page, site, bar):
    await page.goto(site + "index.html")
    for label, name in (
        ("Research", "research.html"),
        ("Engineering", "engineering.html"),
        ("Study", "index.html"),
    ):
        await page.locator(bar).get_by_role("link", name=label, exact=True).click()
        await expect(page.locator("h1")).to_contain_text(PAGES[name])


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
async def test_changing_pages_fades_around_the_top_bar(open_page, site, motion):
    page = await open_page(reduced_motion=motion)
    await page.add_init_script(
        """addEventListener("pagereveal", async ({ viewTransition }) => {
          await viewTransition?.ready;
          window.fading = document.getAnimations().map((each) => each.effect.pseudoElement);
        });"""
    )
    await page.goto(site + "index.html")
    await page.locator("header").get_by_role("link", name="Research").click()
    await expect(page.locator("h1")).to_contain_text(PAGES["research.html"])
    await page.wait_for_function("window.fading")
    fading = await page.evaluate("fading")
    for part in ("::view-transition-new(root)", "::view-transition-new(top-bar)"):
        assert (part in fading) == (motion == "no-preference")


@pytest.mark.parametrize(
    "button, lands",
    [
        ("Try a question", "index.html#practice"),
        ("Install Groundly", "index.html#start"),
        ("Set it up for your own course", "index.html#start"),
        ("See the results", "research.html#results"),
        ("Follow a request", "engineering.html#board"),
    ],
)
async def test_the_main_buttons_answer_the_mouse(page, site, button, lands):
    await page.goto(site + lands.split(".")[0] + ".html")
    await page.get_by_role("link", name=button).click()
    await expect(page).to_have_url(site + lands)
    await expect(page.locator("#" + lands.split("#")[1]).locator("h2").first).to_be_in_viewport()


@pytest.mark.parametrize("name", PAGES)
async def test_the_top_bar_leads_to_the_commands(page, site, name):
    await page.goto(site + name)
    await page.locator("header").get_by_role("link", name="Install", exact=True).click()
    await expect(page).to_have_url(f"{site}{name}#start")
    await expect(page.locator("#cmds")).to_be_in_viewport()


@pytest.mark.parametrize(
    "width", [320, 390, 480, 481, 600, 601, 680, 681, 768, 800, 801, 900, 1000, 1440]
)
async def test_the_top_bar_fits(open_page, site, width):
    page = await open_page(viewport={"width": width, "height": 800})
    await page.goto(site + "index.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    boxes = await page.eval_on_selector_all(
        "header a",
        """(all) => all.map((a) => a.getBoundingClientRect()).filter((box) => box.width)
          .map(({ left, right, height }) => ({ left, right, height }))""",
    )
    assert boxes[0]["left"] >= 0 and boxes[-1]["right"] <= width
    for one, next_one in itertools.pairwise(boxes):
        assert one["right"] <= next_one["left"]
    assert all(44 <= box["height"] <= 64 for box in boxes), "a link wraps or is small"
    squeezed = "(all) => all.filter((a) => a.scrollWidth > a.clientWidth + 1).length"
    assert await page.eval_on_selector_all("header a", squeezed) == 0
    await expect(page.locator("header .install")).to_be_visible(visible=width > 800)
    for sides in (boxes[0], boxes[-1]):  # the logo and the GitHub icon
        assert sides["right"] - sides["left"] >= 44
    assert await page.locator("header").evaluate("(bar) => bar.offsetHeight") == 65


async def test_the_footer_links_suit_a_thumb(open_page, site):
    page = await open_page(viewport={"width": 390, "height": 844})
    await page.goto(site + "index.html")
    for link in await page.locator("footer a").all():
        assert (await link.bounding_box())["height"] >= 44


@pytest.mark.parametrize("host", ["site", "subsite"])
@pytest.mark.parametrize("address", ["nothing", "no/such/page.html"])
async def test_a_wrong_address_leads_to_the_study_page(request, page, problems, host, address):
    base = request.getfixturevalue(host)
    response = await page.goto(base + address)
    assert response.status == 404
    await expect(page).to_have_title("Groundly: page not found")
    await expect(page.get_by_role("heading", name="Page not found")).to_be_visible()
    problems.clear()  # the browser logs the 404
    await page.get_by_role("link", name="Go to the study page").click()
    await expect(page.locator("h1")).to_contain_text(PAGES["index.html"])


async def test_a_page_that_fails_to_load_says_so_and_reloads(page, site, problems):
    # The page's own script: nodes 0 and 1 are the layout and the error page.
    own = re.compile(r"/nodes/(?![01]\.)\d+\.[^/]*\.js$")
    await page.route(own, lambda route: route.abort())
    await page.goto(site + "research.html")
    await expect(
        page.get_by_role("heading", name="This page didn’t finish loading")
    ).to_be_visible()
    await expect(page).to_have_title("Groundly: page didn’t load")
    await expect(page.get_by_text("Page not found")).to_have_count(0)
    await expect(page.get_by_role("link", name="Go to the study page")).to_be_visible()
    problems.clear()  # the browser logs the failed script
    await page.unroute(own)
    await page.get_by_role("button", name="Reload the page").click()
    await expect(page.locator("h1")).to_contain_text(PAGES["research.html"])


def test_every_page_links_to_the_source_at_the_same_commit(site):
    html = "".join((WEBSITE / "build" / name).read_text() for name in PAGES)
    commits = re.findall(r"github\.com/paulhondola/groundly/blob/([^/]+)/", html)
    assert len(commits) > 10
    assert len(set(commits)) == 1 and re.fullmatch("[0-9a-f]{40}", commits[0])


# Every scrollY the page has, frame by frame.
FRAMES = """window.seen = [];
(function frame() {
  if (document.documentElement) seen.push(scrollY);
  requestAnimationFrame(frame);
})();"""


class Visit:
    """One visitor on the Study page, and the script requests that can be held back."""

    def __init__(self, page, base):
        self.page, self.base = page, base
        self.open = asyncio.Event()
        self.open.set()

    async def start(self, address="index.html", at=None, held=True):
        await self.page.add_init_script(FRAMES)
        if held:  # a route turns the browser's cache off
            await self.page.route("**/*.js", self._script)
        await self.page.goto(self.base + address)
        await self.page.evaluate("document.fonts.ready.then(() => true)")
        await self.settled()
        if at is not None:
            await self.page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", at)
        # A frame or two, so the place is recorded.
        await self.page.wait_for_timeout(100)

    async def _script(self, route):
        await self.open.wait()
        await route.continue_()

    async def settled(self):
        await expect(self.page.locator("html.settled")).to_have_count(1)

    async def y(self):
        return await self.page.evaluate("scrollY")

    async def follow(self, selector):
        # Playwright's own click scrolls the page first.
        await self.page.locator(selector).first.evaluate("(link) => link.click()")

    async def research(self):
        await self.follow("header a[href='research.html']")
        await self.page.wait_for_url(self.base + "research.html")

    async def glided(self, before=None):
        """Waits until the page stands elsewhere than before and stays there for 200 ms."""
        before = await self.y() if before is None else before
        await self.page.wait_for_function("(before) => scrollY !== before", arg=before)
        last = None
        while (now := await self.y()) != last:
            last = now
            await self.page.wait_for_timeout(200)
        return last

    async def release(self):
        """Lets the held scripts go, a while after the last step."""
        await self.page.wait_for_timeout(600)
        self.open.set()
        await self.page.wait_for_load_state("load")
        await self.page.wait_for_timeout(400)

    async def again(self, how, held):
        """Reload, or Research and Back."""
        if how == "back":
            await self.research()
        if held:
            self.open.clear()
        wait_until = "commit" if held else "load"
        if how == "back":
            await self.page.go_back(wait_until=wait_until)
            await self.page.wait_for_url(self.base + "index.html", wait_until=wait_until)
        else:
            await self.page.reload(wait_until=wait_until)


@pytest.mark.parametrize("how", ["reload", "back"])
async def test_reload_and_back_keep_the_place(page, site, how):
    visit = Visit(page, site)
    await visit.start(at=3000)
    assert await visit.y() == 3000
    await visit.again(how, held=True)
    await page.wait_for_function("scrollY === 3000")
    await visit.release()
    assert await visit.y() == 3000
    # Without a cache Chromium can show another place, above 3000, until the fonts are there.
    assert not [y for y in await page.evaluate("seen") if 0 < y < 3000]


@pytest.mark.parametrize("how", ["reload", "back"])
async def test_reload_and_back_leave_a_visitor_who_scrolls_alone(page, site, how):
    visit = Visit(page, site)
    await visit.start(at=3000)
    await visit.again(how, held=True)
    await page.wait_for_function("scrollY === 3000")
    await page.mouse.move(700, 450)
    await page.mouse.wheel(0, 500)
    await page.wait_for_function("scrollY === 3500")
    await visit.release()
    assert await visit.y() == 3500


async def test_a_reload_leaves_a_visitor_at_the_top_alone(page, site):
    visit = Visit(page, site)
    await visit.start(at=3000)
    await visit.again("reload", held=True)
    await page.wait_for_function("scrollY === 3000")
    await page.mouse.move(700, 450)
    await page.mouse.wheel(0, -5000)
    await page.wait_for_function("scrollY === 0")
    await visit.release()
    assert await visit.y() == 0


@pytest.mark.parametrize("how", ["reload", "back"])
async def test_an_address_with_a_section_keeps_the_place(page, site, how):
    visit = Visit(page, site)
    await visit.start("index.html#practice", held=False)
    stopped = await visit.glided(before=0)
    await page.evaluate("scrollTo({ top: 4000, behavior: 'instant' })")
    await page.wait_for_timeout(100)
    await page.evaluate("seen.length = 0")
    if how == "back":
        await visit.research()
        await page.go_back()
        await page.wait_for_url(site + "index.html#practice")
    else:
        await page.reload()
    await visit.settled()
    await page.wait_for_timeout(600)
    assert await visit.y() == 4000
    assert stopped not in await page.evaluate("seen")


@pytest.mark.parametrize("journey", ["back", "research and back twice"])
async def test_back_from_a_link_on_the_page_keeps_the_place(page, site, journey):
    visit = Visit(page, site)
    await visit.start(at=3000)
    await visit.follow("a[href='#practice']")
    await visit.glided()
    if journey == "back":
        await page.go_back()
        await page.wait_for_url(site + "index.html")
    else:
        await visit.research()
        visit.open.clear()
        await page.go_back(wait_until="commit")
        await page.wait_for_url(site + "index.html#practice", wait_until="commit")
        # Chromium refuses the next step until this page has taken over, a moment after the commit.
        await visit.y()
        await page.go_back(wait_until="commit")
        await page.wait_for_url(site + "index.html", wait_until="commit")
        await visit.release()
    await page.wait_for_function("scrollY === 3000")
    await page.wait_for_timeout(400)
    assert await visit.y() == 3000
