"""The choice of index on Material, and index names on job lines and stop banners, in Chromium
against the committed build."""

import asyncio
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from groundly_server.modules.jobs import Job
from groundly_server.modules.jobs.ports import JobStore
from playwright.async_api import Page, expect

from tests.browser.course import BEACON, LEDGER, index, open_tab
from tests.browser.test_course_tabs import files, focus, index_job, read_again, search, searches
from tests.browser.test_jobs_panel import gate
from tests.browser.test_jobs_panel import row as job_row
from tests.browser.test_runs import now
from tests.browser.test_sidebar import line as sidebar_line
from tests.conftest import indexed, wait_job
from tests.server.bundles import sound_bundle
from tests.worker import FixedWorker

__all__ = ["gate"]

# Two sections in one short note: `default` splits at the heading boundary, `fixed` keeps both in
# one 512-token window, so a search hit tells which index answered.
TWO_PARAS = f"# First\n\n{LEDGER}\n\n# Second\n\n{BEACON}\n"


def index_select(page: Page):
    return files(page).get_by_role("combobox", name="Index")


async def _two_indexes(site, **extra: str):
    """Index `demo` with `default` and `fixed`, leaving `default` active."""
    folder = await index(site, **({"a.md": TWO_PARAS} | extra))
    second = await indexed(site.client, "demo", index="fixed")
    assert second["state"] == "succeeded", second
    return folder


async def test_no_choice_with_one_index_and_choice_with_two(site, page):
    await index(site, **{"a.md": TWO_PARAS})
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(files(page)).to_contain_text("a.md")
    await expect(index_select(page)).to_have_count(0)

    assert (await indexed(site.client, "demo", index="fixed"))["state"] == "succeeded"
    await page.reload()
    control = index_select(page)
    await expect(control).to_be_visible()
    await expect(control).to_have_value("default")
    options = await control.locator("option").all_text_contents()
    assert options == ["Standard", "Fixed-size"]
    await expect(files(page)).to_contain_text(
        "Searches, statuses and new questions use this index."
    )


async def test_switching_updates_statuses_counts_sidebar_and_asks_open_search_once(site, page):
    folder = await _two_indexes(site, **{"b.md": "# B\n\noriginal text\n"})
    (folder / "b.md").write_text("# B\n\nupdated text\n")
    assert (await indexed(site.client, "demo"))["state"] == "succeeded"  # updates active default

    asked = searches(page)
    await page.goto(f"{site.url}/s/demo?tab=material")
    control = index_select(page)
    await expect(control).to_have_value("default")
    options = await control.locator("option").all_text_contents()
    assert options == ["Standard", "Fixed-size (1 waiting)"]
    await expect(sidebar_line(page)).not_to_contain_text("not read yet")
    await page.wait_for_load_state("networkidle")
    assert asked == []  # reading the list for the first time asks no search

    await search(page, LEDGER)
    hit = page.locator("main ol li").first
    await expect(hit).to_contain_text(LEDGER)
    await expect(hit).not_to_contain_text(BEACON)
    assert len(asked) == 1

    # Focus without a switch asks no search.
    await focus(page)
    await page.wait_for_timeout(300)
    assert len(asked) == 1

    # Switch to fixed on Material: statuses, waiting counts, sidebar line and open search update.
    await control.select_option("fixed")
    await expect(control).to_have_value("fixed")
    await expect(files(page).get_by_text("1 waiting to be indexed", exact=True)).to_be_visible()
    row_b = files(page).get_by_role("listitem").filter(has_text="b.md").last
    await expect(row_b).to_contain_text("waiting")
    await expect(sidebar_line(page)).to_have_text("1 file not read yet")
    await expect(hit).to_contain_text(BEACON)  # fixed window holds both paragraphs
    await page.wait_for_timeout(300)
    assert len(asked) == 2


