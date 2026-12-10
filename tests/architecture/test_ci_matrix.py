"""Every test folder must be run by exactly one CI job, or it silently goes untested."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]


def test_every_test_folder_is_run_by_exactly_one_ci_job() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    folders = sorted(
        d.name for d in (ROOT / "tests").iterdir() if d.is_dir() and any(d.glob("test_*.py"))
    )
    counts = {name: len(re.findall(rf"\btests/{name}\b", ci)) for name in folders}
    uncovered = [name for name, n in counts.items() if n == 0]
    duplicated = [name for name, n in counts.items() if n > 1]
    assert uncovered == []
    assert duplicated == []
