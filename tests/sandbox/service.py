"""The sandbox service's client for tests, on any system. Nothing here is a test."""

import asyncio
import sys
from contextlib import asynccontextmanager

import httpx
from groundly_contracts.sandbox import Launched, Output, SandboxSupport
from groundly_sandbox.app import create_app

# For a test that makes bubblewrap fail: no trial may answer before the launch under test.
SUPPORTED = SandboxSupport(supported=True, cause=None)
PYTHON_READS = [sys.prefix, sys.base_prefix]


@asynccontextmanager
async def sandbox(**kwargs):
    app = create_app(token="t", **kwargs)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://sandbox",
            headers={"Authorization": "Bearer t"},
        ) as client,
    ):
        yield client


def body(argv: list[str], **fields) -> dict:
    return {"argv": argv, "env": {}, "read": [], "write": [], "deny": []} | fields


async def launch(client, argv: list[str], **fields) -> Launched:
    r = await client.post("/sandboxes", json=body(argv, **fields))
    assert r.status_code == 201, r.text
    return Launched.model_validate_json(r.content)


async def output(client, run: Launched, after: int) -> Output:
    r = await client.get(f"/sandboxes/{run.id}/stdout", params={"after": after})
    assert r.status_code == 200, r.text
    return Output.model_validate_json(r.content)


async def finish(client, run: Launched) -> tuple[str, int]:
    text, chunk = "", None
    async with asyncio.timeout(120):
        while chunk is None or chunk.exit_code is None:
            chunk = await output(client, run, len(text))
            text += chunk.data
    return text, chunk.exit_code


async def python_launch(client, code: str, **fields) -> Launched:
    fields["read"] = [*PYTHON_READS, *fields.get("read", [])]
    return await launch(client, [sys.executable, "-c", code], **fields)


async def printed(client, run: Launched) -> str:
    """What the run printed, whatever its exit code."""
    return (await finish(client, run))[0]


def status(command: str) -> str:
    """The command's exit status as `0` or `1`; a confined process's stderr is thrown away."""
    return f"if {command} >/dev/null; then echo 0; else echo 1; fi"
