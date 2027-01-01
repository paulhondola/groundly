"""The page's buttons start the student's agent, and the strip beside each shows Core's state of
that run: in Chromium on the committed build, with every part real but the agent."""

import asyncio
import re
from datetime import UTC, datetime, timedelta

import pytest
from groundly_bridge.profiles import Unavailable
from groundly_contracts.api import JobEvent, RunEvent
from groundly_server.infra.workers import BridgeUnavailable
from groundly_server.modules.jobs import application as jobs_application
from playwright.async_api import Page, expect

from tests.browser.course import (
    LEDGER,
    UNREACHABLE,
    ask,
    draft,
    index,
    map_course,
    open_topic,
    take,
    tree,
)
from tests.browser.test_appearance import REFUSED
from tests.browser.test_jobs_panel import drop_listeners, gate, hub, listeners
from tests.conftest import indexed
from tests.integration.test_runs import (
    _answered,
    _fill,
    _mapped,
    _submit_questions,
    _submit_tree,
    _tool,
    _topic,
)
from tests.runs import run_core

__all__ = ["gate"]

# A run starts two services and an agent, and the first index of a process loads the chunker.
RAN = 60_000
SEARCH = {"call": "search", "arguments": {"subject": "demo", "query": "circular wait"}}
AGENTS = "**/api/runs/agents"
SLEEP = {"sleep": 120}
MARKUP = "<img src=x onerror=alert(1)><b>done</b>"


def strip(page: Page, kind: str = "Topic map", subject: str = "demo"):
    return page.get_by_role("status", name=f"{kind} run for {subject}")


def button(page: Page, label: str, subject: str = "demo"):
    return page.get_by_role("button", name=f"{label} for {subject}", exact=True)


def create(page: Page, subject: str = "demo"):
    return button(page, "Create topic map", subject)


def asked(page: Page, path: str = "/api/runs/agents") -> list[str]:
    urls: list[str] = []
    page.on("request", lambda r: urls.append(r.url) if r.url.endswith(path) else None)
    return urls


def unavailable(cause: str, command: str | None = None) -> dict:
    agent = {"id": "claude", "label": "Claude", "available": False, "cause": cause}
    return {"agents": [agent | {"install_command": command}]}


async def open_panel(page: Page, site) -> str:
    """The map page with the first topic's panel open; the topic's title."""
    name = (await tree(site))[0]["title"]
    await page.goto(f"{site.url}/s/demo")
    await open_topic(page, name)
    return name


async def record_strips(page: Page) -> None:
    """Keep every text any strip shows from now on."""
    await page.evaluate(
        """() => {
            window.shown = new Set();
            new MutationObserver(() => {
                for (const e of document.querySelectorAll("[role=status]"))
                    window.shown.add(e.innerText);
            }).observe(document.body, { subtree: true, childList: true, characterData: true });
        }"""
    )


def now(seconds: int = 0) -> str:
    """A time as Core writes it."""
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def job(
    job_id: int,
    flow: str = "write",
    topic: int | None = None,
    state: str = "failed",
    finished: str | None = None,
    subject: str = "demo",
    error: str = "the agent stopped",
    **writes: int,
) -> dict:
    """A run as the job list gives it; a live state has no finish time."""
    live = state in ("queued", "running", "cancelling")
    counts = {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0} | writes
    return {
        "id": job_id,
        "kind": "run",
        "subject": subject,
        "sources": None,
        "state": state,
        "created_at": now(),
        "started_at": now(),
        "finished_at": None if live else finished or now(),
        "retry_of": None,
        "error": error if state == "failed" else None,
        "reason": None,
        "run": {
            "flow": flow,
            "topic_id": topic,
            "agent": "claude",
            "gate_writes": counts,
            "isolation": None,
        },
    }


async def listed(page: Page, *jobs: dict) -> None:
    await page.route("**/api/jobs", lambda route: route.fulfill(json={"jobs": list(jobs)}))


async def two_topics(rc) -> list[dict]:
    """A course with two topics, in the map's order."""
    await rc.course()
    first = await _topic(rc)
    words = first["summary"].split()
    second = {"title": " ".join(words[3:6]), "summary": first["summary"]}
    await _tool(rc, "submit_tree", subject="demo", tree=[first, second])
    return await tree(rc)


async def go(page: Page, path: str) -> None:
    """A navigation inside the page, as a link there makes it."""
    await page.evaluate(
        """path => {
            const a = document.createElement("a");
            a.href = path;
            document.body.append(a);
            a.click();
            a.remove();
        }""",
        path,
    )
    await page.wait_for_url(f"**{path}")


async def bad_run(rc, flow: str = "map", **body) -> int:
    """A run that ends badly: the agent stores nothing."""
    rc.script()
    job_id = await rc.start(flow, **body)
    await rc.finished(job_id)
    return job_id


def courses(page: Page):
    return page.get_by_role("navigation", name="Courses", exact=True)


async def leave_and_return(page: Page) -> None:
    """Leave the course for Settings and open it again from its row."""
    await courses(page).get_by_role("link", name="Settings").click()
    await page.wait_for_url("**/settings")  # or the next click cancels this navigation
    await courses(page).get_by_role("link", name="demo", exact=True).click()


async def reopen(page: Page, site) -> None:
    await page.goto(f"{site.url}/settings")
    await courses(page).get_by_role("link", name="demo", exact=True).click()


def seen(page: Page):
    return page.evaluate("localStorage.getItem('groundly:seen:demo')")


async def marked(page: Page, at_least: str) -> None:
    await page.wait_for_function(
        "at => (localStorage.getItem('groundly:seen:demo') ?? '') >= at", arg=at_least
    )


