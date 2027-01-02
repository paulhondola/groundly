"""Sharing a course from its page, in Chromium against the committed build."""

import asyncio
import io
import json
import re
import sqlite3
import zipfile
from urllib.parse import urlsplit

import pytest
from groundly_server.modules.sharing.adapters import ZipBundles
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    MARKUP,
    UNREACHABLE,
    ask,
    draft,
    held,
    index,
    map_course,
    no_sideways_scrolling,
    reindex,
    take,
)
from tests.browser.test_runs import go
from tests.conftest import wait_job
from tests.integration.test_import_http import _held_build
from tests.server.bundles import sound_bundle

NOTE = f"# A\n\n{LEDGER}\n"
PREPARE = "**/api/subjects/demo/export"
INFO = "**/api/subjects/demo/export/info"
PREPARING = "Preparing the bundle. A large course can take a while."
STARTED = "The import of apd was started. The sidebar shows how it goes."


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
    await expect(shown.get_by_text("Passages your map or questions quote")).to_have_count(0)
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


MARKED = {
    1: "1 citation is marked as changed: this index doesn't hold its text. After an import, "
    "a question that rests only on it isn't drawn until an index holds the text again.",
    3: "3 citations are marked as changed: this index doesn't hold their text. After an import, "
    "a question that rests only on such citations isn't drawn until an index holds the text again.",
}
UNREAD = {
    1: "1 citation comes from a file this index could not read. That file isn't in the bundle, "
    "so after an import the citation reads as removed.",
    2: "2 citations come from files this index could not read. Those files aren't in the bundle, "
    "so after an import the citations read as removed.",
}
DOWNLOADING = "Your browser is downloading demo.groundly."


async def counts(page: Page, marked: int, unread: int) -> None:
    """Core's reply, with these two counts put into it; the prepared bundle is real."""

    async def reply(route):
        found = await route.fetch()
        json_ = await found.json() | {"marked": marked, "unread": unread}
        await route.fulfill(response=found, json=json_)

    await page.route(PREPARE, reply)


async def downloaded(page: Page) -> None:
    async with page.expect_download():
        await download_button(page).click()


@pytest.mark.parametrize(("marked", "unread"), [(0, 0), (1, 0), (0, 1), (3, 2)])
async def test_share_says_what_an_import_will_not_keep(site, page, marked, unread):
    await mapped(site)
    await counts(page, marked, unread)
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await downloaded(page)
    said = [DOWNLOADING, MARKED.get(marked), UNREAD.get(unread)]
    await expect(shown.get_by_role("status")).to_have_text(" ".join(filter(None, said)))


async def test_closing_share_forgets_both_counts(site, page):
    await mapped(site)
    await counts(page, 3, 2)
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await downloaded(page)
    await expect(shown.get_by_role("status")).to_contain_text(UNREAD[2])
    await page.keyboard.press("Escape")
    await expect(dialog(page)).to_have_count(0)
    shown = await open_share(page)
    await expect(shown.get_by_role("status")).to_have_text("")
    await counts(page, 0, 0)
    await downloaded(page)
    await expect(shown.get_by_role("status")).to_have_text(DOWNLOADING)


@pytest.mark.parametrize("width", [320, 375])
async def test_both_counts_fit_a_phone(site, page, width):
    await mapped(site)
    await counts(page, 3, 2)

    async def failed(route):  # a course with unread citations has files that failed
        reply = await route.fetch()
        await route.fulfill(response=reply, json=await reply.json() | {"failed": 2})

    await page.route(INFO, failed)
    await page.set_viewport_size({"width": width, "height": 640})
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await downloaded(page)
    for sentence in (MARKED[3], UNREAD[2]):  # brought into view by the dialog itself
        await expect(shown.get_by_text(sentence)).to_be_in_viewport(ratio=0.99)
    await no_sideways_scrolling(page)


