import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import PackageNotFoundError, version

import pytest
from groundly_contracts import runtime


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    return tmp_path


def _status_server(version: str):
    class Status(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"version": version}).encode()
            self.send_response(200 if self.path == "/api/status" else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Status)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def answering():
    server = _status_server(runtime.VERSION)
    yield server.server_address[1]
    server.shutdown()


def test_written_file_is_read_back_for_this_live_process(answering):
    runtime.write_start(answering)
    info = runtime.read_start()
    assert info == runtime.StartInfo(os.getpid(), answering, runtime.VERSION)
    assert info.url == f"http://127.0.0.1:{answering}"
    assert oct(runtime.start_path().stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(
    "mutate",
    ["dead_pid", "group_writable", "symlink", "other_version", "oversize", "reused_pid"],
)
def test_untrusted_or_stale_file_reads_as_not_running(home, answering, mutate):
    runtime.write_start(answering)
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
    elif mutate == "reused_pid":  # a live pid of this account, but no Groundly at the port
        data["port"] = _free_port()
        p.write_text(json.dumps(data))
    assert runtime.read_start() is None


def _free_port() -> int:
    server = _status_server("x")
    port = server.server_address[1]
    server.shutdown()
    server.server_close()
    return port


def test_a_server_of_another_version_reads_as_not_running():
    server = _status_server("0.0.1")
    try:
        runtime.write_start(server.server_address[1])
        assert runtime.read_start() is None
    finally:
        server.shutdown()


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


def _core(port: int, pid: int = os.getpid()) -> runtime.StartInfo:
    return runtime.StartInfo(pid, port, runtime.VERSION)


def test_a_core_has_stopped_once_its_port_is_free(answering):
    assert not runtime.stopped(_core(answering))
    # A live pid and a free port: what a dead Core that nobody has collected looks like.
    assert runtime.stopped(_core(_free_port()))


def test_a_core_that_takes_no_connection_has_not_stopped():
    with socket.socket() as full:
        full.bind(("127.0.0.1", 0))
        full.listen(1)
        port = full.getsockname()[1]
        waiting = [socket.socket() for _ in range(16)]
        try:
            for client in waiting:
                client.setblocking(False)
                client.connect_ex(("127.0.0.1", port))
            # The clients connect in the background, so one connection can beat them to the queue.
            for _ in range(20):
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=1).close()
                except TimeoutError:
                    break
                except ConnectionResetError:
                    pass
            else:
                pytest.fail("the queue never filled")
            assert not runtime.stopped(_core(port))
        finally:
            for client in waiting:
                client.close()


def test_a_later_cores_file_is_left_alone(answering):
    runtime.write_start(answering)
    before = runtime.start_path().read_bytes()
    assert runtime.stopped(_core(answering, pid=1))
    assert runtime.start_path().read_bytes() == before


def test_on_windows_a_core_has_stopped_once_it_no_longer_answers(monkeypatch):
    """The signal ends Core outright there, so its file is left for the one who stops it."""
    monkeypatch.setattr(runtime, "_WINDOWS", True)
    server = _status_server(runtime.VERSION)
    port = server.server_address[1]
    runtime.write_start(port)
    assert not runtime.stopped(_core(port))
    server.shutdown()
    server.server_close()
    assert runtime.stopped(_core(port))
    assert not runtime.start_path().exists()


def test_the_version_is_that_of_the_contracts_package():
    assert runtime.VERSION == version("groundly-contracts")


def _installed(monkeypatch, **packages: str) -> None:
    def lookup(name: str) -> str:
        if name in packages:
            return packages[name]
        raise PackageNotFoundError(name)

    monkeypatch.setattr(runtime, "version", lookup)


def test_in_the_one_wheel_groundly_gives_the_version(monkeypatch):
    _installed(monkeypatch, groundly="9.9")
    assert runtime._version() == "9.9"


def test_without_either_package_the_lookup_fails(monkeypatch):
    """A made-up version would let a client trust the wrong server."""
    _installed(monkeypatch)
    with pytest.raises(PackageNotFoundError):
        runtime._version()
