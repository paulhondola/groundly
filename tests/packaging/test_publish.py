"""A version tag publishes only the tested wheel, from a commit of `main`."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
CI = ROOT / ".github/workflows/ci.yml"
PUBLISH = ROOT / ".github/workflows/publish.yml"


def git(*args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    done = subprocess.run(["git", *identity, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A checkout of version 2.0.0rc1 with two commits on `origin/main`."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    git("init", "-b", "main")
    git("init", "--bare", str(tmp_path / "origin.git"))
    git("remote", "add", "origin", str(tmp_path / "origin.git"))
    (work / "pyproject.toml").write_text('[project]\nname = "g"\nversion = "2.0.0rc1"\n')
    git("add", "pyproject.toml")
    git("commit", "-m", "one")
    git("commit", "--allow-empty", "-m", "two")
    git("push", "origin", "main")
    return work


def check(tag: str, monkeypatch: pytest.MonkeyPatch) -> subprocess.CompletedProcess[str]:
    monkeypatch.setenv("GITHUB_REF_NAME", tag)
    script = [sys.executable, str(ROOT / "tooling/check_release.py")]
    return subprocess.run(script, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("commit", ["HEAD", "HEAD^1"])
def test_the_versions_tag_on_main_passes(
    repo: Path, monkeypatch: pytest.MonkeyPatch, commit: str
) -> None:
    git("checkout", "--detach", commit)
    done = check("v2.0.0rc1", monkeypatch)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("tag", ["v2.0.0", "v2.0.0rc2", "2.0.0rc1", "v2.0.0rc1-x"])
def test_another_tag_is_refused(repo: Path, monkeypatch: pytest.MonkeyPatch, tag: str) -> None:
    done = check(tag, monkeypatch)
    assert done.returncode == 1
    assert f"the tag is {tag}, but this commit's version is 2.0.0rc1" in done.stderr


def test_a_commit_that_is_not_on_main_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("checkout", "-b", "other")
    git("commit", "--allow-empty", "-m", "three")
    done = check("v2.0.0rc1", monkeypatch)
    assert done.returncode == 1
    assert f"commit {git('rev-parse', 'HEAD')} is not on main" in done.stderr


def test_a_tag_named_origin_main_does_not_stand_in_for_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("checkout", "-b", "other")
    git("commit", "--allow-empty", "-m", "three")
    git("tag", "origin/main")
    done = check("v2.0.0rc1", monkeypatch)
    assert done.returncode == 1
    assert "is not on main" in done.stderr


def test_a_missing_main_is_refused(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("update-ref", "-d", "refs/remotes/origin/main")
    done = check("v2.0.0rc1", monkeypatch)
    assert done.returncode == 1
    assert "is not on main" in done.stderr


def workflow(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def test_nothing_runs_before_the_check() -> None:
    publish = workflow(PUBLISH)
    jobs = publish["jobs"]
    # YAML 1.1 reads the key `on` as True.
    assert publish[True] == {"push": {"tags": ["v*"]}}
    assert "workflow_call" in workflow(CI)[True]
    assert set(jobs) == {"check", "ci", "upload"}
    assert jobs["check"]["steps"][-1]["run"] == "python3 tooling/check_release.py"
    assert jobs["ci"]["needs"] == "check"
    assert jobs["ci"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["upload"]["needs"] == ["check", "ci"]
    assert [name for name, job in jobs.items() if "if" in job] == ["upload"]
    assert jobs["upload"]["if"] == (
        "${{ !cancelled() && needs.check.result == 'success' && needs.ci.result == 'success' }}"
    )


def test_only_the_upload_may_identify_itself() -> None:
    publish = workflow(PUBLISH)
    jobs = publish["jobs"]
    assert publish["permissions"] == {"contents": "read"}
    assert {n: j["permissions"] for n, j in jobs.items() if "permissions" in j} == {
        "upload": {"id-token": "write"}
    }
    assert {n: j["environment"] for n, j in jobs.items() if "environment" in j} == {
        "upload": "pypi"
    }
    assert "id-token" not in CI.read_text()


def test_the_uploaded_file_is_the_tested_one() -> None:
    steps = workflow(PUBLISH)["jobs"]["upload"]["steps"]
    assert not [s for s in steps if "checkout" in s.get("uses", "")]
    assert not [s for s in steps if "uv build" in s.get("run", "")]
    # This job can publish, so no action of it may move under a tag.
    assert all(re.search(r"@[0-9a-f]{40}$", s["uses"]) for s in steps if "uses" in s)
    assert steps[-1]["run"] == "uv publish --trusted-publishing always dist/*.whl"

    jobs = workflow(CI)["jobs"]
    uploads = {
        name: index
        for name, job in jobs.items()
        for index, step in enumerate(job.get("steps", []))
        if "upload-artifact" in step.get("uses", "")
    }
    assert list(uploads) == ["install"]
    install = jobs["install"]["steps"]
    clean = [i for i, s in enumerate(install) if "python -I clean_install.py" in s.get("run", "")]
    assert len(clean) == 2 and max(clean) < uploads["install"]
    downloads = [s["with"] for s in steps if "download-artifact" in s.get("uses", "")]
    name = install[uploads["install"]]["with"]["name"]
    assert downloads == [{"name": name, "path": "dist"}]
