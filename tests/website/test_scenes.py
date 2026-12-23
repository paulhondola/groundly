"""The pinned scenes on every kind of screen: what is drawn, what is said and the way past."""

from itertools import pairwise

import pytest
from playwright.async_api import expect

from tests.website.scenes import (
    FRAMES,
    NOTE_LABELS,
    SPAN,
    labels_while_scrolling,
    lines_while_scrolling,
)

SCENES = {"engineering.html": ["board", "run"], "research.html": ["pipeline"]}
# A phone held upright with its toolbar showing, a laptop's low window, and a phone held sideways.
PINNED = [(360, 560), (375, 553), (390, 664), (1280, 600)]
UNPINNED = [(320, 256), (320, 568), (844, 390)]


def size(width, height):
    return {"width": width, "height": height}


async def is_pinned(page, scene):
    pin = page.locator(f"#{scene} .pin")
    return await pin.evaluate("(pin) => getComputedStyle(pin).position") == "sticky"


def faults(frame):
    """The labels one frame cuts at the canvas's edge or prints over each other."""
    labels = [label for label in frame["labels"] if label["alpha"] >= 0.1]
    for i, one in enumerate(labels):
        if (
            min(one["left"], one["top"]) < 0
            or one["right"] > frame["width"]
            or one["bottom"] > frame["height"]
        ):
            yield f"{one['text']} is cut"
        for other in labels[i + 1 :]:
            if min(one["right"], other["right"]) > max(one["left"], other["left"]) and min(
                one["bottom"], other["bottom"]
            ) > max(one["top"], other["top"]):
                yield f"{one['text']} meets {other['text']}"


@pytest.mark.parametrize("screen", PINNED + UNPINNED, ids=lambda screen: "x".join(map(str, screen)))
@pytest.mark.parametrize("address", SCENES)
async def test_every_label_is_whole_and_readable(open_page, site, address, screen):
    page = await open_page(viewport=size(*screen))
    await page.add_init_script(NOTE_LABELS)
    await page.goto(site + address)
    await page.evaluate("document.fonts.ready.then(() => true)")
    for scene in SCENES[address]:
        frames = await labels_while_scrolling(page, scene)
        assert {fault for frame in frames for fault in faults(frame)} == set()
        drawn = [{(one["text"], one["alpha"]) for one in frame["labels"]} for frame in frames]
        assert all(drawn)
        # A label that isn't fading is there to be read: from 0.55 it reaches 4.5:1.
        resting = {label for before, after in pairwise(drawn) for label in before & after}
        assert {(text, alpha) for text, alpha in resting if alpha < 0.55} == set()


async def test_a_low_phone_tells_every_line_beside_a_steady_drawing(open_page, site):
    page = await open_page(viewport=size(375, 553))
    await page.add_init_script(NOTE_LABELS)
    for address, scenes in SCENES.items():
        await page.goto(site + address)
        for scene in scenes:
            assert await is_pinned(page, scene)
            listed = await page.locator(f"#{scene} .beats li").all_text_contents()
            assert await lines_while_scrolling(page, scene) == listed
            frames = await labels_while_scrolling(page, scene)
            assert len({frame["height"] for frame in frames}) == 1


@pytest.mark.parametrize("screen", UNPINNED, ids=lambda screen: "x".join(map(str, screen)))
async def test_a_screen_too_small_for_a_scene_lists_it(open_page, site, screen):
    page = await open_page(viewport=size(*screen))
    for address, scenes in SCENES.items():
        await page.goto(site + address)
        for scene in scenes:
            assert not await is_pinned(page, scene)
            box = await page.locator(f"#{scene} canvas").bounding_box()
            assert box["height"] == 520
            box = await page.locator(f"#{scene} .beats").bounding_box()
            assert min(box["width"], box["height"]) > 200
            await expect(page.locator(f"#{scene} .beat")).to_be_hidden()
            await expect(page.locator(f"#{scene} .way")).to_be_hidden()


# The heights a phone has with its toolbar showing and hidden.
@pytest.mark.parametrize(
    "width,low,high",
    [(360, 560, 660), (375, 553, 650), (390, 664, 764), (320, 460, 548), (844, 340, 390)],
)
@pytest.mark.parametrize("scene", ["board", "run"])
async def test_a_phones_toolbar_leaves_the_visitor_in_the_scene(
    open_page, site, scene, width, low, high
):
    page = await open_page(viewport=size(width, low))
    await page.goto(site + "engineering.html")
    start, end = await page.evaluate(SPAN, scene)
    await page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", (start + end) / 2)
    pinned = await is_pinned(page, scene)
    for height in (high, low):
        await page.set_viewport_size(size(width, height))
        await page.evaluate(FRAMES)
        assert await is_pinned(page, scene) == pinned
        middle = "() => document.elementFromPoint(innerWidth / 2, innerHeight / 2)"
        seen = await page.evaluate(f"({middle})().closest('section').id")
        assert seen == scene


@pytest.mark.parametrize("screen", [(1440, 900), (390, 664)], ids=["wide", "phone"])
async def test_a_scene_shows_its_place_and_a_way_past(open_page, site, screen):
    page = await open_page(viewport=size(*screen))
    await page.goto(site + "engineering.html#board")
    place = page.locator("#board .way span[aria-hidden=true]")
    await expect(place).to_have_text("1 of 9")
    start, end = await page.evaluate(SPAN, "board")
    middle = start + (end - start) * 0.5
    await page.evaluate("(y) => scrollTo({ top: y, behavior: 'instant' })", middle)
    await expect(place).to_have_text("5 of 9")

    skip = page.get_by_role("link", name="Skip the scene “Four ways in, one core.”")
    await expect(skip).to_be_in_viewport(ratio=1)
    box = await skip.bounding_box()
    assert box["height"] >= 24
    await skip.press("Enter")
    # The scene has gone behind the top bar, but for a little of its empty edge.
    bar = (await page.locator("header").first.bounding_box())["height"]
    await page.wait_for_function(
        """(bar) => {
          const { bottom } = document.getElementById("board").getBoundingClientRect();
          return bottom >= bar && bottom < bar + 24;
        }""",
        arg=bar,
    )
    await page.keyboard.press("Tab")
    assert await page.evaluate("!document.querySelector('#board').contains(document.activeElement)")
