"""While Groundly isn't running the page says so once, in Chromium against the committed build: a
part that failed to load says nothing and claims nothing, and what is pressed still says why."""

import pytest
from groundly_telemetry import setup_tracing, shutdown_tracing
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    UNREACHABLE,
    ask,
    draft,
    index,
    map_course,
    take,
    title,
    tree,
)
from tests.browser.test_activity import answer, lines, made
from tests.browser.test_activity import rows as calls
from tests.browser.test_activity import tree as times
from tests.browser.test_course_tabs import files, start
from tests.browser.test_jobs_panel import drop_listeners, gate, listeners, panel
from tests.browser.test_runs import AGENTS, button
from tests.browser.test_settings import add_job, failed_import
from tests.browser.test_status_group import (
    alert,
    asked_in_vain,
    focus,
    group,
    lose,
    refused,
    sidebar,
)
from tests.browser.test_status_group import rows as status_rows
from tests.conftest import wait_job
from tests.integration.test_agent_calls import call as mcp_call

__all__ = ["gate"]

API = "**/api/**"
STREAM = "**/api/events"
AVAILABLE = {
    "agents": [
        {
            "id": "claude",
            "label": "Claude",
            "available": True,
            "cause": None,
            "install_command": None,
        }
    ]
}
JOBS, OUTLINE = "/api/jobs", "/api/subjects/demo/outline"
TREE, PROGRESS = "/api/subjects/demo/tree", "/api/subjects/demo/progress"

# Each page: its address and width, and reads of it that fail once Core is gone.
PAGES = {
    "home": ("/", 1280, ["/api/subjects"]),
    "home on a phone": ("/", 375, ["/api/subjects"]),
    "map": ("/s/demo", 1280, [TREE, PROGRESS]),
    "practice": ("/s/demo?tab=practice", 1280, ["/api/subjects/demo/attempts"]),
    "material": ("/s/demo?tab=material", 1280, [OUTLINE, JOBS]),
    "settings": ("/settings", 1280, [JOBS, "/api/activity"]),
    "test": ("/s/demo/test?n=5", 1280, [TREE]),
    "result": ("/s/demo/attempts/{attempt}", 1280, ["/api/subjects/demo/attempts/{attempt}"]),
}
CLAIMS = (
    "No jobs",
    "No agent has called",
    "Add a course",
    "Loading",
    "Drawing your test",
    "Try again",
    "map my demo course",
)


def what_was_read(page: Page, name: str):
    """Something of each page that only a successful read can have put there."""
    main = page.locator("main")
    return {
        "home": page.get_by_role("heading", name="Add a course"),
        "home on a phone": sidebar(page).get_by_role("link", name="demo", exact=True),
        "map": page.get_by_role("button", name=title(LEDGER)),
        "practice": main.get_by_role("heading", name="Past tests"),
        "material": files(page).get_by_text("a.md"),
        "settings": panel(page).get_by_role("listitem").filter(has_text="succeeded"),
        "test": page.get_by_role("navigation", name="Questions"),
        "result": main.get_by_role("heading", name="Your answers"),
    }[name]


async def course(site) -> int:
    """A mapped course with one question and one test taken; the attempt's id."""
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"])
    return await take(site)


async def answer_agents(page: Page) -> dict[str, bool]:
    """An agent that can run while `up` is true, and none that can be asked once it isn't: `site`
    has no agent, and a routed request reaches the test also after Core has stopped."""
    runs = {"up": True}

    async def agents(route):
        if runs["up"]:
            await route.fulfill(json=AVAILABLE)
        else:
            await route.abort()

    await page.route(AGENTS, agents)
    return runs


def messages(page: Page):
    return page.get_by_role("alert").filter(has_text=UNREACHABLE)


@pytest.mark.parametrize("name", PAGES)
async def test_an_open_page_shows_one_alert(site, page, name):
    address, width, reads = PAGES[name]
    attempt = None if name == "home" else await course(site)
    await page.set_viewport_size({"width": width, "height": 800})
    await page.goto(f"{site.url}{address.format(attempt=attempt)}")
    await expect(what_was_read(page, name)).to_be_visible()
    await page.wait_for_load_state("networkidle")

    await lose(site, page, *(path.format(attempt=attempt) for path in reads))

    await expect(page.get_by_role("alert")).to_have_count(1)
    await expect(alert(page)).to_have_count(1)
    await expect(what_was_read(page, name)).to_be_visible()
    await expect(page.get_by_text("Try again")).to_have_count(0)
    await expect(page.get_by_text("Showing the last loaded result")).to_have_count(0)
    await site.start()


