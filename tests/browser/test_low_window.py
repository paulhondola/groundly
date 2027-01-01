"""A refusal is in view where it was asked for, in a window 640 px high with the panels around it
open: in Chromium on the committed build. The picker on the map has this test in
`test_agent_limit.py`, and the two dialogs have it in `test_sharing.py`.

Each button here has room below it. The page doesn't scroll to these refusals, as the dialogs do."""

import re

import pytest
from playwright.async_api import Page, expect

from tests.browser.course import (
    ask,
    index_job,
    panel_of,
    take,
    tree,
)
from tests.browser.test_agent_limit import limit, meter, pool
from tests.browser.test_agent_picker import MODELS, RUNS, picker, select
from tests.browser.test_jobs_panel import (
    kept,
    row,
    serve_jobs,
    tree_of,
)
from tests.browser.test_runs import RAN, button, courses, job, listed, open_panel
from tests.browser.test_sidebar import (
    World,
    info,
)
from tests.browser.test_taking_a_test import _course, _to_submit, _url
from tests.integration.test_runs import _mapped

LIMITS = {"pools": [pool(meter(100), meter(40, "P7D"), meter(5, "P30D"))]}


@pytest.fixture
async def page(page):
    await page.set_viewport_size({"width": 1280, "height": 640})
    return page


async def refuse(page: Page, path, **more: object) -> None:
    answer = {"detail": "refused", **more}
    await page.route(path, lambda route: route.fulfill(status=409, json=answer))


async def open_picker(page: Page) -> None:
    """The picker at its tallest: a model with efforts, and three limits."""
    await picker(page).click()
    await expect(limit(page)).to_contain_text("100% used", timeout=RAN)
    await select(page, "Model").select_option("opus")
    await expect(limit(page)).to_contain_text("100% used", timeout=RAN)


@pytest.mark.parametrize(
    ("code", "said"),
    [("x", "refused"), ("choice_not_offered", "is no longer offered")],
    ids=["refusal", "lost choice"],
)
@pytest.mark.parametrize("place", ["topic", "practice", "result"])
async def test_a_refused_run_shows_with_the_picker_open(run_site, page, place, code, said):
    rc = run_site
    rc.script(models=MODELS, quota=LIMITS)
    topic_id, _ = await _mapped(rc)
    await ask(rc, "circular wait", topic_id, "open", count=2)
    attempt = await take(rc)
    if place == "topic":
        await open_panel(page, rc)
    else:
        path = "?tab=practice" if place == "practice" else f"/attempts/{attempt}"
        await page.goto(f"{rc.url}/s/demo{path}")
    await open_picker(page)
    await refuse(page, RUNS, code=code)

    await button(page, "Write more questions" if place == "topic" else "Grade now").click()

    alert = page.get_by_role("alert")
    await expect(alert).to_contain_text(said)
    await expect(alert).to_be_in_viewport(ratio=1)


async def test_a_refused_stop_shows_in_the_topic_panel(run_site, page):
    await _mapped(run_site)
    topic = (await tree(run_site))[0]["id"]
    await listed(page, job(9, topic=topic, state="running"))
    await refuse(page, "**/api/jobs/9/cancel")
    await open_panel(page, run_site)

    await button(page, "Stop run").click()

    alert = panel_of(page).get_by_role("alert")
    await expect(alert).to_have_text("refused")
    await expect(alert).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize(("state", "name"), [("failed", "Retry"), ("running", "Cancel")])
async def test_a_refusal_shows_at_an_open_job(site, page, state, name):
    files = [
        {"source": "corpus", "relative_path": f"{n}.md", "status": "indexed", "chunks": 3}
        | {"error": None}
        for n in range(40)
    ]
    await serve_jobs(page, [index_job(n, state) for n in (9, 8, 7)], files)
    await page.route("**/api/jobs/*/trace", lambda route: route.fulfill(json=kept("job")))
    await refuse(page, re.compile(r"/api/jobs/8/(retry|cancel)$"))
    await page.goto(f"{site.url}/settings")
    found = row(page, "#8")
    await found.locator("button[aria-expanded]").click()
    await found.get_by_role("button", name="Where time went").click()
    await expect(found.get_by_text("39.md")).to_be_attached()
    if state == "failed":
        await expect(tree_of(found)).to_be_attached()

    await found.get_by_role("button", name=name).click()

    await expect(found.get_by_role("alert")).to_have_text("refused")
    await expect(found.get_by_role("alert")).to_be_in_viewport(ratio=1)


async def test_a_refused_stop_shows_in_the_sidebar_with_the_status_open(site, page):
    world = await World().serve(page)
    names = [f"course-{n}" for n in range(8)]
    world.subjects = [info(name) for name in names]
    world.jobs = [index_job(7, "running", subject=names[-1])]
    await refuse(page, "**/api/jobs/7/cancel")
    await page.goto(f"{site.url}/settings")
    await courses(page).get_by_role("button", name=re.compile("^Groundly")).click()
    await expect(courses(page).get_by_role("list", name="Groundly status")).to_be_attached()

    await courses(page).get_by_role("button", name="Stop reading files").click()

    cause = courses(page).get_by_text("refused", exact=True)
    await expect(cause).to_be_visible()
    await expect(cause).to_be_in_viewport(ratio=1)


async def test_a_refused_submission_shows_once_its_dialog_closed(site, page):
    topic = await _course(site)
    await refuse(page, "**/api/subjects/demo/attempts")
    await page.goto(_url(site, topic))

    await _to_submit(page)

    await expect(page.get_by_role("dialog")).to_have_count(0)
    alert = page.get_by_role("alert")
    await expect(alert).to_have_text("refused")
    await expect(alert).to_be_in_viewport(ratio=1)
