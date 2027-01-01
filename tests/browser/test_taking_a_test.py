"""Taking a test on the page, in Chromium against the committed build. Questions are written
through the agent's tool; answers are made on the page the way a student makes them."""

import asyncio
import json
import re

import pytest
from playwright.async_api import expect

from tests.browser.course import (
    LEDGER,
    MARKUP,
    UNREACHABLE,
    all_kinds,
    ask,
    draft,
    index,
    map_course,
    remove_questions,
    title,
    tree,
)


async def _course(site, *, kinds=True, count=0) -> int:
    """A one-topic course; returns the topic id. `kinds` writes one question of each kind."""
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    tid = (await tree(site))[0]["id"]
    if kinds:
        await all_kinds(site, LEDGER, tid)
    if count:
        await ask(site, LEDGER, tid, count=count)
    return tid


def _url(site, tid: int | None = None, n: int = 5) -> str:
    return f"{site.url}/s/demo/test" + (f"?topic={tid}&n={n}" if tid else f"?n={n}")


async def _stored(page, tid: int | None):
    raw = await page.evaluate(f"sessionStorage.getItem('groundly:test:demo:{tid or 'all'}')")
    return json.loads(raw) if raw else None


async def _kind(page) -> str:
    """The kind of the question on screen, from the mark its stem carries."""
    await expect(page.locator("main")).to_contain_text("STEMMARK")
    text = await page.locator("main").inner_text()
    return {"s": "single", "m": "multiple", "o": "open"}[re.search(r"STEMMARK\d+(\w)x", text)[1]]


async def _show(page, kind: str) -> None:
    """Move to the question of this kind."""
    buttons = page.get_by_role("navigation", name="Questions").get_by_role("button")
    await expect(buttons.first).to_be_visible()
    for i in range(await buttons.count()):
        await buttons.nth(i).click()
        await expect(buttons.nth(i)).to_have_attribute("aria-current", "step")
        if await _kind(page) == kind:
            return
    raise AssertionError(f"no {kind} question")