async def test_share_counts_a_file_that_failed(site, page):
    await index(site, "demo", **{"a.md": NOTE, "b.md": "# B\n\nUnrelated words about owls.\n"})
    await map_course(site, "demo", draft(LEDGER))
    with sqlite3.connect(site.folder.parent / "home/subjects/demo/subject.db") as db:
        cited = db.execute("SELECT relative_path FROM evidence").fetchall()
        assert cited == [("a.md",)]
        changed = db.execute(
            "UPDATE index_outcomes SET status = 'failed', error = 'broken' WHERE material_id = "
            "(SELECT id FROM materials WHERE relative_path = 'a.md')"
        )
        assert changed.rowcount == 1
    db.close()
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await downloaded(page)
    await expect(shown.get_by_role("status")).to_have_text(f"{DOWNLOADING} {UNREAD[1]}")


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
            "2 files are waiting to be indexed and 1 failed. They are not in the bundle. "
            "Passages your map or questions quote from them are."
        )
    ).to_be_visible()


async def test_share_says_it_is_preparing(site, page):
    await mapped(site)
    release = await held(page, PREPARE)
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


@pytest.mark.parametrize(("width", "height", "repeat"), [(375, 667, 1), (1280, 640, 2)])
async def test_a_long_share_refusal_is_scrolled_into_view(site, page, width, height, repeat):
    about = "-parallel-algorithms-and-synchronisation" * repeat
    names = [f"lecture-{i:02d}{about}-notes.md" for i in range(12)]
    await index(site, "demo", **{n: f"# A{i}\n\n{LEDGER} {i}\n" for i, n in enumerate(names)})
    await map_course(site, "demo", draft(LEDGER))
    for n in names:
        (site.folder / n).unlink()
    await page.set_viewport_size({"width": width, "height": height})
    await page.goto(f"{site.url}/s/demo")
    shown = await open_share(page)
    await download_button(page).click()
    # Scrolled to a fraction of a pixel, the last line of the cause is not clipped to the eye.
    await expect(shown.get_by_role("alert")).to_be_in_viewport(ratio=0.99)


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


@pytest.mark.parametrize("refused", [False, True], ids=["downloads", "refused"])
async def test_a_failed_reread_keeps_share_on_screen(site, page, refused):
    await mapped(site)
    release = asyncio.Event()

    async def prepare(route):
        await release.wait()
        if refused:
            await route.fulfill(status=409, json={"detail": "preparation refused"})
        else:
            await route.continue_()

    async def busy(route):
        await route.fulfill(status=409, json={"detail": "demo is busy"})

    await page.route(PREPARE, prepare)
    await page.goto(f"{site.url}/s/demo")
    seen = sent(page)
    shown = await open_share(page)
    async with page.expect_request(PREPARE):
        await download_button(page).click()
    await page.route(INFO, busy)
    async with page.expect_response(INFO):
        await page.evaluate("window.dispatchEvent(new Event('visibilitychange'))")
    await page.wait_for_timeout(200)
    await expect(shown.get_by_role("status")).to_have_text(PREPARING)
    await expect(download_button(page)).to_be_visible()
    if refused:
        release.set()
        await expect(shown.get_by_role("alert")).to_have_text("preparation refused")
        await page.wait_for_timeout(200)
        assert seen == []
    else:
        async with page.expect_download():
            release.set()
        await expect(shown.get_by_role("status")).to_have_text(
            "Your browser is downloading demo.groundly."
        )


@pytest.mark.parametrize("leave", ["close", "course", "back"])
async def test_closing_share_while_it_prepares_downloads_nothing(site, page, leave):
    await mapped(site)
    await mapped(site, "other")
    release = await held(page, PREPARE)
    seen = sent(page)
    if leave == "back":
        await page.goto(f"{site.url}/settings")
        # Before the page has started, `go` would load a new document, and Back another.
        await expect(page.get_by_role("navigation", name="Courses")).to_be_visible()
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
    await no_sideways_scrolling(page)
    await share(page).focus()
    await page.keyboard.press("Enter")
    await expect(download_button(page)).to_be_visible()
    await include(page).focus()
    await page.keyboard.press("Space")
    await expect(include(page)).not_to_be_checked()
    await no_sideways_scrolling(page)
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
    await no_sideways_scrolling(page)
    shown = await open_share(page)
    await no_sideways_scrolling(page)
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


