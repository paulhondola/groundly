"""Groundly's own state in the sidebar, and a page that carries on when Core stops and returns, in
Chromium against the committed build."""

import asyncio
import os
import re
from urllib.parse import urlsplit

import pytest
from groundly_contracts.sandbox import SandboxSupport
from groundly_server.modules.system import WorkerState
from groundly_server.modules.system import application as system_application
from groundly_server.modules.system.ports import BridgeControl, SandboxControl, WorkerControl
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    UNREACHABLE,
    all_kinds,
    ask,
    draft,
    index,
    map_course,
    open_topic,
    take,
    tree,
)
from tests.browser.test_course_tabs import start, state_of
from tests.browser.test_jobs_panel import drop_listeners, gate, hide, listeners
from tests.browser.test_runs import RAN, button, job, listed, strip
from tests.conftest import wait_job
from tests.integration.test_runs import _mapped

__all__ = ["gate"]

SENTENCE = "Groundly isn't running. Start it in a terminal, and this page carries on by itself."
SERVICES = ("Reading and search", "Agent bridge", "Agent sandbox")
NO_SANDBOX = "agent runs need a sandbox, and this computer has none"
STATUS = "**/api/status"


@pytest.fixture(autouse=True)
def sandboxed(monkeypatch):
    """The same computer everywhere: one that has a sandbox, unless a test says otherwise."""
    support = SandboxSupport(supported=True, cause=None)
    monkeypatch.setattr(system_application, "platform_support", lambda: support)


async def services(site) -> dict:
    found = site.app.state.dishka_container
    return {
        "Reading and search": await found.get(WorkerControl),
        "Agent bridge": await found.get(BridgeControl),
        "Agent sandbox": await found.get(SandboxControl),
    }


def sidebar(page: Page):
    return page.get_by_role("navigation", name="Courses", exact=True)


def group(page: Page):
    """The group's button, whose name carries the state."""
    return sidebar(page).get_by_role("button", name=re.compile("^Groundly"))


def rows(page: Page):
    return sidebar(page).get_by_role("list", name="Groundly status").get_by_role("listitem")


def row(page: Page, name: str):
    return rows(page).filter(has_text=re.compile(f"^{name}"))


def alert(page: Page):
    return page.get_by_role("alert").filter(has_text=SENTENCE)


async def focus(page: Page) -> None:
    await page.evaluate("window.dispatchEvent(new Event('focus'))")


def reads(page: Page, path: str = "/api/status") -> list[str]:
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url) if r.url.split("?")[0].endswith(path) else None)
    return urls


def refused(page: Page) -> list[str]:
    """The path of every request that fails from now on."""
    paths: list[str] = []
    page.on("requestfailed", lambda r: paths.append(urlsplit(r.url).path))
    return paths


async def asked_in_vain(page: Page, lost: list[str], paths: list[str]) -> None:
    async with asyncio.timeout(15):
        while not set(paths) <= set(lost):
            await page.wait_for_timeout(100)
    await page.wait_for_timeout(500)  # for the page to draw what those reads told it


async def lose(site, page: Page, *paths: str) -> None:
    """Stop Core, and wait until the page knows it and each of `paths` was asked in vain."""
    lost = refused(page)
    await site.stop()
    await focus(page)
    # What the window's focus doesn't read again, a tab shown again does.
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))")
    await expect(alert(page)).to_be_visible(timeout=15_000)
    await asked_in_vain(page, lost, list(paths))


async def settings(site, page) -> None:
    await page.goto(f"{site.url}/settings")
    await expect(group(page)).to_have_accessible_name(re.compile("^Groundly: "))


SHOWN = {
    "running": (("running", os.getpid(), None, None), True, re.compile(r"\d+ MB")),
    "starting": (("starting", None, None, None), False, "Starting"),
    "asleep": (("stopped", None, "unloaded when idle", "asleep"), False, "Asleep"),
    "never started": (("stopped", None, None, None), False, "Asleep"),
    "failed": (("stopped", None, "it exited with code 1", "failed"), False, "Stopped"),
    "not answering": (("running", None, None, None), False, "Not answering"),
}