@pytest.mark.critical
@pytest.mark.parametrize("width", [1280, 375])
async def test_a_whole_test_by_keyboard(site, page, width):
    await page.set_viewport_size({"width": width, "height": 800})
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    first = await _stored(page, tid)
    assert first and len(first["token"]) == 32
    chosen = {}
    check = page.get_by_role("button", name="Check", exact=True)

    for kind in ("single", "multiple"):
        await _show(page, kind)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await expect(check).to_be_disabled()
        await page.keyboard.press("1")
        if kind == "multiple":
            await page.keyboard.press("2")
            await expect(page.locator("input:checked")).to_have_count(2)
            await page.keyboard.press("2")
            await expect(page.locator("input:checked")).to_have_count(1)
            await page.keyboard.press("2")
            await expect(page.locator("input:checked")).to_have_count(2)
        else:
            await expect(page.locator("input:checked")).to_have_count(1)
        labels = page.locator("label:has(input:checked)")
        chosen[kind] = [text.split(".", 1)[1].strip() for text in await labels.all_inner_texts()]
        await expect(check).to_be_enabled()
        await check.click()
        await expect(page.get_by_role("status")).to_contain_text(re.compile("Right|Wrong"))
        await expect(page.get_by_text("Correct answer").first).to_be_visible()
        await expect(page.get_by_role("list", name="Passages")).to_be_visible()
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await expect(page.locator("input").first).to_be_disabled()
        await page.keyboard.press("3" if kind == "multiple" else "2")  # locked: nothing changes
        await expect(page.locator("input:checked")).to_have_count(2 if kind == "multiple" else 1)
        if kind == "single":
            await page.reload()
            await expect(page.get_by_role("status")).to_be_visible()
            await expect(page.locator("input").first).to_be_disabled()

    await _show(page, "open")
    box = page.get_by_role("textbox")
    await box.focus()
    await page.keyboard.type("12")
    await page.keyboard.press("ArrowLeft")
    await expect(box).to_have_value("12")
    await expect(page.get_by_text(re.compile("Question \\d of 3"))).to_be_visible()
    assert await _kind(page) == "open"
    await box.fill("my written answer")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await _show(page, "open")
    await page.get_by_role("button", name="Submit").click()
    await expect(page).to_have_url(re.compile(r"/s/demo/attempts/\d+$"))
    await expect(page.get_by_role("heading", name="Your answers")).to_be_visible()
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    attempt = (await site.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
    result = (await site.client.get(f"/api/subjects/demo/attempts/{attempt}")).json()
    assert await _stored(page, tid) is None
    by_kind = {a["kind"]: a for a in result["answers"]}
    for kind in ("single", "multiple"):
        answer = by_kind[kind]
        texts = {o["position"]: o["text"] for o in answer["options"]}
        assert sorted(texts[p] for p in answer["selected"]) == sorted(chosen[kind])
    assert by_kind["open"]["text"] == "my written answer"

    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    assert (await _stored(page, tid))["token"] != first["token"]


async def test_a_reload_continues_the_test(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "single")
    await page.keyboard.press("2")
    await page.get_by_role("button", name="Check", exact=True).click()
    await expect(page.get_by_role("status")).to_be_visible()
    await page.keyboard.press("ArrowRight")
    where = await page.get_by_text(re.compile("Question \\d of 3")).inner_text()
    before = [q["options"] for q in (await _stored(page, tid))["questions"]]

    await page.reload()
    await expect(page.get_by_text(where)).to_be_visible()
    stored = await _stored(page, tid)
    assert [q["options"] for q in stored["questions"]] == before
    assert len(stored["checks"]) == 1 and len(stored["answers"]) == 1
    await page.keyboard.press("ArrowLeft")
    await expect(page.get_by_role("status")).to_be_visible()

    await page.goto(f"{site.url}/s/demo")
    token = stored["token"]
    await page.goto(_url(site, tid, 5))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    assert (await _stored(page, tid))["token"] == token
    await page.goto(_url(site, tid, 10))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    assert (await _stored(page, tid))["n"] == 10
    assert (await _stored(page, tid))["token"] != token


async def test_unanswered_questions_are_asked_about_first(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "open")
    await page.get_by_role("textbox").fill("   ")
    nav = page.get_by_role("navigation", name="Questions")
    await expect(nav.get_by_role("button", name=re.compile("no answer")).first).to_be_visible()
    await expect(
        nav.get_by_text("answered", exact=False).filter(has_text=re.compile("^, answered"))
    ).to_have_count(0)
    for _ in range(3):
        if await page.get_by_role("button", name="Submit").count():
            break
        await page.keyboard.press("ArrowRight")
    await page.get_by_role("button", name="Submit").click()
    dialog = page.get_by_role("dialog")
    await expect(dialog).to_contain_text("3 questions are unanswered (1, 2, 3)")
    await expect(dialog).to_contain_text("count as wrong")
    await dialog.get_by_role("button", name="Cancel").click()
    await expect(dialog).to_be_hidden()
    assert (await site.client.get("/api/subjects/demo/attempts")).json()["attempts"] == []
    await page.get_by_role("button", name="Submit").click()
    await dialog.get_by_role("button", name="Submit anyway").click()
    await expect(page).to_have_url(re.compile(r"/attempts/\d+$"))
    assert len((await site.client.get("/api/subjects/demo/attempts")).json()["attempts"]) == 1


async def test_a_failed_submit_keeps_every_answer(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "single")
    await page.keyboard.press("1")
    await _show(page, "open")
    await page.get_by_role("textbox").fill("kept")
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def lose_reply(route):
        calls.append(route.request.post_data_json)
        if len(calls) == 1:
            await route.fetch()
            entered.set()
            await release.wait()
            await route.abort()
        else:
            await route.continue_()

    await page.route("**/api/subjects/demo/attempts", lose_reply)
    for _ in range(3):
        if await page.get_by_role("button", name="Submit").count():
            break
        await page.keyboard.press("ArrowRight")
    submit = page.get_by_role("button", name="Submit")
    await submit.click()
    await page.get_by_role("button", name="Submit anyway").click()
    await entered.wait()
    try:
        await _show(page, "open")
        await expect(page.get_by_role("textbox")).to_be_disabled()
        await _show(page, "single")
        await expect(page.locator("input").first).to_be_disabled()
        await page.keyboard.press("2")
    finally:
        release.set()
    await expect(page.get_by_role("alert")).to_have_text(UNREACHABLE)
    await page.reload()
    await _show(page, "open")
    await expect(page.get_by_role("textbox")).to_have_value("kept")
    await expect(page.get_by_role("textbox")).to_be_disabled()
    await _show(page, "single")
    await expect(page.locator("input").first).to_be_disabled()
    expected = (await _stored(page, tid))["answers"]
    await page.keyboard.press("2")
    assert (await _stored(page, tid))["answers"] == expected
    await expect(page.locator("input:checked")).to_have_count(1)
    while not await page.get_by_role("button", name="Submit").count():
        await page.keyboard.press("ArrowRight")
    await page.get_by_role("button", name="Submit").click()
    await expect(page).to_have_url(re.compile(r"/attempts/\d+$"))
    assert len((await site.client.get("/api/subjects/demo/attempts")).json()["attempts"]) == 1
    assert len(calls) == 2 and calls[0] == calls[1]


async def _to_submit(page):
    while not await page.get_by_role("button", name="Submit").count():
        await page.keyboard.press("ArrowRight")
    await page.get_by_role("button", name="Submit").click()
    confirm = page.get_by_role("button", name="Submit anyway")
    if await confirm.count():
        await confirm.click()


async def test_a_test_that_is_over_offers_a_new_one(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "single")
    await page.keyboard.press("1")
    ids = [q["id"] for q in (await _stored(page, tid))["questions"]]
    await remove_questions(site, *ids)
    await _to_submit(page)
    await expect(page.get_by_text("every question in this test was removed")).to_be_visible()
    assert await _stored(page, tid) is None
    await page.get_by_role("button", name="Start a new test").click()
    await expect(page.get_by_text("Nothing to test yet")).to_be_visible()

    await ask(site, LEDGER, tid, count=3)
    await page.reload()
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    await page.keyboard.press("1")
    removed = await site.client.post("/api/subjects/demo/remove", json={})
    assert removed.status_code == 200, removed.text
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await page.get_by_role("button", name="Check", exact=True).click()
    await expect(page.get_by_text("was removed and added again")).to_be_visible()
    assert await _stored(page, tid) is None
    start = page.get_by_role("link", name="Start a new test")
    await expect(start).to_have_attribute("href", "/s/demo")

    tid = (await tree(site))[0]["id"]
    await ask(site, LEDGER, tid, count=3)
    await page.goto(_url(site, tid))
    await page.route(
        "**/api/subjects/demo/attempts",
        lambda route: route.fulfill(
            status=409, json={"detail": "progress.db is from a newer Groundly"}
        ),
    )
    await _to_submit(page)
    await expect(page.get_by_role("alert")).to_have_text("progress.db is from a newer Groundly")
    assert await _stored(page, tid) is not None


async def test_a_removed_question_does_not_end_the_test(site, page):
    tid = await _course(site, kinds=False)
    ids = await ask(site, LEDGER, tid, count=3)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    gone = ids[0]
    await remove_questions(site, gone)
    stem = f"STEMMARK{tid}sx0"
    while not await page.get_by_text(stem).count():
        await page.keyboard.press("ArrowRight")
    await page.keyboard.press("1")
    await page.get_by_role("button", name="Check", exact=True).click()
    await expect(page.get_by_role("alert")).to_have_text("this question was removed")
    await _to_submit(page)
    await expect(page).to_have_url(re.compile(r"/attempts/\d+$"))
    result = (await site.client.get("/api/subjects/demo/attempts/1")).json()
    assert result["drawn"] == 3 and len(result["answers"]) == 2


async def test_an_empty_scope_says_what_to_tell_the_agent(site, page):
    tid = await _course(site, kinds=False)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Nothing to test yet")).to_be_visible()
    await expect(page.locator("code")).to_have_text(f"write questions on {title(LEDGER)}")
    await expect(page.get_by_role("link", name="Back to the map")).to_have_attribute(
        "href", "/s/demo"
    )
    assert await _stored(page, tid) is None
    await page.goto(_url(site))
    await expect(page.locator("code")).to_have_text("write questions on <topic>")
    await ask(site, LEDGER, tid, count=2)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 2")).to_be_visible()


async def test_a_broken_link_names_its_cause(site, page):
    tid = await _course(site)
    cases = {
        f"/s/demo/test?topic={tid}&n=7": "isn't a test length",
        f"/s/demo/test?topic={tid}&n=abc": "isn't a test length",
        "/s/demo/test?topic=abc&n=5": "isn't a topic number",
        "/s/demo/test?topic=99999&n=5": "",
        "/s/nowhere/test?n=5": "",
    }
    for path, words in cases.items():
        await page.goto(site.url + path)
        alert = page.get_by_role("alert")
        await expect(alert).to_be_visible()
        await expect(alert).to_contain_text(words)
        assert (await alert.inner_text()).strip()
        await expect(page.get_by_role("link", name=re.compile("Back to")).first).to_be_visible()


async def test_a_stored_test_that_cannot_be_read_is_replaced(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    key = f"groundly:test:demo:{tid}"
    for broken in ("{not json", json.dumps({"n": 5, "bank": "x", "questions": []}), "[]"):
        await page.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [key, broken])
        await page.reload()
        await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
        assert len((await _stored(page, tid))["questions"]) == 3


async def test_a_refused_storage_still_draws_a_test(site, page):
    tid = await _course(site)
    await page.add_init_script(
        "Storage.prototype.getItem = Storage.prototype.setItem = () => { throw new Error('no') }"
    )
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    await page.keyboard.press("ArrowRight")
    await expect(page.get_by_text("Question 2 of 3")).to_be_visible()


async def test_the_browsers_own_keys_still_work(site, page):
    tid = await _course(site, kinds=False)
    await ask(site, LEDGER, tid, count=2, code="line one" * 100)
    await ask(site, LEDGER, tid, kind="open", mark="c")
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    await page.evaluate(
        "window.__prevented = []; window.addEventListener('keydown', e => window.__prevented.push(e.defaultPrevented))"
    )
    await page.keyboard.press("ArrowRight")
    await expect(page.get_by_text("Question 2 of 3")).to_be_visible()
    await page.keyboard.press("Alt+ArrowLeft")
    await expect(page.get_by_text("Question 2 of 3")).to_be_visible()
    assert (await page.evaluate("window.__prevented")).pop() is False

    await page.keyboard.press("ArrowLeft")
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    code = page.locator("[data-code]")
    await code.focus()
    assert await code.evaluate("c => c.scrollWidth > c.clientWidth")
    await page.keyboard.press("ArrowRight")
    await page.wait_for_function("document.querySelector('[data-code]').scrollLeft > 0")
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    assert (await page.evaluate("window.__prevented")).pop() is False
    await page.keyboard.press("1")
    await expect(page.locator("input:checked")).to_have_count(1)


async def test_question_text_is_shown_as_text(site, page):
    tid = await _course(site, kinds=False)
    options = [{"text": MARKUP, "correct": True}, {"text": "b", "correct": False}]
    await ask(site, LEDGER, tid, suffix=f" {MARKUP}", code=MARKUP, options=options)
    await ask(site, LEDGER, tid, kind="open", mark="m")
    await page.goto(_url(site, tid))
    for _ in range(2):
        if await page.get_by_role("textbox").count():
            await page.get_by_role("textbox").fill(MARKUP)
            await expect(page.get_by_role("textbox")).to_have_value(MARKUP)
        else:
            await expect(page.locator("main")).to_contain_text(MARKUP)
            await expect(page.locator("[data-code]")).to_have_text(MARKUP)
            assert await page.locator("main img").count() == 0
        await page.keyboard.press("ArrowRight")
    assert await page.evaluate("window.hacked") is None


async def test_a_test_fits_a_phone(site, page):
    tid = await _course(site, kinds=False)
    wide = "x" * 400
    await ask(site, LEDGER, tid, suffix=f" {'w' * 120}", code=wide)
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 1")).to_be_visible()
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert await page.evaluate(
        "(() => { const c = document.querySelector('[data-code]'); return c.scrollWidth > c.clientWidth })()"
    )
    await expect(page.get_by_role("button", name="Submit")).to_be_visible()


async def test_a_pending_check_freezes_the_choice(site, page):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "single")
    await page.keyboard.press("1")
    before = (await _stored(page, tid))["answers"]
    entered, release = asyncio.Event(), asyncio.Event()

    async def delay(route):
        entered.set()
        await release.wait()
        await route.continue_()

    await page.route("**/questions/*/check", delay)
    await page.get_by_role("button", name="Check", exact=True).click()
    await entered.wait()
    try:
        await expect(page.locator("input").first).to_be_disabled()
        await page.keyboard.press("2")
        assert (await _stored(page, tid))["answers"] == before
    finally:
        release.set()
    await expect(page.get_by_role("status")).to_be_visible()
    assert (await _stored(page, tid))["answers"] == before


