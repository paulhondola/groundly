"""Sharing a course from its page, in Chromium against the committed build."""

import asyncio
import io
import re
import zipfile
from urllib.parse import urlsplit

import pytest
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    MARKUP,
    UNREACHABLE,
    ask,
    draft,
    index,
    map_course,
    reindex,
    take,
)
from tests.browser.test_runs import go
from tests.conftest import wait_job

NOTE = f"# A\n\n{LEDGER}\n"
PREPARE = "**/api/subjects/demo/export"
INFO = "**/api/subjects/demo/export/info"
PREPARING = "Preparing the bundle. A large course can take a while."


async def mapped(site, subject: str = "demo") -> int:
    """A course with one file and one topic; the topic's id."""
    await index(site, subject, **{"a.md": NOTE})
    await map_course(site, subject, draft(LEDGER))
    found = await site.client.get(f"/api/subjects/{subject}/tree")
    return found.json()["topics"][0]["id"]


def share(page: Page):
    return page.get_by_role("button", name="Share", exact=True)


def dialog(page: Page):
    return page.get_by_role("dialog")


def download_button(page: Page):
    return dialog(page).get_by_role("button", name="Download", exact=True)


def include(page: Page):
    return dialog(page).get_by_role("checkbox", name="Include the course files")


async def open_share(page: Page):
    await share(page).click()
    await expect(download_button(page)).to_be_visible()
    return dialog(page)


def sent(page: Page) -> list[str]:
    """What the page asked a prepared bundle of: requests and downloads."""
    seen: list[str] = []

    def keep(request):
        if urlsplit(request.url).path.startswith("/api/exports/"):
            seen.append(request.url)

    page.on("request", keep)
    page.on("download", lambda download: seen.append(download.url))
    return seen


async def held_prepare(page: Page) -> asyncio.Event:
    """Core's reply to Download waits until the event is set."""
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route(PREPARE, hold)
    return release


async def no_wider_than_the_window(page: Page) -> None:
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


@pytest.mark.parametrize("files", [True, False])
async def test_a_shared_course_imports_like_an_exported_one(site, page, tmp_path, files):
    topic = await mapped(site)
    await ask(site, LEDGER, topic, count=2)
    await take(site)
    info = (await site.client.get("/api/subjects/demo/export/info")).json()
    passages = next(p["count"] for p in info["parts"] if p["name"] == "index")
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await expect(shown.get_by_role("heading", name="Share demo")).to_be_visible()
    await expect(shown.get_by_role("listitem")).to_have_text(
        [
            f"1 file, {len(NOTE.encode())} B",
            f"{passages} passage{'' if passages == 1 else 's'}",
            "1 topic",
            "2 questions, with their answers",
        ]
    )
    await expect(shown.get_by_text("Your test history is never included.")).to_be_visible()
    without = shown.get_by_text("Without them, citations show their text but open no page.")
    await expect(include(page)).to_be_checked()
    await expect(without).to_have_count(0)
    if not files:
        await include(page).uncheck()
        await expect(without).to_be_visible()

    async with page.expect_download() as found:
        await download_button(page).click()
    download = await found.value
    assert download.suggested_filename == "demo.groundly"
    await expect(shown.get_by_role("status")).to_have_text(
        "Your browser is downloading demo.groundly."
    )
    bundle = tmp_path / "shared.groundly"
    await download.save_as(bundle)

    parts = {} if files else {"parts": "index,map,questions"}
    exported = await site.client.get("/api/subjects/demo/export", params=parts)
    with zipfile.ZipFile(bundle) as got, zipfile.ZipFile(io.BytesIO(exported.content)) as expected:
        names = got.namelist()
        assert sorted(names) == sorted(expected.namelist())
    assert any(n.startswith("materials/") for n in names) is files
    assert not any("progress" in n for n in names)
    r = await site.client.post("/api/import", json={"path": str(bundle), "name": "copy"})
    assert r.status_code == 202, r.text
    assert (await wait_job(site.client, r.json()["id"]))["state"] == "succeeded"


async def test_share_names_the_files_it_leaves_out(site, page):
    await mapped(site)

    async def left_out(route):
        reply = await route.fetch()
        counts = {"materials": (2, 1_250_000), "index": (3, None), "map": (2, None)}
        parts = [{"name": n, "count": c, "size": size} for n, (c, size) in counts.items()]
        found = await reply.json() | {"waiting": 2, "failed": 1, "parts": parts}
        await route.fulfill(response=reply, json=found)

    await page.route(INFO, left_out)
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await expect(shown.get_by_role("listitem")).to_have_text(
        ["2 files, 1.2 MB", "3 passages", "2 topics"]
    )
    await expect(
        shown.get_by_text(
            "2 files are waiting to be indexed and 1 failed. They are not in the bundle."
        )
    ).to_be_visible()


async def test_share_says_it_is_preparing(site, page):
    await mapped(site)
    release = await held_prepare(page)
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await download_button(page).click()
    await expect(shown.get_by_role("status")).to_have_text(PREPARING)
    await expect(download_button(page)).to_be_disabled()
    await expect(include(page)).to_be_disabled()
    async with page.expect_download():
        release.set()
    await expect(download_button(page)).to_be_enabled()


