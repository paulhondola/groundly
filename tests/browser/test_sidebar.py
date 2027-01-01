"""The sidebar: every course with one live line, in the open column, the folded strip and the
phone's list, in Chromium against the committed build. Most of it is read from replies a test
sets, so that states which can't be produced at will are all shown."""

import asyncio
import json
import re
from dataclasses import dataclass, field

import pytest
from groundly_contracts.api import RunEvent
from playwright.async_api import Page, expect

from tests.browser.course import LEDGER, ask, draft, index, map_course, open_tab, tree
from tests.browser.test_appearance import REFUSED
from tests.browser.test_course_tabs import index_job, start
from tests.browser.test_jobs_panel import gate, hub, listeners
from tests.browser.test_runs import RAN, SLEEP, asked, job, now
from tests.integration.test_runs import _mapped, _submit_questions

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


@pytest.mark.parametrize(
    ("state", "kind", "name"),
    [
        ("running", "index", "Stop reading files in demo"),
        ("queued", "index", "Cancel reading files in demo"),
    ],
)
async def test_a_refused_stop_shows_its_cause(site, page, state, kind, name):
    world = await World().serve(page)
    world.jobs = [index_job(7, state, kind=kind)]

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": "that job has already finished"})

    await page.route("**/api/jobs/7/cancel", refuse)
    await page.goto(f"{site.url}/settings")
    await courses(page).get_by_role("button", name=name).click()
    cause = courses(page).get_by_text("that job has already finished")
    await expect(cause).to_be_visible()
    await page.wait_for_timeout(500)
    await expect(cause).to_be_visible()
    await expect(courses(page).get_by_role("alert")).to_have_count(0)
    await focus(page)  # reads the job list again
    await expect(cause).to_have_count(0)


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


@pytest.mark.parametrize("state", ["running", "failed"])
async def test_a_first_import_shows_in_activity_until_its_course_exists(site, page, state):
    world = await World().serve(page)
    world.jobs = [index_job(4, state, kind="import", subject="incoming", error="the bundle is bad")]
    await page.goto(f"{site.url}/settings")
    await expect(row(page)).to_be_visible()
    await expect(page.get_by_role("region", name="Jobs")).to_contain_text("incoming")
    await expect(row(page, "incoming")).to_have_count(0)
    world.subjects = [info(), info("incoming", created_at=now())]
    await focus(page)
    await expect(row(page, "incoming")).to_be_visible()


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
    await dialog.get_by_role("textbox").click()  # the dialog is not "beside" the sidebar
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