@pytest.mark.parametrize("action", ["check", "submit"])
async def test_a_delayed_reply_cannot_change_a_new_test_after_navigation(site, page, action):
    await _course(site, kinds=False, count=3)
    await page.goto(_url(site))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    await page.keyboard.press("1")
    entered, release = asyncio.Event(), asyncio.Event()
    pattern = "**/questions/*/check" if action == "check" else "**/api/subjects/demo/attempts"

    async def delay(route):
        if route.request.method != "POST":
            await route.continue_()
            return
        reply = await route.fetch()
        assert reply.ok
        entered.set()
        await release.wait()
        await route.fulfill(response=reply)

    await page.route(pattern, delay)
    if action == "check":
        await page.get_by_role("button", name="Check", exact=True).click()
    else:
        await _to_submit(page)
    await asyncio.wait_for(entered.wait(), timeout=10)
    try:
        first = await _stored(page, None)
        await page.get_by_role("link", name="Back to demo").click()
        start = page.get_by_role("link", name="Test the whole course")
        await expect(start).to_be_visible()
        await start.click()
        await expect(page).to_have_url(_url(site, n=10))
        await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
        second = await _stored(page, None)
        assert second["token"] != first["token"]
    finally:
        release.set()
    await page.wait_for_load_state("networkidle")
    assert page.url == _url(site, n=10)
    assert await _stored(page, None) == second


