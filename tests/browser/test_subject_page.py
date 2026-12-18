"""The subject page as a student sees it, in Chromium against the committed build. Pages are
reached by URL, so a reload shows what survives one."""

import re
import shutil
from pathlib import Path

import pytest
from fastmcp import Client
from groundly_server.modules.grounding import SubmitTree, TopicDraft
from mediary import Mediator
from playwright.async_api import expect

from tests.conftest import indexed

LEDGER = "zebrafish quorum ledger harmonica lantern"
PDFS = Path(__file__).parents[1] / "fixtures/corpus/Lectures"
UNREACHABLE = "Groundly isn't reachable — check that it is running: groundly start"
MARKUP = '<img src=x onerror="window.hacked=1">'
BEACON = "tangerine obelisk cormorant sundial paprika"


def _topic(words: str) -> TopicDraft:
    """A topic the stub reranker passes: it is made of the passage's own words."""
    return TopicDraft(" ".join(words.split()[:3]), words)


async def _index(site, subject="demo", **files: str | Path) -> Path:
    """Index a folder holding these files: text is written, a path is copied."""
    folder = site.folder if subject == "demo" else site.folder.parent / subject
    folder.mkdir(exist_ok=True)
    for name, content in files.items():
        if isinstance(content, Path):
            shutil.copy(content, folder / name)
        else:
            (folder / name).write_text(content)
    job = await indexed(site.client, subject, path=str(folder))
    assert job["state"] == "succeeded", job
    return folder


async def _map(site, subject, *topics: TopicDraft) -> None:
    async with site.app.state.dishka_container() as request:
        result = await (await request.get(Mediator)).send(SubmitTree(subject, topics))
    assert result.accepted, result.rejections


async def _reindex(site) -> None:
    assert (await indexed(site.client, "demo"))["state"] == "succeeded"


def _files(page):
    return page.locator('aside[aria-label="Files"]')


def _panel(page):
    return page.locator('aside[aria-labelledby="topic-panel-title"]')


async def _open_topic(page, title: str):
    await page.get_by_role("button", name=title).first.click()
    return _panel(page)


async def test_the_files_drawer_opens_when_there_is_no_map_or_it_fails(site, page):
    await _index(site, "empty", **{"a.md": f"# A\n\n{LEDGER}\n"})
    await _index(site, "mapped", **{"a.md": f"# A\n\n{LEDGER}\n"})
    await _map(site, "mapped", _topic(LEDGER))

    await page.goto(f"{site.url}/s/empty")
    await expect(_files(page)).to_be_visible()
    await page.goto(f"{site.url}/s/mapped")
    await expect(page.get_by_role("button", name="Files")).to_be_visible()
    await expect(_files(page)).to_be_hidden()

    async def fail(route):
        await route.fulfill(status=500, json={"detail": "the map could not be read"})

    await page.route("**/api/subjects/mapped/tree", fail)
    await page.reload()
    await expect(_files(page)).to_be_visible()
    await expect(page.get_by_role("alert")).to_have_text("the map could not be read")


async def test_the_drawer_choice_survives_a_reload_and_belongs_to_its_subject(site, page):
    for subject in ("first", "second"):
        await _index(site, subject, **{"a.md": f"# A\n\n{LEDGER}\n"})
        await _map(site, subject, _topic(LEDGER))
    files = page.get_by_role("button", name="Files")

    await page.goto(f"{site.url}/s/first")
    await files.click()
    await page.reload()
    await expect(_files(page)).to_be_visible()
    await files.click()
    await page.reload()
    await expect(_files(page)).to_be_hidden()
    await files.click()

    await page.goto(f"{site.url}/s/second")
    await expect(_files(page)).to_be_hidden()
    await page.goto(f"{site.url}/s/first")
    await expect(_files(page)).to_be_visible()


async def test_a_passage_links_only_where_the_file_is_reachable(site, page):
    folder = await _index(site, **{"slides.pdf": PDFS / "01-processes.pdf", "notes.md": LEDGER})
    found = await site.client.get("/api/subjects/demo/search", params={"q": "circular wait"})
    pdf_words = found.json()["hits"][0]["text"]
    await _map(site, "demo", _topic(pdf_words), _topic(LEDGER))
    slides, notes = " ".join(pdf_words.split()[:3]), " ".join(LEDGER.split()[:3])
    shown = {"changed": "from an earlier version of this file", "removed": "this file was removed"}

    async def passages(title):
        await page.goto(f"{site.url}/s/demo")
        items = (await _open_topic(page, title)).get_by_role("listitem")
        await expect(items.first).to_be_visible()
        return await items.all()

    async def says(item, *messages):
        for text in ("unavailable", *shown.values()):
            if text in messages:
                await expect(item).to_contain_text(text)
            else:
                await expect(item).not_to_contain_text(text)

    items = await passages(slides)
    for item in items:
        await says(item)
        await expect(item.get_by_role("link")).to_have_attribute(
            "href", re.compile(r"/materials/corpus/slides\.pdf#page=\d+$")
        )
    items = await passages(notes)
    for item in items:
        await says(item)
        await expect(item.get_by_role("link")).to_have_count(0)

    unplugged = folder.rename(folder.with_name("away"))
    await _reindex(site)
    for title in (slides, notes):
        items = await passages(title)
        for item in items:
            await says(item, "unavailable")
            await expect(item.get_by_role("link")).to_have_count(0)

    unplugged.rename(folder)
    shutil.copy(PDFS / "02-memory.pdf", folder / "slides.pdf")  # the old text is gone
    (folder / "notes.md").unlink()
    await _reindex(site)
    items = await passages(slides)
    for item in items:
        await says(item, shown["changed"])
        await expect(item.get_by_role("link")).to_have_count(0)
    items = await passages(notes)
    for item in items:
        await says(item, shown["removed"])

    folder.rename(unplugged)
    await _reindex(site)
    items = await passages(slides)
    for item in items:
        await says(item, "unavailable", shown["changed"])
        await expect(item.get_by_role("link")).to_have_count(0)


