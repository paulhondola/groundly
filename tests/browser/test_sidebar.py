"""The sidebar: every course with one live line, in the open column, the folded strip and the
phone's list, in Chromium against the committed build. Most of it is read from replies a test
sets, so that states which can't be produced at will are all shown."""

import asyncio
import json
import re
from dataclasses import dataclass, field

import pytest
from groundly_contracts.api import RunEvent
from groundly_server.modules.jobs.domain import Job
from playwright.async_api import Page, expect

from tests.browser.course import LEDGER, MARKUP, ask, draft, index, map_course, open_tab, tree
from tests.browser.test_appearance import REFUSED
from tests.browser.test_course_tabs import index_job, start
from tests.browser.test_jobs_panel import gate, hub, listeners
from tests.browser.test_runs import RAN, SLEEP, asked, job, now
from tests.browser.test_settings import add_job
from tests.browser.test_sharing import (
    button,
    course_form,
    last_job_succeeds,
    no_wider_than_the_window,
)
from tests.integration.test_import_http import _held_build
from tests.integration.test_runs import _mapped, _submit_questions
from tests.server.bundles import sound_bundle

__all__ = ["gate"]

PAST = "2000-01-01T00:00:00+00:00"
MADE = now(-3600)


def info(name: str = "demo", **over) -> dict:
    """A course as the course list gives it."""
    source = {"name": "lectures", "kind": "folder", "mode": "linked", "available": True}
    return {
        "name": name,
        "title": None,
        "created_at": MADE,
        "materials": 1,
        "indexed": True,
        "mapped": True,
        "sources": [source],
        "waiting": 0,
        "failed": 0,
    } | over


def standing(name: str = "demo", **over) -> dict:
    return {
        "subject": name,
        "topics": 0,
        "mastered": 0,
        "awaiting_review": 0,
        "bank": "b1",
    } | over


@dataclass
class World:
    """What Core answers the sidebar; a test changes it and the page reads again."""

    subjects: list[dict] = field(default_factory=lambda: [info()])
    broken: list[dict] = field(default_factory=list)
    standings: list[dict] = field(default_factory=lambda: [standing()])
    unread: list[dict] = field(default_factory=list)
    jobs: list[dict] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)

    async def serve(self, page: Page) -> "World":
        replies = {
            "subjects": lambda: {"subjects": self.subjects, "broken": self.broken},
            "progress": lambda: {"subjects": self.standings, "broken": self.unread},
            "jobs": lambda: {"jobs": self.jobs},
        }

        def fulfil(name: str):
            async def handler(route):
                self.reads.append(name)
                await route.fulfill(json=replies[name]())

            return handler

        for name in replies:
            await page.route(f"**/api/{name}", fulfil(name))
        return self


def stored(answered: int = 3, asked_: int = 10, bank: str = "b1") -> str:
    """A test of the whole course as the test page keeps it."""
    questions = [
        {"id": i, "topic_id": 1, "stem": "s", "code": None, "kind": "open", "options": []}
        for i in range(1, asked_ + 1)
    ]
    answers = {str(i): {"selected": [], "text": "a"} for i in range(1, answered + 1)}
    return json.dumps(
        {
            "n": 10,
            "bank": bank,
            "token": "t",
            "questions": questions,
            "answers": answers,
            "checks": {},
            "current": 0,
            "savedAt": 1,
        }
    )


async def keep(page: Page, area: str, key: str, value: str) -> None:
    await page.evaluate("([a, k, v]) => window[a].setItem(k, v)", [area, key, value])


def courses(page: Page):
    return page.get_by_role("navigation", name="Courses", exact=True)


def row(page: Page, name: str = "demo"):
    return courses(page).get_by_role("link", name=name, exact=True)


def line(page: Page, name: str = "demo"):
    """The line that describes a row's link."""
    return courses(page).locator(f"[id='line-{name}']")


def strip_link(page: Page, name: str):
    return courses(page).get_by_role("link", name=re.compile(f"^{name}"))


def opener(page: Page):
    return courses(page).get_by_role("button", name="Open the sidebar")


def folder(page: Page):
    return courses(page).get_by_role("button", name="Fold the sidebar")


async def focus(page: Page) -> None:
    await page.evaluate("window.dispatchEvent(new Event('focus'))")


# The table of the spec, highest first: the line, and what makes it hold.
def _broken_course(w: World, _: dict) -> None:
    w.subjects = []
    w.broken = [{"name": "demo", "error": "This course's data can't be read"}]


def _jobs(*found: dict):
    return lambda w, _: w.jobs.extend(found)


def _standing(**over):
    return lambda w, _: w.standings[0].update(over)


def _unfinished(_: World, kept: dict) -> None:
    kept["sessionStorage"] = {"groundly:test:demo:all": stored()}


def _new_questions(w: World, kept: dict) -> None:
    w.jobs.append(job(12, topic=2, state="succeeded", questions=8))
    kept["localStorage"] = {"groundly:seen:demo": PAST}


def _folder(w: World, _: dict) -> None:
    w.subjects[0]["sources"][0]["available"] = False


def _not_read(w: World, _: dict) -> None:
    w.subjects[0]["waiting"] = 12


def _unmapped(w: World, _: dict) -> None:
    w.subjects[0]["mapped"] = False


def _no_progress(w: World, _: dict) -> None:
    w.standings = []
    w.unread = [{"name": "demo", "error": "This course's data can't be read"}]


