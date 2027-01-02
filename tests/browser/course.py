"""Helpers the page tests share: a course indexed from text, mapped through the agent's gate,
given questions through the agent's tool, and tests taken over HTTP like the page does."""

import asyncio
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastmcp import Client
from groundly_server.modules.grounding import SubmitTree, TopicDraft
from mediary import Mediator
from playwright.async_api import Page, expect

from tests.conftest import indexed
from tests.ids import number, present_tree, tagged

LEDGER = "zebrafish quorum ledger harmonica lantern"
BEACON = "tangerine obelisk cormorant sundial paprika"
VELVET = "velvet gondola thimble avalanche saffron"
MARBLE = "marble ferret cobalt trellis nutmeg"
JUNIPER = "juniper walrus pylon quartz bramble"
AMBER = "amber lattice monsoon pelican thistle"
SPRUCE = "spruce kayak ember glacier tundra"
CEDAR = "cedar anvil sparrow mosaic ribbon"
PDFS = Path(__file__).parents[1] / "fixtures/corpus/Lectures"
UNREACHABLE = "Groundly isn't reachable — check that it is running: groundly start"
MARKUP = '<img src=x onerror="window.hacked=1">'


async def held(page: Page, path: str) -> asyncio.Event:
    """A request to `path` waits until the returned event is set."""
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route(path, hold)
    return release


async def focus(page: Page) -> None:
    """The window is focused again, which reads again what may be stale."""
    await page.evaluate("window.dispatchEvent(new Event('focus'))")


def asked(page: Page, path: str) -> list[str]:
    """The addresses of all requests from now on whose path, without the query, ends with `path`."""
    urls: list[str] = []
    page.on(
        "request",
        lambda r: urls.append(r.url) if urlsplit(r.url).path.endswith(path) else None,
    )
    return urls


async def no_sideways_scrolling(page: Page) -> None:
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def now(seconds: int = 0) -> str:
    """A time as Core writes it."""
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def index_job(job_id: int, state: str, **fields) -> dict:
    """A reading or an import as the job list gives it."""
    live = state in ("queued", "running", "cancelling")
    return {
        "id": job_id,
        "kind": "index",
        "subject": "demo",
        "sources": None,
        "state": state,
        "created_at": now(),
        "started_at": now(),
        "finished_at": None if live else now(),
        "retry_of": None,
        "error": None,
        "reason": None,
    } | fields


def draft(words: str, *subtopics: TopicDraft) -> TopicDraft:
    """A topic the stub reranker passes: it is made of the passage's own words."""
    return TopicDraft(" ".join(words.split()[:3]), words, subtopics=subtopics)


def title(words: str) -> str:
    return " ".join(words.split()[:3])


async def index(site, subject="demo", **files: str | Path) -> Path:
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


async def map_course(site, subject, *topics: TopicDraft) -> None:
    # A test keeps a stored topic by its number, as the page shows it.
    topics = tuple(present_tree(site.folder.parent / "home", topics, subject))
    async with site.app.state.dishka_container() as request:
        result = await (await request.get(Mediator)).send(SubmitTree(subject, topics))
    assert result.accepted, result.rejections


async def reindex(site) -> None:
    assert (await indexed(site.client, "demo"))["state"] == "succeeded"


async def tree(site) -> list[dict]:
    return (await site.client.get("/api/subjects/demo/tree")).json()["topics"]


def tab_of(page, name: str):
    """The link of a course's tab; a count or a mark may follow its name."""
    links = page.get_by_role("navigation", name="Course", exact=True).get_by_role("link")
    return links.filter(has_text=name)


async def open_tab(page, name: str):
    """Open a course's tab and return the place its content is in."""
    await tab_of(page, name).click()
    await expect(tab_of(page, name)).to_have_attribute("aria-current", "page")
    return page.locator("main")


def panel_of(page):
    return page.locator('aside[aria-labelledby="topic-panel-title"]')


async def open_topic(page, name: str):
    await page.get_by_role("button", name=name).first.click()
    return panel_of(page)


def _question(kind: str, stem: str, handle: str) -> dict:
    question = {"kind": kind, "stem": stem, "handles": [handle]}
    if kind == "open":
        return question | {"reference_answer": "the course says so"}
    options = [("a", True), ("b", kind == "multiple"), ("c", False)]
    if kind == "single":
        options = [("a", True), ("b", False)]
    return question | {"options": [{"text": t, "correct": ok} for t, ok in options]}


async def ask(
    site, text: str, topic_id: int | str, kind="single", count=1, mark="", suffix="", **extra
) -> list[int]:
    """Store `count` questions on the first passage that `text` finds, through the agent's
    tool; returns their numbers, as the page takes them. `suffix` ends each stem;
    `extra` (code, options) overrides fields."""
    # The page's topics have numbers; the tool takes the ID that carries the course's tag.
    if isinstance(topic_id, str):
        topic_id = number(topic_id)
    hit = (await site.client.get("/api/subjects/demo/search", params={"q": text})).json()["hits"][0]
    start = " ".join(hit["text"].split()[:12])
    bank = (await site.client.get("/api/subjects/demo/test")).json()["bank"]
    shown = tagged(topic_id, bank)
    tag = f"{topic_id}{kind[0]}{mark}"
    questions = [
        _question(kind, f"{start} STEMMARK{tag}x{i}{suffix}", hit["handle"]) | extra
        for i in range(count)
    ]
    async with Client(site.app.state.mcp) as mcp:
        arguments = {"subject": "demo", "topic_id": shown, "questions": questions}
        stored = (await mcp.call_tool("submit_questions", arguments)).structured_content
    assert stored["rejected"] == [], stored
    return [number(q["id"]) for q in stored["accepted"]]


async def all_kinds(site, text: str, topic_id: int | str) -> dict[str, int]:
    """One question of each kind on a topic."""
    return {
        kind: (await ask(site, text, topic_id, kind))[0] for kind in ("single", "multiple", "open")
    }


async def remove_questions(site, *ids: int) -> None:
    bank = (await site.client.get("/api/subjects/demo/test")).json()["bank"]
    ids = [tagged(i, bank) for i in ids]
    async with Client(site.app.state.mcp) as mcp:
        await mcp.call_tool("remove_questions", {"subject": "demo", "question_ids": ids})


async def take(site, topic_id: int | None = None, n: int = 10, right: int | None = None) -> int:
    """Draw a test and submit it as the page does: the first `right` choice questions right
    (all of them when None), the rest wrong, written answers with some text. Returns the
    attempt's id."""
    page_only = {"Origin": site.url}
    params = {"n": n} | ({} if topic_id is None else {"topic": topic_id})
    drawn = (await site.client.get("/api/subjects/demo/test", params=params)).json()
    answers = []
    for i, question in enumerate(drawn["questions"]):
        if question["kind"] == "open":
            answers.append({"question_id": question["id"], "text": "my answer"})
            continue
        positions = [o["position"] for o in question["options"]]
        check = await site.client.post(
            f"/api/subjects/demo/questions/{question['id']}/check",
            json={"bank": drawn["bank"], "selected": positions[:1]},
            headers=page_only,
        )
        key = check.json()["key"]
        wrong = [p for p in positions if p not in key][:1]
        chosen = key if right is None or i < right else wrong
        answers.append({"question_id": question["id"], "selected": chosen})
    body = {"token": uuid.uuid4().hex, "bank": drawn["bank"], "answers": answers}
    if topic_id is not None:
        body["topic_id"] = topic_id
    sent = await site.client.post("/api/subjects/demo/attempts", json=body, headers=page_only)
    assert sent.status_code == 200, sent.text
    return sent.json()["id"]
