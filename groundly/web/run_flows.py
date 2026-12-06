"""What each page-run flow may touch: its Groundly tools and its packaged skill.

Shared by every agent the page can start, so a flow's allowlist is defined once.
"""

from importlib.resources import files
from typing import Literal, cast

Flow = Literal["map", "write", "grade"]

FLOW_TOOLS: dict[Flow, tuple[str, ...]] = {
    "map": ("outline", "get_page", "search", "submit_tree"),
    "write": ("list_subjects", "progress", "topic", "search", "get_page", "submit_questions"),
    "grade": ("review_answers", "get_page"),
}
_SKILLS: dict[Flow, str] = {
    "write": "groundly-questions",
    "grade": "groundly-grade",
    "map": "groundly-map",
}


def flow_tools(kind: str) -> frozenset[str]:
    """Return bare Groundly tool names permitted for a page-run flow."""
    if kind not in FLOW_TOOLS:
        raise KeyError(kind)
    return frozenset(FLOW_TOOLS[cast(Flow, kind)])


def _skill_path(kind: str) -> str:
    if kind not in _SKILLS:
        raise KeyError(kind)
    return str(files("groundly").joinpath("skills", _SKILLS[cast(Flow, kind)], "SKILL.md"))
