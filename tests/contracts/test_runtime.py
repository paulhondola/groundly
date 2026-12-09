import json
import os

import pytest
from groundly_contracts import runtime


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    return tmp_path


def test_written_file_is_read_back_for_this_live_process():
    runtime.write_start(8765)
    info = runtime.read_start()
    assert info == runtime.StartInfo(os.getpid(), 8765, runtime.VERSION)
    assert info.url == "http://127.0.0.1:8765"
    assert oct(runtime.start_path().stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(
    "mutate", ["dead_pid", "group_writable", "symlink", "other_version", "oversize"]
)
def test_untrusted_or_stale_file_reads_as_not_running(home, mutate):
    runtime.write_start(8765)
    p = runtime.start_path()
    data = json.loads(p.read_text())
    if mutate == "dead_pid":
        data["pid"] = 2**31 - 2
        p.write_text(json.dumps(data))
    elif mutate == "group_writable":
        p.chmod(0o620)
    elif mutate == "symlink":
        real = home / "real.json"
        p.rename(real)
        p.symlink_to(real)
    elif mutate == "other_version":
        data["version"] = "0.0.1"
        p.write_text(json.dumps(data))
    elif mutate == "oversize":
        p.write_text(json.dumps(data) + " " * 5000)
    assert runtime.read_start() is None


def test_remove_leaves_a_file_another_process_wrote():
    runtime.write_start(8765)
    p = runtime.start_path()
    data = json.loads(p.read_text())
    data["pid"] = 1
    p.write_text(json.dumps(data))
    runtime.remove_start()
    assert p.exists()


def test_not_running_message_is_exact():
    assert runtime.NOT_RUNNING == "Groundly isn't running — run `groundly start`"