NOTHING = "Finished, but stored nothing"


async def test_a_run_that_failed_during_a_test_is_found_on_the_map(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await _fill(rc, topic_id, 1)
    name = (await tree(rc))[0]["title"]
    await page.goto(f"{rc.url}/s/demo")
    await expect(page.get_by_role("button", name=name).first).to_be_visible()
    await go(page, "/s/demo/test?n=10")
    await bad_run(rc, "write", topic_id=topic_id)
    await page.get_by_role("link", name="demo").first.click()

    above = strip(page, "Question")
    await expect(above).to_contain_text(NOTHING)
    await expect(above).to_contain_text(name)
    panel = await open_topic(page, name)
    await expect(panel.get_by_role("status")).to_contain_text(NOTHING)
    await expect(strip(page, "Question")).to_have_count(1)


async def test_a_run_for_another_topic_shows_above_the_map(run_site, page):
    rc = run_site
    first, second = await two_topics(rc)
    await listed(page, job(9, topic=second["id"], state="running"))
    await page.goto(f"{rc.url}/s/demo")
    panel = await open_topic(page, first["title"])
    above = strip(page, "Question").filter(has_text=second["title"])
    await expect(above).to_contain_text("Working")
    await expect(panel.get_by_role("status")).to_have_text("")
    await page.get_by_role("button", name=second["title"]).first.click()
    await expect(panel.get_by_role("status")).to_contain_text("Working")
    await expect(panel.get_by_role("status")).not_to_contain_text(second["title"])
    await expect(page.get_by_role("status").filter(has_text="Working")).to_have_count(1)


async def test_strips_above_the_map_name_their_topics(run_site, page):
    rc = run_site
    first, second = await two_topics(rc)
    ids = [first["id"], second["id"], 999]
    await listed(page, *(job(n, topic=topic) for n, topic in enumerate(ids, 1)))
    await page.goto(f"{rc.url}/s/demo")
    strips = strip(page, "Question")
    await expect(strips).to_have_count(3)
    for name in (first["title"], second["title"], "Removed topic"):
        await expect(strips.filter(has_text=name)).to_have_count(1)


async def test_a_strip_has_no_title_until_the_map_was_read(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    name = (await tree(rc))[0]["title"]
    await listed(page, job(1, topic=topic_id))
    release = asyncio.Event()
    answer = {"status": 500, "body": "boom"}

    async def hold(route):
        await release.wait()
        if answer:
            await route.fulfill(**answer)
        else:
            real = (await (await route.fetch()).json()) | {"topics": []}
            await route.fulfill(json=real)

    await page.route("**/api/subjects/demo/tree", hold)
    await page.goto(f"{rc.url}/s/demo")
    run = strip(page, "Question")
    await expect(run).to_contain_text("the agent stopped")
    for titled in (name, "Removed topic"):
        await expect(run).not_to_contain_text(titled)
    release.set()
    await expect(page.get_by_role("button", name="Try again")).to_be_visible()
    await expect(run).not_to_contain_text("Removed topic")
    answer.clear()
    await page.get_by_role("button", name="Try again").click()
    await expect(run).to_contain_text("Removed topic")


async def test_a_refused_stop_shows_on_a_strip_above_the_map(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await listed(page, job(9, topic=topic_id, state="running"))
    refusal = {"status": 409, "json": {"detail": "the job can't be stopped now"}}
    await page.route("**/api/jobs/9/cancel", lambda route: route.fulfill(**refusal))
    await page.goto(f"{rc.url}/s/demo")
    await button(page, "Stop run").click()
    await expect(strip(page, "Question").get_by_role("alert")).to_have_text(
        "the job can't be stopped now"
    )


async def test_a_strip_above_the_topics_keeps_the_focus(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await listed(page, job(9, topic=topic_id, state="running"))

    async def cancel(route):
        cancelling = job(9, topic=topic_id, state="cancelling")
        await listed(page, cancelling)
        await route.fulfill(json=cancelling)

    await page.route("**/api/jobs/9/cancel", cancel)
    await page.goto(f"{rc.url}/s/demo")
    stop = button(page, "Stop run")
    await stop.focus()
    await page.keyboard.press("Enter")
    await expect(stop).to_have_count(0)
    await expect(strip(page, "Question")).to_be_focused()


async def test_a_job_under_another_case_refreshes_the_map(run_site, page):
    rc = run_site
    await rc.course()
    topic = await _topic(rc)
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await listeners(rc.app, 1)
    await _tool(rc, "submit_tree", subject="demo", tree=[topic])
    event = JobEvent(id=99, kind="run", subject="DEMO", state="succeeded")
    (await hub(rc.app)).publish("job", event)
    await expect(page.get_by_role("button", name=topic["title"]).first).to_be_visible()


async def test_an_ended_strip_goes_when_the_course_is_opened_again(run_site, page):
    rc = run_site
    await rc.course()
    rc.script()
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text(NOTHING, timeout=RAN)
    finished = (await rc.client.get("/api/jobs")).json()["jobs"][0]["finished_at"]
    await marked(page, finished)
    await leave_and_return(page)
    await expect(create(page)).to_be_visible()
    await expect(strip(page)).to_have_text("")


async def test_a_change_of_query_string_keeps_an_ended_strip(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    # A stopped run shows by the visit alone, with no time kept before this opening.
    await button(page, "Stop run").click()
    await expect(strip(page)).to_contain_text("Stopped", timeout=RAN)
    await page.wait_for_timeout(200)
    await go(page, "/s/demo?from=here")
    await page.wait_for_timeout(500)
    await expect(strip(page)).to_contain_text("Stopped")


@pytest.mark.parametrize("refused", [False, True])
async def test_a_failure_shows_when_nothing_was_stored(run_site, page, refused):
    rc = run_site
    await rc.course()
    await bad_run(rc)
    if refused:
        await page.add_init_script(REFUSED)
    await page.goto(f"{rc.url}/s/demo")
    await expect(strip(page)).to_contain_text(NOTHING)
    # A browser that keeps nothing finds it at every opening.
    await reopen(page, rc)
    await expect(create(page)).to_be_visible()
    await expect(strip(page)).to_contain_text(NOTHING if refused else "")
    if not refused:
        await expect(strip(page)).to_have_text("")


async def test_a_failed_map_run_is_found_after_a_test(run_site, page):
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await go(page, "/s/demo/test?n=10")
    await bad_run(rc)
    await go(page, "/s/demo")
    await expect(strip(page)).to_contain_text(NOTHING)


async def test_a_removed_run_never_hides_a_failure(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    removed = job(3, topic=topic_id, state="cancelled", finished=now(120))
    await listed(page, removed, job(2, topic=topic_id, finished=now(60)))
    await page.goto(f"{rc.url}/s/demo")
    await expect(strip(page, "Question")).to_contain_text("the agent stopped")
    await expect(strip(page, "Question")).not_to_contain_text("Stopped")


async def test_a_run_under_another_case_shows_and_is_seen(run_site, page):
    rc = run_site
    await rc.course()
    finished = now()
    await listed(page, job(5, flow="map", subject="DEMO", finished=finished))
    await page.goto(f"{rc.url}/s/demo")
    await expect(strip(page)).to_contain_text("the agent stopped")
    await marked(page, finished)
    assert await seen(page) == finished
    await page.reload()
    await expect(create(page)).to_be_visible()
    await expect(strip(page)).to_have_text("")


@pytest.mark.parametrize("rejected", [False, True])
async def test_a_working_run_without_results_shows_no_counts(run_site, page, rejected):
    rc = run_site
    topic_id, question = await _mapped(rc)
    bad = _submit_questions(topic_id, question | {"handles": ["no-such-handle"]})
    rc.script(*([bad] if rejected else []), SLEEP)
    job_id = await rc.start("write", topic_id=topic_id)
    async with asyncio.timeout(60):
        while True:
            run = (await rc.client.get(f"/api/jobs/{job_id}")).json()
            writes = run["run"]["gate_writes"]
            if run["state"] == "running" and writes and writes["rejected"] == int(rejected):
                break
            await asyncio.sleep(0.05)
    await open_panel(page, rc)
    await expect(strip(page, "Question")).to_contain_text("Working")
    await expect(strip(page, "Question")).not_to_contain_text("Stored")
    await page.goto(f"{rc.url}/settings")
    activity = page.get_by_role("region", name="Jobs")
    await expect(activity).to_contain_text("running")
    await expect(activity).not_to_contain_text("Stored")


@pytest.mark.parametrize(
    ("chore", "counts"),
    [
        ("map", "Stored no map"),
        ("write", "Stored 0 questions, 0 rejected"),
        ("rejected", "Stored 0 questions, 1 rejected"),
        ("grade", "Reviewed 0 answers"),
    ],
)
async def test_every_chore_that_stored_nothing_says_so(run_site, page, chore, counts):
    rc = run_site
    kind = {"map": "Topic map", "grade": "Grading"}.get(chore, "Question")
    if chore == "map":
        await rc.course()
        rc.script()
        await page.goto(f"{rc.url}/s/demo")
        await create(page).click()
    elif chore == "grade":
        await _answered(rc)
        rc.script()
        attempt = (await rc.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
        await page.goto(f"{rc.url}/s/demo/attempts/{attempt}")
        await button(page, "Grade now").click()
    else:
        topic_id, question = await _mapped(rc)
        bad = _submit_questions(topic_id, question | {"handles": ["no-such-handle"]})
        rc.script(*([bad] if chore == "rejected" else []))
        await open_panel(page, rc)
        await button(page, "Write questions").click()
    run = strip(page, kind)
    await expect(run).to_contain_text(NOTHING, timeout=RAN)
    await expect(run).to_contain_text(counts)
    await expect(run.get_by_text("Done", exact=True)).to_have_count(0)


async def test_a_succeeded_run_without_counts_says_done(run_site, page):
    rc = run_site
    await rc.course()
    uncounted = job(4, flow="map", state="succeeded", finished=now(60))
    uncounted["run"]["gate_writes"] = None
    await listed(page, uncounted)
    await page.goto(f"{rc.url}/s/demo")
    await expect(strip(page)).to_contain_text("Done")
    await expect(strip(page)).not_to_contain_text("stored nothing")
    await expect(strip(page)).not_to_contain_text("Your agent wrote:")


async def test_a_failure_goes_once_a_later_run_ended_well(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    later = job(3, topic=topic_id, state="succeeded", questions=1)
    earlier = job(2, topic=topic_id, finished=now(-1))
    # A failure elsewhere shows that the list and the course were read.
    await listed(page, later, earlier, job(1, topic=999))
    await page.goto(f"{rc.url}/s/demo")
    await expect(strip(page, "Question")).to_have_count(1)
    await expect(strip(page, "Question")).to_contain_text("Removed topic")


async def test_a_stopped_run_keeps_its_strip_on_this_visit(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    await button(page, "Stop run").click()
    await expect(strip(page)).to_contain_text("Stopped", timeout=RAN)
    await marked(page, (await rc.client.get("/api/jobs")).json()["jobs"][0]["finished_at"])
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await page.wait_for_timeout(500)
    await expect(strip(page)).to_contain_text("Stopped")


async def test_an_earlier_courses_runs_do_not_count(run_site, page):
    rc = run_site
    folder = await rc.course()
    await bad_run(rc)
    removed = await rc.client.post("/api/subjects/demo/remove", json={})
    assert removed.status_code == 200, removed.text
    await indexed(rc.client, "demo", path=str(folder))
    jobs = (await rc.client.get("/api/jobs")).json()["jobs"]
    assert any(j["kind"] == "run" for j in jobs), "Activity still lists it"
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await page.wait_for_timeout(500)
    await expect(strip(page)).to_have_text("")


async def test_a_summary_is_named_as_the_agents(run_site, page):
    rc = run_site
    await rc.course()
    topic = await _topic(rc)
    rc.script(_submit_tree(topic), summary="Mapped it.")
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Your agent wrote:", timeout=RAN)
    await expect(strip(page)).to_contain_text("Mapped it.")
    await page.goto(f"{rc.url}/settings")
    activity = page.get_by_role("region", name="Jobs")
    ended = activity.get_by_role("listitem").filter(has_text="Topic map")
    await ended.get_by_role("button", name="demo").click()
    await expect(ended).to_contain_text("Your agent wrote:")
    await expect(ended).to_contain_text("Mapped it.")


@pytest.mark.parametrize(
    ("chore", "label", "sent"),
    [
        ("map", "Create topic map", "course text"),
        ("write", "Write questions", "course text and your progress"),
        ("grade", "Grade now", "course text and your answers"),
    ],
)
async def test_each_run_button_says_what_it_uses_and_sends(run_site, page, chore, label, sent):
    rc = run_site

    async def open_it():
        if chore == "map":
            await page.goto(f"{rc.url}/s/demo")
        elif chore == "write":
            await open_panel(page, rc)
        else:
            await page.goto(f"{rc.url}/s/demo/attempts/{attempt}")

    if chore == "map":
        await rc.course()
    elif chore == "write":
        await _mapped(rc)
    else:
        await _answered(rc)
        attempt = (await rc.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
    sentence = f"This uses your Fake Claude account and sends {sent} to Fake Claude."
    await open_it()
    await expect(button(page, label)).to_have_accessible_description(sentence)
    await expect(page.get_by_text(sentence)).to_be_visible()

    gone = unavailable("Claude Code isn't installed")
    await page.route(AGENTS, lambda route: route.fulfill(json=gone))
    await page.reload()
    await open_it()
    await expect(page.get_by_text("Claude Code isn't installed")).to_be_visible()
    await expect(page.get_by_text("This uses your")).to_have_count(0)


async def test_a_working_runs_counts_reach_the_list(run_site, page):
    rc = run_site
    topic_id, question = await _mapped(rc)
    rc.script({"sleep": 3}, _submit_questions(topic_id, question), SLEEP)
    counts: list[int] = []

    async def keep(response):
        if response.url.endswith("/api/jobs"):
            for j in (await response.json())["jobs"]:
                if j["state"] == "running" and j["run"] and j["run"]["gate_writes"]:
                    counts.append(j["run"]["gate_writes"]["questions"])

    page.on("response", keep)
    await open_panel(page, rc)
    await button(page, "Write questions").click()
    run = strip(page, "Question")
    await expect(run).to_contain_text("Stored 1 question, 0 rejected", timeout=RAN)
    await expect(run).to_contain_text("Working")
    assert 1 in counts


async def test_create_topic_map_runs_and_the_map_appears_without_a_reload(run_site, page):
    rc = run_site
    await rc.course()
    topic = await _topic(rc)
    rc.script(_submit_tree(topic), summary="Mapped it.")
    await page.goto(f"{rc.url}/s/demo")
    await page.evaluate("window.loaded = true")
    await create(page).click()
    await expect(page.get_by_role("button", name=topic["title"]).first).to_be_visible(timeout=RAN)
    assert await page.evaluate("window.loaded") is True


async def test_write_questions_shows_waiting_working_a_step_and_the_counts(run_site, page, gate):
    rc = run_site
    gate.set()
    topic_id, question = await _mapped(rc)
    rc.script(SEARCH, {"sleep": 3}, _submit_questions(topic_id, question), summary="Wrote one.")
    await open_panel(page, rc)
    gate.clear()
    (rc.courses / "demo" / "more.md").write_text(f"# More\n\n{LEDGER}\n")
    r = await rc.client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 202, r.text

    await button(page, "Write questions").click()
    run = strip(page, "Question")
    await expect(run).to_contain_text("Waiting")
    await expect(button(page, "Remove run")).to_be_visible()
    gate.set()
    await expect(run).to_contain_text("Working", timeout=RAN)
    await expect(run).to_contain_text("Searching the course", timeout=RAN)
    await expect(button(page, "Stop run")).to_be_visible()
    await expect(run).to_contain_text("Done", timeout=RAN)
    await expect(run).to_contain_text("Stored 1 question, 0 rejected")
    await expect(run).not_to_contain_text("Wrote one.")
    panel = page.get_by_role("complementary")
    await expect(panel.get_by_text("1 question", exact=True)).to_be_visible()
    await expect(button(page, "Write more questions")).to_be_visible()


async def test_grade_now_reviews_the_answers_and_the_score_stops_being_provisional(run_site, page):
    rc = run_site
    answer_id = await _answered(rc)
    review = {"answer_id": answer_id, "correct": True, "comment": "yes"}
    rc.script({"call": "review_answers", "arguments": {"subject": "demo", "reviews": [review]}})
    attempt = (await rc.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
    await page.goto(f"{rc.url}/s/demo/attempts/{attempt}")
    await expect(page.get_by_text("This score is provisional")).to_be_visible()
    await button(page, "Grade now").click()
    await expect(strip(page, "Grading")).to_contain_text("Reviewed 1 answer", timeout=RAN)
    await expect(page.get_by_text("This score is provisional")).to_have_count(0)
    await expect(page.get_by_text("1 of 1 correct")).to_be_visible()
    await expect(button(page, "Grade now")).to_have_count(0)


async def test_stop_and_remove_work_by_keyboard(run_site, page):
    rc = run_site
    others = []
    rc.script(SLEEP)
    for n in range(5):
        await rc.course(f"other{n}")
        others.append(await rc.start("map", f"other{n}"))
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")

    await create(page).focus()
    await page.keyboard.press("Enter")
    run = strip(page)
    await expect(run).to_contain_text("Waiting")
    await page.keyboard.press("Tab")
    await expect(button(page, "Remove run")).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(run).to_contain_text("Stopped", timeout=RAN)

    await rc.client.post(f"/api/jobs/{others[0]}/cancel", json={})
    await rc.finished(others[0])
    # The focus stayed with the strip, so the next button is one Tab away.
    await expect(create(page)).to_be_visible()
    await page.keyboard.press("Tab")
    await expect(create(page)).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(run).to_contain_text("Working", timeout=RAN)
    await page.keyboard.press("Tab")
    await expect(button(page, "Stop run")).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(run).to_contain_text("Stopped", timeout=RAN)


async def test_the_strip_keeps_the_focus_in_a_phone_sheet(run_site, page):
    rc = run_site
    await _mapped(rc)
    rc.script({"sleep": 3})
    await page.set_viewport_size({"width": 390, "height": 844})
    name = (await tree(rc))[0]["title"]
    await page.goto(f"{rc.url}/s/demo")
    await page.get_by_role("button", name=name).first.click()
    await button(page, "Write questions").focus()
    await page.keyboard.press("Enter")
    sheet = page.get_by_role("dialog")
    await expect(sheet.get_by_role("status")).to_contain_text("Working", timeout=RAN)
    await page.keyboard.press("Tab")
    await expect(button(page, "Stop run")).to_be_focused()
    # The run ends by itself, taking the focused button with it.
    await expect(sheet.get_by_role("status")).to_contain_text(NOTHING, timeout=RAN)
    assert await page.evaluate("document.activeElement.closest('[role=dialog]') !== null")
    assert await page.evaluate("document.activeElement !== document.body")


async def test_the_button_fits_a_phone(run_site, page):
    rc = run_site
    await rc.course()
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    inner = await create(page).bounding_box()
    assert inner and inner["x"] >= 0 and inner["x"] + inner["width"] <= 390, inner


async def test_a_second_click_is_refused_with_the_first_jobs_cause(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    # This tab hears nothing, so it still offers what another one has started.
    await page.route("**/api/events", lambda route: route.abort())
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    job_id = await rc.start("map")
    await create(page).click()
    await expect(page.get_by_text(f"job {job_id} is already doing this")).to_be_visible()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)


async def test_a_double_click_starts_one_run(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    posts = asked(page, "/api/subjects/demo/runs")
    await page.goto(f"{rc.url}/s/demo")
    await create(page).dblclick()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    assert len(posts) == 1
    assert len((await rc.client.get("/api/jobs")).json()["jobs"]) == 2  # the index job and it
    await expect(page.get_by_text("is already doing this")).to_have_count(0)


async def test_a_run_started_and_stopped_elsewhere_shows_in_every_tab(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    second = await page.context.new_page()
    await page.goto(f"{rc.url}/s/demo")
    await second.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await expect(create(second)).to_be_visible()
    await listeners(rc.app, 2)
    job_id = await rc.start("map")
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    await expect(strip(second)).to_contain_text("Working")
    await rc.client.post(f"/api/jobs/{job_id}/cancel", json={})
    await expect(strip(page)).to_contain_text("Stopped", timeout=RAN)
    await expect(strip(second)).to_contain_text("Stopped")
    await expect(create(second)).to_be_visible()


async def test_the_end_of_a_map_run_stays_beside_the_new_map(run_site, page):
    rc = run_site
    await rc.course()
    topic = await _topic(rc)
    rc.script(_submit_tree(topic), summary="Mapped it.")
    second = await page.context.new_page()
    await second.goto(f"{rc.url}/s/demo")
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(page.get_by_role("button", name=topic["title"]).first).to_be_visible(timeout=RAN)
    for tab in (page, second):
        await expect(strip(tab)).to_contain_text("Done", timeout=RAN)
        await expect(strip(tab)).to_contain_text("Stored the map")
        await expect(strip(tab)).to_contain_text("Mapped it.")
        await expect(create(tab)).to_have_count(0)


async def test_a_strip_survives_the_agent_becoming_unavailable(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    gone = unavailable("Claude Code isn't installed")
    await page.route(AGENTS, lambda route: route.fulfill(json=gone))
    await page.reload()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    await button(page, "Stop run").click()
    await expect(strip(page)).to_contain_text("Stopped", timeout=RAN)
    await expect(page.get_by_text("Claude Code isn't installed")).to_be_visible()
    await expect(create(page)).to_have_count(0)


async def test_no_place_asks_for_agents_while_it_offers_nothing(run_site, page):
    rc = run_site
    for subject in ("demo", "other"):
        await rc.course(subject)
        await _tool(rc, "submit_tree", subject=subject, tree=[await _topic(rc, subject)])
    agents = asked(page)
    await page.goto(rc.url)
    await expect(courses(page).get_by_role("listitem")).to_have_count(2)
    await expect(courses(page)).to_contain_text("mastered")
    await page.wait_for_timeout(1500)
    assert agents == []


async def test_a_failed_write_run_shows_its_counts_and_nothing_the_agent_said(run_site, page):
    rc = run_site
    topic_id, question = await _mapped(rc)
    stored = _submit_questions(topic_id, question)
    other = question | {"stem": f"{question['stem']} Explain why."}
    second = _submit_questions(topic_id, other)
    said = {"say": "Two so far."}
    rc.script(stored, second, said, {"sleep": 1}, {"tool_update": "Bash"}, SLEEP)
    await open_panel(page, rc)
    await button(page, "Write questions").click()
    run = strip(page, "Question")
    await expect(run).to_contain_text("the agent left its sandbox rules", timeout=RAN)
    await expect(run).to_contain_text("Stored 2 questions, 0 rejected")
    await expect(run).not_to_contain_text("Two so far.")


async def test_a_run_that_stored_nothing_says_so(run_site, page):
    rc = run_site
    await _mapped(rc)
    rc.script()
    await open_panel(page, rc)
    await button(page, "Write questions").click()
    await expect(strip(page, "Question")).to_contain_text(
        "Stored 0 questions, 0 rejected", timeout=RAN
    )


async def test_an_ended_strip_survives_closing_and_reopening_the_topic_panel(run_site, page):
    rc = run_site
    await _mapped(rc)
    rc.script()
    name = await open_panel(page, rc)
    await button(page, "Write questions").click()
    await expect(strip(page, "Question")).to_contain_text(NOTHING, timeout=RAN)
    await page.get_by_role("button", name="Close panel").click()
    # With the panel closed it stands above the topics, and once it is open again only there.
    await expect(strip(page, "Question")).to_contain_text(name)
    await open_topic(page, name)
    await expect(strip(page, "Question")).to_have_count(1)
    await expect(strip(page, "Question")).to_contain_text(NOTHING)

    # Leaving the page forgets it.
    await leave_and_return(page)
    await open_topic(page, name)
    await expect(button(page, "Write questions")).to_be_visible()
    await expect(strip(page, "Question")).to_have_text("")


async def test_a_mapped_subject_never_flashes_the_map_button(run_site, page):
    rc = run_site
    await _mapped(rc)
    agents = asked(page)
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route("**/api/subjects/demo/tree", hold)
    await page.goto(f"{rc.url}/s/demo")
    await expect(page.get_by_text("deadlock.md")).to_have_count(0)
    await expect(page.get_by_text("Loading…").first).to_be_visible()
    await page.wait_for_timeout(1500)
    await expect(create(page)).to_have_count(0)
    assert agents == []
    release.set()
    await expect(page.get_by_text("Loading…")).to_have_count(0)
    await expect(create(page)).to_have_count(0)


async def test_a_map_made_outside_the_page_hides_the_button_on_focus(run_site, page):
    rc = run_site
    await rc.course()
    topic = await _topic(rc)
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await _tool(rc, "submit_tree", subject="demo", tree=[topic])
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(page.get_by_role("button", name=topic["title"]).first).to_be_visible()
    await expect(create(page)).to_have_count(0)


async def test_grade_now_shows_for_another_attempts_answers(run_site, page):
    rc = run_site
    answer_id = await _answered(rc)
    review = {"answer_id": answer_id, "correct": True, "comment": "yes"}
    await _tool(rc, "review_answers", subject="demo", reviews=[review])
    first = (await rc.client.get("/api/subjects/demo/attempts")).json()["attempts"][0]["id"]
    await take(rc)
    await page.goto(f"{rc.url}/s/demo/attempts/{first}")
    await expect(page.get_by_text("1 of 1 correct")).to_be_visible()
    await expect(page.get_by_text("This score is provisional")).to_have_count(0)
    await expect(button(page, "Grade now")).to_be_visible()


@pytest.mark.parametrize("why", ["queue_full", "no_bridge", "unreachable", "mapped"])
async def test_a_refused_start_says_why(run_site, page, monkeypatch, why):
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    cause = {
        "queue_full": "runs are already waiting — try again when one starts",
        "no_bridge": "the agent bridge isn't answering",
        "unreachable": UNREACHABLE,
        "mapped": "this subject already has a map",
    }[why]
    if why == "queue_full":
        monkeypatch.setattr(jobs_application, "MAX_WAITING_RUNS", 0)
    elif why == "no_bridge":
        rc.bridge.broken = BridgeUnavailable()
    elif why == "unreachable":
        await page.route("**/api/subjects/demo/runs", lambda route: route.abort())
    else:
        await _tool(rc, "submit_tree", subject="demo", tree=[await _topic(rc)])
    await create(page).click()
    await expect(page.get_by_text(cause).first).to_be_visible()
    if why == "mapped":
        await expect(create(page)).to_have_count(0)


async def test_a_working_strip_says_that_core_cant_be_reached(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)
    await listeners(rc.app, 1)
    for path in ("**/api/jobs", "**/api/events"):
        await page.route(path, lambda route: route.abort())
    await drop_listeners(rc.app)
    await expect(strip(page)).to_contain_text(UNREACHABLE)


async def test_where_runs_cant_start_the_sentence_and_the_cause_are_shown(site, page):
    cause = "this test has no sandbox"
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})

    await page.goto(f"{site.url}/settings")
    await expect(courses(page).get_by_role("link", name="demo", exact=True)).to_be_visible()
    await page.wait_for_timeout(1000)
    await expect(page.get_by_text(cause)).to_have_count(0)
    await expect(page.get_by_text("map my demo course")).to_have_count(0)
    await expect(create(page)).to_have_count(0)

    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text("map my demo course")).to_be_visible()
    await expect(page.get_by_text("groundly skill install")).to_be_visible()
    await expect(page.get_by_text(cause)).to_be_visible()
    await expect(create(page)).to_have_count(0)

    await map_course(site, "demo", draft(LEDGER))
    name = await open_panel(page, site)
    await expect(page.get_by_text(f"write questions on {name}")).to_be_visible()
    await expect(page.get_by_text(cause)).to_be_visible()
    await expect(button(page, "Write questions")).to_have_count(0)


async def test_the_result_page_says_why_a_grade_run_cant_start(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await map_course(site, "demo", draft(LEDGER))
    topic_id = (await tree(site))[0]["id"]
    await ask(site, LEDGER, topic_id, "open")
    attempt = await take(site, topic_id)
    await page.goto(f"{site.url}/s/demo/attempts/{attempt}")
    await expect(page.get_by_text("grade my test")).to_be_visible()
    await expect(page.get_by_text("this test has no sandbox")).to_be_visible()
    await expect(button(page, "Grade now")).to_have_count(0)


async def test_a_subject_with_nothing_indexed_keeps_its_no_map_box(site, page):
    (site.folder / "broken.pdf").write_bytes(b"not a pdf")
    r = await site.client.post("/api/subjects/demo/index", json={"path": str(site.folder)})
    assert r.status_code == 202, r.text
    agents = asked(page)
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text("The files have to be read first.")).to_be_visible()
    await expect(page.get_by_text("map my demo course")).to_have_count(0)
    await page.wait_for_timeout(1500)
    await expect(page.get_by_text("this test has no sandbox")).to_have_count(0)
    assert agents == []


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (
            {"status": 503, "json": {"detail": "the agent bridge isn't answering"}},
            ["the agent bridge isn't answering"],
        ),
        ({"status": 500, "body": "boom"}, [UNREACHABLE]),
        (
            {"json": unavailable("Claude Code needs its adapter", "npm install -g the-adapter")},
            ["Claude Code needs its adapter", "npm install -g the-adapter"],
        ),
    ],
)
async def test_the_cause_comes_from_the_agents_answer(site, page, answer, shown):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await page.route(AGENTS, lambda route: route.fulfill(**answer))
    await page.goto(f"{site.url}/s/demo")
    await expect(page.get_by_text("map my demo course")).to_be_visible()
    for text in shown:
        await expect(page.get_by_text(text)).to_be_visible()
    await expect(create(page)).to_have_count(0)


async def test_a_failed_subject_list_takes_the_map_button_back(run_site, page):
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await page.route("**/api/subjects", lambda route: route.fulfill(status=500, body="boom"))
    await page.evaluate("window.dispatchEvent(new Event('focus'))")
    await expect(create(page)).to_have_count(0)
    await expect(page.get_by_role("alert")).to_have_text("could not list subjects")


async def test_a_click_while_offline_says_so_and_queues_nothing_later(run_site, page):
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    await page.context.set_offline(True)
    await create(page).click()
    await expect(page.get_by_text(UNREACHABLE).first).to_be_visible()
    await page.context.set_offline(False)
    await page.wait_for_timeout(1500)
    assert [j["kind"] for j in (await rc.client.get("/api/jobs")).json()["jobs"]] == ["index"]


async def test_a_missing_adapter_is_named_with_its_install_command(tmp_path, cached_models, page):
    cause, command = "Claude Code needs its adapter", "npm install -g the-adapter"
    missing = Unavailable(cause, command)
    async with run_core(tmp_path, cached_models, missing=missing) as rc:
        await rc.course()
        await page.goto(f"{rc.url}/s/demo")
        await expect(page.get_by_text(cause)).to_be_visible(timeout=RAN)
        await expect(page.get_by_text(command)).to_be_visible()
        await expect(create(page)).to_have_count(0)


async def test_a_run_groundly_left_behind_shows_no_counts(run_site, page):
    """What a crashed Core leaves: interrupted, and nothing counted."""
    rc = run_site
    await rc.course()
    rc.script()

    async def crashed(route):
        answer = await route.fetch()
        listed = await answer.json()
        for job in listed["jobs"]:
            if job["run"] and job["state"] == "succeeded":
                job["state"], job["run"]["gate_writes"] = "interrupted", None
        await route.fulfill(response=answer, json=listed)

    await page.route("**/api/jobs", crashed)
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Groundly stopped before this finished.", timeout=RAN)
    await expect(strip(page)).not_to_contain_text("Stored")


@pytest.mark.parametrize("run_site", [{"summary": MARKUP}], indirect=True)
async def test_a_summary_with_markup_is_shown_as_text(run_site, page):
    rc = run_site
    await rc.course()
    await page.goto(f"{rc.url}/s/demo")
    await create(page).click()
    await expect(strip(page)).to_contain_text(MARKUP, timeout=RAN)
    await expect(strip(page).locator("img, b")).to_have_count(0)


async def test_the_strip_is_announced_politely(run_site, page):
    rc = run_site
    await rc.course()
    rc.script(SLEEP)
    await page.goto(f"{rc.url}/s/demo")
    await expect(create(page)).to_be_visible()
    # The region is there before there is anything to announce.
    await expect(strip(page)).to_have_attribute("aria-live", "polite")
    await expect(strip(page)).to_have_text("")
    await create(page).click()
    await expect(strip(page)).to_contain_text("Working", timeout=RAN)


@pytest.mark.parametrize("flow", ["map", "write", "grade"])
async def test_every_step_has_plain_words(run_site, page, flow):
    rc = run_site
    pause = {"sleep": 1.2}

    def call(tool: str, **arguments) -> dict:
        return {"call": tool, "arguments": arguments}

    if flow == "map":
        await rc.course()
    else:
        topic_id, question = await _mapped(rc)
    hits = await rc.client.get("/api/subjects/demo/search", params={"q": "circular wait"})
    get_page = call("get_page", uri=hits.json()["hits"][0]["uri"])
    if flow == "map":
        calls = [call("outline", subject="demo"), SEARCH, get_page]
        calls.append(_submit_tree(await _topic(rc)))
        words = ["Reading the course outline", "Searching the course", "Reading a page"]
        words.append("Saving the topic map")
        kind = "Topic map"
    elif flow == "write":
        calls = [call("topic", subject="demo", topic_id=topic_id)]
        calls += [call("progress", subject="demo"), SEARCH, get_page]
        calls.append(_submit_questions(topic_id, question))
        words = ["Reading the topic", "Checking your progress", "Searching the course"]
        words += ["Reading a page", "Saving questions"]
        kind = "Question"
    else:
        await _tool(rc, "submit_questions", subject="demo", topic_id=topic_id, questions=[question])
        await take(rc)
        waiting = await _tool(rc, "answers_to_review", subject="demo")
        answer_id = waiting["answers"][0]["answer_id"]
        review = {"answer_id": answer_id, "correct": True, "comment": "yes"}
        calls = [call("answers_to_review", subject="demo"), get_page]
        calls.append(call("review_answers", subject="demo", reviews=[review]))
        words = ["Reading your answers", "Reading a page", "Saving the reviews"]
        kind = "Grading"
    rc.script(*(step for c in calls for step in (pause, c)), SLEEP)

    if flow == "grade":
        attempts = (await rc.client.get("/api/subjects/demo/attempts")).json()["attempts"]
        await page.goto(f"{rc.url}/s/demo/attempts/{attempts[0]['id']}")
        await record_strips(page)
        await button(page, "Grade now").click()
    elif flow == "write":
        await open_panel(page, rc)
        await record_strips(page)
        await button(page, "Write questions").click()
    else:
        await page.goto(f"{rc.url}/s/demo")
        await record_strips(page)
        await create(page).click()
    run = strip(page, kind)
    await expect(run).to_contain_text(words[-1], timeout=RAN)
    job_id = (await rc.client.get("/api/jobs")).json()["jobs"][0]["id"]
    unknown = RunEvent(id=job_id, tool="mystery_tool", state="started")
    (await hub(rc.app)).publish("run", unknown)
    await page.wait_for_function("[...window.shown].some(t => t.includes('Using a tool'))")

    shown = "\n".join(await page.evaluate("[...window.shown]"))
    for sentence in words:
        assert sentence in shown
    for name in [c["call"] for c in calls] + ["mystery_tool"]:
        if "_" in name:  # the others are words the sentences use
            assert name not in shown
    assert all("error" not in r for r in rc.results), rc.results


async def test_write_more_on_a_full_topic_says_why_and_keeps_the_button(run_site, page):
    rc = run_site
    topic_id, _ = await _mapped(rc)
    await _fill(rc, topic_id, 10)
    await open_panel(page, rc)
    await button(page, "Write more questions").click()
    cause = "this topic already has 10 or more usable questions"
    await expect(page.get_by_role("alert")).to_have_text(cause)
    await expect(button(page, "Write more questions")).to_be_visible()
    await expect(strip(page, "Question")).to_have_text("")


async def test_the_strip_names_the_choice_of_its_own_run(run_site, page):
    rc = run_site
    first, second = await two_topics(rc)
    await rc.course("other")
    models = [{"id": "opus", "name": "Opus", "efforts": [["high", "High"]]}]
    rc.script(SEARCH, SLEEP, models=models)
    working = await rc.start("write", topic_id=first["id"])
    await page.goto(f"{rc.url}/s/demo")
    # The working agent has read its script once its step shows.
    await expect(strip(page, "Question")).to_contain_text("Searching the course", timeout=RAN)
    rc.script(models=models)
    panel = await open_topic(page, second["title"])
    await page.get_by_role("button", name=re.compile(r"^Agent:")).click()
    choice = page.get_by_role("group", name="Agent, model and effort")
    await choice.get_by_role("combobox", name="Model").select_option("opus")
    await choice.get_by_role("combobox", name="Effort").select_option("high")
    await panel.get_by_role("button", name=re.compile("^Write questions")).click()
    own = panel.get_by_role("status")
    named = "Claude · Opus · high effort"
    await expect(own).to_contain_text("Waiting")
    await expect(own).to_contain_text(named)

    await courses(page).get_by_role("link", name="other", exact=True).click()
    await page.get_by_role("button", name=re.compile(r"^Agent:")).click()
    await choice.get_by_role("combobox", name="Model").select_option("")
    await choice.get_by_role("combobox", name="Effort").select_option("")
    await expect(page.get_by_role("button", name=re.compile(r"^Agent:"))).to_have_accessible_name(
        "Agent: Fake Claude · Default"
    )
    await courses(page).get_by_role("link", name="demo", exact=True).click()
    panel = await open_topic(page, second["title"])
    own = panel.get_by_role("status")
    await expect(own).to_contain_text("Waiting")
    await expect(own).to_contain_text(named)

    # A tab with the topics closed offers no run: its strips ask for no agents.
    other = await page.context.new_page()
    urls: list[str] = []
    other.on("request", lambda r: urls.append(r.url) if "/api/runs/agents" in r.url else None)
    await other.goto(f"{rc.url}/s/demo")
    above = strip(other, "Question").filter(has_text=second["title"])
    await expect(above).to_contain_text(named)
    await other.wait_for_timeout(1000)
    assert urls == []

    await rc.client.post(f"/api/jobs/{working}/cancel", json={})
    await expect(own).to_contain_text("Finished, but stored nothing", timeout=RAN)
    await expect(own).to_contain_text(named)
