"""Every test folder must have exactly one primary CI job."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
# pytest's testpaths: CI jobs name folders under tests/ only, so test files elsewhere run nowhere.
SEARCHED = ["tests", "apps", "packages", "services"]


def test_every_test_file_is_run_by_exactly_one_ci_job() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    files = [
        f.relative_to(ROOT)
        for top in SEARCHED
        for f in (ROOT / top).rglob("test_*.py")
        if "node_modules" not in f.parts
    ]
    stray = sorted(str(f) for f in files if f.parts[0] != "tests" or len(f.parts) < 3)
    folders = sorted({f.parts[1] for f in files if f.parts[0] == "tests" and len(f.parts) >= 3})
    # Platform smoke jobs can name individual tests without owning the whole folder.
    counts = {name: len(re.findall(rf"\btests/{name}/?(?=$|[\s'\"}}\],])", ci)) for name in folders}
    uncovered = [name for name, n in counts.items() if n == 0]
    duplicated = [name for name, n in counts.items() if n > 1]
    assert stray == []
    assert uncovered == []
    assert duplicated == []