@pytest.mark.parametrize("case", SHOWN)
async def test_the_group_shows_each_state(site, page, case):
    state, answers, words = SHOWN[case]
    found = await services(site)
    for name in SERVICES:
        found[name].now = WorkerState(*state)
    found["Reading and search"].mute = not answers
    found["Agent bridge"].answers = found["Agent sandbox"].answers = answers
    await settings(site, page)
    await group(page).click()
    await expect(group(page)).to_have_attribute("aria-expanded", "true")
    await expect(row(page, "Groundly")).to_contain_text(re.compile(r"\d+\.\d+"))
    await expect(row(page, "Core")).to_contain_text("MB")
    await expect(row(page, "Jobs")).to_contain_text("None")
    for name in SERVICES:
        await expect(row(page, name)).to_contain_text(words)
    sleeping = sidebar(page).get_by_text("Asleep parts start when needed.")
    await expect(sleeping).to_have_count(1 if words == "Asleep" else 0)
    if case == "failed":
        await expect(row(page, "Agent bridge")).to_contain_text("it exited with code 1")
        await expect(group(page)).to_have_accessible_name("Groundly: 3 problems")
    elif case == "not answering":
        await expect(row(page, "Agent bridge")).to_contain_text(
            "Run groundly stop, then groundly start"
        )
        await expect(group(page)).to_have_accessible_name("Groundly: 3 problems")
    else:
        await expect(group(page)).to_have_accessible_name("Groundly: Running")
    await group(page).click()
    await expect(rows(page)).to_have_count(0)


@pytest.mark.parametrize("state", ["stopped", "starting", "running", "not answering"])
async def test_the_group_shows_no_sandbox_in_every_state(site, page, monkeypatch, state):
    support = SandboxSupport(supported=False, cause=NO_SANDBOX)
    monkeypatch.setattr(system_application, "platform_support", lambda: support)
    found = await services(site)
    found["Agent bridge"].now = WorkerState("running", None, None)
    found["Agent bridge"].answers = True
    core = "running" if state == "not answering" else state
    found["Agent sandbox"].now = WorkerState(core, None, None)
    found["Agent sandbox"].answers = state == "running"
    await settings(site, page)
    await group(page).click()
    await expect(row(page, "Agent sandbox")).to_contain_text("None on this computer")
    await expect(row(page, "Agent sandbox")).to_contain_text(NO_SANDBOX)
    for name in ("Reading and search", "Agent bridge"):
        await expect(row(page, name)).to_be_visible()
    await expect(sidebar(page).get_by_text("Asleep parts start when needed.")).to_have_count(0)
    await expect(group(page)).to_have_accessible_name("Groundly: Running")


async def test_the_group_shows_only_its_own_row_when_core_is_gone(site, page):
    await settings(site, page)
    await group(page).click()
    version = (await site.client.get("/api/status")).json()["version"]
    await expect(row(page, "Core")).to_be_visible()
    await site.stop()
    await focus(page)
    await expect(group(page)).to_have_accessible_name("Groundly: Not running")
    await expect(rows(page)).to_have_count(1)
    await expect(row(page, "Groundly")).to_contain_text(version)
    await expect(row(page, "Groundly")).to_contain_text("Not running")
    await site.start()


async def test_the_group_keeps_a_status_error_while_the_next_read_waits(site, page):
    asked: list = []
    held = asyncio.Event()

    async def fail(route):
        asked.append(route)
        if len(asked) == 1:
            await route.fulfill(status=500, json={"detail": "the status broke"})
        else:
            await held.wait()
            await route.abort()

    await page.route("**/api/events", lambda route: None)  # no stream, so no read of its own
    await page.route(STATUS, fail)
    await page.goto(f"{site.url}/settings")
    await expect(group(page)).to_have_accessible_name("Groundly: Status can't be read")
    await group(page).click()
    await expect(sidebar(page).get_by_text("the status broke")).to_be_visible()
    await expect(rows(page)).to_have_count(0)
    async with asyncio.timeout(15):
        while len(asked) < 2:  # the open group's own poll
            await page.wait_for_timeout(200)
    await expect(sidebar(page).get_by_text("the status broke")).to_be_visible()
    held.set()


