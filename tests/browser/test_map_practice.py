"""Mastery, tests and their repairs on the subject page, in Chromium against the committed
build. Answers are prepared through the HTTP routes the page uses."""

import asyncio
import re
import sqlite3
from dataclasses import replace

import pytest
from playwright.async_api import expect

from tests.browser.course import (
    AMBER,
    BEACON,
    CEDAR,
    JUNIPER,
    LEDGER,
    MARBLE,
    SPRUCE,
    UNREACHABLE,
    VELVET,
    all_kinds,
    ask,
    draft,
    files_of,
    index,
    map_course,
    open_topic,
    panel_of,
    reindex,
    remove_questions,
    take,
    title,
    tree,
)


def _files(*words: str) -> dict[str, str]:
    return {f"{i}.md": f"# F{i}\n\n{w}\n" for i, w in enumerate(words)}


async def _ids(site) -> dict[str, int]:
    """Topic ids by title, subtopics included."""
    found = {}
    for topic in await tree(site):
        found[topic["title"]] = topic["id"]
        found |= {sub["title"]: sub["id"] for sub in topic["subtopics"]}
    return found


async def _options(panel) -> tuple[list[str], list[str]]:
    select = panel.get_by_label("Questions")
    values = await select.locator("option").evaluate_all("o => o.map(e => e.value)")
    labels = await select.locator("option").evaluate_all("o => o.map(e => e.textContent.trim())")
    return values, labels


async def test_each_mastery_form_shows_on_the_map_and_in_the_panel(site, page):
    await index(site, **_files(LEDGER, BEACON, VELVET, MARBLE, JUNIPER, AMBER, SPRUCE, CEDAR))
    await map_course(
        site,
        "demo",
        draft(LEDGER, draft(BEACON), draft(VELVET)),
        draft(AMBER, draft(MARBLE)),
        draft(JUNIPER),
        draft(SPRUCE, draft(CEDAR)),
    )
    ids = await _ids(site)
    mastered, other = ids[title(BEACON)], ids[title(MARBLE)]
    await ask(site, BEACON, mastered, count=10)
    await ask(site, MARBLE, other, count=10)
    await ask(site, JUNIPER, ids[title(JUNIPER)], count=3)
    await ask(site, VELVET, ids[title(VELVET)])
    await ask(site, CEDAR, ids[title(CEDAR)])
    await take(site, mastered, 10, right=10)
    await take(site, other, 10, right=7)
    await take(site, ids[title(JUNIPER)], 5, right=3)

    hold = asyncio.Event()

    async def slow(route):
        await hold.wait()
        await route.continue_()

    await page.route("**/api/subjects/demo/progress", slow)
    await page.goto(f"{site.url}/s/demo")
    started = title(VELVET)
    await expect(page.get_by_role("button", name=started)).to_be_visible()
    await expect(await open_topic(page, started)).not_to_contain_text("started")
    hold.set()

    big, seven, three = title(LEDGER), title(MARBLE), title(JUNIPER)
    expected = {
        big: "1 of 2 subtopics mastered",
        title(BEACON): "mastered",
        seven: "7 of last 10 correct",
        three: "3 answered",
        title(AMBER): "0 of 1 subtopic mastered",
    }
    for name, text in expected.items():
        await expect(page.locator(f"#topic-{ids[name]}")).to_contain_text(text)
        await expect(await open_topic(page, name)).to_contain_text(text)
    button = page.locator(f"#topic-{ids[started]}")
    for word in ("started", "answered", "mastered", "correct"):
        await expect(button).not_to_contain_text(word)
    await expect(await open_topic(page, started)).to_contain_text("Not started")
    idle = title(SPRUCE)
    for word in ("subtopics", "started", "mastered"):
        await expect(page.locator(f"#topic-{ids[idle]}")).not_to_contain_text(word)
    await expect(await open_topic(page, idle)).to_contain_text("Not started")

    await page.unroute("**/api/subjects/demo/progress")
    await page.route(
        "**/api/subjects/demo/progress",
        lambda route: route.fulfill(status=500, json={"detail": "no progress today"}),
    )
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("alert")).to_have_text("no progress today")
    await expect(await open_topic(page, seven)).not_to_contain_text("7 of last 10 correct")
    await expect(page.locator(f"#topic-{ids[seven]}")).not_to_contain_text("7 of last 10 correct")
    await expect(await open_topic(page, started)).not_to_contain_text("started")


