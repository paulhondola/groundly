"""The picker under every button that starts a run: agent, model and effort, in Chromium on the
committed build, with every part real but the agent."""

import asyncio
import json
import re

import pytest
from groundly_bridge.codex import ADAPTER_VERSION, INSTALL
from groundly_bridge.profiles import Unavailable
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    MARKUP,
    VELVET,
    ask,
    draft,
    index,
    map_course,
    open_topic,
    panel_of,
    take,
    tree,
)
from tests.browser.test_appearance import REFUSED
from tests.browser.test_runs import (
    AGENTS,
    RAN,
    create,
    open_panel,
    strip,
    unavailable,
)
from tests.integration.test_runs import _mapped
from tests.runs import run_core

MODELS = [
    {"id": "opus", "name": "Opus", "efforts": [["low", "Low"], ["high", "High"]]},
    {"id": "sonnet", "name": "Sonnet", "efforts": [["high", "High"]]},
    {"id": "haiku", "name": "Haiku"},
]
OPTIONS = "**/api/runs/agents/claude/options*"
RUNS = "**/api/subjects/*/runs"
OPUS = {"id": "opus", "label": "Opus"}
HIGH = {"id": "high", "label": "High"}
GONE = {"id": "gone", "label": "Gone"}


def picker(page: Page):
    return page.get_by_role("button", name=re.compile(r"^Agent(:|$)"))


def panel(page: Page):
    return page.get_by_role("group", name="Agent, model and effort")


def select(page: Page, name: str):
    return panel(page).get_by_role("combobox", name=name)


async def said(page: Page, choice: str) -> None:
    await expect(picker(page)).to_have_accessible_name(f"Agent: {choice}")


async def seed(page: Page, value: object) -> None:
    """Store a choice as an earlier visit left it, once: the page may then drop it."""
    await page.evaluate("v => localStorage.setItem('groundly:agent', v)", json.dumps(value))
    await page.reload()


def stored(model: dict | None = None, effort: dict | None = None) -> dict:
    return {"agent": "claude", "model": model, "effort": effort}


async def ready(rc, page: Page, models: list = MODELS) -> None:
    """The map page of an indexed course, with an agent that offers these models."""
    rc.script(models=models)
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()


async def start(page: Page) -> tuple[dict, dict]:
    """Click the map button; what was sent, and the job."""
    async with page.expect_response(RUNS) as answer:
        await create(page).click()
    response = await answer.value
    assert response.status == 202, await response.text()
    return response.request.post_data_json, await response.json()


async def runs(rc) -> list[dict]:
    return [j for j in (await rc.client.get("/api/jobs")).json()["jobs"] if j["run"]]


async def test_a_choice_starts_the_run(run_site, page):
    rc = run_site
    await ready(rc, page)
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    await select(page, "Effort").select_option("high")
    await said(page, "Fake Claude · Opus · High")

    body, job = await start(page)

    assert (body["agent"], body["model"], body["effort"]) == ("claude", "opus", "high")
    await rc.finished(job["id"])
    assert rc.seen["config"] == [["model", "opus"], ["effort", "high"], ["mode", "default"]]


async def test_opening_a_course_reads_no_options(run_site, page):
    read: list[str] = []
    page.on("request", lambda r: read.append(r.url) if "/options" in r.url else None)
    await ready(run_site, page)
    await said(page, "Fake Claude · Default")
    await page.wait_for_timeout(1000)
    assert read == []

    await picker(page).click()

    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)
    assert len(read) == 1


async def test_the_choice_is_kept_and_shared(run_site, page):
    rc = run_site
    await rc.course("other")
    await ready(rc, page)
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    await select(page, "Effort").select_option("high")

    await page.reload()
    await said(page, "Fake Claude · Opus · High")
    await page.goto(f"{rc.url}/s/other")

    await expect(create(page, "other")).to_be_visible()
    await said(page, "Fake Claude · Opus · High")


