"""The jobs panel follows /api/events: it shows Core's state without polling, also after the stream
dropped, Core restarted or an event was missed."""

import asyncio
import re
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from groundly_contracts.api import JobEvent, RunEvent
from groundly_rag.embedder import HashEmbedder
from groundly_server.infra.events import EventHub
from groundly_server.modules.jobs import Job
from groundly_server.modules.jobs.ports import JobStore
from groundly_telemetry import setup_tracing, shutdown_tracing
from playwright.async_api import Page, expect

from tests.browser.course import LEDGER, MARKUP, index
from tests.browser.test_settings import add_job
from tests.conftest import wait_job
from tests.runs import run_core

SEARCH = {"call": "search", "arguments": {"subject": "demo", "query": "circular wait"}}
STREAM = "**/api/events"
# The first index of a process loads the chunker, which takes a while.
INDEXED = 60_000
# A run starts an agent and its relay, each a process of its own.
RAN = 60_000


@pytest.fixture
def gate(monkeypatch):
    """Indexing waits at the embedder while this is clear."""
    opened = threading.Event()
    encode = HashEmbedder.encode

    def wait(self, texts):
        assert opened.wait(60), "the test never opened the gate"
        return encode(self, texts)

    monkeypatch.setattr(HashEmbedder, "encode", wait)
    yield opened
    opened.set()


def panel(page: Page):
    return page.get_by_role("region", name="Jobs")


def row(page: Page, *words: str):
    found = panel(page).get_by_role("listitem")
    for word in words:
        found = found.filter(has_text=word)
    return found


def job_reads(page: Page) -> list[str]:
    """Every read of the jobs routes the page makes from now on."""
    paths: list[str] = []

    def keep(request):
        path = urlsplit(request.url).path
        if request.method == "GET" and path.startswith("/api/jobs"):
            paths.append(path)

    page.on("request", keep)
    return paths


def corpus(folder, count: int = 1) -> str:
    folder.mkdir(exist_ok=True)
    for number in range(count):
        (folder / f"{number}.md").write_text(f"# Note {number}\n\n{LEDGER} {number}\n")
    return str(folder)


async def start_index(site, subject="demo", folder=None) -> int:
    """What `groundly index` does: a job the page did not start."""
    r = await site.client.post(
        f"/api/subjects/{subject}/index", json={"path": folder or str(site.folder)}
    )
    assert r.status_code == 202, r.text
    return r.json()["id"]


async def hub(app) -> EventHub:
    return await app.state.dishka_container.get(EventHub)


async def listeners(app, count: int) -> None:
    found = await hub(app)
    async with asyncio.timeout(15):
        while found.listeners != count:
            await asyncio.sleep(0.05)


async def drop_listeners(app) -> None:
    """End every stream as Core does with a listener that fell behind: its events are lost."""
    found = await hub(app)
    for _ in range(300):
        found.publish("run", RunEvent(id=0, summary="lost"))
    await listeners(app, 0)


async def hide(page: Page, hidden: bool) -> None:
    """Headless Chromium calls every tab visible, so the test says which one is."""
    await page.evaluate(
        """hidden => {
            Object.defineProperty(document, "visibilityState",
                { configurable: true, get: () => (hidden ? "hidden" : "visible") });
            document.dispatchEvent(new Event("visibilitychange"));
        }""",
        hidden,
    )


async def test_the_panel_follows_an_index_job_without_polling(site, page, monkeypatch):
    encode = HashEmbedder.encode

    def slow(self, texts):
        threading.Event().wait(0.1)
        return encode(self, texts)

    monkeypatch.setattr(HashEmbedder, "encode", slow)
    corpus(site.folder, 30)
    await page.goto(f"{site.url}/settings")
    await expect(panel(page)).to_contain_text("No jobs.")
    reads = job_reads(page)
    await start_index(site)
    await expect(row(page, "demo", "succeeded")).to_be_visible(timeout=INDEXED)
    # A read the last events left waiting happens within a second.
    await page.wait_for_timeout(1500)
    assert 0 < len(reads) < 10, reads
    reads.clear()
    await page.wait_for_timeout(6000)  # longer than the old idle poll
    assert reads == []