@pytest.mark.parametrize("width", [900, 1280])
async def test_the_folded_icon_names_the_problem_and_opens_the_group(site, page, width):
    found = await services(site)
    found["Agent bridge"].now = WorkerState("stopped", None, "it exited", "failed")
    await page.set_viewport_size({"width": width, "height": 800})
    await page.goto(f"{site.url}/settings")
    await page.evaluate("localStorage.setItem('groundly:sidebar', 'folded')")
    await page.reload()
    icon = group(page)
    await expect(icon).to_have_accessible_name("Groundly: Agent bridge stopped")
    await expect(icon).to_have_attribute("title", "Groundly: Agent bridge stopped")
    await expect(icon.locator("[data-mark=trouble]")).to_have_count(1)
    await icon.click()
    await expect(row(page, "Agent bridge")).to_contain_text("it exited")
    await expect(icon).to_be_focused()
    await expect(sidebar(page).get_by_role("button", name="Fold the sidebar")).to_be_visible()
    # Laid over the page for the moment, which isn't the student's choice.
    assert await page.evaluate("localStorage.getItem('groundly:sidebar')") == "folded"
    await page.keyboard.press("Escape")
    await expect(sidebar(page).get_by_role("button", name="Open the sidebar")).to_be_visible()


@pytest.mark.parametrize(("width", "address"), [(1280, "/settings"), (375, "/")])
async def test_a_closed_group_names_the_problem(site, page, width, address):
    found = await services(site)
    found["Agent bridge"].now = WorkerState("stopped", None, "it exited", "failed")
    await page.set_viewport_size({"width": width, "height": 800})
    released = asyncio.Event()
    broken = {"now": False}

    async def status(route):
        await released.wait()
        if broken["now"]:
            await route.fulfill(status=500, json={"detail": "the status broke"})
        else:
            await route.continue_()

    await page.route(STATUS, status)
    await page.goto(f"{site.url}{address}")
    await expect(group(page)).to_have_accessible_name("Groundly")
    await expect(group(page)).to_have_text("Groundly")
    await expect(group(page).locator("[data-mark]")).to_have_count(0)
    await group(page).click()
    await expect(rows(page)).to_have_count(0)
    await group(page).click()
    released.set()

    async def names(problem: str) -> None:
        await expect(group(page)).to_have_accessible_name(f"Groundly: {problem}")
        await expect(group(page)).to_contain_text(problem)
        await expect(group(page).locator("[data-mark=trouble]")).to_have_count(1)
        await expect(group(page)).to_have_attribute("aria-expanded", "false")

    await names("Agent bridge stopped")
    broken["now"] = True
    await focus(page)
    await names("Status can't be read")
    await site.stop()
    broken["now"] = False
    await focus(page)
    await names("Not running")
    await site.start()


async def test_a_folded_group_does_not_poll(site, page):
    await page.set_viewport_size({"width": 900, "height": 800})
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    await page.wait_for_load_state("networkidle")
    asked = reads(page)
    await page.wait_for_timeout(6000)
    assert asked == []


async def test_an_open_group_polls_and_starts_nothing(site, page):
    found = await services(site)
    await settings(site, page)
    await listeners(site.app, 1)
    await group(page).click()
    asked = reads(page)
    await page.wait_for_timeout(11_000)
    assert 2 <= len(asked) <= 3, asked
    assert found["Agent bridge"].used == [] and found["Agent sandbox"].used == []
    await group(page).click()
    asked.clear()
    await page.wait_for_timeout(6000)
    assert asked == []


