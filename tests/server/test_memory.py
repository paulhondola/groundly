"""Tests for OS process memory measurement (physical footprint on macOS, RSS elsewhere)."""

import subprocess
import sys

from groundly_server.infra.memory import children_mb, memory_mb


def _spawn_holding(mb: int) -> subprocess.Popen[bytes]:
    script = (
        "import sys; "
        f"buf = bytearray({mb} * 1024 * 1024); "
        "buf[::4096] = b'\\x01' * (len(buf) // 4096); "
        "sys.stdout.write('ready\\n'); sys.stdout.flush(); "
        "sys.stdin.read()"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline() == b"ready\n"
    return proc


def test_memory_sees_what_a_process_holds() -> None:
    child = _spawn_holding(200)
    try:
        measured = memory_mb(child.pid)
        assert measured is not None
        assert 200 <= measured <= 400
        assert children_mb(child.pid) is None
    finally:
        if child.stdin is not None:
            child.stdin.close()
        child.wait(timeout=10)

    assert memory_mb(child.pid) is None
    assert children_mb(child.pid) is None


def test_children_mb_sums_descendants() -> None:
    script = (
        "import subprocess, sys; "
        "c = subprocess.Popen([sys.executable, '-c', "
        '"import sys; b = bytearray(120 * 1024 * 1024); '
        "b[::4096] = b'\\\\x01' * (len(b) // 4096); "
        "sys.stdout.write('go\\\\n'); sys.stdout.flush(); sys.stdin.read()\"], "
        "stdin=subprocess.PIPE, stdout=subprocess.PIPE); "
        "c.stdout.readline(); "
        "sys.stdout.write('ready\\n'); sys.stdout.flush(); "
        "sys.stdin.read(); "
        "c.stdin.close(); c.wait()"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert parent.stdout is not None
        assert parent.stdout.readline() == b"ready\n"
        descendants = children_mb(parent.pid)
        assert descendants is not None
        assert 120 <= descendants <= 300
    finally:
        if parent.stdin is not None:
            parent.stdin.close()
        parent.wait(timeout=10)
