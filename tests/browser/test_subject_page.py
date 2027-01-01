"""The subject page as a student sees it, in a browser against the committed build. Pages are
reached by URL, so a reload shows what survives one."""

import os
import re
import shutil

import pytest
from groundly_server.modules.grounding import TopicDraft
from playwright.async_api import expect

from tests.browser.course import (
    BEACON,
    LEDGER,
    MARKUP,
    PDFS,
    UNREACHABLE,
    ask,
    draft,
    index,
    map_course,
    open_tab,
    open_topic,
    reindex,
    tab_of,
    tree,
)
from tests.browser.test_status_group import lose


@pytest.mark.critical
async def test_the_files_are_on_material_with_their_number(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    await page.goto(f"{site.url}/s/demo")
    await expect(tab_of(page, "Map")).to_have_attribute("aria-current", "page")
    await expect(page.get_by_text("a.md")).to_have_count(0)
    main = await open_tab(page, "Material")
    files = main.get_by_role("region", name="Files", exact=True)
    await expect(files.get_by_role("heading")).to_have_text("Files · 2 materials")
    await expect(files).to_contain_text("a.md")
    await expect(files).to_contain_text("b.md")


@pytest.mark.critical
async def test_the_chosen_browser_runs_the_page(site, page):
    await page.goto(site.url)
    agent = await page.evaluate("navigator.userAgent")
    match os.environ.get("GROUNDLY_TEST_BROWSER", "chromium"):
        case "firefox":
            assert "Firefox/" in agent
        case "webkit":
            assert "AppleWebKit/" in agent and "Chrome" not in agent
        case _:
            assert "Chrome" in agent


@pytest.mark.critical
async def test_a_cited_page_opens_its_file(site, page):
    await index(site, **{"slides.pdf": PDFS / "01-processes.pdf"})
    found = await site.client.get("/api/subjects/demo/search", params={"q": "circular wait"})
    words = found.json()["hits"][0]["text"]
    await map_course(site, "demo", draft(words))
    await page.goto(f"{site.url}/s/demo")
    panel = await open_topic(page, " ".join(words.split()[:3]))
    passage = panel.get_by_role("listitem").first
    await expect(passage).to_contain_text(" ".join(words.split()[:8]))

    def the_file(response):
        return response.url.split("#")[0] == f"{site.url}/s/demo/materials/corpus/slides.pdf"

    # The link opens a new tab, so the context hears its request and the page doesn't.
    async with page.context.expect_event("response", the_file) as answered:
        await passage.get_by_role("link").click()
    response = await answered.value
    assert response.status == 200
    assert response.headers["content-type"].startswith("application/pdf")


async def test_a_passage_links_only_where_the_file_is_reachable(site, page):
    folder = await index(site, **{"slides.pdf": PDFS / "01-processes.pdf", "notes.md": LEDGER})
    found = await site.client.get("/api/subjects/demo/search", params={"q": "circular wait"})
    pdf_words = found.json()["hits"][0]["text"]
    await map_course(site, "demo", draft(pdf_words), draft(LEDGER))
    slides, notes = " ".join(pdf_words.split()[:3]), " ".join(LEDGER.split()[:3])
    shown = {"changed": "from an earlier version of this file", "removed": "this file was removed"}

    async def passages(title):
        await page.goto(f"{site.url}/s/demo")
        items = (await open_topic(page, title)).get_by_role("listitem")
        await expect(items.first).to_be_visible()
        return await items.all()

    async def says(item, *messages):
        for text in ("unavailable", *shown.values()):
            if text in messages:
                await expect(item).to_contain_text(text)
            else:
                await expect(item).not_to_contain_text(text)

    items = await passages(slides)
    for item in items:
        await says(item)
        await expect(item.get_by_role("link")).to_have_attribute(
            "href", re.compile(r"/materials/corpus/slides\.pdf#page=\d+$")
        )
    items = await passages(notes)
    for item in items:
        await says(item)
        await expect(item.get_by_role("link")).to_have_count(0)

    unplugged = folder.rename(folder.with_name("away"))
    await reindex(site)
    for title in (slides, notes):
        items = await passages(title)
        for item in items:
            await says(item, "unavailable")
            await expect(item.get_by_role("link")).to_have_count(0)

    unplugged.rename(folder)
    shutil.copy(PDFS / "02-memory.pdf", folder / "slides.pdf")  # the old text is gone
    (folder / "notes.md").unlink()
    await reindex(site)
    items = await passages(slides)
    for item in items:
        await says(item, shown["changed"])
        await expect(item.get_by_role("link")).to_have_count(0)
    items = await passages(notes)
    for item in items:
        await says(item, shown["removed"])

    folder.rename(unplugged)
    await reindex(site)
    items = await passages(slides)
    for item in items:
        await says(item, "unavailable", shown["changed"])
        await expect(item.get_by_role("link")).to_have_count(0)


@pytest.mark.parametrize("tab", ["Map", "Material"])
async def test_a_stopped_core_leaves_one_alert(site, page, tab):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=draft(LEDGER).title)).to_be_visible()
    await open_tab(page, tab)
    # Core must not stop under a request the page still has in flight.
    await page.wait_for_load_state("networkidle")
    await expect(page.get_by_role("alert")).to_have_count(0)

    part = {"Map": "tree", "Material": "outline"}[tab]
    await lose(site, page, f"/api/subjects/demo/{part}")

    # The page says once that Groundly isn't running, and the open tab adds nothing.
    stopped = page.get_by_role("alert").filter(has_text="Groundly isn't running.")
    await expect(stopped).to_have_count(1)
    await expect(stopped.get_by_role("textbox")).to_have_value("groundly start")
    await expect(page.get_by_role("alert").filter(has_text=UNREACHABLE)).to_have_count(0)
    await expect(page.get_by_role("alert")).to_have_count(1)