def course_form(page: Page, scope=None):
    return (scope or page).get_by_role("textbox", name="Path of the bundle")


def button(scope, name: str):
    return scope.get_by_role("button", name=name, exact=True)


def name_field(scope):
    return scope.get_by_role("textbox", name="Name on this computer")


async def open_add(site, page: Page):
    """The sidebar's dialog, over a page that doesn't send the student elsewhere."""
    await page.goto(f"{site.url}/settings")
    await button(page.get_by_role("navigation", name="Courses"), "Add a course").click()
    return page.get_by_role("dialog", name="Add a course")


async def look(scope, path) -> None:
    await course_form(None, scope).fill(str(path))
    await button(scope, "Show what it holds").click()


async def jobs(site) -> list[dict]:
    return (await site.client.get("/api/jobs")).json()["jobs"]


def imports(page: Page) -> list[dict]:
    """The bodies the page sent to start an import."""
    seen: list[dict] = []

    def keep(request):
        if urlsplit(request.url).path == "/api/import":
            seen.append(request.post_data_json)

    page.on("request", keep)
    return seen


async def imported(site, bundle, name: str | None = None) -> None:
    r = await site.client.post("/api/import", json={"path": str(bundle), "name": name})
    assert r.status_code == 202, r.text
    assert (await wait_job(site.client, r.json()["id"]))["state"] == "succeeded"


def manifest(site, name: str):
    return site.folder.parent / "home/subjects" / name / "manifest.json"


def created(site, name: str) -> str:
    return json.loads(manifest(site, name).read_text())["created_at"]


async def last_job_succeeds(site, count: int) -> None:
    found = await jobs(site)
    assert len(found) == count
    newest = max(found, key=lambda j: j["id"])
    assert (await wait_job(site.client, newest["id"]))["state"] == "succeeded"


async def test_importing_by_path_shows_what_the_bundle_holds_first(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    dialog_ = await open_add(site, page)
    await expect(dialog_.get_by_role("heading", name="From a folder")).to_be_visible()
    await expect(dialog_.get_by_role("heading", name="Import a course")).to_be_visible()
    await expect(dialog_.get_by_text("press Option-Command-C")).to_be_visible()
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if "/api/import" in r.url else None)
    await button(dialog_, "Show what it holds").click()
    await page.wait_for_timeout(200)
    assert asked == []
    await look(dialog_, f"  {bundle} ")
    await expect(dialog_.get_by_text("Parallel algorithms")).to_be_visible()
    await expect(dialog_.get_by_role("listitem")).to_have_text(
        ["1 file", "3 passages", "2 topics", "1 question"]
    )
    await expect(dialog_.get_by_text("The course files are in it.")).to_be_visible()
    await expect(
        dialog_.get_by_text(re.compile("Written 1 Dec, .* by Groundly 2.0.0"))
    ).to_be_visible()
    await expect(name_field(dialog_)).to_have_value("apd")
    assert await jobs(site) == []
    await button(dialog_, "Import").click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await last_job_succeeds(site, 1)
    nav = page.get_by_role("navigation", name="Courses")
    await expect(nav.get_by_role("link", name=re.compile("apd|Parallel"))).to_be_visible()


@pytest.mark.parametrize(
    ("parts", "words"),
    [
        (("index", "map", "questions"), "Without the course files, citations open no page."),
        (("materials",), "It holds only files. After the import, read the folder again"),
    ],
)
async def test_what_a_bundle_lacks_is_said(site, page, tmp_path, parts, words):
    bundle = sound_bundle(tmp_path, parts=parts)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await expect(dialog_.get_by_text(words)).to_be_visible()


