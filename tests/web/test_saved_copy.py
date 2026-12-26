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
  // Past the page's own look for a new build, which could find the one a test publishes next.
  await (await navigator.serviceWorker.ready).update();
  return caches.keys();
}"""

SAVED = """async (copy) => {
  const files = await (await caches.open(copy)).keys();
  return files.map(({ url }) => url.split("/").at(-1));
}"""
# The copies first: a copy that is there while no worker is on its way in is a finished one.
TAKEN_OVER = """async () => {
  const copies = await caches.keys();
  const { active, installing, waiting } = await navigator.serviceWorker.getRegistration();
  return active?.state === "activated" && !installing && !waiting ? copies : [];
}"""
REGISTERED = "async () => (await navigator.serviceWorker.getRegistrations()).length"
LEFT_OUT = ["share.png", "llms.txt", "sitemap.xml", "swarm.html", "swarm"]
PAGES = ["index.html", "research.html", "engineering.html"]


@pytest.fixture
async def visitor(open_page):
    return await open_page(service_workers="allow")


@pytest.mark.parametrize(("folder", "prefix"), [("build", ""), ("build-sub", "/groundly")])
async def test_every_page_opens_without_a_server(visitor, folder, prefix):
    with serve(WEBSITE / folder, prefix) as home:
        await visitor.goto(home)
        [copy] = await visitor.evaluate(IN_CHARGE)
        saved = await visitor.evaluate(SAVED, copy)
        assert not [name for name in saved if name in LEFT_OUT]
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


async def taken_over(page, name):
    """Waits until the worker of this build is in charge, not only downloading."""
    for _ in range(100):
        if f"groundly-site-{name}" in await page.evaluate(TAKEN_OVER):
            return
        await page.wait_for_timeout(100)
    pytest.fail(f"{name} did not take over")


@pytest.fixture
def published(site, tmp_path):
    """A copy of the site, its address, and a way to publish a build of it called name."""
    folder = tmp_path / "site"
    shutil.copytree(WEBSITE / "build", folder)
    now = SimpleNamespace(
        name=json.loads((folder / "_app/version.json").read_text())["version"], files="immutable"
    )

    def publish(name, pages=PAGES):
        """Every hashed file gets another address, and the old addresses are gone."""
        (folder / f"_app/{now.files}").rename(folder / f"_app/{name}")
        for file in [*pages, "service-worker.js"]:
            text = (folder / file).read_text(encoding="utf-8")
            assert now.name in text
            text = text.replace(now.name, name).replace(f"_app/{now.files}/", f"_app/{name}/")
            (folder / file).write_text(text, encoding="utf-8")
        now.name = now.files = name

    with serve(folder, max_age=600) as home:
        yield SimpleNamespace(home=home, folder=folder, publish=publish)


async def test_a_new_build_replaces_the_copy(visitor, published):
    await visitor.goto(published.home)
    [first_copy] = await visitor.evaluate(IN_CHARGE)
    await visitor.evaluate("async () => { await caches.open('another-site'); }")
    before = {first_copy}
    for name in ("second", "third"):
        published.publish(name)
        await visitor.goto(published.home)  # may still be the old one, and fetches the new one
        await taken_over(visitor, name)
        # The copy before stays for the pages that are still loading. Older ones go.
        await copies_become(visitor, {"another-site", f"groundly-site-{name}", *before})
        await visitor.goto(published.home)
        assert f"_app/{name}/" in await visitor.content()
        before = {f"groundly-site-{name}"}


async def test_a_page_still_loading_gets_the_files_of_its_build(visitor, published):
    """The new copy can take over between an old page and the files it asks for."""
    await visitor.goto(published.home)
    await visitor.evaluate(IN_CHARGE)
    styles = await visitor.evaluate("document.querySelector('link[rel=stylesheet]').href")
    published.publish("second")
    await visitor.goto(published.home)
    await visitor.wait_for_function("navigator.serviceWorker.controller")
    assert "_app/second/" not in await visitor.content(), "the old page was expected"
    await taken_over(visitor, "second")
    # Past the browser's own cache, which would hide a missing file for ten minutes.
    assert (
        await visitor.evaluate(
            "async (file) => (await fetch(file, { cache: 'no-store' })).status", styles
        )
        == 200
    )


async def refused(visitor, published, spoil):
    """Publishes a build that spoil then damages, and expects the copy before to stay alone."""
    await visitor.goto(published.home)
    [old] = await visitor.evaluate(IN_CHARGE)
    spoil()
    state = await visitor.evaluate(
        """async () => {
          const site = await navigator.serviceWorker.getRegistration();
          const found = new Promise((done) =>
            site.addEventListener("updatefound", () => done(site.installing), { once: true }));
          await site.update();
          const worker = await found;
          while (!["activated", "redundant"].includes(worker.state))
            await new Promise((next) => setTimeout(next, 20));
          return worker.state;
        }"""
    )
    assert state == "redundant"
    await copies_become(visitor, {old})


async def test_a_page_from_another_build_changes_nothing(visitor, published):
    """As when a publish is caught half-way. Only the version tells the page from a new one."""

    def spoil():
        worker = published.folder / "service-worker.js"
        text = worker.read_text(encoding="utf-8")
        version = json.loads((published.folder / "_app/version.json").read_text())["version"]
        worker.write_text(text.replace(version, "second"), encoding="utf-8")

    await refused(visitor, published, spoil)


async def test_a_failed_download_changes_nothing(visitor, published, problems):
    def spoil():
        published.publish("second")
        (published.folder / "mark.svg").rename(published.folder / "gone.svg")

    await refused(visitor, published, spoil)
    problems.clear()  # the 404 is expected


async def test_an_open_page_asks_for_the_new_build(visitor, site):
    """The browser asks by itself too, but not while the moving dots keep a slow machine busy."""
    await visitor.add_init_script(
        """{
          const { update } = ServiceWorkerRegistration.prototype;
          window.asked = 0;
          ServiceWorkerRegistration.prototype.update = function () {
            window.asked += 1;
            return update.call(this);
          };
        }"""
    )
    await visitor.goto(site)
    await visitor.evaluate(IN_CHARGE)
    await visitor.goto(site + "research.html")
    await visitor.wait_for_function("window.asked === 1")


async def test_broken_storage_leaves_the_network(visitor, published):
    worker = published.folder / "service-worker.js"
    broken = """
self.addEventListener("activate", () => {
  CacheStorage.prototype.open = CacheStorage.prototype.match = async () => {
    throw new Error("broken");
  };
});"""
    worker.write_text(worker.read_text(encoding="utf-8") + broken, encoding="utf-8")
    await visitor.goto(published.home)
    await visitor.evaluate(IN_CHARGE)
    await visitor.goto(published.home + "research.html")
    await expect(visitor).to_have_title("Groundly research")


async def test_the_copy_can_be_retired(visitor, published):
    await visitor.goto(published.home)
    await visitor.evaluate(IN_CHARGE)
    await visitor.evaluate("async () => { await caches.open('another-site'); }")
    # As built: its one import only gives self a type.
    retire = (WEBSITE / "src/service-worker/retire.ts").read_text(encoding="utf-8")
    worker = published.folder / "service-worker.js"
    worker.write_text(re.sub("^import .*", "", retire, flags=re.MULTILINE), encoding="utf-8")
    await visitor.goto(published.home)
    await copies_become(visitor, {"another-site"})
    for _ in range(100):
        if not await visitor.evaluate(REGISTERED):
            return
        await visitor.wait_for_timeout(100)
    pytest.fail("the worker is still registered")