@pytest.mark.parametrize(
    "damage", ["empty", "duplicate", "foreign", "wrong_kind", "scope", "changed"]
)
async def test_a_corrupt_pending_submission_is_replaced(site, page, damage):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await expect(page.get_by_text("Question 1 of 3")).to_be_visible()
    before = await _stored(page, tid)
    answers = [
        {"question_id": q["id"], "text": ""}
        if q["kind"] == "open"
        else {"question_id": q["id"], "selected": []}
        for q in before["questions"]
    ]
    submission = {
        "token": before["token"],
        "bank": before["bank"],
        "topic_id": tid,
        "answers": answers,
    }
    if damage == "empty":
        submission["answers"] = []
    elif damage == "duplicate":
        answers[-1] = answers[0]
    elif damage == "foreign":
        answers[0]["question_id"] = 9999
    elif damage == "wrong_kind":
        a = next(a for a in answers if "text" in a)
        a.pop("text")
        a["selected"] = [0]
    elif damage == "scope":
        submission["topic_id"] = tid + 1
    else:
        next(a for a in answers if "text" in a)["text"] = "not the stored response"
    before["submission"] = submission
    key = f"groundly:test:demo:{tid}"
    await page.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [key, json.dumps(before)])
    await page.reload()
    await _show(page, "open")
    await expect(page.get_by_role("textbox")).to_be_enabled()
    after = await _stored(page, tid)
    assert after["token"] != before["token"] and "submission" not in after


