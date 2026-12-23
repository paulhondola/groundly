"""The packaged skills: the CLI installs them and the ACP bridge hands one to each run."""

from importlib.resources import files

SKILL_NAMES = ("groundly-map", "groundly-questions", "groundly-grade")


def skill_text(name: str) -> str:
    return (files("groundly_contracts") / "skills" / name / "SKILL.md").read_text("utf-8")
