"""Every package carries one version, and pins the others of ours to it."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _project(folder: Path) -> dict:
    return tomllib.loads((folder / "pyproject.toml").read_text())["project"]


def _packages() -> dict[str, dict]:
    workspace = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["uv"]["workspace"]
    folders = [ROOT, *(ROOT / member for member in workspace["members"])]
    return {folder.name: _project(folder) for folder in folders}


VERSION = _project(ROOT)["version"]


def test_every_package_has_the_same_version() -> None:
    assert {name: p["version"] for name, p in _packages().items()} == dict.fromkeys(
        _packages(), VERSION
    )


def test_every_pin_of_our_own_packages_names_it() -> None:
    wrong = [
        f"{name}: {requirement}"
        for name, project in _packages().items()
        for group in [
            project.get("dependencies", []),
            *project.get("optional-dependencies", {}).values(),
        ]
        for requirement in group
        if requirement.startswith("groundly-") and not requirement.endswith(f"=={VERSION}")
    ]
    assert wrong == []


def test_the_page_has_it_too() -> None:
    page = json.loads((ROOT / "apps/ui/package.json").read_text())["version"]
    assert page == re.sub(r"rc(\d+)$", r"-rc.\1", VERSION)