@pytest.mark.parametrize(
    "damage", ["null_source", "bad_source", "foreign", "open", "bad_key", "no_answer", None]
)
async def test_a_saved_check_is_validated_on_reload(site, page, damage):
    tid = await _course(site)
    await page.goto(_url(site, tid))
    await _show(page, "single")
    await page.keyboard.press("1")
    await page.get_by_role("button", name="Check", exact=True).click()
    await expect(page.get_by_role("status")).to_be_visible()
    before = await _stored(page, tid)
    (qid,) = before["checks"]
    checked = before["checks"][qid]
    if damage == "null_source":
        checked["sources"] = [None]
    elif damage == "bad_source":
        checked["sources"][0]["relative_path"] = None
    elif damage == "foreign":
        before["checks"]["9999"] = before["checks"].pop(qid)
    elif damage == "open":
        open_id = str(next(q["id"] for q in before["questions"] if q["kind"] == "open"))
        before["checks"][open_id] = before["checks"].pop(qid)
    elif damage == "bad_key":
        checked["key"] = [9999]
    elif damage == "no_answer":
        del before["answers"][qid]
    key = f"groundly:test:demo:{tid}"
    await page.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [key, json.dumps(before)])
    await page.reload()
    await _show(page, "single")
    after = await _stored(page, tid)
    if damage is None:
        assert after["token"] == before["token"] and after["checks"] == before["checks"]
        await expect(page.get_by_role("status")).to_be_visible()
        await expect(page.get_by_role("list", name="Passages")).to_be_visible()
    else:
        assert after["token"] != before["token"] and after["checks"] == {}
        await expect(page.locator("input").first).to_be_enabled()