async def test_a_late_reply_leaves_a_dialog_opened_again(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    release = asyncio.Event()
    job = {"id": 1, "kind": "import", "subject": "apd", "state": "queued"}

    async def held(route):
        await release.wait()
        await route.fulfill(status=202, json=job)

    await page.route("**/api/import", held)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    async with page.expect_request("**/api/import"):
        await button(dialog_, "Import").click()
    await expect(button(dialog_, "Import")).to_be_disabled()
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await button(page.get_by_role("navigation", name="Courses"), "Add a course").click()
    await course_form(page).fill("/typed/after")
    async with page.expect_response("**/api/jobs"):
        release.set()
    await page.wait_for_timeout(300)
    await expect(dialog_).to_be_visible()
    await expect(course_form(page)).to_have_value("/typed/after")


async def test_a_taken_name_needs_another_name(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    before = created(site, "apd")
    seen = imports(page)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await expect(
        dialog_.get_by_text("apd is already here. Give another name, or replace it.")
    ).to_be_visible()
    await expect(button(dialog_, "Import")).to_be_disabled()
    await name_field(dialog_).fill("apd-2")
    await button(dialog_, "Import").click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await last_job_succeeds(site, 2)
    assert seen == [{"path": str(bundle), "name": "apd-2", "replace": False}]
    assert created(site, "apd") == before and manifest(site, "apd-2").exists()


async def test_a_name_held_by_a_course_that_cannot_be_read_needs_another_name(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    manifest(site, "apd").write_text("{")
    cause = (await site.client.post("/api/import/info", json={"path": str(bundle)})).json()
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await expect(dialog_.get_by_role("alert")).to_have_text(cause["detail"])
    await expect(name_field(dialog_)).to_have_value("")
    await name_field(dialog_).fill("apd-2")
    await button(dialog_, "Show what it holds").click()
    await expect(dialog_.get_by_text("Parallel algorithms")).to_be_visible()
    await expect(dialog_.get_by_role("alert")).to_have_count(0)
    await button(dialog_, "Import").click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await last_job_succeeds(site, 2)
    assert manifest(site, "apd-2").exists()
    assert manifest(site, "apd").read_text() == "{"


async def two_courses(site, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    (tmp_path / "bare").mkdir()
    bare = sound_bundle(tmp_path / "bare", parts=("materials", "index", "map"))
    await imported(site, bare, "other")
    return bundle


async def test_another_taken_name_is_shown_and_nothing_is_imported(site, page, tmp_path):
    bundle = await two_courses(site, tmp_path)
    seen = imports(page)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await name_field(dialog_).fill("other")
    await button(dialog_, "Import").click()
    await expect(dialog_.get_by_text("other is already here")).to_be_visible()
    replace = dialog_.get_by_role("checkbox", name="Replace other")
    await expect(replace).not_to_be_checked()
    await expect(replace).to_have_accessible_description(re.compile("0 questions,"))
    assert seen == [] and len(await jobs(site)) == 2


async def test_a_replacement_is_confirmed_after_reading_what_is_deleted(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    before = created(site, "apd")
    seen = imports(page)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    deleted = (
        "Its index, topic map, 1 question, test history and copied files on this computer "
        "are deleted. Linked folders are not touched."
    )
    await expect(dialog_.get_by_text(deleted)).to_be_visible()
    await dialog_.get_by_role("checkbox", name="Replace apd").check()
    await button(dialog_, "Import").click()
    await expect(
        dialog_.get_by_text("Delete the present apd and import? This can't be undone.")
    ).to_be_visible()
    await expect(button(dialog_, "Keep it")).to_be_focused()
    await expect(button(dialog_, "Import")).to_have_count(0)
    await button(dialog_, "Keep it").click()
    await expect(button(dialog_, "Import")).to_be_focused()
    assert seen == []
    await button(dialog_, "Import").click()
    await button(dialog_, "Delete and import").click()
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await last_job_succeeds(site, 2)
    assert seen == [{"path": str(bundle), "name": "apd", "replace": True}]
    assert created(site, "apd") != before


async def test_a_sent_replacement_cannot_be_taken_back(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.fulfill(status=409, json={"detail": "apd is being indexed"})

    await page.route("**/api/import", hold)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await dialog_.get_by_role("checkbox", name="Replace apd").check()
    await button(dialog_, "Import").click()
    async with page.expect_request("**/api/import"):
        await button(dialog_, "Delete and import").click()
    await expect(button(dialog_, "Keep it")).to_be_disabled()
    await button(dialog_, "Keep it").press("Enter")
    await expect(button(dialog_, "Delete and import")).to_be_visible()
    release.set()
    await expect(dialog_.get_by_role("alert")).to_have_text("apd is being indexed")


async def test_a_success_is_said_after_more_typing(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        job = {"id": 1, "kind": "import", "subject": "apd", "state": "queued"}
        await route.fulfill(status=202, json=job)

    await page.route("**/api/import", hold)
    await page.goto(site.url)
    main = page.get_by_role("main")
    await look(main, bundle)
    async with page.expect_request("**/api/import"):
        await button(main, "Import").click()
    await course_form(None, main).fill("/typed/after")
    release.set()
    await expect(main.get_by_role("status")).to_have_text(STARTED)
    await expect(course_form(None, main)).to_have_value("/typed/after")


async def test_a_changed_name_drops_the_tick(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    seen = imports(page)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    replace = dialog_.get_by_role("checkbox", name="Replace apd")
    await replace.check()
    await button(dialog_, "Import").click()
    await name_field(dialog_).fill("apd-2")
    await expect(button(dialog_, "Delete and import")).to_have_count(0)
    await name_field(dialog_).fill("apd")
    await expect(replace).not_to_be_checked()
    await expect(button(dialog_, "Import")).to_be_disabled()
    assert seen == []
    await course_form(None, dialog_).fill(f"{bundle}x")
    await expect(name_field(dialog_)).to_have_count(0)
    await expect(replace).to_have_count(0)


async def test_a_refused_import_asks_again_and_keeps_what_was_typed(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await expect(name_field(dialog_)).to_have_value("apd")
    await imported(site, bundle)
    await button(dialog_, "Import").click()
    await expect(dialog_.get_by_role("alert")).to_contain_text("apd")
    await expect(dialog_.get_by_text("apd is already here")).to_be_visible()
    await expect(course_form(None, dialog_)).to_have_value(str(bundle))
    await expect(name_field(dialog_)).to_have_value("apd")


async def test_a_refused_import_shows_its_cause_after_more_typing(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    release = asyncio.Event()

    async def refuse(route):
        await release.wait()
        await route.fulfill(status=409, json={"detail": "apd is being indexed"})

    await page.route("**/api/import", refuse)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    async with page.expect_request("**/api/import"):
        await button(dialog_, "Import").click()
    await name_field(dialog_).fill("apd-2")
    release.set()
    await expect(dialog_.get_by_role("alert")).to_have_text("apd is being indexed")
    await expect(name_field(dialog_)).to_have_value("apd-2")


@pytest.mark.parametrize("wrong", ["missing", "relative", "text"])
async def test_a_bad_path_or_bundle_says_why(site, page, tmp_path, wrong):
    (tmp_path / "notes.groundly").write_text("not a zip")
    path = {
        "missing": str(tmp_path / "none.groundly"),
        "relative": "notes.groundly",
        "text": str(tmp_path / "notes.groundly"),
    }[wrong]
    refused = await site.client.post("/api/import/info", json={"path": path})
    assert refused.status_code >= 400, refused.text
    dialog_ = await open_add(site, page)
    await look(dialog_, path)
    await expect(dialog_.get_by_role("alert")).to_have_text(refused.json()["detail"])
    await expect(course_form(None, dialog_)).to_have_value(path)
    await expect(button(dialog_, "Import")).to_have_count(0)
    assert await jobs(site) == []


async def test_nothing_says_a_failed_import_still_waits(site, page, tmp_path, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ZipBundles, "extract", full)
    await page.goto(site.url)
    main = page.get_by_role("main")
    await look(main, sound_bundle(tmp_path))
    await button(main, "Import").click()
    nav = page.get_by_role("navigation", name="Courses")
    await expect(nav.get_by_text("Import failed")).to_be_visible()
    await expect(main.get_by_role("status")).to_have_text(STARTED)
    await expect(page.get_by_text("waiting")).to_have_count(0)


@pytest.mark.parametrize("width", [375, 800, 1280])
async def test_a_refused_replacement_keeps_the_dialog_and_path(site, page, tmp_path, width):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": "apd is being indexed"})

    await page.route("**/api/import", refuse)
    seen = imports(page)
    await page.set_viewport_size({"width": width, "height": 700})
    if width < 768:
        await page.goto(site.url)
        await button(page, "Add a course").click()
        shown = page.get_by_role("dialog", name="Add a course")
    elif width < 1100:
        await page.goto(f"{site.url}/settings")
        await button(page, "Open the sidebar").click()
        await button(page, "Add a course").click()
        shown = page.get_by_role("dialog", name="Add a course")
    else:
        shown = await open_add(site, page)
    await look(shown, bundle)
    replace = shown.get_by_role("checkbox", name="Replace apd")
    await replace.check()
    await button(shown, "Import").press("Enter")

    # The bundle is asked about again: the focus stays in the form while that runs.
    release = await held(page, "**/api/import/info")
    async with page.expect_request("**/api/import/info"):
        await button(shown, "Delete and import").press("Enter")
    await expect(button(shown, "Import")).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(shown).to_be_visible()
    release.set()

    await expect(shown.get_by_role("alert")).to_have_text("apd is being indexed")
    await expect(replace).to_be_focused()
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(200)
    await expect(shown).to_be_visible()
    await expect(course_form(None, shown)).to_have_value(str(bundle))
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("width", "height", "refusal"),
    [
        (1280, 640, "import"),
        (1280, 640, "replace"),
        (1280, 640, "name"),
        (1280, 640, "look"),
        (375, 667, "import"),
    ],
)
async def test_a_refusals_cause_is_scrolled_into_view(site, page, tmp_path, width, height, refusal):
    bundle = sound_bundle(tmp_path)
    if refusal == "replace":
        await imported(site, bundle)
    await page.set_viewport_size({"width": width, "height": height})
    if width < 768:
        await page.goto(site.url)
        shown = page.get_by_role("main").or_(page.get_by_role("navigation", name="Courses"))
    else:
        shown = await open_add(site, page)
    await look(shown, bundle)
    press = button(shown, "Import")
    if refusal == "replace":
        await shown.get_by_role("checkbox", name="Replace apd").check()
        await press.click()
        press = button(shown, "Delete and import")
    elif refusal == "name":
        await name_field(shown).fill("apd-2")
    elif refusal == "look":
        press = button(shown, "Show what it holds")
    await press.scroll_into_view_if_needed()
    bundle.unlink()
    await press.click()
    alert = shown.get_by_role("alert")
    await expect(alert).to_be_in_viewport(ratio=1)
    if refusal == "import":
        # The same cause again, from where the button only just shows.
        await expect(button(shown, "Import")).to_be_enabled()
        await button(shown, "Import").evaluate("e => e.scrollIntoView({block: 'end'})")
        await expect(alert).not_to_be_in_viewport(ratio=1)
        await button(shown, "Import").click()
        await expect(alert).to_be_in_viewport(ratio=1)


async def test_a_cause_taller_than_the_dialog_shows_its_start(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": "refused " * 900})

    await page.route("**/api/import", refuse)
    await page.set_viewport_size({"width": 1280, "height": 720})
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await button(dialog_, "Import").click()
    await expect(button(dialog_, "Import")).to_be_enabled()
    await expect(dialog_.get_by_role("alert")).to_be_in_viewport()
    top = (await dialog_.get_by_role("alert").bounding_box())["y"]
    edge = await dialog_.bounding_box()
    assert edge["y"] - 1 <= top < edge["y"] + 40


async def test_import_stands_wherever_a_course_can_be_added(site, page, tmp_path, monkeypatch):
    bundle = sound_bundle(tmp_path)
    async with _held_build(monkeypatch) as (_, release):
        await page.goto(site.url)
        main = page.get_by_role("main")
        await look(main, bundle)
        await button(main, "Import").click()
        await expect(main.get_by_role("status")).to_have_text(STARTED)
        await expect(course_form(None, main)).to_have_value("")
        release.set()
        await last_job_succeeds(site, 1)
    await button(page.get_by_role("navigation", name="Courses"), "Add a course").click()
    shown = page.get_by_role("dialog", name="Add a course")
    await expect(course_form(None, shown)).to_be_visible()


async def test_import_stands_in_the_phones_empty_list(site, page, tmp_path, monkeypatch):
    bundle = sound_bundle(tmp_path)
    await page.set_viewport_size({"width": 375, "height": 800})
    async with _held_build(monkeypatch) as (_, release):
        await page.goto(site.url)
        await look(page, bundle)
        async with page.expect_response("**/api/import"):
            await button(page, "Import").click()
        assert [(j["kind"], j["subject"]) for j in await jobs(site)] == [("import", "apd")]
        await no_sideways_scrolling(page)
        release.set()
        await last_job_succeeds(site, 1)


async def test_a_long_path_in_a_refusal_fits_the_phones_empty_list(site, page):
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(site.url)
    path = "/Users/ana/Documents/University/Semester5/ParallelAlgorithms.groundly"
    await page.get_by_label("Path of the bundle").fill(path)
    await button(page, "Show what it holds").click()
    await expect(page.get_by_role("alert")).to_contain_text(path)
    await no_sideways_scrolling(page)


async def test_import_works_by_keyboard_on_a_phone(site, page, tmp_path):
    bundle = sound_bundle(tmp_path)
    await imported(site, bundle)
    before = created(site, "apd")
    await page.set_viewport_size({"width": 375, "height": 600})
    await page.goto(site.url)
    opener = button(page, "Add a course")
    await opener.focus()
    await page.keyboard.press("Enter")
    shown = page.get_by_role("dialog", name="Add a course")

    async def reach(control) -> None:
        for _ in range(12):
            if await control.evaluate("e => e === document.activeElement"):
                break
            await page.keyboard.press("Tab")
        await expect(control).to_be_focused()
        await expect(control).to_be_in_viewport(ratio=1)
        await no_sideways_scrolling(page)

    await reach(course_form(None, shown))
    await page.keyboard.type(str(bundle))
    await reach(button(shown, "Show what it holds"))
    await page.keyboard.press("Space")
    await expect(shown.get_by_text("apd is already here")).to_be_visible()
    await reach(shown.get_by_role("checkbox", name="Replace apd"))
    await page.keyboard.press("Space")
    await reach(button(shown, "Import"))
    await page.keyboard.press("Enter")
    await expect(button(shown, "Keep it")).to_be_focused()
    await page.keyboard.press("Shift+Tab")
    await expect(button(shown, "Delete and import")).to_be_focused()
    async with page.expect_response("**/api/import"):
        await page.keyboard.press("Enter")
    await expect(shown).to_have_count(0)
    await last_job_succeeds(site, 2)
    assert created(site, "apd") != before
    await expect(opener).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(shown).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(shown).to_have_count(0)


async def test_markup_in_a_bundle_shows_as_text(site, page, tmp_path):
    bundle = sound_bundle(tmp_path, title=MARKUP)
    dialog_ = await open_add(site, page)
    await look(dialog_, bundle)
    await expect(dialog_.get_by_text(MARKUP)).to_be_visible()

    async def named(route):
        reply = await route.fetch()
        found = await reply.json() | {"target": MARKUP, "subject": MARKUP, "exists": True}
        await route.fulfill(response=reply, json=found)

    await page.route("**/api/import/info", named)
    await button(dialog_, "Show what it holds").click()
    await expect(dialog_.get_by_text(f"{MARKUP} is already here")).to_be_visible()
    await page.route("**/api/import/info", lambda r: r.fulfill(status=409, json={"detail": MARKUP}))
    await button(dialog_, "Show what it holds").click()
    await expect(dialog_.get_by_role("alert")).to_have_text(MARKUP)
    assert await page.evaluate("window.hacked") is None
