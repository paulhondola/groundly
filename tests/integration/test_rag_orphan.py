import os
import signal
import subprocess
import sys
import time

import pytest

# A stand-in for Core: spawns a private service as Core does, reads its port, prints its pid, waits.
PARENT = """
import os, subprocess, sys
env = {
    **os.environ,
    "GROUNDLY_RAG_TOKEN": "t",
    "GROUNDLY_BRIDGE_TOKEN": "t",
    "GROUNDLY_SANDBOX_TOKEN": "t",
    "GROUNDLY_RAG_EMBEDDER": "hash",
}
p = subprocess.Popen(
    [sys.executable, "-m", sys.argv[1]],
    env=env,
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    start_new_session=True,
)
port = int(p.stdout.readline())
assert 1 <= port <= 65535
print(p.pid, flush=True)
p.wait()
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("module", ["groundly_rag", "groundly_bridge", "groundly_sandbox"])
def test_a_service_exits_when_core_dies_uncleanly(tmp_path, module):
    env = {**os.environ, "GROUNDLY_HOME": str(tmp_path)}
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT, module], env=env, stdout=subprocess.PIPE, text=True
    )
    child = int(parent.stdout.readline())
    try:
        time.sleep(3)
        assert _alive(child)
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        deadline = time.monotonic() + 10
        while _alive(child) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _alive(child)
    finally:
        if _alive(child):
            os.kill(child, signal.SIGKILL)


# The service's own `main`, with an app builder that reports what it was given and stops.
BUILDER = """
import os
from {module} import __main__ as entry

def create_app(*, token, **_kwargs):
    print(token, os.environ.get("{variable}"), flush=True)
    raise SystemExit(0)

entry.create_app = create_app
entry.main()
"""


@pytest.mark.parametrize(
    ("module", "variable"),
    [
        ("groundly_bridge", "GROUNDLY_BRIDGE_TOKEN"),
        ("groundly_sandbox", "GROUNDLY_SANDBOX_TOKEN"),
    ],
)
def test_a_service_takes_its_token_first_and_reports_its_port_before_its_app_is_built(
    tmp_path, module, variable
):
    def run(env):
        pipe = subprocess.PIPE
        code = BUILDER.format(module=module, variable=variable)
        # Not `communicate`, which would close stdin first and so stop the service.
        with subprocess.Popen(
            [sys.executable, "-c", code], env=env, stdin=pipe, stdout=pipe, stderr=pipe, text=True
        ) as process:
            try:
                code = process.wait(timeout=30)
                return code, process.stdout.read(), process.stderr.read()
            finally:
                process.kill()

    env = {**os.environ, "GROUNDLY_HOME": str(tmp_path)}
    env.pop(variable, None)
    code, out, err = run({**env, variable: "t"})
    assert code == 0, err
    assert out.endswith("\n") and out[:-1].isdigit(), out
    assert "t None" in err
    code, out, err = run(env)
    assert code != 0
    assert out == ""