@pytest.mark.parametrize("how", ["opened", "clicked", "clicked-open"])
async def test_a_model_no_longer_offered_is_named(run_site, page, how):
    rc = run_site
    await ready(rc, page)
    if how == "clicked-open":
        await picker(page).click()
        await select(page, "Model").select_option("haiku")
        # The adapter changes, and another tab has Core read it: this panel still lists Haiku.
        rc.script(models=MODELS[:2])
        r = await rc.client.get("/api/runs/agents/claude/options", params={"refresh": True})
        assert r.status_code == 200, r.text
        words = "Fake Claude · Haiku"
        await create(page).click()
    else:
        await seed(page, stored(GONE, HIGH))
        words = "Fake Claude · Gone · High"
        await said(page, words)
        await (picker(page) if how == "opened" else create(page)).click()

    await expect(page.get_by_role("alert")).to_have_text(
        f"{words} is no longer offered. The agent's default is chosen.", timeout=RAN
    )
    await said(page, "Fake Claude · Default")
    assert await runs(rc) == []
    if how == "clicked-open":
        await expect(select(page, "Model").locator("option")).to_have_text(
            ["Agent's default", "Opus", "Sonnet"]
        )

    body, _job = await start(page)
    assert body["model"] is None and body["effort"] is None
    await expect(page.get_by_role("alert")).to_have_count(0)


async def test_an_agent_no_longer_listed_is_named(run_site, page):
    await ready(run_site, page)
    await seed(page, stored(OPUS) | {"agent": "gone"})

    await expect(page.get_by_role("alert")).to_have_text(
        "gone · Opus is no longer offered. The agent's default is chosen."
    )
    await said(page, "Fake Claude · Default")


async def test_an_agent_with_no_model_option_offers_the_default_alone(run_site, page):
    await ready(run_site, page, [])
    await picker(page).click()
    await expect(panel(page).get_by_role("status")).to_have_count(0, timeout=RAN)

    await expect(select(page, "Model").locator("option")).to_have_text(["Agent's default"])
    await expect(select(page, "Effort")).to_have_count(0)
    body, _job = await start(page)
    assert body["model"] is None


async def test_a_model_under_a_new_name_takes_it(run_site, page):
    await ready(run_site, page)
    await seed(
        page, stored({"id": "opus", "label": "Old name"}, {"id": "high", "label": "Old effort"})
    )
    await picker(page).click()
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)

    await said(page, "Fake Claude · Opus · High")
    await expect(page.get_by_role("alert")).to_have_count(0)
    await page.reload()
    await said(page, "Fake Claude · Opus · High")


async def test_an_unread_list_keeps_the_default_working(run_site, page):
    cause = "the bridge could not read the agent's models"
    await ready(run_site, page)
    await page.route(OPTIONS, lambda route: route.fulfill(status=503, json={"detail": cause}))
    await seed(page, stored(OPUS))
    await picker(page).click()

    await expect(panel(page)).to_contain_text(cause)
    await expect(panel(page)).to_contain_text("Agent's default still works.")
    await said(page, "Fake Claude · Opus")

    await select(page, "Model").select_option("")
    body, _job = await start(page)
    assert body["model"] is None


async def test_the_efforts_follow_the_model(run_site, page):
    rc = run_site
    await ready(rc, page)
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    await select(page, "Effort").select_option("high")

    await select(page, "Model").select_option("sonnet")
    await expect(select(page, "Effort")).to_have_value("high")
    await said(page, "Fake Claude · Sonnet · High")

    await select(page, "Model").select_option("haiku")
    await expect(select(page, "Effort")).to_have_count(0)
    await said(page, "Fake Claude · Haiku")
    body, job = await start(page)
    assert (body["model"], body["effort"]) == ("haiku", None)
    await rc.finished(job["id"])
    assert rc.seen["config"] == [["model", "haiku"], ["mode", "default"]]


