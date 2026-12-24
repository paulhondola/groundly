"""The colour names in the theme."""

import re

from tests.website.conftest import WEBSITE


def test_every_colour_name_in_use_is_in_the_theme():
    """CSS and canvas both ignore a name that doesn't exist, without a warning. Tailwind classes such
    as text-mute aren't checked."""
    source = WEBSITE / "src"
    files = [path for path in source.rglob("*") if path.suffix in (".svelte", ".ts", ".css")]
    text = "\n".join(path.read_text() for path in files)
    # Only the theme itself: the light class sets some of its names again.
    theme = (source / "app.css").read_text().partition("@theme static {")[2].partition("\n}")[0]
    known = set(re.findall(r"--color-([\w-]+):", theme))
    used = set(re.findall(r"var\(--color-([\w-]+)", text))
    used |= set(re.findall(r'\bcolour\("([\w-]+)"\)', text))
    assert {"ink", "bg", "bright"} <= used
    assert used <= known
