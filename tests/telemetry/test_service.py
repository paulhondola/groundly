import contextlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading

import httpx
import psutil
from groundly_telemetry.service import BearerToken, write_port


async def _ok(scope, receive, send) -> None:
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def test_a_request_without_the_token_is_refused_by_name():
    transport = httpx.ASGITransport(BearerToken(_ok, "t", "Sandbox"))
    async with httpx.AsyncClient(transport=transport, base_url="http://s") as client:
        for headers in ({}, {"Authorization": "Bearer other"}):
            r = await client.get("/anything", headers=headers)
            assert r.status_code == 401
            assert json.loads(r.content) == {"detail": "missing or wrong Sandbox token"}
        assert (await client.get("/", headers={"Authorization": "Bearer t"})).status_code == 204


def test_the_port_is_written_once_and_the_descriptor_closed():
    read, write = os.pipe()
    write_port(write, 4321)
    with os.fdopen(read, "rb") as out:
        assert out.read() == b"4321\n"  # EOF: the writing end is closed


def test_a_service_that_stops_with_its_stdin_open_exits_cleanly():
    code = (
        "import sys, time\n"
        "from groundly_telemetry.service import exit_at_eof\n"
        "exit_at_eof(sys.stdin.buffer)\n"
        "time.sleep(0.3)\n"  # the watcher is now waiting on stdin
        "raise SystemExit(0)\n"
    )
    pipe = subprocess.PIPE
    # Not `communicate`, which would close stdin first.
    with subprocess.Popen([sys.executable, "-c", code], stdin=pipe, stderr=pipe) as process:
        try:
            assert process.wait(timeout=30) == 0, process.stderr.read().decode()
            assert b"Fatal Python error" not in process.stderr.read()
        finally:
            process.kill()


# A service's body under `private_port`, which says when tracing ends whether its socket is open.
PRIVATE = """
import sys, time
from pathlib import Path
from groundly_telemetry import service, shutdown_tracing as real, traced

def shutdown_tracing():
    real()
    print("socket closed" if sock.fileno() == -1 else "socket open", flush=True)

service.shutdown_tracing = shutdown_tracing
with service.private_port("probe", Path(sys.argv[1])) as sock:
    print("stray")
    with traced("op"):
        pass
    print("recorded", flush=True)
    time.sleep(60)
"""


def test_a_private_port_is_reported_first_and_closed_last(tmp_path):
    database = tmp_path / "traces.db"
    pipe = subprocess.PIPE
    command = [sys.executable, "-c", PRIVATE, str(database)]
    # Not `communicate`, which would close stdin first and so stop the service.
    with subprocess.Popen(command, stdin=pipe, stdout=pipe, stderr=pipe, text=True) as process:
        timer = threading.Timer(15, process.kill)
        try:
            timer.start()
            port = process.stdout.readline()
            assert port, process.stderr.read()
            with socket.create_connection(("127.0.0.1", int(port)), timeout=5):
                pass
            # A wildcard listener accepts that connection too, so read what the child bound.
            listening = [
                (c.laddr.ip, c.laddr.port)
                for c in psutil.Process(process.pid).net_connections("tcp")
                if c.status == psutil.CONN_LISTEN
            ]
            assert listening == [("127.0.0.1", int(port))]
            err = []
            while "recorded\n" not in err:
                err.append(process.stderr.readline())
                assert err[-1], "".join(err)
            timer.cancel()
            process.stdin.close()
            assert process.wait(timeout=15) == 0
            assert process.stdout.read() == ""
            err = "".join(err) + process.stderr.read()
        finally:
            timer.cancel()
            process.kill()
    assert "stray\n" in err
    assert "socket open\n" in err
    with contextlib.closing(sqlite3.connect(database)) as db:
        spans = db.execute("select name, service from spans").fetchall()
    assert spans == [("op", "probe")]