@pytest.mark.parametrize("name", PAGES)
async def test_a_page_that_never_read_shows_one_alert_and_claims_nothing(site, page, name):
    address, width, reads = PAGES[name]
    if name == "test":
        reads = ["/api/subjects/demo/test"]
    await page.set_viewport_size({"width": width, "height": 800})
    await page.route(API, lambda route: route.abort())
    lost = refused(page)
    await page.goto(f"{site.url}{address.format(attempt=1)}")
    await expect(alert(page)).to_be_visible()
    await asked_in_vain(page, lost, [path.format(attempt=1) for path in reads])

    await expect(page.get_by_role("alert")).to_have_count(1)
    for claim in CLAIMS:
        await expect(page.get_by_text(claim)).to_have_count(0)
    if name in ("test", "result"):
        await expect(page.get_by_role("heading", level=1)).to_be_visible()
        await expect(page.get_by_role("link", name="Back to demo")).to_be_visible()


@pytest.mark.parametrize("place", ["material", "map", "test", "settings"])
async def test_what_is_pressed_says_why(site, page, place):
    pressed = messages(page)
    main = page.locator("main")
    if place == "material":
        await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
        await page.goto(f"{site.url}/s/demo?tab=material")
        await expect(files(page)).to_contain_text("a.md")
        await page.wait_for_load_state("networkidle")
        await lose(site, page, OUTLINE)
        await expect(pressed).to_have_count(0)
        await main.get_by_role("button", name="Read the folder again").click()
        await expect(pressed).to_have_count(1)
        await main.get_by_role("textbox", name="Search in this course").fill("ledger")
        await main.get_by_role("button", name="Search", exact=True).click()
        await expect(pressed).to_have_count(2)
    elif place == "map":
        await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
        runs = await answer_agents(page)
        await page.goto(f"{site.url}/s/demo")
        create = button(page, "Create topic map")
        await expect(create).to_be_visible()
        await page.wait_for_load_state("networkidle")
        runs["up"] = False
        await lose(site, page, TREE)
        await expect(pressed).to_have_count(0)
        lost = refused(page)
        await create.click()
        await asked_in_vain(page, lost, ["/api/runs/agents", "/api/status"])
        await expect(pressed).to_have_count(1)
        await expect(create).to_be_visible()
        runs["up"] = True
    elif place == "test":
        await course(site)
        await page.goto(f"{site.url}/s/demo/test?n=5")
        await expect(page.get_by_role("navigation", name="Questions")).to_be_visible()
        await page.keyboard.press("1")
        await page.wait_for_load_state("networkidle")
        await lose(site, page, TREE)
        await expect(pressed).to_have_count(0)
        await page.get_by_role("button", name="Check", exact=True).click()
        await expect(pressed).to_have_count(1)
        await page.get_by_role("button", name="Submit", exact=True).click()
        await expect(pressed).to_have_count(2)
    else:
        await add_job(site, failed_import("failed"))
        await answer(page, [made(0)])
        await page.goto(f"{site.url}/settings")
        job = panel(page).get_by_role("listitem")
        await expect(job).to_have_count(1)
        await expect(calls(page)).to_have_count(1)
        await page.wait_for_load_state("networkidle")
        await lose(site, page, JOBS)
        await expect(pressed).to_have_count(0)
        await job.get_by_role("button", name="Retry").click()
        await expect(pressed).to_have_count(1)
        await job.get_by_role("button", name="demo").click()
        await expect(pressed).to_have_count(2)
        await calls(page).get_by_role("button").click()
        await expect(pressed).to_have_count(3)
        await job.get_by_role("button", name="Where time went").click()
        await expect(pressed).to_have_count(4)
    await expect(alert(page)).to_have_count(1)
    await site.start()