TABLE = {
    "broken": ("Can't be opened", _broken_course),
    "reading": (
        "Reading files, 41 read",
        _jobs(index_job(2, "running", files={"read": 41, "failed": 0})),
    ),
    "writing": (
        "Writing questions, 8 stored",
        _jobs(job(3, topic=3, state="running", questions=8)),
    ),
    "importing": ("Importing", _jobs(index_job(4, "running", kind="import"))),
    "stopping": ("Stopping", _jobs(index_job(5, "cancelling"))),
    "waiting": ("Waiting to grade answers", _jobs(job(6, flow="grade", state="queued"))),
    "files": (
        "2 files couldn't be read",
        _jobs(index_job(7, "succeeded", files={"read": 3, "failed": 2})),
    ),
    "early": ("Reading stopped early", _jobs(index_job(8, "failed", error="disk full"))),
    "failed": ("Writing questions failed", _jobs(job(9, topic=1))),
    "unfinished": ("Unfinished test, 3 of 10", _unfinished),
    "awaiting": ("3 answers not graded yet", _standing(awaiting_review=3)),
    "new": ("8 new questions", _new_questions),
    "folder": ("Folder not connected", _folder),
    "not_read": ("12 files not read yet", _not_read),
    "unmapped": ("No topic map yet", _unmapped),
    "progress": ("Progress can't be read", _no_progress),
    "mastered": ("7 of 16 mastered", _standing(topics=16, mastered=7)),
}
# Pairs that can't hold together: a course that can't be opened has no listing; one reading is
# the newest or the other is; a course without a standing has neither answers nor topics.
NEVER = {
    ("broken", "folder"),
    ("broken", "not_read"),
    ("broken", "unmapped"),
    ("files", "early"),
    ("awaiting", "progress"),
    ("progress", "mastered"),
}


@pytest.mark.parametrize("higher", list(TABLE))
async def test_each_line_shows_under_its_condition_and_beats_those_below(site, page, higher):
    world = await World().serve(page)
    await page.goto(f"{site.url}/settings")
    names = list(TABLE)
    below = [n for n in names[names.index(higher) + 1 :] if (higher, n) not in NEVER]
    text = TABLE[higher][0]
    for lower in [None, *below]:
        world.subjects, world.broken = [info()], []
        world.standings, world.unread, world.jobs = [standing()], [], []
        kept: dict = {}
        # The lower first, so that a condition which replaces the standings has the last word.
        for name in [n for n in (lower, higher) if n]:
            TABLE[name][1](world, kept)
        await page.evaluate("localStorage.clear(); sessionStorage.clear()")
        for area, values in kept.items():
            for key, value in values.items():
                await keep(page, area, key, value)
        await page.reload()
        await expect(line(page), f"{higher} over {lower}").to_have_text(text)


async def test_each_other_wording_of_a_line(site, page):
    world = await World().serve(page)
    cases = {
        "Import failed": index_job(1, "failed", kind="import"),
        "Grading answers, 2 graded": job(2, flow="grade", state="running", reviews=2),
        "Waiting to make the map": job(3, flow="map", state="queued"),
        "Waiting to write questions": job(4, state="queued"),
        "Waiting to import": index_job(5, "queued", kind="import"),
        "Waiting to read files": index_job(6, "queued"),
        "1 file couldn't be read": index_job(7, "succeeded", files={"read": 0, "failed": 1}),
        "1 new question": job(8, state="succeeded", questions=1),
    }
    await page.goto(f"{site.url}/settings")
    await keep(page, "localStorage", "groundly:seen:demo", PAST)
    for text, found in cases.items():
        world.jobs = [found]
        await focus(page)
        await expect(line(page)).to_have_text(text)
    world.jobs = []
    world.subjects = [info(waiting=1)]
    await focus(page)
    await expect(line(page)).to_have_text("1 file not read yet")
    await expect(courses(page).locator("[data-mark=trouble]")).to_have_count(1)
    world.subjects = [info(waiting=0)]
    await focus(page)
    await expect(line(page)).to_have_text("")
    await expect(courses(page).locator("[data-mark=trouble]")).to_have_count(0)


async def test_a_name_with_a_space_is_still_described_by_its_line(site, page):
    world = await World().serve(page)
    world.subjects = []
    world.broken = [{"name": "my folder", "error": "bad name"}]
    await page.goto(f"{site.url}/settings")
    await expect(row(page, "my folder")).to_have_accessible_description("Can't be opened")


async def test_a_failure_shows_though_a_later_job_was_asked_for_first(site, page):
    world = await World().serve(page)
    # The run asked for first waited, and ended after the one asked for later had stored two.
    world.jobs = [
        job(2, topic=1, state="succeeded", finished=now(), questions=2),
        job(1, topic=1, finished=now(10)),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text("Writing questions failed")


@pytest.mark.parametrize("kind", ["run", "reading"])
async def test_a_stopped_job_never_hides_a_failure(site, page, kind):
    world = await World().serve(page)
    if kind == "run":
        world.jobs = [job(2, topic=1, state="cancelled", finished=now(10)), job(1, topic=1)]
        text = "Writing questions failed"
    else:
        world.jobs = [
            index_job(2, "cancelled", finished_at=now(10)),
            index_job(1, "failed"),
        ]
        text = "Reading stopped early"
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text(text)


async def test_no_line_shows_before_the_jobs_were_read(site, page):
    world = await World().serve(page)
    world.standings = [standing(topics=16, mastered=7)]
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.fulfill(json={"jobs": []})

    await page.route("**/api/jobs", hold)
    await page.goto(f"{site.url}/settings")
    await expect(row(page)).to_be_visible()
    await page.wait_for_timeout(500)
    assert "progress" in world.reads
    await expect(line(page)).to_have_text("")
    release.set()
    await expect(line(page)).to_have_text("7 of 16 mastered")


async def test_a_course_with_the_same_name_in_another_case_keeps_its_own_job(site, page):
    world = await World().serve(page)
    world.subjects = [info("apd"), info("APD")]
    world.jobs = [
        index_job(2, "running", subject="APD"),
        index_job(1, "queued", subject="apd"),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "APD")).to_have_text("Reading files")
    await expect(line(page, "apd")).to_have_text("Waiting to read files")


