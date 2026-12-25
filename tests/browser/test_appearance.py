"""Dark, light and the computer's setting, read from the page Core serves."""

import re

import pytest
from playwright.async_api import Page, expect

DARK = re.compile(r"(^|\s)dark(\s|$)")
BUNDLE = "**/_app/**/*.js"
AT_LOAD = """addEventListener("DOMContentLoaded", () => {
    window.darkAtLoad = document.documentElement.classList.contains("dark");
});"""
REFUSED = """for (const area of ["localStorage", "sessionStorage"])
    Object.defineProperty(window, area, { configurable: true, get() {
        throw new DOMException("refused", "SecurityError");
    } });"""
# Each token as the browser paints it.
PAINTED = """([dark, names]) => {
    document.documentElement.classList.toggle("dark", dark);
    const root = getComputedStyle(document.documentElement);
    const probe = document.createElement("div");
    probe.className = "border";
    document.body.append(probe);
    const found = { bare: getComputedStyle(probe).borderTopColor, scheme: root.colorScheme };
    for (const name of names) {
        if (!root.getPropertyValue(`--${name}`)) continue;
        probe.style.color = `var(--${name})`;
        found[name] = getComputedStyle(probe).color;
    }
    probe.remove();
    return found;
}"""
SURFACES = ["background", "sidebar", "card", "muted", "border"]
TEXTS = ["foreground", "muted-foreground", "destructive"]
PAIRS = [(text, surface) for text in TEXTS for surface in SURFACES]
PAIRS.append(("primary-foreground", "primary"))


def luminance(colour: str) -> float:
    channels = [int(n) / 255 for n in re.findall(r"\d+", colour)[:3]]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one: str, other: str) -> float:
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


async def at_load(page: Page, url: str) -> bool:
    """Whether the page was dark before the app ran: its bundle never arrives."""
    await page.route(BUNDLE, lambda route: route.abort())
    await page.add_init_script(AT_LOAD)
    await page.goto(url)
    return await page.evaluate("window.darkAtLoad")


@pytest.mark.parametrize(("stored", "computer"), [("dark", "light"), ("light", "dark")])
async def test_a_stored_choice_beats_the_computers_setting(site, page, stored, computer):
    await page.emulate_media(color_scheme=computer)
    await page.add_init_script(f"localStorage.setItem('groundly:theme', '{stored}')")
    assert await at_load(page, site.url) is (stored == "dark")


async def test_the_page_follows_the_computers_setting_live(site, page):
    await page.emulate_media(color_scheme="light")
    await page.goto(f"{site.url}/settings")
    await expect(page.get_by_role("radio", name="Computer's setting")).to_be_checked()
    html = page.locator("html")
    await expect(html).not_to_have_class(DARK)
    await page.emulate_media(color_scheme="dark")
    await expect(html).to_have_class(DARK)
    await page.emulate_media(color_scheme="light")
    await expect(html).not_to_have_class(DARK)


async def test_refused_storage_still_gives_a_theme(site, page):
    await page.emulate_media(color_scheme="dark")
    await page.add_init_script(REFUSED)
    await page.add_init_script(AT_LOAD)
    await page.goto(f"{site.url}/settings")
    assert await page.evaluate("window.darkAtLoad") is True
    await page.get_by_role("radio", name="Light").check()
    await expect(page.locator("html")).not_to_have_class(DARK)


async def test_the_logo_follows_the_choice_not_the_computer(site, page):
    await page.emulate_media(color_scheme="light")
    await page.add_init_script("localStorage.setItem('groundly:theme', 'dark')")
    await page.goto(site.url)
    await expect(page.locator('img[src="/groundly-mark-dark.svg"]')).to_be_visible()
    await expect(page.locator('img[src="/groundly-mark-light.svg"]')).to_be_hidden()


async def test_every_token_pair_is_readable(site, page):
    await page.goto(f"{site.url}/settings")
    await expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    names = sorted({name for pair in PAIRS for name in pair})
    for dark in (False, True):
        theme = "dark" if dark else "light"
        found = await page.evaluate(PAINTED, [dark, names])
        assert found["scheme"] == theme
        assert found["bare"] == found["border"], "a bare border takes the border token"
        low = {
            f"{text} on {surface}": round(contrast(found[text], found[surface]), 2)
            for text, surface in PAIRS
            if contrast(found[text], found[surface]) < 4.5
        }
        assert not low, f"{theme}: {low}"