async def test_a_focused_run_button_outlives_a_restart(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    runs = await answer_agents(page)
    await page.route(STREAM, lambda route: None)  # no stream is back before the window's focus
    await page.goto(f"{site.url}/s/demo")
    create = button(page, "Create topic map")
    await create.focus()
    there = await create.element_handle()

    async def stayed() -> None:
        assert await there.evaluate("e => e.isConnected && document.activeElement === e")

    await page.wait_for_timeout(500)
    runs["up"] = False
    await lose(site, page, TREE)
    await stayed()
    lost = refused(page)
    await page.keyboard.press("Enter")
    await expect(messages(page)).to_have_count(1)
    await asked_in_vain(page, lost, ["/api/runs/agents", "/api/status"])
    await stayed()

    runs["up"] = True
    await site.start()
    await focus(page)
    await expect(alert(page)).to_have_count(0)
    await page.wait_for_timeout(1000)
    await stayed()
    # What was pressed keeps its message until it is pressed again. The agents' read adds none.
    await expect(messages(page)).to_have_count(1)
    await expect(page.get_by_text("map my demo course")).to_have_count(0)


NOTE_MESSAGES = """() => {
    window.said = [];
    new MutationObserver(() => {
        for (const text of ["isn't reachable", "Try again"])
            if (document.body.innerText.includes(text) && !window.said.includes(text))
                window.said.push(text);
    }).observe(document.body, { subtree: true, childList: true, characterData: true });
}"""


@pytest.mark.parametrize("name", ["settings", "map"])
async def test_no_old_message_shows_as_groundly_returns(site, page, name):
    address, _, reads = PAGES[name]
    attempt = await course(site)
    await page.goto(f"{site.url}{address.format(attempt=attempt)}")
    await expect(what_was_read(page, name)).to_be_visible()
    await group(page).click()
    await expect(status_rows(page).first).to_be_visible()
    await listeners(site.app, 1)
    await page.wait_for_load_state("networkidle")
    await page.evaluate(NOTE_MESSAGES)
    await lose(site, page, *reads)
    await page.wait_for_timeout(1000)  # the last status read ends before Core returns

    await site.start()
    await focus(page)  # Core is found before the event stream is back, and only some parts read
    await listeners(site.app, 1)
    await page.wait_for_timeout(2000)
    await expect(alert(page)).to_have_count(0)
    assert await page.evaluate("window.said") == []


@pytest.mark.parametrize("place", ["row", "activity", "material"])
async def test_a_cancel_that_never_arrives_says_why(site, page, gate, place):
    gate.set()
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    gate.clear()
    (site.folder / "b.md").write_text("# B\n\nsome more\n")
    job_id = await start(site)
    address = "/s/demo?tab=material" if place == "material" else "/settings"
    await page.goto(f"{site.url}{address}")
    if place == "row":
        await sidebar(page).get_by_role("link", name="demo", exact=True).focus()
        press = sidebar(page).get_by_role("button", name="Stop reading files in demo")
        said = sidebar(page).get_by_text(UNREACHABLE)
    elif place == "activity":
        press = panel(page).get_by_role("button", name="Cancel")
        said = panel(page).get_by_role("alert")
    else:
        press = page.locator("main").get_by_role("button", name="Stop", exact=True)
        said = page.locator("main").get_by_role("alert")
    await expect(press).to_be_visible()
    await page.wait_for_load_state("networkidle")
    await lose(site, page, JOBS)

    if place == "row":
        await sidebar(page).get_by_role("link", name="demo", exact=True).focus()
    await press.click()
    await expect(said).to_have_text(UNREACHABLE)
    await expect(alert(page)).to_have_count(1)
    gate.set()
    await site.start()
    await wait_job(site.client, job_id)


@pytest.mark.parametrize("how", ["500", "aborted"])
async def test_a_run_button_goes_when_only_the_agents_cant_be_read(site, page, how):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    broken = {"now": False}

    async def agents(route):
        if not broken["now"]:
            await route.fulfill(json=AVAILABLE)
        elif how == "500":
            await route.fulfill(status=500, json={"detail": "boom"})
        else:
            await route.abort()

    await page.route(AGENTS, agents)
    await page.goto(f"{site.url}/s/demo")
    create = button(page, "Create topic map")
    await expect(create).to_be_visible()
    await listeners(site.app, 1)
    broken["now"] = True
    await drop_listeners(site.app)  # the stream opens anew and everything is read again
    cause = page.get_by_text("boom" if how == "500" else UNREACHABLE)
    await expect(cause).to_be_visible(timeout=15_000)
    await expect(create).to_have_count(0)
    await expect(page.get_by_role("alert")).to_have_count(0)

    if how == "500":
        await listeners(site.app, 1)
        await page.wait_for_load_state("networkidle")
        lost = refused(page)
        await site.stop()
        await focus(page)
        await expect(alert(page)).to_be_visible(timeout=15_000)
        await asked_in_vain(page, lost, [TREE])
        await expect(cause).to_have_count(0)
        await expect(create).to_have_count(0)
        await expect(page.get_by_text("map my demo course")).to_have_count(0)
        await site.start()


async def test_a_single_failed_read_keeps_its_message(site, page):
    await page.route("**/api/jobs", lambda route: route.abort())
    await page.goto(f"{site.url}/settings")
    await expect(panel(page).get_by_role("alert")).to_have_text(UNREACHABLE)
    await page.wait_for_timeout(1000)
    await expect(panel(page).get_by_role("alert")).to_have_text(UNREACHABLE)
    await expect(alert(page)).to_have_count(0)


async def test_an_open_tree_outlives_a_restart(site, page, tmp_path):
    setup_tracing("groundly-server", tmp_path / "home" / "traces.db")
    try:
        await mcp_call(site.client, "list_subjects", {})
        await page.goto(f"{site.url}/settings")
        await calls(page).get_by_role("button").filter(has_text="Listed the courses").click()
        await expect(lines(page).first).to_contain_text("tool list_subjects")
        there = await times(page).element_handle()
        await page.wait_for_load_state("networkidle")

        await lose(site, page, "/api/activity")
        await expect(page.get_by_role("alert")).to_have_count(1)
        await expect(times(page)).to_be_visible()
        assert await there.evaluate("e => e.isConnected")

        async with page.expect_response("**/api/activity/*/trace", timeout=20_000) as read:
            await site.start()
        assert (await read.value).ok
        await expect(alert(page)).to_have_count(0, timeout=15_000)
        await expect(page.get_by_role("alert")).to_have_count(0)
        assert await there.evaluate("e => e.isConnected")
    finally:
        shutdown_tracing()