async def test_a_job_started_from_the_cli_appears(site, page):
    corpus(site.folder)
    await page.goto(f"{site.url}/settings")
    await expect(panel(page)).to_contain_text("No jobs.")
    await listeners(site.app, 1)
    await start_index(site)
    await expect(row(page, "demo")).to_be_visible(timeout=3000)
    await expect(row(page, "demo", "succeeded")).to_be_visible(timeout=INDEXED)


async def test_the_panel_recovers_after_core_restarts(site, page, gate):
    corpus(site.folder)
    await page.goto(f"{site.url}/settings")
    await start_index(site)
    await expect(row(page, "demo", "running")).to_be_visible()

    async with asyncio.timeout(20):
        await site.stop()  # an open stream does not hold Core up
    # The page's own alert, not the panel's: a stopping Core can end the stream while it still
    # answers, and then the panel's one read for that loss succeeds.
    stopped = page.get_by_role("alert").filter(has_text="Groundly isn't running.")
    await expect(stopped).to_be_visible(timeout=15_000)
    gate.set()
    await site.start()

    await expect(row(page, "demo", "interrupted")).to_be_visible(timeout=15_000)
    await expect(stopped).to_have_count(0, timeout=15_000)
    await expect(panel(page).get_by_role("alert")).to_have_count(0)


async def test_core_gone_before_the_stream_first_opened_is_said(site, page, gate):
    corpus(site.folder)
    job_id = await start_index(site)
    # Without a stream the page reads the jobs once, so the job must be running by then.
    async with asyncio.timeout(15):
        while (await site.client.get(f"/api/jobs/{job_id}")).json()["state"] != "running":
            await asyncio.sleep(0.02)
    held: asyncio.Queue = asyncio.Queue()
    await page.route(STREAM, held.put)  # unanswered, so no stream of this page ever opens
    await page.goto(f"{site.url}/settings")
    await expect(row(page, "demo", "running")).to_be_visible()
    first = await asyncio.wait_for(held.get(), 10)

    async with asyncio.timeout(20):
        await site.stop()
    async with page.expect_event("requestfailed", lambda r: r.url.endswith("/api/jobs")):
        await first.abort()
        await page.unroute(STREAM)  # the browser's own retries find nothing listening
    stopped = page.get_by_role("alert").filter(has_text="Groundly isn't running.")
    await expect(stopped).to_be_visible()
    await expect(panel(page).get_by_role("alert")).to_have_count(0)

    reads = job_reads(page)
    await page.wait_for_timeout(7000)  # longer than two of the stream's retries
    assert reads == [], "one read for one loss"


async def test_a_finished_index_job_refreshes_the_subjects_files(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await page.goto(f"{site.url}/s/demo?tab=material")
    files = page.get_by_label("Files", exact=True)
    await expect(files.get_by_text("a.md")).to_be_visible()
    (site.folder / "later.md").write_text("# Later\n")
    await wait_job(site.client, await start_index(site))
    await expect(files.get_by_text("later.md")).to_be_visible()


async def test_a_failed_import_job_offers_retry(site, page):
    store = await site.app.state.dishka_container.get(JobStore)
    params = {"path": "/gone.groundly", "replace": False}
    await store.add(Job("import", "demo", None, state="failed", created_at="t", params=params))
    await page.goto(f"{site.url}/settings")
    await expect(row(page, "demo", "failed").get_by_role("button", name="Retry")).to_be_visible()


async def test_what_finished_while_the_stream_was_down_is_read_when_it_returns(site, page):
    await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)

    await page.route(STREAM, lambda route: route.abort())
    await drop_listeners(site.app)
    await page.wait_for_timeout(1500)  # the read that follows a lost stream
    (site.folder / "later.md").write_text("# Later\n")
    await wait_job(site.client, await start_index(site))
    other = await start_index(site, "other", corpus(site.folder.parent / "other"))
    await wait_job(site.client, other)
    await expect(row(page, "other")).to_have_count(0)  # nothing said so

    await page.unroute(STREAM)
    await expect(row(page, "other", "succeeded")).to_be_visible(timeout=15_000)


