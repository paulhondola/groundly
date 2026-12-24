"""What search engines, link previews and AI agents read: the same pages at the same addresses."""

import re
from html import unescape
from urllib.parse import urljoin
from urllib.request import urlopen
from xml.etree import ElementTree

import pytest

from tests.website.conftest import WEBSITE

SITE = "https://paulhondola.github.io/groundly/"
PAGES = {"index.html": SITE} | {name: SITE + name for name in ("research.html", "engineering.html")}
LOC = "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"
# On main, as raw text, so an agent gets the document and not GitHub's page around it.
RAW = "https://raw.githubusercontent.com/paulhondola/groundly/main/"
DOCUMENTS = [
    "docs/superpowers/specs/2026-12-09-v2-architecture-design.md",
    "docs/v2/architecture-map.md",
]


@pytest.fixture(params=["site", "subsite"])
def home(request):
    """Each build, at the root and in a sub-folder. Both name the published address."""
    return request.getfixturevalue(request.param)


def _get(address: str) -> bytes:
    with urlopen(address) as response:
        return response.read()


def _tags(html: str, name: str) -> list[str]:
    """The addresses or texts of every head tag with this name."""
    pattern = rf'<(?:link|meta) (?:rel|property|name)="{name}" (?:href|content)="([^"]*)"'
    return [unescape(value) for value in re.findall(pattern, html)]


def _png(data: bytes) -> tuple[int, int, int]:
    """Width, height and colour type, from the header."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    return int.from_bytes(data[16:20]), int.from_bytes(data[20:24]), data[25]


def _sitemap(home: str) -> list[str]:
    return [loc.text or "" for loc in ElementTree.fromstring(_get(home + "sitemap.xml")).iter(LOC)]


@pytest.mark.parametrize("folder", ["build", "build-sub"])
def test_every_page_search_may_show_has_one_address(site, subsite, folder):
    build = WEBSITE / folder
    found = {}
    for file in build.rglob("*.html"):
        html = file.read_text(encoding="utf-8")
        name = file.relative_to(build).as_posix()
        if name == "404.html" or _tags(html, "robots") == ["noindex"]:
            assert not _tags(html, "canonical") and not _tags(html, "og:url"), name
            continue
        [found[name]] = _tags(html, "canonical")
        assert _tags(html, "og:url") == [found[name]]
    assert found == PAGES


def test_the_sitemap_lists_the_same_addresses(home):
    assert sorted(_sitemap(home)) == sorted(PAGES.values())


@pytest.mark.parametrize("name", PAGES)
def test_a_shared_link_shows_a_picture_of_the_size_it_says(home, name):
    html = _get(home + name).decode()
    [image] = _tags(html, "og:image")
    assert image.startswith(SITE)
    data = _get(home + image.removeprefix(SITE))
    size = [int(_tags(html, f"og:image:{side}")[0]) for side in ("width", "height")]
    assert size == [1200, 630] == list(_png(data)[:2])
    assert len(data) < 300_000
    assert _tags(html, "og:image:alt")[0]
    assert _tags(html, "twitter:card") == ["summary_large_image"]


@pytest.mark.parametrize("name", PAGES)
def test_a_home_screen_icon_is_opaque_and_180_wide(home, name):
    [icon] = _tags(_get(home + name).decode(), "apple-touch-icon")
    # Colour type 2 has no transparency, which iOS would fill with black.
    assert _png(_get(urljoin(home + name, icon))) == (180, 180, 2)


def test_llms_txt_names_every_page_and_documents_that_exist(home):
    for name in PAGES:
        assert _tags(_get(home + name).decode(), "describedby") == [SITE + "llms.txt"]
    links = re.findall(r"\]\(([^)]*)\)", _get(home + "llms.txt").decode())
    assert [link for link in links if link.startswith(SITE)] == _sitemap(home)
    documents = [link.removeprefix(RAW) for link in links if link.startswith(RAW)]
    assert documents == DOCUMENTS
    for document in documents:
        assert (WEBSITE.parent / document).is_file(), document


def test_llms_txt_has_the_commands_of_the_page(home):
    listed = re.search(r"```sh\n(.*?)```", _get(home + "llms.txt").decode(), re.DOTALL)
    shown = re.search(r'<ol[^>]* id="cmds".*?</ol>', _get(home).decode(), re.DOTALL)
    assert listed and shown
    commands = [
        unescape(re.sub(r"<.*?>", "", code))
        for code in re.findall(r"<code[^>]*>(.*?)</code>", shown[0], re.DOTALL)
    ]

    # The course and its folder are the reader's own, so the two may show different ones.
    def same(lines: list[str]) -> list[str]:
        return [re.sub(r"^(groundly index) .*", r"\1", line) for line in lines]

    assert commands and same(listed[1].splitlines()) == same(commands)
