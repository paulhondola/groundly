"""What each page-run flow may touch: its Groundly tools, its packaged skill and the server.

Shared by every agent the page can start, so a flow's allowlist is defined once.
"""

import sys
from importlib.resources import files

WRITE_TOOLS = tuple(
    f"mcp__groundly__{name}"
    for name in ("list_subjects", "progress", "topic", "search", "get_page", "submit_questions")
)
GRADE_TOOLS = ("mcp__groundly__review_answers", "mcp__groundly__get_page")
MAP_TOOLS = tuple(
    f"mcp__groundly__{name}"
    for name in (
        "outline",
        "get_page",
        "search",
        "submit_tree",
    )
)
_TOOLS = {"write": WRITE_TOOLS, "grade": GRADE_TOOLS, "map": MAP_TOOLS}
_SKILLS = {"write": "groundly-questions", "grade": "groundly-grade", "map": "groundly-map"}
_PREFIX = "mcp__groundly__"


def flow_tools(kind: str) -> frozenset[str]:
    """Return bare Groundly tool names permitted for a page-run flow."""
    return frozenset(name.removeprefix(_PREFIX) for name in _TOOLS[kind])


def mcp_config(mcp_url: str | None, *, map_subject: str | None = None) -> dict:
    """Groundly only: the running process's /mcp under `start`, else this installation's stdio."""
    if mcp_url and map_subject is None:
        # The header labels the run's own card on the page (groundly/mcp/activity.py).
        server = {"type": "http", "url": mcp_url, "headers": {"X-Groundly-Page-Run": "1"}}
    else:
        # -P: the run directory never lands on sys.path, so nothing there shadows groundly
        server = {"command": sys.executable, "args": ["-P", "-m", "groundly", "mcp"]}
        if map_subject is not None:
            server["args"].extend(["--page-map-subject", map_subject])
    return {"mcpServers": {"groundly": server}}


def _skill_path(kind: str) -> str:
    return str(files("groundly").joinpath("skills", _SKILLS[kind], "SKILL.md"))
