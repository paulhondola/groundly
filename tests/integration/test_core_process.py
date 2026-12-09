import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest
from groundly_contracts import runtime

pytestmark = pytest.mark.slow


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_core_spawns_rag_writes_start_json_and_cleans_up(tmp_path, monkeypatch):
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(tmp_path),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
    try:
        for _ in range(300):
            if runtime.read_start():
                break
            time.sleep(0.2)
        info = runtime.read_start()
        assert info and info.port == port
        assert httpx.get(f"{info.url}/api/status").json()["rag"] == "ready"
        second = subprocess.run(
            [sys.executable, "-m", "groundly_server"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert second.returncode == 1 and "already running" in second.stderr
    finally:
        core.send_signal(signal.SIGTERM)
        core.wait(20)
    assert runtime.read_start() is None and not runtime.start_path().exists()


def test_a_taken_port_is_named_and_leaves_no_start_json(tmp_path, monkeypatch):
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        env = {
            **os.environ,
            "GROUNDLY_HOME": str(tmp_path),
            "GROUNDLY_PORT": str(port),
            "GROUNDLY_RAG_EMBEDDER": "hash",
        }
        r = subprocess.run(
            [sys.executable, "-m", "groundly_server"],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    assert r.returncode == 1 and f"port {port} is in use" in r.stderr
    assert not runtime.start_path().exists()
