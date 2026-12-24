"""The Research page: the two demos, the pinned scene and the charts."""

import json
from pathlib import Path

import pytest
from playwright.async_api import expect

from tests.website.scenes import lines_while_scrolling
from tests.website.test_study import COMMANDS, tab_to

RECORDED = json.loads(
    (Path(__file__).parents[2] / "website" / "recorded" / "research.json").read_text("utf-8")
)
LINES = [line for _, line in RECORDED["pipeline"]["beats"]]
SEARCHES = ["Keywords (BM25)", "Meaning (dense)", "Weighted terms (sparse)"]


@pytest.fixture
async def research(page, site):
    await page.goto(site + "research.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    return page


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def listed(page, number):
    return page.locator(f'#order [data-page="{number}"]')


async def test_each_mistake_shows_its_scores(research):
    buttons = research.locator("#faults button")
    await expect(buttons).to_have_text([mistake["name"] for mistake in RECORDED["ocr"]])
    await expect(button(research, "Misread letters")).to_have_attribute("aria-pressed", "true")
    for mistake in RECORDED["ocr"]:
        await button(research, mistake["name"]).click()
        await expect(research.locator('#faults [aria-pressed="true"]')).to_have_text(
            [mistake["name"]]
        )
        await expect(research.locator("#scores .met b")).to_have_text(mistake["scores"])
        await expect(research.locator("#page mark")).to_have_text(mistake["page"])
        await expect(research.locator("#got mark")).to_have_text(mistake["got"])
        await expect(research.locator("#verdict")).to_have_text(mistake["why"])


async def switch(page, locator, on):
    if (await locator.get_attribute("aria-pressed") == "true") != on:
        await locator.click()


async def test_every_combination_of_searches(research):
    assert len(RECORDED["ranks"]) == 14
    for case in RECORDED["ranks"]:
        searches = [button(research, name) for name in SEARCHES]
        # On first: the only search left on can't be switched off.
        for on in (True, False):
            for locator, wanted in zip(searches, case["searches"], strict=True):
                if wanted is on:
                    await switch(research, locator, wanted)
        await switch(research, button(research, "Rerank"), case["rerank"])
        await expect(research.locator("#won")).to_have_text(case["won"])
        await expect(research.locator("#why")).to_have_text(case["why"])
        await expect(research.locator("#order button span:nth-child(3)")).to_have_text(
            [worth for _, worth in case["order"]]
        )
        order = await research.locator("#order button").evaluate_all(
            "all => all.map((button) => Number(button.dataset.page))"
        )
        assert order == [number for number, _ in case["order"]]
        for locator, locked in zip(searches, case["locked"], strict=True):
            await expect(locator).to_be_enabled(enabled=not locked)
        await expect(research.locator("#chart")).to_have_attribute("aria-label", case["chart"])


async def test_a_page_can_be_followed(research):
    await listed(research, 33).click()
    await expect(listed(research, 33)).to_have_attribute("aria-pressed", "true")
    await expect(listed(research, 33)).to_be_focused()
    await research.locator('#chart [data-page="12"] text').first.click()
    await expect(listed(research, 12)).to_have_attribute("aria-pressed", "true")
    await expect(listed(research, 33)).to_have_attribute("aria-pressed", "false")

    meaning, terms = (button(research, name) for name in SEARCHES[1:])
    await button(research, SEARCHES[0]).focus()
    await tab_to(research, meaning)
    await research.keyboard.press("Enter")
    await expect(meaning).to_have_attribute("aria-pressed", "false")
    await research.keyboard.press("Space")
    await expect(meaning).to_have_attribute("aria-pressed", "true")
    await tab_to(research, terms)
    await tab_to(research, button(research, "Rerank"))
    await research.keyboard.press("Space")
    await expect(button(research, "Rerank")).to_have_attribute("aria-pressed", "false")
    first = research.locator("#order button").first
    await tab_to(research, first)
    await research.keyboard.press("Enter")
    await expect(first).to_have_attribute("aria-pressed", "true")
    await expect(first).to_be_focused()

    await button(research, "No mistakes").focus()
    await tab_to(research, button(research, "Invented sentence"))
    await research.keyboard.press("Enter")
    await expect(button(research, "Invented sentence")).to_have_attribute("aria-pressed", "true")


async def test_the_scene_tells_its_nine_lines(research):
    assert len(LINES) == 9
    assert await lines_while_scrolling(research, "pipeline") == LINES


async def listed_in_full(page):
    """All nine lines of the scene take room on the page: a clipped list counts as visible."""
    lines = page.locator("#pipeline .beats li")
    await expect(lines).to_have_text(LINES)
    for line in await lines.all():
        await expect(line).to_be_visible()
    box = await page.locator("#pipeline .beats").bounding_box()
    assert box["height"] > 100
    assert box["width"] > 100
    await expect(page.locator("#pipeline .beat")).to_be_hidden()


async def test_reduced_motion_lists_the_scene(open_page, site):
    page = await open_page(reduced_motion="reduce")
    await page.goto(site + "research.html")
    await listed_in_full(page)
    pin = page.locator("#pipeline .pin")
    assert await pin.evaluate("(pin) => getComputedStyle(pin).position") == "static"


async def test_the_page_reads_without_javascript(open_page, site):
    page = await open_page(java_script_enabled=False)
    await page.goto(site + "research.html")
    await listed_in_full(page)
    for text in ("Reciprocal rank fusion (RRF)", "0.840", "11 of 350 passed"):
        await expect(page.get_by_text(text).first).to_be_visible()
    await expect(page.locator(".tally > div")).to_have_text(["6better", "37the same", "7worse"])
    await expect(page.locator(".tally")).to_be_visible()
    await expect(page.locator("#cmds code")).to_have_text(COMMANDS)
    for command in await page.locator("#cmds code").all():
        await expect(command).to_be_visible()


async def test_charts_follow_the_window(open_page, site):
    page = await open_page(viewport={"width": 1000, "height": 900})
    await page.goto(site + "research.html")
    fits = """() => ['chart', 'funnel', 'moves', 'interval'].every((id) => {
      const svg = document.getElementById(id);
      return Number(svg.getAttribute('viewBox')?.split(' ')[2]) === svg.clientWidth;
    })"""
    await page.wait_for_function(fits)
    before = await page.locator("#chart").get_attribute("viewBox")
    await page.set_viewport_size({"width": 800, "height": 900})
    await page.wait_for_function(fits)
    assert await page.locator("#chart").get_attribute("viewBox") != before


@pytest.mark.parametrize("width", [1440, 375])
async def test_a_link_to_a_section_lands_on_it(open_page, site, width):
    page = await open_page(viewport={"width": width, "height": 900})
    await page.goto(site + "research.html#results")
    await page.evaluate("document.fonts.ready.then(() => true)")
    await page.wait_for_timeout(500)
    top = await page.locator("#results").evaluate("(node) => node.getBoundingClientRect().top")
    assert top == pytest.approx(84, abs=4)


async def test_the_paper_link_is_hidden(research):
    await expect(research.locator("#paper")).to_have_count(1)
    await expect(research.locator("#paper")).to_be_hidden()


async def test_the_sentences_about_the_measurements_read_as_before(research):
    body = research.locator("body")
    for sentence in (
        "Times are from one 200-file course on a 16 GB M1 Pro, December 2026, median of three runs.",
        (
            "pages counted in November 2026. Nearly all the picture-only pages come from one scanned "
            "course."
        ),
        (
            "Three vision-language models (MinerU, PaddleOCR-VL and Granite-Docling) took 13 to 42 "
            "times as long as Docling on digital pages, and two of them invented text or got stuck "
            "repeating it."
        ),
        (
            "Searching by meaning alone put the exact page in the top eight most often. Rereading the "
            "12 best candidates moved the right page higher in the list, and it takes most of the "
            "search time."
        ),
        (
            "Term lookup was made faster between the second and third rows. All of this comes from "
            "one course on one 16 GB M1 Pro, in December 2026. Two queries"
        ),
        "Query 3 moved only for the exact page. The interval",
        "before it saves a topic map or a question an agent wrote.",
    ):
        await expect(body).to_contain_text(sentence)


async def test_the_card_calls_the_times_no_proof_of_a_faster_splitter(research):
    await expect(research.locator("#compare .verdict")).to_have_text("A tie on ranking.")
    await expect(research.locator("#compare .card")).to_contain_text(
        "took 241 s, so they don’t show that either splitter is faster."
    )


async def test_a_new_ocr_engine_has_four_conditions(research):
    conditions = research.locator("#ocr .bar li")
    await expect(conditions).to_have_count(4)
    await expect(conditions.last).to_contain_text("without Apple Silicon")


async def test_the_options_not_built_yet_are_marked_planned(research):
    planned = research.locator("td").filter(has=research.locator(".planned"))
    await expect(planned).to_have_text(
        [
            "Planned Granite-Docling, MinerU2.5",
            "Fixed size. Planned Where the topic changes",
            "Planned A second method",
            "Granite-Docling Planned",
            "MinerU2.5 Planned",
        ]
    )


async def test_a_short_answer_comes_before_the_scene(research):
    short = research.locator("#short")
    assert await short.evaluate(
        "(node) => node.nextElementSibling === document.getElementById('pipeline')"
    )
    links = await short.locator("a").evaluate_all(
        "all => all.map((link) => link.getAttribute('href'))"
    )
    assert links == ["#results", "#compare", "#pipeline", "#ocr", "#ranking"]
    for link in links:
        await expect(research.locator(link)).to_have_count(1)
    await expect(short).to_contain_text("was a tie")
    await expect(short.locator("h3", has_text="Still open")).to_have_count(1)
    await expect(short).to_contain_text("hasn’t been counted")


@pytest.mark.parametrize("size", [(1440, 900), (390, 844)])
async def test_the_short_answer_fits_one_screen(open_page, site, size):
    page = await open_page(viewport={"width": size[0], "height": size[1]})
    await page.goto(site + "research.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    reads = await page.locator("#short > .in").evaluate("(node) => node.offsetHeight")
    assert reads <= size[1] - 84  # what the top bar leaves


async def test_the_sum_is_read_as_a_sentence(research):
    sentence = "One over 60 plus 2, plus one over 60 plus 1, plus one over 60 plus 2, equals 0.0487"
    await expect(research.get_by_role("img", name=sentence, exact=True)).to_be_visible()
    # Chromium keeps an image's text in its tree, so the figures are hidden from it.
    await expect(research.locator(".eq > :not([aria-hidden='true'])")).to_have_count(0)
