"""Settings, Activity: which agents used Groundly and what each call did, in Chromium against the
committed build. Most tests answer `/api/activity` themselves with fixed JSON."""

import re
from datetime import datetime, timedelta

import pytest
from groundly_server.hosts.mcp import _DOMAIN_ERRORS, OutsideRunScope, RunTokenRefused
from groundly_telemetry import setup_tracing, shutdown_tracing
from playwright.async_api import Page, expect

from tests.browser.course import LEDGER, index
from tests.browser.test_jobs_panel import hide
from tests.browser.test_settings import add_job, failed_import
from tests.browser.test_status_group import reads
from tests.integration.test_agent_calls import call as mcp_call

NONE = (
    "No agent has called Groundly in the last 7 days. An agent appears here after its first call."
)
ROUTE = "**/api/activity"


def made(n: int, **fields) -> dict:
    """The `n`th newest call, as Core answers it."""
    return {
        "id": f"{n:016x}",
        "started_at": datetime.now().astimezone().isoformat(),
        "ms": 5.0,
        "agent": "claude-code",
        "tool": "list_subjects",
        "subject": None,
        "count": None,
        "rejected": None,
        "error": None,
    } | fields


def seen(name: str | None, at: str | None = None) -> dict:
    return {"name": name, "last_call": at or datetime.now().astimezone().isoformat()}


async def answer(page: Page, calls: list[dict], agents: list[dict] | None = None) -> None:
    body = {"agents": [seen("claude-code")] if agents is None else agents, "calls": calls}
    await page.route(ROUTE, lambda route: route.fulfill(json=body))


def region(page: Page):
    return page.get_by_role("region", name="Agents")


def rows(page: Page):
    # The calls only: an open call holds a tree, which has list items of its own.
    return region(page).get_by_role("list", name="Calls").locator("> li")


def agents(page: Page):
    return region(page).get_by_role("list", name="Agents seen").get_by_role("listitem")


TRACE = "**/api/activity/*/trace"
NO_TIMES = "No times are kept for this one."


def step(name: str, ms: float = 1.0, *steps: dict, **fields) -> dict:
    """One row of a tree, as Core answers it."""
    return {
        "name": name,
        "service": "groundly-server",
        "count": 1,
        "failed": 0,
        "ms": ms,
        "steps": list(steps),
    } | fields


def tree(page: Page):
    return region(page).get_by_role("list", name="Where the time went")


def lines(page: Page):
    """What each row of the open tree says, without the rows under it."""
    return tree(page).locator("[data-step]")


def an_hour_ago() -> str:
    return (datetime.now().astimezone() - timedelta(hours=1)).isoformat()


async def show_all(page: Page, calls: list[dict]) -> None:
    await region(page).get_by_role("button", name=f"Show all {len(calls)}").click()


async def no_sideways_scrolling(page: Page) -> bool:
    return await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


async def test_a_call_by_an_agent_appears_without_a_reload(site, page, tmp_path):
    setup_tracing("groundly-server", tmp_path / "home" / "traces.db")
    try:
        await page.goto(f"{site.url}/settings")
        await expect(region(page).get_by_text(NONE)).to_be_visible()
        await mcp_call(site.client, "list_subjects", {})
        await expect(rows(page)).to_have_count(1, timeout=8000)
        await expect(rows(page)).to_contain_text("claude-code")
        await expect(rows(page)).to_contain_text("Listed the courses")
        await expect(agents(page)).to_contain_text("claude-code")
        await expect(agents(page)).to_contain_text("last call just now")
        await expect(region(page).get_by_text(NONE)).to_have_count(0)
    finally:
        shutdown_tracing()


