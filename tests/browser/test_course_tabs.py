"""A course's three tabs, Map, Practice and Material, in Chromium against the committed build."""

import asyncio
import re
from urllib.parse import urlsplit

import pytest
from fastmcp import Client
from groundly_server.infra.workers import RagUnavailable
from playwright.async_api import Page, expect

from tests.browser.course import (
    BEACON,
    LEDGER,
    PDFS,
    UNREACHABLE,
    all_kinds,
    ask,
    draft,
    index,
    map_course,
    open_tab,
    open_topic,
    panel_of,
    tab_of,
    take,
    title,
    tree,
)
from tests.browser.test_jobs_panel import STREAM, drop_listeners, gate, listeners
from tests.browser.test_runs import (
    NOTHING,
    RAN,
    asked,
    bad_run,
    button,
    go,
    job,
    listed,
    now,
    strip,
)
from tests.conftest import wait_job
from tests.integration.test_import_http import _export, _held_build, _post
from tests.integration.test_runs import _mapped
from tests.worker import FixedWorker

__all__ = ["gate"]

NOTE = {"a.md": f"# A\n\n{LEDGER}\n"}


async def mapped(site, subject="demo", **files) -> int:
    """A course with one topic; the topic's id."""
    await index(site, subject, **(files or NOTE))
    await map_course(site, subject, draft(LEDGER))
    found = await site.client.get(f"/api/subjects/{subject}/tree")
    return found.json()["topics"][0]["id"]


async def start(site, **body) -> int:
    r = await site.client.post("/api/subjects/demo/index", json=body)
    assert r.status_code == 202, r.text
    return r.json()["id"]


async def read(site, **body) -> dict:
    return await wait_job(site.client, await start(site, **body))


async def state_of(site, job_id: int) -> str:
    return (await site.client.get(f"/api/jobs/{job_id}")).json()["state"]


def files(page: Page):
    return page.get_by_role("region", name="Files", exact=True)


def unread(page: Page):
    return page.get_by_role("region", name="Files that couldn't be read")


def read_again(page: Page):
    return page.get_by_role("button", name="Read the folder again")


def searches(page: Page) -> list[str]:
    urls: list[str] = []
    page.on(
        "request",
        lambda r: urls.append(r.url) if urlsplit(r.url).path.endswith("/search") else None,
    )
    return urls


async def search(page: Page, words: str) -> None:
    box = page.get_by_role("textbox", name="Search in this course")
    await box.fill(words)
    await box.press("Enter")


async def focus(page: Page) -> None:
    await page.evaluate("window.dispatchEvent(new Event('focus'))")


async def shown(page: Page) -> None:
    """As on a return to the tab, which reads the job list again."""
    await page.evaluate("window.dispatchEvent(new Event('visibilitychange'))")


def index_job(job_id: int, state: str, **fields) -> dict:
    """A reading or an import as the job list gives it."""
    live = state in ("queued", "running", "cancelling")
    return {
        "id": job_id,
        "kind": "index",
        "subject": "demo",
        "sources": None,
        "state": state,
        "created_at": now(),
        "started_at": now(),
        "finished_at": None if live else now(),
        "retry_of": None,
        "error": None,
        "reason": None,
    } | fields


def locked(folder, name: str = "locked.md"):
    """A file Core can't open."""
    path = folder / name
    path.write_text("# Locked\n")
    path.chmod(0)
    return path