async def test_a_working_runs_count_rises_without_a_reload(run_site, page):
    rc = run_site
    topic_id, question = await _mapped(rc)
    other = question | {"stem": f"{question['stem']} Explain why."}
    rc.script(
        _submit_questions(topic_id, question),
        {"sleep": 3},
        _submit_questions(topic_id, other),
        SLEEP,
    )
    await page.goto(f"{rc.url}/settings")
    await expect(row(page)).to_be_visible()
    await listeners(rc.app, 1)
    await rc.start("write", topic_id=topic_id)
    await expect(line(page)).to_have_text("Writing questions, 1 stored", timeout=RAN)
    await expect(line(page)).to_have_text("Writing questions, 2 stored", timeout=RAN)


async def test_stop_on_a_row_stops_its_run(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/settings")
    await expect(row(page)).to_be_visible()
    job_id = await rc.start("map")
    await expect(line(page)).to_have_text("Making the map", timeout=RAN)
    await row(page).focus()
    await page.keyboard.press("Tab")
    stop = courses(page).get_by_role("button", name="Stop your agent in demo")
    await expect(stop).to_be_focused()
    await expect(stop).to_have_css("opacity", "1")
    await page.keyboard.press("Enter")
    assert (await rc.finished(job_id))["state"] == "cancelled"
    await expect(stop).to_have_count(0)
    await expect(row(page)).to_be_focused()


@pytest.mark.parametrize(
    ("state", "kind", "name"),
    [
        ("running", "index", "Stop reading files in demo"),
        ("queued", "index", "Cancel reading files in demo"),
        ("running", "import", "Stop importing in demo"),
    ],
)
async def test_a_refused_stop_shows_its_cause(site, page, state, kind, name):
    world = await World().serve(page)
    world.jobs = [index_job(7, state, kind=kind)]
    reply = asyncio.Event()
    reply.set()

    async def refuse(route):
        await reply.wait()
        await route.fulfill(status=409, json={"detail": "that job has already finished"})

    await page.route("**/api/jobs/7/cancel", refuse)
    await page.goto(f"{site.url}/settings")
    stop = courses(page).get_by_role("button", name=name)
    await stop.click()
    cause = courses(page).get_by_text("that job has already finished")
    await expect(cause).to_be_visible()
    await expect(courses(page).get_by_role("alert")).to_have_count(0)
    await focus(page)  # reads the job list again
    await page.wait_for_timeout(2500)
    await expect(cause).to_be_visible()
    reply.clear()
    await stop.click()
    await expect(cause).to_have_count(0)
    reply.set()
    await expect(cause).to_be_visible()
    world.jobs = [index_job(7, "succeeded", kind=kind)]
    await focus(page)
    await expect(cause).to_have_count(0)


async def test_a_refusal_on_one_row_stays_when_another_is_stopped(site, page):
    world = await World().serve(page)
    world.subjects = [info("one"), info("two")]
    world.jobs = [index_job(1, "running", subject="one"), index_job(2, "running", subject="two")]

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": "that job has already finished"})

    await page.route("**/api/jobs/*/cancel", refuse)
    await page.goto(f"{site.url}/settings")
    causes = courses(page).get_by_text("that job has already finished")
    for count, name in enumerate(("one", "two"), 1):
        await courses(page).get_by_role("button", name=f"Stop reading files in {name}").click()
        await expect(causes).to_have_count(count)


async def test_opening_a_course_clears_its_failure_for_good(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    failed = job(90, topic=None, flow="map", finished=now())

    async def jobs(route):
        await route.fulfill(json={"jobs": [failed]})

    await page.route("**/api/jobs", jobs)
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text("Making the map failed")
    await row(page).click()
    await expect(row(page)).to_have_attribute("aria-current", "page")
    await expect(line(page)).not_to_have_text("Making the map failed")
    await page.wait_for_function("localStorage.getItem('groundly:seen:demo') !== null")
    await courses(page).get_by_role("link", name="Settings").click()
    await page.wait_for_url("**/settings")  # or the reload cancels this navigation
    await expect(line(page)).to_have_text("No topic map yet")
    await page.reload()
    await expect(line(page)).to_have_text("No topic map yet")


async def test_opening_a_course_clears_its_new_questions_for_good(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    written = job(90, state="succeeded", finished=now(), questions=8)

    async def jobs(route):
        await route.fulfill(json={"jobs": [written]})

    await page.route("**/api/jobs", jobs)
    await page.goto(f"{site.url}/settings")
    await keep(page, "localStorage", "groundly:seen:demo", PAST)
    await page.reload()
    await expect(line(page)).to_have_text("8 new questions")
    await row(page).click()
    await page.wait_for_function(f"localStorage.getItem('groundly:seen:demo') !== '{PAST}'")
    await courses(page).get_by_role("link", name="Settings").click()
    await page.wait_for_url("**/settings")  # or the reload cancels this navigation
    await expect(line(page)).to_have_text("No topic map yet")
    await page.reload()
    await expect(line(page)).to_have_text("No topic map yet")


def import_job(job_id: int, state: str, subject: str = "incoming", **fields) -> dict:
    return index_job(job_id, state, kind="import", subject=subject, **fields)


def main(page: Page):
    return page.get_by_role("main")


async def leave_for_settings(page: Page) -> None:
    await courses(page).get_by_role("link", name="Settings").click()
    await page.wait_for_url("**/settings")  # or a reload cancels this navigation


async def test_an_import_into_a_new_course_has_a_row_until_the_course_exists(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "queued")]
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "incoming")).to_have_text("Waiting to import")
    for progress, text in (({"done": 429, "total": 1000}, "Importing, 42%"), (None, "Importing")):
        world.jobs = [import_job(4, "running", progress=progress)]
        await focus(page)
        await expect(line(page, "incoming")).to_have_text(text)
    world.jobs = [import_job(4, "running", progress={"done": 0, "total": 0})]
    await page.set_viewport_size({"width": 1000, "height": 800})
    await focus(page)
    await expect(strip_link(page, "incoming")).to_have_accessible_name("incoming, Importing")
    await page.set_viewport_size({"width": 1280, "height": 800})
    # Finished after the list was read.
    world.jobs = [import_job(4, "succeeded", finished_at=now(60))]
    await focus(page)
    await page.wait_for_timeout(500)
    await expect(line(page, "incoming")).to_have_text("Importing")
    world.subjects = [info(), info("incoming", created_at=now(), mapped=False)]
    await focus(page)
    await expect(line(page, "incoming")).to_have_text("No topic map yet")
    await expect(row(page, "incoming")).to_have_count(1)


