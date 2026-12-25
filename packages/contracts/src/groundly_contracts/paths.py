"""Keeping this computer's paths out of the causes stored for course files."""

import re

# Where an absolute path starts: POSIX, `~`, a Windows drive, a UNC share or a file URL. A slash
# after a word, a dot or another slash is none: "and/or", "./a", "https://host/page".
_ABSOLUTE_PATH = re.compile(
    r"(?<![\w./\\-])/(?![\s/])|~[/\\]|(?<![A-Za-z])[A-Za-z]:[\\/]|(?<![\w\\])\\\\[\w?]|file:/"
)


def without_path(cause: str | None, fallback: str) -> str | None:
    """`cause`, or `fallback` whole when it holds an absolute path. A path can hold spaces, so
    where one ends is unknown and nothing is cut out of the text."""
    return fallback if cause and _ABSOLUTE_PATH.search(cause) else cause