async def test_the_open_tab_is_in_the_address(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/demo")
    await expect(tab_of(page, "Map")).to_have_attribute("aria-current", "page")
    # By keyboard: the focus stays on the tab it opened.
    await tab_of(page, "Practice").press("Enter")
    await expect(page).to_have_url(f"{site.url}/s/demo?tab=practice")
    await expect(tab_of(page, "Map")).not_to_have_attribute("aria-current", "page")
    await expect(tab_of(page, "Practice")).to_be_focused()
    await page.go_back()
    await expect(page).to_have_url(f"{site.url}/s/demo")
    await expect(tab_of(page, "Map")).to_have_attribute("aria-current", "page")
    await open_tab(page, "Material")
    await page.reload()
    await expect(files(page)).to_contain_text("a.md")
    await page.goto(f"{site.url}/s/demo?tab=nonsense")
    await expect(tab_of(page, "Map")).to_have_attribute("aria-current", "page")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()


async def test_the_selected_topic_survives_a_change_of_tab(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/demo")
    panel = await open_topic(page, title(LEDGER))
    await expect(panel).to_be_visible()
    await open_tab(page, "Practice")
    await expect(panel).to_have_count(0)
    await open_tab(page, "Map")
    await expect(panel_of(page)).to_contain_text(title(LEDGER))
    await expect(page.get_by_role("dialog")).to_have_count(0)


async def test_only_the_open_tab_asks_for_agents(run_site, page):
    rc = run_site
    await rc.course()
    agents = asked(page)
    await page.goto(f"{rc.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("deadlock.md")
    await open_tab(page, "Practice")
    await expect(page.get_by_text("Tests you take show up here.")).to_be_visible()
    await page.wait_for_timeout(1000)
    assert agents == []
    await open_tab(page, "Map")
    await expect(button(page, "Create topic map")).to_be_visible()
    assert len(agents) == 1


async def test_search_stays_in_the_course(site, page):
    await index(site, "other", **{"z.md": f"# Z\n\n{BEACON}\n"})
    await index(site, **{"slides.pdf": PDFS / "01-processes.pdf"})
    requests = searches(page)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_role("textbox", name="Subject")).to_have_count(0)
    await search(page, "circular wait")
    hit = page.get_by_role("listitem").filter(has_text="groundly://demo/").first
    await expect(hit.get_by_role("link")).to_have_attribute(
        "href", re.compile(r"^/s/demo/materials/corpus/slides\.pdf#page=\d+$")
    )
    assert all("/api/subjects/demo/search" in url for url in requests), requests

    route = "**/api/subjects/demo/search*"
    await page.route(
        route, lambda r: r.fulfill(json={"subject": "demo", "hits": [], "waiting": 0, "failed": 0})
    )
    await search(page, "nothing like it")
    await expect(page.get_by_text("No hits.")).to_be_visible()
    await page.route(route, lambda r: r.fulfill(status=409, json={"detail": "index first"}))
    await search(page, "refused")
    await expect(page.get_by_role("alert")).to_have_text("index first")


@pytest.mark.parametrize("width", [1280, 375])
async def test_reading_again_shows_progress_and_cancel(site, page, gate, width):
    gate.set()
    await mapped(site)
    gate.clear()
    (site.folder / "later.md").write_text("# Later\n\nmore words to read\n")
    await page.set_viewport_size({"width": width, "height": 800})
    await page.goto(f"{site.url}/s/demo?tab=material")
    await read_again(page).click()
    await expect(page.locator("main").get_by_text(re.compile("^Reading files"))).to_be_visible()
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )
    await page.get_by_role("button", name="Stop", exact=True).click()
    await expect(page.locator("main").get_by_text("Stopping", exact=True)).to_be_visible()
    await expect(page.get_by_role("button", name="Stop", exact=True)).to_have_count(0)
    gate.set()
    await expect(page.locator("main").get_by_text("Stopping", exact=True)).to_have_count(
        0, timeout=60_000
    )


async def test_material_shows_the_working_reading_and_not_the_waiting_one(site, page, gate):
    gate.set()
    await mapped(site)
    gate.clear()
    (site.folder / "later.md").write_text("# Later\n\nmore words to read\n")
    working = await start(site)
    # A request made while the first job is still queued joins it, and then nothing waits.
    async with asyncio.timeout(15):
        while await state_of(site, working) != "running":
            await asyncio.sleep(0.02)
    waiting = await start(site)
    assert working != waiting
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.locator("main").get_by_text(re.compile("^Reading files"))).to_be_visible()
    await expect(page.locator("main").get_by_text("Waiting to read files")).to_have_count(0)
    await page.get_by_role("button", name="Stop", exact=True).click()
    await expect(page.locator("main").get_by_text("Stopping", exact=True)).to_be_visible()
    assert await state_of(site, working) == "cancelling"
    assert await state_of(site, waiting) == "queued"


async def test_a_waiting_reading_can_be_cancelled_from_material_on_a_phone(site, page):
    await mapped(site)
    await listed(page, index_job(95, "queued"))
    cancelled: list[str] = []

    async def cancel(route):
        cancelled.append(route.request.method)
        await route.fulfill(status=409, json={"detail": "it just started"})

    await page.route("**/api/jobs/95/cancel", cancel)
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.locator("main").get_by_text("Waiting to read files")).to_be_visible()
    await page.locator("main").get_by_role("button", name="Cancel", exact=True).click()
    await expect(page.get_by_text("it just started")).to_be_visible()
    assert cancelled == ["POST"]
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