# A call's tool and counts, then the words of a call that was done.
DONE = [
    ("search", {"subject": "demo", "count": 8}, "Searched demo · 8 passages"),
    ("search", {"subject": "demo", "count": 1}, "Searched demo · 1 passage"),
    ("search", {}, "Searched a course"),
    ("list_subjects", {}, "Listed the courses"),
    ("outline", {"subject": "demo"}, "Read the outline of demo"),
    ("outline", {}, "Read the outline of a course"),
    ("get_page", {"subject": "demo"}, "Read a page of demo"),
    ("get_page", {}, "Read a page of a course"),
    (
        "submit_tree",
        {"subject": "demo", "count": 24, "rejected": 0},
        "Sent a topic map for demo · 24 topics stored",
    ),
    ("submit_tree", {"count": 1}, "Sent a topic map for a course · 1 topic stored"),
    (
        "submit_tree",
        {"subject": "demo", "count": 0, "rejected": 3},
        "Sent a topic map for demo · refused, 3 faults",
    ),
    (
        "submit_tree",
        {"subject": "demo", "count": 0, "rejected": 1},
        "Sent a topic map for demo · refused, 1 fault",
    ),
    ("submit_tree", {"subject": "demo"}, "Sent a topic map for demo"),
    ("topic", {"subject": "demo"}, "Read a topic of demo"),
    ("topic", {}, "Read a topic of a course"),
    (
        "submit_questions",
        {"subject": "demo", "count": 8, "rejected": 2},
        "Wrote questions in demo · 8 stored, 2 rejected",
    ),
    ("submit_questions", {}, "Wrote questions in a course"),
    ("remove_questions", {"subject": "demo", "count": 3}, "Removed 3 questions from demo"),
    ("remove_questions", {"subject": "demo", "count": 1}, "Removed 1 question from demo"),
    ("remove_questions", {}, "Removed questions from a course"),
    ("progress", {"subject": "demo"}, "Checked the progress in demo"),
    ("progress", {}, "Checked the progress in a course"),
    (
        "answers_to_review",
        {"subject": "demo", "count": 4},
        "Read answers to grade in demo · 4 answers",
    ),
    ("answers_to_review", {"count": 1}, "Read answers to grade in a course · 1 answer"),
    ("review_answers", {"subject": "demo", "count": 4}, "Graded answers in demo · 4 graded"),
    ("review_answers", {}, "Graded answers in a course"),
    (None, {}, "Used a tool"),
    ("a_later_tool", {}, "Used a tool"),
]

FAILED = {
    "search": "Search failed",
    "list_subjects": "Listing the courses failed",
    "outline": "Reading an outline failed",
    "get_page": "Reading a page failed",
    "submit_tree": "Sending a topic map failed",
    "topic": "Reading a topic failed",
    "submit_questions": "Writing questions failed",
    "remove_questions": "Removing questions failed",
    "progress": "Checking the progress failed",
    "answers_to_review": "Reading answers to grade failed",
    "review_answers": "Grading answers failed",
    None: "Using a tool failed",
}


@pytest.mark.parametrize("failed", [False, True], ids=["done", "failed"])
async def test_each_tool_has_its_words(site, page, failed):
    if failed:
        cases = [
            (tool, {"error": "SubjectNotFound"}, f"{words} · subject not found")
            for tool, words in FAILED.items()
        ]
    else:
        cases = DONE
    calls = [made(n, tool=tool, **fields) for n, (tool, fields, _) in enumerate(cases)]
    await answer(page, calls)
    await page.goto(f"{site.url}/settings")
    await show_all(page, calls)
    await expect(rows(page).locator("[data-words]")).to_have_text([w for *_, w in cases])
    # Words say "failed"; the icon only repeats it.
    icons = rows(page).locator("[data-words] svg[aria-hidden=true]")
    await expect(icons).to_have_count(len(cases) if failed else 0)


def subclasses(kind: type) -> list[type]:
    return [kind, *(found for sub in kind.__subclasses__() for found in subclasses(sub))]


async def test_each_kind_of_error_has_its_words(site, page):
    known = [e for e in _DOMAIN_ERRORS if e not in (RunTokenRefused, OutsideRunScope)]
    names = [sub.__name__ for e in known for sub in subclasses(e)]
    names += ["MalformedId", "ValidationError", "NotFoundError", "CancelledError", "NoSuchKind"]
    calls = [made(n, tool="search", error=name) for n, name in enumerate(names)]
    await answer(page, calls)
    await page.goto(f"{site.url}/settings")
    await show_all(page, calls)
    words = rows(page).locator("[data-words]")
    await expect(words).to_have_count(len(names))
    texts = [text.strip() for text in await words.all_inner_texts()]
    assert all(text.startswith("Search failed · ") for text in texts)
    unexpected = [n for n, t in zip(names, texts, strict=True) if "unexpected error" in t]
    assert unexpected == ["NoSuchKind"]


