"""The Colab script against a git repository in a folder and a fake `colab` command."""

import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import textwrap
import time
from pathlib import Path

import pytest

from bench import colab

REPO = Path(__file__).resolve().parents[2]
FAKE = """\
#!{python} -IS
import json, shutil, sys, time
from pathlib import Path

home = Path({home!r})
faults = json.loads((home / "faults.json").read_text())
machines = json.loads((home / "machines.json").read_text())
command, args = sys.argv[1], sys.argv[2:]
stdin = sys.stdin.read()
with open(home / "calls.jsonl", "a") as calls:
    calls.write(json.dumps([command, args, stdin]) + "\\n")


def keep():
    (home / "machines.json").write_text(json.dumps(machines))


time.sleep(faults.get("slow", {{}}).get(command, 0))
if command == "new" and "orphan" in faults:
    machines["gpu-t4-orphan"] = "?"
    keep()
if command in faults.get("fail", []):
    sys.exit("[colab] 503 Service Unavailable")
if command == "new":
    machines["gpu-t4-" + args[1]] = args[1]
elif command == "sessions":
    for endpoint, name in machines.items():
        print(f"[{{name}}] {{endpoint}} | Hardware: T4 | Shape: Standard | Variant: GPU")
    if not machines:
        print("[colab] No active sessions found on server.")
elif command == "stop":
    found = [e for e, name in machines.items() if args[1] in (e, name)]
    if not found:
        sys.exit(f"[colab] Session '{{args[1]}}' not found.")
    del machines[found[0]]
elif command == "upload":
    shutil.copy(args[2], home / "sent" / Path(args[3]).name)
elif command == "download":
    shutil.copy(home / "out" / Path(args[2]).name, args[3])
if command == faults.get("lose_name_after"):
    machines = {{endpoint: "?" for endpoint in machines}}
keep()
"""


