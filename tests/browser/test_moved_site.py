"""The website's old address forwards every link, also from a browser that saved the old site."""

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.parse import quote

import pytest

MOVED = Path(__file__).parents[2] / ".github" / "moved-site"
NEW = "https://paulhondola.github.io/groundly-web/"
PAGES = {"": "", "index.html": ""} | {n: n for n in ("research.html", "engineering.html")}
OTHERS = ("swarm", "swarm.html", "llms.txt", "no/such page")

# A stand-in for the site that was here: its worker answers every visit from its own copy.
OLD_PAGE = """<!doctype html><title>Old site</title>
<script>navigator.serviceWorker.register("service-worker.js")</script>"""
OLD_WORKER = """
self.addEventListener("install", (event) => event.waitUntil((async () => {
  await (await caches.open("groundly-site-old")).add("index.html");
  await self.skipWaiting();
})()));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => event.respondWith((async () =>
  (await caches.match("index.html")) ?? fetch(event.request))()));
"""


@pytest.fixture
def old_address():
    """What /groundly/ serves: `folder` can change, as when something else is published."""
    now = SimpleNamespace(folder=MOVED)

    class Handler(SimpleHTTPRequestHandler):
        def translate_path(self, path: str) -> str:
            self.directory = str(now.folder)
            return super().translate_path(path.removeprefix("/groundly"))

        def do_GET(self) -> None:
            # GitHub Pages compares contents. This server compares dates, and would keep the old
            # file.
            del self.headers["If-Modified-Since"]
            super().do_GET()

        def send_error(self, code: int, *args: object, **kwargs: object) -> None:
            """As GitHub Pages does, answers an unknown address with 404.html."""
            page = now.folder / "404.html"
            if code != 404 or not page.exists():
                return super().send_error(code, *args, **kwargs)
            self.send_response(404)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(page.read_bytes())

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        now.url = f"http://127.0.0.1:{server.server_port}/groundly/"
        yield now
        server.shutdown()


async def new_site_answers(context) -> None:
    await context.route(
        f"{NEW}**", lambda route: route.fulfill(content_type="text/html", body="<title>New</title>")
    )


@pytest.mark.parametrize("name", PAGES)
async def test_an_old_link_arrives_at_its_page(page, old_address, name):
    await new_site_answers(page.context)
    await page.goto(f"{old_address.url}{name}?a=1#start", wait_until="commit")
    await page.wait_for_url(f"{NEW}{PAGES[name]}?a=1#start", timeout=5000)


@pytest.mark.parametrize("name", PAGES)
async def test_an_old_link_works_without_javascript(page, old_address, name):
    async with await page.context.browser.new_context(java_script_enabled=False) as context:
        await new_site_answers(context)
        plain = await context.new_page()
        await plain.goto(f"{old_address.url}{name}", wait_until="commit")
        await plain.wait_for_url(f"{NEW}{PAGES[name]}", timeout=5000)


@pytest.mark.parametrize("name", OTHERS)
async def test_any_other_old_link_keeps_its_path(page, old_address, name):
    await new_site_answers(page.context)
    await page.goto(f"{old_address.url}{name}?a=1#start", wait_until="commit")
    await page.wait_for_url(f"{NEW}{quote(name)}?a=1#start", timeout=5000)


async def test_any_other_old_link_works_without_javascript(page, old_address):
    async with await page.context.browser.new_context(java_script_enabled=False) as context:
        await new_site_answers(context)
        plain = await context.new_page()
        await plain.goto(f"{old_address.url}swarm", wait_until="commit")
        await plain.wait_for_url(NEW, timeout=5000)


@pytest.mark.parametrize("name", [*filter(None, PAGES), "404.html"])
def test_each_page_links_to_the_new_address(name):
    html = (MOVED / name).read_text()
    new = f"{NEW}{PAGES.get(name, '')}"
    assert f'moved to <a href="{new}">' in html
    # Search engines ignore a page that answers 404, so that one names no other.
    assert (f'<link rel="canonical" href="{new}" />' in html) == (name != "404.html")


async def test_a_browser_that_saved_the_old_site_is_forwarded(page, old_address, tmp_path):
    (tmp_path / "index.html").write_text(OLD_PAGE)
    (tmp_path / "service-worker.js").write_text(OLD_WORKER)
    await new_site_answers(page.context)
    old_address.folder = tmp_path
    await page.goto(old_address.url)
    await page.wait_for_function("navigator.serviceWorker.controller", timeout=5000)
    await page.evaluate(
        "Promise.all(['groundly-web-x', 'another-site'].map((n) => caches.open(n)))"
    )

    old_address.folder = MOVED
    await page.goto(old_address.url)
    assert await page.title() == "Old site", "the saved copy still answers the first visit"
    # The browser looks for a new worker behind the visit.
    for _ in range(100):
        copies = set(await page.evaluate("caches.keys()"))
        if "groundly-site-old" not in copies:
            break
        await page.wait_for_timeout(100)
    # Every site of this account shares one storage.
    assert copies == {"groundly-web-x", "another-site"}
    for _ in range(50):
        workers = await page.evaluate(
            "navigator.serviceWorker.getRegistrations().then((all) => all.length)"
        )
        if not workers:
            break
        await page.wait_for_timeout(100)
    assert workers == 0
    await page.goto(old_address.url, wait_until="commit")
    await page.wait_for_url(NEW, timeout=5000)