async def test_the_panel_offers_lengths_that_fit(site, page):
    await index(site, **_files(LEDGER, BEACON, VELVET))
    await map_course(site, "demo", draft(LEDGER), draft(BEACON), draft(VELVET))
    ids = await _ids(site)
    shapes = {LEDGER: (3, "5", ["5"], ["All 3"]), BEACON: (7, "10", ["5", "10"], ["5", "All 7"])}
    shapes[VELVET] = (25, "10", ["5", "10", "20"], ["5", "10", "20"])
    for words, (count, *_rest) in shapes.items():
        await ask(site, words, ids[title(words)], count=count)
    await page.goto(f"{site.url}/s/demo")

    for words, (_count, chosen, values, labels) in shapes.items():
        panel = await open_topic(page, title(words))
        assert await _options(panel) == (values, labels)
        await expect(panel.get_by_label("Questions")).to_have_value(chosen)
        start = panel.get_by_role("link", name="Start test")
        await expect(start).to_have_attribute(
            "href", f"/s/demo/test?topic={ids[title(words)]}&n={chosen}"
        )
    await panel.get_by_label("Questions").select_option("5")
    await expect(panel.get_by_role("link", name="Start test")).to_have_attribute(
        "href", f"/s/demo/test?topic={ids[title(VELVET)]}&n=5"
    )


async def test_changed_questions_are_counted_and_left_out(site, page):
    folder = await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER))
    (topic,) = await tree(site)
    await ask(site, LEDGER, topic["id"], count=10)
    await ask(site, BEACON, topic["id"], count=2)
    (folder / "1.md").write_text(f"# F1\n\n{BEACON.replace('sundial', 'astrolabe')}\n")
    await reindex(site)
    await page.goto(f"{site.url}/s/demo")

    panel = await open_topic(page, title(LEDGER))
    await expect(panel).to_contain_text("12 questions, 2 from changed sources, left out of tests")
    assert await _options(panel) == (["5", "10"], ["5", "All 10"])


async def test_a_topic_without_usable_questions_says_what_to_tell_the_agent(site, page):
    folder = await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER), draft(BEACON))
    ids = await _ids(site)
    await ask(site, BEACON, ids[title(BEACON)], count=2)
    (folder / "1.md").write_text(f"# F1\n\n{BEACON.replace('sundial', 'astrolabe')}\n")
    await reindex(site)
    await page.goto(f"{site.url}/s/demo")

    for name, text in ((title(LEDGER), "No questions yet"), (title(BEACON), "2 questions")):
        panel = await open_topic(page, name)
        await expect(panel).to_contain_text(text)
        await expect(panel).to_contain_text(f"write questions on {name}")
        await expect(panel.get_by_role("link", name="Start test")).to_have_count(0)
        await expect(panel.get_by_label("Questions")).to_have_count(0)


async def test_the_whole_course_can_be_tested(site, page):
    folder = await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER), draft(BEACON))
    ids = await _ids(site)
    whole = page.get_by_role("link", name="Test the whole course")

    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(whole).to_have_count(0)

    await ask(site, BEACON, ids[title(BEACON)])
    (folder / "1.md").write_text(f"# F1\n\n{BEACON.replace('sundial', 'astrolabe')}\n")
    await reindex(site)
    await page.reload()
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(whole).to_have_count(0)

    await ask(site, LEDGER, ids[title(LEDGER)])
    await page.reload()
    await expect(whole).to_have_attribute("href", "/s/demo/test?n=10")


async def test_past_tests_are_listed_newest_first(site, page):
    await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER), draft(BEACON))
    ids = await _ids(site)
    kept, gone = ids[title(LEDGER)], ids[title(BEACON)]
    await all_kinds(site, LEDGER, kept)
    made = await ask(site, BEACON, gone, count=2)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(page.get_by_role("heading", name="Past tests")).to_have_count(0)

    first = await take(site)
    second = await take(site, gone, 5, right=1)
    third = await take(site, kept, 5)
    await remove_questions(site, *made)
    await map_course(site, "demo", replace(draft(LEDGER), id=kept))
    await page.reload()

    links = page.get_by_role("link").filter(has_text="correct")
    await expect(links).to_have_count(3)
    for link, attempt, scope in zip(
        await links.all(), (third, second, first), (title(LEDGER), "Removed topic", "Whole course")
    ):
        await expect(link).to_have_attribute("href", f"/s/demo/attempts/{attempt}")
        await expect(link).to_contain_text(scope)
        await expect(link.locator("time")).to_have_attribute(
            "datetime", re.compile(r"^\d{4}-\d\d-\d\d")
        )
    await expect(links.nth(0)).to_contain_text("provisional, 1 awaiting review")
    await expect(links.nth(1)).to_contain_text("1 of 2 correct")
    await expect(links.nth(1)).not_to_contain_text("provisional")
    await expect(links.nth(2)).to_contain_text("provisional")


