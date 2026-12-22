"""Every link between the three pages, at the root and under a sub-folder."""

import pytest
from playwright.async_api import expect

PAGES = {
    "index.html": "Pick up where",
    "research.html": "Swap a stage",
    "engineering.html": "Every request",
}


@pytest.mark.parametrize("host", ["site", "subsite"])
async def test_every_link_inside_the_site_works(request, page, host):
    base = request.getfixturevalue(host)
    for start in PAGES:
        await page.goto(base + start)
        links = set(await page.eval_on_selector_all("a[href]", "all => all.map((a) => a.href)"))
        inside = {link for link in links if link.startswith(base)}
        assert not {link for link in links - inside if "127.0.0.1" in link}
        assert {base + name for name in PAGES if name != start} <= {
            link.split("#")[0] for link in inside
        }
        for link in sorted(inside):
            name, _, target = link.removeprefix(base).partition("#")
            await page.goto(base + name)
            await expect(page.locator("h1")).to_contain_text(PAGES[name])
            if target:
                await expect(page.locator(f"#{target}")).to_have_count(1)


@pytest.mark.parametrize("bar", ["header", "footer"])
async def test_the_top_bar_and_the_footer_change_pages(page, site, bar):
    await page.goto(site + "index.html")
    for label, name in (
        ("Research", "research.html"),
        ("Engineering", "engineering.html"),
        ("Study", "index.html"),
    ):
        await page.locator(bar).get_by_role("link", name=label, exact=True).click()
        await expect(page.locator("h1")).to_contain_text(PAGES[name])