async def test_while_the_list_is_read_the_default_starts(run_site, page):
    rc = run_site
    await ready(rc, page)
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.route(OPTIONS, held)
    await seed(page, stored(OPUS))
    await picker(page).click()
    await expect(panel(page).get_by_role("status")).to_have_text("Reading what Fake Claude offers…")
    await expect(select(page, "Model").locator("option")).to_have_text(["Agent's default", "Opus"])
    await expect(select(page, "Model")).to_have_value("opus")

    await select(page, "Model").select_option("")
    body, job = await start(page)

    assert body["model"] is None
    release.set()
    await rc.finished(job["id"])
    assert rc.seen["config"] == [["mode", "default"]]


async def test_a_choice_made_while_a_click_waits_stays(run_site, page):
    await ready(run_site, page)
    release = asyncio.Event()
    refusal = {"detail": "Fake Claude no longer offers that", "code": "choice_not_offered"}

    async def held(route):
        await release.wait()
        await route.fulfill(status=409, json=refusal)

    await page.route(RUNS, held)
    await seed(page, stored(OPUS))
    await picker(page).click()
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)
    await create(page).click()
    await select(page, "Model").select_option("haiku")
    release.set()

    await expect(page.get_by_role("alert")).to_have_text(refusal["detail"])
    await said(page, "Fake Claude · Haiku")


async def test_refresh_finds_a_new_adapter(run_site, page):
    gone = unavailable("Claude Code needs its adapter", "npm install -g the-adapter")
    await page.route(AGENTS, lambda route: route.fulfill(json=gone))
    rc = run_site
    rc.script(models=MODELS)
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    await expect(panel(page).get_by_role("radio", name="Claude")).to_be_disabled()
    await expect(panel(page)).to_contain_text("npm install -g the-adapter")
    await page.evaluate("window.kept = true")

    await page.unroute(AGENTS)
    refresh = panel(page).get_by_role("button", name="Refresh")
    await refresh.click()

    await expect(create(page)).to_be_visible(timeout=RAN)
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)
    await expect(refresh).to_be_focused()
    assert await page.evaluate("window.kept") is True


async def test_refresh_keeps_its_place_while_unread_agents_are_read_again(run_site, page):
    broken = {"status": 503, "json": {"detail": "the agent bridge isn't answering"}}
    await page.route(AGENTS, lambda route: route.fulfill(**broken))
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.unroute(AGENTS)
    await page.route(AGENTS, held)
    refresh = panel(page).get_by_role("button", name="Refresh")
    await refresh.click()
    await expect(refresh).to_have_attribute("aria-disabled", "true")
    await expect(panel(page).get_by_role("status")).to_have_text("Refreshing agents…")
    await page.wait_for_timeout(500)
    await expect(refresh).to_be_focused()
    release.set()

    await expect(create(page)).to_be_visible(timeout=RAN)
    await expect(panel(page).get_by_role("status")).to_have_count(0, timeout=RAN)
    await expect(refresh).to_be_focused()


async def test_refresh_says_the_list_is_being_read(run_site, page):
    rc = run_site
    await ready(rc, page, MODELS[:2])
    await picker(page).click()
    await expect(select(page, "Model").locator("option")).to_have_text(
        ["Agent's default", "Opus", "Sonnet"], timeout=RAN
    )
    await expect(panel(page).get_by_role("status")).to_have_count(0)

    rc.script(models=MODELS)
    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.route(OPTIONS, held)
    refresh = panel(page).get_by_role("button", name="Refresh")
    await refresh.click()

    await expect(panel(page).get_by_role("status")).to_have_text("Reading what Fake Claude offers…")
    await expect(refresh).to_have_accessible_name("Refresh")
    await expect(refresh).to_have_attribute("aria-disabled", "true")
    await expect(refresh).to_be_focused()

    release.set()
    await expect(panel(page).get_by_role("status")).to_have_count(0, timeout=RAN)
    await expect(refresh).to_have_attribute("aria-disabled", "false")
    await expect(refresh).to_be_focused()
    await expect(select(page, "Model").locator("option")).to_have_text(
        ["Agent's default", "Opus", "Sonnet", "Haiku"]
    )