async def test_a_stream_the_server_refuses_is_tried_again(site, page):
    """An EventSource gives up for good on an answer that is not a stream."""
    corpus(site.folder)
    await page.route(STREAM, lambda route: route.fulfill(status=503))
    await page.goto(f"{site.url}/settings")
    await expect(panel(page)).to_contain_text("No jobs.")
    await wait_job(site.client, await start_index(site))
    await page.wait_for_timeout(1000)
    await expect(panel(page)).to_contain_text("No jobs.")

    await page.unroute(STREAM)
    await expect(row(page, "demo", "succeeded")).to_be_visible(timeout=15_000)


async def test_a_change_during_the_first_read_is_not_lost(site, page):
    corpus(site.folder)
    held, release = asyncio.Event(), asyncio.Event()

    async def hold_the_first(route):
        if held.is_set():
            await route.continue_()
            return
        held.set()
        answer = await route.fetch()  # the state before the job
        await release.wait()
        await route.fulfill(response=answer)

    await page.route("**/api/jobs", hold_the_first)
    await page.goto(f"{site.url}/settings")
    await asyncio.wait_for(held.wait(), 15)
    await listeners(site.app, 1)
    await page.wait_for_timeout(500)
    await wait_job(site.client, await start_index(site))
    await page.wait_for_timeout(2000)
    release.set()
    await expect(row(page, "demo", "succeeded")).to_be_visible(timeout=3000)


async def test_an_open_job_is_read_at_most_once_a_second(site, page):
    corpus(site.folder)
    await page.goto(f"{site.url}/settings")
    job_id = await start_index(site)
    await expect(row(page, "demo", "succeeded")).to_be_visible(timeout=INDEXED)
    await row(page, "demo", "succeeded").get_by_role("button", name="demo").click()
    await expect(row(page, "0.md").first).to_be_visible()
    await page.wait_for_timeout(1500)
    reads = job_reads(page)
    event = JobEvent(id=job_id, kind="index", subject="demo", state="running")
    for _ in range(5):
        (await hub(site.app)).publish("job", event)
        await asyncio.sleep(0.1)
    await page.wait_for_timeout(1500)
    # One read at once, and one for the events that followed within its second.
    assert sorted(reads) == sorted(["/api/jobs", f"/api/jobs/{job_id}"] * 2)


async def test_more_tabs_than_the_browser_has_connections_still_work(site, page):
    """A browser opens six HTTP/1.1 connections to one host, and a stream holds one of them."""
    corpus(site.folder)
    tabs = [page] + [await page.context.new_page() for _ in range(6)]
    for tab in tabs:
        await tab.goto(f"{site.url}/settings", timeout=10_000)
        await expect(panel(tab)).to_contain_text("No jobs.")
        await hide(tab, True)
    await listeners(site.app, 0)
    await wait_job(site.client, await start_index(site))

    await hide(tabs[0], False)
    await expect(row(tabs[0], "demo", "succeeded")).to_be_visible()
    await listeners(site.app, 1)


async def test_a_working_run_shows_its_step_and_can_be_stopped(tmp_path, cached_models, page):
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course()
        rc.script(SEARCH, {"sleep": 60})
        await page.goto(f"{rc.url}/settings")
        job_id = await rc.start("map")
        working = row(page, "demo", "running")
        await expect(working).to_contain_text("Topic map")
        await working.get_by_role("button", name="demo").click()
        await expect(working).to_contain_text("Searching the course", timeout=RAN)
        await expect(working).not_to_contain_text("No files yet.")
        await expect(working).not_to_contain_text("Stored")
        await working.get_by_role("button", name="Stop").click()
        assert (await rc.finished(job_id))["state"] == "cancelled"
        ended = row(page, "demo", "cancelled")
        await expect(ended).to_contain_text("Stored no map")
        await expect(ended.get_by_role("button", name="Retry")).to_have_count(0)
        await expect(ended.get_by_role("button", name="Stop")).to_have_count(0)