async def test_ten_calls_show_then_all(site, page):
    await answer(page, [made(n, agent=f"agent-{n}") for n in range(50)])
    await page.goto(f"{site.url}/settings")
    await expect(rows(page)).to_have_count(10)
    await expect(rows(page).last).to_contain_text("agent-9")
    more = region(page).get_by_role("button", name=re.compile("^Show "))
    await expect(more).to_have_accessible_name("Show all 50")
    await expect(more).to_have_attribute("aria-expanded", "false")
    await more.focus()
    await page.keyboard.press("Enter")
    await expect(rows(page)).to_have_count(50)
    await expect(more).to_have_accessible_name("Show the newest 10")
    await expect(more).to_have_attribute("aria-expanded", "true")
    await expect(more).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(rows(page)).to_have_count(10)
    await expect(more).to_be_focused()


async def test_ten_calls_need_no_button(site, page):
    await answer(page, [made(n) for n in range(10)])
    await page.goto(f"{site.url}/settings")
    await expect(rows(page)).to_have_count(10)
    await expect(region(page).get_by_role("button", name=re.compile("^Show "))).to_have_count(0)


async def test_an_agent_without_a_name(site, page):
    await answer(page, [made(0, agent=None)], [seen(None)])
    await page.goto(f"{site.url}/settings")
    await expect(agents(page)).to_contain_text("An agent without a name")
    await expect(rows(page)).to_contain_text("An agent without a name")


async def test_a_name_with_markup_is_text(site, page):
    markup = "<img src=x onerror=alert(1)>"
    await answer(page, [made(0, agent=markup, tool="outline", subject=markup)], [seen(markup)])
    await page.goto(f"{site.url}/settings")
    await expect(agents(page)).to_contain_text(markup)
    await expect(rows(page)).to_contain_text(f"Read the outline of {markup}")
    await expect(region(page).locator("img")).to_have_count(0)


async def test_times_name_their_day(site, page):
    noon = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    yesterday = (noon - timedelta(days=1)).replace(hour=18, minute=4)
    week = (noon - timedelta(days=7)).replace(hour=18, minute=4)
    earlier = f"{week.day} {week:%b}, 18:04"
    cases = [
        (noon, "just now"),
        (noon + timedelta(seconds=5), "just now"),
        (noon - timedelta(seconds=59), "just now"),
        (noon - timedelta(minutes=1), "1 minute ago"),
        (noon - timedelta(minutes=2), "2 minutes ago"),
        (noon.replace(hour=9, minute=5), "09:05"),
        (yesterday, "yesterday, 18:04"),
        (week, earlier),
    ]
    await page.clock.set_fixed_time(noon.astimezone())
    await answer(
        page,
        [made(n, started_at=at.astimezone().isoformat()) for n, at in enumerate([noon, yesterday])]
        + [made(2, started_at=week.astimezone().isoformat())],
        [seen(f"agent-{n}", at.astimezone().isoformat()) for n, (at, _) in enumerate(cases)],
    )
    await page.goto(f"{site.url}/settings")
    await expect(agents(page).locator("[data-when]")).to_have_text(
        [f"last call {words}" for _, words in cases]
    )
    await expect(rows(page).locator("[data-when]")).to_have_text(
        ["12:00", "yesterday, 18:04", earlier]
    )


async def test_durations_are_rounded_before_their_unit(site, page):
    cases = [
        (10, "10 ms"),
        (999.4, "999 ms"),
        (999.6, "1.0 s"),
        (1200, "1.2 s"),
        (59_960, "1 min 0 s"),
        (324_000, "5 min 24 s"),
        (3_599_600, "1 h 0 min"),
        (7_500_000, "2 h 5 min"),
    ]
    await answer(page, [made(n, ms=ms) for n, (ms, _) in enumerate(cases)])
    await page.goto(f"{site.url}/settings")
    await expect(rows(page).locator("[data-duration]")).to_have_text([w for _, w in cases])


