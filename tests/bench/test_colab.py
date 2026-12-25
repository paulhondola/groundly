"""The Colab script against a git repository in a folder and a fake `colab` command."""

import contextlib
import hashlib
import importlib.metadata
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import textwrap
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from bench import colab
from bench.retrieval import run as retrieval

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
left = faults.get("fail_times", {{}})
if left.get(command, 0) > 0:
    left[command] -= 1
    (home / "faults.json").write_text(json.dumps(faults))
    sys.exit("[colab] 503 Service Unavailable")
if command in ("exec", "upload", "download") and args[1] not in machines.values():
    sys.exit(f"[colab] Session '{{args[1]}}' not found.")
if command == "sessions" and "unlisted" in faults and machines:
    # The real one forgets a name whose machine the server doesn't list.
    machines = {{endpoint: "?" for endpoint in machines}}
    keep()
    if faults["unlisted"] == "always":
        machines = {{}}
        print("[colab] No active sessions found on server.")
        sys.exit()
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
    if "stays" not in faults:
        del machines[found[0]]
elif command == "upload":
    shutil.copy(args[2], home / "sent" / Path(args[3]).name)
elif command == "exec" and "job.poll" in stdin:
    replies = json.loads((home / "replies.json").read_text())
    reply = replies.pop(0)
    (home / "replies.json").write_text(json.dumps(replies or [reply and {{**reply, "log": ""}}]))
    if reply is None:
        sys.exit("[colab] connection lost")
    print("@@" + json.dumps({{"log": "", "offset": 0, "files": [], "exit": None, **reply}}))
    print("[colab] A new version is available")
elif command == "download":
    shutil.copy(home / "out" / Path(args[2]).name, args[3])
if command == faults.get("lose_name_after"):
    machines = {{endpoint: "?" for endpoint in machines}}
keep()
"""


CUDA = json.dumps(["CUDAExecutionProvider", "CPUExecutionProvider"]) + "\n"
CPU = json.dumps(["CPUExecutionProvider"]) + "\n"
GPU_OCR = '"worker"\n' + CUDA * 3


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
        self.replies({"exit": 1})

    def replies(self, *replies: dict | None) -> None:
        """What the polls get, in order. The last one is repeated without its log."""
        (self.home / "replies.json").write_text(json.dumps(replies))

    def finished(self, run: int, files: dict[str, str]) -> str:
        """A finished run in the machine's out folder, as the job hands it over."""
        name = f"run-{run}.tgz"
        files = {"gpu.txt": "Tesla T4, 580.1\n", "cpu.txt": "Xeon\n", **files}
        files = {"memory.txt": "10\n4361\n300\n", "ocr.txt": GPU_OCR, **files}
        with tarfile.open(self.home / "out" / name, "w:gz") as archive:
            for path, text in files.items():
                member = tarfile.TarInfo(f"./{path}")
                member.size = len(text.encode())
                archive.addfile(member, io.BytesIO(text.encode()))
        return name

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
    monkeypatch.setattr(colab, "POLL_S", 0)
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
    """A repository whose only commit is on its `origin`, and an empty results folder."""
    root = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin.git")], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "code.py").write_text("one\n")
    (root / "uv.lock").write_text('[[package]]\nname = "onnxruntime"\nversion = "9.8.7"\n')
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    _git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(root, "push", "-q", "origin", "main")
    monkeypatch.setattr(colab, "ROOT", root)
    monkeypatch.setattr(colab, "RESULTS_DIR", tmp_path / "results")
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