async def test_terminal_switch_and_focus_updates_page_and_open_search_once(site, page):
    folder = await _two_indexes(site, **{"b.md": "# B\n\noriginal text\n"})
    (folder / "b.md").write_text("# B\n\nupdated text\n")
    assert (await indexed(site.client, "demo"))["state"] == "succeeded"

    asked = searches(page)
    await page.goto(f"{site.url}/s/demo?tab=material")
    await search(page, LEDGER)
    hit = page.locator("main ol li").first
    await expect(hit).to_contain_text(LEDGER)
    await expect(hit).not_to_contain_text(BEACON)
    assert len(asked) == 1

    # Switch in the terminal (over HTTP) and give the window focus.
    used = await site.client.post("/api/subjects/demo/indexes/fixed/use", json={})
    assert used.status_code == 200, used.text
    await focus(page)
    await expect(index_select(page)).to_have_value("fixed")
    await expect(files(page).get_by_text("1 waiting to be indexed", exact=True)).to_be_visible()
    await expect(sidebar_line(page)).to_have_text("1 file not read yet")
    await expect(hit).to_contain_text(BEACON)
    await page.wait_for_timeout(300)
    assert len(asked) == 2

    # Switch back while another tab (Map) is open, then focus.
    await open_tab(page, "Map")
    back = await site.client.post("/api/subjects/demo/indexes/default/use", json={})
    assert back.status_code == 200, back.text
    await focus(page)
    await expect(sidebar_line(page)).not_to_contain_text("not read yet")
    await open_tab(page, "Material")
    await expect(index_select(page)).to_have_value("default")
    await expect(files(page).get_by_text("waiting to be indexed")).to_have_count(0)


async def test_refused_switch_restores_choice_announces_cause_and_keeps_focus(
    site, page, gate, tmp_path
):
    gate.set()
    await _two_indexes(site)
    await page.goto(f"{site.url}/s/demo?tab=material")
    control = index_select(page)
    await expect(control).to_have_value("default")

    # 1. Refused while an import of the course is queued: two indexes stay listed.
    bundle = sound_bundle(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "o.md").write_text("# O\n\nhold the lane\n")
    gate.clear()
    held = await site.client.post("/api/subjects/other/index", json={"path": str(other)})
    assert held.status_code == 202, held.text
    imp = await site.client.post(
        "/api/import", json={"path": str(bundle), "name": "demo", "replace": True}
    )
    assert imp.status_code == 202, imp.text

    await control.focus()
    await control.select_option("fixed")
    alert = files(page).get_by_role("alert")
    await expect(alert).to_be_visible()
    await expect(alert).to_contain_text(str(imp.json()["id"]))
    await expect(control).to_have_value("default")
    await expect(control).to_be_focused()

    await site.client.post(f"/api/jobs/{imp.json()['id']}/cancel", json={})
    gate.set()
    await wait_job(site.client, held.json()["id"])
    await wait_job(site.client, imp.json()["id"])

    # 2. Refused because fixed was deleted before the page noticed: one index left, but control
    # and cause stay until leaving Material.
    deleted = await site.client.post("/api/subjects/demo/indexes/fixed/delete", json={})
    assert deleted.status_code == 200, deleted.text
    await control.focus()
    await control.select_option("fixed")
    await expect(alert).to_contain_text("has no index")
    await expect(control).to_be_visible()
    await expect(control).to_have_value("default")
    await expect(control).to_be_focused()

    await open_tab(page, "Map")
    await open_tab(page, "Material")
    await expect(index_select(page)).to_have_count(0)
    await expect(files(page).get_by_role("alert")).to_have_count(0)


async def test_unreadable_index_list_shows_cause_no_choice_and_rest_works(site, page):
    await _two_indexes(site)
    await page.route(
        "**/api/subjects/demo/indexes",
        lambda route: route.fulfill(status=500, json={"detail": "indexes could not be read"}),
    )
    await page.goto(f"{site.url}/s/demo?tab=material")
    await expect(page.get_by_role("alert")).to_contain_text("indexes could not be read")
    await expect(index_select(page)).to_have_count(0)
    await expect(files(page)).to_contain_text("a.md")
    await search(page, LEDGER)
    await expect(page.locator("main ol li").first).to_contain_text(LEDGER)