async def test_an_ended_runs_summary_is_shown_as_text(tmp_path, cached_models, page):
    async with run_core(tmp_path, cached_models) as rc:
        await rc.course()
        rc.script(SEARCH, summary=MARKUP)
        await page.goto(f"{rc.url}/settings")
        await rc.finished(await rc.start("map"))
        ended = row(page, "demo", "succeeded", "Topic map")
        await ended.get_by_role("button", name="demo").click()
        await expect(ended).to_contain_text(MARKUP)
        await expect(ended.locator("img")).to_have_count(0)
        assert await page.evaluate("window.hacked") is None


async def test_a_waiting_run_can_be_removed(tmp_path, cached_models, page, gate):
    async with run_core(tmp_path, cached_models) as rc:
        gate.set()
        folder = await rc.course()
        gate.clear()
        try:
            (folder / "more.md").write_text(f"# More\n\n{LEDGER}\n")
            r = await rc.client.post("/api/subjects/demo/index", json={})
            assert r.status_code == 202, r.text
            await page.goto(f"{rc.url}/settings")
            await rc.start("map")  # waits for the index job of its subject
            await row(page, "Topic map", "queued").get_by_role("button", name="Remove").click()
            await expect(row(page, "Topic map", "cancelled")).to_be_visible()
        finally:
            gate.set()
        await rc.finished(r.json()["id"])


NO_TIMES = "No times are kept for this one."
TIMES = "**/api/jobs/7/trace"


def moment(ago: timedelta = timedelta()) -> str:
    """A time as Core writes it."""
    return (datetime.now(UTC) - ago).isoformat()


def listed_job(job_id: int, state: str, **fields) -> dict:
    """A reading of demo as the job list gives it."""
    live = state in ("queued", "running", "cancelling")
    return {
        "id": job_id,
        "kind": "index",
        "subject": "demo",
        "sources": None,
        "state": state,
        "created_at": moment(),
        "started_at": moment(),
        "finished_at": None if live else moment(),
        "retry_of": None,
        "error": None,
        "reason": None,
    } | fields


async def serve_jobs(page: Page, jobs: list[dict], items: list[dict] | None = None) -> None:
    """Answers the list and each job's detail from `jobs`, which the test may change."""

    async def read(route):
        last = urlsplit(route.request.url).path.rsplit("/", 1)[-1]
        if last == "jobs":
            await route.fulfill(json={"jobs": jobs})
        else:
            found = next(j for j in jobs if j["id"] == int(last))
            await route.fulfill(json=found | {"items": items or []})

    await page.route(re.compile(r"/api/jobs(/\d+)?$"), read)


async def announce(site, job_id: int) -> None:
    """An event of a job: the page reads the list again."""
    event = JobEvent(id=job_id, kind="index", subject="demo", state="succeeded")
    (await hub(site.app)).publish("job", event)


async def where_time_went(page: Page, job_id: int = 7):
    found = row(page, f"#{job_id}")
    await found.get_by_role("button", name="demo").click()
    await found.get_by_role("button", name="Where time went").click()
    return found


def tree_of(found):
    return found.get_by_role("list", name="Where the time went")


def kept(name: str) -> dict:
    step = {"name": name, "service": "groundly-server", "count": 1, "failed": 0, "ms": 5.0}
    return {"trace": step | {"steps": []}}


