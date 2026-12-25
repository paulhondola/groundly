"""Keeping this computer's paths out of the causes stored for course files."""

import re

# Where an absolute path starts: POSIX, `~`, a Windows drive, a UNC share (also as `repr` doubles
# it) or a file URL. A slash after a word, a dot or another slash is none: "and/or", "./a",
# "https://host/page".
_ABSOLUTE_PATH = re.compile(
    r"(?<![\w./\\-])/(?![\s/])"
    r"|~[/\\]|(?<![A-Za-z])[A-Za-z]:[\\/]|file:/"
    r"|(?<![\w\\])\\{2,}[\w?.]"
    r"|(?<!http:)(?<!https:)(?<![\w./\\-])//[\w?.]"
)

# In place of a cause an earlier version stored with a path in it.
UNSHOWN_CAUSE = (
    "an earlier version of Groundly recorded no cause that can be shown — index the subject again"
)


def without_path(cause: str | None, fallback: str) -> str | None:
    """`cause`, or `fallback` whole when it holds an absolute path. A path can hold spaces, so
    where one ends is unknown and nothing is cut out of the text."""
    return fallback if cause and _ABSOLUTE_PATH.search(cause) else cause