@pytest.mark.parametrize("drawer_open", [False, True])
async def test_a_stopped_core_leaves_one_alert(site, page, drawer_open):
    await _index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await _map(site, "demo", _topic(LEDGER))
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=_topic(LEDGER).title)).to_be_visible()
    if drawer_open:
        await page.get_by_role("button", name="Files").click()
        await expect(_files(page)).to_be_visible()
    # Core must not stop under a request the page still has in flight.
    await page.wait_for_load_state("networkidle")
    await expect(page.get_by_role("alert")).to_have_count(0)

    await site.stop()
    await page.evaluate("window.dispatchEvent(new Event('focus'))")

    await expect(page.get_by_role("alert")).to_have_text(UNREACHABLE)
    await expect(page.get_by_role("alert")).to_have_count(1)


async def test_course_text_is_shown_as_text(site, page):
    words = "zebrafish quorum"
    await _index(
        site,
        **{"a.md": f"# Notes\n\n```\n{words} {MARKUP}\n```\n"},
    )
    await _map(site, "demo", TopicDraft(f"{words} {MARKUP}", f"{words} {MARKUP} quorum"))
    await page.goto(f"{site.url}/s/demo")
    panel = await _open_topic(page, words)

    await expect(page.get_by_role("button", name=words)).to_contain_text(MARKUP)
    await expect(panel).to_contain_text(f"{MARKUP} quorum")
    await expect(panel.get_by_role("listitem")).to_contain_text(MARKUP)
    await expect(page.locator('img[src="x"]')).to_have_count(0)
    assert await page.evaluate("window.hacked") is None


async def test_a_topic_opens_a_dialog_on_a_phone(site, page):
    await _index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await _map(site, "demo", _topic(LEDGER))
    await page.set_viewport_size({"width": 375, "height": 812})
    await page.goto(f"{site.url}/s/demo")
    topic = page.get_by_role("button", name=" ".join(LEDGER.split()[:3]))

    async def fits():
        return await page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )

    assert await fits()
    await topic.click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    assert await fits()
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("dialog")).to_be_hidden()
    await expect(topic).to_be_focused()
    assert await fits()


async def _ask(site, text: str, topic_id: int):
    """Store one question on the first passage that `text` finds, through the agent's tool."""
    hit = (await site.client.get("/api/subjects/demo/search", params={"q": text})).json()["hits"][0]
    stem = f"{' '.join(hit['text'].split()[:12])} STEMMARK{topic_id}{hit['handle'][:4]}"
    question = {
        "kind": "single",
        "stem": stem,
        "options": [{"text": "a", "correct": True}, {"text": "b", "correct": False}],
        "handles": [hit["handle"]],
    }
    async with Client(site.app.state.mcp) as mcp:
        arguments = {"subject": "demo", "topic_id": topic_id, "questions": [question]}
        stored = (await mcp.call_tool("submit_questions", arguments)).structured_content
    assert stored["rejected"] == [], stored


async def _tree(site) -> list[dict]:
    return (await site.client.get("/api/subjects/demo/tree")).json()["topics"]


async def test_a_topic_without_questions_shows_no_count(site, page):
    await _index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await _map(site, "demo", _topic(LEDGER))
    await page.goto(f"{site.url}/s/demo")
    topic = page.get_by_role("button", name=" ".join(LEDGER.split()[:3]))
    await expect(topic).to_be_visible()
    await expect(topic).not_to_contain_text("question")
    await expect(await _open_topic(page, " ".join(LEDGER.split()[:3]))).to_contain_text(
        "No questions yet"
    )


async def test_a_question_is_counted_on_its_topic_and_its_big_topic(site, page):
    await _index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    sub = _topic(LEDGER)
    await _map(site, "demo", TopicDraft("lantern", LEDGER, subtopics=(sub,)), _topic(BEACON))
    (overview, other) = await _tree(site)
    await _ask(site, LEDGER, overview["subtopics"][0]["id"])
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name="lantern")).to_contain_text("1 question")
    await expect(page.get_by_role("button", name=sub.title)).to_contain_text("1 question")
    await expect(page.get_by_role("button", name=other["title"])).not_to_contain_text("question")
    panel = await _open_topic(page, sub.title)
    await expect(panel).to_contain_text("1 question")
    await expect(panel).not_to_contain_text("1 question,")
    await expect(panel).not_to_contain_text("No questions yet")
    assert "STEMMARK" not in await page.locator("body").inner_text()


async def test_the_panel_counts_questions_from_changed_sources(site, page):
    folder = await _index(site, **{"a.md": f"# A\n\n{LEDGER}\n", "b.md": f"# B\n\n{BEACON}\n"})
    sub = _topic(LEDGER)
    await _map(site, "demo", sub)
    (topic,) = await _tree(site)
    await _ask(site, LEDGER, topic["id"])
    await _ask(site, BEACON, topic["id"])
    (folder / "b.md").write_text(f"# B\n\n{BEACON.replace('sundial', 'astrolabe')}\n")
    await _reindex(site)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_role("button", name=sub.title)).to_contain_text("2 questions")
    panel = await _open_topic(page, sub.title)
    await expect(panel).to_contain_text("2 questions, 1 from changed sources")
    assert "STEMMARK" not in await page.locator("body").inner_text()