async def test_a_finished_job_shows_where_its_time_went(site, page, tmp_path):
    setup_tracing("groundly-server", tmp_path / "home" / "traces.db")
    try:
        await index(site, **{"a.md": f"# A\n\n{LEDGER}\n"})
        asked: list[str] = []
        page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/trace") else None)
        await page.goto(f"{site.url}/settings")
        ended = row(page, "demo", "succeeded")
        await ended.get_by_role("button", name="demo").press("Enter")
        button = ended.get_by_role("button", name="Where time went")
        await expect(button).to_have_attribute("aria-expanded", "false")
        await expect(row(page, "a.md").first).to_be_visible()
        await page.wait_for_load_state("networkidle")
        assert asked == []
        await button.focus()
        await page.keyboard.press("Enter")
        await expect(button).to_have_attribute("aria-expanded", "true")
        steps = tree_of(ended).locator("[data-step]")
        await expect(steps.first).to_contain_text("job")
        await expect(steps.first).to_contain_text("Core")
        await expect(steps.nth(1)).to_be_visible()
        assert len(asked) >= 1
        await page.keyboard.press("Enter")
        await expect(tree_of(ended)).to_have_count(0)
    finally:
        shutdown_tracing()


async def test_a_tree_opened_as_its_job_ends_fills_in(site, page):
    jobs = [listed_job(7, "running")]
    await serve_jobs(page, jobs)
    answers = [{"trace": None}, {"trace": None}]
    asked: list[str] = []

    async def times(route):
        asked.append(route.request.url)
        await route.fulfill(json=answers.pop(0) if answers else kept("job"))

    await page.route(TIMES, times)
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    found = await where_time_went(page)
    await expect(found.get_by_text("Shown once the job has ended.")).to_be_visible()
    await page.wait_for_timeout(2500)
    assert asked == []

    jobs[0] = listed_job(7, "succeeded")
    await announce(site, 7)
    await expect(found.get_by_text("Loading\u2026")).to_be_visible()
    await expect(found.get_by_text(NO_TIMES)).to_have_count(0)
    await expect(tree_of(found)).to_be_visible(timeout=8000)
    await expect(found.get_by_text("Loading\u2026")).to_have_count(0)


async def test_a_tree_that_cant_be_read_says_why(site, page):
    cause = "traces.db is damaged or in use and can't be read"
    await serve_jobs(page, [listed_job(7, "succeeded")])
    first = [True]

    async def times(route):
        if first and first.pop():
            await route.fulfill(json={"trace": None})
        else:
            await route.fulfill(status=409, json={"detail": cause})

    await page.route(TIMES, times)
    await page.goto(f"{site.url}/settings")
    found = await where_time_went(page)
    await expect(found.get_by_text("Loading\u2026")).to_be_visible()
    await expect(found.get_by_role("alert")).to_have_text(cause, timeout=8000)
    await expect(found.get_by_text("Loading\u2026")).to_have_count(0)
    await expect(found.get_by_text(NO_TIMES)).to_have_count(0)


async def test_a_job_without_times_says_so(site, page):
    hour = timedelta(hours=1)
    ended = listed_job(7, "succeeded", started_at=moment(hour), finished_at=moment(hour))
    await serve_jobs(page, [ended])
    asked: list[str] = []

    async def times(route):
        asked.append(route.request.url)
        await route.fulfill(json={"trace": None})

    await page.route(TIMES, times)
    await page.goto(f"{site.url}/settings")
    found = await where_time_went(page)
    await expect(found.get_by_text(NO_TIMES)).to_be_visible()
    await page.wait_for_timeout(2500)
    assert len(asked) == 1, "a job that ended long ago is read once"


