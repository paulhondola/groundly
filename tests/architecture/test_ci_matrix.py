"""Every test folder must have exactly one primary CI job."""

import re
import tomllib
from pathlib import Path

from tooling.ci_jobs import JOBS, PY

ROOT = Path(__file__).parents[2]
# pytest's testpaths: CI jobs name folders under tests/ only, so test files elsewhere run nowhere.
SEARCHED = ["tests", "apps", "packages", "services"]
CI = (ROOT / ".github/workflows/ci.yml").read_text()


def blocks() -> dict[str, str]:
    """Each job of ci.yml with the lines under its name."""
    jobs = CI.split("\njobs:\n", 1)[1]
    return dict(re.findall(r"^  ([\w-]+):\n((?:    .*\n|\n)+)", jobs, re.MULTILINE))


def reported() -> set[str]:
    """Every job as GitHub names it: one with a matrix is one job for each entry."""
    jobs = blocks()
    assert "    name: py (${{ matrix.name }})\n" in jobs.pop("py")
    names = {f"py ({name})" for name in PY}
    for job, block in jobs.items():
        assert not re.search(r"^    name:", block, re.MULTILINE), job
        entries = re.search(r"^      matrix:\n +\w+: \[(.+)\]\n", block, re.MULTILINE)
        assert bool(entries) == ("    strategy:\n" in block), job
        names |= {f"{job} ({entry})" for entry in entries[1].split(", ")} if entries else {job}
    return names


def test_every_test_file_is_run_by_exactly_one_ci_job() -> None:
    # The `py` matrix comes from the script's table, not from ci.yml.
    ci = "\n".join([CI, *(tests for _, tests in PY.values())])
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


def test_the_jobs_a_review_does_not_wait_for_exist() -> None:
    """Servo starts the review before these end. A renamed job would hold it back for good."""
    slow = tomllib.loads((ROOT / ".servo/config.toml").read_text())["ci"]["slow_jobs"]
    jobs = reported()
    sandboxes = {name for name in jobs if name.startswith("linux-sandbox (")}
    alone = {"workspace", "browser", "windows", "py (bridge)"}
    alone |= {"macos", "macos-models", "macos-kills"}
    assert set(slow) == alone | sandboxes
    assert set(slow) <= jobs


def test_every_job_waits_for_the_choice() -> None:
    jobs = blocks()
    listed = {"changes", "quick", "py", *(job for job in JOBS if not job.startswith("py ("))}
    assert set(jobs) == listed
    for name in listed - {"changes"}:
        assert "    needs: changes\n" in jobs[name], name
        condition = f"    if: contains(fromJSON(needs.changes.outputs.jobs), '{name}')\n"
        assert condition in jobs[name], name


def test_a_run_always_starts() -> None:
    """Servo needs a run on every commit, so no filter may stop one from starting."""
    triggers = CI.split("\njobs:\n", 1)[0]
    assert "paths:" not in triggers
    assert "paths-ignore:" not in triggers


def test_the_macos_jobs_share_out_every_slow_test() -> None:
    """`macos` leaves out only the one file `macos-kills` runs whole, and the markers share out
    the rest, so no `slow` or `models` test can fall between them."""
    kills = "tests/integration/test_backup_kills.py"
    shares = {
        "macos": f'-m "slow and not models" --ignore={kills}',
        "macos-models": "-m models",
        "macos-kills": kills,
    }
    for name, share in shares.items():
        commands = re.findall(r"pytest (.*)", blocks()[name])
        assert commands == [f"{share} -q --durations=20"], name
        assert "    runs-on: macos-latest\n" in blocks()[name], name
    assert (ROOT / kills).exists()
    assert JOBS["macos-kills"] == JOBS["macos"]


def test_the_macos_job_installs_the_extra() -> None:
    """Its tests need the research extra; every other job runs on the plain install."""
    jobs = blocks()
    assert "uv sync --locked --extra research\n" in jobs["macos"]
    assert "uv run --locked --extra research pytest " in jobs["macos"]
    assert [name for name, block in jobs.items() if "--extra" in block] == ["macos"]


def test_a_pr_is_compared_with_its_whole_target() -> None:
    """The first parent of GitHub's merge commit, which `ref` would replace with another one."""
    choice = blocks()["changes"]
    assert "github.event_name == 'push' && github.event.before || 'HEAD^1' }}" in choice
    assert "ref:" not in choice