async def test_unreadable_progress_costs_one_message(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    (topic,) = await tree(site)
    await ask(site, LEDGER, topic["id"], count=2)
    db = site.folder.parent / "home/subjects/demo/progress.db"
    assert not db.exists()
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA user_version = 99")
    connection.close()

    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("alert")).to_contain_text("progress.db")
    await expect(page.get_by_role("alert")).to_have_count(1)
    panel = await open_topic(page, title(LEDGER))
    await expect(panel).to_contain_text("2 questions")
    await expect(panel.get_by_role("link", name="Start test")).to_be_visible()
    await expect(panel).not_to_contain_text("Not started")
    await expect(page.get_by_role("alert")).to_have_count(1)


async def test_the_map_updates_when_the_window_gets_focus(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    (topic,) = await tree(site)
    await ask(site, LEDGER, topic["id"], count=10)
    await page.goto(f"{site.url}/s/demo")
    button = page.get_by_role("button", name=title(LEDGER))
    await expect(button).to_be_visible()
    await page.wait_for_load_state("networkidle")
    await expect(button).not_to_contain_text("mastered")
    await expect(page.get_by_role("heading", name="Past tests")).to_have_count(0)

    attempt = await take(site, topic["id"], 10)
    await page.evaluate("window.dispatchEvent(new Event('focus'))")

    await expect(button).to_contain_text("mastered")
    await expect(page.get_by_role("link", name=re.compile("10 of 10"))).to_have_attribute(
        "href", f"/s/demo/attempts/{attempt}"
    )


@pytest.mark.parametrize("width", [768, 1024])
@pytest.mark.parametrize("drawer", [False, True])
async def test_the_panel_is_never_below_the_map(site, page, width, drawer):
    await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER), draft(BEACON))
    await page.set_viewport_size({"width": width, "height": 900})
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    if drawer:
        await page.get_by_role("button", name="Files").click()
        await expect(files_of(page)).to_be_visible()

    await page.locator("button[id^=topic-]").first.click()
    if await page.get_by_role("dialog").count() == 0:
        panel = await panel_of(page).bounding_box()
        found = await page.locator("#topic-filter").locator("xpath=..").bounding_box()
        assert panel and found
        assert abs(panel["y"] - found["y"]) < 40, (panel, found)
        assert panel["x"] >= found["x"] + found["width"], (panel, found)
    else:
        await expect(page.get_by_role("dialog")).to_be_visible()
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


async def test_the_open_topic_is_marked_by_more_than_color(site, page):
    await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER, draft(BEACON)))
    await page.goto(f"{site.url}/s/demo")
    topics = page.locator("button[id^=topic-]")
    await expect(topics).to_have_count(2)
    await expect(topics.locator("svg")).to_have_count(0)

    for name in (title(LEDGER), title(BEACON)):
        await page.get_by_role("button", name=name).click()
        await expect(topics.locator("svg")).to_have_count(1)
        await expect(page.get_by_role("button", name=name).locator("svg")).to_have_count(1)


async def test_every_topic_button_looks_like_one(site, page):
    await index(site, **_files(LEDGER, BEACON))
    await map_course(site, "demo", draft(LEDGER, draft(BEACON)))
    await page.goto(f"{site.url}/s/demo")
    for name in (title(LEDGER), title(BEACON)):
        button = page.get_by_role("button", name=name)
        await expect(button).to_be_visible()
        border = await button.evaluate(
            "e => { const s = getComputedStyle(e);"
            " return [s.borderTopWidth, s.borderTopStyle, s.borderTopColor] }"
        )
        assert border[0] != "0px" and border[1] != "none", (name, border)


