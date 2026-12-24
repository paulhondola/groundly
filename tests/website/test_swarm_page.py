"""The catalogue of swarm objects, at /swarm."""

import pytest
from playwright.async_api import expect

from tests.website.scenes import DRAWN

NAMES = [
    "Orb",
    "Book",
    "Ranked rows",
    "Plug",
    "Topic map",
    "Question mark",
    "Check mark",
    "Dome",
    "Joined boxes",
    "Play button",
    "Phone and orb",
    "One book, many",
    "Pipeline",
    "Scanned page",
    "Memory",
]
PICTURE = "(canvas) => canvas.toDataURL()"


async def picture(page, canvas):
    """What a canvas shows, once the swarm has drawn on it."""
    await canvas.scroll_into_view_if_needed()
    await page.wait_for_function(DRAWN, arg=await canvas.element_handle())
    return await canvas.evaluate(PICTURE)


async def changes(page, canvas, before):
    await page.wait_for_function(
        "([canvas, before]) => canvas.toDataURL() !== before",
        arg=[await canvas.element_handle(), before],
    )


async def test_every_object_can_be_picked(page, site):
    await page.goto(site + "swarm.html")
    buttons = page.get_by_role("group", name="Object").get_by_role("button")
    await expect(buttons).to_have_text(NAMES)
    pressed = page.locator("#pick [aria-pressed=true]")
    await expect(pressed).to_have_text(["Orb"])
    await buttons.get_by_text("Book", exact=True).click()
    await expect(pressed).to_have_text(["Book"])
    await expect(page.locator("#name")).to_have_text("Index: book")
    await expect(page.locator("#says")).to_have_text(
        "groundly index apd ~/Courses/parallel-algorithms"
    )


async def test_the_agent_can_be_changed(open_page, site):
    page = await open_page(reduced_motion="reduce")  # so that only a choice changes the picture
    await page.goto(site + "swarm.html")
    stage = page.locator("#stage")
    objects = page.get_by_role("group", name="Object")
    agents = page.get_by_role("group", name="Agent drawn as")
    orb = await picture(page, stage)
    await expect(agents).to_have_count(0)
    await objects.get_by_role("button", name="Plug").click()
    await changes(page, stage, orb)
    plug = await stage.evaluate(PICTURE)
    await agents.get_by_role("button", name="Helper").click()
    await changes(page, stage, plug)
    await objects.get_by_role("button", name="Dome").click()
    await expect(agents.locator("[aria-pressed=true]")).to_have_text(["Helper"])


async def test_reduced_motion_starts_paused(open_page, site):
    page = await open_page(reduced_motion="reduce")
    await page.goto(site + "swarm.html")
    button = page.locator("#pause")
    await expect(button).to_have_text("Play motion")
    stage = page.locator("#stage")
    before = await picture(page, stage)
    await page.wait_for_timeout(300)
    assert await stage.evaluate(PICTURE) == before
    await button.click()
    await expect(button).to_have_text("Pause motion")
    await changes(page, stage, before)


@pytest.mark.parametrize("host", ["site", "subsite"])
async def test_search_engines_are_told_to_skip_it(request, page, host):
    await page.goto(request.getfixturevalue(host) + "swarm.html")
    await expect(page.locator('meta[name="robots"]')).to_have_attribute("content", "noindex")
