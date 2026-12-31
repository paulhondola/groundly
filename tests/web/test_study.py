"""The Study page: the practice question, the command block and the two scroll stories."""

import asyncio
import re

import pytest
from playwright.async_api import expect

from tests.web.scenes import DRAWN

RIGHT = "Handed out four at a time to whichever thread is free next"
WRONG = "Split into equal blocks, one per thread, before the loop starts"
WHY = (
    "A thread asks for four more iterations each time it finishes. A fixed rotation would be "
    "static scheduling with a chunk size of four."
)
UNMASTERED = "8 of the last 10 correct. Mastered at 9."
COMMANDS = [
    "uv tool install groundly",
    "groundly start",
    "groundly index my-course ~/path/to/folder",
    "claude mcp add --scope user groundly -- groundly mcp",
    "groundly skill install",
]
STORY = ".story canvas"
PICTURE = "(canvas) => canvas.toDataURL()"
# Where the middle of the lit pixels lies, as a fraction of the canvas's width.
MIDDLE = """(canvas) => {
  const { width, height } = canvas;
  const pixels = canvas.getContext("2d").getImageData(0, 0, width, height).data;
  let sum = 0, weight = 0;
  for (let i = 3; i < pixels.length; i += 4) {
    sum += (((i - 3) / 4) % width) * pixels[i];
    weight += pixels[i];
  }
  return weight ? sum / weight / width : -1;
}"""