async def test_the_percentage_rises_by_itself(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "running", progress={"done": 10, "total": 100})]
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "incoming")).to_have_text("Importing, 10%")
    world.jobs = [import_job(4, "running", progress={"done": 60, "total": 100})]
    await expect(line(page, "incoming")).to_have_text("Importing, 60%")
    world.jobs = [import_job(4, "succeeded", finished_at=now(60))]
    await expect(line(page, "incoming")).to_have_text("Importing")
    await page.wait_for_timeout(1500)
    world.reads.clear()
    await page.wait_for_timeout(2500)
    assert "jobs" not in world.reads


def cause_of(name: str) -> str:
    return f"There is no course named {name} now. Retry imports the bundle under that name."


@pytest.mark.parametrize(
    ("state", "error", "text", "cause"),
    [
        ("failed", "the bundle is bad", "Import failed", "the bundle is bad"),
        ("interrupted", None, "Import stopped early", "Groundly stopped before this finished."),
    ],
)
async def test_a_failed_import_stays_until_it_is_opened(site, page, state, error, text, cause):
    world = await World().serve(page)
    world.jobs = [import_job(4, state, error=error)]
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "incoming")).to_have_text(text)
    await page.reload()
    await expect(line(page, "incoming")).to_have_text(text)
    await row(page, "incoming").click()
    await expect(main(page).get_by_role("heading", name=text)).to_be_visible()
    await expect(main(page).get_by_text(cause, exact=True)).to_be_visible()
    await expect(main(page).get_by_text(cause_of("incoming"))).to_be_visible()
    await expect(main(page).get_by_role("button", name="Retry")).to_be_visible()
    await expect(line(page, "incoming")).to_have_text(text)
    await leave_for_settings(page)
    await expect(row(page, "incoming")).to_have_count(0)
    await page.reload()
    await expect(row(page)).to_be_visible()
    await expect(row(page, "incoming")).to_have_count(0)
    await expect(page.get_by_role("region", name="Jobs")).to_contain_text("incoming")


@pytest.mark.parametrize(
    ("state", "text"), [("failed", "Import failed"), ("interrupted", "Import stopped early")]
)
async def test_a_course_removed_after_a_failed_import_over_it_keeps_the_row_until_opened(
    site, page, state, text
):
    world = await World().serve(page)
    world.jobs = [import_job(4, state, "demo", error="the bundle is bad")]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text(text)
    world.subjects = []
    await focus(page)
    await expect(line(page)).to_have_text(text)
    await row(page).click()
    await expect(main(page).get_by_text("the bundle is bad")).to_be_visible()
    await expect(main(page).get_by_text(cause_of("demo"))).to_be_visible()
    await expect(main(page)).not_to_contain_text("No course was made")
    await leave_for_settings(page)
    await expect(row(page)).to_have_count(0)


async def test_an_import_that_just_succeeded_shows_as_importing(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "running")]
    await page.goto(f"{site.url}/s/incoming")
    stop = main(page).get_by_role("button", name="Stop")
    await expect(stop).to_be_visible()
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.fulfill(json={"subjects": world.subjects, "broken": []})

    await page.route("**/api/subjects", hold)
    world.jobs = [import_job(4, "succeeded", finished_at=now(60))]
    await expect(stop).to_have_count(0)
    await expect(main(page).get_by_text("Importing", exact=True)).to_be_visible()
    await expect(main(page).get_by_role("button")).to_have_count(0)
    await expect(main(page).get_by_role("alert")).to_have_count(0)
    await expect(main(page)).not_to_contain_text("There is no course named")
    world.subjects = [info(), info("incoming", created_at=now())]
    await focus(page)
    release.set()
    await expect(main(page).get_by_role("navigation", name="Course")).to_be_visible()
    await expect(main(page).get_by_text("Importing", exact=True)).to_have_count(0)


async def test_retry_on_a_failed_import_makes_the_course(site, page, tmp_path):
    path = sound_bundle(tmp_path)
    params = {"path": str(path), "replace": False}
    failed = Job(
        "import",
        "apd",
        None,
        state="failed",
        created_at=now(-5),
        finished_at=now(-1),
        error="the bundle was not there",
        params=params,
    )
    await add_job(site, failed)
    await page.goto(f"{site.url}/settings")
    await row(page, "apd").click()
    await page.wait_for_url("**/s/apd")
    # The client router moves the focus to the body a moment after it navigates.
    await page.wait_for_function("document.activeElement === document.body")
    retry = main(page).get_by_role("button", name="Retry")
    await retry.focus()
    await page.keyboard.press("Enter")
    await expect(main(page).get_by_role("navigation", name="Course")).to_be_visible()
    # The course's own row, under the title the bundle gives it.
    await expect(row(page, "Parallel algorithms")).to_have_count(1)
    await expect(row(page, "apd")).to_have_count(0)


