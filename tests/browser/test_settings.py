"""Settings: the command that connects an agent, the appearance, and what Groundly did."""

import pytest
from groundly_server.modules.jobs import Job
from groundly_server.modules.jobs.ports import JobStore
from playwright.async_api import expect

COMMAND = "groundly skill install"


async def add_job(site, job: Job) -> None:
    store = await site.app.state.dishka_container.get(JobStore)
    await store.add(job)


def failed_import(state: str) -> Job:
    params = {"path": "/gone.groundly", "replace": False}
    return Job("import", "demo", None, state=state, created_at="t", params=params)


async def test_settings_gives_the_command_to_connect_an_agent(site, page):
    await page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    await page.goto(site.url)
    await page.get_by_role("link", name="Settings").click()
    await expect(page.get_by_role("heading", name="Connect your agent")).to_be_visible()
    await expect(page.get_by_role("textbox", name="Command to connect your agent")).to_have_value(
        COMMAND
    )
    await page.get_by_role("button", name="Copy").click()
    await expect(page.get_by_role("button", name="Copied")).to_be_visible()
    assert await page.evaluate("navigator.clipboard.readText()") == COMMAND
    await expect(page.get_by_role("button", name="Copy", exact=True)).to_be_visible(timeout=4000)


async def test_a_refused_clipboard_selects_the_command(site, page):
    await page.add_init_script(
        """navigator.clipboard.writeText = () =>
            Promise.reject(new DOMException("refused", "NotAllowedError"));"""
    )
    await page.goto(f"{site.url}/settings")
    await page.get_by_role("button", name="Copy").click()
    await expect(page.get_by_role("button", name="Selected, copy it")).to_be_visible()
    selected = await page.evaluate(
        """() => { const field = document.activeElement;
            return field.value?.slice(field.selectionStart, field.selectionEnd); }"""
    )
    assert selected == COMMAND


async def test_the_chosen_appearance_is_kept(site, page):
    await page.emulate_media(color_scheme="light")
    await page.goto(f"{site.url}/settings")
    await page.get_by_role("radio", name="Dark").check()
    await page.reload()
    await expect(page.get_by_role("radio", name="Dark")).to_be_checked()
    assert await page.evaluate("document.documentElement.classList.contains('dark')")


@pytest.mark.parametrize("state", ["failed", "interrupted"])
async def test_a_failed_import_can_be_retried_from_activity(site, page, state):
    await add_job(site, failed_import(state))
    await page.goto(f"{site.url}/settings")
    jobs = page.get_by_role("region", name="Jobs").get_by_role("listitem")
    old = jobs.filter(has_text=state).filter(has_text="Import")
    await old.get_by_role("button", name="Retry").click()
    await expect(jobs.filter(has_text="Import")).to_have_count(2)
    listed = (await site.client.get("/api/jobs")).json()["jobs"]
    assert [(j["kind"], j["subject"]) for j in listed] == [("import", "demo")] * 2


async def test_activity_reads_while_the_browser_says_it_is_offline(site, page):
    """Groundly is on this computer: nothing waits for the browser to be online."""
    await add_job(site, failed_import("failed"))
    await page.goto(f"{site.url}/settings")
    row = page.get_by_role("region", name="Jobs").get_by_role("listitem")
    await expect(row).to_have_count(1)
    await page.evaluate("dispatchEvent(new Event('offline'))")
    await row.get_by_role("button", name="Retry").click()
    await expect(row).to_have_count(2)
