"""The result of a test, in Chromium against the committed build."""

import re
import uuid
from dataclasses import replace

import pytest
from fastmcp import Client
from playwright.async_api import expect

from tests.browser.course import (
    CEDAR,
    LEDGER,
    MARKUP,
    all_kinds,
    ask,
    draft,
    index,
    map_course,
    remove_questions,
    take,
    title,
    tree,
)


async def _course(site, kinds=True) -> int:
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    tid = (await tree(site))[0]["id"]
    if kinds:
        await all_kinds(site, LEDGER, tid)
    return tid


def _url(site, attempt) -> str:
    return f"{site.url}/s/demo/attempts/{attempt}"


async def _review(site, correct: bool, comment: str) -> None:
    """The agent's grading of every waiting answer, through its tools."""
    async with Client(site.app.state.mcp) as mcp:
        waiting = (await mcp.call_tool("answers_to_review", {"subject": "demo"})).structured_content
        reviews = [
            {"answer_id": a["answer_id"], "correct": correct, "comment": comment}
            for a in waiting["answers"]
        ]
        await mcp.call_tool("review_answers", {"subject": "demo", "reviews": reviews})


def _card(page, kind: str):
    """The answer card of the question of this kind, found by the mark its stem carries."""
    mark = {"single": "s", "multiple": "m", "open": "o"}[kind]
    return page.locator("article").filter(has_text=re.compile(f"STEMMARK\\d+{mark}x"))


@pytest.mark.critical
async def test_the_result_shows_each_state(site, page):
    tid = await _course(site)
    wrong = await take(site, tid, 5, right=0)
    right = await take(site, tid, 5)
    await page.goto(_url(site, right))
    await expect(page.get_by_text("2 of 2 correct")).to_be_visible()
    await expect(_card(page, "single")).to_contain_text("Correct")
    await expect(_card(page, "single").get_by_text("Correct answer")).to_be_visible()
    await expect(_card(page, "single").get_by_text("Your choice")).to_be_visible()

    await page.goto(_url(site, wrong))
    await expect(page.get_by_text("0 of 2 correct")).to_be_visible()
    single, multiple, written = (_card(page, k) for k in ("single", "multiple", "open"))
    await expect(single).to_contain_text("Wrong")
    await expect(single).to_contain_text("id ")
    await expect(written).to_contain_text("Awaiting review")
    await expect(written).to_contain_text("my answer")
    await expect(written).to_contain_text("the course says so")
    await expect(single.get_by_text("Your choice")).to_be_visible()
    passages = single.locator("details")
    await expect(passages.get_by_role("list", name="Passages")).not_to_be_visible()
    await passages.locator("summary").click()
    await expect(passages.get_by_role("list", name="Passages")).to_be_visible()
    await expect(passages.get_by_role("link")).to_have_count(0)  # not a PDF

    await remove_questions(site, *(await _ids(page, single, written)))
    await page.reload()
    await expect(page.get_by_text("Question removed. Outcome: wrong")).to_have_count(1)
    await expect(page.get_by_text("Question removed. Outcome: cannot be reviewed")).to_have_count(1)
    await expect(page.get_by_text("0 of 2 correct")).to_be_visible()
    await expect(multiple).to_contain_text("Wrong")


async def _ids(page, *cards) -> list[int]:
    return [int(re.search(r"id (\d+)", await c.inner_text())[1]) for c in cards]


async def test_an_unanswered_question_says_so(site, page):
    tid = await _course(site)
    drawn = (await site.client.get("/api/subjects/demo/test", params={"topic": tid, "n": 5})).json()
    answers = [
        {"question_id": q["id"], "text": ""}
        if q["kind"] == "open"
        else {"question_id": q["id"], "selected": []}
        for q in drawn["questions"]
    ]
    sent = await site.client.post(
        "/api/subjects/demo/attempts",
        json={"token": uuid.uuid4().hex, "bank": drawn["bank"], "answers": answers},
        headers={"Origin": site.url},
    )
    await page.goto(_url(site, sent.json()["id"]))
    await expect(page.get_by_text("You left this unanswered.")).to_have_count(3)