async def test_long_names_wrap_on_a_phone(site, page):
    agent, course = "a" * 64, "b" * 64
    await page.set_viewport_size({"width": 375, "height": 800})
    await answer(
        page,
        [made(0, agent=agent, tool="search", subject=course, count=8, error=None)],
        [seen(agent)],
    )
    await page.goto(f"{site.url}/settings")
    await expect(rows(page)).to_contain_text(course)
    await expect(agents(page)).to_contain_text(agent)
    assert await no_sideways_scrolling(page)


async def test_a_hidden_tab_reads_nothing(site, page):
    await page.goto(f"{site.url}/settings")
    await expect(region(page).get_by_text(NONE)).to_be_visible()
    async with page.expect_request(ROUTE, timeout=8000):
        pass
    await hide(page, True)
    await page.wait_for_load_state("networkidle")
    asked = reads(page, "/api/activity")
    await page.wait_for_timeout(6000)
    assert asked == []


async def test_a_damaged_file_leaves_the_rest_of_settings(site, page, tmp_path):
    (tmp_path / "home" / "traces.db").write_bytes(
        b"not a database, and long enough to be read\n" * 9
    )
    await add_job(site, failed_import("failed"))
    await page.goto(f"{site.url}/settings")
    alert = region(page).get_by_role("alert")
    await expect(alert).to_have_text("traces.db is damaged or in use and can't be read")
    said = await alert.element_handle()
    async with page.expect_response(ROUTE, timeout=8000):
        pass
    assert await said.evaluate("element => element.isConnected")
    await expect(region(page).get_by_text(NONE)).to_have_count(0)
    jobs = page.get_by_role("region", name="Jobs").get_by_role("listitem")
    await expect(jobs).to_have_count(1)


async def test_a_call_opens_into_its_tree(site, page, tmp_path):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    setup_tracing("groundly-server", tmp_path / "home" / "traces.db")
    try:
        await mcp_call(site.client, "search", {"subject": "demo", "query": "circular wait"})
        await page.goto(f"{site.url}/settings")
        row = rows(page).get_by_role("button").filter(has_text="Searched demo")
        await expect(row).to_have_attribute("aria-expanded", "false")
        await row.focus()
        await page.keyboard.press("Enter")
        await expect(row).to_have_attribute("aria-expanded", "true")
        # In a test every span carries one service name; a change of service is the next test's.
        await expect(lines(page).first).to_contain_text("tool search")
        await expect(lines(page).first).to_contain_text("Core")
        await expect(lines(page).filter(has_text=re.compile(r"^\s*Search\b"))).to_have_count(1)
        await page.keyboard.press("Enter")
        await expect(tree(page)).to_have_count(0)
        await expect(row).to_have_attribute("aria-expanded", "false")
    finally:
        shutdown_tracing()


async def test_the_tree_shows_equal_steps_once(site, page):
    files = step("file", 700, service="groundly-rag", count=203, failed=2)
    other = step(
        "agent",
        500,
        step("child", 250, service="groundly-sandbox"),
        step("other", 100, service="my-service"),
        service="groundly-bridge",
    )
    served = step("POST /index", 800, files, service="groundly-rag")
    root = step("tool search", 1000, step("Index", 900, served, other))
    await answer(page, [made(0, tool="search", started_at=an_hour_ago())])
    await page.route(TRACE, lambda route: route.fulfill(json={"trace": root}))
    await page.goto(f"{site.url}/settings")
    await rows(page).get_by_role("button").click()
    # The service is named on the root and where it differs from the row it stands under.
    await expect(lines(page)).to_have_text(
        [
            "tool search Core 1.0 s",
            "Index 900 ms",
            "POST /index Reading and search 800 ms",
            "file \u00d7203 2 failed 700 ms",
            "agent Agent bridge 500 ms",
            "child Agent sandbox 250 ms",
            "other my-service 100 ms",
        ]
    )
    await expect(lines(page).get_by_text("2 failed")).to_have_class(re.compile("text-destructive"))
    bars = tree(page).locator("[data-bar]")
    assert await bars.evaluate_all("bars => bars.map(bar => bar.style.width)") == [
        "100%",
        "90%",
        "80%",
        "70%",
        "50%",
        "25%",
        "10%",
    ]
    await expect(tree(page).locator("[aria-hidden=true] [data-bar]")).to_have_count(7)