async def test_the_last_read_of_a_tree_comes_after_its_late_steps(site, page):
    """A job that ended 5 seconds ago: the page reads on until its last steps have had time."""
    jobs = [listed_job(7, "running")]
    await serve_jobs(page, jobs)
    await page.route(TIMES, lambda route: route.fulfill(json={"trace": None}))
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    found = await where_time_went(page)
    # The job ends only now, so a slow page load takes nothing from its 10 seconds.
    jobs[0] = listed_job(7, "succeeded", finished_at=moment(timedelta(seconds=5)))
    await announce(site, 7)
    await expect(found.get_by_text("Loading\u2026")).to_be_visible()
    await expect(found.get_by_text(NO_TIMES)).to_be_visible(timeout=12_000)


async def test_a_jobs_row_shows_when_and_how_long(site, page):
    # Without a zone until a time is written: the day before may be on the other side of a
    # clock change.
    noon = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    yesterday = (noon - timedelta(days=1)).replace(hour=18, minute=4)

    def written(at: datetime) -> str:
        return at.astimezone().isoformat()

    def job(state: str, started: datetime | None, took: timedelta) -> Job:
        return Job(
            "index",
            "demo",
            None,
            state=state,
            created_at=written(noon),
            started_at=started and written(started),
            finished_at=written((started or noon) + took),
        )

    for found in (
        job("succeeded", noon, timedelta(minutes=5, seconds=24)),
        job("succeeded", yesterday, timedelta(seconds=1.2)),
        job("interrupted", noon, timedelta(hours=20)),
        job("cancelled", None, timedelta(seconds=3)),
    ):
        await add_job(site, found)
    await page.clock.set_fixed_time(noon.astimezone())
    await page.goto(f"{site.url}/settings")
    await expect(panel(page).locator("li button[aria-expanded]")).to_have_text(
        [
            "demo \u00b7 #4 \u00b7 cancelled",
            "demo \u00b7 #3 \u00b7 interrupted \u00b7 12:00",
            "demo \u00b7 #2 \u00b7 succeeded \u00b7 yesterday, 18:04 \u00b7 1.2 s",
            "demo \u00b7 #1 \u00b7 succeeded \u00b7 12:00 \u00b7 5 min 24 s",
        ]
    )


async def test_a_refusal_stays_at_its_job(site, page):
    jobs = [listed_job(3, "running"), listed_job(2, "failed"), listed_job(1, "failed")]
    await serve_jobs(page, jobs)
    pressed: list[str] = []

    async def refuse(route):
        path = urlsplit(route.request.url).path
        pressed.append(path)
        await route.fulfill(status=409, json={"detail": f"no: {path} ({pressed.count(path)})"})

    await page.route(re.compile(r"/api/jobs/\d+/(retry|cancel)$"), refuse)
    await page.goto(f"{site.url}/settings")
    await listeners(site.app, 1)
    one, two, three = (row(page, f"#{n}") for n in (1, 2, 3))
    await one.get_by_role("button", name="Retry").click()
    await two.get_by_role("button", name="Retry").click()
    await three.get_by_role("button", name="Cancel").click()
    await expect(one.get_by_role("alert")).to_have_text("no: /api/jobs/1/retry (1)")
    await expect(two.get_by_role("alert")).to_have_text("no: /api/jobs/2/retry (1)")
    await expect(three.get_by_role("alert")).to_have_text("no: /api/jobs/3/cancel (1)")
    await expect(panel(page).get_by_role("alert")).to_have_count(3)

    await one.get_by_role("button", name="Retry").click()
    await expect(one.get_by_role("alert")).to_have_text("no: /api/jobs/1/retry (2)")
    await expect(two.get_by_role("alert")).to_have_text("no: /api/jobs/2/retry (1)")

    jobs[0] = listed_job(3, "succeeded")
    await announce(site, 3)
    await expect(three.get_by_role("alert")).to_have_count(0)
    await expect(panel(page).get_by_role("alert")).to_have_count(2)


async def test_a_refused_stop_without_a_cause_says_stop(site, page):
    await serve_jobs(page, [listed_job(3, "running")])

    async def refuse(route):
        await route.fulfill(status=500, body="boom")

    await page.route("**/api/jobs/3/cancel", refuse)
    await page.goto(f"{site.url}/settings")
    job = row(page, "#3")
    await job.get_by_role("button", name="Cancel").click()
    await expect(job.get_by_role("alert")).to_have_text("could not stop job 3")


