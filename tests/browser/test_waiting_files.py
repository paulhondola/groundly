"""The course page says which files are waiting to be indexed. Files wait after a run that was
stopped once its scan was recorded; the file the run was held at is still indexed, so each test
gives it a file whose name sorts first."""

import re
from pathlib import Path

import pytest
from playwright.async_api import Page, expect

from tests.browser.course import LEDGER, PDFS, index, open_tab, tab_of
from tests.browser.test_course_tabs import files, read_again, search, unread
from tests.browser.test_runs import create
from tests.integration.test_current_files import HELD, gate, stopped_run, stops

__all__ = ["gate", "stops"]

READ = 60_000
LACKING = "Their text is not in these results. Read the folder again to include them."
MISSING = (
    "2 files are waiting to be indexed. Topics found only in them will be missing. "
    "Read the folder again on Material first to include them."
)
MISSING_ONE = (
    "1 file is waiting to be indexed. Topics found only in it will be missing. "
    "Read the folder again on Material first to include it."
)


def write(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_text(f"# {name}\n\n{LEDGER}\n")


async def left_waiting(site, gate, stops, *names: str) -> Path:
    """An indexed course, then `names` added and the run stopped after its scan."""
    folder = await index(site, **{"old.md": f"# Old\n\n{LEDGER}\n"})
    write(folder, "00-first.md", *names)
    await stopped_run(site.client, gate, stops)
    (course,) = (await site.client.get("/api/subjects")).json()["subjects"]
    assert course["waiting"] == len(names), course
    return folder


def notes(page: Page):
    return page.locator("main").get_by_text(re.compile("waiting"))


async def test_the_results_say_which_files_they_lack(site, page, gate, stops):
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    await left_waiting(site, gate, stops, "b.md", "c.md")
    await page.goto(f"{site.url}/s/demo?tab=material")
    await search(page, HELD)
    sentence = f"2 files are waiting to be indexed and 1 failed. {LACKING}"
    note = page.get_by_text(sentence, exact=True)
    hits = page.get_by_role("listitem").filter(has_text="groundly://")
    await expect(hits.first).to_be_visible()
    await expect(note).to_be_visible()
    assert await note.get_attribute("role") is None
    above = await note.bounding_box()
    below = await hits.first.bounding_box()
    assert above["y"] < below["y"]

    counts = {"waiting": 2, "failed": 1}

    async def emptied(route):
        reply = await route.fetch()
        await route.fulfill(response=reply, json=await reply.json() | {"hits": []} | counts)

    await page.route("**/api/subjects/demo/search*", emptied)
    for words, waiting, failed, start in (
        ("one", 2, 1, "2 files are waiting to be indexed and 1 failed. "),
        ("two", 1, 0, "1 file is waiting to be indexed. "),
        ("three", 0, 1, "1 file failed to be indexed. "),
        ("four", 0, 2, "2 files failed to be indexed. "),
        ("five", 0, 0, None),
    ):
        counts.update(waiting=waiting, failed=failed)
        await search(page, words)
        await expect(page.get_by_text("No hits.")).to_be_visible()
        if start:
            await expect(page.get_by_text(start + LACKING, exact=True)).to_be_visible()
        else:
            await expect(page.get_by_text(LACKING)).to_have_count(0)


async def test_material_counts_and_marks_waiting_files(site, page, gate, stops):
    await left_waiting(site, gate, stops, "b.md", "c.md")
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(files(page).get_by_text("2 waiting to be indexed", exact=True)).to_be_visible()
    tree = files(page).get_by_role("listitem")
    for name, status in (("b.md", "waiting"), ("c.md", "waiting"), ("old.md", "indexed")):
        await expect(tree.filter(has_text=name).last).to_contain_text(status)


@pytest.mark.parametrize(
    ("names", "sentence"), [(("b.md", "c.md"), MISSING), (("b.md",), MISSING_ONE)]
)
async def test_the_map_tab_says_what_a_first_map_would_miss(
    run_site, page, gate, stops, names, sentence
):
    rc = run_site
    folder = await rc.course()
    write(folder, "00-first.md", *names)
    await stopped_run(rc.client, gate, stops)
    rc.script({"sleep": 60})
    await page.goto(f"{rc.url}/s/demo")
    note = page.get_by_text(sentence, exact=True)
    await expect(note).to_be_visible()
    assert await note.get_attribute("role") is None
    await expect(note.get_by_role("link", name="Material")).to_have_attribute(
        "href", "?tab=material"
    )
    await create(page).click()
    stop = page.locator("main").get_by_role("button", name="Stop")
    await expect(stop).to_be_visible(timeout=READ)
    await expect(note).to_have_count(0)  # the button it warns about is gone
    await stop.click()
    await expect(create(page)).to_be_visible(timeout=READ)
    await expect(note).to_be_visible()
    await note.get_by_role("link", name="Material").click()
    await expect(tab_of(page, "Material")).to_have_attribute("aria-current", "page")


async def test_the_notes_go_after_a_complete_run(site, page, gate, stops):
    await left_waiting(site, gate, stops, "b.md", "c.md")
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text(MISSING, exact=True)).to_be_visible()
    await open_tab(page, "Material")
    await search(page, HELD)
    await expect(page.get_by_text(f"2 files are waiting to be indexed. {LACKING}")).to_be_visible()
    await expect(files(page).get_by_text("waiting", exact=True)).to_have_count(2)

    await read_again(page).click()
    await expect(notes(page)).to_have_count(0, timeout=READ)
    await expect(page.get_by_text(LACKING)).to_have_count(0)
    await open_tab(page, "Map")
    await expect(page.locator("main").get_by_text("Loading")).to_have_count(0)
    await expect(notes(page)).to_have_count(0)


async def test_a_replaced_file_reads_as_waiting_and_not_as_failed(site, page, gate, stops):
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    folder = await index(site, **{"old.md": f"# Old\n\n{LEDGER}\n"})
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(unread(page)).to_contain_text("broken.pdf")

    (folder / "broken.pdf").write_bytes((PDFS / "01-processes.pdf").read_bytes())
    write(folder, "00-first.md")
    await stopped_run(site.client, gate, stops)
    await page.reload()
    row = files(page).get_by_role("listitem").filter(has_text="broken.pdf").last
    await expect(row).to_contain_text("waiting")
    await page.wait_for_load_state("networkidle")  # the failed job's items are read by now
    await expect(unread(page)).to_have_count(0)
    await expect(tab_of(page, "Material")).not_to_have_accessible_name(re.compile("read"))


async def test_the_page_never_says_stale(site, page, gate, stops):
    await left_waiting(site, gate, stops, "b.md")
    await page.goto(f"{site.url}/s/demo")
    for name in ("Map", "Practice", "Material"):
        main = await open_tab(page, name)
        if name == "Material":
            await search(page, HELD)
            await expect(page.get_by_text(LACKING)).to_be_visible()
        await page.wait_for_load_state("networkidle")
        assert "stale" not in (await main.inner_text()).lower(), name
