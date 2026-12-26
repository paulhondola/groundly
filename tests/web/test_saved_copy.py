"""After the first visit, the pages open from the copy the browser keeps."""

import pytest
from playwright.async_api import expect

from tests.web.conftest import WEBSITE
from tests.web.scenes import DRAWN
from tests.web.serve import serve
from tests.web.test_arrival import ARRIVED, RECORDER, apart, first, follow, last

# Waits until the worker answers for the page, and returns the names of its copies.
IN_CHARGE = """async () => {
  for (const start = Date.now(); !navigator.serviceWorker.controller; ) {
    if (Date.now() - start > 10_000) throw new Error("no worker took charge");
    await new Promise((next) => setTimeout(next, 20));
  }
  return caches.keys();
}"""


@pytest.fixture
async def visitor(open_page):
    return await open_page(service_workers="allow")


@pytest.mark.parametrize(("folder", "prefix"), [("build", ""), ("build-sub", "/groundly")])
async def test_every_page_opens_without_a_server(visitor, folder, prefix):
    with serve(WEBSITE / folder, prefix) as home:
        await visitor.goto(home)
        assert len(await visitor.evaluate(IN_CHARGE)) == 1
    for address, title in {
        "": "Groundly",
        "index.html": "Groundly",
        "index.html?a=1#start": "Groundly",
        "?a=1": "Groundly",
        "research.html": "Groundly research",
        "engineering.html": "Groundly engineering",
    }.items():
        await visitor.goto(home + address)
        await expect(visitor).to_have_title(title)
        await visitor.wait_for_function(DRAWN, arg=await visitor.query_selector(".story canvas"))


async def test_an_unknown_address_is_still_not_found(visitor, site, problems):
    await visitor.goto(site)
    await visitor.evaluate(IN_CHARGE)
    answer = await visitor.goto(site + "nothing.html")
    assert answer.status == 404
    await expect(visitor.locator("h1")).to_have_text("Page not found")
    problems.clear()  # the 404 is expected


async def test_the_dots_still_carry_over(visitor, site):
    await visitor.add_init_script(RECORDER)
    await visitor.goto(site + "index.html")
    await visitor.evaluate(IN_CHARGE)
    await first(visitor)
    await visitor.wait_for_timeout(ARRIVED)
    assert apart(await follow(visitor, "Research"), await last(visitor)) < 1