async def test_try_again_loads_what_failed(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    again = page.get_by_role("button", name="Try again")
    alert = page.get_by_role("alert")

    async def fail(route):
        await route.fulfill(status=500, json={"detail": "not today"})

    # The stream rereads everything when it opens, which would repair the page before the click.
    await page.route("**/api/events", lambda route: route.abort())
    await page.route("**/api/subjects/demo/tree", fail)
    await page.goto(f"{site.url}/s/demo")
    await expect(alert).to_have_text("not today")
    await expect(alert.get_by_role("button")).to_have_count(0)
    await expect(alert.locator("xpath=..").get_by_role("button", name="Try again")).to_have_count(1)
    await page.unroute("**/api/subjects/demo/tree")
    await again.click()
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(alert).to_have_count(0)
    await expect(again).to_have_count(0)

    await page.route("**/api/subjects/demo/outline", fail)
    await page.reload()
    await expect(alert).to_have_text("Files: not today")
    await expect(alert.locator("xpath=..").get_by_role("button", name="Try again")).to_have_count(1)
    await page.unroute("**/api/subjects/demo/outline")
    await again.click()
    await expect(alert).to_have_count(0)
    await page.get_by_role("button", name="Files").click()
    await expect(files_of(page)).to_contain_text("0.md")

    async def drop(route):
        await route.abort()

    await page.route("**/api/subjects/demo/**", drop)
    await page.goto(f"{site.url}/s/demo")
    await expect(alert).to_have_text(UNREACHABLE)
    await expect(alert).to_have_count(1)
    await expect(again).to_have_count(1)
    await page.unroute("**/api/subjects/demo/**")
    await again.click()
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(alert).to_have_count(0)


async def test_a_cached_files_drawer_keeps_the_maps_retry(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    tree_pattern = "**/api/subjects/demo/tree"
    outline_pattern = "**/api/subjects/demo/outline"

    async def unavailable(route):
        await route.fulfill(status=503, json={"detail": "Groundly is unavailable"})

    await page.route(tree_pattern, unavailable)
    await page.goto(f"{site.url}/s/demo")
    await expect(files_of(page)).to_contain_text("0.md")
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()
    await page.route(outline_pattern, unavailable)
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(files_of(page).get_by_role("alert")).to_contain_text("Groundly is unavailable")
    await expect(page.get_by_role("alert")).to_have_count(1)
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()
    await page.unroute(tree_pattern)
    await page.unroute(outline_pattern)
    await page.get_by_role("button", name="Try again").click()
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(page.get_by_role("alert")).to_have_count(0)


async def test_a_cached_map_keeps_the_closed_files_drawers_retry(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    tree_pattern = "**/api/subjects/demo/tree"
    outline_pattern = "**/api/subjects/demo/outline"

    async def unavailable(route):
        await route.fulfill(status=503, json={"detail": "Groundly is unavailable"})

    await page.route(outline_pattern, unavailable)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(page.get_by_role("alert")).to_have_text("Files: Groundly is unavailable")
    await expect(page.get_by_role("button", name="Files")).to_have_attribute(
        "aria-expanded", "false"
    )
    await page.route(tree_pattern, unavailable)
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("alert")).to_have_text("Groundly is unavailable")
    await expect(page.get_by_role("alert")).to_have_count(1)
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()
    await page.unroute(tree_pattern)
    await page.unroute(outline_pattern)
    await page.get_by_role("button", name="Try again").click()
    await expect(page.get_by_role("button", name=title(LEDGER))).to_be_visible()
    await expect(page.get_by_role("alert")).to_have_count(0)


async def test_a_404_attempts_refresh_clears_cached_past_tests(site, page):
    await index(site, **_files(LEDGER))
    await map_course(site, "demo", draft(LEDGER))
    tid = (await _ids(site))[title(LEDGER)]
    await ask(site, LEDGER, tid, count=5)
    attempt_id = await take(site, tid, 5, right=5)
    await page.goto(f"{site.url}/s/demo")
    past_link = page.locator(f'a[href="/s/demo/attempts/{attempt_id}"]')
    await expect(past_link).to_be_visible()
    await page.route(
        "**/api/subjects/demo/attempts",
        lambda route: route.fulfill(status=404, json={"detail": "subject demo not found"}),
    )
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("alert")).to_contain_text("subject demo not found")
    await expect(past_link).to_have_count(0)