def test_a_commit_of_a_branch_deleted_on_github_is_refused(repo: Path) -> None:
    _git(repo, "checkout", "-qb", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    _git(repo, "push", "-q", "origin", "side")
    assert colab.commit_to_run(repo) == _git(repo, "rev-parse", "HEAD")
    _git(repo.parent / "origin.git", "branch", "-D", "side")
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


@pytest.mark.parametrize("answer", ["\n", "n\n", "x\n", ""])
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


@pytest.mark.parametrize("folder", ["home/subjects/os", "home", ".", "alias"])
def test_groundlys_own_folder_is_never_sent(
    repo: Path, tmp_path: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    """It holds the test history, which never leaves this computer but in a backup."""
    (tmp_path / "home" / "subjects" / "os").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(tmp_path / "home" / "subjects")
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    _answer(monkeypatch, "y\n")
    with pytest.raises(SystemExit, match="Groundly's own folder"):
        colab.main(["index", str(tmp_path / folder), "--name", "os"])
    assert fake.calls == []


def test_a_test_history_elsewhere_is_never_sent(
    repo: Path, course: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    (course / ".x" / "progress.db").write_text("history")
    _answer(monkeypatch, "y\n")
    with pytest.raises(SystemExit, match=r"progress\.db"):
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


def test_a_stop_that_leaves_the_machine_listed_is_reported(
    fake: FakeColab, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.faults(stays=True)
    with pytest.raises(SystemExit, match="may still be running"), colab.rented("m1"):
        pass
    assert "Machine stopped" not in capsys.readouterr().out


@pytest.mark.parametrize(("unlisted", "named"), [("once", "gpu-t4-m1"), ("always", "m1")])
def test_a_machine_without_a_known_endpoint_is_never_called_stopped(
    fake: FakeColab, capsys: pytest.CaptureFixture[str], unlisted: str, named: str
) -> None:
    fake.faults(unlisted=unlisted)
    with pytest.raises(SystemExit, match="may still be running") as failed, colab.rented("m1"):
        pytest.fail("the body ran on a machine that can't be tracked")
    assert f"colab stop -s {named}" in str(failed.value)
    assert "Machine stopped" not in capsys.readouterr().out
    assert fake.machines != {}


def test_ctrl_c_just_after_the_work_still_stops(
    fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = colab.Machine.stop

    def interrupted(machine: colab.Machine) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        stop(machine)

    monkeypatch.setattr(colab.Machine, "stop", interrupted)
    with colab.rented("m1"):
        pass
    assert fake.machines == {}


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


@pytest.fixture
def bench(
    repo: Path, course: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., None]:
    """Runs `bench` on the small course, with a yes."""
    monkeypatch.setattr(colab, "CORPUS", course)
    monkeypatch.setattr(retrieval, "EXPECTED_APD_DIGEST", retrieval.corpus_digest(course))
    _answer(monkeypatch, "y\n")
    return lambda *args: colab.main(["bench", *args])


@pytest.fixture
def index(
    repo: Path, course: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> Callable[[], None]:
    """Indexes the small course as `algo`, with a yes."""
    _answer(monkeypatch, "y\n")
    return lambda: colab.main(["index", str(course), "--name", "algo"])


@pytest.mark.parametrize("command", ["bench", "index"])
def test_without_a_yes_nothing_is_rented_or_sent(
    request: pytest.FixtureRequest,
    fake: FakeColab,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    run = request.getfixturevalue(command)
    _answer(monkeypatch, "n\n")
    with pytest.raises(SystemExit, match="Nothing was sent"):
        run()
    assert fake.calls == []


def test_the_phase_5a_suite_is_refused(bench: Callable[..., None], fake: FakeColab) -> None:
    """Its acceptance needs a memory reading only macOS has, so the job would always fail."""
    with pytest.raises(SystemExit, match="macOS"):
        bench("--", "--phase-5a")
    assert fake.calls == []


def _result(run: int, **more: object) -> dict[str, str]:
    payload = {"label": f"r{run}", "index_s": 90.5, "p50_ms": 190.0, **more}
    return {f"results/2026-r{run}.json": json.dumps(payload)}


def _results() -> dict[str, dict]:
    return {p.name: json.loads(p.read_text()) for p in colab.RESULTS_DIR.glob("*.json")}


def test_the_lock_names_the_onnxruntime_version() -> None:
    assert colab.onnxruntime_version(REPO) == importlib.metadata.version("onnxruntime")


def test_a_course_is_sent_in_parts(
    bench: Callable[..., None], repo: Path, fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(colab, "PART_BYTES", 10)
    fake.replies({"files": [fake.finished(1, _result(1))], "exit": 0})
    bench("--runs", "1", "--", "--no-rerank")
    sent = sorted(p for p in (fake.home / "sent").iterdir() if p.name.startswith("course.tgz."))
    assert len(sent) > 1
    archive = b"".join(p.read_bytes() for p in sent)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        assert sorted(tar.getnames()) == ["os/.x/b.md", "os/a.pdf"]
    digest = hashlib.sha256(archive).hexdigest()
    assert (fake.home / "sent" / "course.sha256").read_text() == f"{digest}  course.tgz\n"
    assert (fake.home / "sent" / "colab_job.sh").read_text() == colab.JOB.read_text()
    started = next(code for name, _, code in fake.calls if name == "exec" and "Popen" in code)
    commit = _git(repo, "rev-parse", "HEAD")
    assert started == colab.start_code([commit, "9.8.7", "bench", "1", "--no-rerank"])


def test_the_job_is_started_and_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(colab, "CONTENT", str(tmp_path))
    script = 'mkdir out; touch out/run-1.tgz; printf "%s\\n" "$1" "ș"; printf last; exit 3'
    (tmp_path / "colab_job.sh").write_text(script)
    argument = f"a b; $(touch {tmp_path}/x) 'q'"
    machine: dict[str, object] = {}
    exec(colab.start_code([argument]), machine)  # noqa: S102 — the script's own code
    machine["job"].wait(timeout=10)
    log, offset = "", 0
    for _ in range(4):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            exec(colab.poll_code(offset), machine)  # noqa: S102
        state = json.loads(printed.getvalue().removeprefix("@@"))
        log, offset = log + state["log"], state["offset"]
        assert (state["files"], state["exit"]) == (["run-1.tgz"], 3)
    assert log == f"{argument}\nș\nlast"
    assert not (tmp_path / "x").exists()


def test_each_run_is_saved_with_its_machine(
    bench: Callable[..., None], repo: Path, fake: FakeColab, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = (fake.finished(n, _result(n)) for n in (1, 2))
    fake.replies(
        {"log": "## install: 100 s\n"},
        {"files": [first]},
        None,
        {"files": [first, second], "exit": 0},
    )
    bench("--runs", "2")
    machine = {
        "commit": _git(repo, "rev-parse", "HEAD"),
        "gpu": "Tesla T4",
        "driver": "580.1",
        "cpu": "Xeon",
        "gpu_peak_mib": 4361,
        "ocr": "3 of 3 sessions on CUDA",
    }
    assert _results() == {
        f"2026-r{n}.json": {"label": f"r{n}", "index_s": 90.5, "p50_ms": 190.0, "colab": machine}
        for n in (1, 2)
    }
    out = capsys.readouterr().out
    assert out.count("## install: 100 s") == 1
    assert "90.5" in out and "4361" in out
    assert fake.machines == {}


def test_a_failed_second_run_keeps_the_first(bench: Callable[..., None], fake: FakeColab) -> None:
    first = fake.finished(1, _result(1))
    fake.replies({"files": [first], "log": "one\n"}, {"files": [first], "log": "two\n", "exit": 1})
    with pytest.raises(SystemExit) as failed:
        bench("--runs", "2")
    assert list(_results()) == ["2026-r1.json"]
    (log,) = colab.RESULTS_DIR.glob("*-colab-failed.log")
    assert log.read_text() == "one\ntwo\n"
    assert str(log) in str(failed.value)
    assert fake.machines == {}


def test_a_missing_run_is_not_a_success(bench: Callable[..., None], fake: FakeColab) -> None:
    fake.replies({"files": [fake.finished(1, _result(1))], "exit": 0})
    with pytest.raises(SystemExit, match="1 of 2"):
        bench("--runs", "2")


def test_ocr_on_the_cpu_is_refused(bench: Callable[..., None], fake: FakeColab) -> None:
    record = '"worker"\n' + CUDA * 2 + CPU
    fake.replies({"files": [fake.finished(1, {**_result(1), "ocr.txt": record})]})
    with pytest.raises(SystemExit, match="CPU"):
        bench("--runs", "2")
    assert _results() == {}
    assert fake.machines == {}


def test_a_failed_stop_does_not_hide_why_the_run_failed(
    bench: Callable[..., None], fake: FakeColab
) -> None:
    record = '"worker"\n' + CPU
    fake.replies({"files": [fake.finished(1, {**_result(1), "ocr.txt": record})], "log": "a\n"})
    fake.faults(fail=["stop"])
    with pytest.raises(SystemExit, match="ran on the CPU(.|\n)*may still be running"):
        bench("--runs", "1")


def test_a_result_can_not_leave_the_results_folder(
    bench: Callable[..., None], fake: FakeColab, tmp_path: Path
) -> None:
    run = fake.finished(1, {"results/../../escaped.json": "{}"})
    fake.replies({"files": [run], "exit": 0})
    bench("--runs", "1")
    assert list(tmp_path.rglob("escaped.json")) == [colab.RESULTS_DIR / "escaped.json"]


# One Identity node from x to y, both a float tensor of one element.
def _field(number: int, value: bytes | int) -> bytes:
    if isinstance(value, int):
        return bytes([number << 3, value])
    return bytes([number << 3 | 2, len(value)]) + value


def _onnx_model() -> bytes:
    shape = _field(2, _field(1, _field(1, 1)))
    kind = _field(2, _field(1, _field(1, 1) + shape))
    node = _field(1, b"x") + _field(2, b"y") + _field(4, b"Identity")
    graph = _field(1, node) + _field(2, b"g")
    graph += _field(11, _field(1, b"x") + kind) + _field(12, _field(1, b"y") + kind)
    return _field(1, 8) + _field(7, graph) + _field(8, _field(2, 13))


def test_ocr_that_falls_back_during_a_run_is_recorded(tmp_path: Path) -> None:
    """ONNX Runtime moves a session to the CPU when the GPU fails while it runs, and says so
    only in a print. The recorder of the job script has to notice."""
    recorder = colab.JOB.read_text().split("sitecustomize.py <<'PY'\n")[1].split("\nPY\n")[0]
    (tmp_path / "sitecustomize.py").write_text(recorder)
    (tmp_path / "model.onnx").write_bytes(_onnx_model())
    worker = tmp_path / "groundly_rag" / "extraction" / "extract_worker.py"
    worker.parent.mkdir(parents=True)
    for package in (worker.parent, worker.parent.parent):
        (package / "__init__.py").touch()
    worker.write_text(
        textwrap.dedent("""
        import numpy, onnxruntime
        from onnxruntime.capi import _pybind_state

        class Failing:
            def __init__(self, real):
                self.real = real

            def __getattr__(self, name):
                return getattr(self.real, name)

            def run(self, *args):
                raise _pybind_state.EPFail("CUDA failed")

        session = onnxruntime.InferenceSession("model.onnx", providers=["CPUExecutionProvider"])
        session._sess = Failing(session._sess)
        assert session.run(["y"], {"x": numpy.ones(1, numpy.float32)})[0] == 1
        """)
    )
    env = {**os.environ, "PYTHONPATH": str(tmp_path), "OCR_RECORD": str(tmp_path / "ocr.txt")}
    module = "groundly_rag.extraction.extract_worker"
    subprocess.run([sys.executable, "-m", module], cwd=tmp_path, env=env, check=True)
    record = [json.loads(line) for line in (tmp_path / "ocr.txt").read_text().splitlines()]
    assert record == ["worker", ["CPUExecutionProvider"], ["CPUExecutionProvider"]]


def test_ocr_providers() -> None:
    assert colab.ocr_providers(GPU_OCR) == "3 of 3 sessions on CUDA"
    assert colab.ocr_providers('"worker"\n') == "no page needed OCR"
    for record in ("", CUDA):
        with pytest.raises(SystemExit, match="recorded"):
            colab.ocr_providers(record)


def _bundle(fake: FakeColab, content: str) -> list[str]:
    """`content` in two parts, with the digest of the untouched bundle."""
    (fake.home / "out" / "bundle.000").write_text(content[:4])
    (fake.home / "out" / "bundle.001").write_text(content[4:])
    digest = hashlib.sha256(b"a course").hexdigest()
    run = fake.finished(1, {"bundle.sha256": f"{digest}  bundle\n"})
    return ["bundle.000", "bundle.001", run]


def test_the_bundle_is_brought_back(
    index: Callable[[], None], fake: FakeColab, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.replies({"files": _bundle(fake, "a course"), "exit": 0})
    index()
    bundle = colab.RESULTS_DIR / "algo.groundly"
    assert bundle.read_text() == "a course"
    out = capsys.readouterr().out
    assert f"groundly import {bundle}" in out
    assert "3 of 3 sessions on CUDA" in out
    started = next(code for name, _, code in fake.calls if name == "exec" and "Popen" in code)
    assert "'index', 'algo', 'os'" in started


def test_the_bundle_is_checked(index: Callable[[], None], fake: FakeColab) -> None:
    fake.replies({"files": _bundle(fake, "a cxurse"), "exit": 0})
    with pytest.raises(SystemExit, match="SHA-256"):
        index()
    assert not (colab.RESULTS_DIR / "algo.groundly").exists()


def test_a_course_with_a_broken_file_comes_back(index: Callable[[], None], fake: FakeColab) -> None:
    log = "failed   os/a.pdf  — broken\n1 indexed, 0 unchanged, 0 missing, 1 failed\n"
    fake.replies({"files": _bundle(fake, "a course"), "log": log, "exit": 0})
    with pytest.raises(SystemExit, match=r"os/a\.pdf  — broken"):
        index()
    assert (colab.RESULTS_DIR / "algo.groundly").read_text() == "a course"


def test_a_failure_in_the_last_part_of_the_log_counts(
    index: Callable[[], None], fake: FakeColab
) -> None:
    files = _bundle(fake, "a course")
    late = {"files": files, "log": "failed   os/a.pdf  — broken\n", "exit": 0}
    fake.replies({"files": files, "log": "indexed  os/.x/b.md\n", "exit": 0}, late)
    with pytest.raises(SystemExit, match=r"os/a\.pdf  — broken"):
        index()


def test_a_saved_bundle_is_named_even_if_the_stop_fails(
    index: Callable[[], None], fake: FakeColab, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.replies({"files": _bundle(fake, "a course"), "log": "one\n", "exit": 0})
    fake.faults(fail=["stop"])
    with pytest.raises(SystemExit, match="may still be running"):
        index()
    assert f"Saved {colab.RESULTS_DIR / 'algo.groundly'}" in capsys.readouterr().out


def test_an_existing_bundle_is_not_replaced(index: Callable[[], None], fake: FakeColab) -> None:
    colab.RESULTS_DIR.mkdir()
    (colab.RESULTS_DIR / "algo.groundly").write_text("old")
    with pytest.raises(SystemExit, match="exists"):
        index()
    assert (colab.RESULTS_DIR / "algo.groundly").read_text() == "old"
    assert fake.calls == []


@pytest.mark.parametrize(
    ("limit", "reply", "cause"),
    [("QUIET_S", None, "answer"), ("LIMIT_S", {}, "hours")],
)
def test_a_job_without_an_end_is_given_up(
    bench: Callable[..., None],
    fake: FakeColab,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
    reply: dict | None,
    cause: str,
) -> None:
    monkeypatch.setattr(colab, limit, 0)
    fake.replies(reply)
    with pytest.raises(SystemExit, match=cause):
        bench()
    assert fake.machines == {}


def test_one_lost_answer_after_a_long_sleep_does_not_end_the_job(
    bench: Callable[..., None], fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter(range(0, 10**9, colab.QUIET_S + 1))
    monkeypatch.setattr(colab, "LIMIT_S", 10**9)
    monkeypatch.setattr(colab.time, "time", lambda: next(clock))
    fake.replies({}, None, {"files": [fake.finished(1, _result(1))], "exit": 0})
    bench("--runs", "1")
    assert list(_results()) == ["2026-r1.json"]


def test_a_failed_upload_is_tried_again(bench: Callable[..., None], fake: FakeColab) -> None:
    fake.faults(fail_times={"upload": 2})
    fake.replies({"files": [fake.finished(1, _result(1))], "exit": 0})
    bench("--runs", "1")
    assert list(_results()) == ["2026-r1.json"]


def test_a_failed_download_ends_the_run(
    bench: Callable[..., None], fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(colab, "QUIET_S", 0)
    fake.faults(fail=["download"])
    fake.replies({"files": [fake.finished(1, _result(1))], "exit": 0})
    with pytest.raises(SystemExit, match="download failed"):
        bench("--runs", "1")
    assert fake.machines == {}


def test_the_job_script_parses() -> None:
    subprocess.run(["bash", "-n", str(colab.JOB)], check=True)


def test_a_creation_that_can_not_be_checked_says_so(fake: FakeColab) -> None:
    fake.faults(fail=["new"], slow={"new": 0.5})
    cut = threading.Timer(0.3, fake.faults, kwargs={"fail": ["new", "sessions"]})
    with pytest.raises(SystemExit, match="may have been left.*colab sessions"):
        cut.start()
        with colab.rented("m1"):
            pytest.fail("the body ran without a machine")


def test_a_failed_download_is_tried_again(
    index: Callable[[], None], fake: FakeColab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(colab, "QUIET_S", 0)
    fake.faults(fail_times={"download": 2})
    fake.replies({"files": _bundle(fake, "a course"), "exit": 0})
    index()
    assert (colab.RESULTS_DIR / "algo.groundly").read_text() == "a course"


def test_a_run_without_a_memory_reading_is_refused(
    bench: Callable[..., None], fake: FakeColab
) -> None:
    run = fake.finished(1, {**_result(1), "memory.txt": ""})
    fake.replies({"files": [run], "log": "one\n", "exit": 0})
    with pytest.raises(SystemExit, match="memory(.|\n)*colab-failed.log"):
        bench("--runs", "1")


def test_an_unreadable_folder_is_refused(course: Path, tmp_path: Path) -> None:
    (course / ".x").chmod(0)
    try:
        with pytest.raises(SystemExit, match=r"can't read .*\.x"):
            colab.pack(course, tmp_path / "course.tgz")
    finally:
        (course / ".x").chmod(0o755)