async def test_refresh_says_the_list_is_being_read_after_an_error(run_site, page):
    cause = "the bridge could not read the agent's models"
    rc = run_site
    await ready(rc, page)
    await page.route(OPTIONS, lambda route: route.fulfill(status=503, json={"detail": cause}))
    await picker(page).click()
    await expect(panel(page)).to_contain_text(cause)
    await expect(panel(page).get_by_role("status")).to_have_count(0)

    release = asyncio.Event()

    async def held(route):
        await release.wait()
        await route.continue_()

    await page.unroute(OPTIONS)
    await page.route(OPTIONS, held)
    refresh = panel(page).get_by_role("button", name="Refresh")
    await refresh.click()

    await expect(panel(page).get_by_role("status")).to_have_text("Reading what Fake Claude offers…")
    await expect(panel(page)).to_contain_text(cause)
    await expect(refresh).to_have_attribute("aria-disabled", "true")
    await expect(refresh).to_be_focused()

    release.set()
    await expect(panel(page).get_by_role("status")).to_have_count(0, timeout=RAN)
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)


async def test_every_place_says_why_no_run_can_start(site, page):
    cause, command = "Claude Code needs its adapter", "npm install -g the-adapter"
    gone = unavailable(cause, command)
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{VELVET}\n"})
    await index(site, "other", **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER), draft(VELVET))
    asked_topic = (await tree(site))[0]["id"]
    await ask(site, LEDGER, asked_topic, "open")
    attempt = await take(site, asked_topic)
    await page.route(AGENTS, lambda route: route.fulfill(json=gone))

    async def says_why() -> None:
        await expect(picker(page)).to_be_visible()
        await expect(page.get_by_text(cause).first).to_be_visible()
        await expect(page.get_by_text(command).first).to_be_visible()
        await picker(page).click()
        await expect(panel(page).get_by_role("radio", name="Claude")).to_be_disabled()
        await expect(panel(page)).to_contain_text(cause)
        await expect(panel(page)).to_contain_text(command)

    await page.goto(f"{site.url}/s/other")
    await says_why()
    for topic in await tree(site):
        await page.goto(f"{site.url}/s/demo")
        await open_topic(page, topic["title"])
        await says_why()
    await page.goto(f"{site.url}/s/demo?tab=practice")
    await says_why()
    await page.goto(f"{site.url}/s/demo/attempts/{attempt}")
    await says_why()


async def tab_to(page: Page, target) -> None:
    for _ in range(10):
        await page.keyboard.press("Tab")
        if await target.evaluate("node => node === document.activeElement"):
            return
    raise AssertionError("Tab never reached it")


async def test_the_picker_works_by_keyboard(run_site, page):
    rc = run_site
    await ready(rc, page)
    await picker(page).focus()
    await expect(picker(page)).to_have_attribute("aria-expanded", "false")
    await page.keyboard.press("Enter")
    await expect(picker(page)).to_have_attribute("aria-expanded", "true")
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)

    await tab_to(page, select(page, "Model"))
    await page.keyboard.type("Opus")
    await tab_to(page, select(page, "Effort"))
    await page.keyboard.type("High")
    await said(page, "Fake Claude · Opus · High")
    await page.keyboard.press("Escape")

    await expect(panel(page)).to_have_count(0)
    await expect(picker(page)).to_have_attribute("aria-expanded", "false")
    await expect(picker(page)).to_be_focused()


@pytest.mark.parametrize("width", [1280, 390])
async def test_escape_in_the_topic_panel_closes_the_picker_only(run_site, page, width):
    rc = run_site
    await page.set_viewport_size({"width": width, "height": 800})
    rc.script(models=MODELS)
    await _mapped(rc)
    name = await open_panel(page, rc)
    holder = panel_of(page) if width > 1000 else page.get_by_role("dialog", name=name)
    await picker(page).focus()
    await page.keyboard.press("Enter")
    await expect(select(page, "Model").locator("option")).to_have_count(4, timeout=RAN)
    await tab_to(page, select(page, "Model"))

    await page.keyboard.press("Escape")

    await expect(panel(page)).to_have_count(0)
    await expect(picker(page)).to_be_focused()
    await expect(holder).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(holder).to_have_count(0)