async def test_course_text_is_shown_as_text(site, page):
    words = "zebrafish quorum"
    await index(
        site,
        **{"a.md": f"# Notes\n\n```\n{words} {MARKUP}\n```\n"},
    )
    await map_course(site, "demo", TopicDraft(f"{words} {MARKUP}", f"{words} {MARKUP} quorum"))
    await page.goto(f"{site.url}/s/demo")
    panel = await open_topic(page, words)

    await expect(page.get_by_role("button", name=words)).to_contain_text(MARKUP)
    await expect(panel).to_contain_text(f"{MARKUP} quorum")
    await expect(panel.get_by_role("listitem")).to_contain_text(MARKUP)
    await expect(page.locator('img[src="x"]')).to_have_count(0)
    assert await page.evaluate("window.hacked") is None


async def test_a_topic_opens_a_dialog_on_a_phone(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await page.set_viewport_size({"width": 375, "height": 812})
    await page.goto(f"{site.url}/s/demo")
    topic = page.get_by_role("button", name=" ".join(LEDGER.split()[:3]))

    async def fits():
        return await page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )

    assert await fits()
    await topic.click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    assert await fits()
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("dialog")).to_be_hidden()
    await expect(topic).to_be_focused()
    assert await fits()


async def test_a_topic_without_questions_shows_no_count(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await page.goto(f"{site.url}/s/demo")
    topic = page.get_by_role("button", name=" ".join(LEDGER.split()[:3]))
    await expect(topic).to_be_visible()
    await expect(topic).not_to_contain_text("question")
    await expect(await open_topic(page, " ".join(LEDGER.split()[:3]))).to_contain_text(
        "No questions yet"
    )


async def test_a_question_is_counted_on_its_topic_and_its_big_topic(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    sub = draft(LEDGER)
    await map_course(site, "demo", TopicDraft("lantern", LEDGER, subtopics=(sub,)), draft(BEACON))
    (overview, other) = await tree(site)
    await ask(site, LEDGER, overview["subtopics"][0]["id"])
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name="lantern")).to_contain_text("1 question")
    await expect(page.get_by_role("button", name=sub.title)).to_contain_text("1 question")
    await expect(page.get_by_role("button", name=other["title"])).not_to_contain_text("question")
    panel = await open_topic(page, sub.title)
    await expect(panel).to_contain_text("1 question")
    await expect(panel).not_to_contain_text("1 question,")
    await expect(panel).not_to_contain_text("No questions yet")
    assert "STEMMARK" not in await page.locator("body").inner_text()


async def test_the_panel_counts_questions_from_changed_sources(site, page):
    folder = await index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    sub = draft(LEDGER)
    await map_course(site, "demo", sub)
    (topic,) = await tree(site)
    await ask(site, LEDGER, topic["id"])
    await ask(site, BEACON, topic["id"])
    (folder / "b.md").write_text(f"# B\n\n{BEACON.replace('sundial', 'astrolabe')}\n")
    await reindex(site)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=sub.title)).to_contain_text("2 questions")
    panel = await open_topic(page, sub.title)
    await expect(panel).to_contain_text("2 questions, 1 from changed sources, left out of tests")
    assert "STEMMARK" not in await page.locator("body").inner_text()
