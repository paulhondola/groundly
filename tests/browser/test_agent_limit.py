"""The agent's limit in the picker, in Chromium on the committed build, with every part real but
the agent."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from playwright.async_api import Page, expect

from tests.browser.course import MARKUP
from tests.browser.test_agent_picker import (
    MODELS,
    OPTIONS,
    OUTSIDE,
    RUNS,
    agent_radio,
    codex_site,  # noqa: F401 - the fixture
    panel,
    picker,
    runs,
    said,
    select,
    start,
    whole,
)
from tests.browser.test_runs import RAN, create, strip

USAGE = "**/api/runs/agents/*/usage"
NOW = datetime.now(UTC).replace(second=0, microsecond=0)
LATER = NOW + timedelta(days=3)
CANT = "Fake Claude's limit can't be read"
READING = "Reading Fake Claude's limit…"


def meter(percent: float, window: str = "PT5H", resets: datetime | None = LATER) -> dict:
    found = {"meterId": window, "usedPercent": percent, "window": window}
    return found | ({"resetsAt": resets.isoformat()} if resets else {})


def pool(*meters: dict, id: str = "plan", state: str = "available", **rest: object) -> dict:
    return {"poolId": id, "state": state, "meters": list(meters), **rest}


def at(moment: datetime, zone: ZoneInfo | None = None) -> str:
    """As the page writes a reset time: today as a time, another day with its date."""
    local, today = moment.astimezone(zone), datetime.now(UTC).astimezone(zone).date()
    return f"{local:%H:%M}" if local.date() == today else f"{local.day} {local:%b}, {local:%H:%M}"


def limit(page: Page):
    return panel(page).get_by_role("group", name="Limit")


def lines(page: Page):
    return limit(page).get_by_role("paragraph")


async def opened(rc, page: Page, *pools: dict, models: list = MODELS, **change: object) -> None:
    """The picker, open on an agent with these pools."""
    await offering(rc, page, {"pools": list(pools)}, models, **change)
    await picker(page).click()


async def offering(rc, page: Page, quota: dict | None, models: list = MODELS, **change) -> None:
    rc.script(models=models, **change, **({} if quota is None else {"quota": quota}))
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()


async def test_each_unpaid_meter_shows(run_site, page):
    zone = ZoneInfo("Pacific/Kiritimati")  # never this computer's, so the browser's own shows
    context = await page.context.browser.new_context(timezone_id=zone.key)
    page = await context.new_page()
    paid = pool(
        meter(12) | {"used": 7.5, "limit": 60, "unit": "USD"},
        id="extra_usage",
        label="Extra usage",
    )
    # Taken now, not at import: the bridge drops a reset time that has passed.
    soon = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=10)
    await opened(
        run_site,
        page,
        pool(meter(12.7, "PT5H", soon), meter(100, "P7D"), meter(40, "P30D", None)),
        pool(meter(63, "P7D"), id="seven_day_opus", label="Opus weekly"),
        paid,
    )

    await expect(lines(page)).to_have_text(
        [
            f"5-hour limit: 12% used · resets {at(soon, zone)}",
            f"Weekly limit: 100% used · resets {at(LATER, zone)}",
            "30-day limit: 40% used",
            f"Opus · Weekly limit: 63% used · resets {at(LATER, zone)}",
        ],
        timeout=RAN,
    )
    bars = limit(page).locator("[aria-hidden=true] > *")
    assert await bars.evaluate_all("all => all.map((bar) => bar.style.width)") == [
        "12%",
        "100%",
        "40%",
        "63%",
    ]
    colors = await bars.evaluate_all("all => all.map((b) => getComputedStyle(b).backgroundColor)")
    assert colors[0] == colors[2] == colors[3] != colors[1]
    text = await panel(page).inner_text()
    assert not re.search("Extra|Paid|USD|7[.,]5|60", text.replace(at(soon, zone), ""))
    await context.close()


async def test_a_click_at_the_limit_says_when_it_resets(run_site, page):
    rc = run_site
    full = pool(meter(100), state="exhausted")
    await offering(rc, page, {"pools": [full]})
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/usage") else None)
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    # The reading's own line: the wait for it is one paragraph too.
    await expect(lines(page)).to_contain_text(["5-hour limit: 100% used"], timeout=RAN)
    assert len(asked) == 1

    await create(page).click()

    local = LATER.astimezone()
    await expect(page.get_by_role("alert")).to_have_text(
        f"Fake Claude's 5-hour limit is reached. "
        f"It resets on {local.day} {local:%B} at {local:%H:%M}.",
        timeout=RAN,
    )
    await said(page, "Fake Claude · Opus")
    await expect(create(page)).to_be_enabled()
    assert await runs(rc) == []
    # The refusal shows the page is behind: the limit is read again.
    async with asyncio.timeout(10):
        while len(asked) < 2:
            await asyncio.sleep(0.02)


async def test_a_models_limit_leaves_the_others(run_site, page):
    rc = run_site
    await opened(
        rc, page, pool(meter(100, "P7D"), id="seven_day_opus", label="Opus weekly"), pool(meter(1))
    )
    await select(page, "Model").select_option("opus")

    await create(page).click()
    await expect(page.get_by_role("alert")).to_contain_text(
        "limit for Opus is reached", timeout=RAN
    )
    assert await runs(rc) == []

    await select(page, "Model").select_option("sonnet")
    body, job = await start(page)
    assert body["model"] == "sonnet"
    await rc.finished(job["id"])


async def test_an_older_adapter_shows_its_update(run_site, page):
    rc = run_site
    await offering(rc, page, None)
    await picker(page).click()

    await expect(lines(page).first).to_have_text(CANT, timeout=RAN)
    await expect(limit(page)).to_contain_text("Update its adapter to see it:")
    await expect(limit(page).locator("code")).to_have_text("npm install -g the-adapter")
    _body, job = await start(page)
    await rc.finished(job["id"])


@pytest.mark.parametrize(
    "quota", [{"error": {"code": -32603}}, {"pools": []}, 503], ids=["error", "empty", "503"]
)
async def test_an_unread_limit_says_so(run_site, page, quota):
    if quota == 503:
        await page.route(
            USAGE, lambda route: route.fulfill(status=503, json={"detail": "SECRET-DETAIL"})
        )
    await offering(run_site, page, {"pools": []} if quota == 503 else quota)
    await picker(page).click()

    await expect(lines(page)).to_have_text([CANT], timeout=RAN)
    await expect(panel(page)).not_to_contain_text("SECRET-DETAIL")
    await expect(limit(page).locator("code")).to_have_count(0)


async def test_a_slow_limit_says_so_after_ten_seconds(codex_site, page):  # noqa: F811
    rc = codex_site
    rc.script(models=MODELS, quota={"pools": [pool(meter(40))]})
    rc.script(agent="codex", quota={"pools": [pool(meter(40), id="codex")]})
    await rc.course()
    await page.clock.install()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    asked, release = [], asyncio.Event()

    async def held(route):
        asked.append(route.request.url)
        await release.wait()
        await route.continue_()

    await page.route(USAGE, held)
    await page.clock.pause_at(datetime.now() + timedelta(minutes=1))
    await picker(page).click()
    await expect(lines(page)).to_have_text([READING])
    await expect(panel(page).get_by_role("status")).to_have_count(1)  # the models', not this one
    passed = 0

    async def run_for(milliseconds: int) -> None:
        nonlocal passed
        await page.clock.run_for(milliseconds)
        passed += milliseconds

    async with asyncio.timeout(30):
        while not asked:  # the models' answer reaches the page through a timer of its own
            await run_for(50)
            await asyncio.sleep(0.05)
    await run_for(9000 - passed)
    await expect(lines(page)).to_have_text([READING])
    await run_for(1000)
    await expect(lines(page)).to_have_text([CANT])

    # Another agent's wait is its own.
    await agent_radio(page, "Fake Codex").check()
    await expect(lines(page)).to_have_text(["Reading Fake Codex's limit…"])
    await run_for(9000)
    await expect(lines(page)).to_have_text(["Reading Fake Codex's limit…"])
    await run_for(1000)
    await expect(lines(page)).to_have_text(["Fake Codex's limit can't be read"])

    release.set()
    await page.clock.resume()
    await expect(lines(page)).to_have_text(
        [f"5-hour limit: 40% used · resets {at(LATER)}"], timeout=RAN
    )


async def test_the_wait_for_the_models_counts(run_site, page):
    rc = run_site
    rc.script(models=MODELS, quota={"pools": [pool(meter(40))]})
    await rc.course()
    await page.clock.install()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/usage") else None)
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.route(OPTIONS, held)
    await page.clock.pause_at(datetime.now() + timedelta(minutes=1))
    await picker(page).click()
    await expect(lines(page)).to_have_text([READING])
    await page.clock.run_for(9000)
    await expect(lines(page)).to_have_text([READING])
    await page.clock.run_for(1000)
    await expect(lines(page)).to_have_text([CANT])
    assert asked == []

    release.set()
    await page.clock.resume()
    await expect(lines(page)).to_have_text(
        [f"5-hour limit: 40% used · resets {at(LATER)}"], timeout=RAN
    )


@pytest.mark.parametrize(
    ("found", "shown"),
    [
        (
            pool(meter(97), meter(40, "P7D"), state="exhausted"),
            ["Limit reached", "5-hour limit: 97% used", "Weekly limit: 40% used"],
        ),
        (pool(state="exhausted"), ["Limit reached"]),
        (pool(meter(100), state="exhausted"), ["5-hour limit: 100% used"]),
        (
            pool(state="exhausted", id="seven_day_opus", label="Opus weekly"),
            ["Opus · Limit reached"],
        ),
    ],
    ids=["above its meters", "alone", "with a full meter", "one model's"],
)
async def test_an_exhausted_pool_shows_it_above_its_meters(run_site, page, found, shown):
    await opened(run_site, page, found)

    await expect(lines(page)).to_have_text(
        [line if "Limit reached" in line else f"{line} · resets {at(LATER)}" for line in shown],
        timeout=RAN,
    )


async def test_a_pool_without_an_offered_model_is_another_model(run_site, page):
    rc = run_site
    zephyr = pool(
        meter(100, "P7D"), id="seven_day_zephyr", label="Zephyr weekly", state="exhausted"
    )
    await opened(rc, page, zephyr)

    await expect(lines(page)).to_have_text(
        [f"Another model · Weekly limit: 100% used · resets {at(LATER)}"], timeout=RAN
    )
    await expect(page.locator("body")).not_to_contain_text(re.compile("zephyr", re.IGNORECASE))
    await select(page, "Model").select_option("opus")
    _body, job = await start(page)
    await rc.finished(job["id"])


async def test_ninety_nine_point_nine_is_not_full(run_site, page):
    await opened(run_site, page, pool(meter(99.9)))

    await expect(lines(page)).to_have_text(
        [f"5-hour limit: 99% used · resets {at(LATER)}"], timeout=RAN
    )


async def test_the_limit_is_read_only_with_the_panel_open(run_site, page):
    rc = run_site
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/usage") else None)
    await offering(rc, page, {"pools": [pool(meter(40))]})
    await page.wait_for_timeout(1000)
    assert asked == []

    await picker(page).click()
    await expect(lines(page)).to_contain_text(["40% used"], timeout=RAN)
    assert len(asked) == 1

    # Opened again, the models come first again; what was read stays on screen meanwhile.
    await picker(page).click()
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.route(OPTIONS, held)
    await picker(page).click()
    await expect(lines(page)).to_contain_text(["40% used"])
    await page.wait_for_timeout(1000)
    assert len(asked) == 1
    release.set()
    async with asyncio.timeout(30):
        while len(asked) < 2:
            await asyncio.sleep(0.02)
    await page.unroute(OPTIONS)
    await page.wait_for_timeout(1000)
    assert len(asked) == 2

    # Refresh reads it again, and doesn't wait for it.
    unanswered = asyncio.Event()

    async def never(route):
        await unanswered.wait()
        await route.continue_()

    await page.route(USAGE, never)
    refresh = panel(page).get_by_role("button", name="Refresh")
    await refresh.click()
    async with asyncio.timeout(30):
        while len(asked) < 3:
            await asyncio.sleep(0.02)
    await expect(refresh).to_have_attribute("aria-disabled", "false", timeout=RAN)
    await expect(panel(page).get_by_role("status")).to_have_count(0)
    unanswered.set()


async def test_a_refused_click_does_not_wait_for_the_limit(run_site, page):
    await offering(run_site, page, {"pools": [pool(meter(40))]})
    await picker(page).click()
    await expect(lines(page)).to_contain_text(["40% used"], timeout=RAN)
    release = asyncio.Event()

    async def never(route):
        await release.wait()
        await route.continue_()

    await page.route(USAGE, never)
    await page.route(
        RUNS, lambda route: route.fulfill(status=409, json={"detail": "refused", "code": "x"})
    )
    await create(page).click()

    await expect(page.get_by_role("alert")).to_have_text("refused")
    release.set()


@pytest.mark.parametrize("refused", [False, True], ids=["starts", "refused"])
async def test_a_slow_click_says_it_checks_the_limit(run_site, page, refused):
    rc = run_site
    await page.set_viewport_size({"width": 320, "height": 640})
    rc.script(models=MODELS, quota={"pools": [pool(meter(40))]})
    await rc.course()
    await page.clock.install()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        if refused:
            await route.fulfill(status=409, json={"detail": "refused", "code": "x"})
        else:
            await route.continue_()

    await page.route(RUNS, held)
    await page.clock.pause_at(datetime.now() + timedelta(minutes=1))
    await create(page).click()
    # In the live region that is there before the click, so a screen reader says it.
    said_by_it = strip(page).get_by_text("Checking Fake Claude's limit…")
    await page.clock.run_for(900)
    await expect(said_by_it).to_have_count(0)
    await page.clock.run_for(100)
    await whole(page, said_by_it)

    release.set()
    await page.clock.resume()
    await expect(said_by_it).to_have_count(0, timeout=RAN)
    if refused:
        await expect(page.get_by_role("alert")).to_have_text("refused")
    else:
        (job,) = await runs(rc)
        await rc.finished(job["id"])


@pytest.mark.parametrize("change", ["model", "effort", "agent"])
async def test_a_refusal_goes_with_the_choice_it_answered(codex_site, page, change):  # noqa: F811
    rc = codex_site
    rc.script(models=MODELS)
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    release = asyncio.Event()
    release.set()

    async def refuse(route):
        await release.wait()
        await route.fulfill(status=409, json={"detail": "refused", "code": "x"})

    await page.route(RUNS, refuse)
    alert = page.get_by_role("alert")
    await create(page).click()
    await expect(alert).to_have_text("refused")

    if change == "agent":
        await agent_radio(page, "Fake Codex").check()
    else:
        name, value = ("Model", "sonnet") if change == "model" else ("Effort", "low")
        await select(page, name).select_option(value)
    await expect(alert).to_have_count(0)

    # A choice made while the click waits doesn't hide the answer to it.
    release.clear()
    async with page.expect_request(RUNS):
        await create(page).click()
    await agent_radio(page, "Fake Claude").check()
    await select(page, "Model").select_option("haiku")
    release.set()
    await expect(alert).to_have_text("refused")


@pytest.mark.parametrize(
    ("code", "said_so"),
    [("x", "refused"), ("choice_not_offered", "is no longer offered")],
    ids=["refusal", "lost choice"],
)
async def test_a_refused_click_shows_in_a_low_window(run_site, page, code, said_so):
    await page.set_viewport_size({"width": 1280, "height": 640})
    meters = (meter(100), meter(40, "P7D"), meter(5, "P30D"))
    await opened(run_site, page, pool(*meters))
    await expect(limit(page)).to_contain_text("100% used", timeout=RAN)
    await select(page, "Model").select_option("opus")
    await expect(limit(page)).to_contain_text("100% used", timeout=RAN)
    await page.route(
        RUNS, lambda route: route.fulfill(status=409, json={"detail": "refused", "code": code})
    )
    await create(page).click()

    alert = page.get_by_role("alert")
    await expect(alert).to_contain_text(said_so)
    await expect(alert).to_be_in_viewport(ratio=1)


async def test_a_label_with_markup_is_text(run_site, page):
    dialogs: list[object] = []
    page.on("dialog", dialogs.append)
    await opened(
        run_site,
        page,
        pool(meter(40, "P7D"), id="seven_day_m", label=MARKUP),
        models=[{"id": "m", "name": MARKUP}],
    )

    await expect(lines(page)).to_have_text(
        [f"{MARKUP} · Weekly limit: 40% used · resets {at(LATER)}"], timeout=RAN
    )
    await expect(limit(page).locator("img, b")).to_have_count(0)
    assert dialogs == [] and await page.evaluate("window.hacked") is None


@pytest.mark.parametrize("old", [False, True], ids=["longest label", "command"])
async def test_the_limit_fits_a_small_phone(run_site, page, old):
    await page.set_viewport_size({"width": 320, "height": 640})
    long = "M" * 100
    quota = {"pools": [pool(meter(40, "P30D"), id="seven_day_m", label=long)]}
    await offering(run_site, page, None if old else quota, [{"id": "long", "name": long}])
    await picker(page).click()
    await expect(limit(page)).to_contain_text(CANT if old else f"{long} · 30-day", timeout=RAN)

    await whole(page, limit(page))
    assert await page.evaluate(OUTSIDE) == []


async def test_codex_and_claude_keep_their_own(codex_site, page):  # noqa: F811
    rc = codex_site
    rc.script(models=MODELS, quota={"pools": [pool(meter(40))]})
    rc.script(agent="codex", quota={"pools": [pool(meter(7, "P7D"), id="codex")]})
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/codex/usage") else None)
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.route("**/api/runs/agents/codex/options*", held)
    await picker(page).click()
    await expect(lines(page)).to_contain_text(["5-hour limit: 40% used"], timeout=RAN)

    # A newly chosen agent's models come first too.
    await agent_radio(page, "Fake Codex").check()

    await page.wait_for_timeout(1000)
    assert asked == []
    release.set()
    await expect(lines(page)).to_contain_text(["Weekly limit: 7% used"], timeout=RAN)
    assert len(asked) == 1
    await expect(lines(page)).to_have_count(1)