async def test_two_quick_choices_end_on_active_index(site, page):
    await _two_indexes(site)
    await page.goto(f"{site.url}/s/demo?tab=material")
    control = index_select(page)
    await expect(control).to_have_value("default")

    entered, release = asyncio.Event(), asyncio.Event()

    async def hold_use(route):
        entered.set()
        await release.wait()
        await route.continue_()

    await page.route("**/api/subjects/demo/indexes/fixed/use", hold_use)
    await control.select_option("fixed")
    await asyncio.wait_for(entered.wait(), 10)
    await expect(control).to_have_attribute("aria-busy", "true")
    # Second choice while the first is in flight is put back immediately.
    await control.select_option("default")
    await expect(control).to_have_value("default")
    release.set()
    await expect(control).to_have_attribute("aria-busy", "false")
    await expect(control).to_have_value("fixed")

    # A refusal that arrives after another switch happened still leaves the active index chosen.
    entered2, release2 = asyncio.Event(), asyncio.Event()

    async def refuse_slowly(route):
        entered2.set()
        await release2.wait()
        await route.fulfill(status=409, json={"detail": "too late"})

    await page.unroute("**/api/subjects/demo/indexes/fixed/use")
    await page.route("**/api/subjects/demo/indexes/default/use", refuse_slowly)
    await control.select_option("default")
    await asyncio.wait_for(entered2.wait(), 10)
    # Meanwhile Core switches to default in the terminal.
    sw = await site.client.post("/api/subjects/demo/indexes/default/use", json={})
    assert sw.status_code == 200, sw.text
    release2.set()
    await expect(control).to_have_attribute("aria-busy", "false")
    await expect(control).to_have_value("default")


async def test_keyboard_and_narrow_viewport_with_long_title(site, page):
    await _two_indexes(site)
    await page.goto(f"{site.url}/s/demo?tab=material")
    control = index_select(page)
    await expect(control).to_have_value("default")

    await read_again(page).focus()
    await page.keyboard.press("Tab")
    await expect(control).to_be_focused()
    await page.keyboard.type("f")
    await expect(control).to_have_value("fixed")

    # Narrow 375px viewport with a very long title: nothing overflows sideways.
    long_title = "VeryLongIndexTitleWithoutSpaces" * 5
    await page.route(
        "**/api/subjects/demo/indexes",
        lambda route: route.fulfill(
            json={
                "items": [
                    {
                        "name": "fixed",
                        "title": long_title,
                        "active": True,
                        "searchable": 1,
                        "waiting": 2,
                        "failed": 0,
                    },
                    {
                        "name": "default",
                        "title": "Standard",
                        "active": False,
                        "searchable": 1,
                        "waiting": 0,
                        "failed": 0,
                    },
                ]
            }
        ),
    )
    await page.set_viewport_size({"width": 375, "height": 812})
    await page.reload()
    await expect(index_select(page)).to_be_visible()
    assert await page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


async def test_read_again_after_switch_while_other_index_queued_shows_refusal(
    site, page, gate, tmp_path
):
    gate.set()
    await _two_indexes(site)
    other = tmp_path / "other"
    other.mkdir()
    (other / "o.md").write_text("# O\n\nhold\n")

    gate.clear()
    held = await site.client.post("/api/subjects/other/index", json={"path": str(other)})
    assert held.status_code == 202, held.text
    queued = await site.client.post("/api/subjects/demo/index", json={"index": "default"})
    assert queued.status_code == 202, queued.text
    used = await site.client.post("/api/subjects/demo/indexes/fixed/use", json={})
    assert used.status_code == 200, used.text

    await page.goto(f"{site.url}/s/demo?tab=material")
    await read_again(page).click()
    alert = page.locator("main").get_by_role("alert")
    await expect(alert).to_contain_text(f"job {queued.json()['id']}")
    await expect(alert).to_contain_text("default")

    gate.set()
    await wait_job(site.client, held.json()["id"])
    await wait_job(site.client, queued.json()["id"])


async def test_opening_page_and_material_starts_no_service(site, page, monkeypatch):
    await _two_indexes(site)
    used: list[str] = []
    real_use = FixedWorker.use

    @asynccontextmanager
    async def spy(self, work: str):
        used.append(work)
        async with real_use(self, work) as client:
            yield client

    monkeypatch.setattr(FixedWorker, "use", spy)
    await page.goto(f"{site.url}/s/demo")
    await page.wait_for_load_state("networkidle")
    await open_tab(page, "Material")
    await expect(index_select(page)).to_be_visible()
    await page.wait_for_load_state("networkidle")
    assert used == []