async def test_a_refused_share_shows_its_cause_and_downloads_nothing(site, page):
    await mapped(site)
    (site.folder / "a.md").unlink()
    seen = sent(page)
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await download_button(page).click()
    await expect(shown.get_by_role("alert")).to_contain_text("cannot be copied")
    await expect(shown.get_by_role("status")).to_have_text("")
    assert seen == []
    await include(page).uncheck()
    await expect(shown.get_by_role("alert")).to_have_count(0)
    async with page.expect_download():
        await download_button(page).click()


async def test_a_busy_course_says_so_until_its_job_ends(site, page):
    await mapped(site)
    busy = {"now": True}

    async def info(route):
        if busy["now"]:
            await route.fulfill(status=409, json={"detail": "demo is being indexed"})
        else:
            await route.continue_()

    await page.route(INFO, info)
    async with page.expect_response("**/api/events"):
        await page.goto(f"{site.url}/s/demo")
    await share(page).click()
    await expect(dialog(page).get_by_role("alert")).to_have_text("demo is being indexed")
    await expect(download_button(page)).to_have_count(0)
    busy["now"] = False
    await reindex(site)
    await expect(download_button(page)).to_be_visible()
    await expect(dialog(page).get_by_role("alert")).to_have_count(0)


@pytest.mark.parametrize("leave", ["close", "course", "back"])
async def test_closing_share_while_it_prepares_downloads_nothing(site, page, leave):
    await mapped(site)
    await mapped(site, "other")
    release = await held_prepare(page)
    seen = sent(page)
    if leave == "back":
        await page.goto(f"{site.url}/settings")
        await go(page, "/s/demo")
    else:
        await page.goto(f"{site.url}/s/demo")
    await open_share(page)
    async with page.expect_request(PREPARE):
        await download_button(page).click()
    if leave == "close":
        await page.keyboard.press("Escape")
    elif leave == "course":
        await go(page, "/s/other")
    else:
        await page.go_back()
        await page.wait_for_url("**/settings")
    await expect(dialog(page)).to_have_count(0)
    async with page.expect_response(PREPARE):
        release.set()
    await page.wait_for_timeout(500)
    assert seen == []
    await expect(page.get_by_text(UNREACHABLE)).to_have_count(0)
    if leave == "close":
        await open_share(page)
        await expect(dialog(page).get_by_role("status")).to_have_text("")


async def test_share_works_by_keyboard_on_a_phone(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic)
    await page.set_viewport_size({"width": 375, "height": 600})
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("link", name="Test the whole course")).to_be_visible()
    await no_wider_than_the_window(page)
    await share(page).focus()
    await page.keyboard.press("Enter")
    await expect(download_button(page)).to_be_visible()
    await include(page).focus()
    await page.keyboard.press("Space")
    await expect(include(page)).not_to_be_checked()
    await no_wider_than_the_window(page)
    close = dialog(page).get_by_role("button", name="Close")
    for control in (close, include(page), download_button(page)):
        await control.scroll_into_view_if_needed()
        await expect(control).to_be_in_viewport(ratio=1)
    await download_button(page).focus()
    async with page.expect_download():
        await page.keyboard.press("Enter")
    await page.keyboard.press("Escape")
    await expect(dialog(page)).to_have_count(0)
    await expect(share(page)).to_be_focused()


async def test_a_long_title_fits_a_phone(site, page):
    topic = await mapped(site)
    await ask(site, LEDGER, topic)

    async def titled(route):
        reply = await route.fetch()
        long = "Operating systems and the design of concurrent programs, second year"
        await route.fulfill(response=reply, json=await reply.json() | {"title": long})

    await page.route("**/api/subjects/demo/outline", titled)
    await page.set_viewport_size({"width": 375, "height": 600})
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("heading", level=1)).to_contain_text("second year")
    await expect(page.get_by_role("link", name="Test the whole course")).to_be_visible()
    await no_wider_than_the_window(page)
    shown = await open_share(page)
    await no_wider_than_the_window(page)
    close = shown.get_by_role("button", name="Close")
    assert (await close.bounding_box())["height"] < 30, "Close broke mid-word"


async def test_markup_in_a_title_and_a_cause_shows_as_text(site, page):
    await mapped(site)

    async def titled(route):
        reply = await route.fetch()
        await route.fulfill(response=reply, json=await reply.json() | {"title": MARKUP})

    await page.route("**/api/subjects/demo/outline", titled)
    await page.route(PREPARE, lambda r: r.fulfill(status=409, json={"detail": MARKUP}))
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("heading", level=1)).to_have_text(MARKUP)
    shown = await open_share(page)
    await expect(shown.get_by_role("heading", name=re.compile("^Share"))).to_have_text(
        f"Share {MARKUP}"
    )
    await download_button(page).click()
    await expect(shown.get_by_role("alert")).to_have_text(MARKUP)
    assert await page.evaluate("window.hacked") is None


async def test_a_course_that_cannot_be_opened_has_no_share(site, page):
    await mapped(site)
    await page.goto(f"{site.url}/s/nowhere")
    await expect(page.get_by_text("There is no course named nowhere")).to_be_visible()
    await expect(share(page)).to_have_count(0)
    (site.folder.parent / "home/subjects/demo/sources.toml").write_text("not [ toml")
    cause = (await site.client.get("/api/subjects")).json()["broken"][0]["error"]
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text(cause)).to_be_visible()
    await expect(share(page)).to_have_count(0)
