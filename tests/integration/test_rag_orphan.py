import os
import signal
import subprocess
import sys
import time

# A stand-in for Core: spawns the RAG service as Core does, prints its pid, then waits.
PARENT = """
import os, subprocess, sys
env = {**os.environ, "GROUNDLY_RAG_PORT": sys.argv[1], "GROUNDLY_RAG_TOKEN": "t",
       "GROUNDLY_RAG_EMBEDDER": "hash"}
p = subprocess.Popen([sys.executable, "-m", "groundly_rag"], env=env,
                     stdin=subprocess.DEVNULL, start_new_session=True)
print(p.pid, flush=True)
p.wait()
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_the_rag_service_exits_when_core_dies_uncleanly(tmp_path):
    env = {**os.environ, "GROUNDLY_HOME": str(tmp_path)}
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT, "8793"], env=env, stdout=subprocess.PIPE, text=True
    )
    rag = int(parent.stdout.readline())
    try:
        time.sleep(3)
        assert _alive(rag)
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        deadline = time.monotonic() + 10
        while _alive(rag) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _alive(rag)
    finally:
        if _alive(rag):
            os.kill(rag, signal.SIGKILL)
