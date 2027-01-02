"""A change runs the jobs it can affect, and anything in doubt runs all of them."""

import json
import subprocess
from pathlib import Path

import pytest

from tooling import ci_jobs
from tooling.ci_jobs import JOBS, changed_files, jobs_for

every = {*JOBS, "quick"}
TELEMETRY = jobs_for(["packages/telemetry/x.py"])
MACS = {"macos", "macos-models", "macos-kills"}
CLI = {"quick", "py (cli)", "workspace", "browser", "windows"} | MACS
SERVER = CLI | {"py (mcp)", "py (server)", "py (contracts)", "py (rag)", "ui", "linux-sandbox"}


@pytest.mark.parametrize(
    ("files", "jobs"),
    [
        (["docs/superpowers/plans/x.md", "README.md"], set()),
        (["docs/v2/parity.md"], {"quick"}),
        ([".claude/skills/review/SKILL.md"], {"quick"}),
        ([".servo/config.toml"], {"quick"}),
        (["docs/superpowers/specs/2026-12-09-v2-architecture-design.md"], set()),
        ([".github/moved-site/index.html"], {"quick", "browser"}),
        (["apps/ui/src/app.html"], {"quick", "ui", "browser", "browsers"}),
        (["tests/browser/conftest.py"], {"quick", "browser", "browsers"}),
        (
            ["services/bridge/src/x.py"],
            {"quick", "workspace", "browser", "linux-sandbox", "windows", "py (bridge)", "py (cli)"}
            | MACS,
        ),
        (
            ["tests/bridge/test_real_codex.py"],
            {"quick", "py (bridge)", "macos", "macos-kills", "linux-sandbox"},
        ),
        (["docs/a.md", "packages/telemetry/ă b.py"], TELEMETRY),
        # Links that no import shows: processes started by name, and the committed page build.
        (["apps/cli/src/x.py"], CLI),
        (["apps/mcp/src/x.py"], CLI | {"py (mcp)", "py (bridge)", "linux-sandbox"}),
        (["apps/server/src/x.py"], SERVER),
        (["packages/contracts/src/x.py"], every - {"install", "browsers"}),
        # What the clean install depends on.
        ([".github/workflows/publish.yml"], {"quick", "install"}),
        (["services/rag/pyproject.toml"], SERVER - {"ui"} | {"install"}),
        (["apps/cli/src/groundly_cli/app.py"], CLI | {"install"}),
        (["tooling/ci_jobs.py"], every),
        (["uv.lock"], every),
        (["services/ragtime/x.py"], every),
        (["brand-new.toml"], every),
    ],
)
def test_a_change_runs_only_what_it_can_affect(files: list[str], jobs: set[str]) -> None:
    assert TELEMETRY
    assert jobs_for(files) == jobs


def test_no_comparison_runs_everything() -> None:
    assert jobs_for(None) == every
    assert jobs_for([]) == every


def test_main_runs_everything_unless_only_docs_changed() -> None:
    assert jobs_for(["docs/superpowers/plans/x.md"], on_main=True) == set()
    assert jobs_for(["docs/v2/parity.md"], on_main=True) == {"quick"}
    assert jobs_for([".servo/config.toml"], on_main=True) == every
    assert jobs_for(["apps/ui/src/app.html"], on_main=True) == every
    assert jobs_for(["docs/v2/parity.md", "tooling/x.py"], on_main=True) == every
    assert jobs_for(["tests/fixtures/corpus/Labs/README.md"], on_main=True) == every


def git(*args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    git("init")
    (tmp_path / "a.py").write_text("one = 1\n")
    git("add", "a.py")
    git("commit", "-m", "one")
    return tmp_path


def test_a_rename_counts_at_both_paths(repo: Path) -> None:
    git("mv", "a.py", "ă b.py")
    git("commit", "-m", "two")
    assert sorted(changed_files("HEAD^1") or []) == ["a.py", "ă b.py"]


def test_a_deleted_file_counts(repo: Path) -> None:
    git("rm", "a.py")
    git("commit", "-m", "two")
    assert changed_files("HEAD^1") == ["a.py"]


def test_a_commit_git_does_not_have_gives_none(repo: Path) -> None:
    assert changed_files("0" * 40) is None


def run_main(files: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("BASE", "HEAD^1")
    monkeypatch.delenv("GITHUB_REF", raising=False)
    monkeypatch.setattr(ci_jobs, "changed_files", lambda base: files)
    ci_jobs.main()
    pairs = (line.split("=", 1) for line in output.read_text().splitlines())
    return {name: json.loads(value) for name, value in pairs}


def test_the_output_names_the_jobs_and_the_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = run_main(["packages/client/x.py"], tmp_path, monkeypatch)
    assert {"py", "workspace", "quick"} <= set(out["jobs"])
    assert not [name for name in out["jobs"] if name.startswith("py (")]
    assert {"name": "client", "src": "packages/client", "tests": "tests/client"} in out["py"]
    assert "telemetry" not in [entry["name"] for entry in out["py"]]


def test_no_python_job_leaves_an_empty_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = run_main(["apps/ui/x"], tmp_path, monkeypatch)
    assert "py" not in out["jobs"]
    assert out["py"] == []


def test_a_tag_runs_only_what_a_publish_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v1")
    monkeypatch.setenv("BASE", "")
    # Nothing is compared: a changed lockfile would run everything.
    monkeypatch.setattr(ci_jobs, "changed_files", lambda base: ["uv.lock"])
    ci_jobs.main()
    assert output.read_text() == 'jobs=["browsers", "install"]\npy=[]\n'
