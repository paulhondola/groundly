"""The Colab script against a git repository in a folder and a fake `colab` command."""

import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from bench import colab


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose only commit is on its `origin`."""
    root = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "code.py").write_text("one\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    _git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(root, "push", "-q", "origin", "main")
    monkeypatch.setattr(colab, "ROOT", root)
    return root


@pytest.fixture
def course(tmp_path: Path) -> Path:
    folder = tmp_path / "os"
    (folder / ".x").mkdir(parents=True)
    (folder / "a.pdf").write_bytes(b"12345")
    (folder / ".x" / "b.md").write_bytes(b"123")
    return folder


def _answer(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_the_commit_is_head(repo: Path) -> None:
    (repo / "untracked.txt").write_text("x")
    assert colab.commit_to_run(repo) == _git(repo, "rev-parse", "HEAD")


def test_uncommitted_changes_are_refused(repo: Path) -> None:
    (repo / "code.py").write_text("two\n")
    with pytest.raises(SystemExit, match="uncommitted changes"):
        colab.commit_to_run(repo)


def test_a_commit_github_does_not_have_is_refused(repo: Path) -> None:
    _git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    with pytest.raises(SystemExit, match="isn't on GitHub"):
        colab.commit_to_run(repo)


def test_the_archive_holds_every_file_under_the_folders_own_name(
    course: Path, tmp_path: Path
) -> None:
    packed = colab.pack(course, tmp_path / "course.tgz")
    with tarfile.open(tmp_path / "course.tgz") as archive:
        members = archive.getmembers()
    assert sorted(m.name for m in members) == ["os/.x/b.md", "os/a.pdf"]
    assert {(m.uid, m.gid, m.uname, m.gname) for m in members} == {(0, 0, "", "")}
    assert packed == colab.Packed(files=2, size=8, links=0)


def test_links_are_counted_and_not_sent(course: Path, tmp_path: Path) -> None:
    (tmp_path / "secret").write_text("s")
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "p").write_text("p")
    (course / "link").symlink_to(tmp_path / "secret")
    (course / "folder-link").symlink_to(tmp_path / "private")
    packed = colab.pack(course, tmp_path / "course.tgz")
    with tarfile.open(tmp_path / "course.tgz") as archive:
        assert sorted(archive.getnames()) == ["os/.x/b.md", "os/a.pdf"]
    assert packed == colab.Packed(files=2, size=8, links=2)


@pytest.mark.parametrize("answer", ["y\n", "yes\n"])
def test_a_yes_sends(monkeypatch: pytest.MonkeyPatch, course: Path, answer: str) -> None:
    _answer(monkeypatch, answer)
    colab.ask(course, colab.Packed(2, 8, 0))


@pytest.mark.parametrize("answer", ["\n", "n\n", ""])
def test_only_a_yes_sends(monkeypatch: pytest.MonkeyPatch, course: Path, answer: str) -> None:
    _answer(monkeypatch, answer)
    with pytest.raises(SystemExit, match="Nothing was sent"):
        colab.ask(course, colab.Packed(2, 8, 0))


def test_the_question_names_the_folder(
    monkeypatch: pytest.MonkeyPatch, course: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(monkeypatch, "y\n")
    colab.ask(course, colab.Packed(2, 18_000_000, 3))
    asked = capsys.readouterr().out
    for part in (str(course), "2 files", "18.0 MB", "Google", "Every file", "3 links"):
        assert part in asked


def test_a_changed_apd_folder_is_refused(
    repo: Path, course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(colab, "CORPUS", course)
    with pytest.raises(SystemExit, match="digest mismatch"):
        colab.main(["bench"])


@pytest.mark.parametrize(
    ("args", "cause"),
    [
        (["--name", "../x"], "--name"),
        (["--name", "os", "--", "--no-rerank"], "after --"),
    ],
)
def test_bad_index_arguments_are_refused(
    repo: Path, course: Path, args: list[str], cause: str
) -> None:
    with pytest.raises(SystemExit, match=cause):
        colab.main(["index", str(course), *args])


def test_a_missing_folder_is_refused(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no folder at"):
        colab.main(["index", str(tmp_path / "none"), "--name", "os"])
