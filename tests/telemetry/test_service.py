import json
import os
import subprocess
import sys

import httpx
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
