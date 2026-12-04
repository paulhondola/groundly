"""Agent detection reads PATH from the student's login shell, once per process."""

import os
import time

import pytest

from groundly.web import shell_path


@pytest.fixture(autouse=True)
def _no_login_shell(monkeypatch):
    """Overrides the conftest stub: these tests run the real shell read, against a fake shell."""
    shell_path._cache = None
    yield
    shell_path._cache = None


def fake_shell(tmp_path, body, monkeypatch):
    script = tmp_path / "fakeshell"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    monkeypatch.setenv("SHELL", str(script))
    return script


RUN_C = 'PATH="{path}"\nexport PATH\neval "$2"\n'


def test_login_shell_path_reads_path_between_markers(tmp_path, monkeypatch):
    fake_shell(
        tmp_path, "echo 'welcome banner'\n" + RUN_C.format(path="/opt/x/bin:/usr/bin"), monkeypatch
    )
    assert shell_path.login_shell_path() == "/opt/x/bin:/usr/bin"


def test_login_shell_path_is_empty_when_shell_fails_or_is_missing(tmp_path, monkeypatch):
    fake_shell(tmp_path, "exit 1\n", monkeypatch)
    assert shell_path.login_shell_path() == ""
    monkeypatch.delenv("SHELL")
    assert shell_path.login_shell_path() == ""
    monkeypatch.setenv("SHELL", str(tmp_path / "nope"))
    assert shell_path.login_shell_path() == ""


def test_login_shell_path_times_out(tmp_path, monkeypatch):
    fake_shell(tmp_path, "sleep 5\n", monkeypatch)
    start = time.monotonic()
    assert shell_path.login_shell_path(timeout=0.2) == ""
    assert time.monotonic() - start < 2


def test_agent_path_puts_process_entries_first_and_dedups(tmp_path, monkeypatch):
    fake_shell(tmp_path, RUN_C.format(path="/b:/c"), monkeypatch)
    monkeypatch.setenv("PATH", "/a:/b")
    assert shell_path.agent_path() == "/a:/b:/c"


def test_which_finds_an_agent_only_on_the_shell_path(tmp_path, monkeypatch):
    bin_dir = tmp_path / "shellbin"
    bin_dir.mkdir()
    codex = bin_dir / "codex"
    codex.write_text("#!/bin/sh\n")
    codex.chmod(0o755)
    fake_shell(tmp_path, RUN_C.format(path=bin_dir), monkeypatch)
    monkeypatch.setenv("PATH", "/usr/bin" + os.pathsep + "/bin")
    assert shell_path.which("codex") == str(codex)


def test_shell_is_read_once_unless_refreshed(tmp_path, monkeypatch):
    counter = tmp_path / "count"
    fake_shell(tmp_path, f'echo x >> "{counter}"\n' + RUN_C.format(path="/c"), monkeypatch)
    shell_path.agent_path()
    shell_path.agent_path()
    assert len(counter.read_text().splitlines()) == 1
    shell_path.agent_path(refresh=True)
    assert len(counter.read_text().splitlines()) == 2


def _gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_background_job_holding_stdout_neither_delays_nor_loses_the_path(tmp_path, monkeypatch):
    pid_file = tmp_path / "job.pid"
    fake_shell(
        tmp_path,
        RUN_C.format(path="/opt/x/bin") + f'/bin/sleep 30 &\necho $! > "{pid_file}"\n',
        monkeypatch,
    )
    start = time.monotonic()
    assert shell_path.login_shell_path(timeout=2.0) == "/opt/x/bin"
    assert time.monotonic() - start < 1.5
    assert _gone(int(pid_file.read_text()))  # the shell's session is ended with it


def test_a_shell_that_times_out_takes_its_jobs_with_it(tmp_path, monkeypatch):
    pid_file = tmp_path / "job.pid"
    fake_shell(tmp_path, f'sleep 30 &\necho $! > "{pid_file}"\nwait\n', monkeypatch)
    assert shell_path.login_shell_path(timeout=0.5) == ""
    assert _gone(int(pid_file.read_text()))


def test_relative_login_shell_entries_are_dropped(tmp_path, monkeypatch):
    fake_shell(tmp_path, RUN_C.format(path=".:bin:/c:./tools"), monkeypatch)
    monkeypatch.setenv("PATH", "/a")
    assert shell_path.agent_path() == "/a:/c"