# Nothing but the page's own width, or a box that hides what hangs out, may cut a part off.
OUTSIDE = """() => [...document.querySelectorAll("[data-run-host] *")].filter((node) => {
    const box = node.getBoundingClientRect();
    return box.width > 0 && !node.matches("option, .sr-only")
        && (box.left < 0 || box.right > innerWidth + 0.5
            || (node.matches("button, p") && node.scrollWidth > node.clientWidth + 1));
}).map((node) => node.outerHTML.slice(0, 120))"""


async def test_the_picker_fits_a_small_phone(run_site, page):
    rc = run_site
    await page.set_viewport_size({"width": 320, "height": 640})
    long = {"id": "long", "label": "M" * 100}
    effort = {"id": "long", "label": "E" * 100}
    rc.script(
        models=[{"id": "long", "name": long["label"], "efforts": [["long", effort["label"]]]}]
    )
    await _mapped(rc)
    await rc.course("other")
    await page.goto(f"{rc.url}/s/other")
    await seed(page, stored(long, effort))

    async def fits() -> None:
        await picker(page).click()
        await expect(select(page, "Model")).to_have_value("long", timeout=RAN)
        await expect(panel(page).get_by_role("status")).to_have_count(0, timeout=RAN)
        assert await page.evaluate(OUTSIDE) == []
        assert await page.evaluate("document.documentElement.scrollWidth") <= 320

    await fits()
    name = await open_panel(page, rc)
    await fits()
    sheet = page.get_by_role("dialog", name=name)
    assert await sheet.evaluate("node => node.scrollWidth <= node.clientWidth")


LIMIT = "Codex's limit can't be read"


@pytest.fixture
async def codex_site(request, tmp_path, cached_models):
    """A Core that offers Codex beside Claude; an indirect parameter is why Claude is missing."""
    missing = getattr(request, "param", None)
    async with run_core(tmp_path, cached_models, codex={}, missing=missing) as core:
        yield core


def agent_radio(page: Page, label: str):
    return panel(page).get_by_role("radio", name=label)


async def test_codex_is_picked_beside_claude(codex_site, page):
    rc = codex_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    await expect(agent_radio(page, "Fake Claude")).to_be_checked()
    await agent_radio(page, "Fake Codex").check()
    await said(page, "Fake Codex · Default")
    await expect(
        page.get_by_text("This uses your Fake Codex account and sends course text to Fake Codex.")
    ).to_be_visible()

    body, job = await start(page)

    assert body["agent"] == "codex"
    await rc.finished(job["id"])
    await expect(strip(page)).to_contain_text(re.compile(r"\bCodex\b"), timeout=RAN)
    await page.goto(f"{rc.url}/settings")
    activity = page.get_by_role("region", name="Jobs")
    await expect(activity).to_contain_text(re.compile(r"\bCodex\b"))


@pytest.mark.parametrize(
    "codex_site", [Unavailable("Claude Code needs its adapter")], indirect=True
)
async def test_codex_alone_can_be_picked(codex_site, page):
    rc = codex_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    await expect(agent_radio(page, "Fake Claude")).to_be_disabled()
    await expect(panel(page)).to_contain_text("Claude Code needs its adapter")
    await agent_radio(page, "Fake Codex").check()

    body, job = await start(page)

    assert body["agent"] == "codex"
    assert (await rc.finished(job["id"]))["run"]["agent"] == "codex"


def both(codex: dict) -> dict:
    """Core's list with Claude available and Codex as given."""
    claude = {"id": "claude", "label": "Claude", "available": True, "cause": None}
    return {
        "agents": [
            claude | {"install_command": None},
            {"id": "codex", "label": "Codex"} | codex,
        ]
    }