class FakeColab:
    """The `colab` command as a program on PATH. It keeps its machines and what it was sent in
    a folder, and fails the way the real one does."""

    def __init__(self, home: Path) -> None:
        self.home = home
        for name in ("bin", "sent", "out"):
            (home / name).mkdir(parents=True)
        program = home / "bin" / "colab"
        program.write_text(FAKE.format(python=sys.executable, home=str(home)))
        program.chmod(0o755)
        (home / "machines.json").write_text("{}")
        self.faults()

    def faults(self, **faults: object) -> None:
        (self.home / "faults.json").write_text(json.dumps(faults))

    @property
    def calls(self) -> list[tuple[str, list[str], str]]:
        log = self.home / "calls.jsonl"
        return [tuple(json.loads(line)) for line in log.open()] if log.exists() else []

    @property
    def machines(self) -> dict[str, str]:
        return json.loads((self.home / "machines.json").read_text())


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeColab:
    fake = FakeColab(tmp_path / "fake")
    monkeypatch.setenv("PATH", f"{fake.home / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(colab, "RETRY_S", 0)
    return fake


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


def test_without_a_yes_nothing_is_rented_or_sent(
    repo: Path, course: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    _answer(monkeypatch, "n\n")
    with pytest.raises(SystemExit, match="Nothing was sent"):
        colab.main(["index", str(course), "--name", "os"])
    assert fake.calls == []


def test_the_stop_command_is_printed_once_the_machine_exists(
    fake: FakeColab, capsys: pytest.CaptureFixture[str]
) -> None:
    with colab.rented("m1"):
        assert "colab stop -s m1" in capsys.readouterr().out
        assert fake.machines == {"gpu-t4-m1": "m1"}
    assert ("new", ["-s", "m1", "--gpu", "T4"], "") in fake.calls


@pytest.mark.parametrize("end", [None, OSError("lost"), KeyboardInterrupt()])
def test_the_machine_is_stopped(fake: FakeColab, end: BaseException | None) -> None:
    def body() -> None:
        with colab.rented("m1"):
            if end is not None:
                raise end

    if end is None:
        body()
    else:
        with pytest.raises(type(end)):
            body()
    assert fake.machines == {}


def test_files_go_both_ways_and_a_failed_download_still_stops_it(
    fake: FakeColab, tmp_path: Path
) -> None:
    (tmp_path / "local").write_text("up")
    (fake.home / "out" / "made").write_text("down")
    with pytest.raises(colab.ColabError, match="503"), colab.rented("m1") as machine:
        machine.send(tmp_path / "local", "/content/remote")
        machine.fetch("/content/out/made", tmp_path / "made")
        fake.faults(fail=["download"])
        machine.fetch("/content/out/made", tmp_path / "again")
    assert (fake.home / "sent" / "remote").read_text() == "up"
    assert (tmp_path / "made").read_text() == "down"
    assert fake.machines == {}


def test_a_lost_name_is_stopped_by_endpoint(fake: FakeColab) -> None:
    fake.faults(lose_name_after="exec")
    with colab.rented("m1") as machine:
        machine.run("print(1)")
        assert fake.machines == {"gpu-t4-m1": "?"}
    assert fake.machines == {}
    assert [args for name, args, _ in fake.calls if name == "stop"][-1] == ["-s", "gpu-t4-m1"]


def _rent_in_a_terminal(fake: FakeColab, wait_for: str, stop_signal: int) -> tuple[int, str]:
    """Rents in a process group of its own and signals the whole group, as a terminal does."""
    code = """
        import time
        from bench import colab
        with colab.rented("m1") as machine:
            print("BODY", flush=True)
            machine.run("1")
            time.sleep(60)
    """
    child = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=REPO,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while wait_for not in [name for name, _, _ in fake.calls]:
            assert time.monotonic() < deadline and child.poll() is None
            time.sleep(0.05)
        os.killpg(child.pid, stop_signal)
        time.sleep(0.05)
        os.killpg(child.pid, stop_signal)
        out, _ = child.communicate(timeout=30)
    finally:
        child.kill()
    return child.returncode, out


def test_ctrl_c_during_creation_waits_and_then_stops(fake: FakeColab) -> None:
    fake.faults(slow={"new": 1})
    code, out = _rent_in_a_terminal(fake, "new", signal.SIGINT)
    assert code != 0
    assert "BODY" not in out
    assert "stop" in [name for name, _, _ in fake.calls]
    assert fake.machines == {}


@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGHUP, signal.SIGTERM])
def test_a_closed_terminal_stops_it(fake: FakeColab, stop_signal: int) -> None:
    fake.faults(slow={"stop": 0.5})
    code, out = _rent_in_a_terminal(fake, "exec", stop_signal)
    assert code != 0
    assert "BODY" in out
    assert fake.machines == {}


def test_a_machine_that_will_not_stop_is_reported(fake: FakeColab) -> None:
    fake.faults(fail=["stop"])
    with pytest.raises(SystemExit) as failed, colab.rented("m1"):
        pass
    for part in ("may still be running", "gpu-t4-m1", "colab stop -s"):
        assert part in str(failed.value)


def test_an_expired_sign_in_is_not_taken_for_stopped(fake: FakeColab) -> None:
    with pytest.raises(SystemExit, match="may still be running"), colab.rented("m1"):
        fake.faults(fail=["stop"])
        (fake.home / "machines.json").write_text("{}")


def test_no_free_gpu_is_reported(fake: FakeColab, capsys: pytest.CaptureFixture[str]) -> None:
    fake.faults(fail=["new"])
    refused = pytest.raises(SystemExit, match="503 Service Unavailable")
    with refused as failed, colab.rented("m1"):
        pytest.fail("the body ran without a machine")
    assert "running" not in capsys.readouterr().out + str(failed.value)


def test_a_failed_creation_names_the_machine_it_may_have_left(fake: FakeColab) -> None:
    fake.faults(fail=["new"], orphan=True)
    with pytest.raises(SystemExit, match="colab stop -s gpu-t4-orphan"), colab.rented("m1"):
        pytest.fail("the body ran without a machine")
    assert "stop" not in [name for name, _, _ in fake.calls]