async def test_reading_stopped_early_and_jobs_panel_name_non_default_index(site, page):
    await _two_indexes(site)
    store = await site.app.state.dishka_container.get(JobStore)
    await store.add(
        Job(
            "index",
            "demo",
            None,
            state="failed",
            created_at=now(10),
            finished_at=now(11),
            error="disk full",
            params={"index": "fixed"},
        )
    )
    await page.goto(f"{site.url}/settings")
    await expect(job_row(page, "demo", "failed")).to_contain_text("· fixed")
    await expect(job_row(page, "demo", "succeeded").last).not_to_contain_text("· default")

    # On Material: failed job for non-active fixed names Fixed-size.
    await page.goto(f"{site.url}/s/demo?tab=material")
    banner = page.get_by_role("region", name="Reading stopped early")
    await expect(banner).to_contain_text("This was the index Fixed-size.")

    # Failed job for active default does not add the index line.
    await page.route(
        "**/api/jobs",
        lambda route: route.fulfill(
            json={"jobs": [index_job(99, "failed", index="default", error="disk full")]}
        ),
    )
    await page.reload()
    await expect(banner).to_be_visible()
    await expect(banner).not_to_contain_text("This was the index")

    # Course with no recorded index: failed first --index fixed shows `fixed`; failed default does not.
    await page.route(
        "**/api/subjects/demo/indexes", lambda route: route.fulfill(json={"items": []})
    )
    await page.route(
        "**/api/jobs",
        lambda route: route.fulfill(
            json={"jobs": [index_job(100, "failed", index="fixed", error="preset refused")]}
        ),
    )
    await page.reload()
    await expect(banner).to_contain_text("This was the index fixed.")

    await page.route(
        "**/api/jobs",
        lambda route: route.fulfill(
            json={"jobs": [index_job(101, "failed", index="default", error="failed early")]}
        ),
    )
    await page.reload()
    await expect(banner).to_be_visible()
    await expect(banner).not_to_contain_text("This was the index")


async def test_navigating_to_another_course_triggers_no_spurious_outline_reread(site, page):
    await index(site, "a", **{"a.md": TWO_PARAS})
    assert (await indexed(site.client, "a", index="fixed"))["state"] == "succeeded"
    used = await site.client.post("/api/subjects/a/indexes/fixed/use", json={})
    assert used.status_code == 200, used.text
    await index(site, "b", **{"b.md": f"# B\n\n{LEDGER}\n"})

    await page.goto(f"{site.url}/s/a?tab=material")
    await expect(index_select(page)).to_have_value("fixed")
    await page.wait_for_load_state("networkidle")

    b_outlines: list[str] = []
    page.on(
        "request",
        lambda r: (
            b_outlines.append(r.url) if urlsplit(r.url).path == "/api/subjects/b/outline" else None
        ),
    )
    await page.evaluate("window.__spa = true")
    await page.get_by_role("navigation", name="Courses").get_by_role("link", name="b").click()
    await expect(page.get_by_role("heading", name="b", exact=True)).to_be_visible()
    await page.wait_for_load_state("networkidle")
    await page.wait_for_timeout(300)
    assert await page.evaluate("window.__spa") is True
    assert len(b_outlines) == 1


async def test_navigating_between_material_tabs_clears_switch_refusal(site, page):
    await index(site, "a", **{"a.md": TWO_PARAS})
    assert (await indexed(site.client, "a", index="fixed"))["state"] == "succeeded"
    await index(site, "b", **{"b.md": f"# B\n\n{LEDGER}\n"})

    await page.route(
        "**/api/subjects/a/indexes/fixed/use",
        lambda route: route.fulfill(status=409, json={"detail": "course a refused switch"}),
    )
    await page.goto(f"{site.url}/s/a?tab=material")
    control = index_select(page)
    await expect(control).to_have_value("default")
    await control.select_option("fixed")
    alert = files(page).get_by_role("alert")
    await expect(alert).to_contain_text("course a refused switch")

    await page.evaluate(
        """() => {
            window.__spa = true;
            const link = document.createElement("a");
            link.href = "/s/b?tab=material";
            link.textContent = "Go to b material";
            link.id = "direct-b-material";
            document.body.appendChild(link);
        }"""
    )
    await page.locator("#direct-b-material").click()
    await expect(files(page)).to_contain_text("b.md")
    assert await page.evaluate("window.__spa") is True
    assert urlsplit(page.url).path == "/s/b"
    assert urlsplit(page.url).query == "tab=material"
    await expect(files(page).get_by_role("alert")).to_have_count(0)
    await expect(index_select(page)).to_have_count(0)