async def test_a_refused_read_again_says_why_and_a_refused_stop_goes(site, page):
    await mapped(site)
    working = index_job(90, "running", files={"read": 41, "failed": 0})
    await listed(page, working)
    await page.route(
        "**/api/subjects/demo/index",
        lambda r: r.fulfill(status=409, json={"detail": "not while exporting"}),
    )
    await page.route(
        "**/api/jobs/90/cancel",
        lambda r: r.fulfill(status=409, json={"detail": "it just finished"}),
    )
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.locator("main").get_by_text("Reading files, 41 read")).to_be_visible()
    await read_again(page).click()
    await expect(page.get_by_role("alert")).to_have_text("not while exporting")
    await page.get_by_role("button", name="Stop", exact=True).click()
    await expect(page.get_by_text("it just finished")).to_be_visible()
    await page.unroute("**/api/jobs")
    await listed(page, working | {"state": "succeeded", "finished_at": now()})
    await shown(page)
    await expect(page.get_by_text("it just finished")).to_have_count(0)


async def test_failed_files_are_named_with_their_cause(site, page):
    (site.folder / "a.md").write_text(NOTE["a.md"])
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    locked(site.folder)
    job_id = (await read(site, path=str(site.folder)))["id"]
    detail = (await site.client.get(f"/api/jobs/{job_id}")).json()
    causes = {i["relative_path"]: i["error"] for i in detail["items"] if i["status"] == "failed"}
    assert set(causes) == {"broken.pdf", "locked.md"}, detail["items"]

    await page.goto(f"{site.url}/s/demo")
    await expect(tab_of(page, "Material")).to_have_accessible_name(re.compile("2 files"))
    await open_tab(page, "Material")
    found = unread(page).get_by_role("listitem")
    await expect(found).to_have_count(2)
    for name, cause in causes.items():
        await expect(found.filter(has_text=name)).to_contain_text(cause)


async def two_sources(site):
    """Source `a` holds a file Core can't open; `b` is fine. Both are read."""
    a, b = site.folder.parent / "a", site.folder.parent / "b"
    for folder, words in ((a, LEDGER), (b, BEACON)):
        folder.mkdir()
        (folder / f"{folder.name}.md").write_text(f"# N\n\n{words}\n")
    locked(a)
    await read(site, path=str(a))
    await read(site, path=str(b))
    return a, b


async def test_failed_files_stay_after_another_folder_was_read(site, page):
    _a, b = await two_sources(site)
    await read(site, path=str(b))
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(unread(page)).to_contain_text("locked.md")


async def test_failed_files_stay_when_a_reading_could_not_reach_their_source(site, page):
    a, _b = await two_sources(site)
    a.rename(a.with_name("away"))
    done = await read(site)
    assert (done["state"], done["unavailable_sources"]) == ("succeeded", ["a"]), done
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(unread(page)).to_contain_text("locked.md")


async def test_failed_files_of_a_source_nobody_chose_are_named(site, page):
    a, b = site.folder.parent / "a", site.folder.parent / "b"
    for folder, words in ((a, LEDGER), (b, BEACON)):
        folder.mkdir()
        (folder / f"{folder.name}.md").write_text(f"# N\n\n{words}\n")
        await read(site, path=str(folder))
    locked(a)
    for found in (site.folder.parent / "home/subjects/demo").rglob("index.db*"):
        found.unlink()
    done = await read(site, path=str(b))
    assert done["sources"] == ["b"]
    assert [i["relative_path"] for i in done["items"] if i["status"] == "failed"] == ["locked.md"]
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(unread(page)).to_contain_text("locked.md")


async def test_materials_number_counts_the_same_files_from_every_tab(site, page):
    (site.folder / "a.md").write_text(NOTE["a.md"])
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    locked(site.folder)
    await read(site, path=str(site.folder))
    for tab in ("", "?tab=practice", "?tab=material"):
        await page.goto(f"{site.url}/s/demo{tab}")
        await expect(tab_of(page, "Material")).to_have_accessible_name(re.compile("2 files"))
    await expect(unread(page).get_by_role("listitem")).to_have_count(2)