async def test_a_refused_retry_says_why(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "failed", error="the bundle is bad")]

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": "a course named incoming exists"})

    await page.route("**/api/jobs/4/retry", refuse)
    await page.goto(f"{site.url}/s/incoming")
    await main(page).get_by_role("button", name="Retry").click()
    await expect(main(page).get_by_role("alert")).to_have_text("a course named incoming exists")
    await expect(line(page, "incoming")).to_have_text("Import failed")


async def test_the_focus_stays_on_the_page_when_stopping_takes_the_button(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "running")]

    async def cancel(route):
        world.jobs = [import_job(4, "cancelling")]
        await route.fulfill(json=world.jobs[0])

    await page.route("**/api/jobs/4/cancel", cancel)
    await page.goto(f"{site.url}/s/incoming")
    stop = main(page).get_by_role("button", name="Stop")
    await stop.focus()
    await page.keyboard.press("Enter")
    await expect(stop).to_have_count(0)
    await expect(main(page).get_by_text("Stopping")).to_be_visible()
    await expect(page.locator("main [tabindex='-1']")).to_be_focused()


async def test_two_new_imports_have_two_rows(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(2, "queued", "two"), import_job(1, "running", "one")]

    async def cancel(route):
        world.jobs = [import_job(2, "cancelled", "two"), import_job(1, "running", "one")]
        await route.fulfill(json=world.jobs[0])

    await page.route("**/api/jobs/2/cancel", cancel)
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "one")).to_have_text("Importing")
    await expect(line(page, "two")).to_have_text("Waiting to import")
    await courses(page).get_by_role("button", name="Cancel importing in two").click()
    await expect(row(page, "two")).to_have_count(0)
    await expect(row(page, "one")).to_have_count(1)