async def test_long_names_in_a_job_dont_widen_a_phone(site, page):
    course = "Operating_Systems_and_Concurrent_Programming_2026"
    file = "Lecture_03_Process_Synchronization_and_Deadlocks_2026.pdf"
    nested = "Documents/University/SecondYear/OperatingSystems/Lectures/Week03/notes.pdf"
    error = f"entry 'materials/{file}' is missing"
    items = [
        {"source": "corpus", "relative_path": path, "status": "indexed", "chunks": 3, "error": None}
        for path in (file, nested)
    ]
    job = listed_job(7, "failed", subject=course, error=error)
    await serve_jobs(page, [job], items)
    await page.route(TIMES, lambda route: route.fulfill(json=kept("job")))
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(f"{site.url}/settings")
    found = row(page, "#7")
    await found.locator("button[aria-expanded]").click()
    await found.get_by_role("button", name="Where time went").click()
    await expect(tree_of(found)).to_be_visible()
    await expect(row(page, nested).first).to_be_visible()
    fits = "document.documentElement.scrollWidth <= window.innerWidth"
    assert await page.evaluate(fits)

    # A refusal and a failed read of the list, both quoting the course.
    said = f"{course} is busy"

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": said})

    async def retry(route):
        await page.route("**/api/jobs", refuse)
        await refuse(route)

    await page.route("**/api/jobs/7/retry", retry)
    button = found.get_by_role("button", name="Retry")
    box = await button.bounding_box()
    assert box and box["x"] + box["width"] <= 375
    await button.click()
    await expect(panel(page).get_by_role("alert").filter(has_text=said)).to_have_count(2)
    assert await page.evaluate(fits)


def run_of(model: str | None, label: str | None, effort: str | None, agent: str = "claude") -> dict:
    return {
        "flow": "map",
        "topic_id": None,
        "agent": agent,
        "model": model,
        "model_label": label,
        "effort": effort,
        "gate_writes": None,
        "isolation": None,
    }


async def test_a_runs_row_names_its_choice(site, page):
    long = (MARKUP + "x" * 100)[:100]
    runs = {
        1: (run_of("opus", "Opus", "high"), "Claude · Opus · high effort"),
        2: (run_of("sonnet", "Sonnet", None), "Claude · Sonnet"),
        3: (run_of(None, None, "high"), "Claude · high effort"),
        4: (run_of(None, None, None), "Claude"),
        5: (run_of("gpt", None, None, agent="codex"), "Codex · gpt"),
        6: (run_of("m", long, None), f"Claude · {long}"),
        7: (run_of(None, None, None, agent="other"), "other"),  # one the page doesn't know
    }
    jobs = [listed_job(n, "succeeded", kind="run", run=run) for n, (run, _) in runs.items()]
    await serve_jobs(page, jobs)
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.goto(f"{site.url}/settings")
    for n, (_, words) in runs.items():
        head = row(page, f"#{n} ").locator("button[aria-expanded]")
        await expect(head).to_have_text(re.compile(rf"· Topic map · {re.escape(words)}\s*$"))
    await expect(panel(page).locator("img")).to_have_count(0)
    assert await page.evaluate("window.hacked") is None
    assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


async def test_a_run_keeps_its_choice_after_a_restart(tmp_path, cached_models, page):
    models = [{"id": "opus", "name": "Opus", "efforts": [["high", "High"]]}]
    async with run_core(tmp_path, cached_models, script={"models": models}) as rc:
        await rc.course()
        await rc.finished(await rc.start("map", model="opus", effort="high"))
    async with run_core(tmp_path, cached_models) as rc:
        await page.goto(f"{rc.url}/settings")
        await expect(row(page, "Topic map")).to_contain_text("Claude · Opus · high effort")
