import json
import os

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
