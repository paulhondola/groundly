"""The built website in headless Chromium, behind a plain static host."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
from playwright.async_api import Error, async_playwright

from tests.web.serve import serve

WEBSITE = Path(__file__).parents[2] / "web"
NO_BUILD = "no website build — run: pnpm run build:test in web/"
NO_BROWSER = "no browser — run: uv run playwright install --only-shell chromium"


def _unavailable(reason: str) -> NoReturn:
    if os.environ.get("CI"):
        pytest.fail(reason)
    pytest.skip(reason)


def _served(folder: str, prefix: str = "") -> Iterator[str]:
    if not (WEBSITE / folder / "index.html").is_file():
        _unavailable(NO_BUILD)
    with serve(WEBSITE / folder, prefix) as url:
        yield url


@pytest.fixture(scope="session")
def site():
    yield from _served("build")


@pytest.fixture(scope="session")
def subsite():
    yield from _served("build-sub", "/groundly")


@pytest.fixture
def problems():
    """What went wrong in the browser; a test that expects some clears the list."""
    found: list[str] = []
    yield found
    assert not found


@pytest.fixture
async def open_page(problems):
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch()
        except Error as error:
            if "Executable doesn't exist" not in str(error):
                raise
            _unavailable(NO_BROWSER)

        def failed(request):
            # Aborted: a page change drops requests. csp: without JavaScript, modulepreload.
            if request.failure not in ("net::ERR_ABORTED", "csp"):
                problems.append(f"{request.url}: {request.failure}")

        def answered(response):
            if response.status >= 400:
                problems.append(f"{response.url}: {response.status}")

        def logged(message):
            if message.type == "error":
                problems.append(message.text)

        def threw(error):
            # A page that is drawn before the fade is ready changes without one.
            if "Page already revealed" not in str(error.error):
                problems.append(str(error.error))

        async def open_page(**context_options: Any):
            context_options.setdefault("viewport", {"width": 1440, "height": 900})
            # Only the tests of the saved copy allow it: the others test the pages as they are served.
            context_options.setdefault("service_workers", "block")
            context = await browser.new_context(**context_options)
            context.on("console", logged)
            context.on("weberror", threw)
            context.on("requestfailed", failed)
            context.on("response", answered)
            return await context.new_page()

        yield open_page
        await browser.close()


@pytest.fixture
async def page(open_page):
    return await open_page()