async def test_an_earlier_courses_failed_files_do_not_show(site, page):
    (site.folder / "a.md").write_text(NOTE["a.md"])
    path = locked(site.folder)
    await read(site, path=str(site.folder))
    removed = await site.client.post("/api/subjects/demo/remove", json={})
    assert removed.status_code == 200, removed.text
    path.unlink()
    await read(site, path=str(site.folder))
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("a.md")
    await page.wait_for_load_state("networkidle")
    await expect(unread(page)).to_have_count(0)


async def test_failed_files_say_so_when_the_job_cannot_be_read(site, page):
    (site.folder / "a.md").write_text(NOTE["a.md"])
    locked(site.folder)
    await read(site, path=str(site.folder))
    detail = "**/api/jobs/*"
    await page.route(
        detail, lambda r: r.fulfill(status=500, json={"detail": "the job could not be read"})
    )
    await page.route("**/api/events", lambda r: None)  # no stream, so only the button reads again
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_role("alert")).to_have_text("the job could not be read")
    await page.unroute(detail)
    await page.get_by_role("button", name="Try again").click()
    await expect(unread(page)).to_contain_text("locked.md")


async def test_a_failed_grading_run_is_found_on_practice(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await all_kinds(rc, "circular wait", topic_id)
    await take(rc)
    await page.goto(f"{rc.url}/s/demo")
    await go(page, "/s/demo/test?n=10")
    await bad_run(rc, "grade")
    await page.get_by_role("link", name="demo").first.click()
    await expect(tab_of(page, "Practice")).to_have_accessible_name(re.compile("ended badly"))
    await expect(tab_of(page, "Map")).not_to_have_accessible_name(re.compile("ended badly"))
    await open_tab(page, "Practice")
    await expect(strip(page, "Grading")).to_contain_text(NOTHING)


async def test_a_reading_that_failed_shows_its_cause(site, page):
    await mapped(site)
    refused: list[str] = []

    async def retry(route):
        refused.append(route.request.method)
        await route.fulfill(status=409, json={"detail": "that job can't be repeated"})

    await listed(page, index_job(91, "failed", error="the disk is full"))
    await page.route("**/api/jobs/91/retry", retry)
    await page.goto(f"{site.url}/s/demo")
    await expect(tab_of(page, "Material")).to_have_accessible_name(re.compile("ended badly"))
    await open_tab(page, "Material")
    await expect(page.get_by_text("the disk is full")).to_be_visible()
    await page.get_by_role("button", name="Retry").click()
    section = page.get_by_role("region", name="Reading stopped early")
    await expect(section.get_by_role("alert")).to_have_text("that job can't be repeated")
    assert refused == ["POST"]
    await page.unroute("**/api/jobs")
    interrupted = index_job(92, "interrupted")
    await listed(page, interrupted)
    await shown(page)
    await expect(page.get_by_text("Groundly stopped before this finished.")).to_be_visible()


async def test_retry_repeats_a_failed_copy(site, page, monkeypatch):
    (site.folder / "a.md").write_text(NOTE["a.md"])
    await read(site, path=str(site.folder), copy=True)
    (site.folder / "later.md").write_text("# Later\n\nmore words\n")

    def down(self, work):
        raise RagUnavailable()

    with monkeypatch.context() as patched:
        patched.setattr(FixedWorker, "use", down)
        failed = await read(site, path=str(site.folder), copy=True)
    assert failed["state"] == "failed", failed
    (course,) = (await site.client.get("/api/subjects")).json()["subjects"]
    assert course["sources"][0]["mode"] == "copied", course
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_text(failed["error"])).to_be_visible()
    await expect(files(page)).to_contain_text("a.md")
    await expect(files(page)).not_to_contain_text("later.md")
    # Reading again would read Groundly's old copy: only the failed job holds the folder.
    await page.get_by_role("button", name="Retry").click()
    await expect(files(page)).to_contain_text("later.md", timeout=60_000)
    await expect(page.get_by_role("button", name="Retry")).to_have_count(0)