async def _answered(site, page) -> str:
    """A whole-course test with one answer; its token."""
    await _course(site, kinds=False, count=2)
    await page.goto(_url(site))
    await expect(page.get_by_text("Question 1 of 2")).to_be_visible()
    await page.keyboard.press("1")
    await expect(page.locator("input:checked")).to_have_count(1)
    return (await _stored(page, None))["token"]


async def _opens_the_stored_test(page, token: str) -> None:
    await expect(page.get_by_text("Question 1 of 2")).to_be_visible()
    await expect(page.locator("input:checked")).to_have_count(1)
    assert (await _stored(page, None))["token"] == token


@pytest.mark.parametrize("how", ["unreachable", "refused"])
async def test_a_stored_test_opens_when_the_standings_cannot_be_read(site, page, how):
    token = await _answered(site, page)

    async def fail(route):
        if how == "unreachable":
            await route.abort()
        else:
            await route.fulfill(status=500, json={"detail": "no"})

    await page.route("**/api/progress", fail)
    await page.reload()
    await _opens_the_stored_test(page, token)
    # Nobody can tell whose it is, so Map offers it too.
    await page.get_by_role("link", name="Back to demo").click()
    card = page.get_by_role("region", name="Unfinished test")
    await expect(card).to_contain_text("1 of 2 answered")


async def test_a_stored_test_opens_while_the_course_list_hangs(site, page):
    token = await _answered(site, page)
    release = asyncio.Event()

    async def hang(route):
        await release.wait()
        await route.continue_()

    await page.route("**/api/subjects", hang)
    await page.reload()
    try:
        await _opens_the_stored_test(page, token)
    finally:
        release.set()
