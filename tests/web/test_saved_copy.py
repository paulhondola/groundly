"""After the first visit, the pages open from the copy the browser keeps."""

import json
import re
import shutil
from types import SimpleNamespace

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


async def copies_become(page, names):
    for _ in range(100):
        found = set(await page.evaluate("caches.keys()"))
        if found == names:
            return
        await page.wait_for_timeout(100)
    pytest.fail(f"the browser keeps {found}")


@pytest.fixture
def published(site, tmp_path):
    """A copy of the site, its address, and a way to publish a build of it called name."""
    folder = tmp_path / "site"
    shutil.copytree(WEBSITE / "build", folder)
    version = json.loads((folder / "_app/version.json").read_text())["version"]
    page, worker = folder / "index.html", folder / "service-worker.js"
    html, script = page.read_text(encoding="utf-8"), worker.read_text(encoding="utf-8")
    assert version in script

    def publish(name, html=html):
        page.write_text(html.replace("Pick up where", name), encoding="utf-8")
        worker.write_text(script.replace(version, name), encoding="utf-8")

    with serve(folder) as home:
        yield SimpleNamespace(home=home, html=html, page=page, worker=worker, publish=publish)


async def test_a_new_build_replaces_the_copy(visitor, published):
    await visitor.goto(published.home)
    await visitor.evaluate(IN_CHARGE)
    await visitor.evaluate("async () => { await caches.open('another-site'); }")
    published.publish("second")
    await visitor.goto(published.home)  # may still be the old one, and fetches the new one
    await copies_become(visitor, {"another-site", "groundly-site-second"})
    await visitor.goto(published.home)
    await expect(visitor.locator("h1")).to_contain_text("second")


async def test_a_page_from_another_build_changes_nothing(visitor, published):
    """As when a publish is caught half-way: the page asks for a file the worker doesn't know."""
    await visitor.goto(published.home)
    [old] = await visitor.evaluate(IN_CHARGE)
    mixed = re.sub(r"nodes/2\.[\w-]+\.js", "nodes/2.other.js", published.html)
    assert mixed != published.html
    published.publish("mixed", mixed)
    state = await visitor.evaluate(
        """async () => {
          const site = await navigator.serviceWorker.getRegistration();
          await site.update();
          const worker = site.installing ?? site.waiting ?? site.active;
          while (!["activated", "redundant"].includes(worker.state))
            await new Promise((next) => setTimeout(next, 20));
          return worker.state;
        }"""
    )
    assert state == "redundant"
    await visitor.goto(published.home)
    await expect(visitor.locator("h1")).to_contain_text("Pick up where")
    assert old in await visitor.evaluate("caches.keys()")


async def test_the_copy_can_be_retired(visitor, published):
    await visitor.goto(published.home)
    await visitor.evaluate(IN_CHARGE)
    # As built: its one import only gives self a type.
    retire = (WEBSITE / "src/service-worker/retire.ts").read_text(encoding="utf-8")
    published.worker.write_text(
        re.sub("^import .*", "", retire, flags=re.MULTILINE), encoding="utf-8"
    )
    await visitor.goto(published.home)
    await copies_become(visitor, set())
    published.page.write_text(published.html.replace("Pick up where", "third"), encoding="utf-8")
    await visitor.goto(published.home)
    await expect(visitor.locator("h1")).to_contain_text("third")