async def test_a_cancelled_import_leaves_no_row(site, page):
    world = await World().serve(page)
    world.jobs = [
        import_job(1, "cancelled", "stopped"),
        import_job(2, "failed", "again", finished_at=now(-100)),
        import_job(3, "succeeded", "again", finished_at=now(-50)),
        import_job(4, "failed", "read", finished_at=now(-100)),
        index_job(5, "succeeded", subject="read", finished_at=now(-50)),
        import_job(6, "failed", "shown"),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(row(page, "shown")).to_be_visible()
    for name in ("stopped", "again", "read"):
        await expect(row(page, name)).to_have_count(0)


async def test_an_import_beside_a_course_of_the_same_name_in_another_case_has_no_row_of_its_own(
    site, page
):
    world = await World().serve(page)
    world.jobs = [import_job(1, "running", "DEMO")]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text("Importing")
    await expect(row(page, "DEMO")).to_have_count(0)


async def test_a_failed_import_on_a_phone(site, page):
    world = await World().serve(page)
    world.subjects = []
    world.jobs = [import_job(4, "failed", error="the bundle is bad")]
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(site.url)
    await expect(line(page, "incoming")).to_have_text("Import failed")
    await expect(course_form(page)).to_have_count(0)
    await no_wider_than_the_window(page)
    await row(page, "incoming").click()
    await expect(main(page).get_by_role("button", name="Retry")).to_be_visible()
    await no_wider_than_the_window(page)


@pytest.mark.parametrize("late_reply", [False, True])
async def test_an_import_sent_from_the_phones_form_focuses_its_row(
    site, page, tmp_path, monkeypatch, late_reply
):
    bundle = sound_bundle(tmp_path)
    await page.set_viewport_size({"width": 375, "height": 800})
    reply = asyncio.Event()

    async def hold(route):
        response = await route.fetch()
        await reply.wait()
        await route.fulfill(response=response)

    if late_reply:
        await page.route("**/api/import", hold)
    async with _held_build(monkeypatch) as (_, release):
        await page.goto(site.url)
        await course_form(page).fill(str(bundle))
        await course_form(page).press("Enter")
        await button(page, "Import").focus()
        await page.keyboard.press("Enter")
        await expect(row(page, "apd")).to_be_visible()
        await expect(course_form(page)).to_have_count(0)
        reply.set()
        await expect(row(page, "apd")).to_be_focused()
        settings = courses(page).get_by_role("link", name="Settings")
        await settings.focus()
        await page.wait_for_timeout(2500)  # the job list is read again meanwhile
        await expect(settings).to_be_focused()
        release.set()
        await last_job_succeeds(site, 1)


async def test_an_import_from_elsewhere_takes_no_focus(site, page):
    world = await World().serve(page)
    world.subjects = []
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(site.url)
    await course_form(page).fill("/somewhere/apd.groundly")
    world.jobs = [import_job(4, "running")]
    await focus(page)
    await expect(row(page, "incoming")).to_be_visible()
    await expect(course_form(page)).to_have_count(0)
    await page.wait_for_timeout(500)
    await expect(row(page, "incoming")).not_to_be_focused()


async def test_markup_in_an_imports_cause_shows_as_text(site, page):
    world = await World().serve(page)
    world.jobs = [import_job(4, "failed", error=MARKUP)]
    await page.goto(f"{site.url}/s/incoming")
    await expect(main(page).get_by_text(MARKUP)).to_be_visible()
    assert await page.evaluate("window.hacked") is None


async def test_an_import_stopped_early_says_so_and_a_placed_one_does_not(site, page):
    world = await World().serve(page)
    world.subjects = [info("asked"), info("placed", created_at=now(-10))]
    world.jobs = [
        index_job(4, "interrupted", kind="import", subject="asked"),
        index_job(5, "interrupted", kind="import", subject="placed", created_at=now(-60)),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(line(page, "asked")).to_have_text("Import stopped early")
    await expect(line(page, "placed")).to_have_text("")


async def test_an_earlier_course_of_the_same_name_leaves_no_line(site, page):
    world = await World().serve(page)
    world.subjects = [info(created_at=now(), mapped=False)]
    world.standings = [standing(bank="new")]
    before = now(-1000)
    world.jobs = [
        job(1, topic=1, finished=before),
        index_job(2, "failed", finished_at=before),
        job(3, topic=2, state="succeeded", finished=before, questions=8),
    ]
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.fulfill(json={"subjects": world.standings, "broken": []})

    await page.route("**/api/progress", hold)
    await page.goto(f"{site.url}/settings")
    await keep(page, "localStorage", "groundly:seen:demo", PAST)
    await keep(page, "sessionStorage", "groundly:test:demo:all", stored(bank="old"))
    await page.reload()
    await expect(line(page)).to_have_text("No topic map yet")
    await page.wait_for_timeout(500)
    await expect(line(page)).to_have_text("No topic map yet")
    release.set()
    await page.wait_for_timeout(500)
    await expect(line(page)).to_have_text("No topic map yet")


@pytest.mark.parametrize(
    ("flow", "nothing", "broke"),
    [
        ("map", "Made no map", "Making the map failed"),
        ("write", "Wrote no questions", "Writing questions failed"),
        ("grade", "Graded no answers", "Grading answers failed"),
    ],
)
async def test_a_run_that_stored_nothing_has_its_own_line(site, page, flow, nothing, broke):
    world = await World().serve(page)
    world.jobs = [job(1, flow=flow, state="succeeded")]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text(nothing)
    world.jobs = [job(2, flow=flow, state="interrupted")]
    await focus(page)
    await expect(line(page)).to_have_text(broke)


async def test_of_several_failed_runs_the_last_one_is_named(site, page):
    world = await World().serve(page)
    world.jobs = [
        job(3, flow="grade", finished=now()),
        job(2, flow="map", finished=now(20)),
        job(1, topic=1, finished=now(10)),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text("Making the map failed")


async def test_an_imported_course_that_was_removed_has_no_row(site, page):
    world = await World().serve(page)
    world.jobs = [index_job(4, "succeeded", kind="import", subject="gone")]
    await page.goto(f"{site.url}/settings")
    await expect(row(page)).to_be_visible()
    await expect(row(page, "gone")).to_have_count(0)


async def test_a_removed_course_causes_no_reads(site, page):
    world = await World().serve(page)
    world.jobs = [
        job(2, state="running"),
        index_job(1, "succeeded", subject="gone"),
    ]
    await page.goto(f"{site.url}/settings")
    await expect(line(page)).to_have_text("Writing questions")
    await listeners(site.app, 1)
    await page.wait_for_timeout(1500)
    world.reads.clear()
    for _ in range(3):
        (await hub(site.app)).publish("run", RunEvent(id=2, summary="still going"))
        await page.wait_for_timeout(1100)
    assert "jobs" in world.reads
    assert "subjects" not in world.reads
    # A reading of a course the list doesn't hold asks for the list, once.
    world.jobs = [index_job(9, "running", subject="new"), *world.jobs]
    (await hub(site.app)).publish("run", RunEvent(id=2, summary="more"))
    await page.wait_for_timeout(1500)
    (await hub(site.app)).publish("run", RunEvent(id=2, summary="and more"))
    await page.wait_for_timeout(1500)
    assert world.reads.count("subjects") == 1


@pytest.mark.critical
async def test_a_course_made_from_the_terminal_appears_while_it_is_read(site, page, gate):
    gate.set()
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await page.goto(f"{site.url}/settings")
    await expect(row(page)).to_be_visible()
    await listeners(site.app, 1)
    folder_ = site.folder.parent / "fresh"
    folder_.mkdir()
    (folder_ / "b.md").write_text(f"# B\n\n{LEDGER} again\n")
    gate.clear()
    r = await site.client.post("/api/subjects/fresh/index", json={"path": str(folder_)})
    assert r.status_code == 202, r.text
    await expect(row(page, "fresh")).to_be_visible()
    await expect(line(page, "fresh")).to_have_text(re.compile("^Reading files"))
    gate.set()


async def test_a_folded_mark_has_initials_and_names_its_line(site, page):
    world = await World().serve(page)
    world.subjects = [info(title="Operating Systems", mapped=False), info("math")]
    await page.set_viewport_size({"width": 1000, "height": 800})
    await page.goto(f"{site.url}/settings")
    link = courses(page).get_by_role("link", name="Operating Systems, No topic map yet", exact=True)
    await expect(link).to_have_text("OS")
    await expect(courses(page).get_by_role("link", name="math", exact=True)).to_have_text("MA")
    await expect(courses(page).get_by_role("link", name="Settings")).to_be_visible()


@pytest.mark.parametrize("constant", [False, True])
async def test_submitting_a_test_updates_the_row(site, page, constant):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"], "open")
    if constant:
        kept = (await site.client.get("/api/progress")).json()

        async def same(route):
            await route.fulfill(json=kept)

        await page.route("**/api/progress", same)
    await page.goto(f"{site.url}/s/demo/test?n=5")
    await page.get_by_role("textbox").fill("my answer")
    await expect(strip_link(page, "demo")).to_have_accessible_name("demo, Unfinished test, 1 of 1")
    await page.get_by_role("button", name="Submit", exact=True).click()
    await page.wait_for_url("**/attempts/*")
    text = "0 of 1 mastered" if constant else "1 answer not graded yet"
    await expect(line(page)).to_have_text(text)


async def test_the_sidebar_folds_below_1100_px_and_during_a_test(site, page):
    await World().serve(page)
    await page.goto(f"{site.url}/settings")
    await expect(folder(page)).to_be_visible()
    await folder(page).click()
    await expect(opener(page)).to_be_focused()
    assert (await courses(page).bounding_box())["width"] == 72
    await page.reload()
    await expect(opener(page)).to_be_visible()
    await opener(page).click()
    await expect(folder(page)).to_be_visible()
    await page.set_viewport_size({"width": 1099, "height": 800})
    await expect(opener(page)).to_be_visible()
    await page.set_viewport_size({"width": 1100, "height": 800})
    await expect(folder(page)).to_be_visible()
    await page.goto(f"{site.url}/s/demo/test?n=10")
    await expect(opener(page)).to_be_visible()


async def test_folding_during_a_check_loses_nothing(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"])
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route("**/check", hold)
    await page.goto(f"{site.url}/s/demo/test?n=5")
    await page.get_by_role("radio").first.check()
    await page.get_by_role("button", name="Check", exact=True).click()
    await opener(page).click()
    await expect(folder(page)).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(opener(page)).to_be_focused()
    release.set()
    await expect(
        page.locator("main").get_by_text(re.compile("^(Correct|Not correct)"))
    ).to_be_visible()


async def test_opening_it_in_a_narrow_window_is_not_kept(site, page):
    await World().serve(page)
    await page.set_viewport_size({"width": 900, "height": 800})
    await page.goto(f"{site.url}/settings")
    main = page.locator("main")
    await expect(row(page)).to_be_visible()
    before = await main.bounding_box()
    await opener(page).click()
    await expect(folder(page)).to_be_focused()
    after = await main.bounding_box()  # laid over the page, which doesn't move
    assert before and after
    assert (after["x"], after["width"]) == (before["x"], before["width"])
    await page.keyboard.press("Escape")
    await expect(opener(page)).to_be_visible()
    await opener(page).click()
    await page.mouse.click(800, 400)
    await expect(opener(page)).to_be_visible()
    await opener(page).click()
    await courses(page).get_by_role("button", name="Add a course").click()
    dialog = page.get_by_role("dialog", name="Add a course")
    # the dialog is not "beside" the sidebar
    await dialog.get_by_role("textbox", name="Command to add a course").click()
    await page.keyboard.press("Escape")
    await expect(dialog).to_have_count(0)
    await expect(folder(page)).to_be_visible()
    await row(page).click()
    await expect(opener(page)).to_be_visible()
    assert await page.evaluate("localStorage.getItem('groundly:sidebar')") is None


async def test_a_phone_gets_a_list_and_a_way_back(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    await ask(site, LEDGER, (await tree(site))[0]["id"])
    await page.set_viewport_size({"width": 375, "height": 800})

    async def fits() -> None:
        assert await page.evaluate("document.documentElement.scrollWidth") <= 375

    await page.goto(site.url)
    await expect(row(page)).to_be_visible()
    await expect(courses(page).get_by_role("link", name="Settings")).to_be_visible()
    await fits()
    await courses(page).get_by_role("link", name="Settings").click()
    await page.locator("main").get_by_role("link", name="Courses").click()
    await row(page).click()
    await expect(courses(page)).to_have_count(0)
    await fits()
    await page.locator("main").get_by_role("link", name="Courses").click()
    await row(page).click()
    await open_tab(page, "Material")
    await fits()
    await open_tab(page, "Map")
    await page.get_by_role("link", name="Test the whole course").click()
    await page.get_by_role("radio").first.check()
    await fits()
    await page.get_by_role("button", name="Submit", exact=True).click()
    await page.wait_for_url("**/attempts/*")
    await fits()


async def test_the_root_opens_the_last_course_or_the_first_that_opens(site, page):
    world = await World().serve(page)
    world.subjects = [info("one"), info("two")]
    world.broken = [{"name": "bad", "error": "This course's data can't be read"}]
    await page.goto(f"{site.url}/settings")
    await page.goto(site.url)
    await page.wait_for_url("**/s/one")
    await page.go_back()
    await page.wait_for_url("**/settings")
    await row(page, "two").click()
    await page.wait_for_function("localStorage.getItem('groundly:last') === 'two'")
    await page.goto(site.url)
    await page.wait_for_url("**/s/two")
    for gone in ("removed", "bad"):
        await keep(page, "localStorage", "groundly:last", gone)
        await page.goto(site.url)
        await page.wait_for_url("**/s/one")


async def test_the_root_lists_courses_that_all_cannot_be_opened(site, page):
    world = await World().serve(page)
    world.subjects = []
    world.broken = [
        {"name": "one", "error": "sources.toml can't be read"},
        {"name": "two", "error": "This course's data can't be read"},
    ]
    await page.goto(site.url)
    main = page.locator("main")
    for found in world.broken:
        await expect(main).to_contain_text(found["name"])
        await expect(main).to_contain_text(found["error"])
    await expect(line(page, "one")).to_have_text("Can't be opened")
    assert page.url == f"{site.url}/"


@pytest.mark.parametrize("width", [1280, 375])
async def test_a_course_list_that_cannot_be_read_says_so(site, page, width):
    broken = {"now": True}

    async def fail(route):
        if broken["now"]:
            await route.fulfill(status=500, json={"detail": "the courses can't be listed"})
        else:
            await route.fulfill(json={"subjects": [info()], "broken": []})

    await page.route("**/api/subjects", fail)
    await page.set_viewport_size({"width": width, "height": 800})
    await page.goto(site.url)
    nav = courses(page)
    await expect(nav.get_by_text("the courses can't be listed")).to_be_visible()
    await expect(nav.get_by_role("button", name="Try again")).to_be_visible()
    await expect(nav.get_by_role("alert")).to_have_count(0)
    if width == 1280:
        await expect(page.locator("main").get_by_role("alert")).to_have_text(
            "the courses can't be listed"
        )
    await expect(page.get_by_text("groundly index")).to_have_count(0)
    await expect(page.get_by_role("textbox", name="Command to add a course")).to_have_count(0)
    broken["now"] = False
    await nav.get_by_role("button", name="Try again").click()
    if width == 1280:
        await page.wait_for_url("**/s/demo")
    await expect(row(page)).to_be_visible()


@pytest.mark.parametrize("width", [1280, 375])
async def test_no_courses_shows_how_to_add_one(site, page, width):
    await page.set_viewport_size({"width": width, "height": 800})
    await page.goto(site.url)
    command = page.get_by_role("textbox", name="Command to add a course")
    await expect(command).to_have_value("groundly index <name> <folder>")


@pytest.mark.critical
async def test_the_plus_gives_the_command(site, page):
    await World().serve(page)
    await page.goto(f"{site.url}/settings")
    await courses(page).get_by_role("button", name="Add a course").click()
    dialog = page.get_by_role("dialog", name="Add a course")
    await expect(dialog.get_by_role("textbox", name="Command to add a course")).to_have_value(
        "groundly index <name> <folder>"
    )
    await expect(dialog.get_by_role("button", name="Copy")).to_be_visible()


async def test_refused_storage_still_lists_courses(site, page):
    await World().serve(page)
    await page.add_init_script(REFUSED)
    await page.goto(site.url)
    await page.wait_for_url("**/s/demo")
    await expect(row(page)).to_be_visible()
    await folder(page).click()
    await expect(opener(page)).to_be_visible()


async def test_no_load_or_focus_starts_a_service(site, page, gate):
    gate.set()
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    agents, models = asked(page), asked(page, "/api/models")
    searches: list[str] = []
    page.on("request", lambda r: searches.append(r.url) if "/search?" in r.url else None)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(row(page)).to_be_visible()
    box = page.get_by_role("textbox", name="Search in this course")
    await box.fill("ledger")
    await box.press("Enter")
    await expect(page.locator("main")).to_contain_text("groundly://demo/")
    assert len(searches) == 1
    gate.clear()
    (site.folder / "b.md").write_text("# B\n\nanother note\n")
    await start(site)
    await expect(line(page)).to_have_text(re.compile("^Reading files"))
    await focus(page)
    await open_tab(page, "Map")
    await page.goto(site.url)
    await focus(page)
    await page.wait_for_timeout(1500)
    assert agents == [] and models == []
    assert len(searches) == 1


async def test_marks_stand_still_when_asked(site, page):
    world = await World().serve(page)
    world.jobs = [job(1, state="running")]
    await page.goto(f"{site.url}/settings")
    dot = courses(page).locator("[data-mark=dots] circle").first
    await expect(dot).not_to_have_css("animation-name", "none")
    await page.emulate_media(reduced_motion="reduce")
    await expect(dot).to_have_css("animation-name", "none")


async def test_a_test_hides_news_but_not_trouble(site, page):
    world = await World().serve(page)
    world.subjects = [info("news"), info("trouble"), info("live")]
    world.standings = [standing("news", awaiting_review=1)]
    world.jobs = [
        job(1, subject="trouble"),
        job(2, subject="live", state="running"),
    ]
    await page.goto(f"{site.url}/settings")
    badge = courses(page).locator("[data-badge]")
    await expect(badge).to_have_count(1)
    await page.goto(f"{site.url}/s/news/test?n=10")
    for opened in (False, True):
        if opened:
            await opener(page).click()
        await expect(courses(page).locator("[data-mark=trouble]")).to_have_count(1)
        await expect(courses(page).locator("[data-mark=dots]")).to_have_count(1)
        await expect(badge).to_have_count(0)
        await expect(courses(page).locator("[data-mark=dots] circle").first).to_have_css(
            "animation-name", "none"
        )


async def test_states_differ_by_more_than_colour(site, page):
    world = await World().serve(page)
    names = ["calm", "news", "live", "waiting", "trouble"]
    world.subjects = [info(n) for n in names]
    world.standings = [standing("news", awaiting_review=1)]
    world.jobs = [
        job(1, subject="live", state="running"),
        job(2, subject="waiting", state="queued"),
        job(3, subject="trouble"),
    ]
    await page.goto(f"{site.url}/settings")
    shapes = []
    for name in names:
        link = page.get_by_role("link", name=name, exact=True)
        item = courses(page).get_by_role("listitem").filter(has=link)
        shape = await item.locator("[data-mark]").get_attribute("data-mark")
        shapes.append((shape, await item.locator("[data-badge]").count()))
    assert shapes == [("ring", 0), ("ring", 1), ("dots", 0), ("clock", 0), ("trouble", 0)]
    await row(page, "calm").click()
    await expect(row(page, "calm")).to_have_attribute("aria-current", "page")
    bar = courses(page).locator("[data-current-bar]")
    await expect(bar).to_have_count(1)
    assert (await bar.bounding_box())["width"] == 3


async def test_stop_shows_when_a_row_is_pointed_at(site, page):
    await World(jobs=[index_job(2, "running")]).serve(page)
    await page.goto(f"{site.url}/settings")
    stop = courses(page).get_by_role("button", name="Stop reading files in demo")
    await expect(stop).to_have_css("opacity", "0")
    await row(page).hover()
    await expect(stop).to_have_css("opacity", "1")