UNTESTED = {
    "available": False,
    "cause": f"Groundly was tested with codex-acp {ADAPTER_VERSION}, "
    "and another version is installed",
    "install_command": INSTALL,
}


async def whole(page: Page, target) -> None:
    await expect(target).to_be_visible()
    assert await page.evaluate(OUTSIDE) == []
    assert await page.evaluate("document.documentElement.scrollWidth") <= 320


async def test_an_untested_codex_shows_its_command(run_site, page):
    await page.set_viewport_size({"width": 320, "height": 640})
    await page.route(AGENTS, lambda route: route.fulfill(json=both(UNTESTED)))
    await ready(run_site, page)
    await picker(page).click()

    await expect(agent_radio(page, "Codex")).to_be_disabled()
    await expect(panel(page)).to_contain_text(UNTESTED["cause"])
    await whole(page, panel(page).get_by_text(INSTALL))


async def test_codexs_limit_shows(codex_site, page):
    rc = codex_site
    await page.set_viewport_size({"width": 320, "height": 640})
    for agent, pool_id, used in (("claude", "plan", 40), ("codex", "codex", 7)):
        meter = {"meterId": "m", "usedPercent": used, "window": "P7D"}
        quota = {"pools": [{"poolId": pool_id, "state": "available", "meters": [meter]}]}
        rc.script(agent=agent, quota=quota)
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await picker(page).click()
    await expect(agent_radio(page, "Fake Claude")).to_be_checked()
    await expect(panel(page)).to_contain_text("Weekly limit: 40% used", timeout=RAN)

    await agent_radio(page, "Fake Codex").check()

    line = panel(page).get_by_text("Weekly limit: 7% used", exact=True)
    await expect(line).to_be_visible(timeout=RAN)
    await whole(page, line)
    await expect(panel(page)).not_to_contain_text("40% used")
    body, job = await start(page)
    assert body["agent"] == "codex"
    await rc.finished(job["id"])


async def test_an_unavailable_codex_has_no_limit_sentence(run_site, page):
    await page.route(AGENTS, lambda route: route.fulfill(json=both(UNTESTED)))
    await ready(run_site, page)
    await seed(page, stored() | {"agent": "codex"})
    await picker(page).click()

    await expect(panel(page)).to_contain_text(UNTESTED["cause"])
    await expect(panel(page)).not_to_contain_text(LIMIT)


async def test_a_label_with_markup_is_text(run_site, page):
    rc = run_site
    dialogs: list[object] = []
    page.on("dialog", dialogs.append)
    await ready(rc, page, [{"id": "m", "name": MARKUP, "efforts": [["e", MARKUP]]}])
    await picker(page).click()
    await select(page, "Model").select_option("m")
    await select(page, "Effort").select_option("e")

    await expect(select(page, "Model").locator("option").last).to_have_text(MARKUP)
    await said(page, f"Fake Claude · {MARKUP} · {MARKUP}")
    await seed(page, stored({"id": "gone", "label": MARKUP}))
    await picker(page).click()
    await expect(page.get_by_role("alert")).to_contain_text(MARKUP, timeout=RAN)

    await expect(page.locator("[data-run-host]").locator("img, b")).to_have_count(0)
    assert dialogs == [] and await page.evaluate("window.hacked") is None


async def test_a_browser_without_storage_still_picks(run_site, page):
    await page.add_init_script(REFUSED)
    await ready(run_site, page)
    await said(page, "Fake Claude · Default")
    await picker(page).click()
    await select(page, "Model").select_option("opus")
    await said(page, "Fake Claude · Opus")

    body, job = await start(page)

    assert body["model"] == "opus"
    await run_site.finished(job["id"])
    await page.reload()
    await said(page, "Fake Claude · Default")


async def test_stored_text_that_is_no_choice_counts_as_none(run_site, page):
    await ready(run_site, page)
    await seed(page, {"agent": 3})

    await said(page, "Fake Claude · Default")
    body, _job = await start(page)
    assert body["model"] is None