async def test_an_import_stopped_early_says_the_course_is_as_before(site, page):
    await mapped(site)
    stopped = index_job(93, "interrupted", kind="import", created_at=now(60))
    await listed(page, stopped)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_text("The course is as it was before.")).to_be_visible()
    await expect(page.get_by_text("Groundly stopped before this finished.")).to_be_visible()
    await expect(page.get_by_role("button", name="Retry")).to_have_count(0)

    # Asked for before the course was made: the import was placed, and made the course anew.
    await page.unroute("**/api/jobs")
    await listed(page, stopped | {"created_at": "2000-01-01T00:00:00+00:00"})
    await shown(page)
    await expect(page.get_by_text("The course is as it was before.")).to_have_count(0)
    await expect(tab_of(page, "Material")).not_to_have_accessible_name(re.compile("ended badly"))


async def test_a_search_on_screen_is_not_asked_again(run_site, page, gate):
    rc = run_site
    gate.set()
    folder = await rc.course()
    requests = searches(page)
    await page.goto(f"{rc.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("deadlock.md")
    await search(page, "circular wait")
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(1)

    await focus(page)
    await page.evaluate("window.dispatchEvent(new Event('visibilitychange'))")
    await bad_run(rc)
    await page.wait_for_timeout(1500)
    assert len(requests) == 1, requests

    (folder / "later.md").write_text("# Later\n\nmore words\n")
    await wait_job(
        rc.client, (await rc.client.post("/api/subjects/demo/index", json={})).json()["id"]
    )
    await expect(files(page)).to_contain_text("later.md")
    await page.wait_for_timeout(1500)
    assert len(requests) == 2, requests

    gate.clear()
    (folder / "last.md").write_text("# Last\n\nthe last words\n")
    stopped = (await rc.client.post("/api/subjects/demo/index", json={})).json()["id"]
    await rc.client.post(f"/api/jobs/{stopped}/cancel", json={})
    gate.set()
    assert (await wait_job(rc.client, stopped))["state"] == "cancelled"
    await page.wait_for_timeout(1500)
    assert len(requests) == 3, requests


@pytest.mark.parametrize("reading", [False, True])
async def test_a_search_is_asked_once_more_after_a_reading_nobody_announced(site, page, reading):
    await mapped(site)
    requests = searches(page)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await search(page, "ledger")
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(1)
    await listeners(site.app, 1)

    await page.route(STREAM, lambda route: route.abort())
    await drop_listeners(site.app)
    await page.wait_for_timeout(1500)
    if reading:
        (site.folder / "later.md").write_text("# Later\n\nmore words\n")
        await read(site)
    await page.unroute(STREAM)
    await listeners(site.app, 1)
    await page.wait_for_timeout(2000)
    assert len(requests) == 1 + reading, requests


async def test_a_search_that_missed_core_is_asked_when_the_stream_returns(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("a.md")
    await listeners(site.app, 1)
    route = "**/api/subjects/demo/search*"
    await page.route(route, lambda r: r.abort())
    await search(page, "ledger")
    await expect(page.get_by_role("alert")).to_have_text(UNREACHABLE)
    await page.unroute(route)
    await drop_listeners(site.app)
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(1)


async def test_every_submitted_search_is_asked(site, page):
    await mapped(site)
    requests = searches(page)
    await page.goto(f"{site.url}/s/demo?tab=material")
    for count, words in enumerate(("ledger", "lantern", "ledger", "ledger"), 1):
        await search(page, words)
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(300)
        assert len(requests) == count, requests
    await open_tab(page, "Map")
    await open_tab(page, "Material")
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(0)
    await search(page, "ledger")
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(1)
    assert len(requests) == 5, requests


async def marked_on_map_alone(site, page, state: str) -> None:
    topic_id = await mapped(site)
    await listed(page, job(94, "write", topic_id, state))
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(tab_of(page, "Map")).to_have_accessible_name(re.compile("ended badly"))
    for name in ("Practice", "Material"):
        await expect(tab_of(page, name)).not_to_have_accessible_name(re.compile("ended badly"))
    await open_tab(page, "Map")
    # The mark is of the topic's strip too, once that topic is open.
    await open_topic(page, title(LEDGER))
    await expect(tab_of(page, "Map")).to_have_accessible_name(re.compile("ended badly"))


async def test_a_tab_marks_a_run_that_stored_nothing(site, page):
    await marked_on_map_alone(site, page, "succeeded")


async def test_a_tab_marks_an_interrupted_run(site, page):
    await marked_on_map_alone(site, page, "interrupted")


async def test_a_course_without_files_says_what_comes_first(site, page):
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    await read(site, path=str(site.folder))
    agents = asked(page)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text("The files have to be read first.")).to_be_visible()
    await expect(page.get_by_text("map my demo course")).to_have_count(0)
    await expect(button(page, "Create topic map")).to_have_count(0)
    await page.locator("main").get_by_role("link", name="Go to Material").click()
    await expect(unread(page)).to_contain_text("broken.pdf")
    assert agents == []


async def test_material_is_read_again_when_the_stream_returns(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("1 material")
    await listeners(site.app, 1)
    await page.route(STREAM, lambda route: route.abort())
    await drop_listeners(site.app)
    await page.wait_for_timeout(1500)
    (site.folder / "later.md").write_text("# Later\n\nmore words\n")
    await read(site)
    await expect(files(page).get_by_text("later.md")).to_have_count(0)
    await page.unroute(STREAM)
    await expect(files(page).get_by_text("later.md")).to_be_visible(timeout=15_000)
    await expect(files(page)).to_contain_text("2 materials")


async def test_an_unavailable_copied_source_has_no_files_included(site, page):
    folder = await index(site, **NOTE)
    folder.rename(folder.with_name("away"))
    await read(site)

    async def copied(route):
        reply = await route.fetch()
        body = await reply.json()
        body["subjects"][0]["sources"][0]["mode"] = "copied"
        await route.fulfill(response=reply, json=body)

    await page.goto(f"{site.url}/s/demo?tab=material")
    source = files(page).locator("summary").filter(has_text="corpus")
    await expect(source).to_contain_text("unavailable")
    await page.route("**/api/subjects", copied)
    await page.reload()
    await expect(source).to_contain_text("Files not included")
    await expect(source).not_to_contain_text("unavailable")


async def test_practice_names_tests_with_answers_waiting(site, page):
    topic_id = await mapped(site)
    await all_kinds(site, LEDGER, topic_id)
    attempt = await take(site)
    await page.goto(f"{site.url}/s/demo")
    await expect(tab_of(page, "Practice")).to_have_accessible_name(re.compile("1 answer"))
    await open_tab(page, "Practice")
    waiting = page.get_by_role("region", name="1 answer not graded yet")
    await expect(waiting.get_by_role("link")).to_have_count(1)
    await expect(waiting.get_by_role("link")).to_have_attribute(
        "href", f"/s/demo/attempts/{attempt}"
    )
    await expect(page.get_by_role("region", name="Past tests")).to_contain_text("correct")


async def test_grade_now_starts_one_run_for_the_course(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await ask(rc, "circular wait", topic_id, "open", count=2)
    await take(rc)
    await take(rc)
    rc.script({"sleep": 120})
    await page.goto(f"{rc.url}/s/demo?tab=practice")
    await expect(page.get_by_role("region", name=re.compile("not graded yet"))).to_be_visible()
    await button(page, "Grade now").dblclick()
    await expect(strip(page, "Grading")).to_contain_text("Working", timeout=RAN)
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    assert [j["run"]["flow"] for j in jobs if j["kind"] == "run"] == ["grade"]


async def test_without_an_agent_map_and_practice_say_what_to_tell_it(site, page):
    await index(site, "bare", **NOTE)
    topic_id = await mapped(site)
    await all_kinds(site, LEDGER, topic_id)
    await take(site)
    await page.goto(f"{site.url}/s/bare")
    await expect(page.get_by_text("map my bare course")).to_be_visible()
    await expect(page.get_by_text("this test has no sandbox")).to_be_visible()
    await page.goto(f"{site.url}/s/demo?tab=practice")
    await expect(page.get_by_text("grade my test")).to_be_visible()
    await expect(page.get_by_text("this test has no sandbox")).to_be_visible()


async def test_a_broken_course_shows_its_cause(site, page):
    await mapped(site)
    (site.folder.parent / "home/subjects/demo/sources.toml").write_text("not [ toml")
    listed_reply = (await site.client.get("/api/subjects")).json()
    cause = listed_reply["broken"][0]["error"]
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_text(cause)).to_be_visible()
    await expect(page.get_by_role("navigation", name="Course", exact=True)).to_have_count(0)
    await expect(read_again(page)).to_have_count(0)


async def test_a_course_that_is_gone_says_so(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/nowhere")
    await expect(page.get_by_text("There is no course named nowhere")).to_be_visible()
    await expect(page.get_by_role("navigation", name="Course", exact=True)).to_have_count(0)
    await expect(page.get_by_role("alert")).to_have_count(0)


async def test_the_panel_moves_below_when_the_content_is_narrow(site, page):
    await mapped(site)
    await page.set_viewport_size({"width": 900, "height": 800})
    await page.goto(f"{site.url}/s/demo")
    await open_topic(page, title(LEDGER))
    await expect(page.locator('aside[aria-labelledby="topic-panel-title"]')).to_be_visible()
    # 736px of content in an 800px window: no room beside the map.
    await page.set_viewport_size({"width": 800, "height": 800})
    await expect(page.get_by_role("dialog")).to_be_visible()
    await expect(page.locator('aside[aria-labelledby="topic-panel-title"]')).to_have_count(0)


def card(page: Page, name: str):
    return page.get_by_role("region", name=name, exact=True)


def suggested(page: Page):
    return card(page, "Study next")


def unfinished(page: Page):
    return card(page, "Unfinished test")


async def two_topics(site) -> list[int]:
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    await map_course(site, "demo", draft(LEDGER), draft(BEACON))
    return [t["id"] for t in await tree(site)]


async def tool_names(site) -> str:
    async with Client(site.app.state.mcp) as mcp:
        reply = (await mcp.call_tool("progress", {"subject": "demo"})).structured_content
    return reply["study_next"]["title"]


async def back_to_map(page: Page) -> None:
    await page.get_by_role("link", name="Back to demo").click()
    await expect(tab_of(page, "Map")).to_have_attribute("aria-current", "page")


async def drawn(site, page: Page, query: str = "n=10") -> None:
    await page.goto(f"{site.url}/s/demo/test?{query}")
    await expect(page.get_by_role("heading", name=re.compile("Question 1 of"))).to_be_visible()


async def answer(page: Page) -> None:
    await page.keyboard.press("1")
    await expect(page.locator("input:checked")).to_have_count(1)


async def test_study_next_names_the_topic_the_tool_names(site, page):
    first, second = await two_topics(site)
    await ask(site, LEDGER, first, count=2)
    await ask(site, BEACON, second, count=3)
    await page.goto(f"{site.url}/s/demo")
    await expect(suggested(page)).to_contain_text(await tool_names(site))
    await expect(suggested(page)).to_contain_text("2 questions, not practised yet")

    await take(site, first, right=0)
    await focus(page)
    assert await tool_names(site) == title(BEACON)
    await page.reload()
    await expect(suggested(page)).to_contain_text(title(BEACON))
    await expect(suggested(page)).to_contain_text("3 questions, not practised yet")

    await take(site, second, right=0)
    assert await tool_names(site) == title(LEDGER)
    await page.reload()
    await expect(suggested(page)).to_contain_text(title(LEDGER))
    await expect(suggested(page)).to_contain_text("Last practised today")

    async def older(route):
        reply = await route.fetch()
        body = await reply.json()
        body["study_next"]["last_practised_at"] = now(-9 * 86400)
        await route.fulfill(response=reply, json=body)

    await page.route("**/api/subjects/demo/progress", older)
    await page.reload()
    await expect(suggested(page)).to_contain_text("Last practised 9 days ago")


async def test_study_next_counts_only_the_questions_a_test_draws(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic, count=3)

    async def changed(route):
        reply = await route.fetch()
        body = await reply.json()
        body["topics"][0]["changed_question_count"] = 2
        await route.fulfill(response=reply, json=body)

    await page.route("**/api/subjects/demo/progress", changed)
    await page.goto(f"{site.url}/s/demo")
    await expect(suggested(page)).to_contain_text("1 question, not practised yet")


async def test_study_next_starts_a_test_on_that_topic(site, page):
    first, _ = await two_topics(site)
    await ask(site, LEDGER, first, count=2)
    await page.goto(f"{site.url}/s/demo")
    await suggested(page).get_by_role("link", name="Start a test").click()
    await expect(page).to_have_url(f"{site.url}/s/demo/test?topic={first}&n=10")
    await expect(page.get_by_role("heading", name="Question 1 of 2")).to_be_visible()


async def test_no_card_when_every_topic_is_mastered_or_has_no_question(site, page):
    topic = await mapped(site)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await page.wait_for_load_state("networkidle")
    await expect(suggested(page)).to_have_count(0)
    await expect(unfinished(page)).to_have_count(0)

    await ask(site, LEDGER, topic, count=10)
    await page.reload()
    await expect(suggested(page)).to_be_visible()
    await take(site, topic)
    await page.reload()
    await expect(page.get_by_role("main")).to_contain_text("mastered")
    await page.wait_for_load_state("networkidle")
    await expect(suggested(page)).to_have_count(0)


async def test_continue_opens_the_stored_test(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic, count=3)
    await drawn(site, page, f"topic={topic}&n=5")
    await answer(page)
    await back_to_map(page)
    await expect(unfinished(page)).to_contain_text("1 of 3 answered. Closing this tab ends it.")
    await expect(suggested(page)).to_have_count(0)
    await unfinished(page).get_by_role("link", name="Continue").click()
    await expect(page).to_have_url(f"{site.url}/s/demo/test?n=5&topic={topic}")
    await expect(page.locator("input:checked")).to_have_count(1)


async def test_a_test_without_an_answer_is_not_unfinished(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic, count=2)
    await drawn(site, page)
    await back_to_map(page)
    await expect(suggested(page)).to_be_visible()
    await expect(unfinished(page)).to_have_count(0)


async def test_the_test_saved_last_is_offered(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic, count=3)
    await drawn(site, page, f"topic={topic}&n=5")
    await answer(page)
    await drawn(site, page, "n=10")
    await answer(page)
    # A damaged value beside them hides neither.
    await page.evaluate("sessionStorage.setItem('groundly:test:demo:999', '{not json')")
    await back_to_map(page)
    link = unfinished(page).get_by_role("link", name="Continue")
    await expect(link).to_have_attribute("href", "/s/demo/test?n=10")
    await drawn(site, page, f"topic={topic}&n=5")
    await answer(page)
    await back_to_map(page)
    await expect(link).to_have_attribute("href", f"/s/demo/test?n=5&topic={topic}")


@pytest.mark.parametrize("how", ["removed", "replaced", "reloaded"])
async def test_a_test_of_an_earlier_course_is_not_offered(site, page, tmp_path, monkeypatch, how):
    topic = await mapped(site)
    # The bundle that replaces the course holds none of its questions.
    bundle = await _export(site.client, tmp_path)
    await ask(site, LEDGER, topic, count=2, mark="old")
    old = page.get_by_text(f"STEMMARK{topic}sold")

    if how == "replaced":
        async with _held_build(monkeypatch) as (started, release):
            r = await _post(site.client, bundle, replace=True)
            assert r.status_code == 202, r.text
            await asyncio.wait_for(started.wait(), timeout=30)
            await drawn(site, page)
            await answer(page)
            await back_to_map(page)
            await expect(unfinished(page)).to_be_visible()
            release.set()
            assert (await wait_job(site.client, r.json()["id"]))["state"] == "succeeded"
    else:
        await drawn(site, page)
        await answer(page)
        await back_to_map(page)
        await expect(unfinished(page)).to_be_visible()
        removed = await site.client.post("/api/subjects/demo/remove", json={})
        assert removed.status_code == 200, removed.text
        topic = await mapped(site)
    topic = (await tree(site))[0]["id"]
    await ask(site, LEDGER, topic, count=2, mark="new")
    new = page.get_by_text(f"STEMMARK{topic}snew").first

    if how == "reloaded":
        held = asyncio.Event()

        async def hold(route):
            await held.wait()
            await route.continue_()

        await page.route("**/api/progress", hold)
        async with page.expect_response("**/api/events"):
            await page.goto(f"{site.url}/s/demo/test?n=10")
        await page.wait_for_timeout(500)
        await expect(page.get_by_text("Drawing your test…")).to_be_visible()
        held.set()
        await expect(new).to_be_visible()
        return
    await focus(page)
    await expect(suggested(page)).to_be_visible()
    await expect(unfinished(page)).to_have_count(0)
    await page.get_by_role("link", name="Test the whole course").click()
    await expect(new).to_be_visible()
    await expect(old).to_have_count(0)
    await expect(page.locator("input:checked")).to_have_count(0)
