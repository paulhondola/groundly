"""`groundly[research]` adds only its own packages, and a plain install has none of them."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _packages(*extra: str) -> set[str]:
    """The names the lockfile installs for a student, or with an extra."""
    out = subprocess.run(
        ["uv", "export", "--frozen", "--offline", "--no-dev", "--no-hashes"]
        + ["--no-emit-workspace", *extra],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return set(re.findall(r"^[A-Za-z0-9][\w.-]*", out, re.MULTILINE))


def test_a_plain_install_has_no_mineru() -> None:
    assert not {"mineru-vl-utils", "mineru"} & _packages()


def test_the_extra_adds_only_its_own_packages() -> None:
    plain, research = _packages(), _packages("--extra", "research")
    assert research - plain == {
        "mineru-vl-utils",
        "aiofiles",
        "httpx-retries",
        "loguru",
        "win32-setctime",
    }
    assert plain <= research