async def test_a_provisional_score_says_what_to_tell_the_agent(site, page):
    tid = await _course(site)
    await page.goto(_url(site, await take(site, tid, 5)))
    await expect(page.get_by_text("provisional")).to_contain_text("1 answer awaits review")
    await expect(page.get_by_text("grade my test")).to_be_visible()

    await _review(site, True, "fine")
    await page.reload()
    await expect(page.get_by_text("provisional")).to_have_count(0)
    await expect(page.get_by_text("grade my test")).to_have_count(0)


async def test_a_question_removed_before_submitting_is_mentioned(site, page):
    tid = await _course(site, kinds=False)
    ids = await ask(site, LEDGER, tid, count=3)
    drawn = (await site.client.get("/api/subjects/demo/test", params={"topic": tid, "n": 5})).json()
    await remove_questions(site, ids[0])
    await _submit_drawn(site, drawn)
    attempt = (await site.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
    await page.goto(_url(site, attempt))
    await expect(page.locator("main")).to_contain_text(
        "1 question was removed before you submitted and isn't counted"
    )
    await remove_questions(site, ids[1])  # not a gate: only a removal before the submit counts
    await expect(page.get_by_text("2 questions were removed")).to_have_count(0)


async def _submit_drawn(site, drawn):
    answers = [
        {"question_id": q["id"], "selected": [q["options"][0]["position"]]}
        for q in drawn["questions"]
    ]
    sent = await site.client.post(
        "/api/subjects/demo/attempts",
        json={"token": uuid.uuid4().hex, "bank": drawn["bank"], "answers": answers},
        headers={"Origin": site.url},
    )
    assert sent.status_code == 200, sent.text


async def test_a_review_arrives_when_the_window_gets_focus(site, page):
    tid = await _course(site)
    await page.goto(_url(site, await take(site, tid, 5)))
    await expect(_card(page, "open")).to_contain_text("Awaiting review")
    await _review(site, True, "well argued")
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(_card(page, "open")).to_contain_text("Correct")
    await expect(_card(page, "open")).to_contain_text("well argued")
    await expect(page.get_by_text("3 of 3 correct")).to_be_visible()
    await expect(page.get_by_text("provisional")).to_have_count(0)


async def test_the_result_lists_the_mastery_of_its_topics(site, page):
    tid = await _course(site)
    await page.goto(_url(site, await take(site, tid, 5)))
    row = page.get_by_role("list").filter(has_text=title(LEDGER)).locator("li")
    await expect(row).to_contain_text("2 answered")
    await _review(site, True, "ok")
    await page.reload()
    await expect(row).to_contain_text("3 answered")

    await index(site, **{"b.md": f"# B\n\n{CEDAR}\n"})
    await map_course(site, "demo", replace(draft(LEDGER), id=tid), draft(CEDAR))
    other = next(t["id"] for t in await tree(site) if t["title"] == title(CEDAR))
    await ask(site, CEDAR, other, kind="open")
    await page.goto(_url(site, await take(site, other, 5)))
    await expect(page.get_by_text("Not started")).to_be_visible()


async def test_an_unknown_attempt_names_its_cause(site, page):
    await _course(site)
    for path, cause in (("999", "no such test"), ("abc", '"abc" isn\'t a test number')):
        await page.goto(_url(site, path))
        await expect(page.get_by_role("alert")).to_contain_text(re.compile(cause))
        await page.get_by_role("link", name="Back to the map").click()
        await expect(page).to_have_url(f"{site.url}/s/demo")


async def test_answers_and_comments_are_shown_as_text(site, page):
    tid = await _course(site, kinds=False)
    options = [{"text": MARKUP, "correct": True}, {"text": "b", "correct": False}]
    await ask(site, LEDGER, tid, suffix=f" {MARKUP}", code=MARKUP, options=options)
    await ask(
        site, LEDGER, tid, kind="open", mark="m", suffix=f" {MARKUP}", reference_answer=MARKUP
    )
    drawn = (await site.client.get("/api/subjects/demo/test", params={"topic": tid, "n": 5})).json()
    answers = [
        {"question_id": q["id"], "text": MARKUP}
        if q["kind"] == "open"
        else {"question_id": q["id"], "selected": [q["options"][0]["position"]]}
        for q in drawn["questions"]
    ]
    sent = await site.client.post(
        "/api/subjects/demo/attempts",
        json={"token": uuid.uuid4().hex, "bank": drawn["bank"], "answers": answers},
        headers={"Origin": site.url},
    )
    attempt = sent.json()["id"]
    await _review(site, False, MARKUP)
    await page.goto(_url(site, attempt))
    await expect(page.locator("main")).to_contain_text(MARKUP)
    assert await page.locator("main img").count() == 0
    assert await page.evaluate("window.hacked") is None


async def test_the_result_fits_a_phone(site, page):
    tid = await _course(site, kinds=False)
    await ask(site, LEDGER, tid, suffix=f" {'w' * 120}", code="x" * 400)
    await ask(site, LEDGER, tid, kind="open", mark="m", suffix=f" {'v' * 120}")
    attempt = await take(site, tid, 5)
    await _review(site, True, "c" * 300)
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(_url(site, attempt))
    await expect(page.get_by_text("Your answers")).to_be_visible()
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


async def test_only_touched_topics_show_after_a_remap(site, page):
    tid = await _course(site, kinds=False)
    ids = await ask(site, LEDGER, tid)
    attempt = await take(site, tid, 5)
    await remove_questions(site, *ids)
    await index(site, **{"b.md": f"# B\n\n{CEDAR}"})
    await map_course(site, "demo", replace(draft(LEDGER, draft(CEDAR)), id=tid))
    await page.goto(_url(site, attempt))
    rows = page.get_by_role("region", name="Mastery of these topics").locator("li")
    await expect(rows).to_have_count(1)
    await expect(rows.first).to_contain_text(title(LEDGER))


async def test_a_failed_result_refresh_is_visible_and_retryable(site, page):
    tid = await _course(site)
    attempt = await take(site, tid, 5)
    await page.goto(_url(site, attempt))
    score = page.get_by_text("2 of 2 correct")
    await expect(score).to_be_visible()
    pattern = f"**/api/subjects/demo/attempts/{attempt}"
    status = 503

    async def fail(route):
        await route.fulfill(status=status, json={"detail": "No result today"})

    await page.route(pattern, fail)
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("alert")).to_contain_text("No result today")
    await expect(score).to_be_visible()
    retry = page.get_by_role("button", name="Try again")
    await expect(retry).to_be_visible()
    await _review(site, True, "well argued")
    await page.unroute(pattern)
    await retry.click()
    await expect(page.get_by_text("3 of 3 correct")).to_be_visible()
    await expect(page.get_by_role("alert")).to_have_count(0)

    status = 404
    await page.route(pattern, fail)
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("alert")).to_contain_text("No result today")
    await expect(page.get_by_text("3 of 3 correct")).to_have_count(0)
    await expect(page.get_by_role("heading", name="Your answers")).to_have_count(0)
    await expect(retry).to_be_visible()

    # A subsequent temporary outage must not bring the deleted test back from the cache.
    status = 503
    async with page.expect_response(lambda response: response.status == 503):
        await retry.click()
    await page.wait_for_load_state("networkidle")
    await expect(page.get_by_text("3 of 3 correct")).to_have_count(0)
    await expect(page.get_by_role("heading", name="Your answers")).to_have_count(0)