@pytest.fixture
async def study(page, site):
    await page.goto(site + "index.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    return page


def contrast(one, other):
    """The WCAG contrast of two colours written as rgb(r, g, b)."""

    def light(colour):
        parts = [int(part) / 255 for part in re.findall(r"\d+", colour)[:3]]
        red, green, blue = [
            part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts
        ]
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    dark, bright = sorted((light(one), light(other)))
    return (bright + 0.05) / (dark + 0.05)


def check_button(page):
    return page.locator("#check")


async def test_a_right_answer_masters_the_topic(study):
    check = check_button(study)
    slide = study.locator("#slide")
    await expect(check).to_have_text("Submit answer")
    await expect(check).to_be_disabled()
    await expect(slide).to_be_hidden()
    await study.get_by_text(RIGHT).click()
    await expect(check).to_be_enabled()
    await check.click()
    await expect(study.locator("#say")).to_have_text(f"✓ Correct. {WHY}")
    await expect(study.locator(".opt.right")).to_have_count(1)
    await expect(study.locator(".opt").nth(1).locator(".mk")).to_have_text("✓ Right answer")
    await expect(study.locator(".mk")).to_have_count(1)
    await expect(study.locator("#mastery")).to_have_text("Mastered: 9 of the last 10 correct")
    await expect(study.locator("#ten i")).to_have_count(10)
    await expect(study.locator("#ten")).to_have_attribute(
        "aria-label", "Last ten answers, oldest first: 9 correct"
    )
    await expect(slide).to_be_visible()
    await expect(slide).to_contain_text("p. 35")
    await expect(check).to_have_text("Try again")
    await check.click()
    await expect(slide).to_be_hidden()
    await expect(study.locator("#say")).to_have_text("")
    await expect(study.locator("#field input:checked")).to_have_count(0)
    await expect(study.locator("#field input").first).to_be_focused()
    await expect(check).to_be_disabled()


async def test_a_wrong_answer_shows_the_right_one(study):
    await study.get_by_text(WRONG).click()
    await check_button(study).click()
    await expect(study.locator("#say")).to_contain_text("✕ Not quite.")
    await expect(study.locator(".opt").nth(1).locator(".mk")).to_have_text("✓ Right answer")
    await expect(study.locator(".mk")).to_have_count(1)
    await expect(study.locator("#mastery")).to_have_text(UNMASTERED)


async def test_trying_again_replaces_the_answer(study):
    """The strip holds nine past answers and one of the visitor's, however often they try."""
    check = check_button(study)
    for option, mastery in (
        (RIGHT, "Mastered: 9 of the last 10 correct"),
        (RIGHT, "Mastered: 9 of the last 10 correct"),
        (WRONG, UNMASTERED),
        (WRONG, UNMASTERED),
        (RIGHT, "Mastered: 9 of the last 10 correct"),
    ):
        await study.get_by_text(option).click()
        await check.click()
        await expect(study.locator("#mastery")).to_have_text(mastery)
        await expect(study.locator("#ten i")).to_have_count(10)
        await expect(study.locator("#ten .new")).to_have_count(1)
        await check.click()


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
@pytest.mark.parametrize("size", [(1440, 900), (844, 390), (390, 844), (320, 568)])
async def test_submitting_brings_the_verdict_into_view(open_page, site, size, motion):
    width, height = size
    page = await open_page(
        viewport={"width": width, "height": height},
        reduced_motion=motion,
    )
    await page.goto(site + "index.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    await expect(page.locator("html.settled")).to_have_count(1)
    await page.get_by_text(RIGHT).click()
    check = check_button(page)
    # The button stands at the lower edge, so what follows it is out of sight.
    await check.evaluate("(node) => node.scrollIntoView({ block: 'end', behavior: 'instant' })")
    await check.focus()
    before = await page.evaluate("scrollY")
    await page.keyboard.press("Enter")
    await expect(page.locator("#say")).to_contain_text("✓ Correct.")
    if motion == "reduce":
        # There at once: nothing glides.
        moved = await page.evaluate("scrollY")
        await page.wait_for_timeout(300)
        assert await page.evaluate("scrollY") == moved > before
    await expect(page.locator("#say")).to_be_in_viewport(ratio=1)
    await expect(check).to_be_focused()
    if width <= 900:
        await expect(page.locator("#slide h3")).to_be_in_viewport(ratio=0.9)


@pytest.mark.parametrize("size", [(1440, 900), (720, 450), (375, 553), (320, 256)])
async def test_a_retry_shows_the_question_again(open_page, site, size):
    page = await open_page(viewport={"width": size[0], "height": size[1]}, reduced_motion="reduce")
    await page.goto(site + "index.html")
    await page.evaluate("document.fonts.ready.then(() => true)")
    await page.get_by_text(RIGHT).click()
    check = check_button(page)
    await check.evaluate("(node) => node.scrollIntoView({ block: 'end', behavior: 'instant' })")
    bar = (await page.locator("header").first.bounding_box())["height"]
    await check.press("Enter")
    await expect(check).to_have_text("Try again")
    assert (await check.bounding_box())["y"] >= bar
    await check.press("Enter")
    await expect(page.locator("#o0")).to_be_focused()
    for part in ("legend", "#o0"):
        box = await page.locator(part).bounding_box()
        assert bar <= box["y"] and box["y"] + box["height"] <= size[1], part


async def test_the_slide_follows_the_verdict_on_a_narrow_screen(open_page, site):
    page = await open_page(viewport={"width": 900, "height": 900})
    await page.goto(site + "index.html")
    parts = "#check, #say, #slide, .topic"
    order = await page.eval_on_selector_all(parts, "all => all.map((e) => e.id || e.className)")
    assert [name.split()[0] for name in order] == ["check", "say", "slide", "topic"]
    await page.get_by_text(RIGHT).click()
    await check_button(page).click()
    tops = "all => all.map((e) => e.getBoundingClientRect().top)"
    narrow = await page.eval_on_selector_all(parts, tops)
    assert narrow == sorted(narrow)
    await page.set_viewport_size({"width": 901, "height": 900})
    # Read at one moment: the page may still be gliding to the verdict.
    say, slide, topic = await page.eval_on_selector_all(
        "#say, #slide, .topic", "all => all.map((e) => e.getBoundingClientRect().toJSON())"
    )
    assert slide["x"] > say["x"] + say["width"]
    assert slide["y"] < say["y"]
    # Mastery stays right under the verdict.
    assert topic["y"] - say["y"] - say["height"] == pytest.approx(24, abs=1)


async def test_multi_select_needs_both(study):
    await study.get_by_role("button", name="Multi-select").click()
    options = study.locator(".opt")
    await options.nth(1).click()
    await check_button(study).click()
    await expect(study.locator("#say")).to_contain_text("✕ Not quite.")
    await check_button(study).click()
    await options.nth(3).click()
    await options.nth(1).click()
    await check_button(study).click()
    await expect(study.locator("#say")).to_contain_text("✓ Correct.")
    await expect(study.locator(".mk")).to_have_count(2)


async def test_a_written_answer_waits_for_review(study):
    await study.get_by_role("button", name="Written").click()
    check = check_button(study)
    await expect(check).to_have_text("Submit answer")
    border, placeholder, opacity = await study.locator("#written").evaluate(
        """(field) => {
          const hint = getComputedStyle(field, "::placeholder");
          return [getComputedStyle(field).borderTopColor, hint.color, hint.opacity];
        }"""
    )
    page_colour = await study.evaluate("getComputedStyle(document.body).backgroundColor")
    assert contrast(border, page_colour) >= 3
    assert contrast(placeholder, page_colour) >= 4.5
    assert opacity == "1"
    answer = study.get_by_role("textbox", name="Your answer")
    await answer.fill("   ")
    await expect(check).to_be_disabled()
    await answer.fill("Fast threads take more.")
    await check.click()
    await expect(study.locator("#say")).to_have_text(
        re.compile(
            "^Waiting for your agent’s review. It won’t count towards mastery until then. "
            "Reference answer: A thread that finishes early"
        )
    )
    await expect(study.locator("#mastery")).to_have_text(UNMASTERED)


async def test_a_tab_starts_its_question_over(study):
    for tab in ("Single choice", "Multi-select"):
        for checked in (False, True):
            await study.get_by_role("button", name="Single choice").click()
            await study.get_by_text(RIGHT).click()
            if checked:
                await check_button(study).click()
            await study.get_by_role("button", name=tab).click()
            await expect(study.locator("#field input:checked")).to_have_count(0)
            await expect(study.locator("#say")).to_have_text("")
            await expect(study.locator("#slide")).to_be_hidden()
            await expect(study.locator("#wait")).to_be_visible()
            await expect(check_button(study)).to_be_disabled()


async def outlined(page):
    """Whether the focused button, or the row of the focused option, has a visible outline."""
    return await page.evaluate(
        """() => {
          const at = document.activeElement.closest("label") ?? document.activeElement;
          const style = getComputedStyle(at);
          return style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0;
        }"""
    )


async def tab_to(page, locator):
    for _ in range(20):
        await page.keyboard.press("Tab")
        if await locator.evaluate("(node) => node === document.activeElement"):
            assert await outlined(page)
            return
    raise AssertionError("Tab never reached it")


async def test_the_question_works_from_the_keyboard(study):
    single = study.get_by_role("button", name="Single choice")
    await single.focus()
    multi = study.get_by_role("button", name="Multi-select")
    await tab_to(study, multi)
    await study.keyboard.press("Enter")
    await expect(multi).to_have_attribute("aria-pressed", "true")
    await single.focus()
    await study.keyboard.press("Space")
    await expect(single).to_have_attribute("aria-pressed", "true")
    inputs = study.locator("#field input")
    await tab_to(study, inputs.first)
    await study.keyboard.press("ArrowDown")
    await expect(inputs.nth(1)).to_be_checked()
    assert await outlined(study)
    await tab_to(study, check_button(study))
    await study.keyboard.press("Enter")
    await expect(study.locator("#say")).to_contain_text("✓ Correct.")
    await expect(check_button(study)).to_have_text("Try again")
    await study.keyboard.press("Enter")
    await expect(inputs.first).to_be_focused()
    await expect(study.locator("#say")).to_have_text("")


async def test_an_answer_given_before_the_script_loads_counts(page, site):
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route("**/*.js", hold)
    await page.goto(site + "index.html", wait_until="commit")
    await page.get_by_text(RIGHT).click()
    release.set()
    await expect(check_button(page)).to_be_enabled()
    await expect(page.locator("#field input").nth(1)).to_be_checked()
    await check_button(page).click()
    await expect(page.locator("#say")).to_contain_text("✓ Correct.")


@pytest.mark.parametrize("clipboard", ["allowed", "refused", "missing"])
async def test_copy_falls_back_to_selecting(page, site, clipboard):
    if clipboard == "allowed":
        await page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    elif clipboard == "refused":
        await page.add_init_script(
            "navigator.clipboard.writeText = () => Promise.reject(new Error('no'))"
        )
    else:
        await page.add_init_script(
            "Object.defineProperty(navigator, 'clipboard', { value: undefined })"
        )
    await page.goto(site + "index.html")
    command = COMMANDS[2]
    button = page.get_by_role("button", name=f"Copy: {command}", exact=True)
    status = page.locator("#start [role=status]")
    await expect(status).to_have_text("")
    await status.evaluate(
        """(node) => {
          window.told = 0;
          const seen = (records) => (told += records.some((each) => each.addedNodes.length));
          new MutationObserver(seen).observe(node, { childList: true });
        }"""
    )
    await button.click()
    if clipboard == "allowed":
        await expect(button).to_have_text("Copied")
        assert await page.evaluate("navigator.clipboard.readText()") == command
    else:
        await expect(button).to_have_text("Selected")
        assert await page.evaluate("getSelection().toString()") == command
    said = "Copied" if clipboard == "allowed" else "Not copied. The command is selected"
    await expect(status).to_contain_text(said)
    told = await page.evaluate("told")
    # A screen reader speaks only when something is added, so the same words need a new node.
    await button.click()
    await page.wait_for_function("(before) => told > before", arg=told)
    await expect(status).to_contain_text(said)
    await expect(button).to_have_text("Copy")


async def moves(page, canvas):
    before = await canvas.evaluate(PICTURE)
    await page.wait_for_timeout(300)
    return await canvas.evaluate(PICTURE) != before


async def test_pause_stops_every_drawing(study):
    badge = study.locator("#badge")
    await badge.scroll_into_view_if_needed()
    assert await moves(study, badge)
    pauses = study.locator(".pause")
    await expect(pauses).to_have_text(["Pause motion", "Pause motion"])
    await pauses.first.click()
    await expect(pauses).to_have_text(["Play motion", "Play motion"])
    for index, canvas in enumerate(await study.locator(f"{STORY}, #badge").all()):
        await canvas.scroll_into_view_if_needed()
        await study.wait_for_timeout(400)
        assert not await moves(study, canvas), f"drawing {index} moves"


async def test_the_paused_badge_still_shows_mastery(study):
    await study.locator(".pause").first.click()
    await study.get_by_text(RIGHT).click()
    badge = study.locator("#badge")
    await badge.scroll_into_view_if_needed()
    await study.wait_for_timeout(300)
    question = await badge.evaluate(PICTURE)
    await check_button(study).click()
    await expect(study.locator("#mastery")).to_contain_text("Mastered: 9")
    await badge.scroll_into_view_if_needed()
    await study.wait_for_timeout(2500)  # the change of shape takes 1.3 s
    assert await badge.evaluate(PICTURE) != question
    assert not await moves(study, badge)


async def scrolled(page, fraction):
    """The first story's picture, that far between the places of its first two steps."""
    await page.evaluate(
        """(fraction) => {
          const [first, second] = document.querySelectorAll("#story .step");
          const top = (step) => step.getBoundingClientRect().top + scrollY;
          // The story starts under the top bar: its first step's place is the story's top.
          const at = top(first) + (top(second) - top(first)) * fraction;
          scrollTo({ top: at, behavior: "instant" });
        }""",
        fraction,
    )
    await page.wait_for_timeout(200)
    return await page.locator(STORY).first.evaluate(PICTURE)


async def test_the_dots_ease_to_the_scrolled_place(study):
    """While paused the dots don't turn, and a scroll event puts them exactly in place."""
    canvas = await study.query_selector(STORY)
    await study.wait_for_function(DRAWN, arg=canvas)  # the first place is taken without easing
    early, late = await study.evaluate(
        """async () => {
          const canvas = document.querySelector(".story canvas");
          const pause = document.querySelector(".pause");
          const [first, second] = document.querySelectorAll("#story .step");
          // A slow machine's three frames could last until the dots arrive, so each counts as 16 ms.
          let time = performance.now();
          performance.now = () => time;
          const frames = async () => {
            for (let i = 0; i < 3; i++, time += 16) await new Promise(requestAnimationFrame);
          };
          const scrollOn = async (steps) => {
            const step = second.getBoundingClientRect().top - first.getBoundingClientRect().top;
            const scrolled = new Promise((done) => addEventListener("scroll", done, { once: true }));
            scrollBy({ top: step * steps, behavior: "instant" });
            await scrolled;
            await frames();
          };
          // What is drawn when motion pauses, then the exact place.
          const compare = async () => {
            const now = canvas.toDataURL();
            pause.click();
            dispatchEvent(new Event("scroll"));
            await frames();
            const exact = canvas.toDataURL();
            pause.click();
            return now === exact;
          };
          // Pausing ends the dots' arrival, so that only the easing is left to measure.
          for (let i = 0; i < 2; i++) {
            pause.click();
            await frames();
          }
          await scrollOn(0.5);
          const early = await compare();
          delete performance.now;
          await scrollOn(-0.1);
          await new Promise((done) => setTimeout(done, 1500));
          return [early, await compare()];
        }"""
    )
    assert not early, "the dots jumped"
    assert late, "the dots stopped short"


async def test_reduced_motion_holds_the_dots_still(open_page, site):
    page = await open_page(reduced_motion="reduce")
    await page.goto(site + "index.html")
    await page.wait_for_timeout(300)
    canvases = page.locator("canvas")
    before = [await canvas.evaluate(PICTURE) for canvas in await canvases.all()]
    await page.wait_for_timeout(300)
    assert [await canvas.evaluate(PICTURE) for canvas in await canvases.all()] == before
    for pause in await page.locator(".pause").all():
        await expect(pause).to_be_hidden()
    start = await scrolled(page, 0)
    end = await scrolled(page, 1)
    assert start != end
    assert await scrolled(page, 0.49) == start
    assert await scrolled(page, 0.51) == end


async def entering(page, seen):
    """The second story's picture, with that share of the window filled by the story."""
    await page.evaluate(
        """(seen) => {
          const { top } = [...document.querySelectorAll(".story")].at(-1).getBoundingClientRect();
          scrollTo({ top: scrollY + top - (1 - seen) * innerHeight, behavior: "instant" });
        }""",
        seen,
    )
    await page.wait_for_timeout(200)
    return await page.locator(STORY).last.evaluate(PICTURE)


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
async def test_the_phone_forms_as_it_scrolls_in(open_page, site, motion):
    page = await open_page(reduced_motion=motion)
    await page.goto(site + "index.html")
    if motion == "no-preference":
        await page.locator(".pause").first.click()  # the dots don't turn, so pictures compare
    before, halfway, formed, filled = [await entering(page, seen) for seen in (0.1, 0.5, 0.85, 1)]
    assert before != formed == filled
    assert (halfway in (before, formed)) == (motion == "reduce")
    assert await entering(page, 0.1) == before


async def test_the_first_picture_fits_the_place(open_page, site):
    pictures = []
    for address in ("index.html", "index.html#index"):
        page = await open_page(reduced_motion="reduce")
        await page.goto(site + address)
        await page.wait_for_timeout(400)
        pictures.append(await page.locator(STORY).first.evaluate(PICTURE))
    assert pictures[0] != pictures[1]
    await page.evaluate("dispatchEvent(new Event('scroll'))")
    await page.wait_for_timeout(200)
    assert await page.locator(STORY).first.evaluate(PICTURE) == pictures[1]


async def test_crossing_900_px_moves_the_dots(open_page, site):
    page = await open_page(viewport={"width": 1000, "height": 900}, reduced_motion="reduce")
    await page.goto(site + "index.html#index")
    await page.wait_for_timeout(400)
    canvas = page.locator(STORY).first
    assert await canvas.evaluate(MIDDLE) == pytest.approx(0.73, abs=0.04)
    await page.set_viewport_size({"width": 800, "height": 900})
    await page.wait_for_timeout(400)
    assert await canvas.evaluate(MIDDLE) == pytest.approx(0.5, abs=0.04)


async def test_the_page_reads_without_javascript(open_page, site):
    page = await open_page(java_script_enabled=False)
    await page.goto(site + "index.html")
    await expect(page.locator("legend")).to_contain_text(
        "how are loop iterations given to threads?"
    )
    for text in (WRONG, RIGHT, "Dealt four at a time in a fixed rotation"):
        await expect(page.get_by_text(text)).to_be_visible()
    for command in COMMANDS:
        await expect(page.locator("#cmds code").get_by_text(command, exact=True)).to_be_visible()
    await expect(page.get_by_role("table")).to_be_visible()
    await expect(page.get_by_role("cell", name="Answers and mastery")).to_be_visible()
    slide = page.locator("#slide")
    await expect(slide).to_be_hidden()
    assert "it requests the next one" in (await slide.text_content())
    await expect(page.locator("noscript p")).to_be_visible()
    copies = page.locator("#cmds button")
    await expect(copies).to_have_count(len(COMMANDS))
    for copy in await copies.all():
        await expect(copy).to_be_hidden()


async def test_the_note_about_javascript_is_only_for_those_without(study):
    await expect(study.locator("noscript p")).to_be_hidden()


async def test_what_is_planned_and_what_leaves_the_computer(study):
    planned = study.locator(".copy h2").filter(has=study.locator(".planned"))
    await expect(planned).to_have_text(
        [
            "Planned Practise away from your desk.",
        ]
    )
    button = study.locator(".copy").filter(has_text="Start it with one button.")
    await expect(button).to_contain_text(
        "It works with Claude Code on macOS and Linux, and with Codex on macOS."
    )
    leaves = study.locator("td[data-l='Leaves?']")
    await expect(leaves).to_have_text(
        [
            (
                "The passages your agent looks up, if it uses a cloud model, and any course file "
                "you share. Planned Any backup you make"
            ),
            (
                "What your agent asks to read, and any course file you share. "
                "Planned Any backup you make"
            ),
            (
                "What your agent reads when you ask it for questions, a test, grading or a report. "
                "Planned Any backup you make"
            ),
            "Groundly never asks for a key or an account",
        ]
    )


async def test_the_commands_say_which_version_they_install(study):
    await expect(study.locator("#start")).to_contain_text("These commands install version 1.9.")


async def test_the_start_block_says_what_is_needed_and_what_comes_next(study):
    start = study.locator("#start")
    for text in (
        "a terminal",
        "2.7 GB",
        "2.3 GB",
        "in plain letters, digits, - and _",
        "“map my-course”",
        "http://127.0.0.1:8765/",
    ):
        await expect(start).to_contain_text(text)
    await expect(start.get_by_role("link", name="uv", exact=True)).to_be_visible()
    await expect(start.get_by_role("link", name="GitHub")).to_have_attribute(
        "href", "https://github.com/paulhondola/groundly/issues"
    )
    await expect(start.get_by_role("button")).to_have_count(len(COMMANDS))
