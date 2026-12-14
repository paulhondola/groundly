import os
import shutil
import signal
import socket
import subprocess
import sys
import time

import pytest


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def core_home(tmp_path_factory, docling_models):
    """A real Core process (stub embedder) on a free port, with its own GROUNDLY_HOME."""
    home = tmp_path_factory.mktemp("home")
    shutil.copytree(docling_models, home / "models" / "docling" / docling_models.name)
    port = free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
    try:
        for _ in range(300):
            if (home / "start.json").exists():
                break
            time.sleep(0.2)
        yield home
    finally:
        core.send_signal(signal.SIGTERM)
        core.wait(20)


@pytest.fixture
def core_url(core_home, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(core_home))
    from groundly_contracts.runtime import read_start

    info = read_start()
    assert info is not None
    return info.url