async def test_a_hidden_tab_does_not_poll(site, page):
    await settings(site, page)
    await listeners(site.app, 1)
    await group(page).click()
    await hide(page, True)
    await page.wait_for_load_state("networkidle")
    asked = reads(page)
    await page.wait_for_timeout(6000)
    assert asked == []


async def test_a_stopped_core_shows_the_alert_with_the_command(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"])
    attempt = await take(site)
    command = page.get_by_role("textbox", name="Command to start Groundly")
    for address, width in (
        ("/s/demo", 1280),
        ("/s/demo", 375),
        (f"/s/demo/attempts/{attempt}", 1280),
        ("/settings", 1280),
    ):
        await page.set_viewport_size({"width": width, "height": 800})
        await page.goto(f"{site.url}{address}")
        await page.wait_for_load_state("networkidle")
        await expect(page.get_by_text(SENTENCE)).to_have_count(0)
        await site.stop()
        await focus(page)
        await expect(page.get_by_text(SENTENCE)).to_be_visible()
        await expect(alert(page)).to_have_count(1)
        await expect(command).to_have_value("groundly start")
        await expect(sidebar(page).get_by_role("alert")).to_have_count(0)
        await site.start()
        await expect(page.get_by_text(SENTENCE)).to_have_count(0, timeout=15_000)


async def test_what_was_read_stays_readable_without_core(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    topic = (await tree(site))[0]
    await ask(site, LEDGER, topic["id"])
    await take(site)

    await page.goto(f"{site.url}/settings")
    jobs = page.get_by_role("region", name="Jobs")
    done = jobs.get_by_role("listitem").filter(has_text="succeeded")
    await expect(done).to_have_count(1)
    await done.get_by_role("button", name=re.compile("^demo")).click()
    await expect(jobs).to_contain_text("corpus/a.md")
    await lose(site, page, "/api/jobs", "/api/activity")
    await expect(jobs.get_by_role("alert")).to_have_count(0)
    await expect(done).to_have_count(1)
    await expect(jobs).to_contain_text("corpus/a.md")
    await site.start()

    await page.goto(f"{site.url}/s/demo")
    main = page.locator("main")
    mastery = main.get_by_text("1 answered")
    await expect(mastery).to_be_visible()
    study = page.get_by_role("region", name=re.compile("Study next"))
    await expect(study).to_be_visible()
    panel = await open_topic(page, topic["title"])
    await expect(panel).to_contain_text("1 answered")
    await expect(mastery).to_have_count(2)
    await lose(site, page, "/api/subjects/demo/tree", "/api/subjects/demo/progress")
    await expect(main.get_by_role("alert")).to_have_count(0)
    await expect(study).to_be_visible()
    await expect(mastery).to_have_count(2)
    await site.start()


async def test_the_page_carries_on_when_core_returns(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"], "open")
    await page.goto(f"{site.url}/s/demo/test?n=5")
    answer = page.locator("main").get_by_role("textbox")
    await answer.fill("half of an")
    await page.evaluate("window.stayed = true")
    await site.stop()
    await focus(page)
    await expect(alert(page)).to_be_visible()
    await expect(answer).to_be_focused()
    await answer.press("End")
    await page.keyboard.type(" answer")
    await site.start()
    await expect(page.get_by_text(SENTENCE)).to_have_count(0, timeout=15_000)
    await expect(answer).to_have_value("half of an answer")
    await expect(answer).to_be_focused()
    assert await page.evaluate("window.stayed") is True


async def test_the_messages_of_failed_reads_go_when_core_returns(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await page.goto(f"{site.url}/s/demo?tab=material")
    await page.wait_for_load_state("networkidle")
    await lose(site, page, "/api/subjects/demo/outline")
    await page.get_by_role("textbox", name="Search in this course").fill("ledger")
    await page.get_by_role("button", name="Search").click()
    await expect(page.get_by_text(UNREACHABLE)).to_have_count(1)  # the search's own
    await site.start()
    await expect(page.get_by_text(UNREACHABLE)).to_have_count(0, timeout=15_000)
    await expect(page.get_by_role("listitem").filter(has_text="groundly://")).to_have_count(1)


@pytest.mark.parametrize("lost", ["everything", "the draw alone"])
async def test_a_test_that_could_not_be_drawn_is_drawn_when_core_returns(site, page, lost):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await all_kinds(site, LEDGER, (await tree(site))[0]["id"])
    down = {"now": lost == "everything", "draws": 0}

    async def api(route):
        draw = "/api/subjects/demo/test" in route.request.url
        down["draws"] += draw
        if down["now"] or (draw and down["draws"] == 1):
            await route.abort()
        else:
            await route.continue_()

    await page.route("**/api/**", api)
    await page.goto(f"{site.url}/s/demo/test?n=5")
    if down["now"]:
        await expect(alert(page)).to_be_visible()
        await expect(page.get_by_text("Drawing your test…")).to_have_count(0)
        await expect(page.get_by_role("button", name="Try again")).to_have_count(0)
        down["now"] = False  # the stream's next retry, or the next read, finds Core again
    await expect(page.get_by_role("navigation", name="Questions")).to_be_visible(timeout=15_000)
    await expect(page.get_by_text(SENTENCE)).to_have_count(0)


async def test_a_draw_that_keeps_failing_is_not_repeated_without_end(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    draws: list[str] = []

    async def drop(route):
        draws.append(route.request.url)
        await route.abort()

    await page.route("**/api/subjects/demo/test?**", drop)
    await page.goto(f"{site.url}/s/demo/test?n=5")
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()
    await page.wait_for_timeout(3000)
    assert len(draws) == 2, draws
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()


async def test_a_core_that_was_never_reached_keeps_one_steady_alert(site, page):
    asked: dict[str, int] = {"status": 0, "test": 0}

    async def drop(route):
        url = route.request.url
        asked["status"] += url.endswith("/api/status")
        asked["test"] += "/api/subjects/demo/test" in url
        await route.abort()

    await page.route("**/api/**", drop)
    await page.goto(f"{site.url}/s/demo/test?n=5")
    await expect(alert(page)).to_be_visible()
    await page.evaluate(
        """() => {
            window.lost = 0;
            const there = () => [...document.querySelectorAll("[role=alert]")]
                .some(e => e.innerText.includes("Groundly isn't running."));
            new MutationObserver(() => { if (!there()) window.lost++; })
                .observe(document.body, { subtree: true, childList: true, characterData: true });
        }"""
    )
    first = asked["status"]
    async with asyncio.timeout(30):
        while asked["status"] < first + 10:
            await focus(page)
            await page.wait_for_timeout(300)
    assert await page.evaluate("window.lost") == 0
    assert asked["test"] <= 2, asked


async def test_a_failed_action_alone_shows_the_alert(site, page, gate):
    (site.folder / "a.md").write_text(f"# A\n\n{LEDGER}\n")
    await start(site, path=str(site.folder))
    await page.route("**/api/events", lambda route: None)  # the stream still looks open
    await page.goto(f"{site.url}/settings")
    stop = page.get_by_role("region", name="Jobs").get_by_role("button", name="Cancel")
    await expect(stop).to_be_visible()
    await page.wait_for_load_state("domcontentloaded")
    for path in (STATUS, "**/api/jobs/*/cancel"):
        await page.route(path, lambda route: route.abort())
    await expect(page.get_by_text(SENTENCE)).to_have_count(0)
    await stop.click()
    await expect(alert(page)).to_be_visible()
    gate.set()


async def test_a_status_error_is_not_a_stopped_core(site, page):
    await page.route(
        STATUS, lambda route: route.fulfill(status=500, json={"detail": "the status broke"})
    )
    await page.goto(f"{site.url}/settings")
    await expect(group(page)).to_have_accessible_name("Groundly: Status can't be read")
    await focus(page)
    await page.wait_for_timeout(500)
    await expect(page.get_by_text(SENTENCE)).to_have_count(0)


async def test_a_dropped_stream_alone_shows_no_alert(site, page):
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    await page.wait_for_load_state("networkidle")
    asked = reads(page)
    await drop_listeners(site.app)
    await listeners(site.app, 1)
    await page.wait_for_timeout(500)
    assert asked, "the status was not read when the stream dropped"
    await expect(page.get_by_text(SENTENCE)).to_have_count(0)


async def test_core_gone_after_a_stream_that_ended_while_it_answered_is_said(site, page):
    """A stopping Core can end the stream while it still answers, so the reads made then succeed."""
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    await page.wait_for_load_state("networkidle")
    await page.route("**/api/events", lambda route: route.abort())
    jobs = reads(page, "/api/jobs")
    async with page.expect_response("**/api/jobs"):
        await drop_listeners(site.app)
    await site.stop()
    await expect(alert(page)).to_be_visible(timeout=15_000)
    assert len(jobs) == 1, "one read of the jobs for one loss"
    await site.start()


async def test_all_of_it_works_with_the_browser_offline(site, page):
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    await page.evaluate("window.dispatchEvent(new Event('offline'))")
    await group(page).click()
    await site.stop()
    await focus(page)
    await expect(alert(page)).to_be_visible()
    await expect(group(page)).to_have_accessible_name("Groundly: Not running")
    await site.start()
    await expect(page.get_by_text(SENTENCE)).to_have_count(0, timeout=15_000)
    await expect(group(page)).to_have_accessible_name("Groundly: Running")


async def forgotten(page, message, finish) -> None:
    """The refusal is on screen, and goes once `finish` has ended its job."""
    await expect(message).to_be_visible()
    await finish()
    await expect(message).to_have_count(0, timeout=RAN)


REFUSAL = "the job can't be stopped now"


async def refuse(page) -> None:
    await page.route(
        "**/api/jobs/*/cancel",
        lambda route: route.fulfill(status=409, json={"detail": REFUSAL}),
    )


@pytest.mark.parametrize("place", ["row", "activity", "material"])
async def test_a_failed_stop_of_a_reading_is_forgotten_once_it_finished(site, page, gate, place):
    gate.set()
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    gate.clear()
    (site.folder / "b.md").write_text("# B\n\nsome more\n")
    job_id = await start(site)
    await refuse(page)
    address = {"row": "/settings", "activity": "/settings", "material": "/s/demo?tab=material"}
    await page.goto(f"{site.url}{address[place]}")
    if place == "row":
        link = sidebar(page).get_by_role("link", name="demo", exact=True)
        await link.focus()
        await sidebar(page).get_by_role("button", name="Stop reading files in demo").click()
        message = sidebar(page).get_by_text(REFUSAL)
    elif place == "activity":
        await page.get_by_role("region", name="Jobs").get_by_role("button", name="Cancel").click()
        message = page.get_by_role("region", name="Jobs").get_by_text(REFUSAL)
    else:
        await page.locator("main").get_by_role("button", name="Stop", exact=True).click()
        message = page.locator("main").get_by_text(REFUSAL)

    async def finish():
        gate.set()
        await wait_job(site.client, job_id)

    assert await state_of(site, job_id) == "running"
    await forgotten(page, message, finish)


@pytest.mark.parametrize("place", ["panel", "above the topics"])
async def test_a_failed_stop_on_a_strip_is_forgotten_once_the_run_finished(run_site, page, place):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await listed(page, job(9, topic=topic_id, state="running"))
    await refuse(page)
    await page.goto(f"{rc.url}/s/demo")
    if place == "panel":
        await open_topic(page, (await tree(rc))[0]["title"])
    await button(page, "Stop run").click()
    message = strip(page, "Question").get_by_text(REFUSAL)

    async def finish():
        await page.unroute("**/api/jobs")
        await listed(page, job(9, topic=topic_id, state="succeeded", questions=1))
        await focus(page)

    await forgotten(page, message, finish)