async def test_an_opened_call_stays_while_others_arrive(site, page):
    body = {
        "agents": [seen("claude-code")],
        "calls": [made(n, started_at=an_hour_ago()) for n in range(50)],
    }
    body["calls"][0] |= {"agent": "the-opened-one"}
    await page.route(ROUTE, lambda route: route.fulfill(json=body))
    await page.route(TRACE, lambda route: route.fulfill(json={"trace": step("tool list_subjects")}))
    await page.goto(f"{site.url}/settings")
    asked = reads(page, "/api/activity/0000000000000000/trace")
    opened = rows(page).filter(has_text="the-opened-one")
    await opened.get_by_role("button").click()
    await expect(lines(page)).to_have_count(1)

    body["calls"] = [made(n, started_at=an_hour_ago()) for n in range(100, 150)]
    await expect(rows(page)).to_have_count(11, timeout=8000)
    await expect(rows(page).last).to_contain_text("the-opened-one")
    await expect(lines(page)).to_have_count(1)
    # By keyboard it is still where the student is.
    await expect(opened.get_by_role("button")).to_be_focused()
    await show_all(page, body["calls"])
    await expect(rows(page)).to_have_count(51)
    await region(page).get_by_role("button", name="Show the newest 10").click()
    await expect(rows(page)).to_have_count(11)
    # Its tree was never mounted again, so it was read once.
    assert len(asked) == 1

    # Also when no call is kept at all.
    body["agents"], body["calls"] = [], []
    await expect(rows(page)).to_have_count(1, timeout=8000)
    await expect(lines(page)).to_have_count(1)
    await expect(region(page).get_by_text(NONE)).to_have_count(0)
    await opened.get_by_role("button").click()
    await expect(rows(page)).to_have_count(0)
    await expect(region(page).get_by_text(NONE)).to_be_visible()


async def test_a_call_whose_times_are_gone_says_so(site, page):
    kept = [True]

    async def times(route):
        if kept:
            await route.fulfill(json={"trace": step("tool list_subjects")})
        else:
            await route.fulfill(status=404, json={"detail": "that call isn't kept"})

    # Ended just now: a 404 doesn't wait for late steps.
    await answer(page, [made(0)])
    await page.route(TRACE, times)
    await page.goto(f"{site.url}/settings")
    await rows(page).get_by_role("button").click()
    await expect(lines(page)).to_have_count(1)
    kept.clear()
    # Gone by the next read: the row stays.
    await expect(rows(page).get_by_text(NO_TIMES)).to_be_visible(timeout=5000)
    await expect(tree(page)).to_have_count(0)
    await expect(region(page).get_by_role("alert")).to_have_count(0)
    await expect(rows(page)).to_have_count(1)


async def test_a_calls_tree_that_cant_be_read_keeps_its_message(site, page):
    cause = "traces.db is damaged or in use and can't be read"
    await answer(page, [made(0)])
    await page.route(TRACE, lambda route: route.fulfill(status=409, json={"detail": cause}))
    await page.goto(f"{site.url}/settings")
    await rows(page).get_by_role("button").click()
    alert = rows(page).get_by_role("alert")
    await expect(alert).to_have_text(cause)
    said = await alert.element_handle()
    async with page.expect_response(TRACE, timeout=8000):
        pass
    assert await said.evaluate("element => element.isConnected")
    await expect(rows(page).get_by_text("Loading")).to_have_count(0)
    await expect(rows(page).get_by_text(NO_TIMES)).to_have_count(0)


async def test_a_tree_and_the_calls_fit_a_phone(site, page):
    long = "n" * 64
    node = step(long, 1, count=203, failed=2, service=long)
    for depth in range(5):
        service = ("groundly-server", "groundly-rag")[depth % 2]
        node = step(long, 2 + depth, node, count=203, failed=2, service=service)
    await page.set_viewport_size({"width": 375, "height": 800})
    await answer(
        page,
        [made(0, agent="a" * 64, tool="search", subject="b" * 64, count=8)],
        [seen("a" * 64)],
    )
    await page.route(TRACE, lambda route: route.fulfill(json={"trace": node}))
    await page.goto(f"{site.url}/settings")
    await rows(page).get_by_role("button").click()
    await expect(lines(page)).to_have_count(6)
    assert await no_sideways_scrolling(page)
