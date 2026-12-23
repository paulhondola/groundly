"""The Engineering page: its two pinned scenes, the modules, the code excerpt and the tables."""

import json
from pathlib import Path

import pytest
from playwright.async_api import expect

from tests.website.scenes import lines_while_scrolling
from tests.website.test_study import COMMANDS, tab_to

RECORDED = json.loads(
    (Path(__file__).parents[2] / "website" / "recorded" / "engineering.json").read_text("utf-8")
)
LINES = {name: [line for _, line in scene["beats"]] for name, scene in RECORDED.items()}
MODULES = [
    "subjects",
    "indexing",
    "retrieval",
    "jobs",
    "grounding",
    "runs",
    "practice",
    "sharing",
    "system",
]


@pytest.fixture
async def engineering(page, site):
    await page.goto(site + "engineering.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    return page


async def test_the_parts_not_built_yet_are_marked_planned(engineering):
    marked = engineering.locator("#modules .mods li").filter(has=engineering.locator(".planned"))
    await expect(marked.locator("b")).to_have_text(["runs", "sharing"])
    await expect(engineering.locator("#board-planned")).to_have_text(
        "Planned The phone, the runs and sharing modules, the agent bridge, the sandbox and the "
        "memory service."
    )
    await expect(engineering.locator("#run h2")).to_have_text(
        "An agent that never holds the key. Planned"
    )
    for row in ("The agent Planned", "Sandbox Planned"):
        await expect(engineering.get_by_role("cell", name=row, exact=True)).to_be_visible()


async def test_both_scenes_tell_their_lines(engineering):
    assert [len(LINES["board"]), len(LINES["run"])] == [9, 11]
    for name, lines in LINES.items():
        assert await lines_while_scrolling(engineering, name) == lines


async def listed_in_full(page):
    """All twenty lines take room on the page: a clipped list counts as visible."""
    for name, lines in LINES.items():
        listed = page.locator(f"#{name} .beats li")
        await expect(listed).to_have_text(lines)
        for line in await listed.all():
            await expect(line).to_be_visible()
        box = await page.locator(f"#{name} .beats").bounding_box()
        assert box["height"] > 100
        assert box["width"] > 100
        await expect(page.locator(f"#{name} .beat")).to_be_hidden()


async def reads_in_full(page):
    await listed_in_full(page)
    await expect(page.locator("#modules .mods b")).to_have_text(MODULES)
    for module in await page.locator("#modules .mods li").all():
        await expect(module).to_be_visible()
    await expect(page.locator("#modules pre")).to_contain_text("Core module layers")
    await expect(page.locator("#modules pre")).to_be_visible()
    for name, rows in (("flexible", 4), ("stack", 10)):
        await expect(page.locator(f"#{name} table")).to_be_visible()
        await expect(page.locator(f"#{name} tbody tr")).to_have_count(rows)


async def test_reduced_motion_lists_both_scenes(open_page, site):
    page = await open_page(reduced_motion="reduce")
    await page.goto(site + "engineering.html")
    await reads_in_full(page)
    for name in LINES:
        pin = page.locator(f"#{name} .pin")
        assert await pin.evaluate("(pin) => getComputedStyle(pin).position") == "static"


async def test_the_page_reads_without_javascript(open_page, site):
    page = await open_page(java_script_enabled=False)
    await page.goto(site + "engineering.html")
    await reads_in_full(page)
    await expect(page.locator("#cmds code")).to_have_text(COMMANDS)
    for command in await page.locator("#cmds code").all():
        await expect(command).to_be_visible()


async def test_the_code_excerpt_can_be_scrolled_from_the_keyboard(engineering):
    # From the top bar, so that only real Tab presses reach the excerpt.
    await engineering.locator("header .gh").focus()
    await tab_to(engineering, engineering.locator("#modules pre"))
